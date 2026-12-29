"""
KAI Wellness Retreats - Guest Sanctuary Companion API Router
Public-facing guest portal endpoints authenticated via magic-link tokens.
NO admin auth required for guest companion views — guests access their own retreat data only.
Two-way interactions strictly stage ActionDrafts for Kareena's 1-click authorization (Zero Autonomous Writes).
"""

import logging
import math
import os
import re
from pathlib import Path
from fastapi import APIRouter, HTTPException, Query, Depends, Request, Response, UploadFile, File, Form
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy.orm import Session
from typing import Optional, List, Dict, Any

from backend.config import settings
from backend.database import get_db
from backend.sidecar.models import StagingIntake, CRMTrip, CRMClient, GuestDocumentBlob
from backend.models import ActionDraft, Booking
from sqlalchemy import or_
import uuid
import secrets
from datetime import datetime, timedelta, timezone
from backend.sidecar.services.guest_profile import trim_activity_log
from backend.sidecar.services.crm_ledger import (
    FROZEN_TRIP_STATUSES,
    compute_trip_paid,
    ledger_history,
    load_trip_for_update,
    refresh_trip_balance,
)
from backend.sidecar.services.guest_portal_service import (
    get_guest_portal_data,
    validate_guest_token,
    create_demo_guest_token,
    generate_guest_magic_token,
    record_guest_somatic_pulse,
    get_guest_somatic_pulses,
    submit_guest_flight_update,
    submit_guest_dietary_update,
    revoke_guest_token,
    consume_guest_token,
    create_verified_guest_session,
)
from backend.sidecar.services.automation_generators import generate_guest_companion_invitation_draft
from backend.routers.auth import secure_cookies
from backend.dependencies.auth import (
    GuestPrincipal,
    bearer_token,
    client_ip,
    enforce_csrf,
    get_current_admin,
    get_current_guest,
    get_optional_guest,
    require_guest_owner,
)
from backend.services.auth_service import (
    GUEST_COOKIE,
    GUEST_CSRF_COOKIE,
    attempts_exceeded,
    create_guest_token,
    decode_token,
    AuthError,
    generate_csrf_token,
    issue_guest_otp,
    normalize_email,
    record_attempt,
    send_guest_otp_email,
    verify_guest_otp,
)

logger = logging.getLogger("kai_guest_portal_router")

router = APIRouter(prefix="/guest-portal", tags=["Guest Sanctuary Companion"])
auth_router = APIRouter(prefix="/api/auth/guest", tags=["Guest Authentication"])


# ──── Request Schemas ────

