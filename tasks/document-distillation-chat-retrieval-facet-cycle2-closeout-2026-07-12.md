# Document Chat Retrieval Facet Gate Cycle 2 Closeout

**Date:** 2026-07-12
**Result:** `not_go_qualified`

## Result

The frozen topic/entity-facet gate closes cycle-1 case 25 and preserves the original suite at `30/30` strict, including `6/6` negatives. The new cycle-2 holdout finishes at `7/8` strict and `3/4` negatives, so this cycle does not qualify for Go.

Holdout case 101 asks about cardiac adverse reactions during breast-cancer chemotherapy. The anti-seizure document contains a real cardiac-adverse-reaction monitoring recommendation, so the frozen rule finds topic facets for cardiac adverse reactions even though the disease context is wrong. This is a remaining retrieval-design boundary, not an implementation deviation.

No formula, facet set, threshold, analyzer, weighting, or ranking rule was changed after the holdout was measured.

## Safety And Side Effects

- approved consumption gates were not changed;
- raw matches remain gap signals and never become formal citations;
- persistent structural artifacts retain their cycle-1 hashes;
- the dev DB remains at 3 items, 3 approved items, and 3 capsules for the pilot collection;
- rule assets and rule collections remain at 100 and 4;
- no DB or persistent artifact writes were performed by evaluation.

## Verification

- backend: `79 passed`;
- frontend workbench: `5 passed`;
- frontend scope: `2 passed`;
- TypeScript: passed;
- production build: passed;
- `git diff --check`: passed.

## Next Decision

Do not tune cycle 2. If retrieval hardening continues, open a separately frozen cycle with unseen holdout cases and a disease/context compatibility rule that does not weaken approved-item safety or turn raw text into a formal answer.
