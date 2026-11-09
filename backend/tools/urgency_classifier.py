"""
Urgency classifier tool.

Asks the LLM to rate a caller message on a 4-level urgency scale and to
explain its reasoning in one sentence. Returns:
    {"level": "low" | "medium" | "high" | "emergency", "reasoning": "..."}

Emergency triggers (must be flagged as emergency):
  - any gas smell or carbon monoxide alarm
  - flooding from HVAC equipment
  - no heat with an infant or elderly person in the home
  - no AC with an infant or elderly person in summer
"""

from __future__ import annotations

import json
import re

from backend import llm_client

# Keyword backstop used ONLY when the LLM is unavailable, so an obvious
# emergency is still flagged (and the owner alert is marked urgent).
_GAS_CO_FLOOD = re.compile(
    r"\b(gas (smell|leak)|smell(s|ing)? (of )?gas|carbon monoxide|co (alarm|detector)|flood(ed|ing)?)\b",
    re.I,
)
_VULNERABLE = re.compile(r"\b(baby|infant|newborn|toddler|elderly|grand(ma|pa|mother|father)|senior)\b", re.I)
_NO_HVAC = re.compile(
    r"\b(no (ac|a/c|air|heat|heating|cooling)|(ac|a/c|air conditioner|heater|furnace|unit)\b.{0,20}\b"
    r"(died|dead|broke|broken|not working|stopped|won'?t (turn on|start|work)|out))\b",
    re.I,
)


def keyword_level(text: str) -> str | None:
    """'emergency' when the text plainly describes one, else None."""
    if _GAS_CO_FLOOD.search(text or ""):
        return "emergency"
    if _VULNERABLE.search(text or "") and _NO_HVAC.search(text or ""):
        return "emergency"
    return None

_LEVELS = {"low", "medium", "high", "emergency"}

_SCHEMA = {
    "type": "object",
    "properties": {
        "level": {"type": "string", "enum": ["low", "medium", "high", "emergency"]},
        "reasoning": {"type": "string"},
    },
    "required": ["level", "reasoning"],
}

_SYSTEM = (
    "You are the triage classifier for an HVAC dispatch system. "
    "Rate each caller message on a 4-level urgency scale and explain why "
    "in one short sentence. Output JSON only, matching the schema.\n\n"
    "Definitions:\n"
    "- emergency: gas smell, gas leak, carbon monoxide alarm, HVAC-related "
    "flooding, no heat with an infant or elderly person in the home, no AC "
    "with an infant or elderly person during summer months.\n"
    "- high: complete system failure (no heat / no AC) with no vulnerable "
    "occupants, or significant safety concern that is not immediately "
    "life-threatening.\n"
    "- medium: partial failure or comfort issue (weak airflow, intermittent "
    "operation, odd noises, water leak that is not flooding).\n"
    "- low: routine maintenance, tune-up, quote requests, general questions."
)


async def classify_urgency(text: str) -> dict:
    raw = await llm_client.generate(
        prompt=f"Caller message:\n{text}",
        system=_SYSTEM,
        response_schema=_SCHEMA,
        max_output_tokens=200,
        model=llm_client.fast_model(),
        temperature=0.0,
    )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"level": "medium", "reasoning": f"Parse error: {raw[:200]}"}

    level = str(data.get("level", "")).strip().lower()
    if level not in _LEVELS:
        level = "medium"

    return {
        "level": level,
        "reasoning": str(data.get("reasoning", "")).strip(),
    }
