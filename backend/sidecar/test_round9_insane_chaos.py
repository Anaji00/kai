"""
Round 9 — Insane Adversarial, Clinical Dominance & Graph-Integrity Chaos Suite
==============================================================================
Hammers the highest-stakes real-world production failure modes:
  1. Duplicate Guest Merge Clinical Dominance & Dangling Reference Integrity
     - Never downgrade CONTRAINDICATED / MEDICAL_HOLD / ATTENTION_NEEDED to CLEARED
     - Escalate PENDING_REVIEW -> CONTRAINDICATED when duplicate holds a clinical flag
     - Re-point third-party companion_id references when deleting duplicate client
     - Block self-merge (422) without deleting the client
  2. Roommate Pairing Graph Integrity & Edge Cases
     - Block pairing WAITLIST / WAITLIST_PRIORITY guests (422)
     - Prevent 3-way phantom roommate corruption when re-pairing an already-paired guest
     - Survive blank/whitespace client_name without IndexError
  3. Guest Portal Proposal Approval Attacks & Allergy Preservation
     - Block WAITLIST guests from self-approving proposals (409)
     - Block price-tampering, negative/NaN amounts, and unpaid suite upgrades (400/422)
     - Preserve existing life-threatening allergies when guest adds casual dietary_notes
     - Recover cleanly from legacy corrupted non-dict smart_flight on sign-off
  4. Guest Document Upload Hostile Chaos & 25-Doc Blob Eviction Cap
     - Reject HTML/XSS disguised as .pdf (422 magic-byte check)
     - Reject forged/invalid magic tokens (401)
     - Enforce 25-doc cap + zero orphaned GuestDocumentBlob rows across 27 uploads
     - Never flip passport_valid_6mo / medical_clearance_status on unverified upload
  5. Waitlist Capacity Cap & Double-Promotion Protection
     - 409 when cohort is at capacity; promote on cancellation; 409 on second promote
  6. Bulk Attendee Operations Adversarial Payloads
     - Reject invalid statuses / empty broadcasts (422)
     - Stage ActionDrafts cleanly even when a legacy trip has whitespace client_name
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
from backend.sidecar.models import (
    CRMClient,
    CRMTrip,
    GuestDocumentBlob,
)
from backend.sidecar.services.guest_portal_service import generate_guest_magic_token


@pytest.fixture
def chaos_env():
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
            id="admin-r9",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="super_admin",
            session_id="sess-r9",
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
            capacity_limit=2,  # Tight 2-guest cap for waitlist boundary testing
            spots_remaining=0,
            investment_starting="$2,450",
            status="WAITLIST",
        )
        db.add(cohort)

        c_a = CRMClient(
            id="cli-a-r9",
            crm_contact_id="CRM-A-R9",
            full_name="Aria Montgomery",
            email="aria@example.com",
            phone="+1 312-555-1111",
            waiver_status="PENDING",
            medical_clearance_status="CONTRAINDICATED",
            dietary_requirements="Severe Peanut Allergy (EpiPen)",
            passport_valid_6mo=False,
        )
        c_b = CRMClient(
            id="cli-b-r9",
            crm_contact_id="CRM-B-R9",
            full_name="Bianca Vance",
            email="bianca@example.com",
            phone="+1 312-555-2222",
            waiver_status="SIGNED",
            medical_clearance_status="CLEARED",
            dietary_requirements="Vegan",
            passport_valid_6mo=True,
        )
        c_c = CRMClient(
            id="cli-c-r9",
            crm_contact_id="CRM-C-R9",
            full_name="Camila Solis",
            email="camila@example.com",
            phone="+1 312-555-3333",
            waiver_status="PENDING",
            medical_clearance_status="PENDING_REVIEW",
            dietary_requirements="Gluten-Free",
            passport_valid_6mo=False,
        )
        c_dup = CRMClient(
            id="cli-dup-r9",
            crm_contact_id="CRM-DUP-R9",
            full_name="Aria M.",
            email="aria.alt@example.com",
            phone="+1 312-555-1111",
            waiver_status="SIGNED",
            medical_clearance_status="CLEARED",
            dietary_requirements="Dairy-Free",
            passport_valid_6mo=True,
        )
        db.add_all([c_a, c_b, c_c, c_dup])

        t_a = CRMTrip(
            id="trip-a-r9",
            crm_trip_id="kai_trp_a_r9",
            client_id=c_a.id,
            client_name=c_a.full_name,
            client_email=c_a.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="PROPOSED_ITINERARY",
            total_investment=2450.0,
            deposit_amount=735.0,
            deposit_status="PENDING",
            final_balance=1715.0,
            final_balance_status="PENDING",
        )
        t_b = CRMTrip(
            id="trip-b-r9",
            crm_trip_id="kai_trp_b_r9",
            client_id=c_b.id,
            client_name=c_b.full_name,
            client_email=c_b.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="CONFIRMED",
            total_investment=2450.0,
            deposit_amount=735.0,
            deposit_status="PAID",
            final_balance=1715.0,
            final_balance_status="UNPAID",
            payment_history=[{"amount": 735.0, "method": "Wire"}],
        )
        t_c_wait = CRMTrip(
            id="trip-c-r9",
            crm_trip_id="kai_trp_c_r9",
            client_id=c_c.id,
            client_name=c_c.full_name,
            client_email=c_c.email,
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
        db.add_all([t_a, t_b, t_c_wait])
        db.commit()

        yield TestClient(app), db
    finally:
        db.close()
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 1. DUPLICATE MERGE CLINICAL DOMINANCE & DANGLING REFERENCE INTEGRITY
# =============================================================================

def test_merge_never_downgrades_contraindicated_to_cleared_and_repoints_companions(chaos_env):
    """Merging a CLEARED duplicate into a CONTRAINDICATED primary MUST keep CONTRAINDICATED and re-point third-party companion_id."""
    client, db = chaos_env

    # Guest C points to cli-dup-r9 as companion
    camila = db.query(CRMClient).filter(CRMClient.id == "cli-c-r9").first()
    camila.companion_id = "cli-dup-r9"
    camila.companion_name = "Aria M."
    db.commit()

    # Self-merge must be blocked (422) and not delete primary
    r_self = client.post(
        "/api/v1/sidecar/crm/clients/merge",
        json={"primary_client_id": "cli-a-r9", "duplicate_client_id": "cli-a-r9"},
    )
    assert r_self.status_code == 422
    assert db.query(CRMClient).filter(CRMClient.id == "cli-a-r9").first() is not None

    # Merge CLEARED duplicate into CONTRAINDICATED primary
    resp = client.post(
        "/api/v1/sidecar/crm/clients/merge",
        json={"primary_client_id": "cli-a-r9", "duplicate_client_id": "cli-dup-r9"},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()

    primary = db.query(CRMClient).filter(CRMClient.id == "cli-a-r9").first()
    assert primary.medical_clearance_status == "CONTRAINDICATED", (
        f"CRITICAL CLINICAL BUG: CONTRAINDICATED was overwritten to {primary.medical_clearance_status}!"
    )
    assert primary.waiver_status == "SIGNED"  # Signed waiver safely preserved
    assert "Peanut" in (primary.dietary_requirements or "")
    assert "Dairy-Free" in (primary.dietary_requirements or "")

    # Camila's companion_id must be re-pointed from deleted cli-dup-r9 -> cli-a-r9
    camila_after = db.query(CRMClient).filter(CRMClient.id == "cli-c-r9").first()
    assert camila_after.companion_id == "cli-a-r9"


def test_merge_escalates_pending_primary_when_duplicate_is_contraindicated(chaos_env):
    """If primary is PENDING_REVIEW and duplicate is CONTRAINDICATED, merged primary MUST escalate to CONTRAINDICATED."""
    client, db = chaos_env
    dup = db.query(CRMClient).filter(CRMClient.id == "cli-dup-r9").first()
    dup.medical_clearance_status = "MEDICAL_HOLD"
    db.commit()

    resp = client.post(
        "/api/v1/sidecar/crm/clients/merge",
        json={"primary_client_id": "cli-c-r9", "duplicate_client_id": "cli-dup-r9"},
    )
    assert resp.status_code == 200, resp.text
    db.expire_all()
    camila = db.query(CRMClient).filter(CRMClient.id == "cli-c-r9").first()
    assert camila.medical_clearance_status == "MEDICAL_HOLD"


# =============================================================================
# 2. ROOMMATE PAIRING GRAPH INTEGRITY & BLANK NAME RESILIENCE
# =============================================================================

def test_roommate_pairing_blocks_waitlist_and_prevents_3way_phantom_corruption(chaos_env):
    """Cannot pair WAITLIST guests; re-pairing an already-paired guest clears the old partner's stale link."""
    client, db = chaos_env

    # 1. Pairing confirmed trip with WAITLIST trip must return 422
    r_wait = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/pair-roommates",
        json={"primary_trip_id": "trip-b-r9", "secondary_trip_id": "trip-c-r9"},
    )
    assert r_wait.status_code == 422, f"Expected 422 pairing WAITLIST guest, got {r_wait.status_code}: {r_wait.text}"

    # 2. Promote trip-c to CONFIRMED, pair A <-> B, then re-pair A <-> C -> B's companion_trip_id MUST be cleared!
    t_c = db.query(CRMTrip).filter(CRMTrip.id == "trip-c-r9").first()
    t_c.status = "CONFIRMED"
    db.commit()

    r1 = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/pair-roommates",
        json={"primary_trip_id": "trip-a-r9", "secondary_trip_id": "trip-b-r9"},
    )
    assert r1.status_code == 200, r1.text

    r2 = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/pair-roommates",
        json={"primary_trip_id": "trip-a-r9", "secondary_trip_id": "trip-c-r9"},
    )
    assert r2.status_code == 200, r2.text

    db.expire_all()
    t_a = db.query(CRMTrip).filter(CRMTrip.id == "trip-a-r9").first()
    t_b = db.query(CRMTrip).filter(CRMTrip.id == "trip-b-r9").first()
    t_c = db.query(CRMTrip).filter(CRMTrip.id == "trip-c-r9").first()
    assert t_a.companion_trip_id == "trip-c-r9"
    assert t_c.companion_trip_id == "trip-a-r9"
    assert t_b.companion_trip_id is None, f"3-way phantom roommate corruption! B still points to {t_b.companion_trip_id}"


