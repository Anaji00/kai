import logging
import re
from typing import Dict, Any, List, Optional
from sqlalchemy.orm import Session
from backend.services.retreats_service import get_retreat_by_slug_or_id
from backend.sidecar.models import SanctuaryKnowledge

logger = logging.getLogger("kai_thesis_rag")

# gpt-oss spends part of its budget on reasoning, so this leaves room for the JSON answer as well.
PLAN_MAX_TOKENS = 1500

# How KAI works, for the assistant. Only facts the site or the contract also state: the assistant repeats them to staff.
SANCTUARY_KNOWLEDGE_SEEDS = [
    {
        "category": "business_operations",
        "title": "Prices, deposits and payment terms",
        "content": (
            "Each retreat has its own price per room, shown on its page and in the CRM. A 30% deposit holds the place and is not refundable. "
            "The balance is due 60 days before the retreat unless the retreat sets its own deadline."
        ),
        "metadata_json": {"deposit_percent": 30, "balance_due_days": 60},
    },
    {
        "category": "itinerary",
        "title": "Group size and daily rhythm",
        "content": (
            "A retreat takes at most 14 guests. A normal day has an optional morning class, free time or an outing at midday, "
            "and dinner together. Each retreat has its own schedule."
        ),
        "metadata_json": {"cohort_cap_max": 14},
    },
    {
        "category": "logistics",
        "title": "Flights and airport transfers",
        "content": (
            "Grand Travel & Cruise is KAI's travel agency. It can help guests with flights and airport transfers. "
            "It needs the guest's departure airport, dates, cabin and, once booked, the flight number."
        ),
        "metadata_json": {"partner": "Grand Travel & Cruise"},
    },
    {
        "category": "partnerships",
        "title": "Partner studios and commissions",
        "content": "Partner studios that send guests earn a 15% commission. Record each one in the CRM under Billing so that it gets paid.",
        "metadata_json": {"commission_rate": 15},
    },
    {
        "category": "objection",
        "title": "First call: a guest cannot take that much time off",
        "content": "Ask which days are hard, go through the dates, and say which parts of the schedule are optional.",
        "metadata_json": {"objection_type": "time_commitment"},
    },
    {
        "category": "objection",
        "title": "First call: a guest is new to yoga or not very fit",
        "content": (
            "Classes are optional and suit beginners. Ask about injuries and health conditions, so that Kareena, a registered nurse, "
            "can look at them before the trip."
        ),
        "metadata_json": {"objection_type": "practice_intensity"},
    },
    {
        "category": "hospitality",
        "title": "Food allergies and diets",
        "content": (
            "Write allergies and diets on the guest's profile. The kitchen list is made from there. "
            "Confirm every allergy with the guest and the kitchen, and never promise a kitchen free of allergens."
        ),
        "metadata_json": {"module": "dining"},
    },
]

# How the points to check read in the call notes. The flags themselves are stored and used by the health screening.
FLAG_WORDS = {
    "HIGH_BURNOUT_RISK": "stress or burnout",
    "CIRCADIAN_SLEEP_DISRUPTION": "poor sleep",
    "SYMPATHETIC_HYPERAROUSAL": "anxiety or heart symptoms",
    "SOMATIC_RESTRICTION_PROTOCOL": "back, joint or injury",
    "CARDIO_VASCULAR_RISK": "heart or blood pressure",
    "PREGNANCY_MODIFIED_SOMATICS": "pregnancy",
    "ANAPHYLACTIC_ALLERGEN_ALERT": "severe allergy",
    "ORTHOPEDIC_RESTRICTED": "joint or bone injury",
    "LIE_FLAT_VIP_AIR": "wants business or first class",
}


def seed_sanctuary_knowledge(db: Session):
    """Seed initial clinical and logistical knowledge if empty."""
    count = db.query(SanctuaryKnowledge).count()
    if count == 0:
        for item in SANCTUARY_KNOWLEDGE_SEEDS:
            rec = SanctuaryKnowledge(
                category=item["category"],
                title=item["title"],
                content=item["content"],
                metadata_json=item["metadata_json"],
                embedding_json=None
            )
            db.add(rec)
        db.commit()


# -----------------------------------------------------------------------------
# Pre-Call Thesis RAG Generator
# -----------------------------------------------------------------------------
NO_RETREAT_YET = "Retreat not chosen yet"


def _retreat_label(slug: str) -> str:
    """The retreat as staff know it. "custom" is what the site sends when the guest has not picked one."""
    if slug.startswith("custom"):
        return NO_RETREAT_YET
    retreat = get_retreat_by_slug_or_id(slug)
    return f"{retreat['title']} ({retreat['dates']})" if retreat else f"{slug.replace('-', ' ').title()} retreat"


