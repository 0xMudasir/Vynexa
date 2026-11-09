"""
Phase 2 end to end: the right messages go to the right phones (provider
HTTP mocked), before/alongside the reply, once per call, and never to a
caller-typed number in demo mode.
"""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from backend import config, db, llm_client, notify
from backend.orchestrator import Orchestrator
from backend.tools import calendar_tool
from conftest import freeze
from fake_llm import FakeLLM

OWNER = "+12145550100"
BIZ = config.business()["business_name"]
DEMO_PHONE = "+923001234567"

EMERGENCY_MSG = ("Hi this is John Mitchell, our AC died and we have a baby at home. "
                 "It's 100 degrees out. 4521 Oak Lane Dallas 75201, 214-555-0123.")
EMERGENCY_ENTITIES = {"name": "John Mitchell", "phone": "214-555-0123",
                      "address": "4521 Oak Lane Dallas 75201", "problem_description": "AC died, baby at home"}
ROUTINE_MSG = ("Hi I'm Maria Lopez at 8812 Maple Dr, Richardson TX 75080, phone 214-555-0199. "
               "Furnace is making a clicking noise but still works.")
ROUTINE_ENTITIES = {"name": "Maria Lopez", "phone": "214-555-0199",
                    "address": "8812 Maple Dr, Richardson TX 75080", "problem_description": "Furnace clicking"}


class Sms:
    """Mock Twilio: records every SMS; optionally fails some recipients."""

    def __init__(self, fail_to: set[str] = frozenset(), status: int = 500):
        self.sent: list[dict[str, str]] = []
        self.fail_to = fail_to
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        data = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if data["To"] in self.fail_to:
            return httpx.Response(self.status, json={"code": 20500, "message": "Internal error"})
        self.sent.append(data)
        return httpx.Response(201, json={"sid": f"SM{len(self.sent)}"})

    def to(self, number: str) -> list[str]:
        return [m["Body"] for m in self.sent if m["To"] == number]


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    monkeypatch.setenv("NOTIFY_PROVIDER", "twilio")
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC_test")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "token")
    monkeypatch.setenv("TWILIO_FROM_NUMBER", "+15005550006")
    monkeypatch.setenv("OWNER_ALERT_TO", OWNER)
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("DEMO_RECIPIENT", DEMO_PHONE)


def sms(fake: Sms) -> Sms:
    notify.set_transport(httpx.MockTransport(fake))
    return fake


def llm(**kw) -> FakeLLM:
    fake = FakeLLM(**kw)
    llm_client.set_transport(fake.transport())
    return fake


def run(message: str, **kw) -> dict:
    return asyncio.run(Orchestrator().process(message, **kw))


def fill_calendar() -> None:
    for s in calendar_tool.get_availability(emergency=True):
        db.insert_booking(technician=s["technician"],
                          slot_start=db.to_utc_iso(db.parse_iso(s["start_time"])),
                          slot_end=db.to_utc_iso(db.parse_iso(s["end_time"])), customer_name="Filler")


# ------------------------------------------------------------------ emergency


def test_emergency_no_slot_texts_the_owner_before_replying():
    fill_calendar()
    phone = sms(Sms())
    fake = llm(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="new_booking_emergency",
               replies=["I've alerted our on-call technician; they'll call you back at 214-555-0123 within 15 minutes."])
    out = run(EMERGENCY_MSG)

    assert out["outcome"] == "escalated"
    assert phone.to(OWNER) == [
        "🚨 EMERGENCY, no slot free: John Mitchell 214-555-0123, 4521 Oak Lane Dallas 75201, "
        "AC died, baby at home. Call back within 15 min."
    ]
    assert len(phone.sent) == 1  # nothing to the caller: nothing was booked
    # The alert really went out before the reply was written.
    assert "alert_sent: True" in fake.reply_prompts[0]
    assert out["notifications"] == [{
        **out["notifications"][0],
        "channel": "twilio", "recipient": "+1 •••• 0100", "purpose": "owner_emergency", "status": "sent",
        "provider_id": "SM1", "error": None,
    }]
    assert "body" not in out["notifications"][0]


def test_emergency_alert_failure_is_honest():
    fill_calendar()
    sms(Sms(fail_to={OWNER}))
    llm(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="new_booking_emergency",
        replies=["I've alerted our technician, they'll call you within 15 minutes."])
    out = run(EMERGENCY_MSG)
    assert out["outcome"] == "escalated_alert_failed"
    assert out["notifications"][0]["status"] == "failed"
    assert "Twilio HTTP 500" in out["notifications"][0]["error"]
    assert "+1 214 555 0100" in out["final_reply"]  # tells the caller to phone in
    assert "alerted" not in out["final_reply"]


