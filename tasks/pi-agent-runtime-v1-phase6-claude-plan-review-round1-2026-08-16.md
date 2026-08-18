# Claude Phase 6 Plan Review — Round 1

**Reviewer:** Claude Code, Opus, xhigh, fresh read-only context

**Reviewed base:** `a964c182a050c0dff80db67c32f6789db01f5597`

**Target:** `tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

**Reviewer result:** `VERDICT: CHANGES_REQUIRED`

## 1. 总体判断

方向、边界和只读取证可信；本机数据库快照与主要静态断言均被独立复核。但计划尚不能交给 Codex 执行 6A-6C，因为三条承重契约与现行代码冲突或缺失：生产 loopback 拓扑、长任务 Tool 协议、以及 Default Agent run-scoped host state/finalizer 归属。

## 2. 严重问题（P0）

### P0-1 loopback-only 与独立 compose service 冲突

- `backend/app/core/config.py:874-880` 只允许 Python 连接 loopback Node URL。
- `agent-runtime/src/config.ts:68-70` 只允许 Node bind loopback。
- `agent-runtime/src/config.ts:91-94` 只允许 Node 回调 loopback HTTP Python Gateway。
- 原计划却要求独立 compose service 通过内部 service DNS 通信。

必须在计划中冻结：保持 loopback 并共享 backend 网络命名空间/容器，或明确授权修改三处 fail-closed 校验及最高优先级文档。还需明确哪些 backend 系容器启用 runtime 和 reconciler 的单实例 owner。

### P0-2 现有同步 30 秒 ToolReceipt 协议装不下长任务

- `backend/app/services/agent_tool_gateway_service.py:208-230` 只允许三个 Phase 4/5 工具，且在同步事务内执行。
- `contracts/agent-runtime/v1/tool-receipt.schema.json` 只有 terminal status。
- `agent-runtime/src/providers/yxdp-python-tool-gateway.ts:292` 把 deadline 固定为 30 秒。

`run_skill`、sandbox `execute_command` 和部分 KB/Artifact 工作可能超过 30 秒。计划必须冻结 additive async acceptance/status/cancel 协议、Python-owned per-tool deadline、白名单/effect mapping，以及 Phase 4/5 terminal receipt 兼容规则。

### P0-3 Default Agent 的 run-scoped host state 无主

- `backend/app/services/tool_runtime/capability_decision_state.py:9-47` 的 discovery/selection 状态绑定 LLM round。
- `backend/app/services/deep_agent_tool_runtime_service.py:4057-4062` 每轮推进/交付 decision state。
- `backend/app/services/tool_runtime/registry.py:236-259` 对每次工具调用执行跨工具决策门。
- `backend/app/services/deep_agent_tool_runtime_service.py:3899,4042-4051` 会宿主合成 `run_skill`。
- 同文件 `:2339,2365,2528,5051,5091` 分别持有 HostReceiptRegistry、EvidenceTokenLedger、run sandbox 和最终 KB citation audit/final text rewrite。

计划必须冻结 Python host-run session 的 durable state/lifecycle、Node->Python round 信号、host directive/terminal 控制、recoverable sandbox，以及 `audit_kb_citations` 在 Pi final message commit 之前的 finalizer 契约。该 Python host state 只能是 policy/evidence/resource state，不得成为第二 program counter。

## 3. 重要问题（P1）

1. reset/delete/bulk-delete 从同步 204/同步计数变为 lifecycle operation，但计划未定义 202 response、operation query、失败 UI、批删计数语义。
2. Pi 父 Run 没有 `general_runs` 行；现有 `runProgressByToolCall`、heartbeat watchdog 和 Stop runId 会失去来源。必须冻结 Pi progress projection 和 cancel target。
3. `requested_skill_id/version_id` one-turn hard handoff 与可变 `default_skill_id` 未进入 parity matrix；文件附件 `/input` 和 `referenced_doc_ids -> kb_scope` 也遗漏。
4. `default_agent_turn_v1` exact route 与会话模型选择的关系、route 配置/qualification owner 未定义。
5. allowlist 缺失时“所有新 session 失败”与“只阻断 Pi eligible session”表述冲突。
6. Default Agent tools 没有 `max_effect` 映射，`chat_session/default_agent_v1` 也没有 active binding partial unique index 要求。

## 4. 一般问题与优化项（P2）

1. 点名使用 `database_pg.py` table declaration + idempotent `_migrations`，不要让实现者在 Alembic 与 inline migration 之间猜。
2. 当前 live `chat_sessions` 有声明外迁移列，取证应修正为完整 live schema。
3. 说明 `client_message_id` 是否同时修复 legacy retry。
4. Node `no_active_drive` 不能当作 cancel 成功，必须走 reconciliation。
5. lifecycle reconciler 应明确扩展现有 FastAPI reconciler还是新增 owner。
6. `/metrics` 需冻结格式与鉴权。
7. Agent Runtime Docker build context 必须是 repo root，才能访问 `third_party/pi` file dependency。
8. 统一使用当前代码的 env 名：`AGENT_RUNTIME_NODE_URL`、`AGENT_RUNTIME_NODE_SERVICE_TOKEN`、`AGENT_RUNTIME_PYTHON_SERVICE_TOKEN`。
9. 写明 6A 无产品流量时如何执行 lifecycle crash matrix。

## 5. 缺失内容

1. Node session delete / committed messages / live observer / metrics 的方法、路径、schema、幂等、鉴权和错误码。
2. Pi entry/event 到 `chat_messages` 的逐类映射、tool_call_id 和 seq 分配。
3. `chat_agent_turns`、`agent_session_lifecycle_operations` 的 DDL/state/FK/cascade。
4. 长任务 async Tool 协议。
5. Python host-run durable session 与 pre-commit finalizer。
6. Default Agent exact model route 配置与 qualification。
7. 文件附件与 KB scope 平价。
8. reset/delete/bulk-delete HTTP/UI 契约。
9. runtime-enabled container 清单与 reconciler single owner。

## 6. 最容易导致反复返工的点

1. loopback 网络边界。
2. async Tool contract。
3. run-scoped host state 与 finalizer。
4. projection/progress/cancel 数据源。
5. model route 与用户模型选择。

## 7. 建议的修订顺序

1. 冻结 loopback production topology、容器清单和 reconciler owner。
2. 新增 Default Agent execution contract，关闭长任务与 host-run state/finalizer。
3. 重写 parity matrix，补 capability handoff、default skill、attachments、KB scope、model、max_effect。
4. 补 lifecycle API/UI、progress/cancel、projection mapping 和 DDL。
5. 修 allowlist、migration、env、build context、metrics、cancel 等 P1/P2。
6. 重写可执行验证矩阵。

VERDICT: CHANGES_REQUIRED
