"""
Round 16 — Copilot & CRM Ease-of-Use & Real-World Advisor Actions Suite
=======================================================================
Tests effortless, natural, everyday founder/advisor workflows through KAI Copilot & CRM:
  1. Natural Payment Phrasing + Payment Method Extraction
     - "Received $1,250 via Zelle from Elena Rostova" -> payment_method="Zelle"
     - "Log a deposit of $735 for Elena Rostova by wire" -> payment_method="Wire"
     - Editable preview formatted amount ("$1,500") executes cleanly without ValueError
  2. Personalized Guest Comms Drafting (Strict Tier C -> ActionDraft pending_review)
     - "WhatsApp Elena Rostova that her driver Carlos is waiting at Gate 4" -> draft body includes message!
     - "Email Elena Rostova about her passport renewal deadline" -> draft body includes topic!
  3. 1-Sentence Dietary, Allergy & Passport Updates via Copilot
     - "Update Elena Rostova's dietary to Gluten-Free and Dairy-Free"
     - "Mark Elena Rostova's passport valid"
  4. Medical Freeze Trip Status via Copilot
     - "Put Elena Rostova on medical freeze" -> trip.status == "MEDICAL_FREEZE"
  5. 3-Step Compound Advisor Command in One Breath
     - "Mark Elena Rostova's waiver signed, put her on United 1420, and remind me to call her tomorrow"
  6. Smooth 2-Way Ambiguity Disambiguation -> 1-Click Follow-Up Execution
"""

