# Skill Network Access Tools Plan - 2026-06-26

## 1. Decision

Network access should be a Skill-version capability, not a Default-Agent-only privilege.

The current product need is not merely "let the Default Agent browse". The next target is research-oriented Skills, and those Skills need controlled public web access while ordinary medical, PPI, Chart-QC, Yibao, and document Skills should remain offline by default.

Therefore the source of truth should be:

- `skill_versions.agent_policy_json.network_enabled`
- target default `false`
- editable in the Skill UI
- honored by both normal Skill runs and Default Agent child Skill runs
- never used to bypass each child Skill's own evidence, launch_contract, Yibao, document, PPI, Chart-QC, or medical boundaries

Important current-state correction: the UI currently appears to default this switch off when the key is missing, but the runtime does not. In the ordinary Skill execution path, missing `network_enabled` currently reaches runtime as a missing key and `agent_policy.get("network_enabled", True)` makes sandbox networking default on. N1 must fix that mismatch before adding web tools.

This plan does not introduce Team Agent, long-term memory, browser automation, cross-run tasks, or lazy sandbox.

## 2. Code Facts

### Existing Capability

yxdp2 already has a per-version network flag:

- `backend/app/core/database_pg.py`
  - `skill_versions.agent_policy_json`
- `backend/app/services/general_task_service.py`
  - parses `agent_policy_json` from the selected Skill version and passes it to runtime
- `backend/app/services/deep_agent_tool_runtime_service.py`
  - `run_tool_runtime_agent(..., agent_policy=...)`
  - starts the sandbox with:
    - `network_disabled=not agent_policy.get("network_enabled", True)`
- `backend/app/services/general_agent_runtime_service.py`
  - uses the same `agent_policy.network_enabled` idea for the older deep-agent path
  - also currently defaults missing `network_enabled` to network-on through `.get("network_enabled", True)`
- `frontend/src/components/skill-editor/AgentPolicyEditor.tsx`
  - already renders an `允许联网` switch
  - writes `agent_policy.network_enabled`
- `frontend/src/components/skill-editor/skillOverview.ts`
  - already shows `允许联网` as a capability

### Existing Limits

The current flag mainly controls whether the sandbox container is started with Docker network disabled or not.

Critical mismatch:

- UI missing key -> switch appears off
- runtime missing key -> sandbox network is on
- hidden Default Agent explicitly sets `network_enabled: False`, but ordinary Skill versions without this key can still default to network-on

So the first implementation step is not `web_fetch`; it is making the existing switch truthful.

It does not yet provide product-grade web tools:

- no `web_search`
- no `web_fetch`
- no URL/SSRF validation layer for tool calls
- no source URL trace format for research outputs
- no provider configuration path for search
- no product-facing run events like "正在搜索网页" / "已读取网页"

### Existing Tool Authority Boundary

`backend/app/services/tool_runtime/registry.py` is fail-closed.

Current realms:

- `SANDBOX`
- `HOST_DB`
- `HOST_CONTEXT`
- `HOST_PROCESS`
- `HOST_ORCHESTRATION`
- `RUN_STATE`

There is no `HOST_NETWORK` realm today.

`backend/app/services/tool_runtime/tool_authority.py` currently only supports host tools:

- `search_skill_kb`
- `read_case_context`

So web tools must not be smuggled into existing `HOST_DB` or `HOST_CONTEXT`. They need their own authority model.

## 3. Product Semantics

### What "Allow Network" Means

For a Skill version:

- Off:
  - no public web tools
  - sandbox stays offline
  - Skill can still use local input files, KB tools, task tools, and allowed existing tools
- On:
  - sandbox may access public internet
  - `web_fetch` may be exposed
  - `web_search` may be exposed if a global search provider is configured
  - every external URL/query is logged in the run trace

### Who Can Turn It On

For the first pilot, only admins should be able to turn internet access on.

