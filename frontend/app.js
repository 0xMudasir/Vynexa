// Vynexa — Live Call + Owner views.
// Every value on screen comes from a real API response (/api/process,
// /api/admin/*, /api/config). A missing field hides its element; nothing is
// made up. The voice engine at the bottom is ported from the previous UI with
// its timing logic unchanged.
"use strict";

const API = {
  process: "/api/process",
  samples: "/api/sample-inputs",
  config: "/api/config",
  stats: (range) => `/api/admin/stats?range=${encodeURIComponent(range)}`,
  calls: (range) => `/api/admin/calls?range=${encodeURIComponent(range)}&limit=50`,
  call: (id) => `/api/admin/calls/${encodeURIComponent(id)}`,
};

const $ = (id) => document.getElementById(id);

/** Tiny element builder: h("span", {class: "x"}, "text", child). */
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "dataset") Object.assign(el.dataset, v);
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const ui = {
  brandTag: $("brand-tag"),
  tabLive: $("tab-live"), tabOwner: $("tab-owner"),
  viewLive: $("view-live"), viewOwner: $("view-owner"),
  modeText: $("mode-text"), modeVoice: $("mode-voice"), composer: $("composer"),
  chip: $("state-chip"), chipText: $("state-text"),
  transcript: $("transcript"), samples: $("samples"),
  msg: $("msg"), sendBtn: $("send-btn"), micBtn: $("mic-btn"), micLabel: $("mic-label"),
  autosend: $("autosend"), callBtn: $("call-btn"), callLabel: $("call-label"),
  speakToggle: $("speak-toggle"), bargein: $("bargein-toggle"),
  replayBtn: $("replay-btn"), stopBtn: $("stop-btn"), newCallBtn: $("newcall-btn"),
  status: $("status-line"), voiceUnsupported: $("voice-unsupported"), error: $("error"),
  feed: $("feed"), feedCount: $("feed-count"),
  pill: $("outcome-pill"), summary: $("outcome-summary"),
  tAppt: $("t-appt"), tTech: $("t-tech"), tArea: $("t-area"), tUrgency: $("t-urgency"),
  strip: $("emergency-strip"),
  details: $("details"), reasoning: $("reasoning"), trace: $("trace"),
  alerts: $("alerts"),
  elapsed: $("elapsed"), btsToggle: $("bts-toggle"), agentGrid: $("agent-grid"),
};

// ------------------------------------------------------------------ config

const biz = { business_name: "", tagline: "", location: "", timezone: "America/Chicago" };

async function loadConfig() {
  try {
    const res = await fetch(API.config);
    if (res.ok) Object.assign(biz, await res.json());
  } catch (e) { /* the page still works with defaults */ }
  if (biz.tagline) ui.brandTag.textContent = biz.tagline;
  if (biz.business_name) document.title = `Vynexa — AI Receptionist · ${biz.business_name}`;
}

function greetingText() {
  return biz.business_name
    ? `Hi, I'm Vynexa. Thanks for calling ${biz.business_name}, how can I help you today?`
    : "Hi, I'm Vynexa. How can I help you today?";
}

// ------------------------------------------------------------------ formatting

