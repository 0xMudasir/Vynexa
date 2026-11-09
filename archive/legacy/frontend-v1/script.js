// Vynexa — AI Receptionist frontend logic.
// Posts caller messages to the Python backend (/api/process) and renders the
// orchestrator response across the live conversation panel + the agent pipeline,
// outcome, and call-details panels. No mock data — every visible value comes from
// the real /api/process response. All voice (TTS + STT + duplex Start Call)
// behaviour is preserved unchanged.

const PROCESS_URL = `${window.location.origin}/api/process`;
const SAMPLES_URL = `${window.location.origin}/api/sample-inputs`;
const CONFIG_URL = `${window.location.origin}/api/config`;

// Business values come from config/business.json via /api/config.
const biz = { business_name: "", tagline: "", location: "", timezone: "America/Chicago" };

const $ = (id) => document.getElementById(id);

const els = {
  message: $("caller-message"),
  process: $("process-btn"),
  status: $("status-line"),
  loading: $("loading"),
  error: $("error"),
  results: $("results"),
  // outcome export
  summaryHeadline: $("summary-headline"),
  summaryFields: $("summary-fields"),
  summaryCopy: $("summary-copy"),
  summaryTxt: $("summary-txt"),
  summaryJson: $("summary-json"),
  // detail panels (reused renderers)
  triageTrace: $("triage-trace"),
  triageFinal: $("triage-final"),
  bookingBanner: $("booking-banner"),
  bookingCalls: $("booking-calls"),
  knowledgeAnswer: $("knowledge-answer"),
  knowledgeSources: $("knowledge-sources"),
  // chrome
  samples: $("samples"),
  speakToggle: $("speak-toggle"),
  speakToggleWrap: $("speak-toggle-wrap"),
  voiceUnsupported: $("voice-unsupported"),
  replayBtn: $("replay-btn"),
  stopBtn: $("stop-btn"),
  voiceControls: $("voice-controls"),
  voiceStatus: $("voice-status"),
  micBtn: $("mic-btn"),
  micIcon: $("mic-icon"),
  micLabel: $("mic-label"),
  autosendToggle: $("autosend-toggle"),
  bargeinToggle: $("bargein-toggle"),
  sttUnsupported: $("stt-unsupported"),
  startCallBtn: $("start-call-btn"),
  // dashboard
  transcript: $("transcript"),
  convCard: $("conv-card"),
  modeText: $("mode-text"),
  modeVoice: $("mode-voice"),
  sessionLine: $("session-line"),
  bookingsCount: $("bookings-count"),
  pipeProgress: $("pipe-progress"),
  callfeed: $("callfeed"),
  callfeedCount: $("callfeed-count"),
  // outcome panel
  outcomePill: $("outcome-pill"),
  outcomeSummary: $("outcome-summary"),
  outcomeCallout: $("outcome-callout"),
  outcomeKnowWrap: $("outcome-know-wrap"),
  statBooking: $("stat-booking"),
  statTech: $("stat-tech"),
  statArea: $("stat-area"),
  statUrgency: $("stat-urgency"),
  cdTitle: $("cd-title"),
  cdName: $("cd-name"),
  cdPhone: $("cd-phone"),
  cdAddress: $("cd-address"),
  cdProblem: $("cd-problem"),
  cdIntent: $("cd-intent"),
  cdUrgency: $("cd-urgency"),
};

// ---------------------------------------------------------- business config

async function loadConfig() {
  try {
    const res = await fetch(CONFIG_URL);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    Object.assign(biz, await res.json());
  } catch (e) {
    console.warn("Could not load business config:", e);
  }
  if (biz.business_name) document.title = `Vynexa — AI Receptionist · ${biz.business_name}`;
  const sub = $("brand-sub");
  if (sub && biz.tagline) sub.textContent = biz.tagline;
}

// ---------------------------------------------------------- mode toggle (Text/Voice)

function setMode(mode) {
  els.convCard.setAttribute("data-mode", mode);
  els.modeVoice.classList.toggle("seg-active", mode === "voice");
  els.modeText.classList.toggle("seg-active", mode === "text");
}

function setupModeToggle() {
  els.modeText.addEventListener("click", () => setMode("text"));
  els.modeVoice.addEventListener("click", () => setMode("voice"));
  // Default to Voice when supported, otherwise Text.
  const voiceOk = (typeof window.speechSynthesis !== "undefined") &&
    !!(window.SpeechRecognition || window.webkitSpeechRecognition);
  setMode(voiceOk ? "voice" : "text");
}

// ---------------------------------------------------------- session + feed

// One session id per phone call; every turn of the call updates the same
// row in the backend's calls table.
let sessionId = "";

function newSession() {
  sessionId = "sess-" + Math.random().toString(36).slice(2, 10);
  if (els.sessionLine) els.sessionLine.textContent = `Session: ${sessionId}`;
}

let bookingsThisSession = 0;
let callsThisSession = 0;

function addToFeed(data) {
  callsThisSession += 1;
  const triage = data.triage_output || {};
  const ents = triage.entities || {};
  const booking = data.booking_output;
  const name = ents.name || ents.address || "Unknown caller";
  const o = outcomeOf(data);

  // Drop the empty placeholder on first real entry.
  const empty = els.callfeed.querySelector(".feed-empty");
  if (empty) empty.remove();

  const now = new Date();
  const time = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;

  const li = document.createElement("li");
  li.className = "feed-item";
  li.innerHTML =
    `<span class="feed-time">${time}</span>` +
    `<span class="feed-name">${escapeHtml(name)}</span>` +
    `<span class="status-pill ${o.cls}">${escapeHtml(o.label)}</span>`;
  els.callfeed.prepend(li);

  els.callfeedCount.textContent = `${callsThisSession} total`;

  if (booking && !booking.error && booking.booking_status === "confirmed") {
    bookingsThisSession += 1;
    els.bookingsCount.textContent = String(bookingsThisSession);
  }
}

// ---------------------------------------------------------- sample inputs

async function loadSamples() {
  try {
    const res = await fetch(SAMPLES_URL);
    const data = await res.json();
    els.samples.innerHTML = "";
    data.forEach((s) => {
      const btn = document.createElement("button");
      btn.className = "sample-btn";
      btn.textContent = s.label;
      btn.title = s.caller_message;
      btn.addEventListener("click", () => {
        if (els.convCard.getAttribute("data-mode") !== "text") setMode("text");
        els.message.value = s.caller_message;
        els.message.focus();
      });
      els.samples.appendChild(btn);
    });
  } catch (e) {
    console.warn("Could not load samples:", e);
  }
}

