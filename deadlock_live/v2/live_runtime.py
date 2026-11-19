"""Live v2 continuous telemetry reconstruction, capability gating, and model serving runtime.

Design invariants:
- Canonical semantics manifest path is ``live-v2/audit/verified_semantics.json`` (aligned with
  ``deadlock_live.v2.semantics`` and ``training``); fail closed when absent or unverified.
- Distinguishes verified post-pause engine timing (``paused_adjusted_server_time`` when not
  actively paused) from active-pause dead/respawn timers (fail-closed when ``clock.paused``).
- Shares ``CausalMatchReconstructor`` + ``CausalFeatureAdapter`` with ``TIME_ORIGIN_SERVER_ABSOLUTE``
  for live SSE and per-entity as-of event buffering so future pawn/clock rows never leak into
  earlier frames while earlier creates/updates for other entities are never dropped.
- Suppresses primary prediction and marks source quality stale if any player's mandatory core
  economy is frozen/stale (``controller_stale=True`` / ``connected_state != 0``).
- Loads ONLY the explicit active model version under ``live-v2/models/<version>`` referenced by
  ``live-v2/active-model.json`` and verified via ``LiveV2ModelAdapter.load``.
"""

from __future__ import annotations

from collections import deque
import copy
from dataclasses import dataclass
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .decoding import (
    TIME_ORIGIN_MATCH_RELATIVE,
    TIME_ORIGIN_SERVER_ABSOLUTE,
    ControllerUpgradesSpec,
    ItemCatalog as V2ItemCatalog,
    TimingSemanticsSpec,
    parse_optional_int,
)
from .historical import CausalMatchReconstructor
from .model import (
    BundleIntegrityError,
    LiveV2ModelAdapter,
    ModelAdapterError,
    PredictionResult,
    TEAM_A_KEY,
    TEAM_B_KEY,
    TEAM_DISPLAY_NAMES,
    normalize_team_side,
)
from .semantics import (
    SEMANTICS_MANIFEST_SCHEMA_VERSION,
    load_semantics_contract,
)

PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_LIVE_V2_DIR = PROJECT / "live-v2"
DEFAULT_VERIFIED_SEMANTICS_PATH = DEFAULT_LIVE_V2_DIR / "audit" / "verified_semantics.json"
DEFAULT_ACTIVE_MODEL_PATH = DEFAULT_LIVE_V2_DIR / "active-model.json"
DEFAULT_MODELS_ROOT = DEFAULT_LIVE_V2_DIR / "models"
DEFAULT_ITEM_CATALOG_PATH = DEFAULT_LIVE_V2_DIR / "catalog" / "items.json"

SPECTATOR_DELAY_NOTE = (
    "Spectator broadcasts lag behind live gameplay; displayed timestamps belong to the received broadcast."
)
DEFAULT_PAWN_FLUSH_MAX_BUFFER = 10_000


@dataclass(frozen=True)
class VerifiedSemanticsGate:
    """Fail-closed source capability configuration loaded from ``live-v2/audit/verified_semantics.json``."""

    loaded: bool
    reason: str | None
    source_path: str
    schema_version: str | None = None
    manifest_status: str | None = None
    ready_for_training: bool = False
    timing_spec: TimingSemanticsSpec | None = None
    controller_upgrades_spec: ControllerUpgradesSpec | None = None
    gold_is_verified_unspent: bool = False
    post_pause_verified: bool = False
    active_pause_dead_fail_closed: bool = True
    disconnected_inventory_verified: bool = False
    unresolved_reasons: tuple[str, ...] = ()

    def to_summary(self) -> dict[str, Any]:
        return {
            "manifest_loaded": self.loaded,
            "schema_version": self.schema_version,
            "manifest_status": self.manifest_status,
            "ready_for_training": self.ready_for_training,
            "reason": self.reason,
            "life_respawn_verified": bool(self.timing_spec and self.timing_spec.verified),
            "inventory_upgrades_verified": bool(
                self.controller_upgrades_spec and self.controller_upgrades_spec.verified
            ),
            "unspent_souls_verified": self.gold_is_verified_unspent,
            "post_pause_verified": self.post_pause_verified,
            "active_pause_dead_fail_closed": self.active_pause_dead_fail_closed,
            "disconnected_inventory_verified": self.disconnected_inventory_verified,
            "unresolved_reasons": list(self.unresolved_reasons),
        }


def _life_states_from_mapping(raw_map: Any) -> tuple[frozenset[int], frozenset[int]]:
    if not isinstance(raw_map, Mapping):
        return frozenset({0}), frozenset({2})
    alive_vals: set[int] = set()
    dead_vals: set[int] = set()
    for raw_k, raw_v in raw_map.items():
        code = parse_optional_int(raw_k)
        if code is None:
            continue
        label = str(raw_v or "").strip().lower()
        if label == "alive":
            alive_vals.add(code)
        elif label == "dead":
            dead_vals.add(code)
    return (
        frozenset(alive_vals) if alive_vals else frozenset({0}),
        frozenset(dead_vals) if dead_vals else frozenset({2}),
    )


