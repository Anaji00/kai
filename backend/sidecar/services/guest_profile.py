"""
Facts the CRM shows about a guest that are worked out from their record, not stored on it:
passport standing, upcoming birthday, and the contact and travel history on the profile card.

Dates are calendar days at the office, so an item due today is not overdue on an evening when UTC has moved on.
"""
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo
import re

from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.crm_ledger import CANCELLED_STATUSES
from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES, MONTH_MAP, parse_cohort_start_date

OFFICE_TIMEZONE = "America/Chicago"
PASSPORT_MIN_VALIDITY_DAYS = 180
PASSPORT_RENEWAL_NOTICE_DAYS = 200

GUEST_CONTACT_CATEGORIES = frozenset({"CALL", "WHATSAPP", "EMAIL", "SMS", "MEETING"})
_NOT_TRAVELLING = INACTIVE_TRIP_STATUSES - {"COMPLETED"}


# ──── Dates ────

def office_today() -> date:
    return datetime.now(ZoneInfo(OFFICE_TIMEZONE)).date()


def parse_date(raw: Any) -> Optional[date]:
    """Reads the date formats staff and guests type: 2030-05-01, 05/01/2030 (US order), May 1, 2030."""
    text = str(raw or "").strip()
    if not text:
        return None
    iso = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    us = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if iso:
        parts = (int(iso[1]), int(iso[2]), int(iso[3]))
    elif us:
        parts = (int(us[3]), int(us[1]), int(us[2]))
    else:
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
        return None
    try:
        return date(*parts)
    except ValueError:
        return None


def parse_trip_window(dates_text: Optional[str]) -> Tuple[Optional[date], Optional[date]]:
    """First and last day of a trip from its dates text. The last day equals the first when only one is given."""
    start = parse_cohort_start_date(dates_text)
    if not start:
        return None, None
    text = str(dates_text)

    iso_days = [d for d in map(parse_date, re.findall(r"\d{4}-\d{1,2}-\d{1,2}", text)) if d]
    if iso_days:
        return start, max(start, iso_days[1]) if len(iso_days) >= 2 else start

    # "Jan 28–31, 2027", "May 28 – Jun 2, 2027" or "Dec 28 – Jan 2, 2027"
    span = re.search(r"\d{1,2}(?:st|nd|rd|th)?(?:,?\s*\d{4})?\s*(?:–|—|-|to)\s*(?:([A-Za-z]{3,9})\.?\s+)?(\d{1,2})(?!\d)", text)
    if span:
        month = MONTH_MAP.get((span[1] or "").lower(), start.month)
        try:
            end = date(start.year + (month < start.month), month, int(span[2]))
        except ValueError:
            return start, start
        return start, max(start, end)
    return start, start


def next_birthday(date_of_birth: Any, today: date) -> Optional[date]:
    born = parse_date(date_of_birth)
    if not born:
        return None
    for year in (today.year, today.year + 1):
        try:
            birthday = born.replace(year=year)
        except ValueError:  # Feb 29 in a common year
            birthday = date(year, 3, 1)
        if birthday >= today:
            return birthday
    return None


# ──── Passport ────

def upcoming_trip_start(trips: Iterable[CRMTrip], today: date) -> Optional[date]:
    starts = [
        parse_cohort_start_date(t.dates) for t in trips
        if (t.status or "").upper() not in INACTIVE_TRIP_STATUSES
    ]
    return min((s for s in starts if s and s >= today), default=None)


def passport_status(
    client: Optional[CRMClient], trips: Iterable[CRMTrip], today: Optional[date] = None, starts_on: Optional[date] = None
) -> str:
    """
    MISSING, REJECTED, EXPIRED, TOO_SHORT, EXPIRING or VALID.

    Worked out from the expiry date and the next trip. `passport_valid_6mo` alone cannot say "valid": it is true
    by default for guests who never gave a passport. It can say "no", when staff turned a document down.
    `starts_on` is the retreat's own first day, for a booking whose dates are not set yet.
    """
    if client is None:
        return "MISSING"
    today = today or office_today()
    expiry = parse_date(client.passport_expiry)
    if expiry is None:
        return "MISSING" if client.passport_valid_6mo else "REJECTED"
    if expiry < today:
        return "EXPIRED"
    needed_from = upcoming_trip_start(trips, today) or max(starts_on or today, today)
    if (expiry - needed_from).days < PASSPORT_MIN_VALIDITY_DAYS:
        return "TOO_SHORT"
    if not client.passport_valid_6mo:
        return "REJECTED"
    if (expiry - today).days <= PASSPORT_RENEWAL_NOTICE_DAYS:
        return "EXPIRING"
    return "VALID"