class GuestFlightUpdateRequest(BaseModel):
    token: Optional[str] = Field(None, description="Magic-link guest token, when not using a guest session")
    flight_number: str = Field(..., min_length=2, max_length=64, description="Flight number, e.g. UA 142 or AA 1083")
    delay_minutes: int = Field(0, ge=0, le=1440, description="Estimated flight delay in minutes (0-1440)")
    gate: Optional[str] = Field(None, max_length=32, description="Arrival or departure gate")
    notes: Optional[str] = Field(None, max_length=1000, description="Additional traveler notes")

    @field_validator("flight_number")
    @classmethod
    def validate_flight_number(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("Please provide a valid flight number.")
        return cleaned


class GuestDietaryUpdateRequest(BaseModel):
    token: Optional[str] = Field(None, description="Magic-link guest token, when not using a guest session")
    dietary_tags: List[str] = Field(default_factory=list, max_length=30, description="e.g. Gluten-Free, Plant-Based, Low-FODMAP")
    allergies: Optional[str] = Field(None, max_length=500, description="Severe food allergies (nuts, shellfish, etc.)")
    special_chef_notes: Optional[str] = Field(None, max_length=1000, description="Notes for private villa chef")


class GuestSomaticPulseRequest(BaseModel):
    token: Optional[str] = Field(None, description="Magic-link guest token, when not using a guest session")
    day_number: int = Field(1, ge=1, le=14, description="Retreat day number")
    phase: str = Field("MORNING_AWAKENING", description="MORNING_AWAKENING or EVENING_STILLNESS")
    restorative_sleep_score: int = Field(8, ge=1, le=10, description="Self-reported sleep quality (1-10)")
    nervous_system_ease: int = Field(8, ge=1, le=10, description="Nervous system calm & vagal ease (1-10)")
    vagal_tone_descriptor: Optional[str] = Field("Calm & Grounded", max_length=200, description="Subjective somatic feeling")
    private_reflection_notes: Optional[str] = Field(None, max_length=2000, description="Private journal reflection")

    @field_validator("phase")
    @classmethod
    def validate_phase(cls, v: str) -> str:
        norm = v.strip().upper()
        if norm not in ("MORNING_AWAKENING", "EVENING_STILLNESS"):
            raise ValueError("Phase must be MORNING_AWAKENING or EVENING_STILLNESS.")
        return norm


class RevokeTokenRequest(BaseModel):
    token: str


class GuestProposalApproveRequest(BaseModel):
    ref: str = Field(..., description="Sanctuary trip reference ID (kai_trp_... or id)")
    guest_email: EmailStr = Field(..., description="Email on the reservation to verify guest identity")
    payment_preference: str = Field(
        "VAX_HOST_AGENCY_CALL",
        description="Preferred offline settlement method: VAX_HOST_AGENCY_CALL, BANK_WIRE_ACH, or CORPORATE_WIRE",
    )
    e_signature: str = Field(..., description="Legal electronic signature")
    agreed_to_terms: bool = Field(True, description="Consent to sanctuary booking terms and cancellation policy")
    selected_room_tier: Optional[str] = Field(None, description="Optional self-service suite tier selected by guest")
    custom_total_investment: Optional[float] = Field(None, description="Updated total investment if suite tier upgraded")
    flight_number: Optional[str] = Field(None, max_length=64, description="Optional arrival flight number for check-in")
    origin_airport: Optional[str] = Field(None, max_length=16, description="Optional departure airport code")
    dietary_notes: Optional[str] = Field(None, max_length=500, description="Optional dietary preferences or allergies")
    # Legacy optional fields kept for backwards compatibility; never used to charge or vault cards
    cardholder_name: Optional[str] = None
    billing_postal_code: Optional[str] = None
    card_last4: Optional[str] = None
    card_brand: Optional[str] = None


class GuestAccessRequest(BaseModel):
    email: EmailStr
    booking_reference: str = Field(..., min_length=4, max_length=64)


class GuestVerifyRequest(BaseModel):
    email: Optional[EmailStr] = None
    booking_reference: Optional[str] = Field(None, max_length=64)
    otp: Optional[str] = Field(None, min_length=6, max_length=6)
    magic_token: Optional[str] = Field(None, max_length=256)


# ──── Guest Authentication ────

def _guest_cookie_secure(request: Request) -> bool:
    return secure_cookies(request)


def _set_guest_cookies(request: Request, response: Response, guest_id: str, email: str, session_id: str, slug: str, expires_at: datetime) -> None:
    max_age = max(int((expires_at - datetime.now(timezone.utc)).total_seconds()), 0)
    response.set_cookie(
        GUEST_COOKIE, create_guest_token(guest_id, email, session_id, [slug], expires_at),
        max_age=max_age, httponly=True, secure=_guest_cookie_secure(request), samesite="lax", path="/",
    )
    response.set_cookie(
        GUEST_CSRF_COOKIE, generate_csrf_token(session_id),
        max_age=max_age, httponly=False, secure=_guest_cookie_secure(request), samesite="lax", path="/",
    )


def _find_guest_booking(db: Session, email: str, reference: str):
    """Matches email and booking/proposal reference together; returns (booking, intake, crm_trip)."""
    raw_ref = reference.strip()
    upper_ref = raw_ref.upper()
    lower_ref = raw_ref.lower()

    booking = db.query(Booking).filter(
        or_(Booking.reference_code == upper_ref, Booking.reference_code == raw_ref)
    ).first()
    if booking and normalize_email(booking.email) != email:
        booking = None

    intake = db.query(StagingIntake).filter(
        or_(StagingIntake.source_ref == upper_ref, StagingIntake.source_ref == raw_ref)
    ).first()
    if intake and normalize_email(intake.email) != email:
        intake = None

    crm_trip = db.query(CRMTrip).filter(
        or_(
            CRMTrip.crm_trip_id == raw_ref,
            CRMTrip.crm_trip_id == lower_ref,
            CRMTrip.id == raw_ref,
            CRMTrip.id == lower_ref,
        )
    ).first()
    if crm_trip and normalize_email(crm_trip.client_email or "") != email:
        crm_trip = None

    return booking, intake, crm_trip


@auth_router.post("/request-access")
def request_guest_access(payload: GuestAccessRequest, request: Request, db: Session = Depends(get_db)):
    """Emails a one-time code when email and reference match. The reply never reveals whether they did."""
    email = normalize_email(payload.email)
    reference = payload.booking_reference.strip().upper()
    ip_key = f"guest-request-ip:{client_ip(request)}"
    email_key = f"guest-request-email:{email}"
    if attempts_exceeded(db, ip_key, 20) or attempts_exceeded(db, email_key, 5):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait a few minutes and try again.")
    record_attempt(db, ip_key)
    record_attempt(db, email_key)

    booking, intake, crm_trip = _find_guest_booking(db, email, payload.booking_reference)
    if booking or intake or crm_trip:
        code = issue_guest_otp(db, email, reference)
        send_guest_otp_email(email, code)
    return {"success": True, "message": "If those details match a reservation, an access code is on its way."}


@auth_router.post("/verify")
def verify_guest_access(payload: GuestVerifyRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    """Exchanges a one-time code, or an operator-issued magic link, for a guest session cookie."""
    ip_key = f"guest-verify-ip:{client_ip(request)}"
    if attempts_exceeded(db, ip_key, 20):
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait a few minutes and try again.")
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.GUEST_SESSION_EXPIRE_HOURS)

    if payload.magic_token:
        session = consume_guest_token(payload.magic_token, db)
        if not session:
            record_attempt(db, ip_key)
            raise HTTPException(status_code=401, detail="This link has expired or was already used. Please request a new access code.")
        guest_id = session.get("intake_id") or session["id"]
        rec = create_verified_guest_session(
            db, guest_id, session["client_name"], session["email"], session["sanctuary_slug"], session["room_tier"], expires_at,
            flight_request=session["flight_request"], wellness_profile=session["wellness_profile"],
        )
        _set_guest_cookies(request, response, guest_id, session["email"], rec.id, session["sanctuary_slug"], expires_at)
        return {"success": True, "guest_id": guest_id, "guest_name": session["client_name"]}

    if not (payload.email and payload.booking_reference and payload.otp):
        raise HTTPException(status_code=422, detail="Email, booking reference and access code are required.")

    email = normalize_email(payload.email)
    reference = payload.booking_reference.strip().upper()
    if not verify_guest_otp(db, email, reference, payload.otp):
        record_attempt(db, ip_key)
        raise HTTPException(status_code=401, detail="That code is incorrect or has expired.")
    booking, intake, crm_trip = _find_guest_booking(db, email, payload.booking_reference)
    if not booking and not intake and not crm_trip:
        raise HTTPException(status_code=401, detail="That code is incorrect or has expired.")

    if intake:
        guest_id = str(intake.id)
        slug = intake.sanctuary_slug or "general"
        name = intake.client_name
        room = intake.room_tier
    elif crm_trip:
        guest_id = str(crm_trip.id)
        slug = crm_trip.sanctuary_slug or "general"
        name = crm_trip.client_name
        room = crm_trip.room_tier
    else:
        guest_id = f"booking-{booking.id}"
        slug = booking.retreat_id or "general"
        name = booking.full_name
        room = booking.room_preference
    rec = create_verified_guest_session(
        db, guest_id, name, email, slug, room, expires_at,
        flight_request=intake.flight_request if intake else crm_trip.smart_flight if crm_trip else None,
        wellness_profile=intake.wellness_profile if intake else None,
    )
    _set_guest_cookies(request, response, guest_id, email, rec.id, slug, expires_at)
    return {"success": True, "guest_id": guest_id, "guest_name": name}


@auth_router.post("/logout")
def guest_logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Ends the guest session on the server and clears its cookies."""
    bearer = bearer_token(request)
    token = bearer or request.cookies.get(GUEST_COOKIE)
    if token:
        try:
            claims = decode_token(token, "guest")
        except AuthError:
            claims = None
        if claims:
            if not bearer:
                enforce_csrf(request, claims["sid"], GUEST_CSRF_COOKIE)
            from backend.sidecar.models import GuestPortalSession
            rec = db.query(GuestPortalSession).filter(GuestPortalSession.id == claims["sid"]).first()
            if rec:
                rec.is_revoked = True
                db.commit()
    for name in (GUEST_COOKIE, GUEST_CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=_guest_cookie_secure(request), httponly=name == GUEST_COOKIE, samesite="lax")
    return {"success": True}


# ──── Endpoints ────

@router.post("/generate-token", dependencies=[Depends(get_current_admin)])
def generate_portal_token(
    intake_id: str = Query(..., description="Staging intake ID"),
    auto_stage_invitation: bool = Query(True, description="Whether to automatically stage a companion invitation draft"),
    db: Session = Depends(get_db)
):
    """
    Generates a personalized magic link token for a confirmed guest intake.
    Optionally stages a companion invitation draft in /portal/drafts for Kareena's 1-click dispatch.
    """
    intake = db.query(StagingIntake).filter(StagingIntake.id == intake_id).first()
    if not intake:
        raise HTTPException(status_code=404, detail="Intake not found")

    result = generate_guest_magic_token(
        intake_id=intake.id,
        client_name=intake.client_name,
        email=intake.email,
        sanctuary_slug=intake.sanctuary_slug or "cozumel-2027",
        room_tier=intake.room_tier or "Private Villa Sanctuary",
        flight_request=intake.flight_request,
        wellness_profile=intake.wellness_profile,
        db=db,
    )

    draft_info = None
    if auto_stage_invitation:
        try:
            draft = generate_guest_companion_invitation_draft(
                db=db,
                guest_name=intake.client_name,
                email=intake.email,
                phone=intake.phone,
                portal_url=result["portal_url"],
                sanctuary_name=(intake.sanctuary_slug or "cozumel-2027").replace("-", " ").title(),
                sanctuary_slug=intake.sanctuary_slug or "cozumel-2027",
            )
            draft_info = {"draft_id": draft.id, "type": draft.type, "status": draft.status}
        except Exception as e:
            logger.warning(f"Could not auto-stage companion invitation draft: {e}")

    return {
        "message": f"Guest magic-link generated for {intake.client_name}",
        "invitation_draft": draft_info,
        **result,
    }


@router.get("/me")
def get_my_retreat(
    token: Optional[str] = Query(None, description="Magic-link guest token, when not using a guest session"),
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db)
):
    """
    Returns the full guest companion portal payload for an authenticated guest.
    Includes sanctuary details, live weather, daily somatic schedule, chauffeur info,
    flight status, packing list, and personalized wellness focus.
    
    Privacy: Zero clinical notes, zero internal CRM keys, zero financial figures exposed.
    """
    data = get_guest_portal_data(token, db=db, guest_session=guest.session if guest else None)
    if not data:
        raise HTTPException(
            status_code=401,
            detail="This magic link has expired or is invalid. Please contact your KAI concierge for a new link."
        )
    return data


@router.get("/validate")
def validate_token(
    token: Optional[str] = Query(None, description="Magic-link guest token, when not using a guest session"),
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db)
):
    """Lightweight validation — returns guest name and sanctuary if the session or token is valid."""
    session = guest.session if guest else (validate_guest_token(token, db=db) if token else None)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired token.")
    return {
        "valid": True,
        "guest_name": session["client_name"],
        "sanctuary_slug": session["sanctuary_slug"],
        "expires_at": session["expires_at"],
    }


@router.get("/dossier/{guest_id}")
def get_guest_dossier(
    guest_id: str,
    guest: GuestPrincipal = Depends(get_current_guest),
    db: Session = Depends(get_db)
):
    """A guest's own retreat dossier. Any other guest gets 403."""
    require_guest_owner(guest, guest_id)
    data = get_guest_portal_data(None, db=db, guest_session=guest.session)
    if not data:
        raise HTTPException(status_code=401, detail="Your session has ended. Please verify your access code again.")
    return data


@router.post("/demo-token", dependencies=[Depends(get_current_admin)])
def create_demo_token(db: Session = Depends(get_db)):
    """
    Creates a demo guest magic-link token for development and preview.
    In production, tokens are generated from the operator portal after CRM confirmation.
    """
    if settings.is_public_deployment:
        raise HTTPException(status_code=404, detail="Demo tokens are disabled in production.")
    result = create_demo_guest_token(db=db)
    return {
        "message": "Demo guest token created. Use the portal_url to access the guest companion.",
        **result,
    }


@router.post("/flight-update")
def post_flight_update(
    payload: GuestFlightUpdateRequest,
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db)
):
    """
    Allows a traveling guest to report an updated flight arrival or gate change.
    MANDATORY GOVERNANCE: Stages an ActionDraft for Grand Travel chauffeur recalibration.
    Zero autonomous writes directly to production.
    """
    try:
        res = submit_guest_flight_update(
            token=payload.token,
            guest_session=guest.session if guest else None,
            flight_number=payload.flight_number,
            delay_minutes=payload.delay_minutes,
            gate=payload.gate,
            notes=payload.notes,
            db=db,
        )
        return res
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        logger.error(f"Flight update error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to process flight update.")


