# Pi Agent Runtime V1 开发计划

> 状态：原计划 Claude 闭环通过（第十三轮 APPROVE）；Phase 0、0A、1、2 均已在隔离分支完成本地实现、验证与提交。Phase 2 最终全新 Codex closure-only 复审 `APPROVE`。Phase 3、4 均已完成并获得最终 closure-only `APPROVE`。Phase 5 已在隔离分支完成本地实现、验证及内部契约修订，最终全新上下文 Codex closure-only 复审 `APPROVE`；尚未提交。
> 日期：2026-08-14
> 目标仓库：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
> yxdp2 取证基线：初稿为 `main@b6e03c1423e90217a20fba04db145cdcd10e67cc`；Phase 0 基于 `4eef8b963dc15a53b8d59b024b1b0b7cf326d793`，本地提交为 `fc2b82170eddd6f251e92bef92c0401d557a2c59`。Phase 0A 期间 `main == origin/main` 前进到 `324e5f1d634d42e04f62ec69ff2e75bc03eeee71`；Phase 1/2 均按 §4.1 重新冻结并在 clean base 上建立隔离分支。Phase 2 closure 时原始仓库仍满足 `HEAD == main == origin/main == 324e5f1d634d42e04f62ec69ff2e75bc03eeee71`、左右差异 `0 0`。
> Pi 审计基线：`earendil-works/pi@9d2ec7ffabe927bfad2214c1cee25b6632a78dcf`，`@earendil-works/pi-agent-core@0.84.1`
> Phase 0-5 已按各阶段授权完成相应本地实现与 Gate；Phase 5 仍保持 hidden experimental，不删除旧代码、不切换产品入口、不推送远端。

## 0. 决策摘要

本计划选择受控 Pi fork 作为唯一 Agent 控制平面的引擎基础，在 yxdp2 内新增独立 Node Agent Runtime；Node 负责 Agent Session、Run、Attempt、Event、Agent loop、队列、取消、恢复和上下文生命周期，Python 继续负责模型出口、用户/部门/数据权限、工具与业务事务、临床 LangGraph、证据约束、Sandbox、Artifact、Authoring 和完成验证。

这不是把 Pi 作为第二套 Agent 接到现有循环旁边，也不是把医疗业务重写为 TypeScript。迁移完成后，普通 Chat、Default Agent、General Task、Deep Agent、Tool Runtime、Authoring 和 Artifact 编排都使用同一个 Agent 控制平面；确定性 Clinical LangGraph 作为 Python Domain Job/Tool 被调用。

第一阶段只验证一条真实、可崩溃恢复的 Authoring 纵切。验证未通过前不迁移 Default Agent，不碰临床生产路径，不删除旧循环。

### 0.1 术语冻结

为避免 Pi 与 yxdp2 的 `run_id` 混用，本文固定：

- **Session**：用户拥有的长期 Agent 会话，对应 Pi Session。
- **Operation**：Pi durable record 中一次 `prompt/resume/compaction/navigation` 操作；Pi record 的 `runId` 在代码中改称/映射为 `operation_id`，不得直接写入产品 `run_id` 字段。
- **Run**：yxdp2 面向产品的一次用户目标执行，稳定 id 由 Python `agent_run_bindings.run_id` 绑定，并由 Node `agent_operation_index` 投影；长期可包含多个 Operation，但本 V1 Authoring 纵切固定一 Run 一 Operation，禁止隐式追加第二 Operation。
- **Attempt**：Run 内一次可恢复 drive。Node 进程崩溃、lease takeover 与 crash resume 必须复用 `op.meta.intent.resumeData` / `fact.custom yxdp.run/*` 中同一个 open `attempt_id`；只有已认证的显式 retry 才关闭旧 Attempt 并产生新 Attempt，且不产生新 Run。V1 没有任何“恢复时隐式新建 Attempt”的路径。
- **Provider Attempt**：Python 对模型 provider 的一次 HTTP 尝试，由 ModelReceipt.retry_index 与现有 Registry audit 表达，不等同于 Agent Attempt。
- **Invocation**：一次确定性工具意图，以稳定 `invocation_id` 标识。
- **Receipt**：Python 对模型调用、工具事实或完成资格签发的不可变事实。

任何数据库、事件、日志和 DTO 必须使用上述命名；不得用 Pi `runId` 同时表示产品 Run。

## 1. 唯一目标、完成条件与非目标

### 1.1 唯一目标

证明并交付一条可执行的 Pi/yxdp2 Agent Runtime 纵切：Agent 能通过 Python Model Gateway 推理，调用一个只读 Authoring 工具和一个具有真实 PostgreSQL 副作用的 Authoring revision 工具；Node 在 Python 已提交业务事务但尚未收到响应时崩溃，重启后能通过不可变 Receipt 恢复且不重复写入，并且只有有效 CompletionReceipt 才能把 Run 标记为成功。

### 1.2 V1 完成条件

以下条件必须全部满足，缺一项即 V1 未完成：

1. yxdp2 使用受控 Pi fork 的低层 Agent 与 Session/Harness 设计，不使用浮动依赖。
2. Node Agent Runtime 使用 PostgreSQL `Storage/SessionRepo`；JSONL、SQLite、Pi Server 和 Pi Protocol 不作为产品运行真相。
3. Harness feasibility spike 先证明 `packages/agent/docs/harness.md` 的目标存储/driver 可在约定 fork 边界内实现；通过后完整交付该规范的 Slice 1、Slice 2 与 Runtime R1-R7（类型、Session/Memory、no-tool run、generation recovery、tools、queues/config/writes、abort/close/failure drain、deferred redemption），并由 yxdp PostgreSQL backend 通过同一 conformance。产品 V1 只暴露 single-main-lane 子集，但不以旧 scaffold/record journal 自创另一套 driver。
4. 所有模型请求只通过 Python Model Gateway；Node 不持有 provider API key，不直接调用任何模型端点。
5. MiniMax-M2.7 和所有 MiniMax provider endpoint 的现有三层禁令不能被 Node 绕过。
6. Python Tool Gateway 对 CapabilityGrant、工具白名单、用户/部门/资源范围、参数 schema、幂等键、超时、取消和 replay policy 进行确定性验证。
7. Authoring revision 与 ToolReceipt、Domain Outbox 在一个 PostgreSQL 事务中提交。
8. 故意在“Python 已提交、Node 未持久化工具结果”时终止 Node；恢复后同一个 `invocation_id` 不产生第二个 revision。
9. Writer lease 被新进程接管后，旧 owner 的任何写入都因 fence 不匹配而失败。
10. 断开前端 SSE 不取消业务 Run；重新连接后能通过 snapshot + durable event cursor 恢复一致视图。
11. 没有符合目标类型要求的 CompletionReceipt，Run 不得进入 `succeeded`。
12. 所有故障注入、权限、模型禁令、事件回放和现有相关回归测试通过，并输出机器可读验证包。
13. Session 与用户/部门/Authoring draft 的长期归属由 Python-owned binding 表持久化；任何 public read/resume/cancel 都不依赖短期 Grant 判断归属。
14. Grant 已过期时，恢复进程仍能通过 service auth + binding/invocation ownership 对账既有 Receipt，但不得发起新的模型调用或业务副作用。

### 1.3 V1 非目标

- 不迁移普通 Chat、Default Agent、Clinical LangGraph、Artifact 或全部 General Task。
- 不实现多 Agent、子 Agent、定时任务或远程 worker。
- 产品 V1 不暴露多 lane、树导航、分支摘要、Skill/template 或自动 compaction；fork 为遵守上游 Slice 2/R1-R7 可以实现其中的底层 type/Session 能力，但这些不进入 yxdp public API 或本纵切验收。
- 不采用 Pi CLI、TUI、内置 bash/edit/write/read 工具。
- 不让 Pi 直接决定医疗结论、权限、Evidence、Artifact 合法性或业务完成状态。
- 不迁移历史 Chat/General Run/Authoring 草稿数据；系统尚未正式部署，V1 不建立历史兼容层。
- 不双写旧 Agent 真相与新 Agent 真相。
- 不在 V1 做性能优化、分区、TTL、跨区域容灾或 Kubernetes 部署。

## 2. 当前证据与待验证前提

### 2.1 Pi 当前证据

从 `earendil-works/pi@9d2ec7f` 取证：

- 当前出货的低层 `packages/agent/src/agent.ts` 与 `agent-loop.ts` 已支持工具调用、顺序/并行工具执行、AbortSignal、steering/follow-up、`prepareNextTurn`、`shouldStopAfterTurn` 和自定义 `streamFn`；但目标 `harness.md` 不暴露 `streamFn`，其 generation/deferred 一律经 `Models`/Provider，因此 V1 使用 §8.3 的 yxdp custom provider。
- 当前出货 `packages/agent/src/harness/session/types.ts` 暂时公开 record-journal `SessionStorage`、`SessionRepo`、Session/Entry/Record/Lane/Fact 接口；`packages/session-backends/sqlite-node` 实现的是这套过渡接口的事务、lease/fence 与 conformance。
- `packages/agent/src/harness/agent-harness.ts` 是 compile-complete scaffold：除 getter/setter、`getLeafId` 和 `close` 外，运行行为仍返回 `HarnessNotImplemented`。
- 同一 commit 的 `packages/agent/docs/harness.md` 标题即 **AgentHarness implementation specification**，并明确规定最终目标面只有三种 durable form：immutable entries、mutable typed registers、append-only usage ledger；所有写通过一个 atomic `Storage.commit(Transaction)`，`op.state` total register 是 program counter，恢复做 bounded point lookup、不折叠 journal。其 Part 8 Slice 1 要删除当前 `packages/agent/src/harness/**` 及旧测试，Slice 2 重建 Session/Memory/conformance，Runtime R1-R12 逐步实现。旧 scaffold/record reducer 是证据，不是实现权威。
- `packages/protocol/README.md` 明确协议为 experimental 且无兼容保证。
- `packages/coding-agent/docs/security.md` 明确 Pi 无内置 sandbox，工具与 extension 继承进程权限。

结论与明确选择：本仓库尚未正式部署，按“更好能力优先”选择 `harness.md` 的上游目标面，而不保留已计划删除的 record-journal API。低层 Agent loop 行为可复用，但 R4 允许按规范抽取其工具三阶段；PostgreSQL 实现目标 `Storage/SessionRepo` 合约。Phase 0A 已用可运行 spike 关闭最大可行性风险并通过独立复审；Pi hook 仍不能成为权限或业务安全边界。用户确认本 Plan 即确认该目标面与更新后的阶段边界/工期，不需要再为旧接口单独保兼容。

### 2.1.1 MiniMax 强制冲突报告

Pi 0.84.1 的 `packages/ai` 依赖链包含：

- `providers/minimax.ts` 与 `providers/minimax-cn.ts` 的 MiniMax provider endpoint；
- `providers/all.ts` 的 provider 注册；
- `env-api-keys.ts` 的 `MINIMAX_API_KEY` / `MINIMAX_CN_API_KEY` 映射。

即使 yxdp2 不选择 MiniMax，这些被禁 provider endpoint 和凭据入口仍会进入默认 Pi AI 源码/制品；这与本仓库“MiniMax provider endpoints 永久禁用，不能静默保留”的规则冲突。V1 不能只依赖 Python 末端拒绝，必须在受控 fork 和 Node 启动/构建三层消除，详见 §4.2.1。允许的替代只有 Python Registry 中已经被项目允许并完成治理的非 MiniMax route；不做静默模型替换。

### 2.2 yxdp2 当前证据

当前存在多个 Agent/LLM 控制循环：

- 普通 Chat：`backend/app/api/v1/chat.py`
- Default/general 执行：`backend/app/services/general_task_service.py::_execute_default`
- Deep Agent：`backend/app/services/general_agent_runtime_service.py::run_deep_agent`
- Tool Runtime：`backend/app/services/deep_agent_tool_runtime_service.py::run_tool_runtime_agent`
- Authoring：`backend/app/services/general_authoring_agent_service.py::AuthoringToolLoop`

当前可复用的确定性能力：

- 模型注册、路由和 attempt audit：`backend/app/llm/registry_runtime.py`
- 流式文本与 tool-call：`backend/app/llm/chat_stream.py`
- 禁用模型单一来源：`backend/app/core/forbidden_models.py`
- Authoring host validator、CAS、Apply 语义：`backend/app/services/general_authoring_session_service.py`
- Tool Runtime 的证据、写前校验、Artifact 和完成路径：`backend/app/services/deep_agent_tool_runtime_service.py`
- Clinical LangGraph：`backend/app/graph/`

当前 Authoring 草稿由 `backend/app/services/general_authoring_draft_store.py` 存在 Redis 中，是带 TTL 的可变状态。它不能和 PostgreSQL ToolReceipt/Outbox 形成原子事务，不能直接作为纵切的最终副作用实现。

当前最高优先级文档把 LangGraph 描述为 Runtime Execution Layer。用户已经批准新的目标边界：Pi/Node 是通用 Agent control plane，Clinical LangGraph 是确定性领域 Job。Phase 0 只能追加“目标架构（设计中、未实现）”章节，不得把未验证目标改写成当前事实；只有 Phase 5 通过且用户批准产品迁移后，才可更新现行架构描述：

- `00_READ_FIRST_FOR_CODER_CLAUDE.md`
- `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`

在用户确认 Plan 前只记录冲突，不修改文档。

### 2.3 开工前必须重新确认的前提

1. Pi fork 远端命名空间和包发布位置由用户控制；未授权前只允许本地 fork。
2. 生产部署仍是单机构私有部署；V1 不设计多租户 SaaS 隔离。
3. V1 使用 PostgreSQL 16、锁定 Node.js 22.19.0、现有 Python/FastAPI 服务。
4. Authoring V1 可以引入 PostgreSQL immutable revisions，并最终替代 Redis 草稿真相。
5. V1 纵切使用脱敏测试数据，不处理真实 PHI。
6. Phase 5 修改 Authoring runtime 前，必须完整读取 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 并记录适用性。由于 V1 会改变 Skill/Workflow Authoring 的模型工具与接线，本计划判定该协议适用；其实时平台能力查询和用户确认门不得跳过。

任何一项不成立都必须回到 Plan 修订，不能在代码中临时绕过。

## 3. 目标架构与信任边界

```text
Browser / Frontend
        |
        | existing authenticated public API
        v
FastAPI Public Edge
  - user/session authentication
  - creates short-lived CapabilityGrant
  - proxies durable Agent events
        |
        | internal service auth + grant reference
        v
yxdp2 Node Agent Runtime (controlled Pi fork)
  - Session / Entry / typed Register / Usage ledger / Lane
  - Run / Attempt / Event projection
  - Agent loop / queues / abort / resume
  - PostgreSQL writer lease
        |
        | versioned internal JSON/SSE contracts
        v
Python Internal Gateways
  - Model Gateway and per-attempt audit
  - Tool / Domain Gateway
  - Completion Verifier
  - Authoring Revision Service
  - Clinical LangGraph / Sandbox / Artifact / Evidence (later)
        |
        v
PostgreSQL / Qdrant / Redis / Object Storage / External Systems
```

### 3.1 Node/Pi 可以决定

- 下一轮是否调用模型。
- 调用哪些已授予的工具。
- 工具读取是否并行、写工具是否顺序执行。
- steering/follow-up 队列何时注入。
- retry、context projection、cancel、resume 和 run lifecycle。
- Agent operational events 如何投影给 UI。

### 3.2 Node/Pi 不可以决定

- 用户、部门、病例、知识库、文件或 Method 的实际权限。
- 模型 provider、凭据、禁用模型绕过或 attempt audit 是否写入。
- 工具副作用是否实际发生。
- Evidence 是否足以支持 finding。
- Artifact 是否有效、是否可见、是否已持久化。
- Authoring candidate 是否通过 host validator、是否 Apply。
- 业务任务是否完成。

这些事实只能来自 Python 签发或持久化的 Receipt。

### 3.3 Public/Private 边界

- 浏览器只访问 FastAPI；V1 Node 服务只监听 loopback/internal interface。
- FastAPI 与 Node 使用独立 service token；启动时 token 缺失或长度不合格必须 fail closed。
- 业务授权不依赖 service token，而依赖 Python 拥有的 CapabilityGrant。
- Node、日志和 Agent transcript 不保存 provider API key、CapabilityGrant raw token 或内部 service token。

## 4. 源码、fork 与依赖策略

### 4.1 开发隔离

Phase 0 已在隔离 worktree 的 `codex/pi-agent-runtime-v1@fc2b8217` 完成；Phase 0A 继续在该 worktree 形成未提交的可丢弃 spike 与审查证据。其间产品 `main == origin/main` 已前进到 `324e5f1d`，隔离分支相对当前 `origin/main` 为 `1 1`。该 worktree 不能在带 Phase 0A 未提交资产时盲目 rebase/merge，也不能把 `fc2b8217` 继续当成 Phase 1 的产品基线。

用户确认 Phase 1 开工后，必须先执行并保存以下只读证据，再建立 Phase 1 clean worktree：

1. 重新读取原产品 worktree、Phase 0/0A worktree 和 Pi fork 的 `git status --short --branch`、`git worktree list`、`main`、`origin/main`、HEAD 和当前活动 feature branches；保存三者拓扑与 dirty 文件清单。
2. 证明选定产品起点 `main == origin/main` 且左右计数 `0 0`；若不相等或有尚未合并但必须包含的并发功能，停止并先确定纳入顺序。
3. 重新读取 `database_pg.py` 的 `llm_call_audit` declarations/constraints/`_migrations`、`llm_registry_service.py` 的 resolver/qualification/audit retention 区，以及相关 tests；按当时源码更新精确插入点，不能照抄本 Plan 的历史行号。
4. 所有 tracked/untracked 改动均视为用户资产。Phase 0A spike、R4 spike、报告、consumer map、Claude reviews 和本次计划修订先留在各自原 worktree；未经单独本地提交授权，不提交、删除、搬移或清理。原 yxdp worktree 的 `agent-runtime/package.json` spike test-script 行与 `src/spike/**`、`spike/**` 一起留存，不进入 Phase 1。
5. Phase 1 开工授权必须同时、明确包含两项：**Phase 1 生产文件修改**与**两个隔离分支上的本地 commit/history replay**。任一项未授权都在创建新 worktree 前停止；该授权仍不包含 push/PR/merge/release/deploy。
6. 产品侧：记录最终 base commit 和 `main...origin/main` 左右计数 `0 0`；从该 commit 创建新的 Phase 1 worktree/branch。在获上述本地提交授权后，先在旧 yxdp 隔离分支只提交 Phase 0A 报告、consumer map、Claude reviews 与本 Plan（不 stage 可丢弃 spike），再把 `fc2b8217` 和该聚焦证据/计划 commit 按顺序 cherry-pick 到新 branch；冲突时停止并按新 main 源码重做，不能带冲突继续。
7. Pi fork 侧：以已提交且 root-clean 的 `a81ff19c53a1e2f566c7a239c37f3dcf6b59336e` 为唯一 Phase 1 base，从它创建新的 worktree/branch。当前 Pi worktree 中未提交的 Phase 0A R4 `agent-loop.ts`/test spike 留在原 worktree，不 stash、不清理、不复制到 Phase 1；R4 到 Phase 2 再按规范和 spike 证据重新实现。
8. 两侧 replay/分支建立后，先证明新 product branch 含 Phase 0 contracts/third-party 制品而不含 Phase 0A spike，新 Pi branch 相对 `a81ff19c5` 为 clean 且不含 R4 diff；再重跑 Phase 0 contracts、制品 hash/SBOM/offline gates、Pi root check 和两侧 `git diff --check`。任何基线漂移或冲突都停止并重新评审。

Phase 1 隔离位置（不得复用当前带 Phase 0A 未提交证据的 worktree）：

