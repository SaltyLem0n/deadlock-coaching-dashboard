/* Monitor 2 — Dedicated Dual-Screen Coaching Desk controller (/coaching). */
(function initCoachingDeskPage() {
  "use strict";

  const D = window.DeadlockDesk;
  const $ = (id) => document.getElementById(id);

  let heroCatalog = {};
  let itemCatalog = {
    available: false,
    status: "unavailable",
    reason: "Item catalog artifact (live-v2/catalog/items.json) is not available yet.",
    items: [],
    byId: new Map(),
  };
  let itemCatalogFetchInFlight = false;

  let teamDisplay = {
    team_a: { side: "team_a", name: "Hidden King" },
    team_b: { side: "team_b", name: "The Archmother" },
  };
  const teamName = (side) => teamDisplay[side]?.name || (side === "team_b" ? "The Archmother" : "Hidden King");

  let latestState = null;
  let deskOffline = false;
  let refreshInFlight = false;
  let refreshQueued = false;
  let refreshSeq = 0;
  let lastAppliedSeq = 0;
  let toastTimer = null;

  // Session/revision-scoped editor state so pending edits, focus, and open drawers survive 1.5s polling.
  let activeSessionId = null;
  let activeMatchId = null;
  let activeMode = null;
  let activeScopeKey = "";
  let lastServerRoleRevision = -1;
  let renderedTeamsKey = "";
  let coachingWriteQueue = Promise.resolve();
  let focusWritePending = false;

  const roleLabelById = new Map();
  const heroRowMap = new Map();
  const confirmedRolesBySlot = new Map();
  const desiredRolesBySlot = new Map();
  const slotSeq = new Map();
  const pendingSlots = new Map();
  const confirmedCoreItemsBySlot = new Map();
  const desiredCoreItemsBySlot = new Map();
  const coreSlotSeq = new Map();
  const pendingCoreSlots = new Map();

  function toast(message) {
    const node = $("desk-toast");
    if (!node) return;
    node.textContent = message;
    node.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      node.hidden = true;
    }, 6500);
  }

  function setEditorStatus(message, isError = false) {
    const el = $("desk-editor-status");
    if (!el) return;
    if (!message) {
      el.hidden = true;
      el.textContent = "";
      el.className = "role-editor-status desk-editor-status";
      return;
    }
    el.hidden = false;
    el.textContent = message;
    el.className = "role-editor-status desk-editor-status" + (isError ? " is-error" : "");
  }

  function resetEditorState() {
    lastServerRoleRevision = -1;
    renderedTeamsKey = "";
    heroRowMap.clear();
    confirmedRolesBySlot.clear();
    desiredRolesBySlot.clear();
    slotSeq.clear();
    pendingSlots.clear();
    confirmedCoreItemsBySlot.clear();
    desiredCoreItemsBySlot.clear();
    coreSlotSeq.clear();
    pendingCoreSlots.clear();
    focusWritePending = false;
    setEditorStatus("", false);
  }

  function enqueueCoachingWrite(fn) {
    const next = coachingWriteQueue.catch(() => {}).then(fn);
    coachingWriteQueue = next;
    return next;
  }

  function applyTeamDisplay(map) {
    if (map && typeof map === "object") {
      for (const side of ["team_a", "team_b"]) {
        if (map[side]?.name) teamDisplay[side] = { ...teamDisplay[side], ...map[side] };
      }
    }
    const nameA = teamName("team_a");
    const nameB = teamName("team_b");
    D.setText($("desk-team-a-name"), nameA);
    D.setText($("desk-team-b-name"), nameB);
    $("desk-team-a-roster")?.setAttribute("aria-label", `${nameA} six-player roster`);
    $("desk-team-b-roster")?.setAttribute("aria-label", `${nameB} six-player roster`);
    const select = $("desk-focus-side");
    if (select) {
      for (const option of select.options) {
        if (option.value === "team_a") option.textContent = `${nameA} (Team A)`;
        else if (option.value === "team_b") option.textContent = `${nameB} (Team B)`;
      }
    }
  }

  function renderSessionHeader(state) {
    const strip = $("desk-session-strip");
    const summary = D.formatFreshnessSummary(state, deskOffline);
    const modeBadge = $("desk-mode-badge");
    if (modeBadge) {
      D.setText(modeBadge, summary.modeLabel);
      modeBadge.className = `compact-mode ${summary.modeClass}`;
    }
    D.setText($("desk-match-label"), state?.match_id ? `Match ${state.match_id}` : "No match");
    D.setText($("desk-clock"), D.clock(state?.snapshot?.observed_seconds));
    D.setText($("desk-freshness"), summary.freshnessText);

    const sessionId = state?.session_id || "";
    const rev = typeof state?.role_revision === "number" ? state.role_revision : 0;
    const tick = state?.snapshot?.tick;
    const tokenEl = $("desk-session-id");
    if (tokenEl) {
      const tickPart = tick != null ? ` · tick ${tick}` : "";
      D.setText(tokenEl, `Session ${D.shortSessionId(sessionId)} · rev ${rev}${tickPart}`);
      tokenEl.title = sessionId
        ? `Shared server session ${sessionId} (coaching revision ${rev})`
        : "No active match session";
    }
    if (strip) {
      strip.dataset.sessionId = sessionId;
      strip.dataset.roleRevision = String(rev);
      strip.dataset.matchId = state?.match_id != null ? String(state.match_id) : "";
    }

    const focusSelect = $("desk-focus-side");
    if (focusSelect) {
      focusSelect.disabled = deskOffline || focusWritePending;
      if (document.activeElement !== focusSelect && !focusWritePending && state?.coaching?.focus_side) {
        focusSelect.value = state.coaching.focus_side;
      }
    }

    const notice = $("desk-notice");
    if (notice) {
      let textVal = "";
      let kind = "";
      if (deskOffline) {
        textVal =
          "Local dashboard server is offline or unreachable. Displayed coaching data is stale; reconnect the local server to resume updates and edits.";
        kind = "error";
      } else if (state?.mode === "recorded" && state?.playback?.state === "paused") {
        textVal =
          "Recorded playback paused on the shared server session. Match clock and observations are frozen (not live).";
        kind = "recorded";
      } else if (state?.mode === "recorded") {
        textVal =
          "Recorded playback of a completed match (shared with the main dashboard). Saved observations, not a live broadcast.";
        kind = "recorded";
      } else if (state?.stale) {
        textVal =
          "Live spectator feed is stale (over 20s without player updates). Displayed observations are historical and active calls are suppressed.";
        kind = "error";
      } else if (state?.mode === "live" && ["stopped", "reconnecting"].includes(state.status)) {
        textVal =
          "Live collection is paused or reconnecting. Displayed stats are historical and active coaching calls are suppressed.";
        kind = "";
      } else if (["error", "rate_limited"].includes(state?.status)) {
        textVal =
          (state.message || "Provider connection issue.") +
          (state.cooldown?.retry_at
            ? ` Retry permitted after ${new Date(state.cooldown.retry_at * 1000).toLocaleTimeString()}.`
            : "") +
          " Active calls are suppressed.";
        kind = "error";
      }
      notice.textContent = textVal;
      notice.hidden = !textVal;
      notice.className = "notice desk-notice" + (kind ? ` ${kind}` : "");
    }
  }

  function renderTeamHeaderReadiness(sideKey, sideSummary, isHistorical) {
    const target = $(sideKey === "team_a" ? "desk-team-a-readiness" : "desk-team-b-readiness");
    if (!target) return;
    target.replaceChildren();
    const complete = Boolean(sideSummary?.roster_complete);
    const aliveOk = Boolean(complete && sideSummary?.alive_verified && D.validNonNegNum(sideSummary?.alive_count));
    const respawnOk = Boolean(complete && sideSummary?.respawn_available && D.validNonNegNum(sideSummary?.dead_respawn_total_s));
    const econOk = Boolean(complete && sideSummary?.dead_economy_available && D.validNonNegNum(sideSummary?.dead_souls_total));

    const alivePill = D.text(
      "span",
      aliveOk ? `Alive ${sideSummary.alive_count}/6` : "Alive N/A",
      `inventory-pill ${aliveOk ? (sideSummary.dead_count > 0 ? "is-unspent" : "is-verified") : "is-unavailable"}`,
    );
    const respawnPill = D.text(
      "span",
      respawnOk ? `Respawn total ${D.formatRespawnSeconds(sideSummary.dead_respawn_total_s)}` : "Respawn N/A",
      `inventory-pill ${respawnOk ? "is-verified" : "is-unavailable"}`,
    );
    const deadSoulsPill = D.text(
      "span",
      econOk ? `Dead-hero souls ${D.number(sideSummary.dead_souls_total)}` : "Dead-hero souls N/A",
      `inventory-pill ${econOk ? (sideSummary.dead_souls_total > 0 ? "is-unspent" : "is-verified") : "is-unavailable"}`,
    );
    deadSoulsPill.title = "Temporarily unavailable combat economy while dead (not lost currency).";
    target.append(alivePill, respawnPill, deadSoulsPill);
    if (isHistorical) {
      target.append(D.text("span", "Historical", "inventory-stale-tag"));
    }
  }

  function renderReadinessPanel(coaching) {
    const tr = coaching?.team_readiness || null;
    const isHistorical = Boolean(coaching?.historical_only || tr?.is_historical || deskOffline);
    const isPlayback = Boolean(coaching?.is_playback || tr?.is_playback);

    const heading = $("desk-readiness-heading");
    const freshnessEl = $("desk-readiness-freshness");
    const noteEl = $("desk-readiness-note");

    if (heading) {
      if (deskOffline) heading.textContent = "Stale team readiness (server offline)";
      else if (isHistorical && isPlayback) heading.textContent = "Recorded · last observed team readiness (historical)";
      else if (isHistorical) heading.textContent = "Last observed team readiness (historical · not current)";
      else if (isPlayback) heading.textContent = "Recorded team readiness (not live)";
      else heading.textContent = "Team readiness summary";
    }
    if (freshnessEl) {
      freshnessEl.hidden = !(isHistorical || isPlayback || deskOffline);
      freshnessEl.textContent = deskOffline
        ? "Offline (stale)"
        : tr?.freshness_label || (isHistorical ? "Historical (not current)" : "Recorded (not live)");
    }
    if (noteEl) {
      const baseNote =
        tr?.clarification ||
        "Souls held by dead heroes represent temporarily unavailable combat economy while dead — not lost currency.";
      noteEl.textContent = baseNote;
    }

    const renderSide = (prefix, roleLabel, summary, fallbackSide) => {
      const titleEl = $(`desk-readiness-${prefix}-title`);
      const badgeEl = $(`desk-readiness-${prefix}-badge`);
      const metricsEl = $(`desk-readiness-${prefix}-metrics`);
      if (!titleEl || !badgeEl || !metricsEl) return;
      const side = summary?.side || fallbackSide || null;
      const resolved = side ? teamName(side) : summary?.team || null;
      titleEl.textContent = resolved ? `${roleLabel}: ${resolved}` : `${roleLabel} team`;

      const complete = Boolean(summary?.roster_complete);
      const aliveOk = Boolean(complete && summary?.alive_verified && D.validNonNegNum(summary?.alive_count));
      const respawnOk = Boolean(complete && summary?.respawn_available && D.validNonNegNum(summary?.dead_respawn_total_s));
      const econOk = Boolean(complete && summary?.dead_economy_available && D.validNonNegNum(summary?.dead_souls_total));

      if (!aliveOk) {
        badgeEl.textContent = "Unavailable";
        badgeEl.className = isHistorical ? "hero-life-tag is-stale-ctrl" : "hero-life-tag is-unknown";
      } else {
        const deadCount = D.validNonNegNum(summary.dead_count) ? summary.dead_count : Math.max(0, 6 - summary.alive_count);
        const statusText = deadCount === 0 ? "All alive" : `${deadCount} dead`;
        badgeEl.textContent = isHistorical ? `Last observed: ${statusText}` : statusText;
        badgeEl.className = isHistorical
          ? "hero-life-tag is-stale-ctrl"
          : deadCount === 0
            ? "hero-life-tag is-alive"
            : "hero-life-tag is-dead";
      }

      metricsEl.replaceChildren(
        D.text(
          "span",
          aliveOk ? `Alive: ${summary.alive_count}/6` : "Alive: Unavailable",
          `inventory-pill ${aliveOk ? "is-verified" : "is-unavailable"}`,
        ),
        D.text(
          "span",
          respawnOk ? `Dead respawn total: ${D.formatRespawnSeconds(summary.dead_respawn_total_s)}` : "Dead respawn total: Unavailable",
          `inventory-pill ${respawnOk ? "is-verified" : "is-unavailable"}`,
        ),
        D.text(
          "span",
          econOk
            ? `Souls held by dead heroes: ${D.number(summary.dead_souls_total)} (temporarily unavailable)`
            : "Souls held by dead heroes: Unavailable",
          `inventory-pill ${econOk ? (summary.dead_souls_total > 0 ? "is-unspent" : "is-verified") : "is-unavailable"}`,
        ),
      );
    };

    renderSide("coached", "Coached", tr?.coached || null, coaching?.resolved_side || tr?.coached_side || null);
    renderSide("opponent", "Opponent", tr?.opponent || null, coaching?.opponent_side || tr?.opponent_side || null);
    renderTeamHeaderReadiness("team_a", tr?.teams?.team_a || null, isHistorical);
    renderTeamHeaderReadiness("team_b", tr?.teams?.team_b || null, isHistorical);
  }

  function renderPlaybook(coaching) {
    D.setText($("desk-coaching-summary"), coaching?.summary || "Waiting for complete 12-player telemetry.");

    const focusBadge = $("desk-focus-badge");
    if (focusBadge) {
      if (coaching?.resolved_team) {
        const gap = coaching.telemetry?.soul_gap ?? 0;
        const prefix = deskOffline
          ? "Offline · "
          : coaching.historical_only
            ? "Historical · "
            : coaching.is_playback
              ? "Playback · "
              : "";
        focusBadge.textContent = `${prefix}${coaching.resolved_team} (${D.signedNumber(gap)} souls)`;
        focusBadge.className =
          "focus-badge " + (coaching.resolved_side === "team_a" ? "amber-badge" : "sapphire-badge");
      } else {
        focusBadge.textContent = "Auto focus";
        focusBadge.className = "focus-badge";
      }
    }

    const focusTagA = $("desk-team-a-focus-tag");
    const focusTagB = $("desk-team-b-focus-tag");
    if (focusTagA) focusTagA.hidden = coaching?.resolved_side !== "team_a";
    if (focusTagB) focusTagB.hidden = coaching?.resolved_side !== "team_b";
    $("desk-team-a")?.classList.toggle("is-focused-team", coaching?.resolved_side === "team_a");
    $("desk-team-b")?.classList.toggle("is-focused-team", coaching?.resolved_side === "team_b");

    const feedBanner = $("desk-feed-banner");
    if (feedBanner) {
      if (deskOffline) {
        feedBanner.hidden = false;
        feedBanner.className = "feed-banner is-historical";
        feedBanner.textContent = "Local server offline — active playbook calls are stale until reconnected.";
      } else if (coaching?.historical_only) {
        feedBanner.hidden = false;
        feedBanner.className = "feed-banner is-historical";
        feedBanner.textContent =
          coaching.suppression_reason ||
          "Live feed is not current. Active calls are suppressed; displayed stats are historical.";
      } else if (coaching?.is_playback) {
        feedBanner.hidden = false;
        feedBanner.className = "feed-banner is-recorded";
        feedBanner.textContent = "Recorded playback mode: saved completed-match observations (not live).";
      } else {
        feedBanner.hidden = true;
        feedBanner.textContent = "";
      }
    }

    const deadBanner = $("desk-dead-banner");
    if (deadBanner) {
      const deadList = coaching?.dead_heroes || [];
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
        deadBanner.textContent = `Dead coached heroes (not assigned active tasks): ${formatted}.`;
      } else if (coaching?.ready && coaching.death_telemetry_available === false) {
        deadBanner.hidden = false;
        deadBanner.className = "dead-banner is-unknown";
        deadBanner.textContent = "Live alive/dead status unavailable in this feed (cumulative K/D/A only).";
      } else {
        deadBanner.hidden = true;
        deadBanner.textContent = "";
      }
    }

    const structEl = $("desk-obj-structural");
    if (structEl) {
      const sw = coaching?.objective_alerts?.structural_warning;
      if (sw) {
        structEl.textContent = `${sw.title}: ${sw.message}`;
        structEl.hidden = false;
      } else {
        structEl.textContent = "";
        structEl.hidden = true;
      }
    }
    const urgentEl = $("desk-obj-urgent");
    if (urgentEl) {
      const ud = coaching?.objective_alerts?.urgent_defense;
      if (ud) {
        urgentEl.textContent = `${ud.title}: ${ud.message}`;
        urgentEl.hidden = false;
      } else {
        urgentEl.textContent = "";
        urgentEl.hidden = true;
      }
    }

    if (coaching?.observed_scope) D.setText($("desk-scope-observed"), coaching.observed_scope);
    if (coaching?.unobserved_scope) D.setText($("desk-scope-unobserved"), coaching.unobserved_scope);

    renderReadinessPanel(coaching);

    const playsRoot = $("desk-playbook-cards");
    if (!playsRoot) return;
    playsRoot.replaceChildren();
    for (const play of coaching?.plays || []) {
      const suppressed = Boolean(play.suppressed || deskOffline);
      const isConditional = play.id === "fight_with_advantage" && !suppressed;
      const cardClasses = ["play-card", "desk-play-card"];
      if (suppressed) cardClasses.push("suppressed");
      else if (play.recommended) cardClasses.push("recommended");
      else if (isConditional) cardClasses.push("conditional");

      const card = D.text("article", "", cardClasses.join(" "));
      card.dataset.playId = play.id || "";
      const head = D.text("div", "", "play-head");
      head.append(D.text("span", play.eyebrow, "play-eyebrow"));

      const pillClasses = ["play-priority"];
      if (suppressed) pillClasses.push("suppressed-pill");
      else if (play.recommended) pillClasses.push("primary-pill");
      else if (isConditional) pillClasses.push("conditional-pill");
      head.append(D.text("span", deskOffline ? "STALE · OFFLINE" : play.priority, pillClasses.join(" ")));
      card.append(head);

      card.append(D.text("h3", play.title));
      const hasUnassigned = Array.isArray(play.unassigned_roles) && play.unassigned_roles.length > 0;
      card.append(D.text("p", play.assigned_roles, "play-roles" + (hasUnassigned ? " has-unassigned" : "")));
      card.append(D.text("p", play.action, "play-action"));

      if (Array.isArray(play.dead_heroes) && play.dead_heroes.length > 0) {
        const deadSummary = play.dead_heroes
          .map((d) =>
            d.respawn_remaining_s != null
              ? `${d.hero} (${Math.round(d.respawn_remaining_s)}s)`
              : `${d.hero} (respawn unknown)`,
          )
          .join(", ");
        card.append(D.text("p", `Dead tagged heroes (not assigned): ${deadSummary}`, "play-dead"));
      }

      // Put extended evidence/unmet conditions/abort in a tidy expandable section for non-primary plays,
      // and keep primary call evidence directly visible for rapid scanning.
      if (play.recommended || suppressed) {
        if (play.observed_evidence) {
          card.append(D.text("p", `Observed: ${play.observed_evidence}`, "play-evidence"));
        }
        if (play.unobserved_conditions) {
          card.append(D.text("p", play.unobserved_conditions, "play-unobserved"));
        }
        card.append(D.text("p", play.abort, "play-abort"));
      } else {
        const more = D.text("details", "", "desk-play-more");
        more.append(D.text("summary", "Evidence, unmet conditions & abort criteria"));
        if (play.observed_evidence) {
          more.append(D.text("p", `Observed: ${play.observed_evidence}`, "play-evidence"));
        }
        if (play.unobserved_conditions) {
          more.append(D.text("p", play.unobserved_conditions, "play-unobserved"));
        }
        more.append(D.text("p", play.abort, "play-abort"));
        card.append(more);
      }
      playsRoot.append(card);
    }
  }

  function roleLabel(roleId) {
    return roleLabelById.get(roleId) || roleId;
  }

  function syncSelectedRoleChips(entry, roles, isSaving) {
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
        chip = D.text("li", "", "role-chip");
        chip.dataset.role = roleId;
        chip.append(D.text("span", roleLabel(roleId), "role-chip-label"));
        const remove = D.text("button", "×", "role-chip-remove");
        remove.type = "button";
        remove.setAttribute("aria-label", `Remove ${roleLabel(roleId)} from ${entry.heroName()}`);
        remove.addEventListener("click", () => {
          const siblings = [...chipList.querySelectorAll(".role-chip-remove")];
          const at = siblings.indexOf(remove);
          const neighbour = siblings[at + 1] || siblings[at - 1] || entry.drawerSummary;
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
      const anchor = chipList.children[index];
      if (anchor !== chip) chipList.insertBefore(chip, anchor || null);
    });
    entry.roleEmptyEl.hidden = true;
    entry.footerRow.hidden = wanted.length === 0;
    entry.roleClearBtn.disabled = wanted.length === 0 || deskOffline;
  }

  function syncSlotRolesUI(slot, roles, isSaving) {
    const entry = heroRowMap.get(slot);
    if (!entry) return;
    const ordered = [...roleLabelById.keys()].filter((id) => (roles || []).includes(id));
    const activeSet = new Set(ordered);
    entry.card.classList.toggle("is-saving", Boolean(isSaving));
    entry.card.setAttribute("aria-busy", String(Boolean(isSaving)));

    if (isSaving) {
      entry.roleStateEl.textContent = "Saving…";
      entry.roleStateEl.className = "role-state-tag";
    } else if (activeSet.size === 0) {
      entry.roleStateEl.textContent = "Unassigned";
      entry.roleStateEl.className = "role-state-tag is-unassigned";
    } else {
      entry.roleStateEl.textContent = `${activeSet.size} role${activeSet.size > 1 ? "s" : ""}`;
      entry.roleStateEl.className = "role-state-tag is-assigned";
    }

    syncSelectedRoleChips(entry, ordered, isSaving);

    for (const [roleId, box] of entry.roleBoxes.entries()) {
      const isActive = activeSet.has(roleId);
      if (box.checked !== isActive) box.checked = isActive;
      box.disabled = deskOffline;
      box.closest(".role-option")?.classList.toggle("is-selected", isActive);
    }
  }

  function filterRoleOptions(entry) {
    const query = entry.roleSearch.value.trim().toLowerCase();
    let visible = 0;
    for (const [roleId, box] of entry.roleBoxes.entries()) {
      const option = box.closest(".role-option");
      const haystack = entry.roleSearchText.get(roleId);
      const match = !query || haystack.includes(query);
      option.hidden = !match;
      if (match) visible += 1;
    }
    entry.roleNoMatch.hidden = visible > 0;
    entry.roleResultStatus.textContent = query
      ? `${visible} role${visible === 1 ? "" : "s"} match “${entry.roleSearch.value.trim()}”`
      : "";
  }

  function commitRoles(slot, nextRoles) {
    const entry = heroRowMap.get(slot);
    if (!entry) return;
    if (deskOffline) {
      setEditorStatus("Local dashboard server is offline. Reconnect before saving role edits.", true);
      return;
    }
    const ordered = [...roleLabelById.keys()].filter((id) => nextRoles.includes(id));
    desiredRolesBySlot.set(slot, ordered);
    const seq = (slotSeq.get(slot) || 0) + 1;
    slotSeq.set(slot, seq);
    pendingSlots.set(slot, seq);
    syncSlotRolesUI(slot, ordered, true);

    const reqScopeKey = activeScopeKey;
    const reqSessionId = activeSessionId;
    const reqMatchId = activeMatchId;
    const reqMode = activeMode;
    const reqHeroId = entry.heroId;

    enqueueCoachingWrite(async () => {
      if (activeScopeKey !== reqScopeKey) return;
      if (slotSeq.get(slot) !== seq) return;
      try {
        const payload = {
          roles: { [slot]: ordered },
          session_id: reqSessionId || undefined,
          match_id: reqMatchId,
          mode: reqMode,
          hero_ids: reqHeroId != null ? { [slot]: reqHeroId } : undefined,
        };
        if (lastServerRoleRevision >= 0) {
          payload.expected_revision = lastServerRoleRevision;
        }
        const result = await D.postJson("/api/coaching", payload);
        if (activeScopeKey !== reqScopeKey) return;
        if (slotSeq.get(slot) !== seq) return;
        pendingSlots.delete(slot);
        if (typeof result.role_revision === "number") {
          lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
        }
        const teams = result.coaching?.teams_roster;
        const allMembers = teams
          ? [...(teams.team_a || []), ...(teams.team_b || [])]
          : result.coaching?.roster_roles || [];
        const updated = allMembers.find((m) => m.slot === slot);
        const confirmed = updated ? [...updated.roles] : ordered;
        confirmedRolesBySlot.set(slot, confirmed);
        desiredRolesBySlot.set(slot, [...confirmed]);
        syncSlotRolesUI(slot, confirmed, false);
        setEditorStatus("", false);
        if (result.coaching) renderPlaybook(result.coaching);
        D.windowSync.notifyStateChanged({
          session_id: result.session_id || reqSessionId,
          role_revision: result.role_revision,
        });
      } catch (err) {
        if (activeScopeKey !== reqScopeKey) return;
        if (slotSeq.get(slot) !== seq) return;
        pendingSlots.delete(slot);
        const fallback = confirmedRolesBySlot.get(slot) || [];
        desiredRolesBySlot.set(slot, [...fallback]);
        syncSlotRolesUI(slot, fallback, false);
        const errMsg = err.conflict
          ? `Edit conflict: ${err.message} Refreshed latest server state — please re-apply if still needed.`
          : `Could not save role update: ${err.message}`;
        setEditorStatus(errMsg, true);
        toast(errMsg);
        void refresh();
      }
    });
  }

  function previewCoreEval(slot, targets) {
    const entry = heroRowMap.get(slot);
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
        slot_type: cat?.slot_type ?? null,
        deadline_s: t.deadline_s ?? null,
        deadline_label: t.deadline_s != null ? D.clock(t.deadline_s) : null,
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

  function syncCoreMilestonesUI(slot, coreEval, isSaving) {
    const entry = heroRowMap.get(slot);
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
    const items = ev.items || [];
    const statusLabels = {
      complete: "Owned",
      incomplete: "Incomplete",
      late: "Late",
      unavailable: "Inv N/A",
    };

    // 1. Compact planned-milestones bar on the hero card (visually distinct from observed owned items).
    const compactSig = JSON.stringify({
      saving: Boolean(isSaving),
      assetVer: D.assets.version,
      items: items.map((i) => [i.item_id, i.status, i.deadline_label, i.stale]),
    });
    if (compactSig !== entry.renderedCompactMilestonesSig) {
      entry.renderedCompactMilestonesSig = compactSig;
      entry.compactMilestoneStrip.replaceChildren();
      if (items.length > 0) {
        entry.compactMilestoneRow.hidden = false;
        for (const item of items) {
          const pill = D.text("span", "", `desk-milestone-pill is-${item.status}`);
          pill.title = `${item.name} · Target ${item.deadline_label || "no deadline"} · ${statusLabels[item.status] || item.status}${item.saving_note ? ` · ${item.saving_note}` : ""}`;
          pill.append(
            D.assets.buildItemIcon(item.item_id, item.name, {
              size: "xs",
              slotType: item.slot_type,
              decorative: true,
            }),
          );
          const txt = D.text(
            "span",
            `${item.name}${item.deadline_label ? ` (${item.deadline_label})` : ""}`,
            "desk-milestone-pill-name",
          );
          const stateBadge = D.text("span", statusLabels[item.status] || item.status, `milestone-badge is-${item.status}`);
          pill.append(txt, stateBadge);
          entry.compactMilestoneStrip.append(pill);
        }
      } else {
        entry.compactMilestoneRow.hidden = true;
      }
    }

    // 2. Full milestone list inside the expandable hero drawer (preserving focused remove buttons).
    entry.milestoneCountsEl.textContent = isSaving
      ? "Saving…"
      : ev.target_count === 0
        ? "No targets"
        : `${ev.owned_count} owned · ${ev.missing_count} missing · ${ev.unavailable_count} unavail`;

    const list = entry.milestoneList;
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
        li = D.text("li", "", "milestone-item");
        li.dataset.itemId = String(item.item_id);
        const iconSlot = D.text("div", "", "milestone-icon-slot");
        const main = D.text("div", "", "milestone-main");
        const top = D.text("div", "", "milestone-top");
        const nameEl = D.text("strong", item.name, "milestone-name");
        const badgeEl = D.text("span", "", "milestone-badge");
        const staleEl = D.text("span", "Stale", "milestone-stale");
        staleEl.hidden = true;
        top.append(nameEl, badgeEl, staleEl);
        const metaEl = D.text("span", "", "milestone-meta");
        const savingEl = D.text("span", "", "milestone-saving");
        main.append(top, metaEl, savingEl);

        const removeBtn = D.text("button", "×", "milestone-remove");
        removeBtn.type = "button";
        removeBtn.addEventListener("click", () => {
          const siblings = [...list.querySelectorAll(".milestone-remove")];
          const at = siblings.indexOf(removeBtn);
          const neighbour = siblings[at + 1] || siblings[at - 1] || entry.drawerSummary;
          const current = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
          const next = current.filter((t) => t.item_id !== item.item_id);
          commitCoreItems(slot, next);
          neighbour.focus();
        });

        li.append(iconSlot, main, removeBtn);
        li._refs = { iconSlot, nameEl, badgeEl, staleEl, metaEl, savingEl, removeBtn, iconAssetVer: -1 };
        entry.milestoneNodes.set(item.item_id, li);
      }

      const refs = li._refs;
      if (refs.iconAssetVer !== D.assets.version) {
        refs.iconAssetVer = D.assets.version;
        refs.iconSlot.replaceChildren(
          D.assets.buildItemIcon(item.item_id, item.name, {
            size: "sm",
            slotType: item.slot_type,
            decorative: true,
          }),
        );
      }
      const costLabel = item.cost != null ? ` · ${D.number(item.cost)} souls` : "";
      const tierLabel = item.item_tier != null ? `T${item.item_tier} · ` : "";
      const deadlineText = item.deadline_label ? `Target ${item.deadline_label}` : "No deadline (never late)";
      refs.nameEl.textContent = item.name;
      refs.badgeEl.textContent =
        item.status === "complete"
          ? "Owned"
          : item.status === "incomplete"
            ? "Incomplete"
            : item.status === "late"
              ? "Late"
              : "Inventory unavailable";
      refs.badgeEl.className = `milestone-badge is-${item.status}`;
      refs.staleEl.hidden = !item.stale;
      refs.metaEl.textContent = `${tierLabel}${deadlineText}${costLabel}`;
      refs.savingEl.textContent = item.saving_note || "";
      refs.removeBtn.setAttribute("aria-label", `Remove ${item.name} milestone from ${entry.heroName()}`);
      refs.removeBtn.disabled = deskOffline;
      li.classList.toggle("is-pending", Boolean(isSaving));

      const anchor = list.children[index];
      if (anchor !== li) list.insertBefore(li, anchor || null);
    });

    entry.milestoneEmptyEl.hidden = items.length > 0;
    if (entry.milestoneClearBtn) {
      entry.milestoneClearBtn.disabled = items.length === 0 || deskOffline;
    }
  }

  function commitCoreItems(slot, nextTargets) {
    const entry = heroRowMap.get(slot);
    if (!entry) return;
    if (deskOffline) {
      setEditorStatus("Local dashboard server is offline. Reconnect before saving milestone edits.", true);
      return;
    }

    desiredCoreItemsBySlot.set(slot, nextTargets);
    const seq = (coreSlotSeq.get(slot) || 0) + 1;
    coreSlotSeq.set(slot, seq);
    pendingCoreSlots.set(slot, seq);
    syncCoreMilestonesUI(slot, previewCoreEval(slot, nextTargets), true);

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
        const result = await D.postJson("/api/coaching", payload);
        if (activeScopeKey !== reqScopeKey) return;
        if (coreSlotSeq.get(slot) !== seq) return;
        pendingCoreSlots.delete(slot);
        if (typeof result.role_revision === "number") {
          lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
        }
        const teams = result.coaching?.teams_roster;
        const allMembers = teams
          ? [...(teams.team_a || []), ...(teams.team_b || [])]
          : result.coaching?.roster_roles || [];
        const updated = allMembers.find((m) => m.slot === slot);
        const serverCore = updated?.core_items;
        const confirmed = (serverCore?.items || nextTargets).map((it) => ({
          item_id: it.item_id,
          deadline_s: it.deadline_s ?? null,
        }));
        confirmedCoreItemsBySlot.set(slot, confirmed);
        desiredCoreItemsBySlot.set(slot, confirmed.map((t) => ({ ...t })));
        if (serverCore) entry.lastCoreEval = serverCore;
        syncCoreMilestonesUI(slot, serverCore || previewCoreEval(slot, confirmed), false);
        setEditorStatus("", false);
        if (result.coaching) renderPlaybook(result.coaching);
        D.windowSync.notifyStateChanged({
          session_id: result.session_id || reqSessionId,
          role_revision: result.role_revision,
        });
      } catch (err) {
        if (activeScopeKey !== reqScopeKey) return;
        if (coreSlotSeq.get(slot) !== seq) return;
        pendingCoreSlots.delete(slot);
        const fallback = confirmedCoreItemsBySlot.get(slot) || [];
        desiredCoreItemsBySlot.set(slot, fallback.map((t) => ({ ...t })));
        syncCoreMilestonesUI(slot, entry.lastCoreEval || previewCoreEval(slot, fallback), false);
        const errMsg = err.conflict
          ? `Edit conflict: ${err.message} Refreshed latest server state — please re-apply if still needed.`
          : `Could not save core-item milestone: ${err.message}`;
        setEditorStatus(errMsg, true);
        toast(errMsg);
        void refresh();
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

  function populateMilestoneChooser(entry) {
    const panel = entry.milestoneChooserBody;
    panel.replaceChildren();
    entry.milestoneSearch = null;
    entry.milestoneOptionButtons = [];
    entry.milestoneNoMatch = null;
    entry.milestoneStatus = null;
    entry.milestoneClearBtn = null;

    if (!itemCatalog.available) {
      panel.append(
        D.text(
          "p",
          itemCatalog.reason || "Item catalog unavailable — milestone choices are not fabricated.",
          "milestone-unavailable",
        ),
      );
      return;
    }

    const slot = entry.slot;
    const searchId = `desk-ms-search-${slot}`;
    const searchLabel = D.text("label", `Search shop upgrades for ${entry.heroName()}`, "visually-hidden");
    searchLabel.setAttribute("for", searchId);
    const search = document.createElement("input");
    search.type = "search";
    search.id = searchId;
    search.className = "milestone-search";
    search.placeholder = "Search verified shop upgrades";
    search.autocomplete = "off";

    const deadlineId = `desk-ms-deadline-${slot}`;
    const deadlineLabel = D.text("label", `Optional target time (mm:ss) for ${entry.heroName()}`, "visually-hidden");
    deadlineLabel.setAttribute("for", deadlineId);
    const deadlineInput = document.createElement("input");
    deadlineInput.type = "text";
    deadlineInput.id = deadlineId;
    deadlineInput.className = "milestone-deadline";
    deadlineInput.inputMode = "numeric";
    deadlineInput.placeholder = "Target mm:ss (optional)";

    const controlsRow = D.text("div", "", "milestone-controls");
    controlsRow.append(searchLabel, search, deadlineLabel, deadlineInput);

    const statusEl = D.text("p", "", "visually-hidden");
    statusEl.setAttribute("role", "status");
    statusEl.setAttribute("aria-live", "polite");

    const optionsList = D.text("div", "", "milestone-options");
    const optionEntries = [];
    for (const item of itemCatalog.items) {
      const tierTxt = item.item_tier != null ? `T${item.item_tier}` : "Upgrade";
      const costTxt = item.cost != null ? `${D.number(item.cost)} souls` : "Price N/A";
      const slotTxt = item.slot_type ? ` · ${item.slot_type}` : "";
      const btn = D.text("button", "", "milestone-option-btn desk-ms-option-btn");
      btn.type = "button";
      btn.append(
        D.assets.buildItemIcon(item.id, item.name, {
          size: "xs",
          slotType: item.slot_type,
          decorative: true,
        }),
      );
      const copy = D.text("span", "", "desk-ms-option-copy");
      copy.append(D.text("span", item.name, "milestone-option-name"));
      copy.append(D.text("small", `${tierTxt}${slotTxt} · ${costTxt}`, "milestone-option-meta"));
      btn.append(copy);
      btn.addEventListener("click", () => {
        const parsed = D.parseDeadlineMmSs(deadlineInput.value);
        if (!parsed.ok) {
          setEditorStatus(parsed.error, true);
          deadlineInput.focus();
          return;
        }
        const current = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
        if (current.length >= 12 && !current.some((t) => t.item_id === item.id)) {
          setEditorStatus("At most 12 core-item milestones are allowed per hero.", true);
          return;
        }
        const without = current.filter((t) => t.item_id !== item.id);
        const next = [...without, { item_id: item.id, deadline_s: parsed.value }];
        commitCoreItems(slot, next);
      });
      optionsList.append(btn);
      optionEntries.push({
        btn,
        haystack: `${item.name} ${item.slot_type || ""} tier ${item.item_tier || ""}`.toLowerCase(),
      });
    }

    const noMatch = D.text("p", "No verified shop upgrades match that search.", "role-no-match");
    noMatch.hidden = true;

    const clearBtn = D.text("button", "Clear milestones", "btn-link role-clear");
    clearBtn.type = "button";
    const currentItems = desiredCoreItemsBySlot.get(slot) ?? confirmedCoreItemsBySlot.get(slot) ?? [];
    clearBtn.disabled = currentItems.length === 0 || deskOffline;
    clearBtn.addEventListener("click", () => commitCoreItems(slot, []));

    search.addEventListener("input", () => filterMilestoneOptions(entry));

    entry.milestoneSearch = search;
    entry.milestoneOptionButtons = optionEntries;
    entry.milestoneNoMatch = noMatch;
    entry.milestoneStatus = statusEl;
    entry.milestoneClearBtn = clearBtn;
    panel.append(controlsRow, statusEl, optionsList, noMatch, clearBtn);
  }

  function syncHeroInventoryUI(entry, member, coaching) {
    entry.lastMember = member;
    entry.lastCoaching = coaching;
    const summary = D.resolveInventorySummary(member, coaching);

    // Compact unspent souls pill
    if (summary.unspentKnown) {
      entry.unspentEl.textContent = `Unspent ${D.number(summary.unspentSouls)}`;
      entry.unspentEl.title = `Unspent souls: ${D.number(summary.unspentSouls)} (saving is not an owned item)`;
      entry.unspentEl.className = "desk-unspent-pill is-unspent";
    } else {
      entry.unspentEl.textContent = "Unspent N/A";
      entry.unspentEl.title = "Verified unspent souls unavailable";
      entry.unspentEl.className = "desk-unspent-pill is-unavailable";
    }

    entry.invStaleTag.hidden = !(summary.isStale || deskOffline);
    entry.invStaleTag.textContent = deskOffline ? "Offline · stale" : "Historical";

    const invSig = JSON.stringify({
      available: summary.available,
      availability: summary.availability,
      ids: summary.ownedIds,
      value: summary.ownedValue,
      tiers: summary.tierCountsText,
      catAvailable: itemCatalog.available,
      catSize: itemCatalog.byId.size,
      assetVer: D.assets.version,
    });
    if (invSig === entry.renderedInvSig) return;
    entry.renderedInvSig = invSig;

    entry.ownedStripEl.replaceChildren();
    entry.invDetailList.replaceChildren();

    if (summary.available && Array.isArray(summary.ownedIds) && summary.ownedIds.length > 0) {
      const stripFrag = document.createDocumentFragment();
      const detailFrag = document.createDocumentFragment();
      for (const itemId of summary.ownedIds) {
        const cat = itemCatalog.byId.get(itemId);
        const name = cat ? cat.name : `Unknown item #${itemId}`;
        const metaParts = [];
        if (cat?.item_tier != null) metaParts.push(`T${cat.item_tier}`);
        if (cat?.slot_type) metaParts.push(cat.slot_type);
        if (cat?.cost != null) metaParts.push(`${D.number(cat.cost)} souls`);
        const metaStr = cat ? metaParts.join(" · ") : "Catalog ID unverified";

        // Compact icon tile in the always-visible observed inventory row
        const tile = D.text("span", "", "desk-owned-item-tile" + (cat ? "" : " is-unknown-tile"));
        tile.tabIndex = 0;
        tile.setAttribute("role", "img");
        tile.setAttribute("aria-label", `${name} (${metaStr})`);
        tile.title = `${name} — ${metaStr}`;
        tile.append(
          D.assets.buildItemIcon(itemId, name, {
            size: "sm",
            slotType: cat?.slot_type,
            unknown: !cat,
            decorative: true,
          }),
        );
        if (cat?.item_tier != null) {
          tile.append(D.text("span", `T${cat.item_tier}`, "desk-item-tier-tag"));
        } else if (!cat) {
          tile.append(D.text("span", `Unknown #${itemId}`, "desk-unknown-item-label"));
        }
        stripFrag.append(tile);

        // Accessible detailed chip inside the expandable drawer
        const li = D.text("li", "", "inventory-item-chip desk-inv-detail-chip");
        li.append(
          D.assets.buildItemIcon(itemId, name, {
            size: "xs",
            slotType: cat?.slot_type,
            unknown: !cat,
            decorative: true,
          }),
        );
        const textWrap = D.text("span", "", "desk-inv-detail-text");
        textWrap.append(D.text("span", name, "inventory-item-name" + (cat ? "" : " is-unknown")));
        textWrap.append(D.text("small", metaStr, "inventory-item-meta"));
        li.append(textWrap);
        detailFrag.append(li);
      }
      entry.ownedStripEl.append(stripFrag);
      entry.invDetailList.append(detailFrag);
      entry.invDetailList.hidden = false;
      entry.invDetailEmpty.hidden = true;
      const valTxt = summary.ownedValue != null ? ` · ${D.number(summary.ownedValue)} nominal` : "";
      const tierTxt = summary.tierCountsText ? ` · ${summary.tierCountsText}` : "";
      entry.invMetaLine.textContent = `Owned (${D.number(summary.ownedCount)} unordered${valTxt}${tierTxt})`;
    } else if (summary.available) {
      entry.ownedStripEl.append(D.text("span", "0 owned items (verified empty)", "desk-inv-state-note is-empty"));
      entry.invDetailList.hidden = true;
      entry.invDetailEmpty.hidden = false;
      entry.invDetailEmpty.textContent = "Verified empty inventory (0 items owned). Numbered slot positions unavailable.";
      entry.invMetaLine.textContent = "Owned (0 verified empty · unordered)";
    } else {
      const reasonShort =
        summary.availability === "stale_disconnected"
          ? "Inventory unavailable (DC stale — not zero)"
          : summary.availability === "raw_unverified"
            ? "Inventory unavailable (raw unverified — not zero)"
            : "Inventory unavailable (not zero)";
      entry.ownedStripEl.append(D.text("span", reasonShort, "desk-inv-state-note is-unavailable"));
      entry.invDetailList.hidden = true;
      entry.invDetailEmpty.hidden = false;
      entry.invDetailEmpty.textContent =
        "Owned item list unavailable (missing, raw_unverified, or disconnected); never displayed as zero or empty.";
      entry.invMetaLine.textContent = "Observed inventory";
    }
  }

  function createHeroCard(member, availableRoles, coaching) {
    const slot = member.slot;
    const card = D.text("article", "", "desk-hero-card");
    card.dataset.slot = String(slot);
    card.dataset.heroId = String(member.hero_id);
    card.setAttribute("role", "listitem");

    // Top identity & combat row
    const topRow = D.text("div", "", "desk-hero-top");
    const portraitSlot = D.text("div", "", "desk-hero-portrait-slot");
    portraitSlot.append(D.assets.buildHeroPortrait(member.hero_id, member.hero, { size: "md" }));

    const idBlock = D.text("div", "", "desk-hero-identity");
    const nameLine = D.text("div", "", "desk-hero-name-line");
    const heroEl = D.text("strong", member.hero, "desk-hero-name");
    const lifeEl = D.text("span", "Life telemetry N/A", "hero-life-tag is-unknown");
    const roleStateEl = D.text("span", "Unassigned", "role-state-tag is-unassigned");
    nameLine.append(heroEl, lifeEl, roleStateEl);

    const statsLine = D.text("div", "", "desk-hero-stats-line");
    const soulsEl = D.text("span", `${D.number(member.souls)} souls`, "desk-hero-souls");
    const kdaEl = D.text("span", `KDA ${member.kills}/${member.deaths}/${member.assists}`, "desk-hero-kda");
    const unspentEl = D.text("span", "Unspent N/A", "desk-unspent-pill is-unavailable");
    statsLine.append(soulsEl, kdaEl, unspentEl);

    idBlock.append(nameLine, statsLine);
    topRow.append(portraitSlot, idBlock);
    card.append(topRow);

    // Always-visible compact observed inventory row
    const ownedRow = D.text("div", "", "desk-owned-row");
    const ownedHead = D.text("div", "", "desk-owned-head");
    const invMetaLine = D.text("span", "Observed inventory", "desk-owned-label");
    const invStaleTag = D.text("span", "Historical", "inventory-stale-tag");
    invStaleTag.hidden = true;
    ownedHead.append(invMetaLine, invStaleTag);
    const ownedStripEl = D.text("div", "", "desk-owned-strip");
    ownedStripEl.setAttribute("aria-label", `Observed owned items for ${member.hero}`);
    ownedRow.append(ownedHead, ownedStripEl);
    card.append(ownedRow);

    // Compact planned core-item milestones row (distinct dashed styling from observed items)
    const compactMilestoneRow = D.text("div", "", "desk-planned-row");
    compactMilestoneRow.hidden = true;
    compactMilestoneRow.append(D.text("span", "Planned targets", "desk-planned-label"));
    const compactMilestoneStrip = D.text("div", "", "desk-planned-strip");
    compactMilestoneRow.append(compactMilestoneStrip);
    card.append(compactMilestoneRow);

    // Compact role pills (hidden when no tags assigned so the 6-hero overview stays scannable on 1920x1080)
    const footerRow = D.text("div", "", "desk-hero-footer");
    footerRow.hidden = true;
    const chipList = D.text("ul", "", "role-chip-list desk-chip-list");
    chipList.setAttribute("aria-label", `Selected roles for ${member.hero}`);
    const roleEmptyEl = D.text("span", "No roles tagged", "desk-role-empty");
    roleEmptyEl.hidden = true;
    footerRow.append(chipList, roleEmptyEl);
    card.append(footerRow);

    // Deliberate expandable drawer for role editing, core-item milestone setup, and itemized inventory details
    const drawer = D.text("details", "", "desk-hero-drawer");
    const drawerSummary = D.text("summary", "Edit roles, milestones & item details", "desk-hero-drawer-summary");
    const drawerBody = D.text("div", "", "desk-hero-drawer-body");

    // 1) Itemized observed inventory details
    const invDetailBlock = D.text("div", "", "desk-drawer-block");
    invDetailBlock.append(D.text("h4", "Observed owned items (unordered · positions unavailable)"));
    const invDetailList = D.text("ul", "", "inventory-item-list");
    invDetailList.hidden = true;
    const invDetailEmpty = D.text("p", "", "inventory-empty-msg");
    invDetailBlock.append(invDetailList, invDetailEmpty);

    // 2) Role tag chooser
    const roleBlock = D.text("div", "", "desk-drawer-block");
    roleBlock.append(D.text("h4", "Coach role tags (non-exclusive)"));
    const roleSearchId = `desk-role-search-${slot}`;
    const roleSearchLabel = D.text("label", `Search roles for ${member.hero}`, "visually-hidden");
    roleSearchLabel.setAttribute("for", roleSearchId);
    const roleSearch = document.createElement("input");
    roleSearch.type = "search";
    roleSearch.id = roleSearchId;
    roleSearch.className = "role-search";
    roleSearch.placeholder = "Search 14 role tags (e.g. peel, initiator)";
    roleSearch.autocomplete = "off";

    const roleResultStatus = D.text("p", "", "visually-hidden");
    roleResultStatus.setAttribute("role", "status");
    roleResultStatus.setAttribute("aria-live", "polite");

    const fieldset = document.createElement("fieldset");
    fieldset.className = "role-options";
    fieldset.append(D.text("legend", `Role tags for ${member.hero}`, "visually-hidden"));
    const roleBoxes = new Map();
    const roleSearchText = new Map();
    for (const roleDef of availableRoles) {
      const option = D.text("label", "", "role-option");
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
      const copy = D.text("span", "", "role-option-copy");
      copy.append(D.text("span", roleDef.label, "role-option-label"));
      if (roleDef.description) copy.append(D.text("small", roleDef.description, "role-option-desc"));
      option.append(box, copy);
      fieldset.append(option);
      roleBoxes.set(roleDef.id, box);
      roleSearchText.set(
        roleDef.id,
        `${roleDef.label} ${roleDef.id.replaceAll("_", " ")} ${roleDef.description || ""}`.toLowerCase(),
      );
    }
    const roleNoMatch = D.text("p", "No roles match that search.", "role-no-match");
    roleNoMatch.hidden = true;
    const roleClearBtn = D.text("button", "Clear all roles", "btn-link role-clear");
    roleClearBtn.type = "button";
    roleClearBtn.addEventListener("click", () => commitRoles(slot, []));
    roleBlock.append(roleSearchLabel, roleSearch, roleResultStatus, fieldset, roleNoMatch, roleClearBtn);

    // 3) Core-item milestones editor
    const msBlock = D.text("div", "", "desk-drawer-block");
    const msHead = D.text("div", "", "core-items-head");
    msHead.append(D.text("h4", "Planned core-item milestones (distinct from owned items)"));
    const milestoneCountsEl = D.text("span", "No targets", "milestone-counts");
    msHead.append(milestoneCountsEl);
    const milestoneList = D.text("ul", "", "milestone-list");
    milestoneList.setAttribute("aria-label", `Core-item milestones for ${member.hero}`);
    const milestoneEmptyEl = D.text(
      "p",
      "No core-item targets set. Blank deadline = incomplete (never late); saving unspent souls ≠ owned.",
      "milestone-empty",
    );
    const milestoneChooserBody = D.text("div", "", "milestone-chooser-panel");
    msBlock.append(msHead, milestoneList, milestoneEmptyEl, milestoneChooserBody);

    drawerBody.append(invDetailBlock, roleBlock, msBlock);
    drawer.append(drawerSummary, drawerBody);
    card.append(drawer);

    const entry = {
      slot,
      heroId: member.hero_id,
      card,
      portraitSlot,
      portraitAssetVer: D.assets.version,
      heroEl,
      lifeEl,
      roleStateEl,
      soulsEl,
      kdaEl,
      unspentEl,
      invMetaLine,
      invStaleTag,
      ownedStripEl,
      invDetailList,
      invDetailEmpty,
      renderedInvSig: "",
      compactMilestoneRow,
      compactMilestoneStrip,
      renderedCompactMilestonesSig: "",
      footerRow,
      chipList,
      chips: new Map(),
      roleEmptyEl,
      drawer,
      drawerSummary,
      roleSearch,
      roleResultStatus,
      roleBoxes,
      roleSearchText,
      roleNoMatch,
      roleClearBtn,
      milestoneCountsEl,
      milestoneList,
      milestoneNodes: new Map(),
      milestoneEmptyEl,
      milestoneChooserBody,
      lastMember: member,
      lastCoaching: coaching,
      lastCoreEval: member.core_items || null,
      heroName: () => heroEl.textContent,
    };

    populateMilestoneChooser(entry);
    roleSearch.addEventListener("input", () => filterRoleOptions(entry));
    drawer.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && drawer.open) {
        event.stopPropagation();
        if (event.target === roleSearch && roleSearch.value) {
          roleSearch.value = "";
          filterRoleOptions(entry);
        } else if (event.target === entry.milestoneSearch && entry.milestoneSearch.value) {
          entry.milestoneSearch.value = "";
          filterMilestoneOptions(entry);
        } else {
          drawer.open = false;
          drawerSummary.focus();
        }
      }
    });

    return entry;
  }

  function renderBothTeams(state) {
    const coaching = state?.coaching || {};
    const teams = D.normalizeTeamsRoster(state, heroCatalog);
    const teamA = [...(teams.team_a || [])].sort((a, b) => a.slot - b.slot);
    const teamB = [...(teams.team_b || [])].sort((a, b) => a.slot - b.slot);
    const hasRoster = teamA.length > 0 || teamB.length > 0;

    $("desk-standby").hidden = hasRoster;
    $("desk-workspace").hidden = !hasRoster;

    if (!hasRoster) {
      const heading = $("desk-standby-heading");
      const copy = $("desk-standby-copy");
      if (deskOffline) {
        D.setText(heading, "Local dashboard server unavailable");
        D.setText(
          copy,
          "Cannot reach /api/state on the local server. Restart the local dashboard server; this window will reconnect automatically.",
        );
      } else if (state?.match_id) {
        D.setText(heading, `Match ${state.match_id} — waiting for complete 12-player telemetry`);
        D.setText(
          copy,
          state.message || "Connected to the shared server session. Both team rosters will populate once all 12 players report.",
        );
      } else {
        D.setText(heading, "Coaching desk ready — waiting for match session");
        D.setText(
          copy,
          "This window shares the local server's active match session with the main dashboard. Connect a live match or start a recorded demonstration on the main dashboard; both teams' heroes, items, readiness, and playbook calls will appear here automatically.",
        );
      }
      return;
    }

    // Update team totals
    const updateTeamTotals = (roster, prefix) => {
      const sum = (field) => roster.reduce((acc, m) => acc + (Number(m[field]) || 0), 0);
      D.setText($(`${prefix}-souls`), roster.length ? D.number(sum("souls")) : "—");
      D.setText(
        $(`${prefix}-combat`),
        roster.length
          ? `Cumulative K ${sum("kills")} · D ${sum("deaths")} · A ${sum("assists")}`
          : "Kills — · Deaths — · Assists —",
      );
    };
    updateTeamTotals(teamA, "desk-team-a");
    updateTeamTotals(teamB, "desk-team-b");

    const available = coaching.available_roles || [];
    roleLabelById.clear();
    for (const def of available) roleLabelById.set(def.id, def.label);

    const newScopeKey = `${state.session_id || ""}:${state.match_id ?? ""}:${state.mode ?? ""}`;
    if (newScopeKey !== activeScopeKey) {
      activeSessionId = state.session_id || null;
      activeMatchId = state.match_id ?? null;
      activeMode = state.mode ?? null;
      activeScopeKey = newScopeKey;
      resetEditorState();
    }

    const structureKey =
      `${newScopeKey}|` +
      `A:${teamA.map((m) => `${m.slot}:${m.hero_id}`).join(",")}|` +
      `B:${teamB.map((m) => `${m.slot}:${m.hero_id}`).join(",")}|` +
      `R:${available.map((r) => r.id).join(",")}`;

    if (structureKey !== renderedTeamsKey) {
      const rootA = $("desk-team-a-roster");
      const rootB = $("desk-team-b-roster");
      rootA.replaceChildren();
      rootB.replaceChildren();
      heroRowMap.clear();

      for (const member of teamA) {
        const entry = createHeroCard(member, available, coaching);
        heroRowMap.set(member.slot, entry);
        rootA.append(entry.card);
      }
      for (const member of teamB) {
        const entry = createHeroCard(member, available, coaching);
        heroRowMap.set(member.slot, entry);
        rootB.append(entry.card);
      }
      renderedTeamsKey = structureKey;
    }

    const revisionNum = typeof state.role_revision === "number" ? state.role_revision : 0;
    const canApplyServerRoles = revisionNum >= lastServerRoleRevision;
    if (canApplyServerRoles) {
      lastServerRoleRevision = revisionNum;
    }

    for (const member of [...teamA, ...teamB]) {
      const entry = heroRowMap.get(member.slot);
      if (!entry) continue;

      entry.heroEl.textContent = member.hero;
      if (entry.portraitAssetVer !== D.assets.version) {
        entry.portraitAssetVer = D.assets.version;
        entry.portraitSlot.replaceChildren(D.assets.buildHeroPortrait(member.hero_id, member.hero, { size: "md" }));
      }
      const life = D.formatLifeBadge(member);
      entry.lifeEl.textContent = life.text;
      entry.lifeEl.className = life.className;
      entry.card.classList.toggle("is-dead-hero", life.isDead);

      const sharePct = member.soul_share != null ? ` (${(member.soul_share * 100).toFixed(1)}%)` : "";
      const growthTxt =
        member.soul_growth_per_min != null ? ` · ${D.signedNumber(Math.round(member.soul_growth_per_min))}/m` : "";
      entry.soulsEl.textContent = `${D.number(member.souls)} souls${sharePct}${growthTxt}`;
      entry.kdaEl.textContent = `KDA ${member.kills}/${member.deaths}/${member.assists}`;

      syncHeroInventoryUI(entry, member, coaching);

      if (!pendingSlots.has(member.slot) && canApplyServerRoles) {
        const serverRoles = [...(member.roles || [])];
        confirmedRolesBySlot.set(member.slot, serverRoles);
        desiredRolesBySlot.set(member.slot, [...serverRoles]);
        syncSlotRolesUI(member.slot, serverRoles, false);
      } else if (pendingSlots.has(member.slot)) {
        syncSlotRolesUI(member.slot, desiredRolesBySlot.get(member.slot) ?? [], true);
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
        desiredCoreItemsBySlot.set(member.slot, serverTargets.map((t) => ({ ...t })));
        syncCoreMilestonesUI(member.slot, member.core_items, false);
      } else if (pendingCoreSlots.has(member.slot)) {
        const pendingTargets = desiredCoreItemsBySlot.get(member.slot) ?? [];
        syncCoreMilestonesUI(member.slot, previewCoreEval(member.slot, pendingTargets), true);
      }
    }
  }

  function renderMapOpportunitiesPanel(state) {
    D.renderMapOpportunities($("desk-map-opportunities"), state?.map_opportunities || null, {
      offline: deskOffline,
      onSelectPlay: (playId) => D.highlightPlaybookCard(playId, $("desk-playbook-cards")),
    });
  }

  function render(state) {
    latestState = state;
    applyTeamDisplay(state.team_display || state.coaching?.team_display);
    renderSessionHeader(state);
    if (state.coaching?.item_catalog?.available && !itemCatalog.available && !itemCatalogFetchInFlight) {
      void fetchItemCatalog();
    }
    renderBothTeams(state);
    renderPlaybook(state.coaching);
    renderMapOpportunitiesPanel(state);
    D.renderStructureHealth($("desk-structure-health"), state, { offline: deskOffline });
  }

  async function refresh() {
    if (refreshInFlight) {
      refreshQueued = true;
      return;
    }
    refreshInFlight = true;
    const seq = ++refreshSeq;
    try {
      const response = await fetch("/api/state", { cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const state = await response.json();
      if (seq < lastAppliedSeq) return;
      lastAppliedSeq = seq;
      const wasOffline = deskOffline;
      deskOffline = false;
      if (wasOffline) {
        setEditorStatus("", false);
      }
      render(state);
    } catch {
      if (seq < lastAppliedSeq) return;
      lastAppliedSeq = seq;
      deskOffline = true;
      renderSessionHeader(latestState);
      if (latestState) {
        renderPlaybook(latestState.coaching);
        renderMapOpportunitiesPanel(latestState);
        D.renderStructureHealth($("desk-structure-health"), latestState, { offline: true });
        for (const entry of heroRowMap.values()) {
          if (entry.lastMember) syncHeroInventoryUI(entry, entry.lastMember, entry.lastCoaching);
        }
      } else {
        renderBothTeams(null);
        renderMapOpportunitiesPanel(null);
        D.renderStructureHealth($("desk-structure-health"), null, { offline: true });
      }
    } finally {
      refreshInFlight = false;
      if (refreshQueued) {
        refreshQueued = false;
        void refresh();
      }
    }
  }

  async function fetchItemCatalog() {
    if (itemCatalogFetchInFlight) return;
    itemCatalogFetchInFlight = true;
    try {
      const r = await fetch("/api/item-catalog", { cache: "no-store" });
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
      for (const entry of heroRowMap.values()) {
        populateMilestoneChooser(entry);
        if (entry.lastMember) syncHeroInventoryUI(entry, entry.lastMember, entry.lastCoaching);
      }
    } catch {
      // Keep unavailable status intact.
    } finally {
      itemCatalogFetchInFlight = false;
    }
  }

  // Focus team selector (serialized with expected_revision & session scope so two windows never stomp each other).
  $("desk-focus-side")?.addEventListener("change", (event) => {
    const nextFocus = event.target.value;
    if (deskOffline) {
      setEditorStatus("Local dashboard server is offline. Reconnect before changing focus team.", true);
      return;
    }
    const reqScopeKey = activeScopeKey;
    const reqSessionId = activeSessionId;
    const reqMatchId = activeMatchId;
    const reqMode = activeMode;
    focusWritePending = true;
    renderSessionHeader(latestState);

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
        const result = await D.postJson("/api/coaching", payload);
        if (activeScopeKey === reqScopeKey && typeof result.role_revision === "number") {
          lastServerRoleRevision = Math.max(lastServerRoleRevision, result.role_revision);
        }
        setEditorStatus("", false);
        D.windowSync.notifyStateChanged({
          session_id: result.session_id || reqSessionId,
          role_revision: result.role_revision,
        });
      } catch (err) {
        const msg = err.conflict
          ? `Focus change conflict: ${err.message} Refreshed latest server state.`
          : `Could not update focus team: ${err.message}`;
        setEditorStatus(msg, true);
        toast(msg);
      } finally {
        focusWritePending = false;
        void refresh();
      }
    });
  });

  // Upgrade portraits & item icons smoothly once local /api/asset-manifest resolves.
  D.assets.onChange(() => {
    for (const entry of heroRowMap.values()) {
      if (entry.portraitAssetVer !== D.assets.version) {
        entry.portraitAssetVer = D.assets.version;
        entry.portraitSlot.replaceChildren(
          D.assets.buildHeroPortrait(entry.heroId, entry.heroName(), { size: "md" }),
        );
      }
      if (entry.lastMember) syncHeroInventoryUI(entry, entry.lastMember, entry.lastCoaching);
      if (entry.lastCoreEval) syncCoreMilestonesUI(entry.slot, entry.lastCoreEval, pendingCoreSlots.has(entry.slot));
      populateMilestoneChooser(entry);
    }
  });

  // React immediately to sibling-window changes, focus/visibility return, and network restoration.
  D.windowSync.subscribe(() => {
    void refresh();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") void refresh();
  });
  window.addEventListener("focus", () => {
    void refresh();
  });
  window.addEventListener("online", () => {
    void refresh();
  });

  // Sticky topbar height measurement for anchor/scroll padding.
  const header = document.querySelector(".wiki-topbar");
  const updateHeaderHeight = () => {
    if (header) {
      document.documentElement.style.setProperty("--topbar-height", `${Math.ceil(header.getBoundingClientRect().height)}px`);
    }
  };
  updateHeaderHeight();
  if (header && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(updateHeaderHeight).observe(header);
  }
  window.addEventListener("resize", updateHeaderHeight);

  fetch("/api/catalog", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : {}))
    .then((data) => {
      heroCatalog = data || {};
    })
    .catch(() => {});

  void D.assets.load();
  void fetchItemCatalog();
  void refresh();
  setInterval(refresh, 1500);
})();
