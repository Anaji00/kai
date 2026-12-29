"""
How many places a retreat has left. Every screen and every way of adding a guest asks here, so they always agree.

A place is held by each live CRM trip, and by each open website booking whose guest has no trip in that retreat yet.
"""
import re
from typing import List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.models import Booking, SanctuaryCohort
from backend.services.retreats_service import is_paused
from backend.sidecar.models import CRMTrip, StagingIntake
from backend.sidecar.services.crm_ledger import slug_equals, take_lock
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES

DEFAULT_CAPACITY = 14
WAITLIST_STATUSES = frozenset({"WAITLIST", "WAITLIST_PRIORITY"})
OPEN_BOOKING_STATUSES = ("pending_review", "confirmed")
CLOSED_COHORT_STATUSES = frozenset({"CLOSED", "CANCELLED", "POSTPONED", "POSTPONED_FORCE_MAJEURE", "ARCHIVED", "COMPLETED"})


def holds_place(status: Optional[str]) -> bool:
    return (status or "").strip().upper() not in INACTIVE_TRIP_STATUSES


def lock_cohort(db: Session, slug: Optional[str]) -> None:
    """Lets one caller at a time count and fill a retreat. Take it after the ledger lock, never before."""
    take_lock(db, f"cohort:{(slug or '').strip().lower()}")


def find_cohort(db: Session, slug: Optional[str]) -> Optional[SanctuaryCohort]:
    return db.query(SanctuaryCohort).filter(slug_equals(SanctuaryCohort.slug, slug)).populate_existing().first()


def retreat_names(slug: str) -> List[str]:
    """Every name a retreat's records may carry: "nosara-2027" from the website, "nosara" from calls, emails and older rows."""
    name = slug.strip().lower()
    place = re.sub(r"-20\d\d$", "", name)
    if place.startswith("riviera"):
        return ["riviera-maya", "riviera-2026", "riviera-maya-2026"]
    return list({name, place})


def listed_cohorts(db: Session) -> List[SanctuaryCohort]:
    """
    The retreats staff work with: those on offer, and a paused one only while a guest, booking or inquiry belongs to it,
    so that nobody already on file is out of reach.
    """
    cohorts = db.query(SanctuaryCohort).order_by(SanctuaryCohort.id).all()
    if not any(is_paused(c.slug) for c in cohorts):
        return cohorts
    in_use = {
        (slug or "").strip().lower()
        for column in (CRMTrip.sanctuary_slug, Booking.retreat_id, StagingIntake.sanctuary_slug)
        for (slug,) in db.query(column).distinct()
    }
    return [c for c in cohorts if not is_paused(c.slug) or in_use.intersection(retreat_names(c.slug))]


def occupied_places(db: Session, slug: Optional[str], besides_email: Optional[str] = None) -> int:
    """Places taken. `besides_email` leaves out that guest's website booking, which their new trip replaces."""
    db.flush()
    trips = db.query(CRMTrip.client_email, CRMTrip.status).filter(slug_equals(CRMTrip.sanctuary_slug, slug)).all()
    known = {(email or "").strip().lower() for email, _ in trips}
    if besides_email:
        known.add(besides_email.strip().lower())
    waiting = db.query(func.lower(Booking.email)).filter(
        slug_equals(Booking.retreat_id, slug), Booking.status.in_(OPEN_BOOKING_STATUSES)
    )
    return sum(holds_place(status) for _, status in trips) + sum((email or "").strip() not in known for (email,) in waiting)


def public_places(db: Session, *slugs: Optional[str]) -> Optional[Tuple[int, int]]:
    """The size of a retreat and its places left, for the public site. None when the retreat is not in the CRM."""
    cohort = next(filter(None, (find_cohort(db, slug) for slug in slugs if slug)), None)
    if cohort is None:
        return None
    capacity = int(cohort.capacity_limit or DEFAULT_CAPACITY)
    if (cohort.status or "").strip().upper() in CLOSED_COHORT_STATUSES:
        return capacity, 0
    return capacity, max(0, capacity - occupied_places(db, cohort.slug))


def require_place(db: Session, slug: Optional[str], email: Optional[str] = None, guest: str = "this guest") -> None:
    """
    Refuses with 409 when the retreat is closed or full. Call it with the retreat locked and before the trip is live.
    Bespoke trips, whose retreat is not in the CRM, have no limit.
    """
    cohort = find_cohort(db, slug)
    if cohort is None:
        return
    status = (cohort.status or "").strip().upper()
    if status in CLOSED_COHORT_STATUSES:
        raise HTTPException(status_code=409, detail=f"{cohort.title} is {status.replace('_', ' ').lower()}, so {guest} cannot be booked into it.")
    capacity = int(cohort.capacity_limit or DEFAULT_CAPACITY)
    taken = occupied_places(db, slug, besides_email=email)
    if taken >= capacity:
        raise HTTPException(
            status_code=409,
            detail=f"{cohort.title} is full ({taken} of {capacity} places). Add {guest} to the waitlist, or raise the retreat's capacity.",
        )


def close_waitlist_entry(db: Session, trip: CRMTrip) -> None:
    """Takes a guest who now has a place off the waitlist queue."""
    db.query(StagingIntake).filter(
        StagingIntake.crm_trip_id == trip.crm_trip_id, StagingIntake.status == "WAITLIST"
    ).update({"status": "CONFIRMED_IN_CRM"}, synchronize_session=False)


def refresh_spots(db: Session, slug: Optional[str]) -> int:
    """Stores and returns the places left. Call it after any change to who holds one."""
    db.flush()  # find_cohort re-reads the row and would drop changes not yet written
    cohort = find_cohort(db, slug)
    capacity = int(cohort.capacity_limit or DEFAULT_CAPACITY) if cohort else DEFAULT_CAPACITY
    left = max(0, capacity - occupied_places(db, slug))
    if cohort:
        cohort.spots_remaining = left
    return left
