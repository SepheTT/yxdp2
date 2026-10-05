Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppirule` (branch `fix/ppi-verdict-rules`, from main 75e38ae3d). Production fix authorised: it restores the user's confirmed rule. Reply in Chinese.

## Evidence: real 60-prescription run `0e626323-2e0b-4a0a-863d-73047309ac25` (after the citation fix #636)

Local DB, read-only (`SET default_transaction_read_only=on`). It contains real patient content: keep everything outside the repo and out of reports.

- 56 success, 4 failed (`workflow_llm_output_invalid`).
- Confusion against Claude's blind provisional labels (rows = Claude, columns = workflow):
  - 合理: 0 合理 / 31 需人工 / 1 不合理 / 3 failed;
  - 不合理: 6 不合理 / 8 需人工;
  - 需人工: 9 需人工 / 1 不合理 / 1 failed.
- **The workflow never produced 合理 for a prescription.**
- Check-level gap reasons are dominated by 依据未核实.

## Root cause and fix

1. The user's confirmed rule (plan §8 and the skeleton) is: **每条"不合理"必须引用本次实际查到的指南段落；查不到就写"依据未核实"，归为"需人工"。** #630 tightened the contract so that a checked **合理** conclusion also requires guideline basis. That is stricter than the user decided, and it makes 合理 nearly impossible, because many checks (dose, frequency, diluent…) have no matching passage. Restore the rule:
   - 不合理 requires a delivered guideline basis; otherwise it is downgraded to 需人工;
   - 合理 may rest on the prescription facts (fact refs required) without a guideline citation, and is marked as such (e.g. a `basis_status` such as 未引用指南). Do not invent citations.
2. **Prescription aggregation:**
   - any check 不合理 with valid basis → 不合理;
   - else any check genuinely 需人工 → 需人工; genuine means: missing data, vague diagnosis, guideline conflict, or a 不合理 downgraded for missing basis;
   - not_applicable checks are ignored;
   - otherwise → 合理.

   Make the summary counts and Excel follow it.
3. **Two failures were truncated at 8192 completion tokens.** Make the output smaller by contract:
   - not_applicable / unremarkable checks get a minimal form (short reason, empty arrays allowed);
   - no repetition;
   - consider letting the model omit checks that are clearly not applicable to an oral single-drug prescription, if the contract can still verify coverage.
4. **Two failures were `workflow_llm_output_invalid` at about 3.5k tokens, with no diagnostics.** Find the cause from the stored full responses (the ledger keeps the full response since #636; check where), add content-free diagnostics at the llm-node level (rule code + path), and fix the cause.

Tests: unit tests for the verdict rules and aggregation (synthetic). Replay the stored real responses offline through the new contract (without printing content) and report the new prescription-level verdict distribution for the 56 successful items. Then run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access), compared against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-verdict-rules.report.md`.
