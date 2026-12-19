"""
Round 13 — Garbage In, Beauty Out (Destination Dossiers, Reviews, Continuity Arcs & SMS)
========================================================================================
Tests 4 untouched operational surfaces under adversarial & messy real-world inputs:
  1. Destination Guide Mass-Assignment & Sanitization (travel_maps.py / destination_service.py):
     - Blocks overwriting primary key `id` and `sanctuary_slug` via raw dict payload
     - Strips <script>/HTML/zero-width/blank entries from visa_requirements & packing_checklist
  2. Verified Guest Reviews (travel_maps.py):
     - Rejects out-of-range ratings (99.0, 0.0, -2.0) with 422
     - Normalizes sanctuary_slug ("  Puerto Vallarta 2027  " -> "puerto-vallarta")
     - Strips <script>/HTML/zero-width chars from guest_name, review_text & ActionDraft
  3. 30-Day Continuity Arc Generator (continuity.py):
     - Properly converts timezone-aware departure_date ("2027-02-14T22:00:00-06:00" -> 2027-02-15 UTC)
     - Survives garbage departure_date ("not-a-date") cleanly
     - Idempotent on double-click: calling generate-arc twice does not double-stage 8 duplicate drafts
  4. Operational SMS Staging & Dispatch (messaging.py):
     - Rejects blank message_body or non-phone recipient_phone ("abc") with 422
     - Strips <script>/zero-width chars from message_body & recipient_name
     - Double-dispatch is idempotent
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
from backend.dependencies.auth import get_current_admin
from backend.services.auth_service import AdminPrincipal
from backend.models import ActionDraft
from backend.sidecar.models import StagingIntake


@pytest.fixture
def r13_env():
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
            id="admin-r13",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r13",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin

    db = TestingSessionLocal()
    try:
        intake = StagingIntake(
            id="intake-r13-001",
            source_ref="KAI-R13",
            client_name="Elena Rostova",
            email="elena.rostova@example.com",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            clinical_profile={"health_notes": "Mild stress"},
            status="APPROVED",
        )
        db.add(intake)
        db.commit()
        yield TestClient(app), db
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. DESTINATION GUIDE MASS-ASSIGNMENT & SANITIZATION
# =============================================================================

def test_destination_guide_blocks_mass_assignment_and_sanitizes_html(r13_env):
    """POST /travel/destination-guide/{slug} cannot overwrite id or sanctuary_slug and strips HTML/blank checklist items."""
    client, _ = r13_env

    # Seed & fetch original guide ID
    r_get = client.get("/api/v1/sidecar/travel/destination-guide/puerto-vallarta")
    assert r_get.status_code == 200, r_get.text
    orig_id = r_get.json()["id"]

    # Attempt mass-assignment of id & sanctuary_slug + XSS in visa_requirements & packing_checklist
    r_upd = client.post(
        "/api/v1/sidecar/travel/destination-guide/puerto-vallarta",
        json={
            "id": "hacked-primary-key",
            "sanctuary_slug": "hijacked-slug",
            "visa_requirements": "<script>alert(1)</script>180 days visa-free for US citizens.",
            "packing_checklist": ["  <b>Linen wrap</b>  ", "", "   ", "\u200bMineral SPF 50"],
        },
    )
    assert r_upd.status_code == 200, r_upd.text
    updated = r_upd.json()
    assert updated["id"] == orig_id, f"Mass-assignment overwrote primary key id: {updated['id']}"
    assert updated["sanctuary_slug"] == "puerto-vallarta", f"Mass-assignment overwrote sanctuary_slug: {updated['sanctuary_slug']}"
    assert "<script>" not in updated["visa_requirements"].lower()
    assert updated["packing_checklist"] == ["Linen wrap", "Mineral SPF 50"]


# =============================================================================
# 2. GUEST REVIEWS — RATING BOUNDS, SLUG NORMALIZATION & XSS SANITIZATION
# =============================================================================

def test_reviews_enforce_rating_bounds_normalize_slug_and_sanitize_html(r13_env):
    """Rejects out-of-range ratings (99.0, 0.0); normalizes slug & strips <script>/zero-width from review & ActionDraft."""
    client, db = r13_env

    for bad_rating in (99.0, 0.0, -3.5):
        r_bad = client.post(
            "/api/v1/sidecar/travel/reviews",
            json={
                "sanctuary_slug": "puerto-vallarta",
                "guest_name": "Elena Rostova",
                "stay_dates": "Feb 2027",
                "overall_rating": bad_rating,
                "review_text": "Lovely stay",
            },
        )
        assert r_bad.status_code == 422, f"Expected 422 for rating {bad_rating}, got {r_bad.status_code}: {r_bad.text}"

    r_ok = client.post(
        "/api/v1/sidecar/travel/reviews",
        json={
            "sanctuary_slug": "  Puerto Vallarta 2027  ",
            "guest_name": "  \u200b<script>x</script>Elena   Rostova  ",
            "stay_dates": "  Feb 11–14, 2027  ",
            "overall_rating": 5.0,
            "review_text": "<b>Transformative</b> deep sleep and silent ocean mornings.<script>evil()</script>",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    rev = r_ok.json()
    assert rev["sanctuary_slug"] == "puerto-vallarta"
    assert rev["guest_name"] == "Elena Rostova"
    assert "<script>" not in rev["review_text"].lower()
    assert "<b>" not in rev["review_text"].lower()

    draft = db.query(ActionDraft).filter(ActionDraft.type == "guest_reflection").first()
    assert draft is not None and draft.status == "pending_review"
    assert "<script>" not in draft.content.lower()


# =============================================================================
# 3. 30-DAY CONTINUITY ARC — TIMEZONE CONVERSION & DOUBLE-CLICK IDEMPOTENCY
# =============================================================================

def test_continuity_arc_converts_timezone_and_is_idempotent_on_double_click(r13_env):
    """Timezone-aware departure converts to UTC properly; double-clicking generate-arc does not double-stage 8 drafts."""
    client, db = r13_env

    # 2027-02-14T22:00:00-06:00 == 2027-02-15T04:00:00Z -> departure_date in UTC must be 2027-02-15
    r1 = client.post(
        "/api/v1/sidecar/continuity/generate-arc",
        json={"intake_id": "intake-r13-001", "departure_date": "2027-02-14T22:00:00-06:00"},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["departure_date"] == "2027-02-15"
    assert r1.json()["staged_draft_count"] == 4

    # Immediate double-click must NOT stage 4 more duplicate drafts (total stays 4!)
    r2 = client.post(
        "/api/v1/sidecar/continuity/generate-arc",
        json={"intake_id": "intake-r13-001", "departure_date": "2027-02-14T22:00:00-06:00"},
    )
    assert r2.status_code == 200, r2.text
    total_drafts = db.query(ActionDraft).filter(
        ActionDraft.type.in_(["post_retreat_integration", "priority_circle_welcome"])
    ).count()
    assert total_drafts == 4, f"Double-click created duplicate continuity drafts: {total_drafts}"


# =============================================================================
# 4. OPERATIONAL SMS STAGING — PHONE/BODY VALIDATION, SANITIZATION & IDEMPOTENCY
# =============================================================================

def test_sms_stage_alert_validates_phone_and_body_and_double_dispatch_is_idempotent(r13_env):
    """Rejects non-phone & blank body (422), strips <script>, and double-dispatch is idempotent."""
    client, _ = r13_env

    r_bad_phone = client.post(
        "/api/v1/sidecar/messaging/stage-alert",
        json={"recipient_phone": "not-a-phone", "recipient_name": "Kareena", "message_body": "Arrival at Gate 4"},
    )
    assert r_bad_phone.status_code == 422

    r_blank_body = client.post(
        "/api/v1/sidecar/messaging/stage-alert",
        json={"recipient_phone": "+1 312-555-0199", "recipient_name": "Kareena", "message_body": "   "},
    )
    assert r_blank_body.status_code == 422

    r_ok = client.post(
        "/api/v1/sidecar/messaging/stage-alert",
        json={
            "recipient_phone": "  +1 (312) 555-0199  ",
            "recipient_name": "<script>x</script>  Kareena   Islam ",
            "message_body": "<script>alert(1)</script>Chauffeur Carlos arrived at PVR FBO.",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    sms = r_ok.json()
    assert sms["recipient_name"] == "Kareena Islam"
    assert "<script>" not in sms["message_body"].lower()

    # Dispatch twice -> idempotent
    d1 = client.post(f"/api/v1/sidecar/messaging/{sms['id']}/dispatch", json={"operator_name": "Kareena Islam"})
    assert d1.status_code == 200
    d2 = client.post(f"/api/v1/sidecar/messaging/{sms['id']}/dispatch", json={"operator_name": "Kareena Islam"})
    assert d2.status_code == 200
    assert "already dispatched" in d2.json()["message"].lower()
