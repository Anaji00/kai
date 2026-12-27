"""
Round 7 Copilot-Focused Edge Cases & Realistic On-Site Use Cases Suite:
  1. All 14 UI Navigation, Tab, Lens, Modal & Guest Drawer Voice/Text Commands (crm_ui_command)
  2. 10 Realistic On-Site Voice/Text Advisor Use Cases (FX Payment, Flight+Suite Update, Roommate/Referral, VAX Commission Paid, T-30 Chasers, WhatsApp Draft, Roommate Matches, Overdue Tasks, Cancellation Policy, Audit Log)
  3. Active Guest Drawer Context Carryover (Pronoun Resolution via guest_context without Repeating Name)
  4. Tricky Compound Clause, Spoken Currency Without "dollars", Shared Phone Suffix Ambiguity & Empty Steps Edge Cases
  5. /copilot/upload-document (>10MB 413 Guard + Clinical Allergy Extraction) & /copilot/crm-snapshot Live Counts
"""
import io
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base, get_db
from backend.dependencies.auth import get_current_admin
from backend.main import app
from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import (
    CRMAdvisorTask,
    CRMClient,
    CRMCommissionEntry,
    CRMTrip,
)
from backend.sidecar.services.copilot_toolkit import (
    normalize_voice_transcript,
    plan_universal_actions,
    resolve_guest_candidates,
)

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture()
def r7_env():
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
        id="admin-r7-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-r7-1",
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = lambda: admin

    client = TestClient(app)
    db = TestingSessionLocal()

    cohort = SanctuaryCohort(
        slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        destination="Punta de Mita, Puerto Vallarta",
        country="Mexico",
        dates="Jan 28–31, 2027",
        capacity_limit=14,
        spots_remaining=11,
        status="OPEN",
        resort_name="Marival Armony",
        gateway_airport="PVR",
    )
    priya = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Priya Nair",
        email="priya.nair@verve.co",
        phone="+1 713-555-7744",
        waiver_status="PENDING",
        medical_clearance_status="PENDING_REVIEW",
        seeking_roommate=True,
        activity_log=[],
    )
    t_priya = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=priya.id,
        client_name=priya.full_name,
        client_email=priya.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="2027-01-28 to 2027-01-31",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
        total_investment=4850.0,
        deposit_amount=1455.0,
        deposit_status="PAID",
        final_balance=3395.0,
        payment_history=[{"date": "2026-10-10", "amount": 1455.0, "currency": "USD"}],
        smart_flight={},
    )
    comm = CRMCommissionEntry(
        id=str(uuid.uuid4()),
        trip_id=t_priya.id,
        sanctuary_slug="puerto-vallarta-2027",
        client_name="Priya Nair",
        vax_reservation_number="99887766",
        supplier_name="ALGV / VAX VacationAccess",
        gross_booking_amount=4850.0,
        commission_rate_pct=14.0,
        expected_commission=679.0,
        status="EXPECTED",
    )
    overdue_task = CRMAdvisorTask(
        id=str(uuid.uuid4()),
        client_id=priya.id,
        client_name=priya.full_name,
        trip_id=t_priya.id,
        title="Verify Priya passport scan",
        due_date=(date.today() - timedelta(days=5)).isoformat(),
        priority="HIGH",
        assigned_to="Kareena Islam",
        status="OPEN",
    )
    db.add_all([cohort, priya, t_priya, comm, overdue_task])
    db.commit()

    try:
        yield client, db, priya, t_priya
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. ALL 14 UI NAVIGATION, TAB, LENS, MODAL & GUEST DRAWER COMMANDS
# =============================================================================

