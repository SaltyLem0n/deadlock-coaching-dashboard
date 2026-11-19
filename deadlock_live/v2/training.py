"""Offline time-aware Live v2 model trainer, protocol freezer, calibrator, and final-test evaluator.

Design invariants:
- No autotraining, network calls, or file writes on import.
- Standalone module CLI: ``python -m deadlock_live.v2.training {freeze|fit|finalize|reproduce|train}``.
  Does NOT mutate ``deadlock_live/cli.py`` or any protected artifact under ``models/``, ``model/``,
  ``data/``, or ``examples/``.
- Strict causal match eligibility: Ranked + Normal + TeamWin + 12 players with 12 distinct slots
  (6 Team0 / 6 Team1) + 12 verified distinct accounts + completed before retrieval. Includes short
  games (<20 minutes); NO >20m survival filter. Labels come ONLY from completed ``winning_team``.
- Match-grouped chronological split: 60% fit / 10% tune / 10% calibrate / 20% final test with
  explicit boundary timestamp tie handling and frozen dataset/protocol/feature/source hashes BEFORE
  any final-test evaluation.
- Fail-closed semantics verification manifest gate for required feature groups (including
  ``death_respawn`` and ``inventory_unspent``); fail closed if missing, all-null, or lacking usable
  variation, or on candidate checkpoint reuse. Never imputes unknown inventory as zero.
- Exact candidate grid: LR C in {0.1, 1.0, 10.0} (fit-only median + missing indicators + scaling)
  and HGB max_leaf_nodes in {15, 31}, max_iter=200, learning_rate=0.05, l2_regularization=1.0,
  early_stopping=False, seed=42 (fit-only native-NaN + missing indicators).
- Match-balanced sample weights ``1 / n_frames_in_match`` for training, selection, calibration,
  and primary evaluation; both match-balanced and row-weighted metrics are reported everywhere.
- Separate sigmoid calibration fitted strictly on the ``calibrate`` partition (never CV or test).
- Final test is evaluated ONCE as a single frozen routine; reruns are blocked unless invoked via
  strict deterministic reproduction checking the exact same protocol/dataset/code hashes.
"""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

import joblib
import numpy as np
from scipy.optimize import minimize
from scipy.special import expit
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

from .budget import DEFAULT_LIVE_V2_ROOT, PROJECT, atomic_write_bytes, atomic_write_json, utc_now
from .decoding import parse_optional_bool, parse_optional_int
from .model import (
    ALLOWLIST_FEATURE_SET,
    CoveragePolicy,
    FEATURE_GROUPS,
    FULL_FEATURE_ORDER,
    FeatureValidationError,
    FitOnlyPreprocessor,
    LiveV2ModelAdapter,
    MANDATORY_CORE_FEATURES,
    METADATA_TEAM_SIDES,
    MODEL_SCHEMA_VERSION,
    PREPROCESSOR_MODE_HGB,
    PREPROCESSOR_MODE_LR,
    REQUIRED_FEATURE_GROUPS,
    SigmoidCalibrator,
    TEAM_A_KEY,
    TEAM_B_KEY,
    TEAM_DISPLAY_NAMES,
    TIME_BANDS,
    TIME_BAND_NAMES,
    assemble_causal_features,
    canonical_json_sha256,
    extract_positive_class_proba,
    feature_schema_descriptor,
    file_sha256,
    json_safe,
    time_band_for_seconds,
)

PROTOCOL_SCHEMA_VERSION = "live-v2-training-protocol-1"
SEMANTICS_SCHEMA_VERSION = "live-v2-semantics-1"
PRODUCTION_MIN_UNIQUE_MATCHES = 500
DEFAULT_SPLIT_RATIOS: tuple[float, float, float, float] = (0.60, 0.10, 0.10, 0.20)
DEFAULT_SEED = 42
DEFAULT_BOOTSTRAP_REPLICATES = 1000
TUNE_TIE_TOLERANCE = 1e-12
REPRODUCTION_MAX_ABS_TOL = 1e-10

DEFAULT_MODELS_ROOT = DEFAULT_LIVE_V2_ROOT / "models"
PROTECTED_REPO_DIRS: tuple[Path, ...] = (
    PROJECT / "models",
    PROJECT / "model",
    PROJECT / "data",
    PROJECT / "examples",
)
IGNORED_MANIFEST_FILENAMES: frozenset[str] = frozenset({
    "pilot_manifest.json",
    "pilot_dry_run.json",
    "dataset_manifest.json",
    "frozen_protocol.json",
    "verified_semantics.json",
    "model_manifest.json",
    "candidate_selection.json",
    "final_test_receipt.json",
    "reproduction_receipt.json",
})
CODE_SOURCE_RELPATHS: tuple[str, ...] = (
    "deadlock_live/v2/model.py",
    "deadlock_live/v2/training.py",
    "deadlock_live/v2/historical.py",
    "deadlock_live/v2/decoding.py",
)
VERIFIED_CLOCK_BASES: frozenset[str] = frozenset({
    "server_time_seconds",
    "paused_adjusted_server_time",
    "match_elapsed_seconds",
    "remaining_seconds",
})
PII_FORBIDDEN_KEYS: frozenset[str] = frozenset({
    "account_id",
    "steam_id",
    "steamid",
    "player_name",
    "persona",
    "persona_name",
})


class TrainingError(RuntimeError):
    """Base error for Live v2 offline training and evaluation."""


class TrainingDataError(TrainingError, ValueError):
    """Raised when dataset files, metadata, labels, or splits violate causal protocol rules."""


class InsufficientDataError(TrainingDataError):
    """Raised when eligible unique match count is below the required production minimum."""


class SemanticsVerificationError(TrainingError):
    """Raised when the verified semantics manifest is missing, malformed, or unverified."""


class FeatureVerificationError(TrainingError):
    """Raised when required feature groups are missing, all-null, or lack usable variation."""


class CheckpointReuseError(TrainingError):
    """Raised when a versioned output folder already contains candidate or bundle artifacts."""


class FinalTestAlreadyEvaluatedError(TrainingError):
    """Raised when attempting to re-evaluate final test without strict reproduction mode."""


class ProtocolMismatchError(TrainingError):
    """Raised when frozen dataset, split, feature, semantics, or source hashes do not match."""


class ProtectedPathError(TrainingError):
    """Raised when an output path targets a protected directory or escapes ``live-v2/``."""


def _parse_utc_iso(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        try:
            return datetime.fromtimestamp(float(raw), UTC)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _is_relative_to(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def validate_version_output_dir(
    version_dir: Path | str,
    *,
    allow_external_temp: bool = False,
) -> Path:
    """Enforce that versioned training outputs live under ``live-v2/`` and never touch protected dirs."""
    resolved = Path(version_dir).resolve()
    for protected in PROTECTED_REPO_DIRS:
        if _is_relative_to(resolved, protected):
            raise ProtectedPathError(
                f"Refusing to write into protected artifact directory: {resolved}"
            )
    if "ict 324" in str(resolved).lower():
        raise ProtectedPathError(f"Refusing to write into read-only ICT 324 source path: {resolved}")
    if not allow_external_temp and not _is_relative_to(resolved, DEFAULT_LIVE_V2_ROOT):
        raise ProtectedPathError(
            f"Production model artifacts must live inside {DEFAULT_LIVE_V2_ROOT}; got {resolved}"
        )
    return resolved


def compute_code_source_hashes() -> dict[str, str]:
    """Hash authoritative Live v2 Python source modules for protocol freezing and reproduction."""
    hashes: dict[str, str] = {}
    for rel in CODE_SOURCE_RELPATHS:
        full_path = PROJECT / rel
        if not full_path.exists():
            raise ProtocolMismatchError(f"Expected authoritative source file not found: {full_path}")
        hashes[rel] = file_sha256(full_path)
    return hashes


@dataclass(frozen=True)
class SemanticsVerificationManifest:
    """Validated semantics manifest proving verified decoding of all required feature groups."""

    schema_version: str
    verified_at_utc: str
    synthetic_fixture: bool
    groups: dict[str, dict[str, Any]]
    raw_payload: dict[str, Any]
    canonical_hash: str
    source_path: str | None = None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "verified_at_utc": self.verified_at_utc,
            "synthetic_fixture": self.synthetic_fixture,
            "canonical_hash": self.canonical_hash,
            "source_path": self.source_path,
            "groups": {
                name: {
                    "verified": bool(spec["verified"]),
                    "verification_status": spec["verification_status"],
                    "source_reference": spec["source_reference"],
                    "clock_basis": spec.get("clock_basis"),
                    "slot_positions_available": spec.get("slot_positions_available"),
                    "empirical_proof": spec["empirical_proof"],
                }
                for name, spec in self.groups.items()
            },
        }


def load_and_validate_semantics_manifest(
    manifest_or_path: Path | str | Mapping[str, Any],
    *,
    allow_synthetic_fixture: bool = False,
) -> SemanticsVerificationManifest:
    """Load and strictly validate a semantics verification manifest; fail closed on any gap."""
    source_path: str | None = None
    if isinstance(manifest_or_path, (str, Path)):
        path = Path(manifest_or_path)
        source_path = str(path)
        if not path.exists() or not path.is_file():
            raise SemanticsVerificationError(
                f"Required verified semantics manifest not found: {path}. "
                "Cannot train until new feature group semantics have empirical source/proof."
            )
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise SemanticsVerificationError(f"Failed to parse semantics manifest {path}: {exc}") from exc
    elif isinstance(manifest_or_path, Mapping):
        raw = dict(manifest_or_path)
    else:
        raise SemanticsVerificationError(
            f"semantics_manifest must be a file path or mapping, got {type(manifest_or_path).__name__}"
        )

    if not isinstance(raw, Mapping):
        raise SemanticsVerificationError("Semantics manifest top-level JSON must be an object")

    schema_version = str(raw.get("schema_version") or "").strip()
    if schema_version != SEMANTICS_SCHEMA_VERSION:
        raise SemanticsVerificationError(
            f"Unsupported semantics manifest schema_version={schema_version!r} "
            f"(expected {SEMANTICS_SCHEMA_VERSION!r})"
        )

    verified_at = _parse_utc_iso(raw.get("verified_at_utc"))
    if verified_at is None:
        raise SemanticsVerificationError("Semantics manifest missing valid ISO UTC verified_at_utc")

    synthetic_fixture = raw.get("synthetic_fixture")
    if type(synthetic_fixture) is not bool:
        raise SemanticsVerificationError("Semantics manifest must explicitly set boolean 'synthetic_fixture'")
    if synthetic_fixture and not allow_synthetic_fixture:
        raise SemanticsVerificationError(
            "Refusing to use a synthetic_fixture semantics manifest in production training"
        )

    groups_raw = raw.get("groups")
    if not isinstance(groups_raw, Mapping):
        raise SemanticsVerificationError("Semantics manifest missing 'groups' mapping")

    validated_groups: dict[str, dict[str, Any]] = {}
    for group_name in REQUIRED_FEATURE_GROUPS:
        entry = groups_raw.get(group_name)
        if not isinstance(entry, Mapping):
            raise SemanticsVerificationError(
                f"Semantics manifest missing required feature group {group_name!r}"
            )
        if entry.get("verified") is not True:
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} is not marked verified=true in semantics manifest"
            )
        status = str(entry.get("verification_status") or "").strip().lower()
        if status != "verified":
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} has verification_status={status!r}; expected 'verified'"
            )
        source_ref = str(entry.get("source_reference") or "").strip()
        if not source_ref:
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} missing non-empty 'source_reference'"
            )
        proof = entry.get("empirical_proof")
        if not isinstance(proof, Mapping) or not proof:
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} missing non-empty 'empirical_proof' object"
            )
        proof_summary = str(proof.get("proof_summary") or "").strip()
        verified_fields = proof.get("verified_fields")
        if not proof_summary:
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} empirical_proof missing 'proof_summary'"
            )
        if not isinstance(verified_fields, list) or not verified_fields or not all(
            isinstance(f, str) and f.strip() for f in verified_fields
        ):
            raise SemanticsVerificationError(
                f"Feature group {group_name!r} empirical_proof missing non-empty 'verified_fields' list"
            )

        if group_name == "death_respawn":
            clock_basis = str(entry.get("clock_basis") or "").strip()
            if clock_basis not in VERIFIED_CLOCK_BASES:
                raise SemanticsVerificationError(
                    f"death_respawn requires verified clock_basis in {sorted(VERIFIED_CLOCK_BASES)}, "
                    f"got {clock_basis!r}"
                )
            life_map = entry.get("life_state_mapping")
            if not isinstance(life_map, Mapping) or not life_map:
                raise SemanticsVerificationError(
                    "death_respawn requires non-empty 'life_state_mapping' documenting alive/dead values"
                )

        if group_name == "inventory_unspent":
            inv_enc = entry.get("inventory_encoding")
            if not isinstance(inv_enc, Mapping) or not inv_enc:
                raise SemanticsVerificationError(
                    "inventory_unspent requires non-empty 'inventory_encoding' proof metadata"
                )
            if type(entry.get("slot_positions_available")) is not bool:
                raise SemanticsVerificationError(
                    "inventory_unspent must explicitly specify boolean 'slot_positions_available'"
                )

        validated_groups[group_name] = dict(entry)

    canonical_payload = json_safe(dict(raw))
    return SemanticsVerificationManifest(
        schema_version=schema_version,
        verified_at_utc=verified_at.isoformat(),
        synthetic_fixture=synthetic_fixture,
        groups=validated_groups,
        raw_payload=canonical_payload,
        canonical_hash=canonical_json_sha256(canonical_payload),
        source_path=source_path,
    )


@dataclass(frozen=True)
class MatchRecord:
    """Sanitized eligible completed ranked match with validated causal 5-second feature rows."""

    match_id: int
    start_time_utc: str
    start_epoch_s: float
    duration_s: int
    winning_team: str
    team_a_win: int
    source_file: str
    source_sha256: str
    version_info: dict[str, Any]
    average_badge: Any
    observed_seconds: tuple[float, ...]
    time_bands: tuple[str, ...]
    feature_matrix: np.ndarray  # shape (n_samples, len(FULL_FEATURE_ORDER)), float64 with np.nan

    @property
    def sample_count(self) -> int:
        return int(self.feature_matrix.shape[0])


@dataclass(frozen=True)
class SplitData:
    """Materialized numpy arrays and weights for one chronological partition."""

    split_name: str
    feature_order: tuple[str, ...]
    X: np.ndarray
    y: np.ndarray
    match_ids: np.ndarray
    observed_seconds: np.ndarray
    time_bands: tuple[str, ...]
    weights_match_balanced: np.ndarray
    weights_row: np.ndarray
    unique_match_ids: tuple[int, ...]

    @property
    def n_rows(self) -> int:
        return int(self.y.shape[0])

    @property
    def n_unique_matches(self) -> int:
        return len(self.unique_match_ids)


@dataclass(frozen=True)
class CausalDataset:
    """Loaded sanitized dataset of eligible completed ranked matches and causal samples."""

    dataset_dir: str
    matches: tuple[MatchRecord, ...]
    rejected_matches: tuple[dict[str, Any], ...]
    dataset_files_hash: str
    file_hashes: dict[str, str]
    source_patches: dict[str, int]
    short_game_count_lt_20m: int
    long_game_count_ge_20m: int
    total_samples: int
    sampling_spacing_summary: dict[str, Any]

    @property
    def n_unique_matches(self) -> int:
        return len(self.matches)

    def matches_by_id(self) -> dict[int, MatchRecord]:
        return {m.match_id: m for m in self.matches}

    def build_split_data(
        self,
        split_name: str,
        match_ids: Sequence[int],
        feature_order: Sequence[str] = FULL_FEATURE_ORDER,
    ) -> SplitData:
        """Assemble feature matrix, labels, and exact ``1 / n_frames`` match-balanced weights."""
        col_indices = [FULL_FEATURE_ORDER.index(col) for col in feature_order]
        lookup = self.matches_by_id()
        selected_matches = [lookup[int(mid)] for mid in match_ids]
        if not selected_matches:
            raise TrainingDataError(f"Split {split_name!r} has 0 matches")

        X_parts: list[np.ndarray] = []
        y_parts: list[np.ndarray] = []
        mid_parts: list[np.ndarray] = []
        obs_parts: list[np.ndarray] = []
        band_parts: list[str] = []
        w_mb_parts: list[np.ndarray] = []

        for match in selected_matches:
            n_frames = match.sample_count
            X_parts.append(match.feature_matrix[:, col_indices])
            y_parts.append(np.full(n_frames, match.team_a_win, dtype=np.int64))
            mid_parts.append(np.full(n_frames, match.match_id, dtype=np.int64))
            obs_parts.append(np.asarray(match.observed_seconds, dtype=np.float64))
            band_parts.extend(match.time_bands)
            w_mb_parts.append(np.full(n_frames, 1.0 / float(n_frames), dtype=np.float64))

        X = np.vstack(X_parts).astype(np.float64, copy=False)
        y = np.concatenate(y_parts)
        mids = np.concatenate(mid_parts)
        obs = np.concatenate(obs_parts)
        w_mb = np.concatenate(w_mb_parts)
        w_row = np.ones(y.shape[0], dtype=np.float64)

        return SplitData(
            split_name=split_name,
            feature_order=tuple(feature_order),
            X=X,
            y=y,
            match_ids=mids,
            observed_seconds=obs,
            time_bands=tuple(band_parts),
            weights_match_balanced=w_mb,
            weights_row=w_row,
            unique_match_ids=tuple(m.match_id for m in selected_matches),
        )


