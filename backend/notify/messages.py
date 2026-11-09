"""
Message bodies for every notification purpose (brief, section 2.2).

| purpose             | to     | when                                  |
|---------------------|--------|---------------------------------------|
| caller_confirmation | caller | booked                                |
| owner_booking       | owner  | booked                                |
| owner_emergency     | owner  | escalated (emergency, no slot free)   |
| owner_callback      | owner  | callback_requested / needs_human      |
"""

from __future__ import annotations

from typing import Any

from backend import config
from backend.tools import calendar_tool

CALLER_CONFIRMATION = "caller_confirmation"
OWNER_BOOKING = "owner_booking"
OWNER_EMERGENCY = "owner_emergency"
OWNER_CALLBACK = "owner_callback"

AUDIENCE = {
    CALLER_CONFIRMATION: "caller",
    OWNER_BOOKING: "owner",
    OWNER_EMERGENCY: "owner",
    OWNER_CALLBACK: "owner",
}


def _caller(triage: dict[str, Any], caller_message: str = "") -> dict[str, str]:
    ents = (triage or {}).get("entities") or {}
    problem = str(ents.get("problem") or "").strip()
    if not problem and caller_message:
        excerpt = caller_message.strip().replace("\n", " ")
        problem = f'said: "{excerpt[:200]}"'
    return {
        "name": str(ents.get("name") or "").strip() or "Unknown caller",
        "phone": str(ents.get("phone") or "").strip() or "(no phone given)",
        "address": str(ents.get("address") or "").strip() or "(no address given)",
        "problem": problem or "(no problem described)",
    }


def _slot_text(booking: dict[str, Any]) -> str:
    slot = booking.get("slot") or {}
    if slot.get("start_time"):
        return calendar_tool.absolute_label(slot["start_time"])
    return slot.get("label") or "the scheduled time"


def caller_confirmation(booking: dict[str, Any]) -> str:
    biz = config.business()["business_name"]
    tech = (booking.get("slot") or {}).get("technician") or "our technician"
    return (f"{biz}: your appointment is confirmed for {_slot_text(booking)}, "
            f"technician {tech}. Ref {booking.get('confirmation_id')}.")


def owner_booking(booking: dict[str, Any], triage: dict[str, Any]) -> str:
    c = _caller(triage)
    tech = (booking.get("slot") or {}).get("technician") or "?"
    tag = " (EMERGENCY)" if str((triage or {}).get("urgency", "")).lower() == "emergency" else ""
    return (f"New booking {booking.get('confirmation_id')}{tag}: {c['name']}, {c['address']}, "
            f"{c['problem']}, {_slot_text(booking)}, {tech}.")


def owner_emergency(triage: dict[str, Any], caller_message: str) -> str:
    c = _caller(triage, caller_message)
    minutes = config.business()["emergency_callback_minutes"]
    return (f"🚨 EMERGENCY, no slot free: {c['name']} {c['phone']}, {c['address']}, {c['problem']}. "
            f"Call back within {minutes} min.")


def owner_callback(triage: dict[str, Any], caller_message: str) -> str:
    c = _caller(triage, caller_message)
    prefix = "URGENT " if str((triage or {}).get("urgency", "")).lower() == "emergency" else ""
    return f"{prefix}Callback needed: {c['name']} {c['phone']}, {c['problem']}."
