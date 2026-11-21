"""Build the ICT336 learning/evidence notebook. Execution is a separate explicit step."""
from pathlib import Path
import textwrap
import nbformat as nbf

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / 'ICT336 Deadlock Code and Evidence.ipynb'
cells = []


def md(source):
    cells.append(nbf.v4.new_markdown_cell(textwrap.dedent(source).strip()))


def code(source):
    cells.append(nbf.v4.new_code_cell(textwrap.dedent(source).strip()))


md('''
# ICT 336 — Predicting Comebacks in Ranked Deadlock
## Code, explanations and reproducible evidence

**Prepared with Codex, 19 November 2026 (Asia/Bangkok).** This notebook is a learning and evidence companion to the local coaching dashboard. Its executable cells import the application's Python modules and inspect actual saved artifacts. The original ICT 324 notebook is preserved separately.

**Main finding:** the continuous system works with verified death/respawn and item/currency telemetry, but the new calibrated model **did not outperform the soul-lead baseline**. Its probabilities remain experimental. Implementation evidence and predictive accuracy are assessed separately throughout this notebook.

**New research review (Section20):** Agy's separate 1,018-match LDO-v1 experiment has favorable late-game point estimates, but paired uncertainty includes zero and the main development partitions were not outcome-purged. It remains offline-only; it has not replaced the active model.

**Reading order:** environment and integrity → research continuity → API semantics → cohort and causal features → training protocol → frozen results and limitations → recorded inference → coaching and items → saved live demonstration → reproducibility.

**Run All:** select this project's `.venv` Python kernel in VS Code. Install the optional tools with `.venv\\Scripts\\python.exe -m pip install -r requirements-notebook.txt` if needed. Run from the project root or a child directory. The notebook uses local files, makes no API requests, and does not collect data, refit models or repeat final-test evaluation. It writes only its own plot files under `validation/notebook/figures/`. Saved outputs and the standalone HTML copy can be read without running anything.

This is an evidence notebook for the implemented system, **not a claim that every course submission requirement has been satisfied**. Future course deliverables and new experiments must be checked against the assignment brief.
''')

code('''
from pathlib import Path
import sys, json, hashlib, inspect, copy, platform
from datetime import datetime, timezone
from importlib.metadata import version

candidates = [Path.cwd(), *Path.cwd().parents]
ROOT = next((p for p in candidates if (p / 'deadlock_live').is_dir()
             and (p / 'live-v2/active-model.json').is_file()), None)
assert ROOT is not None, 'Open/run this notebook from the dashboard project or a child folder.'
sys.path.insert(0, str(ROOT))

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from IPython.display import display, Markdown, Code, Image

get_ipython().run_line_magic('matplotlib', 'inline')
pd.set_option('display.max_colwidth', 85)
pd.set_option('display.max_rows', 24)
plt.rcParams.update({'figure.dpi': 120, 'font.size': 10,
                     'axes.spines.top': False, 'axes.spines.right': False})
FIGURES = ROOT / 'validation/notebook/figures'
FIGURES.mkdir(parents=True, exist_ok=True)
VERSION = ROOT / 'live-v2/models/live-v2-20261119-ranked500'

def read_json(relative):
    return json.loads((ROOT / relative).read_text(encoding='utf-8'))

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def show_source(function, lines=24):
    source, line = inspect.getsourcelines(function)
    path = Path(inspect.getsourcefile(function)).relative_to(ROOT)
    display(Markdown(f'**Imported implementation:** `{path}` beginning at line {line}. '
                     f'Excerpt: first {min(lines, len(source))} lines; use the file for full context.'))
    display(Code(''.join(source[:lines]), language='python'))

def show_figure(fig, filename):
    fig.savefig(FIGURES / filename, bbox_inches='tight', dpi=160)
    display(fig)
    plt.close(fig)

manifest = read_json('live-v2/models/live-v2-20261119-ranked500/model_manifest.json')
protocol = read_json('live-v2/models/live-v2-20261119-ranked500/frozen_protocol.json')
selection = read_json('live-v2/models/live-v2-20261119-ranked500/candidate_selection.json')
print('Notebook executed at:', datetime.now(timezone.utc).isoformat(), '(UTC)')
print('Kernel:', sys.executable)
display(pd.DataFrame([{'package': p, 'installed': version(p)} for p in
    ['scikit-learn', 'pandas', 'numpy', 'scipy', 'joblib', 'nbformat', 'nbclient', 'ipykernel', 'matplotlib']]))
''')

md('''
## 1. What is being predicted?

There are three different model outputs. A continuous winner estimate predicts whether **Hidden King (team A)** eventually wins from the current observed state. The earlier ICT 336 comeback model predicts whether **the team trailing at 12:00** eventually wins. The inherited ICT 324 models make fixed-cutoff winner calls at 9:00, 15:00 and 20:00. Their targets and evaluation populations differ, so their scores must not be ranked as if they were one experiment.

Manual coach roles, desired future builds and eventual match outcomes are not continuous-model predictors. The complement is `P(The Archmother wins) = 1 − P(Hidden King wins)` in this completed two-team win/loss experiment.
''')
code('''
from deadlock_live.teams import TEAM_NAMES
display(pd.DataFrame([
    {'output': 'Continuous v2', 'target': 'team_a_win', 'timing': 'observed state; nominal 5s + transitions',
     'qualification': manifest['release_status']},
    {'output': 'ICT336 comeback', 'target': 'trailing_team_won', 'timing': '12:00, with 9:00 history',
     'qualification': 'separate frozen checkpoint experiment'},
    {'output': 'ICT324 checkpoints', 'target': 'team A winner', 'timing': '9:00 / 15:00 / 20:00',
     'qualification': 'original uncalibrated checkpoint scores'},
]))
display(pd.DataFrame([
    {'stable_side': 'team_a', 'live_team': 2, 'metadata_team': 0, 'display': TEAM_NAMES['team_a']},
    {'stable_side': 'team_b', 'live_team': 3, 'metadata_team': 1, 'display': TEAM_NAMES['team_b']},
]))
''')

md('''
## 2. Where the code and evidence live

The application modules are the implementation source of truth. This notebook imports their functions rather than maintaining a second training/serving implementation. Tables below are generated from saved artifacts. The repository also preserves raw projections, normalized histories, frozen manifests, proofs, test logs and screenshots.

The complete 500-match normalized JSON is about 12.77 GB. **Run All does not read that entire corpus.** It uses the cohort index, the 55.8 MB frozen prediction receipt and one reviewed recorded fixture. Original research remains in the ICT 324 project.
''')
code('''
artifact_rows = [
    ('Collection / causal reconstruction', 'deadlock_live/v2/historical.py'),
    ('Feature schema / preprocessing / serving', 'deadlock_live/v2/model.py'),
    ('Grouped selection / calibration / frozen evaluation', 'deadlock_live/v2/training.py'),
    ('Live tracker / availability gates', 'deadlock_live/v2/live_runtime.py'),
    ('Coaching roles / team readiness', 'deadlock_live/coaching.py'),
    ('Owned-item milestones', 'deadlock_live/core_items.py'),
    ('Real cohort index', 'live-v2/cohort-500/cohort_manifest.json'),
    ('Empirical API semantic proofs', 'live-v2/audit/verified_semantics.json'),
    ('Independent numerical review', 'live-v2/audit/independent-real-model-verification.json'),
    ('Full verification report', 'validation/LIVE_V2_VERIFICATION.md'),
]
display(pd.DataFrame([{'purpose': label, 'project_relative_path': path,
                       'exists': (ROOT / path).is_file()} for label, path in artifact_rows]))
assert all((ROOT / path).is_file() for _, path in artifact_rows)

protected = read_json('live-v2/protected-hashes.json')
checks = [{'artifact': Path(path).name, 'group': 'Original research / frozen artifact',
           'matches_saved_hash': sha256(path) == expected} for path, expected in protected.items()]
checks += [{'artifact': path, 'group': 'New frozen model source',
            'matches_saved_hash': sha256(ROOT / path) == expected}
           for path, expected in manifest['code_source_hashes'].items()]
checks.append({'artifact': manifest['bundle_file'], 'group': 'Continuous model bundle',
               'matches_saved_hash': sha256(VERSION / manifest['bundle_file']) == manifest['bundle_sha256']})
assert all(row['matches_saved_hash'] for row in checks)
display(pd.DataFrame(checks))
print('All original artifacts, four frozen source files and the new bundle match their hashes.')
''')

md('''
## 3. Preserve ICT 324 and the original ICT 336 comeback experiment

The historical prediction receipt contains 600 saved calls (200 matches at each cutoff). Loading the original bundles checks their hashes and compatible scikit-learn version. The table reports saved parity evidence; a full rerun command is provided at the end.

The 12-minute comeback result below belongs to its separate 100-match held-out test. It uses soul deficit and its 9→12-minute change. A result that beats its own dummy baseline does not establish that the newer continuous model beats its stronger soul-lead baseline.
''')
code('''
from deadlock_live.research import ResearchModels
original = ResearchModels()
parity = original.manifest['verification']
assert sum(row['matches'] for row in parity) == 600
assert all(row['score_parity'] for row in parity)
display(pd.DataFrame(parity))
comeback_info = read_json('model/model_info.json')
display(pd.DataFrame([
    {'model': '12-minute comeback LR', 'unique_test_matches': comeback_info['test_matches'],
     'Brier': comeback_info['model']['brier'], 'AUROC': comeback_info['model']['roc_auc']},
    {'model': '12-minute dummy', 'unique_test_matches': comeback_info['test_matches'],
     'Brier': comeback_info['dummy']['brier'], 'AUROC': comeback_info['dummy']['roc_auc']},
]))
print('12-minute inputs:', ', '.join(comeback_info['features']))
print('12-minute target:', comeback_info['target'])
''')

md('''
## 4. What can the API actually provide?

A schema field or HTTP 200 is not proof that usable telemetry arrived. The semantic contract records empirical checks against completed histories and a separate concurrent live capture. Death/respawn uses verified hero-pawn links; a controller may point at an observer pawn while dead. Historical extraction and live SSE have different clock origins, with pause handling checked explicitly.

Connected controller `m_vecUpgrades` gives verified **current owned shop items**, rather than ability upgrades or final loadout. Direct controller `m_iGold` is unspent souls; it is not estimated by subtracting nominal item value from net worth. Numbered item positions remain unavailable. Active paused-dead timers remain unknown. Disconnects freeze controller values and gate current inference.
''')
code('''
semantics = read_json('live-v2/audit/verified_semantics.json')
display(pd.DataFrame([
    {'group': name, 'verified': item['verified'],
     'evidence': item.get('empirical_proof', {}).get('proof_summary', ''),
     'source_reference': item.get('source_reference', '')}
    for name, item in semantics['groups'].items()
]))
assert semantics['ready_for_training'] and not semantics['synthetic_fixture']
display(Markdown('Full field-level proof and original receipt references: '
                 '[verified_semantics.json](live-v2/audit/verified_semantics.json).'))
''')

