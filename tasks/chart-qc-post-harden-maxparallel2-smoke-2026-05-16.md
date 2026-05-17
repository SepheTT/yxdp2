# Chart-QC Post-Hardening Max-Parallel-2 Smoke - 2026-05-16

## Scope

Post-merge verification after PR #300 (`fix: harden chart qc consent orders progress units`) landed on `main`.

This smoke keeps the current published `max_parallel=2` path. It does **not** test or enable `max_parallel=3/4`.

## Environment

- Branch at run time: `codex/chart-qc-post-harden-maxparallel2-smoke`
- Base: latest `main` after PR #300
- Provider mode: `LLM_MOCK_MODE=false`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `ff15c756-de7a-48e0-a52c-13185bfccef2`
- Version label: `0514-complete-json-stability-zhiqing-yizhu-section-20260516`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Selected units: top 10 from `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`
- Output JSON: `tasks/chart-qc-post-harden-maxparallel2-smoke-2026-05-16.json`

Command:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_accel1_smoke.py \
  --unit-limit 10 \
  --serial-repeats 0 \
  --parallel-repeats 3 \
  --parallel 2 \
  --output tasks/chart-qc-post-harden-maxparallel2-smoke-2026-05-16.json
```

## Results

| Attempt | Mode | Wall time | LLM calls | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors | Runtime diagnostics |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | parallel2 | 161.985s | 16 | 0 | 0 | 0 | 0 | 0 |
| 2 | parallel2 | 157.129s | 16 | 0 | 0 | 0 | 0 | 0 |
| 3 | parallel2 | 136.800s | 16 | 0 | 0 | 0 | 0 | 0 |

Aggregate:

- Attempts: `3`
- Total LLM calls: `48`
- Total raw parse failures: `0`
- Total semantic retry rows: `0`
- Total unrecovered parse failures: `0`
- Total transport errors: `0`
- Fatal errors: `0`
- P50 wall time: `157.129s`
- Min/max wall time: `136.800s` / `161.985s`

## Audit Check

`llm_call_audit` rows for the three smoke run IDs:

| Smoke run | Task | Audit rows | Provider/audit errors | Semantic retry rows | Transport retry rows | Max elapsed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `accel1-smoke-parallel2-1-d2a2412a` | `run_reasoning_units` | 16 | 0 | 0 | 0 | 51748ms |
| `accel1-smoke-parallel2-2-9880d85f` | `run_reasoning_units` | 16 | 0 | 0 | 0 | 59369ms |
| `accel1-smoke-parallel2-3-30c5a2d3` | `run_reasoning_units` | 16 | 0 | 0 | 0 | 27946ms |

## Comparison

| Metric | Before PR #300 | PR #300 branch smoke | Post-merge smoke |
| --- | ---: | ---: | ---: |
| Attempts | 3 | 3 | 3 |
| LLM calls | 52 | 48 | 48 |
| Raw parse failures | 4 | 0 | 0 |
| Semantic retry rows | 4 | 0 | 0 |
| Unrecovered parse failures | 0 | 0 | 0 |
| Transport errors | 0 | 0 | 0 |
| Runtime diagnostics | 0 | 0 | 0 |
| P50 wall time | 217.852s | 159.876s | 157.129s |
| Max wall time | 321.719s | 179.996s | 161.985s |

## Interpretation

The post-merge path matches the PR #300 branch smoke:

- `main` code and the DB-published skill version are aligned.
- The top-10 `max_parallel=2` path had no raw JSON parse failures across 48 LLM calls.
- No semantic retry was needed.
- No provider transport failures appeared.
- Latency remained materially lower than the pre-hardening broader smoke because retry overhead disappeared.

## Decision

`max_parallel=2` is stable enough to keep as the current production setting.

Next safe acceleration step:

1. Run a separate `max_parallel=3` probe with the same top-10 unit set.
2. Keep `max_parallel=4` deferred.
3. Treat any provider transport error, unrecovered parse failure, or raw parse failure regression as a stop condition.
