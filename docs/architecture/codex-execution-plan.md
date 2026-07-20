# yxdp2 v2.1 Codex 执行计划

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

**当前实施状态（2026-07-20）：** Epic 000A–000E、001–004 已完成，Catalog/Detail 已合并至 `main@4930a4dd7d5109358d7d24d6770447a207f7be0a`。Epic 005–008 不再作为必须连续执行的剩余链路：Chat/Case Workspace 需要对应真实业务需求，Execution/Artifact 与 WorkContext 需要明确的现有页面痛点。PPI 产品启用是独立业务验收，不得通过继续扩建 UI Epic 绕过。

## 1. 执行原则

每个 Codex 任务必须：

1. 先读 `docs/00_READ_FIRST_FOR_CODER_CLAUDE.md`；
2. 再读 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`；
3. 再读 `docs/architecture/architecture-decisions.md`；
4. 读取任务直接相关代码和测试；
5. 先输出事实、范围、非目标、风险、测试和回滚；
6. 一个任务只完成一个可验收闭环；
7. 提交变更清单、验证结果、未决风险和回滚方式。

禁止一次性执行“v2 全量重构”。

## 2. 硬约束

Codex 不得：

- 新增 Organization、Workspace、Membership；
- 新增 Agent/Agent Version/Agent Skill 表；
- 新增 Department Agent；
- 把 `department_id` 当作现成 Skill 分发授权；
- 自行查询 latest Published Version 替代 `resolve_runtime_policy`；
- 在 Agent 模式提交伴随 Skill；
- 新增通用 Task/Run/Artifact 表；
- 用当前 Skill/Version/Method 回填历史缺失；
- 自动生成 Product Profile；
- 向普通用户暴露 Prompt、Policy、Tool Authority；
- 绕过 Method/Evidence/Audit；
- 在 Phase 0 门禁未通过前开始 Epic 001。

发现需要突破时停止编码并提交新 RFC。

## 3. Epic 000A：Product Profile Contract

### 目标

定义唯一业务元数据来源和最小 DB 变更。

### 分析

- `skills` 当前字段；
- Skill 编辑/发布权限；
- Skill 创建、更新、发布和归档链；
- Marketplace Listing 仅作为参考，不作为权威数据源。

### 产出

```text
tasks/v2-agent-product-profile-contract.md
```

必须包含：

- JSON Schema；
- 字段长度和枚举；
- `agent_enabled=true` Gate；
- 编辑者/发布者权限；
- Run Snapshot 契约；
- migration/rollback。

### 验收

- Product Profile 只在 `skills.agent_product_profile_json`；
- 不复制 input/output/runtime；
- 不自动生成文案；
- 不新增 Agent 生命周期。

### 非目标

不写生产 migration 和 UI。

## 4. Epic 000B：Agent Exposure 数据审计

### 目标

用真实数据确定哪些 Skill 能成为首批 Agent，并发现数据漂移。

### 分析范围

- active Published Skill；
- visibility_scope；
- Published Versions；
- skill installs/system pins；
- bundle/runtime readiness；
- Launch Contract；
- Output Object Types；
- hidden platform substrate；
- Marketplace Listing 覆盖率。

### 产出

```text
tasks/v2-agent-exposure-audit.json
tasks/v2-agent-exposure-audit.md
```

逐 Skill 输出 stable reason codes 和修复建议。

### 必查异常

```text
profile_missing
profile_invalid
multiple_published_versions
invalid_visibility_scope
stale_version_pin
no_published_version
bundle_not_ready
runtime_not_ready
launch_contract_unavailable
output_contract_unavailable
hidden_platform_substrate
```

### 验收

- 总数与逐项明细一致；
- 不修改数据库；
- 记录可代表 Chat、Case、Workflow 数据形态的历史样本，但不得将其升级为产品试点；
- 记录 `product_pilot_status=deferred_until_real_business_requirement`，不得创造测试产品凑数。

## 5. Epic 000C：Runtime Matrix

### 目标

冻结各 Runtime 的真实字段来源和诚实降级语义。

### 读取范围

- `backend/app/core/database_pg.py`；
- `skill_run_router_service.py`；
- review/general/chat/external services；
- permission policies；
- events/progress/trace/artifact services；
- 前端 run detail 和 status map。

### 产出

```text
tasks/v2-runtime-matrix.md
```

每种 source_kind 必须包含：

```text
physical_table_or_view
create_service
read_service
permission_function
raw_statuses
canonical_mapping
outcome_mapping
skill/version source
method/evidence source
artifact source
agent snapshot target
legacy missing semantics
detail URL
fixture/test path
```

### 硬要求

- 包含 `partial_failed`；
- case `skill_runs_view.skill_version_id=NULL` 不得被忽略；
- 历史空缺返回 null + availability + reason；
- 不用当前版本补历史。

### 验收

review/general/chat/external/scheduled 全部有明确行；未知项明确标记并阻断下一 Epic。

## 6. Epic 000D：权限与 Agent Single-Skill Contract

### 目标

冻结真实 visibility 和 Agent Workspace 安全边界。

### 读取范围

- `visibility_policy.py`；
- `skill_runtime_policy.py`；
- Skill list/detail/search；
- install/pin；
- `UnifiedSkillRunPage.tsx`；
- Skill Run schema/router。

### 决策

- Agent scope 只有 system/shared/user；
- 无 Department Agent；
- `agent_key=skill_id`；
- Agent launch 强制 `skill_ids=[]`；
- 后端拒绝非空 companion skills。

### 产出

```text
tasks/v2-agent-permission-matrix.md
tasks/v2-agent-launch-contract.md
```

### 验收

- 普通成员无同 Department 特权；
- Department Head 旧读取逻辑不被误扩张；
- system/shared/user 矩阵完整；
- 伪造 companion request 的预期错误码明确。

## 7. Epic 000E：Feature Flag、WorkContext 和 Pilot Runbook

### 目标

把回滚、安全和容量从口号变成机制。

### 产出

```text
tasks/v2-agent-rollout-runbook.md
tasks/v2-work-context-contract.md
tasks/v2-agent-pilot-skills.md
```

### Flags

```text
feature_agent_catalog_v1
feature_agent_workspace_v1
feature_execution_view_v1
feature_work_context_v1
```

默认关闭、服务器权威、前端 fail-closed。

### WorkContext

必须定义：

- section 原服务和权限；
- limit/has_more；
- section failure isolation；
- PHI 禁止字段；
- Admin Department Filter audit；
- p95 目标。

### Pilot

记录决策：

```text
product_pilot_status=deferred_until_real_business_requirement
```

历史 Skill ID 可以作为审计证据记录，但不是 Product Profile、运行样本或曝光门禁。未来某个普通 Agent 入口开放前，再按实际业务需求补对应 Runtime 的真实试点证据。

### Phase 0 总门禁

只有 000A–000E 全部通过 Review，才允许 Epic 001。

## 8. Epic 001：Product Profile DB 与管理端

### 用户价值

管理员能可靠配置 Agent 产品展示和准入。

### 建议代码范围

```text
backend/app/core/database_pg.py
backend/alembic/...agent_product_profile...
backend/app/services/agent_product_profile_service.py
backend/app/schemas/agent_product_profile.py
现有 skills API/update/publish gate
frontend existing Skill/Method management screens
backend/frontend tests
```

### 验收

- migration 向后兼容；
- enabled profile Gate；
- 现有 Skill Profile 保持 `NULL`/disabled，migration 不回填；
- validator 使用 fixture 覆盖完整 enabled Profile；
- archive/unpublish 自动取消 exposure；
- 现有 Skill 运行不受影响。

### 非目标

不实现普通用户 Agent 页面。

## 9. Epic 002：Exposure Diagnostics

### 用户价值

管理员能看到每个 Skill 是否可曝光及真实原因。

### 代码范围

```text
backend/app/services/agent_projection_service.py
backend/app/api/v1/admin_agent_exposure.py
backend/app/schemas/agents.py
frontend admin diagnostics page/components
```

### 验收

- reason codes 稳定；
- resolver 结果真实；
- multiple versions/invalid visibility/stale pin 可见；
- 普通用户无法访问诊断。

## 10. Epic 003：Agent Catalog API

### Feature Flag

```text
feature_agent_catalog_v1
```

### API

```text
GET /api/v1/agents
GET /api/v1/agents/{skill_id}
```

### 规则

- 只投影 Product Profile enabled Skill；
- visibility + `resolve_runtime_policy`；
- Member 只返回 can_run；
- Viewer 可浏览但不可 launch；
- install_required 由 Market 承接；
- list/detail 版本 parity。

### 验收

- 没有真实业务 Agent 时 Catalog Flag 保持关闭；开放前至少一个真实需求 Agent 通过 D-05；
- `agent_key==skill_id`；
- 无 Department scope；
- 无内部字段泄漏；
- p95≤800ms；
- flag 关闭时 API fail-closed。

## 11. Epic 004：Agent Catalog 前端

### 范围

```text
frontend/src/app/agents/page.tsx
frontend/src/app/agents/[skillId]/page.tsx
frontend/src/features/agents/AgentCard.tsx
frontend/src/features/agents/AgentDetailView.tsx
frontend/src/lib/agent-api.ts
```

### 验收

- Product Profile 文案原样展示；
- input/output 来自 contract；
- loading/empty/disabled/permission/invalid states；
- flag 关闭回退 `/my-skills`；
- 埋点完整。

## 12. Epic 005：Chat Agent Workspace

### Feature Flag

```text
feature_agent_workspace_v1
```

### 复用

```text
ChatView.tsx
SkillWorkspacePage.tsx
RunHistoryDrawer.tsx
ArtifactPanel.tsx
WorkflowTracePanel.tsx
```

### 规则

- `launch_source=agent`；
- 后端启动时重新 resolver；
- 保存 Profile/Version snapshot；
- 版本变化有 UI 提示；
- 不复制 ChatView。

### 验收

仅在真实 Chat Agent 需求存在时实施并验收闭环，版本 mismatch=0，旧 Chat 路由可回退；否则本 Epic 延期。

## 13. Epic 006：Case Agent Single-Skill Mode

### 代码范围

```text
UnifiedSkillRunPage.tsx
Skill Run create schema/router
相关 frontend/backend tests
```

### 规则

- `mode=agent` 隐藏 companion selector；
- 不请求 companion options；
- `skill_ids=[]`；
- 后端非空即拒绝；
- Workflow Skill 仍作为一个 Skill 启动。

### 验收

- UI 和网络 payload 无 companion；
- 篡改请求返回 `agent_multi_skill_not_allowed`；
- 仅在真实 Case Agent 需求存在时实施并验收；否则 Agent Case 模式延期。现有 Case/Workflow Expert 路径和单 Skill 请求约束回归通过。

## 14. Epic 007：Execution/Artifact Adapter

### Feature Flag

```text
feature_execution_view_v1
```

### 前置

Runtime Matrix 已批准。

### 验收

- review/general/chat fixture；
- `partial_failed`；
- TraceableRef；
- historical legacy_unavailable；
- 原 detail URL/permission；
- 不新增 Run/Artifact 表。

## 15. Epic 008：WorkContext

### Feature Flag

```text
feature_work_context_v1
```

### 验收

- independent sections；
- fixed limits；
- PHI-safe；
- section isolation；
- Admin Department Filter 全链路和审计；
- p95≤1500ms。

## 16. 每个 Epic 的提交格式

```text
现状事实
变更文件
DB/API/UI 影响
明确非目标
测试命令和结果
指标/日志变化
权限与 PHI 检查
Feature Flag/灰度方式
回滚步骤
未决风险
```

没有测试结果或回滚步骤的 Epic 不算完成。
