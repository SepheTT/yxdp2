# 推荐准备流程修复与只读调查

结论：READY（代码与回归验证）；本机运行服务未部署此修复。基线为 `origin/main=5f31d55cea96081d7ca6ce44ccb7adc0de80fb8c`。

目标：首次查询为空后，第二次完整目录中的不可准备行被过滤时，其余可准备候选仍能经 Host 交付、选择、回执持久化、前端解析而显示推荐卡；真正分页不完整仍须拦截，准备模式不能启动子任务。

调查与线上重放均使用 PostgreSQL 只读连接；测试写入独立 `pharmacy_review_test` 的私有 schema。未读取环境文件或密钥，未调用真实模型，未修改生产技能资产，未停止或重启进程。用户列明的禁止修改文件均未改动。

根因定位行号以下述基线源码为准。

| 现象 | 根因一句话 | 归属 |
| --- | --- | --- |
| 第一次 `list_skills` 未匹配 | 搜索只按空白/标点拆词并执行子串匹配，模型给出的整段“围手术期抗菌药物预防用药合理性检查”不是目录可搜索字段中的子串，因此返回 `capability_discovery_empty/control=continue`；`backend/app/services/capability_library_service.py:387-403`。 | 既有行为；实现早于 #1309/#1310。 |
| 第二次 `list_skills` 未完成 | `_prepare_rows` 将三条目录中的未发布旧草稿过滤为两条后，`raw_total > len(rows)` 仍拿原始总数 3 比较过滤后的 2，误返回 `capability_discovery_truncated` 并清空发现状态；`backend/app/services/tool_runtime/orchestration_tools.py:1325,1349-1350,1454-1460`。 | #1309，`ddfc57eab2` 新增过滤调用导致的回归。 |
| `request_skill_selection` 未完成且没有卡 | 前一回执没有 `record_pending`，下一轮没有已交付候选，选择校验因此返回 `skill_selection_not_delivered/control=terminate`；`backend/app/services/tool_runtime/orchestration_tools.py:1591-1598`。 | 上述回归的后果；选择准入校验本身正确。 |
| “未能完成／生成回复时出错” | Node 终止流程拒绝失败且未提交效果的选择回执，抛出 `agent_finalizer_terminal_tool_receipt_invalid`（`agent-runtime/src/runtime/manual-drive-adapter.ts:1078-1083`），Chat 的 error finish 分支调用通用横幅（`frontend/src/components/chat/ChatView.tsx:1139-1142`、`streamFinish.ts:7-9`）。 | 上述回归触发已有失败路径；没有放宽回执校验。 |
| 两条同名 10:47 任务 | 两个会话分别接收了 10:46:18 与 10:47:38 的不同用户消息，最后活动都在 10:47，而侧栏显示 `last_message_at` 而非创建时间，因此不是一次发送双建会话；`frontend/src/components/chat/ChatSessionSidebarNav.tsx:333`。 | 未发现重复创建回归。 |

#1310 的 `12aac2f08` 未修改目录搜索、准备过滤或选择交付逻辑；本轮未找到它引入上述故障的证据。

可核对的持久化证据：

- 会话 `4ad8d8e5-28bf-4e10-9bb4-2420bc75587f`；run `agent_run_d3671b114f9049d159bb22822835bb0ac23191b091efecee`；turn 已冻结 `composer_intent=material_task`、`composer_skill_mode=prepare`，排除再次回调旧 Host 的解释。
- 三次调用依序为 `list_skills(keyword=围手术期抗菌药物预防用药合理性检查)`、`list_skills(keyword=抗菌药物 用药评价)`、`request_skill_selection(skill_ids=[2b37e769-dfcf-42e3-8e2c-32dddb510e1c])`。实际工具调用都已收到持久化回执，并非 HTTP 未送达或工具超时。
- 第二次回执的 `skills` 含目标技能与“门诊处方抗菌药物合理性检查”，却同时记录 `total=2,truncated=true,code=capability_discovery_truncated`。`domain_tool_receipts.error_code` 存的是错误说明文字；上述机器码在 `result_json.code`，不能混淆。
- 实时只读目录重放返回原始总数 3；旧项 `8dd06f8d-6546-416d-bb40-03c6a4b6972c` 为 draft，只有 1 个版本且已发布数为 0，材料投影拒绝码为 `skill_material_requirements_unavailable`；另外两项均为 published，材料投影可用。
- Host 最终 `phase=failed,terminal_reason=skill_selection_not_delivered,delivered_candidates={},pending_candidates={}`；turn 最终错误为 `agent_finalizer_terminal_tool_receipt_invalid`。
- 旧会话 `8e6bd3ff-5d99-4f31-adfc-2bc44d474e0f` 创建 10:26:38、用户消息 10:46:18、最后活动 10:47:11，消息 ID 为 `5713798a-de16-4a32-9588-d959a9465fe3`；本次会话创建 10:47:33、用户消息 10:47:38、最后活动 10:47:50，消息 ID 为 `b633d1d4-17ff-4749-844e-a379fd6c3faf`。以上为北京时间。
- `lsof` 确认实际监听进程从主仓加载：8000 PID 34568、8091 PID 35011、3000 PID 35093；stdout/stderr 位于主仓 `storage/dev-processes/`，并非假定的历史 `~/.yxdp2` 路径。`backend.log:125-151` 记录本 run 的三轮 Host start/round、202 工具受理、200 回执读取；`agent-runtime.log` 记录该 run 的 start=200。工具业务失败码以 PG 回执为准，日志没有相应 Python 抛栈。

