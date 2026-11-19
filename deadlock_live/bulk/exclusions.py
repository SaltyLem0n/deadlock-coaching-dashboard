"""Inventory previously acquired IDs before reserving a genuinely new final cohort."""
import csv
from pathlib import Path
import re

import duckdb

from deadlock_live.shared import PROJECT,shared_root

MATCH_KEY=re.compile(rb'"match_id"\s*:\s*(\d+)')


def prior_inventory(*,include_browser=True,research_root=None):
    research=Path(research_root or r'D:\SCHOOL DOCs\ICT 324\Deadlock Project')
    roots=[PROJECT/'data',PROJECT/'experiments',PROJECT/'live-v2',PROJECT/'models',
           PROJECT/'sessions',PROJECT/'runtime',
           research/'data-study',research/'data-pilot']
    all_ids=set();counts={}
    for root in roots:
        local=set()
        if not root.exists():continue
        for path in root.rglob('*'):
            if not path.is_file():continue
            if path.suffix=='.csv':
                with path.open(encoding='utf-8-sig',newline='') as stream:
                    reader=csv.DictReader(stream)
                    if reader.fieldnames and 'match_id' in reader.fieldnames:
                        for row in reader:
                            value=row.get('match_id','')
                            if str(value).isdigit() and int(value)>0:local.add(int(value))
            elif path.suffix=='.json':
                if path.stem.isdigit() and int(path.stem)>0:local.add(int(path.stem))
                # Whole small metadata/discovery files; bounded header for large
                # single-match histories. Roster IDs are never captured/published.
                with path.open('rb') as stream:
                    body=stream.read(2_000_001 if path.stat().st_size<=2_000_000 else 16_384)
                local.update(int(v) for v in MATCH_KEY.findall(body) if int(v)>0)
        counts[str(root)]=len(local);all_ids.update(local)
    # Every downloaded part exposes its raw labels, even for unselected records.
    if include_browser:
        con=duckdb.connect();con.execute("SET memory_limit='512MB'")
        for path in (shared_root()/'downloads').glob('*.parquet'):
            ids={int(r[0]) for r in con.execute('SELECT DISTINCT match_id FROM read_parquet(?)',[str(path)]).fetchall()}
            counts[str(path)]=len(ids);all_ids.update(ids)
        con.close()
    return {'match_ids':sorted(all_ids),'source_unique_counts':counts,'total_unique':len(all_ids),
            'includes_browser_parts':include_browser,
            'scope':'CSV match_id columns and JSON match_id keys/numeric history filenames; browser parts included only when explicitly requested',
            'limitation':'large single-match JSON headers are bounded; complete numeric-file/cohort/discovery inventories supply membership'}
