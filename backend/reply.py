"""
Grounded reply: the LLM phrases the reply, but may only state the facts in
`allowed_claims`, which are built from real tool results (booking row,
service-area check, alert status, knowledge answer) and business config.

  build_claims(...)   -> dict of allowed facts
  compose_reply(...)  -> (reply, guard)

Flow: generate -> check_reply -> (regenerate once, stricter) -> check_reply
-> safe template. guard = {checked, regenerated, used_template, problems}.
"""

from __future__ import annotations

import logging
from typing import Any

from backend import config, llm_client, reply_templates
from backend.outcome import (
    OWNER_CALLBACK,
    OWNER_EMERGENCY,
    alert_status,
    is_booked,
    missing_fields,
    wants_service,
)
from backend.reply_guard import check_reply

log = logging.getLogger("vynexa.reply")


# --------------------------------------------------------------- claims


def build_claims(
    *,
    outcome: str,
    triage: dict[str, Any],
    booking: dict[str, Any] | None,
    knowledge: dict[str, Any] | None,
    service_area: dict[str, Any] | None,
    alerts: list[dict[str, Any]],
    llm_failed: bool = False,
) -> dict[str, Any]:
    biz = config.business()
    triage = triage or {}
    ents = triage.get("entities") or {}
    claims: dict[str, Any] = {"outcome": outcome, "business_name": biz["business_name"]}

    if ents.get("name"):
        claims["caller_name"] = str(ents["name"]).strip()
    if ents.get("phone"):
        claims["caller_phone"] = str(ents["phone"]).strip()
    claims["is_emergency"] = str(triage.get("urgency", "")).lower() == "emergency"

    if outcome == "booked" and is_booked(booking):
        slot = booking.get("slot") or {}
        claims["booked_slot"] = slot.get("label") or slot.get("start_time")
        claims["technician"] = slot.get("technician")
        claims["confirmation_id"] = booking.get("confirmation_id")

    if service_area and service_area.get("checked"):
        claims["in_service_area"] = bool(service_area.get("in_area"))
    if outcome == "out_of_area":
        claims["service_area_summary"] = biz.get("service_area_summary") or ", ".join(biz["service_cities"])

    emergency_alert = alert_status(alerts, OWNER_EMERGENCY) == "sent"
    callback_alert = alert_status(alerts, OWNER_CALLBACK) == "sent"
    claims["alert_sent"] = emergency_alert or callback_alert
    if emergency_alert and outcome == "escalated":
        claims["callback_minutes"] = int(biz["emergency_callback_minutes"])
    if callback_alert and outcome in {"callback_requested", "needs_human"}:
        claims["team_callback"] = True

    if outcome in {"escalated_alert_failed", "needs_human", "callback_requested"}:
        claims["emergency_phone"] = biz["emergency_phone"]
    if outcome == "callback_requested":
        claims["booking_horizon_days"] = int(biz["booking_horizon_days"])
    if outcome == "needs_info":
        claims["missing_info"] = missing_fields(triage) if wants_service(triage) else []
    if outcome == "needs_human":
        claims["needs_human_reason"] = "llm_error" if llm_failed else "asked_for_person"

    if knowledge and not knowledge.get("error") and knowledge.get("answer"):
        claims["knowledge_answer"] = str(knowledge["answer"]).strip()
    return claims


# --------------------------------------------------------------- prompts

_GUIDE = {
    "booked": "The appointment IS booked. Confirm the day/time (booked_slot), the technician and the "
              "confirmation_id exactly as written in ALLOWED FACTS.",
    "escalated": "This is an emergency and NO appointment slot was free: nothing is booked and nobody is on "
                 "the way. Our on-call technician HAS been alerted and will call the caller back. Say that, "
                 "with the caller's phone number and callback_minutes from ALLOWED FACTS.",
    "escalated_alert_failed": "This is an emergency, NO slot was free, and the automatic alert to our "
                              "technician FAILED, so nobody has been reached. Ask the caller to call our "
                              "emergency line now (emergency_phone).",
    "callback_requested": "No appointment slot was free, so nothing is booked. If team_callback is listed, "
                          "say the team will call them back to set up a time; otherwise ask them to call "
                          "emergency_phone.",
    "out_of_area": "The address is outside our service area. Politely say we can't book a visit there and "
                   "say where we do serve (service_area_summary). Nothing is booked.",
    "needs_info": "Nothing is booked yet. Ask for every item in missing_info in one short question. If "
                  "missing_info is empty, ask what's going on with their heating or cooling.",
    "info_only": "The caller only asked questions. Answer them from knowledge_answer.",
    "needs_human": "We can't fully handle this automatically. If team_callback is listed, say a team member "
                   "will call them back; otherwise give emergency_phone to call.",
}

