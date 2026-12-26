"""Regression tests for Track 1, part 2: places, the payment ledger, vouchers and CRM sync."""
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.database import SessionLocal, init_db
from backend.main import app
from backend.models import Booking, SanctuaryCohort
from backend.sidecar.models import CRMClient, CRMTrip, StagingIntake, VendorSupplierRecord
from backend.sidecar.services import crm_client as crm_client_module
from backend.sidecar.services.cohort_capacity import occupied_places
from backend.sidecar.services.crm_ledger import compute_trip_paid, credited_to_date, set_trip_total
from backend.sidecar.services.reconciliation import parse_voucher_text
from backend.sidecar.test_crm_review_fixes import CRM, cancel, make_trip, pay, trip_row

init_db()


def make_cohort(capacity=2, status="OPEN"):
    slug = f"track1-{uuid.uuid4().hex[:8]}"
    with SessionLocal() as db:
        db.add(SanctuaryCohort(slug=slug, title=f"Retreat {slug}", destination="Test", country="Mexico", dates="Apr 1-5, 2027",
                               capacity_limit=capacity, spots_remaining=capacity, status=status))
        db.commit()
    return slug


def spots(slug):
    with SessionLocal() as db:
        return db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).one().spots_remaining


def book(client, slug, **extra):
    email = extra.pop("email", f"{uuid.uuid4().hex[:8]}@example.com")
    return client.post(f"{CRM}/trips", json={"client_name": "Place Holder", "client_email": email, "sanctuary_slug": slug,
                                             "total_investment": 5000, **extra})


def reserve(client, slug, email):
    return client.post(f"{CRM}/cohorts/{slug}/atomic-reserve", params={"full_name": "Reserve Guest", "email": email, "phone": "+15550100"})


def website_booking(slug, email, status="pending_review"):
    with SessionLocal() as db:
        db.add(Booking(reference_code=f"KAI-{uuid.uuid4().hex[:8].upper()}", retreat_id=slug, retreat_title="T", full_name="Web Guest",
                       email=email, phone="+15550100", room_preference="suite", movement_experience="all", passport_valid="yes", status=status))
        db.commit()


# ──── Places ────

def test_a_full_retreat_takes_no_more_bookings(admin_client):
    slug = make_cohort(2)
    assert book(admin_client, slug).status_code == 200
    assert book(admin_client, slug.upper()).status_code == 200  # the same retreat, typed differently
    assert spots(slug) == 0
    assert book(admin_client, slug).status_code == 409
    assert book(admin_client, slug, waitlist=True).json()["trip"]["status"] == "WAITLIST"


def test_a_website_booking_holds_a_place_until_its_guest_has_a_trip(admin_client):
    slug, email = make_cohort(1), f"{uuid.uuid4().hex[:8]}@example.com"
    website_booking(slug, email)
    assert book(admin_client, slug).status_code == 409
    assert book(admin_client, slug, email=email).status_code == 200
    with SessionLocal() as db:
        assert occupied_places(db, slug) == 1


@pytest.mark.parametrize("status", ["POSTPONED_FORCE_MAJEURE", "CANCELLED", "CLOSED"])
def test_a_closed_retreat_takes_no_reservations(admin_client, status):
    slug = make_cohort(5, status)
    assert reserve(admin_client, slug, "closed@example.com").status_code == 409
    assert book(admin_client, slug).status_code == 409


def test_a_waitlisted_guest_can_be_promoted_when_a_place_opens(admin_client):
    slug, email = make_cohort(1), f"{uuid.uuid4().hex[:8]}@example.com"
    held = book(admin_client, slug).json()["trip"]
    first = reserve(admin_client, slug, email).json()
    assert first["status"] == "WAITLIST" and first["waitlist_position"] == 1
    assert reserve(admin_client, slug, email).json()["waitlist_position"] == 1
    promote = lambda: admin_client.post(f"{CRM}/cohorts/{slug}/promote-waitlist", json={})
    assert promote().status_code == 409
    assert admin_client.patch(f"{CRM}/trips/{held['id']}/itinerary", json={"status": "CANCELLED"}).status_code == 200
    assert spots(slug) == 1
    res = promote()
    assert res.status_code == 200 and res.json()["spots_remaining"] == 0
    with SessionLocal() as db:
        assert db.query(StagingIntake).filter(StagingIntake.id == first["intake_id"]).one().status == "CONFIRMED_IN_CRM"


