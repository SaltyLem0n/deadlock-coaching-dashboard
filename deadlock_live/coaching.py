"""Explainable coaching engine, role assignments, and 12-minute comeback model scoring."""
import hashlib
import json
import math
from pathlib import Path

import joblib
import pandas as pd
from .shared import model_folder

from .core_items import (
    ItemCatalog,
    evaluate_player_core_items,
    summarize_team_core_items,
)
from .state import SIDES, validate_players
from .teams import (
    TEAM_NAMES,
    localize_prediction,
    opponent_side,
    team_display_map,
)
from .tower_health import TowerCueEngine

PROJECT = Path(__file__).resolve().parents[1]

TREND_LOOKBACK_SECONDS = 180.0
TREND_MAX_TOLERANCE_SECONDS = 5.0
CHECKPOINT_MAX_LAG_SECONDS = 1.0

# Five original IDs first (order is stable), then the nine added in live v2 (14 total).
ROLE_TAGS = (
    'm1_carry',
    'spirit_damage',
    'initiator',
    'support',
    'split_pusher',
    'frontline',
    'healer',
    'peel',
    'crowd_control',
    'assassin_flanker',
    'poke',
    'wave_clear',
    'objective_damage',
    'roamer',
)

ROLE_LABELS = {
    'm1_carry': 'M1 Carry',
    'spirit_damage': 'Spirit Damage',
    'initiator': 'Initiator',
    'support': 'Support',
    'split_pusher': 'Split Pusher',
    'frontline': 'Frontline',
    'healer': 'Healer',
    'peel': 'Peel',
    'crowd_control': 'Crowd Control',
    'assassin_flanker': 'Assassin/Flanker',
    'poke': 'Poke',
    'wave_clear': 'Wave Clear',
    'objective_damage': 'Objective Damage',
    'roamer': 'Roamer',
}

# Plain-language coach tags used by the searchable chooser. They describe how the coach wants the
# hero used in the playbook, never an inferred hero class, soul rank, or machine-learning input.
ROLE_DESCRIPTIONS = {
    'm1_carry': 'Primary weapon-damage farmer the economy call protects.',
    'spirit_damage': 'Ability-damage follow-up in confirmed fights.',
    'initiator': 'Opens a confirmed engage.',
    'support': 'Covers exits and flanking approaches.',
    'split_pusher': 'Pressures the opposite lane for map trades.',
    'frontline': 'Takes the front position and can open or hold a confirmed engage.',
    'healer': 'Sustains teammates during a confirmed fight.',
    'peel': 'Protects the carry and damage dealers from dives.',
    'crowd_control': 'Locks down a confirmed isolated target.',
    'assassin_flanker': 'Flanks or bursts a confirmed isolated target.',
    'poke': 'Applies ranged pressure before or between engages.',
    'wave_clear': 'Clears lane waves and camps to speed up farm and pushes.',
    'objective_damage': 'Adds damage on Guardians or Walkers once the coach confirms it is safe.',
    'roamer': 'Rotates between lanes to create or check numbers.',
}


def role_catalog():
    """Ordered role definitions (id, label, description) for the chooser payload."""
    return [{'id': tag, 'label': ROLE_LABELS[tag], 'description': ROLE_DESCRIPTIONS[tag]} for tag in ROLE_TAGS]

OBSERVED_SCOPE = (
    'Observed in feed: team and player souls, cumulative match kills/deaths/assists, '
    'and soul-gap change when a complete 180–185s prior snapshot exists. '
    'Verified life, respawn, owned items and unspent souls appear when the feed supplies them.'
)
UNOBSERVED_SCOPE = (
    'Not observed in feed (coach must confirm in-game): hero positions, Guardians/Walkers/objectives, '
    'lane wave locations, intended future item builds, ability cooldowns, and enemy rotations.'
)


def _format_clock(seconds):
    if seconds is None or isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds):
        return '—:—'
    total = max(0, int(seconds))
    return f'{total // 60}:{total % 60:02d}'


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ComebackModel:
    """Loads the frozen ICT 336 12-minute comeback model (model/comeback_pipeline.joblib)."""

    def __init__(self, model_dir=None):
        self.folder = Path(model_dir) if model_dir is not None else model_folder('comeback', PROJECT / 'model')
        self.info_path = self.folder / 'model_info.json'
        self.pipeline_path = self.folder / 'comeback_pipeline.joblib'
        self.load_error = None
        self.info = None
        self.pipeline = None
        try:
            if self.info_path.exists():
                self.info = json.loads(self.info_path.read_bytes())
        except (OSError, ValueError) as error:
            self.load_error = f'Could not read 12:00 comeback model metadata: {error}'
        if self.pipeline_path.exists():
            expected_sha = self.info.get('model_sha256') if isinstance(self.info, dict) else None
            if expected_sha and _sha256(self.pipeline_path) != expected_sha:
                self.load_error = '12:00 comeback model artifact hash does not match model_info.json.'
            else:
                try:
                    self.pipeline = joblib.load(self.pipeline_path)
                except Exception as error:
                    self.load_error = f'Could not load 12:00 comeback pipeline: {error}'
        elif not self.load_error:
            self.load_error = '12:00 comeback model pipeline file is missing.'

    def verify(self):
        """Verify frozen 12:00 comeback artifact integrity without modifying any files."""
        if not self.info_path.exists() or not isinstance(self.info, dict):
            raise ValueError('Missing or unreadable model/model_info.json')
        if not self.pipeline_path.exists():
            raise ValueError('Missing model/comeback_pipeline.joblib')
        expected_sha = self.info.get('model_sha256')
        if not expected_sha or _sha256(self.pipeline_path) != expected_sha:
            raise ValueError('model/comeback_pipeline.joblib differs from model_info.json SHA-256')
        if self.pipeline is None:
            raise ValueError(self.load_error or '12:00 comeback pipeline failed to load')
        return self.info

    @staticmethod
    def _validate_snapshot(snap, cutoff_seconds, max_lag=CHECKPOINT_MAX_LAG_SECONDS):
        label = f'{cutoff_seconds // 60}:00'
        if not isinstance(snap, dict):
            return None, None, f'Missing {label} observation required for the 12:00 comeback model.'
        observed = snap.get('observed_seconds')
        if isinstance(observed, bool) or not isinstance(observed, (int, float)) or not math.isfinite(observed):
            return None, None, f'{label} observation is missing a valid observed_seconds timestamp.'
        obs_val = float(observed)
        if obs_val > cutoff_seconds:
            return None, None, (
                f'{label} observation occurred after the cutoff '
                f'({obs_val:.2f}s > {cutoff_seconds}s) and cannot be used.'
            )
        lag = round(float(cutoff_seconds) - obs_val, 6)
        if lag > float(max_lag):
            return None, None, (
                f'{label} observation was captured {lag:.2f}s before the cutoff '
                f'(exceeds {float(max_lag):.1f}s maximum).'
            )
        players = snap.get('players')
        if not isinstance(players, list):
            return None, None, f'{label} observation is missing complete player data.'
        try:
            validate_players(players)
        except ValueError as error:
            return None, None, f'{label} observation has an incomplete or invalid roster: {error}.'
        return players, obs_val, None

    def unavailable(self, reason, status='unavailable', observed_720=None, observed_540=None, soul_deficit=None):
        """Return an explicit unavailable or not_applicable 12:00 comeback model result."""
        threshold = float(self.info.get('classification_threshold', 0.5)) if isinstance(self.info, dict) else 0.5
        brier = self.info['model']['brier'] if isinstance(self.info, dict) and 'model' in self.info else 0.2165
        auc = self.info['model']['roc_auc'] if isinstance(self.info, dict) and 'model' in self.info else 0.720
        return {
            'status': status,
            'available': False,
            'reason': reason,
            'unavailable_reason': reason,
            'checkpoint_seconds': 720,
            'observed_seconds': observed_720,
            'observed_540_seconds': observed_540,
            'lag_seconds': round(720.0 - observed_720, 6) if observed_720 is not None else None,
            'lag_540_seconds': round(540.0 - observed_540, 6) if observed_540 is not None else None,
            'trailing_team': None,
            'leading_team': None,
            'trailing_side': None,
            'leading_side': None,
            'soul_deficit': soul_deficit,
            'previous_deficit_same_team': None,
            'deficit_change_3min': None,
            'lead_reversed': None,
            'comeback_probability': None,
            'threshold': threshold,
            'predicted_comeback': None,
            'model': 'Logistic Regression (12m Comeback)',
            'brier_test': brier,
            'roc_auc_test': auc,
        }

    def score_12m(self, snap_720, snap_540=None, max_lag=CHECKPOINT_MAX_LAG_SECONDS):
        """Evaluate the 12:00 comeback probability for whichever team trails on souls at 12:00.

        Requires valid, complete 9:00 (540s) and 12:00 (720s) observations observed at or within
        1.0s before each cutoff (never after). Missing or invalid history yields status='unavailable'
        with an explicit reason; tied souls at 12:00 yields status='not_applicable' without an
        invented 50% probability.
        """
        if self.pipeline is None:
            return self.unavailable(self.load_error or '12:00 comeback model pipeline is not loaded.')

        players_720, obs_720, err_720 = self._validate_snapshot(snap_720, 720, max_lag=max_lag)
        if err_720:
            return self.unavailable(err_720)

        players_540, obs_540, err_540 = self._validate_snapshot(snap_540, 540, max_lag=max_lag)
        if err_540:
            return self.unavailable(err_540, observed_720=obs_720)

        if (snap_720.get('match_id') is not None and snap_540.get('match_id') is not None
                and snap_720['match_id'] != snap_540['match_id']):
            return self.unavailable(
                '9:00 and 12:00 observations belong to different matches.',
                observed_720=obs_720,
                observed_540=obs_540,
            )

        souls_a = sum(p['souls'] for p in players_720 if p['team'] == 2)
        souls_b = sum(p['souls'] for p in players_720 if p['team'] == 3)
        if souls_a == souls_b:
            return self.unavailable(
                'Teams are tied on souls at 12:00; the trailing-team comeback model is not applicable.',
                status='not_applicable',
                observed_720=obs_720,
                observed_540=obs_540,
                soul_deficit=0,
            )

        trailing_num = 2 if souls_a < souls_b else 3
        leading_num = 3 if trailing_num == 2 else 2
        deficit_720 = abs(souls_a - souls_b)

        # Keep the 12:00 trailing team fixed at 9:00; negative earlier_deficit reflects a lead reversal.
        earlier_trailing = sum(p['souls'] for p in players_540 if p['team'] == trailing_num)
        earlier_leading = sum(p['souls'] for p in players_540 if p['team'] == leading_num)
        earlier_deficit = earlier_leading - earlier_trailing
        deficit_change = deficit_720 - earlier_deficit

        frame = pd.DataFrame([{
            'soul_deficit': float(deficit_720),
            'deficit_change_3min': float(deficit_change),
        }])
        prob = float(self.pipeline.predict_proba(frame)[0, 1])
        threshold = float(self.info.get('classification_threshold', 0.5)) if isinstance(self.info, dict) else 0.5
        brier = self.info['model']['brier'] if isinstance(self.info, dict) and 'model' in self.info else 0.2165
        auc = self.info['model']['roc_auc'] if isinstance(self.info, dict) and 'model' in self.info else 0.720
        return {
            'status': 'available',
            'available': True,
            'reason': None,
            'unavailable_reason': None,
            'checkpoint_seconds': 720,
            'observed_seconds': obs_720,
            'observed_540_seconds': obs_540,
            'lag_seconds': round(720.0 - obs_720, 6),
            'lag_540_seconds': round(540.0 - obs_540, 6),
            'trailing_team': TEAM_NAMES[SIDES[trailing_num]],
            'leading_team': TEAM_NAMES[SIDES[leading_num]],
            'trailing_side': SIDES[trailing_num],
            'leading_side': SIDES[leading_num],
            'soul_deficit': int(deficit_720),
            'previous_deficit_same_team': int(earlier_deficit),
            'deficit_change_3min': int(deficit_change),
            'lead_reversed': bool(earlier_deficit < 0),
            'comeback_probability': prob,
            'threshold': threshold,
            'predicted_comeback': bool(prob >= threshold),
            'model': 'Logistic Regression (12m Comeback)',
            'brier_test': brier,
            'roc_auc_test': auc,
        }


