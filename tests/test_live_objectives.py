"""Comprehensive unit, rejection, and isolation tests for Phase A2–A5 live objectives."""
from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

import requests
from urllib3 import exceptions as urllib3_exceptions

from deadlock_live.api import build_stream_queries
from deadlock_live.coaching import build_coaching_advice
from deadlock_live.objectives_live import (
    CombinedBudgetObjectiveStream,
    IncrementalSSEParser,
    LiveObjectiveTracker,
    OBJECTIVE_TABLES,
    REQUIRED_OBJECTIVE_COLUMNS,
    build_live_objective_query,
)
from deadlock_live.runner import MatchRunner
from deadlock_live.shared import BrowserBudget
from deadlock_live.v2.budget import BudgetLedger, HARD_CAP_BYTES


def _full_schema_payload():
    tables = [
        {
            'name': 'CCitadelPlayerController',
            'columns': [
                'tick', 'entity_index', 'delta_type',
                'm_iTeamNum', 'm_PlayerDataGlobal__m_nHeroID', 'm_unLobbyPlayerSlot',
                'm_PlayerDataGlobal__m_iGoldNetWorth', 'm_PlayerDataGlobal__m_iPlayerKills',
                'm_PlayerDataGlobal__m_iDeaths', 'm_PlayerDataGlobal__m_iPlayerAssists',
            ],
        },
        {
            'name': 'CCitadelGameRulesProxy',
            'columns': [
                'tick', 'entity_index', 'delta_type',
                'm_pGameRules__m_flGameStartTime', 'm_pGameRules__m_nMatchClockUpdateTick',
                'm_pGameRules__m_flMatchClockAtLastUpdate', 'm_pGameRules__m_nTotalPausedTicks',
                'm_pGameRules__m_nPauseStartTick', 'm_pGameRules__m_bGamePaused',
                'm_pGameRules__m_bServerPaused',
            ],
        },
        {
            'name': 'CCitadelPlayerPawn',
            'columns': [
                'tick', 'entity_index', 'delta_type',
                'm_lifeState', 'm_iHealth', 'm_iTeamNum',
            ],
        },
    ]
    for _kind, tbl in OBJECTIVE_TABLES:
        tables.append({'name': tbl, 'columns': list(REQUIRED_OBJECTIVE_COLUMNS)})
    return {'tables': tables, 'metadata': {'match_id': 999}}


def _make_12_players(*, team_a_alive=None, team_b_alive=None, team_a_respawn=None):
    team_a_alive = team_a_alive if team_a_alive is not None else [True] * 6
    team_b_alive = team_b_alive if team_b_alive is not None else [True] * 6
    team_a_respawn = team_a_respawn if team_a_respawn is not None else [0.0] * 6
    players = []
    for i in range(6):
        players.append({
            'slot': i,
            'team': 2,
            'hero_id': i + 1,
            'souls': 12000 + i * 500,
            'kills': 2,
            'deaths': 1,
            'assists': 3,
            'alive': team_a_alive[i],
            'respawn_remaining_s': team_a_respawn[i] if team_a_alive[i] is False else None,
        })
    for i in range(6):
        players.append({
            'slot': i + 6,
            'team': 3,
            'hero_id': i + 11,
            'souls': 15000 + i * 500,
            'kills': 3,
            'deaths': 1,
            'assists': 4,
            'alive': team_b_alive[i],
            'respawn_remaining_s': 0.0 if team_b_alive[i] is False else None,
        })
    return players


class _BoundedRawStream:
    """Streaming byte source that respects raw.read(amt) and optional mid-stream error."""

    def __init__(self, body: bytes, *, fail_after_bytes: int | None = None, fail_exc: Exception | None = None):
        self._bio = io.BytesIO(body)
        self._fail_after = fail_after_bytes
        self._fail_exc = fail_exc
        self._delivered = 0

    def read(self, amt: int = -1, decode_content: bool = True) -> bytes:
        if self._fail_after is not None and self._delivered >= self._fail_after:
            raise (self._fail_exc or requests.ConnectionError("Simulated mid-stream socket reset"))
        if amt is None or amt < 0:
            data = self._bio.read()
        else:
            cap = amt
            if self._fail_after is not None:
                cap = min(cap, max(0, self._fail_after - self._delivered))
            data = self._bio.read(cap)
        self._delivered += len(data)
        return data


