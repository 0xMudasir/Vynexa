"""
Owner view API (Bearer ADMIN_PASSWORD).

  GET /api/admin/stats?range=today|7d
  GET /api/admin/calls?range=today|7d&limit=50
  GET /api/admin/calls/{call_id}

Ranges are in the business timezone: "today" starts at local midnight,
"7d" at local midnight six days ago (so it covers 7 calendar days).
"""

from __future__ import annotations

import hmac
import json
from datetime import datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from backend import clock, config, db, notify, ratelimit
from backend.tools import calendar_tool


def require_admin(request: Request) -> None:
    """Bearer ADMIN_PASSWORD. Admin endpoints are disabled while it is unset."""
    expected = config.admin_password()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin access is disabled: ADMIN_PASSWORD is not set.")
    ratelimit.check_admin_lockout(request)
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip().encode(), expected.encode()):
        ratelimit.record_admin_failure(request)
        raise HTTPException(
            status_code=401,
            detail="Admin password required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


router = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin)])

Range = Literal["today", "7d"]


def range_start(range_: str) -> str:
    """UTC ISO string for the start of the range (business-local midnight)."""
    tz = calendar_tool.business_tz()
    today = clock.now().astimezone(tz).date()
    first_day = today - timedelta(days=6) if range_ == "7d" else today
    return db.to_utc_iso(datetime.combine(first_day, time(0, 0), tzinfo=tz))


def _summary(row: dict[str, Any]) -> dict[str, Any]:
    slot_start = row.get("booking_slot_start")
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "caller_name": row.get("caller_name") or None,
        "phone": row.get("phone") or None,
        "problem": row.get("problem") or None,
        "outcome": row.get("outcome") or None,
        "urgency": row.get("urgency") or None,
        "after_hours": bool(row.get("after_hours")),
        "booking_id": row.get("booking_id") or None,
        "appointment": calendar_tool.absolute_label(slot_start) if slot_start else None,
        "technician": row.get("booking_technician") or None,
    }


@router.get("/stats")
async def stats(range: Range = Query("today")) -> dict[str, Any]:  # noqa: A002
    since = range_start(range)
    counts = db.call_stats(since)
    avg = float(config.business()["avg_job_value_usd"])
    return {
        "range": range,
        "since": since,
        **counts,
        "avg_job_value_usd": avg,
        # Always an estimate: bookings x configured average job value.
        "revenue_estimate_usd": round(counts["bookings"] * avg, 2),
    }


@router.get("/calls")
async def calls(
    range: Range = Query("today"),  # noqa: A002
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, Any]:
    rows = db.list_calls(range_start(range), limit)
    return {"range": range, "calls": [_summary(r) for r in rows]}


@router.get("/calls/{call_id}")
async def call_detail(call_id: str) -> dict[str, Any]:
    row = db.get_call(call_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Call not found.")
    booking = db.get_booking(row["booking_id"]) if row.get("booking_id") else None
    if booking:
        row["booking_slot_start"] = booking["slot_start"]
        row["booking_technician"] = booking["technician"]
    try:
        transcript = json.loads(row.get("transcript_json") or "[]")
    except ValueError:
        transcript = []
    alerts = []
    for n in db.list_notifications(call_id):
        view = notify.public_view(n)
        view["body"] = n.get("body")
        alerts.append(view)
    return {
        **_summary(row),
        "address": row.get("address") or None,
        "intent": row.get("intent") or None,
        "final_reply": row.get("final_reply") or None,
        "elapsed_ms": row.get("elapsed_ms"),
        "transcript": transcript,
        "notifications": alerts,
    }
