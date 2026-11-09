"""
A scripted, OpenAI-compatible fake LLM for pipeline tests.

It routes each request by its system prompt (entity extractor, urgency
classifier, triage decision, knowledge agent, booking agent, reply writer)
and answers like a well-behaved model. Tests set the fields they care about.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx


def _completion(content: str = "", tool_calls: list | None = None) -> dict:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        message["tool_calls"] = tool_calls
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop"}]}


def _tool_call(name: str, args: dict, n: int) -> dict:
    return _completion("", [{
        "id": f"call_{n}",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }])


class FakeLLM:
    def __init__(
        self,
        *,
        entities: dict | None = None,
        urgency: str = "medium",
        intent: str = "new_booking",
        needs_knowledge: bool = False,
        knowledge_answer: str = "Our diagnostic fee is $89.",
        replies: list[str] | None = None,
    ):
        self.entities = entities or {"name": "", "phone": "", "address": "", "problem_description": ""}
        self.urgency = urgency
        self.intent = intent
        self.needs_knowledge = needs_knowledge
        self.knowledge_answer = knowledge_answer
        self.replies = list(replies or ["Thanks for calling, happy to help."])
        self.reply_prompts: list[str] = []  # system prompts the reply writer saw
        self.calls: list[str] = []
        self._n = 0

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        messages = body["messages"]
        system = messages[0]["content"] if messages and messages[0]["role"] == "system" else ""
        self._n += 1

        if "You extract caller details" in system:
            self.calls.append("extract")
            return httpx.Response(200, json=_completion(json.dumps(self.entities)))
        if "triage classifier" in system:
            self.calls.append("urgency")
            return httpx.Response(200, json=_completion(json.dumps({"level": self.urgency, "reasoning": "test"})))
        if "decision step" in system:
            self.calls.append("decide")
            return httpx.Response(200, json=_completion(json.dumps({
                "intent": self.intent, "needs_knowledge_lookup": self.needs_knowledge, "thought": "test",
            })))
        if "knowledge-base voice" in system:
            self.calls.append("knowledge")
            return httpx.Response(200, json=_completion(self.knowledge_answer))
        if "Booking agent" in system:
            self.calls.append("booking")
            return httpx.Response(200, json=self._booking_step(messages))
        if "You are Vynexa" in system:
            self.calls.append("reply")
            self.reply_prompts.append(system)
            text = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
            return httpx.Response(200, json=_completion(text))
        raise AssertionError(f"FakeLLM: unrecognised prompt: {system[:80]!r}")

    def _booking_step(self, messages: list[dict]) -> dict:
        user = messages[1]["content"]
        triage = json.loads(re.search(r"\{.*\}", user, re.S).group(0))
        ents = triage["entities"]
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        if not tool_msgs:
            return _tool_call("is_in_service_area", {"address": ents["address"]}, self._n)
        last_name = tool_msgs[-1]["name"]
        last = json.loads(tool_msgs[-1]["content"])
        if last_name == "is_in_service_area":
            if not last.get("in_area"):
                return _completion("OUT_OF_AREA")
            return _tool_call("get_availability", {"prefer_today": triage["urgency"] in ("high", "emergency")}, self._n)
        if last_name == "get_availability":
            if not last.get("count"):
                return _completion("NO_SLOTS_AVAILABLE")
            return _tool_call("create_booking", {
                "slot_id": last["slots"][0]["slot_id"],
                "customer_name": ents["name"],
                "customer_phone": ents["phone"],
                "customer_address": ents["address"],
                "problem": ents["problem"],
            }, self._n)
        return _completion(f"CONFIRMED {last.get('confirmation_id')}")
