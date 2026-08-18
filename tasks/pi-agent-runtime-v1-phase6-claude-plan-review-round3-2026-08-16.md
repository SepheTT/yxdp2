# Claude Phase 6 Plan Closure Review — Round 3

**Reviewer:** Claude Code, Opus 5, xhigh, fresh read-only context

**Session:** `24de6b43-e7ba-409c-b006-1e947a105dc0`

**Reviewed base:** `a964c182a050c0dff80db67c32f6789db01f5597`

**Target:** `tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

**Reviewer result:** `VERDICT: CHANGES_REQUIRED`

## 1. 总体判断

Round 2 的两个 P0 已闭环，六个 P1 中四个已闭环，七个 P2 已闭环。剩两个 P1：现有 v1 wire contract 仍将模型身份写死为 authoring，且 final `artifact_json` 兼容 shape 漏了 `document_grounded_answer`。

## 2. 闭环表

| Round 2 项 | 状态 |
|---|---|
| P0-A durable Host Policy state + 原子预算 | CLOSED |
| P0-B 容器 env allowlist | CLOSED |
| P1-1 `default_agent_turn_v1` qualification | PARTIAL：Python policy 已闭，wire identity 未闭 |
| P1-2 `/chat/models` 契约 | CLOSED |
| P1-3 lifecycle/bulk delete | CLOSED |
| P1-4 `default_agent_kb_v2` 终局语义 | CLOSED |
| P1-5 产品投影 | PARTIAL：漏 `document_grounded_answer` |
| P1-6 Node 独立 PostgreSQL role | CLOSED |
| Round 2 P2 七项 | CLOSED |

## 3. 剩余 P1

### P1-A v1 contract 身份仍拒绝 Default Agent

- `contracts/agent-runtime/v1/model-gateway-request.schema.json` 将 `task_name` 和 `model.id` 固定为 `general_capability_authoring_v1`。
- `agent-runtime/src/providers/yxdp-python-gateway.ts` 的 model id 常量/校验仍是单一 authoring identity。
- `contracts/agent-runtime/v1/runtime-constants.json` 仍是单一 synthetic model id。
- `backend/app/services/agent_model_gateway_service.py` 仍用单一 `SYNTHETIC_MODEL` 查 route binding。
- `capability-grant.schema.json` 和 `agent_capability_grant_service.py` 仍只允许 authoring/effect-probe resource scope，未允许 `chat_session`。

必须冻结现有 schema/constant/provider/gateway/grant 的 identity 变更集，并同步 golden/hash/two-sided negative tests。

### P1-B `artifact_projection_json` 漏 `document_grounded_answer`

- `backend/app/api/v1/chat.py:3784-3792` 将 `document_grounded_answer` 写入 Default Agent 终局行 `artifact_json`。
- 它由 child run durable result 的 `grounded_fact_sets` 经 Python projection 构造，前端用 `document-grounded-answer` data part 展示。
- 计划只允许 Artifact metadata + `knowledge_grounding`，会静默丢失该能力。

必须将 finalizer 兼容 shape 扩成 Artifact metadata / `knowledge_grounding` / `document_grounded_answer` 三成员，并冻结后者从 child run durable result 的 Python 侧重建。

## 4. 非阻断注意项

1. `ToolRuntimeCounters` 非授权状态，建议明确是否持久。
2. `config.ts` 必须明确 DSN/DSN_FILE 二选一，并冻结 secret owner/mode。
3. 删除 §5.6 旧 `(chat_session_id,request_id,action)` 幂等描述。
4. 点名批删前端 caller/typing 同步迁移。
5. 冻结 Node event -> 现有 `runProgressByToolCall.events[]` 词表映射和合成父行 result 语义。
6. KB v2 无 candidate text 时 finalizer request 应明确空串/可选语义。
7. live `chat_messages` 列还有 `artifact_ids_json`。
8. restore role bootstrap 顺序应精确到 CREATE DATABASE 之后、dump replay 之前，并验证 database CONNECT。
9. model task 与 completion kind 是不同命名空间下的同名标识，不是三个字面互异 identity。

## 5. 就绪度

- Phase 6A: NOT READY，仅阻断于 P1-A contract batch。
- Phase 6B: NOT READY，阻断于 P1-A。
- Phase 6C: NOT READY，阻断于 P1-B。

## 6. 下一动作

只修 P1-A/P1-B 两处承重契约，顺手消除相关实施歧义，再由 fresh Claude 做 Round 4 closure-only review。

VERDICT: CHANGES_REQUIRED
