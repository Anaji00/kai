"""
Round 19 — Copilot & CRM "Garbage In, Beauty Out" Extreme Chaos Suite
=====================================================================
Hammers KAI Copilot & CRM with ugly real-world mobile typos, pasted WhatsApp forwards,
XSS/HTML injections, dirty phone formats, and adversarial numeric edits:
  1. Mobile Keyboard Typos & Slang:
     - "recieved $1,200 via zele from Elna Rostva" -> record_payment ($1,200, Zelle, Elena Rostova)
     - "whatsap Elena Rostova that her driver is here" -> whatsapp_reply ActionDraft
     - "mark Elena's wavier signed" -> toggle_client_compliance (waiver_signed=True)
  2. Dirty Guest Creation:
     - Zero-width + <script> + multi-space + UPPERCASE email -> clean CRMClient
  3. Adversarial / Non-Numeric Field Edits on Direct Execution:
     - record_payment: NaN / Inf / -500 / "abc" -> success=False, zero DB corruption
     - create_trip: total_investment="abc" / -1000 / NaN -> success=False (no ValueError crash)
     - upsert_cohort: capacity_limit=0 / 999 / "abc" -> success=False
  4. Dirty Phone Lookup:
     - "What is the balance for 312.555.8821?" -> resolves Elena & returns live balance
  5. Multi-Line Pasted WhatsApp Message into Copilot:
     - "[11/29, 9:42 PM] Elena Rostova: Hey Kareena!\n\nPut me on Delta 905 and mark my passport valid?? ✈️🙏"
  6. XSS/HTML Sanitization in Copilot Tasks & Activity Logs:
     - Strips <script> / <img onerror=...> from task title and activity summary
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
def r19_env():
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
            id="admin-r19",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r19",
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
        elena = CRMClient(
            id="cli-elena-r19",
            crm_contact_id="CRM-ELENA-R19",
            full_name="Elena Rostova",
            email="elena.rostova@example.com",
            phone="+1 (312) 555-8821",
            waiver_status="PENDING",
            medical_clearance_status="PENDING_REVIEW",
            passport_valid_6mo=False,
        )
        t_elena = CRMTrip(
            id="trip-elena-r19",
            crm_trip_id="kai_trp_elena_r19",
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
            payment_history=[{"amount": 735.0, "method": "Wire", "date": "2026-10-01"}],
            smart_flight={},
        )
        db.add_all([cohort, elena, t_elena])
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


# =============================================================================
# 1. MOBILE KEYBOARD TYPOS & SLANG -> CLEAN CRM ACTIONS
# =============================================================================

def test_copilot_handles_mobile_typos_recieved_zele_whatsap_wavier(r19_env):
    """Common mobile typos ('recieved', 'zele', 'Elna Rostva', 'whatsap', 'wavier') still route & execute cleanly."""
    client, db, elena, t_elena = r19_env

    p_pay = plan_universal_actions("recieved $1,200 via zele from Elna Rostva", db=db, admin=OPERATOR)
    assert p_pay is not None and p_pay["steps"][0]["tool_name"] == "record_payment"
    assert p_pay["steps"][0]["fields"]["amount"] == 1200.0
    assert p_pay["steps"][0]["fields"].get("payment_method") == "Zelle"
    _exec(client, p_pay)

    p_wa = plan_universal_actions("whatsap Elena Rostova that her driver is here", db=db, admin=OPERATOR)
    assert p_wa is not None and p_wa["safety_tier"] == "tier_c"
    wa_draft = db.query(ActionDraft).filter(ActionDraft.type == "whatsapp_reply").order_by(ActionDraft.id.desc()).first()
    assert wa_draft is not None and "driver is here" in wa_draft.content.lower()

    p_wav = plan_universal_actions("mark Elena's wavier signed", db=db, admin=OPERATOR)
    assert p_wav is not None and p_wav["steps"][0]["tool_name"] == "toggle_client_compliance"
    _exec(client, p_wav)

    db.expire_all()
    assert db.query(CRMClient).filter(CRMClient.id == elena.id).first().waiver_status == "SIGNED"


# =============================================================================
# 2. DIRTY GUEST CREATION -> CLEAN CRMCLIENT
# =============================================================================

def test_copilot_dirty_guest_creation_strips_xss_zero_width_and_lowercases_email(r19_env):
    """Adding a guest with <script>, BOM/zero-width, extra spaces, and UPPERCASE email produces a clean CRMClient."""
    client, db, *_ = r19_env
    plan = plan_universal_actions(
        "Add new guest \ufeff\u200b<script>alert(1)</script>Sofia   Delgado, email SOFIA.DELGADO@GMAIL.COM, phone (312) 555-0198",
        db=db, admin=OPERATOR
    )
    assert plan is not None and plan["steps"][0]["tool_name"] == "upsert_client"
    _exec(client, plan)

    db.expire_all()
    sofia = db.query(CRMClient).filter(CRMClient.email == "sofia.delgado@gmail.com").first()
    assert sofia is not None
    assert sofia.full_name == "Sofia Delgado"
    assert "<script>" not in sofia.full_name.lower()


# =============================================================================
# 3. ADVERSARIAL NUMERIC EDITS ON DIRECT TOOL EXECUTION
# =============================================================================

def test_copilot_direct_execution_blocks_nan_negative_and_non_numeric_garbage(r19_env):
    """Adversarial preview edits (NaN, Inf, negative, non-numeric) return success=False without corrupting DB."""
    _, db, elena, t_elena = r19_env

    for bad_amt in ("abc", -500, "Infinity", "NaN", 0):
        res = execute_universal_action(
            "record_payment",
            {"client_id": elena.id, "trip_id": t_elena.id, "amount": bad_amt},
            db=db, admin=OPERATOR
        )
        assert res["success"] is False, f"Expected failure for payment amount={bad_amt!r}, got {res}"

    for bad_inv in ("not-a-number", -1000, "NaN", "Infinity"):
        res = execute_universal_action(
            "create_trip",
            {"client_id": elena.id, "sanctuary_slug": "nosara", "total_investment": bad_inv},
            db=db, admin=OPERATOR
        )
        assert res["success"] is False, f"Expected failure for total_investment={bad_inv!r}, got {res}"

    for bad_cap in (0, -5, 999, "abc"):
        res = execute_universal_action(
            "upsert_cohort",
            {"slug": "bad-cohort", "title": "Bad Cohort", "capacity_limit": bad_cap},
            db=db, admin=OPERATOR
        )
        assert res["success"] is False, f"Expected failure for capacity_limit={bad_cap!r}, got {res}"


# =============================================================================
# 4. DIRTY PHONE LOOKUP & MULTI-LINE WHATSAPP FORWARD PASTED INTO COPILOT
# =============================================================================

def test_copilot_dirty_phone_lookup_and_multiline_whatsapp_paste(r19_env):
    """Dotted phone '312.555.8821' resolves Elena's balance; pasted WhatsApp forward updates flight + passport."""
    client, db, elena, t_elena = r19_env

    r_phone = plan_universal_actions("What is the balance for 312.555.8821?", db=db, admin=OPERATOR)
    assert r_phone is not None and r_phone["executed"] is True
    assert "$1,715" in r_phone["response_text"]

    pasted_wa = "[11/29, 9:42 PM] Elena Rostova: Hey Kareena!\n\nPut me on Delta 905 and mark my passport valid?? ✈️🙏"
    p_wa = plan_universal_actions(pasted_wa, db=db, admin=OPERATOR)
    assert p_wa is not None
    tools = [s["tool_name"] for s in p_wa["steps"]]
    assert "update_trip" in tools
    assert "upsert_client" in tools
    _exec(client, p_wa)

    db.expire_all()
    assert (db.query(CRMTrip).filter(CRMTrip.id == t_elena.id).first().smart_flight or {}).get("flight_number") == "DL 905"
    assert db.query(CRMClient).filter(CRMClient.id == elena.id).first().passport_valid_6mo is True


