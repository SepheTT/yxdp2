# yxdp2 v2.1 前端产品与改造方案

## 1. 目标

前端改造目标不是重写现有页面，而是把已有 Skill、Chat、Run、Knowledge 和 Artifact 能力重新组织成业务用户能理解的 AI 工作平台。

产品语言：

- 普通用户看到 Agent、任务、知识、结果和证据；
- 技术人员和管理员才看到 Skill、Method、Runtime、Prompt、Workflow 和 Tool Policy；
- “工作区”表示当前用户的工作聚合视图，不表示数据库 Workspace。

## 2. 一级导航

目标导航：

```text
工作台
工作区
智能体
知识
任务
AI 应用中心
管理中心
```

不提供 Organization Switcher 或 Workspace Switcher。

顶部只显示：

- 当前医院/企业品牌：来自系统配置；
- 当前登录用户；
- 当前所属部门标签；
- 管理员在需要跨部门查看的页面使用“部门筛选器”，而不是切换身份或 Workspace。

## 3. 角色与导航可见性

### Viewer

可见：

- 工作台；
- 工作区只读视图；
- 智能体目录和详情；
- 知识只读内容；
- 有权限查看的任务和产物。

不可见：

- 发起新运行；
- 上传和编辑知识；
- Skill/Method 技术管理；
- 系统管理。

### Member

在 Viewer 基础上增加：

- 启动 Agent；
- 上传/引用文件；
- 使用个人和部门知识；
- 查看、保存和下载自己的产物；
- 创建和管理自己的计划执行；
- 提交知识审批请求。

### Department Head

在 Member 基础上按现有规则增加：

- 查看部门运行；
- 查看部门知识和使用概况；
- 查看部门级结果和待处理事项。

Department Head 不是新的一级角色，UI 使用用户现有 capability flag。

### Admin

增加：

- 跨部门筛选；
- 管理用户、部门、Skill/Method、知识库、模型、运行审计、应用中心和外部 API；
- 查看技术配置和诊断信息。

## 4. 路由方案

### 4.1 新增产品路由

```text
/                         工作台
/workspace                当前工作区聚合视图
/agents                   Agent 目录
/agents/[agentKey]        Agent 详情
/agents/[agentKey]/work   Agent 工作页入口壳
```

### 4.2 保留并继续使用的现有路由

```text
/chat
/chat/[sessionId]
/skill-runs
/skill-runs/[runId]
/library
/scheduled-tasks
/market
/my-skills
/skills/[skillId]/run
/skills/[skillId]/chat
```

### 4.3 管理路由

现有技术型页面集中归入“管理中心”导航分组，但第一阶段不强制迁移 URL：

```text
/users
/departments
/skills
/skill-assets
/skill-studio
/document-distillation
/kb
/kb-submissions
/admin-market
/admin-settings
/platform-config
/audits
/external-apis
/external-tenants
```

### 4.4 路由迁移原则

- 新导航可以先指向现有路由；
- 不一次性改写 URL；
- 旧链接保持可用；
- 新页面稳定后再增加 redirect；
- 不把 `/external-tenants` 改名为医院 Organization 管理。

## 5. 页面方案

## 5.1 工作台 `/`

### 目标用户

所有登录用户。

### 核心任务

- 快速开始一个常用 Agent；
- 回到最近运行；
- 查看进行中和失败任务；
- 发现需要处理的证据不足或人工复核结果。

### 布局

```text
Header：欢迎语 + 部门标签 + 全局搜索

主区域：
  1. 快速开始 Agent 卡片
  2. 进行中/需处理状态条
  3. 最近任务列表
  4. 最近产物
  5. 管理员快捷入口（仅 Admin）
```

### 复用

复用当前首页：

-欢迎区；
- Quick Links；
- Recent Skill Runs；
- Admin Shortcuts。

改造重点：把“浏览能力”替换为“选择智能体”，把技术 Skill 文案替换为业务文案。

### 状态

- 首次使用：推荐 3–6 个 Agent；
- 加载失败：保留各模块独立重试；
- 无最近任务：引导选择 Agent；
- 有失败任务：展示失败原因摘要和“查看详情”；
- 有证据不足：使用独立黄色状态，不显示为系统失败。

## 5.2 工作区 `/workspace`

### 定义

工作区是当前用户和部门的聚合视图，不是资源容器。

### 目标用户

