# Chart-QC Accel-1 Top-10 Hardening Smoke - 2026-05-15

Scope: real-provider top-10 reasoning-unit smoke after adding the chart-QC JSON
retry contract. No published skill version was changed.

Source:

- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Published version: `2a94ca3f-a4cf-44d5-b414-d4dcec22f633`
- Version label: `0514-complete-20260514015215`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Selected units: top 10 from `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`
- Provider mode: `LLM_MOCK_MODE=false`

## Summary

| Mode | Attempts | LLM calls | Wall time | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 1 | 17 | 651.1s | 1 | 1 | 0 | 0 |
| parallel max_parallel=2 | 1 | 17 | 418.1s | 1 | 1 | 0 | 0 |

Parallel-2 vs serial:

- Wall-clock delta: `233.0s`
- Improvement: `35.79%`

Audit check:

- `llm_call_audit` rows: `34`
- Non-200 / provider error rows: `0`

## Interpretation

The JSON retry contract changes the failure mode from terminal parser failure to
recoverable retry. In this run both serial and parallel had one raw parse
failure, and both were recovered without runtime diagnostics.

Provider capacity still looks acceptable for this small sample: no 429, 5xx,
timeout, or transport-level error appeared in `llm_call_audit`.

The speed signal is positive but weaker than the earlier pre-hardening broad
smoke (`57.6%`). This run improved wall-clock by `35.79%`, below the previously
discussed conservative `40%` bar for `concurrency=2`.

## Decision

Do not enable production Accel-1 parallelism yet.

This PR is suitable as a stability hardening step. The next Accel-1 decision
should be based on a larger top-10 smoke after either reducing raw parse failure
rate further or accepting retry overhead as part of the latency budget.
