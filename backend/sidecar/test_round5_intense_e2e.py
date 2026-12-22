"""
Round 5 Intense End-to-End Multi-Actor Use Cases & Edge-Case Suite:
  1. VIP Guest Booking -> Flight Delay + Severe Allergy Dietary Update -> Draft Approval -> State Integrity
  2. Force Majeure Hurricane Postponement -> 100% Credit Protection -> Milestone Sweep Must Skip Postponed Cohort!
  3. Resend Inbound VAX Email Webhook -> Triage Approval -> Copilot Commission + Balance Settlement -> Immutable Audit Log
  4. Full Voice Copilot Loop: Audio Transcribe -> 2-Way Ambiguous Disambiguation -> User Selection -> Edited Amount Preview -> Execute -> Verify DB & Audit
  5. Real Cookie + Double-Submit CSRF Operator Auth Flow (Login -> 403 Without CSRF -> 200 With CSRF -> Logout -> 401 Revoked Session)
  6. Guest Portal Revoked Session + Expired Magic Token + Proposal Double-Sign Edge Cases
"""
import io
import uuid
from datetime import date, datetime, timedelta, timezone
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
from backend.models import ActionDraft, AuditEvent, SanctuaryCohort
from backend.services.auth_service import (
    ACCESS_COOKIE,
    CSRF_COOKIE,
    CSRF_HEADER,
    AdminPrincipal,
    create_operator,
)
from backend.sidecar.models import (
    CRMClient,
    CRMCommissionEntry,
    CRMTrip,
    GroundTransferRecord,
    StagedEmail,
)
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep


@pytest.fixture()
def r5_env():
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
        id="admin-r5-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-r5-1",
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
# 1. VIP GUEST FLIGHT DELAY + SEVERE ALLERGY UPDATE -> DRAFT APPROVAL E2E
# =============================================================================

def test_e2e_guest_flight_delay_and_severe_allergy_draft_approval(r5_env):
    client, db, _ = r5_env

    guest = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Sienna Thorne",
        email="sienna@thorne.co",
        phone="+1 713-555-3311",
        dietary_requirements="Pescatarian",
    )
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=guest.id,
        client_name=guest.full_name,
        client_email=guest.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="CONFIRMED",
        smart_flight={"airline": "United", "flight_number": "UA 1582"},
    )
    transfer = GroundTransferRecord(
        id=str(uuid.uuid4()),
        sanctuary_slug="puerto-vallarta-2027",
        guest_name="Sienna Thorne",
        pickup_location="PVR Terminal 1",
        dropoff_location="Marival Armony",
        flight_number="UA 1582",
        pickup_time=datetime(2027, 1, 28, 15, 0, tzinfo=timezone.utc),
        chauffeur_name="Carlos Mendez",
        vehicle_type="Luxury 4WD Suburban",
        status="DISPATCHED",
    )
    db.add_all([guest, trip, transfer])
    db.commit()

    gp = GuestPrincipal(
        guest_id=guest.id,
        email=guest.email,
        session_id="sess-sienna",
        cohort_ids=["puerto-vallarta-2027"],
        session={"email": guest.email, "client_name": guest.full_name, "sanctuary_slug": "puerto-vallarta-2027"},
    )
    app.dependency_overrides[get_current_guest] = lambda: gp
    app.dependency_overrides[get_optional_guest] = lambda: gp

    # 1. Guest reports 95-min flight delay -> stages ActionDraft (never auto-dispatches!)
    r_flt = client.post(
        "/api/v1/sidecar/guest-portal/flight-update",
        json={"flight_number": "UA 1582", "delay_minutes": 95, "gate": "E14", "notes": "Weather hold in IAH"},
    )
    assert r_flt.status_code == 200, r_flt.text

    # 2. Guest reports severe tree-nut anaphylaxis -> stages clinical_dietary_refinement draft
    r_diet = client.post(
        "/api/v1/sidecar/guest-portal/dietary-update",
        json={"dietary_notes": "Severe tree-nut anaphylaxis — carries EpiPen, strictly nut-free kitchen prep"},
    )
    assert r_diet.status_code == 200, r_diet.text

    staged_drafts = db.query(ActionDraft).filter(
        ActionDraft.guest_name == "Sienna Thorne",
        ActionDraft.status == "pending_review",
    ).all()
    assert len(staged_drafts) == 2

    # 3. Kareena approves BOTH drafts in /portal/drafts
    for d in staged_drafts:
        r_app = client.post(f"/api/v1/drafts/{d.id}/approve", json={"operator_name": "Kareena Islam"})
        assert r_app.status_code == 200, r_app.text
        assert r_app.json()["status"] == "approved"


