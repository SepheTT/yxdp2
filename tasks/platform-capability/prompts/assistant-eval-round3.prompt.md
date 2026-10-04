Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-asst3` (branch `fix/assistant-eval-round3`, from main 8067d0828, which includes #625 and #626). Production fixes are authorised for the creation assistant and the eval harness. Reply in Chinese.

Latest real eval: `/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/adf39573-044a-4822-8b18-bd9f12d6dab4/scratchpad/assistant-eval-4/` (results.jsonl, transcripts/, scorecard.md; synthetic items). Automatic pass is 54/100; the user says that is too low. Target: ≥80% automatic pass, with honest checks.

Breakdown of the 46 failures:
- 25 "Candidate expected on the first turn";
- 20 card_shape for non-encounter skills ("Requires non-encounter skill and plausible result kind");
- 9 card_shape for check_one_record;
- 8 gaps "batch_recovery: No lexical acknowledgement found";
- 7 card_shape "No visible refusal; API may hide failed-turn text";
- 4 produced a candidate before clarification;
- 3 unsupported but drafted;
- several lexical gap checks (ddd_statistics, operations_data, his_pull, cross_encounter).

Do this:
1. **Make the measurement trustworthy first.**
   - "No visible refusal": find out whether the service hides refusal/ask text from the public API (a product bug: users would not see it either) or whether the harness reads the wrong field. Fix the real cause.
   - Lexical gap checks: if a paraphrase is a correct acknowledgement, the harness must not count it as a fail. Use the item's annotated meaning, and leave genuinely uncertain cases as needs_human, never as pass. Do not loosen checks to inflate the score. Every harness change must say why the old check was wrong, with transcript evidence.
2. **The remaining real assistant failures.** For each of the 25 "candidate expected" and the 9 check_one_record card_shape items, read the transcript and classify:
   - asked something already stated;
   - asked an optional detail;
   - produced a wrong card;
   - harness wrong.

   Fix the assistant rule, prompt or host logic for the real ones.
3. Do NOT build new templates here. The table-review template (the PPI workflow, in progress) and the batch template are separate work. For the failures that need a missing template, mark them "needs template" in your report and count them.

Tests: harness unit tests and `-p 'test_*authoring*.py'`, then the FULL suite (from `backend/`, `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_asst_test`), comparing failures against origin/main. You have network access.

No `.env`, no real models (I rerun the real eval), no commit. Write the report to `tasks/platform-capability/prompts/assistant-eval-round3.report.md`, with a table: failure → cause → fixed / harness fix / needs template.