function fmtClock(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d)) return "";
  return d.toLocaleTimeString("en-US", { timeZone: biz.timezone, hour: "numeric", minute: "2-digit" });
}
function fmtDayClock(iso) {
  const d = new Date(iso);
  if (isNaN(d)) return "";
  const day = d.toLocaleDateString("en-US", { timeZone: biz.timezone, weekday: "short" });
  return `${day} ${fmtClock(iso)}`;
}
function fmtMs(ms) {
  if (ms === null || ms === undefined || isNaN(ms)) return "";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms)} ms`;
}
const cap = (s) => (s ? String(s).charAt(0).toUpperCase() + String(s).slice(1) : "");
function joinList(items) {
  if (items.length <= 1) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}
function firstSentence(text) {
  const m = String(text || "").trim().match(/^.*?[.!?](\s|$)/);
  return (m ? m[0] : String(text || "")).trim();
}
/** "Today 2:00 PM CT" -> "today at 2:00 PM CT" (for use mid-sentence). */
function slotPhrase(label) {
  const m = /^(.*?),?\s+(\d{1,2}:\d{2}\s*[AP]M.*)$/.exec(label || "");
  if (!m) return label || "";
  const day = m[1] === "Today" || m[1] === "Tomorrow" ? m[1].toLowerCase() : m[1];
  return `${day} at ${m[2]}`;
}

const OUTCOMES = {
  booked: ["Booked", "ok"],
  escalated: ["Emergency escalated", "flame"],
  escalated_alert_failed: ["Alert failed: call needed", "danger"],
  callback_requested: ["Callback requested", "amber"],
  out_of_area: ["Out of area", "slate"],
  needs_info: ["Needs info", "sky"],
  info_only: ["Answered", "sky"],
  needs_human: ["Needs human", "danger"],
};
function outcomePill(outcome, large) {
  const [label, tone] = OUTCOMES[outcome] || [cap(outcome || "Unknown"), "slate"];
  return h("span", { class: `pill${large ? " pill-lg" : ""}`, dataset: { tone } }, label);
}

const CHANNELS = { console: "Console (dev)", twilio: "SMS", whatsapp: "WhatsApp" };
const PURPOSES = {
  owner_emergency: "Owner · emergency alert",
  owner_callback: "Owner · callback request",
  owner_booking: "Owner · new booking",
  caller_confirmation: "Caller · booking confirmation",
};
const STATUS_TONE = { sent: "ok", failed: "danger", skipped: "slate" };
const INTENTS = {
  new_booking: "Book a service visit",
  new_booking_emergency: "Emergency service",
  faq_only: "Question only",
  needs_human: "Unclear",
};

// ------------------------------------------------------------------ tabs

function selectTab(name) {
  const live = name === "live";
  ui.tabLive.setAttribute("aria-selected", String(live));
  ui.tabOwner.setAttribute("aria-selected", String(!live));
  ui.tabLive.tabIndex = live ? 0 : -1;
  ui.tabOwner.tabIndex = live ? -1 : 0;
  ui.viewLive.hidden = !live;
  ui.viewOwner.hidden = live;
  if (!live) owner.open();
}
function setupTabs() {
  ui.tabLive.addEventListener("click", () => selectTab("live"));
  ui.tabOwner.addEventListener("click", () => selectTab("owner"));
  for (const tab of [ui.tabLive, ui.tabOwner]) {
    tab.addEventListener("keydown", (e) => {
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const next = tab === ui.tabLive ? ui.tabOwner : ui.tabLive;
      selectTab(next === ui.tabLive ? "live" : "owner");
      next.focus();
    });
  }
}

// ------------------------------------------------------------------ mode

function setMode(mode) {
  ui.composer.dataset.mode = mode;
  ui.modeText.setAttribute("aria-pressed", String(mode === "text"));
  ui.modeVoice.setAttribute("aria-pressed", String(mode === "voice"));
}
function setupMode() {
  ui.modeText.addEventListener("click", () => setMode("text"));
  ui.modeVoice.addEventListener("click", () => setMode("voice"));
  const voiceOk = typeof window.speechSynthesis !== "undefined" &&
    !!(window.SpeechRecognition || window.webkitSpeechRecognition);
  setMode(voiceOk ? "voice" : "text");
}

// ------------------------------------------------------------------ call state

const MAX_HISTORY_TURNS = 8;
const state = {
  inFlight: false,
  conversation: [],   // [{role, content}] of the current call, oldest first
  sessionId: "",
  calls: new Map(),   // call_id -> feed <li>
};

function newSessionId() {
  return "sess-" + Math.random().toString(36).slice(2, 10) + Date.now().toString(36).slice(-4);
}

/** Start a fresh call: new session id, empty history, greeting bubble. */
function newCall() {
  state.sessionId = newSessionId();
  state.conversation = [{ role: "agent", content: greetingText() }];
  ui.transcript.replaceChildren();
  appendBubble("agent", greetingText());
}

function appendBubble(role, text, container = ui.transcript) {
  if (!text) return;
  container.append(h("div", { class: `bubble ${role === "caller" ? "caller" : "agent"}` },
    h("span", { class: "who" }, role === "caller" ? "Caller" : "Vynexa"), text));
  if (container === ui.transcript) container.scrollTop = container.scrollHeight;
}

function setStatus(text) { ui.status.textContent = text || ""; }
function showError(text) { ui.error.textContent = text; ui.error.hidden = !text; }

// ------------------------------------------------------------------ state chip

function chipState() {
  if (state.inFlight) return "thinking";
  if (tts.supported && (window.speechSynthesis.speaking || tts.speaking)) return "speaking";
  if (stt.listening) return "listening";
  return "idle";
}
const CHIP_TEXT = { thinking: "Thinking…", speaking: "Speaking…", listening: "Listening…" };
function refreshChip() {
  const s = chipState();
  if (ui.chip.dataset.state !== s) ui.chip.dataset.state = s;
  const text = CHIP_TEXT[s] || (callState.inCall ? "On call" : "Ready");
  if (ui.chipText.textContent !== text) ui.chipText.textContent = text;
}

// ------------------------------------------------------------------ samples

async function loadSamples() {
  try {
    const res = await fetch(API.samples);
    const samples = await res.json();
    ui.samples.replaceChildren(...samples.map((s) =>
      h("button", {
        type: "button", class: "chip", title: s.caller_message, dataset: { sample: s.id || "" },
        onclick: () => runSample(s.caller_message),
      }, s.label)));
  } catch (e) {
    ui.samples.replaceChildren(h("span", { class: "note" }, "Samples unavailable."));
  }
}

function runSample(text) {
  if (state.inFlight) return;
  if (callState.inCall) endCall();
  setMode("text");
  newCall();
  sendTurn(text);
}

// ------------------------------------------------------------------ send a turn

async function sendTurn(textOverride) {
  const msg = String(textOverride ?? ui.msg.value).trim();
  if (!msg) {
    if (ui.composer.dataset.mode === "text") ui.msg.focus();
    return;
  }
  if (state.inFlight) return;

  appendBubble("caller", msg);
  ui.msg.value = "";
  stopSpeaking();
  showError("");
  state.inFlight = true;
  ui.sendBtn.disabled = true;
  setStatus("");
  pipelineRunning();
  refreshChip();

  try {
    const res = await fetch(API.process, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        caller_message: msg,
        history: state.conversation.slice(-MAX_HISTORY_TURNS),
        session_id: state.sessionId,
      }),
    });
    if (!res.ok) {
      let detail = "";
      try { detail = (await res.json()).detail || ""; } catch (_) { /* not JSON */ }
      throw new Error(res.status === 429 ? "Too many calls right now. Please wait a moment and try again."
        : `The server returned ${res.status}${detail ? `: ${detail}` : ""}.`);
    }
    const data = await res.json();
    render(data);
    appendBubble("agent", data.final_reply);
    state.conversation.push({ role: "caller", content: msg }, { role: "agent", content: data.final_reply || "" });
    setStatus(data.elapsed_ms != null ? `Replied in ${fmtMs(data.elapsed_ms)}` : "");
    state.inFlight = false;
    refreshChip();
    maybeSpeakReply(data.final_reply || "");
  } catch (e) {
    showError(e.message || String(e));
    setStatus("");
    pipelineIdle();
    if (callState.inCall) relistenInCall("request failed", 600);
  } finally {
    state.inFlight = false;
    ui.sendBtn.disabled = false;
    refreshChip();
  }
}

// ------------------------------------------------------------------ render

function render(data) {
  renderOutcome(data);
  renderDetails(data);
  renderAlerts(data.notifications);
  renderPipeline(data);
  updateFeed(data);
}

function emergencyAlert(notifications) {
  return (notifications || []).find((n) => n.purpose === "owner_emergency");
}
function callbackAlert(notifications) {
  return (notifications || []).find((n) => n.purpose === "owner_callback");
}

function summaryText(data) {
  const o = data.outcome;
  const claims = data.allowed_claims || {};
  const booking = data.booking_output || {};
  const slot = booking.slot || {};
  const ents = (data.triage_output || {}).entities || {};
  const who = ents.name || "the caller";
  const sentEmergency = emergencyAlert(data.notifications);
  const callback = callbackAlert(data.notifications);
  switch (o) {
    case "booked":
      return `Booked ${slot.technician || "a technician"} for ${slotPhrase(slot.label) || "the next open slot"}` +
        (booking.confirmation_id ? `. Confirmation ${booking.confirmation_id}.` : ".");
    case "escalated": {
      const via = sentEmergency ? ` by ${CHANNELS[sentEmergency.channel] || sentEmergency.channel}` : "";
      const mins = claims.callback_minutes ? ` within ${claims.callback_minutes} minutes` : "";
      return `Emergency with no open slot. The on-call technician was alerted${via} and will call ${who} back${mins}.`;
    }
    case "escalated_alert_failed":
      return `Emergency with no open slot, and the alert to the technician did not go through. ` +
        `Call ${who}${ents.phone ? ` at ${ents.phone}` : ""} now.`;
    case "callback_requested":
      return callback && callback.status === "sent"
        ? `No open appointment${claims.booking_horizon_days ? ` in the next ${claims.booking_horizon_days} days` : ""}. The team was asked to call ${who} back.`
        : `No open appointment, and the callback request did not go through.`;
    case "out_of_area": {
      const sa = data.service_area || {};
      return `${sa.zip ? `ZIP ${sa.zip}` : "That address"} is outside the service area. Nothing was booked.`;
    }
    case "needs_info": {
      const missing = claims.missing_info || [];
      return missing.length ? `Waiting for the caller's ${joinList(missing)}.` : "Waiting to hear what the caller needs.";
    }
    case "info_only": {
      const k = data.knowledge_output || {};
      return k.answer ? `Answered from the knowledge base: ${firstSentence(k.answer)}` : "Caller's question answered.";
    }
    case "needs_human": {
      const reason = claims.needs_human_reason === "asked_for_person"
        ? "The caller asked for a person." : "Vynexa couldn't finish this call automatically.";
      const follow = callback && callback.status === "sent" ? " The owner was asked to call back." : "";
      return reason + follow;
    }
    default:
      return data.final_reply ? firstSentence(data.final_reply) : "";
  }
}

