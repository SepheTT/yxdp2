# yxdp2 v2.1 最小领域模型

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

## 1. 设计目标

领域模型只保留当前真实需要的持久化对象，并把以下三类内容严格分开：

1. 已存在的正式业务/技术主数据；
2. 对现有对象的轻量字段扩展；
3. 只用于 API 和页面的读取投影。

## 2. 不存在的领域对象

本阶段明确不存在：

```text
Organization
Workspace Entity
Membership
Agent Entity
Agent Version
Agent Skill Mapping
Generic Task
Generic Run
Generic Artifact
```

医院主体属于部署配置；工作区属于页面；Agent 属于 Skill 产品投影。

## 3. 现有持久化对象

### 3.1 User

复用现有：

- `user_id`；
- `role`：admin/member/viewer；
- `access_profile`；
- `department`；
- `is_department_head`；
- `is_clinical_reviewer`；
- owner 和审计身份。

不新增 Membership 或 Agent-specific Role。

### 3.2 Department

Department 继续解决：

- 用户真实组织归属；
- Department Knowledge；
- Department Head 的现有读取能力；
- Run、Artifact 和 WorkContext 的部门过滤。

Department 不解决 Skill/Agent 分发。

当前 Skill visibility 的真实合法值为：

```text
system
shared
user
```

普通成员不因为与 Skill 同部门而获得可见或运行权限，因此 v2.1 不定义 Department Agent。

### 3.3 Skill

Skill 是唯一正式能力身份。

现有职责：

- 技术和业务能力身份；
- 生命周期；
- owner、visibility 和 distribution；
-分类和执行 Profile；
- Skill Version 容器。

新增轻量字段：

```text
agent_product_profile_json JSONB NULL
```

它不是 Agent 主数据，只是 Skill 的产品展示配置。

### 3.4 Agent Product Profile

Schema：

```json
{
  "schema_version": "agent_product_profile_v1",
  "agent_enabled": true,
  "display_name": "处方点评助手",
  "short_description": "根据院内规则和指南生成带证据的处方点评结果",
  "use_cases": ["住院处方点评", "用药风险复核"],
  "product_category": "medication_review",
  "tags": ["药学", "证据约束"]
}
```

字段责任：

| 字段 | 来源 | 是否必填（enabled=true） |
|---|---|---|
| agent_enabled | Skill Product Profile | 是 |
| display_name | Skill Product Profile | 是 |
| short_description | Skill Product Profile | 是 |
| use_cases | Skill Product Profile | 是，1–5 项 |
| product_category | Skill Product Profile | 是 |
| tags | Skill Product Profile | 否，最多 8 项 |
| input fields | Resolved Skill Version Contract | 不复制 |
| file types | Resolved Launch Contract | 不复制 |
| output types | Resolved Skill Version Contract | 不复制 |
| entry shell | Resolved Skill Version | 不复制 |
| tools/runtime | Resolved Skill Version | 不复制且不向普通用户暴露 |

规则：

- Profile 不完整时不能启用 Exposure；
- 不允许运行时自动生成 Product Profile；
- Profile 可随 Skill 更新，但历史 Run 保存启动时快照；
- Skill 归档/未发布时，Profile 即使 enabled 也不产生 Agent。

### 3.5 Skill Version

Skill Version 是运行版本权威载体。

继续承载：

- Method Source/Version/Compile Hash；
- input/output schema；
- runtime mode/adapter/protocol；
- launch contract/entry shell；
- output object types；
- agent policy/tool authority；
- evidence convergence；
- bundle readiness。

Agent 产品层不得复制或替换这些字段。

### 3.6 Knowledge

继续使用：

```text
system knowledge
department knowledge
personal knowledge
session-selected files
skill KB bindings
```

有效知识范围：

```text
用户有权访问的知识
∩ 当前 Department 允许范围
∩ Skill Version/Binding 允许范围
∩ 本次显式选择范围
```

Agent 只能缩小，不能扩大权限。

### 3.7 Chat Session

继续承载：

- 对话上下文；
- 附件和文件引用；
- run progress；
- session run history；
- artifact projection；
- tool call linkage。

Agent Chat Workspace 是现有 Session 的产品壳。

### 3.8 Physical Run

Run 概念仍由多个现有实现承担：

- review/case run；
- general run；
- chat/session-associated run；
- external run；
- scheduled task triggered run。

不新增通用 `runs` 表。

### 3.9 Scheduled Task

`scheduled_tasks` 继续只表示计划执行定义：

```text
Scheduled Task 1 → N Physical Runs
```

不与普通人工执行合并为一个 Task 实体。

### 3.10 Artifact

Artifact 继续由不同 Runtime 的现有实现保存。

不新增通用 Artifact 主表；统一层只返回 `ArtifactReference`。

## 4. 产品读取模型

### 4.1 AgentSummary

```text
agent_key = skill_id
display_name
short_description
use_cases
product_category
tags
distribution_scope = system | shared | user
entry_shell
input_summary
output_summary
can_launch
readiness_reason_code
resolved_skill_version_id
updated_at
```

注意：

