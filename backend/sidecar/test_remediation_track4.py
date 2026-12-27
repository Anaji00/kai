"""Regression tests for Track 4 of the remediation plan: gaps left by Tracks 1 to 3, plain wording and no invented records."""
import asyncio
import re
import time
import uuid
import zlib
from datetime import datetime, timezone

import pytest

from backend.database import SessionLocal, init_db
from backend.models import ActionDraft
from backend.routers.drafts import _edited_sms_body
from backend.services.retreats_service import get_retreat_by_slug_or_id
from backend.sidecar.models import (
    CalendarEvent, CRMClient, CRMTrip, DestinationGuide, DestinationReview, GroundTransferRecord, SmsDispatch, StagedLead, StagingIntake,
    VendorSupplierRecord,
)
from backend.sidecar.services.clinical_governance_engine import DeterministicClinicalEngine
from backend.sidecar.services.cohort_capacity import retreat_names
from backend.sidecar.services.vendor_service import invalidate_vendor_cache
from backend.sidecar.services.continuity_service import generate_continuity_milestones
from backend.sidecar.services.copilot_toolkit import resolve_guest_candidates
from backend.sidecar.services.document_parser_service import MAX_STREAM_OUTPUT_BYTES, parse_document_content
from backend.sidecar.services.guest_portal_service import create_verified_guest_session, generate_guest_magic_token, load_guest_session_by_id
from backend.sidecar.services.plain_wording import INVENTED_REVIEWS, _mark, refresh_seeded_texts
from backend.sidecar.services.reconciliation import parse_voucher_text
from backend.sidecar.services.thesis_rag import SANCTUARY_KNOWLEDGE_SEEDS, generate_pre_call_thesis
from backend.sidecar.services.voice_transcriber import extract_entities_from_transcript

init_db()
SIDECAR = "/api/v1/sidecar"


def unique(prefix="Track"):
    return f"{prefix} {uuid.uuid4().hex[:8].translate(str.maketrans('0123456789', 'ghijklmnop'))}"


def add_booking(slug, status="CONFIRMED", phone=None, name=None):
    name = name or unique()
    email = f"{uuid.uuid4().hex[:10]}@guest-inbox.com"
    with SessionLocal() as db:
        guest = CRMClient(crm_contact_id=f"c_{uuid.uuid4().hex[:10]}", full_name=name, email=email, phone=phone)
        db.add(guest)
        db.flush()
        trip = CRMTrip(
            crm_trip_id=f"t_{uuid.uuid4().hex[:10]}", client_id=guest.id, client_name=name, client_email=email, title="Retreat",
            sanctuary_slug=slug, dates="April 1 – 5, 2031", status=status, total_investment=2500.0,
        )
        db.add(trip)
        db.commit()
        return name, guest.id, trip.id


# ──── Safety and speed ────

@pytest.mark.parametrize("text", [
    "seizures - last one in May", "high blood pressure — on tablets", "epilepsy, asthma, knee pain", "no allergies; pregnant",
    "never smoked, seizure last year",
])
def test_dashes_and_lists_do_not_hide_a_condition(text):
    report = DeterministicClinicalEngine.evaluate("Test Guest", "cozumel-2027", {"health_notes": text}, None)
    assert report.findings, text


@pytest.mark.parametrize("read", [
    lambda text: parse_voucher_text(text),
    lambda text: DeterministicClinicalEngine.evaluate("Test Guest", "cozumel-2027", {"health_notes": text}, None),
], ids=["voucher", "screening"])
@pytest.mark.parametrize("hostile", ["Total " * 1700, "no " * 3400, "Confirmation" + " " * 10_000, "1," * 5000, "-" * 10_000])
def test_ten_kilobytes_of_hostile_text_are_read_quickly(read, hostile):
    read("warm up")

    def seconds():
        started = time.perf_counter()
        read(hostile)
        return time.perf_counter() - started

    assert min(seconds() for _ in range(3)) < 0.1


def test_a_small_file_cannot_unpack_into_a_huge_one():
    bomb = zlib.compress(b"(" + b"A" * 200_000_000 + b")", 9)
    pdf = b"%PDF-1.4\n1 0 obj << /Filter /FlateDecode >>\nstream\n" + bomb + b"\nendstream\nendobj\n%%EOF"
    started = time.perf_counter()
    result = parse_document_content("scan.pdf", pdf)
    assert time.perf_counter() - started < 5
    assert len(str(result)) < MAX_STREAM_OUTPUT_BYTES * 2


