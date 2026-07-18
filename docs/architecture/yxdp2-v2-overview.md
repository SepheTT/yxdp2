# yxdp2 v2.1 架构总览

## 1. 最终定位

yxdp2 是面向医院或企业私有化独立部署的 AI 工作平台。

目标是在现有 Skill、Method、Runtime、Knowledge、Chat、Run 和 Artifact 能力之上，形成面向业务人员的产品体验，而不是建设多租户 SaaS 或重新发明一套执行平台。

本版架构已经完成关键决策冻结：

- 一套部署只服务一家医院或企业；
- Department 继续承担真实组织上下文和已有资源边界；
- Agent 是普通用户看到的业务化产品视图；
- Skill/Skill Version 是唯一正式能力和版本载体；
- 一个 Agent 对应一个 Published Skill；
- Agent 不拥有独立于 Skill 的审批、发布、停用或版本生命周期；
- 多能力确定性编排统一由现有 Workflow Skill 表达；
- 不新增 Agent、Organization、Workspace、Membership、通用 Task、Run、Artifact 领域表；
- Method Distillation + Evidence-constrained Runtime 是不可破坏的核心。

## 2. 已确认的业务前提

### 2.1 单机构私有化部署

不存在同一套部署服务多家医院的需求，因此不新增：

```text
organizations
organization_members
organization_id
Organization Switcher
```

医院名称、Logo、系统标题和品牌属于部署配置或系统设置。

`external_tenants` 继续只表示外部 API 接入方隔离，不代表医院主体。

### 2.2 Department 是现有业务边界

当前代码已经具备：

- User 的 `department`；
- `is_department_head`；
- Department 管理 API；
- 文件和知识的 `department_id`；
- system、department、personal 知识范围；
- Run 读取中的部门和部门负责人权限判断。

因此不新增 Workspace 作为第二套资源边界。

### 2.3 Agent 决策已经冻结

已确认：

1. 同一个 Skill 不需要发布为多个业务 Agent；
2. Agent 不需要独立于 Skill 的审批和生命周期；
3. 不存在现有 Workflow Skill 无法表达的确定性多 Skill 流程。

因此：

```text
Agent = Published Skill 的业务化投影
Agent lifecycle = Skill lifecycle
Multi-capability orchestration = Workflow Skill
```

本架构不规划 `agents`、`agent_versions`、`agent_skills` 表。

## 3. 对上一版的硬判断

### 正确部分

- 产品应从面向技术人员的 Skill Platform 演进为业务 AI 工作平台；
- 普通用户应使用 Agent，而不是理解 Prompt、Runtime、Workflow、Tool Policy；
- 页面需要 Chat、文件输入、执行进度、证据、产物和历史；
- 必须渐进迁移并复用现有执行链路。

### 过度设计

- Organization → Workspace → Membership 的 SaaS 模型；
- Workspace 作为数据库实体和资源边界；
- 在验证产品价值前重构身份权限；
- 新建通用 Task、Run、Artifact 表；
- 新建独立 Agent 生命周期；
- 第一阶段设计多 Agent 或自由多 Skill 组合。

### 与现有代码重复或冲突

- Membership 与 User/Role/Department 重复；
- Workspace 与 Department、owner、visibility、知识范围重复；
- 新 Task 与 `scheduled_tasks` 及一次 Run 语义冲突；
- 新 Run 与 review/general/chat/external Run 及 `/skill-runs` 冲突；
- 新 Artifact 与现有多条产物链路冲突；
- 独立 Agent 表会复制 Skill 的身份、版本、发布、权限和运行配置。

## 4. 最小核心模型

### 4.1 真实持久化对象

```text
User ───────────── Department
 │                       │
 │                       └── Department Knowledge / Resources
 │
 ├── Role / Access Profile / Capability Flags
 ├── Personal Files / Knowledge
 ├── Chat Sessions
 ├── Scheduled Tasks
 └── Existing Runs

Skill
 └── Skill Version
      ├── Method Version / Source / Compile Hash
      ├── Runtime / Workflow / Tool Authority
      ├── Launch Contract / Entry Shell
      ├── Knowledge Bindings
      ├── Output Contract
      └── Evidence Configuration

Skill Version + User Context + Input
 └── Existing Runtime
      └── Existing Physical Run
           ├── Audit / Evidence Trace
           └── Existing Artifact Implementation
```

### 4.2 产品读取模型，不新增表

```text
AgentSummary / AgentDetail
 = accessible Published Skill
 + resolved Published Skill Version
 + business-facing metadata
 + readiness

AgentWorkspace
 = AgentDetail
 + existing Chat or Case Workspace
 + Execution Timeline
 + Artifact / Evidence

WorkContext
 = Current User
 + Department
 + Permissions
 + Agents
 + Knowledge
 + Recent Runs / Artifacts

ExecutionSummary / ExecutionTimeline
 = adapters over existing run implementations

ArtifactReference
 = adapters over existing artifact implementations
```

