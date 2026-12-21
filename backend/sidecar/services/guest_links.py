"""Links that guests open from a message."""
from backend.config import settings
from backend.sidecar.models import CRMTrip


def guest_portal_link(trip: CRMTrip) -> str:
    """Full link to a guest's retreat page. Stored links are site-relative, and an email has no site to be relative to."""
    path = trip.proposal_url or f"/my-retreat?ref={trip.crm_trip_id}"
    if path.startswith(("https://", "http://")):
        return path
    return f"{settings.PUBLIC_SITE_URL.rstrip('/')}/{path.lstrip('/')}"
