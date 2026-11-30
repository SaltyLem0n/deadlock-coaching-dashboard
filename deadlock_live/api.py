"""Hosted live queries, broadcast discovery, SSE parsing, and durable rate limits."""
import json
import os
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

import requests

from .v2.schema import (
    CLOCK_CANDIDATE_FIELDS,
    CONTROLLER_CANDIDATE_FIELDS,
    PAWN_CANDIDATE_FIELDS,
    DemoSchemaCatalog,
    SchemaContractError,
    build_live_projection_sql,
)

BASE = 'https://api.deadlock-api.com'
PROJECT = Path(__file__).resolve().parents[1]

PLAYER_FIELDS = {
    'team': 'm_iTeamNum', 'hero_id': 'm_PlayerDataGlobal__m_nHeroID', 'lobby_slot': 'm_unLobbyPlayerSlot',
    'souls': 'm_PlayerDataGlobal__m_iGoldNetWorth', 'kills': 'm_PlayerDataGlobal__m_iPlayerKills',
    'deaths': 'm_PlayerDataGlobal__m_iDeaths', 'assists': 'm_PlayerDataGlobal__m_iPlayerAssists',
}
CLOCK_FIELDS = {
    'game_start_time': 'm_pGameRules__m_flGameStartTime',
    'clock_tick': 'm_pGameRules__m_nMatchClockUpdateTick',
    'clock_seconds': 'm_pGameRules__m_flMatchClockAtLastUpdate',
    'total_paused_ticks': 'm_pGameRules__m_nTotalPausedTicks',
    'pause_start_tick': 'm_pGameRules__m_nPauseStartTick',
    'paused': 'm_pGameRules__m_bGamePaused', 'server_paused': 'm_pGameRules__m_bServerPaused',
}


def utc_now():
    return datetime.now(UTC).isoformat()


def make_query(table, fields, sample_ticks=None):
    # Tables are registered with DataFusion's unquoted/case-folded names. Network columns
    # retain their case and must be quoted. Quoting the table itself causes table-not-found.
    sql = 'SELECT tick, entity_index, delta_type, ' + ', '.join(f'"{column}" AS {alias}' for alias, column in fields.items())
    sql += f' FROM {table}'
    if sample_ticks:
        # Entity rows hold the current full projected state, not only the changed properties.
        sql += f" WHERE (tick % {int(sample_ticks)}) = 0 OR delta_type <> 'update'"
    return sql


QUERIES = {'players': make_query('CCitadelPlayerController', PLAYER_FIELDS),
           'clock': make_query('CCitadelGameRulesProxy', CLOCK_FIELDS)}

# 4 core/objective streams (players, clock, pawn, objectives+POI) + 1 bounded optional low-volume
# BossKilledEvent stream; well under the provider's verified OpenAPI default limit of 16 queries.
MAX_LIVE_STREAMS = 5
MAX_LIVE_SQL_BYTES = 8192

_PAWN_LIVE_ALIASES = (
    'pawn_life_state',
    'pawn_death_time',
    'pawn_respawn_time',
    'pawn_health',
    'pawn_team',
    'pawn_hero_id',
    'pawn_controller_handle',
    'pawn_default_controller_handle',
    'pawn_original_controller_handle',
    'pawn_deduced_lane',
)

_SEMANTIC_CHANGE_KEYS = (
    'team',
    'hero_id',
    'deaths',
    'controller_alive_raw',
    'controller_respawn_time',
    'connected_state',
    'controller_upgrades_raw',
    'upgrade_item_ids',
    'upgrade_info',
    'pawn_handle',
    'hero_pawn_handle',
    'assigned_hero_handle',
    'player_pawn_handle',
    'pawn_life_state',
    'pawn_death_time',
    'pawn_respawn_time',
)


