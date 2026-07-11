# Document Distillation Review-to-Chat Closure

## Result

The mainline thin slice is complete: partial human review can be saved without reviewing the full candidate set; only accepted candidates enter staging; a selected staging subset can be approved as `support_only`; and a document-bound Chat can distinguish approved coverage, a possible distillation gap, and no result.

## Real Pilot

- Candidate set: `302`
- Human decisions saved: `3 accept`, `299 pending`
- Accepted-only staging: `3 items`, `3 capsules`
- DB approval: `3 applied`, `0 blocked`
- Consumable approved knowledge: `3`
- Rule assets/collections written: `0 / 0`
- Remediation case captured: `1 reported`
- Decision-drift exercise: `1` previously approved item changed to `revise`, atomically downgraded to `needs_revision + stale`; the other `2` approved items remained consumable

The pilot did not claim that all candidates were reviewed. Engineering review covered only three directly supported examples. Those examples remain `support_only`; approval means they may support document Q&A, not that they are clinically signed off or publishable as hard rules.

## Answer Boundary

- A formal answer is rendered only from DB-approved, non-stale, evidence-complete items and approved capsules.
- Formal-answer retrieval requires the approved claim itself to match the question; incidental words in a source quotation cannot make an unrelated claim answerable.
- Original source quotations and page locators are shown beside supported claims.
- A raw structural-block match without approved knowledge is shown only as a possible distillation gap, never as a supported answer.
- No approved or raw match returns an explicit document-scoped not-found result.
- Adversarial cross-topic queries about tumor chemotherapy and hypertension return not-found, while an ASM pregnancy-selection question correctly reports a possible distillation gap.

## Feedback Boundary

Chat feedback creates a remediation case bound to the run, collection, session, answer status, item IDs, source hashes, and structural block IDs. Confirm, dismiss, and block dispositions update only the case. This phase does not automatically mutate knowledge, replace citations, reparse pages, rerun distillation, or publish rules.

## Verification

- Backend focused and regression suites: `74 passed` (`68` mainline and grounded-Chat tests plus `6` review-service tests)
- Frontend workbench tests: `5 passed`
- Frontend scope tests: `2 passed`
- TypeScript: passed
- Production build: passed
- `git diff --check`: passed
- Dev DB delivery check: `3 items / 3 capsules / 3 approved / 3 consumable`, matching this closeout

Local-only source packets and verbatim source text remain outside Git. This closeout contains counts, identifiers, states, and boolean evidence only.
