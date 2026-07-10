# Runtime Execution Budget Calibration Gate C1

- schema: `execution_budget_calibration_gate_c1_v1`
- generated_at: `2026-07-10T07:40:12.899812+00:00`
- baseline: `tasks/runtime-execution-budget-baseline-2026-07-10.json`
- status: `not_ready`
- review_verdict: `不接受`
- profile_values_frozen: `false`
- proceed_to_a1b: `false`

## Hard Caps

These platform safety caps are confirmed independently of profile calibration.

| dimension | hard cap |
|---|---:|
| frame_model_tool_calls | 300 |
| profile_custom_llm_rounds | 300 |
| code_executions | 40 |
| default_agent_child_runs | 2 |
| platform_child_runs | 3 |
| frame_wall_time_seconds | 3600 |
| finalization_llm_rounds_reserved | 1 |

## Shadow Coverage

| family | exact success | WORK samples | WORK calls | minimum WORK samples | result |
|---|---:|---:|---:|---:|---|
| default_agent | 1 | 0 | 0 | 0 | covered |
| ordinary_tool_runtime | 2 | 1 | 1 | 1 | covered |
| artifact_heavy | 0 | 0 | 0 | 1 | missing |
| clinical_contract | 0 | 0 | 0 | 1 | missing |

## Exact Shadow Runs

| run | skill | family | frame | work | task | discovery | child | LLM |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 394b6871-309d-49b5-86b8-69faf7a7c39f | Default Agent Chat | default_agent | 5 | 0 | 5 | 0 | 0 | 5 |
| 1e3bcb8d-23a3-4301-9f7f-320902fcd452 | 领域调研助手（Task Tools 试点） | ordinary_tool_runtime | 2 | 0 | 2 | 0 | 0 | 3 |
| 2ae87b83-f1d9-44d5-bc46-a268f21a7630 | Search KB Evidence Token Demo | ordinary_tool_runtime | 1 | 1 | 0 | 0 | 0 | 2 |

## Profile Decision

| candidate | value | decision |
|---|---|---|
| quick |  | deferred |
| standard |  | deferred |
| extended |  | deferred |
| Default Agent profile |  | deferred |
| adaptive parameters |  | deferred |

Code execution successful-run distribution: `{"count": 31, "max": 21, "min": 0, "p50": 1, "p75": 3, "p90": 5, "p95": 19, "p99": 21}`

The code execution hard cap remains 40. Its business default is not frozen by this gate.

## Blockers

- missing exact successful WORK workload for family: artifact_heavy
- missing exact successful WORK workload for family: clinical_contract
- Approved artifact-heavy and clinical-contract pilots require sandbox filesystem/command tools; nsjail is absent, the Docker daemon is unavailable on the current colima context, and colima is stopped. Protected Colima data was not modified.

## Data Limitations

- historical trace classifications are best-effort and do not include exact LLM rounds
- family percentile calibration must not be inferred from missing or zero-WORK shadow workloads
- a statistical sample-depth threshold has not been approved; the current exact sample count is evidence, not a profile value

## Next Actions

1. restore an approved sandbox backend without resetting or recreating protected Colima data
2. run one real artifact-heavy WORK workload and one real clinical-contract WORK workload with shadow enabled
3. rerun the read-only baseline and this C1 gate receipt
4. manually review sample depth, percentile coverage, truncation counts, and only then freeze profile candidates
