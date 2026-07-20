# yxdp2 v2.1 前端产品与改造方案

> Canonical decisions: [`architecture-decisions.md`](./architecture-decisions.md)
>
> UI/UX 导航归组、角色可见性、现有能力保全、交互细节和验收门禁见
> [`ui-ux-capability-preservation-plan.md`](./ui-ux-capability-preservation-plan.md)。该文件已经取代本文第 2 节的七入口导航和第 7 节的独立 `/workspace` 页面规格，并继续细化本文第 6—14 节；发生冲突时以该文件为准，但不得改变 `architecture-decisions.md` 的 Canonical 决策。
>
> 2026-07-20 本轮目标态以 [`../../tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md`](../../tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md) 为实施 Source of Truth：普通用户看“能力”，Agent/Skill 是两种展示形态；`/my-skills` 是唯一列表 owner，`/agents` 为兼容筛选入口，`/writing` 仅保留 Redirect。

## 1. 目标

前端不重写现有 Chat、Skill Run、Knowledge 和 Artifact 页面，而是通过新的业务入口隐藏技术术语，并复用真实组件完成最小闭环。

普通用户看到：

- 能力，以及智能体/技能两种展示形态；
- 输入；
- 知识；
- 执行进度；
- 证据；
- 结果和产物。

管理员才看到：

- Skill；
- Skill Version；
- Method；
- Runtime；
- Workflow；
- Tool Policy；
- Product Profile 和 Exposure Diagnostics。

## 2. 导航（已被精简入口方案取代）

> **Superseded：** 下列七入口清单仅保留为历史设计背景，不得作为实施输入。当前目标是桌面端 `首页 / 智能体 / 对话 / 任务 / 知识` 五个普通入口、移动端四导航和 Admin 五域管理中心，以 [`ui-ux-capability-preservation-plan.md` §4](./ui-ux-capability-preservation-plan.md) 为准。

```text
工作台
工作区
智能体
知识
任务
AI 应用中心
管理中心
```

不提供：

- Organization Switcher；
- Workspace Switcher；
- Department Agent 切换器。

顶部显示：

- 部署品牌；
- 当前用户；
- 当前 Department 标签；
- Admin 页面级 Department Filter。

## 3. Agent 目录的真实数据语义

Agent 卡片只能来自后端 `AgentSummary`，不得在前端从 Skill 字段拼接业务文案。

### 3.1 卡片字段

- `agent_key=skill_id`；
- Product Profile 中的业务名称、简介、场景、分类和标签；
- resolved Skill Version Contract 中的输入、文件、输出和 Entry Shell；
- 真实 distribution scope：system/shared/user；
- `can_launch`；
- stable reason code；
- resolved version summary。

### 3.2 不展示的字段

普通用户不展示：

- Skill Code；
- Prompt；
- Compiled DSL；
- Runtime Adapter；
- Tool Authority；
- Agent Policy；
- Method Compile Hash；
- 被排除 Skill 的内部诊断。

### 3.3 缺失行为

- Product Profile 缺失：Agent 不进入目录；
- Profile 非法：Agent 不进入目录；
- install required：进入 AI 应用中心，不进入智能体目录；
- Runtime/Contract 不可用：普通目录隐藏，Admin Diagnostics 显示原因；
- 禁止前端自动生成简介、场景或输入输出说明。

## 4. 角色可见性

### Viewer

- 可浏览已授权 Agent 目录和详情；
- `can_launch=false`；
- 可查看有权访问的历史 Run 和 Artifact；
- 不上传、不运行、不编辑。

### Member

- 启动已授权 Agent；
- 使用 system/shared/owner Skill 对应 Agent；
- 上传文件、选择有权知识；
- 查看自己的运行和产物；
- 管理自己的 Scheduled Task。

普通 Member 不因为同 Department 获得 Skill/Agent 访问。

### Department Head

- 具备 Member 能力；
- 使用现有部门 Run/Knowledge 读取能力；
- 不产生新的 Department Agent 分发权限。

### Admin

