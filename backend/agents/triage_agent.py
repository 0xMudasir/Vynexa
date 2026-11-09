"""
TRIAGE AGENT — Design pattern: ReAct (Reason + Act + Observe)

The agent reasons about the caller message, ACTS by invoking its tools, OBSERVES
the results, and then reasons to a final structured conclusion:

  THOUGHT      -> what do I need to know?
  ACTION       -> extract_entities + classify_urgency
  OBSERVATION  -> the tool results
  THOUGHT      -> given those observations, what is the intent / does this need
                  a knowledge-base lookup?
  FINAL ANSWER -> the structured triage output

Performance note: the two tools are independent (they both read the original
caller message and never depend on each other), so they are dispatched
CONCURRENTLY in a single act-phase rather than one-LLM-round-trip-at-a-time.
A single decision call then produces the final answer. This keeps the agent to
~2 network round-trips instead of the 5-9 a free-form tool-choosing loop drifted
into (it would re-request tools it had already called), which is both far faster
and far more reliable. The emitted `trace` still shows each ReAct step so the
reasoning remains fully inspectable.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any

from backend import llm_client
from backend.tools import entity_extractor, urgency_classifier


INTENTS = {"new_booking", "new_booking_emergency", "faq_only", "needs_human"}

_DECISION_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": ["new_booking", "new_booking_emergency", "faq_only", "needs_human"],
        },
        "needs_knowledge_lookup": {"type": "boolean"},
        "thought": {"type": "string"},
    },
    "required": ["intent", "needs_knowledge_lookup", "thought"],
}

_DECISION_SYSTEM = """You are the decision step of an HVAC intake triage agent.
You are given a caller message plus already-extracted entities and an urgency
level. Decide the caller's INTENT and whether a knowledge-base lookup is needed,
and give a one-sentence thought. Output JSON only, matching the schema.

How to choose intent:
- "new_booking_emergency": urgency is "emergency" AND the caller wants service.
- "new_booking": the caller wants service and urgency is not emergency.
- "faq_only": the caller is ONLY asking a question (pricing, hours, service
  area, etc.) and is NOT requesting that someone be sent out.
- "needs_human": intent is unclear or there is almost no usable information.

A caller who describes a problem with their own system AND gives their
address or phone number wants service ("new_booking" / "new_booking_emergency"),
even if they also ask a price question and even if the system still partly
works. Only choose "faq_only" when they give no contact details or clearly say
they just want information.

How to choose needs_knowledge_lookup:
- true if the caller asks ANY question the knowledge base could answer
  (pricing, hours, service area, warranty, payment, policy, what you service).
