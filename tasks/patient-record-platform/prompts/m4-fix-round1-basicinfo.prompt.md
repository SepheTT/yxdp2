Same worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4attr` (branch `fix/m4-recall-attribution`). Round 1 is committed as WIP. Production fix authorised for this regression only. Reply in Chinese.

The real double run of round 1 (worse run) is recorded at `~/.yxdp2/m4-closeout-20261004/real-round1/` (run-*/s*.json, results.json, calls.jsonl recordings) and scored at `real-round1-score/`. Baseline: `real/` and `real-score/`.

Per-dimension recall, baseline → round 1:
- **basic_info**: s4 230→119 (−111), s1 107→88 (−19), s5 81→84;
- procedure: s5 5→21 (+16);
- lab: s4 +8, s1 +5;
- others: within ±2.

Overall: s1 92.3→89.4, s4 79.3→69.9, s5 76.6→80.4. So round 1 is a net regression, and that is entirely basic_info.

Find the root cause of the basic_info loss using the new recordings, offline. Compare outcomes and reason codes for basic_info units between baseline and round 1, for example:
- ITEM_OMITTED or the enumeration turning units into needs_review / no_fact;
- the admin prompt change making the model return fewer form fields;
- the scale-item / admin-label filter change;
- the 首页 composite header rule.

Fix it while keeping the procedure and lab gains. Then verify by offline replay on the round-1 recordings. Report the basic_info recall restored, and confirm that the procedure and lab gains stay. Say which parts can only be confirmed by a new real run.

Run `-p 'test_patient_record*.py'` and the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test`; you have network access). Compare against origin/main. Patient data stays outside the repo. No `.env`, no real models, no commit. Write the report to `tasks/patient-record-platform/prompts/m4-fix-round1-basicinfo.report.md`.