Member、Department Head、Admin；Viewer 可只读。

### 核心任务

- 查看当前部门和个人工作概况；
- 访问常用 Agent；
- 查看最近 Run 和 Artifact；
- 查看个人/部门知识状态；
- 查看计划执行摘要。

### 布局

```text
Header：工作区 / 当前部门标签
顶部摘要：我的任务、部门任务、知识数量、进行中计划
左侧主栏：
  - 常用 Agent
  - 最近运行
右侧上下文栏：
  - 我的资料
  - 部门知识
  - 计划执行
  - 待复核/证据不足
```

### 管理员跨部门查看

页面顶部提供 `部门筛选`：

- 默认“我的视角”；
- Admin 可选具体 Department；
- 选择只改变查询筛选，不改变当前用户身份；
- 不显示“切换 Workspace”。

### 空状态

- 无部门：展示个人工作区，不虚构部门；
- 无 Agent：提示管理员发布可用能力；
- 无部门知识：允许 Member 发起资料提交；
- 无任务：引导启动 Agent。

## 5.3 智能体目录 `/agents`

### 目标用户

所有登录用户。

### 核心任务

- 按业务用途发现 Agent；
- 判断输入要求和输出类型；
- 判断当前是否可运行；
- 进入详情或直接启动。

### 页面布局

```text
Header：智能体
Toolbar：搜索 / 分类 / 输入类型 / 状态
Main：响应式 Agent Card Grid
```

### Agent 卡片字段

- Agent 名称；
- 一句话用途；
- 适用场景标签；
- 输入摘要；
- 输出摘要；
- 入口类型：对话/病例工作页；
- 当前状态：可用、需配置、维护中、已停用；
- 范围：全院、部门、个人；
- 最近更新时间；
- 主按钮：开始使用；
- 次按钮：查看详情。

普通用户卡片不显示：

- Skill Code；
- Runtime Adapter；
- Prompt；
- Tool；
- Agent Policy；
- Method Compile Hash。

### 状态

- loading：卡片 Skeleton；
- empty：说明当前没有可用 Agent，不建议用户去 Skill Studio；
- unavailable：卡片可查看但禁用运行，显示具体原因；
- maintenance：显示维护时间或状态页入口；
- permission denied：不展示该卡片，避免泄漏能力信息。

## 5.4 Agent 详情 `/agents/[agentKey]`

### 核心任务

启动前理解业务用途、输入、知识和输出。

### 布局

```text
Header：返回智能体 / Agent 名称
主栏：
  - 业务说明
  - 适用/不适用场景
  - 输入要求和示例
  - 输出说明
  - 证据与审计说明
右栏：
  - 当前状态
  - 可用知识范围
  - 支持的文件类型
  - 开始使用按钮
  - 最近运行入口
```

### 交互

- “开始使用”根据 `entry_shell` 进入 Agent Work；
- 用户可在开始前选择允许的知识范围，但不能选无权访问的范围；
- 对必填文件提前校验；
- 不在详情页暴露 Skill 编辑入口；
- Admin 可见“在管理中心查看底层能力”链接。

## 5.5 Agent 工作页 `/agents/[agentKey]/work`

该路由是产品入口壳，根据 `entry_shell` 复用现有页面。

### Chat Shell

适用：咨询、写作、研究、通用分析。

布局：

```text
左侧：Session 历史
中间：ChatView
右侧互斥面板：
  - 执行历史/时间线
  - 文件
  - Artifact
顶部上下文区：
  - Agent 名称
  - 知识范围
  - 输入要求
  - 当前状态
```

直接复用：

- `ChatView`；
- `ChatSessionSidebarNav`；
- `RunHistoryDrawer`；
- `ArtifactPanel`；
- `SessionFilesPanel`；
- `RunProgress`；
- `WorkflowTracePanel`；
- `DocumentGroundedAnswer`。

现有 `SkillWorkspacePage` 改造成可接收 Agent ViewModel 的薄壳，而不是复制一份新的 Chat 页面。

### Case Workspace

适用：病例、处方、病历质控等结构化任务。

布局：

```text
顶部：Agent 名称 + 状态 + 输入摘要
左栏：病例/文件/输入配置
主栏：执行进度、结果、Finding
右栏：证据、原文、产物和审计信息
```

直接复用：

- Skill Run 创建页；
- Skill Run Detail；
- Case Processing Inspector；
- Evidence Preview；
- Finding Anchor；
- 报告导出。

