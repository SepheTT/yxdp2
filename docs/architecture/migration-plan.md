# yxdp2 v2.1 渐进实施与迁移计划

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

**当前实施状态（2026-08-09）：** Phase 0、Phase 1 已完成；Phase 2 Catalog/Detail 已合并并完成发布验收，因此 `feature_agent_catalog_v1` 默认开启。PPI 业务启用仍必须另行完成结果/证据语义验收、产品与药师确认并显式启用 Profile。Phase 3–7 是按真实需求触发的后续队列；尚无生产消费方的 Workspace、Execution View、Work Context 继续默认关闭。

## 1. 总原则

本轮是最小数据扩展 + 产品读取层升级，不是平台重建。

允许的数据变更只有：

```text
skills.agent_product_profile_json JSONB NULL
```

不新增：

- Organization/Workspace/Membership；
- Agent 主表；
- Department Agent；
- 通用 Task/Run/Artifact 表；
- 新权限体系。

## 2. Phase 0：可执行性门禁

**状态：已完成；其门禁结论继续作为后续 Agent API 与页面变更的前置约束。**

### 用户价值

避免先做页面后发现没有可靠 Agent 数据、授权错误、版本解析不一致或历史数据无法追溯。

### 代码/文档范围

1. Product Profile Schema 和 DB migration 方案；
2. Agent Exposure Audit；
3. Skill visibility/Runtime Policy 权限矩阵；
4. Runtime Matrix；
5. stable reason codes；
6. Agent single-Skill launch contract；
7. Feature Flag/监控/回滚契约；
8. WorkContext PHI/容量契约；
9. 记录产品试点延期；历史 Skill 仅作为只读审计和兼容性样本。

### 必须产出

```text
tasks/v2-agent-product-profile-contract.md
tasks/v2-agent-exposure-audit.json
tasks/v2-agent-exposure-audit.md
tasks/v2-runtime-matrix.md
tasks/v2-agent-pilot-skills.md
tasks/v2-agent-rollout-runbook.md
```

### 数据审计

至少逐项审计：

- Published Skill 总量和 visibility；
- missing/invalid Product Profile；
- multiple Published Version；
- illegal visibility；
- stale/missing user/system pin；
- bundle/runtime readiness；
- Launch Contract；
- Output Object Types；
- hidden platform substrate；
- review/general/chat/external 历史字段可用率；
- `partial_failed` 等真实状态。

### 历史样本与产品试点

必须记录：

```text
product_pilot_status=deferred_until_real_business_requirement
```

历史 Chat、Case、Workflow 数据可用于证明表结构、状态、resolver 和 Runtime Matrix，但不是产品试点，不补 Profile、不制造运行、不改变分发。真实试点验收延期到 Phase 2 普通 Agent 产品入口开放前，并按实际开放的 Runtime 选择。

### 非目标

- 不增加 Agent 页面；
- 不批量生成 Profile；
- 不修改 Runtime 业务行为；
- 不扩大 Skill visibility。

### 验收

- Runtime Matrix 覆盖 review/general/chat/external/scheduled；
- list/detail/launch 的 resolver 设计一致；
- Product Profile Contract 通过 Review；
- Department Agent 已从范围删除；
- Case Agent 单 Skill 后端校验已设计；
- 产品试点延期已记录，历史 Skill 未被误包装或修改；
- Feature flags 和 rollback runbook 可执行。

### 回滚

Phase 0 主要是审计、Schema 和文档；若 migration 尚未上线，无生产回滚。

## 3. Phase 1：Product Profile 与 Admin Diagnostics

**状态：已完成。Product Profile 与 Admin Diagnostics 已落地；现有 Skill 默认仍为 `NULL`/disabled。**

### 用户价值

管理员可以明确决定哪些 Skill 面向普通用户展示，并知道为什么其他 Skill 被排除。

### 代码范围

- 增加 `agent_product_profile_json`；
- Profile schema/validator；
- Skill 管理页“产品展示”区；
- Exposure Diagnostics API 和页面；
- Product Profile Gate；
- 不为历史 Skill 回填 Profile；真实业务需求出现后只由作者维护相应 Skill 的 Profile。

### Feature Flag