def sanitize_role_assignments(raw_roles):
    """Validate and normalize slot -> sorted list of valid non-exclusive role tags."""
    cleaned = {}
    if not isinstance(raw_roles, dict):
        return cleaned
    for key, tags in raw_roles.items():
        try:
            slot = int(key)
        except (ValueError, TypeError):
            continue
        if slot < 0 or slot > 20 or not isinstance(tags, list):
            continue
        valid = [str(t) for t in tags if str(t) in ROLE_TAGS]
        cleaned[slot] = sorted(set(valid), key=ROLE_TAGS.index)
    return cleaned


def _hero_name(player, catalog):
    if not player:
        return 'Unassigned'
    hid = str(player.get('hero_id', ''))
    name = catalog.get(hid) or catalog.get(player.get('hero_id'))
    return name or f"Hero {player.get('hero_id', '?')}"


def _validate_trend_pair(current_snapshot, earlier_snapshot):
    """Verify earlier_snapshot is a valid complete observation 180–185s before current_snapshot."""
    current_obs = current_snapshot.get('observed_seconds')
    if isinstance(current_obs, bool) or not isinstance(current_obs, (int, float)) or not math.isfinite(current_obs):
        return None, None, 'Current observation timestamp is unavailable.'
    current_val = float(current_obs)
    if current_val < TREND_LOOKBACK_SECONDS:
        return None, None, 'Fewer than 3 minutes of match time have elapsed.'
    if not isinstance(earlier_snapshot, dict) or not earlier_snapshot.get('players'):
        return None, None, 'No complete snapshot was captured 180–185s earlier.'
    earlier_obs = earlier_snapshot.get('observed_seconds')
    if isinstance(earlier_obs, bool) or not isinstance(earlier_obs, (int, float)) or not math.isfinite(earlier_obs):
        return None, None, 'Earlier snapshot timestamp is invalid.'
    earlier_val = float(earlier_obs)
    if earlier_val > current_val:
        return None, None, 'Rejected future observation for 3-minute trend calculation.'
    if (current_snapshot.get('match_id') is not None and earlier_snapshot.get('match_id') is not None
            and current_snapshot['match_id'] != earlier_snapshot['match_id']):
        return None, None, 'Earlier snapshot belongs to a different match.'
    dt = round(current_val - earlier_val, 6)
    max_interval = TREND_LOOKBACK_SECONDS + TREND_MAX_TOLERANCE_SECONDS
    if dt < TREND_LOOKBACK_SECONDS or dt > max_interval:
        return None, None, (
            f'Available earlier snapshot is {dt:.1f}s prior (outside the required '
            f'{int(TREND_LOOKBACK_SECONDS)}–{int(max_interval)}s window).'
        )
    try:
        validate_players(earlier_snapshot['players'])
    except ValueError:
        return None, None, 'Earlier snapshot has an incomplete or invalid player roster.'
    return earlier_val, dt, None


def _suppression_details(mode, status, stale):
    if mode == 'recorded':
        return False, 'recorded', None
    if status == 'stopped':
        return True, 'stopped', 'Live collection is stopped; displayed numbers are historical and active calls are suppressed.'
    if status in ('error', 'rate_limited'):
        return True, status, 'Live feed is in an error or rate-limited state; displayed numbers are historical and active calls are suppressed.'
    if status == 'reconnecting':
        return True, 'reconnecting', 'Live feed is reconnecting; displayed numbers are historical and active calls are suppressed.'
    if status == 'ended':
        return True, 'ended', 'Live broadcast has ended; displayed numbers are historical and active calls are suppressed.'
    if stale or status == 'stale':
        return True, 'stale', 'Live feed is stale (no player update for over 20 seconds); displayed numbers are historical and active calls are suppressed.'
    if mode == 'live':
        return False, 'live', None
    return False, status or 'idle', None


def _format_role_group(members, role_label):
    if not members:
        return f'{role_label}: Unassigned'
    names = ', '.join(m['hero'] for m in members)
    return f'{names} ({role_label})'


def _format_role_groups(pairs, empty_label):
    """Join the assigned (members, label) groups; show ``<empty_label>: Unassigned`` if none."""
    parts = [_format_role_group(members, label) for members, label in pairs if members]
    return ' + '.join(parts) if parts else f'{empty_label}: Unassigned'


def _extra_role_text(pairs):
    """' + Hero (Label)' for each optional role that is actually assigned; empty otherwise."""
    return ''.join(f' + {_format_role_group(members, label)}' for members, label in pairs if members)


def _names(members):
    return ', '.join(dict.fromkeys(m['hero'] for m in members))


# Roles each playbook call actually consumes (assignments change the action, not just the label).
PLAY_ROLE_IDS = {
    'recover_economy': ('m1_carry', 'support', 'peel', 'wave_clear'),
    'trade_map_pressure': ('split_pusher', 'support', 'roamer', 'peel', 'objective_damage', 'wave_clear'),
    'fight_with_advantage': (
        'initiator', 'frontline', 'spirit_damage', 'm1_carry', 'assassin_flanker',
        'crowd_control', 'poke', 'healer', 'peel', 'support', 'roamer',
    ),
}


_DEFAULT_ITEM_CATALOG = ItemCatalog()


def _valid_nonneg_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val < 0:
        return None
    return round(val, 1)


def _normalize_tier_counts(raw_tier_counts):
    """Normalize a verified tier->count mapping without fabricating missing counts."""
    if not isinstance(raw_tier_counts, dict):
        return None
    normalized = {}
    for key, count in raw_tier_counts.items():
        if isinstance(key, bool) or isinstance(count, bool):
            return None
        try:
            tier = int(key)
        except (ValueError, TypeError):
            return None
        if tier <= 0 or type(count) is not int or count < 0:
            return None
        normalized[tier] = count
    return dict(sorted(normalized.items()))