Reason: network access is a high-risk capability. Owner-level editing can be reconsidered after the URL safety layer, audit traces, and research Skill pilot are proven.

Do not add a new runtime popup that lets an end user temporarily enable network for a run. That would create audit ambiguity and weaken reproducibility.

Scheduled tasks already have a separate `network_enabled` field and worker-side injection. Keep that path separate for now; do not merge scheduled-task overrides into this work.

### UI Wording

The UI should speak to normal Skill authors:

- label: `允许访问互联网`
- helper text:
  - `开启后，这个 Skill 可以读取公开网页并使用网页搜索/网页读取工具。默认关闭；只在科研、法规、公开资料检索等场景打开。`
- warning when enabled:
  - `请不要依赖需要登录的网站或内网地址；系统会阻止 localhost、内网和文件地址。`

Avoid technical wording such as:

- SSRF
- HOST_NETWORK
- realm
- tool_runtime_v1
- metadata IP

Those terms belong in developer docs and audit traces, not primary UI.

## 4. Phase N1 - Formalize the Existing Skill Network Switch

Goal: make the existing `agent_policy.network_enabled` switch a real product control.

N1 is a prerequisite for all later web-tool work. Today, the UI and runtime disagree on the missing-key default. Fixing that disagreement is part of N1, not an optional cleanup.

### Backend

No schema migration should be needed.

Required runtime fix:

- `backend/app/services/deep_agent_tool_runtime_service.py`
  - change sandbox startup logic so missing `network_enabled` means off
  - target shape: `network_disabled=not bool(agent_policy.get("network_enabled") is True)` or equivalent
- `backend/app/services/general_agent_runtime_service.py`
  - make the same missing-key -> off change for the older deep-agent path

Before changing this default, grep/audit existing Skill versions or seeded packages that may implicitly rely on network because the key is missing. If a Skill truly needs network, migrate or republish it with explicit:

```json
{
  "network_enabled": true
}
```

Do not preserve the current implicit network-on behavior for ordinary Skills. It contradicts the UI and the product boundary.

### N1 Audit Gate

This audit is required before flipping the runtime default.

Current local DB snapshot on 2026-06-26:

- deep_agent versions: 77
- missing `network_enabled`: 44
- published deep_agent versions missing `network_enabled`: 30
- explicit `network_enabled=true`: 1
- explicit `network_enabled=false`: 32

This suggests the target direction is right: most authors did not intentionally opt into network. But the 30 published versions that currently depend on the missing-key default must be checked before the runtime flip lands.

Required SQL:

```sql
SELECT
  skill_id,
  skill_version_id,
  runtime_mode,
  execution_protocol,
  is_published,
  bundle_root_path
FROM skill_versions
WHERE runtime_mode = 'deep_agent'
  AND is_published = 1
  AND (
    agent_policy_json IS NULL
    OR agent_policy_json::text NOT LIKE '%network_enabled%'
  )
ORDER BY skill_id, created_at DESC;
```

For each returned version with a bundle, grep the bundle for likely network dependency:

```bash
rg -n "pip install|requests\\.|urllib|httpx|aiohttp|curl|wget|https?://" <bundle_root_path>
```

Backfill rule:

- If the Skill genuinely needs internet, set explicit `network_enabled: true` before the runtime flip.
- If not, do nothing; the runtime flip will make the missing key behave as off.
- Do not bulk-set all missing keys to true.
- Do not bulk-set all missing keys to false unless there is a separate data-cleanup reason; missing should already mean false after the code change.

Regression smoke:

- After the runtime default flip, run at least one previously published deep_agent/tool_runtime Skill from the missing-key list.
- Confirm it still completes offline.
- If it fails only because it needed public internet, backfill that Skill to explicit `network_enabled: true` and rerun.

Confirm and, only if needed, tighten validation in:

- `backend/app/api/v1/skill_test.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/local_skill_package_service.py`
- `backend/app/services/bootstrap.py`

Validation should accept:

