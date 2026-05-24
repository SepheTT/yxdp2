# Medication Order Safety v0 Pilot Operations Pack

- Generated at: `2026-05-24T04:29:42.430074+00:00`
- Decision: `batch_ready_for_pilot_smoke`
- Can promote batch to pilot smoke: `True`
- Can run accepted candidates: `True`
- Batch blocking reasons: `[]`

## Operations Summary

- Cases: `2`
- Accepted candidates: `2`
- Fail-closed cases: `0`
- Manual context used cases: `2`
- Order subset declared cases: `2`
- Runtime smoke passed cases: `2`
- Accepted case indexes: `[1, 2]`
- Fail-closed case indexes: `[]`

## Next Actions

- Proceed with pilot smoke for the sanitized batch; keep clinical validation claims out of scope.
- Track manual-context dependency separately; pilot smoke readiness does not mean every renal fact is source-backed from PDFs.
- Keep strict all-order readiness out of scope until incomplete order-core gap counts reach zero.

## Artifact Checks

- Required sanitization sentinels present: `True`
- Artifact integrity checks passed: `True`

## Case Operations Matrix

| Case | Bucket | Accepted | Pilot ready | Runtime smoke | Manual context | Order readiness | Renal readiness | Blocking reasons |
| ---: | --- | :---: | :---: | :---: | :---: | --- | --- | --- |
| 1 | `accepted_candidate` | `True` | `True` | `True` | `True` | `complete_source_backed_subset_ready` | `source_backed_ready` | `[]` |
| 2 | `accepted_candidate` | `True` | `True` | `True` | `True` | `complete_source_backed_subset_ready` | `source_backed_ready` | `[]` |

## Scope

Pilot operations pack only; derived from sanitized acceptance and outcome artifacts. It does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
