# yxdp2 v2.1 后端改造计划

## 1. 目标

后端改造只解决三个当前问题：

1. 普通用户需要以 Agent 而不是 Skill 的技术术语发现和启动能力；
2. 不同 Run 和 Artifact 需要统一读取体验，但不能贸然迁移底层表；
3. “工作区”页面需要聚合当前用户、部门、能力、知识和最近工作。

本计划不新增多组织架构，不重写权限，不替换现有 Runtime。

## 2. 必须保留的现有能力

### 身份与权限

继续复用：

- `CurrentUser`；
- admin/member/viewer；
- `access_profile`；
- `department`；
- `is_department_head`；
- owner、visibility、department 和 object access policy；
- Skill owner/admin 访问策略。

### Skill 和 Method

继续复用：

- `skills`；
- `skill_versions`；
-发布、回滚、归档和 readiness；
- Method Source、Method Version、Compile Hash；
- Launch Contract、Entry Shell、Runtime Adapter；
- Agent Policy、Tool Authority、Output Object Types；
- Skill KB Binding。

### 运行链路

继续复用：

- `/skill-runs` 统一创建、列表和详情入口；
- review run；
- general run；
- Chat/Session 运行；
- scheduled task；
- external run；
-现有事件、进度、Workflow Trace、Evidence 和 Audit。

### 产物链路

继续复用现有 review、general、chat/session、external Artifact 存储、预览和下载能力。

## 3. 第一阶段不新增的领域和表

明确禁止新增：

```text
organizations
organization_members
workspaces
workspace_members
memberships
tasks（通用任务）
runs（通用运行主表）
artifacts（通用产物主表）
agent_skills
```

第一阶段也不新增 `agents` 表。

原因：当前问题可以通过产品投影和服务适配解决；新增这些表会造成双重归属、双重生命周期和数据迁移风险。

## 4. 新增服务层，不新增资源边界

### 4.1 AgentProjectionService

建议文件：

```text
backend/app/services/agent_projection_service.py
```

职责：

- 从用户可访问的 Published Skill 中生成 AgentSummary；
- 解析当前可运行 Skill Version；
- 将技术字段转换为业务文案；
- 计算 `can_run` 和阻断原因；
- 生成 `launch_href` 或 launch descriptor；
- 隐藏 Prompt、Policy、Tool Authority、Compiled DSL 等内部字段。

不得负责：

- 创建新权限；
- 修改 Skill 生命周期；
- 选择用户无权访问的知识；
- 直接执行模型调用。

### 4.2 WorkContextService

建议文件：

```text
backend/app/services/work_context_service.py
```

职责：

- 返回当前用户身份和部门；
- 返回推荐 Agent；
- 返回最近 Run 和 Artifact 摘要；
- 返回知识范围统计；
- 返回 scheduled task 摘要；
- 对管理员支持可选部门筛选，但不改变当前用户身份。

WorkContext 是读取 DTO，不保存数据库记录。

### 4.3 ExecutionViewService

建议文件：

```text
backend/app/services/execution_view_service.py
```

职责：

- 在现有 `/skill-runs` 聚合基础上补齐统一 ExecutionSummary；
- 将 review/general/chat/external 运行映射为统一状态；
- 返回底层 `source_kind`；
- 提供真实的时间线能力标志；
- 不伪造底层不存在的事件。

优先增强已有 `skill_run_router_service`、trace view 和 run event service；只有职责无法清晰归入现有服务时才新增文件。

### 4.4 ArtifactReferenceService

建议文件：

```text
backend/app/services/artifact_reference_service.py
```

职责：

- 将不同产物实现映射为 `ArtifactReference`；
- 返回预览/下载能力和 URL；
- 返回来源 Run、证据状态和复现引用；
- 不复制文件，不迁移产物，不成为新主数据源。

## 5. API 计划

### 5.1 Agent 读取 API

新增：

```text
GET /api/v1/agents
GET /api/v1/agents/{agent_key}
```

解决问题：普通用户需要业务化目录和详情，而不是直接读取 Skill 内部对象。