def _parse_canonical_semantics_manifest(raw: Mapping[str, Any], target: Path) -> VerifiedSemanticsGate:
    """Parse canonical ``live-v2-semantics-1`` manifest using ``semantics.load_semantics_contract``."""
    contract = load_semantics_contract(raw)
    groups = raw.get("groups") if isinstance(raw.get("groups"), Mapping) else {}
    death_grp = groups.get("death_respawn") if isinstance(groups.get("death_respawn"), Mapping) else {}
    inv_grp = groups.get("inventory_unspent") if isinstance(groups.get("inventory_unspent"), Mapping) else {}

    timing_spec: TimingSemanticsSpec | None = None
    post_pause_verified = False
    if contract.life_verified:
        alive_states, dead_states = _life_states_from_mapping(death_grp.get("life_state_mapping"))
        post_pause_verified = contract.respawn_time_basis == "paused_adjusted_server_time"
        timing_spec = TimingSemanticsSpec(
            verified=True,
            source_reference=str(death_grp.get("source_reference") or "verified_semantics.json"),
            alive_life_states=alive_states,
            dead_life_states=dead_states,
            respawn_time_basis=contract.respawn_time_basis,
            allow_positive_controller_health_as_alive=False,
            allow_controller_alive_fallback=False,
            require_unpaused=not post_pause_verified,
            fail_closed_dead_while_paused=contract.fail_closed_dead_while_paused,
        )

    upgrades_spec: ControllerUpgradesSpec | None = None
    if contract.connected_inventory_verified:
        upgrades_spec = ControllerUpgradesSpec(
            verified=True,
            source_reference=str(inv_grp.get("source_reference") or "verified_semantics.json"),
            element_width=8,
            schema_is_blob=False,
            require_connected=contract.require_connected_inventory,
            allow_unknown_ids=False,
            slot_positions_verified=bool(inv_grp.get("slot_positions_available", False)),
        )

    return VerifiedSemanticsGate(
        loaded=True,
        reason="; ".join(contract.unresolved_reasons) if contract.unresolved_reasons else None,
        source_path=str(target),
        schema_version=contract.schema_version,
        manifest_status=contract.status,
        ready_for_training=contract.verified_for_training,
        timing_spec=timing_spec,
        controller_upgrades_spec=upgrades_spec,
        gold_is_verified_unspent=contract.gold_is_verified_unspent,
        post_pause_verified=post_pause_verified,
        active_pause_dead_fail_closed=contract.fail_closed_dead_while_paused,
        disconnected_inventory_verified=bool(inv_grp.get("disconnected_inventory_verified") is True),
        unresolved_reasons=contract.unresolved_reasons,
    )


def load_verified_semantics(path: Path | str | None = None) -> VerifiedSemanticsGate:
    """Load explicit capability proofs from ``live-v2/audit/verified_semantics.json``; fail closed if absent."""
    target = Path(path) if path is not None else DEFAULT_VERIFIED_SEMANTICS_PATH
    if not target.exists():
        return VerifiedSemanticsGate(
            loaded=False,
            reason=(
                "Canonical semantics manifest (live-v2/audit/verified_semantics.json) is not published yet; "
                "life, inventory, and unspent-souls features remain unavailable."
            ),
            source_path=str(target),
        )
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return VerifiedSemanticsGate(
            loaded=False,
            reason=f"Semantics manifest could not be read: {exc}",
            source_path=str(target),
        )
    if not isinstance(raw, Mapping):
        return VerifiedSemanticsGate(
            loaded=False,
            reason="Semantics manifest has an invalid JSON structure.",
            source_path=str(target),
        )

    if isinstance(raw.get("groups"), Mapping) or raw.get("schema_version") == SEMANTICS_MANIFEST_SCHEMA_VERSION:
        return _parse_canonical_semantics_manifest(raw, target)

    # Reject legacy/custom manifest shapes unless explicitly marked verified; never guess.
    return VerifiedSemanticsGate(
        loaded=False,
        reason=(
            f"Unsupported semantics manifest schema (expected {SEMANTICS_MANIFEST_SCHEMA_VERSION!r} with groups); "
            "keeping new features unavailable."
        ),
        source_path=str(target),
        schema_version=str(raw.get("schema_version") or "") or None,
    )


def load_v2_item_catalog(path: Path | str | None = None) -> tuple[V2ItemCatalog | None, str | None]:
    """Load ``v2.decoding.ItemCatalog`` from ``live-v2/catalog/items.json`` without network calls."""
    target = Path(path) if path is not None else DEFAULT_ITEM_CATALOG_PATH
    if not target.exists():
        return None, "Item catalog artifact is not present yet."
    try:
        cat = V2ItemCatalog.from_catalog_file(target)
        return (cat, None) if cat.verified else (None, "Item catalog contains no verified shop items.")
    except (OSError, ValueError) as exc:
        return None, f"Item catalog could not be decoded: {exc}"


