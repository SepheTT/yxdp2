# Tool Runtime Lazy Sandbox Pilot Checklist

日期: 2026-06-26

## 目的

验证 lazy sandbox 的真实产品收益:

- 不需要文件/命令的 Agent/Skill run 不启动 sandbox。
- 需要写文件或执行命令时才启动 sandbox。
- URL safety、网络授权、artifact、取消语义不回归。

## 前置

- 分支: `codex/skill-studio-home-ia-simplify`
- 代码提交: `7f2c0002 feat: lazy sandbox for tool runtime`
- Tavily web search 已配置在本地 DB。
- `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true` 仅用于本地 pilot，不提交 env。

## Cases

### Case 1: Pure Direct Runtime Answer

输入: tool runtime 直接返回自然语言，不调用任何工具。

期望:

- `sandbox_started=false`
- `sandbox_session_id=null`
- `create_sandbox_session` 不被调用

结果: PASS

证据:

- `sandbox_started=false`
- `sandbox_session_id=null`
- trace steps 为空
- smoke 中用 `create_sandbox_session` 失败钩子保护，未被调用

### Case 2: Web Search Only

输入: 只调用 `web_search`。

期望:

- 搜索成功或结构化失败，但不启动 sandbox
- `sandbox_started=false`
- `sandbox_session_id=null`
- trace steps 只包含 `web_search`

结果: PASS

证据:

- Tavily provider 状态: `configured=true`, `enabled=true`, `ready=true`
- `sandbox_started=false`
- `sandbox_session_id=null`
- trace steps: `web_search`
- `result_preview` 只含脱敏摘要: `ok=true`, `result_count=2`
- smoke 中用 `create_sandbox_session` 失败钩子保护，未被调用

### Case 3: Web Fetch Blocked By URL Safety

输入: 调用 `web_fetch` 读取会被 URL safety 拦截的 URL。

期望:

- 返回 `ok=false`
- 有清晰 `safety_summary`
- 不启动 sandbox
- `sandbox_session_id=null`

结果: PASS

证据:

- `sandbox_started=false`
- `sandbox_session_id=null`
- trace steps: `web_fetch`
- `result_preview.error=url_not_allowed`
- `result_preview.reason=private_network_target`
- `safety_summary=DNS 解析到非公网地址`
- detail 指向 `127.0.0.1` 被拦截

### Case 4: Write File Starts Sandbox

输入: 调用 `write_file` 写 `/output/lazy-pilot.txt`。

期望:

- `sandbox_started=true`
- `sandbox_start_reason=tool:write_file`
- `sandbox_session_id` 非空
- artifact 正常收集

结果: PASS

证据:

- `sandbox_started=true`
- `sandbox_start_reason=tool:write_file`
- `sandbox_session_id=9a747e4f-afb6-4e0a-b52b-4989b48f43b4`
- trace steps: `write_file`
- artifacts: `lazy-pilot.txt`

### Case 5: Cancel Before Sandbox Start

输入: run 开始前/第一轮前已取消。

期望:

- run 返回 cancelled trace
- `sandbox_started=false`
- `sandbox_session_id=null`
- `create_sandbox_session` 不被调用

结果: PASS

证据:

- `cancelled=true`
- `sandbox_started=false`
- `sandbox_session_id=null`
- trace steps: `cancel_check`
- warnings: `tool_runtime_cancelled`
- smoke 中用 `create_sandbox_session` 失败钩子保护，未被调用

## Pass / Fail

通过条件:

- Case 1-5 全部符合预期。
- 不出现 `run_id`、`tool_runtime_v1`、sandbox 技术词泄露到用户面 smoke 输出。
- 不需要修改 URL safety 或网络权限。

失败条件:

- host-only 工具启动 sandbox。
- sandbox 工具不启动 sandbox 或 artifact 丢失。
- URL safety 被绕过或错误变得不可解释。
- cancel-before-start 仍启动 sandbox。

## Execution Results

执行时间: 2026-06-26 20:25:22 CST

执行方式:

- 使用真实 `run_tool_runtime_agent`。
- 使用 mock LLM 只固定工具调用顺序。
- host-only cases 用 `create_sandbox_session` 失败钩子保护，证明未启动 sandbox。
- `web_search` 使用本地 DB 中已配置的 Tavily provider。
- `web_fetch` 使用真实 URL safety。
- `write_file` 使用真实 sandbox，并仅 patch artifact persistence 避免写入持久库。

汇总:

| Case | 结果 | 关键证据 |
| --- | --- | --- |
| Pure Direct Runtime Answer | PASS | 无工具、无 sandbox、session id 为空 |
| Web Search Only | PASS | `web_search` 成功返回 2 条脱敏摘要、无 sandbox |
| Web Fetch Blocked By URL Safety | PASS | `url_not_allowed/private_network_target`、无 sandbox |
| Write File Starts Sandbox | PASS | `tool:write_file` 触发 sandbox、产物 `lazy-pilot.txt` |
| Cancel Before Sandbox Start | PASS | cancelled trace、无 sandbox |

结论:

- Lazy sandbox pilot 通过。
- Host-only Agent/Skill run 不再为直答、web_search、web_fetch safety failure 启动 sandbox。
- Sandbox 工具仍能按需启动 sandbox 并收集 artifact。
- URL safety、网络授权、取消语义未发现回归。

## Fast-follow Unit Tests

Claude review 后已把最值得防回归的 smoke 固化为单测:

- `web_fetch` URL safety 拦截不启动 sandbox。
- `write_file` 按需启动 sandbox，记录 `tool:write_file`，并收集 artifact。
- cancel-before-first-round 不启动 sandbox，也不调用 LLM。
- HOST_ORCHESTRATION: `list_skills` 不启动 sandbox。
- HOST_ORCHESTRATION: `run_skill` 早期参数错误不启动父 run sandbox。
- HOST_CONTEXT: `read_case_context` 不启动 sandbox。
- HOST_DB: `search_skill_kb` 不启动 sandbox。

测试结果:

- `backend.tests.unit.test_deep_agent_runtime.TestToolRuntimeRunner`: 51 passed
- `backend.tests.unit.test_tool_runtime_network_tools`: passed
- `backend.tests.unit.test_tool_runtime_orchestration_tools`: passed
- `backend.tests.unit.test_tool_runtime_host_case_context`: passed
