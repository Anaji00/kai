import logging
import re
from datetime import datetime, timezone
from typing import Optional, Dict, Any, List
from sqlalchemy.orm import Session
from backend.sidecar.models import SmsDispatch
from backend.models import ActionDraft
from backend.sidecar.services.crm_ledger import take_lock
from backend.config import settings

logger = logging.getLogger("kai_messaging")


def stage_operational_alert(
    db: Session,
    recipient_phone: str,
    recipient_name: str,
    message_body: str,
    dispatch_type: str = "OPERATIONAL_ALERT"
) -> SmsDispatch:
    """
    Stages an operational alert ping in sms_dispatches table with status = 'PENDING_APPROVAL'.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS DISPATCHES.
    """
    sms = SmsDispatch(
        recipient_phone=recipient_phone,
        recipient_name=recipient_name,
        message_body=message_body,
        dispatch_type=dispatch_type,
        status="PENDING_APPROVAL"
    )
    db.add(sms)
    db.commit()
    db.refresh(sms)

    # Push auto task to Action Drafts review queue
    draft = ActionDraft(
        type="sms_alert",
        guest_name=recipient_name,
        content=f"Text to {recipient_name} ({recipient_phone}): {message_body}",
        target_entity_type="sms_dispatches",
        target_entity_id=sms.id,
    )
    db.add(draft)
    db.commit()

    logger.info("Staged an operational alert")
    return sms


# Who a group text goes to, by booking status. Any other group means everyone with an open trip.
SEGMENT_STATUSES = {
    "CONFIRMED": ("DEPOSIT_PAID", "CONFIRMED", "IN_PROGRESS"),
    "WAITLIST": ("WAITLIST", "WAITLIST_PRIORITY"),
    "PAST": ("COMPLETED",),
}


def stage_campaign_broadcast(
    db: Session,
    target_segment: str,
    message_template: str,
    sanctuary_slug: Optional[str] = None
) -> List[SmsDispatch]:
    """
    Generates staged SMS campaign broadcasts for real CRM guests matching the
    selected retreat or segment. Does NOT dispatch immediately.
    """
    from backend.sidecar.models import CRMClient, CRMTrip

    contacts: List[Dict[str, str]] = []
    seen_phones: set[str] = set()

    seg = (target_segment or "ALL").upper()
    if (sanctuary_slug and sanctuary_slug.upper() != "ALL") or seg in SEGMENT_STATUSES:
        from backend.sidecar.services.cohort_capacity import retreat_names
        from backend.sidecar.services.milestone_scheduler import INACTIVE_TRIP_STATUSES
        query = db.query(CRMTrip)
        if sanctuary_slug and sanctuary_slug.upper() != "ALL":
            query = query.filter(CRMTrip.sanctuary_slug.in_(retreat_names(sanctuary_slug)))
        if seg in SEGMENT_STATUSES:
            query = query.filter(CRMTrip.status.in_(SEGMENT_STATUSES[seg]))
        else:
            query = query.filter(CRMTrip.status.notin_(list(INACTIVE_TRIP_STATUSES)))
        trips = query.all()
        client_ids = [t.client_id for t in trips if t.client_id]
        clients = db.query(CRMClient).filter(CRMClient.id.in_(client_ids)).all() if client_ids else []
    else:
        clients = db.query(CRMClient).order_by(CRMClient.updated_at.desc()).all()

    for client in clients:
        phone = (client.phone or "").strip()
        if not phone or phone in seen_phones:
            continue
        if seg == "VIP" and float(client.total_lifetime_spend or 0) < 5000 and "VIP" not in " ".join(client.tags or []).upper():
            continue
        seen_phones.add(phone)
        contacts.append({"name": client.full_name, "phone": phone})

    place = re.sub(r"-20\d\d$", "", sanctuary_slug or "")
    retreat = place.replace("-", " ").title() if place and place.upper() != "ALL" else "KAI"
    staged_dispatches = []
    for c in contacts:
        personalized_body = message_template.replace("{name}", c["name"])
        for blank in ("{retreat}", "{sanctuary}"):
            personalized_body = personalized_body.replace(blank, retreat)
        sms = SmsDispatch(
            recipient_phone=c["phone"],
            recipient_name=c["name"],
            message_body=personalized_body,
            dispatch_type="BROADCAST",
            status="PENDING_APPROVAL"
        )
        db.add(sms)
        db.flush()
        staged_dispatches.append(sms)

        # Push auto task to Action Drafts review queue
        draft = ActionDraft(
            type="campaign_broadcast",
            guest_name=c["name"],
            content=f"Text to {c['name']} ({c['phone']}): {personalized_body}",
            target_entity_type="sms_dispatches",
            target_entity_id=sms.id,
        )
        db.add(draft)

    db.commit()
    for s in staged_dispatches:
        db.refresh(s)

    logger.info(f"Staged {len(staged_dispatches)} campaign broadcasts for segment '{target_segment}'")
    return staged_dispatches


def authorize_and_dispatch_sms(
    db: Session,
    sms_id: str,
    operator_name: str = "Kareena Islam",
    body: Optional[str] = None,
    draft: Optional[ActionDraft] = None,
) -> Dict[str, Any]:
    """
    Sends one staged text after a person approved it. `body` is the text as they edited it.
    Raises when Twilio refuses it, and says so plainly when Twilio is not set up.
    """
    take_lock(db, f"sms:{sms_id}")
    sms = db.query(SmsDispatch).filter(SmsDispatch.id == sms_id).populate_existing().with_for_update().first()
    if not sms:
        raise ValueError(f"Message not found")

    if sms.status == "DISPATCHED":
        return {
            "success": True,
            "message": "This text was already sent.",
            "sms_id": sms.id,
            "live_dispatched": False,
            "provider_message_id": None,
            "dispatched_at": sms.dispatched_at.isoformat() if sms.dispatched_at else None
        }

    if body:
        sms.message_body = body
    sid = None
    if settings.TWILIO_ACCOUNT_SID and settings.TWILIO_AUTH_TOKEN:
        from twilio.rest import Client
        message = Client(settings.TWILIO_ACCOUNT_SID, settings.TWILIO_AUTH_TOKEN).messages.create(
            to=sms.recipient_phone,
            from_=settings.TWILIO_FROM_PHONE,
            body=sms.message_body
        )
        sid = message.sid
        logger.info(f"Dispatched SMS via Twilio SID {sid}")
    else:
        logger.info(f"[SIMULATED SMS DISPATCH] Operator '{operator_name}' approved SMS {sms.id}")

    sms.status = "DISPATCHED"
    sms.authorized_by = operator_name
    sms.dispatched_at = datetime.now(timezone.utc)
    if draft is not None:
        draft.provider_message_id = sid
    db.commit()  # at once: a text that has left cannot be taken back by a later rollback
    db.refresh(sms)

    return {
        "success": True,
        "message": (
            f"Text sent to {sms.recipient_phone}."
            if sid
            else f"Approved, but no text was sent to {sms.recipient_phone}: Twilio is not set up"
        ),
        "sms_id": sms.id,
        "recipient": sms.recipient_name or sms.recipient_phone,
        "live_dispatched": bool(sid),
        "provider_message_id": sid,
        "dispatched_at": sms.dispatched_at.isoformat(),
        "authorized_by": operator_name
    }
