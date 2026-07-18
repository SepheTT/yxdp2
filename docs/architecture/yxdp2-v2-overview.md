# yxdp2 v2.1 架构总览

## 1. 本文结论

yxdp2 的下一阶段目标是：

> 在现有 Skill、Method、Runtime、Knowledge、Chat、Run 和 Artifact 能力之上，形成面向医院业务人员的单机构私有化 AI 工作平台。

本轮设计不建设多租户 SaaS，也不把“Enterprise AI Workspace”当作必须落地的领域模型。

明确决策：

- 一套部署只服务一家医院或一家企业。
- 不新增 `organizations`、`organization_members`、`organization_id`。
- 不新增 `workspaces`、`workspace_members`、`workspace_id`。
- `external_tenants` 继续只表示外部 API 接入方隔离，不代表医院或企业主体。
- Department 继续作为现有组织归属、知识范围和部分资源访问判断的业务边界。
- “工作区”保留为前端产品视图，不是持久化领域实体。
- Agent 保留为普通用户看到的产品对象；Skill/Skill Version 是其执行基础。
- 第一阶段不新增通用 Task、Run、Artifact 表，不物理合并现有运行链路。
- 现有 Method Distillation + Evidence-constrained Runtime 是不可破坏的核心约束。

## 2. 已核查的当前事实

本方案以当前 `main` 为依据，重点确认了以下事实：

1. `users` 已有 `role`、`department`、`is_department_head` 等字段，系统已有 admin/member/viewer 角色语义。
2. 已有 `departments` 管理 API，部门也被知识库和用户引用。
3. 文件与知识对象已经使用 `visibility_scope`、`owner_user_id`、`department_id` 等字段。
4. 知识库已有 system、department、personal 三种 `kb_tier`。
5. `skills`、`skill_versions` 已承载运行模式、入口壳、输出对象、工具权限、`agent_policy_json`、Method 版本和证据配置。
6. `/skill-runs` 已是统一运行入口，并根据用户、角色、部门和部门负责人身份读取不同底层运行对象。
7. 系统仍存在 `review_runs`、`general_runs`、Chat/Session Run、外部运行等不同物理实现。
8. `scheduled_tasks` 已是独立的计划执行定义，不应与“任务中心”重复建模。
9. 产物已经存在于 review、general run、session/chat、external run 等多条链路中。
10. `ChatView`、`SkillWorkspacePage`、`RunHistoryDrawer`、`ArtifactPanel`、运行进度和工作流轨迹组件已经形成可复用基础。
11. 运行审计已保存 Skill Version、KB Snapshot、模型、Prompt Hash、Retrieval Trace、Evidence 统计等信息。

因此，本轮不是重建平台，而是建立一个更清晰的产品层和统一读取层。

## 3. 对上一版的硬判断

### 正确的判断

- 从技术人员使用的 Skill Platform 演进为业务人员使用的 AI 工作平台。
- Agent 是用户看到的业务入口，Skill 是内部执行能力。
- 普通成员不应被迫理解 Prompt、Runtime、Workflow、Tool Policy 等技术概念。
- 应保留 Chat、文件输入、执行时间线、产物、证据和运行历史等工作体验。
- 应采用渐进迁移，不推倒现有运行链路。

### 过度设计

- 把单机构私有化部署套入 Organization → Workspace → Membership 的 SaaS 模型。
- 默认新增完整 Workspace 领域对象和切换器。
- 在 Agent 产品价值尚未验证前重构身份、权限和资源归属。
- 为了模型整齐而新增通用 Task、Run、Artifact 表。
- 第一阶段即设计多 Skill Agent、自主规划器或多 Agent 协作。

### 与现有代码重复或冲突

- Organization 与部署事实重复。
- Workspace 与 Department、个人范围、知识可见范围形成第二套边界。
- Membership 与现有 User/Role/Department 权限链重复。
- 新 Task 与 `scheduled_tasks` 及现有运行请求语义冲突。
- 新 Run 与 `review_runs`、`general_runs`、Chat/Session Run 及 `/skill-runs` 聚合能力重复。
- 新 Artifact 表会与多种现有产物存储和下载接口并行存在。

## 4. 新的最小核心模型

### 4.1 持久化领域对象

```text
User ── belongs to ── Department
  │                         │
  │                         ├── Department Knowledge
  │                         └── Department-visible resources
  │
  ├── Role / Access Profile / Capability flags
  ├── Personal Knowledge / Files
  └── Runs / Sessions / Scheduled Tasks

Skill
  └── Skill Version
        ├── Method Version / Compile Hash / Source Document
        ├── Runtime / Workflow / Tool Authority
        ├── Launch Contract / Entry Shell
        ├── Output Contract
        ├── Knowledge Bindings
        └── Agent Policy

Skill Version + User Context + Input
  └── Existing Runtime
        └── Existing physical Run
              ├── Evidence / Audit Trace
              └── Existing Artifact implementation
```

### 4.2 产品读取模型，不新增表

