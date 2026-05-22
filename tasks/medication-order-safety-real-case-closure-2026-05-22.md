# Medication Order Safety v0 Real-Case Closure

- Generated at: `2026-05-22T09:52:31.447960+00:00`
- Default mode: `mock_llm_no_external_call`
- Parsed text chars: `19943`
- Parsed pages: `1`
- Chunks: `78`
- LLM events: `6`
- Parse errors: `0`
- Parse warnings: `0`

## Checkpoint Summary

- `order_core_fields_source_backed`: `insufficient_info_expected`
- `renal_dose_context_source_backed`: `insufficient_info_expected`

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

## Readiness Reasons

### `order_core_fields_source_backed`
- `missing_medication_order_core_fields`: `1`

### `renal_dose_context_source_backed`
- `missing_weight`: `1`

## Scope

Real-case pilot closure preflight only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, PPI full review, DDI review, or clinical validation claim.

Privacy: Output intentionally omits patient identifiers, input filenames, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
