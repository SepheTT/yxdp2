# yxdp2 v2.1 渐进实施与迁移计划

## 1. 迁移原则

本轮不是数据库重建，而是产品层、读取层和页面组织方式的渐进升级。

核心原则：

- 不迁移到 Organization/Workspace/Membership；
- 不创建第二套 Department、Permission、Task、Run、Artifact；
- 不移动现有主知识库；
- 不改写历史 Run；
- 新功能可通过 feature flag 关闭；
- 每阶段都必须提供可见用户价值、明确非目标和回滚路径。

## 2. 基线冻结

实施前记录当前 `main` 基线：

- 已发布 Skill 和 Skill Version 数量；
- 可运行入口类型；
- `/skill-runs` 支持的底层 Run 类型；
- Chat/Session Run 和 Artifact 类型；
- Scheduled Task 语义和执行链；
- system/department/personal 知识范围；
- User/Role/Department/Department Head 权限行为；
- Method、Evidence、Audit 必备字段；
- 现有关键页面和深链接。

基线清单属于验收依据，不新建领域表。

## 3. Phase 0：契约与保护网

### 用户价值

不直接改变页面，但确保后续产品重构不会破坏临床执行、证据和权限。

### 代码范围

- 固化 AgentSummary、AgentDetail、WorkContext、ExecutionSummary、ExecutionTimeline、ArtifactReference DTO；
- 增加现有运行类型清单测试；
- 增加 Method/Evidence/Audit 字段快照测试；
- 增加 User/Department 权限回归测试；
- 增加旧路由和旧 API 兼容测试。

### 非目标

- 不新增页面；
- 不新增数据库表；
- 不改 Runtime；
- 不调整导航。

### 验收条件

- review、general、chat/session 至少各有一条 fixture 可被读取；
- 现有 Skill Run、KB、Chat、Scheduled Task 测试通过；
- Evidence Gate 对无证据 Finding 的阻断行为保持不变；
- 旧 API 响应字段无破坏性变化。

### 回滚

仅测试和 DTO 文件，无运行时行为变化。

## 4. Phase 1：Agent 产品投影

### 用户价值

用户可以用业务语言浏览和理解可用 AI 能力，不再直接面对 Skill 技术对象。

### 代码范围

后端：

- Agent Projection Service；
- `GET /api/v1/agents`；
- `GET /api/v1/agents/{agentKey}`；
- readiness 和内部字段隐藏。

前端：

- `/agents`；
- `/agents/[agentKey]`；
- AgentCard；
- 导航“我的能力”逐步改为“智能体”。

### 数据处理

- Agent 从 Published Skill + resolved Skill Version 投影；
- 不写 Agent 数据；
- 不迁移 Skill；
- 不创建 Agent ID 主表。

### 非目标

- 不新增 Agent 编辑器；
- 不新增 Agent 独立生命周期；
- 不支持多 Skill Agent；
- 不修改 Skill Studio。

### 验收条件

- 至少一个 Chat Shell 能力和一个 Case Workspace 能力进入 Agent 目录；
- 不可运行能力显示准确阻断原因；
- 普通用户响应不含 Prompt、Policy、Tool Authority 和 Compiled DSL；
- Agent 详情可进入原有执行入口；
- 关闭 feature flag 后恢复 `/my-skills` 入口。

### 回滚

关闭 Agent Catalog feature flag，旧 Skill 页面继续运行。

## 5. Phase 2：Agent 使用闭环

### 用户价值

用户完成：选择 Agent → 输入文字或文件 → 查看进度 → 获取带证据结果和产物。

### 代码范围

前端：

- `/agents/[agentKey]/work`；
- AgentWorkspaceShell；
- Chat Shell 包装；
- Case Workspace 包装；
- 输入校验、状态提示、Evidence 状态和 Artifact 展示。

后端：

- Agent Detail 的 launch descriptor；
- 必要的 Run 快照补充；
- 不新增执行入口，继续使用 Chat 和 `/skill-runs`。

### 复用

- ChatView；
- SkillWorkspacePage；
- SkillRun 创建/详情；
- RunProgress；
- RunHistoryDrawer；
- ArtifactPanel；
- WorkflowTracePanel；
- Evidence Preview。

### 非目标

- 不统一 Chat Shell 和 Case Workspace 的全部 UI；
- 不重写 Runtime；
- 不创建 Agent Run 表；
- 不引入多 Agent。

### 验收条件

- Chat Agent 支持 Session、文字、文件、进度、历史和 Artifact；
- Case Agent 支持必填输入、运行状态、Finding、Evidence 和报告导出；
- queued/running/failed/blocked/insufficient_info/success 状态可区分；
- 历史 Run 可显示当时 Skill Version 和 Method；
- Agent 更新后，旧 Run 展示不被覆盖。

### 回滚

Agent Work 路由回退到现有 `/skills/{id}/chat` 或 `/skills/{id}/run`。

## 6. Phase 3：统一 Execution 和 Artifact 读取

### 用户价值

用户在同一任务中心理解不同运行的状态、进度、证据和产物。

### 代码范围

- 增强现有 `/skill-runs` DTO；
- Execution adapters；
- ArtifactReference adapters；
- 统一状态映射；
- 任务列表增加 Agent、Evidence 和 Artifact 信息；
- 时间线组件使用真实事件和轨迹。

