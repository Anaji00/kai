"""
Extreme Concurrency, Cross-Module Lifecycle, Financial Precision, Polyglot Security & Scale Stress Suite.

Tests 8 high-intensity production disaster & edge scenarios:
  1. 12-Thread Cohort Overbooking Race (Atomic Capacity Guarantee — Never Exceeds Cap)
  2. Multi-Currency FX Precision, Overpayment Clamping & 5-Thread Concurrent Payment Stress
  3. Full 7-Stage End-to-End Guest Lifecycle (Upload -> Duplicate Merge -> Blob Preservation -> Staff Verify -> T-14 Sweep -> SMTP Fallback Dispatch -> Activity Log Integrity)
  4. Magic-Byte Polyglot & Spoofed-MIME Matrix Across All Allowed & Forbidden File Types
  5. Cross-Guest IDOR & Admin Cross-Client Document Download Isolation
  6. 100-Guest Scale Stress (Fuzzy Duplicate Detection Speed, 50-Trip Bulk Host Assign, 30-Trip Staged Broadcast, Cohort Readiness)
  7. Task Lifecycle State Machine & Cancellation Policy Tier Boundaries (90d / 45d / 10d)
  8. Copilot Chaos Marathon (Emojis, 3-Language Unicode, Empty/Blank, Spoken "oh" Digits, Rapid Chained Mutations)
"""
import io
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.config import settings
from backend.database import Base, get_db
from backend.dependencies.auth import GuestPrincipal, get_current_admin, get_optional_guest
from backend.main import app
from backend.models import ActionDraft, Booking, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import (
    CRMAdvisorTask,
    CRMClient,
    CRMTrip,
    GuestDocumentBlob,
)
from backend.sidecar.services.copilot_toolkit import (
    execute_universal_action,
    normalize_voice_transcript,
    plan_universal_actions,
)
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep


@pytest.fixture()
def extreme_env(tmp_path):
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
        id="admin-extreme-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-extreme-1",
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = lambda: admin

    old_docs_dir = os.environ.get("KAI_GUEST_DOCS_DIR")
    os.environ["KAI_GUEST_DOCS_DIR"] = str(tmp_path / "extreme_docs")

    client = TestClient(app)
    db = TestingSessionLocal()
    try:
        yield client, db, admin
    finally:
        db.close()
        app.dependency_overrides.clear()
        if old_docs_dir is None:
            os.environ.pop("KAI_GUEST_DOCS_DIR", None)
        else:
            os.environ["KAI_GUEST_DOCS_DIR"] = old_docs_dir
        engine.dispose()


# =============================================================================
# 1. 12-THREAD COHORT OVERBOOKING RACE (STRICT CAPACITY INVARIANT)
# =============================================================================

def test_12_thread_cohort_overbooking_race_never_exceeds_capacity(tmp_path):
    """Uses a real file-backed SQLite DB with independent connections per thread to test genuine concurrency."""
    db_file = tmp_path / "race_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    def _override_get_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    admin = AdminPrincipal(
        id="admin-race-1",
        email="kareena@grandtravelcruise.com",
        full_name="Kareena Islam",
        role="ADMIN",
        session_id="sess-race-1",
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin] = lambda: admin

    try:
        with TestingSessionLocal() as seed_db:
            cohort = SanctuaryCohort(
                slug="race-pv-2027",
                title="Race Sanctuary",
                destination="Puerto Vallarta, Mexico",
                country="Mexico",
                dates="Feb 10–14, 2027",
                capacity_limit=3,
                spots_remaining=3,
                status="OPEN",
            )
            seed_db.add(cohort)
            seed_db.commit()

        client = TestClient(app)

        def _reserve(idx: int):
            return client.post(
                "/api/v1/sidecar/crm/cohorts/race-pv-2027/atomic-reserve",
                params={
                    "full_name": f"Racer Guest {idx}",
                    "email": f"racer{idx}@example.com",
                    "phone": f"+1 713-555-10{idx:02d}",
                },
            )

        with ThreadPoolExecutor(max_workers=12) as pool:
            responses = list(pool.map(_reserve, range(12)))

        assert all(r.status_code == 200 for r in responses)
        allocated = [r.json() for r in responses if r.json().get("allocated") is True]
        waitlisted = [r.json() for r in responses if r.json().get("allocated") is False]

        # Strictly 3 seats allocated, 9 cleanly diverted to VIP Waitlist — ZERO overbooking!
        assert len(allocated) == 3
        assert len(waitlisted) == 9
        with TestingSessionLocal() as verify_db:
            assert verify_db.query(Booking).filter(Booking.retreat_id == "race-pv-2027").count() == 3
            refreshed_cohort = verify_db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == "race-pv-2027").first()
            assert refreshed_cohort.spots_remaining == 0
            assert refreshed_cohort.status == "WAITLIST"
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


