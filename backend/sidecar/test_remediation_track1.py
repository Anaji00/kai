"""Regression tests for Track 1 of the remediation plan: clinical screening, private details, sign-in and guest links."""
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.main import app
from backend.models import PortalSession
from backend.services.auth_service import issue_guest_otp, verify_guest_otp
from backend.sidecar.models import StagingIntake
from backend.sidecar.services.clinical_governance_engine import DeterministicClinicalEngine, active_clinical_hold, screen_intake
from backend.sidecar.services.guest_portal_service import generate_guest_magic_token
from backend.sidecar.services.guest_safety import kitchen_notes
from backend.sidecar.services.reconciliation import parse_voucher_text

init_db()
SIDECAR = "/api/v1/sidecar"


def evaluate(**profile):
    return DeterministicClinicalEngine.evaluate("Test Guest", "puerto-vallarta-2027", profile, None)


def new_intake(**fields):
    ref = f"KAI-{uuid.uuid4().hex[:8].upper()}"
    with SessionLocal() as db:
        intake = StagingIntake(**{
            "source_ref": ref, "client_name": "Track One", "email": f"{ref.lower()}@example.com", "phone": "+15550100",
            "sanctuary_slug": "puerto-vallarta-2027", "room_tier": "Suite", "clinical_profile": {}, "status": "PENDING_APPROVAL",
            **fields,
        })
        db.add(intake)
        db.commit()
        return str(intake.id), intake.email


# ──── Clinical screening ────

@pytest.mark.parametrize("text", [
    "No surgeries, epilepsy since childhood", "epileptic", "carries an EpiPen", "no issues but pregnant",
    "BP 120/80 then 175/110", "No sauna please - pregnant", "I have no tolerance for peanuts - anaphylaxis",
])
def test_a_disclosed_condition_holds_the_booking(text):
    assert evaluate(health_notes=text).hard_hold, text


@pytest.mark.parametrize("text", [
    "No history of seizures or epilepsy", "never had seizures, pregnancy or stroke", "no known allergies", "not pregnant", "None",
])
def test_a_plain_denial_does_not_hold_the_booking(text):
    assert not evaluate(health_notes=text).hard_hold, text


def test_missing_medication_list_is_not_an_error():
    assert not evaluate(medication_list=None).hard_hold


def test_a_clearance_lifts_only_the_condition_it_was_given_for():
    intake = StagingIntake(client_name="Track One", sanctuary_slug="puerto-vallarta-2027", clinical_profile={"health_notes": "epileptic"})
    hold = screen_intake(intake)
    assert hold
    intake.consultation_thesis = {**intake.consultation_thesis, "clinical_hold_override": {"deterministic_hash": hold["deterministic_hash"]}}
    assert screen_intake(intake) is None
    intake.clinical_profile = {"health_notes": "epileptic and pregnant"}
    assert screen_intake(intake)
    assert active_clinical_hold(intake.consultation_thesis)


def test_an_edit_cannot_replace_the_screening_result(admin_client):
    intake_id, _ = new_intake(clinical_profile={"health_notes": "epileptic"})
    res = admin_client.patch(f"{SIDECAR}/intakes/{intake_id}", json={"consultation_thesis": {}, "special_requests": "late arrival"})
    assert res.status_code in (200, 422), res.text
    res = admin_client.post(f"{SIDECAR}/intakes/{intake_id}/crm-commit", json={})
    assert res.status_code == 409, res.text


def test_kitchen_notes_leave_out_medication():
    notes = kitchen_notes("vegan, on Zoloft. Allergic to peanuts")
    assert "peanut" in notes.lower() and "zoloft" not in notes.lower()


def test_a_hostile_voucher_is_read_quickly():
    started = time.monotonic()
    parse_voucher_text("Confirmation" + " " * 50_000 + "Total" + " " * 50_000)
    assert time.monotonic() - started < 2


# ──── Guest links and sessions ────

def private_link(intake_id, email, **extra):
    with SessionLocal() as db:
        return generate_guest_magic_token(intake_id=intake_id, client_name="Track One", email=email,
                                          sanctuary_slug="puerto-vallarta-2027", room_tier="Suite", db=db, **extra)


