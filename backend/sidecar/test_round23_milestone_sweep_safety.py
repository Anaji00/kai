"""
Round 23: Pre-Departure Milestone Scheduler (T-60/T-30/T-14/T-7) Resilience,
PAID_IN_FULL Chaser Prevention, Case/Alias Slug Targeting & Recipient Fallback.
"""
import os
import sys
import uuid
from datetime import date

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.database import Base
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep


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


def _seed_t30_cohort(db, slug="puerto-vallarta-2027"):
    # Start date 2027-02-15 -> T-30 reference date is 2027-01-16 (30 days prior)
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


def test_milestone_sweep_survives_corrupted_non_dict_smart_flight(db_session):
    """
    A single legacy trip with corrupted non-dict smart_flight JSON must NOT crash
    the entire daily T-60/T-30/T-14/T-7 milestone sweep.
    """
    _seed_t30_cohort(db_session)
    client = CRMClient(
        id=f"cli-ms1-{uuid.uuid4().hex[:6]}",
        full_name="Corrupt Flight Nina",
        email="nina@example.com",
        waiver_status="SIGNED",
        medical_clearance_status="CLEARED",
        passport_valid_6mo=True,
    )
    trip = CRMTrip(
        id=f"trp-ms1-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CONFIRMED",
        total_investment=5000.0,
        final_balance=0.0,
        final_balance_status="PAID_IN_FULL",
        smart_flight="LEGACY_CORRUPTED_FLIGHT_STR",
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = run_milestone_sweep(db=db_session, today=date(2027, 1, 16))
    assert res["success"] is True
    assert res["staged_count"] == 1
    assert "flight number" in res["staged_drafts"][0]["missing_items"][0]


def test_milestone_sweep_never_chases_paid_in_full_guest_for_balance(db_session):
    """
    Guests marked PAID_IN_FULL (set by Copilot record_payment) or whose payment_history
    already covers total_investment must NEVER receive a 'Remaining sanctuary balance'
    chaser even if final_balance is stale.
    """
    _seed_t30_cohort(db_session)
    client = CRMClient(
        id=f"cli-ms2-{uuid.uuid4().hex[:6]}",
        full_name="Paid Fully Priya",
        dietary_requirements="No allergies",
        email="priya@example.com",
        passport_expiry="2032-01-01",
        waiver_status="SIGNED",
        medical_clearance_status="CLEARED",
        passport_valid_6mo=True,
    )
    trip = CRMTrip(
        id=f"trp-ms2-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CONFIRMED",
        total_investment=5000.0,
        final_balance=1200.0,  # stale final_balance despite PAID_IN_FULL
        final_balance_status="PAID_IN_FULL",
        payment_history=[{"amount": 5000.0, "currency": "USD"}],
        smart_flight={"airline": "AA", "flight_number": "AA 104"},
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = run_milestone_sweep(db=db_session, today=date(2027, 1, 16))
    assert res["success"] is True
    assert res["staged_count"] == 0, (
        f"Paid-in-full guest falsely received a chaser draft: {res['staged_drafts']}"
    )


def test_milestone_sweep_matches_case_insensitive_and_alias_target_slug(db_session):
    """
    Running a targeted sweep with mixed case or partial slug ('Puerto-Vallarta' or
    'puerto-vallarta') should still match cohort 'puerto-vallarta-2027'.
    """
    _seed_t30_cohort(db_session, slug="puerto-vallarta-2027")
    client = CRMClient(
        id=f"cli-ms3-{uuid.uuid4().hex[:6]}",
        full_name="Alias Maya",
        email="maya@example.com",
        waiver_status="PENDING",
        medical_clearance_status="CLEARED",
    )
    trip = CRMTrip(
        id=f"trp-ms3-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
        total_investment=5000.0,
        final_balance=0.0,
        final_balance_status="PAID",
        smart_flight={"flight_number": "UA 500"},
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = run_milestone_sweep(db=db_session, today=date(2027, 1, 16), target_slug="Puerto-Vallarta")
    assert res["success"] is True
    assert len(res["matched_cohorts"]) == 1
    assert res["staged_count"] == 1


def test_milestone_sweep_falls_back_to_client_email_when_trip_email_blank(db_session):
    """
    If trip.client_email is blank/whitespace, the staged chaser ActionDraft must
    fall back to the linked CRMClient.email (normalized lowercase) rather than
    staging a broken draft with an empty recipient_email.
    """
    _seed_t30_cohort(db_session)
    client = CRMClient(
        id=f"cli-ms4-{uuid.uuid4().hex[:6]}",
        full_name="Fallback Farah",
        email="  Farah.VIP@Example.COM ",
        waiver_status="PENDING",
        medical_clearance_status="CLEARED",
    )
    trip = CRMTrip(
        id=f"trp-ms4-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email="   ",  # blank on trip row
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
        total_investment=5000.0,
        final_balance=0.0,
        final_balance_status="PAID",
        smart_flight={"flight_number": "DL 220"},
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = run_milestone_sweep(db=db_session, today=date(2027, 1, 16))
    assert res["success"] is True
    assert res["staged_count"] == 1
    draft = db_session.query(ActionDraft).filter(ActionDraft.target_entity_id == trip.id).first()
    assert draft is not None
    assert draft.status == "pending_review"
    assert draft.recipient_email == "farah.vip@example.com", (
        f"Expected fallback normalized email, got {draft.recipient_email!r}"
    )
