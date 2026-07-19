# yxdp2 v2.1 后端改造计划

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

## 1. 后端目标

本轮后端只解决五件事：

1. 给 Skill 增加可靠的 Agent Product Profile；
2. 使用现有权限和 `resolve_runtime_policy` 生成真实可运行 Agent；
3. 为 Agent Workspace 增加单 Skill 启动约束；
4. 为不同 Runtime 建立诚实的 Execution/Artifact 读取适配；
5. 为 WorkContext 建立独立授权、限量、PHI 安全和失败隔离。

不做：

- Organization/Workspace/Membership；
- Agent 主表；
- Department Agent；
- Agent 独立生命周期；
- 通用 Run/Artifact 表；
- Runtime 重写。

## 2. 数据模型最小变更

### 2.1 新增字段

在 `skills` 增加：

```text
agent_product_profile_json JSONB NULL
```

迁移要求：

- 默认 NULL；
- 不自动回填；
- 不根据现有 Skill 名称或 Listing 自动生成；
- 现有 Skill 行为不受影响；
- 回滚时可忽略该字段，不能因为回滚删除用户已填写内容。

### 2.2 Product Profile 校验

建议新增：

```text
backend/app/services/agent_product_profile_service.py
backend/app/schemas/agent_product_profile.py
```

职责：

- JSON Schema/version 校验；
- 字段长度和枚举校验；
- `agent_enabled=true` 完整性校验；
- 规范化但不生成内容；
- 输出稳定 validation codes。

校验建议：

```text
display_name: 2–80 chars
short_description: 10–240 chars
use_cases: 1–5 items, each 2–80 chars
product_category: required stable code
tags: 0–8 items, each 1–30 chars
```

### 2.3 写入权限

复用现有 Skill 编辑和发布权限：

- Skill 编辑者可维护 Profile 内容；
- 现有发布权限允许的发布者可设置 `agent_enabled`；
- 不新增 Agent admin、Agent reviewer 或 Agent membership；
- Product Profile 写入记录 existing audit actor/time。

## 3. Phase 0：数据审计与门禁

Epic 001 前新增只读审计脚本或 Admin Diagnostics，输出逐 Skill 明细：

```text
skill_id
skill_name
status
visibility_scope
profile_status
published_version_count
resolved_version_id
runtime_policy_reason
install_or_pin_status
bundle_status
runtime_status
launch_contract_status
output_contract_status
hidden_substrate
agent_eligibility
reason_codes[]
```

必须检查：

- 多 Published Version；
- 非法 visibility，例如 legacy `org`；
- stale/missing pin；
- Product Profile 缺失/非法；
- Profile enabled 但 Skill 非 Published；
- Launch Contract 无法解析；
- Output Object Types 无法解析；
- runtime/bundle not ready；
- Default Agent hidden substrate；
- listing 与 Product Profile 不一致只作为 warning，不自动同步。

建议产出：

```text
tasks/v2-agent-exposure-audit.json
tasks/v2-agent-exposure-audit.md
```

## 4. AgentProjectionService

建议新增：

```text
backend/app/services/agent_projection_service.py
backend/app/schemas/agents.py
backend/app/api/v1/agents.py
```

### 4.1 查询算法

```text
candidate Skills
  → exclude hidden substrate
  → apply visibility policy
  → validate Product Profile
  → resolve_runtime_policy
  → resolve launch/output contracts from returned version
  → emit AgentSummary/AgentDetail
```

### 4.2 唯一版本解析

禁止在 Agent 服务中实现 latest-version SQL。

必须调用：

```text
backend/app/services/skill_runtime_policy.py::resolve_runtime_policy
```

列表、详情、启动和诊断共用该路径。

若批量列表存在性能问题，可以增加 batch prefetch，但每条 Skill 的最终语义必须与 `resolve_runtime_policy` 完全一致，并有 parity test。

### 4.3 Agent API

```text
GET /api/v1/agents
GET /api/v1/agents/{skill_id}
```

`agent_key` 明确等于 `skill_id`。

列表默认只返回已经可以启动的 Agent：

- Member/Admin：resolver `can_run=true`；
- Viewer：可见且产品准入通过，但 `can_launch=false`；
- `install_required` 不进入 `/agents`，由 AI 应用中心承接。

### 4.4 Admin Exposure Diagnostics