```json
{
  "network_enabled": true
}
```

and default missing values to false in runtime behavior, validation, and product interpretation.

Do not silently enable network for imported packages unless the manifest explicitly declares it.

### Frontend

Update wording and placement, not architecture:

- `frontend/src/components/skill-editor/AgentPolicyEditor.tsx`
  - rename visible label from `允许联网` to `允许访问互联网`
  - update helper copy
  - keep the same JSON key: `network_enabled`
- `frontend/src/components/skill-editor/skillOverview.ts`
  - keep capability display
  - update label/copy if needed
- Existing Skill editor save flow should continue to persist `agent_policy_json`

### Tests

Add or update focused tests:

- `frontend/src/components/skill-editor/skillOverview.test.ts`
  - network off -> disabled
  - network on -> enabled
  - missing/invalid policy -> unknown, not enabled
- backend policy validation test if current tests do not cover `network_enabled`

### Acceptance

- A Skill author can turn internet access on/off from UI.
- The saved version stores `agent_policy_json.network_enabled`.
- Off remains the default.
- Missing `network_enabled` is treated as off by runtime, not just by UI.
- No run behavior changes except copy/validation clarity.

## 5. Phase N2 - Add Safe Web Tool Authority

Goal: add a network tool realm and gating model before adding concrete web tools.

### Realm

Add a new realm:

```python
HOST_NETWORK = "host_network"
```

in:

- `backend/app/services/tool_runtime/registry.py`

Add allow rules for:

- `web_fetch`
- `web_search`

They should be:

- `access="read"`
- `side_effect=False`
- `mints_evidence=False`

Important: web results are sources for reasoning, not yxdp2 evidence tokens by default. A research Skill may cite URLs in its output, but medical evidence gates must remain governed by existing evidence systems.

### Double Gate

Network tools should require both:

1. Skill version policy:
   - `agent_policy.network_enabled is True`
2. Runtime tool activation:
   - the tool is added by `_build_tool_runtime_tool_set(...)` only when policy permits it

For defense in depth, add a field to `SandboxDispatchContext`, such as:

```python
network_tools_enabled: bool = False
```

Then registry can reject `HOST_NETWORK` unless `dispatch_ctx.network_tools_enabled` is true.

This mirrors the current stronger boundary used by task/orchestration tools:

- tools are only added when enabled
- registry still rejects unauthorized specs

### Tool Declaration

Use `agent_policy.network_enabled` as the product switch.

Do not require authors to manually edit `tool_runtime_tools_json` just to get `web_fetch` and `web_search`. That would make the UI feel broken: the author turns on "internet" but still cannot search.

`tool_runtime_tools_json` should continue to serve host data/context tools such as `search_skill_kb` and `read_case_context`.

## 6. Phase N3 - Add URL Safety Service

Goal: all web tools pass through one URL safety layer.

Add a small backend service, for example:

- `backend/app/services/tool_runtime/network_safety.py`

Responsibilities:

First implementation assumption: `web_fetch` and `web_search` run as host-side tool executors, not inside the sandbox. That makes URL safety mandatory because an unsafe fetch would target the host machine's network view. If a later design moves fetching into sandbox, keep the same validation layer anyway.

Future option: move fetch/search execution into a sandbox with restricted egress. That may reduce host-network exposure, but it is heavier and should not be mixed into the first web-tool batch.

### URL Rules

Allow:

- `http`
- `https`

Reject:

- `file:`
- `ftp:`
- `data:`
- `javascript:`
- missing host
- username/password in URL
- localhost names
- loopback IPs
- private IP ranges
- link-local IPs
- multicast
- unspecified addresses
- reserved addresses
- metadata IPs such as `169.254.169.254`

Ports:

- allow 80 and 443 by default
- reject non-standard ports in the first implementation unless a future product case explicitly needs them
- this avoids accidentally reaching public-hosted admin/debug services on unusual ports

Resolve hostnames before fetching and validate all resolved IPs.

