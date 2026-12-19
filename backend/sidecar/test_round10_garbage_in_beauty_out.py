"""
Round 10 — Garbage In, Beauty Out (Resort Manifests, Vouchers, Legacy CRM 360 & Guest Companion)
================================================================================================
Tests messy real-world hospitality & clinical inputs:
  1. Resort / Ground-Operator Manifest Diff (LAST, FIRST + honorifics + ALL CAPS,
     diacritics Jose vs José, null/blank manifest rows, WAITLIST excluded from active cap)
  2. Voucher / Contract Text Parsing (ISO dates YYYY-MM-DD, USD amounts without '$',
     zero-width chars, empty/None input)
  3. CRM Client List & 360 Dossier Resilience (corrupted tags with None/int, corrupted
     payment_history, non-dict activity_log/activity_timeline, numeric timestamps)
  4. Guest Companion Flight & Dietary Updates (flight_request=None in session, messy
     lowercase/hyphen flight '  ua-1420  ', duplicate/blank/HTML-injected dietary_tags)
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
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.reconciliation import audit_manifest_diff, parse_voucher_text
from backend.sidecar.services.guest_portal_service import (
    generate_guest_magic_token,
    submit_guest_flight_update,
    submit_guest_dietary_update,
)


@pytest.fixture
def r10_env():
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
            id="admin-r10",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r10",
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
        db.add(cohort)

        elena = CRMClient(
            id="cli-elena-r10",
            crm_contact_id="CRM-ELENA-R10",
            full_name="Elena Rostova",
            email="elena.rostova@example.com",
            phone="+1 312-555-8821",
            tags=["VIP", "Alumni"],
        )
        jose = CRMClient(
            id="cli-jose-r10",
            crm_contact_id="CRM-JOSE-R10",
            full_name="José García",
            email="jose.garcia@example.com",
            phone="+1 415-555-9932",
            tags=["Returning"],
        )
        wait_guest = CRMClient(
            id="cli-wait-r10",
            crm_contact_id="CRM-WAIT-R10",
            full_name="Waitlist Wendy",
            email="wendy.wait@example.com",
        )
        db.add_all([elena, jose, wait_guest])

        t_elena = CRMTrip(
            id="trip-elena-r10",
            crm_trip_id="kai_trp_elena_r10",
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
            payment_history=[{"amount": 735.0, "method": "Zelle"}],
        )
        t_jose = CRMTrip(
            id="trip-jose-r10",
            crm_trip_id="kai_trp_jose_r10",
            client_id=jose.id,
            client_name=jose.full_name,
            client_email=jose.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Garden Botanical Suite",
            status="CONFIRMED",
            total_investment=2250.0,
            deposit_amount=675.0,
            deposit_status="PAID",
            final_balance=1575.0,
            final_balance_status="UNPAID",
            payment_history=[{"amount": 675.0, "method": "Wire"}],
        )
        t_wait = CRMTrip(
            id="trip-wait-r10",
            crm_trip_id="kai_trp_wait_r10",
            client_id=wait_guest.id,
            client_name=wait_guest.full_name,
            client_email=wait_guest.email,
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
        db.add_all([t_elena, t_jose, t_wait])
        db.commit()

        yield TestClient(app), db
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. RESORT MANIFEST DIFF — GARBAGE IN, BEAUTY OUT
# =============================================================================

def test_manifest_diff_handles_last_first_honorifics_accents_null_rows_and_excludes_waitlist(r10_env):
    """Resort rooming list with 'ROSTOVA, ELENA MS.', ASCII 'Jose Garcia', and null/blank rows matches cleanly & ignores WAITLIST."""
    _, db = r10_env
    messy_resort_manifest = [
        {"name": "ROSTOVA, ELENA MS.", "room": "Oceanfront King Suite"},
        {"name": "  Jose   Garcia  ", "room": "Garden Botanical Suite"},
        {"name": None, "room": None},
        {"name": "   ", "room": ""},
    ]
    diff = audit_manifest_diff(
        db=db,
        sanctuary_slug="puerto-vallarta-2027",
        external_guest_records=messy_resort_manifest,
        document_name="marival_rooming_list.csv",
    )
    assert diff.status == "PENDING_APPROVAL"
    # Only the 2 real non-blank guests count, and Waitlist Wendy is NOT flagged as missing
    discrepancy_types = [d["type"] for d in (diff.discrepancies or [])]
    assert "UNREGISTERED_MANIFEST_GUEST" not in discrepancy_types, f"False unregistered guest: {diff.discrepancies}"
    assert "MISSING_FROM_EXTERNAL_MANIFEST" not in discrepancy_types, f"Waitlist or matched guest flagged missing: {diff.discrepancies}"
    assert "ROOM_TIER_MISMATCH" not in discrepancy_types, f"False room mismatch: {diff.discrepancies}"


# =============================================================================
# 2. VOUCHER PARSING — ISO DATES, USD WITHOUT $, ZERO-WIDTH & EMPTY INPUT
# =============================================================================

def test_parse_voucher_text_handles_iso_dates_usd_without_dollar_and_empty_input():
    """Messy supplier voucher with ISO dates, 'USD 3,250.00', and zero-width chars parses cleanly; empty/None never crashes."""
    messy_voucher = (
        "\ufeffMARIVAL ARMONY GROUP CONTRACT\n"
        "VAX Booking # 88442211\n"
        "Check-In: 2027-02-11 | Check-Out: 2027-02-14\n"
        "Total Contracted Rate: USD 3,250.00\n"
        "Assigned Block: SUITE-04, VILLA-02"
    )
    parsed = parse_voucher_text(messy_voucher, sanctuary_slug="puerto-vallarta-2027")
    assert parsed["voucher_ref"] == "88442211"
    assert parsed["check_in"] == "2027-02-11"
    assert parsed["check_out"] == "2027-02-14"
    assert parsed["total_amount"] == 3250.0
    assert "SUITE-04" in parsed["identified_room_codes"]

    empty_parsed = parse_voucher_text("", sanctuary_slug="puerto-vallarta-2027")
    assert empty_parsed["voucher_ref"] == "VOUCHER-UNKNOWN"
    none_parsed = parse_voucher_text(None, sanctuary_slug="puerto-vallarta-2027")
    assert none_parsed["voucher_ref"] == "VOUCHER-UNKNOWN"


# =============================================================================
# 3. CRM CLIENT LIST & 360 DOSSIER — CORRUPTED LEGACY JSON RESILIENCE
# =============================================================================

def test_crm_client_list_and_360_dossier_survive_corrupted_legacy_json(r10_env):
    """GET /crm/clients?tag=vip and GET /crm/clients/{id} never 500 on corrupted tags, payment_history, or activity logs."""
    client, db = r10_env

    elena = db.query(CRMClient).filter(CRMClient.id == "cli-elena-r10").first()
    elena.tags = ["VIP", None, 123]
    elena.activity_log = [
        "corrupted-string-entry",
        {"id": "a1", "timestamp": 1700000000, "summary": "Legacy numeric ts"},
        {"id": "a2", "timestamp": "2026-10-01T12:00:00Z", "summary": "Valid ISO ts"},
    ]
    t_elena = db.query(CRMTrip).filter(CRMTrip.id == "trip-elena-r10").first()
    t_elena.payment_history = [
        {"amount": "not-a-float"},
        {"amount": None},
        "not-a-dict",
        {"amount": "500.00", "method": "Zelle"},
    ]
    t_elena.activity_timeline = [
        "corrupted-timeline-entry",
        {"event": "NOTE", "title": "Check-in", "timestamp": None},
    ]
    db.commit()

    r_list = client.get("/api/v1/sidecar/crm/clients", params={"tag": "vip"})
    assert r_list.status_code == 200, r_list.text
    assert any(c["id"] == "cli-elena-r10" for c in r_list.json())

    r_detail = client.get("/api/v1/sidecar/crm/clients/cli-elena-r10")
    assert r_detail.status_code == 200, r_detail.text
    detail = r_detail.json()
    assert detail["client"]["total_paid_all_trips"] == 500.0


# =============================================================================
# 4. GUEST COMPANION FLIGHT & DIETARY UPDATES — GARBAGE IN, BEAUTY OUT
# =============================================================================

def test_guest_companion_flight_and_dietary_garbage_sanitized_and_safe_on_null_flight_request(r10_env):
    """Flight update survives session.flight_request=None and normalizes '  ua-1420  ' -> 'UA 1420'; dietary update deduplicates & strips HTML/zero-width tags."""
    _, db = r10_env

    tok_info = generate_guest_magic_token(
        intake_id="trip-elena-r10",
        client_name="Elena Rostova",
        email="elena.rostova@example.com",
        sanctuary_slug="puerto-vallarta-2027",
        room_tier="Oceanfront King Suite",
        flight_request=None,
        wellness_profile=None,
        db=db,
    )
    # Simulate legacy session dict where flight_request is explicitly None
    legacy_session = {
        "client_name": "Elena Rostova",
        "email": "elena.rostova@example.com",
        "sanctuary_slug": "puerto-vallarta-2027",
        "flight_request": None,
    }

    f_res = submit_guest_flight_update(
        token=None,
        guest_session=legacy_session,
        flight_number="  ua-1420  ",
        delay_minutes=45,
        gate="  b12 ",
        notes="Landing late due to weather",
        db=db,
    )
    assert f_res["status"] == "staged_for_review"
    f_draft = db.query(ActionDraft).filter(ActionDraft.id == f_res["draft_id"]).first()
    assert f_draft is not None and f_draft.status == "pending_review"
    assert "UA 1420" in f_draft.content
    assert "B12" in f_draft.content

    d_res = submit_guest_dietary_update(
        token=tok_info["token"],
        dietary_tags=[
            "  Gluten-Free ",
            "",
            "gluten-free",
            "   ",
            "<script>alert(1)</script>Vegan",
            "\u200bDairy-Free",
        ],
        allergies="  Severe\u200b Peanut Allergy  ",
        special_chef_notes="<b>No cilantro</b> please",
        db=db,
    )
    assert d_res["status"] == "staged_for_review"
    d_draft = db.query(ActionDraft).filter(ActionDraft.id == d_res["draft_id"]).first()
    assert d_draft is not None and d_draft.status == "pending_review"
    assert "<script>" not in d_draft.content.lower()
    assert "<b>" not in d_draft.content.lower()
    assert "\u200b" not in d_draft.content
    assert d_draft.content.lower().count("gluten-free") == 1
    assert "Dairy-Free" in d_draft.content
    assert "Vegan" in d_draft.content
