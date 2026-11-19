"""Validate a predeclared source pool without opening any final outcome files."""
from pathlib import Path
from urllib.parse import urlparse

from deadlock_live.bulk.protocol import timestamp


def final_selection(plan, lower, upper):
    if timestamp(lower) >= timestamp(upper):
        raise ValueError('Final match-start window must have positive width')
    for name,value in [('minimum_start_utc',lower),('maximum_start_exclusive_utc',upper)]:
        if plan.get(name) is not None and timestamp(plan[name])!=timestamp(value):
            raise ValueError('Source-selection date window differs from training arguments')
    parts = plan.get('parts', [])
    if not parts or not any(p.get('tier') == 'primary' for p in parts):
        raise ValueError('Final selection needs an ordered primary source pool')
    names = set()
    fallback_seen = False
    for part in parts:
        source = urlparse(part['source_url'])
        if (source.scheme != 'https' or source.netloc != 'data.deadlock-api.com'
                or not source.path.startswith('/v1/tables/match_player/')
                or Path(source.path).name != part['file'] or part['file'] in names):
            raise ValueError('Invalid or repeated official final source')
        names.add(part['file'])
        if part.get('tier') == 'fallback':
            fallback_seen = True
        elif part.get('tier') != 'primary' or fallback_seen:
            raise ValueError('Primary files must precede ordered fallback files')
    return {**plan, 'minimum_start_utc': lower, 'maximum_start_exclusive_utc': upper,
            'acquisition_rule': 'Acquire all primary files after freeze, then only the next fallback file if eligible game/date support is insufficient. No model scores may guide file selection.',
            'sampling': {'maximum_games': 1200, 'per_utc_start_day_cap': 150,
                         'minimum_games': 1000, 'minimum_utc_start_dates': 7}}


def check_source_prefix(names, plan):
    """One fixed primary batch, followed by an ordered support-only extension."""
    order = [p['file'] for p in plan['parts']]
    supplied = set(names)
    primary_count = sum(p['tier'] == 'primary' for p in plan['parts'])
    if len(supplied) != len(names) or len(supplied) < primary_count:
        raise ValueError('Final input must contain the full primary source batch')
    if supplied != set(order[:len(supplied)]):
        raise ValueError('Final files do not follow the predeclared source order')