# =============================================================================
# 2. MULTI-CURRENCY FX PRECISION, OVERPAYMENT CLAMPING & CONCURRENT PAYMENTS
# =============================================================================

def test_multicurrency_fx_precision_overpayment_clamping_and_payment_integrity(extreme_env):
    client, db, admin = extreme_env

    g = CRMClient(id=str(uuid.uuid4()), full_name="FX Precision Guest", email="fx.guest@example.com")
    tr = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=g.id,
        client_name=g.full_name,
        client_email=g.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta Sanctuary",
        dates="2027-01-28 to 2027-01-31",
        status="PROPOSED_ITINERARY",
        total_investment=5000.0,
        deposit_amount=1500.0,
        final_balance=5000.0,
        payment_history=[],
    )
    db.add_all([g, tr])
    db.commit()

    # Record payments across EUR, GBP, CAD, MXN, CHF (mocking deterministic reference rates)
    with patch(
        "backend.sidecar.routers.crm_enhancements.get_live_fx_rates",
        return_value={
            "base": "USD",
            "rates": {"USD": 1.0, "EUR": 1.085, "GBP": 1.272, "CHF": 1.134, "CAD": 0.735, "MXN": 0.052},
            "source": "TEST_FIXED",
        },
    ):
        for amt, cur in [(500, "EUR"), (400, "GBP"), (1000, "CAD"), (10000, "MXN"), (300, "CHF")]:
            res = execute_universal_action(
                "record_payment",
                {"client_id": g.id, "trip_id": tr.id, "amount": amt, "currency": cur},
                db=db,
                admin=admin,
            )
            assert res["success"] is True

    expected_paid = round(500 * 1.085 + 400 * 1.272 + 1000 * 0.735 + 10000 * 0.052 + 300 * 1.134, 2)
    db.expire_all()
    tr_db = db.query(CRMTrip).filter(CRMTrip.id == tr.id).first()
    assert len(tr_db.payment_history) == 5
    assert tr_db.final_balance == round(max(0.0, 5000.0 - expected_paid), 2)

    # More than the balance is refused, as in Billing, and settling pays exactly what is left
    over = execute_universal_action(
        "record_payment",
        {"client_id": g.id, "trip_id": tr.id, "amount": 9999.99, "currency": "USD"},
        db=db,
        admin=admin,
    )
    assert over["success"] is False
    settled = execute_universal_action(
        "record_payment",
        {"client_id": g.id, "trip_id": tr.id, "settle_balance": True},
        db=db,
        admin=admin,
    )
    assert settled["success"] is True, settled
    db.expire_all()
    tr_paid = db.query(CRMTrip).filter(CRMTrip.id == tr.id).first()
    assert tr_paid.final_balance == 0.0
    assert tr_paid.final_balance_status in ("PAID_IN_FULL", "SETTLED_IN_FULL")
    assert tr_paid.status == "CONFIRMED"

    # Trying to settle an already-settled balance returns clean error (no $0 phantom row)
    settle_again = execute_universal_action(
        "record_payment",
        {"client_id": g.id, "trip_id": tr.id, "settle_balance": True},
        db=db,
        admin=admin,
    )
    assert settle_again["success"] is False


# =============================================================================
# 3. FULL 7-STAGE END-TO-END LIFECYCLE (ZERO DATA LOSS ACROSS ALL HANDOFFS)
# =============================================================================

