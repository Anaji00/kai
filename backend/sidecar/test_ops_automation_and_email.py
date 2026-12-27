"""
End-to-end verification tests for:
1. Email dispatch with Resend primary + automatic SMTP fallback (and pure SMTP mode)
2. Approved ActionDraft dispatch syncing outbound touches into CRMClient.activity_log
3. Live inbound email webhook normalization (Resend Inbound & Postmark Inbound)
4. Automated T-60 / T-30 / T-14 / T-7 milestone scheduler with CRON_SECRET auth & idempotency
5. Guest self-service document upload (/api/v1/sidecar/guest-portal/upload-document)
6. Production DB migration columns presence check
"""
import io
import os
import tempfile
import uuid
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import settings
from backend.database import Base, get_db
from backend.dependencies.auth import GuestPrincipal, get_current_admin, get_optional_guest
from backend.main import app
from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.services.email_service import send_email_with_smtp_fallback
from backend.sidecar.models import CRMClient, CRMTrip, StagedEmail

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture()
def test_db_client(tmp_path):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    test_admin = AdminPrincipal(
        id="admin-ops-test",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-ops-test",
    )

    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = lambda: test_admin
    old_docs_dir = os.environ.get("KAI_GUEST_DOCS_DIR")
    os.environ["KAI_GUEST_DOCS_DIR"] = str(tmp_path / "guest_docs")

    client = TestClient(app)
    db = TestingSessionLocal()
    try:
        yield client, db
    finally:
        db.close()
        app.dependency_overrides.clear()
        if old_docs_dir is None:
            os.environ.pop("KAI_GUEST_DOCS_DIR", None)
        else:
            os.environ["KAI_GUEST_DOCS_DIR"] = old_docs_dir
        engine.dispose()


# ──── 1. Email Dispatch with Automatic SMTP Fallback ────

def test_email_resend_primary_success(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "secret")

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"id": "re_msg_12345"}

    with patch("backend.services.email_service.requests.post", return_value=mock_resp) as mock_post:
        res = send_email_with_smtp_fallback(
            to_emails=["guest@guest-inbox.com"],
            subject="Welcome to KAI",
            text_body="Hello from KAI.",
        )

    assert res["delivered"] is True
    assert res["provider"] == "resend"
    assert res["fallback_used"] is False
    assert res["message_id"] == "re_msg_12345"
    mock_post.assert_called_once()


