"""
KNOWLEDGE AGENT — Design pattern: RAG (Retrieval-Augmented Generation)

The brief originally specified vector embeddings via Gemini's
text-embedding-004 model. Two infrastructure problems forced two pivots:
  1. Gemini API access was blocked at the account level (we already
     swapped the LLM from Gemini -> Groq for the same reason).
  2. ChromaDB's built-in MiniLM embedder requires a one-time S3 download
     of ~50 MB; the developer's connection couldn't complete it reliably.

So retrieval is now done with **BM25 lexical scoring** (rank-bm25),
which is pure Python with zero downloads. The RAG pattern itself is
unchanged: pre-built index over chunks, retrieve top-K most relevant
chunks per query, then ground the LLM's answer on those chunks.

On query:
  1. Tokenize the question.
  2. Score every chunk with BM25Okapi; take top-3.
  3. Prompt Groq with the retrieved chunks as context.
  4. Return the answer plus the source chunks (with scores).
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

from rank_bm25 import BM25Okapi

from backend import config, llm_client


_KB_PATH = Path(__file__).resolve().parent.parent / "data" / "knowledge_base.json"
# Callers often ask several things at once ("do you serve Plano, what's the
# fee, are you open Saturdays?"), so retrieve enough chunks to cover them.
_TOP_K = 5

# Query-side expansion: callers say "open" / "Saturday", the KB says "hours".
_QUERY_EXPANSION = {
    "open": "hour", "close": "hour", "closed": "hour", "weekend": "hour",
    "saturday": "hour", "sunday": "hour", "weekday": "hour",
}

# Lowercase, keep alphanumerics + dollar signs (so "$89" stays one token).
_TOKEN_RE = re.compile(r"[a-z0-9$]+")
_STOPWORDS = {
    "the", "a", "an", "is", "are", "of", "to", "and", "or", "in", "on",
    "for", "do", "does", "you", "your", "we", "our", "i", "my", "what",
    "how", "with", "at", "be", "this", "that", "it",
}


def _stem(token: str) -> str:
    """Crude plural stripper so 'services' matches 'service', 'fees' matches 'fee'."""
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        return token[:-1]
    return token


def _tokenize(text: str) -> list[str]:
    return [
        _stem(t)
        for t in _TOKEN_RE.findall(text.lower())
        if t not in _STOPWORDS
    ]


def _query_tokens(text: str) -> list[str]:
    tokens = _tokenize(text)
    extra = {_QUERY_EXPANSION[t] for t in tokens if t in _QUERY_EXPANSION}
    return tokens + sorted(extra - set(tokens))


class KnowledgeAgent:
    """RAG agent backed by an in-memory BM25 index over knowledge_base.json."""

    def __init__(self) -> None:
        self._chunks: list[dict[str, Any]] = []
        self._bm25: BM25Okapi | None = None
        self._build_index()

    def _build_index(self) -> None:
        with _KB_PATH.open("r", encoding="utf-8") as f:
            self._chunks = json.load(f)
        # Index category + text so "what are your hours?" boosts the
        # category=hours chunks alongside any doc that mentions "hours".
        tokenized = [
            _tokenize(f"{c.get('category', '')} {c['text']}")
            for c in self._chunks
        ]
        self._bm25 = BM25Okapi(tokenized)

    async def run(self, question: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        if self._bm25 is None:
            self._build_index()
        assert self._bm25 is not None

        q_tokens = _query_tokens(question)
        if not q_tokens:
            scores = [0.0] * len(self._chunks)
        else:
            scores = list(self._bm25.get_scores(q_tokens))

        ranked = sorted(
            range(len(self._chunks)), key=lambda i: scores[i], reverse=True
        )[:_TOP_K]

        max_score = max(scores) if scores else 0.0
        sources: list[dict[str, Any]] = []
        for idx in ranked:
            raw = float(scores[idx])
            normalized = round(raw / max_score, 4) if max_score > 0 else 0.0
            chunk = self._chunks[idx]
            sources.append(
                {
                    "chunk_id": chunk["id"],
                    "text": chunk["text"],
                    "category": chunk.get("category", ""),
                    "score": normalized,
                    "raw_bm25": round(raw, 4),
                }
            )

        answer = await self._synthesize(question, sources)
        return {
            "answer": answer,
            "sources": sources,
            "_elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    @staticmethod
    async def _synthesize(question: str, sources: list[dict[str, Any]]) -> str:
        # No follow-up promises here: an info-only call sends no alert, so
        # nobody would actually follow up.
        if not sources or all(s["raw_bm25"] == 0 for s in sources):
            return "I don't have that detail in front of me right now."

        context_block = "\n".join(
            f"[{s['chunk_id']} | {s['category']}] {s['text']}" for s in sources
        )
        biz = config.business()
        where = f" in {biz['location']}" if biz.get("location") else ""
        system = (
            f"You are the knowledge-base voice for {biz['business_name']}{where}. "
            "Answer the caller's question using ONLY the context chunks below. "
            "Answer every part of a multi-part question that the chunks cover. "
            "If the chunks don't contain an answer, say you don't have that "
            "detail in front of you. Do not promise that anyone will follow up, "
            "call back, or come out. "
            "DO NOT say you'll transfer the caller, do not mention a "
            "representative or teammate they'll speak to next — you are the "
            "only voice the caller hears. Keep replies short, 1 to 3 sentences. "
            "Do not invent prices, hours, ZIPs, or policies. Do not cite chunk ids."
        )
        prompt = f"Context:\n{context_block}\n\nCaller question:\n{question}"
        return await llm_client.generate(
            prompt=prompt,
            system=system,
            max_output_tokens=400,
            temperature=0.2,
            model=llm_client.fast_model(),
        )
