"""
End-to-end verification tests for the KAI Universal Voice & Text Copilot Engine:
Covers 25+ realistic voice-style and typed queries across:
- Voice transcript normalization (spoken currency, flight numbers, relative dates)
- POST /copilot/transcribe endpoint (Whisper mock + normalization)
- Multi-step chained commands in one turn
- Fuzzy entity resolution & multi-guest disambiguation cards
- All 8 CRM enhancements (cohorts, readiness, T-30 chasers, commissions, waitlist,
  roommate matching/pairing, advisor tasks, bulk ops, duplicate detect/merge,
  audit trail, live/fallback FX)
- Safety Tiers A (instant read/nav), B (editable preview + Approve & Run + AuditEvent),
  and C (strict Human-in-the-Loop ActionDraft staging — zero autonomous sends)
"""

import io
import sys
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

_repo_root = Path(__file__).resolve().parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base, get_db
from backend.dependencies.auth import get_current_admin
from backend.main import app
from backend.models import ActionDraft, AuditEvent, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import (
    CRMAdvisorTask,
    CRMClient,
    CRMCommissionEntry,
    CRMTrip,
)
from backend.sidecar.services.copilot_toolkit import normalize_voice_transcript


def _setup_env():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    def override_admin():
        return AdminPrincipal(
            id="op_kareena_copilot_test",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="ADMIN",
            session_id="sess_copilot_test",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin

    # Seed realistic baseline CRM data
    db = TestingSessionLocal()
    try:
        cohort = SanctuaryCohort(
            slug="puerto-vallarta-2027",
            title="KAI Puerto Vallarta 2027",
            destination="Puerto Vallarta",
            country="Mexico",
            resort_name="Marival Armony Luxury Resort",
            gateway_airport="PVR",
            dates="2027-01-28 to 2027-02-01",
            year=2027,
            season="Winter",
            duration="5 Days / 4 Nights",
            capacity_limit=12,
            spots_remaining=8,
            investment_starting="$4,850",
            status="OPEN",
        )
        db.add(cohort)

        elena = CRMClient(
            id="cli_elena",
            crm_contact_id="kai_cnt_elena",
            full_name="Elena Rostova",
            email="elena.rostova@vervehealth.org",
            phone="+1 (617) 555-0175",
            dietary_requirements="Gluten-Free",
            waiver_status="PENDING",
            medical_clearance_status="PENDING_REVIEW",
            seeking_roommate=True,
        )
        maya1 = CRMClient(
            id="cli_maya_1",
            crm_contact_id="kai_cnt_maya1",
            full_name="Maya Lin-Vance",
            email="maya.vance@example.com",
            phone="+1 (713) 555-0148",
            dietary_requirements="Pescatarian",
            waiver_status="PENDING",
            medical_clearance_status="PENDING_REVIEW",
            seeking_roommate=True,
        )
        maya2 = CRMClient(
            id="cli_maya_2",
            crm_contact_id="kai_cnt_maya2",
            full_name="Maya Patel",
            email="maya.patel@example.com",
            phone="+1 (214) 555-0911",
            dietary_requirements="Vegetarian",
            waiver_status="SIGNED",
            medical_clearance_status="CLEARED",
        )
        dup_sloane = CRMClient(
            id="cli_sloane_dup",
            crm_contact_id="kai_cnt_sloane_dup",
            full_name="Sloane Sterling",
            email="sloane.sterling@gmail.com",
            phone="+1 (310) 555-0147",
            dietary_requirements="No shellfish",
        )
        waitlist_guest = CRMClient(
            id="cli_waitlist",
            crm_contact_id="kai_cnt_waitlist",
            full_name="Sloane Sterling",
            email="sloane@sterlingventures.io",
            phone="+1 (310) 555-0147",
        )
        db.add_all([elena, maya1, maya2, dup_sloane, waitlist_guest])

        t_elena = CRMTrip(
            id="trp_elena",
            crm_trip_id="kai_trp_elena",
            client_id=elena.id,
            client_name=elena.full_name,
            client_email=elena.email,
            sanctuary_slug="puerto-vallarta-2027",
            title="KAI Puerto Vallarta 2027",
            dates="2027-01-28 to 2027-02-01",
            room_tier="Oceanfront King Suite",
            status="DEPOSIT_PAID",
            total_investment=6000.0,
            deposit_amount=1800.0,
            deposit_status="PAID",
            final_balance=4200.0,
            final_balance_status="SCHEDULED",
            payment_history=[{"date": "2026-10-01", "amount": 1800.0, "method": "Card"}],
            created_by="Kareena Islam",
        )
        t_maya1 = CRMTrip(
            id="trp_maya1",
            crm_trip_id="kai_trp_maya1",
            client_id=maya1.id,
            client_name=maya1.full_name,
            client_email=maya1.email,
            sanctuary_slug="puerto-vallarta-2027",
            title="KAI Puerto Vallarta 2027",
            dates="2027-01-28 to 2027-02-01",
            room_tier="Oceanfront King Suite",
            status="DEPOSIT_PAID",
            total_investment=5000.0,
            deposit_amount=1500.0,
            deposit_status="PAID",
            final_balance=3500.0,
            payment_history=[{"date": "2026-10-02", "amount": 1500.0, "method": "Wire"}],
            created_by="Kareena Islam",
        )
        t_waitlist = CRMTrip(
            id="trp_waitlist",
            crm_trip_id="kai_trp_waitlist",
            client_id=waitlist_guest.id,
            client_name=waitlist_guest.full_name,
            client_email=waitlist_guest.email,
            sanctuary_slug="puerto-vallarta-2027",
            title="KAI Puerto Vallarta 2027",
            dates="2027-01-28 to 2027-02-01",
            room_tier="Shared Ocean Pavilion",
            status="WAITLIST",
            total_investment=4500.0,
            deposit_amount=0.0,
            final_balance=4500.0,
            created_by="Kareena Islam",
        )
        overdue_task = CRMAdvisorTask(
            id="tsk_overdue",
            client_id=elena.id,
            client_name=elena.full_name,
            trip_id=t_elena.id,
            title="Confirm airport SUV pickup for Elena",
            due_date="2024-01-15",
            priority="HIGH",
            assigned_to="Kareena Islam",
            status="OPEN",
            created_by="Kareena Islam",
        )
        db.add_all([t_elena, t_maya1, t_waitlist, overdue_task])
        db.commit()
    finally:
        db.close()

    return TestClient(app), TestingSessionLocal


def _chat(client: TestClient, message: str, auto_run_low_risk: bool = False):
    r = client.post(
        "/api/v1/sidecar/copilot/chat",
        json={"message": message, "mode": "omniscient", "auto_run_low_risk": auto_run_low_risk},
    )
    assert r.status_code == 200, f"Chat failed for '{message}': {r.status_code} {r.text}"
    return r.json()


def _approve(client: TestClient, proposal: dict):
    r = client.post(
        "/api/v1/sidecar/copilot/execute-action",
        json={
            "form_type": proposal.get("form_type"),
            "action_type": proposal.get("action_type"),
            "fields": proposal.get("fields") or {},
            "steps": proposal.get("steps"),
        },
    )
    assert r.status_code == 200, f"Execute failed: {r.status_code} {r.text}"
    data = r.json()
    assert data.get("success") is True, f"Action returned failure: {data}"
    return data


def test_voice_normalization_rules():
    ref = date(2026, 11, 23)  # Monday
    assert "$2,450" in normalize_voice_transcript("Record payment of twenty four fifty for Elena", today=ref)
    assert "$4,500" in normalize_voice_transcript("Deposit four point five k for Elena", today=ref)
    assert "UA 1420" in normalize_voice_transcript("Update Elena flight to united fourteen twenty", today=ref)
    assert "AA 1290" in normalize_voice_transcript("Set flight american twelve ninety", today=ref)
    assert "2026-11-24" in normalize_voice_transcript("Add a task to call Elena tomorrow", today=ref)
    assert "2026-11-27" in normalize_voice_transcript("Add a task to call Elena next Friday", today=ref)


def test_copilot_universal_actions_end_to_end():
    client, SessionLocal = _setup_env()
    try:
        # 1. Declarative Tool Catalog endpoint
        r_tools = client.get("/api/v1/sidecar/copilot/tools")
        assert r_tools.status_code == 200
        tools_body = r_tools.json()
        assert tools_body["count"] >= 20
        tool_names = {t["name"] for t in tools_body["tools"]}
        assert {"toggle_client_compliance", "record_payment", "stage_cohort_chasers", "pair_roommates", "crm_ui_command"}.issubset(tool_names)

        # 2. Voice Transcription Endpoint (/copilot/transcribe) with mocked Whisper
        with patch("backend.sidecar.services.llm_service.transcribe_audio", return_value="Record payment of twenty four fifty for Elena on united fourteen twenty"):
            r_tr = client.post(
                "/api/v1/sidecar/copilot/transcribe",
                files={"audio": ("voice.webm", io.BytesIO(b"fake-opus-audio"), "audio/webm")},
                data={"language": "en"},
            )
        assert r_tr.status_code == 200
        tr_data = r_tr.json()
        assert "$2,450" in tr_data["normalized_transcript"]
        assert "UA 1420" in tr_data["normalized_transcript"]

        # 3. Ambiguous Guest Disambiguation ("Maya" matches both Maya Lin-Vance and Maya Patel)
        res_amb = _chat(client, "Mark Maya's waiver signed")
        prop_amb = res_amb["form_fill_proposal"]
        assert prop_amb["form_type"] == "disambiguation"
        assert len(prop_amb["disambiguation"]["options"]) == 2
        labels = {o["label"] for o in prop_amb["disambiguation"]["options"]}
        assert labels == {"Maya Lin-Vance", "Maya Patel"}

        # 4. Multi-Step Chained Voice Command (3 actions in 1 turn, pronoun carryover + relative date!)
        res_chain = _chat(client, "Mark Elena's waiver signed, assign Armaan as her host, and add a task to call her Friday")
        prop_chain = res_chain["form_fill_proposal"]
        assert prop_chain["safety_tier"] == "tier_b"
        assert prop_chain["executed"] is False
        assert len(prop_chain["steps"]) == 3
        exec_chain = _approve(client, prop_chain)
        assert len(exec_chain["step_results"]) == 3
        with SessionLocal() as db:
            el = db.query(CRMClient).filter(CRMClient.id == "cli_elena").first()
            tr = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first()
            tasks = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == "cli_elena").all()
            assert el.waiver_status == "SIGNED"
            assert tr.created_by == "Armaan Islam"
            call = next(t for t in tasks if t.title.lower() == "call elena rostova")
            assert date.fromisoformat(call.due_date).weekday() == 4

        # 5. Compliance Medical Clearance Toggle
        res_med = _chat(client, "Mark Elena Rostova medical cleared")
        _approve(client, res_med["form_fill_proposal"])
        with SessionLocal() as db:
            assert db.query(CRMClient).filter(CRMClient.id == "cli_elena").first().medical_clearance_status == "CLEARED"

        # 6. Spoken Flight Number Update ("united fourteen twenty" -> UA 1420)
        res_flt = _chat(client, "Update Elena Rostova flight to united fourteen twenty")
        _approve(client, res_flt["form_fill_proposal"])
        with SessionLocal() as db:
            sf = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first().smart_flight or {}
            assert sf.get("airline") == "UA"
            assert "1420" in str(sf.get("flight_number"))

        # 7. Spoken Currency USD Payment ("twenty four fifty" -> $2,450)
        res_pay = _chat(client, "Record payment of twenty four fifty for Elena Rostova")
        _approve(client, res_pay["form_fill_proposal"])
        with SessionLocal() as db:
            tr = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first()
            assert tr.final_balance == 1750.0  # 6000 - 1800 - 2450

        # 8. Foreign Currency Payment (EUR -> USD conversion)
        res_fx_pay = _chat(client, "Record payment of 500 EUR for Elena Rostova")
        _approve(client, res_fx_pay["form_fill_proposal"])
        with SessionLocal() as db:
            tr = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first()
            assert tr.final_balance < 1750.0

        # 9. Settle Remaining Balance
        res_settle = _chat(client, "Settle remaining balance for Elena Rostova")
        _approve(client, res_settle["form_fill_proposal"])
        with SessionLocal() as db:
            tr = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first()
            assert tr.final_balance == 0.0
            assert tr.status == "CONFIRMED"

        # 10. Cancellation Policy Calculation (Tier A instant read)
        res_cancel = _chat(client, "Run cancellation policy calculation for Elena Rostova")
        assert "refund" in res_cancel["response_text"].lower()

        # 11. Low-risk Activity Log with auto_run_low_risk=True
        res_act = _chat(client, "Log call with Elena Rostova confirmed spa time", auto_run_low_risk=True)
        assert res_act["form_fill_proposal"]["executed"] is True
        with SessionLocal() as db:
            el = db.query(CRMClient).filter(CRMClient.id == "cli_elena").first()
            assert len(el.activity_log or []) >= 1

        # 12. Referral / Alumni Profile Update
        res_ref = _chat(client, "Update Maya Patel referred by Elena Rostova")
        _approve(client, res_ref["form_fill_proposal"])
        with SessionLocal() as db:
            mp = db.query(CRMClient).filter(CRMClient.id == "cli_maya_2").first()
            assert mp.referred_by == "Elena Rostova"

        # 13. Dynamic Cohort Creation via Copilot
        res_coh = _chat(client, "Create cohort Tulum Spring 2027 with 12 spots from 2027-04-10 to 2027-04-15")
        _approve(client, res_coh["form_fill_proposal"])
        with SessionLocal() as db:
            assert db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == "tulum-spring-2027").first() is not None

        # 14. Cohort Readiness Check (Tier A instant)
        res_rdy = _chat(client, "Check cohort readiness for Puerto Vallarta")
        assert "readiness" in res_rdy["response_text"].lower()

        # 15. Stage T-30 Chasers (Tier C — stages into ActionDraft, NEVER sends)
        res_chase = _chat(client, "Stage T-30 missing items chasers for Puerto Vallarta")
        assert res_chase["form_fill_proposal"]["safety_tier"] == "tier_c"
        assert res_chase["form_fill_proposal"]["target_url"] == "/portal/drafts"
        with SessionLocal() as db:
            chaser_drafts = db.query(ActionDraft).filter(ActionDraft.type == "pre_departure_chaser").all()
            assert len(chaser_drafts) >= 1
            assert all(d.status == "pending_review" and d.dispatched_at is None for d in chaser_drafts)

        # 16. Waitlist Promotion with 48h Hold
        res_wl = _chat(client, "Promote top waitlist guest in Puerto Vallarta")
        _approve(client, res_wl["form_fill_proposal"])
        with SessionLocal() as db:
            wl_trip = db.query(CRMTrip).filter(CRMTrip.id == "trp_waitlist").first()
            assert wl_trip.status == "PROPOSED_ITINERARY"

        # 17. Find Roommate Matches (Tier A) & Pair Solo Roommates with 50/50 Split (Tier B)
        res_rm_find = _chat(client, "Find roommate matches in Puerto Vallarta")
        assert "solo" in res_rm_find["response_text"].lower()
        res_rm_pair = _chat(client, "Pair Elena Rostova and Maya Lin-Vance as roommates with 50/50 split in Puerto Vallarta")
        # Elena settled $6,000 in step 9, which is more than half of the shared bill, so the split is refused.
        pair = res_rm_pair["form_fill_proposal"]
        refused = client.post("/api/v1/sidecar/copilot/execute-action", json={
            "form_type": pair["form_type"], "action_type": pair["action_type"], "fields": pair["fields"], "steps": pair["steps"],
        }).json()
        assert refused["success"] is False and "more than a half share" in str(refused)
        res_rm_pair = _chat(client, "Pair Elena Rostova and Maya Lin-Vance as roommates in Puerto Vallarta")
        _approve(client, res_rm_pair["form_fill_proposal"])
        with SessionLocal() as db:
            t1 = db.query(CRMTrip).filter(CRMTrip.id == "trp_elena").first()
            t2 = db.query(CRMTrip).filter(CRMTrip.id == "trp_maya1").first()
            assert t1.companion_trip_id == t2.id
            assert t1.total_investment == 6000.0

        # 18. Commission Create & Transition EXPECTED -> INVOICED -> PAID
        res_c1 = _chat(client, "Log Funjet commission of $720 for Elena Rostova VAX 84920174")
        _approve(client, res_c1["form_fill_proposal"])
        res_c2 = _chat(client, "Mark commission 84920174 as invoiced")
        _approve(client, res_c2["form_fill_proposal"])
        res_c3 = _chat(client, "Mark commission 84920174 as paid")
        _approve(client, res_c3["form_fill_proposal"])
        with SessionLocal() as db:
            ce = db.query(CRMCommissionEntry).filter(CRMCommissionEntry.vax_reservation_number == "84920174").first()
            assert ce is not None and ce.status == "PAID" and ce.received_commission == 720.0

        # 19. Live/Fallback FX Rates Query (Tier A)
        res_fx = _chat(client, "What are the live FX rates?")
        assert "EUR" in res_fx["response_text"] and "MXN" in res_fx["response_text"]

        # 20. Overdue Advisor Tasks Query & Complete Task
        res_ov = _chat(client, "Show overdue tasks")
        assert "Confirm airport SUV pickup" in res_ov["response_text"]
        # She has two open tasks, so the assistant asks which one instead of closing either.
        assert "Which task" in _chat(client, "Complete task for Elena Rostova", auto_run_low_risk=True)["response_text"]
        res_done = _chat(client, "Complete the airport SUV pickup task for Elena Rostova", auto_run_low_risk=True)
        assert (res_done["form_fill_proposal"] or {}).get("executed") is True, res_done

        # 21. Bulk Assign Host & Bulk Stage Broadcast (Tier C — never sends!)
        res_bulk_host = _chat(client, "Bulk assign Armaan as host for everyone in Puerto Vallarta")
        _approve(client, res_bulk_host["form_fill_proposal"])
        res_bulk_bc = _chat(client, "Bulk stage group broadcast for Puerto Vallarta: remember to bring a yoga mat")
        assert res_bulk_bc["form_fill_proposal"]["safety_tier"] == "tier_c"
        with SessionLocal() as db:
            bc_drafts = db.query(ActionDraft).filter(ActionDraft.type == "bulk_cohort_update").all()
            assert len(bc_drafts) >= 2
            assert all(d.status == "pending_review" and d.dispatched_at is None for d in bc_drafts)

        # 22. Detect Duplicates (Tier A) & Atomic Merge (Tier B)
        res_dups = _chat(client, "Detect duplicate guests")
        assert "Sloane Sterling" in res_dups["response_text"]
        res_merge = client.post(
            "/api/v1/sidecar/copilot/execute-action",
            json={
                "action_type": "merge_duplicate_clients",
                "fields": {"primary_client_id": "cli_waitlist", "duplicate_client_id": "cli_sloane_dup"},
            },
        )
        assert res_merge.status_code == 200 and res_merge.json()["success"] is True
        with SessionLocal() as db:
            assert db.query(CRMClient).filter(CRMClient.id == "cli_sloane_dup").first() is None

        # 23. Export Manifests (Rooming List, Kitchen, Driver — Tier A)
        assert "Elena Rostova" in _chat(client, "Export rooming list for Puerto Vallarta")["response_text"]
        assert "Gluten-Free" in _chat(client, "Generate kitchen dietary manifest for Puerto Vallarta")["response_text"]
        assert "UA 1420" in _chat(client, "Generate driver manifest for Puerto Vallarta")["response_text"]

        # 24. Tier C Individual Guest Email / WhatsApp (Strictly Staged — Never Sent)
        res_wa = _chat(client, "Send WhatsApp message to Maya Patel checking on flights")
        assert res_wa["form_fill_proposal"]["safety_tier"] == "tier_c"
        assert res_wa["form_fill_proposal"]["target_url"] == "/portal/drafts"
        with SessionLocal() as db:
            wa = db.query(ActionDraft).filter(ActionDraft.type == "whatsapp_reply", ActionDraft.guest_name == "Maya Patel").first()
            assert wa is not None and wa.status == "pending_review" and wa.dispatched_at is None

        # 25. UI Navigation, Tabs, Lenses, Modals & Guest Drawer (Tier A Instant)
        assert _chat(client, "Open review queue")["form_fill_proposal"]["fields"]["route"] == "/portal/drafts"
        assert _chat(client, "Switch to billing tab")["form_fill_proposal"]["fields"]["crm_tab"] == "billing"
        assert _chat(client, "Show balances due")["form_fill_proposal"]["fields"]["lens"] == "BALANCE_DUE"
        assert _chat(client, "Open audit log modal")["form_fill_proposal"]["fields"]["open_modal"] == "audit_log"
        assert _chat(client, "Open Elena Rostova drawer")["form_fill_proposal"]["fields"]["open_guest_id"] == "cli_elena"

        # 26. Staff Audit Trail Verification (Tier A + DB assertion)
        res_aud = _chat(client, "Inspect staff audit log")
        assert "audit log" in res_aud["response_text"].lower()
        with SessionLocal() as db:
            events = db.query(AuditEvent).all()
            assert len(events) >= 10, f"Expected >=10 audit events, found {len(events)}"
            assert all(e.operator_email == "kareena@grandtravelcruise.com" for e in events)

    finally:
        app.dependency_overrides.clear()


if __name__ == "__main__":
    test_voice_normalization_rules()
    test_copilot_universal_actions_end_to_end()
    print("ALL 26 UNIVERSAL VOICE & TEXT COPILOT TESTS PASSED!")
