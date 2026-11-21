"""Outcome-only verification. Nothing here supplies predictor features."""
import copy
from datetime import datetime
import hashlib
import json
import math
import time

import requests

from .api import PROJECT, utc_now
from .objectives_live import CombinedBudgetObjectiveStream, _COMBINED_BUDGET_LOCK, _read_bounded_bytes
from .state import CUTOFFS
from .teams import localize_prediction
from .v2.budget import atomic_write_json, parse_retry_after


class WinnerChecks:
    def __init__(self):
        self.candidates = {}
        self.continuous = {}
        self.finished = False

    def observe(self, prediction, observed):
        if self.finished or observed is None:
            return
        for cutoff in CUTOFFS:
            if cutoff in self.continuous:
                continue
            if prediction.get('available') and prediction.get('observed_seconds') is not None:
                at = float(prediction['observed_seconds'])
                p = prediction.get('prob_team_a')
                if (p is not None and math.isfinite(p) and 0 <= p <= 1
                        and 0 <= cutoff - at <= 5 and at <= observed):
                    old = self.candidates.get(cutoff)
                    if old is None or at >= old['observed_seconds']:
                        self.candidates[cutoff] = {
                            'predicted_side': 'team_a' if p >= .5 else 'team_b',
                            'observed_seconds': at, 'score_team_a': p, 'threshold': .5,
                            'model_version': prediction.get('model_version'), 'issued_at_utc': utc_now(),
                        }
            if observed >= cutoff:
                self.continuous[cutoff] = copy.deepcopy(self.candidates.get(cutoff))

    def finish(self):
        self.finished = True
        for cutoff in CUTOFFS:
            self.continuous.setdefault(cutoff, None)

    def rows(self, checkpoints, result, observed=None, terminal=False):
        rows = []
        for cutoff in CUTOFFS:
            for kind, prediction in [('ict324', checkpoints.get(cutoff)),
                                     ('continuous', self.continuous.get(cutoff))]:
                call = localize_prediction(prediction) if prediction else None
                passed = terminal or (observed is not None and observed >= cutoff)
                side = call.get('predicted_side') if call else None
                status = ('not_captured' if passed else 'pending') if not side else 'awaiting_result'
                if side and result.get('status') == 'verified':
                    status = 'correct' if side == result['winner_side'] else 'incorrect'
                rows.append({'cutoff_seconds': cutoff, 'predictor': kind, 'prediction': call, 'status': status})
        return rows


def recorded_result(match_id, fixture, *, replay=None, fixture_sha256=None):
    """Verify a hash-bound fixed demo or a canonical saved development source."""
    try:
        fixture_sha256 = fixture_sha256 or hashlib.sha256(fixture.read_bytes()).hexdigest()
    except OSError:
        return None
    directory = (PROJECT / 'live-v2/cohort-500/matches').resolve()
    if fixture.resolve().parent == directory and fixture.stem == str(match_id):
        try:
            replay = replay if replay is not None else json.loads(fixture.read_bytes())
            meta = replay['metadata']
            if (replay.get('match_id') != match_id or replay.get('semantics_status') != 'verified'
                    or replay.get('gold_is_verified_unspent') is not True or meta.get('not_scored') is not False
                    or meta.get('game_mode') != 'Normal' or meta.get('match_mode') != 'Ranked'):
                return None
            result = validate_result_rows([{
                'match_id': meta.get('match_id'), 'start_time': meta.get('start_time_utc'),
                'duration_s': meta.get('duration_s'), 'winning_team': meta.get('winning_team'),
                'match_outcome': meta.get('match_outcome'),
            }], match_id)
            if result is None or meta.get('team_a_win') != int(result['winner_side'] == 'team_a'):
                return None
            result.update(source='Saved development recording metadata', source_sha256=fixture_sha256)
            return result
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
    path = PROJECT / 'examples/recorded-results.json'
    try:
        item = json.loads(path.read_bytes()).get(str(match_id))
        if (not item or item['fixture_sha256'] != fixture_sha256
                or item['winner_side'] not in ('team_a', 'team_b')):
            return None
        return {'status': 'verified', 'winner_side': item['winner_side'],
                'source': item['source'], 'source_sha256': item['source_sha256'], 'verified_at_utc': utc_now()}
    except (OSError, ValueError, KeyError):
        return None