function emergencyStripText(data) {
  const o = data.outcome;
  const slot = (data.booking_output || {}).slot || {};
  const alert = emergencyAlert(data.notifications);
  switch (o) {
    case "escalated":
      return alert
        ? `Emergency: no slot free, on-call technician alerted by ${CHANNELS[alert.channel] || alert.channel} at ${fmtClock(alert.created_at)}.`
        : "Emergency: no slot free, on-call technician alerted.";
    case "escalated_alert_failed":
      return "Emergency: no slot free and the alert failed. Call the customer now.";
    case "booked":
      return `Emergency: booked ${slotPhrase(slot.label) || "the soonest slot"}${slot.technician ? ` with ${slot.technician}` : ""}.`;
    case "needs_info":
      return "Emergency: waiting for the caller's details before help can be sent.";
    case "out_of_area":
      return "Emergency outside the service area: no booking.";
    case "needs_human":
      return "Emergency flagged: Vynexa gave the caller the emergency line.";
    default:
      return "Emergency flagged by triage.";
  }
}

function renderOutcome(data) {
  const outcome = data.outcome;
  const triage = data.triage_output || {};
  const booking = data.booking_output || {};
  const booked = outcome === "booked" && booking.booking_status === "confirmed";
  const slot = booking.slot || {};
  const urgency = String(triage.urgency || "").toLowerCase();

  if (outcome) {
    const pill = outcomePill(outcome, true);
    ui.pill.replaceWith(pill);
    pill.id = "outcome-pill";
    ui.pill = pill;
  } else {
    ui.pill.hidden = true;
  }
  ui.summary.textContent = summaryText(data);

  ui.tAppt.textContent = booked && slot.label ? slot.label : "—";
  ui.tTech.textContent = booked && slot.technician ? slot.technician : "—";

  const sa = data.service_area || {};
  ui.tArea.className = "tile-value";
  if (sa.checked) {
    ui.tArea.textContent = sa.in_area ? `✓ ${sa.zip || "In area"}` : `✗ ${sa.zip || "Outside"}`;
    ui.tArea.classList.add(sa.in_area ? "yes" : "no");
  } else {
    ui.tArea.textContent = "—";
  }
  ui.tUrgency.className = "tile-value";
  ui.tUrgency.textContent = urgency ? cap(urgency) : "—";
  if (urgency === "emergency") ui.tUrgency.classList.add("emergency");

  ui.strip.hidden = urgency !== "emergency";
  ui.strip.classList.toggle("failed", outcome === "escalated_alert_failed");
  if (urgency === "emergency") ui.strip.textContent = emergencyStripText(data);
}

