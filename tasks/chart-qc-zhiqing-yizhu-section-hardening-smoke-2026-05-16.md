# Chart-QC Zhiqingtongyi / Yizhudan / Section JSON Hardening Smoke - 2026-05-16

## Scope

Harden the three remaining raw-parse-prone top-10 reasoning units observed in the 2026-05-16 `max_parallel=2` broader smoke:

1. `sd_unit_zhiqingtongyi`
2. `sd_unit_yizhudan`
3. `sd_unit_section`

This change keeps `max_parallel=2` and does **not** test or enable `max_parallel=3/4`.

## Published Version

Operator command:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_harden_fragile_units_json.py \
  --execute \
  --unit-id sd_unit_zhiqingtongyi \
  --unit-id sd_unit_yizhudan \
  --unit-id sd_unit_section \
  --version-label 0514-complete-json-stability-zhiqing-yizhu-section-20260516 \
  --output tasks/chart-qc-zhiqing-yizhu-section-json-contract-2026-05-16.json
```

Result:

- Source published version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- New published version: `ff15c756-de7a-48e0-a52c-13185bfccef2`
- New label: `0514-complete-json-stability-zhiqing-yizhu-section-20260516`
- `method_compile_hash` preserved: `true`
- `publish_warnings`: `[]`
- Changed paths:
  - `reasoning_schema_json.<unit>.json_stability_contract`
  - `runtime_bundle_json.reasoning_schema.<unit>.json_stability_contract`
  - `authoring_bundle_json.reasoning_schema.<unit>.json_stability_contract`
- Target units:
  - `sd_unit_zhiqingtongyi`
  - `sd_unit_yizhudan`
  - `sd_unit_section`

The published version now has 8 hardened units:

- `bz0508_system_data_boundary`
- `sd_global_unit_4`
- `sd_unit_binganshouye`
- `sd_unit_ruyuanjilu`
- `sd_unit_section`
- `sd_unit_weizhonghulijilu`
- `sd_unit_yizhudan`
- `sd_unit_zhiqingtongyi`

## Post-Hardening Smoke

Command:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/chart_qc_accel1_smoke.py \
  --unit-limit 10 \
  --serial-repeats 0 \
  --parallel-repeats 3 \
  --parallel 2 \
  --output tasks/chart-qc-zhiqing-yizhu-section-hardening-smoke-2026-05-16.json
```

Environment:

- Branch at run time: `codex/chart-qc-harden-zhiqing-yizhu-section`
- Provider mode: `LLM_MOCK_MODE=false`
- Published skill version: `ff15c756-de7a-48e0-a52c-13185bfccef2`
- Effective published `reasoning_schema.max_parallel`: `2`
- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Selected units: top 10 from `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`

## Results

| Attempt | Mode | Wall time | LLM calls | Raw parse failures | Recovered by retry | Unrecovered parse failures | Transport errors | Runtime diagnostics |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | parallel2 | 156.447s | 16 | 0 | 0 | 0 | 0 | 0 |
| 2 | parallel2 | 159.876s | 16 | 0 | 0 | 0 | 0 | 0 |
| 3 | parallel2 | 179.996s | 16 | 0 | 0 | 0 | 0 | 0 |

Aggregate:

- Attempts: `3`
- Total LLM calls: `48`
- Total raw parse failures: `0`
- Total semantic retry rows: `0`
- Total unrecovered parse failures: `0`
- Total transport errors: `0`
- Fatal errors: `0`
- P50 wall time: `159.876s`
- Min/max wall time: `156.447s` / `179.996s`

## Before / After

Compared with `tasks/chart-qc-accel1-broader-maxparallel2-smoke-2026-05-16.md`:

| Metric | Before hardening | After hardening |
| --- | ---: | ---: |
| Attempts | 3 | 3 |
| LLM calls | 52 | 48 |
| Raw parse failures | 4 | 0 |
| Semantic retry rows | 4 | 0 |
| Unrecovered parse failures | 0 | 0 |
| Transport errors | 0 | 0 |
| Runtime diagnostics | 0 | 0 |
| P50 wall time | 217.852s | 159.876s |
| Max wall time | 321.719s | 179.996s |

Interpretation:

- The three added contracts eliminated the observed raw parse failures in this top-10 smoke sample.
- Retry overhead disappeared in the sample because no reasoning-unit JSON parse retry was needed.
- Provider capacity still looks clean for `max_parallel=2`: no 429, 5xx, timeout, provider error, or transport retry.

## Caveats

- This is a smoke sample, not a clinical gold-set A/B.
- Finding count varied (`28`, `28`, `24`) across attempts; this report does not claim clinical output equivalence.
- It only exercises the top-10 reasoning-unit subset, not the full chart-QC pipeline.
- It does not justify enabling `max_parallel=3/4` by itself.

## Decision

`max_parallel=2` is now much cleaner for the top-10 fragile-unit path.

Recommended next step before any 3/4 experiment:

1. Ask for a short external review of this PR because it publishes a new skill version.
2. Merge if no blocker.
3. Run one broader top-10 smoke after merge from `main` to ensure the DB-published version and code branch stay aligned.
4. Only then schedule a separate `max_parallel=3` probe; keep `max_parallel=4` deferred.
