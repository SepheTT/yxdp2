# Medication Order Safety v0 Real-Case Gate Note

Date: 2026-05-22

This note records the sanitized gate interpretation for the simulated local PDF closure artifact:

- `tasks/medication-order-safety-real-case-closure-2026-05-22.{json,md}`

The artifact is sanitized. It does not include patient identifiers, input filenames, drug names, lab names, source excerpts, original document contents, or original measurement/order values.

## Current Gate Result

- `pilot_ready`: false
- Blocking checkpoints:
  - `order_core_fields_source_backed`
  - `renal_dose_context_source_backed`
- Blocking reasons:
  - `missing_medication_order_core_fields`
  - `missing_weight`

## Sanitized Gap Facts

- Parsed PDF successfully: 0 parse errors, 0 parse warnings.
- Extracted structured facts are present.
- Medication order summary:
  - total orders: 16
  - complete source-backed orders: 6
  - incomplete or unsupported orders: 10
  - missing field counts:
    - name: 0
    - dose: 0
    - frequency: 10
    - route: 6
    - source_refs: 0
- Renal context summary:
  - source-backed renal labs: 4
  - missing field counts:
    - age: 0
    - sex: 0
    - weight: 1
    - source_backed_renal_lab: 0

## Interpretation

This is not a parser failure. The PDF parse and fact extraction path are working enough to produce source-backed orders and renal lab evidence.

The current fail-closed result is caused by gate semantics:

1. The order checkpoint remains blocked because at least one emitted medication order is missing required core fields, even though some orders are complete and source-backed.
2. The renal-dose checkpoint remains blocked because weight is missing.

## Next Minimal Decision

Before changing extraction again, decide the v0 gate semantics:

1. Keep strict all-orders completeness:
   - `pilot_ready` stays false until every emitted order has name, dose, frequency, route, and source_refs.
   - This is safest but may block cases where enough complete orders exist for a narrow issue check.
2. Allow complete-order subset evaluation:
   - The agent may run issue checks only on complete source-backed orders.
   - Incomplete orders remain excluded or produce `insufficient_info`, but do not block the whole order checkpoint.
   - This requires an explicit contract and test; do not smuggle it in as a reporting tweak.
3. Keep renal-dose checkpoint fail-closed without weight:
   - If weight is absent from the source, renal-dose adjustment remains `insufficient_info`.
   - If weight is present but not extracted, make a narrow extraction fix.

## Non-Goals

- Do not add new L1 fields.
- Do not add a graph branch or reasoning mode.
- Do not implement deterministic clinical rule evaluation.
- Do not expand into PPI full review, DDI, indication, duplicate therapy, or full medication reconciliation.
- Do not claim clinical validation or launch readiness from this single local PDF.