def _check_no_pii_in_metadata(metadata: Mapping[str, Any]) -> str | None:
    for key in metadata.keys():
        if str(key).strip().lower() in PII_FORBIDDEN_KEYS:
            return f"Unsanitized PII field {key!r} found in match metadata"
    players = metadata.get("players") or []
    for p in players:
        if isinstance(p, Mapping):
            for key in p.keys():
                if str(key).strip().lower() in PII_FORBIDDEN_KEYS:
                    return f"Unsanitized PII field {key!r} found in metadata.players"
    return None


def _validate_completed_ranked_metadata(metadata: Mapping[str, Any]) -> tuple[int, datetime, int, str, int] | str:
    """Validate strict Ranked + Normal + TeamWin + 12 distinct slots/accounts (NO >20m filter)."""
    pii_err = _check_no_pii_in_metadata(metadata)
    if pii_err is not None:
        return pii_err

    match_id = parse_optional_int(metadata.get("match_id"))
    if match_id is None or match_id <= 0:
        return "Missing or invalid match_id"
    if metadata.get("match_mode") != "Ranked":
        return f"Non-ranked match_mode: {metadata.get('match_mode')!r}"
    if metadata.get("game_mode") != "Normal":
        return f"Non-normal game_mode: {metadata.get('game_mode')!r}"
    if metadata.get("match_outcome") != "TeamWin":
        return f"Non-TeamWin match_outcome: {metadata.get('match_outcome')!r}"
    if parse_optional_bool(metadata.get("not_scored")) is True:
        return "Match marked not_scored"

    winning_team = metadata.get("winning_team")
    if winning_team not in METADATA_TEAM_SIDES:
        return f"Missing or invalid completed winning_team: {winning_team!r}"
    derived_label = 1 if winning_team == "Team0" else 0
    explicit_label = metadata.get("team_a_win")
    if explicit_label is not None and explicit_label != derived_label:
        return f"Label mismatch: winning_team={winning_team!r} implies {derived_label}, got team_a_win={explicit_label!r}"

    duration_s = parse_optional_int(metadata.get("duration_s"))
    if duration_s is None or duration_s <= 0:
        return f"Invalid or non-positive duration_s: {metadata.get('duration_s')!r}"

    start_dt = _parse_utc_iso(metadata.get("start_time_utc") or metadata.get("start_time"))
    retrieved_dt = _parse_utc_iso(metadata.get("retrieved_at_utc"))
    if start_dt is None or retrieved_dt is None:
        return "Missing or invalid start_time_utc or retrieved_at_utc"
    if start_dt + timedelta(seconds=duration_s) > retrieved_dt:
        return "Match completion could not be verified before retrieved_at_utc"

    players = metadata.get("players")
    if not isinstance(players, list) or len(players) != 12:
        return f"Expected 12 players in metadata, got {len(players) if isinstance(players, list) else type(players).__name__}"
    team_counts = Counter(p.get("team") for p in players if isinstance(p, Mapping))
    if team_counts != {"Team0": 6, "Team1": 6}:
        return f"Roster must have 6 Team0 and 6 Team1 players; got {dict(team_counts)}"
    slots = [parse_optional_int(p.get("player_slot")) for p in players if isinstance(p, Mapping)]
    if len(slots) != 12 or any(s is None or s < 0 for s in slots) or len(set(slots)) != 12:
        return "Missing, negative, or duplicate player_slot values in metadata"
    if metadata.get("distinct_accounts") is not True:
        return "Could not verify 12 distinct human accounts (distinct_accounts != true)"

    return (match_id, start_dt, duration_s, str(winning_team), derived_label)


def _resolve_match_files_non_recursive(dataset_dir: Path) -> tuple[Path, list[Path]]:
    """List direct per-match JSON files from an explicit directory without recursive traversal."""
    if not dataset_dir.exists() or not dataset_dir.is_dir():
        raise TrainingDataError(f"Dataset directory does not exist or is not a directory: {dataset_dir}")

    direct_files = sorted(
        p for p in dataset_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".json" and p.name.lower() not in IGNORED_MANIFEST_FILENAMES
    )
    if direct_files:
        return dataset_dir, direct_files

    matches_subdir = dataset_dir / "matches"
    if matches_subdir.exists() and matches_subdir.is_dir():
        sub_files = sorted(
            p for p in matches_subdir.iterdir()
            if p.is_file() and p.suffix.lower() == ".json" and p.name.lower() not in IGNORED_MANIFEST_FILENAMES
        )
        if sub_files:
            return matches_subdir, sub_files

    raise TrainingDataError(
        f"No per-match JSON files found directly in {dataset_dir} (or {matches_subdir}); "
        "recursive directory scanning is intentionally disabled."
    )


def load_dataset(
    dataset_dir: Path | str,
    *,
    min_unique_matches: int = PRODUCTION_MIN_UNIQUE_MATCHES,
    strict_features: bool = True,
) -> CausalDataset:
    """Load sanitized completed-ranked per-match JSON files from an explicit directory.

    - Non-recursive directory listing only.
    - Enforces Ranked + Normal + TeamWin + 12 distinct slots (6 per side) + 12 distinct accounts.
    - Explicitly includes short games (<20 minutes); never applies a >20m survival filter.
    - Labels are derived ONLY from completed ``metadata.winning_team``.
    - Fails closed on forbidden feature columns, non-causal timestamps (>= duration_s), duplicate
      match_ids, or fewer than ``min_unique_matches`` eligible unique matches.
    """
    base_dir = Path(dataset_dir)
    resolved_dir, match_files = _resolve_match_files_non_recursive(base_dir)

    seen_match_ids: set[int] = set()
    matches: list[MatchRecord] = []
    rejected: list[dict[str, Any]] = []
    file_hashes: dict[str, str] = {}
    patch_counter: Counter[str] = Counter()
    all_spacings: list[float] = []

    for path in match_files:
        rel_name = path.name
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            rejected.append({"file": rel_name, "match_id": None, "reason": f"Invalid JSON: {exc}"})
            continue

        if not isinstance(raw, Mapping) or "metadata" not in raw or "samples" not in raw:
            rejected.append({
                "file": rel_name,
                "match_id": raw.get("match_id") if isinstance(raw, Mapping) else None,
                "reason": "Missing required top-level 'metadata' or 'samples'",
            })
            continue

        metadata = raw.get("metadata")
        if not isinstance(metadata, Mapping):
            rejected.append({"file": rel_name, "match_id": raw.get("match_id"), "reason": "metadata is not a mapping"})
            continue

        checked = _validate_completed_ranked_metadata(metadata)
        if isinstance(checked, str):
            rejected.append({
                "file": rel_name,
                "match_id": metadata.get("match_id"),
                "duration_s": metadata.get("duration_s"),
                "reason": checked,
            })
            continue

        match_id, start_dt, duration_s, winning_team, team_a_win = checked
        top_mid = parse_optional_int(raw.get("match_id"))
        if top_mid is not None and top_mid != match_id:
            raise TrainingDataError(
                f"Match file {rel_name} has mismatched top-level match_id={top_mid} vs metadata.match_id={match_id}"
            )
        if match_id in seen_match_ids:
            raise TrainingDataError(f"Duplicate match_id {match_id} encountered across dataset files ({rel_name})")

        samples_raw = raw.get("samples")
        if not isinstance(samples_raw, list) or not samples_raw:
            rejected.append({"file": rel_name, "match_id": match_id, "reason": "Empty or non-list samples"})
            continue

        rows_vectors: list[np.ndarray] = []
        obs_times: list[float] = []
        bands: list[str] = []
        prev_obs: float | None = None

        for idx, sample in enumerate(samples_raw):
            if not isinstance(sample, Mapping):
                raise TrainingDataError(f"Match {match_id} sample[{idx}] is not a mapping")
            sample_mid = parse_optional_int(sample.get("match_id"))
            if sample_mid is not None and sample_mid != match_id:
                raise TrainingDataError(
                    f"Match {match_id} sample[{idx}] has mismatched match_id={sample_mid}"
                )
            # Fail closed on forbidden keys or non-causal timestamps (>= duration_s).
            assembled = assemble_causal_features(
                sample,
                duration_s=float(duration_s),
                strict=strict_features,
            )
            obs = assembled.observed_seconds
            if prev_obs is not None:
                if obs <= prev_obs:
                    raise TrainingDataError(
                        f"Non-monotonic or duplicate observed_seconds in match {match_id}: "
                        f"{prev_obs} followed by {obs}"
                    )
                all_spacings.append(round(obs - prev_obs, 6))
            prev_obs = obs
            obs_times.append(obs)
            bands.append(assembled.time_band)
            rows_vectors.append(assembled.to_vector(FULL_FEATURE_ORDER))

        seen_match_ids.add(match_id)
        sha = file_sha256(path)
        file_hashes[rel_name] = sha

        v_info = dict(metadata.get("version_info") or {}) if isinstance(metadata.get("version_info"), Mapping) else {}
        patch_tag = str(
            v_info.get("patch")
            or v_info.get("game_version")
            or v_info.get("build_version")
            or v_info.get("build")
            or "unknown"
        )
        patch_counter[patch_tag] += 1

        matches.append(
            MatchRecord(
                match_id=match_id,
                start_time_utc=start_dt.isoformat(),
                start_epoch_s=float(start_dt.timestamp()),
                duration_s=duration_s,
                winning_team=winning_team,
                team_a_win=team_a_win,
                source_file=rel_name,
                source_sha256=sha,
                version_info=v_info,
                average_badge=metadata.get("average_badge"),
                observed_seconds=tuple(obs_times),
                time_bands=tuple(bands),
                feature_matrix=np.vstack(rows_vectors).astype(np.float64, copy=False),
            )
        )

    matches.sort(key=lambda m: (m.start_epoch_s, m.start_time_utc, m.match_id))

    if len(matches) < int(min_unique_matches):
        raise InsufficientDataError(
            f"Loaded {len(matches)} eligible unique completed ranked matches from {resolved_dir}, "
            f"which is below the required minimum of {int(min_unique_matches)} "
            f"(rejected={len(rejected)})."
        )

    dataset_files_hash = canonical_json_sha256(
        [{"file": m.source_file, "match_id": m.match_id, "sha256": m.source_sha256} for m in matches]
    )
    short_lt_20m = sum(1 for m in matches if m.duration_s < 1200)
    long_ge_20m = len(matches) - short_lt_20m
    spacing_arr = np.asarray(all_spacings, dtype=np.float64) if all_spacings else np.array([], dtype=np.float64)
    spacing_summary = {
        "n_intervals": int(spacing_arr.size),
        "median_seconds": round(float(np.median(spacing_arr)), 4) if spacing_arr.size else None,
        "p05_seconds": round(float(np.percentile(spacing_arr, 5)), 4) if spacing_arr.size else None,
        "p95_seconds": round(float(np.percentile(spacing_arr, 95)), 4) if spacing_arr.size else None,
        "min_seconds": round(float(np.min(spacing_arr)), 4) if spacing_arr.size else None,
        "max_seconds": round(float(np.max(spacing_arr)), 4) if spacing_arr.size else None,
    }

    return CausalDataset(
        dataset_dir=str(resolved_dir),
        matches=tuple(matches),
        rejected_matches=tuple(rejected),
        dataset_files_hash=dataset_files_hash,
        file_hashes=file_hashes,
        source_patches=dict(sorted(patch_counter.items())),
        short_game_count_lt_20m=short_lt_20m,
        long_game_count_ge_20m=long_ge_20m,
        total_samples=sum(m.sample_count for m in matches),
        sampling_spacing_summary=spacing_summary,
    )


@dataclass(frozen=True)
class SplitAssignment:
    """Frozen match-grouped chronological partition mapping with explicit tie documentation."""

    ratios: tuple[float, float, float, float]
    tie_policy_requested: str
    tie_policy_applied: str
    splits: dict[str, tuple[int, ...]]  # fit / tune / calibrate / test -> ordered match_ids
    match_to_split: dict[int, str]
    boundary_summary: dict[str, Any]
    split_manifest_hash: str

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "ratios": {
                "fit": self.ratios[0],
                "tune": self.ratios[1],
                "calibrate": self.ratios[2],
                "test": self.ratios[3],
            },
            "group_key": "match_id",
            "sort_key": ["start_time_utc", "match_id"],
            "tie_policy_requested": self.tie_policy_requested,
            "tie_policy_applied": self.tie_policy_applied,
            "counts_unique_matches": {k: len(v) for k, v in self.splits.items()},
            "boundary_summary": self.boundary_summary,
            "splits": {k: list(v) for k, v in self.splits.items()},
            "split_manifest_hash": self.split_manifest_hash,
        }


def _find_tie_aligned_cuts(
    ordered: Sequence[MatchRecord],
    target_cuts: tuple[int, int, int],
) -> tuple[int, int, int] | None:
    """Shift chronological cut indices to nearest timestamp-tie-group boundaries when feasible."""
    n = len(ordered)
    # Build contiguous equal-timestamp blocks [start, end)
    blocks: list[tuple[int, int]] = []
    idx = 0
    while idx < n:
        end = idx + 1
        while end < n and ordered[end].start_epoch_s == ordered[idx].start_epoch_s:
            end += 1
        blocks.append((idx, end))
        idx = end

    if len(blocks) < 4:
        return None

    block_boundaries = [b[1] for b in blocks[:-1]]  # candidate valid cut positions strictly between blocks

    def choose_cut(target: int, min_cut: int, max_cut: int) -> int | None:
        valid = [c for c in block_boundaries if min_cut <= c <= max_cut]
        if not valid:
            return None
        return min(valid, key=lambda c: (abs(c - target), c))

    c1 = choose_cut(target_cuts[0], 2, n - 6)
    if c1 is None:
        return None
    c2 = choose_cut(target_cuts[1], c1 + 2, n - 4)
    if c2 is None:
        return None
    c3 = choose_cut(target_cuts[2], c2 + 2, n - 2)
    if c3 is None:
        return None

    # Verify each partition has both classes.
    slices = (ordered[0:c1], ordered[c1:c2], ordered[c2:c3], ordered[c3:n])
    if any(len({m.team_a_win for m in sl}) < 2 for sl in slices):
        return None
    return (c1, c2, c3)


def assign_chronological_match_splits(
    matches: Sequence[MatchRecord],
    *,
    ratios: tuple[float, float, float, float] = DEFAULT_SPLIT_RATIOS,
    tie_policy: str = "group_ties",
) -> SplitAssignment:
    """Partition unique matches chronologically into 60% fit / 10% tune / 10% calibrate / 20% test."""
    if len(ratios) != 4 or any(r <= 0 for r in ratios) or not math.isclose(sum(ratios), 1.0, abs_tol=1e-9):
        raise ValueError("ratios must be four positive fractions summing to 1.0")
    if tie_policy not in ("group_ties", "deterministic_order"):
        raise ValueError(f"Unsupported tie_policy: {tie_policy!r}")

    ordered = sorted(matches, key=lambda m: (m.start_epoch_s, m.start_time_utc, m.match_id))
    n = len(ordered)
    if n < 8:
        raise TrainingDataError(
            f"Need at least 8 unique matches (2 per split for binary class balance); got {n}"
        )

    n_fit = max(2, int(round(n * ratios[0])))
    n_tune = max(2, int(round(n * ratios[1])))
    n_cal = max(2, int(round(n * ratios[2])))
    n_test = n - n_fit - n_tune - n_cal
    if n_test < 2:
        n_fit = max(2, n_fit - (2 - n_test))
        n_test = n - n_fit - n_tune - n_cal
    if min(n_fit, n_tune, n_cal, n_test) < 2:
        raise TrainingDataError(f"Unable to allocate >= 2 matches to each chronological split from n={n}")

    base_cuts = (n_fit, n_fit + n_tune, n_fit + n_tune + n_cal)
    tie_policy_applied = "deterministic_order"
    cuts = base_cuts
    if tie_policy == "group_ties":
        aligned = _find_tie_aligned_cuts(ordered, base_cuts)
        if aligned is not None:
            cuts = aligned
            tie_policy_applied = "group_ties"

    c1, c2, c3 = cuts
    split_records: dict[str, Sequence[MatchRecord]] = {
        "fit": ordered[0:c1],
        "tune": ordered[c1:c2],
        "calibrate": ordered[c2:c3],
        "test": ordered[c3:n],
    }

    # Strict invariants: both classes in every split, zero overlap, monotonic timestamps.
    splits_ids: dict[str, tuple[int, ...]] = {}
    match_to_split: dict[int, str] = {}
    boundary_summary: dict[str, Any] = {"per_split": {}, "boundary_ties": []}

    for split_name, recs in split_records.items():
        if not recs:
            raise TrainingDataError(f"Chronological split {split_name!r} is empty")
        labels = {m.team_a_win for m in recs}
        if len(labels) < 2:
            raise TrainingDataError(
                f"Chronological split {split_name!r} has only one class ({sorted(labels)}); "
                "all four partitions must contain both Team0 and Team1 wins."
            )
        ids = tuple(m.match_id for m in recs)
        splits_ids[split_name] = ids
        for mid in ids:
            if mid in match_to_split:
                raise TrainingDataError(f"Match leakage: match_id={mid} assigned to multiple splits")
            match_to_split[mid] = split_name

        boundary_summary["per_split"][split_name] = {
            "unique_matches": len(recs),
            "total_samples": sum(m.sample_count for m in recs),
            "team_a_win_rate": round(sum(m.team_a_win for m in recs) / len(recs), 6),
            "short_games_lt_20m": sum(1 for m in recs if m.duration_s < 1200),
            "start_time_min_utc": recs[0].start_time_utc,
            "start_time_max_utc": recs[-1].start_time_utc,
            "first_match_id": recs[0].match_id,
            "last_match_id": recs[-1].match_id,
        }

    # Document adjacent boundary timestamps and any equal-timestamp ties.
    ordered_split_names = ("fit", "tune", "calibrate", "test")
    for left_name, right_name in zip(ordered_split_names[:-1], ordered_split_names[1:]):
        left_last = split_records[left_name][-1]
        right_first = split_records[right_name][0]
        if left_last.start_epoch_s > right_first.start_epoch_s:
            raise TrainingDataError(
                f"Chronological ordering violation between {left_name} ({left_last.start_time_utc}) "
                f"and {right_name} ({right_first.start_time_utc})"
            )
        if left_last.start_epoch_s == right_first.start_epoch_s:
            boundary_summary["boundary_ties"].append({
                "boundary": f"{left_name}|{right_name}",
                "timestamp_utc": left_last.start_time_utc,
                "left_last_match_id": left_last.match_id,
                "right_first_match_id": right_first.match_id,
                "resolution": "deterministic_start_time_match_id_order",
            })

    manifest_hash = canonical_json_sha256({
        "ratios": list(ratios),
        "tie_policy_applied": tie_policy_applied,
        "splits": {k: list(v) for k, v in splits_ids.items()},
    })
    return SplitAssignment(
        ratios=ratios,
        tie_policy_requested=tie_policy,
        tie_policy_applied=tie_policy_applied,
        splits=splits_ids,
        match_to_split=match_to_split,
        boundary_summary=boundary_summary,
        split_manifest_hash=manifest_hash,
    )


