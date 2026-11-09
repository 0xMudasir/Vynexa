"""Phase 1.1: rolling calendar — future slots only, emergency buffer, UTC storage."""

from __future__ import annotations

import threading
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from backend import db
from backend.tools import booking_tool, calendar_tool
from conftest import CHICAGO, freeze

TZ = ZoneInfo(CHICAGO)
CUSTOMER = {"name": "Test Caller", "phone": "214-555-0100", "address": "1 Main St Dallas 75201"}


@pytest.mark.parametrize("local_now", [
    "2026-11-10T10:30",   # Tuesday mid-morning
    "2026-11-10T06:00",   # before opening
    "2026-11-10T18:45",   # during the last slot of the day
    "2026-11-14T17:00",   # Saturday after closing
    "2026-11-15T12:00",   # Sunday (closed)
    "2026-03-08T01:30",   # night of the spring-forward DST change
    "2026-11-01T01:30",   # night of the fall-back DST change
    "2027-02-28T23:59",   # far-future date, late night
])
def test_availability_is_always_in_the_future_and_within_horizon(monkeypatch, local_now):
    now = freeze(monkeypatch, local_now)
    for emergency in (False, True):
        slots = calendar_tool.get_availability(emergency=emergency)
        assert slots, "there should always be open slots in an empty calendar"
        for s in slots:
            start = db.parse_iso(s["start_time"])
            assert start > now
            assert start < now + timedelta(days=8)


def test_no_slot_already_started_is_offered(monkeypatch):
    freeze(monkeypatch, "2026-11-10T11:05")  # the 11:00 slots started 5 min ago
    labels = {s["label"] for s in calendar_tool.get_availability(emergency=True)}
    assert "Today 11:00 AM CT" not in labels
    assert "Today 1:00 PM CT" in labels


def test_slots_follow_business_hours(monkeypatch):
    freeze(monkeypatch, "2026-11-09T06:00")  # Monday before opening
    slots = calendar_tool.get_availability(emergency=True)
    by_day: dict[str, set[str]] = {}
    for s in slots:
        local = db.parse_iso(s["start_time"]).astimezone(TZ)
        by_day.setdefault(local.strftime("%a"), set()).add(local.strftime("%H:%M"))
    assert "Sun" not in by_day
    assert by_day["Mon"] == {"07:00", "09:00", "11:00", "13:00", "15:00", "17:00"}
    assert by_day["Sat"] == {"08:00", "10:00", "12:00", "14:00"}
    assert {s["technician"] for s in slots} == {"Mike", "Sarah", "Carlos"}


def test_labels_are_spoken_in_business_time(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    first = calendar_tool.get_availability(emergency=True)[0]
    assert first["label"] == "Today 11:00 AM CT"
    tomorrow = [s for s in calendar_tool.get_availability() if s["label"].startswith("Tomorrow")]
    assert tomorrow[0]["label"] == "Tomorrow 7:00 AM CT"


def test_emergency_buffer_held_back_from_routine_bookings(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    every = calendar_tool.get_availability(emergency=True)
    routine = calendar_tool.get_availability(emergency=False)
    held = [s for s in every if s["emergency_only"]]
    # One slot per day (7-day horizon, Sunday closed -> 6 days).
    assert len(held) == 6
    assert len(routine) == len(every) - len(held)
    # The held slot is the soonest open slot of its day, so an emergency
    # always gets the earliest possible time.
    assert held[0]["slot_id"] == every[0]["slot_id"]
    assert held[0]["slot_id"] not in {s["slot_id"] for s in routine}


def test_routine_booking_cannot_take_the_buffer_slot(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    buffer_slot = calendar_tool.get_availability(emergency=True)[0]
    assert buffer_slot["emergency_only"]
    result = booking_tool.create_booking(CUSTOMER, buffer_slot["slot_id"], "tune-up")
    assert result["booking_status"] == "confirmed"
    assert result["slot"]["slot_id"] != buffer_slot["slot_id"]

    emergency = booking_tool.create_booking(CUSTOMER, buffer_slot["slot_id"], "no AC", is_emergency=True)
    assert emergency["slot"]["slot_id"] == buffer_slot["slot_id"]
    assert db.get_booking(emergency["confirmation_id"])["is_emergency"] == 1


def test_booking_is_stored_in_utc(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    slot = calendar_tool.get_availability()[0]  # Today 11:00 AM CST = 17:00 UTC
    result = booking_tool.create_booking(CUSTOMER, slot["slot_id"], "x")
    row = db.get_booking(result["confirmation_id"])
    assert row["slot_start"].endswith("Z")
    assert db.parse_iso(row["slot_start"]) == db.parse_iso(slot["start_time"])


def test_same_slot_twice_at_the_same_time_gives_exactly_one_booking(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    target = calendar_tool.get_availability()[0]
    db.init_db()
    barrier = threading.Barrier(2)
    results: list[dict] = []

    def book():
        barrier.wait()
        results.append(booking_tool.create_booking(CUSTOMER, target["slot_id"], "x"))

    threads = [threading.Thread(target=book) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(r["booking_status"] == "confirmed" for r in results)
    assert len({r["slot"]["slot_id"] for r in results}) == 2  # loser moved on
    with db.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE technician = ? AND slot_start = ?",
            (target["technician"], db.to_utc_iso(db.parse_iso(target["start_time"]))),
        ).fetchone()[0]
    assert n == 1


def test_find_slot_and_rebuild_from_booking(monkeypatch):
    freeze(monkeypatch, "2026-11-10T10:30")
    slot = calendar_tool.get_availability()[0]
    assert calendar_tool.find_slot(slot["slot_id"])["start_time"] == slot["start_time"]
    result = booking_tool.create_booking(CUSTOMER, slot["slot_id"], "x")
    rebuilt = calendar_tool.slot_from_booking(db.get_booking(result["confirmation_id"]))
    assert rebuilt["label"] == slot["label"]
    assert rebuilt["technician"] == slot["technician"]


@pytest.mark.parametrize("local_now, after", [
    ("2026-11-10T10:30", False),
    ("2026-11-10T06:59", True),
    ("2026-11-10T19:00", True),
    ("2026-11-14T15:59", False),
    ("2026-11-14T16:00", True),
    ("2026-11-15T12:00", True),
])
def test_after_hours(monkeypatch, local_now, after):
    freeze(monkeypatch, local_now)
    assert calendar_tool.is_after_hours() is after
