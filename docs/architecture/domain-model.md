# yxdp2 v2.1 最小领域模型

## 1. 目的

本文只定义当前业务确实需要的对象、边界和关系。

设计原则：

- 以现有代码和数据为事实来源。
- 不为了架构图整齐而复制已有对象。
- 持久化领域对象与前端产品视图必须明确区分。
- 新产品层只能收敛和包装现有能力，不能绕过 Method、Evidence、权限和审计。

## 2. 部署边界

一套 yxdp2 部署只承载一家医院或一家企业。

医院名称、Logo、系统标题、部署编号等属于系统配置，不是业务领域对象。

因此本阶段不存在：

- Organization 实体；
- Organization Member；
- Organization Switcher；
- `organization_id` 资源归属；
- 跨 Organization 授权或数据隔离。

`external_tenants` 属于外部 API 接入方隔离，继续保留在外部接口治理域，不进入本领域模型。

## 3. 持久化领域对象

### 3.1 User

现有对象，继续复用。

职责：

- 登录身份；
- 资源所有者；
- Run、Session、Scheduled Task 的发起者；
- Personal Knowledge 和个人文件的所有者。

现有关键属性：

- `user_id`；
- `role`：admin/member/viewer；
- `access_profile`；
- `department`；
- `is_department_head`；
- 其他能力标志，例如 clinical reviewer。

不新增 Membership 表。用户与部门的当前归属继续由现有字段表达。

### 3.2 Department

现有对象，继续作为组织和资源访问的重要边界。

职责：

- 表达医院真实业务部门；
- 支撑部门知识范围；
- 支撑部门负责人查看部门级运行和资源；
- 为部分文件、知识和运行记录提供归属信息。

Department 不是 Workspace 的底层实现，也不需要被一对一复制为 Workspace。

当前已确认的关系：

```text
Department 1 ── N User
Department 1 ── N Department Knowledge
Department 1 ── N Department-visible File/Run（按现有对象支持程度）
```

### 3.3 Role、Access Profile 和 Capability Flags

继续复用现有权限方式，不新增 Role Membership 模型。

- Role 解决基础操作级别：admin/member/viewer。
- Department 解决组织上下文。
- `is_department_head` 等标志解决特定职责。
- Object access policy、owner、visibility 和 department 共同决定对象访问。

v2.1 不把这些现有判断迁移到一套新 RBAC 表。

### 3.4 Skill

现有持久化对象，表示可版本化的执行能力集合。

Skill 继续负责：

- 能力身份和编码；
- 类别、适用场景和执行 Profile；
- 生命周期：draft/published/archived 等；
- 技术管理和发布入口。

普通业务用户不需要理解 Skill，但这不意味着删除或改名 Skill。

### 3.5 Skill Version

现有持久化对象，是运行可复现性的核心。

职责：

- 保存 Method 来源、版本和编译 Hash；
- 保存输入/输出 Schema；
- 保存 Runtime Mode、Adapter、Execution Protocol；
- 保存 Launch Contract 和 Entry Shell；
- 保存 Agent Policy、Tool Authority；
- 保存输出对象类型和 Evidence 配置；
- 作为 Run 创建时的确定性执行快照来源。

产品 Agent 在一次执行开始时必须解析到一个具体 Skill Version，不能只记录模糊的 Skill 名称。

### 3.6 Knowledge、Document、Chunk 和 Binding

继续复用现有知识体系：

```text
File
  └── KB Document
        └── KB Chunk

Skill
  └── Skill KB Binding
```

知识范围继续使用：

- system；
- department；
- personal。

有效知识范围由以下约束取交集：

```text
用户可见范围
∩ Department 边界
∩ Skill/Agent 允许范围
∩ 本次 Session 显式选择的文件
```

Agent 只能缩小知识范围，不能扩大用户原本无权访问的范围。

### 3.7 Chat Session

现有持久化对象，继续承载：

- 连续对话上下文；
- 附件和资料引用；
- Chat 消息；
- 工具调用与运行关联；
- Session Run 历史；
- 产物打开和保存体验。

Agent Workspace 可以绑定或创建 Chat Session，但不新建平行 Session 模型。

### 3.8 Run

Run 是概念上的“一次执行”，当前并非单一物理表。

已存在的物理实现包括但不限于：

- review run；
- general run；
- skill run 聚合入口；
- Chat/Session 关联运行；
- external run。

v2.1 决策：

- 不创建新的通用 `runs` 表；
- 不迁移已有 Run；
- 继续使用 `/skill-runs` 和服务适配器建立统一读取体验；
- Run 创建时必须保存或可追溯到 Skill Version、Method、KB、模型和证据审计信息。

### 3.9 Scheduled Task

现有持久化对象，语义是“计划执行定义”。

它不是普通用户一次执行的 Task，也不是 Run 的父实体。

关系：

```text
Scheduled Task
  └── triggers one or more Runs over time
```

“任务”导航可以同时展示运行记录和计划执行，但不能因此创建另一个同名 Task 表。

### 3.10 Artifact

Artifact 是用户可消费的结果概念，当前存在多种物理实现。

例如：

- review 报告；
- general run 输出文件；
- Chat/Session Artifact；
- external run Artifact；
- HTML、Markdown、PDF、表格、结构化 Finding 等。

v2.1 不新增通用 Artifact 表，而是定义统一引用契约，见第 5 节。

### 3.11 Audit、Evidence 和 Method Trace

这些不是可选附属信息，而是医疗场景的核心数据。

每次可审计执行至少应能追溯：

- `skill_id`；
- `skill_version_id` 或完整 Skill Version Snapshot；
- `method_version`；
- `method_source_doc_id`；
- `method_compile_hash`；
- KB Snapshot 或有效知识范围；
- Retrieval Trace；
- Evidence Citation；
- 模型和配置版本；
- 结果 Hash 或产物来源。

