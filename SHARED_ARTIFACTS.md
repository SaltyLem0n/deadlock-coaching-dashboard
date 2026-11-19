# Shared data and models

Canonical repositories:

- ICT324 research: `D:\SCHOOL DOCs\ICT 324\Deadlock Project`, retaining `SaltyLem0n/deadlock-early-game` history and public website paths.
- ICT336 application/research extensions: this project root. The application remains local on `127.0.0.1`; no public deployment is enabled.

Shared local store: **`D:\SCHOOL DOCs\Deadlock Shared`**. `shared-config.json` declares exact model versions; `.env.example` documents process environment overrides. No implicit mutable `latest` model is used. Both projects independently verify each export's content hashes before loading. Restore exports from local backup on a fresh machine, then set `DEADLOCK_SHARED_ROOT`; raw datasets and model binaries are deliberately absent from GitHub.

`scripts/manage_shared.py` copies the existing frozen ICT324 checkpoints and ICT336 12-minute comeback bundle without refitting. It refuses to overwrite an existing version with different bytes. The app uses those byte-identical shared exports for its original checkpoint/comeback models. The continuous live-v2 active pointer and candidate status remain unchanged. Legacy JSON histories are registered by manifest at their old paths to avoid duplicating over28GB; registration does not claim every history's content was rehashed.

## Acquisition and storage

Browser Parquet downloads go in `downloads/`; immutable cleaned dataset versions in `datasets/`; exported model versions in `models/`; receipts/checksums/budgets in `manifests/`. `deadlock_live.shared.BrowserBudget` reserves each attempt and charges its full allowance, including failures, while preserving the existing API ledger. It reconciles API usage plus browser allowances against20GB and checks new workspace size before new transfers. Browser-internal retransmissions are not independently visible; this is conservative reservation accounting, not packet measurement.

The new-data footprint (raw, derived and query spill) must also remain within20GB. Reserve processing headroom, cap DuckDB memory/temp size, warn at80%, and stop before requesting more capacity. External browser Downloads copies and migration backups are additional bytes and must be inventoried until deliberately archived/removed; no unapproved deletion is used to create space.

## Backups

Back up the shared store to a separate disk/location chosen by the owner. Copy immutable version folders plus their manifests and compare hashes before considering the backup usable. Git contains code, protocols, split IDs and small evidence; ignoring data does not make Git a data backup. Do not add a cloud service or transmit bulk datasets as an incidental part of backup documentation.
