"""Compatibility entry point; prefer `python -m deadlock_live watch MATCH_ID`."""
import sys
from deadlock_live.__main__ import main

if __name__ == '__main__':
    sys.argv.insert(1, 'watch')
    main()
