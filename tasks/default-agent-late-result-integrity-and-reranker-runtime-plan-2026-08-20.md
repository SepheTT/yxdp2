# Default Agent 晚到结果一致性与 Reranker 运行时闭环计划

日期：2026-08-20
状态：READY；Claude Opus closure-only 计划评审通过
当前分支：`main`
基线提交：`54b13270`

## 1. 唯一目标与完成条件

### 目标

修复已经在真实 Pi Chat 复现的一个闭环故障：`search_skill_kb` 超过 Agent 工具截止时间后仍继续执行并写入旧 Host 状态，导致重复检索、`current_round` 回退、receipt 身份误用和最终 generic failure；同时取得完整混合检索在实际 Agent worker 进程中的可解释 cold/warm 分段耗时。

### 完成条件

1. 工具 dispatch 在 deadline 后返回时，绝不能写入 succeeded receipt、evidence、finalizer facts 或旧 Host capability 快照。
2. 工具执行期间 Host `state_version/current_round` 已前进时，旧快照不能覆盖新状态；`current_round` 永不回退。
3. 普通 assistant 完成路径不再把 Session `leafId` 当作 tool `invocationId` 查询 receipt；只有 `terminated_tools` 路径才按真实工具结果身份对账。
4. 运行失败终端记录保存稳定、非敏感的原始错误码，例如 `agent_host_round_model_receipt_drift`，而不是只保存 `agent_runtime_drive_failed`。
5. `search_skill_kb` 持久化可区分 queue wait、dispatch、query embedding、gateway、reranker 与总耗时，并明确 `retrieval_mode/retrieval_status/reranker_applied/reranker_skipped_reason`；不得记录查询正文、密钥或患者内容。
6. 真正执行 Agent 工具的 ARQ worker 不在用户请求内首次加载 BGE reranker。启用 reranker 时，worker startup 完成同进程 load + 最小 scoring probe；未 ready 时交互检索显式跳过 reranker并标记降级，不得在请求内触发几十秒冷加载。
7. 本机 3000 端口用同一儿童流感问题完成真实验证：一次检索获得指南正确剂量证据，无近似重复检索，无 Host round 漂移，无 receipt 404，页面进入成功终态。
8. 不修改现有 8 秒 gateway 天花板、30 秒 Agent 工具天花板、实体排序权重或重试次数；是否调整这些参数只依据本轮 cold/warm 数据另行决策。

## 2. 已证事实与待证假设

### 已证事实

- `main` 已包含 Default Agent 8 秒绝对检索 deadline、语义失败词法降级、一次有界 embedding 重试、完整实体优先排序和 Pi 即时状态 UI；本轮不得重复实现。
- `agent_default_tool_spec_service._timeout_ms()` 对普通工具返回 30 秒。
- `execute_agent_runtime_tool_job_sync()` 只在 dispatch 前检查 `deadline_at`；dispatch 返回后未按真实当前时间复查，随后会持久化 Host 状态和 succeeded receipt。
- `persist_host_tool_states()` 在锁内重读 Host，但只合并部分 orchestration/counter 字段，随后整份写入传入的 capability；没有检查该 capability 读取时的 `state_version`。
- 真实运行中第一次检索约 48 秒；Agent 在 30 秒停止轮询并发起第二次检索；第一次随后仍写 succeeded。最终 Host `current_round=1`，但已有两条模型 receipt。
- `manual-drive-adapter.finalizeRun()` 对所有 outcome 都把 `last.leafId` 交给 receipt reconciler；真实运行中该 leaf 是 `yxdp.tool-accepted.v1` custom entry，而不是 invocation id，因此 receipt 查询 404。
- `persistFailedLaneResult()` 当前固定写入 `agent_runtime_drive_failed`，覆盖真实异常语义。
- `document_retrieval_gateway` 的 deadline 覆盖 gateway；`document_dual_layer_rag_service` 在 gateway 返回后同步调用 BGE reranker，reranker 不接收该 deadline。
- `reranker._get_reranker()` 是进程内 lazy load。部署时 `reranker_check --load-model` 是独立 CLI 进程，不能温热执行 Agent 工具的 ARQ worker。
- 第二次约 2 秒的执行是 lexical-only 降级路径，不能证明完整混合检索 warm 路径为 2 秒。

### 待证假设

