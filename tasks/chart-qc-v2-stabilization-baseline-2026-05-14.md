# Chart QC V2 Stabilization Baseline

Date: 2026-05-14
Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
Generated at: `2026-05-14T15:45:36.556778+00:00`

## 1. Sample

| Metric | Value |
| --- | --- |
| selection_mode | explicit_run_ids |
| run_count | 7 |
| preferred_minimum_run_count | 10 |
| sample_too_small | True |
| missing_run_ids | none |

> Warning: N < 10. Performance conclusions are provisional.

## 2. Stabilization Metrics

| Metric | P50 | P95 | Max |
| --- | --- | --- | --- |
| wall_clock_duration | 467.0s | 1340.5s | 1356.1s |
| max_silent_interval_between_events | 467.0s | 1340.5s | 1356.1s |
| cancel_requested_to_terminal | n/a | n/a | n/a |

Active non-terminal chart-QC runs now: **0**
Cancel latency unmeasurable runs: **2**

## 3. JSON Parse Failures

Raw failure entries: **7**
Unique failure identities: **5**
Grouped signatures: **4**

Entry count is the raw observation count; global unique identities dedupe by run plus unit/node plus code. Per-row distinct identities are scoped to that source group and should not be summed.
| Source | Node/Task | Code | Entries | Distinct In Group | Run Count | Run IDs |
| --- | --- | --- | --- | --- | --- | --- |
| trace.llm_events | run_reasoning_units | llm_output_parse_failed | 2 | 2 | 1 | 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c |
| trace.runtime_diagnostics | run_reasoning_units | llm_output_parse_failed | 2 | 2 | 1 | 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c |
| trace.warnings | run_reasoning_units | llm_output_parse_failed | 2 | 2 | 1 | 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c |
| warning_text | review_run | json_parse_failure | 1 | 1 | 1 | 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c |

## 4. LLM Audit / Cost Profile

| Metric | Value |
| --- | --- |
| audit_attempt_count | 0 |
| error_attempt_count | 0 |
| http_or_timeout_error_count | 0 |
| total_tokens | 0 |
| prompt_tokens_available | False |
| prompt_text_available | False |
| response_text_available | False |
| prompt_text_columns_present | none |
| response_text_columns_present | none |

No llm_call_audit rows found for selected runs.

## 5. Accel-0 Unit Profile

| Metric | Value |
| --- | --- |
| unit_level_trace_available | True |
| selected_section_ids_available | False |

| Unit | Calls | Total Latency | Max Latency | Prompt Chars | Response Chars | Parse Failures | Checkpoint IDs |
| --- | --- | --- | --- | --- | --- | --- | --- |
| sd_unit_ruyuanjilu | 15 | 172.8s | 41.8s | 141808 | 8986 | 10 | SD-0016, SD-0017, SD-0018, SD-0019, SD-0020 ... |
| sd_unit_zhiqingtongyi | 6 | 116.5s | 95.3s | 72907 | 2962 | 5 | SD-0061, SD-0062, SD-0063, SD-0064, SD-0065 ... |
| sd_unit_section | 6 | 108.8s | 96.5s | 61165 | 2886 | 4 | SD-0035, SD-0036, SD-0037, SD-0038 |
| bz0508_system_data_boundary | 3 | 97.8s | 96.8s | 32799 | 6670 | 2 | BZ0508-SYS-001, BZ0508-SYS-002 |
| sd_unit_yizhudan | 3 | 69.1s | 68.2s | 36302 | 1884 | 2 | SD-0067, SD-0068, SD-0069 |
| sd_unit_huizhenjilu | 3 | 45.3s | 44.5s | 19760 | 1717 | 2 | SD-0041, SD-0042, SD-0043 |
| bz0508_semantic_core_quality | 3 | 44.6s | 43.7s | 32660 | 2665 | 2 | BZ0508-SEM-001, BZ0508-SEM-002, BZ0508-SEM-003 |
| sd_global_unit_1 | 3 | 38.4s | 37.4s | 34214 | 1015 | 2 | SDG-001 |
| sd_unit_shoushujilu | 3 | 37.5s | 36.8s | 17978 | 1624 | 2 | SD-0049, SD-0050, SD-0056 |
| sd_unit_shangjichafang | 3 | 35.2s | 34.2s | 23468 | 1414 | 2 | SD-0033, SD-0034 |
| sd_global_unit_2 | 3 | 34.6s | 33.7s | 34115 | 1032 | 2 | SDG-002 |
| sd_global_unit_5 | 3 | 29.6s | 28.7s | 34175 | 1009 | 2 | SDG-005 |
| sd_global_unit_3 | 3 | 28.6s | 27.3s | 34226 | 1218 | 2 | SDG-003 |
| sd_unit_jianchabaogao | 3 | 26.0s | 25.1s | 29399 | 1083 | 2 | SD-0070, SD-0071 |
| sd_unit_qiangjiujilu | 3 | 24.5s | 23.7s | 17549 | 1604 | 2 | SD-0044, SD-0045 |
| sd_unit_shuqiantao_lun | 3 | 23.1s | 22.1s | 17258 | 962 | 2 | SD-0048 |
| sd_unit_tiwendan | 3 | 22.9s | 22.1s | 17063 | 823 | 2 | SD-0072 |
| sd_unit_jiaojieban | 3 | 22.7s | 21.9s | 17153 | 879 | 2 | SD-0040 |
| sd_global_unit_4 | 3 | 21.8s | 20.8s | 34169 | 1119 | 2 | SDG-004 |
| sd_unit_mazuiqianfangshi | 3 | 20.8s | 19.8s | 17249 | 748 | 2 | SD-0051 |

