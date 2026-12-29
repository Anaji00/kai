"""
KAI Wellness Retreats - Enhanced Travel CRM API Router
Covers:
1. Dynamic Retreat Cohorts (DB-backed CRUD + supplier cutoffs + live rollups)
2. Pre-Departure Readiness Scoring & 1-Click Chaser Batches (T-60 / T-30 / T-14 / T-7)
3. Grand Travel & Cruise Commission & Supplier Cutoff Ledger
4. Waitlist Auto-Promotion & Solo Roommate Matching Engine
5. Advisor Follow-Up Tasks & Bulk Attendee Operations
6. Fuzzy Duplicate Guest Detection & 1-Click Atomic Merge
7. Staff Audit Trail & Timestamped FX Rates
"""

from datetime import datetime, timezone
from difflib import SequenceMatcher
from itertools import combinations
from typing import Any, Dict, List, Optional, Tuple
import json
import logging
import re
import urllib.request
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_
from sqlalchemy.orm import Session
import hmac

from backend.config import settings
from backend.database import get_db
from backend.dependencies.auth import get_current_admin, get_optional_admin
from backend.models import ActionDraft, AuditEvent, Booking, FlightConciergeRequest, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal, record_audit, record_clinical_access
from backend.sidecar.services.cohort_capacity import (
    WAITLIST_STATUSES,
    close_waitlist_entry,
    find_cohort,
    holds_place,
    listed_cohorts,
    lock_cohort,
    occupied_places,
    refresh_spots,
    require_place,
)
from backend.sidecar.services.clinical_governance_engine import HITLDraftConcurrencyGuard
from backend.sidecar.services.companions import unlink_companion
from backend.sidecar.services.crm_ledger import (
    ADVISOR_SPLIT_PCT,
    CANCELLED_STATUSES,
    MAX_AMOUNT,
    EXPECTED_COMMISSION_PCT,
    compute_trip_net_paid,
    compute_trip_paid,
    load_trip_for_update,
    refresh_client_totals,
    serialized,
    set_trip_total,
    slug_equals,
)
from backend.sidecar.services.guest_links import guest_portal_link, is_placeholder_email
from backend.sidecar.services.guest_safety import CLINICAL_HOLD_STATUSES, allergy_level, discloses_nothing
from backend.sidecar.services.guest_profile import (
    PASSPORT_OK_STATUSES,
    days_until,
    office_today,
    passport_status,
    refresh_passport_validity,
    trim_activity_log,
)
from backend.sidecar.services.milestone_scheduler import (
    INACTIVE_TRIP_STATUSES,
    REMINDER_LOCK,
    existing_reminder,
    letter_dates,
    takes_reminders,
)
from backend.sidecar.services.missing_items import missing_items, missing_items_letter, trip_window
from backend.sidecar.services.trip_messages import SIGN_OFF
from backend.sidecar.services import automations, guest_email, task_templates
from backend.sidecar.models import (
    CRMAdvisorTask,
    CRMClient,
    CRMCommissionEntry,
    CRMTrip,
    GuestPortalSession,
    StagingIntake,
)

logger = logging.getLogger("kai_crm_enhancements")

router = APIRouter(prefix="/crm", tags=["KAI Sanctuary Travel CRM Enhancements"])
cron_router = APIRouter(prefix="/crm", tags=["KAI Sanctuary Travel CRM Automation"])


# ──── Shared Helpers ────

_compute_trip_paid = compute_trip_paid  # name used by the copilot modules


def _cohort_trips(db: Session, slug: str) -> List[CRMTrip]:
    """Trips in one cohort, oldest first."""
    return db.query(CRMTrip).filter(slug_equals(CRMTrip.sanctuary_slug, slug)).order_by(CRMTrip.created_at.asc()).all()


def _clients_by_id(db: Session, trips: List[CRMTrip]) -> Dict[str, CRMClient]:
    ids = {t.client_id for t in trips if t.client_id}
    return {c.id: c for c in db.query(CRMClient).filter(CRMClient.id.in_(ids))} if ids else {}


def compute_trip_readiness(trip: CRMTrip, client: Optional[CRMClient]) -> Dict[str, Any]:
    """
    Deterministic 0-100% pre-departure readiness score across 6 operational gates:
    1. Deposit paid (17)
    2. Final balance paid (17)
    3. Flight itinerary on file (17)
    4. Liability waiver signed (17)
    5. Medical / wellness clearance (16)
    6. Dietary profile and a passport valid six months past arrival (16)
    """
    paid = _compute_trip_paid(trip)
    total = float(trip.total_investment or 0.0)
    balance = round(max(0.0, total - paid), 2)
    dep_ok = (
        (trip.deposit_status or "").upper() in ("PAID", "DEPOSIT_PAID", "SETTLED")
        or paid >= max(1.0, float(trip.deposit_amount or 0.0) * 0.95)
    )
    bal_ok = balance <= 0.01 or (trip.final_balance_status or "").upper() in ("PAID", "PAID_IN_FULL", "SETTLED_IN_FULL")

    sf = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
    flight_ok = bool(
        sf.get("flight_number")
        or sf.get("airline")
        or sf.get("confirmation")
        or sf.get("pnr")
        or sf.get("self_arranged")
    )

    waiver_st = (getattr(client, "waiver_status", None) or "PENDING").upper() if client else "PENDING"
    waiver_ok = waiver_st in ("SIGNED", "EXEMPT")

    med_st = (getattr(client, "medical_clearance_status", None) or "PENDING_REVIEW").upper() if client else "PENDING_REVIEW"
    med_ok = med_st == "CLEARED"

    passport = passport_status(client, [trip])
    passport_ok = passport in PASSPORT_OK_STATUSES
    dietary_ok = bool((getattr(client, "dietary_requirements", None) or "").strip()) if client else False
    docs_ok = passport_ok and dietary_ok

    score = (
        (17 if dep_ok else 0)
        + (17 if bal_ok else 0)
        + (17 if flight_ok else 0)
        + (17 if waiver_ok else 0)
        + (16 if med_ok else 0)
        + (16 if docs_ok else 0)
    )

    missing: List[str] = []
    if not dep_ok:
        missing.append("Deposit Payment")
    if not bal_ok:
        missing.append(f"Final Balance (${balance:,.0f})")
    if not flight_ok:
        missing.append("Flight Itinerary")
    if not waiver_ok:
        missing.append("Liability Waiver")
    if not med_ok:
        missing.append("Medical Clearance")
    if not passport_ok:
        missing.append("Passport Expiry Date" if passport == "MISSING" else "Passport 6-Mo Validity")
    if not dietary_ok:
        missing.append("Dietary Profile")

    return {
        "readiness_score": score,
        "missing_items": missing,
        "passport_status": passport,
        "gates": {
            "deposit_paid": dep_ok,
            "balance_paid": bal_ok,
            "flight_confirmed": flight_ok,
            "waiver_signed": waiver_ok,
            "medical_cleared": med_ok,
            "dietary_and_passport": docs_ok,
        },
    }


def _safe_first_name(name: Optional[str]) -> str:
    parts = (name or "").strip().split()
    return parts[0] if parts else "Valued Guest"


def _slug_matches(a: Optional[str], b: Optional[str]) -> bool:
    na = (a or "").strip().lower()
    nb = (b or "").strip().lower()
    if not na or not nb:
        return False
    return na == nb


