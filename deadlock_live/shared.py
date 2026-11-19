"""Explicit, hash-verified local artifact versions shared between the course projects."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
from urllib.parse import urlparse

PROJECT = Path(__file__).resolve().parents[1]
DEFAULT_ROOT = Path(r'D:\SCHOOL DOCs\Deadlock Shared')
LIMIT = 20_000_000_000


def shared_root():
    return Path(os.environ.get('DEADLOCK_SHARED_ROOT', str(DEFAULT_ROOT))).resolve()


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, indent=2), encoding='utf-8')
    os.replace(temp, path)


def root_bytes(root):
    return sum(p.stat().st_size for p in Path(root).rglob('*') if p.is_file())


class BrowserBudget:
    """Conservative per-attempt browser reservations; never resets the API ledger.

    Charged bytes are the full reserved allowance, even on failure. Browser-internal
    retries are not independently observable here; receipts disclose this limitation.
    """
    def __init__(self, root=None, api_ledger=None, *, limit=LIMIT, download_directory=None):
        self.root = Path(root or shared_root()).resolve()
        self.file = self.root/'manifests/browser-acquisition-budget.json'
        self.api_ledger = Path(api_ledger or PROJECT/'live-v2/budget/ledger.json')
        self.limit = limit
        self.download_directory = Path(download_directory or Path.home()/'Downloads')

    @contextmanager
    def locked(self):
        self.file.parent.mkdir(parents=True, exist_ok=True)
        lock = self.file.with_suffix('.lock')
        # Exclusive creation prevents overlapping mutation; no stale lock is removed
        # automatically because an existing writer may still be live.
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            os.write(fd, str(os.getpid()).encode())
            yield
        finally:
            os.close(fd)
            lock.unlink()

    def read(self):
        if self.file.exists():
            return json.loads(self.file.read_text(encoding='utf-8'))
        return {'schema': 1, 'owner': 'Codex', 'limit_bytes': self.limit,
                'accounting': 'full conservative allowance charged per browser attempt; not packet exact',
                'attempts': [], 'migration_extra_bytes': 0}

    def status(self):
        state = self.read()
        api = json.loads(self.api_ledger.read_text(encoding='utf-8'))
        charged = sum(a['allowance_bytes'] for a in state['attempts'])
        incoming = int(api['total_downloaded_bytes']) + int(api.get('active_reserved_bytes', 0)) + charged
        external={}
        if self.download_directory.exists() and not self.download_directory.resolve().is_relative_to(self.root):
            names={Path(urlparse(a['url']).path).name for a in state['attempts']}
            for name in names:
                p=Path(name)
                for pattern in [name,name+'.crdownload',p.stem+' (*)'+p.suffix,p.stem+' (*)'+p.suffix+'.crdownload']:
                    for file in self.download_directory.glob(pattern):
                        if file.is_file():external[str(file)]=file.stat().st_size
        external_bytes=sum(external.values())
        disk = root_bytes(self.root) + state['migration_extra_bytes'] + external_bytes
        return {'browser_charged_or_reserved_bytes': charged, 'combined_incoming_bytes': incoming,
                'additional_workspace_bytes': disk, 'incoming_remaining_bytes': self.limit-incoming,
                'external_browser_download_copy_bytes':external_bytes,
                'disk_remaining_bytes': self.limit-disk, 'limit_bytes': self.limit,
                'warning_80_percent': max(incoming,disk) >= .8*self.limit,
                'free_disk_bytes': shutil.disk_usage(self.root).free}

    def reserve(self, *, name, url, allowance_bytes, expected_file_bytes, processing_headroom_bytes):
        if allowance_bytes <= 0 or expected_file_bytes <= 0:
            raise ValueError('Positive known file size and transfer allowance required')
        if allowance_bytes < expected_file_bytes:
            raise ValueError('Transfer allowance smaller than expected file')
        if not url.startswith('https://data.deadlock-api.com/'):
            raise ValueError('Only the selected official bulk-data files are allowed')
        with self.locked():
            state = self.read()
            if any(a['name'] == name for a in state['attempts']):
                raise ValueError('Use a new explicit attempt name; do not silently retry')
            status = self.status()
            outstanding_disk = sum(a['expected_file_bytes']+a['processing_headroom_bytes']
                                   for a in state['attempts'] if a['status']=='reserved')
            required_disk = expected_file_bytes + processing_headroom_bytes + outstanding_disk
            if allowance_bytes > status['incoming_remaining_bytes'] or required_disk > status['disk_remaining_bytes']:
                raise ValueError('20 GB allowance would be exceeded; notify user before expansion')
            if required_disk + 1_000_000_000 > status['free_disk_bytes']:
                raise ValueError('Insufficient free disk headroom')
            state['attempts'].append({'name': name, 'url': url, 'allowance_bytes': allowance_bytes,
                'expected_file_bytes': expected_file_bytes, 'processing_headroom_bytes': processing_headroom_bytes,
                'reserved_at_utc': datetime.now(timezone.utc).isoformat(), 'status': 'reserved'})
            atomic_json(self.file, state)
        return self.status()

    def settle(self, name, *, file=None, error=None):
        with self.locked():
            state = self.read()
            attempt = next(a for a in state['attempts'] if a['name']==name)
            if attempt['status'] != 'reserved':
                raise ValueError('Attempt already settled')
            attempt['settled_at_utc'] = datetime.now(timezone.utc).isoformat()
            if file is not None:
                file = Path(file).resolve()
                if not file.is_relative_to(self.root):
                    raise ValueError('Import must be copied into approved shared root first')
                if file.stat().st_size > attempt['allowance_bytes']:
                    raise ValueError('Stored file exceeds reservation; stop further work')
                attempt.update(status='complete', file=str(file.relative_to(self.root)),
                               stored_bytes=file.stat().st_size, sha256=sha256(file))
            else:
                attempt.update(status='failed', error=str(error))
            atomic_json(self.file, state)
        return self.status()


def verify_export(version, root=None):
    if Path(version).name != version:
        raise ValueError('Artifact version must be a single directory name')
    path = Path(root or shared_root())/'models'/version
    manifest = json.loads((path/'shared-manifest.json').read_text(encoding='utf-8'))
    for relative, expected in manifest['sha256'].items():
        file = (path/relative).resolve()
        if not file.is_relative_to(path.resolve()) or sha256(file) != expected:
            raise ValueError(f'Shared artifact integrity failed: {relative}')
    return path, manifest


def model_folder(key, fallback):
    """Resolve a declared model export, retaining explicit caller folders elsewhere."""
    config_path = PROJECT/'shared-config.json'
    if not config_path.exists():
        return Path(fallback)
    config = json.loads(config_path.read_text(encoding='utf-8'))
    version = os.environ.get('DEADLOCK_'+key.upper()+'_MODEL_VERSION', config['model_versions'][key])
    return verify_export(version)[0]
