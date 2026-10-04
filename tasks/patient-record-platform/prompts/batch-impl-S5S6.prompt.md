Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC` (branch `docs/batch-check-plan`; S1–S4 committed). Implement **slices S5 and S6** of `tasks/patient-record-platform/batch-check-plan.v1.md` (user-confirmed; production changes authorised for these slices). Follow v1 sections 5, 6 and 8.

S5:
- One model-free summary projection over the item ledger and saved child reports. It lists each issue's details per record (the user asked for issue details, not category counts). Statuses stay distinct: success / partial / not_completed / failed / not run.
- Read ACL: summary and detail access are re-checked live; once access to a record is revoked, its detail and export rows are blocked.
- XLSX export with formula-injection escaping. Reuse existing export utilities if present.

S6:
- Business UI: the "批量检查" entry on the skill run page; record picking by search + checkbox; 50 cap; refresh to re-view; continue button; links to child reports; Excel download.
- Follow the existing frontend conventions; no native browser dialogs.
- Only published skills in the formal batch; admin trial may use an unpublished version (per v1).
- Prepare (do not run) a real-sample acceptance script for samples 1/4/5 that I will run outside the sandbox. It must not print patient content, only aggregates. Note that a formal batch requires a published skill, which needs a human admin fact-check approval — do not automate or bypass that approval.

Tests: v1 section 8. Backend uses `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_planc_test`, plus `-p 'test_batch_check*.py'`, `-p 'test_*workflow_v2*.py'`, `-p 'test_skill_run*.py'`. Frontend: `npx tsc --noEmit` and relevant vitest.

No `.env`, no real models, no main-DB writes, no commit, no other worktrees. Write the report to `tasks/patient-record-platform/prompts/batch-impl-S5S6.report.md`; final reply in Chinese.