def build_stream_queries(
    schema_payload=None,
    *,
    enable_pawn=True,
    enable_objectives=True,
    enable_boss_events=True,
    max_streams=MAX_LIVE_STREAMS,
    item_entity_fallback=False,
    schema_scope=None,
):
    """Build narrow schema-verified live SSE SQL queries (zero joins, aggs, ORDER BY, or tick filters)."""
    if not schema_payload:
        return dict(QUERIES), {
            'schema_verified': False,
            'streams': ['players', 'clock'],
            'controller_extra_fields': [],
            'pawn_fields': [],
            'clock_extra_fields': [],
            'objectives_stream_enabled': False,
            'boss_events_stream_enabled': False,
            'boss_events_schema': {'supported': False, 'reason': 'Live schema unavailable.'},
            'item_entity_fallback_active': False,
            'schema_scope': schema_scope or 'fallback_core',
            'schema_match_id': None,
            'field_availability_validated_by': 'received_rows',
            'warning': 'Live schema unavailable; using core economy and clock fields only.',
        }
    try:
        catalog = DemoSchemaCatalog.from_payload(schema_payload)
    except SchemaContractError as exc:
        return dict(QUERIES), {
            'schema_verified': False,
            'streams': ['players', 'clock'],
            'controller_extra_fields': [],
            'pawn_fields': [],
            'clock_extra_fields': [],
            'objectives_stream_enabled': False,
            'boss_events_stream_enabled': False,
            'boss_events_schema': {'supported': False, 'reason': f'Live schema unreadable ({exc}).'},
            'item_entity_fallback_active': False,
            'schema_scope': schema_scope or 'fallback_core',
            'schema_match_id': None,
            'field_availability_validated_by': 'received_rows',
            'warning': f'Live schema unreadable ({exc}); using core economy and clock fields only.',
        }

    queries = {}
    ctrl_table = catalog.find_table('CCitadelPlayerController')
    ctrl_extra = catalog.available_fields('CCitadelPlayerController', CONTROLLER_CANDIDATE_FIELDS)
    if ctrl_table is not None:
        ctrl_fields = {**PLAYER_FIELDS, **ctrl_extra}
        queries['players'] = build_live_projection_sql(ctrl_table.name, ctrl_fields)
    else:
        queries['players'] = QUERIES['players']

    clock_table = catalog.find_table('CCitadelGameRulesProxy')
    clock_extra = catalog.available_fields('CCitadelGameRulesProxy', CLOCK_CANDIDATE_FIELDS)
    if clock_table is not None:
        clock_fields = {**CLOCK_FIELDS, **clock_extra}
        queries['clock'] = build_live_projection_sql(clock_table.name, clock_fields)
    else:
        queries['clock'] = QUERIES['clock']

    pawn_fields = {}
    if enable_pawn:
        pawn_table = catalog.find_table('CCitadelPlayerPawn')
        if pawn_table is not None:
            candidate_subset = {k: PAWN_CANDIDATE_FIELDS[k] for k in _PAWN_LIVE_ALIASES if k in PAWN_CANDIDATE_FIELDS}
            pawn_fields = catalog.available_fields('CCitadelPlayerPawn', candidate_subset)
            if pawn_fields:
                queries['pawn'] = build_live_projection_sql(pawn_table.name, pawn_fields)

    poi_tables_enabled = {'midboss': False, 'sinners': False, 'koth_spawner': False, 'koth_cashin': False}
    if enable_objectives:
        from .objectives_live import build_live_objective_and_poi_query
        obj_sql, poi_tables_enabled = build_live_objective_and_poi_query(schema_payload)
        if obj_sql:
            queries['objectives'] = obj_sql

    stream_cap = max(2, min(int(max_streams), MAX_LIVE_STREAMS))
    from .objective_events import build_boss_killed_event_query
    boss_sql, boss_schema_info = build_boss_killed_event_query(schema_payload)
    boss_events_skipped_reason = None
    if not enable_boss_events:
        if boss_sql:
            boss_events_skipped_reason = 'Objective kill-event stream disabled by configuration (enable_boss_events=False).'
    elif boss_sql:
        if len(queries) < stream_cap:
            queries['boss_events'] = boss_sql
        else:
            boss_events_skipped_reason = (
                f'Concurrent stream cap ({stream_cap}) already reached by {list(queries.keys())}; '
                'not evicting an existing stream for boss_events.'
            )

    if len(queries) > stream_cap:
        raise ValueError(f'Too many live streams requested ({len(queries)} > {stream_cap})')
    for kind, sql in queries.items():
        if len(sql.encode('utf-8')) > MAX_LIVE_SQL_BYTES:
            raise ValueError(f'SQL projection for {kind} exceeds bounded size ({MAX_LIVE_SQL_BYTES} bytes)')

    return queries, {
        'schema_verified': True,
        'streams': list(queries.keys()),
        'controller_extra_fields': sorted(ctrl_extra.keys()),
        'pawn_fields': sorted(pawn_fields.keys()),
        'clock_extra_fields': sorted(clock_extra.keys()),
        'objectives_stream_enabled': 'objectives' in queries,
        'poi_tables_enabled': dict(poi_tables_enabled),
        'boss_events_stream_enabled': 'boss_events' in queries,
        'boss_events_schema': dict(boss_schema_info),
        'boss_events_skipped_reason': boss_events_skipped_reason,
        'item_entity_fallback_active': bool(item_entity_fallback and False),
        'schema_scope': schema_scope or 'verified_schema',
        'schema_match_id': catalog.metadata.get('match_id'),
        'field_availability_validated_by': 'received_rows',
        'warning': None,
    }