## 5. Workspace 最终定义

“工作区”只表示前端聚合视图：

> 当前用户在其个人和部门权限范围内，可使用的 Agent、知识、任务、运行和产物。

工作区：

- 没有独立数据库表；
- 没有 `workspace_id`；
- 不拥有资源；
- 不参与权限判断；
- 不需要成员管理；
- 不提供 Workspace Switcher。

管理员跨部门查看使用页面级 Department Filter，不切换身份。

## 6. Agent 最终定义

### 6.1 一对一产品投影

```text
one Agent
  ↔ one Published Skill
       ↔ one resolved Published Skill Version per launch
```

Agent 的价值是把底层能力翻译成业务语言：

- 名称和用途；
- 适用/不适用场景；
- 输入要求和示例；
- 知识范围；
- 输出类型；
- 当前可运行性；
- 证据、下载和追溯说明。

### 6.2 生命周期

```text
Skill draft      → 不进入 Agent 目录
Skill published  → readiness 通过后 Agent 可用
Skill archived   → Agent 停用，历史 Run 仍可读
Skill drift/error→ Agent 不可用并展示原因
```

不存在独立 Agent Draft、Published、Disabled、Version 状态。

### 6.3 多能力编排

需要多个底层能力时，必须建成一个正式的 Workflow Skill，由 Skill Version 固定编排、输入、工具、输出、Method 和 Evidence 约束。

Agent 层不临时组合多个 Skill，不维护 `agent_skills`，不承担编排职责。

## 7. Knowledge、Task、Run、Artifact 决策

### Knowledge

继续使用 system、department、personal 以及 Skill KB Binding。

有效知识范围：

```text
User Authorized Scope
∩ Department Boundary
∩ Skill Allowed Scope
∩ Current Session Selection
```

Agent 只能缩小权限，不能扩大权限。

### Task

“任务”是产品导航术语，不是新领域实体：

- 人工执行由 Run 表达；
- 定时定义由 `scheduled_tasks` 表达；
- Default Agent 的 run-local task plan 只属于一次运行内部状态。

### Run

不物理合并 Run 表。继续以 `/skill-runs` 和服务 Adapter 建立统一读取体验。

### Artifact

不新增通用 Artifact 表。定义统一 `ArtifactReference`，映射现有 review、general、chat/session、external 产物。

## 8. 产品导航

```text
工作台
工作区
智能体
知识
任务
AI 应用中心
管理中心
```

- **工作台**：快捷启动、最近任务、最近产物和异常提醒；
- **工作区**：个人/部门工作聚合视图；
- **智能体**：Published Skill 的业务化目录、详情和运行入口；
- **知识**：个人资料、部门资料和知识使用入口；
- **任务**：运行记录与计划执行；
- **AI 应用中心**：院内可用能力的安装和启用入口，不建设公网生态；
- **管理中心**：Skill/Method、KB、用户、部门、模型、审计和外部 API。

Skill Studio、Method Studio、Prompt、Runtime 等技术页面只进入管理中心。

## 9. 最短价值闭环

```text
用户选择业务 Agent
 → 输入文字或文件
 → 系统解析到具体 Published Skill Version
 → 按既定 Method、KB、Tool Policy 和 Runtime 执行
 → 展示真实进度、证据状态和失败原因
 → 生成可预览、可下载、可追溯的结果
 → 历史 Run 保留 Skill Version、Method、Evidence 和 Audit
```

## 10. 非目标与硬边界

v2.1 不做：

- 多组织、多租户 SaaS；
- Organization、Membership、Workspace 持久化；
- Agent、Agent Version、Agent Skill 持久化；
- Agent 独立生命周期；
- Agent 层多 Skill 编排；
- 身份权限体系重写；
- Task/Run/Artifact 物理统一；
- 主知识库存储迁移；
- 多 Agent 自治系统；
- 公网 Agent Marketplace；
- 一次性重写全部前端路由；
- 破坏 Method、Evidence、Audit 或历史可复现性的实现。

若未来业务事实发生根本变化，必须重新提出架构 RFC，不能在实现过程中自行扩张。

## 11. 实施顺序

1. 冻结现状清单和产品读取契约；
2. 建立 Agent Projection API；
3. 建立 Agent 目录和详情；
4. 复用 Chat/Skill Workspace 完成 Agent 使用闭环；
5. 完善统一 Execution Timeline 与 ArtifactReference；
6. 建立 WorkContext 聚合视图；
7. 整理知识、任务、AI 应用中心和管理中心导航。

整个实施过程中不新增 Agent 或 Workspace 领域实体。