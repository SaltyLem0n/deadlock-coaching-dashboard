"""Export frozen ICT 324 models and prove parity before live inference."""
import hashlib
import json
import shutil
import sys
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.base import clone
from threadpoolctl import threadpool_limits

from .teams import TEAM_NAMES, predicted_side_for_score, soul_lead_side
from .shared import model_folder

DEFAULT_RESEARCH = Path(r'D:\SCHOOL DOCs\ICT 324\Deadlock Project')
PROJECT = Path(__file__).resolve().parents[1]
FORBIDDEN = {'match_id', 'team_a_win', 'start_time_utc', 'partition', 'test_window_utc',
             'duration_s', 'cutoff_seconds', 'observed_seconds'}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def export_models(research_path=DEFAULT_RESEARCH, destination=None):
    source = Path(research_path) / 'data-study' / 'final-comparison'
    target = Path(destination or PROJECT / 'models')
    target.mkdir(parents=True, exist_ok=True)
    protocol = json.loads((source / 'frozen_protocol.json').read_bytes())
    if sklearn.__version__ != protocol['sklearn_version']:
        raise ValueError(f"Use scikit-learn {protocol['sklearn_version']} to reproduce the refined models")
    sys.path.insert(0, str(source))
    from run_final import model_templates
    templates = model_templates()
    data = pd.read_csv(source / 'clean_matches.csv', float_precision='round_trip')
    reference = pd.read_csv(source / 'audit' / 'primary_predictions.csv', float_precision='round_trip')
    results, artifacts = [], []
    with threadpool_limits(limits=1):
        for config in protocol['configurations']:
            if not config['primary']:
                continue
            cutoff = config['minute'] * 60
            stage = data.loc[data['cutoff_seconds'].eq(cutoff)]
            fit = stage.loc[stage['partition'].eq('fit')]
            validation = stage.loc[stage['partition'].eq('validation')]
            test = stage.loc[stage['partition'].eq('test')].sort_values('match_id')
            if set(fit['match_id']) != set(protocol['fit_ids']) or len(fit) != 639:
                raise ValueError('Fitting partition differs from the frozen research protocol')
            if set(validation['match_id']) != set(protocol['validation_ids']):
                raise ValueError('Validation partition differs from the frozen research protocol')
            if len(test) != 200 or set(fit['match_id']) & set(test['match_id']):
                raise ValueError('Invalid held-out partition')
            if FORBIDDEN.intersection(config['columns']):
                raise ValueError('Outcome or metadata leaked into predictor columns')
            model = clone(templates[config['model']])
            model.fit(fit[config['columns']], fit['team_a_win'])
            scores = model.predict_proba(test[config['columns']])[:, 1]
            expected = reference.loc[reference['minute'].eq(config['minute'])].sort_values('match_id')
            if list(expected['match_id']) != list(test['match_id']):
                raise ValueError('Reference prediction match IDs differ')
            np.testing.assert_allclose(scores, expected['score_team_a'], rtol=0, atol=1e-12)
            decisions = (scores >= config['threshold']).astype(int)
            np.testing.assert_array_equal(decisions, expected['predicted_team_a_win'])
            correct = int((decisions == test['team_a_win'].to_numpy()).sum())
            artifact_path = target / f'checkpoint-{config["minute"]}.joblib'
            joblib.dump({'model': model, 'config': config}, artifact_path)
            artifacts.append({'file': artifact_path.name, 'sha256': sha256(artifact_path), **config})
            results.append({'minute': config['minute'], 'model': config['model'], 'matches': 200,
                            'correct': correct, 'accuracy': correct / 200, 'score_parity': True})
    for name in ('clean_matches.csv', 'frozen_protocol.json'):
        shutil.copyfile(source / name, target / name)
    majority = int(data.loc[data['partition'].eq('fit') & data['cutoff_seconds'].eq(540), 'team_a_win'].mode().iloc[0])
    manifest = {'research_path': str(Path(research_path).resolve()), 'sklearn_version': sklearn.__version__,
                'model_origin': 'ICT 324 frozen final comparison; original fitting partition only',
                'fit_matches': 639, 'validation_matches': 161, 'test_matches': 200,
                'calibrated': False, 'majority_team_a': majority,
                'team_mapping': {'team_a': 'Amber Hand (live team 2 / metadata Team0)',
                                 'team_b': 'Sapphire Flame (live team 3 / metadata Team1)'},
                'source_hashes': {name: sha256(source / name) for name in
                                  ('clean_matches.csv', 'frozen_protocol.json', 'run_final.py', 'final_data.py')},
                'artifacts': artifacts, 'verification': results}
    (target / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return manifest


class ResearchModels:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder is not None else model_folder('ict324', PROJECT / 'models')
        self.manifest = json.loads((self.folder / 'manifest.json').read_bytes())
        if sklearn.__version__ != self.manifest['sklearn_version']:
            raise ValueError('Installed scikit-learn differs from the verified model bundle')
        self.models = {}
        for artifact in self.manifest['artifacts']:
            path = self.folder / artifact['file']
            if sha256(path) != artifact['sha256']:
                raise ValueError('A model artifact differs from its verified manifest')
            self.models[artifact['minute'] * 60] = joblib.load(path)

    def predict(self, cutoff, features, observed_seconds, mode='checkpoint'):
        bundle = self.models[cutoff]
        config = bundle['config']
        values = pd.DataFrame([features]).reindex(columns=config['columns'])
        if values.isna().any().any():
            missing = list(values.columns[values.isna().any()])
            raise ValueError('Missing required model inputs: ' + ', '.join(missing))
        score = float(bundle['model'].predict_proba(values)[0, 1])
        # Sides are stable identifiers; display names come only from the central team map.
        side = predicted_side_for_score(score, config['threshold'])
        lead_side = soul_lead_side(features['souls_difference'], self.manifest['majority_team_a'])
        return {'cutoff_seconds': cutoff, 'observed_seconds': observed_seconds, 'mode': mode,
                'model': config['model'], 'feature_set': config['features'], 'threshold': config['threshold'],
                'score_team_a': score, 'score_team_b': 1 - score,
                'predicted_winner': TEAM_NAMES[side], 'predicted_side': side,
                'soul_lead_winner': TEAM_NAMES[lead_side], 'soul_lead_side': lead_side,
                'score_by_side': {'team_a': score, 'team_b': 1 - score},
                'team_names': dict(TEAM_NAMES),
                'calibrated': False, 'features': features}