function renderDetails(data) {
  const triage = data.triage_output || {};
  const ents = triage.entities || {};
  const rows = [
    ["Caller", ents.name], ["Phone", ents.phone], ["Address", ents.address],
    ["Problem", ents.problem], ["Intent", INTENTS[triage.intent] || triage.intent],
    ["Urgency", cap(triage.urgency)],
  ].filter(([, v]) => v && String(v).trim());
  ui.details.replaceChildren(...(rows.length
    ? rows.map(([k, v]) => h("div", { class: "kv-row" }, h("dt", {}, k), h("dd", {}, v)))
    : [h("div", { class: "kv-empty" }, "No details captured yet.")]));

  const trace = Array.isArray(triage.trace) ? triage.trace : [];
  ui.reasoning.hidden = !trace.length;
  ui.trace.replaceChildren(...trace.map((step) => {
    const parts = [];
    if (step.thought) parts.push(h("span", { class: "t-label" }, "Thought"), h("span", {}, step.thought));
    if (step.action) parts.push(h("span", { class: "t-label" }, "Action"), h("code", {}, step.action));
    if (step.observation !== undefined && step.observation !== null) {
      const obs = typeof step.observation === "string" ? step.observation : JSON.stringify(step.observation);
      parts.push(h("span", { class: "t-label" }, "Observation"), h("code", {}, obs));
    }
    return h("li", {}, ...parts);
  }));
}

const CHANNEL_ICON = {
  console: '<path d="M4 17l6-6-6-6M12 19h8"/>',
  twilio: '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
  whatsapp: '<path d="M21 11.5a8.4 8.4 0 0 1-12.4 7.4L3 21l2.1-5.5A8.5 8.5 0 1 1 21 11.5z"/>',
};
function channelIcon(channel) {
  const span = h("span", { class: "ch", title: CHANNELS[channel] || channel });
  span.innerHTML = `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true">${CHANNEL_ICON[channel] || CHANNEL_ICON.twilio}</svg>`;
  return span;
}

function alertItem(n, { showBody = false } = {}) {
  const meta = [CHANNELS[n.channel] || n.channel, n.recipient, fmtClock(n.created_at)].filter(Boolean).join(" · ");
  return h("li", { class: "alert" },
    channelIcon(n.channel),
    h("div", {},
      h("div", { class: "what" }, PURPOSES[n.purpose] || n.purpose),
      h("div", { class: "meta num" }, meta),
      showBody && n.body ? h("div", { class: "body" }, n.body) : null,
      n.error && n.status !== "sent" ? h("div", { class: "err" }, n.error) : null),
    h("span", { class: "pill", dataset: { tone: STATUS_TONE[n.status] || "slate" } }, cap(n.status)));
}

function renderAlerts(notifications, list = ui.alerts, opts) {
  const items = Array.isArray(notifications) ? notifications : [];
  list.replaceChildren(...(items.length
    ? items.map((n) => alertItem(n, opts))
    : [h("li", { class: "muted-line" }, "No alerts needed for this call.")]));
}

// ------------------------------------------------------------------ behind the scenes

const STEP_LABEL = { idle: "Idle", running: "Running…", done: "Done", skipped: "Not used this call", error: "Error" };

function setStep(key, stateName, latencyMs, label) {
  const step = document.querySelector(`.step[data-step="${key}"]`);
  const agent = document.querySelector(`.agent-card[data-agent="${key}"]`);
  for (const el of [step, agent]) el.dataset.state = stateName;
  step.querySelector(".step-state").textContent = label || STEP_LABEL[stateName];
  const lat = latencyMs != null ? fmtMs(latencyMs) : "";
  step.querySelector(".step-lat").textContent = lat;
  agent.querySelector(".agent-lat").textContent = lat;
  agent.querySelector(".agent-icon").textContent =
    stateName === "done" ? "✓" : stateName === "error" ? "!" : stateName === "skipped" ? "—" : "";
}
function setAgent(key, body, metricNodes) {
  const agent = document.querySelector(`.agent-card[data-agent="${key}"]`);
  agent.querySelector(".agent-body").textContent = body;
  const metric = agent.querySelector(".agent-metric");
  metric.replaceChildren(...(metricNodes || []));
  metric.hidden = !(metricNodes && metricNodes.length);
}

function pipelineRunning() {
  setStep("triage", "running");
  setAgent("triage", "Reading the caller's message…");
  for (const key of ["knowledge", "booking", "reply"]) { setStep(key, "idle", null, "Waiting"); setAgent(key, "Waiting for triage."); }
  ui.elapsed.textContent = "";
}
function pipelineIdle() {
  for (const key of ["triage", "knowledge", "booking", "reply"]) setStep(key, "idle");
}

function duration(timings, name) {
  const t = (timings || []).find((x) => x.name === name);
  return t ? Math.max(0, t.end_ms - t.start_ms) : null;
}

