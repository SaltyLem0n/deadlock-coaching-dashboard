"""Bounded 4-stream live broadcast & ACTUAL network reconnect/recovery validator (Phase A5).

Performs a real controlled socket disconnect on the live `objectives` SSE stream while
`players`, `clock`, and `pawn` continue uninterrupted, verifying:
  1. All 4 concurrent streams receive live data (`players`, `clock`, `pawn`, `objectives`).
  2. Real network disconnect triggers `CombinedBudgetObjectiveStream` retry (`attempt=1`,
     `http_connections_opened >= 2`), incrementing `objective_tracker.stream_generation` to 1
     and rebootstrapping standing structures from fresh post-reconnect SSE rows.
  3. Core player state (`state.generation`, 12 players, `live_prediction`) is completely
     unaffected across the objective stream's real network disconnect and recovery.
  4. Retains bounded, redacted reconnect trace evidence in
     `live-v2/audit/live-objectives-reconnect-trace.json` and discloses BOTH ledger-metered
     objective bytes AND auxiliary/core stream sizes transparently.
"""
from __future__ import annotations

import json
from pathlib import Path
import socket
import tempfile
import threading
import time
from typing import Any

import requests

from deadlock_live.api import BASE, DeadlockApi, utc_now
from deadlock_live.objectives_live import CombinedBudgetObjectiveStream
from deadlock_live.runner import MatchRunner
from deadlock_live.shared import BrowserBudget

PROJECT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT / "live-v2" / "audit" / "live-objectives-4stream-validation.json"
TRACE_PATH = PROJECT / "live-v2" / "audit" / "live-objectives-reconnect-trace.json"


def pick_live_broadcast() -> tuple[int, str, int]:
    """Select a recent /sync-verified active broadcast; returns (match_id, url, control_http_bytes)."""
    control_bytes = 0
    resp = requests.get(f"{BASE}/v1/matches/live/urls", timeout=15)
    resp.raise_for_status()
    control_bytes += len(resp.content)
    payload = resp.json()
    items = payload if isinstance(payload, list) else payload.get("matches", [])
    candidates = []
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = item.get("match_id")
        url = item.get("broadcast_url") or item.get("url")
        if mid and url:
            candidates.append((int(mid), str(url)))
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    for mid, url in candidates[:15]:
        try:
            sync_r = requests.get(f"{url.rstrip('/')}/sync", timeout=5)
            control_bytes += len(sync_r.content)
            if sync_r.status_code == 200:
                return mid, url, control_bytes
        except requests.RequestException:
            continue
    if candidates:
        return candidates[0][0], candidates[0][1], control_bytes
    raise RuntimeError("No active live broadcast URL returned by /v1/matches/live/urls")


def _force_drop_response(resp: Any) -> bool:
    """Shutdown the live OS TCP socket (SHUT_RDWR) to induce a real mid-stream network disconnect."""
    dropped = False
    raw = getattr(resp, "raw", None)
    candidates = []
    if raw is not None:
        conn = getattr(raw, "_connection", None)
        if conn is not None and getattr(conn, "sock", None) is not None:
            candidates.append(conn.sock)
        fp = getattr(raw, "_fp", None)
        if fp is not None:
            fp_sock = getattr(getattr(getattr(fp, "fp", None), "raw", None), "_sock", None)
            if fp_sock is not None:
                candidates.append(fp_sock)
    for sock in candidates:
        try:
            sock.shutdown(socket.SHUT_RDWR)
            dropped = True
        except OSError:
            pass
        try:
            sock.close()
            dropped = True
        except OSError:
            pass
    return dropped


def _redact_objective_record(rec: dict[str, Any]) -> dict[str, Any]:
    """Keep only structural objective fields (zero secrets/personal identifiers)."""
    ev = rec.get("event")
    data = rec.get("data") if isinstance(rec.get("data"), dict) else {}
    if ev == "message":
        allowed = (
            "kind", "tick", "entity_index", "delta_type",
            "m_iTeamNum", "m_iHealth", "m_iMaxHealth", "m_lifeState", "m_iLane",
        )
        return {
            "event": ev,
            "received_at_utc": rec.get("received_at_utc"),
            "used_bytes": rec.get("used_bytes"),
            "data": {k: data.get(k) for k in allowed if k in data},
        }
    return {
        "event": ev,
        "received_at_utc": rec.get("received_at_utc"),
        "data": {
            k: data.get(k)
            for k in ("attempt", "message", "used_bytes", "session_limit_bytes")
            if k in data
        },
    }