class LiveCausalTracker:
    """Incremental wrapper over ``CausalMatchReconstructor`` with causal per-entity as-of buffering.

    Events from ``clock`` and ``pawn`` streams are buffered and drained strictly as-of each
    committed ``controller`` tick in ``(tick, source_pri, delta_pri, seq)`` order:
    - Future pawn/clock events (``tick > controller_tick``) NEVER enter earlier frames.
    - Earlier/as-of pawn creates or updates for other entities or a queued entity's earlier create
      are NEVER dropped when another entity queued a higher tick first.
    - Stale rows older than an entity's already-applied tick are ignored.
    """

    def __init__(
        self,
        match_id: int,
        *,
        tick_rate: float = 64.0,
        time_origin: str = TIME_ORIGIN_SERVER_ABSOLUTE,
        semantics_gate: VerifiedSemanticsGate | None = None,
        item_catalog: V2ItemCatalog | None = None,
        sample_interval_seconds: float = 5.0,
        require_in_progress_game_state: bool = False,
    ):
        self.match_id = int(match_id)
        self.tick_rate = float(tick_rate)
        self.time_origin = time_origin
        self.semantics_gate = semantics_gate or load_verified_semantics()
        self.item_catalog = item_catalog
        self.sample_interval_seconds = float(sample_interval_seconds)
        self.require_in_progress_game_state = bool(require_in_progress_game_state)

        self._seq = 0
        self._last_controller_tick: int | None = None
        self._applied_clock_tick: int | None = None
        self._applied_pawn_tick: dict[int, int] = {}
        self._clock_events: deque[tuple[int, int, dict[str, Any]]] = deque(maxlen=DEFAULT_PAWN_FLUSH_MAX_BUFFER)
        self._pawn_events: deque[tuple[int, int, int, dict[str, Any]]] = deque(maxlen=DEFAULT_PAWN_FLUSH_MAX_BUFFER)
        self.reconstructor = self._new_reconstructor()

    def _new_reconstructor(self) -> CausalMatchReconstructor:
        gate = self.semantics_gate
        return CausalMatchReconstructor(
            self.match_id,
            tick_rate=self.tick_rate,
            sample_interval_seconds=self.sample_interval_seconds,
            emit_transitions=True,
            gold_is_verified_unspent=gate.gold_is_verified_unspent,
            time_origin=self.time_origin,
            require_in_progress_game_state=self.require_in_progress_game_state,
            timing_spec=gate.timing_spec,
            controller_upgrades_spec=gate.controller_upgrades_spec,
            item_catalog=self.item_catalog,
        )

    def set_tick_rate(self, tick_rate: float) -> None:
        if isinstance(tick_rate, (int, float)) and not isinstance(tick_rate, bool) and tick_rate > 0:
            self.tick_rate = float(tick_rate)
            self.reconstructor.tick_rate = float(tick_rate)

    def reset_on_reconnect(self) -> None:
        """Reset unconfirmed entity/clock buffers on reconnect while preserving emitted samples."""
        self.reconstructor.controllers.clear()
        self.reconstructor.pawns.clear()
        self.reconstructor.clock_history.clear()
        self.reconstructor.latest_snapshot = None
        self.reconstructor._pending_tick = None
        self.reconstructor._last_committed_tick = -1
        self._last_controller_tick = None
        self._applied_clock_tick = None
        self._applied_pawn_tick.clear()
        self._clock_events.clear()
        self._pawn_events.clear()

    def reset_pawn_stream(self) -> None:
        """Clear unconfirmed pawn state on pawn-stream reconnect."""
        self.reconstructor.pawns.clear()
        self._applied_pawn_tick.clear()
        self._pawn_events.clear()

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    @staticmethod
    def _delta_priority(row: Mapping[str, Any]) -> int:
        delta = str(row.get("delta_type") or "update").lower()
        if delta in ("delete", "leave"):
            return 0
        if delta == "create":
            return 1
        return 2

    def _drain_asof(self, target_tick: int) -> None:
        ready: list[tuple[int, int, int, int, str, dict[str, Any]]] = []

        if self._clock_events:
            kept_clock: list[tuple[int, int, dict[str, Any]]] = []
            for c_tick, c_seq, c_row in self._clock_events:
                if c_tick <= target_tick:
                    ready.append((c_tick, 0, 0, c_seq, "clock", c_row))
                else:
                    kept_clock.append((c_tick, c_seq, c_row))
            self._clock_events.clear()
            self._clock_events.extend(kept_clock)

        if self._pawn_events:
            kept_pawns: list[tuple[int, int, int, dict[str, Any]]] = []
            for p_tick, d_pri, p_seq, p_row in self._pawn_events:
                if p_tick <= target_tick:
                    ready.append((p_tick, 1, d_pri, p_seq, "pawn", p_row))
                else:
                    kept_pawns.append((p_tick, d_pri, p_seq, p_row))
            self._pawn_events.clear()
            self._pawn_events.extend(kept_pawns)

        if not ready:
            return
        ready.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        for ev_tick, _src_pri, _d_pri, _seq, kind, row in ready:
            if kind == "clock":
                if self._applied_clock_tick is not None and ev_tick < self._applied_clock_tick:
                    continue
                self.reconstructor._apply_clock_row(row)
                self._applied_clock_tick = ev_tick
            else:
                eidx = parse_optional_int(row.get("entity_index"))
                if eidx is not None:
                    prev_applied = self._applied_pawn_tick.get(eidx)
                    if prev_applied is not None and ev_tick < prev_applied:
                        continue
                    self._applied_pawn_tick[eidx] = ev_tick
                self.reconstructor._apply_entity_row(self.reconstructor.pawns, row)

    def apply_event(self, source: str, row: Mapping[str, Any]) -> None:
        """Apply a clock, controller (players), or pawn SSE message causally."""
        tick = parse_optional_int(row.get("tick"))
        if tick is None:
            return
        kind = str(source).strip().lower()
        if kind == "players":
            kind = "controller"
        if kind not in ("clock", "controller", "pawn"):
            raise ValueError(f"Unsupported event source: {source!r}")

        if kind == "clock":
            if self._applied_clock_tick is not None and tick < self._applied_clock_tick:
                return
            self._clock_events.append((tick, self._next_seq(), dict(row)))
            return

        if kind == "pawn":
            eidx = parse_optional_int(row.get("entity_index"))
            if eidx is not None:
                prev_applied = self._applied_pawn_tick.get(eidx)
                if prev_applied is not None and tick < prev_applied:
                    return
            self._pawn_events.append((tick, self._delta_priority(row), self._next_seq(), dict(row)))
            return

        # Controller stream is monotonic per stream; flush previous controller tick with its as-of state first.
        if self._last_controller_tick is not None and tick < self._last_controller_tick:
            return
        self._last_controller_tick = tick
        pending = self.reconstructor._pending_tick
        if pending is not None and tick > pending:
            self.commit_pending()

        self.reconstructor._pending_tick = tick
        self.reconstructor._apply_entity_row(self.reconstructor.controllers, row)

    def commit_pending(self) -> dict[str, Any] | None:
        """Commit the pending controller tick with all buffered as-of clock/pawn events <= tick."""
        pending = self.reconstructor._pending_tick
        if pending is not None:
            self._drain_asof(pending)
            self.reconstructor._commit_tick(pending)
            self.reconstructor._pending_tick = None
        return self.reconstructor.latest_snapshot

    def flush(self) -> list[dict[str, Any]]:
        """Commit any pending controller tick without pulling future pawn/clock ticks beyond it."""
        self.commit_pending()
        if self._last_controller_tick is not None:
            self._drain_asof(self._last_controller_tick)
        return list(self.reconstructor.samples)

    @property
    def last_controller_tick(self) -> int | None:
        return self._last_controller_tick

    def deferred_tail_info(self) -> dict[str, Any]:
        """Summarize buffered clock/pawn ticks strictly beyond the last observed controller tick."""
        cutoff = self._last_controller_tick
        clock_ticks = sorted({t for t, _seq, _row in self._clock_events if cutoff is None or t > cutoff})
        pawn_ticks = sorted({t for t, _dp, _seq, _row in self._pawn_events if cutoff is None or t > cutoff})
        deferred_ticks = sorted(set(clock_ticks) | set(pawn_ticks))
        event_count = sum(1 for t, _seq, _row in self._clock_events if cutoff is None or t > cutoff) + sum(
            1 for t, _dp, _seq, _row in self._pawn_events if cutoff is None or t > cutoff
        )
        reason: str | None = None
        if deferred_ticks:
            preview = deferred_ticks if len(deferred_ticks) <= 5 else [*deferred_ticks[:5], "..."]
            if cutoff is None:
                reason = (
                    f"Deferred {len(deferred_ticks)} clock/pawn tick(s) {preview} because no controller "
                    "tick has been observed yet."
                )
            else:
                reason = (
                    f"Deferred {len(deferred_ticks)} clock/pawn tail tick(s) {preview} beyond last observed "
                    f"controller tick {cutoff}; streaming tracker cannot finalize frames without a controller "
                    "observation at or beyond those ticks."
                )
        return {
            "last_controller_tick": cutoff,
            "deferred_clock_ticks": clock_ticks,
            "deferred_pawn_ticks": pawn_ticks,
            "deferred_ticks": deferred_ticks,
            "deferred_event_count": event_count,
            "reason": reason,
        }

    @property
    def latest_snapshot(self) -> dict[str, Any] | None:
        return self.reconstructor.latest_snapshot

    @property
    def samples(self) -> list[dict[str, Any]]:
        return self.reconstructor.samples


