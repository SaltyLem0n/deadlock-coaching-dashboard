"""Local presentation comparison: no API calls, fitting or research artifact changes."""
import copy
from pathlib import Path
import tempfile
import unittest

import numpy as np

from deadlock_live.demo_comparison import FrozenDemoComparison, VERSION


class DemoComparisonTests(unittest.TestCase):
    def setUp(self):
        self.comparison = FrozenDemoComparison()
        self.assertIsNotNone(self.comparison.baseline)
        self.sample = {'observed_seconds':1200.0, 'features':{'souls_difference':12000}}
        self.prediction = {'available':True,'model_version':VERSION,'coached_team':'team_a',
                           'observed_seconds':1200.0,'prob_coached_team':0.65,
                           'freshness':{'stale':False}}

    def test_saved_baseline_and_orientation_are_used_without_refitting(self):
        result = self.comparison.snapshot(self.sample,self.prediction)
        expected = self.comparison.baseline.predict_proba(np.array([12000]))[0]
        self.assertTrue(result['available'])
        self.assertEqual(result['baseline_prob_coached_team'],expected)
        self.assertEqual(result['model_prob_coached_team'],0.65)
        self.prediction.update(coached_team='team_b',prob_coached_team=0.35)
        flipped = self.comparison.snapshot(self.sample,self.prediction)
        self.assertEqual(flipped['baseline_prob_coached_team'],1-expected)
        self.sample['features']['souls_difference'] = 0
        self.assertEqual(self.comparison.snapshot(self.sample,self.prediction)['baseline_prob_coached_team'],0.5)

    def test_stale_blocked_different_version_and_misaligned_states_fail_closed(self):
        for change in [{'available':False},{'freshness':{'stale':True}},
                       {'model_version':'another-model'},{'observed_seconds':1195},
                       {'coached_team':'unknown'}]:
            prediction = {**copy.deepcopy(self.prediction),**change}
            result = self.comparison.snapshot(self.sample,prediction)
            self.assertFalse(result['available'])
            self.assertIsNone(result['baseline_prob_coached_team'])

    def test_unknown_or_nonfinite_souls_never_become_a_tie(self):
        for value in [None,True,float('nan'),float('inf')]:
            self.sample['features']['souls_difference'] = value
            result = self.comparison.snapshot(self.sample,self.prediction)
            self.assertFalse(result['available'])
            self.assertIsNone(result['baseline_prob_coached_team'])

    def test_changed_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'manifest.json';path.write_text('{}')
            comparison = FrozenDemoComparison(path)
            result = comparison.snapshot(self.sample,self.prediction)
            self.assertFalse(result['available'])
            self.assertIn('hash differs',result['reason'])


if __name__=='__main__':
    unittest.main()