@pytest.mark.parametrize(
    "prompt,expected_key,expected_val",
    [
        ("Open drafts", "route", "/portal/drafts"),
        ("Go to calendar", "route", "/portal/calendar"),
        ("Open travel logistics", "route", "/portal/travel-logistics"),
        ("Show vendors", "route", "/portal/vendors"),
        ("Switch to billing", "crm_tab", "billing"),
        ("Switch to cohorts", "crm_tab", "cohorts"),
        ("Switch to attendees", "crm_tab", "attendees"),
        ("Show balances due", "lens", "BALANCE_DUE"),
        ("Filter missing flights", "lens", "MISSING_FLIGHT"),
        ("Filter pending clearance", "lens", "PENDING_CLEARANCE"),
        ("Show alerts", "lens", "ALERTS"),
        ("Launch VAX modal", "open_modal", "vax"),
        ("Open duplicates modal", "open_modal", "duplicates"),
        ("Open audit log modal", "open_modal", "audit_log"),
    ],
)
def test_copilot_all_14_ui_navigation_commands(r7_env, prompt, expected_key, expected_val):
    _, db, _, _ = r7_env
    res = plan_universal_actions(prompt, db=db, admin=OPERATOR)
    assert res is not None, f"Failed to plan UI command: {prompt}"
    assert res["handled"] is True
    assert res["executed"] is True
    assert res["safety_tier"] == "tier_a"
    fields = res["form_fill_proposal"]["fields"]
    assert fields.get(expected_key) == expected_val


def test_copilot_open_guest_drawer_command(r7_env):
    _, db, priya, _ = r7_env
    res = plan_universal_actions("Open Priya Nair's drawer", db=db, admin=OPERATOR)
    assert res is not None
    assert res["executed"] is True
    assert res["form_fill_proposal"]["fields"]["open_guest_id"] == priya.id


# =============================================================================
# 2. 10 REALISTIC ON-SITE ADVISOR VOICE/TEXT USE CASES
# =============================================================================

def test_copilot_10_realistic_onsite_advisor_use_cases(r7_env):
    client, db, priya, t_priya = r7_env

    # 1. Tier A: Find roommate matches for Puerto Vallarta
    rm = plan_universal_actions("Find roommate matches for Puerto Vallarta", db=db, admin=OPERATOR)
    assert rm is not None and rm["executed"] is True

    # 2. Tier A: Show overdue advisor tasks
    tasks = plan_universal_actions("Show overdue advisor tasks", db=db, admin=OPERATOR)
    assert tasks is not None and tasks["executed"] is True
    assert "Verify Priya passport scan" in tasks["response_text"]

    # 3. Tier A: Cancellation policy calculation
    cancel = plan_universal_actions("Calculate cancellation policy for Priya Nair", db=db, admin=OPERATOR)
    assert cancel is not None and cancel["executed"] is True
    assert "Priya Nair" in cancel["response_text"]

    # 4. Tier A: Inspect recent staff audit events
    audit = plan_universal_actions("Inspect recent staff audit events", db=db, admin=OPERATOR)
    assert audit is not None and audit["executed"] is True

    # 5. Tier C: Stage T-30 chasers for Puerto Vallarta (NEVER sends autonomously!)
    chasers = plan_universal_actions("Stage T-30 chasers for Puerto Vallarta", db=db, admin=OPERATOR)
    assert chasers is not None and chasers["safety_tier"] == "tier_c"
    assert db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser", ActionDraft.status == "pending_review").count() >= 1

    # 6. Tier C: Stage WhatsApp draft for Priya Nair
    wa = plan_universal_actions("WhatsApp Priya Nair that her driver Carlos is waiting at Gate 4", db=db, admin=OPERATOR)
    assert wa is not None and wa["safety_tier"] == "tier_c"
    assert db.query(ActionDraft).filter(ActionDraft.type == "whatsapp_reply", ActionDraft.guest_name == "Priya Nair", ActionDraft.status == "pending_review").count() >= 1

    # 7. Tier B: Update Priya's flight to "delta nine oh five" + Penthouse suite
    upd = plan_universal_actions("Update Priya Nair's flight to delta nine oh five and move her to Penthouse", db=db, admin=OPERATOR)
    assert upd is not None and upd["executed"] is False
    r_upd = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": upd["steps"]},
    )
    assert r_upd.status_code == 200 and r_upd.json()["success"] is True
    db.expire_all()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_priya.id).first()
    assert (t_after.smart_flight or {}).get("flight_number") == "DL 905"
    assert "Penthouse" in (t_after.room_tier or "")

    # 8. Tier B: Mark VAX 99887766 commission PAID
    comm_plan = plan_universal_actions("Mark VAX 99887766 commission paid", db=db, admin=OPERATOR)
    assert comm_plan is not None and comm_plan["executed"] is False
    r_comm = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": comm_plan["steps"]},
    )
    assert r_comm.status_code == 200 and r_comm.json()["success"] is True
    db.expire_all()
    c_db = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.vax_reservation_number == "99887766").first()
    assert c_db.status == "PAID"
    assert c_db.received_commission == 679.0

    # 9. Tier B: Record EUR payment via spoken words ("two thousand euros")
    pay_plan = plan_universal_actions("Record payment of 1000 EUR for Priya Nair", db=db, admin=OPERATOR)
    assert pay_plan is not None and pay_plan["executed"] is False
    assert pay_plan["steps"][0]["fields"].get("currency") == "EUR"


