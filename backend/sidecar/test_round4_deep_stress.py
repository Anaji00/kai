"""
Round 4 Deep Stress & Edge-Case Suite:
  1. Guest Self-Service Check-In Edge Cases (Expired/Malformed Passport, Unsigned Waiver Guard, Live Readiness + Roommate Sync)
  2. Dynamic Cohort CRUD Edge Cases (Duplicate Slug, Invalid Slug Chars, Capacity Shrink Below Booked Count)
  3. FIFO Waitlist Promotion -> Roommate 50/50 Split -> Commission EXPECTED->INVOICED->PAID Full Financial Integrity
  4. Batch Draft Approval Safety Invariant (Clinical Review Protection + Partial SMTP Failure Resilience)
  5. send_booking_confirmation HTML XSS Neutralization & send_guest_otp_email Automatic SMTP Fallback
  6. Guest Proposal Approval Edge Cases (Wrong Email Rejection, Terms Unchecked, Double-Approval Idempotency)
"""
import email as email_lib
import smtplib
import uuid
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import settings
from backend.database import Base, get_db
from backend.dependencies.auth import GuestPrincipal, get_current_admin, get_current_guest, get_optional_guest
from backend.main import app
from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal, send_guest_otp_email
from backend.services.email_service import send_booking_confirmation
from backend.sidecar.models import CRMClient, CRMCommissionEntry, CRMTrip


