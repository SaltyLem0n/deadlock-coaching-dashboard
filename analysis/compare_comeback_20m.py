"""Offline exploratory 9/12/15/20-minute comparison; released models are read-only."""
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'experiments/comeback-20m'
VERSION = ROOT / 'live-v2/models/live-v2-20261119-ranked500'
CUTOFFS = (540, 720, 900, 1200)
LOOKBACK = 180
MAX_LAG = 5.0
SEED = 336


def read_json(path):
    return json.loads(Path(path).read_bytes())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def asof_sample(samples, times, requested_seconds, max_lag=MAX_LAG):
    """Never use a future frame, interpolate or silently accept an old observation."""
    index = bisect_right(times, requested_seconds)-1
    if index < 0 or requested_seconds-times[index] > max_lag:
        return None
    return samples[index]


def totals(sample):
    players = sample['players']
    if len(players) != 12 or len({p['slot'] for p in players}) != 12:
        raise ValueError('Need twelve distinct players')
    counts = Counter(p['team'] for p in players)
    if counts != {2: 6, 3: 6}:
        raise ValueError('Need six players per side')
    if any(p.get('controller_stale') or type(p['souls']) is not int or p['souls'] < 0 for p in players):
        raise ValueError('Invalid or stale economy')
    return {team: sum(p['souls'] for p in players if p['team']==team) for team in (2, 3)}


def checkpoint_row(current, prior, cutoff, team_a_win):
    now, before = totals(current), totals(prior)
    if now[2] == now[3]:
        raise ValueError('Tied prediction checkpoint')
    trailing = 2 if now[2] < now[3] else 3
    opponent = 3 if trailing == 2 else 2
    deficit = now[opponent]-now[trailing]
    prior_deficit = before[opponent]-before[trailing]
    elapsed = current['observed_seconds']-prior['observed_seconds']
    if not 175 <= elapsed <= 185:
        raise ValueError('Invalid actual lookback interval')
    return {'checkpoint_seconds': cutoff, 'observed_seconds': current['observed_seconds'],
            'prior_observed_seconds': prior['observed_seconds'], 'actual_lookback_seconds': elapsed,
            'observation_lag_s': cutoff-current['observed_seconds'],
            'prior_lag_s': cutoff-LOOKBACK-prior['observed_seconds'],
            'trailing_live_team': trailing, 'soul_deficit': deficit,
            'prior_deficit_same_side': prior_deficit,
            'deficit_change_per_minute': (deficit-prior_deficit)/(elapsed/60),
            'trailing_team_won': int(bool(team_a_win) == (trailing == 2))}


def forward_folds(frame):
    """Five contiguous validation blocks after initial 50%; purge unfinished training games."""
    n = len(frame)
    initial = n//2
    for fold, val_indices in enumerate(np.array_split(np.arange(initial, n), 5), 1):
        if len(val_indices) == 0:
            raise ValueError('Empty validation fold')
        first = frame.iloc[val_indices[0]]['start_time_utc']
        candidates = np.arange(val_indices[0])
        train_indices = np.array([i for i in candidates if frame.iloc[i]['finish_bound_utc'] < first])
        if len(train_indices) < 20:
            raise ValueError('Too few completed earlier training matches after purging')
        yield fold, train_indices, val_indices, len(candidates)-len(train_indices)


def freeze_protocol():
    OUT.mkdir(parents=True, exist_ok=True)
    frozen = read_json(VERSION/'frozen_protocol.json')
    splits = frozen['split_manifest']['splits']
    development = splits['fit']+splits['tune']+splits['calibrate']
    assert len(set(development)) == len(development) == 400
    assert not set(development).intersection(splits['test'])
    spec = {
        'schema_version': 'comeback-20m-exploratory-1',
        'created_at_utc': datetime.now(timezone.utc).isoformat(),
        'scope': 'Development-only exploratory checkpoint comparison; not a reserved final-test result',
        'source_cohort': 'New live-v2 full histories, different from the older Oct28-Nov6 comeback cohort',
        'source_protocol_sha256': digest(VERSION/'frozen_protocol.json'),
        'development_match_ids': development, 'excluded_final_test_match_ids': splits['test'],
        'candidate_checkpoints_seconds': list(CUTOFFS), 'lookback_seconds': LOOKBACK,
        'asof_max_lag_seconds': MAX_LAG,
        'population': 'Same eligible ongoing-after20m matches at every cutoff; ties/missing frames excluded jointly',
        'inputs': ['soul_deficit', 'deficit_change_per_minute'],
        'trend_definition': 'Same currently trailing side at current and180s-prior frames; divide change by actual observed minutes',
        'target': 'Did the side trailing at this cutoff eventually win? May change between cutoffs.',
        'models': ['dummy_prior', 'logistic_deficit', 'logistic_deficit_and_trend'],
        'logistic_parameters': {'C': 1.0, 'solver': 'lbfgs', 'max_iter': 1000, 'random_state': SEED},
        'validation': 'First50% initial training; remaining50% in5contiguous expanding-window validation blocks',
        'purge': 'Train finish bound strictly before first validation start; bound=start+duration+max observed pause offset+120s',
        'finish_time_limitation': 'Conservative metadata/clock estimate, not exact provider outcome-publication timestamp',
        'metrics': ['pooled_Brier','AUROC','Brier_skill_vs_own_dummy','comeback_prevalence'],
        'uncertainty': 'Paired game bootstrap20minus12mean squared error,1000draws,seed336; conditional on fitted folds',
        'no_tuning_no_promotion': True, 'network_downloads': 0,
        'released_models_and_original_results_unchanged': True,
    }
    path = OUT/'protocol.json'
    if path.exists():
        prior = read_json(path)
        assert {k:v for k,v in prior.items() if k!='created_at_utc'} == {k:v for k,v in spec.items() if k!='created_at_utc'}
        return prior
    write_json(path, spec)
    return spec