```text
AgentCard / AgentDetail
  = Published Skill + resolved Skill Version + product-facing metadata

AgentWorkspace
  = AgentDetail + Chat/Structured Input + Run Progress + Artifact + Evidence

WorkContext（工作区视图）
  = Current User + Department + Permissions + Agents + Recent Runs + Knowledge

ExecutionSummary / ExecutionTimeline
  = adapters over review/general/chat/external runs

ArtifactReference
  = adapters over existing artifact implementations
```

## 5. Workspace 的最终判断

本阶段不新增 Workspace 实体。

“工作区”定义为：

> 按当前用户、部门、权限和最近工作聚合出的前端工作视图。

它不拥有资源，不参与权限判定，也不生成 `workspace_id`。

当前 Department 已能表达实际业务边界。现阶段没有已确认的场景证明必须存在独立 Workspace。只有未来出现以下真实需求，才重新评估：

- 同一部门内需要多个长期独立、权限不同的项目空间；
- 一个项目需要跨多个部门共享资源且无法通过现有授权表达；
- 同一资源必须同时属于多个业务空间；
- 独立空间需要自己的成员、生命周期、审计和配置。

在这些需求出现前，Workspace 只属于产品语言。

## 6. Agent 的第一阶段定义

第一阶段 Agent 是单一、确定性的业务化入口：

```text
Agent（产品读取模型）
  └── exactly one published Skill
        └── one resolved published Skill Version at launch time
```

用户选择 Agent 而不是 Skill，因为 Agent 提供：

- 业务名称、适用场景和输入说明；
- 推荐入口：Chat 或结构化病例工作区；
- 默认知识范围；
- 固定工具和运行策略；
- 明确的结果类型和下载方式；
- 非技术化的状态和错误解释。

第一阶段不支持：

- 一个 Agent 任意组合多个 Skill；
- 自主多 Agent；
- 无限循环规划；
- Agent 社交或协作网络；
- 绕过现有 Skill Version、证据约束或权限链路。

Agent 初期不要求新增 `agents` 表。优先由已发布 Skill、已解析 Skill Version、入口协议、卡片文案和现有权限投影出 Agent。只有产品验证后确认需要独立生命周期、独立品牌、同一 Skill 多个业务入口或确定性多 Skill 编排时，才评估持久化 Agent 实体。

## 7. Run、Task、Artifact 的最终判断

### Task

“任务”是产品导航名称，不新增通用 Task 实体。

- 一次人工执行由现有 Run 表达。
- 定时定义继续由 `scheduled_tasks` 表达。
- Chat 内部 run-local task plan 继续属于 Default Agent 的运行内部状态。

### Run

不物理合并 Run 表。继续以 `/skill-runs` 和适配服务作为统一读取入口，必要时补齐 DTO，而不是迁移底层数据。

### Artifact

不新增通用 Artifact 表。先定义统一 `ArtifactReference` 契约，由不同产物实现提供预览、下载、证据和来源引用。

## 8. 产品导航

目标导航保留，但含义重新定义：

- **工作台**：当前用户的快捷入口和最近工作。
- **工作区**：当前个人/部门工作聚合视图，不是资源容器。
- **智能体**：业务 Agent 目录、详情与执行入口。
- **知识**：个人资料、部门资料和可用知识的业务视图。
- **任务**：运行记录和计划执行的产品入口。
- **AI 应用中心**：院内可安装、可启用的业务应用目录，不建设公网生态。
- **管理中心**：用户、部门、Skill/Method、知识治理、运行审计、模型和外部 API 管理。

不提供 Organization Switcher 或 Workspace Switcher。顶部仅展示当前部门标签；管理员跨部门查看时使用页面级筛选器。

## 9. 最短价值闭环

第一阶段必须完成下面这一条闭环：

```text
用户打开智能体目录
  → 选择一个业务 Agent
  → 输入文字或文件
  → 系统按既定 Skill Version、Method、KB、Tool Policy 执行
  → 展示排队、执行步骤、证据状态和失败原因
  → 生成可预览、可下载、可追溯的结果
  → 历史页面能够还原当时的 Skill Version、Method Version 和 Evidence Trace
```

任何不能直接支持该闭环的领域重构都不进入第一阶段。

## 10. 非目标和禁止扩张

v2.1 第一轮明确不做：

- 多组织、多租户 SaaS；
- Organization、Membership、Workspace 持久化；
- 身份权限体系重写；
- Run/Task/Artifact 物理统一；
- 主知识库存储迁移；
- 多 Agent 自治系统；
- 公网 Agent Marketplace；
- 为新导航一次性重写全部前端路由；
- 破坏 Method Distillation、Evidence Gate、审计或历史可复现性的任何快捷实现。

## 11. 实施顺序

1. 冻结现状清单与产品读取契约。
2. 形成 Agent 投影 API 和 Agent 目录。
3. 复用现有 Chat/Skill Workspace 完成 Agent 使用闭环。
4. 增加工作区聚合视图和产品导航。
5. 补齐统一 Execution Timeline 与 ArtifactReference。
6. 优化知识中心和 AI 应用中心展示。
7. 根据真实使用数据决定是否需要独立 Agent 表；Workspace 实体继续保持待证状态。

详细范围、验收条件和回滚方案见同目录其他文档。