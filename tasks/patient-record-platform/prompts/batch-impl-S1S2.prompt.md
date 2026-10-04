You are a senior backend engineer. Work in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC` (branch `docs/batch-check-plan`). Implement **slices S1 and S2** of `tasks/patient-record-platform/batch-check-plan.v1.md`. The user confirmed the plan on 2026-10-04. Production code changes are authorised for these two slices only.

# User decisions (binding; also in decisions doc section G-supplement)

- Option A: a skill-run-page button plus multi-select in the record centre, backed by a **fixed workflow V2 composition**. V2 is the only batch executor. Free Studio composition is later.
- At most 50 per batch, serial.
- Formal batches use only published skill versions; draft batch runs are later.
- The summary lists issue details (no category counts).
- Excel export; selection by search and checkbox (no department or date filter).
- Resume does not rerun items that already succeeded (including saved partial / not_completed reports).

# Scope: S1 + S2 only (v1 section 8)

- **S1.** V2 types:
  - `encounter` and `list<encounter>`, never stringified;
  - an exact child skill version pin; wrong pins are rejected;
  - formal runs only with an eligible published wrapper or child;
  - the fixed batch composition asset via the existing compile/publish seam;
  - regression on existing graph hashes and contracts.
- **S2.** A shared child launch and freeze (new `encounter_skill_run_launch` per v1, reusing run_context / access / publish fingerprint):
  - each child gets its own general_run and encounter binding in the same transaction;
  - the original input and the material plan are preserved;
  - the same input run through V2 matches a single run;
  - no permission → the runtime is never called;
  - changed frozen content → rejected.

  Do not change the report algorithm or `material_blocks/runtime.py` (another branch is editing it).

Not now: S3–S6 (ledger, resume, summary/Excel, UI).

# Tests

- Offline contracts and PG tests per v1 sections 8.1–8.2. Use `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_planc_test`.
- From `backend/`, also run `-p 'test_*workflow_v2*.py'`, `-p 'test_skill_run*.py'`, `-p 'test_patient_record*.py'` and `-p 'test_general_task*.py'`. Report anything that is not pre-existing on main.

# Discipline

- Do not read or print `.env` or secrets.
- Do not call real models. Do not write to the main database.
- Do not commit. Do not touch other worktrees.
- Keep changes minimal.
- Write a report to `tasks/patient-record-platform/prompts/batch-impl-S1S2.report.md`.

# Final reply (in Chinese)

Files changed and why, the type and pin behaviour, how child binding and freeze are guaranteed, test results, anything deferred.
