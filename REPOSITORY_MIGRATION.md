# Two-course repository migration

Implementation owner: **Codex**, following the user's execution override of the earlier Agy prompt, 19 November 2026. Codex performs implementation and a separately coded numerical/provenance review; this is not an independent human review. The approved shared location is `D:\SCHOOL DOCs\Deadlock Shared`.

## Source-to-destination map, recorded before migration

| Original | Intended canonical location | Preservation rule |
|---|---|---|
| ICT324 `website/.git` | ICT324 project root `.git` | Retain HEAD/history/remote, make a reversible metadata backup first |
| ICT324 website's tracked static files | Same relative filenames at ICT324 project root | Copy/hash-check every tracked file; public paths stay identical |
| ICT324 `website/` contents | Existing local compatibility snapshot, excluded from Git | Keep old local paths working; README identifies root as authoritative |
| ICT324 research source, notebook, reports | Existing locations within ICT324 project root | Preserve all frozen bytes, selectively track source/small evidence |
| ICT336 dashboard | Existing canonical project root, with new `.git` | Preserve app paths, ignore bulk data before adding files |
| Legacy large histories | Existing local locations registered by manifest | Avoid duplicating 28+ GB of existing histories |
| New browser parts and derived versions | `D:\SCHOOL DOCs\Deadlock Shared` | Explicit versions, receipts, checksums, 20 GB accounting |

The ICT324 root will retain the exact static filenames formerly at the website repository root, preserving the published Pages paths without changing publication configuration. Its old `website` directory is an ignored compatibility snapshot, not another Git checkout. Research originals remain in place; no frozen source needs path edits. Both course repositories will identify their canonical notebooks and explicitly version their shared model exports.

The existing ICT324 Pages configuration is preserved. ICT336 remains local; repository creation/sync does not enable hosting. No force push, default-branch rewrite, history deletion, new public app deployment or automatic candidate activation is part of this migration.

## Verification gates

- Baseline: `D:\SCHOOL DOCs\Deadlock Shared\manifests\reorganization-20261119-baseline.json`.
- Every previously tracked website file keeps its bytes and relative URL before research documentation additions.
- All 22 protected artifacts, frozen LDO-v1 predictions/protocol/results and the active model pointer stay unchanged.
- Only one first-party `.git` per course remains; third-party parser source is a dependency.
- Staged file-size/secret/identifier audit passes before a commit or remote push.
- Original 600 checkpoint predictions and local recorded-mode behavior pass before declaring migration complete.

Status: implementation in progress. Consult `CODEX_EXECUTION_STATUS.md` for actual receipts, not this planned mapping alone.