- 管理 Skill、Product Profile、Method、KB 和 Exposure；
- 查看 Agent Exposure Diagnostics；
- 使用 Department Filter 查看 WorkContext；
- 访问技术配置和审计页面。

## 5. 路由

### 5.1 目标产品路由

```text
/my-skills                 统一能力中心
/my-skills?presentation=agent|skill  展示筛选
/agents                    兼容重定向到 Agent 筛选
/agents/[skillId]          Agent 详情
```

### 5.2 保留旧路由

```text
/
/chat
/chat/[sessionId]
/my-skills
/skills/[skillId]/chat
/skills/[skillId]/run
/skill-runs
/skill-runs/[runId]
/library
/scheduled-tasks
/market
```

### 5.3 管理路由

现有 URL 第一阶段不迁移，只调整导航归组：

```text
/users
/departments
/skills
/skill-assets
/skill-studio
/document-distillation
/kb
/kb-submissions
/admin-market
/admin-settings
/platform-config
/audits
/external-apis
/external-tenants
```

`/external-tenants` 仍是外部 API 接入方管理。

## 6. 工作台 `/`

### 目标

- 真实业务 Agent 已启用时提供直接启动；没有时不渲染伪入口；
- 返回最近任务；
- 发现失败、partial_failed、blocked 和 evidence insufficient；
- 打开最近产物。

### 布局

```text
Header：欢迎语、Department 标签、搜索
主区域：
  快速开始 Agent（仅真实启用项，最多 6；无项时隐藏）
  进行中/需处理摘要
  最近任务（最多 5）
  最近产物（最多 5）
  Admin 管理快捷入口
```

### 复用

复用当前首页欢迎区、Quick Links、Recent Skill Runs 和 Admin Shortcuts。

改造：

- “浏览能力”改为“选择能力”；
- 使用统一能力库返回的 Agent 与普通 Skill；
- `partial_failed` 使用独立黄色状态；
- `insufficient_info` 显示为证据/信息不足，不显示为系统失败。

## 7. 工作区 `/workspace`（已被首页 WorkContext 方案取代）

> **Superseded：** 本节独立 `/workspace` 页面规格仅保留为 WorkContext 数据契约背景，不得实施为一级导航或与首页并列的重复页面。当前由首页承接目标区块，`/workspace` 只允许作为兼容/深链入口，以 [`ui-ux-capability-preservation-plan.md` §7.1](./ui-ux-capability-preservation-plan.md) 为准。

### 定义

工作区是动态 WorkContext，不是资源容器。

### 布局

```text
Header：工作区 + 当前 Department 标签
摘要：我的运行、部门可见运行、知识状态、计划执行
主栏：
  常用 Agent（最多 6）
  最近运行（最多 10）
右栏：
  最近产物（最多 5）
  Scheduled Task（最多 5）
  Knowledge counts/status
```

### Section 行为

每个 section 独立显示：

```text
loading
ok
empty
error
feature_disabled
```

某段失败不隐藏其他段。

### PHI

摘要不得显示：

- 患者姓名；
- 住院号/身份证号；
- 原始文件名；
- 原文片段；
- 未脱敏病例标题。

不安全标题改为：

```text
Agent 名称 + 日期时间
```

### Admin Department Filter

- 仅 Admin 显示；
- 选择后重新请求全部 section；
- 任一 section 不支持该筛选时明确显示 unsupported；
- 不改变当前用户身份；
- 不称为 Workspace 切换。

## 8. 统一能力中心 `/my-skills`

`/my-skills` 统一显示 owner、本人 active install、system distribution 和 shared distribution 的 active Published 能力；有效启用 Product Profile 的项显示为 Agent，其余显示为普通 Skill。`/agents` 不再拥有列表状态，只重定向到 Agent 筛选。

### 布局

```text
Header：智能体
Toolbar：搜索、产品分类、Entry Shell、distribution scope
Main：Agent Card Grid
```

### 卡片

显示：

- display_name；
- short_description；
- use_cases；
- product_category；
- input_summary；
- output_summary；
- Entry Shell；
- 全院/共享/个人标签；
- 开始使用；
- 查看详情。

### 状态