列表支持的过滤条件：

- keyword；
- category/use case；
- status/readiness；
- entry shell；
- scope。

权限：viewer 可读；member/admin 可读。返回结果在投影前必须经过现有 Skill 访问策略过滤。

第一阶段不新增 Agent 写 API。

### 5.2 Agent 启动方式

不新增新的执行引擎。

AgentDetail 返回：

```json
{
  "entry_shell": "chat | case_workspace",
  "launch_href": "/skills/<skill_id>/chat | /skills/<skill_id>/run",
  "underlying_skill_id": "...",
  "resolved_skill_version_id": "...",
  "launch_contract": {}
}
```

前端继续调用现有 Chat/Skill Run API。

原因：第一阶段只需要隐藏技术概念，不需要增加另一层写入路由。若未来证明前端必须与底层 Skill 完全解耦，再新增受控 façade，但必须内部调用现有 create service，并保存同样的版本快照。

### 5.3 Work Context API

新增：

```text
GET /api/v1/work-context
```

可选参数：

- `department_id`：仅管理员可用；
- `recent_limit`；
- `include_scheduled_summary`。

返回当前用户、当前部门、推荐 Agent、最近运行、最近产物和知识摘要。

### 5.4 Run API

保留：

```text
POST /api/v1/skill-runs
GET  /api/v1/skill-runs
GET  /api/v1/skill-runs/{run_id}
GET  /api/v1/skill-runs/{run_id}/events
GET  /api/v1/skill-runs/{run_id}/progress
```

增强现有响应而不是新增通用 Runs API。

建议补齐：

- `source_kind`；
- `agent_key` 和 Agent 名称快照；
- `skill_version_id`；
- `method_version`；
- `evidence_status`；
- `artifact_references`；
- `timeline_capabilities`。

兼容要求：已有字段不删除；新增字段均可选；旧前端仍可读取。

### 5.5 Scheduled Task API

继续使用：

```text
/api/v1/scheduled-tasks
```

不映射为普通 Run 的父 Task。任务中心前端通过独立 Tab 展示运行记录和计划执行。

### 5.6 Knowledge API

继续复用现有 KB、Library、Submission 和 Skill Binding API。

Agent API 只返回用户可选择的知识范围摘要，不新增 Agent Knowledge 主表。

## 6. Agent 解析规则

一次 Agent 详情读取必须：

1. 根据当前用户过滤可访问 Skill；
2. 排除 hidden substrate，例如 Default Agent 内部 Skill；
3. 检查 Skill 是否 published、archived 或 drift；
4. 解析正式可运行的 Published Skill Version；
5. 检查 Runtime Status、Launch Contract、入口壳和所需文件；
6. 检查 KB/Method/Runtime 必需依赖是否 ready；
7. 生成产品文案和 launch descriptor。

`can_run=false` 时必须返回明确原因，例如：

- 草稿或未发布；
- 已归档；
- Skill drift；
- Runtime 配置失败；
- 必需知识或方法未就绪；
- 当前角色无执行权限；
- 服务维护中。

不得把所有失败统一成“不可用”。

## 7. 执行快照和可复现性

Agent 产品层不能只保存当前展示名称。

Run 创建时必须确保现有链路记录或快照包含：

```text
agent_key
agent_display_name_snapshot
skill_id
skill_version_id
skill_version_snapshot
method_version
method_source_doc_id
method_compile_hash
launch_contract_snapshot
knowledge/kb snapshot
model/config version
retrieval trace
evidence citations
```

若某类 Run 当前缺少其中字段，优先补齐该 Run 的审计 DTO 或快照，不以新增通用 Run 表替代。

## 8. 统一状态语义

统一展示状态：

```text
queued
running
success
failed
cancel_requested
cancelled
blocked
insufficient_info
review_needed
```

映射规则必须集中维护，不能由各前端页面分别猜测。

关键区别：

- `failed`：系统执行失败；
- `blocked`：规则或证据门禁阻断；
- `insufficient_info`：执行成功但信息/证据不足；
- `review_needed`：完成但需人工复核。

