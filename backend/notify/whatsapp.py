"""
WhatsApp Cloud API provider.

POST https://graph.facebook.com/{version}/{WHATSAPP_PHONE_NUMBER_ID}/messages
Env: WHATSAPP_TOKEN, WHATSAPP_PHONE_NUMBER_ID, optional WHATSAPP_API_VERSION.

"sent" means Meta accepted the message (HTTP 200 with a message id).
Free-form text is only delivered inside the 24-hour window after the
recipient last messaged the business number; outside it Meta may accept the
request but not deliver it (the failure arrives later by webhook, which this
app does not receive). For the demo, message the business number from your
phone first.
"""

from __future__ import annotations

import httpx

from backend import config
from backend.notify import _http

DEFAULT_API_VERSION = "v23.0"
API = "https://graph.facebook.com/{version}/{phone_id}/messages"


def _version() -> str:
    v = config.env("WHATSAPP_API_VERSION", DEFAULT_API_VERSION)
    return v if v.startswith("v") else f"v{v}"


async def send(*, to: str, body: str) -> tuple[str, str | None, str | None]:
    token = config.env("WHATSAPP_TOKEN")
    phone_id = config.env("WHATSAPP_PHONE_NUMBER_ID")
    missing = [name for name, value in (
        ("WHATSAPP_TOKEN", token), ("WHATSAPP_PHONE_NUMBER_ID", phone_id),
    ) if not value]
    if missing:
        return "failed", None, f"WhatsApp is not configured: set {', '.join(missing)}."

    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to.lstrip("+"),
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }
    try:
        async with _http.client() as c:
            resp = await c.post(
                API.format(version=_version(), phone_id=phone_id),
                headers={"Authorization": f"Bearer {token}"},
                json=payload,
            )
    except httpx.HTTPError as e:
        return "failed", None, f"WhatsApp request failed: {type(e).__name__}: {e}"

    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code == 200 and data.get("messages"):
        return "sent", data["messages"][0].get("id"), None
    err = data.get("error") or {}
    code = err.get("code")
    message = err.get("message") or resp.text[:200]
    return "failed", None, f"WhatsApp HTTP {resp.status_code}" + (f" (code {code})" if code else "") + f": {message}"