Validate every redirect hop, not just the original URL.

Avoid DNS rebinding time-of-check/time-of-use gaps. The safest implementation is to connect to a previously resolved and validated IP while preserving the original Host/SNI semantics where the HTTP client allows it, or to use an HTTP client/resolver hook that guarantees the connection uses the already-validated address. Do not validate one DNS answer and then let the final request freely re-resolve.

### Limits

Default limits:

- connect timeout: 5 seconds
- read timeout: 15 seconds
- max redirects: 3
- max response bytes: 1 MB for text/html/plain
- max title length: 200 chars
- max extracted text: 20,000 chars

Content handling:

- support `text/html`
- support `text/plain`
- for `application/pdf`, first cut may return metadata and say PDF full-text extraction is not supported by web_fetch yet
- do not download arbitrary binary files in this phase

### Tests

Add unit tests for:

- localhost blocked
- `127.0.0.1` blocked
- `::1` blocked
- `10.0.0.1` blocked
- `172.16.0.1` blocked
- `192.168.1.1` blocked
- `169.254.169.254` blocked
- `file:///etc/passwd` blocked
- non-standard public port blocked
- redirect to private IP blocked
- DNS rebinding / changed-resolution path blocked or pinned to validated IP
- public https URL accepted
- oversized response truncated safely

## 7. Phase N4 - Add `web_fetch`

Goal: let a network-enabled Skill read a known public URL.

### Files

Add:

- `backend/app/services/tool_runtime/network_tools.py`

Tool schema:

```json
{
  "name": "web_fetch",
  "description": "Read a public web page by URL and return title, text summary, and source URL.",
  "parameters": {
    "type": "object",
    "properties": {
      "url": { "type": "string" },
      "purpose": { "type": "string" }
    },
    "required": ["url"]
  }
}
```

Executor output:

```json
{
  "ok": true,
  "url": "...",
  "final_url": "...",
  "title": "...",
  "content_type": "text/html",
  "text": "...",
  "truncated": false,
  "fetched_at": "..."
}
```

On block:

```json
{
  "ok": false,
  "error": "url_not_allowed",
  "reason": "private_network_target"
}
```

### Events

Add product display in:

- `backend/app/services/deep_agent_tool_runtime_service.py`
  - `_tool_runtime_progress_display(...)`

Suggested labels:

- started: `读取网页`
- finished: `已读取网页`
- blocked: `网页无法读取`

Payload should include:

- URL
- final URL
- status code
- content type
- truncated flag

Do not include raw HTML in events.

## 8. Phase N5 - Add `web_search`

Goal: let research Skills discover public URLs.

This requires a provider decision. Do not scrape general search engines without a provider contract.

### Provider Config

Add explicit settings, for example:

```env
WEB_SEARCH_PROVIDER=none
WEB_SEARCH_API_KEY=
WEB_SEARCH_API_BASE=
WEB_SEARCH_TIMEOUT_SECONDS=10
```

Supported first provider can be whichever deployment is available, but the interface should hide provider details from Skills.

If no provider is configured, `web_search` should return:

```json
{
  "ok": false,
  "error": "web_search_not_configured"
}
```

and the UI should show a plain message:

`网页搜索尚未配置`

### Tool Schema

```json
{
  "name": "web_search",
  "description": "Search public web pages and return a small list of candidate sources.",
  "parameters": {
    "type": "object",
    "properties": {
      "query": { "type": "string" },
      "max_results": { "type": "integer", "minimum": 1, "maximum": 10 }
    },
    "required": ["query"]
  }
}
```

Executor output:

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

Every result URL must also pass the URL safety validator before being returned to the agent.

### Events

Display copy:

- started: `搜索网页`
- finished: `找到公开资料`
- blocked/config missing: `网页搜索不可用`

## 9. Phase N6 - UI Integration

Goal: make network access understandable for Skill authors and ordinary users.

### Skill Editor

