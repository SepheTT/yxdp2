# Qwen3.6 Minimal Weak-Model Evidence Plan v2

Date: 2026-06-21

## 0. Why This Plan Exists

We need to stop expanding the platform backlog by inference.

The original remaining platform questions were:

1. UI upload / `launch_contract` productization.
2. Required-check productization.
3. Weak-model execution evaluation.
4. PHI / real case context / case facts evidence.
5. ECL retirement matrix.

This plan only addresses item 3: weak-model execution evidence for existing
representative paths.

Important correction from review:

- Do not start by re-running three full smokes.
- First reconcile existing evidence and identify which paths have actual-call
  model proof versus weaker request-level configuration proof.

## 1. Current Facts

### Chart-QC Clinical Method Path

The `chart_qc_0519` smoke run already has actual-call model evidence:

- Run id: `910507f6-cf47-49f6-947a-9d8542f823f4`
- `qc_run.model_name`: `MiniMax-M2.7`
- Actual `llm_call_audit` rows:
  - `extract_segment_facts`: `qwen3.6-27b`, 1 call, 0 errors
  - `run_reasoning_units`: `qwen3.6-27b`, 22 calls, 0 errors

Conclusion:

- Chart-QC already has qwen3.6 actual-call evidence.
- It proves pipeline execution on synthetic data, not clinical usefulness.
- Its final outcome was `insufficient_info`.

### PPI Runtime-File Skill

Existing `weak-model-execution-smoke-v0` evidence says:

- target: `ppi`
- model field: `qwen3.6-27b`
- run id: `weak-smoke-v0-ppi-150735`
- status: `success`
- artifact: `result.json`
- trace terms include parser execution.

But current DB inspection shows:

- `llm_call_audit` rows for this run: `0`
- `general_runs.agent_trace_json` proves tool/script execution, but not actual
  model identity at the same level as Chart-QC.

Conclusion:

- PPI has request-level qwen3.6 smoke evidence and strong tool execution
  evidence.
- It does not yet have actual-call model evidence comparable to Chart-QC.

### Yibao Appeal Skill

Existing `weak-model-execution-smoke-v0` evidence says:

- target: `yibao`
- model field: `qwen3.6-27b`
- run id: `weak-smoke-v0-yibao-150811`
- status: `success`
- artifacts include `audit_result.json`, `yibao_appeal_result.json`, and
  `医保自查报告.md`
- trace terms include the deterministic scripts.

But current DB inspection shows:

- `llm_call_audit` rows for this run: `0`
- `general_runs.agent_trace_json` proves tool/script execution, but not actual
  model identity at the same level as Chart-QC.

Conclusion:

- Yibao has request-level qwen3.6 smoke evidence and strong scripted workflow
  evidence.
- It does not yet have actual-call model evidence comparable to Chart-QC.
- If the selected Yibao path is deterministic/script-only, it must not be
  counted as actual weak-model reasoning evidence.

## 2. Goal

Produce one small evidence pack that answers:

1. What existing qwen3.6 evidence already exists for PPI, Yibao, and Chart-QC?
2. What is the evidence level for each path?
3. For `tool_runtime_v1` / `general_runs`, where can actual model identity be
   proven today, if anywhere?
4. Do we need to re-run any path, or is read-only evidence reconciliation enough?

This is an evidence reconciliation and gap-finding task first. It is not a new
evaluation framework.

## 3. Evidence Level Taxonomy

Use these labels in the closeout.

### Level A: actual-call evidence

Evidence source:

- `llm_call_audit`, provider request log, or equivalent per-call runtime record.

Meaning:

- The platform recorded the model used for actual LLM calls.

Current known example:

- Chart-QC run `910507f6-cf47-49f6-947a-9d8542f823f4`.

### Level B: request-level configuration evidence

Evidence source:

- smoke script `--model` value;
- run request payload;
- `general_runs.options_json`;
- validation report's `model` field.

Meaning:

- The run was requested/configured for qwen3.6, but the platform did not record a
  per-call actual model row.

Current known examples:

- PPI weak smoke `weak-smoke-v0-ppi-150735`.
- Yibao weak smoke `weak-smoke-v0-yibao-150811`.

### Level C: execution-only evidence

Evidence source:

- trace/script/artifact proof that the deterministic workflow ran.

Meaning:

- Useful for workflow stability, but not sufficient to claim weak-model
  execution.

## 4. Step 0: Tool-Runtime Model Evidence Reconnaissance

Before launching new runs, inspect where `tool_runtime_v1` records or loses model
identity.

Questions:

1. Does `run_skill_sync` pass `model_override` to the LLM call path?
2. Does `_call_llm_with_tools` or the deep-agent runtime write the selected model
   into `agent_trace_json`, `workflow_trace_json`, `general_runs`, or another
   table?
