import re
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session
from typing import List, Optional
from backend.database import get_db
from backend.schemas import (
    RetreatDetailSchema,
    RetreatAvailabilityResponse,
    CustomGroupCreate,
    CustomGroupResponse,
)
from backend.models import CustomGroupInquiry
from backend.services.retreats_service import get_all_retreats, get_retreat_by_slug_or_id, is_paused

router = APIRouter(prefix="/retreats", tags=["Retreats & Sanctuaries"])


def _clean_group_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


@router.get("", response_model=List[RetreatDetailSchema])
def list_retreats(
    year: Optional[int] = Query(None, description="Filter retreats by year e.g. 2026, 2027"),
    db: Session = Depends(get_db)
):
    """Retrieve all intimate KAI sanctuaries with live spots remaining calculation."""
    retreats = get_all_retreats(db=db, year=year)
    return retreats


@router.get("/availability", response_model=List[RetreatAvailabilityResponse])
def list_retreat_availability(response: Response, db: Session = Depends(get_db)):
    """Places left in every retreat, for the public pages. Shared caches keep it briefly, so visitors rarely reach the database."""
    response.headers["Cache-Control"] = "public, max-age=0, s-maxage=30"
    return get_all_retreats(db=db)


@router.get("/{slug_or_id}", response_model=RetreatDetailSchema)
def get_retreat(slug_or_id: str, db: Session = Depends(get_db)):
    """Retrieve comprehensive sanctuary details by slug or ID."""
    retreat = get_retreat_by_slug_or_id(slug_or_id, db=db)
    if not retreat or is_paused(retreat["id"]):
        raise HTTPException(status_code=404, detail="Sanctuary not found")
    return retreat


@router.get("/{slug_or_id}/availability", response_model=RetreatAvailabilityResponse)
def get_retreat_availability(slug_or_id: str, db: Session = Depends(get_db)):
    """Check live cohort capacity and available spots."""
    retreat = get_retreat_by_slug_or_id(slug_or_id, db=db)
    if not retreat or is_paused(retreat["id"]):
        raise HTTPException(status_code=404, detail="Sanctuary not found")
    
    return RetreatAvailabilityResponse(
        id=retreat["id"],
        slug=retreat["slug"],
        title=retreat["title"],
        destination=retreat["destination"],
        spotsTotal=retreat["spotsTotal"],
        spotsRemaining=retreat["spotsRemaining"],
        status=retreat["status"],
        investmentStarting=retreat["investmentStarting"]
    )


@router.post("/custom-group", response_model=CustomGroupResponse, status_code=201)
def submit_custom_group_inquiry(data: CustomGroupCreate, db: Session = Depends(get_db)):
    """Submit a bespoke inquiry for private groups or corporate executive cohorts (6–20 guests)."""
    if data.groupSize <= 0 or data.groupSize > 200:
        raise HTTPException(status_code=422, detail="groupSize must be between 1 and 200.")

    clean_org = _clean_group_text(data.organizerName) or "Group Organizer"
    clean_email = str(data.email).strip().lower()
    clean_phone = _clean_group_text(data.phone) or None
    clean_dest = _clean_group_text(data.targetDestination) or "puerto-vallarta-2027"
    clean_dates = _clean_group_text(data.targetDates) or None
    clean_goals = _clean_group_text(data.somaticGoals) or None

    inquiry = CustomGroupInquiry(
        organizer_name=clean_org,
        email=clean_email,
        phone=clean_phone,
        group_size=data.groupSize,
        target_destination=clean_dest,
        target_dates=clean_dates,
        somatic_goals=clean_goals,
        status="inquiry_received"
    )
    db.add(inquiry)
    db.commit()
    db.refresh(inquiry)

    # Mirror into Sidecar Staging Intakes with Pre-Call Thesis RAG
    # MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES TO SANCTUARY CRM
    try:
        from backend.sidecar.models import StagingIntake
        from backend.sidecar.services.thesis_rag import generate_pre_call_thesis
        from backend.sidecar.services.messaging import stage_operational_alert
        from backend.config import settings

        clinical_dict = {
            "group_size": data.groupSize,
            "target_dates": clean_dates,
            "somatic_goals": clean_goals,
            "intentions": f"Private group of {data.groupSize}. Wants: {clean_goals or 'not given'}",
            "movement_experience": "Custom Group",
        }
        thesis = generate_pre_call_thesis(
            client_name=clean_org,
            sanctuary_slug=clean_dest,
            room_tier="Whole property for a private group",
            clinical_profile=clinical_dict
        )

        staging_rec = StagingIntake(
            source_ref=f"GRP-{str(inquiry.id).zfill(4)}",
            client_name=clean_org,
            email=clean_email,
            phone=clean_phone,
            sanctuary_slug=clean_dest,
            room_tier="Whole property for a private group",
            clinical_profile=clinical_dict,
            consultation_thesis=thesis,
            status="PENDING_APPROVAL"
        )
        db.add(staging_rec)
        db.commit()

        # Stage operational SMS alert for Kareena Islam
        stage_operational_alert(
            db=db,
            recipient_phone=settings.OPERATOR_NOTIFICATION_PHONE,
            recipient_name="Kareena Islam",
            message_body=f"Private group request: {clean_org}, {data.groupSize} guests, {clean_dest}.",
            dispatch_type="OPERATIONAL_ALERT"
        )
    except Exception as e:
        import logging
        logging.getLogger("kai_api").error(f"Error mirroring custom group inquiry to sidecar staging: {e}")

    return CustomGroupResponse(
        success=True,
        message="Thank you. Kareena Islam and Grand Travel & Cruise will prepare a bespoke proposal tailored to your group.",
        inquiryId=inquiry.id
    )
