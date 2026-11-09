# Vynexa — Completion Brief (Week 1: make it sellable + glass UI)

> **How to use:** Paste this into Claude Code (or Cursor) at the root of the Vynexa repo.
> This brief **replaces** the old `YVNEXA_GUI_BRIEF.md`.
>
> **Rules for the coding agent:**
> 1. **Read the codebase first.** If a file name, field name or function in this brief doesn't match the real code, follow the real code and tell me what you changed.
> 2. Work **phase by phase, in order**. After each phase, run the tests and the "Done when" checks, give me a short summary, and **stop** until I say continue.
> 3. Changes to the `/api/process` result contract are **additive only**. Never remove or rename existing fields.
> 4. The product name is **Vynexa** everywhere. Replace any "Yvnexa" or "FrontDesk AI" strings in UI, titles and docs.
> 5. No mock data anywhere in the UI. Every value shown must come from a real API response.

---

## 0. Context: what changed and why

Vynexa was built as a course project (audience: a teacher). It is now being prepared as a **sellable AI receptionist for US home-service businesses (HVAC first)**. The new audiences are:

- **The business owner**, who needs to see calls handled, bookings made and emergencies escalated.
- **A 2-minute sales demo video**, which must show a call ending in a real booking or a real alert arriving on a phone.

The multi-agent pipeline stays (it's the "how it thinks" moment in a demo), but it moves behind a "Behind the scenes" view.

**Critical bug found in the current build (Figure 7 of the report):** on the emergency call, the Booking Agent returned *no open slots — booking not created*, but the caller-facing reply said a technician would be dispatched and would usually arrive within 90 minutes. Nothing was booked and nobody was alerted. **This must never happen again.** Phase 1 fixes it.

### Schedule
| Day | Phases |
|---|---|
| Monday | Phase 0 (foundation), Phase 1 (correctness), Phase 2 (alerts) |
| Tuesday | Phase 3 (glass UI), Phase 4 (deploy), record the demo video (section 6) |

### Out of scope this week (do NOT build)
Real phone number / telephony, multi-tenant accounts, Urdu or Spanish, payments, React rewrite, vector database, n8n changes.

---

## Phase 0 — Foundation (config, storage, cleanup)

### 0.1 Environment variables
- Load all secrets from environment variables. Create `.env.example` (committed) and make sure `.env` is in `.gitignore`.
- Grep the repo for API keys and remove any hard-coded ones.

```env
# LLM (OpenAI-compatible; Groq by default)
LLM_API_KEY=
LLM_BASE_URL=https://api.groq.com/openai/v1
LLM_MODEL=llama-3.3-70b-versatile
LLM_FALLBACK_MODEL=llama-3.1-8b-instant

# Notifications: console | twilio | whatsapp
NOTIFY_PROVIDER=console
OWNER_ALERT_TO=            # E.164, e.g. +923001234567 or +12145550100
DEMO_MODE=true             # when true, NEVER message caller-typed numbers (see 2.3)
DEMO_RECIPIENT=            # E.164; receives "caller" messages in demo mode

TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_FROM_NUMBER=

WHATSAPP_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=

ADMIN_PASSWORD=            # protects the Owner view + admin endpoints
DATABASE_PATH=data/vynexa.db
```

### 0.2 Business config
Move all business-specific values into `config/business.json`. Keep the existing technician names, ZIP list and city list from the current code.

```json
{
  "business_name": "BlueFlame HVAC",
  "tagline": "AI Receptionist · BlueFlame HVAC",
  "timezone": "America/Chicago",
  "hours": {
    "mon": ["08:00", "18:00"], "tue": ["08:00", "18:00"], "wed": ["08:00", "18:00"],
    "thu": ["08:00", "18:00"], "fri": ["08:00", "18:00"], "sat": ["09:00", "14:00"],
    "sun": null
  },
  "slot_minutes": 120,
  "booking_horizon_days": 7,
  "technicians": ["Mike", "Sarah", "Carlos"],
  "emergency_buffer_slots_per_day": 1,
  "emergency_callback_minutes": 15,
  "emergency_phone": "+1 214 555 0100",
  "avg_job_value_usd": 350,
  "service_zips": ["75201", "75202"],
  "service_cities": ["Dallas", "Plano", "Frisco", "Richardson"]
}
```

All code reads business values from this file. No hard-coded "BlueFlame" strings anywhere except this file and the knowledge base.

### 0.3 SQLite storage
Replace `calendar.json` writes with SQLite (Python stdlib `sqlite3`, one file at `DATABASE_PATH`). Keep `knowledge_base.json` as is (it's content, not state).

```sql
CREATE TABLE IF NOT EXISTS bookings (
  id            TEXT PRIMARY KEY,           -- BK-XXXX
  technician    TEXT NOT NULL,
  slot_start    TEXT NOT NULL,              -- ISO 8601, UTC
  slot_end      TEXT NOT NULL,
  is_emergency  INTEGER NOT NULL DEFAULT 0,
  customer_name TEXT, phone TEXT, address TEXT, problem TEXT,
  status        TEXT NOT NULL DEFAULT 'confirmed',
  created_at    TEXT NOT NULL,
  UNIQUE (technician, slot_start)           -- prevents double booking
);

CREATE TABLE IF NOT EXISTS calls (
  id            TEXT PRIMARY KEY,
  session_id    TEXT, created_at TEXT NOT NULL,
  caller_name   TEXT, phone TEXT, address TEXT, problem TEXT,
  intent        TEXT, urgency TEXT, outcome TEXT,
  booking_id    TEXT, after_hours INTEGER DEFAULT 0,
  final_reply   TEXT, transcript_json TEXT, result_json TEXT,
  elapsed_ms    INTEGER
);

CREATE TABLE IF NOT EXISTS notifications (
  id TEXT PRIMARY KEY, call_id TEXT, created_at TEXT NOT NULL,
  channel TEXT, recipient TEXT, purpose TEXT, body TEXT,
  status TEXT,                              -- sent | failed | skipped
  provider_id TEXT, error TEXT
);
```

Every processed turn writes or updates its `calls` row. Inserting a booking that conflicts on `UNIQUE(technician, slot_start)` must be caught. The agent then tries the next free slot, or returns `NO_SLOTS_AVAILABLE`.

### 0.4 Cleanup
- Remove the **Backend dropdown** (Python/n8n) from the UI. The app runs on the Python pipeline only.
- Move the n8n workflow JSON files to `archive/n8n/` (kept for the course record, not used at runtime).
- Remove the theme toggle (the new UI is a single dark-glass theme).
- Protect or remove `/api/llm-test` (admin-only).
- LLM client: on HTTP 429 or 5xx, retry with backoff (max 2), then switch to `LLM_FALLBACK_MODEL`. If everything fails, the turn ends with outcome `needs_human` (see 1.3), and the app must not crash.

**Done when:** the app starts using only `.env` and `config/business.json`; `git grep` finds no API keys; a booking survives a server restart; the n8n dropdown is gone.

---

## Phase 1 — Correctness (the receptionist must never lie)

### 1.1 Rolling calendar
Replace fixed-date slots with **generated slots**:

- Build slots for the next `booking_horizon_days`, starting **now** in the business `timezone`, using `zoneinfo`, from `hours` and `slot_minutes`, for each technician.
- Availability = generated slots − rows in `bookings` − slots that already started.
- Keep `emergency_buffer_slots_per_day` per day **only for emergencies**. Non-emergency bookings can't take the last N same-day slots; emergencies can.
- Urgent/emergency: prefer today, then tomorrow morning.
- Store UTC in the database. Display in the business timezone (e.g. "Today 2:00 PM CT").

**Done when:** on any date you run it, availability returns future slots; no slot in the past is ever offered; a test that books the same tech+slot twice at the same time produces exactly one booking.

### 1.2 Outcome is decided by code, not the LLM
Add a deterministic function `decide_outcome(triage, booking, knowledge, alerts)` in `backend/outcome.py`. Its result goes into the contract as `outcome`. The LLM only *phrases* the reply. It never decides what happened.

| Situation | `outcome` |
|---|---|
| Booking intent, booking `status == confirmed` | `booked` |
| Emergency, not booked, owner alert **sent** | `escalated` |
| Emergency, not booked, owner alert **failed** | `escalated_alert_failed` |
| Booking intent, address outside service area | `out_of_area` |
| Booking intent, no slots (non-emergency) | `callback_requested` (owner alerted, normal priority) |
| Booking intent, missing name/phone/address | `needs_info` |
| Questions only, answered from knowledge base | `info_only` |
| LLM error, low confidence, or caller asks for a person | `needs_human` |

Also compute `after_hours: true/false` from the business hours, for stats.

### 1.3 Grounded reply: allowed claims + guard + safe templates
1. **Allowed claims:** pass the synthesis prompt an explicit list of facts it may state, built from real tool results only. Examples: `booked_slot`, `technician`, `confirmation_id`, `in_service_area`, `alert_sent`, `callback_minutes` (only if `alert_sent`), plus the knowledge-base answer. The prompt says it may **only** promise things on that list.
2. **Guard:** after generation, run `check_reply(reply, outcome)`. If `outcome != "booked"` and the reply matches a commitment pattern, regenerate **once** with a stricter prompt. If it still fails, use the safe template. Start with these patterns and tune them with tests:
   ```python
   COMMITMENT_PATTERNS = [
       r"\bdispatch(ed|ing)?\b", r"\bon (the|their|his|her) way\b",
       r"\b(you'?re|you are|is|been) (booked|scheduled)\b",
       r"\bappointment (is|has been) (set|confirmed|booked)\b",
       r"\bconfirmation (number|id|code)\b",
       r"\bwithin \d+\s*(min|mins|minutes|hours?)\b",   # allowed only if alert_sent → callback_minutes
   ]
   ```
   The `within N minutes` pattern is allowed only when it equals `emergency_callback_minutes` **and** `alert_sent` is true.
3. **Safe templates** in `backend/reply_templates.py`, one per outcome. They're filled only from real data and used as the fallback. Examples:
   - `escalated`: "I'm treating this as an emergency, {name}. I couldn't find an open slot, so I've alerted our on-call technician directly. They'll call you back at {phone} within {callback_minutes} minutes."
   - `escalated_alert_failed`: "I'm treating this as an emergency, {name}, but I couldn't reach our technician automatically. Please call our emergency line now at {emergency_phone}."
   - `needs_human`: "I'm having trouble on my end, so I've asked a team member to call you back at {phone} as soon as possible."
4. Put the guard result in the contract: `guard: {checked: true, regenerated: bool, used_template: bool}`.

**Done when (pytest):**
- Emergency + no slots → reply never contains a commitment pattern; outcome is `escalated`; a notification row with `purpose=owner_emergency` and `status=sent` exists (console provider is fine).
- Emergency + slot available → `booked` today with the emergency buffer slot.
- FAQ-only → `info_only`, no booking, no alert.
- LLM failure (mock the client to raise) → `needs_human`, template reply, owner alerted.
- The guard has unit tests for positive and negative cases (e.g. "you're in our service area" must **not** trigger it).

---

## Phase 2 — Real alerts and confirmations

### 2.1 Notifier
Create `backend/notify/` with one interface and three providers, selected by `NOTIFY_PROVIDER`:
- `console`: logs the message, status `sent`. This is the default in dev and tests.
- `twilio`: SMS through the Twilio REST API.
- `whatsapp`: WhatsApp Cloud API (`POST https://graph.facebook.com/v{ver}/{PHONE_NUMBER_ID}/messages`).

Every send writes a `notifications` row and returns `{channel, recipient, purpose, status, provider_id, error}`. Normalize phone numbers to E.164 with the `phonenumbers` library (default region US). If a number can't be normalized, record status `skipped`.

### 2.2 When to send
| Event | To | Message |
|---|---|---|
| `booked` | caller | "BlueFlame HVAC: your appointment is confirmed for {slot}, technician {tech}. Ref {id}." |
| `booked` | owner | "New booking {id}: {name}, {address}, {problem}, {slot}, {tech}." |
| `escalated` | owner (on-call) | "🚨 EMERGENCY, no slot free: {name} {phone}, {address}, {problem}. Call back within {callback_minutes} min." |
| `callback_requested` / `needs_human` | owner | "Callback needed: {name} {phone}, {problem}." |

Owner alerts are sent **before** the reply is generated, so `alert_sent` is known when the allowed claims are built. Add `notifications: [...]` and `call_id` to the result contract.

### 2.3 Demo safety (important)
When `DEMO_MODE=true`, **never** message a number typed by a demo caller (e.g. "555-0123" could be a real person). Send "caller" messages to `DEMO_RECIPIENT` instead, and prefix the body with `[DEMO to {original}]`.

### 2.4 Provider notes (for me, not code)
- **Twilio:** trial accounts can only text verified numbers. Before texting real US customers, the number needs carrier registration (A2P 10DLC or toll-free verification). For the demo, text your own verified number.
- **WhatsApp Cloud API test number:** you can only message the numbers you add as test recipients. Free-form text only works within 24 hours after that recipient messages the business number; otherwise you need an approved template. For the demo, message the test number from your phone first.

**Done when:** with `NOTIFY_PROVIDER=whatsapp` or `twilio`, the emergency sample makes an alert arrive on my phone within a few seconds, and the routine-booking sample makes a confirmation arrive.

---

## Phase 3 — Glass UI redesign

Single static frontend served by FastAPI. Vanilla JS, **plain CSS with custom properties** (no Tailwind CDN, no build step, no frameworks). Font: Inter from Google Fonts, falling back to `system-ui`. Use tabular numbers for times and latencies.

### 3.1 Design concept: "BlueFlame glass"
Deep night-blue background with slowly drifting colour glows (cool cyan/blue/violet for "air", one warm flame-orange glow for "heat"). Frosted-glass cards float on top. Orange is reserved for urgency and emergencies.

### 3.2 Design tokens
```css
:root {
  /* background */
  --bg-0: #060A1A;  --bg-1: #0B1230;
  --glow-cyan: #06B6D4; --glow-blue: #2563EB; --glow-violet: #7C3AED; --glow-flame: #F97316;

  /* glass */
  --glass-bg: rgba(255,255,255,0.06);
  --glass-bg-strong: rgba(255,255,255,0.10);
  --glass-border: rgba(255,255,255,0.14);
  --glass-highlight: rgba(255,255,255,0.22);
  --glass-blur: 18px;
  --glass-shadow: 0 10px 40px rgba(2,6,23,0.45);

  /* text (body text must use --text-1 or --text-2; --text-3 only for small labels) */
  --text-1: #F8FAFC; --text-2: #CBD5E1; --text-3: #94A3B8;

  /* agents */
  --agent-triage: #FBBF24; --agent-knowledge: #22D3EE;
  --agent-booking: #34D399; --agent-orchestrator: #A78BFA;

  /* status */
  --ok: #34D399; --info: #38BDF8; --warn: #FB923C; --danger: #F87171; --muted: #94A3B8;

  /* actions: dark enough for white text to pass WCAG AA */
  --grad-primary: linear-gradient(135deg, #0E7490 0%, #2563EB 55%, #6D28D9 100%);
  --grad-danger:  linear-gradient(135deg, #C2410C 0%, #DC2626 100%);

  --radius-lg: 20px; --radius-md: 14px; --radius-pill: 999px;
}

body {
  color: var(--text-1);
  background:
    radial-gradient(40vw 40vw at 10% 10%, color-mix(in srgb, var(--glow-cyan) 35%, transparent), transparent 60%),
    radial-gradient(45vw 45vw at 90% 15%, color-mix(in srgb, var(--glow-violet) 35%, transparent), transparent 60%),
    radial-gradient(35vw 35vw at 70% 95%, color-mix(in srgb, var(--glow-flame) 22%, transparent), transparent 60%),
    radial-gradient(50vw 50vw at 20% 90%, color-mix(in srgb, var(--glow-blue) 30%, transparent), transparent 60%),
    linear-gradient(180deg, var(--bg-0), var(--bg-1));
  background-attachment: fixed;
}

.glass {
  background: var(--glass-bg);
  -webkit-backdrop-filter: blur(var(--glass-blur)) saturate(160%);
          backdrop-filter: blur(var(--glass-blur)) saturate(160%);
  border: 1px solid var(--glass-border);
  border-radius: var(--radius-lg);
  box-shadow: var(--glass-shadow), inset 0 1px 0 var(--glass-highlight);
}

@supports not ((backdrop-filter: blur(1px)) or (-webkit-backdrop-filter: blur(1px))) {
  .glass { background: rgba(15, 23, 42, 0.88); }
}
```

Rules:
- **Don't nest glass more than 2 levels deep.** Blur is expensive; inner items use `--glass-bg-strong` without their own `backdrop-filter`.
- The glows drift slowly (about 30s loop) by animating a fixed pseudo-element's `transform` only. Turn the animation off under `prefers-reduced-motion: reduce`.
- Pills and badges: tinted background (`color-mix(in srgb, <accent> 16%, transparent)`) with accent-coloured text and a 1px accent border at 35%.
- Visible focus ring on every interactive element: `outline: 2px solid var(--glow-cyan); outline-offset: 2px`.
- Check contrast for all text and buttons (WCAG AA: 4.5:1 for body text) and fix anything that fails.

### 3.3 Layout
**Header (glass bar, sticky):** logo mark (a small blue→violet gradient circle with a flame glyph) + **Vynexa** + tagline from config | tabs **Live Call** · **Owner** | green pulsing **● Live** dot.

**Tab 1 — Live Call (default; used in the demo video)**, at ≥1200px wide:
```
┌──────────────── header ────────────────────────────────────────────┐
│ CALL PANEL (400px, sticky) │ OUTCOME (wide, hero card)            │
│  Text / Voice toggle        ├──────────────────┬───────────────────┤
│  state chip: Listening /    │ CALL DETAILS     │ ALERTS SENT       │
│   Thinking / Speaking       │                  │                   │
│  transcript (bubbles)       ├──────────────────┴───────────────────┤
│  samples (4 chips)          │ BEHIND THE SCENES: agent stepper     │
│  input / Start Call button  │  Triage → Knowledge → Booking → Reply│
│  CALL FEED (this session)   │  [Expand] → 2×2 agent cards          │
└─────────────────────────────┴──────────────────────────────────────┘
```
Below 1024px, stack everything into one column (call panel first).

**Call panel**
- Segmented toggle: **Text / Voice** (active segment uses `--grad-primary`).
- State chip that shows `Listening…` (pulsing cyan ring), `Thinking…` (shimmer) or `Speaking…` (wave icon) based on the real voice/request state.
- Bubbles: Vynexa = glass-strong, left. Caller = `--grad-primary`, white text, right. The opening greeting comes from config: "Hi, I'm Vynexa. Thanks for calling {business_name}, how can I help you today?"
- Transcript container has `aria-live="polite"`.
- Sample chips (4): *Emergency: no AC, baby at home* · *Routine booking + pricing question* · *FAQ: pricing and service area* · *Out of area (Fort Worth 76102)*.
- Voice mode: big **Start Call** (`--grad-primary`) that turns into **End Call** (`--grad-danger`). Text mode: textarea + Send.
- Keep all existing voice behaviour exactly: speech-to-text, text-to-speech, mute mic while speaking, end-of-speech detection, auto-send.
- Call feed: one line per call this session (time · caller · outcome pill).

**Outcome (hero card)**
- Big status pill from `outcome` (from the server, never guessed in the frontend): `booked` → green "Booked" · `escalated` → flame "Emergency escalated" · `escalated_alert_failed` → red "Alert failed: call needed" · `callback_requested` → amber "Callback requested" · `out_of_area` → slate "Out of area" · `needs_info` → sky "Needs info" · `info_only` → sky "Answered" · `needs_human` → red "Needs human".
- One plain-language summary line.
- Four stat tiles: **Appointment** (slot or "—"), **Technician**, **Service area** (✓ ZIP / ✗), **Urgency**.
- Emergency callout strip (flame glow) only when urgency is emergency. The text must match the real outcome, e.g. "Emergency: no slot free, on-call technician alerted by WhatsApp at 11:42 PM".

**Alerts sent**: list of `notifications` from the response: channel icon, recipient (masked: `+1 •••• 0100`), purpose, status pill (sent/failed/skipped). If there are none: "No alerts needed for this call."

**Call details**: key-value list (caller, phone, address, problem, intent, urgency), plus "▸ Triage reasoning" expandable (Thought → Action → Observation from `triage_output.trace`).

**Behind the scenes**
- Compact horizontal stepper with 4 steps, each with an accent dot, state (idle/running/done/skipped/error) and latency.
- **Expand** reveals the 2×2 agent cards (Triage · ReAct, Knowledge · RAG, Booking · Tool-Use, Orchestrator · Planner-Router) with summary, metric bar and latency, as in the old brief.
- Metric bars show only real metrics, labelled honestly (e.g. Knowledge = "Top similarity 0.87", not "confidence"). If a metric doesn't exist, hide the bar.
- States: running = accent border glow pulse; done = ✓; skipped = 55% opacity + "Not used this call"; error = `--danger` border + message.
- Show the guard result in the Orchestrator card: "Reply checked ✓", or "Reply rewritten for accuracy" if `regenerated` / `used_template`.

**Tab 2 — Owner (password-protected)**
- On open, ask for the admin password. Keep it in a JS variable for the page session only (no localStorage).
- New endpoints (Bearer `ADMIN_PASSWORD`): `GET /api/admin/stats?range=today|7d`, `GET /api/admin/calls?limit=50`, `GET /api/admin/calls/{id}`.
- Stat tiles: **Calls handled**, **Bookings**, **Emergencies escalated**, **After-hours calls**, **Est. revenue captured** (= bookings × `avg_job_value_usd`, always labelled "estimate").
- Calls table: time (business TZ) · caller · problem · outcome pill · appointment. Clicking a row opens a glass side drawer with the full transcript and the alerts sent.
- Empty state: "No calls yet today. Calls will appear here as Vynexa answers them."

### 3.4 Data binding
- All values come from the real `/api/process` and `/api/admin/*` responses: `final_reply`, `plan`, `outcome`, `after_hours`, `guard`, `notifications`, `call_id`, `triage_output` (`intent`, `urgency`, `entities`, `trace`), `knowledge_output` (`answer`, `sources`), `booking_output` (`booking_status`, `confirmation_id`, `slot`, `technician`, `tool_calls`), `timings`, `elapsed_ms`.
- Missing field → hide that element. Never fill in a made-up value.

**Done when:** all 4 samples render correctly in Chrome (the Web Speech recognition API isn't available in Firefox, so the demo runs in Chrome); the layout works at 1440px, 1024px and 390px wide; no console errors; contrast checks pass; reduced motion turns off the animated glows.

---

## Phase 4 — Deploy

- Add a `Dockerfile` (python:3.12-slim, uvicorn, non-root user) and run instructions in `README.md`.
- Deploy to any host that runs a Docker container with a **persistent disk** for `data/vynexa.db` (e.g. Railway, Render, Fly.io). **Avoid plans where the server sleeps:** a 30-second cold start ruins a live demo.
- **HTTPS is required**: browsers only allow microphone access on secure pages.
- Rate limit `POST /api/process` to about 20 requests/minute per IP (protects the LLM quota on a public URL).
- `GET /api/health` returns `{ok, db, llm_configured, notify_provider}` (no secrets).

**Done when:** the public HTTPS URL works on my phone and laptop, voice works in Chrome, and data survives a redeploy.

---

## 5. Final acceptance checklist
- [ ] Emergency, no slot → honest reply, outcome `escalated`, alert arrives on my phone.
- [ ] Emergency, slot free → booked today, confirmation arrives, owner notified.
- [ ] Routine booking + pricing question → booked + price answered from the knowledge base.
- [ ] Out-of-area → polite decline, no booking, no false promise.
- [ ] LLM down → `needs_human` template, owner alerted, no crash.
- [ ] No double booking under 2 simultaneous requests.
- [ ] Owner view shows today's calls and stats after a page refresh.
- [ ] No secrets in the repo; `DEMO_MODE` never messages caller-typed numbers.
- [ ] All pytest tests pass.

## 6. Demo video script (2 minutes, record after Phase 4)
1. **0:00–0:15**: "HVAC companies miss calls while techs are on jobs. Vynexa answers every one." Show the Live Call screen.
2. **0:15–0:45**: Routine booking by voice. Show the confirmation arriving on the phone (screen-record the phone, or hold it up to the camera).
3. **0:45–1:20**: Emergency (no AC, baby at home). Show the flame "Emergency escalated" card and the WhatsApp/SMS alert arriving on the phone.
4. **1:20–1:40**: Open **Behind the scenes**: "four AI agents check every answer before Vynexa speaks."
5. **1:40–2:00**: Owner tab: calls handled, bookings, estimated revenue captured. End with the offer: "Free 2-week pilot."
