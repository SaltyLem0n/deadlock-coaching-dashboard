"""Per-structure live health tracking and configurable heuristic coach cues.

Implements the useful tower-health monitoring concepts from handoffs/TOWER_DATA_HANDOFF.md
while correcting its unsafe assumptions:
  - Partial delta updates never default omitted HP or max HP to zero.
  - Unknown max HP (<= 0 or None) produces health_pct=None rather than fabricating death.
  - Unexplained deletes mark entities as removed_unexplained unless corroborated by an
    observed health/life-state death transition or an independently mapped kill event.
  - Base Guardian statues remain individual structure rows (verified API lanes 1, 4, 6;
    never assumed lane 0) and are kept strictly separate from the model's paired lane-loss unit.
  - Time-based recent damage window uses game time (pause-adjusted match clock when
    available) with a preserved boundary sample so >80 high-frequency updates, healing,
    max-HP changes, pauses, and catch-up bursts do not cause false alerts.
  - Active coach cues are gated by alignment, freshness, pause, and generation/incarnation
    checks, and never treat unknown enemy alive-state as dead.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

TEAM_NUM_TO_SIDE: dict[int, str] = {2: "team_a", 3: "team_b"}
VERIFIED_NORMAL_API_LANES: frozenset[int] = frozenset({1, 4, 6})
API_LANE_TO_META_LANE: dict[int, str] = {1: "1", 4: "3", 6: "4"}
KIND_LABELS: dict[str, str] = {
    "t1": "Guardian",
    "t2": "Walker",
    "barrack": "Base Guardian",
    "t3": "Patron",
}
TOWER_CUE_KINDS: frozenset[str] = frozenset({"t1", "t2", "barrack"})
HEALTH_BAND_RANK: dict[str, int] = {"low": 0, "mid": 1, "high": 2}
DEFAULT_TICK_RATE: float = 64.0


@dataclass(frozen=True)
class TowerCueConfig:
    """Configurable, documented heuristic defaults for tower coach cues."""

    under_attack_drop_pct: float = 6.0
    under_attack_window_s: float = 15.0
    enemy_low_hp_pct: float = 40.0
    enemy_dead_priority_threshold: int = 2
    friendly_cooldown_s: float = 60.0
    enemy_cooldown_s: float = 90.0
    max_samples_per_structure: int = 4096

    def to_dict(self) -> dict[str, Any]:
        return {
            "under_attack_drop_pct": self.under_attack_drop_pct,
            "under_attack_window_s": self.under_attack_window_s,
            "enemy_low_hp_pct": self.enemy_low_hp_pct,
            "enemy_dead_priority_threshold": self.enemy_dead_priority_threshold,
            "friendly_cooldown_s": self.friendly_cooldown_s,
            "enemy_cooldown_s": self.enemy_cooldown_s,
            "max_samples_per_structure": self.max_samples_per_structure,
        }


def parse_valid_int(
    value: Any,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int | None:
    """Parse a strict non-boolean finite integer within optional bounds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        parsed = int(value)
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        parsed = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = int(text, 10)
        except ValueError:
            return None
    else:
        return None
    if min_value is not None and parsed < min_value:
        return None
    if max_value is not None and parsed > max_value:
        return None
    return parsed


