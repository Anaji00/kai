"""Regression tests for the second December 22 review: mixed messages to the assistant, and letters that went stale."""
from datetime import date

import pytest

from backend.database import SessionLocal
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep
from backend.sidecar.test_crm_review_fixes import CRM, make_trip
from backend.sidecar.test_crm_round_three import approve, ask, unique_name
from backend.sidecar.test_crm_round_two import run_action

SIGNED, UNSIGNED = ("waiver", True), ("waiver", False)
CLEARED, NOT_CLEARED = ("medical", True), ("medical", False)


def proposed(proposal):
    """What pressing Approve would record, in order."""
    found = []
    for step in (proposal or {}).get("steps") or []:
        fields = step["fields"]
        if step["tool_name"] == "record_payment":
            found.append(("paid", "balance" if fields["settle_balance"] else fields["amount"]))
        for key, label in (("waiver_signed", "waiver"), ("medical_cleared", "medical")):
            if fields.get(key) is not None:
                found.append((label, fields[key]))
    return found


# ──── One message, several facts ────

@pytest.mark.parametrize("message, expected", [
    # A "not" or "pending" about something else
    ("{n} waiver received, passport still pending", [SIGNED]),
    ("{n} has not paid but signed the waiver", [SIGNED]),
    ("{n} hasn't paid yet, waiver signed", [SIGNED]),
    ("{n} signed the waiver but hasn't sent her passport", [SIGNED]),
    ("{n} signed the waiver. Flight not booked yet.", [SIGNED]),
    ("{n} is medically cleared but has not paid", [CLEARED]),
    ("{n} signed the waiver without any issues", [SIGNED]),
    # Reminders are requests, not denials
    ("Don't forget to mark {n} waiver signed", [SIGNED]),
    ("Do not forget to record a $500 payment for {n}", [("paid", 500.0)]),
    ("Don't forget to record $500 payment for {n}", [("paid", 500.0)]),
    # Real denials next to other facts
    ("{n} paid $500 but hasn't signed the waiver", [("paid", 500.0), UNSIGNED]),
    ("{n} paid $500 and hasn't signed the waiver", [("paid", 500.0), UNSIGNED]),
    ("{n} hasn’t signed the waiver but paid $500", [UNSIGNED, ("paid", 500.0)]),
    ("{n} signed the waiver and paid $500", [SIGNED, ("paid", 500.0)]),
    ("{n} paid $1,500, signed the waiver, not medically cleared", [("paid", 1500.0), SIGNED, NOT_CLEARED]),
    ("{n} waiver signed but not medically cleared", [SIGNED, NOT_CLEARED]),
    ("{n} did not sign the waiver, passport received", [UNSIGNED]),
    ("{n} has neither paid nor signed the waiver", [UNSIGNED]),
    ("{n} not only signed the waiver but paid $500", [SIGNED, ("paid", 500.0)]),
    ("{n} waiver isn't signed because she hasn't paid", [UNSIGNED]),
    ("{n} can't pay until Friday but signed the waiver", [SIGNED]),
    ("{n} hasn't been medically cleared yet but the waiver is signed", [NOT_CLEARED, SIGNED]),
    ("{n} didn't pay the $500, she paid $300", [("paid", 300.0)]),
    # Part of the money
    ("{n} paid $500 but has not paid the rest", [("paid", 500.0)]),
    ("{n} paid $500 but not the full balance", [("paid", 500.0)]),
    ("{n} paid $500, not the full balance", [("paid", 500.0)]),
    ("Record $500 payment for {n}, she can't pay the rest until May", [("paid", 500.0)]),
    ("Record a $500 deposit for {n}, balance not paid yet", [("paid", 500.0)]),
    # Both topics in one breath
    ("Mark {n} waiver signed and medical cleared", [SIGNED, CLEARED]),
])
def test_each_fact_in_a_message_is_read_on_its_own(admin_client, message, expected):
    name = unique_name()
    make_trip(admin_client, name=name)
    assert proposed(ask(admin_client, message.format(n=name))["form_fill_proposal"]) == expected