def test_email_resend_failure_automatically_falls_back_to_smtp(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(settings, "SMTP_USE_TLS", True)

    failing_resp = MagicMock()
    failing_resp.status_code = 503
    failing_resp.text = "Resend temporarily unavailable"

    mock_smtp_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server

    with patch("backend.services.email_service.requests.post", return_value=failing_resp), \
         patch("smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp_cls:
        res = send_email_with_smtp_fallback(
            to_emails=["maya@guest-inbox.com"],
            subject="Pre-Departure Reminder",
            text_body="Please confirm your arrival flight.",
        )

    assert res["delivered"] is True
    assert res["provider"] == "smtp"
    assert res["fallback_used"] is True
    assert res["message_id"].startswith("smtp-")
    mock_smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=12)
    mock_smtp_server.starttls.assert_called_once()
    mock_smtp_server.login.assert_called_once_with("concierge@kaiwellnessretreats.com", "app-password")
    mock_smtp_server.sendmail.assert_called_once()


def test_email_direct_smtp_when_resend_key_absent(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.zoho.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USER", "kareena@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "smtp-pass")

    mock_smtp_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server

    with patch("smtplib.SMTP_SSL", return_value=mock_smtp_cm) as mock_ssl_cls:
        res = send_email_with_smtp_fallback(
            to_emails=["elena@guest-inbox.com"],
            subject="Suite Confirmation",
            text_body="Your suite is confirmed.",
        )

    assert res["delivered"] is True
    assert res["provider"] == "smtp"
    assert res["fallback_used"] is False
    mock_ssl_cls.assert_called_once()
    mock_smtp_server.login.assert_called_once_with("kareena@kaiwellnessretreats.com", "smtp-pass")
    mock_smtp_server.sendmail.assert_called_once()


def test_email_simulated_when_live_dispatch_disabled(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", False)
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")

    res = send_email_with_smtp_fallback(
        to_emails=["guest@guest-inbox.com"],
        subject="Dev Test",
        text_body="Test message",
    )
    assert res["delivered"] is True
    assert res["simulated"] is True
    assert res["provider"] == "simulated"


# ──── 2. Draft Approval Dispatch + CRM Activity Log Sync ────

def test_approve_chaser_draft_uses_smtp_and_logs_to_crm_activity(test_db_client, monkeypatch):
    client, db = test_db_client
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-password")
    monkeypatch.setattr(settings, "SMTP_USE_TLS", True)

    guest = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Maya Lin",
        email="maya.lin@guest-inbox.com",
        phone="+1 713-555-0144",
        activity_log=[],
    )
    db.add(guest)
    draft = ActionDraft(
        type="pre_departure_chaser",
        guest_name="Maya Lin",
        recipient_email="maya.lin@guest-inbox.com",
        content="Subject: [T-30] Arrival Flight Needed\n\nHi Maya, please share your arrival flight.",
        status="pending_review",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    mock_smtp_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server

    with patch("smtplib.SMTP", return_value=mock_smtp_cm):
        resp = client.post(
            f"/api/v1/drafts/{draft.id}/approve",
            json={"operator_name": "Kareena Islam"},
        )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved"
    assert body["dispatch_result"]["details"]["provider"] == "smtp"
    assert body["dispatch_result"]["details"]["crm_client_logged"] == guest.id

    db.refresh(guest)
    assert len(guest.activity_log) == 1
    assert guest.activity_log[0]["type"] == "EMAIL"
    assert guest.activity_log[0]["direction"] == "OUTBOUND"
    assert "SMTP" in guest.activity_log[0]["summary"]


def test_approve_whatsapp_draft_logs_to_crm_activity(test_db_client, monkeypatch):
    client, db = test_db_client
    monkeypatch.setattr(settings, "ENABLE_LIVE_WHATSAPP_DISPATCH", False)

    guest = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Sofia Reyes",
        email="sofia.reyes@guest-inbox.com",
        phone="+1 512-555-0199",
        activity_log=[],
    )
    db.add(guest)
    draft = ActionDraft(
        type="whatsapp_reply",
        guest_name="Sofia Reyes",
        recipient_email="sofia.reyes@guest-inbox.com",
        recipient_phone="+1 512-555-0199",
        content="Hi Sofia! Your chauffeur Carlos is confirmed for PVR pickup.",
        status="pending_review",
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)

    resp = client.post(
        f"/api/v1/drafts/{draft.id}/approve",
        json={"operator_name": "Armaan"},
    )
    assert resp.status_code == 200, resp.text
    db.refresh(guest)
    assert len(guest.activity_log) == 1
    assert guest.activity_log[0]["type"] == "WHATSAPP"
    assert guest.activity_log[0]["direction"] == "OUTBOUND"


# ──── 3. Live Inbound Email Webhook (Resend + Postmark) ────

def test_inbound_email_webhook_resend_and_postmark(test_db_client, monkeypatch):
    client, db = test_db_client
    monkeypatch.setattr(settings, "INBOUND_EMAIL_WEBHOOK_SECRET", "whsec_kai_test_123")

    # 1. Missing secret rejected
    bad_resp = client.post(
        "/api/v1/sidecar/email-in/webhook",
        json={"data": {"from": "vax@algvacations.com", "subject": "Conf", "text": "VAX #88219011"}},
    )
    assert bad_resp.status_code == 401

    # 2. Resend Inbound payload accepted and staged
    resend_payload = {
        "type": "email.received",
        "data": {
            "from": "confirmations@algvacations.com",
            "to": ["import@kaiwellnessretreats.com"],
            "subject": "VAX Reservation Confirmation #88219011 — Serena Vance",
            "text": "Guest Serena Vance booked United UA 1582 IAH to PVR. Total $5,400 USD. Deposit paid.",
        },
    }
    res_ok = client.post(
        "/api/v1/sidecar/email-in/webhook",
        headers={"X-Inbound-Secret": "whsec_kai_test_123"},
        json=resend_payload,
    )
    assert res_ok.status_code == 201, res_ok.text
    staged1 = res_ok.json()
    assert staged1["sender"] == "confirmations@algvacations.com"
    assert staged1["status"] == "PENDING_APPROVAL"

    # 3. Postmark Inbound payload accepted via Bearer header
    postmark_payload = {
        "FromFull": {"Email": "concierge@resortpartner.com", "Name": "Resort Desk"},
        "OriginalRecipient": "import@kaiwellnessretreats.com",
        "Subject": "Rooming Update for Elena Vance",
        "TextBody": "Confirmed Oceanfront King Suite #402 for Elena Vance, arrival UA 1420.",
    }
    pm_ok = client.post(
        "/api/v1/sidecar/email-in/webhook",
        headers={"Authorization": "Bearer whsec_kai_test_123"},
        json=postmark_payload,
    )
    assert pm_ok.status_code == 201, pm_ok.text
    staged2 = pm_ok.json()
    assert staged2["sender"] == "concierge@resortpartner.com"
    assert db.query(StagedEmail).count() == 2


# ──── 4. Automated Milestone Scheduler (T-60 / T-30 / T-14 / T-7) ────

def test_milestone_sweep_with_cron_secret_and_idempotency(test_db_client, monkeypatch):
    client, db = test_db_client
    monkeypatch.setattr(settings, "CRON_SECRET", "cron_secret_kai_2027")

    # Seed a cohort starting exactly 30 days from reference date 2027-01-01 -> 2027-01-31
    cohort = SanctuaryCohort(
        slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="Jan 31–Feb 4, 2027",
        capacity_limit=14,
        spots_remaining=12,
        status="OPEN",
    )
    db.add(cohort)

    # Guest 1: incomplete (no flight, pending waiver, balance due)
    c1 = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Incomplete Guest",
        email="incomplete@guest-inbox.com",
        waiver_status="PENDING",
        medical_clearance_status="PENDING_REVIEW",
    )
    t1 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=c1.id,
        client_name=c1.full_name,
        client_email=c1.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 31–Feb 4, 2027",
        status="CONFIRMED",
        total_investment=4850.0,
        deposit_amount=1455.0,
        final_balance=3395.0,
        final_balance_status="SCHEDULED",
        smart_flight={},
    )

    # Guest 2: 100% ready
    c2 = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Ready Guest",
        dietary_requirements="No allergies",
        email="ready@guest-inbox.com",
        passport_expiry="2032-01-01",
        waiver_status="SIGNED",
        medical_clearance_status="CLEARED",
        passport_valid_6mo=True,
    )
    t2 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=c2.id,
        client_name=c2.full_name,
        client_email=c2.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 31–Feb 4, 2027",
        status="CONFIRMED",
        total_investment=4850.0,
        deposit_amount=1455.0,
        final_balance=0.0,
        final_balance_status="PAID",
        smart_flight={"flight_number": "UA 1420"},
    )
    db.add_all([c1, t1, c2, t2])
    db.commit()

    # Temporarily remove admin override to test pure CRON_SECRET auth!
    saved_admin_override = app.dependency_overrides.pop(get_current_admin, None)
    try:
        # Unauthenticated rejected
        unauth = client.post(
            "/api/v1/sidecar/crm/run-milestone-sweep",
            json={"reference_date": "2027-01-01"},
        )
        assert unauth.status_code == 401

        # First sweep stages exactly 1 T-30 draft for Incomplete Guest
        first = client.post(
            "/api/v1/sidecar/crm/run-milestone-sweep",
            headers={"Authorization": "Bearer cron_secret_kai_2027"},
            json={"reference_date": "2027-01-01"},
        )
        assert first.status_code == 200, first.text
        data1 = first.json()
        assert data1["staged_count"] == 1
        assert data1["skipped_duplicates"] == 0
        assert data1["staged_drafts"][0]["milestone"] == "T-30"
        assert data1["staged_drafts"][0]["guest_name"] == "Incomplete Guest"

        # Verify ActionDraft is pending_review (strict human-in-the-loop)
        drafts = db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser").all()
        assert len(drafts) == 1
        assert drafts[0].status == "pending_review"
        assert "30 days away" in drafts[0].content and "[T-30]" not in drafts[0].content

        # Second sweep is 100% idempotent
        second = client.post(
            "/api/v1/sidecar/crm/run-milestone-sweep",
            headers={"Authorization": "Bearer cron_secret_kai_2027"},
            json={"reference_date": "2027-01-01"},
        )
        assert second.status_code == 200
        data2 = second.json()
        assert data2["staged_count"] == 0
        assert data2["skipped_duplicates"] == 1
        assert db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser").count() == 1
    finally:
        if saved_admin_override is not None:
            app.dependency_overrides[get_current_admin] = saved_admin_override


