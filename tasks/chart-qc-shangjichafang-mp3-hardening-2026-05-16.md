# Chart-QC Shangjichafang Max Parallel 3 Hardening

Date: 2026-05-16

## Scope

This branch follows `tasks/chart-qc-shoushu-ruyuan-zhiqing-mp3-hardening-2026-05-16.md`.

It keeps production execution at `max_parallel=2`. It does not enable `max_parallel=3`.

## Published Version

- Source version: `3aa6f0f8-65ee-449f-ad03-abf8d01bf552`
- New version: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- Label: `0514-complete-json-stability-shangjichafang-mp3-20260516`
- Operator output: `tasks/chart-qc-shangjichafang-mp3-json-contract-2026-05-16.json`
- Changed unit:
  - `sd_unit_shangjichafang`: new JSON stability contract after a max_parallel=3 follow-up smoke observed a recovered raw parse failure on 上级医师查房记录 batch `1/1`.

The operator preserved `method_compile_hash`, reused `publish_version()`, and reported `publish_warnings=[]`.

## Smoke Result

Report JSON: `tasks/chart-qc-shangjichafang-mp3-smoke-2026-05-16.json`

Configuration:

- top-10 units from the baseline selection
- `max_parallel=3`
- 3 parallel attempts
- real provider behavior

Aggregate:

- Attempts: 3
- LLM calls: 51
- Transport/provider errors: 0
- Raw JSON parse failures: 3
- Recovered parse failures: 3
- Unrecovered parse failures: 0
- P50 wall time: 138.351s

Audit localization:

- `sd_unit_zhiqingtongyi`, batch `1/2`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`
- `sd_unit_ruyuanjilu`, batch `4/5`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`
- `sd_unit_zhiqingtongyi`, batch `2/2`, `retry_attempt=1`, `retry_reason=json_parse_failure`, `retry_index=0`

## Interpretation

The `sd_unit_shangjichafang` contract removes that specific unit from the observed failure set in this focused sample, but max_parallel=3 is still not clean. Raw parse failures persist in already-hardened high-volume units, especially `sd_unit_zhiqingtongyi` and `sd_unit_ruyuanjilu`.

At this point, continuing to add prompt-only contracts one unit at a time has diminishing returns for max_parallel=3. The failures are recovered, but the raw failure rate is not acceptable for flipping the default.

## Decision

Do not enable `max_parallel=3`.

Keep `max_parallel=2` as the production setting. The newly published contract is still useful because it improves the max_parallel=2 and future-investigation baseline without changing checkpoint ids, schemas, or clinical rule text.

## Recommended Next Step

If max_parallel=3 remains a product goal, shift from prompt-only hardening to structure-level mitigation:

1. Add a per-unit or per-batch override to keep `sd_unit_zhiqingtongyi` and `sd_unit_ruyuanjilu` at smaller batch sizes under parallel execution.
2. Repeat top-10 `max_parallel=3` smoke only after that structure-level mitigation.
3. Keep the acceptance gate unchanged:
   - raw parse failures = 0
   - unrecovered parse failures = 0
   - transport/provider errors = 0

`max_parallel=4` remains deferred.