md('''
## 5. Pilot, expanded cohort and selection limitations

A reviewed 20-match ranked pilot preceded expansion. Compatible caches were reused only where naturally selected. The expanded cohort contains completed Ranked/Normal/TeamWin histories, includes short matches, and does not apply the old greater-than-20-minute survival filter.

Raw histories retain the 12 players. Frames with disconnected stale mandatory economy are excluded by a label-independent rule. Acquisition failures are retained in the cohort manifest. These exclusions and replay availability can bias the observed sample. Match counts and frame counts have different meanings.
''')
code('''
cohort = read_json('live-v2/cohort-500/cohort_manifest.json')
matches = pd.DataFrame(cohort['matches'])
matches['start_utc'] = pd.to_datetime(matches['start_time_utc'], utc=True)
assert len(matches) == matches['match_id'].nunique() == 500
display(pd.DataFrame([{
    'unique_ranked_matches': len(matches), 'shorter_than_20m': int((matches['duration_s'] < 1200).sum()),
    'raw_frames': cohort['total_raw_samples'], 'retained_frames': cohort['total_samples'],
    'excluded_frames': cohort['total_excluded_samples'], 'acquisition_failures': len(cohort['failures']),
    'pilot_caches_reused_naturally': cohort['pilot_cache_reused_count'],
}]))
print('Source match starts (UTC):', matches['start_utc'].min(), 'to', matches['start_utc'].max())
print('Excluded frame reasons:', cohort['excluded_frames_by_reason'])
print('Pilot review receipt:', cohort['pilot_review_receipt_path'])
fig, ax = plt.subplots(figsize=(8, 3.3))
duration_minutes = matches['duration_s'] / 60
duration_bins = np.arange(0, duration_minutes.max() + 3, 3)
assert np.histogram(duration_minutes, bins=duration_bins)[0].sum() == len(matches)
ax.hist(duration_minutes, bins=duration_bins, color='#3c7a89', edgecolor='white')
ax.axvline(20, color='#a45134', linestyle='--', label='20 minutes (not a survival filter)')
ax.set(xlabel='Completed match duration (minutes)', ylabel='Unique matches',
       title='Duration coverage of the 500-match cohort')
ax.legend(fontsize=9)
show_figure(fig, 'cohort-duration.png')
''')

md('''
## 6. Chronological, match-grouped partitions

All frames from a match stay in one partition: **60% fitting, 10% tuning, 10% calibration, 20% final testing**. Fitting learns preprocessing and parameters; tuning chooses the candidate; calibration fits its sigmoid on a separate partition; final testing measures the frozen choice once.

Rows within a match are correlated. A random frame split could put observations from the same game into training and testing. The checks below verify unique match IDs, disjoint membership and the stored chronological order. Tied start timestamps use the frozen deterministic match-ID order.
''')
code('''
splits = protocol['split_manifest']['splits']
membership = {mid: name for name, ids in splits.items() for mid in ids}
assert sum(map(len, splits.values())) == len(membership) == 500
ordered = matches.sort_values(['start_utc', 'match_id'])['match_id'].tolist()
assert ordered == [mid for name in ['fit', 'tune', 'calibrate', 'test'] for mid in splits[name]]
matches['partition'] = matches['match_id'].map(membership)
partition_rows = []
for name, ids in splits.items():
    group = matches[matches['match_id'].isin(ids)]
    partition_rows.append({'partition': name, 'unique_matches': len(ids),
        'Hidden_King_win_rate': group['team_a_win'].mean(),
        'first_start_UTC': str(group['start_utc'].min()), 'last_start_UTC': str(group['start_utc'].max()),
        'short_games': int((group['duration_s'] < 1200).sum())})
display(pd.DataFrame(partition_rows))
assert [len(splits[name]) for name in ['fit', 'tune', 'calibrate', 'test']] == [300, 50, 50, 100]
print('All 500 match IDs are unique, disjoint across partitions and chronologically ordered.')
''')

md('''
## 7. Shared causal feature construction

The continuous model has **80 allowed inputs**: elapsed time (1), economy/KDA/ranks/growth (50), death/respawn (11), inventory/unspent souls (18). Only observations at or before the current timestamp can enter a row. Match ID, final outcome, future events, final item loadout and remaining match duration are not inputs. Manual role tags and desired item targets are also excluded.

`assemble_causal_features` is imported from the serving module. It validates the schema and derives verified per-player aggregates. Early growth may be unknown until enough prior history exists; missing values are handled by preprocessing fitted only on the fitting matches. Unknown life/inventory does not become alive, empty inventory or zero currency.
''')
code('''
from deadlock_live.v2.model import FEATURE_GROUPS, FULL_FEATURE_ORDER, assemble_causal_features, LiveV2ModelAdapter
from deadlock_live.v2.training import select_best_candidate
from deadlock_live.v2.live_runtime import LiveCausalTracker

display(pd.DataFrame([{'group': name, 'features': len(columns), 'examples': ', '.join(columns[:4])}
                      for name, columns in FEATURE_GROUPS.items()]))
assert len(FULL_FEATURE_ORDER) == sum(map(len, FEATURE_GROUPS.values())) == 80
fixture = read_json('live-v2/pilot-demo-match.json')
sample = fixture['samples'][-1]
assembled = assemble_causal_features(sample)
display(pd.DataFrame([{'group': k, **v} for k, v in assembled.group_availability.items()]))
display(pd.DataFrame([{'feature': k, 'actual_recorded_value': assembled.features[k]}
    for k in ['elapsed_seconds', 'souls_difference', 'team_a_alive_count', 'team_b_alive_count',
              'team_a_respawn_total_s', 'team_b_respawn_total_s',
              'team_a_dead_unavailable_souls', 'team_b_dead_unavailable_souls']]))
show_source(assemble_causal_features, lines=27)
''')
md('''
### Why clock and pawn buffers matter

The three live streams can arrive at different speeds. The tracker buffers clock/pawn events and commits their as-of state at the controller timestamp. It defers future events instead of letting them leak into earlier features. A saved real-stream parity audit found **59/59 shared finalized timestamps equal**, with one explained pawn-only tail after the final controller timestamp. Full sequence equality is not claimed for that tail.
''')
code('''
show_source(LiveCausalTracker.commit_pending, lines=20)
parity_evidence = read_json('live-v2/audit/live-causal-runtime-parity-diagnostics.json')
display(Markdown('Full actual-stream diagnostic receipt: '
                 '[live-causal-runtime-parity-diagnostics.json](live-v2/audit/live-causal-runtime-parity-diagnostics.json).'))
print('Tracker design:', inspect.getdoc(LiveCausalTracker).splitlines()[0])
''')

md('''
## 8. Candidate selection and separate calibration

The frozen grid compares logistic regression (`C=0.1, 1, 10`) with two histogram gradient boosting configurations (15/31 leaves, 200 iterations, learning rate 0.05, L2=1, early stopping off). Fixed seeds and all preprocessing choices are recorded in the protocol.

The selected candidate minimizes **tuning-set match-balanced Brier**, with ties favoring LR then lower complexity. A separate 50-match partition fits sigmoid calibration. The code below reruns only the cheap selection rule on saved tuning metrics; it does not train any model or read the test results to choose a model.

The displayed training-function source shows where fitting-only preprocessing, weighted classifier fitting and separate sigmoid calibration occurred. These are source excerpts from the frozen implementation, not calls that retrain the model during notebook execution.
''')
code('''
candidate_rows = [{'candidate': r['candidate_id'], 'family': r['model_family'],
    'tuning_Brier': r['tune_metrics']['match_balanced']['brier'],
    'parameters': json.dumps(r['hyperparameters'], sort_keys=True)} for r in selection['candidates']]
display(pd.DataFrame(candidate_rows).sort_values('tuning_Brier'))
selected = select_best_candidate(selection['candidates'])
assert selected['candidate_id'] == selection['selected_candidate_id'] == manifest['candidate_id']
print('Frozen selection:', selected['candidate_id'])
print('Separate sigmoid calibration:', manifest['calibrator'])
show_source(select_best_candidate, lines=24)
from deadlock_live.v2.training import _fit_single_pipeline, _fit_and_calibrate_variant
show_source(_fit_single_pipeline, lines=16)
show_source(_fit_and_calibrate_variant, lines=14)
''')

md('''
## 9. Verify the frozen final-test arithmetic

The final test was evaluated once. This section loads those **already saved probabilities**, checks their hash and recomputes metrics; it is not another training run, model selection or final-test prediction run.

For frame `i` from match `m`, the stored weight is `1 / number_of_frames_in_m`. Brier is the weighted mean of `(prediction − outcome)²`. This gives every match equal total weight. Accuracy remains an average of **frame decisions**; 67.4% does not mean 67 correct unique-match calls. All baselines and ablations below use the same saved rows.
''')
code('''
from deadlock_live.v2.training import compute_point_metrics

receipt_path = VERSION / 'final_test_receipt.json'
assert sha256(receipt_path) == manifest['final_test_receipt_sha256']
receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
predictions = pd.DataFrame(receipt['test_predictions'])
frame_counts = predictions.groupby('match_id').size()
assert len(predictions) == 91984 and len(frame_counts) == 100
assert set(frame_counts.index) == set(splits['test'])
assert np.allclose(predictions['weight_match_balanced'], 1 / predictions['match_id'].map(frame_counts), atol=1e-14)
assert np.allclose(predictions['prob_team_a_full'] + predictions['prob_team_b_full'], 1)
truth_by_match = matches.set_index('match_id')['team_a_win']
assert (predictions['y_true_team_a_win'] == predictions['match_id'].map(truth_by_match)).all()
duration_by_match = matches.set_index('match_id')['duration_s']
assert (predictions['observed_seconds'] < predictions['match_id'].map(duration_by_match)).all()

model_columns = {
    'Full calibrated': ('full_calibrated', 'prob_team_a_full'),
    'Full uncalibrated': ('full_uncalibrated', 'prob_team_a_full_uncalibrated'),
    'Class prior': ('baseline_class_prior', 'prob_team_a_class_prior'),
    'Soul-lead logistic': ('baseline_soul_lead_logistic', 'prob_team_a_soul_lead_logistic'),
    'Soul-lead sign': ('baseline_soul_lead_sign', 'prob_team_a_soul_lead_sign'),
    'Without death/respawn': ('ablation_without_death_respawn', 'prob_team_a_without_death_respawn'),
    'Without inventory/unspent': ('ablation_without_inventory', 'prob_team_a_without_inventory'),
}
metric_rows = []
for label, (key, column) in model_columns.items():
    metrics = compute_point_metrics(predictions['y_true_team_a_win'].to_numpy(),
        predictions[column].to_numpy(), predictions['weight_match_balanced'].to_numpy())
    saved = receipt['evaluations'][key]['overall']['match_balanced']
    assert all(abs(metrics[name] - saved[name]) < 1e-10 for name in metrics)
    metric_rows.append({'model': label, **metrics})
metrics_table = pd.DataFrame(metric_rows).set_index('model')
display(metrics_table.round(6))
print('All 7 metric sets independently recompute from 91,984 frozen rows / 100 unique matches.')
''')
code('''
fig, ax = plt.subplots(figsize=(8.5, 4.1))
chart = metrics_table.sort_values('brier', ascending=False)
colors = ['#a85a39' if n == 'Full calibrated' else '#3c7a89' for n in chart.index]
ax.barh(chart.index, chart['brier'], color=colors)
for y, value in enumerate(chart['brier']):
    ax.text(value + .003, y, f'{value:.4f}', va='center', fontsize=9)
ax.set(xlim=(0, .32), xlabel='Match-balanced frame Brier (lower is better)',
       title='Held-out result: full calibrated model does not beat soul-lead logistic')
show_figure(fig, 'final-test-brier.png')
''')
md('''
### Interpreting the negative result

The full calibrated model has Brier **0.2002**, compared with **0.1733** for soul-lead logistic. Calibration worsened raw Brier **0.1825**. The inventory ablation is slightly better than the full model. These results do not establish an improvement from the added telemetry.

The calibration partition's Hidden King win rate was 64%, versus 50% in test. The observed upward prediction bias is consistent with this class-mix shift; it is not proof of the sole cause. We did not retune calibration, switch to raw probabilities or choose a new winner using this final test. A broader new experiment would need a new untouched final test.
''')

