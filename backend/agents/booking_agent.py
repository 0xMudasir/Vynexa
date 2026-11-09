"""
BOOKING AGENT — Design pattern: Tool Use / Function Calling
This agent does NOT reason freely. It executes a fixed sequence of
tool calls using the OpenAI-compatible function-calling API:
  1. service_area_tool.is_in_service_area(address)
  2. calendar_tool.get_availability(prefer_today=urgency in {high, emergency})
  3. booking_tool.create_booking(...)   (writes the booking to SQLite)
The LLM chooses among registered tools; it cannot freelance.

Implementation notes:
- Uses llm_client.chat(), so it inherits the client's retry and
  model-fallback policy.
- Double booking is prevented by the UNIQUE(technician, slot_start)
  constraint in SQLite; on a conflict create_booking moves on to the next
  free slot, or reports no_slots_available.
- We cap at 6 LLM turns to prevent runaway loops.
"""

from __future__ import annotations

import json
import time
from typing import Any

from backend import config, llm_client
from backend.tools import booking_tool, calendar_tool, service_area_tool


MAX_LLM_TURNS = 6


# ---------------------------------------------------------------- tool schemas

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "is_in_service_area",
            "description": (
                "Check whether a street address is inside the company's "
                "service area. Returns {in_area: bool}."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "address": {
                        "type": "string",
                        "description": "Customer street address including ZIP if known.",
                    }
                },
                "required": ["address"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_availability",
            "description": (
                "Return the list of currently available appointment slots. "
                "Set prefer_today=true for high-urgency / emergency calls."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "prefer_today": {
                        "type": "boolean",
                        "description": "Whether to surface today's slots first.",
                    }
                },
                "required": ["prefer_today"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_booking",
            "description": (
                "Create a confirmed booking for the customer at the chosen "
                "slot_id. If that slot was just taken, the next free slot is "
                "booked instead (or no_slots_available is returned)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "slot_id": {"type": "string"},
                    "customer_name": {"type": "string"},
                    "customer_phone": {"type": "string"},
                    "customer_address": {"type": "string"},
                    "problem": {"type": "string"},
                },
                "required": [
                    "slot_id",
                    "customer_name",
                    "customer_phone",
                    "customer_address",
                    "problem",
                ],
            },
        },
    },
]


# ------------------------------------------------------------ tool dispatchers


def _t_is_in_service_area(args: dict, ctx: dict) -> dict:
    in_area = service_area_tool.is_in_service_area(args.get("address", ""))
    return {"in_area": bool(in_area)}


# The model only needs the first few options; a week of slots for every
# technician would bloat the prompt.
MAX_SLOTS_SHOWN = 6


def _t_get_availability(args: dict, ctx: dict) -> dict:
    prefer_today = bool(args.get("prefer_today", False))
    slots = calendar_tool.get_availability(prefer_today=prefer_today, emergency=ctx["emergency"])
    shown = [
        {"slot_id": s["slot_id"], "label": s["label"], "technician": s["technician"]}
        for s in slots[:MAX_SLOTS_SHOWN]
    ]
    return {"slots": shown, "count": len(slots)}


def _t_create_booking(args: dict, ctx: dict) -> dict:
    customer = {
        "name": args.get("customer_name", ""),
        "phone": args.get("customer_phone", ""),
        "address": args.get("customer_address", ""),
    }
    # Never book outside the service area, whatever the model decided.
    if not service_area_tool.is_in_service_area(customer["address"]):
        return {"booking_status": "failed", "error": "Address is outside the service area."}
    return booking_tool.create_booking(
        customer=customer,
        slot_id=args.get("slot_id", ""),
        problem=args.get("problem", ""),
        prefer_today=ctx["urgent"],
        is_emergency=ctx["emergency"],
    )


TOOL_DISPATCH = {
    "is_in_service_area": _t_is_in_service_area,
    "get_availability": _t_get_availability,
    "create_booking": _t_create_booking,
}


# ---------------------------------------------------------------------- agent


SYSTEM_PROMPT = """You are the Booking agent for {business_name}.
You take a structured triage output and you BOOK an appointment by calling
the available tools in the right order. You cannot reply with prose until
the booking is resolved.

Required sequence:
  1. Call is_in_service_area with the customer's address.
     - If in_area is false, STOP and respond with exactly:
       OUT_OF_AREA
  2. Call get_availability. Pass prefer_today=true if the triage urgency
     is "emergency" or "high"; otherwise prefer_today=false.
     - If count is 0, STOP and respond with exactly:
       NO_SLOTS_AVAILABLE
  3. Pick the FIRST slot returned by get_availability (it is already
     sorted by chronology and today-first when prefer_today is true).
     Call create_booking with that slot_id and the customer's name, phone,
     address, and problem.
  4. After create_booking returns booking_status="confirmed", respond
     with exactly:
       CONFIRMED <confirmation_id>
     If it returns booking_status="no_slots_available", respond with exactly:
       NO_SLOTS_AVAILABLE

Rules:
- Always call tools, one per turn. Do not skip ahead.
- Use ONLY the values present in the triage output for name/phone/address/problem.
- Do not invent slot_ids or customer details.
- After STOP / CONFIRMED, do not call any more tools."""




