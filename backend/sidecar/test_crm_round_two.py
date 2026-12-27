"""Regression tests for the second CRM review: roster data, passports, merges, batch actions and the Today page."""
import uuid
from datetime import date, timedelta

import pytest

from backend.database import SessionLocal
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip
from backend.sidecar.services import guest_profile
from backend.sidecar.services.guest_profile import (
    next_birthday,
    office_today,
    parse_date,
    parse_trip_window,
    passport_status,
    trim_activity_log,
)
from backend.sidecar.test_crm_review_fixes import CRM, make_trip, pay, trip_row

ACTION = "/api/v1/sidecar/copilot/execute-action"


def run_action(client, form_type, fields, **extra):
    res = client.post(ACTION, json={"form_type": form_type, "action_type": form_type, "fields": fields, **extra})
    assert res.status_code == 200, res.text
    return res.json()


def guest(client, client_id):
    return client.get(f"{CRM}/clients/{client_id}").json()


def dates_in(days, nights=3):
    start = office_today() + timedelta(days=days)
    return f"{start.isoformat()} to {(start + timedelta(days=nights)).isoformat()}"


# ──── Dates and passports ────

@pytest.mark.parametrize("text, start, end", [
    ("Jan 28–31, 2027", date(2027, 1, 28), date(2027, 1, 31)),
    ("May 28 – Jun 2, 2027", date(2027, 5, 28), date(2027, 6, 2)),
    ("2027-01-28 to 2027-01-31", date(2027, 1, 28), date(2027, 1, 31)),
    ("Oct 10-15, 2027", date(2027, 10, 10), date(2027, 10, 15)),
    ("Dates Flexible / TBA", None, None),
    (None, None, None),
])
def test_trip_dates_are_read_as_a_window(text, start, end):
    assert parse_trip_window(text) == (start, end)


def test_typed_dates_and_leap_birthdays():
    assert parse_date("05/01/2030") == parse_date("2030-05-01") == parse_date("May 1, 2030") == date(2030, 5, 1)
    assert parse_date("2030-13-40") is None
    assert next_birthday("2000-02-29", date(2027, 2, 1)) == date(2027, 3, 1)
    assert next_birthday("1990-01-02", date(2026, 12, 30)) == date(2027, 1, 2)


@pytest.mark.parametrize("expiry, stored_ok, expected", [
    (None, True, "MISSING"),
    (None, False, "REJECTED"),
    ("not a date", True, "MISSING"),
    ("2026-12-01", True, "EXPIRED"),
    ("2027-05-01", True, "TOO_SHORT"),
    ("2027-07-05", True, "TOO_SHORT"),
    ("2032-01-01", False, "REJECTED"),
    ("2032-01-01", True, "VALID"),
])
def test_passport_status_comes_from_the_expiry_date(expiry, stored_ok, expected):
    client = CRMClient(passport_expiry=expiry, passport_valid_6mo=stored_ok)
    trip = CRMTrip(dates="Jan 28–31, 2027", status="CONFIRMED")
    assert passport_status(client, [trip], date(2026, 12, 22)) == expected


def test_editing_the_expiry_updates_the_passport_and_a_missing_one_is_not_ready(admin_client):
    trip = make_trip(admin_client, dates=dates_in(40))
    assert guest(admin_client, trip["client_id"])["client"]["passport_status"] == "MISSING"
    assert "Passport Expiry Date" in trip_row(admin_client, trip)["missing_items"]

    def set_expiry(value):
        admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"passport_expiry": value})
        return guest(admin_client, trip["client_id"])["client"]

    assert set_expiry(dates_in(60)[:10])["passport_valid_6mo"] is False
    renewed = set_expiry("2040-01-01")
    assert (renewed["passport_status"], renewed["passport_valid_6mo"]) == ("VALID", True)


# ──── Guest profile ────

def test_guest_detail_returns_what_the_edit_form_saves(admin_client):
    trip = make_trip(admin_client)
    saved = {"date_of_birth": "1990-04-02", "passport_number": "X123", "passport_issuing_country": "Canada"}
    admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json=saved)
    detail = guest(admin_client, trip["client_id"])["client"]
    assert {k: detail[k] for k in saved} == saved


