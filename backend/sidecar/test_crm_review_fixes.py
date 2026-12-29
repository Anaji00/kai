"""Regression tests for the December 2026 CRM review: safety, privacy, money, email, locking and audit."""
import multiprocessing
import uuid
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from backend.sidecar.services.guest_safety import CONFIRM_ALLERGY, RED_ALERT, allergy_level, discloses_nothing, triage_flags

CRM = "/api/v1/sidecar/crm"


def make_trip(client, email=None, total=5000, slug=None, **extra):
    email = email or f"guest-{uuid.uuid4().hex[:8]}@guest-inbox.com"
    slug = slug or f"cohort-{uuid.uuid4().hex[:8]}"
    res = client.post(f"{CRM}/trips", json={
        "client_name": extra.pop("name", email.split("@")[0]), "client_email": email,
        "total_investment": total, "sanctuary_slug": slug, **extra,
    })
    assert res.status_code == 200, res.text
    trip = res.json()["trip"]
    return trip


def pay(client, trip_id, amount, ref=None, **extra):
    return client.post(f"{CRM}/trips/{trip_id}/payments", json={"amount": amount, "transaction_reference": ref, **extra})


def trip_row(client, trip):
    rows = client.get(f"{CRM}/trips", params={"sanctuary": trip["sanctuary_slug"]}).json()
    return next(r for r in rows if r["id"] == trip["id"])


def spend(client, trip):
    return client.get(f"{CRM}/clients/{trip['client_id']}").json()["client"]["total_lifetime_spend"]


def cancel(client, trip, days=90):
    return client.post(f"{CRM}/trips/{trip['id']}/cancellation", params={"days_prior_to_departure": days, "cancellation_reason": "Plans changed"})


# ──── 1. Sign-in ────

def test_demo_login_is_off_by_default_and_on_live_sites(monkeypatch, admin_client):
    from backend.config import Settings, settings
    monkeypatch.delenv("ENABLE_DEMO_AUTH")
    assert Settings.model_fields["ENABLE_DEMO_AUTH"].annotation is bool
    monkeypatch.setattr(settings, "ENABLE_DEMO_AUTH", True)
    assert settings.demo_auth_allowed
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert not settings.demo_auth_allowed
    assert TestClient(admin_client.app).post("/api/auth/operator/demo-login").status_code == 404


def test_published_default_password_is_refused_on_live_sites(monkeypatch, admin_client):
    from backend.testing import TEST_ADMIN_EMAIL, TEST_ADMIN_PASSWORD
    from backend.config import settings
    assert not settings.is_published_password("kai_admin_2026")
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert settings.is_published_password("kai_admin_2026")
    res = TestClient(admin_client.app).post("/api/auth/operator/login", json={"email": TEST_ADMIN_EMAIL, "password": "kai_admin_2026"})
    assert res.status_code == 401
    if TEST_ADMIN_PASSWORD != "kai_admin_2026":
        res = TestClient(admin_client.app).post("/api/auth/operator/login", json={"email": TEST_ADMIN_EMAIL, "password": TEST_ADMIN_PASSWORD})
        assert res.status_code == 200


# ──── 2 & 3. Allergies and triage ────

@pytest.mark.parametrize("note", [
    "Allergic to peanuts", "Severe nut allergy", "epi-pen for shellfish", "No nuts - throat swells", "No nuts, severe allergy",
    "Allergies: No nuts", "No allergies except peanuts", "Shellfish allergy, no nut allergy", "alergic to nuts",
    "Alergia a los mariscos", "tree-nut & peanut allergy", "Vegan, Allergies: walnuts", "Life-threatening allergy",
])
def test_food_allergies_raise_a_red_alert(note):
    assert allergy_level(note) == RED_ALERT
    assert allergy_level("Vegan", note) == RED_ALERT


@pytest.mark.parametrize("note", ["No nuts", "nut-free", "Peanuts", "pollen allergy", "lactose intolerant", "avoid shellfish"])
def test_unclear_allergy_notes_are_sent_for_confirmation(note):
    assert allergy_level(note) == CONFIRM_ALLERGY


@pytest.mark.parametrize("note", [
    None, "", "No known allergies", "Allergies: None", "Vegan, Allergies: none known", "Not allergic to anything",
    "No known food or drug allergies", "Pescatarian, loves fish", "No nut allergy", "No history of anaphylaxis",
    "gluten-free", "low-histamine", "No restrictions",
])
def test_plain_diets_and_denied_allergies_raise_nothing(note):
    assert allergy_level(note) is None