# ──── Finding the right guest ────

def test_a_four_digit_flight_does_not_pick_a_guest_by_phone():
    add_booking("cozumel-2027", phone="+1 713 555 1928")
    named, guest_id, _ = add_booking("cozumel-2027", phone="+1 713 555 0001")
    with SessionLocal() as db:
        assert resolve_guest_candidates(f"set flight DL 1928 for {named}", db)["client"].id == guest_id
        assert resolve_guest_candidates("record 1928 dollars", db)["status"] == "not_found"


def test_the_assistant_never_moves_a_trip_to_a_retreat_nobody_named(admin_client):
    name, _, trip_id = add_booking("cozumel-2027")
    res = admin_client.post(f"{SIDECAR}/copilot/execute-action", json={
        "form_type": "update_trip", "fields": {"client_name": name, "room_tier": "Ocean View Single Suite"},
    })
    assert res.status_code == 200, res.text
    with SessionLocal() as db:
        assert db.get(CRMTrip, trip_id).sanctuary_slug == "cozumel-2027"


def test_ending_a_guests_access_also_ends_the_session_their_link_opened():
    intake_id = str(uuid.uuid4())
    with SessionLocal() as db:
        link = generate_guest_magic_token(intake_id=intake_id, client_name="A", email="a@guest-inbox.com", sanctuary_slug="cozumel-2027", db=db)
        opened, other = (
            create_verified_guest_session(db, intake, "A", email, "cozumel-2027", None, datetime(2099, 1, 1)).id
            for intake, email in ((intake_id, "a@guest-inbox.com"), (str(uuid.uuid4()), "b@guest-inbox.com"))
        )
        from backend.sidecar.services.guest_portal_service import revoke_guest_token
        assert revoke_guest_token(link["token"], db=db)
        assert load_guest_session_by_id(opened, db) is None
        assert load_guest_session_by_id(other, db)


# ──── Calendar ────

def test_a_call_keeps_its_hour(admin_client):
    title = unique("Call")
    res = admin_client.post(f"{SIDECAR}/calendar/events", json={
        "title": title, "category": "CONSULTATION", "sanctuary_slug": "nosara",
        "start_time": "2031-01-10T10:00:00-06:00", "end_time": "2031-01-10T10:20:00-06:00",
    })
    assert res.status_code == 200, res.text
    assert res.json()["start_time"] == "2031-01-10T16:00:00Z"
    # "nosara" and "nosara-2027" are the same retreat.
    listed = admin_client.get(f"{SIDECAR}/calendar/events", params={"sanctuary_slug": "nosara-2027"}).json()
    assert [e["start_time"] for e in listed if e["title"] == title] == ["2031-01-10T16:00:00Z"]


def test_a_call_added_by_the_assistant_is_in_houston_time(admin_client):
    title = unique("Call")
    res = admin_client.post(f"{SIDECAR}/copilot/execute-action", json={
        "form_type": "calendar_event", "fields": {"title": title, "start_time": "2031-07-10T10:00:00"},
    })
    assert res.status_code == 200, res.text
    with SessionLocal() as db:
        assert db.query(CalendarEvent).filter(CalendarEvent.title == title).one().start_time == datetime(2031, 7, 10, 15)


def test_older_short_names_belong_to_the_same_retreat():
    assert set(retreat_names("Nosara-2027")) == {"nosara", "nosara-2027"}
    assert "riviera-2026" in retreat_names("riviera-maya")


# ──── Group texts ────

@pytest.mark.parametrize("group, status", [("CONFIRMED", "DEPOSIT_PAID"), ("WAITLIST", "WAITLIST"), ("PAST", "COMPLETED")])
def test_a_group_text_goes_only_to_the_group_chosen(admin_client, group, status):
    slug = f"texts-{uuid.uuid4().hex[:6]}"
    people = {
        s: add_booking(slug, status=s, phone=f"+1713{uuid.uuid4().int % 10**7:07d}")[0]
        for s in ("DEPOSIT_PAID", "WAITLIST", "COMPLETED", "CANCELLED", "PROPOSED_ITINERARY")
    }
    res = admin_client.post(f"{SIDECAR}/messaging/broadcast", json={
        "campaign_name": "T", "target_segment": group, "sanctuary_slug": slug, "message_body": "Hello {name}, about {retreat}",
    })
    assert res.status_code == 200, res.text
    assert [t["recipient_name"] for t in res.json()] == [people[status]]
    assert res.json()[0]["message_body"].startswith(f"Hello {people[status]}, about Texts")


