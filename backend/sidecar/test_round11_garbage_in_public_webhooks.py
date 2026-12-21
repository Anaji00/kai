"""
Round 11 — Garbage In, Beauty Out (WhatsApp Webhook, Flight Concierge, Public Bookings & Newsletter)
====================================================================================================
Tests untouched public-facing & webhook ingestion surfaces under chaotic real-world inputs:
  1. Meta WhatsApp Cloud API Webhook:
     - Empty/malformed Meta payloads ({"entry": []}, {"entry": [None]}, {"entry": [{"changes": []}]},
       non-dict JSON ["garbage"]) never crash with IndexError/AttributeError or leak "ERROR" tracebacks
     - GET verify challenge rejects empty verify_token even if server token is unset (403)
     - Simulate SEND_REPLY never writes literal "None | Operator note: ..." when health_notes is None
  2. Grand Travel Flight Concierge (POST /api/v1/concierge/flight-request):
     - Trims/normalizes airport ('  ord  ' -> 'ORD'), guest name (BOM/zero-width/multi-space),
       lowercase email, uppercase bookingReference ('  kai-r11x9  ' -> 'KAI-R11X9')
     - Matches existing lowercase/uppercase StagingIntake instead of creating a duplicate
     - Strips <script> from specialRequests before staging ActionDraft
  3. Public Booking Inquiry (POST /api/v1/bookings):
     - Normalizes fullName, lowercase email, strips <script>/HTML from healthNotes & intentions
     - Response message uses clean fullName (zero invisible chars / extra spaces)
     - Idempotent retry with mixed-case email & same clientReference creates zero duplicate bookings
  4. Private Priority Circle Newsletter (POST /api/v1/newsletter/subscribe):
     - Normalizes email casing, strips HTML/<script> from source, idempotent on repeat subscribe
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
from backend.dependencies.auth import get_current_admin, verify_whatsapp_signature
from backend.services.auth_service import AdminPrincipal
from backend.models import ActionDraft, Booking, FlightConciergeRequest, NewsletterSubscriber
from backend.sidecar.models import StagingIntake


@pytest.fixture
def r11_env():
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
            id="admin-r11",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r11",
        )

    async def override_wa_sig():
        return True

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin
    app.dependency_overrides[verify_whatsapp_signature] = override_wa_sig

    db = TestingSessionLocal()
    try:
        intake = StagingIntake(
            id="intake-r11-001",
            source_ref="KAI-R11X9",
            client_name="Elena Rostova",
            email="elena.rostova@example.com",
            phone="+1 312-555-8821",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            clinical_profile={"health_notes": None},
            status="PENDING_APPROVAL",
        )
        db.add(intake)
        db.commit()
        yield TestClient(app), db, TestingSessionLocal
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. META WHATSAPP WEBHOOK CHAOS
# =============================================================================

@pytest.mark.parametrize(
    "weird_payload",
    [
        {"entry": []},
        {"entry": [None]},
        {"entry": [{"changes": []}]},
        {"entry": [{"changes": [None]}]},
        {"entry": [{"changes": [{"value": None}]}]},
        {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.123", "status": "delivered"}]}}]}]},
    ],
)
def test_whatsapp_webhook_survives_empty_and_malformed_meta_envelopes(r11_env, weird_payload):
    """Meta delivery/status callbacks and malformed nested arrays never return status=ERROR or crash."""
    client, _, _ = r11_env
    resp = client.post("/api/v1/sidecar/webhook/whatsapp", json=weird_payload)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("status") != "ERROR", f"Leaked error on valid/empty Meta envelope: {body}"


def test_whatsapp_webhook_non_dict_json_rejected_cleanly_and_empty_verify_token_blocked(r11_env):
    """Non-dict JSON array returns 400 (not 500/ERROR); GET verify challenge rejects empty token when unset."""
    client, _, _ = r11_env

    r_list = client.post("/api/v1/sidecar/webhook/whatsapp", json=["garbage", 123])
    assert r_list.status_code == 400, f"Expected 400 for non-object JSON, got {r_list.status_code}: {r_list.text}"

    with patch("backend.sidecar.routers.whatsapp.settings.WHATSAPP_WEBHOOK_VERIFY_TOKEN", ""):
        r_verify = client.get(
            "/api/v1/sidecar/webhook/whatsapp",
            params={"hub.mode": "subscribe", "hub.verify_token": "", "hub.challenge": "12345"},
        )
        assert r_verify.status_code == 403


def test_whatsapp_simulate_reply_never_writes_literal_none_into_health_notes(r11_env):
    """When intake.clinical_profile['health_notes'] is None, appending an operator note must not write 'None | ...'."""
    client, db, _ = r11_env
    resp = client.post(
        "/api/v1/sidecar/webhook/whatsapp/simulate",
        json={
            "intake_id": "intake-r11-001",
            "action": "SEND_REPLY",
            "reply_text": "Note: guest prefers early morning breathwork",
        },
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    intake = db.query(StagingIntake).filter(StagingIntake.id == "intake-r11-001").first()
    notes = (intake.clinical_profile or {}).get("health_notes") or ""
    assert not notes.startswith("None"), f"Ugly literal 'None' written into health_notes: {notes!r}"


# =============================================================================
# 2. GRAND TRAVEL FLIGHT CONCIERGE — GARBAGE IN, BEAUTY OUT
# =============================================================================

def test_concierge_flight_request_normalizes_and_links_existing_intake_without_duplicate(r11_env):
    """Messy airport/name/email/ref + <script> specialRequests normalizes cleanly and links to existing StagingIntake."""
    client, db, _ = r11_env
    with patch("backend.routers.concierge.send_flight_request_alert") as flight_alert:
        resp = client.post(
            "/api/v1/concierge/flight-request",
            json={
                "bookingReference": "  kai-r11x9  ",
                "guestName": "\ufeff  Elena\u200b   Rostova  ",
                "email": "Elena.Rostova@Example.COM",
                "phone": "  +1 (312) 555-8821  ",
                "retreatId": "puerto-vallarta-2027",
                "departureAirport": "  ord  ",
                "cabinClass": "Business",
                "preferredAirline": "  United Airlines  ",
                "travelDatesFlexible": True,
                "specialRequests": "<script>alert(1)</script>Lie-flat window seat",
            },
        )
    flight_alert.assert_called_once()  # founders are alerted; the guest gets no email
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["departureAirport"] == "ORD"

    req_row = db.query(FlightConciergeRequest).first()
    assert req_row is not None
    assert req_row.guest_name == "Elena Rostova"
    assert req_row.email == "elena.rostova@example.com"
    assert req_row.booking_reference == "KAI-R11X9"
    assert "<script>" not in (req_row.special_requests or "").lower()

    # Must match existing StagingIntake (count stays 1, no duplicate created!)
    assert db.query(StagingIntake).count() == 1
    intake = db.query(StagingIntake).filter(StagingIntake.id == "intake-r11-001").first()
    assert (intake.flight_request or {}).get("departure_airport") == "ORD"

    draft = db.query(ActionDraft).filter(ActionDraft.type == "flight_coordination").first()
    assert draft is not None and draft.status == "pending_review"
    assert "<script>" not in draft.content.lower()


# =============================================================================
# 3. PUBLIC BOOKING INQUIRY — GARBAGE IN, BEAUTY OUT
# =============================================================================

def test_public_booking_normalizes_messy_guest_fields_and_is_idempotent_across_case(r11_env):
    """Public booking strips zero-width/HTML, lowercases email, cleans response message, and deduplicates mixed-case retries."""
    client, db, TestingSessionLocal = r11_env
    payload = {
        "retreatId": "puerto-vallarta-2027",
        "fullName": "  \u200bSophia   Alvarez  ",
        "email": "Sophia.Alvarez@Example.COM",
        "phone": "  +1 415-555-2020  ",
        "roomPreference": "Oceanfront King Suite",
        "movementExperience": "Intermediate",
        "passportValid": "yes",
        "healthNotes": "<script>x()</script>Mild asthma",
        "intentions": "<b>Rest</b> & nervous system reset",
        "waiverAccepted": True,
        "electronicSignature": "  Sophia   Alvarez  ",
        "clientReference": "  kai-idemp1  ",
    }
    with patch("backend.routers.bookings.SessionLocal", TestingSessionLocal), \
         patch("backend.routers.bookings.send_booking_confirmation"):
        r1 = client.post("/api/v1/bookings", json=payload)
        assert r1.status_code == 201, r1.text
        b1 = r1.json()
        assert "Sophia Alvarez" in b1["message"]
        assert "\u200b" not in b1["message"]
        assert "  " not in b1["waiverSignedBy"]

        # Retry with UPPERCASE email & same clientReference -> idempotent, zero duplicate Booking rows
        payload_retry = {**payload, "email": "SOPHIA.ALVAREZ@EXAMPLE.COM"}
        r2 = client.post("/api/v1/bookings", json=payload_retry)
        assert r2.status_code == 201, r2.text
        assert r2.json()["bookingReference"] == "KAI-IDEMP1"

    assert db.query(Booking).filter(Booking.reference_code == "KAI-IDEMP1").count() == 1
    row = db.query(Booking).filter(Booking.reference_code == "KAI-IDEMP1").first()
    assert row.full_name == "Sophia Alvarez"
    assert row.email == "sophia.alvarez@example.com"
    assert "<script>" not in (row.health_notes or "").lower()
    assert "<b>" not in (row.intentions or "").lower()


# =============================================================================
# 4. NEWSLETTER PRIORITY CIRCLE — SANITIZED SOURCE & IDEMPOTENCY
# =============================================================================

def test_newsletter_sanitizes_html_source_and_is_idempotent(r11_env):
    """Newsletter strips HTML/<script> from source, lowercases email, and deduplicates repeat signups."""
    client, db, _ = r11_env
    r1 = client.post(
        "/api/v1/newsletter/subscribe",
        json={"email": "VIP.Guest@Example.COM", "source": "<script>alert(1)</script>  hero_banner  "},
    )
    assert r1.status_code == 201, r1.text
    assert r1.json()["email"] == "vip.guest@example.com"

    r2 = client.post(
        "/api/v1/newsletter/subscribe",
        json={"email": "vip.guest@example.com", "source": "footer"},
    )
    assert r2.status_code == 201, r2.text

    assert db.query(NewsletterSubscriber).filter(NewsletterSubscriber.email == "vip.guest@example.com").count() == 1
    sub = db.query(NewsletterSubscriber).filter(NewsletterSubscriber.email == "vip.guest@example.com").first()
    assert "<script>" not in (sub.source or "").lower()
    assert sub.source == "hero_banner"

    drafts = db.query(ActionDraft).filter(ActionDraft.type == "priority_circle_welcome").all()
    assert len(drafts) == 1
    assert "<script>" not in drafts[0].content.lower()
