# 材料准备零匹配修复与取证

目标：`prepare + material_task` 在两次完整发现均无可用候选后，由平台确定性结束为“无可用技能”；不得进入文件、病历、知识检索或资料问答执行。复用现有选择回执、历史恢复和推荐卡体系。完成条件已通过独立 PostgreSQL、DOM 和运行时回归验证。

## 原会话证据（业务库只读）

- 会话：`4991b4f3-00f8-48ba-a05c-46e65a15d60b`。
- Turn：`chat_turn_1dca8e30771496192f7f9f210d8226cddb286def40dbe248`。
- Run：`agent_run_1dca8e30771496192f7f9f210d8226cddb286def40dbe248`。
- Attempt：`01a1aedf-64f0-7291-aaab-322beb0219b5`。
- 用户：`cd9ddd6f-7837-4748-9e2d-91b317953f02`，数据库当前角色 `member`。
- `chat_agent_turns.dispatch_context_json` 与 `agent_host_runs.frozen_target_json` 都保存了 `composer_skill_mode=prepare`、`composer_intent=material_task`。实际 list_skills 回执带 prepare 的 `selection_policy`，证明标记到达实际工具。传递 owner 是 `agent_default_tool_executor_service.py` 原 481–482 行。
- Host 最终 10 轮，发现调用 2 次、子运行 0 次；能力状态为 `phase=delivered, terminal=false, pending_candidates={}, delivered_candidates={}`。

| 顺序 | 实际工具 / invocation | 持久化结果 |
|---|---|---|
| 1 | list_skills / `01a1aedf-7a07-7291-aaab-323920fd809f` | keyword=围手术期抗菌药物预防用药合理性检查；failed；`capability_discovery_empty`；`skills=[]`；`control=continue` |
| 2 | list_skills / `01a1aedf-83de-7291-aaab-3242cd1ee4d6` | keyword=抗菌药物 用药 审查；succeeded；`ok=true`；`capability_discovery_no_match`；`skills=[]`；`control=continue`；没有 terminal |
| 3–5 | list_files / `9608…`、`af12…`、`b877…` | 分别列 `/input`、`/work`、`/output`，全部 `entries=[]`。UI“查看文件”实际是列目录；没有 read_file 或实际读病历回执。 |
| 6 | document_source_quote / `01a1aedf-dbf7-7291-aaab-32745a68d382` | completion_review 要求继续取得依据 |
| 7 | document_source_quote / `01a1aedf-f89a-7291-aaab-327f551482f2` | query 执行失败，`agent_source_read_consumption_partial_unknown`，生成 retrieval_failed 固定发布结果 |
| 8 | document_source_quote / `01a1aee0-3bd2-7291-aaab-3292dba22c1c` | completion_review，`default_agent_composable_evidence_unavailable_v1`，terminate |

日志对应主仓 `storage/dev-processes/backend.log` 原 170–172 行（Host/首轮）、230–252 行（query 接受、轮询、后续轮）、264–266 行（最终发布/完成验证）；Node `agent-runtime.log` 原 27785–27789 行对应同一 run 的 prepare/start。没有杀或重启服务。

现场状态差异：本次只读复查以用户 UUID 作为 X-User-Id 调用 `GET /api/v1/skills?active_published=true`，当前返回 18 项；以用户名传 header 会 401（debug 入口要求持久化 user_id）。因此不能把走查时报告的“0 个技能”当作此刻库存事实。原 run 两次零候选有实际回执证明；“权限内零技能”另外用真实 PG 的其他用户私有技能及零安装关系覆盖。

## 根因（行号对应基线 2548c2472）

