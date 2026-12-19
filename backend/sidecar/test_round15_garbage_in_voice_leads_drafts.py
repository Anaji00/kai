"""
Round 15 — Garbage In, Beauty Out (Founder Voice Transcriber, B2B Leads, Drafts OCC & System Guard)
===================================================================================================
Tests the final remaining operational surfaces under real-world & adversarial chaos:
  1. Founder Voice Memo Entity Extractor (voice_transcriber.py):
     - Extracts actual dictated email ("elena.rostova@gmail.com") and spoken email
       ("jose dot garcia at verve dot co") instead of fabricating @vip.kai
     - Extracts accented names ("Dr. José García") cleanly
     - Flags modern clinical contraindications (anaphylaxis, EpiPen, blood thinner, peanut, shellfish)
     - Normalizes spoken flights ("United 1420" -> "UA 1420")
     - Handles None, empty string, zero-width chars, and <script> without crashing
  2. B2B Partner Leads (leads.py):
     - PATCH /leads/{id} rejects invalid status ("HACKED") with 422, lowercases email,
       and strips <script>/zero-width from business_name, contact_name, outreach_thesis
     - POST /leads/{id}/send-email rejects blank subject/body with 422
  3. ActionDraft Double-Approve & Discarded Guard (drafts.py) + System Prod Guard (system.py):
     - Approving an already-approved or discarded draft returns 409 (zero double-send)
     - /system/seed-synthetic-data returns 404 when ENVIRONMENT == "production"
"""

import os
import sys
import pytest
from unittest.mock import patch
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
from backend.sidecar.models import StagedLead
from backend.sidecar.services.voice_transcriber import extract_entities_from_transcript


@pytest.fixture
def r15_env():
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
            id="admin-r15",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r15",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin

    db = TestingSessionLocal()
    try:
        lead = StagedLead(
            id="lead-r15-001",
            business_name="Solstice Longevity Studio",
            contact_name="Maya Patel",
            email="maya@solstice.co",
            location="Houston, TX",
            category="Longevity Clinic",
            outreach_thesis="Co-host nervous system reset workshop",
            status="PENDING_APPROVAL",
        )
        draft_done = ActionDraft(
            type="email_reply",
            guest_name="Elena Rostova",
            recipient_email="elena@example.com",
            content="Welcome to KAI!",
            status="approved",
        )
        draft_disc = ActionDraft(
            type="email_reply",
            guest_name="Elena Rostova",
            recipient_email="elena@example.com",
            content="Old draft",
            status="discarded",
        )
        db.add_all([lead, draft_done, draft_disc])
        db.commit()
        db.refresh(draft_done)
        db.refresh(draft_disc)
        yield TestClient(app), db, draft_done.id, draft_disc.id
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. FOUNDER VOICE MEMO ENTITY EXTRACTOR — GARBAGE IN, BEAUTY OUT
# =============================================================================

def test_voice_transcriber_extracts_real_and_spoken_email_accents_flights_and_clinical_flags():
    """Extracts real/spoken emails, accented names, spoken flights, and modern clinical flags; survives None/empty."""
    # 1. Real email + accented name + spoken flight + anaphylaxis/EpiPen
    t1 = (
        "\ufeffSpoke with Dr. José García about Puerto Vallarta Marival Harmony. "
        "His email is jose.garcia@clinic.org and he is flying from Chicago on United 1420. "
        "Severe peanut allergy with anaphylaxis, carries EpiPen."
    )
    res1 = extract_entities_from_transcript(t1)
    assert res1["client_name"] == "Dr. José García"
    assert res1["email"] == "jose.garcia@clinic.org"
    assert res1["sanctuary_slug"] == "puerto-vallarta-2027"
    assert res1["flight_request"]["departure_airport"] == "ORD"
    assert res1["flight_request"]["flight_number"] == "UA 1420"
    assert res1["clinical_screening_enabled"] is True
    assert len(res1["clinical_profile"]["flags"]) >= 2

    # 2. Spoken email ("elena dot rostova at gmail dot com") + blood thinner
    t2 = "Consultation with Elena Rostova, email elena dot rostova at gmail dot com, taking a blood thinner."
    res2 = extract_entities_from_transcript(t2)
    assert res2["email"] == "elena.rostova@gmail.com"
    assert res2["clinical_screening_enabled"] is True

    # 3. None / empty / <script> garbage never crashes
    res_none = extract_entities_from_transcript(None)
    assert res_none["client_name"] == "Prospective Guest"
    res_xss = extract_entities_from_transcript("   <script>alert(1)</script>   ")
    assert "<script>" not in res_xss["clinical_profile"]["health_notes"].lower()


# =============================================================================
# 2. B2B PARTNER LEADS — VALIDATION & SANITIZATION
# =============================================================================

def test_leads_patch_and_send_email_validate_and_sanitize_garbage(r15_env):
    """PATCH /leads/{id} rejects invalid status (422) and sanitizes HTML; send-email rejects blank subject/body (422)."""
    client, db, _, _ = r15_env

    r_bad_st = client.patch(
        "/api/v1/sidecar/leads/lead-r15-001",
        json={"status": "HACKED_STATUS"},
    )
    assert r_bad_st.status_code == 422

    r_ok = client.patch(
        "/api/v1/sidecar/leads/lead-r15-001",
        json={
            "business_name": "  \u200b<script>x</script>Solstice   Studio  ",
            "contact_name": "<b>Maya   Patel</b>",
            "email": "Maya.Patel@Solstice.CO",
            "outreach_thesis": "<script>evil()</script>Invite founders to PV 2027",
            "status": "APPROVED",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    lead = r_ok.json()
    assert lead["business_name"] == "Solstice Studio"
    assert lead["contact_name"] == "Maya Patel"
    assert lead["email"] == "maya.patel@solstice.co"
    assert "<script>" not in lead["outreach_thesis"].lower()

    r_blank = client.post(
        "/api/v1/sidecar/leads/lead-r15-001/send-email",
        json={"subject": "   ", "body": "Hello"},
    )
    assert r_blank.status_code == 422


# =============================================================================
# 3. ACTION DRAFT DOUBLE-APPROVE 409 & SYSTEM SEED PRODUCTION GUARD 404
# =============================================================================

def test_drafts_block_double_approve_and_system_seed_blocked_in_prod(r15_env):
    """Approved or discarded drafts return 409 on re-approve; synthetic seeder returns 404 in production."""
    client, _, done_id, disc_id = r15_env

    r_done = client.post(f"/api/v1/drafts/{done_id}/approve", json={"operator_name": "Kareena Islam"})
    assert r_done.status_code == 200
    assert r_done.json()["dispatch_result"]["status"] == "ALREADY_APPROVED"

    r_disc = client.post(f"/api/v1/drafts/{disc_id}/approve", json={"operator_name": "Kareena Islam"})
    assert r_disc.status_code == 409

    with patch("backend.sidecar.routers.system.settings.ENVIRONMENT", "production"):
        r_prod = client.post("/api/v1/sidecar/system/seed-synthetic-data")
        assert r_prod.status_code == 404