class _FakeStreamResponse:
    def __init__(self, body: bytes | list[bytes], status_code: int = 200, *, fail_after_bytes: int | None = None, fail_exc: Exception | None = None):
        if isinstance(body, list):
            raw_bytes = b"\n".join(body) + b"\n"
        else:
            raw_bytes = body
        self.status_code = status_code
        self.closed = False
        self.raw = _BoundedRawStream(raw_bytes, fail_after_bytes=fail_after_bytes, fail_exc=fail_exc)

    def close(self):
        self.closed = True


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    def get(self, *args, **kwargs):
        self.calls += 1
        resp = self._responses.pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp


class _FakeBrowserBudget:
    def __init__(self, combined_used: int):
        self._combined_used = combined_used

    def status(self):
        return {'combined_incoming_bytes': self._combined_used}


class TestLiveObjectiveQuery(unittest.TestCase):
    def test_schema_verified_four_streams_excludes_tier3core(self):
        payload = _full_schema_payload()
        queries, info = build_stream_queries(payload)
        self.assertEqual(set(queries.keys()), {'players', 'clock', 'pawn', 'objectives'})
        self.assertTrue(info['objectives_stream_enabled'])
        self.assertNotIn('CNPC_Boss_Tier3Core', queries['objectives'])

    def test_missing_objective_column_fails_closed(self):
        payload = _full_schema_payload()
        for tbl in payload['tables']:
            if tbl['name'] == 'CNPC_BarrackBoss':
                tbl['columns'].remove('m_lifeState')
        self.assertIsNone(build_live_objective_query(payload))
        queries, info = build_stream_queries(payload)
        self.assertNotIn('objectives', queries)
        self.assertFalse(info['objectives_stream_enabled'])