md('''
## 10. Match-level uncertainty

Frames from one game are correlated. We bootstrap **100 whole test matches**, preserving each game's mean error, instead of treating 91,984 frames as independent trials. The paired delta is full-model Brier minus soul-lead Brier; positive values favor the baseline. The fixed 1,000-draw, seed-42 arithmetic below verifies the saved interval.
''')
code('''
errors = pd.DataFrame({'match_id': predictions['match_id'],
    'full': (predictions['prob_team_a_full'] - predictions['y_true_team_a_win']) ** 2,
    'baseline': (predictions['prob_team_a_soul_lead_logistic'] - predictions['y_true_team_a_win']) ** 2})
per_match = errors.groupby('match_id')[['full', 'baseline']].mean().sort_index()
delta = (per_match['full'] - per_match['baseline']).to_numpy()
draws = np.random.default_rng(42).integers(0, len(delta), size=(1000, len(delta)))
bootstrap_delta = delta[draws].mean(axis=1)
ci = np.percentile(bootstrap_delta, [2.5, 97.5])
saved_ci = receipt['evaluations']['full_calibrated']['overall']['uncertainty']['paired_brier_delta_vs_ref']['match_balanced']
assert np.allclose(ci, [saved_ci['ci95_low'], saved_ci['ci95_high']], atol=1e-7)
display(pd.DataFrame([{'paired_Brier_delta': delta.mean(), '95%_low': ci[0], '95%_high': ci[1],
                        'resampling_unit': 'whole match', 'unique_matches': len(delta)}]))
fig, ax = plt.subplots(figsize=(8, 3))
ax.hist(bootstrap_delta, bins=30, color='#3c7a89', edgecolor='white')
ax.axvline(0, color='black', linestyle='--', label='Equal Brier')
ax.axvspan(*ci, color='#d9b66f', alpha=.25, label='Paired 95% percentile interval')
ax.set(xlabel='Full minus soul-lead Brier (positive favors baseline)', ylabel='Bootstrap draws',
       title='Paired match bootstrap of the frozen predictions')
ax.legend(fontsize=9)
show_figure(fig, 'paired-match-bootstrap.png')
''')

md('''
## 11. Time coverage and calibration

Continuous prediction must be checked across match time. Later observations are easier partly because the game has progressed; reporting only late performance would hide the weak early result. Time bands overlap in match membership, so their match counts must not be added. Only one test game was shorter than 20 minutes.

The reliability plot uses the saved, match-weighted 10-bin calibration summary. Points below the diagonal mean the model predicted a higher Hidden King win rate than was observed. Repeated frames still come from correlated matches; this curve does not supply independent confidence intervals.
''')
code('''
bands = ['0-9', '9-15', '15-20', '20-30', '30+']
time_rows = []
for band in bands:
    full = receipt['evaluations']['full_calibrated']['time_bands'][band]
    base = receipt['evaluations']['baseline_soul_lead_logistic']['time_bands'][band]
    time_rows.append({'minutes': band, 'unique_matches': full['unique_match_count'],
        'frames': full['row_count'], 'full_Brier': full['match_balanced']['brier'],
        'soul_lead_Brier': base['match_balanced']['brier']})
time_table = pd.DataFrame(time_rows)
display(time_table)
display(pd.DataFrame(receipt['test_coverage']['per_group']).T)
fig, axes = plt.subplots(1, 2, figsize=(10, 3.5))
x = np.arange(len(bands))
axes[0].plot(x, time_table['full_Brier'], 'o-', color='#a85a39', label='Full calibrated')
axes[0].plot(x, time_table['soul_lead_Brier'], 's-', color='#3c7a89', label='Soul-lead logistic')
axes[0].set(xticks=x, xticklabels=bands, xlabel='Observed match minutes', ylabel='Brier (lower is better)',
            ylim=(0, .35), title='Frozen test performance by time')
axes[0].legend(fontsize=8)
axes[1].bar(bands, time_table['unique_matches'], color='#3c7a89')
axes[1].set(ylim=(0, 110), xlabel='Observed match minutes', ylabel='Unique test matches',
            title='Available match coverage (not additive)')
fig.tight_layout()
show_figure(fig, 'time-bands-and-coverage.png')

bins = pd.DataFrame(receipt['evaluations']['full_calibrated']['calibration_10_bins']['bins'])
bins = bins[bins['row_count'] > 0]
fig, ax = plt.subplots(figsize=(5.3, 4))
ax.plot([0, 1], [0, 1], '--', color='gray', label='Ideal reference')
ax.plot(bins['mean_predicted_match_balanced'], bins['empirical_win_rate_match_balanced'], 'o-',
        color='#a85a39', label='Full calibrated, frozen test')
ax.set(xlim=(0, 1), ylim=(0, 1), xlabel='Mean predicted Hidden King probability',
       ylabel='Observed Hidden King win fraction', title='Reliability on the frozen test frames')
ax.legend(fontsize=8)
show_figure(fig, 'test-reliability.png')
''')

md('''
## 12. Load the actual frozen model and predict a recorded state

This example uses actual completed match **139652900**, whose reviewed observations were copied unchanged into the fixture without including the winner label. It is **recorded inference**, not a current broadcast or new accuracy test. The model loader verifies bundle and manifest integrity. The runtime has an explicit local experimental opt-in; production approval remains false.

The example keeps all 80 features and uses the model's sigmoid calibration. It never applies a manual penalty for a dead hero or missing item. Changing coach focus changes which complementary probability is displayed; it does not change the underlying team probabilities.
''')
code('''
adapter = LiveV2ModelAdapter.load(VERSION / manifest['bundle_file'])
assert manifest['production_approved'] is False
prediction = adapter.predict(sample, coached_team='team_b').to_dict()
assert prediction['available'] and sample['observed_seconds'] > 1200
assert abs(prediction['prob_team_a'] + prediction['prob_team_b'] - 1) < 1e-12
saved_recorded = read_json('live-v2/audit/recorded-model-validation.json')
assert abs(prediction['prob_team_a'] - saved_recorded['prob_team_a']) < 1e-12
display(pd.DataFrame([{
    'recorded_match': fixture['match_id'], 'observed_minutes': sample['observed_seconds'] / 60,
    'Hidden_King_probability': prediction['prob_team_a'],
    'The_Archmother_probability': prediction['prob_team_b'],
    'coached_team': prediction['coached_team_name'],
    'coached_probability': prediction['prob_coached_team'],
    'model': prediction['model_version'], 'release': prediction['release_status'],
}]))
show_source(LiveV2ModelAdapter.predict_proba_matrix, lines=15)

# A thin display sample, not the runtime sampling policy. Keep blocked states as gaps.
demo_rows = []
for state in fixture['samples'][::8] + [sample]:
    result = adapter.predict(state).to_dict()
    demo_rows.append({'minutes': state['observed_seconds'] / 60,
        'probability': result['prob_team_a'] if result['available'] else np.nan,
        'available': result['available'], 'coverage': result['coverage_status']})
demo = pd.DataFrame(demo_rows).drop_duplicates('minutes').sort_values('minutes')
fig, ax = plt.subplots(figsize=(9, 3.3))
ax.plot(demo['minutes'], demo['probability'], color='#b47b21', label='Hidden King')
ax.plot(demo['minutes'], 1 - demo['probability'], color='#3c7a89', label='The Archmother')
ax.axvline(20, color='gray', linestyle='--', linewidth=1)
ax.set(ylim=(0, 1), xlabel='Observed match time (minutes)', ylabel='Experimental win estimate',
       title='Recorded completed match: fresh model inference through 39:20')
ax.legend(fontsize=9)
show_figure(fig, 'recorded-model-estimates.png')
''')

md('''
## 13. Missing or stale data suppresses prediction

These are deliberately modified **diagnostic scenarios**, not extra real matches. They show the serving behavior when data is stale or the death/respawn group is unknown. Unknown telemetry cannot turn into an invented 50% or a rolling-15-minute substitute. The actual live-stop receipt is inspected separately below.
''')
code('''
stale_result = adapter.predict(sample, is_stale=True).to_dict()
unknown = copy.deepcopy(sample)
for player in unknown['players']:
    player['alive'] = None
    player['respawn_remaining_s'] = None
    player['life'] = {'availability': 'unavailable', 'alive': None, 'respawn_remaining_s': None}
for column in FEATURE_GROUPS['death_respawn']:
    unknown['features'][column] = None
unknown['feature_coverage']['alive_verified_count'] = 0
unknown_result = adapter.predict(unknown).to_dict()
assert not stale_result['available'] and stale_result['prob_team_a'] is None
assert not unknown_result['available'] and unknown_result['prob_team_a'] is None
display(pd.DataFrame([
    {'scenario': 'Actual recorded state', 'available': prediction['available'],
     'coverage': prediction['coverage_status'], 'prob_team_a': prediction['prob_team_a']},
    {'scenario': 'Diagnostic: stale state', 'available': stale_result['available'],
     'coverage': stale_result['coverage_status'], 'prob_team_a': stale_result['prob_team_a']},
    {'scenario': 'Diagnostic: unknown life', 'available': unknown_result['available'],
     'coverage': unknown_result['coverage_status'], 'prob_team_a': unknown_result['prob_team_a']},
]))
''')

