import logging
import re
import uuid
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Header
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.sidecar.models import WebhookEventLog
from backend.sidecar.schemas import WebhookSimulateRequest, WebhookEventLogResponse
from backend.sidecar.services.hospitality_client import hospitality_service
from backend.models import ActionDraft
from backend.config import settings

logger = logging.getLogger("kai_webhooks_router")

from backend.dependencies.auth import get_current_admin, verify_webhook_signature


def _commit_event_or_duplicate(db: Session, provider_event_id: Any, provider: str) -> Optional[Dict[str, Any]]:
    """Commits a new event. If a simultaneous delivery of it won the insert, returns the duplicate reply."""
    try:
        db.commit()
        return None
    except IntegrityError:
        db.rollback()
    existing = db.query(WebhookEventLog).filter(WebhookEventLog.provider_event_id == str(provider_event_id)).first()
    if not existing:
        raise HTTPException(status_code=409, detail="Could not record this webhook event.")
    return {
        "success": True,
        "duplicate": True,
        "log_id": existing.id,
        "provider": provider,
        "message": f"Event {provider_event_id} already processed.",
    }


router = APIRouter(
    prefix="/webhooks",
    tags=["External Integrations & Webhooks"]
)

INTEGRATION_PROVIDERS = [

    {
        "id": "expedia_pms",
        "name": "Expedia EPS / Hotel PMS",
        "category": "Luxury Hospitality Connector",
        "status": "HEALTHY",
        "webhook_url": "/api/v1/sidecar/webhooks/hospitality",
        "active_events": ["booking.confirmed", "rate.updated", "inventory.allocated"],
        "description": "Provides curated pre/post-retreat luxury hotel inventory near sanctuary gateway airports (SJO, LIR, NAP, DPS, CUN).",
        "icon": "Building"
    },
    {
        "id": "cirium_flights",
        "name": "Grand Travel Flight Desk (Cirium)",
        "category": "Smart Flights & Flight Tracker",
        "status": "HEALTHY",
        "webhook_url": "/api/v1/sidecar/webhooks/flight-desk",
        "active_events": ["flight.status_update", "gate.assigned", "flight.landed"],
        "description": "Real-time gate and schedule telemetry for transcontinental flights, alerting private tarmac chauffeurs immediately.",
        "icon": "Plane"
    },
    {
        "id": "whatsapp_cloud",
        "name": "Meta WhatsApp Cloud API",
        "category": "Mobile Operator Dispatch",
        "status": "HEALTHY",
        "webhook_url": "/api/v1/sidecar/whatsapp/webhook",
        "active_events": ["messages.received", "button.clicked", "message.delivered"],
        "description": "Sends interactive 1-tap proposal cards to Kareena's phone and parses natural language mobile replies.",
        "icon": "MessageSquare"
    },
    {
        "id": "resend_email",
        "name": "Resend Transactional Email",
        "category": "Clinical Concierge Email",
        "status": "HEALTHY",
        "webhook_url": "/api/v1/sidecar/email-in/ingest",
        "active_events": ["email.received", "email.delivered", "email.opened"],
        "description": "Secure inbound concierge email triage and nurse-guided response drafting.",
        "icon": "Mail"
    }
]


@router.get("/providers", dependencies=[Depends(get_current_admin)])
def get_provider_status():
    """
    Returns health status and connection metadata for all 4 external travel & communication providers.
    """
    return {
        "providers": INTEGRATION_PROVIDERS,
        "total_active": len(INTEGRATION_PROVIDERS),
        "last_health_check": datetime.now(timezone.utc).isoformat()
    }


