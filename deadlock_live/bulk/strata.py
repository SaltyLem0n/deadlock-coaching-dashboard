"""Predeclared descriptive context checks; never a causal death/respawn effect."""
import numpy as np
import pandas as pd

SPEC = {
    'side': 'Team A only; the same game may enter more than one state over time',
    'time_bands': ['30-40 minutes', '40+ minutes'],
    'soul_difference_edges': [-20000, -5000, 5000, 20000],
    'own_death_change': 'at least one cumulative death increase since the previous shared snapshot',
    'observation_interval_seconds': 'known positive interval, at most300seconds; actual interval retained',
    'defense_exposure': 'at least one base-group, shrine or patron-stage loss by t',
    'enemy_context': 'zero versus at least one enemy cumulative death increase over the same interval',
    'sparse_threshold_unique_games': 30,
    'unsupported': 'remaining respawn timers and actual current enemy alive counts',
    'interpretation': 'descriptive associations within coarse context bins; no causal penalty, independent-state replication or elimination of residual confounding',
}


def describe(frame):
    d=frame[frame.observed_seconds.ge(1800)].copy()
    required=['death_increase_since_previous_a','death_increase_since_previous_b',
              'death_observation_interval_seconds','base_exposed_a','net_worth_diff']
    missing=int(d[required].isna().any(axis=1).sum())
    d=d.dropna(subset=required)
    unsupported_interval=int((~d.death_observation_interval_seconds.between(1,300)).sum())
    d=d[d.death_observation_interval_seconds.between(1,300)]
    d['time_band']=np.where(d.observed_seconds.lt(2400),'30-40','40+')
    d['economy_bin']=pd.cut(d.net_worth_diff,[-np.inf,-20000,-5000,5000,20000,np.inf],
                           labels=['<-20k','-20k to -5k','-5k to +5k','+5k to +20k','>+20k'])
    dead=d.death_increase_since_previous_a.gt(0);exposed=d.base_exposed_a.gt(0)
    d['state']=np.select([dead&exposed,dead,exposed],['both','death_increase_only','exposure_only'],default='neither')
    d['enemy_death_increase']=np.where(d.death_increase_since_previous_b.gt(0),'one_or_more','zero')
    result=[]
    for keys,g in d.groupby(['time_band','economy_bin','enemy_death_increase','state'],observed=True):
        game_means=g.groupby('match_id').agg(win=('team_a_win','first'),souls=('net_worth_diff','mean'),
                                            deaths=('death_increase_since_previous_a','mean'))
        result.append({'time_band':keys[0],'economy_bin':str(keys[1]),'enemy_death_increase':keys[2],
                       'state':keys[3],'frames':len(g),'unique_games':len(game_means),
                       'match_balanced_win_rate':float(game_means.win.mean()),
                       'match_balanced_mean_soul_difference':float(game_means.souls.mean()),
                       'match_balanced_mean_death_increase':float(game_means.deaths.mean()),
                       'sparse_lt30_games':len(game_means)<30})
    return {'specification':SPEC,'excluded_late_frames_with_unknown_context':missing,
            'excluded_late_frames_with_unsupported_interval':unsupported_interval,'cells':result}
