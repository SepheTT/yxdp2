# Chart-QC Segment Retry Full-Flow Validation: 2026-05-16

## Scope

Validate PR #295 (`fix: retry chart qc segment json parsing`) on a real full Chart-QC run.

This validation keeps `max_parallel=3/4` out of scope. It only checks the current published `max_parallel=2` path after PR #295 was merged to `main`.

## Environment

- Branch: `main`
- Git SHA at run manifest: `62e7b92e`
- Runtime dirty tree: `true` (pre-existing unrelated local files were present)
- Backend: local `uvicorn` on `127.0.0.1:8000`
- Worker: local `arq app.worker.WorkerSettings`
- LLM mock mode: `false`
- Model recorded by run manifest: `MiniMax-M2.7`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `04a613e9-31ad-4531-b481-e248883ed75b`
- Previous baseline run: `f9ae3feb-b08a-4d9c-834a-9006577b43b1`

## Full Run

- Run ID: `9c485c42-cdec-4374-9a50-f74051ece75e`
- Status: `success`
- Final outcome: `normal`
- Started: `2026-05-15T16:45:12.494430+00:00`
- Ended: `2026-05-15T16:58:09.245266+00:00`
- Duration: `776669 ms` (~12m57s)
- `qc_run.status`: `succeeded`
- `qc_run.execution_path`: `v2_declarative`

## Segment Retry Result

PR #295 improved the segment JSON path but did not fully eliminate segment parse diagnostics.

| Metric | PR #294 baseline | PR #295 validation |
| --- | ---: | ---: |
| `extract_segment_facts` audit calls | 8 | 9 |
| Segment runtime diagnostics | 2 | 1 |
| Segment retry attempts in `llm_events` | n/a | 1 |
| Segment retry recovered | n/a | 0 |
| Segment retry unrecovered | n/a | 1 |
| Provider/audit `error_text` rows | 0 | 0 |

Observed unrecovered retry:

- Segment index: `6` (message text: 第 7 段)
- Initial error: `json_parse_failed`, empty response (`raw_digest=e3b0c44298fc1c14`)
- Retry error: `json_parse_truncated`, `Expecting property name enclosed in double quotes`
- Runtime diagnostic count after retry failure: 1

Interpretation:

- The new retry path was exercised in the real chain.
- The first empty segment response no longer fails silently; it is tracked as `parse_retry_attempted=true`.
- In this sample the retry did not recover the bad segment, but total segment diagnostics dropped from 2 to 1.
- This is a partial improvement, not proof that segment JSON instability is fully solved.

## Overall Run Observations

### Progress Events

- Total persisted events: `208`
- Event intervals counted: `207`
- Max event gap: `163.38s`
- P95 event gap: `18.67s`
- Final events included `完成任务`, `技能运行完成`, and `已完成`.

### LLM Audit

- Total `llm_call_audit` rows: `52`
- Audit rows with `error_text`: `0`
- Task breakdown:
  - `extract_segment_facts`: `9` calls, avg `31921 ms`, max `78881 ms`
  - `run_reasoning_units`: `43` calls, avg `25544 ms`, max `103772 ms`

Important audit limitation:

- `llm_call_audit` does not persist full `source_context`.
- The PR #295 retry call appears as an extra `extract_segment_facts` audit row, but `retry_index` remains `0` because that column represents transport/provider retry attempts inside a single HTTP call, not semantic parse retry.
- A follow-up should add `retry_attempt`, `retry_reason`, and `retry_of_segment_index` to audit metadata so semantic parse retries can be queried without reconstructing from `trace.llm_events`.

### Reasoning Units

- Homepage unit parse failures: `0`
- Overall reasoning unit bad homepage events: `0`
- `analysis_result.findings`: `18`
- `analysis_result.report.findings`: `56`
- `analysis_result.degraded`: `false`
- `manual_review_recommended`: `false`

### Transaction Boundary

During post-run sampling, `pg_stat_activity` showed no transaction older than 5 seconds.

## Verdict

PR #295 is effective but incomplete:

- It successfully adds an observable segment parse retry path.
- It reduced segment JSON diagnostics from 2 to 1 on the same full-flow case.
- It did not fully recover the remaining bad segment.
- Audit rows do not yet expose semantic parse retry metadata directly.

Follow-up before revisiting `max_parallel=3/4`:

1. Add semantic parse retry metadata to `llm_call_audit.generation_params_json.audit_metadata`.
2. Add tests for retry metadata propagation and retry-call exception handling.
3. Soft-check the prompt wording so field values stay complete clinical facts rather than over-shortened labels.
4. Re-run this same full-flow case after the follow-up and compare segment diagnostics again.