def generate_pre_call_thesis(
    client_name: str,
    sanctuary_slug: str | None,
    room_tier: str | None,
    clinical_profile: Dict[str, Any],
    flight_request: Dict[str, Any] | None = None
) -> Dict[str, Any]:
    """
    Notes for the first call with a guest: what they want, points to check, what to say and a first trip outline.
    """
    health_notes = str(clinical_profile.get("health_notes", "")).lower()
    intentions = str(clinical_profile.get("intentions", "")).lower()
    movement_exp = str(clinical_profile.get("movement_experience", "All Levels"))
    flight_cabin = flight_request.get("cabin_class", "") if flight_request else ""

    # Clinical flags detection
    clinical_flags = []
    if any(k in health_notes or k in intentions for k in ["burnout", "exhaust", "overwhelm", "stress", "work"]):
        clinical_flags.append("HIGH_BURNOUT_RISK")
    if any(k in health_notes or k in intentions for k in ["insomnia", "sleep", "wake", "tired", "fatigue"]):
        clinical_flags.append("CIRCADIAN_SLEEP_DISRUPTION")
    if any(k in health_notes or k in intentions for k in ["anxiety", "nervous", "panic", "heart", "chest", "racing"]):
        clinical_flags.append("SYMPATHETIC_HYPERAROUSAL")
    if any(k in health_notes or k in intentions for k in ["back", "joint", "surgery", "injury", "knee"]):
        clinical_flags.append("SOMATIC_RESTRICTION_PROTOCOL")
    if any(k in health_notes or k in intentions for k in ["pacemaker", "arrhythmia", "cardiac", "hypertension", "heart condition"]):
        clinical_flags.append("CARDIO_VASCULAR_RISK")
    if any(k in health_notes or k in intentions for k in ["pregnant", "pregnancy", "prenatal", "trimester"]):
        clinical_flags.append("PREGNANCY_MODIFIED_SOMATICS")
    if any(k in health_notes or k in intentions for k in ["anaphylaxis", "anaphylactic", "epipen", "epi-pen", "peanut allergy"]):
        clinical_flags.append("ANAPHYLACTIC_ALLERGEN_ALERT")
    if any(k in health_notes or k in intentions for k in ["acl", "meniscus", "disc", "herniated", "fracture", "post-op"]):
        clinical_flags.append("ORTHOPEDIC_RESTRICTED")
    if "first" in flight_cabin.lower() or "business" in flight_cabin.lower():
        clinical_flags.append("LIE_FLAT_VIP_AIR")
    
    if not clinical_flags:
        clinical_flags.append("GENERAL_NERVOUS_SYSTEM_RESET")

    wish = str(clinical_profile.get("intentions") or "").strip()
    flag_words = ", ".join(FLAG_WORDS[flag] for flag in clinical_flags if flag in FLAG_WORDS) or "nothing special in their notes"
    hypothesis_text = (
        f"{'What they want from the trip: ' + wish if wish else 'They have not said what they want from the trip yet. Ask on the call'}. "
        f"Yoga and movement experience: {movement_exp}. Points to check: {flag_words}."
    )

    target_slug = (sanctuary_slug or "puerto-vallarta-2027").lower()
    retreat = get_retreat_by_slug_or_id(target_slug)
    rec_sanctuary = _retreat_label(target_slug)
    trip_words = "our retreats" if rec_sanctuary == NO_RETREAT_YET else rec_sanctuary
    first_number = re.match(r"\d+", str((retreat or {}).get("duration") or ""))
    last_day = int(first_number.group()) if first_number else 5
    rec_room = room_tier or "Room to be chosen"

    daily_outline = (
        "Morning: an optional class and breakfast. Midday: free time or an outing. "
        "Afternoon: beach, pool or spa. Evening: group dinner. The final schedule comes from the retreat's own plan."
    )

    talk_tracks = [
        {
            "phase": "Start with them",
            "talking_point": (
                f"Ask {client_name} what made them write to us. " + (f"They told us: '{wish}'." if wish else "They have not told us what they hope for yet.")
            )
        },
        {
            "phase": "The trip",
            "talking_point": f"Describe {trip_words}: the hotel, the days and what is included. Groups are kept to 14 guests at most."
        },
        {
            "phase": "Getting there",
            "talking_point": "Ask where they would fly from, and offer help from Grand Travel & Cruise with flights and airport transfers."
        },
        {
            "phase": "Next step",
            "talking_point": "Agree on one next step: a second call, a room choice, or the deposit that holds their place."
        }
    ]

    objection_scripts = [
        {
            "objection": "I can't take that much time off",
            "clinical_script": "Ask which days are hard. Go through the dates and say which parts of the schedule are optional."
        },
        {
            "objection": "I'm new to yoga, or not very fit",
            "clinical_script": "Classes are optional and suit beginners. Ask about injuries or health conditions so that Kareena, a registered nurse, can look at them before the trip."
        },
        {
            "objection": "Should I share a room?",
            "clinical_script": "Compare the price and privacy of each room type. If they want to share, ask whether they are coming with someone or would like us to look for a roommate."
        }
    ]

    itinerary_draft = [
        {
            "type": "TRANSFER",
            "day": 1,
            "title": "Airport pickup and transfer to the hotel",
            "supplier_name": "To be confirmed",
            "supplier_category": "TRANSPORTATION_CHAUFFEUR",
            "description": "Needs the guest's flight number and landing time."
        },
        {
            "type": "LODGING",
            "day": 1,
            "title": f"Hotel stay: {rec_room}",
            "supplier_name": "To be confirmed",
            "supplier_category": "LODGING_VILLA",
            "description": f"{rec_sanctuary}."
        },
        {
            "type": "ACTIVITY",
            "day": 1,
            "title": "Welcome dinner",
            "supplier_name": "To be confirmed",
            "supplier_category": "ORGANIC_CATERING",
            "description": "Meet the group. Check food allergies with the kitchen first."
        },
        {
            "type": "ACTIVITY",
            "day": 2,
            "title": "Optional morning class and a group outing",
            "supplier_name": "To be confirmed",
            "supplier_category": "WELLNESS_SOMATIC",
            "description": "Follows the retreat's schedule."
        },
        {
            "type": "TRANSFER",
            "day": last_day,
            "title": "Transfer to the airport",
            "supplier_name": "To be confirmed",
            "supplier_category": "TRANSPORTATION_CHAUFFEUR",
            "description": "Timed to the guest's flight home."
        }
    ]

    personalized_email = (
        f"Dear {client_name},\n\n"
        f"Thank you for your interest in {trip_words}."
        + (f" You told us what you are hoping for: '{wish}'. I would like to hear more about that." if wish else "")
        + "\n\n"
        "We keep each group to 14 guests at most, and Grand Travel & Cruise can help with flights and airport transfers.\n\n"
        "Is there a good time this week for a short call? Tell me what suits you and I will ring you then.\n\n"
        "Warm regards,\n"
        "Kareena Islam\n"
        "KAI Wellness Retreats"
    )

    return {
        "sympathetic_tone_hypothesis": hypothesis_text,
        "clinical_flags": clinical_flags,
        "recommended_sanctuary": rec_sanctuary,
        "recommended_room_tier": rec_room,
        "circadian_protocol": daily_outline,
        "consultation_talk_tracks": talk_tracks,
        "objection_scripts": objection_scripts,
        "itinerary_draft": itinerary_draft,
        "personalized_email_draft": personalized_email
    }