# ──── 5. Guest Self-Service Document Upload ────

def test_guest_document_upload_persists_and_stages_review(test_db_client):
    client, db = test_db_client
    guest_rec = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Camila Vance",
        email="camila.vance@guest-inbox.com",
        passport_valid_6mo=False,
        # Verification derives the six-month rule from the expiry on file, so the guest needs one.
        passport_expiry="2032-03-01",
        uploaded_documents=[],
        activity_log=[],
    )
    db.add(guest_rec)
    db.commit()

    guest_principal = GuestPrincipal(
        guest_id=guest_rec.id,
        email=guest_rec.email,
        session_id="guest-sess-1",
        cohort_ids=["puerto-vallarta-2027"],
        session={"email": guest_rec.email},
    )
    app.dependency_overrides[get_optional_guest] = lambda: guest_principal

    # 1. Valid passport PDF upload
    resp = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "passport"},
        files={"file": ("passport_scan.pdf", io.BytesIO(b"%PDF-1.4 fake passport bytes"), "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    res_json = resp.json()
    assert res_json["success"] is True
    assert res_json["document"]["doc_type"] == "passport"
    assert res_json["total_documents"] == 1

    db.refresh(guest_rec)
    # Strict governance: unreviewed upload must NOT prematurely flip passport_valid_6mo to True!
    assert guest_rec.passport_valid_6mo is False
    assert len(guest_rec.uploaded_documents) == 1
    assert guest_rec.uploaded_documents[0]["original_filename"] == "passport_scan.pdf"
    assert any(a.get("type") == "DOCUMENT_UPLOAD" for a in guest_rec.activity_log)

    review_draft = db.query(ActionDraft).filter(
        ActionDraft.type == "clinical_document_review",
        ActionDraft.recipient_email == guest_rec.email,
    ).first()
    assert review_draft is not None
    assert review_draft.status == "pending_review"

    # 2. Disallowed extension rejected
    bad_ext = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "travel_insurance"},
        files={"file": ("malware.exe", io.BytesIO(b"MZ..."), "application/octet-stream")},
    )
    assert bad_ext.status_code == 422

    # 3. Admin CRM detail serializes uploaded_documents, streams durably from DB even if disk file is gone, and marks VERIFIED
    doc_id = res_json["document"]["id"]
    stored_path = Path(os.environ["KAI_GUEST_DOCS_DIR"]) / res_json["document"]["stored_filename"]
    if stored_path.exists():
        stored_path.unlink()  # Simulate Vercel serverless cold-start / ephemeral /tmp wipe!

    detail_resp = client.get(f"/api/v1/sidecar/crm/clients/{guest_rec.id}")
    assert detail_resp.status_code == 200
    assert len(detail_resp.json()["client"]["uploaded_documents"]) == 1

    dl_resp = client.get(f"/api/v1/sidecar/crm/clients/{guest_rec.id}/documents/{doc_id}")
    assert dl_resp.status_code == 200
    assert b"%PDF-1.4" in dl_resp.content

    ver_resp = client.patch(
        f"/api/v1/sidecar/crm/clients/{guest_rec.id}/documents/{doc_id}/verify",
        json={"verification_status": "VERIFIED", "notes": "Valid through 2032"},
    )
    assert ver_resp.status_code == 200, ver_resp.text
    assert ver_resp.json()["document"]["verification_status"] == "VERIFIED"
    db.refresh(guest_rec)
    # NOW passport_valid_6mo flips True after explicit staff verification of a passport valid 6+ months out.
    assert guest_rec.passport_valid_6mo is True

    # Verifying a scan never vouches for an expiry that is missing or too close.
    guest_rec.passport_expiry = (date.today() + timedelta(days=30)).isoformat()
    guest_rec.passport_valid_6mo = False
    db.commit()
    short_resp = client.patch(
        f"/api/v1/sidecar/crm/clients/{guest_rec.id}/documents/{doc_id}/verify",
        json={"verification_status": "VERIFIED"},
    )
    assert short_resp.status_code == 200, short_resp.text
    db.refresh(guest_rec)
    assert guest_rec.passport_valid_6mo is False