def summarize_split_coverage(split: SplitData) -> dict[str, Any]:
    """Summarize per-feature, per-group, and per-time-band missingness and coverage for a split."""
    n_rows = split.n_rows
    col_index = {name: idx for idx, name in enumerate(split.feature_order)}
    per_feature: dict[str, Any] = {}
    for idx, col in enumerate(split.feature_order):
        vals = split.X[:, idx]
        valid_mask = ~np.isnan(vals)
        n_valid = int(np.sum(valid_mask))
        valid_vals = vals[valid_mask]
        distinct_cnt = int(np.unique(valid_vals).size) if n_valid else 0
        std_val = float(np.std(valid_vals)) if n_valid > 1 else 0.0
        matches_with_obs = int(np.unique(split.match_ids[valid_mask]).size) if n_valid else 0
        per_feature[col] = {
            "non_null_count": n_valid,
            "null_count": n_rows - n_valid,
            "non_null_rate": round(n_valid / n_rows, 6) if n_rows else 0.0,
            "null_rate": round((n_rows - n_valid) / n_rows, 6) if n_rows else 1.0,
            "unique_matches_with_non_null": matches_with_obs,
            "distinct_value_count": distinct_cnt,
            "std": round(std_val, 8),
        }

    per_group: dict[str, Any] = {}
    for group_name, cols in FEATURE_GROUPS.items():
        active_cols = [c for c in cols if c in col_index]
        if not active_cols:
            continue
        idxs = [col_index[c] for c in active_cols]
        sub = split.X[:, idxs]
        all_present = ~np.isnan(sub).any(axis=1)
        any_present = ~np.isnan(sub).all(axis=1)
        per_group[group_name] = {
            "feature_count": len(active_cols),
            "all_columns_non_null_rows": int(np.sum(all_present)),
            "all_columns_non_null_rate": round(float(np.mean(all_present)), 6) if n_rows else 0.0,
            "any_column_non_null_rate": round(float(np.mean(any_present)), 6) if n_rows else 0.0,
            "unique_matches_with_all_columns": int(np.unique(split.match_ids[all_present]).size) if np.any(all_present) else 0,
            "min_feature_non_null_rate": round(min(per_feature[c]["non_null_rate"] for c in active_cols), 6),
        }

    per_band: dict[str, Any] = {}
    band_arr = np.asarray(split.time_bands, dtype=object)
    for band_name in TIME_BAND_NAMES:
        mask = band_arr == band_name
        band_rows = int(np.sum(mask))
        band_matches = int(np.unique(split.match_ids[mask]).size) if band_rows else 0
        band_group_nulls: dict[str, float] = {}
        for group_name, cols in FEATURE_GROUPS.items():
            active_cols = [c for c in cols if c in col_index]
            if not active_cols or band_rows == 0:
                band_group_nulls[group_name] = 1.0
                continue
            idxs = [col_index[c] for c in active_cols]
            band_group_nulls[group_name] = round(float(np.isnan(split.X[mask][:, idxs]).mean()), 6)
        per_band[band_name] = {
            "row_count": band_rows,
            "unique_match_count": band_matches,
            "group_mean_null_rate": band_group_nulls,
        }

    return {
        "split_name": split.split_name,
        "row_count": n_rows,
        "unique_match_count": split.n_unique_matches,
        "observed_seconds_min": float(np.min(split.observed_seconds)) if n_rows else None,
        "observed_seconds_max": float(np.max(split.observed_seconds)) if n_rows else None,
        "observed_seconds_p99": float(np.percentile(split.observed_seconds, 99)) if n_rows else None,
        "per_group": per_group,
        "per_time_band": per_band,
        "per_feature": per_feature,
    }


def validate_fit_feature_groups(fit_split: SplitData) -> dict[str, Any]:
    """Fail closed if any required feature group is missing, all-null, or lacks usable variation."""
    coverage = summarize_split_coverage(fit_split)
    per_feature = coverage["per_feature"]
    errors: list[str] = []

    for group_name in REQUIRED_FEATURE_GROUPS:
        cols = FEATURE_GROUPS[group_name]
        missing_cols = [c for c in cols if c not in per_feature]
        if missing_cols:
            errors.append(f"Group {group_name!r} missing required columns: {missing_cols}")
            continue
        all_null_cols = [c for c in cols if per_feature[c]["non_null_count"] == 0]
        if all_null_cols:
            errors.append(f"Group {group_name!r} has 100% null columns in fit: {all_null_cols}")
            continue

    if errors:
        raise FeatureVerificationError("; ".join(errors))

    # Usable variation checks on essential predictors in each required group.
    essential_varying = (
        "elapsed_seconds",
        "team_a_souls",
        "team_b_souls",
        "souls_difference",
        "team_a_alive_count",
        "team_b_alive_count",
        "team_a_dead_count",
        "team_b_dead_count",
        "team_a_respawn_total_s",
        "team_b_respawn_total_s",
        "team_a_dead_unavailable_souls",
        "team_b_dead_unavailable_souls",
        "team_a_owned_item_count",
        "team_b_owned_item_count",
        "team_a_owned_item_value",
        "team_b_owned_item_value",
        "team_a_unspent_souls",
        "team_b_unspent_souls",
    )
    constant_cols = [
        c for c in essential_varying
        if per_feature[c]["distinct_value_count"] < 2 or per_feature[c]["std"] <= 0.0
    ]
    if constant_cols:
        raise FeatureVerificationError(
            f"Required causal features have no usable variation in fit partition: {constant_cols}"
        )

    for side in (TEAM_A_KEY, TEAM_B_KEY):
        tier_cols = [f"{side}_owned_tier_{tier}_count" for tier in (1, 2, 3, 4)]
        if all(per_feature[c]["distinct_value_count"] < 2 for c in tier_cols):
            raise FeatureVerificationError(
                f"Inventory tier columns for {side} have no usable variation in fit partition: {tier_cols}"
            )

    return coverage


# ---------------------------------------------------------------------------
# Candidate Model Grid & Baselines
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CandidateSpec:
    """Exact candidate specification from approved Live v2 protocol."""

    candidate_id: str
    model_family: str  # "logistic_regression" | "hist_gradient_boosting"
    preprocessor_mode: str
    hyperparameters: dict[str, Any]
    family_tie_rank: int  # 0 = LR (favored on ties), 1 = HGB
    complexity_rank: int  # smaller C / fewer leaf nodes preferred deterministically on ties

    def build_estimator(self, *, seed: int = DEFAULT_SEED) -> Any:
        if self.model_family == "logistic_regression":
            return LogisticRegression(
                C=float(self.hyperparameters["C"]),
                solver="lbfgs",
                max_iter=1000,
                random_state=int(seed),
            )
        if self.model_family == "hist_gradient_boosting":
            return HistGradientBoostingClassifier(
                max_leaf_nodes=int(self.hyperparameters["max_leaf_nodes"]),
                max_iter=int(self.hyperparameters["max_iter"]),
                learning_rate=float(self.hyperparameters["learning_rate"]),
                l2_regularization=float(self.hyperparameters["l2_regularization"]),
                early_stopping=bool(self.hyperparameters["early_stopping"]),
                random_state=int(seed),
            )
        raise ValueError(f"Unsupported model_family: {self.model_family!r}")


def build_candidate_grid(*, seed: int = DEFAULT_SEED) -> tuple[CandidateSpec, ...]:
    """Return the exact five approved Live v2 candidate specifications."""
    return (
        CandidateSpec(
            candidate_id="lr_c_0.1",
            model_family="logistic_regression",
            preprocessor_mode=PREPROCESSOR_MODE_LR,
            hyperparameters={"C": 0.1, "solver": "lbfgs", "max_iter": 1000, "seed": int(seed)},
            family_tie_rank=0,
            complexity_rank=0,
        ),
        CandidateSpec(
            candidate_id="lr_c_1.0",
            model_family="logistic_regression",
            preprocessor_mode=PREPROCESSOR_MODE_LR,
            hyperparameters={"C": 1.0, "solver": "lbfgs", "max_iter": 1000, "seed": int(seed)},
            family_tie_rank=0,
            complexity_rank=1,
        ),
        CandidateSpec(
            candidate_id="lr_c_10.0",
            model_family="logistic_regression",
            preprocessor_mode=PREPROCESSOR_MODE_LR,
            hyperparameters={"C": 10.0, "solver": "lbfgs", "max_iter": 1000, "seed": int(seed)},
            family_tie_rank=0,
            complexity_rank=2,
        ),
        CandidateSpec(
            candidate_id="hgb_leaves_15",
            model_family="hist_gradient_boosting",
            preprocessor_mode=PREPROCESSOR_MODE_HGB,
            hyperparameters={
                "max_leaf_nodes": 15,
                "max_iter": 200,
                "learning_rate": 0.05,
                "l2_regularization": 1.0,
                "early_stopping": False,
                "seed": int(seed),
            },
            family_tie_rank=1,
            complexity_rank=0,
        ),
        CandidateSpec(
            candidate_id="hgb_leaves_31",
            model_family="hist_gradient_boosting",
            preprocessor_mode=PREPROCESSOR_MODE_HGB,
            hyperparameters={
                "max_leaf_nodes": 31,
                "max_iter": 200,
                "learning_rate": 0.05,
                "l2_regularization": 1.0,
                "early_stopping": False,
                "seed": int(seed),
            },
            family_tie_rank=1,
            complexity_rank=1,
        ),
    )


def select_best_candidate(
    candidate_records: Sequence[Mapping[str, Any]],
    *,
    tie_tol: float = TUNE_TIE_TOLERANCE,
) -> Mapping[str, Any]:
    """Select candidate minimizing match-balanced tuning Brier; ties favor LR then lower complexity."""
    if not candidate_records:
        raise TrainingError("Cannot select candidate from empty candidate list")
    best_brier = min(float(rec["tune_metrics"]["match_balanced"]["brier"]) for rec in candidate_records)
    tied = [
        rec for rec in candidate_records
        if float(rec["tune_metrics"]["match_balanced"]["brier"]) <= best_brier + float(tie_tol)
    ]
    tied.sort(
        key=lambda rec: (
            int(rec["family_tie_rank"]),
            int(rec["complexity_rank"]),
            float(rec["tune_metrics"]["match_balanced"]["brier"]),
            str(rec["candidate_id"]),
        )
    )
    return tied[0]


class ClassPriorBaseline:
    """Fit-partition match-balanced class-prior probability baseline."""

    def __init__(self) -> None:
        self.prior_prob_: float = 0.5

    def fit(self, y_fit: np.ndarray, weights_fit: np.ndarray) -> "ClassPriorBaseline":
        self.prior_prob_ = float(np.average(np.asarray(y_fit, dtype=np.float64), weights=weights_fit))
        return self

    def predict_proba(self, n_rows: int) -> np.ndarray:
        return np.full(int(n_rows), self.prior_prob_, dtype=np.float64)

    def to_manifest_dict(self) -> dict[str, Any]:
        return {"name": "class_prior", "fit_match_balanced_prior": float(self.prior_prob_)}

    @classmethod
    def from_manifest_dict(cls, raw: Mapping[str, Any]) -> "ClassPriorBaseline":
        baseline = cls()
        prior = float(raw["fit_match_balanced_prior"])
        if not math.isfinite(prior) or not (0.0 <= prior <= 1.0):
            raise ProtocolMismatchError(f"Invalid frozen class_prior parameter: {prior!r}")
        baseline.prior_prob_ = prior
        return baseline


class SoulLeadLogisticBaseline:
    """Zero-intercept logistic baseline on current ``souls_difference`` (exact 0.5 on ties)."""

    def __init__(self, *, l2_reg: float = 1e-4, clip_eps: float = 1e-6) -> None:
        self.l2_reg = float(l2_reg)
        self.clip_eps = float(clip_eps)
        self.scale_: float = 1.0
        self.slope_: float = 0.0

    def fit(self, souls_diff_fit: np.ndarray, y_fit: np.ndarray, weights_fit: np.ndarray) -> "SoulLeadLogisticBaseline":
        x_raw = np.asarray(souls_diff_fit, dtype=np.float64)
        y = np.asarray(y_fit, dtype=np.float64)
        w = np.asarray(weights_fit, dtype=np.float64)
        if np.isnan(x_raw).any():
            raise FeatureValidationError("souls_difference cannot be null for soul_lead baseline")
        w_sum = float(np.sum(w))
        var = float(np.average(x_raw ** 2, weights=w))
        scale = math.sqrt(max(var, 1.0))
        x = x_raw / scale
        l2 = self.l2_reg

        def objective(params: np.ndarray) -> tuple[float, np.ndarray]:
            beta = float(params[0])
            u = beta * x
            bce = np.logaddexp(0.0, u) - y * u
            loss = float(np.dot(w, bce) / w_sum) + 0.5 * l2 * (beta ** 2)
            p = expit(u)
            grad = float(np.dot(w * (p - y), x) / w_sum + l2 * beta)
            return loss, np.array([grad], dtype=np.float64)

        res = minimize(
            objective,
            x0=np.array([1.0], dtype=np.float64),
            method="L-BFGS-B",
            jac=True,
            bounds=[(0.0, 50.0)],
        )
        self.scale_ = float(scale)
        self.slope_ = float(res.x[0])
        return self

    def predict_proba(self, souls_diff: np.ndarray) -> np.ndarray:
        x_raw = np.asarray(souls_diff, dtype=np.float64)
        u = self.slope_ * (x_raw / self.scale_)
        probs = np.clip(expit(u), self.clip_eps, 1.0 - self.clip_eps)
        # Guarantee exact 0.5 on exact tie (souls_difference == 0).
        probs = np.where(x_raw == 0.0, 0.5, probs)
        return probs

    def to_manifest_dict(self) -> dict[str, Any]:
        return {
            "name": "soul_lead_logistic_zero_intercept",
            "tie_probability": 0.5,
            "scale": float(self.scale_),
            "slope": float(self.slope_),
            "l2_reg": float(self.l2_reg),
            "clip_eps": float(self.clip_eps),
        }

    @classmethod
    def from_manifest_dict(cls, raw: Mapping[str, Any]) -> "SoulLeadLogisticBaseline":
        l2_reg = float(raw.get("l2_reg", 1e-4))
        clip_eps = float(raw.get("clip_eps", 1e-6))
        scale = float(raw["scale"])
        slope = float(raw["slope"])
        if not math.isfinite(scale) or scale <= 0.0:
            raise ProtocolMismatchError(f"Invalid frozen soul_lead_logistic scale: {scale!r}")
        if not math.isfinite(slope) or slope < 0.0:
            raise ProtocolMismatchError(f"Invalid frozen soul_lead_logistic slope: {slope!r}")
        baseline = cls(l2_reg=l2_reg, clip_eps=clip_eps)
        baseline.scale_ = scale
        baseline.slope_ = slope
        return baseline