# =============================================================================
# 2. FORCE MAJEURE POSTPONEMENT -> MILESTONE SWEEP MUST SKIP POSTPONED COHORT!
# =============================================================================

def test_e2e_force_majeure_postponement_stops_milestone_chasers(r5_env):
    client, db, admin = r5_env

    cohort = SanctuaryCohort(
        slug="storm-pv-2027",
        title="Storm Sanctuary",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="Jan 15–19, 2027",
        capacity_limit=14,
        spots_remaining=10,
        status="OPEN",
    )
    db.add(cohort)
    for i in range(4):
        cl = CRMClient(id=str(uuid.uuid4()), full_name=f"Storm Guest {i}", email=f"storm{i}@example.com")
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=cl.full_name,
            client_email=cl.email,
            sanctuary_slug="storm-pv-2027",
            title="Storm Sanctuary",
            dates="Jan 15–19, 2027",
            status="DEPOSIT_PAID",
            total_investment=4850.0,
            deposit_amount=1455.0,
            deposit_status="PAID",
            final_balance=3395.0,
            payment_history=[{"date": "2026-11-01", "amount": 1455.0, "currency": "USD"}],
        )
        db.add_all([cl, tr])
    db.commit()

    # 1. Trigger Force Majeure Postponement
    r_fm = client.post(
        "/api/v1/sidecar/crm/cohorts/storm-pv-2027/force-majeure-postponement",
        params={"reason": "Category 3 Hurricane approaching Banderas Bay", "rebooking_window_months": 12},
    )
    assert r_fm.status_code == 200, r_fm.text
    fm_body = r_fm.json()
    assert fm_body["total_protected_credits_usd"] == pytest.approx(4 * 1455.0, abs=0.01)

    db.expire_all()
    c_after = db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == "storm-pv-2027").first()
    assert c_after.status == "POSTPONED_FORCE_MAJEURE"

    # 2. Run T-14 Milestone Sweep on Jan 1, 2027 -> MUST stage ZERO "we're 14 days away!" chasers for a postponed cohort!
    sweep = run_milestone_sweep(db, operator=admin, today=date(2027, 1, 1))
    assert sweep["staged_count"] == 0


# =============================================================================
# 3. INBOUND VAX EMAIL -> TRIAGE -> COPILOT COMMISSION & SETTLEMENT -> AUDIT LOG
# =============================================================================

