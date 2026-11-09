"""
ORCHESTRATOR — Design pattern: Planner–Router

PLAN:       always run Triage first; route on its output.
DISPATCH:   run Booking and Knowledge in parallel (asyncio.gather).
DECIDE:     the OUTCOME is decided by code (backend/outcome.py), never by
            the LLM. Owner alerts are sent BEFORE the reply is written, so
            whether an alert really went out is known when the reply is built.
REPLY:      the LLM phrases the reply from an explicit list of allowed claims;
            a guard rejects unbacked promises (regenerate once, then a safe
            template). See backend/reply.py.
PERSIST:    write or update this call's row in SQLite.

Errors in any single agent are captured as {"error": "..."} in that agent's
output. The pipeline never crashes: an LLM failure ends the turn with the
outcome needs_human, a template reply, and an owner alert.

The backend is stateless per request except for SQLite: the call row
(found by session_id), its bookings and its alerts carry state across turns.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Awaitable

from backend import db, notify, outcome as oc, reply
from backend.notify import messages
from backend.agents.booking_agent import BookingAgent
from backend.agents.knowledge_agent import KnowledgeAgent
from backend.agents.triage_agent import TriageAgent
from backend.tools import calendar_tool, service_area_tool, sheets_logger

log = logging.getLogger("vynexa.orchestrator")

_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


class Orchestrator:
    def __init__(self) -> None:
        self.triage = TriageAgent()
        self.knowledge = KnowledgeAgent()
        self.booking = BookingAgent()

    async def process(
        self,
        caller_message: str,
        history: list[dict[str, Any]] | None = None,
        confirmed_booking: dict[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        plan: list[str] = ["triage"]
        history = history or []

        conversation = self._format_history(history)
        # Caller-only transcript so triage can recover details (e.g. the
        # address) from earlier turns. Agent turns are excluded on purpose.
        caller_history = "\n".join(
            str(t.get("content", "")).strip()
            for t in history
            if t.get("role") == "caller" and str(t.get("content", "")).strip()
        )

        # Per-phase timing (offsets in ms from t0). Knowledge and booking run
        # concurrently, so their windows overlap on the timeline.
        timings: list[dict[str, Any]] = []

        def now_ms() -> float:
            return (time.perf_counter() - t0) * 1000

        def mark(name: str, start: float) -> None:
            timings.append({"name": name, "start_ms": round(start, 1), "end_ms": round(now_ms(), 1)})

        async def timed(name: str, coro: Awaitable[dict[str, Any]]) -> dict[str, Any]:
            start = now_ms()
            try:
                result = await coro
            except Exception as e:  # noqa: BLE001
                log.warning("%s agent failed: %s", name, e)
                result = {"error": f"{name} agent failed: {e}"}
            mark(name, start)
            return result

        # ----- CALL STATE (from SQLite)
        call_id, prev_call = self._load_call(session_id)
        existing_booking = self._existing_booking(prev_call, confirmed_booking, session_id)

        # ----- PLAN: triage first
        triage_output = await timed(
            "triage",
            self.triage.run(caller_message, conversation=conversation, caller_history=caller_history),
        )
        entities = triage_output.get("entities") or {}
        service_area = self._service_area(str(entities.get("address", "") or ""))

        triage_ok = not triage_output.get("error") and not triage_output.get("llm_errors")
        wants_booking = (
            triage_ok
            and existing_booking is None
            and oc.wants_service(triage_output)
            and not oc.missing_fields(triage_output)
            and not triage_output.get("wants_human")
        )
        wants_knowledge = triage_ok and bool(triage_output.get("needs_knowledge_lookup", False))

        # ----- DISPATCH: knowledge + booking in parallel
        tasks: list[tuple[str, Awaitable[dict[str, Any]]]] = []
        if wants_knowledge:
            plan.append("knowledge")
            tasks.append(("knowledge", self.knowledge.run(caller_message)))
        if wants_booking:
            plan.append("booking")
            tasks.append(("booking", self.booking.run(triage_output)))

        knowledge_output: dict[str, Any] | None = None
        booking_output: dict[str, Any] | None = existing_booking
        if existing_booking is not None:
            plan.append("booking")

        if tasks:
            results = await asyncio.gather(*(timed(name, coro) for name, coro in tasks))
            for (name, _), result in zip(tasks, results):
                if name == "knowledge":
                    knowledge_output = result
                else:
                    booking_output = result

        # ----- DECIDE: outcome by code; owner alerts before the reply
        alerts_start = now_ms()
        base = oc.base_outcome(triage_output, booking_output, knowledge_output, service_area)
        alerts = await self._send_alerts(call_id, base, triage_output, caller_message)
        turn_outcome = oc.decide_outcome(triage_output, booking_output, knowledge_output, alerts, service_area)
        unclear = (
            turn_outcome == "needs_info"
            and not oc.wants_service(triage_output)
            and not knowledge_output
        )
        previous = (prev_call or {}).get("outcome")
        call_outcome = previous if (unclear and previous) else oc.merge_call_outcome(previous, turn_outcome)
        mark("alerts", alerts_start)

        # ----- REPLY: grounded in allowed claims, checked by the guard
        llm_failed = oc.llm_failed(triage_output, booking_output, knowledge_output)
        claims = reply.build_claims(
            outcome=call_outcome,
            triage=triage_output,
            booking=booking_output,
            knowledge=knowledge_output,
            service_area=service_area,
            alerts=alerts,
            llm_failed=llm_failed,
        )
        # Booking confirmations (caller + owner) go out while the reply is
        # written: the reply makes no claim about them, so no need to wait.
        fresh_booking = wants_booking and oc.is_booked(booking_output)
        notices = (
            asyncio.create_task(self._send_booking_notices(call_id, booking_output, triage_output))
            if fresh_booking else None
        )
        synth_start = now_ms()
        try:
            final_reply, guard = await reply.compose_reply(
                caller_message=caller_message,
                conversation=conversation,
                outcome=call_outcome,
                claims=claims,
                llm_available=not llm_failed,
            )
        finally:
            if notices is not None:
                await notices
        mark("synthesize", synth_start)
        alerts = self._notifications(call_id, alerts)

        # ----- LOG: Google Sheets row for a freshly confirmed booking
        if fresh_booking and sheets_logger.enabled():
            record = sheets_logger.build_record(
                triage_output=triage_output,
                booking_output=booking_output,
                final_reply=final_reply,
                status="Confirmed",
            )
            await sheets_logger.log_booking(record)

        result: dict[str, Any] = {
            "final_reply": final_reply,
            "plan": plan,
            "outcome": call_outcome,
            "after_hours": calendar_tool.is_after_hours(),
            "guard": guard,
            "notifications": [notify.public_view(a) for a in alerts],
            "call_id": call_id,
            "service_area": service_area,
            "allowed_claims": claims,
            "triage_output": triage_output,
            "knowledge_output": knowledge_output,
            "booking_output": booking_output,
            "timings": timings,
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

        # ----- PERSIST: one calls row per call, updated on every turn.
        self._persist_call(
            call_id=call_id,
            session_id=session_id,
            history=history,
            caller_message=caller_message,
            result=result,
        )
        return result

    # ----------------------------------------------------------- call state

    @staticmethod
    def _load_call(session_id: str | None) -> tuple[str, dict[str, Any] | None]:
        try:
            existing = db.find_call_id_by_session(session_id) if session_id else None
            if existing:
                return existing, db.get_call(existing)
        except Exception:  # noqa: BLE001
            log.exception("Could not load call state")
        return db.new_call_id(), None

    @staticmethod
    def _booking_output_from_row(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "booking_status": "confirmed",
            "confirmation_id": row["id"],
            "slot": calendar_tool.slot_from_booking(row),
            "tool_calls": [],
            "agent_message": "",
            "reused": True,
        }

    def _existing_booking(
        self,
        prev_call: dict[str, Any] | None,
        confirmed_booking: dict[str, Any] | None,
        session_id: str | None,
    ) -> dict[str, Any] | None:
        """A booking made earlier in this call, read from the database (the
        browser's copy is only used for one-shot requests, and only if the
        id really exists)."""
        try:
            booking_id = (prev_call or {}).get("booking_id")
            if not booking_id and not session_id and confirmed_booking:
                booking_id = confirmed_booking.get("confirmation_id")
            row = db.get_booking(str(booking_id)) if booking_id else None
            if row and row["status"] == "confirmed":
                return self._booking_output_from_row(row)
        except Exception:  # noqa: BLE001
            log.exception("Could not load existing booking")
        return None

    @staticmethod
    def _service_area(address: str) -> dict[str, Any]:
        if not address.strip():
            return {"checked": False, "in_area": None, "zip": None}
        m = _ZIP_RE.search(address)
        return {
            "checked": True,
            "in_area": service_area_tool.is_in_service_area(address),
            "zip": m.group(1) if m else None,
        }

    # --------------------------------------------------------------- alerts

    @staticmethod
    def _notifications(call_id: str, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
        try:
            return db.list_notifications(call_id)
        except Exception:  # noqa: BLE001
            log.exception("Could not read notifications")
            return fallback

    async def _send_alerts(
        self,
        call_id: str,
        base_outcome: str,
        triage: dict[str, Any],
        caller_message: str,
    ) -> list[dict[str, Any]]:
        """Send the owner alerts this outcome needs (once per call and
        purpose; a failed one is retried on the next turn) and return every
        notification recorded for the call."""
        existing = self._notifications(call_id, [])
        bodies = {
            messages.OWNER_EMERGENCY: lambda: messages.owner_emergency(triage, caller_message),
            messages.OWNER_CALLBACK: lambda: messages.owner_callback(triage, caller_message),
        }
        for purpose in oc.alerts_needed(base_outcome):
            if oc.alert_status(existing, purpose) == "sent":
                continue  # already alerted on an earlier turn of this call
            await notify.send(
                call_id=call_id,
                purpose=purpose,
                body=bodies[purpose](),
                to=notify.owner_recipient(),
                audience="owner",
            )
        return self._notifications(call_id, existing)

    async def _send_booking_notices(
        self,
        call_id: str,
        booking: dict[str, Any],
        triage: dict[str, Any],
    ) -> None:
        """Booking confirmation to the caller and a heads-up to the owner,
        sent concurrently, once per call."""
        existing = self._notifications(call_id, [])
        caller_phone = str(((triage or {}).get("entities") or {}).get("phone") or "")
        jobs = []
        if oc.alert_status(existing, messages.CALLER_CONFIRMATION) != "sent":
            jobs.append(notify.send(
                call_id=call_id,
                purpose=messages.CALLER_CONFIRMATION,
                body=messages.caller_confirmation(booking),
                to=caller_phone,
                audience="caller",
            ))
        if oc.alert_status(existing, messages.OWNER_BOOKING) != "sent":
            jobs.append(notify.send(
                call_id=call_id,
                purpose=messages.OWNER_BOOKING,
                body=messages.owner_booking(booking, triage),
                to=notify.owner_recipient(),
                audience="owner",
            ))
        if jobs:
            await asyncio.gather(*jobs)

    # ------------------------------------------------------------- persist

    @staticmethod
    def _persist_call(
        *,
        call_id: str,
        session_id: str | None,
        history: list[dict[str, Any]],
        caller_message: str,
        result: dict[str, Any],
    ) -> None:
        """Write/update the calls row. A storage failure is logged, never
        raised: the caller still gets their reply."""
        try:
            triage = result.get("triage_output") or {}
            entities = triage.get("entities") or {}
            booking = result.get("booking_output") or {}
            booking_id = booking.get("confirmation_id") if oc.is_booked(booking) else None
            if booking_id and not db.get_booking(str(booking_id)):
                booking_id = None
            transcript = [
                {"role": t.get("role"), "content": t.get("content")}
                for t in history
                if str(t.get("content", "")).strip()
            ]
            transcript.append({"role": "caller", "content": caller_message})
            transcript.append({"role": "agent", "content": result.get("final_reply", "")})
            db.upsert_call(
                call_id,
                session_id=session_id,
                caller_name=str(entities.get("name", "") or ""),
                phone=str(entities.get("phone", "") or ""),
                address=str(entities.get("address", "") or ""),
                problem=str(entities.get("problem", "") or ""),
                intent=str(triage.get("intent", "") or ""),
                urgency=str(triage.get("urgency", "") or ""),
                outcome=result.get("outcome"),
                booking_id=booking_id,
                after_hours=bool(result.get("after_hours")),
                final_reply=str(result.get("final_reply", "") or ""),
                transcript=transcript,
                result=result,
                elapsed_ms=result.get("elapsed_ms"),
            )
        except Exception:  # noqa: BLE001
            log.exception("Failed to persist call")

    # ------------------------------------------------------------- helpers

    @staticmethod
    def _format_history(history: list[dict[str, Any]]) -> str:
        """Render prior turns as a readable transcript for the LLM prompts."""
        lines: list[str] = []
        for turn in history:
            content = str(turn.get("content", "")).strip()
            if not content:
                continue
            speaker = "Caller" if turn.get("role") == "caller" else "Vynexa"
            lines.append(f"{speaker}: {content}")
        return "\n".join(lines)
