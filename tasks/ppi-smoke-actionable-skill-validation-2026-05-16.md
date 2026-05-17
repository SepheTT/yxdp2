# PPI Smoke Actionable Skill Validation

Date: 2026-05-16

## Scope

This note closes the non-Chart-QC medication smoke blocker observed while
building `tasks/chart-qc-flow-validation-pack-2026-05-16.*`.

`max_parallel=3/4` remains out of scope.

## Root Cause

The validation script defaulted to skill
`18fe115b-9344-43f2-8d6a-63cbbbdb7c09` (`PPI点评`). The current local DB has only
one published version for that skill:

- version: `c7123978-617c-4e5c-8976-6655f9e4b903`
- label: `v1.0.0`
- `compiled_dsl_json.rules`: `0`
- actionable rules (`runtime_enabled is not false` and `emits_finding is not
  false`): `0`

The runtime correctly failed closed with `skill_rules_non_actionable`.

## Fix

`scripts/chart_qc_flow_validation.py` now defaults medication smoke to the
published actionable PPI case skill:

- skill: `0b87c2d0-8688-428b-9754-72faddb2ae45`
- version: `6cba6a99-4dab-47cd-9c3f-68fe66b87771`
- label: `v2026.05.08-v0`
- runtime adapter: `clinical_case`
- actionable rules (`runtime_enabled is not false` and `emits_finding is not
  false`): `6`

The script also runs a DB preflight before creating medication smoke runs. If an
operator passes a medication skill whose latest published version has zero
actionable compiled rules, using the same `runtime_enabled` / `emits_finding`
shape expected by the stricter medication runtime path, the script fails
immediately with a direct error instead of waiting for the worker to fail later.

## Validation

Fresh medication smoke:

- run id: `881124ef-314d-4f08-9617-15ab013e6a86`
- skill id: `0b87c2d0-8688-428b-9754-72faddb2ae45`
- status: `success`
- duration: `271277 ms`
- `qc_run.status`: `succeeded`
- `runtime_diagnostic_count`: `0`
- `segment_diagnostic_count`: `0`

The Chart-QC validation pack was regenerated to use this fresh medication smoke
run instead of the earlier same-day reference run.