# ──── 6. Communications Health & Copilot Ops Tools ────

def test_communications_health_and_copilot_ops_tools(test_db_client, monkeypatch):
    client, db = test_db_client
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_live_secret_value")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "super_secret_smtp_pass")

    h_resp = client.get("/api/v1/health/communications")
    assert h_resp.status_code == 200, h_resp.text
    h_data = h_resp.json()
    assert h_data["email_mode"] == "LIVE (Resend + SMTP Fallback)"
    assert h_data["resend_configured"] is True
    assert h_data["smtp_fallback_configured"] is True
    # Ensure zero secrets leak in response text
    assert "re_live_secret_value" not in h_resp.text
    assert "super_secret_smtp_pass" not in h_resp.text

    # Copilot voice/text planning for comms health & milestone sweep
    from backend.sidecar.services.copilot_toolkit import plan_universal_actions
    health_plan = plan_universal_actions("Check email SMTP status", db=db, admin=OPERATOR)
    assert health_plan is not None
    assert health_plan["handled"] is True
    assert "LIVE (Resend + SMTP Fallback)" in health_plan["response_text"]

    sweep_plan = plan_universal_actions("Run the milestone sweep", db=db, admin=OPERATOR)
    assert sweep_plan is not None
    assert sweep_plan["handled"] is True
    assert sweep_plan["safety_tier"] == "tier_c"
    assert "Reminders checked" in sweep_plan["response_text"]


