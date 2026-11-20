"""Local-only labelled fixture preview server for visually verifying Phase A UI states.

Serves the exact production `web/` assets (`index.html`, `app.js`, `style.css`, `/assets/*`)
on localhost and generates `/api/state` payloads through the real `LiveObjectiveTracker` and
`build_coaching_advice` functions for three explicitly labelled local synthetic fixtures:
  - /fixture/active   -> current_aligned observed standing state (no structural/urgent alerts)
  - /fixture/retained -> stale_retained lagging state (retained structural note; urgent suppressed)
  - /fixture/urgent   -> current_aligned weakened base + 12/12 verified + 54s dead ally + 4 alive enemies

No live network calls, no model mutations, and no session writes are performed.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import time
from urllib.parse import urlparse

from deadlock_live.api import PROJECT
from deadlock_live.coaching import build_coaching_advice
from deadlock_live.objectives_live import LiveObjectiveTracker
from deadlock_live.server import CSP_POLICY, resolve_static_asset
from deadlock_live.teams import team_display_map

WEB_DIR = PROJECT / "web"
HEROES_PATH = PROJECT / "models" / "heroes.json"


def _load_catalog() -> dict:
    return json.loads(HEROES_PATH.read_bytes()) if HEROES_PATH.exists() else {}


def _fixture_players(*, team_a_alive, team_a_respawn, team_b_alive):
    hero_ids_a = [1, 2, 3, 4, 6, 7]
    hero_ids_b = [10, 11, 12, 13, 14, 15]
    players = []
    for i in range(6):
        players.append({
            "slot": i,
            "team": 2,
            "hero_id": hero_ids_a[i],
            "souls": 18200 - i * 900,
            "kills": 4 - (i % 3),
            "deaths": 2 + (i % 2),
            "assists": 6,
            "alive": team_a_alive[i],
            "respawn_remaining_s": team_a_respawn[i] if team_a_alive[i] is False else None,
            "connected_state": "connected",
            "controller_stale": False,
        })
    for i in range(6):
        players.append({
            "slot": i + 6,
            "team": 3,
            "hero_id": hero_ids_b[i],
            "souls": 21400 - i * 800,
            "kills": 5 - (i % 2),
            "deaths": 2,
            "assists": 7,
            "alive": team_b_alive[i],
            "respawn_remaining_s": 18.0 if team_b_alive[i] is False else None,
            "connected_state": "connected",
            "controller_stale": False,
        })
    return players


def build_fixture_state(name: str, catalog: dict) -> dict:
    """Build a complete /api/state payload using real LiveObjectiveTracker + build_coaching_advice."""
    now_utc = "2026-11-20T10:30:00+00:00"
    tracker = LiveObjectiveTracker(tick_rate=64.0)
    tracker.mark_connected()
    tracker.record_budget_usage(used_bytes=274_840, limit_bytes=50_000_000)

    if name == "active":
        # Current aligned: standing structures on both sides, no base defense loss
        for idx, (team, lane) in enumerate([(2, 1), (2, 4), (3, 1), (3, 4), (3, 6)], start=10):
            tracker.apply_row({
                "kind": "t1", "tick": 19968, "entity_index": idx, "delta_type": "create",
                "m_iTeamNum": team, "m_iHealth": 4200, "m_iMaxHealth": 5000, "m_lifeState": 0, "m_iLane": lane,
            }, received_at_utc=now_utc)
        for idx, (team, lane) in enumerate([(2, 1), (2, 4), (3, 1), (3, 4)], start=30):
            tracker.apply_row({
                "kind": "t2", "tick": 19968, "entity_index": idx, "delta_type": "create",
                "m_iTeamNum": team, "m_iHealth": 8500, "m_iMaxHealth": 9000, "m_lifeState": 0, "m_iLane": lane,
            }, received_at_utc=now_utc)
        for idx in range(6):
            tracker.apply_row({
                "kind": "barrack", "tick": 19968, "entity_index": 50 + idx, "delta_type": "create",
                "m_iTeamNum": 2, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6, 6)[idx],
            }, received_at_utc=now_utc)
            tracker.apply_row({
                "kind": "barrack", "tick": 19968, "entity_index": 60 + idx, "delta_type": "create",
                "m_iTeamNum": 3, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6, 6)[idx],
            }, received_at_utc=now_utc)
        tracker.apply_row({
            "kind": "t3", "tick": 19968, "entity_index": 90, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc=now_utc)
        tracker.apply_row({
            "kind": "t3", "tick": 19968, "entity_index": 91, "delta_type": "create",
            "m_iTeamNum": 3, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc=now_utc)

        player_tick = 20000
        players = _fixture_players(
            team_a_alive=[True, True, True, True, True, True],
            team_a_respawn=[0, 0, 0, 0, 0, 0],
            team_b_alive=[True, True, True, True, True, False],
        )
        objectives = tracker.state_at_tick(player_tick, tick_rate=64.0, paused=False)
        label = "LABELLED LOCAL UI FIXTURE [active_aligned] — Synthetic fixture verifying current aligned observed standing structures (not a live match)."

    elif name == "retained":
        # Stale retained (>75s lag): Base Guardian statue lost at tick 7000, queried at tick 20000 (203.1s lag)
        for idx in range(6):
            tracker.apply_row({
                "kind": "barrack", "tick": 6000, "entity_index": 50 + idx, "delta_type": "create",
                "m_iTeamNum": 2, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6, 6)[idx],
            }, received_at_utc="2026-11-20T10:26:37+00:00")
        for idx in range(5):
            tracker.apply_row({
                "kind": "barrack", "tick": 6000, "entity_index": 60 + idx, "delta_type": "create",
                "m_iTeamNum": 3, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6)[idx],
            }, received_at_utc="2026-11-20T10:26:37+00:00")
        # Destroy two Team A Base Guardian statues at tick 7000
        for dead_idx in (50, 51):
            tracker.apply_row({
                "kind": "barrack", "tick": 7000, "entity_index": dead_idx, "delta_type": "update",
                "m_iTeamNum": 2, "m_iHealth": 0, "m_iMaxHealth": 4000, "m_lifeState": 2, "m_iLane": 1,
            }, received_at_utc="2026-11-20T10:26:37+00:00")
        tracker.apply_row({
            "kind": "t3", "tick": 7000, "entity_index": 90, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc="2026-11-20T10:26:37+00:00")
        tracker.apply_row({
            "kind": "t3", "tick": 7000, "entity_index": 91, "delta_type": "create",
            "m_iTeamNum": 3, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc="2026-11-20T10:26:37+00:00")

        player_tick = 20000
        players = _fixture_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[55.0, 0, 0, 0, 0, 0],
            team_b_alive=[True, True, True, True, False, False],
        )
        objectives = tracker.state_at_tick(player_tick, tick_rate=64.0, paused=False)
        label = "LABELLED LOCAL UI FIXTURE [retained_lagging] — Synthetic fixture verifying 203.1s lagging retained observation with urgent advice suppressed (not a live match)."

    else:  # "urgent"
        # Current aligned + weakened base defenses on Hidden King + 12/12 verified + 54s dead ally + 4 alive enemies
        for idx, lane in [(10, 4), (11, 6)]:
            tracker.apply_row({
                "kind": "t2", "tick": 19900, "entity_index": idx, "delta_type": "create",
                "m_iTeamNum": 3, "m_iHealth": 7500, "m_iMaxHealth": 9000, "m_lifeState": 0, "m_iLane": lane,
            }, received_at_utc=now_utc)
        for idx in range(6):
            tracker.apply_row({
                "kind": "barrack", "tick": 19800, "entity_index": 50 + idx, "delta_type": "create",
                "m_iTeamNum": 2, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6, 6)[idx],
            }, received_at_utc=now_utc)
            tracker.apply_row({
                "kind": "barrack", "tick": 19800, "entity_index": 60 + idx, "delta_type": "create",
                "m_iTeamNum": 3, "m_iHealth": 4000, "m_iMaxHealth": 4000, "m_lifeState": 0, "m_iLane": (1, 1, 4, 4, 6, 6)[idx],
            }, received_at_utc=now_utc)
        for dead_idx in (50, 51):
            tracker.apply_row({
                "kind": "barrack", "tick": 19920, "entity_index": dead_idx, "delta_type": "update",
                "m_iTeamNum": 2, "m_iHealth": 0, "m_iMaxHealth": 4000, "m_lifeState": 2, "m_iLane": 1,
            }, received_at_utc=now_utc)
        tracker.apply_row({
            "kind": "t3", "tick": 19920, "entity_index": 90, "delta_type": "create",
            "m_iTeamNum": 2, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc=now_utc)
        tracker.apply_row({
            "kind": "t3", "tick": 19920, "entity_index": 91, "delta_type": "create",
            "m_iTeamNum": 3, "m_iHealth": 12000, "m_iMaxHealth": 12000, "m_lifeState": 0, "m_iLane": 0,
        }, received_at_utc=now_utc)

        player_tick = 20000
        players = _fixture_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[54.0, 0, 0, 0, 0, 0],
            team_b_alive=[True, True, True, True, False, False],
        )
        objectives = tracker.state_at_tick(player_tick, tick_rate=64.0, paused=False)
        label = "LABELLED LOCAL UI FIXTURE [urgent_alert] — Synthetic fixture verifying separated structural warning + gated urgent base defense check (not a live match)."

    snapshot = {
        "tick": player_tick,
        "observed_seconds": 1560.0,
        "paused": False,
        "received_at_utc": now_utc,
        "players": players,
    }
    coaching = build_coaching_advice(
        snapshot=snapshot,
        focus_side="team_a",
        catalog=catalog,
        mode="live",
        status="live",
        stale=False,
        objectives=objectives,
    )
    return {
        "app_id": "ict336-deadlock-coaching-dashboard-fixture-preview",
        "app_name": "ICT 336 Deadlock Coaching Dashboard (Labelled Fixture Preview)",
        "project_root": str(PROJECT),
        "status": "live",
        "mode": "live",
        "message": label,
        "match_id": 999000001,
        "snapshot": snapshot,
        "received_age_seconds": 1.2,
        "stale": False,
        "checkpoints": [],
        "active_checkpoint": None,
        "comeback_12m": None,
        "team_display": team_display_map(),
        "coaching": coaching,
        "objectives": objectives,
        "role_revision": 0,
        "soul_history": [],
        "experimental": None,
        "experimental_enabled": False,
        "score_history": [],
        "errors": [],
        "model_verification": [],
        "live_prediction": {
            "available": False,
            "status": "waiting_telemetry",
            "reason": f"Labelled local UI fixture ({name}) — model scoring intentionally omitted in UI preview.",
        },
        "v2_score_history": [],
        "v2_source_quality": None,
        "cooldown": {"active": False, "retry_at": None},
        "api_key_configured": False,
        "session_folder": None,
        "workers_alive": 0,
        "stream_status": {
            "players": "receiving",
            "clock": "receiving",
            "pawn": "receiving",
            "objectives": "receiving",
        },
    }


def make_handler(state_box: dict, catalog: dict):
    class FixturePreviewHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Security-Policy", CSP_POLICY)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path

            if path in ("/fixture/active", "/fixture/retained", "/fixture/urgent"):
                state_box["fixture"] = path.rsplit("/", 1)[-1]
                self.send_response(302)
                self.send_header("Location", "/#live-objectives-panel")
                self.end_headers()
                return

            if path == "/api/state":
                payload = build_fixture_state(state_box["fixture"], catalog)
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")
                return
            if path == "/api/catalog":
                self._send(200, json.dumps(catalog).encode("utf-8"), "application/json; charset=utf-8")
                return
            if path == "/api/item-catalog":
                self._send(200, json.dumps({"available": False, "status": "unavailable", "items": []}).encode("utf-8"), "application/json; charset=utf-8")
                return
            if path in ("/", "/index.html"):
                self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/app.js":
                self._send(200, (WEB_DIR / "app.js").read_bytes(), "application/javascript; charset=utf-8")
                return
            if path == "/style.css":
                self._send(200, (WEB_DIR / "style.css").read_bytes(), "text/css; charset=utf-8")
                return
            if path.startswith("/assets/"):
                resolved = resolve_static_asset(WEB_DIR / "assets", path)
                if resolved is not None:
                    asset_path, mime = resolved
                    self._send(200, asset_path.read_bytes(), mime)
                    return
            self._send(404, b"Not found", "text/plain; charset=utf-8")

    return FixturePreviewHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Local labelled UI fixture preview server.")
    parser.add_argument("--port", type=int, default=8791)
    parser.add_argument("--fixture", choices=("active", "retained", "urgent"), default="active")
    args = parser.parse_args()

    catalog = _load_catalog()
    state_box = {"fixture": args.fixture}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(state_box, catalog))
    print(f"Fixture preview listening on http://127.0.0.1:{args.port}/ (initial={args.fixture})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
