# Pi Agent Runtime V1 — Phase 3 Validation

> 日期：2026-08-15
>
> 当前结论：**PHASE 3 CLOSURE REMEDIATION COMPLETE — SECOND FRESH-CONTEXT CODEX CLOSURE PENDING**
>
> 停止边界：未开始 Phase 4；未 push、PR、merge、release、deploy、切换产品入口或删除旧 runtime。

## 1. 交付结果

Phase 3 已完成 Python Model Gateway、exact Authoring route binding、CapabilityGrant、Python-owned Session/Run 归属、Node service-authenticated `prepare -> activate -> start`、Pi custom provider、PostgreSQL Run/Event projection 与 rebuild。

关键安全语义：

- Python 独占写入 `agent_session_bindings`、`agent_run_bindings`、`agent_model_route_bindings`、`capability_grants`；Node 只写 Pi canonical stores 与产品投影。
- Grant 原始 token 只存在于传输和进程内存；不会写入 Pi entries/registers/usage 或 Python grant 行。
- Model Gateway 在 provider dispatch 前再次核验 full technical route fingerprint；mock、fallback、未 qualification、真实 route drift 全部 fail closed/deferred。
- `audit_call_id` 写入 Pi `AssistantMessage.responseId`；usage 不注入应用 Receipt。
- prepare 零模型 effect；start 才 drive Phase 2 Harness。没有 Phase 4 CompletionReceipt 时，natural Pi stop 固定产品 `failed`，绝不伪造 `succeeded`。
- bounded re-prepare 总预算三次；timeout/5xx/unreachable 保留 provisioning，只有预算耗尽后的新双 reachable 404 才失败。
- child resume Grant 使用 UUIDv5、同 lineage、scope/expiry 不扩大，撤销祖先链 fail closed；并发旋转返回同一 child/token。
- FastAPI 启动时立即创建生产 reconciler owner，随后按冻结 interval 周期运行；shutdown 明确取消并等待该 task，不再依赖测试注入调用。
- 未被 Node 接受的 prepare 仅在 provisioning 期间保存独立 AES-GCM 加密 recovery envelope；它与 binding hash/key fingerprint 对账，激活或失败后立即删除，raw prompt 不进入 binding，raw Grant token 从不进入 envelope。
- Python 以跨进程 PostgreSQL advisory transaction claim + insert-or-load 关闭 Session/Run 首写竞争；Node 以 Session/Run single-flight 与 prepare lane pre-await claim 关闭同进程竞争。真实双线程/双 Promise 测试均证明一个 binding、grant、operation、attempt、start 和稳定响应。

## 2. 分支与基线

- yxdp2 分支：`codex/pi-agent-runtime-v1-phase3`
- yxdp2 基线：`55245c8662dc690997d7d8906a22af5fd90d4569`
- Pi 分支：`codex/yxdp2-agent-runtime-v1-phase3`
- Pi HEAD：`c68b0a28b929fe73425f2aa771b72f8b0b27bb95`（Phase 3 无修改）
- Node：`22.19.0`；npm：`10.9.3`

## 3. 验证证据

| 验证项 | 结果 |
|---|---|
| exact Node offline `npm ci --ignore-scripts` | PASS；117 packages；0 vulnerabilities |
| exact Node 22.19.0 `agent-runtime npm run check` | 60/60 PASS，0 skip |
| 真实 PostgreSQL + Pi Harness + stub Python Gateway 纵向测试 | PASS：prepare 0 model call；start 1；audit ref 回写；token 零落库；无 CompletionReceipt 为 failed |
| Python contract/canonical/hash corpus | 26 schema、3 canonical、4 hash PASS |
| Phase 3 PG/migration/gateway/stream/readiness/reconciler | 28/28 PASS |
| Authoring/Registry/MiniMax 相关回归 | 205/205 PASS |
| Python changed-module compile | PASS |
| `git diff --check` | PASS |

全量后端快照运行了 8,635 项：94 failures、265 errors、58 skipped。失败集中在 worktree 不包含的 local-only task fixtures、外部服务/Docker、旧 API/schema golden 与既有环境基线；Phase 3 新测试均通过。其后发现并修复共享 Authoring gate 的旧 patch seam 兼容问题，重新运行相关 205 项全部通过。该全量快照不记为 PASS，也不作为掩盖 Phase 3 回归的依据。

首次全新上下文 Codex closure-only 复审给出 `CHANGES REQUIRED`，仅包含两项 P1：(1) reconciler 没有生产执行 owner 和 durable prepare body source；(2) Python/Node 并发 provisioning 不是原子幂等。上述两项已按本节证据关闭；第二次全新上下文 closure-only 复审尚未执行，不能提前记为通过。

## 4. Now / Later / Not started

- **Now — complete:** Model Gateway、Grant/binding、prepare/start、route freeze/rebind、audit/usage、projection/rebuild、生产 reconciler、加密 recovery envelope、并发原子幂等、readiness、精确回归。
- **Later:** 只有 closure-only 审查提出且确实阻断 Phase 3 Gate 的问题才在本阶段修复。
- **Not started:** Phase 4 Tool/Receipt/Completion probe；Phase 5 Authoring revision；public 产品入口；旧 runtime 删除；远端发布链。

当前判定：**READY FOR FRESH-CONTEXT CLOSURE-ONLY REVIEW。**
