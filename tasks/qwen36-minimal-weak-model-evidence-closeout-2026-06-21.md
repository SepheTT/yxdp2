# Qwen3.6 Minimal Weak-Model Evidence Closeout

Date: 2026-06-21

## Scope

This closeout reconciles existing weak-model evidence. It does not run new
smokes, judge clinical quality, add required-checks, touch PHI/case-context, or
change ECL.

Output artifact:

- `tasks/qwen36-minimal-weak-model-evidence-pack-2026-06-21.json`

## Evidence Levels

- **Level A: actual-call evidence** — per-run runtime record proves the model
  used by actual LLM calls, for example `llm_call_audit.run_id`.
- **Level B: request-level configuration evidence** — the run was requested or
  configured for qwen3.6, but no per-run actual-call row proves it.
- **Level C: execution-only evidence** — trace/artifact proof that the workflow
  ran, but not model identity.

## Result

| Path | Run id | Result | Evidence level |
| --- | --- | --- | --- |
| Chart-QC clinical method | `910507f6-cf47-49f6-947a-9d8542f823f4` | success, `final_outcome=insufficient_info` | Level A |
| PPI table review | `weak-smoke-v0-ppi-150735` | success, `result.json` present | Level B + C |
| Yibao appeal | `weak-smoke-v0-yibao-150811` | success, expected artifacts present | Level B + C |

## Chart-QC

Chart-QC has real per-run qwen3.6 evidence.

`llm_call_audit` rows scoped to run
`910507f6-cf47-49f6-947a-9d8542f823f4`:

- `extract_segment_facts`: `qwen3.6-27b`, 1 call, 0 errors.
- `run_reasoning_units`: `qwen3.6-27b`, 22 calls, 0 errors.

This corrects the earlier misleading surface value:

- `qc_run.model_name` / manifest fallback showed `MiniMax-M2.7`.
- The actual calls were `qwen3.6-27b`.

Boundary:

- The run completed the clinical-method path on synthetic data.
- `final_outcome=insufficient_info`, so this is model-attribution and pipeline
  execution evidence, not proof of clinical usefulness.

## PPI

PPI has request-level qwen3.6 evidence plus execution evidence, but no per-run
actual-call model proof.

Evidence:

- Existing smoke report:
  `origin/main:tasks/weak-model-execution-smoke-v0-2026-06-20.json`
  records `model=qwen3.6-27b`.
- DB `general_runs` row `weak-smoke-v0-ppi-150735`:
  - `status=success`
  - `runtime_mode=deep_agent`
  - `execution_protocol=tool_runtime_v1`
  - `options_json={"_source":"weak_model_execution_smoke_v0","target_id":"ppi"}`
  - `agent_trace_len=8977`
  - artifact `result.json`.
- Smoke validation recorded trace hits for:
  - `parse_ppi_prescriptions.py`
  - `/output/result.json`
  - PHI scan passed.

Absence of Level A proof:

- `llm_call_audit` rows with `run_id='weak-smoke-v0-ppi-150735'`: 0.

## Yibao

Yibao has request-level qwen3.6 evidence plus deterministic workflow evidence,
but no per-run actual-call model proof.

Evidence:

- Existing smoke report:
  `origin/main:tasks/weak-model-execution-smoke-v0-2026-06-20.json`
  records `model=qwen3.6-27b`.
- DB `general_runs` row `weak-smoke-v0-yibao-150811`:
  - `status=success`
  - `runtime_mode=deep_agent`
  - `execution_protocol=tool_runtime_v1`
  - `options_json={"_source":"weak_model_execution_smoke_v0","target_id":"yibao"}`
  - `agent_trace_len=26441`
  - artifacts `yibao_appeal_result.json`, `audit_result.json`,
    `医保自查报告.md`.
- Smoke validation recorded all expected script trace hits:
  - `resolve_context.py`
  - `match_rules.py`
  - `evaluate_deterministic.py`
  - `collect_evidence.py`
  - `validate_result.py`
  - `assemble_self_audit_report.py`
  - PHI scan passed.

Absence of Level A proof:

- `llm_call_audit` rows with `run_id='weak-smoke-v0-yibao-150811'`: 0.

Required-check implication:

- This still does not trigger Required-check productization. The Yibao workflow
  ran its required deterministic scripts. The earlier `matched=0/items=0`
  issue was a fixture-to-rule-db alignment problem, not skipped work.

## Tool-Runtime Model Evidence Sink

The current code has the pieces for audit recording:

- `backend/app/services/general_task_service.py` passes `model_override` through
  `run_skill_sync` and resolves chat-completion targets in the general-task LLM
  path.
- `_call_llm_with_tools` records chat-completion attempts.
- `backend/app/llm/registry_runtime.py` writes `source_context` into
  `llm_call_audit`.
- `backend/app/services/llm_registry_service.py` persists
  `source_kind`, `source_id`, `run_id`, `model_name`, and status fields.

But the existing PPI/Yibao weak-smoke rows do not have correlated per-run audit
rows. During the combined weak-smoke window
`2026-06-20T15:07:35.850251+00:00` to
`2026-06-20T15:10:56.863085+00:00`, the DB contains:

- 46 `llm_call_audit` rows for `task_name=general_task`.
- all 46 used `model_name=qwen3.6-27b`.
- all 46 had `status_code=200`, 0 errors.
- all 46 had `source_kind=unknown` and `run_id=NULL`.

That is useful supporting evidence that qwen3.6 calls occurred in the same
window, but it is not per-run proof. PPI/Yibao must therefore remain Level B+C.

## Decision

No rerun is needed for this slice.

The evidence is enough to say:

- Chart-QC has Level A qwen3.6 actual-call evidence.
- PPI and Yibao have qwen3.6 request-level evidence and successful execution
  evidence, but not per-run actual-call evidence.

The next platform improvement, if we want PPI/Yibao to reach Level A, is a very
narrow attribution fix: ensure tool-runtime/general-run LLM audit rows are
correlated to the `general_runs.run_id`. That is not a large weak-model eval
platform.

## What This Does Not Prove

This closeout does not prove:

- clinical correctness;
- weak-model robustness across many inputs;
- Required-check necessity;
- PHI/case-context readiness;
- ECL can be retired.

It only settles the current evidence level for the existing qwen3.6 weak-model
smoke paths.
