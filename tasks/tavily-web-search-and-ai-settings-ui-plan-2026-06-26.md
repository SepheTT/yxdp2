# Tavily Web Search and AI Settings UI Plan - 2026-06-26

## 1. Goal

Add a real `web_search` provider using Tavily, then redesign the admin AI settings surface so model configuration and internet access configuration live together in one clear, ordinary-user-friendly place.

This plan is intentionally not only a backend provider plan. The product problem is broader:

- admins need to understand which AI capabilities are available;
- model providers and web search providers are both external AI services with keys, health, status, and cost implications;
- skill authors should see one simple "允许访问互联网" switch, not provider internals;
- ordinary users should only see plain run progress such as "搜索网页" / "读取网页", not `HOST_NETWORK`, `provider`, or raw API terms.

## 2. Existing Code Facts

Current relevant surfaces:

- Admin settings page: `frontend/src/app/(admin)/admin-settings/page.tsx`
  - already owns "全局运行模型", "PDF 解析引擎", and "模型服务";
  - it is long and technically dense, with provider/model/task-route forms on the same page.
- API client: `frontend/src/lib/api.ts`
  - has `/settings/llm-model`, `/settings/llm-model/qwen36-thinking`, `/admin/llm/*`, and PDF settings helpers.
- Settings API: `backend/app/api/v1/settings.py`
  - already exposes `/settings/llm-model`, `/settings/pdf-parse-engine`, and Qwen3.6 thinking settings.
- Runtime network tools:
  - `backend/app/services/tool_runtime/network_tools.py`
  - `backend/app/services/tool_runtime/network_safety.py`
  - `backend/app/services/tool_runtime/registry.py`
  - `backend/app/services/deep_agent_tool_runtime_service.py`
- Current `web_search` status:
  - provider-less tool shape exists;
  - gated by `network_enabled is True` + `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true` + `HOST_NETWORK`;
  - returns `web_search_not_configured` until a provider exists.
- Secret handling:
  - LLM provider keys are encrypted in `llm_provider.api_key_cipher` via `app.llm.key_manager`;
  - `system_settings.setting_value_json` is plain JSON and should not store Tavily API keys directly.

Memory/context note:

- Existing repo guidance points to `/admin-settings` as the natural home for model-specific LLM controls. This plan extends that same surface instead of creating a new settings page.

## 3. Product Principles

Use a capability-first settings model:

- "模型服务" answers: what intelligence does yxdp2 use?
- "互联网能力" answers: can agents search/read the public web?
- "文档解析" answers: how are uploaded PDFs parsed?

Avoid provider-first language in the primary UI. Put provider names and API details inside setup/edit drawers.

Plain UI vocabulary:

- Use "模型服务", "互联网检索", "网页搜索", "读取网页", "连接测试", "可用/未配置/已停用".
- Avoid "HOST_NETWORK", "SSRF", "realm", "tool_runtime_v1", "web_search_not_configured" in visible UI.
- Use "Tavily" only where the admin is choosing/configuring the provider.

## 4. Target UX

Important batching rule:

- The target UX below is the intended end state.
- Do not bundle the full `/admin-settings` IA refactor with the first Tavily provider commit.
- First prove secrets, provider mapping, and runtime gates; then improve the page structure.

### 4.1 Admin Settings Information Architecture

Refactor `/admin-settings` into a cleaner "AI 能力配置" page.

Recommended first-screen layout:

1. Top status strip
   - 模型服务: 已接管 / 未接管 / 观察中
   - 互联网检索: 可用 / 未配置 / 已停用
   - OCR: 可用 / 未就绪

2. Tabs or segmented navigation
   - `模型`
   - `互联网`
   - `文档解析`
   - `高级路由`

Rationale:

- model provider details and task routing are important, but they should not dominate the first screen;
- Tavily setup belongs beside model setup because both are external AI capability providers;
- "高级路由" keeps technical task-route controls available without forcing every admin to parse them.

### 4.2 Internet Tab

Primary card: "互联网检索"

Shows:

- status badge:
  - `未配置`
  - `已配置，未启用`
  - `可用`
  - `连接失败`
- provider:
  - Tavily
- what this enables:
  - "允许已授权的 Skill 搜索公开网页，并读取公开网页内容。"