- `distribution_scope` 不包含 department；
- `input_summary/output_summary` 从 resolved contract 生成，不能从 Profile 猜测；
- `resolved_skill_version_id` 通过 `resolve_runtime_policy` 得到。

### 4.2 AgentDetail

```text
AgentSummary
+ launch_contract
+ accepted_file_types
+ effective_knowledge_options
+ output_object_types
+ runtime_resolution_summary
+ evidence_and_audit_statement
```

### 4.3 AgentExposureDiagnostic

仅管理员：

```text
skill_id
skill_name
exposure_status = eligible | excluded
reason_codes[]
profile_validation
visibility_scope
runtime_resolution
contract_validation
data_quality_warnings[]
```

普通用户 API 不返回被排除 Skill 的内部信息。

### 4.4 WorkContext

```text
identity_summary
agents_section
recent_runs_section
recent_artifacts_section
knowledge_section
scheduled_tasks_section
```

每个 section 独立授权、限量和失败隔离。

### 4.5 ExecutionSummary

```text
run_id
source_kind
raw_status
canonical_status
outcome
agent_key
agent_display_name_snapshot
skill_id
skill_version_ref
department_id
owner_ref
created_at
artifact_count
evidence_summary
detail_url
```

### 4.6 TraceableRef

用于版本、Method、Evidence 和 Artifact 的诚实可用性：

```json
{
  "availability": "available | partial | legacy_unavailable | unsupported",
  "value": null,
  "source": "review_runs.trace_json",
  "reason_code": "legacy_version_unavailable"
}
```

不能用当前数据补历史空缺。

### 4.7 ArtifactReference

```text
artifact_key
source_kind
source_run_id
title
artifact_type
media_type
preview_capability
download_capability
created_at
evidence_ref
version_ref
availability
```

## 5. Agent 准入算法

```text
skill_id
  → validate Skill status/drift
  → validate Product Profile enabled and complete
  → apply current visibility rules
  → resolve_runtime_policy(user, skill, purpose=agent_catalog/agent_launch)
  → validate resolved launch/output contracts
  → exclude hidden substrate
  → emit AgentSummary/AgentDetail
```

列表、详情和启动必须走同一 resolver。

## 6. 分发权限矩阵

| Skill visibility | Agent 产品标签 | Viewer | Member | Owner | Admin | Department Member 特权 |
|---|---|---:|---:|---:|---:|---:|
| system | 全院可用 | 可浏览，不可启动 | 可按 Runtime Policy 启动 | 可启动 | 可启动 | 无额外特权 |
| shared | 已共享 | 可浏览，不可启动 | 需满足安装/Runtime Policy | 可启动 | 可启动 | 无额外特权 |
| user | 个人能力 | 不可见 | 仅 owner 可见/运行 | 可启动 | 可管理 | 无额外特权 |

Department Head 的现有同部门 Skill 读取分支不升级为普通成员分发模型，也不改变 Runtime Policy。

## 7. Agent Workspace 请求契约

```json
{
  "launch_source": "agent",
  "agent_key": "<skill_id>",
  "skill_id": "<same skill_id>",
  "skill_ids": [],
  "input_files": [],
  "general_input": {},
  "kb_scope": {},
  "runtime_options": {}
}
```

后端必须验证：

- `agent_key == skill_id`；
- `skill_ids` 为空；
- Agent Exposure 仍有效；
- 启动时重新执行 `resolve_runtime_policy`；
- 实际版本和 Product Profile 快照写入原 Runtime 的 snapshot/trace 容器。

## 8. 状态和 Outcome

Canonical Run Status：

```text
enqueueing
queued
running
cancel_requested
success
partial_failed
blocked
failed
cancelled
```

Outcome 与 Status 分离：

```text
normal
insufficient_info
review_needed
issue
ok
na
unknown
```

`insufficient_info` 不能被映射成 failed；`partial_failed` 不能被吞成 success。

## 9. 数据质量门禁

Epic 001 前必须审计：

- Product Profile 缺失/非法；
- `agent_enabled=true` 但 Skill 非 Published；
- 多 Published Version；
- 非法 visibility；
- stale/missing install pin；
- bundle/runtime not ready；
- Launch Contract 缺失或无法解析；
- Output Object Types 缺失或无法解析；
- hidden substrate 被误曝光；
- 历史 Run 版本/Method/Evidence 缺失率。

输出必须包含实际 `skill_id` 和修复动作，不允许只给总数。

## 10. 真实需求试点

Phase 0 记录 `product_pilot_status=deferred_until_real_business_requirement`。历史 Skill 只用于只读审计和兼容性回归，不自动成为 Agent 产品。

某个普通 Agent 产品入口准备开放时，每个被真实业务选中的试点必须具备：

- 完整 Product Profile；
- 唯一且可解析的正式版本；
- 有效 Launch Contract；
- 有效 Output Contract；
- 一条成功 Run；
- 一条失败/阻断或证据不足样本；
- 可打开 Artifact 或明确 unsupported。

在该开放面的真实试点通过前，不启用或扩大 Agent 目录。试点延期不删除现有 Chat、Case、Workflow 专业能力或 Runtime 契约。