function renderPipeline(data) {
  const timings = data.timings || [];
  const plan = Array.isArray(data.plan) ? data.plan : [];
  const triage = data.triage_output || {};
  const knowledge = data.knowledge_output;
  const booking = data.booking_output;
  ui.elapsed.textContent = data.elapsed_ms != null ? `Total ${fmtMs(data.elapsed_ms)}` : "";

  // Triage (ReAct)
  if (triage.error) {
    setStep("triage", "error", duration(timings, "triage"));
    setAgent("triage", triage.error);
  } else {
    const ents = triage.entities || {};
    const found = ["name", "phone", "address", "problem"].filter((k) => ents[k]);
    const failed = triage.llm_errors && triage.llm_errors.length;
    setStep("triage", failed ? "error" : "done", duration(timings, "triage"), failed ? "LLM unavailable" : undefined);
    setAgent("triage", failed
      ? `LLM steps failed (${triage.llm_errors.join(", ")}); keyword backstop used for urgency (${triage.urgency}).`
      : `Intent ${triage.intent || "unknown"}, urgency ${triage.urgency || "unknown"}. ` +
        `Extracted ${found.length ? found.join(", ") : "no contact details"} in ${(triage.trace || []).length} ReAct steps.`);
  }

  // Knowledge (RAG)
  if (!plan.includes("knowledge")) {
    setStep("knowledge", "skipped"); setAgent("knowledge", "Not used this call.");
  } else if (!knowledge || knowledge.error) {
    setStep("knowledge", "error", duration(timings, "knowledge"));
    setAgent("knowledge", (knowledge && knowledge.error) || "No answer returned.");
  } else {
    const sources = (knowledge.sources || []).slice(0, 3);
    const rows = sources.length ? [h("div", { class: "metric-title" }, "Retrieved passages (BM25 match score)")] : [];
    for (const s of sources) {
      rows.push(h("div", { class: "metric-row" },
        h("span", {}, `${s.chunk_id} · ${s.category}`),
        h("span", { class: "bar" }, h("span", { style: `width:${Math.round((s.score || 0) * 100)}%` })),
        h("span", { class: "num" }, Number(s.raw_bm25 || 0).toFixed(1))));
    }
    setStep("knowledge", "done", duration(timings, "knowledge"));
    setAgent("knowledge", firstSentence(knowledge.answer), rows);
  }

  // Booking (Tool-Use)
  if (!booking) {
    setStep("booking", "skipped"); setAgent("booking", "Not used this call.");
  } else if (booking.error) {
    setStep("booking", "error", duration(timings, "booking"));
    setAgent("booking", booking.error);
  } else if (booking.reused) {
    setStep("booking", "done", null, "Booked earlier");
    setAgent("booking", `Booking ${booking.confirmation_id} was made earlier in this call; reused, not duplicated.`);
  } else {
    const tools = (booking.tool_calls || []).map((c) => c.tool + (c.by === "code" ? "*" : ""));
    const results = {
      confirmed: `Booked ${(booking.slot || {}).label || ""} with ${(booking.slot || {}).technician || "a technician"} (${booking.confirmation_id}).`,
      out_of_area: "Address is outside the service area; nothing booked.",
      no_slots_available: "No open slot in the booking window; nothing booked.",
    };
    setStep("booking", "done", duration(timings, "booking"));
    setAgent("booking", `${tools.length ? tools.join(" → ") + ". " : ""}${results[booking.booking_status] || `Status: ${booking.booking_status}.`}` +
      (tools.some((t) => t.endsWith("*")) ? " (* finished by code)" : ""));
  }

  // Reply (Orchestrator / Planner-Router)
  const guard = data.guard || {};
  const rewritten = guard.regenerated || guard.used_template;
  setStep("reply", "done", duration(timings, "synthesize"), rewritten ? "Rewritten for accuracy" : "Checked ✓");
  const route = ["triage", ...plan.filter((p) => p !== "triage")].join(" → ");
  setAgent("reply", `Route: ${route} → reply. Outcome decided by code: ${(OUTCOMES[data.outcome] || [data.outcome])[0]}.`,
    guard.checked ? [h("div", { class: `guard-note${rewritten ? " rewritten" : ""}` },
      rewritten ? (guard.used_template ? "Reply rewritten for accuracy (safe template used)" : "Reply rewritten for accuracy")
        : "Reply checked ✓")] : []);
}

function setupBehindTheScenes() {
  ui.btsToggle.addEventListener("click", () => {
    const open = ui.agentGrid.hidden;
    ui.agentGrid.hidden = !open;
    ui.btsToggle.setAttribute("aria-expanded", String(open));
    ui.btsToggle.textContent = open ? "Collapse" : "Expand";
  });
}

// ------------------------------------------------------------------ call feed

function updateFeed(data) {
  if (!data.call_id) return;
  const ents = (data.triage_output || {}).entities || {};
  let li = state.calls.get(data.call_id);
  if (!li) {
    const empty = ui.feed.querySelector(".empty");
    if (empty) empty.remove();
    li = h("li", {}, h("span", { class: "time" }, fmtClock(new Date().toISOString())), h("span", { class: "who" }), h("span", { class: "out" }));
    ui.feed.prepend(li);
    state.calls.set(data.call_id, li);
  }
  li.querySelector(".who").textContent = ents.name || "Unknown caller";
  li.querySelector(".out").replaceChildren(data.outcome ? outcomePill(data.outcome) : "");
  ui.feedCount.textContent = `${state.calls.size} ${state.calls.size === 1 ? "call" : "calls"}`;
}

// ------------------------------------------------------------------ owner view

