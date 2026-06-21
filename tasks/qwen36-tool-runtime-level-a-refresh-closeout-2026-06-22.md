# Qwen3.6 Tool-Runtime Level A Refresh Closeout

Date: 2026-06-22

## Scope

This closeout reruns the two `tool_runtime_v1` weak-model smoke paths after the
model-attribution fix:

- PPI prescription table review.
- Yibao appeal.

It updates the evidence level for new runs only. It does not rewrite historical
v0 evidence, judge clinical quality, build a large eval platform, add
Required-check productization, touch PHI/case context, or change ECL.

Output artifact:

- `tasks/qwen36-tool-runtime-level-a-refresh-2026-06-22.json`

## Result

| Path | New run id | Status | Actual-call evidence | Evidence level now |
| --- | --- | --- | --- | --- |
| PPI table review | `weak-smoke-v1-ppi-000917` | success | 7 `llm_call_audit` rows, all `qwen3.6-27b`, all correlated to this `general_run` | Level A |
| Yibao appeal | `weak-smoke-v1-yibao-001007` | success | 42 `llm_call_audit` rows, all `qwen3.6-27b`, all correlated to this `general_run` | Level A |

The historical v0 runs remain historically classified as Level B+C because
their audit rows were not correlated at the time. The current platform behavior,
after the attribution fix, now supports Level A evidence for tool-runtime runs.

## PPI

Run:

- `run_id=weak-smoke-v1-ppi-000917`
- `runtime_mode=deep_agent`
- `execution_protocol=tool_runtime_v1`
- `status=success`
- `duration_ms=28058`
- `options_json={"_source":"weak_model_attribution_refresh_v1","target_id":"ppi"}`

Actual-call evidence:

- `llm_call_audit` rows scoped to `run_id=weak-smoke-v1-ppi-000917`: 7.
- All rows:
  - `source_kind=general_run`
  - `source_id=weak-smoke-v1-ppi-000917`
  - `model_name=qwen3.6-27b`
  - `task_name=general_task`
  - `status_code=200`
  - `errors=0`

Execution evidence:

- Trace terms present:
  - `parse_ppi_prescriptions.py`
  - `/output/result.json`
- Artifact present:
  - `/Users/ryan/.yxdp2/storage/artifacts/weak-smoke-v1-ppi-000917/result.json`
- Artifact summary:
  - `overall_status=suspected_inappropriate`
  - `status_counts.screen_clear=1`
  - `status_counts.suspected_inappropriate=1`
  - `rule_status_counts.needs_review=1`
  - `rule_status_counts.suspected_inappropriate=1`
- PHI scan over committed-pattern checks:
  - no `患者ID`
  - no `医生工号`
  - no `c[0-9]{7}`

Boundary:

- This proves qwen3.6 actual-call attribution and successful execution for this
  synthetic smoke.
- It does not prove clinical correctness. The PPI artifact remains a screening
  output with its own clinical disclaimer.

## Yibao

Run:

- `run_id=weak-smoke-v1-yibao-001007`
- `runtime_mode=deep_agent`
- `execution_protocol=tool_runtime_v1`
- `status=success`
- `duration_ms=177045`
- `options_json={"_source":"weak_model_attribution_refresh_v1","target_id":"yibao"}`

Actual-call evidence:

- `llm_call_audit` rows scoped to `run_id=weak-smoke-v1-yibao-001007`: 42.
- All rows:
  - `source_kind=general_run`
  - `source_id=weak-smoke-v1-yibao-001007`
  - `model_name=qwen3.6-27b`
  - `task_name=general_task`
  - `status_code=200`
  - `errors=0`

Execution evidence:

- Trace terms present:
  - `resolve_context.py`
  - `notice_points.py`
  - `match_rules.py`
  - `evaluate_deterministic.py`
  - `reconcile.py`
  - `collect_evidence.py`
  - `validate_result.py`
  - `assemble_self_audit_report.py`
- Artifacts present:
  - `/Users/ryan/.yxdp2/storage/artifacts/weak-smoke-v1-yibao-001007/yibao_appeal_result.json`
  - `/Users/ryan/.yxdp2/storage/artifacts/weak-smoke-v1-yibao-001007/audit_result.json`
  - `/Users/ryan/.yxdp2/storage/artifacts/weak-smoke-v1-yibao-001007/医保自查报告.md`
- Artifact summary:
  - `status=succeeded`
  - `mode=self_audit`
  - `finding_count=2`
  - `confirmed_violation_count=1`
  - `compliant_count=1`
  - confirmed violation rule:
    `MI-371500-011102030020000-FREQ-DAILY-1`
- PHI scan over committed-pattern checks:
  - no `患者ID`
  - no `医生工号`
  - no `c[0-9]{7}`

Warnings:

- `tool_runtime_yibao_explicit_notice_written`
- `tool_runtime_yibao_agent_assemble_blocked`
- `tool_runtime_yibao_finalize_started`
- `tool_runtime_yibao_finalize_finished`

These are expected Yibao tool-runtime guardrails, not run failures.

Required-check implication:

- Required-check productization is still not triggered.
- The run executed the deterministic script chain. This evidence supports model
  attribution and fixture/rule alignment; it is not evidence that the agent
  skipped mandatory work.

## Decision

Current tool-runtime weak-model evidence is now:

- Chart-QC clinical method: Level A, from the earlier per-run qwen3.6 audit
  rows.
- PPI: Level A, from `weak-smoke-v1-ppi-000917`.
- Yibao: Level A, from `weak-smoke-v1-yibao-001007`.

No broad weak-model evaluation platform is triggered by this refresh. The next
useful weak-model work should be driven by a specific business skill or a
specific failure mode, not by adding a generic benchmark harness now.

## What This Does Not Prove

This refresh does not prove:

- clinical correctness;
- robustness across many inputs;
- Required-check necessity;
- PHI/case-context readiness;
- ECL can be retired.

It only closes the narrow model-attribution gap for the current PPI and Yibao
tool-runtime smoke paths.
