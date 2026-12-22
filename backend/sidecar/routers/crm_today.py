"""
The "Today" page of the CRM: everything that needs a person now, from every retreat, in one read-only call.
"""
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.routers.crm_enhancements import _serialize_task, compute_trip_readiness
from backend.sidecar.services.crm_ledger import CANCELLED_STATUSES, compute_trip_paid
from backend.sidecar.services.guest_profile import (
    OFFICE_TIMEZONE,
    PASSPORT_OK_STATUSES,
    days_until,
    next_birthday,
    office_today,
    parse_date,
    parse_trip_window,
    passport_status,
)
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES
from backend.sidecar.services.task_templates import CHECKLIST_TITLES, final_payment_date

router = APIRouter(prefix="/crm", tags=["KAI Sanctuary Travel CRM"])

TASK_SOON_DAYS = 7
PAYMENT_NOTICE_DAYS = 14
ARRIVAL_NOTICE_DAYS = 30
FLIGHT_NOTICE_DAYS = 60
BIRTHDAY_NOTICE_DAYS = 14
# Nobody owes money on a trip they have not agreed to yet.
_NOT_YET_BILLED = frozenset({"INQUIRY", "PROPOSED_ITINERARY"})


def _task_buckets(db: Session, today: date) -> Dict[str, List[Dict[str, Any]]]:
    """Open tasks by due date. A snoozed task comes back on its due date."""
    buckets: Dict[str, List[Dict[str, Any]]] = {"overdue": [], "today": [], "soon": [], "later": []}
    tasks = (
        db.query(CRMAdvisorTask)
        .filter(CRMAdvisorTask.status.in_(["OPEN", "SNOOZED"]))
        .order_by(CRMAdvisorTask.due_date.asc().nullslast(), CRMAdvisorTask.created_at.asc())
    )
    cancelled = {trip_id for (trip_id,) in db.query(CRMTrip.id).filter(CRMTrip.status.in_(CANCELLED_STATUSES))}
    for task in tasks:
        if task.trip_id in cancelled and task.title in CHECKLIST_TITLES:
            continue  # Nobody prepares a cancelled booking. A follow-up someone wrote by hand still shows.
        remaining = days_until(parse_date(task.due_date), today)
        if remaining is None or remaining > TASK_SOON_DAYS or (task.status == "SNOOZED" and remaining > 0):
            bucket = "later"
        elif remaining < 0:
            bucket = "overdue"
        else:
            bucket = "today" if remaining == 0 else "soon"
        buckets[bucket].append({**_serialize_task(task), "is_overdue": bucket == "overdue"})
    return buckets


def _payment_due(trip: CRMTrip, cohort: Optional[SanctuaryCohort], today: date) -> Optional[Dict[str, Any]]:
    """The next amount this guest owes, when its deadline is close or past."""
    if (trip.status or "").upper() in _NOT_YET_BILLED:
        return None
    paid = compute_trip_paid(trip)
    deposit_left = round(float(trip.deposit_amount or 0.0) - paid, 2)
    balance = round(float(trip.total_investment or 0.0) - paid, 2)
    if balance <= 0:
        return None

    start, end = parse_trip_window(trip.dates)
    final_due = final_payment_date(start if start and end >= today else None, cohort)
    deposit_due = parse_date(cohort.deposit_due_date) if cohort else None
    if deposit_left > 0 and deposit_due and not (final_due and final_due <= today):
        kind, amount, due = "Deposit", deposit_left, deposit_due
    else:
        kind, amount, due = "Balance", balance, final_due
    remaining = days_until(due, today)
    if remaining is None or remaining > PAYMENT_NOTICE_DAYS:
        return None
    return {"kind": kind, "amount": amount, "due_date": due.isoformat(), "days_until": remaining}


@router.get("/today")
def get_crm_today(db: Session = Depends(get_db)) -> Dict[str, Any]:
    today = office_today()
    clients = {c.id: c for c in db.query(CRMClient)}
    cohorts = {(c.slug or "").strip().lower(): c for c in db.query(SanctuaryCohort)}
    trips = [t for t in db.query(CRMTrip) if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES]
    trips.sort(key=lambda t: parse_trip_window(t.dates)[0] or date.max)
    trips_by_client: Dict[str, List[CRMTrip]] = {}
    for trip in trips:
        trips_by_client.setdefault(trip.client_id, []).append(trip)

    payments: List[Dict[str, Any]] = []
    arrivals: List[Dict[str, Any]] = []
    on_retreat: List[Dict[str, Any]] = []
    missing_flights: List[Dict[str, Any]] = []
    passports: Dict[str, Dict[str, Any]] = {}

    for trip in trips:
        client = clients.get(trip.client_id)
        who = {
            "trip_id": trip.id,
            "client_id": trip.client_id,
            "client_name": trip.client_name,
            "retreat": trip.title,
            "dates": trip.dates,
        }
        payment = _payment_due(trip, cohorts.get((trip.sanctuary_slug or "").strip().lower()), today)
        if payment:
            payments.append({**who, **payment})

        start, end = parse_trip_window(trip.dates)
        remaining = days_until(start, today)
        if remaining is None or end < today or (trip.status or "").upper() in _NOT_YET_BILLED:
            continue
        readiness = compute_trip_readiness(trip, client)
        row = {
            **who,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "days_until": remaining,
            "readiness_score": readiness["readiness_score"],
            "missing_items": readiness["missing_items"],
        }
        if remaining <= 0:
            on_retreat.append(row)
        elif remaining <= ARRIVAL_NOTICE_DAYS:
            arrivals.append(row)
        if 0 < remaining <= FLIGHT_NOTICE_DAYS and not readiness["gates"]["flight_confirmed"]:
            missing_flights.append(row)

        passport = passport_status(client, trips_by_client[trip.client_id], today)
        if passport != "VALID" and trip.client_id not in passports:
            passports[trip.client_id] = {
                **who,
                "status": passport,
                "blocks_travel": passport not in PASSPORT_OK_STATUSES,
                "passport_expiry": client.passport_expiry if client else None,
                "days_until": remaining,
            }

    birthdays = []
    for client in clients.values():
        birthday = next_birthday(client.date_of_birth, today)
        remaining = days_until(birthday, today)
        if remaining is not None and remaining <= BIRTHDAY_NOTICE_DAYS:
            birthdays.append({
                "client_id": client.id,
                "client_name": client.full_name,
                "date": birthday.isoformat(),
                "days_until": remaining,
            })

    def by_day(row: Dict[str, Any]) -> Any:
        return row["days_until"], row["client_name"] or ""

    return {
        "date": today.isoformat(),
        "timezone": OFFICE_TIMEZONE,
        "tasks": _task_buckets(db, today),
        "payments": sorted(payments, key=by_day),
        "arrivals": sorted(arrivals, key=by_day),
        "on_retreat": sorted(on_retreat, key=by_day),
        "missing_flights": sorted(missing_flights, key=by_day),
        "passports": sorted(passports.values(), key=by_day),
        "birthdays": sorted(birthdays, key=by_day),
        "drafts_awaiting_review": db.query(ActionDraft).filter(ActionDraft.status == "pending_review").count(),
    }
