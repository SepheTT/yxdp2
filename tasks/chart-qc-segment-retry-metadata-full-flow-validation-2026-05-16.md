# Chart-QC Segment Retry Metadata Full-Flow Validation: 2026-05-16

## Scope

Validate PR #296 (`fix: expose chart qc segment retry metadata`) after merge to `main`.

This validation keeps `max_parallel=3/4` out of scope. It only checks the current published `max_parallel=2` path and verifies that semantic segment JSON retry metadata is actually persisted in `llm_call_audit.generation_params_json.audit_metadata`, not only passed through unit-test mocks.

## Environment

- Branch: `main`
- Git SHA at run manifest: `6ec509ed`
- Runtime dirty tree: `true` (pre-existing unrelated local files were present)
- Backend: local `uvicorn` on `127.0.0.1:8000`
- Worker: local `arq app.worker.WorkerSettings`
- LLM mock mode: `false`
- Model recorded by run manifest: `MiniMax-M2.7`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `04a613e9-31ad-4531-b481-e248883ed75b`
- Previous validation run: `9c485c42-cdec-4374-9a50-f74051ece75e`

## Full Run

- Run ID: `5112d421-a27f-4882-9cd3-f178b3303045`
- Status: `success`
- Final outcome: `normal`
- Duration: `645207 ms` (~10m45s)
- `qc_run.status`: `succeeded`
- `qc_run.execution_path`: `v2_declarative`

## Audit Metadata Verification

Validation query:

```sql
SELECT logical_call_id, retry_index,
       generation_params_json->'audit_metadata'->>'segment_index' AS seg,
       generation_params_json->'audit_metadata'->>'retry_attempt' AS sem_retry,
       generation_params_json->'audit_metadata'->>'retry_reason' AS sem_reason,
       generation_params_json->'audit_metadata'->>'retry_of_segment_index' AS retry_of_seg,
       elapsed_ms, error_kind, error_text, created_at
FROM llm_call_audit
WHERE task_name = 'extract_segment_facts'
  AND run_id = '5112d421-a27f-4882-9cd3-f178b3303045'
ORDER BY created_at;
```

Observed rows:

| Segment | Semantic retry | Reason | Retry of segment | `retry_index` | Elapsed ms |
| ---: | --- | --- | ---: | ---: | ---: |
| 2 | null | null | null | 0 | 38689 |
| 3 | null | null | null | 0 | 41780 |
| 1 | null | null | null | 0 | 48115 |
| 6 | null | null | null | 0 | 11993 |
| 8 | null | null | null | 0 | 6822 |
| 4 | null | null | null | 0 | 73867 |
| 7 | null | null | null | 0 | 54362 |
| 5 | null | null | null | 0 | 69121 |
| 7 | `1` | `json_parse_failure` | 7 | 0 | 10328 |
| 4 | `1` | `json_parse_failure` | 4 | 0 | 74830 |
| 5 | `1` | `json_parse_failure` | 5 | 0 | 44412 |

Verdict:

- PR #296's critical audit promise is verified in the real database path.
- Three semantic retry calls persisted `retry_attempt=1`, `retry_reason=json_parse_failure`, and `retry_of_segment_index`.
- Initial calls correctly left these semantic retry fields null.
- `retry_index` remained `0` for all rows, confirming it still represents provider/transport retry, not semantic parse retry.

## Segment Retry Result

| Metric | PR #295 validation | PR #296 validation |
| --- | ---: | ---: |
| `extract_segment_facts` audit calls | 9 | 11 |
| Semantic retry audit rows | not persisted | 3 |
| Segment retry attempts in `llm_events` | 1 | 3 |
| Segment retry recovered | 0 | 2 |
| Segment retry unrecovered | 1 | 1 |
| Segment runtime diagnostics | 1 | 1 |
| Provider/audit `error_text` rows | 0 | 0 |

Observed retry events:

- Segment index `3` (message text: 第 4 段)
  - Initial error: `json_parse_failed`, empty response.
  - Retry result: unrecovered, `json_parse_failed`, empty response.
  - Runtime diagnostic persisted.
- Segment index `4` (message text: 第 5 段)
  - Initial error: `json_parse_failed`, empty response.
  - Retry result: recovered.
- Segment index `6` (message text: 第 7 段)
  - Initial error: `json_parse_truncated`, `Unterminated string starting at`.
  - Retry result: recovered.

Interpretation:

- The segment retry path remains active in the real full-flow chain.
- PR #296 made semantic retries queryable from `llm_call_audit`, closing the audit gap documented in the PR #295 validation.
- Retry improved the run materially in this sample: two bad segment responses recovered, one remained unrecovered.
- This is still not proof that all segment JSON instability is solved; one segment diagnostic remains.

## Overall Run Observations

### Progress Events

- Total persisted events: `208`
- Max event gap: `153.62s`
- P95 event gap: `14.20s`
- Final event: `complete:success:已完成`

### LLM Audit

- Total `llm_call_audit` rows: `53`
- Audit rows with `error_text`: `0`
- Task breakdown:
  - `extract_segment_facts`: `11` calls, avg `43120 ms`, max `74830 ms`, semantic retry rows `3`
  - `run_reasoning_units`: `42` calls, avg `20657 ms`, max `62597 ms`, semantic retry rows `0`

### Reasoning Units

- Homepage unit parse failures: `0`
- `analysis_result.findings`: `17`
- `analysis_result.degraded`: `false`
- Segment runtime diagnostics: `1`

### Prompt Softening Spot Check

Compared with the previous run `9c485c42-cdec-4374-9a50-f74051ece75e`, the persisted `analysis_result.clinical_facts` string profile did not shrink:

- Previous run: `8` strings, max length `29`, average length `11.4`.
- Current run: `8` strings, max length `29`, average length `11.4`.

This is a weak spot check because full extracted `patient_facts` are not persisted in `analysis_result`; it only confirms the final clinical facts view did not become shorter in this sample.

## Verdict

PR #296 is validated on the real full-flow path:

- The run completed successfully.
- Segment semantic retry metadata is now queryable from `llm_call_audit.generation_params_json.audit_metadata`.
- Semantic retry and provider retry remain distinguishable (`retry_attempt` vs `retry_index`).
- Two of three segment parse retries recovered.

Remaining follow-up before revisiting `max_parallel=3/4`:

1. Add `retry_of_batch_id` to audit metadata for reasoning-unit semantic retries, so segment retry and reasoning-unit retry have symmetric audit fields.
2. Keep segment retry diagnostics in the Accel-1 smoke report; one unrecovered segment still exists.
3. If operations need retry-rate dashboards, consider promoting semantic retry fields from nested JSON into indexed columns later.