@pytest.mark.parametrize("message", [
    "{n} signed the pending waiver",
    "{n} waiver will be signed tomorrow",
    "{n} waiver needs to be signed",
    "{n} waiver is no longer pending",
    "Don't mark {n} waiver signed",
    "Check if {n} signed the waiver",
    "{n} waiver signed, but not by her",
    "{n} says she signed the waiver but we haven't received it",
    "{n} should have paid $500 by now",
    "{n} hasn't paid $500",
    "{n} received $500 back",
    "{n} has not paid the $500 deposit, passport received",
    "{n} payment of $500 was recorded but bounced",
])
def test_nothing_is_proposed_when_it_is_not_plain(admin_client, message):
    name = unique_name()
    make_trip(admin_client, name=name)
    assert proposed(ask(admin_client, message.format(n=name))["form_fill_proposal"]) == []


def test_what_is_left_out_of_a_card_is_named_on_it(admin_client):
    name = unique_name()
    make_trip(admin_client, name=name)
    answer = ask(admin_client, f"{name} paid $500 but has not paid the rest, passport still pending")
    for text in (answer["response_text"], answer["form_fill_proposal"]["summary"]):
        assert "has not paid the rest" in text and "passport still pending" in text


def test_two_guests_in_one_message_keep_their_own_facts(admin_client):
    first, second = unique_name(), unique_name()
    ids = [make_trip(admin_client, name=n)["client_id"] for n in (first, second)]
    steps = ask(admin_client, f"{first} signed the waiver but {second} did not sign the waiver")["form_fill_proposal"]["steps"]
    assert [(s["fields"]["client_id"], s["fields"]["waiver_signed"]) for s in steps] == [(ids[0], True), (ids[1], False)]


def test_a_mixed_message_keeps_the_signature_and_saves_the_payment(admin_client):
    name = unique_name()
    trip = make_trip(admin_client, name=name)
    assert approve(admin_client, ask(admin_client, f"Mark {name} waiver signed")["form_fill_proposal"])["success"]
    proposal = ask(admin_client, f"{name} waiver received, passport still pending, paid $500")["form_fill_proposal"]
    assert approve(admin_client, proposal)["success"]
    with SessionLocal() as db:
        guest = db.query(CRMClient).filter(CRMClient.id == trip["client_id"]).first()
        assert guest.waiver_status == "SIGNED" and guest.waiver_signed_at
        assert [p["amount"] for p in db.query(CRMTrip).filter(CRMTrip.id == trip["id"]).first().payment_history] == [500.0]


# ──── Letters about a booking that changed ────

MARCH, OCTOBER = "March 10 – 13, 2031", "October 14 – 17, 2031"


@pytest.fixture
def retreat():
    slug = unique_name().lower().replace(" ", "-")
    with SessionLocal() as db:
        db.add(SanctuaryCohort(slug=slug, title="Test Retreat", destination="Test", country="Mexico", dates=MARCH, year=2031))
        db.commit()
    yield slug
    with SessionLocal() as db:
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).delete()
        db.commit()


def book(client, slug, dates=MARCH):
    trip = make_trip(client, name=unique_name())
    change(CRMTrip, trip["id"], sanctuary_slug=slug, dates=dates, status="CONFIRMED")
    return trip


def change(model, row_id, **values):
    with SessionLocal() as db:
        db.query(model).filter(model.id == row_id).update(values)
        db.commit()


def set_retreat(slug, **values):
    with SessionLocal() as db:
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).update(values)
        db.commit()


def sweep(slug, today):
    with SessionLocal() as db:
        run_milestone_sweep(db, today=today, target_slug=slug)


def reminders(trip):
    with SessionLocal() as db:
        return [d.id for d in db.query(ActionDraft).filter(ActionDraft.target_entity_id == trip["id"], ActionDraft.type == "pre_departure_chaser").order_by(ActionDraft.id)]


def send(client, draft_id):
    return client.post(f"/api/v1/drafts/{draft_id}/approve")


