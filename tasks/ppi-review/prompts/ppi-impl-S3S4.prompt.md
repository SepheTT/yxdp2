Continue in worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi` (branch `feat/ppi-review-workflow`; S1+S2 committed). Implement **slices S3 and S4** of `tasks/ppi-review/ppi-review-workflow-plan.v1.md` §6.3 (user-confirmed; §8 overrides). Production changes authorised. Reply in Chinese.

First, two review fixes to S1 (`table_supply_days.py`), found by Claude on the real table:
1. `qn` (once nightly) is not recognised, so 2 PPI lines get a gap. Add qn = 1 per day (and qm / qod if commonly used: qod = 0.5). Keep `st` / prn as not fixed (correct: `st` with a 28-capsule quantity is itself a finding).
2. Injection vials: spec `40mg`, quantity 1 支, dose 30 mg qd gives 1.33 days. A vial or ampoule is single-use. When the quantity unit is a single-use container (支/瓶 for injections, judged by the route or the dosage form), count 1 container per dose, unless the dose exceeds one container's strength. Explain the rule you choose.

S3, V2 / catalog / fixed-asset wiring:
- the two deterministic bindings (table prepare, summary);
- the existing knowledge retrieval + llm node; file → list<object> → controlled serial composition;
- a fixed profile with a limit of 60 (normal graphs keep 50);
- the 27B route only when qualified;
- register the new catalog keys in the unified capability catalog (status trial), as was done for the encounter types.

S4, ledger / save / continue / cost:
- extend the existing iteration ledger for a table profile (no new batch framework);
- each item saved immediately; failure isolation; CAS / freezing; a bounded budget; cancel;
- succeeded items are not rerun;
- per-item model calls, tokens and time are visible.

Per-prescription judgement: the system prepares the prescription fields, the computed supply days, and the guideline passages retrieved for that prescription's drugs and diagnosis. Then one model call, no tools. Every `不合理` issue must bind a guideline receipt delivered in this run; otherwise it becomes `需人工` with "依据未核实".

Tests: §6.3/§6.4 for S3–S4. Use synthetic fixtures only.

Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`. If the full suite is blocked by the sandbox (Redis bind), say so; I run it outside.

No `.env`, no real models, no commit. Write the report to `tasks/ppi-review/prompts/ppi-impl-S3S4.report.md`.
