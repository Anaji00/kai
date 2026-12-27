"""Roommate and travel-companion links. A link is kept on both trips and both guest profiles, so all four change together."""
from typing import Optional

from sqlalchemy.orm import Session

from backend.sidecar.models import CRMClient, CRMTrip


def _forget(client: Optional[CRMClient], other_id: str) -> None:
    if client and client.companion_id == other_id:
        client.companion_id = None
        client.companion_name = None


def unlink_companion(db: Session, trip: CRMTrip, keep_trip_id: Optional[str] = None) -> None:
    """
    Ends this trip's roommate link on both sides, except a link to `keep_trip_id`. The profiles stay linked while
    the same two people still share another trip.
    """
    db.flush()
    own_refs = {trip.id, trip.crm_trip_id}
    linked = CRMTrip.companion_trip_id.in_(own_refs)
    if trip.companion_trip_id:
        linked = linked | (CRMTrip.id == trip.companion_trip_id) | (CRMTrip.crm_trip_id == trip.companion_trip_id)
    for partner in db.query(CRMTrip).filter(linked, CRMTrip.id != trip.id).all():
        if partner.id == keep_trip_id:
            continue
        if partner.companion_trip_id in own_refs:
            partner.companion_trip_id = None
        if trip.companion_trip_id in (partner.id, partner.crm_trip_id):
            trip.companion_trip_id = None
        db.flush()
        theirs = db.query(CRMTrip.id).filter(CRMTrip.client_id == partner.client_id)
        if not db.query(CRMTrip.id).filter(CRMTrip.client_id == trip.client_id, CRMTrip.companion_trip_id.in_(theirs)).first():
            _forget(db.get(CRMClient, trip.client_id), partner.client_id)
            _forget(db.get(CRMClient, partner.client_id), trip.client_id)
    if trip.companion_trip_id and trip.companion_trip_id != keep_trip_id:
        trip.companion_trip_id = None  # its partner no longer exists
