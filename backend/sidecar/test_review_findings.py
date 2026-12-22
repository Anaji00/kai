"""Regression tests for the December 22 review: denials, shared rooms, deletions, dates to be confirmed, pasted text."""
import uuid

import pytest

from backend.database import SessionLocal, _move_marival_bookings
from backend.models import SanctuaryCohort
from backend.sidecar.models import CRMAdvisorTask, CRMClient, CRMTrip
from backend.sidecar.services.copilot_records import read_pasted_booking
from backend.sidecar.test_crm_review_fixes import CRM, make_trip, pay, trip_row
from backend.sidecar.test_crm_round_three import approve, ask, unique_name
from backend.sidecar.test_crm_round_two import run_action


def waiver_and_clearance(client_id):
    with SessionLocal() as db:
        guest = db.query(CRMClient).filter(CRMClient.id == client_id).first()
        return guest.waiver_status, guest.medical_clearance_status


def due_dates(trip_id):
    with SessionLocal() as db:
        return {t.title: t.due_date for t in db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == trip_id)}


def set_dates(client, trip, dates):
    res = client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"dates": dates})
    assert res.status_code == 200, res.text
    return res.json()


def add_checklist(client, trip):
    res = client.post(f"{CRM}/trips/{trip['id']}/task-templates", json={"template_id": "before_retreat"})
    assert res.status_code == 200, res.text


# ──── Denials ────

@pytest.mark.parametrize("message, field, value, title", [
    ("{name} did not sign the waiver", "waiver_signed", False, "waiver NOT signed"),
    ("{name} hasn't signed the waiver", "waiver_signed", False, "waiver NOT signed"),
    ("{name} hasn’t signed her waiver yet", "waiver_signed", False, "waiver NOT signed"),
    ("{name} refused the waiver", "waiver_signed", False, "waiver NOT signed"),
    ("{name} still needs to sign the waiver", "waiver_signed", False, "waiver NOT signed"),
    ("Mark {name} waiver not signed", "waiver_signed", False, "waiver NOT signed"),
    ("Mark {name} waiver signed", "waiver_signed", True, "waiver signed"),
    ("{name} is not medically cleared", "medical_cleared", False, "NOT medically cleared"),
    ("{name} medical clearance denied", "medical_cleared", False, "NOT medically cleared"),
    ("Mark {name} medical not cleared", "medical_cleared", False, "NOT medically cleared"),
    ("Mark {name} medical cleared", "medical_cleared", True, "medically cleared"),
])
def test_a_denial_is_never_saved_as_done_and_the_card_says_which(admin_client, message, field, value, title):
    name = unique_name()
    trip = make_trip(admin_client, name=name)
    proposal = ask(admin_client, message.format(name=name))["form_fill_proposal"]
    assert proposal["fields"][field] is value
    assert title in proposal["form_title"] and title in proposal["summary"]
    assert approve(admin_client, proposal)["success"]
    waiver, clearance = waiver_and_clearance(trip["client_id"])
    assert ((waiver == "SIGNED") if field == "waiver_signed" else (clearance == "CLEARED")) is value


@pytest.mark.parametrize("message", ["{name} waiver", "{name} waiver signed but not medically cleared"])
def test_an_unclear_waiver_message_is_asked_about(admin_client, message):
    name = unique_name()
    trip = make_trip(admin_client, name=name)
    before = waiver_and_clearance(trip["client_id"])
    proposal = ask(admin_client, message.format(name=name))["form_fill_proposal"]
    assert proposal["form_type"] == "disambiguation" and proposal["disambiguation"]["options"]
    assert waiver_and_clearance(trip["client_id"]) == before


def test_not_cleared_does_not_lift_a_medical_hold(admin_client):
    name = unique_name()
    trip = make_trip(admin_client, name=name)
    admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"medical_clearance_status": "ACTION_REQUIRED"})
    assert approve(admin_client, ask(admin_client, f"{name} is not medically cleared")["form_fill_proposal"])["success"] is False
    assert waiver_and_clearance(trip["client_id"])[1] == "ACTION_REQUIRED"


@pytest.mark.parametrize("message", ["{name} hasn't paid $500", "{name} did not pay the $500 deposit", "Don't record a $500 payment for {name}"])
def test_an_unpaid_amount_is_not_proposed_as_a_payment(admin_client, message):
    name = unique_name()
    trip = make_trip(admin_client, name=name, total=4000)
    proposal = ask(admin_client, message.format(name=name)).get("form_fill_proposal")
    assert not proposal or proposal["action_type"] != "record_payment"
    assert trip_row(admin_client, trip)["paid_amount"] == 0


# ──── Shared rooms ────

def split(client, trip, companion, email=None):
    return run_action(client, "split_companion_folio", {"companion_name": companion, **({"companion_email": email} if email else {})}, target_id=trip["id"])


def test_splitting_keeps_the_price_of_a_companion_with_their_own_booking(admin_client):
    slug, mate = f"cohort-{uuid.uuid4().hex[:8]}", unique_name("Mara")
    mine = make_trip(admin_client, name=unique_name(), total=2450, slug=slug)
    theirs = make_trip(admin_client, name=mate, total=2450, slug=slug)
    result = split(admin_client, mine, mate)
    assert result["success"] is False and "already has" in result["error"]
    assert [trip_row(admin_client, t)["total_investment"] for t in (mine, theirs)] == [2450, 2450]


