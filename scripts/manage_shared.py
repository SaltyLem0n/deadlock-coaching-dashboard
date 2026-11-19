"""Copy existing frozen exports without refitting, and register legacy datasets in place."""
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from deadlock_live.shared import atomic_json, shared_root, sha256, verify_export


def export(source, version, course, provenance,skip=()):
    files = [p for p in source.iterdir() if p.is_file() and p.name not in skip]
    target = shared_root()/'models'/version
    expected = {p.name: sha256(p) for p in files}
    if target.exists():
        _, manifest = verify_export(version)
        assert manifest['sha256'] == expected, 'Immutable version differs; create a new version'
        return
    target.mkdir(parents=True)
    for path in files:
        shutil.copy2(path, target/path.name)
        assert sha256(target/path.name) == expected[path.name]
    if (source/'manifest.json').exists():
        original = json.loads((source/'manifest.json').read_text())
        features = {str(a['minute']): {'columns': a['columns'], 'threshold': a['threshold'],
                    'model': a['model']} for a in original['artifacts']}
    elif (source/'model_info.json').exists():
        original = json.loads((source/'model_info.json').read_text())
        features = original
    else:
        original=json.loads((source/'model_manifest.json').read_text())
        features=original.get('feature_order',original.get('full_feature_order',original))
    atomic_json(target/'shared-manifest.json', {
        'schema_version': 1, 'version': version, 'course': course,
        'exported_at_utc': datetime.now(timezone.utc).isoformat(),
        'method': 'byte-identical copy of existing frozen export; no model refit',
        'source_directory': str(source), 'sha256': expected,
        'feature_order_preprocessing_and_decisions': features, 'provenance': provenance,
    })
    verify_export(version)


def main():
    export(ROOT/'models','ict324-frozen-9-15-20-v1','ICT324',
           {'research_root':r'D:\SCHOOL DOCs\ICT 324\Deadlock Project',
            'fit_validation_test':[639,161,200], 'reference_predictions':600,
            'original_manifest_sha256':sha256(ROOT/'models/manifest.json')})
    export(ROOT/'model','ict336-comeback-12m-v1','ICT336',
           {'source_model_info_sha256':sha256(ROOT/'model/model_info.json')})
    export(ROOT/'live-v2/models/live-v2-20261119-ranked500',
           'ict336-live-v2-ranked500-v1','ICT336',
           {'model_version':'live-v2-20261119-ranked500','active_pointer_unchanged':True,
            'large_evaluation_receipt':'kept at its original local path and referenced by provenance'},
           skip=('final_test_receipt.json',))
    registry = []
    for version, folder, manifest in [
        ('legacy-live-v2-ranked500',ROOT/'live-v2/cohort-500/matches',ROOT/'live-v2/cohort-500/cohort_manifest.json'),
        ('legacy-ldo-v1',ROOT/'experiments/late-game-death-objectives/ldo-v1/cohort/matches',
         ROOT/'experiments/late-game-death-objectives/ldo-v1/cohort/cohort_manifest.json')]:
        data = {'version':version,'storage':'existing local files registered in place; not duplicated',
                'directory':str(folder),'manifest':str(manifest),'manifest_sha256':sha256(manifest),
                'integrity_scope':'manifest hash; individual histories require verification before a new training run',
                'files':sum(1 for _ in folder.glob('*.json')),
                'on_disk_bytes':sum(p.stat().st_size for p in folder.glob('*.json'))}
        target=shared_root()/'datasets'/version/'registration.json'
        if target.exists():
            assert json.loads(target.read_text()) == data
        else:
            atomic_json(target,data)
        registry.append(data)
    atomic_json(ROOT/'validation/shared-exports.json',{
        'shared_root':str(shared_root()),'exports':['ict324-frozen-9-15-20-v1','ict336-comeback-12m-v1','ict336-live-v2-ranked500-v1'],
        'legacy_datasets_registered':registry,'refits':0})
    print(json.dumps({'shared_root':str(shared_root()),'models_exported':3,'legacy_datasets':len(registry),'refits':0}))


if __name__=='__main__':
    main()
