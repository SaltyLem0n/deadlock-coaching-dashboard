const $ = (id) => document.getElementById(id);

const clock = (seconds) => {
  if (seconds == null || Number.isNaN(Number(seconds))) return "—:—";
  const n = Math.max(0, Math.floor(Number(seconds)));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, "0")}`;
};

const number = (value) => Number(value).toLocaleString("en-US");

const signedNumber = (value) => {
  const n = Number(value);
  return n > 0 ? `+${n.toLocaleString("en-US")}` : n.toLocaleString("en-US");
};

const percent = (value) => `${(Number(value) * 100).toFixed(1)}%`;

let catalog = {};
let itemCatalog = {
  available: false,
  status: "unavailable",
  reason: "Item catalog artifact (live-v2/catalog/items.json) is not available yet.",
  items: [],
  byId: new Map(),
};
let itemCatalogFetched = false;
let itemCatalogFetchInFlight = false;
let busy = false;
let refreshQueued = false;
let controlsInitialized = false;
let toastTimer = null;
let currentResultSession = null;
let playbackAction = "pause";
let playbackWritePending = false;
let resultWritePending = false;
let playbackStartPending = false;
let randomRecordingsAvailable = false;
let latestState = null;
let matchRequestPromise = null;
let matchActionVersion = 0;
let connectAttempt = null;
let connectionError = "";
let dashboardOffline = false;
let stopWritePending = false;
let connectionPhaseKey = "";
let connectionPhaseStarted = 0;

const setText = (node, value) => {
  if (node && node.textContent !== value) node.textContent = value;
};

// Pure presentation mapping: received telemetry and model readiness are separate.
function connectionPresentation(state, local, now = Date.now()) {
  if (local.error) return {visible: true, busy: false, kind: "error", phase: "Connection error", text: local.error};
  if (local.offline) return {visible: true, busy: false, kind: "error", phase: "Dashboard offline", text: "The local dashboard is not responding. Check that its server is running."};
  if (local.stopping) return {visible: true, busy: true, kind: "loading", phase: "Stopping", text: "Stopping the current connection or replay…"};
  if (local.recording) return {visible: true, busy: true, kind: "loading", phase: "Loading recording", text: "Loading saved recorded observations…"};
  const pending = local.awaitingConnection;
  const status = pending ? "connecting" : state?.mode === "live" ? state.status : null;
  const phases = {connecting: "Finding broadcast", buffering: "Waiting for telemetry", reconnecting: "Reconnecting"};
  if (phases[status]) {
    const text = status === "buffering" ? "Broadcast found. Waiting for complete player and clock data."
      : status === "reconnecting" ? "Reconnecting to the spectator broadcast."
      : "Finding the spectator broadcast and waiting for data.";
    return {visible: true, busy: true, kind: "loading", phase: phases[status],
      text: text + (now - local.since >= 15000 ? " Still waiting for provider data; you can use Stop collecting to cancel." : "")};
  }
  if (status === "rate_limited") {
    const retry = state.cooldown?.retry_at;
    return {visible: true, busy: false, kind: "waiting", phase: "Provider quota wait",
      text: (state.message || "Waiting for the provider quota.") + (retry ? ` Retry permitted after ${new Date(retry * 1000).toLocaleTimeString()}.` : " Follow the provider retry time.")};
  }
  if (status === "error") return {visible: true, busy: false, kind: "error", phase: "Connection error", text: state.message || "Connection failed. Check the match ID and try again."};
  if (status === "live" && state.stale) return {visible: true, busy: false, kind: "waiting", phase: "Stale telemetry", text: "The received feed is stale. Displayed observations are historical."};
  if (status === "live") return {visible: true, busy: false, kind: "ready", phase: "Receiving telemetry",
    text: "Match telemetry received." + (!(state.primary_prediction || state.live_prediction)?.available ? " The model is still gated; see its status below." : "")};
  if (status === "stopped" || status === "ended") return {visible: true, busy: false, kind: "waiting", phase: status === "stopped" ? "Stopped" : "Finished", text: state.message || "Collection is no longer active."};
  return {visible: false, busy: false, kind: "ready", phase: "", text: ""};
}

function updateConnectionFeedback() {
  const state = latestState;
  const pending = Boolean(connectAttempt?.awaitingState);
  const key = `${state?.session_id || "none"}:${pending ? "request" : state?.status || "idle"}`;
  if (key !== connectionPhaseKey) {
    connectionPhaseKey = key;
    connectionPhaseStarted = pending ? connectAttempt.started : Date.now();
  }
  const view = connectionPresentation(state, {error: connectionError, offline: dashboardOffline,
    stopping: stopWritePending, recording: playbackStartPending, awaitingConnection: pending,
    since: connectionPhaseStarted});
  const feedback = $("connection-feedback");
  if (feedback) {
    feedback.hidden = !view.visible;
    feedback.classList.toggle("is-loading", view.kind === "loading");
    feedback.classList.toggle("is-error", view.kind === "error");
    feedback.classList.toggle("is-waiting", view.kind === "waiting");
    setText($("connection-feedback-text"), view.text);
  }
  $("connect-form").setAttribute("aria-busy", String(view.busy));
  const submit = $("connect-submit") || $("connect-form").querySelector('button[type="submit"]');
  if (submit) {
    submit.disabled = view.busy || Boolean(matchRequestPromise) || stopWritePending;
    setText(submit, playbackStartPending ? "Loading recording…" : stopWritePending ? "Stopping…" : view.busy ? "Connecting…" : "Connect live match");
  }
  $("stop").disabled = stopWritePending;
  for (const id of ["playback", "playback-pilot", "playback-random", "playback-main-model"]) {
    $(id).disabled = Boolean(matchRequestPromise) || playbackStartPending || stopWritePending || (id === "playback-random" && !randomRecordingsAvailable);
  }
  let mode = state?.mode === "recorded" ? "Recorded" : state?.mode === "live" ? "Live" : "Standby";
  if (state?.mode === "recorded" && state.playback?.state === "paused") mode = "Paused replay";
  if (state?.mode === "live" && state.stale) mode = "Live · stale";
  setText($("compact-mode"), pending ? "Connecting" : mode);
  if ($("compact-mode")) $("compact-mode").className = `compact-mode ${pending ? "is-waiting" : state?.mode === "recorded" ? "is-recorded" : state?.stale || view.kind === "waiting" ? "is-waiting" : view.kind === "error" ? "is-error" : state?.mode === "live" ? "is-live" : ""}`;
  setText($("compact-match"), pending ? `Match ${connectAttempt.matchId}` : state?.match_id ? `Match ${state.match_id}` : "No match");
  setText($("compact-clock"), pending ? "—:—" : clock(state?.snapshot?.observed_seconds));
  setText($("compact-phase"), view.phase || (state?.playback?.state === "paused" ? "Paused" : statusNames[state?.status] || "Ready"));
  syncReplayControls(state);
}

function syncReplayControls(state) {
  const playback = state?.playback?.state;
  const active = state?.mode === "recorded" && ["running", "paused"].includes(playback);
  playbackAction = playback === "paused" ? "resume" : "pause";
  const label = playbackWritePending ? "Updating replay…" : playback === "finished" ? "Replay finished" : playback === "stopped" ? "Replay stopped" : playback === "paused" ? "Resume replay" : "Pause replay";
  const toggle = $("replay-toggle");
  toggle.hidden = state?.mode !== "recorded";
  const pending = playbackWritePending || stopWritePending || Boolean(matchRequestPromise) || playbackStartPending;
  toggle.disabled = !active || pending;
  setText(toggle, label);
  const floating = $("floating-replay");
  if (floating) {
    floating.hidden = !active;
    floating.disabled = pending;
    floating.classList.toggle("is-paused", playback === "paused");
    setText($("floating-replay-label"), label);
    setText($("floating-replay-icon"), playback === "paused" ? "▶" : "Ⅱ");
  }
  const replayState = $("replay-state");
  replayState.hidden = state?.mode !== "recorded";
  setText(replayState, ({running: "Playing recorded observations", paused: "Replay paused — clock and observations are frozen", finished: "Playback finished", stopped: "Playback stopped"})[playback] || "Preparing replay");
}

function initializeUsability() {
  const sidebar = $("controls-sidebar"), drawer = $("controls-drawer"), opener = $("controls-toggle");
  const header = document.querySelector(".wiki-topbar");
  const updateHeader = () => document.documentElement.style.setProperty("--topbar-height", `${Math.ceil(header.getBoundingClientRect().height)}px`);
  updateHeader();
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(updateHeader).observe(header);
  window.addEventListener("resize", updateHeader);
  if (sidebar && drawer && opener) {
    const mobile = window.matchMedia("(max-width: 920px)");
    const cleanup = () => {
      document.body.classList.remove("drawer-open");
      document.documentElement.classList.remove("drawer-open");
      opener.setAttribute("aria-expanded", "false");
    };
    const layout = () => {
      if (mobile.matches) {
        if (sidebar.parentElement !== drawer) drawer.append(sidebar);
      } else {
        const focused = document.activeElement;
        if (drawer.open) drawer.close();
        cleanup();
        if (sidebar.parentElement !== $("desk-top").parentElement) $("desk-top").before(sidebar);
        if (sidebar.contains(focused)) focused.focus({preventScroll: true});
      }
      updateHeader();
    };
    opener.addEventListener("click", () => {
      if (!mobile.matches || drawer.open) return;
      drawer.showModal();
      document.body.classList.add("drawer-open");
      document.documentElement.classList.add("drawer-open");
      opener.setAttribute("aria-expanded", "true");
      $("controls-close").focus({preventScroll: true});
    });
    $("controls-close").addEventListener("click", () => drawer.close());
    drawer.addEventListener("close", () => {
      cleanup();
      if (mobile.matches) opener.focus({preventScroll: true});
    });
    drawer.addEventListener("click", (event) => {
      if (event.target !== drawer) return;
      const r = drawer.getBoundingClientRect();
      if (event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom) drawer.close();
    });
    mobile.addEventListener("change", layout);
    layout();
  }
  const top = $("back-to-top");
  if (top) {
    const showTop = () => { top.hidden = window.scrollY <= 300; };
    window.addEventListener("scroll", showTop, {passive: true});
    top.addEventListener("click", () => {
      window.scrollTo({top: 0, behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth"});
      $("desk-top").focus({preventScroll: true});
    });
    showTop();
  }
  const notice = $("toast");
  if (notice && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(() => document.documentElement.style.setProperty("--toast-clearance", notice.hidden ? "0px" : `${Math.ceil(notice.getBoundingClientRect().height) + 16}px`)).observe(notice);
  }
}

// Scoped role-editor and core-item state to preserve focus across 1.5s refreshes and prevent races.
let activeSessionId = null;
let activeMatchId = null;
let activeMode = null;
let activeScopeKey = "";
let lastServerRoleRevision = -1;
let renderedRoleRosterKey = "";
let coachingWriteQueue = Promise.resolve();
let refreshSeq = 0;
let lastAppliedRefreshSeq = 0;
const roleRowMap = new Map();
const confirmedRolesBySlot = new Map();
const desiredRolesBySlot = new Map();
const slotSeq = new Map();
const pendingSlots = new Map();
const slotQueues = new Map();
const confirmedCoreItemsBySlot = new Map();
const desiredCoreItemsBySlot = new Map();
const coreSlotSeq = new Map();
const pendingCoreSlots = new Map();

const statusNames = {
  idle: "Ready",
  connecting: "Connecting",
  buffering: "Buffering",
  live: "Live broadcast",
  recorded: "Recorded playback",
  ended: "Finished",
  stopped: "Stopped",
  error: "Connection error",
  rate_limited: "Rate limited",
  reconnecting: "Reconnecting",
};

// Central team display map. Sides are the stable identifiers; names are display-only and are
// refreshed from the server's `team_display` payload (never compared as literals to pick a side).
let teamDisplay = {
  team_a: { side: "team_a", name: "Hidden King" },
  team_b: { side: "team_b", name: "The Archmother" },
};

// Old saved-session labels resolve to a side at the display boundary (the data is never rewritten).
const LABEL_ALIASES = {
  "hidden king": "team_a",
  "amber hand": "team_a",
  "the archmother": "team_b",
  "sapphire flame": "team_b",
};

const sideFromLabel = (label) =>
  label == null ? null : LABEL_ALIASES[String(label).trim().toLowerCase()] || null;

const teamName = (side) => teamDisplay[side]?.name || (side === "team_b" ? "The Archmother" : "Hidden King");

// Prefer the canonical predicted side; fall back to a legacy label alias.
const predictedSide = (prediction) =>
  prediction?.predicted_side || sideFromLabel(prediction?.predicted_winner);
const soulLeadSide = (prediction) =>
  prediction?.soul_lead_side || sideFromLabel(prediction?.soul_lead_winner);
const sideLabel = (side, fallback) => (side ? teamName(side) : fallback ?? "—");

function applyTeamDisplay(map) {
  if (map && typeof map === "object") {
    for (const side of ["team_a", "team_b"]) {
      if (map[side]?.name) teamDisplay[side] = { ...teamDisplay[side], ...map[side] };
    }
  }
  const names = { a: teamName("team_a"), b: teamName("team_b") };
  const set = (id, value) => {
    const node = $(id);
    if (node && node.textContent !== value) node.textContent = value;
  };
  set("team-a-name", names.a);
  set("team-b-name", names.b);
  set("chart-team-a", names.a);
  set("chart-team-b", names.b);
  set("experimental-scale-label", `${names.a} model score`);
  const aria = (id, value) => {
    const node = $(id);
    if (node && node.getAttribute("aria-label") !== value) node.setAttribute("aria-label", value);
  };
  aria("team-a-roster", `${names.a} roster`);
  aria("team-b-roster", `${names.b} roster`);
  aria("soul-chart", `Observed ${names.a} minus ${names.b} soul gap over match time`);
  aria("history", `Experimental ${names.a} model score over observed match time`);
  const focus = $("focus-side");
  if (focus) {
    for (const option of focus.options) {
      const label =
        option.value === "team_a"
          ? `${names.a} (Team A)`
          : option.value === "team_b"
            ? `${names.b} (Team B)`
            : null;
      if (label && option.textContent !== label) option.textContent = label;
    }
  }
}

async function post(path, body = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  let data = {};
  try {
    data = await response.json();
  } catch {
    data = {};
  }
  if (!response.ok) {
    const err = new Error(data.error || `Request failed (HTTP ${response.status}).`);
    err.status = response.status;
    err.conflict = Boolean(data.conflict);
    throw err;
  }
  return data;
}

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    node.hidden = true;
  }, 6500);
}

function text(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value;
  if (className) node.className = className;
  return node;
}

function setRoleEditorStatus(message, isError = false) {
  const el = $("role-editor-status");
  if (!el) return;
  if (!message) {
    el.hidden = true;
    el.textContent = "";
    el.className = "role-editor-status";
    return;
  }
  el.hidden = false;
  el.textContent = message;
  el.className = "role-editor-status" + (isError ? " is-error" : "");
}

function resetRoleEditorState() {
  lastServerRoleRevision = -1;
  renderedRoleRosterKey = "";
  roleRowMap.clear();
  confirmedRolesBySlot.clear();
  desiredRolesBySlot.clear();
  slotSeq.clear();
  pendingSlots.clear();
  slotQueues.clear();
  confirmedCoreItemsBySlot.clear();
  desiredCoreItemsBySlot.clear();
  coreSlotSeq.clear();
  pendingCoreSlots.clear();
  setRoleEditorStatus("", false);
}

function teamRows(players, team, target) {
  const body = $(target);
  body.replaceChildren();
  const roster = players
    .filter((p) => p.team === team)
    .sort((a, b) => b.souls - a.souls || a.slot - b.slot);
  const assets = globalThis.DeadlockDesk?.assets;
  for (let i = 0; i < 6; i++) {
    const tr = document.createElement("tr");
    const p = roster[i];
    if (!p) {
      for (let c = 0; c < 5; c++) tr.append(text("td", "—", "empty"));
    } else {
      const heroName = catalog[p.hero_id] || `Hero ${p.hero_id}`;
      const heroCell = document.createElement("td");
      heroCell.className = "scoreboard-hero-cell";
      if (assets) {
        heroCell.append(assets.buildHeroPortrait(p.hero_id, heroName, { size: "sm", decorative: true }));
      }
      heroCell.append(text("span", heroName, "scoreboard-hero-name"));
      tr.append(heroCell);
      for (const field of ["souls", "kills", "deaths", "assists"]) {
        tr.append(text("td", number(p[field])));
      }
    }
    body.append(tr);
  }
  return roster;
}

function totals(roster, prefix) {
  const sum = (field) => roster.reduce((n, p) => n + p[field], 0);
  $(prefix + "-souls").textContent = roster.length ? number(sum("souls")) : "—";
  $(prefix + "-combat").textContent = roster.length
    ? `Cumulative K ${sum("kills")} · D ${sum("deaths")} · A ${sum("assists")}`
    : "Kills — · Deaths — · Assists —";
}

function formatVerifiedGroupQuality(label, verified, rawCount, unverifiedStatus = "unavailable", unverifiedDetail = "") {
  const hasCount = rawCount != null && Number.isFinite(Number(rawCount));
  const count = hasCount ? Math.max(0, Math.min(12, Math.trunc(Number(rawCount)))) : null;
  if (!verified) {
    const details = [];
    if (hasCount) details.push(`${count}/12`);
    if (unverifiedDetail) details.push(unverifiedDetail);
    return details.length
      ? `${label} ${unverifiedStatus} (${details.join("; ")})`
      : `${label} ${unverifiedStatus}`;
  }
  if (!hasCount) return `${label} unavailable`;
  if (count <= 0) return `${label} unavailable (0/12)`;
  if (count < 12) return `${label} partial (${count}/12)`;
  return `${label} ready (12/12)`;
}

function summarizeSourceQuality(sourceQuality) {
  if (!sourceQuality) return "Source capability: waiting for match telemetry.";
  if (!sourceQuality.coverage) return "Verified source capabilities loaded · Waiting for match telemetry.";
  const sem = sourceQuality.semantics || {};
  const cov = sourceQuality.coverage || {};
  const staleDcCount = Number(sourceQuality.disconnected_controller_count || 0);
  const coreFresh = sourceQuality.core_economy_fresh !== false && staleDcCount === 0;
  const coreComplete = cov.core_complete !== false;
  const coreLabel = !coreFresh
    ? staleDcCount > 0
      ? `Economy/KDA stale (${staleDcCount} DC controller${staleDcCount === 1 ? "" : "s"})`
      : "Economy/KDA stale"
    : coreComplete
      ? "Economy/KDA ready"
      : "Economy/KDA incomplete";
  const parts = [
    coreLabel,
    formatVerifiedGroupQuality("Life/respawn", Boolean(sem.life_respawn_verified), cov.alive_verified_count, "unavailable", "verification pending"),
    formatVerifiedGroupQuality("Inventory", Boolean(sem.inventory_upgrades_verified), cov.inventory_verified_count, "unavailable"),
    formatVerifiedGroupQuality("Unspent souls", Boolean(sem.unspent_souls_verified), cov.unspent_souls_verified_count, "unverified"),
  ];
  const issues = Array.isArray(sourceQuality.issues) && sourceQuality.issues.length
    ? ` · Note: ${sourceQuality.issues[0]}`
    : "";
  return `Source quality: ${parts.join(" · ")}${issues}`;
}

function formatEvaluationWarning(isExp, evalSummary, isAvailable, status) {
  const failsSoulBaseline = evalSummary?.measured_test_beats_soul_lead_logistic === false;
  if (!isExp && !(isAvailable && failsSoulBaseline)) return "";
  if (isAvailable) {
    return failsSoulBaseline
      ? "Experimental: held-out testing did not outperform the soul-lead baseline; use these estimates for testing."
      : "Experimental: this model is not production-approved; use these estimates for testing.";
  }
  if (status === "experimental_blocked") {
    return failsSoulBaseline
      ? "Experimental model blocked: held-out testing did not outperform the soul-lead baseline."
      : "Experimental model blocked: not approved as a calibrated production candidate.";
  }
  return failsSoulBaseline
    ? "Experimental model active (currently gated): held-out testing did not outperform the soul-lead baseline."
    : "Experimental model active (currently gated): not production-approved.";
}

function appendEvaluationDetails(advEl, evalSummary) {
  if (!evalSummary || typeof evalSummary !== "object") return;
  const parts = [];
  if (evalSummary.unique_match_count != null) {
    parts.push(`${evalSummary.unique_match_count} held-out matches`);
  }
  if (evalSummary.match_balanced_brier != null) {
    parts.push(`Calibrated Brier ${Number(evalSummary.match_balanced_brier).toFixed(4)}`);
  }
  if (evalSummary.paired_brier_delta_vs_ref != null) {
    const delta = Number(evalSummary.paired_brier_delta_vs_ref);
    parts.push(`Delta vs soul-lead ${delta >= 0 ? "+" : ""}${delta.toFixed(4)}`);
  }
  if (evalSummary.match_balanced_auroc != null) {
    parts.push(`AUROC ${Number(evalSummary.match_balanced_auroc).toFixed(4)}`);
  }
  if (typeof evalSummary.measured_test_beats_soul_lead_logistic === "boolean") {
    parts.push(`Beats soul-lead: ${evalSummary.measured_test_beats_soul_lead_logistic ? "Yes" : "No"}`);
  }
  if (parts.length) {
    advEl.append(text("p", `Held-out evaluation: ${parts.join(" · ")}`));
  }
  const bandEntries =
    evalSummary.test_time_band_unique_matches && typeof evalSummary.test_time_band_unique_matches === "object"
      ? Object.entries(evalSummary.test_time_band_unique_matches)
      : [];
  if (bandEntries.length) {
    advEl.append(
      text(
        "p",
        `Test band match counts: ${bandEntries.map(([band, count]) => `${band}m: ${count}`).join(", ")}`,
      ),
    );
  }
  for (const reason of evalSummary.blocking_reasons || []) {
    advEl.append(text("p", `Blocking reason: ${reason}`));
  }
  for (const caveat of evalSummary.negative_results_and_caveats || []) {
    advEl.append(text("p", `Manifest caveat: ${caveat}`));
  }
}

function renderMainModel(state) {
  const p = state.primary_prediction;
  if (!$("main-model-section") || !p) return;
  const available = p.available && !dashboardOffline;
  setText($("main-model-badge"), available ? "Recorded estimate" : "Input gated");
  setText($("main-model-headline"), available
    ? `${teamName("team_a")} ${percent(p.prob_team_a)} · ${teamName("team_b")} ${percent(p.prob_team_b)}`
    : dashboardOffline ? "Primary estimate unavailable · dashboard offline" : "Primary estimate unavailable · inputs unverified");
  setText($("main-model-detail"), available
    ? `Observed ${clock(p.observed_seconds)} · ${p.model_version} / ${p.arm} · ${p.feature_count} features · ${p.qualification}`
    : p.reason);
  $("main-model-scale").hidden = !available;
  if (available) {
    setText($("main-model-a"), `${teamName("team_a")} ${percent(p.prob_team_a)}`);
    setText($("main-model-b"), `${teamName("team_b")} ${percent(p.prob_team_b)}`);
    $("main-model-bar").style.width = percent(p.prob_team_a);
  }
  $("main-model-blockers").replaceChildren(...(p.live_blockers || []).map(item => text("li", item)));
  if (p.live_input_status) {
    const status = p.live_input_status;
    $("main-model-blockers").append(text("li", status.core_projection_ready
      ? `${status.core_feature_columns.length} economy/death features projected at actual ${clock(status.observed_seconds)}; ${status.objective_feature_columns_unverified.length} objective features remain unverified. ${status.reason}`
      : status.reason));
  }
  $("main-model-history").replaceChildren(...(state.main_score_history || []).slice(-30).map(item =>
    text("p", `${clock(item.seconds)} · ${teamName("team_a")} ${percent(item.prob_team_a)} · ${teamName("team_b")} ${percent(item.prob_team_b)}`)));
  const aggregate = state.recording_format === "bulk_metadata";
  for (const id of ["live-v2-section", "scoreboard-section", "checkpoints-section", "coaching-section", "timeline-section", "match-result-section", "historical-model-section"]) {
    if ($(id)) $(id).hidden = aggregate;
  }
  if (aggregate) setText($("roster-count"), "Aggregate metadata · hero roster unavailable");
}

function renderLiveV2Prediction(livePred, sourceQuality, state) {
  const comparison = state?.demo_comparison;
  const comparisonObservation = $("demo-comparison-observation");
  if (comparisonObservation) {
    const available = Boolean(comparison?.available);
    $("demo-comparison-baseline").textContent = available ? percent(comparison.baseline_prob_coached_team) : "—";
    $("demo-comparison-model").textContent = available ? percent(comparison.model_prob_coached_team) : "—";
    $("demo-comparison-team").textContent = available ? `${teamName(comparison.coached_team)} win estimate` : "Coached team win estimate";
    comparisonObservation.textContent = available
      ? `Same observed time ${clock(comparison.observed_seconds)} · ${state?.mode === "recorded" ? "Recorded playback (not live)" : "Spectator broadcast (delayed)"}`
      : comparison?.reason || "Waiting for the same verified observation for both estimates.";
  }
  const card = $("live-v2-section");
  const badge = $("live-v2-badge");
  const headline = $("live-v2-headline");
  const warningEl = $("live-v2-warning");
  const scale = $("live-v2-scale");
  const coachedLbl = $("live-v2-coached-label");
  const oppLbl = $("live-v2-opponent-label");
  const bar = $("live-v2-bar");
  const detail = $("live-v2-detail");
  const qualityEl = $("live-v2-quality");
  const advEl = $("live-v2-advanced");
  if (!card || !badge || !headline) return;

  card.classList.remove("is-available", "is-blocked", "is-experimental", "amber-call", "sapphire-call");
  badge.className = "model-chip";

  const lp = livePred || {};
  const sq = lp.source_quality || sourceQuality;
  const evalSummary = lp.evaluation_summary || sq?.model?.evaluation_summary || null;
  const releaseStatus = lp.release_status || sq?.model?.release_status || evalSummary?.release_status || null;
  const isExp = releaseStatus === "evaluated_experimental";
  const isAvailable = Boolean(lp.available && lp.prob_coached_team != null && lp.prob_opponent_team != null);

  if (qualityEl) {
    qualityEl.textContent = summarizeSourceQuality(sq);
  }
  if (warningEl) {
    const warningText = formatEvaluationWarning(isExp, evalSummary, isAvailable, lp.status);
    warningEl.textContent = warningText;
    warningEl.hidden = !warningText;
  }

  if (isAvailable) {
    const coachedSide = lp.coached_team === "team_b" ? "team_b" : "team_a";
    const oppSide = coachedSide === "team_b" ? "team_a" : "team_b";
    const coachedName = teamName(coachedSide);
    const oppName = teamName(oppSide);

    card.classList.add("is-available");
    if (isExp) card.classList.add("is-experimental");
    card.classList.add(coachedSide === "team_a" ? "amber-call" : "sapphire-call");

    badge.textContent = isExp ? "Experimental" : "Active · Calibrated";
    badge.classList.add(isExp ? "chip-na" : "chip-available");
    headline.textContent = `${coachedName} ${percent(lp.prob_coached_team)} · ${oppName} ${percent(lp.prob_opponent_team)}`;

    scale.hidden = false;
    coachedLbl.textContent = `${coachedName} ${percent(lp.prob_coached_team)}`;
    oppLbl.textContent = `${oppName} ${percent(lp.prob_opponent_team)}`;
    bar.style.width = `${Math.max(0, Math.min(100, Number(lp.prob_coached_team) * 100)).toFixed(1)}%`;
    bar.className = coachedSide === "team_a" ? "is-team-a" : "is-team-b";

    const freshnessTxt =
      state?.mode === "recorded"
        ? "Completed playback (not live)"
        : lp.freshness?.received_age_seconds != null
          ? `Live · received ${Math.floor(lp.freshness.received_age_seconds)}s ago (broadcast delayed)`
          : "Live broadcast (broadcast delayed)";
    const bandTxt = lp.time_band ? `Band ${lp.time_band}m` : "Continuous";
    const covTxt =
      lp.time_coverage_status === "extrapolated_beyond_trained_max"
        ? "beyond trained max time (extrapolated)"
        : lp.coverage_status === "degraded_partial_groups"
          ? "partial verified groups"
          : lp.time_coverage_status || "covered";
    detail.textContent = `Observed ${clock(lp.observed_seconds)} · ${freshnessTxt} · ${bandTxt} (${covTxt}) · ${lp.qualification || lp.release_status || "Candidate"}.`;
  } else {
    scale.hidden = true;
    bar.style.width = "0%";
    card.classList.add("is-blocked");
    if (isExp) card.classList.add("is-experimental");
    badge.classList.add("chip-unavailable");

    const status = lp.status || "pending_training";
    const badgeLabels = {
      pending_training: "Pending training",
      blocked_stale: "Stale · Blocked",
      blocked_stale_core: "DC · Core stale",
      blocked_time_coverage: "Coverage gated",
      blocked_missing_verified_groups: "Telemetry gated",
      blocked_missing_core: "Waiting core stats",
      experimental_blocked: "Experimental gated",
      rejected_synthetic: "Rejected test model",
      invalid_active_model: "Invalid model config",
      waiting_telemetry: "Waiting telemetry",
      inactive: "Model disabled",
    };
    badge.textContent = badgeLabels[status] || "Unavailable";
    headline.textContent =
      status === "pending_training"
        ? "Live continuous estimate unavailable — model training pending"
        : status === "blocked_stale"
          ? "Live continuous estimate paused — feed is stale"
          : status === "blocked_stale_core"
            ? "Live continuous estimate paused — disconnected player controller telemetry stale"
            : "Live continuous estimate unavailable";
    detail.textContent = status === "pending_training"
      ? "The continuous model is awaiting training and evaluation. Historical checkpoint comparisons remain available."
      : lp.reason ||
        (Array.isArray(lp.gate_reasons) && lp.gate_reasons[0]) ||
        "Waiting for an evaluated model and complete match telemetry.";
  }

  if (advEl) {
    advEl.replaceChildren();
    const versionTxt = lp.model_version || sq?.model?.model_version || "None activated";
    const qualTxt = lp.qualification || sq?.model?.qualification || "Not activated";
    const covTxt = lp.coverage_status || "unavailable";
    const timeCovTxt = lp.time_coverage_status || "unassessed";
    const bandTxt = lp.time_band || "—";
    advEl.append(text("p", `Model version: ${versionTxt} (${qualTxt})`));
    advEl.append(text("p", `Time band: ${bandTxt} · Time coverage: ${timeCovTxt} · Gate status: ${covTxt}`));
    appendEvaluationDetails(advEl, evalSummary);
    if (Array.isArray(lp.gate_reasons) && lp.gate_reasons.length) {
      advEl.append(text("p", `Gate reasons: ${lp.gate_reasons.join("; ")}`));
    }
    if (lp.freshness?.spectator_delay_note) {
      advEl.append(text("p", lp.freshness.spectator_delay_note));
    }
  }
}

function renderActiveBanner(activeItem, comeback12m, seconds) {
  const label = $("active-checkpoint-label");
  const winner = $("active-checkpoint-winner");
  const detail = $("active-checkpoint-detail");
  const mainPanel = winner.closest(".banner-main");

  mainPanel.classList.remove("amber-call", "sapphire-call");
  if (activeItem && activeItem.prediction) {
    const p = activeItem.prediction;
    const min = activeItem.cutoff_seconds / 60;
    const side = predictedSide(p);
    label.textContent = `Latest evaluated checkpoint · ${min}:00 (${p.model})`;
    winner.textContent = `${sideLabel(side, p.predicted_winner)} favored`;
    if (side === "team_a") mainPanel.classList.add("amber-call");
    else if (side === "team_b") mainPanel.classList.add("sapphire-call");
    const lagNote = p.lag_seconds > 0 ? ` (${p.lag_seconds.toFixed(2)}s before cutoff)` : "";
    detail.textContent = `${teamName("team_a")} score ${percent(p.score_team_a)} (threshold ${percent(p.threshold)}) · Soul-lead rule: ${sideLabel(soulLeadSide(p), p.soul_lead_winner)} · Observed ${clock(p.observed_seconds)}${lagNote}. Model scores are not calibrated win probabilities.`;
  } else {
    label.textContent = "Latest evaluated checkpoint (ICT 324)";
    winner.textContent =
      seconds == null
        ? "Waiting for match connection"
        : seconds > 541
          ? "No evaluated checkpoint captured"
          : `Waiting for 9:00 checkpoint (current ${clock(seconds)})`;
    detail.textContent =
      seconds != null && seconds > 541
        ? "Earlier results cannot be reconstructed using later observations. Check each cutoff below for availability."
        : "Between 9:00, 15:00, and 20:00, the latest evaluated model result stays visible here while live telemetry and coaching prompts update.";
  }

  const cbBox = $("comeback-12m-box");
  const cbBadge = $("comeback-12m-badge");
  const cbStatus = $("comeback-12m-status");
  const cbDetail = $("comeback-12m-detail");

  cbBox.classList.remove("is-available", "is-unavailable", "is-not-applicable");
  cbBadge.className = "model-chip";

  if (comeback12m) {
    const cbState = comeback12m.status || (comeback12m.available ? "available" : "unavailable");
    if (cbState === "available" && comeback12m.comeback_probability != null) {
      cbBox.classList.add("is-available");
      cbBadge.textContent = "Available";
      cbBadge.classList.add("chip-available");
      cbStatus.textContent = `${sideLabel(comeback12m.trailing_side || sideFromLabel(comeback12m.trailing_team), comeback12m.trailing_team)}: ${percent(comeback12m.comeback_probability)} comeback`;
      const deltaStr = signedNumber(comeback12m.deficit_change_3min);
      const reversalNote = comeback12m.lead_reversed ? " · lead reversal from 9:00" : "";
      const thrPct = Math.round((comeback12m.threshold ?? 0.5) * 100);
      cbDetail.textContent = `Deficit ${number(comeback12m.soul_deficit)} souls at ${clock(comeback12m.observed_seconds)} (9:00→12:00 change: ${deltaStr}${reversalNote}) · ${comeback12m.predicted_comeback ? "Above" : "Below"} ${thrPct}% threshold.`;
    } else if (cbState === "not_applicable") {
      cbBox.classList.add("is-not-applicable");
      cbBadge.textContent = "Not applicable";
      cbBadge.classList.add("chip-na");
      cbStatus.textContent = "Not applicable (equal souls at 12:00)";
      cbDetail.textContent =
        comeback12m.reason ||
        comeback12m.unavailable_reason ||
        "Both teams had identical souls at 12:00; the trailing-team comeback model does not apply.";
    } else {
      cbBox.classList.add("is-unavailable");
      cbBadge.textContent = "Unavailable";
      cbBadge.classList.add("chip-unavailable");
      cbStatus.textContent = "12:00 comeback model unavailable";
      cbDetail.textContent =
        comeback12m.reason ||
        comeback12m.unavailable_reason ||
        "Complete 9:00 and 12:00 observations within 1.0s of each cutoff are required.";
    }
  } else {
    cbBadge.textContent = "Pending";
    cbStatus.textContent =
      seconds != null && seconds > 725 ? "12:00 frame not captured" : "Waiting for 12:00 frame";
    cbDetail.textContent =
      "ICT 336 Logistic Regression comeback model (Brier 0.2165 vs 0.2508 dummy). Requires valid 9:00 and 12:00 snapshots.";
  }
}

function renderCheckpoints(items, activeCutoff, seconds) {
  const root = $("checkpoints");
  root.replaceChildren();
  for (const item of items) {
    const card = text("article", "", "checkpoint");
    card.append(text("span", `${item.cutoff_seconds / 60}:00`, "minute"));
    const p = item.prediction;
    if (p) {
      card.classList.add("captured");
      if (item.cutoff_seconds === activeCutoff) card.classList.add("latest-active");
      const side = predictedSide(p);
      if (side === "team_a") card.classList.add("amber-call");
      card.append(text("strong", sideLabel(side, p.predicted_winner)));
      card.append(
        text("p", `${teamName("team_a")} score ${percent(p.score_team_a)} · threshold ${percent(p.threshold)}`),
      );
      card.append(
        text("p", `Soul-lead rule: ${sideLabel(soulLeadSide(p), p.soul_lead_winner)}`),
      );
      card.append(
        text(
          "p",
          `${p.model} · observed ${clock(p.observed_seconds)}${p.lag_seconds > 0 ? ` (${p.lag_seconds.toFixed(2)}s before cutoff)` : ""}`,
        ),
      );
    } else {
      const reason =
        item.unavailable_reason ||
        (seconds == null ? "Waiting for match data" : `Waiting for ${clock(item.cutoff_seconds)}`);
      card.append(text("strong", reason, "wait"));
      if (item.cutoff_seconds === 1200) {
        card.append(text("p", "Requires the 15:00 soul observation for 15m→20m growth."));
      }
    }
    root.append(card);
  }
}

const DEFAULT_TEAM_READINESS_NOTE =
  "Souls held by dead heroes represent temporarily unavailable combat economy while dead — these souls are not lost currency, no score penalty is manually applied, and readiness counts do not claim guaranteed power spikes or fixed outcome percentages.";

const validNonNegNum = (val) => typeof val === "number" && Number.isFinite(val) && val >= 0;

function formatRespawnSeconds(seconds) {
  return Number.isInteger(seconds) ? `${seconds}s` : `${Number(seconds.toFixed(1))}s`;
}

function renderTeamReadinessSide(prefix, roleLabel, summary, fallbackSide, isHistorical) {
  const titleEl = $(`team-readiness-${prefix}-title`);
  const badgeEl = $(`team-readiness-${prefix}-badge`);
  const metricsEl = $(`team-readiness-${prefix}-metrics`);
  if (!titleEl || !badgeEl || !metricsEl) return;

  const side = summary?.side || fallbackSide || null;
  const resolvedName = side ? teamName(side) : summary?.team || null;
  titleEl.textContent = resolvedName ? `${roleLabel}: ${resolvedName}` : `${roleLabel} team`;

  const complete = Boolean(summary?.roster_complete);
  const aliveOk = Boolean(complete && summary?.alive_verified && validNonNegNum(summary?.alive_count));
  const respawnOk = Boolean(complete && summary?.respawn_available && validNonNegNum(summary?.dead_respawn_total_s));
  const econOk = Boolean(complete && summary?.dead_economy_available && validNonNegNum(summary?.dead_souls_total));

  if (!aliveOk) {
    badgeEl.textContent = "Unavailable";
    badgeEl.className = isHistorical ? "hero-life-tag is-stale-ctrl" : "hero-life-tag is-unknown";
  } else {
    const deadCount = validNonNegNum(summary.dead_count) ? summary.dead_count : Math.max(0, 6 - summary.alive_count);
    const statusText = deadCount === 0 ? "All alive" : `${deadCount} dead`;
    badgeEl.textContent = isHistorical ? `Last observed: ${statusText}` : statusText;
    badgeEl.className = isHistorical
      ? "hero-life-tag is-stale-ctrl"
      : deadCount === 0
        ? "hero-life-tag is-alive"
        : "hero-life-tag is-dead";
  }

  const alivePill = text(
    "span",
    aliveOk ? `Alive: ${summary.alive_count}/6` : "Alive: Unavailable",
    `inventory-pill ${aliveOk ? "is-verified" : "is-unavailable"}`,
  );
  const respawnPill = text(
    "span",
    respawnOk
      ? `Dead respawn total: ${formatRespawnSeconds(summary.dead_respawn_total_s)}`
      : "Dead respawn total: Unavailable",
    `inventory-pill ${respawnOk ? "is-verified" : "is-unavailable"}`,
  );
  const econPill = text(
    "span",
    econOk
      ? `Souls held by dead heroes: ${number(summary.dead_souls_total)} (temporarily unavailable combat economy)`
      : "Souls held by dead heroes: Unavailable (temporarily unavailable combat economy)",
    `inventory-pill ${econOk ? (summary.dead_souls_total > 0 ? "is-unspent" : "is-verified") : "is-unavailable"}`,
  );
  metricsEl.replaceChildren(alivePill, respawnPill, econPill);
}

function renderTeamReadiness(coaching) {
  const panel = $("team-readiness-panel");
  const headingEl = $("team-readiness-heading");
  const freshnessEl = $("team-readiness-freshness");
  const noteEl = $("team-readiness-note");
  if (!panel || !headingEl || !freshnessEl || !noteEl) return;

  const tr = coaching?.team_readiness || null;
  const isHistorical = Boolean(coaching?.historical_only || tr?.is_historical);
  const isPlayback = Boolean(coaching?.is_playback || tr?.is_playback);

  panel.classList.toggle("is-stale", isHistorical);

  if (isHistorical && isPlayback) {
    headingEl.textContent = "Recorded · last observed team readiness (historical · not current)";
  } else if (isHistorical) {
    headingEl.textContent = "Last observed team readiness (historical · not current)";
  } else if (isPlayback) {
    headingEl.textContent = "Recorded team readiness (last observed · not live)";
  } else {
    headingEl.textContent = "Team readiness summary";
  }

  if (isHistorical || isPlayback) {
    freshnessEl.hidden = false;
    freshnessEl.textContent =
      tr?.freshness_label ||
      (isHistorical ? "Last observed (historical · not current)" : "Recorded (last observed · not live)");
  } else {
    freshnessEl.hidden = true;
    freshnessEl.textContent = "";
  }

  const baseNote = tr?.clarification || DEFAULT_TEAM_READINESS_NOTE;
  if (isHistorical) {
    noteEl.textContent = `Last observed historical snapshot (not current actionable information) · ${baseNote}`;
  } else if (isPlayback) {
    noteEl.textContent = `Recorded match observation (not live actionable information) · ${baseNote}`;
  } else if (!coaching?.ready) {
    noteEl.textContent = `Waiting for complete 12-player telemetry · ${baseNote}`;
  } else {
    noteEl.textContent = baseNote;
  }

  renderTeamReadinessSide(
    "coached",
    "Coached",
    tr?.coached || null,
    coaching?.resolved_side || tr?.coached_side || null,
    isHistorical,
  );
  renderTeamReadinessSide(
    "opponent",
    "Opponent",
    tr?.opponent || null,
    coaching?.opponent_side || tr?.opponent_side || null,
    isHistorical,
  );
}

function renderCoachingSummaryAndPlaybook(coaching) {
  $("coaching-summary").textContent = coaching.summary || "";

  const focusSelect = $("focus-side");
  if (document.activeElement !== focusSelect && coaching.focus_side) {
    focusSelect.value = coaching.focus_side;
  }

  const badge = $("coaching-focus-badge");
  if (coaching.resolved_team) {
    const gap = coaching.telemetry?.soul_gap ?? 0;
    const prefix = coaching.historical_only
      ? "Historical · "
      : coaching.is_playback
        ? "Playback · "
        : "";
    badge.textContent = `${prefix}${coaching.resolved_team} (${signedNumber(gap)} souls)`;
    badge.className =
      "focus-badge " + (coaching.resolved_side === "team_a" ? "amber-badge" : "sapphire-badge");
  } else {
    badge.textContent = "Auto focus";
    badge.className = "focus-badge";
  }

  const feedBanner = $("coaching-feed-banner");
  if (coaching.historical_only) {
    feedBanner.hidden = false;
    feedBanner.className = "feed-banner is-historical";
    feedBanner.textContent =
      coaching.suppression_reason ||
      "Live feed is not current. Active calls are suppressed; displayed stats are historical while frozen checkpoints remain visible.";
  } else if (coaching.is_playback) {
    feedBanner.hidden = false;
    feedBanner.className = "feed-banner is-recorded";
    feedBanner.textContent =
      "Recorded playback mode: showing saved observations from a completed recorded match (not a live broadcast).";
  } else {
    feedBanner.hidden = true;
    feedBanner.textContent = "";
    feedBanner.className = "feed-banner";
  }

  const deadBanner = $("dead-heroes-banner");
  if (deadBanner) {
    const deadList = coaching.dead_heroes || [];
    if (deadList.length > 0) {
      const formatted = deadList
        .map((d) =>
          d.respawn_remaining_s != null
            ? `${d.hero} (${Math.round(d.respawn_remaining_s)}s respawn)`
            : `${d.hero} (respawn unknown)`,
        )
        .join(", ");
      deadBanner.hidden = false;
      deadBanner.className = "dead-banner has-dead";
      deadBanner.textContent = `Dead heroes (not assigned active tasks): ${formatted}.`;
    } else if (coaching.ready && coaching.death_telemetry_available === false) {
      deadBanner.hidden = false;
      deadBanner.className = "dead-banner is-unknown";
      deadBanner.textContent =
        "Live alive/dead status unavailable in this feed (cumulative K/D/A only; active task filtering awaits live life-state telemetry).";
    } else {
      deadBanner.hidden = true;
      deadBanner.textContent = "";
      deadBanner.className = "dead-banner";
    }
  }

  if (coaching.observed_scope) {
    $("coaching-scope-observed").textContent = coaching.observed_scope;
  }
  if (coaching.unobserved_scope) {
    $("coaching-scope-unobserved").textContent = coaching.unobserved_scope;
  }

  renderTeamReadiness(coaching);

  const playsGrid = $("playbook-cards");
  playsGrid.replaceChildren();
  for (const play of coaching.plays || []) {
    const isConditional = play.id === "fight_with_advantage" && !play.suppressed;
    const cardClasses = ["play-card"];
    if (play.suppressed) cardClasses.push("suppressed");
    else if (play.recommended) cardClasses.push("recommended");
    else if (isConditional) cardClasses.push("conditional");

    const card = text("article", "", cardClasses.join(" "));
    card.dataset.playId = play.id || "";
    const head = text("div", "", "play-head");
    head.append(text("span", play.eyebrow, "play-eyebrow"));

    const pillClasses = ["play-priority"];
    if (play.suppressed) pillClasses.push("suppressed-pill");
    else if (play.recommended) pillClasses.push("primary-pill");
    else if (isConditional) pillClasses.push("conditional-pill");
    head.append(text("span", play.priority, pillClasses.join(" ")));
    card.append(head);

    card.append(text("h3", play.title));
    const hasUnassigned = Array.isArray(play.unassigned_roles) && play.unassigned_roles.length > 0;
    card.append(text("p", play.assigned_roles, "play-roles" + (hasUnassigned ? " has-unassigned" : "")));
    card.append(text("p", play.action, "play-action"));
    if (play.observed_evidence) {
      card.append(text("p", `Observed: ${play.observed_evidence}`, "play-evidence"));
    }
    if (play.unobserved_conditions) {
      card.append(text("p", play.unobserved_conditions, "play-unobserved"));
    }
    if (Array.isArray(play.dead_heroes) && play.dead_heroes.length > 0) {
      const deadSummary = play.dead_heroes
        .map((d) =>
          d.respawn_remaining_s != null
            ? `${d.hero} (${Math.round(d.respawn_remaining_s)}s)`
            : `${d.hero} (respawn unknown)`,
        )
        .join(", ");
      card.append(text("p", `Dead tagged heroes (not assigned): ${deadSummary}`, "play-dead"));
    }
    card.append(text("p", play.abort, "play-abort"));
    playsGrid.append(card);
  }
}

const roleLabelById = new Map();

function roleLabel(roleId) {
  return roleLabelById.get(roleId) || roleId;
}

// Selected-role pills with remove controls. Chips for unchanged roles are kept (not recreated) so a
// focused remove button survives the 1.5s polling refresh.
function syncSelectedPills(entry, roles, isSaving) {
  const wanted = (roles || []).filter((id) => roleLabelById.has(id));
  const chipList = entry.chipList;
  for (const [roleId, chip] of [...entry.chips.entries()]) {
    if (!wanted.includes(roleId)) {
      chip.remove();
      entry.chips.delete(roleId);
    }
  }
  wanted.forEach((roleId, index) => {
    let chip = entry.chips.get(roleId);
    if (!chip) {
      chip = text("li", "", "role-chip");
      chip.dataset.role = roleId;
      chip.append(text("span", roleLabel(roleId), "role-chip-label"));
      const remove = text("button", "×", "role-chip-remove");
      remove.type = "button";
      remove.setAttribute("aria-label", `Remove ${roleLabel(roleId)} from ${entry.heroName()}`);
      remove.addEventListener("click", () => {
        const siblings = [...chipList.querySelectorAll(".role-chip-remove")];
        const at = siblings.indexOf(remove);
        const neighbour = siblings[at + 1] || siblings[at - 1] || entry.summary;
        const next = (desiredRolesBySlot.get(entry.slot) ?? confirmedRolesBySlot.get(entry.slot) ?? []).filter(
          (id) => id !== roleId,
        );
        commitRoles(entry.slot, next);
        neighbour.focus();
      });
      chip.append(remove);
      entry.chips.set(roleId, chip);
    }
    chip.classList.toggle("is-pending", Boolean(isSaving));
    chip.querySelector(".role-chip-remove").setAttribute(
      "aria-label",
      `Remove ${roleLabel(roleId)} from ${entry.heroName()}`,
    );
    // Stable order = catalogue order, independent of click order.
    const anchor = chipList.children[index];
    if (anchor !== chip) chipList.insertBefore(chip, anchor || null);
  });
  entry.emptyEl.hidden = wanted.length > 0;
  entry.clearBtn.disabled = wanted.length === 0;
}

function syncSlotUI(slot, roles, isSaving) {
  const entry = roleRowMap.get(slot);
  if (!entry) return;
  const ordered = [...roleLabelById.keys()].filter((id) => (roles || []).includes(id));
  const activeSet = new Set(ordered);
  entry.row.classList.toggle("is-saving", Boolean(isSaving));
  entry.row.setAttribute("aria-busy", String(Boolean(isSaving)));

  if (isSaving) {
    entry.stateEl.textContent = "Saving…";
    entry.stateEl.className = "role-state-tag";
  } else if (activeSet.size === 0) {
    entry.stateEl.textContent = "Unassigned";
    entry.stateEl.className = "role-state-tag is-unassigned";
  } else {
    entry.stateEl.textContent = `${activeSet.size} tag${activeSet.size > 1 ? "s" : ""}`;
    entry.stateEl.className = "role-state-tag is-assigned";
  }
  entry.summary.textContent =
    activeSet.size === 0 ? "Add roles" : `Edit roles (${activeSet.size} of ${roleLabelById.size})`;

  syncSelectedPills(entry, ordered, isSaving);

  for (const [roleId, box] of entry.boxes.entries()) {
    const isActive = activeSet.has(roleId);
    if (box.checked !== isActive) box.checked = isActive;
    box.closest(".role-option").classList.toggle("is-selected", isActive);
  }
}

function filterRoleOptions(entry) {
  const query = entry.search.value.trim().toLowerCase();
  let visible = 0;
  for (const [roleId, box] of entry.boxes.entries()) {
    const option = box.closest(".role-option");
    const haystack = entry.searchText.get(roleId);
    const match = !query || haystack.includes(query);
    option.hidden = !match;
    if (match) visible += 1;
  }
  entry.noMatch.hidden = visible > 0;
  entry.resultStatus.textContent = query
    ? `${visible} role${visible === 1 ? "" : "s"} match “${entry.search.value.trim()}”`
    : "";
}

function commitRoles(slot, nextRoles) {
  const entry = roleRowMap.get(slot);
  if (!entry) return;
  const ordered = [...roleLabelById.keys()].filter((id) => nextRoles.includes(id));
  handleRoleChange(slot, ordered);
}

function enqueueCoachingWrite(fn) {
  const next = coachingWriteQueue.catch(() => {}).then(fn);
  coachingWriteQueue = next;
  return next;
}

function handleRoleChange(slot, nextRoles) {
  const entry = roleRowMap.get(slot);
  if (!entry) return;

  desiredRolesBySlot.set(slot, nextRoles);
  const seq = (slotSeq.get(slot) || 0) + 1;
  slotSeq.set(slot, seq);
  pendingSlots.set(slot, seq);
  syncSlotUI(slot, nextRoles, true);

  const reqScopeKey = activeScopeKey;
  const reqSessionId = activeSessionId;
  const reqMatchId = activeMatchId;
  const reqMode = activeMode;
  const reqHeroId = entry.heroId;

  const previousQueue = slotQueues.get(slot) || Promise.resolve();
  const nextQueue = previousQueue
    .catch(() => {})
    .then(() =>
      enqueueCoachingWrite(async () => {
        if (activeScopeKey !== reqScopeKey) return;
        if (slotSeq.get(slot) !== seq) return;
        try {
          const payload = {
            roles: { [slot]: nextRoles },
            session_id: reqSessionId || undefined,
            match_id: reqMatchId,
            mode: reqMode,
            hero_ids: reqHeroId != null ? { [slot]: reqHeroId } : undefined,
          };
          if (lastServerRoleRevision >= 0) {
            payload.expected_revision = lastServerRoleRevision;
          }
          const result = await post("/api/coaching", payload);
          if (activeScopeKey !== reqScopeKey) return;
          if (slotSeq.get(slot) !== seq) return;
          pendingSlots.delete(slot);
          if (typeof result.role_revision === "number") {
            lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
          }
          const updatedMember = result.coaching?.roster_roles?.find((m) => m.slot === slot);
          const confirmed = updatedMember ? [...updatedMember.roles] : nextRoles;
          confirmedRolesBySlot.set(slot, confirmed);
          desiredRolesBySlot.set(slot, [...confirmed]);
          syncSlotUI(slot, confirmed, false);
          setRoleEditorStatus("", false);
          if (result.coaching) {
            renderCoachingSummaryAndPlaybook(result.coaching);
          }
          globalThis.DeadlockDesk?.windowSync.notifyStateChanged({
            session_id: result.session_id || reqSessionId,
            role_revision: result.role_revision,
          });
        } catch (err) {
          if (activeScopeKey !== reqScopeKey) return;
          if (slotSeq.get(slot) !== seq) return;
          pendingSlots.delete(slot);
          const fallback = confirmedRolesBySlot.get(slot) || [];
          desiredRolesBySlot.set(slot, [...fallback]);
          syncSlotUI(slot, fallback, false);
          const errMsg = err.conflict
            ? `Could not save role update (conflict): ${err.message} Refreshed latest state.`
            : `Could not save role update: ${err.message}`;
          setRoleEditorStatus(errMsg, true);
          toast(errMsg);
          refresh();
        }
      }),
    );
  slotQueues.set(slot, nextQueue);
}

function parseDeadlineMmSs(rawText) {
  const trimmed = String(rawText ?? "").trim();
  if (!trimmed) return { ok: true, value: null };
  const match = /^(\d{1,3}):([0-5]\d)$/.exec(trimmed);
  if (!match) {
    return { ok: false, error: "Enter deadline as mm:ss (for example 11:30) or leave blank." };
  }
  const total = Number(match[1]) * 60 + Number(match[2]);
  if (total > 14400) {
    return { ok: false, error: "Deadline exceeds maximum supported match duration." };
  }
  return { ok: true, value: total };
}

function previewCoreEval(slot, targets) {
  const entry = roleRowMap.get(slot);
  const base = entry?.lastCoreEval;
  const invAvailable = base?.inventory_status === "available";
  const ownedSet = invAvailable && Array.isArray(base.owned_item_ids) ? new Set(base.owned_item_ids) : null;
  const stale = Boolean(base?.stale);
  let ownedCount = 0;
  let missingCount = 0;
  let unavailableCount = 0;
  const items = targets.map((t) => {
    const cat = itemCatalog.byId.get(t.item_id);
    const status = !invAvailable ? "unavailable" : ownedSet.has(t.item_id) ? "complete" : "incomplete";
    if (status === "complete") ownedCount += 1;
    else if (status === "unavailable") unavailableCount += 1;
    else missingCount += 1;
    return {
      item_id: t.item_id,
      name: cat?.name || `Item ${t.item_id}`,
      cost: cat?.cost ?? null,
      item_tier: cat?.item_tier ?? null,
      deadline_s: t.deadline_s ?? null,
      deadline_label: t.deadline_s != null ? clock(t.deadline_s) : null,
      status,
      stale,
      saving_note: "Saving milestone…",
    };
  });
  return {
    inventory_status: invAvailable ? "available" : "unavailable",
    stale,
    target_count: items.length,
    owned_count: ownedCount,
    missing_count: missingCount,
    unavailable_count: unavailableCount,
    items,
  };
}

function syncCoreItemsUI(slot, coreEval, isSaving) {
  const entry = roleRowMap.get(slot);
  if (!entry) return;
  const ev = coreEval || {
    inventory_status: "unavailable",
    stale: false,
    target_count: 0,
    owned_count: 0,
    missing_count: 0,
    unavailable_count: 0,
    items: [],
  };
  entry.coreBox.classList.toggle("is-saving", Boolean(isSaving));
  const countText = isSaving
    ? "Saving…"
    : ev.target_count === 0
      ? "No milestones"
      : `${ev.owned_count} owned · ${ev.missing_count} missing · ${ev.unavailable_count} unavail`;
  entry.milestoneCountsEl.textContent = countText;

  const list = entry.milestoneList;
  const items = ev.items || [];
  const wantedIds = new Set(items.map((i) => i.item_id));
  for (const [itemId, node] of [...entry.milestoneNodes.entries()]) {
    if (!wantedIds.has(itemId)) {
      node.remove();
      entry.milestoneNodes.delete(itemId);
    }
  }

  items.forEach((item, index) => {
    let li = entry.milestoneNodes.get(item.item_id);
    if (!li) {
      li = text("li", "", "milestone-item");
      li.dataset.itemId = String(item.item_id);
      const main = text("div", "", "milestone-main");
      const top = text("div", "", "milestone-top");
      const nameEl = text("strong", item.name, "milestone-name");
      const badgeEl = text("span", "", "milestone-badge");
      const staleEl = text("span", "Stale", "milestone-stale");
      staleEl.hidden = true;
      top.append(nameEl, badgeEl, staleEl);

      const metaEl = text("span", "", "milestone-meta");
      const savingEl = text("span", "", "milestone-saving");
      main.append(top, metaEl, savingEl);

      const removeBtn = text("button", "×", "milestone-remove");
      removeBtn.type = "button";
      removeBtn.addEventListener("click", () => {
        const siblings = [...list.querySelectorAll(".milestone-remove")];
        const at = siblings.indexOf(removeBtn);
        const neighbour = siblings[at + 1] || siblings[at - 1] || entry.milestoneSummary;
        const current = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
        const next = current.filter((target) => target.item_id !== item.item_id);
        handleCoreItemsChange(slot, next);
        neighbour.focus();
      });

      li.append(main, removeBtn);
      const assets = globalThis.DeadlockDesk?.assets;
      let iconSlot = null;
      if (assets) {
        iconSlot = text("div", "", "milestone-icon-slot");
        li.prepend(iconSlot);
      }
      li._refs = { iconSlot, iconAssetVer: -1, nameEl, badgeEl, staleEl, metaEl, savingEl, removeBtn };
      entry.milestoneNodes.set(item.item_id, li);
    }

    const refs = li._refs;
    const assets = globalThis.DeadlockDesk?.assets;
    if (assets && refs.iconSlot && refs.iconAssetVer !== assets.version) {
      refs.iconAssetVer = assets.version;
      refs.iconSlot.replaceChildren(
        assets.buildItemIcon(item.item_id, item.name, { size: "sm", slotType: item.slot_type, decorative: true }),
      );
    }
    const costLabel = item.cost != null ? ` · ${number(item.cost)} souls` : "";
    const tierLabel = item.item_tier != null ? `T${item.item_tier} · ` : "";
    const deadlineText = item.deadline_label ? `Target ${item.deadline_label}` : "No deadline (never late)";
    refs.nameEl.textContent = item.name;
    const statusLabels = {
      complete: "Owned",
      incomplete: "Incomplete",
      late: "Late",
      unavailable: "Inventory unavailable",
    };
    refs.badgeEl.textContent = statusLabels[item.status] || item.status;
    refs.badgeEl.className = `milestone-badge is-${item.status}`;
    refs.staleEl.hidden = !item.stale;
    refs.metaEl.textContent = `${tierLabel}${deadlineText}${costLabel}`;
    refs.savingEl.textContent = item.saving_note || "";
    refs.removeBtn.setAttribute("aria-label", `Remove ${item.name} milestone from ${entry.heroName()}`);
    li.classList.toggle("is-pending", Boolean(isSaving));

    const anchor = list.children[index];
    if (anchor !== li) list.insertBefore(li, anchor || null);
  });

  entry.milestoneEmptyEl.hidden = items.length > 0;
  if (entry.milestoneClearBtn) {
    entry.milestoneClearBtn.disabled = items.length === 0;
  }
}

function handleCoreItemsChange(slot, nextTargets) {
  const entry = roleRowMap.get(slot);
  if (!entry) return;

  desiredCoreItemsBySlot.set(slot, nextTargets);
  const seq = (coreSlotSeq.get(slot) || 0) + 1;
  coreSlotSeq.set(slot, seq);
  pendingCoreSlots.set(slot, seq);
  syncCoreItemsUI(slot, previewCoreEval(slot, nextTargets), true);

  const reqScopeKey = activeScopeKey;
  const reqSessionId = activeSessionId;
  const reqMatchId = activeMatchId;
  const reqMode = activeMode;
  const reqHeroId = entry.heroId;

  enqueueCoachingWrite(async () => {
    if (activeScopeKey !== reqScopeKey) return;
    if (coreSlotSeq.get(slot) !== seq) return;
    try {
      const payload = {
        core_items: { [slot]: nextTargets },
        session_id: reqSessionId || undefined,
        match_id: reqMatchId,
        mode: reqMode,
        hero_ids: reqHeroId != null ? { [slot]: reqHeroId } : undefined,
      };
      if (lastServerRoleRevision >= 0) {
        payload.expected_revision = lastServerRoleRevision;
      }
      const result = await post("/api/coaching", payload);
      if (activeScopeKey !== reqScopeKey) return;
      if (coreSlotSeq.get(slot) !== seq) return;
      pendingCoreSlots.delete(slot);
      if (typeof result.role_revision === "number") {
        lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
      }
      const updatedMember = result.coaching?.roster_roles?.find((m) => m.slot === slot);
      const serverCore = updatedMember?.core_items;
      const confirmed = (serverCore?.items || nextTargets).map((it) => ({
        item_id: it.item_id,
        deadline_s: it.deadline_s ?? null,
      }));
      confirmedCoreItemsBySlot.set(slot, confirmed);
      desiredCoreItemsBySlot.set(slot, confirmed.map((t) => ({ ...t })));
      if (serverCore) entry.lastCoreEval = serverCore;
      syncCoreItemsUI(slot, serverCore || previewCoreEval(slot, confirmed), false);
      setRoleEditorStatus("", false);
      if (result.coaching) {
        renderCoachingSummaryAndPlaybook(result.coaching);
      }
      globalThis.DeadlockDesk?.windowSync.notifyStateChanged({
        session_id: result.session_id || reqSessionId,
        role_revision: result.role_revision,
      });
    } catch (err) {
      if (activeScopeKey !== reqScopeKey) return;
      if (coreSlotSeq.get(slot) !== seq) return;
      pendingCoreSlots.delete(slot);
      const fallback = confirmedCoreItemsBySlot.get(slot) || [];
      desiredCoreItemsBySlot.set(
        slot,
        fallback.map((t) => ({ ...t })),
      );
      syncCoreItemsUI(slot, entry.lastCoreEval || previewCoreEval(slot, fallback), false);
      const errMsg = err.conflict
        ? `Could not save core-item milestone (conflict): ${err.message} Refreshed latest state.`
        : `Could not save core-item milestone: ${err.message}`;
      setRoleEditorStatus(errMsg, true);
      toast(errMsg);
      refresh();
    }
  });
}

function filterMilestoneOptions(entry) {
  if (!entry.milestoneSearch || !entry.milestoneOptionButtons) return;
  const query = entry.milestoneSearch.value.trim().toLowerCase();
  let visible = 0;
  for (const { btn, haystack } of entry.milestoneOptionButtons) {
    const match = !query || haystack.includes(query);
    btn.hidden = !match;
    if (match) visible += 1;
  }
  entry.milestoneNoMatch.hidden = visible > 0;
  entry.milestoneStatus.textContent = query
    ? `${visible} shop upgrade${visible === 1 ? "" : "s"} match “${entry.milestoneSearch.value.trim()}”`
    : "";
}

function populateMilestonePanel(entry) {
  const panel = entry.milestonePanel;
  panel.replaceChildren();
  entry.milestoneSearch = null;
  entry.milestoneOptionButtons = [];
  entry.milestoneNoMatch = null;
  entry.milestoneStatus = null;
  entry.milestoneClearBtn = null;

  if (!itemCatalog.available) {
    panel.append(
      text(
        "p",
        itemCatalog.reason || "Item catalog unavailable — milestone choices are not fabricated.",
        "milestone-unavailable",
      ),
    );
    return;
  }

  const slot = entry.slot;
  const searchId = `milestone-search-${slot}`;
  const searchLabel = text("label", `Search shop upgrades for ${entry.heroName()}`, "visually-hidden");
  searchLabel.setAttribute("for", searchId);
  const search = document.createElement("input");
  search.type = "search";
  search.id = searchId;
  search.className = "milestone-search";
  search.placeholder = "Search verified shop upgrades";
  search.autocomplete = "off";

  const deadlineId = `milestone-deadline-${slot}`;
  const deadlineLabel = text("label", `Optional completion time (mm:ss) for ${entry.heroName()}`, "visually-hidden");
  deadlineLabel.setAttribute("for", deadlineId);
  const deadlineInput = document.createElement("input");
  deadlineInput.type = "text";
  deadlineInput.id = deadlineId;
  deadlineInput.className = "milestone-deadline";
  deadlineInput.inputMode = "numeric";
  deadlineInput.placeholder = "Target mm:ss (optional)";

  const controlsRow = text("div", "", "milestone-controls");
  controlsRow.append(searchLabel, search, deadlineLabel, deadlineInput);

  const statusEl = text("p", "", "visually-hidden");
  statusEl.setAttribute("role", "status");
  statusEl.setAttribute("aria-live", "polite");

  const optionsList = text("div", "", "milestone-options");
  const optionEntries = [];
  for (const item of itemCatalog.items) {
    const tierTxt = item.item_tier != null ? `T${item.item_tier}` : "Upgrade";
    const costTxt = item.cost != null ? `${number(item.cost)} souls` : "Price N/A";
    const slotTxt = item.slot_type ? ` · ${item.slot_type}` : "";
    const btn = text("button", "", "milestone-option-btn");
    btn.type = "button";
    btn.append(text("span", item.name, "milestone-option-name"));
    btn.append(text("small", `${tierTxt}${slotTxt} · ${costTxt}`, "milestone-option-meta"));
    btn.addEventListener("click", () => {
      const parsed = parseDeadlineMmSs(deadlineInput.value);
      if (!parsed.ok) {
        setRoleEditorStatus(parsed.error, true);
        deadlineInput.focus();
        return;
      }
      const current = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
      if (current.length >= 12 && !current.some((t) => t.item_id === item.id)) {
        setRoleEditorStatus("At most 12 core-item milestones are allowed per hero.", true);
        return;
      }
      const without = current.filter((t) => t.item_id !== item.id);
      const next = [...without, { item_id: item.id, deadline_s: parsed.value }];
      handleCoreItemsChange(slot, next);
    });
    optionsList.append(btn);
    optionEntries.push({
      btn,
      haystack: `${item.name} ${item.slot_type || ""} tier ${item.item_tier || ""}`.toLowerCase(),
    });
  }

  const noMatch = text("p", "No verified shop upgrades match that search.", "role-no-match");
  noMatch.hidden = true;

  const clearBtn = text("button", "Clear milestones", "btn-link role-clear");
  clearBtn.type = "button";
  const currentItems = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
  clearBtn.disabled = currentItems.length === 0;
  clearBtn.addEventListener("click", () => handleCoreItemsChange(slot, []));

  search.addEventListener("input", () => filterMilestoneOptions(entry));

  entry.milestoneSearch = search;
  entry.milestoneOptionButtons = optionEntries;
  entry.milestoneNoMatch = noMatch;
  entry.milestoneStatus = statusEl;
  entry.milestoneClearBtn = clearBtn;

  panel.append(controlsRow, statusEl, optionsList, noMatch, clearBtn);
}

function populateAllMilestoneChoosers() {
  for (const entry of roleRowMap.values()) {
    populateMilestonePanel(entry);
  }
}

function formatRoleStats(member, telemetry) {
  let growthTxt = "";
  if (member.soul_growth_per_min != null && telemetry?.trend_interval_seconds != null) {
    growthTxt = ` · ${signedNumber(Math.round(member.soul_growth_per_min))}/m (${Math.round(telemetry.trend_interval_seconds)}s)`;
  }
  return `${number(member.souls)} souls (${(member.soul_share * 100).toFixed(1)}%)${growthTxt} · Cumulative KDA ${member.kills}/${member.deaths}/${member.assists}`;
}

function formatTierCounts(tierCounts) {
  if (!tierCounts || typeof tierCounts !== "object" || Array.isArray(tierCounts)) {
    return null;
  }
  const parsed = new Map();
  for (const [rawTier, rawCount] of Object.entries(tierCounts)) {
    const tier = Number(rawTier);
    const count = Number(rawCount);
    if (!Number.isInteger(tier) || tier <= 0 || !Number.isInteger(count) || count < 0) {
      return null;
    }
    parsed.set(tier, count);
  }
  const baseTiers = [1, 2, 3, 4];
  const extraTiers = [...parsed.keys()].filter((t) => !baseTiers.includes(t)).sort((a, b) => a - b);
  return [...baseTiers, ...extraTiers].map((t) => `T${t} ${parsed.get(t) ?? 0}`).join(" · ");
}

function resolveInventorySummary(member, coaching) {
  const rawInv = member?.inventory;
  const core = member?.core_items;
  const fallbackAvailable = !rawInv && core?.inventory_status === "available";
  const availability = rawInv?.availability || (fallbackAvailable ? "verified" : "unavailable");
  const available = rawInv
    ? Boolean(rawInv.available && availability === "verified")
    : fallbackAvailable;
  const rawIds = rawInv ? rawInv.owned_item_ids : core?.owned_item_ids;
  const ownedIds = available && Array.isArray(rawIds) ? rawIds : null;
  const ownedCount = available
    ? (typeof rawInv?.owned_item_count === "number" ? rawInv.owned_item_count : ownedIds?.length ?? null)
    : null;
  const ownedValue = available && rawInv?.owned_item_value != null ? rawInv.owned_item_value : null;
  const tierCountsText = available ? formatTierCounts(rawInv?.tier_counts) : null;
  const unspentSource = rawInv ?? core;
  const unspentKnown = Boolean(unspentSource?.unspent_known && unspentSource?.unspent_souls != null);
  const unspentSouls = unspentKnown ? unspentSource.unspent_souls : null;
  const isStale = Boolean(rawInv?.stale || rawInv?.historical_only || core?.stale || coaching?.historical_only);
  const slotPositionsAvailable = Boolean(rawInv?.slot_positions_available === true);
  return {
    available,
    availability,
    ownedIds,
    ownedCount,
    ownedValue,
    tierCountsText,
    unspentKnown,
    unspentSouls,
    isStale,
    slotPositionsAvailable,
  };
}

function syncInventoryUI(entry, member, coaching) {
  if (!entry || !member) return;
  entry.lastMember = member;
  entry.lastCoaching = coaching;
  const summary = resolveInventorySummary(member, coaching);

  entry.invSection.classList.toggle("is-stale", summary.isStale);
  entry.invSection.classList.toggle("is-unavailable", !summary.available);
  entry.invStaleTag.hidden = !summary.isStale;

  if (summary.available && summary.ownedCount != null) {
    entry.invCountEl.textContent = `Owned: ${number(summary.ownedCount)} ${summary.ownedCount === 1 ? "item" : "items"}`;
    entry.invCountEl.className = "inventory-pill is-verified";
  } else {
    entry.invCountEl.textContent = "Owned: Unavailable";
    entry.invCountEl.className = "inventory-pill is-unavailable";
  }

  if (summary.available && summary.ownedValue != null) {
    entry.invValueEl.textContent = `Nominal value: ${number(summary.ownedValue)} souls`;
    entry.invValueEl.className = "inventory-pill is-verified";
  } else {
    entry.invValueEl.textContent = "Nominal value: Unavailable";
    entry.invValueEl.className = "inventory-pill is-unavailable";
  }

  if (summary.available && summary.tierCountsText != null) {
    entry.invTiersEl.textContent = `Tiers: ${summary.tierCountsText}`;
    entry.invTiersEl.className = "inventory-pill is-verified";
  } else {
    entry.invTiersEl.textContent = "Tiers: Unavailable";
    entry.invTiersEl.className = "inventory-pill is-unavailable";
  }

  if (summary.unspentKnown) {
    entry.invUnspentEl.textContent = `Unspent (not owned): ${number(summary.unspentSouls)} souls`;
    entry.invUnspentEl.className = "inventory-pill is-unspent";
  } else {
    entry.invUnspentEl.textContent = "Unspent: Unavailable";
    entry.invUnspentEl.className = "inventory-pill is-unavailable";
  }

  const stalePrefix = summary.isStale ? "Historical / last observed (not current) · " : "";
  if (summary.available) {
    const posNote = summary.slotPositionsAvailable
      ? "Slot positions verified"
      : "Unordered ownership (numbered positions unavailable)";
    entry.invNoteEl.textContent = `${stalePrefix}${posNote} · Saving unspent souls ≠ owned item.`;
  } else {
    const reasonMap = {
      stale_disconnected: "Inventory unavailable (disconnected player controller stale — not zero or empty)",
      raw_unverified: "Inventory unavailable (raw unverified — not zero or empty)",
      inconsistent: "Inventory unavailable (inconsistent telemetry — not zero or empty)",
    };
    const reason = reasonMap[summary.availability] || "Verified inventory unavailable (not inferred as zero or empty)";
    entry.invNoteEl.textContent = `${stalePrefix}${reason} · Numbered positions unavailable.`;
  }

  if (summary.available && summary.ownedCount != null) {
    const label = summary.isStale ? "Last observed owned items" : "Owned items";
    entry.invSummaryEl.textContent = `${label} (${number(summary.ownedCount)} · unordered)`;
  } else {
    entry.invSummaryEl.textContent = "Owned items unavailable";
  }

  const assets = globalThis.DeadlockDesk?.assets;
  const invSig = JSON.stringify({
    available: summary.available,
    availability: summary.availability,
    ids: summary.ownedIds,
    catAvailable: itemCatalog.available,
    catSize: itemCatalog.byId.size,
    assetVer: assets?.version ?? 0,
  });
  if (invSig !== entry.renderedInvSig) {
    entry.renderedInvSig = invSig;
    if (summary.available && Array.isArray(summary.ownedIds) && summary.ownedIds.length > 0) {
      const frag = document.createDocumentFragment();
      for (const itemId of summary.ownedIds) {
        const li = text("li", "", "inventory-item-chip has-item-icon");
        const cat = itemCatalog.byId.get(itemId);
        if (assets) {
          li.append(
            assets.buildItemIcon(itemId, cat?.name || `Unknown item #${itemId}`, {
              size: "xs",
              slotType: cat?.slot_type,
              unknown: !cat,
              decorative: true,
            }),
          );
        }
        const labelWrap = text("span", "", "inventory-item-text");
        if (cat) {
          labelWrap.append(text("span", cat.name, "inventory-item-name"));
          const metaParts = [];
          if (cat.item_tier != null) metaParts.push(`T${cat.item_tier}`);
          if (cat.cost != null) metaParts.push(`${number(cat.cost)} souls`);
          if (metaParts.length) {
            labelWrap.append(text("small", metaParts.join(" · "), "inventory-item-meta"));
          }
        } else {
          labelWrap.append(text("span", `Unknown item #${itemId}`, "inventory-item-name is-unknown"));
          labelWrap.append(text("small", "Catalog ID unverified", "inventory-item-meta"));
        }
        li.append(labelWrap);
        frag.append(li);
      }
      entry.invListEl.replaceChildren(frag);
      entry.invListEl.hidden = false;
      entry.invEmptyEl.hidden = true;
    } else if (summary.available) {
      entry.invListEl.replaceChildren();
      entry.invListEl.hidden = true;
      entry.invEmptyEl.hidden = false;
      entry.invEmptyEl.textContent =
        "Verified empty inventory (0 items owned). Numbered slot positions unavailable.";
    } else {
      entry.invListEl.replaceChildren();
      entry.invListEl.hidden = true;
      entry.invEmptyEl.hidden = false;
      entry.invEmptyEl.textContent =
        "Owned item list unavailable (missing, raw_unverified, or disconnected); never displayed as zero or empty. Numbered slot positions unavailable.";
    }
  }
}