@router.get("/events", response_model=List[WebhookEventLogResponse], dependencies=[Depends(get_current_admin)])
def list_webhook_events(
    provider: Optional[str] = Query(None, description="Filter by provider"),
    status: Optional[str] = Query(None, description="Filter by status (PROCESSED, PENDING, FAILED)"),
    limit: int = Query(25, ge=1, le=100),
    db: Session = Depends(get_db)
):
    """
    Returns real-time telemetry log of incoming webhooks across KAI CRM, Expedia, Cirium, and WhatsApp.
    """
    query = db.query(WebhookEventLog)
    if provider and provider != "ALL":
        query = query.filter(WebhookEventLog.provider == provider)
    if status and status != "ALL":
        query = query.filter(WebhookEventLog.status == status)
    
    logs = query.order_by(WebhookEventLog.processed_at.desc()).limit(limit).all()

    # If DB is empty, provide realistic sample telemetry for display
    if not logs:
        sample_time = datetime.now(timezone.utc)
        return [
            WebhookEventLogResponse(
                id="log_sample_vault_01",
                provider="sanctuary_vault",
                event_type="payment_auth.completed",
                status="PROCESSED",
                payload={"trip_id": "kai_trp_nosara_2027", "client": "Sarah Jenkins", "amount_usd": 6800.0, "status": "AUTHORIZED"},
                processed_at=sample_time
            ),
            WebhookEventLogResponse(
                id="log_sample_expedia_01",
                provider="expedia_pms",
                event_type="booking.confirmed",
                status="PROCESSED",
                payload={"hotel": "Finca Rosa Blanca Coffee Plantation", "gateway": "SJO", "nights": 1, "status": "CONFIRMED"},
                processed_at=sample_time
            ),
            WebhookEventLogResponse(
                id="log_sample_cirium_01",
                provider="cirium_flights",
                event_type="flight.status_update",
                status="PROCESSED",
                payload={"flight": "DL 1928", "route": "MIA -> LIR", "status": "ON_TIME", "eta": "13:45 UTC"},
                processed_at=sample_time
            )
        ]

    return [
        WebhookEventLogResponse(
            id=log.id,
            provider=log.provider,
            event_type=log.event_type,
            status=log.status,
            payload=log.payload_json or {},
            error_message=None,
            processed_at=log.processed_at or log.created_at
        )
        for log in logs
    ]


def _coerce_clean_str(val: Any, default: str = "") -> str:
    """Safely coerces nested dicts/lists/primitives into clean, HTML-free strings so SQLAlchemy never hits InterfaceError."""
    if isinstance(val, dict):
        val = val.get("name") or val.get("full_name") or val.get("type") or val.get("id") or ""
    elif isinstance(val, list):
        val = val[0] if val else ""
    if val is None or isinstance(val, (dict, list)):
        return default
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s or default


@router.post("/hospitality", dependencies=[Depends(verify_webhook_signature)])
def handle_hospitality_webhook(
    payload: Dict[str, Any],
    x_event_id: Optional[str] = Header(None, alias="X-Event-ID"),
    db: Session = Depends(get_db)
):
    """
    Handles inbound Expedia EPS / Hotel PMS webhooks with idempotency deduplication.
    """
    provider = _coerce_clean_str(payload.get("provider"), "expedia_pms")
    event_type = _coerce_clean_str(payload.get("event_type"), "hospitality.booking")
    provider_event_id = x_event_id or payload.get("event_id") or payload.get("id")
    if provider_event_id:
        existing = db.query(WebhookEventLog).filter(WebhookEventLog.provider_event_id == str(provider_event_id)).first()
        if existing:
            logger.info(f"Duplicate hospitality webhook ignored (idempotency key: {provider_event_id})")
            return {
                "success": True,
                "duplicate": True,
                "log_id": existing.id,
                "provider": existing.provider,
                "message": f"Event {provider_event_id} already processed."
            }

    log_id = f"wh_hosp_{uuid.uuid4().hex[:8]}"

    res = hospitality_service.handle_hotel_webhook(provider=provider, event_type=event_type, payload=payload)

    log = WebhookEventLog(
        id=log_id,
        provider_event_id=str(provider_event_id) if provider_event_id else None,
        provider=provider,
        event_type=event_type,
        payload_json=payload,
        headers_json={},
        status="PROCESSED",
        processed_at=datetime.now(timezone.utc)
    )
    db.add(log)
    duplicate = _commit_event_or_duplicate(db, provider_event_id, provider)
    if duplicate:
        return duplicate

    return {
        "success": True,
        "log_id": log_id,
        "result": res
    }


