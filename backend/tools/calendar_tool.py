"""
Calendar tool — a rolling calendar generated from config/business.json.

  - get_availability(prefer_today=False, emergency=False) -> list[slot]
  - find_slot(slot_id) -> slot | None
  - slot_from_booking(row) -> slot           (for a stored booking)
  - is_after_hours(when=None) -> bool

Slots are generated for the next `booking_horizon_days`, starting now in the
business `timezone`, from `hours` and `slot_minutes`, for every technician.

Availability = generated slots − booked (technician, slot_start) pairs in
SQLite − slots that already started.

Emergency buffer: on each day, the first `emergency_buffer_slots_per_day`
open slots (earliest first) are held back for emergencies. A non-emergency
booking can never take them; an emergency can, and because they are the
soonest open slots, an emergency always gets the earliest possible time.

Slot shape:
  {slot_id, start_time, end_time, technician, label, available, emergency_only}
start_time / end_time are ISO 8601 in the business timezone (with offset);
the database stores UTC. `label` is for speech/display, e.g. "Today 2:00 PM CT".
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from backend import clock, config, db

_DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

# Generic US zone names ("CT") instead of CST/CDT, as callers say them.
_GENERIC_TZ = {
    "CST": "CT", "CDT": "CT", "EST": "ET", "EDT": "ET",
    "MST": "MT", "MDT": "MT", "PST": "PT", "PDT": "PT",
}


def business_tz() -> ZoneInfo:
    return ZoneInfo(config.business()["timezone"])


def _parse_hhmm(value: str) -> time:
    hh, mm = value.split(":")
    return time(int(hh), int(mm))


def _tz_abbrev(local: datetime) -> str:
    name = local.tzname() or ""
    return _GENERIC_TZ.get(name, name)


def _clock_text(local: datetime) -> str:
    hour = local.hour % 12 or 12
    return f"{hour}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def label_for(start_local: datetime, now_local: datetime) -> str:
    """'Today 2:00 PM CT' / 'Tomorrow 9:00 AM CT' / 'Thu Nov 12, 9:00 AM CT'."""
    day = start_local.date()
    today = now_local.date()
    if day == today:
        prefix = "Today"
    elif day == today + timedelta(days=1):
        prefix = "Tomorrow"
    else:
        prefix = f"{start_local.strftime('%a %b')} {start_local.day},"
    return f"{prefix} {_clock_text(start_local)} {_tz_abbrev(start_local)}"


def absolute_label(start_iso: str) -> str:
    """'Tue Nov 10, 2:00 PM CT' — for text messages, which are read later,
    so 'Today' would be ambiguous."""
    local = db.parse_iso(start_iso).astimezone(business_tz())
    return f"{local.strftime('%a %b')} {local.day}, {_clock_text(local)} {_tz_abbrev(local)}"


def slot_id_for(start_local: datetime, technician: str) -> str:
    return f"{start_local.strftime('%Y%m%d-%H%M')}-{technician}"


def _make_slot(start_local: datetime, end_local: datetime, tech: str, now_local: datetime) -> dict[str, Any]:
    return {
        "slot_id": slot_id_for(start_local, tech),
        "start_time": start_local.isoformat(),
        "end_time": end_local.isoformat(),
        "technician": tech,
        "label": label_for(start_local, now_local),
    }


def _generate(now_utc: datetime) -> list[dict[str, Any]]:
    """Every slot in the horizon (booked or not, started or not), sorted by
    start time, then technician order from the config."""
    biz = config.business()
    tz = business_tz()
    now_local = now_utc.astimezone(tz)
    step = timedelta(minutes=int(biz["slot_minutes"]))
    techs = list(biz["technicians"])

    slots: list[dict[str, Any]] = []
    for offset in range(int(biz["booking_horizon_days"])):
        day: date = now_local.date() + timedelta(days=offset)
        hours = biz["hours"].get(_DAY_KEYS[day.weekday()])
        if not hours:
            continue
        open_local = datetime.combine(day, _parse_hhmm(hours[0]), tzinfo=tz)
        close_local = datetime.combine(day, _parse_hhmm(hours[1]), tzinfo=tz)
        start = open_local
        while start + step <= close_local:
            for tech in techs:
                slots.append(_make_slot(start, start + step, tech, now_local))
            start += step
    return slots


def _utc_key(slot: dict[str, Any]) -> tuple[str, str]:
    return slot["technician"], db.to_utc_iso(db.parse_iso(slot["start_time"]))


def _open_slots(now_utc: datetime) -> list[dict[str, Any]]:
    """Unbooked slots that have not started, each flagged emergency_only if
    it is part of that day's emergency buffer."""
    taken = db.booked_keys(since_utc=db.to_utc_iso(now_utc))
    buffer_per_day = int(config.business().get("emergency_buffer_slots_per_day", 0))

    open_slots = [
        s for s in _generate(now_utc)
        if db.parse_iso(s["start_time"]) > now_utc and _utc_key(s) not in taken
    ]
    held_per_day: dict[str, int] = {}
    for s in open_slots:  # already sorted earliest first
        day = s["start_time"][:10]
        held = held_per_day.get(day, 0)
        s["emergency_only"] = held < buffer_per_day
        held_per_day[day] = held + 1
        s["available"] = True
    return open_slots


def get_availability(prefer_today: bool = False, emergency: bool = False) -> list[dict]:
    """Open slots, chronological (so today comes first, then tomorrow morning).
    Non-emergency callers never see the emergency buffer slots.

    prefer_today is kept for the Booking Agent's tool schema; the list is
    already today-first because it is chronological."""
    slots = _open_slots(clock.now())
    if not emergency:
        slots = [s for s in slots if not s["emergency_only"]]
    return slots


def find_slot(slot_id: str) -> dict | None:
    """Look up a generated slot by id (booked or not)."""
    return next((s for s in _generate(clock.now()) if s["slot_id"] == slot_id), None)


def slot_from_booking(row: dict[str, Any]) -> dict[str, Any]:
    """Rebuild the slot dict for a stored booking (labels relative to now)."""
    tz = business_tz()
    start_local = db.parse_iso(row["slot_start"]).astimezone(tz)
    end_local = db.parse_iso(row["slot_end"]).astimezone(tz)
    slot = _make_slot(start_local, end_local, row["technician"], clock.now().astimezone(tz))
    slot["available"] = False
    return slot


def is_after_hours(when: datetime | None = None) -> bool:
    """True when `when` (default now) is outside the business hours."""
    local = (when or clock.now()).astimezone(business_tz())
    hours = config.business()["hours"].get(_DAY_KEYS[local.weekday()])
    if not hours:
        return True
    return not (_parse_hhmm(hours[0]) <= local.time() < _parse_hhmm(hours[1]))
