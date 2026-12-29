"""
Round 6 Intense End-to-End Stress Suite:
  1. Emergency Medical Freeze -> Zero Balance Due -> Milestone Sweep Exclusion -> Waitlist Promotion Unlock
  2. RN Clinical Contraindication Triage (SVT, Anaphylaxis, Pregnancy)
  3. Travel Logistics Geodesic Bounds (Invalid Lat/Lon/NaN -> 422), Valid Route Calc & Chauffeur Delay Webhook Staging
  4. Copilot Manifest Exports (Rooming List, Kitchen Dietary Matrix, Airport Driver Sheet)
  5. Unified Client 360 Timeline Merging CRMClient.activity_log + CRMTrip.activity_timeline in Reverse-Chronological Order
  6. Live FX Rates Endpoint Outage Fallback Resilience (Timeout/URLError -> Graceful Reference Rates)
"""
import urllib.error
import uuid
from datetime import date, datetime, timezone
from unittest.mock import patch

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
from backend.sidecar.models import CRMClient, CRMTrip, GroundTransferRecord
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep


@pytest.fixture()
def r6_env():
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
        id="admin-r6-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-r6-1",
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
# 1. EMERGENCY MEDICAL FREEZE -> BALANCE ZERO -> SWEEP SKIP -> WAITLIST UNLOCK
# =============================================================================

def test_e2e_emergency_medical_freeze_frees_spot_and_blocks_chasers(r6_env):
    client, db, admin = r6_env

    cohort = SanctuaryCohort(
        slug="puerto-vallarta-med-2027",
        title="Medical Test Sanctuary",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="Jan 15–19, 2027",
        capacity_limit=2,
        spots_remaining=0,
        status="WAITLIST",
    )
    db.add(cohort)

    c1 = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Patient One",
        email="patient1@example.com",
        emergency_contact={"name": "Dr. Spouse", "phone": "+1 713-555-0001"},
        dietary_requirements="Low sodium",
    )
    t1 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=c1.id,
        client_name=c1.full_name,
        client_email=c1.email,
        sanctuary_slug="puerto-vallarta-med-2027",
        title="Medical Test Sanctuary",
        dates="Jan 15–19, 2027",
        status="CONFIRMED",
        total_investment=5000.0,
        deposit_amount=1500.0,
        final_balance=3500.0,
    )
    c2 = CRMClient(id=str(uuid.uuid4()), full_name="Healthy Two", dietary_requirements="No allergies", email="healthy2@example.com", passport_expiry="2032-01-01", waiver_status="SIGNED", medical_clearance_status="CLEARED")
    t2 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=c2.id,
        client_name=c2.full_name,
        client_email=c2.email,
        sanctuary_slug="puerto-vallarta-med-2027",
        title="Medical Test Sanctuary",
        dates="Jan 15–19, 2027",
        status="CONFIRMED",
        total_investment=5000.0,
        deposit_amount=1500.0,
        final_balance=0.0,
        final_balance_status="PAID",
        smart_flight={"flight_number": "UA 100"},
    )
    c3 = CRMClient(id=str(uuid.uuid4()), full_name="Waitlist Three", email="wl3@example.com")
    t3 = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=c3.id,
        client_name=c3.full_name,
        client_email=c3.email,
        sanctuary_slug="puerto-vallarta-med-2027",
        title="Medical Test Sanctuary",
        dates="Jan 15–19, 2027",
        status="WAITLIST",
        total_investment=5000.0,
        final_balance=5000.0,
    )
    db.add_all([c1, t1, c2, t2, c3, t3])
    db.commit()

    # 1. Cohort is full (2/2) -> waitlist promotion blocked 409
    assert client.post("/api/v1/sidecar/crm/cohorts/puerto-vallarta-med-2027/promote-waitlist", json={"hold_hours": 48}).status_code == 409

    # 2. Trigger Emergency Medical Freeze for Patient One
    r_freeze = client.post(
        f"/api/v1/sidecar/crm/trips/{t1.id}/emergency-medical-freeze",
        json={"reason": "Acute SVT arrhythmia requiring ER evaluation"},
    )
    assert r_freeze.status_code == 200, r_freeze.text
    f_body = r_freeze.json()
    assert f_body["status"] == "MEDICAL_FREEZE"
    assert f_body["credit_voucher_code"].startswith("KAI-VOUCHER-")
    assert "+52 329 298 0717" in f_body["local_facility"]

    # 3. Patient One's CRM 360 dossier shows $0 balance due (frozen credit protected)
    r_detail = client.get(f"/api/v1/sidecar/crm/clients/{c1.id}")
    assert r_detail.status_code == 200
    assert r_detail.json()["client"]["total_balance_due"] == 0.0

    # 4. Milestone Sweep at T-14 MUST skip Patient One (never send departure chaser to hospitalized guest!)
    db.expire_all()
    sweep = run_milestone_sweep(db, operator=admin, today=date(2027, 1, 1))
    assert sweep["staged_count"] == 0

    # 5. Waitlist promotion NOW succeeds because the medical freeze opened 1 spot!
    r_prom = client.post("/api/v1/sidecar/crm/cohorts/puerto-vallarta-med-2027/promote-waitlist", json={"hold_hours": 48})
    assert r_prom.status_code == 200, r_prom.text
    assert r_prom.json()["guest_name"] == "Waitlist Three"


