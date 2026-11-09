"""Phase 2.1 / 2.3: notifier, providers (mocked HTTP), E.164, demo safety."""

from __future__ import annotations

import asyncio
import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest

from backend import config, db, notify
from backend.notify import messages, phones

OWNER = "+12145550100"
BIZ = config.business()["business_name"]
DEMO_PHONE = "+923001234567"
CALLER_TYPED = "214-555-0199"


class Recorder:
    """Mock provider endpoint: records requests, answers with `response`."""

    def __init__(self, response: httpx.Response | None = None, raise_exc: Exception | None = None):
        self.response = response
        self.raise_exc = raise_exc
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.raise_exc:
            raise self.raise_exc
        return self.response


def install(rec: Recorder) -> Recorder:
    notify.set_transport(httpx.MockTransport(rec))
    return rec


def send(**kw) -> dict:
    kw.setdefault("call_id", "CL-test")
    kw.setdefault("purpose", "owner_emergency")
    kw.setdefault("body", "hello")
    kw.setdefault("audience", "owner")
    kw.setdefault("to", OWNER)
    return asyncio.run(notify.send(**kw))


@pytest.fixture
def twilio_env(monkeypatch):
    monkeypatch.setenv("NOTIFY_PROVIDER", "twilio")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC_test_sid")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+15005550006")
    monkeypatch.setenv("OWNER_ALERT_TO", OWNER)


@pytest.fixture
def whatsapp_env(monkeypatch):
    monkeypatch.setenv("NOTIFY_PROVIDER", "whatsapp")
    monkeypatch.setenv("WHATSAPP_TOKEN", "wa-test-token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "1234567890")
    monkeypatch.setenv("OWNER_ALERT_TO", OWNER)


def form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


# ------------------------------------------------------------- phone numbers


@pytest.mark.parametrize("raw, expected", [
    ("214-555-0199", "+12145550199"),
    ("(214) 555 0199", "+12145550199"),
    ("+1 214.555.0199", "+12145550199"),
    ("+923001234567", "+923001234567"),
    ("555-0123", None),          # no area code
    ("03001234567", None),       # local Pakistani format: needs +92
    ("not a number", None),
    ("", None),
])
def test_e164_normalization(raw, expected):
    assert phones.to_e164(raw) == expected


def test_mask():
    assert notify.mask("+12145550100") == "+1 •••• 0100"
    assert notify.mask("+923001234567") == "+92 •••• 4567"
    assert notify.mask("") == ""


# -------------------------------------------------------------------- twilio


def test_twilio_sends_sms_and_records_it(twilio_env):
    rec = install(Recorder(httpx.Response(201, json={"sid": "SM123", "status": "queued"})))
    row = send(body="🚨 EMERGENCY test")
    assert row["status"] == "sent" and row["provider_id"] == "SM123"
    assert row["channel"] == "twilio" and row["recipient"] == OWNER

    (req,) = rec.requests
    assert str(req.url) == "https://api.twilio.com/2010-04-01/Accounts/AC_test_sid/Messages.json"
    assert req.headers["authorization"] == "Basic " + base64.b64encode(b"AC_test_sid:test-token").decode()
    assert form(req) == {"To": OWNER, "From": "+15005550006", "Body": "🚨 EMERGENCY test"}
    assert db.list_notifications("CL-test")[0]["status"] == "sent"


def test_twilio_messaging_service_sid(twilio_env, monkeypatch):
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "MG0123456789abcdef")
    rec = install(Recorder(httpx.Response(201, json={"sid": "SM1"})))
    send()
    assert form(rec.requests[0])["MessagingServiceSid"] == "MG0123456789abcdef"
    assert "From" not in form(rec.requests[0])


def test_twilio_rejection_is_recorded_as_failed(twilio_env):
    install(Recorder(httpx.Response(400, json={
        "code": 21608, "message": "The number is unverified. Trial accounts cannot send messages to unverified numbers",
    })))
    row = send()
    assert row["status"] == "failed"
    assert "21608" in row["error"] and "unverified" in row["error"]


def test_twilio_network_error_is_failed_not_a_crash(twilio_env):
    install(Recorder(raise_exc=httpx.ConnectError("no route to host")))
    row = send()
    assert row["status"] == "failed" and "ConnectError" in row["error"]


def test_twilio_missing_credentials_fails_without_calling_out(twilio_env, monkeypatch):
    monkeypatch.delenv("TWILIO_AUTH_TOKEN")
    rec = install(Recorder(httpx.Response(201, json={})))
    row = send()
    assert row["status"] == "failed" and "TWILIO_AUTH_TOKEN" in row["error"]
    assert rec.requests == []


# ------------------------------------------------------------------ whatsapp


def test_whatsapp_sends_text_message(whatsapp_env):
    rec = install(Recorder(httpx.Response(200, json={
        "messaging_product": "whatsapp", "messages": [{"id": "wamid.ABC"}],
    })))
    row = send(body="Callback needed: test")
    assert row["status"] == "sent" and row["provider_id"] == "wamid.ABC"

    (req,) = rec.requests
    assert str(req.url) == "https://graph.facebook.com/v23.0/1234567890/messages"
    assert req.headers["authorization"] == "Bearer wa-test-token"
    assert json.loads(req.content) == {
        "messaging_product": "whatsapp", "recipient_type": "individual", "to": "12145550100",
        "type": "text", "text": {"preview_url": False, "body": "Callback needed: test"},
    }


def test_whatsapp_api_version_is_configurable(whatsapp_env, monkeypatch):
    monkeypatch.setenv("WHATSAPP_API_VERSION", "24.0")
    rec = install(Recorder(httpx.Response(200, json={"messages": [{"id": "x"}]})))
    send()
    assert "/v24.0/" in str(rec.requests[0].url)