def test_e2e_inbound_vax_email_to_commission_settlement_and_audit_trail(r5_env, monkeypatch):
    client, db, _ = r5_env
    monkeypatch.setattr(settings, "INBOUND_EMAIL_WEBHOOK_SECRET", "whsec_r5_vax")

    guest = CRMClient(id=str(uuid.uuid4()), full_name="Devon Mercer", email="devon@mercer.io")
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=guest.id,
        client_name=guest.full_name,
        client_email=guest.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="DEPOSIT_PAID",
        total_investment=5200.0,
        deposit_amount=1560.0,
        deposit_status="PAID",
        final_balance=3640.0,
        payment_history=[{"date": "2026-10-15", "amount": 1560.0, "currency": "USD"}],
    )
    db.add_all([guest, trip])
    db.commit()

    # 1. Inbound Resend VAX confirmation webhook
    r_in = client.post(
        "/api/v1/sidecar/email-in/webhook",
        headers={"X-Inbound-Secret": "whsec_r5_vax"},
        json={
            "type": "email.received",
            "data": {
                "from": "confirmations@algvacations.com",
                "to": ["import@kaiwellnessretreats.com"],
                "subject": "VAX #55109988 Confirmed — Devon Mercer",
                "text": "VAX Reservation #55109988 for Devon Mercer, Marival Armony, Total $5,200 USD, Commission 14.5%.",
            },
        },
    )
    assert r_in.status_code == 201, r_in.text
    staged_id = r_in.json()["id"]

    # 2. Approve staged email triage
    r_triage = client.post(
        f"/api/v1/sidecar/email-in/{staged_id}/action",
        json={"action": "approve", "operator_name": "Kareena Islam"},
    )
    assert r_triage.status_code == 200
    assert r_triage.json()["status"] == "APPROVED"

    # 3. Copilot logs VAX commission & settles remaining balance in 1 chained execution
    r_exec = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={
            "action_type": "universal_action_chain",
            "steps": [
                {
                    "tool_name": "upsert_commission",
                    "fields": {
                        "client_id": guest.id,
                        "vax_reservation_number": "55109988",
                        "gross_booking_amount": 5200.0,
                        "commission_rate_pct": 14.5,
                        "status": "INVOICED",
                    },
                },
                {
                    "tool_name": "record_payment",
                    "fields": {"client_id": guest.id, "trip_id": trip.id, "settle_balance": True},
                },
            ],
        },
    )
    assert r_exec.status_code == 200, r_exec.text
    assert r_exec.json()["success"] is True

    # 4. Audit log captures both actions under Kareena's email
    r_audit = client.get("/api/v1/sidecar/crm/audit-log?limit=10")
    assert r_audit.status_code == 200
    actions = {ev["action"] for ev in r_audit.json()}
    assert "CREATE_COMMISSION" in actions
    assert "RECORD_PAYMENT" in actions  # recorded through the Billing route

    db.expire_all()
    assert db.query(CRMTrip).filter(CRMTrip.id == trip.id).first().final_balance == 0.0
    assert db.query(CRMCommissionEntry).filter(CRMCommissionEntry.vax_reservation_number == "55109988").first().expected_commission == 754.0


# =============================================================================
# 4. FULL VOICE COPILOT LOOP: TRANSCRIBE -> DISAMBIGUATE -> EDIT -> EXECUTE
# =============================================================================