def test_a_bulk_change_cannot_promote_from_the_waitlist(admin_client):
    slug = make_cohort(5)
    trip = book(admin_client, slug, waitlist=True).json()["trip"]
    res = admin_client.post(f"{CRM}/trips/bulk-action", json={"trip_ids": [trip["id"]], "action": "update_status", "value": "CONFIRMED"}).json()
    assert res["affected_count"] == 0 and "waitlist" in res["skipped"][0]["reason"].lower()


def test_a_cancelled_trip_cannot_come_back_into_a_full_retreat(admin_client):
    slug = make_cohort(1)
    trip = book(admin_client, slug).json()["trip"]
    url = f"{CRM}/trips/{trip['id']}/itinerary"
    assert admin_client.patch(url, json={"status": "CANCELLED"}).status_code == 200
    assert book(admin_client, slug).status_code == 200
    assert admin_client.patch(url, json={"status": "CONFIRMED"}).status_code == 409
    assert trip_row(admin_client, trip)["status"] == "CANCELLED"


def test_a_trip_cannot_move_into_a_full_retreat(admin_client):
    full, other = make_cohort(1), make_cohort(3)
    book(admin_client, full)
    trip = book(admin_client, other).json()["trip"]
    assert admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"sanctuary_slug": full}).status_code == 409
    assert trip_row(admin_client, trip)["sanctuary_slug"] == other


def test_simultaneous_bookings_never_exceed_the_capacity(admin_client):
    slug = make_cohort(3)
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: book(admin_client, slug).status_code, range(8)))
    assert codes.count(200) == 3 and set(codes) == {200, 409}


# ──── Ledger ────

def test_an_uneven_first_payment_keeps_the_contract_deposit(admin_client):
    trip = book(admin_client, f"solo-{uuid.uuid4().hex[:6]}", initial_amount_paid=700, transaction_reference="VAX #1").json()["trip"]
    row = trip_row(admin_client, trip)
    assert (row["deposit_amount"], row["paid_amount"], row["final_balance"], row["deposit_status"]) == (1500, 700, 4300, "PARTIALLY_PAID")


def legacy_trip(client, paid=2000.0, settled=False):
    trip = make_trip(client)
    with SessionLocal() as db:
        row = db.get(CRMTrip, trip["id"])
        row.payment_history = []
        row.deposit_status, row.status = "PAID", "CONFIRMED"
        row.final_balance = 0 if settled else 5000 - paid
        row.final_balance_status = "SETTLED_IN_FULL" if settled else "SCHEDULED"
        db.commit()
    return trip


def test_a_payment_on_an_old_trip_keeps_the_money_paid_before(admin_client):
    trip = legacy_trip(admin_client)
    res = pay(admin_client, trip["id"], 500, "NEW-1")
    assert res.status_code == 200, res.text
    assert res.json()["total_paid"] == 2500 and res.json()["remaining_balance"] == 2500


def test_a_price_rise_on_a_settled_old_trip_reopens_the_balance(admin_client):
    trip = legacy_trip(admin_client, settled=True)
    with SessionLocal() as db:
        row = db.get(CRMTrip, trip["id"])
        assert set_trip_total(row, 6000) == 1000
        assert (compute_trip_paid(row), row.status) == (5000, "DEPOSIT_PAID")


