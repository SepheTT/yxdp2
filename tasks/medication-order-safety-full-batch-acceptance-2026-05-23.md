# Medication Order Safety v0 Pilot Acceptance

- Generated at: `2026-05-23T07:38:04.681036+00:00`
- Decision: `blocked`
- Can enter pilot smoke: `False`
- Blocking reasons: `["pilot_ready_not_satisfied_for_all_cases"]`

## Batch Summary

- Cases: `2`
- Completed cases: `2`
- Failed cases: `0`
- Preflight error cases: `0`
- Parse failed cases: `0`
- Pilot ready cases: `0`
- Renal blocked cases: `0`
- Manual context used cases: `2`
- Runtime smoke passed cases: `2`

## Sanitization

- Required sentinels present: `True`
- Input paths omitted: `True`
- Input filenames omitted: `True`
- Case raw reports omitted: `True`
- Batch summary matches case rows: `True`

## Case Matrix

| Case | Completed | Pilot ready | Renal ready | Runtime smoke | Manual context | Preflight errors | Parse errors | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | :---: | ---: | ---: | --- |
| 1 | `True` | `False` | `True` | `True` | `True` | 0 | 0 | `["order_core_checkpoint_not_ready"]` |
| 2 | `True` | `False` | `True` | `True` | `True` | 0 | 0 | `["order_core_checkpoint_not_ready"]` |

## Scope

Pilot acceptance preflight only; reads sanitized batch output and does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