@pytest.mark.parametrize("intro", ["Text to {name} ({phone}): ", "Operational SMS Alert staged for {name} ({phone}): "])
def test_the_note_around_a_text_is_never_sent(intro):
    sms = SmsDispatch(recipient_name="Ana", recipient_phone="+15550100", message_body="Van at 3")
    draft = ActionDraft(content=intro.format(name="Ana", phone="+15550100") + "Van at 4")
    assert _edited_sms_body(draft, sms) == "Van at 4"


# ──── Plain wording, and nothing invented ────

JARGON = re.compile(r"somatic|vagal|vagus|circadian|parasympath|sympathetic|cortisol|blue zone|432|cohort|sanctuary|tarmac|adaptogen|telemetry", re.I)


def test_letters_and_call_notes_use_plain_words():
    intake = StagingIntake(client_name="Ana Perez", sanctuary_slug="cozumel-2027", consultation_thesis={}, clinical_profile={})
    letters = generate_continuity_milestones(intake, datetime(2031, 1, 1, tzinfo=timezone.utc))
    notes = generate_pre_call_thesis("Ana Perez", "cozumel-2027", None, {"health_notes": "tired, poor sleep"})
    texts = [m[k] for m in letters for k in ("title", "content")]
    texts += [notes["sympathetic_tone_hypothesis"], notes["circadian_protocol"], notes["personalized_email_draft"]]
    texts += [t["talking_point"] for t in notes["consultation_talk_tracks"]] + [s["content"] for s in SANCTUARY_KNOWLEDGE_SEEDS]
    assert [t for t in texts if JARGON.search(t)] == []


def test_call_notes_use_the_retreats_own_length():
    for slug in ("cozumel-2027", "puerto-vallarta-2027"):
        days = int(get_retreat_by_slug_or_id(slug)["duration"].split()[0])
        assert generate_pre_call_thesis("Ana", slug, None, {})["itinerary_draft"][-1]["day"] == days
    unsure = generate_pre_call_thesis("Ana", "custom", None, {})
    assert unsure["recommended_sanctuary"] == "Retreat not chosen yet"
    assert "interest in our retreats" in unsure["personalized_email_draft"]


def test_a_voice_note_records_only_what_was_said():
    said = extract_entities_from_transcript("I spoke with Maria Lopez about Cozumel. She flies from IAH.")
    assert said["wellness_profile"]["primary_focus"] == said["wellness_profile"]["nutrition_preferences"] == "Not mentioned"


def test_the_travel_page_invents_no_reviews_or_drivers(admin_client):
    for path in ("transfers", "reviews"):
        for slug in ("cozumel", "puerto-vallarta", "nosara"):
            body = admin_client.get(f"{SIDECAR}/travel/{path}", params={"sanctuary_slug": slug}).text
            assert "Julian Sterling" not in body and "Lady Victoria" not in body


def test_old_seeded_rows_get_plain_words_and_edited_rows_stay(admin_client, monkeypatch):
    from backend.sidecar.services import plain_wording

    old, edited, slug = "Restorative vagal dining etiquette", "Cover your shoulders in churches", f"plain-{uuid.uuid4().hex[:6]}"
    monkeypatch.setattr(plain_wording, "PLAIN_TEXTS", {"DestinationGuide": {"temple_customs": {_mark(old): "Dress code"}}})
    monkeypatch.setattr(plain_wording, "INVENTED_REVIEWS", {_mark("Made up praise")})
    guide = dict(country="Mexico", visa_requirements="-", passport_validity="-", circadian_timezone_offset=0, packing_checklist=[], emergency_clinic_distance="-")
    review = dict(sanctuary_slug=slug, guest_name="Someone", stay_dates="2031", overall_rating=5.0, status="PUBLISHED", source="VERIFIED_GUEST")
    with SessionLocal() as db:
        db.add_all([
            DestinationGuide(sanctuary_slug=slug, temple_customs=old, **guide), DestinationGuide(sanctuary_slug=f"{slug}-b", temple_customs=edited, **guide),
            DestinationReview(review_text="Made up praise", **review), DestinationReview(review_text="A real one", **review),
            GroundTransferRecord(sanctuary_slug=slug, guest_name="Sarah Jenkins", flight_number="AA 1244", pickup_location="-", dropoff_location="-",
                                 pickup_time=datetime(2031, 1, 1), chauffeur_name="-", vehicle_type="-"),
        ])
        db.commit()
        assert refresh_seeded_texts(db) == 3
        assert refresh_seeded_texts(db) == 0
        assert [g.temple_customs for g in db.query(DestinationGuide).filter(DestinationGuide.sanctuary_slug.like(f"{slug}%")).order_by(DestinationGuide.sanctuary_slug)] == ["Dress code", edited]
    shown = admin_client.get(f"{SIDECAR}/travel/reviews", params={"sanctuary_slug": slug}).json()
    assert [r["review_text"] for r in shown] == ["A real one"]
    assert admin_client.get(f"{SIDECAR}/travel/transfers", params={"sanctuary_slug": slug}).json() == []
    assert len(INVENTED_REVIEWS) == 6


