# Document Distillation Retrieval Gate Cycle Closeout

## Verdict

`no_go_before_formula_freeze`

The cycle stopped at development regression. Checkpoint A was completed honestly, but Checkpoint B was not established and the sealed holdout was never revealed or measured.

## Evidence

| Suite | Clean `main` | Generic candidate | Result |
|---|---:|---:|---|
| Original regression | 30/30 | 23/30 | regression |
| Cycle-2 regression | 8/8 | 7/8 | regression |
| Phase A regression | 5/6 | 5/6 | blocker not closed |

Both runs used the real local-only non-PPI structural artifacts and the real approved staging collection through the production answer path. Database and persistent-artifact fingerprints were unchanged.

## Why the candidate was rejected

The first implementation produced development-green results by embedding a curated clinical taxonomy containing development/document terms. That violated the plan's document-agnostic hard stop and was removed.

The revised generic lexical implementation kept negative precision but lost approved recall and raw-gap/direct-locator recall on the real run. Its earlier green development test was circular because it copied each gap question into a synthetic raw block. Synthetic mechanics tests remain useful, but they cannot prove real retrieval regression.

No candidate retrieval code or formula-freeze artifact is part of this closeout.

## Capability attribution

- Cross-context precision: not marked Ready; development negatives passed, but no frozen holdout measurement exists.
- Novel paraphrase recall: not proven.
- Approved retrieval: not Ready.
- Raw-gap retrieval and direct locators: not Ready.
- Overall retrieval context: not Ready.
- Constrained Phase B: not authorized.

## Holdout discipline

- The independently authored and dual-reviewed 24-case fixture remains outside the repository.
- The repository contains only its Checkpoint A hash commitment.
- The implementation session did not receive the plaintext fixture.
- The holdout was not measured, replaced, relabeled, or used for tuning.

## Next decision

Do not start another alias-tuning cycle. The next proposal, if authorized, should compare the clean deterministic baseline with a bounded offline-precomputed semantic-recall layer while preserving deterministic context rejection, approved-consumption gates, provenance, read-only evaluation, and no runtime LLM dependency.

This is an architecture decision, not an automatic continuation of this failed cycle.