- 第一次 48 秒的大头可能是 Agent worker 内的 reranker 冷加载或首次 scoring，但当前没有完整分段 trace，不能在测试前写成结论。
- worker 同进程预热后，完整混合 + warm reranker 是否能稳定落在当前 30 秒工具预算内，必须由真实 cold/warm 测试证明。

## 3. 范围

### Now

1. dispatch 后 deadline fence 与按 replay policy 处理晚到结果。
2. Host snapshot `state_version` fence，禁止旧 capability 覆盖。
3. `leafId/invocationId` 对账边界修复。
4. 失败终端保存安全的原始错误码。
5. 现有 retrieval/tool job 链路的分段耗时与降级标记。
6. 实际 ARQ worker 进程内 reranker startup warmup/readiness；请求内禁止冷加载。
7. 针对性单元、PostgreSQL 集成、Node runtime 测试和本机真实 Chat 验收。

### Later

- 根据真实 warm P95 决定是否调整 8 秒/30 秒预算。
- 若 warm scoring 本身仍不可接受，再讨论候选批次、独立 reranker 进程或服务。
- 近似查询 singleflight/缓存。
- 新的实体词权重或召回评测；本次结果已经命中正确表格，不能用它证明召回缺陷。

### Not needed

- 增加盲目重试次数或把工具 timeout 简单放大到 60 秒。
- 重装依赖、重建知识库索引、新增队列/服务或修改数据库 schema。
- 改动非 Pi Chat、case-review/MCP 的证据失败语义。

## 4. 实施设计

### 4.1 dispatch 后 deadline fence

文件：

- `backend/app/services/agent_default_tool_executor_service.py`
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`

设计：

1. 保留 `now` 作为 claim 时钟；新增可注入的 completion clock，生产默认在 dispatch 返回后读取真实 UTC 时间，测试可确定性控制。
2. dispatch 返回后、调用 `_attach_finalizer_facts` 和打开最终事务前先判断 `completion_now >= deadline_at`。
3. 已超时时：
   - 只有冻结 ToolSpec 同时满足 `replay_policy=safe` 且 `max_effect=read` 时，才允许丢弃 dispatch payload/context，不持久化 Host 状态、evidence 或 finalizer facts；写 failed receipt，稳定错误码 `agent_tool_deadline_expired_after_dispatch`，`effect_committed=false`，结果中记录 `discarded_after_execution=true`，将 job 置 terminal。`accept_async_tool()` 必须继续强校验请求 replay policy 与冻结 spec 一致，executor 必须从 Host 冻结 spec 重新取得 effect 声明，不能相信模型/请求自报。
   - `replay_policy=never` 或任何非 `read` effect：沿用未知效果 fail-closed 语义，将 job 置 `suspended_manual` 并阻断 Host；不得伪造 failed/succeeded receipt。
4. deadline 比较和最终写入必须在同一锁定事务内再次验证，覆盖“检查后、写入前 Host/时间又变化”的竞态。
5. result/receipt 只记录非敏感 `queue_wait_ms`、`dispatch_elapsed_ms`、`deadline_overrun_ms` 和稳定 stage/error code。

### 4.2 Host snapshot 版本 fence

文件：

- `backend/app/services/agent_runtime_phase6_host_service.py`
- `backend/app/services/agent_default_tool_executor_service.py`
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`

设计：

1. claim 得到的 Host `state_version` 是 dispatch 输入快照版本；最终调用 `persist_host_tool_states()` 时显式传入该 expected version。
2. `persist_host_tool_states()` 锁定当前 Host 后要求 `host.state_version == expected_state_version` 且 `host.current_round == incoming.current_round`。
3. 不满足时返回/抛出稳定的 `agent_host_tool_snapshot_stale`，不得合并或覆盖任何 capability/orchestration/counter 字段。
4. executor 按 replay policy 将 stale snapshot 当作 late/unknown-effect 处理；不得把它变成普通 succeeded receipt。
5. 保留现有 CAS `_write_host_states()` 作为最终并发保护；不设计通用 CRDT/delta merge。
6. 这是严格 stale fence，不做旧 capability 的 rebase/retry。其成立依赖两个当前生产不变量，并必须用源码断言/回归锁定：Python ToolSpec `executionMode=sequential`，同一 Host 的所有可变状态写路径都随写递增 `state_version`。若测试发现存在合法的同轮并发 Host 写，立即停止并重新设计明确字段 delta；不得把整份旧 capability rebase 到新 Host。
7. 2026-08-20 开发前穷举的全部 `agent_host_runs` UPDATE 写点如下，当前均含 `state_version=state_version+1`：
   - `backend/app/services/agent_completion_service.py:358`
   - `backend/app/services/agent_completion_service.py:368`
   - `backend/app/services/agent_runtime_phase6_host_service.py:227`
   - `backend/app/services/agent_runtime_phase6_host_service.py:523`
   - `backend/app/services/agent_runtime_async_tool_service.py:279`
   - `backend/app/services/agent_default_finalizer_service.py:65`
   - `backend/app/services/agent_default_finalizer_service.py:424`
   - `backend/app/services/agent_default_tool_executor_service.py:184`