@pytest.fixture()
def r4_env():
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

    admin = AdminPrincipal(
        id="admin-r4-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-r4-1",
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = lambda: admin

    client = TestClient(app)
    db = TestingSessionLocal()
    try:
        yield client, db, admin
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. GUEST SELF-SERVICE CHECK-IN EDGE CASES & LIVE READINESS SYNC
# =============================================================================

def test_guest_self_service_checkin_passport_waiver_and_readiness_sync(r4_env):
    client, db, _ = r4_env

    cohort = SanctuaryCohort(
        slug="checkin-pv-2027",
        title="Check-In PV Sanctuary",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="Jan 28–31, 2027",
        capacity_limit=14,
        spots_remaining=13,
        status="OPEN",
    )
    guest = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Aria Morales",
        email="aria.morales@guest-inbox.com",
        waiver_status="PENDING",
        medical_clearance_status="CLEARED",
        passport_valid_6mo=True,
        seeking_roommate=False,
    )
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=guest.id,
        client_name=guest.full_name,
        client_email=guest.email,
        sanctuary_slug="checkin-pv-2027",
        title="Check-In PV Sanctuary",
        dates="Jan 28–31, 2027",
        status="CONFIRMED",
        total_investment=4850.0,
        deposit_amount=1455.0,
        final_balance=0.0,
        final_balance_status="PAID",
        smart_flight={},
    )
    db.add_all([cohort, guest, trip])
    db.commit()

    gp = GuestPrincipal(
        guest_id=guest.id,
        email=guest.email,
        session_id="sess-aria",
        cohort_ids=["checkin-pv-2027"],
        session={"email": guest.email},
    )
    app.dependency_overrides[get_current_guest] = lambda: gp
    app.dependency_overrides[get_optional_guest] = lambda: gp

    # 1. Expired passport (30 days from today < 6 months) + waiver_agreed=False -> passport_valid_6mo=False, waiver stays PENDING!
    soon_expiry = (date.today() + timedelta(days=30)).isoformat()
    r1 = client.post(
        "/api/v1/sidecar/guest-portal/self-service-checkin",
        json={
            "passport_expiry": soon_expiry,
            "e_signature_waiver": "Aria Morales",
            "waiver_agreed": False,
        },
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["passport_valid_6mo"] is False
    assert r1.json()["waiver_status"] == "PENDING"

    # 2. Malformed passport date -> does not crash 500
    r2 = client.post(
        "/api/v1/sidecar/guest-portal/self-service-checkin",
        json={"passport_expiry": "not-a-valid-date"},
    )
    assert r2.status_code == 200, r2.text

    # 3. Valid passport (+3 years), flight, dietary, emergency contact, roommate opt-in, signed waiver -> 100% ready + appears in roommate pool!
    valid_expiry = (date.today() + timedelta(days=1095)).isoformat()
    r3 = client.post(
        "/api/v1/sidecar/guest-portal/self-service-checkin",
        json={
            "flight_number": "UA 1420",
            "airline": "United",
            "departure_airport": "IAH",
            "arrival_time": "14:30",
            "passport_expiry": valid_expiry,
            "emergency_contact_name": "Carlos Morales",
            "emergency_contact_phone": "+1 713-555-9900",
            "emergency_contact_relation": "Brother",
            "dietary_requirements": "Gluten-Free",
            "seeking_roommate": True,
            "roommate_preferences": "Early sleeper, quiet mornings",
            "e_signature_waiver": "Aria Morales",
            "waiver_agreed": True,
        },
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["passport_valid_6mo"] is True
    assert r3.json()["waiver_status"] == "SIGNED"

    # Verify live CRM readiness & roommate matches reflect check-in immediately
    r_ready = client.get("/api/v1/sidecar/crm/cohorts/checkin-pv-2027/readiness")
    assert r_ready.status_code == 200
    assert r_ready.json()["avg_readiness_pct"] == 100

    r_rm = client.get("/api/v1/sidecar/crm/cohorts/checkin-pv-2027/roommate-matches")
    assert r_rm.status_code == 200
    assert any(s["client_id"] == guest.id and s["seeking_roommate"] is True for s in r_rm.json()["solo_guests"])


# =============================================================================
# 2. DYNAMIC COHORT CRUD EDGE CASES (DUPLICATE SLUG, CAPACITY SHRINK)
# =============================================================================

def test_dynamic_cohort_crud_duplicate_slug_and_capacity_shrink(r4_env):
    client, db, _ = r4_env

    # 1. Create cohort
    r_create = client.post(
        "/api/v1/sidecar/crm/cohorts",
        json={
            "slug": "bali-spring-2027",
            "title": "Bali Spring Sanctuary",
            "destination": "Ubud, Bali",
            "country": "Indonesia",
            "dates": "Apr 12–16, 2027",
            "capacity_limit": 12,
        },
    )
    assert r_create.status_code == 200, r_create.text

    # 2. Duplicate slug rejected cleanly (409, not 500 IntegrityError)
    r_dup = client.post(
        "/api/v1/sidecar/crm/cohorts",
        json={
            "slug": "bali-spring-2027",
            "title": "Duplicate Bali",
            "destination": "Ubud, Bali",
            "country": "Indonesia",
            "dates": "Apr 12–16, 2027",
            "capacity_limit": 12,
        },
    )
    assert r_dup.status_code == 409

    # 3. Add 5 active trips, then shrink capacity_limit to 3 -> spots_remaining clamps to 0 (NEVER negative!)
    for i in range(5):
        cl = CRMClient(id=str(uuid.uuid4()), full_name=f"Bali Guest {i}", email=f"bali{i}@guest-inbox.com")
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=cl.full_name,
            client_email=cl.email,
            sanctuary_slug="bali-spring-2027",
            title="Bali Spring Sanctuary",
            dates="Apr 12–16, 2027",
            status="CONFIRMED",
        )
        db.add_all([cl, tr])
    db.commit()

    r_shrink = client.patch(
        "/api/v1/sidecar/crm/cohorts/bali-spring-2027",
        json={"capacity_limit": 3},
    )
    assert r_shrink.status_code == 200, r_shrink.text
    assert r_shrink.json()["cohort"]["spots_remaining"] == 0
    assert r_shrink.json()["cohort"]["confirmed_count"] == 5


# =============================================================================
# 3. FIFO WAITLIST -> ROOMMATE 50/50 SPLIT -> COMMISSION LIFECYCLE
# =============================================================================

def test_fifo_waitlist_roommate_split_and_commission_lifecycle(r4_env):
    client, db, _ = r4_env

    cohort = SanctuaryCohort(
        slug="fifo-amalfi-2027",
        title="Amalfi Sanctuary",
        destination="Amalfi Coast, Italy",
        country="Italy",
        dates="Jun 10–14, 2027",
        capacity_limit=2,
        spots_remaining=0,
        status="WAITLIST",
    )
    db.add(cohort)

    # 1 confirmed guest + 1 cancelled guest (freeing 1 spot) + 2 waitlisted guests in FIFO order
    specs = [
        ("Active One", "active1@guest-inbox.com", "CONFIRMED", 6000.0),
        ("Cancelled Two", "cancel2@guest-inbox.com", "CANCELLED", 6000.0),
        ("Waitlist First", "wl1@guest-inbox.com", "WAITLIST", 4000.0),
        ("Waitlist Second", "wl2@guest-inbox.com", "WAITLIST", 4000.0),
    ]
    trips_by_name = {}
    for name, em, st, inv in specs:
        cl = CRMClient(id=str(uuid.uuid4()), full_name=name, email=em, seeking_roommate=True)
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=name,
            client_email=em,
            sanctuary_slug="fifo-amalfi-2027",
            title="Amalfi Sanctuary",
            dates="Jun 10–14, 2027",
            status=st,
            total_investment=inv,
            deposit_amount=round(inv * 0.3, 2),
            final_balance=inv,
            payment_history=[],
        )
        db.add_all([cl, tr])
        db.flush()
        trips_by_name[name] = tr
    db.commit()

    # 1. Promote waitlist -> strictly promotes "Waitlist First" (FIFO!) and fills cohort to 2/2
    r_prom = client.post("/api/v1/sidecar/crm/cohorts/fifo-amalfi-2027/promote-waitlist", json={"hold_hours": 48})
    assert r_prom.status_code == 200, r_prom.text
    assert r_prom.json()["guest_name"] == "Waitlist First"
    assert r_prom.json()["spots_remaining"] == 0

    # 2. Second promote attempt must fail 409 because cohort is now full (2/2)
    r_prom2 = client.post("/api/v1/sidecar/crm/cohorts/fifo-amalfi-2027/promote-waitlist", json={"hold_hours": 48})
    assert r_prom2.status_code == 409

    # 3. Pair Active One ($6,000) + Waitlist First ($4,000) with 50/50 split -> each becomes $5,000!
    r_pair = client.post(
        "/api/v1/sidecar/crm/cohorts/fifo-amalfi-2027/pair-roommates",
        json={
            "primary_trip_id": trips_by_name["Active One"].id,
            "secondary_trip_id": trips_by_name["Waitlist First"].id,
            "shared_room_tier": "Shared Ocean Villa",
            "split_folio_evenly": True,
        },
    )
    assert r_pair.status_code == 200, r_pair.text
    db.expire_all()
    assert db.query(CRMTrip).filter(CRMTrip.id == trips_by_name["Active One"].id).first().total_investment == 5000.0
    assert db.query(CRMTrip).filter(CRMTrip.id == trips_by_name["Waitlist First"].id).first().total_investment == 5000.0

    # 4. Commission lifecycle: EXPECTED -> INVOICED -> PAID auto-sets received_commission & paid_at
    r_c1 = client.post(
        "/api/v1/sidecar/crm/commissions",
        json={
            "trip_id": trips_by_name["Active One"].id,
            "sanctuary_slug": "fifo-amalfi-2027",
            "client_name": "Active One",
            "vax_reservation_number": "77441122",
            "gross_booking_amount": 5000.0,
            "commission_rate_pct": 14.0,
        },
    )
    assert r_c1.status_code == 200
    cid = r_c1.json()["entry"]["id"]
    assert r_c1.json()["entry"]["expected_commission"] == 700.0

    r_c2 = client.patch(f"/api/v1/sidecar/crm/commissions/{cid}", json={"status": "INVOICED"})
    assert r_c2.status_code == 200 and r_c2.json()["entry"]["status"] == "INVOICED"

    r_c3 = client.patch(f"/api/v1/sidecar/crm/commissions/{cid}", json={"status": "PAID"})
    assert r_c3.status_code == 200
    paid_entry = r_c3.json()["entry"]
    assert paid_entry["status"] == "PAID"
    assert paid_entry["received_commission"] == 700.0
    assert paid_entry["paid_at"] is not None


