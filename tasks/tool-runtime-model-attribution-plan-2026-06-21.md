# Tool-Runtime Model Attribution Plan

Date: 2026-06-21

## 0. Purpose

The Qwen3.6 evidence pack showed a narrow gap:

- Chart-QC already has Level A per-run model evidence through
  `llm_call_audit.run_id`.
- PPI and Yibao weak-smoke runs have qwen3.6 request-level evidence and
  successful tool/artifact evidence, but no `llm_call_audit` rows correlated to
  their `general_runs.run_id`.
- The same weak-smoke time window contains 46 `general_task/qwen3.6-27b`
  audit rows, but all are `source_kind=unknown` and `run_id=NULL`.

This plan fixes only that attribution gap.

## 1. Goal

Make `tool_runtime_v1` / `general_runs` LLM calls produce auditable model rows
that are correlated to the current `general_runs.run_id`.

Success means a future PPI or Yibao weak-model smoke can be classified as
Level A actual-call evidence without building a general weak-model evaluation
platform.

## 2. Non-Goals

Do not:

- build a reusable eval platform;
- add LLM-as-judge scoring;
- judge clinical correctness;
- productize Required-check;
- add PHI/case-context/case-facts evidence;
- change ECL;
- change model routing;
- create or modify skills;
- change PPI/Yibao clinical logic;
- add frontend UI.

## 3. Current Code Facts To Recheck Before Editing

Known from the evidence pack work and follow-up review:

- `general_task_service.run_skill_sync(...)` has `model_override`.
- `_execute_default(...)` in `general_task_service.py` already passes
  `source_context={"source_kind":"general_run", ...}` on its direct LLM call
  sites. The default path is not the gap.
- The `tool_runtime_v1` path dispatches from `general_task_service.py` into
  `deep_agent_tool_runtime_service.run_tool_runtime_agent(...)`.
- `deep_agent_tool_runtime_service.py` reuses the shared
  `_call_llm_with_tools(...)` helper, but the tool-runtime call site currently
  passes only `llm_kwargs` (`model` / `temperature` / `max_tokens`) and not
  `source_context`.
- `registry_runtime.record_chat_completion_attempt(...)` persists the
  `source_context` into `llm_call_audit`.
- `llm_registry_service.infer_source_context(...)` can map
  `general_run_id` to `source_kind=general_run`.

But the historical PPI/Yibao weak-smoke audit rows were still
`source_kind=unknown`, `run_id=NULL`.

Therefore the gap is specific to the tool-runtime call site, not to the shared
LLM helper or the default general-skill path.

## 4. Step 0: Baseline Calibration

Review already calibrated current `origin/main`:

- default general-skill LLM calls already pass `general_run` source context;
- `tool_runtime_v1` calls do not;
- the patch is still needed, but only at the tool-runtime call site.

Implementation should still avoid broad rewrites: do not touch default-path LLM
call sites unless a focused test proves they regressed.

## 5. Step 1: Patch The Smallest Source-Context Seam

If Step 0 fails, patch only the missing correlation seam.

Expected location:

- `backend/app/services/deep_agent_tool_runtime_service.py`

Expected shape:

- Ensure every `tool_runtime_v1` LLM call made for a `general_runs` row passes a
  source context equivalent to:

```python
{
    "source_kind": "general_run",
    "source_id": run_id,
    "general_run_id": run_id,
    "run_id": run_id,
}
```

Include both `general_run_id` and `run_id`: the former matches the existing
general-run source convention, while `llm_call_audit.run_id` is populated from
the explicit `run_id` field in `registry_runtime.record_chat_completion_attempt`.

Important:

- Keep the same model-routing behavior.
- Do not change prompt text.
- Do not change artifact generation.
- Do not change tool execution semantics.
- Do not require successful audit writes for non-clinical general runs unless
  existing policy already does so. Audit failure should remain best-effort for
  `general_run`.

## 6. Step 2: Focused Tests

Add tests that prove attribution, not model quality.

Minimum tests:

1. A focused tool-runtime unit test:
   - runs `run_tool_runtime_agent(...)` with a known `run_id`;
   - patches `general_task_service._call_llm_with_tools`;
   - asserts the call receives `source_context`;
   - asserts `source_kind=general_run`;
   - asserts `source_id=<run_id>`;
   - asserts `general_run_id=<run_id>`;
   - asserts `run_id=<run_id>`.

2. A no-regression test for the no-run or non-general path:
   - missing run context still falls back safely;
   - no clinical `review_run` / `qc_run` audit behavior regresses.

3. If practical, a lightweight integration-style or smoke test:
   - create a synthetic `general_runs` id;
   - run a mocked/minimal general-task LLM call;
   - assert one `llm_call_audit` row is correlated to that id.

Do not add a large smoke runner.

## 7. Step 3: Minimal Real Evidence Refresh

After tests pass, run the smallest real qwen3.6 refresh needed to prove the
fix.

Preferred:

- one minimal tool-runtime smoke that emits at least one LLM call and one
  correlated audit row.

Only rerun PPI/Yibao if:

- the attribution fix works in the minimal smoke; and
- we want to upgrade their evidence pack from Level B+C to Level A.

If rerunning PPI/Yibao:

- keep existing inputs;
- do not alter clinical rules;
- collect only:
  - run id;
  - status;
  - artifact presence;
  - `llm_call_audit` rows with `run_id=<run_id>`;
  - model names and error counts.

## 8. Step 4: Evidence Pack Update

If Level A evidence is obtained, update or add a small follow-up evidence file:

- exact new run ids;
- actual `llm_call_audit` rows per run;
- model name;
- call counts;
- errors;
- artifact/trace continuity.

Do not rewrite the earlier pack as if the historical rows had always been
Level A. Keep the historical distinction clear.

## 9. Acceptance Criteria

This slice is complete when:

1. Current-code calibration is recorded.
2. If code was needed, focused tests prove `general_run` attribution.
3. At least one current tool-runtime run has `llm_call_audit` rows correlated to
   its `general_runs.run_id`.
4. If PPI/Yibao are rerun, their Level A upgrade is backed by per-run audit rows.
5. Required-check, PHI/case evidence, and ECL remain untouched.

## 10. Review Questions

Ask the reviewer:

1. Is this still the smallest useful next step after the Qwen evidence pack?
2. Does the plan correctly distinguish the already-fixed default path from the
   still-missing tool-runtime path?
3. Is the proposed source context shape correct for `llm_call_audit`?
4. Are tests focused on attribution rather than model quality?
5. Does the plan avoid expanding into weak-model evaluation, Required-check,
   PHI/case-context, or ECL retirement?
