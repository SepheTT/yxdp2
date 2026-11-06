# D 批实施与验证报告

结论：**READY**。D 批代码与要求的自动化验证已完成。真实推荐的普通 member 浏览器验收由用户执行，本轮没有发起真实模型运行，也不把 DOM 测试当作真实推荐验收。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-composer-d`；分支 `feat/chat-composer-d`；基线及当前 HEAD 均为 `aed4ada8a`。未提交、暂存、推送或合并代码。

## 目标、因果链与实现

目标：有可用匹配时给出 1–3 张公开推荐卡；确认只选择精确版本、保留原文并展开材料清单；用户补齐材料后显式发送，继续走 C 的正式发起链。

已核实的问题链：C 已冻结 prepare 意图并在 Host 禁止直接执行，但实际工具执行上下文未携带该标记；工具确认分支仍拒绝 auto-enabled 候选，且输出上限仍为 20；两套旧按钮没有公开材料要求。D 修补同一条发现与准备链，没有新增执行器、模型摘要或技能业务规则。

- `material_requirements(conn, *, skill_id, version_id, current_user)` 直接调用 `skill_run_service.get_run_config_v2`，要求精确已发布版本及当前运行权限，失败不降为最新版。仅返回用途、类别、字段 label/type/required/multiple、文件限制与 `chat_prepare_supported`。不返回字段 key、完整配置、文件系统路径、字段说明/规则正文。表格子技能沿该精确 run-config 已解析的 `table_batch_entry` 读取其固定 wrapper 版本的材料投影，与 C 表格准备分支一致。
- 手动菜单通过 `listSkills({include_material_requirements:true,...})` 使用同一服务；该响应另做公开字段白名单。删除菜单为补用途而批量读取完整 run-config 的旧 hook。点击真正准备时仍由 C 的共享表单读取精确版本配置并复验权限。
- prepare 发现保留完整可用候选集合及既有发现预算，不先裁成三个再判断匹配。模型 selection、Host recovery 和 pre-dispatch fallback 均在服务端限制最多三个；优先可在聊天清单准备的候选，同类保留原顺序；被截断时带 `more_available`，前端显示“更多技能可在菜单选择”。零匹配不制造卡；发现重试耗尽后明确提示无匹配并指向技能菜单。
- prepare 的确认分支允许 `can_auto_select=true` 的候选进入确认，其他模式保留原政策。prepare 发现回执也移除旧执行配置字段，避免通过普通工具回执泄露配置。
- 新增共享 `SkillRecommendationCards`，替换 ChatView 与 AssistantTurnCard 两处旧 JSX，并删除旧编号标签函数。卡片显示用途、类别、材料必填/多份及文件限制；专用能力显示“打开运行页”。历史缺少新元数据的消息明确显示“材料要求：选择后读取”，不编造材料。
- 点击先读取并验证候选精确版本，成功才更新草稿；输入文字不变，取消不启动运行。编号仅作旧消息兼容，走同一个准备回调。失效或撤权显示明确错误，不取最新版。补齐后仍调用 C 的 `prepareSkillLaunch` / 正式 launch，携带原 `selection_source_turn_id`，不另起 Pi child。
- 未选技能的病历快捷草稿可发送 `composer_intent='material_task'` 推荐请求；当前会话保留草稿，新任务用已有首轮本地 handoff 带固定病历选择。病历 ID/版本 ID 不进入聊天请求体，只发送类型意图及用户可见文字。普通资料事实问答没有新增强制技能选择分支。
- 没有修改任何已发布技能的“对话自动选用”标记，也没有修改默认模型或供应商配置。本轮未重新查询生产库存；不把用户提供的 22 个标记全为 0 写成本轮数据库复测结果。

## prepare 不得隐式执行：实际拦截点

| 层 | 文件:行 | 行为 |
|---|---|---|
| 聊天入口 | `backend/app/api/v1/chat.py:4378` | prepare 携带旧 `requested_skill_id` 时返回 422 `skill_materials_required`，附精确版本的安全 run-config URL，不进入执行 |
| Host 默认选择 | `backend/app/api/v1/chat.py:4609`、`:4699` | prepare 不把会话默认或 requested 目标转成直接执行 |
| Host 初始执行 | `backend/app/services/agent_runtime_phase6_host_service.py:183` | `initial_selected_skill_call` 在 prepare 返回 None |
| Host 工具准入 | `backend/app/services/agent_runtime_phase6_host_service.py:350` | 轮次 0 及以后均在计数、child budget 与 dispatch 前拒绝 `run_skill`，返回 409 `skill_materials_required` |
| 实际工具上下文 | `backend/app/services/agent_default_tool_executor_service.py:481` | 将冻结的 prepare / material_task 标记传入 `RunToolContext.audit_source_context`，使工具规则实际生效 |
| 工具执行器 | `backend/app/services/tool_runtime/orchestration_tools.py:1680` | `run_skill_executor` 最前面截断 prepare；仅重新校验并返回结构化选择，早于默认/requested/auto/native 分支、child 解析和执行；无候选返回明确缺口 |
| 工具确认 | `backend/app/services/tool_runtime/orchestration_tools.py:1618`、`:1631` | 仅 prepare 放开 auto-enabled 再确认，并在服务端限为三个；没有 child 创建 |
| 前端编号与点击 | `frontend/src/components/chat/ChatView.tsx:1256`、`:1880` | 精确版本配置复验后展开材料；不清输入、不 POST 运行，编号走同一路径 |

材料要求来源函数：`backend/app/services/skill_material_requirements_service.py:7` → `backend/app/services/skill_run_service.py:353` 的 `get_run_config_v2`；该服务第 17 行处理 run-config 已固定的表格 wrapper 材料。

## 测试与证据

| 验证 | 最终结果 |
|---|---|
| D 新增后端测试 | **15/15**，含 0/1/3/7 候选、auto-enabled、两种 Host fallback、精确版本材料、表格 wrapper、菜单白名单、无权限/版本变化、默认/requested/native 不执行、轮次 0/1 Host 拦截与入口安全 URL |
| 后端相关回归 | **341/341**，15 个模块，0 失败/错误/跳过；包含上述 15 项 |
| C 真实 PostgreSQL 回归 | **17/17**，单独串行运行，0 失败/错误/跳过；原子性、幂等、撤权、批量及表格发起不变 |
| 前端 chat + skill-run 回归 | **101 个文件，Node runner 276/276**，0 失败/跳过；旧自带 runner 的脚本在 Node 中按文件计一项，不与脚本内部 case 数相加 |
| D 新增前端 DOM | **9/9**：ChatView 6 项、共享卡片 3 项；已计入上述 276 项 |
| 扩展测试 | `agentActivity` 30 个内部 case、AssistantTurnCard 8 个内部 case 通过；capabilitySelection、首轮本地材料隔离、菜单同一公开投影及现有默认材料清单测试通过 |
| TypeScript | `tsc --noEmit`，退出码 0、0 错误 |
| whitespace | `git diff --check` 通过 |

最终后端命令：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
backend.tests.unit.test_chat_skill_recommendations \
backend.tests.unit.test_tool_runtime_orchestration_tools \
backend.tests.unit.test_default_agent_capability_decision \
backend.tests.unit.test_default_agent_capability_decision_protocol \
backend.tests.unit.test_default_agent_capability_action_routing \
backend.tests.unit.test_capability_library_service \
backend.tests.unit.test_capability_library_api \
backend.tests.unit.test_capability_library_permission_matrix \
backend.tests.unit.test_agent_default_policy \
backend.tests.unit.test_agent_runtime_phase6_chat_adapter \
backend.tests.unit.test_agent_runtime_phase6_host_policy \
backend.tests.unit.test_chat_skill_run_contract \
backend.tests.unit.test_chat_composer_policy \
backend.tests.unit.test_chat \
backend.tests.unit.test_entry_audit_chat_frontend -v

# 上一条完成后单独执行：
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
backend.tests.unit.test_chat_skill_run_pg -v
```

