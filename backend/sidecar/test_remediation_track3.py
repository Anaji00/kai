"""Regression tests for Track 3: messages from the guest drawer, retreat airports and dates, and call notes."""
from unittest import mock

import pytest

from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.models import ActionDraft, SanctuaryCohort
from backend.sidecar.services.crm_client import _arrival_airport
from backend.sidecar.services.voice_transcriber import extract_entities_from_transcript
from backend.sidecar.test_crm_review_fixes import CRM, approve, make_trip, outbox  # noqa: F401

init_db()
WELCOME = {"action_type": "draft_welcome"}


def preview(client, trip, action="draft_welcome"):
    return client.get(f"{CRM}/trips/{trip['id']}/message-preview", params={"action_type": action})


def automate(client, trip, body=None, action="draft_welcome"):
    return client.post(f"{CRM}/trips/{trip['id']}/automate", params={"action_type": action}, json=body)


def drafts_about(trip):
    with SessionLocal() as db:
        return db.query(ActionDraft).filter(ActionDraft.target_entity_id == trip["id"]).all()


def test_a_preview_saves_nothing_and_shows_where_it_goes(admin_client):
    trip = make_trip(admin_client, name="Paula Preview", client_phone="(713) 555-0188")
    before = len(drafts_about(trip))
    seen = preview(admin_client, trip).json()
    assert seen["audience"] == "guest"
    assert seen["email"] == trip["client_email"]
    assert seen["phone"] == "+17135550188"
    assert seen["body"].startswith("Dear Paula,")
    assert seen["subject"].startswith("Welcome to ")
    assert len(drafts_about(trip)) == before


def test_a_placeholder_address_is_not_offered(admin_client):
    trip = make_trip(admin_client, email="paula@example.com", name="Paula Placeholder")
    assert preview(admin_client, trip).json()["email"] is None


def test_the_edited_text_is_what_the_guest_receives(admin_client, outbox):  # noqa: F811
    trip = make_trip(admin_client)
    saved = automate(admin_client, trip, {"subject": "See you\nsoon", "body": "Hello, we moved dinner to seven."}).json()
    assert saved["status"] == "pending_review"
    assert outbox.call_count == 0
    assert approve(admin_client, saved["draft_id"]).status_code == 200
    sent = outbox.call_args.kwargs
    assert sent["to_emails"] == [trip["client_email"]]
    assert sent["subject"] == "See you soon"
    assert "we moved dinner to seven" in str(sent)
    assert "Your retreat page is here" not in str(sent)


def test_the_standard_letter_is_used_when_nothing_was_edited(admin_client):
    trip = make_trip(admin_client)
    seen = preview(admin_client, trip).json()
    assert automate(admin_client, trip).json()["content"] == f"Subject: {seen['subject']}\n\n{seen['body']}"


def test_whatsapp_goes_to_the_guests_number(admin_client):
    trip = make_trip(admin_client, client_phone="+44 7700 900123")
    draft_id = automate(admin_client, trip, {"channel": "whatsapp", "body": "Hello"}).json()["draft_id"]
    with SessionLocal() as db:
        draft = db.get(ActionDraft, draft_id)
        assert (draft.type, draft.recipient_phone, draft.content) == ("whatsapp_reply", "+447700900123", "Hello")


@pytest.mark.parametrize("body, action", [
    ({"body": "   "}, "draft_welcome"),
    ({"channel": "whatsapp"}, "draft_welcome"),
    ({"channel": "whatsapp"}, "draft_flight_coordination"),
    ({}, "draft_nothing"),
])
def test_messages_that_cannot_be_sent_are_refused_with_a_reason(admin_client, body, action):
    trip = make_trip(admin_client)
    before = len(drafts_about(trip))
    refused = automate(admin_client, trip, body, action)
    assert refused.status_code == 422
    assert refused.json()["detail"]
    assert len(drafts_about(trip)) == before


def test_the_air_desk_message_never_goes_to_the_guest(admin_client, outbox):  # noqa: F811
    trip = make_trip(admin_client)
    with mock.patch.object(settings, "FLIGHT_CONCIERGE_EMAIL", "air-desk@guest-inbox.com"):
        assert preview(admin_client, trip, "draft_flight_coordination").json()["email"] == "air-desk@guest-inbox.com"
        saved = automate(admin_client, trip, action="draft_flight_coordination").json()
        assert approve(admin_client, saved["draft_id"]).status_code == 200
    assert outbox.call_args.kwargs["to_emails"] == ["air-desk@guest-inbox.com"]


