"""
Notifier: one interface, three providers selected by NOTIFY_PROVIDER.

    await send(call_id=..., purpose=..., body=..., to=..., audience="owner"|"caller")

Every send writes a `notifications` row and returns
{id, channel, recipient, purpose, status, provider_id, error, ...}.
status is:
  sent     the provider accepted the message (console: logged)
  failed   the provider refused it, errored, or is not configured
  skipped  nothing was sent: no recipient, or the number could not be
           normalized to E.164 (e.g. "555-0123" has no area code)

Providers:
  console   logs the message (default in dev and tests; never leaves the machine)
  twilio    SMS through the Twilio REST API
  whatsapp  WhatsApp Cloud API

DEMO SAFETY: when DEMO_MODE=true (the default), a message meant for the
CALLER is never sent to the number the caller typed (it could belong to a
real stranger). It goes to DEMO_RECIPIENT instead, prefixed with
"[DEMO to {original}]". Owner messages always go to OWNER_ALERT_TO.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

import httpx

from backend import config, db
from backend.notify import _http, console, phones, twilio, whatsapp

log = logging.getLogger("vynexa.notify")

Provider = Callable[..., Awaitable[tuple[str, str | None, str | None]]]

_PROVIDERS: dict[str, Provider] = {
    "console": console.send,
    "twilio": twilio.send,
    "whatsapp": whatsapp.send,
}


def provider_name() -> str:
    return config.env("NOTIFY_PROVIDER", "console").lower()


def demo_mode() -> bool:
    return config.env_bool("DEMO_MODE", default=True)


def owner_recipient() -> str:
    return config.env("OWNER_ALERT_TO")


_REQUIRED = {
    "console": (),
    "twilio": ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_FROM_NUMBER"),
    "whatsapp": ("WHATSAPP_TOKEN", "WHATSAPP_PHONE_NUMBER_ID"),
}


def config_problems() -> list[str]:
    """Human-readable setup problems for the selected provider (empty = OK).
    Logged at startup so a misconfiguration is visible before a real call."""
    name = provider_name()
    if name not in _REQUIRED:
        return [f"Unknown NOTIFY_PROVIDER '{name}' (use console, twilio or whatsapp)."]
    problems = [f"{var} is not set." for var in _REQUIRED[name] if not config.env(var)]
    if name != "console":
        owner = owner_recipient()
        if not owner:
            problems.append("OWNER_ALERT_TO is not set: owner alerts will be skipped.")
        elif phones.to_e164(owner) is None:
            problems.append("OWNER_ALERT_TO is not a valid phone number (use E.164, e.g. +923001234567).")
        if demo_mode() and not config.env("DEMO_RECIPIENT"):
            problems.append("DEMO_MODE is on but DEMO_RECIPIENT is not set: caller confirmations will be skipped.")
    return problems


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """Test hook: route provider HTTP traffic through `transport`."""
    _http.transport = transport


def _route(audience: str, to: str, body: str) -> tuple[str, str, str | None]:
    """Apply demo-mode routing. Returns (recipient, body, skip_reason)."""
    if audience == "caller" and demo_mode():
        original = to or "caller"
        demo_to = config.env("DEMO_RECIPIENT")
        body = f"[DEMO to {original}] {body}"
        if not demo_to:
            return "", body, "DEMO_MODE is on and DEMO_RECIPIENT is not set."
        return demo_to, body, None
    if not to:
        reason = "OWNER_ALERT_TO is not set." if audience == "owner" else "The caller gave no phone number."
        return "", body, reason
    return to, body, None


async def send(
    *,
    call_id: str | None,
    purpose: str,
    body: str,
    to: str,
    audience: str = "owner",
) -> dict[str, Any]:
    """Send one message and record it. Never raises."""
    name = provider_name()
    provider = _PROVIDERS.get(name)
    recipient, body, skip_reason = _route(audience, to, body)
    status, provider_id, error = "failed", None, None
    deliver_to: str | None = None

    if provider is None:
        error = f"Unknown NOTIFY_PROVIDER '{name}' (use console, twilio or whatsapp)."
    elif name == "console":
        # Dev/test: only logged, nothing leaves the machine, so no skipping.
        deliver_to = recipient = phones.to_e164(recipient) or recipient
    elif skip_reason:
        status, error = "skipped", skip_reason
    else:
        e164 = phones.to_e164(recipient)
        if e164 is None:
            status, error = "skipped", f"Could not normalize '{recipient}' to an E.164 phone number."
        else:
            deliver_to = recipient = e164

    if provider is not None and deliver_to is not None:
        try:
            status, provider_id, error = await provider(to=deliver_to, body=body)
        except Exception as e:  # noqa: BLE001 — a send failure must never crash a call
            status, provider_id, error = "failed", None, f"{type(e).__name__}: {e}"

    if status != "sent":
        log.warning("notification %s via %s %s: %s", purpose, name, status, error)
    try:
        return db.insert_notification(
            call_id=call_id,
            channel=name,
            recipient=recipient,
            purpose=purpose,
            body=body,
            status=status,
            provider_id=provider_id,
            error=error,
        )
    except Exception:  # noqa: BLE001
        log.exception("Could not record notification")
        return {"call_id": call_id, "channel": name, "recipient": recipient, "purpose": purpose,
                "body": body, "status": status, "provider_id": provider_id, "error": error}


def mask(recipient: str) -> str:
    """'+12145550100' -> '+1 •••• 0100' (safe to show in a browser)."""
    digits = "".join(ch for ch in (recipient or "") if ch.isdigit())
    if len(digits) < 4:
        return "•••" if recipient else ""
    country = ""
    if recipient.strip().startswith("+") and len(digits) > 10:
        country = "+" + digits[: len(digits) - 10] + " "
    elif recipient.strip().startswith("+"):
        country = "+"
    return f"{country}•••• {digits[-4:]}"


def public_view(row: dict[str, Any]) -> dict[str, Any]:
    """A notification as returned by /api/process: recipient masked, no body."""
    return {
        "id": row.get("id"),
        "created_at": row.get("created_at"),
        "channel": row.get("channel"),
        "recipient": mask(row.get("recipient") or ""),
        "purpose": row.get("purpose"),
        "status": row.get("status"),
        "provider_id": row.get("provider_id"),
        "error": row.get("error"),
    }