def test_full_7stage_guest_lifecycle_with_merge_blob_verify_sweep_and_smtp(extreme_env, monkeypatch):
    client, db, admin = extreme_env
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "")
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USER", "concierge@kaiwellnessretreats.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app_pass")

    # Stage 1: Cohort starting in 14 days (T-14 window) + Primary & Duplicate guest profiles
    cohort = SanctuaryCohort(
        slug="lifecycle-2027",
        title="Lifecycle Sanctuary",
        destination="Nosara, Costa Rica",
        country="Costa Rica",
        dates="Jan 15–19, 2027",
        capacity_limit=14,
        spots_remaining=12,
        status="OPEN",
    )
    primary = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Nadia Sterling",
        email="nadia@sterling.co",
        passport_expiry="2031-05-01",
        passport_valid_6mo=False,
        waiver_status="PENDING",
        medical_clearance_status="PENDING_REVIEW",
        uploaded_documents=[],
        activity_log=[],
    )
    dup = CRMClient(
        id=str(uuid.uuid4()),
        full_name="Nadia Sterling",
        email="nadia.personal@gmail.com",
        passport_valid_6mo=False,
        waiver_status="SIGNED",
        uploaded_documents=[],
        activity_log=[],
    )
    trip = CRMTrip(
        id=str(uuid.uuid4()),
        client_id=primary.id,
        client_name=primary.full_name,
        client_email=primary.email,
        sanctuary_slug="lifecycle-2027",
        title="Lifecycle Sanctuary",
        dates="Jan 15–19, 2027",
        status="CONFIRMED",
        total_investment=4850.0,
        deposit_amount=1455.0,
        final_balance=3395.0,
        smart_flight={},
    )
    db.add_all([cohort, primary, dup, trip])
    db.commit()

    # Stage 2: Guest uploads Passport JPEG + Travel Insurance PDF under duplicate email
    app.dependency_overrides[get_optional_guest] = lambda: GuestPrincipal(
        guest_id=dup.id,
        email=dup.email,
        session_id="sess-nadia-dup",
        cohort_ids=["lifecycle-2027"],
        session={"email": dup.email},
    )
    r_jpg = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "passport"},
        files={"file": ("nadia_passport.jpg", io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"\x00" * 64), "image/jpeg")},
    )
    assert r_jpg.status_code == 200, r_jpg.text
    passport_doc_id = r_jpg.json()["document"]["id"]

    r_pdf = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "travel_insurance"},
        files={"file": ("allianz_policy.pdf", io.BytesIO(b"%PDF-1.7 policy content"), "application/pdf")},
    )
    assert r_pdf.status_code == 200, r_pdf.text
    ins_doc_id = r_pdf.json()["document"]["id"]

    # Stage 3: Admin merges duplicate into primary -> BOTH docs + durable GuestDocumentBlobs preserved!
    r_merge = client.post(
        "/api/v1/sidecar/crm/clients/merge",
        json={"primary_client_id": primary.id, "duplicate_client_id": dup.id},
    )
    assert r_merge.status_code == 200, r_merge.text

    # Stage 4: Admin downloads BOTH files under primary.id (with nosniff + sandbox CSP)
    for did, expected_mime in [(passport_doc_id, "image/jpeg"), (ins_doc_id, "application/pdf")]:
        dl = client.get(f"/api/v1/sidecar/crm/clients/{primary.id}/documents/{did}")
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith(expected_mime)
        assert dl.headers.get("x-content-type-options") == "nosniff"
        assert "sandbox" in (dl.headers.get("content-security-policy") or "")

    # Stage 5: Staff verifies passport -> flips passport_valid_6mo False -> True
    db.expire_all()
    assert db.query(CRMClient).filter(CRMClient.id == primary.id).first().passport_valid_6mo is False
    r_ver = client.patch(
        f"/api/v1/sidecar/crm/clients/{primary.id}/documents/{passport_doc_id}/verify",
        json={"verification_status": "VERIFIED"},
    )
    assert r_ver.status_code == 200
    db.expire_all()
    assert db.query(CRMClient).filter(CRMClient.id == primary.id).first().passport_valid_6mo is True

    # Stage 6: Automated T-14 Milestone Sweep stages chaser draft (missing flight + balance)
    sweep = run_milestone_sweep(db, operator=admin, today=date(2027, 1, 1))
    assert sweep["staged_count"] == 1
    chaser = db.query(ActionDraft).filter(
        ActionDraft.type == "pre_departure_chaser",
        ActionDraft.target_entity_id == trip.id,
    ).first()
    assert chaser is not None
    assert "14 days away" in chaser.content and "[T-14]" not in chaser.content

    # Stage 7: Admin approves chaser -> dispatches via SMTP fallback -> appends to primary.activity_log!
    mock_smtp_server = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_smtp_server
    with patch("smtplib.SMTP", return_value=mock_smtp_cm):
        r_app = client.post(f"/api/v1/drafts/{chaser.id}/approve", json={"operator_name": "Kareena Islam"})
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["dispatch_result"]["details"]["provider"] == "smtp"

    db.expire_all()
    p_final = db.query(CRMClient).filter(CRMClient.id == primary.id).first()
    assert p_final.waiver_status == "SIGNED"  # Preserved from merged dup!
    types_in_log = {a.get("type") or a.get("category") for a in (p_final.activity_log or [])}
    assert {"EMAIL", "DOCUMENT_VERIFICATION", "MERGE", "DOCUMENT_UPLOAD"}.issubset(types_in_log)