md('''
## 14. Team readiness, roles and owned items

Alive counts, total remaining respawn and net-worth souls held by dead heroes come from verified player states. Souls on dead heroes are not lost currency. Unknown life or a missing paused-dead timer leaves the corresponding total unavailable.

All 14 manual roles start unassigned and are nonexclusive. They select coaching assignments, not ML inputs. Core-item milestones check exact current ownership. Having enough unspent souls is not the same as owning an item; a blank deadline means incomplete, not late. Positions, objectives and cooldowns still require in-game coach confirmation.
''')
code('''
from deadlock_live.coaching import build_team_readiness, ROLE_TAGS, ROLE_LABELS
from deadlock_live.core_items import ItemCatalog, evaluate_player_core_items

readiness = build_team_readiness(sample['players'], coached_side='team_b', is_playback=True)
display(pd.DataFrame([{'team': r['team'], 'alive': r['alive_count'], 'dead': r['dead_count'],
    'total_respawn_seconds': r['dead_respawn_total_s'], 'souls_held_by_dead_heroes': r['dead_souls_total'],
    'context': r['freshness_label']} for r in readiness['teams'].values()]))
assert len(ROLE_TAGS) == 14
display(pd.DataFrame([{'role_id': tag, 'label': ROLE_LABELS[tag], 'used_as_ML_input': False}
                      for tag in ROLE_TAGS]))

catalog_service = ItemCatalog()
catalog = {row['id']: row for row in catalog_service.payload()['items']}
roster = pd.DataFrame([{'slot': p['slot'], 'team': TEAM_NAMES[p['side']], 'alive': p['alive'],
    'respawn_s': p['respawn_remaining_s'], 'owned_count': p['inventory']['owned_item_count'],
    'nominal_item_value': p['inventory']['owned_item_value'], 'unspent_souls': p['unspent_souls'],
    'numbered_slots_available': p['inventory']['slot_positions_available']} for p in sample['players']])
display(roster)
player = sample['players'][0]
display(pd.DataFrame([{'owned_item_id': item_id, 'name': catalog.get(item_id, {}).get('name', 'Unknown catalog ID'),
    'nominal_cost': catalog.get(item_id, {}).get('cost')} for item_id in player['inventory']['owned_item_ids']]))
''')
code('''
owned_id = player['inventory']['owned_item_ids'][0]
unowned_id = next(item_id for item_id in catalog if item_id not in player['inventory']['owned_item_ids'])
milestone = evaluate_player_core_items(player, [
    {'item_id': owned_id, 'deadline_s': None},
    {'item_id': unowned_id, 'deadline_s': None},
], sample['observed_seconds'], catalog=catalog)
display(pd.DataFrame(milestone['items']))
assert milestone['items'][0]['status'] == 'complete'
assert milestone['items'][1]['status'] == 'incomplete'
print('Both targets have blank deadlines. The absent target stays incomplete, never late.')
show_source(evaluate_player_core_items, lines=16)
''')

md('''
## 15. Saved evidence from an actual current broadcast

During validation on **19 November 2026 Bangkok**, Ranked/Normal match **139861791** was active. The real resolver/schema/query/parser/runner/model path produced changing estimates with all 12 life/inventory/currency/pawn links verified. The validation transport alone was bounded to 240 seconds / 400 MB per response, with consumed bytes charged to the durable ledger.

**This notebook reads the saved receipt and capture. The match is not being connected now and may have ended.** A screenshot or saved stream proves functional behavior at its capture time, not future accuracy. This evidence is separate from the recorded fixture and the 100-match final test.
''')
code('''
live_receipt = read_json('live-v2/audit/actual-live-model-validation.json')
captured = read_json('live-v2/audit/actual-live-model-final-state.json')
live = captured['state']
assert sha256(ROOT / 'live-v2/audit/actual-live-model-final-state.json') == live_receipt['source_state_sha256']
assert live_receipt['current_live_evidence'] and not live_receipt['recorded']
assert live['mode'] == 'live' and live['match_id'] == 139861791
coverage = live['v2_source_quality']['coverage']
assert all(coverage[k] == 12 for k in ['pawn_linked_count', 'alive_verified_count',
                                      'inventory_verified_count', 'unspent_souls_verified_count'])
history = pd.DataFrame(live['v2_score_history'])
assert len(history) == 87 and np.allclose(history['prob_team_a'] + history['prob_team_b'], 1)
display(pd.DataFrame([{'match': live['match_id'], 'capture_UTC': captured['captured_at_utc'],
    'saved_live_predictions': len(history), 'first_observed_minute': history['seconds'].min() / 60,
    'last_observed_minute': history['seconds'].max() / 60,
    'verified_life_players': coverage['alive_verified_count'],
    'verified_inventory_players': coverage['inventory_verified_count'],
    'verified_unspent_players': coverage['unspent_souls_verified_count']}]))
fig, ax = plt.subplots(figsize=(9, 3))
ax.plot(history['seconds'] / 60, history['prob_team_a'], color='#b47b21', label='Hidden King')
ax.plot(history['seconds'] / 60, history['prob_team_b'], color='#3c7a89', label='The Archmother')
ax.set(ylim=(0, 1), xlabel='Observed broadcast time (minutes)', ylabel='Experimental win estimate',
       title='Saved actual-live verification capture — no connection made by this notebook')
ax.legend(fontsize=9)
show_figure(fig, 'saved-current-live-capture.png')
display(Image(filename=str(ROOT / 'validation/v2-actual-live-desktop.jpg'), width=1000))
''')

md('''
### Actual stream-stop behavior and mobile inspection

At the deliberate stream limit, the application suppressed current prediction and active coaching, retaining historical labels on inventory. The checks below read that saved event; they do not stop a user's current session. The mobile screenshot is a **recorded demonstration**, not mobile proof of a current live connection.
''')
code('''
stopped = read_json('live-v2/audit/actual-live-stale-validation.json')['state']
assert not stopped['live_prediction']['available']
assert stopped['coaching']['actionable_suppressed']
assert all(p['inventory']['historical_only'] for p in stopped['coaching']['roster_roles'])
display(pd.DataFrame([{'source': 'Saved deliberate stream-stop event',
    'prediction_available': stopped['live_prediction']['available'],
    'prediction_status': stopped['live_prediction']['status'],
    'coaching_suppressed': stopped['coaching']['actionable_suppressed'],
    'inventory': 'last observed / historical'}]))
display(Markdown('**Recorded mobile layout evidence (390 × 844):**'))
display(Image(filename=str(ROOT / 'validation/v2-recorded-final-mobile.jpg'), width=330))
display(Markdown('**Recorded team-readiness layout evidence:**'))
display(Image(filename=str(ROOT / 'validation/v2-team-readiness-mobile.jpg'), width=330))
''')

md('''
## 16. Download budget, frozen reproduction and regression evidence

The 20 GB cap concerns additional training/API payload downloads. Failed/retried/aborted consumed bodies are charged; cached payloads cost zero. Accounting is conservative decoded HTTP payload, not packet-level TCP/prefetch measurement. Generated JSON disk size is different from compressed projected input size. Installing notebook tools is a separate software-environment action, not new match data.

The displayed download figure is the saved implementation-completion snapshot, explicitly dated, rather than a claim that later use has downloaded nothing. The full new model was deterministically reproduced previously with zero prediction/parameter difference. Run All checks that receipt; it does not repeat the expensive refit. The 195-test regression result is saved implementation evidence, not 195 live gameplay tests.
''')
code('''
integrity = read_json('live-v2/audit/final-integrity-validation.json')
reproduction = read_json('live-v2/models/live-v2-20261119-ranked500/reproduction_receipt.json')
completion = read_json('live-v2/audit/completion-audit.json')
assert reproduction['deterministic_parity_passed'] and reproduction['max_abs_prediction_diff'] == 0
display(pd.DataFrame([{'snapshot_UTC': integrity['verified_at_utc'],
    'charged_payload_bytes': integrity['downloaded_bytes'], 'cap_bytes': integrity['hard_cap_bytes'],
    'reserved_bytes_at_verification': integrity['active_reserved_bytes'],
    'generated_match_JSON_bytes': 12770617826,
    'regression_tests_in_saved_receipt': completion['final_tests'],
    'new_model_reproduction_max_diff': reproduction['max_abs_prediction_diff']}]))
display(pd.DataFrame([{'probability_column': k, 'max_reproduction_difference': v}
                      for k, v in reproduction['max_abs_diff_by_key'].items()]))
print('Final test was originally evaluated at:', manifest['final_test_evaluated_at_utc'])
print('Deterministic reproduction receipt:', reproduction['reproduced_at_utc'])
''')

md('''
## 17. What this evidence supports, and what it does not

**Verified:** the causal pipeline, original research preservation, versioned 500-match experiment, 80-feature frozen model, honest availability gates, recorded inference, a separate actual-live model-output capture, 14 manual roles, owned-item milestones and desktop/mobile behavior.

**Limitations:** one narrow source window on one day; unknown historical client versions; only one short final-test game; 93 acquisition failures; stale-core exclusions; correlated frames; delayed spectator telemetry; unordered item ownership; unavailable active paused-dead timers. Item prices are nominal catalog values, not direct combat strength. Positions/objectives/cooldowns remain coach-confirmed. Role/build intentions are not learned labels.

**Negative finding:** this model has not demonstrated better prediction than the soul-lead logistic baseline. The calibration class mix and inventory ablation warrant investigation using a broader new experiment. No causal win-rate increase from buying an item is established. The current bundle remains experimental and is not production-approved.

**Submission scope:** this notebook consolidates the implemented code and evidence. Deployment, assignment-specific cross-validation/model-count rules, the report, presentation and any future acceptance criteria require their own review; the notebook does not silently replace this temporal protocol with a random frame split.
''')

md('''
## 18. Reproduce the checks and locate the originals

The following are **manual commands**, deliberately kept out of Run All. Use the project `.venv` and preserve the frozen version. Do not run `finalize` again on the evaluated bundle.

```powershell
# Run from the dashboard project root
.\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
.\\.venv\\Scripts\\python.exe -m deadlock_live verify-models
.\\.venv\\Scripts\\python.exe scripts\\verify_research.py
.\\.venv\\Scripts\\python.exe -m scripts.verify_actual_live_receipt

# Optional expensive deterministic refit/reproduction, not another final-test selection:
.\\.venv\\Scripts\\python.exe -m deadlock_live.v2.training reproduce --dataset-dir live-v2\\cohort-500\\matches --semantics-manifest live-v2\\audit\\verified_semantics.json --version-dir live-v2\\models\\live-v2-20261119-ranked500

# Rebuild and execute only this notebook and HTML evidence copy:
.\\.venv\\Scripts\\python.exe scripts\\build_evidence_notebook.py
.\\.venv\\Scripts\\python.exe scripts\\execute_evidence_notebook.py
```

- [Application README](README.md) and [integration wiki](wiki/live-coaching-integration.md)
- [Verification report](validation/LIVE_V2_VERIFICATION.md) and [final UI receipt](validation/V2_FINAL_UI_RECEIPT.md)
- [Frozen continuous-model card](live-v2/models/live-v2-20261119-ranked500/MODEL_CARD.md)
- [Independent numerical receipt](live-v2/audit/independent-real-model-verification.json) and [methodology review](live-v2/FINAL_MODEL_REVIEW.md)
- [Approved live-v2 plan](LIVE_V2_PLAN.md)
- Original ICT 324 notebook: `D:\\SCHOOL DOCs\\ICT 324\\Deadlock Project\\Deadlock Data Mining Evidence.ipynb` (unchanged)

**AI-use disclosure:** Agy implemented much of the earlier application, while Codex independently verified it. At the user's request, this notebook and its execution/verification tooling were authored and checked by Codex. The figures, tables and assertions above were generated from the local artifacts, not invented as demonstration results.
''')

