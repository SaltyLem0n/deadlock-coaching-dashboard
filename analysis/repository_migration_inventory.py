"""Freeze the local migration inventory before reorganizing either course repository."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
ICT324 = Path(r'D:\SCHOOL DOCs\ICT 324\Deadlock Project')
SHARED = Path(r'D:\SCHOOL DOCs\Deadlock Shared')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    for name in ['downloads', 'datasets', 'models', 'manifests']:
        (SHARED / name).mkdir(parents=True, exist_ok=True)
    output = SHARED / 'manifests/reorganization-20261119-baseline.json'
    if output.exists():
        print('Existing immutable baseline retained:', output)
        return
    protected = json.loads((ROOT / 'validation/notebook/protected-before.json').read_text())['files']
    assert all(digest(Path(p)) == h for p, h in protected.items())
    web = ICT324 / 'website'
    tracked = subprocess.check_output(['git', '-C', str(web), 'ls-files', '-z']).decode().split('\0')
    tracked = [p for p in tracked if p]
    assert not subprocess.check_output(['git', '-C', str(web), 'status', '--porcelain'])
    payload = {
        'created_at_utc': datetime.now(timezone.utc).isoformat(), 'owner': 'Codex',
        'ict324_root': str(ICT324), 'ict336_root': str(ROOT), 'shared_root': str(SHARED),
        'ict324_old_git_root': str(web),
        'ict324_head': subprocess.check_output(['git', '-C', str(web), 'rev-parse', 'HEAD']).decode().strip(),
        'ict324_remote': subprocess.check_output(['git', '-C', str(web), 'remote', 'get-url', 'origin']).decode().strip(),
        'website_tracked_sha256': {p: digest(web / p) for p in tracked},
        'protected_files': protected,
        'active_model_sha256': digest(ROOT/'live-v2/active-model.json'),
        'ldo_frozen_sha256': {str(p.relative_to(ROOT)): digest(p) for p in [
            ROOT/'experiments/late-game-death-objectives/ldo-v1/protocol.json',
            ROOT/'experiments/late-game-death-objectives/ldo-v1/RESULTS_SUMMARY.json',
            ROOT/'experiments/late-game-death-objectives/ldo-v1/final_test_predictions.csv.gz']},
        'api_budget_snapshot': json.loads((ROOT/'live-v2/budget/ledger.json').read_text()),
    }
    output.write_text(json.dumps(payload, indent=2), encoding='utf-8')
    print(json.dumps({'baseline': str(output), 'protected_files': len(protected),
                      'website_files': len(tracked), 'head': payload['ict324_head']}))


if __name__ == '__main__':
    main()
