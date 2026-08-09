# yxdp2 v2.1 架构决策表（Canonical）

**状态：Approved**  
**适用范围：** `docs/architecture/` 下全部 v2.1 文档及后续 Codex 实施。  
**优先级：** 本文件仅次于 `docs/00_READ_FIRST_FOR_CODER_CLAUDE.md` 与 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`。其他架构文档与本文件冲突时，以本文件为准。

## D-01 单机构部署

- 一套部署只服务一家医院或企业。
- 不新增 Organization、Membership、Organization Switcher 或 `organization_id`。
- 医院名称、Logo、品牌属于系统配置。
- `external_tenants` 只表示外部 API 接入方隔离。

## D-02 Workspace 不是领域实体

- 不新增 `workspaces`、`workspace_members`、`workspace_id`。
- `/workspace` 是 WorkContext 聚合页面。
- Department、owner、visibility 和现有对象权限继续决定真实访问边界。

## D-03 Agent 身份与生命周期

- `agent_key = skill_id`，不得再使用模糊的“stable product key”。
- 一个 Agent 对应一个 Skill。
- Agent 生命周期完全复用 Skill 生命周期。
- 不新增 `agents`、`agent_versions`、`agent_skills`。
- 多能力确定性编排只能由一个正式 Workflow Skill 表达。

## D-04 Agent Product Profile

为解决普通用户所需业务文案缺少唯一来源的问题，在 `skills` 上增加一个轻量字段：

```text
agent_product_profile_json JSONB NULL
```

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

约束：

- `agent_enabled=true` 时，以上字段必须完整并通过长度、枚举和数量校验。
- 业务名称、简介、场景和产品分类不得由 LLM 或字符串拼接自动编造。
- 输入字段、输出类型、文件类型、Entry Shell、Runtime 和工具权限不得复制进 Product Profile，必须从解析后的 Skill Version Contract 获取。
- Product Profile 由现有 Skill 编辑权限允许的作者维护；是否启用 Agent Exposure 由现有发布权限允许的发布者确认，不新增 Agent 审批角色。
- Product Profile 的启用不是独立生命周期：Skill 非 Published 时 Agent 必然不可用。
- 每次通过 Agent 启动 Run，必须在该 Runtime 的现有 snapshot/trace 容器中保存 Product Profile 展示快照。

## D-05 AgentExposureContract

一个 Skill 只有同时满足以下条件，才是“产品级 Agent 候选”：

1. `skills.status` 为 active Published，且非 archived、非 drift；
2. `agent_product_profile_json.agent_enabled=true`；
3. Product Profile 完整有效；
4. 当前用户通过现有 visibility 规则可见；
5. 使用 `resolve_runtime_policy` 能解析到可运行版本；
6. 解析后的 Launch Contract、Entry Shell 和 Output Object Types 可用；
7. Runtime/Bundle readiness 通过；
8. 不是隐藏平台 substrate。

目录语义（由 `tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md` 修订）：

- AgentExposureContract 继续决定产品级 Agent 详情与可启动状态，但不再决定底层 Skill 是否从统一能力中心消失。
- `/my-skills` 是 Agent 与普通 Skill 的唯一统一列表 owner；`/agents` 只作 Agent 筛选兼容入口，`/agents/[skillId]` 保留丰富详情。
- `install_required` 的能力不进入“我的能力”，继续进入能力广场/安装流程。
- Profile 缺失、禁用或非法的能力按普通 Skill 展示；Contract/Runtime 暂不可用时如实显示不可用状态，不伪装成可启动。
- 管理员通过诊断接口查看排除原因，不向普通用户暴露内部 Skill 信息。

稳定 reason code：

```text
agent_disabled
agent_profile_missing
agent_profile_invalid
skill_not_found
skill_not_published
skill_archived
skill_drift_repair_required
invalid_visibility_scope
install_required
no_published_version
multiple_published_versions
stale_version_pin
runtime_not_ready
bundle_not_ready
launch_contract_unavailable
output_contract_unavailable
permission_denied
hidden_platform_substrate
agent_multi_skill_not_allowed
legacy_version_unavailable
legacy_method_unavailable
legacy_evidence_unavailable
legacy_artifact_unavailable
```

用户文案由前端按 reason code 映射，不接受后端自由文本拼接作为产品协议。

## D-06 Agent 分发范围

v2.1 不支持 Department Agent。

Agent 的分发范围必须与当前 Skill 权限模型一致：

```text
system
shared
user
```

产品标签：

- `system` → 全院可用；
- `shared` → 已共享；
- `user` → 个人能力。

Department 只用于：

- Department Knowledge；
- Run/Artifact 的现有部门访问；
- WorkContext 部门摘要；
- Department Head 的现有读取能力。

不得把 Knowledge 或 Run 的 `department_id` 推导为 Skill/Agent 分发授权。

“我的能力”授权来源冻结为 owner、当前用户本人 active install、system distribution 和 shared distribution：

- active install 只授权 install owner 本人读取和启动对应 active Published Skill；inactive/uninstall 后授权消失，不能扩散给其他用户；
- `visibility_scope=shared` 对 Member/Admin 无需安装即可按 `shared_distribution` 使用；Viewer 只可浏览，不能启动；
- Product Profile 只决定 Agent 展示形态，不能扩大或缩小底层 Skill 授权；
- 不新增指定用户、用户组或 Department Agent 分享模型。

未来若确实需要部门分发，必须单独扩展 Skill visibility/runtime policy，并提交新 RFC；不得只在 Agent API 或前端增加 `department` scope。

## D-07 唯一版本解析路径

Agent 列表、详情、启动和诊断必须共用：

```text
backend/app/services/skill_runtime_policy.py::resolve_runtime_policy
```

规则：

- 不得自行查询 latest Published Version 作为 Agent 版本。
- 必须尊重 explicit version、当前用户 install pin、system distribution pin、Published Version、bundle readiness 和 Runtime readiness。
- 运行关系优先级固定为 `admin/owner > user_install > system_distribution > shared_distribution > install_required`；`shared_distribution` 只适用于既有 `visibility_scope=shared`。
- Agent 列表/详情中的版本是预览；创建 Run 时必须再次调用同一 resolver，Run 创建结果为最终权威版本。
- 若页面展示版本与启动时版本发生变化，启动响应返回实际版本并要求前端刷新 Agent Context。
- Phase 0 必须审计多 Published Version、非法 visibility、失效 pin 和缺失 Contract。

## D-08 Agent Workspace 单 Skill 模式

当 `launch_source=agent` 时：

- 前端隐藏“组合运行能力”区域；
- 前端强制 `skill_ids=[]`；
- 后端若收到非空 `skill_ids`，返回 `agent_multi_skill_not_allowed`；
- Agent 入口只能提交 `agent_key/skill_id` 对应的一个 Skill；
- 多能力流程必须选择一个 Workflow Skill。

原技术型 Skill 页面是否继续支持伴随 Skill，属于旧行为，不自动带入 Agent Workspace。

## D-09 Run、Artifact 与历史降级

不新增通用 Run 或 Artifact 主表。

统一读取必须保留：

- `source_kind`；
- 原物理对象；
- 原权限函数；
- 原详情 URL；
- 原始状态和 Canonical 状态；
- 字段来源及可用性。

Canonical Run 状态：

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

临床 Outcome 与运行状态分离，例如 `insufficient_info`、`review_needed`、`issue`、`ok`。

所有追溯字段使用以下可用性语义：

```text
available
partial
legacy_unavailable
unsupported
```

历史记录缺字段时必须返回 `null + availability + reason_code`，不得用当前 Skill Version、当前 Method 或当前 Product Profile 补写历史事实。

## D-10 Runtime Matrix 是 Epic 001 前置门禁

Phase 0 必须生成并审核 Runtime Matrix，至少包含：

```text
source_kind
physical_table_or_view
create_service
read_service
permission_function
raw_statuses
canonical_status_mapping
outcome_mapping
skill_id_source
skill_version_source
method_source
evidence_source
artifact_source
agent_profile_snapshot_source
missing_history_semantics
detail_url
```

至少覆盖：

- review/case；
- general；
- chat/session；
- external；
- scheduled task 触发关系。

Runtime Matrix 未通过审核，不得开始 Agent Projection API 编码。

## D-11 Feature Flag、监控与回滚

服务器权威 flags 按发布状态设置默认值：

```text
feature_agent_catalog_v1 = true       # Phase 2 Catalog/Detail 已完整发布
feature_agent_workspace_v1 = false    # 尚无生产消费方
feature_execution_view_v1 = false     # 尚无生产消费方
feature_work_context_v1 = false       # 尚无生产消费方
```

要求：

- 后端 API fail-closed：关闭时返回 404/feature_disabled；
- 前端只读取服务器 features 响应，不维护独立默认开启值；
- 前端取不到 flag 时按逐项失败策略回退；`feature_agent_catalog_v1` 只保护 Agent Detail/API，不再切换 Sidebar 能力总入口，也不得隐藏普通 Skills；
- 未完成能力继续按测试环境、allowlist、全量发布的顺序推进；已完整发布能力不得因漏配重新隐藏；
- 旧 `/my-skills`、`/skills/...`、`/skill-runs` 路由始终作为回退入口。

初始回滚门槛：

- 任一确认的越权暴露：立即关闭相关 flag；
- Agent 展示版本与实际启动版本错误匹配：立即关闭 Workspace flag；
- Agent API 5xx > 1%（15 分钟窗口）；
- 有效样本不少于 20 次时，Agent 启动成功率 < 95%（30 分钟窗口）；
- `/agents` p95 > 800ms 或 `/work-context` p95 > 1500ms（15 分钟窗口）；
- 新入口导致旧入口无法使用：立即回滚。

Flag 删除条件：全量运行至少两个发布周期、无 P0/P1、旧入口迁移方案已单独批准。

## D-12 WorkContext 安全和容量边界

`GET /api/v1/work-context` 为独立 section 聚合，不进行权限并集。

每个 section 必须调用原服务和原权限策略：

```text
agents: limit 6
recent_runs: limit 10
recent_artifacts: limit 5
scheduled_tasks: limit 5
knowledge: 仅返回计数和状态摘要
```

每段响应包含：

```text
status = ok | error | disabled
items/summary
has_more
next_url 或 cursor（适用时）
error_code（失败时）
```

要求：

- 单个 section 失败不拖垮整个 WorkContext；
- 禁止 N+1，使用批量查询；
- 摘要不得返回患者姓名、住院号、身份证号、原始文件名、原文片段或诊断明细；
- Run 标题只能使用已脱敏 display title，否则使用 Agent 名称 + 时间；
- Admin `department_id` 筛选必须传入每个下游查询并记录审计；
- Department 筛选不改变当前用户身份，也不绕过对象权限。

## D-13 真实需求试点与产品指标

Epic 001 前不要求把任何历史 Skill 改造成产品试点。Phase 0 的历史状态为：

```text
product_pilot_status=deferred_until_real_business_requirement
```

真实 PPI 表格批量业务需求已在 Phase 2 被选定；截至 2026-07-20，当前状态更新为：

```text
product_pilot_status=ppi_table_batch_selected_activation_blocked
```

这表示 Catalog/Detail 代码已合并，但 PPI Profile 仍 disabled，结果/证据语义、产品与药师确认仍未关闭；不代表获准生产激活。

现有 Chat、Case、Workflow Skill 只用于只读数据审计和兼容性回归；不得为过门禁补 Product Profile、制造负向样本、改变 visibility 或包装成 Agent 产品。

Agent Product Profile 激活和 Agent Detail/API 开放时，仍按真实业务需求选择对应 Skill；这些门禁只约束 Agent 产品形态，不约束普通 Skill 在统一能力中心的可见和可运行。门禁按实际开放面生效，不预设固定数量或必须覆盖 Chat/Case/Workflow：

- Catalog 开放前至少有一个真实业务 Agent；
- 某类 Workspace 开放前至少有一个该 Runtime 的真实业务 Agent；
- 每个被选中的 Agent 必须补齐 Product Profile、Contract、resolver 结果、成功/失败语义和适用的 Artifact/Evidence 验证；
- 未被业务选中的 Skill 保持 Profile `NULL`/disabled，不进入目录。

首批指标：

```text
agent_catalog_empty_rate
agent_card_to_detail_rate
agent_detail_to_launch_rate
first_launch_success_rate
time_to_first_successful_launch
launch_failure_rate_by_reason
version_resolution_mismatch_count
permission_denial_rate
artifact_open_or_download_rate
evidence_complete_rate（适用 Runtime）
```

以下指标属于普通 Agent 产品层的灰度验收，不属于 Epic 001 Product Profile/Admin Diagnostics 的编码前置：

- 空目录率为 0（试点用户）；
- 首次成功启动率 >= 95%（有效样本不少于 20）；
- 版本解析不一致为 0；
- 越权暴露为 0；
- Agent Workspace 动态伴随 Skill 提交为 0。

Epic 001 只验收 nullable Schema、Profile validator、Admin Diagnostics、现有 Skill 默认不曝光和运行零影响。
