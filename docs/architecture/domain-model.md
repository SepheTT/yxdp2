# yxdp2 v2.1 最小领域模型

## 1. 目的

本文定义 yxdp2 当前业务真正需要的持久化对象、权限边界和产品读取模型。

最终原则：

- 单机构私有化部署；
- Department 继续作为真实组织上下文；
- Agent 是 Skill 的业务化投影，不是独立实体；
- 一个 Agent 对应一个 Published Skill；
- Agent 生命周期完全复用 Skill 生命周期；
- 多能力编排由 Workflow Skill 表达；
- 不复制现有 Permission、Knowledge、Task、Run、Artifact 体系；
- Method、Evidence、Audit 和历史可复现性优先于产品抽象。

## 2. 部署边界

一套部署只服务一家医院或企业。

医院名称、Logo、系统标题、部署编号属于系统配置，不是领域对象。

明确不存在：

```text
Organization
Organization Member
organization_id
Organization Switcher
```

`external_tenants` 只属于外部 API 接入方治理，不进入医院组织模型。

## 3. 持久化领域对象

### 3.1 User

继续复用现有 User。

关键属性：

- `user_id`；
- `role`：admin/member/viewer；
- `access_profile`；
- `department`；
- `is_department_head`；
- 其他 capability flags。

User 承担：

- 登录身份；
- 文件、知识、Session、Scheduled Task 和 Run 的发起/所有关系；
- 权限判断中的主体。

不新增 Membership 表。

### 3.2 Department

继续复用现有 Department。

职责：

- 表达医院或企业真实部门；
- 支撑部门知识范围；
- 支撑部门负责人查看部门级运行和资源；
- 为已支持 `department_id` 的文件、知识和 Run 提供归属。

```text
Department 1 ── N User
Department 1 ── N Department Knowledge
Department 1 ── N Department-visible Resource
```

Department 不复制为 Workspace。

### 3.3 Role、Access Profile 和 Capability Flags

继续复用：

- admin/member/viewer；
- `access_profile`；
- `is_department_head`；
- owner；
- visibility；
- department；
- object access policy；
- Skill owner/admin policy。

v2.1 不迁移到新 RBAC 或 Membership 模型。

### 3.4 Skill

Skill 是正式能力身份和生命周期载体。

职责：

- 能力身份、名称、编码和类别；
- execution profile、skill kind、domain engine；
- 生命周期：draft、published、archived 等；
- 技术管理、发布、回滚和归档。

普通用户不直接面对 Skill 技术页面，但 Skill 仍是唯一正式能力实体。

### 3.5 Skill Version

Skill Version 是运行可复现性的核心。

职责包括：

- Method Source、Method Version、Compile Hash；
- Input/Output Schema；
- Runtime Mode、Adapter、Execution Protocol；
- Launch Contract、Entry Shell；
- Agent Policy、Tool Authority；
- Output Object Types；
- Evidence Configuration；
- Skill Version Snapshot。

每次运行必须解析到并记录一个具体 Skill Version。

### 3.6 Workflow Skill

Workflow 不是 Agent 层的自由组合关系，而是正式 Skill 类型。

需要多个底层能力时：

```text
Workflow Skill
 └── fixed deterministic orchestration
      ├── fixed inputs
      ├── fixed child capabilities/tools
      ├── fixed output contract
      ├── fixed Method/Evidence policy
      └── versioned by Skill Version
```

因此不新增 `agent_skills` 或 Agent 编排关系。

### 3.7 Knowledge、Document、Chunk 和 Binding

继续复用：

```text
File
 └── KB Document
      └── KB Chunk

Skill
 └── Skill KB Binding
```

知识范围保持：

- system；
- department；
- personal。

有效知识范围：

```text
User Authorized Scope
∩ Department Boundary
∩ Skill Allowed Scope
∩ Current Session Selection
```

Agent 产品视图只能解释或缩小范围，不能扩大权限。

### 3.8 Chat Session

继续承载：

- 连续对话上下文；
- 消息；
- 附件和资料引用；
- 工具调用；
- Session Run 历史；
- Artifact 打开和保存体验。

Agent Workspace 复用现有 Chat Session，不新建平行 Session。

### 3.9 Run

Run 是“一次执行”的概念，但当前具有多种物理实现：

- review run；
- general run；
- Chat/Session 关联运行；
- external run；
- `/skill-runs` 聚合读取入口。

决策：

- 不新增通用 `runs` 表；
- 不物理合并现有 Run；
- 通过 Adapter 和 `/skill-runs` 统一读取；
- 保留真实 `source_kind`；
- Run 必须保存或可追溯到 Skill Version、Method、KB、模型、Evidence 和 Audit。

### 3.10 Scheduled Task

`scheduled_tasks` 表示计划执行定义：

```text
Scheduled Task
 └── triggers one or more Runs over time
```

