"""Separately coded recount of saved bulk-model probabilities; no fitting or scoring."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import numpy as np
import pandas as pd
from deadlock_live.shared import shared_root,sha256,atomic_json


def review(candidate):
    evidence=ROOT/'experiments/browser-bulk'/candidate
    result=json.loads((evidence/'final-evaluation.json').read_text())
    freeze=json.loads((shared_root()/'models'/candidate/'candidate-freeze.json').read_text())
    dataset=shared_root()/'datasets'/result['final_dataset_version']
    prediction=dataset/'frozen-final-predictions.csv.gz'
    assert sha256(prediction)==result['predictions_sha256']
    assert sha256(dataset/'manifest.json')==result['final_manifest_sha256']
    assert sha256(shared_root()/'models'/candidate/'candidate.joblib')==freeze['candidate_sha256']
    for rel_src, expected_hash in freeze.get('source_hashes', {}).items():
        assert sha256(ROOT/rel_src)==expected_hash, ('Frozen source changed', rel_src)
    protocol_path=evidence/'development-protocol.json'
    assert sha256(protocol_path)==freeze['development_protocol_sha256']
    dataset_manifest=json.loads((dataset/'manifest.json').read_text())
    amendment_checked=None
    if 'availability_amendment' in result:
        amend=result['availability_amendment']
        amend_file=ROOT/'experiments/browser-bulk'/amend['amendment_file']
        assert sha256(amend_file)==amend['amendment_sha256']
        dm_amend=dataset_manifest['availability_amendment']
        assert dm_amend['amendment_sha256']==amend['amendment_sha256']
        assert dm_amend['amended_importer_sha256']==amend['amended_importer_sha256']
        assert dm_amend['amended_evaluator_sha256']==amend['amended_evaluator_sha256']
        assert 'amended_importer.py' in dataset_manifest['input_code_sha256']
        assert 'features.py' in dataset_manifest['input_code_sha256']
        repl=amend['record']['replacement_part']
        receipts=result['acquisition_guard_receipts']
        repl_receipts=[r for r in receipts if r['file']==repl['file']]
        assert len(repl_receipts)==1
        assert repl_receipts[0]['source_url']==repl['source_url']
        assert repl_receipts[0]['browser_attempt']==amend['record']['replacement_browser_attempt']
        amendment_checked={
            'amendment_file':amend['amendment_file'],
            'amendment_sha256':amend['amendment_sha256'],
            'amended_evaluator_sha256':amend['amended_evaluator_sha256'],
            'amended_importer_sha256':amend['amended_importer_sha256'],
            'replacement_file':repl['file'],
            'replacement_browser_attempt':repl_receipts[0]['browser_attempt'],
            'receipt_count':len(receipts),
        }
    d=pd.read_csv(prediction,float_precision='round_trip')
    assert not set(d.match_id).intersection(freeze['all_previously_acquired_match_ids'])
    assert d.groupby('match_id').team_a_win.nunique().max()==1
    assert d.match_id.nunique()>=1000
    assert pd.to_datetime(d.start_time_utc,utc=True).dt.date.nunique()>=7
    assert np.allclose(d.weight,1/d.groupby('match_id').match_id.transform('size'),rtol=0,atol=1e-15)
    bands={};worst_error=0.
    for name,lo,hi in [('all',0,None),('0-20',0,1200),('20-30',1200,1800),
                        ('30-40',1800,2400),('40+',2400,None),('30+',1800,None)]:
        g=d[d.observed_seconds.ge(lo)&(True if hi is None else d.observed_seconds.lt(hi))]
        if not len(g):continue
        saved=result['bands'][name]
        assert len(g)==saved['frames'] and g.match_id.nunique()==saved['games']
        losses=pd.DataFrame({'match_id':g.match_id,**{
            c:(g[c]-g.team_a_win)**2 for c in g.columns if c.startswith('p_')}})
        per_game=losses.groupby('match_id',sort=True).mean()
        values={c:float(per_game[c].mean()) for c in per_game}
        for c,value in values.items():
            error=abs(value-saved['metrics'][c]['brier']);worst_error=max(error,worst_error)
            assert error<1e-12,(name,c,error)
        draws=np.random.default_rng(42).integers(0,len(per_game),size=(1000,len(per_game)))
        pairs={}
        for label,interval in saved['paired_comparisons'].items():
            a,b=label.split('_minus_');delta=(per_game[a]-per_game[b]).to_numpy()
            assert abs(delta.mean()-interval['delta'])<1e-12
            ci=None
            if len(per_game)>=2:
                ci=np.quantile(delta[draws].mean(axis=1),[.025,.975])
                assert np.allclose(ci,interval['match_ci95'],rtol=0,atol=1e-12)
            day_labels=g.groupby('match_id',sort=True).start_time_utc.first().map(lambda v:str(v)[:10])
            day_totals=pd.DataFrame({'loss_diff':delta,'day':day_labels.to_numpy()}).groupby('day').loss_diff.agg(['sum','size'])
            day_ci=None
            if len(day_totals)>=2:
                day_draw=np.random.default_rng(42).integers(0,len(day_totals),size=(1000,len(day_totals)))
                day_means=day_totals['sum'].to_numpy()[day_draw].sum(axis=1)/day_totals['size'].to_numpy()[day_draw].sum(axis=1)
                day_ci=np.quantile(day_means,[.025,.975])
                assert np.allclose(day_ci,interval['start_day_cluster_ci95'],rtol=0,atol=1e-12)
            pairs[label]={'delta':float(delta.mean()),'ci95':None if ci is None else ci.tolist(),
                          'day_ci95':None if day_ci is None else day_ci.tolist()}
        bands[name]={'brier':values,'paired_recount':pairs}
    protocol=json.loads((evidence/'development-protocol.json').read_text())
    games=json.loads((shared_root()/'datasets'/protocol['dataset_version']/'matches.json').read_text())
    lookup={g['match_id']:g for g in games};plan=protocol['main_partitions']
    for stage,ids in plan['splits'].items():
        boundary=datetime.fromisoformat(plan['boundaries'][stage])
        assert all(datetime.fromisoformat(lookup[mid]['outcome_available_at_utc'])<boundary for mid in ids)
    for fold in protocol['expanding_folds']:
        assert not set(fold['train_ids']).intersection(fold['validation_ids'])
        boundary=datetime.fromisoformat(fold['decision_boundary'])
        assert all(datetime.fromisoformat(lookup[mid]['outcome_available_at_utc'])<boundary for mid in fold['train_ids'])
        inner=protocol['inner_partitions'][str(fold['fold'])]
        assert set().union(*(set(ids) for ids in inner['splits'].values())).issubset(fold['train_ids'])
        for stage,ids in inner['splits'].items():
            limit=datetime.fromisoformat(inner['boundaries'][stage])
            assert all(datetime.fromisoformat(lookup[mid]['outcome_available_at_utc'])<limit for mid in ids)
    report={'reviewed_at_utc':datetime.now(timezone.utc).isoformat(),'owner':'Antigravity (AGY, Gemini 4 Neon)',
            'review_kind':'different numerical code path by the same executing agent, not an independent human or second-agent reviewer',
            'candidate':candidate,'final_games':int(d.match_id.nunique()),'frames':len(d),
            'maximum_brier_difference':worst_error,'bands':bands,
            'frozen_sources_rechecked':len(freeze.get('source_hashes',{})),
            'availability_amendment_rechecked':amendment_checked,
            'main_outer_and_inner_fold_outcome_availability_rechecked':True,
            'new_model_predictions_generated':0,'refits':0}
    atomic_json(evidence/'numerical-review.json',report)
    print(json.dumps({k:report[k] for k in ['candidate','final_games','frames','maximum_brier_difference']}))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('candidate_version')
    review(parser.parse_args().candidate_version)
