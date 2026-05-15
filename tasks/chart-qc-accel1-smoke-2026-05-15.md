# Chart-QC Accel-1 Provider Smoke

Date: 2026-05-15
Branch: `codex/chart-qc-accel1-smoke-results`
Scope: controlled real-provider smoke; no published skill version was changed.

## Setup

- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Skill version: `2a94ca3f-a4cf-44d5-b414-d4dcec22f633`
- Version label: `0514-complete-20260514015215`
- Section cache: `28` section files from `case_document_sections`
- Selected units: top 10 units from the frozen S0 baseline profile
- Real provider mode: `LLM_MOCK_MODE=false`

This smoke reconstructs a `run_reasoning_units` input from the published skill
schema plus cached document sections. It does not create review runs, update
published skill versions, or enable production parallelism.

## Results

| Mode | Attempts | LLM Calls | P50 Wall Time | Transport Errors | JSON Parse Failures | Findings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 2 | 32 | 591.2s | 0 | 0 | 36 / 29 |
| parallel max_parallel=2 | 1 | 16 | 250.7s | 0 | 2 | 26 |

Parallel-2 vs serial P50 wall-clock improvement: `57.6%`.

LLM audit verification:

- `llm_call_audit` rows: `48`
- HTTP/provider error rows: `0`
- HTTP status code distribution: `200 = 48`

## Interpretation

Latency gate: pass.

The parallel-2 attempt is materially faster than serial on this sample.

Provider transport gate: pass.

There were no 429, 5xx, timeout, or provider transport failures in
`llm_call_audit`.

Parser stability gate: fail.

The parallel-2 attempt produced two JSON parse failures in
`sd_unit_ruyuanjilu` (`json_parse_failed`, `json_parse_truncated`). Both serial
attempts had zero parse failures.

## Decision

Do not enable production Accel-1 parallelism yet.

The result is encouraging for provider capacity and wall-clock latency, but it
does not pass the parser stability gate. The next step should be targeted:

1. Run a small serial stochastic check for `sd_unit_ruyuanjilu`.
2. Run `sd_unit_ruyuanjilu` alone with `max_parallel=2` at least twice.
3. Compare whether the parse failures are normal model noise or concurrency
   correlated.
4. If the unit remains fragile, fix prompt/parser handling before enabling the
   full chart-QC pilot.

Raw machine-readable report:

- `tasks/chart-qc-accel1-smoke-2026-05-15.json`