### 运行状态

#### 等待输入

- 清晰列出必填项；
- 提供样例；
- 未满足 Launch Contract 时禁用提交。

#### 上传/解析中

- 文件级进度；
- 单个文件失败允许移除和重试；
- 不进入模型执行前就显示“分析中”。

#### 排队中

- 显示 queued；
- 支持取消；
- 不伪造执行步骤。

#### 执行中

- 使用真实 Run Progress/Event；
- 显示当前阶段；
- 支持打开时间线；
- Artifact 可以增量预览时复用 Live Preview。

#### 证据不足

- 状态为“信息/证据不足”；
- 展示缺失项；
- 提供补充材料或重新运行入口；
- 不显示为红色系统错误。

#### Blocked

- 说明哪条方法/规则阻断；
- 不显示无证据结论；
- 展示可执行的下一步。

#### Failed

- 区分文件、工具、模型、超时和服务维护；
- 提供可重试范围；
- 保留已生成的局部产物或轨迹时明确标为不完整。

#### Completed

- 默认打开主 Artifact 或核心结果；
- 展示证据覆盖状态；
- 支持下载、保存到资料库、查看审计和再次运行。

## 5.6 知识

### 产品入口

第一阶段导航“知识”优先指向现有 `/library`，并在页面中增加：

- 我的资料；
- 部门资料；
- 可检索知识；
- 提交到知识库；
- 处理状态。

Admin 的正式知识治理仍使用 `/kb`。

### 目标用户和任务

普通成员：

- 上传个人文件；
- 引用个人和部门资料；
- 提交资料审批；
- 查看解析状态。

Department Head：

- 查看部门知识概况；
- 查看待处理提交；
- 不自动拥有 Admin 级系统知识管理权限。

Admin：

- 管理 system/department/personal KB；
- 查看解析、索引和图谱状态；
- 维护 Skill KB Binding。

### 页面状态

明确区分：上传中、解析中、索引中、可检索、解析失败、索引失败、已失效。

## 5.7 任务

### 第一阶段路由

导航“任务”继续指向 `/skill-runs`，页面升级为两个 Tab：

```text
运行记录
计划执行
```

计划执行 Tab 可链接或嵌入 `/scheduled-tasks`。

### 运行记录

复用 `SkillRunsBoardPage`，增加：

- Agent 名称；
- Run 来源；
- 状态和结果状态分离；
- Evidence 状态；
- Artifact 数量；
- 部门筛选（Department Head/Admin）；
- 查看时间线和产物。

### 计划执行

继续使用现有 Scheduled Task 页面和 API，显示：

- 计划名称；
- 关联 Agent/Skill；
- 触发规则；
- 下次运行；
- 最近运行结果；
- 暂停/恢复/立即执行。

不将 Scheduled Task 与一次 Run 混为同一行对象。

## 5.8 AI 应用中心

### 定位

院内可用业务应用目录，不是公网 Marketplace。

第一阶段复用 `/market` 和安装机制，产品上改名“AI 应用中心”。

展示：

- 应用名称和业务场景；
- 适用部门；
- 发布方/可信等级；
- 安装状态；
- 依赖和 readiness；
- 安装后会出现的 Agent。

不做：

- 付费交易；
- 公网开发者生态；
- 社交评分体系；
- 跨 Organization 分发。

## 5.9 管理中心

### 技术型页面位置

以下内容只放管理中心或有授权的专家入口：

- Skill Studio；
- Method Studio / 文档蒸馏；
- Prompt、Schema、Runtime、Workflow；
- Tool Authority；
- Skill Version 发布；
- Knowledge Binding；
-运行审计和诊断。

普通成员不应通过一级导航看到“实验室”。

### 管理中心分组

```text
人员与组织
  - 用户管理
  - 部门管理

AI 能力与方法
  - 能力管理
  - Skill Studio
  - 文档蒸馏 / Method Studio
  - 能力资产
  - 应用中心管理

知识治理
  - 系统知识库
  - 资料审批

运行与平台
  - 运行审计
  - 模型和平台配置
  - Runtime Diagnostics
  - Sandbox / Offline Delivery

外部接入
  - External APIs
  - External Tenants
```

## 6. 导航迁移

当前 Sidebar 有“工作台”“实验室”“管理”。

分阶段调整：

### F1

