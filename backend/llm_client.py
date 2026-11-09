"""
LLM client: async wrapper around any OpenAI-compatible Chat Completions API
(Groq by default). Configured only through env vars:

  LLM_API_KEY         required
  LLM_BASE_URL        default https://api.groq.com/openai/v1
  LLM_MODEL           primary model           (default openai/gpt-oss-120b)
  LLM_FALLBACK_MODEL  used when primary fails (default openai/gpt-oss-20b)
  LLM_FAST_MODEL      internal steps: entity extraction, urgency, knowledge
                      answer, booking tool loop (default qwen/qwen3.8-27b).
                      The primary model writes the caller-facing reply and
                      decides intent.

Failure policy (per turn, never crashes the app):
  1. HTTP 429 / 5xx / network error -> retry the same model with backoff,
     at most MAX_RETRIES times. A Retry-After longer than MAX_RETRY_WAIT_S
     (e.g. a daily-quota 429) skips the retries: a caller is waiting.
  2. Still failing (or any other error) -> switch to the next model.
  3. Every model failed -> raise LLMError. The orchestrator turns that into
     a safe reply instead of a crash.

Exposes:
  - chat(messages, ...)     -> {"message": {...}, "model": "..."}
  - generate(prompt, ...)   -> str  (convenience wrapper over chat)
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
from typing import Any

import httpx

from backend import config

log = logging.getLogger("vynexa.llm")

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
# Groq retired the Llama 3.x models the project originally used; these were
# verified (Nov 2026) for JSON mode, tool calling and reply generation.
DEFAULT_MODEL = "openai/gpt-oss-120b"
DEFAULT_FALLBACK_MODEL = "openai/gpt-oss-20b"
# Internal steps (extraction, urgency, knowledge, booking tool loop). Fast,
# and on Groq it has its own rate-limit pool, so a call doesn't exhaust the
# primary model's tokens-per-minute before the caller-facing reply.
DEFAULT_FAST_MODEL = "qwen/qwen3.8-27b"

MAX_RETRIES = 2
BACKOFF_BASE_S = 0.5
MAX_RETRY_WAIT_S = 4.0
REQUEST_TIMEOUT = httpx.Timeout(30.0, connect=10.0)

# Indirection points for tests: inject an httpx.MockTransport and a no-op sleep.
_transport: httpx.AsyncBaseTransport | None = None
_sleep = asyncio.sleep


class LLMError(RuntimeError):
    """The LLM could not produce a response (all models failed)."""


class LLMNotConfigured(LLMError):
    """LLM_API_KEY is missing."""


class _HTTPStatus(Exception):
    def __init__(self, status: int, body: str, retry_after: float | None) -> None:
        super().__init__(f"HTTP {status}: {body[:300]}")
        self.status = status
        self.retry_after = retry_after


# --------------------------------------------------------------------- config


def primary_model() -> str:
    return config.env("LLM_MODEL", DEFAULT_MODEL)


def fallback_model() -> str:
    return config.env("LLM_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL)


def fast_model() -> str:
    return config.env("LLM_FAST_MODEL", DEFAULT_FAST_MODEL)


def is_configured() -> bool:
    return bool(config.llm_api_key())


def _model_chain(model: str | None) -> list[str]:
    """Models to try in order, de-duplicated. With no explicit model this is
    [primary, fallback]; with one (e.g. the fast model) the others follow it."""
    chain: list[str] = []
    for m in (model or primary_model(), fallback_model(), primary_model()):
        if m and m not in chain:
            chain.append(m)
    return chain


# ----------------------------------------------------------------- transport

_http: httpx.AsyncClient | None = None
_http_loop: asyncio.AbstractEventLoop | None = None


def _client() -> httpx.AsyncClient:
    """One pooled client per event loop (keeps TLS connections warm)."""
    global _http, _http_loop
    loop = asyncio.get_running_loop()
    if _http is None or _http.is_closed or _http_loop is not loop:
        _http = httpx.AsyncClient(timeout=REQUEST_TIMEOUT, transport=_transport)
        _http_loop = loop
    return _http


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Test hook: route all LLM traffic through `transport`."""
    global _transport, _http
    _transport = transport
    _http = None


