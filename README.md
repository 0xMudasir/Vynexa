# Vynexa — AI receptionist for home-service businesses

Vynexa answers every call for an HVAC company (the demo business is set in
`config/business.json`): it books jobs into a real calendar, answers questions from the
company's knowledge base, escalates emergencies to the on-call technician,
and texts the owner and the caller. It never promises anything it can't back
up: the outcome of a call is decided by code, and every reply is checked
before Vynexa speaks.

- **Live Call** tab: talk to Vynexa by voice (Chrome) or text, and watch the
  outcome, the alerts it sent, and the four agents behind the scenes.
- **Owner** tab (password): calls handled, bookings, emergencies, after-hours
  calls, estimated revenue, and every call's transcript and alerts.

![Vynexa Live Call screen with sample calls, the call outcome panel and the four agents](docs/images/live-call.png)

## Features

- **Voice or text calls:** speech recognition and spoken replies in Chrome or Edge, or a text chat.
- **Multi-agent pipeline:** a Triage agent (ReAct) routes each turn to a Knowledge agent (BM25 retrieval over the
  company's knowledge base) and a Booking agent (tool use), and a Reply step writes the answer.
- **Grounded replies:** the outcome of a call is decided by code, and a reply guard checks every answer against the
  claims it is allowed to make.
- **Real bookings:** a rolling calendar with an emergency buffer, service-area checks by ZIP code and city.
- **Owner alerts:** SMS through Twilio, WhatsApp, or console output for local runs.
- **Owner dashboard:** calls handled, bookings, emergencies, estimated revenue, full transcripts.
- **Production basics:** SQLite storage, per-IP rate limiting, Docker image, deploy configs for Render, Railway and
  Fly.io, and 217 tests that run without network or LLM calls.

## Tech stack

| Area | Tools |
|---|---|
| Backend | Python, FastAPI, uvicorn, Pydantic, httpx |
| AI | OpenAI-compatible LLM API (Groq by default), rank-bm25 retrieval |
| Storage | SQLite |
| Frontend | HTML, CSS and JavaScript with the Web Speech API |
| Alerts | Twilio SMS, WhatsApp |
| Delivery | Docker, Render, Railway, Fly.io, pytest |

## How it works

```
caller ─▶ Triage (ReAct) ─┬─▶ Knowledge (RAG, BM25)  ─┐
                          └─▶ Booking (tool use)     ─┤
                                                      ▼
           outcome decided by code ─▶ owner alerts ─▶ reply (allowed claims + guard)
```

| Piece | File |
|---|---|
| Orchestrator (planner-router) | `backend/orchestrator.py` |
| Outcome rules | `backend/outcome.py` |
| Reply grounding, guard, templates | `backend/reply.py`, `backend/reply_guard.py`, `backend/reply_templates.py` |
| Rolling calendar + emergency buffer | `backend/tools/calendar_tool.py` |
| SQLite storage | `backend/db.py` |
| SMS / WhatsApp / console alerts | `backend/notify/` (setup: [docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md)) |
| Business settings | `config/business.json` |
| Frontend (no build step) | `frontend/index.html`, `style.css`, `app.js` |

## Project structure

```
backend/        FastAPI app, orchestrator, agents, tools, reply guard, notifications
config/         business settings (business.json)
frontend/       static UI served by the backend
tests/          pytest suite (fake LLM, no network)
scripts/        test notification and report helpers
docs/           notification setup
```

## Run it locally

Needs Python 3.12+ (3.13 works).

```bash
python -m venv venv
venv/Scripts/python -m pip install -r requirements-dev.txt   # Windows
# source venv/bin/activate && pip install -r requirements-dev.txt   # macOS/Linux
cp .env.example .env        # then set LLM_API_KEY and ADMIN_PASSWORD
venv/Scripts/python -m uvicorn backend.main:app --reload
```

Open http://localhost:8000. Voice calls need Chrome or Edge (Firefox has no
speech recognition). Microphones only work on `localhost` or HTTPS.

Run the tests (no network, no LLM calls):

```bash
venv/Scripts/python -m pytest
```

## Configuration

- **Secrets and switches:** environment variables, documented in
  [.env.example](.env.example). Locally they come from `.env`; on a host, set
  them in the dashboard. Real environment variables win over `.env`.
- **Business details:** [config/business.json](config/business.json): name,
  hours, technicians, service ZIPs and cities, slot length, emergency buffer,
  callback minutes, average job value.

