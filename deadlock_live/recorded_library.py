"""Random offline demos drawn from saved development IDs, never final-test IDs."""
import json
from pathlib import Path
import random
import threading

from .api import PROJECT


class RecordedMatchLibrary:
    def __init__(self, root=PROJECT, rng=None):
        self.root = Path(root)
        self.rng = rng or random.SystemRandom()
        self.lock = threading.RLock()
        self._paths = None
        self._bag = []
        self._last = None

    def _load(self):
        if self._paths is not None:
            return
        self._paths = {}
        try:
            protocol = json.loads((self.root / 'live-v2/models/live-v2-20261119-ranked500/frozen_protocol.json').read_bytes())
            splits = protocol['split_manifest']['splits']
            dev = set().union(*(set(splits[k]) for k in ('fit', 'tune', 'calibrate')))
            dev -= set(splits['test'])
            manifest = json.loads((self.root / 'live-v2/cohort-500/cohort_manifest.json').read_bytes())
            directory = (self.root / 'live-v2/cohort-500/matches').resolve()
            for row in manifest['matches']:
                mid = row.get('match_id')
                if type(mid) is not int or mid not in dev or row.get('duration_s', 0) <= 1200 or row.get('sample_count', 0) <= 0:
                    continue
                path = directory / f'{mid}.json'
                if path.is_file() and path.resolve().parent == directory:
                    self._paths[mid] = path
        except (OSError, ValueError, KeyError, TypeError):
            self._paths = {}

    def snapshot(self):
        with self.lock:
            self._load()
            return {'available': bool(self._paths), 'count': len(self._paths),
                    'source': 'saved_development',
                    'message': ('Saved development games over 20 minutes. Demonstrations, not an accuracy test.'
                                if self._paths else 'No eligible saved development recordings are available.')}

    def draw(self, exclude_match_id=None):
        with self.lock:
            self._load()
            if not self._paths:
                raise ValueError('No eligible saved recordings are available. Try either fixed demo instead.')
            while True:
                eligible = set(self._paths) - {exclude_match_id}
                if not eligible:
                    eligible = set(self._paths)
                if len(eligible) > 1:
                    eligible.discard(self._last)
                if not self._bag:
                    self._bag = list(self._paths)
                    self.rng.shuffle(self._bag)
                mid = self._bag.pop()
                if mid not in eligible:
                    continue
                if not self._paths[mid].is_file():
                    del self._paths[mid]
                    self._bag = [x for x in self._bag if x in self._paths]
                    if not self._paths:
                        raise ValueError('Saved recordings are no longer available. Try either fixed demo instead.')
                    continue
                self._last = mid
                return self._paths[mid]
