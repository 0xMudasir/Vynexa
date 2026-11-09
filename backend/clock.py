"""Single source of "now", so tests can freeze time (monkeypatch clock.now)."""

from __future__ import annotations

from datetime import datetime, timezone


def now() -> datetime:
    """Current time, timezone-aware UTC."""
    return datetime.now(timezone.utc)
