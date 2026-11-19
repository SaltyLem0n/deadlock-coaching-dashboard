"""Conservatively include generated evidence outside Shared in the20GB disk cap."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from deadlock_live.shared import BrowserBudget,atomic_json,root_bytes


def account(root=ROOT,budget=None,growth_allowance=64_000_000):
    root=Path(root).resolve();budget=budget or BrowserBudget()
    targets=[root/'experiments/browser-bulk',root/'validation',
             root/'ICT336 Deadlock Code and Evidence.ipynb',root/'.git']
    sizes={str(p):root_bytes(p) if p.is_dir() else p.stat().st_size if p.is_file() else 0 for p in targets}
    with budget.locked():
        state=budget.read()
        baseline=state.setdefault('migration_base_bytes',state['migration_extra_bytes'])
        state['external_workspace_snapshot']={'at_utc':datetime.now(timezone.utc).isoformat(),
            'paths_and_bytes':sizes,'growth_allowance_bytes':growth_allowance,
            'scope':'whole named evidence/Git paths are conservatively charged, including preexisting small evidence; legacy raw histories remain registered in place',
            'baseline_migration_bytes':baseline}
        state['migration_extra_bytes']=baseline+sum(sizes.values())+growth_allowance
        state['migration_extra_note']='Original verified migration copies/backups plus separately inventoried external evidence/Git files and small-output growth allowance; Shared contents and external browser copies are counted dynamically.'
        atomic_json(budget.file,state)
    return {'external_accounting':state['external_workspace_snapshot'],'status':budget.status()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output');args=parser.parse_args()
    result=account()
    if args.output:atomic_json(args.output,result)
    print(json.dumps(result,indent=2))
