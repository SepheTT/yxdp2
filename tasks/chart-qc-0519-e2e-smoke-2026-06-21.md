# Chart-QC Flow Validation Pack

Generated at: `2026-06-20T18:30:23Z`

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

## Chart-QC Version

- Skill id: `64318bb8-a7e6-4caf-ac65-92c92d441952`
- Published version: `5bd93710-8608-4581-af34-88883a537ac2`
- Version label: `0519-package-rules-20260602124304`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `6873ffc7-39c4-4675-b197-f5f0c34a1201`
- Case input source: `uploaded_file`
- Case upload filename: `chart-qc-0519-synthetic-full-inpatient.pdf`
- Git SHA at pack build: `226d16b8eb192825d2903e1acbb29267bcd792c3`
- Git SHA at execute: `226d16b8eb192825d2903e1acbb29267bcd792c3`

## Operator Notes

- PHI boundary: local source PDF path and real patient identifiers are not written to output artifacts.
- Synthetic PDF generated from backend/tests/fixtures/chart_qc/new3_shandong/cases/shared_full_inpatient_synthetic_v1.txt; no real patient data.

## 1. Chart-QC Full Flow

- Run id: `910507f6-cf47-49f6-947a-9d8542f823f4`
- Case id: `6873ffc7-39c4-4675-b197-f5f0c34a1201`
- Status: `success`
- Final outcome: `insufficient_info`
- `qc_run.status`: `succeeded`
- Execution path: `v2_declarative`
- Actual LLM models (`llm_call_audit`): `qwen3.6-27b`
- `qc_run.model_name` manifest fallback: `MiniMax-M2.7`
- Duration: `99950 ms`
- Persisted events: `150`
- Max event gap: `11.921s`
- P95 event gap: `5.138s`
- `runtime_diagnostics`: `0`
- Segment diagnostics: `0`
- Trace `llm_events`: `24`
- Trace warnings: `1`

Top event gaps:

| gap | from seq | from status | from label | to seq | to status | to label |
| ---: | ---: | --- | --- | ---: | --- | --- |
| 11.921s | 105 | `start` | `0519·病历书写 批次 1/1` | 106 | `done` | `0519·病历书写 批次 1/1` |
| 8.543s | 3 | `start` | `解析 PDF 文档` | 4 | `done` | `解析 PDF 文档` |
| 6.362s | 39 | `start` | `0519·操作 批次 1/1` | 40 | `done` | `0519·操作 批次 1/1` |
| 6.203s | 117 | `done` | `质控单元 22/23：0519·病历首页管理` | 118 | `done` | `0519·知情告知 批次 1/1` |
| 5.960s | 55 | `start` | `0519·护理 批次 1/1` | 56 | `done` | `0519·合理用药 批次 1/1` |

LLM audit breakdown:

| task | model | calls | avg elapsed | max elapsed | error rows |
| --- | --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | `qwen3.6-27b` | 1 | 3270 ms | 3270 ms | 0 |
| `run_reasoning_units` | `qwen3.6-27b` | 22 | 7321 ms | 13760 ms | 0 |

## Verdict

Flow status: `pass`.

- Failures: `none`
- Warnings: `none`
- Decision: `Keep max_parallel=2. Do not enable max_parallel=3 or 4.`
