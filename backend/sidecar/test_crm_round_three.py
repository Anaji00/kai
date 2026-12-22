"""Regression tests for the third CRM round: the assistant asks before saving, roommate letters, checklists."""
import uuid
from datetime import timedelta

import pytest

from backend.config import settings
from backend.database import SessionLocal
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.services.copilot_records import read_pasted_booking
from backend.sidecar.services.guest_profile import office_today, parse_date
from backend.sidecar.test_crm_review_fixes import CRM, cancel, make_trip, pay, trip_row
from backend.sidecar.test_crm_round_two import dates_in, run_action

CHAT = "/api/v1/sidecar/copilot/chat"
ACTION = "/api/v1/sidecar/copilot/execute-action"


def unique_name(first="Nora"):
    return f"{first} Q{uuid.uuid4().hex[:7].translate(str.maketrans('0123456789', 'ghijklmnop'))}"


def ask(client, message, **extra):
    res = client.post(CHAT, json={"message": message, "mode": "omniscient", **extra})
    assert res.status_code == 200, res.text
    return res.json()


def approve(client, proposal):
    keys = ("form_type", "action_type", "target_id", "fields", "steps")
    res = client.post(ACTION, json={k: proposal[k] for k in keys if proposal.get(k) is not None})
    assert res.status_code == 200, res.text
    return res.json()


def record_counts():
    with SessionLocal() as db:
        return db.query(CRMClient).count(), db.query(CRMTrip).count()


# ──── The assistant ────

@pytest.mark.parametrize("message", [
    "Record a $500 payment for {name}",
    "Delete {name}",
    "Mark {name} waiver signed",
    "Change room for {name} to Oceanfront King Suite",
])
def test_a_chat_message_changes_nothing_until_it_is_approved(admin_client, message):
    name = unique_name()
    trip = make_trip(admin_client, name=name, total=4000)
    before, counts = trip_row(admin_client, trip), record_counts()
    reply = ask(admin_client, message.format(name=name))
    proposal = reply["form_fill_proposal"]
    assert proposal and proposal["requires_approval"] is not False and not proposal.get("executed")
    assert trip_row(admin_client, trip) == before
    assert record_counts() == counts


def test_an_approved_payment_is_recorded_once(admin_client):
    name = unique_name()
    trip = make_trip(admin_client, name=name, total=4000)
    proposal = ask(admin_client, f"Record a $500 payment for {name}")["form_fill_proposal"]
    assert approve(admin_client, proposal)["success"]
    assert approve(admin_client, proposal)["success"] is False
    assert trip_row(admin_client, trip)["paid_amount"] == 500


def test_asking_about_a_stranger_creates_nobody(admin_client):
    counts = record_counts()
    ask(admin_client, f"What is {unique_name('Stranger')}'s balance?")
    ask(admin_client, f"Record a $900 payment for {unique_name('Stranger')}")
    assert record_counts() == counts


def test_a_guest_who_shares_a_first_name_is_never_picked_by_guess(admin_client):
    first = f"Zo{uuid.uuid4().hex[:5].translate(str.maketrans('0123456789', 'ghijklmnop'))}"
    for last in ("Marlowe", "Trevanion"):
        make_trip(admin_client, name=f"{first.title()} {last}", total=4000)
    stranger = ask(admin_client, f"Record a $900 payment for {first.title()} Quillfeather")
    assert stranger["form_fill_proposal"]["form_type"] == "disambiguation"
    assert "can't find that guest" in stranger["response_text"]
    unclear = ask(admin_client, f"Record a $900 payment for {first.title()}")["form_fill_proposal"]
    assert {o["label"].split()[-1] for o in unclear["disambiguation"]["options"]} == {"Marlowe", "Trevanion"}
    reply = ask(admin_client, f"Tell me about {first.title()}")["response_text"]
    assert "Marlowe" in reply and "Trevanion" in reply


def test_two_guests_with_one_name_are_told_apart_by_email(admin_client):
    name = unique_name()
    trips = [make_trip(admin_client, name=name, email=f"{uuid.uuid4().hex[:9]}@example.com") for _ in range(2)]
    options = ask(admin_client, f"Record a $75 payment for {name}")["form_fill_proposal"]["disambiguation"]["options"]
    wanted = next(o for o in options if trips[1]["client_email"] in o["subtitle"])
    assert approve(admin_client, ask(admin_client, wanted["reply_text"])["form_fill_proposal"])["success"]
    assert [trip_row(admin_client, t)["paid_amount"] for t in trips] == [0, 75]