### 数据处理

- 不物理合并 review/general/chat/external Run；
- 不复制 Artifact 文件；
- `source_kind` 必须保留；
- 缺失能力显式返回 unsupported/null。

### 非目标

- 不新增 `runs`；
- 不新增 `artifacts`；
- 不回填所有历史数据；
- 不废弃原详情和下载 API。

### 验收条件

- 至少 review、general、chat 三类 Run 可在统一列表展示；
- 每条记录能回到正确原始详情；
- Artifact 可预览或下载；
- Evidence 状态不被吞掉；
- Scheduled Task 仍作为独立 Tab/对象展示。

### 回滚

前端回退旧 SkillRunsBoard DTO；原 API 和原详情保持可用。

## 7. Phase 4：工作区聚合视图

### 用户价值

用户在一个页面看到当前个人/部门的常用 Agent、知识、任务和产物。

### 代码范围

- `GET /api/v1/work-context`；
- `/workspace`；
- Member、Department Head、Admin 不同视图；
- Admin 部门筛选；
- 最近运行、最近产物和知识摘要。

### 数据处理

WorkContext 每次查询动态聚合，不保存 Workspace 记录。

### 非目标

- 不新增 Workspace 表；
- 不新增 Workspace Member；
- 不把资源改绑 `workspace_id`；
- 不修改用户所属 Department。

### 验收条件

- 无部门用户可使用个人视图；
- Member 只能看自己的范围；
- Department Head 可按现有规则看部门范围；
- Admin 跨部门查看不改变当前身份；
- 页面关闭后不影响其他业务页面。

### 回滚

隐藏工作区导航和路由；无数据迁移需要回滚。

## 8. Phase 5：知识、任务和 AI 应用中心整理

### 用户价值

业务入口和技术管理入口分离，用户更容易理解资料、知识、运行、计划和应用。

### 代码范围

- `/library` 产品化为知识入口；
- `/kb` 保持 Admin 知识治理；
- `/skill-runs` 增加“运行记录/计划执行”信息架构；
- `/market` 产品命名升级为“AI 应用中心”；
- Skill Studio、Method Studio 和技术页集中到管理中心。

### 非目标

- 不建设公网市场；
- 不迁移 KB 主数据；
- 不合并 Scheduled Task 和 Run 表；
- 不删除旧深链接。

### 验收条件

- Member 一级导航不出现技术实验室；
- 用户可区分个人资料、部门知识和系统知识；
- 用户可区分 Run 与 Scheduled Task；
- 安装应用后可发现对应 Agent；
- Admin 仍能访问所有技术管理页面。

### 回滚

恢复旧导航文案和入口；底层 URL 不变。

## 9. Phase 6：是否新增 Agent 实体的决策门

Phase 1–5 上线并经过真实使用后，才评估 `agents` 表。

必须提供实际证据：

- 同一 Skill 需要多个独立业务 Agent；
- Agent 的发布/停用必须独立于 Skill；
- 需要独立部门分发或独立审批；
- 需要不能由 Workflow Skill 表达的确定性多 Skill 编排；
- 产品元数据已经无法合理附着于 Skill。

评审必须回答：

1. 不新增 Agent 表会出现什么真实故障；
2. Agent Version 如何绑定 Skill Version；
3. 历史 Run 如何保存双重快照；
4. 权限是否仍复用 Department 和现有访问策略；
5. 如何避免第二套 Knowledge、Run、Artifact 所有权；
6. 如何迁移和回滚。

未通过决策门，不实施 Agent 持久化。

## 10. Workspace 实体决策门

Workspace 继续保持非目标。

只有出现当前 Department 无法表达的真实场景才可提案，例如：

- 同一 Department 内多个独立项目空间；
- 跨 Department 的长期共享空间；
- 独立成员、权限、生命周期和资源归属；
- 同一资源需要多空间归属。

提案必须明确一对一/一对多/多对多关系、权限主对象、迁移和双重归属处理。没有真实故障，不新增。

## 11. 全局回滚和兼容策略

- 所有新产品入口受 feature flag 控制；
- 旧 `/my-skills`、`/skills/*`、`/chat`、`/skill-runs`、`/library`、`/scheduled-tasks` 保留；
- API 只增字段，不删除已有字段；
- 新 adapter 失败时回到原始详情和下载接口；
- 不迁移主表，不需要大规模数据回滚；
- Knowledge Source of Truth 继续是 PostgreSQL + Qdrant 主链；
- 新 UI 不改变 Evidence Gate、Method Version 和 Audit 行为。

## 12. 全局完成标准

v2.1 产品层完成必须同时满足：

- 业务用户可以在不理解 Skill 技术概念的情况下完成一次 Agent 闭环；
- Department 和现有权限仍是唯一访问判断主链；
- 没有 Organization、Workspace、Membership 新表；
- 没有通用 Task、Run、Artifact 新表；
- 历史 Run 可复现；
- 医疗结论仍受 Evidence 约束；
- 旧入口可用且新功能可关闭；
- 是否需要更深领域统一由真实使用数据决定，而不是架构偏好决定。