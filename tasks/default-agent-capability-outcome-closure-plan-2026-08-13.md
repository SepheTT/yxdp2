# Default Agent 能力候选与终态闭环修复计划

- 日期：2026-08-13
- 状态：READY FOR USER CONFIRMATION — Claude final closure `APPROVE`
- 当前取证分支：`codex/langextract-anydoc-grounded-capability`
- 当前取证 HEAD：`a36eb44bef8b6a242731db0aae2363691799736a`
- 实施授权：**未授权**
- 生产文件修改：**本计划阶段禁止**

## 0. 决策摘要

### 唯一目标

让 Default Agent 对执行型请求形成一个宿主可验证的闭环：只向模型和用户交付当前确实可执行的能力候选；候选需要用户确认时显示真实 CTA；能力存在但当前不可由 Default Agent 执行时确定性终止并说明原因；终态失败不得写成成功。

### 可测完成条件

以下五类场景同时通过，且不放松现有 completion contract、权限、版本冻结和 evidence gate：

1. **唯一可自动选择能力**：下一轮只允许执行已交付且重新校验仍可用的精确版本，成功结果保持现状。
2. **多个可执行能力**：产生可点击/可序号选择的结构化 CTA；活动状态显示“等待选择”，不显示“已完成”或“部分步骤失败”。
3. **只有不可委派能力**：第一次 focused query 复用现有发现预算要求换词；第二次仍只有不可委派匹配时，不产生选择 CTA、不调用 `run_skill`、不降级为原生复刻，确定性返回“当前不可自动执行”，父 Run 持久化为 `failed`。
4. **完全没有匹配能力**：保留现有一次差异关键词重试；两次完整空结果后才允许现有 native fallback。
5. **子能力或编排终态失败**：`trace.terminal_result.ok=false` 或等价失败终态使父 Run 为 `failed`，保留安全的失败输出和 trace，不追加成功完成事件。

### Now / Later / Not needed

**Now**

- 修正 Default Agent 专用候选投影与零可执行候选终态。
- 修正 runtime 对失败 terminal payload 的状态映射，并让 Chat 保留已持久化失败上下文。
- 修正 Chat 活动状态和候选计数语义。
- 补齐平台级单测、前端投影测试与真实运行证据脚本。

**Later**

- 普通用户目录中的测试/样板能力治理与历史数据清理。
- 为 Default Agent 原生文件生成建立独立的逐请求 deliverable contract；本次仍依赖现有 Artifact/child completion receipt，不新增意图 DSL。
- 是否新增独立 `awaiting_user` 数据库状态；本次用现有成功 Run + 结构化 selection event 表达等待用户，避免数据库迁移。

**Not needed**

- 不写 PPT、翻译、通讯录等场景关键词路由。
- 不修改任一 Skill 的提示词、资产或 completion contract 来掩盖平台问题。
- 不放宽 `can_delegate`、V3 completion contract、权限、版本冻结或证据门禁。
- 不新建通用路由器、场景 DSL、治理平台或新 runtime。

## 1. 需求理解与平台接线结论

### 任务类型

现有 Default Agent 平台协议修复；不是新建/改造业务 Skill。

### 目标 / 输入 / 输出

- 输入：Default Agent 收到的一轮自然语言执行请求，以及实时能力目录投影。
- 输出：直接回答、结构化能力选择、宿主验证的执行结果、明确不可执行四类之一。
- 正确性标准：模型正常结束不等于用户目标成功；候选可执行性和终态均以宿主事实为准。

### 硬判 / 非硬判 / 证据要求

- 硬判：`can_launch`、`can_delegate`、`resolved_version_id` 一致性、completion receipt、父 Run 终态。
- 非硬判：哪个候选在语义上更匹配；仍由模型在宿主交付的可执行集合内判断。
- 证据：代码 owner、Run/event/trace 数据和真实 Chat smoke；模型文案不作为完成证据。

### 主执行轨

- 现有 `default_chat_agent` runtime adapter。
- `deep_agent` + `tool_runtime_v1`。
- 现有 `list_skills` / `request_skill_selection` / `run_skill` 编排工具。

### 库存与复用