def test_triage_reads_conditions_and_denials():
    assert triage_flags("Heart attack in 2019") == ["CARDIO_VASCULAR_RISK"]
    assert triage_flags("No medications, heart attack in 2019") == ["CARDIO_VASCULAR_RISK"]
    assert triage_flags("On blood thinners") == ["ANTICOAGULANT_BLEEDING_RISK"]
    assert triage_flags("No heart problems") == []
    assert triage_flags("Full disclosure provided") == []
    assert discloses_nothing("None\n[Waiver E-Signed by: Ann on 2026-12-01 10:00 UTC]")
    assert not discloses_nothing("Asthma")


def test_kitchen_and_rooming_lists_show_the_allergy(admin_client):
    trip = make_trip(admin_client)
    admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"dietary_requirements": "Vegan", "health_notes": "Allergic to peanuts"})
    manifest = admin_client.get(f"{CRM}/sanctuaries/{trip['sanctuary_slug']}/dietary-manifest").json()
    assert manifest["category_summary"]["ANAPHYLAXIS_HAZARD"] == 1
    assert RED_ALERT in manifest["guests"][0]["clinical_flags"]
    assert manifest["guests"][0]["allergy_source_notes"] == "Allergic to peanuts"
    row = trip_row(admin_client, trip)
    assert row["dietary_notes"] == "Vegan"
    assert row["clinical_flags"] == [RED_ALERT, "MEDICAL_PENDING_REVIEW"]


def test_allergen_quarantine_finds_allergic_guests_and_skips_cancelled_ones(admin_client):
    slug = f"quarantine-{uuid.uuid4().hex[:6]}"
    here, gone = make_trip(admin_client, slug=slug), make_trip(admin_client, slug=slug)
    for trip in (here, gone):
        admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"dietary_requirements": "Shellfish - throat swells"})
    assert cancel(admin_client, gone).status_code == 200
    res = admin_client.post(f"{CRM}/cohorts/{slug}/allergen-quarantine-protocol", json={}).json()
    assert [g["email"] for g in res["high_risk_guests"]] == [here["client_email"]]


def test_triage_never_clears_notes_it_does_not_understand(admin_client):
    trip = make_trip(admin_client)
    url = f"{CRM}/clients/{trip['client_id']}"

    first = admin_client.post(f"{url}/clinical-triage", json={}).json()
    assert first["safety_status"] == "CLEARED" and "STANDARD_SOMATIC_CLEARANCE" in first["tags"]

    admin_client.patch(url, json={"health_notes": "Severe asthma"})
    unknown = admin_client.post(f"{url}/clinical-triage", json={}).json()
    assert unknown["safety_status"] == "NURSE_REVIEW_REQUIRED"
    assert "STANDARD_SOMATIC_CLEARANCE" not in unknown["tags"]

    admin_client.patch(url, json={"health_notes": "Stent after a heart attack, on blood thinners"})
    risky = admin_client.post(f"{url}/clinical-triage", json={}).json()
    assert risky["safety_status"] == "HIGH_PRIORITY_REVIEW"
    assert {"CARDIO_VASCULAR_RISK", "ANTICOAGULANT_BLEEDING_RISK"} <= set(risky["tags"])
    assert "NURSE_REVIEW_REQUIRED" not in risky["tags"]


# ──── 4, 5, 9, 15, 16. Money ────

def split(client, slug, guests, total, **extra):
    return client.post(f"{CRM}/cohorts/{slug}/multi-guest-split-folio", json={
        "total_stay_investment": total,
        "split_records": [
            {"guest_name": email.split("@")[0], "guest_email": email, "percentage_share": 100 / len(guests),
             "payment_method": "Suite Allocation", "transaction_reference": f"S-{i}", **extra}
            for i, email in enumerate(guests)
        ],
    })


