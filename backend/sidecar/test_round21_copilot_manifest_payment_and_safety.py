"""
Round 21: Copilot Manifest Safety, Clinical Freeze Protection on Payment,
Draft Header-Injection/XSS Sanitization & Numeric Parameter Guards.
"""
import os
import sys
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from backend.database import Base
from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.copilot_toolkit import execute_universal_action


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


@pytest.fixture()
def admin():
    return AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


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


def test_export_manifest_excludes_cancelled_and_survives_corrupted_smart_flight(db_session, admin):
    """
    Kitchen dietary sheets, airport driver lists, and resort rooming lists must:
    1) Exclude CANCELLED and MEDICAL_FREEZE guests so chefs/drivers don't prepare for no-shows.
    2) Never crash with AttributeError if a legacy trip has corrupted non-dict smart_flight JSON.
    """
    _seed_cohort(db_session)

    c_active = CRMClient(
        id=f"cli-act-{uuid.uuid4().hex[:6]}",
        full_name="Active Alicia",
        email="alicia@guest-inbox.com",
        dietary_requirements="Vegan, gluten-free",
    )
    c_corrupt = CRMClient(
        id=f"cli-cor-{uuid.uuid4().hex[:6]}",
        full_name="Corrupt Flight Carlos",
        email="carlos@guest-inbox.com",
        dietary_requirements="Pescatarian",
    )
    c_cancelled = CRMClient(
        id=f"cli-can-{uuid.uuid4().hex[:6]}",
        full_name="Cancelled Carl",
        email="carl@guest-inbox.com",
        dietary_requirements="Severe peanut allergy",
    )
    c_frozen = CRMClient(
        id=f"cli-frz-{uuid.uuid4().hex[:6]}",
        full_name="Frozen Fiona",
        email="fiona@guest-inbox.com",
        dietary_requirements="Dairy-free",
    )
    db_session.add_all([c_active, c_corrupt, c_cancelled, c_frozen])

    t_active = CRMTrip(
        id=f"trp-act-{uuid.uuid4().hex[:6]}",
        client_id=c_active.id,
        client_name=c_active.full_name,
        client_email=c_active.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CONFIRMED",
        smart_flight={"airline": "AA", "flight_number": "AA 104", "arrival_time": "14:30"},
    )
    t_corrupt = CRMTrip(
        id=f"trp-cor-{uuid.uuid4().hex[:6]}",
        client_id=c_corrupt.id,
        client_name=c_corrupt.full_name,
        client_email=c_corrupt.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Garden Botanical Suite",
        status="DEPOSIT_PAID",
        smart_flight="LEGACY_CORRUPTED_STRING",  # non-dict legacy garbage!
    )
    t_cancelled = CRMTrip(
        id=f"trp-can-{uuid.uuid4().hex[:6]}",
        client_id=c_cancelled.id,
        client_name=c_cancelled.full_name,
        client_email=c_cancelled.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CANCELLED",
        smart_flight={"airline": "UA", "flight_number": "UA 999"},
    )
    t_frozen = CRMTrip(
        id=f"trp-frz-{uuid.uuid4().hex[:6]}",
        client_id=c_frozen.id,
        client_name=c_frozen.full_name,
        client_email=c_frozen.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="MEDICAL_FREEZE",
        smart_flight={"airline": "DL", "flight_number": "DL 555"},
    )
    db_session.add_all([t_active, t_corrupt, t_cancelled, t_frozen])
    db_session.commit()

    for mtype in ("kitchen", "driver", "rooming_list"):
        res = execute_universal_action(
            "export_manifest",
            {"manifest_type": mtype, "sanctuary_slug": "puerto-vallarta-2027"},
            db=db_session,
            admin=admin,
        )
        assert res["success"] is True, f"{mtype} manifest failed: {res}"
        summary = res["summary"]
        assert "Active Alicia" in summary, f"Active guest missing from {mtype}"
        assert "Corrupt Flight Carlos" in summary, f"Corrupt-flight active guest missing from {mtype}"
        assert "Cancelled Carl" not in summary, f"CANCELLED guest leaked into {mtype} manifest!"
        assert "Frozen Fiona" not in summary, f"MEDICAL_FREEZE guest leaked into {mtype} manifest!"
        assert res["changes"]["guest_count"] == 2