- 复用 `capability_library_service.list_capability_library()` 的统一可见性、运行策略、入口和 completion contract 投影。
- 复用 `CapabilityDecisionState` 的 pending → delivered、结构化选择和终态保护。
- 复用 `revalidate_delivered_candidates()` 的实时版本/权限/委派复核。
- 复用 `general_runs`、`general_run_events` 和 `trace.terminal_result`，不新增表。
- 复用前端 `capabilitySelection.ts` 的 CTA 和精确 `requested_skill_id` 回传。
- 不创建 Skill、package、template 或新 runtime adapter。

### 已查询的现场事实源

- `backend/app/services/capability_library_service.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/app/services/tool_runtime/capability_decision_state.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/api/v1/chat.py`
- `frontend/src/components/chat/agentActivity.ts`
- `frontend/src/components/chat/capabilitySelection.ts`
- `scripts/default_agent_capability_decision_smoke.py`
- 本地 `GET /api/v1/capability-library`、Chat session API、`general_runs` 与 `general_run_events`。

## 2. 已证实的因果链

### 复现事实

Chat session `5ea1c134-e7ee-4125-a8ff-7930702963b4` 的用户请求是“帮我做一个介绍济南的 PPT，10页”。父 Run `77c86f14-e1cc-4542-a342-cbc5e82eb4ce`：

1. `list_skills("PPT 幻灯片 演示文稿")` 返回 6 个目录匹配项。
2. 6 项均 `can_launch=true`，但全部 `can_delegate=false` / `runnable=false`，原因均为 `completion_contract_missing`。
3. 模型先调用 `task_create`，被 `capability_discovery_required` 控制转移拦截。
4. 模型再调用 `run_skill(pptx-generator2)`，宿主返回 `skill_candidate_not_delivered`，`terminal_result.ok=false`。
5. 没有启动 Child Run、没有 Artifact，但父 Run 被写为 `status=success` 并追加 `completed` 事件。
6. Chat 文案称“需要你选择”，但没有 `request_skill_selection`/`capability_selection_required` 事件，因此没有 CTA。

### 平台范围

2026-08-13 本地目录投影共有 2040 个可见能力：

- 1044 个 `child_run` 能力 `can_launch=true` 但 `can_delegate=false`；其中 967 个缺失 completion contract，77 个是 legacy contract。
- 查询“PPT”“翻译”“通讯录”“网页”均能复现“目录有匹配，但无可委派 Child”的形状。
- 查询“病历质控”同时存在 `entry_shell` 和不可委派 Child，说明修复必须保持两种执行路线的区别。

### 根因

`list_skills` 的文字契约声称返回 Default Agent 可调用能力，但实现把目录匹配项全部交付给模型；真正执行时才用 `can_launch && can_delegate && version unchanged` 重新过滤。零可执行候选没有独立终态，模型仍可走到错误调用。

父 Run 写成成功的缺口不在 `general_task_service`：该层已经用 `_runtime_result_terminal_status()` 把 runtime `result.status != success` 映射为 failed，并已有 race-safe 的失败写库和 `failed` 事件。真正缺口在 `deep_agent_tool_runtime_service`：`terminal_status` 默认是 success，现有代码覆盖 Child 失败、final gate、KB/完成契约失败，但没有把一般 `terminal_result.ok=false` 映射为 failed，最终把 success 交给共享持久化层。

## 3. 冻结的状态与数据契约

### 3.1 三类目录结果

对一次完整、非截断的 focused query，宿主必须在分页/20 项上限之前按实时投影分区：

| 类别 | 判定 | 是否交给模型 | 用户动作 |
|---|---|---|---|
| actionable | `can_launch=true && can_delegate=true`，且有 `resolved_version_id` | 是 | Child 可执行或 Entry Shell 可进入 |
| unavailable | 目录匹配但不满足 actionable | 否 | 第一次换词；第二次仍无 actionable 时明确不可自动执行 |
| absent | 目录完全无匹配 | 否 | 允许一次换词重试；第二次空才可 native fallback |

约束：

