"""Run, record, replay, and score live matches for the local dashboard."""
import copy
import hashlib
import json
import threading
import time
import uuid
from itertools import groupby
from pathlib import Path

from .api import ApiError, DeadlockApi, PROJECT, QUERIES, build_stream_queries, utc_now
from .coaching import (
    ComebackModel,
    TREND_LOOKBACK_SECONDS,
    TREND_MAX_TOLERANCE_SECONDS,
    build_coaching_advice,
    sanitize_role_assignments,
)
from .core_items import (
    ItemCatalog,
    MAX_SLOTS_PER_UPDATE,
    sanitize_core_item_targets,
)
from .objectives_live import CombinedBudgetObjectiveStream, LiveObjectiveTracker
from .objective_events import ObjectiveEventTracker
from .map_poi import MapPoiTracker, POI_KINDS
from .tower_health import TowerCueEngine
from .tower_reconstruction import TowerReconstructionAdapter
from .demo_comparison import FrozenDemoComparison
from .research import ResearchModels
from .playback import PlaybackGate
from .match_results import MatchResultClient, WinnerChecks, recorded_result
from .recorded_library import RecordedMatchLibrary
from .state import CAPTURE_SECONDS, CUTOFFS, MatchState, feature_row, validate_players
from .teams import localize_comeback, localize_prediction, team_display_map
from .v2.decoding import TIME_ORIGIN_MATCH_RELATIVE, TIME_ORIGIN_SERVER_ABSOLUTE
from .v2.live_runtime import LiveRuntime, merge_aligned_v2_telemetry
from .main_model import MainModelRuntime
from .main_live_projection import LiveMetadataProjection

APP_ID = 'ict336-deadlock-coaching-dashboard'
APP_NAME = 'ICT 336 Deadlock Coaching Dashboard'


class ConflictError(ValueError):
    """Raised when a coaching update targets a stale match, mode, or hero identity."""


