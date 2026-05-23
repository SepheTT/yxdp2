# Medication Order Safety v0 Pilot Outcome Matrix

- Generated at: `2026-05-23T07:38:04.708502+00:00`
- Cases: `2`
- Accepted for pilot smoke: `0`
- Fail-closed cases: `2`
- Manual context used cases: `2`
- Required sanitization sentinels present: `True`

## Checkpoint Status Counts

- `order_core_fields_source_backed`: `{"insufficient_info_expected": 2}`
- `renal_dose_context_source_backed`: `{"ready_for_source_backed_renal_check": 2}`

## Case Matrix

| Case | Accepted | Pilot ready | Runtime smoke | Manual context | Order checkpoint | Renal checkpoint | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | --- | --- | --- |
| 1 | `False` | `False` | `True` | `True` | `insufficient_info_expected` | `ready_for_source_backed_renal_check` | `["order_core_checkpoint_not_ready"]` |
| 2 | `False` | `False` | `True` | `True` | `insufficient_info_expected` | `ready_for_source_backed_renal_check` | `["order_core_checkpoint_not_ready"]` |

## Scope

Pilot outcome matrix only; derived from sanitized batch preflight output and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