1. **零匹配只有文案，没有控制语义。** `backend/app/services/tool_runtime/orchestration_tools.py:1539–1544` 对空集合 record_pending，只加 code/display 文案；`agent_tool_result_projection_service.py:17–24` 对非 terminal 结果归一化为 continue。因此第二次发现既不终止，也不强制选择结果。
2. **prepare 只阻止 run_skill。** `backend/app/services/agent_runtime_phase6_host_service.py:347–351` 只拦子技能；`agent_default_tool_spec_service.py:503–518` 继续发布文件工具并加入 document_source_quote。原 Host 实际冻结的 15 个工具中包含 list_files/read_file/execute_command/document_source_quote 等。`tool_runtime/registry.py:236–266` 没有 prepare 白名单；空发现被 delivered 后，旧原生路径规则允许继续工具。document_source_quote 又在 `agent_default_tool_executor_service.py:439–463` 直接分派，绕开通用 registry。标记存在不等于执行边界已收紧。
3. **最终兜底漏掉完整空集合。** `backend/app/services/agent_default_finalizer_service.py:612–630` 只对“有候选”或“不完整/失败”发现生成能力状态；第二次 `ok=true, skills=[]` 两者都不满足，继续进入 QFO 的发布/核验路径。`agent_runtime_chat_adapter.py:1173–1182` 又从接受回合的 answer_mode=enhanced 生成核验展示，导致“状态未知”尾巴。
4. **现有前端无法表示空选择。** `frontend/src/components/chat/agentActivity.ts:349,409` 仅认 ambiguous/confirmation_required 并跳过空候选；`SkillRecommendationCards.tsx:36` 对空候选直接返回 null。原 API 的 `_attach_capability_selection_events` 也只查询 request_skill_selection/run_skill，不查询 list_skills。
5. **“搜索授权文档”失败的可证边界。** 回执 `_host_execution.query` 显示 embedding=remote_ok、reranker=remote、retrieval_status=complete、retrieval_elapsed_ms=4050.3，最后 stage=unit_validation；不是一条“未命中”回执。消费快照为 prior=(0,0)、cumulative=(1,673)、status=partial_unknown；`source_read_lifecycle_service.py:63–69` 在已消费且未 read_complete 时产生该状态；`agent_default_tool_executor_service.py:630–633` 据此覆盖工具结果并拒绝成功。`agent_controlled_excerpt_tool_service.py:5720–5723` 会捕获原始读取/校验异常，executor 的覆盖丢失其原始 code；现存日志未记录原始异常，不能进一步声称某个具体源文档、网络或模型导致失败。本修复切断进入该执行链的错误路由，不改资料问答 owner。

## 改动文件

| 文件（相对仓库根） | 改动 |
|---|---|
| backend/app/services/agent_material_prepare_policy.py | 单一材料发现白名单、意图谓词、固定缺口文案 |
| backend/app/services/agent_default_tool_spec_service.py | 材料准备仅返回 list_skills/request_skill_selection，优先于文档执行规格 |
| backend/app/services/agent_runtime_phase6_host_service.py | 冻结最小工具集、不建 QFO 合同；预约前拦执行工具 |
| backend/app/services/agent_default_tool_executor_service.py | 真正分派前再拦（含旧宽规格快照）；发现阶段不 staging/读取材料 |
| backend/app/services/tool_runtime/registry.py | 同一意图过滤工具 schema，并拦直接 dispatch |
| backend/app/services/tool_runtime/orchestration_tools.py | 完整发现重试耗尽且零候选时终止为既有 request_user_selection，reason=no_match；严格回执识别复用于完成验证 |
| backend/app/services/agent_default_finalizer_service.py | 从持久化回执确定文案，丢弃模型自行处理材料的候选答案；准备回合不发布资料结果 |
| backend/app/services/agent_runtime_chat_adapter.py | 最小初始 grant、准备提示、无匹配历史不标增强核验 |
| backend/app/api/internal/agent_runtime.py | Host/start 返回本回合材料工具限制，供 Node 执行 |
| backend/app/api/v1/chat.py | 通过原选择事件恢复 list_skills 的已验证无匹配回执 |
| agent-runtime/src/providers/yxdp-python-tool-gateway.ts | 按 run/attempt 读取 Host 限制，过滤模型工具与提示；工具执行前拦截 |
| agent-runtime/src/runtime/agent-runtime.ts | 模型请求应用 Host 的准备限制，准备阶段不进入 QFO 解释/核验流程 |
| agent-runtime/src/runtime/default-agent-local-tools.ts | Node 本地工具也受同一限制 |
| frontend/src/components/chat/agentActivity.ts | 识别 no_match 空选择并给出正确标题 |
| frontend/src/components/chat/SkillRecommendationCards.tsx | 在原组件渲染明确缺口及技能菜单/管理员指引，无虚构候选按钮 |
| backend/tests/unit/test_chat_material_prepare.py | 8 项准备隔离、零匹配、完整性、绕过及普通问答保留回归 |
| backend/tests/integration/test_agent_runtime_phase6_pg.py | 新增 2 项 Host→accept→实际工具→PG 回执→finalize→completion→历史恢复链，含真实权限内零技能用户 |
| agent-runtime/src/test/material-prepare-tools.test.ts | 工具隐藏/执行阻断、回合隔离 2 项 |
| frontend/src/components/chat/SkillRecommendationCards.dom.test.tsx | 无匹配恢复与非法空选择 2 项 DOM/解析回归 |
| frontend/src/components/chat/ChatView.recommendations.dom.test.tsx | 真实 ChatView 历史恢复渲染 1 项 |
| tasks/chat-composer-redesign-2026-11-06/no-match-fix-report.md | 本报告 |
| tasks/chat-composer-redesign-2026-11-06/finish-no-match-commit.sh | Git 写入被拒后的校验与提交脚本 |

