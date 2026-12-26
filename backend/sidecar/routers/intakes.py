from fastapi import APIRouter, Depends, HTTPException, Query, File, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, timezone
import json
import re

from backend.config import settings
from backend.database import get_db
from backend.sidecar.models import CRMTrip, StagingIntake
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.schemas import (
    StagingIntakeBase,
    StagingIntakeResponse,
    StagingIntakeUpdate,
    PreCallThesisGenerateRequest,
    CrmCommitRequest,
    CrmCommitResponse,
    SanctuaryCohortStatus,
    VoiceMemoRequest,
    VoiceMemoResponse,
)
from backend.sidecar.services.thesis_rag import (
    generate_pre_call_thesis,
    generate_llm_suggested_plan,
    seed_sanctuary_knowledge,
)
from backend.sidecar.services.clinical_governance_engine import clinical_hold_conflict, screen_intake
from backend.sidecar.services.crm_client import crm_client
from backend.sidecar.services.cohort_capacity import CLOSED_COHORT_STATUSES, DEFAULT_CAPACITY, holds_place, occupied_places
from backend.sidecar.services.crm_ledger import serialized, slug_equals
from backend.sidecar.services.voice_transcriber import extract_entities_from_transcript
from backend.sidecar.services.llm_service import transcribe_audio, LLMServiceError
from backend.dependencies.auth import get_current_admin
from backend.services.auth_service import AdminPrincipal, record_audit

router = APIRouter(prefix="/intakes", tags=["KAI Sanctuary CRM: Guest Inquiries & Guides"])


def _clean_intake_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


@router.post("", response_model=StagingIntakeResponse)
def create_staged_intake(
    payload: StagingIntakeBase,
    db: Session = Depends(get_db)
):
    """
    Creates a new staged guest intake awaiting founder review and KAI CRM confirmation.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES TO PRODUCTION CRM.
    """
    target_slug = _clean_intake_text(payload.sanctuary_slug).lower() or "nosara"
    clean_email = str(payload.email).strip().lower()
    clean_name = _clean_intake_text(payload.client_name) or "Valued Guest"
    clean_phone = _clean_intake_text(payload.phone) or None
    clean_room = _clean_intake_text(payload.room_tier) or "Private Ocean Canopy Villa"

    existing = db.query(StagingIntake).filter(
        func.lower(StagingIntake.email) == clean_email,
        StagingIntake.sanctuary_slug == target_slug,
        StagingIntake.status == "PENDING_APPROVAL"
    ).first()
    if existing:
        return existing

    seed_sanctuary_knowledge(db)

    wellness_prof = payload.wellness_profile or {}
    clin_prof = payload.clinical_profile or {}
    screening_enabled = payload.clinical_screening_enabled or bool(clin_prof)

    # MANDATORY INVARIANT: Deterministic clinical evaluation runs synchronously FIRST
    from backend.sidecar.services.clinical_governance_engine import (
        attach_clinical_evaluation,
        HITLDraftConcurrencyGuard,
    )

    thesis = generate_pre_call_thesis(
        client_name=clean_name,
        sanctuary_slug=target_slug,
        room_tier=clean_room,
        clinical_profile=clin_prof,
        flight_request=payload.flight_request
    )
    thesis, clinical_report = attach_clinical_evaluation(thesis, clean_name, target_slug, clin_prof, wellness_prof)

    intake = StagingIntake(
        client_name=clean_name,
        email=clean_email,
        phone=clean_phone,
        sanctuary_slug=target_slug,
        room_tier=clean_room,
        wellness_profile=wellness_prof,
        clinical_screening_enabled=screening_enabled,
        clinical_profile=clin_prof,
        flight_request=payload.flight_request,
        consultation_thesis=thesis,
        status="PENDING_APPROVAL"
    )
    db.add(intake)
    db.commit()
    db.refresh(intake)

    # Compute entity version hash for Cryptographic OCC
    intake_snapshot = {
        "id": str(intake.id),
        "client_name": intake.client_name,
        "email": intake.email,
        "phone": intake.phone,
        "sanctuary_slug": intake.sanctuary_slug,
        "room_tier": intake.room_tier,
        "status": intake.status,
    }
    intake_occ_hash = HITLDraftConcurrencyGuard.compute_entity_hash(intake_snapshot)

    # Push auto task to Action Drafts review queue with OCC hash
    from backend.models import ActionDraft
    draft_prefix = "[CLINICAL HOLD] " if clinical_report.hard_hold else ""
    draft = ActionDraft(
        type="guest_intake",
        guest_name=clean_name,
        content=f"{draft_prefix}Restorative guest intake staged for {clean_name} ({target_slug}). Status: PENDING_APPROVAL. Awaiting founder review and Sanctuary CRM commitment.",
        target_entity_type="staging_intakes",
        target_entity_id=str(intake.id),
        target_entity_version_hash=intake_occ_hash,
        staged_patch_json=json.dumps({"base": intake_snapshot}, default=str),
    )
    db.add(draft)
    db.commit()

    return intake


