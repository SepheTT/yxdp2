BLOCKED

# enhanced 来源读取 deadline 修复

当前状态：目标修复与针对性回归已完成；`scripts/test-all.sh` 被起始基线已存在的能力目录缺项阻塞，不能声明 READY。最终平台验收已通过（1834 项、零失败/错误/跳过）；真实服务端到端复跑按用户要求由 Claude 合并部署后执行。不得把这里的只读 Query 工作段耗时当作已经部署的 `dispatch_elapsed_ms`。

## 冻结目标与因果链

目标：保持授权范围、来源身份、完整单元、引用及完成资格校验不变，使 document_source_quote 在本次实际工具 deadline 内结束工作、按时提交可解释的阶段失败；让真实终态原因可见，并合法关闭宿主已判定失败/证据不足的任务。

先读了 AGENTS.md 的 Decision and Execution Standard、两份优先开发文档、`.codex-out/middle-evidence.md`、`.codex-out/diagnosis.md` 和 `.codex-out/q.txt`。

中间机原链：Query 超过 30 秒 → 回执在 30.6 秒到达 → `agent_source_read_consumption_unknown` → 宿主生命周期阻塞 → `agent_finalizer_host_state_invalid` → Pi 顶层 `assistant_error`。本机独立问题：隔离最终决策无法更新 Node task ledger → `completion_default_tasks_open`；CompletionReceipt 有该码，Node 终态未投影，Chat 只剩兜底码。

开始时分支 `fix/enhanced-source-read-deadline`，HEAD 与当时 origin/main 都为 `a75944ddc5274431f290514f55ecefaba9d0e453`。工作中 origin/main 被其他工作推进至 `47d50ed4933ec2524945404ec9c4b08ad9111e23`（PR #817–819）；没有与本任务生产修改文件直接重叠。当前补丁仍冻结在起始基线，未擅自 merge/rebase。

## Now：实际改动

1. **共享实际工具预算。** Node 原有 `deadlineMs=min(now+tool_spec.timeout_ms, grantExpiry)` 保持不变，document_source_quote 的 timeout 仍为 30,000 ms。Python 使用已接受的 `deadline_at`，把检索网关和后续读源 SQL 放入同一个有 statement timeout/savepoint 的截止连接；逐文档校验检查同一时钟。工作结束提前 2 秒，输入测量最迟在工具截止前 1 秒停止，余量用于回执事务和传输（现场超时后的回执差为约 0.6 秒）。没有增大全局时限。
2. **阶段失败按既有协议收尾。** 同步 SQL 取消已完全展开后，将当前 Host-only 阅读账本标为消费量已知；保留实际累计动作/字节及阶段，不交付未完成单元。未知执行/晚到保护仍保留。失败返回 `retrieval_failed / retrieval_deadline_exceeded`，`deadline_stage / limitations` 同时保留在结果和 `_host_execution.query`。最终仍可继续宿主控制流或诚实交付 `execution_failed`，不把来源失败写成已回答。
3. **移除已实测的重复范围解析。** 同一 Query 内完整单元校验、浏览起点和 43 份资料可用性检查共享本阶段新解析的 ACL/版本快照；读取后的可用性阶段再做一次新鲜批量核对，避免并发换版本或撤权沿用前一阶段快照。每份资料仍检查自己的冻结 doc/parse/projection、标题、排除页回执，每次新工具调用重新解析。最终发布时的重新授权、重读与验证保持独立。增加 `unit_validation_elapsed_ms / availability_elapsed_ms / parent_hydration_ms`。父上下文确实用于导航，未删除它；没有改排序/召回策略。
4. **错误投影。** Node 在 assistant 阶段保留受限机器码（原始自由文本不转为 error_code）；lookupRun 也从历史 `assistant_error` 的安全 code-shaped message 恢复具体码。CompletionReceipt 不合格时，终态保留现有 `completion_*` 失败码。Python 既有安全投影接到 Chat `error_code`。复用 `chat-review-failure.ts`，给“查资料超时”“资料读取未完成”“任务未能正常收尾”中文提示；实时与历史终态均不展示未发布候选文本。
5. **任务合法关闭。** 宿主已持久化 finalization，且整体来源 outcome 是 `execution_failed` 或 `insufficient_evidence` 时，在 CompletionVerifier 前将尚未关闭的本 run Node tasks 记为已收尾，metadata 保存真实 outcome、Host 关闭者、finalization ref。保留已有 metadata 和已经完成的 task；成功、部分答案或未知 outcome 不自动关闭。`completion_default_tasks_open` 校验未删除，未收尾任务仍会拒绝完成。
6. **SSE mode。** 起始事件使用 `chat_agent_turns.dispatch_context_json.answer_mode` 的冻结值，enhanced 不再显示硬编码 default_agent_chat。

