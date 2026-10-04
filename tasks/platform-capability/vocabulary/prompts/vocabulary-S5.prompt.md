Worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab` (branch `feat/terminology-s5`; S1/S2/S4 are merged into main as #635/#638/#639, and main is merged here). The user approved the plan (2026-10-05). Implement **slice S5 only** of `tasks/platform-capability/vocabulary/vocabulary-plan.v1.md` §7: the minimal admin / batch-review UI.

Scope, using the existing admin pages framework and the existing roles (admin, plus the designated clinical reviewer per the user's decision; reuse `is_clinical_reviewer` and the current ACL):
- scope list and hospital name mapping;
- the pending candidate list grouped by hospital × dimension × raw term, with counts and source links that respect ACL;
- batch confirm (term → concept) / reject / mark ambiguous;
- the draft view and a publish diff (what changes vs the active release);
- publish, then new runs use it while old runs stay unchanged.

Plain Chinese for the least IT-literate pharmacist. No native browser dialogs. Use the existing frontend conventions.

Tests:
- backend API tests (permissions, batch confirm → draft, publish diff);
- frontend `npx tsc --noEmit` + vitest;
- the FULL backend suite from `backend/` (`TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_vocab_test`; you have network access), compared against origin/main.

No `.env`, no models, no commit. Write the detailed report to `tasks/platform-capability/vocabulary/prompts/vocabulary-S5.report.md`. Reply in Chinese.
