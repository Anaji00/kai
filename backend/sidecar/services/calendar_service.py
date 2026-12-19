import logging
import re
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone, timedelta
from sqlalchemy.orm import Session
from backend.sidecar.models import CalendarEvent

logger = logging.getLogger("kai_calendar_service")

STATIC_COHORTS = [
    {
        "id": "cohort_pv_2027",
        "title": "Puerto Vallarta Oceanfront Somatic Restoration (Marival Armony)",
        "sanctuary_slug": "puerto-vallarta-2027",
        "category": "COHORT",
        "start_time": "2027-01-28T15:00:00Z",
        "end_time": "2027-01-31T11:00:00Z",
        "location": "Marival Armony Luxury Resort & Suites, Punta de Mita, Puerto Vallarta",
        "notes": "14 guests max. Flagship KAI Wellness Sanctuary cohort hosted via Grand Travel & Cruise."
    },
    {
        "id": "cohort_nosara_2027",
        "title": "Nosara Canopy & Ocean Somatic Alignment",
        "sanctuary_slug": "nosara",
        "category": "COHORT",
        "start_time": "2027-02-18T14:00:00Z",
        "end_time": "2027-02-24T11:00:00Z",
        "location": "Playa Guiones & Sacred Jungle Canopy, Nosara, Costa Rica",
        "notes": "14 guests max. Private villa buyout with Grand Travel & Cruise VIP tarmac transfer."
    },
    {
        "id": "cohort_amalfi_2027",
        "title": "Amalfi Cliffside Stillness & Coastal Restoration",
        "sanctuary_slug": "amalfi",
        "category": "COHORT",
        "start_time": "2027-05-12T15:00:00Z",
        "end_time": "2027-05-18T10:00:00Z",
        "location": "Ravello & Positano Coastline, Italy",
        "notes": "12 guests max. Historic clifftop villa, Mediterranean botanical apothecary."
    },
    {
        "id": "cohort_bali_2027",
        "title": "Bali Sacred Water & Cellular Healing Sanctuary",
        "sanctuary_slug": "bali",
        "category": "COHORT",
        "start_time": "2027-09-08T14:00:00Z",
        "end_time": "2027-09-14T11:00:00Z",
        "location": "Ubud & Sidemen Valley, Bali",
        "notes": "14 guests max. Tirta Empul purification & rainforest sound temple."
    },
    {
        "id": "cohort_riviera_2026",
        "title": "Riviera Maya Sacred Cenote & Somatic Grounding",
        "sanctuary_slug": "riviera-maya",
        "category": "COHORT",
        "start_time": "2026-11-05T15:00:00Z",
        "end_time": "2026-11-11T11:00:00Z",
        "location": "Mayan Jungle & Private Cenote, Mexico",
        "notes": "12 guests max. Ancestral copal ceremony & acoustic water healing."
    }
]


_FLIGHT_FORMATS_WITH_YEAR = (
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %I:%M %p",
    "%b %d, %Y %I:%M %p",
    "%B %d, %Y %I:%M %p",
    "%b %d %Y %I:%M %p",
    "%m/%d/%Y %H:%M",
    "%m/%d/%Y %I:%M %p",
)
_FLIGHT_FORMATS_NO_YEAR = (
    "%b %d, %I:%M %p",
    "%B %d, %I:%M %p",
    "%b %d %I:%M %p",
    "%B %d %I:%M %p",
)


def _parse_flight_time(value: Any, fallback_year: Optional[int] = None) -> Optional[datetime]:
    """Parses a guest-entered flight time; returns None (never now()) when unparseable."""
    if isinstance(value, datetime):
        return value
    text = " ".join(str(value or "").split())
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    for fmt in _FLIGHT_FORMATS_WITH_YEAR:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    if fallback_year:
        for fmt in _FLIGHT_FORMATS_NO_YEAR:
            try:
                return datetime.strptime(f"{fallback_year} {text}", f"%Y {fmt}")
            except ValueError:
                continue
    return None


