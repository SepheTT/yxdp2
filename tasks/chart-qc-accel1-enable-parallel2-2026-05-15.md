# Chart-QC Accel-1 Parallel=2 Enablement

Date: 2026-05-15

## Summary

Enabled Accel-1 for the published chart-QC skill by cloning the current published version and publishing the clone with `reasoning_schema.max_parallel = 2`.

This did not change chart-QC clinical content:

- `method_compile_hash` was preserved.
- existing dry-run approval metadata was preserved.
- only chart-QC skill version fields were changed.
- global runtime defaults were not changed.

## Published Version

| Field | Value |
| --- | --- |
| skill_id | `6be6d766-3256-4128-9749-39808aaddf08` |
| source_skill_version_id | `2a94ca3f-a4cf-44d5-b414-d4dcec22f633` |
| source_version_label | `0514-complete-20260514015215` |
| new_skill_version_id | `224d2782-0341-460a-a3d7-b3f3b62477d8` |
| new_version_label | `0514-complete-accel1-parallel2-20260515` |
| max_parallel | `2` |
| publish_warnings | none |

## Changed Persisted Paths

- `reasoning_schema_json.max_parallel`
- `runtime_bundle_json.reasoning_schema.max_parallel`
- `authoring_bundle_json.reasoning_schema.max_parallel`

## Verification

- Script dry-run confirmed only the expected JSON paths would change.
- Execute mode inserted and published the cloned version through `publish_version`.
- Database verification confirmed:
  - exactly one published chart-QC version remains
  - published version is `224d2782-0341-460a-a3d7-b3f3b62477d8`
  - `reasoning_schema.max_parallel = 2`

JSON evidence: `tasks/chart-qc-accel1-enable-parallel2-2026-05-15.json`.
