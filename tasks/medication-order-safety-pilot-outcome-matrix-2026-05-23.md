# Medication Order Safety v0 Pilot Outcome Matrix

- Generated at: `2026-05-22T17:02:09.835689+00:00`
- Cases: `2`
- Accepted for pilot smoke: `1`
- Fail-closed cases: `1`
- Manual context used cases: `1`
- Required sanitization sentinels present: `True`

## Checkpoint Status Counts

- `order_core_fields_source_backed`: `{"ready_for_complete_source_backed_subset_issue_check": 2}`
- `renal_dose_context_source_backed`: `{"insufficient_info_expected": 1, "ready_for_source_backed_renal_check": 1}`

## Case Matrix

| Case | Accepted | Pilot ready | Runtime smoke | Manual context | Order checkpoint | Renal checkpoint | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | --- | --- | --- |
| 1 | `False` | `False` | `True` | `False` | `ready_for_complete_source_backed_subset_issue_check` | `insufficient_info_expected` | `["renal_context_checkpoint_not_ready"]` |
| 2 | `True` | `True` | `True` | `True` | `ready_for_complete_source_backed_subset_issue_check` | `ready_for_source_backed_renal_check` | `[]` |

## Scope

Pilot outcome matrix only; derived from sanitized batch preflight output and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
