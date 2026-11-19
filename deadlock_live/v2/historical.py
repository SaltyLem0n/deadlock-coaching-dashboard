"""Hosted historical SQL jobs, zstd artifact decoding, replay discovery, causal reconstruction, and pilot runner."""

from __future__ import annotations

from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
import csv
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import gzip
import hashlib
import io
import json
import math
from pathlib import Path
import queue
import statistics
import threading
import time
from typing import Any, Callable, Mapping, Sequence
from urllib.parse import urlparse

import requests

try:
    from compression import zstd as _stdlib_zstd
except ImportError:  # pragma: no cover - Python <3.14 fallback
    _stdlib_zstd = None

try:  # pragma: no cover - optional fallback for Python <3.14
    import zstandard as _zstandard_pkg
except ImportError:
    _zstandard_pkg = None

from .budget import (
    BoundedHttpClient,
    BudgetExceededError,
    CrossProcessFileLock,
    DiskCache,
    HttpClientError,
    OwnerLease,
    RateLimitError,
    atomic_write_json,
    sanitize_url,
    utc_now,
)
from .decoding import (
    TIME_ORIGIN_MATCH_RELATIVE,
    TIME_ORIGIN_SERVER_ABSOLUTE,
    VALID_TIME_ORIGINS,
    BinaryDecodeError,
    ClockContext,
    ControllerUpgradesSpec,
    HeroPawnResolver,
    InventoryDecoder,
    ItemCatalog,
    LifeStateDecoder,
    TimingSemanticsSpec,
    UpgradeInfoSpec,
    decode_connected_state,
    decode_controller_upgrades_inventory,
    decode_entity_handle,
    decode_lobby_slot,
    inspect_binary_array_samples,
    parse_optional_bool,
    parse_optional_float,
    parse_optional_int,
)
from .schema import (
    CLOCK_CANDIDATE_FIELDS,
    CLOCK_CORE_FIELDS,
    CONTROLLER_CANDIDATE_FIELDS,
    CONTROLLER_CORE_FIELDS,
    CONTROLLER_LIST_TRANSITION_ALIASES,
    CONTROLLER_SCALAR_TRANSITION_ALIASES,
    DEFAULT_API_BASE,
    PATH_DEMO_QUERY,
    PATH_DEMO_QUERY_JOB,
    PATH_MATCHES_METADATA,
    PATH_MATCH_METADATA_BY_ID,
    PATH_MATCH_SALTS_BY_ID,
    PAWN_CANDIDATE_FIELDS,
    PAWN_SCALAR_TRANSITION_ALIASES,
    CapabilityAuditor,
    DemoSchemaCatalog,
    OpenApiWireAdapter,
    SchemaContractError,
    build_historical_asof_sql,
    build_historical_full_sql,
    build_historical_unified_sql,
)
from .semantics import (
    CausalFeatureAdapter,
    SemanticsStatusContract,
    build_clock_context,
    build_connected_upgrades_spec,
    build_verified_life_semantics_spec,
    compute_file_sha256,
    is_causal_in_progress_clock,
    load_semantics_contract,
    verify_cached_replay_semantics,
)

PATH_LAKE_SQL = "/v1/sql"
DEFAULT_LAKE_SQL_MIN_INTERVAL_SECONDS = 31.0  # /v1/sql allows 2 req/min, 20 req/hr

LIVE_TEAM_SIDES: dict[int, str] = {2: "team_a", 3: "team_b"}
METADATA_TEAM_SIDES: dict[str, str] = {"Team0": "team_a", "Team1": "team_b"}
TEAM_DISPLAY_NAMES: dict[str, str] = {"team_a": "Hidden King", "team_b": "The Archmother"}
CORE_STAT_FIELDS = ("souls", "kills", "deaths", "assists")
FORBIDDEN_FEATURE_COLUMNS = frozenset({
    "match_id",
    "team_a_win",
    "winning_team",
    "start_time_utc",
    "duration_s",
    "split",
    "partition",
    "retrieved_at_utc",
})

PENDING_JOB_STATUSES = frozenset({"pending", "queued", "running", "processing", "in_progress", "created", "submitted"})
COMPLETE_JOB_STATUSES = frozenset({"completed", "complete", "done", "succeeded", "success", "finished"})
FAILED_JOB_STATUSES = frozenset({"failed", "error", "cancelled", "canceled", "expired", "aborted"})

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
GZIP_MAGIC = b"\x1f\x8b"
PARQUET_MAGIC = b"PAR1"
DEFAULT_MAX_DECOMPRESSED_BYTES = 100_000_000
DEFAULT_PILOT_BUDGET_BYTES = 500_000_000
DEFAULT_NEGATIVE_AVAILABILITY_TTL_SECONDS = 86_400.0


class HistoricalJobError(RuntimeError):
    """Raised when a hosted historical demo SQL job fails, times out, or returns an unexpected shape."""


class NoReplayAvailableError(HistoricalJobError):
    """Raised explicitly when a match lacks replay/demo salts (HTTP 404), distinct from schema errors."""

    def __init__(self, message: str, *, match_id: int | None = None, http_status: int | None = 404):
        super().__init__(message)
        self.match_id = match_id
        self.http_status = http_status


class UnsupportedResultFormatError(HistoricalJobError):
    """Raised when a job result uses a binary format (such as Parquet) not supported in .venv."""


class _CohortStopRequested(Exception):
    """Internal signal raised when a bounded cohort worker stops before issuing new work."""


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


def sanitize_match_metadata(match: Mapping[str, Any], *, retrieved_at_utc: str) -> dict[str, Any]:
    """Extract sanitized match metadata while verifying 12 distinct human accounts when present.

    Steam ``account_id`` and player names are NEVER retained in the output. When reading
    pre-sanitized metadata files that omit ``account_id``, ``distinct_accounts`` is left as
    ``match.get("distinct_accounts")`` (``None`` if absent) instead of falsely ``False``.
    """
    players_raw = [p for p in (match.get("players") or []) if isinstance(p, Mapping)]
    has_account_field = any("account_id" in p for p in players_raw)
    if has_account_field:
        accounts = [p.get("account_id") for p in players_raw]
        distinct_accounts: bool | None = (
            len(accounts) == 12
            and all(type(a) is int and a > 0 for a in accounts)
            and len(set(accounts)) == 12
        )
    else:
        existing_flag = match.get("distinct_accounts")
        distinct_accounts = existing_flag if isinstance(existing_flag, bool) else None

    start_raw = match.get("start_time_utc") if "start_time_utc" in match else match.get("start_time")
    start_dt = _parse_utc_iso(start_raw)
    winning_team = match.get("winning_team")
    team_a_win = 1 if winning_team == "Team0" else (0 if winning_team == "Team1" else None)

    version_fields = {}
    for key in (
        "patch",
        "client_version",
        "match_version",
        "version",
        "game_version",
        "build",
        "build_version",
        "cluster_id",
        "region_mode",
    ):
        if key in match and match[key] is not None:
            version_fields[key] = match[key]

    sanitized_players = []
    for player in players_raw:
        team = player.get("team")
        slot_val = player.get("player_slot") if "player_slot" in player else player.get("slot")
        sanitized_players.append({
            "team": team,
            "side": METADATA_TEAM_SIDES.get(str(team)),
            "player_slot": parse_optional_int(slot_val),
            "hero_id": parse_optional_int(player.get("hero_id")),
        })

    return {
        "match_id": parse_optional_int(match.get("match_id")),
        "start_time_utc": start_dt.isoformat() if start_dt else None,
        "duration_s": parse_optional_int(match.get("duration_s")),
        "game_mode": match.get("game_mode"),
        "match_mode": match.get("match_mode"),
        "match_outcome": match.get("match_outcome"),
        "winning_team": winning_team,
        "team_a_win": team_a_win,
        "not_scored": parse_optional_bool(match.get("not_scored")),
        "average_badge": match.get("average_badge"),
        "average_badge_team0": match.get("average_badge_team0"),
        "average_badge_team1": match.get("average_badge_team1"),
        "version_info": version_fields,
        "distinct_accounts": distinct_accounts,
        "retrieved_at_utc": str(match.get("retrieved_at_utc") or retrieved_at_utc),
        "players": sanitized_players,
    }


def check_ranked_completed_eligibility(
    sanitized_match: Mapping[str, Any],
    *,
    allow_pre_sanitized: bool = False,
) -> str | None:
    """Validate completed standard ranked match eligibility WITHOUT any >20m survival filter."""
    match_id = sanitized_match.get("match_id")
    if type(match_id) is not int or match_id <= 0:
        return "Missing or invalid match_id"
    if sanitized_match.get("match_outcome") != "TeamWin":
        return "Match outcome is not TeamWin"
    if sanitized_match.get("winning_team") not in METADATA_TEAM_SIDES:
        return "Missing or invalid winning_team"
    if sanitized_match.get("not_scored") is True:
        return "Match marked not_scored"
    if sanitized_match.get("game_mode") != "Normal":
        return f"Non-standard game_mode: {sanitized_match.get('game_mode')!r}"
    if sanitized_match.get("match_mode") != "Ranked":
        return f"Non-ranked match_mode: {sanitized_match.get('match_mode')!r}"

    duration = sanitized_match.get("duration_s")
    if type(duration) is not int or duration <= 0:
        return "Invalid or non-positive duration_s"

    start_dt = _parse_utc_iso(sanitized_match.get("start_time_utc"))
    retrieved_dt = _parse_utc_iso(sanitized_match.get("retrieved_at_utc"))
    if start_dt is None or retrieved_dt is None:
        return "Missing start_time_utc or retrieved_at_utc"
    if start_dt + timedelta(seconds=duration) > retrieved_dt:
        return "Match completion could not be verified before retrieval timestamp"

    players = sanitized_match.get("players") or []
    if len(players) != 12:
        return f"Expected 12 players, got {len(players)}"
    team_counts = Counter(p.get("team") for p in players)
    if team_counts != {"Team0": 6, "Team1": 6}:
        return "Roster does not have 6 Team0 and 6 Team1 players"
    slots = [p.get("player_slot") for p in players]
    if any(type(s) is not int or s < 0 for s in slots) or len(set(slots)) != 12:
        return "Missing or duplicate player_slot values"

    distinct = sanitized_match.get("distinct_accounts")
    if distinct is False:
        return "Could not verify 12 distinct human accounts"
    if distinct is None and not allow_pre_sanitized:
        return "Could not verify 12 distinct human accounts"
    return None


