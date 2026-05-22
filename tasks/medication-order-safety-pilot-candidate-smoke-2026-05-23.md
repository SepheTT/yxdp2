# Medication Order Safety v0 Pilot Candidate Smoke

- Generated at: `2026-05-22T17:45:09.183857+00:00`
- Decision: `candidate_smoke_passed`
- All selected candidates passed: `True`
- Blocking reasons: `[]`

## Candidate Summary

- Manifest cases: `2`
- Selected candidate cases: `1`
- Skipped cases: `1`
- Candidate smoke passed cases: `1`
- Candidate smoke failed cases: `0`
- Selected case indexes: `[2]`
- Skipped case indexes: `[1]`

## Case Matrix

| Case | Selected | Completed | Candidate passed | Pilot ready | Runtime smoke | Manual context | Blocking reasons |
| ---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 1 | `False` | `False` | `False` | `False` | `False` | `False` | `[]` |
| 2 | `True` | `True` | `True` | `True` | `True` | `True` | `[]` |

## Scope

Candidate smoke only; runs accepted case indexes from the sanitized operations pack and keeps the batch-level acceptance decision unchanged. It does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits manifest paths, input filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
