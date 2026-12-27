from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationInfo, field_validator
from sqlalchemy.orm import Session
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from dataclasses import replace
from typing import List, Dict, Any, Literal, Optional
from datetime import date, datetime, timedelta, timezone
import logging
import secrets
import uuid
import math
import re

from backend.config import settings
from backend.database import get_db
from backend.dependencies.auth import get_current_admin
from backend.sidecar.models import CRMClient, CRMTrip, StagingIntake, GuestSomaticPulse, DestinationReview
from backend.models import Booking, FlightConciergeRequest, ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal, as_utc, record_audit, record_clinical_access
from backend.sidecar.services.cohort_capacity import (
    CLOSED_COHORT_STATUSES,
    DEFAULT_CAPACITY,
    OPEN_BOOKING_STATUSES,
    WAITLIST_STATUSES,
    close_waitlist_entry,
    find_cohort,
    holds_place,
    lock_cohort,
    occupied_places,
    refresh_spots,
    require_place,
)
from backend.sidecar.services.companions import unlink_companion
from backend.sidecar.services.crm_ledger import (
    CANCELLED_STATUSES,
    FROZEN_TRIP_STATUSES,
    MAX_AMOUNT,
    balance_due,
    cancellation_terms,
    client_lifetime_spend,
    compute_trip_net_paid,
    compute_trip_paid,
    credited_to_date,
    ledger_history,
    load_trip_for_update,
    payment_entry_amount,
    refresh_client_totals,
    refresh_trip_balance,
    refunded_to_date,
    serialized,
    set_trip_total,
    slug_equals,
    sum_payment_history,
)
from backend.sidecar.services.guest_profile import (
    office_today,
    parse_date,
    parse_trip_window,
    guest_history,
    merge_activity,
    passport_status,
    refresh_passport_validity,
)
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES
from backend.sidecar.services.task_templates import move_with_trip
from backend.sidecar.services.trip_messages import (
    DRAFT_TYPES,
    GUEST,
    SIGN_OFF,
    compose_trip_message,
    draft_fields,
    guest_email,
    whatsapp_number,
)
from backend.sidecar.services.whatsapp_dispatcher import approved_whatsapp_is_sent
from backend.services.email_service import approved_email_is_sent
from backend.sidecar.services.guest_safety import (
    CONFIRM_ALLERGY,
    MEDICAL_CLEARANCE_STATUSES,
    RED_ALERT,
    allergy_level,
    allergy_words,
    discloses_nothing,
    is_denied,
    names_a_medical_condition,
    triage_flags,
)

logger = logging.getLogger("kai_crm_router")


_DUPLICATE_PAYMENT_WINDOW_SECONDS = 600


def _amount(raw: Any, label: str) -> float:
    """A positive dollar amount from an untyped request body, to the cent."""
    try:
        value = round(float(raw), 2)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=422, detail=f"{label} must be a number.")
    if not math.isfinite(value) or not 0 < value <= MAX_AMOUNT:
        raise HTTPException(status_code=422, detail=f"{label} must be more than $0 and at most ${MAX_AMOUNT:,.0f}.")
    return value


def _same_slug(a: Optional[str], b: Optional[str]) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def _operator(admin: Any, fallback: Optional[str] = None) -> str:
    """Name recorded against a change: always the signed-in operator, never the name a request claims."""
    if isinstance(admin, AdminPrincipal):
        return admin.full_name
    return fallback if isinstance(fallback, str) and fallback.strip() else "Kareena Islam"


def _audit(db: Session, admin: Any, action: str, entity_type: str, entity_id: Any, details: Optional[Dict[str, Any]] = None) -> None:
    """Adds an audit event to the current transaction, so a change and its record are saved together."""
    if isinstance(admin, AdminPrincipal):
        record_audit(db, admin, action, entity_type, entity_id, details, commit=False)


def _clinical_access(db: Session, admin: Any, guest_name: Optional[str], action_type: str, details: Optional[str] = None) -> None:
    """Notes in the clinical log who read or changed a guest's health record, in the current transaction."""
    if isinstance(admin, AdminPrincipal):
        record_clinical_access(db, admin, guest_name, action_type, details)


router = APIRouter(prefix="/crm", tags=["KAI Sanctuary Travel CRM"])


@router.get("/clients")
def list_crm_clients(
    q: Optional[str] = None,
    tag: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """
    Pulls all client profiles from the native database.
    Supports real-time search, tag filtering, and lifetime spend tracking.
    """
    if not isinstance(q, str):
        q = getattr(q, "default", None)
    if not isinstance(tag, str):
        tag = getattr(tag, "default", None)
    if not isinstance(limit, int):
        limit = getattr(limit, "default", 50) or 50
    if not isinstance(offset, int):
        offset = getattr(offset, "default", 0) or 0

    if limit < 0:
        limit = 50
    elif limit > 1000:
        limit = 1000
    if offset < 0:
        offset = 0

    query = db.query(CRMClient)

    if q:
        search_pattern = f"%{q.strip()}%"
        query = query.filter(
            or_(
                CRMClient.full_name.ilike(search_pattern),
                CRMClient.email.ilike(search_pattern),
                CRMClient.phone.ilike(search_pattern),
            )
        )

    # `id` breaks ties, so no guest is skipped or repeated between pages.
    ordering = (CRMClient.updated_at.desc(), CRMClient.id)
    if tag:
        # Tags are JSON, so they are matched here, before paging: filtering one page hides matches on later pages.
        target_tag = tag.strip().upper()
        matching_ids = [
            row.id for row in query.with_entities(CRMClient.id, CRMClient.tags).order_by(*ordering)
            if target_tag in [str(t).upper() for t in (row.tags if isinstance(row.tags, list) else []) if t is not None]
        ]
        query = db.query(CRMClient).filter(CRMClient.id.in_(matching_ids[offset:offset + limit]))
        clients = query.order_by(*ordering).all()
    else:
        clients = query.order_by(*ordering).offset(offset).limit(limit).all()

    trips_by_client: Dict[str, List[CRMTrip]] = {}
    if clients:
        for t in db.query(CRMTrip).filter(CRMTrip.client_id.in_([c.id for c in clients])):
            trips_by_client.setdefault(t.client_id, []).append(t)

    return [
        {
            "id": c.id,
            "crm_contact_id": c.crm_contact_id,
            "full_name": c.full_name,
            "email": c.email,
            "phone": c.phone,
            "date_of_birth": c.date_of_birth,
            "passport_number": c.passport_number,
            "passport_issuing_country": c.passport_issuing_country,
            "tags": c.tags or [],
            "dietary_requirements": c.dietary_requirements,
            "health_notes": c.health_notes,
            "notes": c.notes,
            "movement_experience": c.movement_experience,
            "intentions": c.intentions,
            "passport_valid_6mo": c.passport_valid_6mo,
            "passport_status": passport_status(c, trips_by_client.get(c.id, [])),
            "loyalty_programs": c.loyalty_programs or {},
            "total_lifetime_spend": client_lifetime_spend(c, trips_by_client.get(c.id, [])),
            "total_trips_count": c.total_trips_count,
            "source": c.source,
            "waiver_status": getattr(c, "waiver_status", "PENDING") or "PENDING",
            "waiver_signed_at": c.waiver_signed_at.isoformat() if getattr(c, "waiver_signed_at", None) else None,
            "medical_clearance_status": getattr(c, "medical_clearance_status", "PENDING_REVIEW") or "PENDING_REVIEW",
            "companion_id": getattr(c, "companion_id", None),
            "companion_name": getattr(c, "companion_name", None),
            "seeking_roommate": bool(getattr(c, "seeking_roommate", False)),
            "roommate_preferences": getattr(c, "roommate_preferences", None),
            "referred_by": getattr(c, "referred_by", None),
            "alumni_cohorts": getattr(c, "alumni_cohorts", None) or [],
            "uploaded_documents": getattr(c, "uploaded_documents", None) or [],
            "passport_expiry": c.passport_expiry,
            "emergency_contact": c.emergency_contact or {},
            "updated_at": c.updated_at.isoformat() if c.updated_at else None,
            "created_at": c.created_at.isoformat() if c.created_at else None,
        }
        for c in clients
    ]


@router.get("/clients/{client_id}")
def get_crm_client_detail(client_id: str, db: Session = Depends(get_db)):
    """
    Returns full 360-degree client dossier with linked trips, intakes, bookings, and flight requests.
    """
    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id, CRMClient.email == client_id.lower())
    ).first()

    if not client:
        raise HTTPException(status_code=404, detail="Client not found in native CRM")

    trips = db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all()
    intakes = db.query(StagingIntake).filter(StagingIntake.email == client.email).all()
    bookings = db.query(Booking).filter(Booking.email == client.email).all()
    flights = db.query(FlightConciergeRequest).filter(FlightConciergeRequest.email == client.email).all()

    trip_summaries = []
    total_paid_all = 0.0
    total_balance_due_all = 0.0
    for t in trips:
        t_paid = compute_trip_paid(t)
        t_bal = balance_due(t)
        total_paid_all = round(total_paid_all + t_paid, 2)
        total_balance_due_all = round(total_balance_due_all + t_bal, 2)
        starts_on, ends_on = parse_trip_window(t.dates)
        trip_summaries.append({
            "id": t.id,
            "crm_trip_id": t.crm_trip_id,
            "title": t.title,
            "sanctuary_slug": t.sanctuary_slug,
            "dates": t.dates,
            "starts_on": starts_on.isoformat() if starts_on else None,
            "ends_on": ends_on.isoformat() if ends_on else None,
            "room_tier": t.room_tier,
            "status": t.status,
            "total_investment": t.total_investment,
            "deposit_amount": t.deposit_amount,
            "deposit_status": t.deposit_status,
            "paid_amount": t_paid,
            "final_balance": t_bal,
            "final_balance_status": t.final_balance_status,
            "currency": t.currency or "USD",
            "smart_flight": t.smart_flight,
            "proposal_url": t.proposal_url or f"/my-retreat?ref={t.crm_trip_id}",
            "deep_link": t.deep_link,
        })

    return {
        "client": {
            "id": client.id,
            "crm_contact_id": client.crm_contact_id,
            "full_name": client.full_name,
            "email": client.email,
            "phone": client.phone,
            "date_of_birth": client.date_of_birth,
            "passport_number": client.passport_number,
            "passport_issuing_country": client.passport_issuing_country,
            "tags": client.tags or [],
            "dietary_requirements": client.dietary_requirements,
            "health_notes": client.health_notes,
            "movement_experience": client.movement_experience,
            "intentions": client.intentions,
            "passport_valid_6mo": client.passport_valid_6mo,
            "passport_status": passport_status(client, trips),
            "waiver_status": getattr(client, "waiver_status", "PENDING") or "PENDING",
            "waiver_signed_at": client.waiver_signed_at.isoformat() if getattr(client, "waiver_signed_at", None) else None,
            "medical_clearance_status": getattr(client, "medical_clearance_status", "PENDING_REVIEW") or "PENDING_REVIEW",
            "companion_id": getattr(client, "companion_id", None),
            "companion_name": getattr(client, "companion_name", None),
            "seeking_roommate": bool(getattr(client, "seeking_roommate", False)),
            "roommate_preferences": getattr(client, "roommate_preferences", None),
            "referred_by": getattr(client, "referred_by", None),
            "alumni_cohorts": getattr(client, "alumni_cohorts", None) or [],
            "uploaded_documents": getattr(client, "uploaded_documents", None) or [],
            "passport_expiry": client.passport_expiry,
            "emergency_contact": client.emergency_contact or {},
            "loyalty_programs": client.loyalty_programs or {},
            "total_lifetime_spend": client_lifetime_spend(client, trips),
            "total_paid_all_trips": total_paid_all,
            "total_balance_due": total_balance_due_all,
            "total_trips_count": len(trips) or client.total_trips_count,
            "source": client.source,
            "notes": client.notes,
            "activity_log": client.activity_log or [],
            "created_at": client.created_at.isoformat(),
        },
        "activities": merge_activity(client, trips),
        "history": guest_history(client, trips),
        "trips": trip_summaries,
        "intakes_count": len(intakes),
        "bookings_count": len(bookings),
        "flight_requests_count": len(flights),
    }


class CRMActivityCreateRequest(BaseModel):
    category: str = Field("NOTE", description="CALL, WHATSAPP, EMAIL, NOTE, CLINICAL")
    summary: str = Field(..., min_length=1, max_length=160)
    details: Optional[str] = None
    operator_name: str = "Kareena Islam"


@router.post("/clients/{client_id}/activities")
def log_crm_client_activity(
    client_id: str,
    payload: CRMActivityCreateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Appends a new chronological interaction note, call log, WhatsApp message,
    or clinical directive to the client's dossier and linked trip timeline.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    # Locked, so two people adding a note at once both keep theirs.
    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id, CRMClient.email == client_id.lower())
    ).populate_existing().with_for_update().first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found in native CRM")

    now_iso = datetime.now(timezone.utc).isoformat()
    new_activity = {
        "id": f"act_{uuid.uuid4().hex[:8]}",
        "category": payload.category.upper().strip(),
        "summary": payload.summary.strip(),
        "details": (payload.details or "").strip(),
        "operator_name": payload.operator_name.strip() or "Kareena Islam",
        "timestamp": now_iso,
    }

    current_log = list(getattr(client, "activity_log", []) or [])
    current_log.insert(0, new_activity)
    client.activity_log = current_log

    # If client has active trips, also record milestone into the latest trip's timeline
    active_trip = db.query(CRMTrip).filter(CRMTrip.client_id == client.id).order_by(CRMTrip.created_at.desc()).first()
    if active_trip:
        trip_timeline = list(active_trip.activity_timeline or [])
        trip_timeline.append({
            "event": payload.category.upper().strip(),
            "title": payload.summary.strip(),
            "timestamp": now_iso,
            "operator": new_activity["operator_name"],
            "notes": new_activity["details"],
        })
        active_trip.activity_timeline = trip_timeline

    _audit(db, admin, "LOG_CLIENT_ACTIVITY", "crm_clients", client.id, {"category": new_activity["category"], "summary": new_activity["summary"]})
    db.commit()
    db.refresh(client)

    return {
        "success": True,
        "activity": new_activity,
        "activity_log": client.activity_log,
    }


class CRMClientCreateUpdateRequest(BaseModel):
    # Lengths match the columns: PostgreSQL refuses longer values.
    full_name: str = Field(..., max_length=128)
    email: str = Field(..., max_length=128)
    phone: Optional[str] = Field(None, max_length=32)
    date_of_birth: Optional[str] = Field(None, max_length=32)
    passport_number: Optional[str] = Field(None, max_length=64)
    passport_issuing_country: Optional[str] = Field("United States", max_length=64)
    passport_expiry: Optional[str] = Field(None, max_length=32)
    passport_valid_6mo: Optional[bool] = None
    dietary_requirements: Optional[str] = None
    health_notes: Optional[str] = None
    movement_experience: Optional[str] = Field("all-levels", max_length=64)
    intentions: Optional[str] = None
    tags: Optional[List[str]] = None
    notes: Optional[str] = None
    source: Optional[str] = Field("ADVISOR_DIRECT_ENTRY", max_length=64)
    referred_by: Optional[str] = None
    seeking_roommate: Optional[bool] = None
    roommate_preferences: Optional[str] = None
    alumni_cohorts: Optional[List[str]] = None
    emergency_contact: Optional[Dict[str, Any]] = None
    create_only: bool = Field(False, description="Refuse, instead of overwriting, when the email already has a profile")

    @field_validator("full_name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Full name cannot be blank")
        return v.strip()

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, v: str) -> str:
        clean = v.strip().lower()
        if "@" not in clean or "." not in clean.split("@")[-1]:
            raise ValueError("Invalid email format")
        return clean


@router.post("/clients")
def create_or_upsert_crm_client(
    payload: CRMClientCreateUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    General-purpose KAI Sanctuary CRM Contact creator / upserter.
    Allows staff to directly add or update any traveler contact in `crm_clients`.
    """
    clean_email = payload.email.strip().lower()
    client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()
    is_new = False

    if client and payload.create_only:
        raise HTTPException(
            status_code=409,
            detail=f"{client.full_name} already has a profile with {clean_email}. Open that guest to edit it.",
        )

    if not client:
        is_new = True
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{secrets.token_hex(6)}",
            full_name=payload.full_name.strip(),
            email=clean_email,
            phone=payload.phone,
            date_of_birth=payload.date_of_birth,
            passport_number=payload.passport_number,
            passport_issuing_country=payload.passport_issuing_country,
            passport_expiry=payload.passport_expiry,
            passport_valid_6mo=payload.passport_valid_6mo if payload.passport_valid_6mo is not None else True,
            dietary_requirements=payload.dietary_requirements,
            health_notes=payload.health_notes,
            movement_experience=payload.movement_experience or "all-levels",
            intentions=payload.intentions,
            tags=payload.tags if payload.tags is not None else ["KAI_GUEST"],
            notes=payload.notes,
            source=payload.source or "ADVISOR_DIRECT_ENTRY",
            referred_by=payload.referred_by,
            seeking_roommate=bool(payload.seeking_roommate) if payload.seeking_roommate is not None else False,
            roommate_preferences=payload.roommate_preferences,
            alumni_cohorts=payload.alumni_cohorts or [],
            emergency_contact=payload.emergency_contact or {},
            total_lifetime_spend=0.0,
            total_trips_count=0,
        )
        db.add(client)
    else:
        client.full_name = payload.full_name.strip()
        if payload.phone is not None:
            client.phone = payload.phone
        if payload.date_of_birth is not None:
            client.date_of_birth = payload.date_of_birth
        if payload.passport_number is not None:
            client.passport_number = payload.passport_number
        if "passport_issuing_country" in payload.model_fields_set and payload.passport_issuing_country is not None:
            client.passport_issuing_country = payload.passport_issuing_country
        if payload.passport_expiry is not None:
            client.passport_expiry = payload.passport_expiry
            refresh_passport_validity(client, db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all())
        if payload.passport_valid_6mo is not None:
            client.passport_valid_6mo = payload.passport_valid_6mo
        if payload.dietary_requirements is not None:
            client.dietary_requirements = payload.dietary_requirements
        if payload.health_notes is not None:
            client.health_notes = payload.health_notes
        if "movement_experience" in payload.model_fields_set and payload.movement_experience is not None:
            client.movement_experience = payload.movement_experience
        if payload.intentions is not None:
            client.intentions = payload.intentions
        if payload.tags is not None:
            client.tags = payload.tags
        if payload.notes is not None:
            client.notes = payload.notes
        if payload.referred_by is not None:
            client.referred_by = payload.referred_by
        if payload.seeking_roommate is not None:
            client.seeking_roommate = payload.seeking_roommate
        if payload.roommate_preferences is not None:
            client.roommate_preferences = payload.roommate_preferences
        if payload.alumni_cohorts is not None:
            client.alumni_cohorts = payload.alumni_cohorts
        if payload.emergency_contact is not None:
            client.emergency_contact = payload.emergency_contact

    try:
        db.flush()
    except IntegrityError:  # someone else saved the same email a moment ago
        db.rollback()
        raise HTTPException(status_code=409, detail=f"A profile with {clean_email} was just created. Open that guest to edit it.")
    _audit(db, admin, "CREATE_CLIENT" if is_new else "UPDATE_CLIENT", "crm_clients", client.id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    db.commit()
    db.refresh(client)

    return {
        "success": True,
        "is_new": is_new,
        "id": client.id,
        "email": client.email,
        "client": {
            "id": client.id,
            "crm_contact_id": client.crm_contact_id,
            "full_name": client.full_name,
            "email": client.email,
            "phone": client.phone,
            "tags": client.tags or [],
            "dietary_requirements": client.dietary_requirements,
            "health_notes": client.health_notes,
            "passport_valid_6mo": client.passport_valid_6mo,
            "total_lifetime_spend": client.total_lifetime_spend,
            "total_trips_count": client.total_trips_count,
        },
    }


WAIVER_STATUSES = frozenset({"PENDING", "SIGNED", "EXEMPT"})


class CRMClientPatchRequest(BaseModel):
    """Only fields present in the request are changed; unknown fields are ignored."""
    full_name: Optional[str] = Field(None, max_length=128)
    phone: Optional[str] = Field(None, max_length=32)
    date_of_birth: Optional[str] = Field(None, max_length=32)
    passport_number: Optional[str] = Field(None, max_length=64)
    passport_issuing_country: Optional[str] = Field(None, max_length=64)
    passport_expiry: Optional[str] = Field(None, max_length=32)
    passport_valid_6mo: Optional[bool] = None
    dietary_requirements: Optional[str] = Field(None, max_length=5000)
    health_notes: Optional[str] = Field(None, max_length=10000)
    movement_experience: Optional[str] = Field(None, max_length=64)
    intentions: Optional[str] = Field(None, max_length=5000)
    tags: Optional[List[str]] = None
    notes: Optional[str] = Field(None, max_length=20000)
    loyalty_programs: Optional[Dict[str, Any]] = None
    emergency_contact: Optional[Dict[str, Any]] = None
    waiver_status: Optional[str] = None
    medical_clearance_status: Optional[str] = None
    companion_id: Optional[str] = Field(None, max_length=36)
    companion_name: Optional[str] = Field(None, max_length=128)
    seeking_roommate: Optional[bool] = None
    roommate_preferences: Optional[str] = Field(None, max_length=256)
    referred_by: Optional[str] = Field(None, max_length=128)
    alumni_cohorts: Optional[List[str]] = None

    # Runs for every field sent, including an explicit null, which these columns cannot store.
    @field_validator("full_name", "tags", "alumni_cohorts", "passport_valid_6mo", "seeking_roommate", mode="before")
    @classmethod
    def reject_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("This field cannot be empty")
        return v

    @field_validator("full_name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Full name cannot be blank")
        return v.strip()

    @field_validator("medical_clearance_status", "waiver_status", mode="before")
    @classmethod
    def validate_status(cls, v: Any, info: ValidationInfo) -> str:
        allowed = MEDICAL_CLEARANCE_STATUSES if info.field_name == "medical_clearance_status" else WAIVER_STATUSES
        status = str(v or "").strip().upper()
        if status not in allowed:
            raise ValueError(f"Must be one of: {', '.join(sorted(allowed))}")
        return status


@router.patch("/clients/{client_id}")
def update_crm_client_profile(
    client_id: str,
    payload: CRMClientPatchRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    General-purpose partial update for any CRMClient dossier field
    (dietary_requirements, health_notes, passport_number, passport_expiry, tags, notes, phone).
    """
    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id, CRMClient.email == client_id.lower())
    ).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found in native CRM")

    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(client, field, value)
    if "passport_expiry" in changes and "passport_valid_6mo" not in changes:
        refresh_passport_validity(client, db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all())
    if changes.get("full_name"):
        for trip in db.query(CRMTrip).filter(CRMTrip.client_id == client.id):
            trip.client_name = client.full_name

    if changes.get("waiver_status") == "SIGNED" and not client.waiver_signed_at:
        client.waiver_signed_at = datetime.now(timezone.utc)
    elif changes.get("waiver_status") == "PENDING":
        client.waiver_signed_at = None

    clinical = sorted({"health_notes", "medical_clearance_status", "dietary_requirements"} & set(changes))
    if clinical:
        _clinical_access(db, admin, client.full_name, "EDIT_CLINICAL_FIELDS", ", ".join(clinical))
    _audit(db, admin, "UPDATE_CLIENT", "crm_clients", client.id, {"fields": sorted(changes), **{k: changes[k] for k in ("waiver_status", "medical_clearance_status") if k in changes}})
    db.commit()
    db.refresh(client)
    return {
        "success": True,
        "client_id": client.id,
        "full_name": client.full_name,
        "email": client.email,
        "dietary_requirements": client.dietary_requirements,
        "health_notes": client.health_notes,
        "tags": client.tags or [],
        "notes": client.notes,
        "waiver_status": getattr(client, "waiver_status", "PENDING") or "PENDING",
        "waiver_signed_at": client.waiver_signed_at.isoformat() if getattr(client, "waiver_signed_at", None) else None,
        "medical_clearance_status": getattr(client, "medical_clearance_status", "PENDING_REVIEW") or "PENDING_REVIEW",
        "companion_id": getattr(client, "companion_id", None),
        "companion_name": getattr(client, "companion_name", None),
    }


