# Chart-QC Binganshouye Full-Flow Validation: 2026-05-16

## Scope

Validate the merged PR #294 homepage JSON contract in a real full Chart-QC run.

This validation keeps `max_parallel=3/4` out of scope. It only checks the current published `max_parallel=2` path.

## Environment

- Branch: `main`
- Git SHA at run manifest: `926548b0`
- Runtime dirty tree: `true` (pre-existing unrelated local files were present)
- Backend: local `uvicorn` on `127.0.0.1:8000`
- Worker: local `arq app.worker.WorkerSettings`
- LLM mock mode: `false`
- Model recorded by run manifest: `MiniMax-M2.7`
- Skill ID: `6be6d766-3256-4128-9749-39808aaddf08`
- Published skill version: `abfbbf60-c962-47df-9134-23f3c48555f9`
- Version label: `0514-complete-json-stability-20260515155638`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `04a613e9-31ad-4531-b481-e248883ed75b`
- Source file: `6949aa80-edba-43a6-8c73-944e9a91678b`

## Full Run

- Run ID: `f9ae3feb-b08a-4d9c-834a-9006577b43b1`
- Status: `success`
- Started: `2026-05-15T16:11:22.874661+00:00`
- Ended: `2026-05-15T16:21:25.193645+00:00`
- Duration: `602258 ms` (~10m02s)
- `qc_run.status`: `succeeded`
- `qc_run.execution_path`: `v2_declarative`

## Homepage Unit Result

`sd_unit_binganshouye` completed cleanly in this full run.

| Batch | parse_ok | error_code | latency_ms | response_chars | prompt_chars |
| --- | --- | --- | ---: | ---: | ---: |
| `1/2` | `true` | `null` | `15608` | `558` | `9310` |
| `2/2` | `true` | `null` | `28343` | `1156` | `9247` |

Homepage unit interpretation:

- `homepage_bad_event_count`: `0`
- The previous full-flow truncation point, `sd_unit_binganshouye` batch `1/2`, did not reproduce.
- `pass` and `na` homepage checkpoint recommendations were empty as intended.
- Issue recommendations remained short, but some were slightly above the contract text limit in generated content. Treat this as prompt guidance rather than an enforced runtime truncation.

## Overall Run Observations

### Progress Events

- Total persisted events: `208`
- Event intervals counted: `207`
- Max event gap: `79.33s`
- P95 event gap: `16.07s`
- Reasoning progress reached all `35/35` units.
- Final events included `persist_finding`, `audit_persist`, `finalize_run`, `技能运行完成`, and `已完成`.

### LLM Audit

- `llm_call_audit` rows: `49`
- Audit rows with `error_text`: `0`
- Task breakdown:
  - `extract_segment_facts`: `8` calls, avg `29632 ms`, max `78021 ms`
  - `run_reasoning_units`: `41` calls, avg `21328 ms`, max `63067 ms`
- No report-summary LLM audit row was recorded.

### JSON Diagnostics

Reasoning unit JSON:

- `run_reasoning_units` homepage bad events: `0`
- `sd_unit_binganshouye` parse failures: `0`
- Overall reasoning unit error checkpoints in trace outcome summary: `0`

Segment extraction JSON:

- `extract_segment_facts` emitted 2 JSON diagnostics:
  - segment `3`: `json_parse_failed`, empty response
  - segment `4`: `json_parse_truncated`, repaired fence stripping was attempted but parse still failed
- The run still completed successfully with `analysis_result.degraded=false`.

Interpretation: PR #294 appears to close the homepage truncation observed in the previous full run, but segment extraction still has a separate JSON-stability weakness outside the homepage contract scope.

### Findings And Report

- `analysis_result.findings`: `18`
- `aggregated_findings_json`: `18`
- `analysis_result.report.findings`: `55`
- Outcome summary from trace:
  - total checkpoints: `77`
  - pass: `6`
  - na: `14`
  - issue: `14`
  - insufficient: `43`
  - error: `0`
- `analysis_result.degraded`: `false`
- `manual_review_recommended`: `false`

### Transaction Boundary

During the monitor loop, `pg_stat_activity` samples showed:

- Long active/idle transaction count over 5 seconds: `0`
- Max sampled long transaction age: `0.0s`

Sampling covered reasoning, `retrieve_evidence`, report/finding persistence, audit, and finalize.

### API Detail Surface

`GET /api/v1/skill-runs/f9ae3feb-b08a-4d9c-834a-9006577b43b1` returned:

- `success=true`
- `status=success`
- `runner_scope=case`
- `primary_skill_id=6be6d766-3256-4128-9749-39808aaddf08`
- `analysis_result` present with keys including `findings`, `report`, and `resource_summary`
- events and warnings present in response

## Verdict

PR #294's `sd_unit_binganshouye` homepage JSON contract passed the intended full-flow validation:

- The run used the new published version `abfbbf60-c962-47df-9134-23f3c48555f9`.
- Homepage batch `1/2` and `2/2` both parsed cleanly.
- The run finished successfully.
- No LLM audit transport/runtime errors were recorded.
- No long transaction was observed.

Remaining follow-up:

- Do not promote `max_parallel=3/4` from this result.
- Track `extract_segment_facts` JSON diagnostics as a separate fragile path; it is outside the homepage contract fix and may need its own stabilization pass.
