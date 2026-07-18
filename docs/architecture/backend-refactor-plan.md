# yxdp2 v2.1 后端改造计划

## 1. 目标

后端改造只解决三个产品问题：

1. 普通用户需要以 Agent 而不是 Skill 技术术语发现和启动能力；
2. 不同 Run 和 Artifact 需要统一读取体验，但不能迁移底层表；
3. “工作区”页面需要聚合当前用户、部门、知识、能力和最近工作。

已冻结的架构结论：

- Agent 与 Published Skill 一对一；
- Agent 生命周期完全复用 Skill；
- 多能力编排由 Workflow Skill 承担；
- 不新增 Agent、Workspace、Organization、Membership、通用 Task/Run/Artifact 表；
- 不替换现有 Runtime、Method、Evidence 和 Audit。

## 2. 必须复用的现有能力

### 2.1 身份与权限

继续复用：

- `CurrentUser`；
- admin/member/viewer；
- `access_profile`；
- `department`；
- `is_department_head`；
- owner、visibility、department；
- object access policy；
- Skill owner/admin policy。

不得引入 Membership 或 Agent-specific RBAC。

### 2.2 Skill、Skill Version 和 Workflow

继续复用：

- `skills`；
- `skill_versions`；
- Skill 发布、回滚、归档和 readiness；
- Method Source、Version、Compile Hash；
- Launch Contract、Entry Shell；
- Runtime Adapter、Execution Protocol；
- Agent Policy、Tool Authority；
- Output Object Types；
- Evidence Configuration；
- Skill KB Binding；
- Workflow Skill 的确定性多能力编排。

### 2.3 运行链路

继续复用：

- `/skill-runs` 创建、列表、详情、事件和进度；
- review run；
- general run；
- Chat/Session run；
- scheduled task；
- external run；
- 现有 Workflow Trace、Evidence 和 Audit。

### 2.4 产物链路

继续复用 review、general、chat/session、external Artifact 的存储、预览和下载。

## 3. 明确禁止新增的表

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

原因：现有业务已确认不需要一个 Skill 对多个 Agent、Agent 独立生命周期或 Agent 层多 Skill 编排。新增 Agent 表只会复制 Skill 的身份、版本、发布、权限和运行配置。

## 4. AgentProjectionService

建议文件：

```text
backend/app/services/agent_projection_service.py
```

职责：

- 从当前用户可访问的 Published Skill 生成 AgentSummary；
- 维持 `agent_key ↔ skill_id` 一对一映射；
- 解析当前正式 Published Skill Version；
- 将技术字段转换为业务文案；
- 计算 `can_run`、maintenance 和阻断原因；
- 生成 launch descriptor；
- 隐藏 Prompt、Policy、Tool Authority、Compiled DSL 等内部字段。

不得负责：

- 写入 Agent 主数据；
- 创建 Agent 生命周期；
- 修改 Skill 生命周期；
- 动态组合多个 Skill；
- 扩大用户知识或工具权限；
- 直接绕过现有 create service 执行模型。

### 4.1 一对一解析规则

```text
agent_key = stable product key mapped to skill_id
agent status = skill lifecycle + resolved version readiness
agent entry = skill version entry shell / launch contract
agent output = skill version output contract
agent knowledge = user access ∩ department ∩ skill bindings
```

## 5. WorkContextService

建议文件：

```text
backend/app/services/work_context_service.py
```

职责：

- 返回当前用户和部门；
- 返回推荐 Agent；
- 返回最近 Run 和 Artifact 摘要；
- 返回知识范围统计；
- 返回 Scheduled Task 摘要；
- 对 Admin 支持部门筛选，但不改变登录身份。

WorkContext 是动态读取 DTO：

- 不保存记录；
- 不生成 `workspace_id`；
- 不拥有资源；
- 不参与权限判断。

## 6. ExecutionViewService

优先增强现有 `skill_run_router_service`、trace view 和 run event service；只有职责无法清晰归入时才新增：

```text
backend/app/services/execution_view_service.py
```

职责：

- 将 review/general/chat/external Run 映射为 ExecutionSummary；
- 保留真实 `source_kind`；
- 统一状态和 outcome 语义；
- 提供时间线能力标志；
- 返回 Agent Key、Skill ID、Skill Version、Method 和 Evidence 摘要；
- 不伪造底层不存在的事件。

## 7. ArtifactReferenceService

建议文件：

```text
backend/app/services/artifact_reference_service.py
```

职责：

- 将现有不同 Artifact 映射为统一引用；
- 返回预览/下载能力和 URL；
- 返回来源 Run、Evidence 状态和可复现引用；
- 不复制文件；
- 不迁移产物；
- 不成为新主数据源。

## 8. API 计划

### 8.1 Agent 读取 API

新增：

```text
GET /api/v1/agents
GET /api/v1/agents/{agent_key}
```

解决问题：业务用户需要 Agent 目录和详情，而不是 Skill 内部对象。

列表过滤：

- keyword；
- category/use case；
- readiness/status；
- entry shell；
- scope。

权限：viewer/member/admin 可读，但投影前必须先经过现有 Skill 访问策略。