3. Does the underlying LLM client write `llm_call_audit` for tool-runtime agent
   calls?
4. If no actual-call sink exists, is there a cheap, non-invasive way to add one
   later?

Scope of this reconnaissance:

- read code;
- query existing DB rows for known run ids;
- do not change runtime code in this slice unless the evidence gap is a
  one-line reporting bug with a focused test.

Deliverable:

- a short section in the closeout called `Tool-runtime model evidence sink`.

Decision:

- If tool-runtime actual-call evidence already exists, use it to upgrade PPI and
  Yibao evidence.
- If it does not exist, mark PPI/Yibao as Level B and do not overclaim.
- Only propose new instrumentation after this smoke pack, not inside it.

## 5. Step 1: Read-Only Evidence Reconciliation

Use existing runs first.

### Chart-QC

Use existing run:

- `910507f6-cf47-49f6-947a-9d8542f823f4`

Capture:

- status;
- final outcome;
- diagnostics;
- `qc_run.model_name` as manifest fallback;
- actual models from `llm_call_audit`.

Expected evidence level:

- Level A.

### PPI

Use existing run:

- `weak-smoke-v0-ppi-150735`

Capture:

- status;
- artifact list;
- parser trace terms;
- PHI scan result from the smoke artifact if available;
- model field from `weak-model-execution-smoke-v0`;
- actual model evidence if Step 0 finds a sink.

Expected evidence level before Step 0:

- Level B plus execution evidence.

### Yibao

Use existing run:

- `weak-smoke-v0-yibao-150811`

Capture:

- status;
- artifact list;
- deterministic script trace terms;
- warning list;
- model field from `weak-model-execution-smoke-v0`;
- actual model evidence if Step 0 finds a sink.

Expected evidence level before Step 0:

- Level B plus execution evidence.

## 6. Step 2: Re-Run Only If Evidence Is Insufficient

Do not re-run by default.

Re-run only if:

- an existing run cannot be found in the current DB;
- the artifact referenced by the smoke report is missing and needed for
  validation;
- Step 0 finds an actual-call evidence sink that was not captured by the prior
  smoke and a new run is needed to populate it;
- the existing smoke is shown to be stale or not actually using the current
  published skill.

If re-running:

- keep the run count minimal;
- use qwen3.6 routing;
- capture actual-call evidence if the path supports it;
- do not invent new clinical success cases.

## 7. Non-Goals

This plan does not:

- build a reusable evaluation platform;
- build LLM-as-judge scoring;
- judge professional clinical correctness;
- add Required-check productization;
- add PHI/case-context/case-facts evidence;
- change ECL;
- change model routing;
- create new skills;
- create new UI;
- modify clinical rules or parser logic.

## 8. Output

Create:

- `tasks/qwen36-minimal-weak-model-evidence-pack-2026-06-21.json`
- `tasks/qwen36-minimal-weak-model-evidence-closeout-2026-06-21.md`

The closeout must contain:

- exact run ids;
- evidence level per path;
- actual model proof per path, or explicit absence of such proof;
- workflow/tool evidence per path;
- whether the model skipped mandatory work;
- output-structure status;
- failure/gap classification.

## 9. Relationship To The Five Remaining Platform Items

### UI Upload / Launch Contract

Only revisit if PPI or another runtime-file smoke fails at the product input
entry. Otherwise keep it closed/minor polish.

### Required-Check

Only build if a real weak-model run skips mandatory operational work. Current
Yibao evidence has not shown that; the scripts ran.

### Weak-Model Execution Evaluation

This plan is the minimal evidence reconciliation step.

If PPI/Yibao remain Level B because tool-runtime actual-call evidence is absent,
the next platform improvement may be a narrow model-attribution instrumentation
for `tool_runtime_v1`, not a large eval platform.

### PHI / Case Context / Case Facts Evidence

Do not start from this smoke unless a real harness skill needs case facts as
runtime input or evidence. For 病历类 tasks, inspect the clinical method path
first.

### ECL Retirement

Still deferred. This smoke can contribute evidence, but it cannot retire ECL by
itself.

## 10. Review Questions

Ask the reviewer to answer:

1. Did the plan correctly switch from "run three new smokes" to "reconcile
   existing evidence first"?
2. Is the Level A/B/C evidence taxonomy strict enough to prevent overclaiming?
3. Is Step 0 the right precondition before claiming PPI/Yibao actual qwen3.6
   execution?
4. Does the plan keep Required-check, PHI/case evidence, and ECL retirement
   deferred unless the evidence creates concrete triggers?
5. Is any path still being counted as actual weak-model evidence without a
   matching evidence level?

