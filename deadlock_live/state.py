"""Reconstruct complete player states and causal research checkpoints."""
from collections import deque
import copy
import math

SIDES = {2: 'team_a', 3: 'team_b'}
CORE = ('souls', 'kills', 'deaths', 'assists')
CUTOFFS = (540, 900, 1200)
# The ICT 324 metadata grid is 3,6,9,12,15,20 minutes, not a one-second grid.
PRIOR_SECONDS = {540: 360, 900: 720, 1200: 900}
CAPTURE_SECONDS = tuple(sorted(set(CUTOFFS) | set(PRIOR_SECONDS.values())))


def slot_number(value):
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        # Hosted Arrow Binary values are hex-encoded little-endian strong typedefs.
        try:
            return int.from_bytes(bytes.fromhex(value), 'little')
        except ValueError:
            return int(value)
    raise ValueError('Missing or invalid lobby slot')


def validate_players(players):
    if len(players) != 12:
        raise ValueError(f'Need 12 players; have {len(players)}')
    if len({p['slot'] for p in players}) != 12:
        raise ValueError('Player slots are duplicated')
    for team in SIDES:
        if sum(p['team'] == team for p in players) != 6:
            raise ValueError('Need six players on each team')
    for player in players:
        if player['team'] not in SIDES:
            raise ValueError('Unexpected player team')
        if not all(type(player.get(field)) is int and player[field] >= 0 for field in CORE):
            raise ValueError('A player has incomplete or invalid core statistics')


def feature_row(snapshot, earlier=None):
    players = snapshot['players']
    validate_players(players)
    earlier_by_slot = {}
    if earlier:
        validate_players(earlier['players'])
        earlier_by_slot = {p['slot']: p for p in earlier['players']}
        interval = snapshot['observed_seconds'] - earlier['observed_seconds']
        if interval <= 0:
            raise ValueError('Growth requires an earlier observation')
    row = {}
    for team, side in SIDES.items():
        roster = sorted((p for p in players if p['team'] == team), key=lambda p: (-p['souls'], p['slot']))
        for field in CORE:
            row[f'{side}_{field}'] = sum(p[field] for p in roster)
        total = row[f'{side}_souls']
        row[f'{side}_soul_spread'] = roster[0]['souls'] - roster[-1]['souls']
        for rank, player in enumerate(roster, 1):
            prefix = f'{side}_rank_{rank}'
            row[f'{prefix}_souls'] = player['souls']
            row[f'{prefix}_soul_share'] = round(player['souls'] / total, 8) if total else None
            previous = earlier_by_slot.get(player['slot'])
            if previous and previous['team'] != player['team']:
                raise ValueError('A player changed teams between growth observations')
            row[f'{prefix}_soul_growth_per_minute'] = (
                round((player['souls'] - previous['souls']) * 60 / interval, 6) if previous else None)
    for field in CORE:
        row[f'{field}_difference'] = row[f'team_a_{field}'] - row[f'team_b_{field}']
    return row


