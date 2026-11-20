"""Availability-amended final Parquet importer; static copy of frozen importer body.

Only the final-file acquisition guard and manifest code/amendment provenance differ
from ``deadlock_live.bulk.importer.import_development``. A dedicated AST parity test
verifies that the entire DuckDB projection, deduplication, conflict rejection,
windowing, deterministic sampling, roster/feature validation, and output body are
unchanged. Never modifies any of the 14 frozen source files.
"""
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

import duckdb
import pandas as pd

from deadlock_live.bulk.features import ALL_FEATURES,STATS,common_snapshots,feature_row
from deadlock_live.bulk.importer import CORE_COLS,EVENT_COLS,REQUIRED
from deadlock_live.shared import BrowserBudget,atomic_json,sha256,shared_root


def import_amended_final(files,version,max_games=10000,per_day_cap=1000,*,purpose='final_test',
                         frozen_candidate=None,excluded_match_ids=None,minimum_start_utc=None,
                         maximum_start_utc=None,amendment_path=None,amendment_sha256=None):
    if Path(version).name!=version or not (1<=max_games<=10000) or not (1<=per_day_cap<=2000):
        raise ValueError('Invalid immutable dataset version or game cap')
    files=[Path(p).resolve() for p in files]
    if purpose!='final_test':
        raise ValueError('Amended importer is restricted to purpose=final_test')
    if not frozen_candidate or not amendment_path or not amendment_sha256:
        raise ValueError('Amended final import requires frozen_candidate, amendment_path and amendment_sha256')
    from deadlock_live.bulk.amended_evaluation import guard_final_files
    frozen,_=guard_final_files(files,frozen_candidate,amendment_path,amendment_sha256)
    declared=frozen['final_source_selection']
    if (minimum_start_utc!=declared['minimum_start_utc']
            or maximum_start_utc!=declared['maximum_start_exclusive_utc']
            or max_games!=declared['sampling']['maximum_games']
            or per_day_cap!=declared['sampling']['per_utc_start_day_cap']
            or set(excluded_match_ids or [])!=set(frozen['all_previously_acquired_match_ids'])):
        raise ValueError('Final import eligibility/sampling differs from frozen protocol')
    root=shared_root();target=root/'datasets'/version
    if target.exists():
        raise ValueError('Version already exists; do not overwrite a dataset')
    budget=BrowserBudget();status=budget.status()
    if status['disk_remaining_bytes']<2_500_000_000:
        raise ValueError('Need 2.5GB reserved processing/spill space; notify before expansion')
    browser_receipts={}
    for p in files:
        if not p.is_relative_to((root/'downloads').resolve()):
            raise ValueError('Only manifested local browser downloads are inputs')
        digest=sha256(p)
        matching=[a for a in budget.read()['attempts'] if a['status']=='complete'
                  and (root/a.get('file','')).resolve()==p and a.get('sha256')==digest]
        if not matching:
            raise ValueError('Missing settled browser receipt for input: '+p.name)
        browser_receipts[p.name]={'attempt':matching[0]['name'],'source_url':matching[0]['url'],'sha256':digest}
    target.mkdir(parents=True)
    con=duckdb.connect()
    con.execute("SET memory_limit='1GB'")
    con.execute("SET threads=1")
    con.execute("SET preserve_insertion_order=false")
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
    # Hash only retained model/evaluation inputs. Hashing all164 source columns
    # forces decoding irrelevant damage/position arrays and defeats projection.
    con.execute(f'CREATE TEMP VIEW versioned AS SELECT *,hash(r) AS row_hash FROM (SELECT {projection} FROM raw) r')
    conflicts=con.execute('''SELECT count(*) FROM (
        SELECT match_id,account_id,created_at FROM versioned
        GROUP BY ALL HAVING count(DISTINCT row_hash)>1)''').fetchone()[0]
    if conflicts:
        raise ValueError(f'Conflicting equal-version player rows: {conflicts}')
    con.execute('''CREATE TEMP VIEW latest AS SELECT * EXCLUDE(rn,row_hash) FROM (
        SELECT *,row_number() OVER(PARTITION BY match_id,account_id ORDER BY created_at DESC) rn
        FROM versioned) WHERE rn=1''')
    total_rows,unique_games=con.execute('SELECT count(*),count(distinct match_id) FROM latest').fetchone()
    # Acquisition exposes the whole part, not only selected training rows. These
    # IDs must all be excluded from any later untouched final cohort.
    acquired_ids=[int(r[0]) for r in con.execute('SELECT DISTINCT match_id FROM latest ORDER BY match_id').fetchall()]
    time_condition=''
    if minimum_start_utc is not None:
        lower=datetime.fromisoformat(minimum_start_utc).timestamp()
        time_condition=f' AND epoch(start_time)>={float(lower)}'
    if maximum_start_utc is not None:
        upper=datetime.fromisoformat(maximum_start_utc).timestamp()
        if minimum_start_utc is not None and upper<=lower:
            raise ValueError('Invalid match-start window')
        time_condition+=f' AND epoch(start_time)<{float(upper)}'
    con.execute('''CREATE TEMP VIEW candidates AS SELECT match_id,min(start_time) first_start,
        count(*) player_rows,count(distinct account_id) accounts,count(distinct player_slot) slots,
        count(*) FILTER(WHERE team='Team0') side_a,count(*) FILTER(WHERE team='Team1') side_b
        FROM latest WHERE match_mode='Ranked' AND game_mode='Normal' AND match_outcome='TeamWin'
        AND winning_team IN ('Team0','Team1') AND not_scored IS DISTINCT FROM true AND duration_s>0'''+
        time_condition+' GROUP BY match_id')
    candidate_count=con.execute('SELECT count(*) FROM candidates').fetchone()[0]
    roster_count=con.execute('''SELECT count(*) FROM candidates WHERE player_rows=12
        AND accounts=12 AND slots=12 AND side_a=6 AND side_b=6''').fetchall()[0][0]
    exclusions=set(map(int,excluded_match_ids or []))
    excluded_frame=pd.DataFrame({'match_id':pd.Series(sorted(exclusions),dtype='uint64')})
    con.register('excluded_ids',excluded_frame)
    con.execute(f'''CREATE TEMP VIEW sampled AS SELECT match_id FROM (
        SELECT match_id,row_number() OVER(PARTITION BY date_trunc('day',first_start)
            ORDER BY hash(match_id,336)) day_order FROM candidates WHERE player_rows=12
            AND accounts=12 AND slots=12 AND side_a=6 AND side_b=6
            AND match_id NOT IN(SELECT match_id FROM excluded_ids)) WHERE day_order<={int(per_day_cap)}''')
    # Order independently of outcomes; incomplete rosters are checked in Python.
    con.execute(f'''SELECT {projection} FROM latest WHERE match_mode='Ranked' AND game_mode='Normal'
        AND match_outcome='TeamWin' AND winning_team IN ('Team0','Team1')
        AND not_scored IS DISTINCT FROM true AND duration_s>0 AND match_id IN(SELECT match_id FROM sampled)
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
    manifest={'schema_version':1,'version':version,'purpose':purpose,
              'imported_at_utc':datetime.now(timezone.utc).isoformat(),'duckdb_version':duckdb.__version__,
              'source_files':{p.name:{'bytes':p.stat().st_size,'sha256':sha256(p)} for p in files},
              'browser_receipts':browser_receipts,
              'raw_latest_rows':total_rows,'raw_latest_unique_matches':unique_games,
              'acquired_match_ids':acquired_ids,
              'ranked_candidate_games':candidate_count,'complete_roster_candidate_games':roster_count,
              'roster_exclusions':candidate_count-roster_count,
              'known_id_exclusion_count':len(exclusions),'frozen_candidate':frozen_candidate,
              'minimum_start_utc':minimum_start_utc,
              'maximum_start_exclusive_utc':maximum_start_utc,
              'sampling':{'per_utc_start_day_cap':per_day_cap,'seed':336,'order':'hash(match_id,336); no outcome-dependent selection'},
              'eligible_matches':len(games),'frames':len(df),'excluded_games':dict(excluded),
              'inspected_ranked_match_ids':inspected_ids,'feature_order':ALL_FEATURES,
              'stat_timing':'actual complete shared stat timestamps; no interpolation',
              'outcome_availability':'max created_at across latest player rows; conservative observed provider availability upper bound',
              'life_timer_policy':'snapshot death-count changes over the actual shared interval only; incomplete death_details and completed durations excluded; remaining timers/alive counts unavailable',
              'item_policy':'past transaction event counts only; owned slots/component consumption unverified',
              'features_sha256':sha256(target/'features.parquet'),'matches_sha256':sha256(target/'matches.json')}
    manifest['input_code_sha256']={name:sha256(Path(__file__).parent/name)
                                   for name in ('features.py','importer.py','amended_importer.py',
                                                'amended_evaluation.py','evaluation.py')}
    manifest['availability_amendment']={'amendment_file':Path(amendment_path).name,
                                        'amendment_sha256':amendment_sha256,
                                        'amended_importer_sha256':sha256(Path(__file__)),
                                        'amended_evaluator_sha256':sha256(Path(__file__).parent/'amended_evaluation.py')}
    atomic_json(target/'manifest.json',manifest)
    print(json.dumps({k:manifest[k] for k in ['version','eligible_matches','frames','excluded_games']}))
    return manifest
