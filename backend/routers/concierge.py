import re
from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.models import FlightConciergeRequest, ActionDraft
from backend.schemas import FlightRequestCreate, FlightRequestResponse
from backend.services.email_service import send_flight_request_alert
from backend.dependencies.auth import get_current_admin

router = APIRouter(prefix="/concierge", tags=["Grand Travel & Cruise Flight Desk"])


def _clean_text(val: str | None) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


@router.post("/flight-request", response_model=FlightRequestResponse, status_code=201)
def submit_flight_request(data: FlightRequestCreate, db: Session = Depends(get_db)):
    """
    Submits a VIP flight and transfer coordination request to Grand Travel & Cruise.
    Leverages Funjet 500 Club volume to negotiate preferred group air and VIP arrivals.
    """
    clean_ref = _clean_text(data.bookingReference).upper() or None
    clean_guest_name = _clean_text(data.guestName) or "Valued Guest"
    clean_email = str(data.email).strip().lower()
    clean_phone = _clean_text(data.phone) or None
    clean_airport = _clean_text(data.departureAirport).upper()
    clean_cabin = _clean_text(data.cabinClass) or "Business"
    clean_airline = _clean_text(data.preferredAirline) or None
    clean_special = _clean_text(data.specialRequests) or None

    flight_req = FlightConciergeRequest(
        booking_reference=clean_ref,
        guest_name=clean_guest_name,
        email=clean_email,
        phone=clean_phone,
        retreat_id=data.retreatId,
        departure_airport=clean_airport,
        cabin_class=clean_cabin,
        preferred_airline=clean_airline,
        travel_dates_flexible=data.travelDatesFlexible,
        special_requests=clean_special,
        status="inquiry_received"
    )
    db.add(flight_req)
    db.commit()
    db.refresh(flight_req)

    # Mirror into Sidecar Staging Intakes & Stage Grand Travel alert
    try:
        from backend.sidecar.models import StagingIntake
        from backend.sidecar.services.messaging import stage_operational_alert
        from backend.config import settings

        flight_dict = {
            "departure_airport": clean_airport,
            "cabin_class": clean_cabin,
            "preferred_airline": clean_airline,
            "travel_dates_flexible": data.travelDatesFlexible,
            "special_requests": clean_special,
        }

        # Match existing staging intake case-insensitively by booking reference or email
        existing_intake = None
        if clean_ref:
            existing_intake = db.query(StagingIntake).filter(func.upper(StagingIntake.source_ref) == clean_ref).first()
        if not existing_intake and clean_email:
            existing_intake = db.query(StagingIntake).filter(func.lower(StagingIntake.email) == clean_email).first()

        if existing_intake:
            existing_intake.flight_request = flight_dict
            db.commit()
        else:
            # Create a dedicated flight desk staging record
            new_intake = StagingIntake(
                source_ref=clean_ref or f"FLIGHT-{str(flight_req.id).zfill(4)}",
                client_name=clean_guest_name,
                email=clean_email,
                phone=clean_phone,
                sanctuary_slug=data.retreatId,
                room_tier="Grand Travel Flight Desk Inquiry",
                clinical_profile={"notes": "Flight & ground coordination request"},
                flight_request=flight_dict,
                status="PENDING_APPROVAL"
            )
            db.add(new_intake)
            db.commit()

        # Stage operational alert for Grand Travel Flight Desk
        stage_operational_alert(
            db=db,
            recipient_phone=settings.OPERATOR_NOTIFICATION_PHONE,
            recipient_name="Grand Travel Flight Desk",
            message_body=f"Grand Travel Flight Desk: VIP {clean_cabin} request from {clean_guest_name} ({clean_airport}). Staged for itinerary review.",
            dispatch_type="OPERATIONAL_ALERT"
        )

        # Stage ActionDraft for Grand Travel & Cruise Flight Desk routing
        flight_draft = ActionDraft(
            type="flight_coordination",
            guest_name=clean_guest_name,
            content=(
                f"VIP Flight Coordination Request: {clean_guest_name}\n"
                f"Departure Airport: {clean_airport} | Cabin: {clean_cabin}\n"
                f"Preferred Airline: {clean_airline or 'Flexible / Host Agency Preferred'}\n"
                f"Booking Ref: {clean_ref or 'Direct Air Request'}\n"
                f"Special Requests: {clean_special or 'Lie-flat seating & tarmac chauffeur meet'}\n\n"
                f"Approving this draft dispatches the flight booking request to Grand Travel & Cruise (Funjet 500 Club volume desk)."
            ),
            status="pending_review"
        )
        db.add(flight_draft)
        db.commit()
    except Exception as e:
        import logging
        logging.getLogger("kai_api").error(f"Error mirroring flight request to sidecar staging: {e}")

    # Founders only: the guest gets the on-screen confirmation below, not an email.
    send_flight_request_alert({
        "guest_name": clean_guest_name,
        "email": clean_email,
        "departure_airport": clean_airport,
        "cabin_class": clean_cabin,
        "preferred_airline": clean_airline,
        "special_requests": clean_special,
        "booking_reference": clean_ref,
    })

    return FlightRequestResponse(
        success=True,
        message=f"Your flight request from {clean_airport} has been routed to the Grand Travel & Cruise flight desk. Our concierge will contact you within 24 hours with preferred routing.",
        requestId=flight_req.id,
        departureAirport=flight_req.departure_airport,
        cabinClass=flight_req.cabin_class,
        status=flight_req.status
    )


@router.get("/requests", dependencies=[Depends(get_current_admin)])
def list_flight_requests(db: Session = Depends(get_db)):
    """Admin view of all active flight desk requests."""
    return db.query(FlightConciergeRequest).order_by(FlightConciergeRequest.created_at.desc()).all()
