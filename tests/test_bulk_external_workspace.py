"""Disk snapshots must preserve transfer charges and avoid counting a snapshot twice."""
import json
from pathlib import Path
import tempfile
import unittest
from deadlock_live.shared import BrowserBudget,atomic_json
from scripts.account_bulk_external_workspace import account


class ExternalWorkspaceTests(unittest.TestCase):
    def test_repeated_snapshots_keep_baseline_and_attempt_charges(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);project=root/'project';shared=root/'shared';api=root/'api.json'
            atomic_json(api,{'total_downloaded_bytes':12,'active_reserved_bytes':0})
            budget=BrowserBudget(shared,api,download_directory=root/'external')
            attempts=[{'name':'preserved','allowance_bytes':34,'status':'failed','url':'https://data.deadlock-api.com/file.parquet'}]
            atomic_json(budget.file,{'migration_extra_bytes':100,'attempts':attempts})
            target=project/'experiments/browser-bulk/output.txt';target.parent.mkdir(parents=True)
            target.write_bytes(b'12345')
            first=account(project,budget,growth_allowance=10)
            second=account(project,budget,growth_allowance=10)
            state=json.loads(budget.file.read_text())
            self.assertEqual(state['migration_base_bytes'],100)
            self.assertEqual(state['migration_extra_bytes'],115)
            self.assertEqual(state['attempts'],attempts)
            self.assertEqual(first['status']['combined_incoming_bytes'],46)
            self.assertEqual(second['status']['combined_incoming_bytes'],46)


if __name__=='__main__':unittest.main()
