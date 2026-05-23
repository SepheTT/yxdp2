# Medication Order Safety v0 Batch Preflight

- Generated at: `2026-05-23T07:37:15.775325+00:00`
- Default mode: `mock_llm_no_external_call`
- Cases: `2`
- Completed cases: `2`
- Failed cases: `0`
- Preflight error cases: `0`
- Parse failed cases: `0`
- Pilot ready cases: `0`
- Order subset ready cases: `0`
- Renal blocked cases: `0`
- Manual context used cases: `2`
- Runtime smoke passed cases: `2`

## Readiness Matrix

| Case | Completed | Pilot ready | Order strict | Order subset | Renal ready | Manual context | Runtime smoke | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 1 | `True` | `False` | `False` | `False` | `True` | `True` | `True` | `["order_core_checkpoint_not_ready"]` |
| 2 | `True` | `False` | `False` | `False` | `True` | `True` | `True` | `["order_core_checkpoint_not_ready"]` |

## Scope

Batch pilot preflight only; no new L1 fields, graph branch, reasoning_mode, deterministic engine, PPI full review, DDI review, or clinical validation claim.

Privacy: Output intentionally omits manifest paths, input filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