前端在 `frontend/` 执行 `node --import tsx --test --test-concurrency=2 <files>`，files 为 `src/components/chat` 与 `src/components/skill-run` 下全部 `.test.ts/.test.tsx`；完整 101 文件列表保存在 `/tmp/composer-d-frontend-files.txt`。TypeScript 使用现有本机依赖的 `node_modules/.bin/tsc --noEmit`；工作区的 node_modules 是被 Git 忽略的依赖符号链接，未安装或修改其他工作区的依赖。

最终日志：`/tmp/composer-d-backend-final.log`、`/tmp/composer-d-pg.log`、`/tmp/composer-d-frontend-final.log`、`/tmp/composer-d-tsc-final.log`。

初次回归发现旧候选按钮文案/测试 ID、旧菜单用途抓取 fixture 与新公开投影不一致，及新共享组件缺少 React import；已分别更新对应测试与 import。最终整组重跑全部通过，无遗留基线错误。PG 未遇到 too many clients，没有通过终止他人进程解决测试环境。

## 文件清单

修改（24 个）：

- `backend/app/api/v1/chat.py`
- `backend/app/api/v1/skills.py`
- `backend/app/services/agent_default_tool_executor_service.py`
- `backend/app/services/agent_runtime_phase6_host_service.py`
- `backend/app/services/default_agent_capability_service.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/tests/unit/test_agent_default_policy.py`
- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`
- `frontend/src/components/chat/AssistantTurnCard.test.tsx`
- `frontend/src/components/chat/AssistantTurnCard.tsx`
- `frontend/src/components/chat/ChatInputArea.test.tsx`
- `frontend/src/components/chat/ChatInputArea.tsx`
- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/ChatView.turnPresentation.test.tsx`
- `frontend/src/components/chat/EntryCapabilityMenus.dom.test.tsx`
- `frontend/src/components/chat/NewTaskComposer.tsx`
- `frontend/src/components/chat/agentActivity.test.ts`
- `frontend/src/components/chat/agentActivity.ts`
- `frontend/src/components/chat/capabilitySelection.ts`
- `frontend/src/components/chat/composer-state.ts`
- `frontend/src/components/chat/first-turn.test.ts`
- `frontend/src/components/chat/first-turn.ts`
- `frontend/src/lib/api.ts`

