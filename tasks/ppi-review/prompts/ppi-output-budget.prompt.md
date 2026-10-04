Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3` (branch `fix/ppi-output-budget`, from main 136d68cff). Production fix authorised. Reply in Chinese.

## Evidence (second real synthetic preview after #630)

The one-row synthetic prescription failed with `workflow_llm_output_invalid`, with completion_tokens = **4096 exactly**: the output was truncated at max_tokens. The first attempt was already at 3186. The judge node in `ppi_review_workflow.fixed_definition` uses `max_tokens: 4096`, and the V2 registry caps the llm node at 4096 (`general_workflow_v2_registry.py:432`). The model writes a long reason / recommendation / quotes for every check.

## Fix (both, smallest change)

1. **Make the output compact by contract**, enforced through the shared schema and prompt from #630:
   - reason ≤ 60 Chinese characters;
   - recommendation ≤ 40 characters, and an empty string allowed when the verdict is 合理;
   - quotes limited to the minimal substring;
   - no repetition of prescription facts in the prose.

   Lower the schema maxLength values accordingly, so the prompt and the validator agree.
2. **Raise the llm node max_tokens cap** in the V2 registry from 4096 to 8192 (check that no other contract or test assumes 4096; keep the minimum unchanged), and set the PPI judge to 8192.

Because the fixed definition changes, existing PPI versions will no longer be qualified; that is expected. I will re-import with `scripts/import_ppi_review_workflow.py`. Make sure the import still works and the publish proof still works.

Tests: a unit test of the compact limits, and that the registry accepts 8192. Run the FULL suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_ppi_test`; you have network access) against origin/main.

No `.env`, no real models, no commit. Write the detailed report to `tasks/ppi-review/prompts/ppi-output-budget.report.md`.
