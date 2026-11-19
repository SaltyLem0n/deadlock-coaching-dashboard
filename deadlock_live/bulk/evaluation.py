"""One frozen-candidate final evaluation; acquisition guards precede reading labels."""
from datetime import datetime,timezone
import json
from pathlib import Path
import platform
from importlib.metadata import version as package_version

import duckdb
import joblib
import numpy as np
import pandas as pd

from deadlock_live.bulk.training import score,weights
from deadlock_live.bulk.selection import check_source_prefix
from deadlock_live.bulk.features import ALL_FEATURES
from deadlock_live.bulk.strata import describe
from deadlock_live.shared import PROJECT,shared_root,sha256,atomic_json
from deadlock_live.v2.training import compute_point_metrics


def guard_final_files(files,candidate_version):
    if Path(candidate_version).name!=candidate_version:
        raise ValueError('Invalid candidate version')
    folder=shared_root()/'models'/candidate_version
    freeze=json.loads((folder/'candidate-freeze.json').read_text())
    if sha256(folder/'candidate.joblib')!=freeze['candidate_sha256']:
        raise ValueError('Frozen candidate content changed')
    protocol=PROJECT/'experiments/browser-bulk'/candidate_version/'development-protocol.json'
    if sha256(protocol)!=freeze['development_protocol_sha256']:
        raise ValueError('Frozen development protocol changed')
    declared=json.loads(protocol.read_text())
    for package,expected in declared.get('environment',{}).items():
        actual=platform.python_version() if package=='python' else package_version(package)
        if actual!=expected:
            raise ValueError('Frozen environment version changed: '+package)
    check_source_prefix([Path(p).name for p in files],declared['final_source_selection'])
    sources={p['file']:p['source_url'] for p in declared['final_source_selection']['parts']}
    ledger=json.loads((shared_root()/'manifests/browser-acquisition-budget.json').read_text())
    for name,h in freeze['source_hashes'].items():
        if sha256(PROJECT/name)!=h:
            raise ValueError('Source changed after candidate freeze: '+name)
    bound=datetime.fromisoformat(freeze['frozen_at_utc']).timestamp()
    old_hashes={x['sha256'] for x in freeze['already_acquired_files']}
    receipts=[]
    for name in files:
        path=Path(name).resolve()
        if not path.is_relative_to((shared_root()/'downloads').resolve()):
            raise ValueError('Final input is outside approved downloads')
        info=path.stat();digest=sha256(path)
        if digest in old_hashes or min(info.st_ctime,info.st_mtime)<=bound:
            raise ValueError('File existed/acquired before candidate freeze: '+path.name)
        attempts=[a for a in ledger['attempts'] if a['status']=='complete'
                  and a['url']==sources[path.name] and a.get('sha256')==digest
                  and datetime.fromisoformat(a['reserved_at_utc']).timestamp()>bound
                  and datetime.fromisoformat(a['settled_at_utc']).timestamp()>bound]
        if not attempts:
            raise ValueError('Missing post-freeze browser receipt: '+path.name)
        receipts.append({'file':path.name,'sha256':digest,'bytes':info.st_size,
                         'creation_time':info.st_ctime,'last_write_time':info.st_mtime,
                         'browser_attempt':attempts[0]['name'],'source_url':sources[path.name]})
    return freeze,receipts


def paired_intervals(frame,column,reference,replicates=1000):
    d=pd.DataFrame({'match_id':frame.match_id,
         'day':pd.to_datetime(frame.start_time_utc,utc=True).dt.strftime('%Y-%m-%d'),
         'loss':(frame[column]-frame.team_a_win)**2,
         'difference':(frame[column]-frame.team_a_win)**2-(frame[reference]-frame.team_a_win)**2})
    per=d.groupby('match_id',sort=True).agg(loss=('loss','mean'),difference=('difference','mean'),day=('day','first'))
    result={'games':len(per),'days':int(per.day.nunique()),'delta':float(per.difference.mean()),
            'brier':float(per.loss.mean()),'sparse_lt30_games':len(per)<30}
    if len(per)<2:
        return result
    draws=np.random.default_rng(42).integers(0,len(per),size=(replicates,len(per)))
    delta=per.difference.to_numpy()[draws].mean(axis=1)
    loss=per.loss.to_numpy()[draws].mean(axis=1)
    result['match_ci95']=np.quantile(delta,[.025,.975]).tolist()
    result['brier_ci95']=np.quantile(loss,[.025,.975]).tolist()
    days=per.groupby('day').agg(delta_sum=('difference','sum'),n=('difference','size'))
    if len(days)>=2:
        day_draws=np.random.default_rng(42).integers(0,len(days),size=(replicates,len(days)))
        day_delta=days.delta_sum.to_numpy()[day_draws].sum(axis=1)/days.n.to_numpy()[day_draws].sum(axis=1)
        result['start_day_cluster_ci95']=np.quantile(day_delta,[.025,.975]).tolist()
    result['interpretation']='negative favors first model; whole matches and start days, never independent frames'
    return result


def reliability(y,p,w):
    bins=[];ece=0.;total=float(w.sum())
    for i in range(10):
        mask=(p>=i/10)&(p<(i+1)/10 if i<9 else p<=1)
        if not np.any(mask):continue
        mass=float(w[mask].sum());pred=float(np.average(p[mask],weights=w[mask]));observed=float(np.average(y[mask],weights=w[mask]))
        bins.append({'lower':i/10,'upper':(i+1)/10,'weighted_mass':mass,
                     'mean_probability':pred,'observed_win_rate':observed})
        ece+=mass/total*abs(pred-observed)
    return {'ece_match_balanced':ece,'bins':bins}


def score_final(candidate_version,files,dataset_version):
    freeze,acquisition=guard_final_files(files,candidate_version)
    folder=shared_root()/'models'/candidate_version
    evidence=PROJECT/'experiments/browser-bulk'/candidate_version
    if (evidence/'final-evaluation.json').exists():
        raise ValueError('Final evaluation already exists; recount saved probabilities instead of rerunning')
    from deadlock_live.bulk.importer import import_development
    bundle=joblib.load(folder/'candidate.joblib')
    final_boundary=bundle['protocol']['final_not_before_utc']
    final_upper=bundle['protocol']['final_before_exclusive_utc']
    final=import_development(files,dataset_version,max_games=1200,per_day_cap=150,
            purpose='final_test',frozen_candidate=candidate_version,
            excluded_match_ids=freeze['all_previously_acquired_match_ids'],minimum_start_utc=final_boundary,
            maximum_start_utc=final_upper)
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
    atomic_json(evidence/'final-evaluation.json',result)
    atomic_json(dataset/'evaluation.json',result)
    return result


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--candidate-version',required=True);p.add_argument('--dataset-version',required=True)
    p.add_argument('files',nargs='+');args=p.parse_args()
    result=score_final(args.candidate_version,args.files,args.dataset_version)
    print(json.dumps({'candidate':args.candidate_version,'primary':result['bands']['all']['paired_comparisons']['p_additive_cal_minus_p_soul_lead']}))
