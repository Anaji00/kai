"""
Automated Pre-Departure Milestone Scheduler (T-60 / T-30 / T-14 / T-7).

Scans active SanctuaryCohort dates daily (via Vercel Cron or admin trigger) and
idempotently stages missing-item reminder drafts into ActionDraft for Kareena & Armaan
to review and approve in /portal/drafts.

STRICT GOVERNANCE: Never dispatches external guest messages autonomously.
Every reminder is staged as status='pending_review'.
"""
import json
import logging
import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal, record_audit
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.guest_links import guest_portal_link

logger = logging.getLogger("kai_milestone_scheduler")

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

# Only real month names, so "Retreat 1, Jan 28, 2027" is not read as the month "Retreat".
_MONTH = "|".join(sorted(MONTH_MAP, key=len, reverse=True))
_ORDINAL = r"(?:st|nd|rd|th)?"
_MONTH_FIRST = re.compile(
    rf"\b({_MONTH})\.?\s+(\d{{1,2}}){_ORDINAL}(?!\d)(?:\s*(?:–|—|-|to|through)\s*(?:({_MONTH})\.?\s+)?(\d{{1,2}}){_ORDINAL})?,?\s*(\d{{4}})\b",
    re.IGNORECASE,
)
_DAY_FIRST = re.compile(
    rf"\b(\d{{1,2}}){_ORDINAL}(?:\s*(?:–|—|-|to)\s*\d{{1,2}}{_ORDINAL})?\s+({_MONTH})\.?,?\s+(\d{{4}})\b", re.IGNORECASE
)

# Trip statuses that hold no seat and must never receive guest outreach.
INACTIVE_TRIP_STATUSES = frozenset({
    "CANCELLED",
    "CANCELLED_WITH_REFUND",
    "CANCELLED_FORFEITED",
    "MEDICAL_FREEZE",
    "FORCE_MAJEURE_POSTPONED",
    "WAITLIST",
    "WAITLIST_PRIORITY",
    "COMPLETED",
})

# Guests who have not agreed to a trip yet get no reminders and owe nothing.
NOT_YET_AGREED_STATUSES = frozenset({"INQUIRY", "PROPOSED_ITINERARY"})

MILESTONE_WINDOWS: List[Tuple[str, int, int]] = [
    ("T-60", 58, 62),
    ("T-30", 28, 32),
    ("T-14", 13, 15),
    ("T-7", 6, 8),
]


def parse_cohort_start_date(dates_text: Optional[str]) -> Optional[date]:
    """
    Parses common retreat date formats into a concrete start date:
    - '2027-01-28' or '2027-01-28 to 2027-01-31'
    - 'Jan 28–31, 2027' / 'January 28-31, 2027'
    - 'May 28 – Jun 2, 2027'
    """
    if not dates_text:
        return None
    cleaned = dates_text.strip()

    # 1. ISO date anywhere in string: YYYY-MM-DD
    iso_match = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", cleaned)
    if iso_match:
        try:
            return date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
        except ValueError:
            pass

    # 2. Month name first: "Jan 28–31, 2027", "November 11 - 14, 2027", "Dec 28 – Jan 2, 2027"
    named = _MONTH_FIRST.search(cleaned)
    if named:
        month, day, year = MONTH_MAP[named[1].lower()], int(named[2]), int(named[5])
        # One year at the end belongs to the last day. A stay that crosses New Year starts the year before.
        if named[4] and MONTH_MAP.get((named[3] or "").lower(), month) < month:
            year -= 1
    else:
        # 3. Day first: "28–31 January 2027"
        named = _DAY_FIRST.search(cleaned)
        if not named:
            return None
        day, month, year = int(named[1]), MONTH_MAP[named[2].lower()], int(named[3])
    try:
        return date(year, month, day)
    except ValueError:
        return None


def resolve_milestone_for_days(days_until: int) -> Optional[str]:
    for label, low, high in MILESTONE_WINDOWS:
        if low <= days_until <= high:
            return label
    return None


def letter_dates(dates: Optional[str], source: str, milestone: str) -> str:
    """
    Kept with a reminder: which one it is, and the dates it was written for, so it can be told later whether they
    still hold. source: "retreat" or "booking".
    """
    return json.dumps({"dates": dates or "", "dates_from": source, "milestone": milestone})


def _kept_facts(draft: ActionDraft) -> Dict[str, Any]:
    try:
        kept = json.loads(draft.staged_patch_json or "{}")
    except ValueError:
        kept = {}
    return kept if isinstance(kept, dict) else {}


def _milestone_of(draft: ActionDraft) -> Optional[str]:
    kept = _kept_facts(draft).get("milestone")
    if kept:
        return kept
    # Reminders staged before the milestone was kept name it at the top.
    named = re.match(r"\s*\[(T-\d+|CUSTOM)\b", draft.content or "")
    return named[1] if named else None


def takes_reminders(trip: CRMTrip) -> bool:
    return (trip.status or "").strip().upper() not in INACTIVE_TRIP_STATUSES | NOT_YET_AGREED_STATUSES