class CRMTripCreateRequest(BaseModel):
    client_id: Optional[str] = None
    client_name: Optional[str] = None
    client_email: Optional[str] = None
    sanctuary_slug: str = "puerto-vallarta-2027"
    title: Optional[str] = None
    dates: Optional[str] = None  # the retreat's own dates when left out
    room_tier: str = "Oceanfront King Suite"
    total_investment: float = Field(..., ge=0.01, le=MAX_AMOUNT)
    deposit_amount: Optional[float] = None
    currency: str = "USD"
    deposit_paid: bool = False  # the whole deposit has arrived
    # Money already received, when it is not exactly the deposit. The deposit stays what the contract says.
    initial_amount_paid: Optional[float] = Field(None, ge=0.0, le=MAX_AMOUNT, allow_inf_nan=False)
    transaction_reference: Optional[str] = Field(None, max_length=128)
    # From a pasted confirmation. They fill gaps in the guest's profile and never replace what is on file.
    client_phone: Optional[str] = Field(None, max_length=32)
    client_diet: Optional[str] = Field(None, max_length=1000)
    companion_name: Optional[str] = Field(None, max_length=128)
    companion_email: Optional[str] = Field(None, max_length=128)
    reservation_number: Optional[str] = Field(None, max_length=32)
    waitlist: bool = False
    smart_flight: Optional[Dict[str, Any]] = None
    ground_transfer: Optional[Dict[str, Any]] = None
    itinerary_blocks: Optional[List[Dict[str, Any]]] = None
    operator_name: str = "Kareena Islam, BSN, RN"

    @field_validator("client_phone", "client_diet", "companion_name", "reservation_number")
    @classmethod
    def blank_is_missing(cls, v: Optional[str]) -> Optional[str]:
        return (v or "").strip() or None

    @field_validator("client_name")
    @classmethod
    def validate_trip_client_name(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and not v.strip():
            raise ValueError("Client name cannot be blank")
        return v.strip() if v else None

    @field_validator("client_email", "companion_email")
    @classmethod
    def validate_trip_email(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v.strip():
            clean = v.strip().lower()
            if "@" not in clean or "." not in clean.split("@")[-1]:
                raise ValueError("Invalid email format")
            return clean
        return None

    @field_validator("total_investment")
    @classmethod
    def validate_total_investment(cls, v: float) -> float:
        if math.isnan(v) or math.isinf(v) or v <= 0.0:
            raise ValueError("Total investment must be a positive finite number")
        return round(v, 2)

    @field_validator("deposit_amount")
    @classmethod
    def validate_deposit_amount(cls, v: Optional[float]) -> Optional[float]:
        if v is None:
            return None
        if math.isnan(v) or math.isinf(v) or v < 0.0:
            raise ValueError("Deposit amount must be a non-negative finite number")
        return v


def _fill_profile_gaps(client: CRMClient, phone: Optional[str], diet: Optional[str]) -> bool:
    """Adds what a pasted confirmation says and the profile lacks. Nothing on file is replaced. True when the diet was added."""
    if phone and not client.phone:
        client.phone = phone
    if not diet or client.dietary_requirements:
        return False
    client.dietary_requirements = diet
    if (client.medical_clearance_status or "").upper() == "CLEARED" and allergy_level(diet):
        client.medical_clearance_status = "PENDING_REVIEW"
    return True


def _link_travelers(db: Session, client: CRMClient, name: str, email: str) -> None:
    """Links two guests who travel together, adding the second one when they are new."""
    if email == client.email:
        raise HTTPException(status_code=422, detail="The two travelers need different email addresses.")
    companion = db.query(CRMClient).filter(CRMClient.email == email).first()
    if not companion:
        companion = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{secrets.token_hex(6)}",
            full_name=name,
            email=email,
            tags=["KAI_GUEST"],
            source="ADVISOR_TRIP_BUILDER",
        )
        db.add(companion)
        db.flush()
    for one, other in ((client, companion), (companion, client)):
        if one.companion_id and one.companion_id != other.id:
            raise HTTPException(
                status_code=409,
                detail=f"{one.full_name} is already linked to {one.companion_name or 'another guest'}. Clear the companion here, or change it on their profile first.",
            )
        one.companion_id, one.companion_name = other.id, other.full_name


@router.post("/trips")
def create_crm_trip_record(
    payload: CRMTripCreateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Creates a booking, with its guest and travel companion when they are new. Everything is saved together or not at all.
    The deposit is 30% unless given; money already received becomes the first ledger entry.
    """
    if payload.companion_name and not payload.companion_email:
        raise HTTPException(status_code=422, detail=f"Add {payload.companion_name}'s email, or leave the companion out.")
    with serialized(db, "crm-ledger"):
        if payload.reservation_number:
            for saved_for, title, flight in db.query(CRMTrip.client_name, CRMTrip.title, CRMTrip.smart_flight):
                on_file = str(flight.get("vax_reservation_number") or "") if isinstance(flight, dict) else ""
                if payload.reservation_number == on_file or f"(VAX #{payload.reservation_number})" in (title or ""):
                    raise HTTPException(status_code=409, detail=f"VAX #{payload.reservation_number} is already saved for {saved_for}. Edit that booking instead.")
        return _create_trip(payload, db, admin)


def _create_trip(payload: CRMTripCreateRequest, db: Session, admin: AdminPrincipal) -> Dict[str, Any]:
    payload.operator_name = _operator(admin, payload.operator_name)
    client = None
    if payload.client_id:
        client = db.query(CRMClient).filter(CRMClient.id == payload.client_id).first()
    if not client and payload.client_email:
        clean_email = payload.client_email.strip().lower()
        client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()

    if not client:
        if not payload.client_name or not payload.client_email:
            raise HTTPException(status_code=422, detail="Either valid client_id or client_name and client_email required")
        clean_email = payload.client_email.strip().lower()
        client = CRMClient(
            id=str(uuid.uuid4()),
            crm_contact_id=f"kai_cnt_{secrets.token_hex(6)}",
            full_name=payload.client_name.strip(),
            email=clean_email,
            tags=["KAI_GUEST"],
            total_lifetime_spend=0.0,
            total_trips_count=0,
            source="ADVISOR_TRIP_BUILDER",
        )
        db.add(client)
        db.flush()
    if _fill_profile_gaps(client, payload.client_phone, payload.client_diet):
        _clinical_access(db, admin, client.full_name, "EDIT_CLINICAL_FIELDS", "dietary_requirements")
    if payload.companion_name:
        _link_travelers(db, client, payload.companion_name, payload.companion_email)

    if payload.deposit_amount is not None and payload.deposit_amount > payload.total_investment + 0.005:
        raise HTTPException(
            status_code=422,
            detail=f"Deposit amount (${payload.deposit_amount:,.2f}) cannot exceed total investment (${payload.total_investment:,.2f}).",
        )
    deposit = round(payload.deposit_amount if payload.deposit_amount is not None else (payload.total_investment * 0.30), 2)
    received = round(payload.initial_amount_paid if payload.initial_amount_paid is not None else deposit if payload.deposit_paid else 0.0, 2)
    if received > payload.total_investment + 0.005:
        raise HTTPException(status_code=422, detail=f"${received:,.2f} paid is more than the ${payload.total_investment:,.2f} price.")
    if payload.waitlist and received > 0:
        raise HTTPException(status_code=422, detail="A waitlisted guest cannot have paid yet. Book them, or leave the payment out.")
    has_paid_deposit = received > 0
    # Scheduled proposal shows 70% balance due after deposit, while actual payment_history tracks collected cash
    scheduled_balance = round(max(0.0, payload.total_investment - deposit), 2)
    initial_payment_history = (
        [
            {
                "payment_id": str(uuid.uuid4()),
                "amount": received,
                "currency": payload.currency or "USD",
                "fx_rate": 1.0,
                "fx_amount": received,
                "payment_method": "INITIAL_VAX_OR_WIRE_DEPOSIT",
                "transaction_reference": (payload.transaction_reference or "").strip() or f"INIT-DEP-{secrets.token_hex(4).upper()}",
                "notes": "Payment recorded at booking import / creation.",
                "processed_by": payload.operator_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }
        ]
        if has_paid_deposit
        else []
    )
    default_blocks = payload.itinerary_blocks if payload.itinerary_blocks is not None else [
        {"day": 1, "time": "15:00", "title": "Airport Greeting & Villa Check-In", "description": "Private airport pickup, luggage transfer, and welcome refreshments."},
        {"day": 2, "time": "08:30", "title": "Morning Movement & Guided Excursion", "description": "Morning yoga/stretching session followed by local excursion."},
        {"day": 3, "time": "18:00", "title": "Evening Wellness & Group Dinner", "description": "Restorative spa session and chef-prepared group dinner."},
    ]

    initial_timeline = [
        {
            "event": "TRIP_CREATED" if has_paid_deposit else "PROPOSAL_CREATED",
            "title": "Booking Imported & Confirmed" if has_paid_deposit else "Retreat Proposal Created",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "operator": payload.operator_name,
            "notes": f"Booking created for {client.full_name} ({payload.sanctuary_slug})"
        }
    ]

    cohort = find_cohort(db, payload.sanctuary_slug)
    trip_title = payload.title or f"KAI Sanctuary — {payload.sanctuary_slug.replace('-', ' ').title()}"
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        crm_trip_id=f"kai_trp_{secrets.token_hex(6)}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug=payload.sanctuary_slug,
        title=trip_title,
        dates=payload.dates or (cohort.dates if cohort else None) or "Dates to be confirmed",
        room_tier=payload.room_tier,
        status="WAITLIST" if payload.waitlist else "PROPOSED_ITINERARY",
        total_investment=payload.total_investment,
        deposit_amount=deposit,
        deposit_status="PENDING_CLIENT_AUTHORIZATION",
        final_balance=scheduled_balance,
        final_balance_status="SCHEDULED",
        currency=payload.currency,
        payment_history=initial_payment_history,
        smart_flight={**(payload.smart_flight or {}), **({"vax_reservation_number": payload.reservation_number} if payload.reservation_number else {})},
        ground_transfer=payload.ground_transfer or {},
        itinerary_blocks=default_blocks,
        activity_timeline=initial_timeline,
        created_by=payload.operator_name,
    )
    if received > 0:
        refresh_trip_balance(trip)
    lock_cohort(db, trip.sanctuary_slug)
    if holds_place(trip.status):
        require_place(db, trip.sanctuary_slug, trip.client_email, guest=trip.client_name)
    db.add(trip)

    refresh_client_totals(db, client)
    refresh_spots(db, trip.sanctuary_slug)
    db.flush()
    _audit(db, admin, "CREATE_TRIP", "crm_trips", trip.id, {"client_name": trip.client_name, "sanctuary_slug": trip.sanctuary_slug, "total_investment": trip.total_investment, "payment_recorded": received})
    db.commit()
    db.refresh(trip)

    return {
        "success": True,
        "id": trip.id,
        "crm_trip_id": trip.crm_trip_id,
        "final_balance": trip.final_balance,
        "deposit_amount": trip.deposit_amount,
        "total_investment": trip.total_investment,
        "activity_timeline": trip.activity_timeline or [],
        "trip": {
            "id": trip.id,
            "crm_trip_id": trip.crm_trip_id,
            "client_id": trip.client_id,
            "client_name": trip.client_name,
            "client_email": trip.client_email,
            "sanctuary_slug": trip.sanctuary_slug,
            "title": trip.title,
            "dates": trip.dates,
            "room_tier": trip.room_tier,
            "status": trip.status,
            "total_investment": trip.total_investment,
            "deposit_amount": trip.deposit_amount,
            "final_balance": trip.final_balance,
            "activity_timeline": trip.activity_timeline or [],
            "itinerary_blocks": trip.itinerary_blocks,
        },
    }


@router.patch("/trips/{trip_id}/itinerary")
def update_crm_trip_itinerary_blocks(
    trip_id: str,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    General-purpose KAI Sanctuary Itinerary Builder endpoint.
    Allows staff to add, edit, reorder, or remove day-by-day itinerary blocks,
    update trip status, dates, room_tier, or smart_flight details on any CRMTrip.
    """
    with serialized(db, "crm-ledger"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

        old_dates, old_slug, had_place = trip.dates, trip.sanctuary_slug, holds_place(trip.status)
        for slug in sorted({str(s).strip().lower() for s in (old_slug, payload.get("sanctuary_slug")) if s}):
            lock_cohort(db, slug)

        if "itinerary_blocks" in payload:
            if not isinstance(payload["itinerary_blocks"], list):
                raise HTTPException(status_code=422, detail="itinerary_blocks must be a list of block objects")
            trip.itinerary_blocks = payload["itinerary_blocks"]
        if "append_block" in payload and isinstance(payload["append_block"], dict):
            blocks = list(trip.itinerary_blocks or [])
            blocks.append(payload["append_block"])
            trip.itinerary_blocks = blocks
        if "status" in payload and payload["status"]:
            allowed_statuses = [
                "INQUIRY",
                "PROPOSED_ITINERARY",
                "PROPOSAL_SIGNED",
                "DEPOSIT_PAID",
                "CONFIRMED",
                "WAITLIST",
                "WAITLIST_PRIORITY",
                "IN_PROGRESS",
                "IN_RETREAT",
                "COMPLETED",
                "CANCELLED",
                "MEDICAL_FREEZE",
                "FORCE_MAJEURE_POSTPONED",
            ]
            val = str(payload["status"]).strip().upper()
            if val not in allowed_statuses:
                raise HTTPException(status_code=422, detail=f"Invalid trip status: '{val}'. Allowed: {allowed_statuses}")
            if val == "CANCELLED" and (trip.status or "").upper() not in CANCELLED_STATUSES and compute_trip_net_paid(trip) > 0:
                raise HTTPException(
                    status_code=409,
                    detail=f"{trip.client_name} has paid ${compute_trip_net_paid(trip):,.2f}. Cancel from Billing so the refund policy is applied.",
                )
            newly_cancelled = val == "CANCELLED" and (trip.status or "").upper() not in CANCELLED_STATUSES
            trip.status = "IN_PROGRESS" if val == "IN_RETREAT" else val
            if newly_cancelled:
                _release_cohort_place(db, trip)
        if "dates" in payload and payload["dates"]:
            trip.dates = str(payload["dates"])
        if "title" in payload and payload["title"]:
            trip.title = str(payload["title"])
        if "sanctuary_slug" in payload and payload["sanctuary_slug"]:
            trip.sanctuary_slug = str(payload["sanctuary_slug"])
        if "room_tier" in payload and payload["room_tier"]:
            trip.room_tier = str(payload["room_tier"])
        if "total_investment" in payload and payload["total_investment"] is not None:
            new_total = _amount(payload["total_investment"], "Total investment")
            paid = compute_trip_paid(trip)
            if new_total < paid - 0.005:
                raise HTTPException(status_code=422, detail=f"{trip.client_name} has already paid ${paid:,.2f}, more than ${new_total:,.2f}.")
            if round(new_total, 2) != round(float(trip.total_investment or 0.0), 2):
                set_trip_total(trip, new_total)
        if "smart_flight" in payload and isinstance(payload["smart_flight"], dict):
            trip.smart_flight = payload["smart_flight"]
        moved = not _same_slug(old_slug, trip.sanctuary_slug)
        if holds_place(trip.status) and (moved or not had_place):
            _require_place_for(db, trip, trip.status)
            close_waitlist_entry(db, trip)
        if moved:
            refresh_spots(db, old_slug)
        refresh_spots(db, trip.sanctuary_slug)
        tasks_moved = move_with_trip(db, trip, old_dates, old_slug)

        _audit(db, admin, "UPDATE_TRIP", "crm_trips", trip.id, {"fields": sorted(payload), "status": trip.status, "total_investment": trip.total_investment})
        db.commit()
        db.refresh(trip)

        return {
            "success": True,
            "trip_id": trip.id,
            "crm_trip_id": trip.crm_trip_id,
            "status": trip.status,
            "room_tier": trip.room_tier,
            "dates": trip.dates,
            "activities_count": len(trip.itinerary_blocks or []),
            "itinerary_blocks": trip.itinerary_blocks or [],
            "tasks_moved": tasks_moved,
        }


@router.get("/trips")
def list_crm_trips(
    sanctuary: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: Session = Depends(get_db)
):
    """
    Pulls all sanctuary trips and itineraries from the native database.
    """
    if not isinstance(sanctuary, str):
        sanctuary = getattr(sanctuary, "default", None)
    if not isinstance(status, str):
        status = getattr(status, "default", None)
    if not isinstance(limit, int):
        limit = getattr(limit, "default", 50) or 50
    if not isinstance(offset, int):
        offset = getattr(offset, "default", 0) or 0

    if limit < 0:
        limit = 50
    elif limit > 1000:
        limit = 1000
    if offset < 0:
        offset = 0

    query = db.query(CRMTrip)
    if sanctuary:
        query = query.filter(slug_equals(CRMTrip.sanctuary_slug, sanctuary))
    if status:
        query = query.filter(CRMTrip.status == status)

    trips = query.order_by(CRMTrip.created_at.desc(), CRMTrip.id).offset(offset).limit(limit).all()

    from backend.sidecar.routers.crm_enhancements import compute_trip_readiness
    client_ids = {t.client_id for t in trips if t.client_id}
    clients_map = (
        {c.id: c for c in db.query(CRMClient).filter(CRMClient.id.in_(client_ids)).all()}
        if client_ids
        else {}
    )

    result_rows = []
    for t in trips:
        guest = clients_map.get(t.client_id)
        allergy = allergy_level(guest.dietary_requirements, guest.health_notes) if guest else None
        clearance = ((guest.medical_clearance_status if guest else None) or "PENDING_REVIEW").upper()
        paid_amt = compute_trip_paid(t)
        starts_on, ends_on = parse_trip_window(t.dates)
        readiness = compute_trip_readiness(t, clients_map.get(t.client_id))
        result_rows.append({
            "id": t.id,
            "crm_trip_id": t.crm_trip_id,
            "client_id": t.client_id,
            "companion_trip_id": getattr(t, "companion_trip_id", None),
            "client_name": t.client_name,
            "client_email": t.client_email,
            "title": t.title,
            "sanctuary_slug": t.sanctuary_slug,
            "dates": t.dates,
            "starts_on": starts_on.isoformat() if starts_on else None,
            "ends_on": ends_on.isoformat() if ends_on else None,
            "room_tier": t.room_tier,
            "status": t.status,
            "total_investment": t.total_investment,
            "deposit_amount": t.deposit_amount,
            "deposit_status": t.deposit_status,
            "paid_amount": paid_amt,
            "final_balance": balance_due(t),
            "final_balance_status": t.final_balance_status,
            "currency": t.currency or "USD",
            "activities_count": len(t.itinerary_blocks or []),
            "activity_timeline": t.activity_timeline or [],
            "smart_flight": t.smart_flight,
            "ground_transfer": t.ground_transfer,
            "proposal_url": t.proposal_url or f"/my-retreat?ref={t.crm_trip_id}",
            "deep_link": t.deep_link,
            "created_by": t.created_by,
            # Printed on rooming and kitchen lists, where a blank reads as "no restrictions".
            "dietary_notes": guest.dietary_requirements if guest else None,
            "allergy_notes": allergy_words(guest.health_notes) or None if guest else None,
            "clinical_flags": ([allergy] if allergy else []) + ([] if clearance == "CLEARED" else [f"MEDICAL_{clearance.removeprefix('MEDICAL_')}"]),
            "readiness_score": readiness["readiness_score"],
            "missing_items": readiness["missing_items"],
            "created_at": t.created_at.isoformat(),
        })
    return result_rows


@router.get("/trips/{trip_id}")
def get_crm_trip_detail(trip_id: str, db: Session = Depends(get_db)):
    """
    Pulls full trip itinerary blocks, smart flight tracking, clinical talk tracks, and payment schedule.
    """
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)
    ).first()

    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

    return {
        "itinerary_blocks": trip.itinerary_blocks or [],
        "payment_history": trip.payment_history or [],
        "trip": {
            "id": trip.id,
            "crm_trip_id": trip.crm_trip_id,
            "client_name": trip.client_name,
            "client_email": trip.client_email,
            "title": trip.title,
            "sanctuary_slug": trip.sanctuary_slug,
            "dates": trip.dates,
            "room_tier": trip.room_tier,
            "status": trip.status,
            "total_investment": trip.total_investment,
            "deposit_amount": trip.deposit_amount,
            "deposit_status": trip.deposit_status,
            "final_balance": trip.final_balance,
            "paid_amount": compute_trip_paid(trip),
            "balance_due": balance_due(trip),
            "final_balance_status": trip.final_balance_status,
            "currency": trip.currency,
            "payment_terms": trip.payment_terms,
            "smart_flight": trip.smart_flight,
            "ground_transfer": trip.ground_transfer,
            "clinical_thesis": trip.clinical_thesis,
            "suggested_plan": trip.suggested_plan,
            "itinerary_blocks": trip.itinerary_blocks or [],
            "payment_history": trip.payment_history or [],
            "activity_timeline": trip.activity_timeline or [],
            "deep_link": trip.deep_link,
            "proposal_url": trip.proposal_url,
            "created_by": trip.created_by,
            "created_at": trip.created_at.isoformat(),
        },
        "client": {
            "full_name": client.full_name if client else trip.client_name,
            "email": client.email if client else trip.client_email,
            "phone": client.phone if client else None,
            "tags": client.tags if client else [],
            "health_notes": client.health_notes if client else None,
        } if client else None
    }


class TripMessageRequest(BaseModel):
    """What staff typed in the preview. Without it the standard letter is used as it is."""
    channel: Literal["email", "whatsapp"] = "email"
    subject: Optional[str] = Field(None, max_length=200)
    body: Optional[str] = Field(None, max_length=20000)

    @field_validator("subject")
    @classmethod
    def one_line(cls, value: Optional[str]) -> Optional[str]:
        return " ".join(value.split()) or None if value else None

    @field_validator("body")
    @classmethod
    def not_blank(cls, value: Optional[str]) -> Optional[str]:
        if value is not None and not value.strip():
            raise ValueError("The message is empty")
        return value.strip() if value else None


def _trip_message(db: Session, trip_id: str, action_type: str):
    if action_type not in DRAFT_TYPES:
        raise HTTPException(status_code=422, detail=f"Unknown message: {action_type}. Choose one of {', '.join(DRAFT_TYPES)}")
    trip = db.query(CRMTrip).filter(or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)).first()
    if not trip:
        raise HTTPException(status_code=404, detail="This booking no longer exists.")
    client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()
    return trip, client, compose_trip_message(action_type, trip)


