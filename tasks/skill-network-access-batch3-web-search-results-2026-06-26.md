# Skill Network Access Batch 3 Web Search Results - 2026-06-26

## Scope

Batch 3 adds the `web_search` tool shape behind the same network authorization chain as `web_fetch`.

This batch intentionally does not bind a real external search provider yet. Until a provider is selected and configured, `web_search` returns a clear `web_search_not_configured` result.

## Authorization Model

`web_search` is exposed only when all existing network gates pass:

1. Skill version has `agent_policy_json.network_enabled == true`.
2. Platform setting `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true`.
3. `SandboxDispatchContext.network_tools_enabled=true`.
4. Registry accepts `Realm.HOST_NETWORK` for the exact read-only/no-side-effect/no-evidence `web_search` spec.

The tool is not configured through `tool_runtime_tools_json`; the product-level `允许访问互联网` switch remains the source of truth.

## Provider Config

New settings:

```env
WEB_SEARCH_PROVIDER=none
WEB_SEARCH_API_KEY=
WEB_SEARCH_API_BASE=
WEB_SEARCH_TIMEOUT_SECONDS=10
```

Current supported behavior:

- `WEB_SEARCH_PROVIDER=none` or empty: return `web_search_not_configured`
- any other provider id: return `web_search_provider_unsupported`

No provider keys are logged or returned to tools.

## Tool Output

Configured-provider success shape is reserved for a later provider batch:

```json
{
  "ok": true,
  "query": "...",
  "results": [
    {
      "title": "...",
      "url": "...",
      "snippet": "...",
      "source": "..."
    }
  ]
}
```

Current no-provider output:

```json
{
  "ok": false,
  "error": "web_search_not_configured",
  "reason": "web search provider is not configured",
  "results": []
}
```

Trace previews summarize query and result count only.

## Plain Display

- success: `搜索网页` / `找到 N 条公开资料`
- not configured: `网页搜索不可用` / `网页搜索尚未配置`

## Boundaries

Not included:

- real search-provider integration
- scraping public search engines without a provider contract
- browser automation
- lazy sandbox lifecycle changes
- Team Agent / message bus / cross-run task / long-term memory
- changes to medical strict, evidence convergence, launch_contract, Yibao/document, PPI, or Chart-QC gates

## Tests

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_tool_runtime_network_tools -v
```

Result: 16 passed.

The module now covers:

- `web_fetch` URL safety and redaction
- `web_search` registry gating
- `web_search_not_configured`
- `web_search_provider_unsupported`
- `query_required`
- `max_results` clamp
- `web_search` trace summarization
- network tool exposure only when the network gate is enabled

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_tool_runtime_network_tools \
  backend.tests.unit.test_tool_runtime_host_case_context \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_tool_runtime_orchestration_tools -v
```

Result: 41 passed.

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner -v
```

Result: 42 passed.

## Decision

Batch 3 provider-less tool shape is complete. The next product decision is provider selection for a real search backend.