# =============================================================================
# 5. XSS / HTML SANITIZATION IN COPILOT TASKS & ACTIVITY LOGS
# =============================================================================

def test_copilot_strips_xss_from_advisor_tasks_and_activity_logs(r19_env):
    """HTML/<script>/<img> tags in Copilot task titles and activity logs are stripped cleanly before persisting."""
    client, db, elena, _ = r19_env

    p_task = plan_universal_actions(
        "Add task for Elena Rostova: <script>alert(1)</script>Verify passport scan tomorrow",
        db=db,
        today=date(2027, 1, 10), admin=OPERATOR
    )
    assert p_task is not None and p_task["steps"][0]["tool_name"] == "create_advisor_task"
    _exec(client, p_task)

    p_act = plan_universal_actions(
        "Log a call with Elena Rostova: <img src=x onerror=alert(1)>Confirmed vegan dinner",
        db=db, admin=OPERATOR
    )
    assert p_act is not None and p_act["steps"][0]["tool_name"] == "log_client_activity"
    _exec(client, p_act)

    db.expire_all()
    task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == elena.id).first()
    assert task is not None
    assert "<script>" not in (task.title or "").lower()
    assert "Verify passport scan" in (task.title or "")

    c_after = db.query(CRMClient).filter(CRMClient.id == elena.id).first()
    top_act = (c_after.activity_log or [{}])[0]
    assert "<img" not in (top_act.get("summary") or "").lower()
    assert "Confirmed vegan dinner" in (top_act.get("summary") or "")
