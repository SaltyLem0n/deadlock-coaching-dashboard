"""Reproducible, bounded preparation and local manifest loading for Deadlock hero/item icons.

Uses Deadlock API asset metadata endpoints directly (never scrapes third-party UI markup),
caches only the selected small hero portraits and shop-item icons as flat files under
``web/assets/``, and records provenance, content hashes, and rights disclaimers in a
separate manifest (``web/assets/game-asset-manifest.json``).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from .api import PROJECT
from .core_items import DEFAULT_ITEM_CATALOG_PATH, ItemCatalog

HEROES_METADATA_URL = 'https://api.deadlock-api.com/v1/assets/heroes'
ITEMS_METADATA_URL = 'https://api.deadlock-api.com/v1/assets/items'

DEFAULT_ASSETS_ROOT = PROJECT / 'web' / 'assets'
DEFAULT_MANIFEST_PATH = DEFAULT_ASSETS_ROOT / 'game-asset-manifest.json'
DEFAULT_HEROES_CATALOG_PATH = PROJECT / 'models' / 'heroes.json'

HERO_IMAGE_FIELDS = (
    'icon_image_small_webp',
    'icon_image_small',
    'icon_hero_card_webp',
    'icon_hero_card',
    'minimap_image_webp',
    'minimap_image',
)

ITEM_IMAGE_FIELDS = (
    'shop_image_small_webp',
    'shop_image_small',
    'shop_image_webp',
    'shop_image',
    'image_webp',
    'image',
)

ALLOWED_IMAGE_EXTENSIONS = {'.webp', '.png', '.jpg', '.jpeg', '.svg'}
MIME_TO_EXTENSION = {
    'image/webp': '.webp',
    'image/png': '.png',
    'image/jpeg': '.jpg',
    'image/jpg': '.jpg',
    'image/svg+xml': '.svg',
}
MAX_ASSET_BYTES = 2 * 1024 * 1024  # 2 MiB hard safety cap per portrait/icon
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_MAX_WORKERS = 6

PROVENANCE_NOTE = (
    'Cached locally from Deadlock API asset metadata endpoints '
    '(https://api.deadlock-api.com/v1/assets/heroes and /v1/assets/items) '
    'for offline local coaching-desk display. Routine app launch and playback do not '
    'make external asset requests.'
)

RIGHTS_NOTE = (
    'Deadlock game artwork, hero portraits, item icons, and trademarks belong to Valve '
    'Corporation and respective rights holders. deadlock-api.com is an independent community '
    'service not affiliated with Valve; public URL access or open-source API code licenses do '
    'not grant redistribution rights for Valve game art. Keep this manifest and fallback path '
    'intact and review asset rights before any public redistribution.'
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def select_hero_image(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return ``(field_name, url)`` for the best supported hero portrait in metadata."""
    images = record.get('images') if isinstance(record, dict) else None
    if not isinstance(images, dict):
        return None, None
    for field in HERO_IMAGE_FIELDS:
        url = images.get(field)
        if isinstance(url, str) and url.strip().startswith('https://'):
            return field, url.strip()
    return None, None


