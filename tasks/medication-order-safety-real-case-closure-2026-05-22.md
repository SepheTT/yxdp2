# Medication Order Safety v0 Real-Case Closure

- Generated at: `2026-05-22T14:13:03.209714+00:00`
- Default mode: `mock_llm_no_external_call`
- Parsed text chars: `19943`
- Parsed pages: `1`
- Chunks: `78`
- LLM events: `6`
- Parse errors: `0`
- Parse warnings: `0`

## Checkpoint Summary

- `order_core_fields_source_backed`: `ready_for_complete_source_backed_subset_issue_check`
- `renal_dose_context_source_backed`: `insufficient_info_expected`

## Pilot Gate

- Pilot ready: `False`
- Order strict ready: `False`
- Order subset ready: `True`
- Order evaluation policy: `complete_source_backed_orders_only`
- Renal ready: `False`
- Renal weight source status: `no_explicit_value_detected`
- Manual weight provided: `False`
- Blocking reasons: `["renal_context_checkpoint_not_ready"]`
- Non-blocking reasons: `["order_subset_mode:missing_medication_order_core_fields"]`

### Next Minimal Actions

- Run order issue checks only on complete source-backed orders; incomplete or unsupported orders remain excluded or insufficient_info.
- No explicit weight value was detected in source patterns; keep renal-dose checkpoint insufficient or collect weight manually.

## Launch-Fact Coverage

| Fact proxy | Cases | Percent |
| --- | ---: | ---: |
| `has_age` | 1 | 100.00% |
| `has_any_order_dose` | 1 | 100.00% |
| `has_any_order_frequency` | 1 | 100.00% |
| `has_any_order_route` | 1 | 100.00% |
| `has_complete_order_core` | 1 | 100.00% |
| `has_medication_order_name` | 1 | 100.00% |
| `has_renal_lab` | 1 | 100.00% |
| `has_sex` | 1 | 100.00% |
| `has_source_backed_complete_order_core` | 1 | 100.00% |
| `has_source_backed_medication_order` | 1 | 100.00% |
| `has_source_backed_renal_lab` | 1 | 100.00% |
| `has_weight` | 0 | 0.00% |

## Sanitized Counts

- Case `1`: orders=`16`, complete_source_backed_orders=`6`, key_labs=`38`, source_backed_renal_labs=`4`

## Gap Drilldown

- Incomplete or unsupported orders: `10`
- Order missing field counts: `{"dose": 0, "frequency": 10, "name": 0, "route": 6, "source_refs": 0}`
- Renal context missing field counts: `{"age": 0, "sex": 0, "source_backed_renal_lab": 0, "weight": 1}`

## Source Availability Audit

- Sanitized line count: `284`
- Weight source status: `no_explicit_value_detected`
- Pattern counts: `{"order_context_lines": 15, "frequency_context_lines": 4, "route_context_lines": 9, "frequency_and_route_context_lines": 3, "order_context_with_frequency_or_route_lines": 5, "weight_context_lines": 2, "explicit_weight_value_context_lines": 0, "unknown_weight_context_lines": 2}`
- Manual renal weight provided: `False`
- Manual renal weight value omitted: `True`

## Real-Case Runtime Smoke

- Passed: `True`
- Expected status: `{"order_core_fields_source_backed": "issue", "renal_dose_context_source_backed": "insufficient_info"}`
- Actual status: `{"order_core_fields_source_backed": "issue", "renal_dose_context_source_backed": "insufficient_info"}`
- Raw findings omitted: `True`

## Readiness Reasons

### `order_core_fields_source_backed`
- `missing_medication_order_core_fields`: `1`

### `renal_dose_context_source_backed`
- `missing_weight`: `1`

## Scope

Real-case pilot closure preflight only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, PPI full review, DDI review, or clinical validation claim.

Privacy: Output intentionally omits patient identifiers, input filenames, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