它不是一次人工执行的父 Task，也不与 Run 物理合并。

### 3.11 Artifact

Artifact 是用户可消费的结果概念，现有实现包括：

- review 报告；
- general run 输出文件；
- Chat/Session Artifact；
- external run Artifact；
- Finding、HTML、Markdown、PDF、表格等。

不新增统一 Artifact 主表，先定义 `ArtifactReference` 读取契约。

### 3.12 Audit、Evidence 和 Method Trace

每次可审计执行至少能够追溯：

- `skill_id`；
- `skill_version_id` 或 Skill Version Snapshot；
- `method_version`；
- `method_source_doc_id`；
- `method_compile_hash`；
- KB Snapshot 或有效知识范围；
- Retrieval Trace；
- Evidence Citation；
- 模型和配置版本；
- 结果 Hash 或 Artifact 来源。

非 `insufficient_info` 的医疗 Finding 没有证据时必须 blocked。

## 4. 产品读取模型

以下是 DTO/ViewModel，不是数据库表。

### 4.1 AgentSummary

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

`agent_key` 与 `skill_id` 一对一稳定映射。

### 4.2 AgentDetail

```text
AgentSummary
+ launch_contract
+ accepted_file_types
+ effective_knowledge_options
+ output_object_types
+ resolved_skill_version_summary
+ evidence/audit explanation
```

普通用户不接收 Prompt、Compiled DSL、Agent Policy、Tool Authority 等内部字段。

### 4.3 WorkContext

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

WorkContext 无 ID、无生命周期、无成员、无所有权。

### 4.4 ExecutionSummary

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
artifact_count
evidence_status
error_summary
detail_url
```

### 4.5 ExecutionTimeline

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

不同 Run 通过 Adapter 映射，缺失能力返回 null/unsupported，不伪造事件。

### 4.6 ArtifactReference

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

## 5. Agent 的最终领域决定

### 5.1 不新增 Agent 实体

本架构明确不新增：

```text
agents
agent_versions
agent_skills
agent_members
agent_permissions
```

原因：

- 一个 Agent 只对应一个 Published Skill；
- Agent 不需要独立生命周期；
- 多能力编排由 Workflow Skill 完整表达；
- Skill 和 Skill Version 已经具备身份、版本、发布、权限、运行、知识和审计能力；
- 新 Agent 表只会复制既有领域。

### 5.2 一对一映射

```text
Agent Key ↔ Skill ID
Agent Name/Description ← Skill product-facing metadata
Agent Status ← Skill lifecycle + runtime readiness
Agent Version ← resolved Skill Version at launch
Agent Entry ← Skill Version launch contract / entry shell
Agent Knowledge ← user access ∩ department ∩ Skill binding
Agent Output ← Skill Version output contract
```

### 5.3 生命周期

```text
Skill draft      → Agent 不可见
Skill published  → readiness 通过后 Agent 可用
Skill archived   → Agent 停用
Skill drift/error→ Agent 不可用并展示原因
```

历史 Run 不受当前 Skill 状态影响，继续读取当时快照。

## 6. 核心关系图

```text
Deployment Config
（医院名称、Logo、品牌）
        │ 非业务实体
        ▼
User ───────── Department
 │                 │
 │                 └── Department Knowledge / Resources
 │
 ├── Personal Knowledge / Files
 ├── Chat Sessions
 ├── Scheduled Tasks
 └── Existing Runs

Skill ── 1:N ── Skill Version
 │                   │
 │                   ├── Method / Evidence
 │                   ├── Runtime / Tool / Launch Contract
 │                   └── Output Contract
 │
 └── Knowledge Bindings

[Product Projection]
Agent = one Published Skill + resolved Skill Version + user context
 │
 └── Existing Runtime
      └── Existing Physical Run
           ├── Audit / Evidence
           └── Existing Artifact

[Product Aggregation]
WorkContext = User + Department + Agents + Knowledge + Runs + Artifacts
```

## 7. 一致性规则

1. 权限判断先于 Agent 投影；
2. Agent 与 Skill 保持一对一；
3. Agent 状态和生命周期来自 Skill；
4. 多能力编排只能进入 Workflow Skill；
5. Agent 不扩大知识或工具权限；
6. Run 必须固定 Skill Version 和配置快照；
7. 产品层不得伪造统一物理 Run/Artifact；
8. 外部 API Tenant 不得映射成 Organization；
9. “工作区”“智能体”“任务”可以是产品语言，但数据库对象必须保持真实语义。

## 8. 明确不新增的表

```text
organizations
organization_members
workspaces
workspace_members
memberships
agents
agent_versions
agent_skills
tasks（通用任务）
runs（通用运行主表）
artifacts（通用产物主表）
```

若未来业务前提发生根本变化，必须重新提交架构 RFC；实现人员不得自行新增。