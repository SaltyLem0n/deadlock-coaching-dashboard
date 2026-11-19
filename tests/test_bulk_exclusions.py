"""Keep already acquired raw IDs out of fresh final testing, even if unsampled."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deadlock_live.shared import atomic_json


@unittest.skipUnless(importlib.util.find_spec('duckdb'),'Optional bulk tools required')
class PriorInventoryTests(unittest.TestCase):
    def test_reuse_inventory_and_full_final_exclusions_have_distinct_scopes(self):
        import duckdb
        from deadlock_live.bulk import exclusions
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);project=root/'project';shared=root/'shared';research=root/'research'
            (project/'data').mkdir(parents=True)
            (project/'data/known.csv').write_text('match_id\n1\n2\n2\n',encoding='utf-8')
            atomic_json(project/'sessions/known.json',{'match_id':3})
            atomic_json(project/'live-v2/1234.json',{})
            path=shared/'downloads/local.parquet';path.parent.mkdir(parents=True)
            con=duckdb.connect()
            con.execute('COPY (SELECT * FROM (VALUES(5),(6),(6)) t(match_id)) TO ?(FORMAT PARQUET)',[str(path)])
            con.close()
            with patch.object(exclusions,'PROJECT',project),patch.object(exclusions,'shared_root',return_value=shared):
                legacy=exclusions.prior_inventory(include_browser=False,research_root=research)
                full=exclusions.prior_inventory(research_root=research)
            self.assertEqual(legacy['match_ids'],[1,2,3,1234])
            self.assertEqual(full['match_ids'],[1,2,3,5,6,1234])
            self.assertFalse(legacy['includes_browser_parts'])
            self.assertTrue(full['includes_browser_parts'])


if __name__=='__main__':unittest.main()
