# Chart-QC Flow Validation Pack

Generated at: `2026-05-16T17:57:29Z`

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

## Chart-QC Version

- Skill id: `f1f6040f-5f4f-4897-a187-976205419e43`
- Published version: `49d03bf5-c6bc-4895-a4fe-02188aab6681`
- Version label: `0516-package-formal-qc-20260516173858`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `23fe9a68-2230-4caa-80ab-9499c832d1b9`
- Case input source: `uploaded_file`
- Case upload filename: `chart-qc-validation.pdf`
- Git SHA at pack build: `a614fe1049d4f90ff83fab416b8954f06dafc602`
- Git SHA at execute: `a614fe1049d4f90ff83fab416b8954f06dafc602`

## Operator Notes

- Fresh validation after publishing Chart-QC 0516 formal_rules package version 49d03bf5-c6bc-4895-a4fe-02188aab6681 from main a614fe10; max_parallel remains 2; max_parallel=3/4 remains out of scope.

## 1. Chart-QC Full Flow

- Run id: `cafa3ef6-358e-4d08-a7ab-e02fff70333c`
- Case id: `23fe9a68-2230-4caa-80ab-9499c832d1b9`
- Status: `success`
- Final outcome: `normal`
- `qc_run.status`: `succeeded`
- Execution path: `v2_declarative`
- Duration: `1065181 ms`
- Persisted events: `208`
- Max event gap: `305.964s`
- P95 event gap: `21.289s`
- `runtime_diagnostics`: `2`
- Segment diagnostics: `2`
- Trace `llm_events`: `73`
- Trace warnings: `4`

Top event gaps:

| gap | from seq | from status | from label | to seq | to status | to label |
| ---: | ---: | --- | --- | ---: | --- | --- |
| 305.964s | 7 | `start` | `提取患者信息` | 8 | `done` | `提取患者信息` |
| 95.455s | 175 | `done` | `质控单元 35/35：卫健委2025·系统数据边界与核心制度分流` | 176 | `done` | `内涵质控·核心文书一致性与证据支撑 批次 1/1` |
| 36.900s | 95 | `start` | `0508核心·手术记录 批次 1/1` | 96 | `done` | `0508核心·手术记录 批次 1/1` |
| 35.301s | 179 | `start` | `检索证据` | 180 | `done` | `检索证据` |
| 34.859s | 3 | `start` | `解析 PDF 文档` | 4 | `done` | `解析 PDF 文档` |

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 33 | 30349 ms | 78341 ms | 0 |
| `run_reasoning_units` | 43 | 28913 ms | 88241 ms | 0 |

Semantic retry rows:

| task | segment | retry_attempt | recovered | initial_error | retry_error | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `4` | `1` | `False` | `json_parse_truncated` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `6` | `1` | `False` | `json_parse_failed` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `26` | `1` | `True` | `json_parse_failed` | `None` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `22` | `1` | `True` | `json_parse_truncated` | `None` | `json_parse_failure` | 0 | 200 | none |
| `run_reasoning_units` | `2/5` | `1` | `None` | `None` | `None` | `json_parse_failure` | 0 | 200 | none |
| `run_reasoning_units` | `1/1` | `1` | `None` | `None` | `None` | `json_parse_failure` | 0 | 200 | none |

## 2. Chart-QC Cancel Flow

- Run id: `99fc0ca4-b49c-4102-b848-6686e74b430d`
- Case id: `23fe9a68-2230-4caa-80ab-9499c832d1b9`
- Final `review_runs.status`: `cancelled`
- Final `qc_run.status`: `cancelled`
- `qc_run.error_text`: `review_cancelled`
- Execution path: `v2_declarative`
- Persisted events: `7`

## 3. General Skill Smoke

- Skill id: `bf1badb5-706f-4d74-b419-8dac408c7f3c`
- Run id: `860cec9b-c5eb-41a9-b8db-735667a73a0f`
- Status: `success`
- Duration: `7368 ms`
- Output: `根据医院通讯录查询结果：

| 科室 | 联系人 | 职位 | 电话 | 地点 |
|------|--------|------|------|------|
| 神经内科 | 护士站 | 值班电话 | **021-10086** | 住院楼 A |

如有其他需要，请随时告诉我！`

## 4. Medication Case-Skill Smoke

- Skill id: `0b87c2d0-8688-428b-9754-72faddb2ae45`
- Run id: `0006e804-bd18-4ab4-b7e9-dda252f2dff2`
- Case id: `23fe9a68-2230-4caa-80ab-9499c832d1b9`
- Status: `success`
- Duration: `348445 ms`
- Persisted events: `54`
- `analysis_result` present: `True`

## Verdict

Flow status: `pass_with_known_warning`.

- Failures: `none`
- Warnings: `chart_qc_segment_diagnostics_present, chart_qc_runtime_diagnostics_present, chart_qc_long_event_gap_observed`
- Decision: `Keep max_parallel=2. Do not enable max_parallel=3 or 4.`
