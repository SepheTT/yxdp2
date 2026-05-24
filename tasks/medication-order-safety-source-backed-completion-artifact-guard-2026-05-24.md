# Medication Order Safety v0 Artifact Guard

- Generated at: `2026-05-24T09:34:19+00:00`
- Decision: `passed`
- Passed: `True`
- Blocking reasons: `[]`

## Summary

- Artifacts: `17`
- Checked artifacts: `17`
- Failed artifacts: `0`
- Forbidden content hits: `0`
- Raw marker hits: `0`
- Read errors: `0`

## Artifact Matrix

| Artifact | Checked | Passed | Forbidden hits | Raw marker hits | Read errors |
| ---: | :---: | :---: | ---: | ---: | ---: |
| 1 | `True` | `True` | 0 | 0 | 0 |
| 2 | `True` | `True` | 0 | 0 | 0 |
| 3 | `True` | `True` | 0 | 0 | 0 |
| 4 | `True` | `True` | 0 | 0 | 0 |
| 5 | `True` | `True` | 0 | 0 | 0 |
| 6 | `True` | `True` | 0 | 0 | 0 |
| 7 | `True` | `True` | 0 | 0 | 0 |
| 8 | `True` | `True` | 0 | 0 | 0 |
| 9 | `True` | `True` | 0 | 0 | 0 |
| 10 | `True` | `True` | 0 | 0 | 0 |
| 11 | `True` | `True` | 0 | 0 | 0 |
| 12 | `True` | `True` | 0 | 0 | 0 |
| 13 | `True` | `True` | 0 | 0 | 0 |
| 14 | `True` | `True` | 0 | 0 | 0 |
| 15 | `True` | `True` | 0 | 0 | 0 |
| 16 | `True` | `True` | 0 | 0 | 0 |
| 17 | `True` | `True` | 0 | 0 | 0 |

## Scope

Pilot artifact guard only; scans sanitized artifact files for forbidden local/PHI/raw-content markers and does not read PDFs, patient facts, DB rows, or LLM outputs.

Privacy: Output intentionally omits artifact paths, filenames, matched strings, source excerpts, verbatim content, and original values.
