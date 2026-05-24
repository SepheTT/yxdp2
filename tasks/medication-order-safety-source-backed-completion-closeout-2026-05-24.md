# Medication Order Safety v0 Source-Backed Closeout

- Generated at: `2026-05-24T09:34:11+00:00`
- Decision: `pilot_smoke_ready_with_disclosed_dependencies`
- Can run pilot smoke: `True`
- Source-backed closeout ready: `False`
- Blocking reasons: `[]`
- Dependency reasons: `["manual_context_dependency_present", "order_core_gap_totals_unavailable", "order_subset_policy_still_declared", "renal_context_gap_totals_unavailable", "source_backed_only_runtime_not_declared", "strict_all_order_readiness_not_claimed"]`

## Summary

- Cases: `2`
- Pilot ready cases: `2`
- Accepted for pilot smoke cases: `2`
- Candidate smoke passed cases: `2`
- Order strict ready cases: `0`
- Order subset ready cases: `2`
- Renal ready cases: `2`
- Manual context mode: `unknown`
- Manual context declared cases: `2`
- Manual context ignored cases: `0`
- Manual context used cases: `2`
- Source-backed without manual context cases: `0`

## Source-Backed Gaps

- Order core gap totals available: `False`
- Complete source-backed orders: `unavailable`
- Incomplete or unsupported orders: `unavailable`
- Order missing field counts: `unavailable`
- Renal context gap totals available: `False`
- Source-backed renal labs: `unavailable`
- Renal missing field counts: `unavailable`

## Scope

Source-backed closeout report only; derived from sanitized pilot artifacts. It separates pilot-smoke readiness from source-backed closeout and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits artifact paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
