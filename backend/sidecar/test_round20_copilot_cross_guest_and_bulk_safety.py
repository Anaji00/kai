"""
Round 20 — Copilot & CRM Cross-Guest Task Safety, Bulk Broadcast Exclusion & Commission Bounds
==============================================================================================
Tests 4 critical real-world operational bugs in Copilot CRM handlers:
  1. Cross-Guest Wrong-Task Mutation Guard (_handle_update_task):
     - If Elena Rostova has 0 open tasks and Camila Solis has 1 open task,
       "Mark Elena Rostova's task done" MUST return success=False and MUST NOT touch Camila's task!
  2. Bulk Broadcast Excludes CANCELLED & MEDICAL_FREEZE Guests (_handle_bulk_trip_action):
     - "Broadcast to everyone in Puerto Vallarta: pack a light linen wrap" stages ActionDrafts
       ONLY for active guests — NEVER for CANCELLED or MEDICAL_FREEZE guests!
  3. Commission Expected-Amount Bounds (_handle_upsert_commission):
     - Rejects negative (-500), NaN, Inf, and non-numeric ("abc") expected_commission cleanly (success=False)
  4. Task Priority Normalization (_handle_create_task):
     - Garbage priority ("SUPER_URGENT_BOGUS") normalizes cleanly to NORMAL/HIGH/LOW
"""

import os
import sys
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from backend.database import Base
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.services.copilot_toolkit import execute_universal_action
from backend.services.auth_service import AdminPrincipal

OPERATOR = AdminPrincipal(id="op-test", email="operator@example.com", full_name="Kareena Islam", role="ADMIN")


@pytest.fixture
def r20_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = TestingSessionLocal()
    try:
        cohort = SanctuaryCohort(
            slug="puerto-vallarta-2027",
            title="Puerto Vallarta Nervous System Sanctuary",
            destination="Puerto Vallarta",
            country="Mexico",
            resort_name="Marival Armony",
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
        elena = CRMClient(
            id="cli-elena-r20",
            crm_contact_id="CRM-ELENA-R20",
            full_name="Elena Rostova",
            email="elena.rostova@example.com",
        )
        camila = CRMClient(
            id="cli-camila-r20",
            crm_contact_id="CRM-CAMILA-R20",
            full_name="Camila Solis",
            email="camila.solis@example.com",
        )
        cancelled_guest = CRMClient(
            id="cli-canc-r20",
            crm_contact_id="CRM-CANC-R20",
            full_name="Cancelled Carl",
            email="carl.cancelled@example.com",
        )
        frozen_guest = CRMClient(
            id="cli-frz-r20",
            crm_contact_id="CRM-FRZ-R20",
            full_name="Frozen Fiona",
            email="fiona.frozen@example.com",
        )
        t_elena = CRMTrip(
            id="trip-elena-r20",
            crm_trip_id="kai_trp_elena_r20",
            client_id=elena.id,
            client_name=elena.full_name,
            client_email=elena.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="CONFIRMED",
            total_investment=2450.0,
        )
        t_canc = CRMTrip(
            id="trip-canc-r20",
            crm_trip_id="kai_trp_canc_r20",
            client_id=cancelled_guest.id,
            client_name=cancelled_guest.full_name,
            client_email=cancelled_guest.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="CANCELLED",
            total_investment=2450.0,
        )
        t_frz = CRMTrip(
            id="trip-frz-r20",
            crm_trip_id="kai_trp_frz_r20",
            client_id=frozen_guest.id,
            client_name=frozen_guest.full_name,
            client_email=frozen_guest.email,
            title="Puerto Vallarta Nervous System Sanctuary",
            sanctuary_slug="puerto-vallarta-2027",
            room_tier="Oceanfront King Suite",
            status="MEDICAL_FREEZE",
            total_investment=2450.0,
        )
        # ONLY Camila has an open task; Elena has ZERO tasks!
        camila_task = CRMAdvisorTask(
            id="task-camila-r20",
            client_id=camila.id,
            client_name=camila.full_name,
            title="Urgent RN cardiac clearance call",
            due_date="2027-01-10",
            priority="HIGH",
            assigned_to="Kareena Islam",
            status="OPEN",
            created_by="Kareena Islam",
        )
        db.add_all([cohort, elena, camila, cancelled_guest, frozen_guest, t_elena, t_canc, t_frz, camila_task])
        db.commit()
        yield db, elena, camila_task
    finally:
        db.close()
        engine.dispose()


def test_update_task_for_guest_with_no_tasks_never_mutates_another_guests_task(r20_db):
    """Completing a task for Elena (who has 0 tasks) MUST fail cleanly and NEVER complete Camila's urgent task!"""
    db, elena, camila_task = r20_db

    res = execute_universal_action(
        "update_advisor_task",
        {"client_id": elena.id, "client_name": elena.full_name, "status": "DONE"},
        db=db, admin=OPERATOR
    )
    assert res["success"] is False, f"Cross-guest wrong-task mutation! Got: {res}"

    db.expire_all()
    c_task = db.query(CRMAdvisorTask).filter(CRMAdvisorTask.id == camila_task.id).first()
    assert c_task.status == "OPEN", f"CRITICAL BUG: Camila's urgent task was mutated to {c_task.status}!"


def test_bulk_broadcast_excludes_cancelled_and_medical_freeze_guests(r20_db):
    """Cohort-wide broadcast stages drafts ONLY for active guests, never CANCELLED or MEDICAL_FREEZE."""
    db, _, _ = r20_db

    res = execute_universal_action(
        "bulk_trip_action",
        {
            "action": "stage_broadcast",
            "sanctuary_slug": "puerto-vallarta-2027",
            "message": "Pack a light linen wrap for sunset sound baths!",
        },
        db=db, admin=OPERATOR
    )
    assert res["success"] is True
    drafts = db.query(ActionDraft).filter(ActionDraft.type == "bulk_cohort_update").all()
    recipients = {d.guest_name for d in drafts}
    assert "Elena Rostova" in recipients
    assert "Cancelled Carl" not in recipients, f"Sent broadcast draft to CANCELLED guest! {recipients}"
    assert "Frozen Fiona" not in recipients, f"Sent broadcast draft to MEDICAL_FREEZE guest! {recipients}"


def test_upsert_commission_rejects_negative_nan_and_non_numeric_expected_amount(r20_db):
    """Negative, NaN, Inf, and non-numeric expected_commission return success=False without corrupting DB."""
    db, elena, _ = r20_db
    for bad_exp in (-500, "NaN", "Infinity", "not-a-float"):
        res = execute_universal_action(
            "upsert_commission",
            {
                "client_id": elena.id,
                "client_name": elena.full_name,
                "supplier_name": "Funjet Vacations",
                "expected_commission": bad_exp,
            },
            db=db, admin=OPERATOR
        )
        assert res["success"] is False, f"Expected failure for expected_commission={bad_exp!r}, got {res}"


def test_create_task_normalizes_garbage_priority(r20_db):
    """Garbage priority string normalizes cleanly to HIGH/NORMAL/LOW."""
    db, elena, _ = r20_db
    res = execute_universal_action(
        "create_advisor_task",
        {"client_id": elena.id, "title": "Check flight", "priority": "SUPER_BOGUS_99"},
        db=db, admin=OPERATOR
    )
    assert res["success"] is True
    assert res["changes"]["priority"] in ("HIGH", "NORMAL", "LOW")
