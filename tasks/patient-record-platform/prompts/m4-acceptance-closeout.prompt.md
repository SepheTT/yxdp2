Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4close` (branch `fix/m4-acceptance-closeout`, from main 345b65b54).

The user asked on 2026-10-04 to **finish the paused M4 content acceptance** (layer 3, facts by dimension). Production fixes are authorised only for the defects named below, plus defects your diagnosis proves; report every other change first.

Read first:
- `tasks/patient-record-platform/evaluation/M4-STATUS.md`, especially the 09-27 and 09-28 sections and "尚未做";
- `evaluation/m4-content-acceptance-protocol.md` (frozen protocol; §7 is the revision log);
- `evaluation/regress_m4.py`, `transcript_coverage.py`, `apply_adjudication.py`, `export_system_facts.mjs`;
- `evidence/m4-fix13/` (DIAGNOSIS.md, real-score).

Patient data and gold answers stay OUTSIDE the repo. Find where the s1/s4/s5 gold, adjudications and recordings actually live (`~/.yxdp2/prp-gold`, `~/.yxdp2/prp-phase3-gold`, `~/.yxdp2/prp-repo-archive`, or as the scripts reference them) and keep writing there. In the repo, commit only scripts, code and aggregate numbers.

## What "finished" means (from M4-STATUS "尚未做" / "恢复时先修")

1. **Known defect first.** s5 p6 has 8 diagnoses that the model returned, but they were rejected because the page title is also marked `no_fact` (evidence/m4-fix13/DIAGNOSIS.md). Fix the root cause.
2. **New defect found 2026-10-04.**
   - In the current fact generations for the three L7 samples, many `medication_order` facts have an empty `dose` / `frequency` while the cited source unit text, within about 80 characters after the drug name, contains a dose pattern. Rough count: s1 about 13, s4 about 6, s5 about 9; long-term orders in tables are affected the most.
   - For example, sample 5 has 76 orders and only 4 have `dose` filled, while 7 long-term table rows have dose and frequency visible in their source.
   - Diagnose whether this is extraction (rule-based table parsing), field mapping, or my pattern being too loose (a dose from the neighbouring cell or drug). Fix it if it is a real extraction bug. Note that the protocol's field accuracy only counts fields both sides filled, so empty fields may be invisible to the current scoring. Say whether the metric needs a "field recall" companion, and propose it as a protocol revision with a reason. Do not silently change the frozen protocol.
3. **Correct the candidate gold for s4/s5.** The initial adjudication says about 78 ids (s4) and 39 ids (s5) are errors in the candidate gold itself. Apply those corrections through the existing adjudication tooling, following protocol §3 and §7, and log the revision.
4. **Rescore.**
   - Offline replay first (`regress_m4.py` against the recordings) to show no regression from your fixes.
   - Then prepare the exact commands for real runs. The rule is at least two real runs per sample (s1, s4, s5) and taking the worse one. I will run the real-model runs outside the sandbox. Write a script that takes a run output dir and produces the per-sample, per-dimension recall and field-accuracy table on electronic (text-layer) pages, in the same format as the 09-28 table.
5. **Leftover disagreements.** Produce the list of remaining unmatched gold / extra system facts after rescoring, grouped by category with counts. I (Claude) will adjudicate key items, and the user will spot-check. Build the comparison pages the protocol describes (original page image + verdict) as local files outside the repo, and tell me where they are.

The acceptance line is unchanged (recall ≥95%, field accuracy ≥98% on electronic pages). Do not lower it. If it is not reached, report the honest numbers and the top remaining gap per sample.

## Tests

From `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test`:
- the patient-record fact tests (`-p 'test_patient_record*.py'`);
- then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real model calls, no commit. Write the report to `tasks/patient-record-platform/prompts/m4-acceptance-closeout.report.md`; final reply in Chinese, short, with the commands I must run.
