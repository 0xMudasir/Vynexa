"""
Build the Vynexa — AI Front-Desk Receptionist project report (.docx).

Mirrors the structure and professional styling of the reference report but is
written entirely from THIS project's real source code, data, and screenshots.
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "report_assets"
SHOTS = Path(r"C:\Users\Ya Bala\Pictures\Screenshots")
OUT = ROOT / "Vynexa_Project_Report.docx"

# ---- palette
NAVY = RGBColor(0x1F, 0x38, 0x64)
GREEN = RGBColor(0x16, 0xA3, 0x4A)
TEAL = RGBColor(0x0E, 0x74, 0x90)
GREY = RGBColor(0x47, 0x55, 0x69)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
NAVY_HEX = "1F3864"
GREEN_HEX = "16A34A"
CODE_FILL = "F1F3F5"
TBL_HEADER_FILL = "1F3864"
TBL_ALT_FILL = "EEF2F7"

IMG = {
    "dash_idle": SHOTS / "Screenshot 2026-05-31 232134.png",
    "dash_live": SHOTS / "Screenshot 2026-05-31 232152.png",
    "api": SHOTS / "Screenshot 2026-05-31 221154.png",
    "n8n_native": SHOTS / "Screenshot 2026-05-31 232020.png",
    "n8n_proxy": SHOTS / "Screenshot 2026-05-31 232055.png",
    "n8n_both": SHOTS / "Screenshot 2026-05-31 232106.png",
    "arch": ASSETS / "architecture.png",
}

doc = Document()

# ---------------------------------------------------------------- base styles
normal = doc.styles["Normal"]
normal.font.name = "Calibri"
normal.font.size = Pt(11)
normal.font.color.rgb = RGBColor(0x20, 0x20, 0x20)
pf = normal.paragraph_format
pf.space_after = Pt(6)
pf.line_spacing = 1.15

# Page margins
for section in doc.sections:
    section.top_margin = Inches(1.0)
    section.bottom_margin = Inches(1.0)
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)

USABLE_W = Inches(6.5)


# ---------------------------------------------------------------- helpers
def _shade(cell, hex_fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def _set_cell_margins(cell, top=60, bottom=60, left=100, right=100):
    tcPr = cell._tc.get_or_add_tcPr()
    m = OxmlElement("w:tcMar")
    for tag, val in (("top", top), ("bottom", bottom), ("start", left), ("end", right)):
        e = OxmlElement(f"w:{tag}")
        e.set(qn("w:w"), str(val))
        e.set(qn("w:type"), "dxa")
        m.append(e)
    tcPr.append(m)


def _outline(p, level):
    pPr = p._p.get_or_add_pPr()
    ol = OxmlElement("w:outlineLvl")
    ol.set(qn("w:val"), str(level))
    pPr.append(ol)


def heading1(num, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(16)
    p.paragraph_format.space_after = Pt(4)
    p.paragraph_format.keep_with_next = True
    if num:
        _outline(p, 0)
    r = p.add_run(f"{num}  {text}" if num else text)
    r.font.size = Pt(16)
    r.font.bold = True
    r.font.color.rgb = NAVY
    r.font.name = "Calibri"
    # bottom border
    pPr = p._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "8")
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), NAVY_HEX)
    pbdr.append(bottom)
    pPr.append(pbdr)
    return p


def heading2(text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    _outline(p, 1)
    r = p.add_run(text)
    r.font.size = Pt(13)
    r.font.bold = True
    r.font.color.rgb = GREEN
    return p


def heading3(text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    _outline(p, 2)
    r = p.add_run(text)
    r.font.size = Pt(11.5)
    r.font.bold = True
    r.font.color.rgb = NAVY
    return p


def body(runs, space_after=6, align=None):
    """runs: str OR list of (text, {bold,italic,mono,color})."""
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(space_after)
    if align:
        p.alignment = align
    if isinstance(runs, str):
        runs = [(runs, {})]
    for text, fmt in runs:
        r = p.add_run(text)
        if fmt.get("bold"):
            r.font.bold = True
        if fmt.get("italic"):
            r.font.italic = True
        if fmt.get("mono"):
            r.font.name = "Consolas"
            r.font.size = Pt(10)
        if fmt.get("color"):
            r.font.color.rgb = fmt["color"]
        if fmt.get("size"):
            r.font.size = Pt(fmt["size"])
    return p


def bullet(runs, level=0):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(2)
    if level:
        p.paragraph_format.left_indent = Inches(0.5 + 0.25 * level)
    if isinstance(runs, str):
        runs = [(runs, {})]
    for text, fmt in runs:
        r = p.add_run(text)
        if fmt.get("bold"):
            r.font.bold = True
        if fmt.get("mono"):
            r.font.name = "Consolas"
            r.font.size = Pt(10)
    return p


def numbered(text):
    p = doc.add_paragraph(style="List Number")
    p.paragraph_format.space_after = Pt(2)
    p.add_run(text)
    return p


def code_block(code):
    """One-cell shaded table with monospace text."""
    t = doc.add_table(rows=1, cols=1)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = t.cell(0, 0)
    _shade(cell, CODE_FILL)
    _set_cell_margins(cell, top=80, bottom=80, left=140, right=140)
    cell.width = USABLE_W
    cell.paragraphs[0].text = ""
    first = True
    for line in code.split("\n"):
        p = cell.paragraphs[0] if first else cell.add_paragraph()
        first = False
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.0
        r = p.add_run(line if line else " ")
        r.font.name = "Consolas"
        r.font.size = Pt(9.5)
        r.font.color.rgb = RGBColor(0x16, 0x2A, 0x3F)
    # thin border
    tblPr = t._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "single")
        e.set(qn("w:sz"), "4")
        e.set(qn("w:color"), "D0D7DE")
        borders.append(e)
    tblPr.append(borders)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def make_table(headers, rows, widths=None, alt=True):
    t = doc.add_table(rows=1, cols=len(headers))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.style = "Table Grid"
    t.autofit = False
    hdr = t.rows[0].cells
    for i, h in enumerate(headers):
        _shade(hdr[i], TBL_HEADER_FILL)
        _set_cell_margins(hdr[i])
        p = hdr[i].paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(h)
        r.font.bold = True
        r.font.color.rgb = WHITE
        r.font.size = Pt(10.5)
    for ri, row in enumerate(rows):
        cells = t.add_row().cells
        for ci, val in enumerate(row):
            _set_cell_margins(cells[ci])
            if alt and ri % 2 == 1:
                _shade(cells[ci], TBL_ALT_FILL)
            p = cells[ci].paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            # support (text, {mono/bold}) tuples
            if isinstance(val, tuple):
                text, fmt = val
            else:
                text, fmt = val, {}
            r = p.add_run(text)
            r.font.size = Pt(10)
            if fmt.get("bold") or ci == 0 and fmt.get("first_bold", False):
                r.font.bold = True
            if fmt.get("mono"):
                r.font.name = "Consolas"
                r.font.size = Pt(9.5)
            if fmt.get("color"):
                r.font.color.rgb = fmt["color"]
    if widths:
        for row in t.rows:
            for ci, w in enumerate(widths):
                row.cells[ci].width = w
    doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return t


def figure(img_key, caption, width=USABLE_W):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run()
    path = IMG[img_key]
    run.add_picture(str(path), width=width)
    # border around image paragraph via run? Simpler: caption below
    cap = doc.add_paragraph()
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.paragraph_format.space_after = Pt(10)
    r = cap.add_run(caption)
    r.font.italic = True
    r.font.size = Pt(9.5)
    r.font.color.rgb = GREY


def page_break():
    doc.add_page_break()


def add_toc():
    p = doc.add_paragraph()
    run = p.add_run()
    fldChar = OxmlElement("w:fldChar")
    fldChar.set(qn("w:fldCharType"), "begin")
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = 'TOC \\o "1-3" \\h \\z \\u'
    fldSep = OxmlElement("w:fldChar")
    fldSep.set(qn("w:fldCharType"), "separate")
    placeholder = OxmlElement("w:r")
    pt = OxmlElement("w:t")
    pt.text = "Right-click and choose “Update Field” to build the table of contents."
    placeholder.append(pt)
    fldEnd = OxmlElement("w:fldChar")
    fldEnd.set(qn("w:fldCharType"), "end")
    run._r.append(fldChar)
    run._r.append(instr)
    run._r.append(fldSep)
    run._r.append(placeholder)
    run._r.append(fldEnd)


# ---------------------------------------------------------------- header/footer
def setup_header_footer(section, header_text):
    header = section.header
    header.is_linked_to_previous = False
    hp = header.paragraphs[0]
    hp.text = ""
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = hp.add_run(header_text)
    r.font.size = Pt(8.5)
    r.font.color.rgb = GREY
    # header bottom border
    pPr = hp._p.get_or_add_pPr()
    pbdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "4")
    bottom.set(qn("w:space"), "2")
    bottom.set(qn("w:color"), "BFC7D1")
    pbdr.append(bottom)
    pPr.append(pbdr)

    footer = section.footer
    footer.is_linked_to_previous = False
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fp.add_run("Page ")
    r.font.size = Pt(8.5)
    r.font.color.rgb = GREY
    fld1 = OxmlElement("w:fldSimple")
    fld1.set(qn("w:instr"), "PAGE")
    fp._p.append(fld1)


# ================================================================ COVER PAGE
title_p = doc.add_paragraph()
title_p.paragraph_format.space_before = Pt(90)
title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = title_p.add_run("GENERATIVE AI")
r.font.size = Pt(40)
r.font.bold = True
r.font.color.rgb = NAVY

sub = doc.add_paragraph()
sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
sub.paragraph_format.space_before = Pt(6)
r = sub.add_run("Lab Project")
r.font.size = Pt(20)
r.font.bold = True
r.font.color.rgb = GREEN

p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
r = p.add_run("Vynexa — AI Front-Desk Receptionist")
r.font.size = Pt(22)
r.font.bold = True
r.font.color.rgb = GREEN

p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_after = Pt(40)
r = p.add_run("A Multi-Agent Front-Desk for BlueFlame HVAC, Dallas")
r.font.size = Pt(13)
r.font.italic = True
r.font.color.rgb = GREY

def cover_line(label, value, value_bold=True, size=14):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(2)
    r = p.add_run(value)
    r.font.size = Pt(size)
    r.font.bold = value_bold
    r.font.color.rgb = NAVY

p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_before = Pt(30)
r = p.add_run("Prepared by")
r.font.size = Pt(13)
r.font.color.rgb = GREY
cover_line("", "MUDASIR SHAMSHAD", size=18)
cover_line("", "[Registration No.]", value_bold=False, size=12)
cover_line("", "[Class / Section]", value_bold=False, size=12)

p = doc.add_paragraph()
p.alignment = WD_ALIGN_PARAGRAPH.CENTER
p.paragraph_format.space_before = Pt(22)
r = p.add_run("Prepared for")
r.font.size = Pt(13)
r.font.color.rgb = GREY
cover_line("", "[Instructor Name]", size=14)

page_break()

# ================================================================ TOC
heading1("", "Table of Contents")
add_toc()
page_break()

# ---- header/footer applied to the (single) section, after the cover
setup_header_footer(doc.sections[0], "Vynexa — AI Front-Desk Receptionist · Project Report")

# ================================================================ 1. EXEC SUMMARY
heading1("1.", "Executive Summary")
body("Vynexa is a multi-agent AI front-desk receptionist that answers incoming "
     "calls for BlueFlame HVAC, a heating and air-conditioning company in Dallas, "
     "Texas. A caller speaks or types a request, and the system understands what "
     "they need, answers their questions from a company knowledge base, books an "
     "appointment when appropriate, and replies in one warm, natural, brand-voice "
     "message — while showing the full reasoning behind every decision.")
body("The system is built around four cooperating components, each implementing a "
     "distinct agentic design pattern. A Triage agent reads the caller message, a "
     "Knowledge agent retrieves grounded answers, a Booking agent executes a fixed "
     "tool sequence to schedule a technician, and an Orchestrator plans the route, "
     "dispatches the specialist agents, and synthesizes the final reply.")
body("To satisfy the brief's requirement of demonstrating both engineering "
     "principles and industry tooling, the pipeline is delivered twice: once as a "
     "custom Python backend (FastAPI) and once as a low-code n8n workflow. Both "
     "return the same structured result contract and are served to the same "
     "frontend, which switches between them through a single dropdown.")
body([("Headline outcomes:", {"bold": True})])
bullet([("Four agentic patterns", {"bold": True}),
        (" — ReAct (Triage), RAG (Knowledge), Tool-Use (Booking), and "
         "Planner-Router (Orchestrator) — each visible in the code and on the "
         "dashboard.", {})])
bullet([("Dual implementation", {"bold": True}),
        (" — a Python backend and an n8n workflow producing an identical result "
         "contract.", {})])
bullet([("Real-time, transparent reasoning", {"bold": True}),
        (" — every agent's output, confidence, timing, tool calls, and retrieved "
         "sources are shown live on an operator dashboard.", {})])
bullet([("Duplex voice + text intake", {"bold": True}),
        (" — a caller can speak and hear spoken replies using only free, "
         "in-browser speech technology, or type instead.", {})])
bullet([("Grounded, safe replies", {"bold": True}),
        (" — the receptionist never invents prices, slots, or confirmations; "
         "answers are grounded on retrieved knowledge and real tool results.", {})])

# ================================================================ 2. PROBLEM
heading1("2.", "Problem Statement and Motivation")
heading2("2.1 The Problem")
body("Small and mid-sized service businesses such as HVAC contractors lose "
     "real revenue at the front desk. Calls arrive while technicians are on jobs, "
     "after hours, or faster than a single receptionist can answer. The result is "
     "a familiar set of weaknesses:")
bullet("Missed and abandoned calls become missed bookings — and customers simply "
       "call the next company on the list.")
bullet("Routine questions (hours, pricing, service area, warranty) consume staff "
       "time that could go to scheduling real jobs.")
bullet("Urgency is judged inconsistently — a no-cooling call with an infant at "
       "home is an emergency, but a tired human under load can miss it.")
bullet("Booking details get mis-transcribed under pressure, and there is no "
       "automatic record of why a call was handled the way it was.")

heading2("2.2 The Motivation")
body("These weaknesses map cleanly onto what multi-agent AI does well. By "
     "splitting the receptionist's job into specialised reasoning steps — read "
     "and triage, answer from knowledge, and book through tools — each step can "
     "be handled by an agent built for exactly that purpose. The system answers "
     "instantly, stays consistent, and, crucially, shows its work: an operator "
     "can see why an intent was chosen, which knowledge chunks grounded an "
     "answer, and which tools produced a booking. Transparency is treated as a "
     "first-class feature, not an afterthought.")
body("A second motivation is trust. A front-desk agent that invents a "
     "confirmation number or quotes a price it cannot back up is worse than no "
     "agent at all. Vynexa is therefore engineered so the caller-facing reply is "
     "grounded strictly on retrieved facts and real tool outputs, and never "
     "claims a booking that did not actually happen.")

heading2("2.3 Scope")
make_table(
    ["In scope", "Out of scope"],
    [
        ["Voice and text caller intake", "Real telephony / PSTN integration"],
        ["Multi-agent triage, knowledge, booking", "Multi-language caller support"],
        ["FastAPI REST + an n8n workflow", "Authentication / user accounts"],
        ["JSON-file knowledge base and calendar", "Production-scale database & load balancing"],
        ["Optional Google Sheets booking log", "Native mobile applications"],
        ["Python and n8n implementations", "Payment processing"],
    ],
    widths=[Inches(3.25), Inches(3.25)],
)

# ================================================================ 3. OVERVIEW
heading1("3.", "System Overview")
body("At a high level the system has three layers: a frontend dashboard that "
     "captures input and visualises reasoning; a Python backend that runs the "
     "agent pipeline and serves the UI; and supporting services (the Groq LLM, "
     "JSON data files, and an optional Google Sheets log). The diagram below "
     "shows how these fit together and how a call flows through the agents.")
figure("arch", "Figure 1 — System architecture and the Planner-Router agent pipeline.")
body("The defining idea is the pipeline of specialist agents owned by the "
     "Orchestrator. A call enters at the top; Triage runs first; based on its "
     "output the Orchestrator dispatches the Knowledge and Booking agents in "
     "parallel; and a final synthesis step composes everything into one reply "
     "the caller actually hears. The agents own domain logic (what to decide); "
     "the Orchestrator owns flow control (when each agent runs).")

# ================================================================ 4. ARCH & PATTERNS
heading1("4.", "Architecture and Design Patterns")
body("The brief required at least three specialist agents, each implementing a "
     "different design pattern, plus one orchestrator. Vynexa delivers three "
     "specialist agents and one orchestrator — four distinct patterns in total. "
     "The table maps each component to its pattern; the sections that follow "
     "explain what each does, why the pattern fits, and how it appears in the code.")
make_table(
    ["Component", "Pattern", "Role in one sentence"],
    [
        ["Triage Agent", "ReAct", "Reasons about the caller message, acts via tools, observes, and concludes the intent and urgency."],
        ["Knowledge Agent", "RAG", "Retrieves the most relevant knowledge-base chunks and grounds the answer on them."],
        ["Booking Agent", "Tool-Use", "Executes a fixed function-calling sequence to check the area, find a slot, and book it."],
        ["Orchestrator", "Planner-Router", "Plans the route, dispatches agents in parallel, and synthesizes one reply."],
    ],
    widths=[Inches(1.5), Inches(1.4), Inches(3.6)],
)
body([("Guiding principle. ", {"bold": True}),
      ("Specialist agents own ", {}),
      ("domain logic", {"bold": True}),
      (" (what to decide) while the Orchestrator owns ", {}),
      ("flow control", {"bold": True}),
      (" (when each agent runs). This separation keeps the patterns distinct and "
       "the system easy to reason about.", {})])

heading2("4.1 ReAct — Triage Agent")
body([("File: ", {"bold": True}), ("backend/agents/triage_agent.py", {"mono": True})])
body([("What it does. ", {"bold": True}),
      ("Handles first contact. It extracts the caller's contact and problem "
       "details, classifies urgency on a four-level scale (low / medium / high / "
       "emergency), and reasons to a final structured conclusion: the intent and "
       "whether a knowledge lookup is needed.", {})])
body([("Why this pattern. ", {"bold": True}),
      ("Triage is a reason–act–observe loop: think about what is missing, act by "
       "calling tools, observe the results, then reason to a conclusion. That is "
       "the ReAct pattern. The two tools are independent, so they are dispatched "
       "concurrently in a single act-phase, keeping the agent to ~2 network "
       "round-trips while the emitted ", {}),
      ("trace", {"mono": True}),
      (" still records each ReAct step for inspection.", {})])
body([("How it shows in code. ", {"bold": True}),
      ("The act phase runs both tools together; a single decision call then "
       "produces the final answer:", {})])
code_block(
    "# ACT (concurrent): the two tools are independent\n"
    "ents_obs, urg_obs = await asyncio.gather(\n"
    "    entity_extractor.extract_entities(extract_source),\n"
    "    urgency_classifier.classify_urgency(caller_message),\n"
    "    return_exceptions=True,\n"
    ")\n"
    "# REASON -> FINAL ANSWER: one decision call for intent + lookup\n"
    "decision = await self._decide(caller_message, ents_obs, urgency, convo_block)\n"
    'result = {\"intent\": ..., \"urgency\": ..., \"entities\": {...},\n'
    '          \"needs_knowledge_lookup\": ..., \"trace\": trace}'
)

heading2("4.2 RAG — Knowledge Agent")
body([("File: ", {"bold": True}), ("backend/agents/knowledge_agent.py", {"mono": True})])
body([("What it does. ", {"bold": True}),
      ("Answers free-text questions (pricing, hours, service area, warranty, "
       "payment, policy) using a 38-chunk company knowledge base. It retrieves "
       "the top-3 most relevant chunks, then asks the LLM to answer using only "
       "those chunks — and to admit when the answer is not present.", {})])
body([("Why this pattern. ", {"bold": True}),
      ("Grounding a generated answer on retrieved documents is Retrieval-"
       "Augmented Generation. Retrieval uses ", {}),
      ("BM25 lexical scoring", {"bold": True}),
      (" (the rank-bm25 library) rather than vector embeddings: it is pure "
       "Python with zero model downloads, which made the system reliable to "
       "build and run. The RAG shape — pre-built index, retrieve top-K, ground "
       "the answer — is unchanged.", {})])
body([("How it shows in code. ", {"bold": True}),
      ("Every query is scored against the indexed chunks; the top-3 become the "
       "grounding context:", {})])
code_block(
    "q_tokens = _tokenize(question)\n"
    "scores = self._bm25.get_scores(q_tokens)\n"
    "ranked = sorted(range(len(self._chunks)),\n"
    "                key=lambda i: scores[i], reverse=True)[:_TOP_K]  # top-3\n"
    "# answer is grounded ONLY on the retrieved chunks\n"
    'context_block = \"\\n\".join(f\"[{s[chunk_id]}] {s[text]}\" for s in sources)'
)

heading2("4.3 Tool-Use — Booking Agent")
body([("File: ", {"bold": True}), ("backend/agents/booking_agent.py", {"mono": True})])
body([("What it does. ", {"bold": True}),
      ("Turns a triage output into a confirmed appointment by calling three "
       "tools in a strict order using Groq's OpenAI-compatible function-calling "
       "API: check the service area, get availability (preferring today for "
       "urgent calls), and create the booking. It returns OUT_OF_AREA or "
       "NO_SLOTS_AVAILABLE when those branches apply.", {})])
body([("Why this pattern. ", {"bold": True}),
      ("The agent does not reason freely — it executes a fixed, auditable "
       "sequence of registered tool calls and cannot freelance. That is the "
       "Tool-Use / Function-Calling pattern, chosen deliberately because booking "
       "must be predictable and grounded in real calendar state.", {})])
body([("How it shows in code. ", {"bold": True}),
      ("The tools are declared as JSON schemas the model must choose among:", {})])
code_block(
    "TOOL_SCHEMAS = [\n"
    '    {\"type\": \"function\", \"function\": {\"name\": \"is_in_service_area\", ...}},\n'
    '    {\"type\": \"function\", \"function\": {\"name\": \"get_availability\", ...}},\n'
    '    {\"type\": \"function\", \"function\": {\"name\": \"create_booking\", ...}},\n'
    "]\n"
    "# 1. is_in_service_area  -> if false: OUT_OF_AREA\n"
    "# 2. get_availability    -> if count==0: NO_SLOTS_AVAILABLE\n"
    "# 3. create_booking      -> CONFIRMED <confirmation_id>"
)

heading2("4.4 Planner-Router — Orchestrator")
body([("File: ", {"bold": True}), ("backend/orchestrator.py", {"mono": True})])
body([("What it does. ", {"bold": True}),
      ("Owns the whole flow. It always runs Triage first (PLAN); based on the "
       "triage output it decides which downstream agents to invoke and runs "
       "Booking and Knowledge in parallel (DISPATCH); then it prompts the LLM "
       "with all agent outputs to produce one warm, grounded receptionist reply "
       "(SYNTHESIZE).", {})])
body([("Why this pattern. ", {"bold": True}),
      ("With several agents and conditional routing, something must own flow "
       "control. Centralising it keeps the specialist agents simple and "
       "single-purpose. Routing is data-driven: the plan grows based on the "
       "caller's intent and whether a knowledge lookup is needed.", {})])
body([("How it shows in code. ", {"bold": True}),
      ("Triage first, then a conditional, parallel dispatch:", {})])
code_block(
    "plan = [\"triage\"]\n"
    "triage_output = await timed(\"triage\", self.triage.run(...))\n"
    "wants_booking   = intent in BOOKING_INTENTS and entities.get(\"address\")\n"
    "wants_knowledge = triage_output.get(\"needs_knowledge_lookup\")\n"
    "# DISPATCH: knowledge + booking concurrently\n"
    "results = await asyncio.gather(*(timed(n, c) for n, c in tasks))\n"
    "final_reply = await self._synthesize(... all agent outputs ...)"
)
body([("Grounding guarantee. ", {"bold": True}),
      ("The synthesis prompt forbids the model from claiming a booking unless "
       "the Booking result has status=confirmed, and forbids inventing "
       "technicians, times, or confirmation ids — they must be copied exactly "
       "from the tool output. This is the safety rule that makes the reply "
       "trustworthy.", {})])

# ================================================================ 5. TECH STACK
heading1("5.", "Technology Stack")
body("Every technology was chosen to be capable, modern, and — important for a "
     "student project — free to run.")
heading2("5.1 Backend")
make_table(
    ["Component", "Technology", "Why chosen"],
    [
        ["Web framework", "FastAPI", "Async, fast, automatic API docs, serves the static UI."],
        ["LLM provider", "Groq (free tier)", "Fast inference; llama-3.3-70b-versatile with 8b-instant fallback."],
        ["LLM SDK", "groq (OpenAI-compatible)", "Chat completions + function-calling tools API."],
        ["Retrieval", "rank-bm25", "Pure-Python lexical RAG with zero model downloads."],
        ["Validation", "Pydantic", "Declarative request/response schemas validated at runtime."],
        ["Data store", "JSON files", "Zero-setup knowledge base and calendar for a single instance."],
        ["Booking log", "Google Sheets (optional)", "One row per confirmed booking via an Apps Script webhook."],
    ],
    widths=[Inches(1.6), Inches(1.9), Inches(3.0)],
)
heading2("5.2 Frontend")
make_table(
    ["Component", "Technology", "Why chosen"],
    [
        ["Markup / logic", "Static HTML + vanilla JS", "No build step; loads instantly, served by FastAPI."],
        ["Styling", "Hand-written CSS", "Lightweight, responsive operator dashboard."],
        ["Voice input", "Web Speech API", "Free, in-browser speech-to-text."],
        ["Voice output", "speechSynthesis API", "Free, in-browser text-to-speech."],
    ],
    widths=[Inches(1.6), Inches(1.9), Inches(3.0)],
)
heading2("5.3 n8n and DevOps")
make_table(
    ["Component", "Technology", "Why chosen"],
    [
        ["Low-code workflow", "n8n (self-hosted)", "Visual alternative to the Python pipeline."],
        ["Default workflow", "Proxy to Python", "Rock-solid: forwards to the real pipeline via HTTP Request."],
        ["Native workflow", "Code + HTTP Request nodes", "Re-implements the agents inside n8n for the same result."],
        ["LLM in n8n", "Groq via HTTP Request", "Same model, native nodes avoid task-runner issues."],
    ],
    widths=[Inches(1.6), Inches(1.9), Inches(3.0)],
)

# ================================================================ 6. PYTHON IMPL
heading1("6.", "Python Implementation (Deliverable 1)")
heading2("6.1 Project Structure")
body("The backend is organised so that each responsibility lives in its own "
     "module. The key folders and files:")
bullet([("backend/agents/", {"mono": True}), ("  — the three specialist agents "
        "(triage, knowledge, booking).", {})])
bullet([("backend/tools/", {"mono": True}), ("  — entity extractor, urgency "
        "classifier, service-area, calendar, booking, and sheets logger.", {})])
bullet([("backend/orchestrator.py", {"mono": True}), ("  — the Planner-Router "
        "pipeline.", {})])
bullet([("backend/llm_client.py", {"mono": True}), ("  — the async Groq wrapper "
        "with model fallback.", {})])
bullet([("backend/models.py", {"mono": True}), ("  — Pydantic request/response "
        "schemas (the data contract).", {})])
bullet([("backend/main.py", {"mono": True}), ("  — FastAPI app, REST endpoints, "
        "and the static-frontend mount.", {})])
bullet([("backend/data/", {"mono": True}), ("  — knowledge_base.json (38 chunks) "
        "and calendar.json (slots).", {})])

heading2("6.2 REST Endpoints")
make_table(
    ["Endpoint", "Method", "Purpose"],
    [
        [("/api/health", {"mono": True}), "GET", "Health check."],
        [("/api/process", {"mono": True}), "POST", "End-to-end pipeline; returns the full result contract."],
        [("/api/agents/triage", {"mono": True}), "POST", "Run the Triage agent (ReAct) and return its trace."],
        [("/api/agents/knowledge", {"mono": True}), "POST", "Run the Knowledge agent (RAG) on a question."],
        [("/api/agents/booking", {"mono": True}), "POST", "Run the Booking agent (Tool-Use) on a triage output."],
        [("/api/sample-inputs", {"mono": True}), "GET", "Three preloaded caller messages for the UI."],
        [("/api/llm-test", {"mono": True}), "GET", "Round-trip a tiny prompt to confirm the LLM key works."],
    ],
    widths=[Inches(2.2), Inches(1.0), Inches(3.3)],
)

heading2("6.3 The Shared Data Contract")
body([("Both the Python and n8n versions return the same result object. This "
      "contract is the backbone of the project: because it is fixed, the "
      "frontend works unchanged against either backend. Its key fields are ", {}),
      ("final_reply", {"mono": True}), (", ", {}),
      ("plan", {"mono": True}), (" (the route taken), ", {}),
      ("triage_output", {"mono": True}), (", ", {}),
      ("knowledge_output", {"mono": True}), (", ", {}),
      ("booking_output", {"mono": True}), (", ", {}),
      ("timings", {"mono": True}), (" (per-phase offsets that prove the parallel "
      "dispatch), and ", {}),
      ("elapsed_ms", {"mono": True}), (".", {})])

heading2("6.4 The Tools Layer")
body("The specialist agents stay simple because the deterministic work lives in "
     "small, testable tools:")
bullet([("service_area_tool", {"mono": True}), ("  — checks a 5-digit ZIP "
        "against the Dallas list (75201, 75202, …) and recognises Plano, "
        "Frisco, and Richardson by name.", {})])
bullet([("calendar_tool", {"mono": True}), ("  — reads/writes calendar.json; "
        "returns available slots, today-first for urgent calls, and atomically "
        "holds a slot so it cannot be double-booked.", {})])
bullet([("booking_tool", {"mono": True}), ("  — holds the chosen slot, mints a "
        "BK-XXXX confirmation id, and returns the booking record.", {})])
bullet([("entity_extractor / urgency_classifier", {"mono": True}), ("  — the "
        "two ReAct tools the Triage agent calls (LLM with a JSON schema).", {})])

figure("api", "Figure 2 — Testing the pipeline directly: an FAQ-only call posted to "
       "the n8n webhook returns a grounded JSON final_reply (HTTP 200).")

# ================================================================ 7. FRONT DESK UI
heading1("7.", "The Voice & Text Front Desk")
body("The frontend is an operator dashboard. On the left a caller can type a "
     "message or use a duplex (two-way) voice call; the centre shows the four "
     "agent cards filling in live; and the right shows the outcome, the dispatch "
     "summary, and the full call details including the retrieved RAG sources. A "
     "Backend dropdown switches between the Python and n8n implementations.")
figure("dash_idle", "Figure 3 — The operator dashboard at rest: the four agent "
       "cards (ReAct · RAG · Tool-Use · Planner-Router) before a call begins.")
heading2("7.1 How a Turn Flows")
numbered("The caller speaks (Web Speech API converts speech to text) or types a "
         "message.")
numbered("The message is posted to /api/process with any prior turns of the call.")
numbered("Triage runs; the Orchestrator dispatches Knowledge and/or Booking in "
         "parallel; synthesis composes one reply.")
numbered("The reply text is shown and spoken back via the speechSynthesis API.")
numbered("Each agent card, the outcome panel, and the call-details panel update "
         "with confidence, timing, tool calls, and RAG similarity.")
heading2("7.2 Turn-Taking and Reliability")
body("Two practical issues had to be solved for the voice call to feel natural. "
     "First, the microphone must be muted while the AI is speaking, otherwise it "
     "transcribes the AI's own voice — a feedback loop. Second, the system must "
     "wait for the caller to finish a sentence rather than reacting to the first "
     "few words. Both are handled by strict turn-taking and end-of-speech "
     "detection in the browser; headphones during a demo remove any residual echo.")

# ================================================================ 8. N8N IMPL
heading1("8.", "n8n Implementation (Deliverable 2)")
body("The same agentic logic is also delivered as visual n8n workflows, showing "
     "that the design is independent of the platform that runs it. Two workflows "
     "ship in the repo.")
heading2("8.1 Default — Proxy Workflow")
body("The default workflow is a thin, rock-solid orchestration layer: it "
     "receives the call over a webhook and forwards it to the Python multi-agent "
     "pipeline, then returns the result. It returns the same response shape as "
     "POST /api/process, so the frontend's Backend dropdown flips between Python "
     "and n8n with no other changes.")
figure("n8n_proxy", "Figure 4 — The default n8n workflow: Webhook1 → Call Python "
       "Pipeline (HTTP) → Respond to Webhook1.")
heading2("8.2 Native — In-n8n Agents")
body("The native workflow genuinely re-implements the pipeline inside n8n, "
     "chaining the agent steps as Code and HTTP Request nodes:")
make_table(
    ["Node", "Type", "Function"],
    [
        ["Webhook", "Webhook", "Receives POST /webhook/frontdesk with the caller message."],
        ["Set Config", "Set", "Holds the Groq key, model, and base settings."],
        ["Triage Prepare Prompt", "Code (JS)", "Builds the triage prompt — the reactive step."],
        ["HTTP Request", "HTTP Request", "Calls the Groq API for triage."],
        ["Parse Triage Response", "Code (JS)", "Extracts intent, urgency, and entities."],
        ["Knowledge (RAG-BM25)", "Code (JS)", "Retrieves and grounds the answer on KB chunks."],
        ["Booking (Tool Use)", "Code (JS)", "Applies the service-area, slot, and booking logic."],
        ["Log to Sheet", "Code (JS)", "Records a confirmed booking row."],
        ["Prepare Synthesis Prompt", "Code (JS)", "Assembles the final synthesis prompt."],
        ["HTTP Request1", "HTTP Request", "Calls Groq again for the final reply."],
        ["Parse Final Reply", "Code (JS)", "Extracts the reply text and assembles the contract."],
        ["Respond to Webhook", "Respond", "Returns the identical result shape to the caller."],
    ],
    widths=[Inches(2.0), Inches(1.3), Inches(3.2)],
)
figure("n8n_native", "Figure 5 — The native n8n workflow: the full agent pipeline "
       "re-implemented as Code and HTTP Request nodes.")
body([("Key engineering detail. ", {"bold": True}),
      ("The LLM sometimes returns JSON wrapped in markdown code fences. The Code "
       "nodes strip the fences with a small regular expression before parsing, "
       "with a direct-parse fallback — mirroring the safeguard in the Python "
       "client. Native nodes (HTTP Request) run in n8n's main process, avoiding "
       "the task-runner timeouts that in-Code outbound calls can trigger.", {})])
figure("n8n_both", "Figure 6 — Both workflows in the n8n editor: the native "
       "pipeline (top) and the Python-proxy workflow (bottom).")

# ================================================================ 9. WALKTHROUGH
heading1("9.", "End-to-End Walkthrough: An Emergency Call")
body("This section traces a single call through the whole system. The sample "
     "caller is John Mitchell, whose AC has died with a baby at home on a "
     "100-degree day.")
heading2("9.1 Submitting the Call")
code_block(
    "curl -X POST http://localhost:8000/api/process \\\n"
    "  -H \"Content-Type: application/json\" \\\n"
    "  -d '{\"caller_message\": \"Hi this is John Mitchell, our AC died and we\n"
    "        have a baby at home. It is 100 degrees out. 4521 Oak Lane Dallas\n"
    "        75201, 555-0123.\"}'"
)
heading2("9.2 What Happens Inside")
numbered("Triage (ReAct) extracts name, phone, address, and problem; the urgency "
         "classifier flags emergency (no AC + infant in summer heat); intent = "
         "new_booking_emergency. Confidence ~96%.")
numbered("Orchestrator (Planner-Router) plans the route: triage → knowledge + "
         "booking → synthesize, and dispatches the two specialist agents in "
         "parallel.")
numbered("Knowledge (RAG) retrieves the top-3 chunks; the service-area chunk "
         "(kb_03) scores 1.00 similarity, confirming 75201 is in area.")
numbered("Booking (Tool-Use) checks the service area, gets availability "
         "(today-first for the emergency), and attempts to book the first slot.")
numbered("Synthesize composes one warm reply that acknowledges the emergency, "
         "confirms the address, and states the next step — grounded strictly on "
         "the tool results.")
heading2("9.3 The Result")
body("On the dashboard the four agent cards fill in live, the outcome panel "
     "flags the emergency priority and the in-area check, and the call-details "
     "panel lists the caller, intent, urgency, and the top-3 RAG sources. The "
     "whole pipeline completes in roughly 1.5 seconds.")
figure("dash_live", "Figure 7 — A completed emergency call: all four agents done "
       "(4/4), emergency priority flagged, service area 75201 confirmed, and the "
       "grounded reply shown to the caller.")

# ================================================================ 10. COMPLIANCE
heading1("10.", "Requirement Compliance")
make_table(
    ["Requirement", "How it is met"],
    [
        ["3+ specialist agents, distinct patterns", "Three specialist agents: ReAct (Triage), RAG (Knowledge), Tool-Use (Booking)."],
        ["One orchestrator", "Planner-Router Orchestrator (backend/orchestrator.py)."],
        ["Built twice (Python + n8n)", "FastAPI backend and two n8n workflows (proxy + native)."],
        ["REST endpoints", "POST /api/process plus per-agent and utility routes."],
        ["Working UI, no mock data", "Dashboard fed entirely by the live backend."],
        ["Per-agent outputs visible", "Agent cards show trace, confidence, tool calls, and RAG sources."],
        ["Same frontend for both backends", "Backend dropdown; both return an identical result contract."],
    ],
    widths=[Inches(2.6), Inches(3.9)],
)

# ================================================================ 11. CHALLENGES
heading1("11.", "Challenges and Solutions")
heading3("LLM provider blocked mid-build")
body("Gemini API access was blocked at the account level. The vendor was swapped "
     "to Groq (llama-3.3-70b-versatile), keeping the multi-agent architecture "
     "unchanged — only the model provider differs.")
heading3("Embedding downloads were unreliable")
body("Vector embeddings required a large one-time model download that the "
     "build environment could not complete reliably. Retrieval was switched to "
     "BM25 lexical scoring (rank-bm25) — pure Python, zero downloads — while "
     "keeping the RAG pattern intact.")
heading3("Free-form tool loops drifted")
body("A free tool-choosing triage loop re-requested tools it had already called, "
     "ballooning to 5–9 round-trips. Fixing the act phase to run both tools "
     "concurrently and follow with one decision call cut this to ~2 round-trips, "
     "faster and far more reliable, while still emitting a full ReAct trace.")
heading3("Keeping replies grounded")
body("An agent that invents a confirmation number is worse than none. The "
     "synthesis prompt enforces strict grounding: a booking may only be claimed "
     "when the tool result is status=confirmed, and technician, time, and "
     "confirmation id must be copied verbatim from that result.")
heading3("n8n task-runner timeouts")
body("Outbound Groq calls from inside n8n Code nodes made the task runner "
     "unresponsive on some installs. The default workflow forwards to the proven "
     "Python pipeline via native HTTP Request nodes; the native workflow remains "
     "available for demonstration.")

# ================================================================ 12. CONCLUSION
heading1("12.", "Conclusion and Future Work")
body("Vynexa demonstrates a complete multi-agent system in which four clearly "
     "delineated agentic patterns cooperate to solve a realistic problem: "
     "running a front desk for an HVAC company. Each pattern was chosen because "
     "it matches the nature of its sub-task — reasoning and acting to triage a "
     "call, retrieving to answer from knowledge, calling tools to book, and "
     "planning-and-routing to orchestrate the whole flow — and each is made "
     "visible in the code and in the system's live output. Building the pipeline "
     "twice, in Python and in n8n, shows that the agentic design is an "
     "architectural choice independent of the platform.")
body([("Future work", {"bold": True}),
      (" could include: real telephony so the agent answers an actual phone "
       "number; upgrading the JSON store to a database for concurrency; adding "
       "authentication and rate limiting; multi-language intake; a higher-quality "
       "voice service; and expanding the agent set (for example, a follow-up "
       "agent that texts the customer a confirmation and arrival window).", {})])

doc.save(str(OUT))
print(f"Saved: {OUT}")