- `skills` 只含 actionable；pending/delivered snapshot 也只保存 actionable。
- `total`、`truncated` 和“找到 N 个可执行能力”均按 actionable 计算。
- 另保留 `matched_total`、`unavailable_total`、`unavailable_reason_counts` 作为审计与安全文案来源；不可委派候选 ID 不进入 CTA。
- mixed 结果只交付 actionable；unavailable 不得制造额外歧义。
- Entry Shell 在现有 `capability_library_service` 中已定义为 `can_delegate=can_launch`，因此自然进入 actionable，并继续按 Entry Shell 路由，不被当成 Child 执行。
- `list_skills` 必须以足够大的 `page_size` 取得该 focused query 的完整投影，再分区，最后才对 actionable 应用 `CAPABILITY_DISCOVERY_MAX_CANDIDATES=20`；不得在当前 20 项切片上推算总量。
- unavailable 路径不得调用 `record_pending([])` 或形成空 `delivered` 快照；否则 `execution_path_resolved()` 会把它当成 absent 并放开 native path。

### 3.2 终态矩阵

| 终态 | terminal payload | 父 `general_runs.status` | Chat 呈现来源 | 事件/UI |
|---|---|---|---|---|
| 直接回答成功 | 无失败 terminal | `success` | runtime output | 已完成 |
| 等待能力选择 | `ok=true`, selection | `success` | `capability_selection_required.selection` | UI 派生“等待选择” |
| Child/Entry Shell 成功 | `ok=true` + 宿主验证结果 | `success` | Child receipt / entry_shell payload | 已完成或进入专用入口 |
| 第二次仍只有 unavailable 匹配 | `ok=false`, `code=capability_execution_unavailable` | `failed` | 持久化 output/error/terminal snapshot | 明确不可自动执行，无 CTA |
| stale/越界/结构化决策失败 | `ok=false` terminal | `failed` | 持久化 terminal 摘要 | 明确失败，无完成事件 |
| Child 失败 | `ok=false`, child failure receipt | `failed` | 既有持久化 child failure 摘要 | 保留失败摘要与 child run id |
| 用户取消 | cancelled contract | `cancelled` | 既有 cancel copy | 保持现状 |

不新增数据库状态。`awaiting_user_selection` 是 Chat/UI 派生状态，不冒充任务已交付完成。

### 3.3 Fail-closed 规则

- 只有 unavailable 匹配时，第一次复用现有 discovery retry；第二次仍无 actionable 才终态失败，且不允许 native fallback，否则等于绕过 completion contract。
- 完全无匹配的两次完整空查询仍允许现有 native fallback。
- 查询截断时不得判定 absent/unavailable；必须按现有预算缩小关键词。
- delivered 后继续使用现有版本、权限和 `can_delegate` 实时复核。
- `terminal_result.ok=false` 的父 Run 不得追加任何 `completed` 事件。

## 4. 实施切片

### Phase 0 — 实施前置与重叠保护

1. 用户确认本计划后，先确定实施基线；不得直接在当前脏工作区修改。
2. 当前分支已有大量其他任务改动，并重叠：
   - `backend/app/services/deep_agent_tool_runtime_service.py`
   - `backend/app/services/general_task_service.py`
   - `backend/app/api/v1/chat.py`
   - `frontend/src/components/chat/ChatView.tsx`
3. 在用户指定/允许的干净 worktree 或当前改动完成后的基线上重新读取这些文件；若代码已变化，先更新计划证据，不覆盖现有改动。
4. 不自动建分支、提交、推送、重启或发布；这些均需独立授权。

通过标准：`git status`、分支、HEAD 和目标 owner 的 diff 归属明确，没有把其他任务文件当作本任务可改文件。

### Phase 1 — Default Agent 专用候选分区

目标文件：

- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/tests/unit/test_default_agent_capability_decision_protocol.py`

动作：

1. 新增一个纯函数，把完整 query 投影分为 actionable/unavailable；不改变公共能力库页面语义。
2. `list_skills` 以足够大的 `page_size` 取得完整 focused-query 投影；`list_capability_library` 当前本就先完整投影再分页，因此这不增加第二次目录扫描。随后先分区，再对 actionable 应用 20 项上限。
3. payload 改为：
   - `skills`: actionable items only
   - `total`: actionable total
   - `truncated`: actionable total 是否超过返回数
   - `matched_total`
   - `unavailable_total`
   - `unavailable_reason_counts`
4. actionable 非空：只 `record_pending(actionable)`。
5. actionable 为空、matched_total 大于 0且仍有 discovery 预算：返回 refinable `capability_discovery_unavailable`，调用 `record_discovery_failure()`，并把该 code 加入 `CAPABILITY_DISCOVERY_REFINABLE_CODES`；它是 control transfer，不是最终工具失败。
6. 第二次 query 仍 actionable 为空、matched_total 大于 0：返回并 terminalize `capability_execution_unavailable`；不再 selection、run_skill 或 native tool。
7. matched_total 为 0：保留现有 empty/refinement/native fallback 语义。
8. mixed 结果：unavailable 只进入审计计数，不能进入 delivered snapshot。
9. unavailable 两个分支都不得 `record_pending([])`，不得落入空 delivered 快照。
10. 安全文案复用 `_COMPLETION_CONTRACT_REASON_TEXT` 和现有公共 availability reason allowlist；未知原因统一为“当前不可由助手自动执行”，不泄露 contract JSON。

不做：不修改 `capability_library_service` 的公共目录 API，不让模型从 `runnable=false` 项中自行判断。

### Phase 2 — Runtime 失败 terminal 状态收口与 Chat 恢复投影

目标文件：

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/api/v1/chat.py`
- `backend/tests/unit/test_deep_agent_runtime.py`
- `backend/tests/unit/test_general_task_service_terminal_race.py`（回归钉子，不修改 owner）

动作：

1. 在 runtime 模型循环结束后、completion gate 之前增加单一映射：当 `terminal_status == 'success'` 且 `terminal_result_payload.ok is False` 时，设置 `terminal_status='failed'`，`terminal_error` 取 allowlisted `error_summary/display_summary/code`，并写一条明确 trace step。
2. selection、host recovery selection、Entry Shell 的终态均 `ok=true`，不得进入失败映射。
3. Child 失败已有 `capability_outcome == failed` 映射；保留原实现，只作为回归钉子，不创建第二套判断。
4. completion gate、final gate、KB v2 和 cancel 已有更具体状态；新映射只在 status 仍为 success 时生效，不覆盖它们。
5. 保持 `general_task_service._runtime_result_terminal_status()`、受控失败 SQL、`_RecordedRunError` 和所有 `run_skill_sync` 调用方的现有返回/异常契约，不在共享持久化层二次读取 trace。
6. Chat 线程捕获 `_RecordedRunError` 或等价“已记录失败”后，使用精确 `run_id` 读取已持久化的 `output/status/error_text/trace_json/output_artifacts_json`；按现有 `trace_view_service` 契约取 `trace_json.agent_trace` 作为 runtime trace，只有它缺失时才用 `agent_trace_json` 兼容历史行。随后构造仅供 Default Agent Chat 投影的失败 result，继续现有 tool result/assistant turn 投影；未持久化异常仍走通用 `⚠️ Agent 执行失败` 兜底。
7. Chat 恢复分支必须验证持久化 status 为 failed 且 Run 属于本轮 `run_id_override`，不得吞掉未知异常或跨 Run 取数。

不做：不修改 `run_skill_sync` 的 raise/return 契约，不新增 `error_stage`，不把普通中间 `tool_call_failed` 升级为父 Run 失败。

### Phase 3 — 进度事件和 Chat/UI 投影

目标文件：

- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`（仅当统一终态事件需要）
- `backend/app/api/v1/chat.py`（仅消费现有 run status/trace，不重复判定）
- `frontend/src/components/chat/agentActivity.ts`
- `frontend/src/components/chat/AgentActivityCard.tsx`（仅派生状态需要）
- `frontend/src/lib/assistantTurnView.ts`
- 对应测试文件。

动作：

1. list discovery 事件区分：
   - 可执行候选数量
   - 相关能力存在但不可自动执行
   - 完全无匹配、需要换词重试
2. `capability_execution_unavailable` 显示稳定用户文案；不得泄露内部 contract JSON 或不可选 ID。
3. 在前端 view model 增加显式派生态 `awaiting_user_selection`（或等价独立字段），由 selection event 派生；它优先于后端 success 生命周期状态。`title`、`badgeLabel`、图标和 `chooseSubtitle` 同步支持“等待选择”，且 selection 优先级高于 discovery success。
4. `assistantTurnView.progressWarnings()` 对 refinable discovery/control-transfer 事件不生成“部分步骤失败”；真正 failed 父 Run 仍显示最终 terminal 摘要。不得用“隐藏所有成功 Run 的历史 error”这种宽规则掩盖真实部分失败。
5. 不改变 ordinal 选择、双击保护和 `requested_skill_id` 精确绑定。

### Phase 4 — 自动化验证与真实 smoke

#### Backend contract tests

扩展 `backend/tests/unit/test_default_agent_capability_decision_protocol.py`：

- 单个 actionable + auto-select。
- 单个 actionable + confirmation。
- 多个 actionable → CTA。
- mixed actionable/unavailable → CTA 只含 actionable。
- 全 unavailable 第一次 → refinable control transfer；第二次 → `capability_execution_unavailable`，无 CTA、无 Child、无 native。
- raw absent 第一次换词、第二次 native fallback。
- actionable truncation 与 raw unavailable 数量不互相污染。
- delivered 后权限、版本或 completion contract 漂移继续 fail closed。

扩展 `backend/tests/unit/test_deep_agent_runtime.py`：

- **新增断言**：一般 `terminal_result.ok=false` → runtime status failed；共享持久化层写父 Run failed、trace 保留、无 completed。
- valid selection → 父 Run success + selection event。
- recovered intermediate tool failure + final valid success 仍为 success。
- Chat 对已持久化 `_RecordedRunError` 恢复安全 output/trace；未知异常仍走兜底。
- **回归钉子**：child failure → 父 Run failed；cancel/failed/success race 只能有一个 terminal owner；`run_skill_sync` 其他调用方契约不变。

#### Frontend projection tests

- `frontend/src/components/chat/agentActivity.test.ts`
- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
- 必要时 `frontend/src/components/chat/ChatView.turnPresentation.test.tsx`
- `frontend/src/lib/assistantTurnView.test.ts`

断言：

- selection 运行派生 `awaiting_user_selection`，显示等待选择，不显示已完成。
- unavailable/terminal failure 显示失败摘要且没有 CTA。
- discovery count 只称可执行候选。
- refinable discovery/control-transfer 不产生“部分步骤失败”，真实终态失败仍产生失败呈现。
- CTA 的 1/6/10/20 序号和精确 ID 回传保持不变。

#### 真实运行 smoke

扩展现有 `scripts/default_agent_capability_decision_smoke.py`，不新建平行证据框架。使用显式 Run ID 验证至少五个场景：

1. 可委派 Child 成功。
2. 多可执行候选等待选择。
3. 全不可委派匹配：传入显式 canary `skill_id`，脚本先断言其当前 `can_launch=true && can_delegate=false`，再记录两次 focused query 的 control-transfer → terminal 链；canary 名称不进入生产路由。
4. Entry Shell。
5. 完全无匹配后的 native fallback。

证据必须核对 `general_runs`、有序 `general_run_events`、`agent_trace_json.terminal_result`、Child Run/Artifact receipt；不能只看最终聊天文案。

#### 建议命令

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_default_agent_capability_decision_protocol \
  backend.tests.unit.test_default_agent_capability_decision \
  backend.tests.unit.test_default_agent_chat_service -v

PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime -v

cd frontend && npx tsx src/components/chat/agentActivity.test.ts
cd frontend && npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
cd frontend && npx tsx src/components/chat/ChatView.turnPresentation.test.tsx
cd frontend && npx tsc --noEmit
```

真实 smoke 只在实现测试通过、服务由正确 worktree 启动且用户另行允许运行后执行。

## 5. 回滚、观测和发布边界

### 回滚

- 本次不做数据库迁移，代码回滚即可恢复旧行为。
- 候选 payload 只增加字段并收紧 `skills` 语义；前端继续只消费稳定 selection event。
- 若上线后出现误判，回滚整组候选分区 + controlled terminal persistence 变更，禁止单独回滚 `can_delegate` 安全门禁。
- 新 code/event 一旦写入历史 `general_run_events` 不可由代码回滚删除；新增事件必须保持旧前端可忽略、新前端兼容旧事件的加法契约。回滚验证需重放一条新事件历史到旧投影逻辑，确认不会崩溃或出现可执行 CTA。

