"""
Vynexa — FastAPI entry point.

Configuration comes only from environment variables (`.env`) and
`config/business.json`; see backend/config.py.
"""

from __future__ import annotations

# Import config first: it loads .env before anything reads env vars.
from backend import config  # noqa: I001

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from backend import admin, db, llm_client, notify, ratelimit
from backend.admin import require_admin
from backend.agents.booking_agent import BookingAgent
from backend.agents.knowledge_agent import KnowledgeAgent
from backend.agents.triage_agent import TriageAgent
from backend.models import (
    BookingRequest,
    KnowledgeRequest,
    ProcessRequest,
    TriageRequest,
)
from backend.orchestrator import Orchestrator

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vynexa")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on a broken business config; create the DB file + tables.
    biz = config.business()
    path = db.init_db()
    log.info("Vynexa ready for %s (db: %s, llm configured: %s, notify: %s, demo mode: %s)",
             biz["business_name"], path, llm_client.is_configured(),
             notify.provider_name(), notify.demo_mode())
    for problem in notify.config_problems():
        log.warning("Notifications: %s", problem)
    yield


app = FastAPI(title="Vynexa", version="0.2.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


app.include_router(admin.router)


# ---------------------------------------------------------------------- routes


@app.get("/api/health")
async def health(response: Response) -> dict[str, object]:
    """Liveness for the host's health checks. No secrets: only whether the
    database answers, whether an LLM key is set, and the provider name.
    503 when the database is unreachable, so the platform can restart us."""
    db_ok = db.ping()
    if not db_ok:
        response.status_code = 503
    return {
        "ok": db_ok,
        "db": db_ok,
        "llm_configured": llm_client.is_configured(),
        "notify_provider": notify.provider_name(),
        "status": "ok" if db_ok else "error",
    }


@app.get("/api/config")
async def public_config() -> dict[str, object]:
    """Business values the browser needs (name, tagline, timezone). No secrets."""
    return config.public_business()


@app.get("/api/llm-test", dependencies=[Depends(require_admin)])
async def llm_test() -> dict[str, str]:
    """Admin only: round-trip a tiny prompt to prove the LLM key works."""
    try:
        reply = await llm_client.generate("Say hi in 5 words")
    except llm_client.LLMNotConfigured as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"LLM call failed: {e}")
    return {"model": llm_client.primary_model(), "reply": reply}


_triage_agent = TriageAgent()
_knowledge_agent = KnowledgeAgent()
_booking_agent = BookingAgent()
_orchestrator = Orchestrator()


SAMPLE_INPUTS: list[dict[str, str]] = [
    {
        "id": "emergency",
        "label": "Emergency: no AC, baby at home",
        "caller_message": (
            "Hi this is John Mitchell, our AC died and we have a baby at home. "
            "It's 100 degrees out. 4521 Oak Lane Dallas 75201, 555-0123."
        ),
    },
    {
        "id": "routine",
        "label": "Routine booking + pricing question",
        "caller_message": (
            "Hi I'm Maria Lopez at 8812 Maple Dr, Richardson TX 75080, phone "
            "214-555-0199. Furnace is making a clicking noise but still works. "
            "What does a furnace repair typically cost?"
        ),
    },
    {
        "id": "faq",
        "label": "FAQ: pricing and service area",
        "caller_message": (
            "Hi, do you service Plano and what's your diagnostic fee? "
            "Also are you open on Saturdays?"
        ),
    },
    {
        "id": "out_of_area",
        "label": "Out of area (Fort Worth 76102)",
        "caller_message": (
            "Hi, I'm Tom Reed at 100 Main St, Fort Worth TX 76102, my number is "
            "817-555-0142. Our AC isn't cooling at all."
        ),
    },
]


@app.post("/api/agents/triage", dependencies=[Depends(require_admin)])
async def triage(req: TriageRequest) -> dict[str, object]:
    """Run the Triage Agent (ReAct) on a caller message and return its trace."""
    try:
        return await _triage_agent.run(req.caller_message)
    except llm_client.LLMNotConfigured as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Triage failed: {e}")


@app.post("/api/agents/knowledge", dependencies=[Depends(require_admin)])
async def knowledge(req: KnowledgeRequest) -> dict[str, object]:
    """Run the Knowledge Agent (RAG) for a free-text question."""
    try:
        return await _knowledge_agent.run(req.question)
    except llm_client.LLMNotConfigured as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Knowledge failed: {e}")


@app.post("/api/agents/booking", dependencies=[Depends(require_admin)])
async def booking(req: BookingRequest) -> dict[str, object]:
    """Run the Booking Agent (Tool Use) for a triage output."""
    try:
        return await _booking_agent.run(req.triage_output)
    except llm_client.LLMNotConfigured as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"Booking failed: {e}")


@app.get("/api/sample-inputs")
async def sample_inputs() -> list[dict[str, str]]:
    """Preloaded caller messages for the frontend's sample chips."""
    return SAMPLE_INPUTS


@app.post("/api/process", dependencies=[Depends(ratelimit.limit_process)])
async def process(req: ProcessRequest) -> dict[str, object]:
    """End-to-end orchestrator: triage -> (knowledge | booking) -> synthesize reply."""
    try:
        history = [turn.model_dump() for turn in req.history]
        return await _orchestrator.process(
            req.caller_message,
            history=history,
            confirmed_booking=req.confirmed_booking,
            session_id=req.session_id,
        )
    except llm_client.LLMNotConfigured as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:  # noqa: BLE001
        log.exception("process failed")
        raise HTTPException(status_code=502, detail=f"Process failed: {e}")


# Serve the frontend at /  (this mount must come LAST so /api/* routes win.)
_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if _FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIR), html=True), name="frontend")