def predict_soul_lead_sign_baseline(souls_diff: np.ndarray) -> np.ndarray:
    """Non-parametric current soul lead baseline: >0 -> 1.0, <0 -> 0.0, ==0 -> 0.5."""
    arr = np.asarray(souls_diff, dtype=np.float64)
    return np.where(arr > 0.0, 1.0, np.where(arr < 0.0, 0.0, 0.5))


# ---------------------------------------------------------------------------
# Metrics, 10-Bin Calibration, and Match-Cluster Bootstrap Uncertainty
# ---------------------------------------------------------------------------

def compute_point_metrics(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    sample_weight: np.ndarray,
) -> dict[str, float | None]:
    """Compute weighted Brier, log-loss, AUROC, and tie-symmetric accuracy."""
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    w = np.asarray(sample_weight, dtype=np.float64)
    if y.size == 0:
        return {"brier": None, "log_loss": None, "auroc": None, "accuracy": None}

    brier = float(np.average((p - y) ** 2, weights=w))
    p_clip = np.clip(p, 1e-15, 1.0 - 1e-15)
    logloss = float(np.average(-(y * np.log(p_clip) + (1.0 - y) * np.log(1.0 - p_clip)), weights=w))
    acc_scores = np.where(
        p == 0.5,
        0.5,
        ((p > 0.5).astype(np.float64) == y).astype(np.float64),
    )
    accuracy = float(np.average(acc_scores, weights=w))

    auroc: float | None
    if np.unique(y).size < 2:
        auroc = None
    elif float(np.ptp(p)) == 0.0:
        auroc = 0.5
    else:
        auroc = float(roc_auc_score(y, p, sample_weight=w))

    return {
        "brier": float(brier),
        "log_loss": float(logloss),
        "auroc": float(auroc) if auroc is not None else None,
        "accuracy": float(accuracy),
    }


def compute_calibration_bins_10(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    match_ids: np.ndarray,
    weights_mb: np.ndarray,
    weights_rw: np.ndarray,
) -> dict[str, Any]:
    """Compute 10-bin calibration table and ECE for both match-balanced and row-weighted schemes."""
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    mids = np.asarray(match_ids, dtype=np.int64)
    w_mb = np.asarray(weights_mb, dtype=np.float64)
    w_rw = np.asarray(weights_rw, dtype=np.float64)
    total_mb = float(np.sum(w_mb)) if w_mb.size else 0.0
    total_rw = float(np.sum(w_rw)) if w_rw.size else 0.0

    bins: list[dict[str, Any]] = []
    ece_mb = 0.0
    ece_rw = 0.0
    for b_idx in range(10):
        lo = b_idx * 0.1
        hi = (b_idx + 1) * 0.1
        if b_idx < 9:
            mask = (p >= lo) & (p < hi)
        else:
            mask = (p >= lo) & (p <= 1.0)
        count = int(np.sum(mask))
        if count == 0:
            bins.append({
                "bin_index": b_idx,
                "lower": round(lo, 2),
                "upper": round(hi, 2),
                "row_count": 0,
                "unique_match_count": 0,
                "mean_predicted_match_balanced": None,
                "empirical_win_rate_match_balanced": None,
                "abs_gap_match_balanced": None,
                "mean_predicted_row_weighted": None,
                "empirical_win_rate_row_weighted": None,
                "abs_gap_row_weighted": None,
            })
            continue

        mb_bin_w = w_mb[mask]
        rw_bin_w = w_rw[mask]
        mb_pred = float(np.average(p[mask], weights=mb_bin_w))
        mb_emp = float(np.average(y[mask], weights=mb_bin_w))
        mb_gap = abs(mb_pred - mb_emp)
        rw_pred = float(np.average(p[mask], weights=rw_bin_w))
        rw_emp = float(np.average(y[mask], weights=rw_bin_w))
        rw_gap = abs(rw_pred - rw_emp)

        if total_mb > 0.0:
            ece_mb += (float(np.sum(mb_bin_w)) / total_mb) * mb_gap
        if total_rw > 0.0:
            ece_rw += (float(np.sum(rw_bin_w)) / total_rw) * rw_gap

        bins.append({
            "bin_index": b_idx,
            "lower": round(lo, 2),
            "upper": round(hi, 2),
            "row_count": count,
            "unique_match_count": int(np.unique(mids[mask]).size),
            "mean_predicted_match_balanced": round(mb_pred, 6),
            "empirical_win_rate_match_balanced": round(mb_emp, 6),
            "abs_gap_match_balanced": round(mb_gap, 6),
            "mean_predicted_row_weighted": round(rw_pred, 6),
            "empirical_win_rate_row_weighted": round(rw_emp, 6),
            "abs_gap_row_weighted": round(rw_gap, 6),
        })

    return {
        "n_bins": 10,
        "ece_match_balanced": round(ece_mb, 8),
        "ece_row_weighted": round(ece_rw, 8),
        "bins": bins,
    }


def _summarize_bootstrap_samples(
    point: float | None,
    samples: np.ndarray,
    *,
    n_unique_matches: int,
    n_bootstrap: int,
    seed: int,
) -> dict[str, Any]:
    if samples.size == 0:
        return {
            "point_estimate": point,
            "bootstrap_mean": None,
            "bootstrap_std": None,
            "ci95_low": None,
            "ci95_high": None,
            "n_unique_matches": int(n_unique_matches),
            "n_bootstrap": int(n_bootstrap),
            "valid_replicates": 0,
            "seed": int(seed),
        }
    return {
        "point_estimate": point,
        "bootstrap_mean": round(float(np.mean(samples)), 8),
        "bootstrap_std": round(float(np.std(samples, ddof=1)) if samples.size > 1 else 0.0, 8),
        "ci95_low": round(float(np.percentile(samples, 2.5)), 8),
        "ci95_high": round(float(np.percentile(samples, 97.5)), 8),
        "n_unique_matches": int(n_unique_matches),
        "n_bootstrap": int(n_bootstrap),
        "valid_replicates": int(samples.size),
        "seed": int(seed),
    }


def _within_slice_match_balanced_weights(match_ids: np.ndarray) -> np.ndarray:
    """Compute exact ``1 / n_frames_in_match`` within the evaluated slice (overall or time band)."""
    mids = np.asarray(match_ids, dtype=np.int64)
    uniq, inv, counts = np.unique(mids, return_inverse=True, return_counts=True)
    _ = uniq
    return 1.0 / counts[inv].astype(np.float64)