该阶段不开放普通用户 Agent 目录。管理页面可使用独立 Admin flag 或仅测试环境开放。

### 非目标

- 不自动生成 Profile；
- 不改 Marketplace Listing；
- 不启用 Department distribution；
- 不增加 Agent 表。

### 验收

- enabled Profile 缺字段无法保存/启用；
- 现有 Skill 默认 Profile `NULL`/disabled，不进入 Agent 目录；
- validator 和 Diagnostics 使用测试 fixture 覆盖 eligible/excluded 分支；
- 其他 Skill 默认不进入目录；
- Diagnostics reason code 稳定；
- migration 对现有 Skill 运行零影响。

### 回滚

- 隐藏管理入口；
- 保留字段和已填写数据；
- 不删除 column，避免数据丢失。

## 4. Phase 2：Agent Catalog API 与目录

**状态：代码已完成并合并；真实 PPI 激活仍被业务验收门禁阻断。**

### 用户价值

试点用户可以看到少量、可理解、真实可启动的 Agent。

### Feature Flag

```text
feature_agent_catalog_v1=false by default
```

Rollout：

```text
test
→ production user allowlist
→ pilot users
```

### 代码范围

- `GET /api/v1/agents`；
- `GET /api/v1/agents/{skill_id}`；
- AgentProjectionService；
- `resolve_runtime_policy` parity tests；
- `/agents`、`/agents/[skillId]`；
- AI 应用中心与 install-required 分工。

### 非目标

- 不增加 Agent 启动 façade；
- 不改 Chat/Case Workspace；
- 不全量开放其他 Skill；
- 不显示 Department Agent。

### 验收

- Catalog Flag 保持关闭，直到至少一个真实业务 Agent 通过该阶段准入；
- `agent_key==skill_id`；
- Profile 文案不由前端或 LLM 生成；
- Member 目录只包含 resolver can_run 项；
- Viewer 可浏览但不可启动；
- install_required 不进入目录；
- list/detail 版本一致；
- `/agents` p95 ≤800ms。

### 回滚

关闭 `feature_agent_catalog_v1`，前端回退 `/my-skills`。

## 5. Phase 3：Chat Agent Workspace

**状态：按需延期。仅在出现真实 Chat Agent 业务需求时实施。**

### 用户价值

用户通过业务 Agent 完成 Chat、文件输入、执行进度和 Artifact 闭环。

### Feature Flag

```text
feature_agent_workspace_v1=false by default
```

### 代码范围

- `/agents/[skillId]/work`；
- AgentWorkspaceShell；
- `launch_source=agent`；
- 启动时重新 resolver；
- Agent Product Profile/Version snapshot；
- ChatView 复用；
- 版本变化提示。

### 非目标

- 不改 Default Agent 的内部 task model；
- 不新增 Agent Run；
- 不重写 ChatView；
- 不开放 Case Agent。

### 验收

- 真实 Chat Agent 需求存在时才开放并验收启动；无需求时本阶段延期；
- 详情版本和实际启动版本 mismatch=0；
- Session、文件、Progress、History、Artifact 可用；
- Run 中保存 Product Profile/Version snapshot；
- 旧 `/skills/{id}/chat` 始终可用。

### 回滚

关闭 Workspace flag，Agent CTA 回退现有 Skill Chat 路由。

## 6. Phase 4：Case Agent Single-Skill Mode

**状态：按需延期。现有 `/skills/{id}/run` 可继续承接病例/PPI 单 Skill 运行。**

### 用户价值

病例类 Agent 提供业务化入口，同时不带入技术页面的动态多 Skill 行为。

### 代码范围

- `UnifiedSkillRunPage mode=agent`；
- 隐藏 companion selector；
- 不请求 companion options；
- 前端 `skill_ids=[]`；
- 后端 `launch_source=agent` 时拒绝非空 `skill_ids`；
- Case Run snapshot；
- Evidence/Finding/Artifact 复用。

### 非目标

- 不删除旧 Skill 页面组合功能；
- 不将多 Skill 编排迁入 Agent；
- 不改 Workflow Skill。

### 验收

