# Chart-QC Binganshouye JSON Contract Smoke: 2026-05-15

## Scope

Focused smoke for the new `sd_unit_binganshouye` JSON stability contract added after full-flow validation observed a recovered `json_parse_truncated` event on batch `1/2`.

This is not a max_parallel=3/4 experiment. It only validates the current published max_parallel=2 path and the newly added homepage unit contract.

## Published Version

- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Skill version ID: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Version label: `0514-complete-json-stability-20260515155638`
- Contract version: `2026-05-15-v1`
- Hardened unit added in this patch: `sd_unit_binganshouye`
- Existing hardened units preserved:
  - `sd_unit_ruyuanjilu`
  - `sd_unit_weizhonghulijilu`
  - `sd_global_unit_4`
  - `bz0508_system_data_boundary`

## Operator Patch

Operator report: `tasks/chart-qc-binganshouye-json-contract-2026-05-15.json`

- Mode: `execute`
- New published version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Changed paths:
  - `reasoning_schema_json.sd_unit_binganshouye.json_stability_contract`
  - `runtime_bundle_json.reasoning_schema.sd_unit_binganshouye.json_stability_contract`
  - `authoring_bundle_json.reasoning_schema.sd_unit_binganshouye.json_stability_contract`
- `method_compile_hash_preserved`: `true`
- `missing_by_payload`: `{}`
- `publish_warnings`: `[]`

## Smoke Command

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python scripts/chart_qc_accel1_smoke.py \
  --source-run-id 4a2aff6f-f86e-454b-b26a-abec65ec73b9 \
  --unit-id sd_unit_binganshouye \
  --serial-repeats 2 \
  --parallel-repeats 1 \
  --parallel 2 \
  --output tasks/chart-qc-binganshouye-json-contract-smoke-2026-05-15.json
```

## Smoke Result

- Selected unit: `sd_unit_binganshouye`
- Attempts: `3`
- Total LLM calls: `6`
- Total transport errors: `0`
- Total parse failures: `0`
- Total unrecovered parse failures: `0`
- Fatal errors: `0`

### Attempts

| Mode | Repeat | Elapsed | LLM Calls | Parse Failures | Unrecovered | Transport |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial | 1 | `66.910s` | 2 | 0 | 0 | 0 |
| serial | 2 | `77.279s` | 2 | 0 | 0 | 0 |
| parallel2 | 1 | `33.713s` | 2 | 0 | 0 | 0 |

## Interpretation

The focused `sd_unit_binganshouye` smoke did not reproduce the full-flow truncation after the per-unit contract was published.

The contract is mainly a JSON stability guard, but it also normalizes recommendation emission for this unit: `pass` and `na` should leave `recommendation` empty, while `issue` should use one minimal remediation action. That is intentional to reduce non-actionable narrative text, but it should be treated as a small output-style change when reviewing future homepage findings.

The limits are intentionally tighter than the earlier fragile-unit contracts (`reasoning <= 150`, `recommendation <= 50`, quote <= 50) because homepage output is table-heavy and the observed truncation happened on `batch 1/2`. The goal is to prevent the model from expanding each homepage field into separate explanatory paragraphs.

This is a focused sanity signal, not a broad proof that all homepage parse failures are eliminated. A broader max_parallel=2 flow smoke should still be run before revisiting max_parallel=3/4.
