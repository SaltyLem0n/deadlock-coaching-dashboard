"""Static scientific figures/model card from frozen saved results, with no refit."""
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np

from deadlock_live.shared import PROJECT,shared_root


def render(candidate):
    root=PROJECT/'experiments/browser-bulk'/candidate
    result=json.loads((root/'final-evaluation.json').read_text())
    protocol=json.loads((root/'development-protocol.json').read_text())
    review=json.loads((root/'numerical-review.json').read_text())
    out=root/'plots';out.mkdir(exist_ok=True)
    all_times=result['bands']['all'];metrics=all_times['metrics']
    names=['p_class_prior','p_soul_lead',*[f'p_{s}_cal' for s in
           ['base','death','objectives','additive','products','transactions']]]
    labels=['Prior','Soul lead','Base','+Death','+Objectives','Both','+Products','+Raw item events']
    fig,axes=plt.subplots(1,2,figsize=(12,4.6))
    values=[metrics[n]['brier'] for n in names]
    bars=axes[0].bar(labels,values,color=['#999999','#9b7854']+['#3c7a89']*6)
    axes[0].set(ylabel='Match-balanced Brier (lower is better)',ylim=(0,max(values)*1.2),
                title='Selected pipelines on the same final cohort')
    axes[0].tick_params(axis='x',rotation=35,labelsize=8)
    for bar,value in zip(bars,values):
        axes[0].text(bar.get_x()+bar.get_width()/2,value+.003,f'{value:.4f}',ha='center',fontsize=8)
    for y,band in enumerate(['all','30+','40+']):
        if band not in result['bands']:continue
        interval=result['bands'][band]['paired_comparisons']['p_additive_cal_minus_p_soul_lead']
        point=interval['delta']
        for shift,key,fmt,color in [(-.1,'match_ci95','o','#3c7a89'),(.1,'start_day_cluster_ci95','s','#9b7854')]:
            if key not in interval:continue
            low,high=interval[key]
            axes[1].hlines(y+shift,low,high,color=color)
            axes[1].plot(point,y+shift,fmt,color=color,
                         label=('Whole-match 95%' if key=='match_ci95' else 'Start-day 95%') if y==0 else None)
    amend=result.get('availability_amendment')
    amend_tag=' (availability-amended final evaluation)' if amend else ''
    axes[1].axvline(0,color='black',linestyle='--',linewidth=1)
    axes[1].set(yticks=[0,1,2],yticklabels=['All observed times','30+ minutes','40+ minutes'],
                xlabel='Brier difference: additive minus soul lead',title='Paired uncertainty; negative favors additive')
    axes[1].invert_yaxis();axes[1].legend(fontsize=8)
    fig.suptitle(f'{candidate}: offline metadata experiment{amend_tag}',fontsize=12)
    fig.tight_layout();fig.savefig(out/'final-brier-and-paired-intervals.png',dpi=160,bbox_inches='tight');plt.close(fig)
    cal=all_times['primary_reliability']['bins']
    fig,ax=plt.subplots(figsize=(5,4))
    ax.plot([0,1],[0,1],'--',color='grey',label='Perfect calibration')
    ax.plot([b['mean_probability'] for b in cal],[b['observed_win_rate'] for b in cal],'o-',color='#3c7a89',label='Additive candidate')
    ax.set(xlim=(0,1),ylim=(0,1),xlabel='Mean estimated Team A win probability',ylabel='Observed weighted Team A win rate',
           title='Final reliability: match-balanced bins' + (' (amended)' if amend else ''))
    ax.legend(fontsize=8);fig.tight_layout();fig.savefig(out/'final-calibration.png',dpi=160);plt.close(fig)
    primary=all_times['paired_comparisons']['p_additive_cal_minus_p_soul_lead']
    low,high=primary['match_ci95'];day=primary.get('start_day_cluster_ci95')
    interpretation=('Lower Brier is supported in both reported intervals on this cohort.'
                    if high<0 and day is not None and day[1]<0 else
                    'The paired uncertainty does not establish a reliable advantage in both reported intervals.')
    rows='\n'.join(f'| {label} | {metrics[name]["brier"]:.6f} | {metrics[name]["accuracy"]:.4f} |'
                   for name,label in zip(names,labels))
    amend_section=''
    if amend:
        rec=amend.get('record',{})
        orig_p=rec.get('original_part',{})
        repl_p=rec.get('replacement_part',{})
        amend_section=f'''
## Availability-amended source protocol disclosure

This is an **availability-amended final evaluation**, not an unchanged execution of the original source protocol. Before replacement acquisition and without model scores, original Part `{orig_p.get('partition')}` (`{orig_p.get('file')}`) became unavailable and was replaced by suffix-0 shard `{repl_p.get('file')}` from the provider's rebuilt generation under `{amend['amendment_file']}` (SHA256 `{amend['amendment_sha256']}`). No byte or row equivalence to the original Part 130 shard is claimed. All seven other original primary files, the match-start window, the 98,684-ID exclusion set, deterministic sampling, frozen candidate weights, preprocessing and calibration remained unchanged.

- **Amended evaluator SHA256:** `{amend.get('amended_evaluator_sha256')}` (original frozen evaluator: `{amend.get('original_evaluator_sha256')}`)
- **Amended importer SHA256:** `{amend.get('amended_importer_sha256')}` (original frozen importer: `{amend.get('original_importer_sha256')}`)
'''
    band_rows='\n'.join(
        f'| `{b}` | {result["bands"][b]["games"]} | {result["bands"][b]["days"]} | {result["bands"][b]["frames"]} '
        f'| {result["bands"][b]["metrics"]["p_soul_lead"]["brier"]:.6f} '
        f'| {result["bands"][b]["metrics"]["p_additive_cal"]["brier"]:.6f} '
        f'| {result["bands"][b]["metrics"]["p_additive_raw"]["brier"]:.6f} '
        f'| {result["bands"][b]["paired_comparisons"]["p_additive_cal_minus_p_soul_lead"]["delta"]:+.6f} |'
        for b in ['all','0-20','20-30','30-40','40+','30+'] if b in result['bands']
    )
    fixed_lr=all_times['paired_comparisons']['p_additive_lr_cal_minus_p_base_lr_cal']
    fixed_hgb=all_times['paired_comparisons']['p_additive_hgb_cal_minus_p_base_hgb_cal']
    reviewer=review.get('owner','Separate script')
    card=f'''# {candidate} — offline metadata model card{' (availability-amended final evaluation)' if amend else ''}

**Status:** experimental, offline-only, not activated{'; availability-amended final evaluation' if amend else ''}. This is a separately labelled model built from actual coarse metadata snapshots. It does not replace the five-second live-v2 system.
{amend_section}
## Data and evaluation

Development dataset: `{protocol['dataset_version']}`. Purged fit/tune/calibrate counts: `{protocol['main_partitions']['counts']}`. Five nested expanding development folds use provider outcome-availability record markers (`created_at`), not start ordering alone. Final sample: **{all_times['games']} games**, **{all_times['days']} UTC start dates**, **{all_times['frames']} actual snapshot rows**. Exact support, source files, exclusions and hashes are saved with the dataset and protocol. Final files were checked against the frozen candidate and acquisition records before label import.

Primary target: eventual Hidden King / Team A winner. Primary metric: calibrated, match-balanced Brier; raw scores are secondary. Brier measures probability error, not an accuracy percentage. Each game has equal total weight within the population/time band. Accuracy below is weighted frame accuracy, not a count of correct unique-game predictions.

| Selected pipeline | Brier | Weighted frame accuracy |
|---|---:|---:|
{rows}

Primary additive-minus-soul-lead difference: **{primary['delta']:+.6f}**, match-bootstrap 95% interval **[{low:+.6f},{high:+.6f}]**, start-day interval **{day}**. {interpretation} Fixed-family additive-minus-base differences (all times): LR **{fixed_lr['delta']:+.6f}** (match 95% `{fixed_lr.get('match_ci95')}`), HGB **{fixed_hgb['delta']:+.6f}** (match 95% `{fixed_hgb.get('match_ci95')}`). This is predictive evidence, not a causal death/item bonus or penalty. Settings were selected on development data; no model was selected or recalibrated from final performance.

### Time-band breakdown

| Band | Games | Days | Frames | Soul lead Brier | Additive cal Brier | Additive raw Brier | Additive cal minus soul lead |
|---|---:|---:|---:|---:|---:|---:|---:|
{band_rows}

## Supported features and limits

- Actual metadata stat snapshots with source-dependent cadence, snapshot death-count changes, transaction and objective history. No future interpolation or fabricated five-second rows. Very early games without a complete snapshot remain uncovered.
- Incomplete death_details histories and completed death durations are excluded from death predictors. Death-count changes use the actual previous shared snapshot, with its interval retained. Actual current timers/alive availability are not established by this source, so this experiment does not independently establish the original long-respawn interaction hypothesis.
- Transaction counts are not verified owned slots, component-adjusted item value or a power-spike effect. Desired builds/manual roles are excluded.
- The provider schema can include ability records in `items.*`; the frozen transactions arm is unclassified item/ability event activity, not verified shop-only purchases. Its historical completeness/as-of availability remains unverified. The primary additive pipeline excludes this arm.
- Purging is verified against maximum provider-record `created_at` timestamps. Exact historical public API visibility and an additional publication-latency bound were not verified. See `INTERPRETATION_ADDENDUM.md` and `availability-marker-review.json`; retrospective results do not establish historically deployable real-time availability.
- Full historical client/patch versions and disconnect-state parity remain unverified. Selected provider data and dated windows need not represent all ranked matches.
- Exact cutoff/lookback availability varies by source. A 20-minute observation does not imply an observed 17-minute lookback. Earlier checkpoint experiments remain separate; no fake exact-cutoff comparison is reported.
- Snapshot death-increase/defense states are summarized within predeclared time/economy/enemy-death-increase bins, with known intervals of at most 300 seconds. Cells below 30 games are marked sparse. These are descriptive associations, with residual confounding and unknown actual enemy availability.
- Explicit product columns test extra predictive value; HGB can already learn interactions. Fixed-family comparisons are reported above and in `final-evaluation.json`.

## Reproduction and review

Full-precision predictions are local under `D:\\SCHOOL DOCs\\Deadlock Shared\\datasets\\{result['final_dataset_version']}`; code, protocols, small metrics and plots are in Git. Candidate hash: `{result['candidate_sha256']}`. Prediction hash: `{result['predictions_sha256']}`. Separately coded recount by {reviewer} checked {review['final_games']} games/{review['frames']} frames with maximum Brier discrepancy {review['maximum_brier_difference']:.3g}; it is a different verification code path, not an independent human or second-agent review.

Use `analysis/review_browser_bulk.py` to recount existing probabilities. Do not refit, rescore for selection, or treat this now-examined final cohort as fresh testing for a changed model. The original 600 checkpoint predictions, published ICT324 research and active dashboard pointer are preserved. Public hosting and candidate activation are outside this GOAL.
'''
    (root/'MODEL_CARD.md').write_text(card,encoding='utf-8')
    return out


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('candidate_version');render(p.parse_args().candidate_version)
