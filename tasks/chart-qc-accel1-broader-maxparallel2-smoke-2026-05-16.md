# Chart-QC Accel-1 Broader Max-Parallel-2 Smoke - 2026-05-16

## Scope

Run a focused top-10 reasoning-unit smoke after the segment/reasoning semantic retry audit metadata work landed.

This smoke intentionally does **not** test `max_parallel=3/4`. It keeps the current published `max_parallel=2` path and checks whether the stabilized path is clean enough to consider a later 3/4 experiment.

## Environment

- Branch at run time: `codex/chart-qc-accel1-broader-maxparallel2-smoke`
- Base commit: `0146410b` (`fix: expose chart qc reasoning retry audit metadata (#298)`)
- Runtime dirty tree: `true` (pre-existing unrelated local files were present)
- Provider mode: `LLM_MOCK_MODE=false`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Version label: `0514-complete-json-stability-20260515155638`
- Effective published `reasoning_schema.max_parallel`: `2`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Baseline unit source: `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`
- Output JSON: `tasks/chart-qc-accel1-broader-maxparallel2-smoke-2026-05-16.json`

Command:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_accel1_smoke.py \
  --unit-limit 10 \
  --serial-repeats 0 \
  --parallel-repeats 3 \
  --parallel 2 \
  --output tasks/chart-qc-accel1-broader-maxparallel2-smoke-2026-05-16.json
```

Serial repeats were set to `0` deliberately. Prior top-10 serial/parallel comparison already established the rough latency delta; this run is a stability smoke for the current production `max_parallel=2` path.

## Selected Units

Top 10 units from the stabilization baseline:

1. `sd_unit_ruyuanjilu`
2. `sd_unit_zhiqingtongyi`
3. `sd_unit_section`
4. `bz0508_system_data_boundary`
5. `sd_unit_yizhudan`
6. `sd_unit_huizhenjilu`
7. `bz0508_semantic_core_quality`
8. `sd_global_unit_1`
9. `sd_unit_shoushujilu`
10. `sd_unit_shangjichafang`

## Results

| Attempt | Mode | Wall time | LLM calls | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors | Runtime diagnostics |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | parallel2 | 205.821s | 17 | 1 | 1 | 0 | 0 | 0 |
| 2 | parallel2 | 321.719s | 18 | 2 | 2 | 0 | 0 | 0 |
| 3 | parallel2 | 217.852s | 17 | 1 | 1 | 0 | 0 | 0 |

Aggregate:

- Attempts: `3`
- Total LLM calls: `52`
- Total raw parse failures: `4`
- Total recovered by retry: `4`
- Total unrecovered parse failures: `0`
- Total transport errors: `0`
- Fatal errors: `0`
- P50 wall time: `217.852s`
- Min/max wall time: `205.821s` / `321.719s`

## Audit Metadata Check

`llm_call_audit` contained 52 `run_reasoning_units` rows for the three smoke run IDs and zero provider/audit error rows.

Semantic retry rows:

| Smoke run | Unit | Batch | `retry_attempt` | `retry_reason` | `retry_of_batch_id` | `retry_index` |
| --- | --- | --- | ---: | --- | --- | ---: |
| `accel1-smoke-parallel2-1-867c0a3b` | `sd_unit_zhiqingtongyi` | `2/2` | 1 | `json_parse_failure` | `2/2` | 0 |
| `accel1-smoke-parallel2-2-db2182ac` | `sd_unit_zhiqingtongyi` | `2/2` | 1 | `json_parse_failure` | `2/2` | 0 |
| `accel1-smoke-parallel2-2-db2182ac` | `sd_unit_yizhudan` | `1/1` | 1 | `json_parse_failure` | `1/1` | 0 |
| `accel1-smoke-parallel2-3-0c89b2ec` | `sd_unit_section` | `1/2` | 1 | `json_parse_failure` | `1/2` | 0 |

This verifies the #298 audit metadata path in a real provider smoke:

- Reasoning-unit semantic retries now persist `retry_attempt=1`.
- `retry_of_batch_id` is populated.
- `retry_index` remains `0`, so semantic parse retry is still distinguishable from provider/transport retry.

## Interpretation

Good:

- `max_parallel=2` had no provider transport failures across 52 LLM calls.
- No 429, 5xx, timeout, or transport-level retry appeared.
- All four raw reasoning parse failures were recovered by semantic retry.
- Runtime diagnostics stayed at zero for all three attempts.

Still fragile:

- Raw JSON parse failures still happen consistently under `max_parallel=2`.
- `sd_unit_zhiqingtongyi` failed in two of three attempts.
- `sd_unit_yizhudan` and `sd_unit_section` each failed once.
- Retry hides the symptom from runtime diagnostics, but it still adds latency and LLM cost.

Latency:

- The smoke stayed well below the previous full-flow duration, but this script only runs the top-10 reasoning units, not the whole chart-QC pipeline.
- Attempt 2 took `321.719s`, mainly because two parse failures triggered retries and one call reached `119465 ms`.

## Decision

Do not start `max_parallel=3/4` yet.

`max_parallel=2` is stable enough to keep as the current production setting, but the remaining raw parse failures mean the next high-ROI step is to harden the still-fragile units rather than increasing concurrency:

1. `sd_unit_zhiqingtongyi`
2. `sd_unit_yizhudan`
3. `sd_unit_section`

After those units are hardened, repeat this same top-10 `max_parallel=2` smoke. Only reconsider `max_parallel=3/4` if:

- unrecovered parse failures remain `0`,
- transport errors remain `0`,
- raw parse failures materially drop from the current `4/52` call rate,
- and P50/P95 wall time does not regress from retry overhead.