class MatchState:
    """Commit full tick batches; checkpoints never use observations after a cutoff."""

    def __init__(self, match_id, tick_rate=64, max_checkpoint_lag=1.0,
                 recent_sample_interval=5.0, max_recent_snapshots=120):
        self.match_id = match_id
        self.tick_rate = tick_rate
        self.max_checkpoint_lag = max_checkpoint_lag
        self.recent_sample_interval = float(recent_sample_interval)
        self.players = {}
        self.clock_history = []
        self.pending_tick = None
        self.latest = None
        self.checkpoints = {}
        self.missed = {}
        self.recent_snapshots = deque(maxlen=max_recent_snapshots)
        self.processed_tick = -1
        self.generation = 0

    def reset_stream(self):
        # Keep already frozen checkpoints, but never mix old player state into a reconnect.
        self.players.clear()
        self.clock_history.clear()
        self.pending_tick = None
        self.processed_tick = -1
        self.latest = None
        self.generation += 1

    def apply(self, kind, row):
        tick = row.get('tick')
        if type(tick) is not int:
            raise ValueError('Stream row is missing an integer tick')
        if kind == 'clock':
            previous = self.clock_history[-1] if self.clock_history else {}
            if previous and tick < previous['tick']:
                return
            merged = {**previous, **{k: v for k, v in row.items() if v is not None}}
            self.clock_history.append(merged)
            # Clock fields change infrequently; keep their history for cross-stream alignment.
            self.clock_history = self.clock_history[-1000:]
            return
        if kind != 'players':
            raise ValueError('Unknown stream kind')
        if self.pending_tick is not None and tick < self.pending_tick:
            return
        if self.pending_tick is not None and tick > self.pending_tick:
            self.commit()
        self.pending_tick = tick
        index = row.get('entity_index')
        if type(index) is not int:
            raise ValueError('Player row is missing an entity index')
        if row.get('delta_type') in ('delete', 'leave'):
            self.players.pop(index, None)
            return
        if row.get('delta_type') == 'create':
            self.players[index] = {}
        player = self.players.setdefault(index, {})
        player.update({k: v for k, v in row.items() if v is not None})

    def _elapsed(self, tick):
        rules = next((r for r in reversed(self.clock_history) if r['tick'] <= tick), None)
        if not rules or rules.get('game_start_time') is None:
            return None
        effective_tick = tick
        if rules.get('paused') or rules.get('server_paused'):
            start = rules.get('pause_start_tick', 0)
            if start > 0:
                effective_tick = min(tick, start)
        # Same formula used by the maintained live-events visitor.
        return (effective_tick - rules.get('total_paused_ticks', 0)) / self.tick_rate - rules['game_start_time']

    def commit(self):
        tick = self.pending_tick
        if tick is None or tick <= self.processed_tick:
            return
        self.processed_tick = tick
        elapsed = self._elapsed(tick)
        if elapsed is None or elapsed < 0:
            return
        roster = []
        for index, player in self.players.items():
            if player.get('team') not in SIDES or not player.get('hero_id'):
                continue
            try:
                roster.append({'slot': slot_number(player.get('lobby_slot')), 'entity_index': index,
                               'team': player['team'], 'hero_id': player['hero_id'],
                               **{field: player.get(field) for field in CORE}})
            except (ValueError, TypeError):
                return
        try:
            validate_players(roster)
        except ValueError:
            return
        snapshot = {'match_id': self.match_id, 'tick': tick, 'observed_seconds': round(elapsed, 6),
                    'players': sorted(roster, key=lambda p: p['slot']), 'generation': self.generation}
        # Freeze the last complete frame at or before each checkpoint. Only freeze after the
        # clock crosses it, so later data can never be mistaken for a historical observation.
        for target in CAPTURE_SECONDS:
            if target in self.checkpoints or target in self.missed or elapsed <= target:
                continue
            before = self.latest
            if before and before['observed_seconds'] <= target:
                lag = target - before['observed_seconds']
                if lag <= self.max_checkpoint_lag:
                    self.checkpoints[target] = {**copy.deepcopy(before), 'cutoff_seconds': target,
                                                'lag_seconds': round(lag, 6), 'exact': lag < 1e-6}
                    continue
            self.missed[target] = 'No complete observation within one second before this cutoff'
        self.latest = snapshot
        if (not self.recent_snapshots
                or (snapshot['observed_seconds'] >= self.recent_snapshots[-1]['observed_seconds']
                    and round(snapshot['observed_seconds'] - self.recent_snapshots[-1]['observed_seconds'], 6)
                    >= self.recent_sample_interval)):
            self.recent_snapshots.append(copy.deepcopy(snapshot))

    def snapshot_before(self, current_seconds, lookback_seconds=180.0, max_tolerance_seconds=5.0):
        """Return the newest complete snapshot at/before (current - lookback) within max_tolerance_seconds.

        Never returns future data or snapshots after (current - lookback). Returns None if coverage is absent.
        """
        if isinstance(current_seconds, bool) or not isinstance(current_seconds, (int, float)):
            return None
        current_val = float(current_seconds)
        if not math.isfinite(current_val):
            return None
        lookback = float(lookback_seconds)
        if current_val < lookback:
            return None
        tolerance = float(max_tolerance_seconds)
        best = None
        for snap in self.recent_snapshots:
            obs = snap.get('observed_seconds')
            if isinstance(obs, bool) or not isinstance(obs, (int, float)) or not math.isfinite(obs):
                continue
            obs_val = float(obs)
            if obs_val > current_val:
                continue
            dt = round(current_val - obs_val, 6)
            if lookback <= dt <= lookback + tolerance:
                if best is None or obs_val > best['observed_seconds']:
                    best = snap
        return copy.deepcopy(best) if best is not None else None

    def checkpoint_features(self, cutoff):
        if cutoff not in self.checkpoints:
            raise ValueError('The requested checkpoint was not captured')
        snapshot = self.checkpoints[cutoff]
        previous = self.checkpoints.get(PRIOR_SECONDS[cutoff])
        if cutoff == 1200 and previous is None:
            raise ValueError('The 20-minute primary model needs the captured 15-minute soul observation')
        # Keep the research-grid targets and the real elapsed interval when a live
        # sample falls slightly before its target. Actual time and lag stay explicit.
        return feature_row(snapshot, previous)
