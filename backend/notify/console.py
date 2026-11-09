"""Console provider: prints the message to the server log. Always 'sent'.
The default in development and tests; nothing leaves the machine."""

from __future__ import annotations

import logging

log = logging.getLogger("vynexa.notify.console")


async def send(*, to: str, body: str) -> tuple[str, str | None, str | None]:
    log.info("[console notification] to=%s | %s", to or "(not set)", body)
    return "sent", None, None