class TestLiveObjectiveTracker(unittest.TestCase):
    def test_codex_counterexample_deleted_entity_cannot_be_revived_by_delayed_update(self):
        """Exact Codex Bug #1 reproduction: delete at 200 must reject delayed update at 150."""
        tracker = LiveObjectiveTracker()
        tracker.mark_connected()
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 100, 'entity_index': 1, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 200, 'entity_index': 1, 'delta_type': 'delete',
            'm_iTeamNum': 2, 'm_iHealth': 0, 'm_iMaxHealth': 5000, 'm_lifeState': 2, 'm_iLane': 1,
        }))
        # Delayed update at tick 150 must be REJECTED (not revive entity 1)
        self.assertFalse(tracker.apply_row({
            'kind': 't1', 'tick': 150, 'entity_index': 1, 'delta_type': 'update',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Bare update even AFTER delete tick (220) without a verified create must also be REJECTED
        self.assertFalse(tracker.apply_row({
            'kind': 't1', 'tick': 220, 'entity_index': 1, 'delta_type': 'update',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Delayed or same-tick create at 150 / 200 must also be REJECTED
        self.assertFalse(tracker.apply_row({
            'kind': 't1', 'tick': 200, 'entity_index': 1, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Create entity 2 at tick 250
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 250, 'entity_index': 2, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 4,
        }))

        snap = tracker.state_at_tick(250)
        self.assertEqual(snap['observed_standing']['team_a']['guardians'], 1)
        self.assertEqual(snap['rejected_stale_rows'], 3)

    def test_same_tick_ordering_reincarnation_and_cross_kind_reuse_after_delete(self):
        tracker = LiveObjectiveTracker()
        tracker.mark_connected()
        # Same-tick create -> update -> delete is allowed
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 300, 'entity_index': 5, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 300, 'entity_index': 5, 'delta_type': 'update',
            'm_iTeamNum': 2, 'm_iHealth': 4000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Same-tick create AFTER update is rejected
        self.assertFalse(tracker.apply_row({
            'kind': 't1', 'tick': 300, 'entity_index': 5, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 300, 'entity_index': 5, 'delta_type': 'delete',
            'm_iTeamNum': 2, 'm_iHealth': 0, 'm_iMaxHealth': 5000, 'm_lifeState': 2, 'm_iLane': 1,
        }))
        # Same-tick update AFTER delete is rejected
        self.assertFalse(tracker.apply_row({
            'kind': 't1', 'tick': 300, 'entity_index': 5, 'delta_type': 'update',
            'm_iTeamNum': 2, 'm_iHealth': 4000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Cross-kind reuse of entity_index 5 (as t2) is allowed immediately
        self.assertTrue(tracker.apply_row({
            'kind': 't2', 'tick': 300, 'entity_index': 5, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 9000, 'm_iMaxHealth': 9000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        # Verified new incarnation of ('t1', 5) strictly after delete tick (310 > 300) is allowed
        self.assertTrue(tracker.apply_row({
            'kind': 't1', 'tick': 310, 'entity_index': 5, 'delta_type': 'create',
            'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
        }))
        snap = tracker.state_at_tick(310)
        self.assertEqual(snap['observed_standing']['team_a']['guardians'], 1)
        self.assertEqual(snap['observed_standing']['team_a']['walkers'], 1)

    def test_idempotent_keyframe_create_and_entity_index_reuse(self):
        tracker = LiveObjectiveTracker()
        tracker.mark_connected()
        tracker.apply_row({'kind': 't1', 'tick': 1000, 'entity_index': 50, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1})
        tracker.apply_row({'kind': 't1', 'tick': 1000, 'entity_index': 51, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 4})
        tracker.apply_row({'kind': 't1', 'tick': 4840, 'entity_index': 50, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 4800, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1})
        tracker.apply_row({'kind': 't2', 'tick': 4840, 'entity_index': 50, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 9000, 'm_iMaxHealth': 9000, 'm_lifeState': 0, 'm_iLane': 1})

        snap = tracker.state_at_tick(5000)
        self.assertEqual(snap['availability'], 'observed_standing_only')
        self.assertTrue(snap['aligned'])
        self.assertTrue(snap['current_supported'])
        self.assertEqual(snap['alignment_status'], 'current_aligned')
        self.assertEqual(snap['observed_standing']['team_a']['guardians'], 2)
        self.assertEqual(snap['observed_standing']['team_a']['walkers'], 1)
        self.assertIsNone(snap['lost_counts'])
        self.assertFalse(snap['completeness_verified'])
        self.assertFalse(snap['shrines_available'])
        self.assertFalse(snap['patron_phase_available'])

    def test_tick_alignment_and_out_of_order_no_future_leak(self):
        tracker = LiveObjectiveTracker()
        tracker.mark_connected()
        tracker.apply_row({'kind': 'barrack', 'tick': 1000, 'entity_index': 70, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 4000, 'm_iMaxHealth': 4000, 'm_lifeState': 0, 'm_iLane': 1})
        tracker.apply_row({'kind': 'barrack', 'tick': 2000, 'entity_index': 70, 'delta_type': 'update',
                           'm_iTeamNum': 2, 'm_iHealth': 0, 'm_iMaxHealth': 4000, 'm_lifeState': 2, 'm_iLane': 1})
        tracker.apply_row({'kind': 'barrack', 'tick': 1500, 'entity_index': 70, 'delta_type': 'update',
                           'm_iTeamNum': 2, 'm_iHealth': 1200, 'm_iMaxHealth': 4000, 'm_lifeState': 0, 'm_iLane': 1})

        s1200 = tracker.state_at_tick(1200)
        self.assertEqual(s1200['aligned_tick'], 1000)
        self.assertTrue(s1200['aligned'])
        self.assertEqual(s1200['observed_standing']['team_a']['base_guardian_statues'], 1)
        self.assertFalse(s1200['base_defenses_weakened']['team_a'])

        s2100 = tracker.state_at_tick(2100)
        self.assertEqual(s2100['aligned_tick'], 2000)
        self.assertTrue(s2100['aligned'])
        self.assertEqual(s2100['observed_standing']['team_a']['base_guardian_statues'], 0)
        self.assertTrue(s2100['base_defenses_weakened']['team_a'])

    def test_codex_counterexample_large_tick_gap_quiet_and_paused_are_retained_not_current(self):
        """Exact Codex Bug #3 reproduction: huge tick lag, quiet stream, and pause suppress aligned/current."""
        tracker = LiveObjectiveTracker(tick_rate=64.0, max_current_lag_seconds=75.0, max_urgent_quiet_seconds=20.0)
        tracker.mark_connected()
        tracker.apply_row({'kind': 't1', 'tick': 100, 'entity_index': 1, 'delta_type': 'create',
                           'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1})

        # 1. Huge tick gap (tick 100 vs requested 1,000,000 -> lag 15,623.4s >> 75s)
        far = tracker.state_at_tick(1_000_000)
        self.assertFalse(far['aligned'])
        self.assertFalse(far['current_supported'])
        self.assertTrue(far['retained_observation'])
        self.assertEqual(far['alignment_status'], 'stale_retained')
        self.assertEqual(far['tick_lag'], 999_900)
        self.assertGreater(far['lag_seconds'], 15000.0)
        # Cached standing observation is still preserved for display with lag/timestamp
        self.assertEqual(far['observed_standing']['team_a']['guardians'], 1)

        # 2. Quiet/stalled connected stream (>20s silence -> quiet_retained, NOT current)
        tracker.last_received_mono = time.monotonic() - 35.0
        quiet_snap = tracker.state_at_tick(1200)
        self.assertTrue(quiet_snap['connected_quiet'])
        self.assertFalse(quiet_snap['aligned'])
        self.assertFalse(quiet_snap['current_supported'])
        self.assertTrue(quiet_snap['retained_observation'])
        self.assertEqual(quiet_snap['alignment_status'], 'quiet_retained')

        # 3. Paused match (even with fresh timestamps and zero lag -> paused_retained, NOT current)
        tracker.last_received_mono = time.monotonic()
        paused_snap = tracker.state_at_tick(100, paused=True)
        self.assertFalse(paused_snap['aligned'])
        self.assertFalse(paused_snap['current_supported'])
        self.assertTrue(paused_snap['retained_observation'])
        self.assertEqual(paused_snap['alignment_status'], 'paused_retained')

        # 4. Reconnect resets generation, tombstones, and enters bootstrapping
        tracker.reset_on_reconnect()
        self.assertEqual(tracker.stream_generation, 1)
        self.assertEqual(tracker.availability, 'bootstrapping')
        snap_after = tracker.state_at_tick(1200)
        self.assertEqual(snap_after['availability'], 'bootstrapping')
        self.assertFalse(snap_after['aligned'])
        self.assertFalse(snap_after['current_supported'])


class TestCombinedBudgetObjectiveStream(unittest.TestCase):
    def test_codex_counterexample_oversized_line_never_exceeds_10_byte_allowance(self):
        """Exact Codex Bug #2 reproduction: 10-byte cap + 64-byte line must consume <= 10 bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            one_64_byte_line = b'data: ' + (b'x' * 57) + b'\n'
            self.assertEqual(len(one_64_byte_line), 64)
            session = _FakeSession([_FakeStreamResponse(one_64_byte_line)])
            stream = CombinedBudgetObjectiveStream(
                live_v2_root=root,
                ledger=ledger,
                browser_budget=_FakeBrowserBudget(1_000_000),
                session=session,
                session_max_bytes=10,
                chunk_reservation_bytes=10,
            )
            stop = threading.Event()
            events = list(stream.stream('https://example.test/broadcast', 'SELECT 1', stop))
            self.assertIn('budget_stopped', [e['event'] for e in events])
            self.assertLessEqual(stream.used_bytes, 10)
            self.assertEqual(stream.used_bytes, 10)
            summary = ledger.summary()
            self.assertEqual(summary['active_reservation_count'], 0)
            self.assertEqual(summary['total_downloaded_bytes'], 10)

    def test_partial_lines_crlf_comments_and_in_place_chunk_renewal_without_reconnect(self):
        """Split CRLF + comment + event across 16-byte chunk renewals on ONE HTTP connection."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            row_json = json.dumps({
                'kind': 't1', 'tick': 100, 'entity_index': 1, 'delta_type': 'create',
                'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
            }).encode('utf-8')
            # Includes SSE comment frame + CRLF line endings
            body = b':heartbeat\r\nevent: message\r\ndata: ' + row_json + b'\r\n\r\n'
            exact_len = len(body)
            session = _FakeSession([_FakeStreamResponse(body)])
            stream = CombinedBudgetObjectiveStream(
                live_v2_root=root,
                ledger=ledger,
                browser_budget=_FakeBrowserBudget(1_000_000),
                session=session,
                session_max_bytes=exact_len,  # Exact boundary!
                chunk_reservation_bytes=17,   # Forces many in-place renewals and split CRLF!
                read_block_bytes=7,           # Forces partial-line reads across chunks!
            )
            stop = threading.Event()
            events = list(stream.stream('https://example.test/broadcast', 'SELECT 1', stop))
            msgs = [e for e in events if e['event'] == 'message']
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]['data']['entity_index'], 1)
            # Chunk renewal happened IN-PLACE with ONLY 1 HTTP connection opened!
            self.assertEqual(stream.http_connections_opened, 1)
            self.assertGreater(stream.chunk_renewals, 2)
            # Exact byte count charged (never exceeded exact_len)
            self.assertEqual(stream.used_bytes, exact_len)
            summary = ledger.summary()
            self.assertEqual(summary['active_reservation_count'], 0)
            self.assertEqual(summary['total_downloaded_bytes'], exact_len)

    def test_retry_transport_error_and_near_combined_cap_accounting(self):
        """Partial bytes before mid-stream drop + retry never exceed near-combined-20GB cap."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            ev1 = b'data: {"kind":"t1","tick":10,"entity_index":1,"delta_type":"create"}\n\n'
            ev2 = b'data: {"kind":"t1","tick":20,"entity_index":2,"delta_type":"create"}\n\n'
            # Attempt 1 delivers 30 bytes then raises urllib3 ProtocolError; Attempt 2 delivers ev2
            r1 = _FakeStreamResponse(ev1, fail_after_bytes=30, fail_exc=urllib3_exceptions.ProtocolError("Connection aborted"))
            r2 = _FakeStreamResponse(ev2)
            session = _FakeSession([r1, r2])
            # Combined 20 GB cap has ONLY 80 bytes remaining!
            remaining_combined = 80
            stream = CombinedBudgetObjectiveStream(
                live_v2_root=root,
                ledger=ledger,
                browser_budget=_FakeBrowserBudget(HARD_CAP_BYTES - remaining_combined),
                session=session,
                session_max_bytes=50_000,
                chunk_reservation_bytes=40,
                max_retries=2,
            )
            stop = threading.Event()
            events = list(stream.stream('https://example.test/broadcast', 'SELECT 1', stop))
            event_types = [e['event'] for e in events]
            self.assertIn('reconnecting', event_types)
            self.assertIn('budget_stopped', event_types)
            self.assertEqual(stream.http_connections_opened, 2)
            self.assertLessEqual(stream.used_bytes, remaining_combined)
            summary = ledger.summary()
            self.assertEqual(summary['active_reservation_count'], 0)
            self.assertEqual(summary['total_downloaded_bytes'], stream.used_bytes)
            self.assertLessEqual(summary['total_downloaded_bytes'], remaining_combined)

    def test_stops_immediately_when_combined_20gb_cap_reached(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            session = _FakeSession([])
            stream = CombinedBudgetObjectiveStream(
                live_v2_root=root,
                ledger=ledger,
                browser_budget=_FakeBrowserBudget(HARD_CAP_BYTES),
                session=session,
                session_max_bytes=50_000_000,
            )
            stop = threading.Event()
            events = list(stream.stream('https://example.test/broadcast', 'SELECT 1', stop))
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['event'], 'budget_stopped')
            self.assertIn('combined 20 GB', events[0]['data']['message'])
            self.assertEqual(session.calls, 0)

    def test_concurrent_streams_cannot_double_spend_combined_cap(self):
        """Two concurrent streams sharing the same real BrowserBudget/Ledger cannot overspend."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger = BudgetLedger(root / 'budget')
            shared_dir = root / 'shared'
            shared_dir.mkdir()
            bb = BrowserBudget(root=shared_dir, api_ledger=ledger.ledger_path, limit=HARD_CAP_BYTES)
            # Pre-charge browser budget so ONLY 150 bytes remain under combined 20 GB cap
            bb_state = {
                'schema': 1,
                'owner': 'test',
                'limit_bytes': HARD_CAP_BYTES,
                'attempts': [{'name': 'pre', 'url': 'https://data.deadlock-api.com/x', 'allowance_bytes': HARD_CAP_BYTES - 150, 'status': 'complete'}],
                'migration_extra_bytes': 0,
            }
            bb.file.parent.mkdir(parents=True, exist_ok=True)
            bb.file.write_text(json.dumps(bb_state), encoding='utf-8')

            payload = b'data: ' + (b'a' * 200) + b'\n\n'
            results = []
            stop = threading.Event()

            def run_one():
                s = CombinedBudgetObjectiveStream(
                    live_v2_root=root,
                    ledger=ledger,
                    browser_budget=bb,
                    session=_FakeSession([_FakeStreamResponse(payload)]),
                    session_max_bytes=500,
                    chunk_reservation_bytes=100,
                )
                list(s.stream('https://example.test/broadcast', 'SELECT 1', stop))
                results.append(s.used_bytes)

            t1 = threading.Thread(target=run_one)
            t2 = threading.Thread(target=run_one)
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)

            self.assertEqual(len(results), 2)
            self.assertLessEqual(sum(results), 150)
            self.assertLessEqual(bb.status()['combined_incoming_bytes'], HARD_CAP_BYTES)
            self.assertEqual(ledger.summary()['active_reservation_count'], 0)


class TestRunnerObjectiveIsolation(unittest.TestCase):
    def test_objective_reconnect_error_message_never_touches_player_state_or_freshness(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = MatchRunner(sessions=Path(tmp))
            runner._prepare(123456, 'live')
            runner.stream_status = {'players': 'receiving', 'clock': 'receiving', 'objectives': 'connected'}
            runner.status = 'live'
            runner.message = 'Receiving spectator broadcast data.'
            players = _make_12_players()
            runner.state.players = {p['slot']: dict(p) for p in players}
            runner.state.latest = {
                'tick': 6400,
                'observed_seconds': 100.0,
                'received_at_utc': '2026-11-20T00:00:00+00:00',
                'players': players,
            }
            runner.last_received['players'] = time.time() - 45.0  # stale!
            gen_before = runner.state.generation
            ts_before = runner.state.latest['received_at_utc']

            runner.process_event('objectives', {'event': 'connection', 'data': {'attempt': 1}})
            self.assertEqual(len(runner.state.players), 12)
            self.assertEqual(runner.state.generation, gen_before)
            self.assertEqual(runner.objective_tracker.stream_generation, 1)

            runner.process_event('objectives', {
                'event': 'message',
                'received_at_utc': '2026-11-20T01:00:00+00:00',
                'data': {
                    'kind': 't1', 'tick': 6400, 'entity_index': 50, 'delta_type': 'create',
                    'm_iTeamNum': 2, 'm_iHealth': 5000, 'm_iMaxHealth': 5000, 'm_lifeState': 0, 'm_iLane': 1,
                },
            })
            self.assertEqual(runner.state.latest['received_at_utc'], ts_before)
            snap = runner.snapshot()
            self.assertTrue(snap['stale'])
            self.assertEqual(snap['objectives']['observed_standing']['team_a']['guardians'], 1)

            for ev in (
                {'event': 'transport_error', 'data': {'message': 'drop'}},
                {'event': 'error', 'data': {'status': 500, 'message': 'boom'}},
                {'event': 'budget_stopped', 'data': {'message': 'cap hit'}},
                {'event': 'end', 'data': {}},
            ):
                runner.process_event('objectives', ev)
                self.assertEqual(runner.status, 'live')
                self.assertEqual(len(runner.state.players), 12)
                self.assertEqual(runner.state.generation, gen_before)

    def test_recorded_playback_keeps_objectives_unavailable_and_predictions_intact(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner = MatchRunner(sessions=Path(tmp))
            runner.start_recorded(delay=0)
            deadline = time.time() + 10.0
            while time.time() < deadline:
                snap = runner.snapshot()
                if snap['status'] == 'ended' or (snap['checkpoints'] and snap['active_checkpoint']):
                    break
                time.sleep(0.05)
            snap = runner.snapshot()
            runner.stop()
            for t in runner.threads:
                t.join(timeout=3.0)
            self.assertEqual(snap['mode'], 'recorded')
            self.assertIsNotNone(snap['objectives'])
            self.assertEqual(snap['objectives']['availability'], 'unavailable')
            self.assertIsNone(snap['objectives']['lost_counts'])
            self.assertFalse(snap['objectives']['shrines_available'])
            self.assertFalse(snap['objectives']['patron_phase_available'])
            self.assertIsNotNone(snap['active_checkpoint'])


class TestObjectiveCoachingSeparation(unittest.TestCase):
    def _weakened_objectives(self, **overrides):
        base = {
            'availability': 'observed_standing_only',
            'aligned': True,
            'current_supported': True,
            'retained_observation': False,
            'alignment_status': 'current_aligned',
            'alignment_reason': None,
            'aligned_tick': 6400,
            'requested_tick': 6400,
            'tick_lag': 0,
            'lag_seconds': 0.0,
            'last_received_at_utc': '2026-11-20T09:00:00+00:00',
            'base_defenses_weakened': {'team_a': True, 'team_b': False},
            'shrines_available': False,
            'patron_phase_available': False,
        }
        base.update(overrides)
        return base

    def test_structural_and_urgent_when_all_12_verified_ally_45s_dead_enemy_alive(self):
        players = _make_12_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[52.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            team_b_alive=[True, True, False, False, False, False],
        )
        snap = {'tick': 6400, 'observed_seconds': 1200.0, 'paused': False, 'players': players}
        res = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(),
        )
        alerts = res['objective_alerts']
        self.assertIsNotNone(alerts['structural_warning'])
        self.assertFalse(alerts['structural_warning']['is_retained'])
        self.assertEqual(alerts['structural_warning']['title'], 'Base defenses weakened')
        self.assertIsNotNone(alerts['urgent_defense'])
        self.assertEqual(alerts['urgent_defense']['enemy_alive_count'], 2)

    def test_urgent_suppressed_on_large_lag_quiet_paused_and_mismatched_tick(self):
        players = _make_12_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[60.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            team_b_alive=[True, True, True, True, True, True],
        )
        snap = {'tick': 7000, 'observed_seconds': 1200.0, 'paused': False, 'players': players}

        # 1. Mismatched coaching/player tick (snapshot tick 7000 vs objectives requested_tick 6400)
        res_mismatch = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(requested_tick=6400),
        )
        self.assertIsNone(res_mismatch['objective_alerts']['urgent_defense'])
        self.assertEqual(res_mismatch['objective_alerts']['alignment_status'], 'tick_mismatch_retained')
        self.assertTrue(res_mismatch['objective_alerts']['structural_warning']['is_retained'])

        # 2. Stale/lagging objective observation (e.g. lag 200s > 75s)
        res_lag = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(
                requested_tick=7000, aligned=False, current_supported=False,
                retained_observation=True, alignment_status='stale_retained',
                lag_seconds=200.0, alignment_reason='Objective observation lags by 200.0s.',
            ),
        )
        self.assertIsNone(res_lag['objective_alerts']['urgent_defense'])
        self.assertTrue(res_lag['objective_alerts']['structural_warning']['is_retained'])
        self.assertIn('200.0s', res_lag['objective_alerts']['urgent_suppressed_reason'])

        # 3. Quiet/stalled objective stream
        res_quiet = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(
                requested_tick=7000, aligned=False, current_supported=False,
                retained_observation=True, alignment_status='quiet_retained',
                alignment_reason='Objective stream has been quiet for 35.0s.',
            ),
        )
        self.assertIsNone(res_quiet['objective_alerts']['urgent_defense'])
        self.assertTrue(res_quiet['objective_alerts']['structural_warning']['is_retained'])

        # 4. Paused match
        paused_snap = {'tick': 6400, 'observed_seconds': 1200.0, 'paused': True, 'players': players}
        res_paused = build_coaching_advice(
            paused_snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(
                aligned=False, current_supported=False, retained_observation=True,
                alignment_status='paused_retained', alignment_reason='Match is paused.',
            ),
        )
        self.assertIsNone(res_paused['objective_alerts']['urgent_defense'])
        self.assertTrue(res_paused['objective_alerts']['structural_warning']['is_retained'])

    def test_urgent_suppressed_when_all_enemies_dead_but_structural_remains(self):
        players = _make_12_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[60.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            team_b_alive=[False] * 6,
        )
        snap = {'tick': 6400, 'observed_seconds': 1200.0, 'paused': False, 'players': players}
        res = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(),
        )
        alerts = res['objective_alerts']
        self.assertIsNotNone(alerts['structural_warning'])
        self.assertIsNone(alerts['urgent_defense'])
        self.assertIn('no', alerts['urgent_suppressed_reason'].lower())

    def test_urgent_suppressed_when_enemy_availability_unknown(self):
        players = _make_12_players(
            team_a_alive=[False, True, True, True, True, True],
            team_a_respawn=[60.0, 0.0, 0.0, 0.0, 0.0, 0.0],
            team_b_alive=[None, True, True, True, True, True],
        )
        snap = {'tick': 6400, 'observed_seconds': 1200.0, 'paused': False, 'players': players}
        res = build_coaching_advice(
            snap, focus_side='team_a', mode='live', status='live', stale=False,
            objectives=self._weakened_objectives(),
        )
        alerts = res['objective_alerts']
        self.assertIsNotNone(alerts['structural_warning'])
        self.assertIsNone(alerts['urgent_defense'])
        self.assertIn('all 12 players', alerts['urgent_suppressed_reason'])


class TestLiveObjectivesWebContract(unittest.TestCase):
    def test_html_and_js_team_card_ids_match_and_fixtures_build_cleanly(self):
        project_root = Path(__file__).resolve().parents[1]
        html = (project_root / 'web' / 'index.html').read_text(encoding='utf-8')
        js = (project_root / 'web' / 'app.js').read_text(encoding='utf-8')
        for slug in ('team-a', 'team-b'):
            for suffix in ('title', 'badge', 'metrics'):
                self.assertIn(f'id="live-objectives-{slug}-{suffix}"', html)
        self.assertIn('side.replace("_", "-")', js)

        from scripts.preview_ui_fixtures import _load_catalog, build_fixture_state
        cat = _load_catalog()
        active = build_fixture_state('active', cat)
        retained = build_fixture_state('retained', cat)
        urgent = build_fixture_state('urgent', cat)
        self.assertEqual(active['objectives']['alignment_status'], 'current_aligned')
        self.assertIsNone(active['coaching']['objective_alerts']['structural_warning'])
        self.assertIsNone(active['coaching']['objective_alerts']['urgent_defense'])
        self.assertEqual(retained['objectives']['alignment_status'], 'stale_retained')
        self.assertTrue(retained['coaching']['objective_alerts']['structural_warning']['is_retained'])
        self.assertIsNone(retained['coaching']['objective_alerts']['urgent_defense'])
        self.assertEqual(urgent['objectives']['alignment_status'], 'current_aligned')
        self.assertIsNotNone(urgent['coaching']['objective_alerts']['structural_warning'])
        self.assertIsNotNone(urgent['coaching']['objective_alerts']['urgent_defense'])
        self.assertIn('remains on 45s+ respawn', urgent['coaching']['objective_alerts']['urgent_defense']['message'])


if __name__ == '__main__':
    unittest.main()