function refreshAllInventoryDisplays() {
  for (const entry of roleRowMap.values()) {
    if (entry.lastMember) {
      syncInventoryUI(entry, entry.lastMember, entry.lastCoaching);
    }
  }
}

function renderRoleEditor(coaching, matchId, mode, serverRevision, sessionId) {
  const roleRoster = $("role-roster");
  const roster = coaching.roster_roles || [];
  const available = coaching.available_roles || [];
  const newScopeKey = `${sessionId ?? ""}:${matchId ?? ""}:${mode ?? ""}:${coaching.resolved_side ?? ""}`;

  if (newScopeKey !== activeScopeKey) {
    activeSessionId = sessionId ?? null;
    activeMatchId = matchId;
    activeMode = mode;
    activeScopeKey = newScopeKey;
    resetRoleEditorState();
  }

  if (!roster.length) {
    if (renderedRoleRosterKey !== "__empty__") {
      roleRoster.replaceChildren(
        text("p", "Connect a match or start recorded playback to assign hero roles.", "hint"),
      );
      roleRowMap.clear();
      renderedRoleRosterKey = "__empty__";
    }
    return;
  }

  // Keep rows in stable slot order so keyboard focus and click targets never jump mid-match.
  const stableRoster = [...roster].sort((a, b) => a.slot - b.slot);
  const structureKey =
    `${newScopeKey}|` +
    stableRoster.map((m) => `${m.slot}:${m.hero_id}`).join(",") +
    `|${available.map((r) => r.id).join(",")}`;

  roleLabelById.clear();
  for (const roleDef of available) roleLabelById.set(roleDef.id, roleDef.label);

  if (structureKey !== renderedRoleRosterKey) {
    roleRoster.replaceChildren();
    roleRowMap.clear();
    for (const member of stableRoster) {
      const slot = member.slot;
      const row = text("div", "", "role-row");
      row.dataset.slot = String(slot);
      row.setAttribute("role", "group");

      const info = text("div", "", "role-hero-info");
      const head = text("div", "", "role-hero-head");
      const portraitSlot = text("span", "", "role-hero-portrait");
      const assets = globalThis.DeadlockDesk?.assets;
      if (assets) {
        portraitSlot.append(assets.buildHeroPortrait(member.hero_id, member.hero, { size: "sm" }));
      }
      const heroEl = text("strong", member.hero);
      const stateEl = text("span", "Unassigned", "role-state-tag is-unassigned");
      const lifeEl = text("span", "Life telemetry N/A", "hero-life-tag is-unknown");
      head.append(portraitSlot, heroEl, stateEl, lifeEl);
      const statsEl = text("span", formatRoleStats(member, coaching.telemetry), "role-hero-stats");
      info.append(head, statsEl);
      row.append(info);

      // Observed verified inventory & unspent souls (independent of roles & milestones).
      const invSection = text("div", "", "inventory-section");
      const invHead = text("div", "", "inventory-head");
      invHead.append(text("span", "Observed inventory & unspent", "inventory-title"));
      const invStaleTag = text("span", "Historical · last observed (not current)", "inventory-stale-tag");
      invStaleTag.hidden = true;
      invHead.append(invStaleTag);

      const invMetrics = text("div", "", "inventory-metrics");
      const invCountEl = text("span", "Owned: Unavailable", "inventory-pill is-unavailable");
      const invValueEl = text("span", "Nominal value: Unavailable", "inventory-pill is-unavailable");
      const invTiersEl = text("span", "Tiers: Unavailable", "inventory-pill is-unavailable");
      const invUnspentEl = text("span", "Unspent: Unavailable", "inventory-pill is-unavailable");
      invMetrics.append(invCountEl, invValueEl, invTiersEl, invUnspentEl);

      const invNoteEl = text("p", "", "inventory-note");
      const invDetails = text("details", "", "inventory-details");
      const invSummaryEl = text("summary", "Owned items unavailable", "inventory-details-summary");
      const invPanel = text("div", "", "inventory-details-panel");
      const invListEl = text("ul", "", "inventory-item-list");
      invListEl.setAttribute("aria-label", `Observed owned items for ${member.hero}`);
      invListEl.hidden = true;
      const invEmptyEl = text("p", "", "inventory-empty-msg");
      const invFootnoteEl = text(
        "p",
        "Unordered verified ownership only — numbered slot positions are unavailable. Unspent souls are separate from owned items; item counts do not imply fixed power-spike or win-rate claims.",
        "inventory-panel-footnote",
      );
      invPanel.append(invListEl, invEmptyEl, invFootnoteEl);
      invDetails.append(invSummaryEl, invPanel);
      invSection.append(invHead, invMetrics, invNoteEl, invDetails);
      row.append(invSection);

      // Selected-role pills with remove controls, plus an explicit empty state.
      const selected = text("div", "", "role-selected");
      const chipList = text("ul", "", "role-chip-list");
      chipList.setAttribute("aria-label", `Selected roles for ${member.hero}`);
      const emptyEl = text("p", "No roles selected — unassigned.", "role-empty");
      selected.append(chipList, emptyEl);
      row.append(selected);

      // Searchable chooser: native <details> + search box + checkbox list (semantic, keyboard friendly).
      const chooser = text("details", "", "role-chooser");
      const summary = text("summary", "Add roles", "role-chooser-summary");
      chooser.append(summary);
      const panel = text("div", "", "role-chooser-panel");

      const searchId = `role-search-${slot}`;
      const searchLabel = text("label", `Search roles for ${member.hero}`, "visually-hidden");
      searchLabel.setAttribute("for", searchId);
      const search = document.createElement("input");
      search.type = "search";
      search.id = searchId;
      search.className = "role-search";
      search.placeholder = "Search roles (e.g. heal, flank)";
      search.autocomplete = "off";
      search.setAttribute("aria-controls", `role-options-${slot}`);

      const resultStatus = text("p", "", "visually-hidden");
      resultStatus.setAttribute("role", "status");
      resultStatus.setAttribute("aria-live", "polite");

      const fieldset = document.createElement("fieldset");
      fieldset.className = "role-options";
      fieldset.id = `role-options-${slot}`;
      fieldset.append(text("legend", `Role tags for ${member.hero}`, "visually-hidden"));
      const boxes = new Map();
      const searchText = new Map();
      for (const roleDef of available) {
        const option = text("label", "", "role-option");
        const box = document.createElement("input");
        box.type = "checkbox";
        box.value = roleDef.id;
        box.dataset.slot = String(slot);
        box.dataset.role = roleDef.id;
        box.addEventListener("change", () => {
          const base = desiredRolesBySlot.get(slot) ?? confirmedRolesBySlot.get(slot) ?? [];
          const next = new Set(base);
          if (box.checked) next.add(roleDef.id);
          else next.delete(roleDef.id);
          commitRoles(slot, Array.from(next));
        });
        const copy = text("span", "", "role-option-copy");
        copy.append(text("span", roleDef.label, "role-option-label"));
        if (roleDef.description) copy.append(text("small", roleDef.description, "role-option-desc"));
        option.append(box, copy);
        fieldset.append(option);
        boxes.set(roleDef.id, box);
        searchText.set(roleDef.id, `${roleDef.label} ${roleDef.id.replaceAll("_", " ")} ${roleDef.description || ""}`.toLowerCase());
      }
      const noMatch = text("p", "No roles match that search.", "role-no-match");
      noMatch.hidden = true;

      const clearBtn = text("button", "Clear all roles", "btn-link role-clear");
      clearBtn.type = "button";
      clearBtn.addEventListener("click", () => commitRoles(slot, []));

      panel.append(searchLabel, search, resultStatus, fieldset, noMatch, clearBtn);
      chooser.append(panel);
      row.append(chooser);

      // Per-hero core-item milestones (separate from roles; never feeds ML features).
      const coreBox = text("div", "", "core-items-section");
      const coreHead = text("div", "", "core-items-head");
      coreHead.append(text("span", "Core-item milestones", "core-items-title"));
      const milestoneCountsEl = text("span", "No milestones", "milestone-counts");
      coreHead.append(milestoneCountsEl);
      const milestoneList = text("ul", "", "milestone-list");
      milestoneList.setAttribute("aria-label", `Core-item milestones for ${member.hero}`);
      const milestoneEmptyEl = text(
        "p",
        "No core-item milestones set. Blank deadline = incomplete (never late); saving ≠ owned.",
        "milestone-empty",
      );
      const milestoneChooser = text("details", "", "milestone-chooser");
      const milestoneSummary = text("summary", "Add core-item milestone", "milestone-chooser-summary");
      const milestonePanel = text("div", "", "milestone-chooser-panel");
      milestoneChooser.append(milestoneSummary, milestonePanel);
      coreBox.append(coreHead, milestoneList, milestoneEmptyEl, milestoneChooser);
      row.append(coreBox);

      roleRoster.append(row);
      const entry = {
        slot,
        row,
        portraitSlot,
        portraitAssetVer: globalThis.DeadlockDesk?.assets?.version ?? 0,
        heroEl,
        stateEl,
        lifeEl,
        statsEl,
        heroId: member.hero_id,
        invSection,
        invStaleTag,
        invCountEl,
        invValueEl,
        invTiersEl,
        invUnspentEl,
        invNoteEl,
        invDetails,
        invSummaryEl,
        invListEl,
        invEmptyEl,
        renderedInvSig: "",
        lastMember: member,
        lastCoaching: coaching,
        chipList,
        chips: new Map(),
        emptyEl,
        summary,
        search,
        resultStatus,
        noMatch,
        clearBtn,
        boxes,
        searchText,
        coreBox,
        milestoneCountsEl,
        milestoneList,
        milestoneNodes: new Map(),
        milestoneEmptyEl,
        milestoneChooser,
        milestoneSummary,
        milestonePanel,
        lastCoreEval: member.core_items || null,
        heroName: () => heroEl.textContent,
      };
      populateMilestonePanel(entry);
      search.addEventListener("input", () => filterRoleOptions(entry));
      invDetails.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && invDetails.open) {
          event.stopPropagation();
          invDetails.open = false;
          invSummaryEl.focus();
        }
      });
      chooser.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && chooser.open) {
          event.stopPropagation();
          if (event.target === search && search.value) {
            search.value = "";
            filterRoleOptions(entry);
          } else {
            chooser.open = false;
            summary.focus();
          }
        }
      });
      milestoneChooser.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && milestoneChooser.open) {
          event.stopPropagation();
          if (event.target === entry.milestoneSearch && entry.milestoneSearch.value) {
            entry.milestoneSearch.value = "";
            filterMilestoneOptions(entry);
          } else {
            milestoneChooser.open = false;
            milestoneSummary.focus();
          }
        }
      });
      roleRowMap.set(slot, entry);
    }
    renderedRoleRosterKey = structureKey;
  }

  const revisionNum = typeof serverRevision === "number" ? serverRevision : 0;
  const canApplyServerRoles = revisionNum >= lastServerRoleRevision;
  if (canApplyServerRoles) {
    lastServerRoleRevision = revisionNum;
  }

  for (const member of stableRoster) {
    const entry = roleRowMap.get(member.slot);
    if (!entry) continue;
    entry.heroEl.textContent = member.hero;
    entry.statsEl.textContent = formatRoleStats(member, coaching.telemetry);
    const staleSuffix = member.controller_stale ? " · DC stale" : "";
    if (member.alive_status === "dead") {
      entry.lifeEl.textContent =
        (member.respawn_remaining_s != null
          ? `Dead · ${Math.round(member.respawn_remaining_s)}s`
          : "Dead") + staleSuffix;
      entry.lifeEl.className = "hero-life-tag is-dead";
    } else if (member.alive_status === "alive") {
      entry.lifeEl.textContent = "Alive" + staleSuffix;
      entry.lifeEl.className = member.controller_stale
        ? "hero-life-tag is-stale-ctrl"
        : "hero-life-tag is-alive";
    } else {
      entry.lifeEl.textContent = member.controller_stale ? "DC · Stale" : "Life telemetry N/A";
      entry.lifeEl.className = member.controller_stale
        ? "hero-life-tag is-stale-ctrl"
        : "hero-life-tag is-unknown";
    }

    syncInventoryUI(entry, member, coaching);

    if (!pendingSlots.has(member.slot) && canApplyServerRoles) {
      const serverRoles = [...(member.roles || [])];
      confirmedRolesBySlot.set(member.slot, serverRoles);
      desiredRolesBySlot.set(member.slot, [...serverRoles]);
      syncSlotUI(member.slot, serverRoles, false);
    } else if (pendingSlots.has(member.slot)) {
      // A rebuilt row must keep showing the in-flight selection, not an empty state.
      syncSlotUI(member.slot, desiredRolesBySlot.get(member.slot) ?? [], true);
    }

    if (member.core_items) {
      entry.lastCoreEval = member.core_items;
    }
    if (!pendingCoreSlots.has(member.slot) && canApplyServerRoles) {
      const serverTargets = (member.core_items?.items || []).map((it) => ({
        item_id: it.item_id,
        deadline_s: it.deadline_s ?? null,
      }));
      confirmedCoreItemsBySlot.set(member.slot, serverTargets);
      desiredCoreItemsBySlot.set(
        member.slot,
        serverTargets.map((t) => ({ ...t })),
      );
      syncCoreItemsUI(member.slot, member.core_items, false);
    } else if (pendingCoreSlots.has(member.slot)) {
      const pendingTargets = desiredCoreItemsBySlot.get(member.slot) ?? [];
      syncCoreItemsUI(member.slot, previewCoreEval(member.slot, pendingTargets), true);
    }
  }
}

