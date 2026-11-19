"""Safe, bounded live-broadcast prober using already-published URLs only (zero spectate calls).

Safety invariants:
- Never calls ``/v1/matches/{id}/live/url`` (no new spectate requests).
- Uses narrow single-table SQL projections via ``build_live_projection_sql`` (no JOIN,
  no GROUP BY, no ORDER BY, no tick-modulo WHERE).
- Enforces strict duration, event-count, and byte caps; charges all streamed bytes to
  the durable ``BudgetLedger``.
- Never treats HTTP 200 on ``/v1/matches/demo/schema`` or an ended broadcast as live
  feature proof.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import time
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

from .budget import (
    BoundedHttpClient,
    HttpClientError,
    RateLimitError,
    atomic_write_json,
    utc_now,
    utc_stamp,
)
from .decoding import (
    TIME_ORIGIN_SERVER_ABSOLUTE,
    decode_connected_state,
    decode_uint_array,
    inspect_binary_array_samples,
    parse_optional_int,
)
from .historical import (
    CausalMatchReconstructor,
    diagnose_death_transitions,
    select_verified_table_projections,
    summarize_table_coverage,
)
from .semantics import build_connected_upgrades_spec, build_verified_life_semantics_spec
from .schema import (
    DEFAULT_API_BASE,
    PATH_DEMO_LIVE_QUERY,
    PATH_LIVE_URLS,
    CapabilityAuditor,
    build_live_projection_sql,
)

VALVE_BROADCAST_PATH_RE = re.compile(r"^/tv/(\d+)_\d+/?$")
FORBIDDEN_LIVE_SQL_TOKENS = (" join ", " group by ", " order by ", " % ")
SENSITIVE_ROW_KEYS = ("account_id", "steam_id", "steamid", "persona", "player_name", "name")
MAX_SAFE_LIVE_CONCURRENT_STREAMS = 16
DEFAULT_UNBOUNDED_LIVE_EVENTS = 250_000


def validate_valve_broadcast_url(url: str, *, match_id: int | None = None) -> tuple[str, int]:
    """Validate an already-published Valve broadcast URL and extract its match ID."""
    parsed = urlparse(str(url).strip())
    host = (parsed.hostname or "").lower()
    allowed_host = host.endswith(".steamcontent.com") or host.endswith(".valve.net")
    match = VALVE_BROADCAST_PATH_RE.fullmatch(parsed.path or "")
    if (
        parsed.scheme not in ("http", "https")
        or not allowed_host
        or match is None
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Broadcast URL must be a valid Valve *.steamcontent.com or *.valve.net /tv/<match>_<salt> URL")
    extracted_match_id = int(match.group(1))
    if match_id is not None and extracted_match_id != int(match_id):
        raise ValueError(f"Broadcast URL match_id ({extracted_match_id}) does not match expected ({match_id})")
    return str(url).strip().rstrip("/"), extracted_match_id


def assert_live_safe_sql(sql: str) -> None:
    """Reject SQL constructs known to break or stall live SSE broadcasts."""
    padded = f" {' '.join(sql.lower().split())} "
    for token in FORBIDDEN_LIVE_SQL_TOKENS:
        if token in padded:
            raise ValueError(f"Refusing unsafe live SQL containing {token.strip()!r}: {sql}")


def sanitize_live_row(row: Mapping[str, Any], allowed_keys: Sequence[str]) -> dict[str, Any]:
    """Keep only projected telemetry aliases and meta keys, stripping any player identifiers."""
    allow = set(allowed_keys) | {"tick", "entity_index", "delta_type"}
    clean: dict[str, Any] = {}
    for key, value in row.items():
        lower = str(key).lower()
        if any(bad in lower for bad in SENSITIVE_ROW_KEYS):
            continue
        if key in allow:
            clean[str(key)] = value
    return clean


def load_saved_broadcast_entries(cache_path: Path | str, *, now: float | None = None) -> list[dict[str, Any]]:
    """Read an existing app's saved broadcast-cache.json strictly read-only."""
    path = Path(cache_path)
    if not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        return []
    current = time.time() if now is None else float(now)
    entries: list[dict[str, Any]] = []
    for key, item in raw.items():
        if not isinstance(item, Mapping) or not item.get("url"):
            continue
        try:
            url, mid = validate_valve_broadcast_url(str(item["url"]))
        except ValueError:
            continue
        saved_at = item.get("saved_at")
        age_seconds = (
            round(current - float(saved_at), 1)
            if isinstance(saved_at, (int, float)) and not isinstance(saved_at, bool)
            else None
        )
        entries.append({
            "match_id": mid,
            "cache_key": str(key),
            "broadcast_url": url,
            "saved_at_unix": saved_at,
            "age_seconds": age_seconds,
        })
    entries.sort(key=lambda e: (e["saved_at_unix"] or 0), reverse=True)
    return entries


