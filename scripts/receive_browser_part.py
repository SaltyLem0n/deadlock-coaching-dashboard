"""Receipt and settle one already downloaded official file; never starts a transfer."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deadlock_live.shared import BrowserBudget, atomic_json, sha256, shared_root


def receive(attempt_name):
    import duckdb
    budget = BrowserBudget()
    entry = next(a for a in budget.read()['attempts'] if a['name'] == attempt_name)
    path = shared_root()/'downloads'/Path(urlparse(entry['url']).path).name
    receipt = shared_root()/'manifests'/(attempt_name+'-receipt.json')
    if entry['status'] != 'reserved' or receipt.exists():
        raise ValueError('Attempt already settled or receipt exists')
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.stat().st_size > entry['allowance_bytes']:
        raise ValueError('File exceeds the reserved allowance; stop before further processing')
    with path.open('rb') as stream:
        assert stream.read(4) == b'PAR1', 'Not a Parquet header'
        stream.seek(-4, 2)
        assert stream.read(4) == b'PAR1', 'Incomplete Parquet footer'
    origin = Path(str(path)+':Zone.Identifier')
    origin_status = 'not retained; original filename and reserved official URL only'
    if origin.exists():
        lines = origin.read_text(errors='replace').splitlines()
        host = next((line.split('=', 1)[1] for line in lines if line.startswith('HostUrl=')), None)
        if host is not None:
            host=host.strip().rstrip('\x00')
            if host == 'about:internet':
                origin_status = 'generic Windows internet mark; no origin URL retained; original filename and reservation only'
            elif host != entry['url']:
                raise ValueError('Browser origin differs from selected official URL')
            else:
                origin_status = 'Windows browser HostUrl exactly matches reserved official URL'
    con = duckdb.connect()
    try:
        con.execute("SET memory_limit='512MB'")
        con.execute("SET threads=1")
        con.execute("SET TimeZone='UTC'")
        modes = con.execute('SELECT match_mode,game_mode,count(*) FROM read_parquet(?) GROUP BY ALL', [str(path)]).fetchall()
        n, ids, lower, upper = con.execute('SELECT count(*),count(distinct match_id),min(start_time),max(start_time) FROM read_parquet(?)', [str(path)]).fetchone()
    finally:
        con.close()
    record = {'verified_at_utc': datetime.now(timezone.utc).isoformat(), 'attempt': attempt_name,
              'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha256(path),
              'source_url': entry['url'], 'origin_check': origin_status,
              'rows': n, 'unique_raw_matches': ids,
              'actual_start_range': [lower.isoformat(), upper.isoformat()],
              'mode_rows': [{'match_mode': m, 'game_mode': g, 'rows': rows} for m, g, rows in modes],
              'scope': 'file completeness/schema and coverage; not roster/feature or model verification'}
    budget.settle(attempt_name, file=path)
    atomic_json(receipt, record)
    print(json.dumps(record, indent=2))
    return record


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('attempt_name')
    receive(parser.parse_args().attempt_name)
