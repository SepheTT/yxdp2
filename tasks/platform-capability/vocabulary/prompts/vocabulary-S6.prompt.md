Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s6`; S1/S2/S4/S5 are merged into main, and main is merged here). The user approved the plan (2026-10-05). Implement **slice S6 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7: wire the old `prescription_review_engine` to the terminology vocabulary:
- facts normalize/metric;
- the engine multiplier;
- JSON N/day;
- the host fixed release ref;
- the iv clinical-code adapter;
- raw text kept in reports.

Fix the known wrong mappings (ivgtt→iv, q24h→qd, unknown counted as normalised) per the plan, with status gating at the rules that depend on these fields. Keep "not judged / insufficient" information; never turn it into a pass.

Do not modify clinical assets or compiled packages. Run its deterministic regression set and report before/after differences, explaining each one. Then run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`; you have network access), compared against origin/main.

No `.env`, no models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S6.report.md`. Reply in Chinese.