def test_a_second_cancellation_does_not_credit_the_same_money_again(admin_client):
    trip = make_trip(admin_client)
    pay(admin_client, trip["id"], 1500, "DEP-1")
    first = cancel(admin_client, trip).json()
    assert first["concierge_credit"] == 1000
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "CONFIRMED"})
    second = cancel(admin_client, trip).json()
    assert second["cash_refund"] + second["concierge_credit"] == 0
    with SessionLocal() as db:
        assert credited_to_date(db.get(CRMTrip, trip["id"])) == 1000


def test_cancelling_a_frozen_trip_voids_its_voucher(admin_client):
    trip = make_trip(admin_client)
    pay(admin_client, trip["id"], 1500, "DEP-2")
    freeze = lambda: admin_client.post(f"{CRM}/trips/{trip['id']}/emergency-medical-freeze", json={"reason": "Test"})
    code = freeze().json()["credit_voucher_code"]
    assert freeze().json()["credit_voucher_code"] == code
    assert code in cancel(admin_client, trip).json()["policy_note"]
    assert freeze().status_code == 409


@pytest.mark.parametrize("payment", [
    {"amount": 0.001}, {"amount": 100, "currency": "USD", "fx_rate": 1.2}, {"amount": 1, "currency": "MXN", "fx_rate": 0.0001}, {"amount": "abc"},
])
def test_a_payment_that_makes_no_sense_is_refused(admin_client, payment):
    trip = make_trip(admin_client)
    assert admin_client.post(f"{CRM}/trips/{trip['id']}/payments", json=payment).status_code == 422


def test_an_exchange_rate_keeps_its_precision(admin_client):
    trip = make_trip(admin_client)
    res = admin_client.post(f"{CRM}/trips/{trip['id']}/payments", json={"amount": 1000, "currency": "MXN", "fx_rate": 0.05432167})
    assert res.status_code == 200, res.text
    detail = admin_client.get(f"{CRM}/trips/{trip['id']}").json()["trip"]
    assert detail["payment_history"][0]["fx_rate"] == 0.05432167
    assert (detail["paid_amount"], detail["balance_due"]) == (54.32, 4945.68)


@pytest.mark.parametrize("total", ["abc", -5, 0, 1e9, 1400])
def test_a_price_below_what_was_paid_or_unreadable_is_refused(admin_client, total):
    trip = make_trip(admin_client)
    pay(admin_client, trip["id"], 1500, "DEP-3")
    assert admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"total_investment": total}).status_code == 422


def test_a_postponed_trip_owes_nothing_and_takes_no_payment(admin_client):
    slug = make_cohort(4)
    trip = book(admin_client, slug).json()["trip"]
    assert admin_client.post(f"{CRM}/cohorts/{slug}/force-majeure-postponement").status_code == 200
    assert trip_row(admin_client, trip)["final_balance"] == 0
    assert pay(admin_client, trip["id"], 100, "LATE").status_code == 409


def test_a_commission_paid_after_a_price_change_copies_the_new_amount(admin_client):
    entry = admin_client.post(f"{CRM}/commissions", json={"client_name": "C", "gross_booking_amount": 1000, "commission_rate_pct": 10}).json()["entry"]
    res = admin_client.patch(f"{CRM}/commissions/{entry['id']}", json={"gross_booking_amount": 2000, "status": "PAID"}).json()["entry"]
    assert (res["expected_commission"], res["received_commission"]) == (200, 200)


def test_mild_discomfort_is_not_written_up_as_an_emergency(admin_client):
    res = admin_client.post(f"{CRM}/somatic-pulse/thermal-shock-escalation", json={
        "client_name": "Mild", "spo2_percent": 98, "core_temp_c": 36.6, "shivering_duration_minutes": 3, "resting_hr_bpm": 70, "reported_symptoms": "chilly"})
    assert res.json()["is_critical_thermal_shock"] is False
    drafts = admin_client.get("/api/v1/drafts").json()
    text = next(d["content"] for d in (drafts if isinstance(drafts, list) else drafts["drafts"]) if d["id"] == res.json()["draft_id"])
    assert "CRITICAL CLINICAL" not in text and "oxygen until" not in text