MAX_VOICE_MEMO_BYTES = 20 * 1024 * 1024


@router.post("/voice-memo/transcribe")
async def transcribe_voice_memo(file: UploadFile = File(...)):
    """
    Transcribes a recorded founder voice memo with Groq Whisper.
    Returns the transcript for review; staging happens only when it is submitted to /voice-memo.
    """
    chunks = []
    total_read = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > MAX_VOICE_MEMO_BYTES:
            raise HTTPException(status_code=413, detail="Recording is over 20 MB. Record a shorter note.")
        chunks.append(chunk)
    audio = b"".join(chunks)
    if not audio:
        raise HTTPException(status_code=400, detail="The recording is empty.")
    try:
        transcript = transcribe_audio(
            audio,
            filename=file.filename or "voice-memo.webm",
            prompt="KAI Wellness Retreats founder voice note about a guest: names, retreat dates, rooms, flights, dietary needs.",
        )
    except LLMServiceError as e:
        # Never substitute sample text: it would be staged as a real guest's record.
        raise HTTPException(status_code=502, detail=f"{e.message} {e.diagnostic_hint}")
    if not transcript:
        raise HTTPException(status_code=422, detail="No speech was detected in the recording.")
    return {"transcript": transcript}


@router.post("/voice-memo", response_model=VoiceMemoResponse)
def stage_intake_from_voice_memo(
    payload: VoiceMemoRequest,
    db: Session = Depends(get_db)
):
    """
    Founder Superpowers: Kareena's AI Voice Note-to-Dossier Transcriber.
    Parses natural language consultation dictation into structured StagingIntake,
    generates pre-call thesis, and stages a personalized pre-arrival welcome email
    in ActionDrafts with status pending_review (Zero Autonomous Writes).
    """
    if not payload.raw_transcript or not payload.raw_transcript.strip():
        raise HTTPException(status_code=400, detail="Voice transcript cannot be empty.")

    extracted = extract_entities_from_transcript(payload.raw_transcript)

    # Ensure unique email if guest exists
    existing = db.query(StagingIntake).filter(StagingIntake.email == extracted["email"]).first()
    if existing:
        import uuid
        clean_name = re.sub(r'[^a-zA-Z0-9]+', '.', extracted['client_name'].lower()).strip('.')
        extracted["email"] = f"{clean_name}.{uuid.uuid4().hex[:4]}@vip.kai"

    seed_sanctuary_knowledge(db)

    thesis = generate_pre_call_thesis(
        client_name=extracted["client_name"],
        sanctuary_slug=extracted["sanctuary_slug"],
        room_tier=extracted["room_tier"],
        clinical_profile=extracted["clinical_profile"],
        flight_request=extracted["flight_request"]
    )
    from backend.sidecar.services.clinical_governance_engine import attach_clinical_evaluation
    thesis, clinical_report = attach_clinical_evaluation(
        thesis, extracted["client_name"], extracted["sanctuary_slug"],
        extracted["clinical_profile"], extracted["wellness_profile"],
    )
    if clinical_report.hard_hold:
        extracted["clinical_screening_enabled"] = True

    intake = StagingIntake(
        client_name=extracted["client_name"],
        email=extracted["email"],
        phone=extracted.get("phone", "+1 (312) 555-0199"),
        sanctuary_slug=extracted["sanctuary_slug"],
        room_tier=extracted["room_tier"],
        wellness_profile=extracted["wellness_profile"],
        clinical_screening_enabled=extracted["clinical_screening_enabled"],
        clinical_profile=extracted["clinical_profile"],
        flight_request=extracted["flight_request"],
        consultation_thesis=thesis,
        status="PENDING_APPROVAL"
    )
    db.add(intake)
    db.commit()
    db.refresh(intake)

    # Zero Autonomous Writes: Stage ActionDraft for founder review
    action_draft = ActionDraft(
        type="guest_email_confirmation",
        guest_name=extracted["client_name"],
        recipient_email="kareena@grandtravelcruise.com, armaan@grandtravelcruise.com",
        content=extracted["welcome_email_draft"],
        status="pending_review"
    )
    db.add(action_draft)

    # Also populate Flight Desk ActionDraft & Calendar Task for Kareena & Armaan
    flight_draft = ActionDraft(
        type="flight_coordination",
        guest_name=extracted["client_name"],
        recipient_email="kareena@grandtravelcruise.com, armaan@grandtravelcruise.com",
        content=(
            f"Automated Voice-to-Record Flight & Transfer Task for {extracted['client_name']}\n"
            f"Sanctuary: {extracted['sanctuary_slug']}\n"
            f"Departure Airport: {extracted['flight_request'].get('departure_airport', 'IAH')}\n"
            f"Room Suite: {extracted['room_tier']}"
        ),
        status="pending_review"
    )
    db.add(flight_draft)
    db.commit()
    db.refresh(action_draft)

    return VoiceMemoResponse(
        success=True,
        message=f"Voice memo transcribed and staged as StagingIntake for {extracted['client_name']}. Action draft #{action_draft.id} staged with pending_review.",
        intake_id=intake.id,
        action_draft_id=action_draft.id,
        extracted_data=extracted,
        status="PENDING_APPROVAL"
    )



