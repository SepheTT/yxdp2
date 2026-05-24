# Medication Order Safety v0 Pilot Operations Pack

- Generated at: `2026-05-24T11:18:01.029052+00:00`
- Decision: `blocked_no_pilot_smoke_candidates`
- Can promote batch to pilot smoke: `False`
- Can run accepted candidates: `False`
- Batch blocking reasons: `["pilot_ready_not_satisfied_for_all_cases", "renal_context_blocked_cases_present"]`

## Operations Summary

- Cases: `2`
- Accepted candidates: `0`
- Fail-closed cases: `2`
- Manual context used cases: `0`
- Order subset declared cases: `2`
- Runtime smoke passed cases: `2`
- Accepted case indexes: `[]`
- Fail-closed case indexes: `[1, 2]`

## Next Actions

- Keep fail-closed case indexes on hold until their blocking reasons are closed and batch preflight is rerun.
- Close renal-context gaps with explicit source-backed weight/renal context or narrow manual-context sidecars, then rerun preflight.
- Collect additional deidentified or simulated cases before attempting pilot smoke.

## Artifact Checks

- Required sanitization sentinels present: `True`
- Artifact integrity checks passed: `True`

## Case Operations Matrix

| Case | Bucket | Accepted | Pilot ready | Runtime smoke | Manual context | Order readiness | Renal readiness | Blocking reasons |
| ---: | --- | :---: | :---: | :---: | :---: | --- | --- | --- |
| 1 | `fail_closed_hold` | `False` | `False` | `True` | `False` | `complete_source_backed_subset_ready` | `fail_closed_insufficient` | `["renal_context_checkpoint_not_ready"]` |
| 2 | `fail_closed_hold` | `False` | `False` | `True` | `False` | `complete_source_backed_subset_ready` | `fail_closed_insufficient` | `["renal_context_checkpoint_not_ready"]` |

## Scope

Pilot operations pack only; derived from sanitized acceptance and outcome artifacts. It does not claim clinical validation, production launch readiness, or deterministic clinical rule evaluation.

Privacy: Output intentionally omits input paths, filenames, patient identifiers, drug names, lab names, source excerpts, original document contents, and original measurement/order values.
