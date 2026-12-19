"""
Round 14 — Garbage In, Beauty Out (Custom Group Inquiries, Cirium/Expedia Webhooks & Wellness Quiz)
===================================================================================================
Tests 3 remaining ingestion surfaces under adversarial & messy real-world payloads:
  1. Custom Group Retreat Inquiry (POST /api/v1/retreats/custom-group):
     - Rejects invalid groupSize (<= 0 or > 200) with 422
     - Strips <script>/HTML & zero-width chars from organizerName, somaticGoals, targetDates
     - Normalizes email to lowercase across CustomGroupInquiry & mirrored StagingIntake
  2. Cirium Flight Desk & Expedia Hospitality Webhooks (/webhooks/flight-desk, /webhooks/hospitality):
     - Survives nested dict/list types ({"passenger": {"name": "Elena"}, "provider": ["bad"], "event_type": 123})
       without crashing SQLAlchemy (InterfaceError)
     - Strips <script> from passenger/flight/eta and normalizes '  ua-1420  ' -> 'UA 1420'
     - Enforces X-Event-ID idempotency deduplication
  3. Somatic Stress Assessment (POST /api/v1/wellness/stress-assessment):
     - Handles chaotic emoji/HTML symptoms & boundary hours/sleep scores cleanly without 500
"""

import os
import sys
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from backend.main import app
from backend.database import Base, get_db
from backend.dependencies.auth import get_current_admin, verify_webhook_signature
from backend.services.auth_service import AdminPrincipal
from backend.models import ActionDraft, CustomGroupInquiry
from backend.sidecar.models import StagingIntake, WebhookEventLog


@pytest.fixture
def r14_env():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    def override_admin():
        return AdminPrincipal(
            id="admin-r14",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r14",
        )

    async def override_wh_sig():
        return True

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin
    app.dependency_overrides[verify_webhook_signature] = override_wh_sig

    db = TestingSessionLocal()
    try:
        yield TestClient(app), db
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. CUSTOM GROUP RETREAT INQUIRY — BOUNDS & SANITIZATION
# =============================================================================

def test_custom_group_inquiry_rejects_bad_group_size_and_sanitizes_html(r14_env):
    """Rejects <=0 or >200 groupSize (422); strips <script>/zero-width & lowercases email in DB + StagingIntake."""
    client, db = r14_env

    for bad_size in (0, -5, 500):
        r_bad = client.post(
            "/api/v1/retreats/custom-group",
            json={
                "organizerName": "Marcus Vance",
                "email": "marcus@corp.com",
                "groupSize": bad_size,
                "targetDestination": "puerto-vallarta-2027",
                "targetDates": "Fall 2027",
            },
        )
        assert r_bad.status_code == 422, f"Expected 422 for groupSize={bad_size}, got {r_bad.status_code}: {r_bad.text}"

    r_ok = client.post(
        "/api/v1/retreats/custom-group",
        json={
            "organizerName": "  \u200b<script>x</script>Marcus   Vance  ",
            "email": "Marcus.Vance@Corp.COM",
            "phone": "  +1 312-555-7000  ",
            "groupSize": 12,
            "targetDestination": "puerto-vallarta-2027",
            "targetDates": "<b>October 2027</b>",
            "somaticGoals": "<script>alert(1)</script>Executive burnout recovery",
        },
    )
    assert r_ok.status_code == 201, r_ok.text

    inq = db.query(CustomGroupInquiry).first()
    assert inq is not None
    assert inq.organizer_name == "Marcus Vance"
    assert inq.email == "marcus.vance@corp.com"
    assert "<script>" not in (inq.somatic_goals or "").lower()
    assert "<b>" not in (inq.target_dates or "").lower()

    intake = db.query(StagingIntake).first()
    assert intake is not None
    assert intake.client_name == "Marcus Vance"
    assert intake.email == "marcus.vance@corp.com"


# =============================================================================
# 2. CIRIUM FLIGHT-DESK & EXPEDIA HOSPITALITY WEBHOOKS — WEIRD JSON TYPES
# =============================================================================

def test_flight_desk_and_hospitality_webhooks_survive_nested_types_and_xss(r14_env):
    """Webhooks with nested dict/list fields never crash SQLAlchemy InterfaceError; strip XSS & dedup X-Event-ID."""
    client, db = r14_env

    # 1. Cirium webhook with nested passenger dict, messy flight, invalid delay_minutes, and list event_type
    r_flt = client.post(
        "/api/v1/sidecar/webhooks/flight-desk",
        headers={"X-Event-ID": "cirium-evt-r14-1"},
        json={
            "event_type": ["flight.delayed"],
            "passenger": {"name": "<script>alert(1)</script>  Elena   Rostova  "},
            "flight": "  ua-1420  ",
            "delay_minutes": "about forty five",
            "eta": "<script>x</script>16:45 UTC",
        },
    )
    assert r_flt.status_code == 200, r_flt.text
    assert r_flt.json()["success"] is True

    draft = db.query(ActionDraft).filter(ActionDraft.type == "flight_delay_chauffeur_update").first()
    assert draft is not None and draft.status == "pending_review"
    assert draft.guest_name == "Elena Rostova"
    assert "UA 1420" in draft.content
    assert "<script>" not in draft.content.lower()

    # Replay same X-Event-ID -> idempotent duplicate response
    r_flt_dup = client.post(
        "/api/v1/sidecar/webhooks/flight-desk",
        headers={"X-Event-ID": "cirium-evt-r14-1"},
        json={"passenger": "Elena Rostova", "flight": "UA 1420"},
    )
    assert r_flt_dup.status_code == 200
    assert r_flt_dup.json().get("duplicate") is True

    # 2. Hospitality webhook with non-string provider & event_type
    r_hosp = client.post(
        "/api/v1/sidecar/webhooks/hospitality",
        headers={"X-Event-ID": "expedia-evt-r14-1"},
        json={"provider": ["expedia_pms"], "event_type": {"type": "booking.confirmed"}},
    )
    assert r_hosp.status_code == 200, r_hosp.text
    assert r_hosp.json()["success"] is True
    assert db.query(WebhookEventLog).filter(WebhookEventLog.provider_event_id == "expedia-evt-r14-1").count() == 1


# =============================================================================
# 3. SOMATIC STRESS ASSESSMENT — CHAOTIC SYMPTOMS & BOUNDARIES
# =============================================================================

def test_wellness_stress_assessment_survives_chaotic_inputs(r14_env):
    """Emoji/HTML primarySymptom & extreme hours/sleep values return a clean recommendation without 500."""
    client, _ = r14_env
    resp = client.post(
        "/api/v1/wellness/stress-assessment",
        json={
            "primarySymptom": "🔥🔥 <script>alert(1)</script> burnout & insomnia",
            "workOverdriveHours": 75,
            "sleepQualityScale": 2,
            "travelReadiness": "ready",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("recommendedRetreatSlug")
    assert body.get("recommendedFrequencyHz")
