"""Review frozen forward-development predictions; never refit or open final data."""
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import duckdb
import joblib
import numpy as np
import pandas as pd
from deadlock_live.shared import shared_root,sha256,atomic_json
from deadlock_live.bulk.evaluation import paired_intervals
from deadlock_live.v2.training import compute_point_metrics


def review(candidate):
    folder=shared_root()/'models'/candidate;evidence=ROOT/'experiments/browser-bulk'/candidate
    freeze=json.loads((folder/'candidate-freeze.json').read_text())
    assert sha256(folder/'candidate.joblib')==freeze['candidate_sha256']
    protocol=json.loads((evidence/'development-protocol.json').read_text())
    assert sha256(evidence/'development-protocol.json')==freeze['development_protocol_sha256']
    assert sha256(evidence/'forward-validation-folds.json')==freeze['fold_receipts_sha256']
    data=shared_root()/'datasets'/protocol['dataset_version']
    predictions=data/(candidate+'-development-predictions.csv.gz')
    assert sha256(predictions)==freeze['development_predictions_sha256']
    d=pd.read_csv(predictions,float_precision='round_trip')
    assert d.groupby('match_id').fold.nunique().max()==1
    assert d.groupby('match_id').team_a_win.nunique().max()==1
    assert np.allclose(d.weight,1/d.groupby('match_id').match_id.transform('size'),rtol=0,atol=1e-15)
    games=json.loads((data/'matches.json').read_text());lookup={g['match_id']:g for g in games}
    assert (d.team_a_win==d.match_id.map({g['match_id']:g['team_a_win'] for g in games})).all()
    for fold in protocol['expanding_folds']:
        assert set(d.loc[d.fold.eq(fold['fold']),'match_id'])==set(fold['validation_ids'])
        assert not set(fold['validation_ids']).intersection(fold['train_ids'])
        bound=datetime.fromisoformat(fold['decision_boundary'])
        assert all(datetime.fromisoformat(lookup[mid]['outcome_available_at_utc'])<bound for mid in fold['train_ids'])
    con=duckdb.connect();raw=con.read_parquet(str(data/'features.parquet')).df();con.close()
    bundle=joblib.load(folder/'candidate.joblib')
    expected={stage:len(raw[raw.match_id.isin(ids)]) for stage,ids in protocol['main_partitions']['splits'].items()}
    training_contract={}
    for name,entry in bundle['models'].items():
        for family,model in entry['families'].items():
            assert model['preprocessor'].fit_row_count_==expected['fit']
            assert model['calibrator'].fit_row_count_==expected['calibrate']
            assert abs(model['calibrator'].fit_weight_sum_-protocol['main_partitions']['counts']['calibrate'])<1e-9
        training_contract[name]={'selected_family':entry['selected_family'],
            'selected_spec':entry['families'][entry['selected_family']]['spec'],
            'fit_rows':expected['fit'],'calibration_rows':expected['calibrate']}
    probabilities=[c for c in d if c.startswith('p_')]
    assert np.isfinite(d[probabilities]).all().all()
    assert d[probabilities].ge(0).all().all() and d[probabilities].le(1).all().all()
    bands={}
    for name,lo,hi in [('all',0,None),('0-20',0,1200),('20-30',1200,1800),('30-40',1800,2400),('40+',2400,None),('30+',1800,None)]:
        g=d[d.observed_seconds.ge(lo)&(True if hi is None else d.observed_seconds.lt(hi))]
        if not len(g):continue
        w=(1/g.groupby('match_id').match_id.transform('size')).to_numpy()
        metrics={c:compute_point_metrics(g.team_a_win.to_numpy(),g[c].to_numpy(),w) for c in probabilities}
        for c in probabilities:
            independent=pd.DataFrame({'match_id':g.match_id,'loss':(g[c]-g.team_a_win)**2}).groupby('match_id').loss.mean().mean()
            assert abs(independent-metrics[c]['brier'])<1e-12
        bands[name]={'games':int(g.match_id.nunique()),'frames':len(g),'metrics':metrics,
            'additive_minus_soul_lead':paired_intervals(g,'p_additive_cal','p_soul_lead'),
            'products_minus_additive':paired_intervals(g,'p_products_cal','p_additive_cal'),
            'transactions_minus_additive':paired_intervals(g,'p_transactions_cal','p_additive_cal')}
    result={'reviewed_at_utc':datetime.now(timezone.utc).isoformat(),'candidate':candidate,
        'scope':'saved forward development predictions and serialized fit/calibration contracts; no new predictions/refits/final outcomes',
        'validation_games':int(d.match_id.nunique()),'validation_frames':len(d),
        'validation_utc_start_dates':sorted(pd.to_datetime(d.start_time_utc,utc=True).dt.strftime('%Y-%m-%d').unique()),
        'candidate_sha256':freeze['candidate_sha256'],'predictions_sha256':freeze['development_predictions_sha256'],
        'main_training_contract':training_contract,'bands':bands,
        'qualification':'Development diagnostics only. Primary calibrated policy and all frozen settings remain unchanged. Few validation dates limit cluster/generalization evidence; fresh final testing is outstanding.',
        'reviewer':'Codex using different Brier arithmetic; not an independent human review'}
    atomic_json(evidence/'development-review.json',result)
    render_development(evidence,result,protocol,freeze)
    print(json.dumps({'validation_games':result['validation_games'],'dates':result['validation_utc_start_dates'],
        'overall_brier':{c:r['brier'] for c,r in bands['all']['metrics'].items()},
        'primary_delta':bands['all']['additive_minus_soul_lead']['delta']}))
    return result