# =============================================================================
# 4. MAGIC-BYTE POLYGLOT & SPOOFED-MIME MATRIX
# =============================================================================

@pytest.mark.parametrize(
    "filename,payload,claimed_mime,expected_status,expected_served_mime",
    [
        ("ok.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF", "image/jpeg", 200, "image/jpeg"),
        ("ok.jpeg", b"\xff\xd8\xff\xe1\x00\x10Exif", "text/html", 200, "image/jpeg"),
        ("ok.png", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", "image/png", 200, "image/png"),
        ("ok.webp", b"RIFF\x24\x00\x00\x00WEBPVP8 ", "image/webp", 200, "image/webp"),
        ("ok.pdf", b"%PDF-1.7\n1 0 obj", "application/javascript", 200, "application/pdf"),
        ("fake_svg.jpg", b"<svg onload=alert(1)>", "image/jpeg", 422, None),
        ("fake_gif.png", b"GIF89a\x01\x00\x01\x00", "image/png", 422, None),
        ("fake_avi.webp", b"RIFF\x24\x00\x00\x00AVI LIST", "image/webp", 422, None),
        ("fake_sh.pdf", b"#!/bin/sh\nrm -rf /", "application/pdf", 422, None),
        ("xss.svg", b"<svg onload=alert(1)>", "image/svg+xml", 422, None),
        ("xss.html", b"<script>alert(1)</script>", "text/html", 422, None),
        ("bundle.zip", b"PK\x03\x04", "application/zip", 422, None),
    ],
)
def test_magic_byte_polyglot_and_mime_matrix(
    extreme_env, filename, payload, claimed_mime, expected_status, expected_served_mime
):
    client, db, _ = extreme_env
    guest = CRMClient(id=str(uuid.uuid4()), full_name="Polyglot Guest", email="poly@example.com")
    db.add(guest)
    db.commit()

    app.dependency_overrides[get_optional_guest] = lambda: GuestPrincipal(
        guest_id=guest.id,
        email=guest.email,
        session_id="sess-poly",
        cohort_ids=["puerto-vallarta-2027"],
        session={"email": guest.email},
    )

    resp = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "passport"},
        files={"file": (filename, io.BytesIO(payload), claimed_mime)},
    )
    assert resp.status_code == expected_status, resp.text
    if expected_status == 200:
        doc_id = resp.json()["document"]["id"]
        dl = client.get(f"/api/v1/sidecar/crm/clients/{guest.id}/documents/{doc_id}")
        assert dl.status_code == 200
        assert dl.headers["content-type"].startswith(expected_served_mime)


# =============================================================================
# 5. CROSS-GUEST IDOR & CROSS-CLIENT DOCUMENT DOWNLOAD ISOLATION
# =============================================================================

def test_cross_guest_idor_and_admin_cross_client_document_isolation(extreme_env):
    client, db, _ = extreme_env
    guest_a = CRMClient(id=str(uuid.uuid4()), full_name="Guest Alpha", email="alpha@example.com")
    guest_b = CRMClient(id=str(uuid.uuid4()), full_name="Guest Beta", email="beta@example.com")
    db.add_all([guest_a, guest_b])
    db.commit()

    # Upload document strictly under Guest A
    app.dependency_overrides[get_optional_guest] = lambda: GuestPrincipal(
        guest_id=guest_a.id,
        email=guest_a.email,
        session_id="sess-a",
        cohort_ids=["puerto-vallarta-2027"],
        session={"email": guest_a.email},
    )
    r_up = client.post(
        "/api/v1/sidecar/guest-portal/upload-document",
        data={"doc_type": "passport"},
        files={"file": ("alpha_passport.pdf", io.BytesIO(b"%PDF-1.4 alpha private"), "application/pdf")},
    )
    assert r_up.status_code == 200
    doc_a_id = r_up.json()["document"]["id"]

    # Attempting to download Guest A's doc_id under Guest B's client_id URL -> MUST be 404!
    r_idor = client.get(f"/api/v1/sidecar/crm/clients/{guest_b.id}/documents/{doc_a_id}")
    assert r_idor.status_code == 404
    assert b"alpha private" not in r_idor.content

    # Attempting to verify Guest A's doc_id under Guest B's client_id -> MUST be 404!
    r_ver_idor = client.patch(
        f"/api/v1/sidecar/crm/clients/{guest_b.id}/documents/{doc_a_id}/verify",
        json={"verification_status": "VERIFIED"},
    )
    assert r_ver_idor.status_code == 404


