Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s1`; the plan is committed and main is merged in). The user approved the plan and its three decisions (2026-10-05). Implement **slice S1 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7: a versioned vocabulary + reviewed seed + pure matcher/timing/projection, with ONE consumer (`table_supply_days.compute_supply_days`). No new DB tables in S1; the release pointer is not opened yet. Reply in Chinese.

Hold every red line from the plan:
- bid ≠ q12h;
- iv_drip ≠ iv_injection, and a bare `iv` is ambiguous;
- st / prn never get a fixed per-day count;
- qod is labelled as a cross-day average;
- unknown terms are never counted as recognised;
- the raw text is always kept;
- the fixed seed hash is recorded in the table material / marker;
- legacy runs keep working through an adapter.

The seed comes from the reviewed sources in `~/.yxdp2/vocab-sources/tables/` plus the current code terms. Where a public source conflicts with an existing code mapping (e.g. ivgtt→iv, q24h→qd), follow the plan's red lines and record each decision in a seed review file in the repo (`tasks/platform-capability/vocabulary/seed-review.md`). Do not copy the original PDFs or medical-insurance catalogues into the repo; include only the needed term tables, with their source attribution and licence notes.

Tests: plan §8.1 and §8.4 S1 parts; supply days must not regress (re-run the PPI table tests). Then run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) and compare against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S1.report.md`.
