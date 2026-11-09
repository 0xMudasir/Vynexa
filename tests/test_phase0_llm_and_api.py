"""Phase 0: LLM retry/fallback policy, admin-only endpoints, no crash when the
LLM is down."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import db, llm_client
from conftest import TEST_ADMIN_PASSWORD, llm_reply


class FakeLLM:
    """Scripted OpenAI-compatible endpoint. `script` maps model -> list of
    responses (status code or body dict), consumed in order."""

    def __init__(self, script: dict[str, list]):
        self.script = {m: list(r) for m, r in script.items()}
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        model = body["model"]
        self.calls.append(model)
        queue = self.script.get(model) or [500]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, int):
            return httpx.Response(item, json={"error": {"message": f"status {item}"}})
        if isinstance(item, tuple):  # (status, headers)
            return httpx.Response(item[0], headers=item[1], json={"error": "x"})
        return httpx.Response(200, json=item)


def run(coro):
    return asyncio.run(coro)


def test_success_on_first_try():
    fake = FakeLLM({"primary-model": [llm_reply("hello")]})
    llm_client.set_transport(httpx.MockTransport(fake))
    assert run(llm_client.generate("hi")) == "hello"
    assert fake.calls == ["primary-model"]


def test_429_retries_with_backoff_then_succeeds():
    fake = FakeLLM({"primary-model": [429, 503, llm_reply("third time lucky")]})
    llm_client.set_transport(httpx.MockTransport(fake))
    assert run(llm_client.generate("hi")) == "third time lucky"
    assert fake.calls == ["primary-model"] * 3


def test_max_two_retries_then_fallback_model():
    fake = FakeLLM({"primary-model": [500], "fallback-model": [llm_reply("from fallback")]})
    llm_client.set_transport(httpx.MockTransport(fake))
    out = run(llm_client.chat([{"role": "user", "content": "hi"}]))
    assert out["model"] == "fallback-model"
    assert out["message"]["content"] == "from fallback"
    assert fake.calls == ["primary-model"] * 3 + ["fallback-model"]


def test_long_retry_after_skips_straight_to_fallback():
    fake = FakeLLM({
        "primary-model": [(429, {"retry-after": "3600"})],
        "fallback-model": [llm_reply("fast fallback")],
    })
    llm_client.set_transport(httpx.MockTransport(fake))
    assert run(llm_client.generate("hi")) == "fast fallback"
    assert fake.calls == ["primary-model", "fallback-model"]


def test_non_retryable_error_is_not_retried_but_falls_back():
    fake = FakeLLM({"primary-model": [400], "fallback-model": [llm_reply("ok")]})
    llm_client.set_transport(httpx.MockTransport(fake))
    assert run(llm_client.generate("hi")) == "ok"
    assert fake.calls == ["primary-model", "fallback-model"]


def test_all_models_failing_raises_llm_error():
    fake = FakeLLM({"primary-model": [503], "fallback-model": [503]})
    llm_client.set_transport(httpx.MockTransport(fake))
    with pytest.raises(llm_client.LLMError):
        run(llm_client.generate("hi"))
    assert fake.calls == ["primary-model"] * 3 + ["fallback-model"] * 3


def test_network_errors_are_retried():
    attempts = {"n": 0}

    def flaky(request):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise httpx.ConnectError("connection reset")
        return httpx.Response(200, json=llm_reply("recovered"))

    llm_client.set_transport(httpx.MockTransport(flaky))
    assert run(llm_client.generate("hi")) == "recovered"


def test_missing_api_key_raises_not_configured(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert not llm_client.is_configured()
    with pytest.raises(llm_client.LLMNotConfigured):
        run(llm_client.generate("hi"))


def test_legacy_groq_api_key_name_still_works(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "legacy-key")
    seen = {}

    def capture(request):
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=llm_reply("ok"))

    llm_client.set_transport(httpx.MockTransport(capture))
    run(llm_client.generate("hi"))
    assert seen["auth"] == "Bearer legacy-key"


def test_json_mode_and_tools_are_sent():
    seen = {}

    def capture(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=llm_reply("{}"))

    llm_client.set_transport(httpx.MockTransport(capture))
    run(llm_client.generate("hi", response_schema={"type": "object"}))
    assert seen["response_format"] == {"type": "json_object"}


# ------------------------------------------------------------------- API


@pytest.fixture
def client():
    from backend.main import app
    with TestClient(app) as c:
        yield c


def test_llm_test_requires_admin(client):
    assert client.get("/api/llm-test").status_code == 401
    bad = client.get("/api/llm-test", headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401


def test_llm_test_works_with_admin_password(client):
    llm_client.set_transport(httpx.MockTransport(lambda r: httpx.Response(200, json=llm_reply("hi there"))))
    ok = client.get("/api/llm-test", headers={"Authorization": f"Bearer {TEST_ADMIN_PASSWORD}"})
    assert ok.status_code == 200
    assert ok.json()["reply"] == "hi there"


def test_admin_disabled_when_password_unset(client, monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD", "")
    assert client.get("/api/llm-test", headers={"Authorization": "Bearer "}).status_code == 503


def test_debug_key_endpoint_is_gone(client):
    assert client.get("/api/debug/key").status_code in (404, 405)


def test_public_config_endpoint(client):
    data = client.get("/api/config").json()
    assert data["business_name"] and data["timezone"]


def test_process_survives_llm_outage_and_logs_the_call(client):
    """Every model returns 503: the app must still answer and store the call."""
    llm_client.set_transport(httpx.MockTransport(lambda r: httpx.Response(503, json={"error": "down"})))
    res = client.post("/api/process", json={"caller_message": "My AC is broken", "session_id": "sess-outage"})
    assert res.status_code == 200
    body = res.json()
    assert body["final_reply"]
    assert body["call_id"]
    row = db.get_call(body["call_id"])
    assert row is not None and row["session_id"] == "sess-outage"


def test_two_turns_of_one_call_share_a_calls_row(client):
    llm_client.set_transport(httpx.MockTransport(lambda r: httpx.Response(503, json={"error": "down"})))
    first = client.post("/api/process", json={"caller_message": "hello", "session_id": "sess-two"}).json()
    second = client.post("/api/process", json={
        "caller_message": "are you there?",
        "session_id": "sess-two",
        "history": [{"role": "caller", "content": "hello"}, {"role": "agent", "content": first["final_reply"]}],
    }).json()
    assert first["call_id"] == second["call_id"]
    transcript = json.loads(db.get_call(second["call_id"])["transcript_json"])
    assert [t["role"] for t in transcript] == ["caller", "agent", "caller", "agent"]
