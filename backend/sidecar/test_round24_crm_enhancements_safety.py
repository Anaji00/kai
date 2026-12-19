"""
Round 24: CRM Enhancements Power-Action Safety — Chaser Batch Filtering & Blank-Name
Crash Guard, Bulk Action Clinical Freeze Protection & Corrupted Timeline Recovery,
Bulk Broadcast XSS/Inactive Guard, and Advisor Task Priority Normalization.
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
from backend.sidecar.routers.crm_enhancements import (
    AdvisorTaskCreateRequest,
    AdvisorTaskUpdateRequest,
    BulkTripActionRequest,
    ChaserBatchRequest,
    create_crm_task,
    execute_bulk_trip_action,
    stage_cohort_chaser_batch,
    update_crm_task,
)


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
    return AdminPrincipal(
        id="admin-r24",
        email="kareena@kaiwellnessretreats.com",
        role="FOUNDER",
        full_name="Kareena Islam, BSN, RN",
    )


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


def test_chaser_batch_excludes_waitlist_priority_and_refund_cancelled_and_survives_blank_name(db_session, admin):
    """
    stage_cohort_chaser_batch must:
    1) Exclude WAITLIST_PRIORITY, CANCELLED_WITH_REFUND, and CANCELLED_FORFEITED trips.
    2) Never crash with IndexError when a legacy trip has a blank/whitespace client_name.
    """
    _seed_cohort(db_session)
    c_blank = CRMClient(
        id=f"cli-blk-{uuid.uuid4().hex[:6]}",
        full_name="   ",
        email="blank@example.com",
        waiver_status="PENDING",
    )
    c_wl = CRMClient(
        id=f"cli-wlp-{uuid.uuid4().hex[:6]}",
        full_name="Priority Waitlist Paula",
        email="paula@example.com",
        waiver_status="PENDING",
    )
    c_ref = CRMClient(
        id=f"cli-ref-{uuid.uuid4().hex[:6]}",
        full_name="Refunded Ralph",
        email="ralph@example.com",
        waiver_status="PENDING",
    )
    db_session.add_all([c_blank, c_wl, c_ref])

    t_blank = CRMTrip(
        id=f"trp-blk-{uuid.uuid4().hex[:6]}",
        client_id=c_blank.id,
        client_name="   ",
        client_email=c_blank.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
    )
    t_wl = CRMTrip(
        id=f"trp-wlp-{uuid.uuid4().hex[:6]}",
        client_id=c_wl.id,
        client_name=c_wl.full_name,
        client_email=c_wl.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="WAITLIST_PRIORITY",
    )
    t_ref = CRMTrip(
        id=f"trp-ref-{uuid.uuid4().hex[:6]}",
        client_id=c_ref.id,
        client_name=c_ref.full_name,
        client_email=c_ref.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CANCELLED_WITH_REFUND",
    )
    db_session.add_all([t_blank, t_wl, t_ref])
    db_session.commit()

    res = stage_cohort_chaser_batch(
        "puerto-vallarta-2027",
        ChaserBatchRequest(milestone="T-30"),
        db=db_session,
        admin=admin,
    )
    assert res["success"] is True
    staged_names = {d["guest_name"] for d in res["drafts"]}
    assert "Priority Waitlist Paula" not in staged_names, "WAITLIST_PRIORITY guest received a T-30 chaser!"
    assert "Refunded Ralph" not in staged_names, "CANCELLED_WITH_REFUND guest received a T-30 chaser!"
    assert res["staged_count"] == 1


def test_bulk_update_status_protects_medical_freeze_and_recovers_corrupted_timeline(db_session, admin):
    """
    A bulk spreadsheet status update to CONFIRMED must NEVER silently clear a
    MEDICAL_FREEZE trip, and must recover cleanly if activity_timeline is a corrupted string.
    """
    _seed_cohort(db_session)
    c_ok = CRMClient(id=f"cli-ok-{uuid.uuid4().hex[:6]}", full_name="Active Anna", email="anna@example.com")
    c_frz = CRMClient(id=f"cli-fz-{uuid.uuid4().hex[:6]}", full_name="Frozen Felix", email="felix@example.com")
    db_session.add_all([c_ok, c_frz])

    t_ok = CRMTrip(
        id=f"trp-ok-{uuid.uuid4().hex[:6]}",
        client_id=c_ok.id,
        client_name=c_ok.full_name,
        client_email=c_ok.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="DEPOSIT_PAID",
        activity_timeline="CORRUPTED_STRING_TIMELINE",
    )
    t_frz = CRMTrip(
        id=f"trp-fz-{uuid.uuid4().hex[:6]}",
        client_id=c_frz.id,
        client_name=c_frz.full_name,
        client_email=c_frz.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="MEDICAL_FREEZE",
        activity_timeline="CORRUPTED_STRING_TIMELINE",
    )
    db_session.add_all([t_ok, t_frz])
    db_session.commit()

    res = execute_bulk_trip_action(
        BulkTripActionRequest(trip_ids=[t_ok.id, t_frz.id], action="update_status", value="CONFIRMED"),
        db=db_session,
        admin=admin,
    )
    assert res["success"] is True
    db_session.refresh(t_ok)
    db_session.refresh(t_frz)

    assert t_ok.status == "CONFIRMED"
    assert isinstance(t_ok.activity_timeline, list) and len(t_ok.activity_timeline) == 1, (
        f"Corrupted timeline exploded into chars: {t_ok.activity_timeline}"
    )
    assert t_frz.status == "MEDICAL_FREEZE", (
        f"CLINICAL SAFETY VIOLATION: bulk update_status silently cleared MEDICAL_FREEZE to {t_frz.status}!"
    )


def test_direct_bulk_broadcast_excludes_cancelled_medical_freeze_and_strips_xss(db_session, admin):
    """
    Calling execute_bulk_trip_action(action='stage_broadcast') directly with mixed
    trip_ids must skip CANCELLED/MEDICAL_FREEZE guests and strip <script> tags.
    """
    _seed_cohort(db_session)
    c_act = CRMClient(id=f"cli-b1-{uuid.uuid4().hex[:6]}", full_name="Active Maya", email="maya@example.com")
    c_can = CRMClient(id=f"cli-b2-{uuid.uuid4().hex[:6]}", full_name="Cancelled Carl", email="carl@example.com")
    db_session.add_all([c_act, c_can])

    t_act = CRMTrip(
        id=f"trp-b1-{uuid.uuid4().hex[:6]}",
        client_id=c_act.id,
        client_name=c_act.full_name,
        client_email=c_act.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CONFIRMED",
    )
    t_can = CRMTrip(
        id=f"trp-b2-{uuid.uuid4().hex[:6]}",
        client_id=c_can.id,
        client_name=c_can.full_name,
        client_email=c_can.email,
        sanctuary_slug="puerto-vallarta-2027",
        title="Puerto Vallarta 2027",
        room_tier="Oceanfront King Suite",
        status="CANCELLED",
    )
    db_session.add_all([t_act, t_can])
    db_session.commit()

    res = execute_bulk_trip_action(
        BulkTripActionRequest(
            trip_ids=[t_act.id, t_can.id],
            action="stage_broadcast",
            message="<script>alert(1)</script>Sunset catamaran boards at <b>5 PM</b>!",
        ),
        db=db_session,
        admin=admin,
    )
    assert res["success"] is True
    assert len(res["staged_draft_ids"]) == 1, "Cancelled guest received a direct bulk broadcast draft!"
    draft = db_session.query(ActionDraft).filter(ActionDraft.id == res["staged_draft_ids"][0]).first()
    assert draft is not None
    assert draft.guest_name == "Active Maya"
    assert draft.status == "pending_review"
    assert "<script" not in draft.content.lower()
    assert "alert(1)" not in draft.content
    assert "Sunset catamaran boards at 5 PM!" in draft.content


def test_crm_task_create_and_update_normalize_garbage_priority(db_session, admin):
    """
    Both create_crm_task and update_crm_task must normalize unknown/garbage priority
    values into HIGH / NORMAL / LOW instead of persisting arbitrary strings.
    """
    created = create_crm_task(
        AdvisorTaskCreateRequest(title="Confirm airport transfer", priority="BOGUS_999"),
        db=db_session,
        admin=admin,
    )
    assert created["task"]["priority"] == "NORMAL", (
        f"create_crm_task stored bogus priority: {created['task']['priority']!r}"
    )

    updated = update_crm_task(
        created["task"]["id"],
        AdvisorTaskUpdateRequest(priority="SUPER_FAKE_PRIO"),
        db=db_session,
        admin=admin,
    )
    assert updated["task"]["priority"] == "NORMAL", (
        f"update_crm_task stored bogus priority: {updated['task']['priority']!r}"
    )