# ──── Vouchers ────

@pytest.mark.parametrize("text, check_in, check_out, total, currency", [
    ("", None, None, None, None),
    ("Booked 01/02/2027. Check-in: 04/01/2027 Check-out: 04/05/2027 Deposit $500 Total: $12400.00", "04/01/2027", "04/05/2027", 12400.0, "USD"),
    ("Nightly rate $310.50, 4 nights. Subtotal $1,242. Grand Total: MXN 24,500.75", None, None, 24500.75, "MXN"),
    ("Total nights: 4. Total price CA$3,250", None, None, 3250.0, "CAD"),
    ("Total 8,000 CHF", None, None, 8000.0, "CHF"),
    ("Arrival 1 April 2027, departure April 5, 2027", "1 April 2027", "April 5, 2027", None, None),
])
def test_a_voucher_reports_only_what_it_says(text, check_in, check_out, total, currency):
    found = parse_voucher_text(text)
    assert (found["check_in"], found["check_out"], found["total_amount"], found["currency"]) == (check_in, check_out, total, currency)


# ──── CRM sync ────

def test_a_failed_sync_leaves_the_intake_waiting(admin_client, monkeypatch):
    ref = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        intake = StagingIntake(source_ref=ref, client_name="Sync Fail", email=f"{ref}@example.com", phone="+1", sanctuary_slug=f"s-{ref}",
                               room_tier="Suite", clinical_profile={}, status="PENDING_APPROVAL")
        db.add(intake)
        db.commit()
        intake_id = intake.id
    from backend.sidecar.services import crm_ledger
    url = f"/api/v1/sidecar/intakes/{intake_id}/crm-commit"
    with monkeypatch.context() as broken:
        broken.setattr(crm_ledger, "refresh_client_totals", lambda *a: (_ for _ in ()).throw(RuntimeError("database down")))
        with pytest.raises(RuntimeError):
            admin_client.post(url, json={})
    with SessionLocal() as db:
        assert db.get(StagingIntake, intake_id).status == "PENDING_APPROVAL"
        assert not db.query(CRMClient).filter(CRMClient.email == f"{ref}@example.com").count()

    with ThreadPoolExecutor(4) as pool:
        trips = {r.json()["crm_trip_id"] for r in pool.map(lambda _: admin_client.post(url, json={}), range(4))}
    assert len(trips) == 1
    with SessionLocal() as db:
        assert db.query(CRMTrip).filter(CRMTrip.client_email == f"{ref}@example.com").count() == 1


def test_a_supplier_is_saved_once_and_keeps_its_code():
    name = f"Supplier {uuid.uuid4().hex[:6]}"
    sync = lambda db, **kw: crm_client_module.crm_client.sync_supplier_to_crm(name=name, category="LODGING_VILLA", sanctuary_slug="all", db=db, **kw)
    with SessionLocal() as db:
        first = sync(db, phone="+1")["supplier_code"]
        again = sync(db, email="x@example.com")
        assert again["supplier_code"] == first and again["record"].phone == "+1" and again["record"].email == "x@example.com"
        assert db.query(VendorSupplierRecord).filter(VendorSupplierRecord.name == name).count() == 1
        db.rollback()


# ──── The public site's count, and changing a retreat's capacity ────

def public_places_of(client, slug):
    res = client.get("/api/v1/retreats/availability")
    assert res.status_code == 200 and "s-maxage" in res.headers["cache-control"]
    row = next(r for r in res.json() if r["id"] == slug)
    single = client.get(f"/api/v1/retreats/{slug}/availability").json()
    assert (single["spotsTotal"], single["spotsRemaining"], single["status"]) == (row["spotsTotal"], row["spotsRemaining"], row["status"])
    return row["spotsTotal"], row["spotsRemaining"], row["status"]


def crm_cohort(client, slug):
    return next(c for c in client.get(f"{CRM}/cohorts").json() if c["slug"] == slug)


