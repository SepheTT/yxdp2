# Medication Order Safety v0 Pilot Candidate Smoke

- Generated at: `2026-05-24T11:18:01.029923+00:00`
- Decision: `blocked_by_operations_pack`
- All selected candidates passed: `False`
- Blocking reasons: `["operations_pack_not_candidate_runnable"]`

## Candidate Summary

- Manifest cases: `2`
- Selected candidate cases: `0`
- Skipped cases: `2`
- Candidate smoke passed cases: `0`
- Candidate smoke failed cases: `0`
- Manual context declared cases: `0`
- Manual context ignored cases: `0`
- Selected case indexes: `[]`
- Skipped case indexes: `[1, 2]`

## Case Matrix

| Case | Selected | Completed | Candidate passed | Pilot ready | Runtime smoke | Manual declared | Manual ignored | Manual used | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 1 | `False` | `False` | `False` | `False` | `False` | `False` | `False` | `False` | `[]` |
| 2 | `False` | `False` | `False` | `False` | `False` | `False` | `False` | `False` | `[]` |

## Scope

Candidate smoke only; runs accepted case indexes from the sanitized operations pack and keeps the batch-level acceptance decision unchanged. It does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits manifest paths, input filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
