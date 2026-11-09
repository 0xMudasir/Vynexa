"""Phase 1.2: decide_outcome() — the outcome table, decided by code."""

from __future__ import annotations

import pytest

from backend.outcome import alerts_needed, decide_outcome, merge_call_outcome

FULL = {"name": "John", "phone": "555-0123", "address": "4521 Oak Lane Dallas 75201", "problem": "AC out"}
SENT_EMERGENCY = [{"purpose": "owner_emergency", "status": "sent"}]
FAILED_EMERGENCY = [{"purpose": "owner_emergency", "status": "failed"}]
IN_AREA = {"checked": True, "in_area": True}
OUT_AREA = {"checked": True, "in_area": False}


def triage(intent="new_booking", urgency="medium", entities=FULL, **extra):
    return {"intent": intent, "urgency": urgency, "entities": dict(entities), "llm_errors": [], **extra}


BOOKED = {"booking_status": "confirmed", "confirmation_id": "BK-1234", "slot": {}}
NO_SLOTS = {"booking_status": "no_slots_available"}
KNOWLEDGE = {"answer": "Our diagnostic fee is $89.", "sources": []}


@pytest.mark.parametrize("args, expected", [
    ((triage(), BOOKED, None, []), "booked"),
    ((triage("new_booking_emergency", "emergency"), BOOKED, None, []), "booked"),
    ((triage("new_booking_emergency", "emergency"), NO_SLOTS, None, SENT_EMERGENCY), "escalated"),
    ((triage("new_booking_emergency", "emergency"), NO_SLOTS, None, FAILED_EMERGENCY), "escalated_alert_failed"),
    ((triage("new_booking_emergency", "emergency"), NO_SLOTS, None, []), "escalated_alert_failed"),
    ((triage(), {"booking_status": "out_of_area"}, None, []), "out_of_area"),
    ((triage(), NO_SLOTS, None, []), "callback_requested"),
    ((triage(entities={**FULL, "phone": ""}), None, None, []), "needs_info"),
    ((triage(entities={**FULL, "name": ""}), None, None, []), "needs_info"),
    ((triage("faq_only", "low", entities={}), None, KNOWLEDGE, []), "info_only"),
    ((triage(llm_errors=["extract_entities"]), None, None, []), "needs_human"),
    ((triage(wants_human=True), None, None, []), "needs_human"),
    ((triage("faq_only", "low", entities={}), None, {"error": "knowledge agent failed"}, []), "needs_human"),
    ((triage(), {"error": "booking agent failed: LLM down"}, None, []), "needs_human"),
    ((triage("needs_human", "low", entities={}), None, None, []), "needs_info"),
])
def test_outcome_table(args, expected):
    assert decide_outcome(*args) == expected


def test_out_of_area_wins_over_missing_details():
    t = triage(entities={"name": "", "phone": "", "address": "100 Main St Fort Worth 76102", "problem": ""})
    assert decide_outcome(t, None, None, [], OUT_AREA) == "out_of_area"


def test_emergency_counts_as_service_even_if_intent_is_a_question():
    t = triage("faq_only", "emergency", entities={"name": "", "phone": "", "address": "", "problem": "gas smell"})
    assert decide_outcome(t, None, KNOWLEDGE, [], None) == "needs_info"


def test_booked_beats_an_llm_error_on_a_later_step():
    assert decide_outcome(triage(llm_errors=["decide"]), BOOKED, None, []) == "booked"


def test_alerts_needed():
    assert alerts_needed("escalated") == ["owner_emergency"]
    assert alerts_needed("callback_requested") == ["owner_callback"]
    assert alerts_needed("needs_human") == ["owner_callback"]
    assert alerts_needed("booked") == [] and alerts_needed("info_only") == []


@pytest.mark.parametrize("previous, current, expected", [
    (None, "info_only", "info_only"),
    ("booked", "info_only", "booked"),
    ("escalated", "needs_info", "escalated"),
    ("needs_info", "booked", "booked"),
    ("info_only", "needs_info", "needs_info"),
    ("escalated_alert_failed", "escalated", "escalated"),
    ("escalated", "escalated_alert_failed", "escalated_alert_failed"),
])
def test_call_outcome_is_sticky(previous, current, expected):
    assert merge_call_outcome(previous, current) == expected