@router.get("/trips/{trip_id}/message-preview")
def preview_trip_message(trip_id: str, action_type: str = Query(...), db: Session = Depends(get_db)):
    """The message as it would be written, and where it can be sent. Saves nothing."""
    trip, client, message = _trip_message(db, trip_id, action_type)
    for_guest = message.audience == GUEST
    return {
        "audience": message.audience,
        "subject": message.subject,
        "body": message.body,
        "email": guest_email(trip) if for_guest else settings.FLIGHT_CONCIERGE_EMAIL or None,
        "phone": whatsapp_number(client) if for_guest else None,
        "email_is_live": approved_email_is_sent(),
        "whatsapp_is_live": approved_whatsapp_is_sent(),
    }


@router.post("/trips/{trip_id}/automate")
def automate_trip_outreach(
    trip_id: str,
    payload: Optional[TripMessageRequest] = None,
    action_type: str = Query(..., description=", ".join(DRAFT_TYPES)),
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Puts a message about a booking in the review queue. Nothing is sent until someone approves it."""
    trip, client, message = _trip_message(db, trip_id, action_type)
    request = payload or TripMessageRequest()
    message = replace(message, subject=request.subject or message.subject, body=request.body or message.body)
    if request.channel == "whatsapp":
        if message.audience != GUEST:
            raise HTTPException(status_code=422, detail="This message goes to the air desk, by email only.")
        if not whatsapp_number(client):
            raise HTTPException(status_code=422, detail=f"{trip.client_name} has no usable phone number on file.")

    draft = ActionDraft(
        guest_name=trip.client_name,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=trip.id,
        **draft_fields(message, trip, client, request.channel),
    )
    db.add(draft)
    _audit(db, admin, "STAGE_TRIP_OUTREACH", "crm_trips", trip.id, {"action_type": action_type, "channel": request.channel})
    db.commit()
    db.refresh(draft)
    return {
        "success": True,
        "message": f"The message for {trip.client_name} is waiting for approval.",
        "draft_id": draft.id,
        "draft_type": draft.type,
        "content": draft.content,
        "recipient_email": draft.recipient_email,
        "status": draft.status,
    }


def _record_trip_timeline_event(trip: CRMTrip, event: str, title: str, notes: str = "", operator: str = "Kareena Islam"):
    timeline = list(trip.activity_timeline or [])
    timeline.append({
        "event": event,
        "title": title,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "operator": operator,
        "notes": notes,
    })
    trip.activity_timeline = timeline


@router.post("/trips/{trip_id}/flight-delay")
def update_trip_flight_delay(
    trip_id: str,
    payload: Optional[Dict[str, Any]] = None,
    delay_minutes: Optional[int] = Query(None, description="Delay in minutes"),
    new_eta: Optional[str] = Query(None, description="New arrival time (e.g. '21:45 PVR')"),
    reason: Optional[str] = Query("Weather & Ground Delay Program", description="Delay rationale"),
    operator_name: str = Query("Kareena Islam"),
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Handles real-life Cirium flight delays and airport schedule disruptions.
    Updates the smart_flight tracking block in the database and automatically stages
    an urgent chauffeur alignment draft for private tarmac SUV pickup.
    """
    operator_name = _operator(admin, operator_name)
    if payload and isinstance(payload, dict):
        if "delay_minutes" in payload and payload["delay_minutes"] is not None:
            try:
                delay_minutes = int(payload["delay_minutes"])
            except (TypeError, ValueError, OverflowError):
                raise HTTPException(status_code=422, detail="delay_minutes must be a whole number")
        if "new_arrival_time" in payload and not new_eta:
            new_eta = str(payload["new_arrival_time"])
        if "notes" in payload:
            reason = str(payload["notes"])

    if delay_minutes is None:
        raise HTTPException(status_code=422, detail="delay_minutes is required")
    if delay_minutes < 1 or delay_minutes > 1440:
        raise HTTPException(status_code=422, detail="delay_minutes must be between 1 and 1440")
    if not new_eta:
        new_eta = "21:45 PVR"

    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    flight = dict(trip.smart_flight or {})
    flight["live_status"] = f"DELAYED (+{delay_minutes}m)"
    flight["delay_minutes"] = delay_minutes
    flight["new_eta"] = new_eta
    flight["delay_reason"] = reason
    flight["last_checked"] = datetime.now(timezone.utc).isoformat()
    trip.smart_flight = flight

    _record_trip_timeline_event(
        trip,
        "FLIGHT_DELAY",
        f"Flight Delay (+{delay_minutes}m)",
        f"Revised ETA: {new_eta}. Reason: {reason}",
        operator_name,
    )

    guest_name = trip.client_name
    airline = flight.get("airline", "Partner Air")
    flight_num = flight.get("flight_number", "VIP Air")

    content = (
        f"URGENT: Flight Delay & Chauffeur Realignment for {guest_name}\n"
        f"Sanctuary: {trip.title}\n"
        f"Carrier: {airline} ({flight_num})\n"
        f"Original Schedule Disrupted: +{delay_minutes} min delay\n"
        f"Revised ETA: {new_eta} (Reason: {reason})\n\n"
        f"Action for Chauffeur Desk: Adjust airport arrivals pickup time to {new_eta}. "
        f"Ensure adaptogenic welcome refreshments remain chilled at arrivals curb."
    )

    draft = ActionDraft(
        type="flight_delay_chauffeur_update",
        guest_name=guest_name,
        recipient_email=trip.client_email,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=trip.id,
    )
    db.add(draft)
    _audit(db, admin, "RECORD_FLIGHT_DELAY", "crm_trips", trip.id, {"delay_minutes": delay_minutes, "new_eta": new_eta})
    db.commit()
    db.refresh(draft)

    logger.info(f"Recorded flight delay of {delay_minutes}m [Draft #{draft.id}]")

    return {
        "success": True,
        "message": f"Flight delay recorded (+{delay_minutes}m). Chauffeur alert staged.",
        "draft_id": draft.id,
        "staged_draft_id": draft.id,
        "new_eta": new_eta,
        "smart_flight": flight,
    }


@router.post("/trips/{trip_id}/upgrade")
def upgrade_trip_suite_tier(
    trip_id: str,
    new_room_tier: str = Query(..., description="New room/suite tier name"),
    new_total_investment: float = Query(..., ge=100.0, description="Updated total stay amount"),
    operator_name: str = Query("Kareena Islam"),
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Handles real-life guest suite upgrades and recalculates financial installments:
    - 30% deposit recomputed
    - 70% remaining balance adjusted
    - Stages an updated invoice draft in the Action Review Queue
    """
    operator_name = _operator(admin, operator_name)
    clean_tier = (new_room_tier or "").strip()
    if not clean_tier:
        raise HTTPException(status_code=422, detail="New room tier cannot be blank.")
    if not math.isfinite(new_total_investment) or new_total_investment > 1_000_000:
        raise HTTPException(status_code=422, detail="Updated total investment must be a valid finite amount up to $1,000,000.")

    with serialized(db, "crm-ledger"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

        if (trip.status or "").upper() in FROZEN_TRIP_STATUSES | {"COMPLETED"}:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot upgrade suite on a trip in '{trip.status}' status. Re-activate the reservation first.",
            )

        total_paid = compute_trip_paid(trip)
        rounded_new_total = round(float(new_total_investment), 2)
        if rounded_new_total < total_paid - 0.005:
            raise HTTPException(
                status_code=400,
                detail=f"New total investment (${rounded_new_total:,.2f}) cannot be less than payments already collected (${total_paid:,.2f})"
            )

        old_tier = trip.room_tier
        old_investment = trip.total_investment

        new_deposit = round(rounded_new_total * 0.3, 2)
        actual_remaining = max(0.0, round(rounded_new_total - total_paid, 2))
        # Preserve settled cash on paid bookings; show 70% scheduled balance on unpaid proposals
        new_balance = actual_remaining if total_paid > 0 else round(rounded_new_total - new_deposit, 2)

        trip.room_tier = clean_tier
        trip.payment_history = ledger_history(trip)
        trip.total_investment = rounded_new_total
        trip.deposit_amount = new_deposit
        if total_paid > 0:
            refresh_trip_balance(trip)
        else:
            trip.final_balance = new_balance

        _record_trip_timeline_event(
            trip,
            "SUITE_UPGRADE",
            f"Suite Upgraded to {clean_tier}",
            f"Investment adjusted from ${old_investment:,.2f} to ${rounded_new_total:,.2f}. Paid to date: ${total_paid:,.2f}. Remaining: ${actual_remaining:,.2f}.",
            operator_name,
        )

        content = (
            f"Suite Upgrade & Revised Payment Schedule for {trip.client_name}\n"
            f"Sanctuary: {trip.title} ({trip.dates})\n"
            f"Suite Upgraded: {old_tier} -> {clean_tier}\n"
            f"Total Investment: ${rounded_new_total:,.2f} USD\n"
            f"30% Sanctuary Deposit Requirement: ${new_deposit:,.2f} USD\n"
            f"Collected via VAX / Wire to Date: ${total_paid:,.2f} USD\n"
            f"Remaining Balance Due: ${actual_remaining:,.2f} USD\n\n"
            f"Dear {trip.client_name},\n"
            f"Your sanctuary suite has been upgraded to the {clean_tier}. "
            f"Your updated payment schedule is reflected in your private sanctuary portal link."
        )

        draft = ActionDraft(
            type="guest_email_confirmation",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)
        _audit(db, admin, "UPGRADE_SUITE", "crm_trips", trip.id, {"from": old_tier, "to": clean_tier, "old_total": old_investment, "new_total": rounded_new_total})
        db.commit()
        db.refresh(draft)

        logger.info(f"Upgraded trip {trip.id} to {clean_tier} (${rounded_new_total}) [Draft #{draft.id}]")

        return {
            "success": True,
            "message": f"Successfully upgraded to {clean_tier}.",
            "draft_id": draft.id,
            "room_tier": clean_tier,
            "total_investment": rounded_new_total,
            "deposit_amount": new_deposit,
            "total_paid": total_paid,
            "remaining_balance": actual_remaining,
            "final_balance": new_balance,
            "deposit_status": trip.deposit_status,
            "final_balance_status": trip.final_balance_status,
            "trip_status": trip.status,
        }


# Flag -> (directive for staff, activities to withhold until a nurse has reviewed the guest).
_TRIAGE_DIRECTIVES: Dict[str, Any] = {
    "CARDIO_VASCULAR_RISK": (
        "CONTRAINDICATION: Prohibit extreme cold plunge / sauna shock protocol.",
        ["Cold Plunge / Ice Immersion (<12°C)", "High-Heat Finnish Sauna (>85°C)", "Thermal Hydrotherapy (>38°C)"],
    ),
    "ANTICOAGULANT_BLEEDING_RISK": (
        "CONTRAINDICATION: No deep tissue work or cupping; bruising and bleeding risk.",
        ["Deep Tissue Myofascial Release", "Suction Cupping Therapy"],
    ),
    "PREGNANCY_MODIFIED_SOMATICS": (
        "MODIFICATION: Gentle prenatal alignment only; suppress acoustic bowls over lower abdomen.",
        [
            "High-Heat Finnish Sauna (>85°C)",
            "Cold Plunge / Ice Immersion (<12°C)",
            "Holotropic Hyperventilation Breathwork",
            "Direct Heavy Acoustic Gong / High-Vibration Sound Bed on Abdomen",
        ],
    ),
    "NEUROLOGICAL_SEIZURE_PRECAUTION": (
        "CONTRAINDICATION: Prohibit forced hyperventilation / Tummo breathwork and stroboscopic visual stimulation.",
        ["Holotropic / Tummo Hyperventilation Breathwork", "Stroboscopic / Rapid Pulsed Visual Sound Baths"],
    ),
    "COLD_EXPOSURE_CONTRAINDICATION": (
        "CONTRAINDICATION: Prohibit cold plunge / ice immersion due to peripheral vasospasm risk.",
        ["Cold Plunge / Ice Immersion (<12°C)"],
    ),
    "ANAPHYLACTIC_ALLERGEN_ALERT": (
        "HAZARD ALERT: Strict kitchen separation; verify dedicated food preparation surface.",
        ["Unverified Shared-Facility Communal Dining"],
    ),
    CONFIRM_ALLERGY: (
        "CONFIRM: Allergy or avoidance noted without enough detail. Ask the guest what it is and how they react.",
        ["Unverified Shared-Facility Communal Dining"],
    ),
    "ORTHOPEDIC_RESTRICTED": (
        "MOBILITY NOTE: Assign ground-level sanctuary suite; eliminate steep coastal trail walks.",
        ["Steep Coastal Trail Treks & Heavy Axial Weight-Bearing"],
    ),
}


@router.post("/clients/{client_id}/clinical-triage")
def triage_client_clinical_profile(
    client_id: str,
    payload: Optional[Dict[str, Any]] = None,
    operator_name: str = Query("Kareena Islam"),
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Nurse-led clinical safety triage:
    Analyzes health notes for critical medical contraindications:
    - Cardiovascular / Pacemaker (NO extreme hot/cold contrast)
    - Active Pregnancy (modified acoustic & prenatal somatics)
    - Anaphylactic Food Allergies (strict culinary isolation)
    - Orthopedic Restrictions (ground-level pavilions)
    CLEARED means only that the guest disclosed nothing; notes that match no rule are sent to a nurse.
    """
    operator_name = _operator(admin, operator_name)
    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id, CRMClient.email == client_id.lower())
    ).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found in native CRM")

    extra_notes = ""
    if payload and isinstance(payload, dict):
        extra_notes = "\n".join(str(payload.get(k) or "") for k in ("health_disclosure", "vital_context"))
    health_text = f"{extra_notes}\n{client.health_notes or ''}"

    flagged = triage_flags(f"{health_text}\n{client.dietary_requirements or ''}\n{client.intentions or ''}")
    allergy = allergy_level(client.dietary_requirements, health_text)
    if allergy == RED_ALERT:
        flagged.append("ANAPHYLACTIC_ALLERGEN_ALERT")
    elif allergy == CONFIRM_ALLERGY:
        flagged.append(CONFIRM_ALLERGY)

    contraindications = [_TRIAGE_DIRECTIVES[f][0] for f in flagged]
    blocked_modalities = list(dict.fromkeys(m for f in flagged for m in _TRIAGE_DIRECTIVES[f][1]))

    # Software can find a risk, but it cannot rule one out. Notes it does not recognise go to a nurse.
    if flagged:
        safety_status = "HIGH_PRIORITY_REVIEW"
    elif discloses_nothing(health_text) and not names_a_medical_condition(f"{client.dietary_requirements or ''}\n{client.intentions or ''}"):
        flagged.append("STANDARD_SOMATIC_CLEARANCE")
        safety_status = "CLEARED"
    else:
        flagged.append("NURSE_REVIEW_REQUIRED")
        contraindications.append("REVIEW: Health notes match no known rule. A nurse must read them before any session.")
        safety_status = "NURSE_REVIEW_REQUIRED"

    # Keep every earlier flag except a clearance or review marker that this result replaces.
    superseded = {"STANDARD_SOMATIC_CLEARANCE", "NURSE_REVIEW_REQUIRED"}
    client.tags = sorted((set(client.tags or []) - superseded) | set(flagged))

    disclosure = str((payload or {}).get("health_disclosure") or "").strip() if isinstance(payload, dict) else ""
    if disclosure and disclosure.lower() not in (client.health_notes or "").lower():
        client.health_notes = f"{client.health_notes}\n{disclosure}".strip() if client.health_notes else disclosure
    # An earlier clearance did not cover what was just found. Holds are left as they are.
    if safety_status != "CLEARED" and (client.medical_clearance_status or "").upper() == "CLEARED":
        client.medical_clearance_status = "PENDING_REVIEW"

    # Stage ActionDraft for Nurse-Led human review
    draft = ActionDraft(
        type="clinical_triage_alert",
        guest_name=client.full_name,
        recipient_email=client.email,
        content=(
            f"Nurse-Led Clinical Triage Review for {client.full_name}\n"
            f"Safety Category: {', '.join(flagged)}\n"
            f"Contraindicated Modalities: {', '.join(blocked_modalities) if blocked_modalities else 'None'}\n"
            f"Clinical Protocol Directives: {'; '.join(contraindications) if contraindications else 'Full somatic clearance'}"
        ),
        status="pending_review",
    )
    db.add(draft)
    _clinical_access(db, admin, client.full_name, "CLINICAL_TRIAGE", safety_status)
    _audit(db, admin, "CLINICAL_TRIAGE", "crm_clients", client.id, {"safety_status": safety_status, "flags": flagged})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "client_name": client.full_name,
        "email": client.email,
        "clinical_flags": flagged,
        "contraindications": contraindications,
        "blocked_modalities": blocked_modalities or contraindications,
        "action_draft_staged": True,
        "draft_id": draft.id,
        "tags": client.tags,
        "safety_status": safety_status,
    }


