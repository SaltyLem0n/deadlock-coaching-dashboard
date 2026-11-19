"""Causal features at actual metadata snapshots; no fabricated respawn countdowns."""
from __future__ import annotations

from bisect import bisect_right
import math

SIDES = ('Team0', 'Team1')
STATS = ('net_worth', 'kills', 'deaths', 'assists')
GROUPS = {
    'base': ('elapsed_seconds', 'previous_snapshot_available') + tuple(
        f'{stat}_{suffix}' for stat in STATS for suffix in ('a','b','diff')) +
        ('souls_std_a','souls_std_b','souls_std_diff','souls_growth_a','souls_growth_b','souls_growth_diff'),
    'death': ('death_observation_interval_seconds',) + tuple(
        f'death_increase_since_previous_{suffix}' for suffix in ('a','b','diff')),
    'objectives': tuple(f'{kind}_lost_{suffix}' for kind in
                        ('guardian','walker','base','shrine','patron') for suffix in ('a','b','diff')) +
                  ('base_exposed_a','base_exposed_b','base_exposed_diff'),
    'transactions': tuple(f'{kind}_last180_{suffix}' for kind in ('purchases','sales')
                         for suffix in ('a','b','diff')),
    'interactions': ('snapshot_deaths_x_exposure_a','snapshot_deaths_x_exposure_b',
                     'snapshot_deaths_x_exposure_diff'),
}
ALL_FEATURES = tuple(v for group in GROUPS.values() for v in group)


def paired(out, prefix, a, b):
    out[prefix+'_a'],out[prefix+'_b'] = a,b
    out[prefix+'_diff'] = None if a is None or b is None else a-b


def validate_game(players):
    if len(players) != 12 or len({p['account_id'] for p in players}) != 12:
        raise ValueError('Incomplete or duplicate player roster')
    if len({p['player_slot'] for p in players})!=12:
        raise ValueError('Duplicate player slots')
    if any(sum(p['team']==side for p in players)!=6 for side in SIDES):
        raise ValueError('Expected six players per side')
    for field in ('match_id','start_time','duration_s','winning_team','match_mode','game_mode','match_outcome'):
        if len({p[field] for p in players})!=1:
            raise ValueError('Conflicting game metadata: '+field)
    for p in players:
        if p['match_mode']!='Ranked' or p['game_mode']!='Normal' or p['match_outcome']!='TeamWin':
            raise ValueError('Not an eligible completed Ranked/Normal match')
        if p['winning_team'] not in SIDES or p['duration_s']<=0:
            raise ValueError('No valid completed winner/duration')
        stamps = p.get('stats.time_stamp_s')
        if not stamps or list(stamps)!=sorted(set(stamps)):
            raise ValueError('Missing or unsorted stat timestamps')
        if any(p.get('stats.'+stat) is None or len(p['stats.'+stat])!=len(stamps) for stat in STATS):
            raise ValueError('Misaligned stat arrays')
        for fields in [('death_details.game_time_s','death_details.death_duration_s'),
                       ('items.game_time_s','items.item_id','items.sold_time_s'),
                       ('objectives.destroyed_time_s','objectives.team','objectives.team_objective')]:
            arrays = [p.get(f) for f in fields]
            if any(a is None for a in arrays):
                continue  # unknown stays unknown in the corresponding group
            if len({len(a) for a in arrays})!=1:
                raise ValueError('Misaligned event arrays')


def common_snapshots(players):
    validate_game(players)
    common = set(players[0]['stats.time_stamp_s'])
    for p in players[1:]:
        common.intersection_update(p['stats.time_stamp_s'])
    return sorted(t for t in common if 0<t<players[0]['duration_s'])


