# Chart-QC Flow Validation Pack

Generated at: `2026-05-16T10:28:00Z`

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

## Chart-QC Version

- Skill id: `6be6d766-3256-4128-9749-39808aaddf08`
- Published version: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- Version label: `0514-complete-json-stability-shangjichafang-mp3-20260516`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `0e437fb2-309a-4bc0-8312-7b6196a81740`
- Case input source: `uploaded_file`
- Case upload filename: `chart-qc-validation.pdf`
- Git SHA at pack build: `b04a444af71d6922b1fbf0f257d6bb9e0fb07ad7`
- Git SHA at execute: `8fc5e7704c93df79ede362debed11e7caf478b40`

## Operator Notes

- Fresh final validation pack: Chart-QC full-flow, Chart-QC cancel, general skill smoke, and medication/PPI smoke were all executed after PR #313 on main.
- The provided real PDF was uploaded under sanitized filename chart-qc-validation.pdf; the local PHI filename/path is intentionally not written to artifacts.

## 1. Chart-QC Full Flow

- Run id: `25c59135-5335-41b1-867f-30ad14bc7efe`
- Case id: `0e437fb2-309a-4bc0-8312-7b6196a81740`
- Status: `success`
- Final outcome: `normal`
- `qc_run.status`: `succeeded`
- Execution path: `v2_declarative`
- Duration: `931411 ms`
- Persisted events: `208`
- Max event gap: `327.932s`
- P95 event gap: `17.979s`
- `runtime_diagnostics`: `3`
- Segment diagnostics: `3`
- Trace `llm_events`: `71`
- Trace warnings: `6`

Top event gaps:

| gap | from seq | from status | from label | to seq | to status | to label |
| ---: | ---: | --- | --- | ---: | --- | --- |
| 327.932s | 7 | `start` | `提取患者信息` | 8 | `done` | `提取患者信息` |
| 58.225s | 179 | `start` | `检索证据` | 180 | `done` | `检索证据` |
| 45.173s | 3 | `start` | `解析 PDF 文档` | 4 | `done` | `解析 PDF 文档` |
| 30.505s | 165 | `start` | `0508核心·全局复核·复核知情同意链条 批次 1/1` | 166 | `done` | `0508核心·全局复核·复核知情同意链条 批次 1/1` |
| 23.096s | 139 | `start` | `0508核心·医嘱单 批次 1/1` | 140 | `done` | `0508核心·医嘱单 批次 1/1` |

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 32 | 30626 ms | 73236 ms | 0 |
| `run_reasoning_units` | 41 | 24191 ms | 62459 ms | 0 |

Semantic retry rows:

| task | segment | retry_attempt | recovered | initial_error | retry_error | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `6` | `1` | `False` | `json_parse_truncated` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `3` | `1` | `False` | `json_parse_failed` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `17` | `1` | `False` | `json_parse_failed` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |

## 2. Chart-QC Cancel Flow

- Run id: `030455d0-a92c-4746-b454-4f92f13cae79`
- Case id: `f4fd2b19-52af-418b-9698-f034b8a9533b`
- Final `review_runs.status`: `cancelled`
- Final `qc_run.status`: `cancelled`
- `qc_run.error_text`: `review_cancelled`
- Execution path: `v2_declarative`
- Persisted events: `7`

## 3. General Skill Smoke

- Skill id: `bf1badb5-706f-4d74-b419-8dac408c7f3c`
- Run id: `293b1337-7ba6-4e93-b9ae-7aba82273bb8`
- Status: `success`
- Duration: `14570 ms`
- Output: `根据查询结果：

| 科室 | 联系人 | 职位 | 电话 | 院区 |
|------|--------|------|------|------|
| 神经内科 | 护士站 | 值班电话 | **021-10086** | 住院楼 A |

如需联系其他部门，请告诉我。`

## 4. Medication Case-Skill Smoke

- Skill id: `0b87c2d0-8688-428b-9754-72faddb2ae45`
- Run id: `1fb5a6db-d08b-4aaf-a797-cc7a7c0107b0`
- Case id: `d1971260-8ff5-43fc-b15e-8653bfebfe0f`
- Status: `success`
- Duration: `488703 ms`
- Persisted events: `54`
- `analysis_result` present: `True`

## Verdict

Flow status: `pass_with_known_warning`.

- Failures: `none`
- Warnings: `chart_qc_segment_diagnostics_present, chart_qc_runtime_diagnostics_present, chart_qc_long_event_gap_observed`
- Decision: `Keep max_parallel=2. Do not enable max_parallel=3 or 4.`
