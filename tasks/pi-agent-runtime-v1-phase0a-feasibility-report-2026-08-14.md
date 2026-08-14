# Pi Agent Runtime V1 — Phase 0A Harness feasibility report

> 日期：2026-08-14
> yxdp2 基线：`fc2b82170eddd6f251e92bef92c0401d557a2c59`
> Pi fork 基线：`a81ff19c53a1e2f566c7a239c37f3dcf6b59336e`
> 范围：可丢弃 spike；未接产品路径、未提交、未 push、未进入 Phase 1

## 1. 结论

**Phase 0A Spike Gate：PASS。** 目标 Harness 架构可行，不需要退回旧 record-journal driver，也不需要为 yxdp2 再造第二套 durable program counter。

但 Phase 0A 暴露了一处必须在 Phase 1 授权前修正的阶段边界：当前 `packages/coding-agent/src/server/create-harness.ts` 是 `AgentHarness` 的真实 value consumer。Slice 1/2 只有类型和 Session/Memory，不能在保持 root clean 的同时删除旧 scaffold。最短安全路径是把“最小 R1 shell（`create`、restore inventory、settings/lane mutation shell；public operations 仍按 R1 规范未开放）”从 Phase 2 前移到 Phase 1，然后 Phase 2 从 R2 开始。它不是兼容空壳，而是目标 R1 的真实首段。

## 2. Spike Gate 证据

| Gate | 结果 | 实证 |
|---|---|---|
| Target Storage transaction/restore | PASS | `Write/Transaction/Storage`、Memory all-or-none commit、共享 immutable id、register set/delete、单调 seq、stale fence；intent 后 restore 只做 5 个 register 点读和 2 个 bounded entry 读。 |
| PostgreSQL atomic fenced transaction | PASS | 隔离 schema 中 entry/register/usage 同一事务；异常注入和连接关闭后外部可见行均为 0；成功时 seq 为 entry=1/register=2/usage=3；lease fence 从 3 提升到 4 后旧 writer 被拒绝且无新增行。schema 已在测试结束时删除。 |
| 跨 terminal carrier 无第二 program counter | PASS | `op.meta.intent.resumeData` 保存 acceptance metadata，`op.state` 是唯一程序计数器，`fact.custom[yxdp.run/<run_id>]` 只保存 open-operation grant overlay；write-once binding/terminal custom entries在 op register 清理后仍存在。 |
| Manual `before_run` 单步接受 | PASS | parked 时 storage write count 不变；一次 `executeAction()` 执行 hook 并用一个事务接受 prompt/op.meta/op.state/lane/fact，下一 action 为 generation intent。 |
| Custom provider generation/deferred/cancel | PASS | 从空 `Models` 仅注册 `yxdp-python-gateway`；本地 Python stub 跑通 generation、deferred suspend、一次 `fetchDeferred` ready redeem、`cancelDeferred`；Pi `packages/ai` diff 为空。 |
| ModelReceipt carrier | PASS | `audit_call_id -> AssistantMessage.responseId -> settled response entry` 保持同一 `model-receipt:*`；response entry、usage、next state 同一 settlement transaction；usage row 无 `details`/application 字段。 |
| R4 不越界 | PASS | 只把现有低层 `prepareToolCall / executeToolCall / finalizeToolCall` 三阶段变成 public building blocks 并改内部调用；provider dispatch、tool events、sequential/parallel 和 terminate 语义不变。原 agent-loop 加 focused test 共 24 tests 通过，root `npm run check` 通过。 |
| Registered consumer clean path | PASS，需阶段边界修正 | TypeScript symbol resolution 得到 46 个真实 direct consumers，而不是文本初扫约 86 个；每个文件已有 disposition、替代测试、工期和行为约束。Phase 1 必须包含最小 R1 shell，详见 §7。 |

## 3. Shipped 0.84.1 与目标 Harness 的差异