@router.post("/trips/{trip_id}/emergency-medical-freeze")
def freeze_trip_medical_emergency(
    trip_id: str,
    payload: Optional[Dict[str, Any]] = None,
    clinical_event: Optional[str] = Query(None, description="Description of the acute medical event or condition"),
    attending_clinician: str = "Kareena Islam, BSN, RN",
    local_facility: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Emergency Medical Escalation:
    Triggered by Nurse Kareena Islam during an acute guest health event in-retreat.
    - Freezes retreat status with financial credit protection
    - Assembles immediate clinical handover dossier with nearest hospital pre-clearance
    - Stages urgent emergency_medical_liaison ActionDraft for next-of-kin and ER physicians
    """
    attending_clinician = _operator(admin, attending_clinician)
    with serialized(db, "crm-ledger"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

        status = (trip.status or "").upper()
        if status in CANCELLED_STATUSES | {"COMPLETED", "FORCE_MAJEURE_POSTPONED"}:
            raise HTTPException(status_code=409, detail=f"This trip is {status.replace('_', ' ').lower()}, so there is nothing to freeze.")

        client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

        event_desc = clinical_event
        if payload and isinstance(payload, dict):
            event_desc = payload.get("reason") or payload.get("physician_note") or event_desc or "Acute clinical medical event"
        if not event_desc:
            event_desc = "Acute medical escalation requiring itinerary freeze"

        slug = (trip.sanctuary_slug or "").lower()
        if not local_facility:
            if "puerto-vallarta" in slug or "marival" in slug:
                local_facility = "Hospital Joya Marina Puerto Vallarta (Level 3 Trauma & Cardiac Care, +52 322 226 1010)"
            elif "nosara" in slug:
                local_facility = "Hospital Metropolitano & Nosara Red Cross Emergency Base (+506 2682 0405)"
            else:
                local_facility = "Regional Accredited Trauma Center & Global Air Ambulance Liaison"

        trip.status = "MEDICAL_FREEZE"
        record = trip.cancellation_record if isinstance(trip.cancellation_record, dict) else {}
        # Freezing twice keeps the first voucher. It is stored so that a later cancellation can void it.
        voucher_code = (record.get("voucher_code") if status == "MEDICAL_FREEZE" else None) or f"KAI-VOUCHER-{secrets.token_hex(4).upper()}"
        trip.cancellation_record = {
            "type": "MEDICAL_FREEZE",
            "reason": event_desc,
            "voucher_code": voucher_code,
            "refunded_to_date": refunded_to_date(trip),
            "credited_to_date": credited_to_date(trip),
            "processed_by": attending_clinician,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }

        _record_trip_timeline_event(
            trip,
            "MEDICAL_FREEZE",
            "Emergency Medical Freeze & Handover",
            f"Clinician: {attending_clinician}. Reason: {event_desc}. Local facility: {local_facility}",
            attending_clinician,
        )

        lock_cohort(db, trip.sanctuary_slug)
        refresh_spots(db, trip.sanctuary_slug)

        emergency_contact = client.emergency_contact if client and client.emergency_contact else {}
        contact_name = emergency_contact.get("name", "Emergency Contact On File")
        contact_phone = emergency_contact.get("phone", client.phone if client else "N/A")

        content = (
            f"CRITICAL MEDICAL ESCALATION & CLINICAL FREEZE\n"
            f"Sanctuary: {trip.title} ({trip.dates})\n"
            f"Guest: {trip.client_name} (DOB: {client.date_of_birth if client else 'On File'})\n"
            f"Attending Nurse / Clinician: {attending_clinician}\n"
            f"Clinical Event Trigger: {event_desc}\n"
            f"Designated Emergency Center: {local_facility}\n"
            f"Sanctuary Credit Voucher Code: {voucher_code}\n"
            f"Next of Kin / Emergency Contact: {contact_name} ({contact_phone})\n\n"
            f"Clinical Handover Notes:\n"
            f"- Known Health Flags: {client.tags if client else 'None'}\n"
            f"- Known Allergies / Diet: {client.dietary_requirements if client else 'None'}\n"
            f"- Baseline Somatic Notes: {client.health_notes if client else 'None'}\n\n"
            f"Action Dispatched: MedEvac transport pre-notified. Retreat activities for guest frozen with 100% financial credit protection."
        )

        draft = ActionDraft(
            type="emergency_medical_liaison",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)
        _clinical_access(db, admin, trip.client_name, "MEDICAL_FREEZE", f"Trip {trip.id}")
        _audit(db, admin, "MEDICAL_FREEZE", "crm_trips", trip.id, {"voucher_code": voucher_code, "local_facility": local_facility})
        db.commit()
        db.refresh(draft)

        return {
            "success": True,
            "trip_id": trip.id,
            "status": "MEDICAL_FREEZE",
            "credit_voucher_code": voucher_code,
            "guest_name": trip.client_name,
            "clinical_event": event_desc,
            "attending_clinician": attending_clinician,
            "local_facility": local_facility,
            "draft_id": draft.id,
            "message": f"Clinical freeze enacted for {trip.client_name}. Hospital liaison staged [Draft #{draft.id}]."
        }


def _require_place_for(db: Session, trip: CRMTrip, status: str) -> None:
    """Checks for a free place for a trip that is about to become live or change retreat, without counting itself."""
    trip.status = "WAITLIST"
    db.flush()
    try:
        require_place(db, trip.sanctuary_slug, trip.client_email, guest=trip.client_name)
    finally:
        trip.status = status


def _release_cohort_place(db: Session, trip: CRMTrip) -> List[str]:
    """
    Cancels the reservation behind a cancelled trip, so its place counts as free again. Kept when the guest still
    holds another live trip in the same cohort. The cohort stays on WAITLIST if it has one: waiting guests go first.
    """
    email = (trip.client_email or "").strip().lower()
    lock_cohort(db, trip.sanctuary_slug)
    unlink_companion(db, trip)  # whoever shared the room is free to be matched again
    db.flush()
    still_booked = db.query(CRMTrip.id).filter(
        CRMTrip.id != trip.id,
        func.lower(CRMTrip.client_email) == email,
        slug_equals(CRMTrip.sanctuary_slug, trip.sanctuary_slug),
        CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES),
    ).first()
    if still_booked:
        refresh_spots(db, trip.sanctuary_slug)
        return []

    bookings = db.query(Booking).filter(
        func.lower(Booking.email) == email,
        slug_equals(Booking.retreat_id, trip.sanctuary_slug),
        Booking.status != "cancelled",
    ).all()
    for booking in bookings:
        booking.status = "cancelled"
    refresh_spots(db, trip.sanctuary_slug)
    return [b.reference_code for b in bookings]


@router.post("/trips/{trip_id}/cancellation")
def cancel_trip_with_refund_policy(
    trip_id: str,
    days_prior_to_departure: int = Query(..., ge=0, description="Days between cancellation notice and retreat start date"),
    cancellation_reason: str = Query(..., description="Reason for cancellation"),
    medical_certificate_provided: bool = False,
    operator_name: str = "Kareena Islam",
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Luxury Travel Cancellation & Force Majeure Engine:
    Applies strict luxury hospitality tiers:
    - > 60 days: 30% deposit converted to Future Concierge Credit (minus $500 fee), 70% balance refunded.
    - 30 to 60 days: 100% credit if medical exemption verified, or 50% balance refund.
    - < 30 days: Non-refundable; generates formal Itemized Insurance Claim Statement for Amex / Chase / Allianz.
    """
    operator_name = _operator(admin, operator_name)
    with serialized(db, "crm-ledger"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip record not found in native CRM")
        previous_status = (trip.status or "").upper()
        if previous_status in CANCELLED_STATUSES or previous_status == "COMPLETED":
            raise HTTPException(
                status_code=409,
                detail=f"This trip is already {previous_status.replace('_', ' ').lower()}. No refund or credit was issued.",
            )

        lock_cohort(db, trip.sanctuary_slug)
        client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

        total = float(trip.total_investment or 0.0)
        deposit = float(trip.deposit_amount or 0.0)
        # Net of earlier refunds and credits, so a trip cancelled, reactivated and cancelled again is not paid out twice.
        prior_refunds = refunded_to_date(trip)
        prior_credits = credited_to_date(trip)
        paid_to_date = round(max(0.0, compute_trip_net_paid(trip) - prior_credits), 2)
        prior_record = trip.cancellation_record if isinstance(trip.cancellation_record, dict) else {}
        voided_voucher = prior_record.get("voucher_code")

        terms = cancellation_terms(paid_to_date, deposit, days_prior_to_departure, medical_certificate_provided)
        cash_refund = terms["cash_refund"]
        credit_amount = terms["concierge_credit"]
        forfeiture = terms["forfeiture_penalty"]
        tier_label = terms["policy_tier"]
        policy_note = terms["policy_note"]

        if voided_voucher:
            policy_note += f" Earlier voucher {voided_voucher} is void; this settlement replaces it."

        trip.status = "CANCELLED"
        trip.cancellation_record = {
            "cancelled_at": datetime.now(timezone.utc).isoformat(),
            "days_prior": days_prior_to_departure,
            "reason": cancellation_reason,
            "medical_certificate_provided": medical_certificate_provided,
            "policy_tier": tier_label,
            "total_investment": total,
            "cash_refund": cash_refund,
            "refunded_to_date": round(prior_refunds + cash_refund, 2),
            "concierge_credit": credit_amount,
            "credited_to_date": round(prior_credits + credit_amount, 2),
            "forfeiture_penalty": forfeiture,
            "policy_note": policy_note,
            "voided_voucher_code": voided_voucher,
            "processed_by": operator_name,
        }
        refresh_client_totals(db, client)
        released_bookings = _release_cohort_place(db, trip)

        content = (
            f"KAI WELLNESS RETREATS - OFFICIAL CANCELLATION & INSURANCE CLAIM STATEMENT\n"
            f"Sanctuary: {trip.title} ({trip.dates})\n"
            f"Guest: {trip.client_name} | Reference: {trip.crm_trip_id}\n"
            f"Date of Notice: {datetime.now(timezone.utc).strftime('%B %d, %Y')} ({days_prior_to_departure} days prior)\n"
            f"Policy Tier Applied: {tier_label}\n"
            f"Cancellation Reason: {cancellation_reason}\n\n"
            f"FINANCIAL SETTLEMENT BREAKDOWN:\n"
            f"- Total Scheduled Investment: ${total:,.2f} USD\n"
            f"- Processed Cash Refund: ${cash_refund:,.2f} USD (Issued to original payment method)\n"
            f"- Retained Sanctuary Concierge Credit: ${credit_amount:,.2f} USD (Valid 18 months)\n"
            f"- Non-Refundable Retained Cancellation Fee: ${forfeiture:,.2f} USD\n\n"
            + (f"Earlier voucher {voided_voucher} is void and replaced by this settlement.\n\n" if voided_voucher else "")
            + f"INSURANCE CLAIMS MEMORANDUM:\n"
            f"This document serves as the formal carrier & host agency itemized loss statement "
            f"for filing with credit card benefit providers (Chase Sapphire Reserve, Amex Centurion) "
            f"or third-party travel underwriters (Allianz Global Assistance, Travel Guard)."
        )

        draft = ActionDraft(
            type="trip_cancellation_insurance_packet",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)
        _audit(db, admin, "CANCEL_TRIP", "crm_trips", trip.id, {"policy_tier": tier_label, "cash_refund": cash_refund, "concierge_credit": credit_amount, "forfeiture": forfeiture, "released_bookings": released_bookings})
        db.commit()
        db.refresh(draft)

        return {
            "success": True,
            "trip_id": trip.id,
            "status": "CANCELLED",
            "policy_tier": tier_label,
            "total_investment": total,
            "cash_refund": cash_refund,
            "concierge_credit": credit_amount,
            "forfeiture_penalty": forfeiture,
            "policy_note": policy_note,
            "released_bookings": released_bookings,
            "draft_id": draft.id,
        }


def _repeats_recent_payment(history: List[Any], amount: float, payment_method: str) -> bool:
    """True when the same amount and method, also without a reference, was recorded in the last few minutes."""
    now = datetime.now(timezone.utc)
    for entry in history:
        if not isinstance(entry, dict) or entry.get("transaction_reference") != "REF-DEFAULT":
            continue
        if abs(payment_entry_amount(entry) - amount) >= 0.005 or entry.get("payment_method") != payment_method.upper():
            continue
        try:
            recorded_at = datetime.fromisoformat(str(entry.get("timestamp")))
        except ValueError:
            continue
        if recorded_at.tzinfo and (now - recorded_at).total_seconds() < _DUPLICATE_PAYMENT_WINDOW_SECONDS:
            return True
    return False


@router.post("/trips/{trip_id}/payments")
def record_trip_split_payment(
    trip_id: str,
    payload: Optional[Dict[str, Any]] = None,
    amount: float = 0.0,
    payment_method: str = "WIRE_ACH",
    transaction_reference: str = "REF-DEFAULT",
    currency: str = "USD",
    fx_rate: Optional[float] = None,
    fx_amount: Optional[float] = None,
    notes: Optional[str] = None,
    operator_name: str = "Kareena Islam",
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Split-Billing, Multi-Currency & Wire Transfer Ledger:
    Tracks partial payments across multiple methods (Fedwire, SWIFT, ACH, corporate Amex, personal card).
    Recalculates deposit and final settlement balances in real time with exact 2-decimal precision (zero penny drift).
    """
    operator_name = _operator(admin, operator_name)
    if payload and isinstance(payload, dict):
        def _number(field: str) -> float:
            try:
                return float(payload[field])
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail=f"{field} must be a number")

        if payload.get("amount") is not None:
            amount = _number("amount")
        if payload.get("fx_rate") is not None:
            fx_rate = _number("fx_rate")
        if payload.get("fx_amount") is not None:
            fx_amount = _number("fx_amount")
        if "payment_method" in payload and payload["payment_method"]:
            payment_method = str(payload["payment_method"])
        if "transaction_reference" in payload and payload["transaction_reference"]:
            transaction_reference = str(payload["transaction_reference"])
        if "notes" in payload:
            notes = payload["notes"]
        if "currency" in payload and payload["currency"]:
            currency = str(payload["currency"])
    # Defensive unwraps if invoked directly in tests without passing Query defaults
    if not isinstance(currency, str):
        currency = getattr(currency, "default", "USD") or "USD"
    if not isinstance(payment_method, str):
        payment_method = getattr(payment_method, "default", "WIRE_ACH") or "WIRE_ACH"
    if not isinstance(transaction_reference, str):
        transaction_reference = getattr(transaction_reference, "default", "REF-DEFAULT") or "REF-DEFAULT"
    if not isinstance(operator_name, str):
        operator_name = getattr(operator_name, "default", "Kareena Islam") or "Kareena Islam"
    if not isinstance(amount, (int, float)):
        amount = getattr(amount, "default", 0.0) or 0.0

    norm_currency = currency.strip().upper() or "USD"
    if norm_currency == "USD":
        fx_rate = fx_rate if fx_rate is not None else 1.0
        if abs(fx_rate - 1.0) > 1e-9:
            raise HTTPException(status_code=422, detail="A US dollar payment has an exchange rate of 1. Choose the currency the guest paid in.")
    elif fx_rate is None:
        raise HTTPException(
            status_code=422,
            detail=f"A {norm_currency} payment needs fx_rate (the USD value of 1 {norm_currency}), or it would be recorded as US dollars.",
        )
    if math.isnan(fx_rate) or math.isinf(fx_rate) or fx_rate <= 0:
        raise HTTPException(status_code=422, detail="FX rate must be greater than zero")

    if fx_amount is not None:
        if math.isnan(fx_amount) or math.isinf(fx_amount) or fx_amount <= 0:
            raise HTTPException(status_code=422, detail="FX amount must be greater than zero")
    else:
        if math.isnan(amount) or math.isinf(amount) or amount <= 0:
            raise HTTPException(status_code=422, detail="Payment amount must be greater than zero")

    with serialized(db, "crm-ledger"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

        if (trip.status or "").upper() in FROZEN_TRIP_STATUSES:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot record payment against trip in '{trip.status}' status. Re-activate the reservation first.",
            )

        client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

        if fx_amount is not None:
            usd_amount = round(fx_amount * fx_rate, 2)
            orig_amount = round(fx_amount, 2)
        elif norm_currency != "USD":
            usd_amount = round(amount * fx_rate, 2)
            orig_amount = round(amount, 2)
        else:
            usd_amount = round(amount, 2)
            orig_amount = round(amount, 2)

        if not 0.01 <= usd_amount <= MAX_AMOUNT:
            raise HTTPException(status_code=422, detail=f"The payment comes to ${usd_amount:,.2f}. It must be between $0.01 and ${MAX_AMOUNT:,.0f}.")

        history = ledger_history(trip)

        clean_ref = (transaction_reference or "").strip() or "REF-DEFAULT"
        if clean_ref and clean_ref != "REF-DEFAULT":
            if any(isinstance(p, dict) and p.get("transaction_reference") == clean_ref for p in history):
                raise HTTPException(
                    status_code=409,
                    detail=f"Transaction reference '{clean_ref}' has already been recorded."
                )
        elif _repeats_recent_payment(history, usd_amount, payment_method):
            # Without a reference, a second click looks exactly like a second payment.
            raise HTTPException(
                status_code=409,
                detail=f"A ${usd_amount:,.2f} payment by {payment_method.upper()} was just recorded. "
                "If this is a separate payment, add its transaction reference.",
            )

        current_paid = sum_payment_history(history)
        if current_paid + usd_amount > trip.total_investment + 0.005:
            raise HTTPException(
                status_code=422,
                detail=f"Payment amount (${usd_amount:,.2f}) exceeds remaining trip balance (${max(0.0, trip.total_investment - current_paid):,.2f})"
            )

        payment_record = {
            "payment_id": str(uuid.uuid4()),
            "amount": usd_amount,
            "currency": norm_currency,
            "fx_rate": round(fx_rate, 8),
            "fx_amount": orig_amount,
            "payment_method": payment_method.upper(),
            "transaction_reference": clean_ref,
            "notes": notes,
            "processed_by": operator_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        history.append(payment_record)
        trip.payment_history = history

        total_paid = sum_payment_history(history)
        remaining_balance = refresh_trip_balance(trip)
        refresh_client_totals(db, client)

        _record_trip_timeline_event(
            trip,
            "PAYMENT_RECORDED",
            f"Payment Recorded: ${usd_amount:,.2f} USD",
            f"Method: {payment_method.upper()}. Ref: {clean_ref}. Balance remaining: ${remaining_balance:,.2f}",
            operator_name,
        )

        fx_line = ""
        if norm_currency != "USD":
            fx_line = f"Original FX: {orig_amount:,.2f} {norm_currency} @ FX Rate {fx_rate:.8g}\n"

        content = (
            f"KAI WELLNESS RETREATS - PAYMENT RECEIPT & MULTI-CURRENCY LEDGER\n"
            f"Guest: {trip.client_name} | Trip: {trip.title}\n"
            f"Payment Recorded: ${usd_amount:,.2f} USD via {payment_method.upper()}\n"
            f"{fx_line}"
            f"Transaction / Wire Reference: {clean_ref}\n"
            f"Total Scheduled Investment: ${trip.total_investment:,.2f} USD\n"
            f"Total Paid to Date: ${total_paid:,.2f} USD\n"
            f"Remaining Outstanding Balance: ${remaining_balance:,.2f} USD\n"
            f"Settlement Status: {trip.final_balance_status}"
        )

        draft = ActionDraft(
            type="split_payment_receipt",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)
        _audit(db, admin, "RECORD_PAYMENT", "crm_trips", trip.id, {"amount_usd": usd_amount, "currency": norm_currency, "reference": clean_ref, "remaining_balance": remaining_balance})
        db.commit()
        db.refresh(draft)

        return {
            "success": True,
            "trip_id": trip.id,
            "amount_recorded": usd_amount,
            "currency": norm_currency,
            "fx_amount": orig_amount,
            "fx_rate": fx_rate,
            "total_paid": total_paid,
            "remaining_balance": remaining_balance,
            "final_balance": remaining_balance,
            "deposit_status": trip.deposit_status,
            "final_balance_status": trip.final_balance_status,
            "trip_status": trip.status,
            "draft_id": draft.id,
            "payment_count": len(history),
        }


def _clients_for(db: Session, trips: List[CRMTrip]) -> Dict[str, CRMClient]:
    """Guests of these trips by id, in one query."""
    ids = {t.client_id for t in trips if t.client_id}
    return {c.id: c for c in db.query(CRMClient).filter(CRMClient.id.in_(ids))} if ids else {}


@router.get("/sanctuaries/{sanctuary_slug}/dietary-manifest")
def get_sanctuary_dietary_manifest(
    sanctuary_slug: str,
    db: Session = Depends(get_db)
):
    """
    Executive Chef & Kitchen Brigade Allergen Matrix:
    Compiles all active retreat guests in a cohort and generates sterile culinary alerts:
    - RED ALERT ANAPHYLAXIS (dedicated kitchen prep table, zero airborne contact)
    - Celiac / Strict Gluten-Free (dedicated fryers, cookware)
    - Vegan / Ayurvedic / Sattvic
    - Low-Histamine / Anti-Inflammatory / Nightshade-Free
    """
    trips = db.query(CRMTrip).filter(
        CRMTrip.sanctuary_slug == sanctuary_slug,
        CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES)
    ).all()

    guest_manifest = []
    category_counts = {
        "ANAPHYLAXIS_HAZARD": 0,
        "ALLERGY_TO_CONFIRM": 0,
        "CELIAC_GLUTEN_FREE": 0,
        "VEGAN_AYURVEDIC": 0,
        "LOW_HISTAMINE_ANTI_INFLAMMATORY": 0,
        "PESCATARIAN_CLEAN": 0,
        "STANDARD_GOURMET": 0,
        "DIET_NOT_PROVIDED": 0,
    }

    clients_by_id = _clients_for(db, trips)
    for trip in trips:
        client = clients_by_id.get(trip.client_id)
        raw_diet = (client.dietary_requirements if client else "") or ""
        raw_health = (client.health_notes if client else "") or ""
        combined = f"{raw_diet} {raw_health}".lower()

        flags = []
        protocols = []

        allergy = allergy_level(raw_diet, raw_health)
        if allergy == RED_ALERT:
            flags.append(RED_ALERT)
            protocols.append("Dedicated sterile prep table; zero contact with the guest's allergens, airborne included; emergency kit on standby.")
            category_counts["ANAPHYLAXIS_HAZARD"] += 1
        elif allergy == CONFIRM_ALLERGY:
            flags.append(CONFIRM_ALLERGY)
            protocols.append("Allergy or avoidance noted without enough detail. Confirm with the guest before the first meal; exclude the food until then.")
            category_counts["ALLERGY_TO_CONFIRM"] += 1

        if any(w in combined for w in ["celiac", "coeliac", "gluten-free", "gluten free", "no gluten", "strict gluten", "gluten intoleran"]):
            flags.append("CELIAC_STRICT_GLUTEN_FREE")
            protocols.append("Dedicated gluten-free cookware and fryers; certified GF tamari and grains.")
            category_counts["CELIAC_GLUTEN_FREE"] += 1

        if any(w in combined for w in ["vegan", "plant-based", "ayurvedic", "sattvic"]):
            flags.append("VEGAN_AYURVEDIC")
            protocols.append("Zero animal derivatives; organic seasonal vegetables, cold-pressed oils, no heavy alliums if sattvic.")
            category_counts["VEGAN_AYURVEDIC"] += 1

        if any(w in combined for w in ["histamine", "anti-inflammatory", "nightshade"]):
            flags.append("LOW_HISTAMINE_ANTI_INFLAMMATORY")
            protocols.append("Same-day catch/harvest only; zero aged/fermented foods; eliminate tomatoes, peppers, eggplants.")
            category_counts["LOW_HISTAMINE_ANTI_INFLAMMATORY"] += 1

        if any(w in combined for w in ["pescatarian", "fish only"]):
            flags.append("PESCATARIAN_CLEAN")
            protocols.append("Wild-caught sustainable fish, coastal botanical herbs, light olive oils.")
            category_counts["PESCATARIAN_CLEAN"] += 1

        if not raw_diet.strip():
            flags.append("DIET_NOT_PROVIDED")
            protocols.append("The guest has not given a diet or allergy answer. Ask before the first meal.")
            category_counts["DIET_NOT_PROVIDED"] += 1
        elif not flags:
            flags.append("STANDARD_GOURMET_WELLNESS")
            protocols.append("Organic farm-to-table gourmet wellness menu.")
            category_counts["STANDARD_GOURMET"] += 1

        guest_manifest.append({
            "guest_name": trip.client_name,
            "client_email": trip.client_email,
            "room_tier": trip.room_tier,
            "dietary_notes": raw_diet or "Not provided: ask guest",
            # The guest's own words, since an allergy is often written in the health notes instead.
            "allergy_source_notes": allergy_words(raw_health) or None,
            "clinical_flags": flags,
            "chef_kitchen_protocol": protocols,
        })

    return {
        "sanctuary_slug": sanctuary_slug,
        "total_guests": len(guest_manifest),
        "category_summary": category_counts,
        "guests": guest_manifest,
        "kitchen_manifest": guest_manifest,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/trips/{trip_id}/aviation-divert")
def handle_aviation_divert(
    trip_id: str,
    scheduled_airport: str = Query(..., description="Original arrival airport code e.g. PVR"),
    diverted_airport: str = Query(..., description="Diverted airport code e.g. GDL or ZLO"),
    reason: str = Query(..., description="Weather, mechanical, or air traffic diversion reason"),
    estimated_delay_minutes: int = Query(..., ge=0, description="Additional minutes until arrival at sanctuary"),
    ground_plan: str = "Dispatch luxury VIP SUV fleet from alternate airfield",
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Private Aviation & FBO Diversion Telemetry:
    Handles weather or airspace reroutes (e.g. PVR diverted to Guadalajara GDL).
    Repositioning directives staged for executive chauffeur fleet.
    """
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    flight = dict(trip.smart_flight or {})
    flight["flight_status"] = "DIVERTED"
    flight["diverted_airport"] = diverted_airport.upper()
    flight["scheduled_airport"] = scheduled_airport.upper()
    flight["diversion_reason"] = reason
    flight["contingency_delay_minutes"] = estimated_delay_minutes
    flight["ground_reposition_plan"] = ground_plan
    flight["last_telemetry_update"] = datetime.now(timezone.utc).isoformat()
    trip.smart_flight = flight

    content = (
        f"CRITICAL AVIATION CONTINGENCY: FLIGHT DIVERTED TO {diverted_airport.upper()}\n"
        f"Guest: {trip.client_name} | Sanctuary: {trip.title}\n"
        f"Scheduled Airfield: {scheduled_airport.upper()} -> Diverted Airfield: {diverted_airport.upper()}\n"
        f"Diversion Reason: {reason}\n"
        f"Estimated In-Transit Impact: +{estimated_delay_minutes} minutes\n"
        f"Ground Operations Directive: {ground_plan}\n\n"
        f"Concierge Desk Checklist:\n"
        f"1. Cancel PVR chauffeur; reposition executive ground driver to {diverted_airport.upper()} private aviation FBO.\n"
        f"2. Notify resort hospitality host of delayed evening arrival.\n"
        f"3. Prepare quiet-hours private villa dining and warm herbal infusion upon late arrival."
    )

    draft = ActionDraft(
        type="aviation_divert_concierge_reposition",
        guest_name=trip.client_name,
        recipient_email=trip.client_email,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=trip.id,
    )
    db.add(draft)
    _audit(db, admin, "RECORD_FLIGHT_DIVERSION", "crm_trips", trip.id, {"from": scheduled_airport.upper(), "to": diverted_airport.upper()})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "trip_id": trip.id,
        "flight_status": "DIVERTED",
        "diverted_airport": diverted_airport.upper(),
        "delay_minutes": estimated_delay_minutes,
        "draft_id": draft.id,
        "ground_plan": ground_plan,
        "smart_flight": flight,
    }


def _reservation_client(
    db: Session, name: str, email: str, phone: str, health_notes: Optional[str], movement_experience: str, tag: str
) -> CRMClient:
    client = db.query(CRMClient).filter(CRMClient.email == email).first()
    if not client:
        client = CRMClient(
            crm_contact_id=f"kai_cnt_{secrets.token_hex(6)}",
            full_name=name,
            email=email,
            phone=phone,
            health_notes=health_notes,
            movement_experience=movement_experience,
            tags=["KAI_GUEST", tag],
            total_lifetime_spend=0.0,
            total_trips_count=0,
            source="DIRECT_WEBSITE",
        )
        db.add(client)
        db.flush()
    return client


def _reservation_trip(
    client: CRMClient, name: str, slug: str, cohort: Optional[SanctuaryCohort], room: str, status: str
) -> CRMTrip:
    return CRMTrip(
        crm_trip_id=f"kai_trp_{secrets.token_hex(6)}",
        client_id=client.id,
        client_name=name,
        client_email=client.email,
        sanctuary_slug=cohort.slug if cohort else slug.strip().lower(),
        title=f"KAI Sanctuary - {slug.title()}",
        dates="Upcoming Cohort 2027",
        room_tier=room,
        status=status,
        total_investment=4850.0,
        deposit_amount=1455.0,
        deposit_status="PENDING_CLIENT_AUTHORIZATION",
        final_balance=3395.0,
        final_balance_status="SCHEDULED",
        created_by="KAI Concierge Engine",
    )


@router.post("/cohorts/{sanctuary_slug}/atomic-reserve")
def atomic_reserve_cohort(
    sanctuary_slug: str,
    full_name: str = Query(..., description="Guest full name"),
    email: str = Query(..., description="Guest contact email"),
    phone: str = Query(..., description="Guest telephone number"),
    room_preference: str = "Private Luxury Suite",
    movement_experience: str = "all-levels",
    health_notes: Optional[str] = None,
    waiver_signature: Optional[str] = None,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Atomic Cohort Reservation & Saturated Waitlist Engine:
    Guarantees strict 14-guest maximum capacity per sanctuary cohort.
    If full, atomically diverts to VIP Waitlist with priority queue placement.
    Serialized per cohort in the database to prevent overbooking race conditions.
    """
    clean_name = full_name.strip()
    clean_email = email.strip().lower()
    clean_phone = phone.strip()

    if not clean_name:
        raise HTTPException(status_code=422, detail="Full name cannot be blank")
    if "@" not in clean_email or "." not in clean_email.split("@")[-1]:
        raise HTTPException(status_code=422, detail="Invalid email address format")

    with serialized(db, f"cohort:{sanctuary_slug.strip().lower()}"):
        existing_booking = db.query(Booking).filter(
            slug_equals(Booking.retreat_id, sanctuary_slug),
            func.lower(Booking.email) == clean_email,
            Booking.status.in_(OPEN_BOOKING_STATUSES),
        ).first()
        guest_trips = db.query(CRMTrip).filter(
            slug_equals(CRMTrip.sanctuary_slug, sanctuary_slug), func.lower(CRMTrip.client_email) == clean_email
        ).all()
        live_trip = next((t for t in guest_trips if holds_place(t.status)), None)
        waiting_trip = next((t for t in guest_trips if (t.status or "").upper() in WAITLIST_STATUSES), None)

        cohort = find_cohort(db, sanctuary_slug)
        cohort_capacity = int(cohort.capacity_limit or DEFAULT_CAPACITY) if cohort else DEFAULT_CAPACITY
        active_count = occupied_places(db, sanctuary_slug)

        if live_trip or (existing_booking and not waiting_trip):
            reference = existing_booking.reference_code if existing_booking else live_trip.crm_trip_id
            db.rollback()  # nothing was changed: let the next caller in
            return {
                "allocated": True,
                "status": "ALREADY_RESERVED",
                "booking_reference": reference,
                "message": f"Guest {clean_name} already holds an active reservation ({reference}) for {sanctuary_slug}.",
                "cohort_count": active_count,
                "waitlist_position": None,
                "intake_id": None,
                "draft_id": None,
            }

        cohort_status = (cohort.status or "").strip().upper() if cohort else ""
        if cohort_status in CLOSED_COHORT_STATUSES:
            raise HTTPException(status_code=409, detail=f"{cohort.title} is {cohort_status.replace('_', ' ').lower()} and takes no reservations.")

        if waiting_trip or active_count >= cohort_capacity:
            waitlisted = db.query(StagingIntake).filter(
                slug_equals(StagingIntake.sanctuary_slug, sanctuary_slug),
                StagingIntake.status == "WAITLIST",
            ).order_by(StagingIntake.created_at, StagingIntake.id).all()
            existing_waitlist_count = len(waitlisted)
            position = next((i for i, w in enumerate(waitlisted, 1) if (w.email or "").strip().lower() == clean_email), None)
            existing_waitlist = waitlisted[position - 1] if position else None
            if existing_waitlist or waiting_trip:
                intake_id = existing_waitlist.id if existing_waitlist else None
                db.rollback()
                return {
                    "allocated": False,
                    "status": "WAITLIST",
                    "message": f"{clean_name} is already registered on the VIP Waitlist for {sanctuary_slug}.",
                    "cohort_count": active_count,
                    "waitlist_position": position or max(1, existing_waitlist_count),
                    "intake_id": intake_id,
                    "draft_id": None,
                }
            waitlist_position = existing_waitlist_count + 1

            intake = StagingIntake(
                source_ref="ATOMIC_RESERVE_WAITLIST",
                client_name=full_name.strip(),
                email=email.strip().lower(),
                phone=phone.strip(),
                sanctuary_slug=sanctuary_slug,
                room_tier=room_preference,
                clinical_profile={
                    "movement_experience": movement_experience,
                    "health_notes": health_notes,
                    "waiver_signature": waiver_signature,
                },
                status="WAITLIST",
                consultation_thesis={
                    "sympathetic_tone_hypothesis": "High-intent guest placed on VIP Waitlist due to cohort saturation.",
                    "clinical_flags": ["WAITLIST_PRIORITY"],
                    "recommended_sanctuary": sanctuary_slug,
                    "recommended_room_tier": room_preference,
                }
            )
            db.add(intake)
            # The waitlist staff promote from is made of trips, so the guest needs one to ever be offered a place.
            client = _reservation_client(db, clean_name, clean_email, clean_phone, health_notes, movement_experience, "WAITLISTED")
            waitlist_trip = _reservation_trip(client, clean_name, sanctuary_slug, cohort, room_preference, "WAITLIST")
            db.add(waitlist_trip)
            db.flush()
            intake.crm_contact_id, intake.crm_trip_id = client.crm_contact_id, waitlist_trip.crm_trip_id
            refresh_client_totals(db, client)

            content = (
                f"KAI SANCTUARY WAITLIST CONFIRMATION\n"
                f"Sanctuary: {sanctuary_slug.upper()} (Capacity: {active_count}/{cohort_capacity})\n"
                f"Guest: {full_name} ({email})\n"
                f"VIP Waitlist Priority Position: #{waitlist_position}\n\n"
                f"Dear {full_name},\n"
                f"The sanctuary cohort is currently at full capacity ({cohort_capacity} guests). "
                f"You have been granted VIP Waitlist status. In the event of a suite upgrade, "
                f"rescheduling, or cancellation, your priority placement will automatically activate."
            )

            draft = ActionDraft(
                type="waitlist_notification",
                guest_name=full_name,
                recipient_email=email.strip().lower(),
                content=content,
                status="pending_review",
            )
            db.add(draft)
            db.flush()
            _audit(db, admin, "WAITLIST_GUEST", "staging_intakes", intake.id, {"sanctuary_slug": sanctuary_slug, "position": waitlist_position})
            db.commit()
            db.refresh(intake)
            db.refresh(draft)

            return {
                "allocated": False,
                "status": "WAITLIST",
                "message": f"Sanctuary cohort is currently full ({cohort_capacity}/{cohort_capacity}). {full_name} has been placed on the VIP Waitlist at Position #{waitlist_position}.",
                "cohort_count": active_count,
                "waitlist_position": waitlist_position,
                "intake_id": intake.id,
                "draft_id": draft.id,
            }

        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        ref_code = f"KAI-{''.join(secrets.choice(alphabet) for _ in range(5))}"

        booking = Booking(
            reference_code=ref_code,
            retreat_id=sanctuary_slug,
            retreat_title=f"KAI Sanctuary - {sanctuary_slug.title()}",
            full_name=full_name.strip(),
            email=email.strip().lower(),
            phone=phone.strip(),
            room_preference=room_preference,
            movement_experience=movement_experience,
            passport_valid="yes-valid-6mo",
            health_notes=health_notes,
            status="confirmed",
        )
        db.add(booking)

        client = _reservation_client(db, clean_name, clean_email, clean_phone, health_notes, movement_experience, "COHORT_RESERVED")
        # The place is held, but nothing has been paid: the deposit is recorded when it arrives.
        trip = _reservation_trip(client, clean_name, sanctuary_slug, cohort, room_preference, "PROPOSED_ITINERARY")
        db.add(trip)
        refresh_client_totals(db, client)

        content = (
            f"KAI SANCTUARY CONFIRMATION & WELCOME DOSSIER\n"
            f"Sanctuary: {sanctuary_slug.upper()} | Reference: {ref_code}\n"
            f"Guest: {full_name} ({clean_email})\n"
            f"Suite Reserved: {room_preference}\n"
            f"Cohort Capacity Allocated: {active_count + 1}/{cohort_capacity}\n\n"
            f"Welcome to KAI Sanctuary. Your place in this intimate {cohort_capacity}-guest cohort is being held for you. "
            f"A deposit of ${trip.deposit_amount:,.2f} USD confirms it; our team will contact you to arrange payment."
        )

        draft = ActionDraft(
            type="guest_email_confirmation",
            guest_name=full_name,
            recipient_email=clean_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)

        new_spots_remaining = refresh_spots(db, sanctuary_slug)
        if cohort is not None and new_spots_remaining == 0:
            cohort.status = "WAITLIST"

        db.flush()
        _audit(db, admin, "RESERVE_COHORT_PLACE", "crm_trips", trip.id, {"sanctuary_slug": sanctuary_slug, "booking_reference": ref_code})
        db.commit()
        db.refresh(booking)
        db.refresh(draft)

        return {
            "allocated": True,
            "status": "CONFIRMED",
            "booking_reference": ref_code,
            "cohort_count": active_count + 1,
            "spots_remaining": new_spots_remaining,
            "booking_id": booking.id,
            "draft_id": draft.id,
        }


# ──── Scenario 19: Force Majeure Cohort Postponement & 100% Voucher Protection ────

@router.post("/cohorts/{sanctuary_slug}/force-majeure-postponement")
def postpone_cohort_force_majeure(
    sanctuary_slug: str,
    reason: str = "Severe Tropical Storm / Force Majeure Event",
    rebooking_window_months: int = 12,
    operator_name: str = "Kareena Islam",
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Force Majeure Cohort Postponement & 100% Voucher Protection Engine:
    Safely suspends a retreat cohort due to meteorological or environmental emergencies.
    Guarantees 100% voucher credit protection with zero forfeiture fees, marks trips,
    tags CRM client records, and auto-stages crisis rebooking liaison drafts.
    """
    operator_name = _operator(admin, operator_name)
    # Exact match only: this issues vouchers, so a partial slug must never reach another cohort or year.
    norm_slug = sanctuary_slug.strip().lower()
    with serialized(db, "crm-ledger"):
        lock_cohort(db, norm_slug)
        trips = db.query(CRMTrip).filter(slug_equals(CRMTrip.sanctuary_slug, norm_slug)).populate_existing().with_for_update().all()
        bookings = db.query(Booking).filter(slug_equals(Booking.retreat_id, norm_slug)).all()
        cohort = db.query(SanctuaryCohort).filter(slug_equals(SanctuaryCohort.slug, norm_slug)).first()
        if not (trips or bookings or cohort):
            raise HTTPException(status_code=404, detail=f"No cohort named '{sanctuary_slug}'. Use the full cohort name, for example 'puerto-vallarta-2027'.")
        if cohort:
            cohort.status = "POSTPONED_FORCE_MAJEURE"

        total_protected_credits = 0.0
        affected_trips_data = []
        created_draft_ids = []

        for trip in trips:
            if (trip.status or "").upper() in (
                "CANCELLED",
                "MEDICAL_FREEZE",
                "CANCELLED_WITH_REFUND",
                "CANCELLED_FORFEITED",
                "FORCE_MAJEURE_POSTPONED",
                "COMPLETED",
            ):
                continue

            # Credit equals money collected and kept, less credit already given, so an unpaid proposal gets none.
            credit_amount = round(max(0.0, compute_trip_net_paid(trip) - credited_to_date(trip)), 2)

            total_protected_credits = round(total_protected_credits + credit_amount, 2)
            voucher_code = f"VOUCHER-FM-{norm_slug.upper()[:3]}-{secrets.token_hex(3).upper()}"

            trip.status = "FORCE_MAJEURE_POSTPONED"
            trip.cancellation_record = {
                "type": "FORCE_MAJEURE_POSTPONEMENT",
                "reason": reason,
                "voucher_code": voucher_code,
                "voucher_credit_amount": credit_amount,
                "forfeiture_penalty": 0.0,
                "refunded_to_date": refunded_to_date(trip),
                "credited_to_date": credited_to_date(trip),
                "rebooking_valid_months": rebooking_window_months,
                "processed_by": operator_name,
                "timestamp": datetime.now(timezone.utc).isoformat(),
            }

            # Tag client
            client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()
            if client:
                tags = list(client.tags or [])
                if "FORCE_MAJEURE_VOUCHER_HOLDER" not in tags:
                    tags.append("FORCE_MAJEURE_VOUCHER_HOLDER")
                client.tags = tags

            # Auto-stage crisis liaison draft
            content = (
                f"KAI SANCTUARY CRISIS LIAISON & FORCE MAJEURE POSTPONEMENT\n"
                f"Sanctuary: {norm_slug.upper()} | Guest: {trip.client_name} ({trip.client_email})\n"
                f"Event Notice: {reason}\n"
                f"Voucher Credit Issued: ${credit_amount:,.2f} USD (100% Protection - Zero Forfeiture Penalty)\n"
                f"Guaranteed Voucher Reference: {voucher_code}\n"
                f"Rebooking Guarantee Window: {rebooking_window_months} Months\n\n"
                f"Dear {trip.client_name},\n\n"
                f"Due to extreme force majeure conditions affecting our {norm_slug.title()} sanctuary, "
                f"your upcoming cohort has been safely postponed. Your investment is 100% protected under our "
                f"Sanctuary Guarantee. Voucher {voucher_code} has been issued with zero forfeiture penalty and "
                f"is valid for {rebooking_window_months} months across any KAI sanctuary.\n\n"
                f"Our concierge team is available around the clock to adjust private aviation or commercial flight credits."
            )

            draft = ActionDraft(
                type="crisis_rebooking_liaison",
                guest_name=trip.client_name,
                recipient_email=trip.client_email,
                content=content,
                status="pending_review",
                target_entity_type="crm_trips",
                target_entity_id=trip.id,
            )
            db.add(draft)
            db.flush()
            created_draft_ids.append(draft.id)

            affected_trips_data.append({
                "trip_id": trip.id,
                "guest_name": trip.client_name,
                "email": trip.client_email,
                "voucher_code": voucher_code,
                "credit_amount": credit_amount,
            })

        # Guests who already travelled keep their finished booking.
        completed_emails = {(t.client_email or "").strip().lower() for t in trips if (t.status or "").upper() == "COMPLETED"}
        for b in bookings:
            if (b.email or "").strip().lower() in completed_emails:
                continue
            if b.status not in ["cancelled", "completed", "postponed", "postponed_voucher_issued"]:
                b.status = "postponed_voucher_issued"

        refresh_spots(db, norm_slug)
        _audit(db, admin, "POSTPONE_COHORT", "sanctuary_cohorts", norm_slug, {"reason": reason, "affected_trips": [t["trip_id"] for t in affected_trips_data], "total_credit_usd": total_protected_credits})
        db.commit()

        return {
            "success": True,
            "sanctuary_slug": norm_slug,
            "postponement_reason": reason,
            "rebooking_window_months": rebooking_window_months,
            "affected_trips_count": len(affected_trips_data),
            "total_protected_credits_usd": total_protected_credits,
            "affected_trips": affected_trips_data,
            "draft_ids": created_draft_ids,
            "forfeiture_penalty_rate": 0.0,
        }


# ──── Scenario 21: Somatic Pulse Telemetry & Nurse Bedside Triage ────

class SomaticPulseTriagePayload(BaseModel):
    intake_id: Optional[str] = None
    client_name: Optional[str] = None
    client_email: Optional[str] = None
    sanctuary_slug: str = "nosara"
    day_number: int = 1
    phase: str = "MORNING_AWAKENING"
    restorative_sleep_score: int = 8
    nervous_system_ease: int = 8
    vagal_tone_descriptor: Optional[str] = "Calm & Grounded"
    reported_symptoms: Optional[str] = None
    private_reflection_notes: Optional[str] = None
    operator_name: str = "Clinical Lead"


@router.post("/somatic-pulse/triage")
def triage_somatic_pulse_telemetry(
    payload: SomaticPulseTriagePayload,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    In-Stay Somatic Pulse Telemetry & Clinical Nurse Bedside Triage:
    Evaluates real-time subjective somatic metrics reported during the retreat.
    Detects acute autonomic crashes and dysautonomia spikes (sleep <= 3, ease <= 3),
    pauses sympathetic stressors (cryotherapy, hyperventilation breathwork),
    and auto-stages emergency bedside triage drafts for on-site nursing.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    intake = None
    client = None
    if payload.intake_id:
        intake = db.query(StagingIntake).filter(StagingIntake.id == payload.intake_id).first()
    if not intake and payload.client_email:
        intake = db.query(StagingIntake).filter(StagingIntake.email == payload.client_email.strip().lower()).first()

    guest_name = payload.client_name or (intake.client_name if intake else "Honored Guest")
    guest_email = payload.client_email or (intake.email if intake else "guest@kaisanctuary.com")

    critical_keywords = [
        "dizziness", "tachypnea", "arrhythmia", "chest tightness", "panic",
        "dysautonomia", "faint", "syncope", "severe crash", "tachycardia", "nausea"
    ]
    symptom_text = f"{payload.reported_symptoms or ''} {payload.vagal_tone_descriptor or ''} {payload.private_reflection_notes or ''}".lower()
    has_critical_keyword = any(
        not is_denied(symptom_text, m.start(), m.end()) for k in critical_keywords for m in re.finditer(re.escape(k), symptom_text)
    )

    is_acute_dysautonomia = (
        (payload.restorative_sleep_score <= 3 and payload.nervous_system_ease <= 3)
        or has_critical_keyword
    )

    pulse = GuestSomaticPulse(
        intake_id=payload.intake_id or (intake.id if intake else None),
        guest_name=guest_name,
        sanctuary_slug=payload.sanctuary_slug,
        day_number=payload.day_number,
        phase=payload.phase,
        restorative_sleep_score=max(1, min(10, payload.restorative_sleep_score)),
        nervous_system_ease=max(1, min(10, payload.nervous_system_ease)),
        vagal_tone_descriptor=payload.vagal_tone_descriptor or "Serene",
        private_reflection_notes=f"{payload.private_reflection_notes or ''} [Symptoms: {payload.reported_symptoms or 'None'}]".strip(),
        recorded_at=datetime.now(timezone.utc),
    )
    db.add(pulse)

    if is_acute_dysautonomia:
        alert_level = "CRITICAL_AUTONOMIC_DYSAUTONOMIA_SPIKE"
        triage_status = "URGENT_NURSE_BEDSIDE_EVALUATION"
        contraindication_protocol = "PAUSE_COLD_PLUNGE_AND_HIGH_INTENSITY_BREATHWORK"

        if intake:
            profile = dict(intake.clinical_profile or {})
            profile["active_alert"] = alert_level
            profile["contraindication_hold"] = True
            intake.clinical_profile = profile

        client = db.query(CRMClient).filter(CRMClient.email == guest_email.strip().lower()).first()
        if client:
            tags = list(client.tags or [])
            for t in ["CLINICAL_HOLD", "ACUTE_AUTONOMIC_DRIFT"]:
                if t not in tags:
                    tags.append(t)
            client.tags = tags

        content = (
            f"URGENT CLINICAL TRIAGE: ACUTE AUTONOMIC DYSAUTONOMIA SPIKE\n"
            f"Guest: {guest_name} ({guest_email}) | Sanctuary: {payload.sanctuary_slug.upper()}\n"
            f"Retreat Day: {payload.day_number} | Phase: {payload.phase}\n"
            f"Somatic Telemetry: Restorative Sleep = {payload.restorative_sleep_score}/10, "
            f"Nervous System Ease = {payload.nervous_system_ease}/10\n"
            f"Vagal Descriptor: {payload.vagal_tone_descriptor}\n"
            f"Reported Symptoms: {payload.reported_symptoms or 'Acute subjective dysregulation'}\n\n"
            f"IMMEDIATE ACTIONS REQUIRED:\n"
            f"1. On-site registered nurse bedside check within 15 minutes.\n"
            f"2. Check orthostatic vitals: supine vs. standing BP, resting HR, and peripheral oxygen saturation.\n"
            f"3. PROTOCOL PAUSE: Immediately withhold cryotherapy/cold plunge and active holotropic breathwork.\n"
            f"4. Administer warm organic electrolyte hydration and initiate 1:1 restorative vagal nerve downregulation."
        )

        draft = ActionDraft(
            type="nurse_bedside_triage",
            guest_name=guest_name,
            recipient_email="clinical-concierge@kaisanctuary.com",
            content=content,
            status="pending_review",
        )
        db.add(draft)
        db.flush()
        _audit(db, admin, "SOMATIC_PULSE_TRIAGE", "guest_somatic_pulses", pulse.id, {"guest_name": guest_name, "acute": is_acute_dysautonomia})
        db.commit()
        db.refresh(draft)
        db.refresh(pulse)

        return {
            "triaged": True,
            "alert_level": alert_level,
            "triage_status": triage_status,
            "contraindication_protocol": contraindication_protocol,
            "pulse_id": pulse.id,
            "guest_name": guest_name,
            "draft_id": draft.id,
            "urgent_evaluation_required": True,
        }
    else:
        db.flush()
        _audit(db, admin, "SOMATIC_PULSE_TRIAGE", "guest_somatic_pulses", pulse.id, {"guest_name": guest_name, "acute": is_acute_dysautonomia})
        db.commit()
        db.refresh(pulse)
        return {
            "triaged": True,
            "alert_level": "NOMINAL",
            "triage_status": "ROUTINE_MONITORING",
            "contraindication_protocol": "STANDARD_SOMATIC_INTEGRATION",
            "pulse_id": pulse.id,
            "guest_name": guest_name,
            "draft_id": None,
            "urgent_evaluation_required": False,
        }


# ──── Scenario 23: Batch Flight Disruption & Airport Fleet Re-Sequencing ────

class FlightDisruptionItem(BaseModel):
    client_name: str
    client_email: str
    flight_number: str
    original_arrival_time: str
    updated_arrival_time: str
    delay_minutes: int = Field(0, ge=0, le=1440)
    status: str = "DELAYED"
    connecting_airport: Optional[str] = None
    terminal: Optional[str] = "International Terminal"


class BatchFlightDisruptionRequest(BaseModel):
    disruptions: List[FlightDisruptionItem]
    operator_name: str = "Curbside Fleet Dispatcher"


@router.post("/cohorts/{sanctuary_slug}/batch-flight-disruption")
def resequence_cohort_flight_disruptions(
    sanctuary_slug: str,
    payload: BatchFlightDisruptionRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Curbside Airport Chauffeur Fleet Re-Sequencing Engine:
    Ingests cascading flight delays across arriving cohort guests.
    Updates CRMTrip and FlightConcierge records, dynamically clusters
    passengers into luxury transfer vehicles with max 35-minute runway wait windows,
    and auto-stages updated driver fleet manifests.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    norm_slug = sanctuary_slug.strip().lower()
    updated_trips = []
    active_passengers = []
    cancelled_passengers = []

    for item in payload.disruptions:
        clean_email = item.client_email.strip().lower()
        trip = db.query(CRMTrip).filter(
            func.lower(CRMTrip.client_email) == clean_email,
            slug_equals(CRMTrip.sanctuary_slug, norm_slug),
            CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES),
        ).populate_existing().with_for_update().first()

        flight_data = {
            "flight_number": item.flight_number,
            "original_arrival": item.original_arrival_time,
            "updated_arrival": item.updated_arrival_time,
            "delay_minutes": item.delay_minutes,
            "status": item.status.upper(),
            "connecting_airport": item.connecting_airport,
            "terminal": item.terminal,
            "last_synced_at": datetime.now(timezone.utc).isoformat(),
        }

        if trip:
            merged_flight = dict(trip.smart_flight) if isinstance(trip.smart_flight, dict) else {}
            merged_flight.update(flight_data)
            trip.smart_flight = merged_flight
            updated_trips.append(trip.id)

        if item.status.upper() == "CANCELLED":
            cancelled_passengers.append({
                "name": item.client_name,
                "email": clean_email,
                "flight": item.flight_number,
            })
        else:
            active_passengers.append({
                "name": item.client_name,
                "email": clean_email,
                "flight": item.flight_number,
                "arrival_time": item.updated_arrival_time,
                "delay_minutes": item.delay_minutes,
                "status": item.status.upper(),
                "terminal": item.terminal or "Terminal 2",
            })

    # Sort active passengers by arrival time
    def landing(passenger: Dict[str, Any]) -> Optional[datetime]:
        """In UTC, so arrivals given in different time zones are put in the order they really land."""
        try:
            return as_utc(datetime.fromisoformat(str(passenger["arrival_time"]).replace("Z", "+00:00"))).astimezone(timezone.utc)
        except ValueError:
            return None

    active_passengers.sort(key=lambda p: landing(p) or datetime.max.replace(tzinfo=timezone.utc))

    # Cluster passengers into vehicles: max window 35 minutes, max 3 per SUV or 6 per Sprinter
    vehicle_clusters = []
    current_cluster = []
    cluster_ref_time = None

    for p in active_passengers:
        if not current_cluster:
            current_cluster.append(p)
            cluster_ref_time = landing(p)
        else:
            lands = landing(p)
            # Without a readable time nobody can say the guest lands with the others, so they get their own car.
            diff_mins = (lands - cluster_ref_time).total_seconds() / 60.0 if lands and cluster_ref_time else None

            if diff_mins is not None and diff_mins <= 35 and len(current_cluster) < 4:
                current_cluster.append(p)
            else:
                vehicle_clusters.append(current_cluster)
                current_cluster = [p]
                cluster_ref_time = lands

    if current_cluster:
        vehicle_clusters.append(current_cluster)

    assigned_fleet = []
    vehicle_types = ["Cadillac Escalade ESV (Private)", "Mercedes-Benz Sprinter Executive", "Lincoln Navigator L"]
    chauffeurs = ["Mateo Calderón", "Diego Morales", "Alvaro Santos", "Carlos Vega"]

    for idx, cluster in enumerate(vehicle_clusters):
        v_type = vehicle_types[idx % len(vehicle_types)]
        driver = chauffeurs[idx % len(chauffeurs)]
        pickup_eta = cluster[-1]["arrival_time"]

        assigned_fleet.append({
            "run_id": f"RUN-{norm_slug.upper()[:3]}-{idx+1:02d}",
            "vehicle_type": v_type,
            "chauffeur_name": driver,
            "estimated_departure_time": pickup_eta,
            "passenger_count": len(cluster),
            "passengers": [
                {
                    "name": c["name"],
                    "flight": c["flight"],
                    "arrival": c["arrival_time"],
                    "terminal": c["terminal"],
                }
                for c in cluster
            ],
            "vehicle_amenities": "Chilled young coconut water, eucalyptus cold towels, ambient acoustic frequencies"
        })

    manifest_lines = []
    for run in assigned_fleet:
        manifest_lines.append(f"[{run['run_id']}] {run['vehicle_type']} | Chauffeur: {run['chauffeur_name']}")
        manifest_lines.append(f"  Curbside Staging Time: {run['estimated_departure_time']}")
        for pax in run["passengers"]:
            manifest_lines.append(f"   * Guest: {pax['name']} | Flight: {pax['flight']} @ {pax['arrival']} ({pax['terminal']})")
        manifest_lines.append("")

    cancelled_lines = ""
    if cancelled_passengers:
        cancelled_lines = "\nCANCELLED FLIGHTS (EMERGENCY AIR LIAISON REQUIRED):\n" + "\n".join(
            f"   * {c['name']} ({c['email']}) - Flight {c['flight']}" for c in cancelled_passengers
        )

    content = (
        f"KAI SANCTUARY - RE-SEQUENCED AIRPORT CHAUFFEUR FLEET MANIFEST\n"
        f"Sanctuary Cohort: {norm_slug.upper()} | Coordinated by: {payload.operator_name}\n"
        f"Total Disrupted Inbounds: {len(payload.disruptions)} | Rescheduled Fleet Runs: {len(assigned_fleet)}\n\n"
        f"DISPATCH RUN SCHEDULE:\n"
        + "\n".join(manifest_lines)
        + f"{cancelled_lines}\n\n"
        f"All vehicles stocked with chilled coconut water, cold towels, and private terminal paging tablets."
    )

    draft = ActionDraft(
        type="chauffeur_fleet_manifest",
        guest_name=f"Cohort {norm_slug.title()} Fleet",
        recipient_email="ground-logistics@kaisanctuary.com",
        content=content,
        status="pending_review",
    )
    db.add(draft)
    _audit(db, admin, "RESEQUENCE_FLIGHTS", "sanctuary_cohorts", norm_slug, {"disruptions": len(payload.disruptions)})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "sanctuary_slug": norm_slug,
        "total_disruptions_processed": len(payload.disruptions),
        "active_passengers_count": len(active_passengers),
        "cancelled_passengers_count": len(cancelled_passengers),
        "fleet_runs_count": len(assigned_fleet),
        "fleet_runs": assigned_fleet,
        "cancelled_passengers": cancelled_passengers,
        "draft_id": draft.id,
    }


# ──── Scenario 25: Cohort Allergen Cross-Contamination & Kitchen Quarantine ────

class AllergenQuarantineRequest(BaseModel):
    contaminated_item: str = "Artisanal Macadamia Nut Butter Batch #NUT-8821"
    allergen_category: str = "TREE_NUT"
    safe_alternative: str = "Organic Raw Sunflower Seed Butter & Tahini"
    action_notes: Optional[str] = "Sanitize blender carafes, wipe prep surfaces, check epi-pens"
    operator_name: str = "Executive Chef & Nurse Concierge"


@router.post("/cohorts/{sanctuary_slug}/allergen-quarantine-protocol")
def trigger_allergen_quarantine_protocol(
    sanctuary_slug: str,
    payload: AllergenQuarantineRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Cohort Allergen Cross-Contamination & Emergency Kitchen Quarantine Engine:
    Scans all cohort guests, audits clinical & dietary contraindications,
    flags guests with anaphylaxis / tree nut / seed allergies for immediate isolation,
    sanitizes culinary stations with safe seed-butter substitutions,
    and auto-stages emergency chef advisory directives.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    norm_slug = sanctuary_slug.strip().lower()
    trips = db.query(CRMTrip).filter(
        slug_equals(CRMTrip.sanctuary_slug, norm_slug),
        CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES),
    ).all()
    clients_by_id = _clients_for(db, trips)

    high_risk_guests = []
    precautionary_guests = []

    for trip in trips:
        client = clients_by_id.get(trip.client_id)
        # In a contamination event an unconfirmed allergy is treated as a real one.
        is_high_risk = bool(client and allergy_level(client.dietary_requirements, client.health_notes))

        guest_info = {
            "trip_id": trip.id,
            "guest_name": trip.client_name,
            "email": trip.client_email,
            "room_tier": trip.room_tier,
            "dietary_notes": client.dietary_requirements if client else "None noted",
        }

        if is_high_risk:
            high_risk_guests.append(guest_info)
            if client:
                tags = list(client.tags or [])
                if "ALLERGEN_QUARANTINE_VERIFIED" not in tags:
                    tags.append("ALLERGEN_QUARANTINE_VERIFIED")
                client.tags = tags
        else:
            precautionary_guests.append(guest_info)

    high_risk_lines = "\n".join(
        f"   * [HIGH RISK] {g['guest_name']} ({g['room_tier']}) - Notes: {g['dietary_notes']}"
        for g in high_risk_guests
    ) if high_risk_guests else "   * None identified in primary cohort"

    content = (
        f"EMERGENCY KITCHEN QUARANTINE DIRECTIVE: ALLERGEN CROSS-CONTAMINATION\n"
        f"Sanctuary: {norm_slug.upper()} | Authorized by: {payload.operator_name}\n"
        f"Contaminated Inbound Item: {payload.contaminated_item} ({payload.allergen_category})\n"
        f"Mandated Safe Substitution: {payload.safe_alternative}\n\n"
        f"IMMEDIATE PROTOCOL MANDATES:\n"
        f"1. Immediately seize and quarantine batch '{payload.contaminated_item}' from villa pantry.\n"
        f"2. Sanitize all Vitamix carafes, cutting boards, and cold prep surfaces with food-grade sanitizing wash.\n"
        f"3. High-Risk Guests with Anaphylaxis / Tree Nut Sensitivities:\n"
        f"{high_risk_lines}\n\n"
        f"4. On-site RN Kareena Islam alerted to verify medical readiness and epinephrine availability."
    )

    draft = ActionDraft(
        type="kitchen_allergen_quarantine_alert",
        guest_name=f"Cohort {norm_slug.title()} Kitchen Brigade",
        recipient_email="executive-chef@kaisanctuary.com",
        content=content,
        status="pending_review",
    )
    db.add(draft)
    _audit(db, admin, "ALLERGEN_QUARANTINE", "sanctuary_cohorts", norm_slug, {"item": payload.contaminated_item, "high_risk_count": len(high_risk_guests)})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "sanctuary_slug": norm_slug,
        "contaminated_item": payload.contaminated_item,
        "safe_alternative": payload.safe_alternative,
        "total_guests_audited": len(trips),
        "high_risk_count": len(high_risk_guests),
        "precautionary_count": len(precautionary_guests),
        "high_risk_guests": high_risk_guests,
        "precautionary_guests": precautionary_guests,
        "draft_id": draft.id,
    }


# ──── Scenario 26: Private Air Charter Manifest & Crew Rest Compliance ────

class PrivateCharterManifestRequest(BaseModel):
    aircraft_type: str = "Gulfstream G650ER"
    tail_number: str = "N889KJ"
    operator_name: str = "NetJets VIP Flight Operations"
    origin_icao: str = "KTEB"
    destination_icao: str = "MMPR"
    fbo_handling_agent: str = "Aerotron FBO Puerto Vallarta"
    departure_time: str = "To be confirmed"
    estimated_arrival_time: str = "To be confirmed"
    passenger_count: int = Field(4, ge=0, le=100)
    total_luggage_weight_lbs: float = Field(480.0, ge=0, le=100_000, allow_inf_nan=False)
    cargo_equipment_weight_lbs: float = Field(180.0, ge=0, le=100_000, allow_inf_nan=False)
    pilot_duty_hours: float = Field(7.5, ge=0, le=48, allow_inf_nan=False)
    notes: Optional[str] = None


@router.post("/trips/{trip_id}/private-charter-manifest")
def process_private_charter_manifest(
    trip_id: str,
    payload: PrivateCharterManifestRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Private Aviation Charter Manifest & FBO Handling Verification:
    Computes Weight & Balance against aircraft limits, audits pilot duty hours
    under FAA Part 135 regulations (14h duty cap), registers tarmac FBO frequencies,
    and auto-stages private airfield liaison briefings.
    """
    trip = load_trip_for_update(db, trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    max_payload_lbs = 2500.0 if "g650" in payload.aircraft_type.lower() else 1800.0
    passenger_weight_lbs = payload.passenger_count * 185.0
    total_cargo_lbs = payload.total_luggage_weight_lbs + payload.cargo_equipment_weight_lbs
    gross_payload_lbs = passenger_weight_lbs + total_cargo_lbs
    weight_balance_cleared = gross_payload_lbs <= max_payload_lbs

    crew_duty_cleared = payload.pilot_duty_hours <= 14.0
    crew_status = "FAA_PART_135_COMPLIANT" if crew_duty_cleared else "DUTY_LIMIT_EXCEEDED_RELIEF_CREW_MANDATED"

    flight_info = {
        "aircraft_type": payload.aircraft_type,
        "tail_number": payload.tail_number,
        "charter_operator": payload.operator_name,
        "routing": f"{payload.origin_icao} -> {payload.destination_icao}",
        "departure": payload.departure_time,
        "estimated_arrival": payload.estimated_arrival_time,
        "fbo_handling_agent": payload.fbo_handling_agent,
        "passenger_count": payload.passenger_count,
        "gross_payload_lbs": gross_payload_lbs,
        "weight_balance_status": "CLEARED" if weight_balance_cleared else "OVERWEIGHT",
        "crew_duty_status": crew_status,
        "dispatch_approved": weight_balance_cleared and crew_duty_cleared,
        "last_updated": datetime.now(timezone.utc).isoformat(),
    }
    trip.smart_flight = {**(trip.smart_flight if isinstance(trip.smart_flight, dict) else {}), **flight_info}

    content = (
        f"PRIVATE AVIATION CHARTER BRIEFING & FBO TARMAC MANIFEST\n"
        f"Guest / Group Lead: {trip.client_name} | Trip: {trip.title}\n"
        f"Aircraft: {payload.aircraft_type} ({payload.tail_number}) | Operator: {payload.operator_name}\n"
        f"Flight Route: {payload.origin_icao} -> {payload.destination_icao}\n"
        f"Scheduled Touchdown: {payload.estimated_arrival_time}\n"
        f"FBO Handling: {payload.fbo_handling_agent}\n"
        f"Gross Payload: {gross_payload_lbs:.1f} lbs / {max_payload_lbs:.1f} lbs limit "
        f"({'CLEARED' if weight_balance_cleared else 'EXCEEDED'})\n"
        f"Crew Part 135 Duty Status: {crew_status} ({payload.pilot_duty_hours:.1f} hrs)\n\n"
        f"TARMAC PROTOCOL: Chauffeur vehicle cleared for airside tarmac escort. "
        f"Luggage assistance for {payload.total_luggage_weight_lbs} lbs baggage + {payload.cargo_equipment_weight_lbs} lbs somatic equipment."
    )

    draft = ActionDraft(
        type="private_air_charter_briefing",
        guest_name=trip.client_name,
        recipient_email=trip.client_email,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=trip.id,
    )
    db.add(draft)
    _audit(db, admin, "UPDATE_CHARTER_MANIFEST", "crm_trips", trip.id, {"tail_number": payload.tail_number})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "trip_id": trip.id,
        "aircraft": payload.aircraft_type,
        "tail_number": payload.tail_number,
        "gross_payload_lbs": gross_payload_lbs,
        "max_payload_lbs": max_payload_lbs,
        "weight_balance_cleared": weight_balance_cleared,
        "crew_duty_hours": payload.pilot_duty_hours,
        "crew_duty_cleared": crew_duty_cleared,
        "dispatch_approved": weight_balance_cleared and crew_duty_cleared,
        "draft_id": draft.id,
    }


# ──── Scenario 27: Room Conflict Resolution & Complimentary Upgrade ────

class RoomConflictResolveRequest(BaseModel):
    conflicted_room_tier: str = "Presidential Oceanfront Villa"
    upgrade_room_tier: str = "Cliffside Stillness Villa"
    complimentary_spa_credit: float = 500.00
    operator_name: str = "Kareena Islam"


@router.post("/cohorts/{sanctuary_slug}/resolve-room-conflict")
def resolve_room_allocation_conflict(
    sanctuary_slug: str,
    payload: RoomConflictResolveRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Room Allocation Conflict Resolution & VIP Complimentary Upgrade Engine:
    Detects suite double-allocations, arbitrates using client lifetime spend & booking timestamps,
    awards the secondary guest a complimentary tier upgrade at $0.00,
    attaches wellness spa credits, and auto-stages founder conciliation letters.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    norm_slug = sanctuary_slug.strip().lower()
    trips = db.query(CRMTrip).filter(
        slug_equals(CRMTrip.sanctuary_slug, norm_slug),
        CRMTrip.room_tier == payload.conflicted_room_tier,
        CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES),
    ).all()

    if len(trips) <= 1:
        return {
            "conflict_detected": False,
            "message": f"No room allocation conflict detected for {payload.conflicted_room_tier} in {norm_slug}.",
            "active_trips_in_tier": len(trips),
        }

    def _get_priority(t: CRMTrip):
        c = db.query(CRMClient).filter(CRMClient.id == t.client_id).first()
        spend = c.total_lifetime_spend if c else 0.0
        created_ts = t.created_at.timestamp() if t.created_at else 0
        return (spend, -created_ts)

    sorted_trips = sorted(trips, key=_get_priority, reverse=True)
    primary_trip = sorted_trips[0]
    secondary_trip = sorted_trips[1]

    secondary_trip.room_tier = payload.upgrade_room_tier
    client_b = db.query(CRMClient).filter(CRMClient.id == secondary_trip.client_id).first()
    if client_b:
        tags = list(client_b.tags or [])
        for t in ["COMPLIMENTARY_SUITE_UPGRADE", "VIP_CONCILIATION_CREDIT"]:
            if t not in tags:
                tags.append(t)
        client_b.tags = tags

    content = (
        f"KAI SANCTUARY - VIP COMPLIMENTARY SUITE UPGRADE & WELCOME NOTICE\n"
        f"Guest: {secondary_trip.client_name} ({secondary_trip.client_email})\n"
        f"Sanctuary: {norm_slug.upper()} | Coordinated by Founder: {payload.operator_name}\n\n"
        f"Dear {secondary_trip.client_name},\n\n"
        f"To ensure you have extra space and quiet privacy during your upcoming retreat, "
        f"our founders have upgraded your accommodation to our premier {payload.upgrade_room_tier} "
        f"with our compliments (Value: +$4,350.00 complimentary upgrade).\n\n"
        f"In addition, we have credited ${payload.complimentary_spa_credit:,.2f} USD to your personal sanctuary folio "
        f"for restorative bodywork and private hydrotherapy sessions.\n\n"
        f"We look forward to welcoming you into deep stillness."
    )

    draft = ActionDraft(
        type="vip_room_reallocation_letter",
        guest_name=secondary_trip.client_name,
        recipient_email=secondary_trip.client_email,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=secondary_trip.id,
    )
    db.add(draft)
    _audit(db, admin, "RESOLVE_ROOM_CONFLICT", "crm_trips", secondary_trip.id, {"new_room": payload.upgrade_room_tier, "spa_credit": payload.complimentary_spa_credit})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "conflict_detected": True,
        "sanctuary_slug": norm_slug,
        "conflicted_tier": payload.conflicted_room_tier,
        "primary_guest": {
            "name": primary_trip.client_name,
            "retained_room": primary_trip.room_tier,
        },
        "reallocated_guest": {
            "name": secondary_trip.client_name,
            "new_room": secondary_trip.room_tier,
            "upgrade_fee_charged": 0.00,
            "complimentary_credit_usd": payload.complimentary_spa_credit,
        },
        "draft_id": draft.id,
    }


# ──── Scenario 28: Microclimate Weather Itinerary Rescheduling Pivot ────

def _moved_indoors(block: Any, indoor_versions: Dict[str, str], first_day: Optional[date], affected_day: Optional[date], event: str) -> Any:
    """
    One itinerary entry after a weather change. Only the affected day moves; what the guest was promised (title,
    description, time) stays readable. When the day cannot be worked out, only known outdoor activities move.
    """
    if isinstance(block, str):
        return indoor_versions.get(block, block)
    if not isinstance(block, dict):
        return block
    activity = block.get("activity") or ""
    outdoor = activity in indoor_versions or block.get("title") in indoor_versions
    held_on = parse_date(block.get("date"))
    if not held_on and first_day and str(block.get("day") or "").isdigit():
        held_on = first_day + timedelta(days=int(block["day"]) - 1)
    if held_on and affected_day:
        if held_on != affected_day:
            return block
    elif not outdoor:
        return block
    moved = {**block, "location": "Indoor Geodesic Sanctuary Dome", "weather_note": f"Moved indoors: {event}"}
    if activity:
        moved["activity"] = indoor_versions.get(activity, activity)
    return moved


class WeatherItineraryPivotRequest(BaseModel):
    weather_event: str = "Tropical Rain Squall & 40kt Coastal Wind Shift"
    precipitation_probability: float = 95.0
    wind_gust_kmh: float = 48.0
    severity: str = "SEVERE_WEATHER_ALERT"
    affected_date: str = "Date to be confirmed"
    operator_name: str = "Armaan & Kareena Islam"


@router.post("/cohorts/{sanctuary_slug}/weather-itinerary-pivot")
def pivot_cohort_weather_itinerary(
    sanctuary_slug: str,
    payload: WeatherItineraryPivotRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Microclimate Weather Anomaly & Dynamic Somatic Itinerary Pivot:
    Detects sudden precipitation and squalls, dynamically adapts daily retreat
    blocks from outdoor elements to indoor Geodesic Sanctuary Domes,
    and auto-stages guest reassurance and tea lounge announcements.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    norm_slug = sanctuary_slug.strip().lower()
    trips = db.query(CRMTrip).filter(
        slug_equals(CRMTrip.sanctuary_slug, norm_slug),
        CRMTrip.status.notin_([*INACTIVE_TRIP_STATUSES, "INQUIRY", "PROPOSED_ITINERARY"]),
    ).populate_existing().with_for_update().all()
    affected_day = parse_date(payload.affected_date)

    itinerary_pivot_map = {
        "Sunrise Banderas Bay Beach Pranayama": "Geodesic Sanctuary Dome Breathwork & 432Hz Sound Immersion",
        "Outdoor Ocean Hydrotherapy Circuit": "Indoor Thermal Magnesium Flotation & Infrared Vitality Circuit",
        "Coastal Cliffside Walking Meditation": "Pavilion Somatic Psoas Release & Guided Restorative Nidra",
        "Open-Air Starlight Terrace Dining": "Candlelit Hacienda Glass Conservatory Dining",
    }

    updated_trips_count = 0
    for trip in trips:
        blocks = trip.itinerary_blocks if isinstance(trip.itinerary_blocks, list) else []
        first_day = parse_trip_window(trip.dates)[0]
        pivoted_blocks = [_moved_indoors(b, itinerary_pivot_map, first_day, affected_day, payload.weather_event) for b in blocks]
        if pivoted_blocks == blocks:
            continue
        trip.itinerary_blocks = pivoted_blocks
        updated_trips_count += 1

    content = (
        f"KAI SANCTUARY - MICROCLIMATE WEATHER ADAPTATION & RETREAT SCHEDULE PIVOT\n"
        f"Sanctuary: {norm_slug.upper()} | Date: {payload.affected_date}\n"
        f"Telemetry Notice: {payload.weather_event} (Precipitation: {payload.precipitation_probability}%, Gusts: {payload.wind_gust_kmh} km/h)\n"
        f"Guidance by Founders: {payload.operator_name}\n\n"
        f"Dear Guests,\n\n"
        f"Due to morning coastal squalls across the bay, we have moved our morning sessions inside to our "
        f"climate-controlled Geodesic Sanctuary Dome and heated Magnesium Flotation Suites.\n\n"
        f"REVISED DAILY FLOW:\n"
        f" • 07:30 AM — Geodesic Sanctuary Dome Breathwork & 432Hz Crystal Sound Immersion\n"
        f" • 10:30 AM — Thermal Magnesium Hydrotherapy & Infrared Sauna\n"
        f" • 02:00 PM — Restorative Somatic Psoas Release with Nurse Kareena\n"
        f" • 07:00 PM — Candlelit Glass Conservatory Farm-to-Table Gastronomy\n\n"
        f"Hot botanical adaptogen teas and warm cashmere wraps are staged in the main pavilion."
    )

    draft = ActionDraft(
        type="weather_itinerary_pivot_announcement",
        guest_name=f"Cohort {norm_slug.title()} Guests",
        recipient_email="concierge@kaisanctuary.com",
        content=content,
        status="pending_review",
    )
    db.add(draft)
    _audit(db, admin, "WEATHER_ITINERARY_PIVOT", "sanctuary_cohorts", norm_slug, {"weather_event": payload.weather_event, "updated_trips": updated_trips_count})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "sanctuary_slug": norm_slug,
        "weather_event": payload.weather_event,
        "affected_date": payload.affected_date,
        "updated_trips_count": updated_trips_count,
        "draft_id": draft.id,
    }


# ──── Scenario 29: Inbound Review & Negative Sentiment Service Recovery ────

class ReviewIngestTriageRequest(BaseModel):
    sanctuary_slug: str
    guest_name: str
    guest_email: str
    stay_dates: str = "Fall 2027"
    overall_rating: float = Field(5.0, ge=1.0, le=5.0)
    deep_sleep_score: float = Field(95.0, ge=0.0, le=100.0)
    quietude_score: float = Field(98.0, ge=0.0, le=100.0)
    clinical_attentiveness_score: float = Field(99.0, ge=0.0, le=100.0)
    review_text: str = Field(..., min_length=1, max_length=5000)
    source: str = "POST_RETREAT_SURVEY"


@router.post("/reviews/ingest-with-sentiment-triage")
def ingest_review_with_sentiment_triage(
    payload: ReviewIngestTriageRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Post-Retreat Review Sentiment Triage & Service Recovery Engine:
    Evaluates guest post-retreat feedback, detects negative acoustic or clinical disruptions,
    triggers immediate Founder Red-Alerts with pre-approved $1,500 recovery vouchers,
    and auto-stages 1:1 call drafts for Kareena Islam.
    """
    norm_slug = payload.sanctuary_slug.strip().lower()
    clean_email = payload.guest_email.strip().lower()

    # Neutralize benign wellness praise phrases (e.g. "cold plunge", "pain relief", "zero noise")
    # so 5-star reviews don't falsely trigger $1,500 service-recovery red alerts.
    sanitized_review = payload.review_text.lower()
    for benign in (
        "cold plunge", "cold immersion", "cold therapy", "cold water", "cold towel",
        "pain relief", "pain-free", "pain free", "no pain", "zero pain",
        "no noise", "zero noise", "without noise", "no delay", "zero delay",
    ):
        sanitized_review = sanitized_review.replace(benign, " ")

    negative_keywords = [
        "noise", "generator", "disrupted", "disappointed", "unacceptable",
        "strained", "pain", "injury", "headache", "rude", "delayed", "cold"
    ]
    has_negative_keyword = any(re.search(rf"\b{re.escape(k)}\b", sanitized_review) for k in negative_keywords)
    is_critical_negative = payload.overall_rating <= 2.5 or has_negative_keyword

    if is_critical_negative:
        sentiment_label = "SERVICE_RECOVERY_REQUIRED"
        triage_priority = "FOUNDER_RED_ALERT"
        recovery_voucher = f"RECOVERY-VOUCHER-{secrets.token_hex(3).upper()}"

        client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()
        if client:
            tags = list(client.tags or [])
            for t in ["EXPERIENCE_RECOVERY_REQUIRED", "FOUNDER_CALL_SCHEDULED"]:
                if t not in tags:
                    tags.append(t)
            client.tags = tags

        content = (
            f"FOUNDER RED-ALERT: POST-RETREAT EXPERIENCE RECOVERY OUTREACH\n"
            f"Guest: {payload.guest_name} ({clean_email}) | Sanctuary: {norm_slug.upper()}\n"
            f"Reported Rating: {payload.overall_rating}/5.0 (Quietude: {payload.quietude_score}%, Sleep: {payload.deep_sleep_score}%)\n"
            f"Flagged Grievance: '{payload.review_text}'\n"
            f"Pre-Approved Service Recovery Voucher: ${1500.00:,.2f} USD ({recovery_voucher})\n\n"
            f"FOUNDER ACTION REQUIRED (Kareena Islam, BSN, RN):\n"
            f"1. Conduct personal phone call to {payload.guest_name} within 4 hours.\n"
            f"2. Acknowledge and apologize for the acoustic/session disruption.\n"
            f"3. Offer 1:1 complimentary clinical musculoskeletal evaluation if physical strain reported.\n"
            f"4. Extend $1,500 future retreat credit ({recovery_voucher}) toward any 2027 sanctuary."
        )

        draft = ActionDraft(
            type="founder_service_recovery_call",
            guest_name=payload.guest_name,
            recipient_email=clean_email,
            content=content,
            status="pending_review",
        )
    else:
        sentiment_label = "DEEPLY_RESTORATIVE"
        triage_priority = "VERIFIED_TESTIMONIAL_CANDIDATE"
        recovery_voucher = None

        content = (
            f"KAI SANCTUARY - POST-RETREAT INTEGRATION & CONTINUITY GRATITUDE\n"
            f"Guest: {payload.guest_name} | Sanctuary: {norm_slug.upper()}\n"
            f"Reflection: '{payload.review_text}'\n\n"
            f"Dear {payload.guest_name},\n"
            f"Thank you for sharing your restorative journey with us. Your words embody the stillness "
            f"we strive to cultivate. As you transition into your 30-day post-retreat continuity arc, "
            f"remember to maintain your morning 4-7-8 vagal breathwork and evening blue-light dampening."
        )

        draft = ActionDraft(
            type="post_retreat_continuity_gratitude",
            guest_name=payload.guest_name,
            recipient_email=clean_email,
            content=content,
            status="pending_review",
        )

    rev = DestinationReview(
        sanctuary_slug=norm_slug,
        guest_name=payload.guest_name,
        stay_dates=payload.stay_dates,
        overall_rating=payload.overall_rating,
        deep_sleep_score=payload.deep_sleep_score,
        quietude_score=payload.quietude_score,
        clinical_attentiveness_score=payload.clinical_attentiveness_score,
        review_text=payload.review_text,
        sentiment_label=sentiment_label,
        source=payload.source,
        status="PUBLISHED" if not is_critical_negative else "HELD_FOR_FOUNDER_REVIEW",
    )
    db.add(rev)
    db.add(draft)
    db.flush()
    _audit(db, admin, "INGEST_REVIEW", "destination_reviews", rev.id, {"guest_name": payload.guest_name, "rating": payload.overall_rating})
    db.commit()
    db.refresh(rev)
    db.refresh(draft)

    return {
        "success": True,
        "review_id": rev.id,
        "sentiment_label": sentiment_label,
        "triage_priority": triage_priority,
        "is_critical_negative": is_critical_negative,
        "recovery_voucher": recovery_voucher,
        "draft_id": draft.id,
    }


# ──── Scenario 31: Lost Luggage Crisis & Sanctuary Wardrobe Staging ────

class LostLuggageEmergencyRequest(BaseModel):
    carrier_airline: str = "American Airlines"
    flight_number: str = "AA 1042"
    baggage_claim_tag: str = "AA-BAG-782910"
    missing_bags_count: int = 1
    courier_tracking_url: Optional[str] = "https://wheremybag.aa.com/trace?tag=AA-BAG-782910"
    guest_top_size: str = "Medium"
    guest_bottom_size: str = "Medium"
    guest_shoe_size: str = "8.5 US / 39 EU"
    preferred_colors: List[str] = ["Earthy Linen", "Sage", "Terracotta"]
    operator_name: str = "Kareena Islam"


@router.post("/trips/{trip_id}/lost-luggage-emergency")
def handle_lost_luggage_emergency(
    trip_id: str,
    payload: LostLuggageEmergencyRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Lost Luggage Crisis & Luxury Sanctuary Wardrobe Concierge Engine:
    Tracks delayed commercial baggage claims, provisions complimentary organic capsule
    wardrobes from the sanctuary boutique (2x yoga sets, 1x evening linen, sleepwear),
    and auto-stages resort front-desk courier security clearance drafts.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()
    if client:
        tags = list(client.tags or [])
        for t in ["LOST_LUGGAGE_CONCIERGE_ACTIVE", "AIRLINE_BAGGAGE_CLAIM"]:
            if t not in tags:
                tags.append(t)
        client.tags = tags

    flight_dict = dict(trip.smart_flight or {})
    flight_dict["lost_luggage_incident"] = {
        "status": "AIRLINE_TRACING_ACTIVE",
        "carrier": payload.carrier_airline,
        "flight": payload.flight_number,
        "claim_tag": payload.baggage_claim_tag,
        "bags_missing": payload.missing_bags_count,
        "tracking_url": payload.courier_tracking_url,
        "reported_at": datetime.now(timezone.utc).isoformat(),
        "wardrobe_capsule_provided": True,
    }
    trip.smart_flight = flight_dict

    capsule_items = [
        f"2x Organic Bamboo Ribbed Yoga Sets ({payload.guest_top_size} Top / {payload.guest_bottom_size} Bottom)",
        f"1x Italian Pure Linen Evening Lounge Set in {payload.preferred_colors[0] if payload.preferred_colors else 'Linen'}",
        f"1x Botanical Washed Organic Cotton Bathrobe & Sleepwear",
        f"1x Natural Jute Resort Slides (Size {payload.guest_shoe_size})",
        "1x Luxury Botanical Skincare Kit (Reef-Safe SPF 50+, Botanical Bug Spray, Adaptogenic Face Mist)",
    ]

    content = (
        f"KAI SANCTUARY - LOST LUGGAGE CONCIERGE & COMPLIMENTARY WARDROBE PROVISION\n"
        f"Guest: {trip.client_name} ({trip.client_email}) | Trip: {trip.title}\n"
        f"Missing Baggage Claim: {payload.baggage_claim_tag} ({payload.carrier_airline} {payload.flight_number})\n"
        f"Courier Tracking: {payload.courier_tracking_url or 'Pending carrier handover'}\n"
        f"Coordinated by: {payload.operator_name}\n\n"
        f"COMPLIMENTARY BOUTIQUE CAPSULE WARDROBE STAGED ($0.00 Folio Waiver):\n"
        + "\n".join(f" • {item}" for item in capsule_items)
        + f"\n\nRESORT COURIER CLEARANCE:\n"
        f"Front gate security instructed to receive courier package for claim {payload.baggage_claim_tag} "
        f"24/7 and deliver immediately to suite {trip.room_tier}."
    )

    draft = ActionDraft(
        type="lost_luggage_concierge_briefing",
        guest_name=trip.client_name,
        recipient_email=trip.client_email,
        content=content,
        status="pending_review",
        target_entity_type="crm_trips",
        target_entity_id=trip.id,
    )
    db.add(draft)
    _audit(db, admin, "LOST_LUGGAGE", "crm_trips", trip.id, {"flight_number": payload.flight_number})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "trip_id": trip.id,
        "claim_tag": payload.baggage_claim_tag,
        "carrier": payload.carrier_airline,
        "wardrobe_staged": True,
        "capsule_items": capsule_items,
        "draft_id": draft.id,
    }


# ──── Scenario 32: Altitude & Thermal Shock Clinical Escalation ────

class ThermalShockEscalationRequest(BaseModel):
    intake_id: Optional[str] = None
    client_email: Optional[str] = None
    client_name: Optional[str] = None
    sanctuary_slug: str = "nosara"
    day_number: int = Field(2, ge=0, le=60)
    spo2_percent: float = Field(88.0, ge=0, le=100, allow_inf_nan=False)
    resting_hr_bpm: int = Field(118, ge=0, le=300)
    core_temp_c: float = Field(35.4, ge=20, le=45, allow_inf_nan=False)
    shivering_duration_minutes: int = Field(25, ge=0, le=1440)
    reported_symptoms: str = "Extreme peripheral shivering, blue-tinged lips, shortness of breath after 3-minute cold plunge"
    operator_name: str = "Nurse Concierge Station"


@router.post("/somatic-pulse/thermal-shock-escalation")
def triage_thermal_shock_escalation(
    payload: ThermalShockEscalationRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Altitude & Thermal Shock Clinical Escalation Engine:
    Detects acute hypothermia or hypoxia (SpO2 < 90%, core temp < 35.5C, prolonged shivering),
    places mandatory prohibition lockouts on cold plunge/thermal shock circuits,
    initiates active warming protocols, and auto-stages emergency nursing directives.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    clean_email = payload.client_email.strip().lower() if payload.client_email else "guest@kaisanctuary.com"
    guest_name = payload.client_name or "Honored Guest"

    is_critical_thermal_shock = (
        payload.spo2_percent < 90.0 or
        payload.core_temp_c < 35.5 or
        payload.shivering_duration_minutes >= 20
    )

    alert_level = "CRITICAL_THERMAL_SHOCK_HYPOTHERMIA" if is_critical_thermal_shock else "MILD_THERMAL_DISCOMFORT"
    protocol_lockout = "MANDATORY_COLD_PLUNGE_PROHIBITION" if is_critical_thermal_shock else "SUPERVISED_WARMING_ONLY"

    client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()
    if client and is_critical_thermal_shock:
        tags = list(client.tags or [])
        for t in ["THERMAL_SHOCK_HOLD", "COLD_PLUNGE_PROHIBITED"]:
            if t not in tags:
                tags.append(t)
        client.tags = tags

    pulse = GuestSomaticPulse(
        intake_id=payload.intake_id,
        guest_name=guest_name,
        sanctuary_slug=payload.sanctuary_slug,
        day_number=payload.day_number,
        phase="MIDDAY_THERMAL_CIRCUIT",
        restorative_sleep_score=3,
        nervous_system_ease=2,
        vagal_tone_descriptor="Acute Vasoconstriction & Shivering",
        private_reflection_notes=f"Vitals: SpO2 {payload.spo2_percent}%, HR {payload.resting_hr_bpm} bpm, Core {payload.core_temp_c}°C. Symptoms: {payload.reported_symptoms}",
        recorded_at=datetime.now(timezone.utc),
    )
    db.add(pulse)

    vitals = (
        f"Guest: {guest_name} ({clean_email}) | Sanctuary: {payload.sanctuary_slug.upper()}\n"
        f"Retreat Day: {payload.day_number} | Triage Officer: {payload.operator_name}\n\n"
        f"READINGS:\n"
        f" • Blood Oxygen (SpO2): {payload.spo2_percent}%{' (below 90%)' if payload.spo2_percent < 90.0 else ''}\n"
        f" • Resting Heart Rate: {payload.resting_hr_bpm} bpm\n"
        f" • Core Body Temp: {payload.core_temp_c}°C{' (below 35.5°C)' if payload.core_temp_c < 35.5 else ''}\n"
        f" • Shivering Duration: {payload.shivering_duration_minutes} minutes\n"
        f" • Symptoms: '{payload.reported_symptoms}'\n\n"
    )
    content = (
        f"CRITICAL CLINICAL ESCALATION: ACUTE THERMAL SHOCK & HYPOTHERMIA ALERT\n"
        f"{vitals}"
        f"MANDATORY CLINICAL ACTIONS (Kareena Islam, BSN, RN):\n"
        f"1. PROTOCOL LOCK: Immediately lock out guest from cold plunge, ice baths, and ocean swimming.\n"
        f"2. Wrap in warm infrared thermal blanket and administer heated magnesium foot immersion.\n"
        f"3. Administer 2L/min nasal cannula supplemental oxygen until SpO2 stabilizes >= 96%.\n"
        f"4. Provide warm cinnamon, ginger, and turmeric organic vasodilating infusion."
    ) if is_critical_thermal_shock else (
        f"NURSE REVIEW: MILD THERMAL DISCOMFORT\n"
        f"{vitals}"
        f"No reading is at a critical level. Warm the guest under supervision, keep them out of cold water, and repeat the "
        f"readings. Escalate if SpO2 falls below 90%, core temperature falls below 35.5°C, or shivering reaches 20 minutes."
    )

    draft = ActionDraft(
        type="thermal_shock_clinical_protocol",
        guest_name=guest_name,
        recipient_email="clinical-concierge@kaisanctuary.com",
        content=content,
        status="pending_review",
    )
    db.add(draft)
    db.flush()
    _audit(db, admin, "THERMAL_SHOCK_TRIAGE", "guest_somatic_pulses", pulse.id, {"guest_name": guest_name, "alert_level": alert_level})
    db.commit()
    db.refresh(draft)
    db.refresh(pulse)

    return {
        "success": True,
        "guest_name": guest_name,
        "alert_level": alert_level,
        "is_critical_thermal_shock": is_critical_thermal_shock,
        "protocol_lockout": protocol_lockout,
        "pulse_id": pulse.id,
        "draft_id": draft.id,
    }


# ──── Scenario 33: Multi-Guest Split Folio & Proportional Ledger ────

class CoOccupantPaymentSplit(BaseModel):
    guest_name: str
    guest_email: str
    percentage_share: float
    payment_method: str
    transaction_reference: str
    notes: Optional[str] = None
    # A split says who owes what. Set this only when the guest's whole share has actually arrived.
    payment_received: bool = False


class MultiGuestSplitFolioRequest(BaseModel):
    villa_tier: str = "Grand Oceanfront Presidential Villa"
    total_stay_investment: float = 24000.00
    split_records: List[CoOccupantPaymentSplit]
    operator_name: str = "Kareena Islam"


@router.post("/cohorts/{sanctuary_slug}/multi-guest-split-folio")
def settle_multi_guest_split_folio(
    sanctuary_slug: str,
    payload: MultiGuestSplitFolioRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Multi-Guest Split Folio & Proportional Villa Ledger Engine:
    Validates exact 100.0% co-occupant share math and sets what each guest owes. Payments already recorded stay
    as they are, and a share counts as paid only when `payment_received` is set. Stages one statement per guest.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    norm_slug = sanctuary_slug.strip().lower()

    if not payload.split_records:
        raise HTTPException(status_code=422, detail="At least one co-occupant split record is required.")
    if math.isnan(payload.total_stay_investment) or math.isinf(payload.total_stay_investment) or not 0.01 <= payload.total_stay_investment <= MAX_AMOUNT:
        raise HTTPException(status_code=422, detail="Total stay investment must be a positive finite amount up to $1,000,000.")
    for rec in payload.split_records:
        if math.isnan(rec.percentage_share) or math.isinf(rec.percentage_share) or rec.percentage_share <= 0:
            raise HTTPException(
                status_code=422,
                detail=f"Each co-occupant percentage share must be strictly positive (got {rec.percentage_share} for {rec.guest_name}).",
            )

    total_pct = sum(r.percentage_share for r in payload.split_records)
    if abs(total_pct - 100.0) > 0.01:
        raise HTTPException(status_code=400, detail=f"Split percentages must total exactly 100.0% (Current sum: {total_pct:.2f}%)")

    emails = [r.guest_email.strip().lower() for r in payload.split_records]
    if len(set(emails)) != len(emails):
        raise HTTPException(status_code=422, detail="Each co-occupant needs a different email address.")

    allocated_splits = []
    draft_ids = []
    total_cents = int(round(payload.total_stay_investment * 100))
    allocated_cents = 0

    with serialized(db, "crm-ledger"):
        for idx, split in enumerate(payload.split_records):
            clean_email = emails[idx]
            if idx == len(payload.split_records) - 1:
                share_cents = total_cents - allocated_cents
            else:
                share_cents = int(round(total_cents * (split.percentage_share / 100.0)))
            allocated_cents += share_cents
            if share_cents <= 0:
                raise HTTPException(status_code=422, detail=f"{split.guest_name}'s share comes to nothing. Check the percentages.")
            share_amount = round(share_cents / 100.0, 2)

            client = db.query(CRMClient).filter(CRMClient.email == clean_email).first()
            if not client:
                client = CRMClient(
                    crm_contact_id=f"kai_cnt_split_{secrets.token_hex(4)}",
                    full_name=split.guest_name,
                    email=clean_email,
                    tags=["CO_OCCUPANT_FOLIO", "VILLA_SHARE"],
                    total_lifetime_spend=0.0,
                    total_trips_count=0,
                )
                db.add(client)
                db.flush()

            guest_trips = db.query(CRMTrip).filter(
                CRMTrip.client_email == clean_email,
                slug_equals(CRMTrip.sanctuary_slug, norm_slug),
            ).populate_existing().with_for_update().all()
            closed = (*CANCELLED_STATUSES, "MEDICAL_FREEZE", "FORCE_MAJEURE_POSTPONED", "COMPLETED")
            trip = next((t for t in guest_trips if (t.status or "").upper() not in closed), None)
            if guest_trips and trip is None:
                raise HTTPException(
                    status_code=409,
                    detail=f"{split.guest_name}'s trip is {guest_trips[0].status.replace('_', ' ').lower()}. Reactivate it before splitting the suite.",
                )

            if trip is None:
                trip = CRMTrip(
                    crm_trip_id=f"kai_trp_split_{secrets.token_hex(4)}",
                    client_id=client.id,
                    client_name=split.guest_name,
                    client_email=clean_email,
                    sanctuary_slug=norm_slug,
                    title=f"KAI Sanctuary - {payload.villa_tier} (Share)",
                    dates="Upcoming Cohort 2027",
                    room_tier=payload.villa_tier,
                    status="PROPOSED_ITINERARY",
                    deposit_status="PENDING_CLIENT_AUTHORIZATION",
                    payment_history=[],
                    created_by=payload.operator_name,
                )
                db.add(trip)

            already_paid = compute_trip_paid(trip)
            if already_paid > share_amount + 0.005:
                raise HTTPException(
                    status_code=409,
                    detail=f"{split.guest_name} has already paid ${already_paid:,.2f}, more than a ${share_amount:,.2f} share. Refund the difference or change the split first.",
                )

            clean_ref = split.transaction_reference.strip()
            history = ledger_history(trip)
            trip.payment_history = history
            if split.payment_received:
                if not clean_ref:
                    raise HTTPException(status_code=422, detail=f"Add the payment reference for {split.guest_name}'s share.")
                if any(isinstance(p, dict) and p.get("transaction_reference") == clean_ref for p in history):
                    raise HTTPException(status_code=409, detail=f"Transaction reference '{clean_ref}' has already been recorded.")
                received = round(share_amount - already_paid, 2)
                if received > 0:
                    history.append({
                        "payment_id": str(uuid.uuid4()),
                        "amount": received,
                        "percentage_share": split.percentage_share,
                        "currency": "USD",
                        "payment_method": split.payment_method.upper(),
                        "transaction_reference": clean_ref,
                        "notes": split.notes or f"{split.percentage_share}% share of {payload.villa_tier}",
                        "processed_by": payload.operator_name,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
                    trip.payment_history = history

            trip.total_investment = share_amount
            trip.deposit_amount = round(share_amount * 0.3, 2)
            trip.room_tier = payload.villa_tier
            balance_due = refresh_trip_balance(trip)
            total_paid = compute_trip_paid(trip)
            _record_trip_timeline_event(
                trip,
                "FOLIO_SPLIT",
                f"Suite Folio Split: {split.percentage_share:g}% Share",
                f"Share of {payload.villa_tier}: ${share_amount:,.2f}. Paid to date: ${total_paid:,.2f}. Balance due: ${balance_due:,.2f}.",
                payload.operator_name,
            )
            refresh_client_totals(db, client)

            payment_line = (
                f"Payment Received: {split.payment_method.upper()} | Reference: {clean_ref}\n" if split.payment_received else ""
            )
            content = (
                f"KAI WELLNESS RETREATS - SHARED SUITE STATEMENT\n"
                f"Villa Accommodation: {payload.villa_tier} | Sanctuary: {norm_slug.upper()}\n"
                f"Co-Occupant: {split.guest_name} ({clean_email})\n"
                f"Allocated Share: {split.percentage_share:.1f}% (${share_amount:,.2f} USD of ${payload.total_stay_investment:,.2f} USD master villa stay)\n"
                f"{payment_line}"
                f"Paid to Date: ${total_paid:,.2f} USD\n"
                f"Balance Due: ${balance_due:,.2f} USD\n"
                f"Folio Status: {'SETTLED IN FULL' if balance_due == 0 else 'BALANCE DUE'}"
            )

            draft = ActionDraft(
                type="split_folio_co_occupant_receipt",
                guest_name=split.guest_name,
                recipient_email=clean_email,
                content=content,
                status="pending_review",
                target_entity_type="crm_trips",
                target_entity_id=trip.id,
            )
            db.add(draft)
            db.flush()
            draft_ids.append(draft.id)

            allocated_splits.append({
                "guest_name": split.guest_name,
                "email": clean_email,
                "percentage_share": split.percentage_share,
                "share_amount_usd": share_amount,
                "paid_usd": total_paid,
                "balance_due_usd": balance_due,
                "payment_method": split.payment_method,
                "reference": split.transaction_reference,
                "trip_id": trip.id,
            })

        _audit(db, admin, "SPLIT_SUITE_FOLIO", "sanctuary_cohorts", norm_slug, {"total": payload.total_stay_investment, "splits": [{k: x[k] for k in ("trip_id", "share_amount_usd", "paid_usd")} for x in allocated_splits]})
        db.commit()

    return {
        "success": True,
        "sanctuary_slug": norm_slug,
        "villa_tier": payload.villa_tier,
        "total_stay_investment": payload.total_stay_investment,
        "running_total_allocated": round(allocated_cents / 100.0, 2),
        "co_occupants_count": len(allocated_splits),
        "splits": allocated_splits,
        "draft_ids": draft_ids,
    }


# ──── Scenario 34: Passport Validity < 6 Months Immigration Warning Gate ────

class PassportValidityCheckRequest(BaseModel):
    passport_country: str = "United States"
    passport_number: str = "P78291044"
    passport_expiry_date: str = "2027-04-10"
    retreat_arrival_date: str = "2027-02-18"
    retreat_departure_date: str = "2027-02-25"
    operator_name: str = "Grand Travel Concierge Desk"


@router.post("/trips/{trip_id}/passport-validity-check")
def verify_passport_immigration_validity(
    trip_id: str,
    payload: PassportValidityCheckRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Passport Validity & International Border Control Verification Engine:
    Validates that a traveler's passport retains >= 180 days (6 months) validity beyond
    retreat arrival dates, flags critical deportation/boarding refusal hazards,
    and auto-stages expedited diplomatic passport renewal assistance drafts.
    """
    payload.operator_name = _operator(admin, payload.operator_name)
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)
    ).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Trip record not found in native CRM")

    client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).first()

    def _parse_border_date(raw_date: str, label: str):
        cleaned = (raw_date or "").strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail=f"{label} date is required (YYYY-MM-DD).")
        parsed = parse_date(cleaned)
        if parsed:
            return parsed
        raise HTTPException(
            status_code=422,
            detail=f"Invalid {label} date format '{cleaned}'. Expected YYYY-MM-DD (e.g. 2027-08-15).",
        )

    expiry_dt = _parse_border_date(payload.passport_expiry_date, "passport_expiry_date")
    arrival_dt = _parse_border_date(payload.retreat_arrival_date, "retreat_arrival_date")

    days_remaining = (expiry_dt - arrival_dt).days
    mandated_threshold_days = 180

    already_expired = expiry_dt < office_today()
    immigration_cleared = days_remaining >= mandated_threshold_days and not already_expired

    if not immigration_cleared:
        is_expired = days_remaining < 0 or already_expired
        alert_status = "PASSPORT_EXPIRED" if is_expired else "CRITICAL_IMMIGRATION_EXPIRATION_RISK"
        action_required = "EXPEDITED_PASSPORT_RENEWAL_MANDATED"

        if client:
            client.passport_valid_6mo = False
            client.passport_expiry = expiry_dt.isoformat()
            tags = list(client.tags or [])
            if "PASSPORT_EXPEDITED_RENEWAL_REQUIRED" not in tags:
                tags.append("PASSPORT_EXPEDITED_RENEWAL_REQUIRED")
            client.tags = tags

        validity_summary = (
            f"EXPIRED ({expiry_dt.isoformat()})"
            if is_expired
            else f"{days_remaining} Days — Minimum Required: 180 Days"
        )
        content = (
            f"URGENT IMMIGRATION ADVISORY: PASSPORT EXPIRATION WITHIN 6 MONTHS\n"
            f"Guest: {trip.client_name} ({trip.client_email}) | Trip: {trip.title}\n"
            f"Passport Country: {payload.passport_country} | Number ending: {(payload.passport_number or '')[-4:] or 'not on file'}\n"
            f"Passport Expiration: {expiry_dt.isoformat()}\n"
            f"Retreat Arrival: {arrival_dt.isoformat()} (Validity Remaining: {validity_summary})\n\n"
            f"IMMIGRATION HAZARD:\n"
            f"International border authorities and commercial airlines will deny boarding if passport "
            f"validity is under 6 months upon entry into Costa Rica / Mexico.\n\n"
            f"IMMEDIATE ACTION MANDATED:\n"
            f"1. Enroll in 24-48 hour expedited courier passport renewal (Travisa / It's Easy / RushMyPassport).\n"
            f"2. Dedicated concierge liaison assigned to monitor passport issuance and update airline PNR."
        )

        draft = ActionDraft(
            type="passport_expedited_renewal_liaison",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
    else:
        alert_status = "PASSPORT_VALIDITY_CLEARED"
        action_required = "ROUTINE_BORDER_ENTRY"

        if client:
            client.passport_valid_6mo = True
            client.passport_expiry = expiry_dt.isoformat()
            client.tags = [t for t in (client.tags or []) if t != "PASSPORT_EXPEDITED_RENEWAL_REQUIRED"]

        content = (
            f"KAI SANCTUARY - TRAVEL DOCUMENT CLEARANCE CONFIRMATION\n"
            f"Guest: {trip.client_name} | Document: {payload.passport_country} Passport\n"
            f"Passport validity verified: {days_remaining} days remaining beyond arrival date. "
            f"Complies with international 6-month validity standards."
        )

        draft = ActionDraft(
            type="passport_clearance_confirmation",
            guest_name=trip.client_name,
            recipient_email=trip.client_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )

    db.add(draft)
    _audit(db, admin, "CHECK_PASSPORT", "crm_trips", trip.id, {"alert_status": alert_status})
    db.commit()
    db.refresh(draft)

    return {
        "success": True,
        "trip_id": trip.id,
        "guest_name": trip.client_name,
        "passport_expiry": payload.passport_expiry_date,
        "retreat_arrival": payload.retreat_arrival_date,
        "days_validity_remaining": days_remaining,
        "mandated_threshold_days": mandated_threshold_days,
        "immigration_cleared": immigration_cleared,
        "alert_status": alert_status,
        "action_required": action_required,
        "draft_id": draft.id,
    }


# ──── Scenario 35: Healing Bodywork Master Practitioner Scheduling Lock ────

class BodyworkSessionBookingRequest(BaseModel):
    practitioner_name: str = "Kareena Islam, BSN, RN"
    practitioner_service: str = "1:1 Somatic Vagal Nerve Release & Myofascial Psoas Calibration"
    client_name: str
    client_email: str
    session_date: str = "Date to be confirmed"
    requested_time_slot: str = "14:00"
    duration_minutes: int = Field(75, ge=15, le=240)
    notes: Optional[str] = None


def _session_time(session_date: str, minutes: int) -> str:
    """How a letter names a session, such as "April 1, 2027 at 2:00 PM"."""
    try:
        day = date.fromisoformat(session_date)
        session_date = f"{day:%B} {day.day}, {day.year}"
    except ValueError:
        pass  # typed as words
    return f"{session_date} at {minutes // 60 % 12 or 12}:{minutes % 60:02d} {'AM' if minutes < 720 else 'PM'}"


@router.post("/cohorts/{sanctuary_slug}/schedule-bodywork-session")
def schedule_bodywork_session(
    sanctuary_slug: str,
    payload: BodyworkSessionBookingRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    On-Site Healing Bodywork Atomic Scheduling Lock Engine:
    Guarantees thread-safe master practitioner appointment allocation,
    prevents overlapping interval double-booking collisions, auto-offers the next genuinely free slot,
    and stages session preparation drafts.
    """
    norm_slug = sanctuary_slug.strip().lower()
    clean_email = payload.client_email.strip().lower()
    practitioner = re.sub(r"\s*\([^)]*\)$", "", payload.practitioner_name)

    def _parse_hhmm(slot_str: str) -> int:
        m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", slot_str or "")
        if not m:
            raise HTTPException(status_code=422, detail=f"Invalid time slot '{slot_str}'. Expected HH:MM (e.g. 14:00).")
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            raise HTTPException(status_code=422, detail=f"Time slot '{slot_str}' is out of range (00:00–23:59).")
        return hh * 60 + mm

    def _format_hhmm(total_mins: int) -> str:
        return f"{total_mins // 60:02d}:{total_mins % 60:02d}"

    req_start = _parse_hhmm(payload.requested_time_slot)
    req_end = req_start + payload.duration_minutes
    if req_end > 24 * 60:
        raise HTTPException(status_code=422, detail="That session would run past midnight. Choose an earlier time.")

    with serialized(db, f"bodywork:{payload.practitioner_name.strip().lower()}"):
        existing_trips = db.query(CRMTrip).filter(
            slug_equals(CRMTrip.sanctuary_slug, norm_slug),
            CRMTrip.status.notin_(INACTIVE_TRIP_STATUSES),
        ).order_by(CRMTrip.id).populate_existing().with_for_update().all()
        trip = next((t for t in existing_trips if (t.client_email or "").strip().lower() == clean_email), None)
        if not trip:
            # The session is kept on the guest's booking. Without one it would be confirmed and then forgotten.
            db.rollback()
            raise HTTPException(status_code=404, detail=f"{payload.client_name} has no active booking on this retreat, so the session was not booked.")

        occupied_intervals = []
        slot_occupied_by = None
        for t in existing_trips:
            plan = t.suggested_plan if isinstance(t.suggested_plan, dict) else {}
            sessions = plan.get("scheduled_bodywork") or []
            for s in sessions:
                if isinstance(s, dict) and (
                    (s.get("practitioner") or "").strip().lower() == payload.practitioner_name.strip().lower()
                    and s.get("date") == payload.session_date
                ):
                    try:
                        s_start = _parse_hhmm(str(s.get("time", "")))
                    except HTTPException:
                        continue
                    s_dur = int(s.get("duration_minutes") or 75)
                    s_end = s_start + s_dur
                    occupied_intervals.append((s_start, s_end, s.get("client_name", "Another Guest")))
                    # True time-interval overlap check: [req_start, req_end) overlaps [s_start, s_end)
                    if req_start < s_end and s_start < req_end and not slot_occupied_by:
                        slot_occupied_by = s.get("client_name", "Another Guest")

        if slot_occupied_by:
            # Find the next genuinely free slot (15-min practitioner turnaround buffer)
            occupied_intervals.sort(key=lambda iv: iv[0])
            candidate_start = req_start
            for _ in range(24):
                cand_end = candidate_start + payload.duration_minutes
                blocking = next(
                    (iv for iv in occupied_intervals if candidate_start < iv[1] and iv[0] < cand_end),
                    None,
                )
                if not blocking:
                    break
                candidate_start = blocking[1] + 15
            adjacent_slot = _format_hhmm(candidate_start) if candidate_start + payload.duration_minutes <= 24 * 60 else None
            offer = (
                f"The next free time is {_session_time(payload.session_date, candidate_start)}. Would that suit you?"
                if adjacent_slot else "There is no later time free that day. Would another day suit you?"
            )
            content = (
                f"Dear {payload.client_name},\n\n"
                f"The time we had in mind for your {payload.practitioner_service} with {practitioner}, "
                f"{_session_time(payload.session_date, req_start)}, is already taken.\n\n"
                f"{offer} Just reply to this message.\n\n{SIGN_OFF}"
            )

            draft = ActionDraft(
                type="bodywork_slot_collision_notice",
                guest_name=payload.client_name,
                recipient_email=clean_email,
                content=content,
                status="pending_review",
                target_entity_type="crm_trips",
                target_entity_id=trip.id,
            )
            db.add(draft)
            _audit(db, admin, "BODYWORK_SLOT_TAKEN", "sanctuary_cohorts", norm_slug, {"client_name": payload.client_name, "offered": adjacent_slot})
            db.commit()
            db.refresh(draft)

            return {
                "allocated": False,
                "status": "TIME_SLOT_COLLISION",
                "practitioner": payload.practitioner_name,
                "requested_time": payload.requested_time_slot,
                "offered_adjacent_slot": adjacent_slot,
                "slot_occupied_by": slot_occupied_by,
                "draft_id": draft.id,
            }

        session_record = {
            "session_id": str(uuid.uuid4()),
            "practitioner": payload.practitioner_name,
            "service": payload.practitioner_service,
            "client_name": payload.client_name,
            "client_email": clean_email,
            "date": payload.session_date,
            "time": payload.requested_time_slot,
            "duration_minutes": payload.duration_minutes,
            "notes": payload.notes,
            "status": "CONFIRMED",
            "booked_at": datetime.now(timezone.utc).isoformat(),
        }

        plan = dict(trip.suggested_plan) if isinstance(trip.suggested_plan, dict) else {}
        plan["scheduled_bodywork"] = [*(plan.get("scheduled_bodywork") or []), session_record]
        trip.suggested_plan = plan

        content = (
            f"Dear {payload.client_name},\n\n"
            f"Your {payload.practitioner_service} with {practitioner} is booked for "
            f"{_session_time(payload.session_date, req_start)} ({payload.duration_minutes} minutes).\n\n"
            "If the time does not suit you, or if there is anything your practitioner should know beforehand, "
            f"just reply to this message.\n\n{SIGN_OFF}"
        )

        draft = ActionDraft(
            type="bodywork_session_confirmation",
            guest_name=payload.client_name,
            recipient_email=clean_email,
            content=content,
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=trip.id,
        )
        db.add(draft)
        _audit(db, admin, "SCHEDULE_BODYWORK", "crm_trips", trip.id, {"client_name": payload.client_name, "date": payload.session_date, "time": payload.requested_time_slot})
        db.commit()
        db.refresh(draft)

        return {
            "allocated": True,
            "status": "CONFIRMED",
            "practitioner": payload.practitioner_name,
            "service": payload.practitioner_service,
            "date": payload.session_date,
            "time": payload.requested_time_slot,
            "duration_minutes": payload.duration_minutes,
            "draft_id": draft.id,
        }


