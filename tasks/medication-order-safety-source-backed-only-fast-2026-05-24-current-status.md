# Medication Order Safety v0 Current Pilot Status

- Generated at: `2026-05-24T10:23:22+00:00`
- Decision: `blocked`
- Ready for pilot smoke: `False`
- Readiness tier: `blocked`
- Blocking reasons: `["acceptance_not_ready", "candidate_smoke_not_passed", "operations_pack_not_promotable", "renal_context_not_ready_for_all_cases"]`

## Current Snapshot

- Canonical artifact set: `medication-order-safety-order-core`
- Historical artifact set retained: `medication-order-safety-full-batch`
- Historical snapshot status: `fail_closed_before_order_core_boundary_fix`

## Summary

- Cases: `2`
- Pilot ready cases: `0`
- Order strict ready cases: `0`
- Order subset ready cases: `2`
- Renal ready cases: `0`
- Accepted for pilot smoke cases: `0`
- Candidate smoke passed cases: `0`
- Fail-closed cases: `2`
- Manual context used cases: `0`
- Manual context declared cases: `0`
- Manual context ignored cases: `0`
- Synthetic pilot smoke scenarios: `5`

## Checkpoint Closeout

- `order_core_fields_source_backed`: ready_cases=`2`, closed_for_all_cases=`True`
- `renal_dose_context_source_backed`: ready_cases=`0`, closed_for_all_cases=`False`

## Readiness Dependency

- Manual context mode: `source_backed_only`
- Manual context dependency declared: `False`
- Manual context declared cases: `0`
- Manual context ignored cases: `0`
- Source-backed without manual context cases: `2`
- Order gap totals available: `True`
- Complete source-backed orders: `26`
- Incomplete or unsupported orders: `54`
- Renal gap totals available: `True`
- Source-backed renal labs: `12`
- Source availability totals available: `True`
- Weight source status counts: `{"no_explicit_value_detected": 2}`

## Scope

Current pilot status index only; derived from sanitized artifacts and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