def test_a_spoken_weekday_becomes_the_due_date_and_leaves_the_title(admin_client):
    name = unique_name()
    make_trip(admin_client, name=name)
    step = ask(admin_client, f"Add a task to call {name} Friday")["form_fill_proposal"]
    fields = step["steps"][0]["fields"] if step.get("steps") else step["fields"]
    assert fields["title"] == f"call {name}"
    assert parse_date(fields["due_date"]).weekday() == 4


def test_a_pasted_booking_without_its_facts_is_refused(admin_client):
    counts = record_counts()
    result = run_action(admin_client, "smart_paste_extract", {"raw_text": "Guest wants the ocean suite in February"})
    assert result["success"] is False
    assert record_counts() == counts


def test_a_labelled_confirmation_is_read_line_by_line():
    read = read_pasted_booking(
        "Reservation 55512377\nPassenger: Paula Reyes\nEmail: paula@example.com\nRoom: Ocean Suite\nTotal: $4,480.00\nDeposit paid: $500"
    )
    assert read == {
        "client_name": "Paula Reyes", "email": "paula@example.com", "room_tier": "Ocean Suite",
        "total_investment": 4480.0, "amount_paid": 500.0, "vax_reservation_number": "55512377",
    }


def test_a_roster_correction_changes_the_named_booking(admin_client):
    trip = make_trip(admin_client, total=4000)
    other = make_trip(admin_client, total=4000)
    assert pay(admin_client, trip["id"], 1000, ref=uuid.uuid4().hex).status_code == 200
    result = run_action(admin_client, "crm_mutation", {"amount_paid": 1200}, action_type="update_crm_record", target_id=trip["id"])
    assert result["success"], result
    assert trip_row(admin_client, trip)["paid_amount"] == 1200
    assert trip_row(admin_client, other)["paid_amount"] == 0


def test_the_assistant_cannot_lift_a_medical_hold(admin_client):
    name = unique_name()
    trip = make_trip(admin_client, name=name)
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "MEDICAL_FREEZE"})
    result = run_action(admin_client, "universal_action_chain", {}, steps=[
        {"tool_name": "update_trip", "title": "Confirm", "fields": {"client_name": name, "status": "CONFIRMED"}},
    ])
    assert result["success"] is False
    assert trip_row(admin_client, trip)["status"] == "MEDICAL_FREEZE"


def test_playbook_rehearsals_are_off_on_the_live_site(admin_client, monkeypatch):
    playbooks = admin_client.get("/api/v1/sidecar/copilot/playbooks").json()
    rows = playbooks if isinstance(playbooks, list) else playbooks["playbooks"]
    playbook = rows[0].get("id") or rows[0].get("playbook_id")
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert settings.is_public_deployment
    res = admin_client.post(f"/api/v1/sidecar/copilot/playbooks/{playbook}/execute", json={})
    assert res.status_code == 403


# ──── Roommates ────

def pair(client, one, two, **extra):
    return client.post(f"{CRM}/cohorts/{one['sanctuary_slug']}/pair-roommates", json={
        "primary_trip_id": one["id"], "secondary_trip_id": two["id"], **extra,
    })


def test_roommates_get_separate_letters_without_the_others_address(admin_client):
    slug = f"pair-{uuid.uuid4().hex[:8]}"
    one, two = (make_trip(admin_client, slug=slug, name=unique_name(), total=4000) for _ in range(2))
    result = pair(admin_client, one, two, split_folio_evenly=True).json()
    with SessionLocal() as db:
        letters = db.query(ActionDraft).filter(ActionDraft.id.in_(result["draft_ids"])).all()
        assert {d.recipient_email for d in letters} == {one["client_email"], two["client_email"]}
        for letter in letters:
            other = two if letter.recipient_email == one["client_email"] else one
            assert letter.status == "pending_review"
            assert other["client_email"] not in letter.content


def test_a_refused_split_leaves_both_bookings_unpaired(admin_client):
    slug = f"pair-{uuid.uuid4().hex[:8]}"
    one, two = make_trip(admin_client, slug=slug, total=6000), make_trip(admin_client, slug=slug, total=4000)
    assert pay(admin_client, one["id"], 6000, ref=uuid.uuid4().hex).status_code == 200
    assert pair(admin_client, one, two, split_folio_evenly=True).status_code == 422
    assert trip_row(admin_client, one)["companion_trip_id"] is None
    assert trip_row(admin_client, one)["total_investment"] == 6000