## 9. ArtifactReference 契约

统一返回示例：

```json
{
  "artifact_key": "review:<run_id>:doctor_markdown",
  "source_kind": "review_run",
  "source_run_id": "...",
  "title": "完整点评报告",
  "artifact_type": "report",
  "media_type": "text/markdown",
  "preview_capability": "inline | download_only | none",
  "download_capability": true,
  "evidence_status": "linked | partial | insufficient | not_applicable",
  "reproducibility_refs": {
    "skill_version_id": "...",
    "method_version": "...",
    "method_compile_hash": "..."
  }
}
```

统一契约不代表统一存储。

## 10. 权限和数据隔离

### 普通成员

- 只能读取有权访问的 Agent；
- 只能选择 system、本人 personal 和所属 Department 范围内允许的知识；
- 只能读取自己或现有策略允许的 Run/Artifact。

### Department Head

- 继续按现有部门负责人逻辑读取部门运行和知识；
- 不新增 Department Membership。

### Admin

- 可跨部门查看和管理；
- `department_id` 筛选必须显式传入，并记录管理操作上下文；
- 不通过“切换 Workspace”冒充另一用户。

### External Tenant

- 继续按外部 API Tenant 隔离；
- 不进入内部 WorkContext；
- 不与医院主体、Department 或 Agent 分发混合。

## 11. 分阶段代码范围

### B0：契约和现状测试

用户价值：无直接 UI 变化，但阻止误改核心链路。

代码范围：

- DTO/schema；
- 现状快照测试；
- Run/Artifact 来源清单测试。

非目标：不新增 API，不改 DB。

验收：现有 Skill Run、Chat、KB、Scheduled Task 测试保持通过。

### B1：Agent Projection

用户价值：前端可显示业务 Agent 目录和详情。

代码范围：

- `agent_projection_service`；
- `/agents` 读取 API；
- readiness 和字段隐藏测试。

非目标：不新增 Agent 表，不新增写 API。

验收：同一已发布 Skill 可通过 Agent API 启动现有入口；内部字段不泄漏。

### B2：WorkContext

用户价值：工作区页面可显示当前部门和最近工作。

代码范围：

- `work_context_service`；
- `/work-context`；
- 部门负责人/admin 访问测试。

非目标：不新增 Workspace 表。

验收：普通成员、部门负责人、管理员返回范围符合现有权限。

### B3：Execution/Artifact 统一读取

用户价值：任务列表、时间线、产物面板跨运行类型表现一致。

代码范围：

- 增强 `/skill-runs` DTO；
- execution adapters；
- artifact reference adapters。

非目标：不迁移 Run/Artifact 数据。

验收：review/general/chat 至少各一条运行可用统一 DTO 展示，且仍能回到原详情和下载接口。

### B4：审计缺口补齐

用户价值：历史结果可追溯到当时版本和证据。

代码范围：只补齐经测试确认缺失的快照/审计字段。

非目标：不重构整个数据库。

验收：目标 Agent 闭环的历史 Run 可以还原 Skill Version、Method 和 Evidence。

## 12. 回滚策略

- Agent 和 WorkContext API 使用功能开关；
- 关闭开关后旧 `/my-skills`、`/skill-runs`、`/chat` 和管理页面继续工作；
- 新 DTO 字段只增不删；
- 不迁移主表，因此无需数据回滚；
- Artifact Adapter 失败时回退到原详情和下载入口；
- Knowledge 检索继续以 PostgreSQL + Qdrant 主链为 Source of Truth。

## 13. 后端验收总条件

- 没有新增 Organization、Workspace、Membership、通用 Task/Run/Artifact 表；
- Agent API 不泄漏内部 Skill 配置；
- Agent 启动仍走现有 Runtime；
- Department、owner、role 和 object policy 未被绕过；
- 历史 Run 可追溯具体 Skill Version 和 Method；
- Evidence Gate 行为与改造前一致；
- 关闭新功能开关后，旧产品路径完整可用。