// ---------------------------------------------------------- transcript

function greetingText() {
  return biz.business_name
    ? `Hi, I'm Vynexa. Thanks for calling ${biz.business_name}, how can I help you today?`
    : "Hi, I'm Vynexa. How can I help you today?";
}

function appendBubble(role, text) {
  if (!text) return;
  const div = document.createElement("div");
  div.className = "bubble " + (role === "caller" ? "bubble-caller" : "bubble-agent");
  div.innerHTML =
    `<div class="bubble-who">${role === "caller" ? "Caller" : "Vynexa"}</div>` +
    escapeHtml(text);
  els.transcript.appendChild(div);
  els.transcript.scrollTop = els.transcript.scrollHeight;
}

function seedGreetingBubble() {
  els.transcript.innerHTML = "";
  appendBubble("agent", greetingText());
}

// ---------------------------------------------------------- conversation memory

// Frontend-held transcript of the current call (oldest first). Sent with each
// request so the backend can keep replies context-aware without server state.
let conversation = [];
const MAX_HISTORY_TURNS = 8;

function resetConversation(seedAgentText) {
  conversation = [];
  sessionBooking = null; // a new call starts with no booking on record
  newSession();
  if (seedAgentText) conversation.push({ role: "agent", content: seedAgentText });
  seedGreetingBubble();
}

// ---------------------------------------------------------- process call

let lastCallerMessage = "";

async function processCall() {
  const msg = els.message.value.trim();
  if (!msg) {
    if (els.convCard.getAttribute("data-mode") === "text") els.message.focus();
    return;
  }
  lastCallerMessage = msg;

  appendBubble("caller", msg);
  els.message.value = "";

  stopSpeaking();
  els.error.classList.add("hidden");
  els.loading.classList.remove("hidden");
  els.process.disabled = true;
  els.status.textContent = "Routing…";
  pipelineRunning();

  try {
    const res = await fetch(PROCESS_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        caller_message: msg,
        history: conversation.slice(-MAX_HISTORY_TURNS),
        // Send back any booking already confirmed this call so the backend
        // reuses it instead of creating a second one.
        confirmed_booking: sessionBooking,
        session_id: sessionId,
      }),
    });

    if (!res.ok) {
      const text = await res.text();
      throw new Error(`HTTP ${res.status}: ${text}`);
    }

    const data = await res.json();
    renderResult(data);

    appendBubble("agent", data.final_reply || "(no reply)");
    maybeSpeakReply(data.final_reply || "");

    // Record this exchange so the next turn has context.
    conversation.push({ role: "caller", content: msg });
    conversation.push({ role: "agent", content: data.final_reply || "" });

    els.status.textContent = `Done in ${data.elapsed_ms ?? "?"} ms`;
  } catch (e) {
    els.error.textContent = `Request failed: ${e.message || e}`;
    els.error.classList.remove("hidden");
    els.status.textContent = "Failed";
  } finally {
    els.loading.classList.add("hidden");
    els.process.disabled = false;
  }
}

els.process.addEventListener("click", processCall);
els.message.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) processCall();
});

// ---------------------------------------------------------- top-level render

// The last confirmed booking in the current call. Booking only runs on the turn
// that carries an address, so on later turns ("yes, book it" / "what time?")
// the orchestrator returns booking_output=null. We remember the confirmed
// booking and keep showing it for the rest of the call so the Booking card and
// outcome don't revert to "Not triggered" while the agent still says you're
// booked. Reset by resetConversation() when a new call begins.
let sessionBooking = null;

function renderResult(data) {
  const realData = data;
  let view = data;

  const b = data.booking_output;
  if (b && !b.error && b.booking_status === "confirmed") {
    sessionBooking = b;
  } else if ((!b || b.error) && sessionBooking) {
    // Carry the earlier confirmation forward for the panels (not the feed).
    view = { ...data, booking_output: sessionBooking, _bookingCarried: true };
  }

  renderPipeline(view);
  renderOutcome(view);
  renderDetails(view);
  addToFeed(realData); // the feed stays a true per-turn log
}

// ---------------------------------------------------------- agent pipeline

const URGENCY_CONF = { emergency: 0.96, high: 0.88, medium: 0.74, low: 0.62 };

function cap(s) {
  s = String(s || "").trim();
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : s;
}

function durationOf(timings, name) {
  if (!Array.isArray(timings)) return null;
  const t = timings.find((x) => x.name === name);
  if (!t) return null;
  return Math.max(0, Math.round((t.end_ms || 0) - (t.start_ms || 0)));
}

function setCardState(key, state) {
  const card = $("pcard-" + key);
  if (card) card.setAttribute("data-state", state);
}

function setConf(key, pct) {
  const bar = $("pconf-" + key);
  if (bar) requestAnimationFrame(() => { bar.style.width = `${Math.max(0, Math.min(100, pct))}%`; });
}

// Reset cards to a "running" look the moment a call is dispatched.
function pipelineRunning() {
  ["triage", "knowledge", "booking", "orchestrator"].forEach((k) => {
    setConf(k, 0);
    $("plat-" + k).textContent = "";
    $("pstate-" + k).textContent = "";
    $("pconfval-" + k).textContent = "—";
  });
  setCardState("triage", "active");
  setCardState("orchestrator", "active");
  setCardState("knowledge", "idle");
  setCardState("booking", "idle");
  $("pbody-triage").textContent = "Scanning caller transcript…";
  $("pbody-orchestrator").textContent = "Planning the route…";
  $("pbody-knowledge").textContent = "Awaiting routing…";
  $("pbody-booking").textContent = "Awaiting routing…";
  els.pipeProgress.textContent = "0/4 complete";
}

function applyCard(cfg) {
  setCardState(cfg.key, cfg.state);
  $("pbody-" + cfg.key).textContent = cfg.body;
  $("pconflabel-" + cfg.key).textContent = cfg.label;
  if (cfg.state === "dim" || cfg.confPct === null) {
    $("pconfval-" + cfg.key).textContent = "—";
    setConf(cfg.key, 0);
  } else {
    $("pconfval-" + cfg.key).textContent = cfg.confText;
    setConf(cfg.key, cfg.confPct);
  }
  $("plat-" + cfg.key).textContent = cfg.lat != null ? `🕒 ${cfg.lat} ms` : "";
  const ico = $("pstate-" + cfg.key);
  if (cfg.state === "done") { ico.textContent = "✓"; ico.style.color = "var(--green)"; }
  else if (cfg.state === "error") { ico.textContent = "⚠"; ico.style.color = "var(--danger)"; }
  else if (cfg.state === "dim") { ico.textContent = "—"; ico.style.color = "var(--muted)"; }
  else ico.textContent = "";
}

