"""
Optional Google Sheets logging of confirmed bookings.

Set SHEETS_WEBHOOK_URL in .env to a Google Apps Script Web App URL (see
.env.example). When it is unset, logging is a no-op, so the app
runs perfectly fine without it. A logging failure NEVER affects the caller —
errors are printed to stderr and swallowed.

One row is appended per freshly-confirmed booking, with this column order:

  Timestamp | Confirmation ID | Status | Name | Phone | Address | Problem |
  Urgency | Intent | Technician | Appointment | In Service Area | Reply
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import urllib.request
from datetime import datetime, timezone
from typing import Any


# Column order the Apps Script writes. Keep in sync with the header row there.
COLUMNS = [
    "timestamp", "confirmation_id", "status", "name", "phone", "address",
    "problem", "urgency", "intent", "technician", "appointment", "in_service_area",
    "reply",
]


def _webhook_url() -> str:
    return (os.getenv("SHEETS_WEBHOOK_URL") or "").strip()


def enabled() -> bool:
    return bool(_webhook_url())


def build_record(
    *,
    triage_output: dict[str, Any],
    booking_output: dict[str, Any],
    final_reply: str = "",
    status: str = "Confirmed",
) -> dict[str, Any]:
    """Flatten the agent outputs into one row of caller + booking details."""
    entities = (triage_output or {}).get("entities") or {}
    slot = (booking_output or {}).get("slot") or {}

    in_area = ""
    for call in (booking_output or {}).get("tool_calls", []) or []:
        if call.get("tool") == "is_in_service_area":
            val = (call.get("output") or {}).get("in_area")
            if isinstance(val, bool):
                in_area = "Yes" if val else "No"

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "confirmation_id": (booking_output or {}).get("confirmation_id") or "",
        "status": status,
        "name": entities.get("name", ""),
        "phone": entities.get("phone", ""),
        "address": entities.get("address", ""),
        "problem": entities.get("problem", ""),
        "urgency": (triage_output or {}).get("urgency", ""),
        "intent": (triage_output or {}).get("intent", ""),
        "technician": slot.get("technician", ""),
        "appointment": slot.get("start_time", ""),
        "in_service_area": in_area,
        "reply": final_reply or "",
    }


async def log_booking(record: dict[str, Any]) -> None:
    """POST a booking row to the Sheets webhook. No-op if not configured."""
    url = _webhook_url()
    if not url:
        return

    def _post() -> None:
        data = json.dumps(record).encode("utf-8")
        req = urllib.request.Request(
            url, data=data, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            resp.read()

    try:
        await asyncio.to_thread(_post)
    except Exception as e:  # noqa: BLE001 — logging must never break a call
        print(f"[sheets_logger] failed to log booking: {e}", file=sys.stderr)
