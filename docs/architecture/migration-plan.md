# yxdp2 v2.1 渐进实施与迁移计划

## 1. 迁移原则

本轮不是数据库重建，而是产品层、读取层和页面组织方式的渐进升级。

已经冻结的硬约束：

- 不迁移到 Organization/Workspace/Membership；
- 不新增 Agent、Agent Version、Agent Skill 表；
- Agent 与 Published Skill 一对一；
- Agent 生命周期完全复用 Skill；
- 多能力编排由 Workflow Skill 表达；
- 不创建第二套 Department、Permission、Task、Run、Artifact；
- 不移动主知识库；
- 不改写历史 Run；
- 不破坏 Method、Evidence、Audit；
- 每阶段可通过 feature flag 回滚。

## 2. 基线冻结

实施前记录当前 `main` 基线：

- 已发布 Skill 和 Skill Version；
- Skill 生命周期和 readiness；
- Chat Shell、Case Workspace 和 Workflow Skill 入口；
- `/skill-runs` 支持的底层 Run 类型；
- Chat/Session Run 和 Artifact 类型；
- Scheduled Task 语义和执行链；
- system/department/personal 知识范围；
- User/Role/Department/Department Head 权限；
- Method、Evidence、Audit 必备字段；
- 现有页面和深链接。

基线清单属于验收依据，不新建领域表。

## 3. Phase 0：契约与保护网

### 用户价值

无直接 UI 变化，但确保产品重构不破坏临床执行、证据、权限和历史可复现性。

### 代码范围

- 固化 AgentSummary、AgentDetail、WorkContext、ExecutionSummary、ExecutionTimeline、ArtifactReference DTO；
- 固化 `agent_key ↔ skill_id` 一对一契约；
- 增加现有 Run 类型清单测试；
- 增加 Workflow Skill 映射测试；
- 增加 Method/Evidence/Audit 快照测试；
- 增加 User/Department 权限回归测试；
- 增加旧路由和 API 兼容测试。

### 非目标

- 不新增页面；
- 不新增数据库表；
- 不改 Runtime；
- 不调整导航。

### 验收条件

- review、general、chat/session 至少各有 fixture；
- Workflow Skill 可被识别为单一业务 Agent；
- Skill Run、KB、Chat、Scheduled Task 测试通过；
- Evidence Gate 行为保持不变；
- 旧 API 无破坏性变化。

### 回滚

仅增加契约和测试，无运行时行为变化。

## 4. Phase 1：Agent 产品投影

### 用户价值

用户以业务语言浏览 AI 能力，不再直接面对 Skill 技术对象。

### 后端范围

- AgentProjectionService；
- `GET /api/v1/agents`；
- `GET /api/v1/agents/{agentKey}`；
- readiness；
- 内部字段隐藏；
- 一对一 Agent/Skill 映射。

### 前端范围

- `/agents`；
- `/agents/[agentKey]`；
- AgentCard；
- “我的能力”逐步改为“智能体”。

### 数据处理

- Agent 从 Published Skill + resolved Skill Version 投影；
- `agent_key` 与 `skill_id` 一对一；
- 不写 Agent 数据；
- 不迁移 Skill；
- Agent 状态直接派生自 Skill lifecycle/readiness。

### 非目标

- 不新增 Agent 编辑器；
- 不新增 Agent 生命周期；
- 不支持一个 Skill 多 Agent；
- 不支持 Agent 动态多 Skill；
- 不修改 Skill Studio。

### 验收条件

- 至少一个 Chat Skill、一个 Case Skill 和一个 Workflow Skill 可投影为 Agent；
- 不可运行能力显示准确原因；
- 普通用户响应不含 Prompt、Policy、Tool Authority、Compiled DSL；
- Agent 详情可进入原执行入口；
- Agent 状态随 Skill draft/published/archived 正确变化；
- 无数据库迁移。

### 回滚

关闭 Agent Catalog feature flag，恢复 `/my-skills`。

## 5. Phase 2：Agent 使用闭环

### 用户价值

完成：选择 Agent → 输入文字或文件 → 查看执行 → 获得带证据结果和产物。

### 前端范围

- `/agents/[agentKey]/work`；
- AgentWorkspaceShell；
- Chat Shell 包装；
- Case Workspace 包装；
- 输入校验；
- 状态、Evidence 和 Artifact 展示。

### 后端范围

- Agent Detail launch descriptor；
- 必要的 Run 快照补充；
- 继续使用 Chat 和 `/skill-runs`；
- Workflow Agent 继续调用 Workflow Skill 执行链。

### 复用

- ChatView；
- SkillWorkspacePage；
- Skill Run 创建/详情；
- RunProgress；
- RunHistoryDrawer；
- ArtifactPanel；
- WorkflowTracePanel；
- Evidence Preview。

