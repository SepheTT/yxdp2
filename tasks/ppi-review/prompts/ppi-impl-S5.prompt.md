Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi` (branch `feat/ppi-review-workflow`; S1–S4 committed). Implement **slice S5** of `tasks/ppi-review/ppi-review-workflow-plan.v1.md` §6.3 (§8 decisions apply). Production changes authorised. Reply in Chinese.

S5, entry / summary / Excel:
- the entry is on this workflow's run page: upload the table → column mapping, with sensible auto-mapping and editable fields → a preview of the rebuilt prescriptions (count of prescriptions, drug lines, PPI lines, supply-days gaps; the user can inspect a few) → run;
- results can be re-viewed after a refresh; continue a stopped run;
- the summary comes from the same projection as Excel:
  - totals: prescriptions, PPI prescriptions, 合理/不合理/需人工, technical failures (listed separately);
  - by issue type, department and doctor (doctor = 医生工号 as given);
  - per-prescription details with reasons and guideline citations;
- Excel export with formula-injection escaping;
- no native browser dialogs; follow existing frontend conventions (see BatchCheckSummary for the encounter batch);
- the workflow must be selectable by the user. If it needs a published/seeded workflow asset, add a seeding/import path that an admin runs, and document it. Do not auto-publish patient-facing assets silently.

Tests:
- frontend: `npx tsc --noEmit` and relevant vitest;
- backend: workbook numbers, text types, formula characters, export ACL;
- the FULL backend suite against origin/main (from `backend/`, `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access).

Also write the exact steps I should follow to run the real 60-prescription table through the local platform (S6). I run S6 myself.

No `.env`, no real models, no commit. Write the report to `tasks/ppi-review/prompts/ppi-impl-S5.report.md`.
