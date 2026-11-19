"""Development-only selection with nested forward folds and frozen candidate exports.

This module never downloads data or changes the dashboard's active model.
"""
from collections import Counter
from datetime import datetime,timezone
from importlib.metadata import version as package_version
import json
from pathlib import Path
import platform

import duckdb
import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from threadpoolctl import threadpool_limits

from deadlock_live.bulk.features import GROUPS,ALL_FEATURES
from deadlock_live.bulk.protocol import purged_partitions,expanding_folds,timestamp
from deadlock_live.bulk.exclusions import prior_inventory
from deadlock_live.bulk.selection import final_selection
from deadlock_live.bulk.strata import SPEC as STRATA_SPEC
from deadlock_live.bulk.timing import coverage as timing_coverage
from deadlock_live.shared import PROJECT,atomic_json,sha256,shared_root
from deadlock_live.v2.model import (FitOnlyPreprocessor,SigmoidCalibrator,extract_positive_class_proba,
                                    PREPROCESSOR_MODE_LR,PREPROCESSOR_MODE_HGB)
from deadlock_live.v2.training import ClassPriorBaseline,SoulLeadLogisticBaseline

LADDER={
    'base':GROUPS['base'],
    'death':GROUPS['base']+GROUPS['death'],
    'objectives':GROUPS['base']+GROUPS['objectives'],
    'additive':GROUPS['base']+GROUPS['death']+GROUPS['objectives'],
    'products':GROUPS['base']+GROUPS['death']+GROUPS['objectives']+GROUPS['interactions'],
    'transactions':GROUPS['base']+GROUPS['death']+GROUPS['objectives']+GROUPS['transactions'],
}
GRID=[{'name':f'lr_c_{c}','family':'lr','C':c} for c in (.1,1.,10.)]+[
    {'name':f'hgb_leaves_{n}','family':'hgb','leaves':n} for n in (15,31)]


def weights(frame):
    counts=frame.groupby('match_id').match_id.transform('size').to_numpy()
    return 1./counts


def brier(y,p,w):
    return float(np.average((np.asarray(y)-np.asarray(p))**2,weights=w))


def score(bundle,frame):
    X=frame[list(bundle['columns'])].to_numpy(dtype=float)
    raw=extract_positive_class_proba(bundle['estimator'],bundle['preprocessor'].transform(X))
    return raw,bundle['calibrator'].predict_proba(raw)


def fit_step(columns,fit,tune,cal):
    w=weights(fit);wt=weights(tune);wc=weights(cal)
    X=fit[list(columns)].to_numpy(dtype=float)
    yt=fit.team_a_win.to_numpy();best={};candidates=[]
    for spec in GRID:
        mode=PREPROCESSOR_MODE_LR if spec['family']=='lr' else PREPROCESSOR_MODE_HGB
        prep=FitOnlyPreprocessor(columns,mode=mode)
        transformed=prep.fit_transform(X,sample_weight=w)
        if spec['family']=='lr':
            model=LogisticRegression(C=spec['C'],max_iter=1000,solver='lbfgs',random_state=42)
        else:
            model=HistGradientBoostingClassifier(max_leaf_nodes=spec['leaves'],max_iter=200,
                learning_rate=.05,l2_regularization=1.,early_stopping=False,random_state=42)
        model.fit(transformed,yt,sample_weight=w)
        prediction=extract_positive_class_proba(model,prep.transform(tune[list(columns)].to_numpy(dtype=float)))
        loss=brier(tune.team_a_win,prediction,wt)
        rec={'spec':spec,'tune_brier_raw':loss};candidates.append(rec)
        current=best.get(spec['family'])
        if current is None or loss<current['tune_brier_raw']-1e-9:
            best[spec['family']]={'columns':columns,'preprocessor':prep,'estimator':model,**rec}
    for family,bundle in best.items():
        p=extract_positive_class_proba(bundle['estimator'],bundle['preprocessor'].transform(cal[list(columns)].to_numpy(dtype=float)))
        bundle['calibrator']=SigmoidCalibrator().fit(p,cal.team_a_win.to_numpy(),sample_weight=wc)
    selected='lr' if best['lr']['tune_brier_raw']<=best['hgb']['tune_brier_raw']+1e-9 else 'hgb'
    return {'selected_family':selected,'families':best,'candidate_scores':candidates}