| Variable | Default | What it does |
|---|---|---|
| `LLM_API_KEY` | (required) | OpenAI-compatible key (Groq by default) |
| `LLM_MODEL` / `LLM_FALLBACK_MODEL` / `LLM_FAST_MODEL` | gpt-oss-120b / gpt-oss-20b / qwen3.8-27b | Reply + intent / fallback / internal steps |
| `ADMIN_PASSWORD` | (off) | Owner tab and admin endpoints are disabled until set |
| `DATABASE_PATH` | `data/vynexa.db` (`/data/vynexa.db` in Docker) | SQLite file |
| `NOTIFY_PROVIDER` | `console` | `console`, `twilio` or `whatsapp` |
| `DEMO_MODE` | `true` | Caller texts go to `DEMO_RECIPIENT`, never to a typed number |
| `RATE_LIMIT_PER_MINUTE` | `20` | Calls per minute per IP on `/api/process` (0 = off) |
| `TRUSTED_PROXY_HOPS` | `1` | Proxies in front of the app; set `0` if exposed directly |

## Run it in Docker

```bash
docker build -t vynexa .
docker run -p 8000:8000 --env-file .env -v vynexa-data:/data vynexa
```

The SQLite database lives in the `vynexa-data` volume, so it survives
container restarts and rebuilds. The app runs as an unprivileged user; the
entrypoint only uses root to make a freshly mounted volume writable.

## Deploy (public HTTPS URL)

Any host that runs a Docker container with a **persistent disk** works.
Three things matter for a live demo:

1. **Persistent disk at `/data`**: otherwise bookings and calls vanish on
   every redeploy.
2. **A plan that never sleeps**: a 30-second cold start ruins a demo.
3. **HTTPS**: browsers only allow the microphone on secure pages. All three
   hosts below give you HTTPS automatically.

Run **one** instance only: SQLite and the rate limiter live in one process.

Push the code to a GitHub repo first. `.env` and `data/` are git-ignored, so
secrets and local data stay on your machine.

### Render (Blueprint)
1. New + → **Blueprint** → pick the repo. Render reads `render.yaml`: a
   Docker web service on a paid plan (free services sleep and can't have
   disks) with a 1 GB disk at `/data`.
2. Fill in the secret env vars it asks for (`LLM_API_KEY`, `ADMIN_PASSWORD`, …).

### Railway
1. New Project → Deploy from GitHub repo. Railway builds the `Dockerfile`
   and uses `railway.json` (health check, one replica).
2. Add a **Volume** to the service mounted at `/data`.
3. Add the env vars from `.env.example` under **Variables**. Make sure the
   service isn't set to sleep when idle.
4. Settings → Networking → **Generate Domain** for the HTTPS URL.

### Fly.io
```bash
fly launch --no-deploy --copy-config      # choose a unique app name
fly volumes create vynexa_data --size 1 --region dfw
fly secrets set LLM_API_KEY=... ADMIN_PASSWORD=...
fly deploy
```
`fly.toml` keeps one machine always running and mounts the volume at `/data`.

### After deploying
- `https://<your-app>/api/health` should return
  `{"ok": true, "db": true, "llm_configured": true, "notify_provider": "..."}`.
- Open the URL on your phone and laptop; try a voice call in Chrome.
- Make a booking, redeploy, and check that it's still in the Owner tab.
- Send a test alert: `python scripts/send_test_notification.py` (on Railway
  or Render use the service's shell).

## API

| Method & path | Auth | Purpose |
|---|---|---|
| `POST /api/process` | public, rate-limited | One caller turn: `{caller_message, history, session_id}` → reply, outcome, alerts, agent outputs |
| `GET /api/health` | public | `{ok, db, llm_configured, notify_provider}` |
| `GET /api/config`, `GET /api/sample-inputs` | public | Business name/timezone, demo samples |
| `GET /api/admin/stats?range=today\|7d` | Bearer `ADMIN_PASSWORD` | Owner stats |
| `GET /api/admin/calls?range=…&limit=50`, `GET /api/admin/calls/{id}` | Bearer | Call list and detail |
| `GET /api/llm-test`, `POST /api/agents/{triage,knowledge,booking}` | Bearer | Debugging single agents |

## Demo script (2 minutes)

1. **0:00–0:15** "HVAC companies miss calls while techs are on jobs. Vynexa answers every one." Live Call screen.
2. **0:15–0:45** Routine booking by voice; the confirmation text arrives on the phone.
3. **0:45–1:20** Emergency (no AC, baby at home): flame "Emergency escalated" card, and the alert arrives on the phone.
4. **1:20–1:40** Open **Behind the scenes**: "four AI agents check every answer before Vynexa speaks."
5. **1:40–2:00** Owner tab: calls handled, bookings, estimated revenue. "Free 2-week pilot."

## Roadmap

- Answer real phone numbers through a telephony provider.
- Accounts for several businesses (multi-tenant).
- More languages, starting with Urdu and Spanish.
- A public demo deployment.

## License

Released under the [MIT License](LICENSE).

## Contact

Mudasir Ali · GitHub [@0xMudasir](https://github.com/0xMudasir)
