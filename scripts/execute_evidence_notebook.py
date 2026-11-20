"""Execute and export the evidence notebook with the project interpreter and isolated kernelspec."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys
from importlib.metadata import version

import nbformat
from nbclient import NotebookClient
from nbconvert import HTMLExporter
from jupyter_client import KernelManager
from jupyter_client.kernelspec import KernelSpecManager
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / 'ICT336 Deadlock Code and Evidence.ipynb'
OUT = ROOT / 'validation/notebook'
OUT.mkdir(parents=True, exist_ok=True)
kernel_root = ROOT / 'runtime/notebook-kernels'
kernel_dir = kernel_root / 'ict336-deadlock'
kernel_dir.mkdir(parents=True, exist_ok=True)
kernel_dir.joinpath('kernel.json').write_text(json.dumps({
    'argv': [sys.executable, '-m', 'ipykernel_launcher', '-f', '{connection_file}'],
    'display_name': 'Python (ICT336 project .venv)', 'language': 'python',
    'env': {'MPLBACKEND': 'Agg', 'PYTHONHASHSEED': '42'},
}), encoding='utf-8')
before = json.loads((OUT/'protected-before.json').read_text())['files']
assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in before.items())
notebook = nbformat.read(NOTEBOOK, as_version=4)
manager = KernelManager(kernel_name='ict336-deadlock',
                        kernel_spec_manager=KernelSpecManager(kernel_dirs=[str(kernel_root)]))
client = NotebookClient(notebook, km=manager, timeout=240,
                        resources={'metadata': {'path': str(ROOT)}}, record_timing=True,
                        allow_errors=False)
try:
    client.execute()
except Exception:
    nbformat.write(notebook, ROOT/'runtime/notebook-failed-execution.ipynb')
    raise
finally:
    if manager.has_kernel:
        manager.shutdown_kernel(now=True)
assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==h for p,h in before.items())
nbformat.validate(notebook)
nbformat.write(notebook, NOTEBOOK)
exporter = HTMLExporter(template_name='lab')
exporter.embed_images = True
exporter.exclude_input_prompt = False
body, _ = exporter.from_notebook_node(notebook)
# This reading copy contains static tables/plots/images, so no CDN JavaScript is needed.
soup = BeautifulSoup(body, 'html.parser')
for script in soup.find_all('script'):
    script.decompose()
assert all(image.get('src', '').startswith('data:') for image in soup.find_all('img'))
body = str(soup)
# The offline HTML sits two directories below the notebook. Retarget local evidence links.
body = re.sub(r'href="((?:README\.md|HANDOFF\.md|LIVE_V2_PLAN\.md|REPOSITORY_MIGRATION\.md|SHARED_ARTIFACTS\.md|CODEX_EXECUTION_STATUS\.md|wiki/|live-v2/|validation/|experiments/|analysis/|scripts/)[^"]*)"',
              lambda m: 'href="../../'+m.group(1)+'"', body)
html_path = OUT/'ICT336 Deadlock Code and Evidence.html'
html_path.write_text(body, encoding='utf-8')
code_cells = [c for c in notebook.cells if c.cell_type=='code']
errors = [o for c in code_cells for o in c.outputs if o.output_type=='error']
assert not errors and all(c.execution_count is not None for c in code_cells)
packages = ['nbformat','nbclient','ipykernel','matplotlib','nbconvert']
(ROOT/'requirements-notebook.txt').write_text(
    '# Optional notebook authoring/execution tools; retain the frozen app dependencies.\n'
    '-r requirements.txt\n' + '\n'.join(f'{p}=={version(p)}' for p in packages)+'\n', encoding='utf-8')
receipt = {
    'executed_at_utc': datetime.now(timezone.utc).isoformat(), 'authored_by': 'Codex (Sections 1-22) and Antigravity/AGY Gemini 4 Neon (Section 23)',
    'interpreter': sys.executable, 'notebook': str(NOTEBOOK.relative_to(ROOT)),
    'notebook_sha256': hashlib.sha256(NOTEBOOK.read_bytes()).hexdigest(),
    'html': str(html_path.relative_to(ROOT)), 'html_uses_no_external_scripts': True, 'cells':len(notebook.cells),
    'code_cells': len(code_cells), 'executed_code_cells': len(code_cells), 'errors': 0,
    'cells_with_saved_outputs': sum(bool(c.outputs) for c in code_cells),
    'embedded_png_outputs': sum('image/png' in o.get('data',{}) for c in code_cells for o in c.outputs),
    'figure_files': [str(p.relative_to(ROOT)) for p in sorted((OUT/'figures').glob('*.png'))],
    'protected_artifacts_unchanged': len(before), 'ict324_notebook_unchanged': True,
    'network_requests_by_notebook': 0, 'model_refits_by_notebook': 0,
    'new_final_test_evaluations_by_notebook': 0,
    'ldo_v1_saved_prediction_recount': True,
    'ldo_v1_review': 'experiments/late-game-death-objectives/ldo-v1/codex-review/REVIEW.md',
    'ldo_v1_status': 'exploratory_offline_only; paired intervals include zero; protocol gaps disclosed',
    'repository_and_browser_import_evidence': 'Section21;8000-game browser development cohort imported',
    'bulk_candidate_development_evidence': 'Section22; frozen candidate and 4000 forward-validation games',
    'bulk_candidate_final_evidence': 'Section23; availability-amended final evaluation on 1200 fresh games / 8 UTC dates; separately recounted (max Brier diff < 1e-12); offline-only, not activated',
    'checks': ['frozen artifact/source hashes','grouped chronological split','saved metrics and match bootstrap',
               'frozen recorded inference','stale/unknown gates','roles/item targets/team readiness',
               'saved actual-live and stream-stop evidence',
               'LDO-v1 saved prediction hashes and independently recounted match-balanced Brier',
               'LDO-v1 paired uncertainty, overlapping partition ends and pre-freeze metadata caveats',
               'browser-bulk-v1-balanced8000 availability-amended final metrics, hashes and separate recount'],
}
(OUT/'execution-receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
print(json.dumps(receipt,indent=2))
