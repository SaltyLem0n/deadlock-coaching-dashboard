"""Export one real held-out ICT 324 match without account IDs for playback testing."""
import json
import argparse
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from deadlock_live.research import DEFAULT_RESEARCH


def build_example(research_path=DEFAULT_RESEARCH, match_id=139032895):
    folder = Path(research_path) / 'data-study' / 'final-comparison'
    manifest = json.loads((folder / 'source_manifest.json').read_bytes())
    receipt = next(r for r in manifest['batches'] if match_id in r['match_ids'])
    records = json.loads((folder / 'raw' / receipt['file']).read_bytes())
    match = next(m for m in records if m['match_id'] == match_id)
    times = sorted(set.intersection(*[{r['time_stamp_s'] for r in p['stats']} for p in match['players']]))
    snapshots = []
    for seconds in times:
        if seconds > 1200:
            continue
        players = []
        for player in match['players']:
            row = next(r for r in player['stats'] if r['time_stamp_s'] == seconds)
            players.append({'slot': player['player_slot'], 'hero_id': player['hero_id'],
                            'team': 2 if player['team'] == 'Team0' else 3,
                            'souls': row['net_worth'], 'kills': row['kills'],
                            'deaths': row['deaths'], 'assists': row['assists']})
        snapshots.append({'observed_seconds': seconds, 'players': players})
    target = PROJECT / 'examples' / 'research-match.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps({'match_id': match_id, 'source': 'Completed ICT 324 held-out research match',
                                  'source_receipt_sha256': receipt['sha256'], 'snapshots': snapshots}, indent=2) + '\n')
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--research-path', type=Path, default=DEFAULT_RESEARCH)
    parser.add_argument('--match', type=int, default=139032895)
    args = parser.parse_args()
    print(build_example(args.research_path, args.match))