def test_splitting_a_suite_is_not_a_payment(admin_client):
    trip = make_trip(admin_client, total=10000, deposit_amount=3000, deposit_paid=True)
    newcomer = f"split-{uuid.uuid4().hex[:6]}@example.com"
    res = split(admin_client, trip["sanctuary_slug"], [trip["client_email"], newcomer], 14500)
    assert res.status_code == 200, res.text
    paid, unpaid = res.json()["splits"]
    assert (paid["paid_usd"], paid["balance_due_usd"]) == (3000, 4250)
    assert (unpaid["paid_usd"], unpaid["balance_due_usd"]) == (0, 7250)
    rows = {r["client_email"]: r for r in admin_client.get(f"{CRM}/trips", params={"sanctuary": trip["sanctuary_slug"]}).json()}
    assert rows[newcomer]["status"] == "PROPOSED_ITINERARY"
    assert rows[newcomer]["deposit_status"] != "PAID"
    guest = admin_client.get(f"{CRM}/clients", params={"q": newcomer}).json()[0]
    assert guest["phone"] is None and guest["total_lifetime_spend"] == 0


def test_split_records_a_received_share_once(admin_client):
    slug = f"split-{uuid.uuid4().hex[:6]}"
    guests = [f"{uuid.uuid4().hex[:8]}@guest-inbox.com" for _ in range(2)]
    first = split(admin_client, slug, guests, 9000, payment_received=True)
    assert [s["balance_due_usd"] for s in first.json()["splits"]] == [0, 0]
    assert split(admin_client, slug, guests, 9000, payment_received=True).status_code == 409


def test_split_refuses_cancelled_trips_and_overpaid_shares(admin_client):
    cancelled = make_trip(admin_client)
    cancel(admin_client, cancelled)
    other = f"{uuid.uuid4().hex[:8]}@guest-inbox.com"
    assert split(admin_client, cancelled["sanctuary_slug"], [other, cancelled["client_email"]], 9000).status_code == 409
    assert trip_row(admin_client, cancelled)["status"] == "CANCELLED"
    assert admin_client.get(f"{CRM}/clients", params={"q": other}).json() == [], "a refused split must save nothing"

    overpaid = make_trip(admin_client, total=5000, deposit_amount=5000, deposit_paid=True)
    assert split(admin_client, overpaid["sanctuary_slug"], [overpaid["client_email"], other], 6000).status_code == 409


def test_reserving_a_place_records_no_money(admin_client):
    slug, email = f"reserve-{uuid.uuid4().hex[:6]}", f"{uuid.uuid4().hex[:8]}@guest-inbox.com"
    res = admin_client.post(f"{CRM}/cohorts/{slug}/atomic-reserve", params={"full_name": "Eve", "email": email, "phone": "+15550100"})
    assert res.json()["allocated"] is True
    trip = admin_client.get(f"{CRM}/trips", params={"sanctuary": slug}).json()[0]
    assert (trip["deposit_status"], trip["paid_amount"], trip["final_balance"]) == ("PENDING_CLIENT_AUTHORIZATION", 0, 4850)
    guest = admin_client.get(f"{CRM}/clients", params={"q": email}).json()[0]
    assert (guest["total_lifetime_spend"], guest["total_trips_count"]) == (0, 1)
    assert cancel(admin_client, trip).json()["concierge_credit"] == 0


def test_cancelling_refunds_once_and_frees_the_place(admin_client):
    from backend.database import SessionLocal
    from backend.models import Booking, SanctuaryCohort
    slug, email = f"cancel-{uuid.uuid4().hex[:6]}", f"{uuid.uuid4().hex[:8]}@guest-inbox.com"
    admin_client.post(f"{CRM}/cohorts", json={"slug": slug, "title": "Test", "destination": "Test", "dates": "Jan 2027", "capacity_limit": 1})
    reserve = {"email": email, "full_name": "Eve", "phone": "+15550100"}
    admin_client.post(f"{CRM}/cohorts/{slug}/atomic-reserve", params=reserve)
    trip = admin_client.get(f"{CRM}/trips", params={"sanctuary": slug}).json()[0]
    assert pay(admin_client, trip["id"], 4000, "WIRE-1").status_code == 200

    first = cancel(admin_client, trip)
    assert first.json()["cash_refund"] == 2545 and len(first.json()["released_bookings"]) == 1
    assert cancel(admin_client, trip).status_code == 409
    assert spend(admin_client, trip) == 1455
    with SessionLocal() as db:
        assert db.query(Booking).filter(Booking.email == email).one().status == "cancelled"
        assert db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == slug).one().spots_remaining == 1

    # Reactivated and cancelled again: only the money still held can be refunded.
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "CONFIRMED"})
    assert cancel(admin_client, trip).json()["cash_refund"] == 0


