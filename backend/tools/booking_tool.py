"""
Booking tool.

create_booking(customer, slot_id, problem, prefer_today=False, is_emergency=False) -> dict

Writes a confirmed booking to SQLite. The UNIQUE(technician, slot_start)
constraint is the double-booking guard: if the requested slot was taken in
the meantime (e.g. two calls at once), or is not bookable for this caller
(already started, or an emergency-only buffer slot for a routine call), the
tool moves on to the next open slot. If none is left it returns
booking_status "no_slots_available".
"""

from __future__ import annotations

from backend import db
from backend.tools import calendar_tool

# How many slots to try after conflicts before giving up.
MAX_SLOT_ATTEMPTS = 10


def create_booking(
    customer: dict,
    slot_id: str,
    problem: str,
    prefer_today: bool = False,
    is_emergency: bool = False,
) -> dict:
    open_slots = calendar_tool.get_availability(prefer_today=prefer_today, emergency=is_emergency)
    requested = next((s for s in open_slots if s["slot_id"] == slot_id), None)
    candidates = ([requested] if requested else []) + [s for s in open_slots if s is not requested]

    for slot in candidates[:MAX_SLOT_ATTEMPTS]:
        try:
            row = db.insert_booking(
                technician=slot["technician"],
                slot_start=db.to_utc_iso(db.parse_iso(slot["start_time"])),
                slot_end=db.to_utc_iso(db.parse_iso(slot["end_time"])),
                is_emergency=is_emergency,
                customer_name=customer.get("name", ""),
                phone=customer.get("phone", ""),
                address=customer.get("address", ""),
                problem=problem,
            )
        except db.SlotTaken:
            continue
        result = {
            "booking_status": "confirmed",
            "confirmation_id": row["id"],
            "slot": {**slot, "available": False},
            "customer": customer,
            "problem": problem,
            "is_emergency": is_emergency,
        }
        if slot["slot_id"] != slot_id:
            result["requested_slot_id"] = slot_id
            result["note"] = "Requested slot was not available; booked the next open slot."
        return result

    return {
        "booking_status": "no_slots_available",
        "error": None,
        "confirmation_id": None,
        "slot": None,
        "customer": customer,
    }
