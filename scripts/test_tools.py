"""
Live smoke test (calls the real LLM) — exercises every tool with a sample
input and prints the output. Run from the project root:

    python scripts/test_tools.py

The booking step writes a real booking to the SQLite database and then
deletes it, so this script is idempotent and can be run repeatedly.
The offline test suite lives in tests/ (run `pytest`).
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

# Allow running this script directly: prepend project root to sys.path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config, db  # noqa: E402,F401  (config loads .env)
from backend.tools import (  # noqa: E402
    booking_tool,
    calendar_tool,
    entity_extractor,
    service_area_tool,
    urgency_classifier,
)


SAMPLE_MESSAGE = (
    "Hi I'm John Mitchell, my AC is dead, I'm at 4521 Oak Lane Dallas 75201, "
    "call me at 555-0123."
)

EMERGENCY_MESSAGE = (
    "Baby at home, no AC, it's 100 degrees outside and we can't get the unit "
    "to turn on."
)


def _print(title: str, payload) -> None:
    print(f"\n=== {title} ===")
    print(json.dumps(payload, indent=2, default=str))


async def main() -> int:
    # 1. Entity extraction
    entities = await entity_extractor.extract_entities(SAMPLE_MESSAGE)
    _print("entity_extractor.extract_entities", entities)
    assert entities["name"], "name should be extracted"
    assert "75201" in entities["address"], "address should contain ZIP 75201"

    # 2. Urgency classification (emergency case)
    urgency = await urgency_classifier.classify_urgency(EMERGENCY_MESSAGE)
    _print("urgency_classifier.classify_urgency", urgency)
    assert urgency["level"] in {"high", "emergency"}, (
        f"expected high/emergency, got {urgency['level']}"
    )

    # 3. Service area check
    in_area = service_area_tool.is_in_service_area(entities["address"])
    _print("service_area_tool.is_in_service_area", {"in_area": in_area})
    assert in_area, "75201 should be in service area"

    not_in_area = service_area_tool.is_in_service_area("123 Main St, Houston TX 77001")
    _print(
        "service_area_tool.is_in_service_area (Houston)",
        {"in_area": not_in_area},
    )
    assert not not_in_area, "Houston should NOT be in service area"

    # 4. Calendar availability
    slots = calendar_tool.get_availability(prefer_today=True)
    _print(
        "calendar_tool.get_availability(prefer_today=True)",
        {"count": len(slots), "first_three": slots[:3]},
    )
    assert slots, "expected at least one available slot"

    # 5. Booking — write a booking, then delete it so the script stays idempotent
    target = slots[0]
    booking = booking_tool.create_booking(
        customer=entities,
        slot_id=target["slot_id"],
        problem=entities["problem_description"] or "AC not cooling",
    )
    _print("booking_tool.create_booking", booking)
    assert booking["booking_status"] == "confirmed"
    assert booking["confirmation_id"].startswith("BK-")

    deleted = db.delete_booking(booking["confirmation_id"])
    _print(
        "db.delete_booking (cleanup)",
        {"confirmation_id": booking["confirmation_id"], "deleted": deleted},
    )
    assert deleted

    print("\nAll tool checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
