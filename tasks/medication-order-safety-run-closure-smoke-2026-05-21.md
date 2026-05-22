# Medication Order Safety v0 Pilot Run Closure

- Generated at: `2026-05-22T13:38:18.510944+00:00`
- Product: `medication_order_safety_case_review`
- Review type: `medication_order_safety_review`
- DB creation executed: `False`
- Overall passed: `True`

## Check Summary

- `product`: `True`
- `package`: `True`
- `runtime_smoke`: `True`
- `db_creation`: `True`

## Runtime Smoke Scenarios

- `missing_context`: passed=`True`, actual_status=`{"order_core_fields_source_backed": "insufficient_info", "renal_dose_context_source_backed": "insufficient_info"}`
- `disallowed_pass`: passed=`True`, actual_status=`{"order_core_fields_source_backed": "insufficient_info", "renal_dose_context_source_backed": "insufficient_info"}`
- `renal_missingness`: passed=`True`, actual_status=`{"order_core_fields_source_backed": "insufficient_info", "renal_dose_context_source_backed": "insufficient_info"}`
- `order_subset_issue`: passed=`True`, actual_status=`{"order_core_fields_source_backed": "issue", "renal_dose_context_source_backed": "insufficient_info"}`
- `source_backed_issue`: passed=`True`, actual_status=`{"order_core_fields_source_backed": "issue", "renal_dose_context_source_backed": "insufficient_info"}`

Scope: Pilot closure smoke only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, or clinical validation claim.