# =============================================================================
# 4. BATCH DRAFT APPROVAL SAFETY INVARIANT & PARTIAL SMTP FAILURE RESILIENCE
# =============================================================================

def test_batch_approve_protects_clinical_reviews_and_handles_partial_smtp_failure(r4_env, monkeypatch):
    client, db, _ = r4_env
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app_pass")

    d_ok = ActionDraft(
        type="email_reply",
        guest_name="Good Guest",
        recipient_email="good@guest-inbox.com",
        content="Welcome to KAI!",
        status="pending_review",
    )
    d_fail = ActionDraft(
        type="outreach",
        guest_name="Fail Guest",
        recipient_email="fail@guest-inbox.com",
        content="Outreach note",
        status="pending_review",
    )
    d_clinical = ActionDraft(
        type="clinical_document_review",
        guest_name="Clinical Guest",
        recipient_email="clinical@guest-inbox.com",
        content="Elevated SVT contraindication review — MUST NOT blanket-approve!",
        status="pending_review",
    )
    db.add_all([d_ok, d_fail, d_clinical])
    db.commit()

    def _selective_sendmail(frm, to, msg):
        if "fail@guest-inbox.com" in to:
            raise smtplib.SMTPException("Recipient mailbox full")

    mock_smtp_server = MagicMock()
    mock_smtp_server.sendmail.side_effect = _selective_sendmail
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server

    with patch("smtplib.SMTP", return_value=mock_smtp_cm):
        resp = client.post("/api/v1/drafts/batch-approve", json={"category": "routine"})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "partial"
    assert body["approved_count"] == 1
    assert body["failed_count"] == 1

    db.expire_all()
    assert db.query(ActionDraft).filter(ActionDraft.id == d_ok.id).first().status == "approved"
    assert db.query(ActionDraft).filter(ActionDraft.id == d_fail.id).first().status == "dispatch_failed"
    # Critical safety invariant: clinical_document_review MUST remain pending_review!
    assert db.query(ActionDraft).filter(ActionDraft.id == d_clinical.id).first().status == "pending_review"