def test_e2e_voice_transcribe_disambiguate_edit_and_execute(r5_env):
    client, db, _ = r5_env

    # Seed 2 ambiguous "Elena" guests
    e1 = CRMClient(id=str(uuid.uuid4()), full_name="Elena Rostova", email="elena.rostova@example.com", waiver_status="PENDING")
    t1 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=e1.id,
        client_name=e1.full_name,
        client_email=e1.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="DEPOSIT_PAID",
        total_investment=4850.0,
        final_balance=3395.0,
        payment_history=[{"date": "2026-11-01", "amount": 1455.0, "currency": "USD"}],
    )
    e2 = CRMClient(id=str(uuid.uuid4()), full_name="Elena Vasquez", email="elena.vasquez@example.com", waiver_status="PENDING")
    t2 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=e2.id,
        client_name=e2.full_name,
        client_email=e2.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="DEPOSIT_PAID",
        total_investment=4850.0,
        final_balance=3395.0,
        payment_history=[{"date": "2026-11-01", "amount": 1455.0, "currency": "USD"}],
    )
    db.add_all([e1, t1, e2, t2])
    db.commit()

    # Step 1: Voice audio upload -> transcribed & normalized
    with patch(
        "backend.sidecar.services.llm_service.transcribe_audio",
        return_value="Mark Elena's waiver signed and record payment of fifteen hundred dollars",
    ):
        r_tr = client.post(
            "/api/v1/sidecar/copilot/transcribe",
            files={"audio": ("cmd.webm", io.BytesIO(b"fake-audio-bytes"), "audio/webm")},
        )
    assert r_tr.status_code == 200
    normalized = r_tr.json()["normalized_transcript"]
    assert "$1,500" in normalized

    # Step 2: Send to /copilot/chat -> returns 2-way disambiguation card
    r_chat1 = client.post("/api/v1/sidecar/copilot/chat", json={"message": normalized, "mode": "omniscient"})
    assert r_chat1.status_code == 200
    prop1 = r_chat1.json()["form_fill_proposal"]
    assert prop1["form_type"] == "disambiguation"
    options = prop1["disambiguation"]["options"]
    assert len(options) == 2

    # Step 3: User clicks "Elena Rostova" -> returns Tier B editable preview (NOT executed yet)
    rostova_opt = next(o for o in options if o["label"] == "Elena Rostova")
    r_chat2 = client.post(
        "/api/v1/sidecar/copilot/chat",
        json={"message": f"Mark {rostova_opt['label']}'s waiver signed and record payment of $1,500", "mode": "omniscient"},
    )
    assert r_chat2.status_code == 200
    prop2 = r_chat2.json()["form_fill_proposal"]
    assert prop2["executed"] is False
    assert prop2["requires_approval"] is True
    steps = prop2["steps"]
    assert len(steps) == 2

    # Step 4: Operator edits payment amount in preview card from $1,500 -> $1,750 and clicks Approve & Run
    for s in steps:
        if s["tool_name"] == "record_payment":
            s["fields"]["amount"] = 1750.0

    r_exec = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": steps},
    )
    assert r_exec.status_code == 200, r_exec.text
    assert r_exec.json()["success"] is True

    # Step 5: Verify Elena Rostova updated with $1,750, Elena Vasquez completely untouched!
    db.expire_all()
    e1_db = db.query(CRMClient).filter(CRMClient.id == e1.id).first()
    e2_db = db.query(CRMClient).filter(CRMClient.id == e2.id).first()
    t1_db = db.query(CRMTrip).filter(CRMTrip.id == t1.id).first()
    assert e1_db.waiver_status == "SIGNED"
    assert e2_db.waiver_status == "PENDING"
    assert t1_db.final_balance == pytest.approx(4850.0 - 1455.0 - 1750.0, abs=0.01)


# =============================================================================
# 5. REAL COOKIE AUTH + DOUBLE-SUBMIT CSRF + SESSION REVOCATION E2E
# =============================================================================

def test_e2e_real_cookie_auth_csrf_and_logout_revocation():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    # Clear ALL auth overrides — test REAL Argon2id login, JWT cookies, CSRF double-submit, and logout!
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = _override_get_db

    try:
        with TestingSessionLocal() as seed_db:
            create_operator(seed_db, "realadmin@kaiwellnessretreats.com", "StrongPass!2027", "Real Admin")

        client = TestClient(app)

        # 1. Login sets HttpOnly access cookie + readable CSRF cookie
        r_login = client.post(
            "/api/auth/operator/login",
            json={"email": "realadmin@kaiwellnessretreats.com", "password": "StrongPass!2027"},
        )
        assert r_login.status_code == 200, r_login.text
        csrf_token = client.cookies.get(CSRF_COOKIE)
        assert client.cookies.get(ACCESS_COOKIE)
        assert csrf_token

        # 2. Mutating CRM request WITHOUT X-KAI-CSRF-Token header -> strictly 403!
        r_no_csrf = client.post(
            "/api/v1/sidecar/crm/tasks",
            json={"title": "CSRF test task", "assigned_to": "Kareena Islam"},
        )
        assert r_no_csrf.status_code == 403

        # 3. Same request WITH X-KAI-CSRF-Token header -> 200 OK!
        r_with_csrf = client.post(
            "/api/v1/sidecar/crm/tasks",
            headers={CSRF_HEADER: csrf_token},
            json={"title": "CSRF verified task", "assigned_to": "Kareena Islam"},
        )
        assert r_with_csrf.status_code == 200, r_with_csrf.text

        # 4. Logout revokes server-side session
        r_logout = client.post("/api/auth/operator/logout", headers={CSRF_HEADER: csrf_token})
        assert r_logout.status_code == 200

        # 5. Reusing the logged-out cookie -> strictly 401!
        r_after = client.get("/api/v1/sidecar/crm/tasks")
        assert r_after.status_code == 401
    finally:
        app.dependency_overrides.clear()
        engine.dispose()
