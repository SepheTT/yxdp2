# Skill Network Access Batch 2 Web Fetch Results - 2026-06-26

## Scope

Batch 2 adds the first host-side public web tool for network-enabled `tool_runtime_v1` Skills:

- new `HOST_NETWORK` realm
- global kill switch: `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED`
- per-run dispatch gate: `SandboxDispatchContext.network_tools_enabled`
- `web_fetch` tool
- URL safety layer with DNS/IP validation and redirect checks

This batch does not add:

- `web_search`
- browser automation
- lazy sandbox lifecycle changes
- Team Agent / message bus / cross-run task / long-term memory
- changes to medical strict, evidence convergence, launch_contract, Yibao/document, PPI, or Chart-QC gates

## Authorization Model

`web_fetch` is available only when all gates pass:

1. Skill version has `agent_policy_json.network_enabled == true`.
2. Platform setting `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true`.
3. `_build_tool_runtime_tool_set(..., network_tools_enabled=True)` appends network specs.
4. Registry accepts `Realm.HOST_NETWORK` only when `dispatch_ctx.network_tools_enabled` is true.

`web_fetch` is not configured through `tool_runtime_tools_json`. The product-level `允许访问互联网` switch is the source of truth.

## URL Safety

The safety layer is implemented in:

- `backend/app/services/tool_runtime/network_safety.py`

It blocks:

- non-http(s) schemes
- URL credentials
- localhost names
- loopback/private/link-local/multicast/unspecified/reserved IPs
- metadata IP `169.254.169.254`
- non-standard ports outside `80` and `443`
- redirects to blocked targets
- DNS answers where any resolved IP is blocked

Fetch execution connects to a validated resolved IP while preserving the original Host/SNI semantics.
Hostname handling uses real IP parsing instead of character-pattern guesses, so hostnames that look like hexadecimal text are still resolved as hostnames before IP validation.

## Tool Output

`web_fetch` returns:

- `url`
- `final_url`
- `status_code`
- `content_type`
- `title`
- extracted `text`
- `truncated`
- `redirects`
- `fetched_at`

Trace previews redact raw fetched text and keep only URL/status/content-type/title/text length metadata.

## Tests

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_tool_runtime_network_tools \
  backend.tests.unit.test_tool_runtime_host_case_context \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_tool_runtime_orchestration_tools -v
```

Result: 35 passed.
Updated targeted count after adding hostname, IPv6/IPv4-mapped, credentials, scheme, and trace-redaction coverage: 37 passed.

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner -v
```

Result: 42 passed.

```bash
PYTHONPATH=backend backend/.venv/bin/python -m py_compile \
  backend/app/services/tool_runtime/network_safety.py \
  backend/app/services/tool_runtime/network_tools.py \
  backend/app/services/tool_runtime/registry.py \
  backend/app/services/tool_runtime/sandbox_dispatch_context.py \
  backend/app/services/deep_agent_tool_runtime_service.py \
  backend/app/core/config.py
```

Result: passed.

## Local Smoke Note

Direct local smoke against public domains was not used as a pass/fail gate in this environment:

- `example.com`, `www.wikipedia.org`, and `www.python.org` resolved locally to `198.18.*` reserved addresses and were correctly blocked by URL safety.
- Direct `http://93.184.216.34/` timed out from this machine.

This appears to be a local DNS/network egress characteristic, not a `web_fetch` authorization or URL-safety failure. The deterministic unit tests use fake DNS/HTTP connections to verify the accepted public-IP path and blocked private/reserved paths.