新增（6 个，含本报告）：

- `backend/app/services/skill_material_requirements_service.py`
- `backend/tests/unit/test_chat_skill_recommendations.py`
- `frontend/src/components/chat/ChatView.recommendations.dom.test.tsx`
- `frontend/src/components/chat/SkillRecommendationCards.dom.test.tsx`
- `frontend/src/components/chat/SkillRecommendationCards.tsx`
- `tasks/chat-composer-redesign-2026-11-06/d-implementation-report.md`

## 与计划的差异、未验证项和回滚

- D 文件清单之外，必要的同链路补线是 `agent_default_tool_executor_service.py`：只冻结而不传入实际执行上下文，工具层就识别不到 prepare。新增断言证明冻结标记到达 executor；没有跨入其他 runtime。
- `NewTaskComposer` / `first-turn` 补本地材料 handoff 与 material_task 请求，落实 §3.6 的病历快捷入口；否则 C 的未选技能禁发分支会挡住推荐请求。它没有增加后端病历数据通道，也没有改变 C 的正式启动 owner。
- schemas 与 API 请求类型中的 prepare / material_task 字段已由 C 实现，D 直接复用；不为文件清单形式再造字段或迁移。公开材料类型、skills 查询参数与前端解析本批补齐。
- 没有实现结果追问、技能业务逻辑、自动启用/发布技能、自动选择开关修改、模型摘要、模型切换或新的后台服务。没有修改用户指定的七个禁止修改文件。
- 未做真实推荐浏览器验收，按用户要求留给用户。本轮 READY 表示 D 实现及自动化门槛已通过，不表示真实模型推荐质量或 A/B/C 已合并 main，也不替其他批次作发布结论。
- 回滚按 §4.D：撤回公开卡片/材料丰富字段与 D 的推荐投影，保留 C 的 Host 禁止隐式执行底线、正式发送与卡片关联。无材料元数据时从菜单显式选择；不得以开启 auto-select 代替回滚。