def existing_reminder(drafts: Iterable[ActionDraft], trip: CRMTrip, milestone: str, retreat_dates: Optional[str]) -> Optional[ActionDraft]:
    """
    This milestone's reminder for this booking, waiting or sent, whether the daily sweep or a person staged it.
    A discarded one does not count, nor does one whose dates (the retreat's or the booking's, whichever it was written
    from) have changed since. A CUSTOM one may be written again once sent.
    """
    for draft in drafts:
        if draft.target_entity_id != str(trip.id) or (draft.status or "") in ("discarded", "rejected"):
            continue
        if _milestone_of(draft) != milestone or (milestone == "CUSTOM" and draft.status in ("approved", "sent")):
            continue
        from_retreat = _written_for(draft)[1] == "retreat" and retreat_dates
        if reminder_is_for(draft, retreat_dates if from_retreat else trip.dates):
            return draft
    return None


# Held while reminders are staged, so the daily sweep and a person pressing the button cannot both add one.
REMINDER_LOCK = "pre-departure-reminders"


def _dates_key(dates: Optional[str]) -> str:
    start = parse_cohort_start_date(dates)
    return start.isoformat() if start else " ".join((dates or "").lower().split())


def _written_for(draft: ActionDraft) -> Tuple[Optional[str], str]:
    """The dates a reminder was written for, and whose dates they were."""
    kept = _kept_facts(draft)
    if "dates" in kept:
        return kept["dates"], kept.get("dates_from") or "retreat"
    # Reminders staged before the dates were kept name them in brackets.
    named = re.search(r"\(([^()\n]*\b20\d\d)\)", draft.content or "")
    return (named[1] if named else None), ("retreat" if re.match(r"\[T-\d+\]", draft.content or "") else "booking")


def reminder_is_for(draft: ActionDraft, dates: Optional[str]) -> bool:
    """False when the reminder was written for other dates than these."""
    written, _ = _written_for(draft)
    return written is None or _dates_key(written) == _dates_key(dates)


def reminder_block_reason(db: Session, draft: ActionDraft, trip: CRMTrip) -> Optional[str]:
    """Why a waiting pre-departure reminder must not go out any more."""
    if (trip.status or "").upper() in INACTIVE_TRIP_STATUSES:
        return f"{trip.client_name}'s booking is now {trip.status.replace('_', ' ').lower()}"
    current = trip.dates
    if _written_for(draft)[1] == "retreat":
        cohort = next((c for c in db.query(SanctuaryCohort) if _slug_matches(trip.sanctuary_slug, c.slug)), None)
        current = cohort.dates if cohort else trip.dates
    if not reminder_is_for(draft, current):
        return f"The dates have changed to {current} since this reminder was written"
    return None


def _slug_matches(trip_slug: Optional[str], cohort_slug: str) -> bool:
    t = (trip_slug or "").strip().lower()
    c = (cohort_slug or "").strip().lower()
    if not t or not c:
        return False
    return t == c


def _extract_missing_items(trip: CRMTrip, client: Optional[CRMClient], today: date, starts_on: Optional[date]) -> List[str]:
    from backend.sidecar.services.crm_ledger import balance_due
    from backend.sidecar.services.guest_profile import PASSPORT_OK_STATUSES, passport_status

    missing: List[str] = []
    sf = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
    if not sf.get("flight_number") and not sf.get("self_arranged"):
        missing.append("Arrival flight number & landing time")

    if client:
        if (client.waiver_status or "PENDING").upper() not in ("SIGNED", "EXEMPT"):
            missing.append("Signed retreat liability & wellness e-waiver")
        if (client.medical_clearance_status or "PENDING_REVIEW").upper() != "CLEARED":
            missing.append("RN medical & dietary clearance confirmation")
        passport = passport_status(client, [trip], today, starts_on)
        if passport == "MISSING":
            missing.append("Passport expiry date")
        elif passport not in PASSPORT_OK_STATUSES:
            missing.append("Passport valid for 6 months after arrival")

    owed = balance_due(trip)
    if owed > 0:
        missing.append(f"Remaining sanctuary balance (${owed:,.2f} {trip.currency or 'USD'})")

    return missing


def run_milestone_sweep(
    db: Session,
    operator: Optional[AdminPrincipal] = None,
    today: Optional[date] = None,
    dry_run: bool = False,
    target_slug: Optional[str] = None,
) -> Dict[str, Any]:
    """One sweep at a time, so two that start together do not both stage the same reminder."""
    from backend.sidecar.services.crm_ledger import serialized

    with serialized(db, REMINDER_LOCK):
        result = _sweep(db, operator, today, dry_run, target_slug)
        db.commit()
    return result


