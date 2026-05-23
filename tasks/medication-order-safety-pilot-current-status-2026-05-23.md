# Medication Order Safety v0 Current Pilot Status

- Generated at: `2026-05-23T15:38:27+00:00`
- Decision: `current_pilot_closeout_ready`
- Ready for pilot smoke: `True`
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
- Synthetic pilot smoke scenarios: `5`

## Checkpoint Closeout

- `order_core_fields_source_backed`: ready_cases=`2`, closed_for_all_cases=`True`
- `renal_dose_context_source_backed`: ready_cases=`2`, closed_for_all_cases=`True`

## Scope

Current pilot status index only; derived from sanitized artifacts and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