_PERSONA = (
    "You are Vynexa, the warm, professional receptionist at {biz}{where}. Your reply is what the "
    "caller actually hears. Speak like a real person on the phone: natural, conversational, with "
    "contractions. Keep it 2 to 4 sentences. Use the caller's first name once if known. No emojis, no "
    "markdown.\n\n"
    "IDENTITY: present simply as Vynexa at {biz}. Never say or imply you are an AI, a bot, automated, "
    "virtual or software. If asked whether you're a real person, don't confirm or deny; keep it light "
    "and steer back to helping.\n"
    "Never offer to transfer the caller or say someone will join the call; you are the only voice on "
    "this call.\n"
    "If a conversation transcript is provided you are mid-call: don't greet again or re-introduce "
    "yourself, and don't repeat what you already said."
)

_RULES = (
    "GROUNDING RULES (critical, no exceptions):\n"
    "- What happened on this call was decided by our systems: OUTCOME below. Your reply must match it.\n"
    "- You may ONLY state facts listed in ALLOWED FACTS. Never invent details.\n"
    "- Never say an appointment is booked, scheduled or confirmed, never give a confirmation number, "
    "technician name or appointment time, unless they are listed in ALLOWED FACTS.\n"
    "- Never say anyone is dispatched, sent out, on the way, or will arrive at any time.\n"
    "- The only time promise you may make is a call back within callback_minutes minutes, and only if "
    "callback_minutes is listed.\n"
    "- Never say anyone will call back, follow up or get back to the caller unless alert_sent is true.\n"
    "- knowledge_answer is general company policy; never present it as what will happen on this call."
)


def _facts_block(claims: dict[str, Any]) -> str:
    lines = []
    for key, value in claims.items():
        if key == "outcome" or value in (None, "", []):
            continue
        if isinstance(value, list):
            value = ", ".join(str(v) for v in value)
        lines.append(f"- {key}: {value}")
    return "\n".join(lines) or "- (none)"


def _prompts(
    *,
    caller_message: str,
    conversation: str,
    outcome: str,
    claims: dict[str, Any],
    rejected: list[str] | None,
) -> tuple[str, str]:
    biz = config.business()
    where = f" in {biz['location']}" if biz.get("location") else ""
    system = "\n\n".join([
        _PERSONA.format(biz=biz["business_name"], where=where),
        _RULES,
        f"OUTCOME: {outcome}\nWHAT YOUR REPLY MUST DO: {_GUIDE.get(outcome, '')}",
        f"ALLOWED FACTS:\n{_facts_block(claims)}",
    ])
    if rejected:
        system += (
            "\n\nYOUR PREVIOUS DRAFT WAS REJECTED because it promised things we cannot back up: "
            + "; ".join(rejected)
            + ". Write a new reply that makes none of those promises. Stick strictly to ALLOWED FACTS."
        )
    convo = f"Conversation so far (most recent last):\n{conversation}\n\n" if conversation else ""
    prompt = f"{convo}Caller's latest message:\n{caller_message}\n\nWrite the receptionist's reply now."
    return system, prompt


# --------------------------------------------------------------- compose


async def compose_reply(
    *,
    caller_message: str,
    conversation: str,
    outcome: str,
    claims: dict[str, Any],
    llm_available: bool = True,
) -> tuple[str, dict[str, Any]]:
    guard: dict[str, Any] = {"checked": True, "regenerated": False, "used_template": False, "problems": []}

    def template(reason: str) -> tuple[str, dict[str, Any]]:
        guard["used_template"] = True
        guard["template_reason"] = reason
        text = reply_templates.render(outcome, claims)
        if check_reply(text, outcome, claims):
            # The appended knowledge answer itself made a promise this outcome
            # can't back (e.g. "on-site within 90 minutes"): leave it out.
            text = reply_templates.render(outcome, {**claims, "knowledge_answer": ""})
        return text, guard

    if not llm_available:
        return template("llm_unavailable")

    rejected: list[str] | None = None
    for attempt in range(2):
        system, prompt = _prompts(
            caller_message=caller_message, conversation=conversation,
            outcome=outcome, claims=claims, rejected=rejected,
        )
        try:
            draft = await llm_client.generate(
                prompt=prompt,
                system=system,
                max_output_tokens=512,
                temperature=0.4 if attempt == 0 else 0.2,
            )
        except llm_client.LLMError as e:
            log.warning("reply generation failed: %s", e)
            return template("llm_error")

        problems = check_reply(draft, outcome, claims)
        if not problems:
            return draft.strip(), guard
        log.info("reply guard rejected draft %d (%s): %s", attempt + 1, outcome, problems)
        guard["problems"].extend(problems)
        rejected = problems
        if attempt == 0:
            guard["regenerated"] = True

    return template("guard_failed_twice")