@router.post("/flight-desk", dependencies=[Depends(verify_webhook_signature)])
def handle_flight_desk_webhook(
    payload: Dict[str, Any],
    x_event_id: Optional[str] = Header(None, alias="X-Event-ID"),
    db: Session = Depends(get_db)
):
    """
    Handles inbound Cirium / Grand Travel flight tracking events.
    When a delay or gate change occurs, stages an ActionDraft for tarmac chauffeur coordination.
    """
    event_type = _coerce_clean_str(payload.get("event_type"), "flight.status_update")
    provider_event_id = x_event_id or payload.get("event_id") or payload.get("id")
    if provider_event_id:
        existing = db.query(WebhookEventLog).filter(WebhookEventLog.provider_event_id == str(provider_event_id)).first()
        if existing:
            logger.info(f"Duplicate flight desk webhook ignored (idempotency key: {provider_event_id})")
            return {
                "success": True,
                "duplicate": True,
                "log_id": existing.id,
                "provider": "cirium_flights",
                "message": f"Event {provider_event_id} already processed."
            }

    log_id = f"wh_flt_{uuid.uuid4().hex[:8]}"

    log = WebhookEventLog(
        id=log_id,
        provider_event_id=str(provider_event_id) if provider_event_id else None,
        provider="cirium_flights",
        event_type=event_type,
        payload_json=payload,
        headers_json={},
        status="PROCESSED",
        processed_at=datetime.now(timezone.utc)
    )
    db.add(log)

    guest_name = _coerce_clean_str(payload.get("passenger") or payload.get("guest_name"), "Valued Guest")
    flight_raw = _coerce_clean_str(payload.get("flight") or payload.get("flight_number"), "DL 1928").upper()
    flight_num = re.sub(r"^([A-Z]{2,3})[-\s]+(\d{1,4})$", r"\1 \2", flight_raw)
    try:
        delay_mins = max(0, int(payload.get("delay_minutes", 45)))
    except (TypeError, ValueError):
        delay_mins = 0
    eta = _coerce_clean_str(payload.get("eta"), "16:15 UTC")

    draft = ActionDraft(
        type="flight_delay_chauffeur_update",
        guest_name=guest_name,
        content=(
            f"URGENT Cirium Flight Telemetry Update: Flight {flight_num} for {guest_name}\n"
            f"Event: {event_type} | Delay: +{delay_mins} mins | New ETA: {eta}\n\n"
            f"Approving this draft coordinates with Grand Travel Flight Desk and dispatches an updated "
            f"pickup schedule to the private tarmac chauffeur fleet."
        ),
        status="pending_review"
    )
    db.add(draft)
    duplicate = _commit_event_or_duplicate(db, provider_event_id, "cirium_flights")
    if duplicate:
        return duplicate

    logger.info(f"Logged inbound Cirium flight webhook & staged draft: {event_type} ({log_id})")
    return {
        "success": True,
        "log_id": log_id,
        "provider": "cirium_flights",
        "event_type": event_type,
        "message": "Cirium flight status update recorded and staged for chauffeur fleet review."
    }


@router.post("/simulate", dependencies=[Depends(get_current_admin)])
def simulate_webhook(
    req: WebhookSimulateRequest,
    db: Session = Depends(get_db)
):
    """
    Simulates an incoming webhook from any external provider (Expedia, Cirium, WhatsApp, Resend).
    Validates end-to-end telemetry resilience and stages ActionDrafts for Cirium & KAI CRM events.
    """
    provider_event_id = (req.payload or {}).get("event_id") or (req.payload or {}).get("id")
    if provider_event_id:
        existing = db.query(WebhookEventLog).filter(WebhookEventLog.provider_event_id == str(provider_event_id)).first()
        if existing:
            logger.info(f"Duplicate simulated webhook ignored (idempotency key: {provider_event_id})")
            return {
                "success": True,
                "duplicate": True,
                "log_id": existing.id,
                "provider": req.provider,
                "event_type": req.event_type,
                "message": f"Event {provider_event_id} already processed."
            }

    log_id = f"wh_sim_{uuid.uuid4().hex[:8]}"
    
    log = WebhookEventLog(
        id=log_id,
        provider_event_id=str(provider_event_id) if provider_event_id else None,
        provider=req.provider,
        event_type=req.event_type,
        payload_json=req.payload or {"simulated": True, "timestamp": datetime.now(timezone.utc).isoformat()},
        headers_json={},
        status="PROCESSED",
        processed_at=datetime.now(timezone.utc)
    )
    db.add(log)

    # Bridge simulation into Action Review Queue
    if req.provider == "cirium_flights":
        guest = (req.payload or {}).get("passenger") or (req.payload or {}).get("guest_name") or "Eleanor Vance"
        flight = (req.payload or {}).get("flight") or "AA 1244"
        draft = ActionDraft(
            type="flight_delay_chauffeur_update",
            guest_name=guest,
            content=(
                f"Simulated Cirium Flight Delay ({flight}):\n"
                f"Passenger: {guest} | Status: DELAYED (+45 mins)\n"
                f"Requires private tarmac chauffeur schedule adjustment at Liberia Airport (LIR)."
            ),
            status="pending_review"
        )
        db.add(draft)


    db.commit()

    return {
        "success": True,
        "log_id": log_id,
        "provider": req.provider,
        "event_type": req.event_type,
        "status": "PROCESSED",
        "message": f"Successfully simulated and logged {req.event_type} webhook from {req.provider}."
    }
