# Runtime Execution Budget Calibration Gate C1

- schema: `execution_budget_calibration_gate_c1_v1`
- generated_at: `2026-07-10T17:43:48.240900+00:00`
- baseline: `tasks/runtime-execution-budget-baseline-d1-2026-07-11.json`
- status: `ready_for_manual_review`
- review_verdict: `待人工评审`
- profile_values_frozen: `false`
- proceed_to_a1b: `false`
- d1_complete: `true`
- proceed_to_d2: `false`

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
| default_agent | 5 | 0 | 0 | 0 | covered |
| ordinary_tool_runtime | 8 | 7 | 29 | 1 | covered |
| artifact_heavy | 5 | 5 | 127 | 1 | covered |
| clinical_contract | 6 | 6 | 135 | 1 | covered |

## Exact Shadow Runs

| run | skill | family | frame | work | task | discovery | child | LLM |
|---|---|---|---:|---:|---:|---:|---:|---:|
| 394b6871-309d-49b5-86b8-69faf7a7c39f | Default Agent Chat | default_agent | 5 | 0 | 5 | 0 | 0 | 5 |
| 1e3bcb8d-23a3-4301-9f7f-320902fcd452 | 领域调研助手（Task Tools 试点） | ordinary_tool_runtime | 2 | 0 | 2 | 0 | 0 | 3 |
| 2ae87b83-f1d9-44d5-bc46-a268f21a7630 | Search KB Evidence Token Demo | ordinary_tool_runtime | 1 | 1 | 0 | 0 | 0 | 2 |
| e44bf4ff-e37b-4472-9190-d2dcc6d4e5ab | pptx-generator2 | artifact_heavy | 21 | 21 | 0 | 0 | 0 | 15 |
| 9df37c1a-6999-48da-97a3-041b6878d3a0 | PPI-Single Agentic点评 | clinical_contract | 14 | 14 | 0 | 0 | 0 | 12 |
| 9ed64b45-7f66-4453-b3ac-aa07baac354f | Default Agent Chat | default_agent | 0 | 0 | 0 | 0 | 0 | 1 |
| f14235dc-861c-43cb-b91b-64876729b6c7 | Default Agent Chat | default_agent | 6 | 0 | 6 | 0 | 0 | 3 |
| 40ea4659-78a5-4df6-97ee-c9120945001d | Default Agent Chat | default_agent | 1 | 0 | 0 | 1 | 0 | 2 |
| 73fb3baf-8f41-4642-88cd-aeb9ca22e57f | Default Agent Chat | default_agent | 2 | 0 | 0 | 1 | 1 | 3 |
| 2538a029-87d3-4f49-98c8-41a8a16c0b45 | Search KB Evidence Token Demo | ordinary_tool_runtime | 2 | 2 | 0 | 0 | 0 | 3 |
| 23dbb995-a8a3-4f73-837c-7d702552229e | Search KB Evidence Token Demo | ordinary_tool_runtime | 2 | 2 | 0 | 0 | 0 | 3 |
| ed654094-0b1b-4867-a2dc-c3594305665d | Search KB Evidence Token Demo | ordinary_tool_runtime | 4 | 4 | 0 | 0 | 0 | 4 |
| 4ccace5c-d48a-4d63-8f30-228671eb77d9 | Web Search Smoke Researcher | ordinary_tool_runtime | 10 | 10 | 0 | 0 | 0 | 11 |
| 4485c121-5806-4c23-987a-4ef13b6b7610 | architecture-diagram | ordinary_tool_runtime | 8 | 8 | 0 | 0 | 0 | 8 |
| bda743c3-bdf6-4a7d-a06c-559465b11eed | pptx-generator2 | artifact_heavy | 30 | 30 | 0 | 0 | 0 | 23 |
| e87f07f0-e3e6-432e-b8ef-c6ecc6eeb34f | minimax-xlsx | artifact_heavy | 39 | 39 | 0 | 0 | 0 | 29 |
| 27d51e10-661b-47b4-b0b4-6f825706d5c8 | Medication Table File Check Spike | artifact_heavy | 6 | 6 | 0 | 0 | 0 | 5 |
| 0b2e457c-212f-47bb-a175-fb4e85417801 | html-ppt | artifact_heavy | 31 | 31 | 0 | 0 | 0 | 22 |
| 60ad6796-4ab2-4df0-afde-3b0c34a4a05f | PPI-Single Agentic点评 | clinical_contract | 18 | 18 | 0 | 0 | 0 | 13 |
| 556dee06-2224-410a-9808-91ecb8f41332 | PPI-Single Agentic点评 | clinical_contract | 15 | 15 | 0 | 0 | 0 | 12 |
| 314ed02e-d7e2-45e0-9b59-2eaa35d6141b | 病历质控new | clinical_contract | 12 | 12 | 0 | 0 | 0 | 8 |
| 3c8421c3-0909-44df-b450-b9d59245a9c8 | PPI-Single Agentic点评V2 | clinical_contract | 16 | 16 | 0 | 0 | 0 | 14 |
| 3c54791a-be26-4b82-9dd5-fb06da8d7b50 | 医保申诉 | clinical_contract | 60 | 60 | 0 | 0 | 0 | 47 |
| 349f9dae-b31b-4d02-99fe-3b392fa50a56 | 领域调研助手（Task Tools 试点） | ordinary_tool_runtime | 5 | 2 | 3 | 0 | 0 | 6 |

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


## Data Limitations

- historical trace classifications are best-effort and do not include exact LLM rounds
- family percentile calibration must not be inferred from missing or zero-WORK shadow workloads
- a statistical sample-depth threshold has not been approved; the current exact sample count is evidence, not a profile value

## Next Actions

1. manually review D1 workload diversity, variance, cost, artifact validation, and retained failures
2. review and harden Yibao terminal-artifact prompting before approving the clinical D2 stratum
3. approve or amend the D2 sample manifest in a separate decision; do not freeze profiles or enable A1b