## Query 性能和质量对照

只读访问本机 PostgreSQL，设置 `default_transaction_read_only=on`，未修改业务数据。用原第 2 次 Query 文本和冻结的 43 份资料范围复放 lexical-only（strategy 为空的回退分支），关闭外部语义调用，前后都使用相同“reranker 未预加载则跳过”条件。已结束的原 agent_run 不再具有 active 调用资格，因此 probe 使用同一用户的当前 user_chat ACL；逐份冻结版本仍由原校验器核对。这是只读内部工作段对照，**不是重启服务后的工具 job dispatch 或模型回答复跑**。

| 阶段 / 账目 | 修前 | 修后 |
|---|---:|---:|
| retrieval | 2016.4 ms | 1895.7 ms |
| 完整单元校验/准备 | 106.3 ms | 86.0 ms |
| 全范围资料可用性 | 862.0 ms | 65.3 ms |
| Query dispatch 工作段合计（不含 queue、Node 输入测量、回执事务） | 2985.0 ms | 2047.1 ms |
| parent hydration（profile 独立耗时） | 212.4 ms | 219.1 ms |
| 范围解析次数 | 47 | 3（gateway + Query 读源 + 读后可用性） |
| PostgreSQL cursor.execute 总次数（含取消保护） | 484 | 511 |
| 最终候选 | 12 | 12，chunk_id 与顺序逐项一致 |
| 交付完整单元 | 5 | 5，chunk_id 与完整文本哈希逐项一致 |

工作段下降 **31.4%**，可用性阶段下降 **92.4%**。主要节省来自减少重复范围解析；这份本机数据没有证明 parent SQL 或 IR 加载是中间机全部慢耗时的原因。现有每份文档内的 IR 缓存继续使用，未引入跨调用缓存。

原第 1 次 16.7 秒历史 dispatch 属于 existing_kb，不能与本表 lexical-only 的 2.0 秒混作同路径前后数字。最早一次 probe 冷加载本地 reranker 等待约 26 秒，因此从受控对照中排除该样本，随后前后固定相同跳过条件；未更改生产 reranker 策略。最终表格是在本任务全量测试结束后顺序复测，并包含修后新增的 SQL 取消保护及其 SAVEPOINT/配置语句开销；因此 SQL 总次数增加，耗时降低来自减少重复的授权/版本解析。先前未计入保护开销的 2.01 秒样本不作为最终验收数字。

证据：`.codex-out/enhfix/query_probe.py`、`before.json / after.json`、`before.prof / after.prof`。可用同一工作区 Python 环境读取 pstats 复核；这些是本地诊断产物，未 stage。

## 验证记录

- 新增真实 PostgreSQL `pg_sleep` 回归：工作预算到期取消 SQL，事务仍可用；工具在实际 deadline 前返回，消费量已知且保留 73 字节，失败阶段为 unit_validation，未交付半成品。
- 新增预算余量、早期截止阶段信息保留、每阶段新鲜 ACL/版本快照、版本/标题/actor drift 拒绝、SSE enhanced 起始值回归。
- PG finalizer 回归：成功落地的来源阶段失败可以进入 finalizing，最终 outcome 为 execution_failed、证据引用为空；输入测量真正失败仍被 finalizer 拒绝，不能借 completion_review 变为合格。
- Node gateway/PG 集成：具体 assistant 错误码和 completion_default_tasks_open 到达 lookupRun；execution_failed / insufficient_evidence 的任务 metadata 在 CompletionVerifier 请求前已落库；未收尾正常任务仍可失败。
- 前端：实时/历史失败消息回归和 tsc。

全量脚本首次并行共用测试库，发生迁移锁竞争；随后即便分库并行，多个重型进程累计连接触发 PostgreSQL `too many clients`。这些失败日志保留，但不能作为功能判定。已停止本任务的两个重型测试进程，改为顺序运行，并仅在测试进程限制连接池；最初上限 2 不满足既有三连接并发锁用例，确认后调为 `PG_POOL_MIN_SIZE=0 PG_POOL_MAX_SIZE=4` 并重跑。没有修改运行中生产连接池、PostgreSQL 配置或其他进程。