def parse_valid_float(value: Any) -> float | None:
    """Parse a strict non-boolean finite float."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if math.isfinite(parsed) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = float(text)
            return parsed if math.isfinite(parsed) else None
        except ValueError:
            return None
    return None


def compute_health_pct(health: int | None, max_health: int | None) -> float | None:
    """Compute bounded HP percentage only when health is valid and max_health > 0."""
    if health is None or max_health is None:
        return None
    if max_health <= 0:
        return None
    clamped_hp = max(0, min(health, max_health))
    return round(100.0 * clamped_hp / max_health, 1)


def compute_health_band(health_pct: float | None) -> str | None:
    """Classify valid health percentage into handoff bands (>50%, 25-50%, <=25%)."""
    if health_pct is None or isinstance(health_pct, bool) or not math.isfinite(float(health_pct)):
        return None
    pct = float(health_pct)
    if pct <= 25.0:
        return "low"
    if pct <= 50.0:
        return "mid"
    return "high"


def format_lane_label(kind: str, api_lane: int | None) -> str:
    """Format verified API lane label without assuming Base Guardian lane is 0."""
    if kind == "t3":
        return "Base / Patron"
    if api_lane in VERIFIED_NORMAL_API_LANES:
        return f"Lane {api_lane}"
    return "Unknown lane"


@dataclass(frozen=True)
class HealthSample:
    game_time_s: float
    tick: int
    health: int
    max_health: int | None


def compute_recent_damage_from_samples(
    samples: Sequence[HealthSample],
    *,
    health: int | None,
    max_health: int | None,
    is_standing: bool,
    config: TowerCueConfig,
    at_game_time_s: float | None,
    at_tick: int | None = None,
) -> dict[str, Any]:
    """Pure causal damage evaluator over ``[t - window_s, t]`` plus one boundary sample.

    Used both during live updates and when re-evaluating an earlier snapshot at a
    later game clock (ensuring ``under_attack`` expires cleanly past the 15s window
    without requiring a new tower delta).
    """
    window_s = float(config.under_attack_window_s)
    if not is_standing or health is None or max_health is None or max_health <= 0:
        return {
            "under_attack": False,
            "recent_drop_pct": None,
            "recent_drop_hp": None,
            "window_seconds": window_s,
            "window_sample_count": 0,
        }

    if at_game_time_s is None or not math.isfinite(float(at_game_time_s)):
        return {
            "under_attack": False,
            "recent_drop_pct": None,
            "recent_drop_hp": None,
            "window_seconds": window_s,
            "window_sample_count": 0,
        }
    ref_time = float(at_game_time_s)

    causal_samples = [
        s for s in samples
        if (at_tick is None or s.tick <= int(at_tick)) and s.game_time_s <= ref_time + 1e-6
    ]
    if not causal_samples:
        return {
            "under_attack": False,
            "recent_drop_pct": 0.0,
            "recent_drop_hp": 0,
            "window_seconds": window_s,
            "window_sample_count": 0,
        }

    cutoff = ref_time - window_s
    in_window: list[HealthSample] = []
    boundary: HealthSample | None = None
    for s in causal_samples:
        if s.game_time_s < cutoff:
            boundary = s
        else:
            in_window.append(s)

    active_samples: list[HealthSample] = []
    if boundary is not None:
        active_samples.append(boundary)
    active_samples.extend(in_window)

    cur_hp = int(health)
    cur_max = int(max_health)
    cur_pct = 100.0 * max(0, min(cur_hp, cur_max)) / cur_max

    best_drop_pct = 0.0
    best_drop_hp = 0
    for s in active_samples:
        if s.max_health is None or s.max_health <= 0:
            continue
        raw_drop = int(s.health) - cur_hp
        if raw_drop <= 0:
            continue
        raw_drop_pct = 100.0 * raw_drop / cur_max
        s_pct = 100.0 * max(0, min(int(s.health), int(s.max_health))) / int(s.max_health)
        pct_drop = max(0.0, s_pct - cur_pct)
        eff_drop_pct = min(raw_drop_pct, pct_drop)
        if eff_drop_pct > best_drop_pct:
            best_drop_pct = eff_drop_pct
            best_drop_hp = raw_drop

    rounded_pct = round(best_drop_pct, 2)
    return {
        "under_attack": bool(rounded_pct >= config.under_attack_drop_pct),
        "recent_drop_pct": rounded_pct,
        "recent_drop_hp": int(best_drop_hp),
        "window_seconds": window_s,
        "window_sample_count": len(active_samples),
    }


class StructureHealthRecord:
    """Mutable state and bounded game-time HP history for one structure incarnation."""

    def __init__(
        self,
        *,
        kind: str,
        entity_index: int,
        stream_generation: int,
        incarnation: int,
        config: TowerCueConfig,
    ) -> None:
        self.kind: str = kind
        self.entity_index: int = int(entity_index)
        self.stream_generation: int = int(stream_generation)
        self.incarnation: int = int(incarnation)
        self.config: TowerCueConfig = config

        self.team: int | None = None
        self.side: str | None = None
        self.raw_lane: int | None = None
        self.api_lane: int | None = None
        self.health: int | None = None
        self.max_health: int | None = None
        self.life_state: int | None = None

        self.first_seen_tick: int | None = None
        self.observed_tick: int | None = None
        self.observed_seconds: float | None = None
        self.clock_basis: str = "tick_fallback"

        self.was_ever_standing: bool = False
        self.dead_at_join: bool = False
        self.destroyed_confirmed: bool = False
        self.destroyed_tick: int | None = None
        self.destroyed_seconds: float | None = None
        self.corroborated_by_event: bool = False
        self.corroborated_event_id: str | None = None
        self.removed_by_delete: bool = False
        self.deleted_tick: int | None = None
        self.deleted_seconds: float | None = None

        # Monotonic game-time HP history for the active incarnation
        self._hp_history: list[HealthSample] = []

    @property
    def structure_id(self) -> str:
        return f"{self.kind}:e{self.entity_index}:g{self.stream_generation}:i{self.incarnation}"

    def is_standing(self) -> bool:
        if self.removed_by_delete or self.destroyed_confirmed:
            return False
        return (
            self.health is not None
            and self.life_state is not None
            and self.life_state == 0
            and self.health > 0
        )

    def is_dead_vitals(self) -> bool:
        return (
            (self.health is not None and self.health <= 0)
            or (self.life_state is not None and self.life_state != 0)
        )

    def apply_update(
        self,
        row: Mapping[str, Any],
        *,
        tick: int,
        game_time_s: float,
        clock_basis: str,
        is_initial_observation: bool = False,
    ) -> bool:
        """Merge partial delta fields cleanly; returns True if newly confirmed destroyed."""
        if self.first_seen_tick is None:
            self.first_seen_tick = int(tick)
        self.observed_tick = int(tick)
        self.observed_seconds = round(float(game_time_s), 3)
        self.clock_basis = clock_basis

        was_standing_before = self.is_standing()

        team_val = parse_valid_int(row.get("m_iTeamNum"), min_value=0, max_value=16)
        if team_val is not None:
            self.team = team_val
            self.side = TEAM_NUM_TO_SIDE.get(team_val)

        lane_val = parse_valid_int(row.get("m_iLane"), min_value=0, max_value=32)
        if lane_val is not None:
            self.raw_lane = lane_val
            self.api_lane = lane_val if lane_val in VERIFIED_NORMAL_API_LANES else None

        # Partial delta invariant: missing/null/invalid values NEVER overwrite valid prior state
        # and NEVER default to 0.
        hp_val = parse_valid_int(row.get("m_iHealth"), min_value=-1_000_000, max_value=10_000_000)
        if hp_val is not None:
            self.health = hp_val

        mx_val = parse_valid_int(row.get("m_iMaxHealth"), min_value=1, max_value=10_000_000)
        if mx_val is not None:
            self.max_health = mx_val

        ls_val = parse_valid_int(row.get("m_lifeState"), min_value=0, max_value=32)
        if ls_val is not None:
            self.life_state = ls_val

        if self.is_standing():
            self.was_ever_standing = True
        elif is_initial_observation and not self.was_ever_standing and self.is_dead_vitals():
            self.dead_at_join = True

        newly_destroyed = False
        if was_standing_before and self.is_dead_vitals() and not self.destroyed_confirmed:
            self.destroyed_confirmed = True
            self.destroyed_tick = int(tick)
            self.destroyed_seconds = round(float(game_time_s), 3)
            newly_destroyed = True

        # Record HP sample in monotonic game-time order for under-attack window
        if self.health is not None and not self.removed_by_delete:
            self._append_hp_sample(
                HealthSample(
                    game_time_s=float(game_time_s),
                    tick=int(tick),
                    health=int(self.health),
                    max_health=self.max_health,
                )
            )
        return newly_destroyed

    def apply_delete(self, *, tick: int, game_time_s: float, clock_basis: str) -> None:
        """Mark removal from the observed entity set without fabricating a gameplay kill."""
        self.removed_by_delete = True
        self.deleted_tick = int(tick)
        self.deleted_seconds = round(float(game_time_s), 3)
        self.observed_tick = int(tick)
        self.observed_seconds = round(float(game_time_s), 3)
        self.clock_basis = clock_basis

    def corroborate_kill_event(self, *, event_id: str, tick: int, game_time_s: float | None) -> None:
        """Corroborate destruction via an independently mapped BossKilledEvent."""
        self.corroborated_by_event = True
        self.corroborated_event_id = str(event_id)
        if not self.destroyed_confirmed:
            self.destroyed_confirmed = True
            self.destroyed_tick = int(tick)
            if game_time_s is not None:
                self.destroyed_seconds = round(float(game_time_s), 3)

    def _append_hp_sample(self, sample: HealthSample) -> None:
        if self._hp_history:
            last = self._hp_history[-1]
            if sample.tick < last.tick:
                return
            if sample.tick == last.tick:
                self._hp_history[-1] = sample
            elif sample.game_time_s < last.game_time_s:
                # Guard against slight clock rollback on pause/clock re-anchor: clamp to last game_time_s
                self._hp_history.append(
                    HealthSample(
                        game_time_s=last.game_time_s,
                        tick=sample.tick,
                        health=sample.health,
                        max_health=sample.max_health,
                    )
                )
            else:
                self._hp_history.append(sample)
        else:
            self._hp_history.append(sample)

        # Prune strictly outside (window_s + 1 boundary sample) while preserving full window
        cutoff = self._hp_history[-1].game_time_s - self.config.under_attack_window_s
        first_in_window = 0
        for idx, item in enumerate(self._hp_history):
            if item.game_time_s >= cutoff:
                first_in_window = idx
                break
        else:
            first_in_window = len(self._hp_history) - 1
        keep_from = max(0, first_in_window - 1)  # Retain 1 boundary sample strictly before window
        if keep_from > 0:
            self._hp_history = self._hp_history[keep_from:]

        max_len = max(16, int(self.config.max_samples_per_structure))
        if len(self._hp_history) > max_len:
            # Always preserve the earliest boundary sample plus the newest tail
            self._hp_history = [self._hp_history[0]] + self._hp_history[-(max_len - 1):]

    def snapshot_hp_history(self) -> tuple[HealthSample, ...]:
        """Return an immutable snapshot of retained HP samples for causal re-evaluation."""
        return tuple(self._hp_history)

    def compute_recent_damage(
        self,
        *,
        at_game_time_s: float | None = None,
        at_tick: int | None = None,
    ) -> dict[str, Any]:
        """Compute recent HP drop over [t - window_s, t] plus one boundary sample.

        Handles healing, max-HP increases/decreases, pauses, and catch-up bursts without
        false damage by requiring both positive raw HP loss and positive % HP loss.
        """
        ref_time = float(at_game_time_s) if at_game_time_s is not None else self.observed_seconds
        return compute_recent_damage_from_samples(
            self._hp_history,
            health=self.health,
            max_health=self.max_health,
            is_standing=self.is_standing(),
            config=self.config,
            at_game_time_s=ref_time,
            at_tick=at_tick,
        )

    def status_and_provenance(self) -> tuple[str, str]:
        if self.destroyed_confirmed:
            prov = "corroborated_kill_event" if self.corroborated_by_event else "observed_death_transition"
            return "destroyed_confirmed", prov
        if self.dead_at_join:
            return "dead_at_join", "observed_dead_at_join"
        if self.removed_by_delete:
            return "removed_unexplained", "unexplained_delete"
        if self.is_standing():
            return "standing", "observed_live"
        if self.is_dead_vitals():
            return "destroyed_confirmed", "observed_death_transition"
        return "unknown_vitals", "incomplete_vitals"

    def to_snapshot(
        self,
        *,
        at_game_time_s: float | None = None,
        at_tick: int | None = None,
    ) -> dict[str, Any]:
        status, provenance = self.status_and_provenance()
        pct = compute_health_pct(self.health, self.max_health)
        band = compute_health_band(pct)
        dmg = self.compute_recent_damage(at_game_time_s=at_game_time_s, at_tick=at_tick)
        return {
            "structure_id": self.structure_id,
            "kind": self.kind,
            "kind_label": KIND_LABELS.get(self.kind, self.kind),
            "entity_index": self.entity_index,
            "incarnation": self.incarnation,
            "stream_generation": self.stream_generation,
            "team": self.team,
            "side": self.side,
            "api_lane": self.api_lane,
            "meta_lane": API_LANE_TO_META_LANE.get(self.api_lane) if self.api_lane is not None else None,
            "lane_verified": self.api_lane in VERIFIED_NORMAL_API_LANES,
            "lane_label": format_lane_label(self.kind, self.api_lane),
            "health": self.health,
            "max_health": self.max_health,
            "health_pct": pct,
            "health_band": band,
            "life_state": self.life_state,
            "status": status,
            "provenance": provenance,
            "observed_tick": self.observed_tick,
            "observed_seconds": self.observed_seconds,
            "clock_basis": self.clock_basis,
            "under_attack": dmg["under_attack"],
            "recent_drop_pct": dmg["recent_drop_pct"],
            "recent_drop_hp": dmg["recent_drop_hp"],
            "window_seconds": dmg["window_seconds"],
            "window_sample_count": dmg["window_sample_count"],
            "destroyed_tick": self.destroyed_tick,
            "destroyed_seconds": self.destroyed_seconds,
            "corroborated_by_event": self.corroborated_by_event,
            "corroborated_event_id": self.corroborated_event_id,
            "deleted_tick": self.deleted_tick,
            "deleted_seconds": self.deleted_seconds,
        }


class TowerCueEngine:
    """Stateful, game-time, generation-isolated coach-cue generator with anti-spam."""

    def __init__(self, config: TowerCueConfig | None = None) -> None:
        self.config: TowerCueConfig = config or TowerCueConfig()
        self._session_id: str | None = None
        self._stream_generation: int | None = None
        # (cue_kind, structure_id) -> {"last_game_time_s": float, "last_band": str | None}
        self._cooldowns: dict[tuple[str, str], dict[str, Any]] = {}

    def reset(self, *, session_id: str | None = None, stream_generation: int | None = None) -> None:
        self._session_id = session_id
        self._stream_generation = stream_generation
        self._cooldowns.clear()

    def _sync_scope(self, session_id: str | None, stream_generation: int | None) -> None:
        if session_id != self._session_id or stream_generation != self._stream_generation:
            self.reset(session_id=session_id, stream_generation=stream_generation)

    @staticmethod
    def _extract_enemy_dead_context(
        team_readiness: Mapping[str, Any] | None,
        opponent_side: str | None,
    ) -> tuple[bool, int | None]:
        """Extract verified fresh enemy dead count; NEVER interpret unknown as dead."""
        if not isinstance(team_readiness, Mapping) or opponent_side not in ("team_a", "team_b"):
            return False, None
        teams = team_readiness.get("teams")
        opp = teams.get(opponent_side) if isinstance(teams, Mapping) else None
        if not isinstance(opp, Mapping):
            opp = team_readiness.get("opponent") if team_readiness.get("opponent_side") == opponent_side else None
        if not isinstance(opp, Mapping):
            return False, None
        if opp.get("is_historical") is True or opp.get("is_playback") is True:
            return False, None
        if opp.get("roster_complete") is not True or opp.get("alive_verified") is not True:
            return False, None
        dead_cnt = parse_valid_int(opp.get("dead_count"), min_value=0, max_value=6)
        if dead_cnt is None:
            return False, None
        return True, dead_cnt

    def _check_cooldown(
        self,
        *,
        cue_kind: str,
        structure_id: str,
        game_time_s: float,
        band: str | None,
        cooldown_s: float,
    ) -> tuple[bool, str, float]:
        """Return (emit_now, trigger_reason, cooldown_remaining_s)."""
        key = (cue_kind, structure_id)
        prev = self._cooldowns.get(key)
        if prev is None:
            self._cooldowns[key] = {"last_game_time_s": game_time_s, "last_band": band}
            return True, "initial_trigger", 0.0

        elapsed = game_time_s - float(prev["last_game_time_s"])
        if elapsed < 0:
            # Game time went backward (session/clock reset) — treat as fresh scope for this key
            self._cooldowns[key] = {"last_game_time_s": game_time_s, "last_band": band}
            return True, "clock_reset", 0.0

        prev_band = prev.get("last_band")
        band_dropped = (
            band is not None
            and prev_band is not None
            and HEALTH_BAND_RANK.get(band, 99) < HEALTH_BAND_RANK.get(prev_band, -1)
        )
        if band_dropped:
            self._cooldowns[key] = {"last_game_time_s": game_time_s, "last_band": band}
            return True, "health_band_drop", 0.0

        if elapsed >= cooldown_s:
            self._cooldowns[key] = {"last_game_time_s": game_time_s, "last_band": band}
            return True, "cooldown_elapsed", 0.0

        return False, "cooldown_active", round(max(0.0, cooldown_s - elapsed), 1)

    def evaluate(
        self,
        objectives: Mapping[str, Any] | None,
        *,
        coached_side: str | None,
        team_names: Mapping[str, str] | None = None,
        team_readiness: Mapping[str, Any] | None = None,
        current_game_time_s: float | None = None,
        mode: str | None = None,
        suppressed: bool = False,
        paused: bool = False,
        snapshot_tick: int | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate friendly defense and enemy low-HP tower coach cues with strict gates."""
        names = dict(team_names or {"team_a": "Hidden King", "team_b": "The Archmother"})
        base: dict[str, Any] = {
            "available": False,
            "active_allowed": False,
            "suppressed_reason": None,
            "config": self.config.to_dict(),
            "heuristic_disclaimer": (
                "Coach cues are configurable game-time heuristics for awareness only; "
                "confirm map state in-game and never treat a cue as proof to abandon another play."
            ),
            "enemy_alive_verified": False,
            "enemy_dead_count": None,
            "cues": [],
            "active_conditions": [],
            "throttled_count": 0,
            "friendly_under_attack_count": 0,
            "enemy_low_hp_count": 0,
        }

        if not isinstance(objectives, Mapping):
            self._sync_scope(session_id, None)
            base["suppressed_reason"] = "Objective stream state is unavailable."
            return base

        obj_gen = parse_valid_int(objectives.get("stream_generation"), min_value=0)
        self._sync_scope(session_id, obj_gen)

        avail = objectives.get("availability")
        if avail not in ("observed_standing_only", "live"):
            base["suppressed_reason"] = objectives.get("unavailable_reason") or "Objective stream is not active."
            return base

        base["available"] = True

        if mode == "recorded":
            base["suppressed_reason"] = "Recorded playback does not emit live tower cues."
            return base
        if paused:
            base["suppressed_reason"] = "Match is paused; active tower cues are suppressed."
            return base
        if suppressed:
            base["suppressed_reason"] = "Core telemetry is stale, disconnected, or suppressed; active tower cues are suppressed."
            return base

        req_tick = parse_valid_int(objectives.get("requested_tick"))
        snap_tick = parse_valid_int(snapshot_tick)
        if snap_tick is not None and req_tick is not None and snap_tick != req_tick:
            base["suppressed_reason"] = (
                f"Objective requested tick ({req_tick}) does not match player snapshot tick ({snap_tick})."
            )
            return base

        current_supported = bool(
            objectives.get("aligned") is True
            and objectives.get("current_supported", objectives.get("aligned")) is True
        )
        if not current_supported:
            base["suppressed_reason"] = (
                objectives.get("alignment_reason")
                or "Objective feed is retained, lagging, quiet, or disconnected; active tower cues are suppressed."
            )
            return base

        game_t = parse_valid_float(current_game_time_s)
        if game_t is None or game_t < 0:
            base["suppressed_reason"] = "Observed match clock is unavailable for game-time tower cue windows."
            return base

        if coached_side not in ("team_a", "team_b"):
            base["suppressed_reason"] = "Coached side is unresolved."
            return base
        opponent_side = "team_b" if coached_side == "team_a" else "team_a"

        structures = objectives.get("structures")
        if not isinstance(structures, Sequence) or isinstance(structures, (str, bytes)):
            base["suppressed_reason"] = "Per-structure health rows are unavailable."
            return base

        enemy_alive_ok, enemy_dead_count = self._extract_enemy_dead_context(team_readiness, opponent_side)
        base["active_allowed"] = True
        base["enemy_alive_verified"] = enemy_alive_ok
        base["enemy_dead_count"] = enemy_dead_count

        emitted_cues: list[dict[str, Any]] = []
        active_conditions: list[dict[str, Any]] = []
        throttled_count = 0
        friendly_attack_count = 0
        enemy_low_count = 0

        for struct in structures:
            if not isinstance(struct, Mapping):
                continue
            if struct.get("kind") not in TOWER_CUE_KINDS:
                continue
            # Reject mismatched generation, future observations, dead/deleted, or incomplete vitals
            if obj_gen is not None and struct.get("stream_generation") != obj_gen:
                continue
            st_tick = parse_valid_int(struct.get("observed_tick"))
            if snap_tick is not None and st_tick is not None and st_tick > snap_tick:
                continue
            if struct.get("status") != "standing":
                continue
            pct = parse_valid_float(struct.get("health_pct"))
            if pct is None:
                continue

            side = struct.get("side")
            kind = str(struct["kind"])
            kind_label = str(struct.get("kind_label") or KIND_LABELS.get(kind, kind))
            lane_label = str(struct.get("lane_label") or "Unknown lane")
            sid = str(struct.get("structure_id") or f"{kind}:e{struct.get('entity_index')}")
            band = compute_health_band(pct)

            # 1. Friendly defense cue (under attack >= 6% drop in 15s game time)
            if side == coached_side and struct.get("under_attack") is True:
                friendly_attack_count += 1
                is_high = kind in ("t2", "barrack")
                priority = "high" if is_high else "low"
                drop_pct = parse_valid_float(struct.get("recent_drop_pct")) or 0.0
                emit_now, trigger_reason, cd_rem = self._check_cooldown(
                    cue_kind="friendly_defense",
                    structure_id=sid,
                    game_time_s=game_t,
                    band=band,
                    cooldown_s=self.config.friendly_cooldown_s,
                )
                team_lbl = names.get(coached_side, coached_side)
                if is_high:
                    headline = f"Defend {team_lbl} {kind_label} ({lane_label})"
                    detail = (
                        f"Coach cue (higher priority): {kind_label} in {lane_label} dropped "
                        f"{drop_pct:.1f}% over {self.config.under_attack_window_s:.0f}s "
                        f"(now {pct:.0f}% HP). Confirm enemy commitment before rotating."
                    )
                else:
                    headline = f"{team_lbl} {kind_label} taking pressure ({lane_label})"
                    detail = (
                        f"Coach cue (lower priority — routine laning damage): {kind_label} in {lane_label} "
                        f"dropped {drop_pct:.1f}% over {self.config.under_attack_window_s:.0f}s "
                        f"(now {pct:.0f}% HP). Not proof to abandon another play."
                    )
                cue_obj = {
                    "cue_kind": "friendly_defense",
                    "priority": priority,
                    "structure_id": sid,
                    "kind": kind,
                    "kind_label": kind_label,
                    "side": side,
                    "api_lane": struct.get("api_lane"),
                    "lane_label": lane_label,
                    "health": struct.get("health"),
                    "max_health": struct.get("max_health"),
                    "health_pct": pct,
                    "health_band": band,
                    "recent_drop_pct": drop_pct,
                    "observed_tick": st_tick,
                    "game_time_s": round(game_t, 1),
                    "trigger_reason": trigger_reason,
                    "cooldown_suppressed": not emit_now,
                    "cooldown_remaining_s": cd_rem,
                    "is_heuristic_cue": True,
                    "title": headline,
                    "message": detail,
                }
                active_conditions.append(cue_obj)
                if emit_now:
                    emitted_cues.append(cue_obj)
                else:
                    throttled_count += 1

            # 2. Enemy opportunity cue (standing enemy structure <= 40% HP)
            if side == opponent_side and pct <= self.config.enemy_low_hp_pct:
                enemy_low_count += 1
                elevated = bool(
                    enemy_alive_ok
                    and enemy_dead_count is not None
                    and enemy_dead_count >= self.config.enemy_dead_priority_threshold
                )
                priority = "high" if elevated else "medium"
                emit_now, trigger_reason, cd_rem = self._check_cooldown(
                    cue_kind="enemy_opportunity",
                    structure_id=sid,
                    game_time_s=game_t,
                    band=band,
                    cooldown_s=self.config.enemy_cooldown_s,
                )
                opp_lbl = names.get(opponent_side, opponent_side)
                if elevated:
                    dead_note = f"{enemy_dead_count} {opp_lbl} heroes confirmed dead — higher priority window."
                elif enemy_alive_ok:
                    dead_note = f"{enemy_dead_count} {opp_lbl} hero(es) confirmed dead."
                else:
                    dead_note = "Enemy alive-state unavailable (never assumed dead); confirm map vision."
                cue_obj = {
                    "cue_kind": "enemy_opportunity",
                    "priority": priority,
                    "structure_id": sid,
                    "kind": kind,
                    "kind_label": kind_label,
                    "side": side,
                    "api_lane": struct.get("api_lane"),
                    "lane_label": lane_label,
                    "health": struct.get("health"),
                    "max_health": struct.get("max_health"),
                    "health_pct": pct,
                    "health_band": band,
                    "enemy_alive_verified": enemy_alive_ok,
                    "enemy_dead_count": enemy_dead_count,
                    "observed_tick": st_tick,
                    "game_time_s": round(game_t, 1),
                    "trigger_reason": trigger_reason,
                    "cooldown_suppressed": not emit_now,
                    "cooldown_remaining_s": cd_rem,
                    "is_heuristic_cue": True,
                    "title": f"Low enemy {kind_label} ({lane_label} · {pct:.0f}% HP)",
                    "message": (
                        f"Coach cue: {opp_lbl} {kind_label} in {lane_label} is at {pct:.0f}% HP. "
                        f"{dead_note} Confirm wave position and rotations in-game."
                    ),
                }
                active_conditions.append(cue_obj)
                if emit_now:
                    emitted_cues.append(cue_obj)
                else:
                    throttled_count += 1

        priority_rank = {"high": 0, "medium": 1, "low": 2}
        emitted_cues.sort(key=lambda c: (priority_rank.get(c["priority"], 9), c["health_pct"]))
        active_conditions.sort(key=lambda c: (priority_rank.get(c["priority"], 9), c["health_pct"]))

        base["cues"] = emitted_cues
        base["active_conditions"] = active_conditions
        base["throttled_count"] = throttled_count
        base["friendly_under_attack_count"] = friendly_attack_count
        base["enemy_low_hp_count"] = enemy_low_count
        return base
