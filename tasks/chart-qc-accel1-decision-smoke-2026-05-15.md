# Chart-QC Accel-1 Decision Smoke - 2026-05-15

Scope: real-provider decision smoke after chart-QC JSON retry hardening. This
run did not mutate published skill versions and did not enable production
parallelism.

Source:

- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Provider mode: `LLM_MOCK_MODE=false`
- Unit set: top 10 from `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`

## Decision Smoke

| Mode | Attempts | LLM calls | P50 wall | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 2 | 33 | 543.5s | 1 | 1 | 0 | 0 |
| parallel max_parallel=2 | 2 | 33 | 321.4s | 1 | 1 | 0 | 0 |

Parallel-2 vs serial:

- Wall-clock delta: `222.2s`
- Improvement: `40.87%`

Audit check:

- `llm_call_audit` rows: `66`
- Non-200 / provider error rows: `0`

## Parallel-3 Capacity Probe

| Mode | Attempts | LLM calls | Wall time | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| parallel max_parallel=3 | 1 | 16 | 247.9s | 0 | 0 | 0 | 0 |

Audit check:

- `llm_call_audit` rows: `16`
- Non-200 / provider error rows: `0`

## Interpretation

The hardening changed parser instability from terminal failure into recoverable
retry. Across the decision smoke and the parallel-3 probe:

- Unrecovered parse failures: `0`
- Provider transport errors: `0`
- Runtime diagnostics caused by parse failure: `0`

`max_parallel=2` now clears the conservative decision bar by a narrow margin
(`40.87%` improvement, threshold was `>= 40%`). `max_parallel=3` looks promising
in one probe run, but the sample is too thin to ship as the first production
setting.

## Recommendation

Proceed to an enablement PR that sets chart-QC production `reasoning_schema.max_parallel`
to `2` only.

Do not enable `max_parallel=3` yet. Treat the parallel-3 result as capacity
evidence for a later escalation smoke after max_parallel=2 has run safely.
