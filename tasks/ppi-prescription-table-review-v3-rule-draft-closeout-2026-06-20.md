# PPI Prescription Table Review v3 Rule Draft Closeout

Date: 2026-06-20

## Scope

This closeout covers Step 1 and Step 2 only:

- extract compact source-backed rule candidates from the supplied guideline PDFs;
- create draft `references/evidence_sources.json`;
- create draft `references/rules.json`.

No parser behavior was changed. No rule is active at runtime. No original PDF is
committed.

Note: parser implementation is tracked separately in
`tasks/ppi-prescription-table-review-v3-parser-closeout-2026-06-20.md`.

## Deliverables

- `storage/skill-templates/ppi-prescription-table-review-v1/references/evidence_sources.json`
- `storage/skill-templates/ppi-prescription-table-review-v1/references/rules.json`

## Counts

- supplied PDF guideline sources: 7
- user-supplied pharmacist dimension source: 1
- evidence source records: 8
- draft rules: 12
- draft `suspected_inappropriate` rules after review downgrade: 2
- deferred rule categories: 4
- rules currently loaded by parser: 0
- rules requiring pharmacist validation before real prescription use: all
  `suspected_inappropriate` rules

## Review Adjustment

After source-page review, `ppi_duplicate_or_pcab_combination` was downgraded
from `suspected_inappropriate` to `needs_review`.

Rationale: the cited guideline pages provide contextual warnings about improper
acid-suppression combinations, but they do not directly state that every
multiple-PPI or PPI/P-CAB combination is inappropriate. PPI/P-CAB co-use is
therefore retained as a review trigger, not a hard source-backed rule.

## Draft Rule Distribution

| Dimension | Draft Rules | Assessability From Table |
| --- | ---: | --- |
| Indication assessment | 3 | partial |
| Drug choice | 0 active draft rules | partial / largely missing patient context |
| Duplicate therapy | 2 | assessable for drug-name co-presence; context still limited |
| Dosage and administration | 2 | partial |
| Drug-drug interaction | 5 | partial |

## High-Risk Clinical Boundary

The draft explicitly does not claim a completed five-dimension clinical review.
The uploaded table lacks renal function, liver function, pregnancy/lactation
status, weight, treatment duration, lab values, procedure context, symptoms, and
oral-tolerance status.

`suspected_inappropriate` is a rule flag requiring pharmacist confirmation. It
must not be counted as a final inappropriate-prescription statistic.

Before any real prescription use, every `suspected_inappropriate` rule must be
validated by a pharmacist against:

- the cited source page;
- the intended trigger condition;
- the specific table fields used by the rule;
- known exceptions and clinical context unavailable in the table.

## Review Questions For The Next Gate

1. Does each rule stay within what the cited source page supports?
2. Does any rule silently require data that the uploaded table does not contain?
3. Are `needs_review` and `suspected_inappropriate` separated correctly?
4. Are all five pharmacist dimensions represented honestly through
   assessability labels?
5. Are source summaries traceable to the cited pages without relying on long
   copyrighted excerpts?
6. Should any `suspected_inappropriate` draft be downgraded to `needs_review`
   until pharmacist sign-off?

## Known Limits

- The drug term lists are intentionally conservative and incomplete.
- The P-CAB alias list needs pharmacist confirmation before runtime use.
- The DDI rules are selected pairwise screens, not a DDI engine.
- The dose/route rules are review triggers only because the table lacks
  duration, weight, organ-function, and oral-tolerance context.
- The indication rule is a heuristic review trigger, not a no-indication
  adjudication.

## Decision

Proceed to adversarial review of the two JSON drafts before parser changes.
Do not implement Step 4 until the source-page review and pharmacist-validation
requirements are accepted.