def _retry_after_seconds(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        return None


async def _post_once(model: str, payload: dict[str, Any]) -> dict[str, Any]:
    api_key = config.llm_api_key()
    if not api_key:
        raise LLMNotConfigured(
            "LLM_API_KEY is not set. Add it to your .env file (see .env.example)."
        )
    base_url = config.env("LLM_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    resp = await _client().post(
        f"{base_url}/chat/completions",
        headers={"Authorization": f"Bearer {api_key}"},
        json={**payload, "model": model},
    )
    if resp.status_code >= 400:
        raise _HTTPStatus(resp.status_code, resp.text, _retry_after_seconds(resp))
    return resp.json()


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, _HTTPStatus):
        return exc.status == 429 or 500 <= exc.status < 600
    return isinstance(exc, httpx.TransportError)  # timeouts, connection resets


async def _call_model(model: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Call one model, retrying transient failures with exponential backoff."""
    for attempt in range(MAX_RETRIES + 1):
        try:
            return await _post_once(model, payload)
        except LLMNotConfigured:
            raise
        except Exception as exc:  # noqa: BLE001
            if not _is_retryable(exc) or attempt == MAX_RETRIES:
                raise
            wait = getattr(exc, "retry_after", None)
            if wait is None:
                wait = BACKOFF_BASE_S * (2 ** attempt) + random.uniform(0, 0.1)
            if wait > MAX_RETRY_WAIT_S:
                raise  # long quota wait: give up on this model now
            log.warning("LLM %s attempt %d failed (%s); retrying in %.2fs",
                        model, attempt + 1, exc, wait)
            await _sleep(wait)
    raise AssertionError("unreachable")


# ------------------------------------------------------------------------ API


async def chat(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | None = None,
    json_mode: bool = False,
    max_tokens: int = 1024,
    temperature: float = 0.7,
    model: str | None = None,
) -> dict[str, Any]:
    """One chat completion. Returns {"message": <assistant message dict>,
    "model": <model that answered>}. Raises LLMError when every model fails."""
    payload: dict[str, Any] = {
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"
    if json_mode:
        payload["response_format"] = {"type": "json_object"}

    chain = _model_chain(model)
    errors: list[str] = []
    for i, m in enumerate(chain):
        try:
            data = await _call_model(m, payload)
            message = data["choices"][0]["message"]
            return {"message": message, "model": m}
        except LLMNotConfigured:
            raise
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{m}: {exc}")
            if i < len(chain) - 1:
                log.warning("LLM %s failed (%s); switching to %s", m, exc, chain[i + 1])
    raise LLMError("All LLM models failed. " + " | ".join(errors))


async def generate(
    prompt: str,
    system: str | None = None,
    response_schema: dict[str, Any] | None = None,
    max_output_tokens: int = 1024,
    temperature: float = 0.7,
    model: str | None = None,
) -> str:
    """Generate text. With response_schema, asks for a JSON object (the schema
    is given to the model as guidance in the system prompt)."""
    sys_text = system or ""
    if response_schema is not None:
        schema_hint = (
            "Respond with a single JSON object that conforms to this schema. "
            "Output JSON only, no prose, no markdown fences.\n"
            f"Schema: {json.dumps(response_schema)}"
        )
        sys_text = f"{sys_text}\n\n{schema_hint}".strip()

    messages: list[dict[str, Any]] = []
    if sys_text:
        messages.append({"role": "system", "content": sys_text})
    messages.append({"role": "user", "content": prompt})

    result = await chat(
        messages,
        json_mode=response_schema is not None,
        max_tokens=max_output_tokens,
        temperature=temperature,
        model=model,
    )
    return (result["message"].get("content") or "").strip()