- global switch:
  - "启用网页搜索"
  - maps to the Tavily provider config `enabled` field.
  - it does not replace the env kill switch.
- provider setup:
  - API Key password field
  - "测试连接" button
  - max results default
  - optional domains/exclude domains later, not first cut.

Important UI behavior:

- Do not expose separate `web_fetch` / `web_search` switches in the first cut.
- Explain that individual Skills still need their own "允许访问互联网" switch.
- Explain that deployment still has an emergency network-tool kill switch.
- Use a short warning: "搜索结果只是公开资料线索，不会自动成为医疗证据。"

### 4.3 Model Tab

Keep current model operations but make hierarchy clearer:

- Current runtime model card
- Qwen3.6 thinking card
- Provider list
- Model list

Move task routing out of the default view into "高级路由".

### 4.4 Skill Author UX

Keep `AgentPolicyEditor` simple:

- one switch: "允许访问互联网";
- helper text:
  - off: "此 Skill 只能使用上传文件、知识库和沙箱内文件。"
  - on but provider missing: "系统互联网检索尚未配置；此 Skill 仍无法搜索网页。"
  - on and provider ready: "此 Skill 可搜索公开网页并读取公开网页。"

First cut can show this as read-only status fetched from `/settings/web-search` or `/features`.

## 5. Backend Plan

### 5.1 Web Search Provider Service

Add a provider service:

- `backend/app/services/tool_runtime/web_search_provider.py`

Responsibilities:

- read effective web search settings;
- execute Tavily search;
- normalize provider result into:

```json
{
  "ok": true,
  "provider": "tavily",
  "query": "...",
  "results": [
    {
      "title": "...",
      "url": "...",
      "snippet": "...",
      "source": "tavily"
    }
  ]
}
```

Returned URLs must be filtered before they are sent to the agent.

Batch 4a can use a two-level policy:

- at search time, reject obviously unsafe URLs without network I/O:
  - non-http(s)
  - credentials
  - localhost names
  - private/loopback/link-local/metadata IP literals
- at read time, `web_fetch` still performs the full `network_safety.validate_public_url` DNS/IP/redirect validation.

This keeps search fast while preserving the hard SSRF boundary at fetch time. A later batch may add full DNS validation at search time if provider quality requires it.

### 5.2 Tavily Request Shape

First implementation should be deliberately conservative:

- endpoint: Tavily Search API
- auth: Tavily API key
- request:
  - `query`
  - `search_depth: "basic"`
  - `max_results: clamp(1, 10)`
  - `include_answer: false`
  - `include_raw_content: false`
  - `include_images: false`
  - timeout: `WEB_SEARCH_TIMEOUT_SECONDS`, default 10

Do not request raw page content from Tavily in v1. yxdp2 already has `web_fetch` for reading selected URLs through its own URL safety layer.

Provider endpoint policy:

- default API base should be Tavily's public API endpoint;
- Batch 4a UI should not expose API base. Keep the public Tavily endpoint fixed in product UI;
- if a dev/deploy override is ever needed, prefer env-only override and validate it separately at startup/test time;
- do not run Tavily provider calls through `web_fetch` URL safety, because that safety layer is for user/tool-requested web targets, not configured provider infrastructure.

### 5.3 Settings Storage

Do not store Tavily API key in plain `system_settings.setting_value_json`.

Recommended approach:

1. Add a small encrypted provider table for web search, or reuse/extract the LLM key-manager pattern.
2. Store non-secret fields in JSON:
   - provider id
   - enabled flag
   - max_results_default
   - created/updated metadata
3. Store secret API key encrypted:
   - `api_key_cipher`
   - `api_key_kid`

Minimal acceptable implementation:

- `web_search_provider_config` table:
  - `provider_id`
  - `provider_name`
  - `status`
  - `api_key_cipher`
  - `api_key_kid`
  - `settings_json`
  - `created_at`
  - `updated_at`
  - `updated_by`

Avoid a hardcoded env-only key if the product requirement is "配置放在系统设置里".

Deployment note:

- Tavily key encryption should reuse `app.llm.key_manager`, so production must have `SETTINGS_ENCRYPTION_KEY` configured just like persistent LLM provider keys.
- Dev/mock environments may use the existing temporary-key behavior, but warnings should make it clear that secrets will not survive restart in that mode.

### 5.4 Settings API

Add endpoints under existing settings/admin namespace:

- `GET /api/v1/settings/web-search`
  - returns sanitized status;
  - never returns API key.
- `PUT /api/v1/settings/web-search`
  - admin only;
  - creates/updates provider config;
  - accepts provider=`tavily`, api_key optional, enabled bool, max_results_default.
  - omitted or empty `api_key` keeps the previous encrypted key; only a non-empty key rotates the stored cipher.
- `POST /api/v1/settings/web-search/test`
  - admin only;
  - runs a small test query against Tavily;
  - filters returned URLs with the same search-time lightweight safety rules.

Response example:

```json
{
  "provider": "tavily",
  "status": "enabled",
  "configured": true,
  "env_network_tools_enabled": false,
  "provider_enabled": true,
  "ready": false,
  "last_test": {
    "passed": true,
    "result_count": 3
  }
}
```

### 5.5 Runtime Integration

Keep the network gate layered and fail-closed:

- `web_fetch`: `skill.agent_policy.network_enabled is True` AND `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true` AND registry `HOST_NETWORK`.
- `web_search`: all `web_fetch` gates AND Tavily provider configured AND Tavily provider enabled.

Do not move `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED` into ordinary DB settings in this batch. It remains the deployment-level emergency kill switch for all host network tools.

Update `_web_search_executor` in `network_tools.py`:

- provider missing -> keep `web_search_not_configured`;
- provider disabled -> `web_search_disabled`;
- Tavily call fails -> `web_search_failed`;
- obviously unsafe result URLs filtered out completely -> `web_search_no_safe_results`;
- success -> normalized result list.

Trace preview must remain compact:

- query
- result_count
- provider
- fetched_at

Do not store full snippets in trace preview. It is acceptable for the tool result sent to the LLM to include short capped snippets.

## 6. Frontend Plan

### 6.1 API Client

Update `frontend/src/lib/api.ts`:

- `getWebSearchSettings`
- `updateWebSearchSettings`
- `testWebSearchSettings`

Types:

- `WebSearchProvider = "none" | "tavily"`
- `WebSearchStatus = "not_configured" | "disabled" | "enabled" | "error"`

### 6.2 Batch 4a Minimal Admin Settings UI

File:

- `frontend/src/app/(admin)/admin-settings/page.tsx`

First cut:

- append a compact "互联网检索" section to the existing page;
- do not refactor the existing model/PDF/route sections yet;
- show provider status, API key update, provider enabled switch, default max results, and test query;
- explicitly show these states:
  - "未配置": no encrypted Tavily key yet;
  - "已配置，未启用": key exists but provider `enabled=false`;
  - "已启用，但系统互联网总开关未开启": provider enabled but `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=false`;
  - "可用": provider enabled and env network-tool switch on;
  - "连接失败": latest test failed or provider call failed.
- keep copy plain and avoid internal terms.

This is enough to configure Tavily without risking regressions in the current model provider and task-route UI.

### 6.3 Batch 4b Admin Settings Refactor

Recommended decomposition before editing deeply:

- `components/admin-settings/AiSettingsStatusStrip.tsx`
- `components/admin-settings/ModelSettingsPanel.tsx`
- `components/admin-settings/InternetSettingsPanel.tsx`
- `components/admin-settings/DocumentParsingPanel.tsx`
- `components/admin-settings/AdvancedRoutingPanel.tsx`

This avoids making the already-long admin settings page harder to maintain.

Do this as a separate UI/UX batch after Batch 4a is green. Before splitting the 986-line page, add regression tests around current model provider, Qwen3.6 thinking, PDF parsing, and task-route controls.

UI rules:

- No nested cards.
- Cards only for primary panels.
- Dense but readable admin workflow.
- Button labels should be plain:
  - "保存配置"
  - "测试连接"
  - "停用"
  - "启用"
- Avoid showing raw env variable names in the primary UI. Put env names in a small "部署说明" disclosure if needed.

### 6.4 InternetSettingsPanel

Fields:

- Provider select:
  - Tavily
- API key:
  - password input
  - placeholder: "粘贴 Tavily API Key"
  - helper: "密钥只保存加密后的值；保存后不会再次显示。"
- Enable switch:
  - "启用互联网工具"
- Default max results:
  - select or number input 3 / 5 / 10
- Test query:
  - default: "PPI adverse effects"
  - button: "测试连接"

