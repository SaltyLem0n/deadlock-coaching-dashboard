"""Small synthetic interface check; does not produce research-performance evidence."""
import importlib.util
import unittest
from unittest.mock import patch


@unittest.skipUnless(importlib.util.find_spec('duckdb'),'Optional requirements-bulk.txt required')
class TrainingContractTests(unittest.TestCase):
    def test_preprocessing_and_calibration_use_their_own_rows(self):
        import numpy as np
        import pandas as pd
        from threadpoolctl import threadpool_limits
        from deadlock_live.bulk.training import fit_step,score
        def frame(start,n):
            ids=np.repeat(np.arange(start,start+n),2)
            labels=(ids%2).astype(int)
            return pd.DataFrame({'match_id':ids,'team_a_win':labels,
                                 'elapsed_seconds':np.tile([180.,360.],n),
                                 'net_worth_diff':(2*labels-1)*1000.})
        fit,tune,cal=frame(0,30),frame(30,20),frame(50,20)
        grid=[{'name':'lr_test','family':'lr','C':1.},
              {'name':'hgb_test','family':'hgb','leaves':15}]
        with patch('deadlock_live.bulk.training.GRID',grid),threadpool_limits(limits=1):
            result=fit_step(('elapsed_seconds','net_worth_diff'),fit,tune,cal)
            for bundle in result['families'].values():
                self.assertEqual(bundle['preprocessor'].fit_row_count_,len(fit))
                self.assertEqual(bundle['calibrator'].fit_row_count_,len(cal))
                self.assertEqual(bundle['calibrator'].fit_weight_sum_,20)
                raw,p=score(bundle,tune)
                self.assertTrue(np.isfinite(p).all())
                self.assertTrue(((p>=0)&(p<=1)).all())


if __name__=='__main__':unittest.main()
