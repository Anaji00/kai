"""
Round 22: Copilot CRM Snapshot Clinical Truthfulness, Corrupted Legacy JSON Recovery
in Client/Compliance Mutations, and Trip Creation Deposit/Status Validation.
"""
import os
import sys
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.database import Base
from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.routers.copilot import get_copilot_crm_snapshot
from backend.sidecar.services.copilot_toolkit import execute_universal_action
from backend.services.auth_service import AdminPrincipal

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture()
def db_session():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def _seed_cohort(db, slug="puerto-vallarta-2027"):
    cohort = SanctuaryCohort(
        slug=slug,
        title="Puerto Vallarta 2027",
        destination="Puerto Vallarta, Mexico",
        country="Mexico",
        dates="2027-02-15 to 2027-02-22",
        capacity_limit=12,
        status="OPEN",
    )
    db.add(cohort)
    db.commit()
    return cohort


def test_crm_snapshot_never_hardcodes_cleared_clinical_status_or_fake_deposit_paid(db_session):
    """
    /copilot/crm-snapshot must report each guest's ACTUAL medical_clearance_status
    (never hardcode 'CLEARED' for a FLAGGED_FOR_RN guest!) and actual paid amount
    (0.0 when deposit is unpaid, never fake deposit_amount as paid).
    """
    _seed_cohort(db_session)
    client = CRMClient(
        id=f"cli-snap-{uuid.uuid4().hex[:6]}",
        full_name="Flagged Frida",
        email="frida@example.com",
        medical_clearance_status="FLAGGED_FOR_RN",
    )
    trip = CRMTrip(
        id=f"trp-snap-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="INQUIRY",
        total_investment=5000.0,
        deposit_amount=1500.0,
        deposit_status="PENDING_CLIENT_AUTHORIZATION",
        final_balance=5000.0,
        payment_history=[],
    )
    db_session.add_all([client, trip])
    db_session.commit()

    snap = get_copilot_crm_snapshot(sanctuary_slug="puerto-vallarta-2027", db=db_session)
    assert len(snap["trips"]) == 1
    t_row = snap["trips"][0]
    assert t_row["clinical_clearance_status"] == "FLAGGED_FOR_RN", (
        f"CLINICAL SAFETY BUG: snapshot reported {t_row['clinical_clearance_status']!r} for FLAGGED_FOR_RN guest!"
    )
    assert t_row["amount_paid"] == 0.0, (
        f"Unpaid inquiry trip reported amount_paid={t_row['amount_paid']} instead of 0.0!"
    )


def test_upsert_client_recovers_corrupted_tags_alumni_and_sanitizes_xss_email(db_session):
    """
    Updating a legacy client with corrupted string tags/alumni_cohorts must NOT explode
    strings into single characters, and must strip <script>/HTML and lowercase emails.
    """
    client = CRMClient(
        id=f"cli-cor-{uuid.uuid4().hex[:6]}",
        full_name="Legacy Lucia",
        email="lucia@example.com",
        tags="VIP_LEGACY",
        alumni_cohorts="nosara-2026",
    )
    db_session.add(client)
    db_session.commit()

    res = execute_universal_action(
        "upsert_client",
        {
            "client_id": client.id,
            "email": "  LUCIA.NEW@Example.COM ",
            "dietary_requirements": "<script>alert(1)</script>Gluten-free & <b>vegan</b>",
            "tags": ["REPEAT_GUEST"],
            "alumni_cohorts": ["puerto-vallarta-2027"],
        },
        db=db_session, admin=OPERATOR
    )
    assert res["success"] is True
    db_session.refresh(client)
    assert client.email == "lucia.new@example.com"
    assert "<script" not in (client.dietary_requirements or "").lower()
    assert "alert(1)" not in (client.dietary_requirements or "")
    assert "Gluten-free & vegan" in (client.dietary_requirements or "")
    assert "V" not in client.tags, f"Corrupted string tags exploded into chars: {client.tags}"
    assert "REPEAT_GUEST" in client.tags
    assert "n" not in client.alumni_cohorts, f"Corrupted string alumni_cohorts exploded into chars: {client.alumni_cohorts}"
    assert "puerto-vallarta-2027" in client.alumni_cohorts


def test_toggle_compliance_survives_corrupted_activity_timeline(db_session):
    """
    Toggling waiver/medical compliance on a trip whose activity_timeline is corrupted
    legacy JSON (string) must recover cleanly to a list of dicts instead of exploding chars.
    """
    _seed_cohort(db_session)
    client = CRMClient(
        id=f"cli-cmp-{uuid.uuid4().hex[:6]}",
        full_name="Compliance Clara",
        email="clara@example.com",
    )
    trip = CRMTrip(
        id=f"trp-cmp-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
        activity_timeline="CORRUPTED_TIMELINE_STRING",
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = execute_universal_action(
        "toggle_client_compliance",
        {"client_id": client.id, "trip_id": trip.id, "waiver_signed": True},
        db=db_session, admin=OPERATOR
    )
    assert res["success"] is True
    db_session.refresh(trip)
    assert isinstance(trip.activity_timeline, list)
    assert len(trip.activity_timeline) == 1, f"Corrupted activity_timeline exploded into chars: {trip.activity_timeline}"
    assert isinstance(trip.activity_timeline[0], dict)


def test_create_trip_rejects_invalid_deposit_amount_and_bogus_status(db_session):
    """
    create_trip must reject non-numeric, negative, NaN/Inf deposit_amount and
    unknown trip statuses instead of crashing or persisting invalid rows.
    """
    _seed_cohort(db_session)
    client = CRMClient(
        id=f"cli-trp-{uuid.uuid4().hex[:6]}",
        full_name="Booking Bruno",
        email="bruno@example.com",
    )
    db_session.add(client)
    db_session.commit()

    for bad_dep in ("not-a-num", -250, float("nan"), float("inf")):
        res = execute_universal_action(
            "create_trip",
            {"client_id": client.id, "total_investment": 4800, "deposit_amount": bad_dep},
            db=db_session, admin=OPERATOR
        )
        assert res["success"] is False, f"create_trip accepted bad deposit_amount={bad_dep!r}: {res}"
        assert "deposit_amount" in (res.get("error") or "").lower()

    res_status = execute_universal_action(
        "create_trip",
        {"client_id": client.id, "total_investment": 4800, "status": "BOGUS_INVENTED_STATUS"},
        db=db_session, admin=OPERATOR
    )
    assert res_status["success"] is False, f"create_trip accepted bogus status: {res_status}"
    assert "status" in (res_status.get("error") or "").lower()