const owner = {
  password: "",       // kept in memory for this page session only
  range: "today",
  loaded: false,

  open() {
    if (!this.password) {
      $("owner-login").hidden = false;
      $("owner-dash").hidden = true;
      setTimeout(() => $("owner-pass").focus(), 0);
    } else {
      this.load();
    }
  },

  async get(url) {
    const res = await fetch(url, { headers: { Authorization: `Bearer ${this.password}` } });
    if (res.status === 401) throw Object.assign(new Error("Wrong password."), { auth: true });
    if (res.status === 503) throw Object.assign(new Error("The owner view is off: set ADMIN_PASSWORD on the server."), { auth: true });
    if (!res.ok) throw new Error(`The server returned ${res.status}.`);
    return res.json();
  },

  async load() {
    $("owner-error").hidden = true;
    try {
      const [stats, list] = await Promise.all([this.get(API.stats(this.range)), this.get(API.calls(this.range))]);
      $("owner-login").hidden = true;
      $("owner-dash").hidden = false;
      this.renderStats(stats);
      this.renderCalls(list.calls || []);
      $("owner-updated").textContent = `Updated ${fmtClock(new Date().toISOString())}`;
    } catch (e) {
      if (e.auth) {
        this.password = "";
        $("owner-dash").hidden = true;
        $("owner-login").hidden = false;
        const err = $("login-error");
        err.textContent = e.message;
        err.hidden = false;
        $("owner-pass").focus();
      } else {
        const err = $("owner-error");
        err.textContent = `Could not load calls: ${e.message}`;
        err.hidden = false;
      }
    }
  },

  renderStats(s) {
    $("s-calls").textContent = s.calls;
    $("s-bookings").textContent = s.bookings;
    $("s-emergencies").textContent = s.emergencies;
    $("s-after").textContent = s.after_hours;
    $("s-revenue").textContent = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 })
      .format(s.revenue_estimate_usd || 0);
    $("s-revenue-note").textContent = `estimate: ${s.bookings} × $${s.avg_job_value_usd} avg job`;
  },

  renderCalls(calls) {
    const body = $("calls-body");
    const empty = $("calls-empty");
    empty.textContent = this.range === "today"
      ? "No calls yet today. Calls will appear here as Vynexa answers them."
      : "No calls in the last 7 days. Calls will appear here as Vynexa answers them.";
    empty.hidden = calls.length > 0;
    body.closest("table").hidden = calls.length === 0;
    body.replaceChildren(...calls.map((c) => {
      const tr = h("tr", { tabindex: "0", "aria-label": `Open call from ${c.caller_name || "unknown caller"}` },
        h("td", { class: "time" }, this.range === "today" ? fmtClock(c.created_at) : fmtDayClock(c.created_at)),
        h("td", { class: "caller" }, c.caller_name || "Unknown caller"),
        h("td", { class: `problem${c.problem ? "" : " empty"}` }, c.problem || "—"),
        h("td", { class: "outcome" }, c.outcome ? outcomePill(c.outcome) : "—"),
        h("td", { class: `appt num${c.appointment ? "" : " empty"}` },
          c.appointment ? `${c.appointment}${c.technician ? ` · ${c.technician}` : ""}` : "—"));
      const open = () => drawer.open(c.id, tr);
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      return tr;
    }));
  },

  setup() {
    $("owner-login").addEventListener("submit", (e) => {
      e.preventDefault();
      this.password = $("owner-pass").value;
      $("owner-pass").value = "";
      $("login-error").hidden = true;
      this.load();
    });
    $("owner-refresh").addEventListener("click", () => this.load());
    for (const btn of document.querySelectorAll("[data-range]")) {
      btn.addEventListener("click", () => {
        this.range = btn.dataset.range;
        for (const b of document.querySelectorAll("[data-range]")) b.setAttribute("aria-pressed", String(b === btn));
        this.load();
      });
    }
  },
};

const drawer = {
  returnFocus: null,

  async open(callId, fromEl) {
    this.returnFocus = fromEl || document.activeElement;
    $("drawer-title").textContent = "Loading call…";
    $("drawer-body").replaceChildren();
    $("drawer-backdrop").hidden = false;
    $("drawer").hidden = false;
    $("drawer-close").focus();
    try {
      this.render(await owner.get(API.call(callId)));
    } catch (e) {
      $("drawer-title").textContent = "Call";
      $("drawer-body").replaceChildren(h("p", { class: "error" }, `Could not load this call: ${e.message}`));
    }
  },

  render(c) {
    $("drawer-title").textContent = c.caller_name || "Unknown caller";
    const facts = [
      ["When", fmtDayClock(c.created_at)], ["Phone", c.phone], ["Address", c.address],
      ["Problem", c.problem], ["Appointment", c.appointment && `${c.appointment}${c.technician ? ` · ${c.technician}` : ""}`],
      ["Booking", c.booking_id], ["After hours", c.after_hours ? "Yes" : null],
    ].filter(([, v]) => v);
    const transcript = h("div", { class: "transcript" });
    for (const t of c.transcript || []) appendBubble(t.role, t.content, transcript);
    const alerts = h("ul", { class: "alerts" });
    renderAlerts(c.notifications, alerts, { showBody: true });
    $("drawer-body").replaceChildren(
      h("div", {}, c.outcome ? outcomePill(c.outcome, true) : null),
      h("dl", { class: "kv" }, ...facts.map(([k, v]) => h("div", { class: "kv-row" }, h("dt", {}, k), h("dd", {}, v)))),
      h("section", {}, h("h3", { class: "micro-label" }, "Transcript"), transcript),
      h("section", {}, h("h3", { class: "micro-label" }, "Alerts sent"), alerts));
  },

  close() {
    $("drawer").hidden = true;
    $("drawer-backdrop").hidden = true;
    if (this.returnFocus && this.returnFocus.focus) this.returnFocus.focus();
  },

  setup() {
    $("drawer-close").addEventListener("click", () => this.close());
    $("drawer-backdrop").addEventListener("click", () => this.close());
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("drawer").hidden) this.close();
      if (e.key === "Tab" && !$("drawer").hidden) {
        // Keep focus inside the open drawer.
        const focusable = [...$("drawer").querySelectorAll("button, [href], [tabindex]:not([tabindex='-1'])")];
        if (!focusable.length) return;
        const first = focusable[0], last = focusable[focusable.length - 1];
        if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
    });
  },
};