def test_weather_worked_out_from_averages_is_never_called_a_measurement(monkeypatch):
    from backend.sidecar.services import weather_service

    class Offline:
        def __init__(self, *args, **kwargs):
            raise ConnectionError("offline")

    monkeypatch.setattr(weather_service.httpx, "AsyncClient", Offline)
    result = asyncio.run(weather_service.fetch_historical_weather_patterns("cozumel", "04-02", "04-06"))
    assert result["historical_years"]
    assert all(year["estimated"] for year in result["historical_years"])


def test_invented_suppliers_and_studios_go_and_staff_entries_stay(admin_client):
    supplier = dict(category="TOUR_EXCURSION", service_description="-")
    tag = uuid.uuid4().hex[:6]
    with SessionLocal() as db:
        studio = StagedLead(business_name=f"Fake studio {tag}", email="elena@riveroaksreformer.com", phone="+1 713-555-0142", status="APPROVED")
        waiting = ActionDraft(type="partner_outreach", guest_name=f"Fake studio {tag}", status="pending_review", content="Contact: Elena (elena@riveroaksreformer.com)")
        ours = ActionDraft(type="partner_outreach", guest_name="Real studio", status="pending_review", content="Contact: Ana (ana@realstudio.com)")
        db.add_all([
            VendorSupplierRecord(name=f"Fake clinic {tag}", email="clinicaldirector@clinicanosara.cr", phone="+506-2682-0199", **supplier),
            # Staff put in the real number, so it is theirs now.
            VendorSupplierRecord(name=f"Corrected {tag}", email="clinicaldirector@clinicanosara.cr", phone="+506 2222 3333", **supplier),
            studio, waiting, ours,
        ])
        db.commit()
        refresh_seeded_texts(db)
        assert refresh_seeded_texts(db) == 0
        assert (waiting.status, ours.status) == ("discarded", "pending_review")
    invalidate_vendor_cache()
    assert [v["name"] for v in admin_client.get(f"{SIDECAR}/vendors").json() if tag in v["name"]] == [f"Corrected {tag}"]
    assert tag not in admin_client.get(f"{SIDECAR}/leads").text

    # A real supplier under the same name starts clean, without the invented phone number.
    added = admin_client.post(f"{SIDECAR}/vendors", json={"name": f"Fake clinic {tag}", **supplier}).json()
    assert (added["status"], added["phone"], added["email"]) == ("ACTIVE", None, None)


def test_an_empty_supplier_list_stays_empty(admin_client):
    with SessionLocal() as db:
        db.query(VendorSupplierRecord).delete()
        db.commit()
    invalidate_vendor_cache()
    assert admin_client.get(f"{SIDECAR}/vendors").json() == []


def test_staff_add_a_studio(admin_client):
    added = admin_client.post(f"{SIDECAR}/leads", json={"business_name": " <b>Heights Yoga</b> ", "website": "heightsyoga.example"})
    assert added.status_code == 201, added.text
    assert (added.json()["business_name"], added.json()["website"]) == ("Heights Yoga", "https://heightsyoga.example")
    for bad in ({"business_name": "  "}, {"business_name": "X", "website": "javascript:alert(1)"}):
        assert admin_client.post(f"{SIDECAR}/leads", json=bad).status_code == 422