State messages:

- Not configured:
  - "还不能搜索网页。添加 Tavily API Key 后可测试连接。"
- Configured but global off:
  - "已保存 Tavily，但互联网工具暂未启用。"
- Ready:
  - "已可供开启联网权限的 Skill 使用。"
- Test failed:
  - show concise cause, not provider stack trace.

### 6.5 Skill Editor Status

Enhance `AgentPolicyEditor` later in this same work if low cost:

- fetch web search readiness;
- when author toggles `network_enabled=true`, show:
  - ready: "此 Skill 可搜索并读取公开网页。"
  - not ready: "系统尚未配置网页搜索；保存后仍需管理员配置互联网服务。"

Do not add Tavily fields to Skill Editor.

## 7. Tests

Backend:

- settings service:
  - creates Tavily config with encrypted key;
  - GET never returns key;
  - update without api_key keeps old key;
  - non-admin cannot update/test.
- Tavily provider:
  - maps Tavily results to normalized `{title,url,snippet,source}`;
  - applies `max_results` clamp;
  - filters obviously unsafe result URLs;
  - handles 401/429/5xx/timeouts as structured errors;
  - does not leak API key in errors.
- runtime:
  - `web_search_not_configured` still works;
  - Tavily configured success works with fake HTTP;
  - `HOST_NETWORK` gates remain fail-closed.

Frontend:

- Internet panel renders:
  - not configured;
  - configured disabled;
  - ready;
  - failed test.
- API key input clears after save / does not reveal stored key.
- Model tab and Qwen3.6 thinking controls still render.
- Existing admin settings tests, if any, remain green.

Smoke:

1. Set Tavily key in UI.
2. Test query returns safe results.
3. Enable `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED` in the environment and enable the Tavily provider in settings.
4. Run a network-enabled research Skill:
   - `web_search` finds sources;
   - `web_fetch` can read one result URL;
   - final answer includes source URLs.
5. Run a network-disabled Skill:
   - `web_search` and `web_fetch` are not exposed.
6. Try malicious/private URLs from search-result mock:
   - obviously unsafe URLs are filtered at search time;
   - full DNS/IP validation still happens when the agent calls `web_fetch`.

## 8. Rollout

Batch 4a - Tavily Backend and Minimal Settings UI

- Add encrypted Tavily config storage.
- Add settings endpoints.
- Implement Tavily provider.
- Add minimal "互联网检索" section to the existing admin settings page.
- Add backend and focused frontend tests.

Batch 4b - Admin Settings UX Refactor

- Split `/admin-settings` into status strip and capability panels.
- Move advanced model task routing into an "高级路由" panel.
- Preserve existing model/PDF behavior with tests.

Batch 4c - Pilot

- Configure Tavily in UI.
- Run controlled research Skill.
- Record result in `tasks/`.

## 9. Decisions Needed Before Coding

1. Should the global `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED` remain an env kill switch, or should the UI switch write a DB setting while env remains an emergency override?
   - Decision for Batch 4a: keep env as the deployment-level emergency kill switch. The UI switch controls only Tavily provider `enabled`.
   - Revisit DB-level global network-tool switching only after web_search/web_fetch pilot data exists.

2. Should Tavily be the only v1 provider?
   - Recommendation: yes. Add provider interface, but implement only Tavily now.

3. Should snippets be stored in trace?
   - Recommendation: no for trace preview; yes in tool result to the LLM, capped.

## 10. Non-Goals

Do not do in this batch:

- browser automation;
- scraping public search engine HTML directly;
- Team Agent;
- lazy sandbox lifecycle changes;
- long-term memory;
- cross-run task system;
- treating web search results as medical evidence automatically;
- adding Tavily fields to each Skill.

## 11. First Implementation Task

Build Batch 4a backend first:

1. encrypted Tavily config storage;
2. `GET/PUT/POST /settings/web-search`;
3. Tavily provider with fake-HTTP tests;
4. runtime `web_search` success path;
5. provider enabled gate layered after the env kill switch.

Reason:

- if backend storage/security is wrong, UI polish does not matter;
- this lets reviewers focus on secrets, provider mapping, and runtime gates before UI work.

Then add the minimal Internet section to the existing admin settings page in a second commit. Leave the full tabs/panel refactor for Batch 4b.
