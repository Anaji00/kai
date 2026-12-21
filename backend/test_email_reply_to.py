"""
Reply-To routing for outbound email:
- founder alerts reply to the guest, guest confirmations reply to Kareena (RESEND_REPLY_TO_EMAIL);
- a Reply-To value Resend would reject never costs us the email itself;
- the flight desk alert goes to the founders only, with guest fields escaped.
"""
from unittest.mock import MagicMock, patch

import pytest

from backend.config import settings
from backend.services import email_service
from backend.services.email_service import (
    _clean_reply_to,
    send_booking_confirmation,
    send_email_with_smtp_fallback,
    send_flight_request_alert,
)


@pytest.mark.parametrize(
    "value, expected",
    [
        ("guest@example.com", "guest@example.com"),
        ("  guest@example.com  ", "guest@example.com"),
        ("a&b@example.com", "a&b@example.com"),
        ("Kareena <kareena@grandtravelcruise.com>", "Kareena <kareena@grandtravelcruise.com>"),
        (None, None),
        ("", None),
        ("a@", None),
        ("no-at-sign", None),
        ("jo smith@example.com", None),
        ("a@example.com, b@example.com", None),
        ("a@example.com; b@example.com", None),
        ("a@example.com\r\nBcc: evil@example.com", None),
        ("a@example.com\nBcc: evil@example.com", None),
    ],
)
def test_clean_reply_to(value, expected):
    assert _clean_reply_to(value) == expected


def _ok(msg_id="re_ok"):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"id": msg_id}
    return resp


def _live(monkeypatch):
    monkeypatch.setattr(settings, "ENABLE_LIVE_EMAIL_DISPATCH", True)
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_key")
    monkeypatch.setattr(settings, "SMTP_HOST", "")
    monkeypatch.setattr(settings, "RESEND_REPLY_TO_EMAIL", "kareena@grandtravelcruise.com")


def test_valid_reply_to_is_sent_to_resend(monkeypatch):
    _live(monkeypatch)
    with patch.object(email_service.requests, "post", return_value=_ok()) as post:
        res = send_email_with_smtp_fallback(
            to_emails=["kareena@grandtravelcruise.com"], subject="s", text_body="t", reply_to="guest@example.com"
        )
    assert res["delivered"] is True
    assert post.call_args.kwargs["json"]["reply_to"] == "guest@example.com"


def test_invalid_reply_to_is_dropped_before_sending(monkeypatch):
    _live(monkeypatch)
    with patch.object(email_service.requests, "post", return_value=_ok()) as post:
        res = send_email_with_smtp_fallback(
            to_emails=["kareena@grandtravelcruise.com"], subject="s", text_body="t", reply_to="jo smith@x.com"
        )
    assert res["delivered"] is True
    assert "reply_to" not in post.call_args.kwargs["json"]


def test_resend_422_retries_once_without_reply_to(monkeypatch):
    _live(monkeypatch)
    rejected = MagicMock()
    rejected.status_code = 422
    rejected.text = '{"message":"Invalid `reply_to` field."}'
    sent_payloads = []

    def fake_post(url, json, headers, timeout):
        sent_payloads.append(dict(json))
        return rejected if len(sent_payloads) == 1 else _ok("re_retry")

    with patch.object(email_service.requests, "post", side_effect=fake_post):
        res = send_email_with_smtp_fallback(
            to_emails=["kareena@grandtravelcruise.com"], subject="s", text_body="t", reply_to="guest@example.com"
        )
    assert res["delivered"] is True
    assert res["message_id"] == "re_retry"
    assert len(sent_payloads) == 2
    assert sent_payloads[0]["reply_to"] == "guest@example.com"
    assert "reply_to" not in sent_payloads[1]


def test_resend_422_without_reply_to_is_not_retried(monkeypatch):
    _live(monkeypatch)
    rejected = MagicMock()
    rejected.status_code = 422
    rejected.text = '{"message":"Invalid `to` field."}'
    with patch.object(email_service.requests, "post", return_value=rejected) as post:
        res = send_email_with_smtp_fallback(to_emails=["guest@example.com"], subject="s", text_body="t")
    assert res["delivered"] is False
    post.assert_called_once()


def _calls_by_recipient(mock_send):
    return {tuple(c.kwargs["to_emails"]): c.kwargs for c in mock_send.call_args_list}


def test_booking_founder_alert_replies_to_guest_and_guest_copy_to_kareena(monkeypatch):
    _live(monkeypatch)
    delivered = {"delivered": True, "provider": "resend", "message_id": "re_x"}
    with patch.object(email_service, "send_email_with_smtp_fallback", return_value=delivered) as send:
        send_booking_confirmation(
            {"reference_code": "KAI-TEST1", "email": "a&b@example.com", "full_name": "Test Guest"},
            {"title": "Test Retreat", "dates": "Jan 1"},
        )
    founders = tuple(email_service._get_founder_recipients())
    calls = _calls_by_recipient(send)
    assert calls[founders]["reply_to"] == "a&b@example.com"
    assert "Replying to this email goes to the guest" in calls[founders]["html_body"]
    assert calls[("a&b@example.com",)]["reply_to"] == "kareena@grandtravelcruise.com"



def test_flight_alert_goes_to_founders_only_with_escaped_fields(monkeypatch):
    _live(monkeypatch)
    with patch.object(email_service, "send_email_with_smtp_fallback", return_value={"delivered": True}) as send:
        assert send_flight_request_alert(
            {
                "guest_name": "<img src=x onerror=alert(1)>",
                "email": "guest@example.com",
                "departure_airport": "IAH",
                "special_requests": "<script>x</script>",
            }
        ) is True
    send.assert_called_once()
    kwargs = send.call_args.kwargs
    assert tuple(kwargs["to_emails"]) == tuple(email_service._get_founder_recipients())
    assert "guest@example.com" not in kwargs["to_emails"]
    assert kwargs["reply_to"] == "guest@example.com"
    assert "<script>" not in kwargs["html_body"] and "<img src=x" not in kwargs["html_body"]
    assert "&lt;script&gt;" in kwargs["html_body"]
    assert "Replying to this email goes to the guest" in kwargs["html_body"]
