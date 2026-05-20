# Pharmacy L1 v0 Proxy Measurement

- Generated at: `2026-05-20T15:43:06.331829+00:00`
- Cases scanned: `250`
- Cases parsed: `250`
- Parse errors: `0`
- Source modes: `{"legacy_proxy": 246, "mixed_proxy": 1, "pharmacy_core": 3}`

## Count Distribution

- Medication orders: `{"total": 2159, "p50": 2.0, "p95": 51.55, "max": 79}`
- Key labs: `{"total": 2404, "p50": 0.0, "p95": 78.0, "max": 466}`

## Launch-Fact Proxy Coverage

| Fact proxy | Cases | Percent |
| --- | ---: | ---: |
| `has_age` | 3 | 1.20% |
| `has_any_order_dose` | 94 | 37.60% |
| `has_any_order_frequency` | 97 | 38.80% |
| `has_any_order_route` | 95 | 38.00% |
| `has_complete_order_core` | 90 | 36.00% |
| `has_medication_order_name` | 168 | 67.20% |
| `has_renal_lab` | 49 | 19.60% |
| `has_sex` | 3 | 1.20% |
| `has_source_backed_complete_order_core` | 2 | 0.80% |
| `has_source_backed_medication_order` | 4 | 1.60% |
| `has_source_backed_renal_lab` | 0 | 0.00% |
| `has_weight` | 0 | 0.00% |

## Evidence Summary

- Medication orders without `source_refs`: `2011` / `2159` (93.14%)
- Key labs without `source_refs`: `2384` / `2404` (99.17%)

## Missingness Keys

- `missing_age`: `2`
- `missing_medication_order_core_fields`: `115`
- `missing_renal_function_lab`: `4`
- `missing_sex`: `2`
- `missing_weight`: `5`

Privacy: Aggregate-only report; patient identifiers, drug names, lab names, quotes, filenames, and raw facts are intentionally omitted.