| 规范面 | 0.84.1 shipped | 目标面 | 处置 |
|---|---|---|---|
| Part 1 Storage | `SessionStorage` 是 `appendEntry/appendRecord/moveLane/setFact` 等逐方法 mutation；无 transaction/fence/register。 | `Storage.commit(Transaction)` 一次提交 entry/register/usage；register 是唯一 mutable state；共享 immutable id namespace；fenced writer。 | 删除旧接口并按 Slice 1/2 重建。 |
| Record/history | `LaneRecord`、`getLog`、`findRecords`、`findOpenOperations` 是 durable orchestration journal。 | 不保留 record history；`op.meta` write-once、`op.state` total mutable state；hot path 不 fold history。 | 旧 reducer/record/JSONL/SQLite 不兼容，不能适配成空壳。 |
| Memory | `InMemorySessionStorage` 每次直接 `SessionState.applyMutation`，一次 public call 一个 mutation。 | 一个 transaction 先全量验证再发布；失败无可见 prefix；同一 seq 空间覆盖三种 write。 | 新实现，不修补旧 `SessionState`。 |
| JSONL | v4 record-journal codec/replay/storage 已存在。 | S1 是 transaction-line + register overwrite/delete replay；仅是非产品 future backend。 | Phase 1 删除旧实现和 build/export；以后获批 S1 再重建。 |
| SQLite | 表和查询围绕 records/lanes/facts/log/branch cache；不是目标 transaction/register schema。 | S2 为 entries/registers/usage-ledger、`BEGIN IMMEDIATE`、storageVersion、lease/fence。 | Phase 1 从 root build/workspace/release/lock 中移除旧 package；以后获批 S2 再重建。 |
| Part 2 Session | 旧 tree 同时包含 model/thinking/active-tools entries；custom data 是 `unknown`；无 custom facts。 | 配置和 orchestration 不进入 tree；custom values JSON-safe；Session/SessionTree/SessionRepo 分层；usage 只来自 ledger。 | 新 types/codec/projection。 |
| Part 3 OperationState | progress 由 started/attempt/tool/queue/finished records 和 reducer 推导。 | `op.state` 是 total tagged union 和唯一 program counter；terminal transaction 原子删除所有 op-owned registers。 | 删除 reducer/journal vocabulary。 |
| Part 4 effect sandwich | shipped `AgentHarness` 没有 operation driver；`prompt/resume/abort/manual drive/hooks/events` 都抛 `HarnessNotImplemented`。 | 每个 repeat-sensitive effect 都是 intent commit → external effect → settlement commit；manual gate 包围同一 Effects boundary。 | R1-R7 实现，不在旧 scaffold 上补洞。 |
| Restore | `create()` 只在发现任何 record 时抛 `HarnessNotImplemented("create.restore")`。 | lane 三 register + open op 两 register，再按直接引用 bounded hydration；不启动 effect。 | Spike 已证明最小路径。 |
| Public surface | 类型外形已部分占位；settings/tools 仅 process memory，hooks/events unavailable，绝大多数 lane methods unavailable。 | Part 5 完整 typed results/hooks/events/watch/manual drive，settings/lane config durable 且有 race semantics。 | Slice 1 types + R1-R7 behavior。 |
| Part 5 model provider | Pi 已公开 `createModels/createProvider/stream/fetchDeferred/cancelDeferred`；`AssistantMessage.responseId` 已公开。 | yxdp 固定 custom provider 只用 public API；receipt ref 走 response settlement。 | 无需改 Pi provider source。 |
| Part 8 build order | shipped 约 20k LOC 旧 Harness/测试/SQLite 路径仍在 build。 | Slice 1 删除旧路径，helpers 按登记迁移；Slice 2 后 R1-R7 顺序实现。 | 采用 §7 的 clean patch 边界。 |
| Part 9 invariants | 旧 conformance 验证 record backend，不验证目标 transaction、register ownership、effect sandwich、manual races。 | Tier A/B/C + backend conformance + drive equivalence + signal/ledger/transaction invariants。 | 旧 tests 仅保留不变 helper 行为；其余随 owning slice 替换。 |

