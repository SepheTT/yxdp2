Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi` (branch `feat/ppi-review-workflow`; the plan is committed). The user confirmed the plan on 2026-10-04; see `tasks/ppi-review/ppi-review-workflow-plan.v1.md` §8 for the decisions, which override §7 where they conflict. Production changes are authorised for **slices S1 and S2** of §6.3. Reply in Chinese.

S1, deterministic table materials:
- a shared owner that reads the given sheet with one- or two-level headers and merged anchors;
- coordinate/column mapping;
- rebuild complete prescriptions (prescription-level fields + `medications[]` from all of its rows);
- PPI detection from a versioned vocabulary, with P-CAB kept separate;
- a structure preview;
- the old parser results must not change.

S1 must also include the **host-computed supply days per drug line**: spec × quantity ÷ (single dose × doses per day), with unit checks. If the days cannot be computed, record a gap with a reason. Do not guess.

S2, per-prescription result contract and professional content:
- three-way verdict + assessability + fixed issue types;
- table cell references for patient facts, and basis/quote binding to guideline receipts delivered in this run;
- the other drugs of the same prescription are kept for interaction and duplication checks;
- the judgement checklist, drafted from §5 and grounded on the KB documents listed in §8. Every page citation must be marked as a lead to verify, until it is checked against the actual KB pages.

Decision §8.2: all 60 prescriptions have a diagnosis, so indication must be judged for each. Only a vague diagnosis or missing/contradictory data may lead to `需人工`.

Tests: per §6.3/§6.4 for S1–S2. Use synthetic fixtures only; never commit real patient values. You may read the real file `/Users/ryan/Downloads/2026第一季度PPI处方点评表-上传.xlsx` for a structure-only check: report the counts (60 prescriptions / 122 drug lines / PPI lines / supply days computed vs gaps). Print no patient values.

Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`: the new tests, the existing prescription/table tests, then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real models, no commit. Write the report to `tasks/ppi-review/prompts/ppi-impl-S1S2.report.md`.