def _stale_controller_slots(sample: Mapping[str, Any] | None) -> list[int]:
    if not isinstance(sample, Mapping):
        return []
    slots: list[int] = []
    for p in sample.get("players") or ():
        if isinstance(p, Mapping) and p.get("controller_stale") is True:
            slot = parse_optional_int(p.get("slot"))
            if slot is not None:
                slots.append(slot)
    return sorted(slots)


def _finite_float(value: Any, *, digits: int = 6) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    fval = float(value)
    return round(fval, digits) if math.isfinite(fval) else None


def _clean_reason_list(raw: Any) -> list[str]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        return []
    return [str(item).strip() for item in raw if item is not None and str(item).strip()]


def _build_evaluation_summary(manifest: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """Extract compact held-out evaluation metadata from ``model_manifest.json`` (never reads 55MB receipt)."""
    if not isinstance(manifest, Mapping):
        return None
    va = manifest.get("validity_assessment")
    mts = manifest.get("measured_test_summary")
    if not isinstance(va, Mapping) and not isinstance(mts, Mapping):
        return None
    va = va if isinstance(va, Mapping) else {}
    mts = mts if isinstance(mts, Mapping) else {}
    overall = mts.get("full_calibrated_overall") if isinstance(mts.get("full_calibrated_overall"), Mapping) else {}
    match_bal = overall.get("match_balanced") if isinstance(overall.get("match_balanced"), Mapping) else {}
    paired = overall.get("paired_delta_vs_ref") if isinstance(overall.get("paired_delta_vs_ref"), Mapping) else {}
    raw_bands = mts.get("test_time_band_unique_matches")
    if not isinstance(raw_bands, Mapping):
        raw_bands = va.get("test_time_band_unique_matches")
    band_counts: dict[str, int] = {}
    if isinstance(raw_bands, Mapping):
        for band, count in raw_bands.items():
            parsed = parse_optional_int(count)
            if parsed is not None:
                band_counts[str(band)] = parsed

    beats_prior = va.get("measured_test_beats_class_prior")
    beats_soul = va.get("measured_test_beats_soul_lead_logistic")
    return {
        "final_test_evaluated": bool(manifest.get("final_test_evaluated", bool(va or mts))),
        "production_approved": bool(manifest.get("production_approved", False)),
        "release_status": str(va.get("release_status") or manifest.get("release_status") or "") or None,
        "unique_match_count": parse_optional_int(mts.get("unique_match_count")),
        "row_count": parse_optional_int(mts.get("row_count")),
        "measured_test_beats_class_prior": beats_prior if isinstance(beats_prior, bool) else None,
        "measured_test_beats_soul_lead_logistic": beats_soul if isinstance(beats_soul, bool) else None,
        "match_balanced_brier": _finite_float(match_bal.get("brier")),
        "match_balanced_log_loss": _finite_float(match_bal.get("log_loss")),
        "match_balanced_auroc": _finite_float(match_bal.get("auroc")),
        "match_balanced_accuracy": _finite_float(match_bal.get("accuracy")),
        "paired_brier_delta_vs_ref": _finite_float(paired.get("brier_delta_match_balanced")),
        "test_time_band_unique_matches": band_counts,
        "blocking_reasons": _clean_reason_list(va.get("blocking_reasons")),
        "negative_results_and_caveats": _clean_reason_list(va.get("negative_results_and_caveats")),
    }


def _load_manifest_evaluation_summary(manifest_path: Path) -> dict[str, Any] | None:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return _build_evaluation_summary(manifest)


class LiveV2ModelManager:
    """Strictly gated loader and inference wrapper for ``live-v2/active-model.json``."""

    def __init__(
        self,
        *,
        active_model_path: Path | str | None = None,
        models_root: Path | str | None = None,
        allow_synthetic_for_tests: bool = False,
    ):
        self.active_model_path = Path(active_model_path) if active_model_path is not None else DEFAULT_ACTIVE_MODEL_PATH
        self.models_root = Path(models_root) if models_root is not None else DEFAULT_MODELS_ROOT
        self.allow_synthetic_for_tests = bool(allow_synthetic_for_tests)

        self._cached_sig: tuple[int, int] | None = None
        self._adapter: LiveV2ModelAdapter | None = None
        self._active_config: dict[str, Any] = {}
        self._load_status: str = "pending_training"
        self._load_reason: str = (
            "Live v2 continuous model is pending training and activation (live-v2/active-model.json not present)."
        )
        self._model_version: str | None = None
        self._release_status: str | None = None
        self._evaluation_summary: dict[str, Any] | None = None

    def reload(self, *, force: bool = False) -> None:
        if not self.active_model_path.exists():
            self._cached_sig = None
            self._adapter = None
            self._active_config = {}
            self._load_status = "pending_training"
            self._load_reason = (
                "Live v2 continuous model is pending training and activation (live-v2/active-model.json not present)."
            )
            self._model_version = None
            self._release_status = None
            self._evaluation_summary = None
            return

        try:
            stat = self.active_model_path.stat()
            sig = (stat.st_mtime_ns, stat.st_size)
        except OSError as exc:
            self._set_invalid(f"Could not stat active-model.json: {exc}")
            return

        if not force and sig == self._cached_sig and (self._adapter is not None or self._load_status != "pending_training"):
            return
        self._cached_sig = sig

        try:
            raw = json.loads(self.active_model_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self._set_invalid(f"Invalid active-model.json: {exc}")
            return
        if not isinstance(raw, Mapping):
            self._set_invalid("active-model.json must be a JSON object.")
            return
        if raw.get("active") is False:
            self._adapter = None
            self._active_config = dict(raw)
            self._load_status = "inactive"
            self._load_reason = str(raw.get("reason") or "Live v2 active model is disabled in active-model.json.")
            self._model_version = str(raw.get("version") or raw.get("version_dir") or "") or None
            self._release_status = None
            self._evaluation_summary = None
            return

        raw_dir = raw.get("version_dir")
        if not isinstance(raw_dir, str) or not raw_dir.strip():
            self._set_invalid("active-model.json is missing a local 'version_dir'.")
            return
        rel_path = Path(raw_dir.strip())
        if rel_path.is_absolute() or ".." in rel_path.parts:
            self._set_invalid("active-model.json version_dir must be a relative local path inside live-v2/models/.")
            return

        try:
            root_resolved = self.models_root.resolve()
            if rel_path.parts[:2] == ("live-v2", "models"):
                candidate_dir = (PROJECT / rel_path).resolve()
            elif rel_path.parts[:1] == ("models",):
                candidate_dir = (self.models_root.parent / rel_path).resolve()
            else:
                candidate_dir = (self.models_root / rel_path).resolve()
        except OSError as exc:
            self._set_invalid(f"Could not resolve active model directory: {exc}")
            return

        if candidate_dir == root_resolved or not candidate_dir.is_relative_to(root_resolved):
            self._set_invalid("active-model.json version_dir escapes live-v2/models/ workspace boundary.")
            return
        if not candidate_dir.is_dir():
            self._set_invalid(f"Active model directory does not exist: {raw_dir}")
            return

        bundle_name = str(raw.get("bundle_file") or "model_bundle.joblib")
        if Path(bundle_name).name != bundle_name:
            self._set_invalid("active-model.json bundle_file must be a plain filename.")
            return
        bundle_path = (candidate_dir / bundle_name).resolve()
        manifest_path = (candidate_dir / "model_manifest.json").resolve()
        if not bundle_path.is_relative_to(candidate_dir) or not bundle_path.is_file():
            self._set_invalid(f"Model bundle missing: {bundle_name}")
            return
        if not manifest_path.is_relative_to(candidate_dir) or not manifest_path.is_file():
            self._set_invalid("Verified model_manifest.json is missing for active model.")
            return

        try:
            adapter = LiveV2ModelAdapter.load(bundle_path, manifest_path=manifest_path, verify_manifest=True)
        except (BundleIntegrityError, ModelAdapterError, OSError, ValueError) as exc:
            self._set_invalid(f"Active model failed verification: {exc}")
            return

        if adapter.release_status == "synthetic_test_fixture_only" and not self.allow_synthetic_for_tests:
            self._adapter = None
            self._active_config = dict(raw)
            self._load_status = "rejected_synthetic"
            self._load_reason = "Synthetic test model bundles cannot be activated for live inference."
            self._model_version = adapter.model_version
            self._release_status = adapter.release_status
            self._evaluation_summary = None
            return

        eval_summary = _load_manifest_evaluation_summary(manifest_path)

        allow_experimental = bool(raw.get("allow_experimental", False))
        if adapter.release_status == "evaluated_experimental" and not allow_experimental:
            self._adapter = None
            self._active_config = dict(raw)
            self._load_status = "experimental_blocked"
            self._load_reason = (
                f"Model {adapter.model_version} has release_status='evaluated_experimental' "
                "and is not approved as a calibrated production candidate."
            )
            self._model_version = adapter.model_version
            self._release_status = adapter.release_status
            self._evaluation_summary = eval_summary
            return

        self._adapter = adapter
        self._active_config = dict(raw)
        self._load_status = "ready"
        self._load_reason = ""
        self._model_version = adapter.model_version
        self._release_status = adapter.release_status
        self._evaluation_summary = eval_summary

    def _set_invalid(self, reason: str) -> None:
        self._adapter = None
        self._active_config = {}
        self._load_status = "invalid_active_model"
        self._load_reason = reason
        self._model_version = None
        self._release_status = None
        self._evaluation_summary = None

    @property
    def adapter(self) -> LiveV2ModelAdapter | None:
        self.reload()
        return self._adapter

    def metadata(self) -> dict[str, Any]:
        self.reload()
        return {
            "loaded": self._adapter is not None,
            "status": self._load_status,
            "reason": self._load_reason or None,
            "model_version": self._model_version,
            "release_status": self._release_status,
            "qualification": self._qualification_label(),
            "evaluation_summary": copy.deepcopy(self._evaluation_summary),
        }

    def _qualification_label(self) -> str:
        if self._release_status == "evaluated_production_candidate":
            return "Calibrated production candidate"
        if self._release_status == "evaluated_experimental":
            return "Experimental (not production-approved)"
        if self._release_status:
            return self._release_status
        return "Not activated"

    def _blocked_payload(
        self,
        *,
        status: str,
        reason: str,
        coached_side: str,
        opponent_side: str,
        freshness: Mapping[str, Any],
        source_quality: Mapping[str, Any] | None,
        observed_seconds: float | None = None,
        coverage_status: str | None = None,
        time_coverage_status: str = "unassessed",
        group_availability: Mapping[str, Any] | None = None,
        diagnostics: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        adapter = self._adapter
        return {
            "available": False,
            "status": status,
            "reason": reason,
            "model_version": adapter.model_version if adapter else self._model_version,
            "release_status": adapter.release_status if adapter else self._release_status,
            "qualification": self._qualification_label(),
            "evaluation_summary": copy.deepcopy(self._evaluation_summary),
            "model_family": adapter.model_family if adapter else None,
            "candidate_id": adapter.candidate_id if adapter else None,
            "observed_seconds": observed_seconds,
            "time_band": None,
            "prob_team_a": None,
            "prob_team_b": None,
            "prob_team_a_uncalibrated": None,
            "team_a_name": TEAM_DISPLAY_NAMES[TEAM_A_KEY],
            "team_b_name": TEAM_DISPLAY_NAMES[TEAM_B_KEY],
            "coached_team": coached_side,
            "coached_team_name": TEAM_DISPLAY_NAMES[coached_side],
            "opponent_team": opponent_side,
            "opponent_team_name": TEAM_DISPLAY_NAMES[opponent_side],
            "prob_coached_team": None,
            "prob_opponent_team": None,
            "coverage_status": coverage_status or status,
            "time_coverage_status": time_coverage_status,
            "gate_reasons": [reason],
            "group_availability": dict(group_availability or {}),
            "diagnostics": dict(diagnostics or {}),
            "freshness": dict(freshness),
            "source_quality": dict(source_quality) if source_quality else None,
        }

    def predict(
        self,
        sample: Mapping[str, Any] | None,
        *,
        coached_team: str = TEAM_A_KEY,
        is_stale: bool = False,
        mode: str | None = None,
        received_age_seconds: float | None = None,
        source_quality: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Evaluate the continuous v2 model when active and verified; never feed stale DC core as fresh."""
        self.reload()
        coached_side = normalize_team_side(coached_team)
        opponent_side = TEAM_B_KEY if coached_side == TEAM_A_KEY else TEAM_A_KEY
        freshness = {
            "stale": bool(is_stale),
            "mode": mode,
            "received_age_seconds": round(received_age_seconds, 1) if received_age_seconds is not None else None,
            "spectator_delay_note": SPECTATOR_DELAY_NOTE,
        }

        if self._adapter is None:
            return self._blocked_payload(
                status=self._load_status,
                reason=self._load_reason,
                coached_side=coached_side,
                opponent_side=opponent_side,
                freshness=freshness,
                source_quality=source_quality,
                observed_seconds=sample.get("observed_seconds") if isinstance(sample, Mapping) else None,
                coverage_status="model_unavailable",
            )

        if not isinstance(sample, Mapping):
            return self._blocked_payload(
                status="waiting_telemetry",
                reason="Waiting for complete 12-player causal telemetry frame.",
                coached_side=coached_side,
                opponent_side=opponent_side,
                freshness=freshness,
                source_quality=source_quality,
                coverage_status="waiting_telemetry",
            )

        dc_slots = _stale_controller_slots(sample)
        cov = sample.get("feature_coverage") if isinstance(sample.get("feature_coverage"), Mapping) else {}
        dc_count = max(len(dc_slots), int(cov.get("disconnected_controller_count") or 0))
        if dc_count > 0:
            return self._blocked_payload(
                status="blocked_stale_core",
                reason=(
                    f"Mandatory core economy is stale/frozen for {dc_count} disconnected hero(es) "
                    "(connected_state != 0); suppressing prediction instead of feeding stale souls as fresh."
                ),
                coached_side=coached_side,
                opponent_side=opponent_side,
                freshness=freshness,
                source_quality=source_quality,
                observed_seconds=sample.get("observed_seconds"),
                coverage_status="blocked_stale_core",
                diagnostics={"disconnected_controller_count": dc_count, "disconnected_slots": dc_slots},
            )

        allow_partial = bool(self._active_config.get("allow_partial_optional_groups", False))
        try:
            result: PredictionResult = self._adapter.predict(
                sample,
                coached_team=coached_side,
                is_stale=bool(is_stale),
                allow_partial_optional_groups=allow_partial,
                strict_schema=True,
            )
        except ModelAdapterError as exc:
            return self._blocked_payload(
                status="blocked_validation",
                reason=f"Continuous model input validation failed: {exc}",
                coached_side=coached_side,
                opponent_side=opponent_side,
                freshness=freshness,
                source_quality=source_quality,
                observed_seconds=sample.get("observed_seconds"),
                coverage_status="blocked_validation",
            )

        payload = result.to_dict()
        payload["status"] = "available" if result.available else result.coverage_status
        payload["reason"] = None if result.available else (
            "; ".join(result.gate_reasons) if result.gate_reasons else result.coverage_status
        )
        payload["qualification"] = self._qualification_label()
        payload["evaluation_summary"] = copy.deepcopy(self._evaluation_summary)
        payload["freshness"] = freshness
        payload["source_quality"] = dict(source_quality) if source_quality else None
        return payload


class LiveRuntime:
    """Coordinated runtime manager for v2 semantics gating, causal tracking, and active model serving."""

    def __init__(
        self,
        *,
        semantics_path: Path | str | None = None,
        active_model_path: Path | str | None = None,
        models_root: Path | str | None = None,
        item_catalog_path: Path | str | None = None,
        allow_synthetic_for_tests: bool = False,
    ):
        self.semantics_path = Path(semantics_path) if semantics_path is not None else DEFAULT_VERIFIED_SEMANTICS_PATH
        self.item_catalog_path = Path(item_catalog_path) if item_catalog_path is not None else DEFAULT_ITEM_CATALOG_PATH
        self.model_manager = LiveV2ModelManager(
            active_model_path=active_model_path,
            models_root=models_root,
            allow_synthetic_for_tests=allow_synthetic_for_tests,
        )
        self.semantics_gate = load_verified_semantics(self.semantics_path)
        self.item_catalog, self.item_catalog_error = load_v2_item_catalog(self.item_catalog_path)

    def reload_on_connect(self) -> None:
        """Reload ``live-v2/audit/verified_semantics.json``, ``active-model.json``, and item catalog cleanly."""
        self.semantics_gate = load_verified_semantics(self.semantics_path)
        self.item_catalog, self.item_catalog_error = load_v2_item_catalog(self.item_catalog_path)
        self.model_manager.reload(force=True)

    def create_tracker(
        self,
        match_id: int,
        *,
        tick_rate: float = 64.0,
        time_origin: str = TIME_ORIGIN_SERVER_ABSOLUTE,
        require_in_progress_game_state: bool = False,
    ) -> LiveCausalTracker:
        return LiveCausalTracker(
            match_id,
            tick_rate=tick_rate,
            time_origin=time_origin,
            semantics_gate=self.semantics_gate,
            item_catalog=self.item_catalog,
            require_in_progress_game_state=require_in_progress_game_state,
        )

    def source_quality(
        self,
        *,
        v2_sample: Mapping[str, Any] | None = None,
        schema_info: Mapping[str, Any] | None = None,
        stream_status: Mapping[str, str] | None = None,
        mode: str | None = None,
    ) -> dict[str, Any]:
        """Return a readable, jargon-free source quality and capability summary for UI & receipts."""
        issues: list[str] = []
        if self.semantics_gate.reason:
            issues.append(self.semantics_gate.reason)
        if self.item_catalog_error:
            issues.append(self.item_catalog_error)
        if schema_info and schema_info.get("warning"):
            issues.append(str(schema_info["warning"]))
        if stream_status and stream_status.get("pawn") == "error":
            issues.append("Pawn live stream failed; hero alive/respawn timers stay unavailable.")

        coverage = v2_sample.get("feature_coverage") if isinstance(v2_sample, Mapping) else None
        dc_slots = _stale_controller_slots(v2_sample)
        dc_count = max(len(dc_slots), int(coverage.get("disconnected_controller_count") or 0)) if isinstance(coverage, Mapping) else len(dc_slots)
        core_economy_fresh = dc_count == 0
        if dc_count > 0:
            issues.insert(
                0,
                f"{dc_count} hero controller(s) disconnected (connected_state != 0); core souls/economy "
                "telemetry is frozen (stale), so primary model and active economy advice are suppressed.",
            )

        paused = bool(v2_sample.get("paused")) if isinstance(v2_sample, Mapping) else False
        if paused and self.semantics_gate.active_pause_dead_fail_closed:
            issues.append("Match is actively paused; dead/respawn timers remain fail-closed until unpaused.")

        if mode == "recorded" and isinstance(coverage, Mapping) and coverage.get("alive_verified_count", 0) == 0:
            issues.append("Historical playback fixture omits live death/inventory telemetry (shown as unavailable).")

        return {
            "mode": mode,
            "core_economy_fresh": core_economy_fresh,
            "disconnected_controller_count": dc_count,
            "disconnected_slots": dc_slots,
            "semantics": self.semantics_gate.to_summary(),
            "model": self.model_manager.metadata(),
            "item_catalog_ready": self.item_catalog is not None,
            "schema_streams": list(schema_info.get("streams", [])) if schema_info else [],
            "coverage": dict(coverage) if isinstance(coverage, Mapping) else None,
            "issues": issues,
        }

    def predict(
        self,
        *,
        sample: Mapping[str, Any] | None,
        coached_team: str,
        is_stale: bool,
        mode: str | None = None,
        received_age_seconds: float | None = None,
        schema_info: Mapping[str, Any] | None = None,
        stream_status: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        quality = self.source_quality(
            v2_sample=sample,
            schema_info=schema_info,
            stream_status=stream_status,
            mode=mode,
        )
        return self.model_manager.predict(
            sample,
            coached_team=coached_team,
            is_stale=is_stale,
            mode=mode,
            received_age_seconds=received_age_seconds,
            source_quality=quality,
        )


def merge_aligned_v2_telemetry(
    v1_snapshot: Mapping[str, Any] | None,
    v2_snapshot: Mapping[str, Any] | None,
    *,
    max_time_skew_s: float = 10.0,
) -> dict[str, Any] | None:
    """Overlay verified v2 player telemetry onto a complete v1 snapshot ONLY when identity-and-time aligned.

    Never mutates inputs, never drops dead/DC players, and never mixes future (``v2_tick > v1_tick``)
    or stale metadata into an earlier core frame.
    """
    if not isinstance(v1_snapshot, Mapping):
        return None

    merged = copy.deepcopy(dict(v1_snapshot))
    if not isinstance(v2_snapshot, Mapping):
        return merged
    if v2_snapshot.get("match_id") != merged.get("match_id"):
        return merged

    v1_tick = parse_optional_int(merged.get("tick"))
    v2_tick = parse_optional_int(v2_snapshot.get("tick"))
    if v1_tick is not None and v2_tick is not None and v2_tick > v1_tick:
        return merged

    v1_obs = merged.get("observed_seconds")
    v2_obs = v2_snapshot.get("observed_seconds")
    if isinstance(v1_obs, (int, float)) and isinstance(v2_obs, (int, float)):
        if v2_obs > float(v1_obs) + 1e-6 or abs(float(v1_obs) - float(v2_obs)) > max_time_skew_s:
            return merged

    v2_by_slot = {
        p.get("slot"): p for p in (v2_snapshot.get("players") or ()) if isinstance(p, Mapping)
    }
    for player in merged.get("players") or ():
        v2_p = v2_by_slot.get(player.get("slot"))
        if not v2_p:
            continue
        if v2_p.get("team") != player.get("team") or v2_p.get("hero_id") != player.get("hero_id"):
            continue
        for key in ("alive", "respawn_remaining_s", "unspent_souls", "connected_state", "controller_stale"):
            if key in v2_p:
                player[key] = v2_p[key]
        if isinstance(v2_p.get("inventory"), Mapping):
            player["inventory"] = copy.deepcopy(dict(v2_p["inventory"]))
        if isinstance(v2_p.get("life"), Mapping):
            player["life"] = copy.deepcopy(dict(v2_p["life"]))
    if isinstance(v2_snapshot.get("feature_coverage"), Mapping):
        merged["feature_coverage"] = dict(v2_snapshot["feature_coverage"])
    return merged


def replay_cached_live_capture(
    capture_dir: Path | str,
    *,
    match_id: int = 139698672,
    semantics_path: Path | str | None = None,
    catalog_path: Path | str | None = None,
    audit_post_pause_spec: bool = False,
) -> dict[str, Any]:
    """Offline cache-based tracker vs CausalMatchReconstructor parity check (zero network calls).

    When ``audit_post_pause_spec=True`` and no published manifest exists, applies an explicit
    audit-only post-pause TimingSemanticsSpec + connected m_vecUpgrades spec matching the
    completed-game proof; never claims production manifest publication or model training.
    """
    cdir = Path(capture_dir)
    clock_rows = json.loads((cdir / "clock.json").read_text(encoding="utf-8")).get("rows") or []
    pawn_rows = json.loads((cdir / "pawn.json").read_text(encoding="utf-8")).get("rows") or []
    ctrl_rows = json.loads((cdir / "controller.json").read_text(encoding="utf-8")).get("rows") or []

    gate = load_verified_semantics(semantics_path)
    audit_only_override = False
    if audit_post_pause_spec and not gate.loaded:
        audit_only_override = True
        gate = VerifiedSemanticsGate(
            loaded=False,
            reason="Audit-only offline replay override (not a published production manifest).",
            source_path=gate.source_path,
            timing_spec=TimingSemanticsSpec(
                verified=True,
                source_reference="offline_audit_replay_only",
                alive_life_states=frozenset({0}),
                dead_life_states=frozenset({2}),
                respawn_time_basis="paused_adjusted_server_time",
                require_unpaused=False,
                fail_closed_dead_while_paused=True,
            ),
            controller_upgrades_spec=ControllerUpgradesSpec(
                verified=True,
                source_reference="offline_audit_replay_only",
                element_width=8,
                require_connected=True,
            ),
            gold_is_verified_unspent=False,
            post_pause_verified=True,
            active_pause_dead_fail_closed=True,
        )

    item_cat, _err = load_v2_item_catalog(catalog_path)
    tracker = LiveCausalTracker(
        match_id,
        tick_rate=64.0,
        time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
        semantics_gate=gate,
        item_catalog=item_cat,
        require_in_progress_game_state=True,
    )

    events: list[tuple[int, int, int, int, str, Mapping[str, Any]]] = []
    delta_pri = {"delete": 0, "leave": 0, "create": 1, "update": 2}
    for idx, row in enumerate(clock_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 0, 0, idx, "clock", row))
    for idx, row in enumerate(pawn_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 1, delta_pri.get(str(row.get("delta_type") or "update").lower(), 2), idx, "pawn", row))
    for idx, row in enumerate(ctrl_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 2, delta_pri.get(str(row.get("delta_type") or "update").lower(), 2), idx, "controller", row))
    events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    for _t, _sp, _dp, _idx, src, row in events:
        tracker.apply_event(src, row)
    tracker_samples = tracker.flush()

    batch_recon = CausalMatchReconstructor(
        match_id,
        tick_rate=64.0,
        time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
        gold_is_verified_unspent=gate.gold_is_verified_unspent,
        require_in_progress_game_state=True,
        timing_spec=gate.timing_spec,
        controller_upgrades_spec=gate.controller_upgrades_spec,
        item_catalog=item_cat,
    )
    batch_samples = batch_recon.replay_tables(
        clock_rows=clock_rows,
        controller_rows=ctrl_rows,
        pawn_rows=pawn_rows,
    )

    tracker_by_tick = {s["tick"]: s for s in tracker_samples}
    batch_by_tick = {s["tick"]: s for s in batch_samples}
    tracker_ticks = [s["tick"] for s in tracker_samples]
    batch_ticks = [s["tick"] for s in batch_samples]
    tracker_only_ticks = [t for t in tracker_ticks if t not in batch_by_tick]
    batch_only_ticks = [t for t in batch_ticks if t not in tracker_by_tick]
    common_ticks = [t for t in tracker_ticks if t in batch_by_tick]
    common_mismatched_ticks = [
        t
        for t in common_ticks
        if (
            tracker_by_tick[t]["observed_seconds"] != batch_by_tick[t]["observed_seconds"]
            or tracker_by_tick[t]["features"] != batch_by_tick[t]["features"]
        )
    ]
    common_finalized_parity = (
        len(common_ticks) > 0
        and not tracker_only_ticks
        and not common_mismatched_ticks
    )

    tail_info = tracker.deferred_tail_info()
    last_ctrl_tick = tail_info["last_controller_tick"]
    deferred_set = set(tail_info["deferred_ticks"])
    unexplained_batch_only_ticks = [
        t
        for t in batch_only_ticks
        if last_ctrl_tick is None or t <= last_ctrl_tick or t not in deferred_set
    ]
    deferred_tail_beyond_controller = bool(batch_only_ticks) and not unexplained_batch_only_ticks

    deferred_tail_reason: str | None = None
    if batch_only_ticks:
        if deferred_tail_beyond_controller:
            deferred_tail_reason = (
                f"Batch comparator emitted {len(batch_only_ticks)} tail tick(s) {batch_only_ticks} beyond "
                f"last observed controller tick {last_ctrl_tick} from buffered clock/pawn updates; "
                "LiveCausalTracker intentionally defers tail updates past the final controller tick without "
                "a controller observation at or beyond those ticks."
            )
        else:
            deferred_tail_reason = (
                f"Batch comparator emitted non-tail or unexplained tick(s) {unexplained_batch_only_ticks} "
                f"(last_controller_tick={last_ctrl_tick})."
            )
    elif tail_info["reason"]:
        deferred_tail_reason = tail_info["reason"]

    exact_parity = (
        len(tracker_samples) == len(batch_samples)
        and not tracker_only_ticks
        and not batch_only_ticks
        and not common_mismatched_ticks
    )
    last_cov = tracker_samples[-1].get("feature_coverage") if tracker_samples else None
    return {
        "match_id": match_id,
        "audit_only_override": audit_only_override,
        "gold_is_verified_unspent": gate.gold_is_verified_unspent,
        "tracker_sample_count": len(tracker_samples),
        "batch_sample_count": len(batch_samples),
        "common_tick_count": len(common_ticks),
        "different_common_tick_count": len(common_mismatched_ticks),
        "tracker_only_ticks": tracker_only_ticks,
        "batch_only_ticks": batch_only_ticks,
        "exact_feature_parity": exact_parity,
        "common_finalized_parity": common_finalized_parity,
        "last_controller_tick": last_ctrl_tick,
        "deferred_tail_ticks": tail_info["deferred_ticks"],
        "deferred_tail_beyond_controller": deferred_tail_beyond_controller,
        "unexplained_batch_only_ticks": unexplained_batch_only_ticks,
        "deferred_tail_reason": deferred_tail_reason,
        "first_observed_s": tracker_samples[0]["observed_seconds"] if tracker_samples else None,
        "last_observed_s": tracker_samples[-1]["observed_seconds"] if tracker_samples else None,
        "batch_last_observed_s": batch_samples[-1]["observed_seconds"] if batch_samples else None,
        "unspent_souls_verified_count_last": (
            last_cov.get("unspent_souls_verified_count") if isinstance(last_cov, Mapping) else None
        ),
        "all12_every_sample": all(len(s.get("players") or ()) == 12 for s in tracker_samples),
        "model_prediction_verified": False,
    }


__all__ = [
    "LiveCausalTracker",
    "LiveRuntime",
    "LiveV2ModelManager",
    "SPECTATOR_DELAY_NOTE",
    "VerifiedSemanticsGate",
    "load_v2_item_catalog",
    "load_verified_semantics",
    "merge_aligned_v2_telemetry",
    "replay_cached_live_capture",
]
