# Medication Order Safety v0 Pilot Operations Pack

- Generated at: `2026-05-22T17:26:10.109699+00:00`
- Decision: `candidate_smoke_allowed_batch_hold`
- Can promote batch to pilot smoke: `False`
- Can run accepted candidates: `True`
- Batch blocking reasons: `["pilot_ready_not_satisfied_for_all_cases", "renal_context_blocked_cases_present"]`

## Operations Summary

- Cases: `2`
- Accepted candidates: `1`
- Fail-closed cases: `1`
- Manual context used cases: `1`
- Runtime smoke passed cases: `2`
- Accepted case indexes: `[2]`
- Fail-closed case indexes: `[1]`

## Next Actions

- Run pilot smoke only for accepted case indexes; keep batch-level acceptance blocked.
- Keep fail-closed case indexes on hold until their blocking reasons are closed and batch preflight is rerun.
- Close renal-context gaps with explicit source-backed weight/renal context or narrow manual-context sidecars, then rerun preflight.

## Artifact Checks

- Required sanitization sentinels present: `True`
- Artifact integrity checks passed: `True`

## Case Operations Matrix

| Case | Bucket | Accepted | Pilot ready | Runtime smoke | Manual context | Order readiness | Renal readiness | Blocking reasons |
| ---: | --- | :---: | :---: | :---: | :---: | --- | --- | --- |
| 1 | `fail_closed_hold` | `False` | `False` | `True` | `False` | `complete_source_backed_subset_ready` | `fail_closed_insufficient` | `["renal_context_checkpoint_not_ready"]` |
| 2 | `accepted_candidate` | `True` | `True` | `True` | `True` | `complete_source_backed_subset_ready` | `source_backed_ready` | `[]` |

## Scope

Pilot operations pack only; derived from sanitized acceptance and outcome artifacts. It does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
