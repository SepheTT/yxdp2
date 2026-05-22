# Medication Order Safety v0 Real-Case Gate Note

Date: 2026-05-22

This note records the sanitized gate interpretation for the simulated local PDF closure artifact:

- `tasks/medication-order-safety-real-case-closure-2026-05-22.{json,md}`

The artifact is sanitized. It does not include patient identifiers, input filenames, drug names, lab names, source excerpts, original document contents, or original measurement/order values.

## Current Gate Result

- `pilot_ready`: false
- Order strict ready: false
- Order subset ready: true
- Order evaluation policy: `complete_source_backed_orders_only`
- Renal ready: false
- Renal weight source status: `no_explicit_value_detected`
- Manual renal weight provided: false
- Manual renal weight value omitted: true
- Blocking checkpoints:
  - `renal_dose_context_source_backed`
- Non-blocking checkpoint reasons:
  - `order_subset_mode:missing_medication_order_core_fields`
- Blocking reasons:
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
- Sanitized source availability audit:
  - non-empty source lines: 284
  - order-context lines: 15
  - frequency-context lines: 4
  - route-context lines: 9
  - frequency-and-route context lines: 3
  - weight-context lines: 2
  - explicit weight-value context lines: 0
  - unknown weight-context lines: 2
- Real-case runtime smoke:
  - passed: true
  - order checkpoint actual status: `issue`
  - renal checkpoint actual status: `insufficient_info`
  - raw findings omitted: true

## Interpretation

This is not a parser failure. The PDF parse and fact extraction path are working enough to produce source-backed orders and renal lab evidence.

The current fail-closed result is caused by gate semantics:

1. The order checkpoint is now allowed to run only on complete source-backed orders. The incomplete or unsupported orders are still recorded as non-blocking gap evidence and must be excluded or returned as `insufficient_info`.
2. The renal-dose checkpoint remains blocked because weight is missing from extracted `pharmacy_core.patient_basics`.
3. The sanitized source audit detected weight-context lines but no explicit weight value pattern. This points to source absence for v0 purposes, not an extractor bug to fix in this PR.

## Next Minimal Decision

The order subset decision is now explicit for v0 pilot preflight:

1. Run order issue checks only on complete source-backed orders:
   - The package declares `complete_order_subset_policy.enabled=true`.
   - Runtime completion validation ignores `missing_medication_order_core_fields` for the order checkpoint only when at least one complete source-backed order exists.
   - Incomplete orders remain excluded or produce `insufficient_info`; they do not become hidden pass evidence.
2. Keep renal-dose checkpoint fail-closed without weight:
   - For this simulated PDF, no explicit source weight value was detected, so renal-dose adjustment remains `insufficient_info`.
   - To make this case pilot-ready for local preflight, rerun the closure script with explicit `--manual-weight-kg` input or use a case whose source contains a clear weight value.
   - Manual weight is applied only to an in-memory effective facts copy for pilot preflight. The numeric value is omitted from JSON/Markdown artifacts and is not persisted.
   - If a future case has an explicit source weight value but extraction misses it, make a narrow extraction fix.

## Non-Goals

- Do not add new L1 fields.
- Do not add a graph branch or reasoning mode.
- Do not implement deterministic clinical rule evaluation.
- Do not expand into PPI full review, DDI, indication, duplicate therapy, or full medication reconciliation.
- Do not claim clinical validation or launch readiness from this single local PDF.