md('''
## 19. Additional exploratory test: include 20 minutes

At the user's request, a separate **development-only** experiment compared 9/12/15/20 minutes using cached full histories. The old comeback source export stopped at 15 minutes, so this uses the newer live-v2 development cohort. Its scores must not be mixed with the older 12-minute selection scores or the continuous winner-model final test.

The protocol was committed before scoring. Of 400 development histories, 365 had the required fresh frames and continued beyond 20 minutes; six short games and 29 missing/stale-frame histories were excluded jointly. Five purged expanding folds supplied predictions for the same 183 validation matches at all four checkpoints. Reserved final-test histories were excluded. The model inputs are deficit and its change per minute, with a fixed **180-second lookback at every cutoff**, including an observed **17-minute frame** for the 20-minute estimate.

Fixed C=1 logistic regression and fit-only scaling were compared with a class-prior dummy. This experiment favors 20 minutes, including its own-dummy skill and AUROC, but it is exploratory, one narrow-day population, and conditional on games lasting past 20 minutes. The currently trailing side changed in 49/183 validation games, so checkpoint targets differ. Waiting until 20 minutes also gives the coach less time to intervene. No released model, calibration or final-test result was changed.

The code below reads the already saved probabilities; it does not refit models. [Full method and limitations](experiments/comeback-20m/README.md) · [Analysis code](analysis/compare_comeback_20m.py) · [Item and respawn explanation](wiki/items-respawn-and-timing.md).
''')
code('''
timing_root = ROOT / 'experiments/comeback-20m'
timing_results = read_json('experiments/comeback-20m/results.json')
timing_protocol = read_json('experiments/comeback-20m/protocol.json')
timing_extraction = read_json('experiments/comeback-20m/extraction-receipt.json')
assert sha256(timing_root / 'protocol.json') == timing_extraction['protocol_sha256']
assert sha256(timing_root / 'matched-checkpoints.csv') == timing_extraction['csv_sha256']
timing_predictions = pd.read_csv(timing_root / 'validation-predictions.csv')
timing_scores = pd.read_csv(timing_root / 'validation-scores.csv')
assert not set(timing_predictions['match_id']).intersection(timing_protocol['excluded_final_test_match_ids'])
for result in timing_scores.to_dict('records'):
    group = timing_predictions[(timing_predictions['checkpoint_seconds'] == result['checkpoint_seconds']) &
                               (timing_predictions['model'] == result['model'])]
    recalculated = np.mean((group['probability'] - group['y_true']) ** 2)
    assert abs(recalculated - result['brier']) < 1e-12
timing_display = timing_scores[timing_scores['model'] == 'logistic_deficit_and_trend'].copy()
timing_display['checkpoint_minutes'] = timing_display['checkpoint_seconds'] / 60
display(timing_display[['checkpoint_minutes', 'validation_matches', 'comebacks', 'comeback_rate',
                       'brier', 'auroc', 'brier_skill_vs_dummy']].round(6))
print('Paired20minus12Brier:', timing_results['paired20minus12_brier'])
print('Paired game-bootstrap95% interval:', timing_results['paired_game_bootstrap95ci'])
baseline_timing = timing_scores[timing_scores['model'] == 'dummy_prior']
fig, axes = plt.subplots(1, 2, figsize=(10, 3.6))
axes[0].plot(timing_display['checkpoint_minutes'], timing_display['brier'], 'o-', label='Deficit + trend LR', color='#3c7a89')
axes[0].plot(baseline_timing['checkpoint_seconds'] / 60, baseline_timing['brier'], 's--', label='Own class-prior dummy', color='gray')
axes[0].set(xlabel='Checkpoint (minutes)', ylabel='Validation Brier (lower is better)', ylim=(0, .30),
            xticks=[9,12,15,20], title='New exploratory development comparison')
axes[0].legend(fontsize=8)
axes[1].bar(timing_display['checkpoint_minutes'].astype(int).astype(str),
            timing_display['brier_skill_vs_dummy'] * 100, color='#3c7a89')
axes[1].axhline(0, color='black', linewidth=.8)
axes[1].set(xlabel='Checkpoint (minutes)', ylabel='Brier improvement over own dummy (%)',
            title='Skill accounts for differing base rates')
fig.tight_layout()
show_figure(fig, 'exploratory-comeback-20m.png')
''')

md('''
## 20. Independent review of Agy's late-death and objective experiment (LDO-v1)

**Question:** do observed death/respawn and defensive-objective state improve prediction, particularly after 30 minutes? Agy implemented the isolated experiment; **Codex independently recounted the saved predictions and all 202 final telemetry histories**. This section reads those artifacts; Run All does not train or generate new final predictions.

**Assessment: exploratory evidence with caveats; the original GOAL's full protocol-completion claim needs revision.** The favorable late-game scores are not established improvements: paired 95% match-bootstrap intervals include zero. Step 4 HGB can already learn interactions; Step 5 tests the extra value of explicit product columns, not whether gameplay interactions exist.

The active live-v2 model remains unchanged. LDO-v1 is **offline-only** because full live objective initialization, shrine coverage and reconnect parity were not demonstrated. The new experiment does not establish additional item-specific effectiveness.

[Independent review](experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md) · [Recount code](analysis/review_ldo_v1.py) · [Agy model card](experiments/late-game-death-objectives/ldo-v1/MODEL_CARD.md). The original artifacts are preserved alongside the review, rather than silently rewritten.
''')
code('''
ldo_relative = 'experiments/late-game-death-objectives/ldo-v1'
ldo_root = ROOT / ldo_relative
ldo_review = read_json(ldo_relative + '/codex-review/audit.json')
ldo_results = read_json(ldo_relative + '/RESULTS_SUMMARY.json')
ldo_protocol = read_json(ldo_relative + '/protocol.json')
ldo_frozen_hashes = {k.replace(chr(92), '/'): v for k,v in
                     ldo_review['source_and_frozen_artifact_hashes'].items()}
for filename in ['protocol.json', 'RESULTS_SUMMARY.json', 'final_test_predictions.csv.gz']:
    relative = ldo_relative + '/' + filename
    assert sha256(ROOT / relative) == ldo_frozen_hashes[relative]
assert ldo_protocol['protocol_hash'] == ldo_results['protocol_hash'] == ldo_review['protocol_hash_verified']
assert ldo_review['final_frames_recounted'] == 190332
assert ldo_review['final_prior_overlap'] == 0
print('Recounted:', ldo_review['cohort_unique_matches'], 'unique games;',
      ldo_review['final_matches_telemetry_recounted'], 'final games;',
      ldo_review['final_frames_recounted'], 'final frames')
print('Prior IDs independently inventoried:', ldo_review['prior_ids_recounted_from_owning_sources'])
display(pd.DataFrame([{'partition': k, 'matches': v} for k,v in ldo_review['split_counts'].items()]))
display(pd.DataFrame(ldo_review['partition_end_lower_bound_overlaps'])[
    ['left', 'right', 'overlapping_end_lower_bound_matches']])
print('Final metadata acquired BEFORE protocol freeze:',
      ldo_review['final_metadata_acquired_before_protocol_freeze'], '/202')
print('These are protocol gaps; disjoint IDs and a saved protocol hash do not establish outcome blinding.')
''')
md('''
### 20.1 Recounted prediction error and paired uncertainty

The unit is a **game**: average squared probability error within each game, then average across games. A qualifying game's weight is recalculated within each time band. The six-decimal CSV probabilities reproduce overall Brier within 0.000001; its rounded weight column is not used. **Brier is probability error, not percentage accuracy.**

The final cohort contains 202 games whose starts fall within 52 minutes on 19 November 2026 UTC. Development spans nine start-date calendar days, but future-day/patch generalization is not demonstrated. All final outcomes are now examined; this cohort must not become a new tuning set followed by another claim of untouched testing.
''')
code('''
ldo_columns = {'soul_lead_logistic': 'p_soul_lead', 'step1_base': 'p_step1',
               'step2_death': 'p_step2', 'step3_objectives': 'p_step3',
               'step4_additive': 'p_step4', 'step5_interactions': 'p_step5_cal',
               'v2_full_80': 'p_v2_80_cal'}
ldo_predictions = pd.read_csv(ldo_root / 'final_test_predictions.csv.gz')
assert ldo_predictions.match_id.nunique() == 202
ldo_score_rows = []
for band, cutoff in [('overall',0), ('30+',1800), ('40+',2400)]:
    group = ldo_predictions[ldo_predictions.observed_seconds >= cutoff]
    for name, column in ldo_columns.items():
        losses = pd.DataFrame({'match_id': group.match_id,
                               'squared_error': (group[column] - group.team_a_win)**2})
        score = losses.groupby('match_id').squared_error.mean().mean()
        expected = ldo_review['metrics'][band]['models'][name]['brier']
        assert abs(score - expected) < 1e-12
        ldo_score_rows.append({'model': name, 'band': band, 'brier': score})
display(pd.DataFrame(ldo_score_rows).pivot(index='model',columns='band',values='brier')[
    ['overall','30+','40+']].round(6))
ldo_overall = pd.DataFrame(ldo_score_rows).query("band == 'overall'")
fig, ax = plt.subplots(figsize=(9,3.8))
ldo_labels = ['Soul lead','1. Base','2. +Death','3. +Objectives',
              '4. Death + obj.','5. +Products','v2 80 features']
bars = ax.bar(ldo_labels,ldo_overall.brier,color='#3c7a89')
for bar, score in zip(bars,ldo_overall.brier):
    ax.text(bar.get_x()+bar.get_width()/2,score+.003,f'{score:.5f}',ha='center',fontsize=8)
ax.set(ylabel='Match-balanced Brier (lower is better)',ylim=(0,.23),
       title='LDO-v1 saved final scores: overall soul-lead baseline not beaten')
ax.tick_params(axis='x',labelsize=8)
fig.tight_layout()
show_figure(fig,'ldo-v1-overall-brier.png')
print('The overall Brier of step4 (0.19222) does not beat soul lead (0.19157).')
''')
code('''
comparisons = [('step4_additive_minus_soul_lead_logistic', 'Death + objectives minus soul lead'),
               ('step5_interactions_minus_step4_additive', 'Explicit products minus death + objectives')]
fig, axes = plt.subplots(1,2,figsize=(11,3.8))
paired_rows = []
for ax, (key, title) in zip(axes,comparisons):
    for y_pos, band in enumerate(['overall','30+','40+']):
        interval = ldo_review['paired_match_bootstrap'][band][key]
        point, low, high = [interval[k] for k in ['delta','ci95_low','ci95_high']]
        ax.errorbar(point,y_pos,xerr=[[point-low],[high-point]],fmt='o',capsize=4,color='#3c7a89')
        paired_rows.append({'comparison': title, 'band': band, **interval})
    ax.axvline(0,color='black',linestyle='--',linewidth=1)
    ax.set(yticks=[0,1,2],yticklabels=['All times (202 games)','30+ (166 games)','40+ (61 games)'],
           xlabel='Paired Brier difference (negative favors first model)',title=title)
    ax.invert_yaxis()
fig.suptitle('LDO-v1: paired 95% match-bootstrap intervals include zero',fontsize=12)
fig.tight_layout()
show_figure(fig,'ldo-v1-paired-uncertainty.png')
display(pd.DataFrame(paired_rows)[['comparison','band','delta','ci95_low','ci95_high']].round(6))
print('1,000 whole-match resamples, seed 42; no inference from independent frames.')
''')
md('''
### 20.2 What does the combined state mean?

At 30+ minutes, a long respawn (remaining >=45s, 60s sensitivity) and weaker defenses coincide with lower eventual win rates. This is **descriptive, not a fixed probability penalty or causal effect**: the groups also differ greatly in economy and enemy availability. A game can visit several states; unique-game counts across states overlap. Frame-weighted average soul differences and match-balanced win rates are explicitly distinguished below.

The independent reconstruction uses only objective destruction times at or before the observation and verified life state. 30 late frames have unknown life state and are excluded from these descriptive groups. Comparing otherwise similar economy/time/enemy-alive states remains future work.
''')
code('''
ldo_states = pd.read_csv(ldo_root / 'codex-review/recounted-state-strata.csv')
ldo_team_a = ldo_states[(ldo_states.side=='team_a') & (ldo_states.cutoff==45)]
display(ldo_team_a[['state','frames','unique_matches','win_rate_match_balanced',
                    'mean_souls_frame_weighted','mean_souls_match_balanced',
                    'mean_opponent_alive_frame_weighted']].round(4))
display(Image(filename=str(ldo_root / 'plots/combined_states_30p.png')))
print('Mirrored Team B both-state win rate:',
      ldo_states[(ldo_states.side=='team_b') & (ldo_states.cutoff==45) &
                 (ldo_states.state=='both')].win_rate_match_balanced.iloc[0])
print('Mirroring uses the SAME games; it is not independent replication.')
from analysis.review_ldo_v1 import independent_objectives
show_source(independent_objectives,lines=25)
''')
md('''
### 20.3 Limits and the next valid experiment

- Main ladder splits are start-ordered, but 98 fit games and 81 tune games overlap the next partition's first start, even before adding pauses. The separate checkpoint timing function has purged expanding folds; the main ladder does not. Final metadata was acquired before protocol freeze. These limits must accompany its results.
- The reported 20m development comparison has Brier 0.1776 versus own-dummy 0.1960 (9.39% **relative Brier skill**, not accuracy gain). Per-game predictions/fold IDs were not exported, so Codex has not independently recounted those 377 validation metrics. Checkpoint targets change in 110/377 games between 12m and 20m, and the coach loses eight minutes of intervention time.
- Five NPC tables were queried in the live probe, but saved counts demonstrate only barrack/t2/t3 rows. Full shrine coverage and objective bootstrap/reconnect parity remain unverified. Offline results must not be presented as live-model validation.
- Synthetic sensitivity percentages use selected overrides of a median feature vector; dependent features were not all rebuilt. They are not measured gameplay effects or validated feasible counterfactuals.

Preserve this experiment and its final outcomes. A successor needs outcome-purged development partitions/folds, frozen source/data/calibration rules, full-precision prediction and fold exports, comparable-context analysis, and fresh final games spanning multiple later days. It may legitimately find no improvement. No new model is activated by this notebook.
''')

