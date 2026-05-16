# Chart-QC Flow Validation Pack

Generated at: `2026-05-16T16:38:04Z`

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

## Chart-QC Version

- Skill id: `f1f6040f-5f4f-4897-a187-976205419e43`
- Published version: `d7429633-38d7-4cbb-bba5-587761932499`
- Version label: `0516-package-formal-qc-20260516154909`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `50c81cf0-9cb0-4f2a-8f21-c7585f6e67c3`
- Case input source: `uploaded_file`
- Case upload filename: `chart-qc-0516-validation.pdf`
- Git SHA at pack build: `5bc7c6ce4d07c2aaa5abee91b0b9399383c59f27`
- Git SHA at execute: `5bc7c6ce4d07c2aaa5abee91b0b9399383c59f27`

## Operator Notes

- Fresh 0516 validation pack: full/cancel/general/medication paths executed after PR3 KB binding materialization fix; max_parallel=2 remains unchanged.
- PHI boundary: local source PDF path and real patient identifiers are not written to output artifacts.

## 1. Chart-QC Full Flow

- Run id: `67e9309e-819e-41da-b8e5-97a1f3364bf7`
- Case id: `50c81cf0-9cb0-4f2a-8f21-c7585f6e67c3`
- Status: `success`
- Final outcome: `normal`
- `qc_run.status`: `succeeded`
- Execution path: `v2_declarative`
- Duration: `928811 ms`
- Persisted events: `208`
- Max event gap: `327.324s`
- P95 event gap: `16.870s`
- `runtime_diagnostics`: `4`
- Segment diagnostics: `4`
- Trace `llm_events`: `73`
- Trace warnings: `8`

Top event gaps:

| gap | from seq | from status | from label | to seq | to status | to label |
| ---: | ---: | --- | --- | ---: | --- | --- |
| 327.324s | 7 | `start` | `提取患者信息` | 8 | `done` | `提取患者信息` |
| 51.307s | 67 | `start` | `0508核心·有创诊疗操作记录 批次 1/1` | 68 | `done` | `0508核心·有创诊疗操作记录 批次 1/1` |
| 40.892s | 59 | `start` | `0508核心·会诊记录 批次 1/1` | 60 | `done` | `0508核心·疑难病例讨论记录 批次 1/1` |
| 40.756s | 3 | `start` | `解析 PDF 文档` | 4 | `done` | `解析 PDF 文档` |
| 27.409s | 179 | `start` | `检索证据` | 180 | `done` | `检索证据` |

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 34 | 31728 ms | 166126 ms | 0 |
| `run_reasoning_units` | 43 | 23584 ms | 81827 ms | 0 |

Semantic retry rows:

| task | segment | retry_attempt | recovered | initial_error | retry_error | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `6` | `1` | `False` | `json_parse_truncated` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `7` | `1` | `False` | `json_parse_failed` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `8` | `1` | `False` | `json_parse_truncated` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `4` | `1` | `False` | `json_parse_failed` | `json_parse_failed` | `json_parse_failure` | 0 | 200 | none |
| `extract_segment_facts` | `27` | `1` | `True` | `json_parse_failed` | `None` | `json_parse_failure` | 0 | 200 | none |
| `run_reasoning_units` | `1/1` | `1` | `None` | `None` | `None` | `json_parse_failure` | 0 | 200 | none |
| `run_reasoning_units` | `1/1` | `1` | `None` | `None` | `None` | `json_parse_failure` | 0 | 200 | none |

## 2. Chart-QC Cancel Flow

- Run id: `7ee054fc-e9fb-4e58-b350-3b03bb8a6385`
- Case id: `50c81cf0-9cb0-4f2a-8f21-c7585f6e67c3`
- Final `review_runs.status`: `cancelled`
- Final `qc_run.status`: `cancelled`
- `qc_run.error_text`: `review_cancelled`
- Execution path: `v2_declarative`
- Persisted events: `7`

## 3. General Skill Smoke

- Skill id: `bf1badb5-706f-4d74-b419-8dac408c7f3c`
- Run id: `346a1b91-1a50-4255-bdc8-815bb045fdb9`
- Status: `success`
- Duration: `9837 ms`
- Output: `根据医院通讯录，查询到：

**神经内科护士站**
- 📞 值班电话：**021-10086**
- 📍 位置：住院楼 A

如有其他需要查询的科室联系方式，请告诉我。`

## 4. Medication Case-Skill Smoke

- Skill id: `0b87c2d0-8688-428b-9754-72faddb2ae45`
- Run id: `c9469ab5-4515-4a6f-a988-1937d6ce6c1e`
- Case id: `50c81cf0-9cb0-4f2a-8f21-c7585f6e67c3`
- Status: `success`
- Duration: `375257 ms`
- Persisted events: `54`
- `analysis_result` present: `True`

## Verdict

Flow status: `pass_with_known_warning`.

- Failures: `none`
- Warnings: `chart_qc_segment_diagnostics_present, chart_qc_runtime_diagnostics_present, chart_qc_long_event_gap_observed`
- Decision: `Keep max_parallel=2. Do not enable max_parallel=3 or 4.`
