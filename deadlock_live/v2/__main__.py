"""Module execution hook for ``python -m deadlock_live.v2``."""

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