- 保留工作台；
- “我的能力”改为“智能体”；
- “能力广场”改为“AI 应用中心”；
- 技术型“创作中心/能力矩阵”移入管理中心；
- 不改变旧 URL。

### F2

增加：

- 工作区；
- 知识；
- 任务。

### F3

在新页面稳定后清理重复入口，但保留 redirect 和深链接兼容。

## 7. 组件复用计划

### 直接复用

```text
Header
Main
ChatView
ChatSessionSidebarNav
RunHistoryDrawer
ArtifactPanel
SessionFilesPanel
RunProgress
WorkflowTracePanel
SkillRunsBoardPage
SkillRunDetailPage
EmptyState
ListToolbar
PageSectionCard
SectionSkeleton
```

### 包装而非复制

```text
SkillCard              → AgentCard ViewModel
SkillWorkspacePage     → AgentWorkspaceShell
SkillRunDetailPage     → AgentRunDetail presentation
Market Card            → AIApplicationCard
```

### 新增组件

```text
features/agents/AgentCard.tsx
features/agents/AgentDetailHeader.tsx
features/agents/AgentLaunchSummary.tsx
features/workspace/WorkContextSummary.tsx
features/executions/ExecutionTimeline.tsx
features/artifacts/ArtifactReferenceList.tsx
features/context/DepartmentContextBadge.tsx
```

不新增全局 WorkspaceProvider。当前用户和部门继续来自现有 Auth Context；WorkContext 是页面查询数据。

## 8. 前端状态契约

所有新页面必须统一处理：

- loading；
- empty；
- permission denied；
- unavailable；
- maintenance；
- queued；
- running；
- success；
- failed；
- cancelled；
- blocked；
- insufficient_info；
- review_needed。

禁止把 `insufficient_info`、`blocked` 和 `failed` 合并为一个“失败”。

## 9. 可访问性和安全

- Viewer 不显示可提交按钮；
- 内部 Skill 字段不得进入浏览器响应；
- 前端隐藏不是权限控制，所有访问仍由后端校验；
- Evidence 引用必须链接到当前用户有权查看的来源；
- Admin 跨部门筛选必须显式显示当前筛选范围；
- 病例和文件页面不得在 URL、标题或日志中暴露敏感患者信息。

## 10. 分阶段实施与验收

### UI0：导航文案和 ViewModel

用户价值：普通用户开始看到业务 Agent 语言。

范围：Sidebar 文案、Agent ViewModel、兼容路由。

非目标：不重做页面布局。

验收：普通成员一级导航不出现 Skill Studio/实验室技术入口。

### UI1：Agent 目录和详情

用户价值：可找到、理解和启动业务 Agent。

范围：`/agents`、`/agents/[agentKey]`、AgentCard。

非目标：不改 Runtime。

验收：至少一个 Chat Agent 和一个 Case Agent 能从详情进入现有运行入口。

### UI2：Agent Workspace

用户价值：统一承接输入、进度、证据和产物。

范围：AgentWorkspaceShell，复用 ChatView 和 Skill Run 页面。

非目标：不强行统一 Chat/Case 两种壳。

验收：文字、文件、运行进度、历史 Run、Artifact、证据状态完整闭环。

### UI3：工作区

用户价值：用户和部门工作概况集中展示。

范围：`/workspace`、WorkContext 模块。

非目标：不新增 Workspace 实体。

验收：Member、Department Head、Admin 的数据范围正确。

### UI4：任务和知识整理

用户价值：运行、计划、资料和知识入口更清晰。

范围：升级 `/skill-runs`、`/library` 导航和 Tab。

非目标：不迁移底层表。

验收：用户能区分 Run、Scheduled Task、Artifact 和 Knowledge 状态。

### UI5：AI 应用中心和管理中心分组

用户价值：业务应用发现与技术管理分离。

范围：Market 文案/卡片、管理导航重组。

非目标：不建设公网市场。

验收：普通用户只看到可使用应用；技术页面集中在管理中心。

## 11. 回滚

- 新导航和 Agent 页面受 feature flag 控制；
- 关闭后恢复当前 Sidebar 和 `/my-skills`；
- 旧 `/skills/*`、`/skill-runs`、`/chat` 路由始终保留；
- 新组件只包装现有组件，不复制运行逻辑；
- 不涉及数据迁移，因此 UI 回滚不需要数据库回滚。