8. 新增一个穷举式源码不变量测试：扫描 `backend/app` 中所有包含 `UPDATE agent_host_runs` 的 SQL 字面量，逐条断言同一语句包含 `state_version=state_version+1`；发现新增未版本化写点必须立即失败。该测试证明 snapshot fence 的覆盖前提，不以手工清单代替自动门禁。

### 4.3 receipt 身份与真实失败码

文件：

- `agent-runtime/src/runtime/manual-drive-adapter.ts`
- `agent-runtime/src/test/manual-drive-adapter.test.ts`

设计：

1. `finalizeRun()` 仅在 `last.outcome === completed && last.runCompletion === terminated_tools` 时调用 `receiptReconciler(last.leafId, ...)`。
2. `assistant`、`failed`、`aborted` 路径不把普通 Session leaf 当 invocation id；host-finalizer assistant 路径只使用 persisted finalization 和 final assistant entry id。
3. `terminated_tools` 必须显式验证 Harness 身份不变量：tool invocation id 等于该 call 的 `resultEntryId`，而 terminal tool leaf 必须是该 result entry；测试同时证明 `batchMetadata()` 和 `reconciliationDisposition()` 使用同一映射。若 leaf entry 不是 terminal tool result，fail closed 为 `agent_terminal_tool_invocation_identity_invalid`，不得拿任意 custom entry id 查 receipt。
4. `persistFailedLaneResult()` 接收原始异常并提取安全错误：符合稳定内部错误码格式的 message 作为 code；其他异常使用受限 error name/code，并将 message 截断、去控制字符。不得持久化 URL query、token 或任意对象序列化。
5. 原始 drive 异常在 terminal finalization 成功后仍向调用方抛出；finalization 自身失败不得把已经持久化的根因改写成 generic code。

### 4.4 检索与 worker 运行时可观测性

文件：

- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/services/agent_default_tool_executor_service.py`
- 对应 unit/integration tests

设计：

1. 在现有 trace/meta 增量加入：
   - `gateway_elapsed_ms`
   - `reranker_elapsed_ms`
   - `postprocess_elapsed_ms`
   - `total_retrieval_elapsed_ms`
   - `reranker_loaded_before`
   - `reranker_applied`
   - `reranker_skipped_reason`
2. query embedding 沿用当前 attempts/elapsed trace，不复制新契约。
3. tool job 从已有 `created_at/started_at/terminal_at` 计算 queue/dispatch/total；不增加表字段或迁移。
4. trace/result 不含 query 正文、候选正文、文件名、密钥或患者信息；receipt hash 现有安全契约若不允许新字段，则仅把 timing 放在非权威 trace/result projection，不改变 evidence identity。

### 4.5 真正 worker 进程内 warmup/readiness

文件：

- `backend/app/worker.py`
- `backend/app/retrieval/reranker.py`
- worker/reranker 对应测试

设计：

1. `_review_worker_startup()` 在 `reranker_enabled=true` 时通过 `asyncio.to_thread` 在本 ARQ worker 进程调用 `assert_reranker_ready(load_model=True)`；该函数已有最小 scoring probe。
2. ARQ `on_startup` 必须 await warmup 完成后才返回；测试证明首个 `run_agent_runtime_tool_job` 不可能与 warmup 并发。成功后把非敏感状态保存到 `ctx` 并记录 load/probe elapsed。
3. 增加只读 `is_reranker_ready_in_process()` 或等价状态函数。交互 dual-layer 路径只有在同进程模型已 load 且 scoring probe ready 时才调用 reranker。
4. 未 ready 时不得在用户请求内调用 `_get_reranker()` 触发 lazy load；保留 gateway/实体优先顺序，标记 `retrieval_status=degraded`、`reranker_skipped_reason=not_ready`。
5. warmup 失败不能伪装 full capability。计划评审需在以下两种语义中选定一种后才能开发：
   - fail worker startup，使 readiness 明确失败；或
   - worker 保持服务但交互检索显式 degraded，并由 status/测试证明。
   当前建议第二种，避免 reranker 单点故障阻断全部 review/Agent job。
6. 不调用 `pip/npm install`，不下载新模型；只使用现有本地模型与依赖。

## 5. 测试与验收

### Python/PostgreSQL

1. safe read tool 在 deadline 前开始、deadline 后返回：failed receipt；Host/current_round/evidence 表不变化；job terminal。
2. never replay tool deadline 后返回：无 receipt，job suspended，Host lifecycle_blocked。
3. dispatch 期间启动下一 round：expected state version 不匹配，旧 capability 不写入，`current_round` 保持新值。
4. deadline 内正常 read tool：现有 succeeded receipt/evidence/finalizer 行为不回归。
5. timing 字段只包含数值、状态和原因码，不含 query/content。
6. worker warmup 成功、disabled、load failure 三条路径；未 ready 的请求不调用 lazy loader并显式 degraded。

### Node runtime

1. host-finalizer assistant 完成不调用 receipt reconciler。
2. `terminated_tools` 仍使用真实 tool leaf 对账，既有 completion receipt 语义不回归。
3. failed/aborted 不查询 leaf receipt。
4. `terminated_tools` 的 leaf/resultEntryId/invocationId 映射正确；custom acceptance entry 不能通过该身份检查。
5. 注入 `agent_host_round_model_receipt_drift` 后，terminal lane error code 保留该值，不再是 generic drive failed。

### 针对性命令

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_agent_runtime_phase6_pg \
  backend.tests.unit.test_document_grounded_dual_layer_rag \
  backend.tests.unit.test_search_skill_kb_tool_builder -v

cd agent-runtime && npm test -- --runInBand
```