Update:

- `frontend/src/components/skill-editor/AgentPolicyEditor.tsx`

Behavior:

- keep one switch for network
- first pilot: render or enable the switch only for admins
- do not show separate `web_search/web_fetch` switches in the first cut
- explain that opening network enables public web tools for this Skill
- keep Advanced JSON for power users

### Skill Overview

Update:

- `frontend/src/components/skill-editor/skillOverview.ts`

Show:

- `允许访问互联网`
- state:
  - off
  - on
  - unknown if policy missing/invalid

### Run/Chat Progress

Reuse existing progress surfaces:

- `frontend/src/components/chat/agentActivity.ts`
- `frontend/src/components/chat/AgentActivityCard.tsx`
- `frontend/src/components/skill-run/runExecutionTimeline.ts`

Plain-language display:

- `搜索网页`
- `读取网页`
- `找到 5 条公开资料`
- `网页无法读取`

Avoid:

- `HOST_NETWORK`
- `SSRF`
- raw JSON
- internal URL validator codes unless collapsed into a readable reason

### Source Surfacing

For research Skills, final answers should include URLs when the Skill chooses to cite them.

Do not automatically treat web URLs as clinical evidence for medical gates. Web source display is separate from evidence convergence and medical evidence binding.

## 10. Phase N7 - Smoke Tests

### Backend Unit Tests

Add tests for:

- network tools absent when `network_enabled=false`
- network tools present when `network_enabled=true`
- ordinary non-network Skill cannot call `web_fetch`
- registry rejects `HOST_NETWORK` when `network_tools_enabled=false`
- URL safety blocks local/private/metadata/file URLs
- `web_fetch` truncates large pages
- `web_search` returns `web_search_not_configured` when provider missing

Likely files:

- `backend/tests/unit/test_tool_runtime_network_safety.py`
- `backend/tests/unit/test_tool_runtime_network_tools.py`
- `backend/tests/unit/test_tool_runtime_registry.py`

### Frontend Tests

Add or update:

- `frontend/src/components/skill-editor/skillOverview.test.ts`
- any existing AgentPolicyEditor test if present, or a small new one

### Local Smoke

Create or use a small research Skill:

- execution profile: `general_flexible`
- runtime mode: `deep_agent`
- execution protocol: `tool_runtime_v1`
- `agent_policy.network_enabled=true`

Smoke cases:

1. Network-off Skill asks to fetch a public URL.
   - expected: no web tools; graceful "network disabled" behavior
2. Network-on Skill fetches `https://example.com`.
   - expected: `web_fetch` succeeds
3. Network-on Skill fetches `http://127.0.0.1:8000`.
   - expected: blocked by URL safety
4. Network-on Skill searches a research query, if provider configured.
   - expected: results or `web_search_not_configured`, not crash
5. Default Agent calls a child research Skill.
   - expected: child Skill can use its own network setting; Default Agent does not bypass or rewrite it

## 11. Rollback

Rollback is simple if implemented behind a global flag.

Add:

```env
TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=false
```

Default should be false until pilot.

If disabled:

- UI can still save `network_enabled`
- sandbox networking follows the explicit Skill-version `network_enabled` setting
- `web_fetch/web_search` are not exposed

This lets us separate "sandbox can access network" from "productized web tools are enabled".

## 12. What Not To Do

Do not:

- enable network for all Skills by default
- make network a hidden run-time toggle outside Skill version config
- give ordinary Chat host network tools directly
- let Default Agent bypass a child Skill's own `network_enabled`
- allow localhost/private/metadata/file URLs
- add browser automation
- add Team Agent
- add long-term memory
- add cross-run task tables
- add lazy sandbox refactor
- treat public web URLs as medical evidence tokens by default
- add a generic host command/network tool

## 13. Recommended Implementation Batches

Do not implement N1-N7 in one commit.

The runtime default flip affects existing published Skills, so it should be isolated before adding new web tools.