- yxdp 路径：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase1`
- yxdp 分支：`codex/pi-agent-runtime-v1-phase1`
- Pi fork 路径：`/Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase1`
- Pi fork 分支：`codex/yxdp2-agent-runtime-v1-phase1`

不得从当前任务工作区直接施工，也不得顺手格式化或吸收并发任务改动。

### 4.2 Pi fork 规则

1. 从 `earendil-works/pi@9d2ec7f` 创建完整历史 fork，保留 `upstream` remote。
2. 创建基线 tag：`yxdp2-base-0.84.1-9d2ec7f`。
3. yxdp2 只依赖精确 fork tag/commit，不使用 `main`、`latest` 或 semver range。
4. fork 变更原则上限制在：
   - 按 `packages/agent/docs/harness.md` Part 8 Slice 1 删除并重建 `packages/agent/src/harness/**`、相应 tests/docs，以及 Slice 1 为恢复根 `npm run check` 必须修改/删除的旧 harness consumers；未登记文件不得顺带修改。Phase 0A 的 TypeScript symbol-resolution 清单已冻结为 **46 个 direct consumers**（agent 24、coding-agent 2、root scripts 1、old sqlite-node 19）；同一迁移的 broader old-path 影响面为 **92 files / 20,025 LOC**，两者有重叠而非相加。原“约 86 个”只是文本初扫过计数，不再作为 Gate
   - consumer 处置规则现在明确授权为：当前 `harness/tools/**` 的通用 bash/edit/read/write helpers 在删除前原样迁移到非 Harness 目录并保留现有 public exports/行为测试；迁移必须连同这些 helpers 现有的非 durable utility dependencies（`getOrThrow`/`FileError`、`truncateHead`、`executeShellWithCapture`）一起原样搬迁或重定向，不能删掉依赖再以新行为重写工具。coding-agent/CLI/server/evals/examples 只允许按登记表做 import/type adapter 以保持现有行为；旧 record-journal JSONL/SQLite backend source/tests/package build entries 可按登记表明确移除，待 S1/S2 重新实现，不能留下声称兼容目标 Storage 的空壳。任何 package 的 retain/relocate/adapt/remove 结论、测试替代和估算必须在 Phase 0A Gate 逐项冻结
   - Phase 1 完整关闭 Runtime R1 shell；Phase 2 按 R2→R7 串行实现其余 Harness Runtime。R1 自身允许尚无 owning slice 的 public operations 明确返回 not implemented，但 lane/settings mutation、total-state validation、CAS tokens、snapshot、Effects、manual scheduler/gate、hooks/events、五 register + bounded hydration restore、identity resolution 和 fault/close plumbing 必须全部按 R1 focused tests 实现。R4 允许对 `packages/agent/src/agent-loop.ts` 做保持现有行为与测试的三阶段抽取，不能改变 provider/tool 对外语义
   - 产品不交付 JSONL/SQLite；旧 JSONL/SQLite harness implementations 仅按 Slice 1 consumer map 移除过渡引用，不用空壳伪装可用。Phase 0A 已证明 clean path 不要求交付上游 S1/S2；若 Phase 1 当前源码反证这一点或出现未登记 consumer，停止并回到用户确认，不静默扩张
   - 为满足永久禁令而删除 MiniMax direct provider 与项目明确禁用 model IDs 的最小安全 patch，明确包括：
     - `packages/ai/scripts/generate-models.ts` 的 direct provider 生成与全 catalog forbidden-model filter、`src/providers/all.ts`、`src/env-api-keys.ts`、`src/providers/minimax*.ts`、`src/types.ts` 的 provider literals、`src/models.generated.ts`、`src/providers/data/**`、相关 generated wrappers，以及 §4.2.2 登记的测试 fixture
     - 删除上述 provider literals 后的必需编译跟随项：`packages/coding-agent/src/core/model-resolver.ts` 的 direct default entries、`packages/coding-agent/src/cli/args.ts` 的 `MINIMAX_*` 凭据说明、`packages/coding-agent/test/model-resolver.test.ts` 的 direct provider assertions、`pi-test.sh` 与 `pi-test.ps1` 的对应 env 清理项
     - 随交付包进入 tarball 或与删除后的 active provider surface 直接矛盾的文档：`packages/ai/README.md` 删除 direct MiniMax provider/credential 行；`packages/coding-agent/docs/providers.md` 与 `packages/coding-agent/README.md` 删除已不存在 provider/credential 的 active-use 行。只删对应 provider、endpoint、env-key、禁用 model 条目，不改 changelog 或其他 provider 文档。
     - fork 根 `.gitignore` 解除对 `packages/ai/src/providers/data/**` 的忽略，以便把 patched hydrate 生成物提交进可离线重建的同一 commit；仅该目录例外，不放宽其他 generated/secret 文件
5. PostgreSQL backend、yxdp contracts、Python gateway 不进入 Pi fork；PostgreSQL backend 在 yxdp `agent-runtime` 中实现 `harness.md` 的公开 `Storage/SessionRepo` contract，不反向污染通用 fork。
6. Phase 0A consumer map 中已登记的 built-in tool 原样迁移与 coding-agent/CLI/server import/type adapter，是 Slice 1 恢复编译和保持原行为的授权范围；MiniMax 跟随项仍按上一条执行。任何未登记 consumer、改变 CLI/built-in tool/server 运行语义而非保持行为的改造、Pi fork 内新增/修改其他 `packages/ai` provider、TUI 或 protocol，必须停止并重新评审。§8.3 位于 yxdp `agent-runtime` 的自定义 gateway provider 只是公开 `createProvider/Models` API 的产品适配器，不修改 Pi fork provider 源码，不触发本停止条件。
7. `agent-loop.ts` 只允许 `harness.md` R4 明确要求的三阶段抽取，并必须保持现有 loop compatibility tests；若需要越过 R4 改 provider 调度/终止/消息语义，停止并重新评审。
8. 每次上游同步先比较新的 upstream 是否已落地 `harness.md` slices，再生成 diff 清单和 MiniMax 处置清单；优先消除本地已被 upstream 同等实现覆盖的 patch，然后运行根 `npm run check`、登记后的 Pi 原测试、新 Storage/Runtime tests、PostgreSQL conformance、yxdp crash suite；不自动合并。

### 4.2.1 MiniMax 三层硬门禁

受控 fork 与 yxdp Node Runtime 必须同时满足：

1. **源码/注册/生成层**：从 fork runtime build 中移除 `minimax`、`minimax-cn` direct provider 注册、base URL、模型目录入口和 `MINIMAX_*` API key 映射；修改 `generate-models.ts`，既不再生成 direct MiniMax variants/IDs，也对所有聚合 provider catalog 过滤 `backend/app/core/forbidden_models.py` 明确禁用的 model IDs；相应测试证明 hydrate 后 `providers/all` 和任何生成 catalog 都不返回这些 provider/禁用 model。
2. **启动层**：若 Node 环境存在 `MINIMAX_API_KEY`、`MINIMAX_CN_API_KEY`，或任何配置/合成 model identity 包含 `minimax`，启动 fail closed 并报告冲突，不选择替代模型。
3. **制品层**：先对每个实际交付的 fork package 执行 `npm pack --dry-run --json` 并保存文件清单，再创建 tarball、解包并扫描**全部文件**（含 README/docs），同时扫描 agent-runtime dist/lockfile。case-insensitive 禁止 `api.minimax.io`、`api.minimaxi.com`、`MINIMAX_API_KEY`、`MINIMAX_CN_API_KEY` 和 `forbidden_models.py` 定义的 M2.7 markers；不得只扫 dist。清单与结果进入验证包。
4. **运行层**：Node 创建空的 `Models` collection，只注册 §8.3 位于 yxdp `agent-runtime` 的固定 `yxdp-python-gateway` custom provider 与 synthetic model；不得载入 fork 的 built-in provider catalog。
5. **Python 层**：现有 `forbidden_models.py` 三层禁令继续执行，形成独立第二道防线。

如果移除 MiniMax 会破坏 Pi Agent core 的可构建性或要求扩张到无关 provider，触发停止并重新评审，不能把 endpoint 静默留在交付物。

### 4.2.2 Pi 原测试基线与 MiniMax fixture 处置

当前上游以下 12 个测试文件含 MiniMax provider/model fixture：

```text
packages/ai/test/abort.test.ts
packages/ai/test/cache-retention.test.ts
packages/ai/test/context-overflow.test.ts
packages/ai/test/cross-provider-handoff.test.ts
packages/ai/test/empty.test.ts
packages/ai/test/qwen-token-plan-models.test.ts
packages/ai/test/stream.test.ts
packages/ai/test/together-models.test.ts
packages/ai/test/tokens.test.ts
packages/ai/test/tool-call-without-result.test.ts
packages/ai/test/total-tokens.test.ts
packages/ai/test/unicode-surrogate.test.ts
```

处置规则冻结如下：

- provider-specific cases（abort/context-overflow/empty/stream/tokens/tool-call-without-result/total-tokens/unicode-surrogate）移除已不存在的 direct MiniMax case 时，必须逐项记录同一 invariant 由哪个允许 provider case 覆盖；缺少等价覆盖就改用允许的 Anthropic-compatible fixture，不能只删 case。
- cross-provider-handoff 用允许 provider 替换 direct MiniMax entries，保持原覆盖维度与 provider 数量语义。
- cache-retention/together-models/qwen-token-plan-models 用相同 catalog 内的非禁用 model fixture 替换，保持原断言目的，不把测试改成无意义常量。
- 禁止用 `skip`、quarantine、删除整个测试文件或关闭 TypeScript 检查制造通过。
- 生成一份逐文件 old fixture -> replacement/coverage 映射进入验证包；根 `npm run check`（包含 `tsgo --noEmit`）和登记测试必须零错误。

coding-agent 跟随处置也必须登记：

- `model-resolver.ts` 删除 `minimax`/`minimax-cn` 默认项后，`Record<KnownProvider, string>` 仍须通过类型检查；`model-resolver.test.ts` 删除的 direct assertions 由“默认映射 keys 与当前 KnownProvider 完全一致”的测试覆盖，不能只删断言。
- `cli/args.ts` 与 `pi-test.sh`/`pi-test.ps1` 只删除已不存在 direct provider 的环境变量说明/清理，不改变 CLI 其他行为。
- `model-registry.test.ts` 中通过非 MiniMax endpoint 测试 generic registry 的 `minimax-m2.5` fixture 不属于当前明确禁用的 M2.7 IDs；保留与否由 `forbidden_models.py` 单一来源决定，不得在 fork 自行扩大或缩小禁令。
- `packages/ai/src/utils/overflow.ts` 的 provider 错误识别，以及 `bedrock-converse-stream.ts` 的说明性文字，不是 provider 注册、endpoint、key mapping 或禁用 model ID，不触发源码删除；扫描器按精确 endpoint/env/forbidden-model marker 判定，不按普通单词 `MiniMax` 误报。
- README/docs 处置进入同一逐文件映射，记录删除行和原因。CHANGELOG 属不可改写的上游历史记录；它不进入本项目三个交付 tarball 时不修改，若未来 package files/交付集合改变而把它纳入制品，则在构建 Gate 重新评审，而不是跳过扫描。

### 4.3 包发布与可复现构建

- fork 包使用独立预发布版本，例如 `0.84.1-yxdp.1`；`pi-agent-core`、`pi-ai`、`pi-telemetry` 等内部依赖全部改为同一 fork 的精确版本，不保留 `^0.84.1`。
- V1 实际交付 fork package 集合冻结为 `@earendil-works/pi-agent-core`、`@earendil-works/pi-ai`、`@earendil-works/pi-telemetry` 三个包；`coding-agent/protocol/client/server/tui` 不进入 agent-runtime dependency、lockfile 或交付 tarball。它们仍参加根 build/check 以保护上游同步兼容性，但“构建通过”不能把它们偷带进产品。
- 由 fork commit 构建 tarball/package，并记录 SHA-256、源码 commit、SBOM 和 license；patched hydrate 产生的 `packages/ai/src/providers/data/**`/generated catalog 必须提交进同一 fork commit，离线重建不得依赖再次联网。
- `agent-runtime/package-lock.json` 锁定精确制品。
- Phase 0 收尾已获用户授权并冻结离线策略：保留 `@earendil-works/*` 包名与精确 `0.84.1-yxdp.N` 版本，不公开发布，也不为三个私有包新增常驻 registry；三个 fork tarball 进入 `third_party/pi/<version>/`，由 manifest 记录 fork commit、SHA-256/SHA-512，`agent-runtime` 只允许指向该目录的 repository-relative `file:` lock entry。此前对 delivery `file:` 的笼统禁令由本条取代；绝对路径、目录外路径、未登记 tarball 和版本范围仍禁止。
- Phase 1 fork 版本冻结为 **`0.84.1-yxdp.2`**。为满足 monorepo lockstep，以下 **8 个非 private workspace manifests** 的 package version 全部同步到 `.2`：`packages/{agent,ai,client,coding-agent,protocol,server,telemetry,tui}/package.json`；所有仍保留的 workspace 内部 dependency/devDependency pins 同步精确指向 `.2`，明确跟随文件为上述 manifests 加 `packages/evals/package.json`。旧 `packages/session-backends/sqlite-node/package.json` 在版本步骤前已按 consumer map 删除，不参与 bump；`packages/coding-agent/install-lock/package.json`、coding-agent shrinkwrap/install-lock 和 root `package-lock.json` 作为生成物重建。该 follow-set 仅是版本/内部 pin/lock 跟随，不授权改变 client/server/protocol/tui/evals 行为。
- **实际打包和 yxdp 交付仍只有 3 个包**：`pi-agent-core`、`pi-ai`、`pi-telemetry`。即使 `pi-ai`/`pi-telemetry` 业务源码未改也重打同一个 `.2` 交付集合，避免混装；其余 5 个非 private workspace package 只参加 lockstep/root build/check，不 pack、不发布、不进入 yxdp dependency。旧 `third_party/pi/0.84.1-yxdp.1/` 作为 Phase 0 审计基线保留但不再是 active dependency。
- 从通过 root check 的 Phase 1 Pi fork **本地 commit** 依次执行三包 `npm pack --dry-run --json`、pack、解包全文件禁用 marker/license 扫描，写入新 `third_party/pi/0.84.1-yxdp.2/`；新 manifest 记录 exact fork commit、SHA-256/SHA-512、scope/version/public-publish=false。同步更新 `contracts/agent-runtime/v1/pi-package-dry-run-files.json`、`pi-packages.cdx.json`、`offline-dependencies.json`，以及 `agent-runtime/package.json`/`package-lock.json` 的三个 repository-relative `.2` file pins；Phase 1 PostgreSQL backend 和 conformance 只能从该 `.2` 制品导入目标类型/共享套件。
- Phase 1 打包即使不触及 provider source，也必须执行 §4.2.1 制品层全文件扫描、断网 `npm ci --ignore-scripts --offline`、Node build/check 和 lock/manifest/hash 一致性校验；不能沿用“仅 provider surface 变化才打包/扫描”的条件。
- Phase 1 明确不修改 provider/generator/generated catalog，因此不重新联网 hydrate；直接复用 `a81ff19c5` 已提交的 patched hydrate inputs/generated data，但重新执行 active registry/generator/generated-data scan 与最终 tarball/dist/lock 全文件扫描。若 Phase 1 被迫触及 provider/generator，立即停止并按 §4.2.1 重新获批，不静默触发联网维护流程。
- 其余 npm transitive closure 由获准联网的 release builder 按同一 lockfile 生成 content-addressable npm cache；cache 不入 Git，交付前必须在干净断网环境执行 `npm ci --ignore-scripts --offline --cache <bundle>/npm-cache`，并保存 cache hashes、SBOM、audit 与安装证据。不同 lockfile 生成的 cache 不得复用。
- 未获得外部 Git/publish 授权前，只做本地 fork 和本地制品，不推送。
- 构建顺序冻结为：先应用 generator/provider/env/test/coding-agent/docs 跟随项的 MiniMax 删除补丁 -> 通过受控维护命令联网 hydrate 一次 -> 扫描 active provider registry/generator/generated data 与 coding-agent 默认映射/凭据说明 -> 将 hydrate inputs/checksums/generated data 连同版本变更后的 root lockfile、coding-agent shrinkwrap/install-lock 生成物提交进同一 fork commit -> 从该 commit 在断网条件执行完整根 `build:offline` 与 `npm run check` -> 对上述三个包执行 `npm pack --dry-run`、pack、解包全文件扫描 -> 扫描 agent-runtime dist/lockfile。若任一步重新联网或出现禁用 marker，构建立即失败。
- 交付 CI/脚本硬拒绝 `npm run build`、`generate-models` 或未封装的 hydrate；维护性上游同步只能通过“patched generator -> hydrate -> scan -> hash”命令。院内/离线 install/build 不得访问外网。
- SBOM 必须显式列出 `pi-ai` 带入的 provider SDK；保留每个 SDK都要说明 Agent core 的运行必要性。无法证明必要的 provider SDK 进入后续裁剪评审，但不在 V1 内擅自删除。
- `agent-runtime/.nvmrc` 与 `package.json.engines` 固定 Node `22.19.0`；本地其他 Node 版本不作为验证依据。

## 5. 契约设计

### 5.1 契约来源

在 yxdp2 根目录新增语言无关 JSON Schema：

```text
contracts/agent-runtime/v1/
├── capability-grant.schema.json
├── model-stream.schema.json
├── model-receipt.schema.json
├── tool-invocation.schema.json
├── tool-receipt.schema.json
├── completion-request.schema.json
├── completion-receipt.schema.json
├── run-binding-entry.schema.json
├── run-terminal-entry.schema.json
├── agent-event.schema.json
└── runtime-constants.json
```

- Node 使用 Ajv 验证。
- Python 新增并锁定 `jsonschema` 与一个 RFC 8785/JCS 实现，Node 锁定 Ajv 与一个 RFC 8785/JCS 实现；Pydantic/TypeScript 仅作为端点类型 adapter，不能产生另一份 schema 或 canonicalization 真相。Python 离线 wheels 与 Node lockfile 必须进入交付依赖包；禁止用两端默认 JSON serializer 冒充 JCS。
- 不能让 TypeScript interface 或 Pydantic model 单独成为另一份真相。
- 每个 schema 必须有 `schema_version: "agent-runtime.v1"`、`additionalProperties: false`、golden valid/invalid corpus。
- 除 §5.2 Grant HMAC 已单独冻结外，所有 `args_hash/request_hash/prepare_request_hash` 统一为 `lowercase_hex(SHA-256(UTF-8 RFC 8785 JCS(preimage)))`；`contracts/agent-runtime/v1/hash-preimages.json` 是前像投影的唯一真相：Tool `args_hash` 只取 schema-validated `args`；Completion `request_hash` 取完整 `CompletionRequestV1` 但只排除自身 `request_hash`；prepare hash 取 §8.1 五字段完整 body；ModelReceipt 的 request hash 取 manifest 冻结的十字段 schema-bounded Model Gateway request，排除 service auth、Grant token、signal/callback/header 等 transport/runtime 数据。Node/Python 使用锁定实现并对同一跨语言业务 golden corpus 逐字节一致，不能各自用默认 JSON 序列化或自行增减字段；Phase 3 provider dispatch 前必须先交付与 manifest 完全同一顶层 hash surface 的 endpoint schema。
- `runtime-constants.json` 固定 `AGENT_RUNTIME_RESUME_NAMESPACE="2f2e0b30-0c42-5d70-9a6d-5ccba747a0d5"`。它是公开的 UUIDv5 namespace 常量，不是环境变量或 secret；Node/Python 必须从同一文件生成/校验代码，并在 golden corpus 中证明同一 `(run_id, attempt_id, parent_grant_id)` 产生逐字节相同的 `resume_request_id`。
- 协议不做 V0 兼容；V1 内新增可选字段，破坏性变更升版本。

### 5.2 CapabilityGrantV1

Python/FastAPI 是 Grant 唯一签发和撤销者。为避免 Node 持有可伪造授权的签名密钥，V1 使用数据库支持的 opaque grant：

```text
grant_id
grant_token              # 只在 FastAPI -> Node -> Python 请求中传递，不落 Agent DB/日志
parent_grant_id          # crash-resume child 指向原 Grant；首个 Grant 为空
resume_request_id        # child 唯一；Node 在请求前持久化，重复请求幂等
token_nonce              # 随机 nonce，可落 Python DB；不是 token
scope_hash               # 签发时按下述 canonical 规则一次计算，之后不可变
derivation_key_fingerprint # SHA-256(key) 前 16 hex，仅检测 key 漂移，不是 key
subject_user_id
department_id
allowed_tools[]
resource_scope           # discriminated union；见下文；additionalProperties=false
max_effect               # read | draft_write | artifact_write | external_write
issued_at
expires_at
revoked_at
superseded_at
```

数据库保存 `token_nonce + scope_hash + grant_token_hash`，不保存 raw token。canonical 规则冻结为：

```text
scope_payload = {
  "subject_user_id": <string>,
  "department_id": <string>,
  "allowed_tools": sorted(unique(<strings>)),
  "resource_scope": {"resource_kind": <"authoring_draft" | "effect_probe">, "resource_ids": sorted(unique(<strings>))},
  "max_effect": <frozen enum string>
}
scope_bytes = UTF-8 json.dumps(scope_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
scope_hash = lowercase_hex(SHA-256(scope_bytes))
expires_at_canonical = UTC ISO-8601 with exactly 6 fractional digits and Z, e.g. 2026-08-14T01:02:03.123456Z
token_message = UTF-8 json.dumps({"expires_at": expires_at_canonical, "grant_id": grant_id, "scope_hash": scope_hash, "token_nonce": token_nonce}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
grant_token = base64url_no_padding(HMAC-SHA256(derivation_key, token_message))
grant_token_hash = lowercase_hex(SHA-256(UTF-8 grant_token))
```

`resource_scope` 只有两个 exact variant：产品路径 `{resource_kind:"authoring_draft", resource_ids:[draft_id...]}` 与 test-only `{resource_kind:"effect_probe", resource_ids:[probe_id...]}`。`effect_probe` variant、对应 binding profile、工具和 Completion kind 共用一个 test-only gate；非测试配置必须在任何数据库写入前拒绝。两种 variant 均执行相同的 sorted/unique/canonical/hash、scope 收窄和逐资源 ACL 校验，不能把 probe id 塞进 `authoring_draft` 伪造资源。

签发事务一次计算并持久化 scope hash 与 derivation-key fingerprint；后续不从 JSONB 顺序重新推断它。Python 使用仅 Python 可读的 `AGENT_RUNTIME_GRANT_DERIVATION_KEY` 重算 opaque token。任何重算路径先比较当前 key fingerprint，再 constant-time 比较 `SHA-256(recomputed_token)` 与持久化 `grant_token_hash`；任一不一致 fail closed 为 `agent_grant_rederivation_mismatch`，不返回 token、不创建新 child，并增加安全 metric。V1 不支持 derivation key 在线轮换；部署/恢复必须保留同一 key，轮换协议属于 Later。Python Tool/Model Gateway 仍校验 token hash、expiry、revocation、用户/部门、工具和资源范围；Node 没有 derivation key，只能转发，不能签发或扩权。

Grant 只授权**新的 effect**（模型请求、工具读取、业务写入），不承担 Session 长期归属，也不授权恢复进程凭空扩大能力。Grant 过期后：

- Node 可凭 service auth 查询已经 dispatch 的 invocation Receipt；Python 必须通过 `invocation_id -> run_id -> session_id -> agent_session_bindings` 校验归属。
- Node 可凭 service auth 请求 CompletionVerifier 只核验已有 Receipt/business refs；不得借此创建新副作用。
- Node 不得发起新模型调用或新工具 invocation；需要继续执行时进入 `waiting_authorization`，由已认证用户请求签发同等或更窄的新 Grant 后 resume。
- V1 Authoring crash case 只有在 restored `op.state`/ToolBatch 证明 `authoring.draft.revise` 是该 Pi tool batch 的唯一调用、其 host-issued ToolReceipt 成功且 `termination_eligible=true`、批内无 pending sibling 时才不再调用模型；恢复进程对账该完整 batch并请求 CompletionVerifier，只有 qualified CompletionReceipt 存在后才把 Pi tool result 结算为 `terminate=true`。因此 Grant 过期仍可完成唯一目标，但任何多工具批次都不能进入这条受限路径。

恢复授权规则冻结如下：

- Node durable operation 只保存 `grant_id` 引用；`resume_request_id` 固定为 UUIDv5(§5.1 `AGENT_RUNTIME_RESUME_NAMESPACE`, `run_id + ":" + attempt_id + ":" + parent_grant_id`)。`attempt_id` 必须取 §7.3 yxdp run fact 中唯一 open Attempt，崩溃恢复不得新建；因此普通 controller 与 pre-start reconciler 可独立重算同一值，并在请求前更新同一 `fact.custom`，永不保存 raw token。进程重启且下一步需要新 effect 时，通过 service auth 调用 Python `POST /internal/agent-runtime/v1/runs/{run_id}/resume-authorization`。
- Python 只查询 active `agent_run_bindings -> agent_session_bindings` 与原 `capability_grants`。仅当原 Grant **此刻仍未过期、未撤销、未 supersede** 且 subject/department/resource/runtime profile 与 binding 完全一致时，才在一个事务中把原 Grant 标记 superseded，并签发 child Grant；child 的 `expires_at <= parent.expires_at`，`allowed_tools/resource_scope/max_effect` 必须等于或窄于 parent，绝不延长期限或扩大能力。
- 响应返回 child `grant_id + grant_token`；token 只存在于本次 transport/内存，Node 随后以 `{attempt_id, grant_id, grant_token}` 调用 resume。child Grant 写完整审计行、`parent_grant_id` 和唯一 `resume_request_id`。若 Python 已提交 child 后响应丢失，同一 resume request 返回同一 child row，并用 derivation key 重算同一 token；不同 request id 不得绕过已 superseded parent 创建并行 child。
- 原 Grant 已过期/撤销、Session binding revoked、Run binding 非 active 或 scope 不匹配时，自动旋转拒绝；Run 进入 `waiting_authorization`，只能由已认证用户显式签发新 Grant。service auth 本身不能恢复或扩大已失效的用户授权。
- Receipt reconciliation 与 Completion verify 仍不需要 token；它们只能读取既有事实，不能借 resume-authorization 创建业务副作用。

### 5.2.1 AgentSessionBindingV1

Session 长期归属由 Python-owned `agent_session_bindings` 表表达，不依赖 Grant：

```text
session_id
request_id                 # UNIQUE，FastAPI create-session idempotency key
subject_user_id
department_id
resource_kind             # authoring_draft | effect_probe(test-only)
resource_id               # draft_id | probe_id；由 resource_kind 判别
runtime_profile           # authoring_revision_v1 | effect_probe_v1(test-only)
state                     # provisioning | active | failed | revoked
provisioning_owner_id
provisioning_lease_expires_at
absence_observed_at
created_at
activated_at
failed_at
revoked_at
```

创建协议：FastAPI 先生成 session_id 并以幂等 request id 写 `provisioning` binding、取得有期限的 provisioning lease，再调用 Node 幂等创建同一 session；请求存活期间按 §5.2.2 续租，Node 成功后以 CAS 把 binding 置 `active`。FastAPI 在中间崩溃时，reconciler 根据 service-authenticated Node session lookup 收敛。Public snapshot/events/cancel/resume 必须先用当前用户读取 active binding；Node 不写 binding。

`effect_probe/effect_probe_v1` 与对应 Grant/tool/completion kind 共用一个 test-only feature gate，非测试配置在 schema adapter 后、任何表写入前稳定拒绝；它不能伪装成不存在的 authoring draft。

### 5.2.2 AgentRunBindingV1

Run 对 Session 的安全归属不能从 Node-owned product projection 反推。Python-owned `agent_run_bindings` 固定为：

```text
run_id                  # PK，与 Node product Run 同一稳定 id
session_id              # FK -> agent_session_bindings.session_id
request_id              # UNIQUE，FastAPI idempotency key
prepare_request_hash    # canonical prepare body hash，不含 raw token
initial_grant_id        # FK -> capability_grants.grant_id；仅引用
operation_id            # Node prepare 后写入；Pi Harness durable operation id
attempt_id              # V1 crash resume 稳定；显式 retry 才变化
state                   # provisioning | active | failed
provisioning_owner_id
provisioning_lease_expires_at
absence_observed_at
prepare_attempt_count   # 首次 dispatch 计 1；同一 request/run/hash 的 bounded re-prepare 共用此预算
last_prepare_attempt_at
created_at
activated_at
start_owner_id
start_lease_expires_at
started_at
failed_at
```

创建协议冻结为 `prepare -> activate -> start`：FastAPI 先验证 active Session binding、签发首个 Grant，并以 canonical prepare body hash 幂等写 `provisioning` Run binding（只存 hash/initial_grant_id，不存 prompt/token）；再调用 §8.1 prepare endpoint。Node Harness 在 `create()` 时固定 `drive="manual"`；prompt 先 park 在 `before_run`，prepare 只释放这一个 hook action，使 acceptance transaction 提交 initial entries、`op.meta/op.state` 与 lane registers，然后停在 run 的首个 procedure transition。Node 再按 §7.3 durable 接受 write-once Run binding custom entry 与 open-operation Grant fact，全部完成才返回 `operation_id/attempt_id/pi_entry_ids/prepare_request_hash`；此时未执行 provider/tool action。Python 比较返回字段后置 `active`，记录 `operation_id/attempt_id`，最后用 transport-only token 调用 start。任何 Model/Tool/Completion Gateway 只接受 active Run binding；同一 `request_id` 不产生第二个 run。

Reconciler 只在 Python 服务启动时执行一次，并按 `AGENT_RUNTIME_RECONCILE_INTERVAL_MS` 周期扫描两类行：(a) `state=provisioning`、provisioning lease 已过期且 created_at 超过 `AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS`；(b) `state=active AND started_at IS NULL`、start lease 已过期且 activated_at 超过 `AGENT_RUNTIME_START_TIMEOUT_MS`。正常 FastAPI handler 在 internal create/prepare/start HTTP 调用存活期间以同一 owner id 每 `对应 timeout/3` 以内续租，HTTP 总 deadline 有界；handler 与 reconciler 的状态更新都使用 state+owner CAS。Node lookup 不可达、超时或返回 5xx 时保持原状态并重试，绝不能等价为“不存在”。

对 reachable 404 使用双次 absence 证明：第一次只以 CAS 写 `absence_observed_at=now`；只有 lease 仍过期、`absence_observed_at <= now - provisioning_timeout` 且第二次独立 reachable lookup 仍为 404，才证明当前不存在 durable Node Run。任一次 lookup 找到对象即清除 absence marker 并按下表激活/核对；这样正在提交或响应丢失的 Node transaction 不会被一次瞬时 404 误杀。

Run provisioning 的 1A/1B 在 acceptance 首次 commit 前没有任何 Node durable 差异，禁止按不可观测的“hook 是否曾在内存返回”分流。统一算法是：Python 首次向 reachable Node dispatch prepare 前以 CAS 把 `prepare_attempt_count` 从 0 置 1 并写 `last_prepare_attempt_at`；出现上述双 reachable 404 后，若计数小于固定配置 `AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS=3`，取得新 provisioning lease 的 owner 先以 CAS 递增计数、清空 absence marker，再用完全相同的 `run_id/session_id/prepare_request_id/hash/initial_grant_id` 重发幂等 prepare。重发仍只释放固定、无外部副作用的 `yxdp.run-binding.v1 before_run` action；不得生成新 Run/Grant。同一 request 最终只能有一个 durable Operation/Attempt/binding entry；acceptance 前进程内曾分配但从未持久化的 operation id 不具有身份语义，也不得写入 Python binding。只有三次 dispatch 预算均耗尽，并且最后一次 `last_prepare_attempt_at` 已超过 timeout、随后再次取得相隔一个 timeout 的双 reachable 404，才能 CAS 标记 failed。Node 不可达、timeout 或 5xx 仍保持原状态，不消耗“已证明 absence 后的最终失败”结论；若请求确已 dispatch，则其 attempt 计数不会因响应丢失回退。该算法的失败含义是“reachable Node 上对同一幂等 prepare 的有限预算已耗尽且仍无 durable acceptance”，不是推测 1A 或 1B。

Reconciler 判定表固定为（表中的“不存在”均指上述双次 reachable 404 已成立）：

| Python binding | Node lookup | 动作 |
|---|---|---|
| Session provisioning | session 存在同一 id | 激活 Session binding |
| Session provisioning | session 不存在 | CAS 标记 failed |
| Run provisioning | run 存在且 session_id/prepare_request_id/hash/initial_grant_id 均相同 | 以 CAS 回填 lookup 的 operation_id/attempt_id 并激活 Run binding；若 engine_state=prepared 且原 Grant 仍有效，按 §5.2 以稳定 resume_request_id 幂等旋转 child 后 start；若已失效则写 waiting_authorization，等待用户新 Grant |
| Run provisioning | run 不存在，prepare_attempt_count < 3 | 取得 lease，CAS 递增 attempt、清除 absence marker，使用同一 request/run/hash/grant 重发幂等 prepare；成功后按“run 存在”行激活 |
| Run provisioning | run 不存在，prepare_attempt_count = 3，且最后一次 dispatch 后新的双 reachable 404 已成立 | CAS 标记 failed；返回稳定 `agent_run_provisioning_failed` |
| Run provisioning | run 存在但 session_id/prepare_request_id/hash/initial_grant_id 任一不同 | 记录安全告警并保持 provisioning，不自动激活/失败/改写；阻断 readiness，人工处理 |
| Run active, started_at NULL | Node engine state=prepared，原 Grant 仍有效 | 取得 start lease；用 `fact.custom["yxdp.run/<run_id>"]` 中稳定 resume_request_id 幂等旋转 child，调用幂等 start；观察 engine state 离开 prepared 后写 started_at |
| Run active, started_at NULL | Node engine state=prepared，原 Grant 已失效 | Node product projection/fact 写 waiting_authorization；保持 active+started_at NULL，等待已认证用户新 Grant 后 start |
| Run active, started_at NULL | Node engine state=running/waiting/terminal | 回填 started_at，返回现状；不重复 drive |
| Run active, started_at NULL | run 不存在或 binding fields 不匹配 | 安全告警、readiness=false、保持 active；不得自动新建/失败/改写 |

Service-authenticated lookup DTO 冻结为：

```text
SessionLookupV1 = {
  session_id,
  state,
  created_at
}

RunLookupV1 = {
  run_id,
  session_id,
  engine_state,
  operation_id,
  attempt_id,
  prepare_request_id,
  prepare_request_hash,
  initial_grant_id,
  terminal_outcome,       # null while open；terminal 时由 write-once terminal entry 提供
  created_at
}
```

Run reconciler 只能使用 `RunLookupV1` 的上述字段逐项比较归属、operation/attempt、prepare request id/hash 与 Grant 引用，并继续 idempotent start/resume；Session reconciler 只能使用 `SessionLookupV1`。两个 lookup 都不得返回 transcript、message/prompt 正文、完整 tool args、provider 身份、route 技术配置或任何 credential。若同一 `request_id` 命中 `failed` binding，binding service 返回稳定 `agent_run_provisioning_failed`；Phase 5 public adapter 将它映射为 HTTP 409。若命中 active binding，则返回现有 run/operation/engine state，并在 `started_at NULL` 且 engine 未 terminal 时触发/等待同一个幂等 start，不创建第二 Run；terminal 时只回填 started_at/返回 terminal outcome，不 resume。只有 failed 可由客户端使用新的 `request_id + run_id` 重投。

Python 只通过 `agent_run_bindings` 校验 `run_id -> session_id/operation_id/attempt_id`，任何阶段都不得读取 Node-owned operation index/event projection 作为授权、归属或 Receipt 真相。

### 5.3 ToolInvocationV1

```text
schema_version
invocation_id            # UUIDv7；直接使用 Harness 为该调用预留的 resultEntryId，重放稳定
run_id
attempt_id
tool_batch_id            # 由 Node 从 durable Pi assistant message entry id 稳定派生
tool_batch_size          # 该 assistant message 中的完整 tool-call 数量
tool_batch_index         # assistant source order，0-based
tool_name
args
args_hash                # canonical JSON SHA-256
grant_id
grant_token              # transport only, redact
deadline_at
cancellation_id
replay_policy            # safe | never
```

同一 `invocation_id` 若 `tool_name`、`args_hash` 或 batch metadata 不同，Python 返回不可重试冲突，绝不能复用已有 Receipt。batch metadata 由 Node 从已持久化 Pi assistant entry 与 `ToolBatch/op.tool_args` 派生，模型参数不能设置；Python Gateway 仍把它作为 host metadata 交叉校验工具策略，而不是授权来源。

### 5.4 ToolReceiptV1

```text
schema_version
receipt_id
invocation_id
tool_name
args_hash
status                   # succeeded | failed | rejected | cancelled
replay_policy
effect_committed         # bool
termination_eligible    # bool；只是 host policy 候选，不等于 Pi result terminate
result                   # schema-bounded, no secret
error_code
error_message_safe
business_refs[]
evidence_refs[]
artifact_refs[]
created_at
```

Python 不签发 `unknown` Receipt：它要么确认事务提交并给出 succeeded，要么确认未提交并给出 failed/rejected/cancelled。`unknown` 是 Node 在 dispatch 后找不到 Receipt 时的 invocation view；若 `replay_policy=never`，Node 必须使 Run 进入 `suspended_manual`。

`termination_eligible` 是 Python host-issued policy 事实：只有 registry 标记为 completion-capable、`status=succeeded` 且 `effect_committed=true` 时才能为 true；其余 Receipt 必须为 false。它本身不能终止 Pi batch。Python Completion Verifier 随后只读核验该 Receipt 和业务 refs；Node 只有同时持有 `termination_eligible=true` 的 ToolReceipt 与同一 run/kind 的 qualified CompletionReceipt，才把 schema-bounded Pi tool result 写为 `terminate=true`，并在 result entry `details` 同时保存两类 ref。Node、模型和 ToolInvocation 请求均无权指定或覆盖这些值。

### 5.5 ModelReceiptV1

扩展现有 registry attempt audit，但不复制 provider secret：

```text
logical_call_id
audit_call_id
request_hash
provider_id
model_id
model_name
config_version
task_name
route_binding_id
route_binding_epoch
retry_index
status
usage
elapsed_ms
created_at
```

Node 只保存 Receipt ref 与允许展示的 usage，不保存 API base/key。唯一 yxdp custom provider 把 Python 返回的 `audit_call_id` 写入公开 `AssistantMessage.responseId`；在这个 synthetic provider 边界内它就是 ModelReceipt ref，随 assistant response entry 在 Harness generation settlement transaction 原子持久化。底层真实 provider 的 response id/route 细节仍只留在 Python audit，不能覆写该 ref。`agent_usage_ledger.details` 不承载 application ModelReceipt；它只保留 Harness 自身字段以及公开 `recordUsage` adjustment 语义。

### 5.6 CompletionReceiptV1

CompletionReceipt 由 Python Completion Verifier 生成：

```text
completion_receipt_id
verification_id          # Node 生成、同一验证意图重放稳定
request_hash             # canonical completion request SHA-256
run_id
completion_kind          # effect_probe_v1(test-only) | authoring_revision_v1
qualified
tool_receipt_refs[]
model_receipt_refs[]
business_refs[]
validation_refs[]
failure_codes[]
created_at
```

Node 的 assistant prose、Pi `stopReason=stop`、工具返回文本都不能替代此 Receipt。同一 `verification_id + request_hash` 重复调用返回同一行；同一 verification id 不同 hash 返回 `verification_conflict`。`qualified=false` 是不可变的本次验证证据，但不阻止修复后用新的 verification id 再验证。两个不同 verification intent 并发得到 qualified=true 时，部分唯一索引只允许一个提交；冲突方回读并返回既有合格 Receipt，不创建第二行、不把唯一键错误升级为 Run failure。

Phase 4 先交付通用 CompletionReceipt table/service/endpoint，并只注册 test-only `effect_probe_v1` verifier：它仅在同一 active run/binding 下完整 ToolBatch 只有一个 probe intent、对应外部 effect 已由 ToolReceipt `termination_eligible=true` 确认、业务 probe ref 唯一、无 sibling/pending external effect 时 qualified；当前预留 Pi result 尚未 settlement 不算新的外部 effect。verifier 不调用模型、不写业务表；qualified Receipt 返回后，Node 才把该 result entry 结算为 `terminate=true`。Phase 5 在同一 service 中追加 `authoring_revision_v1` verifier，不能复制表、端点、幂等或 succeeded 守卫。test-only kind 在非测试配置下拒绝，probe product surface 在 Phase 5 验收后删除但 fixture 可保留。

### 5.7 AgentEventV1

只持久化语义事件，不持久化每个 token delta：

- `run.accepted`
- `run.started`
- `model.started`
- `model.completed`
- `tool.started`
- `tool.completed`
- `run.waiting`
- `run.reconciling`
- `run.route_change_required`
- `run.suspended`
- `run.cancelled`
- `run.failed`
- `run.completed`
- `message.committed`

流式 token delta 是连接内 best effort；重连使用 `SessionSnapshot + durable event cursor`。这样避免为 token 流制造写放大，也避免把未完成草稿当成 durable message。

`run.route_change_required` payload 固定为非敏感确认描述：`run_id/session_id`、`provider_id`、`model_name`、`api_base_fingerprint`、`qualification_status`、`qualification_checked_at`、`expected_new_route_fingerprint`。不得包含 raw API base/key/cipher 或 technical-config fields；fingerprint 只作 TOCTOU 乐观锁，人类确认对象是前三个可读/非敏感身份与 qualification 状态。

`run.cancelled` payload 固定包含 `run_id/session_id/attempt_id`、`cancelled_with_committed_effect` 与 schema-bounded `committed_tool_receipt_refs/business_refs`。正常取消时 flag=false、refs 为空；§6.3 的取消后已提交路径必须 flag=true 且 refs 与 Python Receipt 完全一致。payload 只保存 ref，不复制工具正文、参数或 secret。

与既有事件表的关系冻结如下：

- `general_run_events`、`review_run_events` 继续服务旧 General/Clinical runtime，V1 不双写、不迁移。
- `agent_events` 独立服务新 Pi Runtime，但沿用现有 `run_id + seq + after_seq` 游标习惯；事件名和 payload 以本节 JSON Schema 为准。
- Phase 5 只用 Python/TypeScript 契约测试和一个 CLI validation client 验证 snapshot/reconnect，不交付前端 UI。
- 前端 AgentEvent reducer、Chat UI 接线和旧事件表删除明确属于 Phase 6/Later；在没有前端工作项时，不把“产品前端可用”列为 V1 完成证明。

## 6. 状态机与一致性

### 6.1 Run 状态

```text
prepared -> running | waiting_authorization | cancelled | failed
running -> waiting | waiting_authorization | waiting_route_rebind | reconciling | cancelling | suspended | suspended_manual | failed | succeeded
waiting -> running | waiting_authorization | waiting_route_rebind | reconciling | cancelling | suspended | suspended_manual | failed
waiting_authorization -> running(new valid Grant) | cancelled | failed
waiting_route_rebind -> running(authenticated rebind + qualified route + valid Grant) | cancelled | failed
cancelling -> cancelled | suspended_manual | failed
suspended -> running(valid in-memory or unexpired child resume Grant) | reconciling(receipt-only remainder) | waiting_authorization | cancelled | failed
reconciling -> succeeded | failed | suspended_manual | waiting_authorization
suspended_manual -> running(manual resolution only) | cancelled | failed
```

终态：`succeeded | failed | cancelled`。终态不可逆。

这里的 Run 状态只是从 Harness registers、write-once application entries 与 Python Receipts 得出的产品投影，不是第二个 Pi program counter。`prepared` 是 prompt acceptance 与 §7.3 两个 application carriers 均 durable 后的唯一初始投影：manual scheduler 已恰好执行 `before_run` hook action并让 acceptance commit 完成，但停在下一个 parked procedure action；因此没有 provider/tool effect。start 先由 Python 验证 active binding、`operation_id/attempt_id` 与 Grant，再由 Node 取得 start lease并启动该 operation 唯一的 controller drive task；task 通过 Harness manual gate 顺序释放后续 actions（生产路径等价于受 controller 监管的 `runToCompletion()`，故障测试可逐 action 注入），观察首个 procedure transition 后投影 `run.started`。重复 start 在 prepared 时只有一个 start lease owner 能创建 drive task；在 running/waiting/终态时只返回当前状态。

`succeeded` 的唯一入口是 `running|reconciling -> succeeded`。Python business/Completion 表与 Node Storage 分属两个 writer，禁止宣称跨进程同一事务：先让 Python 持久化 qualified CompletionReceipt，再由 Node 以 fence 保护、可幂等重放的 settlement commit 写 result entry 中的 ToolReceipt/CompletionReceipt refs 与下一 `op.state`；Harness 随后以自己的 terminal transaction 写 `lane.lastResult` 并删除 `op.*`。最后，Node 按 §7.3 追加 write-once run-terminal entry并更新 index/event；只有这第三个 durable application-finalization commit 后，产品投影/`run.completed` 才能是 `succeeded`，public caller 才收到 terminal acknowledgment。crash 在任一间隙都按既有 Receipt、register 或 `lane.lastResult` 前滚，不回滚或重复业务 effect。

进入 `reconciling` 的守卫直接读取 restored `op.state` 的完整 ToolBatch：全部 intent 数量等于持久化 `tool_batch_size`、没有 pending sibling；每个调用都有 host-issued settled ToolReceipt，且对于 terminating result 还必须有 `termination_eligible=true` 和 qualified CompletionReceipt；恢复后剩余 action 只能是查询既有 Receipt、调用不创建业务副作用的 Completion verify、结算预留 result entry。V1 真实写路径通过 §10.2 的独占 write batch 使该证明可达，不能用最后一个调用或模型文本代替 batch-AND。`reconciling` 只接受 service auth，不需要 Grant；一旦状态证明批次不完整、存在非 eligible sibling、需要模型调用、新 ToolInvocation 或任何新业务 effect，必须转 `waiting_authorization`。`waiting` 表示等待可自动满足的内部条件；`waiting_authorization` 表示原 Grant 已失效，必须由已认证用户重新授权；`waiting_route_rebind` 表示 exact route 的技术身份真实漂移，必须由已认证用户确认新 qualified route；`suspended` 表示进程/依赖恢复；`suspended_manual` 只用于副作用结果未知等必须人工判定的情况。

`waiting_authorization` 是 yxdp product/controller 状态，不扩张 Pi `OperationState`：manual controller 每次 `executeAction()` 前检查该 action 是否会启动模型/工具 effect；若进程内没有 raw token、fact expiry 已到/进入安全余量或 authorization_state 非 valid，就**不释放 parked action**，持久化 product projection/fact 为 waiting 并请求/等待 §5.2 授权。已认证用户签发新 Grant 后更新 fact、把 token 放入内存，再由同一 operation 继续释放该 action。Python Gateway 对检查后的撤销/竞态仍 fail closed、零 effect；不能通过修改 provider error 分类来假装 waiting。

### 6.2 Attempt 状态

```text
prepared -> model_streaming -> tools_pending -> tools_executing
tools_executing -> receipt_wait -> completed | failed | aborted | suspended
model_streaming -> completed | failed | aborted | suspended
```

Attempt 是一次可恢复 drive 的记录；provider retry 使用 Python ModelReceipt.retry_index，不把 provider retry 伪装成新的 Agent Run。

### 6.3 Tool 跨进程提交协议

1. Node 在自身 PostgreSQL `Storage.commit()` 中持久化完整 `ToolBatch/op.tool_args` 与 `effect_pending` total state，预留稳定 result entry id。
2. Node 发送 ToolInvocation；网络发送前后都允许崩溃。
3. Python 以 `invocation_id` 为唯一键获取/创建 invocation。
4. 已有相同 `args_hash` Receipt：直接返回；不同 hash：返回 conflict。
5. Python 校验 Grant、schema、ACL、deadline、cancel、replay policy。
6. Python 在一个事务中执行业务写入并写 ToolReceipt + Domain Outbox。
7. Python 返回 Receipt；响应发送前后都允许崩溃。
8. Node 对 completion-capable 工具先以 service auth 请求 CompletionVerifier；随后在一个 fenced settlement commit 中持久化 tool-result entry、ToolReceipt/CompletionReceipt refs 与下一 `op.state`。只有 Receipt eligible 且 Completion qualified 时该 result 的 `terminate=true`。
9. Node 无法确定结果时，使用 service auth 按 `invocation_id` 查询 Receipt；Python 验证 invocation/session binding 归属，不要求原 Grant 仍有效，也不允许借查询产生新 effect。

取消恢复不改写 Pi R6 语义：若 durable control 已是 cancelled，restored `effect_pending` 工具不得重执行；Harness 仍以预留 result entry id 写 synthetic `interrupted` 并走 aborted terminal transaction。该 synthetic result 只表达 Agent 执行控制被中断，不能断言 Python 业务 effect 未提交。engine terminal 后、public terminal acknowledgment 前，run-terminal finalizer 必须从 `lane.lastResult.leafId` 开始，对同一 producing assistant/tool-result group 做 batch-size-bounded parent/direct-entry lookup，取得每个 started call 的稳定 `invocation_id := resultEntryId`，以 service auth 查询既有 ToolReceipt；禁止全 branch scan。这只是 Receipt reconciliation，不是新 ToolInvocation/provider/decision hook/retry。若任一 Receipt 证明 `effect_committed=true`，finalizer 把其 `receipt_id/business_refs` 写入 §7.3 run-terminal entry，固定 `cancelled_with_committed_effect=true`，产品终态仍为不可逆 `cancelled`，但 snapshot/event/audit 必须显式展示已提交 effect，绝不能把 synthetic `interrupted` 当成唯一事实或升级为 succeeded。查询不可达时保持 terminal-finalization gap、返回 retriable 503 且不公开 terminal；`replay=never` 且无法证明已提交或未提交时保持 `suspended_manual`，不伪造 Receipt。

V1 不宣称分布式 exactly-once；它提供“Python 业务事务内 exactly-once effect + Node 至少一次取 Receipt + 幂等对账”。

### 6.4 Writer lease 与 fence

- 每个 session 同时只有一个 writer owner。
- acquire 在过期时原子更新 owner 并递增 fence。
- 每次 `Storage.commit()` 都在同一数据库事务内校验 `session_id + owner_id + fence + expires_at`。
- heartbeat 失败不立刻允许继续写；下一次写必须重新校验。
- 旧 owner 即使在网络暂停后恢复，也无法写入。
- `release` 是 best effort；正确性依赖 expiry + fence，不依赖正常退出。

### 6.5 取消

- Node 接受 cancel 后先持久化 `cancel_requested`，再触发 AbortSignal。
- 模型流取消由 Python Gateway 关闭 provider stream，并写 cancelled ModelReceipt/attempt audit。
- Tool Gateway 在业务提交前检查 cancellation；提交后取消不能回滚已提交事实，只能返回 committed Receipt。
- 若 cancel 已 durable 后 Node 崩溃，restore 遵守上游 cancelled control：不重跑 started 工具、写 synthetic `interrupted`；随后必须按 §6.3 在 terminal finalization 中查询并携带既有 committed Receipt。产品 `cancelled` 不等于“零业务 effect”。
- `replay=never` 工具在 dispatch 后无 Receipt 时把 Node invocation view 标记 `outcome_unknown` 并进入 `suspended_manual`。
- Grant 过期但无 unknown effect 时进入 `waiting_authorization`，不是 `suspended_manual`。

### 6.6 上下文超限

V1 不依赖 R9 overflow classifier：Pi compaction 固定 `enabled=false`、不暴露 `compact`，yxdp 产品 profile 同时固定 Harness retry `enabled=false`。Python exact Gateway 在 provider dispatch/stream 层识别明确的 context-window/input-too-long HTTP error、provider error code或 terminal finish reason，在 Registry/provider-attempt retry 决策前标记为 non-retryable，并统一返回 terminal assistant `stopReason=error` + `error_code=agent_context_overflow_v1`；custom provider 保留该 code，R3 直接走 failure drain，零 Python/Pi retry、零 compaction、零后续 provider call。真正的 output-token cap 才映射 `length`；只有模糊 `length` 而无 context-limit 证据时也按 genuine length 处理，不猜测 overflow。

因此达到明确 context limit 时不截断历史、不自动压缩、不丢弃 evidence，Run 以稳定错误码进入 `failed`。Phase 2 synthetic focused test 与 Phase 3 Python stub test都必须证明 `compaction.enabled=false + retry.enabled=false` 下该错误不进入 R8/R9 state；R8/R9/自动 compaction 仍属 Later，启用前需单独定义可恢复 compaction Receipt/record 语义。

## 7. PostgreSQL 数据设计

### 7.1 所有权

Node 迁移并写入 Harness three-store canonical/projection 表；Python 不写这些表，也不读取其 product projections 作为安全真相。Python 迁移并写入 `agent_session_bindings`、`agent_run_bindings`、`agent_model_route_bindings`、`capability_grants`、`domain_tool_*`、`completion_receipts`、`authoring_draft_*`；Node 不写这些表。前三张表虽以 `agent_` 开头，仍明确属于 Python 的授权/业务归属域，不属于 Pi Storage。

Python 新表沿用仓库当前 canonical 启动路径：在 `backend/app/core/database_pg.py` 增加 SQLAlchemy table declarations 与 idempotent init/upgrade DDL；V1 不新建第二套 Alembic 流程。Node migration 只操作 Node-owned 表，且 local/prod 启动顺序必须在 Python `init_db()` 成功并 health 后执行，避免同库并发 DDL。任一 migration 失败，Node readiness fail closed。

### 7.2 Node canonical tables

直接实现 `packages/agent/docs/harness.md` Part 1 的目标 `Storage`，不迁移当前待删除的 record-journal schema：

```text
agent_sessions
agent_entries
agent_registers
agent_usage_ledger
agent_session_stats
agent_writer_leases
agent_operation_index         # rebuildable run_id/operation_id lookup projection
agent_events                  # durable delivery projection, not safety truth
```

关键要求：

- `agent_entries` 与 `agent_usage_ledger` write-once，id 为 UUIDv7 且共享 session-wide id namespace；重复 id 是 corruption。
- `agent_registers(session_id, namespace, key)` 是唯一 mutable truth，value 通过 upstream `RegisterValues` runtime schema；set 覆盖、delete 真删除，不保留 register history/tombstone。
- `agent_entries.parent_id` 是 branch 结构的 canonical truth；分支读取使用 PostgreSQL recursive CTE 沿父链解析。禁止为每个 leaf 持久化祖先传递闭包，线性 N-entry session 只能保存 N 条 entry。
- 每次 `Storage.commit(Transaction)` 在一个 PostgreSQL transaction 内完成 entry inserts、usage inserts、register set/delete、单调 seq 分配、stats/index projections 与 writer fence 校验；失败 all-or-none。seq 严格递增但允许 gaps。
- `op.meta` 写一次，`op.state` 是完整 current program counter；恢复只做 `lane.* + op.meta/op.state` 和它们直接引用对象的 bounded point lookup，不折叠事件或查询 projection 推断位置。
- `agent_session_stats/agent_operation_index` 是同事务维护的可重建投影，不具有授权或恢复权威；branch 不是 projection，而是从 canonical entries 派生的查询视图。
- V1 PostgreSQL 不实现 Part 6 partition retention；new sessions 只接受当前 storageVersion，R11 migrate-on-open 属 Later。
- writer lease/fence 仍按 §6.4；每个 commit 在数据库事务内验证 owner/fence/expiry，旧 owner 不能写。
- 一个 Harness `Storage` instance 逻辑上只服务一个 Session，但不得长期占用一个 PostgreSQL connection；每次 commit/query 从共享有界 pool 借用并在完成后释放，只有 transaction 生命周期持有连接。20 个 Session 不等于 20 个常驻连接，§14.3 必须以 pool instrumentation 证明这一点。

### 7.3 Harness control truth 与 yxdp product projection

取消独立 `agent_control_records`。上游目标面已经定义 effect sandwich 与 total register，另建 journal 会重新引入两份 program counter 和跨日志修复。V1 的 durable control carrier 冻结为：

- **Run/prepare identity（open）**：Harness 在 `create({drive:"manual"})` 固定 manual mode。进程内 pending-prepare context 通过固定 `before_run` hook id `yxdp.run-binding.v1` 把 `{run_id, attempt_id, prepare_request_id, prepare_request_hash, initial_grant_id}` 写入该 Operation 的 `intent.resumeData`；prepare 只 `executeAction()` 一次释放该 hook，随后 acceptance transaction 同时写 initial entries、`op.meta`、首个 `op.state`、lane registers。hook 已返回但 acceptance 尚未 commit 时崩溃可以重跑；commit 后 lookup 可精确核对，并且 Harness 停在首个 procedure action前。
- **Run identity（跨 terminal）**：acceptance 后、Python binding 激活前，Node 调用 R5 `appendCustomEntry("yxdp.run-binding.v1", data)`，data 固定为 `{run_id, session_id, operation_id, attempt_id, prepare_request_id, prepare_request_hash, initial_grant_id, created_at}`。open operation 下该 write 先以 `pending.entry` durable 接受；prepare 必须等 acceptance 成功才返回。响应丢失时只检查该 operation 的 bounded `pendingWrites`/已放置 custom entries，同一 run/hash 已存在则复用 reserved entry id，不得追加第二份。R5 在首个 checkpoint应用，R6 在 terminal 前强制 drain；未配置 `entryProjector`，所以它永不进入模型 context。
- **Run terminal identity**：engine terminal 后，controller 立即追加 write-once `yxdp.run-terminal.v1` custom entry，data 固定为 `{run_id, operation_id, attempt_id, terminal_outcome, lane_last_result, qualifying_completion_receipt_ref?, cancelled_with_committed_effect, committed_tool_receipt_refs[], business_refs[], terminal_at}`；非 cancel 字段固定 false/空数组。取消 terminal 若存在 started/synthetic-interrupted tool result，finalizer 必须先按 §6.3 从 `lane.lastResult.leafId` 对 producing batch 做 bounded parent/direct-entry lookup并查询 Receipt，再填充这些字段；无 active operation 时立即 commit。下一 Operation admission 与 public terminal acknowledgment 都必须等待该 entry durable。若进程在 engine terminal 与 entry commit 间崩溃，restore/lookup 从当前 `lane.lastResult` + binding entry 与该 bounded terminal tool group 幂等补写；响应丢失则先按 run/operation 查询既有 terminal entry。这样 `op.*` 与 open Grant fact可按上游 terminal transaction 删除，而历史 Run lookup 仍可从 write-once entries 重建；Pi synthetic `interrupted` 也不会覆盖 Python 已提交业务事实。
- **Model intent/settlement**：使用 upstream generation `ready/effect_pending/settled` total state；reserved response/usage UUID 是稳定 logical call identity。Python Gateway 返回 ModelReceipt `audit_call_id`，yxdp custom provider 固定映射为公开 `AssistantMessage.responseId`，由 Harness 与 response entry/usage/next state 在同一 settlement commit 落库；`agent_usage_ledger.details` 不接受 application 注入。provider secret、底层真实 provider response id 与 route raw config 不写入 Node。
- **Tool intent/settlement**：upstream `ToolBatch + op.tool_args` 是唯一 intent truth。`invocation_id := resultEntryId`（上游在 plan settlement 预留的稳定 UUIDv7），`tool_batch_id := assistantEntryId`，batch size/index 来自 complete ToolBatch；Python ToolReceipt 与 qualifying CompletionReceipt refs 写入 result entry 的 schema-bounded host-only `details`。provider context projector不投影这些 refs。crash 后从 `effect_pending + op.tool_args + reserved resultEntryId` 查询 Receipt，不生成新 id。
- **Grant/resume**：immutable initial Grant id 同时存在 open `op.meta.intent.resumeData` 与 write-once Run binding entry；application-owned current overlay 使用已规范化的 `fact.custom` exact key `yxdp.run/<run_id>`，value 固定为 `{attempt_id, current_grant_id, grant_expires_at, resume_request_id, authorization_state}`，不复制 engine phase、不作为 Pi next-action program counter。expiry 不是 secret，只用于 Node 在 manual gate 前保守判断；Python Gateway 仍做最终 revocation/scope/expiry 校验。prepare 在 Python activation 前等待该 fact durable。Node 在 resume-authorization 前先持久化稳定 request id，响应后更新 current grant/expiry，再调用 Harness resume；token 只在 transport/内存。terminal 后删除该 fact，长期授权/Receipt 真相仍在 Python 与 custom entries。
- **Completion**：Python CompletionReceipt 是资格真相。Tool recovery 先补齐 Receipt/Completion refs 的 result entry；只有 all-terminating batch 才使 Pi terminal。Product Run 只有在 `lane.lastResult.runCompletion=terminated_tools` 且对应 result entry 引用 qualified CompletionReceipt 后投影为 `succeeded`；Pi `completed/stop` 单独不能升级产品成功。
- **取消/队列/恢复**：完全使用 `lane.state/op.state/pending.entry/op.tool_args` 与上游 R1-R7 transitions；不另存一份可驱动状态。

`agent_operation_index` 把 `run_id -> session_id/lane/operation_id/attempt_id/prepare_request_id/prepare_request_hash/initial_grant_id/current engine state/terminal outcome/updated_seq` 作为查询索引。open 时由 `op.meta + pending/placed run-binding entry + fact` 投影；terminal 时由 run-binding + run-terminal entries 投影。它仍可删除并从 canonical entries/registers/usage 重建，不具有授权权威；Python `agent_run_bindings` 才是用户/Session/Run 归属授权真相，Gateway 不读取该 Node index 做授权。`GET /internal/v1/runs/{run_id}` 对已终结 Run 必须从上述两类 entries 返回完整 `RunLookupV1(engine_state=terminal)`；若 terminal entry 尚在可恢复间隙，lookup 先用当前 `lane.lastResult` 幂等完成 finalization，失败则返回 retriable 503，绝不能返回 404、伪造 mismatch 或阻断全局 readiness。

`agent_events` 是 append-only semantic **delivery projection**：PostgreSQL adapter 的纯 projector 从已成功 commit 的 entry/register/usage writes 生成 `run.accepted/started/waiting/reconciling/cancelled/failed/completed`、model/tool settled 等 schema-bounded事件，并在同一数据库 transaction 写入。它不包含 token delta/正文/args，不参与恢复、授权、Receipt 或 succeeded 判断。由于 registers 不保留历史，灾难性 projection rebuild 不伪造旧事件：重建当前 snapshot/operation index，递增 `cursor_epoch`，客户端发现 epoch 变化后强制重新取 snapshot；正常运行的同 epoch reconnect 仍按 durable `(cursor_epoch, seq)` 补投。验证包分别证明“正常 replay hash 一致”和“projection rebuild 后 snapshot 一致 + cursor epoch 正确失效”，不再声称可从不存在的 register 历史重建旧事件流。

PostgreSQL 专属测试必须证明：一个 `Storage.commit()` 的三 store writes、stats/operation/event projections 与 fence 校验 all-or-none；branch 从 canonical parent links 读取且不持久化传递闭包；删除全部 projections 后，entries/registers/usage 可重建 stats/current operation snapshot，branch 结果、安全与恢复结果不变。

### 7.4 Python domain tables

```text
agent_session_bindings
agent_run_bindings
agent_model_route_bindings
capability_grants
domain_tool_invocations
domain_tool_receipts
domain_outbox
completion_receipts
agent_effect_probes            # test-only gate；Phase 4 fixture truth
authoring_drafts
authoring_draft_revisions
```

Phase 4 的副作用探针不是虚构 resource id，而是 Python-owned、仅测试配置可建/可访问的真实资源：

```text
agent_effect_probes(
  probe_id UUID PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  owner_department_id TEXT NULL,
  effect_count INTEGER NOT NULL DEFAULT 0,
  source_invocation_id UUID NULL UNIQUE,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL
)
```

probe 由 test fixture 先以认证主体创建；`AgentSessionBindingV1(resource_kind=effect_probe, resource_id=probe_id, runtime_profile=effect_probe_v1)`、Grant scope、tool args 与 Completion verifier 必须逐项指向同一行和 owner/department。probe write、ToolReceipt 与 Domain Outbox 在同一 Python transaction 中把 `effect_count` 从 0 改为 1；重放不得变为 2。非测试配置不注册表访问/service/tool/kind，并在 adapter 后、事务前稳定拒绝该 discriminant。

Authoring draft aggregate 的 V1 字段与创建真相冻结为：

```text
authoring_drafts(
  draft_id UUID PRIMARY KEY,
  create_request_id UUID NOT NULL,
  object_type TEXT NOT NULL CHECK (object_type = 'skill'),
  owner_user_id TEXT NOT NULL,
  owner_department_id TEXT NULL,
  state TEXT NOT NULL CHECK (state IN ('active', 'archived')),
  current_revision INTEGER NOT NULL CHECK (current_revision >= 0),
  applied_at TIMESTAMPTZ NULL,
  published_at TIMESTAMPTZ NULL,
  created_at TIMESTAMPTZ NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL,
  UNIQUE(owner_user_id, create_request_id)
)

authoring_draft_revisions(
  draft_id UUID NOT NULL REFERENCES authoring_drafts(draft_id),
  revision INTEGER NOT NULL CHECK (revision >= 0),
  snapshot_json JSONB NOT NULL,                 # 完整、schema-bounded、已验证的 editable candidate truth
  content_hash TEXT NOT NULL,                   # RFC 8785 JCS(full snapshot_json) SHA-256；幂等/CAS
  editable_projection_hash TEXT NOT NULL,       # 现有 snapshot_hash()/normalize_snapshot 投影；只作旧 diff 平价
  validation_status TEXT NOT NULL CHECK (validation_status IN ('qualified', 'blocked')),
  validation_refs JSONB NOT NULL,
  source_kind TEXT NOT NULL CHECK (source_kind IN ('initial', 'agent_tool')),
  source_invocation_id UUID NULL,
  created_by_user_id TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL,
  PRIMARY KEY(draft_id, revision)
)
```

`revision=0` 只能由 §10.1 的 authenticated create-draft 入口创建：同一事务先用现有 `validate_candidate_for_session` 校验 schema-bounded 的完整 candidate snapshot，再插入 draft 与 immutable revision 0。V1 的初始对象必须是完整且 `qualified` 的 skill candidate，至少包含 `object_type/display_name/description/skill_spec/environment_requirements`；`snapshot_json` 保存完整候选，包含 validator 识别的 `skill_spec.external_operations` 等字段，不得把有损 `normalize_snapshot()` 产物当业务真相。`content_hash` 使用 §5.1 的 full-JCS 规则；现有 `snapshot_hash()/normalize_snapshot()` 只生成 `editable_projection_hash` 和旧 UI diff 平价结果。contract schema version 由 API/validator contract 管理，不私塞进 snapshot。host 在 snapshot 之外的 draft row 绑定 owner/department/create_request_id，request 不得携带 ACL、apply/publish 或 version identity。revision 0 固定 `source_kind=initial/source_invocation_id=NULL/applied_at=NULL/published_at=NULL`；不合格 snapshot 不创建 draft。后续 `draft.revise` 只能从这份完整 snapshot 上变更允许字段。

关键唯一约束：

- `domain_tool_invocations.invocation_id`
- `domain_tool_receipts.invocation_id`
- `agent_effect_probes.source_invocation_id`；只允许成功 probe effect 绑定一个 invocation
- `(authoring_draft_revisions.draft_id, revision)`
- `(authoring_draft_revisions.draft_id, source_invocation_id)`；`source_invocation_id` 等于 ToolInvocationV1 `invocation_id`
- `completion_receipts.completion_receipt_id` 主键；`(run_id, completion_kind, verification_id)` 唯一，用于同一验证意图幂等
- 部分唯一索引 `UNIQUE (run_id, completion_kind) WHERE qualified = true`；不合格 Receipt 可保留多行，合格 Receipt 每种 completion kind 最多一份
- `agent_session_bindings.session_id`
- `agent_session_bindings.request_id` 唯一；Session/Run binding 的 provisioning lease owner/expiry 与 absence marker 只由 Python handler/reconciler CAS 更新
- `agent_run_bindings.run_id`；`request_id` 唯一；`session_id` 外键指向 active/provisioning Session binding，状态转换只允许 `provisioning -> active|failed`
- `capability_grants.grant_id` 主键、`grant_token_hash` 唯一；child 的 `resume_request_id` 唯一且 `parent_grant_id` 最多一个 child，保证响应丢失重试不分叉
- `agent_model_route_bindings(session_id, task_name, binding_epoch)`；保存 `route_binding_id`、`state=active|superseded`、`provider_id/model_id/model_name/api_base_fingerprint/technical_config_fingerprint`、`resolved_config_version`（仅审计）和 qualification ref；部分唯一索引保证每个 `(session_id, task_name)` 只有一行 `state='active'`
- active binding 的 `(subject_user_id, resource_kind, resource_id, runtime_profile)` 可按产品语义选择唯一；V1 同一 draft 只允许一个 active Pi authoring session。

### 7.5 数据敏感性

- V1 只用脱敏 fixture。
- 任何日志不得输出消息正文、工具完整 args、Grant raw token、API key、病例正文或文档全文。
- DB transcript 的访问权限与现有 Chat 数据相同；Node 不提供公共查询接口。
- 生产切换前必须确认 session retention 与现有 Chat retention 的统一策略；未确认只阻断产品切换，不阻断脱敏纵切。

## 8. 服务与接口

### 8.1 Node Agent Runtime

新增：

```text
agent-runtime/
├── package.json
├── package-lock.json
├── tsconfig.json
├── src/config.ts
├── src/server.ts
├── src/runtime/agent-runtime.ts
├── src/runtime/run-controller.ts
├── src/runtime/event-projector.ts
├── src/storage/postgres-session-repository.ts
├── src/storage/migrations/
├── src/providers/yxdp-python-gateway.ts
├── src/gateways/model-stream-client.ts
├── src/gateways/tool-client.ts
├── src/gateways/completion-client.ts
├── src/contracts/
└── test/
```

V1 internal endpoints：

```text
POST /internal/v1/sessions
GET  /internal/v1/sessions/{session_id}
POST /internal/v1/sessions/{session_id}/runs/prepare  # body below；accepts Harness prompt under manual drive, never executes an action
GET  /internal/v1/runs/{run_id}
POST /internal/v1/runs/{run_id}/start  # body={attempt_id, grant_id, grant_token}; token memory/transport-only
POST /internal/v1/runs/{run_id}/steer
POST /internal/v1/runs/{run_id}/follow-up
POST /internal/v1/runs/{run_id}/cancel
POST /internal/v1/runs/{run_id}/resume  # body={attempt_id, grant_id, grant_token}; token transport-only
GET  /internal/v1/sessions/{session_id}/snapshot
GET  /internal/v1/runs/{run_id}/events?after_seq=
GET  /healthz
GET  /readyz
```

`GET /internal/v1/sessions/{session_id}` 与 `GET /internal/v1/runs/{run_id}` 分别严格返回 §5.2.1/§5.2.2 的 `SessionLookupV1/RunLookupV1`，不得扩展为 transcript 或 provider 查询接口。

所有 endpoint 只接受 FastAPI service auth；返回错误使用稳定 code，不返回 stack trace。

Run prepare body 固定为：

```text
{
  run_id,
  session_id,
  initial_messages[],       # schema-bounded AgentMessage；V1 脱敏纵切
  initial_grant_id,         # reference only
  prepare_request_id        # 等于 Python agent_run_bindings.request_id
}
```

`prepare_request_hash` 使用 contracts canonical JSON 对上述完整 body（不含 service auth/token）计算。接口幂等/冲突语义冻结：Session create 重复同一 id 返回当前记录；prepare 已存在相同 run/session/request/hash 返回 200 + `{engine_state, operation_id, attempt_id, pi_entry_ids, initial_grant_id, prepare_request_hash}`，任一不一致返回 `agent_run_prepare_conflict` 且不改写。`operation_id` 由 Harness 在 prompt acceptance 时生成，不能由 Python/body 预选。

manual-drive prepare 的可执行步骤冻结为：Harness 只在 `create()` 设置 `drive="manual"`；controller 先为该 Session 安装一次性 `run_start` event/watcher，并设置仅本次调用可见的 pending-prepare context，随后调用 `lane.prompt(initial_messages)` 并保留其终态 Promise。由于注册了 `before_run`，Harness 此时在 acceptance 前 park。controller 等 `peekAction()` 精确返回该 operation 的 `hook:before_run` 后，调用**一次且仅一次** `executeAction()`；固定 hook 产生 `resumeData`，随后 ungated acceptance commit 持久化 initial entries 与 op/lane registers并发出 `run_start`，Harness 再 park 在首个 procedure transition。controller 不再释放 action，而是按 §7.3 幂等接受 `yxdp.run-binding.v1` pending/custom entry并写 open Grant fact；两者 durable 后才返回 prepare DTO，因此没有 provider/tool effect。

hook 已返回但 acceptance 尚未 commit 时崩溃，允许同一 hook id 重跑；acceptance 后、custom entry/fact 未完成时崩溃，reconciler 从 `op.meta` 继续同一 operation 的 bounded carrier acceptance。watcher 超时不取消已提交 operation；重试先用 operation index、open `op.meta`、该 operation 的 pending writes 与已放置 run-binding entry 精确 lookup，同一 request/hash 找到即修复/返回，找不到才允许再次调用 prompt。进程重启后 restore 不依赖内存 Promise。V1 single-main-lane 与 one-pending-prepare guard 保证 hook context 无歧义；raw token 从未进入该请求、hook、entry、fact 或 Storage。

Start 只接受 prepare 返回的 attempt_id 与一个当前有效、scope 匹配的 `{grant_id, grant_token}`；Node 只把 grant id/authorization state 写 §7.3 run fact，token 仅在内存转发给 Gateway。start 对 prepared operation 取得一次 start lease，创建唯一 controller drive task并等待首个 durable procedure transition/`run.started` 后返回；task 继续顺序执行 manual actions直到 terminal/suspend/wait。进程重启从 registers 恢复同一 task；对 running/waiting/终态只返回当前状态，不重复 drive；operation/attempt 或 grant scope 不匹配 fail closed。V1 不提供隐含 prepare+start 的组合 endpoint。

### 8.2 Python Internal Gateway

新增：

```text
backend/app/api/internal/agent_runtime.py
backend/app/schemas/agent_runtime.py
backend/app/services/agent_capability_grant_service.py
backend/app/services/agent_session_binding_service.py
backend/app/services/agent_model_gateway_service.py
backend/app/services/agent_tool_gateway_service.py
backend/app/services/agent_completion_service.py
backend/app/services/agent_authoring_revision_service.py
backend/tests/unit/test_agent_*.py
backend/tests/integration/test_agent_*.py
```

Endpoints：

```text
POST /internal/agent-runtime/v1/model/stream
POST /internal/agent-runtime/v1/runs/{run_id}/resume-authorization
POST /internal/agent-runtime/v1/tools/{tool_name}/invoke
GET  /internal/agent-runtime/v1/tool-receipts/{invocation_id}
POST /internal/agent-runtime/v1/completions/verify
```

内部 router 不计入公开 API 文档，生产部署只绑定内部网络；测试必须证明没有 service auth 时返回 401、发起新 effect 时无有效 Grant 返回 403。`resume-authorization` 只执行 §5.2 的未过期 parent -> child 原子旋转，不接受调用方自报 scope/expiry。Receipt 查询/Completion verify 使用 service auth + invocation/run/session binding ownership，不要求已过期 Grant，且只能读取/核验已经存在的事实。

### 8.3 Model Gateway custom provider adapter

#### Gateway exact-route 入口

Agent Runtime 不能复用 `resolve_chat_completion_target()` 当前的 generic/fallback 语义，也不能复制 Authoring 的 route 规则。Phase 3 必须先抽出并复用同一组原语：

1. 在 `llm_registry_service.py` 提供共享 `assert_exact_resolved_provider(task_name, resolved)`；现有 `LLMClient.chat_tools_exact()` 和新流式 exact path 都调用它，保留 `exact_resolved_provider_required` 语义。
2. 把现有 `general_authoring_session_service.py` 的 `route_is_qualified()` 与 authoring route provenance/stability 逻辑抽到 `backend/app/services/authoring_model_governance.py`；qualification technical identity 的现有 `_qualification_model_identity()/qualification_model_configuration_matches()` 继续由 `llm_registry_service.py` 拥有并导出共享 helper，旧 Authoring 与新 Gateway 都 import，任何一侧都不得复制或搬走 registry 归属逻辑。authoring governance 组合这些 helper 生成非敏感 `route_fingerprint`：比较 `provider_id/model_id/model_name/api_base_fingerprint/technical_config_fingerprint`，其中 technical fingerprint 是 registry helper 等价字段的 SHA-256，不含 raw base/key/cipher。全局 `resolved.config_version` 只写审计字段，**不参与 route fingerprint 或漂移判定**；任何无关 Registry 编辑不能锁死 Session。此处是相对旧 `_assert_route_stable` 的明确改进，由用户确认本 Plan 时一并批准。
3. 在 `registry_runtime.py` 新增独立 `resolve_exact_chat_completion_target()`；它要求 Registry effective mode=`true`，调用 `resolve_provider_for_exact_task_route()`，再调用共享 `route_is_qualified()`，禁止 model override、默认 route 和 env fallback。现有 `resolve_chat_completion_target()` 及其所有调用方行为不变。
4. 在 `chat_stream.py` 抽出共享的“给定已解析 target 进行 streaming”内核；现有 `stream_chat_completion()` 走 generic resolver，新 `stream_chat_completion_exact()` 只能接受上述 exact resolver 产出的 target。不得让 HTTP 调用方提交 provider/base/key 或任意 `ResolvedProvider`。
5. Gateway 请求只接受固定 synthetic `model.id=general_capability_authoring_v1`，服务端把它映射为同名 exact task route；未知 identity 在解析前拒绝。
6. Python 在 provider dispatch 前，只查询 Python-owned active `agent_run_bindings` 并 join `agent_session_bindings` 验证 `run_id/session_id`、用户、部门、资源与 runtime profile；查不到或不匹配即拒绝，绝不读取 Node product projections。验证后创建/读取 `(session_id, task_name)` 唯一 active route binding：首次调用以 `binding_epoch=1` 原子冻结 route fingerprint；后续每次先重跑 `route_is_qualified()` 并比较 route fingerprint。仅全局 config_version 改变且 fingerprint 相同则继续；真实 fingerprint 改变或 qualification 不再有效时绝不调用 provider，而是返回 schema-bounded deferred handle `{kind:"authoring_route_rebind", handle_id, run_id, route_change_descriptor}`；`handle_id` 对同一 operation/generation intent 稳定且不能承载 provider credential。
7. yxdp custom provider 的 `stream()` 把该响应映射为带 handle 的 Pi deferred assistant settlement，Harness 按 R7 持久化 source 并发出 suspend；Node event projector 据此写 `run.route_change_required` 并把产品投影设为 `waiting_route_rebind`，不能伪装成 terminal provider error。Phase 3 先以 authenticated service/CLI fixture 验证 descriptor、handle polling 与 rebind service，Phase 5 再公开 §8.4 GET/POST。已认证用户调用 `route-rebind` 时，Python 重解析 exact route、重跑完整 qualification，并要求当前 fingerprint 等于用户确认的 `expected_new_route_fingerprint`；同一事务将旧 active binding 标为 superseded、插入 `binding_epoch+1` 的新 active row。ModelReceipt 必须引用实际使用的 `route_binding_id/epoch`；旧 Receipt/Run 不得改写。rebind 后，持有有效 Grant 的 waiting Run resume；Harness 调用该 provider 的 `fetchDeferred()`，每次 resume 只轮询一次稳定 handle：qualified epoch 已就绪则通过 Python Gateway 发起原 generation 的真实 exact-route provider request并返回 ready stream，仍未就绪则返回完全相同 handle 的 pending deferred response。`cancelDeferred()` 只让 Python 取消该 gateway handle，不绕过业务 cancel。真实漂移期间不得发出外部 provider effect、不得创建新 operation/attempt/logical call id。
8. `settings.llm_mock_mode=true` 或 `llm_enabled=false` 时，Gateway 在进入 `chat_stream` mock 分支前 fail closed，返回稳定错误 `agent_runtime_model_mock_mode_forbidden`；现有非 Agent Chat 的 mock 行为不变。

修改 `backend/app/llm/chat_stream.py` 时保持现有调用兼容，必须完成以下全部项目，而不是只增加一个 event：

- 新增可选 terminal receipt event，默认关闭，现有 Chat 行为不变。
- provider 请求增加支持 usage 的 stream option，解析 terminal usage；不可用时 Receipt 明确标记 `usage_unavailable=true`，不得伪造零值。
- 解析 provider `finish_reason`/HTTP error/provider code 并冻结映射：`stop -> stop`、`tool_calls/tool_use -> toolUse`、明确 context-window/input-too-long -> `error(error_code=agent_context_overflow_v1)`、genuine output-token cap 或无 context 证据的模糊 `length -> length`、本地取消/GeneratorExit/CancelledError -> `aborted`、其他协议/HTTP 错误 -> `error`。context-limit classification 在 Python exact Gateway 完成，不能留给 R9。
- 在 `finally`/BaseException-safe 路径处理 async generator close、`GeneratorExit` 与 `asyncio.CancelledError`，确保取消也写 provider attempt audit 和 cancelled ModelReceipt；不能吞掉 cancellation。
- Gateway 模式打开 receipt event，并把上述 exact Registry resolution、qualification、route binding、forbidden checks、attempt audit 作为唯一 provider 路径。
- 新增固定 `source_kind=agent_runtime_run`；Gateway 覆盖/拒绝调用方提供的 source_kind，并把该 kind 加入 `REGISTRY_FAIL_CLOSED_SOURCE_KINDS`、`AUDIT_FATAL_SOURCE_KINDS`、`REGISTRY_AUDIT_REQUIRED_SOURCE_KINDS`。同时在 `database_pg.py` 的 `llm_call_audit` table declaration 与幂等 `_migrations` 两处把该值加入 `ck_llm_call_audit_source_kind`。迁移守卫必须把“最新值标记”前移到 `agent_runtime_run`：使用 `IF NOT EXISTS (... pg_get_constraintdef(oid) LIKE '%agent_runtime_run%')` 时 DROP existing constraint 并 ADD 完整新集合，或对规范化后的完整集合逐项比较；不得继续用当前 `document_distillation` 作为守卫。该约束升级必须在 Gateway 首次可用前完成；声明、守卫和 ADD 列表任一不一致即 readiness=false。Registry 未初始化、route 不存在、qualification 失败、约束升级失败或 audit 写失败均 fail closed，不 fallback 到 env settings。
- `purge_llm_call_audit_retention()` 把 `agent_runtime_run` 纳入 6 个月组；V1 验证后如产品 retention 决策更长，再由用户批准调整，不允许成为永不清理的漏网 kind。
- Node 在 yxdp `agent-runtime` 使用 fork 公开的 `createProvider()` 实现 custom `Api`/provider，并将其注册到一个先 `clearProviders()` 的 `Models` collection；provider 同时实现 `stream()`、`streamSimple()`、`fetchDeferred()`、`cancelDeferred()`，把 Python SSE/handle 映射为 `AssistantMessageEventStream` 与 R7 deferred redemption。该代码不进入 Pi fork 的 `packages/ai/src/providers/**`，不注册 provider credential、外部 base URL 或 built-in catalog。
- abort 必须关闭 HTTP body/provider stream。
- Python 返回的 model/tool IDs 必须保留，不重新生成。
- malformed/unknown SSE event fail closed，形成 error ModelReceipt，不能忽略后继续。

Pi model identity 固定映射：

| Pi 字段 | V1 值 | Python 含义 |
|---|---|---|
| provider | `yxdp-python-gateway` | yxdp Node custom provider；唯一 Models entry |
| model.id | `general_capability_authoring_v1` | Python exact task route key |
| baseUrl | `internal://python-model-gateway` | 仅满足 Pi Model 类型，不用于网络请求 |
| API | `yxdp-python-gateway-v1` custom API | provider streams 只调用 Python internal Gateway |

Node `Models` 必须从空 collection 构造并且 `getProviders()/getModels()` 逐项证明只含上述 provider/model；V1 不暴露 `setModel`，restore 时只接受同一 identity。custom provider 的 ambient/keyless auth resolver 只在 Node internal URL + service token ready 时返回固定非敏感 sentinel 以满足 `Models` configured contract，provider stream 忽略该 sentinel；真实 service token 仅由 gateway-client closure 加入内部 HTTP 请求，不写入 request Model、Provider headers、Harness Storage、hook payload 或日志。缺 provider、出现第二 provider/model、custom API 不匹配或 Python Gateway 不 ready 都 fail closed；测试必须证明无法落到任何 fork built-in/direct provider。

### 8.4 FastAPI public adapter（纵切后半段）

第一轮 crash proof 通过前不接前端。通过后新增最小实验入口：

```text
POST /api/v1/agent-runtime-v1/authoring-drafts
POST /api/v1/agent-runtime-v1/authoring-sessions
POST /api/v1/agent-runtime-v1/authoring-sessions/{id}/messages
POST /api/v1/agent-runtime-v1/authoring-sessions/{id}/route-rebind
GET  /api/v1/agent-runtime-v1/runs/{id}/events
GET  /api/v1/agent-runtime-v1/runs/{id}/route-change
POST /api/v1/agent-runtime-v1/runs/{id}/cancel
POST /api/v1/agent-runtime-v1/runs/{id}/resume
```

它负责用户认证、创建 CapabilityGrant、调用 Node、代理 semantic events。`POST authoring-drafts` body 固定为 `{create_request_id, candidate_snapshot}`：`candidate_snapshot` 必须是 §7.4 的完整、schema-bounded skill candidate，不能含 owner/department/ACL/apply/publish/version 字段；Python 从认证上下文绑定 owner/department，执行 §7.4 revision 0 事务，相同用户 + 相同 request id + 相同 full-JCS `content_hash` 返回同一 draft，不同 hash 返回 `authoring_draft_create_conflict`。只有当前用户可用返回的 active `draft_id` 创建 authoring session。`runs/{id}/resume` 只供 `waiting_authorization` 的用户显式签发新 Grant。`GET route-change` 重新解析当前 candidate route，返回与 `run.route_change_required` 相同的可读非敏感身份、最近 manual qualification 时间/状态和 fingerprint；不返回 raw base/key/cipher。`route-rebind` 要求 body 带用户看过上述身份后确认的 `expected_new_route_fingerprint`；Python 必须再次解析并同时证明 fingerprint 仍相等、route 当前仍 qualified，任一不成立即拒绝且不 supersede 旧 epoch。现有 Chat/Authoring routes 不双写，也不暗中调用新 Runtime。

## 9. Pi Harness V1 子集

### 9.0 Feasibility spike（先于实现承诺）

Harness 目标 driver 尚未实现。Phase 0A 已在隔离 worktree 完成时间盒 feasibility spike；spike 代码保持可丢弃且未接产品路径。它没有修补旧 scaffold，而是验证 `packages/agent/docs/harness.md` 的目标面、PostgreSQL transaction/fence、public Pi provider 接缝和 clean consumer migration path。

Phase 0A 权威证据：

- `tasks/pi-agent-runtime-v1-phase0a-feasibility-report-2026-08-14.md`
- `tasks/pi-agent-runtime-v1-phase0a-consumer-map-2026-08-14.json`
- `tasks/pi-agent-runtime-v1-phase0a-claude-closure-review-2026-08-14.md`

Spike 已交产出：

- `harness.md` Part 1-5/8-9 与当前 0.84.1 shipped harness 的逐项差异表：Storage/RegisterValues/Transaction、Session、OperationState、effect sandwich、restore、public surface、旧文件删除清单。
- Part 8 Slice 1/2、R1-R7 与本 Plan Phase 1/2 的依赖映射；对 46 个 symbol-resolved direct TypeScript consumers 逐文件/逐 package 给出 retain/relocate/adapt/remove、替代测试与工期，并将其与 92 个 old-path files / 20,025 LOC 影响面分开；明确 JSONL/SQLite package 和 shrinkwrap/install-lock 生成物处置。
- 可丢弃原型：目标 `Write/Transaction/Storage` type + Memory commit/register，单 main lane 的最小 R1/R2 no-tool manual-drive，一次 provider intent/effect/settlement；在 intent 后 kill/reopen，restore 只读 registers 并到达确定 next action。
- PostgreSQL target schema/transaction 原型：entry + register + usage 在一个 fenced transaction 提交，故障注入证明没有可见 partial write。
- R4 对 `agent-loop.ts` 三阶段抽取的实际 diff/测试影响，证明不改 provider/tool 语义。
- yxdp custom provider 原型：只向空 `Models` 注册 `yxdp-python-gateway`，用本地 Python stub 跑通一次 generation，并跑通一次 route handle 的 deferred suspend -> 单次 resume/fetch -> ready redeem 与 cancel；证明 `stream/fetchDeferred/cancelDeferred` 均无需改 Pi fork provider 源码。
- yxdp adapter carrier 证明：open operation 的 `op.meta.intent.resumeData` 保存 acceptance metadata；R5 pending/custom entries 提供跨 terminal 的 write-once Run identity；`fact.custom["yxdp.run/<run_id>"]` 只保存 open-operation current Grant/resume overlay；upstream op registers 保存 engine program counter；Python `audit_call_id -> AssistantMessage.responseId -> settled response entry` 往返后仍是同一 ModelReceipt ref，且没有 application write 注入 usage row；不需要第二 control journal。
- 实际修改文件/行数、未解决 open question、Phase 1/2 实测工期重估。

Spike Gate：只有同时满足以下条件才进入 Phase 1：目标 Storage transaction/restore 原型成立；跨 terminal carrier 不需要第二 program counter；manual before_run acceptance 的单步释放可行；yxdp custom provider generation/deferred 原型通过且无需修改 Pi fork provider；ModelReceipt ref 能仅经公开 `AssistantMessage.responseId` 随 response settlement 原子 round-trip、无需修改 R2 或向 provider usage details 注入 application 字段；R4 不越过规范；consumer map 对每个 package 有获授权的清洁编译与测试路径，built-in tool 仅原样迁移、CLI/server 行为不变。任一失败立即停止并返回用户，不自动退化为旧 record-journal driver、自研另一套 Runtime 或未登记 consumer 改造。

2026-08-14 实测结果：上述 Gate 全部 PASS；全新 Claude 上下文自行重跑 TypeScript/public-provider/PostgreSQL/Pi root/417-agent-tests/consumer-map 证据后给出 closure-only `APPROVE`，无 P0/P1 blocker。Gate 只授权进入 Phase 1 计划修订，不等于授权 Phase 1 实现。

### 9.1 V1 必须实现的 upstream slices

Phase 0A 后的阶段冻结为：**Phase 1 = Slice 1 + Slice 2 + 完整 R1 Runtime shell + yxdp PostgreSQL Storage；Phase 2 = R2→R7**。R1 是真实目标 slice，不是为旧 `AgentHarness.create()` 保编译的兼容空壳；它按上游规范允许尚无 owning slice 的 public operation 明确返回 not implemented，但其自身列出的 runtime shell 行为与 focused tests 必须完整关闭。

| Slice | V1 要求 |
|---|---|
| Slice 1 Types | 完整实现 `Entry/Register/UsageRow/Write/Transaction/Storage/Session/Public surface` type；按上游规范删除旧 `packages/agent/src/harness/**` 与不再适用的旧测试，修复已登记 consumers；这次删除是目标迁移，不是删测试造绿 |
| Slice 2 Session/Memory | SessionTree、lane/fact/register、branch/context projection、Memory backend、storageVersion gate、完整新 conformance；V1 new sessions only |
| R1 Runtime shell | lane/settings mutation、idle lane 在内的 total-state validation、register-seq CAS token、runtime snapshot、`Effects`、manual scheduler/gate、hooks/events primitives、五个 register 点读 + bounded hydration restore、dispatch-time identity resolution、fault/close；尚无 owning slice 的 public operation 可明确返回 not implemented |
| R2 Minimal no-tool run | prompt acceptance、generation intent/effect/settlement、usage ledger、terminal transaction、basic events/telemetry |
| R3 Generation recovery | captured retry、unknown-effect policy、synthetic settlement、每个 generation state reopen；provider error/abort 分类 |
| R4 Tools | 按规范三阶段抽取 loop、complete ToolBatch、`op.tool_args`、safe/never replay、sequential/parallel、batch-AND terminate、tool events/usage |
| R5 Inbox/config/writes | steer/followUp/nextRun/cancelQueued、pending.entry、configuration setters、deferred custom writes；core 实现完整，但 yxdp V1 public API 只暴露 steer/followUp |
| R6 Abort/close/failure drain | durable cancel control、per-phase reconcile、waiters/runWhenIdle、controlled-crash close、external finalization |
| R7 Deferred redemption | 用于 exact-route 漂移：yxdp custom provider `stream()` 返回 schema-bounded deferred handle，`fetchDeferred()` 在用户完成 rebind 后对同一 operation 单次 poll/redeem，`cancelDeferred()` 取消 handle；无 rebind 不发外部 provider effect |
| yxdp PostgreSQL | 实现同一 Storage/SessionRepo contract、lease/fence、parent-linked recursive branch query、stats/query projections 和 conformance；不进入 Pi fork |
| yxdp Node adapter | single main lane、manual drive、`compaction.enabled=false/retry.enabled=false` product profile、prepare/activate/start、Python provider/tool/completion callbacks、§7.3 product projections |

Phase 2 结束时，fork 的 Slice 1/2、Phase 1 R1 与 Phase 2 R2-R7 都已按 `harness.md` Part 8 的 focused tests 验收，不以“产品没暴露”跳过 slice invariant。yxdp 产品入口仍只允许 single main lane、固定 synthetic model、固定 Authoring tools；实现 core 能力不等于授权产品开放。

### 9.2 Later / 不进入 V1 product surface

- Upstream S1 JSONL、S2 SQLite、S3 Search、S4 Dev TUI/Client；yxdp 产品只交付 PostgreSQL。
- R8-R9 compaction、R10 navigation、R11 migrate-on-open、R12 完整公共 snapshot/event/telemetry surface。
- `skill`、`promptFromTemplate`、`compact`、`navigateTree`、multi-lane、动态 model/tool config 的 yxdp public API。
- Node API 的 snapshot 由 target registers/entries 精确投影；semantic reconnect 使用 §7.3 `agent_events` delivery cursor，不谎称已实现 upstream R12 `watch()`。

旧 scaffold tests 按 `harness.md` Slice 1 明确删除；保留的 Agent loop/telemetry/provider 行为测试必须继续通过。新 Slice 1/2/R1-R7 tests 是权威验收，不允许 skip/quarantine。

### 9.3 Harness 实现停止条件

- 若实现要求修改 Pi fork `packages/ai` provider 层、越过 `harness.md` R4，或改变已登记 built-in tool/CLI/server 行为语义：停止；yxdp `agent-runtime` 内基于公开 API 的 custom provider 不在此列。
- 若恢复必须回放不幂等 hook 或重新发出 unknown effect：停止。
- 若 PostgreSQL backend 不能实现目标 `Storage.commit(Transaction)` 的 all-or-none/fence semantics：停止。
- 若 yxdp 授权/Receipt 接线必须另建可驱动 engine 的 journal/program counter，而不能由 upstream op registers + application fact + Python truth 表达：停止。
- 若 fork patch 无法逐项映射 `harness.md` Slice 1/2/R1-R7 或 MiniMax 禁令：停止。

## 10. Authoring 纵切

### 10.1 用户场景

在脱敏测试账户下，先通过 §8.4 authenticated create-draft 入口提交一个完整、host-validator 合格的 skill candidate。入口必须原子创建 `authoring_drafts` 与 immutable revision 0，回读断言 `current_revision=0`、snapshot 含非空 `skill_spec`、`validation_status=qualified`、`applied_at/published_at=NULL`；然后以该 `draft_id` 创建 Session 并发送：

> 把名称改为“抗菌药物用药审核”，说明中补充“所有结论必须绑定证据”，保存为新修订，但不要 Apply 或发布。

Agent 必须：

1. 使用 `authoring.draft.get` 读取当前 revision。
2. 使用 `authoring.draft.revise` 提交 candidate command。
3. Python host validator 规范化并校验 candidate。
4. Python 原子提交新 immutable revision + ToolReceipt + Domain Outbox。
5. Completion Verifier 确认 revision、validator receipt、未 Apply/未 publish。
6. Node 只有收到 qualifying CompletionReceipt 后标记 succeeded。

### 10.2 工具定义

`authoring.draft.get`：

- effect=`read`
- replay=`safe`
- host registry 固定 `termination_eligible=false`
- 输入：`draft_id`
- 输出：`draft_id`、`revision`、受限 editable snapshot、validation state

`authoring.draft.revise`：

- effect=`draft_write`
- replay=`safe`，唯一幂等身份就是 ToolInvocationV1 `invocation_id`
- host registry 固定 `termination_eligible=true`；Python 将该 host policy 写入 ToolReceiptV1，Node/模型不能覆盖；只有后续 qualified `authoring_revision_v1` CompletionReceipt 才允许 Node 把 Pi tool result 结算为 `terminate=true`
- 必须独占一个 Pi tool batch：Node 从 durable assistant entry 生成并持久化不可由模型参数覆盖的 batch metadata；Python Tool Gateway 对 `draft.revise` 强制要求 `tool_batch_size=1/tool_batch_index=0`，在任何业务事务前检查，否则签发 `status=rejected/error_code=authoring_write_tool_must_be_sole_call/termination_eligible=false/effect_committed=false` 的 Receipt 且零业务写。Node 将该结果正常落为 `terminate=false` 的 settled tool result，让模型下一轮把 revise 作为独立调用重试。该 Gateway guard、Receipt 和恢复行为必须有契约测试。
- 输入：`draft_id`、`base_revision`、`commands[]`；一次 invocation 原子地产生至多一行 revision，整批 `commands[]` 共享 invocation id。批内单条 command 没有独立幂等身份；V1 command 只允许复用现有 `_SKILL_TOOL_SCHEMAS.set_skill_identity` 的字段与校验，不接受任意 JSON Patch。Phase 5 先把该 schema/validator 从 `general_authoring_agent_service.py` 抽到共享 host-governance 模块，让旧 loop 与新 Gateway 同时 import；新路径不得依赖一个 Later 会删除的 `AuthoringToolLoop` 模块
- 不允许输入 owner、ACL、skill/version id、publish/apply state、credential、compiled hash
- 输出：`draft_id`、`new_revision`、diff、validation receipt refs

执行语义固定：Python 从 PostgreSQL 读取完整且已合格的 revision 0/current `snapshot_json`，在内存副本上应用整批 commands，产出完整 snapshot；通过 `PostgresAuthoringValidationSessionAdapter` 合成现有 `validate_candidate_for_session()` 所需的 session shape，然后调用现有 host validator。完整 snapshot 用 full-JCS `content_hash` 做幂等/CAS；现有 `normalize_snapshot/snapshot_hash/build_diff` 只生成 `editable_projection_hash` 与旧展示 diff，不能覆盖或裁剪业务真相。写入 revision 时 `source_invocation_id := invocation_id`；相同 invocation + args_hash 返回既有 Receipt/revision，不同 args_hash 返回 `invocation_conflict`。ToolReceipt 的 `termination_eligible` 只能从 Python host registry 的工具定义复制，且与 revision/Receipt/Outbox 同事务提交；CompletionVerifier 在该事务之后只读验证 revision、validator refs、未 Apply/未 publish，再由 Node 原子结算 result/operation。V1 不复制或新建第二套 candidate validator。

### 10.3 Authoring 治理平价矩阵

| 现有 host 强制项 | V1 处置 | 验收 |
|---|---|---|
| exact task route `general_capability_authoring_v1` | 保留；Model Gateway 走 §8.3 的共享 exact resolver/qualification，不走 generic fallback | route 不存在即 readiness=false/run rejected；现有 generic stream callers 行为不变 |
| `route_is_qualified` 最新 manual 全套用例 | 保留；每个新 Run 和每次 resume 后的新模型调用前重查 | unqualified 返回 `authoring_model_unqualified` |
| `_assert_route_stable` provenance 漂移检测 | 改进为 route-specific fingerprint + binding epoch：忽略无关 global config_version，真实 provider/model/API-base/technical config 漂移则进入 `waiting_route_rebind`；用户确认且新 route 重新 qualified 后 supersede 旧 epoch | 无关 Registry 编辑继续；真实漂移在 dispatch 前阻断；rebind 后 Receipt 引用新 epoch，旧 Receipt 不改写 |
| `authoring_readiness` | 重构为 PG draft store + Node readiness + exact route qualification；旧 route 仍用 Redis readiness | 任一依赖失败 fail closed |
| turn atomicity | 保留并增强为 PG candidate revision + Receipt/Outbox 单事务 | failed/cancelled turn revision 不变 |
| optimistic CAS revision | 保留 `base_revision` | stale revision 返回 conflict |
| host candidate validator | 通过 adapter 复用原函数，不复制 | 新旧路径对同 fixture 结论逐条一致 |
| Apply lease / Apply 明示操作 | V1 不提供 Apply 工具；只验证未 Apply/未 publish | DB/API 负向证明 |
| owner/ACL/credential/version identity host-owned | 保留，命令 schema 不暴露 | unknown/forbidden field schema 拒绝 |
| existing fine-grained AuthoringToolLoop tools | V1 只复用 `set_skill_identity` command schema；其余 Later | 未授权 command 明确 rejected |

任何平价项若无法复用，必须由用户批准明确豁免；实施者不能静默绕过。Phase 5 前按 Skill Creation Protocol 查询实时平台能力和资产并提交接线确认。

### 10.4 Redis 迁移边界

- V1 新 Pi Authoring session 只使用 PostgreSQL draft aggregate。
- 旧 `GeneralAuthoringDraftStore` 暂时只服务旧 route，不双写。
- 不从 Redis 导入旧草稿。
- Default Agent/Authoring 正式切换并验收后，另立删除任务移除 Redis draft truth 与 `AuthoringToolLoop`；不在纵切 PR 内删除。

## 11. 故障注入与测试矩阵

### 11.1 Storage conformance

以 `harness.md` Slice 2 新 conformance 为唯一共享套件，对目标 Memory backend 与 yxdp PostgreSQL backend 运行完全相同的 contract；旧 record-journal SQLite conformance 不是目标验收。为避免前一期依赖后一期产物，套件明确分层：

**Phase 1 — Storage/Session contract**：session create/open/list/delete、storageVersion gate、entry/usage write-once 与 duplicate-id corruption、register set/overwrite/delete/recreate、typed `RegisterValues`、transaction all-or-none、session-wide seq 单调且允许 gap、branch/context/fork、lane/fact/stats=usage-ledger semantics。PostgreSQL 必须真实实现完整 fork/context contract，即使 V1 产品 API 不暴露。

Phase 1 R1 Runtime shell focused suite：state/action exhaustiveness、idle-lane validation、register-seq token settlement、parallel scheduler order、hook aggregation、event buffering、gate nesting、parked 时零 effect/零 storage write、五 register + bounded hydration restore 且零 history read、dispatch identity、fault/close；coding-agent server 必须构造真实 R1 `AgentHarness` value，不能使用 compile placeholder。

Phase 1 PostgreSQL 专属并发/租约/结构投影套件：

- writer lease acquire/renew/expiry/takeover/fence；concurrent writer 与每种 stale-fence write 均被拒绝
- entry/register/usage + stats projection 以及 operation/event projector extension hooks 在一个 `Storage.commit()` 中 all-or-none；branch 直接从 canonical parent links 查询；operation/event 只用合成 register/entry fixture验证表结构与 hook 原子性，真实 carriers/finalizer 不在 Phase 1 冒充已实现
- malformed JSON、未知 register namespace/value、悬空 entry/register ref fail closed
- lease heartbeat transient/persistent failure 与旧 owner 恢复写入
- 删除 Phase 1 已实现的 rebuildable stats/合成 projections 后，从 canonical entries/registers/usage 重建相同 current fixture snapshot，并证明 branch 查询无需 projection 仍保持一致

**Phase 2 — Harness runtime restore**：对 R2-R7 引入的每个 generation/tool/deferred total state，在 intent/settlement 前后 crash/reopen；restore 继续通过 Phase 1 R1 的五 register inventory 与 bounded direct-ref hydration，每个状态得到唯一 next action，不扫描或折叠历史 journal。该层同时回归 R1 restore invariant，并验证 compaction disabled、R8-R12 不可达。

**Phase 3 — yxdp Run/event projections**：以真实 `yxdp.run-binding.v1/yxdp.run-terminal.v1` pending/custom entries、op/fact registers 和 terminal finalizer 验证 operation index/历史 Run lookup；删除所有 rebuildable product projections 后可从 canonical stores 重建 current/open/terminal lookup。正常同 epoch event replay hash 一致；灾难 rebuild 递增 cursor epoch、旧 cursor 强制 snapshot，不伪造不存在的历史 register transitions。

测试基建允许注入可控 clock，或在测试事务中把 lease/timeout 明确推进到过去；不得让 17 个 crash prefix 实际 sleep 一个生产 TTL。

### 11.2 Crash positions

位置 2、4-9B、11-12 执行：构造状态 -> kill -9 Node -> 等 lease 过期/接管 -> reopen -> 若原 Grant 仍有效且需要新 effect，则先用 §5.2 `resume-authorization` 原子旋转不延长 expiry、不扩大 scope 的 child token -> resume -> 与相同输入、相同授权条件的不中断运行结果比较。位置 3 按本节实施勘误收敛为稳定失败。位置 10A/10B 使用相同 cancel 时点的不中断取消作为 oracle，不要求等于未取消运行。raw token 全程不落盘。位置 1A 与 1B 在 acceptance 前 durable 状态相同，均按 §5.2.2 的 bounded same-prepare 算法：Node 恢复并在预算内接受时激活同一 run/request/hash/grant，且最终只有一个 durable operation/attempt；reachable Node 上三次 dispatch 均耗尽、最后一次之后新的双 404 仍成立时才收敛为 `failed`，binding service 返回稳定 `agent_run_provisioning_failed`，Phase 5 public adapter 映射为 409，新 `request_id + run_id` 才可重投。位置 1C 由 provisioning reconciler 补齐同一 prepare，位置 1D 由 start reconciler 接管同一 operation/attempt。另做正常 in-flight 对照：handler 持续续租且 Node prepare/start 最终提交时，reconciler 不得抢占。

**Phase 4 实施勘误（position 3）**：原 Gate 要求“模型请求已发送、无 terminal ModelReceipt”时恢复后与不中断成功结果一致，但产品 profile 同时冻结 `retry.enabled=false`，且此时外部模型 effect 的结果不可证明。真实 `SIGKILL` 验证表明，Pi R3 会为未知 generation 写入 synthetic failed settlement，并且不发起第二次模型请求。V1 因此把 position 3 的安全 oracle 修正为：恢复后稳定 `failed`、模型请求总数恰为 1、工具和业务 effect 均为 0。不得为了制造成功等价而启用非确定性重试、缓存含 PHI 的完整模型输出，或越过冻结的 Pi R4 边界。

1A. Python Run binding 已 provisioning，Node `lane.prompt()` 尚未形成 parked hook/acceptance；Node 恢复后同一 prepare 在剩余预算内成功，激活唯一 Operation。
1B. `before_run` hook 已执行并返回，acceptance transaction 尚未提交；它与 1A 使用同一外部 oracle，重启允许固定 id、无外部副作用的 hook 重跑，不能产生第二 Operation。另有共享失败变体：三次同一 prepare dispatch 后每次都在 acceptance 前退出，最后一次之后新的双 reachable 404 才可 failed。
1C. acceptance 已提交，但 run-binding pending/custom entry 或 open Grant fact 尚未 durable、Python binding 仍 provisioning；reconciler 从 `op.meta` 补齐同一 carriers并激活，不能追加第二 binding entry。
1D. Python binding 已 active、Node operation/carriers 已 prepared，start 尚未发送；start reconciler 继续同一 operation/attempt。
2. Operation start 已提交、模型请求未发送。
3. 模型请求已发送、无 terminal ModelReceipt。
4. 完整 assistant/tool intent 已持久化、工具未 dispatch。
5. ToolInvocation 已发送、Python 未开始业务事务。
6. Python 业务事务已提交、HTTP response 未发出。
7. ToolReceipt HTTP response 已发出、Node 尚未 durable 记录 Receipt ref 或请求 Completion verify。
8. ToolReceipt ref 已对账，Completion verify 尚未发送。
9A. CompletionReceipt 已生成、Node 尚未 settlement 预留 tool result/op.state/lane.lastResult。
9B. Harness terminal transaction 已提交、`op.*` 已删除，run-terminal custom entry/product succeeded event 尚未提交；restore 必须由 run-binding entry + 当前 `lane.lastResult` 补齐 finalization，且在此之前不得接收下一 Operation或公开 succeeded。
10A. cancel_requested 已写、AbortSignal 尚未传播，尚无已提交 ToolReceipt；恢复不启动新 effect并达到 cancelled oracle。
10B. cancel_requested 已写，独占 `draft.revise`/probe ToolBatch 处于 `effect_pending`，Python 业务事务与 `effect_committed=true` ToolReceipt 已提交，Node 尚未结算 result 后崩溃；恢复不得重跑工具，Harness 写预留 id 的 synthetic `interrupted` 并 aborted terminal，run-terminal finalizer 再按 §6.3 查询 Receipt，产品终态为 `cancelled` 且 `cancelled_with_committed_effect=true`、Receipt/business refs 完整，零重复 revision/probe effect。
11. lease heartbeat 中断，第二 owner 接管，第一 owner 恢复。
12. 原 Grant 已过期且独占批次的 write ToolReceipt 已 committed/`termination_eligible=true`、Node 尚未结算 result：Run 从 suspended 进入受限 `reconciling`，restored `op.state/ToolBatch` 按 §6.1 证明整个 batch 只有该 intent 后，用 service auth + binding/invocation ownership 查询既有 Receipt、完成 Completion verify并把 result 结算为 `terminate=true`，最终进入 succeeded；若存在 sibling/pending call、Receipt 非 eligible、Completion 不合格或需要任何新 effect，则改入 `waiting_authorization`。

另做撤销负向变体：Session binding 或 parent Grant 已 revoked 时，`resume-authorization` 必须返回 403，Run 保持 `waiting_authorization`；不得为了让 crash suite 自动通过而恢复授权。

### 11.3 幂等和冲突

- 相同 invocation + 相同 hash 返回同一 Receipt。
- 相同 invocation + 不同 hash 返回 `invocation_conflict`。
- 相同 invocation_id + 相同 args_hash 不创建第二 revision；`commands[]` 数量不改变该规则。
- base_revision 落后返回 `revision_conflict`，Agent 可重新读取后决定是否重试。
- expired/revoked Grant 返回 rejected Receipt，无业务写。
- `draft.revise` 与任一 sibling tool 同批时被 Python Gateway 在业务事务前稳定拒绝、零 revision/effect；Node 持久化 rejected Receipt/`terminate=false` result 后继续下一模型轮。单独 revise 的完整 ToolBatch、Receipt 与 Completion refs 可在 crash 后证明 Pi batch-AND termination。
- 未过期 parent 的 crash-resume child 必须满足 expiry 不延长、allowed_tools/resource_scope/max_effect 不扩大并记录 parent/superseded；同一旋转 request id 在“child 已提交、HTTP 响应丢失”后重试，必须返回同一 child 和由 Python-only key 重算、hash constant-time 校验通过的同一 token。篡改 nonce/scope_hash/hash 时稳定返回 `agent_grant_rederivation_mismatch` 且不泄露 token/创建 child。不同 request id 不能从 superseded parent 创建并行 child。过期、revoked、binding 不匹配、derivation key 缺失均拒绝。
- deadline 超时且事务未提交返回 cancelled/failed；已提交则返回 committed success Receipt。
- cancel 已 durable、`effect_pending` 已提交 ToolReceipt 后崩溃：Harness 恢复产生的 synthetic `interrupted` 保留，工具零重放；run-terminal finalizer 用同一 reserved result/invocation id 查询到唯一 Receipt，`terminal_outcome=cancelled`、`cancelled_with_committed_effect=true` 与 Receipt/business refs 同时 durable 后才公开 terminal。Receipt 查询 5xx/不可达时 public ack 保持 503/retriable；不得丢 ref、伪装零 effect 或改成 succeeded。
- dispatch 后无 Receipt 且 replay=never：Node view=`outcome_unknown`，Run=`suspended_manual`，Python 不生成 unknown Receipt。
- Python 已提交 `termination_eligible=true` ToolReceipt、Node 尚未写 Pi tool result 时，重启直接从 `effect_pending/op.tool_args` 的预留 resultEntryId 查询 Receipt；CompletionVerifier 合格后才在 settlement commit 写两类 refs 与 `terminate=true`。不依赖内存，伪造/缺失 Receipt、缺失 qualified CompletionReceipt 或 Node 自报 terminate 都不能打开 succeeded。

### 11.4 模型治理

- patched generator 执行一次 hydrate 后，active direct-provider source、generated data/wrappers、runtime artifact/registry 均不含 MiniMax endpoint/API-key mapping 或 `forbidden_models.py` 定义的 M2.7 marker；存在 `MINIMAX_*` 环境变量时 Node 启动失败。
- Node 发送 MiniMax-M2.7 route/model hint，被 Python 拒绝。
- Node 发送 MiniMax endpoint 或伪造 provider/base/key 字段，schema 拒绝。
- Node `Models.getProviders()/getModels()` 只返回 `yxdp-python-gateway/general_capability_authoring_v1`；注入第二 provider/model、custom API mismatch、缺失 `stream/fetchDeferred/cancelDeferred` 或尝试加载 built-in catalog 均使 readiness=false，且没有任何外部 provider dispatch。
- Registry mode true 下每个 logical call 至少一条 attempt audit。
- audit 写入失败时 fail closed。
- `source_kind=agent_runtime_run` 的 table declaration 与幂等 constraint upgrade 一致；测试库先预置当前“仅到 document_distillation”的旧约束，再连续运行两次 migrations，断言 `pg_get_constraintdef` 已包含 `agent_runtime_run`、真实 audit 正向写入成功、第二次无变化；只测全新库不计通过。重启完整 `init_db()` 后仍成功，retention purge 将其归入 6 个月组。
- Node DB 与日志中不存在 raw API key/base、Grant token。
- 上述禁令/route/audit 测试固定运行 `LLM_MOCK_MODE=false`、Registry=true，使用本地 stub provider，不访问真实外部模型；另有独立测试证明 `LLM_MOCK_MODE=true` 或 `llm_enabled=false` 时 Agent Gateway 返回 `agent_runtime_model_mock_mode_forbidden` 且没有模型文本、provider attempt 或伪造 ModelReceipt。现有非 Agent Chat mock 回归保持通过。
- `source_kind=agent_runtime_run` 不能被调用方覆盖，Registry 未初始化或 fallback 到 settings 均被拒绝。
- 同一 Session 的 route 首次解析原子写入 epoch=1；只改变无关 global config_version 时下一次调用继续且 qualification 仍有效。改变 exact provider/model/API-base/technical config 时，同 Run、下一 Run 和 resume 的下一次调用均在 dispatch 前进入 `waiting_route_rebind`，stub provider 未收到请求；route-change descriptor/GET 的 `provider_id/model_name/api_base_fingerprint` 必须与最终 binding 一致。未 qualified route 或过期 fingerprint 不可 rebind；用户确认可读身份与 fingerprint、重新 qualification 后生成 epoch+1，恢复调用的 ModelReceipt 引用新 epoch。
- route drift 时 custom provider `stream()` 返回 deferred；每次 Harness resume 只触发一次 `fetchDeferred()`，未 rebind 返回同 handle pending、rebind 后才通过 Python 发起原 generation provider effect并 ready；abort 调用 `cancelDeferred()`。operation/attempt/logical-call identity 不变，未 rebind 的 stub provider 调用数为 0。
- usage terminal event、finish_reason->stopReason、GeneratorExit/CancelledError 取消审计分别有单测。

### 11.5 Completion

- 模型文本声称完成但无 Receipt：Run 非 succeeded。
- ToolReceipt failed/rejected：CompletionReceipt 不合格。
- revision 已提交但 validator receipt 缺失：CompletionReceipt 不合格。
- revision 合格且未 Apply/未 publish：Authoring completion 合格。
- 重复 completion verify 返回同一/等价 Receipt，不产生第二业务副作用。
- 第一次 verify 签发 `qualified=false` 后修复缺口并用新 verification id 再验证，第二次可签发唯一合格 Receipt 并使 Run succeeded；两份 Receipt 均可查询，domain revision/effect 计数不变。同一 verification id 不同 request hash 必须冲突。
- 两个不同 verification id 并发满足资格时最终只有一份 qualified Receipt，两方返回同一 qualifying ref，Run 只完成一次。

### 11.6 Event/reconnect

- Event seq 单调且唯一。
- 客户端从同一 cursor epoch 的任意 durable cursor reconnect，不丢语义事件、不重复当前投影结果；epoch 变化时必须丢弃旧 cursor 并取 snapshot。
- SSE 断开不取消 Run。
- token delta 丢失后 snapshot 仍包含完整 committed message。
- projection rebuild 后 current snapshot/operation index 与 canonical stores 一致，cursor epoch 递增；不要求重造已不存在的历史事件流。

### 11.7 Context limit

- Python stub 分别模拟 context-limit HTTP error、provider error code 与 terminal finish reason：custom provider 均产出 `stopReason=error/error_code=agent_context_overflow_v1`；在 `compaction.enabled=false + retry.enabled=false` 下 R3 经 failure drain 进入 failed，零 Python/Pi retry、零后续 provider call、零 R8/R9 state。
- genuine output-token cap 与无 context 证据的模糊 `length` 保持 `length`，不被误判为 context overflow。
- context error 的 ModelReceipt/attempt audit 保留真实 provider error class 与 stable public code；错误正文安全化，不泄露 prompt/provider credential。

### 11.8 现有回归

- forbidden model tests
- registry runtime tests
- general authoring host validator/session tests
- 新增 chat stream tests（当前仓库不存在专门套件）：terminal receipt、usage、finish reason、GeneratorExit/CancelledError、audit failure
- database initialization tests
- 新增 local stack doctor/start/status/stop smoke tests（当前仓库不存在对应自动化套件）

只运行与变更风险相关的完整套件；不得把“计划运行”描述为“已经通过”。

## 12. 实施分期、文件范围和每期 Gate

### Phase 0：隔离、fork 和契约冻结

**输出**

- 独立 worktree/branch。
- 本地受控 Pi fork、基线 tag、patch policy。
- fork MiniMax provider/endpoint/env-key 删除 patch 与制品扫描。
- `contracts/agent-runtime/v1/*` 与 golden corpus。
- 在最高优先级架构文档追加“目标架构（设计中，尚未实现）”，保留当前 LangGraph 现状描述。
- `agent-runtime` 编译、lint、health skeleton。

**文件范围**

- 新增 `agent-runtime/**`
- 新增 `contracts/agent-runtime/v1/**`
- 修改 `00_READ_FIRST_FOR_CODER_CLAUDE.md`
- 修改 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`
- 修改 `backend/pyproject.toml`（锁定 `jsonschema` + RFC 8785/JCS 实现）及离线依赖清单；`agent-runtime/package-lock.json` 锁定 Ajv + Node JCS 实现
- 必要时修改 `.gitignore`

**Gate**

- 用户确认 fork namespace/本地策略。
- Node 构建通过。
- Python 使用锁定的 `jsonschema`/JCS 依赖、Node 使用锁定 Ajv/JCS 依赖；两端对 golden contracts 与 canonical bytes/hash 判定一致。Python 离线 wheels 和 Node lockfile 进入交付依赖清单。
- 文档清楚区分“当前架构”和“未验证目标”，不把目标写成事实。
- fork/Node/Python 三层 MiniMax Gate 全部通过。

### Phase 0A：Harness feasibility spike

**状态：已完成；独立 Claude closure-only `APPROVE`，无 P0/P1 blocker。Phase 0A 通过只允许修订/申请 Phase 1，不自动授权实现。**

**输出**

- `harness.md` Part 1-5/8-9 与 0.84.1 shipped harness 的逐项差异、旧文件删除清单和 registered consumer map。
- Slice 1/2、R1-R7 -> Phase 1/2 的依赖与测试映射；JSONL/SQLite package 的 build 处置清单。
- §9.0 的可丢弃目标 Storage/Memory/R1-R2 prototype、PostgreSQL atomic fenced transaction prototype、R4 三阶段实际 diff。
- `op.meta + op.state + fact.custom` carrier 与 intent/effect/settlement crash proof；`audit_call_id -> AssistantMessage.responseId -> settled response entry` 的 ModelReceipt 原子 carrier proof；明确证明不需要第二 program counter/journal，也不向 usage details 注入 application 字段。
- 实际修改文件/行数、open questions、Phase 1/2 工期和 patch 边界重估。
- 权威产物为 §9.0 列出的 feasibility report、机器可读 consumer map 和 Claude closure review。

**Gate**

- §9.0 spike Gate 已全部 PASS，canonical plan 的阶段边界修订也已在第三轮全新 Claude 上下文评审中 `APPROVE`；现在只剩用户明确授权，才可进入 Phase 1。
- 不通过立即停止本 Plan，向用户报告，不自动自研替代 Runtime。

### Phase 1：Harness target foundation + R1 Runtime shell + PostgreSQL Storage

**输出**

- 在 fork 完整交付 `harness.md` Slice 1 type/public surface；按规范删除旧 `packages/agent/src/harness/**` 与旧 tests，并修完 Phase 0A 登记的 consumers。
- 完整交付 Slice 2 SessionTree/Memory/branch/context/fact/usage/stats/storageVersion 与新共享 conformance。
- 完整交付 `harness.md` R1 Runtime shell：lane/settings mutation、total-state validation、CAS tokens、snapshot/Effects、manual scheduler/gate、hook/event primitives、五 register + bounded hydration restore、identity resolution、fault/close；coding-agent server 构造真实 R1 `AgentHarness`，不是兼容空壳。
- 按 §4.3 从 Phase 1 Pi fork local commit 构建 `0.84.1-yxdp.2` 三包离线集合，生成 dry-run 清单、manifest/hashes、SBOM、全文件禁用 marker 扫描和断网安装证据；yxdp `agent-runtime` 精确重 pin `.2`。
- 按 §4.3 登记的 manifest follow-set 将 8 个非 private workspace package version 与全部保留 internal pins 同步到 `.2`；只做 version/pin/lock 跟随，不扩大实际三包交付集合。
- yxdp Node-owned migrations 与目标 PostgreSQL `Storage/SessionRepo`，实现 entries/registers/usage、parent-linked recursive branch query、stats projection、operation/event projection 表结构与 extension hooks、writer lease/fence；真实 Run carrier/projector/finalizer 在 Phase 3。
- §11.1 Phase 1 的 Memory + PostgreSQL Storage/Session contract，以及 PostgreSQL 专属并发/租约/结构投影套件。
- 保持 root clean 的提交顺序：先并存新增 Slice 1 types/helper 新路径；再新增 Slice 2/Memory/R1 并关闭 conformance/server construction；随后一次性切换 public exports 与 46 direct consumers、删除旧 Harness/JSONL/SQLite path 并更新 build/release/lock；最后新增 PostgreSQL backend 并跑共享 conformance。

**Gate**

- Slice 1/2/R1 focused tests 与 Memory/PostgreSQL 同一目标 conformance 全通过；fork/branch/context/stats/R1 scheduler/restore 不是空壳。
- `Storage.commit()` 的三 store writes 和 projections all-or-none；两个并发 writer 只有一个可写，旧 fence 的每种写操作均失败。
- 删除 Phase 1 stats/合成 projections 后，能从 canonical stores 重建相同 current fixture snapshot，且 branch query 继续从 canonical parent links 得到同一结果；本期要求 R1 restore/action inventory，不要求 R2-R7 generation/tool/deferred states 或 Phase 3 历史 Run lookup。
- Phase 0A 登记的 46 个 symbol-resolved direct consumers 全部按逐包 disposition 迁移/删除，并完成 92 个 old-path files / 20,025 LOC 处置清单；built-in tool public behavior 与保留的 CLI/server tests 不变，根 `npm run check`、shrinkwrap/install-lock 检查与登记回归清洁通过；不以 compile placeholder、skip/quarantine 造绿。
- R1 state/action/seq-token/scheduler/hooks/events/gate/restore/identity/fault/close focused tests 全部通过；parked 零 effect，restore 不读 history，coding-agent server construction 使用真实 R1 value。
- `third_party/pi/0.84.1-yxdp.2/` 三包与 manifest exact fork commit/hash 一致；`agent-runtime` package/lock 只指向该目录，目标 PostgreSQL backend/shared conformance 从 `.2` 实际编译运行；三包 dry-run、解包全文件扫描、SBOM、断网 `npm ci`/build/check 全 PASS。保留 `.1` 只作审计基线，不得解析为 active dependency。
- 8 个非 private workspace manifests version 均为 `.2`，所有未删除 workspace 的 internal dependency/devDependency pins 均精确为 `.2`；root lock、coding-agent shrinkwrap/install-lock checks 全 PASS。仅 agent/ai/telemetry 产生 tarball，其余 workspace package 未 pack/发布/进入 yxdp lock。
- 产品不依赖 S1 JSONL/S2 SQLite；若根构建强制要求实施它们，停止并带新成本回到用户确认。

### Phase 2：Harness Runtime R2-R7（仅在 Phase 1 closure 后）

**状态：已完成。** 实现、制品与验证均已本地提交；首次 Claude review 的两项 P1 与首次 Codex closure 的两项 P1 均已关闭，最终全新 Codex closure-only 复审 `APPROVE`。第二次 Claude closure 因会话额度未返回结论，不将其记为通过。

**输出**

- 在 Phase 1 已关闭的 R1 shell 上，按 R2→R7 完整实现 §9.1 focused slices，使用 deterministic synthetic model/tool/deferred-route fixtures，不接 Python Gateway 或真实业务 effect。
- R2-R7 的 generation/tool effect sandwich、restore/queue/config/abort/close/failure drain/deferred redemption tests，并持续回归 R1 total-state/manual scheduler/restore invariants。
- R4 `agent-loop.ts` 三阶段抽取并保持既有 provider/tool/telemetry compatibility；R7 deferred handle 在 rebind 前零 provider effect，redeem 后继续同一 operation/generation identity。
- yxdp Node manual-drive adapter 调用 fork package，以 `op.meta/op.state/fact.custom` 接入 run/Grant refs，不创建 control journal。

**Gate**

- Slice 1/2/R1-R7 累积 focused tests、root `npm run check`（含 `tsgo --noEmit`）与保留的 Pi loop/provider/telemetry 回归全部通过；不允许 skip/quarantine。
- no-tool、generation recovery、ToolBatch batch-AND、safe/never replay、queues/config/writes、abort/close/failure drain、R7 deferred redemption 的每个指定状态 reopen 均得到唯一 next action。
- §11.1 Phase 2 runtime restore 层通过：generation/tool/deferred 每个 total state 只做 bounded register/direct-ref lookup，不折叠 history；intent/settlement 每个 crash prefix 的 next action 唯一。
- product profile 的 `compaction.enabled=false/retry.enabled=false` synthetic context-error test 经 R3 failure drain 终止，零 retry、零 R8/R9 action；genuine `length` 保持原 R1-R7 语义。
- prompt acceptance/manual start/runToCompletion/abort 在 synthetic stream 上真实 drive/cancel；crash recovery 保持 operation/run/attempt/logical-call/result-entry ids。
- R4 前后低层 Agent loop 兼容测试相同，fork diff 未越过停止条件；不保留待删除 scaffold 的 NotImplemented 测试作为 V1 契约。
- 不存在第二 control journal/program counter；产品未暴露 R8-R12 或 S1-S4 不影响本期完整 R1-R7 Gate。

### Phase 3：Python Model Gateway + yxdp custom provider

**状态：已完成；最终全新无上下文 Claude closure-only `APPROVE`，无 P0/P1 blocker。** Phase 3 没有修改 Pi fork；继续精确使用 Phase 2 `c68b0a28b` / `0.84.1-yxdp.4`。没有 CompletionReceipt 的自然 Pi stop 被 finalizer 固定映射为失败，绝不升级为产品成功。两轮 closure remediation 已关闭生产 reconciler/durable recovery source、并发 provisioning 原子幂等、recovery readiness 死锁和 resume Grant supersede 后原请求重放四项问题；29/29 Python focused tests、60/60 exact Node checks 与 26/3/4 contract corpus 通过。

**输出**

- Python-owned `agent_session_bindings`、`agent_run_bindings`、`capability_grants` 的 table declaration/idempotent migration，以及 §5.2.1/§5.2.2 provisioning/reconciler service。
- Node service-authenticated session/run lookup 与幂等 `prepare -> activate -> start` 支持；prepare 按 §8.1 持久化 initial entries、op/lane registers 与绑定 refs 但不 execute action，start 使用 Phase 2 Harness。
- `yxdp.run-binding.v1/yxdp.run-terminal.v1` custom entry schemas、pending-write dedupe、operation-index projector 与 terminal finalizer；下一 Operation/public terminal ack 均受 finalizer gate。
- CapabilityGrant service。
- internal model SSE endpoint。
- yxdp Node `createProvider/Models` adapter，完整实现 `stream/streamSimple/fetchDeferred/cancelDeferred`，只注册唯一 synthetic identity。
- ModelReceipt 与 Registry audit link；custom provider 把 `audit_call_id` 映射为 `AssistantMessage.responseId`，settled response entry 回读同一 ref，usage row 不含 application-injected details。
- Python-owned `agent_model_route_bindings` 与 existing `llm_call_audit` source-kind constraint/retention migration。
- model cancel/error tests。
- 新增 `backend/app/services/authoring_model_governance.py`，并修改 `backend/app/services/general_authoring_session_service.py`、`backend/app/services/general_authoring_service.py` 让旧路径 import 同一 qualification/provenance 实现；不得改变 frozen manual suite 语义。
- 修改 `backend/app/llm/chat_stream.py`、`backend/app/llm/registry_runtime.py`、`backend/app/llm/client.py`、`backend/app/services/llm_registry_service.py`、`backend/app/core/database_pg.py`，完成 §8.3 的共享 exact assertion/resolver、Session 级 route binding、固定 source_kind、constraint/retention migration、mock gate 和 terminal 语义。
- 施工前按 §4.1 重新读取 `database_pg.py` 的 `llm_call_audit` declaration/constraints/`_migrations` 与 `llm_registry_service.py` 的 resolver/retention 区；以实施基线为准合并相邻 vision-route 变更，不照抄历史行号。

**Gate**

- Node 无 provider secret。
- MiniMax 禁令、Registry route、per-attempt audit 全部生效。
- malformed stream、audit failure、provider timeout fail closed。
- Python exact Gateway 的 context-limit 三通道分类、stable error code、零 provider retry/后续调用，以及 genuine output `length` 负向对照全部通过。
- Phase 2 Harness 真实 start/drive 下，模型流取消产生稳定 terminal state。
- source_kind、usage、stopReason、取消审计和 synthetic model identity 的独立测试全部通过；每个 settled generation 的 `AssistantMessage.responseId` 等于对应 Python `audit_call_id`，usage row 没有 application-injected details。
- exact route 无 fallback、旧/新 qualification fixture 平价、同 Session 并发首次 binding、无关 config-version 变更、同 Run/下一 Run/resume 的真实 route 漂移、R7 deferred handle、显式 rebind epoch 和 mock=true 拒绝测试全部通过。
- Phase 3 只交付并通过 provisioning/start prefixes 1A-1D 的共享 fixture：重复 request id/hash 只有一个 run 与最终一个 durable operation/attempt/binding entry。活跃 provisioning/start lease、第一次 reachable 404、Node lookup timeout/5xx/不可达均保持现状；1A/1B 外部状态不可区分，均由同一 bounded re-prepare 算法处理，hook 可重跑但最终只有一个 durable operation。测试分别证明“Node 恢复后在总计三次 dispatch 预算内成功则激活同一 run/request/hash/grant”和“每次均在 acceptance 前退出，预算耗尽且最后一次后的新双 reachable 404 成立才 failed”；不得按 hook 是否曾在内存返回分流。1C 补齐 carriers并激活；1D 取得 start lease并继续同一 operation/attempt；active binding 永不被改为 failed/重建。正常慢 prepare/start 对照通过；不存在或不匹配的 `run_id/session_id/operation_id/attempt_id/hash/grant_id` 在 provider dispatch 前拒绝，Python 测试证明未读取 Node product projections。
- §11.1 Phase 3 projection 层通过：open/terminal RunLookup 与 event cursor 使用真实 carriers；删除 operation/event projections 后可从 canonical entries/registers/usage 重建，9B finalization gap 可恢复且旧 cursor epoch 正确失效。
- resume-authorization 的 parent->child 原子旋转、幂等、scope/expiry 单调收窄、expired/revoked 拒绝与 token 不持久化测试全部通过。

### Phase 4：Tool/Receipt 与内部事务探针

**输出**

- Python Tool Gateway。
- `domain_tool_invocations`、`domain_tool_receipts`、`domain_outbox`、test-only `agent_effect_probes` 的 Python table declaration/idempotent migration 与 ToolInvocation/ToolReceipt/Outbox/probe service。
- `completion_receipts` 的 Python table declaration/idempotent migration、`agent_completion_service.py` 与 `POST /internal/agent-runtime/v1/completions/verify` 通用幂等基础设施。
- test-only `effect_probe/effect_probe_v1` Session binding、Grant scope、write tool 与 Completion verifier；它们共用 gate，非测试配置在任何表写入前拒绝。
- §7.4 真实 PostgreSQL probe resource；write tool 固定 `termination_eligible=true`，必须 `tool_batch_size=1/tool_batch_index=0`，业务更新、ToolReceipt、Outbox 同事务，Completion verifier 只读核验后才允许 Node 结算 `terminate=true`。
- 复用 Phase 3 的 1A-1D fixture，追加 Tool/Receipt/Completion/terminal-finalization positions 2-12（含 9A/9B、10A/10B），组成 §11.2 共 17 个自动化 prefixes；不得重造另一套 provisioning harness。

**说明**

事务探针只用于提前暴露协议错误，不作为最终架构验收。Authoring 纵切通过后删除 probe product surface，可保留测试 fixture。

**Gate**

- 1A/1B 共用 bounded re-prepare oracle：预算内恢复时激活同一 run/request/hash/grant 且唯一 durable operation/attempt；三次 acceptance 前退出并在最后一次之后形成新的双 reachable 404 才 failed、零 business effect，binding service 返回稳定 failure。1C 修复同一 carriers，1D 继续同一 start。positions 2、4-9B、11 在未过期 child resume Grant 下与 uninterrupted run 一致；position 3 按 §11.2 实施勘误稳定 failed、只有一次模型请求且零工具/业务 effect；9B 必须补齐唯一 terminal entry 后才发 product succeeded。10A 与同 cancel 时点的无 committed effect oracle 一致；10B 不重跑工具，保留 synthetic `interrupted`，run-terminal/public `run.cancelled` 同时携带 `cancelled_with_committed_effect=true`、唯一 Receipt/business refs，产品终态为 cancelled 且零重复 effect。position 12 以独占 batch 的 eligible probe ToolReceipt 和 `effect_probe_v1` CompletionReceipt 进入受限 `reconciling`，只对账既有 Receipt/Completion并结算预留 result 后达到相同 succeeded。任何 sibling/pending call、Completion 不合格或所需新 effect 稳定停在 `waiting_authorization`；wrong user/department/probe id、非测试配置、revoked 负向变体均在业务写前稳定拒绝。Phase 5 public adapter 另测 `agent_run_provisioning_failed -> HTTP 409` 映射。
- 重复 invocation 零重复 effect。
- replay=never unknown 进入 suspended_manual。

### Phase 5：真实 Authoring revision 纵切

**状态：已完成；最终全新上下文 Codex closure-only `APPROVE`，无未闭合 P0/P1。** Phase 5 没有修改 Pi fork；79/79 exact Node、56/56 Python focused、72/72 model policy 与 32/3/4 contract corpus 全部通过。复审发现的稳定时间戳/Grant replay、Node 环境隔离、严格时间戳校验、精确离线工具链、无嵌套 npm 与完整环境键白名单问题均已关闭。

#### Phase 5 授权实施勘误（2026-08-15）

本节是本轮用户确认后的冻结实施契约；与前文 Phase 5 的概括不一致时，以本节为准。它只修订内部契约，不授权产品入口切换、UI、Apply/Publish、外部业务操作调用、Pi fork 修改或 release。

- 新路径仅在 Python `AGENT_RUNTIME_EXPERIMENTAL_AUTHORING_ENABLED=false` 默认关闭的开关下存在，并继续与全局 runtime 开关做 AND；它门控 experimental create/session、authoring binding、full/receipt readiness、invoke/receipt/completion，不影响 legacy Redis Authoring 或 probe。Node 不读取该环境变量。
- Authoring 真相为 PostgreSQL `authoring_drafts` 与 immutable `authoring_draft_revisions`。draft 必须具有 `owner_department_id NOT NULL`；revision 只允许 `validation_status='qualified'`。authoritative `content_hash` 是完整 canonical snapshot 的 JCS SHA-256；现有 `normalize_snapshot/snapshot_hash/build_diff` 仍只是 UI 有损投影、展示 hash/diff，禁止回写 truth。
- revision 0 candidate 顶层只接受 `object_type/display_name/description/skill_spec/environment_requirements`。host 注入 `schema_version` 后构造 `GeneralAuthoringModelDraft`，使用 `model_dump(mode="json", exclude_none=True)` 并显式保留上述五个顶层字段；不得引入 `schema_version/workflow_spec/resources`。完整 `skill_spec` 默认值（含 `external_operations`）必须进入 truth。JCS 只规范 object key；数组顺序保留，重排数组产生不同 hash。
- 工具名固定为 `authoring.draft.get`、`authoring.draft.revise`，只能访问 Session/Grant 绑定的唯一 draft，并同时校验 owner user 与 department；不提供枚举。`base_revision` 精确为 `{revision: integer >= 0, content_hash: 64 位小写十六进制}` 且拒绝额外字段。revise 在 `SELECT FOR UPDATE` 下同时 CAS revision/hash，成功 revision 必须为 base+1。
- `set_skill_identity` 的共享 schema/validator 只能抽取复用，旧 loop 的 unknown/missing 行为和 `str(value).strip()` 类型强制保持不变；新 Pi JSON Schema 要求字符串。良构输入的结论必须逐项相同，畸形类型由旧路径保持原行为、新路径在 schema 层拒绝。
- 同一 draft 只能有一个 provisioning/active Authoring session。显式幂等 migration 建立精确索引 `uq_agent_authoring_active_session_per_draft`，唯一键 `(resource_kind, resource_id, runtime_profile)`，predicate 为 `resource_kind='authoring_draft' AND runtime_profile='authoring_revision_v1' AND state IN ('provisioning','active')`。同一 request/session 幂等返回；其他 active session 稳定失败 `agent_authoring_session_already_active`。
- revise 成功时 invocation、immutable revision、draft current pointer、succeeded/effect_committed Receipt 与 outbox 必须在一个外层事务提交。确定性 host 拒绝使用业务 savepoint 回滚 candidate 写入，但提交 invocation + rejected Receipt；revision/pointer/outbox 均为零。只有 succeeded + effect_committed Receipt 可置 `termination_eligible=true`，rejected/cancelled/failed 必须为 false。
- 新 service-auth truth lookup 为 `GET /internal/agent-runtime/v1/sessions/{session_id}/execution-profile`，对存在的 provisioning/active/failed/revoked binding 精确返回 `session_id/runtime_profile/binding_state`，缺失 404；它不是 auth gate。Node 将 lookup purpose 分为 materialize_or_run（只允许 provisioning/active）和 cancel/rebuild（允许所有现存状态，但 failed/revoked 不得创建 runtime/effect）。
- `/ready` 与 `/receipt-recovery-ready` 必须接收 enum `runtime_profile` query；`/recovery-ready` 保持无 profile。full readiness 的公共条件为全局 runtime、真实 LLM、Grant/envelope key 解析与连续性、audit constraint、prepare table、generic binding/invocation/receipt/outbox/completion tables，以及精确 qualified `general_capability_authoring_v1` route；probe 与 authoring 再分别检查自己的产品开关和业务表/索引。receipt-only 不检查 model/route/key continuity，只检查全局、generic tables、profile flag/business tables。recovery-ready 只检查全局、DB、audit constraint、prepare-envelope table，不依赖模型、路由、key continuity、产品 flag 或 profile business tables。
- Node runtime profile policy 固定：`effect_probe_v1` 仅允许 `effect_probe.increment`，terminal tool/Completion kind 均为 probe；`authoring_revision_v1` 仅允许 `authoring.draft.get/revise`，terminal tool 为 revise、Completion kind 为 authoring，prompt 明确禁止 Apply/Publish/外部操作。`RuntimeSession`、resolved cache 与 in-flight cache 都携带并严格比较 runtime profile，create-upgrade 递归必须沿用相同 profile。
- create/prepare/start/cancel/rebuild 的 profile lookup 与 readiness 时点按冻结调用矩阵实现：prepared 的 prepare 仍先校验 profile/state 但不再做 full readiness/ensure；start terminal 直接返回，非 terminal 才 lookup；authorization_denied 跳过 full readiness但仍 ensure；cancel/rebuild 对 failed/revoked 只做无 effect 的幂等清理/重建，不初始化新 runtime。projection-only lookup/run/events 不查询 profile。
- receipt reconciliation 泛化为 profile policy：receipt lookup 仍只接 service-auth + invocation/run/attempt，由 Python 单查询 invocation→run binding→session binding 推导 resource/profile，不接受客户端提供这些身份。registry 只允许 `(effect_probe,effect_probe_v1)` 与 `(authoring_draft,authoring_revision_v1)`。只有精确 terminal tool、succeeded/effect_committed/eligible Receipt 才请求匹配 kind 的 Completion；qualified 才结算成功，否则稳定 `waiting_authorization`，不得产生新 effect。
- `authoring_revision_v1` Completion 必须证明独占 batch 中唯一 revise Receipt、其 committed revision 的 `source_invocation_id` 匹配、validation/business refs 匹配，并且 applied/published 仍为 null。崩溃位置 12 验收为：revision+Receipt 已提交、Grant 已过期、Node 尚未 settlement；重启后零新模型/工具/业务 effect，仅对账既有 Receipt/Completion，最终唯一 succeeded。
- 当前外部操作 fixture 只使用确定性本机 loopback health stub、测试 managed connection 与真实 `check_connection`，必须证明 active/success/revision 相等；不得调用业务 operation，且只清理自己创建的 fixture。使用已有含 department 的非管理员用户；不存在时停止，不修改用户数据。
- 契约 schema/golden corpus 必须同步更新 TypeScript `CONTRACT_FILES`、Python `SCHEMA_FILES` 与 backend glob consumer，并新增测试证明目录 `*.schema.json` 集合与两个硬编码列表完全一致。
- Phase 5 仍是 hidden experimental。Grant TTL 固定 15 分钟，只有未过期 Grant 可 rotate/resume。Session retention 未解决前不得开放产品入口。
- public run 首次创建固定签发 15 分钟 Grant；请求必须显式携带稳定的 `message_timestamp_ms`，使完整 `initial_messages` 在同一 `prepare_request_id` 重放时保持相同。expiry 不属于 prepare request hash，必须复用已签发 Grant 的 durable expiry，不能以重试时的新时钟延长 TTL，也不能因此制造幂等冲突。

**输出**

- PostgreSQL immutable draft aggregate。
- authenticated create-draft endpoint；revision 0 使用完整 qualified skill snapshot 并与 draft 原子创建。
- 修改 `backend/app/core/database_pg.py` 声明/初始化 Phase 5 剩余的 `authoring_drafts`、`authoring_draft_revisions`；Phase 4 已建立的 `domain_tool_invocations/domain_tool_receipts/domain_outbox/completion_receipts` 只复用，不重复迁移。
- 施工前按 §4.1 重新读取已合并的 constraints 与 `_migrations`，Phase 5 只追加剩余 Python-owned tables，不重复或覆盖 Phase 3 的 route binding/source-kind migration。
- `draft.get` / `draft.revise` 工具。
- 按 Skill Creation Protocol 确认后，将 `set_skill_identity` command schema/validator 抽到共享 Authoring governance 模块；旧 `general_authoring_agent_service.py` 与新 revision service 共同 import，fixture 逐项平价。
- 复用 Phase 3 已交付的 Session/Run/model bindings 与 CapabilityGrant；新增 Authoring governance parity adapter，不重复创建归属或 exact-route 基础设施。
- host validation，并在 Phase 4 通用 Completion service 中注册 `authoring_revision_v1` verifier；不创建第二套 CompletionReceipt 基础设施。
- 最小 FastAPI public experimental adapter。
- CLI validation/reconnect client；不包含前端 UI。
- 端到端脱敏验证包。

**Gate**

- 第 1.2 节全部条件通过。
- revision 0 基线自身通过现有 host validator，含完整 `skill_spec`；相同 create request/hash 幂等、不同 hash 冲突，不合格 candidate 不创建 draft。
- 含 `skill_spec.external_operations` 的完整 fixture 从 revision 0 到 identity-only revision 1 字段和值不丢失；`content_hash` 覆盖完整 snapshot，而 `editable_projection_hash/build_diff` 的有损投影不能回写 truth。
- 未 Apply、未 publish 被数据库和 API 证据证明。
- Redis legacy path 没有双写。
- 新旧 Authoring path 对同一 candidate fixtures 的 validator 结论一致；route qualification/stability/readiness 的负向测试通过。
- Session retention 策略已与现有 Chat retention 对齐或由用户明确批准；否则不开放产品入口。
- 用户确认是否进入产品迁移。

### Phase 6：Default Agent 首个切换（不属于本 Plan 自动执行范围）

仅在 Phase 5 用户再次确认且 §13.4 生产部署项完成后启动。新增短期 kill switch，按新建 session 选择 runtime；单个 session 终生绑定一个 runtime，不跨 runtime resume。切换验证后删除旧 Default Agent 控制循环；保留有价值的 Python domain/tool enforcement。

## 13. Local stack、部署和运行

### 13.1 本地开发

Phase 0-4 使用独立命令启动 Node，不修改 canonical local stack。Phase 5 进入 API E2E 前才修改：

- `scripts/dev/start-local-stack.sh`
- `scripts/dev/status-local-stack.sh`
- `scripts/dev/stop-local-stack.sh`
- `scripts/dev/doctor-local-stack.sh`

新增 Node PID/log 到 `storage/dev-processes/`，保持现有脚本为唯一全栈入口。启动顺序冻结为：PostgreSQL/Redis/Qdrant -> Python backend 完成 `init_db()` 且 health -> Node 执行自身 migrations 并 ready -> workers -> frontend。Python init 失败或 Node migration 失败都 fail closed；status 必须分别证明 Python 和 Node health/readiness。

### 13.2 配置

新增配置必须 fail closed：

```text
AGENT_RUNTIME_ENABLED=false
AGENT_RUNTIME_INTERNAL_URL=http://127.0.0.1:<port>
AGENT_RUNTIME_SERVICE_TOKEN=<32+ random bytes>
AGENT_RUNTIME_GRANT_DERIVATION_KEY=<Python-only 32+ random bytes>
AGENT_RUNTIME_PG_DSN=<defaults to existing PG_DSN only in local dev>
AGENT_RUNTIME_LEASE_TTL_MS=<validated bounded value>
AGENT_RUNTIME_LEASE_HEARTBEAT_MS=<less than TTL/2>
AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS=30000
AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS=3
AGENT_RUNTIME_START_TIMEOUT_MS=30000
AGENT_RUNTIME_RECONCILE_INTERVAL_MS=5000
AGENT_RUNTIME_PG_POOL_MAX=10
```

不新增模型 API key。Grant derivation key 只进入 Python secret/config，不进入 Node env、DB、日志、validation pack 或前端；`AGENT_RUNTIME_ENABLED=true` 时缺失/过短即 Python readiness=false。启动时若存在未过期/未撤销 Grant 的 `derivation_key_fingerprint` 与当前 key 不同，readiness=false 并报告 key continuity 冲突，不静默作废授权。Node 不读取现有 `LLM_API_KEY`、derivation key 或 Registry encrypted credentials。

Agent Runtime 的 Python Gateway readiness 还必须同时证明：`LLM_MOCK_MODE=false`、`llm_enabled=true`、Registry effective mode=`true`、exact task route 存在且 qualified、`ck_llm_call_audit_source_kind` 已包含 `agent_runtime_run`。任一条件不成立时 readiness=false；调用 endpoint 返回稳定治理错误，不降级到 mock 文本、generic/default route 或 env settings。

`AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS` 与 `AGENT_RUNTIME_START_TIMEOUT_MS` 均允许 5,000-300,000；internal create/prepare/start HTTP deadline 不得超过对应值，活跃 handler 每 `对应 timeout/3` 以内续租。`AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS` 在 V1 固定为 3，其他值启动失败，避免不同实例使用不同 failure oracle。`AGENT_RUNTIME_RECONCILE_INTERVAL_MS` 允许 1,000 到两类 timeout 较小值的三分之一。非法值启动失败。`AGENT_RUNTIME_PG_POOL_MAX` 默认 10，允许范围 2-20；非法值启动失败。Phase 5 本机容量测试必须在该上限内完成且证明没有连接耗尽。若与现有 PostgreSQL `max_connections` 和全部 backend/workers 池预算合计超过安全余量，产品切换阻断并重新做容量预算。

### 13.3 Rollout 与 rollback

- V1 前五期不切换现有产品入口，回滚是停止 Node/关闭 feature flag，不影响旧路径。
- Phase 5 experimental route 独立，不双写旧 route。
- Default Agent 迁移另设 `legacy | pi_v1` 短期 kill switch，只作用于新 session。
- 已开始的 Pi session 不回退到 legacy；要么 drain/resume，要么明确 cancel/suspend。
- 数据库 migration 采用 expand-first；回滚代码不删除新表。Drop table/旧表删除必须另行批准。

### 13.4 生产/离线部署（Later，Phase 6 硬前置）

V1 Phase 0-5 只证明本地脱敏纵切，不等于生产就绪。Default Agent 产品切换前必须另行批准并完成：

- Node runtime production image 与非 root 运行用户；
- `docker-compose.prod.yml` 新 service、healthcheck、依赖与资源限制；
- nginx/内部网络规则，确保 Node/internal gateway 不公开；
- 院内离线依赖包、SBOM、Pi fork 制品与 SHA256 校验；
- 生产 startup/stop/backup/restore/runbook；
- 部署验证脚本与回滚演练；
- 连接池、CPU/RSS、并发与 retention 的生产目标。

本节未完成前不得进入 Phase 6，不得把本机基线描述为可院内部署。

## 14. 可观测性、容量和安全验收

### 14.1 Metrics

- active sessions/runs
- run duration and terminal outcome
- model calls/retries/errors/audit failures
- tool invocation status and reconciliation count
- suspended/suspended_manual count
- lease acquire/renew/lost/takeover
- event lag and reconnect count
- duplicate invocation hits and args-hash conflicts
- completion qualification failures by code
- grant resume rotations/rejections and `agent_grant_rederivation_mismatch` count

### 14.2 Logs/trace

- 统一关联：`session_id`、`run_id`、`attempt_id`、`invocation_id`、`logical_call_id`、receipt ref。
- 日志只记录 id、状态、耗时、错误码；正文和 secrets 默认不记。
- FastAPI -> Node -> Python 使用 W3C trace context 或当前项目已有 trace 机制；若项目无统一 tracing，V1 至少使用结构化 correlation ids，不为此引入独立 tracing 服务。

### 14.3 容量 Gate

V1 不承诺生产 SLA，但在产品切换前必须完成一轮本机基线：

- 20 个并发独立 session，包含模型 stub 和 read tool。
- 5 个并发 draft-write session，无 lease 冲突、无重复 revision。
- 10,000 durable semantic events 的 cursor 查询和 snapshot 重建。
- 记录 p50/p95、连接池占用、DB 锁等待、Node RSS；全部场景必须在 `AGENT_RUNTIME_PG_POOL_MAX=10` 内完成，任何错误、死锁、连接耗尽或跨过池上限都阻断切换。不预设未经业务容量确认的 latency SLA。

若实际医院部署容量要求高于该基线，另行冻结生产容量目标和压测计划。

### 14.4 Security Gate

- Node endpoint 不公开监听。
- service token/Grant token 不落日志和 Agent DB。
- runtime source/tarball/dist/lockfile 不含 MiniMax endpoint/key mapping/model marker，Node 启动拒绝 `MINIMAX_*` 环境变量。
- 无 Grant、过期、撤销、工具越权、资源越权全部 fail closed。
- crash resume child Grant 不得延长 parent expiry 或扩大 allowed_tools/max_effect/resource_scope；parent/Session/Run revoked 时返回 403；raw parent/child token 不进入 Node canonical/projection、Python/Node logs 或 validation pack。
- Agent 没有 bash、filesystem、network arbitrary tool。
- prompt injection 不能改变 Grant/Tool schema/Completion verifier。
- 依赖锁定、SBOM、license、npm audit 结果进入验证包；已知漏洞按可利用性评审，不能仅凭 audit 数量阻断或放行。

## 15. 文档、验证包与交付物

每期必须输出：

- 文件变更清单。
- 实际执行的测试命令与 exit code。
- 未执行测试及原因。
- Git diff scope。
- schema/migration 清单。
- 若触及 Pi provider surface：patched-generator hydrate 扫描结果、12 个 `packages/ai` 测试 fixture、coding-agent 与 README/docs 跟随项的 old -> replacement/coverage 映射。
- 任何 fork package 重打包（包括 Phase 1 只改 Harness）：8 个非 private workspace versions 与所有保留 internal pins 的 lockstep 清单、root/package/shrinkwrap/install-lock 生成结果、完整根 `build:offline`/`npm run check`、三个实际交付包的 `npm pack --dry-run` 文件清单、解包全文件扫描、manifest exact commit/SHA-256/SHA-512、SBOM/license、agent-runtime exact file pins、断网安装/构建结果。
- 风险和停止条件状态。

Phase 5 验证包：

```text
tasks/pi-agent-runtime-v1-validation-YYYY-MM-DD.json
tasks/pi-agent-runtime-v1-validation-YYYY-MM-DD.md
```

至少包含：commit、Pi fork commit/package hash、环境摘要、每个 crash case、对应 session/run/invocation/receipt/revision id、重复 effect 计数、CompletionReceipt、event replay hash、测试命令和结果。

## 16. 风险与停止条件

| 风险 | 触发证据 | 当前应对 | 停止条件 |
|---|---|---|---|
| Harness durable driver 尚未出货 | 实现必须越过公开 provider/R4 或无法形成 total next-action mapping | Phase 0A 已 PASS；Phase 1 关闭真实 R1 shell，Phase 2 关闭 R2-R7 | 任一 slice 反证 spike 结论、要求第二 program counter 或越过停止边界即停 |
| Target Storage 语义无法在 PostgreSQL 原子实现 | 三 store commit/fence 需双 writer、partial visibility 或第二 journal | Phase 0A transaction prototype + Memory/PG 同一 conformance | 无法保持公开 `Storage.commit(Transaction)` 与 bounded restore 即停 |
| Python model stream 不能给出完整 Receipt | audit id/usage/terminal 无法关联 | 扩展现有 chat_stream 可选 terminal event | 必须绕过 Registry/audit 即停 |
| Redis Authoring 无法原子对账 | Redis + PG 双系统产生 unknown state | 新 Pi path 使用 PG immutable revisions | 要求跨 Redis/PG 原子提交即停 |
| 外部系统无幂等/查询能力 | dispatch 后结果不可知 | replay=never + suspended_manual | 禁止自动重试；没有人工恢复流程不接入 |
| 新旧 runtime 双真相 | 同一 session/run 两边都写 | session 创建时永久绑定 runtime | 需要 dual-write 才能切换即停并重审 |
| Fork 升级成本失控 | 每次 upstream sync 大量冲突 | 小 patch、独立 PG adapter、固定基线 | 连续两次升级需重写核心即评估替代方案 |
| 医疗/业务权限被 Node 绕过 | Node 可直接写业务表或 provider | DB ownership + Python Gateway | 发现绕过即 P0，停止产品切换 |
| Session 归属或恢复授权断链 | public route 只能依赖过期 Grant 或 run_id 无法映射用户 | Python binding + service-auth reconciliation | 任何未绑定 session 可读/恢复即 P0 |
| Pi 交付物残留 MiniMax | endpoint/env key/provider registry 出现在源码或制品 | fork 删除 + startup/build/runtime gate | 扫描命中即停止，不发布制品 |

若连续三项实现动作不能让当前 Gate 更接近通过，停止编码并重新检查根因，不以补丁堆积推进。

## 17. Now / Later / Not needed

### Now

- 受控 Pi fork 与精确 pin。
- Harness feasibility spike 与 stop gate。
- JSON Schema contracts。
- Node service skeleton。
- Harness target Storage/Session/Memory + PostgreSQL backend + lease/fence。
- Python Model Gateway 与现有 Registry/audit/ban。
- Harness V1 必要子集。
- CapabilityGrant、ToolReceipt、CompletionReceipt。
- crash-recovery probe。
- PostgreSQL Authoring revision 真实纵切。
- 脱敏 E2E 验证包。

### Later（需再次确认）

- Default Agent 产品切换。
- 普通 Chat 作为低权限 profile。
- 前端 AgentEvent reducer、snapshot/reconnect UI 与 Chat 接线。
- Artifact orchestration。
- Clinical LangGraph domain job adapter。
- Authoring Apply、Method publish 工具。
- 自动 compaction、branch、多 lane、多 Agent、scheduled/background runs。
- 生产容量、HA、retention、backup/restore 演练。
- production image、compose、nginx、院内离线交付与 runbook。
- 删除旧 Agent loops、Redis draft truth、legacy tables/protocols。

### Not needed

- Pi CLI/TUI 进入产品。
- Pi JSONL/SQLite 作为产品 session truth。
- Pi Server/Protocol 作为 yxdp API。
- Pi 内置 bash/edit/write/read 权限模型。
- 把 Clinical LangGraph 或业务校验重写成 TypeScript。
- 历史 pre-production Agent session/run 协议兼容。
- 双写新旧 Agent runtime。

## 18. 粗略工作量与决策点

以下为**单工程师、硬 Gate 串行执行**的风险区间，不是承诺日期。Phase 0A 已用实测把 Phase 1/2 重新排期；Phase 0/0A 为已完成工作，不计入剩余区间：

| 阶段 | 预计工作量 | 决策点 |
|---|---:|---|
| Phase 0 | 已完成 | fork/contract/doc 已冻结，validation pack 已通过 |
| Phase 0A | 已完成 | Storage/manual hook/custom provider/PostgreSQL/R4/consumer clean path 已 PASS |
| Phase 1 | 已完成 | Slice 1/2、R1、Memory/PG conformance、direct-consumer/old-path clean 切换均已关闭 |
| Phase 2 | 已完成 | R2-R7、manual-drive adapter、不可变 `.4` 制品、离线安装与 closure-only Gate 均已关闭 |
| Phase 3 | 已完成 | Session/Run binding、Grant 恢复、Registry/audit/usage/stopReason/cancel 已闭环并获 closure `APPROVE` |
| Phase 4 | 已完成 | test-only resource、17 个 crash prefix、Receipt/Completion/cancelled committed-effect、生产恢复 owner 与 effect-free recovery readiness 均已闭环并获最终 closure `APPROVE` |
| Phase 5 | 已完成 | Authoring 治理平价与真实 revision 纵切已通过最终 fresh-context closure-only `APPROVE` |

Phase 1-5 已完成，不再计入剩余风险区间。Phase 5 最终 closure Gate 为 `APPROVE`。Phase 6 仍须按 §13.4 先关闭 Session retention 与生产/离线部署前置项，并重新取证、授权和估算。

## 19. 执行授权边界

本 Plan 完成 Claude 严格评审并达到“可执行”后，Codex 停止，等待用户确认。

用户确认 Plan 不自动授权以下动作：

- push/PR/merge/release/deploy
- 创建或推送外部 Pi fork
- 删除旧代码/旧表/旧数据
- 切换 Default Agent/Chat/Clinical 产品入口

Phase 0-5 已完成；Phase 5 最终 fresh-context closure-only 复审为 `APPROVE`。Phase 5 的本地隔离分支仍未提交。当前授权不包含 commit、push/PR/merge/release/deploy、切换产品入口或删除旧代码。任何超出本文件范围的基础设施、协议或产品迁移必须先解释必要性、成本和验收变化并获得确认。
