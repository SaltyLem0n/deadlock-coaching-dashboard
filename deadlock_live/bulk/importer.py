"""Bounded, offline Parquet importer with whole-game checks and explicit provenance."""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import duckdb
import pandas as pd

from deadlock_live.bulk.features import ALL_FEATURES,STATS,common_snapshots,feature_row
from deadlock_live.shared import BrowserBudget,atomic_json,sha256,shared_root

EVENT_COLS = ('death_details.game_time_s','death_details.death_duration_s',
              'items.game_time_s','items.item_id','items.sold_time_s','items.flags',
              'objectives.destroyed_time_s','objectives.team','objectives.team_objective')
CORE_COLS = ('match_id','start_time','created_at','duration_s','match_mode','game_mode',
             'match_outcome','winning_team','not_scored','account_id','player_slot','team',
             'game_mode_version')
REQUIRED = CORE_COLS+('stats.time_stamp_s',)+tuple('stats.'+s for s in STATS)


def import_development(files,version,max_games=10000):
    if Path(version).name!=version or not (1<=max_games<=10000):
        raise ValueError('Invalid immutable dataset version or game cap')
    files=[Path(p).resolve() for p in files]
    root=shared_root();target=root/'datasets'/version
    if target.exists():
        raise ValueError('Version already exists; do not overwrite a dataset')
    status=BrowserBudget().status()
    if status['disk_remaining_bytes']<2_500_000_000:
        raise ValueError('Need 2.5GB reserved processing/spill space; notify before expansion')
    for p in files:
        if not p.is_relative_to((root/'downloads').resolve()):
            raise ValueError('Only manifested local browser downloads are inputs')
    target.mkdir(parents=True)
    con=duckdb.connect()
    con.execute("SET memory_limit='1GB'")
    con.execute("SET threads=2")
    con.execute("SET TimeZone='UTC'")
    con.execute("SET max_temp_directory_size='2GB'")
    spill=target/'temporary-spill';spill.mkdir()
    con.execute('SET temp_directory = ?', [str(spill)])
    con.read_parquet([str(p) for p in files],union_by_name=True).create_view('raw')
    schema={r[0] for r in con.execute('DESCRIBE raw').fetchall()}
    missing=set(REQUIRED)-schema
    if missing:
        raise ValueError('Missing required columns: '+str(sorted(missing)))
    cols=list(REQUIRED)+[c for c in EVENT_COLS if c in schema]
    q=lambda c:'"'+c.replace('"','""')+'"'
    projection=', '.join(q(c) for c in cols)
    # Equal-timestamp contradictions are rejected, not arbitrarily selected.
    con.execute('CREATE TEMP VIEW versioned AS SELECT *,hash(r) AS row_hash FROM raw r')
    conflicts=con.execute('''SELECT count(*) FROM (
        SELECT match_id,account_id,created_at FROM versioned
        GROUP BY ALL HAVING count(DISTINCT row_hash)>1)''').fetchone()[0]
    if conflicts:
        raise ValueError(f'Conflicting equal-version player rows: {conflicts}')
    con.execute('''CREATE TEMP VIEW latest AS SELECT * EXCLUDE(rn,row_hash) FROM (
        SELECT *,row_number() OVER(PARTITION BY match_id,account_id ORDER BY created_at DESC) rn
        FROM versioned) WHERE rn=1''')
    total_rows,unique_games=con.execute('SELECT count(*),count(distinct match_id) FROM latest').fetchone()
    # Order independently of outcomes; incomplete rosters are checked in Python.
    con.execute(f'''SELECT {projection} FROM latest WHERE match_mode='Ranked' AND game_mode='Normal'
        AND match_outcome='TeamWin' AND winning_team IN ('Team0','Team1')
        AND not_scored IS DISTINCT FROM true AND duration_s>0
        ORDER BY start_time,match_id,player_slot''')
    names=[d[0] for d in con.description]
    pending=[];current=None;frames=[];games=[];excluded=Counter();inspected_ids=[]

    def consume(players):
        if not players or len(games)>=max_games:
            return
        mid=int(players[0]['match_id']);inspected_ids.append(mid)
        try:
            stamps=common_snapshots(players)
            if not stamps:
                raise ValueError('No complete pre-ending snapshot')
            # The match-wide arrays must agree across all twelve metadata copies.
            for key in ('objectives.destroyed_time_s','objectives.team','objectives.team_objective'):
                if any(p.get(key)!=players[0].get(key) for p in players[1:]):
                    raise ValueError('Conflicting objective histories')
            p=players[0]
            availability=max(x['created_at'] for x in players)
            end_lower=p['start_time'].timestamp()+p['duration_s']
            if availability.timestamp()<end_lower:
                raise ValueError('Metadata creation precedes possible match end')
            label=int(p['winning_team']=='Team0')
            rows=[{'match_id':mid,'start_time_utc':p['start_time'].isoformat(),
                   'outcome_available_at_utc':availability.isoformat(),
                   'observed_seconds':float(t),'team_a_win':label,
                   'game_mode_version':p['game_mode_version'],**feature_row(players,t)} for t in stamps]
            frames.extend(rows)
            games.append({'match_id':mid,'start_time_utc':p['start_time'].isoformat(),
                          'outcome_available_at_utc':availability.isoformat(),
                          'duration_s':int(p['duration_s']),'team_a_win':label,
                          'frames':len(rows),'game_mode_version':p['game_mode_version']})
        except (ValueError,KeyError,TypeError) as error:
            excluded[str(error)]+=1

    while True:
        batch=con.fetchmany(1024)
        if not batch:
            break
        for values in batch:
            row=dict(zip(names,values));mid=int(row['match_id'])
            if current is not None and mid!=current:
                consume(pending);pending=[]
            current=mid;pending.append(row)
        if len(games)>=max_games:
            break
    consume(pending)
    if not frames:
        atomic_json(target/'IMPORT_FAILED.json',{'excluded':dict(excluded),'inspected_ids':inspected_ids})
        raise ValueError('No eligible complete Ranked games')
    df=pd.DataFrame(frames)
    con.close()
    out=duckdb.connect();out.register('features',df)
    out.execute('COPY features TO ? (FORMAT PARQUET, COMPRESSION ZSTD)',[str(target/'features.parquet')])
    out.close()
    atomic_json(target/'matches.json',games)
    manifest={'schema_version':1,'version':version,'purpose':'development_only',
              'imported_at_utc':datetime.now(timezone.utc).isoformat(),'duckdb_version':duckdb.__version__,
              'source_files':{p.name:{'bytes':p.stat().st_size,'sha256':sha256(p)} for p in files},
              'raw_latest_rows':total_rows,'raw_latest_unique_matches':unique_games,
              'eligible_matches':len(games),'frames':len(df),'excluded_games':dict(excluded),
              'inspected_ranked_match_ids':inspected_ids,'feature_order':ALL_FEATURES,
              'stat_timing':'actual complete shared stat timestamps; no interpolation',
              'outcome_availability':'max created_at across latest player rows; conservative observed provider availability upper bound',
              'life_timer_policy':'completed death duration is excluded; remaining timers/verified alive counts unavailable',
              'item_policy':'past transaction event counts only; owned slots/component consumption unverified',
              'features_sha256':sha256(target/'features.parquet'),'matches_sha256':sha256(target/'matches.json')}
    atomic_json(target/'manifest.json',manifest)
    print(json.dumps({k:manifest[k] for k in ['version','eligible_matches','frames','excluded_games']}))
    return manifest


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--version',required=True);p.add_argument('--max-games',type=int,default=10000)
    p.add_argument('files',nargs='+');args=p.parse_args()
    import_development(args.files,args.version,args.max_games)
