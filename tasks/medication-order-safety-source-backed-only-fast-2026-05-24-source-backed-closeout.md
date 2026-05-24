# Medication Order Safety v0 Source-Backed Closeout

- Generated at: `2026-05-24T10:23:22+00:00`
- Decision: `blocked`
- Can run pilot smoke: `False`
- Source-backed closeout ready: `False`
- Blocking reasons: `["acceptance_not_ready", "candidate_smoke_not_passed", "current_status_not_ready", "operations_pack_not_promotable", "renal_checkpoint_not_closed_for_all_cases"]`
- Dependency reasons: `["order_subset_policy_still_declared", "strict_all_order_readiness_not_claimed"]`
- Source blocker reasons: `["order_frequency_missing_for_strict_all_order_readiness", "source_weight_value_not_detected"]`

## Summary

- Cases: `2`
- Pilot ready cases: `0`
- Accepted for pilot smoke cases: `0`
- Candidate smoke passed cases: `0`
- Order strict ready cases: `0`
- Order subset ready cases: `2`
- Renal ready cases: `0`
- Manual context mode: `source_backed_only`
- Manual context declared cases: `0`
- Manual context ignored cases: `0`
- Manual context used cases: `0`
- Source-backed without manual context cases: `2`

## Source-Backed Gaps

- Order core gap totals available: `True`
- Complete source-backed orders: `26`
- Incomplete or unsupported orders: `54`
- Order missing field counts: `{"frequency": 54}`
- Renal context gap totals available: `True`
- Source-backed renal labs: `12`
- Renal missing field counts: `{"weight": 2}`
- Source availability totals available: `True`
- Weight source status counts: `{"no_explicit_value_detected": 2}`

## Scope

Source-backed closeout report only; derived from sanitized pilot artifacts. It separates pilot-smoke readiness from source-backed closeout and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
