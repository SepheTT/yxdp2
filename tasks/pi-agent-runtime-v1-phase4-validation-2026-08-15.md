# Pi Agent Runtime V1 — Phase 4 Validation

> 日期：2026-08-15
>
> 当前结论：**PHASE 4 COMPLETE — FRESH-CONTEXT CLOSURE APPROVE**
>
> 停止边界：未开始 Phase 5；未 push、PR、merge、release、deploy、切换产品入口或删除旧 runtime。

## 1. 交付结果

Phase 4 已把一个真实但仅测试开放的 Python-owned
`effect_probe.increment` 接入 Pi Harness，闭合了 ToolInvocation、业务事务、
ToolReceipt、outbox、CompletionReceipt、产品终态与进程崩溃恢复链。

关键语义：

- Python Tool Gateway 在任何业务写前完成 test-only gate、Grant、scope、
  owner、deadline 与 invocation identity 校验。
- probe 业务事实、不可变 ToolReceipt 与 outbox 在一个 PostgreSQL 事务中
  原子提交；相同 invocation/hash 返回同一 Receipt，不同 hash 冲突关闭。
- 通用 CompletionReceipt 基础设施只注册 Phase 4 的
  `effect_probe_v1` verifier；没有 eligible committed ToolReceipt 与
  qualified CompletionReceipt 时，产品不能发布 succeeded。
- Node 只持久化安全 Receipt/business refs，不持久化 raw Grant token 或
  provider secret；稳定 invocation/result identity 支持恢复对账。
- Python reconciler 现在是已 started、非终态 Run 的生产恢复 owner：有效
  Grant 旋转 child 后恢复，已过期 Grant 只做 receipt-only reconciliation，
  revoked/inactive lineage 进入 `waiting_authorization`，健康 controller 不被
  抢占。
- Node 启动使用 PostgreSQL-only recovery readiness。新的 prepare、授权
  start/resume、模型和工具 effect 仍通过 full readiness 与逐调用 Grant
  校验，模型路由故障不会阻断已提交 Receipt 的只读恢复。
- 取消路径保留 committed-effect disclosure、Receipt refs 与 business refs；
  不会以 synthetic interrupted 覆盖 Python 已提交业务真相。

## 2. 分支与基线

- yxdp2 分支：`codex/pi-agent-runtime-v1-phase4`
- Phase 4 基线：`a6dc0e119c2d3ed28dd7046d684aefb9ffe2cf69`
- 实现提交：`ac7f95ff5fe12abecad654c2aed45c666f6a649d`
- 首轮 closure 修复：`06f25c696630dc69c3fad24d7a52bbb5c6984164`
- 启动 readiness 修复：`f988668ae84f29d66b823999f232132f195109b2`
- Pi fork HEAD：`c68b0a28b929fe73425f2aa771b72f8b0b27bb95`
- Phase 4 未修改 Pi fork；包版本仍为 `0.84.1-yxdp.4`
- Node：`22.19.0`；npm：`10.9.3`

## 3. 17 个冻结 crash prefix

Phase 3 的 1A-1D 复用其已通过的 provisioning/start recovery 证明；Phase 4
位置 2-12 在 Node 子进程中逐位置构造状态并使用真实 `SIGKILL`，位置 11
另用 `SIGSTOP` 构造 lease takeover 后再杀旧 owner。