### Batch 1 - Network Default Truthfulness

Scope:

1. Run the N1 audit SQL.
2. Grep affected bundles for implicit network dependency.
3. Backfill explicit `network_enabled: true` only for Skills proven to need internet.
4. Change both runtime paths so missing `network_enabled` means off:
   - `backend/app/services/deep_agent_tool_runtime_service.py`
   - `backend/app/services/general_agent_runtime_service.py`
5. UI copy polish:
   - `允许联网` -> `允许访问互联网`
   - first pilot admin-only
6. Tests and one historical Skill smoke from the affected list.

Acceptance:

- missing key no longer enables sandbox network
- UI and runtime agree
- explicit `network_enabled=true` still enables sandbox network
- at least one previously affected published Skill still works offline

This batch is independently revertible.

### Batch 2 - Safe Fetch Tool

Scope:

1. `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED` global flag, default false.
2. `HOST_NETWORK` realm and registry guard.
3. `SandboxDispatchContext.network_tools_enabled`.
4. `network_safety.py` with SSRF, redirect, port, size, content-type, and DNS rebinding/IP-pinning protections.
5. `web_fetch`.
6. Product-facing progress labels.
7. Unit tests and local smoke with `https://example.com` plus blocked localhost/private URL.

Acceptance:

- network tools absent when global flag is off
- network tools absent when Skill `network_enabled` is not explicitly true
- `web_fetch` works only for safe public HTTP/HTTPS pages
- blocked URLs fail closed with readable reasons

### Batch 3 - Search Interface

Scope:

1. `web_search` provider interface.
2. provider-less `web_search_not_configured` stub.
3. source URL validation for every returned search result.
4. progress labels.
5. tests.

Do not implement a real search provider until a provider is selected. The provider-less stub proves the permission, registry, URL safety, events, and UI path without committing to an external vendor.

## 14. Open Product Questions

These should be answered before enabling pilot broadly:

1. Which search provider should yxdp2 use for `web_search`?
2. After the first pilot, should non-admin Skill owners be allowed to turn on internet access?
3. Should PDF full-text fetching be part of the first research Skill, or should web_fetch only handle HTML/text initially?
4. Should network-on Skills display a visible badge in marketplace/list pages?

My recommendation:

- admin-only network toggle for the first pilot
- HTML/text `web_fetch` first
- provider-less `web_search` stub until search provider is confirmed
- visible "允许访问互联网" badge in Skill overview, not as a scary warning in normal run UI

## 15. Conclusion

Start with per-Skill network access, not Default-Agent-only browsing.

The existing code already has the right configuration anchor: `agent_policy.network_enabled`, but it has one critical mismatch: UI missing key looks off while runtime missing key currently behaves as on. The next work must fix that first, then formalize the UI/permission meaning and add safe web tools below it.

The smallest valuable implementation is:

- make missing `network_enabled` actually default off in runtime
- audit the 30 published missing-key deep_agent versions before flipping the default
- let selected research Skills turn it on in UI
- then add `web_fetch` with strict URL safety
- then add `web_search` interface gated by provider config
- keep medical/evidence/yibao/PPI/Chart-QC gates unchanged

## 16. Development Gate From Review

Before coding web tools, Batch 1 must prove these are true:

- missing `network_enabled` is treated as off by runtime
- any Skill that needs internet has explicit `network_enabled: true`
- the N1 audit SQL has been run
- affected bundles have been checked for obvious network dependency
- at least one affected historical Skill has been smoke-tested after the default flip

Before enabling `web_fetch/web_search`, these must be true:

- `web_fetch/web_search` activation checks `agent_policy.get("network_enabled") is True`
- `HOST_NETWORK` is denied by registry unless dispatch context says network tools are enabled
- first pilot network toggle is admin-only
- global `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED` can disable productized network tools
- URL safety defends the host network, including redirect validation, port restriction, and DNS rebinding/IP pinning
