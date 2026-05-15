# Chart-QC Fragile Units JSON Stability Smoke - 2026-05-15

Scope: real-provider focused smoke after publishing per-unit
`json_stability_contract` for the observed parse-prone chart-QC units.

Published version:

- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Skill version: `dfea43b9-68ae-4c70-81dc-fa7c523ac37a`
- Version label: `0514-complete-json-stability-20260515120603`
- Contract version: `2026-05-15-v1`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Provider mode: real provider (`LLM_MOCK_MODE=false`)

Target units:

- `sd_unit_weizhonghulijilu`
- `bz0508_system_data_boundary`
- `sd_global_unit_4`
- `sd_unit_ruyuanjilu`

## Summary

| Mode | Attempts | LLM calls | Wall time | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 1 | 8 | 209.1s | 0 | 0 | 0 | 0 |
| parallel max_parallel=2 | 1 | 8 | 123.9s | 0 | 0 | 0 | 0 |

Parallel-2 vs serial:

- Wall-clock delta: `85.2s`
- Improvement: `40.74%`

Audit check:

- `llm_call_audit` rows: `16`
- Non-200 / provider error rows: `0`

## Interpretation

With the new per-unit JSON stability contracts enabled, this focused sample did
not observe raw parse failures. This is a sanity signal, not a causality proof:
the sample has only one serial and one parallel attempt and does not include a
contract-off control run.

The prior runs showed this same class of units depending on JSON retry recovery,
so the current result is directionally encouraging. Broader top-10 smoke and/or
a contract-off control are still required before claiming the contracts removed
raw parse failures.

The result also preserves the Accel-1 parallel-2 signal on this focused unit
set: `max_parallel=2` improved wall-clock by `40.74%` with no provider transport
errors.

## Decision

Keep `max_parallel=2` as the current production chart-QC setting. Do not raise
to `max_parallel=3` yet.

Before considering higher parallelism, run another broader top-10 smoke on the
new published version and require:

- unrecovered parse failures = 0
- provider transport errors = 0
- raw parse failures remain materially lower than the pre-contract runs, or the
  report explicitly labels the evidence as non-causal
