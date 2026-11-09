"""
Entity extractor tool.

Pulls structured contact + problem info out of free-text caller messages
using the LLM with a JSON response schema. Returns:
    {name, phone, address, problem_description}
Missing fields come back as None / empty string, never KeyError.
"""

from __future__ import annotations

import json

from backend import llm_client

_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "phone": {"type": "string"},
        "address": {"type": "string"},
        "problem_description": {"type": "string"},
    },
    "required": ["name", "phone", "address", "problem_description"],
}

_SYSTEM = (
    "You extract caller details for an HVAC company's intake system. "
    "Given a caller's free-text message, return a JSON object with the "
    "fields: name, phone, address, problem_description. "
    "If a field is not present in the message, return an empty string for "
    "that field. Do not invent information. Do not include any prose."
)


async def extract_entities(text: str) -> dict:
    raw = await llm_client.generate(
        prompt=f"Caller message:\n{text}",
        system=_SYSTEM,
        response_schema=_SCHEMA,
        max_output_tokens=400,
        model=llm_client.fast_model(),
        temperature=0.0,
    )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {
            "name": "",
            "phone": "",
            "address": "",
            "problem_description": "",
            "_parse_error": raw,
        }

    return {
        "name": (data.get("name") or "").strip(),
        "phone": (data.get("phone") or "").strip(),
        "address": (data.get("address") or "").strip(),
        "problem_description": (data.get("problem_description") or "").strip(),
    }