- `scripts/test-all.sh`：退出码 1。Backend 执行 **14163** 项，失败 0、错误 **1**、跳过 **114**；因该错误，HMAC 后续阶段没有执行，不能说该脚本通过。
- `scripts/acceptance/run_platform_acceptance.sh`：退出码 0，最终执行 **1834** 项，失败 **0**、错误 **0**、跳过 **0**，306.944 秒。
- 针对性 Python 回归 64 项通过；最终截止/恢复回归 14 项通过；PG finalizer 两项通过；新增 5 项 deadline 回归也全部进入上述全量脚本并通过。
- Node gateway/PG/任务回归 8 项通过、跳过 0；前端父终态回归 27 项通过、失败文案断言通过；Node build/lint 与前端 tsc 退出码均为 0。本机 Node 为 v25.5.0，package engine 为 22.19.0；部署仍按既有 engine 版本，不改变运行策略。
- 日志位于 `.codex-out/enhfix/{test-all-verified,acceptance-verified,regression-final,deadline-final,finalizer-regression,node-regression,node-build,node-lint,frontend-parent-test,frontend-tsc}.log`。测试库分别为 `enhanced_full_verified_1009_test / enhanced_acceptance_verified_1009_test / enhanced_deadline_1009_test / enhanced_node_1009_test`；无真实模型、供应商或主库写入。

## 阻塞与范围边界

唯一全量错误为 `test_runtime_capability_catalog.PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail`：`uncovered catalog source keys`，具体键是 `frontend_navigation / agent_admin.structured_create`。独立单项复跑同样失败，见 `catalog-blocker.log`。

已直接读取起始 `HEAD` 内容：`frontend/src/lib/product-capability-registry.json` 已有这个 ID，`backend/app/services/runtime_capability_catalog_policy.json` 的 decisions 没有对应键；两个当前文件的字节均与 HEAD 相同，未被本补丁修改。这是基线目录登记缺口，不是 enhanced 预算/来源读取/错误投影新增的失败。

依据 AGENTS.md 的“Separate problem layers”和“Require approval for material scope growth”，本任务不擅自跨入管理员创作能力/目录治理修复，也不屏蔽该测试。解除 BLOCKED 需要在独立获授权的目录修复中补齐该项并重新执行 `scripts/test-all.sh`。平台验收通过不能代替全量脚本通过。

## Claude 合并部署后的真实复跑（最多 3 次）

本任务没有重启/改写主仓服务，新增 enhanced 模型会话复跑 **0 次**，没有登录中间机。以下步骤属于尚未执行的部署后验证，不能写成已通过：

1. 先审当前补丁及新 origin/main 的差异，在获授权的合并/部署阶段接入补丁。确认 backend 与 agent-runtime 都加载新版本，前端使用新失败文案；记录三个代码身份、部署时间。不能只更新 Python 而继续运行旧 Node dist。
2. 用本机产品界面新建“全部已授权资料” enhanced 会话，选择已合格的 `qwen3.8-27b`，发送 `.codex-out/q.txt` 原问题；不要更换供应商、加入 MiniMax 端点或降低证据标准。保存 session/run/invocation IDs 和冻结资料范围/strategy。
3. 每次只在前次终态后再跑，累计最多 3 次。逐 invocation 导出 queue_wait、dispatch_elapsed、deadline_overrun、gateway、reranker、parent_hydration、unit_validation、availability、validated_elapsed、deadline_stage、limitations；区分 strategy 为空与 existing_kb。比较同分支 dispatch 的前后数字，不能拿不同 strategy 比较。
4. 检查 domain_tool_receipts、source consumption、agent_host_runs、Node terminal、CompletionReceipt、finalization、Chat error_code 和 UI。按时阶段失败不得进入 consumption_unknown/host_state_invalid；真实失败不得只剩 assistant_error/unqualified_completion。读取失败要显示具体中文原因。task ledger 应关闭或依法保留不合格，metadata outcome 不得写成 answered。
5. 逐候选/交付单元对比 doc_id、parse、projection、chunk_id、文本哈希和完整单元属性。候选召回不等于采用，不因加速提高采用计数。
6. 最终四问要么给各自真实说明书/条款引用，要么逐问列明资料缺口；PPI 共识命中不能冒充对应药品说明书。没有 qualified 证据时保留 execution_failed/insufficient_evidence，不用医学常识补成成功答案。

## Later / Not needed

Later：重复 Find 后未 Read 的模型动作选择；当前改动不涉及它。若前三次产品复跑仍遇到导航不转 Read，另行按实际反馈定位。

Not needed：换模型/供应商、改回 source_qa、放宽授权/引用/完整单元、关闭重复读取保护、全库重导/重建索引、新基础设施。本修复均未实施。

未 commit/push、未 stage、未修改主仓任何文件。Node dist 的变化来自当前工作区对已修改 TypeScript 的正常编译；保留 source 与 dist 一致，未手改生成文件。