def test_adding_a_guest_never_overwrites_an_existing_one(admin_client):
    trip = make_trip(admin_client, name="Ana Original")
    body = {"full_name": "Someone Else", "email": trip["client_email"], "tags": ["VIP"]}
    refused = admin_client.post(f"{CRM}/clients", json={**body, "create_only": True})
    assert refused.status_code == 409 and "Ana Original" in refused.json()["detail"]
    assert guest(admin_client, trip["client_id"])["client"]["full_name"] == "Ana Original"
    assert admin_client.post(f"{CRM}/clients", json=body).json()["is_new"] is False


def test_a_logged_call_appears_once_and_sets_last_contact(admin_client):
    trip = make_trip(admin_client)
    before = guest(admin_client, trip["client_id"])
    assert before["history"]["last_contacted_at"] is None
    admin_client.post(f"{CRM}/clients/{trip['client_id']}/activities", json={"category": "NOTE", "summary": "Prefers aisle"})
    assert guest(admin_client, trip["client_id"])["history"]["last_contacted_at"] is None
    admin_client.post(f"{CRM}/clients/{trip['client_id']}/activities", json={"category": "CALL", "summary": "Spoke about flights"})
    after = guest(admin_client, trip["client_id"])
    assert [a["summary"] for a in after["activities"]].count("Spoke about flights") == 1
    assert after["history"]["last_contacted_at"]


def test_history_separates_past_and_next_trips(admin_client):
    trip = make_trip(admin_client, dates=dates_in(-30), slug="past-" + uuid.uuid4().hex[:6])
    make_trip(admin_client, email=trip["client_email"], dates=dates_in(50))
    cancelled = make_trip(admin_client, email=trip["client_email"], dates=dates_in(10))
    admin_client.patch(f"{CRM}/trips/{cancelled['id']}/itinerary", json={"status": "CANCELLED"})
    history = guest(admin_client, trip["client_id"])["history"]
    assert history["last_travelled_on"] == (office_today() - timedelta(days=27)).isoformat()
    assert history["next_trip_on"] == (office_today() + timedelta(days=50)).isoformat()


def test_old_staff_notes_survive_the_activity_limit():
    automatic = [{"id": n, "direction": "OUTBOUND", "operator_name": "Kareena"} for n in range(150)]
    note = {"id": "note", "operator_name": "Kareena", "category": "NOTE"}
    trimmed = trim_activity_log([*automatic, note])
    assert len(trimmed) == 101 and trimmed[-1] is note


# ──── Trips and money ────

def test_saving_a_guest_again_keeps_the_fields_that_were_not_sent(admin_client):
    email = f"keep-{uuid.uuid4().hex[:8]}@example.com"
    body = {"full_name": "Keep Fields", "email": email}
    admin_client.post(f"{CRM}/clients", json={**body, "passport_issuing_country": "Canada", "movement_experience": "advanced"})
    client_id = admin_client.post(f"{CRM}/clients", json={**body, "phone": "7135550101"}).json()["client"]["id"]
    saved = guest(admin_client, client_id)["client"]
    assert (saved["passport_issuing_country"], saved["movement_experience"]) == ("Canada", "advanced")


def test_an_empty_itinerary_stays_empty_and_trips_carry_real_dates(admin_client):
    trip = make_trip(admin_client, dates="Jan 28–31, 2027", itinerary_blocks=[])
    assert admin_client.get(f"{CRM}/trips/{trip['id']}").json()["trip"]["itinerary_blocks"] == []
    for row in (trip_row(admin_client, trip), guest(admin_client, trip["client_id"])["trips"][0]):
        assert (row["starts_on"], row["ends_on"]) == ("2027-01-28", "2027-01-31")


def test_the_kitchen_list_asks_about_unknown_diets_and_skips_the_waitlist(admin_client):
    trip = make_trip(admin_client)
    waiting = make_trip(admin_client, slug=trip["sanctuary_slug"])
    db = SessionLocal()
    db.query(CRMTrip).filter(CRMTrip.id == waiting["id"]).update({"status": "WAITLIST"})
    db.commit()
    db.close()
    manifest = admin_client.get(f"{CRM}/sanctuaries/{trip['sanctuary_slug']}/dietary-manifest").json()
    assert [g["guest_name"] for g in manifest["guests"]] == [trip["client_name"]]
    assert manifest["guests"][0]["clinical_flags"] == ["DIET_NOT_PROVIDED"]


def test_changing_a_price_keeps_what_was_paid(admin_client):
    trip = make_trip(admin_client, total=5000)
    assert pay(admin_client, trip["id"], 2000, ref=uuid.uuid4().hex).status_code == 200
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"total_investment": 6000})
    row = trip_row(admin_client, trip)
    assert (row["paid_amount"], row["final_balance"], row["deposit_amount"]) == (2000, 4000, 1500)


