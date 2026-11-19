"""Codex's offline independent recount of Agy's saved LDO-v1 experiment.

No collection, training, model scoring, or mutation of Agy's frozen artifacts.
Recomputes metrics from rounded saved probabilities with exact per-match weights.
Reconstructs final-test state membership from saved telemetry/objective events.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

ROOT = Path(__file__).resolve().parents[1]
EXP = ROOT / 'experiments/late-game-death-objectives/ldo-v1'
OUT = EXP / 'codex-review'
COLS = {
    'soul_lead_logistic': 'p_soul_lead', 'step1_base': 'p_step1',
    'step2_death': 'p_step2', 'step3_objectives': 'p_step3',
    'step4_additive': 'p_step4', 'step5_interactions': 'p_step5_cal',
    'v2_full_80': 'p_v2_80_cal',
}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ts(value):
    return datetime.fromisoformat(value).timestamp()


def independent_objectives(meta, t):
    """Only timestamped destruction counts; never final damage/masks/winner."""
    counts = {side: Counter() for side in ('team_a', 'team_b')}
    events = meta.get('objectives')
    if not isinstance(events, list):
        return None
    for event in events:
        when = event.get('destroyed_time_s')
        if when is None or not (0 < float(when) <= t):
            continue
        side = {'Team0': 'team_a', 'Team1': 'team_b'}.get(event.get('team'))
        assert side is not None, event.get('team')
        name = event.get('team_objective', '')
        for prefix, kind in [('TitanShieldGenerator', 'shrine'), ('BarrackBoss', 'base'),
                             ('Tier1', 'guardian'), ('Tier2', 'walker'), ('Titan', 'patron')]:
            if name.startswith(prefix):
                counts[side][kind] += 1
                break
    return counts


def run():
    OUT.mkdir(exist_ok=True)
    start_hashes = {str(p.relative_to(ROOT)): sha(p) for p in [
        EXP/'protocol.json', EXP/'RESULTS_SUMMARY.json', EXP/'final_test_predictions.csv.gz',
        ROOT/'live-v2/active-model.json', ROOT/'live-v2/budget/ledger.json',
        *sorted((ROOT/'deadlock_live/ldo').glob('*.py')),
    ]}
    protected = read(ROOT/'validation/notebook/protected-before.json')['files']
    assert all(sha(p) == h for p, h in protected.items())
    protocol = read(EXP/'protocol.json')
    body = {k: v for k, v in protocol.items() if k != 'protocol_hash'}
    canonical = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':'),
                                         ensure_ascii=False).encode()).hexdigest()
    assert canonical == protocol['protocol_hash']
    result = read(EXP/'RESULTS_SUMMARY.json')
    assert result['protocol_hash'] == canonical
    prior = read(EXP/'manifests/prior_exclusion_inventory.json')
    ict324 = Path(r'D:\SCHOOL DOCs\ICT 324\Deadlock Project')
    prior_sources = {
        'ict324_obj_exp_dev': ict324/'data-study/objective-experiment/development.csv',
        'ict324_obj_exp_fresh': ict324/'data-study/objective-experiment/fresh_test.csv',
        'ict324_obj_exp_audit': ict324/'data-study/objective-experiment/match_audit.csv',
        'local_models_clean': ROOT/'models/clean_matches.csv',
        'comeback_20m': ROOT/'experiments/comeback-20m/matched-checkpoints.csv',
    }
    source_ids = {k: set(pd.read_csv(p, usecols=['match_id']).match_id.astype(int))
                  for k, p in prior_sources.items()}
    old = read(ROOT/'live-v2/cohort-500/cohort_manifest.json')['matches']
    new = read(EXP/'cohort/cohort_manifest.json')['matches']
    source_ids['live_v2_cohort500'] = {int(m['match_id']) for m in old}
    source_ids['live_v2_pilot20'] = {int(p.stem) for p in (ROOT/'live-v2/pilot-20/matches').glob('*.json')}
    prior_union = set().union(*source_ids.values())
    assert prior_union == set(prior['excluded_match_ids'])
    assert {k: len(v) for k, v in source_ids.items()} == prior['counts_by_source']
    inventory = {int(m['match_id']): m for m in [*old, *new]}
    splits = {k: list(map(int, v)) for k, v in protocol['splits'].items()}
    all_ids = [mid for ids in splits.values() for mid in ids]
    assert len(all_ids) == len(set(all_ids)) == 1018
    final_ids = set(splits['final_test'])
    assert not final_ids.intersection(prior_union)
    boundaries = []
    for left, right in [('fit', 'tune'), ('tune', 'calibrate'), ('calibrate', 'final_test')]:
        right_start = min(ts(inventory[mid]['start_time_utc']) for mid in splits[right])
        assert max(ts(inventory[mid]['start_time_utc']) for mid in splits[left]) < right_start
        overlaps = [mid for mid in splits[left]
                    if ts(inventory[mid]['start_time_utc']) + inventory[mid]['duration_s'] >= right_start]
        boundaries.append({'left': left, 'right': right, 'overlapping_end_lower_bound_matches': len(overlaps),
                           'example_ids': overlaps[:8], 'pause_adjustment': 'not included; conservative lower bound'})
    days = Counter(inventory[mid]['start_time_utc'][:10] for mid in all_ids)
    predictions = pd.read_csv(EXP/'final_test_predictions.csv.gz')
    assert len(predictions) == 190332 and set(predictions.match_id) == final_ids
    assert not predictions.duplicated(['match_id', 'observed_seconds']).any()
    assert predictions.groupby('match_id').team_a_win.nunique().max() == 1
    for col in [*COLS.values(), 'p_step5_raw']:
        assert predictions[col].between(0, 1).all()
    recounted, paired = {}, {}
    for band, lo, hi in [('overall', 0, None), ('0-20', 0, 1200), ('20-30', 1200, 1800),
                         ('30-40', 1800, 2400), ('40+', 2400, None), ('30+', 1800, None)]:
        mask = predictions.observed_seconds.ge(lo)
        if hi is not None:
            mask &= predictions.observed_seconds.lt(hi)
        d = predictions.loc[mask]
        weights = 1 / d.groupby('match_id').match_id.transform('size')
        per_match = pd.DataFrame({'match_id': d.match_id, **{
            name: (d[col] - d.team_a_win)**2 for name, col in COLS.items()
        }}).groupby('match_id', sort=True).mean()
        scores = {}
        for name, col in COLS.items():
            p = np.clip(d[col].to_numpy(), 1e-15, 1-1e-15)
            y = d.team_a_win.to_numpy()
            loss = -(y*np.log(p)+(1-y)*np.log(1-p))
            scores[name] = {'brier': float(per_match[name].mean()),
                            'log_loss': float(np.average(loss, weights=weights)),
                            'auroc': float(roc_auc_score(y, p, sample_weight=weights))}
            saved = result['final_test']['models'][name]
            expected = saved['calibrated']['brier'] if band == 'overall' else (
                saved['time_bands'][band]['cal_brier'] if name != 'soul_lead_logistic' else
                result['final_test']['models']['step4_additive']['time_bands'][band]['soul_brier'])
            assert abs(scores[name]['brier'] - expected) < (1e-6 if band == 'overall' else 6e-6)
        draws = np.random.default_rng(42).integers(0, len(per_match), size=(1000, len(per_match)))
        comparisons = {}
        for a, b in [('step4_additive', 'soul_lead_logistic'), ('step4_additive', 'step1_base'),
                     ('step5_interactions', 'step4_additive')]:
            diff = (per_match[a]-per_match[b]).to_numpy()
            ci = np.quantile(diff[draws].mean(axis=1), [.025, .975])
            comparisons[f'{a}_minus_{b}'] = {'delta': float(diff.mean()),
                'ci95_low': float(ci[0]), 'ci95_high': float(ci[1]), 'n_matches': len(per_match),
                'interval_includes_zero': bool(ci[0] <= 0 <= ci[1])}
        recounted[band] = {'frames': len(d), 'unique_matches': len(per_match), 'models': scores}
        paired[band] = comparisons
    print('Saved prediction metrics and paired Brier intervals recounted.', flush=True)
    # Independent state reconstruction, streaming one local match at a time.
    # Team B is also described, with winner and economy perspectives reversed.
    state_rows, data_hashes, acquisitions, sample_checks = [], {}, [], Counter()
    for ordinal, mid in enumerate(splits['final_test'], 1):
        file = EXP/'cohort/matches'/f'{mid}.json'
        if not file.exists():
            file = ROOT/'live-v2/cohort-500/matches'/f'{mid}.json'
        raw = file.read_bytes()
        data_hashes[str(file.relative_to(ROOT))] = hashlib.sha256(raw).hexdigest()
        match = json.loads(raw)
        meta = match['metadata']
        assert meta['match_mode'] == 'Ranked' and meta['team_a_win'] in [0, 1]
        assert int(meta['match_id']) == mid
        assert meta['team_a_win'] == inventory[mid]['team_a_win']
        acquisitions.append(meta.get('retrieved_at_utc'))
        obj_path = EXP/'raw/objectives_metadata'/f'{mid}.json'
        data_hashes[str(obj_path.relative_to(ROOT))] = sha(obj_path)
        obj = read(obj_path)
        assert obj['match_id'] == mid and obj['winning_team'] == meta['winning_team']
        samples = [s for s in match['samples'] if s['feature_coverage'].get('valid_for_ml') is True
                   and float(s['observed_seconds']) < meta['duration_s']]
        rows = predictions[predictions.match_id.eq(mid)]
        assert len(samples) == len(rows)
        assert np.allclose([s['observed_seconds'] for s in samples], rows.observed_seconds, atol=.000500001, rtol=0)
        assert rows.team_a_win.eq(meta['team_a_win']).all()
        for sample, (_, pred) in zip(samples, rows.iterrows()):
            sample_checks['frames'] += 1
            t = float(sample['observed_seconds'])
            if t < 1800:
                continue
            if any(p.get('life', {}).get('availability') != 'verified' or
                   p.get('life', {}).get('alive') not in [True, False] or
                   (p['life']['alive'] is False and p['life'].get('respawn_remaining_s') is None)
                   for p in sample['players']):
                sample_checks['late_frames_missing_life'] += 1
                continue
            state = independent_objectives(obj, t)
            assert state is not None
            f = sample['features']
            for side, other in [('team_a', 'team_b'), ('team_b', 'team_a')]:
                players = [p for p in sample['players'] if p['side'] == side]
                assert len(players) == 6
                rem = []
                for player in players:
                    life = player['life']
                    assert life['availability'] == 'verified'
                    assert life['alive'] in [True, False]
                    rem.append(0 if life['alive'] else float(life['respawn_remaining_s']))
                exposure = bool(state[side]['base'] or state[side]['shrine'] or state[side]['patron'])
                deficit = exposure or state[side]['walker'] > state[other]['walker']
                for cutoff in [45, 60]:
                    long = max(rem) >= cutoff
                    label = ('both' if long and deficit else 'long_respawn_only' if long else
                             'objective_deficit_only' if deficit else 'neither')
                    sign = 1 if side == 'team_a' else -1
                    state_rows.append({'match_id': mid, 'side': side, 'cutoff': cutoff, 'state': label,
                        'win': meta['team_a_win'] if side == 'team_a' else 1-meta['team_a_win'],
                        'souls_difference': sign * f['souls_difference'],
                        'opponent_alive': f[f'{other}_alive_count'],
                        'loss': (pred.p_step5_cal - meta['team_a_win'])**2})
        if ordinal % 25 == 0:
            print(f'Reconstructed saved states for {ordinal}/202 final matches.', flush=True)
    states = pd.DataFrame(state_rows)
    assert sample_checks['late_frames_missing_life'] == result['final_test']['combined_states_30p_45s']['missing_frames_in_band']
    state_summary = []
    for (side, cutoff, label), d in states.groupby(['side', 'cutoff', 'state']):
        per = d.groupby('match_id')[['win', 'loss', 'souls_difference', 'opponent_alive']].mean()
        item = {'side': side, 'cutoff': int(cutoff), 'state': label, 'frames': len(d),
                'unique_matches': len(per), 'win_rate_match_balanced': float(per.win.mean()),
                'brier_match_balanced': float(per.loss.mean()),
                'mean_souls_frame_weighted': float(d.souls_difference.mean()),
                'mean_souls_match_balanced': float(per.souls_difference.mean()),
                'mean_opponent_alive_frame_weighted': float(d.opponent_alive.mean())}
        state_summary.append(item)
        if side == 'team_a':
            saved = result['final_test'][f'combined_states_30p_{cutoff}s']['strata'][label]
            assert len(d) == saved['frames'] and len(per) == saved['unique_matches']
            assert abs(item['win_rate_match_balanced'] - saved['match_balanced_team_a_win_rate']) < 5.01e-5
            assert abs(item['mean_souls_frame_weighted'] - saved['mean_souls_difference']) < .05001
    pd.DataFrame(state_summary).to_csv(OUT/'recounted-state-strata.csv', index=False)
    counts = predictions.groupby('match_id').size()
    rounded_weight_error = abs(predictions.groupby('match_id').weight.sum()-1).max()
    assert all(sha(ROOT/p) == h for p, h in start_hashes.items())
    assert all(sha(p) == h for p, h in protected.items())
    payload = {
        'reviewed_at_utc': datetime.now(timezone.utc).isoformat(), 'reviewer': 'Codex',
        'scope': 'offline saved prediction/telemetry recount; no fitting or new model inference',
        'protocol_hash_verified': canonical, 'cohort_unique_matches': len(all_ids),
        'split_counts': {k: len(v) for k,v in splits.items()}, 'calendar_day_counts': dict(sorted(days.items())),
        'prior_ids_recounted_from_owning_sources': len(prior_union), 'final_prior_overlap': 0,
        'start_time_order_verified': True, 'partition_end_lower_bound_overlaps': boundaries,
        'final_metadata_acquired_before_protocol_freeze': sum(ts(v) < ts(protocol['frozen_at_utc']) for v in acquisitions if v),
        'historical_label_blinding': 'not established; metadata labels loaded before protocol write in runner',
        'final_matches_telemetry_recounted': len(acquisitions), 'final_frames_recounted': sample_checks['frames'],
        'late_frames_missing_life_excluded_from_strata': sample_checks['late_frames_missing_life'],
        'metrics': recounted, 'paired_match_bootstrap': paired,
        'bootstrap': {'replicates': 1000, 'seed': 42, 'resampling_unit': 'whole match',
                      'estimand': 'mean within-match mean squared probability error, recomputed in each band'},
        'saved_probability_precision': 6, 'metric_tolerance_overall': 1e-6,
        'rounded_csv_weight_max_per_match_sum_error': float(rounded_weight_error),
        'weight_policy': 'recomputed 1/n within each match/band; rounded CSV weights not used',
        'stratification': state_summary, 'state_membership_note': 'frames exclusive, unique games overlap between states; two sides not independent',
        'protected_artifacts_unchanged': len(protected), 'source_and_frozen_artifact_hashes': start_hashes,
        'final_source_data_sha256': data_hashes,
        'network_requests': 0, 'model_refits': 0, 'new_prediction_scoring': 0,
        'assessment': 'share_with_caveats; protocol completion claim needs revision',
    }
    (OUT/'audit.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
    print(json.dumps({k: payload[k] for k in ['cohort_unique_matches','split_counts',
        'prior_ids_recounted_from_owning_sources','partition_end_lower_bound_overlaps',
        'final_metadata_acquired_before_protocol_freeze','final_frames_recounted',
        'protected_artifacts_unchanged','assessment']}, indent=2), flush=True)


if __name__ == '__main__':
    run()