未读取环境文件或密钥/令牌，未选择或调用被禁模型/端点，未发起真实模型运行，未操作其他工作区的代码，也未终止或重启现有应用/走查服务。所有数据库运行测试使用现有隔离测试库与私有 schema；没有修改生产技能资产或运行数据。

## 2026-11-06 普通用户真实走查后的修复追加

**当前结论：代码回归通过；真实 D 走查链 NOT READY。** 本追加覆盖上文上一轮 READY 的适用范围：第 2–5 项已修复，第 6 项确认是旧行为而按要求不改；第 1 项已定位到共享运行链仍执行主仓旧代码，尚未调整该运行环境，不能宣称真实卡片字段已恢复。仅重启 8011 不能解决共享 Node 回调 8000 的问题。

目标：解释指定 run 的实际因果链，修复本轮确认的展示缺陷，保留 prepare 不隐式运行技能的底线，补齐执行器到持久化回执再到前端的回归；不修改技能资产、模型、共享 Node 或运行进程。

### 六项根因、处理与文件

| 项 | 根因一句话 | 本轮处理、文件 |
|---|---|---|
| 1 | 3100→8011 接受了 prepare，但共享 Node 8091 回调主仓 8000 的旧 Host，导致 prepare 未冻结、工具未生成 `material_requirements`，旧 `_selection_candidate` 又没有投影 `category`，因此新卡从源头就是旧回执。 | D 源码中三处补线已存在，本轮未在 UI 伪造或另行补查材料字段；新增 `backend/tests/integration/test_agent_runtime_phase6_pg.py::test_prepare_recommendation_executor_receipt_history_and_frontend_chain`，覆盖真实 Host→实际 `_dispatch`→真实材料投影→PostgreSQL 回执提交/重读→Chat 活动事件→实际 TS parser/卡片 DOM，证明整条链运行 D 代码时字段保留。运行环境对齐仍待处理。 |
| 2 | 第一个关键词“围手术期抗菌药物预防用药合理性检查”没有匹配，工具按既有协议要求扩大关键词重试，但活动投影把预期的 `capability_discovery_empty/control=continue` 画成失败。 | `agent_runtime_chat_activity_service.py` 将这一特定控制回执显示为中性 `no_match`，`frontend/src/lib/pi-chat-activity.ts` 和 `ExecutionTimeline.tsx` 解析并显示“未匹配／未找到匹配技能，换个关键词继续查找”；原始 failed Receipt 不改，真实执行错误和终止失败仍显示失败。 |
| 3 | `PatientRecordDraftTag` 沿用了 D 之前“先选技能并打开运行页”的提示，未同步新发送行为。 | `PatientRecordPicker.tsx` 改成“发送后会推荐能处理这份病历的技能，也可从‘技能’菜单直接选”；`SkillMaterialChecklist.tsx` 的未分配病历草稿也使用同一含义的提示。 |
| 4 | “都不用，直接处理”消费推荐并发送 `capability_selection_decision=native` 的普通 Agent 回合，而本地草稿病历的固定 ID/版本不会进入该请求，它不是正式病历运行入口。 | prepare 卡移除此按钮，提示从技能菜单选其他技能；`chat.py::_attach_capability_selection_events` 从已接受 turn 恢复 prepare 展示标记，`agentActivity.ts` 解析，`SkillRecommendationCards.tsx` 隐藏 native CTA；对本次旧 Host 缺少材料字段的回执也有效。没有新增启动请求或隐式运行路径，其他旧普通能力转换保留原行为。 |
| 5 | 共享表单把批量执行的默认限额也当作单份 `encounter` 字段的提示，未按字段类型过滤。 | `SkillRunMaterialForm.tsx` 仅为 `list<encounter>` 开启上限展示，`RecordPicker.tsx::RecordSelectionSummary` 的紧凑和完整布局均遵守；单份字段旁不显示 300 份，既有正式批量发起能力不变。 |
| 6 | 弹窗在 `while(true)` 中顺序拉取全部 200 条分页，直到全部结束才调用 `setEncounters`，该实现早于 A–D。 | `git show 7411de09e:frontend/src/components/chat/PatientRecordPicker.tsx` 已包含相同全量循环；A/B 变更没有改这段逻辑。本次日志确认 offset=0、200 连续请求，但日志没有每请求耗时，不能精确拆分用户观察到的约 30 秒；按用户要求报告、不改分页。 |

