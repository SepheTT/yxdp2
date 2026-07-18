# yxdp2 v2.1 Codex 执行计划

## 1. 执行原则

本计划用于后续生产代码实施。

每个 Codex 任务必须：

1. 先读取 `docs/00_READ_FIRST_FOR_CODER_CLAUDE.md`；
2. 再读取 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`；
3. 读取与任务直接相关的现有代码和测试；
4. 输出“现状事实、拟修改范围、明确非目标、风险、测试计划”；
5. 经确认后再编码；
6. 每个任务只完成一个可验收闭环；
7. 提交时说明变更清单、测试结果、风险和回滚方式。

禁止一次性执行“v2 全量重构”。

## 2. 已冻结的业务决策

以下结论不得在实施中重新讨论或自行扩张：

- 一套部署只承载一家医院或企业；
- Department 继续承担真实组织上下文；
- Workspace 只是前端聚合视图；
- Agent 是 Published Skill 的业务化投影；
- `agent_key ↔ skill_id` 一对一；
- Agent 生命周期完全复用 Skill；
- 多能力编排由 Workflow Skill 表达；
- 不新增 Agent 主数据和写 API；
- 不物理合并 Task、Run、Artifact。

业务负责人已经确认：

1. 不需要一个 Skill 对应多个 Agent；
2. 不需要 Agent 独立审批/发布/停用；
3. 不存在 Workflow Skill 无法表达的确定性多 Skill 流程。

## 3. 全局禁止项

Codex 不得：

- 新增 Organization、Organization Member 或 `organization_id`；
- 新增 Workspace、Workspace Member 或 `workspace_id`；
- 把 `external_tenants` 解释为医院 Organization；
- 新增 `agents`、`agent_versions`、`agent_skills`；
- 新增 Agent 独立 lifecycle、permission 或 membership；
- 建立一个 Skill 到多个 Agent 的映射；
- 建立 Agent 到多个 Skill 的动态关系；
- 把 Workflow 编排迁移到 Agent 层；
- 重写 User/Role/Department 权限链；
- 新增通用 Task、Run、Artifact 表；
- 物理合并 review/general/chat/external Run；
- 迁移主知识库；
- 绕过 Skill Version、Method、Evidence、Audit；
- 向普通用户暴露 Prompt、Runtime、Tool Policy 编辑器；
- 引入多 Agent 自治、无限规划或 Agent 社交网络。

发现必须突破时，停止编码并提交新的架构 RFC。

## 4. Epic 000：现状基线和契约冻结

### 用户价值

无直接 UI 变化，但建立后续改造保护网。

### 分析范围

- `backend/app/core/database_pg.py`；
- User/Department/Permission；
- KB system/department/personal；
- Skill/Skill Version/Workflow Skill；
- `/skill-runs`；
- review/general/chat/session/external Run；
- Scheduled Task；
- Artifact 和下载链；
- Method/Evidence/Audit；
- 前端路由、Sidebar、ChatView、Skill Workspace、Run Detail。

### 代码范围

- DTO/schema 草案；
- fixture/contract tests；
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

- 覆盖 review/general/chat 三类运行；
- 明确 Scheduled Task 与 Run；
- 明确 Artifact 来源；
- 固化 Agent/Skill 一对一契约；
- 固化 Workflow Skill 编排边界；
- 核心测试通过。

### 非目标

不新增 API、页面或数据库迁移。

## 5. Epic 001：Agent Projection API

### 用户价值

普通用户看到业务化 Agent 目录和详情。

### 先分析

- `skill_service.py` list/detail、Published Version 和 readiness；
- `skill_access_policy.py`；
- Launch Contract、Entry Shell；
- Default Agent substrate 排除逻辑；
- `/my-skills` 产品文案；
- Workflow Skill 识别和运行入口。

### 建议代码范围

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

### 必须实现

- Agent 不落表；
- `agent_key` 一对一映射 `skill_id`；
- 从用户可访问的 Published Skill 投影；
- 每个 Agent 解析一个正式 Skill Version；
- Workflow Skill 作为单个 Agent 投影；
- 返回 `launch_href`；
- 普通用户响应不包含内部配置。

### 验收

- Published Skill 返回正确 readiness；
- archived/drift/runtime error 返回真实原因；
- Default Agent 隐藏 substrate 不进目录；
- Viewer 可读但不能运行；
- 内部字段不泄漏；
- Workflow Skill 不被拆成多个 Agent；
- 无数据库迁移。

### 非目标

- Agent 写 API；
- Agent Studio；
- Agent 独立发布；
- 一个 Skill 多 Agent；
- Agent 动态多 Skill。

## 6. Epic 002：Agent 目录和详情

### 用户价值

用户发现、理解和启动一个 Agent。

### 先分析

- `frontend/src/app/my-skills/page.tsx`；
- SkillCard 文案工具；
- `skill-launch.ts`；
- Sidebar；
- Auth Context。

### 建议代码范围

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

状态覆盖：loading、empty、unavailable、maintenance、permission denied。

### 兼容

- 旧 `/my-skills` 保留；
- feature flag 控制；
- 开始使用进入现有 `/skills/{id}/chat` 或 `/skills/{id}/run`；
- Admin 底层管理仍回到同一个 Skill。

### 非目标

不改 ChatView、Runtime、数据库或 Skill 生命周期。

## 7. Epic 003：Agent Workspace 最小闭环

### 用户价值

选择 Agent → 输入 → 执行 → 证据 → Artifact。

### 先分析

- `SkillWorkspacePage.tsx`；
- `ChatView.tsx`；
- `RunHistoryDrawer.tsx`；
- `ArtifactPanel`；
- Skill Run create/detail；
- Case Processing；
- Evidence Preview；
- Workflow Trace。

### 建议代码范围

```text
frontend/src/app/agents/[agentKey]/work/page.tsx
frontend/src/features/agents/AgentWorkspaceShell.tsx
frontend/src/features/agents/AgentContextHeader.tsx
```

### 必须实现

- 根据 Agent 投影选择 Chat Shell 或 Case Workspace；
- 复用现有 Session、Run、Artifact 和 Evidence；
- Workflow Agent 展示真实 Workflow Trace；
- 运行时固定 Skill Version、Method 和知识快照；
- 状态区分 failed、blocked、insufficient_info、review_needed。

### 验收

- Chat Agent：文字、文件、进度、历史、Artifact；
- Case Agent：输入、Finding、Evidence、报告；
- Workflow Agent：固定编排、真实轨迹、版本可追溯；
- 历史 Run 不被新版本覆盖。

### 非目标

- Agent Run 表；
- Agent 层多 Skill 编排；
- 多 Agent；
- Runtime 重写。

## 8. Epic 004：Execution 与 Artifact 统一读取

### 用户价值

任务中心统一理解不同运行和产物。

### 先分析

- `skill_run_router_service`；
- review/general/chat/external Run；
- run event/trace service；
- RunHistoryDrawer；
- SkillRunsBoard；
- 各 Artifact 下载/预览接口。

### 代码范围

- ExecutionSummary；
- ExecutionTimeline；
- ArtifactReference；
- 增强 `/skill-runs` 可选字段；
- 前端统一任务视图。

### 验收

- review/general/chat 至少三类 Run 可展示；
- 保留 `source_kind`；
- 回到正确原详情；
- Artifact 可预览/下载；
- Evidence 状态完整；
- Scheduled Task 保持独立。

### 非目标

不新增 `runs`、`artifacts`，不迁移历史数据。

## 9. Epic 005：WorkContext 工作区视图

### 用户价值

查看个人/部门 Agent、知识、任务和产物。

### 建议代码范围

```text
backend/app/services/work_context_service.py
backend/app/api/v1/work_context.py
frontend/src/app/workspace/page.tsx
```

### 必须实现

- 动态聚合，不保存 Workspace；
- Member 个人范围；
- Department Head 现有部门范围；
- Admin 页面级 Department Filter；
- 无部门用户使用个人视图。

### 验收

- 无 `workspace_id`；
- 无 Workspace 权限判断；
- Admin 筛选不改变身份；
- feature flag 可关闭。

## 10. Epic 006：导航和入口整理

### 用户价值

业务入口与技术管理入口分离。

### 范围

- 工作台；
- 工作区；
- 智能体；
- 知识；
- 任务；
- AI 应用中心；
- 管理中心。

Skill Studio、Method Studio、KB 治理、模型、审计和外部 API 进入管理中心。

### 约束

- 不一次性迁移所有 URL；
- 旧深链接保持；
- `/external-tenants` 不改成 Organization；
- AI 应用安装仍产生/启用 Skill 或 Package，不产生 Agent 主数据。

## 11. 每个任务的完成模板

Codex 最终输出必须包含：

```text
1. 现状事实
2. 修改文件
3. 行为变化
4. 数据库变化（本计划阶段应为无）
5. 权限影响
6. Method/Evidence/Audit 影响
7. 测试命令与结果
8. 回滚方式
9. 未决风险
```

## 12. 自动停止条件

出现以下任一情况，Codex 必须停止实施：

- 需要新增 Agent/Workspace/Organization 表；
- 需要 Agent 独立 lifecycle；
- 需要 Agent 动态组合多个 Skill；
- 需要绕过 Workflow Skill；
- 需要扩大权限或知识范围；
- 需要丢弃 Skill Version/Method/Evidence/Audit；
- 需要物理合并 Run/Artifact；
- 任务范围超过一个可验收闭环。

停止后提交 RFC，不得自行实现。