def subset(frame,ids):
    return frame[frame.match_id.isin(ids)].copy()


def check_support(frame,minimum,stage):
    if frame.match_id.nunique()<minimum or frame.team_a_win.nunique()!=2:
        raise ValueError(f'Insufficient purged/class support in {stage}: {frame.match_id.nunique()} games')


def fit_ladder(frame,splits):
    parts={stage:subset(frame,ids) for stage,ids in splits.items()}
    for stage,minimum in [('fit',100),('tune',30),('calibrate',30)]:
        check_support(parts[stage],minimum,stage)
    models={}
    with threadpool_limits(limits=2):
        for name,cols in LADDER.items():
            models[name]=fit_step(cols,parts['fit'],parts['tune'],parts['calibrate'])
            print('Fitted',name,models[name]['selected_family'],flush=True)
        cp=ClassPriorBaseline().fit(parts['fit'].team_a_win.to_numpy(),weights(parts['fit']))
        soul=SoulLeadLogisticBaseline().fit(parts['fit'].net_worth_diff.to_numpy(),
                parts['fit'].team_a_win.to_numpy(),weights(parts['fit']))
    return models,{'class_prior':cp,'soul_lead':soul}


def prepare(dataset_version,candidate_version,final_not_before,final_before,selection_file):
    for name in (dataset_version,candidate_version):
        if Path(name).name!=name:raise ValueError('Expected a single version name')
    data=shared_root()/'datasets'/dataset_version
    manifest=json.loads((data/'manifest.json').read_text())
    if manifest['purpose']!='development_only':raise ValueError('Expected development data')
    if manifest['eligible_matches']<4000:raise ValueError('Need at least4000 eligible development games')
    if manifest['feature_order']!=list(ALL_FEATURES):raise ValueError('Dataset uses a superseded feature specification')
    for name in ('features.py','importer.py'):
        if manifest.get('input_code_sha256',{}).get(name)!=sha256(Path(__file__).parent/name):
            raise ValueError('Reimport with the frozen current feature/importer source before training')
    assert sha256(data/'features.parquet')==manifest['features_sha256']
    assert sha256(data/'matches.json')==manifest['matches_sha256']
    games=json.loads((data/'matches.json').read_text())
    span=(max(timestamp(g['start_time_utc']) for g in games)-min(timestamp(g['start_time_utc']) for g in games))/86400
    if span<14:raise ValueError('Development data must span at least14days')
    plan=purged_partitions(games,final_not_before)
    folds=expanding_folds(games)
    source_plan=final_selection(json.loads(Path(selection_file).read_text()),final_not_before,final_before)
    acquired_names={p.name for p in (shared_root()/'downloads').glob('*.parquet')}
    if acquired_names.intersection(p['file'] for p in source_plan['parts']):
        raise ValueError('Planned final files are already acquired; select genuinely unopened sources before fitting')
    lookup={g['match_id']:g for g in games}
    inner_plans={f['fold']:purged_partitions([lookup[mid] for mid in f['train_ids']],f['decision_boundary'])
                 for f in folds}
    # Fail before fitting any model if an availability-purged stage lacks support.
    for label,partition in [('main',plan),*[(f'fold{key}',value) for key,value in inner_plans.items()]]:
        for stage,minimum in [('fit',100),('tune',30),('calibrate',30)]:
            labels={lookup[mid]['team_a_win'] for mid in partition['splits'][stage]}
            if partition['counts'][stage]<minimum or len(labels)!=2:
                raise ValueError(f'Insufficient purged support in {label}/{stage}: {partition["counts"][stage]} games')
    output=shared_root()/'models'/candidate_version
    if output.exists():raise ValueError('Candidate version already exists')
    output.mkdir(parents=True)
    evidence=PROJECT/'experiments/browser-bulk'/candidate_version;evidence.mkdir(parents=True,exist_ok=False)
    non_browser_prior=prior_inventory(include_browser=False)
    atomic_json(evidence/'non-browser-prior-inventory.json',non_browser_prior)
    already_observed=set(non_browser_prior['match_ids'])
    reused=sorted(already_observed.intersection(g['match_id'] for g in games))
    con=duckdb.connect();frame=con.read_parquet(str(data/'features.parquet')).df();con.close()
    timing_support=timing_coverage(frame)
    source_names=['deadlock_live/bulk/features.py','deadlock_live/bulk/importer.py',
                  'deadlock_live/bulk/protocol.py','deadlock_live/bulk/training.py',
                  'deadlock_live/bulk/exclusions.py',
                  'deadlock_live/bulk/evaluation.py','deadlock_live/shared.py',
                  'deadlock_live/bulk/selection.py',
                  'deadlock_live/bulk/strata.py',
                  'deadlock_live/bulk/timing.py','requirements.txt','requirements-bulk.txt',
                  'deadlock_live/v2/model.py','deadlock_live/v2/training.py']
    protocol={'schema':1,'created_at_utc':datetime.now(timezone.utc).isoformat(),
        'dataset_version':dataset_version,'dataset_manifest_sha256':sha256(data/'manifest.json'),
        'candidate_version':candidate_version,'final_not_before_utc':final_not_before,
        'final_before_exclusive_utc':final_before,'final_source_selection':source_plan,
        'selection_manifest_sha256':sha256(selection_file),
        'development_reuse':{'new_relative_to_inventoried_non_browser_sources':len(games)-len(reused),
            'previously_observed_sampled_games':len(reused),'previously_observed_match_ids':reused,
            'inventory_sha256':sha256(evidence/'non-browser-prior-inventory.json'),
            'scope':'existing code-project histories/CSVs/JSON inventories, excluding browser parts and current shared derived datasets; not a claim about all worldwide or unregistered local data'},
        'primary_metric':'match-balanced calibrated Brier','raw_probabilities':'secondary only',
        'calibration':'separate sigmoid partition; never switch based on final results',
        'grid':GRID,'ladder':LADDER,'main_partitions':plan,'expanding_folds':folds,
        'inner_partitions':inner_plans,
        'source_hashes':{name:sha256(PROJECT/name) for name in source_names},
        'environment':{'python':platform.python_version(),**{p:package_version(p) for p in
                       ['scikit-learn','numpy','pandas','scipy','duckdb','joblib','threadpoolctl','matplotlib']}},
        'timing_coverage':timing_support,
        'final_requirements':{'minimum_games':1000,'minimum_utc_start_dates':7,
            'sample_cap_per_start_day':150,'maximum_final_games':1200,
            'exclude_all_previously_acquired_ids':True,'acquire_only_after_candidate_freeze':True},
        'bands_seconds':[[0,1200],[1200,1800],[1800,2400],[2400,None],[1800,None]],
        'bootstrap':{'replicates':1000,'seed':42,'unit':'whole game; start-day cluster sensitivity'},
        'descriptive_context_analysis':STRATA_SPEC,
        'coarse_timing':'actual mixed-cadence stat snapshots; require observed cutoff/lookback instead of inventing exact times',
        'death_timing':'cumulative snapshot changes over the actual previous shared interval; incomplete death-event histories excluded',
        'unsupported':['remaining respawn timer','verified owned slots/upgrade consumption','actual live parity']}
    atomic_json(evidence/'development-protocol.json',protocol)
    atomic_json(evidence/'timing-source-coverage.json',timing_support)
    cv_predictions=[];cv_receipts=[]
    # Model selection/calibration is nested inside every outer forward fold.
    for fold in folds:
        inner=inner_plans[fold['fold']]
        fit,baselines=fit_ladder(frame,inner['splits'])
        validation=subset(frame,fold['validation_ids'])
        record=validation[['match_id','start_time_utc','observed_seconds','team_a_win']].copy()
        record['fold']=fold['fold'];record['weight']=weights(validation)
        record['p_class_prior']=baselines['class_prior'].predict_proba(len(validation))
        record['p_soul_lead']=baselines['soul_lead'].predict_proba(validation.net_worth_diff.to_numpy())
        for name,entry in fit.items():
            raw,cal=score(entry['families'][entry['selected_family']],validation)
            record['p_'+name+'_raw']=raw;record['p_'+name+'_cal']=cal
        cv_predictions.append(record)
        cv_receipts.append({'fold':fold['fold'],'inner_partitions':inner,'outer':fold,
                            'selection':{k:{'selected_family':v['selected_family'],'candidates':v['candidate_scores']}
                                         for k,v in fit.items()}})
    import pandas as pd
    cv=pd.concat(cv_predictions,ignore_index=True)
    cv.to_csv(data/(candidate_version+'-development-predictions.csv.gz'),index=False,float_format='%.17g',compression='gzip')
    atomic_json(evidence/'forward-validation-folds.json',cv_receipts)
    models,baselines=fit_ladder(frame,plan['splits'])
    atomic_json(evidence/'candidate-selection.json',{k:{'selected_family':v['selected_family'],
        'candidates':v['candidate_scores']} for k,v in models.items()})
    bundle=output/'candidate.joblib'
    joblib.dump({'models':models,'baselines':baselines,'protocol':protocol,'active':False,
                 'status':'offline experimental; not a replacement for live-v2'},bundle)
    downloaded=[]
    for path in (shared_root()/'downloads').glob('*.parquet'):
        downloaded.append({'name':path.name,'bytes':path.stat().st_size,'sha256':sha256(path)})
    exclusions=prior_inventory()
    if any(sha256(PROJECT/name)!=h for name,h in protocol['source_hashes'].items()):
        raise ValueError('Source changed while training; this run cannot be frozen')
    if (sha256(data/'features.parquet')!=manifest['features_sha256'] or
            sha256(data/'matches.json')!=manifest['matches_sha256']):
        raise ValueError('Dataset changed while training; this run cannot be frozen')
    atomic_json(evidence/'prior-observed-ids.json',exclusions)
    freeze={'candidate_version':candidate_version,'frozen_at_utc':datetime.now(timezone.utc).isoformat(),
        'candidate_sha256':sha256(bundle),'development_protocol_sha256':sha256(evidence/'development-protocol.json'),
        'development_predictions_sha256':sha256(data/(candidate_version+'-development-predictions.csv.gz')),
        'fold_receipts_sha256':sha256(evidence/'forward-validation-folds.json'),
        'source_hashes':protocol['source_hashes'],'already_acquired_files':downloaded,
        'final_source_selection':source_plan,
        'development_acquired_match_ids':manifest['acquired_match_ids'],
        'all_previously_acquired_match_ids':exclusions['match_ids'],
        'next_action':'Acquire a separate later final cohort now; preserve all previous final exclusions.',
        'final_scored':False,'active':False}
    atomic_json(output/'candidate-freeze.json',freeze)
    atomic_json(evidence/'candidate-freeze.json',freeze)
    print(json.dumps({'candidate':candidate_version,'main_counts':plan['counts'],
                      'cv_validation_games':int(cv.match_id.nunique()),'final_scored':False}),flush=True)
    return freeze


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dataset-version',required=True);p.add_argument('--candidate-version',required=True)
    p.add_argument('--final-not-before',required=True);p.add_argument('--final-before',required=True)
    p.add_argument('--final-selection-manifest',required=True);args=p.parse_args()
    prepare(args.dataset_version,args.candidate_version,args.final_not_before,args.final_before,
            args.final_selection_manifest)