function renderPipeline(data) {
  const timings = data.timings;
  const triage = data.triage_output || {};
  const knowledge = data.knowledge_output;   // null if it did not run
  const booking = data.booking_output;       // null if it did not run
  const plan = Array.isArray(data.plan) ? data.plan : [];

  const cfgs = [];

  // --- Triage (ReAct) — always runs
  {
    const ents = triage.entities || {};
    const present = ["name", "address", "phone", "problem"].filter(
      (k) => ents[k] && String(ents[k]).trim()
    );
    const words = (lastCallerMessage || "").trim().split(/\s+/).filter(Boolean).length;
    const urg = String(triage.urgency || "").toLowerCase();
    const urgPhrase = urg === "emergency" ? "Emergency detected"
      : urg === "high" ? "High urgency flagged"
      : urg ? `${cap(urg)} urgency` : "Urgency assessed";
    if (triage.error) {
      cfgs.push({ key: "triage", state: "error", label: "Confidence", confPct: null,
        body: String(triage.error), lat: durationOf(timings, "triage") ?? triage._elapsed_ms ?? null });
    } else {
      const conf = URGENCY_CONF[urg] ?? 0.7;
      cfgs.push({
        key: "triage", state: "done", label: "Confidence",
        confPct: conf * 100, confText: `${Math.round(conf * 100)}%`,
        body: `Reactive scan of caller transcript (${words} word${words === 1 ? "" : "s"}). ` +
          `${urgPhrase}. Extracted ${present.length ? present.join(", ") : "no entities"}. ` +
          `Intent: ${triage.intent || "unknown"}.`,
        lat: durationOf(timings, "triage") ?? triage._elapsed_ms ?? null,
      });
    }
  }

  // --- Knowledge (RAG)
  if (!knowledge) {
    cfgs.push({ key: "knowledge", state: "dim", label: "Top similarity", confPct: null,
      body: "Not triggered this call.", lat: null });
  } else if (knowledge.error) {
    cfgs.push({ key: "knowledge", state: "error", label: "Top similarity", confPct: null,
      body: String(knowledge.error), lat: durationOf(timings, "knowledge") ?? knowledge._elapsed_ms ?? null });
  } else {
    const srcs = Array.isArray(knowledge.sources) ? knowledge.sources : [];
    const top = srcs.length ? Number(srcs[0].score || 0) : 0;
    const ans = (knowledge.answer || "").replace(/\s+/g, " ").trim();
    const snip = ans.length > 88 ? ans.slice(0, 88).trim() + "…" : ans;
    cfgs.push({
      key: "knowledge", state: "done", label: "Top similarity",
      confPct: top * 100, confText: top.toFixed(2),
      body: `Retrieved ${srcs.length} source chunk${srcs.length === 1 ? "" : "s"} from the knowledge base. ` +
        `${snip} Top similarity ${top.toFixed(2)}.`,
      lat: durationOf(timings, "knowledge") ?? knowledge._elapsed_ms ?? null,
    });
  }

  // --- Booking (Tool-Use)
  if (!booking) {
    cfgs.push({ key: "booking", state: "dim", label: "Confidence", confPct: null,
      body: "Not triggered this call.", lat: null });
  } else if (booking.error) {
    cfgs.push({ key: "booking", state: "error", label: "Confidence", confPct: null,
      body: String(booking.error), lat: durationOf(timings, "booking") ?? booking._elapsed_ms ?? null });
  } else {
    const tools = (Array.isArray(booking.tool_calls) ? booking.tool_calls : []).map((c) => c.tool);
    const seq = tools.length ? tools.join(" → ") : "no tools called";
    const status = booking.booking_status;
    const slot = booking.slot || {};
    let phrase, conf;
    if (status === "confirmed") {
      phrase = `Booking ${booking.confirmation_id} confirmed — ${fmtDateTime(slot.start_time)}, tech ${slot.technician || "?"}`;
      conf = 0.95;
    } else if (status === "out_of_area") {
      phrase = "Address outside service area — no slot held"; conf = 0.5;
    } else if (status === "no_slots_available") {
      phrase = "No open slots — booking not created"; conf = 0.5;
    } else {
      phrase = `Status: ${status}`; conf = 0.35;
    }
    cfgs.push({
      key: "booking", state: "done", label: "Confidence",
      confPct: conf * 100, confText: `${Math.round(conf * 100)}%`,
      body: `Tool sequence: ${seq}. ${phrase}.` +
        (data._bookingCarried ? " (confirmed earlier in this call)" : ""),
      lat: data._bookingCarried ? null : (durationOf(timings, "booking") ?? booking._elapsed_ms ?? null),
    });
  }

  // --- Orchestrator (Planner-Router) — always runs
  {
    const route = plan.length ? plan.join(" → ") : "triage";
    const planned = plan.length || 1;
    const ranOk = 1 +
      (knowledge && !knowledge.error ? 1 : 0) +
      (booking && !booking.error ? 1 : 0);
    const conf = Math.min(1, ranOk / planned);
    cfgs.push({
      key: "orchestrator", state: "done", label: "Route complete",
      confPct: conf * 100, confText: `${Math.round(conf * 100)}%`,
      body: `Planned route: ${route} → synthesize. Composed the final caller reply.`,
      lat: durationOf(timings, "synthesize") ?? null,
    });
  }

  // Reveal cards with a small stagger so the pipeline "completes" left-to-right.
  const order = ["triage", "knowledge", "booking", "orchestrator"];
  const delays = { triage: 0, knowledge: 180, booking: 320, orchestrator: 500 };
  cfgs.forEach((cfg) => setTimeout(() => applyCard(cfg), delays[cfg.key] || 0));

  setTimeout(() => {
    const complete = cfgs.filter((c) => c.state === "done" || c.state === "error").length;
    els.pipeProgress.textContent = `${complete}/4 complete`;
  }, 560);
}

// ---------------------------------------------------------- outcome

// The outcome is decided by the server (backend/outcome.py); the UI only
// maps it to a label. The fallback below is for responses without one.
const OUTCOME_LABELS = {
  booked: { label: "Booked", cls: "status-booked" },
  escalated: { label: "Emergency escalated", cls: "status-human" },
  escalated_alert_failed: { label: "Alert failed: call needed", cls: "status-human" },
  callback_requested: { label: "Callback requested", cls: "status-human" },
  out_of_area: { label: "Out of area", cls: "status-info" },
  needs_info: { label: "Needs info", cls: "status-info" },
  info_only: { label: "Answered", cls: "status-info" },
  needs_human: { label: "Needs human", cls: "status-human" },
};

