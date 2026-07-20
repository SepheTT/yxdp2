# yxdp2 v2.1 Agent 产品层设计

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)

## 1. Agent 的准确定位

Agent 是已发布 Skill 的业务化产品入口。

```text
Agent
 = skill_id
 + valid Agent Product Profile
 + current user authorization
 + resolve_runtime_policy result
 + resolved Skill Version contracts
```

Agent 不是：

- 新 Runtime；
- 新持久化主数据；
- Skill 的替代物；
- 动态多 Skill 容器；
- Department 权限容器。

## 2. AgentExposureContract

### 2.1 产品准入

一个 Skill 进入 Agent 候选集合前必须：

1. Skill active + Published；
2. 非 archived；
3. 非 drift；
4. `agent_product_profile_json.agent_enabled=true`；
5. Product Profile 完整且合法；
6. 不是 Default Agent 等隐藏平台 substrate；
7. visibility_scope 合法。

### 2.2 用户授权

候选 Skill 对当前用户还必须：

1. 通过现有 visibility policy；
2. 通过 `resolve_runtime_policy`；
3. 能解析到 ready Skill Version；
4. 解析后的 Entry Shell、Launch Contract、Output Object Types 可用。

### 2.3 目录和应用中心分工

- **智能体目录 `/agents`：** 当前用户已经可以使用的 Agent。
- **AI 应用中心 `/market`：** 可发现但需要安装/启用的能力。
- `install_required` 不进入“我的智能体”。
- Profile 或 Contract 缺失的 Skill 只进入 Admin Exposure Diagnostics，不进入普通用户产品页面。

## 3. Product Profile

### 3.1 唯一来源

业务名称、简介、场景、产品分类和标签只来自：

```text
skills.agent_product_profile_json
```

禁止：

- 从 `skill_name` 自动扩写；
- 从 Skill Markdown 自动推断后直接展示；
- 由 Agent API 临时调用 LLM 生成；
- 从 Marketplace Listing 和 Skill 字段混合拼接而不说明优先级。

Marketplace Listing 可以作为人工编辑参考，但不是 Agent Product Profile 的权威来源。

### 3.2 编辑和发布

管理中心中的 Skill/Method 管理增加“产品展示”区：

- 现有 Skill 编辑者可以编辑 Profile；
- 现有发布者决定 `agent_enabled`；
- `agent_enabled=true` 时执行 Product Profile Gate；
- Gate 失败时不允许启用 Agent Exposure，但不影响 Skill 作为技术能力继续存在；
- Skill 归档或取消发布时 Agent 自动下线。

### 3.3 不属于 Profile 的内容

以下字段只能从 resolved Skill Version 获取：

- 输入 Schema；
- 文件类型；
- 输出类型；
- Entry Shell；
- Runtime Adapter；
- Tool Authority；
- Agent Policy；
- Evidence Policy。

## 4. Agent API

### 4.1 列表

```text
GET /api/v1/agents
```

返回已准入、已授权 Agent。

建议字段：

```json
{
  "agent_key": "<skill_id>",
  "display_name": "处方点评助手",
  "short_description": "...",
  "use_cases": ["..."],
  "product_category": "medication_review",
  "tags": ["药学"],
  "distribution_scope": "system",
  "entry_shell": "chat",
  "input_summary": "支持 PDF、DOCX 和文字输入",
  "output_summary": "带证据点评和可下载报告",
  "resolved_skill_version_id": "...",
  "can_launch": true,
  "reason_code": null
}
```

列表不返回：

- Prompt；
- Compiled DSL；
- Agent Policy；
- Tool Authority；
-完整 Runtime Bundle；
-被排除 Skill 的诊断细节。

### 4.2 详情

```text
GET /api/v1/agents/{skill_id}
```

必须再次调用 `resolve_runtime_policy`，返回：

- Product Profile；
- resolved version summary；
- Launch Contract；
- accepted file types；
- input fields；
- output object types；
- Entry Shell；
-有效知识选择范围；
- evidence/audit statement；
- `can_launch` 和稳定 reason code。

### 4.3 管理诊断

```text
GET /api/v1/admin/agent-exposure-diagnostics
GET /api/v1/admin/agent-exposure-diagnostics/{skill_id}
```

用于回答：

- 为什么某个 Published Skill 未进入 Agent 目录；
- Profile 缺哪些字段；
- 当前 resolver 选择哪个版本；
- visibility、pin、bundle、runtime、contract 哪一项阻断；
- 是否存在多 Published Version 或非法 visibility。

## 5. 唯一版本解析算法

Agent list/detail/launch 使用同一个调用路径：

```text
resolve_runtime_policy(
  conn,
  skill_id,
  user_id=current_user.user_id,
  is_admin=current_user.is_admin,
  purpose=<agent_catalog | agent_detail | agent_launch>,
  require_general=<according to entry/runtime>
)
```

若现有 `RuntimePolicyPurpose` 不支持这些值，Phase 0 明确添加稳定枚举，不能传任意字符串。

规则：

- 解析 user install；
- 解析 system distribution pin；
- 解析 explicit version（仅允许受控场景）；
- 检查 Published、bundle ready、runtime ready；
- 不允许 AgentProjectionService 自己查询 latest version；
- 启动时重新解析；
- Run 记录启动时的实际版本。

