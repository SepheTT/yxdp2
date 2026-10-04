Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7topics` (branch `fix/l7-topics-after-lookup`, from main f5a8de374). Production fix authorised. Verify claims first.

## Problem (real L7, 2026-10-04, main f5a8de374, skill 0.3.4)

In the planned two-step path (`material_blocks/runtime.py`: the topics call → host KB lookup → the report call), the model sometimes answers the report step with `{"kb_queries":[...]}` again. The host replies with `TOPICS_DONE` and the model repeats the same topics.

- Sample 4, run 2: three report attempts in a row were topics (`topics_after_lookup` ×3). The run ended not_completed with 0 issues: 4 calls, about 100k tokens, the budget was exhausted.
- Sample 5, run 1: one such attempt.
- #602 added `TOPICS_DONE`; it is not enough.

## Find the root cause

Dump the exact message list sent on the report call (roles and order, with content lengths, not patient text) using the existing unit-test harness or the frozen replay (`tests/support/material_blocks_replay.py`).

My hypothesis: the history still contains the model's own `{"kb_queries":[...]}` assistant turn, and the strongest pattern in context is "answer with kb_queries". Confirm or refute it.

## Fix (choose the smallest change that removes the cause; explain why)

Options to evaluate:
- the report call does not carry the topics exchange as an assistant turn; the KB results are presented as delivered material (they already have receipts), followed by the report instruction;
- and/or, if a topics answer still comes back in the report phase, the host does not spend another full call on the same messages. For example, a second topics reply in the report phase ends the round with a clear gap rather than looping until the budget is gone.

The two-step design (topics → host lookup → one report, no tools) and all evidence checks stay unchanged. KB receipts must remain citable exactly as now.

## Tests

- A unit test reproducing the topics-after-lookup loop, which then passes.
- Run from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_l7json_test`:
  - `-p 'test_patient_record*.py'`;
  - then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real models, no commit. Write the report to `tasks/patient-record-platform/prompts/l7-topics-after-lookup.report.md`; final reply in Chinese, short.