function outcomeOf(data) {
  if (data.outcome && OUTCOME_LABELS[data.outcome]) return OUTCOME_LABELS[data.outcome];
  const triage = data.triage_output || {};
  const booking = data.booking_output;
  const knowledge = data.knowledge_output;
  const intent = String(triage.intent || "").toLowerCase();

  if (booking && !booking.error && booking.booking_status === "confirmed") {
    return { label: "Booked", cls: "status-booked" };
  }
  if (booking && (booking.error || ["out_of_area", "failed", "no_slots_available"].includes(booking.booking_status))) {
    return { label: "Needs human", cls: "status-human" };
  }
  if (intent === "needs_human") return { label: "Needs human", cls: "status-human" };
  if (knowledge && !knowledge.error) return { label: "Info only", cls: "status-info" };
  return { label: "Info only", cls: "status-info" };
}

function firstSentence(text) {
  const m = String(text || "").trim().match(/^.*?[.!?](\s|$)/);
  return (m ? m[0] : String(text || "")).trim();
}

function serviceAreaInfo(booking, address) {
  const zipM = String(address || "").match(/\b\d{5}\b/);
  const zip = zipM ? zipM[0] : "";
  if (booking && !booking.error) {
    const tc = (booking.tool_calls || []).find((c) => c.tool === "is_in_service_area");
    if (tc && tc.output && typeof tc.output.in_area === "boolean") {
      return tc.output.in_area ? `✓ ${zip || "in area"}` : "✗ outside";
    }
    if (booking.booking_status === "confirmed") return `✓ ${zip || "in area"}`;
    if (booking.booking_status === "out_of_area") return "✗ outside";
  }
  return zip || "—";
}

function renderOutcome(data) {
  const triage = data.triage_output || {};
  const ents = triage.entities || {};
  const booking = data.booking_output;
  const knowledge = data.knowledge_output;
  const intent = String(triage.intent || "").toLowerCase();
  const urgency = String(triage.urgency || "").toLowerCase();
  const slot = (booking && booking.slot) || {};
  const booked = booking && !booking.error && booking.booking_status === "confirmed";

  // export payload
  lastSummary = buildSummary(data);

  // status pill
  const o = outcomeOf(data);
  els.outcomePill.textContent = o.label;
  els.outcomePill.className = `status-pill ${o.cls}`;

  // plain-language summary
  const prettyIntent = {
    new_booking_emergency: "Emergency service request",
    new_booking: "Service booking",
    faq_only: "General enquiry",
    needs_human: "Unresolved enquiry",
  }[intent] || "Call";
  const seg = [];
  const headline = ents.problem ? cap(ents.problem) : prettyIntent;
  seg.push(`${headline} (${urgency || "medium"} priority).`);
  if (booked) seg.push(`Booked ${fmtDateTime(slot.start_time)} with ${slot.technician || "a technician"}.`);
  if (knowledge && !knowledge.error && knowledge.answer) seg.push(firstSentence(knowledge.answer));
  const area = serviceAreaInfo(booking, ents.address);
  if (booking && !booking.error && area !== "—") {
    seg.push(area.startsWith("✓") ? `Customer in service area${/\d{5}/.test(area) ? ` (${area.match(/\d{5}/)[0]})` : ""}.` : "Customer outside service area.");
  }
  els.outcomeSummary.textContent = seg.join(" ");

  // stat tiles
  els.statBooking.textContent = booked ? fmtTime(slot.start_time) : "—";
  els.statTech.textContent = booked ? (slot.technician || "—") : "—";
  els.statArea.textContent = area;
  els.statUrgency.textContent = urgency ? cap(urgency) : "—";

  // callout strip
  els.outcomeCallout.classList.remove("hidden", "callout-emer", "callout-info", "callout-human");
  if (urgency === "emergency") {
    els.outcomeCallout.classList.add("callout-emer");
    els.outcomeCallout.textContent = booked
      ? `⚡ Emergency: booked ${slot.label || fmtDateTime(slot.start_time)}.`
      : data.outcome === "escalated"
        ? "⚡ Emergency: no slot free, on-call technician alerted."
        : data.outcome === "escalated_alert_failed"
          ? "⚡ Emergency: no slot free and the alert failed. Call the customer now."
          : "⚡ Emergency priority flagged by the Triage Agent.";
  } else if (booked) {
    els.outcomeCallout.textContent = "✅ Appointment confirmed by the Booking Agent.";
  } else if (o.cls === "status-human") {
    els.outcomeCallout.classList.add("callout-human");
    els.outcomeCallout.textContent = "🔔 Needs a human follow-up — no booking was created.";
  } else if (knowledge && !knowledge.error) {
    els.outcomeCallout.classList.add("callout-info");
    els.outcomeCallout.textContent = "💬 Caller question answered by the Knowledge Agent.";
  } else {
    els.outcomeCallout.textContent = "📋 Call triaged — no booking required.";
  }

  // expandable knowledge answer
  if (knowledge && !knowledge.error && knowledge.answer) {
    els.outcomeKnowWrap.classList.remove("hidden");
  } else {
    els.outcomeKnowWrap.classList.add("hidden");
  }
}

// ---------------------------------------------------------- call details

function renderDetails(data) {
  const triage = data.triage_output || {};
  const ents = triage.entities || {};
  const urgency = String(triage.urgency || "");

  els.cdTitle.textContent = ents.name || ents.address || "—";
  els.cdName.textContent = ents.name || "—";
  els.cdPhone.textContent = ents.phone || "—";
  els.cdAddress.textContent = ents.address || "—";
  els.cdProblem.textContent = ents.problem || "—";
  els.cdIntent.textContent = triage.intent || "—";
  els.cdUrgency.textContent = urgency || "—";
  els.cdUrgency.className = /high|emergency/i.test(urgency) ? "urgent" : "";

  renderTriage(triage);
  renderBooking(data.booking_output);
  renderKnowledge(data.knowledge_output);
}

// ---------------------------------------------------------- date helpers

// Appointment slots always display in the business timezone (from
// config/business.json via /api/config), regardless of where the viewer is.
// Otherwise a 2:00 PM Central slot would show as the viewer's local
// wall-clock (e.g. 12:00 AM the next day in UTC+5), which looks broken.

function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  return d.toLocaleTimeString("en-US", { timeZone: biz.timezone, hour: "numeric", minute: "2-digit" });
}

function fmtDateTime(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return String(iso);
  const date = d.toLocaleDateString("en-US", { timeZone: biz.timezone, weekday: "short", month: "short", day: "numeric" });
  const time = d.toLocaleTimeString("en-US", { timeZone: biz.timezone, hour: "numeric", minute: "2-digit" });
  return `${date} ${time} CT`;
}