md('''
## 21. Repository organization, shared models and browser-data feasibility

**Codex owns this implementation and its separately coded verification.** This is not a claim that another agent or an independent human reviewed it. The larger-data training GOAL is still active; the evidence below concerns repository/runtime preservation and import feasibility.

| Project | Canonical checkout | GitHub / ownership |
|---|---|---|
| ICT324 | `D:/SCHOOL DOCs/ICT 324/Deadlock Project` | Existing `SaltyLem0n/deadlock-early-game` history; accepted research and static website |
| ICT336 | `D:/SCHOOL DOCs/ICT 336/Final Projects/Deadlock Coaching Dashboard` | Private `SaltyLem0n/deadlock-coaching-dashboard`; local application and new experiments |

Shared local root: **`D:/SCHOOL DOCs/Deadlock Shared`**. Code, small evidence and manifests go in Git; raw histories, Parquet parts, caches and model binaries remain local. The original ICT324 website URLs and source bytes are preserved. ICT336 remains local; creating a private repository does not deploy the app.

[Migration map](REPOSITORY_MIGRATION.md) · [Shared configuration and backups](SHARED_ARTIFACTS.md) · [Active Codex status](CODEX_EXECUTION_STATUS.md).
''')
code('''
from deadlock_live.shared import shared_root, verify_export, BrowserBudget
shared_checkpoint_path, shared_checkpoint_manifest = verify_export('ict324-frozen-9-15-20-v1')
shared_comeback_path, _ = verify_export('ict336-comeback-12m-v1')
migration_receipt = read_json('validation/shared-migration-verification.json')
runtime_receipt = read_json('validation/migration-recorded-runtime.json')
assert migration_receipt['exact_predictions'] == 600
assert all(r['max_absolute_probability_difference'] == 0 for r in migration_receipt['checkpoint_recount'])
assert migration_receipt['protected_files_unchanged'] == 22
assert runtime_receipt['mode'] == 'recorded' and runtime_receipt['available_prediction']
assert runtime_receipt['actual_live_evidence'] is False
display(pd.DataFrame(migration_receipt['checkpoint_recount']))
print('Shared models:', shared_checkpoint_path, shared_comeback_path, sep='\\n')
print('Static website files byte-identical:', migration_receipt['static_website_files_byte_identical'])
print('Saved post-migration recorded demo:', runtime_receipt['observed_seconds'],
      'seconds;', runtime_receipt['players'], 'players;', runtime_receipt['score_history_entries'], 'history entries')
print('No new model was trained or activated for these preservation checks.')
''')
md('''
### 21.1 Actual browser parts and supported timing

The first small part contains 2024 Unranked/CoopBot games, so it contributes zero games to the Ranked target. The newer pilot has only three complete Ranked/Normal games. The first larger development file contains 3,053 complete Ranked/Normal games; its initial feasibility dataset samples 1,000. The active four-file development dataset uses 2,000 games per UTC start date: 8,000 total across four dates spanning nearly 22 days.

Actual cadence varies by source: the checked part 116 games contain **180- and 300-second intervals**. Nineteen of twenty checked games have a 20-minute observation, but none has the 17-minute observation needed for an exact three-minute lookback. Timing availability must be checked rather than assumed. The revised death group uses **cumulative death-count changes between actual shared snapshots**, retaining the interval. Incomplete death-event histories and completed death durations are excluded from predictors; remaining respawn and owned slots remain unverified. The item group contains transaction counts. Final-test downloads wait until selection/calibration and candidate hashes are frozen.
''')
code('''
bulk_part_manifest_path = shared_root() / 'datasets/bulk-development-part116-v3/manifest.json'
bulk_part_manifest = json.loads(bulk_part_manifest_path.read_text(encoding='utf-8'))
assert bulk_part_manifest['purpose'] == 'development_only'
assert bulk_part_manifest['eligible_matches'] == 1000
assert bulk_part_manifest['complete_roster_candidate_games'] == 3053
bulk_part_dataset = bulk_part_manifest_path.parent
assert sha256(bulk_part_dataset / 'features.parquet') == bulk_part_manifest['features_sha256']
bulk_game_metadata = json.loads((bulk_part_dataset / 'matches.json').read_text())
bulk_dates = sorted({r['start_time_utc'][:10] for r in bulk_game_metadata})
display(pd.DataFrame([{'complete_ranked_candidates': bulk_part_manifest['complete_roster_candidate_games'],
                      'sampled_games': bulk_part_manifest['eligible_matches'],
                      'actual_snapshot_rows': bulk_part_manifest['frames'],
                      'incomplete_roster_exclusions': bulk_part_manifest['roster_exclusions'],
                      'start_dates': ', '.join(bulk_dates)}]))
assert len(bulk_dates) == 1
print('This file establishes import feasibility; one date is not multi-week validation.')
combined_dataset = shared_root() / 'datasets/bulk-development-balanced8000-v1'
combined_manifest = json.loads((combined_dataset / 'manifest.json').read_text())
combined_games = json.loads((combined_dataset / 'matches.json').read_text())
assert sha256(combined_dataset / 'features.parquet') == combined_manifest['features_sha256']
assert sha256(combined_dataset / 'matches.json') == combined_manifest['matches_sha256']
display(pd.DataFrame(combined_games).assign(utc_date=lambda d:d.start_time_utc.str[:10])
        .groupby('utc_date').agg(sampled_games=('match_id','size'),actual_frames=('frames','sum')))
print('Combined development:', combined_manifest['eligible_matches'], 'games /', combined_manifest['frames'],
      'rows; before per-day sampling:', combined_manifest['complete_roster_candidate_games'], 'complete ranked rosters.')
print('All four development parts are received. Final files wait until candidate selection/calibration and freeze.')
print('This section records acquisition and source checks; new model results belong to the isolated experiment.')
bulk_input_review = read_json('validation/bulk-balanced8000-independent-input-review.json')
assert bulk_input_review['maximum_absolute_difference'] == 0
print('Separate raw-source feature recount:', bulk_input_review['checked_feature_values'], 'values on',
      bulk_input_review['checked_games'], 'development games; maximum difference 0.0.')
print('Observed snapshot intervals:', bulk_input_review['actual_shared_snapshot_interval_counts'])
print('Death-event minus cumulative-snapshot counts:', bulk_input_review['death_event_count_minus_snapshot_deaths'])
print('This undercount is why death_details is excluded; no remaining-timer claim is made.')
bulk_timing_review = read_json('validation/bulk-balanced8000-timing-coverage.json')
display(pd.DataFrame(bulk_timing_review['per_cutoff']).T[
    ['observed_games_within_lag','actual_180second_lookback_games','eligible_untied_games']])
print('Matched 9/12/15/20-minute games with an actual 180-second lookback:',
      bulk_timing_review['four_cutoff_matched_games'])
print('20-minute observations exist, but these files cannot supply their missing 17-minute lookback.')
current_runtime_review = read_json('validation/migration-current-live-observation.json')
display(pd.DataFrame([current_runtime_review['before'],current_runtime_review['after']])[
    ['read_at_utc','mode','match_id','observed_seconds','players','available_prediction','prob_team_a']])
print('Advancing original-model live session observed:', current_runtime_review['actual_advancing_live_observation_verified'])
print('This was read-only inspection of an existing user-started session, not new bulk-candidate validation.')
from deadlock_live.bulk.protocol import purged_partitions
show_source(purged_partitions, lines=25)
''')
code('''
bulk_budget = BrowserBudget().status()
budget_rows = pd.DataFrame([
    {'measure': 'API use + browser charged/reserved allowance', 'GB': bulk_budget['combined_incoming_bytes']/1e9},
    {'measure': 'Additional data workspace and registered copies', 'GB': bulk_budget['additional_workspace_bytes']/1e9},
])
display(budget_rows.round(4))
print('Each limit:', bulk_budget['limit_bytes']/1e9, 'GB; alert at 80%; stop before exceeding.')
print('Transfer allowance includes pending/failed attempts. It is not packet-exact network usage.')
print('Actual browser parts and derived data stay local; no public app hosting is enabled.')
''')