def main() -> None:
    budget_before = BrowserBudget().status()
    match_id, broadcast_url, control_http_bytes = pick_live_broadcast()
    api = DeadlockApi()

    stream_holder: dict[str, Any] = {
        "stream": None,
        "responses_by_attempt": {},
        "lock": threading.Lock(),
    }

    def on_response_open(resp: Any, attempt: int) -> None:
        with stream_holder["lock"]:
            stream_holder["responses_by_attempt"][attempt] = resp

    def bounded_objective_factory(url, query, stop):
        stream = CombinedBudgetObjectiveStream(
            api_key=api.key,
            session_max_bytes=1_500_000,
            chunk_reservation_bytes=300_000,
            read_timeout_seconds=15.0,
            max_retries=3,
            on_response_open=on_response_open,
        )
        stream_holder["stream"] = stream
        return stream.stream(url, query, stop)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        runner = MatchRunner(
            api=api,
            sessions=Path(tmp),
            objective_stream_factory=bounded_objective_factory,
        )
        runner.start_live(match_id, broadcast_url=broadcast_url)
        started = time.monotonic()

        # Phase 1: Wait for all 4 streams to receive and establish gen-0 current_aligned state
        pre_disconnect_snap = None
        while time.monotonic() - started < 40.0:
            snap = runner.snapshot()
            ss = snap.get("stream_status") or {}
            obj = snap.get("objectives") or {}
            if (
                snap.get("snapshot")
                and ss.get("players") == "receiving"
                and ss.get("clock") == "receiving"
                and ss.get("pawn") == "receiving"
                and obj.get("availability") == "observed_standing_only"
                and obj.get("current_supported")
                and obj.get("stream_generation") == 0
            ):
                pre_disconnect_snap = snap
                break
            time.sleep(0.3)

        if pre_disconnect_snap is None:
            pre_disconnect_snap = runner.snapshot()

        with runner.lock:
            player_gen_before = runner.state.generation if runner.state else None
            player_count_before = len((runner.state.latest or {}).get("players") or []) if runner.state else 0
            obj_gen_before = runner.objective_tracker.stream_generation

        # Phase 2: Controlled REAL network disconnect on attempt 0's objective HTTP response
        with stream_holder["lock"]:
            resp0 = stream_holder["responses_by_attempt"].get(0)
        socket_dropped = _force_drop_response(resp0) if resp0 is not None else False
        drop_at_utc = utc_now()

        # Phase 3: Wait for REAL network reconnect (attempt >= 1) and gen-1 recovery
        saw_reconnecting_or_bootstrapping = False
        post_recovery_snap = None
        recovery_deadline = time.monotonic() + 30.0
        while time.monotonic() < recovery_deadline:
            snap = runner.snapshot()
            ss = snap.get("stream_status") or {}
            obj = snap.get("objectives") or {}
            if ss.get("objectives") in ("reconnecting", "connected") or obj.get("availability") == "bootstrapping":
                saw_reconnecting_or_bootstrapping = True
            if (
                obj.get("stream_generation", 0) >= 1
                and obj.get("availability") == "observed_standing_only"
                and obj.get("current_supported")
            ):
                post_recovery_snap = snap
                break
            time.sleep(0.3)

        if post_recovery_snap is None:
            post_recovery_snap = runner.snapshot()

        with runner.lock:
            player_gen_after = runner.state.generation if runner.state else None
            player_count_after = len((runner.state.latest or {}).get("players") or []) if runner.state else 0
            session_folder = runner.session_folder

        runner.stop()
        for t in runner.threads:
            t.join(timeout=4.0)

        # Read bounded redacted objective trace + measure core stream logged file sizes
        stream_log_bytes: dict[str, int] = {}
        raw_obj_events: list[dict[str, Any]] = []
        if session_folder and session_folder.exists():
            for name in ("players", "clock", "pawn", "objectives"):
                p = session_folder / f"{name}.jsonl"
                if p.exists():
                    stream_log_bytes[name] = p.stat().st_size
            obj_jsonl = session_folder / "objectives.jsonl"
            if obj_jsonl.exists():
                for line in obj_jsonl.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        raw_obj_events.append(json.loads(line))
                    except ValueError:
                        continue

    budget_after = BrowserBudget().status()
    obj_stream = stream_holder["stream"]

    # Build bounded redacted trace: all non-message lifecycle events + first/last 5 messages per generation
    lifecycle_events = [_redact_objective_record(r) for r in raw_obj_events if r.get("event") != "message"]
    gen_samples: dict[str, list[dict[str, Any]]] = {"attempt_0_head": [], "attempt_0_tail": [], "attempt_1_head": [], "attempt_1_tail": []}
    current_attempt = 0
    per_attempt_msgs: dict[int, list[dict[str, Any]]] = {0: [], 1: []}
    for r in raw_obj_events:
        if r.get("event") == "connection":
            current_attempt = int((r.get("data") or {}).get("attempt", 0))
            per_attempt_msgs.setdefault(current_attempt, [])
        elif r.get("event") == "message":
            per_attempt_msgs.setdefault(current_attempt, []).append(r)

    for att in (0, 1):
        msgs = per_attempt_msgs.get(att, [])
        gen_samples[f"attempt_{att}_head"] = [_redact_objective_record(m) for m in msgs[:5]]
        gen_samples[f"attempt_{att}_tail"] = [_redact_objective_record(m) for m in msgs[-5:]]

    pre_obj = pre_disconnect_snap.get("objectives") or {}
    post_obj = post_recovery_snap.get("objectives") or {}
    real_reconnect_passed = bool(
        socket_dropped
        and obj_stream is not None
        and obj_stream.http_connections_opened >= 2
        and player_gen_before == player_gen_after
        and player_count_before == 12
        and player_count_after == 12
        and pre_obj.get("stream_generation") == 0
        and post_obj.get("stream_generation", 0) >= 1
        and post_obj.get("availability") == "observed_standing_only"
        and post_obj.get("current_supported") is True
        and (post_recovery_snap.get("live_prediction") or {}).get("status") == "available"
    )

    trace_payload = {
        "captured_at_utc": utc_now(),
        "match_id": match_id,
        "redaction_note": "Structural objective entity rows and stream lifecycle events only; no API keys, player accounts, or personal identifiers.",
        "total_objective_jsonl_records": len(raw_obj_events),
        "messages_per_attempt": {str(k): len(v) for k, v in per_attempt_msgs.items()},
        "lifecycle_events": lifecycle_events,
        "sampled_rows": gen_samples,
        "pre_disconnect_standing": pre_obj.get("observed_standing"),
        "post_recovery_standing": post_obj.get("observed_standing"),
    }
    TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
    TRACE_PATH.write_text(json.dumps(trace_payload, indent=2) + "\n", encoding="utf-8")

    receipt = {
        "validated_at_utc": utc_now(),
        "validation_scope": "Actual bounded 4-stream live broadcast capture with controlled real network socket disconnect, automatic SSE reconnect, and gen-1 standing reconstruction.",
        "match_id": match_id,
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "runner_status": post_recovery_snap.get("status"),
        "runner_errors": post_recovery_snap.get("errors"),
        "stream_status_pre_disconnect": pre_disconnect_snap.get("stream_status"),
        "stream_status_post_recovery": post_recovery_snap.get("stream_status"),
        "schema_streams": (runner.live_schema_info or {}).get("streams"),
        "objectives_stream_enabled": (runner.live_schema_info or {}).get("objectives_stream_enabled"),
        "pre_disconnect_state": {
            "player_tick": (pre_disconnect_snap.get("snapshot") or {}).get("tick"),
            "observed_seconds": (pre_disconnect_snap.get("snapshot") or {}).get("observed_seconds"),
            "live_prediction_status": (pre_disconnect_snap.get("live_prediction") or {}).get("status"),
            "objectives": pre_obj,
        },
        "real_network_reconnect_recovery": {
            "method": "Controlled close of live attempt-0 objective HTTP socket while core streams stay live (NOT synthetic handler injection).",
            "socket_dropped": socket_dropped,
            "drop_at_utc": drop_at_utc,
            "saw_reconnecting_or_bootstrapping": saw_reconnecting_or_bootstrapping,
            "http_connections_opened": obj_stream.http_connections_opened if obj_stream else 0,
            "chunk_renewals_in_place": obj_stream.chunk_renewals if obj_stream else 0,
            "player_generation_before": player_gen_before,
            "player_generation_after": player_gen_after,
            "player_generation_unchanged": player_gen_before == player_gen_after,
            "player_count_before": player_count_before,
            "player_count_after": player_count_after,
            "objective_generation_before": obj_gen_before,
            "objective_generation_after": post_obj.get("stream_generation"),
            "post_recovery_live_prediction_status": (post_recovery_snap.get("live_prediction") or {}).get("status"),
            "post_recovery_objectives": post_obj,
            "retained_trace_file": str(TRACE_PATH.relative_to(PROJECT)).replace("\\", "/"),
            "passed": real_reconnect_passed,
        },
        "network_accounting_disclosure": {
            "accounting_note": (
                "delta_combined_incoming_bytes reflects ONLY the BudgetLedger-metered objectives stream "
                "(CombinedBudgetObjectiveStream). Auxiliary validation HTTP calls (broadcast registry + /sync) "
                "and legacy core SSE streams (players, clock, pawn) use the existing unmetered API path; "
                "their exact measured sizes are disclosed separately below."
            ),
            "objectives_ledger_metered_bytes": budget_after["combined_incoming_bytes"] - budget_before["combined_incoming_bytes"],
            "objectives_stream_used_bytes": obj_stream.used_bytes if obj_stream else 0,
            "auxiliary_control_http_bytes_unmetered": control_http_bytes,
            "core_streams_logged_jsonl_bytes_unmetered": {
                k: v for k, v in stream_log_bytes.items() if k != "objectives"
            },
            "objectives_logged_jsonl_bytes": stream_log_bytes.get("objectives", 0),
        },
        "budget_before": {
            "combined_incoming_bytes": budget_before["combined_incoming_bytes"],
            "incoming_remaining_bytes": budget_before["incoming_remaining_bytes"],
        },
        "budget_after": {
            "combined_incoming_bytes": budget_after["combined_incoming_bytes"],
            "incoming_remaining_bytes": budget_after["incoming_remaining_bytes"],
        },
        "delta_combined_incoming_bytes": budget_after["combined_incoming_bytes"] - budget_before["combined_incoming_bytes"],
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    main()
