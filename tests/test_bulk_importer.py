"""Real local Parquet integration tests (synthetic records, never research evidence)."""
import contextlib
import copy
from datetime import datetime,timezone,timedelta
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    import duckdb
except ImportError:
    duckdb=None
import pandas as pd

from tests.test_shared_bulk import game


@unittest.skipIf(duckdb is None,'Install optional requirements-bulk.txt for Parquet integration tests')
class ParquetImportTests(unittest.TestCase):
    def records(self):
        rows=game();start=datetime(2026,1,1,tzinfo=timezone.utc)
        for p in rows:
            p.update(start_time=start,created_at=start+timedelta(hours=1),not_scored=False,game_mode_version=2)
        return rows

    def run_import(self,root,rows):
        from deadlock_live.bulk.importer import import_development
        folder=root/'downloads';folder.mkdir(exist_ok=True);path=folder/'fixture.parquet'
        con=duckdb.connect();con.register('input',pd.DataFrame(rows))
        con.execute('COPY input TO ?(FORMAT PARQUET)',[str(path)]);con.close()
        with patch('deadlock_live.bulk.importer.shared_root',return_value=root),\
             patch('deadlock_live.bulk.importer.BrowserBudget') as budget,\
             contextlib.redirect_stdout(io.StringIO()):
            budget.return_value.status.return_value={'disk_remaining_bytes':10_000_000_000}
            return import_development([path],'fixture-v1')

    def test_newest_player_version_is_used_without_duplicate_games(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);rows=self.records();new=copy.deepcopy(rows[0])
            new['created_at']+=timedelta(minutes=1);new['stats.net_worth'][1]+=100
            result=self.run_import(root,[*rows,new])
            self.assertEqual(result['eligible_matches'],1);self.assertEqual(result['frames'],3)
            self.assertEqual(result['acquired_match_ids'],[1])
            con=duckdb.connect();frame=con.read_parquet(str(root/'datasets/fixture-v1/features.parquet')).df();con.close()
            self.assertEqual(float(frame.loc[frame.observed_seconds.eq(360),'net_worth_a'].iloc[0]),12115)

    def test_equal_version_contradictions_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            rows=self.records();conflict=copy.deepcopy(rows[0]);conflict['stats.kills'][1]=99
            with self.assertRaisesRegex(ValueError,'Conflicting equal-version'):
                self.run_import(Path(temp),[*rows,conflict])


if __name__=='__main__':unittest.main()