md('''
## 22. Frozen 8,000-game browser candidate — development evidence

The separate candidate is now **trained, calibrated and frozen**. Its development cohort contains 8,000 games on four dates spanning 21.96 days. After outcome-availability purging, 3,626 games fit the main pipelines, 981 tune their settings and 1,319 fit separate calibration. Five nested forward folds produced 4,000 validation-game predictions on **only two dates**. These are development diagnostics; later final outcomes remain a separate evaluation.

The calibrated additive pipeline has development Brier 0.1872 versus 0.1906 for the same-cohort soul-lead baseline. Brier measures probability error. Objective-containing pipelines account for most of the difference; death-count changes alone, explicit products and transaction counts do not establish an additional overall benefit. Whole-game intervals condition on saved fold models. The two-date sensitivity does not establish broad day/patch generalization. The primary calibrated policy and all settings remain frozen.

The purge marker is the latest provider-record timestamp; its exact historical public API visibility is unverified. The raw item-event array can include ability records, so the frozen `transactions` arm is unclassified item/ability event activity. It does not establish shop-only purchases or owned slots, and the main additive pipeline excludes it. The [interpretation addendum](experiments/browser-bulk/browser-bulk-v1-balanced8000/INTERPRETATION_ADDENDUM.md) records the source evidence and availability-margin sensitivity without changing the frozen model.

[Development model card](experiments/browser-bulk/browser-bulk-v1-balanced8000/DEVELOPMENT_MODEL_CARD.md) · [Separate numerical code](analysis/review_bulk_development.py) · [Final-test browser links](wiki/final-test-downloads-browser-bulk-v1.md).
''')
code('''
bulk_candidate_name = 'browser-bulk-v1-balanced8000'
bulk_candidate_root = ROOT / 'experiments/browser-bulk' / bulk_candidate_name
bulk_freeze = json.loads((shared_root() / 'models' / bulk_candidate_name / 'candidate-freeze.json').read_text())
bulk_development_review = json.loads((bulk_candidate_root / 'development-review.json').read_text())
assert sha256(shared_root() / 'models' / bulk_candidate_name / 'candidate.joblib') == bulk_freeze['candidate_sha256']
assert sha256(bulk_candidate_root / 'development-protocol.json') == bulk_freeze['development_protocol_sha256']
assert all(sha256(ROOT / p) == expected for p, expected in bulk_freeze['source_hashes'].items())
assert bulk_development_review['validation_games'] == 4000
display(pd.DataFrame([{'pipeline': name, **values}
                     for name, values in bulk_development_review['bands']['all']['metrics'].items()]).round(6))
display(Image(filename=str(bulk_candidate_root / 'plots/development-brier-and-intervals.png'), width=1100))
print('Frozen at:', bulk_freeze['frozen_at_utc'])
print('Previously acquired IDs excluded from new final testing:', len(bulk_freeze['all_previously_acquired_match_ids']))
print('Current dashboard active model remains:', manifest['model_version'])
print('No bulk-model fitting, recalibration or new final predictions are performed by this notebook.')
''')

md('''
## 23. Availability-amended final evaluation (`browser-bulk-v1-balanced8000`)

This section presents the **availability-amended final evaluation** of the frozen `browser-bulk-v1-balanced8000` candidate (frozen `2026-11-19T18:15:41Z`, SHA256 `d0333e049f0a77cbc3e6c1eacd3b3aefb722d773446afde82e6b8d5e02dd1508`). All 14 frozen source/dependency files, the candidate weights, preprocessing and separate calibration remained unchanged. Because original primary Part 130 became unavailable on the provider catalogue, a pre-acquisition availability amendment (`experiments/browser-bulk/final-source-availability-amendment-v1.json`, SHA256 `645ea505d08efdfaa68336226fd5766a039e00dc9cbf64bf5696f0ae2261927e`) selected suffix-0 shard `20261119T203300Z-48bfa20500e9-0.parquet` of the rebuilt Part 130 generation before download and without model scores. **No byte or row equivalence to the original Part 130 shard is claimed; this is an availability-amended evaluation, not an unchanged execution of the original source protocol.**

Across **1,200 fresh Ranked/Normal games** spanning **8 UTC start dates** (`2026-10-24` to `2026-11-04`, 150 games/day, 0 overlap with all 98,684 previously acquired IDs) and **10,314 actual snapshot frames**:
- **Primary comparison (`p_additive_cal` vs `p_soul_lead`, all times):** calibrated additive Brier **0.182127** (raw **0.181546**, weighted frame accuracy **71.30%**, ECE **0.02382**) vs soul-lead **0.187988** (delta **-0.005861**; whole-match 95% CI **[-0.008108, -0.003585]**; start-day 95% CI **[-0.008182, -0.003269]**). Brier is probability error, not an accuracy percentage.
- **Time bands:** no reliable gain in `0-20m` (delta `-0.002291`, both CIs span zero); gains grow sharply in late game (`30+m`, 956 games: **0.089191** vs **0.102726**, delta **-0.013535**, match CI `[-0.018462, -0.009045]`; `40+m`, 291 games: **0.113400** vs **0.137323**, delta **-0.023923**).
- **Incremental feature findings:** objective history drives almost all of the gain (`+Objectives` minus `Base`: **-0.003237** overall, **-0.013382** at `30+m`), confirmed in both fixed families (LR **-0.003003**, HGB **-0.003344**). Overall incremental deltas for **death-count change alone** (`-0.000153`), **explicit product columns** (`-0.000136`; HGB can already learn interactions), and **unclassified raw item/ability events** (`-0.000089`) have 95% CIs spanning zero.
- **Preserved limits:** offline-only, not activated; actual remaining respawn timers, current alive availability, verified owned inventory slots, historical public API visibility beyond `created_at`, and exact 20m/17m lookback comparisons remain unsupported by this source.

[Final model card](experiments/browser-bulk/browser-bulk-v1-balanced8000/MODEL_CARD.md) · [Final evaluation JSON](experiments/browser-bulk/browser-bulk-v1-balanced8000/final-evaluation.json) · [Separate numerical recount](experiments/browser-bulk/browser-bulk-v1-balanced8000/numerical-review.json) · [Availability amendment](experiments/browser-bulk/final-source-availability-amendment-v1.json).
''')
code('''
bulk_final_eval = json.loads((bulk_candidate_root / 'final-evaluation.json').read_text(encoding='utf-8'))
bulk_final_review = json.loads((bulk_candidate_root / 'numerical-review.json').read_text(encoding='utf-8'))
bulk_amendment = bulk_final_eval['availability_amendment']
assert bulk_final_eval['candidate_sha256'] == bulk_freeze['candidate_sha256']
assert bulk_amendment['amendment_sha256'] == sha256(ROOT / 'experiments/browser-bulk' / bulk_amendment['amendment_file'])
assert bulk_final_review['final_games'] == 1200
assert bulk_final_review['frames'] == 10314
assert bulk_final_review['maximum_brier_difference'] < 1e-12
assert bulk_final_review['new_model_predictions_generated'] == 0 and bulk_final_review['refits'] == 0

final_all = bulk_final_eval['bands']['all']
display(pd.DataFrame([
    {'pipeline': name, **final_all['metrics'][name]}
    for name in ['p_class_prior','p_soul_lead','p_base_cal','p_death_cal','p_objectives_cal',
                 'p_additive_cal','p_additive_raw','p_products_cal','p_transactions_cal',
                 'p_base_lr_cal','p_additive_lr_cal','p_base_hgb_cal','p_additive_hgb_cal']
]).round(6))

display(pd.DataFrame([
    {
        'band': b,
        'games': bulk_final_eval['bands'][b]['games'],
        'days': bulk_final_eval['bands'][b]['days'],
        'frames': bulk_final_eval['bands'][b]['frames'],
        'soul_lead_brier': bulk_final_eval['bands'][b]['metrics']['p_soul_lead']['brier'],
        'additive_cal_brier': bulk_final_eval['bands'][b]['metrics']['p_additive_cal']['brier'],
        'additive_raw_brier': bulk_final_eval['bands'][b]['metrics']['p_additive_raw']['brier'],
        'delta_vs_soul': bulk_final_eval['bands'][b]['paired_comparisons']['p_additive_cal_minus_p_soul_lead']['delta'],
        'match_ci95': [round(x, 6) for x in bulk_final_eval['bands'][b]['paired_comparisons']['p_additive_cal_minus_p_soul_lead']['match_ci95']],
        'day_ci95': [round(x, 6) for x in bulk_final_eval['bands'][b]['paired_comparisons']['p_additive_cal_minus_p_soul_lead']['start_day_cluster_ci95']],
    }
    for b in ['all','0-20','20-30','30-40','40+','30+']
]).round(6))

display(Image(filename=str(bulk_candidate_root / 'plots/final-brier-and-paired-intervals.png'), width=1100))
display(Image(filename=str(bulk_candidate_root / 'plots/final-calibration.png'), width=500))
print('Availability amendment SHA256:', bulk_amendment['amendment_sha256'])
print('Amended evaluator SHA256:', bulk_amendment['amended_evaluator_sha256'])
print('Amended importer SHA256:', bulk_amendment['amended_importer_sha256'])
print('Separate numerical recount max Brier diff:', bulk_final_review['maximum_brier_difference'],
      'by', bulk_final_review['owner'])
print('Current dashboard active model remains unchanged:', manifest['model_version'])
''')