实际 Node 命令以 `agent-runtime/package.json` 已存在脚本为准，不执行 `npm install`。

### 本机运行验收

1. `scripts/dev/doctor-local-stack.sh` 记录启动前基线。
2. 使用 `scripts/dev/stop-local-stack.sh` 与 `scripts/dev/start-local-stack.sh` 重启标准完整栈；不用 Docker 重建，不重装依赖。
3. `scripts/dev/status-local-stack.sh` 验证 3000/8000、worker、Redis、PG、Qdrant 和 Agent Runtime 健康。
4. 首次完整混合检索作为 cold-start 验收：确认 worker startup 已先完成 reranker load/probe，用户请求本身不承担 model load。
5. 同一问题再次执行 warm 验收。warm 通过必须同时满足：`reranker_loaded_before=true`、`reranker_applied=true`、`reranker_skipped_reason` 为空、`retrieval_mode=hybrid`、gateway 未 deadline 截断；lexical-only/degraded 即使只用 2 秒也不得冒充完整 warm 通过。两次均记录：queue、embedding、gateway、reranker、总耗时，retrieval mode/status，页 8 正确块是否进入结果，工具调用次数，Host round/model receipt 数，terminal outcome。
6. 浏览器访问 `http://127.0.0.1:3000` 验证 Pi Rail 即时出现并最终成功，不停留在“正在思考”。
7. 数据库只读核对：一次用户问题只有一次 `search_skill_kb`；不存在 succeeded-after-deadline；`agent_host_runs.current_round` 与 model receipt 数满足运行时不变量；无错误 receipt 404。

## 6. 风险、回滚与停止条件

- 风险：worker startup 预热增加启动时间和常驻内存。验收必须记录 startup elapsed/RSS；若本机资源不足，停止，不静默回到请求内 lazy load。
- 风险：严格 state-version fence 暴露既有合法并发。若测试证明存在必要的同轮 Host 更新，停止并重新设计明确 delta，不放宽为整份覆盖。
- 风险：warm reranker scoring 本身仍超过 30 秒。若发生，停止并提交实测数据；不擅自新增服务或放大 timeout。
- 无数据库迁移；回滚为撤销本轮代码。运行产生的测试 Chat/Run 记录保留为审计证据，不删除业务数据。
- 连续三次修改不能改善同一个验收指标时停止并重新检查根因。
- Claude Opus 计划结论达到 `READY` 后才修改生产代码；代码评审无阻塞 P0/P1 且本机真实验收通过后结束开发。

## 7. 交付边界

本轮授权包括计划、开发、Claude Opus 闭环评审、本机标准栈重启、3000 端口真实测试与结果报告。不包含提交、推送、PR、合并或中间机部署。
