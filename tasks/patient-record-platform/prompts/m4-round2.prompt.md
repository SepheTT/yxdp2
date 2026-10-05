Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2` (branch `fix/m4-round2`, from main 85b69edb8, which includes round 1 #633). The user chose to fix all dimensions (option b). Production changes authorised for round 2. Reply in Chinese.

Base: the attribution in `tasks/patient-record-platform/evaluation/m4-recall-attribution-2026-10-04.md` (root causes 3 and 4) and the per-item data in `~/.yxdp2/m4-closeout-20261004/attribution/`. The latest real recordings, with round-1 code, are in `~/.yxdp2/m4-closeout-20261004/real-round1c/` (run-1 is valid for all samples; run-2 s5 is invalid because the model account was in arrears). Status: `evaluation/M4-STATUS.md` (last section).

Round 2 scope:
1. **Root cause 3 — physical splits not rebuilt.**
   - Electronic lab tables where the item name and the result sit in separate blocks/columns, so the model returned only names and got FACT_SCHEMA_INVALID;
   - report bodies (findings/conclusion) across lines, so there is no complete span and the facts get deleted;
   - narrative line breaks.

   Rebuild complete items/reports from the existing geometry, consecutive lines and report identity, and keep a reversible source for every physical block. Never join values across different reports.
2. **Root cause 4 — coverage conflicts, field-evidence failures, invalid table mappings:** COVERAGE_INVALID, COVERAGE_MISSING, FIELD_NOT_IN_EXCERPT, TABLE_MAPPING_INVALID chains. Fix the reference/coverage conflicts and the wrong field bindings; keep table fallbacks with verifiable axis/header context. Keep the evidence rejections; do not let contradictory states through.

Verification: offline replay on the round-1c recordings (run-1 for s1/s4/s5) with `regress_m4.py` / `closeout_m4.py` offline mode. Report recall and field accuracy per sample and dimension versus round-1c run-1, which attributed items closed, and any regression. Real-model confirmation will be run later by Claude through `scripts/dev/run-with-local-env.sh` once the model account is restored. Prepare the exact command.

Run `-p 'test_patient_record*.py'` and the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test`; you have network access) and compare against origin/main. Patient data stays outside the repo. No `.env`, no real models, no commit. Write the detailed report to `tasks/patient-record-platform/prompts/m4-round2.report.md`.