def select_item_image(record: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return ``(field_name, url)`` for the best supported shop-item icon in metadata."""
    if not isinstance(record, dict):
        return None, None
    for field in ITEM_IMAGE_FIELDS:
        url = record.get(field)
        if isinstance(url, str) and url.strip().startswith('https://'):
            return field, url.strip()
    return None, None


def safe_extension_for_asset(url: str, content_type: str | None = None) -> str | None:
    """Resolve an allowlisted image extension from URL path and optional Content-Type."""
    if content_type:
        base_mime = content_type.split(';', 1)[0].strip().lower()
        if base_mime in MIME_TO_EXTENSION:
            return MIME_TO_EXTENSION[base_mime]
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    if suffix in ALLOWED_IMAGE_EXTENSIONS:
        return '.jpg' if suffix == '.jpeg' else suffix
    return None


def deterministic_filename(kind: str, entity_id: int, ext: str) -> str:
    """Build a safe flat filename under ``web/assets/`` (for example ``hero-6.webp``)."""
    if kind not in ('hero', 'item'):
        raise ValueError(f'Unsupported asset kind: {kind!r}')
    if type(entity_id) is not int or entity_id <= 0:
        raise ValueError(f'Invalid {kind} id: {entity_id!r}')
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError(f'Unsupported image extension: {ext!r}')
    return f'{kind}-{entity_id}{ext}'


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


class GameAssetPreparer:
    """Bounded downloader and manifest builder for Deadlock hero portraits and shop icons."""

    def __init__(
        self,
        *,
        assets_root: Path | str = DEFAULT_ASSETS_ROOT,
        manifest_path: Path | str = DEFAULT_MANIFEST_PATH,
        heroes_catalog_path: Path | str = DEFAULT_HEROES_CATALOG_PATH,
        items_catalog_path: Path | str = DEFAULT_ITEM_CATALOG_PATH,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_workers: int = DEFAULT_MAX_WORKERS,
        session: requests.Session | None = None,
    ):
        self.assets_root = Path(assets_root)
        self.manifest_path = Path(manifest_path)
        self.heroes_catalog_path = Path(heroes_catalog_path)
        self.items_catalog_path = Path(items_catalog_path)
        self.timeout = max(1.0, float(timeout))
        self.max_workers = max(1, min(8, int(max_workers)))
        self._session = session

    def _http_get(self, url: str, *, stream: bool = False) -> requests.Response:
        parsed = urlparse(url)
        if parsed.scheme != 'https' or not parsed.netloc:
            raise ValueError(f'Refusing non-HTTPS asset URL: {url!r}')
        headers = {'User-Agent': 'ICT336-Deadlock-Coaching-Dashboard/1.0 (local-academic)'}
        client = self._session or requests
        resp = client.get(url, timeout=self.timeout, stream=stream, headers=headers)
        resp.raise_for_status()
        return resp

    def fetch_metadata(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        heroes_raw = self._http_get(HEROES_METADATA_URL).json()
        items_raw = self._http_get(ITEMS_METADATA_URL).json()
        if not isinstance(heroes_raw, list) or not isinstance(items_raw, list):
            raise ValueError('Deadlock API metadata endpoints must return JSON lists.')
        return heroes_raw, items_raw

    def _load_local_heroes(self) -> dict[int, str]:
        if not self.heroes_catalog_path.is_file():
            return {}
        raw = json.loads(self.heroes_catalog_path.read_bytes())
        result: dict[int, str] = {}
        if isinstance(raw, dict):
            for k, v in raw.items():
                try:
                    hid = int(k)
                except (ValueError, TypeError):
                    continue
                if hid > 0 and isinstance(v, str) and v.strip():
                    result[hid] = v.strip()
        return result

    def _load_local_items(self) -> dict[int, dict[str, Any]]:
        catalog = ItemCatalog(self.items_catalog_path)
        payload = catalog.payload()
        return {item['id']: item for item in payload.get('items', []) if isinstance(item.get('id'), int)}

    def _load_existing_manifest(self) -> dict[str, Any]:
        if not self.manifest_path.is_file():
            return {}
        try:
            data = json.loads(self.manifest_path.read_bytes())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _download_bounded(self, url: str) -> tuple[bytes, str]:
        resp = self._http_get(url, stream=True)
        try:
            content_type = resp.headers.get('Content-Type', '')
            ext = safe_extension_for_asset(url, content_type)
            if not ext:
                raise ValueError(f'Unsupported image content type {content_type!r} for {url}')
            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=32768):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_ASSET_BYTES:
                    raise ValueError(f'Asset exceeds {MAX_ASSET_BYTES} byte safety cap: {url}')
                chunks.append(chunk)
            data = b''.join(chunks)
            if not data:
                raise ValueError(f'Empty response body for {url}')
            return data, ext
        finally:
            resp.close()

    def _prepare_one(
        self,
        *,
        kind: str,
        entity_id: int,
        display_name: str,
        api_name: str | None,
        image_field: str | None,
        source_url: str | None,
        existing_entry: dict[str, Any] | None,
        force: bool,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        base = {
            'id': entity_id,
            'display_name': display_name,
            'api_name': api_name,
            'source_url': source_url,
            'image_field': image_field,
            'local_filename': None,
            'asset_path': None,
            'fetched_at_utc': None,
            'sha256': None,
            'bytes': None,
            'status': 'unavailable',
            'error': None,
        }
        if extra:
            base.update(extra)
        if not source_url:
            return base

        # Reuse valid cached file when not forcing and source URL still matches.
        if (
            not force
            and isinstance(existing_entry, dict)
            and existing_entry.get('source_url') == source_url
            and isinstance(existing_entry.get('local_filename'), str)
        ):
            cached_name = existing_entry['local_filename']
            cached_path = self.assets_root / cached_name
            if cached_path.is_file() and cached_path.resolve().parent == self.assets_root.resolve():
                raw = cached_path.read_bytes()
                digest = sha256_bytes(raw)
                if existing_entry.get('sha256') in (None, digest):
                    base.update({
                        'local_filename': cached_name,
                        'asset_path': f'/assets/{cached_name}',
                        'fetched_at_utc': existing_entry.get('fetched_at_utc') or utc_now_iso(),
                        'sha256': digest,
                        'bytes': len(raw),
                        'status': 'cached',
                    })
                    return base

        try:
            data, ext = self._download_bounded(source_url)
            filename = deterministic_filename(kind, entity_id, ext)
            target = self.assets_root / filename
            _atomic_write_bytes(target, data)
            base.update({
                'local_filename': filename,
                'asset_path': f'/assets/{filename}',
                'fetched_at_utc': utc_now_iso(),
                'sha256': sha256_bytes(data),
                'bytes': len(data),
                'status': 'cached',
            })
        except Exception as error:
            base['status'] = 'error'
            base['error'] = str(error)
        return base

    def run(
        self,
        *,
        force: bool = False,
        heroes_metadata: list[dict[str, Any]] | None = None,
        items_metadata: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Prepare hero portraits and shop-item icons and write the separate manifest."""
        self.assets_root.mkdir(parents=True, exist_ok=True)
        existing = self._load_existing_manifest()
        existing_heroes = existing.get('heroes') if isinstance(existing.get('heroes'), dict) else {}
        existing_items = existing.get('items') if isinstance(existing.get('items'), dict) else {}

        if heroes_metadata is None or items_metadata is None:
            fetched_heroes, fetched_items = self.fetch_metadata()
            heroes_metadata = heroes_metadata if heroes_metadata is not None else fetched_heroes
            items_metadata = items_metadata if items_metadata is not None else fetched_items

        local_heroes = self._load_local_heroes()
        local_items = self._load_local_items()

        api_heroes_by_id = {
            rec['id']: rec for rec in heroes_metadata
            if isinstance(rec, dict) and type(rec.get('id')) is int and rec['id'] > 0
        }
        api_items_by_id = {
            rec['id']: rec for rec in items_metadata
            if isinstance(rec, dict) and type(rec.get('id')) is int and rec['id'] > 0
        }

        # Scope heroes: every hero in models/heroes.json plus any ID present in API metadata.
        hero_ids = sorted(set(local_heroes) | set(api_heroes_by_id))
        hero_jobs = []
        for hid in hero_ids:
            api_rec = api_heroes_by_id.get(hid) or {}
            api_name = api_rec.get('name') if isinstance(api_rec.get('name'), str) else None
            display_name = local_heroes.get(hid) or api_name or f'Hero {hid}'
            img_field, img_url = select_hero_image(api_rec)
            hero_jobs.append((
                'hero',
                hid,
                display_name,
                api_name,
                img_field,
                img_url,
                existing_heroes.get(str(hid)),
                None,
            ))

        # Scope items: all verified shop upgrades from live-v2/catalog/items.json plus shop upgrades in API metadata.
        api_shop_upgrade_ids = {
            iid for iid, rec in api_items_by_id.items()
            if str(rec.get('type', '')).strip().lower() == 'upgrade'
            and rec.get('disabled') is not True
            and rec.get('shopable') is not False
            and (rec.get('shopable') is True or (isinstance(rec.get('cost'), (int, float)) and rec['cost'] > 0))
        }
        item_ids = sorted(set(local_items) | api_shop_upgrade_ids)
        item_jobs = []
        for iid in item_ids:
            local_rec = local_items.get(iid) or {}
            api_rec = api_items_by_id.get(iid) or {}
            api_name = api_rec.get('name') if isinstance(api_rec.get('name'), str) else None
            display_name = local_rec.get('name') or api_name or f'Item {iid}'
            img_field, img_url = select_item_image(api_rec)
            extra = {
                'slot_type': local_rec.get('slot_type') or api_rec.get('item_slot_type'),
                'item_tier': local_rec.get('item_tier') or api_rec.get('item_tier'),
            }
            item_jobs.append((
                'item',
                iid,
                display_name,
                api_name,
                img_field,
                img_url,
                existing_items.get(str(iid)),
                extra,
            ))

        heroes_out: dict[str, dict[str, Any]] = {}
        items_out: dict[str, dict[str, Any]] = {}

        all_jobs = hero_jobs + item_jobs
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {
                pool.submit(
                    self._prepare_one,
                    kind=kind,
                    entity_id=entity_id,
                    display_name=display_name,
                    api_name=api_name,
                    image_field=img_field,
                    source_url=img_url,
                    existing_entry=prev,
                    force=force,
                    extra=extra,
                ): (kind, entity_id)
                for kind, entity_id, display_name, api_name, img_field, img_url, prev, extra in all_jobs
            }
            for future in as_completed(futures):
                kind, entity_id = futures[future]
                entry = future.result()
                if kind == 'hero':
                    heroes_out[str(entity_id)] = entry
                else:
                    items_out[str(entity_id)] = entry

        heroes_sorted = {str(hid): heroes_out[str(hid)] for hid in hero_ids}
        items_sorted = {str(iid): items_out[str(iid)] for iid in item_ids}

        manifest = {
            'schema_version': '1.0',
            'generated_at_utc': utc_now_iso(),
            'sources': {
                'heroes_metadata_url': HEROES_METADATA_URL,
                'items_metadata_url': ITEMS_METADATA_URL,
                'local_heroes_catalog': 'models/heroes.json',
                'local_items_catalog': 'live-v2/catalog/items.json',
            },
            'provenance_note': PROVENANCE_NOTE,
            'rights_note': RIGHTS_NOTE,
            'summary': {
                'heroes_total': len(heroes_sorted),
                'heroes_cached': sum(1 for v in heroes_sorted.values() if v['status'] == 'cached'),
                'heroes_unavailable': sum(1 for v in heroes_sorted.values() if v['status'] == 'unavailable'),
                'heroes_error': sum(1 for v in heroes_sorted.values() if v['status'] == 'error'),
                'items_total': len(items_sorted),
                'items_cached': sum(1 for v in items_sorted.values() if v['status'] == 'cached'),
                'items_unavailable': sum(1 for v in items_sorted.values() if v['status'] == 'unavailable'),
                'items_error': sum(1 for v in items_sorted.values() if v['status'] == 'error'),
                'total_cached_bytes': sum(
                    int(v['bytes'] or 0)
                    for collection in (heroes_sorted, items_sorted)
                    for v in collection.values()
                    if v['status'] == 'cached'
                ),
            },
            'heroes': heroes_sorted,
            'items': items_sorted,
        }
        encoded = (json.dumps(manifest, indent=2, ensure_ascii=False) + '\n').encode('utf-8')
        _atomic_write_bytes(self.manifest_path, encoded)
        return manifest


def load_verified_asset_manifest(
    assets_root: Path | str = DEFAULT_ASSETS_ROOT,
    manifest_path: Path | str | None = None,
    resolve_fn=None,
) -> dict[str, Any]:
    """Load the local game-asset manifest for ``GET /api/asset-manifest``.

    Verifies that every advertised ``local_filename`` actually exists inside ``assets_root``
    (never emits remote URLs or broken local paths to the frontend).
    """
    root = Path(assets_root)
    mpath = Path(manifest_path) if manifest_path is not None else (root / 'game-asset-manifest.json')
    if not mpath.is_file():
        return {
            'available': False,
            'generated_at_utc': None,
            'reason': 'Local hero/item asset manifest has not been generated yet. Fallback labels active.',
            'heroes': {},
            'items': {},
        }
    try:
        raw = json.loads(mpath.read_bytes())
    except (OSError, ValueError) as error:
        return {
            'available': False,
            'generated_at_utc': None,
            'reason': f'Could not read local game-asset manifest: {error}',
            'heroes': {},
            'items': {},
        }
    if not isinstance(raw, dict):
        return {
            'available': False,
            'generated_at_utc': None,
            'reason': 'Invalid game-asset manifest format.',
            'heroes': {},
            'items': {},
        }

    def _filter_collection(entries: Any) -> dict[str, dict[str, Any]]:
        if not isinstance(entries, dict):
            return {}
        verified: dict[str, dict[str, Any]] = {}
        for key, item in entries.items():
            if not isinstance(item, dict):
                continue
            filename = item.get('local_filename')
            if not isinstance(filename, str) or not filename:
                continue
            asset_path = f'/assets/{filename}'
            if resolve_fn is not None:
                if resolve_fn(root, asset_path) is None:
                    continue
            else:
                candidate = root / filename
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                if candidate.resolve().parent != root.resolve():
                    continue
            verified[str(key)] = {
                'id': item.get('id'),
                'display_name': item.get('display_name'),
                'local_filename': filename,
                'asset_path': asset_path,
                'slot_type': item.get('slot_type'),
                'item_tier': item.get('item_tier'),
            }
        return verified

    heroes = _filter_collection(raw.get('heroes'))
    items = _filter_collection(raw.get('items'))
    return {
        'available': bool(heroes or items),
        'generated_at_utc': raw.get('generated_at_utc'),
        'reason': None if (heroes or items) else 'No cached local hero or item assets found on disk.',
        'heroes_cached': len(heroes),
        'items_cached': len(items),
        'heroes': heroes,
        'items': items,
    }