def validate_result_rows(rows, match_id, now=None):
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    r = rows[0]
    if (type(r.get('match_id')) is not int or r.get('match_id') != match_id or r.get('match_outcome') != 'TeamWin'
            or r.get('winning_team') not in ('Team0', 'Team1')):
        return None
    try:
        started = datetime.fromisoformat(r['start_time'].replace('Z', '+00:00'))
        duration = float(r['duration_s'])
        if started.tzinfo is None or not math.isfinite(duration) or duration <= 0:
            return None
        if started.timestamp() + duration > (time.time() if now is None else now):
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return {'status': 'verified', 'winner_side': 'team_a' if r['winning_team'] == 'Team0' else 'team_b',
            'source': 'Provider completed-match SQL metadata', 'verified_at_utc': utc_now(),
            'metadata': {k: r[k] for k in ('match_id', 'start_time', 'duration_s', 'winning_team', 'match_outcome')},
            'source_sha256': hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()}


class MatchResultClient:
    """Small, bounded SQL requests using the existing combined API/browser cap."""
    def __init__(self, api_key='', guard=None):
        self.guard = guard or CombinedBudgetObjectiveStream(api_key=api_key, session_max_bytes=8_388_608)
        self.retry_at = 0
        self.cache = {}

    def lookup(self, match_id):
        if match_id in self.cache:
            return copy.deepcopy(self.cache[match_id])
        if time.time() < self.retry_at:
            raise ValueError('Result provider is cooling down; try again after the retry time.')
        g = self.guard
        url = g.api_base + '/v1/sql'
        # Reserve before opening any response. The same cross-process browser lock
        # and API ledger used by objective SSE protect the combined incoming cap.
        with _COMBINED_BUDGET_LOCK:
            with g._acquire_browser_lock():
                if g._same_api_ledger_as_browser_budget() and not g.ledger.ledger_path.exists():
                    atomic_write_json(g.ledger.ledger_path, g.ledger.summary())
                allowance = min(65_536, g.combined_remaining_bytes(), g.session_max_bytes - g.used_bytes)
                if allowance < 1:
                    raise ValueError('Result lookup stopped: download budget exhausted.')
                reservation = g.ledger.reserve(category='match_result_lookup', url=url,
                                               requested_bytes=allowance, min_bytes=1)
        data = b''
        charged_bytes = 0
        response = None
        status = 'transport_error'
        http_status = None
        try:
            sql = ('SELECT DISTINCT match_id, start_time, duration_s, winning_team, match_outcome '
                   f'FROM match_player WHERE match_id = {int(match_id)} LIMIT 2')
            headers = {'Accept': 'application/json', 'Accept-Encoding': 'identity'}
            if g.api_key:
                headers['X-API-KEY'] = g.api_key
            response = g.session.get(url, params={'query': sql, 'format': 'json'},
                                     headers=headers, stream=True, allow_redirects=False, timeout=(5, 10))
            http_status = int(response.status_code)
            # Account each consumed block even if a later read or JSON parse fails.
            chunks = []
            while len(data) < reservation.reserved_bytes:
                read_limit = min(4096, reservation.reserved_bytes - len(data))
                try:
                    chunk = _read_bounded_bytes(response, read_limit)
                except Exception:
                    # A failing read may consume bytes without returning them.
                    # Charge its entire bounded allowance conservatively.
                    charged_bytes += read_limit
                    raise
                charged_bytes += len(chunk)
                if not chunk:
                    break
                chunks.append(chunk)
                data = b''.join(chunks)
            if http_status == 429:
                body_wait = None
                try:
                    body = json.loads(data)
                    body_wait = body.get('next_request_in')
                    if isinstance(body.get('error'), dict):
                        body_wait = body['error'].get('next_request_in', body_wait)
                except (ValueError, AttributeError):
                    pass
                self.retry_at = time.time() + max(60, parse_retry_after(response.headers.get('Retry-After'), body_wait))
                status = 'rate_limited'
                raise ValueError('Result provider rate limited the lookup. No result has been verified.')
            if http_status != 200:
                raise ValueError('Result provider unavailable. No result has been verified.')
            if len(data) >= reservation.reserved_bytes:
                raise ValueError('Result response reached its byte limit; result remains unverified.')
            rows = json.loads(data)
            result = validate_result_rows(rows, match_id)
            status = 'ok'
            if result:
                self.cache[match_id] = result
            return result
        except requests.RequestException as exc:
            raise ValueError('Result provider connection failed; result remains unverified.') from exc
        finally:
            g.used_bytes += charged_bytes
            g.ledger.settle(reservation, status=status, decoded_bytes=charged_bytes, http_status=http_status)
            if response is not None:
                response.close()