class LiveBroadcastProber:
    """Probe an already-published live broadcast with strict bounds and honest liveness verdicts."""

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

    def discover_published_broadcasts(self) -> list[dict[str, Any]]:
        """List already-published broadcast URLs without sending any spectate request."""
        url = self.api_base + PATH_LIVE_URLS
        res = self.http.request_bytes(
            "GET",
            url,
            category="live_probe",
            max_response_bytes=2_000_000,
        )
        raw = res.json()
        if not isinstance(raw, list):
            raise HttpClientError(f"Expected list from {PATH_LIVE_URLS}, got {type(raw).__name__}")
        valid: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, Mapping) or not item.get("broadcast_url"):
                continue
            try:
                norm_url, mid = validate_valve_broadcast_url(str(item["broadcast_url"]))
            except ValueError:
                continue
            valid.append({
                "match_id": mid,
                "broadcast_url": norm_url,
                "raw_match_id": item.get("match_id"),
            })
        return valid

    def check_broadcast_sync(self, broadcast_url: str) -> dict[str, Any]:
        """Verify that a broadcast relay's ``/sync`` endpoint is alive and returns a valid tick rate."""
        norm_url, match_id = validate_valve_broadcast_url(broadcast_url)
        sync_url = norm_url + "/sync"
        try:
            res = self.http.request_bytes(
                "GET",
                sync_url,
                category="live_probe",
                include_api_key=False,
                max_response_bytes=65_536,
                timeout=(10.0, 15.0),
                retries=1,
            )
            payload = res.json()
            if not isinstance(payload, Mapping):
                return {
                    "match_id": match_id,
                    "reachable": False,
                    "http_status": res.status_code,
                    "tps": None,
                    "sync_payload": None,
                    "error": "Broadcast /sync did not return a JSON object",
                }
            tps = payload.get("tps")
            valid_tps = isinstance(tps, (int, float)) and not isinstance(tps, bool) and 0 < float(tps) <= 256
            return {
                "match_id": match_id,
                "reachable": bool(valid_tps),
                "http_status": res.status_code,
                "tps": float(tps) if valid_tps else None,
                "sync_payload": {
                    k: v for k, v in payload.items()
                    if k in ("tick", "endtick", "end_tick", "fragment", "tps", "signup_fragment", "rtdelay", "rcvage", "token_redirect")
                },
                "error": None if valid_tps else f"Invalid tps from /sync: {tps!r}",
            }
        except (HttpClientError, RateLimitError, ValueError) as error:
            return {
                "match_id": match_id,
                "reachable": False,
                "http_status": getattr(error, "status", None),
                "tps": None,
                "sync_payload": None,
                "error": str(error),
            }

    def _probe_single_table(
        self,
        broadcast_url: str,
        table: str,
        verified_fields: Mapping[str, str],
        *,
        max_seconds: float,
        max_events: int | None,
        max_bytes: int,
    ) -> dict[str, Any]:
        sql = build_live_projection_sql(table, verified_fields)
        assert_live_safe_sql(sql)
        sse_url = self.api_base + PATH_DEMO_LIVE_QUERY
        stream_error: str | None = None
        raw_result: dict[str, Any] | None = None
        effective_max_events = (
            int(max_events) if (max_events is not None and int(max_events) > 0) else DEFAULT_UNBOUNDED_LIVE_EVENTS
        )
        started_at_utc = utc_now()
        try:
            raw_result = self.http.stream_sse(
                sse_url,
                category="live_probe",
                params={"broadcast_url": broadcast_url, "query": sql},
                max_bytes=max_bytes,
                max_seconds=max_seconds,
                max_events=effective_max_events,
            )
        except (HttpClientError, RateLimitError) as error:
            stream_error = str(error)
        completed_at_utc = utc_now()

        rows: list[dict[str, Any]] = []
        non_message_events: list[dict[str, Any]] = []
        json_parse_errors = 0
        allowed_keys = list(verified_fields.keys())
        if raw_result is not None:
            for item in raw_result["events"]:
                ev_name = item["event"]
                try:
                    parsed = json.loads(item["data"])
                except ValueError:
                    json_parse_errors += 1
                    continue
                if ev_name == "message" and isinstance(parsed, Mapping):
                    rows.append(sanitize_live_row(parsed, allowed_keys))
                else:
                    non_message_events.append({"event": ev_name, "data": parsed})

        ticks = sorted({t for r in rows if (t := parse_optional_int(r.get("tick"))) is not None})
        coverage = summarize_table_coverage(rows, allowed_keys)
        binary_samples: dict[str, Any] = {}
        for col in ("upgrade_item_ids", "upgrade_info", "controller_upgrades_raw", "pawn_abilities", "pawn_consumed_component_ids"):
            if col in verified_fields:
                binary_samples[col] = inspect_binary_array_samples([r.get(col) for r in rows])

        return {
            "table": table,
            "fields": dict(verified_fields),
            "sql": sql,
            "started_at_utc": started_at_utc,
            "completed_at_utc": completed_at_utc,
            "max_seconds_requested": float(max_seconds),
            "max_events_limit": effective_max_events,
            "http_status": raw_result["http_status"] if raw_result else None,
            "stop_reason": raw_result["stop_reason"] if raw_result else "stream_error",
            "elapsed_seconds": raw_result["elapsed_seconds"] if raw_result else 0.0,
            "bytes_read": raw_result["bytes_read"] if raw_result else 0,
            "message_row_count": len(rows),
            "distinct_ticks": len(ticks),
            "tick_min": ticks[0] if ticks else None,
            "tick_max": ticks[-1] if ticks else None,
            "ticks_set": ticks,
            "non_message_events": non_message_events[:10],
            "json_parse_errors": json_parse_errors,
            "stream_error": stream_error,
            "coverage": coverage,
            "binary_samples": binary_samples,
            "sample_rows_sanitized": rows[:5],
            "_captured_rows": rows,
        }

    @staticmethod
    def _extract_item_transitions(controller_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Track item/upgrade list changes across live controller rows."""
        prev_by_ent: dict[int, tuple[tuple[int, ...], int | None]] = {}
        transitions: list[dict[str, Any]] = []
        for row in controller_rows:
            eidx = parse_optional_int(row.get("entity_index"))
            tick = parse_optional_int(row.get("tick"))
            if eidx is None or tick is None:
                continue
            raw_up = row.get("controller_upgrades_raw")
            if raw_up is None:
                continue
            dec = decode_uint_array(raw_up, element_width=8)
            if not dec.is_decoded or dec.values is None:
                continue
            conn = decode_connected_state(row.get("connected_state"))
            vals = tuple(int(v) for v in dec.values if v is not None)
            prev = prev_by_ent.get(eidx)
            if prev is None:
                prev_by_ent[eidx] = (vals, conn)
                continue
            prev_vals, _prev_conn = prev
            if vals != prev_vals:
                prev_by_ent[eidx] = (vals, conn)
                if len(transitions) < 200:
                    transitions.append({
                        "tick": tick,
                        "entity_index": eidx,
                        "connected_state": conn,
                        "prev_count": len(prev_vals),
                        "new_count": len(vals),
                        "added_ids": sorted(set(vals) - set(prev_vals)),
                        "removed_ids": sorted(set(prev_vals) - set(vals)),
                    })
        return {
            "observed_item_transitions": len(transitions),
            "sample": transitions[:30],
        }

    @staticmethod
    def _compute_stream_overlap(stream_results: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
        clk = stream_results.get("clock") or {}
        ctrl = stream_results.get("controller") or {}
        pawn = stream_results.get("pawn") or {}

        c_min, c_max = clk.get("tick_min"), clk.get("tick_max")
        r_min, r_max = ctrl.get("tick_min"), ctrl.get("tick_max")
        p_min, p_max = pawn.get("tick_min"), pawn.get("tick_max")

        clk_ticks = set(clk.get("ticks_set") or ())
        ctrl_ticks = set(ctrl.get("ticks_set") or ())
        exact_overlap = len(clk_ticks & ctrl_ticks)

        span_overlap = 0
        if c_min is not None and c_max is not None and r_min is not None and r_max is not None:
            lo = max(int(c_min), int(r_min))
            hi = min(int(c_max), int(r_max))
            span_overlap = max(0, (hi - lo) + 1)

        return {
            "clock_tick_range": [c_min, c_max] if c_min is not None else None,
            "controller_tick_range": [r_min, r_max] if r_min is not None else None,
            "pawn_tick_range": [p_min, p_max] if p_min is not None else None,
            "clock_controller_exact_shared_ticks": exact_overlap,
            "clock_controller_span_overlap_ticks": span_overlap,
        }

    def probe_broadcast(
        self,
        *,
        broadcast_url: str | None = None,
        discover_published: bool = False,
        saved_cache_path: Path | str | None = None,
        match_id: int | None = None,
        include_pawn: bool = True,
        concurrent: bool = True,
        max_seconds_per_stream: float = 95.0,
        max_events_per_stream: int | None = None,
        max_bytes_per_stream: int = 8_000_000,
    ) -> dict[str, Any]:
        """Probe a live broadcast URL (no spectate calls) on <=16 concurrent narrow streams and save evidence."""
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        selection_source = ""
        resolved_url: str | None = None
        resolved_match_id: int | None = None
        sync_info: dict[str, Any] | None = None
        candidate_notes: list[str] = []

        if broadcast_url:
            resolved_url, resolved_match_id = validate_valve_broadcast_url(broadcast_url, match_id=match_id)
            selection_source = "explicit_broadcast_url"
        elif discover_published:
            selection_source = "public_live_urls_registry"
            published = self.discover_published_broadcasts()
            if match_id is not None:
                published = [p for p in published if p["match_id"] == int(match_id)]
            for cand in published[:5]:
                sync_check = self.check_broadcast_sync(cand["broadcast_url"])
                if sync_check["reachable"]:
                    resolved_url = cand["broadcast_url"]
                    resolved_match_id = cand["match_id"]
                    sync_info = sync_check
                    break
                candidate_notes.append(f"Match {cand['match_id']} /sync unreachable: {sync_check['error']}")
            if resolved_url is None:
                receipt = {
                    "generated_at_utc": utc_now(),
                    "selection_source": selection_source,
                    "spectate_endpoint_called": False,
                    "published_candidates_checked": min(len(published), 5),
                    "candidate_notes": candidate_notes,
                    "live_feature_proof": False,
                    "verdict_reasons": ["No reachable active broadcast found in /v1/matches/live/urls"],
                    "budget": self.http.ledger.summary(),
                }
                out_path = self.audit_dir / f"live_probe_none_{utc_stamp()}.json"
                atomic_write_json(out_path, receipt)
                receipt["report_path"] = str(out_path)
                return receipt
        elif saved_cache_path:
            selection_source = "saved_broadcast_cache_readonly"
            entries = load_saved_broadcast_entries(saved_cache_path)
            if match_id is not None:
                entries = [e for e in entries if e["match_id"] == int(match_id)]
            if not entries:
                raise ValueError(f"No matching broadcast entries in {saved_cache_path}")
            chosen = entries[0]
            resolved_url = chosen["broadcast_url"]
            resolved_match_id = chosen["match_id"]
            if chosen["age_seconds"] is not None and chosen["age_seconds"] > 3600:
                candidate_notes.append(
                    f"Saved broadcast cache entry for match {resolved_match_id} is {chosen['age_seconds']}s old and likely ended"
                )
        else:
            raise ValueError("Specify --broadcast-url, --discover-published, or --from-saved-cache")

        assert resolved_url is not None and resolved_match_id is not None
        if sync_info is None:
            sync_info = self.check_broadcast_sync(resolved_url)
        parsed_url = urlparse(resolved_url)
        stream_results: dict[str, Any] = {}
        verdict_reasons: list[str] = list(candidate_notes)
        live_feature_proof = False
        overlap_summary: dict[str, Any] | None = None
        retained_lifecycle_rows: dict[str, list[dict[str, Any]]] = {}

        if not sync_info["reachable"]:
            verdict_reasons.append(
                f"Broadcast relay /sync is unavailable or ended ({sync_info['error']}); NOT live feature proof"
            )
        else:
            openapi = self.auditor.fetch_openapi()
            schema, _schema_meta = self.auditor.fetch_demo_schema(openapi)
            projections = select_verified_table_projections(schema)

            stream_specs: list[tuple[str, str, Mapping[str, str], int]] = [
                ("clock", projections["clock"]["table"], projections["clock"]["fields"], min(max_bytes_per_stream, 2_000_000)),
                ("controller", projections["controller"]["table"], projections["controller"]["fields"], max_bytes_per_stream),
            ]
            if include_pawn and projections["pawn"]["table"] and projections["pawn"]["fields"]:
                stream_specs.append(("pawn", projections["pawn"]["table"], projections["pawn"]["fields"], max_bytes_per_stream))

            assert len(stream_specs) <= MAX_SAFE_LIVE_CONCURRENT_STREAMS

            if concurrent and len(stream_specs) > 1:
                workers = min(len(stream_specs), MAX_SAFE_LIVE_CONCURRENT_STREAMS)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {
                        role: pool.submit(
                            self._probe_single_table,
                            resolved_url,
                            table,
                            fields,
                            max_seconds=max_seconds_per_stream,
                            max_events=max_events_per_stream,
                            max_bytes=byte_cap,
                        )
                        for role, table, fields, byte_cap in stream_specs
                    }
                    for role, fut in futures.items():
                        stream_results[role] = fut.result()
            else:
                for role, table, fields, byte_cap in stream_specs:
                    stream_results[role] = self._probe_single_table(
                        resolved_url,
                        table,
                        fields,
                        max_seconds=max_seconds_per_stream,
                        max_events=max_events_per_stream,
                        max_bytes=byte_cap,
                    )

            overlap_summary = self._compute_stream_overlap(stream_results)
            for res in stream_results.values():
                res.pop("ticks_set", None)

            clock_captured = stream_results["clock"].pop("_captured_rows", [])
            ctrl_captured = stream_results["controller"].pop("_captured_rows", [])
            pawn_captured = (
                stream_results["pawn"].pop("_captured_rows", [])
                if "pawn" in stream_results
                else []
            )
            retained_lifecycle_rows = {
                "clock_rows": clock_captured[:500],
                "controller_sample_rows": ctrl_captured[:300],
                "pawn_sample_rows": pawn_captured[:300],
            }

            live_recon = CausalMatchReconstructor(
                resolved_match_id,
                tick_rate=float(sync_info.get("tps") or 64.0),
                time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
                timing_spec=build_verified_life_semantics_spec(allow_controller_alive_fallback=True),
                controller_upgrades_spec=build_connected_upgrades_spec(),
            )
            live_samples = live_recon.replay_tables(
                clock_rows=clock_captured,
                controller_rows=ctrl_captured,
                pawn_rows=pawn_captured,
            )
            live_death_diag = diagnose_death_transitions(
                clock_rows=clock_captured,
                controller_rows=ctrl_captured,
                pawn_rows=pawn_captured,
                tick_rate=float(sync_info.get("tps") or 64.0),
                time_origin=TIME_ORIGIN_SERVER_ABSOLUTE,
            )
            live_item_trans = self._extract_item_transitions(ctrl_captured)
            stream_results["live_causal_parity"] = {
                "time_origin": TIME_ORIGIN_SERVER_ABSOLUTE,
                "concurrent_mode": bool(concurrent),
                "sample_count": len(live_samples),
                "first_observed_seconds": live_samples[0]["observed_seconds"] if live_samples else None,
                "last_observed_seconds": live_samples[-1]["observed_seconds"] if live_samples else None,
                "span_seconds": (
                    round(live_samples[-1]["observed_seconds"] - live_samples[0]["observed_seconds"], 3)
                    if len(live_samples) >= 2
                    else 0.0
                ),
                "all_samples_have_12_players": all(len(s["players"]) == 12 for s in live_samples),
                "sample_coverage_preview": live_samples[0]["feature_coverage"] if live_samples else None,
                "death_transitions_captured": live_death_diag["observed_death_transitions_captured"],
                "death_transitions_sample": live_death_diag["transitions_sample"][:20],
                "item_transitions": live_item_trans,
                "stream_tick_overlap": overlap_summary,
            }

            clk = stream_results["clock"]
            ctrl = stream_results["controller"]
            ctrl_cols = ctrl["coverage"]["columns"]
            core_observed = all(
                ctrl_cols.get(col, {}).get("non_null_count", 0) > 0
                for col in ("team", "hero_id", "souls")
            )
            if ctrl["stream_error"]:
                verdict_reasons.append(f"Controller live SSE failed: {ctrl['stream_error']}")
            elif clk["stream_error"] or clk["message_row_count"] < 1:
                verdict_reasons.append(
                    f"Clock live SSE missing or failed (rows={clk['message_row_count']}, err={clk['stream_error']})"
                )
            elif clk["distinct_ticks"] < 2:
                verdict_reasons.append(
                    f"Clock live SSE observed only {clk['distinct_ticks']} distinct tick(s); clock advancement unproven"
                )
            elif ctrl["message_row_count"] < 12:
                verdict_reasons.append(
                    f"Controller live SSE returned only {ctrl['message_row_count']} rows (stop_reason={ctrl['stop_reason']}); insufficient for live proof"
                )
            elif ctrl["distinct_ticks"] < 2:
                verdict_reasons.append(
                    f"Controller live SSE observed only {ctrl['distinct_ticks']} distinct tick(s); advancing stream not proven"
                )
            elif not core_observed:
                verdict_reasons.append("Core controller fields (team/hero_id/souls) were null on live SSE")
            elif len(live_samples) == 0:
                verdict_reasons.append(
                    "Concurrent clock+controller streams produced zero 12-player causal samples "
                    f"(span_overlap_ticks={overlap_summary['clock_controller_span_overlap_ticks']})"
                )
            else:
                live_feature_proof = True
                verdict_reasons.append(
                    f"Verified advancing live concurrent SSE: {len(live_samples)} causal samples, "
                    f"clock ticks={clk['distinct_ticks']}, controller ticks={ctrl['distinct_ticks']}, "
                    f"deaths={live_death_diag['observed_death_transitions_captured']}, "
                    f"item_transitions={live_item_trans['observed_item_transitions']}"
                )

            # Report v2 candidate field live availability explicitly without conflating with core proof.
            v2_live_non_null = sorted(
                col for col, stat in ctrl_cols.items()
                if col not in ("team", "hero_id", "lobby_slot", "souls", "kills", "deaths", "assists")
                and stat.get("non_null_count", 0) > 0
            )
            v2_live_null_only = sorted(
                col for col, stat in ctrl_cols.items()
                if col not in ("team", "hero_id", "lobby_slot", "souls", "kills", "deaths", "assists")
                and stat.get("non_null_count", 0) == 0
            )
            stream_results["v2_controller_field_summary"] = {
                "observed_non_null": v2_live_non_null,
                "null_only_or_unobserved": v2_live_null_only,
            }

        receipt = {
            "generated_at_utc": utc_now(),
            "match_id": resolved_match_id,
            "selection_source": selection_source,
            "spectate_endpoint_called": False,
            "concurrent_streams_enabled": bool(concurrent),
            "max_safe_concurrent_streams": MAX_SAFE_LIVE_CONCURRENT_STREAMS,
            "live_118_table_union_all_blocked": True,
            "broadcast_host": parsed_url.hostname,
            "broadcast_path": parsed_url.path,
            "sync": sync_info,
            "streams": stream_results,
            "retained_lifecycle_rows_sanitized": retained_lifecycle_rows,
            "live_feature_proof": live_feature_proof,
            "verdict_reasons": verdict_reasons,
            "budget": self.http.ledger.summary(),
        }
        out_path = self.audit_dir / f"live_probe_{resolved_match_id}_{utc_stamp()}.json"
        atomic_write_json(out_path, receipt)
        receipt["report_path"] = str(out_path)
        return receipt