改动文件：

- `backend/app/services/tool_runtime/orchestration_tools.py`：先在原始目录页判断分页完整性，再过滤材料不可用项；保留既有精确名称选择逻辑与真实截断拦截。
- `backend/tests/unit/test_chat_skill_recommendations.py`：新增 3 项，覆盖过滤后可选择、真正分页不完整、全过滤后空结果重试与无匹配结束。
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`：新增三轮重试场景，并增强原推荐链测试；实际走 Host 冻结/轮次、`accept_async_tool`、真实 `_dispatch` 与 `execute_agent_runtime_tool_job_sync`、PG 回执提交、新连接重读、Chat 活动投影、实际 TS parser 与推荐卡 DOM，且验证重放不重复写入、无子任务。技能目录/配置及未使用的沙箱传输为测试夹具；不伪造选择回执，不把它称为真实模型或浏览器端到端验收。
- 本报告。

验证结果：

| 检查 | 实际结果 |
| --- | --- |
| 修复前新增用例 | 2 个单测复现错误分类；PG 三轮链复现第二轮 `capability_discovery_truncated`。 |
| 相关后端，19 个模块 | **367/367**，0 失败/错误/跳过，包含推荐模块 **21/21**。 |
| 真实 PostgreSQL，两个推荐链 + 原选择完成/恢复链 | **3/3**，0 失败/错误/跳过；两项推荐链均调用实际前端解析和 DOM。 |
| 前端 chat + skill-run，104 文件 | Node runner **297/297**，0 失败/取消/跳过；旧自带 runner 的脚本按文件计一项，未与其内部 case 重复相加。 |
| 前端 `tsc --noEmit` | 退出 0，0 错误。 |
| agent-runtime `tsc --noEmit` | 退出 0，0 错误。 |
| 修复代码对本机库只读重放原始两次查询及选择 | 首次 empty、第二次 `ok=true,truncated=false` 且返回两个原可用 ID；选择目标版本成功并带“一次就诊／关注范围”材料字段，子任务数 0，连接 `transaction_read_only=on`。 |
| `git diff --check` | 通过。 |

测试日志位于 `/tmp/composer-rec-backend.log`、`/tmp/composer-rec-pg.log`、`/tmp/composer-rec-frontend.log`、`/tmp/composer-rec-tsc.log`、`/tmp/composer-rec-runtime-tsc.log`；完整前端文件列表为 `/tmp/composer-rec-frontend-files.txt`。后端模块与前端文件范围沿 D 报告的既有相关回归组扩展，PG 独立串行执行。

Now：修复分页总数与资格过滤的混用并保留全链回归。Later：若另行要求改善长中文查询召回，可单独讨论；这次失败在第二轮已找到目标，不依赖该扩展。Not needed：改技能内容、删除旧草稿、增加搜索服务、改模型或放宽选择/完成安全校验。

指定的主仓 `git worktree add` 因 `.git/refs/heads/fix/composer-recommend-flow.lock: Operation not permitted` 被沙箱拒绝。修复在 `/tmp/yxdp2-composer-rec-git` 的独立 Git 副本所建 worktree `/tmp/yxdp2-wt-composer-rec`、同名分支上完成；随交付提供 bundle/patch 与收尾脚本，将同一提交落到用户指定的主仓分支及兄弟 worktree。未 push。
