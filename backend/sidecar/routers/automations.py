"""The page where staff see, switch and run Kai's daily automations."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.dependencies.auth import get_current_admin
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.services import automations

router = APIRouter(prefix="/crm/automations", tags=["KAI Sanctuary Travel CRM Automation"])


class AutomationSwitch(BaseModel):
    enabled: bool


@router.get("")
def list_automations(db: Session = Depends(get_db)):
    return {"automations": automations.overview(db)}


@router.post("/run")
def run_now(db: Session = Depends(get_db), admin: AdminPrincipal = Depends(get_current_admin)):
    """Does today's run now. The daily run later finds nothing left to do."""
    results = automations.run_automations(db, admin)
    return {"success": True, "results": results, "automations": automations.overview(db)}


@router.patch("/{key}")
def switch_automation(
    key: str, payload: AutomationSwitch, db: Session = Depends(get_db), admin: AdminPrincipal = Depends(get_current_admin)
):
    if not automations.get_automation(key):
        raise HTTPException(status_code=404, detail="There is no automation with that name.")
    automations.switch(db, key, payload.enabled, admin)
    return {"success": True, "automations": automations.overview(db)}