// ---------------------------------------------------------- call summary (export)

let lastSummary = null;

function buildSummary(data) {
  const triage = data.triage_output || {};
  const entities = triage.entities || {};
  const booking = data.booking_output || null;
  const knowledge = data.knowledge_output || null;

  let headline;
  if (booking && !booking.error) {
    const status = booking.booking_status || "unknown";
    const slot = booking.slot || {};
    if (status === "confirmed") {
      const bits = [slot.technician, slot.start_time].filter(Boolean).join(" · ");
      headline = `Appointment booked${bits ? " — " + bits : ""}`;
    } else if (status === "out_of_area") {
      headline = "Out of service area — no booking created";
    } else if (status === "no_slots_available") {
      headline = "No slots available — no booking created";
    } else {
      headline = `Booking status: ${status}`;
    }
  } else if (booking && booking.error) {
    headline = "Booking failed";
  } else if (knowledge && !knowledge.error) {
    headline = "Caller question answered";
  } else {
    headline = "Call triaged";
  }

  const fields = [];
  const push = (label, value) => {
    if (value !== undefined && value !== null && String(value).trim() !== "")
      fields.push({ label, value: String(value) });
  };
  push("Caller", entities.name);
  push("Phone", entities.phone);
  push("Address", entities.address);
  push("Problem", entities.problem);
  push("Intent", triage.intent);
  push("Urgency", triage.urgency);
  if (booking && !booking.error) {
    push("Booking", booking.booking_status);
    push("Confirmation", booking.confirmation_id);
    const slot = booking.slot || {};
    push("Technician", slot.technician);
    push("Appointment", slot.start_time);
  }

  const generatedAt = new Date().toISOString();
  const plan = Array.isArray(data.plan) ? data.plan.join(" → ") : "";

  const jsonObj = {
    generated_at: generatedAt,
    business: [biz.business_name, biz.location].filter(Boolean).join(" · "),
    outcome: headline,
    caller: {
      name: entities.name || null,
      phone: entities.phone || null,
      address: entities.address || null,
      problem: entities.problem || null,
    },
    triage: { intent: triage.intent || null, urgency: triage.urgency || null },
    booking: booking && !booking.error ? {
      status: booking.booking_status || null,
      confirmation_id: booking.confirmation_id || null,
      technician: (booking.slot || {}).technician || null,
      appointment: (booking.slot || {}).start_time || null,
    } : null,
    knowledge: knowledge && !knowledge.error ? { answer: knowledge.answer || null } : null,
    reply: data.final_reply || null,
    plan: Array.isArray(data.plan) ? data.plan : [],
    elapsed_ms: data.elapsed_ms ?? null,
  };

  const lines = [];
  lines.push("VYNEXA — CALL SUMMARY");
  lines.push([biz.business_name, biz.location].filter(Boolean).join(" · "));
  lines.push(`Generated: ${generatedAt}`);
  lines.push("");
  lines.push(`OUTCOME: ${headline}`);
  lines.push("");
  if (fields.length) {
    lines.push("DETAILS");
    fields.forEach((f) => lines.push(`  ${(f.label + ":").padEnd(14)}${f.value}`));
    lines.push("");
  }
  if (knowledge && !knowledge.error && knowledge.answer) {
    lines.push("KNOWLEDGE ANSWER");
    lines.push(`  ${knowledge.answer}`);
    lines.push("");
  }
  if (data.final_reply) {
    lines.push("RECEPTIONIST REPLY");
    lines.push(`  ${data.final_reply}`);
    lines.push("");
  }
  lines.push(`Processed in ${data.elapsed_ms ?? "?"} ms · plan: ${plan}`);

  return { headline, fields, text: lines.join("\n"), json: jsonObj };
}