```text
GET /api/v1/admin/agent-exposure-diagnostics
GET /api/v1/admin/agent-exposure-diagnostics/{skill_id}
```

仅 Admin 可用，返回完整排除原因。

### 4.5 稳定错误协议

Agent API 的产品状态使用 stable reason code，不能依赖自由文本。

后端可附：

```json
{
  "reason_code": "runtime_not_ready",
  "debug_detail": "... admin only ..."
}
```

普通用户响应不含内部路径、Prompt、Tool Policy 或 SQL 信息。

## 5. Agent 启动契约

### 5.1 请求

现有 Skill Run/Chat 请求增加受控字段：

```text
launch_source = agent | skill | chat | scheduled | external
agent_key = optional skill_id
```

Agent 模式要求：

```text
launch_source=agent
agent_key=skill_id
skill_ids=[]
```

### 5.2 后端强校验

在统一 Skill Run Router 或进入具体 Runtime 前校验：

- `agent_key == skill_id`；
- Product Profile enabled/valid；
- 当前用户仍有 visibility；
- `resolve_runtime_policy` 再次通过；
- 非空 companion `skill_ids` 返回 `agent_multi_skill_not_allowed`；
- 实际启动版本使用 resolver 结果，而非前端提交版本。

### 5.3 Run Snapshot

每种 Runtime 在现有 snapshot/trace 容器保存：

```text
launch_source
agent_key
agent_profile_snapshot
resolved_skill_version_id
runtime_policy_relationship
runtime_policy_resolution_source
```

不得新增一个通用 Agent Run 表。

具体容器由 Runtime Matrix 指定。

## 6. Runtime Matrix

Phase 0 必须提交并审核完整 Runtime Matrix。以下为最低结构：

| source_kind | physical object | permission | canonical status | version source | method/evidence source | artifact source | legacy behavior | detail URL |
|---|---|---|---|---|---|---|---|---|
| review/case | `review_runs` / `skill_runs_view` | `check_review_read_access` 等现有 review policy | 保留 `partial_failed` 等真实状态 | 不能依赖 view 的 NULL；从 run-specific bundle/snapshot/trace 核实 | review audit/trace/findings/evidence | review report/export/findings | 缺失返回 legacy_unavailable | `/skill-runs/{run_id}` |
| general | `general_runs` | object access policy / existing service | raw → canonical | `skill_version_id` + snapshot | trace/audit/retrieval | general output files/session projections | 缺失返回 partial/legacy_unavailable | `/skill-runs/{run_id}` |
| chat/session | session + associated general/tool runs | session ownership + run access | run event status | associated run resolver snapshot | run progress/trace/document answer | session artifacts/run artifacts | unsupported fields显式标记 | `/chat/{session_id}` 或 run detail |
| external | external run tables/services | external tenant/API policy | raw → canonical | external snapshot/bridge mapping | external audit/evidence | external artifacts | 绝不映射为医院 tenant | external admin/detail route |
| scheduled | `scheduled_tasks` definition + triggered run | owner/admin scheduled policy | task status 与 run status 分离 | 由触发 run 决定 | 由触发 run 决定 | 由触发 run 决定 | scheduled task 不是 run | `/scheduled-tasks/{task_id}` |

注意：此表是结构模板，Phase 0 必须补齐真实字段路径、服务函数和状态集合，不能只保留概念描述。

### 6.1 TraceableRef

版本、Method、Evidence、Artifact 返回：

```json
{
  "availability": "available | partial | legacy_unavailable | unsupported",
  "value": null,
  "source": "review_runs.trace_json",
  "reason_code": "legacy_version_unavailable"
}
```

禁止用当前 Skill/Version 回填历史。

### 6.2 Canonical Status

必须包含：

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

Outcome 单独返回，不把 `insufficient_info` 映射成系统失败。

## 7. ExecutionViewService

优先增强现有：

```text
skill_run_router_service
trace_view_service
review/general run event services
```

只有职责无法放入现有服务时才新增：

```text
backend/app/services/execution_view_service.py
```

返回：

```text
ExecutionSummary
ExecutionDetailEnvelope
ExecutionTimeline
```

每条必须包含：

- `source_kind`；
- raw status；
- canonical status；
- outcome；
- detail URL；
- version/method/evidence/artifact availability；
- 原始权限检查结果。

