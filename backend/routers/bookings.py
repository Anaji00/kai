from fastapi import APIRouter, Depends, HTTPException, Query, BackgroundTasks
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime, timezone
import json
import re
import secrets
import logging

from backend.database import get_db, SessionLocal
from backend.models import Booking, ActionDraft
from backend.schemas import (
    BookingCreate,
    BookingResponse,
    BookingLookupResponse,
    SuggestedRetreatPlanSchema,
)
from backend.services.retreats_service import get_retreat_by_slug_or_id, is_paused
from backend.services.email_service import send_booking_confirmation
from backend.dependencies.auth import get_current_admin
from backend.config import settings

logger = logging.getLogger("kai_bookings_router")

router = APIRouter(prefix="/bookings", tags=["Bookings & Sanctuary Reservations"])


def _clean_booking_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


def _one_line(val: Optional[str]) -> str:
    """For names and phone numbers: a line break there could start a new header or record line downstream."""
    return " ".join(_clean_booking_text(val).split())


def generate_reference() -> str:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    chars = "".join(secrets.choice(alphabet) for _ in range(5))
    return f"KAI-{chars}"


def process_booking_sidecar_background(
    ref_code: str,
    retreat_id: str,
    retreat_title: str,
    data_dict: dict,
    retreat_info: dict,
    waiver_signed_by: str,
    waiver_signed_at: str,
):
    """
    Background worker: mirrors client intake to staging for staff review,
    stages booking hold draft, and sends internal alerts to both
    kareena@grandtravelcruise.com & armaan@grandtravelcruise.com.
    AI thesis/plan generation is reserved for staff on the dedicated portal API.
    """
    from backend.sidecar.models import StagingIntake
    from backend.sidecar.services.messaging import stage_operational_alert

    db = SessionLocal()
    try:
        clinical_dict = {
            "movement_experience": data_dict.get("movementExperience"),
            "passport_valid": data_dict.get("passportValid"),
            "health_notes": data_dict.get("healthNotes"),
            "intentions": data_dict.get("intentions"),
            "waiver_accepted": data_dict.get("waiverAccepted", True),
            "electronic_signature": waiver_signed_by,
            "waiver_signed_at": waiver_signed_at,
        }

        from backend.sidecar.services.clinical_governance_engine import (
            HITLDraftConcurrencyGuard,
            attach_clinical_evaluation,
            intake_snapshot,
        )
        clinical_thesis, clinical_report = attach_clinical_evaluation(
            None, data_dict["fullName"], retreat_id, clinical_dict
        )

        staging_rec = StagingIntake(
            source_ref=ref_code,
            client_name=data_dict["fullName"],
            email=str(data_dict["email"]),
            phone=data_dict.get("phone"),
            sanctuary_slug=retreat_id,
            room_tier=data_dict.get("roomPreference"),
            clinical_profile=clinical_dict,
            consultation_thesis=clinical_thesis,
            status="PENDING_APPROVAL"
        )
        db.add(staging_rec)
        db.commit()
        db.refresh(staging_rec)

        # Stage operational SMS alert for Kareena & Armaan Islam
        stage_operational_alert(
            db=db,
            recipient_phone=settings.OPERATOR_NOTIFICATION_PHONE,
            recipient_name="Kareena & Armaan Islam",
            message_body=(
                f"KAI Reservation Inquiry [{ref_code}]: {data_dict['fullName']} inquired for {retreat_title}. "
                f"Waiver e-signed by '{waiver_signed_by}'. Routed to "
                f"kareena@grandtravelcruise.com & armaan@grandtravelcruise.com."
            ),
            dispatch_type="OPERATIONAL_ALERT"
        )

        # Stage ActionDraft for Booking Hold & Sanctuary CRM commit authorization
        snapshot = intake_snapshot(staging_rec)
        booking_hold_draft = ActionDraft(
            type="booking_hold",
            guest_name=data_dict["fullName"],
            recipient_email="kareena@grandtravelcruise.com, armaan@grandtravelcruise.com",
            target_entity_type="staging_intakes",
            target_entity_id=str(staging_rec.id),
            target_entity_version_hash=HITLDraftConcurrencyGuard.compute_entity_hash(snapshot),
            staged_patch_json=json.dumps({"base": snapshot}, default=str),
            content=(
                f"{'[CLINICAL HOLD] ' if clinical_report.hard_hold else ''}Booking request: {data_dict['fullName']} [{ref_code}]\n"
                f"Retreat: {retreat_title}\n"
                f"Room: {data_dict.get('roomPreference')}\n"
                f"Waiver signed by: {waiver_signed_by} ({waiver_signed_at})\n"
                f"Health notes: {data_dict.get('healthNotes') or 'none given'}\n"
                f"Wants from the trip: {data_dict.get('intentions') or 'none given'}\n\n"
                f"Approving adds the guest and the booking to the CRM."
            ),
            status="pending_review"
        )
        db.add(booking_hold_draft)
        db.commit()
    except Exception as e:
        logger.error(f"Error in background intake staging: {e}")
    finally:
        db.close()

    # Dispatch email alerts to both kareena@grandtravelcruise.com & armaan@grandtravelcruise.com
    try:
        booking_dict = {
            "reference_code": ref_code,
            "retreat_id": retreat_id,
            "full_name": data_dict["fullName"],
            "email": str(data_dict["email"]),
            "phone": data_dict.get("phone"),
            "room_preference": data_dict.get("roomPreference"),
            "movement_experience": data_dict.get("movementExperience"),
            "passport_valid": data_dict.get("passportValid"),
            "health_notes": data_dict.get("healthNotes"),
            "intentions": data_dict.get("intentions"),
            "waiver_signed_by": waiver_signed_by,
            "waiver_signed_at": waiver_signed_at,
        }
        send_booking_confirmation(booking_dict, retreat_info)
    except Exception as e:
        logger.error(f"Error sending booking confirmation email: {e}")