- loading：Skeleton；
- empty：说明当前没有已授权 Agent；
- API disabled：隐藏整个新导航并回退 `/my-skills`；
- permission denied：不展示对应 Skill；
- install required：不展示，提示前往 AI 应用中心的入口由独立推荐模块提供；
- invalid profile/runtime：普通用户不展示，Admin 通过 Diagnostics 处理。

## 9. Agent 详情 `/agents/[skillId]`

### 布局

```text
Header：返回智能体 / Agent 名称
主栏：
  业务说明
  使用场景
  输入要求和样例
  输出说明
  Evidence/Audit 说明
右栏：
  可用状态
  distribution scope
  resolved version 摘要
  可用知识范围
  开始使用
  最近运行
```

### 交互

- 页面只使用后端 resolved contract；
- 不允许前端选择版本；
- 启动时后端重新解析版本；
- 若实际启动版本与详情版本不同，显示“能力已更新，已使用版本 X”，并刷新上下文；
- Admin 可跳到底层 Skill 管理页；普通用户无编辑链接。

## 10. Agent/Skill 运行复用

本轮不创建 Agent Workspace、不增加 `launch_source=agent`，Agent 与 Skill 均通过 `getSkillPrimaryRunHref()` 进入现有 `/skills/[skillId]/chat|run|case|workspace`。

## 10A. 历史 Agent Workspace 设想（已取代，不得实施）

### 10.1 AgentWorkspaceShell

建议新增薄壳：

```text
frontend/src/features/agents/AgentWorkspaceShell.tsx
frontend/src/features/agents/AgentContextHeader.tsx
```

职责：

- 读取 AgentDetail；
- 显示 Product Profile 和 resolved contract；
- 设置 `launch_source=agent`；
- 根据 Entry Shell 选择 Chat 或 Case 壳；
- 不复制 Runtime UI。

### 10.2 Chat Shell 复用

真实组件：

```text
frontend/src/components/chat/ChatView.tsx
frontend/src/components/chat/ChatSessionSidebarNav.tsx
frontend/src/components/chat/RunHistoryDrawer.tsx
frontend/src/components/chat/ArtifactPanel.tsx
frontend/src/components/chat/SessionFilesPanel.tsx
frontend/src/components/workflow/WorkflowTracePanel.tsx
frontend/src/components/skill-run/SkillWorkspacePage.tsx
```

布局：

```text
左：Session 历史
中：ChatView
右侧互斥：文件 / 执行历史 / Artifact
顶部：Agent Context Header
```

### 10.3 Case Shell 复用

真实组件/入口：

```text
frontend/src/components/skill-run/UnifiedSkillRunPage.tsx
frontend/src/components/skill-run/SkillRunDetailPage.tsx
```

后端能力：

```text
backend/app/services/review_evidence_preview_service.py
backend/app/services/finding_evidence_anchor_service.py
backend/app/services/case_processing_inspector_service.py
```

上述后端服务不能被写成同名 React 组件。

### 10.4 单 Skill Agent Mode

`UnifiedSkillRunPage` 增加明确参数：

```text
mode = skill | agent
```

当 `mode=agent`：

- 不渲染“组合运行能力”；
- 不请求 companion skill options；
- `selectedCompanionSkillIds=[]`；
- payload 强制 `skill_ids=[]`；
- payload 增加 `launch_source=agent` 和 `agent_key=skillId`。

后端仍必须二次校验，前端隐藏不是安全边界。

原 `/skills/[skillId]/run` 可继续保留旧组合行为，但不能通过 Agent 页面进入。

## 11. 任务中心 `/skill-runs`

### 信息架构

```text
Tab 1：运行记录
Tab 2：计划执行（链接或嵌入 /scheduled-tasks）
```

不创建通用 Task。

### 列表字段

- Agent 展示名称快照；
- raw/canonical status；
- `partial_failed`；
- outcome；
- source kind；
- created time；
- artifact count；
- evidence availability；
- detail link。

### 历史降级

版本/Method/Evidence 缺失时：

- 显示“历史记录未保存该信息”；
- 不显示当前版本冒充历史；
- 可展开查看 availability/reason；
- 不因为缺字段阻止用户查看已有结果。

