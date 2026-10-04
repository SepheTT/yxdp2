Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix2` (branch `fix/ppi-result-contract`, from main a3fd6160c). Production fix authorised. Reply in Chinese.

## Evidence: first real-model run of the PPI workflow (synthetic one-row table, no patient data)

- Studio preview run `cf290b88-7f94-49ce-bbae-1945f776e2f6` (version `884126de-334e-4bdb-9776-7eee3c225e3a`, local DB `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`; read-only access is allowed: `SET default_transaction_read_only=on`).
- The one prescription failed with `workflow_table_result_invalid` after one model call: 6929 prompt tokens, **3186 completion tokens, 47 s**.
- The model output exists in the trace and looks sensible: verdict reasoning "诊断为胃食管反流病，奥美拉唑为PPI类药物，适用于该诊断的治疗。".
- No reason is recorded for why the contract rejected it.

Do:
1. **Find the exact contract rule(s) that rejected this output.** Read the run's trace and model output (synthetic only) and replay it through `table_review_result_contract`. Then decide:
   - if the model followed the prompt but the contract is stricter than the prompt explains, fix the prompt/shape so they agree. One shared shape for the prompt and the validator, as in the patient-record report;
   - if the model made a real error, consider a format/evidence repair within the existing one-call design. Do not add hidden retries; if you add one repair call, make it explicit, bounded and counted in cost.
2. **Record content-free rejection diagnostics** in the item ledger and trace: rule codes and paths, never patient text.
3. **Thinking mode:** 3186 completion tokens for one trivial prescription suggests thinking is on. The patient-record routes run with thinking disabled ("关闭 thinking"). Check `get_effective_qwen36_thinking_mode` / request options for task `ppi_table_review_v1` and disable thinking for this task the same way patient-record tasks do, if it is enabled.
4. Add tests replaying this output shape. Run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) and compare against origin/main.

No `.env`, no real model calls, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-result-contract.report.md`.
