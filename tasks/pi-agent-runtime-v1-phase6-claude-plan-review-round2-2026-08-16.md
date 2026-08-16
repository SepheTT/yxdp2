# Claude Phase 6 Plan Review — Round 2

**Reviewer:** Claude Code, Opus 5, xhigh, fresh read-only context

**Session:** `3aaaed6d-9df8-4663-9f22-d8349d8b9093`

**Reviewed base:** `a964c182a050c0dff80db67c32f6789db01f5597`

**Target:** `tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

**Reviewer result:** `VERDICT: CHANGES_REQUIRED`

## 1. 总体判断

Round 1 的 shared-netns、additive async Tool contract、durable Host Policy Session 和 pre-commit finalizer 方向正确，取证 JSON 的主要静态断言已被独立复核。但方案仍有两个 P0 与六个 P1，实施者仍需在编码期做重大设计决定，因此 6A–6C 均尚未 READY。

## 2. P0

### P0-A Host Policy 持久列漏了授权性预算与 capability 状态

- `backend/app/services/tool_runtime/sandbox_dispatch_context.py:80-95` 的 `OrchestrationState` 持有 child-run/list-skills 预算和已消耗计数。
- `backend/app/services/tool_runtime/capability_decision_state.py` 的 terminal/decision path/capability outcome/retry 字段会影响后续 native-path guard。
- `backend/app/services/tool_runtime/registry.py:236-259` 在每次 tool dispatch 时使用这些状态。
- 计划现有 `agent_host_runs` 列不能完整恢复它们，可导致每个 HTTP tool request 都从零预算开始，重复启动 child run 或重开 native effect。

必须穷举 durable host-policy state，并冻结“预算 reserve/commit 与 `domain_tool_invocations` 插入在同一 `agent_host_runs` 行锁与短事务中”。

### P0-B Node 容器环境与当前整进程 env allowlist 互斥

- `agent-runtime/src/config.ts:5-22,52-63` 遍历所有 environment keys，非白名单 key 会直接抛错。
- 标准 Node 容器会注入 `NODE_VERSION`、`YARN_VERSION`、`HOSTNAME` 等 key。
- 计划只处理了 loopback validator，未冻结容器 env 策略。

必须冻结精确 container-runtime key allowlist 或 distroless/env-cleaning 方案，并将“容器实际 env 集合可被安全分类”写入 6A Gate。

## 3. P1

1. `default_agent_turn_v1` qualification 未定义；现有 `authoring_model_governance.py` 固定 `general_authoring_v1` 和 authoring cases。必须冻结 suite/cases/写入路径/task-aware qualification。
2. `GET /api/v1/chat/models` 现实上无鉴权且返回裸数组（`chat.py:5201-5208`），计划同时要求顶层字段、鉴权和保留 array 语义，自相矛盾。必须冻结 response/typing/auth/兼容策略。
3. `agent_session_lifecycle_operations.request_id UNIQUE` 与一次批删创建多个 operation 冲突，而现有 `DELETE /sessions` 没有 request id 入口。
4. 生产默认开启的 `default_agent_kb_v2` 终局答案不走 `audit_kb_citations`，但计划 finalizer/parity 未定义该分支。
5. 产品投影漏了 `chat_messages.artifact_json`中的 Artifact/knowledge grounding，也没有冻结合成 `tool_name='default_agent'` 父行与逐条 Pi tool row 的关系。
6. Node 独立 PostgreSQL role 无 bootstrap/secret/restore owner；现有 backup 不含 role，restore 使用 `ON_ERROR_STOP=1`，新 GRANT 可以中断全库恢复。

## 4. P2

1. Node runtime image 必须携带运行期读取的 contracts 目录，新 schema 需登记 Node/Python 两份清单和 golden corpus。
2. deletion tombstone 30 天 purge 无 owner/周期。
3. `FEATURE_DEFAULT_AGENT_CHAT/PREFLIGHT` 与 Pi selector/已有 Pi session 关系未冻结。
4. async jobs 与现有 worker 并发池争用，ToolSpec timeout 与 ARQ `job_timeout=1800` 未冻结。
5. `chat_messages` 的 live-only columns 除 `artifact_json` 外还有 attachments/references，迁移不得丢失。
6. async Tool 等待期间的 Node Run state 和 status polling owner 未冻结。
7. `network_mode: service:backend` service 不得声明冲突的 ports/networks/hostname/links。

## 5. Round 1 闭环结论

- CLOSED: loopback/shared-netns 主方向、async Tool 协议形态、allowlist 范围、requested/default Skill 与文件/KB scope、max_effect、migration owner、live Chat columns、legacy client idempotency、no-active-drive cancel、reconciler owner、metrics、repo-root build context、env names、6A crash-test 路径。
- PARTIAL: Host Policy Session、lifecycle bulk-delete、progress parent row、model qualification、entry/message projection、finalizer。

## 6. 就绪度

- Phase 6A: NOT READY — P0-A、P0-B、P1-6。
- Phase 6B: NOT READY — P0-A、P1-1、P1-4。
- Phase 6C: NOT READY — P1-2、P1-3、P1-5。

## 7. 建议的最小修订顺序

1. 穷举 durable host-policy state 并冻结预算/invocation 原子性。
2. 冻结容器 env 方案与 Gate。
3. 冻结 Node PostgreSQL role bootstrap/secret/restore。
4. 冻结 Default Agent qualification 与 Chat models 新契约。
5. 补 KB v2 finalizer/parity。
6. 补 artifact/grounding/父 tool-call 投影。
7. 修正批删 request id 与 DDL。
8. 收口 P2，再由 fresh Claude 做 closure-only Round 3。

VERDICT: CHANGES_REQUIRED