def compute_match_cluster_bootstrap(
    match_ids: np.ndarray,
    y_true: np.ndarray,
    y_prob: np.ndarray,
    *,
    n_bootstrap: int = DEFAULT_BOOTSTRAP_REPLICATES,
    seed: int = DEFAULT_SEED,
    paired_ref_prob: np.ndarray | None = None,
) -> dict[str, Any]:
    """Compute match-cluster bootstrap point estimates and 95% CIs (match-balanced & row-weighted)."""
    mids = np.asarray(match_ids, dtype=np.int64)
    y = np.asarray(y_true, dtype=np.float64)
    p = np.asarray(y_prob, dtype=np.float64)
    n_rows = int(y.size)
    if n_rows == 0:
        return {
            "row_count": 0,
            "unique_match_count": 0,
            "match_balanced": {"brier": None, "log_loss": None, "auroc": None, "accuracy": None},
            "row_weighted": {"brier": None, "log_loss": None, "auroc": None, "accuracy": None},
            "uncertainty": None,
            "note": "empty_slice",
        }

    w_mb = _within_slice_match_balanced_weights(mids)
    w_rw = np.ones(n_rows, dtype=np.float64)
    point_mb = compute_point_metrics(y, p, w_mb)
    point_rw = compute_point_metrics(y, p, w_rw)

    unique_mids, match_idx_per_row = np.unique(mids, return_inverse=True)
    k_matches = int(unique_mids.size)

    paired_delta_point: dict[str, float | None] | None = None
    if paired_ref_prob is not None:
        ref = np.asarray(paired_ref_prob, dtype=np.float64)
        ref_mb = compute_point_metrics(y, ref, w_mb)
        ref_rw = compute_point_metrics(y, ref, w_rw)
        paired_delta_point = {
            "brier_delta_match_balanced": round(float(point_mb["brier"]) - float(ref_mb["brier"]), 8)
            if point_mb["brier"] is not None and ref_mb["brier"] is not None
            else None,
            "brier_delta_row_weighted": round(float(point_rw["brier"]) - float(ref_rw["brier"]), 8)
            if point_rw["brier"] is not None and ref_rw["brier"] is not None
            else None,
        }

    if k_matches < 2 or int(n_bootstrap) <= 0:
        return {
            "row_count": n_rows,
            "unique_match_count": k_matches,
            "match_balanced": point_mb,
            "row_weighted": point_rw,
            "paired_delta_vs_ref": paired_delta_point,
            "uncertainty": None,
            "note": "insufficient_unique_matches_for_bootstrap",
        }

    p_clip = np.clip(p, 1e-15, 1.0 - 1e-15)
    row_brier = (p - y) ** 2
    row_logloss = -(y * np.log(p_clip) + (1.0 - y) * np.log(1.0 - p_clip))
    row_acc = np.where(p == 0.5, 0.5, ((p > 0.5).astype(np.float64) == y).astype(np.float64))

    m_n = np.bincount(match_idx_per_row, minlength=k_matches).astype(np.float64)
    m_brier_sum = np.bincount(match_idx_per_row, weights=row_brier, minlength=k_matches)
    m_brier_mean = m_brier_sum / m_n
    m_logloss_sum = np.bincount(match_idx_per_row, weights=row_logloss, minlength=k_matches)
    m_logloss_mean = m_logloss_sum / m_n
    m_acc_sum = np.bincount(match_idx_per_row, weights=row_acc, minlength=k_matches)
    m_acc_mean = m_acc_sum / m_n
    m_y = (np.bincount(match_idx_per_row, weights=y, minlength=k_matches) / m_n) >= 0.5

    m_delta_brier_sum: np.ndarray | None = None
    m_delta_brier_mean: np.ndarray | None = None
    if paired_ref_prob is not None:
        ref_brier = (np.asarray(paired_ref_prob, dtype=np.float64) - y) ** 2
        row_delta = row_brier - ref_brier
        m_delta_brier_sum = np.bincount(match_idx_per_row, weights=row_delta, minlength=k_matches)
        m_delta_brier_mean = m_delta_brier_sum / m_n

    rng = np.random.default_rng(int(seed))
    draws = rng.integers(0, k_matches, size=(int(n_bootstrap), k_matches))
    counts = np.zeros((int(n_bootstrap), k_matches), dtype=np.float64)
    for r in range(int(n_bootstrap)):
        counts[r] = np.bincount(draws[r], minlength=k_matches)

    total_rows_boot = counts @ m_n
    mb_brier_boot = (counts @ m_brier_mean) / float(k_matches)
    rw_brier_boot = (counts @ m_brier_sum) / total_rows_boot
    mb_logloss_boot = (counts @ m_logloss_mean) / float(k_matches)
    rw_logloss_boot = (counts @ m_logloss_sum) / total_rows_boot
    mb_acc_boot = (counts @ m_acc_mean) / float(k_matches)
    rw_acc_boot = (counts @ m_acc_sum) / total_rows_boot

    mb_auroc_list: list[float] = []
    rw_auroc_list: list[float] = []
    is_constant_prob = float(np.ptp(p)) == 0.0
    m_y_float = m_y.astype(np.float64)
    for r in range(int(n_bootstrap)):
        pos_matches = float(np.dot(counts[r], m_y_float))
        if pos_matches <= 0.0 or pos_matches >= float(k_matches):
            continue
        if is_constant_prob:
            mb_auroc_list.append(0.5)
            rw_auroc_list.append(0.5)
            continue
        row_mult = counts[r, match_idx_per_row]
        mask = row_mult > 0.0
        y_sub = y[mask]
        p_sub = p[mask]
        mult_sub = row_mult[mask]
        mb_auroc_list.append(float(roc_auc_score(y_sub, p_sub, sample_weight=mult_sub * w_mb[mask])))
        rw_auroc_list.append(float(roc_auc_score(y_sub, p_sub, sample_weight=mult_sub)))

    uncertainty: dict[str, Any] = {
        "method": "match_cluster_bootstrap",
        "seed": int(seed),
        "n_bootstrap": int(n_bootstrap),
        "n_unique_matches": k_matches,
        "match_balanced": {
            "brier": _summarize_bootstrap_samples(
                point_mb["brier"], mb_brier_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
            "log_loss": _summarize_bootstrap_samples(
                point_mb["log_loss"], mb_logloss_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
            "auroc": _summarize_bootstrap_samples(
                point_mb["auroc"],
                np.asarray(mb_auroc_list, dtype=np.float64),
                n_unique_matches=k_matches,
                n_bootstrap=n_bootstrap,
                seed=seed,
            ),
            "accuracy": _summarize_bootstrap_samples(
                point_mb["accuracy"], mb_acc_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
        },
        "row_weighted": {
            "brier": _summarize_bootstrap_samples(
                point_rw["brier"], rw_brier_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
            "log_loss": _summarize_bootstrap_samples(
                point_rw["log_loss"], rw_logloss_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
            "auroc": _summarize_bootstrap_samples(
                point_rw["auroc"],
                np.asarray(rw_auroc_list, dtype=np.float64),
                n_unique_matches=k_matches,
                n_bootstrap=n_bootstrap,
                seed=seed,
            ),
            "accuracy": _summarize_bootstrap_samples(
                point_rw["accuracy"], rw_acc_boot, n_unique_matches=k_matches, n_bootstrap=n_bootstrap, seed=seed
            ),
        },
    }

    if paired_ref_prob is not None and m_delta_brier_mean is not None and m_delta_brier_sum is not None:
        mb_delta_boot = (counts @ m_delta_brier_mean) / float(k_matches)
        rw_delta_boot = (counts @ m_delta_brier_sum) / total_rows_boot
        assert paired_delta_point is not None
        uncertainty["paired_brier_delta_vs_ref"] = {
            "interpretation": "negative_means_model_lower_brier_than_reference",
            "match_balanced": _summarize_bootstrap_samples(
                paired_delta_point["brier_delta_match_balanced"],
                mb_delta_boot,
                n_unique_matches=k_matches,
                n_bootstrap=n_bootstrap,
                seed=seed,
            ),
            "row_weighted": _summarize_bootstrap_samples(
                paired_delta_point["brier_delta_row_weighted"],
                rw_delta_boot,
                n_unique_matches=k_matches,
                n_bootstrap=n_bootstrap,
                seed=seed,
            ),
        }

    return {
        "row_count": n_rows,
        "unique_match_count": k_matches,
        "match_balanced": point_mb,
        "row_weighted": point_rw,
        "paired_delta_vs_ref": paired_delta_point,
        "uncertainty": uncertainty,
    }


def evaluate_predictions_with_bands(
    split: SplitData,
    y_prob: np.ndarray,
    *,
    n_bootstrap: int = DEFAULT_BOOTSTRAP_REPLICATES,
    seed: int = DEFAULT_SEED,
    paired_ref_prob: np.ndarray | None = None,
) -> dict[str, Any]:
    """Evaluate predictions overall, 10-bin calibration, and across all 5 canonical time bands."""
    overall = compute_match_cluster_bootstrap(
        split.match_ids,
        split.y,
        y_prob,
        n_bootstrap=n_bootstrap,
        seed=seed,
        paired_ref_prob=paired_ref_prob,
    )
    calibration_10_bins = compute_calibration_bins_10(
        split.y,
        y_prob,
        split.match_ids,
        split.weights_match_balanced,
        split.weights_row,
    )

    band_arr = np.asarray(split.time_bands, dtype=object)
    by_time_band: dict[str, Any] = {}
    for band_idx, band_name in enumerate(TIME_BAND_NAMES):
        mask = band_arr == band_name
        ref_sub = paired_ref_prob[mask] if paired_ref_prob is not None else None
        band_eval = compute_match_cluster_bootstrap(
            split.match_ids[mask],
            split.y[mask],
            y_prob[mask],
            n_bootstrap=n_bootstrap,
            seed=int(seed) + 100 + band_idx,
            paired_ref_prob=ref_sub,
        )
        by_time_band[band_name] = band_eval

    return {
        "overall": overall,
        "calibration_10_bins": calibration_10_bins,
        "time_bands": by_time_band,
    }


# ---------------------------------------------------------------------------
# 4-Stage Offline Training & Evaluation Pipeline
# ---------------------------------------------------------------------------

def _fit_single_pipeline(
    spec: CandidateSpec,
    fit_split: SplitData,
    *,
    seed: int = DEFAULT_SEED,
) -> tuple[FitOnlyPreprocessor, Any]:
    preprocessor = FitOnlyPreprocessor(fit_split.feature_order, mode=spec.preprocessor_mode)
    X_fit_t = preprocessor.fit_transform(fit_split.X, sample_weight=fit_split.weights_match_balanced)
    estimator = spec.build_estimator(seed=seed)
    estimator.fit(X_fit_t, fit_split.y, sample_weight=fit_split.weights_match_balanced)
    return preprocessor, estimator


def _fit_and_calibrate_variant(
    spec: CandidateSpec,
    fit_split: SplitData,
    cal_split: SplitData,
    *,
    seed: int = DEFAULT_SEED,
) -> tuple[FitOnlyPreprocessor, Any, SigmoidCalibrator, dict[str, Any]]:
    preprocessor, estimator = _fit_single_pipeline(spec, fit_split, seed=seed)
    X_cal_t = preprocessor.transform(cal_split.X)
    raw_cal = extract_positive_class_proba(estimator, X_cal_t)

    calibrator = SigmoidCalibrator()
    calibrator.fit(raw_cal, cal_split.y, sample_weight=cal_split.weights_match_balanced)
    cal_probs = calibrator.predict_proba(raw_cal)

    cal_diag = {
        "calibrate_uncalibrated": {
            "match_balanced": compute_point_metrics(cal_split.y, raw_cal, cal_split.weights_match_balanced),
            "row_weighted": compute_point_metrics(cal_split.y, raw_cal, cal_split.weights_row),
        },
        "calibrate_calibrated": {
            "match_balanced": compute_point_metrics(cal_split.y, cal_probs, cal_split.weights_match_balanced),
            "row_weighted": compute_point_metrics(cal_split.y, cal_probs, cal_split.weights_row),
        },
        "calibrator": calibrator.to_manifest_dict(),
    }
    return preprocessor, estimator, calibrator, cal_diag


def _build_coverage_policy(fit_coverage: Mapping[str, Any], active_groups: Sequence[str]) -> CoveragePolicy:
    band_matches = {
        band: int(info["unique_match_count"])
        for band, info in fit_coverage["per_time_band"].items()
    }
    return CoveragePolicy(
        min_observed_seconds=0.0,
        max_trained_observed_seconds=float(fit_coverage["observed_seconds_max"] or 0.0),
        p99_trained_observed_seconds=float(fit_coverage["observed_seconds_p99"] or 0.0),
        trained_time_band_matches=band_matches,
        required_groups=tuple(active_groups),
        allow_time_extrapolation_with_warning=True,
    )


def _export_bundle(
    *,
    out_path: Path,
    model_version: str,
    release_status: str,
    spec: CandidateSpec,
    feature_order: Sequence[str],
    active_groups: Sequence[str],
    preprocessor: FitOnlyPreprocessor,
    estimator: Any,
    calibrator: SigmoidCalibrator,
    coverage_policy: CoveragePolicy,
    protocol_hash: str,
) -> str:
    bundle = {
        "schema_version": MODEL_SCHEMA_VERSION,
        "model_version": model_version,
        "release_status": release_status,
        "model_family": spec.model_family,
        "candidate_id": spec.candidate_id,
        "hyperparameters": dict(spec.hyperparameters),
        "feature_order": tuple(feature_order),
        "active_groups": tuple(active_groups),
        "preprocessor": preprocessor,
        "estimator": estimator,
        "calibrator": calibrator,
        "coverage_policy": coverage_policy,
        "protocol_hash": protocol_hash,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.tmp")
    joblib.dump(bundle, tmp_path, compress=3)
    tmp_path.replace(out_path)
    return file_sha256(out_path)


def freeze_protocol(
    *,
    dataset_dir: Path | str,
    semantics_manifest: Path | str | Mapping[str, Any],
    version_dir: Path | str,
    model_version: str,
    tie_policy: str = "group_ties",
    seed: int = DEFAULT_SEED,
    _allow_fixture_min_matches: int | None = None,
    _allow_external_temp_output: bool = False,
) -> dict[str, Any]:
    """Stage 1: Freeze dataset, chronological split, feature schema, semantics, and code hashes BEFORE final test."""
    is_fixture = _allow_fixture_min_matches is not None
    min_matches = int(_allow_fixture_min_matches) if is_fixture else PRODUCTION_MIN_UNIQUE_MATCHES
    if not is_fixture and min_matches < PRODUCTION_MIN_UNIQUE_MATCHES:
        raise InsufficientDataError(
            f"Production min_unique_matches cannot be below {PRODUCTION_MIN_UNIQUE_MATCHES}"
        )

    out_dir = validate_version_output_dir(version_dir, allow_external_temp=_allow_external_temp_output)
    frozen_path = out_dir / "frozen_protocol.json"

    semantics = load_and_validate_semantics_manifest(
        semantics_manifest,
        allow_synthetic_fixture=is_fixture,
    )
    dataset = load_dataset(dataset_dir, min_unique_matches=min_matches, strict_features=True)
    split_assignment = assign_chronological_match_splits(
        dataset.matches,
        ratios=DEFAULT_SPLIT_RATIOS,
        tie_policy=tie_policy,
    )

    # Validate fit feature groups upfront BEFORE finalizing protocol (never inspecting test features).
    fit_split = dataset.build_split_data("fit", split_assignment.splits["fit"], FULL_FEATURE_ORDER)
    fit_coverage = validate_fit_feature_groups(fit_split)

    schema_desc = feature_schema_descriptor(FULL_FEATURE_ORDER, FEATURE_GROUPS)
    feature_schema_hash = canonical_json_sha256(schema_desc)
    code_hashes = compute_code_source_hashes()

    protocol_core = {
        "schema_version": PROTOCOL_SCHEMA_VERSION,
        "model_version": str(model_version),
        "is_synthetic_fixture": bool(is_fixture or semantics.synthetic_fixture),
        "min_unique_matches_required": min_matches,
        "production_min_unique_matches": PRODUCTION_MIN_UNIQUE_MATCHES,
        "seed": int(seed),
        "objective": {
            "primary_selection_metric": "tune_brier_match_balanced",
            "secondary_reported_weighting": "row_weighted",
            "sample_weight_formula": "1 / n_frames_in_match",
            "within_time_band_match_balanced_formula": "1 / n_frames_in_match_within_band",
            "tie_tolerance": TUNE_TIE_TOLERANCE,
            "tie_break_order": ["logistic_regression_before_hgb", "lower_C_or_fewer_leaves", "candidate_id"],
            "calibration": "separate_sigmoid_platt_on_calibrate_partition_only",
            "baselines": ["class_prior", "soul_lead_logistic_zero_intercept_tie_0.5", "soul_lead_sign_tie_0.5"],
            "ablations": ["without_death_respawn", "without_inventory"],
            "manual_death_or_item_penalties_forbidden": True,
        },
        "candidates": [
            {
                "candidate_id": spec.candidate_id,
                "model_family": spec.model_family,
                "preprocessor_mode": spec.preprocessor_mode,
                "hyperparameters": spec.hyperparameters,
            }
            for spec in build_candidate_grid(seed=seed)
        ],
        "dataset_summary": {
            "dataset_dir": dataset.dataset_dir,
            "unique_matches": dataset.n_unique_matches,
            "rejected_matches_count": len(dataset.rejected_matches),
            "short_games_lt_20m": dataset.short_game_count_lt_20m,
            "long_games_ge_20m": dataset.long_game_count_ge_20m,
            "total_samples": dataset.total_samples,
            "sampling_spacing_summary": dataset.sampling_spacing_summary,
            "source_patches": dataset.source_patches,
            "dataset_files_hash": dataset.dataset_files_hash,
        },
        "split_manifest": split_assignment.to_manifest_dict(),
        "feature_schema": schema_desc,
        "feature_schema_hash": feature_schema_hash,
        "semantics_manifest": semantics.to_summary_dict(),
        "semantics_manifest_hash": semantics.canonical_hash,
        "code_source_hashes": code_hashes,
    }
    protocol_hash = canonical_json_sha256(protocol_core)
    frozen_doc = {
        **protocol_core,
        "protocol_hash": protocol_hash,
        "frozen_at_utc": utc_now(),
        "fit_partition_coverage_preview": {
            "unique_match_count": fit_coverage["unique_match_count"],
            "row_count": fit_coverage["row_count"],
            "per_group": fit_coverage["per_group"],
            "per_time_band": fit_coverage["per_time_band"],
        },
    }

    if frozen_path.exists():
        existing = json.loads(frozen_path.read_text(encoding="utf-8"))
        if existing.get("protocol_hash") != protocol_hash:
            raise CheckpointReuseError(
                f"Frozen protocol already exists at {frozen_path} with a different protocol_hash "
                f"({existing.get('protocol_hash')} != {protocol_hash}); use a new version directory."
            )
        return existing

    out_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(frozen_path, json_safe(frozen_doc))
    return frozen_doc


def _verify_frozen_protocol_consistency(
    frozen_protocol: Mapping[str, Any],
    dataset: CausalDataset,
    semantics: SemanticsVerificationManifest | None = None,
) -> None:
    """Fail closed if dataset, feature schema, semantics, or source code drifted after freezing."""
    if frozen_protocol.get("schema_version") != PROTOCOL_SCHEMA_VERSION:
        raise ProtocolMismatchError(
            f"Unsupported frozen protocol schema_version: {frozen_protocol.get('schema_version')!r}"
        )
    expected_dataset_hash = frozen_protocol["dataset_summary"]["dataset_files_hash"]
    if dataset.dataset_files_hash != expected_dataset_hash:
        raise ProtocolMismatchError(
            f"Dataset files hash changed since protocol freeze: expected {expected_dataset_hash}, "
            f"got {dataset.dataset_files_hash}"
        )
    current_schema_hash = canonical_json_sha256(feature_schema_descriptor(FULL_FEATURE_ORDER, FEATURE_GROUPS))
    if current_schema_hash != frozen_protocol["feature_schema_hash"]:
        raise ProtocolMismatchError("Feature schema hash changed since protocol freeze")

    current_code_hashes = compute_code_source_hashes()
    if current_code_hashes != frozen_protocol["code_source_hashes"]:
        raise ProtocolMismatchError("Authoritative v2 code source hashes changed since protocol freeze")

    if semantics is not None:
        if semantics.canonical_hash != frozen_protocol["semantics_manifest_hash"]:
            raise ProtocolMismatchError("Semantics manifest hash changed since protocol freeze")

    # Verify master protocol_hash integrity.
    core_keys = (
        "schema_version",
        "model_version",
        "is_synthetic_fixture",
        "min_unique_matches_required",
        "production_min_unique_matches",
        "seed",
        "objective",
        "candidates",
        "dataset_summary",
        "split_manifest",
        "feature_schema",
        "feature_schema_hash",
        "semantics_manifest",
        "semantics_manifest_hash",
        "code_source_hashes",
    )
    recomputed_protocol_hash = canonical_json_sha256({k: frozen_protocol[k] for k in core_keys})
    if recomputed_protocol_hash != frozen_protocol.get("protocol_hash"):
        raise ProtocolMismatchError("Frozen protocol internal protocol_hash integrity check failed")


def _fit_stage_in_memory(
    *,
    dataset: CausalDataset,
    frozen_protocol: Mapping[str, Any],
    seed: int,
) -> dict[str, Any]:
    """Fit all 5 candidates on fit, select on tune, calibrate on calibrate, and fit baselines/ablations.

    Strictly NEVER reads or touches the ``test`` partition.
    """
    splits = frozen_protocol["split_manifest"]["splits"]
    fit_ids = [int(x) for x in splits["fit"]]
    tune_ids = [int(x) for x in splits["tune"]]
    cal_ids = [int(x) for x in splits["calibrate"]]

    fit_split = dataset.build_split_data("fit", fit_ids, FULL_FEATURE_ORDER)
    tune_split = dataset.build_split_data("tune", tune_ids, FULL_FEATURE_ORDER)
    cal_split = dataset.build_split_data("calibrate", cal_ids, FULL_FEATURE_ORDER)

    fit_coverage = validate_fit_feature_groups(fit_split)
    tune_coverage = summarize_split_coverage(tune_split)
    cal_coverage = summarize_split_coverage(cal_split)

    # Fit all 5 exact candidates strictly on fit; score strictly on tune.
    candidates = build_candidate_grid(seed=seed)
    candidate_artifacts: dict[str, tuple[CandidateSpec, FitOnlyPreprocessor, Any]] = {}
    candidate_records: list[dict[str, Any]] = []

    for spec in candidates:
        prep, est = _fit_single_pipeline(spec, fit_split, seed=seed)
        fit_raw = extract_positive_class_proba(est, prep.transform(fit_split.X))
        tune_raw = extract_positive_class_proba(est, prep.transform(tune_split.X))

        record = {
            "candidate_id": spec.candidate_id,
            "model_family": spec.model_family,
            "preprocessor_mode": spec.preprocessor_mode,
            "hyperparameters": dict(spec.hyperparameters),
            "family_tie_rank": spec.family_tie_rank,
            "complexity_rank": spec.complexity_rank,
            "fit_metrics": {
                "match_balanced": compute_point_metrics(fit_split.y, fit_raw, fit_split.weights_match_balanced),
                "row_weighted": compute_point_metrics(fit_split.y, fit_raw, fit_split.weights_row),
            },
            "tune_metrics": {
                "match_balanced": compute_point_metrics(tune_split.y, tune_raw, tune_split.weights_match_balanced),
                "row_weighted": compute_point_metrics(tune_split.y, tune_raw, tune_split.weights_row),
            },
        }
        candidate_records.append(record)
        candidate_artifacts[spec.candidate_id] = (spec, prep, est)

    selected_record = select_best_candidate(candidate_records, tie_tol=TUNE_TIE_TOLERANCE)
    selected_id = str(selected_record["candidate_id"])
    selected_spec, selected_prep, selected_est = candidate_artifacts[selected_id]

    # Fit sigmoid calibration strictly on the separate calibrate partition.
    cal_raw = extract_positive_class_proba(selected_est, selected_prep.transform(cal_split.X))
    selected_calibrator = SigmoidCalibrator()
    selected_calibrator.fit(cal_raw, cal_split.y, sample_weight=cal_split.weights_match_balanced)
    cal_calibrated = selected_calibrator.predict_proba(cal_raw)
    selected_cal_diag = {
        "calibrate_uncalibrated": {
            "match_balanced": compute_point_metrics(cal_split.y, cal_raw, cal_split.weights_match_balanced),
            "row_weighted": compute_point_metrics(cal_split.y, cal_raw, cal_split.weights_row),
        },
        "calibrate_calibrated": {
            "match_balanced": compute_point_metrics(cal_split.y, cal_calibrated, cal_split.weights_match_balanced),
            "row_weighted": compute_point_metrics(cal_split.y, cal_calibrated, cal_split.weights_row),
        },
        "calibrator": selected_calibrator.to_manifest_dict(),
    }

    # Fit baselines strictly on fit partition.
    prior_baseline = ClassPriorBaseline().fit(fit_split.y, fit_split.weights_match_balanced)
    souls_idx = FULL_FEATURE_ORDER.index("souls_difference")
    soul_lead_baseline = SoulLeadLogisticBaseline().fit(
        fit_split.X[:, souls_idx], fit_split.y, fit_split.weights_match_balanced
    )

    # Fit fixed-class/params ablations strictly on fit and calibrate strictly on calibrate.
    # Ablation results NEVER feed back into full-model selection.
    ablation_defs = {
        "without_death_respawn": tuple(g for g in REQUIRED_FEATURE_GROUPS if g != "death_respawn"),
        "without_inventory": tuple(g for g in REQUIRED_FEATURE_GROUPS if g != "inventory_unspent"),
    }
    ablations: dict[str, dict[str, Any]] = {}
    for abl_name, abl_groups in ablation_defs.items():
        abl_features = tuple(col for g in abl_groups for col in FEATURE_GROUPS[g])
        abl_fit = dataset.build_split_data("fit", fit_ids, abl_features)
        abl_cal = dataset.build_split_data("calibrate", cal_ids, abl_features)
        abl_prep, abl_est, abl_calibrator, abl_cal_diag = _fit_and_calibrate_variant(
            selected_spec, abl_fit, abl_cal, seed=seed
        )
        ablations[abl_name] = {
            "active_groups": abl_groups,
            "feature_order": abl_features,
            "preprocessor": abl_prep,
            "estimator": abl_est,
            "calibrator": abl_calibrator,
            "calibration_diagnostics": abl_cal_diag,
            "coverage_policy": _build_coverage_policy(fit_coverage, abl_groups),
        }

    return {
        "fit_coverage": fit_coverage,
        "tune_coverage": tune_coverage,
        "calibrate_coverage": cal_coverage,
        "candidate_records": candidate_records,
        "selected_record": selected_record,
        "selected_spec": selected_spec,
        "selected_preprocessor": selected_prep,
        "selected_estimator": selected_est,
        "selected_calibrator": selected_calibrator,
        "selected_calibration_diagnostics": selected_cal_diag,
        "selected_coverage_policy": _build_coverage_policy(fit_coverage, REQUIRED_FEATURE_GROUPS),
        "prior_baseline": prior_baseline,
        "soul_lead_baseline": soul_lead_baseline,
        "ablations": ablations,
    }


def fit_and_select(
    *,
    dataset_dir: Path | str,
    semantics_manifest: Path | str | Mapping[str, Any],
    version_dir: Path | str,
    _allow_fixture_min_matches: int | None = None,
    _allow_external_temp_output: bool = False,
) -> dict[str, Any]:
    """Stage 2: Fit candidates on fit, select on tune, calibrate on calibrate, export joblib + manifest.

    Fails closed on checkpoint reuse or protocol/hash drift. NEVER touches the ``test`` partition.
    """
    out_dir = validate_version_output_dir(version_dir, allow_external_temp=_allow_external_temp_output)
    frozen_path = out_dir / "frozen_protocol.json"
    if not frozen_path.exists():
        raise ProtocolMismatchError(
            f"Frozen protocol not found at {frozen_path}; run freeze_protocol() before fit_and_select()."
        )

    # Guard against candidate checkpoint reuse or re-fitting inside an existing version folder.
    for guarded_name in (
        "model_bundle.joblib",
        "model_manifest.json",
        "candidate_selection.json",
        "final_test_receipt.json",
    ):
        if (out_dir / guarded_name).exists():
            raise CheckpointReuseError(
                f"Refusing candidate checkpoint reuse: {out_dir / guarded_name} already exists. "
                "Start a new versioned directory under live-v2/models/."
            )

    frozen_protocol = json.loads(frozen_path.read_text(encoding="utf-8"))
    is_fixture = _allow_fixture_min_matches is not None
    if frozen_protocol.get("is_synthetic_fixture") and not is_fixture:
        raise SemanticsVerificationError(
            "Frozen protocol is flagged synthetic_fixture and cannot be fitted via production entrypoints"
        )
    min_matches = int(_allow_fixture_min_matches) if is_fixture else PRODUCTION_MIN_UNIQUE_MATCHES

    semantics = load_and_validate_semantics_manifest(
        semantics_manifest,
        allow_synthetic_fixture=is_fixture,
    )
    dataset = load_dataset(dataset_dir, min_unique_matches=min_matches, strict_features=True)
    _verify_frozen_protocol_consistency(frozen_protocol, dataset, semantics)

    seed = int(frozen_protocol["seed"])
    model_version = str(frozen_protocol["model_version"])
    protocol_hash = str(frozen_protocol["protocol_hash"])
    release_status = (
        "synthetic_test_fixture_only"
        if frozen_protocol.get("is_synthetic_fixture")
        else "fitted_awaiting_final_test"
    )

    fitted = _fit_stage_in_memory(dataset=dataset, frozen_protocol=frozen_protocol, seed=seed)

    # Export full model bundle + fixed-hyperparameter ablation bundles.
    bundle_path = out_dir / "model_bundle.joblib"
    bundle_sha = _export_bundle(
        out_path=bundle_path,
        model_version=model_version,
        release_status=release_status,
        spec=fitted["selected_spec"],
        feature_order=FULL_FEATURE_ORDER,
        active_groups=REQUIRED_FEATURE_GROUPS,
        preprocessor=fitted["selected_preprocessor"],
        estimator=fitted["selected_estimator"],
        calibrator=fitted["selected_calibrator"],
        coverage_policy=fitted["selected_coverage_policy"],
        protocol_hash=protocol_hash,
    )

    ablation_exports: dict[str, dict[str, Any]] = {}
    for abl_name, abl in fitted["ablations"].items():
        abl_path = out_dir / f"ablation_{abl_name}.joblib"
        abl_sha = _export_bundle(
            out_path=abl_path,
            model_version=f"{model_version}__{abl_name}",
            release_status=release_status,
            spec=fitted["selected_spec"],
            feature_order=abl["feature_order"],
            active_groups=abl["active_groups"],
            preprocessor=abl["preprocessor"],
            estimator=abl["estimator"],
            calibrator=abl["calibrator"],
            coverage_policy=abl["coverage_policy"],
            protocol_hash=protocol_hash,
        )
        ablation_exports[abl_name] = {
            "bundle_file": abl_path.name,
            "bundle_sha256": abl_sha,
            "active_groups": list(abl["active_groups"]),
            "feature_order": list(abl["feature_order"]),
            "calibration_diagnostics": abl["calibration_diagnostics"],
        }

    selection_doc = {
        "generated_at_utc": utc_now(),
        "model_version": model_version,
        "protocol_hash": protocol_hash,
        "selection_objective": "min(tune_brier_match_balanced), ties -> logistic_regression -> lower_C_or_leaves",
        "selected_candidate_id": fitted["selected_spec"].candidate_id,
        "selected_model_family": fitted["selected_spec"].model_family,
        "selected_hyperparameters": dict(fitted["selected_spec"].hyperparameters),
        "candidates": fitted["candidate_records"],
        "selected_calibration_diagnostics": fitted["selected_calibration_diagnostics"],
        "baselines": {
            "class_prior": fitted["prior_baseline"].to_manifest_dict(),
            "soul_lead_logistic": fitted["soul_lead_baseline"].to_manifest_dict(),
            "soul_lead_sign": {"name": "soul_lead_sign", "tie_probability": 0.5},
        },
        "ablations": ablation_exports,
        "partition_coverage_non_test": {
            "fit": fitted["fit_coverage"],
            "tune": fitted["tune_coverage"],
            "calibrate": fitted["calibrate_coverage"],
        },
        "final_test_touched": False,
    }
    atomic_write_json(out_dir / "candidate_selection.json", json_safe(selection_doc))

    manifest_doc = {
        "schema_version": MODEL_SCHEMA_VERSION,
        "generated_at_utc": utc_now(),
        "model_version": model_version,
        "release_status": release_status,
        "production_approved": False,
        "protocol_hash": protocol_hash,
        "dataset_files_hash": dataset.dataset_files_hash,
        "split_manifest_hash": frozen_protocol["split_manifest"]["split_manifest_hash"],
        "feature_schema_hash": frozen_protocol["feature_schema_hash"],
        "semantics_manifest_hash": frozen_protocol["semantics_manifest_hash"],
        "code_source_hashes": frozen_protocol["code_source_hashes"],
        "bundle_file": bundle_path.name,
        "bundle_sha256": bundle_sha,
        "model_family": fitted["selected_spec"].model_family,
        "candidate_id": fitted["selected_spec"].candidate_id,
        "hyperparameters": dict(fitted["selected_spec"].hyperparameters),
        "feature_order": list(FULL_FEATURE_ORDER),
        "active_groups": list(REQUIRED_FEATURE_GROUPS),
        "preprocessor": fitted["selected_preprocessor"].to_manifest_dict(),
        "calibrator": fitted["selected_calibrator"].to_manifest_dict(),
        "coverage_policy": fitted["selected_coverage_policy"].to_dict(),
        "baselines": selection_doc["baselines"],
        "ablations": {
            name: {
                "bundle_file": info["bundle_file"],
                "bundle_sha256": info["bundle_sha256"],
                "active_groups": info["active_groups"],
            }
            for name, info in ablation_exports.items()
        },
        "final_test_evaluated": False,
        "final_test_receipt_sha256": None,
        "validity_assessment": {
            "status": "pending_final_test",
            "note": "Model validity is never inferred from match count alone; final test has not been evaluated.",
        },
    }
    atomic_write_json(out_dir / "model_manifest.json", json_safe(manifest_doc))
    return manifest_doc


def _assess_validity_and_negatives(
    *,
    frozen_protocol: Mapping[str, Any],
    test_coverage: Mapping[str, Any],
    eval_full: Mapping[str, Any],
    eval_full_uncal: Mapping[str, Any],
    eval_prior: Mapping[str, Any],
    eval_soul_logistic: Mapping[str, Any],
    eval_soul_sign: Mapping[str, Any],
    eval_ablations: Mapping[str, Mapping[str, Any]],
) -> tuple[str, dict[str, Any], list[str]]:
    """Assess empirical validity without ever claiming validity from match count alone."""
    is_fixture = bool(frozen_protocol.get("is_synthetic_fixture"))
    total_matches = int(frozen_protocol["dataset_summary"]["unique_matches"])
    blocking_reasons: list[str] = []
    negative_results: list[str] = []

    if is_fixture:
        blocking_reasons.append("Trained on synthetic test fixture, not real verified completed ranked matches.")
    if total_matches < PRODUCTION_MIN_UNIQUE_MATCHES:
        blocking_reasons.append(
            f"Total eligible unique matches ({total_matches}) < required production minimum ({PRODUCTION_MIN_UNIQUE_MATCHES})."
        )

    # Check timing coverage on test across short (<20m) and >20m bands.
    band_counts = {
        band: int(test_coverage["per_time_band"][band]["unique_match_count"])
        for band in TIME_BAND_NAMES
    }
    zero_bands = [b for b, cnt in band_counts.items() if cnt == 0]
    if zero_bands:
        blocking_reasons.append(f"Final test partition has 0 unique matches in time bands: {zero_bands}")
    low_bands = [b for b, cnt in band_counts.items() if 0 < cnt < 5]
    if low_bands:
        negative_results.append(
            f"Sparse final-test match coverage (<5 unique matches) in time bands: "
            f"{ {b: band_counts[b] for b in low_bands} }"
        )

    # Check feature-group null coverage on test.
    for gname in REQUIRED_FEATURE_GROUPS:
        ginfo = test_coverage["per_group"].get(gname, {})
        min_non_null = float(ginfo.get("min_feature_non_null_rate", 0.0))
        if min_non_null <= 0.0:
            blocking_reasons.append(f"Final test partition has 100% null feature(s) in required group {gname!r}.")
        elif min_non_null < 0.85 and gname in ("death_respawn", "inventory_unspent"):
            negative_results.append(
                f"Group {gname!r} had partial missingness on final test (min feature non-null rate={min_non_null:.3f})."
            )

    full_brier = eval_full["overall"]["match_balanced"]["brier"]
    uncal_brier = eval_full_uncal["overall"]["match_balanced"]["brier"]
    prior_brier = eval_prior["overall"]["match_balanced"]["brier"]
    soul_log_brier = eval_soul_logistic["overall"]["match_balanced"]["brier"]
    soul_sign_brier = eval_soul_sign["overall"]["match_balanced"]["brier"]

    if full_brier is None or prior_brier is None or full_brier >= prior_brier:
        blocking_reasons.append(
            f"Calibrated full model match-balanced test Brier ({full_brier}) did not improve over class_prior ({prior_brier})."
        )
    if full_brier is None or soul_log_brier is None or full_brier >= soul_log_brier:
        blocking_reasons.append(
            f"Calibrated full model match-balanced test Brier ({full_brier}) did not improve over soul_lead_logistic ({soul_log_brier})."
        )
    if full_brier is not None and uncal_brier is not None and full_brier > uncal_brier:
        negative_results.append(
            f"Sigmoid calibration slightly worsened match-balanced test Brier ({full_brier:.6f} vs uncalibrated {uncal_brier:.6f})."
        )
    if full_brier is not None and soul_sign_brier is not None and full_brier >= soul_sign_brier:
        negative_results.append(
            f"Calibrated full model did not beat non-parametric soul_lead_sign Brier ({full_brier:.6f} vs {soul_sign_brier:.6f})."
        )

    # Check ablations honestly — explicitly record negative/null findings!
    for abl_name, abl_eval in eval_ablations.items():
        abl_brier = abl_eval["overall"]["match_balanced"]["brier"]
        paired_ci = (
            (abl_eval["overall"].get("uncertainty") or {})
            .get("paired_brier_delta_vs_ref", {})
            .get("match_balanced", {})
        )
        # Note: in ablation evaluation, paired_ref_prob is full_probs, so delta = abl - full (>0 means full is better).
        if full_brier is not None and abl_brier is not None:
            if abl_brier <= full_brier:
                negative_results.append(
                    f"Negative ablation result: {abl_name} matched or beat full model on match-balanced test Brier "
                    f"({abl_brier:.6f} vs full {full_brier:.6f})."
                )
            elif paired_ci and paired_ci.get("ci95_low") is not None and float(paired_ci["ci95_low"]) <= 0.0:
                negative_results.append(
                    f"Uncertain ablation gain for {abl_name}: paired match-cluster 95% CI on (ablation - full) Brier "
                    f"[{paired_ci['ci95_low']:.6f}, {paired_ci['ci95_high']:.6f}] includes 0."
                )

    if is_fixture:
        release_status = "synthetic_test_fixture_only"
    elif blocking_reasons:
        release_status = "evaluated_experimental"
    else:
        release_status = "evaluated_production_candidate"

    assessment = {
        "release_status": release_status,
        "count_alone_sufficient": False,
        "measured_test_beats_class_prior": bool(
            full_brier is not None and prior_brier is not None and full_brier < prior_brier
        ),
        "measured_test_beats_soul_lead_logistic": bool(
            full_brier is not None and soul_log_brier is not None and full_brier < soul_log_brier
        ),
        "test_time_band_unique_matches": band_counts,
        "blocking_reasons": blocking_reasons,
        "negative_results_and_caveats": negative_results,
    }
    return release_status, assessment, negative_results


def _render_model_card(
    *,
    frozen_protocol: Mapping[str, Any],
    manifest: Mapping[str, Any],
    receipt: Mapping[str, Any],
) -> str:
    """Render an honest, reproducible MODEL_CARD.md with provenance, patches, coverage, and negatives."""
    eval_full = receipt["evaluations"]["full_calibrated"]
    eval_prior = receipt["evaluations"]["baseline_class_prior"]
    eval_soul_log = receipt["evaluations"]["baseline_soul_lead_logistic"]
    eval_soul_sign = receipt["evaluations"]["baseline_soul_lead_sign"]
    abl_death = receipt["evaluations"]["ablation_without_death_respawn"]
    abl_inv = receipt["evaluations"]["ablation_without_inventory"]
    validity = receipt["validity_assessment"]
    test_cov = receipt["test_coverage"]
    patches = frozen_protocol["dataset_summary"].get("source_patches") or {}

    def fmt(val: Any, digits: int = 4) -> str:
        if val is None:
            return "N/A"
        return f"{float(val):.{digits}f}"

    def fmt_ci(unc: Mapping[str, Any] | None, scheme: str, metric: str) -> str:
        if not unc:
            return "N/A"
        entry = (unc.get(scheme) or {}).get(metric) or {}
        lo, hi = entry.get("ci95_low"), entry.get("ci95_high")
        if lo is None or hi is None:
            return "N/A"
        return f"[{float(lo):.4f}, {float(hi):.4f}]"

    lines = [
        f"# Live v2 Time-Aware Model Card — `{manifest['model_version']}`",
        "",
        f"- **Release status:** `{manifest['release_status']}`",
        f"- **Selected candidate:** `{manifest['candidate_id']}` (`{manifest['model_family']}`)",
        f"- **Hyperparameters:** `{json.dumps(manifest['hyperparameters'], sort_keys=True)}`",
        f"- **Target:** `team_a_win` (`1` = `{TEAM_DISPLAY_NAMES[TEAM_A_KEY]}` / `Team0`, `0` = `{TEAM_DISPLAY_NAMES[TEAM_B_KEY]}` / `Team1`)",
        f"- **Protocol hash:** `{manifest['protocol_hash']}`",
        f"- **Dataset files hash:** `{manifest['dataset_files_hash']}`",
        f"- **Semantics manifest hash:** `{manifest['semantics_manifest_hash']}`",
        f"- **Bundle SHA-256:** `{manifest['bundle_sha256']}`",
        f"- **Evaluated at (UTC):** `{receipt['evaluated_at_utc']}`",
        "",
        "## Provenance & Cohort Coverage",
        "",
        f"- **Total eligible unique completed ranked matches:** {frozen_protocol['dataset_summary']['unique_matches']}",
        f"- **Short games (<20m) included:** {frozen_protocol['dataset_summary']['short_games_lt_20m']} (no >20m survival filter)",
        f"- **Games >=20m included:** {frozen_protocol['dataset_summary']['long_games_ge_20m']}",
        f"- **Source patches / game versions observed:** `{json.dumps(patches, sort_keys=True)}`",
        f"- **Chronological split (unique matches):** `{json.dumps(frozen_protocol['split_manifest']['counts_unique_matches'])}`",
        f"- **Boundary tie policy applied:** `{frozen_protocol['split_manifest']['tie_policy_applied']}`",
        f"- **Sample weighting:** `1 / n_frames_in_match` (match-balanced primary; row-weighted also reported)",
        "",
        "## Final Test Results (Evaluated Once on Frozen Held-Out Partition)",
        "",
        "| Model | Match-Bal Brier (95% CI) | Row-Wt Brier | Match-Bal LogLoss | Match-Bal AUROC | Match-Bal Acc |",
        "| --- | --- | --- | --- | --- | --- |",
    ]

    summary_rows = [
        ("Full calibrated", eval_full),
        ("Full uncalibrated", receipt["evaluations"]["full_uncalibrated"]),
        ("Baseline: class prior", eval_prior),
        ("Baseline: soul lead (logistic, tie=0.5)", eval_soul_log),
        ("Baseline: soul lead (sign, tie=0.5)", eval_soul_sign),
        ("Ablation: without death/respawn", abl_death),
        ("Ablation: without inventory/unspent", abl_inv),
    ]
    for label, ev in summary_rows:
        ov = ev["overall"]
        mb = ov["match_balanced"]
        rw = ov["row_weighted"]
        ci = fmt_ci(ov.get("uncertainty"), "match_balanced", "brier")
        lines.append(
            f"| {label} | {fmt(mb['brier'])} {ci} | {fmt(rw['brier'])} | "
            f"{fmt(mb['log_loss'])} | {fmt(mb['auroc'])} | {fmt(mb['accuracy'])} |"
        )

    lines.extend([
        "",
        "## Final Test Performance & Null Coverage by Time Band",
        "",
        "| Time Band | Unique Matches | Rows | Match-Bal Brier (95% CI) | Row-Wt Brier | Match-Bal AUROC | Death/Respawn Null Rate | Inventory Null Rate |",
        "| --- | ---: | ---: | --- | --- | --- | ---: | ---: |",
    ])
    for band in TIME_BAND_NAMES:
        bev = eval_full["time_bands"][band]
        bcov = test_cov["per_time_band"][band]
        mb = bev["match_balanced"]
        rw = bev["row_weighted"]
        ci = fmt_ci(bev.get("uncertainty"), "match_balanced", "brier")
        dr_null = bcov["group_mean_null_rate"].get("death_respawn", 1.0)
        inv_null = bcov["group_mean_null_rate"].get("inventory_unspent", 1.0)
        lines.append(
            f"| `{band}` | {bev['unique_match_count']} | {bev['row_count']} | "
            f"{fmt(mb['brier'])} {ci} | {fmt(rw['brier'])} | {fmt(mb['auroc'])} | "
            f"{dr_null:.4f} | {inv_null:.4f} |"
        )

    lines.extend([
        "",
        "## Feature-Group Coverage & Missingness on Final Test",
        "",
        "| Feature Group | Feature Count | All-Non-Null Rate | Min Feature Non-Null Rate | Unique Matches Fully Covered |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for gname in REQUIRED_FEATURE_GROUPS:
        ginfo = test_cov["per_group"].get(gname, {})
        lines.append(
            f"| `{gname}` | {ginfo.get('feature_count', 0)} | "
            f"{fmt(ginfo.get('all_columns_non_null_rate'))} | "
            f"{fmt(ginfo.get('min_feature_non_null_rate'))} | "
            f"{ginfo.get('unique_matches_with_all_columns', 0)} |"
        )

    lines.extend([
        "",
        "## Limitations, Blocking Reasons & Negative Results",
        "",
        "- Match count alone never certifies model validity; all measured test metrics, null rates, and time-band coverage must be reviewed.",
        "- Unknown inventory or unspent souls are never imputed as zero.",
        "- Manual coaching role tags and coach item milestones are excluded from ML inputs.",
        "- Historical ICT 324 frozen artifacts (`models/`, `model/`, `data/`, `examples/`) are untouched.",
    ])
    if validity["blocking_reasons"]:
        lines.append("")
        lines.append("### Blocking Reasons Preventing Production Promotion")
        for reason in validity["blocking_reasons"]:
            lines.append(f"- {reason}")
    if validity["negative_results_and_caveats"]:
        lines.append("")
        lines.append("### Observed Negative Results & Caveats")
        for item in validity["negative_results_and_caveats"]:
            lines.append(f"- {item}")
    else:
        lines.append("- No automated negative ablation/calibration flags triggered on this evaluation slice.")

    lines.append("")
    return "\n".join(lines)


def _evaluate_test_in_memory(
    *,
    dataset: CausalDataset,
    frozen_protocol: Mapping[str, Any],
    full_adapter: LiveV2ModelAdapter,
    ablation_adapters: Mapping[str, LiveV2ModelAdapter],
    prior_baseline: ClassPriorBaseline,
    soul_lead_baseline: SoulLeadLogisticBaseline,
    n_bootstrap: int,
    seed: int,
) -> dict[str, Any]:
    """Run the single frozen test evaluation routine across full model, baselines, and ablations."""
    test_ids = [int(x) for x in frozen_protocol["split_manifest"]["splits"]["test"]]
    test_split = dataset.build_split_data("test", test_ids, FULL_FEATURE_ORDER)
    test_coverage = summarize_split_coverage(test_split)

    full_cal_probs, full_raw_probs = full_adapter.predict_proba_matrix(test_split.X)

    prior_probs = prior_baseline.predict_proba(test_split.n_rows)
    souls_idx = FULL_FEATURE_ORDER.index("souls_difference")
    souls_diff = test_split.X[:, souls_idx]
    soul_log_probs = soul_lead_baseline.predict_proba(souls_diff)
    soul_sign_probs = predict_soul_lead_sign_baseline(souls_diff)

    abl_probs: dict[str, np.ndarray] = {}
    for abl_name, adapter in ablation_adapters.items():
        abl_split = dataset.build_split_data("test", test_ids, adapter.feature_order)
        probs_cal, _probs_raw = adapter.predict_proba_matrix(abl_split.X)
        abl_probs[abl_name] = probs_cal

    eval_full = evaluate_predictions_with_bands(
        test_split, full_cal_probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=soul_log_probs
    )
    eval_full_uncal = evaluate_predictions_with_bands(
        test_split, full_raw_probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=full_cal_probs
    )
    eval_prior = evaluate_predictions_with_bands(
        test_split, prior_probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=full_cal_probs
    )
    eval_soul_log = evaluate_predictions_with_bands(
        test_split, soul_log_probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=full_cal_probs
    )
    eval_soul_sign = evaluate_predictions_with_bands(
        test_split, soul_sign_probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=full_cal_probs
    )
    eval_ablations = {
        abl_name: evaluate_predictions_with_bands(
            test_split, probs, n_bootstrap=n_bootstrap, seed=seed, paired_ref_prob=full_cal_probs
        )
        for abl_name, probs in abl_probs.items()
    }

    release_status, validity_assessment, _negatives = _assess_validity_and_negatives(
        frozen_protocol=frozen_protocol,
        test_coverage=test_coverage,
        eval_full=eval_full,
        eval_full_uncal=eval_full_uncal,
        eval_prior=eval_prior,
        eval_soul_logistic=eval_soul_log,
        eval_soul_sign=eval_soul_sign,
        eval_ablations=eval_ablations,
    )

    predictions: list[dict[str, Any]] = []
    for i in range(test_split.n_rows):
        p_full = float(full_cal_probs[i])
        predictions.append({
            "match_id": int(test_split.match_ids[i]),
            "observed_seconds": float(test_split.observed_seconds[i]),
            "time_band": test_split.time_bands[i],
            "y_true_team_a_win": int(test_split.y[i]),
            "weight_match_balanced": float(test_split.weights_match_balanced[i]),
            "prob_team_a_full": p_full,
            "prob_team_b_full": float(1.0 - p_full),
            "prob_team_a_full_uncalibrated": float(full_raw_probs[i]),
            "prob_team_a_class_prior": float(prior_probs[i]),
            "prob_team_a_soul_lead_logistic": float(soul_log_probs[i]),
            "prob_team_a_soul_lead_sign": float(soul_sign_probs[i]),
            "prob_team_a_without_death_respawn": float(abl_probs["without_death_respawn"][i]),
            "prob_team_a_without_inventory": float(abl_probs["without_inventory"][i]),
        })

    return {
        "test_coverage": test_coverage,
        "evaluations": {
            "full_calibrated": eval_full,
            "full_uncalibrated": eval_full_uncal,
            "baseline_class_prior": eval_prior,
            "baseline_soul_lead_logistic": eval_soul_log,
            "baseline_soul_lead_sign": eval_soul_sign,
            "ablation_without_death_respawn": eval_ablations["without_death_respawn"],
            "ablation_without_inventory": eval_ablations["without_inventory"],
        },
        "release_status": release_status,
        "validity_assessment": validity_assessment,
        "predictions": predictions,
    }


def evaluate_final_test(
    *,
    dataset_dir: Path | str,
    version_dir: Path | str,
    n_bootstrap: int = DEFAULT_BOOTSTRAP_REPLICATES,
    _allow_fixture_min_matches: int | None = None,
    _allow_external_temp_output: bool = False,
) -> dict[str, Any]:
    """Stage 3: Evaluate frozen held-out final test ONCE, saving all test predictions + MODEL_CARD.md."""
    out_dir = validate_version_output_dir(version_dir, allow_external_temp=_allow_external_temp_output)
    receipt_path = out_dir / "final_test_receipt.json"
    if receipt_path.exists():
        raise FinalTestAlreadyEvaluatedError(
            f"Final test has already been evaluated for {out_dir} ({receipt_path}). "
            "Repeated final-test evaluations are blocked; use reproduce_final_test() for deterministic verification."
        )

    frozen_path = out_dir / "frozen_protocol.json"
    manifest_path = out_dir / "model_manifest.json"
    bundle_path = out_dir / "model_bundle.joblib"
    for req in (frozen_path, manifest_path, bundle_path):
        if not req.exists():
            raise ProtocolMismatchError(f"Required frozen artifact missing before final test: {req}")

    frozen_protocol = json.loads(frozen_path.read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    is_fixture = _allow_fixture_min_matches is not None
    if frozen_protocol.get("is_synthetic_fixture") and not is_fixture:
        raise SemanticsVerificationError(
            "Cannot run production final evaluation on a synthetic_fixture protocol"
        )
    min_matches = int(_allow_fixture_min_matches) if is_fixture else PRODUCTION_MIN_UNIQUE_MATCHES

    dataset = load_dataset(dataset_dir, min_unique_matches=min_matches, strict_features=True)
    _verify_frozen_protocol_consistency(frozen_protocol, dataset)

    for hash_key, expected_val in (
        ("protocol_hash", frozen_protocol.get("protocol_hash")),
        ("dataset_files_hash", dataset.dataset_files_hash),
        ("split_manifest_hash", frozen_protocol["split_manifest"]["split_manifest_hash"]),
        ("feature_schema_hash", frozen_protocol.get("feature_schema_hash")),
        ("semantics_manifest_hash", frozen_protocol.get("semantics_manifest_hash")),
    ):
        if manifest.get(hash_key) != expected_val:
            raise ProtocolMismatchError(
                f"model_manifest.json {hash_key} does not match frozen protocol ({manifest.get(hash_key)!r} != {expected_val!r})"
            )

    full_adapter = LiveV2ModelAdapter.load(bundle_path, manifest_path=manifest_path, verify_manifest=True)
    if full_adapter.protocol_hash != frozen_protocol.get("protocol_hash"):
        raise ProtocolMismatchError("Loaded model_bundle.joblib protocol_hash does not match frozen_protocol.json")
    ablation_adapters: dict[str, LiveV2ModelAdapter] = {}
    for abl_name in ("without_death_respawn", "without_inventory"):
        abl_info = manifest["ablations"][abl_name]
        abl_path = out_dir / abl_info["bundle_file"]
        if file_sha256(abl_path) != abl_info["bundle_sha256"]:
            raise ProtocolMismatchError(f"Ablation bundle hash mismatch for {abl_path}")
        abl_adapter = LiveV2ModelAdapter.load(abl_path, verify_manifest=False)
        if abl_adapter.protocol_hash != frozen_protocol.get("protocol_hash"):
            raise ProtocolMismatchError(f"Ablation bundle {abl_name!r} protocol_hash does not match frozen_protocol.json")
        ablation_adapters[abl_name] = abl_adapter

    seed = int(frozen_protocol["seed"])
    prior_baseline = ClassPriorBaseline.from_manifest_dict(manifest["baselines"]["class_prior"])
    soul_lead_baseline = SoulLeadLogisticBaseline.from_manifest_dict(manifest["baselines"]["soul_lead_logistic"])

    result = _evaluate_test_in_memory(
        dataset=dataset,
        frozen_protocol=frozen_protocol,
        full_adapter=full_adapter,
        ablation_adapters=ablation_adapters,
        prior_baseline=prior_baseline,
        soul_lead_baseline=soul_lead_baseline,
        n_bootstrap=int(n_bootstrap),
        seed=seed,
    )

    receipt_doc = {
        "schema_version": "live-v2-final-test-receipt-1",
        "evaluated_at_utc": utc_now(),
        "model_version": manifest["model_version"],
        "release_status": result["release_status"],
        "protocol_hash": frozen_protocol["protocol_hash"],
        "dataset_files_hash": dataset.dataset_files_hash,
        "split_manifest_hash": frozen_protocol["split_manifest"]["split_manifest_hash"],
        "feature_schema_hash": frozen_protocol["feature_schema_hash"],
        "semantics_manifest_hash": frozen_protocol["semantics_manifest_hash"],
        "code_source_hashes": frozen_protocol["code_source_hashes"],
        "bundle_sha256": manifest["bundle_sha256"],
        "selected_candidate_id": manifest["candidate_id"],
        "selected_model_family": manifest["model_family"],
        "selected_hyperparameters": manifest["hyperparameters"],
        "n_bootstrap": int(n_bootstrap),
        "bootstrap_seed": seed,
        "source_patches": frozen_protocol["dataset_summary"]["source_patches"],
        "test_coverage": result["test_coverage"],
        "evaluations": result["evaluations"],
        "validity_assessment": result["validity_assessment"],
        "test_prediction_count": len(result["predictions"]),
        "test_predictions": result["predictions"],
    }
    atomic_write_json(receipt_path, json_safe(receipt_doc))
    receipt_sha = file_sha256(receipt_path)

    # Update manifest with measured final test status and receipt hash (bundle itself stays immutable).
    updated_manifest = dict(manifest)
    updated_manifest["release_status"] = result["release_status"]
    updated_manifest["production_approved"] = bool(result["release_status"] == "evaluated_production_candidate")
    updated_manifest["final_test_evaluated"] = True
    updated_manifest["final_test_evaluated_at_utc"] = receipt_doc["evaluated_at_utc"]
    updated_manifest["final_test_receipt_file"] = receipt_path.name
    updated_manifest["final_test_receipt_sha256"] = receipt_sha
    updated_manifest["validity_assessment"] = result["validity_assessment"]
    updated_manifest["measured_test_summary"] = {
        "unique_match_count": result["test_coverage"]["unique_match_count"],
        "row_count": result["test_coverage"]["row_count"],
        "full_calibrated_overall": result["evaluations"]["full_calibrated"]["overall"],
        "test_time_band_unique_matches": result["validity_assessment"]["test_time_band_unique_matches"],
    }
    atomic_write_json(manifest_path, json_safe(updated_manifest))

    model_card_md = _render_model_card(
        frozen_protocol=frozen_protocol,
        manifest=updated_manifest,
        receipt=receipt_doc,
    )
    atomic_write_bytes(out_dir / "MODEL_CARD.md", model_card_md.encode("utf-8"))
    return receipt_doc


def reproduce_final_test(
    *,
    dataset_dir: Path | str,
    semantics_manifest: Path | str | Mapping[str, Any],
    version_dir: Path | str,
    _allow_fixture_min_matches: int | None = None,
    _allow_external_temp_output: bool = False,
) -> dict[str, Any]:
    """Stage 4: Strict deterministic reproduction verifying exact hash and prediction parity."""
    out_dir = validate_version_output_dir(version_dir, allow_external_temp=_allow_external_temp_output)
    frozen_path = out_dir / "frozen_protocol.json"
    receipt_path = out_dir / "final_test_receipt.json"
    manifest_path = out_dir / "model_manifest.json"
    for req in (frozen_path, receipt_path, manifest_path):
        if not req.exists():
            raise ProtocolMismatchError(f"Cannot reproduce: missing finalized artifact {req}")

    frozen_protocol = json.loads(frozen_path.read_text(encoding="utf-8"))
    saved_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    saved_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    is_fixture = _allow_fixture_min_matches is not None
    min_matches = int(_allow_fixture_min_matches) if is_fixture else PRODUCTION_MIN_UNIQUE_MATCHES
    semantics = load_and_validate_semantics_manifest(
        semantics_manifest,
        allow_synthetic_fixture=is_fixture,
    )
    dataset = load_dataset(dataset_dir, min_unique_matches=min_matches, strict_features=True)
    _verify_frozen_protocol_consistency(frozen_protocol, dataset, semantics)

    if saved_receipt.get("protocol_hash") != frozen_protocol["protocol_hash"]:
        raise ProtocolMismatchError("Saved final_test_receipt protocol_hash disagrees with frozen_protocol.json")
    if saved_manifest.get("protocol_hash") != frozen_protocol["protocol_hash"]:
        raise ProtocolMismatchError("Saved model_manifest protocol_hash disagrees with frozen_protocol.json")

    seed = int(frozen_protocol["seed"])
    n_bootstrap = int(saved_receipt["n_bootstrap"])

    # Re-run fitting, selection, calibration, ablations, and test evaluation completely in memory.
    fitted = _fit_stage_in_memory(dataset=dataset, frozen_protocol=frozen_protocol, seed=seed)
    if fitted["selected_spec"].candidate_id != saved_manifest["candidate_id"]:
        raise ProtocolMismatchError(
            f"Reproduction candidate mismatch: reproduced {fitted['selected_spec'].candidate_id!r} "
            f"vs saved {saved_manifest['candidate_id']!r}"
        )

    # Verify exact frozen parameter parity across baselines and calibrator BEFORE evaluating test.
    saved_prior = ClassPriorBaseline.from_manifest_dict(saved_manifest["baselines"]["class_prior"])
    saved_soul = SoulLeadLogisticBaseline.from_manifest_dict(saved_manifest["baselines"]["soul_lead_logistic"])
    repro_prior = ClassPriorBaseline.from_manifest_dict(fitted["prior_baseline"].to_manifest_dict())
    repro_soul = SoulLeadLogisticBaseline.from_manifest_dict(fitted["soul_lead_baseline"].to_manifest_dict())

    param_diffs = {
        "class_prior.fit_match_balanced_prior": abs(repro_prior.prior_prob_ - saved_prior.prior_prob_),
        "soul_lead_logistic.scale": abs(repro_soul.scale_ - saved_soul.scale_),
        "soul_lead_logistic.slope": abs(repro_soul.slope_ - saved_soul.slope_),
        "calibrator.slope": abs(
            float(fitted["selected_calibrator"].slope_) - float(saved_manifest["calibrator"]["slope"])
        ),
        "calibrator.intercept": abs(
            float(fitted["selected_calibrator"].intercept_) - float(saved_manifest["calibrator"]["intercept"])
        ),
    }
    worst_param_key, worst_param_diff = max(param_diffs.items(), key=lambda kv: kv[1])
    if worst_param_diff > REPRODUCTION_MAX_ABS_TOL:
        raise ProtocolMismatchError(
            f"Deterministic reproduction parameter drift on {worst_param_key}: "
            f"abs_diff={worst_param_diff:.3e} > {REPRODUCTION_MAX_ABS_TOL:.1e} (all={param_diffs})"
        )

    full_adapter = LiveV2ModelAdapter({
        "schema_version": MODEL_SCHEMA_VERSION,
        "model_version": saved_manifest["model_version"],
        "release_status": saved_manifest["release_status"],
        "model_family": fitted["selected_spec"].model_family,
        "candidate_id": fitted["selected_spec"].candidate_id,
        "hyperparameters": dict(fitted["selected_spec"].hyperparameters),
        "feature_order": FULL_FEATURE_ORDER,
        "active_groups": REQUIRED_FEATURE_GROUPS,
        "preprocessor": fitted["selected_preprocessor"],
        "estimator": fitted["selected_estimator"],
        "calibrator": fitted["selected_calibrator"],
        "coverage_policy": fitted["selected_coverage_policy"],
        "protocol_hash": frozen_protocol["protocol_hash"],
    })
    ablation_adapters = {
        abl_name: LiveV2ModelAdapter({
            "schema_version": MODEL_SCHEMA_VERSION,
            "model_version": f"{saved_manifest['model_version']}__{abl_name}",
            "release_status": saved_manifest["release_status"],
            "model_family": fitted["selected_spec"].model_family,
            "candidate_id": fitted["selected_spec"].candidate_id,
            "hyperparameters": dict(fitted["selected_spec"].hyperparameters),
            "feature_order": abl["feature_order"],
            "active_groups": abl["active_groups"],
            "preprocessor": abl["preprocessor"],
            "estimator": abl["estimator"],
            "calibrator": abl["calibrator"],
            "coverage_policy": abl["coverage_policy"],
            "protocol_hash": frozen_protocol["protocol_hash"],
        })
        for abl_name, abl in fitted["ablations"].items()
    }

    reproduced = _evaluate_test_in_memory(
        dataset=dataset,
        frozen_protocol=frozen_protocol,
        full_adapter=full_adapter,
        ablation_adapters=ablation_adapters,
        prior_baseline=repro_prior,
        soul_lead_baseline=repro_soul,
        n_bootstrap=n_bootstrap,
        seed=seed,
    )

    saved_preds = saved_receipt["test_predictions"]
    repro_preds = reproduced["predictions"]
    if len(saved_preds) != len(repro_preds):
        raise ProtocolMismatchError(
            f"Reproduced test prediction count ({len(repro_preds)}) != saved ({len(saved_preds)})"
        )

    prob_keys = (
        "prob_team_a_full",
        "prob_team_b_full",
        "prob_team_a_full_uncalibrated",
        "prob_team_a_class_prior",
        "prob_team_a_soul_lead_logistic",
        "prob_team_a_soul_lead_sign",
        "prob_team_a_without_death_respawn",
        "prob_team_a_without_inventory",
    )
    max_abs_diff_by_key: dict[str, float] = {key: 0.0 for key in prob_keys}
    for s_row, r_row in zip(saved_preds, repro_preds):
        if s_row["match_id"] != r_row["match_id"] or not math.isclose(
            float(s_row["observed_seconds"]), float(r_row["observed_seconds"]), rel_tol=0.0, abs_tol=1e-9
        ):
            raise ProtocolMismatchError("Reproduced test prediction ordering drifted from saved receipt")
        for key in prob_keys:
            diff = abs(float(s_row[key]) - float(r_row[key]))
            if diff > max_abs_diff_by_key[key]:
                max_abs_diff_by_key[key] = diff

    worst_key, max_abs_diff = max(max_abs_diff_by_key.items(), key=lambda kv: kv[1])
    if max_abs_diff > REPRODUCTION_MAX_ABS_TOL:
        raise ProtocolMismatchError(
            f"Deterministic reproduction failed on {worst_key}: "
            f"max_abs_diff={max_abs_diff:.3e} > {REPRODUCTION_MAX_ABS_TOL:.1e} "
            f"(by_key={max_abs_diff_by_key})"
        )

    repro_doc = {
        "schema_version": "live-v2-reproduction-receipt-1",
        "reproduced_at_utc": utc_now(),
        "model_version": saved_manifest["model_version"],
        "protocol_hash": frozen_protocol["protocol_hash"],
        "dataset_files_hash": dataset.dataset_files_hash,
        "semantics_manifest_hash": semantics.canonical_hash,
        "code_source_hashes": frozen_protocol["code_source_hashes"],
        "candidate_id_matched": True,
        "test_prediction_count": len(repro_preds),
        "worst_prediction_key": worst_key,
        "max_abs_prediction_diff": max_abs_diff,
        "max_abs_diff_by_key": max_abs_diff_by_key,
        "parameter_abs_diffs": param_diffs,
        "tolerance": REPRODUCTION_MAX_ABS_TOL,
        "deterministic_parity_passed": True,
    }
    atomic_write_json(out_dir / "reproduction_receipt.json", json_safe(repro_doc))
    return repro_doc


def train(
    *,
    dataset_dir: Path | str,
    semantics_manifest: Path | str | Mapping[str, Any],
    version_dir: Path | str,
    model_version: str,
    tie_policy: str = "group_ties",
    seed: int = DEFAULT_SEED,
    n_bootstrap: int = DEFAULT_BOOTSTRAP_REPLICATES,
    _allow_fixture_min_matches: int | None = None,
    _allow_external_temp_output: bool = False,
) -> dict[str, Any]:
    """Run the complete frozen Live v2 pipeline (freeze -> fit/select/calibrate -> final test once).

    Fails closed if:
    - Target version directory already exists with candidate/frozen/final checkpoints (no reuse).
    - Semantics verification manifest is missing or any required feature group is unverified.
    - Required feature groups are missing, all-null, or have no usable variation.
    - Fewer than 500 unique eligible completed ranked matches exist (outside private test fixture bypass).
    """
    out_dir = validate_version_output_dir(version_dir, allow_external_temp=_allow_external_temp_output)
    for existing_artifact in (
        "frozen_protocol.json",
        "model_bundle.joblib",
        "model_manifest.json",
        "candidate_selection.json",
        "final_test_receipt.json",
    ):
        if (out_dir / existing_artifact).exists():
            raise CheckpointReuseError(
                f"train() refuses checkpoint reuse: {out_dir / existing_artifact} already exists."
            )

    frozen = freeze_protocol(
        dataset_dir=dataset_dir,
        semantics_manifest=semantics_manifest,
        version_dir=out_dir,
        model_version=model_version,
        tie_policy=tie_policy,
        seed=seed,
        _allow_fixture_min_matches=_allow_fixture_min_matches,
        _allow_external_temp_output=_allow_external_temp_output,
    )
    fitted_manifest = fit_and_select(
        dataset_dir=dataset_dir,
        semantics_manifest=semantics_manifest,
        version_dir=out_dir,
        _allow_fixture_min_matches=_allow_fixture_min_matches,
        _allow_external_temp_output=_allow_external_temp_output,
    )
    final_receipt = evaluate_final_test(
        dataset_dir=dataset_dir,
        version_dir=out_dir,
        n_bootstrap=n_bootstrap,
        _allow_fixture_min_matches=_allow_fixture_min_matches,
        _allow_external_temp_output=_allow_external_temp_output,
    )
    return {
        "version_dir": str(out_dir),
        "model_version": model_version,
        "protocol_hash": frozen["protocol_hash"],
        "bundle_sha256": fitted_manifest["bundle_sha256"],
        "selected_candidate_id": fitted_manifest["candidate_id"],
        "release_status": final_receipt["release_status"],
        "final_test_overall_full": final_receipt["evaluations"]["full_calibrated"]["overall"],
        "validity_assessment": final_receipt["validity_assessment"],
    }


# ---------------------------------------------------------------------------
# Standalone CLI: python -m deadlock_live.v2.training <freeze|fit|finalize|reproduce|train>
# Production CLI intentionally has NO flag to bypass min_unique_matches=500 or live-v2/ bounds.
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m deadlock_live.v2.training",
        description="Offline time-aware Live v2 protocol freeze, candidate fit/calibration, final evaluation, and reproduction.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_freeze = sub.add_parser("freeze", help="Freeze dataset, chronological split, feature schema, semantics, and source hashes.")
    p_freeze.add_argument("--dataset-dir", required=True, help="Explicit directory of sanitized per-match JSON files.")
    p_freeze.add_argument("--semantics-manifest", required=True, help="Path to verified semantics manifest JSON.")
    p_freeze.add_argument("--version", required=True, help="Version identifier (created under --output-root/<version>).")
    p_freeze.add_argument("--output-root", default=str(DEFAULT_MODELS_ROOT), help="Versioned models root inside live-v2/.")
    p_freeze.add_argument("--tie-policy", choices=("group_ties", "deterministic_order"), default="group_ties")
    p_freeze.add_argument("--seed", type=int, default=DEFAULT_SEED)

    p_fit = sub.add_parser("fit", help="Fit candidates on fit, select on tune, calibrate on calibrate (never touches test).")
    p_fit.add_argument("--dataset-dir", required=True, help="Explicit directory of sanitized per-match JSON files.")
    p_fit.add_argument("--semantics-manifest", required=True, help="Path to verified semantics manifest JSON.")
    p_fit.add_argument("--version-dir", required=True, help="Existing version folder inside live-v2/ with frozen_protocol.json.")

    p_fin = sub.add_parser("finalize", help="Evaluate frozen held-out final test ONCE and write receipt + MODEL_CARD.md.")
    p_fin.add_argument("--dataset-dir", required=True, help="Explicit directory of sanitized per-match JSON files.")
    p_fin.add_argument("--version-dir", required=True, help="Existing fitted version folder inside live-v2/.")
    p_fin.add_argument("--n-bootstrap", type=int, default=DEFAULT_BOOTSTRAP_REPLICATES)

    p_rep = sub.add_parser("reproduce", help="Verify exact deterministic reproduction against an existing finalized version.")
    p_rep.add_argument("--dataset-dir", required=True, help="Explicit directory of sanitized per-match JSON files.")
    p_rep.add_argument("--semantics-manifest", required=True, help="Path to verified semantics manifest JSON.")
    p_rep.add_argument("--version-dir", required=True, help="Existing finalized version folder inside live-v2/.")

    p_train = sub.add_parser("train", help="Run freeze -> fit -> finalize in one fresh version folder under live-v2/.")
    p_train.add_argument("--dataset-dir", required=True, help="Explicit directory of sanitized per-match JSON files.")
    p_train.add_argument("--semantics-manifest", required=True, help="Path to verified semantics manifest JSON.")
    p_train.add_argument("--version", required=True, help="Version identifier (created under --output-root/<version>).")
    p_train.add_argument("--output-root", default=str(DEFAULT_MODELS_ROOT), help="Versioned models root inside live-v2/.")
    p_train.add_argument("--tie-policy", choices=("group_ties", "deterministic_order"), default="group_ties")
    p_train.add_argument("--seed", type=int, default=DEFAULT_SEED)
    p_train.add_argument("--n-bootstrap", type=int, default=DEFAULT_BOOTSTRAP_REPLICATES)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.command == "freeze":
        if any(tok in str(args.version) for tok in ("/", "\\", "..")):
            raise ProtectedPathError(f"Invalid version identifier (path traversal disallowed): {args.version!r}")
        version_dir = Path(args.output_root) / str(args.version)
        doc = freeze_protocol(
            dataset_dir=args.dataset_dir,
            semantics_manifest=args.semantics_manifest,
            version_dir=version_dir,
            model_version=str(args.version),
            tie_policy=args.tie_policy,
            seed=int(args.seed),
        )
        summary = {
            "command": "freeze",
            "version_dir": str(version_dir),
            "model_version": doc["model_version"],
            "protocol_hash": doc["protocol_hash"],
            "unique_matches": doc["dataset_summary"]["unique_matches"],
            "splits": doc["split_manifest"]["counts_unique_matches"],
        }
        print(json.dumps(json_safe(summary), indent=2))
        return 0

    if args.command == "fit":
        manifest = fit_and_select(
            dataset_dir=args.dataset_dir,
            semantics_manifest=args.semantics_manifest,
            version_dir=args.version_dir,
        )
        summary = {
            "command": "fit",
            "version_dir": str(args.version_dir),
            "model_version": manifest["model_version"],
            "selected_candidate_id": manifest["candidate_id"],
            "bundle_sha256": manifest["bundle_sha256"],
            "release_status": manifest["release_status"],
            "final_test_evaluated": manifest["final_test_evaluated"],
        }
        print(json.dumps(json_safe(summary), indent=2))
        return 0

    if args.command == "finalize":
        receipt = evaluate_final_test(
            dataset_dir=args.dataset_dir,
            version_dir=args.version_dir,
            n_bootstrap=int(args.n_bootstrap),
        )
        summary = {
            "command": "finalize",
            "version_dir": str(args.version_dir),
            "model_version": receipt["model_version"],
            "release_status": receipt["release_status"],
            "test_prediction_count": receipt["test_prediction_count"],
            "full_calibrated_brier_match_balanced": receipt["evaluations"]["full_calibrated"]["overall"]["match_balanced"]["brier"],
            "validity_assessment": receipt["validity_assessment"],
        }
        print(json.dumps(json_safe(summary), indent=2))
        return 0

    if args.command == "reproduce":
        repro = reproduce_final_test(
            dataset_dir=args.dataset_dir,
            semantics_manifest=args.semantics_manifest,
            version_dir=args.version_dir,
        )
        print(json.dumps(json_safe(repro), indent=2))
        return 0

    if args.command == "train":
        if any(tok in str(args.version) for tok in ("/", "\\", "..")):
            raise ProtectedPathError(f"Invalid version identifier (path traversal disallowed): {args.version!r}")
        version_dir = Path(args.output_root) / str(args.version)
        summary = train(
            dataset_dir=args.dataset_dir,
            semantics_manifest=args.semantics_manifest,
            version_dir=version_dir,
            model_version=str(args.version),
            tie_policy=args.tie_policy,
            seed=int(args.seed),
            n_bootstrap=int(args.n_bootstrap),
        )
        print(json.dumps(json_safe(summary), indent=2))
        return 0

    parser.error(f"Unknown command: {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))


__all__ = [
    "CODE_SOURCE_RELPATHS",
    "CandidateSpec",
    "CausalDataset",
    "CheckpointReuseError",
    "ClassPriorBaseline",
    "DEFAULT_BOOTSTRAP_REPLICATES",
    "DEFAULT_MODELS_ROOT",
    "DEFAULT_SEED",
    "DEFAULT_SPLIT_RATIOS",
    "FeatureVerificationError",
    "FinalTestAlreadyEvaluatedError",
    "InsufficientDataError",
    "MatchRecord",
    "PRODUCTION_MIN_UNIQUE_MATCHES",
    "PROTOCOL_SCHEMA_VERSION",
    "ProtectedPathError",
    "ProtocolMismatchError",
    "REPRODUCTION_MAX_ABS_TOL",
    "SEMANTICS_SCHEMA_VERSION",
    "SemanticsVerificationError",
    "SemanticsVerificationManifest",
    "SoulLeadLogisticBaseline",
    "SplitAssignment",
    "SplitData",
    "TUNE_TIE_TOLERANCE",
    "TrainingDataError",
    "TrainingError",
    "assign_chronological_match_splits",
    "build_arg_parser",
    "build_candidate_grid",
    "compute_calibration_bins_10",
    "compute_code_source_hashes",
    "compute_match_cluster_bootstrap",
    "compute_point_metrics",
    "evaluate_final_test",
    "evaluate_predictions_with_bands",
    "fit_and_select",
    "freeze_protocol",
    "load_and_validate_semantics_manifest",
    "load_dataset",
    "main",
    "predict_soul_lead_sign_baseline",
    "reproduce_final_test",
    "select_best_candidate",
    "summarize_split_coverage",
    "train",
    "validate_fit_feature_groups",
    "validate_version_output_dir",
]
