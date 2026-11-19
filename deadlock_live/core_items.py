"""Coach-defined core-item milestone catalog, validation, and pure evaluation."""
import json
import math
import re
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DEFAULT_ITEM_CATALOG_PATH = PROJECT / 'live-v2' / 'catalog' / 'items.json'

MAX_MILESTONES_PER_HERO = 12
MAX_SLOTS_PER_UPDATE = 12
MAX_DEADLINE_SECONDS = 14400.0  # 240:00 upper sanity bound

CORE_ITEMS_EPISTEMIC_NOTE = (
    'Saving unspent souls is not ownership; item counts and milestones do not imply '
    'automatic power spikes or fixed win-rate changes.'
)

_MMSS_RE = re.compile(r'^\s*(\d{1,3}):([0-5]\d)\s*$')


def _finite_nonneg(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    if not math.isfinite(val) or val < 0:
        return None
    return int(val) if val.is_integer() else val


def parse_deadline_mmss(text):
    """Parse an optional ``mm:ss`` string into non-negative seconds, or ``None`` if blank."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValueError('Deadline must be a mm:ss string or blank.')
    stripped = text.strip()
    if not stripped:
        return None
    match = _MMSS_RE.match(stripped)
    if not match:
        raise ValueError(f'Invalid deadline "{text}": expected mm:ss (for example 11:30) or blank.')
    minutes = int(match.group(1))
    seconds = int(match.group(2))
    total = minutes * 60 + seconds
    if total > MAX_DEADLINE_SECONDS:
        raise ValueError('Deadline exceeds maximum supported match duration.')
    return total


def format_deadline_mmss(seconds):
    """Format non-negative seconds as ``mm:ss``, or ``None`` when absent."""
    val = _finite_nonneg(seconds)
    if val is None:
        return None
    total = int(round(val))
    return f'{total // 60}:{total % 60:02d}'


def _normalize_catalog_record(record):
    """Return a minimal verified shop-upgrade dict, or ``None`` if not a shop upgrade."""
    if not isinstance(record, dict):
        return None
    if str(record.get('type', '')).strip().lower() != 'upgrade':
        return None
    if record.get('disabled') is True or record.get('shopable') is False:
        return None

    item_id = record.get('id')
    if type(item_id) is not int or item_id <= 0:
        return None
    name = record.get('name')
    if not isinstance(name, str) or not name.strip():
        return None

    cost = _finite_nonneg(record.get('cost'))
    # When `shopable` is omitted, require a positive cost so internal/unbuyable records stay out.
    if record.get('shopable') is not True and (cost is None or cost <= 0):
        return None

    raw_tier = record.get('item_tier')
    item_tier = raw_tier if type(raw_tier) is int and raw_tier > 0 else None

    raw_slot = record.get('item_slot_type') or record.get('slot_type')
    slot_type = raw_slot.strip().lower() if isinstance(raw_slot, str) and raw_slot.strip() else None

    raw_components = record.get('component_items')
    components = (
        [cid for cid in raw_components if type(cid) is int and cid > 0]
        if isinstance(raw_components, list)
        else []
    )

    return {
        'id': item_id,
        'name': name.strip(),
        'cost': cost,
        'item_tier': item_tier,
        'slot_type': slot_type,
        'component_items': components,
    }


class ItemCatalog:
    """Read-only loader for the local ``live-v2/catalog/items.json`` artifact.

    Missing or unreadable artifacts produce an explicit unavailable status without
    fabricating choices or making network requests.
    """

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_ITEM_CATALOG_PATH
        self._cache_sig = None
        self._cached = None

    def _load_uncached(self):
        if not self.path.exists():
            return {
                'available': False,
                'status': 'unavailable',
                'reason': 'Item catalog artifact (live-v2/catalog/items.json) is not available yet.',
                'items': [],
                'by_id': {},
                'item_count': 0,
                'source': 'live-v2/catalog/items.json',
            }
        try:
            raw = json.loads(self.path.read_bytes())
        except (OSError, ValueError) as error:
            return {
                'available': False,
                'status': 'unavailable',
                'reason': f'Item catalog artifact could not be read: {error}',
                'items': [],
                'by_id': {},
                'item_count': 0,
                'source': 'live-v2/catalog/items.json',
            }

        records = raw.get('items') if isinstance(raw, dict) else raw
        if not isinstance(records, list):
            return {
                'available': False,
                'status': 'unavailable',
                'reason': 'Item catalog artifact has an invalid format (expected an item list).',
                'items': [],
                'by_id': {},
                'item_count': 0,
                'source': 'live-v2/catalog/items.json',
            }

        by_id = {}
        for rec in records:
            normalized = _normalize_catalog_record(rec)
            if normalized is not None:
                by_id[normalized['id']] = normalized

        if not by_id:
            return {
                'available': False,
                'status': 'unavailable',
                'reason': 'Item catalog artifact contains no verified shop upgrades.',
                'items': [],
                'by_id': {},
                'item_count': 0,
                'source': 'live-v2/catalog/items.json',
            }

        items = sorted(
            by_id.values(),
            key=lambda item: (
                item['item_tier'] if item['item_tier'] is not None else 99,
                item['cost'] if item['cost'] is not None else float('inf'),
                item['name'].lower(),
                item['id'],
            ),
        )
        return {
            'available': True,
            'status': 'available',
            'reason': None,
            'items': items,
            'by_id': by_id,
            'item_count': len(items),
            'source': 'live-v2/catalog/items.json',
        }

    def _state(self):
        try:
            stat = self.path.stat()
            sig = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            sig = None
        if self._cached is None or sig != self._cache_sig:
            self._cached = self._load_uncached()
            self._cache_sig = sig
        return self._cached

    @property
    def available(self):
        return self._state()['available']

    def get_item(self, item_id):
        if type(item_id) is not int:
            return None
        return self._state()['by_id'].get(item_id)

    def has_item(self, item_id):
        return self.get_item(item_id) is not None

    def summary(self):
        state = self._state()
        return {
            'available': state['available'],
            'status': state['status'],
            'reason': state['reason'],
            'item_count': state['item_count'],
            'source': state['source'],
        }

    def payload(self):
        """Return the public ``GET /api/item-catalog`` JSON payload (verified shop upgrades only)."""
        state = self._state()
        return {
            'available': state['available'],
            'status': state['status'],
            'reason': state['reason'],
            'item_count': state['item_count'],
            'source': state['source'],
            'items': [dict(item) for item in state['items']],
        }


def sanitize_core_item_targets(raw_targets, catalog):
    """Validate and normalize one slot's milestone list against the verified catalog.

    Wire format per item: ``{"item_id": <int>, "deadline_s": <number | null>}``.
    """
    if not isinstance(raw_targets, list):
        raise ValueError('Core-item milestones for a player slot must be a list.')
    if len(raw_targets) > MAX_MILESTONES_PER_HERO:
        raise ValueError(f'At most {MAX_MILESTONES_PER_HERO} core-item milestones are allowed per hero.')
    if not raw_targets:
        return []

    if catalog is None or not catalog.available:
        raise ValueError('Item catalog is unavailable; cannot validate target item IDs.')

    cleaned = []
    seen_ids = set()
    for entry in raw_targets:
        if not isinstance(entry, dict):
            raise ValueError('Each core-item milestone must be an object with item_id and optional deadline_s.')
        item_id = entry.get('item_id')
        if type(item_id) is not int or item_id <= 0:
            raise ValueError(f'Invalid core item_id: {item_id!r}.')
        if not catalog.has_item(item_id):
            raise ValueError(f'Unknown or unverified shop item_id: {item_id}.')
        if item_id in seen_ids:
            raise ValueError(f'Duplicate core item_id {item_id} for the same hero.')
        seen_ids.add(item_id)

        raw_deadline = entry.get('deadline_s')
        if raw_deadline is None:
            deadline_s = None
        else:
            deadline_s = _finite_nonneg(raw_deadline)
            if deadline_s is None or deadline_s > MAX_DEADLINE_SECONDS:
                raise ValueError(f'Invalid milestone deadline_s: {raw_deadline!r}.')
        cleaned.append({'item_id': item_id, 'deadline_s': deadline_s})
    return cleaned


def _extract_inventory(player):
    """Return ``(available: bool, owned_set: set[int] | None, owned_list: list[int] | None)``."""
    inv = player.get('inventory') if isinstance(player, dict) else None
    if not isinstance(inv, dict) or inv.get('available') is not True:
        return False, None, None
    raw_ids = inv.get('owned_item_ids')
    if not isinstance(raw_ids, list) or not all(type(item_id) is int and item_id > 0 for item_id in raw_ids):
        return False, None, None
    return True, set(raw_ids), list(raw_ids)


def _extract_unspent_souls(player):
    """Return verified non-negative numeric unspent souls, or ``None`` when unverified."""
    if not isinstance(player, dict):
        return None
    if 'unspent_souls' in player:
        return _finite_nonneg(player.get('unspent_souls'))
    inv = player.get('inventory')
    if isinstance(inv, dict) and inv.get('available') is True and 'unspent_souls' in inv:
        return _finite_nonneg(inv.get('unspent_souls'))
    return None


def _extract_stale(freshness):
    if isinstance(freshness, dict):
        return bool(freshness.get('stale') or freshness.get('historical_only'))
    return bool(freshness)


def _lookup_catalog_item(catalog, item_id):
    if catalog is None:
        return None
    if isinstance(catalog, ItemCatalog):
        return catalog.get_item(item_id)
    if isinstance(catalog, dict):
        return catalog.get(item_id) or catalog.get(str(item_id))
    return None


def evaluate_player_core_items(player, targets, observed_seconds, freshness=None, catalog=None):
    """Pure evaluation of a player's core-item milestones from verified telemetry.

    Rules:
    - Exact target item ID match in ``inventory.owned_item_ids`` only (no component guessing).
    - Missing or unavailable ``inventory`` yields ``unavailable`` even after a deadline.
    - Missing owned item with blank deadline yields ``incomplete``, never ``late``.
    - Missing owned item with ``observed_seconds > deadline_s`` yields ``late``.
    - Saving readiness is reported only when both verified ``unspent_souls`` and catalog ``cost``
      are known; otherwise saving status is ``unknown``.
    - Stale/historical observations are always flagged ``stale=True``.
    """
    inv_available, owned_set, owned_list = _extract_inventory(player)
    unspent = _extract_unspent_souls(player)
    unspent_known = unspent is not None
    is_stale = _extract_stale(freshness)
    obs_val = _finite_nonneg(observed_seconds)

    items_out = []
    counts = {'complete': 0, 'incomplete': 0, 'late': 0, 'unavailable': 0}

    for target in (targets or ()):
        item_id = target['item_id']
        deadline_s = _finite_nonneg(target.get('deadline_s')) if target.get('deadline_s') is not None else None
        cat_item = _lookup_catalog_item(catalog, item_id)
        item_name = cat_item['name'] if cat_item else f'Item {item_id}'
        cost = _finite_nonneg(cat_item.get('cost')) if cat_item and cat_item.get('cost') is not None else None
        price_known = cost is not None

        if not inv_available:
            status = 'unavailable'
        elif item_id in owned_set:
            status = 'complete'
        elif deadline_s is not None and obs_val is not None and obs_val > deadline_s:
            status = 'late'
        else:
            status = 'incomplete'
        counts[status] += 1

        if status == 'complete':
            saving_status = 'owned'
            ready_to_buy = None
            souls_needed = 0
            saving_note = 'Owned in verified inventory.'
        elif not unspent_known or not price_known:
            saving_status = 'unknown'
            ready_to_buy = None
            souls_needed = None
            saving_note = 'Saving readiness unknown (verified unspent souls or catalog price unavailable).'
        else:
            souls_needed = max(0, cost - unspent)
            ready_to_buy = bool(unspent >= cost)
            if ready_to_buy:
                saving_status = 'ready'
                saving_note = (
                    f'Unspent {int(unspent):,} >= {int(cost):,} cost — enough unspent souls to buy, '
                    f'but saving is not ownership.'
                )
            else:
                saving_status = 'saving'
                saving_note = (
                    f'Unspent {int(unspent):,} / {int(cost):,} ({int(souls_needed):,} short) — '
                    f'saving is not ownership.'
                )

        items_out.append({
            'item_id': item_id,
            'name': item_name,
            'cost': cost,
            'price_known': price_known,
            'item_tier': cat_item.get('item_tier') if cat_item else None,
            'slot_type': cat_item.get('slot_type') if cat_item else None,
            'deadline_s': deadline_s,
            'deadline_label': format_deadline_mmss(deadline_s),
            'status': status,
            'stale': is_stale,
            'saving_status': saving_status,
            'ready_to_buy': ready_to_buy,
            'souls_needed': souls_needed,
            'saving_note': saving_note,
        })

    return {
        'inventory_status': 'available' if inv_available else 'unavailable',
        'owned_item_ids': owned_list,
        'unspent_souls': unspent,
        'unspent_known': unspent_known,
        'stale': is_stale,
        'target_count': len(items_out),
        'owned_count': counts['complete'],
        'incomplete_count': counts['incomplete'],
        'late_count': counts['late'],
        'missing_count': counts['incomplete'] + counts['late'],
        'unavailable_count': counts['unavailable'],
        'items': items_out,
        'epistemic_note': CORE_ITEMS_EPISTEMIC_NOTE,
    }


def summarize_team_core_items(roster_evals, freshness=None):
    """Aggregate per-hero milestone evaluations without conflating missing with unavailable."""
    totals = {
        'total_targets': 0,
        'owned_count': 0,
        'incomplete_count': 0,
        'late_count': 0,
        'missing_count': 0,
        'unavailable_count': 0,
        'stale': _extract_stale(freshness),
        'epistemic_note': CORE_ITEMS_EPISTEMIC_NOTE,
    }
    for ev in roster_evals:
        totals['total_targets'] += ev['target_count']
        totals['owned_count'] += ev['owned_count']
        totals['incomplete_count'] += ev['incomplete_count']
        totals['late_count'] += ev['late_count']
        totals['missing_count'] += ev['missing_count']
        totals['unavailable_count'] += ev['unavailable_count']
    return totals
