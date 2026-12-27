import re
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from typing import List, Optional

from backend.database import get_db
from backend.sidecar.models import StagedLead
from backend.sidecar.schemas import (
    StagedLeadCreate,
    StagedLeadResponse,
    StagedLeadUpdate,
    LeadApproveRequest,
    EmailSendRequest
)

router = APIRouter(prefix="/leads", tags=["Sanctuary Sidecar: B2B Studio Lead Generation"])

_ALLOWED_LEAD_STATUSES = {"PENDING_APPROVAL", "APPROVED", "AWAITING_INFO", "CONTACTED", "ARCHIVED", "REJECTED"}


def _clean_lead_text(val: Optional[str]) -> str:
    if not val:
        return ""
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", str(val))
    s = re.sub(r"<[a-zA-Z/!][^>]*>", "", s)
    s = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", s).replace("\xa0", " ")
    s = re.sub(r"[^\S\n]+", " ", s.replace("\r\n", "\n").replace("\r", "\n"))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r" *\n *", "\n", s)).strip()


@router.get("", response_model=List[StagedLeadResponse])
def list_staged_leads(
    status: Optional[str] = Query(None),
    location: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """Studios that could send guests. The invented ones that came with the software have the status SAMPLE and are left out."""
    query = db.query(StagedLead).filter(StagedLead.status != "SAMPLE")
    if status:
        query = query.filter(StagedLead.status == status)
    if location:
        query = query.filter(StagedLead.location.ilike(f"%{location}%"))

    return query.order_by(StagedLead.created_at.desc()).all()


@router.post("", response_model=StagedLeadResponse, status_code=201)
def add_lead(payload: StagedLeadCreate, db: Session = Depends(get_db)):
    """Adds a studio typed in by staff."""
    fields = {key: _clean_lead_text(value) or None for key, value in payload.model_dump().items()}
    if not fields["business_name"]:
        raise HTTPException(status_code=422, detail="Type the studio's name.")
    website = fields["website"]
    if website and not re.match(r"https?://", website, re.I):
        if ":" in website.split("/")[0]:
            raise HTTPException(status_code=422, detail="The website must start with https://.")
        fields["website"] = f"https://{website}"
    for key, limit in (("business_name", 128), ("contact_name", 128), ("location", 128), ("phone", 32), ("website", 256)):
        if fields[key] and len(fields[key]) > limit:
            raise HTTPException(status_code=422, detail=f"The {key.replace('_', ' ')} is too long (at most {limit} characters).")
    lead = StagedLead(**fields, status="APPROVED")  # typed in by staff, so there is nothing to review
    db.add(lead)
    db.commit()
    db.refresh(lead)
    return lead


@router.patch("/{lead_id}", response_model=StagedLeadResponse)
def update_staged_lead(
    lead_id: str,
    payload: StagedLeadUpdate,
    db: Session = Depends(get_db)
):
    """Operator customizes outreach thesis or contact details before outreach."""
    lead = db.query(StagedLead).filter(StagedLead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Partner not found")

    if payload.status is not None:
        st = payload.status.strip().upper()
        if st not in _ALLOWED_LEAD_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid lead status '{st}'. Allowed: {sorted(_ALLOWED_LEAD_STATUSES)}",
            )
        lead.status = st
    if payload.business_name is not None:
        clean_biz = _clean_lead_text(payload.business_name)
        if not clean_biz:
            raise HTTPException(status_code=422, detail="business_name cannot be blank.")
        lead.business_name = clean_biz
    if payload.contact_name is not None:
        lead.contact_name = _clean_lead_text(payload.contact_name) or None
    if payload.email is not None:
        lead.email = str(payload.email).strip().lower()
    if payload.phone is not None:
        lead.phone = _clean_lead_text(payload.phone) or None
    if payload.outreach_thesis is not None:
        lead.outreach_thesis = _clean_lead_text(payload.outreach_thesis) or None

    db.commit()
    db.refresh(lead)
    return lead


@router.post("/{lead_id}/approve", response_model=StagedLeadResponse)
def approve_staged_lead(
    lead_id: str,
    payload: LeadApproveRequest,
    db: Session = Depends(get_db)
):
    """
    1-Click Operator Approval to move lead from PENDING_APPROVAL to APPROVED.
    Authorizes partner collaboration thesis.
    """
    lead = db.query(StagedLead).filter(StagedLead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Partner not found")

    lead.status = "APPROVED"
    lead.reviewed_by = payload.operator_name
    if payload.custom_outreach:
        lead.outreach_thesis = payload.custom_outreach

    db.commit()
    db.refresh(lead)
    return lead


@router.post("/{lead_id}/send-email")
def send_lead_email(
    lead_id: str,
    payload: EmailSendRequest,
    db: Session = Depends(get_db)
):
    """
    Sends an email to the lead using the provided subject and body.
    """
    lead = db.query(StagedLead).filter(StagedLead.id == lead_id).first()
    if not lead:
        raise HTTPException(status_code=404, detail="Partner not found")
        
    if not lead.email:
        raise HTTPException(status_code=400, detail="Lead has no email address")

    clean_subject = _clean_lead_text(payload.subject)
    clean_body = _clean_lead_text(payload.body)
    if not clean_subject or not clean_body:
        raise HTTPException(status_code=422, detail="Email subject and body cannot be blank.")

    # Log the email (or actually send it via your email provider here)
    print(f"Sending email to {lead.email}\nSubject: {payload.subject}\nBody: {payload.body}")
    
    lead.status = "AWAITING_INFO"
    db.commit()
    db.refresh(lead)
    
    return {
        "status": "success",
        "message": f"Email sent to {lead.email}",
        "lead_id": lead.id,
        "lead_status": lead.status
    }