### 观测

建议沿用 event/trace，不新建指标系统；smoke 和上线抽查统计：

- `actionable_total`
- `unavailable_total` 与原因计数
- `capability_execution_unavailable`
- `capability_selection_required`
- 父 Run `failed` 与 `terminal_result.ok=false` 一致率
- success Run 中 `terminal_result.ok=false` 数量必须为 0

### 发布边界

计划 APPROVE 只代表可以进入实现，不授权：

- 修改生产文件
- 建/切分支或 worktree
- 提交、推送、PR、合并
- 重启本地服务
- 真实 LLM smoke
- 部署或发布

上述动作按用户后续明确授权分别执行。

## 6. 风险与明确非目标

1. **当前脏工作区重叠**：实施若不先隔离，会覆盖另一项任务；这是硬阻断前置。
2. **不可委派不等于不存在**：用户仍可从专用入口/能力页手动使用；文案不得声称“系统没有此能力”。
3. **Entry Shell 不是 Child**：必须保留专用入口路由，不套 Child completion contract。
4. **中间失败不等于终态失败**：只用受控 terminal contract 判父 Run，不能根据任意 `tool_call_failed` 推断。
5. **不清理历史数据**：1044 条现状用于证明范围，不代表本次要逐条修 Skill。
6. **性能**：`list_capability_library` 当前本就完整投影后分页；本次应复用该事实并在返回上限前分区，不增加第二次全目录扫描。

## 7. 实施确认门

### Claude 闭环记录

- 首轮严格 review：`CHANGES REQUIRED`（3 P0、5 P1）。
- Revision 1 closure：12 项 CLOSED、1 项 OPEN（受控失败恢复误读 `agent_trace_json`）。
- 最终 closure：该 OPEN 已按 `trace_json.agent_trace` 现有契约关闭，Final Decision=`APPROVE`。
- `APPROVE` 仅表示本计划可交用户确认实施，不授权任何生产修改或运行操作。

只有同时满足以下条件才可申请用户确认实施：

- Claude 首轮严格 review 的全部 P0/P1 已关闭。
- Claude closure review 明确给出 `APPROVE` / `READY TO IMPLEMENT`。
- 计划仍保持平台级、无 PPT/翻译等场景补丁。
- 当前工作区重叠已在计划中形成可执行前置。
- 用户阅读最终计划后明确说可以实施。

## 8. 实施闭环记录（2026-08-13）

- 用户已确认按本计划实施；本次只修改平台 Default Agent runtime、Chat/UI 投影、测试和既有 smoke 证据脚本，未修改 Skill、数据库 schema、分支、提交、服务或部署。
- Claude 实施后只读复核：首轮发现 4 个 P1，已逐项修复；第二轮因上下文未包含新 diff 拒绝虚假结论；随后读取当前工作区完成最终 closure，Final Decision=`APPROVE`，无 P0/P1，仅保留非阻塞 P2 记录。
- 关键新增保护：`unavailable → absent` 保持 terminal fail-closed；已有 actionable pending/delivered 快照遇 unavailable/absent/truncated 不被清空；`terminal_result.ok=false` 统一落父 Run failed 并保留 trace；Chat/UI 只在显式成功选择态显示 CTA。
- 验证结果：Default Agent capability/Chat 相关后端 80 tests passed；新增 runtime terminal-failure 回归测试 passed；前端 `agentActivity` 22、`ChatView.capabilitySelection`、`ChatView.turnPresentation`、`assistantTurnView` 33 tests passed，`npx tsc --noEmit` passed；目标文件 `py_compile` 与 `git diff --check` passed。
- `test_deep_agent_runtime -v`：246 tests 中 245 passed，1 个既有基线错误为 `TestWarningsPersistence.test_background_workflow_persists_runtime_file_warnings`（mock `execute_workflow` 未调用、与本次改动无关）；未将其伪报为通过。
- 真实运行 smoke 未执行：计划明确要求服务由正确 worktree 启动且用户另行授权；本次仅完成脚本静态编译和事件契约修正。真实 smoke、提交、推送、部署仍是后续独立授权项。