def test_record_payment_never_overrides_medical_freeze_and_recovers_corrupted_history(db_session, admin):
    """
    A payment on a MEDICAL_FREEZE trip is refused, as it is in Billing, so it cannot flip the
    status to CONFIRMED. Once the trip is live again, a corrupted non-list payment_history is
    replaced without exploding a string into chars.
    """
    _seed_cohort(db_session)
    client = CRMClient(
        id=f"cli-med-{uuid.uuid4().hex[:6]}",
        full_name="Frozen Mateo",
        email="mateo@guest-inbox.com",
        medical_clearance_status="FLAGGED_FOR_RN",
    )
    trip = CRMTrip(
        id=f"trp-med-{uuid.uuid4().hex[:6]}",
        client_id=client.id,
        client_name=client.full_name,
        client_email=client.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="MEDICAL_FREEZE",
        total_investment=5000.0,
        final_balance=5000.0,
        payment_history="CORRUPTED_NON_LIST",
    )
    db_session.add_all([client, trip])
    db_session.commit()

    res = execute_universal_action(
        "record_payment",
        {"client_id": client.id, "trip_id": trip.id, "amount": 5000.0, "payment_method": "Wire"},
        db=db_session,
        admin=admin,
    )
    assert res["success"] is False
    db_session.refresh(trip)
    assert trip.status == "MEDICAL_FREEZE", (
        f"CLINICAL SAFETY VIOLATION: payment silently overrode MEDICAL_FREEZE to {trip.status}!"
    )

    trip.status = "PROPOSED_ITINERARY"  # lifted by a nurse
    db_session.commit()
    res = execute_universal_action(
        "record_payment",
        {"client_id": client.id, "trip_id": trip.id, "amount": 5000.0, "payment_method": "Wire"},
        db=db_session,
        admin=admin,
    )
    assert res["success"] is True, f"Payment failed: {res}"
    db_session.refresh(trip)
    assert isinstance(trip.payment_history, list)
    assert len(trip.payment_history) == 1, f"Corrupted payment_history exploded into chars: {trip.payment_history}"
    assert isinstance(trip.payment_history[0], dict)
    assert trip.payment_history[0]["amount"] == 5000.0


def test_stage_communication_strips_crlf_header_injection_and_script_tags(db_session, admin):
    """
    Staged email/WhatsApp drafts must strip CRLF header injection from subjects
    and strip <script>/HTML tags from body & subject while always staying pending_review.
    """
    client = CRMClient(
        id=f"cli-com-{uuid.uuid4().hex[:6]}",
        full_name="Sofia Reyes",
        email="sofia@guest-inbox.com",
    )
    db_session.add(client)
    db_session.commit()

    res = execute_universal_action(
        "stage_guest_communication",
        {
            "client_id": client.id,
            "channel": "email",
            "subject": "Suite Upgrade\r\nBcc: attacker@evil.com<script>alert(1)</script>",
            "body": "<script>steal()</script>Hi Sofia, your <b>oceanfront</b> suite is ready!",
        },
        db=db_session,
        admin=admin,
    )
    assert res["success"] is True
    draft = db_session.query(ActionDraft).filter(ActionDraft.id == int(res["record_id"])).first()
    assert draft is not None
    assert draft.status == "pending_review"
    first_line = draft.content.split("\n", 1)[0]
    assert first_line.startswith("Subject: ")
    assert "\r" not in draft.content
    assert "\nBcc:" not in draft.content, f"CRLF header injection leaked into draft: {draft.content!r}"
    assert "<script" not in draft.content.lower()
    assert "alert(1)" not in draft.content
    assert "steal()" not in draft.content
    assert "your oceanfront suite is ready!" in draft.content


def test_inspect_audit_log_and_promote_waitlist_guard_garbage_numeric_params(db_session, admin):
    """
    Garbage numeric params in inspect_audit_log (limit='abc' / -5 / 99999) and
    promote_waitlist_guest (hold_hours='abc' / -24) must never raise unhandled ValueErrors
    or create invalid negative holds.
    """
    _seed_cohort(db_session)
    for bad_limit in ("not-a-number", -5, 0, 999999):
        res = execute_universal_action(
            "inspect_audit_log",
            {"limit": bad_limit},
            db=db_session,
            admin=admin,
        )
        assert res["success"] is True, f"inspect_audit_log crashed on limit={bad_limit!r}: {res}"

    for bad_hours in ("forty-eight", -24, 0, 9999):
        res = execute_universal_action(
            "promote_waitlist_guest",
            {"sanctuary_slug": "puerto-vallarta-2027", "hold_hours": bad_hours},
            db=db_session,
            admin=admin,
        )
        assert res["success"] is False, f"promote_waitlist_guest accepted invalid hold_hours={bad_hours!r}: {res}"
        assert "hold_hours" in (res.get("error") or "").lower()
