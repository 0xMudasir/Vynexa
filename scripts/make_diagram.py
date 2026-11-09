"""
Generate the system-architecture diagram (Figure 1) for the Vynexa report.

Draws the three-layer architecture and the Planner-Router agent pipeline,
mirroring the style of the reference report's Figure 1. Output is a high-DPI
PNG written next to this script under ../report_assets/architecture.png
"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

NAVY = "#1F3864"
GREEN = "#16A34A"
TEAL = "#0E7490"
AMBER = "#D97706"
PURPLE = "#7C3AED"
GREY = "#475569"
LIGHT = "#F1F5F9"

OUT = Path(__file__).resolve().parent.parent / "report_assets" / "architecture.png"
OUT.parent.mkdir(parents=True, exist_ok=True)


def box(ax, x, y, w, h, text, fill, edge=None, fc_text="white", fontsize=9,
        weight="bold", rounding=0.02):
    edge = edge or fill
    p = FancyBboxPatch(
        (x, y), w, h,
        boxstyle=f"round,pad=0.002,rounding_size={rounding}",
        linewidth=1.2, edgecolor=edge, facecolor=fill, mutation_aspect=1,
    )
    ax.add_patch(p)
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center",
            color=fc_text, fontsize=fontsize, weight=weight, wrap=True,
            linespacing=1.25)


def arrow(ax, x1, y1, x2, y2, color=GREY, style="-|>", lw=1.6, ls="-"):
    a = FancyArrowPatch(
        (x1, y1), (x2, y2), arrowstyle=style, mutation_scale=14,
        color=color, lw=lw, linestyle=ls, shrinkA=2, shrinkB=2,
    )
    ax.add_patch(a)


fig, ax = plt.subplots(figsize=(11, 6.4), dpi=200)
ax.set_xlim(0, 100)
ax.set_ylim(0, 64)
ax.axis("off")

# Title
ax.text(50, 61.5, "Vynexa — AI Front-Desk Receptionist · System Architecture",
        ha="center", va="center", fontsize=13, weight="bold", color=NAVY)

# ---- Left column: Caller input + Frontend
box(ax, 2, 47, 22, 9, "CALLER INPUT", NAVY, fontsize=9)
box(ax, 3.2, 48, 19.6, 3.1, "Voice call  ·  Web Speech API (STT/TTS)", "white",
    edge=NAVY, fc_text=NAVY, fontsize=7.5, weight="normal")
box(ax, 3.2, 51.4, 19.6, 3.1, "Text intake  ·  POST /api/process", "white",
    edge=NAVY, fc_text=NAVY, fontsize=7.5, weight="normal")

box(ax, 2, 20, 22, 22, "FRONTEND  (static HTML/JS/CSS)", NAVY, fontsize=8.5)
for i, label in enumerate([
    "Text + Voice panel",
    "Agent pipeline cards",
    "Outcome / dispatch panel",
    "Call details + RAG sources",
]):
    box(ax, 3.2, 21 + i * 4.4, 19.6, 3.6, label, "white", edge=NAVY,
        fc_text=NAVY, fontsize=7.5, weight="normal")

# ---- Center: Orchestrator + pipeline
box(ax, 30, 14, 40, 44, "", LIGHT, edge=NAVY)
ax.text(50, 55.2, "ORCHESTRATOR — Planner-Router", ha="center", va="center",
        fontsize=10, weight="bold", color=NAVY)
ax.text(50, 53.0, "plans the route · runs agents · synthesizes one reply",
        ha="center", va="center", fontsize=7.5, color=GREY)

# pipeline stages
box(ax, 33, 45.5, 34, 5.2,
    "1 · Triage Agent  —  ReAct\nextract entities + classify urgency → intent",
    AMBER, fontsize=8)

# parallel dispatch: knowledge + booking
box(ax, 33, 37.5, 16.2, 5.6,
    "2a · Knowledge\nRAG (BM25)\ntop-3 chunks", TEAL, fontsize=7.6)
box(ax, 50.8, 37.5, 16.2, 5.6,
    "2b · Booking\nTool-Use\narea→slots→book", GREEN, fontsize=7.6)
ax.text(50, 35.6, "dispatched in parallel  (asyncio.gather)",
        ha="center", va="center", fontsize=7, color=GREY, style="italic")

box(ax, 33, 28.0, 34, 5.2,
    "3 · Synthesize  —  one warm, grounded reply (Groq)", PURPLE, fontsize=8)
box(ax, 33, 20.5, 34, 5.0,
    "4 · Result contract → final_reply · plan ·\nagent outputs · timings",
    NAVY, fontsize=7.6)
box(ax, 33, 14.8, 34, 4.2,
    "Optional: log confirmed booking → Google Sheets", "white",
    edge=GREY, fc_text=GREY, fontsize=7.3, weight="normal")

# vertical arrows in pipeline
arrow(ax, 50, 45.5, 50, 43.4, color=NAVY)
arrow(ax, 50, 37.5, 50, 33.4, color=NAVY)
arrow(ax, 50, 28.0, 50, 25.7, color=NAVY)
arrow(ax, 50, 20.5, 50, 19.2, color=NAVY)

# caller -> frontend -> orchestrator
arrow(ax, 13, 47, 13, 42, color=GREY)            # caller input -> frontend
arrow(ax, 24, 31, 30, 36, color=GREY)            # frontend -> orchestrator (request)
arrow(ax, 30, 30, 24, 25, color=GREEN, style="-|>")  # reply back
ax.text(27.2, 34.2, "REST /\nwebhook", ha="center", va="center", fontsize=6.6,
        color=GREY)

# ---- Right column: supporting services
box(ax, 76, 47, 22, 8, "LLM PROVIDER\nGroq  ·  llama-3.3-70b\n(+8b-instant fallback)",
    NAVY, fontsize=7.8)
box(ax, 76, 36, 22, 8, "PYTHON BACKEND\nFastAPI  ·  async\nstatic UI server", NAVY,
    fontsize=7.8)
box(ax, 76, 25, 22, 8, "DATA (JSON files)\nknowledge_base · calendar", NAVY,
    fontsize=7.8)

# dashed links to LLM / data
arrow(ax, 67, 48, 76, 50, color=TEAL, style="-|>", ls=(0, (4, 3)))
arrow(ax, 67, 40, 76, 40, color=TEAL, style="-|>", ls=(0, (4, 3)))
arrow(ax, 67, 30, 76, 29, color=TEAL, style="-|>", ls=(0, (4, 3)))

# ---- Bottom: dual implementation
box(ax, 30, 6.5, 19.5, 5.2,
    "Deliverable 1 — Python\nFastAPI + agent classes", "white", edge=GREEN,
    fc_text=GREEN, fontsize=7.8)
box(ax, 50.5, 6.5, 19.5, 5.2,
    "Deliverable 2 — n8n\nproxy + native workflows", "white", edge=TEAL,
    fc_text=TEAL, fontsize=7.8)
arrow(ax, 40, 14.8, 40, 11.7, color=GREEN)
arrow(ax, 60, 14.8, 60, 11.7, color=TEAL)
ax.text(50, 3.6, "Same result contract  ·  same frontend  ·  switchable via Backend dropdown",
        ha="center", va="center", fontsize=7.6, color=GREY, style="italic")

plt.tight_layout(pad=0.4)
fig.savefig(OUT, bbox_inches="tight", facecolor="white")
print(f"wrote {OUT}")
