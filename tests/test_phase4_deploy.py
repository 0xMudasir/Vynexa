"""Phase 4: health check, rate limiting, locked-down debug endpoints, image hygiene."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import db, llm_client, ratelimit
from conftest import TEST_ADMIN_PASSWORD

ROOT = Path(__file__).resolve().parent.parent
AUTH = {"Authorization": f"Bearer {TEST_ADMIN_PASSWORD}"}


@pytest.fixture
def app():
    from backend.main import app as fastapi_app
    return fastapi_app


@pytest.fixture
def client(app):
    with TestClient(app) as c:
        yield c


@pytest.fixture
def llm_down():
    llm_client.set_transport(httpx.MockTransport(lambda r: httpx.Response(503)))


# --------------------------------------------------------------------- health


def test_health_reports_status_without_secrets(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "gsk_super_secret_value_123")
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True and body["db"] is True
    assert body["llm_configured"] is True
    assert body["notify_provider"] == "console"
    assert "gsk_" not in res.text and "secret" not in res.text


def test_health_is_503_when_the_database_is_down(client, monkeypatch):
    monkeypatch.setattr(db, "ping", lambda: False)
    res = client.get("/api/health")
    assert res.status_code == 503
    assert res.json()["ok"] is False


def test_health_shows_unconfigured_llm(client, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    assert client.get("/api/health").json()["llm_configured"] is False


# ----------------------------------------------------------------- rate limit


def call(client, headers=None):
    return client.post("/api/process", json={"caller_message": "hello"}, headers=headers or {})


def test_process_is_limited_per_ip(app, monkeypatch, llm_down):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "3")
    with TestClient(app, client=("203.0.113.5", 5000)) as a, TestClient(app, client=("203.0.113.9", 5000)) as b:
        monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
        assert [call(a).status_code for _ in range(3)] == [200, 200, 200]
        blocked = call(a)
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) >= 1
        assert "per minute" in blocked.json()["detail"]
        assert call(b).status_code == 200  # another caller is unaffected


def test_limit_resets_after_a_minute(app, monkeypatch, llm_down):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("TRUSTED_PROXY_HOPS", "0")
    now = [1000.0]
    monkeypatch.setattr(ratelimit, "_now", lambda: now[0])
    with TestClient(app) as c:
        assert [call(c).status_code for _ in range(3)] == [200, 200, 429]
        now[0] += 61
        assert call(c).status_code == 200


def test_zero_disables_the_limit(client, monkeypatch, llm_down):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "0")
    assert all(call(client).status_code == 200 for _ in range(25))


def test_default_limit_is_20_per_minute(client, llm_down):
    codes = [call(client).status_code for _ in range(21)]
    assert codes.count(200) == 20 and codes[-1] == 429


def test_real_ip_comes_from_the_proxy_not_the_client(app, monkeypatch, llm_down):
    """Behind a hosting proxy, the right-most X-Forwarded-For entry is the one
    the proxy added. A caller can't dodge the limit by faking the left part."""
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    with TestClient(app, client=("10.0.0.1", 5000)) as proxy:  # the platform's proxy
        for fake in ("1.1.1.1", "2.2.2.2", "3.3.3.3"):
            res = call(proxy, headers={"X-Forwarded-For": f"{fake}, 198.51.100.7"})
        assert res.status_code == 429  # same real caller, three different fakes
        other = call(proxy, headers={"X-Forwarded-For": "198.51.100.8"})
        assert other.status_code == 200


def test_admin_password_guessing_is_locked_out(client):
    for _ in range(ratelimit.ADMIN_FAILURES_PER_MINUTE):
        assert client.get("/api/admin/stats", headers={"Authorization": "Bearer guess"}).status_code == 401
    assert client.get("/api/admin/stats", headers={"Authorization": "Bearer guess"}).status_code == 429
    # Even the right password waits out the lockout window.
    assert client.get("/api/admin/stats", headers=AUTH).status_code == 429


def test_correct_password_is_not_counted_as_a_failure(client):
    for _ in range(ratelimit.ADMIN_FAILURES_PER_MINUTE + 5):
        assert client.get("/api/admin/stats", headers=AUTH).status_code == 200


# ------------------------------------------------------- locked-down endpoints


@pytest.mark.parametrize("path, body", [
    ("/api/agents/triage", {"caller_message": "hi"}),
    ("/api/agents/knowledge", {"question": "fee?"}),
    ("/api/agents/booking", {"triage_output": {"urgency": "low", "entities": {}}}),
])
def test_debug_agent_endpoints_are_admin_only(client, path, body):
    assert client.post(path, json=body).status_code == 401


def test_public_endpoints_stay_public(client):
    for path in ("/", "/api/health", "/api/config", "/api/sample-inputs"):
        assert client.get(path).status_code == 200, path


# ------------------------------------------------------------- image hygiene


def test_dockerfile_follows_the_brief():
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "\nFROM python:3.12-slim\n" in text
    assert "uvicorn" in text and "useradd" in text and "setpriv" in text
    assert "DATABASE_PATH=/data/vynexa.db" in text
    assert "COPY . " not in text  # explicit copies only: no .env, no venv


def test_dockerignore_keeps_secrets_and_state_out():
    lines = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", "data/", "venv/", "*.db"):
        assert entry in lines


def test_entrypoint_drops_root():
    text = (ROOT / "docker-entrypoint.sh").read_text(encoding="utf-8")
    assert "setpriv --reuid=vynexa" in text and "\r" not in text


@pytest.mark.parametrize("name", ["render.yaml", "fly.toml", "railway.json"])
def test_platform_configs_check_health_and_keep_one_instance(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert "/api/health" in text
    if name != "railway.json":
        assert "/data" in text
