"""
Reply guard: catches caller-facing replies that promise something the
outcome does not back up.

check_reply(reply, outcome, claims=None) -> list[str]   (empty list = OK)

Rules:
  - Booking claims ("you're booked", "appointment confirmed", "confirmation
    number", "I've scheduled") are allowed only when outcome == "booked".
  - Dispatch / on-the-way / arrival promises are never allowed: even a
    booked caller has a time slot, nobody is "on the way".
  - "within N minutes/hours" (also "within about N", "in the next N",
    "within the hour") is allowed only when the owner alert was sent and N
    equals the configured emergency callback minutes.
  - "Call you back" / "follow up" / "get back to you" are allowed only when
    an owner alert was actually sent for this call.
  - Info-only calls may repeat a policy sentence word for word from the
    knowledge answer (e.g. "we usually arrive within 90 minutes for
    flooding"), because that is a general fact, not a promise for this call.
  - A confirmation id (BK-1234) must be the real one; a technician may only
    be named when it is the booked technician.
"""

from __future__ import annotations

import re
from typing import Any

from backend import config

# Pattern list from the brief, plus a few phrasings the models use.
BOOKING_CLAIMS = [
    r"\b(you'?re|you are|is|been) (booked|scheduled)\b",
    r"\bappointment (is|has been) (set|confirmed|booked)\b",
    r"\bconfirmation (number|id|code)\b",
    r"\b(i'?ve|i have|we'?ve|we have) (booked|scheduled|reserved)\b",
]
DISPATCH_CLAIMS = [
    r"\bdispatch(ed|ing)?\b",
    r"\bon (the|their|his|her) way\b",
    r"\b(technician|tech|someone|somebody|we|they|he|she)\s*('ll| will)\s+(be (there|out|over)|arrive|come (out|over|by))\b",
    r"\bsend(ing)? (someone|somebody|a (technician|tech))( out| over| to you| right)\b",
]
# Promises that someone will get back to the caller: only true when an owner
# alert was actually sent for this call.
FOLLOWUP_CLAIMS = [
    r"\bfollow[- ]?up\b",
    r"\b(call|ring|text) you back\b",
    r"\bget back to you\b",
    r"\breach out to you\b",
    r"\b(someone|somebody|a team member|the team|our team|we|they)\s*('ll| will| can)\s+(call|contact|phone) you\b",
]
# The brief's "within N minutes", widened to the phrasings models actually
# use: "within about 15 minutes", "in the next 15 minutes", "within the hour",
# "in under an hour", "within half an hour".
WITHIN = re.compile(
    r"\b(?:within|in)\s+(?:about\s+|around\s+|roughly\s+|approximately\s+|under\s+|less than\s+|the next\s+)?"
    r"(?P<n>\d+|an?|one|half an|the)\s*(?P<unit>min(?:ute)?s?|hours?|hrs?)\b",
    re.I,
)

COMMITMENT_PATTERNS = BOOKING_CLAIMS + DISPATCH_CLAIMS + FOLLOWUP_CLAIMS + [WITHIN.pattern]

_BOOKING_RE = [re.compile(p, re.I) for p in BOOKING_CLAIMS]
_DISPATCH_RE = [re.compile(p, re.I) for p in DISPATCH_CLAIMS]
_FOLLOWUP_RE = [re.compile(p, re.I) for p in FOLLOWUP_CLAIMS]


def _minutes(m: re.Match) -> int:
    n = m.group("n").lower()
    unit = m.group("unit").lower()
    value = {"a": 1, "an": 1, "one": 1, "the": 1}.get(n)
    if n == "half an":
        return 30
    if value is None:
        value = int(n)
    return value if unit.startswith("min") else value * 60
_CONF_ID = re.compile(r"\bBK-?\s?(\d{4})\b", re.I)

_TRANSLATE = str.maketrans({
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-",
    " ": " ", " ": " ", " ": " ",
})


def normalize(text: str) -> str:
    """Plain ASCII punctuation and single spaces, so patterns match model
    output that uses curly quotes or non-breaking hyphens ("you’re", "BK‑3014")."""
    return re.sub(r"\s+", " ", (text or "").translate(_TRANSLATE)).strip()


def _in_knowledge(snippet: str, claims: dict[str, Any]) -> bool:
    kb = normalize(str(claims.get("knowledge_answer") or "")).lower()
    return bool(kb) and snippet.lower() in kb


def check_reply(reply: str, outcome: str, claims: dict[str, Any] | None = None) -> list[str]:
    claims = claims or {}
    text = normalize(reply)
    if not text:
        return ["empty reply"]

    problems: list[str] = []
    policy_ok = outcome == "info_only"  # verbatim knowledge-base policy allowed

    for rx in _BOOKING_RE:
        for m in rx.finditer(text):
            if outcome == "booked" or (policy_ok and _in_knowledge(m.group(0), claims)):
                continue
            problems.append(f"booking claim: '{m.group(0)}'")

    for rx in _DISPATCH_RE:
        for m in rx.finditer(text):
            if policy_ok and _in_knowledge(m.group(0), claims):
                continue
            problems.append(f"dispatch/arrival promise: '{m.group(0)}'")

    for rx in _FOLLOWUP_RE:
        for m in rx.finditer(text):
            if claims.get("alert_sent") or (policy_ok and _in_knowledge(m.group(0), claims)):
                continue
            problems.append(f"follow-up promise without an alert: '{m.group(0)}'")

    callback = claims.get("callback_minutes")
    for m in WITHIN.finditer(text):
        if claims.get("alert_sent") and callback and _minutes(m) == int(callback):
            continue
        if policy_ok and _in_knowledge(m.group(0), claims):
            continue
        problems.append(f"time promise: '{m.group(0)}'")

    real_id = re.sub(r"\D", "", str(claims.get("confirmation_id") or ""))
    for m in _CONF_ID.finditer(text):
        if outcome != "booked" or m.group(1) != real_id:
            problems.append(f"confirmation id not on record: '{m.group(0)}'")

    booked_tech = str(claims.get("technician") or "").lower() if outcome == "booked" else ""
    caller_words = set(normalize(str(claims.get("caller_name") or "")).lower().split())
    for tech in config.business().get("technicians", []):
        t = str(tech).lower()
        if t == booked_tech or t in caller_words:
            continue
        if re.search(rf"\b{re.escape(t)}\b", text, re.I):
            problems.append(f"technician not assigned: '{tech}'")

    return problems