// ============================================================================
// VOICE ENGINE — text-to-speech, speech-to-text, and duplex Start Call.
// Ported from the previous UI; the duplex / barge-in timing logic is
// unchanged. Only element names were adapted.
// ============================================================================

const tts = {
  supported: typeof window.speechSynthesis !== "undefined" && typeof window.SpeechSynthesisUtterance !== "undefined",
  voice: null,
  lastText: "",
  speaking: false, // true while Vynexa is talking — enables barge-in
};

function bargeInEnabled() {
  return !!(ui.bargein && ui.bargein.checked);
}

const MALE_VOICE_HINTS = [
  "male", "guy", "davis", "andrew", "brian", "christopher", "eric", "jacob", "roger",
  "steffan", "tony", "ryan", "alex", "fred", "tom", "daniel", "aaron", "arthur", "albert",
  "matthew", "joey", "kevin", "stephen", "justin",
];
const FEMALE_VOICE_HINTS = [
  "female", "aria", "jenny", "michelle", "zira", "ava", "eva", "emma", "libby", "natasha", "clara",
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
  const male = MALE_VOICE_HINTS.some((hint) => name.includes(hint));
  const female = FEMALE_VOICE_HINTS.some((hint) => name.includes(hint));
  if (PREFERRED_GENDER === "female") {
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
    if (s > bestScore) { bestScore = s; best = v; }
  }
  return best || voices[0];
}

function refreshVoice() {
  tts.voice = pickVoice();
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
  utter.onstart = () => { ui.stopBtn.disabled = false; };
  utter.onend = utter.onerror = () => { ui.stopBtn.disabled = true; };
  window.speechSynthesis.speak(utter);
}

function stopSpeaking() {
  if (!tts.supported) return;
  window.speechSynthesis.cancel();
  tts.speaking = false;
  ui.stopBtn.disabled = true;
}

function setupVoiceControls() {
  if (!tts.supported) {
    ui.speakToggle.closest("label").hidden = true;
    ui.replayBtn.hidden = true;
    ui.stopBtn.hidden = true;
    ui.voiceUnsupported.hidden = false;
    return;
  }
  refreshVoice();
  if (typeof window.speechSynthesis.onvoiceschanged !== "undefined") {
    window.speechSynthesis.onvoiceschanged = refreshVoice;
  }
  ui.replayBtn.addEventListener("click", () => { if (tts.lastText) speak(tts.lastText); });
  ui.stopBtn.addEventListener("click", stopSpeaking);
}

let maybeSpeakReply = function (text) {
  if (!tts.supported) return;
  tts.lastText = text || "";
  ui.replayBtn.disabled = !tts.lastText;
  if (ui.speakToggle.checked && tts.lastText) speak(tts.lastText);
};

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
    ui.micBtn.hidden = true;
    ui.voiceUnsupported.hidden = false;
    return;
  }
  ui.micBtn.addEventListener("click", () => {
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
  stt.baseText = ui.msg.value.trim();
  stt.finalText = "";
  stt.fatalError = null;
  stt.listening = true;

  ui.micBtn.setAttribute("aria-pressed", "true");
  ui.micLabel.textContent = "Listening…";
  if (!keepSpeaking) setStatus("Listening — speak now.");

  if (callState.inCall) {
    stt.baseText = "";
    ui.msg.value = "";
  }

  recognition.onspeechstart = () => {
    if (tts.speaking) {
      stopSpeaking();
      tts.speaking = false;
      setStatus("Go ahead…");
    }
  };

  recognition.onresult = (event) => {
    let interim = "";
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const res = event.results[i];
      const transcript = (res[0] && res[0].transcript) || "";
      if (res.isFinal) stt.finalText += (stt.finalText ? " " : "") + transcript;
      else interim += transcript;
    }
    ui.msg.value = [stt.baseText, stt.finalText, interim].filter(Boolean).join(" ").trim();
  };

  recognition.onerror = (event) => {
    const err = event.error || "unknown";
    if (err === "not-allowed" || err === "service-not-allowed") {
      stt.fatalError = "Microphone permission denied. You can still type your message.";
    } else if (err === "audio-capture") {
      stt.fatalError = "No microphone detected.";
    } else if (err === "no-speech") {
      if (!callState.inCall) setStatus("Didn't catch any speech — try again.");
    } else if (err === "network") {
      setStatus("Speech recognition needs a network connection.");
    } else {
      setStatus(`Mic error: ${err}`);
    }
  };

  recognition.onend = () => {
    const finalLive = [stt.baseText, stt.finalText].filter(Boolean).join(" ").trim();
    if (finalLive) ui.msg.value = finalLive;
    const hadSpeech = !!stt.finalText;
    const fatal = stt.fatalError;
    stopListeningCleanup();

    if (fatal) {
      if (callState.inCall) endCall();
      setStatus(fatal);
      return;
    }

    if (hadSpeech && (ui.autosend.checked || callState.inCall)) {
      sendTurn();
    } else if (callState.inCall) {
      relistenInCall("silence");
    } else if (!hadSpeech) {
      setStatus("No speech captured.");
    }
  };

  try {
    recognition.start();
  } catch (e) {
    setStatus(`Could not start mic: ${e.message || e}`);
    stopListeningCleanup();
  }
}