## 4. 旧路径与 consumer inventory

机器可读的逐文件清单见 `tasks/pi-agent-runtime-v1-phase0a-consumer-map-2026-08-14.json`：

- 92 个 old-path files，共 20,025 行：
  - `packages/agent/src/harness/**`：41 files / 10,035 lines；
  - `packages/agent/test/harness/**`：20 files / 5,672 lines；
  - `packages/session-backends/sqlite-node/src/**`：19 files / 2,511 lines；
  - `packages/session-backends/sqlite-node/test/**`：12 files / 1,807 lines。
- 46 个 symbol-resolved direct TypeScript consumers：
  - `agent`：24；
  - `coding-agent`：2；
  - root `scripts`：1；
  - old `sqlite-node`：19。

“约 86 个”是文本初扫造成的过计数：例如 coding-agent 的大量测试导入自己的 `test/suite/harness.ts`，evals 导入自己的 evaluation Harness；它们并不解析到 `packages/agent/src/harness/**`。本次 generator 用 TypeScript checker 追踪 alias declaration origin，且可重复生成。

非 TypeScript build artifacts 的冻结处置：

- root `package.json` 的 `build/build:offline` 删除旧 sqlite-node step；
- `scripts/local-release.mjs` 删除旧 sqlite-node release target；
- root `package-lock.json` 重新生成，移除 workspace/link/package entries；
- `packages/agent/package.json` 的 `./session/testing` export 改到新 conformance；
- old harness vitest config/build references 随 old tests 移除；
- coding-agent shrinkwrap/install-lock 当前不含 sqlite-node，保持 generator check；
- built-in tools/env 原样迁移并保留 public export 和既有行为 tests；compaction/system-prompt helper 作为非 durable compatibility helper 迁出 Harness，直到目标 owning slice 替换；
- CLI 的现有 low-level `Agent` runtime 不改；server Harness adapter 只按登记适配目标 R1 surface。

## 5. Slice / Runtime dependency map

| Target slice | yxdp 阶段 | 当前依赖 | 必须通过的 tests |
|---|---|---|---|
| Slice 1 Types | Phase 1 | 无 | target type compile、public export compile、46-consumer checker 清单无漏项。 |
| Slice 2 Session/Memory | Phase 1 | Slice 1 | transaction rollback/seq/duplicate/register/custom fact/ledger/fork/query/backend conformance。 |
| yxdp PostgreSQL Storage | Phase 1 | Slice 1/2 | 与 Memory 同一 conformance、fence takeover、无 partial visibility、query plans。 |
| 最小 R1 shell（边界修正） | Phase 1 | Slice 1/2 | create/restore 五 register、manual gate nesting/parked zero effect、settings/lane mutation、coding-agent server construction tests、root check。 |
| R2 no-tool run | Phase 2 | R1 | acceptance、generation sandwich、usage+response+state atomic、terminal cleanup、ModelReceipt carrier。 |
| R3 recovery/retry | Phase 2 | R2 | 每个 generation state reopen、unknown effect、captured retry、synthetic settlement、missing identities。 |
| R4 tools | Phase 2 | R3 | 现有 agent-loop compatibility + 三阶段、planned/pending/completed、safe replay、ordering、terminate。 |
| R5 inbox/config/writes | Phase 2 | R4 | pending.entry exclusivity、queue races、fact/custom carrier、config-step races。 |
| R6 abort/close/failure drain | Phase 2 | R5 | 每状态 abort、close races、drained cleanup、external finalization。 |
| R7 deferred redemption | Phase 2 | R6 | 一 resume 一 poll、handle lineage/mismatch、ready/error/abort/cancel、无 rebind 零 provider effect。 |
| S1 JSONL / S2 SQLite | Later，非 V1 产品依赖 | Slice 1/2 | 各自 target backend conformance；Phase 1 不留兼容 shell。 |

