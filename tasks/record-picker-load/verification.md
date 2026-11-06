# Record picker first-page verification — 2026-11-06

Goal: both pickers display the first page after one encounter-list request, support server search and explicit paging, and retain the exact selected version. No source-QA/model/runtime policy changes. Base: `2548c2472`, branch: `fix/record-picker-load`.

## Root cause and measurements

The live `pharmacy_review` database contains **214 encounters, all 214 active root encounters**. Counted using the endpoint's merge-family/active-version predicate under `default_transaction_read_only=on` and a 15-second SQL statement timeout.

At base `2548c2472`:

- `frontend/src/components/chat/PatientRecordPicker.tsx:22-25`: sequential `limit=200` loop, then one `setEncounters(items)` after every page completes. For 214 records: two requests before any result appears.
- `frontend/src/components/skill-run/RecordPicker.tsx:49-60`: a separate hidden `limit=200` loop collected hospital/source choices. Together with its existing 50-row page, opening the picker eventually made three encounter-list requests for this database. The main page did not await the options loop, but both consumed backend capacity.
- `backend/app/api/v1/patient_records.py:153-160`: `_encounter_view` called the run admission check for every row. `patient_record_facts_storage.py:597` → `current_for_run:532` → `patient_record_structure_storage.py:347`/`:339`/`:25` → `patient_record_snapshots.py:587`. The HIS path reloaded, normalized and validated the full snapshot for a list readiness flag.
- `backend/app/api/v1/patient_records.py:382-395`: extended filters built every encounter view and fetched/decoded every matching encounter's latest report before paging.

Read-only GETs against the existing backend `127.0.0.1:8000`:

| Query | Rows | Elapsed |
| --- | ---: | ---: |
| limit=200, offset=0 | 200 | 13,157.3 ms |
| limit=200, offset=200 | 14 | 245.4 ms |
| limit=50, offset=0 | 50 | 4,531.9 ms |

The actual 200-row list SQL's `EXPLAIN (ANALYZE, BUFFERS)` executed in **5.544 ms** (planning 0.715 ms, sort memory 80 kB). Relevant version/merge indexes already exist. The observed bottleneck is Python list projection/content validation, not missing indexes.

A read-only 50-row cProfile sample took **5.407 s**: 50 `run_ready` calls consumed **5.051 s**; 50 `load_snapshot` calls consumed **4.681 s**; 147,412 `json.loads` calls occurred. This explains why reducing only the browser's page count would leave a slow single page.

## Implementation

- Shared `useEncounterPage`: one 50-row request on open, server `q`, debounced changes, stale-response protection, explicit paging, failed-page retry. Chat appends on “加载更多”; the batch run picker retains previous/next page navigation and cross-page selections.
- Both use `RecordVersionChoices`, with the same active/run-ready restrictions for run materials. The run picker can explicitly pin an older available version; paging retains its ID and version number. Chat binding retains its existing read-only-version semantics.
- Encounter list uses existing `versioning.list_processing_view`. Actual detail/read/run admission still performs content integrity checks.
- Hospital/source options and organizing count are returned with the run page, removing its hidden list scan.
- `ran=yes/no` uses ID-only history membership, with no report JSON projection. Only the selected visible page fetches/parses reports. SQL materializes latest run IDs before projecting conclusions/full report fields. IDs-only selection never fetches report content.
- Explicit “select all” retains its existing capped selection requests; opening/searching never triggers them.

## Same-database before/after comparison

`benchmark.py` runs base and current FastAPI routers in-process with TestClient against the **same read-only live database**. It loads base source with `git show`, uses no server lifecycle, disables environment-file loading, and prints only aggregate numbers. This is HTTP data-ready timing, **not browser paint timing**; the existing port-8000 service was not changed or restarted.

| Entry | Before first-screen list requests | After | Before data-ready | After data-ready |
| --- | ---: | ---: | ---: | ---: |
| Chat | 2 (200 + 14) | 1 (50) | 12,608.15 ms | median 83.86 ms |
| Run | 1 main + 2 hidden option pages | 1 (50) | main request 12,852.30 ms | median 523.29 ms |

