"""Class-demo comparison using the original frozen soul-lead baseline, never a refit."""
import json
import math
from pathlib import Path

import numpy as np

from .shared import PROJECT, sha256
from .v2.training import SoulLeadLogisticBaseline

VERSION = 'live-v2-20261119-ranked500'
MANIFEST_SHA256 = 'e6a816d2b5b49a676e879c1f5db8a3f4049642229f29cb273f2f48f66758530d'


class FrozenDemoComparison:
    """Compare one identical causal observation; inherit all active-model gates."""

    def __init__(self, manifest_path=None):
        self.baseline = None
        self.reason = None
        try:
            path = Path(manifest_path or PROJECT/'live-v2/models'/VERSION/'model_manifest.json')
            if sha256(path) != MANIFEST_SHA256:
                raise ValueError('Original comparison manifest hash differs')
            manifest = json.loads(path.read_text())
            if manifest['model_version'] != VERSION:
                raise ValueError('Unexpected comparison model version')
            self.baseline = SoulLeadLogisticBaseline.from_manifest_dict(
                manifest['baselines']['soul_lead_logistic'])
        except (OSError, ValueError, KeyError) as error:
            self.reason = str(error)

    def snapshot(self, sample, prediction):
        # Original 100-game held-out metrics, not measurements from this live game.
        out = {'available':False, 'reason':self.reason, 'model_version':VERSION,
               'baseline_name':'Soul lead (logistic)', 'model_name':'Live-v2 (experimental)',
               'baseline_prob_coached_team':None, 'model_prob_coached_team':None,
               'observed_seconds':None, 'coached_team':None,
               'held_out_games':100, 'baseline_test_brier':0.17328469519816386,
               'model_test_brier':0.200223516722519,
               'evaluation_scope':'Original 100-match held-out evaluation; match-balanced frame Brier',
               'baseline_manifest_sha256':MANIFEST_SHA256}
        if self.baseline is None:
            return out
        if not isinstance(prediction, dict) or not prediction.get('available'):
            out['reason'] = 'Waiting for an available, verified continuous prediction.'
            return out
        if prediction.get('freshness', {}).get('stale'):
            out['reason'] = 'Comparison suppressed while the prediction is stale.'
            return out
        if prediction.get('model_version') != VERSION:
            out['reason'] = 'Comparison belongs to a different frozen model version.'
            return out
        try:
            obs = sample['observed_seconds']
            difference = sample['features']['souls_difference']
            probability = prediction['prob_coached_team']
            predicted_obs = prediction['observed_seconds']
            if any(isinstance(v, bool) or not isinstance(v, (int,float))
                   or not math.isfinite(v) for v in (obs,difference,probability,predicted_obs)):
                raise ValueError('Missing or invalid comparison observations')
            if abs(obs-predicted_obs) > 1e-9:
                raise ValueError('Comparison and model observations differ')
            if not 0 <= probability <= 1:
                raise ValueError('Invalid model probability')
            side = prediction['coached_team']
            if side not in ('team_a','team_b'):
                raise ValueError('Unknown comparison team')
            p_a = float(self.baseline.predict_proba(np.array([difference]))[0])
        except (KeyError, TypeError, ValueError) as error:
            out['reason'] = str(error)
            return out
        out.update(available=True, reason=None, coached_team=side, observed_seconds=float(obs),
                   baseline_prob_coached_team=p_a if side=='team_a' else 1-p_a,
                   model_prob_coached_team=float(probability))
        return out