### 非目标

- 不统一 Chat 和 Case 的全部 UI；
- 不重写 Runtime；
- 不创建 Agent Run 表；
- 不在 Agent 层编排多个 Skill；
- 不引入多 Agent。

### 验收条件

- Chat Agent 支持 Session、文字、文件、进度、历史和 Artifact；
- Case Agent 支持必填输入、Finding、Evidence 和报告导出；
- Workflow Agent 保留真实 Workflow Trace；
- queued/running/failed/blocked/insufficient_info/success 可区分；
- 历史 Run 可显示当时 Skill Version 和 Method；
- Skill 更新后旧 Run 不被覆盖。

### 回滚

Agent Work 路由回退到 `/skills/{id}/chat` 或 `/skills/{id}/run`。

## 6. Phase 3：统一 Execution 和 Artifact 读取

### 用户价值

用户在同一任务中心理解不同 Run 的状态、证据和产物。

### 代码范围

- 增强 `/skill-runs` DTO；
- Execution Adapter；
- ArtifactReference Adapter；
- 统一状态映射；
- 增加 Agent、Skill Version、Method、Evidence 和 Artifact 摘要；
- 时间线使用真实事件和轨迹。

### 数据处理

- 不物理合并 review/general/chat/external Run；
- 不复制 Artifact 文件；
- 保留 `source_kind`；
- 缺失能力显式返回 null/unsupported。

### 非目标

- 不新增 `runs`；
- 不新增 `artifacts`；
- 不回填所有历史数据；
- 不废弃原详情和下载 API。

### 验收条件

- review、general、chat 至少三类 Run 可统一展示；
- 每条记录回到正确原始详情；
- Artifact 可预览或下载；
- Evidence 状态不被吞掉；
- Scheduled Task 仍作为独立对象展示。

### 回滚

前端回退旧 SkillRunsBoard DTO，原 API 和详情保持可用。

## 7. Phase 4：工作区聚合视图

### 用户价值

一个页面查看当前个人/部门的 Agent、知识、任务和产物。

### 代码范围

- `GET /api/v1/work-context`；
- `/workspace`；
- Member、Department Head、Admin 视图；
- Admin 部门筛选；
- 最近运行、产物和知识摘要。

### 数据处理

WorkContext 动态聚合，不保存 Workspace 记录。

### 非目标

- 不新增 Workspace 表；
- 不新增 Workspace Member；
- 不改绑 `workspace_id`；
- 不修改用户所属 Department。

### 验收条件

- 无部门用户可使用个人视图；
- Member 只能看自己的范围；
- Department Head 按现有规则看部门范围；
- Admin 跨部门查看不改变身份；
- 页面关闭不影响其他业务。

### 回滚

隐藏工作区导航和路由，无数据迁移回滚。

## 8. Phase 5：知识、任务和 AI 应用中心整理

### 用户价值

业务入口与技术管理入口分离。

### 代码范围

- `/library` 产品化为知识入口；
- `/kb` 保持 Admin 知识治理；
- `/skill-runs` 整理“运行记录/计划执行”信息架构；
- `/market` 命名升级为“AI 应用中心”；
- Skill Studio、Method Studio 和技术页集中到管理中心。

### 非目标

- 不建设公网市场；
- 不迁移 KB 主数据；
- 不合并 Scheduled Task 和 Run；
- 不建立 Agent 独立安装/版本模型；安装和分发仍作用于 Skill/Package。

### 验收条件

- 普通用户主导航不出现 Prompt、Runtime、Tool Policy；
- Admin 仍能进入全部技术管理页面；
- 旧深链接可用；
- 应用安装后仍生成/启用 Skill，而不是 Agent 主数据。

## 9. 明确取消的后续决策门

以下问题已经由业务负责人确认，不再作为待验证事项：

- 同一 Skill 不需要多个 Agent；
- Agent 不需要独立生命周期；
- 不存在 Workflow Skill 无法表达的多 Skill 流程。

因此本实施计划没有“新增 Agent 表评估阶段”。

如业务前提未来发生根本变化，必须单独提交架构 RFC，不能作为当前 v2.1 的自然延伸。

## 10. 全局完成标准

- Agent 与 Skill 一对一；
- Agent 生命周期来自 Skill；
- 多能力编排只存在于 Workflow Skill；
- 无 Organization/Workspace/Membership/Agent 新表；
- 无通用 Task/Run/Artifact 新表；
- 原 Runtime、KB、权限和深链接可用；
- 历史 Run 可复现；
- Evidence Gate 和 Audit 完整；
- 所有阶段可独立关闭和回滚。