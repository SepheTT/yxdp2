# Chart-QC Flow Validation Pack

Generated at: `2026-05-16T05:37:57Z`

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

## Chart-QC Version

- Skill id: `6be6d766-3256-4128-9749-39808aaddf08`
- Published version: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- Version label: `0514-complete-json-stability-shangjichafang-mp3-20260516`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `c59d45b3-32d9-4072-af92-1e150b86f7ff`
- Case input source: `uploaded_file`
- Case upload filename: `chart-qc-validation.pdf`

## Operator Notes

- The Chart-QC full-flow and cancel runs used the provided real PDF uploaded under sanitized filename chart-qc-validation.pdf; the local PHI filename/path is intentionally not written to artifacts.
- Fresh medication smoke attempts were not used as the final cross-skill gate because the current default PPI target is blocked by a data/config issue (skill_rules_non_actionable); this pack references the same-day successful medication smoke run 26ca5ecc-2fce-40e5-bf63-c736b0370962 instead.

## 1. Chart-QC Full Flow

- Run id: `822793af-ec38-4867-b54d-4a7035f79646`
- Status: `success`
- Final outcome: `normal`
- `qc_run.status`: `succeeded`
- Execution path: `v2_declarative`
- Duration: `1053625 ms`
- Persisted events: `208`
- Max event gap: `272.181s`
- P95 event gap: `21.438s`
- `runtime_diagnostics`: `3`
- Segment diagnostics: `3`
- Trace `llm_events`: `71`
- Trace warnings: `8`

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 33 | 31338 ms | 75340 ms | 0 |
| `run_reasoning_units` | 41 | 30035 ms | 84456 ms | 0 |

Semantic retry rows:

| task | segment | retry_attempt | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `4` | `1` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `14` | `1` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `16` | `1` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `15` | `1` | `json_parse_failure` | 0 | 200 | none |

## 2. Chart-QC Cancel Flow

- Run id: `72410b0c-935e-49ab-aec2-e172ec842542`
- Final `review_runs.status`: `cancelled`
- Final `qc_run.status`: `cancelled`
- `qc_run.error_text`: `review_cancelled`
- Execution path: `v2_declarative`
- Persisted events: `7`

## 3. General Skill Smoke

- Skill id: `bf1badb5-706f-4d74-b419-8dac408c7f3c`
- Run id: `750a8c3a-ed62-42b4-b5ff-4e19650b03d7`
- Status: `success`
- Duration: `9363 ms`
- Output: `根据查询结果，神经内科护士站的电话是：

📞 **021-10086**

- **部门**：神经内科
- **岗位**：护士站（值班电话）
- **位置**：住院楼 A

如有其他需要，请随时告知！`

## 4. Medication Case-Skill Smoke

- Skill id: `18fe115b-9344-43f2-8d6a-63cbbbdb7c09`
- Run id: `26ca5ecc-2fce-40e5-bf63-c736b0370962`
- Status: `success`
- Duration: `186435 ms`
- Persisted events: `54`
- `analysis_result` present: `True`

## Verdict

Flow status: `pass_with_known_warning`.

- Failures: `none`
- Warnings: `chart_qc_segment_diagnostics_present, chart_qc_runtime_diagnostics_present`
- Decision: `Keep max_parallel=2. Do not enable max_parallel=3 or 4.`