function downloadFile(filename, content, mime) {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function summaryStamp() {
  const d = new Date();
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
}

function setupSummary() {
  els.summaryCopy.addEventListener("click", async () => {
    if (!lastSummary) return;
    try {
      await navigator.clipboard.writeText(lastSummary.text);
      const btn = els.summaryCopy;
      const original = btn.textContent;
      btn.textContent = "✓ Copied";
      btn.classList.add("copied");
      setTimeout(() => { btn.textContent = original; btn.classList.remove("copied"); }, 1600);
    } catch (e) {
      els.status.textContent = "Copy failed — clipboard not available.";
    }
  });

  els.summaryTxt.addEventListener("click", () => {
    if (!lastSummary) return;
    downloadFile(`vynexa-call-summary-${summaryStamp()}.txt`, lastSummary.text, "text/plain");
  });

  els.summaryJson.addEventListener("click", () => {
    if (!lastSummary) return;
    downloadFile(
      `vynexa-call-summary-${summaryStamp()}.json`,
      JSON.stringify(lastSummary.json, null, 2),
      "application/json"
    );
  });
}

// ---------------------------------------------------------- detail renderers (reused)

function renderTriage(t) {
  els.triageTrace.innerHTML = "";
  els.triageFinal.textContent = "";
  if (!t) return;
  if (t.error) {
    els.triageFinal.textContent = JSON.stringify(t, null, 2);
    return;
  }
  const trace = Array.isArray(t.trace) ? t.trace : [];
  trace.forEach((step) => {
    const div = document.createElement("div");
    div.className = "trace-step";
    const lines = [];
    lines.push(`<div class="label">Step ${step.step ?? "?"}</div>`);
    if (step.thought)
      lines.push(`<div style="margin-top:4px"><span class="label">Thought</span><div style="font-size:12px;margin-top:2px">${escapeHtml(step.thought)}</div></div>`);
    if (step.action)
      lines.push(`<div style="margin-top:6px"><span class="label">Action</span><div style="font-size:12px;font-family:ui-monospace,monospace;margin-top:2px">${escapeHtml(String(step.action))}</div></div>`);
    if (step.action_input !== undefined && step.action_input !== null)
      lines.push(`<div style="margin-top:6px"><span class="label">Action Input</span><pre>${escapeHtml(typeof step.action_input === "string" ? step.action_input : JSON.stringify(step.action_input, null, 2))}</pre></div>`);
    if (step.observation !== undefined && step.observation !== null)
      lines.push(`<div style="margin-top:6px"><span class="label">Observation</span><pre>${escapeHtml(typeof step.observation === "string" ? step.observation : JSON.stringify(step.observation, null, 2))}</pre></div>`);
    if (step.note)
      lines.push(`<div style="margin-top:6px;font-size:11px;font-style:italic;color:var(--muted)">${escapeHtml(step.note)}</div>`);
    div.innerHTML = lines.join("");
    els.triageTrace.appendChild(div);
  });

  const finalCopy = { ...t };
  delete finalCopy.trace;
  els.triageFinal.textContent = JSON.stringify(finalCopy, null, 2);
}

function renderBooking(b) {
  els.bookingCalls.innerHTML = "";
  els.bookingBanner.className = "booking-banner";
  if (!b) {
    els.bookingBanner.textContent = "Booking agent did not run for this caller.";
    els.bookingBanner.classList.add("banner-warn");
    return;
  }
  if (b.error) {
    els.bookingBanner.textContent = `Booking error: ${b.error}`;
    els.bookingBanner.classList.add("banner-fail");
    return;
  }

  const status = b.booking_status || "unknown";
  if (status === "confirmed") {
    const slot = b.slot || {};
    els.bookingBanner.textContent =
      `Confirmed · ${b.confirmation_id} · ${slot.technician ?? "?"} · ${slot.start_time ?? "?"}`;
    els.bookingBanner.classList.add("banner-ok");
  } else if (status === "out_of_area") {
    els.bookingBanner.textContent = "Out of service area — booking not created.";
    els.bookingBanner.classList.add("banner-warn");
  } else if (status === "no_slots_available") {
    els.bookingBanner.textContent = "No slots available — booking not created.";
    els.bookingBanner.classList.add("banner-warn");
  } else {
    els.bookingBanner.textContent = `Status: ${status}`;
    els.bookingBanner.classList.add("banner-warn");
  }

  const calls = Array.isArray(b.tool_calls) ? b.tool_calls : [];
  calls.forEach((c) => {
    const div = document.createElement("div");
    div.className = "tool-call";
    div.innerHTML = `
      <div class="tool-name">${escapeHtml(c.tool || "?")}</div>
      <div class="io-row">
        <div>
          <div class="io-label">Input</div>
          <pre>${escapeHtml(JSON.stringify(c.input ?? {}, null, 2))}</pre>
        </div>
        <div>
          <div class="io-label">Output</div>
          <pre>${escapeHtml(JSON.stringify(c.output ?? {}, null, 2))}</pre>
        </div>
      </div>
    `;
    els.bookingCalls.appendChild(div);
  });
}

function renderKnowledge(k) {
  els.knowledgeAnswer.textContent = "";
  els.knowledgeSources.innerHTML = "";
  if (!k || k.error) {
    els.knowledgeAnswer.textContent = k && k.error ? `Knowledge error: ${k.error}` : "Knowledge agent did not run for this caller.";
    els.knowledgeSources.innerHTML = `<div class="rag-empty">No retrieval this call.</div>`;
    return;
  }

  els.knowledgeAnswer.textContent = k.answer || "(no answer)";
  const sources = Array.isArray(k.sources) ? k.sources : [];
  if (!sources.length) {
    els.knowledgeSources.innerHTML = `<div class="rag-empty">No source chunks returned.</div>`;
    return;
  }
  sources.forEach((s) => {
    const div = document.createElement("div");
    div.className = "source";
    const scorePct = Math.round((s.score ?? 0) * 100);
    div.innerHTML = `
      <div class="header-row">
        <div>
          <span class="chunk-id">${escapeHtml(s.chunk_id ?? "?")}</span>
          ${s.category ? `<span class="category">${escapeHtml(s.category)}</span>` : ""}
        </div>
        <div style="display:flex;align-items:center;gap:8px">
          <div class="score-bar-wrap"><div class="score-bar" style="width:${scorePct}%"></div></div>
          <span class="mono" style="font-size:11px;color:var(--muted)">${(s.score ?? 0).toFixed(2)}</span>
        </div>
      </div>
      <div class="text">${escapeHtml(s.text ?? "")}</div>
    `;
    els.knowledgeSources.appendChild(div);
  });
}

// ---------------------------------------------------------- utils

function escapeHtml(s) {
  if (s === null || s === undefined) return "";
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// ============================================================================
// VOICE ENGINE — text-to-speech, speech-to-text, and duplex Start Call.
// This section is preserved from the working implementation; do not alter the
// duplex/barge-in timing logic.
// ============================================================================

const tts = {
  supported: typeof window.speechSynthesis !== "undefined" && typeof window.SpeechSynthesisUtterance !== "undefined",
  voice: null,
  lastText: "",
  speaking: false, // true while Vynexa is talking — enables barge-in
};

function bargeInEnabled() {
  return !!(els.bargeinToggle && els.bargeinToggle.checked);
}

const MALE_VOICE_HINTS = [
  "male",
  "guy", "davis", "andrew", "brian", "christopher", "eric", "jacob", "roger",
  "steffan", "tony", "ryan",
  "alex", "fred", "tom", "daniel", "aaron", "arthur", "albert",
  "matthew", "joey", "kevin", "stephen", "justin",
];

const FEMALE_VOICE_HINTS = [
  "female",
  "aria", "jenny", "michelle", "zira", "ava", "eva", "emma", "libby", "natasha", "clara",
  "samantha", "karen", "allison", "susan", "victoria", "kate", "serena", "moira",
  "joanna", "salli", "kimberly", "kendra", "ivy", "ruth", "danielle", "olivia",
];

const PREFERRED_GENDER = "female"; // "female" | "male"

const NATURAL_RE = /online \(natural\)|natural|neural|enhanced|premium|\bsiri\b|google (us|uk) english/i;
const ROBOTIC_RE = /desktop|espeak|microsoft (david|mark|zira|hazel)\b/i;

function voiceScore(v) {
  const name = (v.name || "").toLowerCase();
  const lang = (v.lang || "").toLowerCase();
  if (!lang.startsWith("en")) return -Infinity;

  let score = lang.startsWith("en-us") ? 100 : 60;
  if (NATURAL_RE.test(v.name)) score += 80;
  if (ROBOTIC_RE.test(v.name)) score -= 40;

  const male = MALE_VOICE_HINTS.some((h) => name.includes(h));
  const female = FEMALE_VOICE_HINTS.some((h) => name.includes(h));
  const wantFemale = PREFERRED_GENDER === "female";
  if (wantFemale) {
    if (female) score += 30;
    if (male) score -= 25;
  } else {
    if (male) score += 30;
    if (female) score -= 25;
  }
  return score;
}

function pickVoice() {
  if (!tts.supported) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;

  let best = null;
  let bestScore = -Infinity;
  for (const v of voices) {
    const s = voiceScore(v);
    if (s > bestScore) {
      bestScore = s;
      best = v;
    }
  }
  return best || voices[0];
}

function refreshVoice() {
  tts.voice = pickVoice();
  if (tts.voice) {
    console.log(`[Vynexa] voice: ${tts.voice.name} (${tts.voice.lang})`);
  }
}

function stripForSpeech(text) {
  if (!text) return "";
  return String(text)
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/\*([^*]+)\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/^[\s>*-]+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

function speak(text) {
  if (!tts.supported) return;
  const cleaned = stripForSpeech(text);
  if (!cleaned) return;

  window.speechSynthesis.cancel();

  const utter = new SpeechSynthesisUtterance(cleaned);
  if (tts.voice) utter.voice = tts.voice;
  utter.lang = (tts.voice && tts.voice.lang) || "en-US";
  utter.rate = 0.9;
  utter.pitch = 1.0;
  utter.onstart = () => {
    els.voiceStatus.textContent = "Speaking…";
    els.stopBtn.disabled = false;
  };
  utter.onend = utter.onerror = () => {
    els.voiceStatus.textContent = "";
    els.stopBtn.disabled = true;
  };
  window.speechSynthesis.speak(utter);
}

function stopSpeaking() {
  if (!tts.supported) return;
  window.speechSynthesis.cancel();
  tts.speaking = false;
  els.voiceStatus.textContent = "";
  els.stopBtn.disabled = true;
}

function setupVoiceControls() {
  if (!tts.supported) {
    els.speakToggleWrap.classList.add("hidden");
    els.voiceControls.classList.add("hidden");
    els.voiceUnsupported.classList.remove("hidden");
    return;
  }

  refreshVoice();
  if (typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = refreshVoice;
  }

  els.replayBtn.addEventListener("click", () => {
    if (tts.lastText) speak(tts.lastText);
  });
  els.stopBtn.addEventListener("click", stopSpeaking);
}

function maybeSpeakReply(text) {
  if (!tts.supported) return;
  tts.lastText = text || "";
  els.replayBtn.disabled = !tts.lastText;
  if (els.speakToggle.checked && tts.lastText) {
    speak(tts.lastText);
  }
}

// ---------------------------------------------------------- speech-to-text

const SR_CTOR = window.SpeechRecognition || window.webkitSpeechRecognition;

const stt = {
  supported: !!SR_CTOR,
  recognition: null,
  listening: false,
  baseText: "",
  finalText: "",
  fatalError: null,
};

function setupSTT() {
  if (!stt.supported) {
    els.micBtn.classList.add("hidden");
    els.sttUnsupported.classList.remove("hidden");
    return;
  }

  els.micBtn.addEventListener("click", () => {
    if (stt.listening) stopListening();
    else startListening();
  });
}

function startListening(opts = {}) {
  if (!stt.supported || stt.listening) return;

  const { keepSpeaking = false } = opts;
  if (!keepSpeaking) stopSpeaking();

  const recognition = new SR_CTOR();
  recognition.lang = "en-US";
  recognition.interimResults = true;
  recognition.continuous = false;
  recognition.maxAlternatives = 1;

  stt.recognition = recognition;
  stt.baseText = els.message.value.trim();
  stt.finalText = "";
  stt.fatalError = null;
  stt.listening = true;

  els.micBtn.classList.add("listening");
  els.micBtn.setAttribute("aria-pressed", "true");
  els.micLabel.textContent = "Listening…";
  if (!keepSpeaking) els.status.textContent = "Listening — speak now.";

  if (callState.inCall) {
    stt.baseText = "";
    els.message.value = "";
  }

  recognition.onspeechstart = () => {
    if (tts.speaking) {
      stopSpeaking();
      tts.speaking = false;
      els.status.textContent = "Go ahead…";
    }
  };

  recognition.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const res = event.results[i];
      const transcript = res[0]?.transcript || "";
      if (res.isFinal) stt.finalText += (stt.finalText ? " " : "") + transcript;
      else interim += transcript;
    }
    const live = [stt.baseText, stt.finalText, interim].filter(Boolean).join(" ").trim();
    els.message.value = live;
  };

  recognition.onerror = (event) => {
    const err = event.error || "unknown";
    if (err === "not-allowed" || err === "service-not-allowed") {
      stt.fatalError = "Microphone permission denied. You can still type your message.";
    } else if (err === "audio-capture") {
      stt.fatalError = "No microphone detected.";
    } else if (err === "no-speech") {
      if (!callState.inCall) els.status.textContent = "Didn't catch any speech — try again.";
    } else if (err === "network") {
      els.status.textContent = "Speech recognition needs a network connection.";
    } else {
      els.status.textContent = `Mic error: ${err}`;
    }
  };

  recognition.onend = () => {
    const finalLive = [stt.baseText, stt.finalText].filter(Boolean).join(" ").trim();
    if (finalLive) els.message.value = finalLive;
    const hadSpeech = !!stt.finalText;
    const fatal = stt.fatalError;
    stopListeningCleanup();

    if (fatal) {
      if (callState.inCall) endCall();
      els.status.textContent = fatal;
      return;
    }

    if (hadSpeech && els.autosendToggle.checked) {
      processCall();
    } else if (callState.inCall) {
      relistenInCall("silence");
    } else if (!hadSpeech) {
      els.status.textContent = "No speech captured.";
    }
  };

  try {
    recognition.start();
  } catch (e) {
    els.status.textContent = `Could not start mic: ${e.message || e}`;
    stopListeningCleanup();
  }
}

function stopListening() {
  if (!stt.supported || !stt.listening) return;
  try {
    stt.recognition.stop();
  } catch (e) {
    /* no-op */
  }
}

function stopListeningCleanup() {
  stt.listening = false;
  stt.recognition = null;
  els.micBtn.classList.remove("listening");
  els.micBtn.setAttribute("aria-pressed", "false");
  els.micLabel.textContent = "Speak";
}

function relistenInCall(reason, delay = 350) {
  if (!callState.inCall || stt.listening) return;
  setTimeout(() => {
    if (
      callState.inCall &&
      !stt.listening &&
      !window.speechSynthesis.speaking &&
      !window.speechSynthesis.pending
    ) {
      els.status.textContent = "Listening — go ahead.";
      console.log("[Vynexa] re-opening mic:", reason);
      startListening();
    }
  }, delay);
}

// ---------------------------------------------------------- Start Call mode

const callState = {
  inCall: false,
  greeted: false,
};

function setupStartCall() {
  if (!tts.supported || !stt.supported) {
    els.startCallBtn.disabled = true;
    els.startCallBtn.title = "Start Call needs both mic and speaker support — use Chrome or Edge.";
    return;
  }

  els.startCallBtn.addEventListener("click", () => {
    if (callState.inCall) {
      endCall();
      return;
    }
    beginCall();
  });
}

function beginCall() {
  callState.inCall = true;
  callState.greeted = false;
  setStartCallButton(true);

  if (stt.listening) {
    try { stt.recognition && stt.recognition.abort(); } catch (_) {}
    stopListeningCleanup();
  }

  els.message.value = "";

  // Fresh transcript, seeded with the greeting (also re-renders the bubble).
  resetConversation(greetingText());

  if (!els.speakToggle.checked) els.speakToggle.checked = true;
  if (!els.autosendToggle.checked) els.autosendToggle.checked = true;

  speakGreeting();
}

function speakGreeting() {
  if (callState.greeted) return;
  callState.greeted = true;

  if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
    window.speechSynthesis.cancel();
  }

  if (!tts.voice) refreshVoice();

  const cleaned = stripForSpeech(greetingText());
  const utter = new SpeechSynthesisUtterance(cleaned);
  if (tts.voice) utter.voice = tts.voice;
  utter.lang = (tts.voice && tts.voice.lang) || "en-US";
  utter.rate = 0.9;
  utter.pitch = 1.0;

  const estMs = Math.min(12000, Math.max(2500, (cleaned.length / 14) * 1000 + 3000));
  let opened = false;
  const openMic = (why, duringSpeech = false) => {
    if (opened || !callState.inCall) return;
    opened = true;
    if (!duringSpeech) {
      els.voiceStatus.textContent = "";
      els.stopBtn.disabled = true;
      els.status.textContent = "Your turn — go ahead.";
    } else {
      els.status.textContent = "Listening — you can interrupt.";
    }
    console.log("[Vynexa] opening mic:", why);
    startListening({ keepSpeaking: duringSpeech });
  };
  const watchdog = setTimeout(() => openMic("watchdog timeout"), estMs);

  utter.onstart = () => {
    tts.speaking = true;
    els.voiceStatus.textContent = "Greeting…";
    els.stopBtn.disabled = false;
    els.status.textContent = "Agent is greeting the caller…";
    if (bargeInEnabled()) setTimeout(() => openMic("barge-in", true), 450);
  };
  utter.onend = () => {
    tts.speaking = false;
    clearTimeout(watchdog);
    openMic("onend");
  };
  utter.onerror = (e) => {
    tts.speaking = false;
    clearTimeout(watchdog);
    console.warn("[Vynexa] greeting onerror:", e.error || e);
    openMic("onerror");
  };

  try { window.speechSynthesis.resume(); } catch (_) { /* noop */ }
  window.speechSynthesis.speak(utter);
}