## 12. 知识 `/library`

业务入口继续使用现有资料库能力：

- 我的资料；
- 部门知识；
- 系统知识；
- 知识提交状态。

Skill KB Binding、解析策略、索引和治理继续放管理中心。

Department Knowledge 不产生 Department Agent。

## 13. AI 应用中心 `/market`

负责：

- 发现可安装/可分发能力；
- 展示 install required 项；
- 完成现有安装流程；
- 安装后由 `resolve_runtime_policy` 决定是否进入 `/agents`。

不负责：

- 编辑 Product Profile；
- 生成 Agent；
- 公网生态；
- Department distribution。

## 14. 管理中心

新增两个管理区域：

### 14.1 Skill Product Profile

放在现有 Skill/Method 编辑流程中：

- Agent Exposure 开关；
- 业务名称；
- 简介；
- 使用场景；
- 产品分类；
- 标签；
- Profile Gate 结果。

### 14.2 Agent Exposure Diagnostics

列表展示：

- eligible/excluded；
- reason codes；
- profile status；
- visibility；
- resolved version；
- pin/bundle/runtime/contracts；
- 修复入口。

当前无真实 Agent 产品需求时 Catalog 保持关闭。历史 Skill 不进入目录；出现真实需求后只人工启用通过准入的首批 Skill，现有专业入口保持不变。

## 15. Feature Flag

服务器权威 flags：

```text
feature_agent_catalog_v1
feature_agent_workspace_v1
feature_execution_view_v1
feature_work_context_v1
```

前端规则：

- features 请求失败 → fail closed；
- flag 关闭 → 不渲染导航和新路由入口；
- 直接访问关闭路由 → 显示功能未开启并提供旧入口；
- 不在 localStorage 写默认开启状态；
- flag 与用户 allowlist 由服务器返回最终结果。

## 16. 空、错、加载和降级状态

所有新页面必须覆盖：

```text
loading
empty
feature_disabled
permission_denied
not_found
profile_invalid（Admin only）
runtime_unavailable
version_changed
queued
running
cancel_requested
success
partial_failed
blocked
failed
cancelled
insufficient_info
legacy_unavailable
```

## 17. 产品指标

前端埋点和后端指标统一使用：

```text
agent_catalog_view
agent_card_click
agent_detail_view
agent_launch_attempt
agent_launch_success
agent_launch_failure(reason_code)
time_to_first_successful_launch
agent_catalog_empty
version_resolution_mismatch
agent_workspace_companion_skill_attempt
artifact_open
artifact_download
```

验收关注：

- 已批准 rollout cohort 的空目录率 0；
- 首次成功启动率 ≥95%（有效样本≥20）；
- 版本不一致 0；
- Agent 模式 companion skill 提交 0；
- 越权卡片展示 0；
- 用户从目录到首次成功启动耗时持续下降。

## 18. 前端实施顺序

截至 2026-07-20，前 3 项和桌面五入口/移动四导航/五域导航壳层已经完成。下面第 4–9 项是条件队列，不是必须连续开发的剩余 Phase：

1. **已完成：** Feature Flag 与 Agent API client；
2. **已完成：** Admin Product Profile 和 Diagnostics；
3. **已完成代码、待业务激活：** Agent 目录与详情；PPI Profile 继续保持 disabled；
4. **按需：** 真实 Chat 业务需求出现后再实施 Chat Agent Workspace；
5. **按需：** 真实 Case 业务需求出现后再实施 Case Agent Single-Skill Mode；
6. **按需：** 真实 Workflow 业务需求出现后再验证 Workflow Skill Agent；当前只回归现有 Workflow 专业入口；
7. **可选增强：** 当当前任务中心无法诚实承接跨 Runtime 状态/产物时，再实现 Execution 统一读取和历史降级；
8. **可选增强：** 出现明确工作聚合需求后再实现 WorkContext；
9. **采用后阶段：** 真实 Agent 稳定运行至少两个发布周期后，再扩大目录和收口旧导航。

不得先重写 Sidebar，再补数据契约。
