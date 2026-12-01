"""Versioned primary-model inference. Frozen training and final results stay immutable.

Historical rows are loaded only from the hash-verified development artifact.
Live objective entities do not establish complete destruction/Shrine history.
"""
import hashlib
import json
import math
from pathlib import Path

from .api import PROJECT
from .shared import shared_root


VERSION = 'browser-bulk-v1-balanced8000'
ARM = 'additive'
DATASET = 'bulk-development-balanced8000-v1'
LIVE_BLOCKERS = [
    'Complete as-of Guardian/Walker/Base/Patron destruction history is not verified live, especially after a late join.',
    'Shrine loss counts are not verified at spectator-observation time; active-match masks do not yet supply a verified aligned history.',
    'Economy/death projection uses the frozen formula on actual coarse observations; live source/cadence parity still needs empirical verification.',
]


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class MainModelRuntime:
    def __init__(self, config=None, root=None):
        self.root = Path(root) if root else shared_root()
        self.config_path = Path(config) if config else PROJECT / 'main-model.json'
        self.config = json.loads(self.config_path.read_text(encoding='utf-8'))
        self.bundle = None
        self.selected = None
        self._last_key = None
        self._last_score = None
        evidence = json.loads((PROJECT / 'experiments/browser-bulk' / VERSION / 'final-evaluation.json').read_text())
        metrics = evidence['bands']['all']['metrics']
        self.evaluation = {'games': evidence['bands']['all']['games'],
                           'brier': metrics['p_additive_cal']['brier'],
                           'baseline_brier': metrics['p_soul_lead']['brier'],
                           'class_prior_brier': metrics['p_class_prior']['brier'],
                           'auroc': metrics['p_additive_cal']['auroc'],
                           'log_loss': metrics['p_additive_cal']['log_loss'],
                           'match_balanced_accuracy': metrics['p_additive_cal']['accuracy'],
                           'source_file': 'experiments/browser-bulk/' + VERSION + '/final-evaluation.json',
                           'scope': 'availability-amended historical evaluation; not live accuracy'}

    def _load(self):
        if self.bundle is not None:
            return
        if (self.config.get('version') != VERSION or self.config.get('arm') != ARM
                or self.config.get('production_approved') is not False):
            raise ValueError('Unsupported primary-model configuration')
        candidates = [
            self.root / 'models' / VERSION,
            PROJECT / 'models' / VERSION,
            PROJECT / 'model' / VERSION,
        ]
        folder = next((p for p in candidates if (p / 'candidate.joblib').is_file()), self.root / 'models' / VERSION)
        freeze = json.loads((folder / 'candidate-freeze.json').read_text())
        actual = digest(folder / 'candidate.joblib')
        if actual != self.config['candidate_sha256'] or actual != freeze['candidate_sha256']:
            raise ValueError('Primary candidate hash does not match its immutable freeze')
        for relative, expected in freeze['source_hashes'].items():
            if digest(PROJECT / relative) != expected:
                raise ValueError('Frozen prediction source changed: ' + relative)
        import joblib
        self.bundle = joblib.load(folder / 'candidate.joblib')
        arm = self.bundle['models'][ARM]
        self.selected = arm['families'][arm['selected_family']]

    def status(self, *, mode=None, reason=None, observed_seconds=None):
        return {
            'available': False, 'model_version': VERSION, 'arm': ARM,
            'primary': True, 'production_approved': False,
            'mode': mode, 'observed_seconds': observed_seconds,
            'reason': reason or 'Main model needs source-equivalent historical observations; live input parity is not yet verified.',
            'live_blockers': list(LIVE_BLOCKERS),
            'evaluation': dict(self.evaluation),
        }

    def predict(self, row=None, *, mode=None, stale=False, paused=False,
                coached_team='team_a', source=None, live_projection=None):
        result = self.status(mode=mode, observed_seconds=(row or {}).get('observed_seconds'))
        if live_projection is not None:
            result['live_input_status'] = dict(live_projection)
            if result['observed_seconds'] is None:
                result['observed_seconds'] = live_projection.get('observed_seconds')
        if stale or paused:
            result['reason'] = 'Primary estimate suppressed: stale, stopped, disconnected or game-paused observation.'
            return result
        if (mode != 'recorded' or source != 'hash_verified_development_metadata') and (mode != 'manual' or source != 'manual_feature_input'):
            return result
        if row is None:
            result['reason'] = 'Waiting for a verified historical metadata observation or valid manual feature row.'
            return result
        try:
            self._load()
            from .bulk.features import GROUPS
            columns = self.selected['columns']
            if not set(columns).issubset(row):
                raise ValueError('Required primary-model columns are missing')
            # Structural null growth/first-observation death intervals are exactly
            # how the frozen importer represents unavailable lookbacks. Objective
            # history and current core values require actual observations.
            required = set(GROUPS['objectives']) | (set(GROUPS['base']) - set(GROUPS['base'][-3:]))
            for name in required:
                value = row.get(name)
                if isinstance(value, bool) or value is None or not math.isfinite(float(value)):
                    raise ValueError('Required observed feature is unavailable: ' + name)
            at = float(row['observed_seconds'])
            if not math.isfinite(at) or at <= 0 or float(row['elapsed_seconds']) != at:
                raise ValueError('Observed time and feature time must agree')
            values = [float(row[k]) if row[k] is not None else float('nan') for k in columns]
            if any(math.isinf(v) for v in values):
                raise ValueError('Infinite feature value')
            key = tuple(None if math.isnan(v) else v for v in values)
            if mode == 'manual' or key != self._last_key:
                import numpy as np
                from threadpoolctl import threadpool_limits
                from .v2.model import extract_positive_class_proba
                with threadpool_limits(limits=2):
                    x = self.selected['preprocessor'].transform(np.asarray([values], dtype=float))
                    raw = extract_positive_class_proba(self.selected['estimator'], x)
                    p = float(self.selected['calibrator'].predict_proba(raw)[0])
                if not math.isfinite(p) or not 0 <= p <= 1:
                    raise ValueError('Invalid calibrated probability')
                if mode != 'manual':
                    self._last_key, self._last_score = key, p
            else:
                p = self._last_score
            if coached_team not in ('team_a', 'team_b'):
                coached_team = 'team_a' if row['net_worth_a'] <= row['net_worth_b'] else 'team_b'
            qualification = (
                'Explicit manual feature input prediction using frozen main model; not observed live data.'
                if mode == 'manual'
                else 'Recorded historical metadata inference, not a current live broadcast.'
            )
            result.update(available=True, reason=None, family=self.bundle['models'][ARM]['selected_family'],
                          prob_team_a=p, prob_team_b=1-p, coached_team=coached_team,
                          prob_coached_team=p if coached_team == 'team_a' else 1-p,
                          source=source, feature_count=len(columns),
                          observed_seconds=at,
                          qualification=qualification)
        except (ValueError, OSError, KeyError) as error:
            result['reason'] = str(error)
        return result

    def predict_baselines(self, net_worth_diff: float) -> dict:
        """Evaluate fitted serialized benchmark baselines (class prior and soul lead logistic)."""
        self._load()
        res = {}
        baselines = self.bundle.get('baselines', {})
        if 'class_prior' in baselines:
            res['class_prior'] = float(baselines['class_prior'].predict_proba(1)[0])
        if 'soul_lead' in baselines:
            import numpy as np
            res['soul_lead'] = float(baselines['soul_lead'].predict_proba(np.asarray([float(net_worth_diff)]))[0])
        return res

    def demo(self):
        """Deterministic fitting-game demo; chosen by identity/duration, never score.

        Uses the local development parquet when available with duckdb, and falls back
        to the hash-verified sanitized JSON fixture (Match 108000206) for hosted/portable
        checkouts where bulky datasets and duckdb are intentionally excluded.
        """
        self._load()
        folder = self.root / 'datasets' / DATASET
        has_local_dataset = (folder / 'manifest.json').is_file() and (folder / 'features.parquet').is_file()
        if has_local_dataset:
            try:
                import duckdb
            except ImportError:
                duckdb = None
        else:
            duckdb = None

        if has_local_dataset and duckdb is not None:
            manifest = json.loads((folder / 'manifest.json').read_text())
            for file, field in [('features.parquet', 'features_sha256'), ('matches.json', 'matches_sha256')]:
                if digest(folder / file) != manifest[field]:
                    raise ValueError('Historical demo source hash mismatch: ' + file)
            games = json.loads((folder / 'matches.json').read_text())
            fitting = set(self.bundle['protocol']['main_partitions']['splits']['fit'])
            game = min((g for g in games if g['match_id'] in fitting and g['duration_s'] >= 1800),
                       key=lambda g: g['match_id'])
            con = duckdb.connect()
            try:
                frame = con.execute('SELECT * FROM read_parquet(?) WHERE match_id=? ORDER BY observed_seconds',
                                    [str(folder / 'features.parquet'), game['match_id']]).df()
            finally:
                con.close()
            rows = []
            for record in frame.to_dict(orient='records'):
                # Strip outcome and all later metadata before exposing inference rows.
                row = {name: (None if record[name] is None or not math.isfinite(float(record[name]))
                              else float(record[name])) for name in self.selected['columns']}
                row['observed_seconds'] = float(record['observed_seconds'])
                rows.append(row)
            return {'match_id': game['match_id'], 'bulk_rows': rows,
                    'source': 'hash_verified_development_metadata', 'dataset': DATASET,
                    'source_features_sha256': manifest['features_sha256']}

        # Hosted / portable fallback: hash-verified sanitized fixture for Match 108000206
        fixture_dir = PROJECT / 'models' / VERSION
        manifest_path = fixture_dir / 'demo-match-108000206.manifest.json'
        fixture_path = fixture_dir / 'demo-match-108000206.json'
        if not manifest_path.is_file() or not fixture_path.is_file():
            raise FileNotFoundError('Historical demo dataset and sanitized fixture are both unavailable')
        fmanifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        if digest(fixture_path) != fmanifest.get('fixture_sha256'):
            raise ValueError('Sanitized historical demo fixture hash mismatch')
        demo_data = json.loads(fixture_path.read_text(encoding='utf-8'))
        if demo_data.get('match_id') != fmanifest.get('match_id'):
            raise ValueError('Sanitized historical demo fixture match_id mismatch')
        return demo_data