function renderCoaching(coaching, state) {
  if (!coaching) {
    renderTeamReadiness(null);
    return;
  }
  if (coaching.item_catalog?.available && !itemCatalog.available && !itemCatalogFetchInFlight) {
    fetchItemCatalog();
  }
  renderCoachingSummaryAndPlaybook(coaching);
  renderRoleEditor(coaching, state.match_id, state.mode, state.role_revision, state.session_id);
}

function renderSoulChart(points) {
  const svg = $("soul-chart");
  svg.replaceChildren();
  if (!points || points.length < 1) {
    $("soul-gap-summary").textContent = "No match timeline points recorded yet.";
    return;
  }
  const latest = points.at(-1);
  $("soul-gap-summary").textContent =
    `At ${clock(latest.seconds)}: ${teamName("team_a")} ${number(latest.team_a)} vs ${teamName("team_b")} ${number(latest.team_b)} (Gap ${signedNumber(latest.gap)})`;

  const ns = "http://www.w3.org/2000/svg";
  const make = (tag, attrs) => {
    const n = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.append(n);
    return n;
  };

  const first = points[0].seconds;
  const last = Math.max(first + 60, points.at(-1).seconds);
  const span = Math.max(1, last - first);
  const maxAbs = Math.max(2000, ...points.map((p) => Math.abs(p.gap)));

  make("line", {
    x1: 50,
    y1: 66,
    x2: 664,
    y2: 66,
    stroke: "#705b48",
    "stroke-dasharray": "4 4",
  });
  make("text", { x: 44, y: 70, fill: "#c4b5a4", "font-size": 11, "text-anchor": "end" }).textContent = "0";
  make("text", { x: 44, y: 22, fill: "#f2be6b", "font-size": 11, "text-anchor": "end" }).textContent =
    `+${Math.round(maxAbs / 1000)}k`;
  make("text", { x: 44, y: 116, fill: "#8cc1f5", "font-size": 11, "text-anchor": "end" }).textContent =
    `-${Math.round(maxAbs / 1000)}k`;

  const coords = points.map((p) => {
    const x = 50 + ((p.seconds - first) / span) * 614;
    const y = 66 - (p.gap / maxAbs) * 46;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  if (coords.length >= 2) {
    make("polyline", {
      points: coords.join(" "),
      fill: "none",
      stroke: "#f7eddf",
      "stroke-width": 2.4,
    });
  }
  for (const p of points) {
    const x = 50 + ((p.seconds - first) / span) * 614;
    const y = 66 - (p.gap / maxAbs) * 46;
    make("circle", {
      cx: x.toFixed(1),
      cy: y.toFixed(1),
      r: p === latest ? 4.8 : 2.8,
      fill: p.gap >= 0 ? "#e3a84b" : "#68a8ea",
      stroke: "#18120e",
      "stroke-width": 1,
    });
  }
  make("text", { x: 50, y: 132, fill: "#c4b5a4", "font-size": 11 }).textContent = clock(first);
  make("text", { x: 664, y: 132, fill: "#c4b5a4", "font-size": 11, "text-anchor": "end" }).textContent =
    clock(latest.seconds);
}

function renderHistory(points) {
  const svg = $("history");
  svg.replaceChildren();
  if (!points || points.length < 2) return;
  const ns = "http://www.w3.org/2000/svg";
  const first = points[0].seconds;
  const last = points.at(-1).seconds;
  const span = Math.max(1, last - first);
  const make = (tag, attrs) => {
    const n = document.createElementNS(ns, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    svg.append(n);
    return n;
  };
  make("line", {
    x1: 12,
    y1: 50,
    x2: 668,
    y2: 50,
    stroke: "#705b48",
    "stroke-dasharray": "4 5",
  });
  make("polyline", {
    points: points
      .map(
        (p) =>
          `${(12 + ((p.seconds - first) / span) * 656).toFixed(1)},${(90 - p.score_team_a * 80).toFixed(1)}`,
      )
      .join(" "),
    fill: "none",
    stroke: "#e3a84b",
    "stroke-width": 2.4,
  });
  make("text", { x: 12, y: 105, fill: "#c4b5a4", "font-size": 11 }).textContent = clock(first);
  make("text", { x: 668, y: 105, fill: "#c4b5a4", "font-size": 11, "text-anchor": "end" }).textContent =
    clock(last);
}

function renderWinnerChecks(state) {
  currentResultSession = state.session_id;
  syncReplayControls(state);

  const result = state.match_result || {};
  const heading = $("match-result-winner");
  heading.textContent = result.status === "verified"
    ? `${teamName(result.winner_side)} won`
    : !state.match_id ? "Awaiting a match"
    : result.status === "unavailable" ? "Final winner unavailable"
    : state.mode === "recorded" ? "Winner hidden until playback finishes"
    : "Awaiting verified final result";
  heading.className = result.status === "verified" ? "winner-confirmed" : "";
  $("match-result-note").textContent = result.status === "verified"
    ? `${state.mode === "recorded" ? "Saved completed-match result" : "Provider-confirmed final result"}. Checkpoint calls below are preserved from their observed times.`
    : result.message || (state.mode === "recorded"
      ? "The winner and correctness badges are revealed only at natural playback completion. Stopping early keeps the result hidden."
      : "Feed loss or stopping collection does not establish the winner. Automatic checks run every minute for up to two hours; you can check again later.");
  const check = $("check-result");
  check.hidden = state.mode !== "live" || result.status === "verified";
  check.disabled = resultWritePending || state.result_check?.busy || Date.now() / 1000 < (state.result_check?.next_check_at || 0);
  check.textContent = resultWritePending || state.result_check?.busy ? "Checking result…" : "Check result";
  const rows = $("winner-checks");
  rows.replaceChildren();
  const labels = { pending: "Waiting for checkpoint", not_captured: "Not captured", awaiting_result: result.status === "unavailable" ? "Result unavailable" : "Awaiting result", correct: "Correct", incorrect: "Incorrect" };
  for (const item of state.prediction_checks || []) {
    const checkpointModel = state.model_verification?.find(model => model.minute * 60 === item.cutoff_seconds)?.model;
    const liveModel = state.live_prediction || {};
    const sameLiveVersion = !item.prediction?.model_version || item.prediction.model_version === liveModel.model_version;
    const modelType = item.predictor === "ict324"
      ? item.prediction?.model || checkpointModel
      : item.prediction?.model_family || (sameLiveVersion ? liveModel.model_family : null);
    const modelName = ({ logistic_regression: "Logistic Regression", random_forest: "Random Forest", hist_gradient_boosting: "Histogram Gradient Boosting" })[modelType] || modelType || "Model unavailable";
    const predictorName = item.predictor === "ict324" ? "ICT 324 checkpoint" : "Continuous · experimental";
    const row = document.createElement("tr");
    row.append(text("th", clock(item.cutoff_seconds)),
      text("td", `${predictorName} (${modelName})`),
      text("td", item.prediction ? sideLabel(predictedSide(item.prediction), "Unavailable") : "—"),
      text("td", item.prediction ? clock(item.prediction.observed_seconds) : "—"));
    const badge = text("span", labels[item.status] || "Unavailable", `winner-check-badge is-${item.status}`);
    const cell = document.createElement("td");
    cell.append(badge);
    row.append(cell);
    rows.append(row);
  }
}

function render(state) {
  latestState = state;
  applyTeamDisplay(state.team_display || state.coaching?.team_display);
  renderWinnerChecks(state);
  updateConnectionFeedback();
  $("status").textContent = statusNames[state.status] || state.status;
  $("status").className = "status " + state.status;
  setText($("message"), state.message);
  $("match-label").textContent = state.match_id ? `Match ${state.match_id}` : "No connection";

  const isHistorical = Boolean(state.coaching?.historical_only);
  $("source-label").textContent =
    state.mode === "recorded"
      ? "Completed recorded match (playback, not live)"
      : state.mode === "live"
        ? isHistorical
          ? "Spectator broadcast · Historical snapshot"
          : "Live spectator broadcast"
        : "Waiting for a match";

  const snap = state.snapshot;
  const players = snap?.players || [];
  $("clock").textContent = clock(snap?.observed_seconds);
  $("roster-count").textContent = `${players.length} / 12 players`;
  const compactStatus = $("compact-status");
  if (compactStatus) {
    compactStatus.dataset.sessionId = state.session_id || "";
    compactStatus.dataset.roleRevision = String(state.role_revision ?? 0);
  }
  const shortSid = globalThis.DeadlockDesk
    ? globalThis.DeadlockDesk.shortSessionId(state.session_id)
    : state.session_id
      ? String(state.session_id).slice(0, 8)
      : "none";
  setText($("compact-session"), `Session ${shortSid} · rev ${state.role_revision ?? 0}`);
  $("freshness").textContent =
    state.mode === "recorded"
      ? "Recorded playback data"
      : isHistorical
        ? `Historical observation (${state.received_age_seconds != null ? `${Math.floor(state.received_age_seconds)}s old` : state.status})`
        : state.received_age_seconds == null
          ? "No data received"
          : `Received ${Math.floor(state.received_age_seconds)}s ago`;

  const modeBadge = $("scoreboard-mode-badge");
  if (modeBadge) {
    if (state.mode === "recorded") {
      modeBadge.textContent = "Recorded playback";
      modeBadge.className = "mode-badge is-recorded";
    } else if (isHistorical) {
      modeBadge.textContent = "Historical snapshot";
      modeBadge.className = "mode-badge is-historical";
    } else if (state.mode === "live" && players.length === 12) {
      modeBadge.textContent = "Live telemetry";
      modeBadge.className = "mode-badge is-live";
    } else {
      modeBadge.textContent = "Standby";
      modeBadge.className = "mode-badge";
    }
  }

  totals(teamRows(players, 2, "amber-players"), "amber");
  totals(teamRows(players, 3, "sapphire-players"), "sapphire");

  const notice = $("notice");
  let noticeText = "";
  let noticeKind = "";
  if (state.mode === "recorded") {
    noticeText =
      "Recorded playback of a completed recorded match. These are saved historical observations, not a live connection.";
    noticeKind = "recorded";
  }
  if (state.stale) {
    noticeText =
      "Live feed is stale (over 20s without player updates). Scoreboard numbers are historical and active calls are suppressed; frozen checkpoint results remain visible.";
    noticeKind = "error";
  }
  if (state.mode === "live" && ["stopped", "reconnecting"].includes(state.status)) {
    noticeText =
      "Live collection is not active. Displayed scoreboard stats are historical and active coaching calls are suppressed; frozen checkpoints remain visible.";
    noticeKind = "";
  }
  if (["error", "rate_limited"].includes(state.status)) {
    noticeText =
      state.message +
      (state.cooldown?.retry_at
        ? ` Public access can retry after ${new Date(state.cooldown.retry_at * 1000).toLocaleTimeString()}.`
        : "") +
      " Active calls are suppressed; frozen checkpoints remain visible.";
    noticeKind = "error";
  }
  notice.textContent = noticeText;
  notice.hidden = !noticeText;
  notice.className = "notice" + (noticeKind ? " " + noticeKind : "");

  renderLiveV2Prediction(state.live_prediction, state.v2_source_quality, state);
  renderMainModel(state);
  renderActiveBanner(state.active_checkpoint, state.comeback_12m, snap?.observed_seconds);
  renderCheckpoints(state.checkpoints || [], state.active_checkpoint?.cutoff_seconds, snap?.observed_seconds);
  renderCoaching(state.coaching, state);
  globalThis.DeadlockDesk?.renderMapOpportunities(
    $("map-opportunities-panel"),
    state.map_opportunities || null,
    {
      offline: dashboardOffline,
      onSelectPlay: (playId) => globalThis.DeadlockDesk.highlightPlaybookCard(playId, $("playbook-cards")),
    },
  );
  globalThis.DeadlockDesk?.renderStructureHealth(
    $("structure-health-panel"),
    state,
    { offline: dashboardOffline },
  );
  renderLiveObjectives(state.objectives, state.coaching?.objective_alerts, state.stream_status);
  renderSoulChart(state.soul_history || []);

  $("experimental").checked = Boolean(state.experimental_enabled);
  $("experimental-result").hidden = !state.experimental_enabled;
  const p = state.experimental;
  if (p) {
    $("experimental-winner").textContent = sideLabel(predictedSide(p), p.predicted_winner);
    $("experimental-score").textContent = `${teamName("team_a")} score · current stats at ${clock(p.observed_seconds)}`;
    $("experimental-value").textContent = percent(p.score_team_a);
    $("experimental-bar").style.width = percent(p.score_team_a);
  } else {
    $("experimental-winner").textContent = "Waiting for complete player data";
    $("experimental-score").textContent = "";
    $("experimental-value").textContent = "—";
    $("experimental-bar").style.width = "0%";
  }
  renderHistory(state.score_history || []);

  $("key-status").textContent = state.api_key_configured
    ? "An API key is configured for this process."
    : "Public access. A key is optional and stays in memory only.";
  $("session-note").textContent = state.session_folder
    ? "This session’s observations, checkpoint predictions, and coaching config are saved locally."
    : "Snapshots and predictions are saved locally.";

  const verification = $("model-verification");
  if (!verification.childElementCount && Array.isArray(state.model_verification)) {
    for (const item of state.model_verification) {
      const row = text("div", "", "verify-row");
      row.append(text("span", `${item.minute} min · ${item.model}`));
      row.append(text("strong", `${item.correct}/${item.matches}`));
      verification.append(row);
    }
  }
}

function renderLiveObjectives(objectives, objectiveAlerts, streamStatus) {
  const statusBadge = $("live-objectives-status-badge");
  const noteEl = $("live-objectives-note");
  const budgetEl = $("live-objectives-budget-badge");
  const structEl = $("live-objectives-structural-warning");
  const urgentEl = $("live-objectives-urgent-defense");
  if (!statusBadge) return;

  const obj = objectives && typeof objectives === "object" ? objectives : null;
  const avail = obj?.availability || "unavailable";
  const isObservedLive = avail === "observed_standing_only" || avail === "live";
  const currentSupported = Boolean(obj?.current_supported ?? obj?.aligned);
  const retainedObs = Boolean(isObservedLive && obj?.observed_standing && !currentSupported);
  const streamState = streamStatus?.objectives || avail;
  const lagText =
    typeof obj?.lag_seconds === "number" ? `${obj.lag_seconds.toFixed(1)}s lag` : "lag unknown";

  statusBadge.className = "hero-life-tag";
  if (isObservedLive && currentSupported) {
    statusBadge.classList.add("is-alive");
    statusBadge.textContent = `Observed standing · Aligned (tick ${obj.aligned_tick ?? "—"}, ${lagText})`;
  } else if (retainedObs) {
    statusBadge.classList.add("is-stale-ctrl");
    const statusMap = {
      paused_retained: `Paused · Retained (tick ${obj.aligned_tick ?? "—"})`,
      quiet_retained: `Quiet · Retained (tick ${obj.aligned_tick ?? "—"}, ${lagText})`,
      stale_retained: `Retained · Not current (tick ${obj.aligned_tick ?? "—"}, ${lagText})`,
    };
    statusBadge.textContent =
      statusMap[obj?.alignment_status] || `Retained (tick ${obj.aligned_tick ?? "—"}, ${lagText})`;
  } else if (avail === "budget_stopped") {
    statusBadge.classList.add("is-dead");
    statusBadge.textContent = "Budget cap stopped";
  } else if (avail === "bootstrapping") {
    statusBadge.classList.add("is-stale-ctrl");
    statusBadge.textContent = "Bootstrapping";
  } else {
    statusBadge.classList.add("is-unknown");
    statusBadge.textContent = streamState === "reconnecting" ? "Reconnecting" : "Unavailable";
  }

  if (budgetEl) {
    const usedBytes = obj?.budget?.used_bytes ?? obj?.budget_used_bytes ?? 0;
    const limBytes = obj?.budget?.session_limit_bytes ?? obj?.budget_limit_bytes ?? 50_000_000;
    const usedMb = (usedBytes / 1e6).toFixed(2);
    const limMb = (limBytes / 1e6).toFixed(1);
    budgetEl.textContent = `Objective stream budget: ${usedMb} / ${limMb} MB`;
  }

  if (noteEl) {
    if (isObservedLive && currentSupported) {
      noteEl.textContent =
        "Observed standing structures aligned to player tick. Total losses remain unknown until full-map completeness is proven; Shrines and Patron phase are unavailable live.";
    } else if (retainedObs) {
      const tsNote = obj?.last_received_at_utc ? ` Last received ${obj.last_received_at_utc}.` : "";
      noteEl.textContent =
        `${obj?.alignment_reason || "Cached objective observation is not verified at the current tick."}${tsNote} Urgent objective advice is suppressed.`;
    } else if (obj?.unavailable_reason) {
      noteEl.textContent = `${obj.unavailable_reason} Core player freshness and model predictions are unaffected.`;
    } else {
      noteEl.textContent =
        "Live objective stream inactive. Core player freshness and model predictions are unaffected.";
    }
  }

  if (structEl) {
    const sw = objectiveAlerts?.structural_warning;
    if (sw) {
      structEl.textContent = `${sw.title}: ${sw.message}`;
      structEl.hidden = false;
    } else {
      structEl.textContent = "";
      structEl.hidden = true;
    }
  }

  if (urgentEl) {
    const ud = objectiveAlerts?.urgent_defense;
    if (ud) {
      urgentEl.textContent = `${ud.title}: ${ud.message}`;
      urgentEl.hidden = false;
    } else {
      urgentEl.textContent = "";
      urgentEl.hidden = true;
    }
  }

  for (const side of ["team_a", "team_b"]) {
    const sideSlug = side.replace("_", "-");
    const titleEl = $(`live-objectives-${sideSlug}-title`);
    const badgeEl = $(`live-objectives-${sideSlug}-badge`);
    const metricsEl = $(`live-objectives-${sideSlug}-metrics`);
    if (titleEl) titleEl.textContent = teamName(side);
    if (!metricsEl) continue;
    metricsEl.replaceChildren();

    const standing = isObservedLive && (currentSupported || retainedObs) ? obj?.observed_standing?.[side] : null;
    const weakened = Boolean(isObservedLive && (currentSupported || retainedObs) && obj?.base_defenses_weakened?.[side]);

    if (badgeEl) {
      badgeEl.className = "hero-life-tag";
      if (!standing) {
        badgeEl.classList.add("is-unknown");
        badgeEl.textContent = avail === "bootstrapping" ? "Bootstrapping" : "Unavailable";
      } else if (retainedObs) {
        badgeEl.classList.add("is-stale-ctrl");
        badgeEl.textContent = weakened ? "Base defenses weakened (retained)" : "Retained (not current)";
      } else if (weakened) {
        badgeEl.classList.add("is-dead");
        badgeEl.textContent = "Base defenses weakened";
      } else {
        badgeEl.classList.add("is-alive");
        badgeEl.textContent = "Observed standing";
      }
    }

    const items = standing
      ? [
          `Observed standing Guardians: ${standing.guardians}`,
          `Observed standing Walkers: ${standing.walkers}`,
          `Observed standing Base Guardian statues: ${standing.base_guardian_statues}`,
          `Observed Patron entity: ${(standing.patron_entity ?? 0) > 0 ? "Present" : "Not observed"}`,
        ]
      : [
          "Observed standing Guardians: —",
          "Observed standing Walkers: —",
          "Observed standing Base Guardian statues: —",
          "Observed Patron entity: —",
        ];

    for (const label of items) {
      const pill = text("span", label, standing ? "inventory-pill" : "inventory-pill is-unavailable");
      metricsEl.append(pill);
    }
  }

  const inferredDetails = $("live-objectives-inferred-details");
  const inferredBody = $("live-objectives-inferred-body");
  if (inferredDetails && inferredBody) {
    const tr = obj?.tower_reconstruction || null;
    const trValid = Boolean(
      tr &&
      (tr.verification_state === "inferred_conditional" || tr.verification_state === "inferred_partial") &&
      tr.inferred_view &&
      tr.observed_tick != null
    );
    if (trValid) {
      inferredDetails.hidden = false;
      inferredBody.replaceChildren();
      const boundLabel = tr.join_observed_seconds_bound != null ? clock(tr.join_observed_seconds_bound) : "join";
      const partialNote =
        tr.verification_state === "inferred_partial"
          ? " Incomplete or partial slots were withheld as unknown."
          : "";
      inferredBody.append(
        text(
          "p",
          `Conditional rule (${tr.rule_version}) — Normal 3-lane mode verified; pre-join destruction times remain unknown (bounded < ${boundLabel}).${partialNote} Legacy lost_counts stays unknown; Shrines and Patron Stage 1 remain unavailable; main ML model stays gated.`,
          "poi-detail-note",
        ),
      );
      for (const side of ["team_a", "team_b"]) {
        const iv = tr.inferred_view[side];
        if (!iv) continue;
        const gTxt = iv.guardian_lost != null ? `${iv.guardian_lost}/3` : "unknown";
        const wTxt = iv.walker_lost != null ? `${iv.walker_lost}/3` : "unknown";
        const bTxt = iv.base_lost_paired != null ? `${iv.base_lost_paired}/3 lanes (${iv.base_guardian_statues_lost ?? "?"}/6 statues)` : "unknown";
        inferredBody.append(
          text(
            "p",
            `${teamName(side)} (inferred): Guardians lost ${gTxt} · Walkers lost ${wTxt} · Base Guardian lanes cleared ${bTxt} · Shrines unknown · Patron Stage 1 unknown.`,
            "poi-detail-note",
          ),
        );
      }
    } else {
      inferredDetails.hidden = true;
      inferredBody.replaceChildren();
    }
  }
}

let isCourseOnly = false;

async function refresh() {
  if (isCourseOnly) return;
  if (busy) { refreshQueued = true; return; }
  busy = true;
  const seq = ++refreshSeq;
  const version = matchActionVersion;
  const requestedAt = Date.now();
  try {
    const r = await fetch("/api/state", { cache: "no-store" });
    if (!r.ok) throw new Error("Could not read predictor state");
    const state = await r.json();
    if (version !== matchActionVersion || seq < lastAppliedRefreshSeq) return;
    lastAppliedRefreshSeq = seq;
    dashboardOffline = false;
    if (connectAttempt?.acknowledgedAt && requestedAt >= connectAttempt.acknowledgedAt) {
      if (state.mode === "live" && state.match_id === connectAttempt.matchId && state.session_id !== connectAttempt.previousSession) {
        connectAttempt.awaitingState = false;
      } else {
        connectAttempt = null;
      }
    }
    if (!controlsInitialized && state.match_id && document.activeElement !== $("match-id")) {
      $("match-id").value = String(state.match_id);
      controlsInitialized = true;
    }
    render(state);
  } catch {
    if (version !== matchActionVersion || seq < lastAppliedRefreshSeq) return;
    lastAppliedRefreshSeq = seq;
    dashboardOffline = true;
    if (latestState) renderMainModel(latestState);
    globalThis.DeadlockDesk?.renderMapOpportunities(
      $("map-opportunities-panel"),
      latestState?.map_opportunities || null,
      {
        offline: true,
        onSelectPlay: (playId) => globalThis.DeadlockDesk.highlightPlaybookCard(playId, $("playbook-cards")),
      },
    );
    globalThis.DeadlockDesk?.renderStructureHealth(
      $("structure-health-panel"),
      latestState || null,
      { offline: true },
    );
    updateConnectionFeedback();
    $("status").textContent = "Dashboard offline";
    $("message").textContent =
      "The local coaching dashboard is not responding. Start it again to reconnect.";
  } finally {
    busy = false;
    if (refreshQueued) {
      refreshQueued = false;
      void refresh();
    }
  }
}

$("connect-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (matchRequestPromise || stopWritePending || playbackStartPending) return;
  if (latestState?.mode === "live" && ["connecting", "buffering", "reconnecting"].includes(latestState.status)) return;
  const version = ++matchActionVersion;
  const matchId = Number($("match-id").value);
  connectionError = "";
  dashboardOffline = false;
  connectAttempt = {matchId, previousSession: latestState?.session_id, started: Date.now(), awaitingState: true};
  updateConnectionFeedback();
  const request = post("/api/connect", {match_id: matchId, broadcast_url: $("broadcast-url").value.trim()});
  matchRequestPromise = request;
  updateConnectionFeedback();
  try {
    await request;
    if (version === matchActionVersion && connectAttempt) connectAttempt.acknowledgedAt = Date.now();
    globalThis.DeadlockDesk?.windowSync.notifyStateChanged({ action: "connect" });
  } catch (error) {
    if (version === matchActionVersion) {
      connectAttempt = null;
      connectionError = error.message;
      toast(error.message);
    }
  } finally {
    if (matchRequestPromise === request) matchRequestPromise = null;
    updateConnectionFeedback();
    if (version === matchActionVersion) await refresh();
  }
});

$("stop").addEventListener("click", async () => {
  if (stopWritePending) return;
  const version = ++matchActionVersion;
  const pending = matchRequestPromise;
  connectAttempt = null;
  connectionError = "";
  stopWritePending = true;
  updateConnectionFeedback();
  syncReplayControls(latestState);
  try {
    // Cancel the actual server attempt even when its POST acknowledgement is slow.
    if (pending) await pending.catch(() => {});
    await post("/api/stop");
    globalThis.DeadlockDesk?.windowSync.notifyStateChanged({ action: "stop" });
  } catch (error) {
    if (version === matchActionVersion) { connectionError = error.message; toast(error.message); }
  } finally {
    stopWritePending = false;
    updateConnectionFeedback();
    syncReplayControls(latestState);
    if (version === matchActionVersion) await refresh();
  }
});

async function startPlayback(fixture) {
  if (playbackStartPending || matchRequestPromise || stopWritePending) return;
  const version = ++matchActionVersion;
  connectAttempt = null;
  connectionError = "";
  dashboardOffline = false;
  playbackStartPending = true;
  const request = post("/api/playback", fixture ? {fixture} : {});
  matchRequestPromise = request;
  updateConnectionFeedback();
  try {
    await request;
    controlsInitialized = false;
    globalThis.DeadlockDesk?.windowSync.notifyStateChanged({ action: "playback" });
  } catch (error) {
    if (version === matchActionVersion) { connectionError = error.message; toast(error.message); }
  } finally {
    if (matchRequestPromise === request) matchRequestPromise = null;
    playbackStartPending = false;
    updateConnectionFeedback();
    if (version === matchActionVersion) await refresh();
  }
}

$("playback").addEventListener("click", () => startPlayback());
$("playback-pilot")?.addEventListener("click", () => startPlayback("pilot"));
$("playback-main-model")?.addEventListener("click", () => startPlayback("main-model"));
$("playback-random").addEventListener("click", () => startPlayback("random"));

async function toggleReplay() {
  const session = currentResultSession;
  if (playbackWritePending || !session || matchRequestPromise || stopWritePending) return;
  const version = ++matchActionVersion;
  const action = playbackAction;
  playbackWritePending = true;
  syncReplayControls(latestState);
  try {
    await post("/api/playback/control", { session_id: session, action });
    if (version === matchActionVersion && latestState?.session_id === session && latestState.playback) {
      latestState.playback.state = action === "pause" ? "paused" : "running";
      updateConnectionFeedback();
    }
    globalThis.DeadlockDesk?.windowSync.notifyStateChanged({ action: "replay" });
  } catch (error) {
    toast(error.message);
  } finally {
    playbackWritePending = false;
    syncReplayControls(latestState);
    await refresh();
  }
}
$("replay-toggle").addEventListener("click", toggleReplay);
$("floating-replay")?.addEventListener("click", toggleReplay);

$("check-result").addEventListener("click", async () => {
  const session = currentResultSession;
  if (resultWritePending || !session) return;
  resultWritePending = true;
  $("check-result").disabled = true;
  try {
    await post("/api/result/check", { session_id: session });
  } catch (error) {
    toast(error.message);
  } finally {
    resultWritePending = false;
    await refresh();
  }
});

$("focus-side").addEventListener("change", (e) => {
  const nextFocus = e.target.value;
  const reqScopeKey = activeScopeKey;
  const reqSessionId = activeSessionId;
  const reqMatchId = activeMatchId;
  const reqMode = activeMode;
  enqueueCoachingWrite(async () => {
    try {
      const payload = {
        focus_side: nextFocus,
        session_id: reqSessionId || undefined,
        match_id: reqMatchId ?? undefined,
        mode: reqMode ?? undefined,
      };
      if (lastServerRoleRevision >= 0) {
        payload.expected_revision = lastServerRoleRevision;
      }
      const result = await post("/api/coaching", payload);
      if (activeScopeKey === reqScopeKey && typeof result.role_revision === "number") {
        lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
      }
      globalThis.DeadlockDesk?.windowSync.notifyStateChanged({
        session_id: result.session_id || reqSessionId,
        role_revision: result.role_revision,
      });
      await refresh();
    } catch (error) {
      toast(error.message);
      await refresh();
    }
  });
});

function launchCoachingWindow() {
  const fallback = $("popup-fallback-banner");
  const sync = globalThis.DeadlockDesk?.windowSync;
  if (sync) {
    const outcome = sync.openCoachingWindow(fallback);
    if (outcome.blocked) {
      toast("Popup blocked — use the direct /coaching link shown in the banner.");
    }
    return;
  }
  const win = window.open("/coaching", "deadlock_ict336_coaching_desk", "width=1680,height=980,resizable=yes,scrollbars=yes");
  if (!win && fallback) fallback.hidden = false;
}
$("open-coaching-window").addEventListener("click", launchCoachingWindow);
$("open-coaching-window-inline").addEventListener("click", launchCoachingWindow);
$("popup-fallback-close").addEventListener("click", () => {
  $("popup-fallback-banner").hidden = true;
});

$("experimental").addEventListener("change", async (e) => {
  try {
    await post("/api/experimental", { enabled: e.target.checked });
    await refresh();
  } catch (error) {
    toast(error.message);
  }
});

$("key-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await post("/api/key", { api_key: $("api-key").value });
    $("api-key").value = "";
    toast("Key configured for this process. Connect the match again.");
    await refresh();
  } catch (error) {
    toast(error.message);
  }
});

