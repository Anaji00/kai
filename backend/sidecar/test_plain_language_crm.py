"""Everyday notes and questions, undo, the "Start here" list, the daily automations and the rewrite buttons."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.config import settings
from backend.database import SessionLocal
from backend.models import ActionDraft, SanctuaryCohort
from backend.services.auth_service import AdminPrincipal
from backend.sidecar.models import CRMAdvisorTask, CRMAutomationSetting, CRMClient, CRMTrip
from backend.sidecar.services import automations, rewriting
from backend.sidecar.services.guest_profile import office_today
from backend.sidecar.services.task_templates import TASK_TEMPLATES
from backend.sidecar.test_crm_review_fixes import CRM, make_trip, pay
from backend.sidecar.test_crm_round_three import approve, ask, record_counts, unique_name

COPILOT = "/api/v1/sidecar/copilot"
TODAY = office_today()


def days(count):
    return (TODAY + timedelta(days=count)).isoformat()


def window(start, length=4):
    return f"{days(start)} to {days(start + length)}"


def address():
    return f"{uuid.uuid4().hex[:10]}@guest-inbox.com"


@pytest.fixture()
def retreat():
    slug = f"plain-{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(SanctuaryCohort(slug=slug, title=f"Retreat {slug[-8:]}", destination="Test", country="Mexico", dates=window(40), year=2031, capacity_limit=14))
        db.commit()
    return slug


def book(client, slug, name, status, dates):
    trip = make_trip(client, name=name, email=address(), slug=slug, dates=dates, total=3000)
    edit(CRMTrip, trip["id"], status=status)
    return {**trip, "status": status}


@pytest.fixture()
def guest(admin_client, retreat):
    return book(admin_client, retreat, unique_name("Anna"), "CONFIRMED", window(40))


def about(trip):
    return {"client_id": trip["client_id"], "active_guest_name": trip["client_name"]}


def tell(client, trip, message):
    return ask(client, message, guest_context=about(trip), inline=True)


def steps_of(reply):
    return {s["tool_name"]: s["fields"] for s in (reply["form_fill_proposal"] or {}).get("steps") or []}


def row(model, record_id):
    with SessionLocal() as db:
        return db.get(model, record_id)


def edit(model, record_id, **values):
    with SessionLocal() as db:
        db.query(model).filter(model.id == record_id).update(values)
        db.commit()


# ──── Notes ────

def test_one_note_after_a_call_becomes_a_note_facts_and_a_task(admin_client, guest):
    note = "Called her, she's vegetarian and allergic to nuts, and she is seeking a roommate. Her passport expires May 2nd 2036. Remind me to call her tomorrow"
    reply = tell(admin_client, guest, note)
    steps = steps_of(reply)
    assert steps["log_client_activity"]["summary"] == note and steps["log_client_activity"]["activity_type"] == "CALL"
    assert steps["upsert_client"]["dietary_requirements"] == "Vegetarian, Allergic to nuts"
    assert steps["upsert_client"]["seeking_roommate"] is True and steps["upsert_client"]["passport_expiry"] == "2036-05-02"
    assert steps["create_advisor_task"]["title"] == f"Call {guest['client_name']}" and steps["create_advisor_task"]["due_date"] == days(1)
    assert row(CRMClient, guest["client_id"]).dietary_requirements in (None, "")  # nothing is saved yet

    shown = [line for step in reply["form_fill_proposal"]["steps"] for line in step["details"]]
    assert {"label": "Food and allergies", "value": "Vegetarian, Allergic to nuts"} in shown
    assert approve(admin_client, reply["form_fill_proposal"])["success"]
    saved = row(CRMClient, guest["client_id"])
    assert "nuts" in saved.dietary_requirements and saved.seeking_roommate and saved.passport_expiry == "2036-05-02"


@pytest.mark.parametrize("message, field, value", [
    ("change her phone to 832-555-0199", "phone", "832-555-0199"),
    ("She is coming with her sister Laura Bell", "companion_name", "Laura Bell"),
    ("she is not looking for a roommate", "seeking_roommate", False),
    ("passport expires 05/02/2036", "passport_expiry", "2036-05-02"),
    ("she has no allergies", "dietary_requirements", "No allergies"),
])
def test_a_fact_in_everyday_words(admin_client, guest, message, field, value):
    assert steps_of(tell(admin_client, guest, message))["upsert_client"][field] == value


def test_a_replaced_value_is_shown_beside_the_new_one(admin_client, guest):
    edit(CRMClient, guest["client_id"], phone="713-555-0100", dietary_requirements="Vegan")
    [step] = tell(admin_client, guest, "her new phone number is 832-555-0199")["form_fill_proposal"]["steps"]
    assert step["details"] == [{"label": "Phone", "value": "832-555-0199", "replaces": "713-555-0100"}]
    [step] = tell(admin_client, guest, "she is allergic to eggs")["form_fill_proposal"]["steps"]
    assert step["details"] == [{"label": "Food and allergies", "value": "Allergic to eggs", "added_to": "Vegan"}]


@pytest.mark.parametrize("other, message, field, value", [
    ("Lena Room", "she is allergic to eggs and she wants a quiet room", "dietary_requirements", "Allergic to eggs"),
    ("May Carter", "her passport expires May 2nd 2036", "passport_expiry", "2036-05-02"),
    ("Tessa New", "her new phone number is 832-555-0177", "phone", "832-555-0177"),
])
def test_an_everyday_word_is_not_another_guest(admin_client, retreat, guest, other, message, field, value):
    trip = book(admin_client, retreat, other, "CONFIRMED", window(40))
    edit(CRMClient, trip["client_id"], phone="832-555-0177")  # a couple may share one number
    step = steps_of(tell(admin_client, guest, message))["upsert_client"]
    assert step["client_id"] == guest["client_id"] and step[field] == value


def test_another_guest_named_in_the_note_is_still_meant(admin_client, retreat, guest):
    name = unique_name("Delphine")
    trip = book(admin_client, retreat, name, "CONFIRMED", window(40))
    for typed in (name, name.split()[1].lower()):
        assert steps_of(tell(admin_client, guest, f"called {typed}, she is vegan"))["upsert_client"]["client_id"] == trip["client_id"]


def test_two_facts_in_one_line_are_both_saved(admin_client, guest):
    steps = steps_of(tell(admin_client, guest, "Her new phone is 832-555-0142, flight is AA1234 landing at 2:15pm"))
    assert steps["upsert_client"]["phone"] == "832-555-0142"
    assert (steps["update_trip"]["flight_number"], steps["update_trip"]["arrival_time"]) == ("AA 1234", "2:15pm")
    assert "log_client_activity" not in steps


@pytest.mark.parametrize("message, diet", [
    ("she is allergic to nuts, eggs and milk, and she wants a quiet room", "Allergic to nuts, eggs and milk"),
    ("Called, allergic to shellfish and penicillin. Remind me Friday", "Allergic to shellfish and penicillin"),
])
def test_no_allergy_in_a_list_is_left_out(admin_client, guest, message, diet):
    steps = steps_of(tell(admin_client, guest, message))
    assert steps["upsert_client"]["dietary_requirements"] == diet and "log_client_activity" in steps


def test_a_request_inside_a_note_is_named_as_not_done(admin_client, guest):
    reply = tell(admin_client, guest, "Called her, she is vegan. Delete her booking")
    assert "Not done" in reply["response_text"] and "booking" in reply["response_text"]


@pytest.mark.parametrize("message", ["she promised to pay $500 next week", "She said she has not paid the $500 yet", "called, she will sign the waiver soon"])
def test_a_promise_is_kept_as_a_note_only(admin_client, guest, message):
    steps = steps_of(tell(admin_client, guest, message))
    assert "record_payment" not in steps and "toggle_client_compliance" not in steps


def test_a_box_keeps_loose_words_as_a_note_but_never_a_request(admin_client, guest):
    assert steps_of(tell(admin_client, guest, "loves the ocean, first time abroad"))["log_client_activity"]["activity_type"] == "NOTE"
    for request in ("please organise a cake", "teleport her to the beach?"):
        reply = tell(admin_client, guest, request)
        assert not reply["form_fill_proposal"] and "nothing was changed" in reply["response_text"]


def test_a_companion_with_the_name_of_another_guest_is_not_that_guest(admin_client, guest, retreat):
    other = book(admin_client, retreat, unique_name("Laura"), "CONFIRMED", window(40))
    fields = steps_of(tell(admin_client, guest, f"She is coming with her sister {other['client_name']}"))["upsert_client"]
    assert fields["client_id"] == guest["client_id"]


def test_a_new_inquiry_adds_a_guest_and_a_task_but_no_booking(admin_client, retreat):
    name, email = unique_name("Tom"), address()
    clients, trips = record_counts()
    reply = ask(admin_client, f"New inquiry from {name}, {email}, 713 555 0188, interested in {retreat}")
    assert record_counts() == (clients, trips)
    done = approve(admin_client, reply["form_fill_proposal"])
    assert done["success"] and record_counts() == (clients + 1, trips)
    with SessionLocal() as db:
        added = db.query(CRMClient).filter(CRMClient.email == email).one()
        assert (added.full_name, added.phone) == (name, "713 555 0188")
        assert db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == added.id).one().title.startswith(f"Reply to {name}")


def test_cancelling_in_a_note_cancels_nothing(admin_client, guest):
    reply = tell(admin_client, guest, "cancel her booking")
    assert not reply["form_fill_proposal"] and "have not cancelled" in reply["response_text"]
    assert row(CRMTrip, guest["id"]).status == guest["status"]


def test_the_packing_list_waits_for_approval(admin_client, guest):
    tell(admin_client, guest, "send her the packing list")
    with SessionLocal() as db:
        assert db.query(ActionDraft).filter(ActionDraft.target_entity_id == guest["id"], ActionDraft.type == "packing_dossier").one().status == "pending_review"


# ──── Questions ────

def test_answers_come_from_the_records(admin_client, guest, retreat):
    name = guest["client_name"]
    edit(CRMClient, guest["client_id"], dietary_requirements="Allergic to nuts", health_notes="Takes warfarin")
    needs = tell(admin_client, guest, "what does she still need?")["response_text"]
    assert name in needs and "Flight" in needs and "Signed waiver" in needs
    for question, expected in [
        ("who hasn't paid?", name), ("who is missing a flight?", name), ("Who still needs to sign the waiver?", name),
        ("who is allergic to nuts?", name), ("how many places are left?", "13 of 14"), ("how much money have we collected?", "Still to come"),
        ("who haven't we talked to lately?", name), ("who arrives next?", name),
    ]:
        reply = ask(admin_client, question, sanctuary_slug=retreat)
        assert expected in reply["response_text"], (question, reply["response_text"])
        assert not reply["form_fill_proposal"] and "warfarin" not in reply["response_text"]
    assert "Takes" not in ask(admin_client, "who has allergies?", sanctuary_slug=retreat)["response_text"]


def test_an_inquiry_is_not_counted_as_owing(admin_client, retreat):
    trip = book(admin_client, retreat, unique_name("Priya"), "INQUIRY", window(40))
    assert trip["client_name"] not in ask(admin_client, "who still owes money?", sanctuary_slug=retreat)["response_text"]


def test_help_is_given_in_plain_words(admin_client):
    assert "New guest" in ask(admin_client, "how do I add a guest?")["response_text"]
    assert "Who is missing a flight" in ask(admin_client, "What can you do?")["response_text"]


# ──── Undo ────

def undo(client, undo_id):
    return client.post(f"{COPILOT}/undo/{undo_id}")


def test_undo_puts_everything_back_once(admin_client, guest):
    edit(CRMClient, guest["client_id"], dietary_requirements="Vegan", phone="713-555-0100")
    done = approve(admin_client, tell(admin_client, guest, "Called her, she is allergic to eggs. Remind me to call her tomorrow")["form_fill_proposal"])
    assert "eggs" in row(CRMClient, guest["client_id"]).dietary_requirements
    assert undo(admin_client, done["undo_id"]).status_code == 200
    client = row(CRMClient, guest["client_id"])
    assert client.dietary_requirements == "Vegan" and client.phone == "713-555-0100"
    assert not [e for e in client.activity_log if "eggs" in str(e.get("summary"))]
    with SessionLocal() as db:
        assert not db.query(CRMAdvisorTask).filter(CRMAdvisorTask.client_id == client.id).count()
    assert undo(admin_client, done["undo_id"]).status_code == 409


def test_undo_never_overwrites_a_later_change(admin_client, guest):
    done = approve(admin_client, tell(admin_client, guest, "her new phone is 832-555-0199")["form_fill_proposal"])
    edit(CRMClient, guest["client_id"], phone="999-555-0000")
    refused = undo(admin_client, done["undo_id"])
    assert refused.status_code == 409 and "Someone has changed this" in refused.json()["detail"]
    assert row(CRMClient, guest["client_id"]).phone == "999-555-0000"


def test_undo_in_words(admin_client, guest):
    approve(admin_client, tell(admin_client, guest, "her new phone is 832-555-0199")["form_fill_proposal"])
    reply = tell(admin_client, guest, "undo that")
    assert reply["form_fill_proposal"]["requires_approval"]
    assert approve(admin_client, reply["form_fill_proposal"])["success"]
    assert row(CRMClient, guest["client_id"]).phone != "832-555-0199"


def test_money_and_a_lost_health_clearance_are_not_undone(admin_client, guest):
    assert approve(admin_client, tell(admin_client, guest, "she paid $100 by zelle")["form_fill_proposal"])["undo_id"] is None
    edit(CRMClient, guest["client_id"], medical_clearance_status="CLEARED")
    done = approve(admin_client, tell(admin_client, guest, "she is severely allergic to nuts")["form_fill_proposal"])
    if row(CRMClient, guest["client_id"]).medical_clearance_status != "CLEARED":
        assert done["undo_id"] is None


def test_an_old_change_cannot_be_undone(admin_client, guest):
    from backend.sidecar.models import CRMUndoEntry
    done = approve(admin_client, tell(admin_client, guest, "her new phone is 832-555-0199")["form_fill_proposal"])
    edit(CRMUndoEntry, done["undo_id"], created_at=datetime.now(timezone.utc) - timedelta(hours=25))
    assert undo(admin_client, done["undo_id"]).status_code == 404


# ──── Start here ────

def next_steps(client, trip):
    return [s for s in client.get(f"{CRM}/today").json()["next_steps"] if s.get("trip_id") == trip["id"]]


def test_one_line_asks_for_everything_and_leaves_once_written(admin_client, guest):
    ask_line = next(s for s in next_steps(admin_client, guest) if s["kind"] == "ask")
    assert {"flight", "waiver", "passport", "diet", "balance"} <= set(ask_line["ask_for"])
    written = admin_client.post(
        f"{CRM}/cohorts/{ask_line['sanctuary_slug']}/chaser-batch",
        json={"milestone": "CUSTOM", "trip_ids": [guest["id"]], "filter_missing": ask_line["ask_for"]},
    ).json()
    assert written["staged_count"] == 1
    letter = row(ActionDraft, written["drafts"][0]["draft_id"]).content
    assert "flight number" in letter and "medical" not in letter.lower() and "health" not in letter.lower()
    assert not [s for s in next_steps(admin_client, guest) if s["kind"] == "ask"]


# ──── Automations ────

def run(key, today=TODAY):
    with SessionLocal() as db:
        operator = AdminPrincipal(id="test", email="test@kaiwellnessretreats.com", full_name="Test", role="ADMIN")
        skip = [a.key for a in automations.AUTOMATIONS if a.key != key]
        return automations.run_automations(db, operator, today, skip=skip)


def drafts_about(target_id, *types):
    with SessionLocal() as db:
        return db.query(ActionDraft).filter(ActionDraft.target_entity_id == target_id, ActionDraft.type.in_(types)).all()


def titles(trip):
    with SessionLocal() as db:
        return {t.title: t.status for t in db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == trip["id"])}


def test_the_balance_is_asked_for_before_and_after_it_is_due(admin_client, retreat):
    trip = book(admin_client, retreat, unique_name("Bea"), "CONFIRMED", window(40))
    with SessionLocal() as db:
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == retreat).update({"final_payment_due_date": days(10)})
        db.commit()
    for _ in range(2):
        run("balance_letters")
    [letter] = drafts_about(trip["id"], "pre_departure_chaser")
    assert letter.status == "pending_review" and "is due on" in letter.content
    edit(ActionDraft, letter.id, status="approved")
    run("balance_letters", TODAY + timedelta(days=18))
    [_, late] = drafts_about(trip["id"], "pre_departure_chaser")
    assert "have not yet received" in late.content
    assert pay(admin_client, trip["id"], 3000).status_code == 200
    refused = admin_client.post(f"/api/v1/drafts/{late.id}/approve")
    assert refused.status_code == 409 and "has paid" in refused.json()["detail"]


def test_an_inquiry_gets_one_follow_up_unless_you_spoke(admin_client, retreat):
    quiet, spoke, fresh = (book(admin_client, retreat, unique_name(), "INQUIRY", window(40)) for _ in range(3))
    for trip in (quiet, spoke):
        edit(CRMTrip, trip["id"], created_at=datetime.now(timezone.utc) - timedelta(days=6))
    edit(CRMClient, spoke["client_id"], activity_log=[{"category": "CALL", "summary": "Spoke", "timestamp": datetime.now(timezone.utc).isoformat()}])
    for _ in range(2):
        run("inquiry_follow_ups")
    assert [len(drafts_about(t["id"], "inquiry_follow_up")) for t in (quiet, spoke, fresh)] == [1, 0, 0]
    edit(CRMTrip, quiet["id"], status="CONFIRMED")
    assert admin_client.post(f"/api/v1/drafts/{drafts_about(quiet['id'], 'inquiry_follow_up')[0].id}/approve").status_code == 409


def test_a_birthday_note_once_a_year_and_not_late(admin_client, guest):
    edit(CRMClient, guest["client_id"], date_of_birth=f"1980-{TODAY:%m-%d}")
    for _ in range(2):
        run("birthdays")
    [note] = drafts_about(guest["client_id"], "birthday_letter")
    assert "Happy birthday" in note.content
    edit(ActionDraft, note.id, created_at=datetime.now(timezone.utc) - timedelta(days=4))
    assert admin_client.post(f"/api/v1/drafts/{note.id}/approve").status_code == 409


def test_checklists_start_without_overdue_work_and_tick_themselves_off(admin_client, guest):
    run("before_checklist")
    added = titles(guest)
    assert "Get the waiver signed" not in added and "Call the guest before they travel" in added  # 75 days before has passed
    with SessionLocal() as db:
        db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == guest["id"], CRMAdvisorTask.title == "Call the guest before they travel").delete()
        db.add(CRMAdvisorTask(client_id=guest["client_id"], client_name=guest["client_name"], trip_id=guest["id"], title="Get the waiver signed", status="OPEN"))
        db.commit()
    run("before_checklist")
    run("tick_off")
    assert "Call the guest before they travel" not in titles(guest) and titles(guest)["Get the waiver signed"] == "OPEN"
    edit(CRMClient, guest["client_id"], waiver_status="SIGNED")
    run("tick_off")
    assert titles(guest)["Get the waiver signed"] == "DONE"


def test_after_a_retreat_only_people_who_travelled_get_the_checklist(admin_client, retreat):
    went = book(admin_client, retreat, unique_name(), "CONFIRMED", window(-6))
    asked = book(admin_client, retreat, unique_name(), "INQUIRY", window(-6))
    run("after_checklist")
    assert set(titles(went)) == {t.title for t in TASK_TEMPLATES[1].tasks} and not titles(asked)


def test_a_switched_off_automation_stays_off_in_the_daily_run(admin_client, guest, monkeypatch):
    monkeypatch.setattr(settings, "CRON_SECRET", "daily-run-secret")
    edit(CRMClient, guest["client_id"], date_of_birth=f"1980-{TODAY:%m-%d}")
    page = admin_client.patch(f"{CRM}/automations/birthdays", json={"enabled": False}).json()["automations"]
    assert next(a for a in page if a["key"] == "birthdays")["enabled"] is False
    try:
        from fastapi.testclient import TestClient
        from backend.main import app
        daily = TestClient(app).post(f"{CRM}/run-milestone-sweep", headers={"Authorization": "Bearer daily-run-secret"}, json={"dry_run": False})
        assert daily.status_code == 200, daily.text
        assert "birthdays" not in {r["key"] for r in daily.json()["automations"]} and not drafts_about(guest["client_id"], "birthday_letter")
        assert all("Did not finish" not in r["result"] for r in daily.json()["automations"])
    finally:
        with SessionLocal() as db:
            db.query(CRMAutomationSetting).delete()
            db.commit()
    assert admin_client.patch(f"{CRM}/automations/nonsense", json={"enabled": False}).status_code == 404


# ──── Rewriting ────

LETTER = "Subject: Your balance\n\nDear Anna,\n\nThe balance of $1,200.00 is due on March 3, 2031. Pay here: https://kai.example/pay\n\nWarmly,\nKareena"


@pytest.mark.parametrize("reply, kept", [
    ("Dear Anna,\n\nJust $1,200.00 left, due March 3, 2031: https://kai.example/pay\n\nWarmly,\nKareena", True),
    ("Dear Anna,\n\nJust $1,300.00 left, due March 3, 2031: https://kai.example/pay\n\nWarmly,\nKareena", False),
    ("Dear Anna,\n\nPlease pay soon.\n\nWarmly,\nKareena", False),
])
def test_a_rewrite_may_not_change_a_fact(admin_client, monkeypatch, reply, kept):
    monkeypatch.setattr(rewriting, "query_llm_chat", lambda **_: reply)
    res = admin_client.post(f"{COPILOT}/rewrite", json={"text": LETTER, "style": "shorter"})
    assert res.status_code == (200 if kept else 422)
    if kept:
        assert res.json()["text"].startswith("Subject: Your balance\n\nDear Anna")


def test_without_the_ai_service_the_text_is_kept(admin_client):
    assert admin_client.get(f"{COPILOT}/status").json() == {"ai_connected": False}
    assert admin_client.post(f"{COPILOT}/rewrite", json={"text": LETTER, "style": "warmer"}).status_code == 503


@pytest.mark.parametrize("message", ["show me {name}", "find {name}", "call her"])
def test_asking_for_a_guest_shows_where_they_stand(admin_client, guest, message):
    reply = tell(admin_client, guest, message.format(name=guest["client_name"]))
    assert guest["client_name"] in reply["response_text"] and "Phone:" in reply["response_text"] and "Still needed:" in reply["response_text"]
    assert steps_of(reply) == {}


@pytest.mark.parametrize("message, says", [("how many guests do we have", "confirmed and coming up"), ("what's happening this week", "next 7 days"), ("thanks", "welcome"), ("hello", "Hello")])
def test_small_everyday_questions_get_an_answer(admin_client, guest, message, says):
    assert says in ask(admin_client, message)["response_text"]
