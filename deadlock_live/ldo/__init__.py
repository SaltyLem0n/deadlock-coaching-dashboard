"""Late-game death x defensive-objective research package (isolated, versioned).

This package is deliberately separate from the frozen ``deadlock_live.v2`` model,
training, historical and decoding modules. It only *imports* them; it never
edits them. All artifacts are written under
``experiments/late-game-death-objectives/``.
"""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parents[2]
EXPERIMENT_ROOT: Path = PROJECT_ROOT / "experiments" / "late-game-death-objectives"
EXPERIMENT_VERSION: str = "ldo-v1"
VERSION_DIR: Path = EXPERIMENT_ROOT / EXPERIMENT_VERSION
LIVE_V2_ROOT: Path = PROJECT_ROOT / "live-v2"

__all__ = ["PROJECT_ROOT", "EXPERIMENT_ROOT", "EXPERIMENT_VERSION", "VERSION_DIR", "LIVE_V2_ROOT"]
