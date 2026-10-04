Same worktree, uncommitted S3/S4 changes. I ran the FULL backend suite outside the sandbox (from `backend/`: `python -m unittest discover -s tests -p 'test_*.py'`, TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test). This time you have network access, so you can run it too.

16 tests fail only on this branch; the list is in `tasks/ppi-review/prompts/ppi-S3S4-fullsuite-new-failures.txt`.
- 12 are your new `test_table_review_pg` tests. They PASS when run alone (`python -m unittest tests.unit.test_table_review_pg tests.unit.test_ppi_review_s3s4 tests.unit.test_ppi_review_s1s2` → 72 OK) but FAIL inside the full suite. That is test isolation: shared DB state, a schema created earlier without your startup migration, leftover rows, patched globals, etc. Find the real cause and make the tests independent of order. If the cause is that the production startup migration would also fail on an existing table, that is a production bug: fix it.
- 4 are regressions in existing tests:
  - `test_general_authoring_workflow_v2` ×3 (all node types buildable/editable; the safe node catalog carries no host-only field; the turn context only carries safe projections);
  - `test_skill_runs_routing_diagnostic` (the endpoint roster must match the diagnostic).

  New node types and endpoints must be registered or projected wherever the existing contracts require it. Do not weaken those tests.

Run the full suite again and compare it with origin/main. Report every remaining difference. No `.env`, no real models, no commit. Reply in Chinese, short.
