"""Availability-amended final evaluation, with the original frozen files preserved.

Only the pre-recorded Part130 source replacement is permitted. The scoring body
below is a static copy of the frozen evaluator; a separate test compares its AST
after removing the explicit acquisition/provenance changes. No fit occurs here.
"""
from copy import deepcopy
from datetime import datetime, timezone
from importlib.metadata import version as package_version
import json
from pathlib import Path
import platform
import re

import duckdb
import joblib
import pandas as pd

from deadlock_live.bulk.evaluation import paired_intervals, reliability
from deadlock_live.bulk.features import ALL_FEATURES
from deadlock_live.bulk.selection import check_source_prefix
from deadlock_live.bulk.strata import describe
from deadlock_live.bulk.training import score, weights
from deadlock_live.shared import PROJECT, shared_root, sha256, atomic_json
from deadlock_live.v2.training import compute_point_metrics


def guard_final_files(files, candidate_version, amendment_path, amendment_sha256):
    """Validate the amended source pool before importing any final labels."""
    if Path(candidate_version).name != candidate_version:
        raise ValueError('Invalid candidate version')
    amendment_path = Path(amendment_path).resolve()
    if sha256(amendment_path) != amendment_sha256:
        raise ValueError('Availability amendment content changed')
    amendment = json.loads(amendment_path.read_text())
    if amendment.get('schema') != 1 or amendment['candidate_version'] != candidate_version:
        raise ValueError('Wrong availability amendment candidate/schema')
    folder = shared_root()/'models'/candidate_version
    freeze = json.loads((folder/'candidate-freeze.json').read_text())
    if sha256(folder/'candidate.joblib') != freeze['candidate_sha256']:
        raise ValueError('Frozen candidate content changed')
    if amendment['candidate_sha256'] != freeze['candidate_sha256']:
        raise ValueError('Amendment does not refer to the frozen candidate')
    protocol = PROJECT/'experiments/browser-bulk'/candidate_version/'development-protocol.json'
    if sha256(protocol) != freeze['development_protocol_sha256']:
        raise ValueError('Frozen development protocol changed')
    if amendment['frozen_development_protocol_sha256'] != freeze['development_protocol_sha256']:
        raise ValueError('Amendment does not refer to the frozen protocol')
    original_selection = PROJECT/'experiments/browser-bulk/final-source-selection-v1.json'
    if sha256(original_selection) != amendment['original_source_selection_sha256']:
        raise ValueError('Original source selection changed')
    declared = json.loads(protocol.read_text())
    for package, expected in declared.get('environment', {}).items():
        actual = platform.python_version() if package == 'python' else package_version(package)
        if actual != expected:
            raise ValueError('Frozen environment version changed: '+package)
    for name, expected in freeze['source_hashes'].items():
        if sha256(PROJECT/name) != expected:
            raise ValueError('Source changed after candidate freeze: '+name)

    plan = deepcopy(declared['final_source_selection'])
    original, replacement = amendment['original_part'], amendment['replacement_part']
    if original['partition'] != 130 or original['tier'] != 'primary':
        raise ValueError('Only the recorded primary Part130 replacement is supported')
    if {k:v for k,v in replacement.items() if k not in {'file','source_url','display_mb'}} != \
            {k:v for k,v in original.items() if k not in {'file','source_url','display_mb'}}:
        raise ValueError('Amendment changes more than source availability')
    if not re.fullmatch(r'\d{8}T\d{6}Z-[a-f0-9]{12}-0\.parquet', replacement['file']):
        raise ValueError('Replacement must be first shard (suffix0)')
    if replacement['source_url'] != ('https://data.deadlock-api.com/v1/tables/'
                                    'match_player/g3/base/part-130/'+replacement['file']):
        raise ValueError('Replacement must be the official same-partition source')
    indices = [i for i,p in enumerate(plan['parts']) if p == original]
    if len(indices) != 1:
        raise ValueError('Original Part130 does not match the frozen pool')
    plan['parts'][indices[0]] = replacement
    check_source_prefix([Path(p).name for p in files], plan)
    sources = {p['file']:p['source_url'] for p in plan['parts']}

    bound = datetime.fromisoformat(freeze['frozen_at_utc']).timestamp()
    amended_at = datetime.fromisoformat(amendment['recorded_at_utc']).timestamp()
    if amendment['candidate_frozen_at_utc'] != freeze['frozen_at_utc'] or amended_at <= bound:
        raise ValueError('Invalid amendment chronology')
    if amendment['replacement_not_yet_acquired'] is not True or amendment['new_final_predictions_exist'] is not False:
        raise ValueError('Amendment was not recorded before replacement acquisition/scoring')
    ledger = json.loads((shared_root()/'manifests/browser-acquisition-budget.json').read_text())
    failed = [a for a in ledger['attempts'] if a['name'] == amendment['failed_browser_attempt']
              and a['status'] == 'failed' and a['url'] == original['source_url']]
    if len(failed) != 1:
        raise ValueError('Missing recorded failed original transfer')
    old_hashes = {x['sha256'] for x in freeze['already_acquired_files']}
    receipts = []
    for name in files:
        path = Path(name).resolve()
        if not path.is_relative_to((shared_root()/'downloads').resolve()):
            raise ValueError('Final input is outside approved downloads')
        info = path.stat(); digest = sha256(path)
        file_bound = amended_at if path.name == replacement['file'] else bound
        if digest in old_hashes or min(info.st_ctime, info.st_mtime) <= file_bound:
            raise ValueError('File existed/acquired before its frozen acquisition boundary: '+path.name)
        attempts = [a for a in ledger['attempts'] if a['status'] == 'complete'
                    and a['url'] == sources[path.name] and a.get('sha256') == digest
                    and datetime.fromisoformat(a['reserved_at_utc']).timestamp() > bound
                    and datetime.fromisoformat(a['settled_at_utc']).timestamp() > file_bound]
        if path.name == replacement['file']:
            attempts = [a for a in attempts if a['name'] == amendment['replacement_browser_attempt']]
        if not attempts:
            raise ValueError('Missing post-boundary browser receipt: '+path.name)
        receipts.append({'file':path.name,'sha256':digest,'bytes':info.st_size,
                         'creation_time':info.st_ctime,'last_write_time':info.st_mtime,
                         'browser_attempt':attempts[0]['name'],'source_url':sources[path.name]})
    return freeze, receipts


