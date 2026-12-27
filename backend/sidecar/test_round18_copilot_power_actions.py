"""
Round 18 — Copilot & CRM Power Actions (Instant Balance Lookup, Cohort Transfer, Allergy Append & Guards)
=========================================================================================================
Tests 5 high-frequency advisor power actions & handler safety guards:
  1. Instant Tier A Guest Balance / Readiness Lookup (query_guest_summary):
     "How much does Elena Rostova owe?", "What is Elena Rostova's balance?"
  2. 1-Sentence Cohort Transfer:
     "Move Elena Rostova to Nosara" -> updates trip.sanctuary_slug == "nosara"
  3. Non-Destructive Allergy Append:
     "Add peanut allergy for Elena Rostova" preserves existing "Gluten-Free"
  4. update_trip Invalid Status Guard & Corrupted Legacy smart_flight Recovery:
     Rejects invalid status "BOGUS_HACKED"; recovers cleanly from string smart_flight
  5. Clean Activity Logging:
     "Log a call with Elena Rostova: confirmed arrival at 3pm" strips command prefix cleanly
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
from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.copilot_toolkit import (
    execute_universal_action,
    plan_universal_actions,
)

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture
def r18_env():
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
            id="admin-r18",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r18",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin

    db = TestingSessionLocal()
    try:
        c_pv = SanctuaryCohort(
            slug="puerto-vallarta-2027",
            title="Puerto Vallarta Nervous System Sanctuary",
            destination="Puerto Vallarta",
            country="Mexico",
            resort_name="Marival Armony",
            gateway_airport="PVR",
            dates="Feb 11–14, 2027",
            year=2027,
            season="Winter",
            duration="4 Days / 3 Nights",
            capacity_limit=14,
            spots_remaining=12,
            investment_starting="$2,450",
            status="OPEN",
        )
        c_nos = SanctuaryCohort(
            slug="nosara",
            title="Nosara Canopy Sanctuary",
            destination="Nosara",
            country="Costa Rica",
            resort_name="KAI Nosara Estate",
            gateway_airport="LIR",
            dates="Nov 14–20, 2026",
            year=2026,
            season="Fall",
            duration="6 Days / 5 Nights",
            capacity_limit=14,
            spots_remaining=10,
            investment_starting="$3,250",
            status="OPEN",
        )
        elena = CRMClient(
            id="cli-elena-r18",
            crm_contact_id="CRM-ELENA-R18",
            full_name="Elena Rostova",
            email="elena.rostova@example.com",
            phone="+1 312-555-8821",
            waiver_status="SIGNED",
            medical_clearance_status="CLEARED",
            dietary_requirements="Gluten-Free",
            passport_valid_6mo=True,
        )
        t_elena = CRMTrip(
            id="trip-elena-r18",
            crm_trip_id="kai_trp_elena_r18",
            client_id=elena.id,
            client_name=elena.full_name,
            client_email=elena.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="DEPOSIT_PAID",
            total_investment=2450.0,
            deposit_amount=735.0,
            deposit_status="PAID",
            final_balance=1715.0,
            final_balance_status="UNPAID",
            payment_history=[{"amount": 735.0, "method": "Zelle", "date": "2026-10-01"}],
            smart_flight={},
        )
        db.add_all([c_pv, c_nos, elena, t_elena])
        db.commit()
        yield TestClient(app), db, elena, t_elena
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _exec(client, plan):
    assert plan is not None and plan.get("steps"), f"Expected steps, got: {plan}"
    r = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": plan["steps"]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["success"] is True, r.json()
    return r.json()


def test_copilot_instant_guest_balance_and_readiness_lookup(r18_env):
    """'How much does Elena Rostova owe?' and 'What is Elena Rostova's balance?' execute Tier A immediately with live numbers."""
    _, db, _, _ = r18_env

    for prompt in ("How much does Elena Rostova owe?", "What is Elena Rostova's balance?"):
        res = plan_universal_actions(prompt, db=db, admin=OPERATOR)
        assert res is not None and res["executed"] is True, f"Expected instant Tier A answer for {prompt!r}, got: {res}"
        txt = res["response_text"]
        assert "Elena Rostova" in txt
        assert "$1,715" in txt
        assert "$735" in txt


def test_copilot_cohort_transfer_moves_guest_to_new_sanctuary(r18_env):
    """'Move Elena Rostova to Nosara' updates trip.sanctuary_slug to 'nosara'."""
    client, db, _, t_elena = r18_env
    plan = plan_universal_actions("Move Elena Rostova to Nosara", db=db, admin=OPERATOR)
    assert plan is not None and plan["steps"][0]["tool_name"] == "update_trip"
    assert plan["steps"][0]["fields"].get("sanctuary_slug") == "nosara"
    _exec(client, plan)

    db.expire_all()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    assert t_after.sanctuary_slug == "nosara"


def test_copilot_add_allergy_appends_without_overwriting_existing_dietary(r18_env):
    """'Add peanut allergy for Elena Rostova' preserves existing 'Gluten-Free' instead of wiping it."""
    client, db, elena, _ = r18_env
    plan = plan_universal_actions("Add peanut allergy for Elena Rostova", db=db, admin=OPERATOR)
    assert plan is not None and plan["steps"][0]["tool_name"] == "upsert_client"
    _exec(client, plan)

    db.expire_all()
    c_after = db.query(CRMClient).filter(CRMClient.id == elena.id).first()
    diet_low = (c_after.dietary_requirements or "").lower()
    assert "gluten-free" in diet_low, f"Existing Gluten-Free was wiped! Got: {c_after.dietary_requirements}"
    assert "peanut allergy" in diet_low


def test_copilot_update_trip_rejects_invalid_status_and_recovers_corrupted_smart_flight(r18_env):
    """update_trip rejects bogus status strings and recovers cleanly if legacy smart_flight is not a dict."""
    _, db, elena, t_elena = r18_env

    bad = execute_universal_action(
        "update_trip",
        {"client_id": elena.id, "trip_id": t_elena.id, "status": "BOGUS_HACKED"},
        db=db, admin=OPERATOR
    )
    assert bad["success"] is False

    # Corrupt smart_flight to string, then update flight via Copilot -> recovers cleanly!
    t_row = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    t_row.smart_flight = "legacy-corrupt-string"
    db.commit()

    ok = execute_universal_action(
        "update_trip",
        {"client_id": elena.id, "trip_id": t_elena.id, "flight_airline": "UA", "flight_number": "UA 1420"},
        db=db, admin=OPERATOR
    )
    assert ok["success"] is True
    db.expire_all()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    assert isinstance(t_after.smart_flight, dict)
    assert t_after.smart_flight["flight_number"] == "UA 1420"


def test_copilot_log_call_strips_command_prefix_for_clean_crm_timeline(r18_env):
    """'Log a call with Elena Rostova: confirmed arrival at 3pm' stores clean summary without command prefix."""
    client, db, elena, _ = r18_env
    plan = plan_universal_actions("Log a call with Elena Rostova: confirmed arrival at 3pm", db=db, admin=OPERATOR)
    assert plan is not None and plan["steps"][0]["tool_name"] == "log_client_activity"
    _exec(client, plan)

    db.expire_all()
    c_after = db.query(CRMClient).filter(CRMClient.id == elena.id).first()
    top_entry = (c_after.activity_log or [{}])[0]
    assert top_entry.get("category") == "CALL"
    assert top_entry.get("summary") == "confirmed arrival at 3pm"
