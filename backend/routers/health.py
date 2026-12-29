from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text
from backend.database import db_url, get_db, is_serverless
from backend.schemas import HealthResponse
from backend.config import settings
from backend.services.retreats_service import RETREATS_CATALOG, is_paused
from backend.services.email_service import has_smtp_config

router = APIRouter(prefix="/health", tags=["Health & Diagnostics"])


@router.get("/communications")
def get_communications_health():
    """
    Non-secret transport readiness diagnostics for email (Resend + SMTP fallback),
    WhatsApp Cloud API, daily milestone cron, and inbound email webhook.
    """
    has_resend = bool(settings.RESEND_API_KEY)
    has_smtp = has_smtp_config()
    live_email_flag = bool(
        getattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", False)
        or settings.ENVIRONMENT == "production"
    )
    if live_email_flag:
        if has_resend and has_smtp:
            email_mode = "LIVE (Resend + SMTP Fallback)"
        elif has_resend:
            email_mode = "LIVE (Resend)"
        elif has_smtp:
            email_mode = "LIVE (SMTP)"
        else:
            email_mode = "UNCONFIGURED"
    else:
        email_mode = "SIMULATED"

    return {
        "environment": settings.ENVIRONMENT,
        "email_mode": email_mode,
        "live_email_enabled": live_email_flag,
        "resend_configured": has_resend,
        "smtp_fallback_configured": has_smtp,
        "whatsapp_live": bool(
            settings.ENABLE_LIVE_WHATSAPP_DISPATCH
            and settings.WHATSAPP_CLOUD_API_KEY
            and settings.WHATSAPP_PHONE_NUMBER_ID
        ),
        "cron_secret_configured": bool(getattr(settings, "CRON_SECRET", "")),
        "inbound_webhook_secret_configured": bool(getattr(settings, "INBOUND_EMAIL_WEBHOOK_SECRET", "")),
    }


@router.get("", response_model=HealthResponse)
def get_health(db: Session = Depends(get_db)):
    db_connected = False
    try:
        db.execute(text("SELECT 1"))
        db_connected = True
    except Exception:
        db_connected = False

    return HealthResponse(
        status="healthy" if db_connected else "degraded",
        version=settings.VERSION,
        databaseConnected=db_connected,
        # False means serverless SQLite in /tmp, where records vanish on the next cold start.
        databasePersistent=not (is_serverless and "sqlite" in db_url),
        totalRetreats=sum(not is_paused(r["id"]) for r in RETREATS_CATALOG),
        hostAgency=f"{settings.HOST_AGENCY_NAME} ({settings.HOST_AGENCY_STATUS})"
    )