### 第 1 项的现场证据与边界

会话：`866a4de2-e626-45e3-8bc8-01ac8d6191dc`；run：`agent_run_43744bf883545469be9f8d290df2884bdbc62cecf4fe87d5`。生产库仅以 `BEGIN READ ONLY` 查询，没有修改任何记录。

| 层 | 本轮查到的事实 |
|---|---|
| 接受请求 | `chat_agent_turns.dispatch_context_json` 中 `composer_skill_mode="prepare"`、`composer_intent="material_task"` 均存在。 |
| Host 冻结 | 同一 run 的 `agent_host_runs.frozen_target_json` 连字段 key 都没有，排除前端请求遗漏、UI parser 丢弃的解释。 |
| 工具发现 | 第二次 `list_skills` 返回 2 个候选，含 category 和旧 launch/completion 配置，不含 D 的公开材料投影，与主仓旧代码一致。 |
| 选择回执 | `domain_tool_receipts` 中 `request_skill_selection` 的候选没有 `category/material_requirements`；Node 持久化的 toolResult 同样缺失，字段不是在消息保存时丢的。 |
| 活动/前端 | `_attach_capability_selection_events` 直接读取已授权 Receipt 的 selection，未删这两个字段；`agentActivity.ts` 对缺失值得到 undefined，卡片才显示“其他／选择后读取”。 |
| 实际进程 | `lsof` 确认 8000 PID 57110 的 stdout 是主仓 `storage/dev-processes/backend.log`，8011 PID 20121 的 stdout 是用户给出的走查日志；前者第 380/389/396 行记录该 run 的 `/host/start`，第 382/391/398 行记录 3 轮 Host round，且同样记录工具回执请求。 |
| 代码核对 | 只读核对主仓 Host/工具执行器/编排工具：没有 D 的 composer/material 字段补线，旧 `_selection_candidate` 确实没有 category；工作区 D 的对应实现完整。 |

共享 Node 使用进程级 `pythonGatewayUrl` 构造 Host/工具网关（`agent-runtime/src/runtime/agent-runtime.ts`），浏览器访问 8011 不会改变该回调归属。**本轮没有修改或重启 agent-runtime，没有改主仓代码或共享 worker，没有通过历史回执重写来掩盖运行环境不一致。** 第 1 项真实验收需要让 Host 与工具执行进程实际加载 D 版本；这会涉及用户明令保留的共享运行环境，留给用户安排，不能记为本轮完成。

### 回归测试与验证结果

| 验证 | 本轮结果 |
|---|---|
| 后端相关单测，19 个模块 | **370/370**，0 失败/错误/跳过。包含 D 专用 **18/18**（原 15 项＋本轮 3 项），以及原始回执不变、真实失败不被掩盖、旧 Host 回执恢复 prepare 标记的断言。 |
| 真实 PostgreSQL 链路 | **2/2**，私有测试 schema；新增上述跨语言全链路 1 项＋既有 selection qualification/hydration 1 项。未连接共享 Node、未调用模型，测试中仅库存/run-config 与未使用的沙箱传输被替代；Host、实际工具 dispatch、材料白名单服务、状态保存、PG Receipt 和 Chat/前端投影为真实实现。 |
| 前端 chat＋skill-run | **102 个文件，Node runner 282/282**，0 失败/跳过；本轮新增 6 个 Node case（重试展示 2、草稿提示/单多份布局 3、prepare 无 native 按钮 1）。 |
| mapper | 实际脚本 **31 个内部 case** 通过，新增旧回执 prepare 解析；该脚本在上述 Node runner 中按一个文件计数，不重复相加。后端桥接检查也已再次调用此脚本通过。 |
| TypeScript | `frontend/node_modules/.bin/tsc --noEmit`，退出码 **0**、0 错误。 |
| 空白检查 | `git diff --check` 通过。 |

