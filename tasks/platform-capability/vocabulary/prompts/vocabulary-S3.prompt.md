Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s3`, from main, which includes terminology S1/S2/S4/S5/S6 and M4 rounds 1–2, #633 and #644). The user approved the plan (2026-10-05). Implement **slice S3 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7: wire the vocabulary into M4 + the medication list + material blocks as one group:
- facts creation/recovery/publish pin a fixed release;
- all term-splitting / continuation paths and both projection branches;
- list/context/compact keep raw + status;
- daily amount consumes matched timing.

Constraints:
- Offline replay on recorded/synthetic input only; no new model calls.
- Verify item by item: original spans, coverage, grouping, source policy, the legacy adapter.
- M4 rounds 1–2 changed `patient_record_facts.py` heavily; re-check every anchor on current main before editing.
- Must not regress M4 recall. Replay the latest real recordings (`~/.yxdp2/m4-closeout-20261004/real-round2/run-1`) through `regress_m4.py` / `closeout_m4.py` offline, and report recall and field accuracy per sample before/after.
- Save the raw cell and its source before any destructive split (plan §2.3).

Tests: plan §8.3. Then the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`; you have network access), compared against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S3.report.md`. Reply in Chinese.