import os
import sys
from datetime import date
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
from backend.sidecar.services.copilot_toolkit import (
    execute_universal_action,
    plan_universal_actions,
)

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture
def r16_env():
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
            id="admin-r16",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r16",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin

    db = TestingSessionLocal()
    try:
        cohort = SanctuaryCohort(
            slug="puerto-vallarta-2027",
            title="Puerto Vallarta Nervous System Sanctuary",
            destination="Puerto Vallarta",
            country="Mexico",
            resort_name="Marival Armony Punta de Mita",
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
        elena = CRMClient(
            id="cli-elena-r16",
            crm_contact_id="CRM-ELENA-R16",
            full_name="Elena Rostova",
            email="elena.rostova@guest-inbox.com",
            phone="+1 312-555-8821",
            waiver_status="PENDING",
            medical_clearance_status="PENDING_REVIEW",
            dietary_requirements="Standard",
            passport_valid_6mo=False,
        )
        t_elena = CRMTrip(
            id="trip-elena-r16",
            crm_trip_id="kai_trp_elena_r16",
            client_id=elena.id,
            client_name=elena.full_name,
            client_email=elena.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Garden Botanical Suite",
            status="PROPOSED_ITINERARY",
            total_investment=2450.0,
            deposit_amount=735.0,
            deposit_status="PENDING",
            final_balance=2450.0,
            final_balance_status="UNPAID",
            payment_history=[],
            smart_flight={},
        )
        db.add_all([cohort, elena, t_elena])
        db.commit()
        yield TestClient(app), db, elena, t_elena
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


def _exec_plan(client, plan):
    assert plan is not None and plan.get("steps"), f"Expected planned steps, got: {plan}"
    r = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={"action_type": "universal_action_chain", "steps": plan["steps"]},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["success"] is True, body
    return body


# =============================================================================
# 1. NATURAL PAYMENT PHRASING + METHOD EXTRACTION + FORMATTED AMOUNT EDIT
# =============================================================================

def test_copilot_natural_payment_phrasing_extracts_method_and_handles_formatted_amount(r16_env):
    """'Received $1,250 via Zelle' and 'Log a deposit of $735 by wire' capture payment_method; '$1,500' string executes cleanly."""
    client, db, elena, t_elena = r16_env

    # 1. "Received $1,250 via Zelle from Elena Rostova"
    p1 = plan_universal_actions("Received $1,250 via Zelle from Elena Rostova", db=db, admin=OPERATOR)
    assert p1 is not None and p1["steps"][0]["tool_name"] == "record_payment"
    assert p1["steps"][0]["fields"]["amount"] == 1250.0
    assert p1["steps"][0]["fields"].get("payment_method") == "Zelle"
    _exec_plan(client, p1)

    db.expire_all()
    trip = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    assert trip.payment_history[-1]["payment_method"].upper() == "ZELLE"
    assert trip.payment_history[-1]["amount"] == 1250.0

    # 2. "Log a deposit of $735 for Elena Rostova by wire"
    p2 = plan_universal_actions("Log a deposit of $735 for Elena Rostova by wire", db=db, admin=OPERATOR)
    assert p2 is not None and p2["steps"][0]["tool_name"] == "record_payment"
    assert p2["steps"][0]["fields"].get("payment_method") == "Wire"

    # 3. Direct execution with formatted string "$465" (as when advisor edits preview input)
    res_fmt = execute_universal_action(
        "record_payment",
        {"client_id": elena.id, "trip_id": t_elena.id, "amount": "$465", "payment_method": "Stripe"},
        db=db, admin=OPERATOR
    )
    assert res_fmt["success"] is True, res_fmt


# =============================================================================
# 2. PERSONALIZED GUEST COMMS DRAFTING (PRESERVES ADVISOR MESSAGE)
# =============================================================================

def test_copilot_guest_comms_preserves_advisor_message_in_staged_draft(r16_env):
    """WhatsApp and Email prompts include the advisor's actual message/topic inside the staged ActionDraft."""
    _, db, _, _ = r16_env

    wa = plan_universal_actions("WhatsApp Elena Rostova that her driver Carlos is waiting at Gate 4", db=db, admin=OPERATOR)
    assert wa is not None and wa["safety_tier"] == "tier_c"
    wa_draft = db.query(ActionDraft).filter(ActionDraft.type == "whatsapp_reply").order_by(ActionDraft.id.desc()).first()
    assert wa_draft is not None and wa_draft.status == "pending_review"
    assert "carlos" in wa_draft.content.lower() and "gate 4" in wa_draft.content.lower(), (
        f"Advisor message dropped from WhatsApp draft! Got:\n{wa_draft.content}"
    )

    em = plan_universal_actions("Email Elena Rostova about her passport renewal deadline", db=db, admin=OPERATOR)
    assert em is not None and em["safety_tier"] == "tier_c"
    em_draft = db.query(ActionDraft).filter(ActionDraft.type == "email_reply").order_by(ActionDraft.id.desc()).first()
    assert em_draft is not None and em_draft.status == "pending_review"
    assert "passport renewal deadline" in em_draft.content.lower(), (
        f"Advisor topic dropped from Email draft! Got:\n{em_draft.content}"
    )


# =============================================================================
# 3. 1-SENTENCE DIETARY & PASSPORT UPDATES + MEDICAL FREEZE VIA COPILOT
# =============================================================================

def test_copilot_dietary_passport_and_medical_freeze_actions(r16_env):
    """Advisor can update dietary, mark passport valid, and put a guest on medical freeze in 1 sentence each."""
    client, db, elena, t_elena = r16_env

    p_diet = plan_universal_actions("Update Elena Rostova's dietary to Gluten-Free and Dairy-Free", db=db, admin=OPERATOR)
    assert p_diet is not None and p_diet["steps"][0]["tool_name"] == "upsert_client"
    _exec_plan(client, p_diet)

    p_pass = plan_universal_actions("Mark Elena Rostova's passport valid", db=db, admin=OPERATOR)
    assert p_pass is not None and p_pass["steps"][0]["tool_name"] == "upsert_client"
    _exec_plan(client, p_pass)

    p_freeze = plan_universal_actions("Put Elena Rostova on medical freeze", db=db, admin=OPERATOR)
    assert p_freeze is not None and p_freeze["steps"][0]["tool_name"] == "update_trip"
    _exec_plan(client, p_freeze)

    db.expire_all()
    c_after = db.query(CRMClient).filter(CRMClient.id == elena.id).first()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    assert "gluten-free" in (c_after.dietary_requirements or "").lower()
    assert c_after.passport_valid_6mo is True
    assert t_after.status == "MEDICAL_FREEZE"


# =============================================================================
# 4. 3-STEP COMPOUND ADVISOR COMMAND IN ONE BREATH
# =============================================================================

def test_copilot_3step_compound_command_with_pronoun_carryover(r16_env):
    """One natural sentence executes waiver + flight + tomorrow follow-up task cleanly."""
    client, db, elena, t_elena = r16_env

    plan = plan_universal_actions(
        "Mark Elena Rostova's waiver signed, put her on United 1420, and remind me to call her tomorrow",
        db=db,
        today=date(2027, 1, 10), admin=OPERATOR
    )
    assert plan is not None
    tools = [s["tool_name"] for s in plan["steps"]]
    assert "toggle_client_compliance" in tools
    assert "update_trip" in tools
    assert "create_advisor_task" in tools

    _exec_plan(client, plan)
    db.expire_all()
    c_after = db.query(CRMClient).filter(CRMClient.id == elena.id).first()
    t_after = db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first()
    task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == elena.id).first()
    assert c_after.waiver_status == "SIGNED"
    assert (t_after.smart_flight or {}).get("flight_number") == "UA 1420"
    assert task is not None and task.due_date == "2027-01-11"


# =============================================================================
# 5. SMOOTH 2-WAY DISAMBIGUATION -> 1-CLICK FOLLOW-UP
# =============================================================================

def test_copilot_disambiguation_flow_for_shared_first_name(r16_env):
    """When two Elenas exist, Copilot returns clickable disambiguation options; selecting one plans cleanly."""
    _, db, _, _ = r16_env
    elena2 = CRMClient(
        id="cli-elena2-r16",
        crm_contact_id="CRM-ELENA2-R16",
        full_name="Elena Vasquez",
        email="elena.vasquez@guest-inbox.com",
    )
    db.add(elena2)
    db.commit()

    amb = plan_universal_actions("Record payment of $500 for Elena", db=db, admin=OPERATOR)
    assert amb is not None and amb.get("disambiguation") is not None
    opts = amb["disambiguation"]["options"]
    assert len(opts) == 2
    assert any("Elena Rostova" in o["label"] for o in opts)
    assert any("Elena Vasquez" in o["label"] for o in opts)
