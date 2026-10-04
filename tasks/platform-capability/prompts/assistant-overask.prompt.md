Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-asst2` (branch `fix/assistant-overask`, from main, which includes #625 clarify/refuse). Production fix authorised for the creation assistant only. Reply in Chinese.

## Evidence (real 100-item eval after #625, results in /private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/adf39573-044a-4822-8b18-bd9f12d6dab4/scratchpad/assistant-eval-3/: results.jsonl, transcripts/, scorecard.md; synthetic items, no patient data)

Before → after #625:
- variant c (ambiguous): 0% → 76% (good);
- unsupported: 0 → 6/18 (good);
- **variant a: 56% → 40%, variant b: 60% → 16%** — regression.
- 30 a/b items now fail "Candidate expected on the first turn": the assistant asks a question although the request already contains what is needed (14 a, 16 b).
- card_shape pass dropped 60 → 28.

## Task

Read the 30 failing a/b transcripts. Classify what the assistant asked:
- something the request already stated;
- a detail with a sensible default;
- a genuinely missing decision.

Then compare with the acceptance items: `tasks/platform-capability/acceptance/acceptance-set.json` marks which items expect a candidate on the first turn and which ambiguity must be resolved.

Fix the decision rule, using the smallest change: prompt wording and/or the host rule that turns a draft with `open_questions` into an ask.
- Ask ONLY when the missing answer changes what gets built (which card or template, single vs batch, input type, output). Details with a safe default go into the draft and its gaps; they are not asked.
- In particular, check the host rule "draft with open_questions → ask": a draft whose open questions are only optional details must stay a draft, with those questions shown as notes.
- Keep the c and unsupported gains.

Tests:
- unit tests covering a clear request → draft, a request with an optional detail missing → draft + note, a genuinely ambiguous request → ask, and an unsupported request → refuse;
- from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_asst_test`: `-p 'test_*authoring*.py'`, `-p 'test_assistant_eval_harness.py'`, then the FULL suite, comparing failures against origin/main.

No `.env`, no real models, no commit. Write the report to `tasks/platform-capability/prompts/assistant-overask.report.md`.