def build_manual_feature_row(payload: dict) -> dict:
    """Validate user inputs and construct the 42-feature row with derived differences.

    Rejects non-finite values, out-of-range stats, or impossible objective states.
    Strictly preserves frozen feature definitions:
    - Base exposure is strictly: any(base_lost, shrine_lost, patron_lost) > 0.
    - Growth lookback and death history observations have independent availability semantics.
    All inputs are strictly ephemeral in-memory processing with zero user-input persistence.
    """
    if not isinstance(payload, dict) or not payload:
        raise ValueError('Payload must be a non-empty dictionary of feature values')

    def check_bool(val, key):
        if val is None:
            return False
        if isinstance(val, str):
            raise TypeError(f'{key} cannot be a string')
        if isinstance(val, bool):
            return val
        if isinstance(val, (int, float)):
            if val in (0, 0.0):
                return False
            if val in (1, 1.0):
                return True
        raise TypeError(f'{key} must be a boolean or 0/1 flag')

    def parse_float(key, min_val=0.0, max_val=1000000.0, default=None):
        if key not in payload:
            if default is not None:
                return default
            raise KeyError(f'Missing required field: {key}')
        val = payload[key]
        if val is None:
            if default is not None:
                return default
            raise ValueError(f'{key} cannot be None')
        if isinstance(val, (bool, str)):
            raise TypeError(f'{key} must be a numeric float, got {type(val).__name__}')
        f_val = float(val)
        if not math.isfinite(f_val) or f_val < min_val or f_val > max_val:
            raise ValueError(f'{key}={f_val} out of bounds [{min_val}, {max_val}]')
        return f_val

    def parse_count(key, min_val=0, max_val=200):
        if key not in payload:
            raise KeyError(f'Missing required count field: {key}')
        val = payload[key]
        if val is None or isinstance(val, (bool, str)):
            raise TypeError(f'{key} must be an integer count')
        f_val = float(val)
        if not math.isfinite(f_val) or not f_val.is_integer():
            raise ValueError(f'{key} must be an integer, got {val}')
        i_val = int(f_val)
        if i_val < min_val or i_val > max_val:
            raise ValueError(f'{key}={i_val} out of bounds [{min_val}, {max_val}]')
        return float(i_val)

    # Match time guardrail: the saved training/evaluation rows span elapsed 180s to 4,200s.
    elapsed_val = payload.get('elapsed_seconds')
    if elapsed_val is None:
        elapsed_val = payload.get('observed_seconds')
    if elapsed_val is None or isinstance(elapsed_val, (bool, str)):
        raise TypeError('elapsed_seconds must be a numeric value')
    elapsed = float(elapsed_val)
    if not math.isfinite(elapsed) or elapsed < 180.0 or elapsed > 4200.0:
        raise ValueError('elapsed_seconds must be between 180 (3:00) and 4200 (70:00), the range covered by the saved model data')

    # Required current team stats
    nw_a = parse_float('net_worth_a', 0.0, 500000.0)
    nw_b = parse_float('net_worth_b', 0.0, 500000.0)
    kills_a = parse_count('kills_a', 0, 200)
    kills_b = parse_count('kills_b', 0, 200)
    deaths_a = parse_count('deaths_a', 0, 200)
    deaths_b = parse_count('deaths_b', 0, 200)
    assists_a = parse_count('assists_a', 0, 400)
    assists_b = parse_count('assists_b', 0, 400)
    std_a = parse_float('souls_std_a', 0.0, 100000.0)
    std_b = parse_float('souls_std_b', 0.0, 100000.0)

    # Required objective destruction counts (current 3-lane map; saved data maxima: 3/3/3/2/1 per side)
    guard_a = parse_count('guardian_lost_a', 0, 3)
    guard_b = parse_count('guardian_lost_b', 0, 3)
    walk_a = parse_count('walker_lost_a', 0, 3)
    walk_b = parse_count('walker_lost_b', 0, 3)
    base_a = parse_count('base_lost_a', 0, 3)
    base_b = parse_count('base_lost_b', 0, 3)
    shrine_a = parse_count('shrine_lost_a', 0, 2)
    shrine_b = parse_count('shrine_lost_b', 0, 2)
    patron_a = parse_count('patron_lost_a', 0, 1)
    patron_b = parse_count('patron_lost_b', 0, 1)

    # Deadlock mechanics lane progression invariants:
    if walk_a > guard_a:
        raise ValueError('walker_lost_a cannot exceed guardian_lost_a in Deadlock lane progression')
    if walk_b > guard_b:
        raise ValueError('walker_lost_b cannot exceed guardian_lost_b in Deadlock lane progression')
    if base_a > walk_a:
        raise ValueError('base_lost_a cannot exceed walker_lost_a')
    if base_b > walk_b:
        raise ValueError('base_lost_b cannot exceed walker_lost_b')
    if patron_a > 0 and shrine_a < 1:
        raise ValueError('patron_lost_a requires at least 1 shrine destroyed')
    if patron_b > 0 and shrine_b < 1:
        raise ValueError('patron_lost_b requires at least 1 shrine destroyed')

    # Frozen definition: base exposure is strictly any(base_lost, shrine_lost, patron_lost) > 0
    exp_a = 1.0 if (base_a > 0.0 or shrine_a > 0.0 or patron_a > 0.0) else 0.0
    exp_b = 1.0 if (base_b > 0.0 or shrine_b > 0.0 or patron_b > 0.0) else 0.0

    if 'base_exposed_a' in payload and payload['base_exposed_a'] is not None:
        if float(payload['base_exposed_a']) != exp_a:
            raise ValueError(f'Inconsistent base_exposed_a override: expected {exp_a} based on base/shrine/patron losses')
    if 'base_exposed_b' in payload and payload['base_exposed_b'] is not None:
        if float(payload['base_exposed_b']) != exp_b:
            raise ValueError(f'Inconsistent base_exposed_b override: expected {exp_b} based on base/shrine/patron losses')

    # Independent growth history: previous_snapshot_available
    prev_avail = check_bool(payload.get('previous_snapshot_available', False), 'previous_snapshot_available')
    if prev_avail:
        growth_a = parse_float('souls_growth_a', -50000.0, 100000.0)
        growth_b = parse_float('souls_growth_b', -50000.0, 100000.0)
        growth_diff = growth_a - growth_b
    else:
        growth_a = None
        growth_b = None
        growth_diff = None

    # Independent death history observation: interval and recent death increases
    d_int_val = payload.get('death_observation_interval_seconds')
    d_inc_a_val = payload.get('death_increase_since_previous_a')
    d_inc_b_val = payload.get('death_increase_since_previous_b')

    has_death_history = (d_int_val is not None or d_inc_a_val is not None or d_inc_b_val is not None)
    if has_death_history:
        if d_int_val is None or d_inc_a_val is None or d_inc_b_val is None:
            raise ValueError('Complete death interval and counts required when death history is present')
        death_int = parse_float('death_observation_interval_seconds', 10.0, 600.0)
        death_inc_a = parse_count('death_increase_since_previous_a', 0, 30)
        death_inc_b = parse_count('death_increase_since_previous_b', 0, 30)
        if death_inc_a > deaths_a or death_inc_b > deaths_b:
            raise ValueError('death_increase cannot exceed total deaths')
        death_inc_diff = death_inc_a - death_inc_b
    else:
        death_int = None
        death_inc_a = None
        death_inc_b = None
        death_inc_diff = None

    return {
        'elapsed_seconds': elapsed,
        'observed_seconds': elapsed,
        'previous_snapshot_available': float(prev_avail),
        'net_worth_a': nw_a,
        'net_worth_b': nw_b,
        'net_worth_diff': nw_a - nw_b,
        'kills_a': kills_a,
        'kills_b': kills_b,
        'kills_diff': kills_a - kills_b,
        'deaths_a': deaths_a,
        'deaths_b': deaths_b,
        'deaths_diff': deaths_a - deaths_b,
        'assists_a': assists_a,
        'assists_b': assists_b,
        'assists_diff': assists_a - assists_b,
        'souls_std_a': std_a,
        'souls_std_b': std_b,
        'souls_std_diff': std_a - std_b,
        'souls_growth_a': growth_a,
        'souls_growth_b': growth_b,
        'souls_growth_diff': growth_diff,
        'death_observation_interval_seconds': death_int,
        'death_increase_since_previous_a': death_inc_a,
        'death_increase_since_previous_b': death_inc_b,
        'death_increase_since_previous_diff': death_inc_diff,
        'guardian_lost_a': guard_a,
        'guardian_lost_b': guard_b,
        'guardian_lost_diff': guard_a - guard_b,
        'walker_lost_a': walk_a,
        'walker_lost_b': walk_b,
        'walker_lost_diff': walk_a - walk_b,
        'base_lost_a': base_a,
        'base_lost_b': base_b,
        'base_lost_diff': base_a - base_b,
        'shrine_lost_a': shrine_a,
        'shrine_lost_b': shrine_b,
        'shrine_lost_diff': shrine_a - shrine_b,
        'patron_lost_a': patron_a,
        'patron_lost_b': patron_b,
        'patron_lost_diff': patron_a - patron_b,
        'base_exposed_a': exp_a,
        'base_exposed_b': exp_b,
        'base_exposed_diff': exp_a - exp_b,
    }


