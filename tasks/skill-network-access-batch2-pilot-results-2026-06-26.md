# Skill Network Access Batch 2 Pilot Results - 2026-06-26

## Scope

Pilot target: verify the committed Batch 2 `web_fetch` foundation before adding `web_search`.

This pilot checks:

- local stack health
- `HOST_NETWORK` authorization gates
- `web_fetch` URL safety
- trace redaction
- adjacent host-tool/orchestration regressions

It does not enable browser automation, Team Agent, long-term memory, cross-run tasks, or lazy sandbox lifecycle changes.

## Local Stack

Command:

```bash
scripts/dev/status-local-stack.sh
```

Result:

- PostgreSQL ready
- Redis ready
- Qdrant ready
- backend ready on `127.0.0.1:8000`
- frontend ready on `127.0.0.1:3000`
- DB sentinel OK: `chart_qc_0603` / `病历质控0603`

## Verification

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_tool_runtime_network_tools -v
```

Result: 12 passed before Batch 3 changes. After Batch 3 added `web_search` and additional provider/redaction checks, the same test module has 16 passed.

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_tool_runtime_network_tools \
  backend.tests.unit.test_tool_runtime_host_case_context \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_tool_runtime_orchestration_tools -v
```

Result before Batch 3: 37 passed. After Batch 3 and additional provider/redaction checks: 41 passed.

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner -v
```

Result before Batch 3: 42 passed.

## Local Public-Web Note

Direct local public-web smoke was not used as the pass/fail gate on this machine:

- `example.com`, `www.wikipedia.org`, and `www.python.org` resolved locally to `198.18.*` reserved addresses and were correctly blocked by URL safety.
- Direct `http://93.184.216.34/` timed out from this machine.

This is an environment egress/DNS characteristic. The deterministic tests cover the accepted public-IP path with fake DNS/HTTP and the blocked private/reserved paths.

## Decision

Batch 2 pilot passes for the current environment.

Proceeding to Batch 3 is acceptable, with one constraint: real public-web smoke should be repeated in a clean network environment before enabling `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true` for broader users.
