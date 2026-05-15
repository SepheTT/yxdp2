# Chart-QC Accel-1 Ruyuanjilu Hardening Smoke - 2026-05-15

Scope: focused real-provider smoke for `sd_unit_ruyuanjilu` after adding the
chart-QC JSON retry contract. No published skill version was changed.

Source:

- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Published version: `2a94ca3f-a4cf-44d5-b414-d4dcec22f633`
- Version label: `0514-complete-20260514015215`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Provider mode: `LLM_MOCK_MODE=false`

## Summary

| Mode | Attempts | LLM calls | P50 wall | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 3 | 16 | 157.9s | 1 | 1 | 0 | 0 |
| parallel max_parallel=2 | 3 | 18 | 241.5s | 3 | 3 | 0 | 0 |

Audit check:

- `llm_call_audit` rows: `34`
- Non-200 / provider error rows: `0`

## Interpretation

The fragile unit still emits malformed JSON sometimes, but every observed
failure was recovered by the chart-QC retry path. The final unresolved parse
failure count is `0/6` attempts.

This focused result is a stability improvement, not a speed improvement. For a
single unit, `max_parallel=2` does not help because batches inside the unit still
run serially; retries make the unit slower when the first response is malformed.

## Decision

Keep production `reasoning_schema.max_parallel` unset for now. Use this result
as a stability gate, then rely on the top-10 smoke to decide whether Accel-1 is
safe enough to enable beyond the smoke harness.