def test_whatsapp_error_is_recorded(whatsapp_env):
    install(Recorder(httpx.Response(400, json={"error": {
        "message": "Recipient phone number not in allowed list", "code": 131030}})))
    row = send()
    assert row["status"] == "failed" and "131030" in row["error"]


# ------------------------------------------------------- skipping and routing


def test_owner_number_missing_is_skipped(twilio_env, monkeypatch):
    monkeypatch.delenv("OWNER_ALERT_TO")
    rec = install(Recorder(httpx.Response(201, json={})))
    row = send(to=notify.owner_recipient())
    assert row["status"] == "skipped" and "OWNER_ALERT_TO" in row["error"]
    assert rec.requests == []


def test_unnormalizable_number_is_skipped(twilio_env):
    rec = install(Recorder(httpx.Response(201, json={})))
    row = send(to="555-0123")
    assert row["status"] == "skipped" and "E.164" in row["error"]
    assert rec.requests == []


def test_unknown_provider_fails(monkeypatch):
    monkeypatch.setenv("NOTIFY_PROVIDER", "carrier-pigeon")
    row = send()
    assert row["status"] == "failed" and "carrier-pigeon" in row["error"]


def test_console_logs_and_counts_as_sent():
    row = send(to="")
    assert row["status"] == "sent" and row["channel"] == "console"


# --------------------------------------------------------------- demo safety


def test_demo_mode_never_messages_the_caller_typed_number(twilio_env, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_RECIPIENT", DEMO_PHONE)
    rec = install(Recorder(httpx.Response(201, json={"sid": "SM9"})))
    row = send(purpose="caller_confirmation", audience="caller", to=CALLER_TYPED, body="Your appointment is confirmed.")

    (req,) = rec.requests
    assert form(req)["To"] == DEMO_PHONE
    assert form(req)["Body"] == f"[DEMO to {CALLER_TYPED}] Your appointment is confirmed."
    assert "+12145550199" not in req.content.decode()
    assert row["recipient"] == DEMO_PHONE


def test_demo_mode_without_demo_recipient_skips(twilio_env, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    rec = install(Recorder(httpx.Response(201, json={})))
    row = send(audience="caller", to=CALLER_TYPED, purpose="caller_confirmation")
    assert row["status"] == "skipped" and "DEMO_RECIPIENT" in row["error"]
    assert rec.requests == []


def test_demo_mode_is_on_unless_explicitly_disabled(monkeypatch):
    monkeypatch.delenv("DEMO_MODE")
    assert notify.demo_mode() is True


def test_live_mode_texts_the_callers_own_number(twilio_env, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    rec = install(Recorder(httpx.Response(201, json={"sid": "SM1"})))
    send(audience="caller", to=CALLER_TYPED, purpose="caller_confirmation", body="Confirmed.")
    assert form(rec.requests[0]) == {"To": "+12145550199", "From": "+15005550006", "Body": "Confirmed."}


def test_owner_messages_ignore_demo_mode(twilio_env, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_RECIPIENT", DEMO_PHONE)
    rec = install(Recorder(httpx.Response(201, json={"sid": "SM1"})))
    send(audience="owner", to=OWNER, body="New booking")
    assert form(rec.requests[0])["To"] == OWNER
    assert form(rec.requests[0])["Body"] == "New booking"


# ------------------------------------------------------------------ messages


BOOKING = {
    "booking_status": "confirmed", "confirmation_id": "BK-4821",
    "slot": {"start_time": "2026-11-10T14:00:00-06:00", "technician": "Mike", "label": "Today 2:00 PM CT"},
}
TRIAGE = {"urgency": "medium", "entities": {
    "name": "Maria Lopez", "phone": CALLER_TYPED, "address": "8812 Maple Dr, Richardson TX 75080",
    "problem": "Furnace clicking"}}


def test_message_bodies_follow_the_brief():
    assert messages.caller_confirmation(BOOKING) == (
        f"{BIZ}: your appointment is confirmed for Tue Nov 10, 2:00 PM CT, technician Mike. Ref BK-4821.")
    assert messages.owner_booking(BOOKING, TRIAGE) == (
        "New booking BK-4821: Maria Lopez, 8812 Maple Dr, Richardson TX 75080, Furnace clicking, "
        "Tue Nov 10, 2:00 PM CT, Mike.")
    emergency = {**TRIAGE, "urgency": "emergency"}
    assert messages.owner_emergency(emergency, "") == (
        "🚨 EMERGENCY, no slot free: Maria Lopez 214-555-0199, 8812 Maple Dr, Richardson TX 75080, "
        "Furnace clicking. Call back within 15 min.")
    assert messages.owner_callback(TRIAGE, "") == "Callback needed: Maria Lopez 214-555-0199, Furnace clicking."
    assert messages.owner_booking(BOOKING, emergency).startswith("New booking BK-4821 (EMERGENCY):")


def test_callback_message_falls_back_to_what_the_caller_said():
    body = messages.owner_callback({"entities": {}}, "My furnace is making a weird noise, 214-555-0100")
    assert body == ('Callback needed: Unknown caller (no phone given), said: '
                    '"My furnace is making a weird noise, 214-555-0100".')


# ------------------------------------------------------------- config checks


def test_config_problems(twilio_env, monkeypatch):
    assert notify.config_problems() == ["DEMO_MODE is on but DEMO_RECIPIENT is not set: caller confirmations will be skipped."]
    monkeypatch.setenv("OWNER_ALERT_TO", "03001234567")
    assert any("OWNER_ALERT_TO is not a valid" in p for p in notify.config_problems())
    monkeypatch.setenv("NOTIFY_PROVIDER", "console")
    assert notify.config_problems() == []
