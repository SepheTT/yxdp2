# enhanced 多药问题：受控动作越界恢复

状态：**READY（代码与离线验收）**。历史第 16 轮具体 action 已被旧网关清空，无法从现有材料补证；同题真实复跑未执行，不能据此宣称真实回答质量或耗时改善。

## 目标与边界

目标：已提供 `document_source_quote` 时，模型选择本轮未开放的动作，必须由现有 Host 状态机拒绝，返回可恢复协议反馈或受控失败结果；不得在模型运输层直接使整轮失败。完成条件：原始允许集上的 Query/Find 越界回归通过；Host 不执行被拒动作、不丢失已交付完整单元；纠正后仍需 Explain/Review 才能发布；持续越界和耗尽预算诚实收尾；平台验收零跳过及 test-all 通过。

| Now | Later | Not needed |
| --- | --- | --- |
| 网关转交动作校验；反馈与最终允许集一致；必要回归 | 固定代码的同题真实复跑；历史原始响应的外部补证 | 模型、预算、证据门调整；检索性能重构；服务重启或部署 |

工作区 `yxdp2-wt-enhact`，分支 `fix/enhanced-action-not-offered`，起始 HEAD `2d9a867343cc13ac47047ecb5e4639188083897d`（包含用户指定的 `22fb839a8` 和 #824）。初始只有用户的 `.codex-out/` 未跟踪目录。没有 commit/push、主仓文件变更、服务重启、SSH 或业务库写入。

## 原始诊断：事实与缺口

本次 PG 查询连接均设置 `default_transaction_read_only=on`；读取 `agent_runtime.agent_entries / agent_events / agent_registers`、`agent_run_bindings`、`domain_tool_receipts`、`llm_call_audit`，并核对主仓 `storage/dev-processes/backend.err.log` 与 `agent-runtime.log`。最小证据汇总见 [original-summary.json](../evidence/enhanced-action-not-offered/original-summary.json)。原始 PG 快照留在本工作区 `.codex-out/enhact-evidence/`，不作为提交材料。

- 会话 `ea29dca8-f941-4d87-b023-509722c9e83b`，Runtime session `agent_chat_73c45c99ac53506fb9abd5008a6e926a`，run `agent_run_33e0077cb9286e0200d7cbaa18770dbe998c9b27ba3d9c16`。
- 16 份 audit 均为 `qwen3.8-27b / default_agent_turn_v1`，与用户报告一致，不是换模型或错误路由造成的终态失败。
- **失败在第 16 次模型调用返回后、工具执行前**。阶段是最后一次受控 Find 的继续阶段，不是证据 Review，也不是父级 completion decision。第 15 轮模型动作是 `find("窦性停搏")`，Host 返回 `agent_controlled_repeated_read_request`。
- 当时 `document_source_quote.parameters.properties.action.enum` 与最后反馈的 `allowed_actions` 都是 **`[explain, read, stop]`**，不存在 schema/允许列表彼此不一致。允许集已按剩余完成链容量去掉 Find。
- 最后一份持久 ToolReceipt 确认：本地起始父轮 2、当前父轮 15，本地模型已用 13 次，工具动作 13 次，剩余模型/工具各 3；Find→Read→Explain→Review 需要模型/工具各 4，不能再开放；Read→Explain→Review 各需 3，仍可开放。Query 另有 `query_no_progress_count=2`，不能借改写 query_text 重开。此处不是预算误判，修复不改变这些成本和上限。
- `context.tools` 是：`task_create, task_get, task_list, task_update, create_rich_artifact, document_source_quote, execute_command, list_files, list_skills, read_file, request_skill_selection, run_skill, web_fetch, web_search, write_file`。不是整组工具关闭。
- 最后反馈却写着 `Change the keyword or use a still-unread Host-issued read_ref ...`。**Find 已关闭而指令仍建议换关键词，是可直接证明的宿主反馈矛盾**，可能诱导越界导航。
- Node 旧网关 `hasUnofferedControlledAction` 发现动作不在本轮 enum 中，把模型响应变成 `stopReason=error`，同时清空 `content`；Host 因此没收到请求，无法使用已有的 `agent_controlled_tool_transition_invalid` 恢复路径。PG 终态、SSE 与失败码一致：`failed / agent_controlled_action_not_offered`，没有 FinalizationReceipt/CompletionReceipt，也没有采用文档。
- **原始第 16 轮具体 action 字段无法从现有材料恢复。** 最后 audit 是 `llma_d63c2f9161a74a308b48ef7f3bda73f6`，logical call `f68119f5-4dcb-4b3d-aa72-6bd036a3f6a3`，HTTP 200；但网关清空拒绝响应后，消息、事件与 access 日志都没保存原始参数。因此只能确认请求工具是 `document_source_quote` 且 action 不属于上面三项；不能把 Query 或 Find 写成已证实的最后动作，也不能证明模型的具体动机。离线覆盖两种可能的导航越界。

### 341.479 秒花在哪里

| 部分 | 耗时 | 证据/解释 |
| --- | ---: | --- |
| 16 次模型调用 | 277.844 秒 | `llm_call_audit.elapsed_ms`，全部 HTTP 200；第 12 次 93.053 秒，第 13 次 43.770 秒，最后一次 25.095 秒 |
| 13 次原文工具 | 46.540 秒 | SSE 最终 activity 的 action duration；4 次 Query、9 次 Find，没有 Read/Explain/Review |
| 其余宿主、持久化和传输等 | 17.095 秒 | 总耗时扣除上述两类；残差不能进一步归因于某个子阶段 |
| 总计 | 341.479 秒 | 最终 activity `duration_ms=341479`，与用户记录约 342 秒一致 |

