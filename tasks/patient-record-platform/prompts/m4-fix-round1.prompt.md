Same worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4attr` (branch `fix/m4-recall-attribution`, main merged in). The user chose to continue fixing all dimensions (option b, 2026-10-04). Production changes are authorised for round 1 below. Reply in Chinese.

Base everything on your attribution `tasks/patient-record-platform/evaluation/m4-recall-attribution-2026-10-04.md` and the per-item data in `~/.yxdp2/m4-closeout-20261004/attribution/`.

## Round 1 scope

1. **Root cause 1 — unit-level completion hides item omissions (200 of 383 missed).** Implement your fix direction: source-bound item enumeration for structures that are already proven:
   - lab listings;
   - explicitly numbered diagnoses;
   - explicitly performed procedures;
   - labelled fields.

   Then check after extraction that every enumerated item was returned. When one was not, retry or flag that item (`needs_review` with a reason), not the whole unit. `no_fact` must agree with the enumeration. Do not infer events that are not in the text, and do not weaken evidence gates.
2. **Root cause 5 — deterministic rule losses (12):**
   - the abnormal_flag whitelist drops qualitative result suffixes;
   - 特级护理 is not split;
   - the scale-item filter excludes admin labels;
   - the 首页 composite header is missed.
3. **The s4 discharge-advice mislabel:** advice lines (follow-up, general care) must not become `medication_order` with `order_type=出院带药`. A discharge medication needs a real drug name or administration in the source text. Real non-drug order rows that protocol §4 counts must not be lost.

Not in this round: root cause 3 (layout recovery), root cause 2 (granularity), root cause 4 (gates). Those are round 2.

## Verification

- Offline replay against the recordings (`regress_m4.py` / `closeout_m4.py` offline mode) for s1/s4/s5. Report recall and field accuracy per sample and dimension versus the 2026-10-04 offline baseline, and which attributed items were closed. Note: replay cannot show model-behaviour changes caused by new prompts. Say clearly which part of the gain needs real runs.
- For prompt-dependent changes, prepare the real-run command (same as `run_m4_real.py` --runs 2). I will run it outside the sandbox.
- Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test`:
  - `-p 'test_patient_record*.py'`;
  - then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

Patient data stays outside the repo. No `.env`, no real models, no commit. Write the report to `tasks/patient-record-platform/prompts/m4-fix-round1.report.md`.
