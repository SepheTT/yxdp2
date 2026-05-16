# Chart-QC Flow Validation Pack

Date: 2026-05-16

## Scope

This validation intentionally keeps `max_parallel=3/4` out of scope.

Goal: verify that the current `max_parallel=2` path can complete the main product flows after the JSON-stability hardening work:

1. Chart-QC full-flow run.
2. Chart-QC cancel flow.
3. General `/skill-runs` smoke.
4. Non-chart-QC medication case-skill smoke.

## Environment

- Branch: `codex/chart-qc-flow-validation-pack`
- Backend: local `uvicorn` on `127.0.0.1:8000`
- Worker: local `arq app.worker.WorkerSettings`
- Auth: `AUTH_DEBUG_MODE=true`, `X-User-Id: flow-validator`
- LLM mock mode: `false`
- Model recorded by run manifest: `MiniMax-M2.7`
- Chart-QC skill id: `6be6d766-3256-4128-9749-39808aaddf08`
- Published chart-QC version: `7ff2b03e-430f-4977-b6a4-20e56aafb7ae`
- Version label: `0514-complete-json-stability-shangjichafang-mp3-20260516`
- Effective `reasoning_schema.max_parallel`: `2`
- Source case: `04a613e9-31ad-4531-b481-e248883ed75b`

## 1. Chart-QC Full Flow

- Run id: `274d1da8-3f38-41d1-92f6-8c21062e6b57`
- Status: `success`
- Final outcome: `normal`
- `qc_run.status`: `succeeded`
- `qc_run.execution_path`: `v2_declarative`
- Duration: `778151 ms` (~12m58s)
- Persisted events: `208`
- Max event gap: `171.321s`
- P95 event gap: `19.492s`
- `llm_call_audit` rows: `50`
- `llm_call_audit` error rows: `0`

LLM audit breakdown:

| task | calls | avg elapsed | max elapsed | error rows |
| --- | ---: | ---: | ---: | ---: |
| `extract_segment_facts` | 9 | 29440 ms | 66236 ms | 0 |
| `run_reasoning_units` | 41 | 24687 ms | 144566 ms | 0 |

Result surface:

- `analysis_result.degraded`: `false`
- `manual_review_recommended`: `false`
- `analysis_result.findings`: `20`
- `aggregated_findings_json`: `20`
- `analysis_result.report.findings`: `57`
- Trace `llm_events`: `50`
- Trace `runtime_diagnostics`: `1`
- Trace warnings: `10`

API detail check:

- `GET /api/v1/skill-runs/274d1da8-3f38-41d1-92f6-8c21062e6b57`
- `success=true`
- `status=success`
- `analysis_result` present
- events present

### Known Warning

The run still recorded one segment extraction JSON diagnostic:

- node: `extract_patient_facts`
- task: `extract_segment_facts`
- segment index: `4` in trace diagnostic; audit metadata reports `segment_index=5`
- code: `json_parse_failed`
- retry attempted: `true`
- retry recovered: `false`

The semantic retry was visible in `llm_call_audit.generation_params_json.audit_metadata`:

| task | segment | retry_attempt | retry_reason | retry_index | status_code | provider error |
| --- | --- | --- | --- | ---: | ---: | --- |
| `extract_segment_facts` | `5` | `1` | `json_parse_failure` | 0 | 200 | none |

Interpretation: the flow succeeds and audit metadata is queryable, but segment extraction still has a known weak spot. This should stay as a follow-up; it does not block the current max_parallel=2 flow.

## 2. Chart-QC Cancel Flow

- Run id: `3143cec0-5987-4804-a6a2-ba222cf757a7`
- Cancel request accepted by API with `cancel_requested=true`
- Final `review_runs.status`: `cancelled`
- Final `qc_run.status`: `cancelled`
- `qc_run.error_text`: `review_cancelled`
- Execution path: `v2_declarative`
- Started: `2026-05-16T04:08:11.326456+00:00`
- Cancel requested: `2026-05-16T04:08:26.000961+00:00`
- Ended: `2026-05-16T04:08:27.635527+00:00`
- Persisted events: `7`

Important events:

- `cancel_requested`
- `cancelled`
- `cancelled_broadcast`

API detail check:

- `GET /api/v1/skill-runs/3143cec0-5987-4804-a6a2-ba222cf757a7`
- `success=true`
- `status=cancelled`
- `analysis_result=null`
- terminal complete event has `status=cancelled`

Interpretation: V2 chart-QC cancel now converges to `cancelled`, not `failed`.

## 3. General Skill Smoke

- Skill: `通讯录查询（样板）`
- Skill id: `bf1badb5-706f-4d74-b419-8dac408c7f3c`
- Run id: `15bfedc3-ad59-4328-b290-21927e194c54`
- Status: `success`
- Duration: `5524 ms`
- Output: `神经内科护士站电话：**021-10086**（住院楼 A，值班电话）`

Interpretation: the general `/skill-runs` path still works and returns the expected table-backed answer.

## 4. Medication Case-Skill Smoke

- Skill: `PPI点评`
- Skill id: `18fe115b-9344-43f2-8d6a-63cbbbdb7c09`
- Run id: `26ca5ecc-2fce-40e5-bf63-c736b0370962`
- Status: `success`
- Duration: `186435 ms`
- Persisted events: `54`
- `analysis_result` present

Interpretation: a non-chart-QC case skill still reaches success after the shared patient-fact extraction and JSON parser/audit hardening work.

## Verdict

Flow status: `pass_with_known_warning`.

What is now confirmed:

- Current chart-QC `max_parallel=2` full-flow completes on the validation case.
- `/skill-runs/{runId}` detail returns the completed result.
- V2 chart-QC cancel converges to `cancelled`.
- General skill run path still works.
- Non-chart-QC medication case skill run path still works.
- Semantic retry metadata is queryable in `llm_call_audit`.

Known remaining issue:

- Segment extraction can still emit an unrecovered JSON diagnostic, even though the overall run succeeds and `analysis_result.degraded=false`.

Decision:

- Keep `max_parallel=2`.
- Do not enable `max_parallel=3`.
- Do not start `max_parallel=4`.

Recommended next work:

1. Address the remaining segment extraction diagnostic if we want a fully clean full-flow trace.
2. Add a small reusable validation script so future full-flow/cancel/general/case-skill checks can be regenerated without hand-written SQL.
3. Only after the max_parallel=2 full-flow trace is clean should the acceleration track revisit structural mitigations for `max_parallel=3`.