不新增 Agent 写 API。

### 8.2 Agent 启动

AgentDetail 返回：

```json
{
  "agent_key": "...",
  "underlying_skill_id": "...",
  "resolved_skill_version_id": "...",
  "entry_shell": "chat | case_workspace",
  "launch_href": "/skills/<skill_id>/chat | /skills/<skill_id>/run",
  "launch_contract": {}
}
```

前端继续调用现有 Chat 或 `/skill-runs` API。

不新增 Agent Run endpoint，不新增 façade 写链路。

### 8.3 Work Context API

新增：

```text
GET /api/v1/work-context
```

可选参数：

- `department_id`：仅 Admin；
- `recent_limit`；
- `include_scheduled_summary`。

### 8.4 Run API

保留并增强：

```text
POST /api/v1/skill-runs
GET  /api/v1/skill-runs
GET  /api/v1/skill-runs/{run_id}
GET  /api/v1/skill-runs/{run_id}/events
GET  /api/v1/skill-runs/{run_id}/progress
```

建议补齐可选字段：

- `source_kind`；
- `agent_key`、Agent 名称快照；
- `skill_id`、`skill_version_id`；
- `method_version`；
- `evidence_status`；
- `artifact_references`；
- `timeline_capabilities`。

已有字段不得删除。

### 8.5 Scheduled Task API

继续使用：

```text
/api/v1/scheduled-tasks
```

任务中心通过独立 Tab 展示运行记录和计划执行，不建立通用 Task 父对象。

### 8.6 Knowledge API

继续复用 KB、Library、Submission、Skill Binding API。

Agent API 只返回用户可选择的知识范围摘要，不新增 Agent Knowledge 表。

## 9. Agent 解析与启动规则

一次 Agent 读取或启动必须：

1. 根据 CurrentUser 过滤可访问 Skill；
2. 排除 draft、archived、隐藏 substrate 和无权限 Skill；
3. 解析一个 Published Skill Version；
4. 计算 lifecycle/readiness；
5. 解析 Entry Shell 和 Launch Contract；
6. 解析用户有权访问的知识范围；
7. 对普通用户移除内部配置；
8. 启动时固定 Skill Version、Method、KB、模型和 Runtime 快照；
9. 调用现有 Chat 或 Skill Run create service。

不允许：

- Agent 临时选择其他 Skill；
- Agent 将普通 Skill 组合成动态工作流；
- Agent 状态与 Skill 状态分叉；
- Agent 修改 Tool Authority；
- Agent 覆盖 Evidence Gate。

## 10. Workflow Skill 规则

需要多个能力时：

- 使用 `skill_kind=workflow` 或现有 Workflow 运行模式；
- 编排固定在 Skill Version 中；
- 子能力、输入、条件、输出和工具权限必须版本化；
- Run 记录 Workflow Skill Version 快照；
- Agent 仍只映射该 Workflow Skill 本身。

不建立 `agent_skills`。

## 11. Run 与 Artifact 统一策略

### Run

先统一契约和读取：

```text
ExecutionSummary
ExecutionTimeline
ExecutionDetailLink
```

不统一物理存储。

### Artifact

先统一：

```text
ArtifactReference
Preview Capability
Download Capability
Evidence Status
Reproducibility References
```

不复制或迁移原文件。

## 12. Method、Evidence 和 Audit 硬约束

每次运行必须保存或可追溯：

- Skill Version Snapshot；
- Method Version、Source Document、Compile Hash；
- KB Snapshot/Scope；
- Retrieval Trace；
- Evidence Citation；
- Model/Config Version；
- Result/Artifact Source。

非 `insufficient_info` 的医疗 Finding 无证据必须 blocked。

Agent Projection 不得删除、覆盖或简化这些审计信息。

## 13. 兼容与回滚

- 新 API 和字段受 feature flag 控制；
- 旧 `/my-skills`、`/skills/{id}/chat`、`/skills/{id}/run`、`/skill-runs` 保持可用；
- 新字段只追加，不删除旧字段；
- WorkContext 和 Agent Projection 均为读取层，无数据迁移；
- 关闭 feature flag 即可回退旧体验；
- 不修改历史 Run。

## 14. 验收条件

- Agent 与 Skill 保持一对一；
- 不存在 Agent 写 API 或 Agent 表迁移；
- Published Skill 能正确投影为 Agent；
- Workflow Skill 能作为一个 Agent 被使用；
- 普通用户看不到内部配置；
- 权限、Department 和 Knowledge 范围不扩大；
- Chat/Case 两类入口继续走现有执行链；
- Run 和 Artifact 统一展示不改变原始存储；
- Method、Evidence、Audit 回归测试通过。

## 15. 非目标

- Organization、Workspace、Membership；
- Agent 主数据、Agent Version、Agent Lifecycle；
- Agent 层多 Skill 编排；
- 新的身份权限体系；
- 通用 Task/Run/Artifact 表；
- 主知识库迁移；
- 多 Agent 自治；
- 公网 Marketplace。

如实现人员发现现有业务前提发生变化，必须停止编码并提交架构 RFC。