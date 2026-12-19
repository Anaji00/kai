import os
from fastapi import APIRouter, Depends, HTTPException, Query, Header, Request
from sqlalchemy.orm import Session
from typing import Any, Dict, List, Optional
import hmac
import logging

from backend.database import get_db
from backend.config import settings
from backend.sidecar.models import StagedEmail
from backend.sidecar.schemas import (
    StagedEmailIngest,
    StagedEmailResponse,
    EmailActionApproveRequest
)
from backend.sidecar.services.email_agent import parse_and_stage_email, _strip_html_email
from backend.dependencies.auth import get_current_admin, verify_webhook_signature_or_admin

logger = logging.getLogger("kai_email_in_router")

router = APIRouter(prefix="/email-in", tags=["Sanctuary Sidecar: Inbound Email Parsing Agent"])


def _normalize_inbound_provider_payload(raw: Dict[str, Any]) -> Dict[str, str]:
    """
    Normalizes inbound webhook payloads from Resend Inbound, Postmark Inbound,
    SendGrid Inbound Parse, or generic JSON into {sender, recipient, subject, raw_body}.
    """
    # Resend Inbound wraps fields inside "data" (type: "email.received")
    data = raw.get("data") if isinstance(raw.get("data"), dict) else raw

    # Sender extraction across providers
    sender = ""
    if isinstance(data.get("from"), str):
        sender = data["from"]
    elif isinstance(data.get("from"), dict):
        sender = data["from"].get("email") or data["from"].get("address") or ""
    elif isinstance(data.get("FromFull"), dict):
        sender = data["FromFull"].get("Email") or ""
    elif isinstance(data.get("From"), str):
        sender = data["From"]
    elif isinstance(data.get("sender"), str):
        sender = data["sender"]

    # Recipient extraction across providers
    recipient = ""
    raw_to = data.get("to") or data.get("To") or data.get("recipient") or data.get("OriginalRecipient")
    if isinstance(raw_to, list) and raw_to:
        first_to = raw_to[0]
        recipient = first_to.get("email") if isinstance(first_to, dict) else str(first_to)
    elif isinstance(raw_to, str):
        recipient = raw_to

    subject = str(
        data.get("subject")
        or data.get("Subject")
        or "Inbound Sanctuary Confirmation"
    ).strip()

    body = str(
        data.get("raw_body")
        or data.get("text")
        or data.get("TextBody")
        or data.get("StrippedTextReply")
        or data.get("html")
        or data.get("HtmlBody")
        or data.get("body")
        or ""
    ).strip()

    return {
        "sender": (sender or "unknown@inbound.kaiwellnessretreats.com").strip(),
        "recipient": (recipient or "import@kaiwellnessretreats.com").strip(),
        "subject": subject or "Inbound Sanctuary Email",
        "raw_body": body,
    }


@router.post("/webhook", response_model=StagedEmailResponse, status_code=201)
async def ingest_inbound_email_webhook(
    request: Request,
    x_inbound_secret: Optional[str] = Header(None, alias="X-Inbound-Secret"),
    db: Session = Depends(get_db),
):
    """
    Production webhook receiver for Resend Inbound, Postmark Inbound, SendGrid,
    or custom email forwarders (import@kaiwellnessretreats.com / flights@kaiwellnessretreats.com).
    Validates INBOUND_EMAIL_WEBHOOK_SECRET when configured and stages extracted guest/VAX/flight
    records into StagedEmail (PENDING_APPROVAL — zero direct autonomous writes).
    """
    configured_secret = (getattr(settings, "INBOUND_EMAIL_WEBHOOK_SECRET", "") or "").strip()
    if not configured_secret:
        # Fail closed everywhere except local development (preview deployments are public).
        is_local_dev = (settings.ENVIRONMENT or "").strip().lower() in ("development", "dev", "local", "test") and not os.getenv("VERCEL_ENV")
        if not is_local_dev:
            raise HTTPException(
                status_code=503,
                detail="Inbound email webhook is disabled until INBOUND_EMAIL_WEBHOOK_SECRET is configured.",
            )
    else:
        auth_header = request.headers.get("authorization", "")
        bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        provided = (x_inbound_secret or bearer_token or "").strip()
        if not provided or not hmac.compare_digest(provided, configured_secret):
            raise HTTPException(status_code=401, detail="Invalid inbound webhook secret.")

    try:
        raw_payload = await request.json()
        if not isinstance(raw_payload, dict):
            raise HTTPException(status_code=400, detail="Webhook payload must be a JSON object.")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed JSON webhook payload.")

    normalized = _normalize_inbound_provider_payload(raw_payload)
    if not normalized["raw_body"] or not _strip_html_email(normalized["raw_body"]).strip():
        raise HTTPException(status_code=422, detail="Inbound email payload contained no text or HTML body.")

    staged = parse_and_stage_email(
        db=db,
        sender=normalized["sender"],
        recipient=normalized["recipient"],
        subject=normalized["subject"],
        raw_body=normalized["raw_body"],
    )
    logger.info(
        f"[Inbound Webhook] Staged email {staged.id} from {normalized['sender']} "
        f"(intent={staged.parsed_intent}, subject='{normalized['subject'][:60]}')"
    )
    return staged


@router.post("", response_model=StagedEmailResponse, status_code=201, dependencies=[Depends(verify_webhook_signature_or_admin)])
@router.post("/ingest", response_model=StagedEmailResponse, status_code=201, dependencies=[Depends(verify_webhook_signature_or_admin)])
def ingest_and_parse_email(
    payload: StagedEmailIngest,
    db: Session = Depends(get_db)
):
    """
    Ingests inbound emails routed to agents or flight concierge.
    AI parsing agent analyzes intent, extracts entities (dates, vouchers, flight codes),
    and stages the record with status = 'PENDING_APPROVAL'.
    MANDATORY GOVERNANCE: ZERO DIRECT AUTONOMOUS WRITES.
    """
    staged = parse_and_stage_email(
        db=db,
        sender=payload.sender,
        recipient=payload.recipient,
        subject=payload.subject,
        raw_body=payload.raw_body
    )
    return staged


@router.get("", response_model=List[StagedEmailResponse], dependencies=[Depends(get_current_admin)])
def list_staged_emails(
    status: Optional[str] = Query(None),
    parsed_intent: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """List all staged inbound emails parsed by the agent awaiting operator triage."""
    query = db.query(StagedEmail)
    if status:
        query = query.filter(StagedEmail.status == status)
    if parsed_intent:
        query = query.filter(StagedEmail.parsed_intent == parsed_intent)
    
    return query.order_by(StagedEmail.created_at.desc()).all()


@router.get("/{email_id}", response_model=StagedEmailResponse, dependencies=[Depends(get_current_admin)])
def get_staged_email(email_id: str, db: Session = Depends(get_db)):
    """Inspect parsed entities and suggested actions for a single email."""
    rec = db.query(StagedEmail).filter(StagedEmail.id == email_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Staged email not found")
    return rec


@router.post("/{email_id}/action", response_model=StagedEmailResponse, dependencies=[Depends(get_current_admin)])
def approve_email_action(
    email_id: str,
    payload: EmailActionApproveRequest,
    db: Session = Depends(get_db)
):
    """
    1-Click Operator Authorization to execute the suggested action from an inbound parsed email
    (e.g., mark as reviewed, link to intake, or archive).
    """
    rec = db.query(StagedEmail).filter(StagedEmail.id == email_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="Staged email not found")

    rec.status = "APPROVED"
    rec.reviewed_by = payload.operator_name
    db.commit()
    db.refresh(rec)
    return rec