document.querySelectorAll(".wiki-tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    document.querySelectorAll(".wiki-tab").forEach((el) => el.classList.remove("is-active"));
    tab.classList.add("is-active");
  });
});

async function fetchItemCatalog() {
  if (itemCatalogFetchInFlight) return;
  itemCatalogFetchInFlight = true;
  try {
    const r = await fetch("/api/item-catalog");
    if (!r.ok) return;
    const data = await r.json();
    const items = Array.isArray(data?.items) ? data.items : [];
    const byId = new Map();
    for (const item of items) {
      if (item && typeof item.id === "number") byId.set(item.id, item);
    }
    itemCatalog = {
      available: Boolean(data?.available),
      status: data?.status || (data?.available ? "available" : "unavailable"),
      reason: data?.reason || null,
      items,
      byId,
    };
    itemCatalogFetched = true;
    populateAllMilestoneChoosers();
    refreshAllInventoryDisplays();
  } catch {
    itemCatalogFetched = true;
  } finally {
    itemCatalogFetchInFlight = false;
  }
}

fetch("/api/catalog")
  .then((r) => r.json())
  .then((data) => {
    catalog = data;
  })
  .catch(() => {});

fetchItemCatalog();
fetch("/api/recordings")
  .then((response) => {
    if (!response.ok) throw new Error("Recording library unavailable");
    return response.json();
  })
  .then((library) => {
    randomRecordingsAvailable = Boolean(library.available && library.count > 0);
    $("playback-random").disabled = Boolean(matchRequestPromise) || stopWritePending || playbackStartPending || !randomRecordingsAvailable;
    $("playback-random-hint").textContent = randomRecordingsAvailable
      ? `${library.count} saved matches · shuffled without immediate repeats. Development recordings for demonstration, not an accuracy test. Winner stays hidden until playback ends.`
      : library.message || "No eligible saved recordings are available. The two fixed demos still work.";
  })
  .catch(() => {
    $("playback-random-hint").textContent = "Recording library unavailable. Restart the updated dashboard to enable random demos.";
  });