def test_a_paid_guest_is_cancelled_only_through_the_refund_policy(admin_client):
    trip = make_trip(admin_client)
    unpaid = make_trip(admin_client, slug=trip["sanctuary_slug"])
    pay(admin_client, trip["id"], 1000, ref=uuid.uuid4().hex)
    assert admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "CANCELLED"}).status_code == 409
    bulk = admin_client.post(f"{CRM}/trips/bulk-action", json={"trip_ids": [trip["id"], unpaid["id"]], "action": "update_status", "value": "CANCELLED"}).json()
    assert bulk["affected_count"] == 1
    assert [s["trip_id"] for s in bulk["skipped"]] == [trip["id"]]
    assert trip_row(admin_client, trip)["status"] != "CANCELLED"
    assert trip_row(admin_client, unpaid)["status"] == "CANCELLED"


def test_reopening_a_commission_clears_the_payment(admin_client):
    entry = admin_client.post(f"{CRM}/commissions", json={"client_name": "Ana", "gross_booking_amount": 1000, "status": "PAID"}).json()["entry"]
    assert entry["received_commission"] == 145  # 14.5%, the rate the CRM shows for package bookings
    reopened = admin_client.patch(f"{CRM}/commissions/{entry['id']}", json={"status": "INVOICED"}).json()["entry"]
    assert reopened["received_commission"] == 0


# ──── Assistant and batch actions ────

@pytest.mark.parametrize("operation", ["settle all balances", "mark all waivers signed"])
def test_payments_and_waivers_need_selected_guests(admin_client, operation):
    chosen, other = make_trip(admin_client), make_trip(admin_client)
    for fields in ({}, {"sanctuary_slug": other["sanctuary_slug"]}):
        assert run_action(admin_client, "batch_crm_update", {"batch_operation": operation, **fields})["success"] is False
    assert trip_row(admin_client, other)["paid_amount"] == 0

    done = run_action(admin_client, "batch_crm_update", {"batch_operation": operation, "trip_ids": [chosen["id"]]})
    assert done["changes"]["updated_records"] == 1
    if "settle" in operation:
        assert trip_row(admin_client, chosen)["final_balance"] == 0
        assert trip_row(admin_client, other)["final_balance"] == 5000
    else:
        assert guest(admin_client, chosen["client_id"])["client"]["waiver_status"] == "SIGNED"
        assert guest(admin_client, other["client_id"])["client"]["waiver_status"] == "PENDING"


def test_splitting_a_folio_records_no_payment_for_the_companion(admin_client):
    trip = make_trip(admin_client, name="Split Primary", total=8000)
    pay(admin_client, trip["id"], 1000, ref=uuid.uuid4().hex)
    email = f"mate-{uuid.uuid4().hex[:6]}@example.com"
    run_action(admin_client, "split_companion_folio", {"primary_name": "Split Primary", "companion_name": "Room Mate", "companion_email": email}, target_id=trip["id"])
    mine = trip_row(admin_client, trip)
    theirs = next(r for r in admin_client.get(f"{CRM}/trips", params={"sanctuary": trip["sanctuary_slug"]}).json() if r["client_email"] == email)
    assert (mine["total_investment"], mine["paid_amount"], mine["final_balance"]) == (4000, 1000, 3000)
    assert (theirs["paid_amount"], theirs["final_balance"], theirs["status"]) == (0, 4000, "PROPOSED_ITINERARY")


def test_pasted_text_adds_to_known_allergies_and_invents_no_deposit(admin_client):
    email = f"paste-{uuid.uuid4().hex[:6]}@example.com"
    trip = make_trip(admin_client, email=email, name="Paste Guest")
    admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"dietary_requirements": "Severe peanut allergy"})
    run_action(admin_client, "smart_paste_extract", {"raw_text": f"Guest: Paste Guest {email} Package Total: $6,000.00 Nosara. Vegan please."})
    assert guest(admin_client, trip["client_id"])["client"]["dietary_requirements"] == "Severe peanut allergy; Vegan"
    pasted = next(t for t in guest(admin_client, trip["client_id"])["trips"] if t["total_investment"] == 6000)
    assert (pasted["paid_amount"], pasted["status"]) == (0, "PROPOSED_ITINERARY")


