"""Regression tests for Track 2: approving and sending, merging, roommates, reminders, documents and audits."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import pytest
from fastapi import HTTPException

from backend.config import settings
from backend.database import SessionLocal, init_db
from backend.models import ActionDraft, AuditEvent, ClinicalAuditLog, SanctuaryCohort
from backend.routers import drafts as drafts_router
from backend.sidecar.models import (
    AICopilotConversationLog,
    CRMAdvisorTask,
    CRMClient,
    CRMTrip,
    DestinationReview,
    GuestDocumentBlob,
    GuestPortalSession,
    SmsDispatch,
    StagedVoucherDiff,
    StagingIntake,
    UploadedDocumentRecord,
)
from backend.sidecar.services import document_parser_service, messaging
from backend.sidecar.services.copilot_toolkit import execute_universal_action
from backend.sidecar.services.guest_profile import office_today, parse_trip_window
from backend.sidecar.services.milestone_scheduler import run_milestone_sweep
from backend.sidecar.services.reconciliation import audit_manifest_diff
from backend.sidecar.test_crm_review_fixes import CRM, approve, cancel, make_trip, outbox, pay  # noqa: F401

init_db()
DRAFTS = "/api/v1/drafts"


def make_draft(**fields):
    fields = {"type": "outreach", "guest_name": "Dora Draft", "recipient_email": "dora@guest-inbox.com", "content": "Hello", **fields}
    with SessionLocal() as db:
        draft = ActionDraft(**fields)
        db.add(draft)
        db.commit()
        return draft.id


def read_draft(draft_id):
    with SessionLocal() as db:
        return db.get(ActionDraft, draft_id)


def now(minutes=0):
    return datetime.now(timezone.utc) + timedelta(minutes=minutes)


# ──── Approving and sending ────

def test_a_draft_being_sent_cannot_be_edited_discarded_or_deleted(admin_client):
    draft = make_draft(status="dispatching", reviewed_at=now())
    assert admin_client.patch(f"{DRAFTS}/{draft}", json={"status": "pending_review", "content": "x"}).status_code == 409
    assert admin_client.post(f"{DRAFTS}/{draft}/discard").status_code == 409
    assert admin_client.delete(f"{DRAFTS}/{draft}").status_code == 409
    assert read_draft(draft).content == "Hello"


@pytest.mark.parametrize("status", ["approved", "sent"])
def test_a_sent_draft_keeps_its_record(admin_client, status):
    draft = make_draft(status=status)
    assert admin_client.delete(f"{DRAFTS}/{draft}").status_code == 409
    assert admin_client.post(f"{DRAFTS}/{draft}/discard").status_code == 409
    assert read_draft(draft) is not None


def test_a_failed_email_can_be_approved_again(admin_client, outbox):
    draft = make_draft()
    outbox.return_value = {"delivered": False, "error": "mailbox down"}
    assert approve(admin_client, draft).status_code == 502
    failed = next(d for d in admin_client.get(f"{DRAFTS}?status=dispatch_failed").json() if d["id"] == draft)
    assert failed["dispatch_error"] == "mailbox down"
    outbox.return_value = {"delivered": True, "message_id": "m2"}
    assert approve(admin_client, draft).status_code == 200
    assert outbox.call_args.kwargs["idempotency_key"] == f"draft-{draft}"


def test_an_error_after_sending_never_sends_twice(admin_client, outbox):
    draft = make_draft()
    with mock.patch.object(drafts_router, "_log_outbound_draft_to_crm", side_effect=RuntimeError("log failed")):
        res = approve(admin_client, draft)
    assert res.status_code == 200 and "Sent" in res.json()["dispatch_result"]["action_taken"]
    assert read_draft(draft).status == "approved"
    assert approve(admin_client, draft).status_code == 200
    assert outbox.call_count == 1


@pytest.mark.parametrize("reviewed_at", [None, now(-30)])
def test_a_crashed_send_is_finished_not_repeated(admin_client, outbox, reviewed_at):
    sent = make_draft(status="dispatching", reviewed_at=reviewed_at, provider_message_id="m1")
    assert approve(admin_client, sent).status_code == 200
    assert outbox.call_count == 0 and read_draft(sent).status == "approved"
    unsent = make_draft(status="dispatching", reviewed_at=reviewed_at)
    assert approve(admin_client, unsent).status_code == 200
    assert outbox.call_count == 1


def test_batch_approval_takes_only_routine_messages(admin_client, outbox):
    for category in ("all", "clinical", "intake"):
        assert admin_client.post(f"{DRAFTS}/batch-approve", json={"category": category}).status_code == 422
    kept = [make_draft(type=t) for t in ("clinical_document_review", "guest_intake", "sms_alert", "email_quarantine")]
    admin_client.post(f"{DRAFTS}/batch-approve", json={"category": "routine"})
    assert {read_draft(d).status for d in kept} == {"pending_review"}


def test_one_broken_draft_does_not_stop_the_batch(admin_client, outbox):
    first, second = make_draft(), make_draft()
    real = drafts_router._approve_and_dispatch

    def flaky(db, draft, operator, **kwargs):
        if draft.id == first:
            raise ValueError("boom")
        return real(db, draft, operator, **kwargs)

    with mock.patch.object(drafts_router, "_approve_and_dispatch", side_effect=flaky):
        res = admin_client.post(f"{DRAFTS}/batch-approve", json={"draft_ids": [first, second]}).json()
    assert (res["approved_count"], res["failed_count"]) == (1, 1)
    assert "boom" not in str(res)


def test_the_subject_line_is_not_repeated_in_the_letter(admin_client, outbox):
    assert approve(admin_client, make_draft(content="Subject: Your suite\n\nDear Dora")).status_code == 200
    assert outbox.call_args.kwargs["subject"] == "Your suite"
    assert outbox.call_args.kwargs["text_body"] == "Dear Dora"


@pytest.mark.parametrize("address", ["dora@vip.kai", "dora@example.com", "real@guest-inbox.com, dora@kai-guest.com"])
def test_made_up_addresses_are_never_mailed(admin_client, outbox, address):
    assert approve(admin_client, make_draft(recipient_email=address)).status_code == 502
    assert outbox.call_count == 0


def test_flight_desk_failure_is_reported(admin_client, outbox):
    outbox.return_value = {"delivered": False, "error": "desk mailbox full"}
    draft = make_draft(type="flight_coordination")
    with mock.patch.object(settings, "FLIGHT_CONCIERGE_EMAIL", "desk@guest-inbox.com"):
        res = approve(admin_client, draft)
    assert res.status_code == 502 and "desk mailbox full" in res.text


def test_flight_desk_is_not_mailed_while_live_email_is_off(admin_client):
    with mock.patch.object(drafts_router, "send_email_with_smtp_fallback") as send:
        res = approve(admin_client, make_draft(type="flight_coordination"))
    assert res.status_code == 200 and "not emailed" in res.text
    assert send.call_count == 0


def test_an_invitation_with_an_expired_link_is_refused(admin_client, outbox):
    old = make_draft(type="guest_companion_invitation", created_at=now(-60 * (settings.GUEST_PRIVATE_LINK_EXPIRE_HOURS + 1)))
    assert approve(admin_client, old).status_code == 409
    fresh = make_draft(type="guest_companion_invitation")
    assert approve(admin_client, fresh).status_code == 200
    assert outbox.call_args.kwargs["to_emails"] == ["dora@guest-inbox.com"]


def test_letters_stop_when_the_guest_changes_address_or_cancels(admin_client, outbox):
    trip = make_trip(admin_client)
    letter = admin_client.post(f"{CRM}/trips/{trip['id']}/upgrade", params={"new_tier": "Penthouse", "new_total_investment": 6000})
    receipt = pay(admin_client, trip["id"], 100, "T2-1").json()["draft_id"]
    note = make_draft(type="guest_email_confirmation", guest_name=trip["client_name"], recipient_email=trip["client_email"],
                      target_entity_type="crm_trips", target_entity_id=trip["id"])
    old_address = make_draft(type="guest_email_confirmation", guest_name=trip["client_name"], recipient_email="old@guest-inbox.com",
                             target_entity_type="crm_trips", target_entity_id=trip["id"])
    assert "email address has changed" in approve(admin_client, old_address).text
    packet = cancel(admin_client, trip).json()["draft_id"]
    assert approve(admin_client, note).status_code == 409
    assert approve(admin_client, receipt).status_code == 200  # money already received still gets its receipt
    assert approve(admin_client, packet).status_code == 200
    assert letter.status_code in (200, 404, 422)


# ──── Texts ────

def stage_text(words="Van at 3"):
    with SessionLocal() as db:
        sms = messaging.stage_operational_alert(db, "+15550100", "Kareena Islam", words)
        draft = db.query(ActionDraft).filter(ActionDraft.target_entity_id == sms.id).one()
        return sms.id, draft.id, draft.content


def twilio_client(create):
    return mock.patch.dict("sys.modules", {"twilio": mock.Mock(), "twilio.rest": mock.Mock(Client=lambda *a: mock.Mock(messages=mock.Mock(create=create)))})


def test_the_edited_text_is_the_one_sent(admin_client):
    stage_text("An older text to the same person")
    sms_id, draft, content = stage_text()
    create = mock.Mock(return_value=mock.Mock(sid="SM1"))
    with mock.patch.object(settings, "TWILIO_ACCOUNT_SID", "x"), mock.patch.object(settings, "TWILIO_AUTH_TOKEN", "y"), twilio_client(create):
        res = admin_client.post(f"{DRAFTS}/{draft}/approve", json={"updated_content": content.replace("at 3", "at 4")})
    assert res.status_code == 200, res.text
    assert create.call_args.kwargs["body"] == "Van at 4"
    with SessionLocal() as db:
        assert db.get(SmsDispatch, sms_id).status == "DISPATCHED"


def test_a_text_twilio_refuses_is_not_marked_sent(admin_client):
    sms_id, draft, _ = stage_text()
    create = mock.Mock(side_effect=RuntimeError("invalid number"))
    with mock.patch.object(settings, "TWILIO_ACCOUNT_SID", "x"), mock.patch.object(settings, "TWILIO_AUTH_TOKEN", "y"), twilio_client(create):
        assert approve(admin_client, draft).status_code == 502
        assert admin_client.post(f"/api/v1/sidecar/messaging/{sms_id}/dispatch", json={"operator_name": "x"}).status_code == 502
    with SessionLocal() as db:
        assert db.get(SmsDispatch, sms_id).status == "PENDING_APPROVAL"


def test_approving_without_twilio_says_nothing_was_sent(admin_client):
    _, draft, _ = stage_text()
    assert "no text was sent" in approve(admin_client, draft).json()["dispatch_result"]["action_taken"]


# ──── Changes behind a reviewer's back ────

def test_a_health_or_flight_change_after_the_draft_needs_another_look(admin_client):
    email = f"{uuid.uuid4().hex[:8]}@guest-inbox.com"
    intake = admin_client.post("/api/v1/sidecar/intakes", json={
        "client_name": f"Drift {uuid.uuid4().hex[:6]}", "email": email, "phone": "+15550100", "sanctuary_slug": f"r-{uuid.uuid4().hex[:6]}",
        "clinical_profile": {"dietary_notes": "vegan"}}).json()
    with SessionLocal() as db:
        draft = db.query(ActionDraft).filter(ActionDraft.target_entity_id == intake["id"], ActionDraft.type == "guest_intake").one().id
        db.get(StagingIntake, intake["id"]).flight_request = {"departure_airport": "ORD"}
        db.commit()
    res = approve(admin_client, draft)
    assert res.status_code == 409 and res.json()["detail"]["conflicting_fields"] == ["flight_details"]
    assert "ORD" not in res.text
    assert admin_client.post(f"{DRAFTS}/{draft}/approve", json={"force_override": True}).status_code == 200


def test_a_manifest_draft_resolves_only_its_own_differences(admin_client):
    def diff(slug):
        return StagedVoucherDiff(sanctuary_slug=slug, document_name="m.csv", status="PENDING_APPROVAL", discrepancies=[])
    with SessionLocal() as db:
        mine, other = diff("cozumel-2027"), diff("cozumel-2027")
        db.add_all([mine, other])
        db.commit()
        ids = mine.id, other.id
    draft = make_draft(type="manifest_discrepancy", guest_name="Cozumel-2027 Ground Manifest",
                       target_entity_type="staged_voucher_diffs", target_entity_id=str(ids[0]))
    assert approve(admin_client, draft).status_code == 200
    with SessionLocal() as db:
        assert [db.get(StagedVoucherDiff, i).status for i in ids] == ["RESOLVED", "PENDING_APPROVAL"]
    assert approve(admin_client, make_draft(type="manifest_discrepancy", guest_name="Cozumel-2027 Ground Manifest")).status_code == 200
    with SessionLocal() as db:
        assert db.get(StagedVoucherDiff, ids[1]).status == "RESOLVED"


# ──── Assistant ────

EXECUTE = "/api/v1/sidecar/copilot/execute-action"


def run_tool(client, tool, **fields):
    return client.post(EXECUTE, json={"action_type": tool, "form_type": tool, "fields": fields}).json()


def client_row(client_id):
    with SessionLocal() as db:
        return db.get(CRMClient, client_id)


def edit_client(client_id, **fields):
    with SessionLocal() as db:
        row = db.get(CRMClient, client_id)
        for key, value in fields.items():
            setattr(row, key, value)
        db.commit()


def test_the_assistant_changes_nothing_without_a_signed_in_operator(admin_client):
    guest = make_trip(admin_client)["client_id"]
    with SessionLocal() as db, pytest.raises(HTTPException) as refused:
        execute_universal_action("toggle_client_compliance", {"client_id": guest, "waiver_signed": True}, db=db)
    assert refused.value.status_code == 401
    assert client_row(guest).waiver_status != "SIGNED"


@pytest.mark.parametrize("said, status", [("false", "PENDING"), ("no", "PENDING"), ("true", "SIGNED"), (True, "SIGNED")])
def test_the_assistant_reads_yes_and_no_as_words(admin_client, said, status):
    guest = make_trip(admin_client)["client_id"]
    assert run_tool(admin_client, "toggle_client_compliance", client_id=guest, waiver_signed=said)["success"]
    assert client_row(guest).waiver_status == status


def test_the_assistant_refuses_an_unclear_yes_or_no(admin_client):
    guest = make_trip(admin_client)["client_id"]
    assert not run_tool(admin_client, "toggle_client_compliance", client_id=guest, waiver_signed="maybe")["success"]
    assert client_row(guest).waiver_status != "SIGNED"


def test_the_assistant_cannot_clear_a_guest_frozen_on_another_trip(admin_client):
    first = make_trip(admin_client)
    with SessionLocal() as db:
        db.get(CRMTrip, first["id"]).status = "MEDICAL_FREEZE"
        db.add(CRMTrip(client_id=first["client_id"], client_name="x", client_email="x@guest-inbox.com", crm_trip_id=f"t{uuid.uuid4().hex[:8]}",
                       title="Later", sanctuary_slug="nosara", dates="Oct 10–15, 2028", status="CONFIRMED", total_investment=100))
        db.commit()
    res = run_tool(admin_client, "toggle_client_compliance", client_id=first["client_id"], medical_cleared=True)
    assert not res["success"] and "hold" in res["error"]


def test_the_assistant_cannot_clear_a_guest_on_a_risky_medicine(admin_client):
    guest = make_trip(admin_client)["client_id"]
    edit_client(guest, health_notes="Takes sertraline every morning", medical_clearance_status="PENDING_REVIEW")
    assert not run_tool(admin_client, "toggle_client_compliance", client_id=guest, medical_cleared=True)["success"]


def test_a_new_allergy_sends_a_cleared_guest_back_to_review(admin_client):
    guest = make_trip(admin_client)["client_id"]
    edit_client(guest, medical_clearance_status="CLEARED", dietary_requirements="Vegan")
    assert run_tool(admin_client, "upsert_client", client_id=guest, dietary_requirements="Pescatarian")["success"]
    assert client_row(guest).medical_clearance_status == "CLEARED"
    assert run_tool(admin_client, "upsert_client", client_id=guest, dietary_requirements="Severe peanut allergy, carries an EpiPen")["success"]
    assert client_row(guest).medical_clearance_status == "PENDING_REVIEW"


def test_a_failed_step_stops_the_ones_after_it(admin_client):
    guest = make_trip(admin_client)["client_id"]
    res = admin_client.post(EXECUTE, json={"action_type": "universal_action_chain", "form_type": "universal_action_chain", "fields": {}, "steps": [
        {"tool_name": "toggle_client_compliance", "fields": {"client_id": "nobody", "waiver_signed": True}},
        {"tool_name": "toggle_client_compliance", "fields": {"client_id": guest, "waiver_signed": True}},
    ]}).json()
    assert not res["success"] and "not run" in res["summary"]
    assert client_row(guest).waiver_status != "SIGNED"


def test_a_change_that_cannot_be_recorded_is_not_saved(admin_client):
    guest = make_trip(admin_client)["client_id"]
    with mock.patch("backend.sidecar.services.copilot_toolkit.record_audit", side_effect=RuntimeError("audit down")):
        assert not run_tool(admin_client, "toggle_client_compliance", client_id=guest, waiver_signed=True)["success"]
    assert client_row(guest).waiver_status != "SIGNED"


def test_a_review_typed_in_by_staff_waits_for_approval(admin_client):
    name = f"Rita {uuid.uuid4().hex[:6]}"
    res = run_tool(admin_client, "somatic_review", guest_name=name, reflection_text="I slept well.", rating=5, stay_dates="May 2027", sanctuary_slug="nosara")
    assert res["success"], res
    with SessionLocal() as db:
        assert db.get(DestinationReview, res["record_id"]).status == "PENDING_REVIEW"
        draft = db.query(ActionDraft).filter(ActionDraft.target_entity_id == res["record_id"]).one().id
    assert approve(admin_client, draft).status_code == 200
    with SessionLocal() as db:
        assert db.get(DestinationReview, res["record_id"]).status == "PUBLISHED"


def test_streamed_answers_are_kept_like_the_others(admin_client):
    asked = f"What does tool {uuid.uuid4().hex} do?"
    assert admin_client.post("/api/v1/sidecar/copilot/chat/stream", json={"message": asked}).status_code == 200
    with SessionLocal() as db:
        log = db.query(AICopilotConversationLog).filter(AICopilotConversationLog.user_message == asked).one()
    assert log.assistant_response


# ──── Documents ────

UPLOAD = "/api/v1/sidecar/copilot/upload-document"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def upload(client, name, data, guest="Dina Document"):
    return client.post(UPLOAD, files={"file": (name, data, "application/octet-stream")}, data={"guest_name": guest})


@pytest.mark.parametrize("name, data", [("run.exe", b"MZ"), ("a.pdf", b"MZ not a pdf"), ("a.png", b"%PDF-1.4"), ("a.txt", b"ab\x00\x00cd"), ("noextension", b"hi")])
def test_files_that_are_not_what_they_claim_are_refused(admin_client, name, data):
    assert upload(admin_client, name, data).status_code == 422


@pytest.mark.parametrize("name, data, status", [
    ("scan.png", PNG, "PENDING_RN_REVIEW"),
    ("letter.txt", b"Dear Dr Lee, the patient was seen on Monday.", "PENDING_RN_REVIEW"),
    ("letter.txt", b"She has a pacemaker.", "ATTENTION_NEEDED"),
    ("rooms.csv", b"room,name\n12,Ann", "CLEARED"),
])
def test_only_a_readable_file_without_health_information_is_cleared(admin_client, name, data, status):
    doc = upload(admin_client, name, data).json()
    assert doc["safety_clearance_status"] == status
    with SessionLocal() as db:
        drafts = db.query(ActionDraft).filter(ActionDraft.target_entity_id == doc["id"]).count()
    assert drafts == (0 if status == "CLEARED" else 1)


def test_approving_a_document_clears_that_document_only(admin_client):
    guest = f"Two Files {uuid.uuid4().hex[:6]}"
    first, second = (upload(admin_client, "scan.png", PNG, guest).json()["id"] for _ in range(2))
    with SessionLocal() as db:
        draft = db.query(ActionDraft).filter(ActionDraft.target_entity_id == first).one().id
    assert approve(admin_client, draft).status_code == 200
    with SessionLocal() as db:
        assert [db.get(UploadedDocumentRecord, i).safety_clearance_status for i in (first, second)] == ["CLEARED", "PENDING_RN_REVIEW"]


@pytest.mark.parametrize("text, flights", [
    ("Arriving on UA 1420", ["UA 1420"]), ("Flight B6 623 lands at noon", ["B6 623"]),
    ("Vitamin B6 100 mg daily", []), ("Room KB 204, form HIV 12, at 9 AM 2027", []),
])
def test_only_real_flight_numbers_are_read(text, flights):
    assert document_parser_service._flight_numbers(text) == flights


@pytest.mark.parametrize("name, safe", [
    ("..", "uploaded_document"), (".", "uploaded_document"), ("../../etc/passwd", "passwd"), ("C:\\temp\\scan.pdf", "scan.pdf"),
    ("x" * 300 + ".pdf", "x" * 116 + ".pdf"),
])
def test_file_names_are_made_safe(name, safe):
    assert document_parser_service.sanitize_filename(name) == safe


def test_opening_a_guest_document_is_recorded_and_a_pdf_is_downloaded(admin_client):
    guest = make_trip(admin_client)["client_id"]
    names = {"d-pdf": "passport.pdf", "d-img": "passport.png"}
    with SessionLocal() as db:
        for doc_id, name in names.items():
            db.add(GuestDocumentBlob(doc_id=f"{doc_id}-{guest}", client_id=guest, doc_type="passport", original_filename=name,
                                     content_type="x", size_bytes=3, file_bytes=b"abc"))
        db.commit()
    edit_client(guest, uploaded_documents=[{"id": f"{d}-{guest}", "doc_type": "passport", "original_filename": n} for d, n in names.items()])
    pdf, image = (admin_client.get(f"{CRM}/clients/{guest}/documents/{d}-{guest}") for d in names)
    assert pdf.headers["content-disposition"].startswith("attachment")
    assert image.headers["content-disposition"].startswith("inline")
    with SessionLocal() as db:
        assert db.query(AuditEvent).filter(AuditEvent.action == "document.downloaded", AuditEvent.entity_id == guest).count() == 2
        assert db.query(ClinicalAuditLog).filter(ClinicalAuditLog.details.contains(guest)).count() == 2


def test_settling_a_manifest_difference_names_the_signed_in_operator(admin_client):
    with SessionLocal() as db:
        diff = StagedVoucherDiff(sanctuary_slug="nosara", document_name="m.csv", status="PENDING_APPROVAL", discrepancies=[])
        db.add(diff)
        db.commit()
        diff_id = diff.id
    assert admin_client.post(f"/api/v1/sidecar/reconciliation/diffs/{diff_id}/resolve?operator_name=Somebody+Else").status_code == 200
    with SessionLocal() as db:
        assert db.get(StagedVoucherDiff, diff_id).reviewed_by != "Somebody Else"
        assert db.query(AuditEvent).filter(AuditEvent.action == "manifest_diff.resolved", AuditEvent.entity_id == diff_id).count() == 1


# ──── Merging guests ────

def save(row):
    with SessionLocal() as db:
        db.add(row)
        db.commit()
        return row.id


def change(model, row_id, **values):
    with SessionLocal() as db:
        db.query(model).filter(model.id == row_id).update(values)
        db.commit()


def read(model, row_id):
    with SessionLocal() as db:
        return db.get(model, row_id)


def email_of(trip):
    return read(CRMClient, trip["client_id"]).email


def merge(client, primary, duplicate):
    res = client.post(f"{CRM}/clients/merge", json={"primary_client_id": primary["client_id"], "duplicate_client_id": duplicate["client_id"]})
    assert res.status_code == 200, res.text


def test_a_merge_moves_everything_filed_under_the_old_address(admin_client):
    kept, dup = make_trip(admin_client), make_trip(admin_client)
    old = email_of(dup)
    with SessionLocal() as db:
        session = GuestPortalSession(email=old.upper(), client_name="Old Name", token_hash=uuid.uuid4().hex, expires_at=now(60))
        intake = StagingIntake(client_name="Old Name", email=old, sanctuary_slug=dup["sanctuary_slug"])
        db.add_all([session, intake])
        db.commit()
        ids = session.id, intake.id
    letter = make_draft(recipient_email=old)
    sent = make_draft(recipient_email=old, status="approved")
    merge(admin_client, kept, dup)
    new = email_of(kept)
    assert read(GuestPortalSession, ids[0]).email == read(StagingIntake, ids[1]).email == read_draft(letter).recipient_email == new
    assert read(CRMTrip, dup["id"]).client_email == new
    assert read_draft(sent).recipient_email == old  # what was sent stays as it was sent


def test_a_real_address_replaces_a_made_up_one_in_a_merge(admin_client):
    kept, dup = make_trip(admin_client, email=f"walkin-{uuid.uuid4().hex[:8]}@kai-guest.com"), make_trip(admin_client)
    real = email_of(dup)
    merge(admin_client, kept, dup)
    assert email_of(kept) == real and read(CRMTrip, kept["id"]).client_email == real


@pytest.mark.parametrize("notes, status", [(None, "CLEARED"), ("Takes lithium", "PENDING_REVIEW")])
def test_a_clearance_does_not_cover_the_other_profiles_notes(admin_client, notes, status):
    kept, dup = make_trip(admin_client), make_trip(admin_client)
    change(CRMClient, kept["client_id"], medical_clearance_status="CLEARED")
    change(CRMClient, dup["client_id"], medical_clearance_status="PENDING_REVIEW", health_notes=notes)
    merge(admin_client, kept, dup)
    assert read(CRMClient, kept["client_id"]).medical_clearance_status == status


# ──── Roommates ────

def pair(client, slug, first, second):
    return client.post(f"{CRM}/cohorts/{slug}/pair-roommates", json={"primary_trip_id": first, "secondary_trip_id": second})


def roommates(client):
    slug = f"cohort-{uuid.uuid4().hex[:8]}"
    trips = [make_trip(client, slug=slug, name=f"Room Mate{i} {uuid.uuid4().hex[:5]}") for i in range(3)]
    return slug, trips


def test_a_booking_cannot_be_its_own_roommate(admin_client):
    slug, (a, _, _) = roommates(admin_client)
    assert pair(admin_client, slug, a["id"], a["crm_trip_id"]).status_code == 422
    assert read(CRMTrip, a["id"]).companion_trip_id is None


def test_a_new_roommate_ends_the_old_link_on_every_record(admin_client):
    slug, (a, b, c) = roommates(admin_client)
    assert pair(admin_client, slug, a["id"], b["id"]).status_code == 200
    assert pair(admin_client, slug, a["crm_trip_id"], c["id"]).status_code == 200
    assert read(CRMTrip, b["id"]).companion_trip_id is None and read(CRMClient, b["client_id"]).companion_id is None
    assert read(CRMClient, a["client_id"]).companion_id == c["client_id"]


def test_cancelling_frees_the_roommate(admin_client):
    slug, (a, b, _) = roommates(admin_client)
    assert pair(admin_client, slug, a["id"], b["id"]).status_code == 200
    assert cancel(admin_client, a).status_code == 200
    assert read(CRMTrip, b["id"]).companion_trip_id is None and read(CRMClient, b["client_id"]).companion_id is None


# ──── Retreat operations ────

def test_bad_weather_moves_one_day_of_one_retreat(admin_client):
    slug = f"storm-{uuid.uuid4().hex[:6]}"
    blocks = [
        {"day": 1, "title": "Beach walk", "description": "Shoes off", "activity": "Outdoor Ocean Hydrotherapy Circuit"},
        {"day": 2, "title": "Pranayama", "description": "Bring a mat", "activity": "Sunrise Banderas Bay Beach Pranayama"},
    ]
    here, there, quote = (make_trip(admin_client, slug=s) for s in (slug, f"{slug}-north", slug))
    for trip, status in ((here, "IN_PROGRESS"), (there, "CONFIRMED"), (quote, "PROPOSED_ITINERARY")):
        change(CRMTrip, trip["id"], status=status, dates="April 1 – 4, 2031", itinerary_blocks=blocks)
    res = admin_client.post(f"{CRM}/cohorts/{slug}/weather-itinerary-pivot", json={"affected_date": "2031-04-02", "weather_event": "Squall"})
    assert res.json()["updated_trips_count"] == 1
    first, second = read(CRMTrip, here["id"]).itinerary_blocks
    assert first == blocks[0]
    assert (second["title"], second["description"]) == ("Pranayama", "Bring a mat") and second["location"].startswith("Indoors")
    assert read(CRMTrip, there["id"]).itinerary_blocks == read(CRMTrip, quote["id"]).itinerary_blocks == blocks


def test_a_charter_keeps_the_rest_of_the_flight_record(admin_client):
    trip = make_trip(admin_client)
    change(CRMTrip, trip["id"], smart_flight={"flight_number": "UA 123", "transfer_driver": "Luis"})
    assert admin_client.post(f"{CRM}/trips/{trip['id']}/private-charter-manifest", json={}).status_code == 200
    assert read(CRMTrip, trip["id"]).smart_flight["transfer_driver"] == "Luis"


def test_bodywork_needs_a_booking_and_never_runs_past_midnight(admin_client):
    trip = make_trip(admin_client)
    url = f"{CRM}/cohorts/{trip['sanctuary_slug']}/schedule-bodywork-session"
    body = {"client_name": "Guest", "session_date": "2031-04-02", "requested_time_slot": "22:30", "practitioner_name": uuid.uuid4().hex}
    assert admin_client.post(url, json={**body, "client_email": "nobody@guest-inbox.com"}).status_code == 404
    mine = {**body, "client_email": email_of(trip)}
    assert admin_client.post(url, json=mine).json()["allocated"] is True
    taken = admin_client.post(url, json=mine).json()
    assert taken["allocated"] is False and taken["offered_adjacent_slot"] is None


# ──── Reminders ────

def retreat_with_guest(client, dates="March 10 – 13, 2031", status="CONFIRMED", **trip_values):
    slug = f"remind-{uuid.uuid4().hex[:8]}"
    save(SanctuaryCohort(slug=slug, title="Test", destination="Test", country="Mexico", dates=dates, year=2031))
    trip = make_trip(client, slug=slug)
    change(CRMTrip, trip["id"], status=status, dates=dates, **trip_values)
    return slug, trip


def sweep(slug, today=date(2031, 1, 9)):
    with SessionLocal() as db:
        run_milestone_sweep(db, today=today, target_slug=slug)


def reminders(trip):
    with SessionLocal() as db:
        return db.query(ActionDraft).filter(ActionDraft.target_entity_id == trip["id"], ActionDraft.type == "pre_departure_chaser").all()


@pytest.mark.parametrize("status", ["pending_review", "approved"])
def test_a_reminder_by_hand_does_not_repeat_the_daily_one(admin_client, status):
    slug, trip = retreat_with_guest(admin_client)
    sweep(slug)
    [first] = reminders(trip)
    change(ActionDraft, first.id, status=status)
    milestone = json.loads(first.staged_patch_json)["milestone"]
    assert admin_client.post(f"{CRM}/cohorts/{slug}/chaser-batch", json={"milestone": milestone}).json()["staged_count"] == 0
    sweep(slug)
    assert len(reminders(trip)) == 1


@pytest.mark.parametrize("status", ["INQUIRY", "PROPOSED_ITINERARY", "CANCELLED"])
def test_only_agreed_bookings_get_reminders(admin_client, status):
    slug, trip = retreat_with_guest(admin_client, status=status)
    sweep(slug)
    admin_client.post(f"{CRM}/cohorts/{slug}/chaser-batch", json={"milestone": "T-60"})
    assert reminders(trip) == []


def test_reminders_leave_out_what_is_already_settled(admin_client):
    slug, trip = retreat_with_guest(admin_client, smart_flight={"self_arranged": True})
    change(CRMClient, trip["client_id"], waiver_status="EXEMPT", dietary_requirements="Vegan")
    assert pay(admin_client, trip["id"], 5000).status_code == 200
    sweep(slug)
    [letter] = reminders(trip)
    # The health form is still to review, but that is the nurse's work, so the guest is not asked for it.
    assert "- Your passport" in letter.content and letter.content.count("\n- ") == 1


@pytest.mark.parametrize("text, first, last", [
    ("Dec 28 – Jan 2, 2027", date(2026, 12, 28), date(2027, 1, 2)),
    ("May 28 – Jun 2, 2027", date(2027, 5, 28), date(2027, 6, 2)),
    ("Feb 27 – 29, 2028", date(2028, 2, 27), date(2028, 2, 29)),
    ("2027-04-01 to 2027-04-04", date(2027, 4, 1), date(2027, 4, 4)),
    ("2027-04-01", date(2027, 4, 1), date(2027, 4, 1)),
    ("Fall 2027", None, None),
])
def test_retreat_dates_are_read_as_written(text, first, last):
    assert parse_trip_window(text) == (first, last)


def test_a_new_payment_deadline_moves_the_open_checklist_task(admin_client):
    slug, trip = retreat_with_guest(admin_client)
    url = f"{CRM}/trips/{trip['id']}/task-templates"
    template = admin_client.get(url).json()["templates"][0]
    assert admin_client.post(url, json={"template_id": template["id"]}).status_code == 200

    def due_dates():
        with SessionLocal() as db:
            return {t.title: t.due_date for t in db.query(CRMAdvisorTask).filter(CRMAdvisorTask.trip_id == trip["id"])}

    before = due_dates()
    res = admin_client.patch(f"{CRM}/cohorts/{slug}", json={"final_payment_due_date": "2030-11-01"})
    assert res.status_code == 200, res.text
    after = due_dates()
    moved = [t for t in before if before[t] != after[t]]
    assert moved and all("pay" in t.lower() or "balance" in t.lower() for t in moved), moved


# ──── Today ────

def day(offset):
    return (office_today() + timedelta(days=offset)).isoformat()


def today_rows(client, section, trip):
    return [r for r in client.get(f"{CRM}/today").json()[section] if r["client_id"] == trip["client_id"]]


def test_money_owed_after_the_retreat_stays_on_today(admin_client):
    _, trip = retreat_with_guest(admin_client, dates=f"{day(-10)} to {day(-7)}", status="COMPLETED")
    [owed] = today_rows(admin_client, "payments", trip)
    assert owed["kind"] == "Balance" and owed["amount"] == 5000
    assert today_rows(admin_client, "arrivals", trip) == []


def test_a_passport_is_checked_for_every_trip(admin_client):
    _, first = retreat_with_guest(admin_client, dates=f"{day(20)} to {day(23)}")
    _, second = retreat_with_guest(admin_client, dates=f"{day(300)} to {day(303)}")
    change(CRMTrip, second["id"], client_id=first["client_id"])
    change(CRMClient, first["client_id"], passport_expiry=day(260))
    [row] = today_rows(admin_client, "passports", first)
    assert row["blocks_travel"] and row["trip_id"] == second["id"]


def test_a_booking_without_dates_uses_the_retreats(admin_client):
    _, trip = retreat_with_guest(admin_client, dates=f"{day(5)} to {day(8)}")
    change(CRMTrip, trip["id"], dates="Fall 2027")
    assert len(today_rows(admin_client, "arrivals", trip)) == 1


# ──── Comparing with the hotel's list ────

def compare(slug, *guests):
    with SessionLocal() as db:
        diff = audit_manifest_diff(db, slug, [{"name": n, "room": r} for n, r in guests])
        draft = db.query(ActionDraft).filter(ActionDraft.target_entity_id == str(diff.id), ActionDraft.type == "manifest_discrepancy").first()
        return diff, [d["type"] for d in diff.discrepancies], draft.content if draft else ""


def test_the_hotel_list_is_compared_with_live_bookings(admin_client):
    slug, trip = retreat_with_guest(admin_client, room_tier="Garden Suite")
    change(SanctuaryCohort, read_cohort_id(slug), capacity_limit=1)
    change(CRMTrip, trip["id"], client_name="Ana Twin")
    gone = make_trip(admin_client, slug=f"{slug}-x", name="Ana Gone")
    change(CRMTrip, gone["id"], status="CANCELLED", sanctuary_slug=slug)
    save(StagingIntake(client_name="Ana Gone", email=email_of(gone), sanctuary_slug=slug, status="APPROVED"))

    diff, kinds, _ = compare(slug, ("Ana Twin", "Garden Suite"))
    assert (diff.crm_cohort_count, diff.cohort_cap, kinds) == (1, 1, [])
    _, kinds, _ = compare(slug, ("TWIN, ANA MS.", ""))
    assert kinds == ["ROOM_NOT_ASSIGNED"]
    diff, kinds, letter = compare(slug, ("Ana Twin", "Garden Suite"), ("Ana Twin", "Garden Suite"), ("Q One", ""), ("Z Two", ""))
    assert diff.over_capacity == "YES" and kinds.count("UNREGISTERED_MANIFEST_GUEST") == 3
    assert "and 1 more" in letter


def read_cohort_id(slug):
    with SessionLocal() as db:
        return db.query(SanctuaryCohort.id).filter(SanctuaryCohort.slug == slug).scalar()


def test_the_open_list_holds_waiting_and_failed_messages(admin_client):
    waiting, failed, sent = make_draft(), make_draft(status="dispatch_failed"), make_draft(status="approved")
    listed = {d["id"] for d in admin_client.get(f"{DRAFTS}?status=open&limit=500").json()}
    assert {waiting, failed} <= listed and sent not in listed


# ──── Buttons that used to go through the assistant ────

def test_a_paid_total_is_corrected_only_from_what_was_on_screen(admin_client):
    trip = make_trip(admin_client)
    assert pay(admin_client, trip["id"], 500).status_code == 200
    url = f"{CRM}/trips/{trip['id']}/paid-total"
    assert admin_client.post(url, json={"amount_paid": 900, "expected_paid": 0}).status_code == 409
    assert admin_client.post(url, json={"amount_paid": 9000, "expected_paid": 500}).status_code == 422
    assert admin_client.post(url, json={"amount_paid": 900, "expected_paid": 500}).json()["amount_paid"] == 900
    assert [line["amount"] for line in read(CRMTrip, trip["id"]).payment_history] == [500, 400]
    assert cancel(admin_client, trip).status_code == 200
    assert admin_client.post(url, json={"amount_paid": 100, "expected_paid": 900}).status_code in (409, 422)


def test_deleting_a_booking_keeps_the_guest(admin_client):
    trip, paid = make_trip(admin_client), make_trip(admin_client)
    assert pay(admin_client, paid["id"], 100).status_code == 200
    assert admin_client.delete(f"{CRM}/trips/{paid['id']}").status_code == 409
    assert admin_client.delete(f"{CRM}/trips/{trip['id']}").status_code == 200
    guest = read(CRMClient, trip["client_id"])
    assert read(CRMTrip, trip["id"]) is None and guest.total_trips_count == 0 and guest.total_lifetime_spend == 0
    assert admin_client.delete(f"{CRM}/trips/{trip['id']}").status_code == 404


def test_splitting_a_booking(admin_client):
    slug, trip = retreat_with_guest(admin_client)
    change(SanctuaryCohort, read_cohort_id(slug), capacity_limit=1)
    url = f"{CRM}/trips/{trip['id']}/split"
    mate = f"mate-{uuid.uuid4().hex[:6]}@guest-inbox.com"
    body = {"companion_name": "Sam Mate", "companion_email": mate, "expected_total": 5000}
    assert admin_client.post(url, json={**body, "expected_total": 4000}).status_code == 409
    full = admin_client.post(url, json=body)
    assert full.status_code == 422 and "full" in full.json()["detail"]
    with SessionLocal() as db:
        assert not db.query(CRMClient).filter(CRMClient.email == mate).count()  # nothing is left behind
    change(SanctuaryCohort, read_cohort_id(slug), capacity_limit=2)
    assert admin_client.post(url, json=body).status_code == 200
    half = read(CRMTrip, trip["id"])
    other = read(CRMTrip, half.companion_trip_id)
    assert (half.total_investment, other.total_investment, other.client_email) == (2500, 2500, mate)


def test_waivers_are_signed_for_the_selected_guests_only(admin_client):
    trips = [make_trip(admin_client) for _ in range(3)]
    change(CRMClient, trips[1]["client_id"], waiver_status="EXEMPT")
    res = admin_client.post(f"{CRM}/trips/bulk-action", json={"trip_ids": [t["id"] for t in trips[:2]], "action": "sign_waivers"}).json()
    assert res["affected_count"] == 1 and len(res["skipped"]) == 1
    assert [read(CRMClient, t["client_id"]).waiver_status for t in trips] == ["SIGNED", "EXEMPT", "PENDING"]


# ──── Saving a pasted confirmation ────

def pasted(**fields):
    tag = uuid.uuid4().hex[:8]
    return {
        "client_name": "Paula Paste", "client_email": f"paula-{tag}@guest-inbox.com", "sanctuary_slug": f"paste-{tag}",
        "dates": "April 1 – 4, 2031", "total_investment": 5000, "client_phone": "+1 713 555 0142", "client_diet": "Peanut allergy",
        "companion_name": "Colin Paste", "companion_email": f"colin-{tag}@guest-inbox.com",
        "reservation_number": str(uuid.uuid4().int)[:8], "itinerary_blocks": [], **fields,
    }


def people(*emails):
    with SessionLocal() as db:
        return [db.query(CRMClient).filter(CRMClient.email == e).first() for e in emails]


def test_a_pasted_booking_saves_everyone_together(admin_client):
    body = pasted(initial_amount_paid=1500)
    trip = admin_client.post(f"{CRM}/trips", json=body).json()["trip"]
    guest, companion = people(body["client_email"], body["companion_email"])
    assert (guest.companion_id, companion.companion_id) == (companion.id, guest.id)
    assert guest.phone and guest.dietary_requirements == "Peanut allergy"
    assert read(CRMTrip, trip["id"]).smart_flight["vax_reservation_number"] == body["reservation_number"]
    again = admin_client.post(f"{CRM}/trips", json=pasted(reservation_number=body["reservation_number"]))
    assert again.status_code == 409 and "already saved" in again.json()["detail"]


def test_a_refused_pasted_booking_leaves_nothing_behind(admin_client):
    body = pasted(initial_amount_paid=9000)
    assert admin_client.post(f"{CRM}/trips", json=body).status_code == 422
    assert people(body["client_email"], body["companion_email"]) == [None, None]
    assert admin_client.post(f"{CRM}/trips", json=pasted(companion_email=None)).status_code == 422


def test_a_pasted_booking_never_replaces_what_is_on_file(admin_client):
    first = pasted(client_phone=None, client_diet="Vegan", companion_name=None)
    assert admin_client.post(f"{CRM}/trips", json=first).status_code == 200
    second = pasted(client_email=first["client_email"], companion_name=None)
    assert admin_client.post(f"{CRM}/trips", json=second).status_code == 200
    [guest] = people(first["client_email"])
    assert guest.dietary_requirements == "Vegan" and guest.phone == second["client_phone"]


def test_a_new_allergy_from_a_pasted_booking_goes_back_to_the_nurse(admin_client):
    trip = make_trip(admin_client)
    change(CRMClient, trip["client_id"], medical_clearance_status="CLEARED")
    body = pasted(client_email=email_of(trip), companion_name=None)
    assert admin_client.post(f"{CRM}/trips", json=body).status_code == 200
    assert read(CRMClient, trip["client_id"]).medical_clearance_status == "PENDING_REVIEW"


# ──── Connected services ────

def test_connected_services_show_what_really_arrived(admin_client):
    with mock.patch.object(type(settings), "uses_published_secret", return_value=True):
        rows = {p["id"]: p for p in admin_client.get("/api/v1/sidecar/webhooks/providers").json()["providers"]}
    assert rows["whatsapp_cloud"]["webhook_url"] == "/api/v1/sidecar/webhook/whatsapp"
    assert rows["whatsapp_cloud"]["enabled"] is False  # a live site with the token printed in the code
    logged = admin_client.get("/api/v1/sidecar/webhooks/events").json()
    assert not any(row["id"].startswith("log_sample") for row in logged)