| 位置 | 自动化证据 | 关键 oracle |
|---|---|---|
| 1A | Phase 3 `test_reconciler_uses_three_total_prepare_attempts_and_fresh_double_404` | acceptance 前无 durable Run；同 prepare 有界重投 |
| 1B | 同上 + Node prepare 并发幂等测试 | `before_run` 返回但未提交与 1A 使用相同外部 oracle；最终只有一个 operation/attempt |
| 1C | Phase 3 `test_production_reconciler_recovers_from_encrypted_prepare_envelope` | reconciler 用 durable envelope/carriers 补齐同一 Run，不创建第二身份 |
| 1D | 同上 + `test_concurrent_run_provisioning_creates_one_grant_operation_and_attempt` | active/prepared Run 只启动同一 operation/attempt 一次 |
| 2 | `position 2` | start durable、模型未发；恢复后一个 effect、qualified success |
| 3 | `position 3` | 模型请求已发但结果不可证明；稳定 failed、模型请求恰好 1、零工具/业务 effect |
| 4 | `position 4` | assistant/tool intent durable、未 dispatch；恢复后一个 effect |
| 5 | `position 5` | ToolInvocation 已发送、Python 事务未开始；稳定 invocation 对账 |
| 6 | `position 6` | Python 业务事务已提交、HTTP 未返回；不重复 effect |
| 7 | `position 7` | 子进程已解析并校验 Receipt、尚未 durable fact；lookup 对账 |
| 8 | `position 8` | ToolReceipt ref durable、Completion verify 未发；只补 Completion |
| 9A | `position 9A` | CompletionReceipt 已生成、Harness result 未结算；恢复同一 result |
| 9B | `position 9B` | Harness terminal 已提交、产品 terminal event 未提交；补写一次 finalization |
| 10A | `position 10A` | cancel durable、AbortSignal 未传播、无 Receipt；等价于同边界不中断 cancelled oracle |
| 10B | `position 10B` | cancel durable且业务/Receipt 已提交；不重跑工具，公开 committed-effect refs |
| 11 | `position 11` | lease takeover 后旧 owner 被 fence；只有新 owner 可提交 |
| 12 | `position 12` | Grant 真实过期、eligible Receipt 已提交；full `/ready` 故障下仍 receipt-only succeeded |

位置 3 是明确实施勘误：在 `retry.enabled=false` 且外部模型结果不可证明时，
强行恢复成成功需要非确定性重试或持久化完整模型输出，都会破坏冻结边界。
因此安全结果是一次模型请求后稳定失败，而不是伪造与不中断成功等价。

## 4. 验证证据

| 验证项 | 结果 |
|---|---|
| exact Node 22.19.0/npm 10.9.3 `npm run check` | 76/76 PASS，0 fail，0 skip |
| 其中 Phase 4 真实子进程 crash positions 2-12 | 13/13 PASS |
| Phase 3/4 API、readiness、reconciler、PG 与 migration focused tests | 34/34 PASS |
| Registry runtime 与永久禁用模型/endpoint 回归 | 72/72 PASS |
| Python contract/canonical/hash corpus | 26 schema、3 canonical、4 hash PASS |
| changed Python modules `py_compile` | PASS |
| `git diff --check` | PASS |

PostgreSQL migration 测试通过时出现一条既有 psycopg `ResourceWarning`，不影响
测试结果；未把此前使用错误环境变量、依赖本机 qualification 数据的宽泛
authoring 测试快照当作 Phase 4 验收证据。

## 5. Closure 过程

1. 首次全新上下文 Codex 复审：`CHANGES REQUIRED`。指出 started Run 缺少
   生产恢复 owner、receipt-only 恢复错误依赖 full readiness、位置
   7/10A/12 与 10A/10B oracle 证明不足。修复提交：`06f25c69`。
2. 第二次全新上下文 Codex closure-only：`CHANGES REQUIRED`。发现 Node
   `initialize()` 仍先调用会解析模型 route 的 `/recovery-ready`，使
   receipt-only 分支在模型故障时不可达。修复提交：`f988668a`。
3. 最终全新上下文 Codex closure-only：`APPROVE`，无 P0/P1。Reviewer
   自行运行 exact TypeScript no-emit、Node gateway 3/3、Python targeted
   13/13 和 PostgreSQL structure 负向检查；数据库写入型 suite 按只读约束
   未由 reviewer 运行，实施环境已完成上表 34/34 与 76/76。

## 6. Now / Later / Not started

- **Now — complete:** Phase 4 Tool/Receipt/Completion probe、原子业务事务、
  产品终态门、取消 disclosure、17-prefix 恢复矩阵、生产 recovery owner、
  effect-free startup/receipt recovery、完整回归与独立 closure。
- **Later:** Phase 4 无阻断性遗留；通用新工具或额外业务 verifier 必须由
  真实产品需求驱动，不能从 probe 自动泛化。
- **Not started:** Phase 5 Authoring governance parity、public adapter/cutover、
  旧 runtime 删除、push/PR/merge/release/deploy。

当前判定：**PHASE 4 APPROVE；在获得新授权前停止，不进入 Phase 5。**