终态失败是协议处理问题；耗时主项是模型请求。本次没有调整任何性能参数，不能宣称真实问题响应提速。

## 最小修复与安全边界

1. `agent-runtime/src/providers/yxdp-python-gateway.ts`：已提供的受控工具保留原始模型调用和 audit receipt，通过正常工具流程交给 Python。Python 从当前持久状态和上次 Host 允许集进行动作准入，拒绝后返回现有 recoverable receipt；不新增运输层重试、不执行被拒动作、不扩大模型可见 enum。
2. `backend/app/services/agent_controlled_excerpt_tool_service.py`：重复读取反馈在 `_budgeted_result.measured(actions)` 中按**最终预算/输入筛选后的动作集**生成。Find 被移除时明确说 Find 已关闭，Read 仍允许时只建议未读的 Host read_ref；继续禁止把查找失败解释为整份原文没有相关内容。
3. 不存在的受控工具仍在网关被拒绝；父级决策仍执行精确 schema 校验；Review 的完整性、运输失败处理、来源与完整单元校验、引用绑定、重复读取收敛均保留。编译产物 `agent-runtime/dist/providers/yxdp-python-gateway.{js,js.map}` 与测试对应产物同步更新。

## 回归与验收

- 新增 `backend/tests/unit/test_enhanced_action_not_offered.py`，manifest **末尾追加**。五项构造场景分别验证：非法 Query 不检索且纠正后可审查发布带引用的部分回答；重复 Query 合法关闭；已收敛读取不能重开；最终预算关闭 Find 时不再建议换词；耗尽预算不承诺恢复。完整证据链使用现有 Host 候选/审查/发布代码，存储和模型决策为构造数据，不是临床答案质量或真实端到端证明。
- Node 网关覆盖已提供工具的 Query/Find 越界、原始参数/audit 保留、Host 反馈进入下一正常模型轮、无隐式运输重试、未提供工具隔离和父级动作隔离。修改后的动作测试在旧网关先失败 2 项，见 `node-before.log`。
- 新增五项 Host 回归已通过，见 `focused-python.log`。Node 完整回归 **271 项通过、0 失败、0 跳过**，耗时 90.163 秒，见 `node-all.log`；`tsc --noEmit` 与编译通过。平台验收 **2,052 项通过、0 失败、0 错误、0 跳过**，耗时 606.802 秒，见 `platform.log`，包括最终版五项新增回归。
- `bash scripts/test-all.sh` **退出 0**：后端运行 14,378 项，0 失败、0 错误、114 跳过，耗时 1,552.779 秒；HMAC proxy **3 项通过**。跳过的是既有 opt-in、真实数据/外部原始捕获包、主机进程元数据或退役路径等检查，详见 `test-all-skips.json`；没有改 skip 条件或略过本次新增测试。此结果不冒充后端全套零跳过。
- 首次 Node 全套有一个 JSON Review fixture 在测试引导前加载默认 PG 配置，隔离保护拒绝了该连接；记录在 `node-all-env-rejected.log`。为测试进程显式设置 `PG_DSN=$TEST_PG_DSN` 后重跑全套通过，没有改产品或测试代码来规避保护。
- 使用本机 `enhact_20261009_test`，两套验收顺序执行。启动前 `pg_stat_activity >=60` 时每分钟重新检查，计数记录在 `capacity.log`。Node 全套使用锁定 Node `v22.19.0`，按文件串行执行，避免增大连接争用。
- 两套 Python 验收的数据库连接隔离日志均只有 `enhact_20261009_test`。全部检查结束后确认该库连接数为 0，执行 DROP，再查 `pg_database` 数量为 0，见 `database-cleanup.log`。没有终止其他工作区连接。最终 HEAD 仍为起始 SHA，index 为空，`git diff --check` 通过。

离线行报告 Host 协议/发布层状态与 `protocol_error.code` / `retrieval_meta.failure_kind`，不把它们冒充 Native 整轮 `status/error_code`。

| 对比 | 观测层状态 / 原因码 | 耗时 | 回答与缺口 |
| --- | --- | ---: | --- |
| 用户原始真实运行 | `failed / agent_controlled_action_not_offered` | 341.479 秒 | 没有可用回答，采用文档 0 |
| 修复后构造动作回归 | Host 返回 `protocol_error_recoverable / agent_controlled_tool_transition_invalid`；纠正后 `published / partial`；反复 Query 收尾 `insufficient_evidence / agent_controlled_repeated_query_no_progress`；收敛后 Find 收尾 `execution_failed / agent_controlled_reading_no_progress` | 离线测试耗时见日志，不与模型运行对比 | 有已绑定引用的部分回答和已读范围缺口；Explain 不能直接发布 |
| 修复后同题真实运行 | **未执行（0/2）** | 未测 | 运行服务仍是 main，未部署本工作区修复；写入业务库或重启服务不在本次约束内 |

真实复跑为可选验证，未用离线通过替代真实药品说明书覆盖度、逐问答案质量或耗时结论。历史精确越界 action 是仍需原始 capture/trace 补证的缺口。