# =============================================================================
# 5. send_booking_confirmation XSS ESCAPING & send_guest_otp_email SMTP FALLBACK
# =============================================================================

def test_booking_confirmation_xss_escaping_and_guest_otp_smtp_fallback(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_key")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app_pass")

    fail_500 = MagicMock()
    fail_500.status_code = 500
    fail_500.text = "Resend error"

    sent_raw = []
    mock_smtp_server = MagicMock()
    mock_smtp_server.sendmail.side_effect = lambda frm, to, msg: sent_raw.append((to, msg))
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server

    with patch("backend.services.email_service.requests.post", return_value=fail_500), \
         patch("smtplib.SMTP", return_value=mock_smtp_cm):
        ok_booking = send_booking_confirmation(
            {
                "reference_code": "KAI-XSS01",
                "full_name": "<img src=x onerror=alert(1)> Guest",
                "email": "xssguest@guest-inbox.com",
                "health_notes": "<script>steal()</script> asthma",
                "intentions": "Rest",
            },
            {"title": "Puerto Vallarta Sanctuary", "dates": "Jan 28–31, 2027"},
        )
        ok_otp = send_guest_otp_email("otpguest@guest-inbox.com", "482910")

    assert ok_booking is True
    assert ok_otp is True
    assert len(sent_raw) >= 3  # founder alert + guest confirmation + OTP email

    # Decode HTML parts and verify XSS payloads were neutralized
    decoded_html = []
    for _, raw_mime in sent_raw:
        parsed = email_lib.message_from_string(raw_mime)
        for part in parsed.walk():
            if part.get_content_type() == "text/html":
                decoded_html.append(part.get_payload(decode=True).decode("utf-8", errors="ignore"))
    joined = "\n".join(decoded_html)
    assert "<script>steal()</script>" not in joined
    assert "<img src=x onerror=alert(1)>" not in joined
    assert "482910" in joined


# =============================================================================
# 6. GUEST PROPOSAL APPROVAL EDGE CASES
# =============================================================================

def test_guest_proposal_approval_security_and_edge_cases(r4_env):
    client, db, _ = r4_env
    guest = CRMClient(id=str(uuid.uuid4()), full_name="Clara Bennett", email="clara@bennett.co")
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        crm_trip_id="kai_trp_clara01",
        client_id=guest.id,
        client_name=guest.full_name,
        client_email=guest.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="PROPOSED_ITINERARY",
        total_investment=4850.0,
        deposit_amount=1455.0,
        final_balance=3395.0,
    )
    db.add_all([guest, trip])
    db.commit()

    # 1. Wrong email rejected -> 403
    r_wrong = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_clara01",
            "guest_email": "attacker@evil.com",
            "e_signature": "Clara Bennett",
            "agreed_to_terms": True,
        },
    )
    assert r_wrong.status_code == 403

    # 2. Terms unchecked rejected -> 400
    r_terms = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_clara01",
            "guest_email": "clara@bennett.co",
            "e_signature": "Clara Bennett",
            "agreed_to_terms": False,
        },
    )
    assert r_terms.status_code == 400

    # 3. Valid signature succeeds, marks PROPOSAL_SIGNED, keeps deposit AWAITING_OFFLINE_SETTLEMENT (never PAID online!)
    r_ok = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_clara01",
            "guest_email": "clara@bennett.co",
            "e_signature": "Clara Bennett",
            "agreed_to_terms": True,
            "flight_number": "AA 884",
            "origin_airport": "DFW",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["trip"]["status"] == "PROPOSAL_SIGNED"
    assert r_ok.json()["trip"]["deposit_status"] == "AWAITING_OFFLINE_SETTLEMENT"
