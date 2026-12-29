import re
from typing import Optional, Dict, Any
from sqlalchemy.orm import Session
from backend.sidecar.models import DestinationGuide, generate_uuid_str
from backend.sidecar.services.emergency_care import EMERGENCY_CARE

NOT_ON_FILE = "Not on file"

_ALLOWED_GUIDE_FIELDS = {
    "country",
    "visa_requirements",
    "passport_validity",
    "temple_customs",
    "circadian_timezone_offset",
    "packing_checklist",
    "emergency_clinic_distance",
    "local_concierge_phone",
}


def _clean_guide_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


def normalize_sanctuary_slug(slug: Optional[str]) -> str:
    if not slug:
        return "puerto-vallarta"
    s = slug.lower().strip().replace("_", "-")
    if "puerto" in s or "vallarta" in s or "marival" in s:
        return "puerto-vallarta"
    if "cozumel" in s:
        return "cozumel"
    if "nosara" in s:
        return "nosara"
    if "amalfi" in s:
        return "amalfi"
    if "bali" in s or "ubud" in s:
        return "bali"
    if "riviera" in s or "maya" in s:
        return "riviera-maya"
    return s


def get_destination_guide(db: Session, sanctuary_slug: str = "puerto-vallarta") -> Optional[DestinationGuide]:
    """
    Retrieves destination and travel logistics guide for a sanctuary.
    Supports normalized and exact slug matches.
    """
    norm = normalize_sanctuary_slug(sanctuary_slug)
    guide = db.query(DestinationGuide).filter(DestinationGuide.sanctuary_slug == norm).first()
    if not guide and sanctuary_slug:
        guide = db.query(DestinationGuide).filter(DestinationGuide.sanctuary_slug == sanctuary_slug.lower()).first()
    return guide


def update_destination_guide(db: Session, sanctuary_slug: str, data: Dict[str, Any]) -> DestinationGuide:
    """
    Updates or creates destination guide intelligence with strict field allowlisting & sanitization.
    """
    sanitized: Dict[str, Any] = {}
    for key, val in (data or {}).items():
        if key not in _ALLOWED_GUIDE_FIELDS or val is None:
            continue
        if key == "packing_checklist":
            if isinstance(val, list):
                cleaned_items = [_clean_guide_text(item) for item in val]
                sanitized[key] = [item for item in cleaned_items if item]
        elif key == "circadian_timezone_offset":
            try:
                offset = int(val)
                if -12 <= offset <= 14:
                    sanitized[key] = offset
            except (TypeError, ValueError):
                continue
        else:
            sanitized[key] = _clean_guide_text(val)

    guide = get_destination_guide(db, sanctuary_slug)
    if not guide:
        guide = DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug=normalize_sanctuary_slug(sanctuary_slug),
            country=sanitized.get("country", "Costa Rica"),
            visa_requirements=sanitized.get("visa_requirements", "No visa required for US/EU/UK citizens for up to 90 days."),
            passport_validity=sanitized.get("passport_validity", "Passport must be valid for at least 6 months beyond return date."),
            temple_customs=sanitized.get("temple_customs", "Dress and behave as you would as a guest in a local home."),
            circadian_timezone_offset=sanitized.get("circadian_timezone_offset", -6),
            packing_checklist=sanitized.get("packing_checklist", []),
            emergency_clinic_distance=sanitized.get("emergency_clinic_distance", "Not on file: confirm the nearest hospital"),
            local_concierge_phone=sanitized.get("local_concierge_phone", NOT_ON_FILE)
        )
        db.add(guide)
    else:
        for key, val in sanitized.items():
            setattr(guide, key, val)

    db.commit()
    db.refresh(guide)
    return guide


