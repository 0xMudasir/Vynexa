"""
Send one test message through the configured provider (NOTIFY_PROVIDER), to
check that alerts reach your phone before a demo. Run from the project root:

    python scripts/send_test_notification.py            # to OWNER_ALERT_TO
    python scripts/send_test_notification.py --demo     # to DEMO_RECIPIENT

It prints any setup problems first, then the result (sent / failed /
skipped, with the provider's error message if any). The message is recorded
in the notifications table like any other.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config, notify  # noqa: E402


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="  %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true", help="send to DEMO_RECIPIENT (as a caller message)")
    args = parser.parse_args()

    provider = notify.provider_name()
    print(f"Provider: {provider} | demo mode: {notify.demo_mode()}")
    for problem in notify.config_problems():
        print(f"  setup problem: {problem}")

    business = config.business()["business_name"]
    if args.demo:
        result = asyncio.run(notify.send(
            call_id=None, purpose="test", audience="caller", to="(test caller)",
            body=f"{business}: test confirmation from Vynexa. If you can read this, caller messages work.",
        ))
    else:
        result = asyncio.run(notify.send(
            call_id=None, purpose="test", audience="owner", to=notify.owner_recipient(),
            body=f"{business}: test alert from Vynexa. If you can read this, owner alerts work.",
        ))

    print(f"Result: {result['status']} -> {notify.mask(result.get('recipient') or '') or '(no recipient)'}")
    if result.get("provider_id"):
        print(f"  provider id: {result['provider_id']}")
    if result.get("error"):
        print(f"  error: {result['error']}")
    if provider == "console":
        print("  (console provider: the message was only printed to the log. "
              "Set NOTIFY_PROVIDER=twilio or whatsapp to reach a phone.)")
    return 0 if result["status"] == "sent" else 1


if __name__ == "__main__":
    sys.exit(main())