def _status_from_tools(log: list[dict[str, Any]]) -> tuple[str | None, dict[str, Any] | None]:
    """What really happened, read from the tool results (not from the
    model's closing words). Returns (status, booking) or (None, None) when
    the tool calls never reached a conclusion."""
    for call in log:
        out = call.get("output") or {}
        if call.get("tool") == "create_booking" and out.get("booking_status") == "confirmed":
            return "confirmed", out
    for call in reversed(log):
        out = call.get("output") or {}
        tool = call.get("tool")
        if tool == "is_in_service_area" and out.get("in_area") is False:
            return "out_of_area", None
        if tool == "create_booking" and out.get("booking_status") == "no_slots_available":
            return "no_slots_available", None
        if tool == "get_availability" and out.get("count") == 0:
            return "no_slots_available", None
    return None, None


class BookingAgent:
    """Tool-Use agent. One run per triage output."""

    async def run(self, triage_output: dict) -> dict[str, Any]:
        t0 = time.perf_counter()
        urgency = str(triage_output.get("urgency", "medium")).lower()
        entities = triage_output.get("entities") or {}
        ctx = {"urgent": urgency in {"high", "emergency"}, "emergency": urgency == "emergency"}

        user_msg = (
            "Triage output:\n"
            f"{json.dumps({'urgency': urgency, 'entities': entities}, indent=2)}\n\n"
            "Please book the appointment by calling the tools in order."
        )
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": SYSTEM_PROMPT.format(business_name=config.business()["business_name"]),
            },
            {"role": "user", "content": user_msg},
        ]
        tool_calls_log: list[dict[str, Any]] = []
        final_text = ""

        try:
            final_text = await self._tool_loop(messages, ctx, tool_calls_log)
        except llm_client.LLMError:
            # If the booking was already written before the LLM failed, the
            # caller IS booked; report it. Otherwise let the orchestrator see
            # the failure (outcome needs_human).
            if _status_from_tools(tool_calls_log)[0] != "confirmed":
                raise

        status, booking = _status_from_tools(tool_calls_log)
        if status is None:
            # The model stopped without a conclusive tool result. Finish the
            # fixed sequence in code so the outcome rests on real data.
            status, booking = self._finish_in_code(entities, ctx, tool_calls_log)

        return {
            "booking_status": status,
            "confirmation_id": (booking or {}).get("confirmation_id"),
            "slot": (booking or {}).get("slot"),
            "tool_calls": tool_calls_log,
            "agent_message": final_text,
            "_elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    async def _tool_loop(
        self,
        messages: list[dict[str, Any]],
        ctx: dict[str, Any],
        log: list[dict[str, Any]],
    ) -> str:
        # Prefer the fast model: it handles this fixed, tightly-prompted tool
        # sequence reliably and quickly. llm_client.chat() falls back to the
        # other models if it fails.
        model = llm_client.fast_model()

        for _turn in range(MAX_LLM_TURNS):
            resp = await llm_client.chat(
                messages,
                tools=TOOL_SCHEMAS,
                tool_choice="auto",
                temperature=0.0,
                max_tokens=512,
                model=model,
            )
            model = resp["model"]  # stay on whichever model answered
            msg = resp["message"]
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                return (msg.get("content") or "").strip()

            # Echo the assistant's tool_calls back so the model can read the
            # tool results on the next turn.
            messages.append(
                {
                    "role": "assistant",
                    "content": msg.get("content") or "",
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["function"]["name"],
                                "arguments": tc["function"].get("arguments") or "{}",
                            },
                        }
                        for tc in tool_calls
                    ],
                }
            )
            for tc in tool_calls:
                name = tc["function"]["name"]
                try:
                    args = json.loads(tc["function"].get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                output = self._dispatch(name, args, ctx)
                log.append({"tool": name, "input": args, "output": output})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "name": name,
                        "content": json.dumps(output, default=str),
                    }
                )
            if _status_from_tools(log)[0] is not None:
                # Conclusive tool result: no need to wait for the model's
                # closing message (saves a full LLM round trip).
                return ""
        return ""

    @staticmethod
    def _dispatch(name: str, args: dict, ctx: dict) -> Any:
        fn = TOOL_DISPATCH.get(name)
        if fn is None:
            return {"error": f"Unknown tool: {name}"}
        try:
            return fn(args, ctx)
        except Exception as e:  # noqa: BLE001
            return {"error": f"{name} raised: {e}"}

    def _finish_in_code(
        self,
        entities: dict[str, Any],
        ctx: dict[str, Any],
        log: list[dict[str, Any]],
    ) -> tuple[str, dict[str, Any] | None]:
        """Deterministic fallback for the fixed tool sequence."""
        def call(name: str, args: dict) -> dict:
            out = self._dispatch(name, args, ctx)
            log.append({"tool": name, "input": args, "output": out, "by": "code"})
            return out

        address = str(entities.get("address", "") or "")
        if not call("is_in_service_area", {"address": address}).get("in_area"):
            return "out_of_area", None
        avail = call("get_availability", {"prefer_today": ctx["urgent"]})
        if not avail.get("count"):
            return "no_slots_available", None
        out = call("create_booking", {
            "slot_id": avail["slots"][0]["slot_id"],
            "customer_name": str(entities.get("name", "") or ""),
            "customer_phone": str(entities.get("phone", "") or ""),
            "customer_address": address,
            "problem": str(entities.get("problem", "") or ""),
        })
        status = out.get("booking_status")
        if status == "confirmed":
            return "confirmed", out
        if status == "no_slots_available":
            return "no_slots_available", None
        return "failed", None