def test_messages_need_a_signed_in_member_of_staff(admin_client):
    from fastapi.testclient import TestClient
    from backend.main import app

    trip = make_trip(admin_client)
    stranger = TestClient(app)
    assert preview(stranger, trip).status_code == 401
    assert automate(stranger, trip).status_code == 401


def test_bodywork_letters_only_say_what_was_booked(admin_client):
    trip = make_trip(admin_client, name="Bea Bodywork")
    booked = admin_client.post(f"{CRM}/cohorts/{trip['sanctuary_slug']}/schedule-bodywork-session", json={
        "client_name": "Bea Bodywork", "client_email": trip["client_email"], "practitioner_name": "Track Three Practitioner",
        "session_date": "2031-04-02", "requested_time_slot": "14:30",
    })
    assert booked.status_code == 200, booked.text
    with SessionLocal() as db:
        letter = db.query(ActionDraft).filter(ActionDraft.type == "bodywork_session_confirmation", ActionDraft.guest_name == "Bea Bodywork").one()
    assert "2:30 PM" in letter.content
    assert "Pavilion" not in letter.content and "neck" not in letter.content


def test_the_review_queue_names_the_address_a_letter_goes_to(admin_client):
    trip = make_trip(admin_client)
    draft_id = automate(admin_client, trip).json()["draft_id"]
    row = next(d for d in admin_client.get("/api/v1/drafts").json() if d["id"] == draft_id)
    assert (row["channel_target"], row["recipient"]) == ("Email", trip["client_email"])


# ──── Retreats and call notes ────

def test_each_retreat_has_its_own_airport(admin_client):
    with SessionLocal() as db:
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug.in_(["cozumel-2027", "nosara-2027"])).update({"gateway_airport": "PVR"})
        db.query(SanctuaryCohort).filter(SanctuaryCohort.slug == "bali-2027").update({"gateway_airport": "SUB"})
        db.commit()
    init_db()
    with SessionLocal() as db:
        airports = dict(db.query(SanctuaryCohort.slug, SanctuaryCohort.gateway_airport).all())
    assert (airports["cozumel-2027"], airports["nosara-2027"], airports["puerto-vallarta-2027"]) == ("CZM", "LIR", "PVR")
    assert airports["bali-2027"] == "SUB"


def test_a_booking_without_dates_takes_those_of_its_retreat(admin_client):
    assert make_trip(admin_client, slug="cozumel-2027")["dates"] == "April 1 – 5, 2027"
    assert make_trip(admin_client)["dates"] == "Dates to be confirmed"


@pytest.mark.parametrize("notes, retreat, room, airport", [
    ("Spoke with Nora Newcomer about Cozumel. She wants a private suite and flies from Houston.", "cozumel-2027", "Ocean View Single Suite", "IAH"),
    ("Spoke with Nora Newcomer about Cozumel, sharing with a friend.", "cozumel-2027", "Ocean View Double Suite", ""),
    ("Spoke with Nora Newcomer about Cozumel. She likes to nap.", "cozumel-2027", "Room not chosen yet", ""),
    ("Spoke with Nora Newcomer about Vallarta. She likes to nap.", "puerto-vallarta-2027", "Private Villa Sanctuary", ""),
])
def test_call_notes_are_filed_under_what_was_said(notes, retreat, room, airport):
    found = extract_entities_from_transcript(notes)
    assert (found["sanctuary_slug"], found["room_tier"], found["flight_request"]["departure_airport"]) == (retreat, room, airport)
    letter = found["welcome_email_draft"]
    assert "Nothing is booked yet" in letter
    assert "reservation" not in letter and "fly from ." not in letter


@pytest.mark.parametrize("slug, airport", [("cozumel-2027", "CZM"), ("nosara", "LIR"), ("somewhere-else", "")])
def test_an_approved_inquiry_flies_to_its_own_retreat(slug, airport):
    with SessionLocal() as db:
        assert _arrival_airport(db, slug) == airport
