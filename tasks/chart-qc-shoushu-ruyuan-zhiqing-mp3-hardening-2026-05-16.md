# Chart-QC Max Parallel 3 Follow-Up Hardening

Date: 2026-05-16

## Scope

This branch followed the max_parallel=3 probe recorded in `tasks/chart-qc-maxparallel3-probe-2026-05-16.md`.

It keeps production execution at `max_parallel=2`. It does not enable `max_parallel=3` by default.

## Published Versions

### Step 1: Shoushujilu + Ruyuanjilu

- Source version: `ff15c756-de7a-48e0-a52c-13185bfccef2`
- New version: `26769c5a-b2e0-426a-b8eb-f63b671eaa42`
- Label: `0514-complete-json-stability-shoushu-ruyuan-mp3-20260516`
- Operator output: `tasks/chart-qc-shoushu-ruyuan-mp3-json-contract-2026-05-16.json`
- Changed units:
  - `sd_unit_shoushujilu`: new JSON stability contract for the max_parallel=3 recovered parse failure on 手术记录 batch `1/1`.
  - `sd_unit_ruyuanjilu`: tightened existing contract for the max_parallel=3 recovered truncation on 入院记录 batch `2/5`.

### Step 2: Zhiqingtongyi Tightening

- Source version: `26769c5a-b2e0-426a-b8eb-f63b671eaa42`
- New version: `3aa6f0f8-65ee-449f-ad03-abf8d01bf552`
- Label: `0514-complete-json-stability-zhiqing-mp3-20260516`
- Operator output: `tasks/chart-qc-zhiqing-mp3-json-contract-2026-05-16.json`
- Changed unit:
  - `sd_unit_zhiqingtongyi`: tightened existing contract after the first post-Step-1 max_parallel=3 smoke still observed a recovered parse failure on batch `2/2`.

Both operator executions preserved `method_compile_hash`, reused `publish_version()`, and reported `publish_warnings=[]`.

## Smoke Results

### After Step 1

Report JSON: `tasks/chart-qc-shoushu-ruyuan-mp3-smoke-2026-05-16.json`

Configuration:

- top-10 units from the baseline selection
- `max_parallel=3`
- 3 parallel attempts
- real provider behavior

Aggregate:

- Attempts: 3
- LLM calls: 49
- Transport/provider errors: 0
- Raw JSON parse failures: 1
- Recovered parse failures: 1
- Unrecovered parse failures: 0
- P50 wall time: 108.101s

Audit localization:

- `sd_unit_zhiqingtongyi`, batch `2/2`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`

Interpretation:

The Step-1 contracts removed the observed `sd_unit_shoushujilu` and `sd_unit_ruyuanjilu` failures from this focused sample, but max_parallel=3 was still not clean because `sd_unit_zhiqingtongyi` failed once and recovered.

### After Step 2

Report JSON: `tasks/chart-qc-zhiqing-mp3-smoke-2026-05-16.json`

Configuration:

- top-10 units from the baseline selection
- `max_parallel=3`
- 3 parallel attempts
- real provider behavior

Aggregate:

- Attempts: 3
- LLM calls: 50
- Transport/provider errors: 0
- Raw JSON parse failures: 2
- Recovered parse failures: 2
- Unrecovered parse failures: 0
- P50 wall time: 152.426s

Audit localization:

- `sd_unit_zhiqingtongyi`, batch `2/2`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`
- `sd_unit_shangjichafang`, batch `1/1`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`

Interpretation:

The second smoke did not meet the bar for enabling max_parallel=3. All parse failures recovered and there were no transport/provider errors, but raw parse failures still appear under max_parallel=3. The instability also moved to an additional top-10 unit (`sd_unit_shangjichafang`), which indicates prompt-only hardening of a few known units is not yet enough to safely flip the default.

## Decision

Do not enable `max_parallel=3` yet.

Keep the current published runtime at `max_parallel=2` while preserving the new contracts, because they are neutral to max_parallel=2 and improve the next investigation baseline.

## Recommended Next Step

If continuing the max_parallel=3 track:

1. Harden `sd_unit_shangjichafang`.
2. Consider a stronger non-prompt mitigation for `sd_unit_zhiqingtongyi` batch `2/2`, such as reducing its batch size or isolating the second batch shape, because a tighter prompt contract alone still produced a recovered parse failure.
3. Repeat top-10 `max_parallel=3` smoke with the same 3-attempt gate.
4. Only consider enabling `max_parallel=3` after a clean sample with:
   - raw parse failures = 0
   - unrecovered parse failures = 0
   - transport/provider errors = 0

`max_parallel=4` remains deferred.