def feature_row(players,t):
    """Require actual shared observations; only events <=t enter the row."""
    if any(t not in p['stats.time_stamp_s'] for p in players):
        raise ValueError('Requested time is not an actual complete snapshot')
    out = {'elapsed_seconds':float(t)}
    now = {};previous = {};previous_deaths = {};transactions = {}
    shared_times=set(players[0]['stats.time_stamp_s'])
    for p in players[1:]:shared_times.intersection_update(p['stats.time_stamp_s'])
    earlier=[stamp for stamp in shared_times if 0<stamp<t]
    death_previous=max(earlier) if earlier else None
    out['death_observation_interval_seconds']=None if death_previous is None else float(t-death_previous)
    previous_supported = True
    for side in SIDES:
        ps = [p for p in players if p['team']==side]
        if len(ps)!=6:
            raise ValueError('Missing side')
        now[side] = {s:[] for s in STATS};previous[side]=[]
        previous_deaths[side]=[];transactions[side]={'purchases':[],'sales':[]}
        for p in ps:
            i=p['stats.time_stamp_s'].index(t)
            for s in STATS:
                now[side][s].append(float(p['stats.'+s][i]))
            # Growth requires the actual t-180 observation; no future interpolation.
            if t-180 in p['stats.time_stamp_s']:
                j=p['stats.time_stamp_s'].index(t-180)
                previous[side].append(float(p['stats.net_worth'][j]))
            else:
                previous_supported=False
            if death_previous is not None:
                j=p['stats.time_stamp_s'].index(death_previous)
                previous_deaths[side].append(float(p['stats.deaths'][j]))
            purchases=p.get('items.game_time_s');sales=p.get('items.sold_time_s')
            if purchases is None or sales is None:
                transactions[side]=None
            elif transactions[side] is not None:
                transactions[side]['purchases'].extend(float(x) for x in purchases if 0<float(x)<=t)
                transactions[side]['sales'].extend(float(x) for x in sales if 0<float(x)<=t)
    out['previous_snapshot_available']=float(previous_supported)
    for stat in STATS:
        paired(out,stat,sum(now['Team0'][stat]),sum(now['Team1'][stat]))
    std=[]
    for side in SIDES:
        vals=now[side]['net_worth'];mean=sum(vals)/6
        std.append(math.sqrt(sum((v-mean)**2 for v in vals)/6))
    paired(out,'souls_std',*std)
    paired(out,'souls_growth',*(sum(now[s]['net_worth'])-sum(previous[s])
                               if previous_supported else None for s in SIDES))
    # Real source checks found incomplete death_details histories. They do not
    # establish a complete causal death-start stream. Use only changes between
    # already observed cumulative snapshots, with the actual interval retained.
    paired(out,'death_increase_since_previous',*(None if death_previous is None else
           sum(now[s]['deaths'])-sum(previous_deaths[s]) for s in SIDES))
    for kind in ('purchases','sales'):
        paired(out,f'{kind}_last180',*(None if transactions[s] is None else
               float(sum(t-180<x<=t for x in transactions[s][kind])) for s in SIDES))
    # Match-wide objective arrays are duplicated per player, so use one consistent
    # copy instead of counting a destruction twelve times.
    p=players[0];times=p.get('objectives.destroyed_time_s')
    teams=p.get('objectives.team');names=p.get('objectives.team_objective')
    counts={s:{k:0. for k in ('guardian','walker','base','shrine','patron')} for s in SIDES}
    unknown=times is None or teams is None or names is None
    if not unknown:
        for when,side,name in zip(times,teams,names):
            if not (0<float(when)<=t) or side not in SIDES:
                continue
            for prefix,kind in [('TitanShieldGenerator','shrine'),('BarrackBoss','base'),
                                ('Tier1','guardian'),('Tier2','walker'),('Titan','patron')]:
                if name.startswith(prefix):
                    counts[side][kind]+=1
                    break
    for kind in counts['Team0']:
        paired(out,kind+'_lost',*(None if unknown else counts[s][kind] for s in SIDES))
    paired(out,'base_exposed',*(None if unknown else float(any(counts[s][k]>0 for k in
           ('base','shrine','patron'))) for s in SIDES))
    inter=[]
    for suffix in ('a','b'):
        death=out[f'death_increase_since_previous_{suffix}'];exposed=out[f'base_exposed_{suffix}']
        inter.append(None if death is None or exposed is None else death*exposed)
    paired(out,'snapshot_deaths_x_exposure',*inter)
    assert set(out)==set(ALL_FEATURES)
    return out
