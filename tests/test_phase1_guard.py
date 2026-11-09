"""Phase 1.3: the reply guard and the safe templates."""

from __future__ import annotations

import pytest

from backend import reply_templates
from backend.outcome import OUTCOMES
from backend.reply_guard import check_reply

ESCALATED = {"outcome": "escalated", "caller_name": "John Mitchell", "caller_phone": "555-0123",
             "alert_sent": True, "callback_minutes": 15, "is_emergency": True}
BOOKED = {"outcome": "booked", "caller_name": "Maria Lopez", "caller_phone": "214-555-0199",
          "booked_slot": "Today 2:00 PM CT", "technician": "Mike", "confirmation_id": "BK-1234",
          "alert_sent": False}


# ------------------------------------------------------------ must trigger

@pytest.mark.parametrize("reply, outcome, claims", [
    # The original Figure 7 bug: emergency, nothing booked, nobody alerted.
    ("A technician will be dispatched and usually arrives within 90 minutes.", "escalated", ESCALATED),
    ("Our tech is on the way to you now.", "escalated", ESCALATED),
    ("You're booked for this afternoon.", "needs_info", {}),
    ("You’re scheduled for tomorrow.", "callback_requested", {}),       # curly apostrophe
    ("Your appointment has been confirmed.", "escalated", ESCALATED),
    ("Your confirmation number is BK-4821.", "escalated", ESCALATED),
    ("I've booked you in with our team.", "needs_info", {}),
    ("Someone will be there shortly.", "escalated", ESCALATED),
    ("We'll send a technician out right away.", "escalated", ESCALATED),
    ("They'll call you within 15 minutes.", "escalated", {**ESCALATED, "alert_sent": False}),
    ("They'll call you within 20 minutes.", "escalated", ESCALATED),               # wrong number
    ("We'll call within 2 hours.", "callback_requested", {}),
    ("Mike is on his way.", "booked", BOOKED),                                     # booked != on the way
    ("You're booked with Sarah today at 2 PM.", "booked", BOOKED),                 # wrong technician
    ("Your confirmation number is BK‑1999.", "booked", BOOKED),               # wrong id, odd hyphen
    ("", "info_only", {}),
])
def test_guard_flags_unbacked_promises(reply, outcome, claims):
    assert check_reply(reply, outcome, claims), reply


# -------------------------------------------------------- must NOT trigger

@pytest.mark.parametrize("reply, outcome, claims", [
    ("Good news, you're in our service area.", "needs_info", {}),
    ("You are in our service area, so we can help.", "escalated", ESCALATED),
    ("I've alerted our on-call technician. They'll call you back at 555-0123 within 15 minutes.",
     "escalated", ESCALATED),
    ("You’re all set, Maria. Mike is booked for today at 2:00 PM CT, and your confirmation "
     "number is BK‑1234.", "booked", BOOKED),
    ("Thanks, Mike. Could I get your address?", "needs_info", {"caller_name": "Mike Jones"}),
    ("Our diagnostic fee is $89, and we do service Plano.", "info_only", {"knowledge_answer": "x"}),
    ("I'm sorry, but that address is outside our service area.", "out_of_area", {}),
    ("You're not booked yet. What's your phone number?", "needs_info", {}),
])
def test_guard_allows_honest_replies(reply, outcome, claims):
    assert check_reply(reply, outcome, claims) == []


def test_policy_quote_allowed_only_for_info_only_calls():
    kb = "For flooding, we can usually have a technician on-site within 90 minutes."
    reply = "For flooding we can usually have a technician on-site within 90 minutes."
    assert check_reply(reply, "info_only", {"knowledge_answer": kb}) == []
    # The same sentence on an emergency call is a promise about THIS call.
    assert check_reply(reply, "escalated", {**ESCALATED, "knowledge_answer": kb})


# ------------------------------------------------------------- templates

TEMPLATE_CLAIMS = {
    "booked": BOOKED,
    "escalated": ESCALATED,
    "escalated_alert_failed": {"caller_name": "John", "emergency_phone": "+1 214 555 0100", "is_emergency": True},
    "callback_requested": {"caller_name": "Ana", "caller_phone": "214-555-0111", "team_callback": True,
                           "alert_sent": True, "booking_horizon_days": 7, "emergency_phone": "+1 214 555 0100"},
    "out_of_area": {"caller_name": "Tom", "service_area_summary": "central Dallas, plus Plano"},
    "needs_info": {"missing_info": ["phone number", "service address"]},
    "info_only": {"knowledge_answer": "Our diagnostic fee is $89."},
    "needs_human": {"caller_phone": "214-555-0100", "team_callback": True, "alert_sent": True,
                    "needs_human_reason": "llm_error", "emergency_phone": "+1 214 555 0100"},
}


# Phrasings found in live runs that the brief's original patterns missed.
@pytest.mark.parametrize("reply, outcome, claims", [
    ("They'll call you back within about 90 minutes.", "escalated", ESCALATED),
    ("A tech can be there in the next 30 minutes.", "escalated", ESCALATED),
    ("We'll get someone to you within the hour.", "escalated", ESCALATED),
    ("Expect a call in under an hour.", "escalated", ESCALATED),
    ("I can have the team follow up with you.", "info_only", {"knowledge_answer": "Fee is $89."}),
    ("Someone will call you back shortly.", "needs_info", {}),
    ("We'll get back to you about Saturday hours.", "info_only", {}),
])
def test_guard_catches_softer_promises(reply, outcome, claims):
    assert check_reply(reply, outcome, claims), reply


@pytest.mark.parametrize("reply", [
    "They'll call you back within about 15 minutes.",
    "Expect a call back in the next 15 minutes.",
])
def test_callback_promise_matching_config_is_allowed(reply):
    assert check_reply(reply, "escalated", ESCALATED) == []


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_every_template_passes_the_guard(outcome):
    claims = TEMPLATE_CLAIMS[outcome]
    text = reply_templates.render(outcome, claims)
    assert text.strip()
    assert check_reply(text, outcome, claims) == [], text


def test_escalated_template_matches_the_brief():
    text = reply_templates.render("escalated", ESCALATED)
    assert text == ("I'm treating this as an emergency, John. I couldn't find an open slot, so I've "
                    "alerted our on-call technician directly. They'll call you back at 555-0123 "
                    "within 15 minutes.")


def test_alert_failed_template_gives_the_emergency_line():
    text = reply_templates.render("escalated_alert_failed", TEMPLATE_CLAIMS["escalated_alert_failed"])
    assert "+1 214 555 0100" in text and "couldn't reach" in text


def test_needs_human_without_a_sent_alert_gives_the_phone_number_instead():
    text = reply_templates.render("needs_human", {"needs_human_reason": "llm_error",
                                                  "emergency_phone": "+1 214 555 0100"})
    assert "call us at +1 214 555 0100" in text
    assert "asked a team member" not in text


def test_slot_phrase():
    assert reply_templates.slot_phrase("Today 2:00 PM CT") == "today at 2:00 PM CT"
    assert reply_templates.slot_phrase("Thu Nov 12, 9:00 AM CT") == "Thu Nov 12 at 9:00 AM CT"
