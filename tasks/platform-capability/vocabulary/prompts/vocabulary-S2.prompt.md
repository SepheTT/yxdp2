Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s2`; S1 is merged into main as #635, and main is merged here). The user approved the plan (2026-10-05). Implement **slice S2 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7: hospital scope + draft / immutable release storage.

Requirements:
- The `terminology_scopes` and `terminology_releases` tables per plan §2.2, added through `database_pg.py` table definitions and expand-only startup DDL. No destructive DDL.
- Human-approved hospital name mapping (from the confirmed 医院 field, per the user's decision); unknown source = public only.
- Draft revision with CAS; publishing writes an immutable release and moves the pointer; publishing the same draft hash again is idempotent; idempotent seed import of the S1 public seed.
- The S1 consumer (supply days) can receive a hospital release from the host.
- No restart needed for a new run to see a new release; an old run's material rebuilds identically.

Tests: plan §8.2 S2 parts with synthetic data for two hospitals (isolation, concurrent publish, rebuild consistency). Then the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`; you have network access), compared against origin/main.

No admin UI in S2 (that is S5). No `.env`, no real models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S2.report.md`. Reply in Chinese.
