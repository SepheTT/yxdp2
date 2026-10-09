READY

# 深度检索工具截止后的如实收尾

## 冻结目标与边界

工作区 `yxdp2-wt-drdeadline`，分支 `fix/deep-retrieval-tool-deadline-closeout`；开工 HEAD 与本地 `origin/main` 都为 `3b0a5e2dc8e186abe98e8f35dc06528292c46a20`。初始只有既存未跟踪 `.codex-out/`，未修改。已读 AGENTS.md 的 Decision and Execution Standard、两份优先文档、主仓提速计划 §13–§15；drfind 报告与证据只读。

唯一目标：已结算的资料工具截止失败不能再让用户得到空白；通过原宿主 finalizer 和 completion verifier 保存如实中文结果，未完成的医学答案不能伪装成答题成功。完成条件：Q07 形状的截止→discarded 离线复现、无多余模型动作、失败工具无副作用/无迟到证据、先前合格结果保留、中文说明与技术完成度一致、相关 Node/Python、平台零跳过、test-all、隔离 Q07 验证。

Now：接通截止失败到既有宿主收尾。Later：跨 runtime 实例的共享域任务领取隔离。Not needed：调预算、新增重试、改证据门/独立复核、Query/Find 排序、重排性能、模型、UI 或手机适配。

## 原 Q07 的实际原因

固定 run `agent_run_14b7e57bdb2dc42e3e751b01131cc1b1f0dc1359237b23ad`，Explain invocation `01a12285-2b1b-7587-9fd3-9ac04fc64b46`，Chat session `c1a7da67-45f5-42b7-9e22-1774634e3b95`。数据库查询连接设置 `default_transaction_read_only=on`，实际 `transaction_read_only=on`；只 SELECT，结束 rollback。证据 `q07-database.json`、`q07-schema-proof.json`、`canonical-worker-q07.txt`。

### 截止由谁确定，与 #842 是否一致

Python `agent_default_tool_spec_service._timeout_ms` 为 `document_source_quote` 冻结 30,000 ms。Node `yxdp-python-tool-gateway.ts` 用 `min(now + timeout_ms, grantExpiry)` 签发 `deadline_at`，Python接受并按该绝对截止结算；排队、执行和交付均占这 30 秒，不从 worker 开始重新计时。

原 Explain 创建时间 05:15:15.133673，绝对截止 05:15:45.125000，有效剩余 29.991327 秒（约 8.7 ms 是提交传输开销）。不是更紧的 T 截断。冻结 parent contract=v2，48 次模型、单次 800,000 字节，累计输入上限关闭；local contract=v24，16 轮/16 工具、12 阅读/48,000 字节、单次 192,000 字节，累计输入上限关闭。

#842 的派生预算覆盖 Skill/workflow 的规模预算及其 `run_skill` deadline；其报告明确“非 skill 节点原 deadline 保持，不扩大检索/阅读 timeout”。本轮 QFO 仍为原 30 秒，与该边界一致。没有证据显示截止比 #842 推导更紧；本分支不改任何预算。

### 136 ms 不是 Explain 计算只慢了 136 ms

| 事件 | 原始时间（Asia/Shanghai） | 含义 |
|---|---|---|
| Explain 创建 | 05:15:15.133673 | 约 30 秒期限已经开始 |
| `domain_tool_jobs.started_at` | 05:15:15.515435 | 提交后约 381.762 ms 已被领取 |
| 主仓 review worker | 05:15:15，队列延迟 0.11 s | 相同 invocation 被主仓执行者抢先领取 |
| 主仓 worker 异常 | 约 0.02 s 后 | `AgentControlledExcerptToolError: agent_tool_causal_order_invalid` |
| 隔离 worker | 05:15:15，队列延迟 0.45 s | `claimed=False`，未执行此 Explain |
| 绝对截止 | 05:15:45.125000 | 不是模型生成/独立复核已经完成 |
| 取消结算、failed receipt | 05:15:45.261308 | 截止后 136.308 ms（记录向下取整为136） |
| 第三次模型审计 | 05:15:52.034963 | 多余调用 6,657 ms，随后动作白名单拒绝 |

主仓日志的精确 invocation traceback证明：执行进入 `_prior_results` → `causally_ordered_tool_rows`，随后因无法找到正确 schema 的因果消息而异常；异常处理中 `_controlled_failure` 再读同一因果链又抛同样异常，因此没有工具收据，job 保持 running。隔离 schema `agent_runtime_drfind_20261010` 中有本次 runtime entries，而默认 `agent_runtime` 对同一 runtime session 为零。

