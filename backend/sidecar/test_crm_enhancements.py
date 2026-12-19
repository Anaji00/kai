"""
End-to-end verification tests for all 8 KAI Travel CRM enhancements:
1. Dynamic Retreat Cohorts (GET/POST/PATCH /crm/cohorts)
2. Pre-Departure Readiness Score & 1-Click Chaser Batches (T-60/T-30/T-14/T-7)
3. Guest Self-Service Check-In & E-Waiver (/guest-portal/self-service-checkin)
4. Grand Travel & Cruise Commission & Supplier Cutoff Ledger (/crm/commissions)
5. Waitlist Auto-Promotion & Solo Roommate Matcher
6. Advisor Follow-Up Tasks & Bulk Attendee Operations
7. Fuzzy Duplicate Guest Detection & 1-Click Atomic Merge
8. Staff Audit Trail, Live/Fallback FX Rates, and Production Seeder Gate
"""

import os
import sys
from pathlib import Path
from datetime import datetime, timedelta, timezone

_repo_root = Path(__file__).resolve().parent.parent.parent
if str(_repo_root) not in sys.path:
    sys.path.insert(0, str(_repo_root))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.database import Base, get_db
from backend.dependencies.auth import get_current_admin, get_optional_guest
from backend.main import app
from backend.models import ActionDraft, AuditEvent, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import (
    CRMAdvisorTask,
    CRMClient,
    CRMCommissionEntry,
    CRMTrip,
)


def _setup_test_client():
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
            id="op_kareena_test",
            email="kareena@grandtravelcruise.com",
            full_name="Kareena Islam, BSN, RN",
            role="ADMIN",
            session_id="sess_test_1",
        )

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_admin] = override_admin
    return TestClient(app), TestingSessionLocal


