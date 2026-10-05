Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppiapp` (branch `fix/ppi-check-applicability`, from main 84eedc075, which includes #642). Production fix authorised for system-side issues only. Reply in Chinese.

## Evidence: real rerun `8abc8c4f-eff2-44fc-b13a-2b5afc9f7561` (after #642)

Local DB, read-only. It contains real patient content: keep everything outside the repo and out of reports.

- 57 success / 3 failed. All 3 failures are `workflow_llm_output_invalid` at exactly 8192 completion tokens (truncation); average completion is 5258 tokens per prescription, about 90 s.
- Prescription verdicts vs Claude's provisional labels: 19 agree. For 30 prescriptions Claude judged 合理 and the workflow said 需人工.
- In those 30, the 需人工 checks: conditional_indication 20, indication 19, duration 19, ddi_clopidogrel (missing) 11, ddi_other 4, gastroprotection 3, others 1–3.
- Gap reasons: same_prescription_drugs_not_covered 8, basis_not_delivered_this_item 7, same_prescription_drug_facts_not_bound 3, fact_binding_missing 2, plus model text like "处方未包含氯吡格雷，无法判断DDI".

Fix ONLY these system-side issues:
1. **Interaction / duplicate applicability.** When the partner drug class is not in this prescription (no clopidogrel, no other PPI, no NSAID/antiplatelet), the check is **not_applicable** for this prescription, with a fixed reason such as 本处方未开具相关药物（院外/其他处方用药未知）. Do not mark it missing / 需人工. The host can determine this deterministically from the prescription's drug list and the vocabulary/drug classes; prefer host determination over the model.
2. **Coverage strictness.** `same_prescription_drugs_not_covered` / `same_prescription_drug_facts_not_bound`: only checks that are about co-prescribed drugs (duplicate, DDI, diluent) need to cover the other drugs. Single-PPI checks (indication, dose, frequency, route, duration) must cover the PPI line(s) only.
3. **Retrieval gap.** Diagnosis-specific consensus documents are not retrieved; e.g. 喉咽反流 cases did not get the bound 咽喉反流共识. Improve the diagnosis-term query group so that the bound diagnosis consensus documents are found when the diagnosis matches. Keep the per-item cap; verify offline with lexical replay on the real items, reporting counts only.
4. **Truncation.** Cut output further:
   - not_applicable and 合理 checks carry no recommendation and a ≤30-character reason;
   - drop any field the host already knows;
   - make sure the worst real item fits under 8192 with margin. Estimate from the stored responses.

Do NOT change the clinical policy for borderline indications (e.g. PCI follow-up without an antiplatelet in this prescription, or "可疑" diagnoses). That is the user's / pharmacist's decision; keep the model's 需人工 there.

Tests: synthetic unit tests for each fix, plus an offline replay of the stored real responses through the new contract (report only the verdict distribution). Then the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access), compared against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-applicability.report.md`.