def status_of(draft_id):
    with SessionLocal() as db:
        return db.query(ActionDraft).filter(ActionDraft.id == draft_id).first().status


def test_a_reminder_for_an_unchanged_booking_still_goes_out(admin_client, retreat):
    trip = book(admin_client, retreat)
    sweep(retreat, date(2031, 1, 9))
    set_retreat(retreat, dates="Mar 10-13, 2031")  # the same days, written differently
    [draft] = reminders(trip)
    assert send(admin_client, draft).status_code == 200


def test_a_letter_does_not_outlive_a_deleted_booking(admin_client, retreat):
    trip = book(admin_client, retreat)
    sweep(retreat, date(2031, 1, 9))
    [draft] = reminders(trip)
    assert run_action(admin_client, "delete_crm_record", {"target_id": trip["id"]})["success"]
    res = send(admin_client, draft)
    assert res.status_code == 409 and "deleted" in res.json()["detail"]
    assert status_of(draft) == "pending_review"


@pytest.mark.parametrize("letter", ["pre_departure_chaser", "roommate_pair_confirmation", "bulk_cohort_update"])
def test_a_letter_does_not_outlive_a_cancelled_booking(admin_client, letter):
    trip = make_trip(admin_client, name=unique_name())
    with SessionLocal() as db:
        draft = ActionDraft(type=letter, guest_name="Guest", content="See you soon", recipient_email="guest@example.com", target_entity_type="crm_trips", target_entity_id=trip["id"])
        db.add(draft)
        db.commit()
        draft_id = draft.id
    res = admin_client.post(f"{CRM}/trips/{trip['id']}/cancellation", params={"days_prior_to_departure": 90, "cancellation_reason": "Test"})
    assert res.status_code == 200, res.text
    refused = send(admin_client, draft_id)
    assert refused.status_code == 409 and "cancelled" in refused.json()["detail"]
    assert send(admin_client, res.json()["draft_id"]).status_code == 200  # the cancellation letter itself does go out


@pytest.mark.parametrize("new_dates", [OCTOBER, "Fall 2031"])
def test_a_reminder_with_old_dates_does_not_go_out(admin_client, retreat, new_dates):
    trip = book(admin_client, retreat)
    sweep(retreat, date(2031, 1, 9))
    set_retreat(retreat, dates=new_dates)
    [draft] = reminders(trip)
    res = send(admin_client, draft)
    assert res.status_code == 409 and new_dates in res.json()["detail"]
    batch = admin_client.post("/api/v1/drafts/batch-approve", json={"draft_ids": [draft]}).json()
    assert batch["approved_count"] == 0 and status_of(draft) == "pending_review"


@pytest.mark.parametrize("kept_dates", [True, False])
def test_moved_dates_get_one_new_reminder(admin_client, retreat, kept_dates):
    trip = book(admin_client, retreat)
    sweep(retreat, date(2031, 1, 9))
    if not kept_dates:  # staged by the version before this one
        change(ActionDraft, reminders(trip)[0], staged_patch_json=None, content=f"[T-60] Pre-Departure Readiness Reminder for Test Retreat ({MARCH})")
    sweep(retreat, date(2031, 1, 10))
    assert len(reminders(trip)) == 1
    set_retreat(retreat, dates=OCTOBER)
    sweep(retreat, date(2031, 8, 15))
    sweep(retreat, date(2031, 8, 16))
    old, new = reminders(trip)
    assert send(admin_client, old).status_code == 409
    assert send(admin_client, new).status_code == 200


def test_reminders_staged_by_hand_follow_the_booking_dates(admin_client, retreat):
    trip = book(admin_client, retreat)

    def stage():
        res = admin_client.post(f"{CRM}/cohorts/{retreat}/chaser-batch", json={"milestone": "T-60"})
        assert res.status_code == 200, res.text

    stage()
    stage()
    assert len(reminders(trip)) == 1
    change(CRMTrip, trip["id"], dates=OCTOBER)
    stage()
    old, new = reminders(trip)
    assert send(admin_client, old).status_code == 409
    assert send(admin_client, new).status_code == 200