def assign_chronological_splits(
    matches: Sequence[Mapping[str, Any]],
    *,
    ratios: tuple[float, float, float, float] = (0.60, 0.10, 0.10, 0.20),
) -> dict[int, str]:
    """Assign each unique match wholly to one chronological split: fit / tune / calibrate / test."""
    if len(ratios) != 4 or any(r <= 0 for r in ratios) or not math.isclose(sum(ratios), 1.0, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError("ratios must be four positive numbers summing to 1.0")
    records: list[tuple[str, int]] = []
    seen: set[int] = set()
    for match in matches:
        mid = match.get("match_id")
        start = match.get("start_time_utc")
        if type(mid) is not int or mid <= 0:
            raise ValueError(f"Invalid match_id in split assignment: {mid!r}")
        if mid in seen:
            raise ValueError(f"Duplicate match_id {mid} in split assignment")
        dt = _parse_utc_iso(start)
        if dt is None:
            raise ValueError(f"Invalid start_time_utc for match {mid}: {start!r}")
        seen.add(mid)
        records.append((dt.isoformat(), mid))

    records.sort(key=lambda item: (item[0], item[1]))
    n = len(records)
    if n < 4:
        raise ValueError(f"Need at least 4 unique matches for 4-way chronological split; got {n}")

    n_fit = max(1, int(round(n * ratios[0])))
    n_tune = max(1, int(round(n * ratios[1])))
    n_cal = max(1, int(round(n * ratios[2])))
    n_test = n - n_fit - n_tune - n_cal
    if n_test < 1:
        n_fit = max(1, n_fit - (1 - n_test))
        n_test = n - n_fit - n_tune - n_cal

    boundaries = [
        ("fit", 0, n_fit),
        ("tune", n_fit, n_fit + n_tune),
        ("calibrate", n_fit + n_tune, n_fit + n_tune + n_cal),
        ("test", n_fit + n_tune + n_cal, n),
    ]
    assignment: dict[int, str] = {}
    for split_name, lo, hi in boundaries:
        for _ts, mid in records[lo:hi]:
            assignment[mid] = split_name
    return assignment


def _safe_gunzip(raw: bytes, max_decompressed_bytes: int) -> bytes:
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as gz:
        out = gz.read(max_decompressed_bytes + 1)
    if len(out) > max_decompressed_bytes:
        raise HistoricalJobError(
            f"Decompressed gzip query payload exceeded safety limit ({max_decompressed_bytes:,} bytes)"
        )
    return out


def _safe_unzstd(raw: bytes, max_decompressed_bytes: int) -> bytes:
    """Bounded zstd decompression using Python 3.14 stdlib ``compression.zstd`` (or fallback)."""
    limit = int(max_decompressed_bytes)
    if limit <= 0:
        raise ValueError("max_decompressed_bytes must be positive")
    if _stdlib_zstd is not None:
        chunks: list[bytes] = []
        total = 0
        with _stdlib_zstd.open(io.BytesIO(raw), mode="rb") as reader:
            while True:
                to_read = min(65_536, (limit + 1) - total)
                if to_read <= 0:
                    break
                piece = reader.read(to_read)
                if not piece:
                    break
                total += len(piece)
                if total > limit:
                    raise HistoricalJobError(
                        f"Decompressed zstd query payload exceeded safety limit ({limit:,} bytes)"
                    )
                chunks.append(piece)
        return b"".join(chunks)

    if _zstandard_pkg is not None:  # pragma: no cover - Python <3.14 fallback
        dctx = _zstandard_pkg.ZstdDecompressor()
        chunks = []
        total = 0
        with dctx.stream_reader(io.BytesIO(raw)) as reader:
            while True:
                to_read = min(65_536, (limit + 1) - total)
                if to_read <= 0:
                    break
                piece = reader.read(to_read)
                if not piece:
                    break
                total += len(piece)
                if total > limit:
                    raise HistoricalJobError(
                        f"Decompressed zstd query payload exceeded safety limit ({limit:,} bytes)"
                    )
                chunks.append(piece)
        return b"".join(chunks)

    raise UnsupportedResultFormatError(
        "Query result is zstd-compressed, but neither Python 3.14 compression.zstd nor zstandard is available"
    )


def _normalize_tabular_json(parsed: Any) -> list[dict[str, Any]] | None:
    if isinstance(parsed, list):
        if all(isinstance(row, Mapping) for row in parsed):
            return [dict(row) for row in parsed]
        return None
    if isinstance(parsed, Mapping):
        for key in ("rows", "data", "result", "results"):
            if key in parsed:
                val = parsed[key]
                if isinstance(val, list):
                    if not val:
                        return []
                    if isinstance(val[0], Mapping):
                        return [dict(r) for r in val]
                    if isinstance(val[0], list) and isinstance(parsed.get("columns"), list):
                        cols = [str(c) for c in parsed["columns"]]
                        return [dict(zip(cols, row)) for row in val]
        if parsed and all(isinstance(v, list) for v in parsed.values()):
            lengths = {len(v) for v in parsed.values()}
            if len(lengths) == 1:
                n_rows = next(iter(lengths))
                keys = list(parsed.keys())
                return [{k: parsed[k][idx] for k in keys} for idx in range(n_rows)]
    return None


def _coerce_csv_value(raw: str | None) -> Any:
    if raw is None or raw == "":
        return None
    lower = raw.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if raw.startswith(("0x", "0X")) or (len(raw) > 1 and raw[0] == "0" and raw.isdigit()):
        return raw
    try:
        return int(raw, 10)
    except ValueError:
        pass
    try:
        val = float(raw)
        return val if math.isfinite(val) else None
    except ValueError:
        pass
    if (raw.startswith("[") and raw.endswith("]")) or (raw.startswith("{") and raw.endswith("}")):
        try:
            return json.loads(raw)
        except ValueError:
            pass
    return raw


@dataclass(frozen=True)
class ParsedQueryPayload:
    rows: list[dict[str, Any]]
    wire_format: str
    compressed_bytes: int
    decompressed_bytes: int


def parse_query_result_payload_detailed(
    payload: bytes,
    *,
    content_type: str = "",
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> ParsedQueryPayload:
    """Parse JSON, NDJSON/JSONL, CSV, gzip, or zstd (``.ndjson.zst``) query results safely."""
    raw = payload
    compressed_len = len(payload)
    compression_suffix = ""

    if raw.startswith(ZSTD_MAGIC):
        raw = _safe_unzstd(raw, max_decompressed_bytes)
        compression_suffix = "_zstd"
    elif raw.startswith(GZIP_MAGIC):
        raw = _safe_gunzip(raw, max_decompressed_bytes)
        compression_suffix = "_gzip"

    decompressed_len = len(raw)

    if raw.startswith(PARQUET_MAGIC):
        raise UnsupportedResultFormatError(
            "Hosted query result is Parquet (PAR1), but pyarrow is not installed in .venv. "
            "Request format='ndjson' (which returns .ndjson.zst decoded natively by Python 3.14 compression.zstd)."
        )

    text = raw.decode("utf-8-sig").strip()
    if not text:
        return ParsedQueryPayload([], "empty" + compression_suffix, compressed_len, decompressed_len)

    ct_lower = content_type.lower()
    is_csv_hint = "text/csv" in ct_lower or "application/csv" in ct_lower

    if not is_csv_hint:
        # 1. Try single JSON document.
        try:
            parsed = json.loads(text)
            rows = _normalize_tabular_json(parsed)
            if rows is not None:
                return ParsedQueryPayload(rows, "json" + compression_suffix, compressed_len, decompressed_len)
        except ValueError:
            pass

        # 2. Try NDJSON / JSONL (actual hosted API format for .ndjson.zst).
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines and lines[0].startswith("{"):
            nd_rows: list[dict[str, Any]] = []
            nd_ok = True
            for line in lines:
                try:
                    obj = json.loads(line)
                except ValueError:
                    nd_ok = False
                    break
                if not isinstance(obj, Mapping):
                    nd_ok = False
                    break
                nd_rows.append(dict(obj))
            if nd_ok:
                return ParsedQueryPayload(nd_rows, "ndjson" + compression_suffix, compressed_len, decompressed_len)

    # 3. Try CSV.
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames:
        csv_rows = [{k: _coerce_csv_value(v) for k, v in row.items() if k is not None} for row in reader]
        return ParsedQueryPayload(csv_rows, "csv" + compression_suffix, compressed_len, decompressed_len)

    raise HistoricalJobError(
        f"Unrecognized query result format (content_type={content_type!r}, preview={text[:120]!r})"
    )


def parse_query_result_payload(
    payload: bytes,
    *,
    content_type: str = "",
    max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
) -> tuple[list[dict[str, Any]], str]:
    """Compatibility wrapper returning ``(rows, wire_format)``."""
    parsed = parse_query_result_payload_detailed(
        payload,
        content_type=content_type,
        max_decompressed_bytes=max_decompressed_bytes,
    )
    return parsed.rows, parsed.wire_format


@dataclass(frozen=True)
class HistoricalQueryResult:
    match_id: int
    table_role: str
    sql: str
    rows: list[dict[str, Any]]
    wire_format: str
    bytes_charged: int
    from_cache: bool
    job_id: str | None = None
    poll_count: int = 0
    compressed_bytes: int = 0
    decompressed_bytes: int = 0
    result_url: str | None = None
    cache_key: str | None = None
    sql_sha256: str | None = None


def _validate_download_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise HistoricalJobError(f"Refusing unsafe result download URL: {sanitize_url(url)}")
    return url


class ReplayAvailabilityStore:
    """Durable, cross-process-locked cache of positive and negative replay availability checks."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = CrossProcessFileLock(self.path.with_suffix(".lock"))

    def _load_locked(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": 1, "matches": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("matches"), dict):
                return data
        except (OSError, ValueError):
            pass
        return {"schema_version": 1, "matches": {}}

    def get(
        self,
        match_id: int,
        *,
        negative_ttl_seconds: float = DEFAULT_NEGATIVE_AVAILABILITY_TTL_SECONDS,
        now: float | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            data = self._load_locked()
            entry = data["matches"].get(str(int(match_id)))
            if not isinstance(entry, dict):
                return None
            if entry.get("available") is False and negative_ttl_seconds is not None:
                checked = entry.get("checked_at_unix")
                current = time.time() if now is None else float(now)
                if isinstance(checked, (int, float)) and (current - float(checked)) > float(negative_ttl_seconds):
                    return None
            return dict(entry)

    def record(
        self,
        match_id: int,
        *,
        available: bool,
        source: str,
        http_status: int | None = None,
        reason: str | None = None,
        demo_url: str | None = None,
        replay_salt_present: bool | None = None,
        cluster_id: int | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            data = self._load_locked()
            entry = {
                "match_id": int(match_id),
                "available": bool(available),
                "source": str(source),
                "http_status": http_status,
                "reason": reason,
                "demo_url": sanitize_url(demo_url) if demo_url else None,
                "replay_salt_present": replay_salt_present,
                "cluster_id": cluster_id,
                "checked_at_utc": utc_now(),
                "checked_at_unix": time.time(),
            }
            data["matches"][str(int(match_id))] = entry
            data["updated_at_utc"] = utc_now()
            atomic_write_json(self.path, data)
            return dict(entry)

    def summary(self) -> dict[str, Any]:
        with self._lock:
            data = self._load_locked()
            matches = data["matches"]
            available_ids = sorted(int(k) for k, v in matches.items() if isinstance(v, Mapping) and v.get("available") is True)
            unavailable_ids = sorted(int(k) for k, v in matches.items() if isinstance(v, Mapping) and v.get("available") is False)
            return {
                "store_path": str(self.path),
                "total_recorded": len(matches),
                "available_count": len(available_ids),
                "unavailable_count": len(unavailable_ids),
                "available_match_ids": available_ids,
            }


class ReplayAvailabilityChecker:
    """Bounded replay-salt availability checker using ``GET /v1/matches/{id}/salts?disable_steam=true``."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        store: ReplayAvailabilityStore | None = None,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        self.store = store or ReplayAvailabilityStore(self.http.root / "cache" / "replay-availability.json")

    def check_match(
        self,
        match_id: int,
        *,
        recheck_unavailable: bool = False,
        negative_ttl_seconds: float = DEFAULT_NEGATIVE_AVAILABILITY_TTL_SECONDS,
    ) -> dict[str, Any]:
        mid = int(match_id)
        if not recheck_unavailable:
            cached = self.store.get(mid, negative_ttl_seconds=negative_ttl_seconds)
            if cached is not None:
                return {**cached, "from_availability_cache": True}

        url = self.api_base + PATH_MATCH_SALTS_BY_ID.replace("{match_id}", str(mid))
        try:
            res = self.http.request_bytes(
                "GET",
                url,
                category="replay_availability",
                params={"disable_steam": "true"},
                max_response_bytes=65_536,
                retries=1,
            )
            payload = res.json()
            if not isinstance(payload, Mapping):
                entry = self.store.record(
                    mid,
                    available=False,
                    source="salts_disable_steam",
                    http_status=res.status_code,
                    reason="Non-object response from salts endpoint",
                )
                return {**entry, "from_availability_cache": False}
            replay_salt = payload.get("replay_salt")
            demo_url = payload.get("demo_url")
            has_replay = (replay_salt is not None) or (isinstance(demo_url, str) and bool(demo_url.strip()))
            entry = self.store.record(
                mid,
                available=has_replay,
                source="salts_disable_steam",
                http_status=res.status_code,
                reason="replay_salt_available" if has_replay else "no_replay_salt_in_db",
                demo_url=str(demo_url) if isinstance(demo_url, str) else None,
                replay_salt_present=replay_salt is not None,
                cluster_id=parse_optional_int(payload.get("cluster_id")),
            )
            return {**entry, "from_availability_cache": False}
        except HttpClientError as error:
            if error.status in (404, 500):
                entry = self.store.record(
                    mid,
                    available=False,
                    source="salts_disable_steam",
                    http_status=error.status,
                    reason=f"HTTP {error.status}: {error}",
                    replay_salt_present=False,
                )
                return {**entry, "from_availability_cache": False}
            raise

    def check_candidates(
        self,
        match_ids: Sequence[int],
        *,
        max_checks: int = 15,
        stop_after_available: int | None = None,
        recheck_unavailable: bool = False,
    ) -> dict[str, Any]:
        """Run a bounded salts check across candidate IDs without flooding the API."""
        unique_ids = list(dict.fromkeys(int(m) for m in match_ids))
        results: list[dict[str, Any]] = []
        network_checks = 0
        available_ids: list[int] = []
        unavailable_ids: list[int] = []
        stopped_reason: str | None = None

        for mid in unique_ids:
            if stop_after_available is not None and len(available_ids) >= int(stop_after_available):
                stopped_reason = f"Reached stop_after_available={stop_after_available}"
                break
            if not recheck_unavailable:
                cached = self.store.get(mid)
                if cached is not None:
                    rec = {**cached, "from_availability_cache": True}
                    results.append(rec)
                    if rec["available"]:
                        available_ids.append(mid)
                    else:
                        unavailable_ids.append(mid)
                    continue
            if network_checks >= int(max_checks):
                stopped_reason = f"Reached max_checks={max_checks} network probe bound"
                break
            try:
                rec = self.check_match(mid, recheck_unavailable=recheck_unavailable)
                network_checks += 1
                results.append(rec)
                if rec["available"]:
                    available_ids.append(mid)
                else:
                    unavailable_ids.append(mid)
            except (BudgetExceededError, RateLimitError) as stop_err:
                stopped_reason = f"{type(stop_err).__name__}: {stop_err}"
                break

        return {
            "generated_at_utc": utc_now(),
            "candidates_supplied": len(unique_ids),
            "network_checks_performed": network_checks,
            "available_count": len(available_ids),
            "unavailable_count": len(unavailable_ids),
            "available_match_ids": available_ids,
            "unavailable_match_ids": unavailable_ids,
            "stopped_reason": stopped_reason,
            "results": results,
            "budget": self.http.ledger.summary(),
        }


class HistoricalQueryClient:
    """Submit, poll, cache, and parse hosted retrospective SQL jobs using OpenAPI wire shapes."""

    def __init__(
        self,
        http: BoundedHttpClient,
        openapi: OpenApiWireAdapter,
        *,
        api_base: str = DEFAULT_API_BASE,
        availability_store: ReplayAvailabilityStore | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        self.http = http
        self.openapi = openapi
        self.api_base = api_base.rstrip("/")
        self.availability_store = availability_store or ReplayAvailabilityStore(
            self.http.root / "cache" / "replay-availability.json"
        )
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn

    def _same_api_origin(self, url: str) -> bool:
        return urlparse(url).netloc.lower() == urlparse(self.api_base).netloc.lower()

    @staticmethod
    def _extract_job_id(payload: Any, headers: Mapping[str, str]) -> str | None:
        if isinstance(payload, Mapping):
            for key in ("job_id", "id", "query_id"):
                val = payload.get(key)
                if val is not None and str(val).strip():
                    return str(val).strip()
        loc = headers.get("Location") or headers.get("location")
        if loc:
            tail = loc.rstrip("/").split("/")[-1]
            if tail:
                return tail
        return None

    @staticmethod
    def _extract_download_url(payload: Mapping[str, Any]) -> str | None:
        for key in ("result_url", "download_url", "file_url", "output_url", "url"):
            val = payload.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
        return None

    def _pending_job_file(
        self,
        match_id: int,
        table_role: str,
        sql_hash: str,
        pending_job_dir: Path | str | None = None,
    ) -> Path:
        base_dir = Path(pending_job_dir) if pending_job_dir is not None else (self.http.root / "cache" / "pending-jobs")
        base_dir.mkdir(parents=True, exist_ok=True)
        return base_dir / f"{int(match_id)}_{table_role}_{sql_hash}.json"

    @staticmethod
    def _load_pending_job(path: Path | None) -> dict[str, Any]:
        if path is None or not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _save_pending_job(path: Path | None, payload: Mapping[str, Any]) -> None:
        if path is None:
            return
        atomic_write_json(path, dict(payload))

    @staticmethod
    def _clear_pending_job(path: Path | None) -> None:
        if path is not None and path.exists():
            try:
                path.unlink()
            except OSError:
                pass

    def _fetch_and_parse_artifact(
        self,
        *,
        match_id: int,
        table_role: str,
        sql: str,
        artifact_url: str,
        cache_key: str | None,
        sql_sha256: str | None = None,
        job_id: str | None,
        poll_count: int,
        prior_bytes: int,
        max_result_bytes: int,
        max_decompressed_bytes: int,
        pending_job_path: Path | None = None,
    ) -> HistoricalQueryResult:
        safe_dl = _validate_download_url(artifact_url)
        artifact_cache_key = DiskCache.make_key("hist_artifact", safe_dl)
        dl_res = self.http.request_bytes(
            "GET",
            safe_dl,
            category="historical_job",
            include_api_key=self._same_api_origin(safe_dl),
            cache_key=artifact_cache_key,
            max_response_bytes=max_result_bytes,
        )
        total_charged = prior_bytes + dl_res.bytes_charged
        dl_ct = dl_res.headers.get("Content-Type") or dl_res.headers.get("content-type") or ""
        if cache_key:
            self.http.cache.put(
                cache_key,
                dl_res.payload,
                {
                    "match_id": match_id,
                    "role": table_role,
                    "job_id": job_id,
                    "result_url": sanitize_url(safe_dl),
                    "content_type": dl_ct,
                    "sql_sha256": sql_sha256,
                },
            )
        self._clear_pending_job(pending_job_path)
        parsed = parse_query_result_payload_detailed(
            dl_res.payload,
            content_type=dl_ct,
            max_decompressed_bytes=max_decompressed_bytes,
        )
        return HistoricalQueryResult(
            match_id=match_id,
            table_role=table_role,
            sql=sql,
            rows=parsed.rows,
            wire_format=parsed.wire_format,
            bytes_charged=total_charged,
            from_cache=False,
            job_id=job_id,
            poll_count=poll_count,
            compressed_bytes=parsed.compressed_bytes,
            decompressed_bytes=parsed.decompressed_bytes,
            result_url=sanitize_url(safe_dl),
            cache_key=cache_key,
            sql_sha256=sql_sha256,
        )

    def _sleep_or_stop(self, seconds: float, stop_event: threading.Event | None) -> None:
        delay = max(0.0, float(seconds))
        if stop_event is not None:
            if stop_event.is_set():
                raise _CohortStopRequested("Collector stopping while polling pending job")
            if self._sleep is time.sleep:
                if stop_event.wait(delay):
                    raise _CohortStopRequested("Collector stopping while polling pending job")
                return
        self._sleep(delay)
        if stop_event is not None and stop_event.is_set():
            raise _CohortStopRequested("Collector stopping while polling pending job")

    def submit_and_fetch(
        self,
        match_id: int,
        table_role: str,
        sql: str,
        *,
        max_result_bytes: int = 50_000_000,
        max_decompressed_bytes: int = DEFAULT_MAX_DECOMPRESSED_BYTES,
        poll_interval_seconds: float = 2.0,
        max_poll_seconds: float = 180.0,
        use_cache: bool = True,
        extra_request_fields: Mapping[str, Any] | None = None,
        pending_job_dir: Path | str | None = None,
        submission_pacing_callback: Callable[[], None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> HistoricalQueryResult:
        sql_sha256 = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        sql_hash = sql_sha256[:24]
        cache_key = DiskCache.make_key("hist_sql", f"{match_id}:{table_role}:{sql_hash}") if use_cache else None
        pending_path = (
            self._pending_job_file(match_id, table_role, sql_hash, pending_job_dir)
            if (use_cache or pending_job_dir is not None)
            else None
        )

        if cache_key:
            cached = self.http.cache.get(cache_key)
            if cached is not None:
                self.http.ledger.record_transfer(
                    category="historical_job",
                    url=f"{self.api_base}{PATH_DEMO_QUERY}?match_id={match_id}&role={table_role}",
                    status="cache_hit",
                    decoded_bytes=0,
                    http_status=200,
                    cache_hit=True,
                    attempt=0,
                )
                self._clear_pending_job(pending_path)
                parsed = parse_query_result_payload_detailed(
                    cached.payload,
                    content_type=str(cached.meta.get("content_type") or ""),
                    max_decompressed_bytes=max_decompressed_bytes,
                )
                return HistoricalQueryResult(
                    match_id=match_id,
                    table_role=table_role,
                    sql=sql,
                    rows=parsed.rows,
                    wire_format=parsed.wire_format,
                    bytes_charged=0,
                    from_cache=True,
                    job_id=cached.meta.get("job_id"),
                    poll_count=0,
                    compressed_bytes=parsed.compressed_bytes,
                    decompressed_bytes=parsed.decompressed_bytes,
                    result_url=cached.meta.get("result_url"),
                    cache_key=cache_key,
                    sql_sha256=cached.meta.get("sql_sha256") or sql_sha256,
                )

        total_charged = 0
        job_id: str | None = None
        pending_state = self._load_pending_job(pending_path)
        saved_result_url = pending_state.get("result_url")
        saved_job_id = pending_state.get("job_id")

        if isinstance(saved_result_url, str) and saved_result_url.startswith(("http://", "https://")):
            if stop_event is not None and stop_event.is_set():
                raise _CohortStopRequested("Collector stopping before artifact download")
            return self._fetch_and_parse_artifact(
                match_id=match_id,
                table_role=table_role,
                sql=sql,
                artifact_url=saved_result_url,
                cache_key=cache_key,
                sql_sha256=sql_sha256,
                job_id=str(saved_job_id) if saved_job_id else None,
                poll_count=0,
                prior_bytes=0,
                max_result_bytes=max_result_bytes,
                max_decompressed_bytes=max_decompressed_bytes,
                pending_job_path=pending_path,
            )

        if isinstance(saved_job_id, str) and saved_job_id.strip():
            job_id = saved_job_id.strip()
        else:
            if stop_event is not None and stop_event.is_set():
                raise _CohortStopRequested("Collector stopping before new job submission")
            if submission_pacing_callback is not None:
                submission_pacing_callback()
            if stop_event is not None and stop_event.is_set():
                raise _CohortStopRequested("Collector stopping after submission pacing")
            query_params, json_body = self.openapi.build_historical_query_request(
                match_id, sql, extra_fields=extra_request_fields
            )
            post_url = self.api_base + PATH_DEMO_QUERY
            try:
                submit_res = self.http.request_bytes(
                    "POST",
                    post_url,
                    category="historical_job",
                    params=query_params or None,
                    json_body=json_body,
                    max_response_bytes=max_result_bytes,
                    cooldown_scope="demo_query",
                    allow_status_codes=(200, 201, 202),
                    # A POST can create remote work even if its response fails.
                    # Each explicit submission consumes one durable pacing slot.
                    retries=1,
                )
            except HttpClientError as error:
                if error.status == 404:
                    self.availability_store.record(
                        match_id,
                        available=False,
                        source="demo_query",
                        http_status=404,
                        reason=str(error),
                        replay_salt_present=False,
                    )
                    raise NoReplayAvailableError(
                        f"Match {match_id} has no replay/demo available (HTTP 404): {error}",
                        match_id=match_id,
                        http_status=404,
                    ) from error
                if error.status == 400:
                    raise SchemaContractError(
                        f"Historical SQL or parameters rejected for match {match_id} (HTTP 400): {error} ({error.body_preview})"
                    ) from error
                raise

            total_charged += submit_res.bytes_charged
            submit_ct = submit_res.headers.get("Content-Type") or submit_res.headers.get("content-type") or ""
            self.availability_store.record(
                match_id,
                available=True,
                source="demo_query",
                http_status=submit_res.status_code,
                reason="demo_query_accepted",
            )

            parsed_submit: Any = None
            if "json" in submit_ct.lower() or submit_res.payload.lstrip().startswith((b"{", b"[")):
                try:
                    parsed_submit = submit_res.json()
                except ValueError:
                    parsed_submit = None

            if isinstance(parsed_submit, list):
                parsed = parse_query_result_payload_detailed(
                    submit_res.payload, content_type=submit_ct, max_decompressed_bytes=max_decompressed_bytes
                )
                if cache_key:
                    self.http.cache.put(
                        cache_key,
                        submit_res.payload,
                        {"match_id": match_id, "role": table_role, "content_type": submit_ct, "sql_sha256": sql_sha256},
                    )
                self._clear_pending_job(pending_path)
                return HistoricalQueryResult(
                    match_id, table_role, sql, parsed.rows, parsed.wire_format, total_charged, False,
                    None, 0, parsed.compressed_bytes, parsed.decompressed_bytes,
                    cache_key=cache_key, sql_sha256=sql_sha256,
                )

            if isinstance(parsed_submit, Mapping):
                status_val = str(parsed_submit.get("status") or "").lower()
                if status_val in FAILED_JOB_STATUSES:
                    raise HistoricalJobError(
                        f"Historical query rejected immediately: {parsed_submit.get('error') or parsed_submit.get('message') or status_val}"
                    )
                direct_dl = self._extract_download_url(parsed_submit)
                if direct_dl and status_val not in PENDING_JOB_STATUSES:
                    direct_job_id = self._extract_job_id(parsed_submit, submit_res.headers)
                    self._save_pending_job(
                        pending_path,
                        {
                            "match_id": match_id,
                            "role": table_role,
                            "sql_sha256": sql_sha256,
                            "job_id": direct_job_id,
                            "result_url": direct_dl,
                            "status": "ready_to_download",
                            "updated_at_utc": utc_now(),
                        },
                    )
                    return self._fetch_and_parse_artifact(
                        match_id=match_id,
                        table_role=table_role,
                        sql=sql,
                        artifact_url=direct_dl,
                        cache_key=cache_key,
                        sql_sha256=sql_sha256,
                        job_id=direct_job_id,
                        poll_count=0,
                        prior_bytes=total_charged,
                        max_result_bytes=max_result_bytes,
                        max_decompressed_bytes=max_decompressed_bytes,
                        pending_job_path=pending_path,
                    )
                inline_rows = _normalize_tabular_json(parsed_submit)
                if inline_rows is not None and status_val not in PENDING_JOB_STATUSES:
                    inline_job_id = self._extract_job_id(parsed_submit, submit_res.headers)
                    if cache_key:
                        self.http.cache.put(
                            cache_key,
                            submit_res.payload,
                            {
                                "match_id": match_id,
                                "role": table_role,
                                "job_id": inline_job_id,
                                "content_type": submit_ct,
                                "sql_sha256": sql_sha256,
                            },
                        )
                    self._clear_pending_job(pending_path)
                    return HistoricalQueryResult(
                        match_id, table_role, sql, inline_rows, "json_inline", total_charged, False,
                        inline_job_id, 0, len(submit_res.payload), len(submit_res.payload),
                        cache_key=cache_key, sql_sha256=sql_sha256,
                    )

            job_id = self._extract_job_id(parsed_submit, submit_res.headers)
            if not job_id:
                raise HistoricalJobError(
                    f"POST {PATH_DEMO_QUERY} returned HTTP {submit_res.status_code} without a recognizable job_id or inline rows"
                )
            self._save_pending_job(
                pending_path,
                {
                    "match_id": match_id,
                    "role": table_role,
                    "sql_sha256": sql_sha256,
                    "job_id": job_id,
                    "result_url": None,
                    "status": "submitted",
                    "updated_at_utc": utc_now(),
                },
            )

        poll_url = self.api_base + PATH_DEMO_QUERY_JOB.replace("{job_id}", job_id)
        deadline = self._monotonic() + float(max_poll_seconds)
        poll_count = 0

        while True:
            if stop_event is not None and stop_event.is_set():
                raise _CohortStopRequested("Collector stopping while polling pending job")
            poll_count += 1
            poll_res = self.http.request_bytes(
                "GET",
                poll_url,
                category="historical_job",
                max_response_bytes=max_result_bytes,
                cooldown_scope="demo_query_status",
                allow_status_codes=(200, 202),
                bypass_repeat_guard=True,
            )
            total_charged += poll_res.bytes_charged
            poll_ct = poll_res.headers.get("Content-Type") or poll_res.headers.get("content-type") or ""

            if poll_res.status_code == 202:
                if self._monotonic() >= deadline:
                    raise HistoricalJobError(f"Historical query job {job_id} timed out after {poll_count} polls")
                self._sleep_or_stop(min(float(poll_interval_seconds) * min(poll_count, 5), 10.0), stop_event)
                continue

            parsed_poll: Any = None
            if "json" in poll_ct.lower() or poll_res.payload.lstrip().startswith((b"{", b"[")):
                try:
                    parsed_poll = poll_res.json()
                except ValueError:
                    parsed_poll = None

            if isinstance(parsed_poll, Mapping):
                status_val = str(parsed_poll.get("status") or "").lower()
                if status_val in PENDING_JOB_STATUSES:
                    if self._monotonic() >= deadline:
                        raise HistoricalJobError(f"Historical query job {job_id} stayed {status_val!r} past {max_poll_seconds}s")
                    est_wait = parse_optional_float(parsed_poll.get("estimated_wait_seconds"))
                    base_sleep = min(float(poll_interval_seconds) * min(poll_count, 5), 10.0)
                    sleep_for = max(float(poll_interval_seconds), min(est_wait, 15.0)) if (est_wait is not None and est_wait > 0) else base_sleep
                    self._sleep_or_stop(sleep_for, stop_event)
                    continue
                if status_val in FAILED_JOB_STATUSES:
                    self._clear_pending_job(pending_path)
                    err_detail = parsed_poll.get("error") or parsed_poll.get("message") or status_val
                    raise HistoricalJobError(f"Historical query job {job_id} failed: {err_detail}")

                download_url = self._extract_download_url(parsed_poll)
                if download_url:
                    self._save_pending_job(
                        pending_path,
                        {
                            "match_id": match_id,
                            "role": table_role,
                            "sql_sha256": sql_sha256,
                            "job_id": job_id,
                            "result_url": download_url,
                            "status": "ready_to_download",
                            "updated_at_utc": utc_now(),
                        },
                    )
                    if stop_event is not None and stop_event.is_set():
                        raise _CohortStopRequested("Collector stopping before downloading ready result_url")
                    return self._fetch_and_parse_artifact(
                        match_id=match_id,
                        table_role=table_role,
                        sql=sql,
                        artifact_url=download_url,
                        cache_key=cache_key,
                        sql_sha256=sql_sha256,
                        job_id=job_id,
                        poll_count=poll_count,
                        prior_bytes=total_charged,
                        max_result_bytes=max_result_bytes,
                        max_decompressed_bytes=max_decompressed_bytes,
                        pending_job_path=pending_path,
                    )

                inline_rows = _normalize_tabular_json(parsed_poll)
                if inline_rows is not None:
                    if cache_key:
                        self.http.cache.put(
                            cache_key,
                            poll_res.payload,
                            {
                                "match_id": match_id,
                                "role": table_role,
                                "job_id": job_id,
                                "content_type": poll_ct,
                                "sql_sha256": sql_sha256,
                            },
                        )
                    self._clear_pending_job(pending_path)
                    return HistoricalQueryResult(
                        match_id, table_role, sql, inline_rows, "json_inline", total_charged, False,
                        job_id, poll_count, len(poll_res.payload), len(poll_res.payload),
                        cache_key=cache_key, sql_sha256=sql_sha256,
                    )

                if status_val in COMPLETE_JOB_STATUSES:
                    raise HistoricalJobError(
                        f"Job {job_id} reported {status_val!r} without result_url or inline rows (keys={sorted(parsed_poll)})"
                    )
                raise HistoricalJobError(f"Unrecognized job status payload for {job_id}: keys={sorted(parsed_poll)}")

            parsed = parse_query_result_payload_detailed(
                poll_res.payload, content_type=poll_ct, max_decompressed_bytes=max_decompressed_bytes
            )
            if cache_key:
                self.http.cache.put(
                    cache_key,
                    poll_res.payload,
                    {
                        "match_id": match_id,
                        "role": table_role,
                        "job_id": job_id,
                        "content_type": poll_ct,
                        "sql_sha256": sql_sha256,
                    },
                )
            self._clear_pending_job(pending_path)
            return HistoricalQueryResult(
                match_id, table_role, sql, parsed.rows, parsed.wire_format, total_charged, False,
                job_id, poll_count, parsed.compressed_bytes, parsed.decompressed_bytes,
                cache_key=cache_key, sql_sha256=sql_sha256,
            )


def split_unified_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    projections: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Split rows from a single hosted UNION ALL job by ``_src`` into (clock, controller, pawn)."""
    clock_keep = ({"tick", "entity_index", "delta_type"} | set((projections or {}).get("clock", {}).get("fields", {}).keys())) if projections else None
    ctrl_keep = ({"tick", "entity_index", "delta_type"} | set((projections or {}).get("controller", {}).get("fields", {}).keys())) if projections else None
    pawn_keep = ({"tick", "entity_index", "delta_type"} | set((projections or {}).get("pawn", {}).get("fields", {}).keys())) if projections else None

    clock_rows: list[dict[str, Any]] = []
    controller_rows: list[dict[str, Any]] = []
    pawn_rows: list[dict[str, Any]] = []

    for row in rows:
        src = str(row.get("_src") or "").lower()
        if src == "clock":
            clock_rows.append(
                {k: v for k, v in row.items() if k != "_src" and (clock_keep is None or k in clock_keep)}
            )
        elif src == "controller":
            controller_rows.append(
                {k: v for k, v in row.items() if k != "_src" and (ctrl_keep is None or k in ctrl_keep)}
            )
        elif src == "pawn":
            pawn_rows.append(
                {k: v for k, v in row.items() if k != "_src" and (pawn_keep is None or k in pawn_keep)}
            )
    return clock_rows, controller_rows, pawn_rows


def _validate_complete_roster(players: Sequence[Mapping[str, Any]]) -> bool:
    if len(players) != 12:
        return False
    if len({p["slot"] for p in players}) != 12:
        return False
    for team_id in LIVE_TEAM_SIDES:
        if sum(p["team"] == team_id for p in players) != 6:
            return False
    for p in players:
        if p["team"] not in LIVE_TEAM_SIDES:
            return False
        if not all(type(p.get(col)) is int and p[col] >= 0 for col in CORE_STAT_FIELDS):
            return False
    return True


class CausalMatchReconstructor:
    """Reconstruct causal point-in-time 12-player snapshots from controller, pawn, and clock events.

    Shared causal representation for historical SQL and live SSE:
    - Never uses future rows (tick > snapshot_tick) or post-game totals.
    - Preserves all 12 players even when dead or when controller m_hPawn switches to an observer pawn.
    - Emits truthful observed timestamps on both ~5s periodic cadence AND prompt intra-bucket
      death/respawn/life/inventory transitions, recording ``seconds_since_previous_sample`` and
      ``feature_coverage`` explicitly.
    - Never auto-assumes ``m_iGold`` is unspent currency (requires explicit ``gold_is_verified_unspent=True``),
      and never fabricates alive/respawn/inventory defaults when unverified or null.
    """

    def __init__(
        self,
        match_id: int,
        *,
        tick_rate: float = 64.0,
        sample_interval_seconds: float = 5.0,
        duration_s: int | None = None,
        emit_transitions: bool = True,
        gold_is_verified_unspent: bool = False,
        time_origin: str = TIME_ORIGIN_MATCH_RELATIVE,
        require_in_progress_game_state: bool = True,
        timing_spec: TimingSemanticsSpec | None = None,
        upgrade_spec: UpgradeInfoSpec | None = None,
        controller_upgrades_spec: ControllerUpgradesSpec | None = None,
        item_catalog: ItemCatalog | None = None,
    ):
        if time_origin not in VALID_TIME_ORIGINS:
            raise ValueError(f"Unsupported time_origin {time_origin!r}; expected one of {sorted(VALID_TIME_ORIGINS)}")
        self.match_id = int(match_id)
        self.tick_rate = float(tick_rate)
        self.sample_interval_seconds = float(sample_interval_seconds)
        self.duration_s = int(duration_s) if duration_s is not None else None
        self.emit_transitions = bool(emit_transitions)
        self.gold_is_verified_unspent = bool(gold_is_verified_unspent)
        self.time_origin = time_origin
        self.require_in_progress_game_state = bool(require_in_progress_game_state)
        self.controller_upgrades_spec = controller_upgrades_spec
        self.item_catalog = item_catalog
        self.pawn_resolver = HeroPawnResolver()
        self.life_decoder = LifeStateDecoder(timing_spec=timing_spec)
        self.inventory_decoder = InventoryDecoder(upgrade_spec=upgrade_spec, catalog=item_catalog)

        self.clock_history: list[dict[str, Any]] = []
        self.controllers: dict[int, dict[str, Any]] = {}
        self.pawns: dict[int, dict[str, Any]] = {}
        self.samples: list[dict[str, Any]] = []
        self.latest_snapshot: dict[str, Any] | None = None
        self._last_periodic_elapsed: float | None = None
        self._last_emitted_elapsed: float | None = None
        self._last_transition_state: dict[int, dict[str, Any]] | None = None
        self._last_committed_tick: int = -1
        self._pending_tick: int | None = None

    def _apply_entity_row(self, store: dict[int, dict[str, Any]], row: Mapping[str, Any]) -> None:
        entity_index = parse_optional_int(row.get("entity_index"))
        if entity_index is None:
            return
        delta = str(row.get("delta_type") or "update").lower()
        if delta in ("delete", "leave"):
            store.pop(entity_index, None)
            return
        if delta == "create":
            store[entity_index] = {}
        entity = store.setdefault(entity_index, {})
        for key, value in row.items():
            if value is not None:
                entity[key] = value

    def _apply_clock_row(self, row: Mapping[str, Any]) -> None:
        tick = parse_optional_int(row.get("tick"))
        if tick is None:
            return
        previous = self.clock_history[-1] if self.clock_history else {}
        if previous and tick < previous["tick"]:
            return
        merged = {**previous, **{k: v for k, v in row.items() if v is not None}, "tick": tick}
        self.clock_history.append(merged)
        if len(self.clock_history) > 4000:
            self.clock_history = self.clock_history[-2000:]

    def _clock_context(self, tick: int) -> tuple[ClockContext, int] | None:
        rules = next((r for r in reversed(self.clock_history) if r["tick"] <= tick), None)
        if not rules:
            return None
        return build_clock_context(
            rules,
            tick,
            tick_rate=self.tick_rate,
            time_origin=self.time_origin,
        )

    @staticmethod
    def _transition_signature(players: Sequence[Mapping[str, Any]]) -> dict[int, dict[str, Any]]:
        sig: dict[int, dict[str, Any]] = {}
        for p in players:
            sig[int(p["slot"])] = {
                "deaths": p["deaths"],
                "alive": p["life"]["alive"],
                "controller_alive_raw": p["controller_alive_raw"],
                "pawn_life_state": p["life"]["pawn_life_state"],
                "controller_respawn_positive": (
                    (p["life"]["controller_respawn_time"] or 0.0) > 0.0
                    if p["life"]["controller_respawn_time"] is not None
                    else None
                ),
                "owned_item_ids": p["inventory"]["owned_item_ids"],
                "raw_upgrade_count": p["raw_upgrade_count"],
                "raw_controller_upgrades_count": p["raw_controller_upgrades_count"],
                "raw_controller_upgrades_sig": p.get("_raw_controller_upgrades_sig"),
                "connected_state": p.get("connected_state"),
            }
        return sig

    @staticmethod
    def _diff_transitions(
        previous: Mapping[int, Mapping[str, Any]] | None,
        current: Mapping[int, Mapping[str, Any]],
    ) -> list[str]:
        if previous is None:
            return []
        reasons: set[str] = set()
        for slot, cur in current.items():
            prev = previous.get(slot)
            if prev is None:
                continue
            if cur["deaths"] != prev["deaths"]:
                reasons.add("deaths_changed")
            if cur["alive"] != prev["alive"] or cur["pawn_life_state"] != prev["pawn_life_state"] or cur["controller_alive_raw"] != prev["controller_alive_raw"]:
                reasons.add("life_state_changed")
            if cur["controller_respawn_positive"] != prev["controller_respawn_positive"]:
                reasons.add("respawn_timer_changed")
            if cur.get("connected_state") != prev.get("connected_state"):
                reasons.add("connection_state_changed")
            if (
                cur["owned_item_ids"] != prev["owned_item_ids"]
                or cur["raw_upgrade_count"] != prev["raw_upgrade_count"]
                or cur["raw_controller_upgrades_count"] != prev["raw_controller_upgrades_count"]
                or cur.get("raw_controller_upgrades_sig") != prev.get("raw_controller_upgrades_sig")
            ):
                reasons.add("inventory_or_upgrade_changed")
        return sorted(reasons)

    def _build_snapshot(self, tick: int) -> dict[str, Any] | None:
        clock_pair = self._clock_context(tick)
        if clock_pair is None:
            return None
        clock, clock_lag_ticks = clock_pair
        if not is_causal_in_progress_clock(
            clock,
            duration_s=self.duration_s,
            require_in_progress_game_state=self.require_in_progress_game_state,
        ):
            return None

        players: list[dict[str, Any]] = []
        raw_upgrades_sigs: dict[int, tuple[Any, ...]] = {}
        for ctrl_idx, ctrl in self.controllers.items():
            team = parse_optional_int(ctrl.get("team"))
            hero_id = parse_optional_int(ctrl.get("hero_id"))
            if team not in LIVE_TEAM_SIDES or not hero_id or hero_id <= 0:
                continue
            try:
                slot = decode_lobby_slot(ctrl.get("lobby_slot"))
            except BinaryDecodeError:
                return None
            if slot is None:
                return None

            core_vals = {col: parse_optional_int(ctrl.get(col)) for col in CORE_STAT_FIELDS}
            if any(v is None or v < 0 for v in core_vals.values()):
                return None

            try:
                conn_state = decode_connected_state(ctrl.get("connected_state"))
            except BinaryDecodeError:
                conn_state = None
            controller_stale = conn_state is not None and conn_state != 0

            raw_gold = parse_optional_int(
                ctrl.get("controller_gold_raw") if "controller_gold_raw" in ctrl else ctrl.get("unspent_souls")
            )
            unspent_verified = (
                raw_gold
                if (self.gold_is_verified_unspent and not controller_stale and raw_gold is not None)
                else None
            )
            if unspent_verified is not None:
                unspent_avail = "verified"
            elif controller_stale and raw_gold is not None:
                unspent_avail = "stale_disconnected"
            elif raw_gold is not None:
                unspent_avail = "raw_unverified"
            else:
                unspent_avail = "unavailable"

            linkage = self.pawn_resolver.resolve(ctrl_idx, ctrl, self.pawns)
            life = self.life_decoder.decode(ctrl, linkage.pawn_row, clock)
            if self.controller_upgrades_spec is not None:
                inv = decode_controller_upgrades_inventory(
                    ctrl.get("controller_upgrades_raw"),
                    spec=self.controller_upgrades_spec,
                    catalog=self.item_catalog,
                    connected_state=conn_state,
                )
            else:
                inv = self.inventory_decoder.decode(ctrl.get("upgrade_item_ids"), ctrl.get("upgrade_info"))

            raw_up_ids = ctrl.get("upgrade_item_ids")
            raw_ctrl_ups = ctrl.get("controller_upgrades_raw")
            if isinstance(raw_ctrl_ups, list):
                raw_upgrades_sigs[slot] = tuple(raw_ctrl_ups)
            player_entry = CausalFeatureAdapter.normalize_player(
                slot=slot,
                entity_index=ctrl_idx,
                team=team,
                hero_id=hero_id,
                core_vals=core_vals,
                raw_gold=raw_gold,
                unspent_verified=unspent_verified,
                unspent_avail=unspent_avail,
                ctrl_alive_raw=parse_optional_bool(ctrl.get("controller_alive_raw")),
                connected_state=conn_state,
                controller_stale=controller_stale,
                raw_upgrade_count=len(raw_up_ids) if isinstance(raw_up_ids, list) else None,
                raw_controller_upgrades_count=len(raw_ctrl_ups) if isinstance(raw_ctrl_ups, list) else None,
                pawn_linked=linkage.pawn_row is not None,
                pawn_entity_index=linkage.pawn_entity_index,
                pawn_link_strategy=linkage.strategy,
                pawn_observer_suspect=linkage.is_observer_suspect,
                life=life,
                inventory=inv,
            )
            players.append(player_entry)

        if not _validate_complete_roster(players):
            return None

        players.sort(key=lambda p: p["slot"])
        for p in players:
            if p["slot"] in raw_upgrades_sigs:
                p["_raw_controller_upgrades_sig"] = raw_upgrades_sigs[p["slot"]]
        features = self._compute_features(players, clock)
        quality = CausalFeatureAdapter.evaluate_players_freshness(players, clock)
        coverage = {
            "core_complete": quality["causal_core_fresh"],
            "core_structurally_complete": quality["core_structurally_complete"],
            "causal_core_fresh": quality["causal_core_fresh"],
            "valid_for_ml": quality["valid_for_ml"],
            "invalid_reasons": quality["invalid_reasons"],
            "disconnected_slots": quality["disconnected_slots"],
            "time_origin": self.time_origin,
            "game_state": clock.game_state,
            "pawn_linked_count": sum(1 for p in players if p["pawn_linked"]),
            "controller_gold_raw_count": sum(1 for p in players if p["controller_gold_raw"] is not None),
            "unspent_souls_verified_count": sum(1 for p in players if p["unspent_souls"] is not None),
            "alive_verified_count": sum(1 for p in players if p["life"]["alive"] is not None),
            "inventory_verified_count": sum(1 for p in players if p["inventory"]["availability"] == "verified"),
            "disconnected_controller_count": sum(1 for p in players if p["controller_stale"]),
            "clock_lag_ticks": int(clock_lag_ticks),
        }
        return {
            "match_id": self.match_id,
            "tick": tick,
            "observed_seconds": clock.elapsed_seconds,
            "engine_time_seconds": round(clock.engine_time_seconds, 6),
            "time_origin": self.time_origin,
            "game_state": clock.game_state,
            "paused": clock.paused,
            "feature_coverage": coverage,
            "players": players,
            "features": features,
        }

    def _compute_features(self, players: Sequence[Mapping[str, Any]], clock: ClockContext) -> dict[str, Any]:
        """Compute causal team and player features with explicit null/availability tracking."""
        earlier = self._find_prior_snapshot(clock.elapsed_seconds, lookback_seconds=180.0, tolerance_seconds=10.0)
        return CausalFeatureAdapter.compute_features(players, clock, earlier_snapshot=earlier)

    def _find_prior_snapshot(
        self,
        current_seconds: float | None,
        *,
        lookback_seconds: float = 180.0,
        tolerance_seconds: float = 10.0,
    ) -> dict[str, Any] | None:
        if current_seconds is None or current_seconds < lookback_seconds:
            return None
        best = None
        for snap in self.samples:
            obs = snap["observed_seconds"]
            if obs > current_seconds:
                continue
            dt = round(current_seconds - obs, 6)
            if lookback_seconds <= dt <= lookback_seconds + tolerance_seconds:
                if best is None or obs > best["observed_seconds"]:
                    best = snap
        return best

    def _commit_tick(self, tick: int) -> None:
        if tick <= self._last_committed_tick:
            return
        self._last_committed_tick = tick
        snap = self._build_snapshot(tick)
        if snap is None:
            return
        for p in snap["players"]:
            p.pop("_raw_controller_upgrades_sig", None)
        self.latest_snapshot = snap
        obs = snap["observed_seconds"]
        cur_sig = self._transition_signature(snap["players"])
        transition_reasons = self._diff_transitions(self._last_transition_state, cur_sig) if self.emit_transitions else []

        is_initial = self._last_periodic_elapsed is None
        is_periodic = (
            not is_initial
            and obs >= self._last_periodic_elapsed
            and round(obs - self._last_periodic_elapsed, 6) >= self.sample_interval_seconds
        )
        is_transition = (not is_initial) and bool(transition_reasons)

        if is_initial or is_periodic or is_transition:
            if is_initial:
                trigger = "initial"
            elif is_periodic and is_transition:
                trigger = "periodic_5s+transition"
            elif is_periodic:
                trigger = "periodic_5s"
            else:
                trigger = "transition"
            snap["sample_trigger"] = trigger
            snap["transition_reasons"] = transition_reasons
            snap["observed_tick"] = snap["tick"]

            if self._last_emitted_elapsed is not None:
                if obs < self._last_emitted_elapsed - 1e-6:
                    self._last_transition_state = cur_sig
                    return
                if abs(obs - self._last_emitted_elapsed) <= 1e-6 and self.samples:
                    prev = self.samples[-1]
                    merged_reasons = list(prev.get("transition_reasons") or [])
                    for reason in transition_reasons:
                        if reason not in merged_reasons:
                            merged_reasons.append(reason)
                    prev["tick"] = snap["tick"]
                    prev["observed_tick"] = snap["tick"]
                    prev["engine_time_seconds"] = snap["engine_time_seconds"]
                    prev["game_state"] = snap["game_state"]
                    prev["paused"] = snap["paused"]
                    prev["feature_coverage"] = snap["feature_coverage"]
                    prev["players"] = snap["players"]
                    prev["features"] = snap["features"]
                    prev["transition_reasons"] = merged_reasons
                    prev["coalesced_events_count"] = int(prev.get("coalesced_events_count", 1)) + 1
                    if len(self.samples) > 1:
                        saw_periodic = is_periodic or ("periodic_5s" in str(prev.get("sample_trigger") or ""))
                        saw_trans = bool(merged_reasons)
                        if saw_periodic and saw_trans:
                            prev["sample_trigger"] = "periodic_5s+transition"
                        elif saw_periodic:
                            prev["sample_trigger"] = "periodic_5s"
                        else:
                            prev["sample_trigger"] = "transition"
                    if is_periodic:
                        self._last_periodic_elapsed = obs
                    self._last_transition_state = cur_sig
                    return

            snap["coalesced_events_count"] = 1
            snap["seconds_since_previous_sample"] = (
                round(obs - self._last_emitted_elapsed, 6) if self._last_emitted_elapsed is not None else None
            )
            self.samples.append(snap)
            self._last_emitted_elapsed = obs
            if is_initial or is_periodic:
                self._last_periodic_elapsed = obs
        self._last_transition_state = cur_sig

    def apply_event(self, source: str, row: Mapping[str, Any]) -> None:
        """Incrementally apply one clock/pawn/controller event row (for live SSE or streaming)."""
        tick = parse_optional_int(row.get("tick"))
        if tick is None:
            return
        if self._pending_tick is not None and tick < self._pending_tick:
            return
        if self._pending_tick is not None and tick > self._pending_tick:
            self._commit_tick(self._pending_tick)
        self._pending_tick = tick
        kind = str(source).strip().lower()
        if kind == "clock":
            self._apply_clock_row(row)
        elif kind == "pawn":
            self._apply_entity_row(self.pawns, row)
        elif kind == "controller":
            self._apply_entity_row(self.controllers, row)
        else:
            raise ValueError(f"Unsupported event source: {source!r}")

    def flush(self) -> list[dict[str, Any]]:
        """Commit any pending tick in incremental mode and return all collected samples."""
        if self._pending_tick is not None:
            self._commit_tick(self._pending_tick)
            self._pending_tick = None
        return list(self.samples)

    def replay_tables(
        self,
        *,
        clock_rows: Sequence[Mapping[str, Any]],
        controller_rows: Sequence[Mapping[str, Any]],
        pawn_rows: Sequence[Mapping[str, Any]] = (),
    ) -> list[dict[str, Any]]:
        """Causally replay merged clock, pawn, and controller event rows in strict tick order."""
        delta_order = {"delete": 0, "leave": 0, "create": 1, "update": 2}
        events: list[tuple[int, int, int, int, str, Mapping[str, Any]]] = []
        for idx, row in enumerate(clock_rows):
            tick = parse_optional_int(row.get("tick"))
            if tick is not None:
                events.append((tick, 0, 0, idx, "clock", row))
        for idx, row in enumerate(pawn_rows):
            tick = parse_optional_int(row.get("tick"))
            if tick is not None:
                d_pri = delta_order.get(str(row.get("delta_type") or "update").lower(), 2)
                events.append((tick, 1, d_pri, idx, "pawn", row))
        for idx, row in enumerate(controller_rows):
            tick = parse_optional_int(row.get("tick"))
            if tick is not None:
                d_pri = delta_order.get(str(row.get("delta_type") or "update").lower(), 2)
                events.append((tick, 2, d_pri, idx, "controller", row))

        events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))
        for _tick, _src_pri, _d_pri, _seq, kind, row in events:
            self.apply_event(kind, row)
        return self.flush()


def summarize_table_coverage(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> dict[str, Any]:
    """Summarize row counts, delta_type distribution, tick span, and per-column null/type coverage."""
    ticks = [t for r in rows if (t := parse_optional_int(r.get("tick"))) is not None]
    deltas = Counter(str(r.get("delta_type")) for r in rows)
    col_stats: dict[str, Any] = {}
    total = len(rows)
    for col in columns:
        non_null = [r.get(col) for r in rows if r.get(col) is not None]
        types = sorted({type(v).__name__ for v in non_null})
        col_stats[col] = {
            "non_null_count": len(non_null),
            "null_count": total - len(non_null),
            "non_null_rate": round(len(non_null) / total, 4) if total else 0.0,
            "python_types": types,
        }
    return {
        "row_count": total,
        "tick_min": min(ticks) if ticks else None,
        "tick_max": max(ticks) if ticks else None,
        "delta_type_counts": dict(deltas),
        "columns": col_stats,
    }


def diagnose_death_transitions(
    *,
    clock_rows: Sequence[Mapping[str, Any]],
    controller_rows: Sequence[Mapping[str, Any]],
    pawn_rows: Sequence[Mapping[str, Any]],
    tick_rate: float = 64.0,
    time_origin: str = TIME_ORIGIN_MATCH_RELATIVE,
    max_events: int = 20,
) -> dict[str, Any]:
    """Capture empirical death-transition evidence to verify timing basis and observer swaps."""
    recon = CausalMatchReconstructor(
        0,
        tick_rate=tick_rate,
        time_origin=time_origin,
        sample_interval_seconds=999999.0,
        emit_transitions=False,
    )
    prev_deaths: dict[int, int] = {}
    transitions: list[dict[str, Any]] = []
    observer_swap_count = 0
    handle_in_hero_table_count = 0
    handle_outside_hero_table_count = 0

    delta_order = {"delete": 0, "leave": 0, "create": 1, "update": 2}
    events: list[tuple[int, int, int, int, str, Mapping[str, Any]]] = []
    for idx, row in enumerate(clock_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 0, 0, idx, "clock", row))
    for idx, row in enumerate(pawn_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 1, delta_order.get(str(row.get("delta_type") or "update").lower(), 2), idx, "pawn", row))
    for idx, row in enumerate(controller_rows):
        t = parse_optional_int(row.get("tick"))
        if t is not None:
            events.append((t, 2, delta_order.get(str(row.get("delta_type") or "update").lower(), 2), idx, "controller", row))
    events.sort(key=lambda item: (item[0], item[1], item[2], item[3]))

    for tick, _p1, _p2, _seq, kind, row in events:
        if kind == "clock":
            recon._apply_clock_row(row)
            continue
        if kind == "pawn":
            recon._apply_entity_row(recon.pawns, row)
            continue
        recon._apply_entity_row(recon.controllers, row)
        ctrl_idx = parse_optional_int(row.get("entity_index"))
        if ctrl_idx is None or ctrl_idx not in recon.controllers:
            continue
        ctrl = recon.controllers[ctrl_idx]
        raw_pawn_handle = ctrl.get("pawn_handle")
        if raw_pawn_handle is not None:
            try:
                parsed_h = decode_entity_handle(raw_pawn_handle)
                if parsed_h and parsed_h.is_valid:
                    if parsed_h.entity_index in recon.pawns:
                        handle_in_hero_table_count += 1
                    else:
                        handle_outside_hero_table_count += 1
            except BinaryDecodeError:
                pass

        deaths = parse_optional_int(ctrl.get("deaths"))
        if deaths is None:
            continue
        previous = prev_deaths.get(ctrl_idx)
        prev_deaths[ctrl_idx] = deaths
        if previous is not None and deaths > previous:
            linkage = recon.pawn_resolver.resolve(ctrl_idx, ctrl, recon.pawns)
            if linkage.is_observer_suspect:
                observer_swap_count += 1
            if len(transitions) < max_events:
                clock_pair = recon._clock_context(tick)
                clock = clock_pair[0] if clock_pair else None
                pawn = linkage.pawn_row or {}
                ctrl_respawn = parse_optional_float(ctrl.get("controller_respawn_time"))
                pawn_death = parse_optional_float(pawn.get("pawn_death_time"))
                pawn_respawn = parse_optional_float(pawn.get("pawn_respawn_time"))
                server_t = round(tick / tick_rate, 3)
                elapsed_t = clock.elapsed_seconds if clock else None
                transitions.append({
                    "tick": tick,
                    "server_time_s": server_t,
                    "elapsed_seconds": elapsed_t,
                    "paused": clock.paused if clock else None,
                    "total_paused_ticks": clock.total_paused_ticks if clock else None,
                    "game_start_time": clock.game_start_time if clock else None,
                    "controller_entity_index": ctrl_idx,
                    "hero_id": parse_optional_int(ctrl.get("hero_id")),
                    "deaths_after": deaths,
                    "controller_alive_raw": parse_optional_bool(ctrl.get("controller_alive_raw")),
                    "controller_health": parse_optional_int(ctrl.get("controller_health")),
                    "controller_respawn_time": ctrl_respawn,
                    "pawn_link_strategy": linkage.strategy,
                    "pawn_observer_suspect": linkage.is_observer_suspect,
                    "pawn_life_state": parse_optional_int(pawn.get("pawn_life_state")),
                    "pawn_health": parse_optional_int(pawn.get("pawn_health")),
                    "pawn_death_time": pawn_death,
                    "pawn_respawn_time": pawn_respawn,
                    "delta_ctrl_respawn_minus_server_t": (
                        round(ctrl_respawn - server_t, 3) if ctrl_respawn is not None else None
                    ),
                    "delta_ctrl_respawn_minus_elapsed": (
                        round(ctrl_respawn - elapsed_t, 3)
                        if (ctrl_respawn is not None and elapsed_t is not None)
                        else None
                    ),
                    "delta_pawn_death_minus_server_t": (
                        round(pawn_death - server_t, 3) if pawn_death is not None else None
                    ),
                    "delta_pawn_death_minus_elapsed": (
                        round(pawn_death - elapsed_t, 3)
                        if (pawn_death is not None and elapsed_t is not None)
                        else None
                    ),
                })

    return {
        "observed_death_transitions_captured": len(transitions),
        "observer_swap_suspects_on_death": observer_swap_count,
        "m_hPawn_in_hero_pawn_table_events": handle_in_hero_table_count,
        "m_hPawn_outside_hero_pawn_table_events": handle_outside_hero_table_count,
        "transitions_sample": transitions,
    }


class MatchMetadataClient:
    """Fetch and sanitize match metadata for candidate discovery and completed labels."""

    def __init__(self, http: BoundedHttpClient, *, api_base: str = DEFAULT_API_BASE):
        self.http = http
        self.api_base = api_base.rstrip("/")

    def fetch_single_match_metadata(
        self,
        match_id: int,
        *,
        disable_steam: bool = True,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        url = self.api_base + PATH_MATCH_METADATA_BY_ID.replace("{match_id}", str(int(match_id)))
        params = {"disable_steam": "true"} if disable_steam else None
        cache_key = DiskCache.make_key("match_meta", f"{int(match_id)}:{disable_steam}") if use_cache else None
        res = self.http.request_bytes(
            "GET",
            url,
            category="metadata",
            params=params,
            cache_key=cache_key,
            max_response_bytes=15_000_000,
        )
        raw = res.json()
        if isinstance(raw, Mapping) and isinstance(raw.get("match_info"), Mapping):
            raw = raw["match_info"]
        if not isinstance(raw, Mapping):
            raise HistoricalJobError(f"Unexpected metadata response for match {match_id}: {type(raw).__name__}")
        return sanitize_match_metadata(raw, retrieved_at_utc=utc_now())

    def discover_recent_ranked_matches(
        self,
        *,
        limit: int = 30,
        min_unix_timestamp: int | None = None,
        max_unix_timestamp: int | None = None,
        include_player_stats: bool = False,
        use_cache: bool = True,
    ) -> list[dict[str, Any]]:
        """Discover completed ranked matches WITHOUT any >20m duration filter."""
        params: dict[str, Any] = {
            "include_info": "true",
            "include_more_info": "true",
            "include_player_info": "true",
            "include_player_stats": "true" if include_player_stats else "false",
            "game_mode": "normal",
            "match_mode": "ranked",
            "order_by": "start_time",
            "order_direction": "desc",
            "limit": int(limit),
        }
        if min_unix_timestamp is not None:
            params["min_unix_timestamp"] = int(min_unix_timestamp)
        if max_unix_timestamp is not None:
            params["max_unix_timestamp"] = int(max_unix_timestamp)
        url = self.api_base + PATH_MATCHES_METADATA
        cache_key = (
            DiskCache.make_key("meta_batch", json.dumps(params, sort_keys=True))
            if use_cache
            else None
        )
        res = self.http.request_bytes(
            "GET",
            url,
            category="metadata",
            params=params,
            cache_key=cache_key,
            max_response_bytes=25_000_000,
        )
        records = res.json()
        if not isinstance(records, list):
            raise HistoricalJobError(f"Expected list from {PATH_MATCHES_METADATA}, got {type(records).__name__}")
        retrieved = utc_now()
        return [
            sanitize_match_metadata(rec, retrieved_at_utc=retrieved)
            for rec in records
            if isinstance(rec, Mapping)
        ]


def select_verified_table_projections(schema: DemoSchemaCatalog) -> dict[str, dict[str, Any]]:
    """Build table names and verified column maps strictly from the captured demo schema."""
    ctrl_table = schema.find_table("CCitadelPlayerController")
    pawn_table = schema.find_table("CCitadelPlayerPawn")
    clock_table = schema.find_table("CCitadelGameRulesProxy")
    if ctrl_table is None or clock_table is None:
        raise SchemaContractError(
            "Demo schema is missing required CCitadelPlayerController or CCitadelGameRulesProxy table"
        )

    ctrl_fields = schema.available_fields(ctrl_table.name, {**CONTROLLER_CORE_FIELDS, **CONTROLLER_CANDIDATE_FIELDS})
    missing_core = sorted(k for k in CONTROLLER_CORE_FIELDS if k not in ctrl_fields)
    if missing_core:
        raise SchemaContractError(f"Controller schema missing core fields: {missing_core}")

    clock_fields = schema.available_fields(clock_table.name, {**CLOCK_CORE_FIELDS, **CLOCK_CANDIDATE_FIELDS})
    missing_clock = sorted(k for k in CLOCK_CORE_FIELDS if k not in clock_fields)
    if missing_clock:
        raise SchemaContractError(f"GameRules schema missing core clock fields: {missing_clock}")

    pawn_fields = schema.available_fields(pawn_table.name, PAWN_CANDIDATE_FIELDS) if pawn_table else {}
    return {
        "controller": {"table": ctrl_table.name, "fields": ctrl_fields},
        "clock": {"table": clock_table.name, "fields": clock_fields},
        "pawn": {"table": pawn_table.name if pawn_table else None, "fields": pawn_fields},
    }


def build_table_sql(
    table: str,
    verified_fields: Mapping[str, str],
    *,
    strategy: str = "asof",
    bucket_ticks: int = 320,
    sample_limit: int = 500,
    is_clock_table: bool = False,
    table_role: str = "controller",
    include_transitions: bool = True,
    list_transition_mode: str = "cast_varchar",
) -> str:
    if is_clock_table or strategy == "full":
        return build_historical_full_sql(table, verified_fields)
    if strategy == "sample-limit":
        return build_historical_full_sql(table, verified_fields, limit=sample_limit)
    if strategy == "asof":
        scalar_trans: Sequence[str] = ()
        list_trans: Sequence[str] = ()
        if include_transitions:
            if table_role == "controller":
                scalar_trans = CONTROLLER_SCALAR_TRANSITION_ALIASES
                list_trans = CONTROLLER_LIST_TRANSITION_ALIASES
            elif table_role == "pawn":
                scalar_trans = PAWN_SCALAR_TRANSITION_ALIASES
        return build_historical_asof_sql(
            table,
            verified_fields,
            bucket_ticks=bucket_ticks,
            scalar_transition_aliases=scalar_trans,
            list_transition_aliases=list_trans,
            list_transition_mode=list_transition_mode,
        )
    raise ValueError(f"Unsupported historical SQL strategy: {strategy!r}")


def load_ranked_candidates_file(path: Path | str) -> list[dict[str, Any]]:
    """Load pre-discovered replay-ready candidates (e.g. coordinator-ranked-replay-candidates.json) at 0 bytes."""
    source = Path(path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    if isinstance(raw, Mapping) and isinstance(raw.get("candidates"), list):
        records = raw["candidates"]
    elif isinstance(raw, list):
        records = raw
    else:
        raise ValueError(f"Expected list or {{candidates: [...]}} in {source}")
    out: list[dict[str, Any]] = []
    for item in records:
        if isinstance(item, Mapping) and type(item.get("match_id")) is int:
            out.append(dict(item))
    return out


class LakeDiscoveryClient:
    """Discover replay-ready ranked matches via DuckDB ``GET /v1/sql`` (2 req/min, 20 req/hr)."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        min_interval_seconds: float = DEFAULT_LAKE_SQL_MIN_INTERVAL_SECONDS,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        self.min_interval_seconds = float(min_interval_seconds)
        self._sleep = sleep_fn
        self._monotonic = monotonic_fn
        self._last_query_monotonic: float | None = None

    @staticmethod
    def build_ranked_replay_sql(
        *,
        limit: int = 50,
        min_start_time_utc: str = "2026-11-15 00:00:00+00",
        max_duration_s: int | None = None,
        min_duration_s: int | None = None,
    ) -> str:
        """Build a narrow read-only DuckDB query joining ``match_player`` and ``match_salts`` without PII."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        where_clauses = [
            f"p.start_time >= TIMESTAMPTZ '{min_start_time_utc}'",
            "p.match_mode = 'Ranked'",
            "p.game_mode = 'Normal'",
            "p.match_outcome = 'TeamWin'",
            "COALESCE(p.not_scored, false) = false",
            "p.duration_s > 0",
            "s.replay_salt IS NOT NULL",
            "s.cluster_id IS NOT NULL",
        ]
        if max_duration_s is not None:
            where_clauses.append(f"p.duration_s <= {int(max_duration_s)}")
        if min_duration_s is not None:
            where_clauses.append(f"p.duration_s >= {int(min_duration_s)}")
        return (
            "SELECT DISTINCT p.match_id, p.start_time, p.duration_s, "
            "p.match_mode, p.game_mode, p.winning_team, p.match_outcome "
            "FROM match_player p "
            "INNER JOIN match_salts s ON p.match_id = s.match_id "
            f"WHERE {' AND '.join(where_clauses)} "
            f"ORDER BY p.start_time DESC, p.match_id DESC LIMIT {int(limit)}"
        )

    def query_sql(self, sql: str, *, use_cache: bool = True, max_response_bytes: int = 4_000_000) -> list[dict[str, Any]]:
        url = self.api_base + PATH_LAKE_SQL
        params = {"query": sql, "format": "json"}
        cache_key = DiskCache.make_key("lake_sql", hashlib.sha256(sql.encode("utf-8")).hexdigest()[:24]) if use_cache else None

        if cache_key and self.http.cache.get(cache_key) is not None:
            res = self.http.request_bytes(
                "GET", url, category="replay_ready_discovery", params=params,
                cache_key=cache_key, max_response_bytes=max_response_bytes,
            )
            data = res.json()
            return [dict(r) for r in data] if isinstance(data, list) else []

        if self._last_query_monotonic is not None and self.min_interval_seconds > 0:
            elapsed = self._monotonic() - self._last_query_monotonic
            if elapsed < self.min_interval_seconds:
                self._sleep(self.min_interval_seconds - elapsed)

        res = self.http.request_bytes(
            "GET",
            url,
            category="replay_ready_discovery",
            params=params,
            cache_key=cache_key,
            max_response_bytes=max_response_bytes,
            cooldown_scope="lake_sql",
            retries=1,
            timeout=(12.0, 55.0),
        )
        self._last_query_monotonic = self._monotonic()
        data = res.json()
        if not isinstance(data, list):
            raise HistoricalJobError(f"Expected JSON list from {PATH_LAKE_SQL}, got {type(data).__name__}")
        return [dict(r) for r in data if isinstance(r, Mapping)]

    def discover_ranked_replay_candidates(
        self,
        *,
        limit: int = 50,
        min_start_time_utc: str = "2026-11-15 00:00:00+00",
        include_short: bool = True,
        short_max_duration_s: int = 1199,
        short_limit: int = 20,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Discover replay-ready ranked candidates, issuing at most 1 short-stratum query if needed."""
        general_sql = self.build_ranked_replay_sql(limit=limit, min_start_time_utc=min_start_time_utc)
        general_rows = self.query_sql(general_sql, use_cache=use_cache)
        short_rows: list[dict[str, Any]] = []
        short_sql: str | None = None

        has_short = any(type(r.get("duration_s")) is int and r["duration_s"] <= short_max_duration_s for r in general_rows)
        if include_short and not has_short:
            short_sql = self.build_ranked_replay_sql(
                limit=short_limit,
                min_start_time_utc=min_start_time_utc,
                max_duration_s=short_max_duration_s,
            )
            short_rows = self.query_sql(short_sql, use_cache=use_cache)

        merged_by_id: dict[int, dict[str, Any]] = {}
        for row in short_rows + general_rows:
            mid = parse_optional_int(row.get("match_id"))
            if mid is not None and mid not in merged_by_id:
                merged_by_id[mid] = row
        candidates = list(merged_by_id.values())
        return {
            "generated_at_utc": utc_now(),
            "general_sql": general_sql,
            "short_sql": short_sql,
            "general_count": len(general_rows),
            "short_stratum_count": len(short_rows),
            "total_unique_candidates": len(candidates),
            "short_candidates_count": sum(
                1 for r in candidates if type(r.get("duration_s")) is int and r["duration_s"] <= short_max_duration_s
            ),
            "candidates": candidates,
            "budget": self.http.ledger.summary(),
        }


def load_local_metadata_records(path: Path | str) -> list[dict[str, Any]]:
    """Read sanitized match metadata list from a read-only local JSON file (0 network bytes)."""
    source = Path(path)
    raw = json.loads(source.read_text(encoding="utf-8"))
    retrieved = datetime.fromtimestamp(source.stat().st_mtime, UTC).isoformat()
    if isinstance(raw, Mapping):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError(f"Expected list or match dict in {source}")
    return [sanitize_match_metadata(rec, retrieved_at_utc=retrieved) for rec in raw if isinstance(rec, Mapping)]


def load_seed_match_ids(path: Path | str, *, ranked_only: bool = True) -> list[int]:
    """Read match IDs from a read-only local JSON or CSV file, filtering strictly to Ranked when labeled.

    Prevents accidental contamination from mixed datasets (such as frozen ICT 324 CSVs
    containing 168 Ranked and 832 Unranked matches).
    """
    source = Path(path)
    if source.suffix.lower() == ".csv":
        ids: list[int] = []
        with source.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            has_mode = reader.fieldnames is not None and "match_mode" in reader.fieldnames
            for row in reader:
                if not row.get("match_id"):
                    continue
                if ranked_only and has_mode and str(row.get("match_mode") or "").strip().lower() != "ranked":
                    continue
                ids.append(int(row["match_id"]))
        return list(dict.fromkeys(ids))

    raw = json.loads(source.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        ids = []
        for item in raw:
            if isinstance(item, int) and not isinstance(item, bool):
                ids.append(item)
            elif isinstance(item, Mapping) and type(item.get("match_id")) is int:
                if ranked_only and "match_mode" in item and str(item.get("match_mode") or "").strip().lower() != "ranked":
                    continue
                ids.append(int(item["match_id"]))
        return list(dict.fromkeys(ids))
    if isinstance(raw, Mapping) and isinstance(raw.get("match_ids"), list):
        return list(dict.fromkeys(int(x) for x in raw["match_ids"] if type(x) is int))
    raise ValueError(f"Could not extract match_ids from {source}")


class MatchProbeRunner:
    """Run a single-match historical probe (separate or unified UNION ALL) with empirical diagnostics."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        audit_dir: Path | str | None = None,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        self.audit_dir = Path(audit_dir) if audit_dir is not None else (self.http.root / "audit")
        self.auditor = CapabilityAuditor(http, api_base=self.api_base, audit_dir=self.audit_dir)
        self.meta_client = MatchMetadataClient(http, api_base=self.api_base)
        self.availability = ReplayAvailabilityChecker(http, api_base=self.api_base)

    def probe_match(
        self,
        *,
        match_id: int | None = None,
        discover_latest_ranked: bool = False,
        metadata_file: Path | str | None = None,
        strategy: str = "asof",
        query_mode: str = "separate",
        bucket_ticks: int = 320,
        list_transition_mode: str = "cast_varchar",
        max_bytes_per_job: int = 50_000_000,
        poll_interval_seconds: float = 2.0,
        max_poll_seconds: float = 180.0,
        use_salts_check: bool = True,
        max_availability_checks: int = 15,
    ) -> dict[str, Any]:
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        openapi = self.auditor.fetch_openapi()
        meta: dict[str, Any] | None = None

        if match_id is None:
            candidates: list[dict[str, Any]] = []
            allow_pre_sanitized = False
            if metadata_file is not None:
                candidates = load_local_metadata_records(metadata_file)
                allow_pre_sanitized = True
            elif discover_latest_ranked:
                candidates = self.meta_client.discover_recent_ranked_matches(limit=20, include_player_stats=False)
            else:
                raise ValueError("Provide --match-id, --metadata-file, or --discover-latest-ranked")

            eligible = [
                c for c in candidates
                if check_ranked_completed_eligibility(c, allow_pre_sanitized=allow_pre_sanitized) is None
            ]
            if not eligible:
                raise HistoricalJobError("No eligible completed ranked matches found in supplied candidates")

            if use_salts_check:
                avail = self.availability.check_candidates(
                    [int(c["match_id"]) for c in eligible],
                    max_checks=max_availability_checks,
                    stop_after_available=1,
                )
                if not avail["available_match_ids"]:
                    raise NoReplayAvailableError(
                        f"None of {len(eligible)} checked ranked candidates had replay salts available "
                        f"(checked={avail['network_checks_performed']})"
                    )
                chosen_id = avail["available_match_ids"][0]
                meta = next(c for c in eligible if int(c["match_id"]) == chosen_id)
                match_id = chosen_id
            else:
                meta = eligible[0]
                match_id = int(meta["match_id"])
        else:
            if metadata_file is not None:
                for rec in load_local_metadata_records(metadata_file):
                    if rec.get("match_id") == int(match_id):
                        meta = rec
                        break
            if meta is None:
                try:
                    meta = self.meta_client.fetch_single_match_metadata(match_id, disable_steam=True)
                except HttpClientError as error:
                    meta = {"match_id": match_id, "metadata_fetch_error": str(error)}

        schema_match_specific = False
        try:
            schema, schema_fetch = self.auditor.fetch_demo_schema(openapi, match_id=match_id)
            schema_match_specific = True
        except HttpClientError as error:
            if error.status == 404:
                self.availability.store.record(
                    match_id,
                    available=False,
                    source="demo_schema",
                    http_status=404,
                    reason=str(error),
                    replay_salt_present=False,
                )
                raise NoReplayAvailableError(
                    f"Match {match_id} has no demo available at /v1/matches/demo/schema (HTTP 404)",
                    match_id=match_id,
                    http_status=404,
                ) from error
            schema, schema_fetch = self.auditor.fetch_demo_schema(openapi)
        except SchemaContractError:
            schema, schema_fetch = self.auditor.fetch_demo_schema(openapi)

        projections = select_verified_table_projections(schema)
        query_client = HistoricalQueryClient(self.http, openapi, api_base=self.api_base)

        queries_summary: dict[str, Any] = {}
        if query_mode == "unified":
            unified_sql = build_historical_unified_sql(
                projections,
                bucket_ticks=bucket_ticks,
                include_transitions=True,
                list_transition_mode=list_transition_mode,
            )
            unified_res = query_client.submit_and_fetch(
                match_id,
                "unified",
                unified_sql,
                max_result_bytes=max_bytes_per_job,
                poll_interval_seconds=poll_interval_seconds,
                max_poll_seconds=max_poll_seconds,
            )
            clock_rows, ctrl_rows, pawn_rows = split_unified_rows(unified_res.rows, projections=projections)
            queries_summary["unified"] = {
                "sql": unified_sql,
                "job_id": unified_res.job_id,
                "wire_format": unified_res.wire_format,
                "bytes_charged": unified_res.bytes_charged,
                "compressed_bytes": unified_res.compressed_bytes,
                "decompressed_bytes": unified_res.decompressed_bytes,
                "from_cache": unified_res.from_cache,
                "total_rows": len(unified_res.rows),
                "split_row_counts": {"clock": len(clock_rows), "controller": len(ctrl_rows), "pawn": len(pawn_rows)},
            }
            queries_summary["clock"] = {
                "table": projections["clock"]["table"],
                "fields": projections["clock"]["fields"],
                "coverage": summarize_table_coverage(clock_rows, list(projections["clock"]["fields"])),
            }
            queries_summary["controller"] = {
                "table": projections["controller"]["table"],
                "fields": projections["controller"]["fields"],
                "coverage": summarize_table_coverage(ctrl_rows, list(projections["controller"]["fields"])),
            }
            queries_summary["pawn"] = (
                {
                    "table": projections["pawn"]["table"],
                    "fields": projections["pawn"]["fields"],
                    "coverage": summarize_table_coverage(pawn_rows, list(projections["pawn"]["fields"])),
                }
                if projections["pawn"]["table"]
                else None
            )
        elif query_mode == "separate":
            clock_sql = build_table_sql(
                projections["clock"]["table"],
                projections["clock"]["fields"],
                strategy=strategy,
                bucket_ticks=bucket_ticks,
                is_clock_table=True,
                table_role="clock",
                list_transition_mode=list_transition_mode,
            )
            ctrl_sql = build_table_sql(
                projections["controller"]["table"],
                projections["controller"]["fields"],
                strategy=strategy,
                bucket_ticks=bucket_ticks,
                table_role="controller",
                list_transition_mode=list_transition_mode,
            )
            clock_res = query_client.submit_and_fetch(
                match_id, "clock", clock_sql,
                max_result_bytes=max_bytes_per_job,
                poll_interval_seconds=poll_interval_seconds,
                max_poll_seconds=max_poll_seconds,
            )
            ctrl_res = query_client.submit_and_fetch(
                match_id, "controller", ctrl_sql,
                max_result_bytes=max_bytes_per_job,
                poll_interval_seconds=poll_interval_seconds,
                max_poll_seconds=max_poll_seconds,
            )
            pawn_res: HistoricalQueryResult | None = None
            if projections["pawn"]["table"] and projections["pawn"]["fields"]:
                pawn_sql = build_table_sql(
                    projections["pawn"]["table"],
                    projections["pawn"]["fields"],
                    strategy=strategy,
                    bucket_ticks=bucket_ticks,
                    table_role="pawn",
                    list_transition_mode=list_transition_mode,
                )
                pawn_res = query_client.submit_and_fetch(
                    match_id, "pawn", pawn_sql,
                    max_result_bytes=max_bytes_per_job,
                    poll_interval_seconds=poll_interval_seconds,
                    max_poll_seconds=max_poll_seconds,
                )
            clock_rows = clock_res.rows
            ctrl_rows = ctrl_res.rows
            pawn_rows = pawn_res.rows if pawn_res else []
            queries_summary["clock"] = {
                "table": projections["clock"]["table"],
                "fields": projections["clock"]["fields"],
                "sql": clock_sql,
                "job_id": clock_res.job_id,
                "wire_format": clock_res.wire_format,
                "bytes_charged": clock_res.bytes_charged,
                "compressed_bytes": clock_res.compressed_bytes,
                "decompressed_bytes": clock_res.decompressed_bytes,
                "from_cache": clock_res.from_cache,
                "coverage": summarize_table_coverage(clock_rows, list(projections["clock"]["fields"])),
            }
            queries_summary["controller"] = {
                "table": projections["controller"]["table"],
                "fields": projections["controller"]["fields"],
                "sql": ctrl_sql,
                "job_id": ctrl_res.job_id,
                "wire_format": ctrl_res.wire_format,
                "bytes_charged": ctrl_res.bytes_charged,
                "compressed_bytes": ctrl_res.compressed_bytes,
                "decompressed_bytes": ctrl_res.decompressed_bytes,
                "from_cache": ctrl_res.from_cache,
                "coverage": summarize_table_coverage(ctrl_rows, list(projections["controller"]["fields"])),
            }
            queries_summary["pawn"] = (
                {
                    "table": projections["pawn"]["table"],
                    "fields": projections["pawn"]["fields"],
                    "sql": pawn_res.sql,
                    "job_id": pawn_res.job_id,
                    "wire_format": pawn_res.wire_format,
                    "bytes_charged": pawn_res.bytes_charged,
                    "compressed_bytes": pawn_res.compressed_bytes,
                    "decompressed_bytes": pawn_res.decompressed_bytes,
                    "from_cache": pawn_res.from_cache,
                    "coverage": summarize_table_coverage(pawn_rows, list(projections["pawn"]["fields"])),
                }
                if pawn_res
                else None
            )
        else:
            raise ValueError(f"Unsupported query_mode: {query_mode!r}")

        recon = CausalMatchReconstructor(
            match_id,
            duration_s=meta.get("duration_s") if isinstance(meta, Mapping) else None,
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
        )
        samples = recon.replay_tables(
            clock_rows=clock_rows,
            controller_rows=ctrl_rows,
            pawn_rows=pawn_rows,
        )

        binary_evidence: dict[str, Any] = {}
        for col in ("upgrade_item_ids", "upgrade_info", "controller_upgrades_raw"):
            if col in projections["controller"]["fields"]:
                binary_evidence[f"controller.{col}"] = inspect_binary_array_samples(
                    [r.get(col) for r in ctrl_rows]
                )
        for col in ("pawn_abilities", "pawn_consumed_component_ids"):
            if col in projections["pawn"]["fields"] and pawn_rows:
                binary_evidence[f"pawn.{col}"] = inspect_binary_array_samples(
                    [r.get(col) for r in pawn_rows]
                )

        # Audit m_iGold vs net_worth empirically without labeling it verified unspent.
        gold_vs_nw_diffs = [
            int(r["souls"]) - int(r["controller_gold_raw"])
            for r in ctrl_rows
            if type(r.get("souls")) is int and type(r.get("controller_gold_raw")) is int
        ]
        gold_evidence = {
            "rows_with_both": len(gold_vs_nw_diffs),
            "rows_where_gold_lt_net_worth": sum(1 for d in gold_vs_nw_diffs if d > 0),
            "rows_where_gold_eq_net_worth": sum(1 for d in gold_vs_nw_diffs if d == 0),
            "rows_where_gold_gt_net_worth": sum(1 for d in gold_vs_nw_diffs if d < 0),
            "semantic_status": "candidate_raw_unverified_until_purchase_events_matched",
        }

        death_diag = diagnose_death_transitions(
            clock_rows=clock_rows,
            controller_rows=ctrl_rows,
            pawn_rows=pawn_rows,
        )

        trigger_counts = Counter(s.get("sample_trigger") for s in samples)
        report = {
            "generated_at_utc": utc_now(),
            "match_id": match_id,
            "query_mode": query_mode,
            "strategy": strategy,
            "list_transition_mode": list_transition_mode,
            "time_origin": TIME_ORIGIN_MATCH_RELATIVE,
            "bucket_ticks": bucket_ticks if strategy == "asof" else None,
            "schema_match_specific": schema_match_specific,
            "schema_metadata": schema.metadata,
            "schema_fetch": schema_fetch,
            "match_metadata": meta,
            "queries": queries_summary,
            "binary_array_evidence": binary_evidence,
            "gold_vs_net_worth_evidence": gold_evidence,
            "death_and_identity_diagnostics": death_diag,
            "causal_reconstruction": {
                "sample_count": len(samples),
                "sample_trigger_counts": dict(trigger_counts),
                "first_observed_seconds": samples[0]["observed_seconds"] if samples else None,
                "last_observed_seconds": samples[-1]["observed_seconds"] if samples else None,
                "all_samples_have_12_players": all(len(s["players"]) == 12 for s in samples),
                "sample_preview": samples[0]["features"] if samples else None,
                "sample_coverage_preview": samples[0]["feature_coverage"] if samples else None,
            },
            "budget": self.http.ledger.summary(),
        }
        out_path = self.audit_dir / f"match_probe_{match_id}.json"
        if query_mode == "unified":
            out_path = self.audit_dir / f"match_probe_{match_id}_unified.json"
        atomic_write_json(out_path, report)
        report["report_path"] = str(out_path)
        return report


def _build_cache_ref_entry(res: HistoricalQueryResult) -> dict[str, Any]:
    return {
        "role": res.table_role,
        "cache_key": res.cache_key,
        "sql_sha256": res.sql_sha256,
        "job_id": res.job_id,
        "result_url": res.result_url,
        "wire_format": res.wire_format,
        "from_cache": res.from_cache,
        "compressed_bytes": res.compressed_bytes,
        "decompressed_bytes": res.decompressed_bytes,
    }


def _evaluate_patch_catalog_match(
    cand: Mapping[str, Any],
    *,
    catalog: ItemCatalog | None,
    catalog_patch_version: int | None = None,
) -> dict[str, Any]:
    """Compare match version metadata honestly against item catalog version (never fabricating 6861)."""
    ver_info = cand.get("version_info") if isinstance(cand.get("version_info"), Mapping) else {}
    match_ver = (
        parse_optional_int(ver_info.get("client_version"))
        or parse_optional_int(ver_info.get("patch"))
        or parse_optional_int(ver_info.get("build_version"))
        or parse_optional_int(ver_info.get("game_version"))
        or parse_optional_int(ver_info.get("match_version"))
        or parse_optional_int(ver_info.get("version"))
    )
    expected_ver = catalog_patch_version or (catalog.client_version if catalog else None)
    if match_ver is None:
        status = "unknown_match_version"
    elif expected_ver is None:
        status = "unknown_catalog_version"
    elif match_ver == expected_ver:
        status = "matched"
    else:
        status = "mismatched"
    return {
        "match_version_info": dict(ver_info),
        "match_client_version": match_ver,
        "catalog_client_version": expected_ver,
        "catalog_source": catalog.source if catalog else None,
        "status": status,
    }


def _auto_load_item_catalog(root: Path, item_catalog_path: Path | str | None = None) -> ItemCatalog | None:
    candidates = (
        [Path(item_catalog_path)]
        if item_catalog_path is not None
        else [root / "audit" / "item_catalog.json", root / "catalog" / "items.json"]
    )
    for path in candidates:
        if path.is_file():
            try:
                return ItemCatalog.from_catalog_file(path)
            except (OSError, ValueError, KeyError):
                continue
    return None


def _execute_match_query_and_reconstruct(
    *,
    match_id: int,
    cand: Mapping[str, Any],
    query_client: HistoricalQueryClient,
    projections: Mapping[str, Mapping[str, Any]],
    query_mode: str,
    strategy: str,
    bucket_ticks: int,
    list_transition_mode: str,
    max_bytes_per_job: int,
    gold_is_verified_unspent: bool,
    timing_spec: TimingSemanticsSpec | None,
    controller_upgrades_spec: ControllerUpgradesSpec | None,
    item_catalog: ItemCatalog | None,
    catalog_patch_version: int | None = None,
    pending_job_dir: Path | str | None = None,
    submission_pacing_callback: Callable[[], None] | None = None,
    semantics_status: str | None = None,
    exclude_invalid_training_frames: bool = False,
    stop_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Execute hosted SQL query (or cache/pending resume) and run shared causal reconstruction."""
    cache_refs: list[dict[str, Any]] = []
    if query_mode == "unified":
        sql = build_historical_unified_sql(
            projections,
            bucket_ticks=bucket_ticks,
            include_transitions=True,
            list_transition_mode=list_transition_mode,
        )
        res = query_client.submit_and_fetch(
            match_id,
            "unified",
            sql,
            max_result_bytes=max_bytes_per_job,
            pending_job_dir=pending_job_dir,
            submission_pacing_callback=submission_pacing_callback,
            stop_event=stop_event,
        )
        clock_rows, ctrl_rows, pawn_rows = split_unified_rows(res.rows, projections=projections)
        match_bytes = res.bytes_charged
        cache_refs.append(_build_cache_ref_entry(res))
    elif query_mode == "separate":
        clock_sql = build_table_sql(
            projections["clock"]["table"],
            projections["clock"]["fields"],
            strategy=strategy,
            bucket_ticks=bucket_ticks,
            is_clock_table=True,
            table_role="clock",
            list_transition_mode=list_transition_mode,
        )
        ctrl_sql = build_table_sql(
            projections["controller"]["table"],
            projections["controller"]["fields"],
            strategy=strategy,
            bucket_ticks=bucket_ticks,
            table_role="controller",
            list_transition_mode=list_transition_mode,
        )
        clock_res = query_client.submit_and_fetch(
            match_id,
            "clock",
            clock_sql,
            max_result_bytes=max_bytes_per_job,
            pending_job_dir=pending_job_dir,
            submission_pacing_callback=submission_pacing_callback,
            stop_event=stop_event,
        )
        cache_refs.append(_build_cache_ref_entry(clock_res))
        ctrl_res = query_client.submit_and_fetch(
            match_id,
            "controller",
            ctrl_sql,
            max_result_bytes=max_bytes_per_job,
            pending_job_dir=pending_job_dir,
            submission_pacing_callback=submission_pacing_callback,
            stop_event=stop_event,
        )
        cache_refs.append(_build_cache_ref_entry(ctrl_res))
        pawn_rows = []
        pawn_bytes = 0
        if projections["pawn"]["table"] and projections["pawn"]["fields"]:
            pawn_sql = build_table_sql(
                projections["pawn"]["table"],
                projections["pawn"]["fields"],
                strategy=strategy,
                bucket_ticks=bucket_ticks,
                table_role="pawn",
                list_transition_mode=list_transition_mode,
            )
            pawn_res = query_client.submit_and_fetch(
                match_id,
                "pawn",
                pawn_sql,
                max_result_bytes=max_bytes_per_job,
                pending_job_dir=pending_job_dir,
                submission_pacing_callback=submission_pacing_callback,
                stop_event=stop_event,
            )
            cache_refs.append(_build_cache_ref_entry(pawn_res))
            pawn_rows = pawn_res.rows
            pawn_bytes = pawn_res.bytes_charged
        clock_rows = clock_res.rows
        ctrl_rows = ctrl_res.rows
        match_bytes = clock_res.bytes_charged + ctrl_res.bytes_charged + pawn_bytes
    else:
        raise ValueError(f"Unsupported query_mode: {query_mode!r}")

    recon = CausalMatchReconstructor(
        match_id,
        duration_s=cand.get("duration_s"),
        time_origin=TIME_ORIGIN_MATCH_RELATIVE,
        gold_is_verified_unspent=gold_is_verified_unspent,
        timing_spec=timing_spec,
        controller_upgrades_spec=controller_upgrades_spec,
        item_catalog=item_catalog,
    )
    raw_samples = recon.replay_tables(
        clock_rows=clock_rows,
        controller_rows=ctrl_rows,
        pawn_rows=pawn_rows,
    )
    filtered = CausalFeatureAdapter.filter_valid_training_samples(raw_samples)
    emitted_samples = filtered["valid_samples"] if exclude_invalid_training_frames else raw_samples
    raw_proof_trace = {
        "raw_sample_count": filtered["raw_sample_count"],
        "valid_sample_count": filtered["valid_sample_count"],
        "excluded_sample_count": filtered["excluded_sample_count"],
        "excluded_counts_by_reason": filtered["excluded_counts_by_reason"],
        "excluded_time_coverage_by_reason": filtered["excluded_time_coverage_by_reason"],
        "excluded_frames_trace": filtered["excluded_frames_trace"],
    }
    match_record = {
        "match_id": match_id,
        "collected_at_utc": utc_now(),
        "query_mode": query_mode,
        "strategy": strategy,
        "metadata": dict(cand),
        "bytes_charged": match_bytes,
        "cache_refs": cache_refs,
        "semantics_status": semantics_status or "conservative_contract",
        "gold_is_verified_unspent": bool(gold_is_verified_unspent),
        "patch_catalog_match": _evaluate_patch_catalog_match(
            cand,
            catalog=item_catalog,
            catalog_patch_version=catalog_patch_version,
        ),
        "row_counts": {
            "clock": len(clock_rows),
            "controller": len(ctrl_rows),
            "pawn": len(pawn_rows),
        },
        "raw_proof_trace": raw_proof_trace,
        "samples": emitted_samples,
    }
    return {
        "match_record": match_record,
        "samples": emitted_samples,
        "raw_samples": raw_samples,
        "raw_proof_trace": raw_proof_trace,
        "bytes_charged": match_bytes,
        "cache_refs": cache_refs,
    }


class PilotCollector:
    """Resumable, single-owner-leased, budget-capped 20-completed-ranked-match pilot collector."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        pilot_dir: Path | str | None = None,
        pilot_budget_bytes: int = DEFAULT_PILOT_BUDGET_BYTES,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        self.pilot_dir = Path(pilot_dir) if pilot_dir is not None else (self.http.root / "pilot-20")
        self.matches_dir = self.pilot_dir / "matches"
        self.pilot_budget_bytes = int(pilot_budget_bytes)
        self.auditor = CapabilityAuditor(http, api_base=self.api_base)
        self.meta_client = MatchMetadataClient(http, api_base=self.api_base)
        self.availability = ReplayAvailabilityChecker(http, api_base=self.api_base)
        self.lake_client = LakeDiscoveryClient(http, api_base=self.api_base)

    def collect(
        self,
        *,
        target_matches: int = 20,
        candidate_limit: int = 50,
        strategy: str = "asof",
        query_mode: str = "separate",
        bucket_ticks: int = 320,
        list_transition_mode: str = "cast_varchar",
        max_bytes_per_job: int = 40_000_000,
        seed_match_ids_file: Path | str | None = None,
        candidates_file: Path | str | None = None,
        metadata_file: Path | str | None = None,
        discover_lake: bool = False,
        include_short: bool = True,
        min_short_matches: int = 0,
        min_age_hours: float | None = None,
        max_age_hours: float | None = None,
        use_salts_check: bool = True,
        max_availability_checks: int = 40,
        dry_run: bool = False,
        gold_is_verified_unspent: bool = False,
        timing_spec: TimingSemanticsSpec | None = None,
        controller_upgrades_spec: ControllerUpgradesSpec | None = None,
        item_catalog: ItemCatalog | None = None,
    ) -> dict[str, Any]:
        """Acquire up to ``target_matches`` completed ranked matches under single-owner lease."""
        self.matches_dir.mkdir(parents=True, exist_ok=True)
        with OwnerLease(self.http.ledger.ledger_dir, owner_label="pilot-collector", timeout_seconds=5.0):
            start_budget_bytes = self.http.ledger.total_downloaded_bytes
            openapi = self.auditor.fetch_openapi()
            schema, _schema_meta = self.auditor.fetch_demo_schema(openapi)
            projections = select_verified_table_projections(schema)
            query_client = HistoricalQueryClient(self.http, openapi, api_base=self.api_base)

            candidates: list[dict[str, Any]] = []
            allow_pre_sanitized = False
            lake_discovery_summary: dict[str, Any] | None = None
            skip_salts_for_lake = False
            if metadata_file is not None:
                candidates = load_local_metadata_records(metadata_file)[:candidate_limit]
                allow_pre_sanitized = True
            elif candidates_file is not None or discover_lake:
                raw_cands: list[dict[str, Any]] = []
                if candidates_file is not None:
                    raw_cands.extend(load_ranked_candidates_file(candidates_file))
                if discover_lake:
                    lake_res = self.lake_client.discover_ranked_replay_candidates(
                        limit=candidate_limit,
                        include_short=include_short,
                    )
                    lake_discovery_summary = {
                        "general_count": lake_res["general_count"],
                        "short_stratum_count": lake_res["short_stratum_count"],
                        "total_unique_candidates": lake_res["total_unique_candidates"],
                        "short_candidates_count": lake_res["short_candidates_count"],
                    }
                    raw_cands.extend(lake_res["candidates"])
                # Prioritize short games first if include_short is requested, preserving unique match_ids.
                seen_ids: set[int] = set()
                ordered_cands: list[dict[str, Any]] = []
                short_first = sorted(
                    raw_cands,
                    key=lambda r: (0 if (type(r.get("duration_s")) is int and r["duration_s"] <= 1200) else 1),
                ) if include_short else raw_cands
                for item in short_first:
                    mid = parse_optional_int(item.get("match_id"))
                    if mid is not None and mid not in seen_ids:
                        seen_ids.add(mid)
                        ordered_cands.append(item)
                for item in ordered_cands[:candidate_limit]:
                    mid = int(item["match_id"])
                    try:
                        candidates.append(self.meta_client.fetch_single_match_metadata(mid, disable_steam=True))
                    except HttpClientError as error:
                        candidates.append({"match_id": mid, "eligibility_error": str(error)})
                # Lake candidates already joined match_salts (replay_salt IS NOT NULL AND cluster_id IS NOT NULL).
                skip_salts_for_lake = True
            elif seed_match_ids_file is not None:
                for mid in load_seed_match_ids(seed_match_ids_file, ranked_only=True)[:candidate_limit]:
                    try:
                        candidates.append(self.meta_client.fetch_single_match_metadata(mid, disable_steam=True))
                    except HttpClientError as error:
                        candidates.append({"match_id": mid, "eligibility_error": str(error)})
            else:
                now_ts = int(time.time())
                max_ts = int(now_ts - min_age_hours * 3600) if min_age_hours is not None else None
                min_ts = int(now_ts - max_age_hours * 3600) if max_age_hours is not None else None
                candidates = self.meta_client.discover_recent_ranked_matches(
                    limit=candidate_limit,
                    min_unix_timestamp=min_ts,
                    max_unix_timestamp=max_ts,
                    include_player_stats=False,
                )

            eligible: list[dict[str, Any]] = []
            rejected: list[dict[str, Any]] = []
            for cand in candidates:
                reason = cand.get("eligibility_error") or check_ranked_completed_eligibility(
                    cand, allow_pre_sanitized=allow_pre_sanitized
                )
                if reason is None:
                    eligible.append(cand)
                else:
                    rejected.append({
                        "match_id": cand.get("match_id"),
                        "duration_s": cand.get("duration_s"),
                        "reason": reason,
                    })

            availability_summary: dict[str, Any] | None = None
            if use_salts_check and eligible and not skip_salts_for_lake:
                availability_summary = self.availability.check_candidates(
                    [int(m["match_id"]) for m in eligible],
                    max_checks=max_availability_checks,
                    stop_after_available=target_matches,
                )
                ready_set = set(availability_summary["available_match_ids"])
                ready_eligible = [m for m in eligible if int(m["match_id"]) in ready_set]
            else:
                ready_eligible = eligible

            if include_short and min_short_matches > 0:
                short_pool = [m for m in ready_eligible if (m.get("duration_s") or 0) <= 1200]
                long_pool = [m for m in ready_eligible if (m.get("duration_s") or 0) > 1200]
                ready_eligible = short_pool[:min_short_matches] + long_pool + short_pool[min_short_matches:]

            if dry_run:
                dry_manifest = {
                    "generated_at_utc": utc_now(),
                    "dry_run": True,
                    "query_mode": query_mode,
                    "list_transition_mode": list_transition_mode,
                    "target_matches": target_matches,
                    "candidates_inspected": len(candidates),
                    "eligible_count": len(eligible),
                    "replay_ready_count": len(ready_eligible),
                    "short_games_eligible_le_1200s": sum(1 for m in eligible if (m.get("duration_s") or 0) <= 1200),
                    "short_games_replay_ready_le_1200s": sum(1 for m in ready_eligible if (m.get("duration_s") or 0) <= 1200),
                    "eligible_match_ids": [m["match_id"] for m in eligible[:target_matches]],
                    "replay_ready_match_ids": [m["match_id"] for m in ready_eligible[:target_matches]],
                    "lake_discovery": lake_discovery_summary,
                    "availability_check": availability_summary,
                    "rejected": rejected,
                    "projections": projections,
                    "budget": self.http.ledger.summary(),
                }
                atomic_write_json(self.pilot_dir / "pilot_dry_run.json", dry_manifest)
                return dry_manifest

            collected: list[dict[str, Any]] = []
            failures: list[dict[str, Any]] = []
            stopped_reason: str | None = None

            for cand in ready_eligible:
                if len(collected) >= target_matches:
                    break
                match_id = int(cand["match_id"])
                out_file = self.matches_dir / f"{match_id}.json"

                if out_file.exists():
                    try:
                        saved = json.loads(out_file.read_text(encoding="utf-8"))
                        if isinstance(saved, dict) and saved.get("match_id") == match_id and saved.get("samples"):
                            collected.append({
                                "match_id": match_id,
                                "start_time_utc": cand["start_time_utc"],
                                "duration_s": cand["duration_s"],
                                "team_a_win": cand["team_a_win"],
                                "sample_count": len(saved["samples"]),
                                "bytes_charged_this_run": 0,
                                "resumed_from_disk": True,
                                "file": str(out_file),
                            })
                            continue
                    except (OSError, ValueError):
                        pass

                spent_this_pilot = self.http.ledger.total_downloaded_bytes - start_budget_bytes
                if spent_this_pilot >= self.pilot_budget_bytes:
                    stopped_reason = f"pilot_budget_bytes cap reached ({spent_this_pilot:,} >= {self.pilot_budget_bytes:,})"
                    break

                try:
                    exec_res = _execute_match_query_and_reconstruct(
                        match_id=match_id,
                        cand=cand,
                        query_client=query_client,
                        projections=projections,
                        query_mode=query_mode,
                        strategy=strategy,
                        bucket_ticks=bucket_ticks,
                        list_transition_mode=list_transition_mode,
                        max_bytes_per_job=max_bytes_per_job,
                        gold_is_verified_unspent=gold_is_verified_unspent,
                        timing_spec=timing_spec,
                        controller_upgrades_spec=controller_upgrades_spec,
                        item_catalog=item_catalog,
                        pending_job_dir=self.pilot_dir / "pending-jobs",
                    )
                    samples = exec_res["samples"]
                    match_bytes = exec_res["bytes_charged"]
                    match_record = exec_res["match_record"]
                    if not samples:
                        failures.append({"match_id": match_id, "category": "reconstruction", "reason": "Zero valid 12-player causal samples"})
                        continue

                    atomic_write_json(out_file, match_record)
                    collected.append({
                        "match_id": match_id,
                        "start_time_utc": cand["start_time_utc"],
                        "duration_s": cand["duration_s"],
                        "team_a_win": cand["team_a_win"],
                        "sample_count": len(samples),
                        "bytes_charged_this_run": match_bytes,
                        "resumed_from_disk": False,
                        "file": str(out_file),
                    })
                except (BudgetExceededError, RateLimitError) as stop_err:
                    stopped_reason = f"{type(stop_err).__name__}: {stop_err}"
                    failures.append({"match_id": match_id, "category": "budget_or_rate_limit", "reason": stopped_reason})
                    break
                except NoReplayAvailableError as err:
                    failures.append({"match_id": match_id, "category": "no_replay_available", "reason": str(err)})
                    continue
                except SchemaContractError as err:
                    failures.append({"match_id": match_id, "category": "schema_or_sql_error", "reason": str(err)})
                    break
                except (HistoricalJobError, HttpClientError) as err:
                    failures.append({"match_id": match_id, "category": "job_or_http_error", "reason": f"{type(err).__name__}: {err}"})
                    continue

            split_preview = assign_chronological_splits(collected) if len(collected) >= 4 else {}
            durations = [m["duration_s"] for m in collected if type(m.get("duration_s")) is int]
            manifest = {
                "generated_at_utc": utc_now(),
                "status": "complete" if len(collected) >= target_matches else "partial",
                "stopped_reason": stopped_reason,
                "query_mode": query_mode,
                "strategy": strategy,
                "list_transition_mode": list_transition_mode,
                "bucket_ticks": bucket_ticks if strategy == "asof" else None,
                "target_matches": target_matches,
                "collected_matches": len(collected),
                "short_games_le_1200s": sum(1 for d in durations if d <= 1200),
                "duration_min_s": min(durations) if durations else None,
                "duration_max_s": max(durations) if durations else None,
                "total_samples": sum(m["sample_count"] for m in collected),
                "pilot_budget_bytes": self.pilot_budget_bytes,
                "lake_discovery": lake_discovery_summary,
                "availability_check": availability_summary,
                "matches": collected,
                "chronological_split_preview_60_10_10_20": {str(k): v for k, v in split_preview.items()},
                "failures": failures,
                "rejected_candidates": rejected,
                "budget": self.http.ledger.summary(),
            }
            atomic_write_json(self.pilot_dir / "pilot_manifest.json", manifest)
            return manifest


class CacheOnlyReconstructor:
    """Offline cache-only reconstructor & evaluator (zero network calls, independent of SQL hash)."""

    def __init__(
        self,
        live_v2_root: Path | str,
        *,
        cache_dir: Path | str | None = None,
        semantics_manifest_path: Path | str | None = None,
        item_catalog_path: Path | str | None = None,
        gold_is_verified_unspent: bool = False,
        sample_interval_seconds: float = 5.0,
    ):
        self.root = Path(live_v2_root)
        self.cache_dir = Path(cache_dir) if cache_dir is not None else (self.root / "cache")
        self.cache = DiskCache(self.cache_dir)
        self.contract: SemanticsStatusContract = load_semantics_contract(semantics_manifest_path)
        self.item_catalog = _auto_load_item_catalog(self.root, item_catalog_path)
        self.timing_spec = self.contract.to_timing_spec(allow_controller_alive_fallback=True)
        self.controller_upgrades_spec = self.contract.to_upgrades_spec()
        self.gold_is_verified_unspent = bool(gold_is_verified_unspent and self.contract.gold_is_verified_unspent)
        self.sample_interval_seconds = float(sample_interval_seconds)

    def _scan_cache_index(self) -> dict[int, dict[str, list[dict[str, Any]]]]:
        """Index ``hist_sql_*.meta.json`` files strictly by ``(match_id, role)``."""
        index: dict[int, dict[str, list[dict[str, Any]]]] = {}
        if not self.cache_dir.exists():
            return index
        for meta_path in sorted(self.cache_dir.glob("hist_sql_*.meta.json")):
            key = meta_path.name[: -len(".meta.json")]
            bin_path = self.cache_dir / f"{key}.bin"
            if not bin_path.is_file():
                continue
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(meta, Mapping):
                continue
            mid = parse_optional_int(meta.get("match_id"))
            role = str(meta.get("role") or "").strip().lower()
            if mid is None or not role:
                continue
            entry = {
                "cache_key": key,
                "role": role,
                "meta": dict(meta),
                "mtime_ns": int(bin_path.stat().st_mtime_ns),
            }
            index.setdefault(mid, {}).setdefault(role, []).append(entry)
        for roles in index.values():
            for entries in roles.values():
                entries.sort(key=lambda item: item["mtime_ns"], reverse=True)
        return index

    def _load_cached_tables_for_match(
        self,
        match_id: int,
        saved_match: Mapping[str, Any],
        cache_index: Mapping[int, Mapping[str, list[dict[str, Any]]]],
    ) -> dict[str, Any]:
        """Resolve raw query payloads using persisted ``cache_refs`` or cache metadata index."""
        refs = saved_match.get("cache_refs") if isinstance(saved_match.get("cache_refs"), list) else []
        loaded_blobs: dict[str, tuple[str, Any, str | None]] = {}

        for ref in refs:
            if not isinstance(ref, Mapping):
                continue
            ckey = ref.get("cache_key")
            role = str(ref.get("role") or "").strip().lower()
            if not ckey or not role:
                continue
            entry = self.cache.get(str(ckey))
            if entry is not None:
                loaded_blobs[role] = (str(ckey), entry, ref.get("sql_sha256"))

        if not loaded_blobs:
            by_role = cache_index.get(match_id) or {}
            pref_mode = str(saved_match.get("query_mode") or "").lower()
            if "unified" in by_role and (pref_mode in ("", "unified") or not ("clock" in by_role and "controller" in by_role)):
                pick = by_role["unified"][0]
                entry = self.cache.get(pick["cache_key"])
                if entry is not None:
                    loaded_blobs["unified"] = (pick["cache_key"], entry, pick["meta"].get("sql_sha256"))
            else:
                for role in ("clock", "controller", "pawn"):
                    if role in by_role and by_role[role]:
                        pick = by_role[role][0]
                        entry = self.cache.get(pick["cache_key"])
                        if entry is not None:
                            loaded_blobs[role] = (pick["cache_key"], entry, pick["meta"].get("sql_sha256"))

        if not loaded_blobs:
            return {"found": False, "reason": "No cached query payload found in DiskCache", "cache_refs": []}

        resolved_refs: list[dict[str, Any]] = []
        if "unified" in loaded_blobs:
            ckey, entry, sql_sha = loaded_blobs["unified"]
            parsed = parse_query_result_payload_detailed(
                entry.payload, content_type=str(entry.meta.get("content_type") or "")
            )
            clock_rows, ctrl_rows, pawn_rows = split_unified_rows(parsed.rows)
            resolved_refs.append({
                "role": "unified",
                "cache_key": ckey,
                "sql_sha256": sql_sha or entry.meta.get("sql_sha256"),
                "job_id": entry.meta.get("job_id"),
                "result_url": entry.meta.get("result_url"),
                "wire_format": parsed.wire_format,
                "from_cache": True,
            })
            return {
                "found": True,
                "query_mode": "unified",
                "clock_rows": clock_rows,
                "controller_rows": ctrl_rows,
                "pawn_rows": pawn_rows,
                "cache_refs": resolved_refs,
            }

        if "clock" not in loaded_blobs or "controller" not in loaded_blobs:
            return {
                "found": False,
                "reason": f"Incomplete separate cache roles found: {sorted(loaded_blobs)}",
                "cache_refs": [],
            }

        role_rows: dict[str, list[dict[str, Any]]] = {"clock": [], "controller": [], "pawn": []}
        for role in ("clock", "controller", "pawn"):
            if role not in loaded_blobs:
                continue
            ckey, entry, sql_sha = loaded_blobs[role]
            parsed = parse_query_result_payload_detailed(
                entry.payload, content_type=str(entry.meta.get("content_type") or "")
            )
            role_rows[role] = parsed.rows
            resolved_refs.append({
                "role": role,
                "cache_key": ckey,
                "sql_sha256": sql_sha or entry.meta.get("sql_sha256"),
                "job_id": entry.meta.get("job_id"),
                "result_url": entry.meta.get("result_url"),
                "wire_format": parsed.wire_format,
                "from_cache": True,
            })
        return {
            "found": True,
            "query_mode": "separate",
            "clock_rows": role_rows["clock"],
            "controller_rows": role_rows["controller"],
            "pawn_rows": role_rows["pawn"],
            "cache_refs": resolved_refs,
        }

    def reconstruct_directory(
        self,
        matches_dir: Path | str,
        *,
        output_matches_dir: Path | str | None = None,
        report_path: Path | str | None = None,
    ) -> dict[str, Any]:
        """Reconstruct and evaluate every match JSON in ``matches_dir`` using ONLY local cache."""
        in_dir = Path(matches_dir)
        out_dir = Path(output_matches_dir) if output_matches_dir is not None else None
        if out_dir is not None:
            if out_dir.resolve() == in_dir.resolve():
                raise ValueError(
                    f"Refusing to overwrite raw matches_dir ({in_dir}) in place; pass a separate reviewed directory"
                )
            out_dir.mkdir(parents=True, exist_ok=True)

        cache_index = self._scan_cache_index()
        match_files = sorted(in_dir.glob("*.json")) if in_dir.exists() else []
        per_match: list[dict[str, Any]] = []
        missing_cache: list[dict[str, Any]] = []
        failed_matches: list[dict[str, Any]] = []

        feature_values: dict[str, list[float]] = {}
        feature_null_counts: Counter[str] = Counter()
        total_raw_samples = 0
        total_samples = 0
        total_excluded_samples = 0
        agg_excluded_counts: Counter[str] = Counter()
        agg_excluded_seconds: dict[str, float] = {}
        agg_excluded_bands: dict[str, set[str]] = {}
        total_player_rows = 0
        disconnected_samples = 0
        disconnected_player_rows = 0
        disconnected_inv_unknown = 0
        disconnected_inv_other = 0
        connected_inv_verified = 0
        connected_inv_other = 0
        paused_samples = 0
        active_pause_dead_fail_closed_rows = 0
        all_12_players_ok = True
        strictly_increasing_ok = True
        duration_window_ok = True

        for fpath in match_files:
            try:
                saved = json.loads(fpath.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                failed_matches.append({"file": str(fpath), "reason": f"Unreadable JSON: {exc}"})
                continue
            if not isinstance(saved, Mapping):
                continue
            match_id = parse_optional_int(saved.get("match_id"))
            meta = saved.get("metadata") if isinstance(saved.get("metadata"), Mapping) else {}
            if match_id is None:
                continue
            duration_s = parse_optional_int(meta.get("duration_s"))

            cached_tables = self._load_cached_tables_for_match(match_id, saved, cache_index)
            if not cached_tables["found"]:
                missing_cache.append({"match_id": match_id, "file": str(fpath), "reason": cached_tables["reason"]})
                continue

            recon = CausalMatchReconstructor(
                match_id,
                duration_s=duration_s,
                sample_interval_seconds=self.sample_interval_seconds,
                time_origin=TIME_ORIGIN_MATCH_RELATIVE,
                gold_is_verified_unspent=self.gold_is_verified_unspent,
                timing_spec=self.timing_spec,
                controller_upgrades_spec=self.controller_upgrades_spec,
                item_catalog=self.item_catalog,
            )
            raw_samples = recon.replay_tables(
                clock_rows=cached_tables["clock_rows"],
                controller_rows=cached_tables["controller_rows"],
                pawn_rows=cached_tables["pawn_rows"],
            )
            if not raw_samples:
                failed_matches.append({"match_id": match_id, "reason": "Zero causal samples produced from cache"})
                continue

            filtered = CausalFeatureAdapter.filter_valid_training_samples(raw_samples)
            valid_samples = filtered["valid_samples"]
            raw_obs = [float(s["observed_seconds"]) for s in raw_samples]
            valid_obs = [float(s["observed_seconds"]) for s in valid_samples]
            mono_ok = all(raw_obs[i] > raw_obs[i - 1] for i in range(1, len(raw_obs))) and all(
                valid_obs[i] > valid_obs[i - 1] for i in range(1, len(valid_obs))
            )
            win_ok = duration_s is None or max(raw_obs) < float(duration_s)
            twelve_ok = all(len(s.get("players") or ()) == 12 for s in raw_samples)
            if not mono_ok:
                strictly_increasing_ok = False
            if not win_ok:
                duration_window_ok = False
            if not twelve_ok:
                all_12_players_ok = False

            total_raw_samples += filtered["raw_sample_count"]
            total_samples += filtered["valid_sample_count"]
            total_excluded_samples += filtered["excluded_sample_count"]
            for r_key, r_cnt in filtered["excluded_counts_by_reason"].items():
                agg_excluded_counts[r_key] += int(r_cnt)
            for r_key, cov_info in filtered["excluded_time_coverage_by_reason"].items():
                agg_excluded_seconds[r_key] = round(
                    agg_excluded_seconds.get(r_key, 0.0) + float(cov_info.get("excluded_seconds_approx") or 0.0),
                    4,
                )
                agg_excluded_bands.setdefault(r_key, set()).update(cov_info.get("time_bands") or ())

            for snap in raw_samples:
                if snap.get("paused"):
                    paused_samples += 1
                dc_this_sample = 0
                for p in snap.get("players") or ():
                    total_player_rows += 1
                    stale = bool(p.get("controller_stale"))
                    inv_avail = str((p.get("inventory") or {}).get("availability") or "")
                    life_obj = p.get("life") or {}
                    if snap.get("paused") and life_obj.get("alive") is None and life_obj.get("availability") == "raw_unverified":
                        active_pause_dead_fail_closed_rows += 1
                    if stale:
                        disconnected_player_rows += 1
                        dc_this_sample += 1
                        if inv_avail in ("unavailable", "stale_disconnected"):
                            disconnected_inv_unknown += 1
                        else:
                            disconnected_inv_other += 1
                    else:
                        if inv_avail == "verified":
                            connected_inv_verified += 1
                        else:
                            connected_inv_other += 1
                if dc_this_sample > 0:
                    disconnected_samples += 1

            for snap in valid_samples:
                feats = snap.get("features") or {}
                for k, v in feats.items():
                    if v is None:
                        feature_null_counts[k] += 1
                    elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                        feature_values.setdefault(k, []).append(float(v))

            patch_match = _evaluate_patch_catalog_match(
                meta,
                catalog=self.item_catalog,
                catalog_patch_version=self.contract.patch_version,
            )
            raw_proof_trace = {
                "raw_sample_count": filtered["raw_sample_count"],
                "valid_sample_count": filtered["valid_sample_count"],
                "excluded_sample_count": filtered["excluded_sample_count"],
                "excluded_counts_by_reason": filtered["excluded_counts_by_reason"],
                "excluded_time_coverage_by_reason": filtered["excluded_time_coverage_by_reason"],
                "excluded_frames_trace": filtered["excluded_frames_trace"],
            }
            if out_dir is not None:
                rebuilt = {
                    "match_id": match_id,
                    "collected_at_utc": saved.get("collected_at_utc") or utc_now(),
                    "reconstructed_at_utc": utc_now(),
                    "query_mode": cached_tables["query_mode"],
                    "strategy": saved.get("strategy") or "asof",
                    "metadata": dict(meta),
                    "bytes_charged": 0,
                    "cache_refs": cached_tables["cache_refs"],
                    "semantics_status": self.contract.status,
                    "gold_is_verified_unspent": self.gold_is_verified_unspent,
                    "patch_catalog_match": patch_match,
                    "row_counts": {
                        "clock": len(cached_tables["clock_rows"]),
                        "controller": len(cached_tables["controller_rows"]),
                        "pawn": len(cached_tables["pawn_rows"]),
                    },
                    "raw_proof_trace": raw_proof_trace,
                    "samples": valid_samples,
                }
                atomic_write_json(out_dir / f"{match_id}.json", rebuilt)

            per_match.append({
                "match_id": match_id,
                "duration_s": duration_s,
                "raw_sample_count": filtered["raw_sample_count"],
                "sample_count": len(valid_samples),
                "excluded_sample_count": filtered["excluded_sample_count"],
                "excluded_counts_by_reason": filtered["excluded_counts_by_reason"],
                "first_observed_seconds": raw_obs[0],
                "last_observed_seconds": raw_obs[-1],
                "strictly_increasing_timestamps": mono_ok,
                "duration_window_satisfied": win_ok,
                "all_samples_have_12_players": twelve_ok,
                "paused_samples": sum(1 for s in raw_samples if s.get("paused")),
                "disconnected_controller_samples": sum(
                    1 for s in raw_samples if (s.get("feature_coverage") or {}).get("disconnected_controller_count", 0) > 0
                ),
                "patch_catalog_match": patch_match["status"],
                "cache_refs": cached_tables["cache_refs"],
            })

        feature_stats: dict[str, Any] = {}
        all_feat_keys = sorted(set(feature_values.keys()) | set(feature_null_counts.keys()))
        for k in all_feat_keys:
            vals = feature_values.get(k, [])
            nulls = int(feature_null_counts.get(k, 0))
            denom = total_samples if total_samples > 0 else 1
            if vals:
                stdev = round(statistics.pstdev(vals), 4) if len(vals) > 1 else 0.0
                feature_stats[k] = {
                    "non_null_count": len(vals),
                    "null_count": nulls,
                    "non_null_rate": round(len(vals) / denom, 4),
                    "distinct_values": len(set(vals)),
                    "min": round(min(vals), 4),
                    "max": round(max(vals), 4),
                    "pstdev": stdev,
                }
            else:
                feature_stats[k] = {
                    "non_null_count": 0,
                    "null_count": nulls,
                    "non_null_rate": 0.0,
                    "distinct_values": 0,
                    "min": None,
                    "max": None,
                    "pstdev": None,
                }

        report = {
            "generated_at_utc": utc_now(),
            "offline_cache_only": True,
            "bytes_charged": 0,
            "matches_dir": str(in_dir),
            "cache_dir": str(self.cache_dir),
            "semantics_contract": {
                "status": self.contract.status,
                "verified_for_training": self.contract.verified_for_training,
                "life_verified": self.contract.life_verified,
                "respawn_time_basis": self.contract.respawn_time_basis,
                "fail_closed_dead_while_paused": self.contract.fail_closed_dead_while_paused,
                "connected_inventory_verified": self.contract.connected_inventory_verified,
                "gold_is_verified_unspent": self.gold_is_verified_unspent,
                "catalog_loaded": self.item_catalog is not None,
            },
            "matches_discovered_on_disk": len(match_files),
            "matches_reconstructed": len(per_match),
            "matches_missing_cache": len(missing_cache),
            "matches_failed": len(failed_matches),
            "total_raw_samples": total_raw_samples,
            "total_samples": total_samples,
            "total_excluded_samples": total_excluded_samples,
            "excluded_frames_by_reason": {
                reason: {
                    "excluded_frame_count": int(agg_excluded_counts[reason]),
                    "excluded_frame_fraction_of_raw": round(agg_excluded_counts[reason] / total_raw_samples, 6) if total_raw_samples else 0.0,
                    "excluded_seconds_approx": agg_excluded_seconds.get(reason, 0.0),
                    "time_bands": sorted(agg_excluded_bands.get(reason, ())),
                }
                for reason in sorted(agg_excluded_counts)
            },
            "invariants": {
                "all_samples_have_12_players": all_12_players_ok,
                "strictly_increasing_timestamps": strictly_increasing_ok,
                "duration_window_satisfied": duration_window_ok,
            },
            "player_coverage": {
                "total_player_rows": total_player_rows,
                "paused_samples": paused_samples,
                "active_pause_dead_fail_closed_rows": active_pause_dead_fail_closed_rows,
                "disconnected_samples": disconnected_samples,
                "disconnected_player_rows": disconnected_player_rows,
                "disconnected_inventory_unavailable_rows": disconnected_inv_unknown,
                "disconnected_inventory_other_rows": disconnected_inv_other,
                "connected_inventory_verified_rows": connected_inv_verified,
                "connected_inventory_non_verified_rows": connected_inv_other,
            },
            "feature_variation_and_null_rates": feature_stats,
            "matches": per_match,
            "missing_cache_details": missing_cache,
            "failed_details": failed_matches,
        }
        if report_path is not None:
            atomic_write_json(Path(report_path), report)
            report["report_path"] = str(report_path)
        return report


class HourlySubmissionScheduler:
    """Durable rolling-window rate limiter enforcing <= 200 historical job POST submissions/hour."""

    def __init__(
        self,
        state_path: Path | str,
        *,
        max_submissions_per_hour: int = 200,
        window_seconds: float = 3600.0,
        clock_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], None] = time.sleep,
        max_single_sleep_seconds: float = 60.0,
    ):
        if max_submissions_per_hour < 1:
            raise ValueError("max_submissions_per_hour must be >= 1")
        self.state_path = Path(state_path)
        self.lock = CrossProcessFileLock(self.state_path.with_suffix(".lock"))
        self.max_submissions_per_hour = int(max_submissions_per_hour)
        self.window_seconds = float(window_seconds)
        self._clock = clock_fn
        self._sleep = sleep_fn
        self.max_single_sleep_seconds = max(0.1, float(max_single_sleep_seconds))

    def _load_timestamps_locked(self, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        if not self.state_path.exists():
            return []
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        raw = data.get("submission_timestamps_unix") if isinstance(data, Mapping) else []
        return sorted(
            float(ts)
            for ts in (raw or [])
            if isinstance(ts, (int, float)) and float(ts) > cutoff
        )

    def _save_timestamps_locked(self, timestamps: Sequence[float], total_submitted: int) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(
            self.state_path,
            {
                "schema_version": 1,
                "max_submissions_per_hour": self.max_submissions_per_hour,
                "window_seconds": self.window_seconds,
                "total_recorded_submissions": total_submitted,
                "submission_timestamps_unix": [round(float(t), 6) for t in timestamps],
                "updated_at_utc": utc_now(),
            },
        )

    def current_window_count(self) -> int:
        with self.lock:
            now = float(self._clock())
            return len(self._load_timestamps_locked(now))

    def acquire_slot(
        self,
        *,
        on_wait: Callable[[float], None] | None = None,
        max_wait_seconds: float | None = None,
        stop_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Wait if trailing 1h window is full, then durably record one new submission timestamp."""
        slept_total = 0.0
        while True:
            if stop_event is not None and stop_event.is_set():
                raise _CohortStopRequested("Collector stopping before acquiring submission slot")
            wait_needed = 0.0
            with self.lock:
                if stop_event is not None and stop_event.is_set():
                    raise _CohortStopRequested("Collector stopping before recording submission slot")
                now = float(self._clock())
                timestamps = self._load_timestamps_locked(now)
                existing_total = 0
                if self.state_path.exists():
                    try:
                        prev = json.loads(self.state_path.read_text(encoding="utf-8"))
                        existing_total = int(prev.get("total_recorded_submissions") or 0)
                    except (OSError, ValueError, TypeError):
                        existing_total = 0
                if len(timestamps) < self.max_submissions_per_hour:
                    timestamps.append(now)
                    new_total = existing_total + 1
                    self._save_timestamps_locked(timestamps, new_total)
                    return {
                        "window_count": len(timestamps),
                        "total_recorded_submissions": new_total,
                        "slept_seconds": round(slept_total, 3),
                    }
                wait_needed = max(0.5, (timestamps[0] + self.window_seconds + 1.0) - now)
                if max_wait_seconds is not None and (slept_total + wait_needed) > float(max_wait_seconds):
                    raise RateLimitError(
                        f"Hourly submission window ({self.max_submissions_per_hour}/{self.window_seconds:.0f}s) full; "
                        f"wait {wait_needed:.1f}s exceeds max_wait_seconds={max_wait_seconds}"
                    )
            if on_wait is not None:
                on_wait(wait_needed)
            remaining = wait_needed
            while remaining > 0.0:
                if stop_event is not None and stop_event.is_set():
                    raise _CohortStopRequested("Collector stopping while waiting for submission window")
                step = min(remaining, self.max_single_sleep_seconds)
                if stop_event is not None and self._sleep is time.sleep:
                    if stop_event.wait(step):
                        raise _CohortStopRequested("Collector stopping while waiting for submission window")
                else:
                    self._sleep(step)
                    if stop_event is not None and stop_event.is_set():
                        raise _CohortStopRequested("Collector stopping while waiting for submission window")
                slept_total += step
                remaining = round(remaining - step, 6)


def validate_pilot_review_receipt(path: Path | str) -> tuple[dict[str, Any], str]:
    """Validate explicit reviewed pilot receipt required before launching >= 500 collection."""
    receipt_path = Path(path)
    if not receipt_path.is_file():
        raise ValueError(f"Pilot review receipt not found: {receipt_path}")
    payload = json.loads(receipt_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Invalid pilot review receipt format: {receipt_path}")
    approved = bool(
        payload.get("approved_for_cohort_expansion") is True
        or payload.get("approved_for_500_collection") is True
    )
    if not approved:
        raise ValueError(
            f"Pilot review receipt is not approved for cohort expansion ({receipt_path})"
        )
    evaluated = parse_optional_int(payload.get("pilot_matches_evaluated")) or 0
    if evaluated < 20:
        raise ValueError(
            f"Pilot review receipt must evaluate >= 20 matches (got {evaluated})"
        )
    blockers = payload.get("blocking_issues") or []
    if blockers:
        raise ValueError(f"Pilot review receipt still lists blocking_issues: {blockers}")
    return payload, compute_file_sha256(receipt_path)


class CohortCollector:
    """Resumable, hourly-paced >= 500-match collector gated by verified semantics & pilot review."""

    def __init__(
        self,
        http: BoundedHttpClient,
        *,
        api_base: str = DEFAULT_API_BASE,
        cohort_dir: Path | str | None = None,
        pilot_dir: Path | str | None = None,
        cohort_budget_bytes: int = 2_500_000_000,
        max_submissions_per_hour: int = 200,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.time,
        worker_session_factory: Callable[[], Any] | None = None,
    ):
        self.http = http
        self.api_base = api_base.rstrip("/")
        self.cohort_dir = Path(cohort_dir) if cohort_dir is not None else (self.http.root / "cohort-500")
        self.matches_dir = self.cohort_dir / "matches"
        self.pilot_dir = Path(pilot_dir) if pilot_dir is not None else (self.http.root / "pilot-20")
        self.cohort_budget_bytes = int(cohort_budget_bytes)
        self._worker_session_factory = worker_session_factory
        self.auditor = CapabilityAuditor(http, api_base=self.api_base)
        self.meta_client = MatchMetadataClient(http, api_base=self.api_base)
        self.availability = ReplayAvailabilityChecker(http, api_base=self.api_base)
        self.scheduler = HourlySubmissionScheduler(
            self.cohort_dir / "submission_window.json",
            max_submissions_per_hour=max_submissions_per_hour,
            clock_fn=clock_fn,
            sleep_fn=sleep_fn,
        )

    def _discover_natural_candidates(
        self,
        *,
        target_matches: int,
        metadata_file: Path | str | None,
        batch_limit: int,
        max_pages: int,
        min_unix_timestamp: int | None,
        max_unix_timestamp: int | None,
        use_salts_check: bool,
        excluded_counts: Counter[str],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Collect natural chronological Ranked+Normal+TeamWin candidates without short-game skew."""
        if metadata_file is not None:
            raw_records = load_local_metadata_records(metadata_file)
            eligible: list[dict[str, Any]] = []
            for cand in raw_records:
                err = check_ranked_completed_eligibility(
                    cand,
                    allow_pre_sanitized=(cand.get("distinct_accounts") is True),
                )
                if err is not None:
                    excluded_counts[err] += 1
                    continue
                eligible.append(cand)
            return eligible, False

        eligible = []
        seen_ids: set[int] = set()
        cursor_max = max_unix_timestamp
        goal_cands = max(target_matches + 50, int(target_matches * 1.25))

        for _page in range(max_pages):
            if len(eligible) >= goal_cands:
                break
            batch = self.meta_client.discover_recent_ranked_matches(
                limit=batch_limit,
                min_unix_timestamp=min_unix_timestamp,
                max_unix_timestamp=cursor_max,
                include_player_stats=False,
            )
            if not batch:
                break
            page_min_unix: int | None = None
            for cand in batch:
                mid = parse_optional_int(cand.get("match_id"))
                dt = _parse_utc_iso(cand.get("start_time_utc"))
                if dt is not None:
                    ts = int(dt.timestamp())
                    page_min_unix = ts if page_min_unix is None else min(page_min_unix, ts)
                if mid is None or mid in seen_ids:
                    continue
                seen_ids.add(mid)
                err = check_ranked_completed_eligibility(cand, allow_pre_sanitized=False)
                if err is not None:
                    excluded_counts[err] += 1
                    continue
                if use_salts_check:
                    avail = self.availability.check_match(mid)
                    if not avail.get("available"):
                        excluded_counts["no_replay_available"] += 1
                        continue
                eligible.append(cand)
            if page_min_unix is None or (cursor_max is not None and page_min_unix >= cursor_max):
                break
            cursor_max = page_min_unix - 1
        return eligible, True

    def _try_reuse_pilot_match(
        self,
        match_id: int,
        *,
        out_file: Path,
        cache_reconstructor: CacheOnlyReconstructor,
        cache_index: Mapping[int, Mapping[str, list[dict[str, Any]]]],
    ) -> dict[str, Any] | None:
        pilot_file = self.pilot_dir / "matches" / f"{match_id}.json"
        if not pilot_file.is_file():
            return None
        try:
            saved = json.loads(pilot_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(saved, Mapping) or saved.get("match_id") != match_id:
            return None
        meta = saved.get("metadata") if isinstance(saved.get("metadata"), Mapping) else {}
        cached_tables = cache_reconstructor._load_cached_tables_for_match(match_id, saved, cache_index)
        if not cached_tables["found"]:
            return None
        recon = CausalMatchReconstructor(
            match_id,
            duration_s=parse_optional_int(meta.get("duration_s")),
            time_origin=TIME_ORIGIN_MATCH_RELATIVE,
            gold_is_verified_unspent=cache_reconstructor.gold_is_verified_unspent,
            timing_spec=cache_reconstructor.timing_spec,
            controller_upgrades_spec=cache_reconstructor.controller_upgrades_spec,
            item_catalog=cache_reconstructor.item_catalog,
        )
        raw_samples = recon.replay_tables(
            clock_rows=cached_tables["clock_rows"],
            controller_rows=cached_tables["controller_rows"],
            pawn_rows=cached_tables["pawn_rows"],
        )
        if not raw_samples:
            return None
        filtered = CausalFeatureAdapter.filter_valid_training_samples(raw_samples)
        valid_samples = filtered["valid_samples"]
        raw_proof_trace = {
            "raw_sample_count": filtered["raw_sample_count"],
            "valid_sample_count": filtered["valid_sample_count"],
            "excluded_sample_count": filtered["excluded_sample_count"],
            "excluded_counts_by_reason": filtered["excluded_counts_by_reason"],
            "excluded_time_coverage_by_reason": filtered["excluded_time_coverage_by_reason"],
            "excluded_frames_trace": filtered["excluded_frames_trace"],
        }
        rebuilt = {
            "match_id": match_id,
            "collected_at_utc": saved.get("collected_at_utc") or utc_now(),
            "reused_from_pilot": True,
            "query_mode": cached_tables["query_mode"],
            "strategy": saved.get("strategy") or "asof",
            "metadata": dict(meta),
            "bytes_charged": 0,
            "cache_refs": cached_tables["cache_refs"],
            "semantics_status": cache_reconstructor.contract.status,
            "gold_is_verified_unspent": cache_reconstructor.gold_is_verified_unspent,
            "patch_catalog_match": _evaluate_patch_catalog_match(
                meta,
                catalog=cache_reconstructor.item_catalog,
                catalog_patch_version=cache_reconstructor.contract.patch_version,
            ),
            "row_counts": {
                "clock": len(cached_tables["clock_rows"]),
                "controller": len(cached_tables["controller_rows"]),
                "pawn": len(cached_tables["pawn_rows"]),
            },
            "raw_proof_trace": raw_proof_trace,
            "samples": valid_samples,
        }
        atomic_write_json(out_file, rebuilt)
        return rebuilt

    @staticmethod
    def _build_collected_entry(
        cand: Mapping[str, Any],
        out_file: Path,
        *,
        raw_sample_count: int,
        sample_count: int,
        excluded_sample_count: int,
        bytes_charged: int,
        resumed_from_disk: bool,
        reused_from_pilot: bool,
    ) -> dict[str, Any]:
        """Build the compact per-match summary entry stored in cohort_manifest.json."""
        return {
            "match_id": int(cand["match_id"]),
            "start_time_utc": cand["start_time_utc"],
            "duration_s": cand["duration_s"],
            "team_a_win": cand["team_a_win"],
            "raw_sample_count": int(raw_sample_count),
            "sample_count": int(sample_count),
            "excluded_sample_count": int(excluded_sample_count),
            "bytes_charged_this_run": int(bytes_charged),
            "resumed_from_disk": bool(resumed_from_disk),
            "reused_from_pilot": bool(reused_from_pilot),
            "file": str(out_file),
        }

    def _load_existing_collected_entry(
        self,
        cand: Mapping[str, Any],
        out_file: Path,
    ) -> tuple[dict[str, Any], Mapping[str, Any]] | None:
        """Load and validate a previously saved per-match output JSON for safe resume."""
        if not out_file.exists():
            return None
        match_id = int(cand["match_id"])
        try:
            saved = json.loads(out_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        has_valid_payload = (
            isinstance(saved, dict)
            and saved.get("match_id") == match_id
            and isinstance(saved.get("samples"), list)
            and (bool(saved["samples"]) or isinstance(saved.get("raw_proof_trace"), Mapping))
        )
        if not has_valid_payload:
            return None
        trace = saved.get("raw_proof_trace") if isinstance(saved.get("raw_proof_trace"), Mapping) else {}
        entry = self._build_collected_entry(
            cand,
            out_file,
            raw_sample_count=int(trace.get("raw_sample_count", len(saved["samples"]))),
            sample_count=len(saved["samples"]),
            excluded_sample_count=int(trace.get("excluded_sample_count", 0)),
            bytes_charged=0,
            resumed_from_disk=True,
            reused_from_pilot=bool(saved.get("reused_from_pilot")),
        )
        return entry, (trace.get("excluded_counts_by_reason") or {})

    def _make_worker_http_client(self) -> tuple[BoundedHttpClient, bool]:
        """Create an isolated worker BoundedHttpClient sharing canonical root, ledger, cache, and cooldowns."""
        owns_session = False
        if self._worker_session_factory is not None:
            session = self._worker_session_factory()
            owns_session = callable(getattr(session, "close", None))
        elif isinstance(self.http.session, requests.Session):
            session = requests.Session()
            owns_session = True
        else:
            session = self.http.session
        worker_http = BoundedHttpClient(
            live_v2_root=self.http.root,
            ledger=self.http.ledger,
            cache=self.http.cache,
            session=session,
            api_key=self.http._api_key,
            max_concurrent=1,
            default_timeout=self.http.default_timeout,
            default_max_response_bytes=self.http.default_max_response_bytes,
            max_retries=self.http.max_retries,
            max_retry_sleep_seconds=self.http.max_retry_sleep_seconds,
            max_single_sleep_seconds=self.http.max_single_sleep_seconds,
            max_identical_requests=self.http.max_identical_requests,
            sleep_fn=self.http._sleep,
            clock_fn=self.http._clock,
            monotonic_fn=self.http._monotonic,
        )
        return worker_http, owns_session

    def _execute_worker_match(
        self,
        *,
        worker_http: BoundedHttpClient,
        query_client: HistoricalQueryClient,
        cand: Mapping[str, Any],
        out_file: Path,
        projections: Mapping[str, Mapping[str, Any]],
        query_mode: str,
        strategy: str,
        bucket_ticks: int,
        list_transition_mode: str,
        job_max_bytes: int,
        gold_verified: bool,
        timing_spec: TimingSemanticsSpec | None,
        upgrades_spec: ControllerUpgradesSpec | None,
        item_catalog: ItemCatalog | None,
        contract: SemanticsStatusContract,
        max_wait_seconds_per_turn: float,
        stop_event: threading.Event,
        event_queue: queue.Queue[tuple[Any, ...]],
    ) -> dict[str, Any]:
        """Run one match job inside a bounded worker and return a compact outcome without retaining rows."""
        match_id = int(cand["match_id"])

        def pace_before_submit() -> None:
            if stop_event.is_set():
                raise _CohortStopRequested("Collector stopping before submission")
            active = worker_http.active_cooldown("demo_query")
            if active is not None:
                raise RateLimitError(
                    f"Cooldown active for demo_query until {active.get('retry_at_utc')}",
                    status=429,
                    retry_at=float(active["retry_at"]),
                )
            worker_http.ledger.assert_can_spend(1)
            self.scheduler.acquire_slot(
                on_wait=lambda wait_s, mid=match_id: event_queue.put(("wait", mid, wait_s)),
                max_wait_seconds=max_wait_seconds_per_turn,
                stop_event=stop_event,
            )

        try:
            exec_res = _execute_match_query_and_reconstruct(
                match_id=match_id,
                cand=cand,
                query_client=query_client,
                projections=projections,
                query_mode=query_mode,
                strategy=strategy,
                bucket_ticks=bucket_ticks,
                list_transition_mode=list_transition_mode,
                max_bytes_per_job=job_max_bytes,
                gold_is_verified_unspent=gold_verified,
                timing_spec=timing_spec,
                controller_upgrades_spec=upgrades_spec,
                item_catalog=item_catalog,
                catalog_patch_version=contract.patch_version,
                pending_job_dir=self.cohort_dir / "pending-jobs",
                submission_pacing_callback=pace_before_submit,
                semantics_status=contract.status,
                exclude_invalid_training_frames=True,
                stop_event=stop_event,
            )
            samples = exec_res["samples"]
            raw_samples = exec_res["raw_samples"]
            trace = exec_res["raw_proof_trace"]
            if not raw_samples:
                return {"kind": "empty_samples"}
            atomic_write_json(out_file, exec_res["match_record"])
            entry = self._build_collected_entry(
                cand,
                out_file,
                raw_sample_count=int(trace.get("raw_sample_count", len(raw_samples))),
                sample_count=len(samples),
                excluded_sample_count=int(trace.get("excluded_sample_count", 0)),
                bytes_charged=exec_res["bytes_charged"],
                resumed_from_disk=False,
                reused_from_pilot=False,
            )
            return {
                "kind": "collected",
                "entry": entry,
                "excluded_counts_by_reason": dict(trace.get("excluded_counts_by_reason") or {}),
            }
        except _CohortStopRequested:
            return {"kind": "stopped"}
        except (BudgetExceededError, RateLimitError) as stop_err:
            stop_event.set()
            return {
                "kind": "fatal",
                "category": "budget_or_rate_limit",
                "reason": f"{type(stop_err).__name__}: {stop_err}",
            }
        except SchemaContractError as err:
            stop_event.set()
            return {
                "kind": "fatal",
                "category": "schema_or_sql_error",
                "reason": str(err),
            }
        except NoReplayAvailableError as err:
            return {
                "kind": "failure",
                "excluded_key": "no_replay_available",
                "category": "no_replay_available",
                "reason": str(err),
            }
        except (HistoricalJobError, HttpClientError) as err:
            return {
                "kind": "failure",
                "excluded_key": "job_or_http_error",
                "category": "job_or_http_error",
                "reason": f"{type(err).__name__}: {err}",
            }
        except Exception as exc:
            stop_event.set()
            return {"kind": "unexpected_error", "exc": exc}

    def _collect_concurrent(
        self,
        *,
        candidates: Sequence[Mapping[str, Any]],
        target_matches: int,
        start_budget_bytes: int,
        openapi: OpenApiWireAdapter,
        projections: Mapping[str, Mapping[str, Any]],
        contract: SemanticsStatusContract,
        item_catalog: ItemCatalog | None,
        timing_spec: TimingSemanticsSpec | None,
        upgrades_spec: ControllerUpgradesSpec | None,
        gold_verified: bool,
        query_mode: str,
        strategy: str,
        bucket_ticks: int,
        list_transition_mode: str,
        max_bytes_per_job: int,
        max_wait_seconds_per_turn: float,
        concurrent_jobs: int,
        excluded_counts: Counter[str],
        cache_reconstructor: CacheOnlyReconstructor,
        cache_index: Mapping[int, Mapping[str, list[dict[str, Any]]]],
        progress_path: Path,
        manifest_path: Path,
        pilot_review_receipt_path: Path | str,
        receipt_sha: str,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None, int, Counter[str]]:
        """Execute bounded concurrent match collection with main-thread-only aggregate writes."""
        collected_by_idx: dict[int, dict[str, Any]] = {}
        failures_by_idx: list[tuple[int, dict[str, Any]]] = []
        cohort_excluded_frames: Counter[str] = Counter()
        pilot_reused_count = 0
        stopped_reason: str | None = None
        stop_dispatching = False
        unexpected_error: Exception | None = None
        seen_match_ids: set[int] = set()
        cand_cursor = 0
        in_flight: dict[Future[Any], tuple[int, int, int]] = {}
        baseline_active_reserved = self.http.ledger.active_reserved_bytes
        stop_event = threading.Event()
        event_queue: queue.Queue[tuple[Any, ...]] = queue.Queue()

        def ordered_collected() -> list[dict[str, Any]]:
            return [collected_by_idx[idx] for idx in sorted(collected_by_idx)]

        def ordered_failures() -> list[dict[str, Any]]:
            return [rec for _idx, rec in sorted(failures_by_idx, key=lambda item: item[0])]

        def flush_progress(note: str | None = None) -> None:
            current_collected = ordered_collected()
            durations = [m["duration_s"] for m in current_collected if type(m.get("duration_s")) is int]
            checkpoint = {
                "updated_at_utc": utc_now(),
                "status": "complete" if len(current_collected) >= target_matches else "in_progress",
                "note": note,
                "concurrent_jobs": concurrent_jobs,
                "target_matches": target_matches,
                "collected_matches": len(current_collected),
                "pilot_cache_reused_count": pilot_reused_count,
                "short_games_le_1200s": sum(1 for d in durations if d <= 1200),
                "hourly_window_submissions": self.scheduler.current_window_count(),
                "excluded_reasons": dict(excluded_counts),
                "excluded_frames_by_reason": dict(sorted(cohort_excluded_frames.items())),
                "failure_count": len(failures_by_idx),
                "budget": self.http.ledger.summary(),
            }
            atomic_write_json(progress_path, checkpoint)

        def handle_event(ev: tuple[Any, ...]) -> None:
            nonlocal stopped_reason, stop_dispatching, unexpected_error
            ev_type = ev[0]
            if ev_type == "wait":
                _mid, wait_s = ev[1], ev[2]
                flush_progress(f"Paused {wait_s:.1f}s for <=200/hr submission window")
                return
            if ev_type != "done":
                return
            cand_idx, match_id, outcome = ev[1], ev[2], ev[3]
            matched_fut = next((f for f, meta in in_flight.items() if meta[0] == cand_idx), None)
            if matched_fut is not None:
                in_flight.pop(matched_fut, None)
            kind = outcome["kind"]
            if kind == "collected":
                if len(collected_by_idx) < target_matches:
                    for rk, rv in outcome["excluded_counts_by_reason"].items():
                        cohort_excluded_frames[str(rk)] += int(rv)
                    collected_by_idx[cand_idx] = outcome["entry"]
                    flush_progress(f"Collected match {match_id}")
            elif kind == "empty_samples":
                excluded_counts["zero_causal_samples"] += 1
                failures_by_idx.append(
                    (cand_idx, {"match_id": match_id, "category": "reconstruction", "reason": "Zero valid 12-player causal samples"})
                )
                flush_progress()
            elif kind == "failure":
                excluded_counts[outcome["excluded_key"]] += 1
                failures_by_idx.append(
                    (cand_idx, {"match_id": match_id, "category": outcome["category"], "reason": outcome["reason"]})
                )
                flush_progress()
            elif kind == "fatal":
                if stopped_reason is None:
                    stopped_reason = outcome["reason"]
                stop_dispatching = True
                stop_event.set()
                failures_by_idx.append(
                    (cand_idx, {"match_id": match_id, "category": outcome["category"], "reason": outcome["reason"]})
                )
                flush_progress(stopped_reason)
            elif kind == "unexpected_error":
                stop_dispatching = True
                stop_event.set()
                if unexpected_error is None:
                    unexpected_error = outcome["exc"]

        worker_pool: queue.Queue[tuple[BoundedHttpClient, HistoricalQueryClient, bool]] = queue.Queue()
        created_contexts: list[tuple[BoundedHttpClient, HistoricalQueryClient, bool]] = []
        try:
            for _ in range(concurrent_jobs):
                w_http, owns_sess = self._make_worker_http_client()
                w_qclient = HistoricalQueryClient(
                    w_http,
                    openapi,
                    api_base=self.api_base,
                    availability_store=self.availability.store,
                    sleep_fn=w_http._sleep,
                    monotonic_fn=w_http._monotonic,
                )
                ctx = (w_http, w_qclient, owns_sess)
                created_contexts.append(ctx)
                worker_pool.put(ctx)

            def worker_task(
                cand_idx: int,
                match_id: int,
                cand: Mapping[str, Any],
                out_file: Path,
                job_max_bytes: int,
            ) -> None:
                ctx = worker_pool.get_nowait()
                w_http, w_qclient, _owns = ctx
                outcome: dict[str, Any] = {"kind": "stopped"}
                try:
                    outcome = self._execute_worker_match(
                        worker_http=w_http,
                        query_client=w_qclient,
                        cand=cand,
                        out_file=out_file,
                        projections=projections,
                        query_mode=query_mode,
                        strategy=strategy,
                        bucket_ticks=bucket_ticks,
                        list_transition_mode=list_transition_mode,
                        job_max_bytes=job_max_bytes,
                        gold_verified=gold_verified,
                        timing_spec=timing_spec,
                        upgrades_spec=upgrades_spec,
                        item_catalog=item_catalog,
                        contract=contract,
                        max_wait_seconds_per_turn=max_wait_seconds_per_turn,
                        stop_event=stop_event,
                        event_queue=event_queue,
                    )
                finally:
                    worker_pool.put(ctx)
                    event_queue.put(("done", cand_idx, match_id, outcome))

            def drain_in_flight() -> None:
                while in_flight:
                    try:
                        ev = event_queue.get(timeout=0.5)
                        handle_event(ev)
                    except queue.Empty:
                        if all(f.done() for f in list(in_flight)):
                            while True:
                                try:
                                    handle_event(event_queue.get_nowait())
                                except queue.Empty:
                                    break
                            break

            with ThreadPoolExecutor(max_workers=concurrent_jobs) as executor:
                try:
                    while True:
                        while True:
                            try:
                                handle_event(event_queue.get_nowait())
                            except queue.Empty:
                                break

                        if len(collected_by_idx) >= target_matches and not in_flight:
                            break

                        while (
                            not stop_dispatching
                            and not stop_event.is_set()
                            and cand_cursor < len(candidates)
                            and len(in_flight) < concurrent_jobs
                            and (len(collected_by_idx) + len(in_flight)) < target_matches
                        ):
                            cand = candidates[cand_cursor]
                            cand_idx = cand_cursor
                            match_id = int(cand["match_id"])
                            if match_id in seen_match_ids:
                                cand_cursor += 1
                                continue
                            out_file = self.matches_dir / f"{match_id}.json"

                            existing = self._load_existing_collected_entry(cand, out_file)
                            if existing is not None:
                                seen_match_ids.add(match_id)
                                cand_cursor += 1
                                entry, excl_map = existing
                                for rk, rv in excl_map.items():
                                    cohort_excluded_frames[str(rk)] += int(rv)
                                collected_by_idx[cand_idx] = entry
                                continue

                            reused = self._try_reuse_pilot_match(
                                match_id,
                                out_file=out_file,
                                cache_reconstructor=cache_reconstructor,
                                cache_index=cache_index,
                            )
                            if reused is not None:
                                seen_match_ids.add(match_id)
                                cand_cursor += 1
                                pilot_reused_count += 1
                                trace = reused.get("raw_proof_trace") or {}
                                for rk, rv in (trace.get("excluded_counts_by_reason") or {}).items():
                                    cohort_excluded_frames[str(rk)] += int(rv)
                                collected_by_idx[cand_idx] = self._build_collected_entry(
                                    cand,
                                    out_file,
                                    raw_sample_count=int(trace.get("raw_sample_count", len(reused["samples"]))),
                                    sample_count=len(reused["samples"]),
                                    excluded_sample_count=int(trace.get("excluded_sample_count", 0)),
                                    bytes_charged=0,
                                    resumed_from_disk=False,
                                    reused_from_pilot=True,
                                )
                                flush_progress(f"Reused pilot cache for match {match_id}")
                                continue

                            ledger_sum = self.http.ledger.summary()
                            total_dl = int(ledger_sum["total_downloaded_bytes"])
                            spent = total_dl - start_budget_bytes
                            remaining_cohort = self.cohort_budget_bytes - spent
                            if remaining_cohort <= 0:
                                stopped_reason = f"cohort_budget_bytes cap reached ({spent:,} >= {self.cohort_budget_bytes:,})"
                                stop_dispatching = True
                                break

                            in_flight_budget = sum(meta[2] for meta in in_flight.values())
                            uncommitted_cohort = remaining_cohort - in_flight_budget
                            ledger_uncommitted = max(
                                0,
                                self.http.ledger.cap_bytes - total_dl - baseline_active_reserved - in_flight_budget,
                            )
                            effective_uncommitted = min(uncommitted_cohort, ledger_uncommitted)

                            if in_flight and effective_uncommitted < min(max_bytes_per_job, remaining_cohort):
                                break

                            if not in_flight and effective_uncommitted <= 0:
                                job_cap = min(max_bytes_per_job, remaining_cohort)
                            else:
                                job_cap = min(max_bytes_per_job, max(1, effective_uncommitted))

                            seen_match_ids.add(match_id)
                            cand_cursor += 1
                            fut = executor.submit(worker_task, cand_idx, match_id, cand, out_file, job_cap)
                            in_flight[fut] = (cand_idx, match_id, job_cap)

                        if not in_flight:
                            if (
                                stop_dispatching
                                or stop_event.is_set()
                                or cand_cursor >= len(candidates)
                                or len(collected_by_idx) >= target_matches
                            ):
                                break

                        try:
                            ev = event_queue.get(timeout=0.5)
                            handle_event(ev)
                        except queue.Empty:
                            pass
                except KeyboardInterrupt:
                    stopped_reason = "Interrupted (KeyboardInterrupt)"
                    stop_dispatching = True
                    stop_event.set()
                    drain_in_flight()
                    flush_progress(stopped_reason)
                    partial_collected = ordered_collected()
                    partial_splits = assign_chronological_splits(partial_collected) if len(partial_collected) >= 4 else {}
                    partial_durations = [m["duration_s"] for m in partial_collected if type(m.get("duration_s")) is int]
                    partial_manifest = {
                        "generated_at_utc": utc_now(),
                        "status": "complete" if len(partial_collected) >= target_matches else "partial",
                        "stopped_reason": stopped_reason,
                        "concurrent_jobs": concurrent_jobs,
                        "pilot_review_receipt_path": str(pilot_review_receipt_path),
                        "pilot_review_receipt_sha256": receipt_sha,
                        "semantics_status": contract.status,
                        "gold_is_verified_unspent": gold_verified,
                        "query_mode": query_mode,
                        "strategy": strategy,
                        "list_transition_mode": list_transition_mode,
                        "bucket_ticks": bucket_ticks if strategy == "asof" else None,
                        "target_matches": target_matches,
                        "collected_matches": len(partial_collected),
                        "pilot_cache_reused_count": pilot_reused_count,
                        "short_games_le_1200s": sum(1 for d in partial_durations if d <= 1200),
                        "duration_min_s": min(partial_durations) if partial_durations else None,
                        "duration_max_s": max(partial_durations) if partial_durations else None,
                        "total_raw_samples": sum(m.get("raw_sample_count", m["sample_count"]) for m in partial_collected),
                        "total_samples": sum(m["sample_count"] for m in partial_collected),
                        "total_excluded_samples": sum(m.get("excluded_sample_count", 0) for m in partial_collected),
                        "excluded_reasons": dict(excluded_counts),
                        "excluded_frames_by_reason": dict(sorted(cohort_excluded_frames.items())),
                        "matches": partial_collected,
                        "chronological_split_preview_60_10_10_20": {str(k): v for k, v in partial_splits.items()},
                        "failures": ordered_failures(),
                        "budget": self.http.ledger.summary(),
                    }
                    atomic_write_json(manifest_path, partial_manifest)
                    raise
        finally:
            for w_http, _w_qclient, owns_sess in created_contexts:
                if owns_sess:
                    try:
                        w_http.session.close()
                    except Exception:
                        pass

        if unexpected_error is not None:
            raise unexpected_error
        return (
            ordered_collected(),
            ordered_failures(),
            stopped_reason,
            pilot_reused_count,
            cohort_excluded_frames,
        )

    def collect(
        self,
        *,
        pilot_review_receipt_path: Path | str,
        target_matches: int = 500,
        semantics_manifest_path: Path | str | None = None,
        item_catalog_path: Path | str | None = None,
        metadata_file: Path | str | None = None,
        batch_limit: int = 100,
        max_pages: int = 25,
        min_unix_timestamp: int | None = None,
        max_unix_timestamp: int | None = None,
        use_salts_check: bool = True,
        query_mode: str = "unified",
        strategy: str = "asof",
        bucket_ticks: int = 320,
        list_transition_mode: str = "cast_varchar",
        max_bytes_per_job: int = 40_000_000,
        max_wait_seconds_per_turn: float = 3600.0,
        concurrent_jobs: int = 1,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Collect ``>= target_matches`` natural chronological ranked matches after pilot approval."""
        if isinstance(concurrent_jobs, bool) or not isinstance(concurrent_jobs, int) or not (1 <= concurrent_jobs <= 4):
            raise ValueError(f"concurrent_jobs must be an integer between 1 and 4, got {concurrent_jobs!r}")

        receipt_payload, receipt_sha = validate_pilot_review_receipt(pilot_review_receipt_path)
        contract = load_semantics_contract(semantics_manifest_path)
        item_catalog = _auto_load_item_catalog(self.http.root, item_catalog_path)
        timing_spec = contract.to_timing_spec(allow_controller_alive_fallback=True)
        upgrades_spec = contract.to_upgrades_spec()
        gold_verified = contract.gold_is_verified_unspent

        self.matches_dir.mkdir(parents=True, exist_ok=True)
        progress_path = self.cohort_dir / "cohort_progress.json"
        manifest_path = self.cohort_dir / "cohort_manifest.json"
        cache_reconstructor = CacheOnlyReconstructor(
            self.http.root,
            cache_dir=self.http.cache.cache_dir,
            semantics_manifest_path=semantics_manifest_path,
            item_catalog_path=item_catalog_path,
            gold_is_verified_unspent=gold_verified,
        )
        cache_index = cache_reconstructor._scan_cache_index()

        with OwnerLease(self.http.ledger.ledger_dir, owner_label="cohort-collector", timeout_seconds=5.0):
            start_budget_bytes = self.http.ledger.total_downloaded_bytes
            excluded_counts: Counter[str] = Counter()
            candidates, _from_net = self._discover_natural_candidates(
                target_matches=target_matches,
                metadata_file=metadata_file,
                batch_limit=batch_limit,
                max_pages=max_pages,
                min_unix_timestamp=min_unix_timestamp,
                max_unix_timestamp=max_unix_timestamp,
                use_salts_check=use_salts_check,
                excluded_counts=excluded_counts,
            )

            if dry_run:
                dry_out = {
                    "generated_at_utc": utc_now(),
                    "dry_run": True,
                    "concurrent_jobs": concurrent_jobs,
                    "pilot_review_receipt_sha256": receipt_sha,
                    "pilot_matches_evaluated": receipt_payload.get("pilot_matches_evaluated"),
                    "target_matches": target_matches,
                    "eligible_candidates": len(candidates),
                    "excluded_reasons": dict(excluded_counts),
                    "semantics_status": contract.status,
                    "gold_is_verified_unspent": gold_verified,
                    "budget": self.http.ledger.summary(),
                }
                atomic_write_json(self.cohort_dir / "cohort_dry_run.json", dry_out)
                return dry_out

            openapi = self.auditor.fetch_openapi()
            schema, _schema_meta = self.auditor.fetch_demo_schema(openapi)
            projections = select_verified_table_projections(schema)

            if concurrent_jobs > 1:
                collected, failures, stopped_reason, pilot_reused_count, cohort_excluded_frames = self._collect_concurrent(
                    candidates=candidates,
                    target_matches=target_matches,
                    start_budget_bytes=start_budget_bytes,
                    openapi=openapi,
                    projections=projections,
                    contract=contract,
                    item_catalog=item_catalog,
                    timing_spec=timing_spec,
                    upgrades_spec=upgrades_spec,
                    gold_verified=gold_verified,
                    query_mode=query_mode,
                    strategy=strategy,
                    bucket_ticks=bucket_ticks,
                    list_transition_mode=list_transition_mode,
                    max_bytes_per_job=max_bytes_per_job,
                    max_wait_seconds_per_turn=max_wait_seconds_per_turn,
                    concurrent_jobs=concurrent_jobs,
                    excluded_counts=excluded_counts,
                    cache_reconstructor=cache_reconstructor,
                    cache_index=cache_index,
                    progress_path=progress_path,
                    manifest_path=manifest_path,
                    pilot_review_receipt_path=pilot_review_receipt_path,
                    receipt_sha=receipt_sha,
                )
            else:
                query_client = HistoricalQueryClient(self.http, openapi, api_base=self.api_base)
                collected = []
                failures = []
                stopped_reason = None
                pilot_reused_count = 0
                cohort_excluded_frames = Counter()

                def flush_progress(note: str | None = None) -> None:
                    durations = [m["duration_s"] for m in collected if type(m.get("duration_s")) is int]
                    checkpoint = {
                        "updated_at_utc": utc_now(),
                        "status": "complete" if len(collected) >= target_matches else "in_progress",
                        "note": note,
                        "concurrent_jobs": concurrent_jobs,
                        "target_matches": target_matches,
                        "collected_matches": len(collected),
                        "pilot_cache_reused_count": pilot_reused_count,
                        "short_games_le_1200s": sum(1 for d in durations if d <= 1200),
                        "hourly_window_submissions": self.scheduler.current_window_count(),
                        "excluded_reasons": dict(excluded_counts),
                        "excluded_frames_by_reason": dict(sorted(cohort_excluded_frames.items())),
                        "failure_count": len(failures),
                        "budget": self.http.ledger.summary(),
                    }
                    atomic_write_json(progress_path, checkpoint)

                for cand in candidates:
                    if len(collected) >= target_matches:
                        break
                    match_id = int(cand["match_id"])
                    out_file = self.matches_dir / f"{match_id}.json"

                    existing = self._load_existing_collected_entry(cand, out_file)
                    if existing is not None:
                        entry, excl_map = existing
                        for rk, rv in excl_map.items():
                            cohort_excluded_frames[str(rk)] += int(rv)
                        collected.append(entry)
                        continue

                    reused = self._try_reuse_pilot_match(
                        match_id,
                        out_file=out_file,
                        cache_reconstructor=cache_reconstructor,
                        cache_index=cache_index,
                    )
                    if reused is not None:
                        pilot_reused_count += 1
                        trace = reused.get("raw_proof_trace") or {}
                        for rk, rv in (trace.get("excluded_counts_by_reason") or {}).items():
                            cohort_excluded_frames[str(rk)] += int(rv)
                        collected.append(
                            self._build_collected_entry(
                                cand,
                                out_file,
                                raw_sample_count=int(trace.get("raw_sample_count", len(reused["samples"]))),
                                sample_count=len(reused["samples"]),
                                excluded_sample_count=int(trace.get("excluded_sample_count", 0)),
                                bytes_charged=0,
                                resumed_from_disk=False,
                                reused_from_pilot=True,
                            )
                        )
                        flush_progress(f"Reused pilot cache for match {match_id}")
                        continue

                    spent = self.http.ledger.total_downloaded_bytes - start_budget_bytes
                    if spent >= self.cohort_budget_bytes:
                        stopped_reason = f"cohort_budget_bytes cap reached ({spent:,} >= {self.cohort_budget_bytes:,})"
                        break

                    def pace_before_submit() -> None:
                        active = self.http.active_cooldown("demo_query")
                        if active is not None:
                            raise RateLimitError(
                                f"Cooldown active for demo_query until {active.get('retry_at_utc')}",
                                status=429,
                                retry_at=float(active["retry_at"]),
                            )
                        self.http.ledger.assert_can_spend(1)
                        self.scheduler.acquire_slot(
                            on_wait=lambda wait_s: flush_progress(
                                f"Paused {wait_s:.1f}s for <=200/hr submission window"
                            ),
                            max_wait_seconds=max_wait_seconds_per_turn,
                        )

                    try:
                        exec_res = _execute_match_query_and_reconstruct(
                            match_id=match_id,
                            cand=cand,
                            query_client=query_client,
                            projections=projections,
                            query_mode=query_mode,
                            strategy=strategy,
                            bucket_ticks=bucket_ticks,
                            list_transition_mode=list_transition_mode,
                            max_bytes_per_job=max_bytes_per_job,
                            gold_is_verified_unspent=gold_verified,
                            timing_spec=timing_spec,
                            controller_upgrades_spec=upgrades_spec,
                            item_catalog=item_catalog,
                            catalog_patch_version=contract.patch_version,
                            pending_job_dir=self.cohort_dir / "pending-jobs",
                            submission_pacing_callback=pace_before_submit,
                            semantics_status=contract.status,
                            exclude_invalid_training_frames=True,
                        )
                        samples = exec_res["samples"]
                        raw_samples = exec_res["raw_samples"]
                        trace = exec_res["raw_proof_trace"]
                        if not raw_samples:
                            excluded_counts["zero_causal_samples"] += 1
                            failures.append({"match_id": match_id, "category": "reconstruction", "reason": "Zero valid 12-player causal samples"})
                            flush_progress()
                            continue

                        for rk, rv in (trace.get("excluded_counts_by_reason") or {}).items():
                            cohort_excluded_frames[str(rk)] += int(rv)
                        atomic_write_json(out_file, exec_res["match_record"])
                        collected.append(
                            self._build_collected_entry(
                                cand,
                                out_file,
                                raw_sample_count=int(trace.get("raw_sample_count", len(raw_samples))),
                                sample_count=len(samples),
                                excluded_sample_count=int(trace.get("excluded_sample_count", 0)),
                                bytes_charged=exec_res["bytes_charged"],
                                resumed_from_disk=False,
                                reused_from_pilot=False,
                            )
                        )
                        flush_progress(f"Collected match {match_id}")
                    except (BudgetExceededError, RateLimitError) as stop_err:
                        stopped_reason = f"{type(stop_err).__name__}: {stop_err}"
                        failures.append({"match_id": match_id, "category": "budget_or_rate_limit", "reason": stopped_reason})
                        flush_progress(stopped_reason)
                        break
                    except NoReplayAvailableError as err:
                        excluded_counts["no_replay_available"] += 1
                        failures.append({"match_id": match_id, "category": "no_replay_available", "reason": str(err)})
                        flush_progress()
                        continue
                    except SchemaContractError as err:
                        failures.append({"match_id": match_id, "category": "schema_or_sql_error", "reason": str(err)})
                        flush_progress()
                        break
                    except (HistoricalJobError, HttpClientError) as err:
                        excluded_counts["job_or_http_error"] += 1
                        failures.append({"match_id": match_id, "category": "job_or_http_error", "reason": f"{type(err).__name__}: {err}"})
                        flush_progress()
                        continue

            split_preview = assign_chronological_splits(collected) if len(collected) >= 4 else {}
            durations = [m["duration_s"] for m in collected if type(m.get("duration_s")) is int]
            manifest = {
                "generated_at_utc": utc_now(),
                "status": "complete" if len(collected) >= target_matches else "partial",
                "stopped_reason": stopped_reason,
                "concurrent_jobs": concurrent_jobs,
                "pilot_review_receipt_path": str(pilot_review_receipt_path),
                "pilot_review_receipt_sha256": receipt_sha,
                "semantics_status": contract.status,
                "gold_is_verified_unspent": gold_verified,
                "query_mode": query_mode,
                "strategy": strategy,
                "list_transition_mode": list_transition_mode,
                "bucket_ticks": bucket_ticks if strategy == "asof" else None,
                "target_matches": target_matches,
                "collected_matches": len(collected),
                "pilot_cache_reused_count": pilot_reused_count,
                "short_games_le_1200s": sum(1 for d in durations if d <= 1200),
                "duration_min_s": min(durations) if durations else None,
                "duration_max_s": max(durations) if durations else None,
                "total_raw_samples": sum(m.get("raw_sample_count", m["sample_count"]) for m in collected),
                "total_samples": sum(m["sample_count"] for m in collected),
                "total_excluded_samples": sum(m.get("excluded_sample_count", 0) for m in collected),
                "excluded_reasons": dict(excluded_counts),
                "excluded_frames_by_reason": dict(sorted(cohort_excluded_frames.items())),
                "matches": collected,
                "chronological_split_preview_60_10_10_20": {str(k): v for k, v in split_preview.items()},
                "failures": failures,
                "budget": self.http.ledger.summary(),
            }
            atomic_write_json(manifest_path, manifest)
            return manifest