## 6. 稳定 reason code

后端只能输出稳定 code，产品文案由前端映射。

主要 code：

```text
agent_disabled
agent_profile_missing
agent_profile_invalid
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
```

自由文本仅用于 Admin Diagnostics 的 detail，不作为前端状态判断。

## 7. Agent Workspace

### 7.1 通用约束

Agent Workspace 必须传递：

```text
launch_source=agent
agent_key=skill_id
```

Run 创建前再次验证：

- Product Profile 仍启用；
- Skill 仍 Published；
- 当前用户仍有权；
- resolver 仍能得到 ready version；
- Agent Context 与实际启动 Skill 一致。

### 7.2 Chat Shell

复用真实组件：

```text
frontend/src/components/chat/ChatView.tsx
frontend/src/components/chat/ChatSessionSidebarNav.tsx
frontend/src/components/chat/RunHistoryDrawer.tsx
frontend/src/components/chat/ArtifactPanel.tsx
frontend/src/components/chat/SessionFilesPanel.tsx
frontend/src/components/workflow/WorkflowTracePanel.tsx
frontend/src/components/skill-run/SkillWorkspacePage.tsx
```

Agent Context Header 只增加：

- Product Profile 展示；
- 当前 resolved version 摘要；
-知识范围；
- readiness；
-版本变化提示。

不复制 ChatView。

### 7.3 Case Workspace

复用：

```text
frontend/src/components/skill-run/UnifiedSkillRunPage.tsx
frontend/src/components/skill-run/SkillRunDetailPage.tsx
backend/app/services/review_evidence_preview_service.py
backend/app/services/finding_evidence_anchor_service.py
backend/app/services/case_processing_inspector_service.py
```

注意：后三项是后端服务及其已有前端展示能力，不是同名 React 组件。

### 7.4 单 Skill 模式

当前 `UnifiedSkillRunPage` 支持伴随 Skill，因此 Agent 模式必须显式隔离：

```text
Agent Workspace mode:
- companion selector hidden
- selectedCompanionSkillIds ignored
- payload.skill_ids = []
- payload.launch_source = agent
```

后端验证：

```text
if launch_source == agent and skill_ids is not empty:
    reject(agent_multi_skill_not_allowed)
```

不能只依赖前端隐藏。

## 8. 输入、知识和工具

### 输入

从 resolved Launch Contract 获取：

- 必填字段；
- 文件数量；
- MIME/扩展名；
- 结构化输入；
- Chat 或 Case Entry Shell。

### 知识

有效知识范围取交集：

```text
user authorization
∩ KB tier authorization
∩ Skill bindings
∩ launch selection
```

Department Knowledge 可以被 Agent 使用，但不意味着 Agent 本身是 Department Agent。

### 工具

工具权限来自 Skill Version，普通用户不能在 Agent Workspace 扩大权限。

## 9. Run 快照

每个 Agent 启动的 Run 必须在该 Runtime 现有的 snapshot/trace 容器中保存：

```json
{
  "launch_source": "agent",
  "agent_key": "<skill_id>",
  "agent_profile_snapshot": {
    "schema_version": "agent_product_profile_v1",
    "display_name": "...",
    "short_description": "...",
    "product_category": "..."
  },
  "resolved_skill_version_id": "...",
  "runtime_policy_relationship": "system_distribution",
  "runtime_policy_resolution_source": "system_pin"
}
```

具体写入字段由 Runtime Matrix 指定。

历史 Run 若没有 Agent Snapshot：

- 使用 Skill 名称作为 legacy fallback 展示；
- 标记 `agent_profile_availability=legacy_unavailable`；
- 不写回历史数据库；
- 不显示为完整 Agent 历史。

## 10. 分发边界

v2.1 Agent scope：

```text
system
shared
user
```

不支持 department。

- system：全院分发；
- shared：现有共享语义，仍需满足 Runtime Policy；
- user：个人 owner 能力。

Department 只影响知识、运行读取和 WorkContext。

## 11. 生命周期

```text
Skill draft         → 无 Agent
Skill published     → Profile + Exposure + resolver 通过后有 Agent
Skill archived      → Agent 自动不可用
Skill drift         → Agent 排除并进入 Admin Diagnostics
Skill runtime error → Agent 排除或显示不可用，取决于目录契约
```

不存在 Agent 独立 draft/published/archived。

## 12. 真实需求试点

当前已确定首个真实需求试点为 PPI 表格批量点评，但仍处于 activation blocked：Profile 保持 disabled，Catalog/Detail 代码合并不等于获准生产开放。历史 Chat、Case、Workflow Skill 仍只做兼容性回归，不补 Profile、不制造运行样本、不改变曝光。

某个普通 Agent 入口准备开放时，只选择该入口真实需要的 Skill。每个被选择的试点要求：

- Profile 完整；
- resolver 结果稳定；
- list/detail/launch 版本一致；
- Agent Case 请求不携带 companion skill；
- 至少一条成功结果；
- 至少一条失败、blocked、partial_failed 或 insufficient_info 样本；
- Artifact/Evidence 行为明确。

该开放面的真实试点未通过前，不启用该入口或批量曝光其他 Skill。
