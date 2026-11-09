"""
In-memory sliding-window rate limiting, per client IP.

  - POST /api/process: RATE_LIMIT_PER_MINUTE requests per IP (default 20,
    0 disables). Protects the LLM quota on a public URL.
  - Admin endpoints: at most 10 WRONG passwords per IP per minute, so the
    admin password can't be brute-forced.

The app runs as a single process (SQLite + one uvicorn worker), so an
in-memory limiter is exact. See client_ip() for how the caller's address
is found behind a hosting proxy.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque

from fastapi import HTTPException, Request

from backend import config

WINDOW_S = 60.0
ADMIN_FAILURES_PER_MINUTE = 10
_MAX_KEYS = 10_000

_now = time.monotonic  # test hook


class SlidingWindow:
    def __init__(self, window_s: float = WINDOW_S) -> None:
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] >= self.window_s:
            q.popleft()
        return q

    def retry_after(self, key: str, limit: int) -> float | None:
        """Seconds until `key` may act again, or None if it is under `limit`."""
        now = _now()
        with self._lock:
            q = self._prune(key, now)
            if len(q) < limit:
                return None
            return max(0.0, self.window_s - (now - q[0]))

    def hit(self, key: str) -> None:
        now = _now()
        with self._lock:
            if len(self._hits) > _MAX_KEYS:  # drop idle keys
                for k in [k for k, q in self._hits.items() if not q or now - q[-1] >= self.window_s]:
                    del self._hits[k]
            self._prune(key, now).append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


process_window = SlidingWindow()
admin_failures = SlidingWindow()


def client_ip(request: Request) -> str:
    """The caller's IP. Behind a hosting proxy (Railway, Render, Fly) the
    proxy APPENDS the address it saw to X-Forwarded-For, so we read the
    entry TRUSTED_PROXY_HOPS from the right (default 1). Left-most entries
    are client-supplied and could be faked to dodge the limit. Set
    TRUSTED_PROXY_HOPS=0 when the app is exposed directly, with no proxy."""
    try:
        hops = int(config.env("TRUSTED_PROXY_HOPS", "1"))
    except ValueError:
        hops = 1
    forwarded = request.headers.get("x-forwarded-for", "")
    if hops > 0 and forwarded:
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops]
    return request.client.host if request.client else "unknown"


def process_limit() -> int:
    try:
        return int(config.env("RATE_LIMIT_PER_MINUTE", "20"))
    except ValueError:
        return 20


def _too_many(wait: float, message: str) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=message,
        headers={"Retry-After": str(max(1, math.ceil(wait)))},
    )


def limit_process(request: Request) -> None:
    """FastAPI dependency for POST /api/process."""
    limit = process_limit()
    if limit <= 0:
        return
    key = client_ip(request)
    wait = process_window.retry_after(key, limit)
    if wait is not None:
        raise _too_many(wait, f"Too many requests: limit is {limit} per minute. Try again shortly.")
    process_window.hit(key)


def check_admin_lockout(request: Request) -> None:
    wait = admin_failures.retry_after(client_ip(request), ADMIN_FAILURES_PER_MINUTE)
    if wait is not None:
        raise _too_many(wait, "Too many wrong passwords. Try again in a minute.")


def record_admin_failure(request: Request) -> None:
    admin_failures.hit(client_ip(request))
