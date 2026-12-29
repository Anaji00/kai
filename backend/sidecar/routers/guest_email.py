"""New emails from guests: what Today and the Emails page show, and what staff do with them."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.dependencies.auth import get_current_admin
from backend.services.auth_service import AdminPrincipal, record_audit
from backend.sidecar.models import GuestEmail
from backend.sidecar.services import guest_email
from backend.sidecar.services.crm_ledger import serialized

router = APIRouter(prefix="/crm/guest-emails", tags=["KAI Sanctuary Travel CRM"])


class AssignEmail(BaseModel):
    client_id: str


def _load(db: Session, email_id: str) -> GuestEmail:
    row = db.get(GuestEmail, email_id, populate_existing=True)
    if not row:
        raise HTTPException(status_code=404, detail="This email is no longer here.")
    return row


@router.get("")
def list_guest_emails(db: Session = Depends(get_db)):
    return guest_email.overview(db)


@router.post("/check")
def check_now(db: Session = Depends(get_db)):
    """Reads the mailbox, at most once a minute, and returns the list."""
    if guest_email.is_on(db):
        guest_email.check_mailbox(db)
    return guest_email.overview(db)


@router.post("/{email_id}/read")
def mark_email_read(email_id: str, db: Session = Depends(get_db)):
    guest_email.mark_read(_load(db, email_id))
    db.commit()
    return guest_email.overview(db)


@router.post("/{email_id}/assign")
def assign_email(email_id: str, payload: AssignEmail, db: Session = Depends(get_db), admin: AdminPrincipal = Depends(get_current_admin)):
    with serialized(db, guest_email.SETTING_KEY):
        filed, client = guest_email.assign(db, _load(db, email_id), payload.client_id)
        if not client:
            raise HTTPException(status_code=404, detail="That guest is not in Kai.")
        if not filed:
            raise HTTPException(status_code=409, detail="Someone already sorted this email.")
        record_audit(db, admin, "ASSIGN_GUEST_EMAIL", "crm_clients", client.id, {"email_id": email_id}, commit=False)
        db.commit()
    return guest_email.overview(db)


@router.post("/{email_id}/ignore")
def ignore_email(email_id: str, db: Session = Depends(get_db)):
    """Not a guest. The text is deleted; the row stays so the email is not read again."""
    row = _load(db, email_id)
    if row.status == "UNKNOWN":
        row.status, row.body = "IGNORED", ""
        db.commit()
    return guest_email.overview(db)
