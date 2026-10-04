Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s4`; S1 #635 and S2 #638 are merged into main and main is merged here). The user approved the plan (2026-10-05). Implement **slice S4 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7:
- the deployment inventory tool (default dry-run);
- the `terminology_candidates` and `terminology_occurrences` storage (plan §2.2; expand-only DDL through `database_pg.py`);
- incremental collection.

Do NOT change the M4 fact-extraction code paths (`patient_record_facts*.py`); a separate round-2 branch is changing them. The inventory reads existing structured results (fact generations, medication projections, table material) and the transcribed mapped cells / leftover text, as the plan describes. It never re-runs recognition and never calls models. Wiring the collection into the live fact pipeline is S3 and comes later.

Requirements:
- Coverage gaps are stated explicitly (which structures were not scanned).
- Records are idempotent: a rerun never duplicates.
- Unknown terms are never counted as recognised.
- Occurrences carry ACL-respecting source references and no copied patient text beyond the raw term and its hash.
- Output a report (counts per hospital × dimension × status, top unknown terms) to a path outside the repo.

Tests: plan §8.2 S4 parts, with synthetic data. Then the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`; you have network access), compared against origin/main. Also run the dry-run tool once, read-only, against the local DB for the 3 L7 samples, and report only counts.

No `.env`, no models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S4.report.md`. Reply in Chinese.