@router.post("/dietary-update")
def post_dietary_update(
    payload: GuestDietaryUpdateRequest,
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db)
):
    """
    Allows a guest to refine their dietary preferences and food allergies.
    Stages an ActionDraft for Nurse Kareena to verify before updating the chef's briefing.
    """
    try:
        res = submit_guest_dietary_update(
            token=payload.token,
            guest_session=guest.session if guest else None,
            dietary_tags=payload.dietary_tags,
            allergies=payload.allergies,
            special_chef_notes=payload.special_chef_notes,
            db=db,
        )
        return res
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        logger.error(f"Dietary update error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to process culinary refinement.")


@router.post("/pulse")
def post_somatic_pulse(
    payload: GuestSomaticPulseRequest,
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db)
):
    """
    Logs an in-stay subjective somatic pulse (sleep restorativeness, autonomic calm).
    Stored in database and feeds directly into Clinical Copilot and 30-day continuity arcs.
    """
    try:
        res = record_guest_somatic_pulse(
            token=payload.token,
            guest_session=guest.session if guest else None,
            day_number=payload.day_number,
            phase=payload.phase,
            restorative_sleep_score=payload.restorative_sleep_score,
            nervous_system_ease=payload.nervous_system_ease,
            vagal_tone_descriptor=payload.vagal_tone_descriptor,
            private_reflection_notes=payload.private_reflection_notes,
            db=db,
        )
        return {
            "status": "success",
            "message": "Somatic reflection recorded with care.",
            "pulse": res,
        }
    except ValueError as e:
        raise HTTPException(status_code=401, detail=str(e))
    except Exception as e:
        logger.error(f"Pulse recording error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Failed to record somatic pulse.")


