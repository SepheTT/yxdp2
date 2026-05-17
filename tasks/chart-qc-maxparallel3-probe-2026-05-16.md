# Chart-QC Max-Parallel-3 Probe - 2026-05-16

## Scope

Run a top-10 reasoning-unit probe with `max_parallel=3` after PR #300 and the post-hardening `max_parallel=2` smoke were clean.

This probe does **not** publish or enable `max_parallel=3`. It only measures whether 3-way reasoning-unit concurrency looks safe enough to consider a future opt-in.

`max_parallel=4` remains out of scope.

## Environment

- Branch at run time: `codex/chart-qc-maxparallel3-probe`
- Base: latest `main` after PR #301
- Provider mode: `LLM_MOCK_MODE=false`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `ff15c756-de7a-48e0-a52c-13185bfccef2`
- Version label: `0514-complete-json-stability-zhiqing-yizhu-section-20260516`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Selected units: top 10 from `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`
- Output JSON: `tasks/chart-qc-maxparallel3-probe-2026-05-16.json`

Command:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_accel1_smoke.py \
  --unit-limit 10 \
  --serial-repeats 0 \
  --parallel-repeats 3 \
  --parallel 3 \
  --output tasks/chart-qc-maxparallel3-probe-2026-05-16.json
```

## Results

| Attempt | Mode | Wall time | LLM calls | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors | Runtime diagnostics |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | parallel3 | 117.922s | 17 | 1 | 1 | 0 | 0 | 0 |
| 2 | parallel3 | 139.358s | 17 | 1 | 1 | 0 | 0 | 0 |
| 3 | parallel3 | 135.390s | 16 | 0 | 0 | 0 | 0 | 0 |

Aggregate:

- Attempts: `3`
- Total LLM calls: `50`
- Total raw parse failures: `2`
- Total recovered by retry: `2`
- Total unrecovered parse failures: `0`
- Total transport errors: `0`
- Fatal errors: `0`
- P50 wall time: `135.390s`
- Min/max wall time: `117.922s` / `139.358s`

## Audit Check

`llm_call_audit` rows for the three smoke run IDs:

| Smoke run | Task | Audit rows | Provider/audit errors | Semantic retry rows | Transport retry rows | Max elapsed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `accel1-smoke-parallel3-1-dd3c8738` | `run_reasoning_units` | 17 | 0 | 1 | 0 | 51130ms |
| `accel1-smoke-parallel3-2-56b70d9d` | `run_reasoning_units` | 17 | 0 | 1 | 0 | 61390ms |
| `accel1-smoke-parallel3-3-dbf2dd9c` | `run_reasoning_units` | 16 | 0 | 0 | 0 | 64141ms |

Semantic retry rows:

| Smoke run | Unit | Batch | `retry_attempt` | `retry_reason` | `retry_of_batch_id` | `retry_index` |
| --- | --- | --- | ---: | --- | --- | ---: |
| `accel1-smoke-parallel3-1-dd3c8738` | `sd_unit_shoushujilu` | `1/1` | 1 | `json_parse_failure` | `1/1` | 0 |
| `accel1-smoke-parallel3-2-56b70d9d` | `sd_unit_ruyuanjilu` | `2/5` | 1 | `json_parse_failure` | `2/5` | 0 |

## Comparison With Clean Parallel-2 Baseline

| Metric | Post-hardening parallel2 | Parallel3 probe |
| --- | ---: | ---: |
| Attempts | 3 | 3 |
| LLM calls | 48 | 50 |
| Raw parse failures | 0 | 2 |
| Semantic retry rows | 0 | 2 |
| Unrecovered parse failures | 0 | 0 |
| Transport errors | 0 | 0 |
| Runtime diagnostics | 0 | 0 |
| P50 wall time | 157.129s | 135.390s |
| Max wall time | 161.985s | 139.358s |

## Interpretation

Good:

- `max_parallel=3` produced a clear speed signal in this top-10 subset.
- No provider transport failures appeared: no 429, 5xx, timeout, or provider error rows.
- Both raw parse failures were recovered by semantic retry.
- Runtime diagnostics remained zero.

Not good enough for default enablement:

- `max_parallel=3` reintroduced raw JSON parse failures that were absent in the post-hardening `max_parallel=2` run.
- The failures moved to a new unit (`sd_unit_shoushujilu`) and an already-hardened unit (`sd_unit_ruyuanjilu`).
- The result suggests provider transport capacity is probably OK at 3, but prompt/output stability is not yet as clean as the current `max_parallel=2` path.

## Decision

Do not enable `max_parallel=3` as the default yet.

Recommended next step:

1. Keep production at `max_parallel=2`.
2. Add a JSON stability contract for `sd_unit_shoushujilu`.
3. Re-check whether the existing `sd_unit_ruyuanjilu` contract should be tightened for batch `2/5`.
4. Repeat this same `max_parallel=3` probe after those hardening changes.
5. Keep `max_parallel=4` deferred until `max_parallel=3` has a clean raw-parse run.