def _safe_audit(
    db: Session,
    admin: Optional[AdminPrincipal],
    action: str,
    entity_type: str,
    entity_id: Any,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    if admin is None:
        return
    try:
        record_audit(
            db,
            admin,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            details=details or {},
            commit=False,
        )
    except Exception as exc:
        logger.warning(f"Audit log skipped for {action}: {exc}")


# ──── 1. Dynamic Retreat Cohorts ────

class CohortCreateRequest(BaseModel):
    slug: str = Field(..., min_length=2, max_length=64)
    title: str = Field(..., min_length=2, max_length=255)
    destination: str = Field(..., min_length=2, max_length=128)
    country: str = Field("Mexico", max_length=64)
    resort_name: Optional[str] = Field(None, max_length=160)
    gateway_airport: Optional[str] = Field("PVR", max_length=16)
    dates: str = Field(..., min_length=2, max_length=128)
    year: int = Field(2027, ge=2024, le=2035)
    season: str = Field("Winter", max_length=32)
    duration: str = Field("4 Days / 3 Nights", max_length=64)
    capacity_limit: int = Field(14, ge=1, le=200)
    investment_starting: str = Field("$2,450", max_length=32)
    room_tiers: List[Dict[str, Any]] = Field(default_factory=list)
    deposit_due_date: Optional[str] = None
    final_payment_due_date: Optional[str] = None
    supplier_deposit_cutoff: Optional[str] = None
    rooming_list_cutoff: Optional[str] = None
    attrition_cutoff: Optional[str] = None
    tagline: Optional[str] = None
    status: str = Field("OPEN", max_length=32)


class CohortUpdateRequest(BaseModel):
    title: Optional[str] = None
    destination: Optional[str] = None
    country: Optional[str] = None
    resort_name: Optional[str] = None
    gateway_airport: Optional[str] = None
    dates: Optional[str] = None
    year: Optional[int] = None
    season: Optional[str] = None
    duration: Optional[str] = None
    capacity_limit: Optional[int] = Field(None, ge=1, le=200)
    investment_starting: Optional[str] = None
    room_tiers: Optional[List[Dict[str, Any]]] = None
    deposit_due_date: Optional[str] = None
    final_payment_due_date: Optional[str] = None
    supplier_deposit_cutoff: Optional[str] = None
    rooming_list_cutoff: Optional[str] = None
    attrition_cutoff: Optional[str] = None
    status: Optional[str] = None


def _serialize_cohort(db: Session, cohort: SanctuaryCohort, matching: List[CRMTrip], clients_by_id: Dict[str, CRMClient]) -> Dict[str, Any]:
    """`matching` holds this cohort's trips only."""
    active = [t for t in matching if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES]
    waitlisted = [t for t in matching if (t.status or "").upper() in ("WAITLIST", "WAITLIST_PRIORITY")]

    total_rev = round(sum(float(t.total_investment or 0.0) for t in active), 2)
    total_paid = round(sum(_compute_trip_paid(t) for t in active), 2)
    total_balance = round(max(0.0, total_rev - total_paid), 2)

    readiness_scores = [compute_trip_readiness(t, clients_by_id.get(t.client_id))["readiness_score"] for t in active]
    avg_readiness = round(sum(readiness_scores) / len(readiness_scores)) if readiness_scores else 0

    cap = int(cohort.capacity_limit or 14)
    taken = occupied_places(db, cohort.slug)

    default_tiers = cohort.room_tiers or [
        {"name": "Oceanfront King Suite", "price": 2450, "occupancy": "Double"},
        {"name": "Private Oceanfront Suite (Single)", "price": 3250, "occupancy": "Single"},
        {"name": "Garden Botanical Suite", "price": 2250, "occupancy": "Double"},
    ]

    return {
        "id": cohort.id,
        "slug": cohort.slug,
        "title": cohort.title,
        "destination": cohort.destination,
        "country": cohort.country,
        "resort_name": getattr(cohort, "resort_name", None) or cohort.destination,
        "gateway_airport": getattr(cohort, "gateway_airport", None) or "",
        "dates": cohort.dates,
        "year": cohort.year,
        "season": cohort.season,
        "duration": cohort.duration,
        "capacity_limit": cap,
        "confirmed_count": len(active),
        "waitlist_count": len(waitlisted),
        "places_taken": taken,
        "spots_remaining": max(0, cap - taken),
        "investment_starting": cohort.investment_starting,
        "room_tiers": default_tiers,
        "deposit_due_date": getattr(cohort, "deposit_due_date", None),
        "final_payment_due_date": getattr(cohort, "final_payment_due_date", None),
        "supplier_deposit_cutoff": getattr(cohort, "supplier_deposit_cutoff", None),
        "rooming_list_cutoff": getattr(cohort, "rooming_list_cutoff", None),
        "attrition_cutoff": getattr(cohort, "attrition_cutoff", None),
        "status": cohort.status,
        "avg_readiness_pct": avg_readiness,
        "total_revenue": total_rev,
        "total_collected": total_paid,
        "balance_due": total_balance,
    }


@router.get("/cohorts")
def list_crm_cohorts(db: Session = Depends(get_db)):
    """Returns all database-backed sanctuary cohorts enriched with live occupancy, revenue, and readiness."""
    cohorts = sorted(listed_cohorts(db), key=lambda c: (-(c.year or 0), c.id))
    slugs = {(c.slug or "").strip().lower() for c in cohorts}
    trips_by_slug: Dict[str, List[CRMTrip]] = {}
    for t in db.query(CRMTrip).filter(func.lower(func.trim(CRMTrip.sanctuary_slug)).in_(slugs)):
        trips_by_slug.setdefault((t.sanctuary_slug or "").strip().lower(), []).append(t)
    clients_by_id = _clients_by_id(db, [t for group in trips_by_slug.values() for t in group])
    return [_serialize_cohort(db, c, trips_by_slug.get((c.slug or "").strip().lower(), []), clients_by_id) for c in cohorts]


@router.post("/cohorts")
def create_crm_cohort(
    payload: CohortCreateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Creates a new retreat cohort dynamically from the CRM without code edits."""
    clean_slug = re.sub(r"[^a-z0-9-]+", "-", payload.slug.strip().lower()).strip("-")
    if not clean_slug:
        raise HTTPException(status_code=422, detail="The retreat needs a name with letters or numbers.")
    existing = db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == clean_slug).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"A retreat called '{clean_slug}' already exists.")

    cohort = SanctuaryCohort(
        slug=clean_slug,
        title=payload.title.strip(),
        destination=payload.destination.strip(),
        country=payload.country.strip(),
        resort_name=(payload.resort_name or payload.destination).strip(),
        gateway_airport=(payload.gateway_airport or "PVR").strip().upper(),
        dates=payload.dates.strip(),
        year=payload.year,
        season=payload.season.strip(),
        duration=payload.duration.strip(),
        capacity_limit=payload.capacity_limit,
        spots_remaining=payload.capacity_limit,
        investment_starting=payload.investment_starting.strip(),
        room_tiers=payload.room_tiers,
        deposit_due_date=payload.deposit_due_date,
        final_payment_due_date=payload.final_payment_due_date,
        supplier_deposit_cutoff=payload.supplier_deposit_cutoff,
        rooming_list_cutoff=payload.rooming_list_cutoff,
        attrition_cutoff=payload.attrition_cutoff,
        tagline=payload.tagline,
        status=payload.status.strip().upper(),
    )
    db.add(cohort)
    db.flush()
    _safe_audit(
        db, admin, "CREATE_COHORT", "sanctuary_cohorts", cohort.slug,
        {"title": cohort.title, "capacity_limit": cohort.capacity_limit, "dates": cohort.dates},
    )
    db.commit()
    db.refresh(cohort)
    return {"success": True, "cohort": _serialize_cohort(db, cohort, [], {})}


@router.patch("/cohorts/{slug}")
def update_crm_cohort(
    slug: str,
    payload: CohortUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Updates an existing retreat cohort's dates, room tiers, capacity, or supplier cutoffs."""
    with serialized(db, f"cohort:{slug.strip().lower()}"):
        cohort = find_cohort(db, slug)
        if not cohort:
            raise HTTPException(status_code=404, detail=f"Retreat '{slug}' not found.")

        old_capacity = cohort.capacity_limit
        trips = _cohort_trips(db, cohort.slug)
        old_anchors = {t.id: task_templates.anchors(t.dates, cohort) for t in trips}
        changes: Dict[str, Any] = {}
        for field, value in payload.model_dump(exclude_unset=True).items():
            if value is not None:
                setattr(cohort, field, value)
                changes[field] = value

        if "final_payment_due_date" in changes:
            for t in trips:
                task_templates.move_open_tasks(db, t, old_anchors[t.id], task_templates.anchors(t.dates, cohort))

        left = refresh_spots(db, cohort.slug)
        # Filling the last place marks a retreat WAITLIST; more room opens it again.
        if "capacity_limit" in changes:
            if left and "status" not in changes and (cohort.status or "").strip().upper() == "WAITLIST":
                cohort.status = changes["status"] = "OPEN"
            changes["previous_capacity_limit"] = old_capacity

        _safe_audit(db, admin, "UPDATE_COHORT", "sanctuary_cohorts", cohort.slug, changes)
        db.commit()
    db.refresh(cohort)

    trips = _cohort_trips(db, cohort.slug)
    clients_by_id = _clients_by_id(db, trips)
    return {"success": True, "cohort": _serialize_cohort(db, cohort, trips, clients_by_id)}


# ──── 2. Pre-Departure Readiness & 1-Click Chaser Batches ────

class ChaserBatchRequest(BaseModel):
    milestone: str = Field("T-30", description="T-60, T-30, T-14, T-7, or CUSTOM")
    filter_missing: Optional[List[str]] = Field(
        default=None,
        description="Optional filter keywords like 'Flight', 'Waiver', 'Balance', 'Medical', 'Dietary'",
    )
    trip_ids: Optional[List[str]] = None
    custom_note: Optional[str] = None


@router.get("/cohorts/{sanctuary_slug}/readiness")
def get_cohort_readiness(sanctuary_slug: str, db: Session = Depends(get_db)):
    """Returns per-guest and cohort-wide pre-departure readiness metrics."""
    trips = [
        t for t in _cohort_trips(db, sanctuary_slug)
        if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES
    ]
    clients_by_id = _clients_by_id(db, trips)
    rows = []
    for t in trips:
        c = clients_by_id.get(t.client_id)
        r = compute_trip_readiness(t, c)
        rows.append({
            "trip_id": t.id,
            "client_id": t.client_id,
            "client_name": t.client_name,
            "client_email": t.client_email,
            "status": t.status,
            **r,
        })
    avg_score = round(sum(x["readiness_score"] for x in rows) / len(rows)) if rows else 0
    incomplete_count = sum(1 for x in rows if x["readiness_score"] < 100)
    return {
        "sanctuary_slug": sanctuary_slug,
        "guest_count": len(rows),
        "avg_readiness_pct": avg_score,
        "incomplete_count": incomplete_count,
        "guests": rows,
    }


@router.post("/cohorts/{sanctuary_slug}/chaser-batch")
def stage_cohort_chaser_batch(
    sanctuary_slug: str,
    payload: ChaserBatchRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Stages individualized pre-departure reminder ActionDrafts ONLY for guests who have missing items.
    Strictly routes through ActionDraft human review queue (zero autonomous sends).
    """
    with serialized(db, REMINDER_LOCK):
        milestone = payload.milestone.strip().upper()
        target_trips = [t for t in _cohort_trips(db, sanctuary_slug) if takes_reminders(t)]
        if payload.trip_ids:
            wanted = set(payload.trip_ids)
            target_trips = [t for t in target_trips if t.id in wanted or t.crm_trip_id in wanted]

        # Neither a second click nor the daily sweep may add another copy of a reminder that is waiting or was sent.
        cohort = find_cohort(db, sanctuary_slug)
        earlier = db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser").all()

        clients_by_id = _clients_by_id(db, target_trips)
        filter_kws = [k.strip().lower() for k in (payload.filter_missing or []) if k.strip()]

        staged_drafts: List[Dict[str, Any]] = []
        skipped_ready: List[str] = []
        skipped_pending: List[str] = []

        for trip in target_trips:
            client = clients_by_id.get(trip.client_id)
            readiness = compute_trip_readiness(trip, client)
            items = [item for item in missing_items(trip, client, cohort, office_today()) if item.guest]
            if filter_kws:
                items = [i for i in items if any(kw in f"{i.key} {i.staff} {i.guest}".lower() for kw in filter_kws)]
            # What only staff can settle, such as medical clearance, is no reason to write to the guest.
            if not items:
                skipped_ready.append(trip.client_name)
                continue
            if existing_reminder(earlier, trip, milestone, cohort.dates if cohort else None):
                skipped_pending.append(trip.client_name)
                continue

            letter = missing_items_letter(trip, items, days_until(trip_window(trip, cohort)[0], office_today()))
            body = letter.body
            if payload.custom_note and payload.custom_note.strip():
                body = body.replace(f"\n\n{SIGN_OFF}", f"\n\n{payload.custom_note.strip()}\n\n{SIGN_OFF}")
            content = f"Subject: {letter.subject}\n\n{body}"

            draft = ActionDraft(
                type="pre_departure_chaser",
                staged_patch_json=letter_dates(trip.dates, "booking", milestone),
                guest_name=trip.client_name,
                recipient_email=trip.client_email,
                recipient_phone=client.phone if client else None,
                content=content,
                status="pending_review",
                target_entity_type="crm_trips",
                target_entity_id=trip.id,
            )
            db.add(draft)
            db.flush()
            staged_drafts.append({
                "draft_id": draft.id,
                "trip_id": trip.id,
                "guest_name": trip.client_name,
                "readiness_score": readiness["readiness_score"],
                "missing_items": [item.guest for item in items],
            })

        _safe_audit(
            db, admin, "STAGE_CHASER_BATCH", "sanctuary_cohorts", sanctuary_slug,
            {"milestone": payload.milestone, "staged_count": len(staged_drafts), "skipped_ready": len(skipped_ready)},
        )
        db.commit()

    return {
        "success": True,
        "sanctuary_slug": sanctuary_slug,
        "milestone": payload.milestone,
        "staged_count": len(staged_drafts),
        "skipped_ready_count": len(skipped_ready),
        "skipped_pending_count": len(skipped_pending),
        "drafts": staged_drafts,
    }


# ──── 3. Commission & Supplier Cutoff Ledger ────

class CommissionCreateRequest(BaseModel):
    trip_id: Optional[str] = None
    sanctuary_slug: str = "puerto-vallarta-2027"
    client_name: str = Field(..., min_length=1, max_length=128)
    vax_reservation_number: Optional[str] = None
    supplier_name: str = "ALGV / VAX VacationAccess"
    gross_booking_amount: float = Field(..., ge=0.0, le=MAX_AMOUNT)
    commission_rate_pct: float = Field(EXPECTED_COMMISSION_PCT, ge=0.0, le=50.0)
    expected_commission: Optional[float] = Field(None, ge=0.0, le=MAX_AMOUNT)
    received_commission: float = Field(0.0, ge=0.0, le=MAX_AMOUNT)
    status: str = Field("EXPECTED", description="EXPECTED, INVOICED, PAID")
    host_advisor: str = "Kareena Islam"
    advisor_split_pct: float = Field(ADVISOR_SPLIT_PCT, ge=0.0, le=100.0)
    supplier_deposit_due: Optional[str] = None
    rooming_list_due: Optional[str] = None
    final_supplier_payment_due: Optional[str] = None
    notes: Optional[str] = None


class CommissionUpdateRequest(BaseModel):
    status: Optional[str] = None
    received_commission: Optional[float] = Field(None, ge=0.0, le=MAX_AMOUNT)
    commission_rate_pct: Optional[float] = Field(None, ge=0.0, le=50.0)
    gross_booking_amount: Optional[float] = Field(None, ge=0.0, le=MAX_AMOUNT)
    expected_commission: Optional[float] = Field(None, ge=0.0, le=1_000_000.0)
    vax_reservation_number: Optional[str] = None
    host_advisor: Optional[str] = None
    advisor_split_pct: Optional[float] = Field(None, ge=0.0, le=100.0)
    supplier_deposit_due: Optional[str] = None
    rooming_list_due: Optional[str] = None
    final_supplier_payment_due: Optional[str] = None
    notes: Optional[str] = None


def _serialize_commission(e: CRMCommissionEntry) -> Dict[str, Any]:
    advisor_share = round(float(e.expected_commission or 0.0) * (float(ADVISOR_SPLIT_PCT if e.advisor_split_pct is None else e.advisor_split_pct) / 100.0), 2)
    agency_share = round(max(0.0, float(e.expected_commission or 0.0) - advisor_share), 2)
    return {
        "id": e.id,
        "trip_id": e.trip_id,
        "sanctuary_slug": e.sanctuary_slug,
        "client_name": e.client_name,
        "vax_reservation_number": e.vax_reservation_number,
        "supplier_name": e.supplier_name,
        "gross_booking_amount": e.gross_booking_amount,
        "commission_rate_pct": e.commission_rate_pct,
        "expected_commission": e.expected_commission,
        "received_commission": e.received_commission,
        "advisor_share": advisor_share,
        "agency_share": agency_share,
        "status": e.status,
        "host_advisor": e.host_advisor,
        "advisor_split_pct": e.advisor_split_pct,
        "supplier_deposit_due": e.supplier_deposit_due,
        "rooming_list_due": e.rooming_list_due,
        "final_supplier_payment_due": e.final_supplier_payment_due,
        "notes": e.notes,
        "paid_at": e.paid_at.isoformat() if e.paid_at else None,
        "created_at": e.created_at.isoformat() if e.created_at else None,
    }


@router.get("/commissions")
def list_crm_commissions(
    sanctuary_slug: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Lists Grand Travel & Cruise commission entries and totals."""
    query = db.query(CRMCommissionEntry)
    if sanctuary_slug:
        query = query.filter(slug_equals(CRMCommissionEntry.sanctuary_slug, sanctuary_slug))
    if status:
        query = query.filter(CRMCommissionEntry.status == status.upper())
    entries = query.order_by(CRMCommissionEntry.created_at.desc()).all()

    total_expected = round(sum(float(e.expected_commission or 0.0) for e in entries), 2)
    total_invoiced = round(sum(float(e.expected_commission or 0.0) for e in entries if (e.status or "").upper() == "INVOICED"), 2)
    total_received = round(sum(float(e.received_commission or 0.0) for e in entries), 2)

    return {
        "entries": [_serialize_commission(e) for e in entries],
        "summary": {
            "count": len(entries),
            "total_expected": total_expected,
            "total_invoiced": total_invoiced,
            "total_received": total_received,
            "outstanding_commission": round(max(0.0, total_expected - total_received), 2),
        },
    }


@router.post("/commissions")
def create_crm_commission(
    payload: CommissionCreateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    expected = (
        round(payload.expected_commission, 2)
        if payload.expected_commission is not None
        else round(payload.gross_booking_amount * (payload.commission_rate_pct / 100.0), 2)
    )
    status_norm = payload.status.strip().upper()
    if status_norm not in ("EXPECTED", "INVOICED", "PAID"):
        raise HTTPException(status_code=422, detail="status must be EXPECTED, INVOICED, or PAID")

    received = payload.received_commission
    if status_norm == "PAID" and received <= 0:
        received = expected

    entry = CRMCommissionEntry(
        id=str(uuid.uuid4()),
        trip_id=payload.trip_id,
        sanctuary_slug=payload.sanctuary_slug,
        client_name=payload.client_name.strip(),
        vax_reservation_number=(payload.vax_reservation_number or "").strip() or None,
        supplier_name=payload.supplier_name.strip(),
        gross_booking_amount=round(payload.gross_booking_amount, 2),
        commission_rate_pct=round(payload.commission_rate_pct, 2),
        expected_commission=expected,
        received_commission=round(received, 2),
        status=status_norm,
        host_advisor=payload.host_advisor.strip(),
        advisor_split_pct=round(payload.advisor_split_pct, 2),
        supplier_deposit_due=payload.supplier_deposit_due,
        rooming_list_due=payload.rooming_list_due,
        final_supplier_payment_due=payload.final_supplier_payment_due,
        notes=payload.notes,
        paid_at=datetime.now(timezone.utc) if status_norm == "PAID" else None,
    )
    db.add(entry)
    _safe_audit(
        db, admin, "CREATE_COMMISSION", "crm_commission_entries", entry.id,
        {"client_name": entry.client_name, "vax": entry.vax_reservation_number, "expected": expected},
    )
    db.commit()
    db.refresh(entry)
    return {"success": True, "entry": _serialize_commission(entry)}


@router.patch("/commissions/{entry_id}")
def update_crm_commission(
    entry_id: str,
    payload: CommissionUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    entry = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.id == entry_id).first()
    if not entry:
        raise HTTPException(status_code=404, detail="Commission ledger entry not found.")

    changes = payload.model_dump(exclude_unset=True)
    if changes.get("expected_commission") is not None:
        entry.expected_commission = round(changes["expected_commission"], 2)
    for field in ("gross_booking_amount", "commission_rate_pct"):
        if changes.get(field) is not None:
            setattr(entry, field, changes[field])
    if changes.get("expected_commission") is None and ("gross_booking_amount" in changes or "commission_rate_pct" in changes):
        entry.expected_commission = round(
            float(entry.gross_booking_amount or 0.0) * (float(entry.commission_rate_pct or 0.0) / 100.0), 2
        )
    # After the expected amount, because marking an entry paid copies it.
    if "status" in changes and changes["status"]:
        st = str(changes["status"]).strip().upper()
        if st not in ("EXPECTED", "INVOICED", "PAID"):
            raise HTTPException(status_code=422, detail="status must be EXPECTED, INVOICED, or PAID")
        entry.status = st
        if st == "PAID":
            if "received_commission" not in changes and (entry.received_commission or 0) <= 0:
                entry.received_commission = entry.expected_commission
            entry.paid_at = datetime.now(timezone.utc)
        else:
            entry.paid_at = None
            if "received_commission" not in changes:
                entry.received_commission = 0.0

    for field in (
        "received_commission",
        "vax_reservation_number", "host_advisor", "advisor_split_pct",
        "supplier_deposit_due", "rooming_list_due", "final_supplier_payment_due", "notes",
    ):
        if field in changes and changes[field] is not None:
            setattr(entry, field, changes[field])

    _safe_audit(db, admin, "UPDATE_COMMISSION", "crm_commission_entries", entry.id, changes)
    db.commit()
    db.refresh(entry)
    return {"success": True, "entry": _serialize_commission(entry)}


# ──── 4. Waitlist Auto-Promotion & Solo Roommate Matcher ────

class WaitlistPromoteRequest(BaseModel):
    trip_id: Optional[str] = None
    hold_hours: int = Field(48, ge=12, le=168)


class PairRoommatesRequest(BaseModel):
    primary_trip_id: str
    secondary_trip_id: str
    shared_room_tier: Optional[str] = None
    split_folio_evenly: bool = False


@router.post("/cohorts/{sanctuary_slug}/promote-waitlist")
def promote_waitlist_guest(
    sanctuary_slug: str,
    payload: WaitlistPromoteRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Promotes a waitlisted guest when a spot opens in the cohort (12-14 guest cap),
    recalculates spots remaining, and stages a 48-hour hold invitation draft.
    """
    with serialized(db, f"cohort:{sanctuary_slug.strip().lower()}"):
        cohort = find_cohort(db, sanctuary_slug)
        all_trips = _cohort_trips(db, sanctuary_slug)
        cap = int(cohort.capacity_limit) if cohort else 14
        taken = occupied_places(db, sanctuary_slug)
        if taken >= cap:
            raise HTTPException(
                status_code=409,
                detail=f"This retreat is full ({taken}/{cap}). Free a place first.",
            )
        require_place(db, sanctuary_slug)  # also refuses a closed or postponed retreat

        waitlist_trips = [t for t in all_trips if (t.status or "").upper() in WAITLIST_STATUSES]
        if payload.trip_id:
            target = next((t for t in waitlist_trips if t.id == payload.trip_id or t.crm_trip_id == payload.trip_id), None)
        else:
            target = waitlist_trips[0] if waitlist_trips else None

        if not target:
            raise HTTPException(status_code=404, detail="Nobody is on the waitlist for this retreat.")

        now_iso = datetime.now(timezone.utc).isoformat()
        target.status = "PROPOSED_ITINERARY"
        timeline = list(target.activity_timeline) if isinstance(target.activity_timeline, list) else []
        timeline.append({
            "event": "WAITLIST_PROMOTED",
            "title": f"Promoted from Waitlist ({payload.hold_hours}h Priority Hold)",
            "timestamp": now_iso,
            "operator": admin.full_name,
            "notes": f"Moved from the waitlist ({taken + 1}/{cap}). An offer held for {payload.hold_hours} hours is waiting under To approve.",
        })
        target.activity_timeline = timeline

        close_waitlist_entry(db, target)
        spots_left = refresh_spots(db, sanctuary_slug)

        portal_link = guest_portal_link(target)
        draft = ActionDraft(
            type="waitlist_promotion_invite",
            guest_name=target.client_name,
            recipient_email=target.client_email,
            content=(
                f"[PRIORITY WAITLIST SPOT OPENED — {payload.hold_hours}-HOUR HOLD]\n"
                f"Hi {_safe_first_name(target.client_name)},\n\n"
                f"Wonderful news — a spot just opened for {target.title} ({target.dates})!\n"
                f"We are holding your {target.room_tier} suite exclusively for the next {payload.hold_hours} hours.\n\n"
                f"Confirm your reservation & deposit here: {portal_link}\n\n"
                f"Warmly,\nKareena & Armaan Islam • KAI Wellness Retreats"
            ),
            status="pending_review",
            target_entity_type="crm_trips",
            target_entity_id=target.id,
        )
        db.add(draft)
        db.flush()

        _safe_audit(
            db, admin, "PROMOTE_WAITLIST", "crm_trips", target.id,
            {"sanctuary_slug": sanctuary_slug, "guest_name": target.client_name, "hold_hours": payload.hold_hours},
        )
        db.commit()
        db.refresh(target)

        return {
            "success": True,
            "trip_id": target.id,
            "guest_name": target.client_name,
            "new_status": target.status,
            "spots_remaining": spots_left,
            "draft_id": draft.id,
        }


@router.get("/cohorts/{sanctuary_slug}/roommate-matches")
def get_cohort_roommate_matches(sanctuary_slug: str, db: Session = Depends(get_db)):
    """Lists unpaired solo guests in a cohort, prioritizing those who flagged seeking_roommate."""
    booked = [t for t in _cohort_trips(db, sanctuary_slug) if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES]
    booked_refs = {ref for t in booked for ref in (t.id, t.crm_trip_id)}
    booked_guests = {t.client_id for t in booked}
    # A roommate who cancelled, or is on another retreat, does not share a room on this one.
    trips = [t for t in booked if t.companion_trip_id not in booked_refs]
    clients_by_id = _clients_by_id(db, trips)

    solo_pool = []
    for t in trips:
        c = clients_by_id.get(t.client_id)
        if c and c.companion_id in booked_guests:
            continue
        seeking = bool(getattr(c, "seeking_roommate", False)) if c else False
        prefs = getattr(c, "roommate_preferences", None) if c else None
        solo_pool.append({
            "trip_id": t.id,
            "client_id": t.client_id,
            "client_name": t.client_name,
            "client_email": t.client_email,
            "room_tier": t.room_tier,
            "total_investment": t.total_investment,
            "seeking_roommate": seeking,
            "roommate_preferences": prefs or "",
            "status": t.status,
        })

    solo_pool.sort(key=lambda x: (not x["seeking_roommate"], x["client_name"]))
    suggested_pairs = []
    seekers = [s for s in solo_pool if s["seeking_roommate"]]
    for i in range(0, len(seekers) - 1, 2):
        suggested_pairs.append({
            "guest_a": seekers[i],
            "guest_b": seekers[i + 1],
            "reason": "Both guests opted into shared double-occupancy roommate matching.",
        })

    return {
        "sanctuary_slug": sanctuary_slug,
        "solo_guests": solo_pool,
        "suggested_pairs": suggested_pairs,
    }


@router.post("/cohorts/{sanctuary_slug}/pair-roommates")
def pair_cohort_roommates(
    sanctuary_slug: str,
    payload: PairRoommatesRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Links two solo guests as shared-suite roommates and optionally splits the suite folio 50/50."""
    with serialized(db, "crm-ledger"):
        # Always locked in the same order, so two people pairing the same guests cannot wait on each other.
        found = {ref: load_trip_for_update(db, ref) for ref in sorted({payload.primary_trip_id, payload.secondary_trip_id})}
        t1, t2 = found[payload.primary_trip_id], found[payload.secondary_trip_id]
        if not t1 or not t2:
            raise HTTPException(status_code=404, detail="One or both trip records were not found.")
        # One booking can be named by either of its two references, so this is checked on what was loaded.
        if t1.id == t2.id or t1.client_id == t2.client_id:
            raise HTTPException(status_code=422, detail="Cannot pair a guest with themselves.")
        if not _slug_matches(t1.sanctuary_slug, sanctuary_slug) or not _slug_matches(t2.sanctuary_slug, sanctuary_slug):
            raise HTTPException(
                status_code=422,
                detail=f"Both guests must be on this retreat to share a room.",
            )
        if any((t.status or "").upper() in INACTIVE_TRIP_STATUSES for t in (t1, t2)):
            raise HTTPException(status_code=422, detail="Cannot pair cancelled, completed, postponed, waitlisted, or medical-hold reservations.")

        combined = float(t1.total_investment or 0.0) + float(t2.total_investment or 0.0)
        half = round(combined / 2.0, 2)
        if payload.split_folio_evenly:
            for t in (t1, t2):
                if _compute_trip_paid(t) > half + 0.005:
                    raise HTTPException(
                        status_code=422,
                        detail=f"{t.client_name} has already paid more than a half share of ${half:,.2f}. Pair them without splitting, or refund the difference first.",
                    )

        # Either guest's earlier roommate is released first, so nobody is left linked to a third person.
        unlink_companion(db, t1, keep_trip_id=t2.id)
        unlink_companion(db, t2, keep_trip_id=t1.id)

        c1 = db.query(CRMClient).filter(CRMClient.id == t1.client_id).first()
        c2 = db.query(CRMClient).filter(CRMClient.id == t2.client_id).first()

        t1.companion_trip_id = t2.id
        t2.companion_trip_id = t1.id
        if payload.shared_room_tier:
            t1.room_tier = payload.shared_room_tier
            t2.room_tier = payload.shared_room_tier

        if payload.split_folio_evenly:
            set_trip_total(t1, half)
            set_trip_total(t2, round(combined - half, 2))

        if c1 and c2:
            c1.companion_id = c2.id
            c1.companion_name = c2.full_name
            c1.seeking_roommate = False
            c2.companion_id = c1.id
            c2.companion_name = c1.full_name
            c2.seeking_roommate = False

        now_iso = datetime.now(timezone.utc).isoformat()
        for t, partner in ((t1, t2.client_name), (t2, t1.client_name)):
            tl = list(t.activity_timeline) if isinstance(t.activity_timeline, list) else []
            tl.append({
                "event": "ROOMMATE_PAIRED",
                "title": f"Paired as Shared Suite Roommate with {partner}",
                "timestamp": now_iso,
                "operator": admin.full_name,
                "notes": f"Room: {t.room_tier}. Cost split evenly: {'yes' if payload.split_folio_evenly else 'no'}.",
            })
            t.activity_timeline = tl

        # One letter each: a single letter to both would show each guest the other's email address.
        drafts = [
            ActionDraft(
                type="roommate_pair_confirmation",
                guest_name=t.client_name,
                recipient_email=t.client_email,
                content=(
                    f"[SHARED SUITE ROOMMATE MATCH CONFIRMED]\n"
                    f"Hi {_safe_first_name(t.client_name)},\n\n"
                    f"We're thrilled to share that {_safe_first_name(partner.client_name)} will be your suite roommate for {t.title} ({t.dates})!\n"
                    f"Suite Category: {t.room_tier}\n"
                    f"Your Share: ${t.total_investment:,.2f}\n\n"
                    f"Reply if you would like us to put you both in touch before we gather.\n"
                    f"Warmly,\nKareena & Armaan Islam • KAI Wellness Retreats"
                ),
                status="pending_review",
                target_entity_type="crm_trips",
                target_entity_id=t.id,
            )
            for t, partner in ((t1, t2), (t2, t1))
        ]
        db.add_all(drafts)
        db.flush()

        _safe_audit(
            db, admin, "PAIR_ROOMMATES", "sanctuary_cohorts", sanctuary_slug,
            {"guest_a": t1.client_name, "guest_b": t2.client_name, "split_folio": payload.split_folio_evenly},
        )
        db.commit()

    return {
        "success": True,
        "paired": [t1.client_name, t2.client_name],
        "room_tier": t1.room_tier,
        "split_folio_evenly": payload.split_folio_evenly,
        "draft_id": drafts[0].id,
        "draft_ids": [d.id for d in drafts],
    }


# ──── 5. Advisor Follow-Up Tasks & Bulk Attendee Operations ────

def _require_iso_day(value: Optional[str]) -> Optional[str]:
    """Due dates are compared as text, so anything but YYYY-MM-DD would sort into the wrong bucket."""
    if not value:
        return None
    try:
        return datetime.strptime(value.strip()[:10], "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise ValueError("due_date must be YYYY-MM-DD")


class AdvisorTaskCreateRequest(BaseModel):
    client_id: Optional[str] = None
    client_name: Optional[str] = None
    trip_id: Optional[str] = None
    title: str = Field(..., min_length=2, max_length=200)
    notes: Optional[str] = None
    due_date: Optional[str] = None  # YYYY-MM-DD
    priority: str = Field("NORMAL", description="HIGH, NORMAL, LOW")
    assigned_to: str = "Kareena Islam"

    _check_due_date = field_validator("due_date")(_require_iso_day)


class AdvisorTaskUpdateRequest(BaseModel):
    status: Optional[str] = None  # OPEN, SNOOZED, DONE
    due_date: Optional[str] = None
    priority: Optional[str] = None
    assigned_to: Optional[str] = None
    title: Optional[str] = Field(None, min_length=2, max_length=200)
    notes: Optional[str] = None

    _check_due_date = field_validator("due_date")(_require_iso_day)


def _serialize_task(t: CRMAdvisorTask) -> Dict[str, Any]:
    is_overdue = bool(t.due_date and t.status == "OPEN" and t.due_date < office_today().isoformat())
    return {
        "id": t.id,
        "client_id": t.client_id,
        "client_name": t.client_name,
        "trip_id": t.trip_id,
        "title": t.title,
        "notes": t.notes,
        "due_date": t.due_date,
        "priority": t.priority,
        "assigned_to": t.assigned_to,
        "status": t.status,
        "is_overdue": is_overdue,
        "completed_at": t.completed_at.isoformat() if t.completed_at else None,
        "created_by": t.created_by,
        "created_at": t.created_at.isoformat() if t.created_at else None,
    }


@router.get("/tasks")
def list_crm_tasks(
    status: Optional[str] = None,
    client_id: Optional[str] = None,
    assigned_to: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(CRMAdvisorTask)
    if status and status.upper() != "ALL":
        query = query.filter(CRMAdvisorTask.status == status.upper())
    if client_id:
        query = query.filter(CRMAdvisorTask.client_id == client_id)
    if assigned_to:
        query = query.filter(CRMAdvisorTask.assigned_to.ilike(f"%{assigned_to.strip()}%"))
    tasks = query.order_by(CRMAdvisorTask.due_date.asc().nullslast(), CRMAdvisorTask.created_at.desc()).all()
    return [_serialize_task(t) for t in tasks]


def _normalize_task_priority(raw: Optional[str]) -> str:
    p = str(raw or "NORMAL").strip().upper()
    if p in ("HIGH", "URGENT", "CRITICAL", "P0", "P1"):
        return "HIGH"
    if p in ("LOW", "MINOR", "P3"):
        return "LOW"
    return "NORMAL"


@router.post("/tasks")
def create_crm_task(
    payload: AdvisorTaskCreateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    client_name = payload.client_name
    if payload.client_id and not client_name:
        c = db.query(CRMClient).filter(CRMClient.id == payload.client_id).first()
        if c:
            client_name = c.full_name

    # A booking has two references. Tasks keep the internal one, which every lookup uses.
    trip = db.query(CRMTrip).filter(
        or_(CRMTrip.id == payload.trip_id, CRMTrip.crm_trip_id == payload.trip_id)
    ).first() if payload.trip_id else None

    task = CRMAdvisorTask(
        id=str(uuid.uuid4()),
        client_id=payload.client_id,
        client_name=client_name,
        trip_id=trip.id if trip else payload.trip_id,
        title=payload.title.strip(),
        notes=(payload.notes or "").strip() or None,
        due_date=payload.due_date or office_today().isoformat(),
        priority=_normalize_task_priority(payload.priority),
        assigned_to=payload.assigned_to.strip(),
        status="OPEN",
        created_by=admin.full_name,
    )
    db.add(task)
    _safe_audit(
        db, admin, "CREATE_TASK", "crm_advisor_tasks", task.id,
        {"title": task.title, "client_name": task.client_name, "due_date": task.due_date},
    )
    db.commit()
    db.refresh(task)
    return {"success": True, "task": _serialize_task(task)}


class ApplyTaskTemplateRequest(BaseModel):
    template_id: str
    task_keys: Optional[List[str]] = Field(None, description="Leave out to add every task in the checklist")


@router.get("/trips/{trip_id}/task-templates")
def preview_task_templates(trip_id: str, db: Session = Depends(get_db)):
    """The team's checklists with the due dates they would get on this booking."""
    trip = db.query(CRMTrip).filter(or_(CRMTrip.id == trip_id, CRMTrip.crm_trip_id == trip_id)).first()
    if not trip:
        raise HTTPException(status_code=404, detail="Booking not found.")
    return {"trip_id": trip.id, "dates": trip.dates, "templates": task_templates.preview(db, trip)}


@router.post("/trips/{trip_id}/task-templates")
def apply_task_template(
    trip_id: str,
    payload: ApplyTaskTemplateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    template = task_templates.get_template(payload.template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Checklist not found.")
    with serialized(db, f"task_templates:{trip_id}"):
        trip = load_trip_for_update(db, trip_id)
        if not trip:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if (trip.status or "").upper() in CANCELLED_STATUSES:
            raise HTTPException(status_code=409, detail=f"{trip.client_name}'s booking is cancelled.")
        if not task_templates.has_dates(trip):
            raise HTTPException(status_code=422, detail="Add the retreat dates to this booking first. The due dates are counted from them.")
        added = task_templates.apply(db, trip, template, admin.full_name, payload.task_keys)
        _safe_audit(
            db, admin, "APPLY_TASK_TEMPLATE", "crm_trips", trip.id,
            {"template": template.name, "client_name": trip.client_name, "tasks": [t.title for t in added]},
        )
        db.commit()
    return {"success": True, "added": [_serialize_task(t) for t in added]}


@router.patch("/tasks/{task_id}")
def update_crm_task(
    task_id: str,
    payload: AdvisorTaskUpdateRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Advisor task not found.")

    changes = payload.model_dump(exclude_unset=True)
    if "status" in changes and changes["status"]:
        st = str(changes["status"]).strip().upper()
        if st not in ("OPEN", "SNOOZED", "DONE"):
            raise HTTPException(status_code=422, detail="status must be OPEN, SNOOZED, or DONE")
        task.status = st
        task.completed_at = datetime.now(timezone.utc) if st == "DONE" else None

    for field in ("assigned_to", "title"):
        if changes.get(field) is not None:
            setattr(task, field, changes[field])
    for field in ("due_date", "notes"):  # Optional on a task, so null clears them.
        if field in changes:
            setattr(task, field, changes[field] or None)
    if "priority" in changes and changes["priority"] is not None:
        task.priority = _normalize_task_priority(changes["priority"])

    _safe_audit(db, admin, "UPDATE_TASK", "crm_advisor_tasks", task.id, changes)
    db.commit()
    db.refresh(task)
    return {"success": True, "task": _serialize_task(task)}


class BulkTripActionRequest(BaseModel):
    trip_ids: List[str] = Field(..., min_length=1)
    action: str = Field(..., description="assign_host, update_status, sign_waivers, or stage_broadcast")
    value: Optional[str] = None
    message: Optional[str] = None


@router.post("/trips/bulk-action")
def execute_bulk_trip_action(
    payload: BulkTripActionRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Performs bulk host assignment, status updates, or staged guest broadcasts across selected attendees."""
    from backend.sidecar.routers.crm import _release_cohort_place, _require_place_for

    with serialized(db, "crm-ledger"):
        id_set = set(payload.trip_ids)
        trips = db.query(CRMTrip).filter(or_(CRMTrip.id.in_(id_set), CRMTrip.crm_trip_id.in_(id_set))).populate_existing().with_for_update().all()
        if not trips:
            raise HTTPException(status_code=404, detail="No matching trips found for bulk action.")

        action = payload.action.strip().lower()
        now_iso = datetime.now(timezone.utc).isoformat()
        staged_draft_ids: List[int] = []
        skipped: List[Dict[str, str]] = []

        if action == "assign_host":
            host = (payload.value or "Kareena Islam").strip()
            for t in trips:
                t.created_by = host
                tl = list(t.activity_timeline) if isinstance(t.activity_timeline, list) else []
                tl.append({
                    "event": "BULK_HOST_ASSIGN",
                    "title": f"Assigned Host Advisor: {host}",
                    "timestamp": now_iso,
                    "operator": admin.full_name,
                    "notes": "Updated via bulk attendee spreadsheet action.",
                })
                t.activity_timeline = tl
        elif action == "update_status":
            allowed = {
                "INQUIRY", "PROPOSED_ITINERARY", "DEPOSIT_PAID", "CONFIRMED",
                "WAITLIST", "COMPLETED", "CANCELLED", "MEDICAL_FREEZE",
            }
            st = (payload.value or "").strip().upper()
            if st not in allowed:
                raise HTTPException(status_code=422, detail=f"Invalid status '{st}'.")
            affected_trips = []
            for slug in sorted({(t.sanctuary_slug or "").strip().lower() for t in trips}):
                lock_cohort(db, slug)
            for t in trips:
                if st == "CANCELLED" and compute_trip_net_paid(t) > 0:
                    # The refund policy decides what a paid guest gets back, so each one is cancelled from Billing.
                    skipped.append({"trip_id": t.id, "client_name": t.client_name, "reason": "Paid booking: cancel it from Billing"})
                    continue
                cur_st = (t.status or "").strip().upper()
                # Never let a bulk status update silently override a clinical MEDICAL_FREEZE
                if cur_st == "MEDICAL_FREEZE" and st not in ("MEDICAL_FREEZE", "CANCELLED"):
                    skipped.append({"trip_id": t.id, "client_name": t.client_name, "reason": "On medical hold"})
                    continue
                if cur_st in ("CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED"):
                    skipped.append({"trip_id": t.id, "client_name": t.client_name, "reason": "Already cancelled and settled"})
                    continue
                if cur_st in WAITLIST_STATUSES and holds_place(st):
                    skipped.append({"trip_id": t.id, "client_name": t.client_name, "reason": "On the waitlist: use Promote from Waitlist"})
                    continue
                if holds_place(st) and not holds_place(cur_st):
                    try:
                        _require_place_for(db, t, st)
                    except HTTPException as refusal:
                        t.status = cur_st
                        skipped.append({"trip_id": t.id, "client_name": t.client_name, "reason": str(refusal.detail)})
                        continue
                t.status = st
                if st == "CANCELLED" and cur_st not in CANCELLED_STATUSES:
                    _release_cohort_place(db, t)
                tl = list(t.activity_timeline) if isinstance(t.activity_timeline, list) else []
                tl.append({
                    "event": "BULK_STATUS_UPDATE",
                    "title": f"Status Updated to {st}",
                    "timestamp": now_iso,
                    "operator": admin.full_name,
                    "notes": "Updated via bulk attendee spreadsheet action.",
                })
                t.activity_timeline = tl
                affected_trips.append(t)
            for slug in {t.sanctuary_slug for t in affected_trips}:
                refresh_spots(db, slug)
            trips = affected_trips
        elif action == "sign_waivers":
            unsigned = [
                c for c in db.query(CRMClient).filter(CRMClient.id.in_({t.client_id for t in trips})).with_for_update()
                if (c.waiver_status or "").upper() not in ("SIGNED", "EXEMPT")
            ]
            for c in unsigned:
                c.waiver_status, c.waiver_signed_at = "SIGNED", datetime.now(timezone.utc)
            signed_ids = {c.id for c in unsigned}
            skipped = [
                {"trip_id": t.id, "client_name": t.client_name, "reason": "Already has a waiver on record"}
                for t in trips if t.client_id not in signed_ids
            ]
            trips = [t for t in trips if t.client_id in signed_ids]
        elif action == "stage_broadcast":
            raw_body = (payload.message or payload.value or "").strip()
            clean_body = re.sub(r"<script[^>]*>.*?</script>", "", raw_body, flags=re.IGNORECASE | re.DOTALL)
            clean_body = re.sub(r"<[^>]+>", "", clean_body).strip()
            if not clean_body:
                raise HTTPException(status_code=422, detail="Broadcast message cannot be empty.")
            _excluded_broadcast = {
                "CANCELLED", "CANCELLED_WITH_REFUND", "CANCELLED_FORFEITED", "MEDICAL_FREEZE",
            }
            active_broadcast_trips = [
                t for t in trips if (t.status or "").strip().upper() not in _excluded_broadcast
            ]
            for t in active_broadcast_trips:
                draft = ActionDraft(
                    type="bulk_cohort_update",
                    guest_name=t.client_name,
                    recipient_email=t.client_email,
                    content=f"Hi {_safe_first_name(t.client_name)},\n\n{clean_body}\n\nWarmly,\nKareena & Armaan Islam • KAI Wellness Retreats",
                    status="pending_review",
                    target_entity_type="crm_trips",
                    target_entity_id=t.id,
                )
                db.add(draft)
                db.flush()
                staged_draft_ids.append(draft.id)
            trips = active_broadcast_trips
        else:
            raise HTTPException(status_code=422, detail="action must be assign_host, update_status, sign_waivers, or stage_broadcast")

        _safe_audit(
            db, admin, f"BULK_{action.upper()}", "crm_trips", f"{len(trips)}_trips",
            {"trip_ids": [t.id for t in trips], "value": payload.value, "draft_ids": staged_draft_ids},
        )
        db.commit()

        return {
            "success": True,
            "action": action,
            "affected_count": len(trips),
            "skipped": skipped,
            "staged_draft_ids": staged_draft_ids,
        }


# ──── One booking: correct what was paid, split it, delete it ────

def _booking_for_change(db: Session, trip_id: str) -> Tuple[CRMTrip, CRMClient]:
    trip = load_trip_for_update(db, trip_id)
    client = db.query(CRMClient).filter(CRMClient.id == trip.client_id).with_for_update().first() if trip else None
    if not trip or not client:
        raise HTTPException(status_code=404, detail="Booking not found. It may have been deleted. Refresh the page.")
    return trip, client


class PaidTotalRequest(BaseModel):
    amount_paid: float = Field(..., ge=0.0, le=1_000_000.0, allow_inf_nan=False)
    expected_paid: float = Field(..., allow_inf_nan=False, description="The total the operator saw when they typed the new one")


@router.post("/trips/{trip_id}/paid-total")
def correct_trip_paid_total(
    trip_id: str,
    payload: PaidTotalRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Corrects the total paid with one adjustment line on the ledger."""
    from backend.sidecar.services.copilot_records import correct_paid_total

    with serialized(db, "crm-ledger"):
        trip, client = _booking_for_change(db, trip_id)
        recorded = compute_trip_paid(trip)
        if abs(recorded - payload.expected_paid) > 0.005:
            raise HTTPException(
                status_code=409,
                detail=f"{trip.client_name}'s total paid is now ${recorded:,.2f}. Someone changed it since you opened this page. Refresh and check.",
            )
        result = correct_paid_total(trip, client, payload.amount_paid, db, admin)
        if not result.get("success"):
            raise HTTPException(status_code=422, detail=result["summary"])
        _safe_audit(db, admin, "CORRECT_PAID_TOTAL", "crm_trips", trip.id, {"from": recorded, "to": payload.amount_paid})
        db.commit()
        return {"success": True, "amount_paid": compute_trip_paid(trip), "final_balance": trip.final_balance, "status": trip.status}


class SplitBookingRequest(BaseModel):
    companion_name: str = Field(..., min_length=1, max_length=128)
    companion_email: str = Field(..., max_length=128)
    expected_total: float = Field(..., allow_inf_nan=False, description="The price the operator saw when they confirmed the split")


@router.post("/trips/{trip_id}/split")
def split_trip_booking(
    trip_id: str,
    payload: SplitBookingRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Divides a shared room into two bookings, each with its own balance."""
    from backend.sidecar.services.copilot_records import split_booking

    if "@" not in payload.companion_email:
        raise HTTPException(status_code=422, detail="Enter the roommate's email address.")
    with serialized(db, "crm-ledger"):
        trip, _ = _booking_for_change(db, trip_id)
        price = round(float(trip.total_investment or 0.0), 2)
        if abs(price - payload.expected_total) > 0.005:
            raise HTTPException(status_code=409, detail=f"The price of this booking is now ${price:,.2f}. Refresh and check before splitting it.")
        result = split_booking(
            {"target_id": trip.id, "companion_name": payload.companion_name, "companion_email": payload.companion_email}, db, admin
        )
        if not result.get("success"):
            db.rollback()
            raise HTTPException(status_code=422, detail=result["summary"])
        return {"success": True, "summary": result["summary"]}


@router.delete("/trips/{trip_id}")
def delete_trip_booking(
    trip_id: str,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Deletes a booking that never had money on it. The guest's profile stays, even without another booking."""
    from backend.sidecar.services.copilot_records import booking_delete_block, remove_booking

    with serialized(db, "crm-ledger"):
        trip, client = _booking_for_change(db, trip_id)
        lock_cohort(db, trip.sanctuary_slug)
        blocked = booking_delete_block(trip)
        if blocked:
            raise HTTPException(status_code=409, detail=blocked[1])
        details = {"client_name": trip.client_name, "crm_trip_id": trip.crm_trip_id, "sanctuary_slug": trip.sanctuary_slug}
        remove_booking(db, trip, client)
        _safe_audit(db, admin, "DELETE_TRIP", "crm_trips", trip_id, details)
        db.commit()
    return {"success": True}


# ──── 6. Duplicate Guest Detection & 1-Click Merge ────

def _digits(phone: Optional[str]) -> str:
    return re.sub(r"\D+", "", phone or "")[-10:]


# Written onto every split-folio guest by an earlier version, so a match on it means nothing.
_PLACEHOLDER_PHONE_DIGITS = frozenset({"5559876543"})
_NAME_SIMILARITY = 0.84
_SHARED_PHONE_SCORE = 0.7  # Households share a phone, so a match is strong only when the names agree too.


def _similarity(a: str, b: str) -> float:
    """Similarity ratio, or 0 when a cheap upper bound already rules the pair out."""
    matcher = SequenceMatcher(None, a, b)
    if matcher.real_quick_ratio() < _NAME_SIMILARITY or matcher.quick_ratio() < _NAME_SIMILARITY:
        return 0.0
    ratio = matcher.ratio()
    return ratio if ratio >= _NAME_SIMILARITY else 0.0


def _candidate_pairs(keys_per_client: List[set]) -> set:
    """Index pairs of clients that share at least one key, in creation order."""
    groups: Dict[str, List[int]] = {}
    for index, keys in enumerate(keys_per_client):
        for key in keys:
            groups.setdefault(key, []).append(index)
    return {pair for members in groups.values() for pair in combinations(members, 2)}


@router.get("/clients/duplicates")
def detect_duplicate_clients(db: Session = Depends(get_db)):
    """Detects likely duplicate CRMClient records via phone digits, fuzzy name similarity, or email handles."""
    clients = db.query(
        CRMClient.id, CRMClient.full_name, CRMClient.email, CRMClient.phone,
        CRMClient.total_trips_count, CRMClient.total_lifetime_spend, CRMClient.tags, CRMClient.companion_id,
    ).order_by(CRMClient.created_at.asc(), CRMClient.id).all()

    phones = [_digits(c.phone) for c in clients]
    names = [" ".join((c.full_name or "").lower().split()) for c in clients]
    handles = [(c.email or "").split("@")[0].lower() for c in clients]
    usable_phones = [p if len(p) >= 7 and p not in _PLACEHOLDER_PHONE_DIGITS else "" for p in phones]
    usable_handles = [h if len(h) >= 5 else "" for h in handles]

    # Only pairs with a shared phone, handle or name-part prefix are compared, not every guest with every other.
    pairs = _candidate_pairs([
        ({f"p:{phone}"} if phone else set())
        | ({f"h:{handle}"} if handle else set())
        | {f"n:{part[:3]}" for part in name.split()}
        for phone, handle, name in zip(usable_phones, usable_handles, names)
    ])

    def _summary(c) -> Dict[str, Any]:
        return {
            "id": c.id,
            "full_name": c.full_name,
            "email": c.email,
            "phone": c.phone,
            "total_trips_count": c.total_trips_count,
            "total_lifetime_spend": c.total_lifetime_spend,
            "tags": c.tags or [],
        }

    duplicates: List[Dict[str, Any]] = []
    for i, j in sorted(pairs):
        if clients[i].companion_id == clients[j].id or clients[j].companion_id == clients[i].id:
            continue  # Linked travel companions are two people, and couples often share a phone.
        reasons: List[str] = []
        score = 0.0
        if usable_phones[i] and usable_phones[i] == usable_phones[j]:
            reasons.append("Exact Phone Match")
            score = _SHARED_PHONE_SCORE
        similarity = _similarity(names[i], names[j]) if names[i] and names[j] else 0.0
        if score and similarity:
            score = 0.98
        if similarity:
            reasons.append(f"Name Similarity ({int(similarity * 100)}%)")
            score = max(score, similarity)
        if usable_handles[i] and usable_handles[i] == usable_handles[j]:
            reasons.append("Same Email Handle")
            score = max(score, 0.92)
        if reasons:
            duplicates.append({
                "confidence": round(score * 100),
                "confidence_level": "HIGH" if len(reasons) > 1 else "MEDIUM" if score >= 0.92 else "LOW",
                "reasons": reasons,
                "primary": _summary(clients[i]),
                "duplicate": _summary(clients[j]),
            })

    duplicates.sort(key=lambda d: d["confidence"], reverse=True)
    return {"count": len(duplicates), "pairs": duplicates}


def _repoint_guest_records(db: Session, old_emails: set, primary: CRMClient, duplicate_id: str) -> None:
    """Moves everything filed under either profile's address: sign-ins, intakes, website bookings, flights and waiting letters."""
    emails = {(e or "").strip().lower() for e in old_emails} - {""}

    def filed_under(column):
        return func.lower(func.trim(column)).in_(emails)

    for row in db.query(GuestPortalSession).filter(filed_under(GuestPortalSession.email)):
        row.email, row.client_name = primary.email, primary.full_name
    for model in (Booking, FlightConciergeRequest):
        db.query(model).filter(filed_under(model.email)).update({"email": primary.email}, synchronize_session=False)
    moved_intakes = set()
    for intake in db.query(StagingIntake).filter(filed_under(StagingIntake.email)):
        intake.email = primary.email
        moved_intakes.add(str(intake.id))

    waiting = db.query(ActionDraft).filter(ActionDraft.status.in_(("pending_review", "dispatch_failed")))
    for draft in waiting:
        if (draft.recipient_email or "").strip().lower() in emails:
            draft.recipient_email = primary.email
        if draft.target_entity_type == "crm_clients" and draft.target_entity_id == duplicate_id:
            draft.target_entity_id = primary.id
        if draft.target_entity_type == "staging_intakes" and draft.target_entity_id in moved_intakes and draft.staged_patch_json:
            # The new address is this merge's doing, not a change the reviewer has to look at.
            staged = json.loads(draft.staged_patch_json)
            if isinstance(staged, dict) and isinstance(staged.get("base"), dict) and "email" in staged["base"]:
                staged["base"]["email"] = primary.email
                draft.staged_patch_json = json.dumps(staged, default=str)
                draft.target_entity_version_hash = HITLDraftConcurrencyGuard.compute_entity_hash(staged["base"])


class MergeClientsRequest(BaseModel):
    primary_client_id: str
    duplicate_client_id: str


@router.post("/clients/merge")
def merge_duplicate_clients(
    payload: MergeClientsRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """Atomically merges a duplicate CRMClient into the primary client without losing trips, notes, or compliance."""
    if payload.primary_client_id == payload.duplicate_client_id:
        raise HTTPException(status_code=422, detail="Primary and duplicate client IDs must be different.")

    with serialized(db, "crm-ledger"):
        # Locked in id order, so two merges of the same pair the other way round cannot wait on each other.
        found = {
            client_id: db.query(CRMClient).filter(CRMClient.id == client_id).populate_existing().with_for_update().first()
            for client_id in sorted({payload.primary_client_id, payload.duplicate_client_id})
        }
        primary, dup = found[payload.primary_client_id], found[payload.duplicate_client_id]
        if not primary or not dup:
            raise HTTPException(status_code=404, detail="Primary or duplicate client not found.")

        old_email, dup_email = primary.email, dup.email
        if is_placeholder_email(old_email) and not is_placeholder_email(dup_email):
            dup.email = f"merged-{dup.id}@kai-guest.com"  # addresses are unique, so it is freed before it is taken over
            db.flush()
            primary.email = dup_email

        # Re-point trips & advisor tasks
        moved_trips = db.query(CRMTrip).filter(CRMTrip.client_id == dup.id).all()
        for t in moved_trips:
            t.client_id = primary.id
            t.client_name = primary.full_name
            t.client_email = primary.email
        db.flush()
        # Two bookings of one person are not roommates.
        own_trips = db.query(CRMTrip).filter(CRMTrip.client_id == primary.id).all()
        own_refs = {ref for t in own_trips for ref in (t.id, t.crm_trip_id)}
        for t in own_trips:
            t.client_email = primary.email
            if t.companion_trip_id in own_refs:
                t.companion_trip_id = None
        _repoint_guest_records(db, {old_email, dup_email}, primary, dup.id)

        moved_tasks = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == dup.id).all()
        for task in moved_tasks:
            task.client_id = primary.id
            task.client_name = primary.full_name

        # Merge profile fields safely
        if not primary.phone and dup.phone:
            primary.phone = dup.phone
        # One passport is one record: number, country and expiry are taken together or not at all.
        if not primary.passport_number and not primary.passport_expiry:
            primary.passport_number = dup.passport_number
            primary.passport_expiry = dup.passport_expiry
            primary.passport_valid_6mo = dup.passport_valid_6mo
            primary.passport_issuing_country = dup.passport_issuing_country or primary.passport_issuing_country
        if not primary.date_of_birth and dup.date_of_birth:
            primary.date_of_birth = dup.date_of_birth
        if not primary.address and dup.address:
            primary.address = dup.address
        if not primary.roommate_preferences and dup.roommate_preferences:
            primary.roommate_preferences = dup.roommate_preferences
        primary.loyalty_programs = {**(dup.loyalty_programs or {}), **(primary.loyalty_programs or {})}
        if not primary.emergency_contact and dup.emergency_contact:
            primary.emergency_contact = dup.emergency_contact
        if not primary.referred_by and getattr(dup, "referred_by", None):
            primary.referred_by = dup.referred_by
        if primary.companion_id == dup.id:
            primary.companion_id = None
            primary.companion_name = None
        if not primary.companion_id and dup.companion_id and dup.companion_id != primary.id:
            primary.companion_id = dup.companion_id
            primary.companion_name = dup.companion_name

        # Merge text notes
        for text_field in ("dietary_requirements", "health_notes", "intentions", "notes"):
            p_val = (getattr(primary, text_field) or "").strip()
            d_val = (getattr(dup, text_field) or "").strip()
            if d_val and d_val not in p_val:
                setattr(primary, text_field, f"{p_val}\n[Merged from {dup_email}]: {d_val}".strip() if p_val else d_val)

        # Merge tags, alumni, uploaded documents, activities
        primary.tags = sorted(list(set((primary.tags or []) + (dup.tags or []))))
        primary.alumni_cohorts = sorted(list(set((getattr(primary, "alumni_cohorts", None) or []) + (getattr(dup, "alumni_cohorts", None) or []))))
        seen_doc_ids = set()
        merged_docs = []
        for doc in list(getattr(primary, "uploaded_documents", None) or []) + list(getattr(dup, "uploaded_documents", None) or []):
            doc_key = doc.get("id") or doc.get("stored_filename")
            if doc_key and doc_key in seen_doc_ids:
                continue
            if doc_key:
                seen_doc_ids.add(doc_key)
            merged_docs.append(doc)
        primary.uploaded_documents = merged_docs
        # Re-point durable uploaded document blobs to primary client
        from backend.sidecar.models import GuestDocumentBlob
        guest_email.move_to(db, dup.id, primary.id)
        db.query(GuestDocumentBlob).filter(GuestDocumentBlob.client_id == dup.id).update(
            {"client_id": primary.id}, synchronize_session=False
        )
        combined_log = list(primary.activity_log or []) + list(dup.activity_log or [])
        combined_log.sort(key=lambda ev: str(ev.get("timestamp") or "") if isinstance(ev, dict) else "", reverse=True)
        combined_log.insert(0, {
            "id": f"act_{uuid.uuid4().hex[:8]}",
            "category": "MERGE",
            "summary": f"Merged duplicate profile ({dup.full_name} · {dup_email})",
            "details": (
                f"Re-linked {len(moved_trips)} trip(s) and {len(moved_tasks)} task(s). "
                f"Merged profile's phone: {dup.phone or 'none'}."
            ),
            "operator_name": admin.full_name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        primary.activity_log = combined_log

        # Preserve signed waiver & enforce conservative clinical dominance (holds ALWAYS win over CLEARED)
        if (dup.waiver_status or "").upper() == "SIGNED" and (primary.waiver_status or "").upper() != "SIGNED":
            primary.waiver_status = "SIGNED"
            primary.waiver_signed_at = dup.waiver_signed_at or datetime.now(timezone.utc)

        clearance_covers_all = discloses_nothing(primary.health_notes or "") and not allergy_level(primary.dietary_requirements)
        pri_med = (primary.medical_clearance_status or "").upper()
        dup_med = (dup.medical_clearance_status or "").upper()
        if dup_med in CLINICAL_HOLD_STATUSES and pri_med not in CLINICAL_HOLD_STATUSES:
            primary.medical_clearance_status = dup.medical_clearance_status
        elif pri_med not in CLINICAL_HOLD_STATUSES and pri_med != dup_med:
            # One was cleared and the other was not. The nurse cleared one set of notes, not both.
            primary.medical_clearance_status = "CLEARED" if clearance_covers_all and "CLEARED" in (pri_med, dup_med) else "PENDING_REVIEW"

        # Re-point any third-party companion_id references pointing to the deleted duplicate
        db.flush()
        for other in db.query(CRMClient).filter(CRMClient.companion_id.in_([dup.id, primary.id]), CRMClient.id.notin_([dup.id, primary.id])):
            # The merged guest has one companion. Anyone else who pointed at either profile is no longer linked.
            linked = primary.companion_id in (None, other.id)
            other.companion_id = primary.id if linked else None
            other.companion_name = primary.full_name if linked else None
            if linked:
                primary.companion_id, primary.companion_name = other.id, other.full_name

        # Imported spend on a profile without trips has no ledger behind it, so it is added rather than recomputed.
        db.flush()
        remaining_trips = db.query(CRMTrip).filter(CRMTrip.client_id == primary.id).count()
        if remaining_trips:
            refresh_client_totals(db, primary)
        else:
            primary.total_lifetime_spend = round(float(primary.total_lifetime_spend or 0.0) + float(dup.total_lifetime_spend or 0.0), 2)
            primary.total_trips_count = (primary.total_trips_count or 0) + (dup.total_trips_count or 0)

        dup_snapshot = {"duplicate_id": dup.id, "duplicate_email": dup_email, "duplicate_name": dup.full_name, "moved_trips": len(moved_trips)}
        db.delete(dup)
        _safe_audit(db, admin, "MERGE_CLIENTS", "crm_clients", primary.id, dup_snapshot)
        db.commit()
        db.refresh(primary)

    return {
        "success": True,
        "primary_client_id": primary.id,
        "merged_email": dup_snapshot["duplicate_email"],
        "moved_trips": len(moved_trips),
        "moved_tasks": len(moved_tasks),
    }


# ──── 7. Staff Audit Trail & Timestamped FX Rates ────

@router.get("/audit-log")
def get_crm_audit_log(
    limit: int = Query(50, ge=1, le=200),
    entity_type: Optional[str] = None,
    operator_email: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Returns immutable staff audit events ('who changed what & when') for Kareena & Armaan."""
    query = db.query(AuditEvent)
    if entity_type:
        query = query.filter(AuditEvent.entity_type == entity_type)
    if operator_email:
        query = query.filter(AuditEvent.operator_email.ilike(f"%{operator_email.strip()}%"))
    events = query.order_by(AuditEvent.created_at.desc()).limit(limit).all()
    return [
        {
            "id": e.id,
            "operator_id": e.operator_id,
            "operator_email": e.operator_email,
            "action": e.action,
            "entity_type": e.entity_type,
            "entity_id": e.entity_id,
            "details": e.details or {},
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]


_FX_CACHE: Dict[str, Any] = {
    "rates": {"USD": 1.0, "EUR": 1.085, "GBP": 1.272, "CHF": 1.134, "CAD": 0.735, "MXN": 0.052},
    "source": "REFERENCE_FALLBACK",
    "fetched_at": None,
}


@router.get("/fx-rates")
def get_live_fx_rates(refresh: bool = False):
    """
    Returns USD conversion rates (1 unit of currency -> USD) with explicit source and timestamp.
    Attempts a quick live lookup from open.er-api.com and gracefully falls back to reference rates.
    """
    now = datetime.now(timezone.utc)
    stale = True
    if _FX_CACHE.get("fetched_at"):
        try:
            last = datetime.fromisoformat(_FX_CACHE["fetched_at"])
            stale = (now - last).total_seconds() > 3600
        except Exception:
            stale = True

    if refresh or stale:
        try:
            req = urllib.request.Request(
                "https://open.er-api.com/v6/latest/USD",
                headers={"User-Agent": "KAI-Sanctuary-CRM/1.0"},
            )
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw = data.get("rates") or {}
                live_rates: Dict[str, float] = {"USD": 1.0}
                for code in ("EUR", "GBP", "CHF", "CAD", "MXN"):
                    if raw.get(code) and float(raw[code]) > 0:
                        live_rates[code] = round(1.0 / float(raw[code]), 4)
                if len(live_rates) >= 4:
                    _FX_CACHE["rates"] = live_rates
                    _FX_CACHE["source"] = "LIVE_OPEN_ER_API"
                    _FX_CACHE["fetched_at"] = now.isoformat()
        except Exception as exc:
            logger.debug(f"Live FX fetch unavailable, using reference rates: {exc}")
            if not _FX_CACHE.get("fetched_at"):
                _FX_CACHE["fetched_at"] = now.isoformat()

    return {
        "base": "USD",
        "rates": _FX_CACHE["rates"],
        "source": _FX_CACHE["source"],
        "updated_at": _FX_CACHE["fetched_at"] or now.isoformat(),
    }


# ──── 8. Automated Pre-Departure Milestone Scheduler (T-60 / T-30 / T-14 / T-7) ────

class MilestoneSweepRequest(BaseModel):
    dry_run: bool = False
    target_slug: Optional[str] = None
    reference_date: Optional[str] = None


@cron_router.post("/run-milestone-sweep")
def run_automated_milestone_sweep(
    request: Request,
    payload: Optional[MilestoneSweepRequest] = None,
    db: Session = Depends(get_db),
    admin: Optional[AdminPrincipal] = Depends(get_optional_admin),
):
    """
    Runs the T-60 / T-30 / T-14 / T-7 pre-departure milestone sweep across all active cohorts.
    Authenticates via EITHER an authenticated admin operator session OR `Authorization: Bearer <CRON_SECRET>`.
    Idempotently stages missing-item reminder drafts into ActionDraft (status='pending_review').
    The scheduled call then runs the other automations that are switched on (services/automations.py).
    """
    from datetime import date as date_cls
    from backend.sidecar.services.milestone_scheduler import run_milestone_sweep

    operator = admin
    if operator is None:
        cron_secret = (getattr(settings, "CRON_SECRET", "") or "").strip()
        auth_header = request.headers.get("authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        if cron_secret and bearer and hmac.compare_digest(bearer, cron_secret):
            operator = AdminPrincipal(
                id="cron-milestone-scheduler",
                email="scheduler@kaiwellnessretreats.com",
                full_name="KAI Milestone Scheduler",
                role="ADMIN",
            )
        else:
            raise HTTPException(
                status_code=401,
                detail="Sign in, or send the scheduled-job token.",
            )

    body = payload or MilestoneSweepRequest()
    ref_date = None
    if body.reference_date:
        try:
            ref_date = date_cls.fromisoformat(body.reference_date.strip())
        except ValueError:
            raise HTTPException(status_code=422, detail="reference_date must be YYYY-MM-DD.")

    # The daily run honours the switches on the Automations page. A person who presses the button means it.
    daily_run = admin is None and not body.dry_run and not body.target_slug
    if daily_run and not automations.is_on(db, "reminders"):
        result = {"success": True, "dry_run": False, "matched_cohorts": [], "staged_count": 0, "skipped_duplicates": 0, "staged_drafts": []}
    else:
        result = run_milestone_sweep(
            db=db,
            operator=operator,
            today=ref_date,
            dry_run=body.dry_run,
            target_slug=body.target_slug,
        )
        if daily_run:
            automations.note_run(db, "reminders", automations.reminders_result(result["staged_count"]))
    if daily_run:
        result["automations"] = automations.run_automations(db, operator, ref_date, skip=("reminders",))
    return result


# ──── 9. Secure Admin Document Download & Verification ────

class DocumentVerifyRequest(BaseModel):
    verification_status: str = Field("VERIFIED", description="VERIFIED or ACTION_REQUIRED")
    notes: Optional[str] = None


@router.get("/clients/{client_id}/documents/{doc_id}")
def download_guest_uploaded_document(
    client_id: str,
    doc_id: str,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Streams a guest-uploaded travel document (Passport / Travel Insurance / Medical Clearance)
    to an authenticated operator from durable DB storage (with strict path-validated disk fallback).
    """
    from fastapi.responses import FileResponse, Response
    from pathlib import Path
    from backend.sidecar.models import GuestDocumentBlob
    from backend.sidecar.routers.guest_portal import ALLOWED_DOC_EXTENSIONS, _resolve_guest_docs_dir

    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id)
    ).first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")

    doc = next((d for d in (client.uploaded_documents or []) if d.get("id") == doc_id), None)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found on client profile.")

    def _safe_media_type(filename: Optional[str]) -> str:
        ext = Path(str(filename or "")).suffix.lower()
        return ALLOWED_DOC_EXTENSIONS.get(ext, "application/octet-stream")

    sec_headers = {
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cache-Control": "private, no-store",
    }

    # A PDF can carry scripts and links written by whoever made it, so it is saved to disk, never opened inside the portal.
    def _disposition(filename: Optional[str]) -> str:
        return "inline" if _safe_media_type(filename).startswith("image/") else "attachment"

    def _record_download() -> None:
        record_audit(db, admin, "document.downloaded", "crm_clients", client.id, {"doc_id": doc_id, "doc_type": doc.get("doc_type")}, commit=False)
        record_clinical_access(db, admin, client.full_name, "DOWNLOAD_DOCUMENT", f"{doc.get('doc_type') or 'document'} {doc_id}")
        db.commit()

    # 1. Serve from durable DB blob storage first (serverless-safe across cold starts)
    blob = db.query(GuestDocumentBlob).filter(
        GuestDocumentBlob.doc_id == doc_id,
        GuestDocumentBlob.client_id == client.id,
    ).first()
    if blob and blob.file_bytes:
        safe_dl_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", blob.original_filename or f"{doc_id}.bin")
        content = blob.file_bytes
        media_type = _safe_media_type(blob.original_filename)
        disposition = _disposition(blob.original_filename)
        _record_download()
        return Response(
            content=content,
            media_type=media_type,
            headers={
                **sec_headers,
                "Content-Disposition": f'{disposition}; filename="{safe_dl_name}"',
            },
        )

    # 2. Legacy disk fallback with strict path-traversal containment
    if not doc.get("stored_filename"):
        raise HTTPException(status_code=404, detail="Document file is no longer available.")

    base_dir = _resolve_guest_docs_dir().resolve()
    candidate = (base_dir / Path(str(doc["stored_filename"])).name).resolve()
    if candidate.parent != base_dir or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Document file is no longer available on disk.")

    _record_download()
    return FileResponse(
        path=str(candidate),
        media_type=_safe_media_type(doc.get("original_filename") or candidate.name),
        filename=doc.get("original_filename") or candidate.name,
        content_disposition_type=_disposition(doc.get("original_filename") or candidate.name),
        headers=sec_headers,
    )


@router.patch("/clients/{client_id}/documents/{doc_id}/verify")
def verify_guest_uploaded_document(
    client_id: str,
    doc_id: str,
    payload: DocumentVerifyRequest,
    db: Session = Depends(get_db),
    admin: AdminPrincipal = Depends(get_current_admin),
):
    """
    Marks a guest's uploaded Passport / Travel Insurance / Medical Clearance document
    as VERIFIED (or ACTION_REQUIRED), logs to CRMClient.activity_log and AuditEvent.
    """
    status_norm = (payload.verification_status or "VERIFIED").strip().upper()
    if status_norm not in ("VERIFIED", "ACTION_REQUIRED", "PENDING_REVIEW"):
        raise HTTPException(status_code=422, detail="verification_status must be VERIFIED, ACTION_REQUIRED, or PENDING_REVIEW.")

    # Locked, so a file the guest uploads at the same moment is not written over.
    client = db.query(CRMClient).filter(
        or_(CRMClient.id == client_id, CRMClient.crm_contact_id == client_id)
    ).populate_existing().with_for_update().first()
    if not client:
        raise HTTPException(status_code=404, detail="Client not found.")

    docs = [dict(d) for d in (client.uploaded_documents or [])]
    target = next((d for d in docs if d.get("id") == doc_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Document not found on client profile.")

    now_iso = datetime.now(timezone.utc).isoformat()
    target["verification_status"] = status_norm
    target["verified_by"] = admin.full_name
    target["verified_at"] = now_iso
    if payload.notes:
        target["verification_notes"] = payload.notes.strip()
    client.uploaded_documents = docs

    if target.get("doc_type") == "passport":
        if status_norm == "ACTION_REQUIRED":
            client.passport_valid_6mo = False
        elif status_norm == "VERIFIED" and client.passport_expiry:
            refresh_passport_validity(client, db.query(CRMTrip).filter(CRMTrip.client_id == client.id).all())
    elif target.get("doc_type") == "medical_clearance" and status_norm == "VERIFIED":
        # Clinical holds always win: only the clinical workflow may lift them.
        if (client.medical_clearance_status or "").upper() not in CLINICAL_HOLD_STATUSES:
            client.medical_clearance_status = "CLEARED"
    elif target.get("doc_type") == "medical_clearance" and status_norm == "ACTION_REQUIRED":
        if (client.medical_clearance_status or "").upper() not in CLINICAL_HOLD_STATUSES:
            client.medical_clearance_status = "ACTION_REQUIRED"

    log = list(client.activity_log or [])
    log.insert(0, {
        "id": f"doc_ver_{doc_id}_{int(datetime.now(timezone.utc).timestamp())}",
        "category": "DOCUMENT_VERIFICATION",
        "direction": "INTERNAL",
        "summary": f"{target.get('doc_type', 'document').replace('_', ' ').title()} marked {status_norm} by {admin.full_name}",
        "details": payload.notes or target.get("original_filename") or "",
        "operator_name": admin.full_name,
        "timestamp": now_iso,
    })
    client.activity_log = trim_activity_log(log)

    _safe_audit(
        db,
        admin,
        "VERIFY_GUEST_DOCUMENT",
        "crm_clients",
        client.id,
        {"doc_id": doc_id, "doc_type": target.get("doc_type"), "status": status_norm},
    )
    record_clinical_access(db, admin, client.full_name, "VERIFY_DOCUMENT", f"{target.get('doc_type') or 'document'} {doc_id}: {status_norm}")
    db.commit()
    db.refresh(client)
    return {"success": True, "document": target, "uploaded_documents": client.uploaded_documents}