- companion selector 不出现；
- 网络请求 payload 中 `skill_ids=[]`；
- 篡改请求被后端拒绝，reason=`agent_multi_skill_not_allowed`；
- 真实 Case Agent 需求存在时才开放并验收运行、证据和报告；无需求时 Agent Case 模式延期；
- 现有 Case/Workflow 专业入口和单 Skill 约束继续做回归。

### 回滚

关闭 Workspace flag 或将 Case CTA 回退 `/skills/{id}/run` 的旧入口；Agent route 不继续暴露。

## 7. Phase 5：Execution/Artifact 统一读取

**状态：可选增强。当前任务中心和各 Runtime 原详情页继续作为真实读取入口；只有真实用户无法在现有页面看懂跨 Runtime 状态、证据或产物时，才重启本阶段。**

### 用户价值

用户在任务中心看懂不同 Runtime 的真实状态、证据和产物。

### Feature Flag

```text
feature_execution_view_v1=false by default
```

### 前置条件

Runtime Matrix 已完成并有 fixture。

### 代码范围

- ExecutionSummary/Timeline Adapter；
- ArtifactReference Adapter；
- raw/canonical status；
- `partial_failed`；
- TraceableRef；
- legacy_unavailable/unsupported；
- 真实 detail_url。

### 非目标

- 不新增 `runs`；
- 不新增 `artifacts`；
- 不回填历史；
- 不把 Scheduled Task 当 Run。

### 验收

- review/general/chat 各一条完整 fixture；
- external 至少完成 Matrix 和权限测试；
- `partial_failed` 不被吞；
- 历史缺失返回 null + availability + reason；
- 当前 Skill Version 不覆盖历史；
- 原详情页和下载可访问。

### 回滚

关闭 Execution flag，任务中心使用旧 DTO 和旧详情。

## 8. Phase 6：WorkContext

**状态：可选增强。当前首页已承接快捷入口和最近任务，没有真实聚合需求时不实施。**

### 用户价值

用户在一个安全摘要页面看到当前工作，不泄漏 PHI，也不扩大权限。

### Feature Flag

```text
feature_work_context_v1=false by default
```

### 代码范围

- `GET /api/v1/work-context`；
- `/workspace`；
- independent sections；
- fixed limits/has_more；
- partial failure；
- PHI-safe summaries；
- Admin Department Filter audit。

### 非目标

- 不新增 Workspace 表；
- 不返回原文或原始文件名；
- 不一次加载全部 Run/Artifact；
- 不进行权限并集。

### 验收

- 各 section 使用原权限；
- 单 section 失败不拖垮页面；
- 无 N+1；
- PHI 检查通过；
- Admin Department Filter 进入全部支持的下游查询；
- `/work-context` p95 ≤1500ms。

### 回滚

关闭 WorkContext flag，隐藏导航；无数据迁移。

## 9. Phase 7：扩大目录和导航收口

**状态：采用后阶段。只有真实 Agent 稳定运行并满足下列前置条件后才能开始。**

### 前置条件

- 已开放的真实业务 Agent 稳定运行至少两个发布周期；
- 无权限或版本 P0；
- 首次启动成功率 ≥95%，有效样本≥20；
- rollback 未触发；
- Product Profile 编辑流程稳定。

### 范围

- 人工逐批启用更多 Skill；
- 每批不超过 5–10 个；
- 导航从“我的能力”切换为“智能体”；
- Skill Studio 和技术入口集中到管理中心。

### 非目标

- 不批量自动启用全部 Published Skill；
- 不删除旧深链接；
- 不删除 flags。

## 10. 全局回滚触发

任一情况立即关闭相关 flag：

- 确认越权暴露；
- Agent 版本与真实启动版本错误匹配；
- Agent 模式成功提交伴随 Skill；
- 新入口破坏旧入口；
- API 5xx >1%/15m；
- 有效样本≥20 时启动成功率<95%/30m；
- p95 超过阶段门槛；
- PHI 出现在 WorkContext 摘要。

## 11. Flag 清理

Feature Flag 仅在以下条件全部满足后才可删除：

- 全量至少两个发布周期；
- 无未关闭 P0/P1；
- 指标达到目标；
- 旧入口迁移/保留策略单独批准；
- Rollback Runbook 已更新为普通发布回滚流程。