def test_all_8_crm_enhancements():
    client, SessionLocal = _setup_test_client()
    try:
        # 1. Dynamic Retreat Cohorts (Create, List, Update)
        resp = client.post(
            "/api/v1/sidecar/crm/cohorts",
            json={
                "slug": "cabo-autumn-2027",
                "title": "KAI Los Cabos Autumn Reset",
                "destination": "Los Cabos, BCS",
                "country": "Mexico",
                "resort_name": "Chileno Bay Sanctuary",
                "gateway_airport": "SJD",
                "dates": "Nov 11–14, 2027",
                "year": 2027,
                "season": "Autumn",
                "capacity_limit": 2,
                "investment_starting": "$2,650",
                "supplier_deposit_cutoff": "2027-06-15",
                "rooming_list_cutoff": "2027-09-15",
            },
        )
        assert resp.status_code == 200, resp.text
        created_cohort = resp.json()["cohort"]
        assert created_cohort["slug"] == "cabo-autumn-2027"
        assert created_cohort["capacity_limit"] == 2

        list_resp = client.get("/api/v1/sidecar/crm/cohorts")
        assert list_resp.status_code == 200
        assert any(c["slug"] == "cabo-autumn-2027" for c in list_resp.json())

        patch_resp = client.patch(
            "/api/v1/sidecar/crm/cohorts/cabo-autumn-2027",
            json={"attrition_cutoff": "2027-08-15", "capacity_limit": 3},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["cohort"]["capacity_limit"] == 3

        # Seed 3 guests + trips (2 confirmed solo seekers + 1 waitlisted)
        g1 = client.post(
            "/api/v1/sidecar/crm/clients",
            json={
                "full_name": "Maya Lin",
                "email": "maya.lin@example.com",
                "phone": "+1 713-555-0101",
                "seeking_roommate": True,
                "roommate_preferences": "Early riser, quiet mornings",
                "referred_by": "Sarah Jenkins (Riviera Maya Alumni)",
                "alumni_cohorts": ["riviera-maya"],
            },
        ).json()
        g2 = client.post(
            "/api/v1/sidecar/crm/clients",
            json={
                "full_name": "Elena Cruz",
                "email": "elena.cruz@example.com",
                "phone": "+1 713-555-0102",
                "seeking_roommate": True,
                "roommate_preferences": "Two queen beds",
            },
        ).json()
        g3 = client.post(
            "/api/v1/sidecar/crm/clients",
            json={
                "full_name": "Priya Patel",
                "email": "priya.patel@example.com",
                "phone": "+1 713-555-0103",
            },
        ).json()

        t1 = client.post(
            "/api/v1/sidecar/crm/trips",
            json={
                "client_id": g1["id"],
                "sanctuary_slug": "cabo-autumn-2027",
                "dates": "Nov 11–14, 2027",
                "room_tier": "Oceanfront Suite",
                "total_investment": 3000.0,
                "deposit_amount": 900.0,
                "deposit_paid": True,
            },
        ).json()
        t2 = client.post(
            "/api/v1/sidecar/crm/trips",
            json={
                "client_id": g2["id"],
                "sanctuary_slug": "cabo-autumn-2027",
                "dates": "Nov 11–14, 2027",
                "room_tier": "Oceanfront Suite",
                "total_investment": 3000.0,
                "deposit_amount": 900.0,
                "deposit_paid": True,
            },
        ).json()
        t3 = client.post(
            "/api/v1/sidecar/crm/trips",
            json={
                "client_id": g3["id"],
                "sanctuary_slug": "cabo-autumn-2027",
                "dates": "Nov 11–14, 2027",
                "room_tier": "Oceanfront Suite",
                "total_investment": 2650.0,
                "deposit_amount": 795.0,
                "deposit_paid": False,
            },
        ).json()
        # Move t3 onto WAITLIST
        wl_set = client.patch(
            f"/api/v1/sidecar/crm/trips/{t3['id']}/itinerary",
            json={"status": "WAITLIST"},
        )
        assert wl_set.status_code == 200

        # 2. Readiness Score & 1-Click Chaser Batch
        trips_list = client.get("/api/v1/sidecar/crm/trips?sanctuary=cabo-autumn-2027").json()
        assert len(trips_list) == 3
        assert all("readiness_score" in row and "missing_items" in row for row in trips_list)

        chaser_resp = client.post(
            "/api/v1/sidecar/crm/cohorts/cabo-autumn-2027/chaser-batch",
            json={"milestone": "T-30"},
        )
        assert chaser_resp.status_code == 200, chaser_resp.text
        chaser_data = chaser_resp.json()
        assert chaser_data["staged_count"] == 2  # Maya & Elena (waitlisted Priya excluded)

        # 3. Guest Self-Service Check-In & E-Waiver Sync -> CRM
        from backend.dependencies.auth import GuestPrincipal
        app.dependency_overrides[get_optional_guest] = lambda: GuestPrincipal(
            guest_id=g1["id"],
            email="maya.lin@example.com",
            session_id="gs_1",
            cohort_ids=["cabo-autumn-2027"],
            session={
                "id": "gs_1",
                "client_name": "Maya Lin",
                "email": "maya.lin@example.com",
                "sanctuary_slug": "cabo-autumn-2027",
                "room_tier": "Oceanfront Suite",
            },
        )
        checkin_resp = client.post(
            "/api/v1/sidecar/guest-portal/self-service-checkin",
            json={
                "flight_number": "UA 1420",
                "airline": "United",
                "departure_airport": "IAH",
                "arrival_time": "1:45 PM",
                "passport_expiry": "2030-05-15",
                "passport_issuing_country": "United States",
                "emergency_contact_name": "Daniel Lin",
                "emergency_contact_phone": "+1 713-555-9999",
                "emergency_contact_relation": "Brother",
                "dietary_requirements": "Gluten-Free",
                "allergies": "Tree Nuts",
                "e_signature_waiver": "Maya Lin",
                "waiver_agreed": True,
                "seeking_roommate": True,
            },
        )
        assert checkin_resp.status_code == 200, checkin_resp.text
        assert checkin_resp.json()["waiver_status"] == "SIGNED"
        assert checkin_resp.json()["passport_valid_6mo"] is True

        # Verify /crm/clients/{id} now reflects Maya's self-service check-in
        maya_detail = client.get(f"/api/v1/sidecar/crm/clients/{g1['id']}").json()
        assert maya_detail["client"]["waiver_status"] == "SIGNED"
        assert "Gluten-Free" in (maya_detail["client"]["dietary_requirements"] or "")
        assert maya_detail["client"]["emergency_contact"]["name"] == "Daniel Lin"

        # 4. Grand Travel Commission & Supplier Cutoff Ledger
        comm_create = client.post(
            "/api/v1/sidecar/crm/commissions",
            json={
                "trip_id": t1["id"],
                "sanctuary_slug": "cabo-autumn-2027",
                "client_name": "Maya Lin",
                "vax_reservation_number": "VAX-99102844",
                "supplier_name": "ALGV / Chileno Bay",
                "gross_booking_amount": 3000.0,
                "commission_rate_pct": 14.5,
                "host_advisor": "Kareena Islam",
                "advisor_split_pct": 90.0,
                "supplier_deposit_due": "2027-06-15",
                "rooming_list_due": "2027-09-15",
            },
        )
        assert comm_create.status_code == 200, comm_create.text
        comm_id = comm_create.json()["entry"]["id"]
        assert comm_create.json()["entry"]["expected_commission"] == 435.0

        comm_paid = client.patch(
            f"/api/v1/sidecar/crm/commissions/{comm_id}",
            json={"status": "PAID"},
        )
        assert comm_paid.status_code == 200
        assert comm_paid.json()["entry"]["received_commission"] == 435.0

        # 5. Waitlist Auto-Promotion & Solo Roommate Matcher
        promo_resp = client.post(
            "/api/v1/sidecar/crm/cohorts/cabo-autumn-2027/promote-waitlist",
            json={"hold_hours": 48},
        )
        assert promo_resp.status_code == 200, promo_resp.text
        assert promo_resp.json()["guest_name"] == "Priya Patel"
        assert promo_resp.json()["spots_remaining"] == 0

        rm_list = client.get("/api/v1/sidecar/crm/cohorts/cabo-autumn-2027/roommate-matches").json()
        assert len(rm_list["suggested_pairs"]) == 1

        pair_resp = client.post(
            "/api/v1/sidecar/crm/cohorts/cabo-autumn-2027/pair-roommates",
            json={
                "primary_trip_id": t1["id"],
                "secondary_trip_id": t2["id"],
                "shared_room_tier": "Shared Double-Occupancy Oceanfront Suite",
                "split_folio_evenly": True,
            },
        )
        assert pair_resp.status_code == 200, pair_resp.text
        assert pair_resp.json()["paired"] == ["Maya Lin", "Elena Cruz"]

        # 6. Advisor Follow-Up Tasks & Bulk Attendee Operations
        task_create = client.post(
            "/api/v1/sidecar/crm/tasks",
            json={
                "client_id": g1["id"],
                "client_name": "Maya Lin",
                "title": "Confirm airport SUV child-seat request",
                "due_date": "2026-11-20",
                "priority": "HIGH",
                "assigned_to": "Armaan Islam",
            },
        )
        assert task_create.status_code == 200, task_create.text
        task_id = task_create.json()["task"]["id"]
        assert task_create.json()["task"]["is_overdue"] is True

        task_done = client.patch(f"/api/v1/sidecar/crm/tasks/{task_id}", json={"status": "DONE"})
        assert task_done.status_code == 200
        assert task_done.json()["task"]["status"] == "DONE"

        bulk_resp = client.post(
            "/api/v1/sidecar/crm/trips/bulk-action",
            json={
                "trip_ids": [t1["id"], t2["id"]],
                "action": "assign_host",
                "value": "Armaan Islam",
            },
        )
        assert bulk_resp.status_code == 200, bulk_resp.text
        assert bulk_resp.json()["affected_count"] == 2

        bulk_msg = client.post(
            "/api/v1/sidecar/crm/trips/bulk-action",
            json={
                "trip_ids": [t1["id"], t2["id"]],
                "action": "stage_broadcast",
                "message": "Packing list and sunset dinner dress code are now live!",
            },
        )
        assert bulk_msg.status_code == 200
        assert len(bulk_msg.json()["staged_draft_ids"]) == 2

        # 7. Duplicate Guest Detection & 1-Click Atomic Merge
        g1_dup = client.post(
            "/api/v1/sidecar/crm/clients",
            json={
                "full_name": "Maya Lin",
                "email": "maya.lin.work@clinic.org",
                "phone": "7135550101",
                "notes": "Booked corporate flight separately",
            },
        ).json()
        dups = client.get("/api/v1/sidecar/crm/clients/duplicates").json()
        assert dups["count"] >= 1
        assert any(
            {p["primary"]["id"], p["duplicate"]["id"]} == {g1["id"], g1_dup["id"]}
            for p in dups["pairs"]
        )

        merge_resp = client.post(
            "/api/v1/sidecar/crm/clients/merge",
            json={"primary_client_id": g1["id"], "duplicate_client_id": g1_dup["id"]},
        )
        assert merge_resp.status_code == 200, merge_resp.text
        merged_detail = client.get(f"/api/v1/sidecar/crm/clients/{g1['id']}").json()
        assert "corporate flight" in (merged_detail["client"]["notes"] or "")
        assert client.get(f"/api/v1/sidecar/crm/clients/{g1_dup['id']}").status_code == 404

        # 8. Staff Audit Log & Timestamped FX Rates
        audit_rows = client.get("/api/v1/sidecar/crm/audit-log?limit=50").json()
        actions = {r["action"] for r in audit_rows}
        assert "CREATE_COHORT" in actions
        assert "STAGE_CHASER_BATCH" in actions
        assert "CREATE_COMMISSION" in actions
        assert "PROMOTE_WAITLIST" in actions
        assert "PAIR_ROOMMATES" in actions
        assert "CREATE_TASK" in actions
        assert "MERGE_CLIENTS" in actions

        fx = client.get("/api/v1/sidecar/crm/fx-rates").json()
        assert fx["base"] == "USD"
        assert fx["rates"]["USD"] == 1.0
        assert "updated_at" in fx
    finally:
        app.dependency_overrides.clear()


if __name__ == "__main__":
    test_all_8_crm_enhancements()
    print("ALL 8 CRM ENHANCEMENTS PASSED!")