@router.get("/pulses/{intake_id}", dependencies=[Depends(get_current_admin)])
def get_intake_pulses(
    intake_id: str,
    db: Session = Depends(get_db)
):
    """Operator endpoint: Returns all recorded somatic pulses for a guest intake."""
    pulses = get_guest_somatic_pulses(intake_id, db=db)
    return {"intake_id": intake_id, "pulses": pulses, "count": len(pulses)}


class GuestSelfServiceCheckinRequest(BaseModel):
    token: Optional[str] = Field(None, description="Magic-link guest token, when not using a guest session")
    flight_number: Optional[str] = Field(None, max_length=64)
    airline: Optional[str] = Field(None, max_length=64)
    departure_airport: Optional[str] = Field(None, max_length=16)
    arrival_time: Optional[str] = Field(None, max_length=64)
    passport_expiry: Optional[str] = Field(None, max_length=32)
    passport_issuing_country: Optional[str] = Field(None, max_length=64)
    emergency_contact_name: Optional[str] = Field(None, max_length=128)
    emergency_contact_phone: Optional[str] = Field(None, max_length=40)
    emergency_contact_relation: Optional[str] = Field(None, max_length=64)
    dietary_requirements: Optional[str] = Field(None, max_length=500)
    allergies: Optional[str] = Field(None, max_length=500)
    e_signature_waiver: Optional[str] = Field(None, max_length=128)
    waiver_agreed: bool = False
    seeking_roommate: Optional[bool] = None
    roommate_preferences: Optional[str] = Field(None, max_length=256)


