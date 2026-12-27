"""Where a guest can be reached: links they open from a message, and whether an address on file is real."""
from typing import Optional

from backend.config import settings
from backend.sidecar.models import CRMTrip


def guest_portal_link(trip: CRMTrip) -> str:
    """Full link to a guest's retreat page. Stored links are site-relative, and an email has no site to be relative to."""
    path = trip.proposal_url or f"/my-retreat?ref={trip.crm_trip_id}"
    if path.startswith(("https://", "http://")):
        return path
    return f"{settings.PUBLIC_SITE_URL.rstrip('/')}/{path.lstrip('/')}"


PLACEHOLDER_EMAIL_DOMAINS = ("@kai-guest.com", "@vip.kai", "@example.com")


def is_placeholder_email(email: Optional[str]) -> bool:
    """
    True for an address the CRM made up because an email is required and none was given.
    KAI receives no mail at these domains, so a letter sent there would reach nobody, or a stranger.
    """
    return (email or "").strip().lower().endswith(PLACEHOLDER_EMAIL_DOMAINS)