def test_lifetime_spend_adds_up_across_trips(admin_client):
    email = f"{uuid.uuid4().hex[:8]}@guest-inbox.com"
    first = make_trip(admin_client, email, total=5000, deposit_amount=5000, deposit_paid=True)
    second = make_trip(admin_client, email, total=4000)
    pay(admin_client, second["id"], 4000, "WIRE-2")
    assert spend(admin_client, first) == 9000
    listed = admin_client.get(f"{CRM}/clients", params={"q": email}).json()[0]
    assert (listed["total_lifetime_spend"], listed["total_trips_count"]) == (9000, 2)


def test_foreign_currency_payments_need_a_rate(admin_client):
    trip = make_trip(admin_client)
    assert pay(admin_client, trip["id"], 1000, "MXN-1", currency="MXN").status_code == 422
    assert pay(admin_client, trip["id"], "abc", "MXN-2").status_code == 422
    res = pay(admin_client, trip["id"], 1000, "MXN-3", currency="MXN", fx_rate=0.052)
    assert (res.json()["amount_recorded"], res.json()["fx_amount"]) == (52, 1000)


def test_repeated_payment_without_a_reference_is_refused(admin_client):
    trip = make_trip(admin_client)
    assert pay(admin_client, trip["id"], 1000, "  ").status_code == 200
    assert pay(admin_client, trip["id"], 1000).status_code == 409
    assert pay(admin_client, trip["id"], 1000, "WIRE-3").status_code == 200


def test_partial_payment_keeps_a_confirmed_trip_confirmed(admin_client):
    trip = make_trip(admin_client)
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "CONFIRMED"})
    assert pay(admin_client, trip["id"], 100, "WIRE-4").json()["trip_status"] == "CONFIRMED"


# ──── 6 & 8. Email ────

@pytest.fixture()
def outbox():
    drafts = "backend.routers.drafts"
    with mock.patch(f"{drafts}.settings.ENABLE_LIVE_EMAIL_DISPATCH", True), \
            mock.patch(f"{drafts}.approved_email_is_sent", return_value=True), \
            mock.patch(f"{drafts}.send_email_with_smtp_fallback", return_value={"delivered": True, "message_id": "m"}) as send:
        yield send


def approve(client, draft_id):
    return client.post(f"/api/v1/drafts/{draft_id}/approve")


def test_approved_guest_letters_are_emailed_with_a_reply_address(admin_client, outbox):
    from backend.config import settings
    trip = make_trip(admin_client)
    for draft_id in (pay(admin_client, trip["id"], 100, "R-1").json()["draft_id"], cancel(admin_client, trip).json()["draft_id"]):
        assert approve(admin_client, draft_id).status_code == 200
        assert outbox.call_args.kwargs["to_emails"] == [trip["client_email"]]
        assert outbox.call_args.kwargs["reply_to"] == [settings.RESEND_REPLY_TO_EMAIL]
    assert outbox.call_count == 2


def test_medical_briefings_never_reach_the_guest(admin_client, outbox):
    trip = make_trip(admin_client)
    triage = admin_client.post(f"{CRM}/clients/{trip['client_id']}/clinical-triage", json={}).json()["draft_id"]
    freeze = admin_client.post(f"{CRM}/trips/{trip['id']}/emergency-medical-freeze", json={"reason": "SVT"}).json()["draft_id"]
    for draft_id in (triage, freeze):
        res = approve(admin_client, draft_id)
        assert "Nothing was sent" in res.text
    outbox.assert_not_called()


def test_guest_letter_without_an_address_fails_loudly(admin_client, outbox):
    from backend.database import SessionLocal
    from backend.models import ActionDraft
    trip = make_trip(admin_client)
    with SessionLocal() as db:
        draft = ActionDraft(type="split_payment_receipt", guest_name=trip["client_name"], content="Receipt", status="pending_review")
        db.add(draft)
        db.commit()
        draft_id = draft.id
    assert approve(admin_client, draft_id).status_code == 502
    outbox.assert_not_called()


def test_links_in_emails_are_absolute(admin_client):
    from backend.config import settings
    trip = make_trip(admin_client)
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "CONFIRMED"})
    admin_client.post(f"{CRM}/cohorts/{trip['sanctuary_slug']}/chaser-batch", json={})
    admin_client.patch(f"{CRM}/trips/{trip['id']}/itinerary", json={"status": "WAITLIST"})
    admin_client.post(f"{CRM}/cohorts/{trip['sanctuary_slug']}/promote-waitlist", json={})
    drafts = [d for d in admin_client.get("/api/v1/drafts").json() if d["target_entity_id"] == trip["id"]]
    assert {d["type"] for d in drafts} == {"pre_departure_chaser", "waitlist_promotion_invite"}
    for draft in drafts:
        assert f"{settings.PUBLIC_SITE_URL}/my-retreat?ref={trip['crm_trip_id']}" in draft["content"]


