# Default Agent Runtime Final Closeout

日期: 2026-06-26

## 目的

合并当前 Agent runtime 主线前，确认 Chat/SSE 真实路径没有被 lazy sandbox、web_search/Tavily、Default Agent 改动破坏。

本次不是 UI 4b；UI/UX 设置页重构应作为后续独立工作。

## 当前分支

- branch: `codex/skill-studio-home-ia-simplify`
- latest commit before closeout: `15db9b43 test: cover lazy sandbox pilot paths`

## Chat/SSE 真机验证

环境:

- backend: `http://127.0.0.1:8000`
- frontend: `http://127.0.0.1:3000`
- `FEATURE_DEFAULT_AGENT_CHAT=true`
- `FEATURE_DEFAULT_AGENT_PREFLIGHT` 未显式开启
- `TOOL_RUNTIME_NETWORK_TOOLS_ENABLED=true`
- Default Agent substrate: `network_enabled=false`

说明:

Default Agent 当前仍明确没有 web_search/web_fetch 工具。互联网能力由开启网络权限的普通 Skill 使用，不由 Default Agent substrate 直接联网。

### Case 1: 简单直答

输入:

`请用一句话解释 PPI 是什么。`

证据:

- session_id: `b7e99990-f495-4913-9d94-1bf4f44020f8`
- run_id: `d3ad5347-5a09-47e7-83d5-63bfadf4724e`
- `general_runs.status=success`
- `general_runs.run_purpose=agent_chat`
- `general_runs.sandbox_session_id=null`
- `trace_json.agent_trace.sandbox_started=false`
- `trace_json.agent_trace.steps=[]`
- general_run_events: `started`, `llm_round_started`, `completed`, `completed`
- 最终输出不包含 `tool_runtime_v1` / `sandbox_session_id` / `sandbox_started` / `sandbox_start_reason`

结果: PASS

### Case 2: Default Agent 查找可调用能力

输入:

`请查找你可以调用的 PPI 或药学点评相关能力，只列出候选，不要执行。`

证据:

- session_id: `c1f7a94f-bfde-4f91-8432-76e246083855`
- run_id: `cb7b9792-1929-4cdb-93a8-2943f9ca3e17`
- `general_runs.status=success`
- `general_runs.run_purpose=agent_chat`
- `general_runs.sandbox_session_id=null`
- `trace_json.agent_trace.sandbox_started=false`
- `trace_json.agent_trace.steps=[list_skills, list_skills]`
- general_run_events 包含 `tool_call_started/list_skills` 与 `tool_call_finished/list_skills`
- 最终输出不包含 `tool_runtime_v1` / `sandbox_session_id` / `sandbox_started` / `sandbox_start_reason`

结果: PASS

## 收口判断

P0: 无。

P1: 无。

P2:

- `completed` 事件仍有两条。这是既有 `deep_agent` runtime completed + `run_skill_sync` terminal completed 双事件，不是本轮新增阻断。
- Case 2 中模型调用了两次 `list_skills`。已有 list-skills repeat guard 与 D1 prompt 收敛，未造成 sandbox 启动或失败；后续可继续按真实 pilot 数据调 prompt。
- Admin Settings 4b UI/UX 重构尚未开发，应在合并后单独做。

## 结论

当前 Agent runtime 主线可以合并:

- Chat 默认 Agent 入口可用。
- 直答与 host-only 编排不会启动 sandbox。
- `sandbox_session_id=null` 在 Chat/SSE + DB 写回路径可正常工作。
- 最终用户文本未泄露 sandbox/runtime 技术词。
- web_search/Tavily 与 lazy sandbox 的职责边界清楚: Default Agent substrate 不直接联网，联网能力由具体开启网络权限的 Skill 使用。
