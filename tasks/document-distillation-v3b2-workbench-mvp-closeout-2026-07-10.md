# Document Distillation v3b-2 Workbench MVP Closeout

- Date: 2026-07-10
- Branch: `codex/document-distillation-v3b2-workbench-mvp`
- Scope: build-phase document distillation operator API + minimal admin workbench UI.

## Completed

- Added an authenticated admin API wrapper for the document distillation operator.
- Replaced client-supplied filesystem paths with `run_id` resolution under a fixed workbench root.
- Added path traversal, absolute path, `..`, `.`, and symlink-escape rejection tests.
- Git-ignored the complete `storage/document-distillation-workbench/` root so real source packets cannot be staged by `git add -A`.
- Replaced status exception text with stable error codes that do not expose server paths.
- Standardized missing `collection_id` responses on `400 collection_id_required`.
- Added a compact admin workbench page at `/document-distillation`.
- Added one-primary-action frontend state logic and a regression test that the page declares exactly one primary action.
- Added action-specific completion messages that distinguish local file writes, database dry-runs, and read-only queries.
- Added frontend API client functions for prepare, seal, parse, review-pack, validate, import-staging, apply-review, and approved source-grounding query.
- Added sidebar navigation entry `文档蒸馏`.

## Verification

- `PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest backend.tests.unit.test_document_distillation_api -v`
- `PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m py_compile backend/app/api/v1/document_distillation.py backend/app/services/document_distillation_operator.py backend/app/main.py`
- `cd frontend && npx tsx src/lib/document-distillation-workbench.test.ts`
- `./frontend/node_modules/.bin/tsc -p frontend/tsconfig.json --noEmit --pretty false`
- `cd frontend && npm run build`
- `git diff --check`

## Broader Run Status

`broader_run_status=blocked_by_source_clearance`

The code path now supports non-PPI runs through the same operator API/UI, but this clean worktree does not contain reusable local-only real-run source packets. The prior local-only directories are intentionally not tracked and were not copied into this branch. Do not claim additional cross-document generality from this closeout.

## Does Not Prove

- Raw PDF/OCR/MinerU ingestion.
- Automatic model invocation.
- Bulk document throughput.
- Runtime hospital usage.
- Rule publication or hard-finding consumption.
- Clinical signoff.