@router.post("/self-service-checkin")
def submit_guest_self_service_checkin(
    payload: GuestSelfServiceCheckinRequest,
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db),
):
    """
    Two-way Guest Self-Service Check-In from /my-retreat -> CRM.
    Allows an authenticated guest to submit flight arrival, passport expiration,
    emergency contact, dietary allergies, roommate preference, and liability e-waiver.
    Syncs cleanly into CRMClient/CRMTrip AND stages an advisor review ActionDraft.
    """
    session = guest.session if guest else (validate_guest_token(payload.token, db=db) if payload.token else None)
    if not session:
        raise HTTPException(status_code=401, detail="Invalid or expired guest session.")

    guest_email = normalize_email(session.get("email") or "")
    guest_name = session.get("client_name") or "Honored Guest"
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    client = db.query(CRMClient).filter(CRMClient.email == guest_email).first()
    if not client and guest_email:
        # Match case-insensitively before creating a new record (avoid duplicate profiles)
        from sqlalchemy import func as sa_func
        client = db.query(CRMClient).filter(sa_func.lower(CRMClient.email) == guest_email).first()
    if not client and guest_email:
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{secrets.token_hex(6)}",
            full_name=guest_name,
            email=guest_email,
            tags=["KAI_GUEST", "SELF_SERVICE_CHECKIN"],
            source="GUEST_PORTAL_SELF_SERVICE",
        )
        db.add(client)
        db.flush()

    updated_fields: List[str] = []
    if client:
        if payload.passport_expiry:
            client.passport_expiry = payload.passport_expiry.strip()
            try:
                exp_dt = datetime.strptime(client.passport_expiry[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
                client.passport_valid_6mo = (exp_dt - now).days >= 180
            except Exception:
                pass
            updated_fields.append("Passport Expiry")
        if payload.passport_issuing_country:
            client.passport_issuing_country = payload.passport_issuing_country.strip()
        if payload.emergency_contact_name or payload.emergency_contact_phone:
            ec = dict(client.emergency_contact or {})
            if payload.emergency_contact_name:
                ec["name"] = payload.emergency_contact_name.strip()
            if payload.emergency_contact_phone:
                ec["phone"] = payload.emergency_contact_phone.strip()
            if payload.emergency_contact_relation:
                ec["relation"] = payload.emergency_contact_relation.strip()
            client.emergency_contact = ec
            updated_fields.append("Emergency Contact")
        if payload.dietary_requirements or payload.allergies:
            combined = ", ".join(p.strip() for p in [payload.dietary_requirements or "", f"Allergies: {payload.allergies}" if payload.allergies else ""] if p.strip())
            if combined:
                client.dietary_requirements = combined
                updated_fields.append("Dietary & Allergies")
        if payload.waiver_agreed and payload.e_signature_waiver and payload.e_signature_waiver.strip():
            client.waiver_status = "SIGNED"
            client.waiver_signed_at = now
            updated_fields.append("Liability Waiver E-Signed")
        if payload.seeking_roommate is not None:
            client.seeking_roommate = payload.seeking_roommate
            updated_fields.append("Roommate Preference")
        if payload.roommate_preferences is not None:
            client.roommate_preferences = payload.roommate_preferences.strip()

        act = list(client.activity_log or [])
        act.insert(0, {
            "id": f"act_{uuid.uuid4().hex[:8]}",
            "category": "GUEST_SELF_SERVICE",
            "summary": f"Guest submitted self-service check-in ({', '.join(updated_fields) or 'Details updated'})",
            "details": f"Waiver signature: {payload.e_signature_waiver or '—'} | Flight: {payload.flight_number or '—'}",
            "operator_name": guest_name,
            "timestamp": now_iso,
        })
        client.activity_log = act

    # Sync flight details onto the guest's latest active CRMTrip
    trip = None
    if client:
        trip = (
            db.query(CRMTrip)
            .filter(CRMTrip.client_id == client.id, CRMTrip.status.notin_(["CANCELLED"]))
            .order_by(CRMTrip.created_at.desc())
            .first()
        )
    if trip and (payload.flight_number or payload.airline or payload.departure_airport or payload.arrival_time):
        sf = dict(trip.smart_flight or {})
        if payload.flight_number:
            sf["flight_number"] = payload.flight_number.strip().upper()
        if payload.airline:
            sf["airline"] = payload.airline.strip()
        if payload.departure_airport:
            sf["departure_airport"] = payload.departure_airport.strip().upper()
        if payload.arrival_time:
            sf["arrival_time"] = payload.arrival_time.strip()
        sf["submitted_via_guest_portal"] = True
        sf["updated_at"] = now_iso
        trip.smart_flight = sf
        updated_fields.append("Flight Arrival")

        tl = list(trip.activity_timeline or [])
        tl.append({
            "event": "GUEST_CHECKIN_SYNC",
            "title": "Guest Self-Service Pre-Departure Check-In Synced",
            "timestamp": now_iso,
            "operator": guest_name,
            "notes": f"Updated: {', '.join(updated_fields)}",
        })
        trip.activity_timeline = tl

    draft = ActionDraft(
        type="guest_self_service_sync",
        guest_name=guest_name,
        recipient_email=guest_email or None,
        content=(
            f"[GUEST PORTAL SELF-SERVICE CHECK-IN RECEIVED]\n"
            f"Guest: {guest_name} ({guest_email})\n"
            f"Updated Fields: {', '.join(updated_fields) or 'Profile Confirmed'}\n"
            f"Flight: {payload.airline or ''} {payload.flight_number or '—'} from {payload.departure_airport or '—'} (Arriving: {payload.arrival_time or '—'})\n"
            f"Passport Expiry: {payload.passport_expiry or '—'} ({payload.passport_issuing_country or '—'})\n"
            f"Emergency Contact: {payload.emergency_contact_name or '—'} ({payload.emergency_contact_phone or '—'})\n"
            f"Dietary/Allergies: {payload.dietary_requirements or '—'} / {payload.allergies or 'None'}\n"
            f"Waiver E-Signed: {'YES (' + payload.e_signature_waiver.strip() + ')' if (payload.waiver_agreed and payload.e_signature_waiver) else 'No'}\n"
            f"Seeking Roommate: {payload.seeking_roommate}"
        ),
        status="pending_review",
        target_entity_type="crm_clients",
        target_entity_id=client.id if client else None,
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "updated_fields": updated_fields,
        "waiver_status": getattr(client, "waiver_status", "PENDING") if client else "PENDING",
        "passport_valid_6mo": getattr(client, "passport_valid_6mo", True) if client else True,
        "draft_id": draft.id,
        "message": "Your pre-departure details have been synced with Kareena & Armaan's concierge desk.",
    }


@router.post("/revoke-token", dependencies=[Depends(get_current_admin)])
def post_revoke_token(
    payload: RevokeTokenRequest,
    db: Session = Depends(get_db)
):
    """Operator endpoint: Revokes an active guest magic link."""
    success = revoke_guest_token(payload.token, db=db)
    return {"revoked": success}



# ──── Interactive Client Proposal & Deposit Authorization Endpoints (Native KAI CRM) ────


def _mask_email(email: Optional[str]) -> str:
    """Masks an email address for public proposal display so ownership checks cannot be scraped from GET /proposal."""
    raw = (email or "").strip()
    if "@" not in raw:
        return ""
    local, domain = raw.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "*" * max(1, len(local) - 1) if local else "*"
    else:
        masked_local = local[0] + "***" + local[-1]
    return f"{masked_local}@{domain}"


# Anyone holding a proposal link can read this feed, and the stored timeline also carries staff notes and clinical
# entries. Only these events are shown, with fixed wording, so nothing typed by staff can reach the page.
_GUEST_TIMELINE_TITLES = {
    "PROPOSAL_CREATED": "Your proposal was prepared",
    "TRIP_CREATED": "Your booking was created",
    "PROPOSAL_VIEWED": "Proposal opened",
    "SUITE_SELECTED": "Suite selected",
    "PROPOSAL_SIGNED": "Proposal signed",
    "PAYMENT_RECORDED": "Payment received",
    "SUITE_UPGRADE": "Suite updated",
    "FLIGHT_DELAY": "Arrival time updated",
    "GUEST_CHECKIN_SYNC": "Check-in details received",
    "WAITLIST_PROMOTED": "A place opened for you",
}
_GUEST_FLIGHT_FIELDS = (
    "airline", "flight_number", "departure_airport", "arrival_airport", "departure_time", "arrival_time",
    "cabin_class", "live_status", "delay_minutes", "new_eta",
)


def _guest_timeline(timeline: Any) -> List[Dict[str, Any]]:
    events = timeline if isinstance(timeline, list) else []
    return [
        {
            "event": ev["event"],
            "title": _GUEST_TIMELINE_TITLES[ev["event"]],
            "timestamp": ev.get("timestamp"),
        }
        for ev in events
        if isinstance(ev, dict) and ev.get("event") in _GUEST_TIMELINE_TITLES
    ]


@router.get("/proposal")
def get_guest_proposal(
    ref: str = Query(..., description="Sanctuary trip reference ID (kai_trp_... or id)"),
    db: Session = Depends(get_db)
):
    """
    Public guest-facing proposal fetcher for sanctuary proposals (/my-retreat?ref=kai_trp_...).
    Returns sanitized proposal details: itinerary schedule, suite tier, dates, and financial breakdown.
    Zero internal operator notes or raw CRM keys exposed.
    """
    clean_ref = ref.strip()
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == clean_ref, CRMTrip.crm_trip_id == clean_ref)
    ).first()

    if not trip:
        raise HTTPException(
            status_code=404,
            detail="We could not locate this sanctuary proposal. Please check your reservation link or contact concierge@kaiwellnessretreats.com."
        )

    deposit = trip.deposit_amount or round(trip.total_investment * 0.3, 2)
    balance = trip.final_balance if trip.final_balance is not None else round(trip.total_investment - deposit, 2)

    # Tern CRM Parity: Log proposal view milestone to the trip's living timeline
    now_iso = datetime.now(timezone.utc).isoformat()
    timeline = list(trip.activity_timeline or [])
    last_view = next((item for item in reversed(timeline) if item.get("event") == "PROPOSAL_VIEWED"), None)
    should_log_view = True
    if last_view and "timestamp" in last_view:
        try:
            last_ts = datetime.fromisoformat(last_view["timestamp"])
            if (datetime.now(timezone.utc) - last_ts).total_seconds() < 600:
                should_log_view = False
        except Exception:
            pass
    if should_log_view:
        timeline.append({
            "event": "PROPOSAL_VIEWED",
            "title": "Guest Opened Sanctuary Proposal",
            "description": f"Proposal {trip.crm_trip_id} opened via secure web link.",
            "timestamp": now_iso,
            "badge": "Viewed",
            "actor": "GUEST"
        })
        trip.activity_timeline = timeline
        try:
            db.commit()
        except Exception:
            db.rollback()

    return {
        "success": True,
        "proposal": {
            "ref": trip.crm_trip_id,
            "trip_id": trip.id,
            "guest_name": trip.client_name,
            "guest_email": _mask_email(trip.client_email),
            "title": trip.title,
            "sanctuary_slug": trip.sanctuary_slug,
            "dates": trip.dates,
            "room_tier": trip.room_tier,
            "status": trip.status,
            "total_investment": trip.total_investment,
            "deposit_amount": deposit,
            "deposit_status": trip.deposit_status,
            "final_balance": balance,
            "final_balance_status": trip.final_balance_status,
            "currency": trip.currency or "USD",
            "payment_terms": trip.payment_terms or "30% non-refundable deposit upon proposal approval to secure suite. The remaining 70% is due 60 days before the retreat.",
            "itinerary_blocks": trip.itinerary_blocks or [],
            "smart_flight": {k: v for k, v in (trip.smart_flight or {}).items() if k in _GUEST_FLIGHT_FIELDS},
            "ground_transfer": trip.ground_transfer or {},
            "activity_timeline": _guest_timeline(trip.activity_timeline),
            "created_at": trip.created_at.isoformat() if trip.created_at else None,
        }
    }