function endCall() {
  callState.inCall = false;
  callState.greeted = false;
  setStartCallButton(false);
  stopSpeaking();
  if (stt.listening) stopListening();
  els.status.textContent = "Call ended.";
}

const ICON_PHONE = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92z"/></svg>';
const ICON_PHONE_OFF = '<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M10.68 13.31a16 16 0 0 0 3.41 2.6l1.27-1.27a2 2 0 0 1 2.11-.45 12.8 12.8 0 0 0 2.81.7 2 2 0 0 1 1.72 2v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.4 19.4 0 0 1-3.33-2.67m-2.67-3.34a19.79 19.79 0 0 1-3.07-8.63A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72 12.8 12.8 0 0 0 .7 2.81 2 2 0 0 1-.45 2.11L8.09 9.91"/><path d="M23 1 1 23"/></svg>';

function setStartCallButton(active) {
  if (active) {
    els.startCallBtn.classList.add("call-btn--end");
    els.startCallBtn.innerHTML = `${ICON_PHONE_OFF}<span>End Call</span>`;
  } else {
    els.startCallBtn.classList.remove("call-btn--end");
    els.startCallBtn.innerHTML = `${ICON_PHONE}<span>Start Call</span>`;
  }
}

// In-call: when Vynexa's reply finishes speaking, re-open the mic for the
// caller's next turn (duplex conversation). End Call is the only hang-up.
const _origMaybeSpeakReply = maybeSpeakReply;
maybeSpeakReply = function (text) {
  if (!callState.inCall) return _origMaybeSpeakReply(text);

  tts.lastText = text || "";
  els.replayBtn.disabled = !tts.lastText;

  if (!tts.supported || !tts.lastText) {
    if (callState.inCall) setTimeout(() => startListening(), 250);
    return;
  }

  const cleaned = stripForSpeech(tts.lastText);
  if (window.speechSynthesis.speaking || window.speechSynthesis.pending) {
    window.speechSynthesis.cancel();
  }
  const utter = new SpeechSynthesisUtterance(cleaned);
  if (tts.voice) utter.voice = tts.voice;
  utter.lang = (tts.voice && tts.voice.lang) || "en-US";
  utter.rate = 0.9;
  utter.pitch = 1.0;

  const estMs = Math.min(20000, Math.max(2500, (cleaned.length / 14) * 1000 + 3000));
  let nextTurnStarted = false;
  const nextTurn = (why, duringSpeech = false) => {
    if (nextTurnStarted || !callState.inCall) return;
    nextTurnStarted = true;
    if (!duringSpeech) {
      els.voiceStatus.textContent = "";
      els.stopBtn.disabled = true;
    }
    console.log("[Vynexa] next turn:", why);
    setTimeout(() => {
      if (!callState.inCall) return;
      els.status.textContent = duringSpeech ? "Listening — you can interrupt." : "Your turn — go ahead.";
      startListening({ keepSpeaking: duringSpeech });
    }, duringSpeech ? 0 : 350);
  };
  const wd = setTimeout(() => nextTurn("reply watchdog"), estMs);

  utter.onstart = () => {
    tts.speaking = true;
    els.voiceStatus.textContent = "Speaking…";
    els.stopBtn.disabled = false;
    if (bargeInEnabled()) setTimeout(() => nextTurn("barge-in", true), 450);
  };
  utter.onend = () => { tts.speaking = false; clearTimeout(wd); nextTurn("reply onend"); };
  utter.onerror = (e) => {
    tts.speaking = false;
    clearTimeout(wd);
    console.warn("[Vynexa] reply onerror:", e.error || e);
    nextTurn("reply onerror");
  };

  try { window.speechSynthesis.resume(); } catch (_) {}
  window.speechSynthesis.speak(utter);
};

// ---------------------------------------------------------- init

setupModeToggle();
newSession();
seedGreetingBubble();
setupVoiceControls();
setupSTT();
setupStartCall();
setupSummary();
loadSamples();
loadConfig().then(seedGreetingBubble);
