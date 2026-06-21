# Tool-Runtime Model Attribution Closeout

Date: 2026-06-21

## Scope

This slice fixes only model attribution for the `tool_runtime_v1` LLM call site.

It does not:

- change model routing;
- change prompts;
- change tool behavior;
- rerun or modify PPI/Yibao clinical logic;
- productize Required-check;
- add PHI/case-context evidence;
- change ECL.

## Review Correction Applied

The first plan pointed too broadly at `general_task_service.py`. Review found
the real seam:

- default general-skill calls already pass `general_run` source context;
- PPI/Yibao use the `tool_runtime_v1` path;
- `deep_agent_tool_runtime_service.run_tool_runtime_agent(...)` called
  `_call_llm_with_tools(...)` without `source_context`;
- therefore historical tool-runtime audit rows became `source_kind=unknown` and
  `run_id=NULL`.

Patch location:

- `backend/app/services/deep_agent_tool_runtime_service.py`

## Implementation

`run_tool_runtime_agent(...)` now sends this source context on every
tool-runtime LLM round:

```python
{
    "source_kind": "general_run",
    "source_id": run_id,
    "general_run_id": run_id,
    "run_id": run_id,
}
```

The explicit `run_id` field is included because
`registry_runtime.record_chat_completion_attempt(...)` writes
`llm_call_audit.run_id` from `source.get("run_id")`.

## Tests

Ran:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner.test_tool_runtime_llm_calls_include_general_run_source_context -v
```

Result: 1 test OK.

Also ran:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner -v
```

Result: 31 tests OK.

`py_compile` also passed for:

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/tests/unit/test_deep_agent_runtime.py`

## Minimal Real Smoke

A minimal `run_skill_sync(...)` smoke was run through the full `general_runs`
write path and into `tool_runtime_v1`.

- run id: `tool-runtime-attribution-general-run-1782028169`
- model: `qwen3.6-27b`
- output: `ATTRIBUTION_OK`
- warnings: none
- `general_runs.status=success`
- `general_runs.runtime_mode=deep_agent`
- `general_runs.execution_protocol=tool_runtime_v1`

The DB produced one `llm_call_audit` row:

| field | value |
| --- | --- |
| `source_kind` | `general_run` |
| `source_id` | `tool-runtime-attribution-general-run-1782028169` |
| `run_id` | `tool-runtime-attribution-general-run-1782028169` |
| `task_name` | `general_task` |
| `model_name` | `qwen3.6-27b` |
| `status_code` | `200` |
| `error_text` | `NULL` |

This proves the patched tool-runtime call site can now produce model
attribution rows correlated to the current `general_runs.run_id`.

## Boundary

This does not retroactively upgrade the historical PPI/Yibao weak-smoke runs.
Those rows remain Level B+C in the earlier evidence pack because their historical
audit rows were already written as `unknown` / `run_id=NULL`.

To upgrade PPI/Yibao to Level A, rerun them after this patch lands and verify
`llm_call_audit.run_id=<new general_run_id>` for each new run.