因而实际阻塞是**跨实例领取后因果身份校验异常、任务悬在 running 等待截止**，不是已测得的 Explain 计算慢、重排慢或排队30秒。主仓 worker 抢领及默认 schema 不匹配有直接日志/数据库证据；投递来源由现有代码解释为 `reconcile_async_tool_jobs` 扫描共享 public 域任务后用主仓 enqueue/worker 执行（没有逐任务 enqueuer 来源审计）。该扫描没有按 runtime 存储实例过滤。私有 Redis 和 runtime schema 本身不能隔离共享域任务表。最初怀疑的机器资源争用未被证明，也不需要用它解释本例。

### 为什么没有最终消息

Node 到达截止后通过已有 `/cancel` owner 请求结算。Python `expire_safe_read_tool` → `_discard_invalid_snapshot` 生成 failed、`effect_committed=false`、`termination_eligible=false` 的收据。136 ms 就来自这个结算时钟，不是 worker 的 `dispatch_elapsed_ms`。晚到结果继续被丢弃。

已存在 `controlled_execution_failure_result`，它构造 `retrieval_failed` 的固定发布结果并 `_localize_terminal`：`local_completion=true`、`qfo_closed_for_parent_turn=true`，但 `terminal=false`、`allowed_actions=[]`。正常本地完成会通过 `execute_controlled_excerpt_tool` 的父级边界/测量出口；executor 与取消结算直接调用失败投影，绕过了该出口。因此 Node 的 `toolResult` 默认 continue，再调用模型。生成器动作必须来自空的 allowed_actions，最终得到 `agent_controlled_action_not_offered`；runtime terminal没有 qualifying CompletionReceipt，Chat没有最终消息。

另一个必须同时修的门：Node manual-drive adapter 即使收到 terminate，也把 `terminated_tools` 收尾限定为成功且提交的工具收据。这种规则适用于业务工具成功，不足以覆盖已结算的安全读取技术失败。单改 Python 控制字段仍会在这里再次中断。

## 最小修复及为何需要

1. `agent_controlled_excerpt_tool_service.py`：仅对已有 composable parent-boundary 合同下的 `agent_tool_deadline_expired` / `agent_tool_deadline_expired_after_dispatch`，在原失败投影上复用宿主 terminal，输出空候选与中文未完成说明。对应的失败历史验证允许这个精确的 Host terminal 形状；失败身份、状态hash、无证据/无迟到units、原阅读消耗和关闭语义不变。旧无父级合同及其他错误保持原本地路径。
2. `manual-drive-adapter.ts`：原 Host finalizer 入口额外接受精确身份绑定的 discarded deadline failed safe-read。要求工具名/状态/副作用/重放策略、invocation/run/attempt/error、原终止原因、空输出、无迟到units、无 evidence/artifact refs；普通失败、取消、写效果、过期身份及未复核正文仍拒绝。这个例外只准许**宿主整理结果**，不赋予工具成功或证据资格。
3. `agent_default_finalizer_service.py`：只有技术失败发布结果时，中文未完成说明不能把 `answer_outcome=execution_failed` 改为 partial；存在先前合格结果时保留原部分交付路径。原失败 publication 保留供审计，用户正文使用精确超时说明，避免把成功的 Query 描述为检索失败。原 publication 校验、来源/ACL重校、model/tool authoritative set、finalization hash、最终消息持久化和 CompletionReceipt verifier全部执行。

如实收尾说明：

> 本次资料工具超时，查证与复核未能完成；已通过复核的结果（如有）已保留，其余内容尚未核实。这不表示资料中没有相关依据。

Q07 在 Query 中已经读到有关原文，Explain 的模型候选也存在，但都尚未通过独立复核，不能直接在失败收尾中晋升为已核实医学答案。仅已发布的合格结果可保留；失败和迟到候选不进入引用或正文。

不延长截止、不新增工具/模型重试。既有隔离 Review 输出截断协议允许一次重试（`max_attempts=2`、`retry_once_then_protocol_unavailable`）；本次截止收尾不触发该协议，也不重开已关闭资料任务。

## 验证

证据均在本工作区 `deep-retrieval-tool-deadline-closeout.evidence/`。

| 检查 | 已执行结果 |
|---|---|
| 相关 Python | 91 项通过，0 跳过，4.389 秒 |
| 相关 Node | 110 项通过，失败/跳过 0，0.595 秒；含真实 Harness 收尾回归 |
| 平台离线验收 | 2455项通过，失败/错误/跳过0，582.749秒 |
| test-all | 14620项，失败/错误0，条件跳过114，1037.419秒；HMAC proxy额外3项通过；整体exit=0 |

test-all的114项为全量套件配置条件跳过，本次新增回归没有跳过；平台要求的2455项均实际执行、跳过0。test-all包含HMAC proxy额外3项，全部通过。离线套件只在同一共享锁内串行执行；启动门记录在`test-gate.jsonl`，平台首次到45时每60秒等待，降到37才启动，test-all启动为30。本次专用数据库`drdeadline_20261010_test`已删除，`database-cleanup.json`证明不存在。任务创建的3个依赖链接已移除，源码hash与冻结HEAD未漂移，manifest只有末尾追加；`delivery-check.json`记录最终文件hash和清理。

