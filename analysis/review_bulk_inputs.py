"""Bounded separate recount of real imported features from original local Parquet."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import duckdb
import numpy as np
from deadlock_live.shared import atomic_json,sha256,shared_root


def review(version,output):
    dataset=shared_root()/'datasets'/version
    manifest=json.loads((dataset/'manifest.json').read_text())
    assert manifest['purpose']=='development_only', 'This command must not open fresh final data'
    assert sha256(dataset/'features.parquet')==manifest['features_sha256']
    games=json.loads((dataset/'matches.json').read_text())
    # Bound decoding while representing each received start date. Older one-day
    # receipts still have20games; broader cohorts review up to20perdate/60total.
    selected=[];per_day=Counter()
    date_count=len({g['start_time_utc'][:10] for g in games})
    per_date_cap=min(20,max(1,60//date_count))
    for g in sorted(games,key=lambda g:(g['start_time_utc'],g['match_id'])):
        day=g['start_time_utc'][:10]
        if per_day[day]<per_date_cap and len(selected)<60:
            selected.append(g);per_day[day]+=1
    ids=[int(g['match_id']) for g in selected]
    sources=[shared_root()/'downloads'/name for name in manifest['source_files']]
    for path in sources:
        assert sha256(path)==manifest['source_files'][path.name]['sha256']
    con=duckdb.connect();con.execute("SET memory_limit='1GB'");con.execute('SET threads=1')
    con.read_parquet([str(p) for p in sources],union_by_name=True).create_view('raw')
    # Only bounded already-selected development IDs are decoded into Python.
    fields=['match_id','account_id','team','created_at','stats.time_stamp_s',
            *['stats.'+s for s in ['net_worth','kills','deaths','assists']],
            'death_details.game_time_s','items.game_time_s','items.sold_time_s',
            'objectives.destroyed_time_s','objectives.team','objectives.team_objective']
    projection=','.join('"'+name+'"' for name in fields)
    con.execute(f'SELECT {projection} FROM raw WHERE match_id IN({",".join(map(str,ids))}) QUALIFY row_number() OVER(PARTITION BY match_id,account_id ORDER BY created_at DESC)=1')
    records=[dict(zip(fields,row)) for row in con.fetchall()]
    feature=con.read_parquet(str(dataset/'features.parquet')).df();con.close()
    checked=Counter();largest=0.;death_consistency=Counter();unknown_objectives=Counter()
    intervals=Counter();cutoffs=Counter()
    for mid in ids:
        players=[r for r in records if r['match_id']==mid]
        assert len(players)==12
        shared=set.intersection(*(set(p['stats.time_stamp_s']) for p in players))
        for cutoff in [360,540,720,900,1020,1200]:
            cutoffs[str(cutoff)]+=int(cutoff in shared)
        actual=sorted(t for t in shared if 0<t<next(g['duration_s'] for g in selected if g['match_id']==mid))
        intervals.update(int(b-a) for a,b in zip(actual,actual[1:]))
        for _,saved in feature[feature.match_id.eq(mid)].iterrows():
            t=float(saved.observed_seconds)
            for side,suffix in [('Team0','a'),('Team1','b')]:
                roster=[r for r in players if r['team']==side];assert len(roster)==6
                expected={}
                for stat in ['net_worth','kills','deaths','assists']:
                    expected[stat+'_'+suffix]=sum(float(p['stats.'+stat][p['stats.time_stamp_s'].index(t)]) for p in roster)
                for window in [60,180]:
                    if f'deaths_last{window}_{suffix}' in saved:
                        expected[f'deaths_last{window}_{suffix}']=sum(sum(t-window<float(v)<=t for v in p['death_details.game_time_s']) for p in roster)
                if 'death_increase_since_previous_'+suffix in saved:
                    earlier=sorted(stamp for stamp in shared if 0<stamp<t)
                    expected['death_observation_interval_seconds']=None if not earlier else t-earlier[-1]
                    expected['death_increase_since_previous_'+suffix]=None if not earlier else sum(
                        p['stats.deaths'][p['stats.time_stamp_s'].index(t)]-
                        p['stats.deaths'][p['stats.time_stamp_s'].index(earlier[-1])] for p in roster)
                for column,key in [('purchases','items.game_time_s'),('sales','items.sold_time_s')]:
                    expected[column+'_last180_'+suffix]=sum(sum(t-180<float(v)<=t for v in p[key]) for p in roster)
                for p in roster:
                    stats_deaths=p['stats.deaths'][p['stats.time_stamp_s'].index(t)]
                    event_deaths=sum(0<float(v)<=t for v in p['death_details.game_time_s'])
                    death_consistency[int(event_deaths-stats_deaths)]+=1
                for kind,prefix in [('guardian','Tier1'),('walker','Tier2'),('base','BarrackBoss'),('shrine','TitanShieldGenerator'),('patron','Titan')]:
                    events=zip(players[0]['objectives.destroyed_time_s'],players[0]['objectives.team'],players[0]['objectives.team_objective'])
                    def is_kind(name):
                        if kind=='patron':return name=='Titan'
                        return name.startswith(prefix)
                    expected[kind+'_lost_'+suffix]=sum(0<float(when)<=t and owner==side and is_kind(name) for when,owner,name in events)
                for col,value in expected.items():
                    if value is None:
                        assert np.isnan(saved[col]);checked[col]+=1
                        continue
                    error=abs(float(saved[col])-value);largest=max(largest,error)
                    assert error<1e-9,(mid,t,col,saved[col],value)
                    checked[col]+=1
            for name in players[0]['objectives.team_objective']:
                if not name.startswith(('Tier1','Tier2','BarrackBoss','TitanShieldGenerator')) and name not in ('Titan','Core'):
                    unknown_objectives[name]+=1
    prior=set()
    for path in [ROOT/'live-v2/cohort-500/cohort_manifest.json',ROOT/'experiments/late-game-death-objectives/ldo-v1/cohort/cohort_manifest.json']:
        prior.update(m['match_id'] for m in json.loads(path.read_text())['matches'])
    overlap=sorted(prior.intersection(manifest['acquired_match_ids']))
    report={'reviewed_at_utc':datetime.now(timezone.utc).isoformat(),'dataset':version,
            'dataset_manifest_sha256':sha256(dataset/'manifest.json'),'checked_games':len(ids),'match_ids':ids,
            'checked_games_by_utc_start_date':dict(per_day),
            'checked_feature_values':sum(checked.values()),'maximum_absolute_difference':largest,
            'checks_by_column':dict(checked),'death_event_count_minus_snapshot_deaths':dict(sorted(death_consistency.items())),
            'actual_shared_snapshot_interval_counts':dict(sorted(intervals.items())),
            'exact_cutoff_support_in_checked_games':dict(cutoffs),
            'unclassified_objective_names':dict(unknown_objectives),
            'overlap_with_saved_live_v2_and_ldo_histories':overlap,
            'parity_scope':'different event/stat recount code on bounded already-acquired development games; not live-feed parity',
            'history_parity':'not established where no raw-source overlap exists',
            'remaining_timers_or_verified_owned_slots_established':False,'refits':0,'new_final_data_opened':False}
    atomic_json(output,report)
    print(json.dumps({k:report[k] for k in ['dataset','checked_games','checked_feature_values','maximum_absolute_difference','death_event_count_minus_snapshot_deaths','overlap_with_saved_live_v2_and_ldo_histories']}))
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('dataset_version');p.add_argument('--output',required=True)
    args=p.parse_args();review(args.dataset_version,args.output)
