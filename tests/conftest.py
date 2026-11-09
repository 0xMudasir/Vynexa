"""
Shared test fixtures. Every test runs against a fresh temp SQLite file and a
fake LLM endpoint; no test touches the network or the real database.
"""

from __future__ import annotations

import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config, llm_client, notify, ratelimit  # noqa: E402

TEST_ADMIN_PASSWORD = "test-admin-password"


def _no_network(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected LLM network call in tests: {request.url}")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "vynexa-test.db"))
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://llm.test/v1")
    monkeypatch.setenv("LLM_MODEL", "primary-model")
    monkeypatch.setenv("LLM_FALLBACK_MODEL", "fallback-model")
    monkeypatch.delenv("LLM_FAST_MODEL", raising=False)
    monkeypatch.setenv("NOTIFY_PROVIDER", "console")
    monkeypatch.setenv("DEMO_MODE", "true")
    monkeypatch.setenv("ADMIN_PASSWORD", TEST_ADMIN_PASSWORD)
    monkeypatch.setenv("SHEETS_WEBHOOK_URL", "")
    for var in ("OWNER_ALERT_TO", "DEMO_RECIPIENT", "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN",
                "TWILIO_FROM_NUMBER", "WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_API_VERSION"):
        monkeypatch.delenv(var, raising=False)

    # Block real LLM / SMS / WhatsApp traffic and make retry backoff instant.
    llm_client.set_transport(httpx.MockTransport(_no_network))
    notify.set_transport(httpx.MockTransport(_no_network))

    async def _instant_sleep(_seconds: float) -> None:
        return None

    monkeypatch.setattr(llm_client, "_sleep", _instant_sleep)
    config.business.cache_clear()
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    ratelimit.process_window.reset()
    ratelimit.admin_failures.reset()
    yield
    llm_client.set_transport(None)
    notify.set_transport(None)


CHICAGO = "America/Chicago"


def freeze(monkeypatch, local_iso: str):
    """Freeze backend.clock.now() at a business-local time, e.g.
    '2026-11-10T10:30' (a Tuesday). Returns the frozen UTC datetime."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    from backend import clock

    frozen = datetime.fromisoformat(local_iso).replace(tzinfo=ZoneInfo(CHICAGO)).astimezone(timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: frozen)
    return frozen


def llm_reply(content: str = "ok", tool_calls: list | None = None) -> dict:
    """A minimal OpenAI-compatible chat completion body."""
    message: dict = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}