class ApiError(RuntimeError):
    def __init__(self, message, status=None, retry_at=None):
        super().__init__(message)
        self.status = status
        self.retry_at = retry_at


def sse_events(lines, stop=None):
    event, data = 'message', []
    for line in lines:
        if stop and stop.is_set():
            return
        if isinstance(line, bytes):
            line = line.decode('utf-8-sig')
        line = line.rstrip('\r')
        if not line:
            if data:
                yield event, '\n'.join(data)
            event, data = 'message', []
        elif line.startswith('event:'):
            event = line[6:].strip()
        elif line.startswith('data:'):
            data.append(line[5:].removeprefix(' '))
    if data and not (stop and stop.is_set()):
        yield event, '\n'.join(data)


def check_broadcast_url(url, match_id=None):
    parsed = urlparse(url)
    host = parsed.hostname or ''
    match = re.fullmatch(r'/tv/(\d+)_\d+/?', parsed.path)
    allowed = host.endswith('.steamcontent.com') or host.endswith('.valve.net')
    if parsed.scheme not in ('http', 'https') or not allowed or not match or parsed.username or parsed.password:
        raise ValueError('Use a Valve broadcast URL returned by the Deadlock API')
    if match_id is not None and int(match.group(1)) != int(match_id):
        raise ValueError('Broadcast URL belongs to a different match')
    return url.rstrip('/')