def set_capacity(client, slug, capacity):
    return client.patch(f"{CRM}/cohorts/{slug}", json={"capacity_limit": capacity})


@pytest.fixture
def cozumel(admin_client):
    """The open catalog retreat, put back as it was afterwards."""
    slug = "cozumel-2027"
    before = crm_cohort(admin_client, slug)
    yield slug, before["places_taken"]
    assert admin_client.patch(f"{CRM}/cohorts/{slug}", json={"capacity_limit": before["capacity_limit"], "status": before["status"]}).status_code == 200


def test_the_public_site_counts_guests_added_by_staff(admin_client, cozumel):
    slug, taken = cozumel
    assert set_capacity(admin_client, slug, taken + 5).status_code == 200
    assert public_places_of(admin_client, slug) == (taken + 5, 5, "open")

    email = f"{uuid.uuid4().hex[:8]}@example.com"
    website_booking(slug, email)
    assert public_places_of(admin_client, slug)[1:] == (4, "open")
    assert book(admin_client, slug, email=email).status_code == 200  # the same guest is not counted twice
    assert public_places_of(admin_client, slug)[1:] == (4, "open")
    assert book(admin_client, slug).status_code == 200
    assert public_places_of(admin_client, slug)[1:] == (3, "few-spots")
    assert crm_cohort(admin_client, slug)["spots_remaining"] == 3

    bar = next(c for c in admin_client.get("/api/v1/sidecar/intakes/telemetry/cohorts").json() if c["slug"] == slug)
    assert (bar["remaining_spots"], bar["capacity_limit"], bar["staged_count"] + bar["crm_confirmed_count"]) == (3, taken + 5, taken + 2)


def test_a_closed_retreat_shows_no_places_on_the_public_site(admin_client, cozumel):
    slug, taken = cozumel
    res = admin_client.patch(f"{CRM}/cohorts/{slug}", json={"capacity_limit": taken + 5, "status": "POSTPONED"})
    assert res.status_code == 200
    assert public_places_of(admin_client, slug)[1:] == (0, "waitlist")
    assert slug not in [c["slug"] for c in admin_client.get("/api/v1/sidecar/intakes/telemetry/cohorts").json()]


def test_raising_the_capacity_opens_a_full_retreat(admin_client):
    slug = make_cohort(1)
    assert reserve(admin_client, slug, f"{uuid.uuid4().hex[:8]}@example.com").json()["spots_remaining"] == 0
    assert crm_cohort(admin_client, slug)["status"] == "WAITLIST"
    assert book(admin_client, slug).status_code == 409

    cohort = set_capacity(admin_client, slug, 3).json()["cohort"]
    assert (cohort["capacity_limit"], cohort["spots_remaining"], cohort["status"]) == (3, 2, "OPEN")
    assert spots(slug) == 2
    assert book(admin_client, slug).status_code == 200


def test_lowering_the_capacity_keeps_guests_but_takes_no_more(admin_client):
    slug = make_cohort(5)
    trips = [book(admin_client, slug).json()["trip"] for _ in range(3)]
    cohort = set_capacity(admin_client, slug, 2).json()["cohort"]
    assert (cohort["places_taken"], cohort["spots_remaining"], cohort["confirmed_count"]) == (3, 0, 3)
    assert book(admin_client, slug).status_code == 409
    assert cancel(admin_client, trips[0]).status_code == 200
    assert book(admin_client, slug).status_code == 409  # 2 of 2 are still taken


@pytest.mark.parametrize("capacity", [0, -1, 201, "many"])
def test_an_impossible_capacity_is_refused(admin_client, capacity):
    slug = make_cohort(2)
    assert set_capacity(admin_client, slug, capacity).status_code == 422
    assert crm_cohort(admin_client, slug)["capacity_limit"] == 2


def test_changing_the_capacity_needs_a_staff_login():
    assert set_capacity(TestClient(app), make_cohort(2), 9).status_code in (401, 403)