def test_a_private_link_works_once_and_opens_a_working_session():
    intake_id, email = new_intake()
    link = private_link(intake_id, email, wellness_profile={"primary_focus": "sleep", "health_notes": "epileptic"})
    assert link["portal_url"].startswith(settings.PUBLIC_SITE_URL.rstrip("/"))
    guest = TestClient(app)
    assert guest.post("/api/auth/guest/verify", json={"magic_token": link["token"]}).status_code == 200
    me = guest.get(f"{SIDECAR}/guest-portal/me")
    assert me.status_code == 200, me.text
    assert "epileptic" not in me.text
    assert TestClient(app).post("/api/auth/guest/verify", json={"magic_token": link["token"]}).status_code == 401


def test_guest_verification_is_limited_per_address():
    guest = TestClient(app, client=("203.0.113.77", 5000))
    codes = [guest.post("/api/auth/guest/verify", json={"magic_token": f"wrong-{i}-{'x' * 30}"}).status_code for i in range(22)]
    assert codes[0] == 401 and codes[-1] == 429


def test_a_guest_code_is_accepted_once():
    email, ref = f"{uuid.uuid4().hex[:8]}@example.com", f"KAI-{uuid.uuid4().hex[:8].upper()}"
    with SessionLocal() as db:
        code = issue_guest_otp(db, email, ref)
        assert verify_guest_otp(db, email, ref, code)
        assert not verify_guest_otp(db, email, ref, code)


def test_a_guest_sign_out_ends_the_session(guest_client):
    copy = TestClient(app, cookies=dict(guest_client.cookies))
    assert copy.get(f"{SIDECAR}/guest-portal/me").status_code == 200
    assert guest_client.post("/api/auth/guest/logout").status_code == 200
    assert copy.get(f"{SIDECAR}/guest-portal/me").status_code == 401


# ──── Operator sessions ────

def test_changing_the_token_version_ends_an_open_session(admin_client):
    assert admin_client.get("/api/auth/me").status_code == 200
    with SessionLocal() as db:
        session = db.query(PortalSession).order_by(PortalSession.created_at.desc()).first()
        session.token_version += 1
        db.commit()
    assert admin_client.get("/api/auth/me").status_code == 401


def test_signing_out_with_a_bearer_token_ends_that_session(admin_client):
    api = TestClient(app, headers={"Authorization": f"Bearer {admin_client.cookies['kai_access_token']}"})
    assert api.get("/api/auth/me").status_code == 200
    assert api.post("/api/auth/operator/logout").status_code == 200
    assert api.get("/api/auth/me").status_code == 401


def test_a_foreign_csrf_cookie_is_replaced(admin_client):
    admin_client.cookies.set("kai_csrf_token", "stale.token", domain="testserver.local", path="/")
    res = admin_client.get("/api/auth/me")
    assert "kai_csrf_token" in res.headers.get("set-cookie", "")


# ──── The live site with ENVIRONMENT left on "development" ────

@pytest.fixture()
def live_site(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("VERCEL_ENV", "production")


def test_live_cookies_are_secure_whatever_environment_says(live_site):
    from backend.testing import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD, ensure_test_admin
    with SessionLocal() as db:
        ensure_test_admin(db)
    res = TestClient(app).post("/api/auth/operator/login", json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD})
    assert res.status_code == 200, res.text
    cookies = res.headers.get_list("set-cookie")
    assert cookies and all("secure" in c.lower() for c in cookies)


def test_published_secrets_switch_the_webhook_off_and_leave_the_site_up(live_site, monkeypatch):
    from backend.config import _DEV_DEFAULT_SECRETS
    monkeypatch.setattr(settings, "WEBHOOK_HMAC_SECRET", _DEV_DEFAULT_SECRETS["WEBHOOK_HMAC_SECRET"])
    with TestClient(app) as site:  # runs startup
        assert site.get("/api/v1/health").status_code == 200
        res = site.post(f"{SIDECAR}/email-in", json={}, headers={"X-KAI-Signature-256": "x", "X-KAI-Timestamp": "1"})
        assert res.status_code == 503, res.text


def test_a_spoofed_vercel_header_does_not_set_the_address():
    from starlette.requests import Request
    from backend.dependencies.auth import client_ip
    scope = {"type": "http", "client": ("198.51.100.1", 1), "headers": [(b"x-vercel-id", b"x"), (b"x-real-ip", b"203.0.113.9")]}
    assert client_ip(Request(scope)) == "198.51.100.1"