# ──── 7. Privacy ────

def test_proposal_link_hides_staff_notes(admin_client):
    trip = make_trip(admin_client)
    for category in ("CLINICAL", "PAYMENT_RECORDED"):
        admin_client.post(f"{CRM}/clients/{trip['client_id']}/activities", json={"category": category, "summary": "SECRET-A", "details": "SECRET-B"})
    res = TestClient(admin_client.app).get("/api/v1/sidecar/guest-portal/proposal", params={"ref": trip["crm_trip_id"]})
    assert res.status_code == 200
    assert "SECRET" not in res.text
    timeline = res.json()["proposal"]["activity_timeline"]
    assert timeline[0]["event"] == "PROPOSAL_CREATED"
    assert all(set(event) == {"event", "title", "timestamp"} for event in timeline)


def test_guessing_the_email_on_a_proposal_is_limited(admin_client):
    trip = make_trip(admin_client)
    body = {"ref": trip["crm_trip_id"], "guest_email": "wrong@example.com", "e_signature": "Someone", "agreed_to_terms": True}
    codes = [admin_client.post("/api/v1/sidecar/guest-portal/proposal/approve", json=body).status_code for _ in range(11)]
    assert codes == [403] * 10 + [429]


# ──── 10. Locking ────

def _record_payment(args):
    database_url, trip_id, reference, barrier = args
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from backend.sidecar.routers.crm import record_trip_split_payment
    engine = create_engine(database_url, connect_args={"timeout": 20} if database_url.startswith("sqlite") else {})
    with sessionmaker(bind=engine, autoflush=False)() as db:
        barrier.wait(20)
        record_trip_split_payment(trip_id, amount=100, transaction_reference=reference, db=db, admin=None)


def test_payments_from_separate_servers_are_all_kept(admin_client):
    """Separate processes stand in for separate serverless instances, which a threading.Lock does not cover."""
    from backend.database import engine
    trip = make_trip(admin_client)
    context = multiprocessing.get_context("spawn")
    url = engine.url.render_as_string(hide_password=False)
    count = 4
    with context.Manager() as manager:
        barrier = manager.Barrier(count)
        jobs = [context.Process(target=_record_payment, args=((url, trip["id"], f"P-{i}", barrier),)) for i in range(count)]
        for job in jobs:
            job.start()
        for job in jobs:
            job.join(60)
    assert [job.exitcode for job in jobs] == [0] * count
    assert trip_row(admin_client, trip)["paid_amount"] == 100 * count


# ──── 11. Audit ────

def test_changes_are_audited_under_the_signed_in_operator(admin_client):
    from backend.testing import TEST_ADMIN_EMAIL
    trip = make_trip(admin_client)
    pay(admin_client, trip["id"], 100, "A-1", operator_name="Somebody Else")
    cancel(admin_client, trip)
    events = [e for e in admin_client.get(f"{CRM}/audit-log", params={"limit": 200}).json() if e["entity_id"] == trip["id"]]
    assert {e["action"] for e in events} == {"CREATE_TRIP", "RECORD_PAYMENT", "CANCEL_TRIP"}
    assert {e["operator_email"] for e in events} == {TEST_ADMIN_EMAIL}
    history = admin_client.get(f"{CRM}/trips/{trip['id']}").json()["payment_history"]
    assert history[0]["processed_by"] != "Somebody Else"


def test_every_crm_change_requires_an_operator_to_audit():
    from backend.dependencies.auth import get_current_admin
    from backend.sidecar.routers.crm import router
    for route in router.routes:
        if route.methods & {"POST", "PATCH", "PUT", "DELETE"}:
            assert any(d.call is get_current_admin for d in route.dependant.dependencies), route.path


# ──── 12. Postponement ────

