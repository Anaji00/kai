"""
What a booking still needs, in everyday words: for staff, and for the letter that asks the guest.

A guest is only asked for what a guest can give. Medical clearance is the nurse's job, so it never appears in a letter.
"""
from dataclasses import dataclass
from datetime import date
from typing import List, Optional

from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.crm_ledger import balance_due
from backend.sidecar.services.guest_links import guest_portal_link
from backend.sidecar.services.guest_profile import PASSPORT_OK_STATUSES, parse_trip_window, passport_status
from backend.sidecar.services.task_templates import final_payment_date
from backend.sidecar.services.trip_messages import GUEST, SIGN_OFF, TripMessage, _greeting_name

SIGNED = ("SIGNED", "EXEMPT")


@dataclass(frozen=True)
class MissingItem:
    key: str
    staff: str
    guest: Optional[str]  # how the letter asks for it, or None when only staff can settle it


def trip_window(trip: CRMTrip, cohort: Optional[SanctuaryCohort]):
    """The booking's own days, or the retreat's while the booking has none."""
    window = parse_trip_window(trip.dates)
    return window if window[0] or not cohort else parse_trip_window(cohort.dates)


def long_day(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def has_flight(trip: CRMTrip) -> bool:
    flight = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
    return any(flight.get(key) for key in ("flight_number", "airline", "confirmation", "pnr", "self_arranged"))


def missing_items(
    trip: CRMTrip, client: Optional[CRMClient], cohort: Optional[SanctuaryCohort], today: date
) -> List[MissingItem]:
    start, _ = trip_window(trip, cohort)
    items: List[MissingItem] = []
    owed = balance_due(trip)
    if owed > 0:
        due = final_payment_date(start, cohort)
        by = f", due {long_day(due)}" if due and due >= today else ", which is now due" if due else ""
        items.append(MissingItem("balance", f"${owed:,.2f} still to pay", f"The remaining balance of ${owed:,.2f}{by}"))
    if start and start < today:
        return items  # the retreat has begun; only money can still be missing
    if not has_flight(trip):
        items.append(MissingItem("flight", "flight", "Your flight number and arrival time"))
    if (getattr(client, "waiver_status", None) or "PENDING").upper() not in SIGNED:
        items.append(MissingItem("waiver", "signed waiver", "Your signed waiver"))
    passport = passport_status(client, [trip], today, start)
    if passport not in PASSPORT_OK_STATUSES:
        if passport == "MISSING":
            items.append(MissingItem("passport", "passport date", "Your passport's expiry date"))
        else:
            items.append(MissingItem(
                "passport", "valid passport", "A passport that is valid for at least six months after you arrive"
            ))
    if not (getattr(client, "dietary_requirements", None) or "").strip():
        items.append(MissingItem("diet", "food and allergies", "Any allergies or foods you avoid, or a note that there are none"))
    if (getattr(client, "medical_clearance_status", None) or "PENDING_REVIEW").upper() != "CLEARED":
        items.append(MissingItem("medical", "health form to review", None))
    return items


def listed(words: List[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}" if words else ""


def missing_items_letter(trip: CRMTrip, items: List[MissingItem], days_until: Optional[int] = None) -> TripMessage:
    """The letter that asks a guest for everything at once. Items a guest cannot give must be left out before."""
    wanted = "\n".join(f"- {item.guest}" for item in items if item.guest)
    if days_until is not None and days_until > 1:
        opening = f"{trip.title} is {days_until} days away, and we are looking forward to seeing you."
    elif days_until is not None and days_until < 0:
        opening = f"Thank you for joining us at {trip.title}."
    else:
        opening = f"We are getting ready for {trip.title} and are looking forward to seeing you."
    body = (
        f"Dear {_greeting_name(trip.client_name)},\n\n{opening} There is only this left to settle:\n\n{wanted}\n\n"
        f"You can reply to this email with the details, or add them on your retreat page: {guest_portal_link(trip)}\n\n"
        f"If you have already sent this, thank you, and please ignore this note.\n\n{SIGN_OFF}"
    )
    return TripMessage("pre_departure_chaser", GUEST, f"A few details for {trip.title}", body)


