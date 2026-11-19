"""Check the live feature adapter against all 3,000 refined ICT 324 rows."""
import json
import sys
from pathlib import Path

import pandas as pd

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from deadlock_live.research import DEFAULT_RESEARCH, ResearchModels
from deadlock_live.state import feature_row


def verify(research=DEFAULT_RESEARCH):
    sys.path.insert(0, str(Path(research)/'data-study/final-comparison'))
    from final_data import development_data, test_data
    development, development_traces, _ = development_data()
    testing, test_traces, _ = test_data(set(development['match_id']))
    traces = pd.concat([development_traces, test_traces], ignore_index=True)
    expected = pd.read_csv(Path(research)/'data-study/final-comparison/clean_matches.csv', float_precision='round_trip')
    expected = expected.set_index(['match_id','cutoff_seconds'])
    checked, cells = 0, 0
    for (match_id, cutoff), group in traces.groupby(['match_id','cutoff_seconds']):
        players, previous = [], []
        times = set(group['earlier_seconds'].dropna())
        if len(times) > 1:
            raise ValueError('Historical source does not use a common prior frame')
        for row in group.to_dict('records'):
            player = {'slot': int(row['player_slot']), 'team': 2 if row['side']=='team_a' else 3,
                      **{field:int(row[field]) for field in ('souls','kills','deaths','assists')}}
            players.append(player)
            previous.append({**player, 'souls':int(row['earlier_souls'])})
        snapshot = {'observed_seconds':int(cutoff), 'players':players}
        earlier = {'observed_seconds':int(next(iter(times))), 'players':previous} if times else None
        actual = feature_row(snapshot, earlier)
        reference = expected.loc[(match_id,cutoff)]
        for column, value in actual.items():
            gold = reference[column]
            if pd.isna(gold) and value is None:
                continue
            if value is None or abs(value-float(gold)) > 1e-8:
                raise AssertionError(f'Feature mismatch: {match_id}/{cutoff}/{column}: {value} vs {gold}')
            cells += 1
        checked += 1
    result = {'research_rows_checked':checked, 'feature_values_checked':cells,
              'matches':len(set(traces['match_id'])), 'all_features_match':True,
              'model_parity':ResearchModels().manifest['verification']}
    target = PROJECT/'validation/research-parity.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(result,indent=2)+'\n')
    return result


if __name__ == '__main__':
    print(json.dumps(verify(),indent=2))