def test_postponement_only_touches_upcoming_trips_in_that_cohort(admin_client):
    slug = f"storm-{uuid.uuid4().hex[:6]}"
    paid = {"total": 1000, "deposit_amount": 1000, "deposit_paid": True}
    upcoming, finished = make_trip(admin_client, slug=slug, **paid), make_trip(admin_client, slug=slug, **paid)
    next_year = make_trip(admin_client, slug=f"{slug}-2028", **paid)
    admin_client.patch(f"{CRM}/trips/{finished['id']}/itinerary", json={"status": "COMPLETED"})

    res = admin_client.post(f"{CRM}/cohorts/{slug}/force-majeure-postponement").json()
    assert [t["trip_id"] for t in res["affected_trips"]] == [upcoming["id"]]
    assert res["total_protected_credits_usd"] == 1000
    assert trip_row(admin_client, finished)["status"] == "COMPLETED"
    assert trip_row(admin_client, next_year)["status"] == "CONFIRMED"
    assert admin_client.post(f"{CRM}/cohorts/{slug[:7]}/force-majeure-postponement").status_code == 404


# ──── 13 & 18. Duplicates ────

def test_duplicates_match_on_real_evidence_and_merge_keeps_documents(admin_client):
    from backend.database import SessionLocal
    from backend.sidecar.models import CRMClient
    tag = uuid.uuid4().hex[:6]
    people = {
        "a": (f"Marisol Quintero{tag}", "+1 555 987 6543"), "b": (f"Bertrand Oxley{tag}", "+1 555 987 6543"),
        "c": (f"Marisol Quintera{tag}", None), "d": (f"Dmitri Volkov{tag}", "+1 212 555 7788"), "e": (f"Hana Sato{tag}", "(212) 555-7788"),
    }
    ids = {}
    for key, (name, phone) in people.items():
        ids[key] = admin_client.post(f"{CRM}/clients", json={"full_name": name, "email": f"{key}{tag}@example.com", "phone": phone}).json()["id"]
    pairs = {
        frozenset((p["primary"]["id"], p["duplicate"]["id"])) for p in admin_client.get(f"{CRM}/clients/duplicates").json()["pairs"]
    }
    ours = {p for p in pairs if p <= set(ids.values())}
    assert ours == {frozenset((ids["a"], ids["c"])), frozenset((ids["d"], ids["e"]))}

    with SessionLocal() as db:
        for key in ("a", "c"):
            db.query(CRMClient).filter(CRMClient.id == ids[key]).one().uploaded_documents = [{"id": f"{key}-{i}"} for i in range(20)]
        db.commit()
    merged = admin_client.post(f"{CRM}/clients/merge", json={"primary_client_id": ids["a"], "duplicate_client_id": ids["c"]})
    assert merged.status_code == 200
    assert len(admin_client.get(f"{CRM}/clients/{ids['a']}").json()["client"]["uploaded_documents"]) == 40


# ──── 14. Paging ────

def test_tag_search_covers_every_page(admin_client):
    tag = f"RARE_{uuid.uuid4().hex[:6].upper()}"
    slug = f"paging-{uuid.uuid4().hex[:6]}"
    rare = make_trip(admin_client, slug=slug)
    admin_client.patch(f"{CRM}/clients/{rare['client_id']}", json={"tags": [tag]})
    for _ in range(55):
        make_trip(admin_client, slug=slug)
    found = admin_client.get(f"{CRM}/clients", params={"tag": tag.lower()}).json()
    assert [c["id"] for c in found] == [rare["client_id"]]
    pages = [admin_client.get(f"{CRM}/trips", params={"sanctuary": slug, "limit": 30, "offset": o}).json() for o in (0, 30)]
    assert len({t["id"] for page in pages for t in page}) == 56


# ──── 17. Validation ────

@pytest.mark.parametrize("change", [
    {"medical_clearance_status": "banana"}, {"medical_clearance_status": None}, {"waiver_status": "maybe"},
    {"tags": "VIP"}, {"tags": None}, {"full_name": " "}, {"emergency_contact": "Mum"},
])
def test_profile_updates_reject_bad_values(admin_client, change):
    trip = make_trip(admin_client)
    url = f"{CRM}/clients/{trip['client_id']}"
    before = admin_client.get(url).json()["client"]
    assert admin_client.patch(url, json=change).status_code == 422
    assert admin_client.get(url).json()["client"] == before


def test_profile_updates_accept_the_statuses_the_portal_sends(admin_client):
    trip = make_trip(admin_client)
    res = admin_client.patch(f"{CRM}/clients/{trip['client_id']}", json={"medical_clearance_status": "ACTION_REQUIRED", "waiver_status": "SIGNED"})
    assert res.status_code == 200
    assert res.json()["waiver_signed_at"] and res.json()["medical_clearance_status"] == "ACTION_REQUIRED"
