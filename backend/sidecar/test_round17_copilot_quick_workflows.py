"""
Round 17 — Copilot & CRM Quick-Create, Targeted Waitlist, Natural Task Ops & Lookup Suite
=========================================================================================
Tests 5 high-frequency founder/advisor CRM actions via natural language:
  1. Quick-create brand-new guest:
     "Add new guest Sophia Alvarez, email sophia@luxmail.io, phone 312-555-9090"
  2. Quick-book guest into a cohort:
     "Book Elena Rostova into Cozumel Oceanfront King Suite for $3,250"
  3. Targeted waitlist promotion with custom hold hours:
     "Promote Camila Solis from waitlist with 72h hold"
  4. Natural task completion, snooze & reassignment with guest name in the middle:
     "Mark Elena Rostova's task done", "Reassign Elena Rostova's task to Armaan",
     "Snooze Elena Rostova's task to 2027-01-20"
  5. Quick guest lookup ("Pull up Elena Rostova") -> instant Tier A drawer open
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
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.services.copilot_toolkit import plan_universal_actions


@pytest.fixture
def r17_env():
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
            id="admin-r17",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r17",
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
            slug="cozumel-2027",
            title="Cozumel Canopy Sanctuary",
            destination="Cozumel",
            country="Costa Rica",
            resort_name="KAI Cozumel Estate",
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
            id="cli-elena-r17",
            crm_contact_id="CRM-ELENA-R17",
            full_name="Elena Rostova",
            email="elena.rostova@example.com",
            phone="+1 312-555-8821",
        )
        camila = CRMClient(
            id="cli-camila-r17",
            crm_contact_id="CRM-CAMILA-R17",
            full_name="Camila Solis",
            email="camila.solis@example.com",
            phone="+1 415-555-7777",
        )
        t_elena = CRMTrip(
            id="trip-elena-r17",
            crm_trip_id="kai_trp_elena_r17",
            client_id=elena.id,
            client_name=elena.full_name,
            client_email=elena.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="CONFIRMED",
            total_investment=2450.0,
            deposit_amount=735.0,
            deposit_status="PAID",
            final_balance=1715.0,
            final_balance_status="UNPAID",
        )
        t_camila = CRMTrip(
            id="trip-camila-r17",
            crm_trip_id="kai_trp_camila_r17",
            client_id=camila.id,
            client_name=camila.full_name,
            client_email=camila.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Garden Botanical Suite",
            status="WAITLIST",
            total_investment=2250.0,
            deposit_amount=675.0,
            deposit_status="PENDING",
            final_balance=1575.0,
            final_balance_status="PENDING",
        )
        task_elena = CRMAdvisorTask(
            id="task-elena-r17",
            client_id=elena.id,
            client_name=elena.full_name,
            trip_id=t_elena.id,
            title="Confirm Elena flight itinerary",
            due_date="2027-01-12",
            priority="HIGH",
            assigned_to="Kareena Islam",
            status="OPEN",
            created_by="Kareena Islam",
        )
        db.add_all([c_pv, c_nos, elena, camila, t_elena, t_camila, task_elena])
        db.commit()
        yield TestClient(app), db, elena, camila, t_camila, task_elena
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


def test_copilot_quick_create_new_guest_in_one_sentence(r17_env):
    """'Add new guest Sophia Alvarez, email sophia@luxmail.io, phone 312-555-9090' creates CRMClient cleanly."""
    client, db, *_ = r17_env
    plan = plan_universal_actions(
        "Add new guest Sophia Alvarez, email sophia@luxmail.io, phone 312-555-9090",
        db=db,
    )
    assert plan is not None and plan["steps"][0]["tool_name"] == "upsert_client"
    _exec(client, plan)

    db.expire_all()
    sophia = db.query(CRMClient).filter(CRMClient.email == "sophia@luxmail.io").first()
    assert sophia is not None
    assert sophia.full_name == "Sophia Alvarez"
    assert "312-555-9090" in (sophia.phone or "")


def test_copilot_quick_book_guest_into_cohort_in_one_sentence(r17_env):
    """'Book Elena Rostova into Cozumel Oceanfront King Suite for $3,250' creates CRMTrip cleanly."""
    client, db, elena, *_ = r17_env
    plan = plan_universal_actions(
        "Book Elena Rostova into Cozumel Oceanfront King Suite for $3,250",
        db=db,
    )
    assert plan is not None and plan["steps"][0]["tool_name"] == "create_trip"
    _exec(client, plan)

    db.expire_all()
    nos_trip = db.query(CRMTrip).filter(
        CRMTrip.client_id == elena.id,
        CRMTrip.sanctuary_slug == "cozumel-2027",
    ).first()
    assert nos_trip is not None
    assert nos_trip.total_investment == 3250.0
    assert "Oceanfront King Suite" in (nos_trip.room_tier or "")


def test_copilot_promote_specific_waitlisted_guest_with_custom_hold_hours(r17_env):
    """'Promote Camila Solis from waitlist with 72h hold' targets Camila's trip_id and uses 72h hold."""
    client, db, _, camila, t_camila, _ = r17_env
    plan = plan_universal_actions("Promote Camila Solis from waitlist with 72h hold", db=db)
    assert plan is not None and plan["steps"][0]["tool_name"] == "promote_waitlist_guest"
    fields = plan["steps"][0]["fields"]
    assert fields.get("trip_id") == t_camila.id
    assert fields.get("hold_hours") == 72

    _exec(client, plan)
    db.expire_all()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_camila.id).first()
    assert t_after.status == "PROPOSED_ITINERARY"
    draft = db.query(ActionDraft).filter(ActionDraft.type == "waitlist_promotion_invite").first()
    assert draft is not None and "72" in draft.content


def test_copilot_natural_task_reassign_snooze_and_complete_with_guest_name(r17_env):
    """'Reassign Elena Rostova's task to Armaan', 'Snooze Elena Rostova's task to 2027-01-20', and 'Mark Elena Rostova's task done' all work."""
    client, db, _, _, _, task_elena = r17_env

    p_re = plan_universal_actions("Reassign Elena Rostova's task to Armaan", db=db)
    assert p_re is not None and p_re["steps"][0]["tool_name"] == "update_advisor_task"
    _exec(client, p_re)
    db.expire_all()
    assert db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == task_elena.id).first().assigned_to == "Armaan Islam"

    p_snz = plan_universal_actions("Snooze Elena Rostova's task to 2027-01-20", db=db)
    assert p_snz is not None and p_snz["steps"][0]["tool_name"] == "update_advisor_task"
    _exec(client, p_snz)
    db.expire_all()
    t_snz = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == task_elena.id).first()
    assert t_snz.status == "SNOOZED" and t_snz.due_date == "2027-01-20"

    p_done = plan_universal_actions("Mark Elena Rostova's task done", db=db)
    assert p_done is not None and p_done["steps"][0]["tool_name"] == "update_advisor_task"
    _exec(client, p_done)
    db.expire_all()
    assert db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == task_elena.id).first().status == "DONE"


def test_copilot_quick_pull_up_guest_opens_drawer(r17_env):
    """'Pull up Elena Rostova' immediately executes Tier A crm_ui_command opening Elena's drawer."""
    _, db, elena, *_ = r17_env
    res = plan_universal_actions("Pull up Elena Rostova", db=db)
    assert res is not None and res["executed"] is True
    assert res["form_fill_proposal"]["fields"]["open_guest_id"] == elena.id