def test_splitting_again_with_someone_else_adds_no_third_half(admin_client):
    first, second = unique_name("Mara"), unique_name("Tess")
    trip = make_trip(admin_client, name=unique_name(), total=4000.01)
    halves = lambda: sorted(r["total_investment"] for r in admin_client.get(f"{CRM}/trips", params={"sanctuary": trip["sanctuary_slug"]}).json())
    assert split(admin_client, trip, first, f"{uuid.uuid4().hex}@example.com")["success"]
    assert split(admin_client, trip, second, f"{uuid.uuid4().hex}@example.com")["success"] is False
    assert split(admin_client, trip, first)["success"]  # the same pair again changes nothing, down to the cent
    assert halves() == [2000.0, 2000.01]
    with SessionLocal() as db:
        half = db.query(CRMTrip).filter(CRMTrip.client_name == first).first().id
    assert run_action(admin_client, "delete_crm_record", {}, target_id=half)["success"]
    assert split(admin_client, trip, second, f"{uuid.uuid4().hex}@example.com")["success"]
    assert halves() == [2000.0, 2000.0]


# ──── Deleting ────

def test_deleting_a_booking_takes_its_checklist_and_keeps_written_tasks(admin_client):
    name = unique_name()
    trip = make_trip(admin_client, name=name, dates="October 14 – 17, 2027")
    add_checklist(admin_client, trip)
    written = f"Call back {uuid.uuid4().hex[:6]}"
    assert admin_client.post(f"{CRM}/tasks", json={"title": written, "trip_id": trip["id"], "client_name": name}).status_code == 200
    assert run_action(admin_client, "delete_crm_record", {}, target_id=trip["id"])["success"]
    tasks = admin_client.get(f"{CRM}/today").json()["tasks"]
    assert [t["title"] for rows in tasks.values() for t in rows if t["client_name"] == name] == [written]


def test_a_booking_with_reversed_payments_keeps_its_history(admin_client):
    trip = make_trip(admin_client, total=4000)
    assert pay(admin_client, trip["id"], 500, ref=uuid.uuid4().hex).status_code == 200
    assert run_action(admin_client, "crm_mutation", {"amount_paid": 0}, action_type="update_crm_record", target_id=trip["id"])["success"]
    assert run_action(admin_client, "delete_crm_record", {}, target_id=trip["id"])["success"] is False
    assert trip_row(admin_client, trip)["paid_amount"] == 0


# ──── Dates to be confirmed ────

def test_checklist_dates_follow_a_retreat_through_dates_to_be_confirmed(admin_client):
    trip = make_trip(admin_client, dates="September 20 – 23, 2027")
    add_checklist(admin_client, trip)
    by_hand = "Get the waiver signed"
    with SessionLocal() as db:
        db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == trip["id"], CRMAdvisorTask.title == by_hand).update({"due_date": "2027-05-05"})
        db.commit()
    set_dates(admin_client, trip, "Fall 2027")
    waiting = due_dates(trip["id"])
    assert waiting.pop(by_hand) == "2027-05-05"
    assert set(waiting.values()) == {None}
    set_dates(admin_client, trip, "October 14 – 17, 2027")
    after = due_dates(trip["id"])
    assert after["Call the guest before they travel"] == "2027-10-07"
    assert after["Check the balance has been paid"] == "2027-08-15"
    assert after[by_hand] == "2027-05-05"


def test_marival_bookings_follow_the_retreat_out_of_january(admin_client):
    slug = f"marival-{uuid.uuid4().hex[:8]}"
    january = [make_trip(admin_client, slug=slug, dates=d) for d in ("January 28 – 31, 2027", "Jan 28 – Jan 31, 2027", "2027-01-28 to 2027-01-31")]
    own_dates = make_trip(admin_client, slug=slug, dates="November 3 – 6, 2027")
    elsewhere = make_trip(admin_client, dates="January 28 – 31, 2027")
    with SessionLocal() as db:
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).delete()
        cohort = SanctuaryCohort(slug=slug, title="Marival", destination="PV", country="Mexico", dates="January 28 – 31, 2027", year=2027, season="Fall", duration="4 Days / 3 Nights", investment_starting="$2,450")
        db.add(cohort)
        db.commit()
        assert _move_marival_bookings(db, [slug]) == 0
        cohort.dates = "Fall 2027"
        db.commit()
        assert _move_marival_bookings(db, [slug]) == 3
        assert _move_marival_bookings(db, [slug]) == 0
    assert {trip_row(admin_client, t)["dates"] for t in january} == {"Fall 2027"}
    assert trip_row(admin_client, own_dates)["dates"] == "November 3 – 6, 2027"
    assert trip_row(admin_client, elsewhere)["dates"] == "January 28 – 31, 2027"


# ──── Pasted text ────

@pytest.mark.parametrize("text, paid", [
    ("Total: $4,900\nNot paid in full", None),
    ("Total: $4,900\nMust be paid in full by May 1", None),
    ("Total: $4,900\nThis isn’t paid in full yet", None),
    ("Total: $4,900\nPaid in full, thank you", 4900.0),
    ("Total: $4,900\nPayment paid in full", 4900.0),
    ("Total: $4,900\nDeposit paid: $900. Balance not paid in full", 900.0),
])
def test_paid_in_full_is_read_only_when_it_happened(text, paid):
    assert read_pasted_booking(text).get("amount_paid") == paid


@pytest.mark.parametrize("line, phone", [
    ("Phone: (713) 555-0199", "(713) 555-0199"), ("713-555-0199", "713-555-0199"), ("+1 713 555 0199", "+1 713 555 0199"),
    ("+52 322 123 4567", "+52 322 123 4567"), ("no number given", None),
])
def test_travel_dates_and_resort_names_are_not_the_guest(line, phone):
    read = read_pasted_booking(f"Resort Name: Marival Armony\nBooked 2027-10-14 to 2027-10-17\nGuest Name: Ann Lee\nann@example.com\n{line}")
    assert read["client_name"] == "Ann Lee"
    assert read.get("phone") == phone