def _summarize_player_inventory(player, core_eval, freshness, catalog=None):
    """Build a compact normalized inventory & unspent summary without fabricating unverified fields."""
    controller_stale = bool(isinstance(player, dict) and player.get('controller_stale') is True)
    inv = player.get('inventory') if isinstance(player, dict) else None
    raw_avail = inv.get('availability') if isinstance(inv, dict) else None
    raw_ids = inv.get('owned_item_ids') if isinstance(inv, dict) else None
    valid_ids = isinstance(raw_ids, list) and all(type(item_id) is int and item_id > 0 for item_id in raw_ids)

    if not isinstance(inv, dict):
        available = False
        availability = 'stale_disconnected' if controller_stale else 'unavailable'
    elif raw_avail is not None:
        availability = str(raw_avail)
        if availability == 'verified':
            if controller_stale:
                available = False
                availability = 'stale_disconnected'
            elif inv.get('available') is True and valid_ids:
                available = True
            else:
                available = False
                availability = 'inconsistent'
        else:
            available = False
    else:
        if controller_stale:
            available = False
            availability = 'stale_disconnected'
        elif inv.get('available') is True and valid_ids:
            available = True
            availability = 'verified'
        else:
            available = False
            availability = 'unavailable'

    unspent_avail = player.get('unspent_souls_availability') if isinstance(player, dict) else None
    if controller_stale or availability == 'stale_disconnected' or (unspent_avail is not None and unspent_avail != 'verified'):
        unspent_souls = None
        unspent_known = False
    else:
        unspent_souls = core_eval.get('unspent_souls')
        unspent_known = bool(core_eval.get('unspent_known'))

    is_stale = bool(freshness.get('stale') or freshness.get('historical_only')) if isinstance(freshness, dict) else bool(freshness)
    historical_only = bool(freshness.get('historical_only')) if isinstance(freshness, dict) else bool(freshness)

    if not available:
        return {
            'available': False,
            'availability': availability,
            'owned_item_ids': None,
            'owned_item_count': None,
            'owned_item_value': None,
            'tier_counts': None,
            'unknown_item_ids': [],
            'slot_positions_available': False,
            'unspent_souls': unspent_souls,
            'unspent_known': unspent_known,
            'stale': is_stale,
            'historical_only': historical_only,
        }

    owned_ids = list(raw_ids)
    raw_count = inv.get('owned_item_count')
    owned_item_count = raw_count if (type(raw_count) is int and raw_count >= 0) else len(owned_ids)

    catalog_ok = catalog is not None and getattr(catalog, 'available', False)
    raw_unknown = inv.get('unknown_item_ids')
    if isinstance(raw_unknown, list):
        unknown_ids = [item_id for item_id in raw_unknown if type(item_id) is int and item_id > 0]
    elif catalog_ok:
        unknown_ids = sorted({item_id for item_id in owned_ids if catalog.get_item(item_id) is None})
    else:
        unknown_ids = []

    if 'owned_item_value' in inv:
        raw_val = inv.get('owned_item_value')
        if type(raw_val) is int and raw_val >= 0:
            owned_item_value = raw_val
        elif not isinstance(raw_val, bool) and isinstance(raw_val, float) and math.isfinite(raw_val) and raw_val >= 0:
            owned_item_value = int(raw_val) if raw_val.is_integer() else round(raw_val, 1)
        else:
            owned_item_value = None
    elif catalog_ok and not unknown_ids:
        total_val = 0
        value_ok = True
        for item_id in owned_ids:
            cat_item = catalog.get_item(item_id)
            cost = cat_item.get('cost') if cat_item else None
            if isinstance(cost, bool) or not isinstance(cost, (int, float)) or not math.isfinite(cost) or cost < 0:
                value_ok = False
                break
            total_val += cost
        if value_ok:
            owned_item_value = int(total_val) if isinstance(total_val, int) or float(total_val).is_integer() else round(total_val, 1)
        else:
            owned_item_value = None
    else:
        owned_item_value = None

    if 'tier_counts' in inv:
        tier_counts = _normalize_tier_counts(inv.get('tier_counts'))
    elif catalog_ok and not unknown_ids:
        computed_tiers = {}
        tiers_ok = True
        for item_id in owned_ids:
            cat_item = catalog.get_item(item_id)
            tier = cat_item.get('item_tier') if cat_item else None
            if type(tier) is not int or tier <= 0:
                tiers_ok = False
                break
            computed_tiers[tier] = computed_tiers.get(tier, 0) + 1
        tier_counts = dict(sorted(computed_tiers.items())) if tiers_ok else None
    else:
        tier_counts = None

    return {
        'available': True,
        'availability': 'verified',
        'owned_item_ids': owned_ids,
        'owned_item_count': owned_item_count,
        'owned_item_value': owned_item_value,
        'tier_counts': tier_counts,
        'unknown_item_ids': unknown_ids,
        'slot_positions_available': bool(inv.get('slot_positions_available') is True),
        'unspent_souls': unspent_souls,
        'unspent_known': unspent_known,
        'stale': is_stale,
        'historical_only': historical_only,
    }


def _format_dead_list(members):
    parts = []
    for m in members:
        respawn = m.get('respawn_remaining_s')
        if respawn is not None:
            parts.append(f"{m['hero']} (dead, respawn {respawn:.0f}s)")
        else:
            parts.append(f"{m['hero']} (dead, respawn unknown)")
    return ', '.join(parts)


TEAM_READINESS_CLARIFICATION = (
    'Souls held by dead heroes represent temporarily unavailable combat economy while dead — '
    'these souls are not lost currency, no score penalty is manually applied, and readiness counts '
    'do not claim guaranteed power spikes or fixed outcome percentages.'
)


