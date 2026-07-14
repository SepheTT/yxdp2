# Document Distillation Feedback-to-Repair UX Closeout

## Outcome

- `feedback_to_local_repair_ready: true`
- A reported answer can be triaged without changing knowledge.
- Knowledge repair supports claim correction, citation replacement, omission, and retraction.
- Evidence is selected by server-owned references or eligible structural blocks; the client cannot submit source text or quote hashes.
- Revision authors cannot approve their own revision.
- Activating one repair keeps the case open for additional repairs. Completing the case is a separate explicit action.
- Existing Skill projection is disabled before knowledge activation and refreshed after the knowledge transaction commits.
- Chat contexts pinned to the previous collection content hash fail closed after activation.

## Verification

- Backend targeted suite: `74 passed`.
- Shared retrieval/index regression suite: `32 passed`.
- Frontend contract suites: `5 + 1 + 6 + 6 passed`.
- TypeScript: passed.
- Production frontend build: passed.
- Python compilation for changed backend modules: passed.
- Diff whitespace validation: passed.

## Transaction Acceptance

A real current non-PPI distilled document was exercised inside one database transaction and rolled back:

- repair context exposed two eligible targets and complete server-owned evidence text;
- a correction revision was independently approved and activated;
- the case remained open and its triage token remained valid;
- the previous Skill projection became non-searchable;
- the previous Chat context failed closed on collection-content drift;
- a second citation revision was independently approved and activated;
- the case resolved only after the explicit completion action;
- the existing Skill projection refreshed to searchable;
- rollback restored collection/version hashes, knowledge/capsule counts, projection rows, and retrieval rows;
- no temporary case or revision remained.

## UX Verification

- Desktop uses feedback queue, repair editor, and full evidence as three working regions.
- Tablet and mobile use repair/evidence tabs instead of compressed columns.
- Visual checks at 390, 1024, and 1440 pixels found no page-level horizontal overflow or overlapping controls.
- The 1024-pixel breakpoint was corrected so the three-column layout starts only when it has sufficient width.
- Exactly one primary repair action is presented for the current state.
- Evidence text is readable in full and does not depend on hover.
- Knowledge activation and feedback completion remain visibly separate.
- Backend state names and technical identifiers are not used as the primary doctor-facing labels.

## Safety Boundaries

- No automatic model repair or automatic whole-document redistillation was added.
- No retrieval thresholds, ranking formulas, embedding settings, or evaluation fixtures were changed.
- No retrieval precision evaluation was run.
- No rule asset, runtime skill logic, source packet, or raw distillation artifact was rewritten.
- Non-knowledge feedback does not create repair revisions or knowledge writes.
- Any triage withdrawal or change freezes outstanding non-activated revisions.
- Repair and projection failures remain fail closed.

## Not Proven

- Whole-document distillation completeness.
- Retrieval precision or paraphrase recall.
- Cross-document repair or conflict adjudication.
- Automated clinical correctness.
- Clinical sign-off or production hospital readiness.
- A general-purpose issue-tracking workflow outside document distillation.