def _duplicate_booking_response(existing: Booking, data: BookingCreate) -> BookingResponse:
    """The reply for a retried submission. A reference reused with another email is refused."""
    if existing.email.lower() != str(data.email).lower():
        raise HTTPException(status_code=409, detail="This booking reference is already in use.")
    return BookingResponse(
        success=True,
        message=f"Your reservation inquiry for {existing.retreat_title} has already been received.",
        bookingReference=existing.reference_code,
        retreatTitle=existing.retreat_title,
        status=existing.status,
        createdAt=existing.created_at,
        suggestedPlan=None,
        waiverSignedBy=_one_line(data.electronicSignature or data.fullName),
        routedEmails=list(settings.FOUNDER_INQUIRY_EMAILS),
    )


@router.post("", response_model=BookingResponse, status_code=201)
def create_booking(
    data: BookingCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """
    Client-facing reservation inquiry submission with liability waiver & e-signature validation.
    Routes inquiry notifications to kareena@grandtravelcruise.com and armaan@grandtravelcruise.com.
    """
    retreat = get_retreat_by_slug_or_id(data.retreatId, db=db)
    retreat_title = retreat["title"] if retreat else data.retreatId

    norm_client_ref = data.clientReference.strip().upper() if data.clientReference else None
    if norm_client_ref:
        existing = db.query(Booking).filter(Booking.reference_code == norm_client_ref).first()
        if existing:
            return _duplicate_booking_response(existing, data)

    if retreat and is_paused(retreat["id"]):
        raise HTTPException(status_code=409, detail="This retreat is not open for booking right now. Please choose Cozumel, Puerto Vallarta or a private group.")

    ref_code = norm_client_ref or generate_reference()
    while not norm_client_ref and db.query(Booking).filter(Booking.reference_code == ref_code).first():
        ref_code = generate_reference()

    clean_full_name = _one_line(data.fullName) or "Valued Guest"
    clean_email = str(data.email).strip().lower()
    clean_phone = _one_line(data.phone) or None
    clean_health = _clean_booking_text(data.healthNotes)
    clean_intentions = _clean_booking_text(data.intentions) or None
    waiver_signed_by = _one_line(data.electronicSignature) or clean_full_name
    waiver_signed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    waiver_stamp = f"[Waiver E-Signed by: {waiver_signed_by} on {waiver_signed_at}]"
    stored_health_notes = f"{clean_health}\n{waiver_stamp}".strip()

    new_booking = Booking(
        reference_code=ref_code,
        retreat_id=data.retreatId,
        retreat_title=retreat_title,
        full_name=clean_full_name,
        email=clean_email,
        phone=clean_phone,
        room_preference=data.roomPreference,
        movement_experience=data.movementExperience,
        passport_valid=data.passportValid,
        health_notes=stored_health_notes,
        intentions=clean_intentions,
        status="pending_review"
    )
    db.add(new_booking)
    try:
        db.commit()
    except IntegrityError:
        # A simultaneous retry of the same submission won the insert.
        db.rollback()
        existing = db.query(Booking).filter(Booking.reference_code == ref_code).first()
        if not existing:
            raise
        return _duplicate_booking_response(existing, data)
    db.refresh(new_booking)
    created_at = new_booking.created_at
    # The staging & alert pipeline opens its own session; return the request connection first.
    db.close()

    retreat_info = retreat if retreat else {"title": retreat_title, "dates": "Dates to be confirmed"}
    data_dict = data.model_dump() if hasattr(data, "model_dump") else data.dict()
    data_dict["fullName"] = clean_full_name
    data_dict["email"] = clean_email
    data_dict["phone"] = clean_phone
    data_dict["healthNotes"] = clean_health or None
    data_dict["intentions"] = clean_intentions

    # Run synchronously so serverless runtimes (e.g. Vercel Python) cannot freeze/drop
    # CRM staging rows or founder confirmation emails after returning 201.
    process_booking_sidecar_background(
        ref_code=ref_code,
        retreat_id=data.retreatId,
        retreat_title=retreat_title,
        data_dict=data_dict,
        retreat_info=retreat_info,
        waiver_signed_by=waiver_signed_by,
        waiver_signed_at=waiver_signed_at,
    )

    return BookingResponse(
        success=True,
        message=(
            f"Thank you, {clean_full_name}. Your reservation inquiry for {retreat_title} has been received and "
            f"delivered directly to Kareena Islam & Armaan Islam. We will personally review your details and "
            f"reach out within 24–48 hours."
        ),
        bookingReference=ref_code,
        retreatTitle=retreat_title,
        status="pending_review",
        createdAt=created_at,
        suggestedPlan=None,
        waiverSignedBy=waiver_signed_by,
        waiverSignedAt=waiver_signed_at,
        routedEmails=list(settings.FOUNDER_INQUIRY_EMAILS),
    )


@router.get("/{reference_code}", response_model=BookingLookupResponse)
def get_booking_by_reference(
    reference_code: str,
    email: str = Query(..., description="Email address on the reservation (required to prove ownership)"),
    db: Session = Depends(get_db)
):
    """Lookup reservation details and cohort status by reference code plus the guest's email."""
    booking = db.query(Booking).filter(Booking.reference_code == reference_code.upper()).first()
    if not booking or booking.email.lower() != email.strip().lower():
        raise HTTPException(status_code=404, detail="No reservation matches that reference code and email.")

    return BookingLookupResponse(
        referenceCode=booking.reference_code,
        retreatId=booking.retreat_id,
        retreatTitle=booking.retreat_title,
        fullName=booking.full_name,
        email=booking.email,
        roomPreference=booking.room_preference,
        status=booking.status,
        createdAt=booking.created_at
    )


@router.get("", response_model=List[BookingLookupResponse], dependencies=[Depends(get_current_admin)])
def list_bookings(
    retreat_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """Admin endpoint to list all sanctuary bookings and applications."""
    query = db.query(Booking)
    if retreat_id:
        query = query.filter(Booking.retreat_id == retreat_id)
    if status:
        query = query.filter(Booking.status == status)

    bookings = query.order_by(Booking.created_at.desc()).all()
    return [
        BookingLookupResponse(
            referenceCode=b.reference_code,
            retreatId=b.retreat_id,
            retreatTitle=b.retreat_title,
            fullName=b.full_name,
            email=b.email,
            roomPreference=b.room_preference,
            status=b.status,
            createdAt=b.created_at
        )
        for b in bookings
    ]
