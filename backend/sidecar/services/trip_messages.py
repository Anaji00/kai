"""
The messages staff can write about a booking from the guest drawer and the guest table.

Every sentence here goes to a real guest, so a letter only says what the CRM knows. What is missing is asked for.
"""
from dataclasses import dataclass
from typing import Any, Dict, Optional

from backend.config import settings
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.guest_links import is_placeholder_email

GUEST = "guest"
AIR_DESK = "air_desk"

DRAFT_TYPES = {
    "draft_welcome": "guest_email_confirmation",
    "draft_packing_guide": "packing_dossier",
    "draft_flight_coordination": "flight_delay_chauffeur_update",
    "draft_post_retreat_arc": "post_retreat_integration",
}

SIGN_OFF = "Warmly,\nKareena and Armaan\nKAI Wellness Retreats"


@dataclass(frozen=True)
class TripMessage:
    draft_type: str
    audience: str
    subject: str
    body: str


def _greeting_name(full_name: Optional[str]) -> str:
    """The first name. The whole name when it starts with a title, so nobody reads "Dear Dr."."""
    words = (full_name or "").split()
    if not words:
        return "guest"
    return full_name.strip() if words[0].endswith(".") else words[0]


def _flight(trip: CRMTrip) -> str:
    flight = trip.smart_flight if isinstance(trip.smart_flight, dict) else {}
    booked = " ".join(str(flight[key]).strip() for key in ("airline", "flight_number") if flight.get(key))
    if booked and flight.get("arrival_time"):
        return f"{booked}, arriving {flight['arrival_time']}"
    return booked


def compose_trip_message(action_type: str, trip: CRMTrip) -> TripMessage:
    """Raises KeyError for an unknown action."""
    draft_type = DRAFT_TYPES[action_type]
    retreat = trip.title
    when = f" ({trip.dates})" if trip.dates else ""
    dear = f"Dear {_greeting_name(trip.client_name)},"
    flight = _flight(trip)

    if action_type == "draft_flight_coordination":
        room = trip.room_tier or "not chosen yet"
        body = (
            f"Guest: {trip.client_name}\n"
            f"Retreat: {retreat}{when}\n"
            f"Room: {room}\n"
            f"Flight on file: {flight or 'none yet'}\n\n"
            "Please confirm the flight times and the airport pickup for this guest, and tell us if anything is missing."
        )
        return TripMessage(draft_type, AIR_DESK, f"Flight and airport pickup for {trip.client_name}", body)

    if action_type == "draft_welcome":
        subject = f"Welcome to {retreat}"
        details = [
            f"Dates: {trip.dates or 'we will confirm these with you'}",
            f"Room: {trip.room_tier or 'we will confirm this with you'}",
            f"Flight: {flight or 'we do not have your flight yet'}",
        ]
        page = f"{settings.PUBLIC_SITE_URL.rstrip('/')}/my-retreat?ref={trip.crm_trip_id}"
        body = (
            f"{dear}\n\n"
            f"We are looking forward to welcoming you to {retreat}. This is what we have on file for you:\n\n"
            + "\n".join(f"- {line}" for line in details)
            + f"\n\nYour retreat page is here: {page}\n\n"
            "If something has changed, or if you have an allergy or dietary need you have not told us about, "
            f"just reply to this message.\n\n{SIGN_OFF}"
        )
    elif action_type == "draft_packing_guide":
        subject = f"What to pack for {retreat}"
        body = (
            f"{dear}\n\n"
            f"Here is a short packing list for {retreat}{when}:\n\n"
            "- Two or three comfortable outfits for yoga and movement\n"
            "- Swimwear, a sun hat and reef-safe sunscreen\n"
            "- A light layer for the evenings\n"
            "- Sandals, and shoes you can walk in\n"
            "- Any medication you take, in its original packaging\n"
            "- Your passport, valid for at least six months after the retreat\n\n"
            f"If you have a question about anything on the list, just reply to this message.\n\n{SIGN_OFF}"
        )
    else:
        subject = f"How are you after {retreat}?"
        body = (
            f"{dear}\n\n"
            f"Thank you for joining us at {retreat}. We would love to hear how you have been since you got home: "
            "how you are sleeping, and whether anything from the retreat has stayed with you.\n\n"
            f"Just reply to this message whenever it suits you.\n\n{SIGN_OFF}"
        )
    return TripMessage(draft_type, GUEST, subject, body)


def whatsapp_number(client: Optional[CRMClient]) -> Optional[str]:
    """The guest's number with its country code, or None without a usable one. Ten bare digits are read as a US number."""
    digits = "".join(ch for ch in ((client.phone if client else None) or "") if ch.isdigit())
    if not 10 <= len(digits) <= 15:
        return None
    return f"+1{digits}" if len(digits) == 10 else f"+{digits}"


def guest_email(trip: CRMTrip) -> Optional[str]:
    address = (trip.client_email or "").strip()
    return address if address and not is_placeholder_email(address) else None


def draft_fields(message: TripMessage, trip: CRMTrip, client: Optional[CRMClient], channel: str) -> Dict[str, Any]:
    """The review-queue draft for a message. An email carries its subject as the first line."""
    if channel == "whatsapp":
        return {"type": "whatsapp_reply", "content": message.body, "recipient_phone": whatsapp_number(client), "recipient_email": guest_email(trip)}
    if message.audience == AIR_DESK:
        return {"type": message.draft_type, "content": message.body, "recipient_email": trip.client_email}
    return {"type": message.draft_type, "content": f"Subject: {message.subject}\n\n{message.body}", "recipient_email": trip.client_email}