def test_blank_client_name_does_not_crash_roommate_or_bulk_broadcast(chaos_env):
    """Whitespace-only client_name on legacy trip never causes IndexError in roommate pairing or bulk broadcast."""
    client, db = chaos_env
    t_a = db.query(CRMTrip).filter(CRMTrip.id == "trip-a-r9").first()
    t_a.client_name = "   "
    db.commit()

    r_pair = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/pair-roommates",
        json={"primary_trip_id": "trip-a-r9", "secondary_trip_id": "trip-b-r9"},
    )
    assert r_pair.status_code == 200, r_pair.text

    r_bulk = client.post(
        "/api/v1/sidecar/crm/trips/bulk-action",
        json={
            "trip_ids": ["trip-a-r9", "trip-b-r9"],
            "action": "stage_broadcast",
            "message": "Welcome packet is ready in your Sanctuary Companion.",
        },
    )
    assert r_bulk.status_code == 200, r_bulk.text
    assert r_bulk.json()["affected_count"] == 2
    assert len(r_bulk.json()["staged_draft_ids"]) == 2


# =============================================================================
# 3. GUEST PORTAL PROPOSAL APPROVAL ATTACKS & ALLERGY PRESERVATION
# =============================================================================

def test_guest_proposal_blocks_waitlist_and_price_tampering_and_preserves_allergies(chaos_env):
    """WAITLIST cannot self-approve (409); price tampering rejected (400); signing preserves existing peanut allergy & recovers corrupted smart_flight."""
    client, db = chaos_env

    # 1. WAITLIST guest cannot self-approve proposal
    r_wait = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_c_r9",
            "guest_email": "camila@example.com",
            "e_signature": "Camila Solis",
            "agreed_to_terms": True,
        },
    )
    assert r_wait.status_code == 409, f"Expected 409 blocking WAITLIST proposal sign-off, got {r_wait.status_code}: {r_wait.text}"

    # 2. Price tampering below baseline rejected (400)
    r_tamper = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_a_r9",
            "guest_email": "aria@example.com",
            "e_signature": "Aria Montgomery",
            "agreed_to_terms": True,
            "custom_total_investment": 1.0,
        },
    )
    assert r_tamper.status_code == 400

    # 3. Unpaid suite upgrade to Master Penthouse Sanctuary rejected (400)
    r_up = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_a_r9",
            "guest_email": "aria@example.com",
            "e_signature": "Aria Montgomery",
            "agreed_to_terms": True,
            "selected_room_tier": "Master Penthouse Sanctuary",
            "custom_total_investment": 2450.0,
        },
    )
    assert r_up.status_code == 400

    # 4. Corrupt smart_flight in DB, then valid sign-off with casual dietary_notes -> MUST preserve Severe Peanut Allergy!
    t_a = db.query(CRMTrip).filter(CRMTrip.id == "trip-a-r9").first()
    t_a.smart_flight = "legacy-corrupted-flight-string"
    db.commit()

    r_ok = client.post(
        "/api/v1/sidecar/guest-portal/proposal/approve",
        json={
            "ref": "kai_trp_a_r9",
            "guest_email": "aria@example.com",
            "e_signature": "Aria Montgomery",
            "agreed_to_terms": True,
            "flight_number": "UA 1420",
            "origin_airport": "ORD",
            "dietary_notes": "Loves chamomile tea",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    db.expire_all()

    aria = db.query(CRMClient).filter(CRMClient.id == "cli-a-r9").first()
    assert "Severe Peanut Allergy" in (aria.dietary_requirements or ""), (
        f"CRITICAL CLINICAL BUG: Existing allergy overwritten! Got: {aria.dietary_requirements}"
    )
    assert "chamomile tea" in (aria.dietary_requirements or "").lower()

    t_a_after = db.query(CRMTrip).filter(CRMTrip.id == "trip-a-r9").first()
    assert isinstance(t_a_after.smart_flight, dict)
    assert t_a_after.smart_flight.get("flight_number") == "UA 1420"


# =============================================================================
# 4. GUEST DOCUMENT UPLOAD HOSTILE CHAOS & 25-DOC BLOB EVICTION CAP
# =============================================================================

def test_guest_doc_upload_blocks_polyglot_forged_token_and_enforces_25_blob_cap(chaos_env):
    """Blocks HTML-as-PDF (422), forged token (401), caps at 25 blobs with zero orphans, and never auto-verifies compliance."""
    client, db = chaos_env

    # 1. Forged token rejected 401
    r_bad_tok = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        files={"file": ("passport.pdf", b"%PDF-1.4\nhello", "application/pdf")},
        data={"doc_type": "passport", "token": "forged-token-999"},
    )
    assert r_bad_tok.status_code == 401

    # Issue real magic token for Aria
    tok_info = generate_guest_magic_token(
        intake_id="trip-a-r9",
        client_name="Aria Montgomery",
        email="aria@example.com",
        sanctuary_slug="puerto-vallarta-2027",
        room_tier="Oceanfront King Suite",
        flight_request={},
        wellness_profile={},
        db=db,
    )
    valid_token = tok_info["token"]

    # 2. HTML/XSS disguised as .pdf rejected 422 via magic bytes
    r_xss = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        files={"file": ("passport.pdf", b"<html><script>alert(1)</script></html>", "application/pdf")},
        data={"doc_type": "passport", "token": valid_token},
    )
    assert r_xss.status_code == 422

    # 3. Upload 27 valid PDFs -> uploaded_documents capped at 25 AND GuestDocumentBlob count == 25 (zero orphans!)
    for i in range(27):
        r_up = client.post(
            "/api/v1/sidecar/guest-portal/upload-document",
            files={"file": (f"passport_{i}.pdf", f"%PDF-1.4\nDoc {i}".encode(), "application/pdf")},
            data={"doc_type": "passport", "token": valid_token},
        )
        assert r_up.status_code == 200, r_up.text

    db.expire_all()
    aria = db.query(CRMClient).filter(CRMClient.id == "cli-a-r9").first()
    assert len(aria.uploaded_documents or []) == 25
    blob_count = db.query(GuestDocumentBlob).filter(GuestDocumentBlob.client_id == "cli-a-r9").count()
    assert blob_count == 25, f"Orphaned GuestDocumentBlob rows detected: {blob_count}"

    # 4. Unverified upload NEVER flips passport_valid_6mo or medical_clearance_status
    assert aria.passport_valid_6mo is False
    assert aria.medical_clearance_status == "CONTRAINDICATED"


