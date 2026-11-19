"""Restore the existing frozen continuous runtime on a fresh checkout, without activation changes."""
from pathlib import Path
import shutil
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from deadlock_live.shared import verify_export,sha256


def main():
    source,manifest=verify_export('ict336-live-v2-ranked500-v1')
    target=ROOT/'live-v2/models/live-v2-20261119-ranked500'
    target.mkdir(parents=True,exist_ok=True)
    copied=0
    for name,expected in manifest['sha256'].items():
        destination=target/name
        if destination.exists():
            if sha256(destination)!=expected:raise ValueError('Existing runtime differs: '+name)
        else:
            shutil.copy2(source/name,destination);copied+=1
            assert sha256(destination)==expected
    print(f'Verified frozen runtime; restored {copied} missing files; active-model.json unchanged.')


if __name__=='__main__':main()