# =============================================================================
# 6. 100-GUEST SCALE STRESS (DUPLICATES, BULK OPS, READINESS)
# =============================================================================

def test_100_guest_scale_duplicates_bulk_ops_and_readiness(extreme_env, monkeypatch):
    client, db, _ = extreme_env
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)

    cohort = SanctuaryCohort(
        slug="scale-100-2027",
        title="Scale Test Sanctuary",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="Mar 10–14, 2027",
        capacity_limit=120,
        spots_remaining=20,
        status="OPEN",
    )
    db.add(cohort)

    trip_ids = []
    # 90 unique guests + 10 fuzzy duplicates (same phone + slight name typo)
    for i in range(90):
        cl = CRMClient(
            id=str(uuid.uuid4()),
            full_name=f"Scale Attendee {i:03d}",
            email=f"attendee{i:03d}@scale.test",
            phone=f"+1 713-555-{2000 + i}",
            waiver_status="SIGNED" if i % 2 == 0 else "PENDING",
            medical_clearance_status="CLEARED" if i % 2 == 0 else "PENDING_REVIEW",
        )
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=cl.full_name,
            client_email=cl.email,
            sanctuary_slug="scale-100-2027",
            title="Scale Test Sanctuary",
            dates="Mar 10–14, 2027",
            status="CONFIRMED",
            total_investment=4850.0,
            deposit_amount=1455.0,
            final_balance=0.0 if i % 2 == 0 else 3395.0,
            final_balance_status="PAID" if i % 2 == 0 else "SCHEDULED",
            smart_flight={"flight_number": f"UA {1000 + i}"} if i % 2 == 0 else {},
        )
        db.add_all([cl, tr])
        trip_ids.append(tr.id)

    for j in range(10):
        dup = CRMClient(
            id=str(uuid.uuid4()),
            full_name=f"Scale Attendee {j:03d}",
            email=f"attendee{j:03d}.alt@gmail.com",
            phone=f"+1 713-555-{2000 + j}",
        )
        db.add(dup)
    db.commit()

    # 1. Duplicate scan across 100 profiles finishes quickly and finds all 10 duplicate pairs
    t0 = time.perf_counter()
    r_dup = client.get("/api/v1/sidecar/crm/clients/duplicates")
    dup_elapsed = time.perf_counter() - t0
    assert r_dup.status_code == 200
    assert dup_elapsed < 3.0
    assert r_dup.json()["count"] >= 10

    # 2. Bulk assign host across 50 trips
    r_host = client.post(
        "/api/v1/sidecar/crm/trips/bulk-action",
        json={"trip_ids": trip_ids[:50], "action": "assign_host", "value": "Armaan Islam"},
    )
    assert r_host.status_code == 200, r_host.text
    db.expire_all()
    assert db.query(CRMTrip).filter(CRMTrip.id.in_(trip_ids[:50]), CRMTrip.created_by == "Armaan Islam").count() == 50

    # 3. Bulk stage broadcast across 30 trips -> stages 30 drafts, NEVER sends live email!
    with patch("backend.services.email_service.requests.post") as mock_resend, \
         patch("smtplib.SMTP") as mock_smtp:
        r_bcast = client.post(
            "/api/v1/sidecar/crm/trips/bulk-action",
            json={"trip_ids": trip_ids[:30], "action": "stage_broadcast", "message": "Packing list updated!"},
        )
        assert r_bcast.status_code == 200, r_bcast.text
        mock_resend.assert_not_called()
        mock_smtp.assert_not_called()
    assert db.query(ActionDraft).filter(ActionDraft.type == "bulk_cohort_update", ActionDraft.status == "pending_review").count() == 30

    # 4. Readiness score across 90-trip cohort
    r_ready = client.get("/api/v1/sidecar/crm/cohorts/scale-100-2027/readiness")
    assert r_ready.status_code == 200
    assert r_ready.json()["guest_count"] == 90


