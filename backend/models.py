"""
Pydantic models for Vynexa request/response shapes.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class TriageRequest(BaseModel):
    caller_message: str = Field(..., min_length=1)


class KnowledgeRequest(BaseModel):
    question: str = Field(..., min_length=1)


class BookingRequest(BaseModel):
    triage_output: dict[str, Any]


class ConversationTurn(BaseModel):
    """One prior turn in the call. role is "caller" or "agent" (Vynexa)."""
    role: str
    content: str


class ProcessRequest(BaseModel):
    caller_message: str = Field(..., min_length=1)
    # Prior turns of this call, oldest first. Frontend-held — keeps the backend
    # stateless. Empty for the first turn / one-shot requests.
    history: list[ConversationTurn] = Field(default_factory=list)
    # A booking already confirmed earlier in this call (the frontend sends back
    # the prior booking_output). Lets the stateless backend reuse it instead of
    # creating a second booking when the caller keeps talking after booking.
    confirmed_booking: dict[str, Any] | None = None
    # Identifies one phone call across its turns, so every turn updates the
    # same row in the calls table. Optional: one-shot requests omit it.
    session_id: str | None = Field(default=None, max_length=100)


class TriageStep(BaseModel):
    step: int
    thought: str | None = None
    action: str | None = None
    action_input: Any | None = None
    observation: Any | None = None
    note: str | None = None


class TriageEntities(BaseModel):
    name: str = ""
    phone: str = ""
    address: str = ""
    problem: str = ""


class TriageResponse(BaseModel):
    intent: str
    urgency: str
    entities: TriageEntities
    needs_knowledge_lookup: bool
    trace: list[TriageStep]