## 8. ArtifactReferenceService

建议新增轻量 Adapter：

```text
backend/app/services/artifact_reference_service.py
```

职责：

- 读取现有产物；
- 返回 preview/download capability；
- 保留 source run；
- 返回 version/evidence availability；
- 不复制文件；
- 不成为主数据源。

## 9. WorkContextService

建议新增：

```text
backend/app/services/work_context_service.py
backend/app/api/v1/work_context.py
```

### 9.1 Section 隔离

```text
agents: limit 6
recent_runs: limit 10
recent_artifacts: limit 5
scheduled_tasks: limit 5
knowledge: counts/status only
```

每个 section：

- 调用原服务；
- 应用原权限；
- 批量查询；
- 独立超时/异常处理；
- 返回 `status/has_more/next_url/error_code`。

### 9.2 PHI 边界

摘要禁止返回：

- 患者姓名；
- 住院号、身份证号；
- 原始文件名；
- 原文片段；
- 诊断明细；
- 未脱敏 case_name。

标题优先使用已脱敏 display title，否则使用：

```text
Agent Display Name + 时间
```

### 9.3 Admin Department Filter

- 只允许 Admin；
- 必须传给所有下游 section；
- 不能改变当前身份；
- 每次使用记录 audit actor、department、时间；
- 任一 section 不支持部门过滤时返回 unsupported，不能忽略过滤条件。

## 10. Feature Flags

服务器权威、默认关闭：

```text
feature_agent_catalog_v1
feature_agent_workspace_v1
feature_execution_view_v1
feature_work_context_v1
```

### 后端行为

- flag 关闭：对应 API 返回 404 + `feature_disabled`；
- flag 开启但用户不在 allowlist：返回 404，避免暴露未灰度能力；
- features endpoint 是前端唯一权威来源；
- 不允许前端本地默认开启。

### Rollout

```text
off
→ test environment
→ production user allowlist
→ selected pilot users
→ all users
```

### 监控

至少记录：

```text
agent_catalog_request_count/error_count/latency
agent_exposure_excluded_by_reason
agent_launch_attempt/success/failure_by_reason
version_resolution_mismatch
agent_multi_skill_rejection_count
work_context_section_error/latency
permission_denial_count
```

### 回滚

- 确认越权：立即关闭；
- 版本错误匹配：立即关闭 Workspace；
- 5xx >1%/15m；
- 有效样本≥20 时启动成功率<95%/30m；
- `/agents` p95>800ms；
- `/work-context` p95>1500ms。

## 11. 真实需求试点数据

Phase 0 只记录产品决策：

```text
product_pilot_status=deferred_until_real_business_requirement
```

历史 Skill ID 只作为审计/兼容性证据，不要求补 Profile 或制造运行。某个普通 Agent 入口准备开放时，每个由真实业务选中的 Skill 必须：

- Product Profile 完整；
- resolver 唯一且稳定；
- contracts 完整；
- 有成功 Run；
- 有失败/blocked/partial_failed/insufficient_info 样本之一；
- Artifact/Evidence 路径已验证。

Chat、Case、Workflow 仍覆盖 Runtime Matrix 和现有专业入口回归；真实业务 Agent 出现后，在其产品入口开放前补齐相同数据，不阻塞 Epic 001。

## 12. 测试要求

### Product Profile

- enabled profile 完整校验；
- 缺字段阻断 exposure；
- 不自动生成文案；
- skill archive 自动下线。

### Authorization

- system/shared/user 矩阵；
- 普通成员不获得同 Department Skill 特权；
- Department Head 的现有读取不扩大为普通成员分发；
- install_required 不进入 `/agents`。

### Resolver

- user pin；
- system pin；
- multiple published；
- stale pin；
- bundle/runtime not ready；
- list/detail/launch parity。

### Agent Workspace

- `launch_source=agent` + non-empty `skill_ids` 被拒绝；
- Workflow Skill 作为单 Skill 正常启动；
- 前端版本不可覆盖后端 resolver。

### Runtime Matrix

- review/general/chat 至少各一条 fixture；
- `partial_failed` 保留；
- legacy unavailable 返回 null + reason；
- detail URL 指向真实页面。

### WorkContext

- section 权限独立；
- PHI 不泄漏；
- section failure isolation；
- limit/has_more；
- Admin department filter 全链路生效并审计。