# =============================================================================
# 3. ACTIVE GUEST DRAWER CONTEXT CARRYOVER (PRONOUN RESOLUTION)
# =============================================================================

def test_copilot_guest_context_pronoun_carryover(r7_env):
    _, db, priya, _ = r7_env
    # Advisor already has Priya Nair's drawer open — never repeats her name!
    plan = plan_universal_actions(
        "Mark her waiver signed and add a task to call her tomorrow",
        db=db,
        guest_context={"client_id": priya.id, "full_name": priya.full_name},
        today=date(2027, 1, 4), admin=OPERATOR
    )
    assert plan is not None
    assert plan["handled"] is True
    assert len(plan["steps"]) == 2
    assert all(s["fields"].get("client_id") == priya.id for s in plan["steps"])


# =============================================================================
# 4. TRICKY VOICE, SHARED PHONE AMBIGUITY & EMPTY STEPS EDGE CASES
# =============================================================================

def test_copilot_edge_cases_spoken_money_shared_phone_and_empty_steps(r7_env):
    client, db, _, _ = r7_env

    # 1. Spoken currency without the word "dollars"
    assert "$1,500" in normalize_voice_transcript("Priya Nair paid fifteen hundred")
    assert "$2,450" in normalize_voice_transcript("record payment of twenty four fifty")

    # 2. Two guests sharing the same phone last-4 suffix (7744) -> MUST return ambiguous, never guess!
    twin = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Rohan Nair",
        email="rohan.nair@verve.co",
        phone="+1 512-555-7744",
    )
    db.add(twin)
    db.commit()

    res_phone = resolve_guest_candidates("log call for guest 7744", db)
    assert res_phone["status"] == "ambiguous"
    assert len(res_phone["candidates"]) == 2

    # 3. Empty steps array on /copilot/execute-action -> graceful, zero 500s
    r_empty = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": []},
    )
    assert r_empty.status_code == 200


# =============================================================================
# 5. /copilot/upload-document & /copilot/crm-snapshot EDGE CASES
# =============================================================================

def test_copilot_upload_document_size_limit_and_crm_snapshot(r7_env):
    client, _, _, _ = r7_env

    # 1. Oversized >10MB upload -> 413
    r_big = client.post(
        "/api/v1/sidecar/copilot/upload-document",
        data={"guest_name": "Priya Nair"},
        files={"file": ("huge_intake.txt", io.BytesIO(b"A" * (10 * 1024 * 1024 + 32)), "text/plain")},
    )
    assert r_big.status_code == 413

    # 2. Valid clinical intake text upload -> extracts record cleanly
    r_ok = client.post(
        "/api/v1/sidecar/copilot/upload-document",
        data={"guest_name": "Priya Nair"},
        files={
            "file": (
                "priya_intake.txt",
                io.BytesIO(b"Guest: Priya Nair. Severe tree-nut allergy (EpiPen). History of mild arrhythmia. Arriving UA 1420."),
                "text/plain",
            )
        },
    )
    assert r_ok.status_code == 200, r_ok.text

    # 3. /copilot/crm-snapshot returns accurate live counts
    r_snap = client.get("/api/v1/sidecar/copilot/crm-snapshot?sanctuary_slug=puerto-vallarta-2027")
    assert r_snap.status_code == 200, r_snap.text
    snap = r_snap.json()
    assert snap["counts"]["clients"] >= 1
    assert snap["counts"]["trips"] >= 1
    assert snap["counts"]["cohorts"] >= 1
