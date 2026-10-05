Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppir3` (branch `fix/ppi-run3-regression`, from main 32f9c4f35, which includes #643). Production fix authorised. Reply in Chinese.

## Evidence: real run 3 `169a6d34-9857-4966-a05e-a41649a92c05` (after #643's compaction). This is a regression.

Local DB, read-only. It contains patient content: keep everything outside the repo and out of reports.

- Output became very short: about 1189 completion tokens, about 20 s per item (good).
- Quality fell:
  - prescription verdicts 不合理 1 / 需人工 53 / failed 5 (run 2 had 不合理 10–11);
  - agreement with Claude's labels dropped from 19 to 9.
- Causes found:
  1. `diluent_admin` was assessability **missing → 需人工 in 54 of 55** prescriptions. They are oral PPIs with no diluent, so this should be not_applicable. One 需人工 check makes the whole prescription 需人工.
  2. 5 failures are `workflow_table_result_invalid` from `maxLength` on `/checks/N/reason`: the 30-character limit is too strict.
  3. `same_prescription_drug_facts_not_bound` still appears 59 times, so #643's coverage fix did not catch all cases.
  4. 不合理 almost disappeared. Most likely the compaction squeezed reasons and basis, so negative findings could no longer be supported.

Fix:
1. **Host-determined applicability.**
   - diluent_admin is not_applicable for non-injection routes (oral, chewed, inhaled, …) and is judged only for IV/injection lines; use the terminology route concepts from S1.
   - Apply the same host determination for pediatric_special when age ≥ 18. Check whether other checks (gastroprotection, ddi_*) are already host-determined after #643.
   - The model must not be able to turn a host not_applicable into missing.
2. **Reason length by verdict.** 不合理 and 需人工 get up to 120 characters, so they keep space for the reasoning and the basis; 合理 and not_applicable stay short (≤30). A reason over the limit must never fail the whole prescription: an over-long 合理 reason is truncated by the host with a marker. Prefer it over rejecting.
3. **Root-cause** the remaining `same_prescription_drug_facts_not_bound` cases: which check keys, and why. Fix them.
4. Make sure the prompt still asks for guideline-supported 不合理 findings when the evidence exists. Compactness must not suppress them.

Verify with an offline replay of the run-3 stored responses and the run-2 stored responses through the new contract; report the verdict distributions. Then the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access), compared against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-run3.report.md`.