## 6. 原型和 R4 实际改动

yxdp 可丢弃 spike：

- target Storage/Memory：188 lines；
- manual R1/R2 no-tool carrier prototype：367 lines；
- TypeScript focused tests：164 lines；
- public Pi provider + Python gateway stub：292 lines；
- PostgreSQL schema + atomicity test：227 lines；
- consumer-map generator：253 lines。

Pi R4 spike：

- `agent-loop.ts`：仅导出/改名现有三阶段，logical 12-line API/call-site change；Biome 后 diff 为 `+12/-19`；
- focused test：96 lines；
- `packages/ai/**`：0 changed files。

这些数字只证明接缝和边界，不代表完整 R1-R7 只需同等代码量。

## 7. Phase 1/2 patch 边界与工期重估

为了每个提交都保持 root clean，Phase 1 不应先删再补：

1. 先新增 target Slice 1 types、helper 新路径和 Storage contract，旧 exports 暂不切换；
2. 新增 Slice 2 Session/Memory 和最小 R1 shell，跑 target conformance 与 coding-agent server construction；
3. 一次性切换 public exports/46 consumers，删除旧 Harness/JSONL/SQLite paths，更新 root build/release/lock；
4. 新增 yxdp PostgreSQL Storage，并跑与 Memory 相同的 conformance；
5. Phase 1 closure-only review 后停止。

Phase 2 按 R2 → R3 → R4 → R5 → R6 → R7 串行，每个 slice 自己关闭状态/crash/race tests。

单工程师风险区间更新：

- Phase 1：**16–27 工作日**（原 12–25）；真实 direct consumers 少于初扫，但前移了最小 R1 shell，且 20k LOC old-path 切换必须保持 root clean；
- Phase 2：**16–30 工作日**（原 15–30）；R1 首段前移，R2-R7 仍是主要状态空间；
- Phase 1+2：**32–57 工作日**，不是交付承诺。

## 8. Open questions

1. PostgreSQL 最终 lease acquire/renew/takeover API 及 server process ownership 尚未实现；本 spike 只证明 fenced transaction 语义。
2. 最终 PostgreSQL 可选 unified items table 或本 spike 的 `item_ids` claim table；两者都能满足 entry/usage 共享 id namespace，Phase 1 应用 query-plan/conformance 决定。
3. R4 spike 导出的函数仍带旧 `AgentContext/AgentLoopConfig` 参数；完整 R4 必须按规范收敛到 `ToolCallbacks + telemetry + signal`，本次只证明三阶段能在不改行为的情况下抽出。
4. Phase 1 前移最小 R1 shell 是计划边界变化，需要用户明确确认后再改 canonical plan/进入实现。
5. 原 yxdp2 worktree 和 `origin/main` 在本次 spike 期间出现外部前进；Phase 1 开始前需只读重取 topology 并决定是否基于新 main 重建 worktree，不能在当前 dirty tree 上盲目 rebase。

## 9. 验证记录

- Pi root `npm run check`：PASS（1066 files checked；pinned deps、imports、shrinkwrap、install-lock、tsgo、browser smoke 全通过）。
- Pi focused `agent-loop-phases.test.ts + agent-loop.test.ts`：2 files / 24 tests PASS。
- yxdp agent-runtime `npm run check`：15 TypeScript tests + 1 public-provider MJS test PASS。
- Python contract verification：24 schema + 3 canonical + 4 hash cases PASS。
- PostgreSQL isolated-schema proof：fault/crash partial visibility = 0；success 1 entry + 1 register + 1 usage；stale fence rejected；schema cleaned。
- 原产品代码、数据库表、运行服务、Pi provider source：未修改。

**Phase 0A verdict：READY FOR PHASE 1 PLANNING AMENDMENT；未获用户确认前不得进入 Phase 1。**