@router.get("", response_model=List[StagingIntakeResponse])
def list_staged_intakes(
    status: Optional[str] = Query(None, description="Filter by status, e.g. PENDING_APPROVAL, CONFIRMED_IN_CRM"),
    sanctuary_slug: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """
    List all staged guest intakes awaiting human operator review.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES TO PRODUCTION CRM.
    """
    query = db.query(StagingIntake)
    if status and isinstance(status, str):
        query = query.filter(StagingIntake.status == status)
    if sanctuary_slug and isinstance(sanctuary_slug, str):
        query = query.filter(StagingIntake.sanctuary_slug == sanctuary_slug)
    
    return query.order_by(StagingIntake.created_at.desc()).all()


@router.get("/telemetry/cohorts", response_model=List[SanctuaryCohortStatus])
def get_cohort_capacities(db: Session = Depends(get_db)):
    """
    Places taken and left in each retreat that is still taking guests, by the same count the CRM and the public site use.
    """
    results = []
    for cohort in db.query(SanctuaryCohort).order_by(SanctuaryCohort.id).all():
        if (cohort.status or "").strip().upper() in CLOSED_COHORT_STATUSES:
            continue
        limit = int(cohort.capacity_limit or DEFAULT_CAPACITY)
        taken = occupied_places(db, cohort.slug)
        trips = sum(holds_place(t) for (t,) in db.query(CRMTrip.status).filter(slug_equals(CRMTrip.sanctuary_slug, cohort.slug)))
        remaining = max(0, limit - taken)
        results.append(SanctuaryCohortStatus(
            slug=cohort.slug,
            title=cohort.destination.split(",")[0],
            dates=cohort.dates,
            capacity_limit=limit,
            staged_count=taken - trips,
            crm_confirmed_count=trips,
            remaining_spots=remaining,
            status="FULL" if remaining == 0 else "NEAR_CAPACITY" if remaining <= 3 else "OPEN",
        ))
    return results


@router.post("/seed-demo", response_model=List[StagingIntakeResponse])
def seed_demo_intakes(db: Session = Depends(get_db)):
    """
    Seeds rich demonstration intakes into staging_intakes with conversation guides,
    clinical profiles, and flight requests for operator cockpit testing.
    """
    if settings.is_public_deployment:
        raise HTTPException(status_code=404, detail="Demo intakes are disabled in production.")
    seed_sanctuary_knowledge(db)

    demo_specs = [
        {
            "source_ref": "KAI-VANCE88",
            "client_name": "Eleanor Vance",
            "email": "eleanor.vance@example.com",
            "phone": "+1 (713) 555-0199",
            "sanctuary_slug": "nosara",
            "room_tier": "Private Villa Sanctuary",
            "clinical_profile": {
                "movement_experience": "Gentle / Beginner",
                "health_notes": "High mental burnout, chronic nervous system exhaustion, early morning waking / insomnia.",
                "intentions": "Deep nervous system decompression, peaceful restorative renewal, and unbroken sleep.",
                "passport_valid": "yes-valid-6mo"
            },
            "flight_request": {
                "departure_airport": "IAH",
                "cabin_class": "business",
                "preferred_airline": "United Airlines",
                "travel_dates_flexible": True,
                "special_requests": "Requires lie-flat seating and private ground transfer with chilled hydration"
            },
            "status": "PENDING_APPROVAL"
        },
        {
            "source_ref": "KAI-REED42",
            "client_name": "Dr. Marcus Reed",
            "email": "m.reed@chicagolongevity.org",
            "phone": "+1 (312) 555-0182",
            "sanctuary_slug": "amalfi",
            "room_tier": "Cliffside Stillness Suite",
            "clinical_profile": {
                "movement_experience": "Intermediate Somatics",
                "health_notes": "Chronic clinical fatigue from hospital leadership. History of right meniscus knee repair.",
                "intentions": "Restorative cliffside stillness, Mediterranean anti-inflammatory nutrition, and vagal down-regulation.",
                "passport_valid": "yes-valid-6mo"
            },
            "flight_request": {
                "departure_airport": "ORD",
                "cabin_class": "first",
                "preferred_airline": "Lufthansa / Swiss",
                "travel_dates_flexible": False,
                "special_requests": "Direct lie-flat routing into Naples, VIP tarmac meet-and-greet"
            },
            "status": "PENDING_APPROVAL"
        },
        {
            "source_ref": "KAI-LAUR19",
            "client_name": "Camille Laurent",
            "email": "camille@atelierdesign.fr",
            "phone": "+1 (214) 555-0177",
            "sanctuary_slug": "bali",
            "room_tier": "Shared Ocean Pavilion",
            "clinical_profile": {
                "movement_experience": "Vinyasa / Breathwork Practitioner",
                "health_notes": "Sensory overload from global art travel. Craves deep acoustic immersion (432Hz/528Hz).",
                "intentions": "Water temple somatic cleansing and acoustic brainwave entrainment.",
                "passport_valid": "yes-valid-6mo"
            },
            "flight_request": {
                "departure_airport": "DFW",
                "cabin_class": "business",
                "preferred_airline": "Singapore Airlines",
                "travel_dates_flexible": True,
                "special_requests": "Needs silent transfer and adaptogenic herbal elixir upon landing"
            },
            "status": "PENDING_APPROVAL"
        },
        {
            "source_ref": "KAI-JULIAN77",
            "client_name": "Julian Thorne",
            "email": "julian.thorne@goldcoastcapital.com",
            "phone": "+1 (312) 555-0155",
            "sanctuary_slug": "nosara",
            "room_tier": "Private Villa Sanctuary",
            "clinical_profile": {
                "movement_experience": "All Levels",
                "health_notes": "Sympathetic hyperarousal from fund management. Craves complete digital silence.",
                "intentions": "6-day circadian reset with private ocean villa.",
                "passport_valid": "yes-valid-6mo"
            },
            "flight_request": {
                "departure_airport": "ORD",
                "cabin_class": "business",
                "preferred_airline": "American Airlines",
                "travel_dates_flexible": False,
                "special_requests": "Private Grand Travel tarmac escort"
            },
            "status": "CONFIRMED_IN_CRM",
            "reviewed_by": "Kareena Islam",
            "crm_trip_id": "kai_trp_demo9911",
            "crm_contact_id": "kai_cnt_demo4422",
            "synced_at": datetime.now(timezone.utc)
        }
    ]

    created = []
    for spec in demo_specs:
        existing = db.query(StagingIntake).filter(StagingIntake.email == spec["email"]).first()
        if existing:
            created.append(existing)
            continue

        thesis = generate_pre_call_thesis(
            client_name=spec["client_name"],
            sanctuary_slug=spec["sanctuary_slug"],
            room_tier=spec["room_tier"],
            clinical_profile=spec["clinical_profile"],
            flight_request=spec.get("flight_request")
        )

        intake = StagingIntake(
            source_ref=spec["source_ref"],
            client_name=spec["client_name"],
            email=spec["email"],
            phone=spec.get("phone"),
            sanctuary_slug=spec["sanctuary_slug"],
            room_tier=spec["room_tier"],
            clinical_profile=spec["clinical_profile"],
            flight_request=spec.get("flight_request"),
            consultation_thesis=thesis,
            status=spec["status"],
            reviewed_by=spec.get("reviewed_by"),
            crm_trip_id=spec.get("crm_trip_id"),
            crm_contact_id=spec.get("crm_contact_id"),
            synced_at=spec.get("synced_at")
        )
        db.add(intake)
        created.append(intake)

    db.commit()
    for rec in created:
        db.refresh(rec)

    return created


@router.get("/{intake_id}", response_model=StagingIntakeResponse)
def get_staged_intake(intake_id: str, db: Session = Depends(get_db)):
    """Retrieve details for a single staged intake including pre-call thesis."""
    intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Staged intake not found")
    return intake


@router.patch("/{intake_id}", response_model=StagingIntakeResponse)
def update_staged_intake(
    intake_id: str,
    payload: StagingIntakeUpdate,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    """
    Operator updates client details, room tiers, or clinical profile
    in the staging database before CRM synchronization.
    """
    intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Staged intake not found")
    if payload.status is not None and payload.status != intake.status and intake.crm_trip_id:
        raise HTTPException(status_code=409, detail="This guest is already in the CRM. Change their booking there.")

    if payload.client_name is not None:
        intake.client_name = payload.client_name
    if payload.email is not None:
        intake.email = str(payload.email)
    if payload.phone is not None:
        intake.phone = payload.phone
    if payload.sanctuary_slug is not None:
        intake.sanctuary_slug = payload.sanctuary_slug
    if payload.room_tier is not None:
        intake.room_tier = payload.room_tier
    if payload.wellness_profile is not None:
        intake.wellness_profile = payload.wellness_profile
    if payload.clinical_screening_enabled is not None:
        intake.clinical_screening_enabled = payload.clinical_screening_enabled
    if payload.clinical_profile is not None:
        intake.clinical_profile = payload.clinical_profile
    if payload.flight_request is not None:
        intake.flight_request = payload.flight_request
    if payload.status is not None:
        intake.status = payload.status
    if payload.clinical_profile is not None or payload.wellness_profile is not None:
        screen_intake(intake)
    # Field names only: the audit trail must not hold health details.
    record_audit(db, operator, "intake.updated", "staging_intake", intake.id, {
        "fields": sorted(payload.model_dump(exclude_none=True)),
    }, commit=False)

    db.commit()
    db.refresh(intake)
    return intake


@router.post("/{intake_id}/thesis", response_model=StagingIntakeResponse)
def generate_intake_thesis(
    intake_id: str,
    payload: PreCallThesisGenerateRequest,
    db: Session = Depends(get_db)
):
    """
    Generates or regenerates a RAG-driven Pre-Call Consultation Thesis:
    - Sympathetic overdrive hypothesis
    - Vagal down-regulation & circadian alignment protocol
    - Talking points and objection scripts
    - Sanctuary draft itinerary activities
    """
    intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Staged intake not found")

    seed_sanctuary_knowledge(db)

    thesis = generate_pre_call_thesis(
        client_name=intake.client_name,
        sanctuary_slug=intake.sanctuary_slug,
        room_tier=intake.room_tier,
        clinical_profile=intake.clinical_profile or {},
        flight_request=intake.flight_request
    )

    screen_intake(intake, thesis)
    db.commit()
    db.refresh(intake)
    return intake


@router.post("/{intake_id}/crm-commit", response_model=CrmCommitResponse)
def commit_intake_to_crm(
    intake_id: str,
    payload: CrmCommitRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    1-Click Operator Authorization to commit into KAI Sanctuary CRM.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES.
    Only executed upon explicit human operator review.
    """
    # One commit at a time per intake: a second click waits, then finds the trip the first one made.
    with serialized(db, f"intake:{intake_id}"):
        intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).populate_existing().with_for_update().first()
        if not intake:
            raise HTTPException(status_code=404, detail="Staged intake not found")

        # Idempotency Guard: Repeated clicks on 1-Click CRM Commit must not duplicate CRMTrip rows
        if intake.status == "CONFIRMED_IN_CRM" and intake.crm_trip_id and intake.crm_contact_id:
            return CrmCommitResponse(
                success=True,
                message="Intake was already committed to KAI Sanctuary CRM (idempotent replay).",
                intake_id=intake.id,
                crm_contact_id=intake.crm_contact_id,
                crm_trip_id=intake.crm_trip_id,
                applied_tags=["KAI_GUEST", "COHORT_2026_2027"],
                status="CONFIRMED_IN_CRM",
                synced_at=intake.synced_at or datetime.now(timezone.utc),
            )

        if intake.status == "WAITLIST" and intake.crm_trip_id:
            raise HTTPException(status_code=409, detail=f"{intake.client_name} is on the waitlist. Use Promote from Waitlist when a place opens.")

        # If thesis wasn't generated yet, generate now
        if not intake.consultation_thesis:
            intake.consultation_thesis = generate_pre_call_thesis(
                client_name=intake.client_name,
                sanctuary_slug=intake.sanctuary_slug,
                room_tier=payload.override_room_tier or intake.room_tier,
                clinical_profile=intake.clinical_profile or {},
                flight_request=intake.flight_request
            )

        hold = screen_intake(intake)
        if hold:
            db.commit()  # Keep the fresh screening result, so the hold also shows on the intake.
            raise HTTPException(status_code=409, detail=clinical_hold_conflict(hold))

        room_tier = payload.override_room_tier or intake.room_tier

        # Commit to Sanctuary CRM via native CRM client
        sync_result = crm_client.sync_intake_to_crm(
            intake_id=intake.id,
            client_name=intake.client_name,
            email=intake.email,
            phone=intake.phone,
            sanctuary_slug=intake.sanctuary_slug,
            room_tier=room_tier,
            clinical_profile=intake.clinical_profile or {},
            consultation_thesis=intake.consultation_thesis,
            flight_request=intake.flight_request,
            operator_name=admin.full_name,
            db=db,
        )

        # Update staging intake status to CONFIRMED_IN_CRM
        intake.status = "CONFIRMED_IN_CRM"
        intake.reviewed_by = admin.full_name
        intake.crm_contact_id = sync_result["crm_contact_id"]
        intake.crm_trip_id = sync_result["crm_trip_id"]
        intake.synced_at = datetime.now(timezone.utc)
        if payload.override_room_tier:
            intake.room_tier = payload.override_room_tier

        record_audit(db, admin, action="COMMIT_INTAKE", entity_type="staging_intakes", entity_id=str(intake.id),
                     details={"crm_trip_id": intake.crm_trip_id}, commit=False)
        db.commit()
        db.refresh(intake)

        return CrmCommitResponse(
            success=True,
            message="Successfully authorized and committed intake into KAI Sanctuary CRM with clinical tags.",
            intake_id=intake.id,
            crm_contact_id=sync_result["crm_contact_id"],
            crm_trip_id=sync_result["crm_trip_id"],
            applied_tags=sync_result["applied_tags"],
            status="CONFIRMED_IN_CRM",
            synced_at=intake.synced_at
        )



class ClinicalHoldOverrideRequest(BaseModel):
    reason: str = Field(..., min_length=10, max_length=2000, description="Nurse clearance notes")


@router.post("/{intake_id}/clinical-hold/override")
def override_clinical_hold(
    intake_id: str,
    payload: ClinicalHoldOverrideRequest,
    db: Session = Depends(get_db),
    operator: AdminPrincipal = Depends(get_current_admin)
):
    """Records a nurse clearance against a clinical hold, attributed to the signed-in operator."""
    intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Intake not found")
    evaluation = screen_intake(intake)  # The clearance is recorded against what the guest says now.
    if not evaluation:
        raise HTTPException(status_code=409, detail="This intake has no active clinical hold.")

    cleared_at = datetime.now(timezone.utc).isoformat()
    thesis = dict(intake.consultation_thesis)
    thesis["clinical_hold_override"] = {
        "operator_id": operator.id,
        "operator_email": operator.email,
        "reason": payload.reason,
        "cleared_at": cleared_at,
        "deterministic_hash": evaluation.get("deterministic_hash"),
    }
    intake.consultation_thesis = thesis
    record_audit(db, operator, "clinical_hold.override", "staging_intake", intake.id, {
        "reason": payload.reason,
        "blocked_modalities": evaluation.get("blocked_modalities", []),
    }, commit=False)
    db.commit()
    return {"success": True, "intake_id": intake.id, "cleared_by": operator.email, "cleared_at": cleared_at}


@router.post("/{intake_id}/generate-plan")
def generate_staff_retreat_plan(
    intake_id: str,
    db: Session = Depends(get_db),
    _admin: AdminPrincipal = Depends(get_current_admin)
):
    """
    Dedicated Staff Portal API Route: Executes LLM plan & clinical thesis generation
    for a guest intake or booking reference on-demand by staff.
    """
    intake = db.query(StagingIntake).filter(
        (StagingIntake.id == intake_id) | (StagingIntake.source_ref == intake_id.upper())
    ).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Guest intake or booking reference not found")

    seed_sanctuary_knowledge(db)

    clin = intake.clinical_profile or {}
    suggested_plan = generate_llm_suggested_plan(
        client_name=intake.client_name,
        retreat_id=intake.sanctuary_slug or "puerto-vallarta-2027",
        room_preference=intake.room_tier or "private-suite",
        movement_experience=clin.get("movement_experience") or "all-levels",
        health_notes=clin.get("health_notes"),
        intentions=clin.get("intentions"),
    )
    thesis = generate_pre_call_thesis(
        client_name=intake.client_name,
        sanctuary_slug=intake.sanctuary_slug,
        room_tier=intake.room_tier,
        clinical_profile=clin,
        flight_request=intake.flight_request
    )
    thesis["llm_suggested_plan"] = suggested_plan
    screen_intake(intake, thesis)
    db.commit()
    db.refresh(intake)

    return {
        "success": True,
        "intake_id": intake.id,
        "source_ref": intake.source_ref,
        "client_name": intake.client_name,
        "suggested_plan": suggested_plan,
        "consultation_thesis": intake.consultation_thesis,
    }
