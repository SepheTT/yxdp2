# Chart-QC Flow Validation: 2026-05-15

## Scope

Validate the current published Chart-QC path after the stabilization, Accel-1 max_parallel=2, transaction-boundary, and fragile-unit JSON stability work.

This validation intentionally keeps max_parallel=3/4 out of scope. It only checks the current production-facing published version.

## Environment

- Branch: `main`
- Git SHA at run manifest: `2d1fa3bf`
- Runtime dirty tree: `true` (pre-existing unrelated local files were present)
- Backend: local `uvicorn` on `127.0.0.1:8000`
- Worker: local `arq app.worker.WorkerSettings`
- LLM mock mode: `false`
- Model recorded by run manifest: `MiniMax-M2.7`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `dfea43b9-68ae-4c70-81dc-fa7c523ac37a`
- Version label: `0514-complete-json-stability-20260515120603`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `04a613e9-31ad-4531-b481-e248883ed75b`
- Source file: `6949aa80-edba-43a6-8c73-944e9a91678b`

## Full Run

- Run ID: `4a2aff6f-f86e-454b-b26a-abec65ec73b9`
- Status: `success`
- Started: `2026-05-15T15:35:14.744605+00:00`
- Ended: `2026-05-15T15:48:32.241885+00:00`
- Duration: `797392 ms` (~13m17s)
- `qc_run.status`: `succeeded`
- `qc_run.execution_path`: `v2_declarative`
- `case_skill_run.status`: `succeeded`

## Observations

### Progress Events

- Total persisted events: `208`.
- Event gap query over the `207` event-to-event intervals: max gap `71.47s`, p95 gap `23.26s`.
- Reasoning progress reached all `35/35` units.
- Final events included `audit_persist`, `finalize_run`, `技能运行完成`, and `已完成`.

### LLM Audit

- `llm_call_audit` rows: `50`
- Audit rows with `error_text`: `0`
- Task breakdown:
  - `extract_segment_facts`: `8` calls, avg `27405 ms`, max `53457 ms`
  - `run_reasoning_units`: `42` calls, avg `30434 ms`, max `110197 ms`
- No `generate_report`/report-summary LLM audit row was recorded. This matches the intended local summary path.

### JSON Stability

- Trace `llm_events`: `51`
- `parse_ok=True`: `41`
- `parse_ok=False`: `1`
- Error code observed: `json_parse_truncated`
- Affected unit: `sd_unit_binganshouye`, batch `1/2`
- Result: run still completed successfully; diagnostics captured the truncated JSON event and the pipeline continued.

Interpretation: this validates recovery/diagnostic behavior, not zero raw parse failures. It would be incorrect to claim all parse failures disappeared.

### Findings And Report

- `analysis_result.findings`: `19`
- `aggregated_findings_json`: `19`
- `analysis_result.report.findings`: `53`
- Outcome summary from trace:
  - total checkpoints: `77`
  - pass: `9`
  - na: `13`
  - issue: `17`
  - insufficient: `38`
  - error: `0`
- Aggregated visible finding categories:
  - issue: `5`
  - needs_plan: `7`
  - insufficient: `7`
- Evidence-bearing aggregated findings: `12/19`
- `analysis_result.degraded`: `false`
- `manual_review_recommended`: `false`

### Transaction Boundary

During the full run monitor loop, `pg_stat_activity` samples showed:

- Long active/idle transaction count over 5 seconds: `0`
- Max sampled long transaction age: `0.0s`

Sampling covered the reasoning phase and `retrieve_evidence` start/completion window. This is a smoke observation, not a formal load test.

### API Detail Surface

`GET /api/v1/skill-runs/4a2aff6f-f86e-454b-b26a-abec65ec73b9` returned:

- `success=true`
- `status=success`
- `runner_scope=case`
- `primary_skill_id=6be6d766-3256-4128-9749-39808aaddf08`
- `analysis_result` present with keys including `findings`, `report`, `resource_summary`
- events and warnings present in response

## Cancel Smoke

- Run ID: `18669bb5-850a-4c58-b15c-a7c3de8f3572`
- Cancel endpoint: `POST /api/v1/skill-runs/{run_id}/cancel`
- Cancel request accepted with `cancel_requested=true`
- Started: `2026-05-15T15:49:05.920344+00:00`
- Cancel requested: `2026-05-15T15:49:18.044291+00:00`
- Ended: `2026-05-15T15:49:28.006287+00:00`
- Cancel-to-terminal latency: ~`9.96s`
- `review_runs.status`: `cancelled`
- `case_skill_run.status`: `cancelled`
- `case_skill_run.error_text`: `review_cancelled`
- Events included `cancel_requested`, `cancelled`, and `cancelled_broadcast`.

Interpretation: V2 cancel now reaches the correct cancelled terminal state instead of being wrapped as failed.

## Verdict

The current max_parallel=2 Chart-QC flow is viable for the next validation step:

- Full run completed successfully.
- Progress events are dense enough to avoid black-box silence.
- LLM audit is present and clean at the transport/error layer.
- One raw JSON truncation still occurred, but it was diagnosed and did not break the run.
- Report/detail surfaces are populated.
- Cancel converged to `cancelled` in about 10 seconds.
- No long transaction was observed during sampled execution.

Do not promote max_parallel=3/4 based on this report. The next useful work is broader flow validation and targeted cleanup at max_parallel=2, then resume 3/4 experiments later with their own smoke gate.
