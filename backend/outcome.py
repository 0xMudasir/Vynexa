"""
Outcome — decided by code, never by the LLM.

decide_outcome(triage, booking, knowledge, alerts, service_area=None) -> str

The LLM only phrases the reply afterwards; it is told the outcome and may
only state facts that back it up (see backend/reply.py).

| Situation                                              | outcome                |
|--------------------------------------------------------|------------------------|
| Booking status confirmed                               | booked                 |
| LLM error, or the caller asks for a person             | needs_human            |
| Booking intent, address outside the service area      | out_of_area            |
| Booking intent, missing name / phone / address         | needs_info             |
| Emergency, not booked, owner alert sent                | escalated              |
| Emergency, not booked, owner alert failed              | escalated_alert_failed |
| Booking intent, no slots (non-emergency)               | callback_requested     |
| Questions only, answered from the knowledge base       | info_only              |
| Intent unclear (nothing to act on yet)                 | needs_info             |

"Booking intent" = triage intent new_booking / new_booking_emergency, or
urgency "emergency" (an emergency always needs service, even if the caller
only asked "what should I do?").

Across the turns of one call the outcome is sticky: a later "thank you"
must not turn a booked or escalated call back into "info_only".
See merge_call_outcome().
"""

from __future__ import annotations

from typing import Any

OUTCOMES = (
    "booked", "escalated", "escalated_alert_failed", "callback_requested",
    "out_of_area", "needs_info", "info_only", "needs_human",
)

BOOKING_INTENTS = {"new_booking", "new_booking_emergency"}

# Owner alert purposes (the notifications.purpose column).
OWNER_EMERGENCY = "owner_emergency"
OWNER_CALLBACK = "owner_callback"

# Sticky precedence across turns of the same call (higher wins).
_RANK = {
    "info_only": 10,
    "needs_info": 20,
    "out_of_area": 40,
    "needs_human": 50,
    "callback_requested": 60,
    # Same rank: the latest alert attempt decides (a retried alert that gets
    # through turns "alert failed" into "escalated", and vice versa).
    "escalated": 80,
    "escalated_alert_failed": 80,
    "booked": 100,
}


# ------------------------------------------------------------------ helpers


def is_booked(booking: dict[str, Any] | None) -> bool:
    return bool(booking) and not booking.get("error") and booking.get("booking_status") == "confirmed"


def wants_service(triage: dict[str, Any]) -> bool:
    intent = str(triage.get("intent", "")).lower()
    urgency = str(triage.get("urgency", "")).lower()
    return intent in BOOKING_INTENTS or urgency == "emergency"


def missing_fields(triage: dict[str, Any]) -> list[str]:
    """Which of name / phone / address the caller has not given yet."""
    ents = triage.get("entities") or {}
    labels = {"name": "name", "phone": "phone number", "address": "service address"}
    return [label for key, label in labels.items() if not str(ents.get(key, "") or "").strip()]


def llm_failed(
    triage: dict[str, Any],
    booking: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
) -> bool:
    """True when an LLM step we depend on failed this turn."""
    if not triage or triage.get("error") or triage.get("llm_errors"):
        return True
    if booking and booking.get("error") and not is_booked(booking):
        return True
    # A failed knowledge lookup only matters when answering was the whole job.
    if knowledge and knowledge.get("error") and not wants_service(triage):
        return True
    return False


def alert_status(alerts: list[dict[str, Any]] | None, purpose: str) -> str | None:
    """'sent' if any alert with this purpose was sent, else the status of the
    latest one ('failed' / 'skipped'), else None when none exists."""
    matching = [a for a in (alerts or []) if a.get("purpose") == purpose]
    if not matching:
        return None
    if any(a.get("status") == "sent" for a in matching):
        return "sent"
    return matching[-1].get("status")


# ---------------------------------------------------------------- decisions


def base_outcome(
    triage: dict[str, Any],
    booking: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
    service_area: dict[str, Any] | None = None,
) -> str:
    """The outcome before any alert is sent (emergencies count as
    'escalated' here; decide_outcome() downgrades on a failed alert)."""
    triage = triage or {}
    if is_booked(booking):
        return "booked"
    if llm_failed(triage, booking, knowledge) or triage.get("wants_human"):
        return "needs_human"

    if wants_service(triage):
        out_of_area = (
            (service_area or {}).get("in_area") is False
            or (booking or {}).get("booking_status") == "out_of_area"
        )
        if out_of_area:
            return "out_of_area"
        if missing_fields(triage):
            return "needs_info"
        if str(triage.get("urgency", "")).lower() == "emergency":
            return "escalated"
        if (booking or {}).get("booking_status") == "no_slots_available":
            return "callback_requested"
        # Details complete but no booking result (e.g. booking failed oddly).
        return "callback_requested"

    if knowledge and not knowledge.get("error") and knowledge.get("answer"):
        return "info_only"
    return "needs_info"


def alerts_needed(outcome: str) -> list[str]:
    """Owner alerts the outcome requires, sent BEFORE the reply is written."""
    if outcome == "escalated":
        return [OWNER_EMERGENCY]
    if outcome in {"callback_requested", "needs_human"}:
        return [OWNER_CALLBACK]
    return []


def decide_outcome(
    triage: dict[str, Any],
    booking: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
    alerts: list[dict[str, Any]] | None,
    service_area: dict[str, Any] | None = None,
) -> str:
    outcome = base_outcome(triage, booking, knowledge, service_area)
    if outcome == "escalated" and alert_status(alerts, OWNER_EMERGENCY) != "sent":
        return "escalated_alert_failed"
    return outcome


def merge_call_outcome(previous: str | None, current: str) -> str:
    """Outcome of the whole call: the more significant of the earlier and the
    current turn's outcome (booked > escalated > callback > ... > info)."""
    if previous not in _RANK:
        return current
    return previous if _RANK[previous] > _RANK[current] else current  # ties: latest wins