def render_development(evidence,result,protocol,freeze):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    metrics=result['bands']['all']['metrics']
    pairs=[('Prior','p_class_prior'),('Soul lead','p_soul_lead'),('Base','p_base_cal'),
           ('+Death change','p_death_cal'),('+Objectives','p_objectives_cal'),
           ('Both','p_additive_cal'),('+Products','p_products_cal'),('+Raw item events','p_transactions_cal')]
    plots=evidence/'plots';plots.mkdir(exist_ok=True)
    fig,axes=plt.subplots(1,2,figsize=(12,4.8))
    bars=axes[0].bar([n for n,c in pairs],[metrics[c]['brier'] for n,c in pairs],color=['#999999','#9b7854']+['#3c7a89']*6)
    for bar,(name,column) in zip(bars,pairs):
        value=metrics[column]['brier']
        axes[0].text(bar.get_x()+bar.get_width()/2,value+.003,f'{value:.4f}',ha='center',fontsize=8)
    axes[0].set(ylim=(0,.29),ylabel='Match-balanced Brier (lower is better)',title='Forward-development predictions only')
    axes[0].tick_params(axis='x',rotation=35,labelsize=8)
    for y,band in enumerate(['all','30+','40+']):
        record=result['bands'][band]['additive_minus_soul_lead']
        axes[1].hlines(y,*record['match_ci95'],color='#3c7a89')
        axes[1].plot(record['delta'],y,'o',color='#3c7a89')
    axes[1].axvline(0,color='black',linestyle='--',linewidth=1)
    axes[1].set(yticks=[0,1,2],yticklabels=['All times','30+ minutes','40+ minutes'],
        xlabel='Additive minus soul-lead Brier',title='Paired 95% whole-game bootstrap; conditional on saved fits')
    axes[1].invert_yaxis()
    fig.suptitle('4,000 forward-validation games on only 2 dates — fresh final evaluation pending',fontsize=12)
    fig.tight_layout();fig.savefig(plots/'development-brier-and-intervals.png',dpi=160,bbox_inches='tight');plt.close(fig)
    rows='\n'.join(f'| {name} | {metrics[column]["brier"]:.6f} | {metrics[column]["accuracy"]:.4f} |' for name,column in pairs)
    primary=result['bands']['all']['additive_minus_soul_lead']
    card=f'''# {result['candidate']} — frozen development candidate

**Status: frozen, offline-only, final test pending.** The current local dashboard continues using its original live-v2 bundle. This candidate is not activated or production-approved.

## Source and protocol

The development cohort has8,000 completed Ranked/Normal games and69,406 actual observations:2,000games per UTC start date on27September,6October,13October and19October2026. The span is21.96days, with only four sampled dates. Main availability-purged fit/tune/calibrate counts are `{protocol['main_partitions']['counts']}`. The primary additive pipeline chose HGB with15leaves on the tuning partition, then separate sigmoid calibration. Preprocessing used31,436fitting rows; calibration used11,524rows from1,319games. The separately coded recount verified all12serialized family pipelines' fit/calibration row contracts.

The comparison target is eventual Team A / Hidden King win. Death inputs are cumulative snapshot death-count changes over the actual previous shared interval; incomplete death_details histories and completed durations are excluded. Actual remaining timers/current alive counts are unsupported. Purchases/sales describe transactions rather than verified owned slots or power-spike value. Objective losses are as-of positive destruction timestamps. No manual roles, desired builds, winner, final duration or future events enter predictors.

**Interpretation clarification:** `created_at` is a database-record marker; exact historical public API visibility is unverified. The frozen purge checks are verified against that marker. Raw `items.*` records can include abilities, so the frozen `transactions` arm measures unclassified item/ability event activity, not established shop-only purchases. The main additive pipeline excludes that arm. See [the pre-final interpretation addendum](INTERPRETATION_ADDENDUM.md) and recorded boundary-margin sensitivity.

## Development diagnostics, not final performance

Five nested, outcome-availability-purged forward folds exported full-precision predictions for4,000games on **only two validation dates** (13and19October). Brier is probability error, not an accuracy percentage. Accuracy below is game-balanced average frame accuracy, not a count of correct unique-game calls.

| Pipeline | Development Brier | Weighted frame accuracy |
|---|---:|---:|
{rows}

Primary calibrated additive minus soul-lead Brier: `{primary['delta']:+.6f}`, paired whole-match95%interval `{primary['match_ci95']}`. The difference is promising development evidence. The bootstrap conditions on saved fold models; it does not repeat model selection/training. The two-date cluster sensitivity is too limited to establish broad day/patch generalization. Objective-containing pipelines account for most of this development difference; death-change alone, explicit products and transaction counts do not show a clear overall incremental gain here. HGB can already learn interactions, so product-column results are not a test of whether gameplay interactions exist.

Calibrated outputs remain primary even though their raw development Brier is slightly lower. No setting, calibration policy or model choice is changed from these diagnostics. Earlier ICT324, live-v2 and LDO-v1 scores belong to different populations/timing and must not be used as direct improvement baselines for this candidate.

## Frozen next step

Candidate frozen at `{freeze['frozen_at_utc']}`; SHA256 `{freeze['candidate_sha256']}`. Later final games must start in the predeclared24October–14NovemberUTC window (upper exclusive), exclude all98,684previously acquired IDs, and be acquired after the freeze. The initial final target is at least1,000games over at least7UTCstart dates, with fixed sampling/ordered support-only fallbacks. No final outcomes have been evaluated for this candidate. Source/game support, paired game/day intervals and numerical review must accompany eventual final results.

The exact matched9/12/15/20comeback comparison is unsupported by this source:7,871games have20m observations but0have the required actual17m lookback. No substitute observation is invented. Live objective bootstrap/reconnect parity and a live adapter for this coarse model remain unverified.

Code, protocols, split IDs and small evidence are in ICT336Git. Raw Parquet, derived features, full-precision CSVs and `candidate.joblib` are local under `D:\\SCHOOL DOCs\\Deadlock Shared`. Codex owns implementation and separate numerical code; this is not an independent human review.
'''
    (evidence/'DEVELOPMENT_MODEL_CARD.md').write_text(card,encoding='utf-8')


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('candidate_version');review(p.parse_args().candidate_version)
