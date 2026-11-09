"""
SQLite storage (Python stdlib `sqlite3`), one file at DATABASE_PATH.

Holds all mutable state: bookings, calls, notifications. Content that is not
state (the knowledge base) stays in JSON.

Times are stored as ISO 8601 UTC strings ("2026-11-10T20:00:00Z"); the fixed
format matters because UNIQUE(technician, slot_start) compares strings.

Each function opens its own short-lived connection, so it is safe to call
from any thread. Double booking is prevented by the UNIQUE constraint, not by
application locks: the second concurrent insert fails and raises SlotTaken.
"""

from __future__ import annotations

import json
import random
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend import clock, config

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
  id            TEXT PRIMARY KEY,
  technician    TEXT NOT NULL,
  slot_start    TEXT NOT NULL,
  slot_end      TEXT NOT NULL,
  is_emergency  INTEGER NOT NULL DEFAULT 0,
  customer_name TEXT, phone TEXT, address TEXT, problem TEXT,
  status        TEXT NOT NULL DEFAULT 'confirmed',
  created_at    TEXT NOT NULL,
  UNIQUE (technician, slot_start)
);

CREATE TABLE IF NOT EXISTS calls (
  id            TEXT PRIMARY KEY,
  session_id    TEXT, created_at TEXT NOT NULL,
  caller_name   TEXT, phone TEXT, address TEXT, problem TEXT,
  intent        TEXT, urgency TEXT, outcome TEXT,
  booking_id    TEXT, after_hours INTEGER DEFAULT 0,
  final_reply   TEXT, transcript_json TEXT, result_json TEXT,
  elapsed_ms    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_calls_session ON calls(session_id);
CREATE INDEX IF NOT EXISTS idx_calls_created ON calls(created_at);

CREATE TABLE IF NOT EXISTS notifications (
  id TEXT PRIMARY KEY, call_id TEXT, created_at TEXT NOT NULL,
  channel TEXT, recipient TEXT, purpose TEXT, body TEXT,
  status TEXT,
  provider_id TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS idx_notifications_call ON notifications(call_id);
"""


class SlotTaken(Exception):
    """The (technician, slot_start) pair is already booked."""


# ------------------------------------------------------------------ helpers


def utc_now_iso() -> str:
    return to_utc_iso(clock.now())


def to_utc_iso(dt: datetime) -> str:
    """Canonical UTC string. Naive datetimes are rejected (ambiguous)."""
    if dt.tzinfo is None:
        raise ValueError("to_utc_iso needs a timezone-aware datetime")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    """Parse an ISO 8601 string (accepts a trailing 'Z')."""
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value)


# --------------------------------------------------------------- connection

_initialized: set[Path] = set()
_init_lock = threading.Lock()


def _ensure_schema(path: Path) -> None:
    if path in _initialized and path.exists():
        return
    with _init_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, timeout=10)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.commit()
        finally:
            conn.close()
        _initialized.add(path)


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Short-lived connection; commits on success, rolls back on error."""
    path = config.database_path()
    _ensure_schema(path)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:  # transaction: commit / rollback
            yield conn
    finally:
        conn.close()


def init_db() -> Path:
    """Create the database file and tables if needed. Returns the path."""
    path = config.database_path()
    _ensure_schema(path)
    return path


def ping() -> bool:
    try:
        with connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return True
    except Exception:  # noqa: BLE001
        return False


# ----------------------------------------------------------------- bookings


def _new_booking_id() -> str:
    return f"BK-{random.randint(1000, 9999)}"


def insert_booking(
    *,
    technician: str,
    slot_start: str,
    slot_end: str,
    is_emergency: bool = False,
    customer_name: str = "",
    phone: str = "",
    address: str = "",
    problem: str = "",
) -> dict[str, Any]:
    """Insert a confirmed booking. Raises SlotTaken if that technician is
    already booked at slot_start. Retries on the (rare) BK-id collision."""
    for _ in range(20):
        booking_id = _new_booking_id()
        row = {
            "id": booking_id,
            "technician": technician,
            "slot_start": slot_start,
            "slot_end": slot_end,
            "is_emergency": 1 if is_emergency else 0,
            "customer_name": customer_name,
            "phone": phone,
            "address": address,
            "problem": problem,
            "status": "confirmed",
            "created_at": utc_now_iso(),
        }
        try:
            with connect() as conn:
                conn.execute(
                    "INSERT INTO bookings (id, technician, slot_start, slot_end, is_emergency,"
                    " customer_name, phone, address, problem, status, created_at)"
                    " VALUES (:id, :technician, :slot_start, :slot_end, :is_emergency,"
                    " :customer_name, :phone, :address, :problem, :status, :created_at)",
                    row,
                )
            return row
        except sqlite3.IntegrityError as e:
            msg = str(e)
            if "bookings.technician" in msg or "bookings.slot_start" in msg:
                raise SlotTaken(f"{technician} is already booked at {slot_start}") from e
            if "bookings.id" in msg:
                continue  # id collision: pick another id
            raise
    raise RuntimeError("Could not allocate a unique booking id")


def booked_keys(since_utc: str | None = None) -> set[tuple[str, str]]:
    """(technician, slot_start) pairs that are taken by a confirmed booking."""
    sql = "SELECT technician, slot_start FROM bookings WHERE status = 'confirmed'"
    params: tuple[Any, ...] = ()
    if since_utc:
        sql += " AND slot_end > ?"
        params = (since_utc,)
    with connect() as conn:
        return {(r["technician"], r["slot_start"]) for r in conn.execute(sql, params)}


def get_booking(booking_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
    return dict(row) if row else None


def delete_booking(booking_id: str) -> bool:
    """Hard-delete a booking (used by the smoke-test script for cleanup)."""
    with connect() as conn:
        cur = conn.execute("DELETE FROM bookings WHERE id = ?", (booking_id,))
    return cur.rowcount > 0


# -------------------------------------------------------------------- calls


def find_call_id_by_session(session_id: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id FROM calls WHERE session_id = ? ORDER BY created_at LIMIT 1",
            (session_id,),
        ).fetchone()
    return row["id"] if row else None


def new_call_id() -> str:
    return f"CL-{uuid.uuid4().hex[:10]}"


# Columns that keep their earlier value when a later turn has nothing new
# (e.g. turn 2 says "yes, book it" and carries no address of its own).
_STICKY = ("caller_name", "phone", "address", "problem", "booking_id")


def upsert_call(
    call_id: str,
    *,
    session_id: str | None = None,
    caller_name: str = "",
    phone: str = "",
    address: str = "",
    problem: str = "",
    intent: str = "",
    urgency: str = "",
    outcome: str | None = None,
    booking_id: str | None = None,
    after_hours: bool = False,
    final_reply: str = "",
    transcript: list[dict[str, Any]] | None = None,
    result: dict[str, Any] | None = None,
    elapsed_ms: int | None = None,
) -> None:
    """Insert the call row, or update it on later turns of the same call."""
    row = {
        "id": call_id,
        "session_id": session_id,
        "created_at": utc_now_iso(),
        "caller_name": caller_name,
        "phone": phone,
        "address": address,
        "problem": problem,
        "intent": intent,
        "urgency": urgency,
        "outcome": outcome,
        "booking_id": booking_id or "",
        "after_hours": 1 if after_hours else 0,
        "final_reply": final_reply,
        "transcript_json": json.dumps(transcript or [], ensure_ascii=False),
        "result_json": json.dumps(result or {}, ensure_ascii=False, default=str),
        "elapsed_ms": elapsed_ms,
    }
    updates = []
    for col in ("caller_name", "phone", "address", "problem", "intent", "urgency",
                "outcome", "booking_id", "after_hours", "final_reply",
                "transcript_json", "result_json", "elapsed_ms"):
        if col in _STICKY:
            updates.append(f"{col} = COALESCE(NULLIF(excluded.{col}, ''), calls.{col})")
        elif col == "after_hours":
            updates.append("after_hours = MAX(calls.after_hours, excluded.after_hours)")
        else:
            updates.append(f"{col} = excluded.{col}")
    cols = ", ".join(row)
    vals = ", ".join(f":{k}" for k in row)
    with connect() as conn:
        conn.execute(
            f"INSERT INTO calls ({cols}) VALUES ({vals}) "
            f"ON CONFLICT(id) DO UPDATE SET {', '.join(updates)}",
            row,
        )


def get_call(call_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
    return dict(row) if row else None


# ------------------------------------------------------------ notifications


def insert_notification(
    *,
    call_id: str | None,
    channel: str,
    recipient: str,
    purpose: str,
    body: str,
    status: str,
    provider_id: str | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    row = {
        "id": f"NT-{uuid.uuid4().hex[:10]}",
        "call_id": call_id,
        "created_at": utc_now_iso(),
        "channel": channel,
        "recipient": recipient,
        "purpose": purpose,
        "body": body,
        "status": status,
        "provider_id": provider_id,
        "error": error,
    }
    with connect() as conn:
        conn.execute(
            "INSERT INTO notifications (id, call_id, created_at, channel, recipient, purpose,"
            " body, status, provider_id, error) VALUES (:id, :call_id, :created_at, :channel,"
            " :recipient, :purpose, :body, :status, :provider_id, :error)",
            row,
        )
    return row


def list_calls(since_utc: str, limit: int = 50) -> list[dict[str, Any]]:
    """Calls created at/after since_utc, newest first, with their booking."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT c.*, b.technician AS booking_technician, b.slot_start AS booking_slot_start,"
            " b.slot_end AS booking_slot_end"
            " FROM calls c LEFT JOIN bookings b ON b.id = c.booking_id AND b.status = 'confirmed'"
            " WHERE c.created_at >= ? ORDER BY c.created_at DESC, c.rowid DESC LIMIT ?",
            (since_utc, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def call_stats(since_utc: str) -> dict[str, int]:
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS calls,"
            " SUM(CASE WHEN booking_id IS NOT NULL AND booking_id != '' THEN 1 ELSE 0 END) AS bookings,"
            " SUM(CASE WHEN outcome IN ('escalated', 'escalated_alert_failed') THEN 1 ELSE 0 END) AS emergencies,"
            " SUM(CASE WHEN after_hours = 1 THEN 1 ELSE 0 END) AS after_hours"
            " FROM calls WHERE created_at >= ?",
            (since_utc,),
        ).fetchone()
    return {k: int(row[k] or 0) for k in ("calls", "bookings", "emergencies", "after_hours")}


def list_notifications(call_id: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE call_id = ? ORDER BY created_at, rowid",
            (call_id,),
        ).fetchall()
    return [dict(r) for r in rows]