def test_the_assistant_never_invents_health_facts_or_approves_letters(admin_client):
    name = f"Row {uuid.uuid4().hex[:6]}"
    run_action(admin_client, "attendee_row", {"name": name, "email": f"{uuid.uuid4().hex[:8]}@example.com"})
    with SessionLocal() as db:
        row = db.query(CRMClient).filter(CRMClient.full_name == name).one()
        assert (row.health_notes, row.dietary_requirements, row.phone) == (None, None, None)
        db.add(ActionDraft(type="note", guest_name=name, content="Hi", status="pending_review"))
        db.commit()
    assert run_action(admin_client, "crm_mutation", {"action_subtype": "approve_records"})["success"] is False
    with SessionLocal() as db:
        assert db.query(ActionDraft).filter(ActionDraft.guest_name == name).one().status == "pending_review"


def test_an_unknown_vax_number_saves_nothing(admin_client):
    before = len(admin_client.get(f"{CRM}/clients", params={"limit": 1000}).json())
    assert run_action(admin_client, "vax_import", {"reservation_number": "10203040"})["success"] is False
    assert len(admin_client.get(f"{CRM}/clients", params={"limit": 1000}).json()) == before


def test_letters_are_not_sent_to_made_up_addresses(admin_client, monkeypatch):
    from backend.config import settings
    from backend.routers import drafts
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(drafts, "has_live_email_transport", lambda: True)
    monkeypatch.setattr(drafts, "send_email_with_smtp_fallback", lambda **_: pytest.fail("sent"))
    draft = ActionDraft(type="pre_departure_chaser", guest_name="No Email", recipient_email="no.email@kai-guest.com", content="Hi")
    with SessionLocal() as db, pytest.raises(RuntimeError, match="no real email"):
        drafts.execute_draft_dispatch(db, draft)


# ──── Reminders, duplicates and merges ────

def test_a_second_click_does_not_stage_a_second_reminder(admin_client):
    trip, other = make_trip(admin_client), make_trip(admin_client)
    for booking in (trip, other):
        admin_client.patch(f"{CRM}/trips/{booking['id']}/itinerary", json={"status": "CONFIRMED"})
    url = f"{CRM}/cohorts/{trip['sanctuary_slug']}/chaser-batch"
    assert admin_client.post(url, json={"milestone": "T-30"}).json()["staged_count"] == 1
    again = admin_client.post(url, json={"milestone": "T-30"}).json()
    assert (again["staged_count"], again["skipped_pending_count"]) == (0, 1)
    assert admin_client.post(url, json={"milestone": "T-14"}).json()["staged_count"] == 1
    assert admin_client.post(url, json={"milestone": "T-7", "trip_ids": [other["id"]]}).json()["staged_count"] == 0


def test_linked_companions_are_not_duplicates_and_merging_them_is_clean(admin_client):
    phone = "713" + str(uuid.uuid4().int)[:7]
    a, b = make_trip(admin_client, name="Zed Quill"), make_trip(admin_client, name="Mira Vossberg")
    ids = {a["client_id"], b["client_id"]}
    for trip in (a, b):
        admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"phone": phone})

    def found():
        pairs = admin_client.get(f"{CRM}/clients/duplicates").json()["pairs"]
        return next((p for p in pairs if {p["primary"]["id"], p["duplicate"]["id"]} == ids), None)

    assert found()["confidence_level"] == "LOW"
    admin_client.patch(f"{CRM}/clients/{a['client_id']}", json={"companion_id": b["client_id"], "companion_name": "Mira Vossberg"})
    assert found() is None

    admin_client.patch(f"{CRM}/clients/{b['client_id']}", json={
        "companion_id": a["client_id"], "date_of_birth": "1988-01-01",
        "passport_number": "P9", "passport_expiry": "2040-01-01", "passport_issuing_country": "France",
    })
    merged = admin_client.post(f"{CRM}/clients/merge", json={"primary_client_id": a["client_id"], "duplicate_client_id": b["client_id"]})
    assert merged.status_code == 200, merged.text
    kept = guest(admin_client, a["client_id"])["client"]
    assert kept["companion_id"] is None
    assert (kept["date_of_birth"], kept["passport_number"], kept["passport_issuing_country"]) == ("1988-01-01", "P9", "France")


# ──── Tasks and Today ────

