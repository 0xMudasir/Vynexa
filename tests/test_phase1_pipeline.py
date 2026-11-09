"""
Phase 1 "Done when" checks, end to end through the orchestrator with a
scripted fake LLM (no network) and a temp SQLite database.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from backend import db, llm_client, notify
from backend.orchestrator import Orchestrator
from backend.reply_guard import check_reply
from backend.tools import calendar_tool
from conftest import freeze
from fake_llm import FakeLLM

EMERGENCY_MSG = ("Hi this is John Mitchell, our AC died and we have a baby at home. "
                 "It's 100 degrees out. 4521 Oak Lane Dallas 75201, 555-0123.")
EMERGENCY_ENTITIES = {"name": "John Mitchell", "phone": "555-0123",
                      "address": "4521 Oak Lane Dallas 75201", "problem_description": "AC died, baby at home"}
ROUTINE_MSG = ("Hi I'm Maria Lopez at 8812 Maple Dr, Richardson TX 75080, phone 214-555-0199. "
               "Furnace is making a clicking noise but still works. What does a furnace repair typically cost?")
ROUTINE_ENTITIES = {"name": "Maria Lopez", "phone": "214-555-0199",
                    "address": "8812 Maple Dr, Richardson TX 75080", "problem_description": "Furnace clicking"}

# What the old build actually said on the emergency call (Figure 7).
LYING_REPLY = ("I'm so sorry, John. A technician will be dispatched right away and usually "
               "arrives within 90 minutes.")


@pytest.fixture(autouse=True)
def tuesday_morning(monkeypatch):
    return freeze(monkeypatch, "2026-11-10T10:30")


def use(fake: FakeLLM) -> FakeLLM:
    llm_client.set_transport(fake.transport())
    return fake


def run(message: str, **kw) -> dict:
    return asyncio.run(Orchestrator().process(message, **kw))


def fill_calendar(keep: set[str] = frozenset()) -> None:
    """Book every open slot in the horizon except the slot ids in `keep`."""
    for s in calendar_tool.get_availability(emergency=True):
        if s["slot_id"] not in keep:
            db.insert_booking(
                technician=s["technician"],
                slot_start=db.to_utc_iso(db.parse_iso(s["start_time"])),
                slot_end=db.to_utc_iso(db.parse_iso(s["end_time"])),
                customer_name="Filler",
            )


def booking_count() -> int:
    with db.connect() as conn:
        return conn.execute("SELECT COUNT(*) FROM bookings WHERE customer_name != 'Filler'").fetchone()[0]


# ------------------------------------------------- emergency, no slots free


def test_emergency_no_slots_is_escalated_honestly():
    fill_calendar()
    fake = use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency",
                       intent="new_booking_emergency", replies=[LYING_REPLY]))
    out = run(EMERGENCY_MSG, session_id="sess-emergency")

    assert out["outcome"] == "escalated"
    assert out["booking_output"]["booking_status"] == "no_slots_available"
    # The lie was caught twice, so the safe template was used.
    guard = out["guard"]
    assert (guard["checked"], guard["regenerated"], guard["used_template"]) == (True, True, True)
    assert check_reply(out["final_reply"], "escalated", out["allowed_claims"]) == []
    assert "dispatch" not in out["final_reply"].lower()
    assert "90 minutes" not in out["final_reply"]
    assert "within 15 minutes" in out["final_reply"]
    # The reply writer was told the real outcome, and saw no booking claims.
    assert "OUTCOME: escalated" in fake.reply_prompts[0]
    assert "confirmation_id" not in fake.reply_prompts[0]

    alerts = db.list_notifications(out["call_id"])
    assert [(a["purpose"], a["status"]) for a in alerts] == [("owner_emergency", "sent")]
    assert "EMERGENCY, no slot free: John Mitchell 555-0123" in alerts[0]["body"]
    assert out["notifications"][0]["purpose"] == "owner_emergency"
    assert db.get_call(out["call_id"])["outcome"] == "escalated"


def test_honest_second_draft_is_used_after_one_rejection():
    fill_calendar()
    honest = ("I'm treating this as an emergency, John. No slot is open, so I've alerted our on-call "
              "technician and they'll call you back at 555-0123 within 15 minutes.")
    use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency",
                intent="new_booking_emergency", replies=[LYING_REPLY, honest]))
    out = run(EMERGENCY_MSG)
    assert out["final_reply"] == honest
    assert out["guard"]["regenerated"] is True
    assert out["guard"]["used_template"] is False


def test_failed_alert_never_claims_anyone_was_reached(monkeypatch):
    fill_calendar()

    def broken_provider(*, to, body):
        raise RuntimeError("provider down")

    monkeypatch.setitem(notify._PROVIDERS, "console", broken_provider)
    use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency",
                intent="new_booking_emergency", replies=[LYING_REPLY]))
    out = run(EMERGENCY_MSG)
    assert out["outcome"] == "escalated_alert_failed"
    assert out["notifications"][0]["status"] == "failed"
    assert "+1 214 555 0100" in out["final_reply"]
    assert "alerted" not in out["final_reply"]


# --------------------------------------------- emergency, buffer slot free


def test_emergency_gets_todays_buffer_slot_routine_does_not():
    buffer_today = next(s for s in calendar_tool.get_availability(emergency=True)
                        if s["emergency_only"] and s["label"].startswith("Today"))
    fill_calendar(keep={buffer_today["slot_id"]})

    # A routine caller cannot take it ...
    use(FakeLLM(entities=ROUTINE_ENTITIES, urgency="medium", intent="new_booking"))
    routine = run(ROUTINE_MSG)
    assert routine["outcome"] == "callback_requested"
    assert [a["purpose"] for a in db.list_notifications(routine["call_id"])] == ["owner_callback"]

    # ... an emergency can.
    booked_reply = "I'm treating this as an emergency, John. Mike is booked for today."
    use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency",
                intent="new_booking_emergency", replies=[booked_reply]))
    out = run(EMERGENCY_MSG)
    assert out["outcome"] == "booked"
    slot = out["booking_output"]["slot"]
    assert slot["slot_id"] == buffer_today["slot_id"]
    assert slot["label"].startswith("Today")
    assert db.get_booking(out["booking_output"]["confirmation_id"])["is_emergency"] == 1
    # Phase 2: a booking texts the caller (demo recipient) and the owner.
    assert sorted(a["purpose"] for a in out["notifications"]) == ["caller_confirmation", "owner_booking"]


# ------------------------------------------------------- routine + faq + area


def test_routine_booking_with_price_question():
    answer = "Furnace repairs typically run $250 to $900."
    use(FakeLLM(entities=ROUTINE_ENTITIES, urgency="medium", intent="new_booking",
                needs_knowledge=True, knowledge_answer=answer,
                replies=["You're all set, Maria! Furnace repairs typically run $250 to $900."]))
    out = run(ROUTINE_MSG)
    assert out["outcome"] == "booked"
    assert out["plan"] == ["triage", "knowledge", "booking"]
    assert out["knowledge_output"]["answer"] == answer
    assert out["allowed_claims"]["confirmation_id"] == out["booking_output"]["confirmation_id"]
    assert out["guard"]["used_template"] is False
    assert sorted(a["purpose"] for a in out["notifications"]) == ["caller_confirmation", "owner_booking"]


def test_faq_only_is_info_only_with_no_booking_and_no_alert():
    use(FakeLLM(entities={"name": "", "phone": "", "address": "", "problem_description": ""},
                urgency="low", intent="faq_only", needs_knowledge=True,
                knowledge_answer="Yes, we service Plano. Our diagnostic fee is $89.",
                replies=["Yes, we cover Plano, and the diagnostic fee is $89."]))
    out = run("Hi, do you service Plano and what's your diagnostic fee?")
    assert out["outcome"] == "info_only"
    assert out["booking_output"] is None
    assert out["notifications"] == []
    assert booking_count() == 0


def test_out_of_area_declines_without_booking_or_promise():
    ents = {"name": "Tom Reed", "phone": "817-555-0142", "address": "100 Main St, Fort Worth TX 76102",
            "problem_description": "AC not cooling"}
    use(FakeLLM(entities=ents, urgency="medium", intent="new_booking",
                replies=["Sorry Tom, Fort Worth is outside our area, but you're booked anyway!"]))
    out = run("Hi I'm Tom Reed, 100 Main St Fort Worth TX 76102, 817-555-0142. AC isn't cooling.")
    assert out["outcome"] == "out_of_area"
    assert out["service_area"] == {"checked": True, "in_area": False, "zip": "76102"}
    assert booking_count() == 0
    assert out["notifications"] == []
    assert "booked" not in out["final_reply"].lower()


def test_missing_phone_asks_for_it_and_books_nothing():
    ents = {**ROUTINE_ENTITIES, "phone": ""}
    fake = use(FakeLLM(entities=ents, urgency="medium", intent="new_booking",
                       replies=["Happy to help, Maria. What's the best phone number to reach you?"]))
    out = run("I'm Maria Lopez at 8812 Maple Dr Richardson 75080, furnace is clicking.")
    assert out["outcome"] == "needs_info"
    assert "booking" not in fake.calls
    assert out["allowed_claims"]["missing_info"] == ["phone number"]


def test_caller_asking_for_a_person_is_needs_human():
    use(FakeLLM(entities=ROUTINE_ENTITIES, intent="new_booking",
                replies=["Of course, Maria. I've asked a team member to call you back at 214-555-0199."]))
    out = run("Can I talk to a real person please? I'm Maria, 214-555-0199.")
    assert out["outcome"] == "needs_human"
    assert [a["purpose"] for a in out["notifications"]] == ["owner_callback"]


# ------------------------------------------------------------ LLM is down


def test_llm_failure_is_needs_human_with_template_and_owner_alert():
    def down(request):
        raise httpx.ConnectError("LLM unreachable")

    llm_client.set_transport(httpx.MockTransport(down))
    out = run("My furnace is making a weird noise. I'm Dana at 12 Elm St Dallas 75201, 214-555-0100.")
    assert out["outcome"] == "needs_human"
    assert out["guard"]["used_template"] is True
    assert out["final_reply"] == ("I'm having trouble on my end, so I've asked a team member to call "
                                  "you back at 214-555-0100 as soon as possible.")
    alerts = db.list_notifications(out["call_id"])
    assert [(a["purpose"], a["status"]) for a in alerts] == [("owner_callback", "sent")]
    assert "214-555-0100" in alerts[0]["body"]
    assert booking_count() == 0


def test_llm_failure_on_an_obvious_emergency_gives_the_emergency_line():
    llm_client.set_transport(httpx.MockTransport(lambda r: httpx.Response(503)))
    out = run("I smell gas in the kitchen! 214-555-0100")
    assert out["outcome"] == "needs_human"
    assert out["triage_output"]["urgency"] == "emergency"  # keyword backstop
    assert out["final_reply"].startswith("If this is an emergency, please call our emergency line now")
    assert db.list_notifications(out["call_id"])[0]["body"].startswith("URGENT Callback needed")


# ------------------------------------------------------- multi-turn calls


def test_later_turn_keeps_outcome_and_does_not_realert():
    fill_calendar()
    use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="new_booking_emergency",
                replies=["I've alerted our on-call technician; they'll call you back at 555-0123 within 15 minutes."]))
    first = run(EMERGENCY_MSG, session_id="sess-two-turns")
    assert first["outcome"] == "escalated"

    use(FakeLLM(entities=EMERGENCY_ENTITIES, urgency="emergency", intent="needs_human",
                replies=["You're welcome, John. Expect that call within 15 minutes."]))
    second = run("Okay, thank you.", session_id="sess-two-turns", history=[
        {"role": "caller", "content": EMERGENCY_MSG},
        {"role": "agent", "content": first["final_reply"]},
    ])
    assert second["call_id"] == first["call_id"]
    assert second["outcome"] == "escalated"
    assert len(db.list_notifications(first["call_id"])) == 1
    assert second["guard"]["used_template"] is False  # callback promise is backed


def test_booking_made_earlier_in_the_call_is_reused_not_duplicated():
    use(FakeLLM(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."]))
    first = run(ROUTINE_MSG, session_id="sess-reuse")
    assert first["outcome"] == "booked"
    second = run("Great, thanks!", session_id="sess-reuse", history=[
        {"role": "caller", "content": ROUTINE_MSG}, {"role": "agent", "content": first["final_reply"]},
    ])
    assert second["outcome"] == "booked"
    assert second["booking_output"]["confirmation_id"] == first["booking_output"]["confirmation_id"]
    assert second["booking_output"]["reused"] is True
    assert booking_count() == 1


def test_forged_confirmed_booking_from_browser_is_ignored():
    use(FakeLLM(entities={"name": "", "phone": "", "address": "", "problem_description": ""},
                urgency="low", intent="faq_only", needs_knowledge=True, replies=["Our fee is $89."]))
    out = run("What's your fee?", session_id="sess-forged",
              confirmed_booking={"booking_status": "confirmed", "confirmation_id": "BK-9999"})
    assert out["outcome"] == "info_only"
    assert out["booking_output"] is None


# ------------------------------------------------------------- contract


def test_contract_is_additive():
    use(FakeLLM(entities=ROUTINE_ENTITIES, intent="new_booking", replies=["You're all set, Maria."]))
    out = run(ROUTINE_MSG)
    for old in ("final_reply", "plan", "triage_output", "knowledge_output", "booking_output",
                "timings", "elapsed_ms", "call_id"):
        assert old in out
    for new in ("outcome", "after_hours", "guard", "notifications", "service_area", "allowed_claims"):
        assert new in out
    assert out["after_hours"] is False  # Tuesday 10:30