function stopListening() {
  if (!stt.supported || !stt.listening) return;
  try { stt.recognition.stop(); } catch (e) { /* no-op */ }
}

function stopListeningCleanup() {
  stt.listening = false;
  stt.recognition = null;
  ui.micBtn.setAttribute("aria-pressed", "false");
  ui.micLabel.textContent = "Speak";
}

function relistenInCall(reason, delay = 350) {
  if (!callState.inCall || stt.listening) return;
  setTimeout(() => {
    if (callState.inCall && !stt.listening && !state.inFlight &&
        !window.speechSynthesis.speaking && !window.speechSynthesis.pending) {
      setStatus("Listening — go ahead.");
      startListening();
    }
  }, delay);
}

// ---------------------------------------------------------- Start Call mode

const callState = { inCall: false, greeted: false };

function setupStartCall() {
  if (!tts.supported || !stt.supported) {
    ui.callBtn.disabled = true;
    ui.callBtn.title = "Start Call needs both mic and speaker support — use Chrome or Edge.";
    return;
  }
  ui.callBtn.addEventListener("click", () => {
    if (callState.inCall) { endCall(); return; }
    beginCall();
  });
}

function beginCall() {
  callState.inCall = true;
  callState.greeted = false;
  setStartCallButton(true);

  if (stt.listening) {
    try { stt.recognition && stt.recognition.abort(); } catch (_) { /* no-op */ }
    stopListeningCleanup();
  }
  ui.msg.value = "";
  newCall(); // fresh transcript + session, seeded with the greeting
  if (!ui.speakToggle.checked) ui.speakToggle.checked = true;
  speakGreeting();
}

function speakGreeting() {
  if (callState.greeted) return;
  callState.greeted = true;

  if (window.speechSynthesis.speaking || window.speechSynthesis.pending) window.speechSynthesis.cancel();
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
      ui.stopBtn.disabled = true;
      setStatus("Your turn — go ahead.");
    } else {
      setStatus("Listening — you can interrupt.");
    }
    startListening({ keepSpeaking: duringSpeech });
  };
  const watchdog = setTimeout(() => openMic("watchdog timeout"), estMs);

  utter.onstart = () => {
    tts.speaking = true;
    ui.stopBtn.disabled = false;
    setStatus("Vynexa is greeting the caller…");
    if (bargeInEnabled()) setTimeout(() => openMic("barge-in", true), 450);
  };
  utter.onend = () => { tts.speaking = false; clearTimeout(watchdog); openMic("onend"); };
  utter.onerror = () => { tts.speaking = false; clearTimeout(watchdog); openMic("onerror"); };

  try { window.speechSynthesis.resume(); } catch (_) { /* noop */ }
  window.speechSynthesis.speak(utter);
}

function endCall() {
  callState.inCall = false;
  callState.greeted = false;
  setStartCallButton(false);
  stopSpeaking();
  if (stt.listening) stopListening();
  setStatus("Call ended.");
}

function setStartCallButton(active) {
  ui.callBtn.classList.toggle("end", active);
  ui.callLabel.textContent = active ? "End Call" : "Start Call";
}

// In-call: when Vynexa's reply finishes speaking, re-open the mic for the
// caller's next turn (duplex conversation). End Call is the only hang-up.
const _origMaybeSpeakReply = maybeSpeakReply;
maybeSpeakReply = function (text) {
  if (!callState.inCall) return _origMaybeSpeakReply(text);

  tts.lastText = text || "";
  ui.replayBtn.disabled = !tts.lastText;

  if (!tts.supported || !tts.lastText) {
    if (callState.inCall) setTimeout(() => startListening(), 250);
    return;
  }

  const cleaned = stripForSpeech(tts.lastText);
  if (window.speechSynthesis.speaking || window.speechSynthesis.pending) window.speechSynthesis.cancel();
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
    if (!duringSpeech) ui.stopBtn.disabled = true;
    setTimeout(() => {
      if (!callState.inCall) return;
      setStatus(duringSpeech ? "Listening — you can interrupt." : "Your turn — go ahead.");
      startListening({ keepSpeaking: duringSpeech });
    }, duringSpeech ? 0 : 350);
  };
  const wd = setTimeout(() => nextTurn("reply watchdog"), estMs);

  utter.onstart = () => {
    tts.speaking = true;
    ui.stopBtn.disabled = false;
    if (bargeInEnabled()) setTimeout(() => nextTurn("barge-in", true), 450);
  };
  utter.onend = () => { tts.speaking = false; clearTimeout(wd); nextTurn("reply onend"); };
  utter.onerror = () => { tts.speaking = false; clearTimeout(wd); nextTurn("reply onerror"); };

  try { window.speechSynthesis.resume(); } catch (_) { /* noop */ }
  window.speechSynthesis.speak(utter);
};

// ------------------------------------------------------------------ init

function setupComposer() {
  ui.sendBtn.addEventListener("click", () => sendTurn());
  ui.msg.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendTurn(); }
  });
  ui.newCallBtn.addEventListener("click", () => {
    if (callState.inCall) endCall();
    newCall();
    setStatus("New call started.");
  });
}

async function init() {
  setupTabs();
  setupMode();
  setupComposer();
  setupBehindTheScenes();
  setupVoiceControls();
  setupSTT();
  setupStartCall();
  owner.setup();
  drawer.setup();
  setInterval(refreshChip, 200);
  await loadConfig();
  newCall();
  loadSamples();
}

init();
