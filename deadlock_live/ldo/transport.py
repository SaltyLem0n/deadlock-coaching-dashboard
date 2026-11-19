"""Experiment-scoped bounded transport.

Every network request of this experiment goes through the existing durable
``deadlock_live.v2.budget`` ledger (never reset). On top of the global
20,000,000,000-byte cap this module enforces the experiment's own
2,000,000,000-byte subcap, measured from a starting ledger snapshot that is
recorded once and never rewritten.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deadlock_live.v2.budget import (
    HARD_CAP_BYTES,
    BoundedHttpClient,
    BudgetExceededError,
    BudgetLedger,
    BudgetReservation,
    atomic_write_json,
    utc_now,
)

from . import LIVE_V2_ROOT, VERSION_DIR

EXPERIMENT_SUBCAP_BYTES: int = 2_000_000_000
SUBCAP_FILE: Path = VERSION_DIR / "budget" / "subcap_snapshot.json"


@dataclass(frozen=True)
class SubcapSnapshot:
    """Immutable record of the ledger state when this experiment started."""

    start_total_downloaded_bytes: int
    start_active_reserved_bytes: int
    subcap_bytes: int
    recorded_at_utc: str

    @property
    def start_committed_bytes(self) -> int:
        return self.start_total_downloaded_bytes + self.start_active_reserved_bytes

    def to_dict(self) -> dict[str, Any]:
        return {
            "start_total_downloaded_bytes": self.start_total_downloaded_bytes,
            "start_active_reserved_bytes": self.start_active_reserved_bytes,
            "subcap_bytes": self.subcap_bytes,
            "global_hard_cap_bytes": HARD_CAP_BYTES,
            "recorded_at_utc": self.recorded_at_utc,
            "note": (
                "Experiment subcap measured from this snapshot of the durable live-v2 ledger. "
                "The ledger itself is never reset; this file must never be rewritten."
            ),
        }

    @classmethod
    def load_or_create(cls, ledger: BudgetLedger, path: Path = SUBCAP_FILE) -> "SubcapSnapshot":
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(
                start_total_downloaded_bytes=int(raw["start_total_downloaded_bytes"]),
                start_active_reserved_bytes=int(raw["start_active_reserved_bytes"]),
                subcap_bytes=int(raw["subcap_bytes"]),
                recorded_at_utc=str(raw["recorded_at_utc"]),
            )
        snap = cls(
            start_total_downloaded_bytes=ledger.total_downloaded_bytes,
            start_active_reserved_bytes=ledger.active_reserved_bytes,
            subcap_bytes=EXPERIMENT_SUBCAP_BYTES,
            recorded_at_utc=utc_now(),
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, snap.to_dict())
        return snap


class SubcapBudgetLedger(BudgetLedger):
    """BudgetLedger that additionally refuses reservations beyond the experiment subcap.

    ``reserve`` is the single choke point used by both ``request_bytes`` and
    ``stream_sse`` in ``BoundedHttpClient``, so clamping here bounds every
    request, retry, probe and SSE read of this experiment.
    """

    def __init__(self, ledger_dir: Path | str, snapshot: SubcapSnapshot | None = None, **kwargs: Any):
        super().__init__(ledger_dir, **kwargs)
        self.snapshot = snapshot or SubcapSnapshot.load_or_create(self)

    def experiment_used_bytes(self) -> int:
        """Bytes committed (downloaded + reserved) since the snapshot."""
        committed = self.total_downloaded_bytes + self.active_reserved_bytes
        return max(0, committed - self.snapshot.start_committed_bytes)

    def experiment_remaining_bytes(self) -> int:
        return max(0, self.snapshot.subcap_bytes - self.experiment_used_bytes())

    def reserve(self, *, category: str, url: str, requested_bytes: int, min_bytes: int = 1) -> BudgetReservation:
        with self._file_lock:
            remaining = self.experiment_remaining_bytes()
            if remaining < max(1, int(min_bytes)):
                raise BudgetExceededError(
                    f"Experiment subcap exhausted: used={self.experiment_used_bytes():,} of "
                    f"{self.snapshot.subcap_bytes:,} since snapshot",
                    used_bytes=self.total_downloaded_bytes,
                    reserved_bytes=self.active_reserved_bytes,
                    cap_bytes=self.snapshot.start_committed_bytes + self.snapshot.subcap_bytes,
                    attempted_bytes=int(requested_bytes),
                )
            granted_request = min(int(requested_bytes), remaining)
            return super().reserve(
                category=category, url=url, requested_bytes=granted_request, min_bytes=min_bytes
            )

    def experiment_summary(self) -> dict[str, Any]:
        return {
            "snapshot": self.snapshot.to_dict(),
            "experiment_used_bytes": self.experiment_used_bytes(),
            "experiment_remaining_bytes": self.experiment_remaining_bytes(),
            "global": self.summary(),
        }


def make_experiment_client(*, max_concurrent: int = 1, live_v2_root: Path = LIVE_V2_ROOT) -> BoundedHttpClient:
    """Build the canonical bounded client (shared live-v2 ledger/cache + experiment subcap)."""
    ledger = SubcapBudgetLedger(live_v2_root / "budget")
    return BoundedHttpClient(live_v2_root=live_v2_root, ledger=ledger, max_concurrent=max_concurrent)
