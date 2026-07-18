# yxdp2 v2.1 Codex 执行计划

## 1. 执行原则

本计划用于后续生产代码实施，不用于本轮文档修改。

每个 Codex 任务必须遵循：

1. 先读取 `docs/00_READ_FIRST_FOR_CODER_CLAUDE.md`；
2. 再读取 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`；
3. 读取与任务直接相关的现有代码和测试；
4. 输出“现状事实、拟修改范围、明确非目标、风险、测试计划”；
5. 经确认后再编码；
6. 每个任务只完成一个可验收闭环；
7. 提交时说明变更清单、测试结果、未决风险和回滚方式。

禁止一次性执行“v2 全量重构”。

## 2. 全局硬约束

Codex 不得：

- 新增 Organization、Organization Member 或 `organization_id`；
- 新增 Workspace、Workspace Member 或 `workspace_id`；
- 把 `external_tenants` 解释为医院 Organization；
- 重写现有 User/Role/Department 权限链；
- 新增通用 Task、Run、Artifact 表；
- 物理合并 review/general/chat/external Run；
- 迁移主知识库；
- 绕过 Skill Version、Method、Evidence、Audit；
- 把普通用户页面暴露为 Skill/Prompt/Runtime 编辑器；
- 引入多 Agent 自治、无限规划或 Agent 社交网络。

发现必须突破上述约束时，停止编码并提交架构变更提案。

## 3. Epic 000：现状基线和契约冻结

### 用户价值

无直接 UI 变化，但为后续改造建立可验证保护网。

### 分析范围

- `backend/app/core/database_pg.py`；
- User/Department/Permission；
- KB system/department/personal；
- Skill/Skill Version；
- `/skill-runs`；
- review/general/chat/session/external Run；
- scheduled tasks；
- Artifact 和下载链；
- Method/Evidence/Audit；
- 前端路由、Sidebar、ChatView、Skill Workspace、Run Detail。

### 代码范围

- 新增 DTO/schema 草案；
- 新增 fixture 或 contract tests；
- 不修改运行行为。

### 必须产出

```text
tasks/v2-agent-product-current-state.md
tasks/v2-agent-product-contracts.md
```

清单必须列出每个现有对象的：

- 物理存储；
- 创建入口；
- 读取入口；
- 权限判断；
- 版本/审计字段；
- 前端消费组件。

### 验收

- 至少覆盖 review/general/chat 三类运行；
- 明确 Scheduled Task 与 Run 的区别；
- 明确 Artifact 的不同来源；
- 核心现有测试保持通过。

### 非目标

不新增 API、页面或数据库迁移。

## 4. Epic 001：Agent Projection API

### 用户价值

普通用户能够看到业务化 Agent 目录和详情。

### 先分析

- `skill_service.py` 的 list/detail、published version 和 readiness；
- `skill_access_policy.py` 的隐藏字段；
- Launch Contract 和 Entry Shell；
- Default Agent substrate 排除逻辑；
- `/my-skills` 卡片已有产品文案能力。

### 代码范围

建议新增：

```text
backend/app/services/agent_projection_service.py
backend/app/schemas/agents.py
backend/app/api/v1/agents.py
backend/tests/unit/test_agent_projection_service.py
backend/tests/unit/test_agents_api.py
```

API：

```text
GET /api/v1/agents
GET /api/v1/agents/{agent_key}
```

### 决策

- Agent 第一阶段不落表；
- Agent 从用户可访问的 Published Skill 投影；
- 每个 Agent 解析一个正式 Skill Version；
- 返回 `launch_href`，继续进入现有 Chat/Skill Run；
- 普通用户响应不包含 Skill 内部配置。

### 验收

- 可运行 Skill 返回 `can_run=true`；
- archived/drift/runtime error 返回明确原因；
- Default Agent 隐藏 substrate 不出现在目录；
- Viewer 可读但不能运行；
- 内部字段不泄漏；
- 不新增数据库迁移。

### 非目标

- Agent 写 API；
- Agent Studio；
- Agent 独立发布；
- 多 Skill Agent。

## 5. Epic 002：Agent 目录和详情页面

### 用户价值

用户能够发现、理解和启动一个 Agent。

### 先分析

- `frontend/src/app/my-skills/page.tsx`；
- SkillCard 文案工具；
- `skill-launch.ts`；
- 当前 Sidebar；
- Auth Context 和角色判断。

### 代码范围

建议新增：

```text
frontend/src/app/agents/page.tsx
frontend/src/app/agents/[agentKey]/page.tsx
frontend/src/features/agents/AgentCard.tsx
frontend/src/features/agents/AgentDetailView.tsx
frontend/src/lib/agent-api.ts
```

### 页面验收

Agent Card 展示：

- 名称；
- 用途；
- 输入；
- 输出；
- 入口类型；
- 范围；
- readiness；
- 开始使用/查看详情。

状态必须覆盖：loading、empty、unavailable、maintenance、permission denied。

### 兼容

- 旧 `/my-skills` 保留；
- 新功能受 feature flag 控制；
- “开始使用”仍进入现有 `/skills/{id}/chat` 或 `/skills/{id}/run`。

### 非目标

不改 ChatView、Runtime、数据库。

## 6. Epic 003：Agent Workspace 最小闭环

### 用户价值

用户完成：选择 Agent → 输入 → 执行 → 证据 → Artifact。

### 先分析

- `SkillWorkspacePage.tsx`；
- `ChatView.tsx`；
- `RunHistoryDrawer.tsx`；
- `ArtifactPanel`；
- Skill Run create/detail；
- Case Processing 和 Evidence Preview。

### 代码范围

建议新增或包装：

```text
frontend/src/app/agents/[agentKey]/work/page.tsx
frontend/src/features/agents/AgentWorkspaceShell.tsx
frontend/src/features/agents/AgentContextHeader.tsx
```

优先重构现有组件以接收 Agent ViewModel，禁止复制整套 ChatView。

### Chat Shell 验收

- Session 历史可用；
- 文字和文件可输入；
- Run Progress 可见；
- RunHistoryDrawer 可用；
- Artifact 可预览、下载和保存；
- Agent 名称替代 Skill 技术名；
- 技术配置不展示。

### Case Workspace 验收

- Launch Contract 校验；
- 必填文件和输入提示；
- 运行进度；
- Finding、Evidence、报告；
- blocked、insufficient_info 和 failed 可区分；
- 历史 Run 可追溯版本。

### 非目标

- Chat/Case 完全合并；
- 新执行 API；
- 新 Run 表；
- 多 Agent。

## 7. Epic 004：ExecutionSummary 和 ArtifactReference

### 用户价值

任务中心能一致展示不同运行类型的状态、证据和产物。

### 先分析

- `skill_run_router_service`；
- `general_task_service`；
- review run detail；
- chat session runs；
- trace view；
- output artifact contract；
- 现有下载 API。

### 代码范围

优先增强现有服务；必要时新增：

```text
backend/app/services/execution_view_service.py
backend/app/services/artifact_reference_service.py
frontend/src/features/executions/ExecutionTimeline.tsx
frontend/src/features/artifacts/ArtifactReferenceList.tsx
```

### 数据决策

- `/skill-runs` 继续是统一产品读取入口；
- 保留 `source_kind`；
- 不物理合并 Run；
- 不复制 Artifact；
- 时间线只展示真实事件。

### 验收

- review/general/chat 至少各一条统一展示；
- 每条能跳转原详情；
- 每个 Artifact 可正确预览或下载；
- 缺失能力返回 null/unsupported；
- 证据状态准确；
- 旧 DTO 字段不删除。

### 非目标

不新增 `/runs` 主表或 `/artifacts` 主表。

## 8. Epic 005：任务中心页面升级

### 用户价值

用户可以区分一次运行与计划执行。

### 先分析

- `SkillRunsBoardPage.tsx`；
- `/scheduled-tasks` 页面和 API；
- 状态、Outcome 和角色筛选。

### 代码范围

- `/skill-runs` 增加业务 Agent、Evidence 和 Artifact 信息；
- 页面增加“运行记录/计划执行”信息架构；
- Department Head/Admin 使用现有部门筛选；
- 保留 `/scheduled-tasks` 独立深链接。

### 验收

- Run 与 Scheduled Task 不混成一种对象；
- 用户能查看进行中、失败、证据不足、需复核和完成；
- Department 范围符合现有权限；
- 原重跑、取消和下载功能可用。

### 非目标

不新增通用 Task 表。

## 9. Epic 006：WorkContext 工作区视图

### 用户价值

用户在单页看到个人/部门的 Agent、知识、任务和产物。

### 先分析

- 首页；
- Auth Context；
- Department API；
- Library/KB；
- Skill Runs；
- Scheduled Task 摘要。

### 代码范围

建议新增：

```text
backend/app/services/work_context_service.py
backend/app/api/v1/work_context.py
frontend/src/app/workspace/page.tsx
frontend/src/features/workspace/*
```

### 决策

- WorkContext 是动态 DTO；
- 不保存 Workspace；
- Admin 部门筛选不切换身份；
- 无部门用户使用个人视图。

### 验收

- Member 只见本人范围；
- Department Head 见部门范围；
- Admin 可筛选部门；
- 页面无 `workspace_id`；
- 关闭 feature flag 后无数据影响。

### 非目标

Workspace 表、Workspace Member、资源改绑。

## 10. Epic 007：导航和知识/应用中心整理

### 用户价值

业务入口与技术管理清晰分离。

### 先分析

- `sidebar-data.ts`；
- `/library`；
- `/kb`；
- `/market`；
- 管理路由。

### 代码范围

- 一级导航：工作台、工作区、智能体、知识、任务、AI 应用中心、管理中心；
- 删除普通成员的“实验室”分组；
- Skill Studio 和 Method Studio 移到管理中心；
- Market 产品名改为 AI 应用中心；
- 旧 URL 保留。

### 验收

- Member 看不到技术型入口；
- Admin 仍可访问完整管理能力；
- External Tenant 仍在外部接入管理，不变成组织管理；
- Knowledge 入口能区分个人、部门和系统范围。

### 非目标

不建设公网市场，不批量移动前端路由。

## 11. Epic 008：审计和可复现性缺口补齐

### 用户价值

历史结果可说明当时使用了什么方法、版本、知识和证据。

### 触发条件

仅在 Epic 000–004 的测试证明某类 Run 缺失必需审计信息时执行。

### 代码范围

只补齐已确认缺口：

- Agent 展示名称快照；
- Skill Version ID/Snapshot；
- Method Version/Compile Hash；
- KB Snapshot；
- Evidence Status；
- Artifact reproducibility refs。

### 验收

目标 Agent 的历史 Run 可从 Artifact 回到 Run、Skill Version、Method 和 Evidence。

### 非目标

不重构全部审计表，不创建通用 Run 表。

## 12. Agent 实体决策任务

这不是默认实现 Epic。

完成真实使用验证后，Codex 只能提交分析文档，不能直接建表。

提案必须证明：

- 同一 Skill 多个业务 Agent；或
- Agent 独立生命周期/审批/分发；或
- 无法由 Workflow Skill 表达的多 Skill 编排。

必须给出：

- 当前真实故障；
- 最小表结构；
- Agent Version → Skill Version；
- 历史双快照；
- 权限和 Department 边界；
- Knowledge/Run/Artifact 非重复关系；
- 迁移和回滚。

未审批不得编码。

## 13. Workspace 实体决策任务

同样只允许分析，不允许默认建表。

必须证明 Department 无法表达的真实项目空间、跨部门共享、独立成员和资源归属需求。无法证明则结论为“不新增”。

## 14. 每个 Codex PR 的标准输出

```text
1. 读取的高优先级文档
2. 已确认的当前代码事实
3. 修改文件清单
4. 新增/修改的契约
5. 未修改的明确非目标
6. 权限影响
7. Method/Evidence/Audit 影响
8. 测试命令和结果
9. Feature flag / 回滚方式
10. 仍未解决的风险
```

## 15. 停止条件

出现以下情况必须停止编码：

- 需要新增 Organization/Workspace/Membership；
- 需要迁移 Run/Artifact 主数据；
- 需要绕过现有权限；
- 需要修改 Evidence Gate 语义；
- 无法确定历史可复现方案；
- Agent 投影无法稳定解析 Skill Version；
- 任务范围扩大到多个 Epic；
- 测试不能覆盖受影响运行类型。

停止后只提交分析和待决策问题，不自行假设。