def get_all_calendar_events(
    db: Session,
    sanctuary_slug: Optional[str] = None,
    category: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Synthesizes live calendar events from real SanctuaryCohort records, scheduled
    CalendarEvent entries, and active CRMTrip flight arrivals.
    """
    from backend.models import SanctuaryCohort
    from backend.sidecar.models import CRMTrip
    from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES, parse_cohort_start_date

    events: List[Dict[str, Any]] = []
    cohort_years: Dict[str, int] = {}

    # 1. Load live cohorts from DB (fall back to STATIC_COHORTS only if DB table is empty)
    db_cohorts = db.query(SanctuaryCohort).all()
    if db_cohorts:
        for c in db_cohorts:
            start_d = parse_cohort_start_date(c.dates)
            if not start_d:
                continue
            cohort_years[(c.slug or "").lower()] = start_d.year
            nights_match = re.search(r"(\d+)\s*Night", c.duration or "", re.IGNORECASE)
            nights = int(nights_match.group(1)) if nights_match else 6
            start_iso = f"{start_d.isoformat()}T15:00:00Z"
            end_iso = f"{(start_d + timedelta(days=nights)).isoformat()}T11:00:00Z"
            place = ", ".join(p for p in (c.resort_name or c.destination, c.country) if p)
            events.append({
                "id": f"cohort_{c.id}",
                "title": c.title,
                "sanctuary_slug": c.slug,
                "category": "COHORT",
                "start_time": start_iso,
                "end_time": end_iso,
                "location": place or "KAI Sanctuary",
                "notes": f"{c.capacity_limit} guests max. {c.resort_name or ''}".strip(),
            })
    else:
        events.extend(STATIC_COHORTS)

    # 2. Fetch DB custom calendar events (consultations, blocks, calls)
    query = db.query(CalendarEvent)
    if sanctuary_slug and sanctuary_slug != "ALL":
        query = query.filter(CalendarEvent.sanctuary_slug == sanctuary_slug)
    if category and category != "ALL":
        query = query.filter(CalendarEvent.category == category)

    for e in query.all():
        events.append({
            "id": e.id,
            "title": e.title,
            "sanctuary_slug": e.sanctuary_slug,
            "category": e.category,
            "start_time": e.start_time.isoformat() if hasattr(e.start_time, "isoformat") else str(e.start_time),
            "end_time": e.end_time.isoformat() if hasattr(e.end_time, "isoformat") else str(e.end_time),
            "guest_name": e.guest_name,
            "location": e.location,
            "notes": e.notes,
            "intake_id": e.intake_id,
        })

    # 3. Synthesize live flight arrival events from booked CRMTrips with flight details
    trip_query = db.query(CRMTrip)
    if sanctuary_slug and sanctuary_slug != "ALL":
        trip_query = trip_query.filter(CRMTrip.sanctuary_slug == sanctuary_slug)
    for t in trip_query.all():
        if (t.status or "").upper() in INACTIVE_TRIP_STATUSES:
            continue
        sf = t.smart_flight if isinstance(t.smart_flight, dict) else None
        if sf and (sf.get("flight_number") or sf.get("airline")):
            arr_time = sf.get("arrival_time") or sf.get("departure_time")
            parsed = _parse_flight_time(arr_time, cohort_years.get((t.sanctuary_slug or "").lower()))
            if not parsed:
                continue
            start_iso = parsed.isoformat()
            events.append({
                "id": f"flight_{t.id}",
                "title": f"Flight Arrival: {t.client_name} ({sf.get('airline', '')} {sf.get('flight_number', '')})".strip(),
                "sanctuary_slug": t.sanctuary_slug,
                "category": "FLIGHT_ARRIVAL",
                "start_time": start_iso,
                "end_time": start_iso,
                "guest_name": t.client_name,
                "location": sf.get("arrival_airport") or "Destination Airport",
                "notes": f"Route: {sf.get('origin_airport', 'Origin')} -> {sf.get('arrival_airport', 'Arrival')}. Room: {t.room_tier or 'TBD'}.",
            })

    # Filter synthesized events by sanctuary & category if requested
    if sanctuary_slug and sanctuary_slug != "ALL":
        events = [ev for ev in events if ev.get("sanctuary_slug") == sanctuary_slug]
    if category and category != "ALL":
        events = [ev for ev in events if ev.get("category") == category]

    events.sort(key=lambda x: str(x.get("start_time") or ""))
    return events


def create_calendar_event(
    db: Session,
    title: str,
    category: str,
    start_time: datetime,
    end_time: datetime,
    sanctuary_slug: Optional[str] = None,
    guest_name: Optional[str] = None,
    location: Optional[str] = None,
    notes: Optional[str] = None,
    intake_id: Optional[str] = None
) -> CalendarEvent:
    event = CalendarEvent(
        title=title,
        sanctuary_slug=sanctuary_slug,
        category=category,
        start_time=start_time,
        end_time=end_time,
        guest_name=guest_name,
        location=location,
        notes=notes,
        intake_id=intake_id
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    logger.info(f"Created calendar event: '{title}' ({category})")
    return event


def _escape_ical_text(value: Optional[str]) -> str:
    """RFC 5545 text escaping: prevents CRLF property injection and escapes backslash, comma, semicolon, newline."""
    raw = str(value or "")
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    raw = raw.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")
    return raw


def _sanitize_ical_uid(value: Optional[str]) -> str:
    raw = str(value or "event")
    return "".join(ch for ch in raw if ch.isalnum() or ch in ("-", "_", ".")) or "event"


def generate_ical_feed(events: List[Dict[str, Any]]) -> str:
    """
    Generates an RFC 5545 compliant iCalendar (.ics) feed string.
    """
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//KAI Wellness Retreats//Founder Calendar 1.0//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:KAI Sanctuary Studio Calendar",
        "X-WR-TIMEZONE:UTC",
    ]

    for e in events:
        start_dt = datetime.fromisoformat(e["start_time"].replace("Z", "+00:00")) if isinstance(e["start_time"], str) else e["start_time"]
        end_dt = datetime.fromisoformat(e["end_time"].replace("Z", "+00:00")) if isinstance(e["end_time"], str) else e["end_time"]
        if start_dt.tzinfo is not None:
            start_dt = start_dt.astimezone(timezone.utc)
        if end_dt.tzinfo is not None:
            end_dt = end_dt.astimezone(timezone.utc)

        dtstart = start_dt.strftime("%Y%m%dT%H%M%SZ")
        dtend = end_dt.strftime("%Y%m%dT%H%M%SZ")
        uid = _sanitize_ical_uid(e.get("id", "event"))
        summary = _escape_ical_text(e.get("title", "KAI Sanctuary Event"))
        description = _escape_ical_text(e.get("notes", ""))
        location = _escape_ical_text(e.get("location", ""))
        category = _escape_ical_text(e.get("category", "RETREAT"))

        lines.extend([
            "BEGIN:VEVENT",
            f"UID:{uid}@kaiwellnessretreats.com",
            f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
            f"DTSTART:{dtstart}",
            f"DTEND:{dtend}",
            f"SUMMARY:{summary}",
            f"DESCRIPTION:{description}",
            f"LOCATION:{location}",
            f"CATEGORIES:{category}",
            "STATUS:CONFIRMED",
            "END:VEVENT"
        ])

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)