After samples (three same-process, warm-database reads): chat **83.86 / 60.39 / 113.73 ms**; run **532.50 / 368.53 / 523.29 ms**. Before timings are one sample each; the run baseline excludes contention from its hidden option requests. The user's approximately 30-second browser observation was not claimed as a reproduced paint measurement.

Parity assertions passed: **214/214** encounter readiness flags identical; run page IDs/order/total identical (**202 runnable**); **50/50** displayed latest-run objects identical. `ran=yes`: 202 total, 50 returned, 331.11 ms. `ran=no`: 0 total, 0 returned, 272.07 ms. These use a real existing administrator and a real bound skill, whose identifiers are not printed.

Reproduce from repository root (choose the available backend Python interpreter):

```sh
PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/record-picker-load/benchmark.py
```

## Validation

All completed after the final code changes:

- `cd frontend && npm run test:record-picker`: **30 passed, 0 failed, 0 skipped**. Includes 11 new cases for both entry points: one first-page request, explicit paging, backend search/reset, stale search response, fixed older version/unavailable versions, load-more error/retry, back navigation, and cross-page version retention/deselection.
- `cd frontend && ./node_modules/.bin/tsc --noEmit --incremental false`: exit **0**.
- Backend unittest command below: **41 passed, 0 failed**. Seven new list/paging/report-boundary tests; existing ACL/merge/date/count/cap, paused/enabled PDF/HIS readiness and structure publication/integrity regressions passed. PostgreSQL test cases used the isolated `pharmacy_review_test` database.
- `git diff --check`: passed.

```sh
cd backend
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/yxdp2-picker-pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  tests.unit.test_record_picker_paging \
  tests.unit.test_run_ui_batch1.EncounterListTests \
  tests.unit.test_run_ui_batch1.WrapperAndDatePGTests \
  tests.unit.test_patient_record_facts_pause_pg \
  tests.unit.test_patient_record_structure_storage -v
```

The existing Radix `AlertDialogOverlay` ref warning remains in the existing run-entry test; all assertions pass.

## Changed files

Production (7):

- `backend/app/api/v1/patient_records.py`
- `backend/app/services/patient_record_run_access.py`
- `frontend/src/components/chat/PatientRecordPicker.tsx`
- `frontend/src/components/skill-run/RecordPicker.tsx`
- `frontend/src/components/patient-records/useEncounterPage.ts`
- `frontend/src/components/patient-records/RecordVersionChoices.tsx`
- `frontend/src/lib/api.ts`

Tests/test command (5):

- `backend/tests/unit/test_record_picker_paging.py`
- `backend/tests/unit/test_run_ui_batch1.py` (existing mock accepts list-view keyword)
- `frontend/src/components/patient-records/RecordPickers.paging.dom.test.tsx`
- `frontend/src/components/skill-run/RunEntry.batch2.dom.test.tsx` (options metadata and single-request assertion)
- `frontend/package.json`

Evidence/commit handoff (3): `tasks/record-picker-load/benchmark.py`, this report, `tasks/record-picker-load/finish-commit.sh`.

Git metadata update was refused by the filesystem sandbox when creating
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-picker/index.lock`.
No commit was created. Some task files were already staged by an earlier successful
`git add`; the handoff script stages the complete explicit file list, refuses
unrelated staged files, checks branch/HEAD, and commits with the required final
`Claude-Session` line. Script syntax check (`bash -n`) passed. Run from this worktree:

```sh
bash tasks/record-picker-load/finish-commit.sh
```

Now: complete. Later: live browser paint timing after this change is separately activated. Not needed for this fix: caches, new indexes, new services, model calls or a larger evaluation cycle. Extended readiness filtering still visits lightweight encounter projections to preserve exact filter counts; full snapshots and nonvisible run reports are excluded. No production database writes, deployment, push, or existing-service restart was performed.

READY