class MatchRunner:
    def __init__(self, models=None, api=None, sessions=None, comeback_model=None,
                 item_catalog=None, live_runtime=None, objective_stream_factory=None,
                 boss_event_stream_factory=None, enable_boss_events=True, result_client_factory=None):
        self.models = models or ResearchModels()
        self.comeback_model = comeback_model or ComebackModel()
        self.item_catalog = item_catalog or ItemCatalog()
        self.live_runtime = live_runtime or LiveRuntime()
        self.main_runtime = MainModelRuntime()
        self.main_live_projection = LiveMetadataProjection()
        self.main_feature_row = None
        self.main_score_history = []
        self.api = api or DeadlockApi()
        self.objective_stream_factory = objective_stream_factory
        self.boss_event_stream_factory = boss_event_stream_factory
        self.enable_boss_events = bool(enable_boss_events)
        self.demo_comparison = FrozenDemoComparison()
        self.sessions = Path(sessions or PROJECT / 'sessions')
        self.lock = threading.RLock()
        self.playback_gate = PlaybackGate(self.lock)
        self.playback_state = None
        self.session_id = None
        self.winner_checks = WinnerChecks()
        self.match_result = {'status': 'pending'}
        self._recorded_result = None
        self.result_client_factory = result_client_factory
        self.result_client = None
        self.result_cancel = threading.Event()
        self.result_busy = False
        self.result_next_check = 0
        self.recorded_library = RecordedMatchLibrary()
        self.stop_event = threading.Event()
        self.threads = []
        self.state = None
        self.v2_tracker = None
        self.objective_tracker = LiveObjectiveTracker()
        self.objective_event_tracker = ObjectiveEventTracker()
        self.tower_cue_engine = TowerCueEngine()
        self.tower_reconstructor = TowerReconstructionAdapter()
        self.poi_tracker = MapPoiTracker()
        self.status = 'idle'
        self.mode = None
        self.message = 'Enter the match ID shown in the game to connect.'
        self.predictions = {}
        self.comeback_12m = None
        self.preview = None
        self.live_prediction = None
        self.v2_score_history = []
        self._v2_last_eval_key = None
        self.live_stream_queries = dict(QUERIES)
        self.live_schema_info = None
        self.errors = []
        self.last_received = {}
        self.score_history = []
        self.soul_history = []
        self.saved_checkpoints = set()
        self.session_folder = None
        self.preview_enabled = False
        self.focus_side = 'auto'
        self.role_scope = None
        self.scoped_roles = {}
        self.scoped_core_items = {}
        self.known_roster_identities = {}
        self.role_revision = 0
        catalog_path = PROJECT / 'models' / 'heroes.json'
        self.catalog = json.loads(catalog_path.read_bytes()) if catalog_path.exists() else {}
        self.stream_status = {}
        self.resumed_checkpoints = []

    @property
    def role_overrides(self):
        return {slot: list(tags) for (slot, _team, _hero), tags in self.scoped_roles.items()}

    @property
    def core_item_targets(self):
        return {slot: [dict(item) for item in items] for (slot, _team, _hero), items in self.scoped_core_items.items()}

    def stop(self):
        self.stop_event.set()
        with self.lock:
            self.result_cancel.set()
            self.playback_gate.wake()
            if self.playback_state in ('running', 'paused'):
                self.playback_state = 'stopped'
            if self.status not in ('idle', 'ended'):
                self.status = 'stopped'
                self.message = 'Collection stopped. Saved checkpoints remain available.'

    def _prepare(self, match_id, mode, time_origin=None):
        self.stop()
        with self.lock:
            self.stop_event = threading.Event()
            self.session_id = uuid.uuid4().hex
            self.playback_gate = PlaybackGate(self.lock)
            self.playback_state = 'running' if mode == 'recorded' else None
            self.winner_checks = WinnerChecks()
            self.match_result = {'status': 'pending'}
            self._recorded_result = None
            self.result_cancel = threading.Event()
            self.result_client = None
            self.result_busy = False
            self.result_next_check = 0
            self.live_runtime.reload_on_connect()
            self.state = MatchState(match_id)
            resolved_origin = time_origin or (
                TIME_ORIGIN_MATCH_RELATIVE if mode == 'recorded' else TIME_ORIGIN_SERVER_ABSOLUTE
            )
            self.v2_tracker = self.live_runtime.create_tracker(match_id, time_origin=resolved_origin)
            self.objective_tracker = LiveObjectiveTracker()
            self.objective_event_tracker = ObjectiveEventTracker()
            self.tower_cue_engine = TowerCueEngine()
            self.tower_reconstructor = TowerReconstructionAdapter()
            self.poi_tracker = MapPoiTracker()
            if mode == 'recorded':
                self.objective_tracker.mark_unavailable(
                    'Recorded research playback does not include live objective SSE rows.'
                )
                self.objective_event_tracker.mark_inconclusive(
                    'Recorded research playback does not include live BossKilledEvent rows.',
                    status='unsupported',
                )
                self.poi_tracker.mark_unavailable(
                    'Recorded research playback does not include live POI entity streams.'
                )
            self.mode = mode
            self.status = 'connecting'
            self.message = 'Resolving the broadcast and waiting for complete player data.'
            self.predictions, self.errors, self.last_received = {}, [], {}
            self.comeback_12m = None
            self.preview, self.score_history, self.soul_history = None, [], []
            self.live_prediction = None
            self.main_feature_row = None
            self.main_live_projection = LiveMetadataProjection()
            self.main_score_history = []
            self.v2_score_history = []
            self._v2_last_eval_key = None
            self.live_stream_queries = dict(QUERIES)
            self.live_schema_info = None
            self.stream_status = {'players': 'waiting', 'clock': 'waiting'}
            self.saved_checkpoints = set()
            self.resumed_checkpoints = []
            new_scope = (match_id, mode)
            if self.role_scope != new_scope:
                self.role_scope = new_scope
                self.scoped_roles = {}
                self.scoped_core_items = {}
                self.known_roster_identities = {}
                self.role_revision += 1
            stamp = utc_now().replace(':', '').replace('.', '')
            self.session_folder = self.sessions / f'{match_id}-{mode}-{stamp}'
            self.session_folder.mkdir(parents=True, exist_ok=True)
            self._save('session.json', {'session_id': self.session_id, 'match_id': match_id, 'mode': mode, 'started_at_utc': utc_now(),
                                        'research_hashes': self.models.manifest['source_hashes'], 'queries': QUERIES})
            return self.stop_event

    def _reconcile_role_identities(self, players):
        """Drop any role or core-item configs whose (slot, team, hero_id) identity no longer matches."""
        if not players:
            return
        current = {p['slot']: (p['team'], p['hero_id']) for p in players}
        changed = False
        for mapping in (self.scoped_roles, self.scoped_core_items):
            for key in list(mapping):
                slot, team, hero_id = key
                if current.get(slot) != (team, hero_id):
                    mapping.pop(key, None)
                    changed = True
        if self.known_roster_identities:
            for slot, identity in self.known_roster_identities.items():
                if current.get(slot) != identity:
                    changed = True
                    break
        if changed:
            self.role_revision += 1
        self.known_roster_identities = current

    def _active_scoped_for_players(self, players, mapping):
        if not players:
            return {}
        self._reconcile_role_identities(players)
        active = {}
        for player in players:
            key = (player['slot'], player['team'], player['hero_id'])
            if key in mapping:
                value = mapping[key]
                active[player['slot']] = [dict(item) if isinstance(item, dict) else item for item in value]
        return active

    def _active_roles_for_players(self, players):
        return self._active_scoped_for_players(players, self.scoped_roles)

    def _active_core_items_for_players(self, players):
        return self._active_scoped_for_players(players, self.scoped_core_items)

    def _save(self, name, data):
        if not self.session_folder:
            return
        path = self.session_folder / name
        temporary = path.with_suffix(path.suffix + '.tmp')
        temporary.write_text(json.dumps(data, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        for attempt in range(5):
            try:
                temporary.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.02 * (2 ** attempt))

    def _resolve_coached_side(self, players=None):
        if self.focus_side in ('team_a', 'team_b'):
            return self.focus_side
        roster = players or (self.state.latest.get('players') if self.state and self.state.latest else None)
        if not roster:
            return 'team_a'
        souls_a = sum(p['souls'] for p in roster if p['team'] == 2)
        souls_b = sum(p['souls'] for p in roster if p['team'] == 3)
        return 'team_a' if souls_a <= souls_b else 'team_b'

    def _is_v2_stale(self, stale_age=False):
        if stale_age:
            return True
        if self.mode == 'live' and self.status in ('error', 'rate_limited', 'stopped', 'reconnecting', 'ended'):
            return True
        return False

    def _score_v2(self, *, stale_age=False, force=False):
        if self.v2_tracker is None:
            return
        pending = self.v2_tracker.reconstructor._pending_tick
        if pending is not None and self.state and self.state.latest and pending <= self.state.latest['tick']:
            self.v2_tracker.commit_pending()
        latest_sample = (
            self.v2_tracker.samples[-1]
            if self.v2_tracker.samples
            else self.v2_tracker.latest_snapshot
        )
        players = latest_sample.get('players') if latest_sample else (
            self.state.latest.get('players') if self.state and self.state.latest else None
        )
        coached_side = self._resolve_coached_side(players)
        is_stale = self._is_v2_stale(stale_age=stale_age)
        age = time.time() - self.last_received['players'] if 'players' in self.last_received else None
        eval_key = (
            latest_sample.get('observed_seconds') if latest_sample else None,
            latest_sample.get('sample_trigger') if latest_sample else None,
            coached_side,
            is_stale,
        )
        observed = max((value for value in (
            latest_sample.get('observed_seconds') if latest_sample else None,
            self.state.latest.get('observed_seconds') if self.state and self.state.latest else None,
        ) if value is not None), default=None)
        if not force and self.live_prediction is not None and eval_key == self._v2_last_eval_key:
            self._capture_winner_call(self.live_prediction, observed)
            return
        self._v2_last_eval_key = eval_key
        prediction = self.live_runtime.predict(
            sample=latest_sample,
            coached_team=coached_side,
            is_stale=is_stale,
            mode=self.mode,
            received_age_seconds=age,
            schema_info=self.live_schema_info,
            stream_status=self.stream_status,
        )
        self.live_prediction = prediction
        self._capture_winner_call(prediction, observed)
        if prediction.get('available') and prediction.get('observed_seconds') is not None:
            obs = prediction['observed_seconds']
            if not self.v2_score_history or self.v2_score_history[-1]['seconds'] != obs:
                self.v2_score_history.append({
                    'seconds': obs,
                    'prob_team_a': prediction['prob_team_a'],
                    'prob_team_b': prediction['prob_team_b'],
                    'coached_team': prediction['coached_team'],
                    'prob_coached_team': prediction['prob_coached_team'],
                    'mode': self.mode,
                    'model_version': prediction.get('model_version'),
                })
                self.v2_score_history = self.v2_score_history[-720:]
                self._save('live-v2-history.json', {
                    'match_id': self.state.match_id if self.state else None,
                    'mode': self.mode,
                    'history': self.v2_score_history,
                })
        if self.session_folder and (latest_sample is not None or self.mode is not None):
            self._save('live-v2-prediction.json', {
                'match_id': self.state.match_id if self.state else None,
                'mode': self.mode,
                'prediction': prediction,
            })

    def _capture_winner_call(self, prediction, observed):
        old_calls = dict(self.winner_checks.continuous)
        self.winner_checks.observe(prediction, observed)
        if self.winner_checks.continuous != old_calls:
            self._save('winner-calls.json', self.winner_checks.continuous)

    def start_live(self, match_id, broadcast_url=None):
        stop = self._prepare(match_id, 'live', time_origin=TIME_ORIGIN_SERVER_ABSOLUTE)
        with self.lock:
            if stop is not self.stop_event or stop.is_set():
                return
            self._restore_checkpoints(match_id)
            self._score()

        def connect():
            attempts = 0
            while not stop.is_set():
                try:
                    url = self.api.resolve(match_id, broadcast_url)
                    if stop.is_set():
                        return
                    rate, sync = self.api.tick_rate(url, stop)
                    fetch_schema = getattr(self.api, 'fetch_demo_schema', None)
                    schema_payload = fetch_schema(match_id=match_id, broadcast_url=url) if callable(fetch_schema) else None
                    if stop.is_set():
                        return
                    queries, schema_info = build_stream_queries(
                        schema_payload,
                        enable_boss_events=self.enable_boss_events,
                    )
                    with self.lock:
                        if stop is not self.stop_event or stop.is_set():
                            return
                        self.state.tick_rate = rate
                        if self.v2_tracker:
                            self.v2_tracker.set_tick_rate(rate)
                        if self.objective_tracker:
                            self.objective_tracker.set_tick_rate(rate)
                        if self.poi_tracker:
                            self.poi_tracker.configure_schema_support(schema_info.get('poi_tables_enabled'))
                        if self.objective_event_tracker:
                            self.objective_event_tracker.configure_schema(schema_info.get('boss_events_schema'))
                            if (
                                not schema_info.get('boss_events_stream_enabled')
                                and (schema_info.get('boss_events_schema') or {}).get('supported')
                            ):
                                self.objective_event_tracker.mark_inconclusive(
                                    schema_info.get('boss_events_skipped_reason')
                                    or 'Objective kill-event stream disabled by configuration.',
                                    status='disabled',
                                )
                        self.live_stream_queries = queries
                        self.live_schema_info = schema_info
                        self.stream_status = {kind: 'waiting' for kind in queries}
                        self._save('broadcast.json', {
                            'broadcast_url': url,
                            'sync': sync,
                            'schema_info': schema_info,
                            'received_at_utc': utc_now(),
                        })
                        self.status = 'buffering'
                        self.message = 'Broadcast found. Waiting for all 12 players and the match clock.'
                    for kind, sql_query in queries.items():
                        thread = threading.Thread(
                            target=self._consume,
                            args=(kind, url, stop, sql_query),
                            daemon=True,
                        )
                        self.threads.append(thread)
                        thread.start()
                    return
                except ApiError as error:
                    self._error(error, stop)
                    if error.status == 429 and error.retry_at:
                        with self.lock:
                            self.message = 'Match queued. Waiting for the provider quota or an already published broadcast URL.'
                        # resolve() only reads the public broadcast registry while the quota is
                        # cooling down. No repeated spectate calls are sent before retry_at.
                        if stop.wait(min(60, max(1, error.retry_at - time.time()))):
                            return
                        continue
                    attempts += 1
                    if error.status in (500, 502, 503, 504) and attempts < 3:
                        if stop.wait(60):
                            return
                        continue
                    return
                except (ValueError, OSError) as error:
                    self._error(error, stop)
                    return
                except Exception as error:
                    self._error(RuntimeError(f'Could not connect: {error}'), stop)
                    return

        thread = threading.Thread(target=connect, daemon=True)
        with self.lock:
            if stop is not self.stop_event or stop.is_set():
                return
            self.threads = [thread]
            thread.start()
            if self.result_client_factory is not None or isinstance(self.api, DeadlockApi):
                self._start_result_poll()

    def playback_control(self, session_id, action):
        with self.lock:
            if not session_id or session_id != self.session_id:
                raise ConflictError('This playback session has changed. Refresh the dashboard.')
            if self.mode != 'recorded' or self.playback_state not in ('running', 'paused'):
                raise ValueError('Only an active recorded replay can be paused or resumed.')
            if action not in ('pause', 'resume'):
                raise ValueError('Choose pause or resume.')
            self.playback_gate.set_paused(action == 'pause')
            self.playback_state = 'paused' if action == 'pause' else 'running'
            self.message = ('Recorded playback paused. Resume to continue.' if action == 'pause'
                            else 'Playing recorded observations (not a live broadcast).')

    def _start_result_poll(self):
        session_id, cancel = self.session_id, self.result_cancel

        def poll():
            deadline = time.monotonic() + 7200
            while not cancel.is_set() and time.monotonic() < deadline:
                try:
                    self.check_result(session_id, automatic=True)
                except (ValueError, OSError):
                    pass
                with self.lock:
                    if self.session_id != session_id or self.match_result.get('status') == 'verified':
                        return
                    delay = max(60, self.result_next_check - time.time())
                if cancel.wait(delay):
                    return
        thread = threading.Thread(target=poll, daemon=True)
        self.threads.append(thread)
        thread.start()

    def check_result(self, session_id, automatic=False):
        with self.lock:
            if not session_id or session_id != self.session_id:
                raise ConflictError('This match session has changed. Refresh the dashboard.')
            if self.mode != 'live':
                raise ValueError('Recorded results are revealed only after playback finishes.')
            if self.match_result.get('status') == 'verified':
                return
            if self.result_busy:
                raise ValueError('A result check is already in progress.')
            if time.time() < self.result_next_check:
                raise ValueError('Please wait until the next permitted result check.')
            if self.result_client is None:
                self.result_client = (self.result_client_factory() if self.result_client_factory
                                      else MatchResultClient(api_key=self.api.key))
            client = self.result_client
            match_id = self.state.match_id
            cancel = self.result_cancel
            self.result_busy = True
            self.result_next_check = time.time() + 60
        try:
            result = client.lookup(match_id)
            with self.lock:
                if session_id != self.session_id or (automatic and cancel.is_set()):
                    return
                if result and result.get('status') == 'verified':
                    self.match_result = result
                    self.winner_checks.finish()
                    self.stop_event.set()
                    self.result_cancel.set()
                    self.status = 'ended'
                    self.message = 'Final match winner verified. Previously captured predictions are preserved.'
                    self._save_winner_evaluation()
                else:
                    self.match_result = {'status': 'pending', 'message': 'Awaiting a verified final match result.'}
        except Exception:
            with self.lock:
                if session_id == self.session_id and not (automatic and cancel.is_set()):
                    self.match_result = {'status': 'pending', 'message': 'Result lookup unavailable; no winner verified.'}
            raise ValueError('Result lookup unavailable; no winner verified.') from None
        finally:
            with self.lock:
                if session_id == self.session_id:
                    self.result_busy = False
                    self.result_next_check = max(self.result_next_check, getattr(client, 'retry_at', 0))

    def _save_winner_evaluation(self):
        observed = self.state.latest.get('observed_seconds') if self.state and self.state.latest else None
        self._save('winner-evaluation.json', {
            'session_id': self.session_id, 'match_id': self.state.match_id,
            'result': self.match_result,
            'checks': self.winner_checks.rows(self.predictions, self.match_result, observed, terminal=True),
        })

    def _restore_checkpoints(self, match_id):
        """Resume only captured same-match live frames from the same research bundle."""
        for folder in sorted(self.sessions.glob(f'{match_id}-live-*'), reverse=True):
            if folder == self.session_folder:
                continue
            try:
                metadata = json.loads((folder / 'session.json').read_bytes())
                if metadata.get('mode') != 'live' or metadata.get('match_id') != match_id:
                    continue
                if metadata.get('research_hashes') != self.models.manifest['source_hashes']:
                    continue
            except (OSError, ValueError):
                continue
            for target in CAPTURE_SECONDS:
                if target in self.state.checkpoints:
                    continue
                path = folder / f'snapshot-{target}.json'
                try:
                    frame = json.loads(path.read_bytes())
                    lag = target - frame['observed_seconds']
                    if frame['match_id'] != match_id or frame.get('cutoff_seconds') != target:
                        continue
                    if lag < 0 or lag > self.state.max_checkpoint_lag:
                        continue
                    validate_players(frame['players'])
                    self.state.checkpoints[target] = frame
                    self.resumed_checkpoints.append({'cutoff_seconds': target, 'source': str(path)})
                except (OSError, ValueError, KeyError, TypeError):
                    continue
        if self.resumed_checkpoints:
            self._save('resumed-checkpoints.json', self.resumed_checkpoints)

    def _error(self, error, stop):
        with self.lock:
            if stop is not self.stop_event or stop.is_set():
                return
            self.status = 'rate_limited' if getattr(error, 'status', None) == 429 else 'error'
            self.message = str(error)
            self.errors.append({'at': utc_now(), 'message': str(error), 'retry_at': getattr(error, 'retry_at', None)})
            self._save('errors.json', self.errors)

    def _consume(self, kind, url, stop, query=None):
        folder = self.session_folder
        try:
            with (folder / f'{kind}.jsonl').open('a', encoding='utf-8', buffering=1) as handle:
                if kind in ('objectives', 'boss_events'):
                    if kind == 'objectives' and self.objective_stream_factory is not None:
                        records = self.objective_stream_factory(url, query, stop)
                    elif kind == 'boss_events' and self.boss_event_stream_factory is not None:
                        records = self.boss_event_stream_factory(url, query, stop)
                    elif isinstance(self.api, DeadlockApi) and self.mode == 'live':
                        if kind == 'boss_events':
                            budget_stream = CombinedBudgetObjectiveStream(
                                api_key=self.api.key,
                                session_max_bytes=5_000_000,
                                chunk_reservation_bytes=1_000_000,
                                read_timeout_seconds=120.0,
                            )
                        else:
                            budget_stream = CombinedBudgetObjectiveStream(api_key=self.api.key)
                        records = budget_stream.stream(url, query, stop)
                    else:
                        stream_fn = self.api.stream
                        records = stream_fn(kind, url, stop, query=query) if query is not None else stream_fn(kind, url, stop)
                else:
                    stream_fn = self.api.stream
                    records = stream_fn(kind, url, stop, query=query) if query is not None else stream_fn(kind, url, stop)
                for record in records:
                    if stop.is_set():
                        return
                    record['received_at_utc'] = utc_now()
                    handle.write(json.dumps(record) + '\n')
                    with self.lock:
                        if stop is not self.stop_event or stop.is_set():
                            return
                        self.process_event(kind, record)
        except Exception as error:
            with self.lock:
                if stop is not self.stop_event or stop.is_set():
                    return
                if kind == 'boss_events':
                    self.stream_status['boss_events'] = 'error'
                    if self.objective_event_tracker is not None:
                        self.objective_event_tracker.mark_inconclusive(f'Objective kill-event stream error: {error}', status='error')
                    self.errors.append({'at': utc_now(), 'message': f'boss_events stream: {error}', 'retry_at': None})
                    self._save('errors.json', self.errors)
                    return
                if kind == 'objectives':
                    self.stream_status['objectives'] = 'error'
                    if self.objective_tracker is not None:
                        self.objective_tracker.mark_unavailable(f'Objective stream error: {error}')
                    if self.poi_tracker is not None:
                        self.poi_tracker.mark_unavailable(f'POI stream error: {error}')
                    self.errors.append({'at': utc_now(), 'message': f'objectives stream: {error}', 'retry_at': None})
                    self._save('errors.json', self.errors)
                    return
                if kind == 'pawn' and self.stream_status.get('players') in ('connected', 'receiving'):
                    self.stream_status['pawn'] = 'error'
                    self.errors.append({'at': utc_now(), 'message': f'pawn stream: {error}', 'retry_at': None})
                    self._save('errors.json', self.errors)
                    return
            self._error(RuntimeError(f'{kind} stream: {error}'), stop)

    def _process_objective_event(self, record):
        """Strictly isolated handler for the live objectives SSE stream.

        NEVER mutates self.state, self.v2_tracker, self.state.latest['received_at_utc'],
        global self.status/self.message, or calls self._score().
        """
        event, data = record['event'], record.get('data', {})
        if not isinstance(data, dict):
            data = {}
        tracker = self.objective_tracker
        if tracker is not None:
            used_bytes = record.get('used_bytes', data.get('used_bytes'))
            limit_bytes = data.get('session_limit_bytes')
            if isinstance(used_bytes, int) or isinstance(limit_bytes, int):
                tracker.update_budget(used_bytes=used_bytes, limit_bytes=limit_bytes)

        if event == 'connection':
            self.stream_status['objectives'] = 'connected'
            if tracker is not None:
                if data.get('attempt', 0) > 0:
                    tracker.reset_on_reconnect()
                tracker.mark_connected()
            if data.get('attempt', 0) > 0:
                if self.tower_reconstructor is not None:
                    self.tower_reconstructor.reset_on_reconnect()
                if self.poi_tracker is not None:
                    self.poi_tracker.reset_on_reconnect()
            if self.poi_tracker is not None:
                self.poi_tracker.mark_connected()
            return
        if event == 'message':
            self.stream_status['objectives'] = 'receiving'
            row_kind = str(data.get('kind') or '')
            obs_s = None
            raw_tick = data.get('tick')
            if self.state is not None and isinstance(raw_tick, int) and not isinstance(raw_tick, bool):
                obs_s = self.state._elapsed(raw_tick)
            received_utc = record.get('received_at_utc', utc_now())
            if row_kind in POI_KINDS:
                if self.poi_tracker is not None:
                    self.poi_tracker.apply_row(data, observed_seconds=obs_s, received_at_utc=received_utc)
            else:
                if tracker is not None:
                    tracker.apply_row(data, received_at_utc=received_utc, observed_seconds=obs_s)
                if self.tower_reconstructor is not None:
                    self.tower_reconstructor.apply_row(data, observed_seconds=obs_s)
                if self.poi_tracker is not None and isinstance(raw_tick, int) and not isinstance(raw_tick, bool):
                    self.poi_tracker.record_progress_tick(
                        raw_tick,
                        observed_seconds=obs_s,
                        received_at_utc=received_utc,
                    )
            self.last_received['objectives'] = time.time()
            return
        if event == 'budget_stopped':
            self.stream_status['objectives'] = 'budget_stopped'
            reason = data.get('message', 'Objective stream stopped at configured byte allowance.')
            if tracker is not None:
                tracker.mark_unavailable(reason, budget_stopped=True)
            if self.poi_tracker is not None:
                self.poi_tracker.mark_unavailable(reason)
            return
        if event in ('transport_error', 'reconnecting', 'interrupted'):
            status_code = data.get('status')
            if status_code and 400 <= status_code < 500:
                self.stream_status['objectives'] = 'error'
                reason = data.get('message', 'Objective stream rejected by provider.')
                if tracker is not None:
                    tracker.mark_unavailable(reason)
                if self.poi_tracker is not None:
                    self.poi_tracker.mark_unavailable(reason)
            else:
                self.stream_status['objectives'] = 'reconnecting'
                reason = data.get('message', 'Objective stream reconnecting.')
                if tracker is not None:
                    tracker.connected = False
                    tracker.unavailable_reason = reason
                if self.poi_tracker is not None:
                    self.poi_tracker.mark_reconnecting(reason)
            return
        if event == 'error':
            self.stream_status['objectives'] = 'error'
            reason = data.get('error', data.get('message', 'Objective stream failed.'))
            if tracker is not None:
                tracker.mark_unavailable(reason)
            if self.poi_tracker is not None:
                self.poi_tracker.mark_unavailable(reason)
            return
        if event == 'end':
            self.stream_status['objectives'] = 'ended'
            if tracker is not None:
                tracker.mark_unavailable('Objective stream ended.')
            if self.poi_tracker is not None:
                self.poi_tracker.mark_unavailable('Objective/POI stream ended.')
            return

    def _process_boss_event(self, record):
        """Strictly isolated handler for optional BossKilledEvent SSE rows."""
        event, data = record['event'], record.get('data', {})
        if not isinstance(data, dict):
            data = {}
        ev_tracker = self.objective_event_tracker
        if ev_tracker is None:
            return
        if event == 'connection':
            self.stream_status['boss_events'] = 'connected'
            if data.get('attempt', 0) > 0:
                ev_tracker.mark_reconnect()
            join_tick = self.state.latest.get('tick') if (self.state and self.state.latest) else None
            ev_tracker.mark_connected(join_tick=join_tick)
            return
        if event == 'message':
            self.stream_status['boss_events'] = 'receiving'
            raw_tick = data.get('tick')
            obs_s = None
            if self.state is not None and isinstance(raw_tick, int) and not isinstance(raw_tick, bool):
                obs_s = self.state._elapsed(raw_tick)
            ev = ev_tracker.apply_row(
                data,
                observed_seconds=obs_s,
                received_at_utc=record.get('received_at_utc', utc_now()),
            )
            if ev is not None and self.objective_tracker is not None and ev.get('entity_killed') is not None:
                cat_to_kind = {'guardian': 't1', 'walker': 't2', 'base_guardian_statue': 'barrack'}
                mapped_kind = cat_to_kind.get(ev.get('category'))
                if mapped_kind is not None:
                    eidx_kill = ev.get('entity_killed_index')
                    self.objective_tracker.corroborate_kill_event(
                        event_id=ev['event_id'],
                        tick=ev['tick'],
                        entity_index=eidx_kill if eidx_kill is not None else ev['entity_killed'],
                        kind=mapped_kind,
                        side=ev.get('side'),
                        stream_generation=self.objective_tracker.stream_generation,
                        entity_handle=ev.get('entity_killed'),
                        observed_seconds=ev.get('observed_seconds'),
                    )
            self.last_received['boss_events'] = time.time()
            return
        if event == 'budget_stopped':
            self.stream_status['boss_events'] = 'budget_stopped'
            ev_tracker.mark_inconclusive(
                data.get('message', 'Objective kill-event stream stopped at byte cap.'),
                status='budget_stopped',
            )
            return
        if event in ('transport_error', 'reconnecting', 'interrupted'):
            self.stream_status['boss_events'] = 'reconnecting'
            ev_tracker.mark_inconclusive(
                data.get('message', 'Objective kill-event stream interrupted/reconnecting.'),
                status='inconclusive',
            )
            return
        if event == 'error':
            self.stream_status['boss_events'] = 'error'
            ev_tracker.mark_inconclusive(
                data.get('error', data.get('message', 'Objective kill-event stream failed.')),
                status='error',
            )
            return
        if event == 'end':
            self.stream_status['boss_events'] = 'ended'
            if ev_tracker.raw_rows_received == 0:
                ev_tracker.mark_inconclusive('Objective kill-event stream ended with zero events received.')
            else:
                ev_tracker.connected = False
            return

    def process_event(self, kind, record):
        if kind == 'objectives':
            self._process_objective_event(record)
            return
        if kind == 'boss_events':
            self._process_boss_event(record)
            return
        event, data = record['event'], record.get('data', {})
        if event == 'connection':
            self.stream_status[kind] = 'connected'
            if data.get('attempt', 0) > 0:
                if kind == 'pawn':
                    if self.v2_tracker:
                        self.v2_tracker.reset_pawn_stream()
                else:
                    # Require a fresh full roster on reconnect, but retain frozen checkpoints.
                    self.state.players.clear()
                    self.state.pending_tick = None
                    self.state.processed_tick = -1
                    self.state.latest = None
                    self.state.generation += 1
                    if self.v2_tracker:
                        self.v2_tracker.reset_on_reconnect()
            return
        if event == 'message':
            self.stream_status[kind] = 'receiving'
            if self.mode == 'live' and kind in ('players', 'pawn') and self.stream_status.get('clock') in ('error', 'reconnecting'):
                return
            if kind in ('players', 'clock'):
                self.state.apply(kind, data)
                self.last_received[kind] = time.time()
                if kind == 'clock':
                    clk_tick = data.get('tick')
                    clk_obs_s = self.state._elapsed(clk_tick) if isinstance(clk_tick, int) and not isinstance(clk_tick, bool) else None
                    if self.tower_reconstructor is not None and 'game_mode' in data:
                        self.tower_reconstructor.set_game_mode(
                            data.get('game_mode'),
                            at_tick=clk_tick if isinstance(clk_tick, int) and not isinstance(clk_tick, bool) else None,
                        )
                    if self.poi_tracker is not None:
                        self.poi_tracker.apply_gamerules(
                            data,
                            observed_seconds=clk_obs_s,
                            tick=clk_tick if isinstance(clk_tick, int) and not isinstance(clk_tick, bool) else None,
                        )
            if self.v2_tracker and kind in ('players', 'clock', 'pawn'):
                self.v2_tracker.apply_event(kind, data)
            core_healthy = all(
                self.stream_status.get(k) in ('connected', 'receiving')
                for k in ('players', 'clock')
            )
            if self.state.latest and (self.mode != 'live' or core_healthy):
                self.state.latest['received_at_utc'] = record.get('received_at_utc', utc_now())
                self._reconcile_role_identities(self.state.latest['players'])
                self.status = 'live' if self.mode == 'live' else 'recorded'
                self.message = 'Receiving spectator broadcast data.' if self.mode == 'live' else 'Playing a completed research match.'
                self._score()
        elif event == 'status':
            self.message = data.get('message', 'Waiting for broadcast data')
        elif event in ('transport_error', 'reconnecting', 'interrupted'):
            if kind == 'pawn' and self.stream_status.get('players') in ('connected', 'receiving'):
                self.stream_status['pawn'] = 'error' if (data.get('status') and 400 <= data['status'] < 500) else 'reconnecting'
                return
            if data.get('status') == 429 or (data.get('status') and 400 <= data['status'] < 500):
                self.stream_status[kind] = 'error'
                self._error(ApiError(data.get('message', 'Provider rejected the stream'), data['status'], data.get('retry_at')), self.stop_event)
                return
            self.stream_status[kind] = 'reconnecting'
            self.status = 'reconnecting'
            self.message = data.get('message', 'Reconnecting; checkpoint history is preserved.')
        elif event == 'error':
            if kind == 'pawn' and self.stream_status.get('players') in ('connected', 'receiving'):
                self.stream_status['pawn'] = 'error'
                return
            self.stream_status[kind] = 'error'
            error = ApiError(data.get('error', data.get('message', 'Provider stream failed')), data.get('status'), data.get('retry_at'))
            self._error(error, self.stop_event)
        elif event == 'end':
            self.stream_status[kind] = 'ended'
            if kind != 'pawn':
                self.state.commit()
            if self.v2_tracker:
                self.v2_tracker.flush()
            self._score()
            core_statuses = [value for stream_kind, value in self.stream_status.items() if stream_kind not in ('objectives', 'boss_events')]
            if core_statuses and all(value == 'ended' for value in core_statuses):
                self.status = 'ended'
                self.message = 'The provider ended the broadcast. Saved predictions remain available.'

    def _score(self):
        if self.state and self.state.latest:
            self._reconcile_role_identities(self.state.latest['players'])
        for target, snapshot in self.state.checkpoints.items():
            if target not in self.saved_checkpoints:
                self._save(f'snapshot-{target}.json', snapshot)
                self.saved_checkpoints.add(target)
        for cutoff in CUTOFFS:
            if cutoff in self.predictions or cutoff not in self.state.checkpoints:
                continue
            try:
                features = self.state.checkpoint_features(cutoff)
                snapshot = self.state.checkpoints[cutoff]
                prediction = self.models.predict(cutoff, features, snapshot['observed_seconds'])
                prediction.update(lag_seconds=snapshot['lag_seconds'], exact=snapshot['exact'], source=self.mode)
                self.predictions[cutoff] = prediction
                self._save(f'prediction-{cutoff}.json', prediction)
            except ValueError:
                continue
        if self.comeback_12m is None:
            if 720 in self.state.checkpoints:
                self.comeback_12m = self.comeback_model.score_12m(
                    self.state.checkpoints[720],
                    self.state.checkpoints.get(540),
                )
                self._save('comeback-720.json', self.comeback_12m)
            elif 720 in self.state.missed:
                self.comeback_12m = self.comeback_model.unavailable(
                    f"12:00 observation was not captured: {self.state.missed[720]}"
                )
                self._save('comeback-720.json', self.comeback_12m)
        if self.state.latest:
            elapsed = self.state.latest['observed_seconds']
            if not self.soul_history or elapsed - self.soul_history[-1]['seconds'] >= 5 or elapsed in CAPTURE_SECONDS:
                souls_a = sum(p['souls'] for p in self.state.latest['players'] if p['team'] == 2)
                souls_b = sum(p['souls'] for p in self.state.latest['players'] if p['team'] == 3)
                if not self.soul_history or self.soul_history[-1]['seconds'] != elapsed:
                    self.soul_history.append({
                        'seconds': elapsed,
                        'team_a': souls_a,
                        'team_b': souls_b,
                        'gap': souls_a - souls_b,
                    })
                    self.soul_history = self.soul_history[-720:]
        self._score_v2()
        if self.preview_enabled and self.state.latest:
            elapsed = self.state.latest['observed_seconds']
            if self.preview and elapsed - self.preview['observed_seconds'] < 5:
                return
            # The 15-minute primary model needs only current team stats. Scoring current
            # data outside 15:00 is explicitly experimental, never a research checkpoint.
            features = feature_row(self.state.latest)
            self.preview = self.models.predict(900, features, elapsed, mode='experimental_live')
            self.preview['source'] = self.mode
            self.score_history.append({'seconds': elapsed, 'score_team_a': self.preview['score_team_a']})
            self.score_history = self.score_history[-720:]
            self._save('experimental-score.json', self.preview)

    @staticmethod
    def _parse_slot_and_check_hero(raw_key, players_by_slot, hero_ids):
        try:
            slot = int(raw_key)
        except (ValueError, TypeError) as error:
            raise ValueError(f'Invalid player slot: {raw_key}') from error
        if slot not in players_by_slot:
            raise ValueError(f'Player slot {slot} is not present in the active match roster.')
        if isinstance(hero_ids, dict):
            expected_hero = hero_ids.get(str(slot), hero_ids.get(slot))
            if expected_hero is not None:
                try:
                    expected_val = int(expected_hero)
                except (ValueError, TypeError) as error:
                    raise ValueError(f'Invalid hero_id for slot {slot}.') from error
                if expected_val != int(players_by_slot[slot]['hero_id']):
                    raise ConflictError(
                        f'Coaching update rejected because slot {slot} changed hero identity.'
                    )
        return slot

    def configure_coaching(self, focus_side=None, roles=None, core_items=None,
                           match_id=None, mode=None, hero_ids=None, expected_revision=None,
                           session_id=None):
        with self.lock:
            if focus_side is not None and focus_side not in ('auto', 'team_a', 'team_b'):
                raise ValueError('Invalid focus team selection')
            if session_id is not None and session_id != self.session_id:
                raise ConflictError('Coaching update rejected because the active match session changed.')
            if expected_revision is not None:
                if type(expected_revision) is not int:
                    raise ValueError('Invalid coaching expected_revision.')
                if expected_revision != self.role_revision:
                    raise ConflictError(
                        'Coaching update rejected because a newer configuration revision is active.'
                    )
            if match_id is not None and self.state is not None and match_id != self.state.match_id:
                raise ConflictError('Coaching update rejected because the active match changed.')
            if mode is not None and self.mode is not None and mode != self.mode:
                raise ConflictError('Coaching update rejected because the dashboard mode changed.')

            staged_roles = None
            staged_core_items = None
            players_by_slot = None
            if roles is not None or core_items is not None:
                if not self.state or not self.state.latest or not self.state.latest.get('players'):
                    raise ValueError('Wait for complete 12-player telemetry before configuring hero coaching.')
                if match_id is not None and match_id != self.state.match_id:
                    raise ConflictError('Coaching update rejected because the active match changed.')
                if mode is not None and mode != self.mode:
                    raise ConflictError('Coaching update rejected because the dashboard mode changed.')
                players = self.state.latest['players']
                self._reconcile_role_identities(players)
                if expected_revision is not None and expected_revision != self.role_revision:
                    raise ConflictError(
                        'Coaching update rejected because roster identities changed.'
                    )
                players_by_slot = {p['slot']: p for p in players}

            if roles is not None:
                if not isinstance(roles, dict):
                    raise ValueError('Role assignments must be an object mapping slot to role tags.')
                if len(roles) > MAX_SLOTS_PER_UPDATE:
                    raise ValueError('Too many player slots in role update.')
                for raw_key, raw_tags in roles.items():
                    slot = self._parse_slot_and_check_hero(raw_key, players_by_slot, hero_ids)
                    if not isinstance(raw_tags, list):
                        raise ValueError(f'Role tags for slot {slot} must be a list.')
                staged_roles = sanitize_role_assignments(roles)

            if core_items is not None:
                if not isinstance(core_items, dict):
                    raise ValueError('Core-item milestones must be an object mapping slot to milestone targets.')
                if len(core_items) > MAX_SLOTS_PER_UPDATE:
                    raise ValueError('Too many player slots in core-item update.')
                staged_core_items = {}
                for raw_key, raw_targets in core_items.items():
                    slot = self._parse_slot_and_check_hero(raw_key, players_by_slot, hero_ids)
                    staged_core_items[slot] = sanitize_core_item_targets(raw_targets, self.item_catalog)

            # Atomic commit only after all validations succeed.
            focus_changed = focus_side is not None and focus_side != self.focus_side
            if focus_side is not None:
                self.focus_side = focus_side
            if staged_roles is not None:
                for slot, tags in staged_roles.items():
                    player = players_by_slot[slot]
                    key = (slot, player['team'], player['hero_id'])
                    if tags:
                        self.scoped_roles[key] = tags
                    else:
                        self.scoped_roles.pop(key, None)
            if staged_core_items is not None:
                for slot, targets in staged_core_items.items():
                    player = players_by_slot[slot]
                    key = (slot, player['team'], player['hero_id'])
                    if targets:
                        self.scoped_core_items[key] = targets
                    else:
                        self.scoped_core_items.pop(key, None)
            if staged_roles is not None or staged_core_items is not None or focus_changed:
                self.role_revision += 1
            if focus_side is not None and self.state and self.state.latest:
                self._score_v2(force=True)

            self._save('coaching-config.json', {
                'match_id': self.state.match_id if self.state else None,
                'mode': self.mode,
                'focus_side': self.focus_side,
                'role_revision': self.role_revision,
                'roles': [
                    {'slot': slot, 'team': team, 'hero_id': hero_id, 'tags': tags}
                    for (slot, team, hero_id), tags in sorted(self.scoped_roles.items())
                ],
                'core_items': [
                    {'slot': slot, 'team': team, 'hero_id': hero_id, 'targets': targets}
                    for (slot, team, hero_id), targets in sorted(self.scoped_core_items.items())
                ],
            })

    def start_random_recorded(self):
        with self.lock:
            current = self.state.match_id if self.state else None
        fixture = self.recorded_library.draw(exclude_match_id=current)
        self.start_recorded(fixture=fixture, delay=.05, require_verified_result=True)

    def start_recorded(self, fixture=None, delay=2, require_verified_result=False):
        if fixture == 'main-model':
            replay = self.main_runtime.demo()
            outcome = None
        else:
            fixture = Path(fixture or PROJECT / 'examples' / 'research-match.json')
            payload = fixture.read_bytes()
            replay = json.loads(payload)
            outcome = recorded_result(replay['match_id'], fixture, replay=replay,
                                      fixture_sha256=hashlib.sha256(payload).hexdigest())
        if require_verified_result and outcome is None:
            raise ValueError('This saved recording does not have a verified result. Try another random match.')
        time_origin = replay.get('time_origin') or TIME_ORIGIN_MATCH_RELATIVE
        stop = self._prepare(replay['match_id'], 'recorded', time_origin=time_origin)
        with self.lock:
            if stop is not self.stop_event or stop.is_set():
                return
            gate = self.playback_gate
            self._recorded_result = outcome

        def play():
            if 'bulk_rows' in replay:
                for row in replay['bulk_rows']:
                    with gate.frame(stop) as active:
                        if not active or stop is not self.stop_event:
                            return
                        self.main_feature_row = copy.deepcopy(row)
                        self.state.latest = {'match_id': replay['match_id'], 'players': [],
                            'observed_seconds': row['observed_seconds'],
                            'tick': int(row['observed_seconds'] * 64), 'paused': False,
                            'received_at_utc': utc_now()}
                        self.status = 'recorded'
                        self.message = 'Main model: actual historical metadata snapshots. Aggregate data only; no live hero telemetry.'
                        prediction = self.main_runtime.predict(row, mode='recorded',
                            coached_team=self.focus_side, source=replay['source'])
                        if prediction['available']:
                            self.main_score_history.append({'seconds': row['observed_seconds'],
                                'prob_team_a': prediction['prob_team_a'],
                                'prob_team_b': prediction['prob_team_b']})
                        self._save('main-model-prediction.json', prediction)
                    if not gate.wait(stop, delay):
                        return
                self._finish_recorded(stop, gate)
                return
            if 'clock_rows' in replay and 'controller_rows' in replay:
                events = []
                for idx, row in enumerate(replay.get('clock_rows') or ()):
                    events.append((int(row.get('tick', 0)), 0, idx, 'clock', row))
                for idx, row in enumerate(replay.get('pawn_rows') or ()):
                    events.append((int(row.get('tick', 0)), 1, idx, 'pawn', row))
                for idx, row in enumerate(replay.get('controller_rows') or ()):
                    events.append((int(row.get('tick', 0)), 2, idx, 'players', row))
                events.sort(key=lambda item: (item[0], item[1], item[2]))
                for _tick, group in groupby(events, key=lambda item: item[0]):
                    with gate.frame(stop) as active:
                        if not active or stop is not self.stop_event:
                            return
                        self.state.commit()
                        for _t, _pri, _idx, kind, row in group:
                            self.process_event(kind, {'event': 'message', 'data': row, 'received_at_utc': utc_now()})
                        self.state.commit()
                        if self.v2_tracker:
                            self.v2_tracker.commit_pending()
                        self._score()
                    if not gate.wait(stop, delay):
                        return
                self._finish_recorded(stop, gate)
                return

            if 'samples' in replay:
                with gate.frame(stop) as active:
                    if not active or stop is not self.stop_event:
                        return
                    self.process_event('clock', {'event': 'message', 'data': {'tick': 0, 'game_start_time': 0,
                                                                              'total_paused_ticks': 0, 'paused': False}})
                for sample in replay['samples']:
                    with gate.frame(stop) as active:
                        if not active or stop is not self.stop_event:
                            return
                        obs = float(sample['observed_seconds'])
                        tick_rate = float(self.state.tick_rate or 64.0)
                        raw_tick = sample.get('tick')
                        tick = int(raw_tick) if raw_tick is not None else int(round(obs * tick_rate))
                        # Align legacy MatchState's clock at this sample tick to the saved causal
                        # observed_seconds (accounting for accumulated pause/start-time offset) while
                        # keeping original raw v2 sample provenance intact.
                        paused_ticks = max(0, int(round(tick - obs * tick_rate)))
                        residual_start = (tick - paused_ticks) / tick_rate - obs
                        self.state.apply('clock', {
                            'tick': tick,
                            'game_start_time': residual_start,
                            'total_paused_ticks': paused_ticks,
                            'paused': False,
                        })
                        for player in sample.get('players') or ():
                            row = {
                                'tick': tick,
                                'entity_index': player.get('entity_index', player['slot'] + 1),
                                'delta_type': 'update',
                                'lobby_slot': player['slot'],
                                'team': player['team'],
                                'hero_id': player['hero_id'],
                                'souls': player['souls'],
                                'kills': player['kills'],
                                'deaths': player['deaths'],
                                'assists': player['assists'],
                            }
                            self.state.apply('players', row)
                        self.state.commit()
                        if self.state.latest:
                            self.state.latest['received_at_utc'] = utc_now()
                        if self.v2_tracker:
                            snap_copy = copy.deepcopy(sample)
                            snap_copy.setdefault('match_id', replay['match_id'])
                            snap_copy.setdefault('tick', tick)
                            self.v2_tracker.reconstructor.latest_snapshot = snap_copy
                            self.v2_tracker.reconstructor.samples.append(snap_copy)
                        self.status = 'recorded'
                        self.message = 'Playing a completed dense research match (playback, not live).'
                        self._score()
                    if not gate.wait(stop, delay):
                        return
                self._finish_recorded(stop, gate)
                return

            with gate.frame(stop) as active:
                if not active or stop is not self.stop_event:
                    return
                self.process_event('clock', {'event': 'message', 'data': {'tick': 0, 'game_start_time': 0,
                                                                          'total_paused_ticks': 0, 'paused': False}})
            for frame in replay['snapshots']:
                with gate.frame(stop) as active:
                    if not active or stop is not self.stop_event:
                        return
                    for offset in (0, 8):
                        tick = int(frame['observed_seconds'] * 64) + offset
                        for player in frame['players']:
                            row = {'tick': tick, 'entity_index': player['slot'] + 1, 'delta_type': 'update',
                                   'lobby_slot': player['slot'], **player}
                            self.process_event('players', {'event': 'message', 'data': row, 'received_at_utc': utc_now()})
                        self.state.commit()
                    self._score()
                if not gate.wait(stop, delay):
                    return
            self._finish_recorded(stop, gate)

        def guarded_play():
            try:
                play()
            except Exception as error:
                with self.lock:
                    if stop is self.stop_event and not stop.is_set():
                        self.status = 'error'
                        self.playback_state = 'stopped'
                        self.message = 'Recorded playback could not continue. Restart the replay to try again.'
                        self.match_result = {'status': 'pending', 'message': 'Playback did not finish successfully; result remains hidden.'}
                        self.errors.append({'at': utc_now(), 'message': f'Recorded playback failed: {type(error).__name__}'})
                        stop.set()
                        gate.wake()

        thread = threading.Thread(target=guarded_play, daemon=True)
        with self.lock:
            if stop is not self.stop_event or stop.is_set():
                return
            self.threads = [thread]
            thread.start()

    def _finish_recorded(self, stop, gate):
        with gate.frame(stop) as active:
            if active and stop is self.stop_event:
                self.playback_state = 'finished'
                self.status = 'ended'
                self.message = 'Recorded playback finished (not a live game).'
                self.winner_checks.finish()
                self.match_result = self._recorded_result or {
                    'status': 'unavailable', 'message': 'No verified result label is available for this recording.'}
                self._save_winner_evaluation()

    def snapshot(self):
        with self.lock:
            latest = copy.deepcopy(self.state.latest) if self.state else None
            v2_latest = self.v2_tracker.latest_snapshot if self.v2_tracker else None
            if latest and v2_latest:
                latest = merge_aligned_v2_telemetry(latest, v2_latest)
            age = time.time() - self.last_received['players'] if 'players' in self.last_received else None
            stale = self.mode == 'live' and age is not None and age > 20
            if self.mode == 'live':
                self.main_live_projection.observe(latest,
                    generation=self.state.generation if self.state else None,
                    stale=self._is_v2_stale(stale_age=stale))
            if self.v2_tracker is not None and (self.live_prediction is None or self._is_v2_stale(stale_age=stale)):
                self._score_v2(stale_age=stale)
            v2_sample = (
                self.v2_tracker.samples[-1]
                if (self.v2_tracker and self.v2_tracker.samples)
                else v2_latest
            )
            source_quality = self.live_runtime.source_quality(
                v2_sample=v2_sample,
                schema_info=self.live_schema_info,
                stream_status=self.stream_status,
                mode=self.mode,
            )
            live_pred = copy.deepcopy(self.live_prediction) if self.live_prediction is not None else self.live_runtime.predict(
                sample=v2_sample,
                coached_team=self._resolve_coached_side(latest['players'] if latest else None),
                is_stale=self._is_v2_stale(stale_age=stale),
                mode=self.mode,
                received_age_seconds=age,
                schema_info=self.live_schema_info,
                stream_status=self.stream_status,
            )
            checkpoints = []
            active_checkpoint = None
            for cutoff in CUTOFFS:
                prediction = self.predictions.get(cutoff)
                reason = None
                if self.state:
                    reason = self.state.missed.get(cutoff)
                    if cutoff == 1200 and cutoff in self.state.checkpoints and cutoff not in self.predictions:
                        reason = 'The 15-minute growth observation was not captured'
                item = {'cutoff_seconds': cutoff, 'prediction': prediction, 'unavailable_reason': reason}
                checkpoints.append(item)
                if prediction:
                    active_checkpoint = item
            earlier = None
            if self.state and latest:
                earlier = self.state.snapshot_before(
                    latest['observed_seconds'],
                    lookback_seconds=TREND_LOOKBACK_SECONDS,
                    max_tolerance_seconds=TREND_MAX_TOLERANCE_SECONDS,
                )
            # Display boundary: copies carry current team names plus canonical side identifiers;
            # stored predictions and frozen artifacts are never rewritten.
            display_checkpoints = [
                {**item, 'prediction': localize_prediction(item['prediction'])} for item in checkpoints
            ]
            display_active = (
                {**active_checkpoint, 'prediction': localize_prediction(active_checkpoint['prediction'])}
                if active_checkpoint else None
            )
            display_comeback = localize_comeback(copy.deepcopy(self.comeback_12m))
            active_roles = self._active_roles_for_players(latest['players']) if latest and latest.get('players') else {}
            active_core_items = (
                self._active_core_items_for_players(latest['players']) if latest and latest.get('players') else {}
            )
            role_scope = {'match_id': self.role_scope[0], 'mode': self.role_scope[1]} if self.role_scope else None
            player_tick = None
            if latest and latest.get('tick') is not None:
                player_tick = latest.get('tick')
            elif v2_sample and v2_sample.get('tick') is not None:
                player_tick = v2_sample.get('tick')
            objectives_state = (
                self.objective_tracker.state_at_tick(
                    player_tick,
                    tick_rate=(self.state.tick_rate if self.state else None),
                    paused=bool(latest.get('paused') is True) if latest else False,
                    target_game_time_s=(latest.get('observed_seconds') if latest else None),
                )
                if self.objective_tracker is not None
                else None
            )
            if objectives_state is not None and self.tower_reconstructor is not None:
                objectives_state['tower_reconstruction'] = self.tower_reconstructor.reconstruct_at_tick(player_tick)
            if objectives_state is not None and self.objective_event_tracker is not None:
                objectives_state['boss_events'] = self.objective_event_tracker.state_at_tick(player_tick)
            coaching = build_coaching_advice(
                snapshot=latest,
                earlier_snapshot=earlier,
                active_checkpoint=copy.deepcopy(display_active),
                comeback_12m=copy.deepcopy(display_comeback),
                focus_side=self.focus_side,
                role_overrides=active_roles,
                catalog=self.catalog,
                mode=self.mode,
                status=self.status,
                stale=stale,
                role_scope=role_scope,
                role_revision=self.role_revision,
                core_item_targets=active_core_items,
                item_catalog=self.item_catalog,
                objectives=objectives_state,
                tower_cue_engine=self.tower_cue_engine,
                session_id=self.session_id,
            )
            tdisp = team_display_map()
            primary_play_id = next(
                (p.get('id') for p in (coaching.get('plays') or []) if p.get('recommended')),
                None,
            )
            map_opportunities = (
                self.poi_tracker.build_snapshot(
                    observed_seconds=latest.get('observed_seconds') if latest else None,
                    mode=self.mode,
                    status=self.status,
                    stale=stale,
                    paused=bool(latest.get('paused') is True) if latest else False,
                    playback_state=self.playback_state,
                    focus_side=coaching.get('resolved_side'),
                    focus_team=coaching.get('resolved_team'),
                    team_a_name=tdisp['team_a']['name'],
                    team_b_name=tdisp['team_b']['name'],
                    team_readiness=coaching.get('team_readiness'),
                    soul_gap=(coaching.get('telemetry') or {}).get('soul_gap'),
                    primary_play_id=primary_play_id,
                    session_id=self.session_id,
                    target_tick=player_tick,
                    tick_rate=(self.state.tick_rate if self.state else None),
                )
                if self.poi_tracker is not None
                else None
            )
            return {
                'app_id': APP_ID,
                'app_name': APP_NAME,
                'session_id': self.session_id,
                'playback': {'state': self.playback_state} if self.mode == 'recorded' else None,
                'match_result': copy.deepcopy(self.match_result),
                'result_check': {'busy': self.result_busy, 'next_check_at': self.result_next_check},
                'prediction_checks': self.winner_checks.rows(
                    self.predictions, self.match_result,
                    latest.get('observed_seconds') if latest else None,
                    terminal=self.status in ('ended', 'stopped', 'error')),
                'project_root': str(PROJECT),
                'status': self.status,
                'mode': self.mode,
                'message': self.message,
                'match_id': self.state.match_id if self.state else None,
                'snapshot': latest,
                'received_age_seconds': round(age, 1) if age is not None else None,
                'stale': stale,
                'checkpoints': copy.deepcopy(display_checkpoints),
                'active_checkpoint': copy.deepcopy(display_active),
                'comeback_12m': copy.deepcopy(display_comeback),
                'team_display': tdisp,
                'coaching': coaching,
                'objectives': objectives_state,
                'map_opportunities': map_opportunities,
                'role_revision': self.role_revision,
                'soul_history': copy.deepcopy(self.soul_history),
                'experimental': copy.deepcopy(localize_prediction(self.preview)),
                'experimental_enabled': self.preview_enabled,
                'score_history': copy.deepcopy(self.score_history),
                'errors': copy.deepcopy(self.errors[-5:]),
                'model_verification': self.models.manifest['verification'],
                'live_prediction': live_pred,
                'primary_prediction': self.main_runtime.predict(
                    self.main_feature_row, mode=self.mode,
                    source='hash_verified_development_metadata' if self.main_feature_row is not None else None,
                    coached_team=self.focus_side,
                    stale=self._is_v2_stale(stale_age=stale) or self.status in ('stopped', 'error'),
                    paused=bool(latest and latest.get('paused')),
                    live_projection=self.main_live_projection.status() if self.mode == 'live' else None),
                'main_score_history': copy.deepcopy(self.main_score_history),
                'recording_format': 'bulk_metadata' if self.main_feature_row is not None else None,
                'demo_comparison': self.demo_comparison.snapshot(v2_sample, live_pred),
                'v2_score_history': copy.deepcopy(self.v2_score_history),
                'v2_source_quality': source_quality,
                'cooldown': self.api.cooldown(),
                'api_key_configured': bool(self.api.key),
                'session_folder': str(self.session_folder) if self.session_folder else None,
                'workers_alive': sum(thread.is_alive() for thread in self.threads),
                'stream_status': dict(self.stream_status),
            }
