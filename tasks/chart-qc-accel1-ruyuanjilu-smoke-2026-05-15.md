# Chart-QC Accel-1 Ruyuanjilu Focus Smoke

Date: 2026-05-15
Branch: `codex/chart-qc-accel1-ruyuanjilu-smoke`
Scope: focused real-provider smoke for `sd_unit_ruyuanjilu`; no published skill
version was changed.

## Why This Smoke Ran

The broader Accel-1 smoke showed strong wall-clock improvement with
`max_parallel=2`, but the parallel attempt had two JSON parse failures in
`sd_unit_ruyuanjilu`. This focused smoke checks whether that failure is unique
to parallel execution or already present in serial stochastic behavior.

## Setup

- Source run: `8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c`
- Skill: `6be6d766-3256-4128-9749-39808aaddf08`
- Skill version: `2a94ca3f-a4cf-44d5-b414-d4dcec22f633`
- Version label: `0514-complete-20260514015215`
- Selected unit: `sd_unit_ruyuanjilu`
- Section cache: `28` section files from `case_document_sections`
- Real provider mode: `LLM_MOCK_MODE=false`

## Results

| Mode | Attempts | LLM Calls | P50 Wall Time | Transport Errors | JSON Parse Failures | Findings |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| serial max_parallel=1 | 3 | 15 | 140.2s | 0 | 1 | 8 / 12 / 9 |
| parallel max_parallel=2 | 3 | 15 | 123.0s | 0 | 1 | 9 / 7 / 10 |

Parallel-2 vs serial P50 wall-clock improvement for this single unit: `12.21%`.

LLM audit verification:

- `llm_call_audit` rows: `30`
- HTTP/provider error rows: `0`
- HTTP status code distribution: `200 = 30`

## Interpretation

Provider transport gate: pass.

No 429, 5xx, timeout, or transport-level provider failure appeared in either
serial or parallel attempts.

Parser stability finding: parse failures are not unique to parallelism.

- Serial: `1 / 15` LLM calls produced `json_parse_failed`.
- Parallel-2: `1 / 15` LLM calls produced `json_parse_failed`.

The earlier broad smoke's parser failures should not be attributed solely to
concurrency. `sd_unit_ruyuanjilu` is intrinsically parser-fragile with the
current prompt/model combination.

## Decision

Do not enable full production Accel-1 parallelism yet.

This focused smoke reduces the suspicion that parallelism alone caused parser
failures, but it also confirms the heaviest unit still has stochastic JSON
stability problems. Before a production rollout:

1. Harden `sd_unit_ruyuanjilu` output constraints or parser recovery.
2. Re-run the broad top-10 smoke after that hardening.
3. Keep `reasoning_schema.max_parallel` default at `1` for published skills.

Raw machine-readable report:

- `tasks/chart-qc-accel1-ruyuanjilu-smoke-2026-05-15.json`