@router.post("/proposal/approve")
def approve_guest_proposal(
    payload: GuestProposalApproveRequest,
    db: Session = Depends(get_db)
):
    """
    Guest self-service proposal acceptance, suite confirmation, waiver e-signature,
    and optional arrival check-in (flight & dietary details).

    OFFLINE VAX / WIRE SETTLEMENT GOVERNANCE:
    No card is charged or vaulted online. Signing records the guest's binding terms acceptance
    and preferred offline settlement method (VAX VacationAccess card auth via Grand Travel & Cruise
    or Bank Wire/ACH) and sets deposit_status = 'AWAITING_OFFLINE_SETTLEMENT'.
    Only an authenticated advisor in the CRM marks funds PAID once cleared in VAX or bank wire.
    """
    if not payload.agreed_to_terms:
        raise HTTPException(
            status_code=400,
            detail="You must accept the sanctuary booking terms and cancellation policy to approve your proposal."
        )

    if not payload.e_signature or len(payload.e_signature.strip()) < 2:
        raise HTTPException(
            status_code=400,
            detail="A valid legal e-signature is required to approve your proposal."
        )

    trip = load_trip_for_update(db, payload.ref.strip())

    if not trip:
        raise HTTPException(status_code=404, detail="Sanctuary trip proposal not found.")

    # Verify guest ownership by matching the email address on the reservation
    attempt_key = f"proposal-approve:{trip.id}"
    if attempts_exceeded(db, attempt_key, 10):
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait a few minutes and try again.")
    if normalize_email(str(payload.guest_email)) != normalize_email(trip.client_email or ""):
        record_attempt(db, attempt_key)
        raise HTTPException(
            status_code=403,
            detail="The email address entered does not match the guest email on this reservation."
        )

    trip_status_upper = (trip.status or "").upper()
    if trip_status_upper in FROZEN_TRIP_STATUSES | {"COMPLETED"}:
        raise HTTPException(
            status_code=409,
            detail="This sanctuary proposal is no longer active. Please contact concierge@kaiwellnessretreats.com for assistance.",
        )
    if trip_status_upper in ("WAITLIST", "WAITLIST_PRIORITY"):
        raise HTTPException(
            status_code=409,
            detail="Your reservation is currently on the priority waitlist. We will invite you to confirm as soon as a sanctuary spot opens.",
        )

    # Dynamic Room Option & Suite Tier selection on approval with server-side surcharge floor
    upgrade_surcharges = {
        "private cliffside plunge villa": 3200.0,
        "master penthouse sanctuary": 5500.0,
    }
    is_locked_paid = trip_status_upper == "CONFIRMED" or (trip.deposit_status or "").upper() == "PAID"
    baseline_total = round(float(trip.total_investment or 0.0), 2)
    original_tier_norm = (trip.room_tier or "").strip().lower()
    requested_tier = (payload.selected_room_tier or "").strip()
    requested_tier_norm = requested_tier.lower()
    tier_updated = False

    if requested_tier and not is_locked_paid:
        required_surcharge = 0.0
        if requested_tier_norm in upgrade_surcharges and requested_tier_norm != original_tier_norm:
            current_surcharge = upgrade_surcharges.get(original_tier_norm, 0.0)
            required_surcharge = max(0.0, upgrade_surcharges[requested_tier_norm] - current_surcharge)

        min_required_total = round(baseline_total + required_surcharge, 2)
        if required_surcharge > 0:
            if payload.custom_total_investment is None or not math.isfinite(float(payload.custom_total_investment)):
                raise HTTPException(
                    status_code=400,
                    detail=f"Upgrading to {requested_tier} requires the updated stay investment (${min_required_total:,.2f}).",
                )
            proposed_check = round(float(payload.custom_total_investment), 2)
            if proposed_check < min_required_total:
                raise HTTPException(
                    status_code=400,
                    detail=f"Selected suite upgrade ({requested_tier}) requires a minimum investment of ${min_required_total:,.2f}.",
                )
        trip.room_tier = requested_tier
        tier_updated = True

    if payload.custom_total_investment is not None and not is_locked_paid:
        raw_proposed = float(payload.custom_total_investment)
        if not math.isfinite(raw_proposed) or raw_proposed <= 0 or raw_proposed > 1_000_000:
            raise HTTPException(
                status_code=400,
                detail="Proposed total investment must be a valid finite amount up to $1,000,000.",
            )
        proposed_total = round(raw_proposed, 2)
        if proposed_total < baseline_total:
            raise HTTPException(
                status_code=400,
                detail="Total investment cannot be reduced below the curated proposal baseline.",
            )
        part_paid = compute_trip_paid(trip) > 0
        trip.payment_history = ledger_history(trip)
        trip.total_investment = proposed_total
        trip.deposit_amount = round(trip.total_investment * 0.3, 2)
        if part_paid:
            refresh_trip_balance(trip)
        else:
            trip.final_balance = round(trip.total_investment - trip.deposit_amount, 2)

    agreement_ref = f"AGR-KAI-{secrets.token_hex(4).upper()}"
    signed_timestamp = datetime.now(timezone.utc).isoformat()
    payment_pref = (payload.payment_preference or "VAX_HOST_AGENCY_CALL").strip().upper()
    pref_labels = {
        "VAX_HOST_AGENCY_CALL": "VAX VacationAccess / ALGV Card Payment via Grand Travel Advisor",
        "BANK_WIRE_ACH": "Domestic / International Bank Wire (ACH / SWIFT)",
        "CORPORATE_WIRE": "Corporate / Executive Holding Wire",
    }
    pref_label = pref_labels.get(payment_pref, payment_pref)

    # Persist optional arrival flight details directly onto smart_flight
    if payload.flight_number or payload.origin_airport:
        sf = dict(trip.smart_flight) if isinstance(trip.smart_flight, dict) else {}
        if payload.flight_number:
            sf["flight_number"] = payload.flight_number.strip().upper()
        if payload.origin_airport:
            sf["departure_airport"] = payload.origin_airport.strip().upper()
        trip.smart_flight = sf

    # Update linked client waiver signature & preserve existing allergy/dietary notes
    client_rec = db.query(CRMClient).filter(
        or_(CRMClient.id == trip.client_id, CRMClient.email == trip.client_email)
    ).first()
    if client_rec:
        client_rec.waiver_status = "SIGNED"
        client_rec.waiver_signed_at = datetime.now(timezone.utc)
        if payload.dietary_notes and payload.dietary_notes.strip():
            new_note = payload.dietary_notes.strip()
            existing_diet = (client_rec.dietary_requirements or "").strip()
            if existing_diet and new_note.lower() not in existing_diet.lower():
                client_rec.dietary_requirements = f"{existing_diet}; {new_note}"
            elif not existing_diet:
                client_rec.dietary_requirements = new_note

    # Do NOT mark deposit PAID online — advisor confirms once VAX/wire settles
    if (trip.deposit_status or "").upper() not in ("PAID", "DEPOSIT_PAID", "PARTIALLY_PAID"):
        trip.deposit_status = "AWAITING_OFFLINE_SETTLEMENT"
    if trip.status in ("INQUIRY", "PROPOSED_ITINERARY"):
        trip.status = "PROPOSAL_SIGNED"
    if not trip.final_balance_status or trip.final_balance_status == "PENDING":
        trip.final_balance_status = "SCHEDULED_60D"

    # Append milestone events to trip's living activity timeline (NOT payment_history)
    timeline = list(trip.activity_timeline) if isinstance(trip.activity_timeline, list) else []
    if tier_updated:
        timeline.append({
            "event": "SUITE_SELECTED",
            "title": f"Suite Selection Locked: {trip.room_tier}",
            "description": f"Guest selected {trip.room_tier} (${trip.total_investment:,.2f} {trip.currency}).",
            "timestamp": signed_timestamp,
            "badge": "Suite Tier",
            "actor": "GUEST"
        })
    timeline.append({
        "event": "PROPOSAL_SIGNED",
        "title": "Proposal Signed · Awaiting Offline VAX / Wire Deposit",
        "description": (
            f"Agreement Ref {agreement_ref} e-signed by '{payload.e_signature.strip()}'. "
            f"Preferred settlement: {pref_label} for 30% deposit (${trip.deposit_amount:,.2f} {trip.currency})."
        ),
        "timestamp": signed_timestamp,
        "badge": "Signed",
        "actor": "GUEST"
    })
    trip.activity_timeline = timeline

    alert_content = (
        f"SANCTUARY PROPOSAL SIGNED — AWAITING OFFLINE VAX / WIRE DEPOSIT\n"
        f"Guest: {trip.client_name} ({trip.client_email})\n"
        f"Sanctuary: {trip.title} ({trip.dates})\n"
        f"Suite Tier: {trip.room_tier}\n"
        f"Total Investment: ${trip.total_investment:,.2f} {trip.currency}\n"
        f"30% Deposit Due: ${trip.deposit_amount:,.2f} {trip.currency}\n"
        f"70% Balance Due (60d Prior): ${trip.final_balance:,.2f} {trip.currency}\n"
        f"Preferred Settlement Method: {pref_label}\n"
        f"Agreement Ref: {agreement_ref}\n"
        f"Legal E-Signature: {payload.e_signature.strip()} (Signed: {signed_timestamp})\n"
        f"Arrival Flight Provided: {payload.flight_number or 'Pending'} ({payload.origin_airport or 'Origin TBD'})\n"
        f"Dietary Notes Provided: {payload.dietary_notes or 'No changes noted'}\n\n"
        f"Advisor Next Steps:\n"
        f"1. Collect 30% deposit via VAX VacationAccess or send Grand Travel wire instructions.\n"
        f"2. Log the VAX confirmation # or Wire reference in CRM -> Billing & Folios to mark PAID."
    )
    draft = ActionDraft(
        type="guest_proposal_approval_notification",
        guest_name=trip.client_name,
        recipient_email=trip.client_email,
        content=alert_content,
        status="pending_review",
    )
    db.add(draft)

    db.commit()
    db.refresh(trip)

    return {
        "success": True,
        "message": (
            f"Thank you! Your proposal and suite selection are signed (Ref: {agreement_ref}). "
            f"No card was charged here—Grand Travel & Cruise will follow up via {pref_label} "
            f"to process your ${trip.deposit_amount:,.2f} {trip.currency} 30% deposit."
        ),
        "auth_reference": agreement_ref,
        "agreement_reference": agreement_ref,
        "payment_preference": payment_pref,
        "trip": {
            "ref": trip.crm_trip_id,
            "status": trip.status,
            "deposit_status": trip.deposit_status,
            "total_investment": trip.total_investment,
            "deposit_amount": trip.deposit_amount,
            "final_balance": trip.final_balance,
        },
        # No sign-in link here: knowing a guest's reference and email is not proof of being the guest.
        "portal_url": "/my-retreat/login",
    }