def extract(spec):
    cohort = read_json(ROOT/'live-v2/cohort-500/cohort_manifest.json')
    meta = {m['match_id']:m for m in cohort['matches']}
    rows, excluded, sources = [], [], []
    for number, mid in enumerate(spec['development_match_ids'], 1):
        info = meta[mid]
        if info['duration_s'] <= max(CUTOFFS):
            excluded.append({'match_id':mid,'reason':'ended_at_or_before20m'})
            continue
        path = ROOT/'live-v2/cohort-500/matches'/f'{mid}.json'
        payload = path.read_bytes()
        sources.append({'match_id':mid,'sha256':hashlib.sha256(payload).hexdigest(),'bytes':len(payload)})
        data = json.loads(payload)
        del payload
        samples = data['samples']
        times = [s['observed_seconds'] for s in samples]
        assert all(a<=b for a,b in zip(times,times[1:]))
        requested = sorted(set(CUTOFFS)|{c-LOOKBACK for c in CUTOFFS})
        chosen = {t:asof_sample(samples,times,t) for t in requested}
        if any(s is None for s in chosen.values()):
            excluded.append({'match_id':mid,'reason':'missing_or_more_than5s_old_frame',
                             'requested_times':[t for t,s in chosen.items() if s is None]})
            continue
        pause_offset = max(0, max(float(s['engine_time_seconds'])-float(s['observed_seconds']) for s in samples))
        start = pd.Timestamp(info['start_time_utc'])
        finish = start+pd.Timedelta(seconds=info['duration_s']+pause_offset+120)
        match_rows = []
        try:
            for cutoff in CUTOFFS:
                row = checkpoint_row(chosen[cutoff],chosen[cutoff-LOOKBACK],cutoff,info['team_a_win'])
                match_rows.append({'match_id':mid,'start_time_utc':start.isoformat(),
                                   'finish_bound_utc':finish.isoformat(),**row})
        except ValueError as error:
            excluded.append({'match_id':mid,'reason':str(error)})
            continue
        rows.extend(match_rows)
        if number%40==0:
            print(f'Inspected {number}/400 development histories; matched {len(rows)//4}',flush=True)
    frame = pd.DataFrame(rows).sort_values(['start_time_utc','match_id','checkpoint_seconds'])
    assert frame['match_id'].nunique() >= 100 and not set(frame['match_id']).intersection(spec['excluded_final_test_match_ids'])
    frame.to_csv(OUT/'matched-checkpoints.csv',index=False)
    write_json(OUT/'extraction-receipt.json',{'source_files_read':sources,'exclusions':excluded,
        'exclusion_counts':dict(Counter(x['reason'] for x in excluded)),
        'development_matches_considered':400,'matched_unique_matches':frame['match_id'].nunique(),
        'rows':len(frame),'new_download_bytes':0,'reserved_final_test_histories_opened':0,
        'protocol_sha256':digest(OUT/'protocol.json'),'csv_sha256':digest(OUT/'matched-checkpoints.csv')})
    return frame


