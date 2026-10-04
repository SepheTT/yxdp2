Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC` (branch `docs/batch-check-plan`; S1+S2 are committed). Implement **slices S3 and S4** of `tasks/patient-record-platform/batch-check-plan.v1.md`. The user confirmed the plan; production changes are authorised for these slices.

- **S3.** Per-item ledger, immediate save, failure continues:
  - one failing item is marked and the rest still run;
  - each child report is readable as soon as that child finishes;
  - every one of up to 50 rows has a status;
  - errors are not swallowed.
- **S4.** Formal resume, cancel and the long-batch budget:
  - resume skips succeeded items (including saved partial / not_completed reports) and reruns not-run and failed items;
  - a double resume has only one executor;
  - a running child is never reset;
  - only an eligible batch may exceed the 600 s parent budget (normal graphs unchanged);
  - an active long batch is not killed by the 2 h janitor;
  - continue/cancel API.

Follow v1 sections 4 and 8. If a new table is needed for the item ledger, add it through `database_pg.py` table definitions only (created by `init_pg_tables`), no destructive DDL. Do not edit `material_blocks/runtime.py`.

Tests: per v1 sections 8.1–8.2, using `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_planc_test`. Also run `-p 'test_*workflow_v2*.py'`, `-p 'test_skill_run*.py'`, `-p 'test_general_task*.py'` and `-p 'test_batch_check*.py'`. Report anything that is not pre-existing on main.

No `.env`, no real models, no main-DB writes, no commit, no other worktrees. Write the report to `tasks/patient-record-platform/prompts/batch-impl-S3S4.report.md`; final reply in Chinese.