PRESETS = {
    'balanced_midgame_12m': {
        'id': 'balanced_midgame_12m',
        'title': 'Balanced Mid-Game (12:00)',
        'description': 'Typical competitive state at the 12-minute mark; tight soul difference, 1 Guardian down each, even team death pace.',
        'provenance': 'ILLUSTRATIVE MANUAL INPUTS (invented scenario for interface demonstration; not live or measured cohort median)',
        'data': {
            'elapsed_seconds': 720.0,
            'previous_snapshot_available': 1.0,
            'net_worth_a': 52000.0,
            'net_worth_b': 51500.0,
            'kills_a': 14.0,
            'kills_b': 13.0,
            'deaths_a': 13.0,
            'deaths_b': 14.0,
            'assists_a': 22.0,
            'assists_b': 20.0,
            'souls_std_a': 2500.0,
            'souls_std_b': 2400.0,
            'souls_growth_a': 6200.0,
            'souls_growth_b': 6100.0,
            'death_observation_interval_seconds': 180.0,
            'death_increase_since_previous_a': 2.0,
            'death_increase_since_previous_b': 2.0,
            'guardian_lost_a': 1.0,
            'guardian_lost_b': 1.0,
            'walker_lost_a': 0.0,
            'walker_lost_b': 0.0,
            'base_lost_a': 0.0,
            'base_lost_b': 0.0,
            'shrine_lost_a': 0.0,
            'shrine_lost_b': 0.0,
            'patron_lost_a': 0.0,
            'patron_lost_b': 0.0,
            'coached_team': 'team_a',
        },
    },
    'comeback_underdog_15m': {
        'id': 'comeback_underdog_15m',
        'title': 'Comeback Underdog (15:00)',
        'description': 'Team A trailing by 7,000 souls at 15:00, down 2 Guardians and 1 Walker, but primary carry has high soul share.',
        'provenance': 'ILLUSTRATIVE MANUAL INPUTS (invented scenario for interface demonstration; not live or measured cohort median)',
        'data': {
            'elapsed_seconds': 900.0,
            'previous_snapshot_available': 1.0,
            'net_worth_a': 58000.0,
            'net_worth_b': 65000.0,
            'kills_a': 15.0,
            'kills_b': 22.0,
            'deaths_a': 22.0,
            'deaths_b': 15.0,
            'assists_a': 18.0,
            'assists_b': 30.0,
            'souls_std_a': 3800.0,
            'souls_std_b': 2600.0,
            'souls_growth_a': 6800.0,
            'souls_growth_b': 8200.0,
            'death_observation_interval_seconds': 180.0,
            'death_increase_since_previous_a': 4.0,
            'death_increase_since_previous_b': 2.0,
            'guardian_lost_a': 2.0,
            'guardian_lost_b': 1.0,
            'walker_lost_a': 1.0,
            'walker_lost_b': 0.0,
            'base_lost_a': 0.0,
            'base_lost_b': 0.0,
            'shrine_lost_a': 0.0,
            'shrine_lost_b': 0.0,
            'patron_lost_a': 0.0,
            'patron_lost_b': 0.0,
            'coached_team': 'team_a',
        },
    },
    'snowball_lead_18m': {
        'id': 'snowball_lead_18m',
        'title': 'Dominant Snowball Lead (18:00)',
        'description': 'Team A with a decisive 17,000 net worth advantage; Team B has lost 3 Guardians and 2 Walkers (Base not yet exposed).',
        'provenance': 'ILLUSTRATIVE MANUAL INPUTS (invented scenario for interface demonstration; not live or measured cohort median)',
        'data': {
            'elapsed_seconds': 1080.0,
            'previous_snapshot_available': 1.0,
            'net_worth_a': 85000.0,
            'net_worth_b': 68000.0,
            'kills_a': 32.0,
            'kills_b': 18.0,
            'deaths_a': 18.0,
            'deaths_b': 32.0,
            'assists_a': 45.0,
            'assists_b': 24.0,
            'souls_std_a': 3200.0,
            'souls_std_b': 2800.0,
            'souls_growth_a': 9500.0,
            'souls_growth_b': 6500.0,
            'death_observation_interval_seconds': 180.0,
            'death_increase_since_previous_a': 1.0,
            'death_increase_since_previous_b': 5.0,
            'guardian_lost_a': 0.0,
            'guardian_lost_b': 3.0,
            'walker_lost_a': 0.0,
            'walker_lost_b': 2.0,
            'base_lost_a': 0.0,
            'base_lost_b': 0.0,
            'shrine_lost_a': 0.0,
            'shrine_lost_b': 0.0,
            'patron_lost_a': 0.0,
            'patron_lost_b': 0.0,
            'coached_team': 'team_a',
        },
    },
    'early_first_snapshot_8m': {
        'id': 'early_first_snapshot_8m',
        'title': 'Early Game — First Snapshot (8:00)',
        'description': 'First recorded observation window; demonstrates model handling of structural missingness (no prior lookback).',
        'provenance': 'ILLUSTRATIVE MANUAL INPUTS (invented scenario for interface demonstration; not live or measured cohort median)',
        'data': {
            'elapsed_seconds': 480.0,
            'previous_snapshot_available': 0.0,
            'net_worth_a': 34000.0,
            'net_worth_b': 35000.0,
            'kills_a': 7.0,
            'kills_b': 8.0,
            'deaths_a': 8.0,
            'deaths_b': 7.0,
            'assists_a': 10.0,
            'assists_b': 12.0,
            'souls_std_a': 1800.0,
            'souls_std_b': 1900.0,
            'guardian_lost_a': 0.0,
            'guardian_lost_b': 0.0,
            'walker_lost_a': 0.0,
            'walker_lost_b': 0.0,
            'base_lost_a': 0.0,
            'base_lost_b': 0.0,
            'shrine_lost_a': 0.0,
            'shrine_lost_b': 0.0,
            'patron_lost_a': 0.0,
            'patron_lost_b': 0.0,
            'coached_team': 'team_a',
        },
    },
}