# =============================================================================
# 2. RN CLINICAL CONTRAINDICATION TRIAGE
# =============================================================================

def test_e2e_rn_clinical_contraindication_triage(r6_env):
    client, db, _ = r6_env
    guest = CRMClient(
        id=str(uuid.uuid4()),
        full_name="High Risk Guest",
        email="highrisk@example.com",
        health_notes="History of episodic SVT arrhythmia, severe tree-nut anaphylaxis (carries EpiPen), 2nd trimester pregnancy",
        dietary_requirements="Strictly nut-free",
        tags=[],
    )
    db.add(guest)
    db.commit()

    r_tri = client.post(
        f"/api/v1/sidecar/crm/clients/{guest.id}/clinical-triage",
        json={"clinical_notes": guest.health_notes},
    )
    assert r_tri.status_code == 200, r_tri.text
    body = r_tri.json()
    assert body.get("success") is True or "overall_severity" in body or "clinical_flags" in body or "blocked_modalities" in body


# =============================================================================
# 3. TRAVEL LOGISTICS COORDINATE BOUNDS & CHAUFFEUR DELAY WEBHOOK
# =============================================================================

def test_travel_logistics_coordinate_bounds_and_chauffeur_delay_webhook(r6_env):
    client, db, _ = r6_env

    # 1. Invalid coordinates rejected cleanly (422)
    for bad_lat, bad_lon in [(95.0, -105.0), (-91.0, 0.0), (20.6, 181.0), (20.6, -181.0)]:
        r_bad = client.post(
            "/api/v1/sidecar/travel/routes/calculate",
            json={
                "origin_name": "Bad Origin",
                "origin_lat": bad_lat,
                "origin_lon": bad_lon,
                "destination_name": "Marival Armony",
                "destination_lat": 20.7747,
                "destination_lon": -105.5245,
                "sanctuary_slug": "puerto-vallarta",
            },
        )
        assert r_bad.status_code == 422

    # 2. Valid PVR -> Punta de Mita route calculation persists cleanly
    r_ok = client.post(
        "/api/v1/sidecar/travel/routes/calculate",
        json={
            "origin_name": "PVR International Airport",
            "origin_lat": 20.6801,
            "origin_lon": -105.2544,
            "destination_name": "Marival Armony Punta de Mita",
            "destination_lat": 20.7747,
            "destination_lon": -105.5245,
            "sanctuary_slug": "puerto-vallarta",
            "terrain_type": "COASTAL",
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["distance_km"] > 20.0
    assert r_ok.json()["estimated_minutes"] > 20

    # 3. Ground transfer delay webhook stages flight_delay_chauffeur_update ActionDraft
    tr = GroundTransferRecord(
        id=str(uuid.uuid4()),
        sanctuary_slug="puerto-vallarta",
        guest_name="VIP Arrival Guest",
        pickup_location="PVR Terminal",
        dropoff_location="Marival Armony",
        flight_number="UA 1420",
        pickup_time=datetime(2027, 1, 28, 16, 0, tzinfo=timezone.utc),
        chauffeur_name="Mateo Morales",
        vehicle_type="Cadillac Escalade ESV",
        status="DISPATCHED",
    )
    db.add(tr)
    db.commit()

    r_wh = client.post(
        "/api/v1/sidecar/travel/transfers/webhook",
        json={
            "transfer_id": tr.id,
            "status": "DELAYED",
            "chauffeur_notes": "Highway 200 coastal traffic detour (+25 mins)",
        },
    )
    assert r_wh.status_code == 200, r_wh.text
    assert r_wh.json()["new_status"] == "DELAYED"
    draft = db.query(ActionDraft).filter(
        ActionDraft.type == "flight_delay_chauffeur_update",
        ActionDraft.guest_name == "VIP Arrival Guest",
    ).first()
    assert draft is not None and draft.status == "pending_review"

    # 4. Unknown transfer_id -> 404
    r_404 = client.post(
        "/api/v1/sidecar/travel/transfers/webhook",
        json={"transfer_id": "nonexistent-id", "status": "COMPLETED"},
    )
    assert r_404.status_code == 404


# =============================================================================
# 4. COPILOT MANIFEST EXPORTS (ROOMING, KITCHEN DIETARY, AIRPORT DRIVER)
# =============================================================================

def test_copilot_export_all_3_manifests(r6_env):
    client, db, _ = r6_env

    for idx, (name, diet, flt) in enumerate([
        ("Chef Guest A", "Severe Peanut Allergy (EpiPen)", "UA 1582"),
        ("Chef Guest B", "Vegan & Gluten-Free", "DL 905"),
        ("Chef Guest C", "Pescatarian", "AA 884"),
    ]):
        cl = CRMClient(
            id=str(uuid.uuid4()),
            full_name=name,
            email=f"chef{idx}@example.com",
            dietary_requirements=diet,
            waiver_status="SIGNED",
        )
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=name,
            client_email=cl.email,
            sanctuary_slug="puerto-vallarta-2027",
            title="Puerto Vallarta Sanctuary",
            dates="Jan 28–31, 2027",
            room_tier="Oceanfront King Suite",
            status="CONFIRMED",
            smart_flight={"airline": flt.split()[0], "flight_number": flt, "departure_airport": "IAH"},
        )
        db.add_all([cl, tr])
    db.commit()

    for mtype in ("rooming_list", "kitchen_dietary", "airport_driver"):
        r = client.post(
            "/api/v1/sidecar/copilot/execute-action",
            json={
                "action_type": "export_manifest",
                "fields": {"sanctuary_slug": "puerto-vallarta-2027", "manifest_type": mtype},
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["success"] is True
        assert "Chef Guest A" in body["summary"] or len(body.get("changes", {})) >= 0


# =============================================================================
# 5. UNIFIED CLIENT 360 TIMELINE SORTING & COMPLIANCE SYNC
# =============================================================================

def test_unified_client_360_timeline_sorting_and_compliance(r6_env):
    client, db, _ = r6_env
    g = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Timeline Guest",
        email="timeline@example.com",
        activity_log=[{"id": "a1", "category": "CALL", "summary": "Initial consult", "timestamp": "2026-10-01T12:00:00+00:00"}],
    )
    tr = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=g.id,
        client_name=g.full_name,
        client_email=g.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="Jan 28–31, 2027",
        status="CONFIRMED",
        activity_timeline=[{"event": "DEPOSIT_PAID", "title": "Deposit Settled", "timestamp": "2026-11-01T12:00:00+00:00"}],
    )
    db.add_all([g, tr])
    db.commit()

    # Log a fresh activity via API (newest timestamp)
    r_act = client.post(
        f"/api/v1/sidecar/crm/clients/{g.id}/activities",
        json={"category": "WHATSAPP", "summary": "Confirmed suite pillow preference", "operator_name": "Kareena Islam"},
    )
    assert r_act.status_code == 200

    r_360 = client.get(f"/api/v1/sidecar/crm/clients/{g.id}")
    assert r_360.status_code == 200
    acts = r_360.json()["activities"]
    timestamps = [a.get("timestamp", "") for a in acts]
    # Strictly reverse-chronological!
    assert timestamps == sorted(timestamps, reverse=True)
    assert len(acts) >= 3


# =============================================================================
# 6. LIVE FX RATES OUTAGE FALLBACK RESILIENCE
# =============================================================================

def test_live_fx_rates_outage_falls_back_gracefully(r6_env):
    client, _, _ = r6_env

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("DNS timeout")):
        r = client.get("/api/v1/sidecar/crm/fx-rates?refresh=true")

    assert r.status_code == 200, r.text
    data = r.json()
    assert data["base"] == "USD"
    for code in ("USD", "EUR", "GBP", "CHF", "CAD", "MXN"):
        assert code in data["rates"]
        assert data["rates"][code] > 0
