"""Phase 0: SQLite storage — bookings persist, double booking is impossible."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from backend import db
from backend.tools import booking_tool, calendar_tool

ROOT = Path(__file__).resolve().parent.parent

CUSTOMER = {"name": "Test Caller", "phone": "555-0100", "address": "1 Main St Dallas 75201"}


def test_schema_created_on_first_use():
    path = db.init_db()
    assert path.exists()
    with db.connect() as conn:
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"bookings", "calls", "notifications"} <= tables


def test_booking_survives_a_server_restart(tmp_path):
    """Write a booking in one Python process, read it back in another."""
    db_file = tmp_path / "restart.db"
    env = {**os.environ, "DATABASE_PATH": str(db_file)}
    write = (
        "from backend import db;"
        "row = db.insert_booking(technician='Mike', slot_start='2030-01-01T15:00:00Z',"
        " slot_end='2030-01-01T17:00:00Z', customer_name='Restart Test');"
        "print(row['id'])"
    )
    booking_id = subprocess.run(
        [sys.executable, "-c", write], cwd=ROOT, env=env,
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert booking_id.startswith("BK-")

    read = f"from backend import db; print(db.get_booking('{booking_id}')['customer_name'])"
    name = subprocess.run(
        [sys.executable, "-c", read], cwd=ROOT, env=env,
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert name == "Restart Test"


def test_same_tech_and_slot_cannot_be_booked_twice():
    kwargs = dict(technician="Sarah", slot_start="2030-01-02T15:00:00Z", slot_end="2030-01-02T17:00:00Z")
    db.insert_booking(**kwargs)
    with pytest.raises(db.SlotTaken):
        db.insert_booking(**kwargs)


def test_two_simultaneous_bookings_produce_exactly_one():
    kwargs = dict(technician="Carlos", slot_start="2030-01-03T15:00:00Z", slot_end="2030-01-03T17:00:00Z")
    db.init_db()
    barrier = threading.Barrier(8)
    outcomes: list[str] = []
    lock = threading.Lock()

    def worker():
        barrier.wait()
        try:
            db.insert_booking(**kwargs)
            result = "ok"
        except db.SlotTaken:
            result = "taken"
        with lock:
            outcomes.append(result)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert outcomes.count("ok") == 1
    assert outcomes.count("taken") == 7
    with db.connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE technician = ? AND slot_start = ?",
            ("Carlos", "2030-01-03T15:00:00Z"),
        ).fetchone()[0]
    assert n == 1


def test_create_booking_moves_to_next_free_slot_on_conflict():
    first = calendar_tool.get_availability()[0]
    taken = booking_tool.create_booking(CUSTOMER, first["slot_id"], "AC out")
    assert taken["booking_status"] == "confirmed"

    # Same slot again (e.g. a second caller with stale availability).
    second = booking_tool.create_booking(CUSTOMER, first["slot_id"], "AC out")
    assert second["booking_status"] == "confirmed"
    assert second["slot"]["slot_id"] != first["slot_id"]
    assert second["requested_slot_id"] == first["slot_id"]


def test_create_booking_returns_no_slots_when_calendar_is_full(monkeypatch):
    monkeypatch.setattr(booking_tool, "MAX_SLOT_ATTEMPTS", 100)
    slots = calendar_tool.get_availability()
    for s in slots:
        assert booking_tool.create_booking(CUSTOMER, s["slot_id"], "x")["booking_status"] == "confirmed"
    assert calendar_tool.get_availability() == []
    result = booking_tool.create_booking(CUSTOMER, slots[0]["slot_id"], "x")
    assert result["booking_status"] == "no_slots_available"
    assert result["confirmation_id"] is None


def test_booked_slot_disappears_from_availability():
    before = calendar_tool.get_availability()
    booking_tool.create_booking(CUSTOMER, before[0]["slot_id"], "x")
    after = calendar_tool.get_availability()
    assert len(after) == len(before) - 1
    assert before[0]["slot_id"] not in {s["slot_id"] for s in after}


def test_call_row_is_created_then_updated_across_turns():
    call_id = db.new_call_id()
    db.upsert_call(call_id, session_id="sess-1", caller_name="Ann", address="1 Main St 75201",
                   intent="new_booking", final_reply="What's your phone?")
    # Turn 2 carries no address of its own; the earlier value must survive.
    db.upsert_call(call_id, session_id="sess-1", phone="555-0100", address="",
                   intent="new_booking", booking_id="BK-1234", final_reply="You're all set.")
    row = db.get_call(call_id)
    assert row["caller_name"] == "Ann"
    assert row["address"] == "1 Main St 75201"
    assert row["phone"] == "555-0100"
    assert row["booking_id"] == "BK-1234"
    assert row["final_reply"] == "You're all set."
    assert db.find_call_id_by_session("sess-1") == call_id