边界：普通事实问答当前也携带 prepare，故发现专用限制使用 **prepare + material_task**；prepare 对 run_skill 的原守卫继续保留。没有改技能自动选用标记或业务技能。没有新增渲染体系、数据库表或运行器。

## 已完成验证

| 验证 | 结果 |
|---|---|
| 后端 10 个相关单测模块 + 完整 phase6 PG 集成模块 | **241/241**，0 失败/错误/跳过；其中真实 PG 集成 **69/69**，新增零候选/零权限各 1 项 |
| 前端 11 个相关文件 | Node runner **32/32**，0 失败/跳过；旧脚本内自行计数的 case 不重复相加 |
| agent-runtime 相关发现/Host/Review、容量、adapter、deadline 回归 | **103/103**（两组 78+25），0 失败/跳过 |
| frontend tsc --noEmit --incremental false | 通过 |
| agent-runtime tsc --noEmit | 通过 |
| git diff --check | 通过 |

测试只连接 loopback 的 `pharmacy_review_test`，每个 PG 集成用例在私有 schema；不写业务库，不调用真实模型/检索供应商。Node 测试使用 Node 22。依赖仅装入本工作区，前端 npm 下载 ECONNRESET 后从主仓只读复制现有 node_modules；未修改主仓依赖。

日志：`/tmp/yxdp2-nomatch-backend-final.log`、`/tmp/yxdp2-nomatch-frontend-final.log`、`/tmp/yxdp2-nomatch-node-second.log`、`/tmp/yxdp2-nomatch-node-additional.log`。初轮测试曾因新测试缺 fixture runtime_run_id、TS 事件必填字段及 Node 测试 DSN 未设而失败，修正后上述最终组全部通过。

Now 已完成：确定性无匹配、两层执行限制、模型工具集合限制、既有卡片/历史恢复、必要回归。Later：现存 QFO 原始读取异常的独立取证/可观测性，受本任务禁止修改文件约束，本次不展开。Not needed：调整自动选用开关、某技能特例、修改病历选择器、重启或部署。

READY（源码与独立测试）。本机运行中的主仓未更新/重启，未将单测或私有 PG 验证声称为运行中 UI 已修复。

## Git 收尾

最终 `git add` 被文件系统沙箱拒绝：无法创建主仓共享元数据下的 `.git/worktrees/yxdp2-wt-nomatch/index.lock`（Operation not permitted）。没有提交号，没有 push。`finish-no-match-commit.sh` 是用户要求的收尾脚本：执行前校验工作区/分支/基线、所有实现与报告文件 SHA-256、无其他暂存文件；仅暂存本报告所列文件与脚本自身，创建 fix: 提交，末行为指定 Claude-Session。任何文件并发变化都会停止，避免提交未经本轮验证的内容。
