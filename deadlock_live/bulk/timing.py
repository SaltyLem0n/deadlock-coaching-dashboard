"""Verify actual checkpoint/lookback support before claiming a timing comparison."""
from collections import Counter
import numpy as np

CUTOFFS={9:540.,12:720.,15:900.,20:1200.}
LAG_BOUND_SECONDS=5.
LOOKBACK_SECONDS=180.


def coverage(frame):
    observed={};eligible={};rows={}
    actual=set(zip(frame.match_id.astype(int),frame.observed_seconds.astype(float)))
    for minute,cutoff in CUTOFFS.items():
        d=frame[frame.observed_seconds.le(cutoff)&frame.observed_seconds.ge(cutoff-LAG_BOUND_SECONDS)]
        d=d.sort_values(['match_id','observed_seconds']).drop_duplicates('match_id',keep='last').copy()
        observed[minute]=d.set_index('match_id')
        has_lookback=np.array([(int(mid),float(t)-LOOKBACK_SECONDS) in actual
                               for mid,t in zip(d.match_id,d.observed_seconds)],dtype=bool)
        tied=d.net_worth_diff.eq(0).to_numpy()
        available=d.loc[has_lookback&~tied].copy()
        available['trailing_side']=np.where(available.net_worth_diff.lt(0),'team_a','team_b')
        available['trailing_side_won']=np.where(available.net_worth_diff.lt(0),
                                                available.team_a_win,1-available.team_a_win)
        eligible[minute]=available.set_index('match_id')
        rows[str(minute)]={'cutoff_seconds':cutoff,'observed_games_within_lag':len(d),
            'actual_180second_lookback_games':int(has_lookback.sum()),'ties_at_observation':int(tied.sum()),
            'eligible_untied_games':len(available),'eligible_match_ids':sorted(available.match_id.astype(int).tolist()),
            'trailing_win_rate_descriptive':None if not len(available) else float(available.trailing_side_won.mean()),
            'actual_observation_seconds':sorted(set(d.observed_seconds.astype(float))),
            'actual_lag_seconds':dict(Counter(float(cutoff-t) for t in d.observed_seconds))}
    matched=sorted(set.intersection(*(set(d.index.astype(int)) for d in eligible.values())))
    old=observed[12];new=observed[20]
    shared=sorted(set(old.index).intersection(new.index))
    untied=[mid for mid in shared if old.loc[mid,'net_worth_diff']!=0 and new.loc[mid,'net_worth_diff']!=0]
    switches=sum((old.loc[mid,'net_worth_diff']<0)!=(new.loc[mid,'net_worth_diff']<0) for mid in untied)
    return {'cutoffs_minutes':list(CUTOFFS),'maximum_observation_lag_seconds':LAG_BOUND_SECONDS,
        'lookback_seconds':LOOKBACK_SECONDS,'lookback_rule':'actual observation at observed_time minus180seconds; no interpolation or substituted15m-as17m frame',
        'per_cutoff':rows,'four_cutoff_matched_eligible_ids':matched,'four_cutoff_matched_games':len(matched),
        '12_to_20_trailing_side_switches':{'matched_untied_observed_games':len(untied),'switches':int(switches),
            'match_ids':list(map(int,untied)),'intervention_time_reduction_minutes':8},
        'status':'coverage only; no timing models fitted, scored or compared',
        'limitation':('No valid four-cutoff comparison with a common180-second lookback is possible on this cohort.'
                      if not matched else 'Coverage exists; model evaluation and purged-fold support remain separate requirements.')}
