"""Phase 3: Owner view API — auth, stats, calls list, call detail."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend import config, db
from backend.tools import booking_tool, calendar_tool
from conftest import TEST_ADMIN_PASSWORD, freeze

AUTH = {"Authorization": f"Bearer {TEST_ADMIN_PASSWORD}"}


@pytest.fixture
def client(monkeypatch):
    freeze(monkeypatch, "2026-11-10T21:30")  # Tuesday, after hours
    from backend.main import app
    with TestClient(app) as c:
        yield c


def make_call(*, outcome, after_hours=False, booked=False, created_at=None, name="Ann Lee"):
    booking_id = None
    if booked:
        slot = calendar_tool.get_availability()[0]
        booking_id = booking_tool.create_booking(
            {"name": name, "phone": "214-555-0100", "address": "1 Main St Dallas 75201"},
            slot["slot_id"], "AC out")["confirmation_id"]
    call_id = db.new_call_id()
    db.upsert_call(call_id, session_id=call_id, caller_name=name, phone="214-555-0100",
                   address="1 Main St Dallas 75201", problem="AC out", intent="new_booking",
                   urgency="medium", outcome=outcome, booking_id=booking_id, after_hours=after_hours,
                   final_reply="ok", transcript=[{"role": "caller", "content": "hi"},
                                                 {"role": "agent", "content": "ok"}])
    if created_at:
        with db.connect() as conn:
            conn.execute("UPDATE calls SET created_at = ? WHERE id = ?", (created_at, call_id))
    return call_id


@pytest.mark.parametrize("path", ["/api/admin/stats", "/api/admin/calls", "/api/admin/calls/CL-x"])
def test_admin_endpoints_require_the_password(client, path):
    assert client.get(path).status_code == 401
    assert client.get(path, headers={"Authorization": "Bearer nope"}).status_code == 401


def test_admin_disabled_without_password(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    assert client.get("/api/admin/stats", headers=AUTH).status_code == 503


def test_empty_day(client):
    stats = client.get("/api/admin/stats", headers=AUTH).json()
    assert (stats["calls"], stats["bookings"], stats["emergencies"], stats["after_hours"]) == (0, 0, 0, 0)
    assert stats["revenue_estimate_usd"] == 0
    assert client.get("/api/admin/calls", headers=AUTH).json()["calls"] == []


def test_stats_today_and_7d(client):
    make_call(outcome="booked", booked=True)
    make_call(outcome="booked", booked=True, after_hours=True)
    make_call(outcome="escalated", after_hours=True)
    make_call(outcome="info_only")
    # Four days ago: counts for 7d only.
    make_call(outcome="escalated_alert_failed", created_at="2026-11-06T18:00:00Z")
    # Ten days ago: in neither range.
    make_call(outcome="booked", created_at="2026-10-31T18:00:00Z")

    today = client.get("/api/admin/stats?range=today", headers=AUTH).json()
    avg = config.business()["avg_job_value_usd"]
    assert (today["calls"], today["bookings"], today["emergencies"], today["after_hours"]) == (4, 2, 1, 2)
    assert today["revenue_estimate_usd"] == 2 * avg

    week = client.get("/api/admin/stats?range=7d", headers=AUTH).json()
    assert (week["calls"], week["emergencies"]) == (5, 2)


def test_today_starts_at_business_midnight(client):
    # 05:59 UTC on Nov 10 = 11:59 PM Nov 9 in Dallas -> yesterday.
    make_call(outcome="info_only", created_at="2026-11-10T05:59:00Z")
    make_call(outcome="info_only", created_at="2026-11-10T06:01:00Z")
    assert client.get("/api/admin/stats", headers=AUTH).json()["calls"] == 1


def test_calls_list_newest_first_with_appointment(client):
    first = make_call(outcome="info_only", name="First Caller")
    second = make_call(outcome="booked", booked=True, name="Second Caller")
    with db.connect() as conn:
        conn.execute("UPDATE calls SET created_at = '2026-11-11T01:00:00Z' WHERE id = ?", (first,))
        conn.execute("UPDATE calls SET created_at = '2026-11-11T02:00:00Z' WHERE id = ?", (second,))
    calls = client.get("/api/admin/calls?limit=50", headers=AUTH).json()["calls"]
    assert [c["id"] for c in calls] == [second, first]
    assert calls[0]["appointment"].endswith("CT") and calls[0]["technician"]
    assert calls[1]["appointment"] is None


def test_call_detail_has_transcript_and_alerts(client):
    import asyncio

    from backend import notify
    call_id = make_call(outcome="escalated")
    asyncio.run(notify.send(call_id=call_id, purpose="owner_emergency", body="🚨 EMERGENCY test",
                            to="+12145550100", audience="owner"))
    detail = client.get(f"/api/admin/calls/{call_id}", headers=AUTH).json()
    assert detail["transcript"] == [{"role": "caller", "content": "hi"}, {"role": "agent", "content": "ok"}]
    (alert,) = detail["notifications"]
    assert alert["purpose"] == "owner_emergency" and alert["recipient"] == "+1 •••• 0100"
    assert alert["body"] == "🚨 EMERGENCY test"
    assert client.get("/api/admin/calls/CL-missing", headers=AUTH).status_code == 404


def test_four_samples_are_offered(client):
    samples = client.get("/api/sample-inputs").json()
    assert [s["label"] for s in samples] == [
        "Emergency: no AC, baby at home", "Routine booking + pricing question",
        "FAQ: pricing and service area", "Out of area (Fort Worth 76102)"]