md('''
## 24. Phase A Live Objectives: Corrected Lifecycle Audit, Isolated Tracker & 4-Stream Validation

Because Section 23 proved that objective history drives nearly all late-game Brier improvement (`-0.013382` at `30+m`), Phase A audited live demo-entity objective semantics and implemented an isolated, budget-enforced 4th live SSE stream (`objectives`) **without starting Phase B training or altering the active model**:

- **Corrected Phase A1 lifecycle audit (0 new network bytes, 3 cached demos `139610047`, `139610073`, `139610281`):**
  - Applied piecewise-exact pause clock correction from cached `cohort-500` match samples (max pause offsets: `27.578s`, `45.734s`, `5.047s`).
  - **Strict one-to-one bipartite matching:** **36/36** Guardian/Walker metadata events matched (`0` unmatched, `0` ambiguous, max `|corrected_delta_s| <= 0.969s`), establishing exact `m_iLane` bijection `1 -> Lane1` (12/12), `4 -> Lane3` (12/12), `6 -> Lane4` (12/12).
  - **Base Guardian statues (`CNPC_BarrackBoss`):** **12/12** metadata events matched via the separately established lane map + 1-to-1 group use; every group had **exactly 2 distinct statues**, and all 12 matched the **2nd statue's pause-corrected death time** within `<= 0.828s`.
  - **Honest limitations:** `CNPC_Boss_Tier3` only reaches `0 HP` at match end (not Patron Stage 1), and `CNPC_Boss_Tier3Core` spawns late with `m_iTeamNum = 0` and `health = 0`. Shrines (`shrines_available = False`) and Patron phase (`patron_phase_available = False`) remain unavailable live; total losses remain `None` (`unknown`) until full-map completeness is proven.
- **Isolated live objective tracker & UI (`deadlock_live/objectives_live.py`, `runner.py`, `coaching.py`, `web/`):**
  - Displays **observed standing** Guardians, Walkers, Base Guardian statues, and Patron entity presence aligned to `objective_tick <= player_tick` with a bounded-lag (`75s`), wall-clock quiet (`20s`), pause, and player/coaching tick-match contract (`current_aligned` vs. `stale_retained` / `quiet_retained` / `paused_retained`).
  - Retains per-generation deletion tombstones and explicit same-tick ordering (`create < update < delete`) so delayed older updates or creates cannot resurrect deleted entities.
  - Objective reconnects, errors, end events, messages, and budget stops never mutate player roster state, player generations, `received_at_utc`, or staleness gating.
  - Structural warning (`"Base defenses weakened"`, labeled as retained when not current) is strictly separated from urgent defense advice, which requires `current_supported` alignment matching the player snapshot tick, all 12 players with verified life-state availability, fresh/unpaused telemetry, an ally on `45s+` respawn, and `enemy_alive_count > 0`.
  - `CombinedBudgetObjectiveStream` uses a bounded raw byte reader (`raw.read(remaining)`), an incremental byte-level SSE parser (CRLF/LF/CR/comments/partial lines), in-place chunk reservation renewal without reconnecting, and cross-process locking via `BrowserBudget.locked()` so consumed/charged bytes never exceed the per-session allowance or combined 20 GB cap.
- **Actual bounded 4-stream network reconnect & recovery validation (`live-v2/audit/live-objectives-4stream-validation.json`, retained redacted trace `live-v2/audit/live-objectives-reconnect-trace.json`):** verified all 4 concurrent streams (`players`, `clock`, `pawn`, `objectives`) receiving on live match `140616360`, forced a real TCP socket shutdown (`SHUT_RDWR`) on attempt-0's objective HTTP socket, confirmed automatic SSE reconnect (`http_connections_opened = 2`, `stream_generation: 0 -> 1`, `365` attempt-0 rows + `418` attempt-1 rows) and gen-1 standing reconstruction with zero core-stream disruption (`player_generation_unchanged = True`, `live_prediction = available`). Discloses both ledger-metered objective bytes (`131,072`) and unmetered auxiliary/core stream sizes separately.
- **Labelled local UI fixture visual verification (`validation/phase-a-ui-fixture-verification.md`, `scripts/preview_ui_fixtures.py`):** visually inspected `active`, `retained` (203.1s lag, urgent suppressed), and `urgent` (separated structural + urgent banners) states on desktop (`1440x900`) and mobile (`390x844`) with 0 console errors and 0 horizontal overflow after fixing a hyphen/underscore DOM-ID slug mismatch, mobile sticky-header scroll margin, and singular/plural alert copy.

[Phase A1 report](live-v2/audit/PHASE_A1_OBJECTIVE_LIFECYCLE_REPORT.md) · [Phase A1 audit JSON](live-v2/audit/phase-a1-objective-lifecycle-audit.json) · [4-stream reconnect validation JSON](live-v2/audit/live-objectives-4stream-validation.json) · [Retained redacted trace](live-v2/audit/live-objectives-reconnect-trace.json) · [UI fixture verification](validation/phase-a-ui-fixture-verification.md).
''')
code('''
phase_a1 = json.loads((ROOT / 'live-v2/audit/phase-a1-objective-lifecycle-audit.json').read_text(encoding='utf-8'))
live_4stream = json.loads((ROOT / 'live-v2/audit/live-objectives-4stream-validation.json').read_text(encoding='utf-8'))
reconnect_trace = json.loads((ROOT / 'live-v2/audit/live-objectives-reconnect-trace.json').read_text(encoding='utf-8'))

a1_summary = phase_a1['aggregate_summary']
assert a1_summary['t1_t2_one_to_one_matched'] == 36 and a1_summary['t1_t2_total_meta_events'] == 36
assert a1_summary['t1_t2_ambiguous_count'] == 0
assert a1_summary['barrack_second_statue_within_2s_corrected'] == 12 and a1_summary['barrack_total_meta_events'] == 12

display(pd.DataFrame([
    {
        'match_id': m['match_id'],
        'max_pause_offset_s': m['clock_max_pause_offset_s'],
        't1_t2_matched': f"{m['t1_t2_one_to_one']['matched_count']}/{m['t1_t2_one_to_one']['total_meta_events']}",
        't1_t2_ambiguous': m['t1_t2_one_to_one']['ambiguous_meta_count'],
        't1_t2_max_abs_delta_s': max(abs(x['corrected_delta_s']) for x in m['t1_t2_one_to_one']['matches']),
        'barrack_matched': f"{len(m['barrack_two_statue_checks'])}/{m['barrack_total_meta_events']}",
        'barrack_all_2_statues': all(x['exactly_two_statues'] for x in m['barrack_two_statue_checks']),
        'barrack_max_abs_delta_s': max(abs(x['delta_vs_second_corrected_s']) for x in m['barrack_two_statue_checks']),
    }
    for m in phase_a1['completed_analyses']
]))

rec = live_4stream['real_network_reconnect_recovery']
post_obj = rec['post_recovery_objectives']
assert live_4stream['objectives_stream_enabled'] is True
assert rec['passed'] is True
assert rec['socket_dropped'] is True
assert rec['http_connections_opened'] >= 2
assert rec['player_generation_unchanged'] is True
assert rec['objective_generation_before'] == 0 and rec['objective_generation_after'] >= 1
assert post_obj['completeness_verified'] is False
assert post_obj['lost_counts'] is None
assert post_obj['shrines_available'] is False
assert post_obj['patron_phase_available'] is False
assert post_obj['current_supported'] is True
assert reconnect_trace['match_id'] == live_4stream['match_id']
assert reconnect_trace['messages_per_attempt']['0'] > 0 and reconnect_trace['messages_per_attempt']['1'] > 0

print('Real network reconnect validation match:', live_4stream['match_id'],
      '| HTTP connections opened:', rec['http_connections_opened'],
      '| obj gen:', f"{rec['objective_generation_before']}->{rec['objective_generation_after']}",
      '| messages/attempt:', reconnect_trace['messages_per_attempt'])
print('Objectives ledger-metered bytes:', live_4stream['network_accounting_disclosure']['objectives_ledger_metered_bytes'],
      '| auxiliary control HTTP bytes (unmetered):', live_4stream['network_accounting_disclosure']['auxiliary_control_http_bytes_unmetered'])
print('Combined 20 GB incoming usage after validation:',
      f"{live_4stream['budget_after']['combined_incoming_bytes']:,} / 20,000,000,000 bytes")
''')

md('''
## 25. ICT 324 Cached-Only Research Extension (`ict324-cached-extension-v1`, 20 November 2026)

This section records the **post hoc cached-probability extension analysis** (`experiments/ict324-cached-extension-v1/`) linking the frozen `browser-bulk-v1-balanced8000` predictions to ICT 324's exact `9:00`, `15:00`, and `20:00` cutoffs **with zero new downloads, zero refits, zero recalibration, and zero model activation**:

- **Exact all-time & late-game recount (`1,200` availability-amended final games, max Brier diff `5.55e-17`):** `p_additive_cal` (`0.182127`) vs. `SoulLeadLogisticBaseline` (`0.187988`, distinct from ICT 324's hard sign rule), `delta = -0.005861` (match CI `[-0.008108, -0.003585]`, 8-day CI `[-0.008182, -0.003269]`), driven by `30+m` (`-0.013535`, `n=956`) and `40+m` (`-0.023923`, `n=291`).
- **Post hoc exact 9/15/20 cutoffs (zero interpolation/backfill; fixed `0.5` threshold `p >= 0.5`; `0` games have `17:00`):**
  - Common `1,180` final games (`1,198 / 1,189 / 1,180` available): `p_additive_cal - p_soul_lead` Brier deltas are `-0.003505` (`[-0.007497, +0.000253]`), `-0.000242` (`[-0.003529, +0.002761]`), and `-0.000901` (`[-0.003497, +0.001514]`) — all three whole-match 95% CIs span zero.
  - Strictly out-of-fold development validation (`3,919` common games across 5 expanding folds; `3,995 / 3,964 / 3,919` available): `p_additive_cal` trails slightly at 15:00 (`+0.001159`) and 20:00 (`+0.001546`).
- **Reconciliation & preserved boundaries:** Through 20 minutes, economy baselines remained competitive—while ICT 324's original 15-minute model kept a point lead (`68.0%` vs. `64.0%`), both the Guardian/Walker follow-up intervals and these post hoc 9/15/20 whole-match intervals on the 1,180 previously evaluated final-cohort games span zero (not proof of equivalence). Objective progression drives late-game (`30+m`/`40+m`) Brier improvements without implying causation. Separate `live-v2-20261119-ranked500` (`0.200224` vs. `0.173285`) and `LDO-v1` caveats remain intact; full offline objectives include Shrines/Patron unavailable live.

[Extension protocol](experiments/ict324-cached-extension-v1/PROTOCOL.md) · [Results](experiments/ict324-cached-extension-v1/RESULTS.md) · [Feature capability matrix](experiments/ict324-cached-extension-v1/feature_capability_matrix.md).
''')
code('''
ext_root = ROOT / 'experiments/ict324-cached-extension-v1'
ext_summary = json.loads((ext_root / 'summary.json').read_text(encoding='utf-8'))
ext_support = pd.read_csv(ext_root / 'support_and_missingness.csv')
assert ext_summary['all_time_and_band_recount']['max_abs_brier_diff_vs_saved'] < 1e-12
assert ext_summary['final_cutoff_analysis']['common_intersection_games'] == 1180
assert ext_summary['final_cutoff_analysis']['exact_17m_1020s_games'] == 0
assert ext_summary['development_oof_cutoff_analysis']['common_intersection_games'] == 3919
assert ext_summary['lineage_verification']['dev_oof_strictly_out_of_fold'] is True

fc_common = ext_summary['final_cutoff_analysis']['common_intersection']
fc_boot = ext_summary['final_cutoff_analysis']['exploratory_paired_uncertainty_common']['by_cutoff']
display(pd.DataFrame([
    {
        'cutoff': fc_common[ck]['cutoff_label'],
        'games': fc_common[ck]['games'],
        'soul_lead_brier': fc_common[ck]['primary_arms']['p_soul_lead']['brier'],
        'base_brier': fc_common[ck]['primary_arms']['p_base_cal']['brier'],
        'objectives_brier': fc_common[ck]['primary_arms']['p_objectives_cal']['brier'],
        'additive_brier': fc_common[ck]['primary_arms']['p_additive_cal']['brier'],
        'additive_acc': fc_common[ck]['primary_arms']['p_additive_cal']['accuracy'],
        'add_minus_soul': fc_boot[ck]['p_additive_cal_minus_p_soul_lead']['brier_delta'],
        'match_ci95': [round(x, 6) for x in fc_boot[ck]['p_additive_cal_minus_p_soul_lead']['brier_match_ci95']],
    }
    for ck in ('540', '900', '1200')
]).round(6))
display(Image(filename=str(ext_root / 'plots/cached_extension_brier_and_cutoffs.png'), width=1060))
print('Cached extension summary verified cleanly; Shared manifest SHA256:', ext_summary['shared_artifacts_manifest_sha256'])
''')

code('''
assert manifest['production_approved'] is False
assert sha256(VERSION / manifest['bundle_file']) == manifest['bundle_sha256']
assert all(sha256(path) == expected for path, expected in protected.items())
assert all(sha256(ROOT / path) == expected for path, expected in manifest['code_source_hashes'].items())
print('Notebook checks completed: original artifacts and frozen bundle/source hashes remain unchanged.')
print('No API calls, collection, refitting or final-test evaluation were performed by this notebook.')
print('Conclusion: functional live integration verified; continuous-model accuracy remains experimental.')
''')

nb = nbf.v4.new_notebook(cells=cells, metadata={
    'kernelspec': {'display_name': 'Python (ICT336 project .venv)', 'language': 'python', 'name': 'ict336-deadlock'},
    'language_info': {'name': 'python', 'version': '3.14'},
    'title': 'ICT336 Deadlock Code and Evidence',
    'authors': [{'name': 'ICT 336 project owner, assisted by Codex and Antigravity (AGY)'}],
    'evidence_scope': 'Offline code and saved evidence; no new final-test evaluation or live connection',
})
nbf.validate(nb)
nbf.write(nb, TARGET)
print(f'Built {TARGET.name}: {len(cells)} cells, {sum(c.cell_type == "code" for c in cells)} code cells')