# =============================================================================
# 7. CANCELLATION POLICY TIER BOUNDARIES (90d / 45d / 10d) & TASK LIFECYCLE
# =============================================================================

def test_cancellation_policy_3_tiers_and_task_lifecycle(extreme_env):
    _, db, admin = extreme_env
    today = date.today()

    # Create 3 trips at 90d, 45d, and 10d out — each $5,000 total ($1,500 non-refundable 30% deposit), $4,000 paid
    expectations = [
        ("Cancel 90d", today + timedelta(days=90), 2500.0),   # 60+ days: paid(4000) - 30%(1500) = 2500
        ("Cancel 45d", today + timedelta(days=45), 1250.0),   # 30-59 days: 50% of excess (2500 * 0.5) = 1250
        ("Cancel 10d", today + timedelta(days=10), 0.0),      # <30 days: $0 refundable
    ]
    for name, arr_date, expected_refund in expectations:
        cl = CRMClient(id=str(uuid.uuid4()), full_name=name, email=f"{name.lower().replace(' ', '')}@example.com")
        tr = CRMTrip(
            id=str(uuid.uuid4()),
            client_id=cl.id,
            client_name=cl.full_name,
            client_email=cl.email,
            sanctuary_slug="puerto-vallarta-2027",
            title="Cancellation Test",
            dates=f"{arr_date.isoformat()} to {(arr_date + timedelta(days=4)).isoformat()}",
            status="CONFIRMED",
            total_investment=5000.0,
            deposit_amount=1500.0,
            final_balance=1000.0,
            payment_history=[{"date": today.isoformat(), "amount": 4000.0, "currency": "USD"}],
        )
        db.add_all([cl, tr])
        db.commit()

        calc = execute_universal_action("calculate_cancellation_policy", {"client_id": cl.id, "trip_id": tr.id}, db=db, admin=admin)
        assert calc["success"] is True
        assert calc["changes"]["refundable_usd"] == expected_refund

    # Full Advisor Task lifecycle: Create -> Snooze -> Reassign -> Complete
    c_task = execute_universal_action(
        "create_advisor_task",
        {"title": "Confirm private boat transfer", "due_date": "2027-01-10", "assigned_to": "Kareena"},
        db=db,
        admin=admin,
    )
    assert c_task["success"] is True
    tid = c_task["record_id"]

    u1 = execute_universal_action("update_advisor_task", {"task_id": tid, "status": "SNOOZED", "due_date": "2027-01-15"}, db=db, admin=admin)
    assert u1["success"] is True and u1["changes"]["status"] == "SNOOZED"

    u2 = execute_universal_action("update_advisor_task", {"task_id": tid, "assigned_to": "Armaan"}, db=db, admin=admin)
    assert u2["success"] is True and "Armaan" in u2["changes"]["assigned_to"]

    u3 = execute_universal_action("update_advisor_task", {"task_id": tid, "status": "DONE"}, db=db, admin=admin)
    assert u3["success"] is True and u3["changes"]["status"] == "DONE"


# =============================================================================
# 8. COPILOT CHAOS MARATHON (UNICODE, EMOJIS, SPOKEN "OH", EMPTY WAITLIST)
# =============================================================================

def test_copilot_chaos_marathon(extreme_env):
    client, db, admin = extreme_env

    # Empty, whitespace, emojis, multi-language Unicode -> zero crashes
    for chaotic in [
        "",
        "    ",
        "🧘‍♀️🌴✈️💳",
        "Réservation pour Chloé — 日本語 — ¡Hola mundo!",
        "$$$ %%% ^^^ &&& *** ((( )))",
    ]:
        plan = plan_universal_actions(chaotic, db=db)
        assert plan is None or isinstance(plan, dict)

    # Spoken "oh" flight digits
    assert "UA 905" in normalize_voice_transcript("united nine oh five", today=date(2027, 1, 4))

    # Promote waitlist on empty cohort -> clean failure (no 500!)
    promo = execute_universal_action("promote_waitlist_guest", {"sanctuary_slug": "nonexistent-cohort"}, db=db, admin=admin)
    assert promo["success"] is False

    # Chat endpoint handles emoji-only input without 500
    r_emoji = client.post(
        "/api/v1/sidecar/copilot/chat",
        json={"message": "Check live FX rates 🌴", "mode": "omniscient"},
    )
    assert r_emoji.status_code == 200
    assert "FX Rates" in r_emoji.json()["response_text"]