if (globalThis.DeadlockDesk) {
  globalThis.DeadlockDesk.assets.onChange(() => {
    for (const entry of roleRowMap.values()) {
      if (entry.portraitSlot && entry.portraitAssetVer !== globalThis.DeadlockDesk.assets.version) {
        entry.portraitAssetVer = globalThis.DeadlockDesk.assets.version;
        entry.portraitSlot.replaceChildren(
          globalThis.DeadlockDesk.assets.buildHeroPortrait(entry.heroId, entry.heroName(), { size: "sm" }),
        );
      }
    }
    refreshAllInventoryDisplays();
    if (latestState) {
      const players = latestState.snapshot?.players || [];
      totals(teamRows(players, 2, "amber-players"), "amber");
      totals(teamRows(players, 3, "sapphire-players"), "sapphire");
    }
  });
  void globalThis.DeadlockDesk.assets.load();
  globalThis.DeadlockDesk.windowSync.subscribe(() => {
    void refresh();
  });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") void refresh();
});
window.addEventListener("focus", () => {
  void refresh();
});
window.addEventListener("online", () => {
  void refresh();
});

initializeUsability();
if (typeof initCoursePredictor === "function") {
  initCoursePredictor();
}

void (async function boot() {
  try {
    const r = await fetch("/api/health");
    if (r.ok) {
      const data = await r.json();
      if (data.course_only) {
        isCourseOnly = true;
        document.body.classList.add("course-only-mode");
        const connectForm = $("connect-form");
        if (connectForm) connectForm.hidden = true;
        const playCtrl = document.querySelector(".playback-grid");
        if (playCtrl) playCtrl.hidden = true;
        const coachingLinks = document.querySelectorAll('a[href^="/coaching"]');
        coachingLinks.forEach((el) => { el.hidden = true; });
        const noticeEl = $("notice");
        if (noticeEl) {
          noticeEl.hidden = false;
          noticeEl.className = "notice";
          noticeEl.textContent = "Course Predictor Mode: Stateless manual feature input with frozen model. Live match controls and coaching desk are disabled.";
        }
        return;
      }
    }
  } catch {}
  refresh();
  setInterval(refresh, 1500);
  setInterval(updateConnectionFeedback, 1000);
})();

// Shared interactive predictor form implementation is maintained in /course_predictor.js.