def _sweep(
    db: Session,
    operator: Optional[AdminPrincipal] = None,
    today: Optional[date] = None,
    dry_run: bool = False,
    target_slug: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Sweeps active cohorts against T-60 / T-30 / T-14 / T-7 windows and idempotently
    stages missing-item chaser ActionDrafts for operator review in /portal/drafts.
    """
    from backend.sidecar.services.guest_profile import office_today

    ref_date = today or office_today()
    cohorts = db.query(SanctuaryCohort).all()
    if target_slug:
        wanted = "-".join(target_slug.lower().replace("_", " ").replace("-", " ").split())
        # "Puerto Vallarta" covers each year it runs; the full slug covers one.
        cohorts = [c for c in cohorts if (c.slug or "").lower() == wanted or (c.slug or "").lower().startswith(f"{wanted}-")]

    all_trips = db.query(CRMTrip).all()
    clients_by_id = {c.id: c for c in db.query(CRMClient).all()}
    clients_by_email = {(c.email or "").lower(): c for c in clients_by_id.values() if c.email}

    existing_chasers = (
        db.query(ActionDraft)
        .filter(ActionDraft.type == "pre_departure_chaser")
        .all()
    )

    matched_cohorts: List[Dict[str, Any]] = []
    staged_drafts: List[Dict[str, Any]] = []
    skipped_duplicates = 0

    for cohort in cohorts:
        if (cohort.status or "").upper() in (
            "ARCHIVED",
            "CANCELLED",
            "POSTPONED",
            "POSTPONED_FORCE_MAJEURE",
            "COMPLETED",
            "CLOSED",
        ):
            continue
        start_dt = parse_cohort_start_date(cohort.dates)
        if not start_dt:
            continue
        days_until = (start_dt - ref_date).days
        milestone = resolve_milestone_for_days(days_until)
        if not milestone:
            continue

        cohort_trips = [
            t for t in all_trips
            if _slug_matches(t.sanctuary_slug, cohort.slug)
            and takes_reminders(t)
        ]

        cohort_staged = 0
        for trip in cohort_trips:
            client = clients_by_id.get(trip.client_id) or clients_by_email.get((trip.client_email or "").lower())
            missing = _extract_missing_items(trip, client, ref_date, start_dt)
            if not missing:
                continue

            marker = f"[{milestone}]"
            if existing_reminder(existing_chasers, trip, milestone, cohort.dates):
                skipped_duplicates += 1
                continue

            guest_display_name = (trip.client_name or "").strip() or (client.full_name if client else "Retreat Guest")
            raw_recipient_email = (trip.client_email or "").strip() or ((client.email or "").strip() if client else "")
            recipient_email = raw_recipient_email.lower() if raw_recipient_email else None

            bullet_lines = "\n".join(f"• {item}" for item in missing)
            draft_body = (
                f"{marker} Pre-Departure Readiness Reminder — {cohort.title} ({cohort.dates})\n\n"
                f"Dear {guest_display_name},\n\n"
                f"We are just {days_until} days away from welcoming you to {cohort.title}!\n"
                f"To make your arrival and private airport transfer seamless, please complete the following remaining items:\n"
                f"{bullet_lines}\n\n"
                f"You can submit your flight details, sign your e-waiver, and upload your travel documents directly in your KAI Guest Companion ({guest_portal_link(trip)}), or simply reply to this email.\n\n"
                f"Warmly,\n"
                f"Kareena Islam & Armaan | KAI Wellness Retreats & Grand Travel & Cruise"
            )

            entry = {
                "cohort_slug": cohort.slug,
                "milestone": milestone,
                "days_until": days_until,
                "trip_id": trip.id,
                "guest_name": guest_display_name,
                "recipient_email": recipient_email,
                "missing_items": missing,
            }

            if not dry_run:
                draft = ActionDraft(
                    type="pre_departure_chaser",
                    guest_name=guest_display_name,
                    recipient_email=recipient_email,
                    target_entity_type="crm_trips",
                    target_entity_id=str(trip.id),
                    content=draft_body,
                    staged_patch_json=letter_dates(cohort.dates, "retreat", milestone),
                    status="pending_review",
                )
                db.add(draft)
                existing_chasers.append(draft)
                cohort_staged += 1

            staged_drafts.append(entry)

        matched_cohorts.append({
            "slug": cohort.slug,
            "title": cohort.title,
            "dates": cohort.dates,
            "start_date": start_dt.isoformat(),
            "days_until": days_until,
            "milestone": milestone,
            "active_guests": len(cohort_trips),
            "staged_count": cohort_staged if not dry_run else len([s for s in staged_drafts if s["cohort_slug"] == cohort.slug]),
        })

    if not dry_run and staged_drafts:
        if operator:
            record_audit(
                db,
                operator,
                "MILESTONE_SWEEP_STAGED",
                "action_drafts",
                f"sweep-{ref_date.isoformat()}",
                {
                    "date": ref_date.isoformat(),
                    "staged_count": len(staged_drafts),
                    "skipped_duplicates": skipped_duplicates,
                    "cohorts": [m["slug"] for m in matched_cohorts],
                },
                commit=False,
            )

    logger.info(
        f"[Milestone Sweep] date={ref_date.isoformat()} cohorts_matched={len(matched_cohorts)} "
        f"staged={len(staged_drafts)} skipped_duplicates={skipped_duplicates} dry_run={dry_run}"
    )
    return {
        "success": True,
        "date": ref_date.isoformat(),
        "dry_run": dry_run,
        "matched_cohorts": matched_cohorts,
        "staged_count": len(staged_drafts),
        "skipped_duplicates": skipped_duplicates,
        "staged_drafts": staged_drafts,
    }