def seed_default_destination_guides_if_empty(db: Session) -> None:
    """
    Seeds baseline welcoming destination guides for all sanctuaries.
    Ensures Puerto Vallarta (2027 flagship) is always present even if other guides exist.
    """
    existing_slugs = set(g.sanctuary_slug for g in db.query(DestinationGuide).all())
    default_guides = [
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="puerto-vallarta",
            country="Mexico (Banderas Bay, Marival Armony)",
            visa_requirements="No visa required for US, Canadian, and EU passport holders for stays up to 180 days.",
            passport_validity="Must be valid for at least 6 months from your scheduled retreat departure date.",
            temple_customs="Ask before taking photos of artisans or ceremonies. Tipping is customary.",
            circadian_timezone_offset=-6,
            packing_checklist=[
                "2 or 3 sets of light, comfortable clothes for classes and walks",
                "1 light layer for the evening",
                "2 swimsuits",
                "Reef-safe sunscreen, sunglasses and a sun hat",
                "Walking sandals and beach shoes",
                "Valid passport and reusable insulated water bottle"
            ],
            emergency_clinic_distance=EMERGENCY_CARE["puerto-vallarta"].line,
            local_concierge_phone=NOT_ON_FILE
        ),
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="cozumel",
            country="Mexico (Cozumel, Quintana Roo)",
            visa_requirements="No visa required for US, Canadian, and EU passport holders for stays up to 180 days.",
            passport_validity="Must be valid for at least 6 months from your scheduled retreat departure date.",
            temple_customs="Only biodegradable sunscreen is allowed in the marine park. Tipping is customary.",
            circadian_timezone_offset=-5,  # Eastern Standard Time
            packing_checklist=[
                "Light, comfortable clothes",
                "2 swimsuits",
                "Biodegradable sunscreen, sunglasses and a sun hat",
                "Water shoes and sandals",
                "1 light layer for the evening",
                "Valid passport and a refillable water bottle",
            ],
            emergency_clinic_distance=EMERGENCY_CARE["cozumel"].line,
            local_concierge_phone=NOT_ON_FILE
        ),
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="nosara",
            country="Costa Rica (Nicoya Peninsula)",
            visa_requirements="US, Canadian, and EU travelers receive an automatic 90-day tourist visa upon arrival with return ticket proof.",
            passport_validity="Must be valid for at least 6 months from your scheduled retreat departure date.",
            temple_customs="Relaxed beach town. Take your shoes off indoors when others do.",
            circadian_timezone_offset=-6,  # Central Standard Time (no daylight savings)
            packing_checklist=[
                "Light cotton or linen clothes",
                "Reef-safe mineral sunscreen (non-nano zinc oxide)",
                "Sandals",
                "Refillable water bottle",
                "Light rain jacket",
                "Your medicines in their original packaging"
            ],
            emergency_clinic_distance=EMERGENCY_CARE["nosara"].line,
            local_concierge_phone=NOT_ON_FILE
        ),
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="amalfi",
            country="Italy (Campania Region)",
            visa_requirements="Schengen visa waiver for US/UK/Canada citizens up to 90 days. Valid passport required.",
            passport_validity="Must be valid for at least 3 months beyond intended departure from Schengen area.",
            temple_customs="Cover shoulders and knees in churches.",
            circadian_timezone_offset=1,  # Central European Time
            packing_checklist=[
                "Walking shoes with good grip for the stairs",
                "Light layers for sun and cooler evenings",
                "Sunglasses and a sun hat",
                "Swimwear"
            ],
            emergency_clinic_distance=EMERGENCY_CARE["amalfi"].line,
            local_concierge_phone=NOT_ON_FILE
        ),
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="bali",
            country="Indonesia (Bali Highlands / Ubud)",
            visa_requirements="Visa on Arrival (VoA) available for $35 USD or e-VoA online prior to departure for 30 days.",
            passport_validity="Strict 6 months validity from entry date and at least two blank pages.",
            temple_customs="Wear a sarong and cover your shoulders in temples and at holy springs.",
            circadian_timezone_offset=8,  # Central Indonesia Time
            packing_checklist=[
                "Light clothes that cover knees and shoulders",
                "Insect repellent",
                "Shoes that are easy to take off",
                "A small bag for day trips"
            ],
            emergency_clinic_distance=EMERGENCY_CARE["bali"].line,
            local_concierge_phone=NOT_ON_FILE
        ),
        DestinationGuide(
            id=generate_uuid_str(),
            sanctuary_slug="riviera-maya",
            country="Mexico (Quintana Roo)",
            visa_requirements="No visa needed for tourism under 180 days for US, Canadian, and European passports.",
            passport_validity="Must be valid for the full duration of your stay.",
            temple_customs="Only biodegradable sunscreen is allowed in the cenotes.",
            circadian_timezone_offset=-5,  # Eastern Standard Time
            packing_checklist=[
                "Biodegradable sunscreen",
                "Water shoes",
                "1 light layer for the evening",
                "Light, comfortable clothes"
            ],
            emergency_clinic_distance=EMERGENCY_CARE["riviera-maya"].line,
            local_concierge_phone=NOT_ON_FILE
        )
    ]
    to_add = [g for g in default_guides if g.sanctuary_slug not in existing_slugs]
    if to_add:
        db.add_all(to_add)
        db.commit()
