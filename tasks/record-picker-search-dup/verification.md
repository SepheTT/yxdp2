# Record picker search/duplicate investigation — 2026-11-06

Branch: `fix/record-picker-search-dup`. Base: `4ce325a99add9306c68ad40b107e32f281bdbb12`.

Goal: searches replace the visible list; stale responses cannot change the latest
query's rows, error, loading or counts; explicit paging appends unique
`encounter_id`s in chat and replaces pages in the run picker. Verify both entry
points in React StrictMode. Preserve distinct encounters and exact versions.

## Actual reported root cause

The reported MC035 duplication is already present in stored encounters, not an
effect replay or request race. `backend/app/api/v1/patient_records.py:379-382`
returns distinct database rows; `PatientRecordPicker.tsx:43` renders each by
`encounter_id`.

Read-only calls to the current branch's list handler against the existing local
database reproduced the exact reported order:

| Query | API total / rows | Distinct encounter IDs | Medical record numbers in response order |
| --- | --- | --- | --- |
| MC035 | 8 / 8 | 8 | MC03523, MC03546, MC03571, MC03522, MC03523, MC03546, MC03571, MC03522 |
| MC0354 | 2 / 2 | 2 | MC03546, MC03546 |

For each of the four medical record numbers, the two encounters have the same
uploader, hospital, source, encounter time and file SHA-256, different creation
times, one active version each, and no merge. Across the eight versions there
are four distinct 64-character file hashes. This is evidence of repeated stored
imports; the creation path that produced them has not been established.

The SQL and handler checks used a transaction with
`default_transaction_read_only=on`, verified `SHOW transaction_read_only=on`, a
5-second SQL statement timeout, and rollback. Application imports ran with
`YXDP2_TEST_MODE=1`; `_load_env_file` was replaced with a function that raises
before calling the handler. Only aggregate metadata and the user-supplied
medical record numbers were printed. No environment files or secret values
were read or printed. No existing service or production data was changed.

Deduplicating by encounter ID cannot turn these eight distinct IDs into four.
This patch deliberately retains distinct IDs, including when their medical
record numbers match. A scope question about investigating repeated imports
was raised; no data cleanup or identity-policy change was assumed.

## Frontend fixes within the requested scope

- `useEncounterPage.ts:27-30`: apply the encounter-ID map to replacement responses
  as well as appended pages. Previously only the append branch deduplicated.
  Search/page-zero responses omit previous rows; only append mode on later pages
  includes them. The existing request epoch and cleanup remain unchanged.
- `PatientRecordPicker.tsx:48`: determine whether another page exists from the
  requested page offset and server total, not the number of unique rendered
  rows. Overlap between pages must not leave an endless load-more button.
- `RecordPicker` already uses the shared hook in replacement mode. No separate
  runtime, component rewrite, backend or database change is needed.

## Regression evidence and validation

Before the patch, the existing `test:record-picker` suite passed **30/30**.
With the added tests and before production changes, the paging DOM file had
**18 passed / 5 failed / 23 total**: search-response ID duplication failed in
both entry points with and without StrictMode (four failures), and overlapping
pages left the load-more button visible (one failure). The stale-response tests
already passed, disproving an epoch-guard failure for the tested ordering.

After the final production and test changes:

- `cd frontend && npm run test:record-picker`: **42 passed / 0 failed / 0 skipped**,
  including **12 new cases**. The paging DOM file contributes **23** tests.
  Coverage includes search after paging, duplicate IDs within a search response,
  StrictMode, rapid input within the debounce window, three concurrent searches
  resolved out of order, stale errors/loading/counts, late load-more after a new
  search, overlapping pages, and distinct IDs sharing a medical record number.
- `cd frontend && npm run test:run-ui-batch2`: exit **0**, all **7** test commands
  passed (including **18/18** Node test cases plus the script-style assertions).
- `cd frontend && npm run test:patient-records`: exit **0**, all **27** test commands
  passed (including **97/97** Node test cases plus the script-style assertions).
  These suites overlap; these counts are not summed as unique tests.
- `cd frontend && ./node_modules/.bin/tsc --noEmit --incremental false`: exit **0**.
- `git diff --check`: passed.

The existing Radix AlertDialogOverlay ref warning remains in RunEntry's test;
there are no duplicate encounter-key warnings after the fix.

Dependencies were resolved through an ignored worktree-local `node_modules`
symlink to the existing main-checkout dependencies. The main checkout was read
only; no install, build, process stop/restart, push or browser activation ran.

## Commit handoff

`git add` failed with `Operation not permitted` while trying to create
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-picker2/index.lock`.
No files were staged and no commit was created. The filesystem sandbox does not
permit writing that external Git metadata directory.

Run `bash tasks/record-picker-search-dup/finish-commit.sh` when Git metadata is
writable. It checks the branch/base and unrelated staged files, stages only the
five task files, commits with the required final Claude-Session line, and never
pushes. `bash -n` syntax validation passed.

Now: frontend invariants and regression coverage are READY. The reported live
MC035 eight-to-four reduction is NOT READY: those are distinct stored encounters
and remain unchanged. Later: establish the repeated-import creation path and
agree its identity/cleanup semantics. Not needed: new services, model changes,
process restarts, broad refactors or deduplication by medical record number.