首轮平台验收执行2455项，跳过0：1个既有Python包装断言失败。其调用的4个Node用例全部通过，但Node22在管道输出下使用TAP，包装断言要求`✔`的spec报告；只把本次证据运行器的测试Node入口固定为`--test-reporter=spec`，未修改该既有测试或生产代码，保留首轮日志后重跑平台验收。test-all在平台失败时未启动。

首轮 focused 91 项中只有 Node 新 fixture 失败：硬编码 invocation ID 与 Harness 的实际 result-entry ID 不符，生产身份守卫拒绝。修正 fixture 按实际 invocation 绑定后完整 focused 重跑通过；没有放宽身份校验。

冻结 HEAD 重放：新增截止回归两项，取消结算与 worker晚到两种错误分别得到预期断言失败，0跳过。初次等待器曾在修复后执行，不能作为 before；随后独立加载 HEAD 原模块重跑的 `before.log` 才是冻结对照。

离线 Python 回归走真实 `_discard_invalid_snapshot`，断言失败收据/无副作用、迟到结果丢弃、消耗不清零、Host终止、旧路径边界、篡改仍拒绝；finalizer fixture覆盖仅技术失败和先前合格部分保留。Node回归走 gateway原投影与真实 Harness/manual adapter，核对不多调用模型、最终消息只保存一次、由Host verification回调签发完成；含错误身份、证据、写效果等负例。离线 fixture不冒充真实数据库/模型验证。

隔离真实验证仅 Q07，临时 8017/8117/6417，runtime schema分别按 normal/injected分开，捕获目录在本工作区。模型配置仅经主仓 `scripts/dev/run-with-local-env.sh`；登录读取 `STUDIO_USER/STUDIO_PASS`，无值输出。测试启动模块关闭bootstrap/修复/reconciler，并在测试入口直接绑定本工作区执行者立即领取域任务，避免已证实的共享reconciler抢领；生产没有这个入口。故障注入只在本工作区证据脚本中，Explain超过原绝对截止后返回一个未复核结果，原executor负责discard。未改默认服务或默认预算。

| Q07 验证 | 模型调用 / 秒 | 实际结果 |
|---|---|---|
| 注入 Explain 超截止 | 2 / 40.373 | Query成功；Explain failed/discarded，排队3 ms，执行30,140 ms，超截止154 ms；随后直接宿主收尾，中文超时说明落库，CompletionReceipt qualified=true/failure_codes=[]；answer_outcome=execution_failed，注入正文与未复核方案未发布 |
| 正常路径仅一次 | 4 / 24.430 | Query→Explain→Review→completion_review全部成功；输出经验性方案；独立Review为direct/complete、全部segments supported，引用2019共识第3页；完成收据qualified=true，公开answer_outcome保持原有partial边界，不等同于平台宣称全问题完整覆盖 |

实际run、审计、工具结果、runtime entries、最终消息、publication及完成收据保存在 `injected-Q07-live.json` / `normal-Q07-live.json`。`live-verified.json` 核对工具序列、无迟到正文、最终消息hash与finalization receipt一致、完成资格与正常来源身份。两套schema分别为 `agent_runtime_drdeadline_20261010_injected`、`agent_runtime_drdeadline_20261010_normal`；保留作审计。`*-temporary-cleanup.json` 证明所有本次子进程退出；`listeners-after.json` 证明临时端口关闭、8000/3000前后监听PID一致。单次耗时不作性能收益承诺。

## 执行限制与未做事项

主仓、drfind、8000/3000、资料内容均未修改或重启；没有SSH、commit/push或手机适配。共享域任务的跨实例隔离作为独立问题留待批准，不在此分支扩展队列/存储设计。

准备阶段的错误：测试运行器有缩进准备错误，未执行测试；曾输出离线测试的固定鉴权占位常量和测试连接构造表达式（没有实际凭据值），之后继续只输出脱敏日志。首个旧版对照等待期间源码已改变，因此该次成功不计作旧版复现，最终before使用明确HEAD模块。依赖只链接主仓已有venv/node_modules，编译额外产生的无关agent-runtime.js及map恢复至开工HEAD字节。

## 交付判定

READY：当前冻结目标已满足。两种截止失败均能经原Host finalizer如实收尾，真实故障注入产出中文最终消息与合格CompletionReceipt，Q07正常路径一次验证通过，相关测试、平台零跳过与test-all完成。预算、证据门、复核和重试政策未改。跨实例共享域任务抢领仍是已定位的独立隔离缺口，本分支不宣称已修复该缺口。临时服务已退出；离线测试库及任务依赖链接已清理；两套真实运行schema保留审计。