# ──── 7. Production DB Schema Migration Verification ────

def test_db_schema_migration_adds_new_columns():
    """Verifies _init_db_schema safely adds all newly introduced columns to legacy tables."""
    from backend import database as db_mod

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        # Simulate older crm_clients & sanctuary_cohorts tables missing the new columns
        conn.execute(text(
            "CREATE TABLE crm_clients (id VARCHAR(36) PRIMARY KEY, crm_contact_id VARCHAR(64), "
            "full_name VARCHAR(128), email VARCHAR(128))"
        ))
        conn.execute(text(
            "CREATE TABLE sanctuary_cohorts (id VARCHAR(36) PRIMARY KEY, slug VARCHAR(64), title VARCHAR(128))"
        ))

    old_engine = db_mod.engine
    try:
        db_mod.engine = engine
        db_mod._init_db_schema()
        insp = inspect(engine)
        client_cols = {c["name"] for c in insp.get_columns("crm_clients")}
        cohort_cols = {c["name"] for c in insp.get_columns("sanctuary_cohorts")}
        assert {"uploaded_documents", "seeking_roommate", "roommate_preferences", "referred_by", "alumni_cohorts"}.issubset(client_cols)
        assert {"resort_name", "gateway_airport", "room_tiers", "attrition_cutoff"}.issubset(cohort_cols)
    finally:
        db_mod.engine = old_engine
        engine.dispose()