- true for a booking if the caller also asked such a question.
- false only for short "please send someone" messages with no question."""



# The caller explicitly asks for a person. ("Are you a real person?" is an
# identity question, handled by the reply prompt, and does NOT match.)
_WANTS_HUMAN = re.compile(
    r"\b(speak|talk|chat)\s+(to|with)\s+(a|an|the|your|some)?\s*(real|live|actual)?\s*"
    r"(person|human|representative|rep|agent|manager|owner|operator|someone|somebody|one)\b"
    r"|\b(transfer|connect)\s+me\b|\bput\s+me\s+through\b"
    r"|\b(get|give)\s+me\s+(a|an)\s+(real\s+|live\s+)?(person|human|representative|manager)\b"
    r"|\bhuman,?\s+please\b",
    re.I,
)


def wants_human(text: str) -> bool:
    return bool(_WANTS_HUMAN.search(text or ""))


# US-style phone numbers: "214-555-0199", "(214) 555 0199", "+1 214.555.0199",
# "555-0123". Used only as a backstop when LLM entity extraction fails.
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?1[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?)?\d{3}[\s.-]\d{4}(?!\d)"
)


class TriageAgent:
    """ReAct-style triage agent. Stateless across calls; one .run() per message."""

    async def run(
        self,
        caller_message: str,
        conversation: str = "",
        caller_history: str = "",
    ) -> dict[str, Any]:
        t0 = time.perf_counter()
        trace: list[dict[str, Any]] = []
        llm_errors: list[str] = []

        convo_block = (
            f"Earlier in this call (most recent last):\n{conversation}\n\n"
            if conversation
            else ""
        )

        # Both tools read ALL of the caller's own messages this call (not just
        # the latest): details given earlier (like the address) are still
        # captured on a later turn such as "yes, book it", and an emergency
        # stays an emergency when the caller later says "thanks". Only the
        # CALLER's turns are used, never the agent's, so the agent can never
        # extract its own words as if they were caller-provided facts.
        caller_text = (
            f"{caller_history}\n{caller_message}".strip()
            if caller_history
            else caller_message
        )

        # ----- ACT (concurrent): the two tools are independent.
        ents_obs, urg_obs = await asyncio.gather(
            entity_extractor.extract_entities(caller_text),
            urgency_classifier.classify_urgency(caller_text),
            return_exceptions=True,
        )
        if isinstance(ents_obs, Exception):
            llm_errors.append("extract_entities")
            # Keep a callback number even when the LLM is down.
            phone = _PHONE_RE.search(caller_text)
            ents_obs = {
                "error": f"extract_entities raised: {ents_obs}",
                "phone": phone.group(0).strip() if phone else "",
            }
        if isinstance(urg_obs, Exception):
            llm_errors.append("classify_urgency")
            fallback = urgency_classifier.keyword_level(caller_text)
            urg_obs = {
                "error": f"classify_urgency raised: {urg_obs}",
                "level": fallback or "medium",
                "reasoning": "LLM unavailable; keyword backstop used.",
            }

        trace.append({
            "step": 1,
            "thought": "I need the caller's contact and problem details before I can route this.",
            "action": "extract_entities",
            "action_input": caller_message,
            "observation": ents_obs,
        })
        trace.append({
            "step": 2,
            "thought": "I also need to gauge how urgent this is to set the right priority.",
            "action": "classify_urgency",
            "action_input": caller_message,
            "observation": urg_obs,
        })

        # ----- REASON -> FINAL ANSWER: one decision call for intent + lookup.
        urgency = str((urg_obs or {}).get("level", "medium")).lower()
        decision = await self._decide(caller_message, ents_obs, urgency, convo_block)
        if decision.pop("llm_failed", False):
            llm_errors.append("decide")

        trace.append({
            "step": 3,
            "thought": decision.get("thought") or "Reasoned the intent and lookup need from the observations.",
            "action": None,
            "action_input": None,
            "observation": "Final Answer emitted",
        })

        result = {
            "intent": decision.get("intent", "needs_human"),
            "urgency": urgency if urgency in {"low", "medium", "high", "emergency"} else "medium",
            "entities": {
                "name": str((ents_obs or {}).get("name", "") or ""),
                "phone": str((ents_obs or {}).get("phone", "") or ""),
                "address": str((ents_obs or {}).get("address", "") or ""),
                "problem": str(
                    (ents_obs or {}).get("problem", (ents_obs or {}).get("problem_description", "")) or ""
                ),
            },
            "needs_knowledge_lookup": bool(decision.get("needs_knowledge_lookup", False)),
            "wants_human": wants_human(caller_message),
            "llm_errors": llm_errors,
            "trace": trace,
            "_elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }
        return result

    # ------------------------------------------------------------------ helpers

    async def _decide(
        self,
        caller_message: str,
        ents_obs: dict[str, Any],
        urgency: str,
        convo_block: str,
    ) -> dict[str, Any]:
        """One LLM call: given the message + observations, decide intent and
        whether a knowledge lookup is needed. Falls back to heuristics on error
        (and flags llm_failed when the LLM itself was unreachable)."""
        prompt = (
            f"{convo_block}"
            f"Caller message:\n{caller_message}\n\n"
            f"Extracted entities:\n{json.dumps(ents_obs, default=str)}\n\n"
            f"Urgency: {urgency}\n\n"
            "Decide intent and needs_knowledge_lookup now."
        )
        try:
            raw = await llm_client.generate(
                prompt=prompt,
                system=_DECISION_SYSTEM,
                response_schema=_DECISION_SCHEMA,
                max_output_tokens=300,
                temperature=0.0,
            )
        except llm_client.LLMError:
            return {**self._heuristic_decision(caller_message, ents_obs, urgency), "llm_failed": True}
        try:
            data = json.loads(raw)
            intent = str(data.get("intent", "")).strip()
            if intent not in INTENTS:
                raise ValueError(f"bad intent: {intent}")
            return {
                "intent": intent,
                "needs_knowledge_lookup": bool(data.get("needs_knowledge_lookup", False)),
                "thought": str(data.get("thought", "")).strip(),
            }
        except Exception:  # noqa: BLE001  (malformed JSON from the model)
            return self._heuristic_decision(caller_message, ents_obs, urgency)

    @staticmethod
    def _heuristic_decision(
        caller_message: str,
        ents_obs: dict[str, Any],
        urgency: str,
    ) -> dict[str, Any]:
        """Deterministic backstop if the decision call fails — never blocks a reply."""
        has_contact = bool((ents_obs or {}).get("address") or (ents_obs or {}).get("phone"))
        asks_question = "?" in caller_message or any(
            kw in caller_message.lower()
            for kw in ("how much", "cost", "fee", "price", "hours", "open", "service", "warranty", "do you")
        )
        if urgency == "emergency" and has_contact:
            intent = "new_booking_emergency"
        elif has_contact:
            intent = "new_booking"
        elif asks_question:
            intent = "faq_only"
        else:
            intent = "needs_human"
        return {
            "intent": intent,
            "needs_knowledge_lookup": asks_question,
            "thought": "Decision model unavailable; used heuristics on the observations.",
        }