PASSPORT_OK_STATUSES = frozenset({"VALID", "EXPIRING"})


def refresh_passport_validity(client: CRMClient, trips: Iterable[CRMTrip], today: Optional[date] = None) -> None:
    """Resets the stored six-month flag after the expiry date changes, so an old "no" does not outlive a renewal."""
    if parse_date(client.passport_expiry) is None:
        return
    client.passport_valid_6mo = True
    client.passport_valid_6mo = passport_status(client, trips, today) in PASSPORT_OK_STATUSES


# ──── History ────

def _category(event: Dict[str, Any]) -> str:
    return str(event.get("category") or event.get("type") or "").upper()


def _reached_guest(event: Any) -> bool:
    """A call or message with the guest. Approving a letter while live email is off sends nothing."""
    return (
        isinstance(event, dict)
        and bool(event.get("timestamp"))
        and _category(event) in GUEST_CONTACT_CATEGORIES
        and str(event.get("provider") or "").upper() != "SIMULATED"
    )



_ACTIVITY_LOG_LIMIT = 100


def trim_activity_log(log: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Keeps the newest 100 entries of a newest-first log, plus every older one that staff typed.
    Automatic entries carry a `direction`; a note someone wrote about a guest is never dropped to make room for them.
    """
    kept = log[:_ACTIVITY_LOG_LIMIT]
    return kept + [ev for ev in log[_ACTIVITY_LOG_LIMIT:] if ev.get("operator_name") and not ev.get("direction")]


def merge_activity(client: CRMClient, trips: Iterable[CRMTrip]) -> List[Dict[str, Any]]:
    """
    One newest-first timeline from the guest's log and their trips' milestones.
    A logged note is also written to the latest trip, with the same timestamp and title, so that copy is left out.
    """
    log = [ev for ev in (client.activity_log or []) if isinstance(ev, dict)]
    logged = {(str(ev.get("timestamp")), ev.get("summary")) for ev in log}
    # Sent drafts and document checks are stored with `type` and `notes`.
    merged = [
        {**ev, "category": _category(ev) or "NOTE", "details": ev.get("details") or ev.get("notes") or ""}
        for ev in log
    ]
    for trip in trips:
        for index, ev in enumerate(trip.activity_timeline or []):
            if not isinstance(ev, dict) or (str(ev.get("timestamp")), ev.get("title")) in logged:
                continue
            merged.append({
                "id": f"trip_{trip.id}_{index}",
                "category": ev.get("event") or "SYSTEM_EVENT",
                "summary": ev.get("title") or "Trip milestone",
                "details": ev.get("notes") or "",
                "operator_name": ev.get("operator") or "System",
                "timestamp": str(ev.get("timestamp") or (trip.created_at.isoformat() if trip.created_at else "")),
                "trip_title": trip.title,
                "trip_id": trip.id,
            })
    merged.sort(key=lambda ev: str(ev.get("timestamp") or ""), reverse=True)
    return merged


def guest_history(client: CRMClient, trips: Iterable[CRMTrip], today: Optional[date] = None) -> Dict[str, Optional[str]]:
    """The dates an advisor checks before calling: last contact, last and next trip, guest since."""
    today = today or office_today()
    contacts = [str(ev["timestamp"]) for ev in (client.activity_log or []) if _reached_guest(ev)]
    travelled: List[date] = []
    upcoming: List[date] = []
    for trip in trips:
        if (trip.status or "").upper() in _NOT_TRAVELLING | CANCELLED_STATUSES:
            continue
        start, end = parse_trip_window(trip.dates)
        if end and end < today:
            travelled.append(end)
        elif start:
            upcoming.append(start)
    return {
        "last_contacted_at": max(contacts, default=None),
        "last_travelled_on": max(travelled).isoformat() if travelled else None,
        "next_trip_on": min(upcoming).isoformat() if upcoming else None,
        "guest_since": client.created_at.date().isoformat() if client.created_at else None,
    }


def days_until(target: Optional[date], today: date) -> Optional[int]:
    return (target - today) // timedelta(days=1) if target else None
