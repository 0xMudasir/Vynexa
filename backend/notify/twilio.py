"""
Twilio SMS provider (REST API, no SDK).

Env: TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER
(TWILIO_FROM_NUMBER may also be a Messaging Service SID starting with "MG").

"sent" means Twilio accepted the message (HTTP 201). Trial accounts can only
text verified numbers; Twilio rejects others with error 21608, which is
recorded as status "failed" with Twilio's message.
"""

from __future__ import annotations

import httpx

from backend import config
from backend.notify import _http

API = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"


async def send(*, to: str, body: str) -> tuple[str, str | None, str | None]:
    sid = config.env("TWILIO_ACCOUNT_SID")
    token = config.env("TWILIO_AUTH_TOKEN")
    sender = config.env("TWILIO_FROM_NUMBER")
    missing = [name for name, value in (
        ("TWILIO_ACCOUNT_SID", sid), ("TWILIO_AUTH_TOKEN", token), ("TWILIO_FROM_NUMBER", sender),
    ) if not value]
    if missing:
        return "failed", None, f"Twilio is not configured: set {', '.join(missing)}."

    data = {"To": to, "Body": body}
    if sender.startswith("MG"):
        data["MessagingServiceSid"] = sender
    else:
        data["From"] = sender

    try:
        async with _http.client() as c:
            resp = await c.post(API.format(sid=sid), auth=(sid, token), data=data)
    except httpx.HTTPError as e:
        return "failed", None, f"Twilio request failed: {type(e).__name__}: {e}"

    try:
        payload = resp.json()
    except ValueError:
        payload = {}
    if resp.status_code in (200, 201):
        return "sent", payload.get("sid"), None
    code = payload.get("code")
    message = payload.get("message") or resp.text[:200]
    return "failed", None, f"Twilio HTTP {resp.status_code}" + (f" (code {code})" if code else "") + f": {message}"