扩展回归发现 `test_agent_activity_terminal_frontend.py` 把 mapper 用例数写死为 29，而上一轮 D 已增加到 30；本轮改为验证非零通过数、0 失败及子进程退出码，不再把正常新增用例视为失败。最终 370 项整组重跑通过。

本轮日志：

- `/tmp/composer-d-followup-backend-final.log`
- `/tmp/composer-d-followup-chain-final.log`
- `/tmp/composer-d-followup-frontend-final.log`
- `/tmp/composer-d-followup-frontend-files.txt`（102 个测试文件列表）
- `/tmp/composer-d-followup-tsc.log`

后端单测沿用上文命令的 15 个模块，再加入：`test_agent_runtime_chat_activity_service`、`test_agent_capability_selection_control`、`test_pi_activity_capability_gate_step`、`test_agent_activity_terminal_frontend`。PG 链路命令：

```bash
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
backend.tests.integration.test_agent_runtime_phase6_pg.AgentRuntimePhase6PostgresTests.test_prepare_recommendation_executor_receipt_history_and_frontend_chain \
backend.tests.integration.test_agent_runtime_phase6_pg.AgentRuntimePhase6PostgresTests.test_request_skill_selection_control_qualifies_and_hydrates_from_receipt -v
```

前端沿用上文 `node --import tsx --test --test-concurrency=2 <files>`，files 由 chat/skill-run 下全部 `.test.ts/.test.tsx` 枚举。没有把 DOM 或隔离 PG 测试宣称为当前共享运行链的真实浏览器验收。

### 本轮实际改动文件（在上一轮未提交 D 改动之上）

- 后端：`backend/app/api/v1/chat.py`、`backend/app/services/agent_runtime_chat_activity_service.py`。
- 后端测试：`backend/tests/unit/test_chat_skill_recommendations.py`、`backend/tests/unit/test_agent_activity_terminal_frontend.py`、`backend/tests/integration/test_agent_runtime_phase6_pg.py`。
- 前端：`ExecutionTimeline.tsx`、`PatientRecordPicker.tsx`、`SkillMaterialChecklist.tsx`、`SkillRecommendationCards.tsx`、`agentActivity.ts`（均位于 `frontend/src/components/chat/`）；`frontend/src/components/skill-run/RecordPicker.tsx`、`SkillRunMaterialForm.tsx`；`frontend/src/lib/pi-chat-activity.ts`。
- 前端测试：chat 下 `SkillMaterialChecklist.dom.test.tsx`、`SkillRecommendationCards.dom.test.tsx`、`agentActivity.test.ts`；新增 `PiChatExecutionRail.discovery.dom.test.tsx`。
- 本报告。共 18 个文件；不含上一轮已有但本轮未再改动的 D 文件。

Now：第 2–5 项代码修复及上述回归完成；第 1 项等待运行链加载 D 代码后重新真实走查。Later：旧病历弹窗分页另行优化。Not needed：为本问题修改模型/检索匹配策略、前端另补材料字段或改写历史回执、扩大到共享 Node 路由改造。

未提交、暂存、推送或合并，HEAD 仍为 `aed4ada8a422cc0da5b42996dafa1326d78cacf6`；未读取任何环境密钥文件，未修改七个禁止修改文件或 agent-runtime，未终止/重启任何现有服务。