class DeadlockApi:
    def __init__(self, api_key=None, runtime=None, session=None):
        self.session = session or requests.Session()
        self.key = api_key or os.environ.get('DEADLOCK_API_KEY', '')
        self.headers = {'Accept': 'application/json', 'User-Agent': 'ICT336-Deadlock-Live-Predictor/1.0'}
        if self.key:
            self.headers['X-API-KEY'] = self.key
        self.runtime = Path(runtime or PROJECT / 'runtime')
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.cooldown_path = self.runtime / 'spectate-cooldown.json'
        self.cache_path = self.runtime / 'broadcast-cache.json'
        self.resolve_lock = threading.Lock()
        self.last_schema_meta = None

    @staticmethod
    def read_json(path, default):
        try:
            return json.loads(path.read_bytes())
        except (OSError, ValueError):
            return default

    def cooldown(self):
        data = self.read_json(self.cooldown_path, {})
        # A configured key uses a separate quota. Never persist or expose the actual key.
        if data.get('keyed', False) != bool(self.key):
            return {}
        return data if data.get('retry_at', 0) > time.time() else {}

    def response_error(self, response, spectate=False):
        try:
            body = response.json()
        except ValueError:
            body = {}
        error = body.get('error', {}) if isinstance(body, dict) else {}
        wait = (body.get('next_request_in') if isinstance(body, dict) else None)
        if isinstance(error, dict):
            wait = error.get('next_request_in', wait)
        retry = response.headers.get('Retry-After')
        if retry and retry.isdigit():
            wait = max(float(wait or 0), float(retry))
        retry_at = time.time() + float(wait or 60) if response.status_code == 429 else None
        if response.status_code == 429 and spectate:
            self.cooldown_path.write_text(json.dumps({'retry_at': retry_at, 'keyed': bool(self.key),
                                                      'reason': 'Provider spectate rate limit'}))
        message = (error if isinstance(error, str) else error.get('message')) if error else None
        message = message or f'Deadlock API returned HTTP {response.status_code}'
        if response.status_code == 429:
            message = f'Provider rate limit; retry after {datetime.fromtimestamp(retry_at, UTC).isoformat()}'
        return ApiError(message, response.status_code, retry_at)

    def get(self, path, params=None, spectate=False):
        response = self.session.get(BASE + path, params=params, headers=self.headers, timeout=(12, 35))
        if response.status_code >= 400:
            raise self.response_error(response, spectate)
        return response.json()

    def resolve(self, match_id, explicit_url=None):
        if type(match_id) is not int or match_id <= 0:
            raise ValueError('Enter a positive numeric match ID')
        if explicit_url:
            return check_broadcast_url(explicit_url, match_id)
        with self.resolve_lock:
            cache = self.read_json(self.cache_path, {})
            saved = cache.get(str(match_id))
            if saved and time.time() - saved['saved_at'] < 3300:
                return check_broadcast_url(saved['url'], match_id)
            # Listing an already published broadcast does not spectate a new match.
            urls = self.get('/v1/matches/live/urls')
            published = next((item for item in urls if item.get('match_id') == match_id), None)
            if published:
                url = published['broadcast_url']
            else:
                cooldown = self.cooldown()
                if cooldown:
                    raise ApiError('Public spectate quota is cooling down; use an existing broadcast URL or wait',
                                   429, cooldown['retry_at'])
                # Resolve ONCE, then share this URL with both streams. No parallel spectate retries.
                url = self.get(f'/v1/matches/{match_id}/live/url', spectate=True)['broadcast_url']
            url = check_broadcast_url(url, match_id)
            cache[str(match_id)] = {'url': url, 'saved_at': time.time()}
            self.cache_path.write_text(json.dumps(cache, indent=2))
            return url

    def tick_rate(self, broadcast_url, stop=None, wait_seconds=45):
        stop = stop or threading.Event()
        deadline = time.monotonic() + wait_seconds
        while not stop.is_set():
            response = self.session.get(check_broadcast_url(broadcast_url) + '/sync', timeout=(12, 20))
            if response.status_code in (404, 405, 502, 503, 504) and time.monotonic() < deadline:
                if stop.wait(2):
                    break
                continue
            if response.status_code >= 400:
                raise ApiError('The Valve broadcast relay is not ready or is unavailable', response.status_code)
            data = response.json()
            rate = data.get('tps')
            if not isinstance(rate, (int, float)) or rate <= 0 or rate > 256:
                raise ApiError('Broadcast did not return a valid tick rate')
            return rate, data
        raise ApiError('Connection stopped while waiting for the broadcast relay')

    def fetch_demo_schema(self, match_id=None, broadcast_url=None):
        """Fetch /v1/matches/demo/schema once on connect; returns None cleanly if unavailable.

        Live connections supply ``broadcast_url`` and query the global schema without
        ``match_id`` or ``broadcast_url`` params because ongoing matches have no completed
        replay and match-specific params can stall or fail. Non-live callers that omit
        ``broadcast_url`` preserve match-specific ``match_id`` lookup.
        """
        is_live_global = bool(broadcast_url and str(broadcast_url).strip())
        params = {}
        if not is_live_global and match_id is not None:
            params['match_id'] = int(match_id)
        requested_match_id = int(match_id) if match_id is not None else None

        def record_meta(ok, http_status=None, error=None):
            meta = {
                'schema_scope': 'global' if not params else 'match',
                'requested_match_id': requested_match_id,
                'used_query_params': bool(params),
                'http_status': http_status,
                'ok': ok,
                'field_availability_validated_by': 'received_rows',
            }
            if error is not None:
                meta['error'] = error
            self.last_schema_meta = meta

        try:
            response = self.session.get(
                BASE + '/v1/matches/demo/schema',
                params=params or None,
                headers=self.headers,
                timeout=(8, 25),
            )
            if response.status_code >= 400:
                record_meta(False, http_status=response.status_code)
                return None
            payload = response.json()
            record_meta(True, http_status=response.status_code)
            return payload
        except (requests.RequestException, ValueError) as exc:
            record_meta(False, error=str(exc))
            return None

    def stream(self, kind, broadcast_url, stop, query=None):
        sql_query = query or QUERIES[kind]
        last_semantic = {}
        for attempt in range(3):
            if stop.is_set():
                return
            try:
                with self.session.get(BASE + '/v1/matches/demo/live/query',
                                      params={'broadcast_url': broadcast_url, 'query': sql_query},
                                      headers={**self.headers, 'Accept': 'text/event-stream'},
                                      stream=True, timeout=(12, 50)) as response:
                    if response.status_code >= 400:
                        raise self.response_error(response)
                    yield {'event': 'connection', 'data': {'kind': kind, 'attempt': attempt}}
                    retryable = False
                    # Read HTTP chunks as they arrive: fixed-size buffers delay sparse
                    # clock rows; byte-at-a-time iteration bottlenecks dense player rows.
                    for event, text in sse_events(response.iter_lines(chunk_size=None), stop):
                        try:
                            payload = json.loads(text)
                        except ValueError as error:
                            raise ApiError('Provider sent invalid JSON in the event stream') from error
                        if event == 'message' and isinstance(payload, dict):
                            delta_type = payload.get('delta_type')
                            eidx = payload.get('entity_index')
                            if delta_type in ('delete', 'leave'):
                                last_semantic.pop(eidx, None)
                            elif kind in ('players', 'pawn'):
                                semantic_sig = {
                                    key: payload[key] for key in _SEMANTIC_CHANGE_KEYS if key in payload
                                }
                                if delta_type == 'create':
                                    last_semantic[eidx] = semantic_sig
                                elif delta_type == 'update':
                                    prev_sig = last_semantic.get(eidx)
                                    has_semantic_change = bool(semantic_sig) and (
                                        prev_sig is None or any(prev_sig.get(k) != v for k, v in semantic_sig.items())
                                    )
                                    if semantic_sig:
                                        last_semantic[eidx] = {**(prev_sig or {}), **semantic_sig}
                                    # Only sample unchanged economy ticks locally; never drop semantic
                                    # death, respawn, alive, inventory, or connection transitions.
                                    if (not has_semantic_change
                                            and isinstance(payload.get('tick'), int)
                                            and payload['tick'] % 8):
                                        continue
                        yield {'event': event, 'data': payload}
                        if event == 'error':
                            status = payload.get('status')
                            if status not in (502, 503, 504):
                                return
                            retryable = True
                            break
                        if event == 'end':
                            return
                    if not retryable:
                        # Unexpected EOF is a transport interruption, not proof the match ended.
                        yield {'event': 'interrupted', 'data': {'message': 'Stream closed without an end event'}}
            except (requests.RequestException, ApiError) as error:
                status = getattr(error, 'status', None)
                yield {'event': 'transport_error', 'data': {'message': str(error), 'status': status,
                                                           'retry_at': getattr(error, 'retry_at', None)}}
                if status == 429 or (status and 400 <= status < 500):
                    return
            if attempt < 2 and not stop.wait(3 * (attempt + 1)):
                yield {'event': 'reconnecting', 'data': {'attempt': attempt + 1}}
        yield {'event': 'error', 'data': {'error': 'Live stream could not stay connected after bounded retries'}}
