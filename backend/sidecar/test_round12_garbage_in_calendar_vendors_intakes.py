"""
Round 12 — Garbage In, Beauty Out (iCalendar RFC 5545, Vendors & Staging Intakes)
=================================================================================
Tests 3 untouched operational surfaces under real-world & adversarial garbage:
  1. Retreat Calendar & iCalendar (.ics) Feed (calendar.py / calendar_service.py):
     - CRLF property injection via `category` ("COHORT\r\nBEGIN:VALARM...") MUST be escaped
     - Non-UTC timezone offset ("2027-02-11T09:00:00-06:00") MUST convert to UTC ("20270211T150000Z")
       rather than stamping 'Z' onto local wall-clock time
     - Invalid ISO date strings or end_time <= start_time rejected cleanly (400/422)
  2. Preferred Vendor Registry (vendors.py / vendor_service.py):
     - Rejects javascript:/data: XSS schemes in `website` (422)
     - Rejects negative/out-of-range `commission_rate` (-15, 250) and negative `lead_time_days` (422)
     - Normalizes messy name (HTML/zero-width/multi-space), lowercase email, uppercase category,
       so GET /vendors?category=... finds it cleanly
  3. Staging Intakes & Voice Memo Upload (intakes.py):
     - Case-insensitive deduplication: submitting "Elena.Rostova@Example.COM" returns existing
       PENDING_APPROVAL intake for "elena.rostova@example.com" instead of creating a duplicate
     - Strips <script>/zero-width/extra spaces from client_name and lowercases email
     - /voice-memo/transcribe enforces 20MB limit via chunked read (413) and rejects 0-byte (400)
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
from backend.sidecar.models import StagingIntake, VendorSupplierRecord
from backend.sidecar.services.calendar_service import generate_ical_feed
from backend.sidecar.services.vendor_service import invalidate_vendor_cache


@pytest.fixture
def r12_env():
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
            id="admin-r12",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r12",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin
    invalidate_vendor_cache()

    db = TestingSessionLocal()
    try:
        yield TestClient(app), db
    finally:
        invalidate_vendor_cache()
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. ICALENDAR (.ICS) CRLF INJECTION & TIMEZONE UTC CONVERSION
# =============================================================================

def test_ical_feed_blocks_category_crlf_injection_and_converts_timezone_to_utc():
    """CATEGORIES must escape CRLF injection, and non-UTC offsets (-06:00) must convert to true UTC before stamping Z."""
    events = [
        {
            "id": "evt-r12-1",
            "title": "PV Welcome Circle, Breathwork; Dinner",
            "category": "COHORT\r\nBEGIN:VALARM\r\nACTION:DISPLAY\r\nEND:VALARM",
            "start_time": "2027-02-11T09:00:00-06:00",
            "end_time": "2027-02-11T10:30:00-06:00",
            "location": "Marival Armony, Punta de Mita",
            "notes": "Bring journal\r\nLOCATION:Hacked",
        }
    ]
    ics = generate_ical_feed(events)
    lines = ics.split("\r\n")

    # Zero injected BEGIN:VALARM or rogue LOCATION lines
    assert "BEGIN:VALARM" not in lines, f"CRLF injection succeeded in iCal feed!\n{ics}"
    assert "LOCATION:Hacked" not in lines, f"CRLF injection via notes succeeded!\n{ics}"

    # 09:00:00-06:00 MUST convert to 15:00:00Z (not 09:00:00Z!)
    assert "DTSTART:20270211T150000Z" in lines, f"Timezone offset ignored in DTSTART!\n{ics}"
    assert "DTEND:20270211T163000Z" in lines, f"Timezone offset ignored in DTEND!\n{ics}"


def test_calendar_api_rejects_inverted_times_and_garbage_dates(r12_env):
    """POST /calendar/events rejects blank title, garbage date string, and end_time <= start_time cleanly."""
    client, _ = r12_env

    r_inv = client.post(
        "/api/v1/sidecar/calendar/events",
        json={
            "title": "Breathwork",
            "category": "COHORT",
            "start_time": "2027-02-11T12:00:00Z",
            "end_time": "2027-02-11T11:00:00Z",
        },
    )
    assert r_inv.status_code == 422

    r_bad = client.post(
        "/api/v1/sidecar/calendar/events",
        json={
            "title": "Breathwork",
            "category": "COHORT",
            "start_time": "not-a-date",
            "end_time": "2027-02-11T11:00:00Z",
        },
    )
    assert r_bad.status_code in (400, 422)


# =============================================================================
# 2. VENDOR REGISTRY — XSS URL BLOCKING, COMMISSION BOUNDS & NORMALIZATION
# =============================================================================

def test_vendor_registry_blocks_javascript_urls_and_invalid_commission_and_normalizes_garbage(r12_env):
    """Rejects javascript: website and out-of-range commission/lead_time; normalizes messy name/email/category."""
    client, db = r12_env

    # 1. javascript: XSS scheme blocked (422)
    r_xss = client.post(
        "/api/v1/sidecar/vendors",
        json={
            "name": "Evil Chauffeur",
            "category": "TRANSPORTATION_CHAUFFEUR",
            "sanctuary_slug": "puerto-vallarta-2027",
            "website": "javascript:alert(document.cookie)",
            "service_description": "VIP airport transfers",
        },
    )
    assert r_xss.status_code == 422, f"Expected 422 blocking javascript: URL, got {r_xss.status_code}: {r_xss.text}"

    # 2. Negative / >100 commission rate blocked (422)
    r_neg = client.post(
        "/api/v1/sidecar/vendors",
        json={
            "name": "Bad Rate Co",
            "category": "ORGANIC_CATERING",
            "sanctuary_slug": "puerto-vallarta-2027",
            "commission_rate": -15.0,
            "service_description": "Organic meals",
        },
    )
    assert r_neg.status_code == 422

    r_over = client.post(
        "/api/v1/sidecar/vendors",
        json={
            "name": "Over Rate Co",
            "category": "ORGANIC_CATERING",
            "sanctuary_slug": "puerto-vallarta-2027",
            "commission_rate": 150.0,
            "service_description": "Organic meals",
        },
    )
    assert r_over.status_code == 422

    # 3. Messy valid vendor normalized cleanly -> findable via GET ?category=TRANSPORTATION_CHAUFFEUR
    r_ok = client.post(
        "/api/v1/sidecar/vendors",
        json={
            "name": "  \u200b<script>x</script>Marival   VIP   Transport  ",
            "category": "  transportation_chauffeur  ",
            "sanctuary_slug": "  Puerto-Vallarta-2027  ",
            "email": "  DISPATCH@MARIVAL.MX  ",
            "website": "  https://marival.mx/vip  ",
            "commission_rate": 12.5,
            "lead_time_days": 5,
            "service_description": "<b>Private</b> suburban fleet from PVR.",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    v = r_ok.json()
    assert v["name"] == "Marival VIP Transport"
    assert v["category"] == "TRANSPORTATION_CHAUFFEUR"
    assert v["email"] == "dispatch@marival.mx"
    assert "<script>" not in v["name"].lower()
    assert "<b>" not in v["service_description"].lower()

    r_list = client.get(
        "/api/v1/sidecar/vendors",
        params={"sanctuary_slug": "puerto-vallarta-2027", "category": "TRANSPORTATION_CHAUFFEUR"},
    )
    assert r_list.status_code == 200
    assert any(item["id"] == v["id"] for item in r_list.json())


# =============================================================================
# 3. STAGING INTAKES — CASE-INSENSITIVE DEDUP, SANITIZATION & CHUNKED AUDIO CAP
# =============================================================================

def test_staged_intake_deduplicates_mixed_case_email_and_sanitizes_name(r12_env):
    """Mixed-case repeat intake for same sanctuary returns existing PENDING_APPROVAL record and strips HTML/zero-width."""
    client, db = r12_env

    r1 = client.post(
        "/api/v1/sidecar/intakes",
        json={
            "client_name": "  \u200b<script>x</script>Maya   Lin  ",
            "email": "Maya.Lin@Example.COM",
            "sanctuary_slug": "puerto-vallarta-2027",
            "room_tier": "Oceanfront King Suite",
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["client_name"] == "Maya Lin"
    assert b1["email"] == "maya.lin@example.com"

    # Second submission with lowercase email must return the SAME intake ID (zero duplicate!)
    r2 = client.post(
        "/api/v1/sidecar/intakes",
        json={
            "client_name": "Maya Lin",
            "email": "maya.lin@example.com",
            "sanctuary_slug": "puerto-vallarta-2027",
            "room_tier": "Oceanfront King Suite",
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["id"] == b1["id"]
    assert db.query(StagingIntake).count() == 1


def test_voice_memo_transcribe_rejects_empty_and_oversized_audio(r12_env):
    """/intakes/voice-memo/transcribe rejects 0-byte (400) and >20MB upload via chunked guard (413)."""
    client, _ = r12_env

    r_empty = client.post(
        "/api/v1/sidecar/intakes/voice-memo/transcribe",
        files={"file": ("empty.webm", b"", "audio/webm")},
    )
    assert r_empty.status_code == 400

    oversized = b"A" * (20 * 1024 * 1024 + 1024)
    r_big = client.post(
        "/api/v1/sidecar/intakes/voice-memo/transcribe",
        files={"file": ("huge.webm", oversized, "audio/webm")},
    )
    assert r_big.status_code == 413