def amendment_provenance(amendment_path, amendment_sha256):
    amendment_path = Path(amendment_path)
    return {'status':'availability-amended final evaluation; original source protocol preserved',
            'amendment_file':amendment_path.name,'amendment_sha256':amendment_sha256,
            'record':json.loads(amendment_path.read_text()),
            'amended_evaluator_sha256':sha256(Path(__file__)),
            'original_evaluator_sha256':sha256(PROJECT/'deadlock_live/bulk/evaluation.py'),
            'amended_importer_sha256':sha256(PROJECT/'deadlock_live/bulk/amended_importer.py'),
            'original_importer_sha256':sha256(PROJECT/'deadlock_live/bulk/importer.py'),
            'numeric_engine':'Frozen scoring and import transformation bodies retained; AST parity tests exclude only acquisition guard and provenance changes.'}


def score_final(candidate_version,files,dataset_version,amendment_path,amendment_sha256):
    freeze,acquisition=guard_final_files(files,candidate_version,amendment_path,amendment_sha256)
    folder=shared_root()/'models'/candidate_version
    evidence=PROJECT/'experiments/browser-bulk'/candidate_version
    if (evidence/'final-evaluation.json').exists():
        raise ValueError('Final evaluation already exists; recount saved probabilities instead of rerunning')
    from deadlock_live.bulk.amended_importer import import_amended_final
    bundle=joblib.load(folder/'candidate.joblib')
    final_boundary=bundle['protocol']['final_not_before_utc']
    final_upper=bundle['protocol']['final_before_exclusive_utc']
    final=import_amended_final(files,dataset_version,max_games=1200,per_day_cap=150,
            purpose='final_test',frozen_candidate=candidate_version,
            excluded_match_ids=freeze['all_previously_acquired_match_ids'],minimum_start_utc=final_boundary,
            maximum_start_utc=final_upper,amendment_path=amendment_path,amendment_sha256=amendment_sha256)
    dataset=shared_root()/'datasets'/dataset_version
    con=duckdb.connect();frame=con.read_parquet(str(dataset/'features.parquet')).df();con.close()
    games=json.loads((dataset/'matches.json').read_text())
    old=set(freeze['all_previously_acquired_match_ids'])
    if old.intersection(frame.match_id):raise ValueError('Previously examined final match')
    days=pd.to_datetime(frame.start_time_utc,utc=True).dt.date.nunique()
    if frame.match_id.nunique()<1000 or days<7:
        atomic_json(evidence/'final-support-shortfall.json',{'games':int(frame.match_id.nunique()),'days':int(days),
            'note':'Final labels have now been acquired; do not reuse them as untouched testing for changed models.'})
        raise ValueError('Fresh final support below1000games/7days; no scoring performed')
    lower=datetime.fromisoformat(bundle['protocol']['final_not_before_utc']).timestamp()
    if any(datetime.fromisoformat(g['start_time_utc']).timestamp()<lower for g in games):
        raise ValueError('Final starts before frozen boundary')
    pred=frame[['match_id','start_time_utc','observed_seconds','team_a_win','game_mode_version',*ALL_FEATURES]].copy()
    pred['weight']=weights(frame)
    pred['p_class_prior']=bundle['baselines']['class_prior'].predict_proba(len(frame))
    pred['p_soul_lead']=bundle['baselines']['soul_lead'].predict_proba(frame.net_worth_diff.to_numpy())
    for step,entry in bundle['models'].items():
        for family,model in entry['families'].items():
            raw,cal=score(model,frame)
            pred[f'p_{step}_{family}_raw']=raw;pred[f'p_{step}_{family}_cal']=cal
            if family==entry['selected_family']:
                pred[f'p_{step}_raw']=raw;pred[f'p_{step}_cal']=cal
    prediction_file=dataset/'frozen-final-predictions.csv.gz'
    pred.to_csv(prediction_file,index=False,float_format='%.17g',compression='gzip')
    result={'candidate_version':candidate_version,'scored_at_utc':datetime.now(timezone.utc).isoformat(),
            'candidate_sha256':freeze['candidate_sha256'],'acquisition_guard_receipts':acquisition,
            'final_dataset_version':dataset_version,'final_manifest_sha256':sha256(dataset/'manifest.json'),
            'predictions_sha256':sha256(prediction_file),'prediction_columns':list(pred),
            'prediction_precision':'17 significant digits; exact weights retained',
            'primary_comparison':'p_additive_cal minus p_soul_lead',
            'source_timing':'actual mixed-cadence metadata observations; no live5-second parity',
            'unsupported_features':bundle['protocol']['unsupported'],'bands':{}}
    probability_cols=[c for c in pred if c.startswith('p_')]
    for band,lo,hi in [('all',0,None),('0-20',0,1200),('20-30',1200,1800),
                        ('30-40',1800,2400),('40+',2400,None),('30+',1800,None)]:
        d=pred[pred.observed_seconds.ge(lo)&(True if hi is None else pred.observed_seconds.lt(hi))]
        if not len(d):continue
        w=weights(d);y=d.team_a_win.to_numpy()
        metrics={c:compute_point_metrics(y,d[c].to_numpy(),w) for c in probability_cols}
        pairs={}
        comparisons=[('p_additive_cal','p_soul_lead'),('p_products_cal','p_additive_cal'),
                     ('p_additive_cal','p_base_cal'),
                     ('p_transactions_cal','p_additive_cal'),('p_death_cal','p_base_cal'),
                     ('p_objectives_cal','p_base_cal'),('p_additive_lr_cal','p_base_lr_cal'),
                     ('p_additive_hgb_cal','p_base_hgb_cal')]
        for first,second in comparisons:
            pairs[first+'_minus_'+second]=paired_intervals(d,first,second)
        result['bands'][band]={'frames':len(d),'games':int(d.match_id.nunique()),
            'days':int(pd.to_datetime(d.start_time_utc,utc=True).dt.date.nunique()),
            'metrics':metrics,'paired_comparisons':pairs,
            'primary_reliability':reliability(y,d.p_additive_cal.to_numpy(),w)}
    result['status']='offline experimental; no activation; point estimates and paired uncertainty must both be reviewed'
    result['descriptive_context_analysis']=describe(pred)
    result['source_capability_limits']=[
        'Remaining respawn was not inferred from completed death duration.',
        'Transactions are not verified current inventory slots or power-spike values.',
        'Death_details histories undercounted some observed deaths and are excluded from death predictors.',
        'Exact cutoff/lookback availability varies by source; no uniform3-minute grid or fabricated lookback.',
        'Historical full client/patch versions are unknown; publication/version drift remains a limitation.']
    result['availability_amendment']=amendment_provenance(amendment_path,amendment_sha256)
    atomic_json(evidence/'final-evaluation.json',result)
    atomic_json(dataset/'evaluation.json',result)
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate-version', required=True)
    parser.add_argument('--dataset-version', required=True)
    parser.add_argument('--amendment', type=Path, required=True)
    parser.add_argument('--amendment-sha256', required=True)
    parser.add_argument('files', nargs='+')
    args = parser.parse_args()
    result = score_final(args.candidate_version, args.files, args.dataset_version,
                         args.amendment, args.amendment_sha256)
    print(json.dumps({'candidate':args.candidate_version, 'primary':result['bands']['all']['paired_comparisons']['p_additive_cal_minus_p_soul_lead']}))