ALLOWED_DOC_EXTENSIONS = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}
ALLOWED_DOC_TYPES = {"passport", "travel_insurance", "medical_clearance"}
MAX_DOC_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB


def _matches_magic_bytes(ext: str, raw_bytes: bytes) -> bool:
    """Validates leading magic bytes against the claimed extension to block disguised HTML/executables."""
    if ext == ".pdf":
        return raw_bytes.startswith(b"%PDF-")
    if ext in (".jpg", ".jpeg"):
        return raw_bytes.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".webp":
        return len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"
    return False


def _resolve_guest_docs_dir() -> Path:
    if os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME"):
        base = Path("/tmp/kai_guest_docs")
    else:
        base = Path(os.getenv("KAI_GUEST_DOCS_DIR", "uploads/guest_docs"))
    base.mkdir(parents=True, exist_ok=True)
    return base


@router.post("/upload-document")
async def upload_guest_travel_document(
    file: UploadFile = File(...),
    doc_type: str = Form("passport"),
    token: Optional[str] = Form(None),
    guest: Optional[GuestPrincipal] = Depends(get_optional_guest),
    db: Session = Depends(get_db),
):
    """
    Guest Self-Service Document Upload (Passport photo page, Travel Insurance PDF,
    or Medical Clearance letter) from /my-retreat.
    Authenticates via verified guest cookie session OR valid magic token,
    persists file metadata to CRMClient.uploaded_documents, and stages an
    ActionDraft for RN / advisor verification (zero unreviewed compliance overrides).
    """
    clean_doc_type = (doc_type or "passport").strip().lower()
    if clean_doc_type not in ALLOWED_DOC_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported doc_type '{clean_doc_type}'. Allowed: {', '.join(sorted(ALLOWED_DOC_TYPES))}",
        )

    guest_email: Optional[str] = None
    guest_name: Optional[str] = None
    if guest is not None:
        guest_email = normalize_email(guest.email)
    elif token:
        record = validate_guest_token(token, db)
        if not record:
            raise HTTPException(status_code=401, detail="Invalid or expired sanctuary access token.")
        guest_email = normalize_email(record.get("email") or "")
        guest_name = record.get("client_name")
    else:
        raise HTTPException(status_code=401, detail="Sign in to your guest companion or provide a valid magic link token.")

    if not guest_email:
        raise HTTPException(status_code=400, detail="Could not resolve guest email from session.")

    original_name = (file.filename or "document.pdf").strip()
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported file type '{ext or 'unknown'}'. Upload a PDF, JPG, PNG, or WEBP file.",
        )

    chunk_size = 1024 * 1024
    chunks = []
    total_read = 0
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total_read += len(chunk)
        if total_read > MAX_DOC_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="Document exceeds the 8 MB maximum upload size.")
        chunks.append(chunk)
    raw_bytes = b"".join(chunks)
    if not raw_bytes:
        raise HTTPException(status_code=422, detail="Uploaded file is empty.")
    if not _matches_magic_bytes(ext, raw_bytes):
        raise HTTPException(
            status_code=422,
            detail=f"File contents do not match a valid {ext.lstrip('.').upper()} document.",
        )

    safe_mime = ALLOWED_DOC_EXTENSIONS[ext]

    client = db.query(CRMClient).filter(CRMClient.email == guest_email).first()
    if not client:
        # Match case-insensitively before creating a lightweight record
        from sqlalchemy import func as sa_func
        client = db.query(CRMClient).filter(sa_func.lower(CRMClient.email) == guest_email).first()
    if not client:
        raise HTTPException(status_code=404, detail="Guest CRM profile not found for this session.")

    safe_stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", Path(original_name).stem)[:48] or clean_doc_type
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"
    stored_filename = f"{client.id[:8]}_{clean_doc_type}_{doc_id}_{safe_stem}{ext}"

    # Persist bytes durably in DB so files survive serverless cold starts & cross-instance requests
    blob_rec = GuestDocumentBlob(
        doc_id=doc_id,
        client_id=client.id,
        doc_type=clean_doc_type,
        original_filename=original_name,
        content_type=safe_mime,
        size_bytes=len(raw_bytes),
        file_bytes=raw_bytes,
    )
    db.add(blob_rec)

    # Mirror locally outside serverless for convenience (non-blocking)
    if not (os.getenv("VERCEL") or os.getenv("AWS_LAMBDA_FUNCTION_NAME")):
        try:
            storage_dir = _resolve_guest_docs_dir()
            (storage_dir / stored_filename).write_bytes(raw_bytes)
        except Exception as disk_err:
            logger.debug(f"Non-blocking local document mirror notice: {disk_err}")

    uploaded_at = datetime.now(timezone.utc).isoformat()
    doc_entry = {
        "id": doc_id,
        "doc_type": clean_doc_type,
        "original_filename": original_name,
        "stored_filename": stored_filename,
        "content_type": safe_mime,
        "size_bytes": len(raw_bytes),
        "uploaded_at": uploaded_at,
        "verification_status": "PENDING_REVIEW",
    }

    # Two uploads at once, or an upload while staff verify a file, must not drop each other's entry.
    db.flush()
    client = db.query(CRMClient).filter(CRMClient.id == client.id).populate_existing().with_for_update().one()
    existing_docs = list(client.uploaded_documents or [])
    existing_docs.insert(0, doc_entry)
    evicted_docs = existing_docs[25:]
    client.uploaded_documents = existing_docs[:25]
    if evicted_docs:
        evicted_ids = [d.get("id") for d in evicted_docs if d.get("id")]
        if evicted_ids:
            db.query(GuestDocumentBlob).filter(
                GuestDocumentBlob.client_id == client.id,
                GuestDocumentBlob.doc_id.in_(evicted_ids),
            ).delete(synchronize_session=False)

    # Strict governance: never flip passport_valid_6mo or medical_clearance_status until staff verifies!

    activity = list(client.activity_log or [])
    activity.insert(0, {
        "id": f"doc_up_{doc_id}",
        "type": "DOCUMENT_UPLOAD",
        "direction": "INBOUND",
        "summary": f"Guest uploaded {clean_doc_type.replace('_', ' ')} ({original_name}, {round(len(raw_bytes) / 1024, 1)} KB)",
        "notes": f"Stored as {stored_filename}; queued for advisor verification.",
        "operator_name": "Guest Self-Service",
        "timestamp": uploaded_at,
    })
    client.activity_log = trim_activity_log(activity)

    display_name = client.full_name or guest_name or guest_email
    draft = ActionDraft(
        type="clinical_document_review",
        guest_name=display_name,
        recipient_email=client.email,
        target_entity_type="crm_clients",
        target_entity_id=str(client.id),
        content=(
            f"Guest Document Upload Ready for Verification\n"
            f"Guest: {display_name} ({client.email})\n"
            f"Document Type: {clean_doc_type.replace('_', ' ').title()}\n"
            f"Filename: {original_name} ({round(len(raw_bytes) / 1024, 1)} KB)\n"
            f"Reference ID: {doc_id}\n"
            f"Uploaded At: {uploaded_at}"
        ),
        status="pending_review",
    )
    db.add(draft)
    db.commit()
    db.refresh(client)

    return {
        "success": True,
        "document": doc_entry,
        "total_documents": len(client.uploaded_documents or []),
        "message": f"Uploaded {clean_doc_type.replace('_', ' ')} securely. Kareena & Armaan have been notified.",
    }