def test_a_task_due_today_is_not_overdue_in_the_evening(admin_client, monkeypatch):
    from backend.sidecar.routers import crm_enhancements
    monkeypatch.setattr(crm_enhancements, "office_today", lambda: date(2027, 3, 1))
    task = admin_client.post(f"{CRM}/tasks", json={"title": "Call hotel"}).json()["task"]
    assert (task["due_date"], task["is_overdue"]) == ("2027-03-01", False)
    assert admin_client.post(f"{CRM}/tasks", json={"title": "Bad date", "due_date": "tomorrow"}).status_code == 422


def test_today_collects_what_needs_a_person(admin_client):
    slug = f"today-{uuid.uuid4().hex[:6]}"
    today = office_today()
    with SessionLocal() as db:
        db.add(SanctuaryCohort(slug=slug, title="Today Retreat", destination="Nosara", country="Costa Rica", dates=dates_in(20), final_payment_due_date=(today - timedelta(days=2)).isoformat()))
        db.commit()
    trip = make_trip(admin_client, name="Due Guest", slug=slug, dates=dates_in(20))
    quote = make_trip(admin_client, name="Only Quoted", slug=slug, dates=dates_in(20))
    away = make_trip(admin_client, name="On Site", slug=slug, dates=dates_in(-1))
    for booked in (trip, away):
        assert pay(admin_client, booked["id"], 1500, ref=uuid.uuid4().hex).status_code == 200
    admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"date_of_birth": f"1990-{(today + timedelta(days=3)):%m-%d}"})
    tasks = {}
    for label, days in {"overdue": -1, "today": 0, "soon": 3, "later": 30}.items():
        res = admin_client.post(f"{CRM}/tasks", json={"title": f"{label} {slug}", "due_date": (today + timedelta(days=days)).isoformat()})
        tasks[label] = res.json()["task"]["id"]

    body = admin_client.get(f"{CRM}/today").json()
    for label, task_id in tasks.items():
        assert task_id in [t["id"] for t in body["tasks"][label]]

    def names(key):
        return {r["client_name"] for r in body[key] if r.get("retreat", "").endswith(slug.replace("-", " ").title()) or key == "birthdays"}

    due = next(p for p in body["payments"] if p["trip_id"] == trip["id"])
    assert (due["kind"], due["amount"], due["days_until"]) == ("Balance", 3500, -2)
    assert "Due Guest" in names("arrivals") and "On Site" in names("on_retreat")
    assert "Due Guest" in names("missing_flights") and "Due Guest" in names("birthdays")
    assert next(p for p in body["passports"] if p["client_id"] == trip["client_id"])["blocks_travel"] is True
    assert not any(row.get("trip_id") == quote["id"] for key in ("payments", "arrivals", "missing_flights") for row in body[key])


def test_the_balance_is_due_60_days_before_a_retreat_without_its_own_deadline(admin_client):
    late, early, quote = (
        make_trip(admin_client, dates=dates_in(days), deposit_paid=deposit_paid)
        for days, deposit_paid in ((40, True), (120, True), (40, False))
    )
    rows = {p["trip_id"]: p for p in admin_client.get(f"{CRM}/today").json()["payments"]}
    assert (rows[late["id"]]["kind"], rows[late["id"]]["days_until"]) == ("Balance", -20)
    assert early["id"] not in rows and quote["id"] not in rows


def test_a_snoozed_task_returns_on_its_date(admin_client):
    task = admin_client.post(f"{CRM}/tasks", json={"title": "Snoozed task"}).json()["task"]
    url = f"{CRM}/tasks/{task['id']}"
    later = (office_today() + timedelta(days=2)).isoformat()

    def bucket():
        tasks = admin_client.get(f"{CRM}/today").json()["tasks"]
        return next(name for name, rows in tasks.items() if task["id"] in [t["id"] for t in rows])

    admin_client.patch(url, json={"status": "SNOOZED", "due_date": later})
    assert bucket() == "later"
    admin_client.patch(url, json={"due_date": office_today().isoformat()})
    assert bucket() == "today"
    admin_client.patch(url, json={"due_date": None})
    assert bucket() == "later"


def test_today_needs_a_signed_in_operator(admin_client):
    from fastapi.testclient import TestClient
    assert TestClient(admin_client.app).get(f"{CRM}/today").status_code == 401


def test_office_day_is_not_the_utc_day(monkeypatch):
    from datetime import datetime, timezone

    class LateEvening(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 2, 3, 0, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(guest_profile, "datetime", LateEvening)
    assert office_today() == date(2027, 1, 1)