def search_vendor_knowledge(db: Session, query: str, sanctuary_slug: Optional[str] = None) -> List[Dict[str, Any]]:
    """
    Searches KAI Preferred Supplier repository for vendor intelligence matching user query.
    Used by RAG and Copilot to provide exact contact, pricing, and contract terms.
    """
    from backend.sidecar.services.vendor_service import list_vendors
    vendors = list_vendors(db=db, sanctuary_slug=sanctuary_slug)
    q_words = [w.lower() for w in query.lower().split() if len(w) > 2]

    scored_matches = []
    for v in vendors:
        v_text = f"{v.name} {v.category} {v.service_description} {v.contact_name or ''} {v.clinical_relevance or ''}".lower()
        score = sum(1 for w in q_words if w in v_text)
        if score > 0 or not q_words:
            scored_matches.append((score, {
                "name": v.name,
                "category": v.category,
                "sanctuary_slug": v.sanctuary_slug,
                "contact_name": v.contact_name,
                "email": v.email,
                "phone": v.phone,
                "commission_rate": v.commission_rate,
                "commission_type": v.commission_type,
                "payment_terms": v.payment_terms,
                "service_description": v.service_description,
                "clinical_relevance": v.clinical_relevance,
                "supplier_code": getattr(v, "supplier_code", None),
                "dossier_url": getattr(v, "dossier_url", None),
                "preferred_tier": v.preferred_tier
            }))
    scored_matches.sort(key=lambda x: x[0], reverse=True)
    return [m[1] for m in scored_matches[:5]]