任何 Agent 包装都不得丢弃这些信息。

## 4. 产品读取模型

以下对象用于 API DTO 和前端展示，第一阶段不是数据库表。

### 4.1 AgentSummary

用于 Agent 卡片。

建议字段：

```text
agent_key
name
description
use_cases
input_summary
output_summary
entry_shell
status
readiness
scope_label
department_label
last_updated_at
underlying_skill_id
```

`agent_key` 第一阶段可以稳定映射到底层 Skill，不要求新增 ID 表。

### 4.2 AgentDetail

用于 Agent 详情和启动前校验。

```text
AgentSummary
+ launch_contract
+ accepted_file_types
+ effective_knowledge_options
+ output_object_types
+ permission/readiness result
+ resolved published skill_version summary
```

不向普通成员返回 `agent_policy_json`、Prompt、Tool Authority、Compiled DSL 等内部字段。

### 4.3 WorkContext

“工作区”页面的读取模型。

```text
current_user
current_department
role_and_capabilities
recommended_agents
recent_runs
recent_artifacts
knowledge_summary
scheduled_task_summary
```

WorkContext 无独立生命周期、无所有权、无 `workspace_id`，也不参与权限判断。

### 4.4 ExecutionSummary

统一任务列表使用的读取模型。

建议字段：

```text
run_id
source_kind
launch_source
agent_key / agent_name
skill_id / skill_version_id
owner_user_id
department_id
status
outcome
created_at / started_at / finished_at
progress_capability
artifact_count
evidence_status
error_summary
detail_url
```

`source_kind` 明确底层来源，防止适配层掩盖真实数据。

### 4.5 ExecutionTimeline

统一执行时间线协议：

```text
seq
event_type
stage
status
label
detail
occurred_at
source_ref
evidence_ref
artifact_ref
```

不同运行类型通过 Adapter 映射；无法提供的字段必须为 null 或标记 unsupported，不得伪造步骤。

### 4.6 ArtifactReference

统一产物引用协议：

```text
artifact_key
source_kind
source_run_id
title
artifact_type
media_type
size_bytes
preview_capability
download_capability
created_at
evidence_status
reproducibility_refs
```

`artifact_key` 可以是复合引用，不要求存在统一 Artifact 主表。

## 5. Agent 是否持久化

### 第一阶段决定

不新增 `agents` 表。Agent 由已发布 Skill 和已解析 Skill Version 投影生成。

这样可以直接复用：

- Skill 生命周期；
- Skill Version 发布和快照；
- Launch Contract；
- Entry Shell；
- KB Binding；
- Agent Policy；
- Output Contract；
- 现有访问策略。

### 触发重新评估的条件

只有满足至少一个已验证需求，才考虑新增 Agent 实体：

1. 同一 Skill 必须以多个完全不同的业务身份展示；
2. Agent 的发布/停用生命周期必须独立于 Skill；
3. Agent 有独立封面、说明、默认输入、部门分发策略，且不适合写入 Skill 产品元数据；
4. 需要确定性的多 Skill 编排，并且不能由现有 Workflow Skill 表达；
5. 一个 Agent 需要在不同时间切换 Skill Version，同时保持独立版本历史。

若未来新增，最低要求是：

- Agent Version 必须固定引用 `skill_version_id`；
- 权限仍以现有 User/Role/Department/Object Policy 为准；
- 不得创建第二套 Knowledge、Run 或 Artifact 所有权；
- 历史 Run 必须保存 Agent Version 与 Skill Version 双重快照。

## 6. 核心关系图

```text
                 Deployment Config
            （医院名称、Logo、品牌）
                         │
                         │ 非业务领域对象
                         ▼
User ─────────────── Department
 │                        │
 │                        └── Department Knowledge
 │
 ├── Personal Files / Knowledge
 ├── Chat Sessions
 ├── Scheduled Tasks
 └── Existing Runs

Skill ── 1:N ── Skill Version
 │                   │
 │                   ├── Method Bundle / Evidence Config
 │                   ├── Runtime / Tool / Launch Contract
 │                   └── Output Contract
 │
 └── Knowledge Bindings

[Product projection]
Agent = Published Skill + resolved Skill Version + user context
 │
 └── launches Existing Runtime
          └── Existing Physical Run
                   ├── Audit / Evidence
                   └── Existing Artifact

[Product aggregation]
WorkContext = User + Department + Agents + Knowledge + Runs + Artifacts
```

## 7. 一致性规则

1. 权限判断必须先于产品投影。
2. Agent 不得扩大 Skill 或用户的知识、工具和数据权限。
3. Run 必须绑定确定性的版本和配置快照。
4. 非 `insufficient_info` 的医疗 Finding 没有证据时必须被阻断。
5. 产品层不得把不同来源的 Run 或 Artifact 假装成同一种物理对象。
6. UI 中的“工作区”“任务”“智能体”可以是产品语言，但数据库术语必须保持准确。
7. 外部 API Tenant 不得被映射成 Organization。

## 8. 当前明确不新增的表

```text
organizations
organization_members
workspaces
workspace_members
memberships
tasks（通用任务表）
runs（通用运行主表）
artifacts（通用产物主表）
agent_skills
```

`agents` 也不在第一阶段新增范围内。

## 9. 待确认但不阻塞第一阶段的问题

只有以下问题会影响未来是否新增 Agent 持久化：

- 同一底层 Skill 是否必须发布为多个不同业务 Agent；
- 医院是否要求 Agent 独立审批、独立上下线，而不与 Skill 发布绑定；
- 是否存在不能由 Workflow Skill 表达的确定性多 Skill 业务流程。

这些问题不影响先完成单 Skill Agent 的最小闭环。