## 6. Source PDF Cache / OCR Observability

| Metric | Value |
| --- | --- |
| file_count | 7 |
| files_with_current_page_cache | 5 |
| runs_with_current_page_cache | 5 |
| born_digital_or_text_layer_run_count | 0 |
| scanned_or_ocr_heavy_run_count | 5 |
| mixed_run_count | 0 |
| before_run_cache_observable | False |

Current pdf_page cache is observable; whether it existed before each run is not persisted.

| Run | Files | Cached Pages | Raw Pages | OCR Pages | PDF Source Mix |
| --- | --- | --- | --- | --- | --- |
| 2f2191bf-709a-41dd-9e63-2004b749e0e3 | 1 | 24 | 0 | 24 | scanned_or_ocr_heavy |
| 58d3b121-9fe5-493e-aca0-cabc5678b66b | 1 | 24 | 0 | 24 | scanned_or_ocr_heavy |
| 7007e2a8-e336-42be-880d-4849218ab4f3 | 1 | 0 | 0 | 0 | no_current_page_cache |
| 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c | 1 | 24 | 0 | 24 | scanned_or_ocr_heavy |
| 9540f3fd-288c-4fb4-9ca4-b06bb37e5050 | 1 | 24 | 0 | 24 | scanned_or_ocr_heavy |
| d6770e03-38e1-4c20-a644-edcc314f8234 | 1 | 24 | 0 | 24 | scanned_or_ocr_heavy |
| f7bcd82b-4821-418a-833b-1303dd039e7f | 1 | 0 | 0 | 0 | no_current_page_cache |

## 7. Runs

| Run | Status | QC Status | Duration | Events window/all | Events Outside Window | Max Silent | Silent Clamped | Cancel Latency | Path | Model |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| f7bcd82b-4821-418a-833b-1303dd039e7f | cancelled | cancelled | 1212.7s | 5/5 | 0 | 1212.7s | False | n/a | v2_declarative | MiniMax-M2.7 |
| 7007e2a8-e336-42be-880d-4849218ab4f3 | cancelled | cancelled | 1304.2s | 5/5 | 0 | 1304.1s | False | n/a | v2_declarative | MiniMax-M2.7 |
| 8eed0aa1-f7b1-4016-b6c7-2f97a9f5157c | success | succeeded | 1356.1s | 4/4 | 0 | 1356.1s | True | n/a | v2_declarative | MiniMax-M2.7 |
| d6770e03-38e1-4c20-a644-edcc314f8234 | success | succeeded | 25.4s | 3/4 | 1 | 25.4s | True | n/a | v2_declarative | MiniMax-M2.7 |
| 9540f3fd-288c-4fb4-9ca4-b06bb37e5050 | success | succeeded | 95.7s | 4/4 | 0 | 95.7s | True | n/a | v2_declarative |  |
| 2f2191bf-709a-41dd-9e63-2004b749e0e3 | failed | failed | 467.0s | 3/3 | 0 | 467.0s | False | n/a | v2_declarative |  |
| 58d3b121-9fe5-493e-aca0-cabc5678b66b | failed | failed | 445ms | 4/4 | 0 | 341ms | False | n/a | v2_declarative | MiniMax-M2.7 |

## 8. Instrumentation Gaps

- llm_call_audit has no rows for selected runs.
- llm_call_audit schema has no prompt text columns; only token/hash metadata is observable.
- llm_call_audit schema has no response text columns; only token/hash metadata is observable.
- cancel_to_terminal cannot be measured for 2 cancelled run(s) because cancel and terminal timestamps collapse.
- selected section ids are not persisted in current llm_events.
- source PDF page cache is observable only as current state, not before-run state.

## 9. Notes

- Performance conclusions are provisional when sample_too_small is true.
- Before S1 progress events, max_silent_interval is dominated by sparse lifecycle events; after S1 it should behave as a true heartbeat metric.
- This snapshot is read-only and does not mutate runtime state.