def test_owner_alert_with_unset_number_is_skipped_and_reported(monkeypatch):
    monkeypatch.delenv("OWNER_ALERT_TO")
    fill_calendar()
    phone = sms(Sms())
    llm(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="new_booking_emergency")
    out = run(EMERGENCY_MSG)
    assert out["outcome"] == "escalated_alert_failed"
    assert out["notifications"][0]["status"] == "skipped"
    assert phone.sent == []


# -------------------------------------------------------------------- booking


def test_booking_sends_confirmation_to_demo_phone_and_heads_up_to_owner():
    phone = sms(Sms())
    llm(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."])
    out = run(ROUTINE_MSG)
    assert out["outcome"] == "booked"
    ref = out["booking_output"]["confirmation_id"]
    slot = calendar_tool.absolute_label(out["booking_output"]["slot"]["start_time"])
    tech = out["booking_output"]["slot"]["technician"]

    assert phone.to(DEMO_PHONE) == [
        f"[DEMO to 214-555-0199] {BIZ}: your appointment is confirmed for {slot}, "
        f"technician {tech}. Ref {ref}."
    ]
    assert phone.to(OWNER) == [
        f"New booking {ref}: Maria Lopez, 8812 Maple Dr, Richardson TX 75080, Furnace clicking, {slot}, {tech}."
    ]
    # Demo safety: the number the caller typed never received anything.
    assert phone.to("+12145550199") == []
    assert {(n["purpose"], n["status"]) for n in out["notifications"]} == {
        ("caller_confirmation", "sent"), ("owner_booking", "sent")}


def test_confirmation_goes_to_the_caller_when_demo_mode_is_off(monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    phone = sms(Sms())
    llm(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."])
    run(ROUTINE_MSG)
    assert len(phone.to("+12145550199")) == 1
    assert phone.to(DEMO_PHONE) == []


def test_failed_confirmation_never_undoes_the_booking():
    sms(Sms(fail_to={DEMO_PHONE, OWNER}))
    llm(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."])
    out = run(ROUTINE_MSG)
    assert out["outcome"] == "booked"
    assert db.get_booking(out["booking_output"]["confirmation_id"]) is not None
    assert {n["status"] for n in out["notifications"]} == {"failed"}


def test_confirmations_are_not_resent_on_later_turns():
    phone = sms(Sms())
    llm(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."])
    first = run(ROUTINE_MSG, session_id="sess-once")
    run("Thanks so much!", session_id="sess-once", history=[
        {"role": "caller", "content": ROUTINE_MSG}, {"role": "agent", "content": first["final_reply"]}])
    assert len(phone.sent) == 2  # one confirmation + one owner heads-up, total


def test_caller_confirmation_is_skipped_when_no_demo_recipient(monkeypatch):
    monkeypatch.delenv("DEMO_RECIPIENT")
    phone = sms(Sms())
    llm(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."])
    out = run(ROUTINE_MSG)
    statuses = {n["purpose"]: n["status"] for n in out["notifications"]}
    assert statuses == {"caller_confirmation": "skipped", "owner_booking": "sent"}
    assert [m["To"] for m in phone.sent] == [OWNER]


# ------------------------------------------------------------------- callback


def test_needs_human_texts_the_owner_with_the_callers_words():
    phone = sms(Sms())

    def llm_down(request):
        raise httpx.ConnectError("down")

    llm_client.set_transport(httpx.MockTransport(llm_down))
    out = run("My furnace is making a weird noise, can someone call me at 214-555-0100?")
    assert out["outcome"] == "needs_human"
    (body,) = phone.to(OWNER)
    assert body.startswith("Callback needed: Unknown caller 214-555-0100")


def test_whatsapp_provider_end_to_end(monkeypatch):
    monkeypatch.setenv("NOTIFY_PROVIDER", "whatsapp")
    monkeypatch.setenv("WHATSAPP_TOKEN", "wa-token")
    monkeypatch.setenv("WHATSAPP_PHONE_NUMBER_ID", "555000111")
    seen: list[dict] = []

    def graph(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"messages": [{"id": f"wamid.{len(seen)}"}]})

    notify.set_transport(httpx.MockTransport(graph))
    fill_calendar()
    llm(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="new_booking_emergency")
    out = run(EMERGENCY_MSG)
    assert out["outcome"] == "escalated"
    assert [m["to"] for m in seen] == ["12145550100"]
    assert seen[0]["text"]["body"].startswith("🚨 EMERGENCY, no slot free: John Mitchell")
    assert out["notifications"][0]["provider_id"] == "wamid.1"