def compare(frame):
    all_predictions, fold_rows, score_rows = [], [], []
    models = {
        'dummy_prior': (DummyClassifier(strategy='prior'), ['soul_deficit']),
        'logistic_deficit': (make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000,random_state=SEED)),['soul_deficit']),
        'logistic_deficit_and_trend': (make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000,random_state=SEED)),
                                      ['soul_deficit','deficit_change_per_minute']),
    }
    for cutoff in CUTOFFS:
        part = frame[frame['checkpoint_seconds']==cutoff].sort_values(['start_time_utc','match_id']).reset_index(drop=True)
        part['start_time_utc'] = pd.to_datetime(part['start_time_utc'],utc=True,format='ISO8601')
        part['finish_bound_utc'] = pd.to_datetime(part['finish_bound_utc'],utc=True,format='ISO8601')
        for fold, train_i, val_i, purged in forward_folds(part):
            train, val = part.iloc[train_i],part.iloc[val_i]
            assert train['finish_bound_utc'].max() < val['start_time_utc'].min()
            assert train['trailing_team_won'].nunique()==2
            fold_rows.append({'checkpoint_seconds':cutoff,'fold':fold,'training_matches':len(train),
                'validation_matches':len(val),'purged_overlapping_training_matches':purged,
                'last_training_finish_bound_utc':train['finish_bound_utc'].max().isoformat(),
                'first_validation_start_utc':val['start_time_utc'].min().isoformat()})
            for name,(estimator,features) in models.items():
                fitted = clone(estimator).fit(train[features],train['trailing_team_won'])
                probs = fitted.predict_proba(val[features])[:,1]
                for (_,row),prob in zip(val.iterrows(),probs,strict=True):
                    all_predictions.append({'match_id':int(row['match_id']),'checkpoint_seconds':cutoff,
                        'fold':fold,'model':name,'trailing_live_team':int(row['trailing_live_team']),
                        'y_true':int(row['trailing_team_won']),'probability':float(prob)})
    predictions = pd.DataFrame(all_predictions)
    for (cutoff,name),group in predictions.groupby(['checkpoint_seconds','model'],sort=False):
        score_rows.append({'checkpoint_seconds':int(cutoff),'model':name,'validation_matches':len(group),
            'comebacks':int(group['y_true'].sum()),'comeback_rate':float(group['y_true'].mean()),
            'brier':float(brier_score_loss(group['y_true'],group['probability'])),
            'auroc':float(roc_auc_score(group['y_true'],group['probability'])) if group['y_true'].nunique()>1 else None})
    scores = pd.DataFrame(score_rows)
    bases = scores[scores['model']=='dummy_prior'].set_index('checkpoint_seconds')['brier']
    scores['brier_skill_vs_dummy'] = 1-scores['brier']/scores['checkpoint_seconds'].map(bases)
    predictions.to_csv(OUT/'validation-predictions.csv',index=False)
    scores.to_csv(OUT/'validation-scores.csv',index=False)
    pd.DataFrame(fold_rows).to_csv(OUT/'folds.csv',index=False)
    chosen = predictions[predictions['model']=='logistic_deficit_and_trend'].copy()
    chosen['error']=(chosen['probability']-chosen['y_true'])**2
    paired=chosen.pivot(index='match_id',columns='checkpoint_seconds',values='error')
    assert paired.notna().all().all()
    delta=(paired[1200]-paired[720]).to_numpy()
    rng=np.random.default_rng(SEED)
    ci=np.percentile(delta[rng.integers(0,len(delta),size=(1000,len(delta)))].mean(axis=1),[2.5,97.5])
    sides=chosen.pivot(index='match_id',columns='checkpoint_seconds',values='trailing_live_team')
    result={'completed_at_utc':datetime.now(timezone.utc).isoformat(),
        'claim_scope':'Exploratory forward validation on a new development cohort; not a final-test result',
        'matched_development_matches':frame['match_id'].nunique(),
        'unique_out_of_fold_matches':len(paired),'scores':scores.to_dict('records'),
        'paired20minus12_brier':float(delta.mean()),'paired_game_bootstrap95ci':[float(x) for x in ci],
        'trailing_side_changed_12_to20_matches':int((sides[720]!=sides[1200]).sum()),
        'original_models_unchanged':True,'reserved_final_test_used':False,
        'caveats':['One narrow source time window on one day; historical game versions unknown.',
                   'Conditional on matches continuing beyond20minutes and having all required fresh frames; short games excluded.',
                   'Comeback target and prevalence can change by cutoff; lower raw Brier alone does not establish better timing.',
                   'Finish-time purging uses conservative metadata/clock bounds, not exact outcome publication times.',
                   'Bootstrap is conditional on fitted folds and does not measure all future-patch/training uncertainty.',
                   'Only economy/deficit and trend compared; this is separate from80feature continuous winner model.']}
    write_json(OUT/'results.json',result)
    print(scores.to_string(index=False),flush=True)
    print(json.dumps({k:v for k,v in result.items() if k not in ('scores','caveats')},indent=2),flush=True)
    return result


def main():
    spec=freeze_protocol()
    if '--protocol-only' in sys.argv:
        print('Protocol frozen before extracting checkpoint outcomes.')
        return
    if (OUT/'results.json').exists():
        raise FileExistsError('This exploratory result already exists. Use a new explicitly versioned experiment for changes.')
    if '--reuse-extraction' in sys.argv:
        evidence=read_json(OUT/'extraction-receipt.json')
        assert evidence['protocol_sha256']==digest(OUT/'protocol.json')
        assert evidence['csv_sha256']==digest(OUT/'matched-checkpoints.csv')
        frame=pd.read_csv(OUT/'matched-checkpoints.csv')
        assert set(frame['match_id']).issubset(spec['development_match_ids'])
        assert not set(frame['match_id']).intersection(spec['excluded_final_test_match_ids'])
    else:
        frame=extract(spec)
    compare(frame)


if __name__=='__main__':
    main()
