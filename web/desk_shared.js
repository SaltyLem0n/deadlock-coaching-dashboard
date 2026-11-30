/* Shared helpers for ICT 336 Deadlock Dashboard (Monitor 1) & Coaching Desk (Monitor 2). */
(function initDeadlockDeskShared(globalScope) {
  "use strict";

  const COACHING_WINDOW_NAME = "deadlock_ict336_coaching_desk";
  const SYNC_CHANNEL_NAME = "deadlock-ict336-coaching-sync";

  const STATUS_NAMES = {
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

  const DEFAULT_TEAM_DISPLAY = {
    team_a: { side: "team_a", name: "Hidden King" },
    team_b: { side: "team_b", name: "The Archmother" },
  };

  const LABEL_ALIASES = {
    "hidden king": "team_a",
    "amber hand": "team_a",
    "the archmother": "team_b",
    "sapphire flame": "team_b",
  };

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

  const validNonNegNum = (val) => typeof val === "number" && Number.isFinite(val) && val >= 0;

  const formatRespawnSeconds = (seconds) =>
    Number.isInteger(seconds) ? `${seconds}s` : `${Number(seconds.toFixed(1))}s`;

  const setText = (node, value) => {
    if (node && node.textContent !== value) node.textContent = value;
  };

  const text = (tag, value, className) => {
    const node = document.createElement(tag);
    node.textContent = value;
    if (className) node.className = className;
    return node;
  };

  const shortSessionId = (sessionId) => {
    if (!sessionId || typeof sessionId !== "string") return "none";
    return sessionId.slice(0, 8);
  };

  const initialsForName = (name, fallback = "?") => {
    if (!name || typeof name !== "string") return fallback;
    const cleaned = name
      .replace(/^Unknown item\s*#?/i, "")
      .replace(/[^A-Za-z0-9&\s'-]/g, " ")
      .trim();
    if (!cleaned) return fallback;
    const words = cleaned.split(/\s+/).filter((w) => w && w !== "&" && w.toLowerCase() !== "the");
    if (words.length >= 2) {
      return (words[0][0] + words[1][0]).toUpperCase();
    }
    return cleaned.slice(0, 2).toUpperCase();
  };

  const sideFromLabel = (label) =>
    label == null ? null : LABEL_ALIASES[String(label).trim().toLowerCase()] || null;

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

  async function postJson(path, body = {}) {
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

  class AssetRegistry {
    constructor() {
      this.available = false;
      this.loaded = false;
      this.loading = false;
      this.version = 0;
      this.heroes = new Map();
      this.items = new Map();
      this.failedPaths = new Set();
      this.listeners = new Set();
    }

    onChange(listener) {
      if (typeof listener === "function") this.listeners.add(listener);
      return () => this.listeners.delete(listener);
    }

    _notify() {
      this.version += 1;
      for (const listener of this.listeners) {
        try {
          listener(this);
        } catch {
          // Keep other subscribers unaffected.
        }
      }
    }

    async load() {
      if (this.loading) return;
      this.loading = true;
      try {
        const res = await fetch("/api/asset-manifest", { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        this.heroes.clear();
        this.items.clear();
        for (const [id, entry] of Object.entries(data?.heroes || {})) {
          if (entry && typeof entry.asset_path === "string" && entry.asset_path.startsWith("/assets/")) {
            this.heroes.set(String(id), entry);
          }
        }
        for (const [id, entry] of Object.entries(data?.items || {})) {
          if (entry && typeof entry.asset_path === "string" && entry.asset_path.startsWith("/assets/")) {
            this.items.set(String(id), entry);
          }
        }
        this.available = Boolean(data?.available && (this.heroes.size > 0 || this.items.size > 0));
      } catch {
        this.available = false;
      } finally {
        this.loaded = true;
        this.loading = false;
        this._notify();
      }
    }

    heroAssetPath(heroId) {
      if (heroId == null) return null;
      const entry = this.heroes.get(String(heroId));
      const path = entry?.asset_path || null;
      if (!path || this.failedPaths.has(path)) return null;
      return path;
    }

    itemAssetPath(itemId) {
      if (itemId == null) return null;
      const entry = this.items.get(String(itemId));
      const path = entry?.asset_path || null;
      if (!path || this.failedPaths.has(path)) return null;
      return path;
    }

    markFailed(path) {
      if (path) this.failedPaths.add(path);
    }

    buildHeroPortrait(heroId, heroName, options = {}) {
      const size = options.size || "md";
      const dim = size === "sm" ? 28 : size === "lg" ? 48 : 40;
      const label = heroName || (heroId != null ? `Hero ${heroId}` : "Unknown hero");
      const wrap = document.createElement("span");
      wrap.className = `hero-portrait is-${size}`;
      wrap.dataset.heroId = heroId != null ? String(heroId) : "";

      const renderFallback = () => {
        wrap.replaceChildren();
        wrap.classList.add("is-fallback");
        const badge = text("span", initialsForName(label, "H"), "asset-fallback hero-fallback");
        badge.setAttribute("role", "img");
        badge.setAttribute("aria-label", `${label} portrait unavailable`);
        badge.title = `${label} (no cached portrait)`;
        wrap.append(badge);
      };

      const path = this.heroAssetPath(heroId);
      if (!path) {
        renderFallback();
        return wrap;
      }

      const img = document.createElement("img");
      img.src = path;
      img.width = dim;
      img.height = dim;
      img.alt = options.decorative ? "" : `${label} portrait`;
      img.title = label;
      img.decoding = "async";
      img.addEventListener(
        "error",
        () => {
          this.markFailed(path);
          renderFallback();
        },
        { once: true },
      );
      wrap.append(img);
      return wrap;
    }

    buildItemIcon(itemId, itemName, options = {}) {
      const size = options.size || "sm";
      const dim = size === "md" ? 34 : size === "xs" ? 22 : 28;
      const unknown = Boolean(options.unknown);
      const slotType = options.slotType ? String(options.slotType).toLowerCase() : "other";
      const label = itemName || (itemId != null ? `Unknown item #${itemId}` : "Item");
      const wrap = document.createElement("span");
      wrap.className = `item-icon-frame is-${size} is-slot-${slotType}${unknown ? " is-unknown-item" : ""}`;
      wrap.dataset.itemId = itemId != null ? String(itemId) : "";

      const renderFallback = () => {
        wrap.replaceChildren();
        wrap.classList.add("is-fallback");
        const code = unknown ? "?" : initialsForName(label, "#");
        const badge = text("span", code, "asset-fallback item-fallback");
        badge.setAttribute("role", "img");
        badge.setAttribute("aria-label", `${label} icon unavailable`);
        wrap.append(badge);
      };

      const path = unknown ? null : this.itemAssetPath(itemId);
      if (!path) {
        renderFallback();
        return wrap;
      }

      const img = document.createElement("img");
      img.src = path;
      img.width = dim;
      img.height = dim;
      img.alt = options.decorative ? "" : label;
      img.decoding = "async";
      img.addEventListener(
        "error",
        () => {
          this.markFailed(path);
          renderFallback();
        },
        { once: true },
      );
      wrap.append(img);
      return wrap;
    }
  }

  class TwoWindowCoordinator {
    constructor() {
      this.deskWindow = null;
      this.channel = null;
      this.listeners = new Set();
      if (typeof globalScope.BroadcastChannel === "function") {
        try {
          this.channel = new globalScope.BroadcastChannel(SYNC_CHANNEL_NAME);
          this.channel.addEventListener("message", (event) => {
            const payload = event?.data;
            if (!payload || typeof payload !== "object") return;
            for (const fn of this.listeners) {
              try {
                fn(payload);
              } catch {
                // Keep sibling handlers working.
              }
            }
          });
        } catch {
          this.channel = null;
        }
      }
    }

    openCoachingWindow(fallbackBanner) {
      let win = null;
      try {
        if (this.deskWindow && !this.deskWindow.closed) {
          this.deskWindow.focus();
          if (fallbackBanner) fallbackBanner.hidden = true;
          return { opened: true, reused: true, blocked: false };
        }
        win = globalScope.open(
          "/coaching",
          COACHING_WINDOW_NAME,
          "width=1680,height=980,resizable=yes,scrollbars=yes",
        );
      } catch {
        win = null;
      }
      if (win && !win.closed) {
        this.deskWindow = win;
        try {
          win.focus();
        } catch {
          // Focus may be restricted by browser settings.
        }
        if (fallbackBanner) fallbackBanner.hidden = true;
        return { opened: true, reused: false, blocked: false };
      }
      if (fallbackBanner) {
        fallbackBanner.hidden = false;
        const link = fallbackBanner.querySelector("a");
        if (link && typeof link.focus === "function") link.focus();
      }
      return { opened: false, reused: false, blocked: true };
    }

    notifyStateChanged(detail = {}) {
      if (!this.channel) return;
      try {
        this.channel.postMessage({
          type: "state_updated",
          at: Date.now(),
          ...detail,
        });
      } catch {
        // Channel may be closed during page unload.
      }
    }

    subscribe(listener) {
      if (typeof listener === "function") this.listeners.add(listener);
      return () => this.listeners.delete(listener);
    }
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
      ? typeof rawInv?.owned_item_count === "number"
        ? rawInv.owned_item_count
        : (ownedIds?.length ?? null)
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

  function formatLifeBadge(member) {
    const staleSuffix = member?.controller_stale ? " · DC stale" : "";
    if (member?.alive_status === "dead" || member?.alive === false) {
      return {
        text:
          (member.respawn_remaining_s != null
            ? `Dead · ${formatRespawnSeconds(Math.round(member.respawn_remaining_s))}`
            : "Dead") + staleSuffix,
        className: "hero-life-tag is-dead",
        isDead: true,
        isStale: Boolean(member.controller_stale),
      };
    }
    if (member?.alive_status === "alive" || member?.alive === true) {
      return {
        text: "Alive" + staleSuffix,
        className: member.controller_stale ? "hero-life-tag is-stale-ctrl" : "hero-life-tag is-alive",
        isDead: false,
        isStale: Boolean(member.controller_stale),
      };
    }
    return {
      text: member?.controller_stale ? "DC · Stale" : "Life telemetry N/A",
      className: member?.controller_stale ? "hero-life-tag is-stale-ctrl" : "hero-life-tag is-unknown",
      isDead: false,
      isStale: Boolean(member?.controller_stale),
    };
  }

  // Synthesize both teams' coaching rows if a fixture/payload omits `coaching.teams_roster`.
  function normalizeTeamsRoster(state, heroCatalog = {}) {
    const coaching = state?.coaching;
    const teamsRoster = coaching?.teams_roster;
    if (
      teamsRoster &&
      Array.isArray(teamsRoster.team_a) &&
      Array.isArray(teamsRoster.team_b) &&
      (teamsRoster.team_a.length > 0 || teamsRoster.team_b.length > 0)
    ) {
      return {
        team_a: teamsRoster.team_a,
        team_b: teamsRoster.team_b,
      };
    }
    const bySlot = new Map();
    for (const member of coaching?.roster_roles || []) {
      bySlot.set(member.slot, member);
    }
    const players = state?.snapshot?.players || [];
    const buildTeam = (teamNum, sideKey) => {
      const teamPlayers = players.filter((p) => p.team === teamNum);
      const totalSouls = teamPlayers.reduce((acc, p) => acc + (Number(p.souls) || 0), 0);
      return teamPlayers
        .slice()
        .sort((a, b) => a.slot - b.slot)
        .map((p, idx) => {
          const existing = bySlot.get(p.slot);
          if (existing) return { side: sideKey, ...existing };
          const rawAlive = p.alive;
          const alive = typeof rawAlive === "boolean" ? rawAlive : null;
          const aliveStatus = alive === true ? "alive" : alive === false ? "dead" : "unknown";
          const invRaw = p.inventory && typeof p.inventory === "object" ? p.inventory : null;
          const invAvailable = Boolean(invRaw?.available === true && Array.isArray(invRaw.owned_item_ids));
          const unspentKnown = validNonNegNum(p.unspent_souls) && !p.controller_stale;
          return {
            slot: p.slot,
            rank: idx + 1,
            side: sideKey,
            team: p.team,
            hero_id: p.hero_id,
            hero: heroCatalog[p.hero_id] || heroCatalog[String(p.hero_id)] || `Hero ${p.hero_id}`,
            souls: p.souls,
            soul_share: totalSouls > 0 ? p.souls / totalSouls : 0,
            soul_growth_per_min: null,
            kills: p.kills,
            deaths: p.deaths,
            assists: p.assists,
            alive,
            alive_status: aliveStatus,
            respawn_remaining_s: alive === false && validNonNegNum(p.respawn_remaining_s) ? p.respawn_remaining_s : null,
            controller_stale: Boolean(p.controller_stale),
            connected_state: p.connected_state ?? null,
            roles: [],
            role_labels: [],
            unassigned: true,
            inventory: {
              available: invAvailable && !p.controller_stale,
              availability: p.controller_stale
                ? "stale_disconnected"
                : invAvailable
                  ? "verified"
                  : invRaw?.availability || "unavailable",
              owned_item_ids: invAvailable && !p.controller_stale ? invRaw.owned_item_ids : null,
              owned_item_count: invAvailable && !p.controller_stale ? invRaw.owned_item_ids.length : null,
              owned_item_value: invRaw?.owned_item_value ?? null,
              tier_counts: invRaw?.tier_counts ?? null,
              slot_positions_available: Boolean(invRaw?.slot_positions_available === true),
              unspent_souls: unspentKnown ? p.unspent_souls : null,
              unspent_known: unspentKnown,
              stale: Boolean(coaching?.historical_only || state?.stale),
              historical_only: Boolean(coaching?.historical_only),
            },
            core_items: {
              inventory_status: invAvailable && !p.controller_stale ? "available" : "unavailable",
              owned_item_ids: invAvailable && !p.controller_stale ? invRaw.owned_item_ids : null,
              unspent_souls: unspentKnown ? p.unspent_souls : null,
              unspent_known: unspentKnown,
              stale: Boolean(coaching?.historical_only || state?.stale),
              target_count: 0,
              owned_count: 0,
              incomplete_count: 0,
              late_count: 0,
              missing_count: 0,
              unavailable_count: 0,
              items: [],
            },
          };
        });
    };
    return {
      team_a: buildTeam(2, "team_a"),
      team_b: buildTeam(3, "team_b"),
    };
  }

  function formatFreshnessSummary(state, offline) {
    if (offline) {
      return {
        modeLabel: "Offline",
        modeClass: "is-error",
        freshnessText: "Local server unreachable · displayed data is stale",
        phaseText: "Dashboard offline",
      };
    }
    if (!state || !state.mode) {
      return {
        modeLabel: "Standby",
        modeClass: "",
        freshnessText: "No active match session",
        phaseText: STATUS_NAMES[state?.status] || "Ready",
      };
    }
    const isHistorical = Boolean(state.coaching?.historical_only);
    if (state.mode === "recorded") {
      const pb = state.playback?.state;
      const modeLabel =
        pb === "paused"
          ? "Paused replay"
          : pb === "finished"
            ? "Recorded · finished"
            : pb === "stopped"
              ? "Recorded · stopped"
              : "Recorded";
      return {
        modeLabel,
        modeClass: pb === "paused" ? "is-waiting" : "is-recorded",
        freshnessText:
          pb === "paused"
            ? "Recorded playback paused — clock frozen (not live)"
            : "Completed recorded playback (not live)",
        phaseText: pb === "paused" ? "Paused" : STATUS_NAMES[state.status] || "Recorded playback",
      };
    }
    if (state.stale) {
      return {
        modeLabel: "Live · stale",
        modeClass: "is-waiting",
        freshnessText:
          state.received_age_seconds != null
            ? `Feed stale (${Math.floor(state.received_age_seconds)}s old · historical)`
            : "Feed stale (historical)",
        phaseText: "Stale telemetry",
      };
    }
    if (["error", "rate_limited", "stopped", "reconnecting", "ended"].includes(state.status)) {
      return {
        modeLabel: `Live · ${STATUS_NAMES[state.status] || state.status}`,
        modeClass: state.status === "error" ? "is-error" : "is-waiting",
        freshnessText: isHistorical
          ? `Historical snapshot (${state.received_age_seconds != null ? `${Math.floor(state.received_age_seconds)}s old` : state.status})`
          : state.message || "Collection paused",
        phaseText: STATUS_NAMES[state.status] || state.status,
      };
    }
    return {
      modeLabel: "Live",
      modeClass: "is-live",
      freshnessText:
        state.received_age_seconds != null
          ? `Received ${Math.floor(state.received_age_seconds)}s ago (spectator delayed)`
          : "Waiting for telemetry (spectator delayed)",
      phaseText: STATUS_NAMES[state.status] || "Live broadcast",
    };
  }

  const PLAY_SHORT_LABELS = {
    recover_economy: "Recover economy",
    trade_map_pressure: "Trade map pressure",
    fight_with_advantage: "Fight with an advantage",
  };

  function _poiBadgeClass(stateVal, offline) {
    if (offline || stateVal === "stale") return "poi-state-badge is-stale";
    if (stateVal === "observed_alive" || stateVal === "observed_available" || stateVal === "observed_spawning") {
      return "poi-state-badge is-observed";
    }
    if (stateVal === "confirmed_cleared") return "poi-state-badge is-cleared";
    if (stateVal === "expected_window") return "poi-state-badge is-estimated";
    if (stateVal === "unsupported") return "poi-state-badge is-unsupported";
    return "poi-state-badge is-unknown";
  }

  function _poiSourceTagText(sourceBasis, offline) {
    if (offline || sourceBasis === "stale_observed") return "Stale";
    if (sourceBasis === "observed_live") return "Live observed";
    if (sourceBasis === "schedule_estimate") return "Schedule est.";
    if (sourceBasis === "unsupported") return "Unsupported";
    return "Unconfirmed";
  }

  function _buildPoiIcon(poiId) {
    const code = poiId === "mid_boss" ? "MB" : poiId === "unstable_rifts" ? "UR" : "SS";
    const badge = text("span", code, `poi-icon is-${poiId}`);
    badge.setAttribute("aria-hidden", "true");
    return badge;
  }

  function highlightPlaybookCard(playId, playsContainer) {
    if (!playId || !playsContainer) return false;
    const cards = playsContainer.querySelectorAll(".play-card[data-play-id]");
    let matched = null;
    for (const card of cards) {
      const isTarget = card.dataset.playId === playId;
      card.classList.toggle("is-poi-highlighted", isTarget);
      if (isTarget) matched = card;
    }
    if (!matched) return false;
    if (matched._poiHighlightTimer) clearTimeout(matched._poiHighlightTimer);
    matched._poiHighlightTimer = setTimeout(() => {
      matched.classList.remove("is-poi-highlighted");
    }, 3600);
    if (typeof matched.scrollIntoView === "function") {
      matched.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
    if (!matched.hasAttribute("tabindex")) matched.setAttribute("tabindex", "-1");
    if (typeof matched.focus === "function") matched.focus({ preventScroll: true });
    return true;
  }

  function _defaultPoiItems() {
    return [
      {
        id: "mid_boss",
        name: "Mid Boss",
        location: "Mid Pit (Center)",
        state: "unknown",
        state_label: "Waiting",
        source_basis: "none",
        window_text: "Starts spawned at 0:00 · 7m / 6m / 5m respawn",
        freshness_label: "Waiting for match clock",
        coaching_cue: "Connect a match to monitor Mid Boss status alongside team readiness.",
        suggested_play_id: null,
        details: [],
        locations: [],
      },
      {
        id: "unstable_rifts",
        name: "Unstable Rifts",
        location: "Side-lane bridge (random)",
        state: "unknown",
        state_label: "Waiting",
        source_basis: "none",
        window_text: "First window 10:00–12:00 · then every 6:00–8:00",
        freshness_label: "Waiting for match clock",
        coaching_cue: "Connect a match to track Unstable Rift windows and bridge spawns.",
        suggested_play_id: null,
        details: [],
        locations: [],
      },
      {
        id: "sinners_sacrifice",
        name: "Sinner's Sacrifice",
        location: "11 map sites (15 machines)",
        state: "unknown",
        state_label: "Waiting",
        source_basis: "none",
        window_text: "First spawn 8:00 · 5:00 respawn after full site clear",
        freshness_label: "Waiting for match clock",
        coaching_cue: "Connect a match to monitor Sinner's Sacrifice economy routes.",
        suggested_play_id: null,
        details: [],
        locations: [],
      },
    ];
  }

  function _ensureMapOpportunitiesShell(container) {
    if (container._poiRefs) return container._poiRefs;
    container.replaceChildren();

    const header = text("div", "", "poi-panel-head");
    const titleWrap = text("div", "", "poi-panel-title-wrap");
    const titleEl = text("h3", "Map opportunities", "poi-panel-title");
    const freshnessEl = text("span", "Waiting for match clock", "poi-freshness-pill");
    titleWrap.append(titleEl, freshnessEl);
    header.append(titleWrap);

    const listEl = text("div", "", "poi-rows-list");
    listEl.setAttribute("role", "list");
    listEl.setAttribute("aria-label", "Mid Boss, Unstable Rifts, and Sinner's Sacrifice status");

    const rowMap = new Map();
    for (const seed of _defaultPoiItems()) {
      const row = text("article", "", "poi-row");
      row.setAttribute("role", "listitem");
      row.dataset.poiId = seed.id;

      const top = text("div", "", "poi-row-top");
      const nameGroup = text("div", "", "poi-name-group");
      nameGroup.append(_buildPoiIcon(seed.id));
      const nameEl = text("strong", seed.name, "poi-name");
      const basisEl = text("span", "Unconfirmed", "poi-basis-tag");
      nameGroup.append(nameEl, basisEl);
      const badgeEl = text("span", seed.state_label, "poi-state-badge is-unknown");
      top.append(nameGroup, badgeEl);

      const meta = text("div", "", "poi-row-meta");
      const locEl = text("span", seed.location, "poi-location");
      const winEl = text("span", seed.window_text, "poi-window");
      meta.append(locEl, winEl);

      const cueRow = text("div", "", "poi-cue-row");
      const cueEl = text("p", seed.coaching_cue, "poi-cue");
      const cueBtn = text("button", "Check play", "poi-play-link");
      cueBtn.type = "button";
      cueBtn.hidden = true;
      cueRow.append(cueEl, cueBtn);

      const detailsEl = text("details", "", "poi-row-details");
      const summaryEl = text("summary", "Locations & rules");
      const detailsBody = text("div", "", "poi-row-details-body");
      detailsEl.append(summaryEl, detailsBody);

      row.append(top, meta, cueRow, detailsEl);
      listEl.append(row);
      rowMap.set(seed.id, {
        row,
        nameEl,
        basisEl,
        badgeEl,
        locEl,
        winEl,
        cueEl,
        cueBtn,
        detailsEl,
        summaryEl,
        detailsBody,
        lastDetailsSig: "",
      });
    }

    const diagDetails = text("details", "", "poi-diagnostics");
    const diagSummary = text("summary", "POI feed & rule details");
    const diagBody = text("div", "", "poi-diagnostics-body");
    diagDetails.append(diagSummary, diagBody);

    container.append(header, listEl, diagDetails);

    const refs = {
      titleEl,
      freshnessEl,
      listEl,
      rowMap,
      diagDetails,
      diagBody,
      lastSessionId: null,
      lastDiagSig: "",
    };
    container._poiRefs = refs;
    return refs;
  }

  function renderMapOpportunities(container, mapOpportunities, options = {}) {
    if (!container) return;
    const refs = _ensureMapOpportunitiesShell(container);
    const offline = Boolean(options.offline);
    const onSelectPlay = typeof options.onSelectPlay === "function" ? options.onSelectPlay : null;
    const payload = mapOpportunities && typeof mapOpportunities === "object" ? mapOpportunities : null;

    const currentSession = payload?.session_id || null;
    if (refs.lastSessionId !== currentSession) {
      refs.lastSessionId = currentSession;
      // Close row location drawers when switching to a different match/session so old details never linger
      for (const entry of refs.rowMap.values()) {
        entry.detailsEl.open = false;
      }
    }

    const freshnessText = offline
      ? "Server offline · stale"
      : payload?.freshness_label || "Waiting for match clock";
    setText(refs.freshnessEl, freshnessText);
    refs.freshnessEl.className =
      "poi-freshness-pill" +
      (offline || payload?.stale
        ? " is-stale"
        : payload?.paused
          ? " is-paused"
          : payload?.freshness_status === "live_observed"
            ? " is-live"
            : payload?.mode === "recorded"
              ? " is-recorded"
              : "");

    container.classList.toggle("is-poi-stale", Boolean(offline || payload?.stale));
    container.classList.toggle("is-poi-paused", Boolean(!offline && payload?.paused));
    container.dataset.sessionId = currentSession || "";
    container.dataset.freshnessStatus = offline ? "offline" : payload?.freshness_status || "standby";

    const items = Array.isArray(payload?.items) && payload.items.length ? payload.items : _defaultPoiItems();
    for (const item of items) {
      const entry = refs.rowMap.get(item.id);
      if (!entry) continue;
      const effState = offline ? "stale" : item.state || "unknown";
      const effBadge = offline ? "Stale · offline" : item.state_label || "Unknown";
      const effBasis = _poiSourceTagText(item.source_basis, offline);

      entry.row.dataset.poiState = effState;
      entry.row.dataset.sourceBasis = offline ? "stale_observed" : item.source_basis || "unknown";
      setText(entry.nameEl, item.name || item.id);
      setText(entry.basisEl, effBasis);
      entry.basisEl.className = `poi-basis-tag is-${offline ? "stale" : item.source_basis || "unknown"}`;
      setText(entry.badgeEl, effBadge);
      entry.badgeEl.className = _poiBadgeClass(effState, offline);
      setText(entry.locEl, item.location || "Map location unknown");
      setText(entry.winEl, offline ? "Local server offline — timer frozen" : item.window_text || "—");
      setText(
        entry.cueEl,
        offline
          ? "Server offline — verify map objectives live in-game before calling a play."
          : item.coaching_cue || "",
      );

      const itemNonActionable = effState === "stale" || effState === "unknown" || effState === "unsupported";
      const playId = !offline && !payload?.stale && !payload?.paused && !itemNonActionable
        ? item.suggested_play_id
        : null;
      if (playId && onSelectPlay) {
        const playLabel = PLAY_SHORT_LABELS[playId] || playId;
        entry.cueBtn.hidden = false;
        setText(entry.cueBtn, `Highlight: ${playLabel}`);
        entry.cueBtn.setAttribute("aria-label", `Highlight ${playLabel} playbook card for ${item.name}`);
        entry.cueBtn.onclick = () => onSelectPlay(playId);
      } else {
        entry.cueBtn.hidden = true;
        entry.cueBtn.onclick = null;
      }

      const locs = Array.isArray(item.locations) ? item.locations : [];
      const details = Array.isArray(item.details) ? item.details : [];
      const summaryLabel =
        locs.length > 0
          ? `${locs.length} observed location${locs.length === 1 ? "" : "s"} & rules`
          : "Rule & verification notes";
      setText(entry.summaryEl, summaryLabel);

      const detailsSig = JSON.stringify({ locs, details });
      if (detailsSig !== entry.lastDetailsSig) {
        entry.lastDetailsSig = detailsSig;
        entry.detailsBody.replaceChildren();
        if (locs.length > 0) {
          const ul = text("ul", "", "poi-location-list");
          for (const loc of locs) {
            let line = loc.location || "Location";
            if (typeof loc.standing_machines === "number") {
              const siteKind = loc.multi_machine_site ? "multi-machine site" : "single-machine or hybrid site";
              line += ` — ${loc.standing_machines} machine${loc.standing_machines === 1 ? "" : "s"} (${siteKind})`;
              if (loc.damaged_any) line += " · damaged";
            } else if (loc.first_seen_clock) {
              line += ` — first seen at ${loc.first_seen_clock}`;
            }
            ul.append(text("li", line));
          }
          entry.detailsBody.append(ul);
        }
        for (const d of details) {
          entry.detailsBody.append(text("p", d, "poi-detail-note"));
        }
        if (locs.length === 0 && details.length === 0) {
          entry.detailsBody.append(text("p", "Waiting for match clock or live POI stream.", "poi-detail-note"));
        }
      }
    }

    const diagSig = JSON.stringify({
      rv: payload?.rules_version || null,
      st: payload?.supported_tables || null,
      sc: payload?.schema_checked || false,
      gen: payload?.stream_generation ?? 0,
      ev: payload?.events_received ?? 0,
      reason: payload?.stream_unavailable_reason || null,
      offline,
    });
    if (diagSig !== refs.lastDiagSig) {
      refs.lastDiagSig = diagSig;
      refs.diagBody.replaceChildren();
      const rulesVer = payload?.rules_version || "deadlock-poi-rules-2026-11-25";
      const tbls = payload?.supported_tables || {};
      const tblLine = payload?.schema_checked
        ? Object.entries(tbls)
            .map(([k, ok]) => `${k}: ${ok ? "supported" : "unsupported"}`)
            .join(" · ")
        : "Schema check pending (waiting for live connection)";
      refs.diagBody.append(
        text("p", `Rules version: ${rulesVer} · Stream gen ${payload?.stream_generation ?? 0} · ${payload?.events_received ?? 0} POI rows.`, "poi-detail-note"),
        text("p", `Tables: ${tblLine}`, "poi-detail-note"),
        text(
          "p",
          payload?.ml_excluded_note ||
            "Map opportunities provide conditional coaching context only and never enter ML models or alter win probabilities.",
          "poi-detail-note",
        ),
      );
      if (payload?.stream_unavailable_reason) {
        refs.diagBody.append(text("p", `Feed note: ${payload.stream_unavailable_reason}`, "poi-detail-note"));
      }
    }
  }

  function _structureFreshnessMeta(objectives, mode, offline) {
    if (offline) {
      return { text: "Offline · stale", cls: "poi-freshness-pill is-stale", stale: true, current: false };
    }
    if (mode === "recorded") {
      return { text: "Recorded · unavailable", cls: "poi-freshness-pill is-recorded", stale: false, current: false };
    }
    const obj = objectives && typeof objectives === "object" ? objectives : null;
    const avail = obj?.availability || "unavailable";
    const isObs = avail === "observed_standing_only" || avail === "live";
    const current = Boolean(isObs && (obj?.current_supported ?? obj?.aligned));
    if (current) {
      const lag = typeof obj?.lag_seconds === "number" ? ` · ${obj.lag_seconds.toFixed(1)}s lag` : "";
      return {
        text: `Live aligned (gen ${obj?.stream_generation ?? 0}${lag})`,
        cls: "poi-freshness-pill is-live",
        stale: false,
        current: true,
      };
    }
    if (isObs && Array.isArray(obj?.structures) && obj.structures.length > 0) {
      const st = obj?.alignment_status || "stale_retained";
      if (st === "paused_retained") {
        return { text: "Paused · retained HP", cls: "poi-freshness-pill is-paused", stale: true, current: false };
      }
      if (st === "quiet_retained") {
        return { text: "Quiet · retained HP (stale)", cls: "poi-freshness-pill is-stale", stale: true, current: false };
      }
      return { text: "Stale · retained HP", cls: "poi-freshness-pill is-stale", stale: true, current: false };
    }
    if (avail === "budget_stopped") {
      return { text: "Budget stopped", cls: "poi-freshness-pill is-stale", stale: true, current: false };
    }
    if (avail === "bootstrapping") {
      return { text: "Bootstrapping", cls: "poi-freshness-pill", stale: false, current: false };
    }
    return { text: "Waiting for objective feed", cls: "poi-freshness-pill", stale: false, current: false };
  }

  function _structureStatusBadge(struct, staleOrOffline) {
    const status = struct?.status || "unknown_vitals";
    if (staleOrOffline && status === "standing") {
      return { text: "Stale · retained", cls: "struct-state-badge is-stale" };
    }
    if (status === "standing") {
      if (struct?.under_attack_active || struct?.under_attack) {
        const drop = typeof struct?.recent_drop_pct === "number" ? ` −${struct.recent_drop_pct.toFixed(0)}%` : "";
        return { text: `Under attack${drop}`, cls: "struct-state-badge is-under-attack" };
      }
      if (typeof struct?.health_pct === "number" && struct.health_pct <= 40) {
        return { text: "Low HP", cls: "struct-state-badge is-low-hp" };
      }
      return { text: "Observed standing", cls: "struct-state-badge is-standing" };
    }
    if (status === "destroyed_confirmed") {
      return {
        text: struct?.corroborated_by_event ? "Destroyed (event)" : "Destroyed (observed)",
        cls: "struct-state-badge is-destroyed",
      };
    }
    if (status === "dead_at_join") {
      return { text: "Dead at join", cls: "struct-state-badge is-destroyed" };
    }
    if (status === "removed_unexplained") {
      return { text: "Removed (unverified)", cls: "struct-state-badge is-unknown" };
    }
    return { text: "Unknown vitals", cls: "struct-state-badge is-unknown" };
  }

  function _ensureStructureHealthShell(container) {
    if (container._structRefs) return container._structRefs;
    container.replaceChildren();

    const header = text("div", "", "poi-panel-head");
    const titleWrap = text("div", "", "poi-panel-title-wrap");
    const titleEl = text("h3", "Structure health & tower cues", "poi-panel-title");
    const freshnessEl = text("span", "Waiting for objective feed", "poi-freshness-pill");
    titleWrap.append(titleEl, freshnessEl);
    header.append(titleWrap);

    const cueBanner = text("div", "", "struct-cues-box");
    cueBanner.hidden = true;

    const noteEl = text(
      "p",
      "Per-structure HP from the existing objective stream. Individual Base Guardian statues are shown separately from paired lane losses; Shrines and Patron Stage 1 remain unavailable.",
      "struct-panel-note",
    );

    const sidesGrid = text("div", "", "struct-sides-grid");
    const sideRefs = {};
    for (const side of ["team_a", "team_b"]) {
      const col = text("article", "", `struct-side-card is-${side}`);
      const colHead = text("div", "", "struct-side-head");
      const colTitle = text("strong", DEFAULT_TEAM_DISPLAY[side].name, "struct-side-title");
      const colCount = text("span", "0 standing", "struct-side-count");
      colHead.append(colTitle, colCount);

      const listEl = text("div", "", "struct-rows-list");
      listEl.setAttribute("role", "list");

      const inferredNote = text("p", "", "struct-inferred-note");
      inferredNote.hidden = true;

      col.append(colHead, listEl, inferredNote);
      sidesGrid.append(col);
      sideRefs[side] = { col, colTitle, colCount, listEl, inferredNote };
    }

    const detailsEl = text("details", "", "poi-diagnostics");
    const detailsSummary = text("summary", "Structure health provenance & kill-event diagnostics");
    const detailsBody = text("div", "", "poi-diagnostics-body");
    detailsEl.append(detailsSummary, detailsBody);

    container.append(header, cueBanner, noteEl, sidesGrid, detailsEl);
    const refs = {
      titleEl,
      freshnessEl,
      cueBanner,
      noteEl,
      sidesGrid,
      sideRefs,
      detailsEl,
      detailsBody,
      lastSessionId: null,
      lastRenderSig: "",
    };
    container._structRefs = refs;
    return refs;
  }

  function renderStructureHealth(container, state, options = {}) {
    if (!container) return;
    const refs = _ensureStructureHealthShell(container);
    const offline = Boolean(options.offline);
    const objectives = state?.objectives && typeof state.objectives === "object" ? state.objectives : null;
    const coaching = state?.coaching && typeof state.coaching === "object" ? state.coaching : null;
    const towerCues = coaching?.tower_cues && typeof coaching.tower_cues === "object" ? coaching.tower_cues : null;
    const teamDisp = state?.team_display || coaching?.team_display || DEFAULT_TEAM_DISPLAY;
    const mode = state?.mode || null;
    const sessionId = state?.session_id || null;

    if (refs.lastSessionId !== sessionId) {
      refs.lastSessionId = sessionId;
      refs.detailsEl.open = false;
      refs.lastRenderSig = "";
    }

    const fresh = _structureFreshnessMeta(objectives, mode, offline);
    setText(refs.freshnessEl, fresh.text);
    refs.freshnessEl.className = fresh.cls;
    container.classList.toggle("is-poi-stale", fresh.stale);
    container.dataset.sessionId = sessionId || "";
    container.dataset.freshnessStatus = offline ? "offline" : objectives?.alignment_status || "standby";

    const nameA = teamDisp?.team_a?.name || DEFAULT_TEAM_DISPLAY.team_a.name;
    const nameB = teamDisp?.team_b?.name || DEFAULT_TEAM_DISPLAY.team_b.name;
    setText(refs.sideRefs.team_a.colTitle, nameA);
    setText(refs.sideRefs.team_b.colTitle, nameB);

    const renderSig = JSON.stringify({
      offline,
      mode,
      sessionId,
      fresh: fresh.text,
      nameA,
      nameB,
      gen: objectives?.stream_generation ?? 0,
      tick: objectives?.aligned_tick ?? null,
      reason: objectives?.alignment_reason || objectives?.unavailable_reason || null,
      structs: (objectives?.structures || []).map((s) => [
        s.structure_id,
        s.status,
        s.health,
        s.max_health,
        s.health_pct,
        s.under_attack_active,
        s.recent_drop_pct,
        s.api_lane,
        s.freshness,
      ]),
      cues: (towerCues?.active_conditions || []).map((c) => [
        c.cue_kind,
        c.priority,
        c.structure_id,
        c.health_pct,
        c.cooldown_suppressed,
        c.title,
      ]),
      cueSuppressed: towerCues?.suppressed_reason || null,
      trState: objectives?.tower_reconstruction?.verification_state || null,
      trView: objectives?.tower_reconstruction?.inferred_view || null,
      bkeAvail: objectives?.boss_events?.availability || null,
      bkeCount: objectives?.boss_events?.unique_events_count ?? 0,
    });
    if (renderSig === refs.lastRenderSig) return;
    refs.lastRenderSig = renderSig;

    // 1. Coach cues banner (strictly suppressed when stale, paused, offline, or recorded)
    refs.cueBanner.replaceChildren();
    const activeConds = !offline && fresh.current && towerCues?.active_allowed && Array.isArray(towerCues.active_conditions)
      ? towerCues.active_conditions
      : [];
    if (activeConds.length > 0) {
      refs.cueBanner.hidden = false;
      for (const cue of activeConds.slice(0, 4)) {
        const item = text("div", "", `struct-cue-item is-priority-${cue.priority || "medium"}`);
        const top = text("div", "", "struct-cue-top");
        const priText =
          cue.priority === "high"
            ? "Coach cue · High priority"
            : cue.priority === "low"
              ? "Coach cue · Lower priority"
              : "Coach cue · Opportunity";
        top.append(
          text("span", priText, `struct-cue-pill is-priority-${cue.priority || "medium"}`),
          text("strong", cue.title || "", "struct-cue-title"),
        );
        if (cue.cooldown_suppressed) {
          top.append(text("span", `Cooldown ${Math.ceil(cue.cooldown_remaining_s || 0)}s`, "struct-cue-cd"));
        }
        item.append(top, text("p", cue.message || "", "struct-cue-msg"));
        refs.cueBanner.append(item);
      }
    } else if (fresh.stale && Array.isArray(objectives?.structures) && objectives.structures.length > 0) {
      refs.cueBanner.hidden = false;
      refs.cueBanner.append(
        text(
          "p",
          offline
            ? "Server offline — retained structure HP shown below; active tower cues suppressed."
            : `${objectives?.alignment_reason || "Retained structure HP shown below."} Active tower cues are suppressed.`,
          "struct-cue-suppressed",
        ),
      );
    } else {
      refs.cueBanner.hidden = true;
    }

    // 2. Per-side structure rows
    const bySide = objectives?.structures_by_side || { team_a: [], team_b: [], unknown: [] };
    const tr = objectives?.tower_reconstruction || null;
    const trValid = Boolean(
      tr &&
        (tr.verification_state === "inferred_conditional" || tr.verification_state === "inferred_partial") &&
        tr.inferred_view,
    );

    for (const side of ["team_a", "team_b"]) {
      const sref = refs.sideRefs[side];
      const rows = Array.isArray(bySide[side]) ? bySide[side] : [];
      const standingCount = rows.filter((r) => r.status === "standing" && r.kind !== "t3").length;
      setText(
        sref.colCount,
        rows.length > 0 ? `${standingCount} standing` : mode === "recorded" ? "Recorded N/A" : "Waiting",
      );
      sref.listEl.replaceChildren();

      if (rows.length === 0) {
        const emptyText =
          mode === "recorded"
            ? "Live tower HP is unavailable in recorded playback."
            : objectives?.unavailable_reason || "No observed structure rows yet.";
        sref.listEl.append(text("p", emptyText, "struct-empty-note"));
      } else {
        for (const struct of rows) {
          const row = text("div", "", `struct-row is-status-${struct.status || "unknown"}`);
          row.setAttribute("role", "listitem");
          row.dataset.structureId = struct.structure_id || "";
          row.dataset.kind = struct.kind || "";
          row.dataset.status = struct.status || "unknown";

          const top = text("div", "", "struct-row-top");
          const left = text("div", "", "struct-row-ident");
          left.append(
            text("span", struct.kind_label || struct.kind || "Structure", "struct-kind-name"),
            text("span", struct.lane_label || "Unknown lane", "struct-lane-tag"),
          );
          const badge = _structureStatusBadge(struct, fresh.stale || offline);
          top.append(left, text("span", badge.text, badge.cls));

          const hpLine = text("div", "", "struct-hp-line");
          const hasPct = typeof struct.health_pct === "number" && Number.isFinite(struct.health_pct);
          const hpText =
            struct.health != null && struct.max_health != null && hasPct
              ? `${number(struct.health)} / ${number(struct.max_health)} HP (${struct.health_pct.toFixed(0)}%)`
              : struct.health != null
                ? `${number(struct.health)} HP (max HP unknown)`
                : "HP unknown";
          hpLine.append(text("span", hpText, "struct-hp-text"));

          const barTrack = text("div", "", "struct-hp-track");
          const barFill = text("i", "", `struct-hp-fill is-band-${struct.health_band || "unknown"}`);
          barFill.style.width = hasPct ? `${Math.max(0, Math.min(100, struct.health_pct))}%` : "0%";
          barTrack.append(barFill);

          row.append(top, hpLine, barTrack);
          sref.listEl.append(row);
        }
      }

      if (trValid && tr.inferred_view?.[side]) {
        const iv = tr.inferred_view[side];
        const gLost = iv.guardian_lost != null ? `${iv.guardian_lost}/3` : "unknown";
        const wLost = iv.walker_lost != null ? `${iv.walker_lost}/3` : "unknown";
        const bPaired = iv.base_lost_paired != null ? `${iv.base_lost_paired}/3 lanes` : "unknown";
        sref.inferredNote.hidden = false;
        setText(
          sref.inferredNote,
          `Inferred pre/post-join losses (Normal-mode context): Guardians ${gLost} · Walkers ${wLost} · Paired Base lanes ${bPaired}.`,
        );
      } else {
        sref.inferredNote.hidden = true;
        setText(sref.inferredNote, "");
      }
    }

    // 3. Diagnostics drawer (provenance, Base Guardian paired-unit boundary, BossKilledEvent status)
    refs.detailsBody.replaceChildren();
    const sum = objectives?.structure_health_summary || {};
    const bke = objectives?.boss_events || null;
    const bkeText = bke
      ? `BossKilledEvent stream: ${bke.availability || "idle"} (${bke.unique_events_count ?? 0} unique events; completeness verified: ${Boolean(bke.historical_completeness_verified)}).`
      : "BossKilledEvent stream: inactive.";
    refs.detailsBody.append(
      text(
        "p",
        `Observed rows: ${sum.standing_count ?? 0} standing · ${sum.destroyed_confirmed_count ?? 0} confirmed destroyed · ${sum.removed_unexplained_count ?? 0} unexplained deletes · ${sum.unknown_vitals_count ?? 0} unknown vitals.`,
        "poi-detail-note",
      ),
      text(
        "p",
        sum.paired_base_unit_note ||
          "Base Guardian rows show individual statues (up to 2 per lane 1/4/6); 1 statue lost is not a paired base-lane clear.",
        "poi-detail-note",
      ),
      text("p", bkeText, "poi-detail-note"),
      text(
        "p",
        towerCues?.heuristic_disclaimer ||
          "Tower cues are heuristic coach aids only and never activate or modify the frozen 42-input model.",
        "poi-detail-note",
      ),
    );
  }

  globalScope.DeadlockDesk = {
    COACHING_WINDOW_NAME,
    SYNC_CHANNEL_NAME,
    STATUS_NAMES,
    DEFAULT_TEAM_DISPLAY,
    LABEL_ALIASES,
    clock,
    number,
    signedNumber,
    percent,
    validNonNegNum,
    formatRespawnSeconds,
    formatTierCounts,
    parseDeadlineMmSs,
    setText,
    text,
    shortSessionId,
    initialsForName,
    sideFromLabel,
    postJson,
    resolveInventorySummary,
    formatLifeBadge,
    normalizeTeamsRoster,
    formatFreshnessSummary,
    highlightPlaybookCard,
    renderMapOpportunities,
    renderStructureHealth,
    AssetRegistry,
    TwoWindowCoordinator,
    assets: new AssetRegistry(),
    windowSync: new TwoWindowCoordinator(),
  };
})(window);