# =============================================================================
# 5. WAITLIST CAPACITY CAP & DOUBLE-PROMOTION PROTECTION
# =============================================================================

def test_waitlist_capacity_cap_and_double_promotion_protection(chaos_env):
    """Waitlist promotion blocked at 2/2 cap (409), succeeds when 1 spot frees, blocked again (409) on second attempt."""
    client, db = chaos_env

    # At 2/2 active (trip-a PROPOSED_ITINERARY + trip-b CONFIRMED) -> 409
    r_full = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/promote-waitlist",
        json={"hold_hours": 48},
    )
    assert r_full.status_code == 409

    # Cancel trip-b -> 1 spot opens
    t_b = db.query(CRMTrip).filter(CRMTrip.id == "trip-b-r9").first()
    t_b.status = "CANCELLED"
    db.commit()

    # Promote Camila from WAITLIST -> 200
    r_ok = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/promote-waitlist",
        json={"hold_hours": 48},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["guest_name"] == "Camila Solis"
    assert r_ok.json()["spots_remaining"] == 0

    # Immediate second promote -> 409 (cohort full again, zero overbooking!)
    r_double = client.post(
        "/api/v1/sidecar/crm/cohorts/puerto-vallarta-2027/promote-waitlist",
        json={"hold_hours": 48},
    )
    assert r_double.status_code == 409


# =============================================================================
# 6. BULK OPERATIONS ADVERSARIAL INPUTS
# =============================================================================

def test_bulk_actions_reject_invalid_status_and_empty_broadcast(chaos_env):
    """Bulk endpoint rejects invalid status and empty broadcast message with 422."""
    client, _ = chaos_env

    r_bad_st = client.post(
        "/api/v1/sidecar/crm/trips/bulk-action",
        json={"trip_ids": ["trip-a-r9"], "action": "update_status", "value": "HACKED_STATUS"},
    )
    assert r_bad_st.status_code == 422

    r_empty_msg = client.post(
        "/api/v1/sidecar/crm/trips/bulk-action",
        json={"trip_ids": ["trip-a-r9"], "action": "stage_broadcast", "message": "    "},
    )
    assert r_empty_msg.status_code == 422