def generate_llm_suggested_plan(
    client_name: str,
    retreat_id: str,
    room_preference: str,
    movement_experience: str,
    health_notes: Optional[str] = None,
    intentions: Optional[str] = None,
) -> Dict[str, Any]:
    """
    A first plan for a new inquiry, for Kareena and Armaan to work from. Uses the model when there is one, else a template.
    """
    import json
    from backend.config import settings
    from backend.sidecar.services.llm_service import query_llm_chat

    slug_lower = (retreat_id or "puerto-vallarta-2027").lower()

    sanctuary_label = _retreat_label(slug_lower)

    room_label_map = {
        "private-suite": "Private suite",
        "shared-luxury": "Shared suite",
        "flexible": "Flexible, best available room",
    }
    room_label = room_label_map.get(room_preference, room_preference or "Not chosen yet")

    health_str = (health_notes or "").strip()
    intentions_str = (intentions or "").strip()

    fallback_plan = {
        "summary": (
            f"First plan for {client_name} at {sanctuary_label}. "
            + (f"What they are hoping for: '{intentions_str}'. " if intentions_str else "They have not said what they are hoping for yet. ")
            + f"Yoga and movement experience: {movement_experience}."
        ),
        "peaceAndPiecesThesis": "Ask on the first call what would make this trip a good one for them, and build the plan around the answer.",
        "recommendedSanctuary": sanctuary_label,
        "recommendedRoom": room_label,
        "dailyRhythm": [
            "Morning: an optional class, then breakfast",
            "Midday: free time or a group outing",
            "Afternoon: beach, pool or spa",
            "Evening: group dinner",
        ],
        "culturalHighlights": [
            "Local food and restaurants near the hotel",
            "A guided outing with a local guide, to be confirmed",
        ],
        "weatherAndPacking": [
            "Light clothes, two swimsuits, and a layer for the evening",
            "Sunscreen, sunglasses and comfortable shoes",
            "Passport with at least 6 months left after the trip",
        ],
        "travelLogisticsNote": "Grand Travel & Cruise can help with flights and the airport transfer. Ask which airport the guest would fly from.",
        "clinicalAndEnduranceNotes": (
            f"Health and food notes from the guest: '{health_str}'. Confirm allergies with the guest and the kitchen, and have Kareena look at any health condition."
            if health_str
            else "The guest gave no health or food notes. Ask about allergies and health conditions before booking."
        ),
        "routedTo": list(settings.FOUNDER_INQUIRY_EMAILS),
        "generatedBy": "KAI template",
    }

    # Attempt live fast LLM enrichment if GROQ_API_KEY is configured
    if settings.GROQ_API_KEY:
        try:
            prompt = (
                f"Guest Name: {client_name}\n"
                f"Selected Retreat: {sanctuary_label}\n"
                f"Room Preference: {room_label}\n"
                f"Movement Experience: {movement_experience}\n"
                f"Health/Dietary Notes: {health_str or 'none given'}\n"
                f"Hopes for the trip: {intentions_str or 'none given'}\n\n"
                "Create a concise JSON object with keys: 'summary' (2 sentences on what the guest wants and what to ask them), "
                "'peaceAndPiecesThesis' (1 sentence: how to make this trip a good one for them), "
                "and 'clinicalAndEnduranceNotes' (2 sentences: health and food points to confirm, or what to ask if none were given)."
            )
            raw_llm = query_llm_chat(
                "You help Kareena and Armaan Islam, who run KAI Wellness Retreats, a small group travel company. "
                "You draft a plan for the founders to review. Use only the details given. Never promise an allergen-free environment, "
                "medical safety or a health outcome: note allergies and health details as items for the founders to confirm with the kitchen and the guest. "
                "Write plainly and warmly, without words like serene, seamless, harmonious, somatic or journey. Return valid JSON only.",
                prompt,
                temperature=0.3,
                max_tokens=PLAN_MAX_TOKENS,
                json_mode=True,
            )
            parsed = json.loads(raw_llm)
            if isinstance(parsed, dict):
                if parsed.get("summary"):
                    fallback_plan["summary"] = str(parsed["summary"])
                if parsed.get("peaceAndPiecesThesis"):
                    fallback_plan["peaceAndPiecesThesis"] = str(parsed["peaceAndPiecesThesis"])
                if parsed.get("clinicalAndEnduranceNotes"):
                    fallback_plan["clinicalAndEnduranceNotes"] = str(parsed["clinicalAndEnduranceNotes"])
                fallback_plan["generatedBy"] = f"KAI Live LLM ({settings.GROQ_MODEL})"
        except Exception as exc:
            # The template still reaches the founders, but a failing model must be visible in the logs.
            logger.warning("Suggested plan fell back to the template: %s", type(exc).__name__)

    return fallback_plan