def _valid_finite_nonneg(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val < 0:
        return None
    return val


def _readiness_freshness_label(is_playback, is_historical, ready):
    if is_historical and is_playback:
        return 'Recorded · last observed (historical · not current)'
    if is_historical:
        return 'Last observed (historical · not current)'
    if is_playback:
        return 'Recorded (last observed · not live)' if ready else 'Recorded (waiting for complete frame)'
    if ready:
        return 'Live observed'
    return 'Waiting for match telemetry'


def _unavailable_side_readiness(side=None, team_num=None, player_count=0, distinct_valid_slots=0,
                                is_historical=False, is_playback=False, ready=False,
                                reason='Team readiness unavailable.'):
    return {
        'side': side if side in TEAM_NAMES else None,
        'team': TEAM_NAMES[side] if side in TEAM_NAMES else None,
        'live_team': team_num,
        'roster_size': 6,
        'player_count': int(player_count),
        'distinct_valid_slots': int(distinct_valid_slots),
        'roster_complete': False,
        'alive_verified': False,
        'alive_count': None,
        'dead_count': None,
        'respawn_available': False,
        'dead_respawn_total_s': None,
        'dead_economy_available': False,
        'dead_souls_total': None,
        'dead_economy_label': 'Souls held by dead heroes',
        'dead_economy_note': 'temporarily unavailable combat economy',
        'clarification': TEAM_READINESS_CLARIFICATION,
        'is_historical': bool(is_historical),
        'is_playback': bool(is_playback),
        'freshness_label': _readiness_freshness_label(is_playback, is_historical, ready),
        'reason': reason,
    }


def summarize_side_readiness(players, team_num, side=None, snapshot_paused=False,
                           is_historical=False, is_playback=False, ready=True):
    """Summarize verified alive count, dead respawn total, and souls held by dead heroes for one team."""
    resolved_side = side or SIDES.get(team_num)
    freshness_label = _readiness_freshness_label(is_playback, is_historical, ready)
    team_rows = [p for p in (players or ()) if isinstance(p, dict) and p.get('team') == team_num]
    raw_slots = [p.get('slot') for p in team_rows]
    valid_slots = [s for s in raw_slots if type(s) is int and s >= 0]
    distinct_valid_slots = len(set(valid_slots))
    roster_complete = (
        len(team_rows) == 6
        and len(valid_slots) == 6
        and distinct_valid_slots == 6
    )
    if not roster_complete:
        return _unavailable_side_readiness(
            side=resolved_side,
            team_num=team_num,
            player_count=len(team_rows),
            distinct_valid_slots=distinct_valid_slots,
            is_historical=is_historical,
            is_playback=is_playback,
            ready=ready,
            reason='Incomplete or duplicate team roster (requires 6 distinct valid player rows).',
        )

    alives = []
    for p in team_rows:
        life = p.get('life') if isinstance(p.get('life'), dict) else None
        raw_alive = p.get('alive') if 'alive' in p else (life.get('alive') if life is not None else None)
        alives.append(raw_alive if isinstance(raw_alive, bool) else None)

    if not all(a is not None for a in alives):
        return {
            'side': resolved_side,
            'team': TEAM_NAMES[resolved_side] if resolved_side in TEAM_NAMES else None,
            'live_team': team_num,
            'roster_size': 6,
            'player_count': 6,
            'distinct_valid_slots': 6,
            'roster_complete': True,
            'alive_verified': False,
            'alive_count': None,
            'dead_count': None,
            'respawn_available': False,
            'dead_respawn_total_s': None,
            'dead_economy_available': False,
            'dead_souls_total': None,
            'dead_economy_label': 'Souls held by dead heroes',
            'dead_economy_note': 'temporarily unavailable combat economy',
            'clarification': TEAM_READINESS_CLARIFICATION,
            'is_historical': bool(is_historical),
            'is_playback': bool(is_playback),
            'freshness_label': freshness_label,
            'reason': 'Alive/dead life telemetry unavailable for all 6 heroes.',
        }

    alive_count = sum(1 for a in alives if a is True)
    dead_rows = [p for p, a in zip(team_rows, alives) if a is False]
    dead_count = len(dead_rows)

    if dead_count == 0:
        respawn_available = True
        dead_respawn_total_s = 0.0
        dead_economy_available = True
        dead_souls_total = 0
    else:
        dead_timers = []
        for p in dead_rows:
            life = p.get('life') if isinstance(p.get('life'), dict) else None
            row_paused = (
                bool(snapshot_paused)
                or (p.get('paused') is True)
                or (p.get('respawn_paused') is True)
                or (life is not None and (life.get('paused') is True or life.get('respawn_paused') is True))
            )
            if row_paused:
                dead_timers.append(None)
                continue
            raw_respawn = (
                p.get('respawn_remaining_s')
                if 'respawn_remaining_s' in p
                else (life.get('respawn_remaining_s') if life is not None else None)
            )
            dead_timers.append(_valid_finite_nonneg(raw_respawn))
        if all(t is not None for t in dead_timers):
            respawn_available = True
            dead_respawn_total_s = round(sum(dead_timers), 3)
        else:
            respawn_available = False
            dead_respawn_total_s = None

        dead_souls = [_valid_finite_nonneg(p.get('souls')) for p in dead_rows]
        if all(s is not None for s in dead_souls):
            total_dead_souls = sum(dead_souls)
            dead_economy_available = True
            dead_souls_total = (
                int(total_dead_souls)
                if float(total_dead_souls).is_integer()
                else round(float(total_dead_souls), 1)
            )
        else:
            dead_economy_available = False
            dead_souls_total = None

    return {
        'side': resolved_side,
        'team': TEAM_NAMES[resolved_side] if resolved_side in TEAM_NAMES else None,
        'live_team': team_num,
        'roster_size': 6,
        'player_count': 6,
        'distinct_valid_slots': 6,
        'roster_complete': True,
        'alive_verified': True,
        'alive_count': alive_count,
        'dead_count': dead_count,
        'respawn_available': respawn_available,
        'dead_respawn_total_s': dead_respawn_total_s,
        'dead_economy_available': dead_economy_available,
        'dead_souls_total': dead_souls_total,
        'dead_economy_label': 'Souls held by dead heroes',
        'dead_economy_note': 'temporarily unavailable combat economy',
        'clarification': TEAM_READINESS_CLARIFICATION,
        'is_historical': bool(is_historical),
        'is_playback': bool(is_playback),
        'freshness_label': freshness_label,
        'reason': None,
    }


def _unavailable_team_readiness(is_historical=False, is_playback=False, reason='Team readiness unavailable.'):
    return {
        'available': False,
        'ready': False,
        'coached_side': None,
        'opponent_side': None,
        'is_historical': bool(is_historical),
        'is_playback': bool(is_playback),
        'freshness_label': _readiness_freshness_label(is_playback, is_historical, False),
        'clarification': TEAM_READINESS_CLARIFICATION,
        'coached': _unavailable_side_readiness(
            side=None, is_historical=is_historical, is_playback=is_playback, ready=False, reason=reason,
        ),
        'opponent': _unavailable_side_readiness(
            side=None, is_historical=is_historical, is_playback=is_playback, ready=False, reason=reason,
        ),
        'teams': {
            'team_a': _unavailable_side_readiness(
                side='team_a', team_num=2, is_historical=is_historical, is_playback=is_playback, ready=False, reason=reason,
            ),
            'team_b': _unavailable_side_readiness(
                side='team_b', team_num=3, is_historical=is_historical, is_playback=is_playback, ready=False, reason=reason,
            ),
        },
    }


def build_team_readiness(players, coached_side='team_a', snapshot_paused=False,
                         is_historical=False, is_playback=False):
    """Build coached-team and opponent readiness summaries keyed by stable side identities."""
    if coached_side not in TEAM_NAMES:
        coached_side = 'team_a'
    opp_side = opponent_side(coached_side)
    team_a = summarize_side_readiness(
        players, 2, side='team_a', snapshot_paused=snapshot_paused,
        is_historical=is_historical, is_playback=is_playback, ready=True,
    )
    team_b = summarize_side_readiness(
        players, 3, side='team_b', snapshot_paused=snapshot_paused,
        is_historical=is_historical, is_playback=is_playback, ready=True,
    )
    teams_map = {'team_a': team_a, 'team_b': team_b}
    coached = teams_map[coached_side]
    opponent = teams_map[opp_side]
    return {
        'available': bool(coached['alive_verified'] or opponent['alive_verified']),
        'ready': bool(coached['roster_complete'] and opponent['roster_complete']),
        'coached_side': coached_side,
        'opponent_side': opp_side,
        'is_historical': bool(is_historical),
        'is_playback': bool(is_playback),
        'freshness_label': _readiness_freshness_label(is_playback, is_historical, True),
        'clarification': TEAM_READINESS_CLARIFICATION,
        'coached': coached,
        'opponent': opponent,
        'teams': teams_map,
    }


def _build_objective_coaching_alerts(
    objectives,
    *,
    side_key,
    team_name,
    opp_name,
    dead_heroes,
    team_alive_known,
    opp_alive_known,
    opp_alive_count,
    suppressed,
    paused,
    snapshot_tick=None,
):
    """Build separated structural warning and gated urgent-defense alerts from tick-aligned objectives.

    - Structural warning ('Base defenses weakened') never implies Patron vulnerability while
      Shrine and Patron phase states are unavailable live. Retained/lagging observations are
      explicitly labeled as retained with tick/lag metadata.
    - Urgent defense advice is strictly separate and requires:
      (1) current_supported AND aligned live objectives matching snapshot_tick with
          base_defenses_weakened on coached side (never fires on retained/lagging/quiet/mismatched state),
      (2) fresh, unpaused, non-suppressed player telemetry,
      (3) all 12 players have verified life-state availability (NOT all 12 alive),
      (4) at least one coached-side hero dead with respawn_remaining_s >= 45s,
      (5) enemy alive count > 0 (suppressed when all enemies are dead or unknown).
    """
    base = {
        'available': False,
        'aligned': False,
        'current_supported': False,
        'retained_observation': False,
        'alignment_status': 'unaligned',
        'structural_warning': None,
        'urgent_defense': None,
        'urgent_suppressed_reason': None,
        'shrines_available': False,
        'patron_phase_available': False,
    }
    if not isinstance(objectives, dict):
        return base
    if objectives.get('availability') not in ('observed_standing_only', 'live'):
        return base

    aligned_tick = objectives.get('aligned_tick')
    if aligned_tick is None and not objectives.get('aligned'):
        return base

    req_tick = objectives.get('requested_tick')
    tick_mismatched = (
        snapshot_tick is not None
        and req_tick is not None
        and int(snapshot_tick) != int(req_tick)
    )
    current_supported = bool(
        objectives.get('aligned') is True
        and objectives.get('current_supported', objectives.get('aligned')) is True
        and not tick_mismatched
    )
    retained_obs = bool(not current_supported)

    base['available'] = True
    base['aligned'] = current_supported
    base['current_supported'] = current_supported
    base['retained_observation'] = retained_obs
    base['alignment_status'] = (
        'tick_mismatch_retained'
        if tick_mismatched
        else str(objectives.get('alignment_status') or ('current_aligned' if current_supported else 'stale_retained'))
    )

    weakened_map = objectives.get('base_defenses_weakened') or {}
    if not weakened_map.get(side_key):
        return base

    lag_s = objectives.get('lag_seconds')
    last_utc = objectives.get('last_received_at_utc')
    if retained_obs:
        lag_desc = f'lag {float(lag_s):.1f}s' if isinstance(lag_s, (int, float)) else 'lag unknown'
        ts_desc = f', last received {last_utc}' if last_utc else ''
        struct_title = 'Base defenses weakened (retained observation)'
        struct_msg = (
            f"Retained observation (tick {aligned_tick}, {lag_desc}{ts_desc}): Base Guardian statue loss "
            f"observed on {team_name}'s side. Current objective alignment is not verified; Shrines and "
            f"Patron phase are unavailable live."
        )
    else:
        struct_title = 'Base defenses weakened'
        struct_msg = (
            f"Observed Base Guardian statue loss on {team_name}'s side. "
            f"Shrines and Patron phase are unavailable live; confirm base vulnerability in-game."
        )

    base['structural_warning'] = {
        'id': 'base_defenses_weakened',
        'severity': 'structural',
        'title': struct_title,
        'message': struct_msg,
        'is_retained': retained_obs,
        'aligned_tick': aligned_tick,
        'lag_seconds': lag_s,
        'last_received_at_utc': last_utc,
        'shrines_available': False,
        'patron_phase_available': False,
    }

    if tick_mismatched:
        base['urgent_suppressed_reason'] = (
            f'Urgent defense advice suppressed: objective requested tick ({req_tick}) does not match '
            f'coaching player snapshot tick ({snapshot_tick}).'
        )
        return base

    if not current_supported:
        reason = objectives.get('alignment_reason') or 'Objective observation is retained/lagging and not supported at the current tick.'
        base['urgent_suppressed_reason'] = f'Urgent defense advice suppressed: {reason}'
        return base

    if suppressed or paused:
        base['urgent_suppressed_reason'] = (
            'Urgent defense advice suppressed while telemetry is stale, historical, or paused.'
        )
        return base

    if not (team_alive_known and opp_alive_known):
        base['urgent_suppressed_reason'] = (
            'Urgent defense advice requires verified life-state availability for all 12 players.'
        )
        return base

    if opp_alive_count is None or opp_alive_count <= 0:
        base['urgent_suppressed_reason'] = (
            f'Urgent defense advice suppressed: no {opp_name} heroes are currently alive.'
        )
        return base

    long_respawn = [
        {
            'slot': h['slot'],
            'hero': h['hero'],
            'respawn_remaining_s': round(float(h['respawn_remaining_s']), 1),
        }
        for h in (dead_heroes or [])
        if isinstance(h.get('respawn_remaining_s'), (int, float))
        and not isinstance(h.get('respawn_remaining_s'), bool)
        and float(h['respawn_remaining_s']) >= 45.0
    ]
    if not long_respawn:
        base['urgent_suppressed_reason'] = (
            f'No {team_name} hero is currently on a 45s+ respawn timer.'
        )
        return base

    hero_list = ', '.join(f"{h['hero']} ({h['respawn_remaining_s']:.0f}s)" for h in long_respawn)
    remain_verb = 'remains' if len(long_respawn) == 1 else 'remain'
    opp_unit = 'hero is' if int(opp_alive_count) == 1 else 'heroes are'
    base['urgent_defense'] = {
        'id': 'urgent_base_defense',
        'severity': 'urgent',
        'title': 'Urgent base defense check',
        'long_respawn_heroes': long_respawn,
        'enemy_alive_count': int(opp_alive_count),
        'message': (
            f"Base defenses weakened while {hero_list} {remain_verb} on 45s+ respawn and "
            f"{opp_alive_count} {opp_name} {opp_unit} alive. Confirm enemy push and Shrine state in-game."
        ),
    }
    return base


def build_coaching_advice(snapshot, earlier_snapshot=None, active_checkpoint=None, comeback_12m=None,
                          focus_side='auto', role_overrides=None, catalog=None,
                          mode=None, status='live', stale=False, role_scope=None, role_revision=0,
                          core_item_targets=None, item_catalog=None, objectives=None,
                          tower_cue_engine=None, session_id=None):
    """Compute explainable coaching advice and role-tagged playbook calls from observed telemetry."""
    catalog = catalog or {}
    role_overrides = role_overrides or {}
    core_item_targets = core_item_targets or {}
    active_item_catalog = item_catalog if item_catalog is not None else _DEFAULT_ITEM_CATALOG
    item_catalog_summary = active_item_catalog.summary()
    is_playback = mode == 'recorded'
    available_roles = role_catalog()
    team_display = team_display_map()
    cue_engine = tower_cue_engine if tower_cue_engine is not None else TowerCueEngine()

    if not snapshot or not snapshot.get('players'):
        wait_suppressed, _, _ = _suppression_details(mode, status, stale)
        return {
            'ready': False,
            'focus_side': focus_side,
            'resolved_side': None,
            'resolved_team': None,
            'opponent_side': None,
            'opponent_team': None,
            'team_display': team_display,
            'feed_state': 'recorded' if is_playback else (status or 'idle'),
            'is_playback': is_playback,
            'historical_only': False,
            'actionable_suppressed': True,
            'suppression_reason': None,
            'observed_scope': OBSERVED_SCOPE,
            'unobserved_scope': UNOBSERVED_SCOPE,
            'summary': 'Connect a live match or start the recorded research playback to review observed soul gaps and playbook prompts.',
            'active_checkpoint': active_checkpoint,
            'comeback_12m': comeback_12m,
            'telemetry': None,
            'roster_roles': [],
            'teams_roster': {'team_a': [], 'team_b': []},
            'dead_heroes': [],
            'disconnected_heroes': [],
            'core_economy_fresh': True,
            'numbers_window': {'available': False, 'advantage': None, 'team_alive': None, 'opponent_alive': None, 'alive_difference': None, 'note': 'Observed alive counts unavailable.'},
            'team_readiness': _unavailable_team_readiness(
                is_historical=wait_suppressed,
                is_playback=is_playback,
                reason='Waiting for complete 12-player telemetry.',
            ),
            'death_telemetry_available': False,
            'inventory_telemetry_available': False,
            'item_catalog': item_catalog_summary,
            'core_items_summary': summarize_team_core_items([]),
            'available_roles': available_roles,
            'role_scope': role_scope,
            'role_revision': role_revision,
            'objective_alerts': _build_objective_coaching_alerts(
                None, side_key=None, team_name='', opp_name='', dead_heroes=[],
                team_alive_known=False, opp_alive_known=False, opp_alive_count=None,
                suppressed=True, paused=False,
            ),
            'tower_cues': cue_engine.evaluate(
                None, coached_side=None, team_names=TEAM_NAMES, mode=mode,
                suppressed=True, paused=False, session_id=session_id,
            ),
            'plays': _default_playbook_cards(),
        }

    players = snapshot['players']
    try:
        validate_players(players)
    except ValueError:
        wait_suppressed, _, _ = _suppression_details(mode, status, stale)
        return {
            'ready': False,
            'focus_side': focus_side,
            'resolved_side': None,
            'resolved_team': None,
            'opponent_side': None,
            'opponent_team': None,
            'team_display': team_display,
            'feed_state': 'recorded' if is_playback else (status or 'buffering'),
            'is_playback': is_playback,
            'historical_only': False,
            'actionable_suppressed': True,
            'suppression_reason': None,
            'observed_scope': OBSERVED_SCOPE,
            'unobserved_scope': UNOBSERVED_SCOPE,
            'summary': 'Waiting for all 12 players to report complete soul and combat stats.',
            'active_checkpoint': active_checkpoint,
            'comeback_12m': comeback_12m,
            'telemetry': None,
            'roster_roles': [],
            'teams_roster': {'team_a': [], 'team_b': []},
            'dead_heroes': [],
            'disconnected_heroes': [],
            'core_economy_fresh': True,
            'numbers_window': {'available': False, 'advantage': None, 'team_alive': None, 'opponent_alive': None, 'alive_difference': None, 'note': 'Observed alive counts unavailable.'},
            'team_readiness': _unavailable_team_readiness(
                is_historical=wait_suppressed,
                is_playback=is_playback,
                reason='Incomplete or duplicate roster; waiting for all 12 valid player rows.',
            ),
            'death_telemetry_available': False,
            'inventory_telemetry_available': False,
            'item_catalog': item_catalog_summary,
            'core_items_summary': summarize_team_core_items([]),
            'available_roles': available_roles,
            'role_scope': role_scope,
            'role_revision': role_revision,
            'objective_alerts': _build_objective_coaching_alerts(
                None, side_key=None, team_name='', opp_name='', dead_heroes=[],
                team_alive_known=False, opp_alive_known=False, opp_alive_count=None,
                suppressed=True, paused=False,
            ),
            'tower_cues': cue_engine.evaluate(
                None, coached_side=None, team_names=TEAM_NAMES, mode=mode,
                suppressed=True, paused=False, session_id=session_id,
            ),
            'plays': _default_playbook_cards(),
        }

    current_obs = float(snapshot['observed_seconds'])
    current_clock = _format_clock(current_obs)

    souls_a = sum(p['souls'] for p in players if p['team'] == 2)
    souls_b = sum(p['souls'] for p in players if p['team'] == 3)
    if focus_side == 'team_a':
        team_num = 2
    elif focus_side == 'team_b':
        team_num = 3
    else:
        team_num = 2 if souls_a <= souls_b else 3

    opp_num = 3 if team_num == 2 else 2
    side_key = SIDES[team_num]
    opp_side_key = opponent_side(side_key)
    team_name = TEAM_NAMES[side_key]
    opp_name = TEAM_NAMES[opp_side_key]

    team_roster = sorted([p for p in players if p['team'] == team_num], key=lambda p: (-p['souls'], p['slot']))
    opp_roster = sorted([p for p in players if p['team'] == opp_num], key=lambda p: (-p['souls'], p['slot']))

    team_souls = sum(p['souls'] for p in team_roster)
    opp_souls = sum(p['souls'] for p in opp_roster)
    soul_gap = team_souls - opp_souls
    soul_deficit = max(0, opp_souls - team_souls)

    team_kills = sum(p['kills'] for p in team_roster)
    team_deaths = sum(p['deaths'] for p in team_roster)
    team_assists = sum(p['assists'] for p in team_roster)
    opp_kills = sum(p['kills'] for p in opp_roster)
    opp_deaths = sum(p['deaths'] for p in opp_roster)
    opp_assists = sum(p['assists'] for p in opp_roster)

    # Strict 180-185s trend validation: absent or sparse coverage stays unavailable (None).
    earlier_obs, trend_interval_s, trend_unavailable_reason = _validate_trend_pair(snapshot, earlier_snapshot)
    trend_available = earlier_obs is not None and trend_interval_s is not None
    gap_delta = None
    interval_min = None
    growth_by_slot = {}
    if trend_available:
        interval_min = round(trend_interval_s / 60.0, 2)
        prev_team_souls = sum(p['souls'] for p in earlier_snapshot['players'] if p['team'] == team_num)
        prev_opp_souls = sum(p['souls'] for p in earlier_snapshot['players'] if p['team'] == opp_num)
        prev_gap = prev_team_souls - prev_opp_souls
        gap_delta = soul_gap - prev_gap
        prev_by_slot = {p['slot']: p for p in earlier_snapshot['players']}
        for p in players:
            prev = prev_by_slot.get(p['slot'])
            if prev and prev['team'] == p['team'] and prev['hero_id'] == p['hero_id']:
                growth_by_slot[p['slot']] = round((p['souls'] - prev['souls']) * 60.0 / trend_interval_s, 1)

    suppressed, feed_state, suppression_reason = _suppression_details(mode, status, stale)
    disconnected_heroes = [
        {
            'slot': p['slot'],
            'hero_id': p['hero_id'],
            'hero': _hero_name(p, catalog),
            'connected_state': p.get('connected_state'),
        }
        for p in players
        if p.get('controller_stale') is True
    ]
    core_economy_fresh = len(disconnected_heroes) == 0
    if not core_economy_fresh and not suppressed:
        suppressed = True
        feed_state = 'stale_controller'
        suppression_reason = (
            f"Controller telemetry is stale/frozen for {len(disconnected_heroes)} disconnected hero(es) "
            "(connected_state != 0); active coaching calls are suppressed while keeping all 12 heroes visible."
        )
    freshness = {
        'stale': bool(stale or suppressed),
        'historical_only': bool(suppressed),
        'status': feed_state,
        'mode': mode,
    }

    # Roles start unassigned. No soul-rank inference and no silent fallback selection.
    def _build_side_roster(roster, side_total_souls, side_id):
        rows = []
        for rank, p in enumerate(roster, 1):
            slot = p['slot']
            raw_tags = role_overrides.get(slot, [])
            tags = sorted({t for t in raw_tags if t in ROLE_TAGS}, key=ROLE_TAGS.index)
            raw_alive = p.get('alive')
            alive = raw_alive if isinstance(raw_alive, bool) else None
            alive_status = 'alive' if alive is True else ('dead' if alive is False else 'unknown')
            respawn_remaining_s = _valid_nonneg_number(p.get('respawn_remaining_s')) if alive is False else None
            core_eval = evaluate_player_core_items(
                p,
                core_item_targets.get(slot, []),
                current_obs,
                freshness=freshness,
                catalog=active_item_catalog,
            )
            inv_summary = _summarize_player_inventory(
                p,
                core_eval,
                freshness=freshness,
                catalog=active_item_catalog,
            )
            rows.append({
                'slot': slot,
                'rank': rank,
                'side': side_id,
                'team': p['team'],
                'hero_id': p['hero_id'],
                'hero': _hero_name(p, catalog),
                'souls': p['souls'],
                'soul_share': round(p['souls'] / side_total_souls, 4) if side_total_souls else 0.0,
                'soul_growth_per_min': growth_by_slot.get(slot),
                'kills': p['kills'],
                'deaths': p['deaths'],
                'assists': p['assists'],
                'alive': alive,
                'alive_status': alive_status,
                'respawn_remaining_s': respawn_remaining_s,
                'controller_stale': bool(p.get('controller_stale') is True),
                'connected_state': p.get('connected_state'),
                'roles': tags,
                'role_labels': [ROLE_LABELS[t] for t in tags],
                'unassigned': len(tags) == 0,
                'inventory': inv_summary,
                'core_items': core_eval,
            })
        return rows

    roster_roles_view = _build_side_roster(team_roster, team_souls, side_key)
    opp_roster_view = _build_side_roster(opp_roster, opp_souls, opp_side_key)
    teams_roster_view = {
        side_key: roster_roles_view,
        opp_side_key: opp_roster_view,
    }

    dead_heroes = [
        {
            'slot': item['slot'],
            'hero_id': item['hero_id'],
            'hero': item['hero'],
            'respawn_remaining_s': item['respawn_remaining_s'],
            'roles': list(item['roles']),
            'role_labels': list(item['role_labels']),
        }
        for item in roster_roles_view
        if item['alive'] is False
    ]
    # Explicitly dead players (alive is False) are never assigned active coaching tasks.
    # Unknown alive status (alive is None) avoids false alive defaults while preserving
    # backward-compatible play prompts on feeds without live life-state telemetry.
    active_roster = [item for item in roster_roles_view if item['alive'] is not False]
    death_telemetry_available = any(item['alive'] is not None for item in roster_roles_view)
    inventory_telemetry_available = any(
        item['inventory']['available'] for item in roster_roles_view
    )
    core_items_summary = summarize_team_core_items(
        [item['core_items'] for item in roster_roles_view],
        freshness=freshness,
    )

    team_alive_known = all(isinstance(p.get('alive'), bool) for p in team_roster)
    opp_alive_known = all(isinstance(p.get('alive'), bool) for p in opp_roster)
    if team_alive_known and opp_alive_known:
        team_alive_count = sum(1 for p in team_roster if p['alive'] is True)
        opp_alive_count = sum(1 for p in opp_roster if p['alive'] is True)
        alive_diff = team_alive_count - opp_alive_count
        if alive_diff > 0:
            numbers_note = (
                f"Observed alive count {team_alive_count} vs {opp_alive_count} (+{alive_diff}) — "
                f"possible numbers-advantage window only with coach confirmation of in-game positions, "
                f"objective state, and cooldowns."
            )
        else:
            numbers_note = f"Observed alive count {team_alive_count} vs {opp_alive_count}."
        numbers_window = {
            'available': True,
            'advantage': alive_diff > 0,
            'team_alive': team_alive_count,
            'opponent_alive': opp_alive_count,
            'alive_difference': alive_diff,
            'note': numbers_note,
        }
    else:
        numbers_window = {
            'available': False,
            'advantage': None,
            'team_alive': None,
            'opponent_alive': None,
            'alive_difference': None,
            'note': 'Observed alive counts unavailable for all 12 heroes.',
        }

    team_readiness = build_team_readiness(
        players,
        coached_side=side_key,
        snapshot_paused=bool(snapshot.get('paused') is True),
        is_historical=bool(suppressed),
        is_playback=is_playback,
    )
    objective_alerts = _build_objective_coaching_alerts(
        objectives,
        side_key=side_key,
        team_name=team_name,
        opp_name=opp_name,
        dead_heroes=dead_heroes,
        team_alive_known=team_alive_known,
        opp_alive_known=opp_alive_known,
        opp_alive_count=(numbers_window.get('opponent_alive') if numbers_window.get('available') else None),
        suppressed=bool(suppressed),
        paused=bool(snapshot.get('paused') is True),
        snapshot_tick=snapshot.get('tick'),
    )
    tower_cues = cue_engine.evaluate(
        objectives,
        coached_side=side_key,
        team_names=TEAM_NAMES,
        team_readiness=team_readiness,
        current_game_time_s=current_obs,
        mode=mode,
        suppressed=bool(suppressed),
        paused=bool(snapshot.get('paused') is True),
        snapshot_tick=snapshot.get('tick'),
        session_id=session_id,
    )

    def players_for_role(tag):
        return [item for item in active_roster if tag in item['roles']]

    def dead_for_roles(*tags):
        wanted = set(tags)
        return [item for item in roster_roles_view if item['alive'] is False and wanted.intersection(item['roles'])]

    carries = players_for_role('m1_carry')
    spirits = players_for_role('spirit_damage')
    split_pushers = players_for_role('split_pusher')
    initiators = players_for_role('initiator')
    supports = players_for_role('support')
    frontliners = players_for_role('frontline')
    healers = players_for_role('healer')
    peelers = players_for_role('peel')
    lockdowns = players_for_role('crowd_control')
    flankers = players_for_role('assassin_flanker')
    pokers = players_for_role('poke')
    wave_clearers = players_for_role('wave_clear')
    objective_dealers = players_for_role('objective_damage')
    roamers = players_for_role('roamer')

    def merged(*groups):
        """Members of several role groups, each hero once, in active roster order."""
        wanted = {m['slot'] for group in groups for m in group}
        return [m for m in active_roster if m['slot'] in wanted]

    # Role-informed groupings. Every new tag feeds exactly the playbook calls it is relevant to.
    cover_group = merged(supports, peelers)               # exit cover / flank watch for the farmer
    engage_group = merged(initiators, frontliners)        # opens or holds a confirmed engage
    followup_group = merged(spirits, carries, flankers)   # damage that follows a confirmed engage
    protect_group = merged(healers, peelers, supports)    # keeps follow-up damage alive in a fight
    map_cover_group = merged(supports, roamers, peelers)  # exit cover / lane-check for a side-lane push

    primary_carry = carries[0] if carries else None
    primary_split = split_pushers[0] if split_pushers else None
    primary_initiator = initiators[0] if initiators else None
    primary_spirit = spirits[0] if spirits else None
    primary_support = supports[0] if supports else None

    enemy_top = opp_roster[0]
    enemy_top_name = _hero_name(enemy_top, catalog)

    if trend_available:
        trend_text = (
            f"Observed soul-gap change from {_format_clock(earlier_obs)} to {current_clock} "
            f"({trend_interval_s:.1f}s interval): {gap_delta:+,} souls for {team_name}."
        )
    else:
        trend_text = f"3-minute soul-gap trend unavailable ({trend_unavailable_reason})"

    # Existing numeric triggers with at most ONE primary recommendation:
    # 1) Economy recovery first when its rule applies;
    # 2) Otherwise map trade when its rule applies;
    # 3) Fight is always conditional on coach-confirmed target isolation and available abilities.
    carry_vs_enemy = (primary_carry['souls'] - enemy_top['souls']) if primary_carry is not None else None
    economy_rule = (
        soul_deficit >= 2500
        or (carry_vs_enemy is not None and carry_vs_enemy < -1000)
        or (gap_delta is not None and gap_delta < -1200)
    )
    teamfight_disadvantage = (
        soul_deficit >= 3500
        or (team_kills + team_assists) < (opp_kills + opp_assists)
    )
    split_death_ok = (primary_split['deaths'] <= 6) if primary_split is not None else True
    split_rule = (soul_deficit >= 1500) and split_death_ok and teamfight_disadvantage

    economy_primary = (not suppressed) and economy_rule
    split_primary = (not suppressed) and (not economy_rule) and split_rule

    # Play 1: Recover Economy (M1 Carry farms; Support/Peel cover exits; Wave Clear speeds farm)
    carry_assigned_str = _format_role_group(carries, 'M1 Carry')
    cover_assigned_str = _format_role_groups(((supports, 'Support'), (peelers, 'Peel')), 'Support')
    wave_note = (
        f" {_names(wave_clearers)} can clear lane waves and camps to speed up farm once the coach confirms it is safe."
        if wave_clearers else ''
    )
    if primary_carry is not None:
        growth_text = (
            f", {primary_carry['soul_growth_per_min']:+,.0f} souls/min over {trend_interval_s:.0f}s"
            if primary_carry['soul_growth_per_min'] is not None
            else ''
        )
        carry_evidence = (
            f"Tagged M1 Carry {primary_carry['hero']} has {primary_carry['souls']:,} souls "
            f"({primary_carry['soul_share'] * 100:.1f}% team share{growth_text}), "
            f"{abs(carry_vs_enemy):,} souls {'behind' if carry_vs_enemy < 0 else 'ahead of' if carry_vs_enemy > 0 else 'even with'} "
            f"opposing top farmer {enemy_top_name} ({enemy_top['souls']:,} souls)."
        )
        carry_names = ', '.join(p['hero'] for p in carries)
        if cover_group:
            economy_action = (
                f"Prioritize safe lane waves and nearby camps for {carry_names} "
                f"({primary_carry['souls']:,} souls) while {_names(cover_group)} watches flanking approaches "
                f"and covers the exit route.{wave_note}"
            )
        else:
            economy_action = (
                f"Prioritize safe lane waves and nearby camps for {carry_names} "
                f"({primary_carry['souls']:,} souls). Support is unassigned—tag a Support or Peel hero below "
                f"to designate exit cover.{wave_note}"
            )
    else:
        dead_carries = dead_for_roles('m1_carry')
        if dead_carries:
            carry_evidence = (
                f"Tagged M1 Carry {_format_dead_list(dead_carries)} is currently dead "
                f"(not assigned active farm); opposing top farmer is {enemy_top_name} ({enemy_top['souls']:,} souls)."
            )
            economy_action = (
                f"Hold safe waves and protect map space until M1 Carry respawns rather than assigning active "
                f"farm to a dead hero.{wave_note}"
            )
        else:
            carry_evidence = (
                f"M1 Carry is unassigned; opposing top farmer is {enemy_top_name} ({enemy_top['souls']:,} souls)."
            )
            economy_action = (
                "Prioritize safe lane waves and nearby camps for your main scaler while a teammate covers "
                f"the exit route. Assign M1 Carry and Support tags below to specify heroes.{wave_note}"
            )

    gap_relation = (
        f"trails {opp_name} by {soul_deficit:,} souls"
        if soul_gap < 0
        else f"leads {opp_name} by {soul_gap:,} souls"
        if soul_gap > 0
        else f"is tied with {opp_name} on souls"
    )
    economy_observed = f"{team_name} {gap_relation}. {carry_evidence} {trend_text}"
    economy_unobserved = (
        "Coach must confirm (not observed in feed): hero positions, safe lane wave state, "
        "camp timers, intended future item builds, cooldowns, and enemy rotations."
    )
    play_economy = {
        'id': 'recover_economy',
        'eyebrow': 'Recover economy',
        'title': 'Farm safe waves toward the next item',
        'priority': 'PRIMARY CALL' if economy_primary else ('SECONDARY OPTION' if not suppressed else 'SUPPRESSED · HISTORICAL'),
        'recommended': bool(economy_primary),
        'suppressed': bool(suppressed),
        'assigned_roles': (
            f'{carry_assigned_str} + {cover_assigned_str}'
            + _extra_role_text(((wave_clearers, 'Wave Clear'),))
        ),
        'unassigned_roles': [
            r for r, grp in (('M1 Carry', carries), ('Support', cover_group)) if not grp
        ],
        'action': economy_action,
        'observed_evidence': economy_observed,
        'unobserved_conditions': economy_unobserved,
        'why': f"{economy_observed} This is a heuristic telemetry prompt, not a guarantee of closing the gap.",
        'abort': (
            'Abort if the coach sees a lane objective requiring immediate defense, '
            'multiple opponents collapsing on the farming lane, or carry falls under attack. '
            'Coach Override: Reallocate farm to secondary scaler if M1 Carry is hard-countered or denied.'
        ),
        'strategy_type': 'heuristic_recommendation',
        'causal_efficacy_proven': False,
    }

    # Play 2: Trade Map Pressure (Split Pusher leads; Objective Damage, Roamer, Wave Clear, cover roles assist)
    split_assigned_str = _format_role_group(split_pushers, 'Split Pusher')
    map_cover_assigned_str = _format_role_groups(
        ((supports, 'Support'), (roamers, 'Roamer'), (peelers, 'Peel')), 'Support'
    )
    map_notes = ''
    if objective_dealers:
        map_notes += (
            f" {_names(objective_dealers)} can add objective damage only after the coach confirms the "
            f"Guardian or Walker is safe to hit."
        )
    if roamers:
        map_notes += (
            f" {_names(roamers)} can rotate to check lane numbers only when the coach confirms enemy positions."
        )
    if wave_clearers:
        map_notes += f" {_names(wave_clearers)} can clear waves to keep the push moving."
    if primary_split is not None:
        split_names = ', '.join(p['hero'] for p in split_pushers)
        split_evidence = (
            f"Tagged Split Pusher {primary_split['hero']} has {primary_split['souls']:,} souls "
            f"and cumulative match K/D/A {primary_split['kills']}/{primary_split['deaths']}/{primary_split['assists']}."
        )
        split_action = (
            f"Consider sending {split_names} to pressure the opposite lane only when the coach confirms "
            f"{opp_name} has committed across the map and a wave is in range.{map_notes}"
        )
    else:
        dead_splits = dead_for_roles('split_pusher')
        if dead_splits:
            split_evidence = (
                f"Tagged Split Pusher {_format_dead_list(dead_splits)} is currently dead "
                f"(not assigned opposite-lane pressure)."
            )
            split_action = (
                f"Hold lane waves safely until Split Pusher respawns; do not assign active split pressure "
                f"to a dead hero.{map_notes}"
            )
        else:
            split_evidence = (
                "Split Pusher is unassigned (individual death-count check is not evaluated until tagged)."
            )
            split_action = (
                f"Consider opposite-lane pressure only when the coach confirms {opp_name} has committed "
                f"elsewhere and a wave is in range. Assign a Split Pusher tag below to designate a hero.{map_notes}"
            )

    split_observed = (
        f"Observed team soul gap: {soul_gap:+,} ({team_name} {team_souls:,} vs {opp_name} {opp_souls:,}). "
        f"Cumulative match K/A totals: {team_name} {team_kills}/{team_assists} vs "
        f"{opp_name} {opp_kills}/{opp_assists}. {split_evidence}"
    )
    split_unobserved = (
        "Coach must confirm (not observed in feed): Guardian/Walker status, lane wave positions, "
        "enemy map commitment, hero locations, intended future item builds, and escape cooldowns."
    )
    play_split = {
        'id': 'trade_map_pressure',
        'eyebrow': 'Trade map pressure',
        'title': 'Pressure the opposite lane',
        'priority': 'PRIMARY CALL' if split_primary else ('SECONDARY OPTION' if not suppressed else 'SUPPRESSED · HISTORICAL'),
        'recommended': bool(split_primary),
        'suppressed': bool(suppressed),
        'assigned_roles': (
            f'{split_assigned_str} + {map_cover_assigned_str}'
            + _extra_role_text(((objective_dealers, 'Objective Damage'), (wave_clearers, 'Wave Clear')))
        ),
        'unassigned_roles': [
            r for r, grp in (('Split Pusher', split_pushers), ('Support', map_cover_group)) if not grp
        ],
        'action': split_action,
        'observed_evidence': split_observed,
        'unobserved_conditions': split_unobserved,
        'why': (
            f"{split_observed} Trading side-lane pressure is a positional heuristic when direct 6v6 "
            f"contests appear unfavorable, though causal efficacy is not proven and depends on unobserved map state."
        ),
        'abort': (
            'Abort if opponents disappear from the minimap, the pushing wave dies before objective range, '
            'escape cooldowns are down, or opponent initiates a 5v4 push on friendly base. '
            'Coach Override: Recall split pusher immediately if base structures are threatened.'
        ),
        'strategy_type': 'heuristic_recommendation',
        'causal_efficacy_proven': False,
    }

    # Play 3: Fight With an Advantage — ALWAYS conditional on coach-confirmed isolation & abilities.
    # Initiator/Frontline engage; Spirit Damage/M1 Carry/Assassin-Flanker follow up; Crowd Control locks
    # down; Poke softens; Healer/Peel/Support protect; Roamer joins only on a confirmed numbers advantage.
    init_assigned_str = _format_role_groups(((initiators, 'Initiator'), (frontliners, 'Frontline')), 'Initiator')
    spirit_assigned_str = _format_role_group(spirits, 'Spirit Damage')
    followup_unique = list(dict.fromkeys(p['hero'] for p in followup_group))
    fight_notes = ''
    if lockdowns:
        fight_notes += (
            f" {_names(lockdowns)} can lock down the target if crowd control is ready and the coach confirms range."
        )
    if pokers:
        fight_notes += (
            f" {_names(pokers)} can apply ranged pressure beforehand only when the coach confirms safe range."
        )
    if protect_group:
        fight_notes += f" {_names(protect_group)} should stay with the follow-up damage to sustain or protect it."
    if roamers:
        fight_notes += f" {_names(roamers)} can rotate in only if the coach confirms a numbers advantage."
    if engage_group and followup_unique:
        fight_action = (
            f"Conditional only: if the coach confirms an isolated {opp_name} target and ready abilities, "
            f"{_names(engage_group)} can engage with follow-up from {', '.join(followup_unique)}. "
            f"Watch for an overextended {enemy_top_name} ({enemy_top['souls']:,} souls) only when numbers are verified."
            f"{fight_notes}"
        )
    elif engage_group:
        fight_action = (
            f"Conditional only: if the coach confirms an isolated {opp_name} target and ready abilities, "
            f"{_names(engage_group)} needs confirmed nearby follow-up damage "
            f"(Spirit Damage / M1 Carry / Assassin-Flanker unassigned).{fight_notes}"
        )
    else:
        fight_action = (
            f"Conditional only: engage an isolated {opp_name} hero only when the coach confirms target isolation, "
            f"nearby follow-up, and available engage/burst abilities. Assign Initiator or Frontline, "
            f"Spirit Damage, and M1 Carry tags below.{fight_notes}"
        )

    numbers_clause = f" {numbers_window['note']}" if numbers_window['available'] and numbers_window['advantage'] else ''
    fight_observed = (
        f"Observed team soul gap: {soul_gap:+,}. Cumulative match K/D/A totals: "
        f"{team_name} {team_kills}/{team_deaths}/{team_assists} vs {opp_name} {opp_kills}/{opp_deaths}/{opp_assists}. "
        f"Opposing top farmer: {enemy_top_name} ({enemy_top['souls']:,} souls).{numbers_clause} {trend_text}"
    )
    fight_unobserved = (
        "Required coach confirmations (not observed in feed): target isolation and hero positions, "
        "ready engage/burst abilities and ultimates, item timings, nearby objectives, and enemy rotations."
    )
    play_fight = {
        'id': 'fight_with_advantage',
        'eyebrow': 'Fight with an advantage',
        'title': 'Take a coach-confirmed isolated pick',
        'priority': 'CONDITIONAL CALL' if not suppressed else 'SUPPRESSED · HISTORICAL',
        'recommended': False,
        'suppressed': bool(suppressed),
        'assigned_roles': (
            f'{init_assigned_str} + {spirit_assigned_str} + {carry_assigned_str}'
            + _extra_role_text((
                (flankers, 'Assassin/Flanker'), (lockdowns, 'Crowd Control'), (pokers, 'Poke'),
                (healers, 'Healer'), (peelers, 'Peel'), (supports, 'Support'), (roamers, 'Roamer'),
            ))
        ),
        'unassigned_roles': [
            r for r, grp in (('Initiator', engage_group), ('Spirit Damage', spirits), ('M1 Carry', carries)) if not grp
        ],
        'action': fight_action,
        'observed_evidence': fight_observed,
        'unobserved_conditions': fight_unobserved,
        'why': (
            f"Always conditional on coach-confirmed target isolation and available abilities; "
            f"numbers advantages can improve pick odds, without guaranteeing a deficit is offset. {fight_observed}"
        ),
        'abort': (
            f'Abort if {opp_name} reinforcements can arrive quickly, engage or burst cooldowns are unavailable, '
            f'the fight sits under an enemy objective, or the isolated target activates invulnerability. '
            f'Coach Override: Disengage immediately if opponent counter-initiates or target pops defensive active.'
        ),
        'strategy_type': 'heuristic_recommendation',
        'causal_efficacy_proven': False,
    }

    plays = [play_economy, play_split, play_fight]
    members_by_role = {
        'm1_carry': carries, 'spirit_damage': spirits, 'initiator': initiators, 'support': supports,
        'split_pusher': split_pushers, 'frontline': frontliners, 'healer': healers, 'peel': peelers,
        'crowd_control': lockdowns, 'assassin_flanker': flankers, 'poke': pokers,
        'wave_clear': wave_clearers, 'objective_damage': objective_dealers, 'roamer': roamers,
    }
    for play in plays:
        ids = PLAY_ROLE_IDS[play['id']]
        play['role_ids'] = list(ids)
        play['assigned_by_role'] = {
            tag: [m['hero'] for m in members_by_role[tag]] for tag in ids if members_by_role[tag]
        }
        play['dead_heroes'] = [
            {
                'slot': m['slot'],
                'hero': m['hero'],
                'respawn_remaining_s': m['respawn_remaining_s'],
                'roles': [ROLE_LABELS[t] for t in m['roles'] if t in ids],
            }
            for m in dead_for_roles(*ids)
        ]

    if suppressed:
        for play in plays:
            play['priority'] = 'SUPPRESSED · HISTORICAL'
            play['recommended'] = False
            play['suppressed'] = True
            play['action'] = (
                f"Active live call suppressed ({suppression_reason}) "
                f"Numbers shown below are historical observations from {current_clock}."
            )
            play['observed_evidence'] = f"Historical observation at {current_clock}: {play['observed_evidence']}"
            play['why'] = (
                f"Historical telemetry only ({current_clock}). Active calls stay paused until fresh live frames arrive. "
                f"{play['observed_evidence']}"
            )

    # Headline coaching summary
    if suppressed:
        headline = (
            f"Historical observation at {current_clock} — active coaching calls suppressed. "
            f"{suppression_reason} "
        )
    elif is_playback:
        headline = (
            f"Recorded playback (completed research match, not live) · Coaching {team_name} "
            f"({gap_relation} at {current_clock}). "
        )
    else:
        headline = f"Live broadcast · Coaching {team_name} ({gap_relation} at {current_clock}). "

    if active_checkpoint and active_checkpoint.get('prediction'):
        cp_min = active_checkpoint['cutoff_seconds'] // 60
        # Display boundary: legacy saved labels resolve to a stable side, then to the current name.
        cp_pred = localize_prediction(active_checkpoint['prediction'])
        headline += (
            f"Latest evaluated checkpoint ({cp_min}:00 {cp_pred['model']}) favors {cp_pred['predicted_winner']} "
            f"({TEAM_NAMES['team_a']} score {cp_pred['score_team_a'] * 100:.1f}%, "
            f"threshold {cp_pred['threshold'] * 100:.0f}%)."
        )
    elif snapshot['observed_seconds'] < 540:
        headline += "Waiting for the 9:00 checkpoint to lock the first evaluated ICT 324 model call."
    else:
        headline += "No evaluated winner checkpoint has been captured for this session. See checkpoint availability above."

    return {
        'ready': True,
        'focus_side': focus_side,
        'resolved_side': side_key,
        'resolved_team': team_name,
        'opponent_side': opp_side_key,
        'opponent_team': opp_name,
        'team_display': team_display,
        'feed_state': feed_state,
        'is_playback': is_playback,
        'historical_only': bool(suppressed),
        'actionable_suppressed': bool(suppressed),
        'suppression_reason': suppression_reason,
        'observed_scope': OBSERVED_SCOPE,
        'unobserved_scope': UNOBSERVED_SCOPE,
        'summary': headline,
        'active_checkpoint': active_checkpoint,
        'comeback_12m': comeback_12m,
        'telemetry': {
            'observed_seconds': current_obs,
            'team_souls': team_souls,
            'opponent_souls': opp_souls,
            'soul_gap': soul_gap,
            'soul_deficit': soul_deficit,
            'gap_delta_3min': gap_delta,
            'trend_available': trend_available,
            'trend_unavailable_reason': trend_unavailable_reason,
            'trend_from_seconds': earlier_obs,
            'trend_to_seconds': current_obs,
            'trend_interval_seconds': round(trend_interval_s, 2) if trend_interval_s is not None else None,
            'interval_minutes': interval_min,
            'team_kills': team_kills,
            'team_deaths': team_deaths,
            'team_assists': team_assists,
            'opponent_kills': opp_kills,
            'opponent_deaths': opp_deaths,
            'opponent_assists': opp_assists,
            'soul_spread': team_roster[0]['souls'] - team_roster[-1]['souls'],
        },
        'roster_roles': roster_roles_view,
        'teams_roster': teams_roster_view,
        'dead_heroes': dead_heroes,
        'disconnected_heroes': disconnected_heroes,
        'core_economy_fresh': core_economy_fresh,
        'numbers_window': numbers_window,
        'team_readiness': team_readiness,
        'death_telemetry_available': death_telemetry_available,
        'inventory_telemetry_available': inventory_telemetry_available,
        'item_catalog': item_catalog_summary,
        'core_items_summary': core_items_summary,
        'available_roles': available_roles,
        'role_scope': role_scope,
        'role_revision': role_revision,
        'objective_alerts': objective_alerts,
        'tower_cues': tower_cues,
        'plays': plays,
    }


def _default_playbook_cards():
    cards = [
        {
            'id': 'recover_economy',
            'eyebrow': 'Recover economy',
            'title': 'Farm safe waves toward the next item',
            'priority': 'STANDBY',
            'recommended': False,
            'suppressed': False,
            'assigned_roles': 'M1 Carry: Unassigned + Support: Unassigned',
            'unassigned_roles': ['M1 Carry', 'Support'],
            'action': 'Prioritize safe lane waves and nearby camps for your main scaler while a teammate covers the exit route.',
            'observed_evidence': 'Waiting for complete 12-player soul observations.',
            'unobserved_conditions': 'Not observed in feed: hero positions, lane wave locations, intended future item builds, cooldowns, and enemy rotations.',
            'why': 'Evaluated when the focus team trails by 2,500+ souls, the tagged M1 Carry trails the opposing farm leader by >1,000 souls, or the observed 3-minute soul gap drops by >1,200.',
            'abort': (
                'Abort if the coach sees a lane objective requiring immediate defense, '
                'multiple opponents collapsing on the farming lane, or carry falls under attack. '
                'Coach Override: Reallocate farm to secondary scaler if M1 Carry is hard-countered or denied.'
            ),
            'strategy_type': 'heuristic_recommendation',
            'causal_efficacy_proven': False,
        },
        {
            'id': 'trade_map_pressure',
            'eyebrow': 'Trade map pressure',
            'title': 'Pressure the opposite lane',
            'priority': 'STANDBY',
            'recommended': False,
            'suppressed': False,
            'assigned_roles': 'Split Pusher: Unassigned + Support: Unassigned',
            'unassigned_roles': ['Split Pusher', 'Support'],
            'action': 'Consider opposite-lane pressure only when the coach confirms the opponent committed elsewhere and a wave is in range.',
            'observed_evidence': 'Waiting for complete 12-player soul and cumulative K/D/A observations.',
            'unobserved_conditions': 'Not observed in feed: Guardian/Walker status, lane wave positions, enemy commitment, intended future items, and escape cooldowns.',
            'why': 'Evaluated only when economy recovery is not primary, the team trails by 1,500+ souls with unfavorable cumulative K/A or 3,500+ deficit, and a tagged Split Pusher has 6 or fewer deaths.',
            'abort': (
                'Abort if opponents disappear from the minimap, the pushing wave dies before objective range, '
                'escape cooldowns are down, or opponent initiates a 5v4 push on friendly base. '
                'Coach Override: Recall split pusher immediately if base structures are threatened.'
            ),
            'strategy_type': 'heuristic_recommendation',
            'causal_efficacy_proven': False,
        },
        {
            'id': 'fight_with_advantage',
            'eyebrow': 'Fight with an advantage',
            'title': 'Take a coach-confirmed isolated pick',
            'priority': 'CONDITIONAL CALL',
            'recommended': False,
            'suppressed': False,
            'assigned_roles': 'Initiator: Unassigned + Spirit Damage: Unassigned + M1 Carry: Unassigned',
            'unassigned_roles': ['Initiator', 'Spirit Damage', 'M1 Carry'],
            'action': 'Conditional only: engage an isolated opponent only when the coach confirms target isolation, nearby follow-up, and available abilities.',
            'observed_evidence': 'Waiting for complete 12-player soul and cumulative K/D/A observations.',
            'unobserved_conditions': 'Required coach confirmations (not observed in feed): target isolation, hero positions, ready abilities/ultimates, item timings, and enemy rotations.',
            'why': 'Always conditional because positions, target isolation, and cooldowns are not observed in the telemetry feed.',
            'abort': (
                'Abort if reinforcements can arrive quickly, engage or burst cooldowns are down, '
                'the fight sits under an enemy objective, or target activates invulnerability. '
                'Coach Override: Disengage immediately if opponent counter-initiates or target pops defensive active.'
            ),
            'strategy_type': 'heuristic_recommendation',
            'causal_efficacy_proven': False,
        },
    ]
    for card in cards:
        card['role_ids'] = list(PLAY_ROLE_IDS[card['id']])
        card['assigned_by_role'] = {}
        card['dead_heroes'] = []
    return cards