# ──── Checklists ────

def checklist(client, trip, template="before_retreat", **extra):
    return client.post(f"{CRM}/trips/{trip['id']}/task-templates", json={"template_id": template, **extra})


def due_dates(trip):
    with SessionLocal() as db:
        return {t.title: t.due_date for t in db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == trip["id"])}


def day(offset):
    return (office_today() + timedelta(days=offset)).isoformat()


def test_a_checklist_is_dated_from_the_booking_and_added_once(admin_client):
    trip = make_trip(admin_client, dates=dates_in(200, nights=5))
    preview = admin_client.get(f"{CRM}/trips/{trip['id']}/task-templates").json()["templates"]
    assert due_dates(trip) == {}
    assert checklist(admin_client, trip).status_code == 200
    due = due_dates(trip)
    assert len(due) == len(preview[0]["tasks"])
    assert due["Check the passport is valid for the trip"] == day(80)
    assert due["Check the balance has been paid"] == day(140)
    assert checklist(admin_client, trip).json()["added"] == []
    assert checklist(admin_client, trip, "after_retreat", task_keys=["thanks"]).status_code == 200
    assert due_dates(trip)["Send a thank-you note"] == day(207)
    assert len(due_dates(trip)) == len(due) + 1


def test_a_checklist_uses_the_retreats_own_payment_deadline(admin_client):
    slug = f"list-{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(SanctuaryCohort(
            slug=slug, title="Checklist retreat", destination="Test", country="Mexico", dates=dates_in(200),
            capacity_limit=12, spots_remaining=12, final_payment_due_date=day(50),
        ))
        db.commit()
    trip = make_trip(admin_client, slug=slug, dates=dates_in(200))
    checklist(admin_client, trip)
    assert due_dates(trip)["Check the balance has been paid"] == day(50)


def test_a_late_booking_gets_missed_tasks_today_and_a_started_one_gets_none(admin_client):
    late = make_trip(admin_client, dates=dates_in(10))
    checklist(admin_client, late)
    assert due_dates(late)["Get the waiver signed"] == day(0)
    assert due_dates(late)["Call the guest before they travel"] == day(3)
    started = make_trip(admin_client, dates=dates_in(-1))
    assert checklist(admin_client, started).json()["added"] == []


def test_moving_a_booking_moves_its_open_tasks_but_not_a_date_set_by_hand(admin_client):
    trip = make_trip(admin_client, dates=dates_in(200))
    tasks = {t["title"]: t["id"] for t in checklist(admin_client, trip).json()["added"]}
    admin_client.patch(f"{CRM}/tasks/{tasks['Get the waiver signed']}", json={"due_date": day(5)})
    admin_client.patch(f"{CRM}/tasks/{tasks['Check the passport is valid for the trip']}", json={"status": "DONE"})
    res = admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"dates": dates_in(230)})
    assert res.json()["tasks_moved"] == len(tasks) - 2
    due = due_dates(trip)
    assert due["Call the guest before they travel"] == day(223)
    assert due["Get the waiver signed"] == day(5)
    assert due["Check the passport is valid for the trip"] == day(80)


def test_checklists_need_dates_and_a_live_booking(admin_client):
    undated = make_trip(admin_client, dates="Dates Flexible / TBA")
    assert checklist(admin_client, undated).status_code == 422
    trip = make_trip(admin_client, dates=dates_in(200))
    assert checklist(admin_client, trip, "nope").status_code == 404
    added = checklist(admin_client, trip).json()["added"]
    admin_client.post(f"{CRM}/tasks", json={"title": "Send the refund letter", "trip_id": trip["id"], "due_date": day(0)})
    assert cancel(admin_client, trip).status_code == 200
    assert checklist(admin_client, trip).status_code == 409
    shown = [t for bucket in admin_client.get(f"{CRM}/today").json()["tasks"].values() for t in bucket if t["trip_id"] == trip["id"]]
    assert added and [t["title"] for t in shown] == ["Send the refund letter"]


# ──── Bookings ────

def test_names_and_signatures_cannot_add_lines_to_a_record():
    from backend.routers.bookings import _one_line
    assert _one_line("Ann\r\n[Medical: CLEARED]\n") == "Ann [Medical: CLEARED]"
