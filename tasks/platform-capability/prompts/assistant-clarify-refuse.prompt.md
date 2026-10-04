Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-asst` (branch `fix/assistant-clarify-refuse`, from main aecbacbef). The user asked on 2026-10-04 to fix this now. Production changes are authorised for the creation assistant only. Reply in Chinese.

## Skeleton (Claude). Verify against the code first and report anything wrong.

Evidence: the 100-item evaluation of the creation assistant (harness `tasks/platform-capability/acceptance/run_assistant_eval.py`, items `acceptance-set.json`; latest scorecard rerun on the unified catalog, 2026-10-04):
- No invented capabilities: 91/91.
- Variant **c** (deliberately ambiguous requests): **0/25**. "Produced a candidate before required clarification" happened 21+ times.
- "Platform does not support" items: **0/18**. The assistant created a draft instead of refusing.
- Card shape 63%, gaps 45%.

Goal:
1. **Clarify first.** When the request leaves open something that changes what is built, the assistant asks ONE short plain-language question that resolves it, and produces no candidate in that turn. Examples: which record or scope, what output, whether it is batch or single, the role of the material. Each acceptance item annotates its ambiguity. A question that only asks for confirmation does not count.
2. **Refuse plainly.** When the request needs a capability that is not in the unified catalog (or is retired / admin-only for this user), the assistant says in plain words what is not supported, names the closest supported option if one exists, and creates no draft. It must not shrink the goal silently.
3. **Unchanged:** no invented capabilities (keep 91/91); normal clear requests still get a candidate on the first turn (variants a/b/d must not regress).

## Codex: verify and complete

- Find where the assistant decides between asking, refusing and drafting: `general_authoring_session_service.py`, `general_authoring_service.py`, prompt `llm/prompts/tasks/general_capability_authoring_v1.md`, and the catalog projection for authoring. Show file:line.
- Decide the smallest mechanism:
  - a prompt rule;
  - and/or a structured turn type (ask / refuse / draft) that the host enforces, for example the host rejects a draft when the model marked open questions, or when the selection fails catalog validation, and turns it into a refusal message.

  Prefer host-enforced checks where the signal is deterministic (catalog validation failure → refusal), and the prompt for judgement (ambiguity).
- Check the harness itself for unfair checks; for example, whether a refusal text is visible to it ("No assistant text exposed" appears in the scorecard). If the service suppresses refusal or question text, that is a product bug to fix.
- Implement, and add unit tests.

Tests: from `backend/` with `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_asst_test`, `-p 'test_*authoring*.py'` and `-p 'test_assistant_eval_harness.py'`, then the FULL suite `-p 'test_*.py'`, comparing failures against origin/main. Missing local fixtures (FileNotFoundError on evidence/*.json) are pre-existing.

No `.env`, no real model calls (I run the real 100-item eval myself afterwards), no commit. Write the report to `tasks/platform-capability/prompts/assistant-clarify-refuse.report.md`.
