# Medication Order Safety v0 Current Pilot Status

- Generated at: `2026-05-24T09:34:04+00:00`
- Decision: `current_pilot_closeout_ready`
- Ready for pilot smoke: `True`
- Readiness tier: `pilot_smoke_ready_with_manual_context`
- Blocking reasons: `[]`

## Current Snapshot

- Canonical artifact set: `medication-order-safety-order-core`
- Historical artifact set retained: `medication-order-safety-full-batch`
- Historical snapshot status: `fail_closed_before_order_core_boundary_fix`

## Summary

- Cases: `2`
- Pilot ready cases: `2`
- Order strict ready cases: `0`
- Order subset ready cases: `2`
- Renal ready cases: `2`
- Accepted for pilot smoke cases: `2`
- Candidate smoke passed cases: `2`
- Fail-closed cases: `0`
- Manual context used cases: `2`
- Manual context declared cases: `2`
- Manual context ignored cases: `0`
- Synthetic pilot smoke scenarios: `5`

## Checkpoint Closeout

- `order_core_fields_source_backed`: ready_cases=`2`, closed_for_all_cases=`True`
- `renal_dose_context_source_backed`: ready_cases=`2`, closed_for_all_cases=`True`

## Readiness Dependency

- Manual context mode: `unknown`
- Manual context dependency declared: `True`
- Manual context declared cases: `2`
- Manual context ignored cases: `0`
- Source-backed without manual context cases: `0`
- Order gap totals available: `False`
- Complete source-backed orders: `unavailable`
- Incomplete or unsupported orders: `unavailable`
- Renal gap totals available: `False`
- Source-backed renal labs: `unavailable`

## Scope

Current pilot status index only; derived from sanitized artifacts and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
