"""
Safe reply templates, one per outcome.

Filled ONLY from the allowed claims (real tool results + business config),
never from LLM output other than the knowledge answer. Used when the LLM is
down, or when a generated reply fails the guard twice.
"""

from __future__ import annotations

import re
from typing import Any


def _first_name(claims: dict[str, Any]) -> str:
    name = str(claims.get("caller_name") or "").strip()
    return name.split()[0] if name else ""


def _with_name(text: str, name: str) -> str:
    """'Thanks{, name}.' helper: drops the comma when there is no name."""
    return text.replace("{, name}", f", {name}" if name else "")


def slot_phrase(label: str) -> str:
    """'Today 2:00 PM CT' -> 'today at 2:00 PM CT';
    'Thu Nov 12, 9:00 AM CT' -> 'Thu Nov 12 at 9:00 AM CT'."""
    m = re.match(r"^(.*?),?\s+(\d{1,2}:\d{2}\s*[AP]M.*)$", label or "")
    if not m:
        return label or ""
    day, clock = m.group(1), m.group(2)
    if day in ("Today", "Tomorrow"):
        day = day.lower()
    return f"{day} at {clock}"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _knowledge(claims: dict[str, Any]) -> str:
    return str(claims.get("knowledge_answer") or "").strip()


def render(outcome: str, claims: dict[str, Any]) -> str:
    name = _first_name(claims)
    phone = str(claims.get("caller_phone") or "").strip()
    emergency_phone = claims.get("emergency_phone") or ""
    kb = _knowledge(claims)

    if outcome == "booked":
        slot = slot_phrase(claims.get("booked_slot", ""))
        tech = claims.get("technician") or "our technician"
        conf = claims.get("confirmation_id") or ""
        if claims.get("is_emergency"):
            text = _with_name("I'm treating this as an emergency{, name}. ", name)
        else:
            text = _with_name("You're all set{, name}. ", name)
        text += f"{tech} is booked for {slot}, and your confirmation number is {conf}."
        return f"{text} {kb}".strip() if kb else text

    if outcome == "escalated":
        text = _with_name(
            "I'm treating this as an emergency{, name}. I couldn't find an open slot, "
            "so I've alerted our on-call technician directly. ", name)
        callback = claims.get("callback_minutes")
        at = f" at {phone}" if phone else ""
        if callback:
            return text + f"They'll call you back{at} within {callback} minutes."
        return text + f"They'll call you back{at} as soon as possible."

    if outcome == "escalated_alert_failed":
        return _with_name(
            "I'm treating this as an emergency{, name}, but I couldn't reach our technician "
            "automatically. ", name) + f"Please call our emergency line now at {emergency_phone}."

    if outcome == "callback_requested":
        days = claims.get("booking_horizon_days")
        window = f" in the next {days} days" if days else ""
        text = _with_name(f"Thanks{{, name}}. I don't have an open appointment{window}, ", name)
        if claims.get("team_callback"):
            at = f" at {phone}" if phone else ""
            return text + f"so I've asked our team to call you back{at} to set up a time."
        return text + f"and I couldn't pass your request to the team automatically. Please call us at {emergency_phone} so we can find you a time."

    if outcome == "out_of_area":
        summary = claims.get("service_area_summary") or "our local area"
        return _with_name(
            "I'm sorry{, name}, but that address is outside our service area, so I can't book "
            "a visit there. ", name) + f"We serve {summary}."

    if outcome == "needs_info":
        missing = list(claims.get("missing_info") or [])
        prefix = f"{kb} " if kb else ""
        if missing:
            if claims.get("is_emergency"):
                ask = f"I'm treating this as urgent. So I can get help to you, what's your {_join(missing)}?"
            else:
                ask = f"I can help you get that scheduled. Could I get your {_join(missing)}?"
            return prefix + ask
        return prefix + "Could you tell me a little more about what's going on with your heating or cooling?"

    if outcome == "info_only":
        return f"{kb} Is there anything else I can help you with?" if kb else "Is there anything else I can help you with?"

    if outcome == "needs_human":
        urgent = (
            f"If this is an emergency, please call our emergency line now at {emergency_phone}. "
            if claims.get("is_emergency") else ""
        )
        asked = claims.get("needs_human_reason") == "asked_for_person"
        if claims.get("team_callback") and phone:
            opener = "Of course. " if asked else "I'm having trouble on my end, so "
            return urgent + opener + f"I've asked a team member to call you back at {phone} as soon as possible."
        opener = "Of course. " if asked else "I'm having trouble on my end. "
        return urgent + opener + f"Please call us at {emergency_phone} and a team member will help you right away."

    return "Thanks for calling. How can I help you today?"
