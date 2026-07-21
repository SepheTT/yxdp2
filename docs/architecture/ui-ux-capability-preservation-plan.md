# yxdp2 v2.1 UI/UX 信息架构与能力保全方案

**状态：** 核心实施完成；后续工作按真实业务需求触发

**实施锚点：** `main@4930a4dd7d5109358d7d24d6770447a207f7be0a`（Phase 2 Catalog/Detail 已合并）

**审计基线：** `main@a17407c13c69e2284feee7b0293021c2f33a1a4a`

**适用范围：** 普通用户、只读用户、部门主管、临床审核人、管理员

**上位约束：** [`architecture-decisions.md`](./architecture-decisions.md) 仍为 Canonical；本文只细化导航、页面、文案、交互、角色可见性和能力保全。

**2026-07-20 目标态修订：** 本轮实施与验收以 [`../../tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md`](../../tasks/capability-center-agent-skill-target-state-execution-plan-2026-07-20.md) 为 Source of Truth。本文中“普通用户只看智能体”“`/agents` 是唯一能力入口”“AI 写作保留为固定工具”和 Agent Workspace 前置等旧结论均已被取代。

## 0. 硬结论

新的方向已经通过实施门禁并完成本轮核心建设；后续能力继续遵守真实需求和 Feature Flag 门禁。

截至 2026-07-20，桌面端五个普通入口（首页、智能体、对话、任务、知识）、移动端四导航、五域管理中心、Product Capability Registry、Product Profile、Exposure Diagnostics 和 Agent Catalog/Detail 已完成代码实施与真实界面验收。PPI Profile 仍保持 disabled，属于独立业务上线门禁，不影响本轮 UI/UX 核心架构完成。Chat/Case Agent Workspace、Execution/Artifact 统一读取、WorkContext 和目录扩大均改为需求驱动的可选后续项，不构成本轮完成条件。

普通用户一级导航收敛为：

```text
首页
能力（我的/可用能力、智能体、技能、能力广场、创建能力）
对话
任务
知识
```

同时保留：

- 顶部“新建对话”；
- 顶部全局搜索；
- 个人菜单；
- 管理员专属“管理中心”。

这项收敛成立的前提不是把原页面藏起来，而是完成四件事：

1. 每项现有能力都有明确的新归属、可见入口和权限条件；
2. 普通 Agent 入口与专业 Skill/Workflow 工作台分流，前者简单，后者不阉割；
3. 前端 Product Capability Registry 统一导航、搜索、Breadcrumb、Route Guard 提示和 Feature Flag 降级，并由测试证明不存在孤儿页面；
4. 后端现有权限策略继续独立鉴权，只与前端共享稳定 Capability ID 和校验契约，不共享权限判定代码。

任一现有生产能力在新界面中无入口、入口角色错误、入口文案误导或只能靠记住 URL 访问，均视为上线阻断，不是后续优化项。

## 1. 审计范围和事实基线

本方案不是从菜单草图推导，而是对以下真实对象逐项对照后形成：

- 当前 `frontend/src/app` 下全部 `page.tsx` 页面；页面清单和数量由 Route Ledger 从不受 ignore 规则影响的物理文件集合实时生成，并与完整 Git 跟踪集合交叉校验，不把某个审计时点的数量写成长期门禁；
- 当前 Sidebar、首页、全局搜索和权限守卫；
- Chat、AI 写作、Skill Run、Scheduled Task、Library；
- Skill Studio 的 Prompt、原始配置、Agent Policy、资源、测试、发布；
- Workflow 可视化编排、原始 DSL、运行追踪；
- 病例运行页中的伴随 Skill 组合运行；
- 文档蒸馏、知识审核、规则资产和 KB 提交；
- 用户、部门、Department Head、Clinical Reviewer；
- 模型、检索、OCR、沙箱、发布、外部 API、诊断、审计和离线交付。

当前本地服务健康，审计页面来自真实运行态，不是假数据原型。

## 2. 设计原则

### 2.1 业务入口简化，专业能力不降级

- 普通用户看到“智能体、输入、知识、进度、证据、结果、产物”。
- 管理员和能力维护者继续看到 Skill、Version、Prompt、Workflow、Agent Policy、Runtime、资源、测试、发布和诊断。
- “减少一级菜单”不等于“减少功能”；复杂能力进入明确的二级工作台。

### 2.2 一个能力只有一个主归属

每项能力必须有一个 canonical owner 页面。允许首页、搜索和关联页面提供快捷入口，但不能出现多个名称不同、状态不一致的管理入口。

### 2.3 角色、职责和工作模式分开

- 角色：`admin / member / viewer`；
- 职责能力：`is_department_head / is_clinical_reviewer`；
- 工作模式：`standard / chat_first`；
- Feature Flag：决定产品能力是否开放，不替代权限。

“部门主管”“临床审核人”不是新角色；“聊天优先”不是权限等级。

### 2.4 状态和结果分开

- 执行状态：入队中、排队、运行、取消中、成功、部分失败、阻断、失败、取消；
- 业务结果：正常输出、信息不足、需复核、不符合、符合、不适用。

`insufficient_info` 和 `blocked` 不能统一写成“系统失败”。列表必须继续分列展示执行状态和业务结果。

### 2.5 不许伪造能力

- 搜索范围必须与实际查询字段和窗口一致：当前全局搜索只覆盖最近 50 条对话的标题、文件名，以及能力的名称、代码/标识、简介、标签和已发布业务意图；未实现服务端会话标题搜索和正文检索前，不得写“全部历史会话”或“搜索所有内容”。
- 没有真实通知中心时不放铃铛和未读数。
- 没有真实实时指标时不伪装监控大屏。
- 缺失历史版本、证据或 Method 时显示 unavailable 语义，不用当前值补历史。

### 2.6 设计中与已落地能力分开

| 概念 | 当前审计基线状态 | 实施约束 |
|---|---|---|
| `resolve_runtime_policy` | 已落地，位于 `backend/app/services/skill_runtime_policy.py` | Agent 列表、详情、启动和诊断必须复用，不另写版本选择逻辑 |
| Agent Product Profile / `agent_product_profile_json` | Phase 1 已落地可空 Schema、编辑和验证；历史 Skill 未回填 | 只有人工编写并显式启用的 Profile 才可能进入普通 Agent 目录 |
| `AgentExposureContract` | Phase 1 已落地 Projection、诊断与 Runtime Resolver 复用 | 仅表示 D-05 的可计算判定，不新增人工审批 Gate |
| `/agents` Catalog/Detail | Phase 2 列表/详情路由与 API 已落地，默认 Flag 关闭 | PPI 已完成一次真实形态运行；临床结果语义、签署和真实灰度机制通过后才开放 |
| Product Capability Registry | Phase 0 已落地前端注册表和后端策略映射门禁 | 共享 Capability ID 和展示契约，但后端真实权限仍独立校验 |
| Chat 会话管理 | 重命名、删除和继续会话的前后端调用已落地；列表 API 已支持 `limit/offset/total`，但当前侧栏和全局搜索只加载最近 50 条且没有“加载更多” | Phase 0 增加分页浏览和真实范围文案；服务端标题搜索不作为本轮前置，未实现前必须明确“搜索最近 50 条” |

## 3. 相对当前代码和上一版设计的提升性判断

### 3.1 明确提升

| 现状/上一版 | 新方案 | 为什么更好 |
|---|---|---|
| 当前 Sidebar 同时出现工作台、实验室和十多个管理入口 | 普通用户五个桌面一级入口；管理员增加管理中心 | 在保持导航精简的同时，让高频 Chat 工作区可持续发现 |
| 上一版同时设置“工作台”和“工作区” | WorkContext 摘要并入首页，`/workspace` 仅作兼容/深链 | 两页内容高度重复，用户不需要理解抽象 WorkContext |
| 上一版“智能体”和“AI 应用中心”并列 | 智能体页内设“可使用 / 应用广场”，安装、创建和分发范围作为筛选与状态 | 发现、安装、使用形成连续路径，又不混淆用户关系与分发范围 |
| 当前任务看板与计划执行分散 | 任务页设“运行记录 / 计划执行” | 一次运行和重复运行使用同一心智模型 |
| 当前管理入口扁平且不完整 | 管理中心按五个领域分组并可搜索全部能力 | 管理员先选目标领域，再进入专业工作台 |
| 当前“能力/技能/智能体”混用 | 普通用户总称“能力”，并明确区分 Agent/Skill 两种展示形态；管理端保留 Skill 技术语义 | 既保留业务可理解性，也不隐藏未配置 Agent Profile 的真实能力 |

### 3.2 若处理不当会退步

| 风险 | 影响 | 处理要求 |
|---|---|---|
| 只保留四个菜单，却没有完整二级目录 | 现有管理能力变成孤儿页面 | P0：前端产品能力注册表、后端权限映射和可达性测试先行 |
| 把 Agent 单 Skill 约束扩散到旧 Skill Run | 病例组合运行被误删 | P0：Agent 简洁模式与 Expert 模式分流 |
| 把 Workflow 当成未来能力 | 已有多能力编排被隐藏 | P0：创作中心必须继续展示 Workflow |
| 把 Prompt/Agent Policy 当成新需求 | 已有编辑能力被重复设计或删减 | P0：复用现有编辑器，只调整归组和文案 |
| 用“租户”表达院内组织 | 重新引入多组织误解 | P0：页面名改为“API 调用方”，底层 `tenant_id` 不变 |
| 用角色名称代替后端权限判断 | 主管、临床审核人入口错误 | P0：按 capability 判断，不按文案猜测 |

## 4. 最终产品信息架构

### 4.1 标准工作台

```text
齐鲁智脑
├─ 首页
├─ 能力
│  ├─ 我的能力（Member/Admin）/ 可用能力（Viewer）
│  ├─ 智能体
│  ├─ 技能
│  ├─ 能力广场（Member/Admin，按 Feature Flag）
│  └─ 创建能力（Member/Admin，按 Feature Flag）
├─ 对话（按 Chat Feature Flag）
│  ├─ 新建对话
│  └─ 历史会话
├─ 任务
│  ├─ 运行记录
│  └─ 计划执行（Member+，按 Feature Flag）
├─ 知识
│  ├─ 我的文件
│  ├─ 对话附件
│  ├─ AI 生成
│  ├─ 部门知识（有权限时）
│  ├─ 系统知识库
│  └─ 知识提交/审批（有职责时）
└─ 管理中心（Admin only）
```

顶部固定动作：

```text
新建对话 | 全局搜索 | 当前部门标签 | 帮助/状态 | 个人菜单
```

其中：

- Sidebar“对话”进入 `/chat` Chat Shell；该 Shell 及其桌面会话侧栏/移动端会话抽屉，是历史会话浏览、重命名、删除和继续对话的 canonical owner；顶部“新建对话”继续作为直接创建会话的快捷动作，首页最近项和全局搜索只提供辅助入口；
- 只读用户不显示“新建对话”“创建智能体”“新建计划”等不可执行动作；
- `chat_first` 用户只进入独立 Chat Shell，不渲染标准五导航；
- Department 标签是上下文，不是切换器；
- Admin 的 Department Filter 仅在确实支持该筛选的管理/摘要页面出现。

### 4.2 管理中心

```text
管理中心
├─ 人员与权限
├─ 智能体与发布
├─ 知识与规则
├─ 平台与集成
└─ 运维与审计
```

管理首页必须提供：

- 五个领域卡片；
- “搜索管理功能”命令框；
- 最近访问；
- 待处理事项；
- 系统状态入口；若现有 readiness/diagnostics API 能返回可直接展示的数据，可显示来源和采集时间；没有聚合契约时只显示入口，不由前端拼接“健康”结论；
- 完整功能目录，而不是只展示常用快捷入口。

## 5. 角色和能力可见性

| 身份/能力 | 首页 | 智能体 | 任务 | 知识 | 管理中心 |
|---|---|---|---|---|---|
| Viewer | 可看授权摘要 | 可浏览，不能启动 | 只看有权历史 | 只读 | 不可见 |
| Member | 个人工作摘要 | 浏览、安装、启动、创建（按 Flag） | 自己的运行和计划 | 个人/部门/系统授权内容 | 不可见 |
| Department Head | Member + 待审批摘要 | 同 Member，不获得额外 Agent 分发权 | 现有部门可见 Run | 部门知识和提交审批 | 不可见 |
| Clinical Reviewer | 原角色能力 + 待签署摘要 | 不因该职责自动扩大 Agent 可见性 | 有权追溯相关运行 | 规则审核/签署入口 | 非 Admin 不开放整套管理中心，只开放知识域职责工作台 |
| Admin | 全局摘要和快捷入口 | 全部管理与诊断入口 | 有权全局查看/处置 | 全部治理能力 | 可见 |
| Chat-first | Chat 首页 | 不显示标准目录 | 不显示 | Chat 内文件上下文 | 不显示 |

必须修正的当前不一致：

1. `viewer` 页面文案统一为“只读用户”，不再混用“访客”和“只读”；
2. “能力矩阵”当前可能对 Member 出现在 Sidebar，但路由守卫按 Admin 处理，必须由同一注册表消除冲突；
3. `clinical_reviewer` 后端已存在授权、撤销和审计能力，用户管理 UI 必须展示和管理，不能继续仅后端可用；
4. `/kb-submissions` 不能长期依赖记住 URL；提交人、部门主管必须从知识页看到自己的提交或待审批入口；
5. Chat-first 的导航、快捷键和深链都必须回到 Chat，而不是短暂显示无权菜单后再跳转。

## 6. 全局壳层和导航交互

### 6.1 桌面端

- 桌面 Sidebar 只保留首页、能力、对话、任务、知识五个一级入口；管理员在底部增加“管理中心”。
- 当前页面父级高亮，二级页面通过页内 Tab、Breadcrumb 和局部侧栏表达。
- Sidebar 折叠后保留 Tooltip 和可辨识的选中态。
- “新建”只做真实动作：新建对话、上传文件、创建计划、创建智能体；按权限动态显示。

### 6.2 移动端

- 底部四导航：首页、能力、任务、知识；
- 新建对话使用顶部按钮或明确 FAB，历史会话从 Chat Shell 内的会话 Sheet 打开；
- Admin 从顶部个人菜单中的“管理中心”进入管理抽屉，不把管理入口塞进底部四导航；
- 普通用户核心流程在 <768px 完整可用，任务和知识等核心表格按需要转为卡片；
- 管理中心 v2.1 只承诺目录浏览、状态查看、审批和紧急处置等核心移动流程。Workflow、Eval、Package、复杂设置和密集管理表格保持桌面优先，移动端至少安全只读或明确提示使用桌面，不要求全部机械转卡片。

### 6.3 全局搜索

默认命令面板包含：

- 搜索输入；
- 最近访问；
- 快捷入口；
- 对话、文件、能力分组结果，能力项标注智能体/技能；
- Admin 的管理功能跳转结果。

必须明确写出范围：

> 搜索最近 50 条对话的标题、文件名，以及智能体/能力的名称、代码或标识、简介和标签；暂不搜索更早会话、对话正文、文件正文和运行结果正文。能力搜索还会匹配后端已发布业务意图，但普通用户文案统一归入“简介和标签”，不暴露内部字段名。

Chat Shell 的历史列表使用现有 `limit/offset/total` 接口分页浏览全部有权会话；全局搜索和侧栏标题过滤在服务端标题搜索落地前只搜索当前最近 50 条窗口，并在输入框附近明确提示范围，避免“搜不到等于不存在”的误解。

管理功能搜索来自导航注册表，可查“发布、沙箱、规则、模型、OCR”等关键词；这只是入口搜索，不是假装检索业务数据。

## 7. 关键页面设计

### 7.1 首页 `/`

首页同时承担上一版 WorkContext 的必要信息，不再另设重复一级入口。

以下是目标态。`feature_work_context_v1` 和 `GET /api/v1/work-context` 尚未落地前，首页只保留当前已有数据和真实快捷入口；“我的工作”“职责区”和跨 Run/Artifact 摘要不得由前端并发拼接多个现有 API。对应 Flag 开启后，才按迁移计划 Phase 6 的 PHI-safe、固定上限、独立 Section、无 N+1 契约替换目标区块。

```text
欢迎区
  新建对话 | 选择智能体 | 查看任务

我的工作
  进行中 | 需处理 | 最近产物 | 计划执行

常用智能体（最多 6）
最近任务（最多 5）
最近产物（最多 5）

职责区（条件显示）
  待审批知识 | 待签署规则 | 系统告警
```

交互规则：

- 每个 Section 独立 loading/empty/error/feature_disabled，单段失败不拖垮整页；
- 摘要不显示患者姓名、住院号、身份证号、原始病例文件名或原文片段；
- 失败、部分失败、阻断、信息不足使用不同语义；
- Admin 快捷入口只显示 3—5 个常用项，完整能力始终由管理中心承接；
- `/workspace` 若保留，只作为相同 WorkContext 的深链/兼容入口，不再成为一级导航。

### 7.2 统一能力中心 `/my-skills`

`/my-skills` 是唯一能力列表 owner；`/agents` 服务端重定向到 `/my-skills?presentation=agent`。统一列表覆盖 owner、本人 active install、system distribution 和 shared distribution，并按 `skill_id` 去重。Agent 使用有效启用 Product Profile 展示；其他能力作为普通 Skill 展示，两者都复用同一 Skill Runtime 与启动路由。

页头：

```text
智能体
搜索 | 分类 | 使用方式 | 分发范围 | 创建智能体
```

一级视图：

- 可使用：当前用户可浏览或可启动的 Agent；
- 应用广场：需要安装且当前尚未安装的 Listing。

“可使用”内提供筛选，而不是把不同维度强制拆成互斥 Tab：

- 全部；
- 我创建的；
- 已安装；
- 全院可用；
- 已共享（目标规则；等待 shared 发现/安装语义可验证后再公开）。

目录数据规则：

| 视图/筛选 | 精确规则 |
|---|---|
| 可使用 | 通过 `AgentExposureContract`，当前用户按现有权限可见，且对当前用户计算出的 `install_required=false`；Viewer 可以浏览，但 `can_launch=false` |
| 我创建的 | `owner=current_user`，并通过 `AgentExposureContract`；草稿和未发布 Skill 只进入 Skill Studio，不进入 Agent 目录 |
| 已安装 | 当前用户存在有效 install，版本解析有效，并通过 `AgentExposureContract` |
| 全院可用 | `visibility_scope=system`，并通过 `AgentExposureContract` |
| 已共享 | `visibility_scope=shared`，并通过 `AgentExposureContract` |
| 应用广场 | 存在可安装 Listing，当前用户尚未安装，因此对该用户计算为 `install_required=true`；安装失败或不可运行时显示映射后的产品文案和下一步 |

“已安装”描述用户与能力的关系，“全院可用/已共享”描述分发范围，两者允许重叠。同一结果列表必须按 `agent_key=skill_id` 去重；不同筛选之间允许同一 Agent 出现，不得为了互斥而隐藏真实关系或发明优先级。

`install_required` 是“当前用户是否还需要安装”的相对状态，不是 Skill 或 Listing 的永久静态属性。用户完成有效安装且 `resolve_runtime_policy` 解析成功后，该值必须重新计算为 `false`，Agent 才能进入“可使用 > 已安装”。

卡片必须显示：

- 业务名称、简介和使用场景；
- 需要的输入和支持文件；
- 主要产出；
- Chat/表单/病例等使用方式；
- 全院可用/已共享/个人；
- 可用状态；
- “开始使用”和“查看详情”。

卡片不得向普通用户显示 Skill Code、Prompt、DSL、Runtime Adapter、Tool Authority、Agent Policy 或排除诊断。

卡片操作按条目可用性固定：

- `can_launch=true`：主操作“开始使用”，次操作“查看详情”；
- Viewer 的 `can_launch=false`：不渲染一个看似可点击的禁用“开始使用”，改为“只读，可浏览”状态和主操作“查看详情”；
- `install_required=true`：主操作“安装”，安装成功后重新解析并返回“可使用”；
- Runtime 或版本暂不可用：保留“查看详情”，启动区显示映射后的不可用原因和恢复建议；内部 reason code 只对 Admin 展示。

“创建智能体”是普通成员看到的产品文案，不代表创建新的 Agent 实体。仅当用户具备现有 Skill 创建权限时显示该动作，其真实流程固定为：

```text
创建 Skill 草稿
→ 配置 Agent Product Profile
→ 在现有 Studio 测试
→ 发布 Skill
→ 通过 AgentExposureContract
→ 作为 Agent 出现在“可使用”目录
```

Viewer 不显示创建动作；草稿、测试中和未发布能力从 Skill Studio 继续处理，不得出现在普通 Agent 目录。

AI 写作处理：

- 删除 Sidebar、首页、全局搜索和能力目录中的独立 AI 写作入口；
- `/writing` 仅保留兼容重定向到普通 Skill 写作筛选；
- 通用内容创作继续由普通 Skills 承担，不删除底层 Runtime 或历史 Artifact。

### 7.3 Agent 详情 `/agents/[skillId]`

主栏：业务说明、适用场景、输入样例、输出、证据/审计说明。

右栏：可用状态、范围、实际版本摘要、知识范围、开始使用、最近运行。

普通用户不能选择版本；Admin 可跳转到底层 Skill 管理和 Exposure Diagnostics。

### 7.4 Agent 工作页 `/agents/[skillId]/work`

根据真实 Entry Shell 复用 Chat 或 Case 壳，不复制 Runtime UI。

#### Agent 简洁模式

- `launch_source=agent`；
- 单 Skill；
- 不展示组合运行能力；
- 只显示业务输入、文件、知识范围、结果和证据；
- Workflow Agent 对普通用户表现为一个完整 Agent，不暴露内部节点配置。

#### Expert 专业模式

保留现有 `/skills/[skillId]/run|case|workspace`：

- 伴随 Skill 组合运行；
- 已有 Case 复用；
- 数据表、规则集合、规则 ID；
- 知识目录/文档精确范围；
- 高级诊断；
- 执行轨迹、证据和产物。

Agent 简洁模式和 Expert 模式使用同一 Runtime 能力，但入口、默认展示和提交约束不同。任何实现都不得把 Agent 的单 Skill 限制应用到旧专业页面。

### 7.5 任务 `/skill-runs`

```text
任务
├─ 运行记录
└─ 计划执行
```

运行列表保留并增强：

- 名称/对象；
- 智能体展示名称快照；
- 来源类型；
- 执行状态；
- 业务结果；
- 创建时间和耗时；
- 产物数量；
- 证据可用性；
- 查看、取消、重试、导出。

以上“业务结果、产物数量、证据可用性、统一来源和真实详情链接”等跨 Runtime 增强字段依赖迁移计划 Phase 5 的 `feature_execution_view_v1`、ExecutionSummary/Timeline Adapter 和 ArtifactReference Adapter。Flag 未就绪时继续使用现有任务 DTO、现有列和原详情入口，不由前端猜测或拼接统一字段。

详情页保留结果、产物、证据、执行时间线、Workflow Trace 和诊断信息。历史字段缺失时显示“历史记录未保存该信息”。

### 7.6 计划执行 `/scheduled-tasks`

创建/编辑表单保留：

- 任务名称和 Skill；
- 输入内容；
- Cron 预设、自定义 Cron、固定间隔；
- 下次运行预览；
- 超时、失败重试、重试间隔；
- 通知策略；
- 联网开关（仅 Admin 且后端允许）；
- 重叠执行策略的只读说明或可配置项；
- 保存前校验。

详情保留启停、立即执行、删除、最近运行、最近输出、配置错误和维护跳过。计划状态与单次运行状态必须分开。

### 7.7 知识 `/library`

保留当前真实四个视图：

- 我的文件；
- 对话附件；
- AI 生成；
- 系统知识库。

在后端权限支持时增加：

- 部门知识；
- 我的提交；
- 待我审批（Department Head）。

普通用户完成浏览、上传、整理、搜索、预览和复用；管理员治理解析、索引、绑定、完整性和审批。二者不能混成同一密集页面。

## 8. 管理中心完整设计

### 8.1 人员与权限

主入口：`/users`、`/departments`

必须包含：

- 用户创建、编辑、启停、重置密码；
- Admin/Member/Viewer；
- Standard/Chat-first；
- 部门归属；
- Department Head；
- Clinical Reviewer 授权/撤销、原因、确认和审计记录；
- 角色/职责筛选；
- 权限说明，不把工作模式写成角色。

### 8.2 智能体与发布

主入口及现有能力：

- `/skills`：Skill 全量管理、导入；
- `/skill-studio`：创建、导入、管理、继续最近工作；
- `/skill-studio/prompt/*`：Prompt、原始配置、Agent Policy、资源、测试、保存、发布；
- `/skill-studio/flow/*`：多能力流程、条件分支、原始 DSL、运行追踪；
- `/skill-studio/chart/*`：临床方法、决策树、规则编辑；
- `/skill-studio/eval/*`：评测、Benchmark、Iteration；
- `/skill-packages/*`：能力包、源文件、编译产物、依赖、样例、签署记录；
- `/skill-assets`：能力资产；
- `/skills/type-registry`：类型治理；
- `/skills/capability-catalog`：运行能力治理；
- `/skills/nl-author`：遗留临床创建/诊断；
- `/skill-platform/capabilities`：能力矩阵；
- `/admin-market`：上架和市场管理；
- `/releases`：发布中心；
- `/sandbox`：沙箱测试；
- `/sandbox-settings`：运行时镜像、构建、日志、回滚。

新增 Agent Product Profile 和 Exposure Diagnostics 应嵌入现有 Skill/Studio 流程，不新建一套平行编辑器。

产品层“创建智能体”的后台行为必须复用 Skill 生命周期：

```text
Skill Draft → Product Profile → Test → Skill Publish → AgentExposureContract 判定（D-05） → Agent Projection
```

禁止新增 `Agent Draft`、`Agent Editor`、`Agent Version`、`Agent Publish` 或独立 Agent 审批流。普通成员可以使用“创建智能体”文案；管理端和专业工作台继续使用“Skill 创作与发布”。

### 8.3 知识与规则

- `/kb`：上传、解析、索引、重解析、Skill Binding；
- `/document-distillation/*`：蒸馏、原文核对、知识审核、发布、反馈修复、版本恢复、测试问答；
- `/kb-submissions`：个人提交、部门审批；
- `/rule-assets`：Member 可管理自己有权的规则集合，Clinical Reviewer 承担临床签署，Admin 承担全局治理；非 Admin 从“知识 > 规则工作台”进入，不因页面文件位于 `(admin)` 目录就误判为 Admin-only；
- `/library` 的系统知识和存储完整性；
- 解析策略、OCR、审批开关的相关设置深链。

### 8.4 平台与集成

- `/admin-settings`：模型、供应商、路由、Qwen 思考模式、互联网检索、OCR/PDF、KB 审批；
- `/platform-config/branding`：品牌和登录页；
- `/external-apis`：外部 API 暴露；
- `/external-tenants`：页面显示名改为“API 调用方”，不表达院内 Organization；
- `/nanobot-config`：IM 助手和通道。

### 8.5 运维与审计

- `/audits`：运行审计；
- `/platform-config/runtime-diagnostics`：脱敏运行诊断；
- `/platform-config/api-readiness`：API 可调用状态；
- `/platform-config/offline-delivery`：离线交付回执；
- `/platform-config`：完整管理目录和平台概览；
- `/status/skill-runs-maintenance`：维护状态；
- 沙箱构建、发布、外部调用历史可从本域提供交叉快捷入口，但 canonical owner 不变。

## 9. 前端产品能力注册表与后端授权边界

实施前新增单一前端 Product Capability Registry，例如：

```ts
type ProductCapabilityEntry = {
  id: string
  label: string
  description: string
  route: string
  ownerDomain: "home" | "agents" | "tasks" | "knowledge" | "people" | "agent_admin" | "knowledge_admin" | "platform" | "operations"
  audience: Array<"viewer" | "member" | "admin">
  requiredCapabilities?: Array<"department_head" | "clinical_reviewer">
  accessProfiles?: Array<"standard" | "chat_first">
  featureFlag?: string
  featureFlagFailurePolicy?: "fallback_legacy" | "last_known_good" | "disabled"
  searchableKeywords: string[]
  parentId?: string
  showInPrimaryNav: boolean
  showInManagementDirectory: boolean
  fallbackRoute?: string
  backendPolicyRef?: string
}
```

其中 `audience`、`requiredCapabilities` 和 `accessProfiles` 只用于前端可见性、入口说明和 Route Guard 用户体验，不是授权事实来源；`backendPolicyRef` 只用于测试和审计映射，不在前端执行后端权限规则。

同一注册表生成或校验：

- Sidebar/移动导航；
- 管理中心完整目录；
- 全局搜索的页面入口；
- Breadcrumb；
- 前端 Route Guard；
- Feature Flag 降级；
- 自动化可达性测试。

权限边界固定为：

```text
稳定 Capability ID 和展示契约
├─ 前端 Product Capability Registry
│  └─ 导航、搜索、Breadcrumb、入口可见性、Route Guard 提示、fallback
└─ 后端真实权限策略
   └─ role、owner、visibility、职责授权和资源级访问的独立校验
```

- 后端权限仍是唯一安全边界；前端注册表不能替代鉴权；
- 前端不得导出、编译或复制一份后端权限判定逻辑；
- 后端不得读取前端 TypeScript Registry 作为放行依据；
- 前后端可以共享稳定 Capability ID，但共享 ID 不等于共享权限结论；
- Route Guard 只能改善交互并处理后端拒绝结果，不能把“页面未显示”视为已经安全；
- Feature Flag 由服务器权威返回，但失败策略必须逐项登记，禁止“一律全关”：
  - 新导航和新 Agent 产品层使用 `fallback_legacy`，获取失败时关闭新入口并回退旧页面；
  - 已上线的存量能力默认使用有时限的 `last_known_good`；没有缓存时采用该 Flag 经过审计的现有安全默认值，并显示“开关状态暂时无法确认”，不得静默删除原有入口；
  - 只有涉及安全、数据写入或没有安全兼容路径的能力使用 `disabled`；
  - Feature Flag 不授予权限，后端仍对实际请求独立鉴权；
- 自动化测试使用 Route Ledger、Capability ID 和后端策略映射校验“有权可达、无权拒绝、无孤儿入口”，而不是要求前后端共用一段判定代码。

## 10. 文案规范

| 技术/旧文案 | 普通用户 | 管理员 |
|---|---|---|
| Skill | 技能/能力 | Skill（能力） |
| Skill Run | 任务/运行 | Skill Run |
| Scheduled Task | 计划执行 | 定时任务配置 |
| Artifact | 产物 | Artifact（产物） |
| Marketplace | 应用广场 | 市场管理 |
| Tenant | 不出现 | API 调用方 |
| Viewer/访客 | 只读用户 | Viewer（只读） |
| blocked | 已阻断 | blocked（已阻断） |
| insufficient_info | 信息不足 | insufficient_info（信息不足） |

状态文案要求：

- 动作使用动词：“开始使用”“继续处理”“查看结果”“重新运行”；
- 禁止用“异常”覆盖失败、阻断、信息不足和需复核；
- 被 Feature Flag 关闭时说明“功能未开放”，并提供旧入口；
- 权限不足时说明所需权限，不显示空白页面；
- Profile/Runtime 诊断只对 Admin 展示稳定 reason code 和修复入口。

## 11. 页面状态、反馈和连续性

状态必须按所属层级建模，不能把页面、条目、运行和业务结果铺平成一个枚举：

| 层级 | 状态 | 触发和展示责任 |
|---|---|---|
| 页面/Section | `loading / empty / feature_disabled / feature_status_unknown / permission_denied / not_found / error` | 页面或独立 Section 负责骨架、空状态、重试、旧入口和拒绝说明；单段失败不拖垮整页 |
| Agent/条目可用性 | `available / browse_only / install_required / runtime_unavailable / version_changed` | 卡片和详情负责主操作、只读说明、安装、版本刷新及恢复建议 |
| 历史内容可用性 | `available / legacy_unavailable` | 历史详情负责说明缺失的是版本、Method、证据还是产物，不用当前值补齐 |
| 运行状态 | `enqueueing / queued / running / cancel_requested / success / partial_failed / blocked / failed / cancelled` | `enqueueing` 显示“入队中”，`queued` 显示“排队中”；任务列表、详情和进度组件负责，并与业务结果分列 |
| 业务结果 | `normal_output / insufficient_info / needs_review / compliant / noncompliant / not_applicable` | 结果摘要和报告负责；不得映射成系统运行失败 |

交互要求：

- 提交后立即显示本地确认和服务端任务 ID；
- 长任务显示当前阶段、已用时间、取消状态和后台继续说明；
- 刷新页面后恢复运行上下文；
- 返回列表时保留筛选、排序、页码和滚动位置；
- 取消、删除、下线、撤销授权使用清晰确认；
- 发布、临床签署和权限授予显示不可逆影响与审计说明；
- Toast 只提示结果，关键错误必须留在页面内并给出下一步。

## 12. 可访问性、隐私和响应式门槛

### 12.1 可访问性

- 所有功能可仅用键盘完成；
- Modal 打开后焦点进入，关闭后返回触发点；
- Tab、菜单、下拉、表格排序有正确语义和读屏名称；
- 状态不只靠颜色；
- 正文和状态文字满足 WCAG AA 对比度；
- 200% 缩放下不丢主操作；
- Workflow Canvas 提供节点列表和键盘可达的替代编辑路径。

### 12.2 隐私

- 首页、任务摘要、通知和全局搜索默认不暴露 PHI；
- 文件名可能含患者信息，搜索结果和截图默认脱敏；
- 运行诊断只返回脱敏摘要；
- 外部 API key 只在创建/轮换时显示一次；
- 权限变化、临床签署、发布和下载敏感产物写审计。

### 12.3 响应式

- 1280px 桌面：Sidebar + 主内容；
- 768—1279px：可折叠 Sidebar，右侧详情改抽屉；
- <768px：普通用户使用四底部导航，核心任务/知识表格按需要转卡片，筛选进 Sheet；
- Admin 从个人菜单进入管理中心；复杂专业工作台保持桌面优先，移动端不承诺完整编辑，只承诺安全查看、明确提示和已列入范围的审批/处置动作；
- 大表格允许水平滚动，但任务名、状态、主操作固定可见。

### 12.4 视觉应用与组件契约

本方案定位为 UI/UX 信息架构与能力保全方案，不重新发明视觉系统。Phase 1 开发前必须补充一份从当前代码派生的 `UI Visual Application & Component Specification`，作为本文的下位实施规范。

该规范必须复用并明确引用现有体系：`globals.css` 提供颜色、表面、圆角、阴影和 `--sp-*` 间距变量；`tailwind.config.ts` 的 `fontSize` 提供 `page-title / section-heading / card-title / body / caption / badge` 字体层级，Tailwind 语义颜色映射和 `components/ui` 提供组件实现。除非现有 Token 无法通过可访问性或业务状态表达验收，不得另建一套颜色、字体、圆角、阴影或图标体系。

至少冻结以下内容：

- 页面框架：桌面主内容最大宽度沿用 `1400px`，常规水平间距 `24/32px`，并定义全宽专业工作台的例外条件；
- 字体层级：统一使用 `tailwind.config.ts` 中现有 `page-title / section-heading / card-title / body / caption / badge` Token；
- 页面模板：首页聚合、目录卡片、列表/表格、详情双栏、专业工作台、设置表单六类模板；
- 密度：卡片、表格、表单各自的默认和紧凑密度，以及何时允许用户切换；
- 布局尺寸：详情左右栏比例、最小内容宽度、Drawer/Sheet 宽度、固定操作区和滚动边界；
- 状态映射：success、warning、danger、info 与运行状态、业务结果的唯一映射，状态不得只靠颜色；
- 组件状态：hover、focus-visible、selected、disabled、loading、error、empty；
- 图标：统一使用当前图标库，定义常用动作和状态图标，禁止同义图标混用；
- 主题范围：v2.1 继续以当前强制浅色主题为正式交付范围；所有新增页面和弹层仍须使用语义 Token，并完成暗色 Token readiness 审计，但本阶段不解除 `forcedTheme="light"`，不承诺可切换暗色体验；
- 间距债务：现有 `--sp-*` 尚未映射为 Tailwind spacing。下位规范必须选择“补统一映射”或“固定 Tailwind spacing class”中的一种，禁止继续扩散 `px-[24px]` 一类任意值；
- 空状态：优先使用简洁图标、说明和下一步动作；插图若引入，必须统一风格且不得包含患者信息；
- 专业工作台层次：配置区、运行区、证据区和诊断区需要稳定视觉分层，不以减少信息为代价追求“简洁”。

聚合页不得退化成卡片墙：主页只保留一个主要欢迎/行动区，最近任务、产物和对话优先使用紧凑列表；管理首页只允许五域导航使用一组领域卡片，最近访问、待处理事项和系统状态使用列表或状态行，不再嵌套第二层同质卡片网格。

该下位规范只冻结视觉应用方式，不重新讨论桌面五入口、移动四导航、五域管理中心、Agent/Skill 关系和页面归属。

## 13. 实施顺序

本文 Phase 是 UI 交付分组，不得重编号、提前或覆盖 [`migration-plan.md`](./migration-plan.md) 的迁移阶段。依赖映射固定为：

| 本文阶段/挂接点 | 必须满足的迁移阶段 | 允许范围 |
|---|---|---|
| UI Phase 0 | 与迁移 Phase 0 并行执行；两者都通过后才能进入 UI Phase 1 | Route Ledger、Registry、权限/入口修复、Flag 审计和视觉契约准备，不增加 Agent 页面 |
| UI Phase 1 | 迁移 Phase 1 | Product Profile、Admin Diagnostics，以及只使用现有数据的新导航壳层；不开放普通用户 `/agents` |
| UI Phase 2 | 迁移 Phase 2；仅在对应真实需求出现时再挂接迁移 Phase 3—4 | Agent Catalog/Detail 已完成；Chat Workspace、Case 单 Skill 模式按需实施和独立灰度 |
| §7.5 任务增强挂接 | 迁移 Phase 5 | `feature_execution_view_v1` 开启后接入统一 Execution/Artifact 读取 |
| §7.1 首页目标区块挂接 | 迁移 Phase 6 | `feature_work_context_v1` 开启后接入 PHI-safe WorkContext；此前不做前端跨 API 聚合 |
| UI Phase 3 | 迁移 Phase 7 | 扩大目录、专业入口归组和导航全量收口 |

### Phase 0：能力保全基线

1. 先把 `.gitignore` 的 `releases/` 改为只匹配仓库根目录构建产物的 `/releases/`，再由 CI 递归遍历 `frontend/src/app` 生成不受 `.gitignore`、`.ignore` 或工具默认忽略规则影响的物理 `page.tsx` 集合，同时从完整 Git index 生成跟踪页面集合；两组文件都按 App Router 规则归一化为 `(routeKey, sourceFile)`，重复 route key 直接失败，只有 `normalize(physicalPages) == normalize(trackedPages) == registryRoutes` 才能通过。禁止把默认 `rg --files` 或其他 ignore-aware glob 作为唯一来源；任一集合不一致必须失败并查明是枚举、跟踪还是注册表错误，禁止通过删除 Registry 条目使 diff 归零。当前反例是 `.gitignore` 的 `releases/` 会让 ignore-aware 工具漏掉已跟踪的 `frontend/src/app/(admin)/releases/page.tsx`；页面总数只作为审计信息，不写死在门禁中；
2. 建立前端 Product Capability Registry 和稳定 Capability ID；
3. 建立 Route Ledger、前端入口与后端现有权限策略的映射测试，不共享权限判定代码；
4. 修复 Clinical Reviewer UI 缺失、Capability Matrix 角色冲突、隐藏 KB 审批入口和角色文案不一致；
5. 为每项能力补 canonical owner 和至少一个可见入口；
6. 审计全部现有和新增 Feature Flag，为每项登记 `fallback_legacy / last_known_good / disabled` 失败策略及对应自动化测试；
7. 为 Chat 历史列表增加基于现有 `limit/offset/total` 的“加载更多”，并把全局搜索和侧栏标题过滤明确标为“最近 50 条”；现有重命名、删除和继续会话能力只做回归验证，不重复开发。

**实施状态（2026-07-18）：已完成。** 当前实现已交付上述 7 项，并增加 CI 门禁：物理页面、Git 跟踪页面和 Registry 条目三集合必须实时完全一致；全部已审计 Feature Flag 均有失败策略，且只有 `last_known_good` 能在 24 小时内按项复用缓存，`fallback_legacy` 与 `disabled` 始终采用安全默认。Clinical Reviewer 的创建、授权、撤销均要求原因并写入后端审计；Chat 侧栏可分页浏览全部会话，但标题过滤与全局搜索如实限定为最近 50 条。旧路由、旧 Sidebar 能力、Skill Expert/Workflow/Prompt/原始配置链路均保留，未新增 `/agents` 或提前实施 UI Phase 1/2。

Phase 0 未通过，不得隐藏当前 Sidebar 项。

### Phase 1：产品契约和非 Agent 新壳层

1. 完成 Agent Product Profile Schema、编辑区和 Exposure Diagnostics；
2. 完成 Product Profile 与 Diagnostics 的空数据、合法 fixture 和排除原因验证；不为历史 Skill 回填或编造 Product Profile；
3. 完成视觉应用与组件契约；
4. 上线首页、任务、知识和五域管理中心的导航与页面归组，但只展示现有 API 已经提供的真实数据并保留旧入口回退；§7.1 WorkContext 目标区块和 §7.5 Execution/Artifact 增强列分别等待迁移 Phase 6、5 的 Flag，不得由前端拼接多个旧 API 提前仿制；
5. Phase 1 一级导航“智能体”一律指向兼容 `/my-skills`；试点 `/agents` 的测试环境、生产白名单和试点用户开放全部属于 UI Phase 2/迁移 Phase 2；
6. 不得在本阶段把全部 Published Skill 直接聚合为普通用户智能体。

Phase 1 第 3 步是第 4 步的硬前置门禁，不得并行倒置：视觉契约未评审通过前，只允许复用现有组件做数据契约和技术验证，不得开发新页面模板或新壳层视觉。

### Phase 2：Agent 产品层（列表已被统一能力中心吸收）

1. Agent Detail/API、Profile 和 Exposure 工程资产继续保留；普通列表由 `/my-skills` 统一能力中心承接；
2. 只有真实业务 Agent 存在时，才用通过 D-05 `AgentExposureContract` 判定的首批 Skill 验证并开放 Catalog/Detail；
3. 通过服务器权威 Feature Flag 按测试环境、用户白名单、试点用户顺序切换 `/agents`；
4. 只有真实 Chat Agent 业务需求出现且 Catalog 稳定时，才实施并灰度 Chat Agent Workspace；
5. 只有真实 Case Agent 业务需求出现时，才实施并灰度 Case Agent 单 Skill 简洁模式；
6. Workflow Agent 验证延期到真实业务需求出现后；当前只保留 Runtime Matrix、Single-Skill Contract 和现有 Workflow 专业入口回归；
7. 非试点和不满足 Product Profile/D-05 `AgentExposureContract` 判定的 Skill 继续停留在现有 Skill/Studio 页面。

**实施状态（2026-07-19）：Catalog/Detail 首个切片已完成，试点激活未完成。** 已新增服务器 Flag 保护的 `/api/v1/agents` 列表/详情、普通 `/agents` 列表/详情页、关系筛选、Viewer 浏览态以及 `/my-skills` 安全回退；Member/Admin 在新目录内仍有明确“我的能力”入口。当前可见筛选只开放全部、我创建的、已安装、全院可用；“已共享”保留为目标规则，等待 shared 发现/安装语义可验证后再公开。所有候选必须先显式启用 Product Profile，再逐项通过既有 D-05 曝光和 Runtime Resolver；未把 Published Skill 直接投影为 Agent。真实试点冻结为 canonical `platform-ppi-table-batch-v1`，其 Profile 仍禁用；一次真实形态 canonical 运行已完成，但临床结果/证据语义、产品与药师签署仍未闭环。当前 Catalog Flag 还是进程级全局开关，尚无用户白名单、试点 cohort、专用指标/告警，因此保持关闭。Chat/Case Agent Workspace、`launch_source=agent` 和 Workflow 仍未进入本切片。

### 迁移 Phase 5/6 后置挂接（不新增 UI Phase）

这不是新增 UI Phase，也不得与 UI Phase 1 并行提前：

1. 迁移 Phase 5 完成后，通过 `feature_execution_view_v1` 把 §7.5 从现有任务 DTO 切换到统一 ExecutionSummary/Artifact 读取；
2. 迁移 Phase 6 完成后，通过 `feature_work_context_v1` 把 §7.1 的目标区块接入 PHI-safe WorkContext；
3. 两个挂接独立灰度、独立回滚；任一 Flag 关闭时回到 Phase 1 的现有数据页面，不影响桌面五入口、移动四导航壳层；
4. 两个迁移挂接完成并验收后，才能进入 UI Phase 3 的导航全量收口。

### Phase 3：专业工作台归组

前置条件完全继承迁移 Phase 7：已开放的真实业务 Agent 稳定运行至少两个发布周期、无权限或版本 P0、首次启动成功率 ≥95% 且有效样本 ≥20、未触发回滚、Product Profile 编辑流程稳定。

1. Skill Studio 保留 Prompt、原始配置、Agent Policy、资源、测试、发布；
2. Workflow/Chart/Eval/Packages/Assets/Release/Sandbox 完整纳入管理目录；
3. 旧 URL 保持有效，统一 Breadcrumb 和 ReturnTo；
4. 人工逐批扩大 Agent 目录，每批 5—10 个；
5. 上述前置条件、使用数据和可达性测试全部通过后，才移除重复的旧 Sidebar 展示并全量切换导航。

### 回滚

- 新导航和各产品层使用服务器权威 Feature Flag；
- 新导航和新 Agent 产品层 Flag 获取失败时使用 `fallback_legacy`，回退现有 `/my-skills`、`/skills/*`、`/skill-runs`、`/library`；
- 存量能力 Flag 按注册表声明的 `last_known_good` 或审计后的安全默认值处理，不得因一次 `/features` 失败静默隐藏入口；安全敏感能力才使用 `disabled`；
- `/agents` 在真实业务 Agent、Product Profile、D-05 `AgentExposureContract` 判定和 Runtime 解析验收完成前不得开放或全量切换；
- 任何越权、孤儿页面、Agent 多 Skill 提交或旧 Expert 能力丢失，立即关闭对应 Flag；
- 回滚只切入口，不删除旧路由或数据。

## 14. 上线验收门禁

### 14.1 能力完整性（P0）

- [ ] `.gitignore` 的根目录 `releases/` 构建产物规则已收窄，不再误匹配前端路由目录；
- [ ] CI 以 ignore-disabled 物理遍历和完整 Git index 分别生成页面集合，按 App Router 规则归一化后满足 `normalize(physicalPages) == normalize(trackedPages) == registryRoutes`，且明确包含 `/releases`；
- [ ] 每个 route key 保留 `sourceFile`，重复 route key 阻断构建；
- [ ] `unclassifiedRoutes=[]` 且 `orphanRegistryEntries=[]`；
- [ ] Route Ledger 集合不一致时测试失败并报告差集，修复只能补正枚举、文件跟踪或 Registry 分类，不能自动删除 Registry 条目；
- [ ] 每个非兼容路由至少能从一个有权页面或管理搜索到达；
- [ ] 兼容/重定向路由有明确 owner 和 fallback；
- [ ] Prompt、原始配置、Agent Policy、Workflow、Chart、Eval、Package、Release、Sandbox、Rule Assets 均有入口；
- [ ] AI 写作、全局搜索、计划执行和知识四视图未丢失；
- [ ] `/chat` 是历史会话 canonical owner，桌面侧栏和移动 Sheet 均可通过分页浏览全部有权会话并继续、重命名和删除；标题搜索在服务端搜索落地前明确限定为最近 50 条；
- [ ] Agent 简洁模式不显示伴随 Skill；
- [ ] 旧 Skill Expert 模式仍可组合运行；
- [ ] Workflow Skill 可编辑、发布、运行并查看 Trace；
- [ ] “创建智能体”只创建 Skill 草稿并复用 Skill 编辑、测试和发布链路；
- [ ] 不存在 Agent Draft/Editor/Version/Publish 平行生命周期；
- [ ] UI Phase 1 不存在普通用户 `/agents` 白名单旁路，智能体导航一律回退 `/my-skills`；
- [ ] §7.1 WorkContext 目标区块和 §7.5 Execution/Artifact 增强列在各自迁移 Flag 关闭时不请求、拼接或伪造目标 DTO。

### 14.2 权限一致性（P0）

- [ ] Viewer/Member/Admin 的菜单与 Route Guard 一致；
- [ ] Chat-first 只进入 Chat Shell；
- [ ] Department Head 看得到审批入口但不获得 Agent 分发权；
- [ ] Clinical Reviewer 看得到职责入口，授权/撤销有原因和审计；
- [ ] 非 Admin 不看到管理目录；
- [ ] 直接访问无权路由得到明确拒绝或安全跳转；
- [ ] 后端仍独立校验全部权限；
- [ ] 前端 Registry 缺项或被篡改不改变后端授权结果；
- [ ] Capability ID parity test 只校验入口与策略映射，不共享权限判定代码；
- [ ] 每个 Feature Flag 都有明确失败策略；`/features` 超时测试证明新入口安全回退、存量入口不被静默删除、安全敏感能力保持关闭。

### 14.3 体验连续性（P1）

- [ ] 首次用户能在 3 次交互内找到并启动一个可用 Agent；
- [ ] 运行后能在任务中心找到进度、结果、证据和产物；
- [ ] 安装后能回到智能体并开始使用；
- [ ] “可使用”与“应用广场”按当前用户计算后结果互斥；`install_required=true` 表示该用户需装且未装，安装成功并重新解析后变为 `false`；
- [ ] 同一结果列表按 `agent_key=skill_id` 去重，不同筛选允许真实重叠；
- [ ] 草稿、未发布或不通过 D-05 `AgentExposureContract` 判定的 Skill 不进入普通 Agent 目录；
- [ ] Viewer 卡片使用 `browse_only` 状态，以“查看详情”为主操作，不显示可启动假象；
- [ ] 筛选、页码和滚动位置返回后保留；
- [ ] 页面、Agent 条目、历史内容、运行和业务结果五层状态分别有触发与展示测试；
- [ ] 普通用户移动端关键流程可完成；Admin 移动端覆盖已声明的目录、状态、审批和紧急处置范围；
- [ ] 键盘、焦点、读屏和对比度通过专项检查。

### 14.4 文案和真实性（P1）

- [ ] “智能体/Skill/任务/计划/产物”用词符合受众；
- [ ] Viewer 统一为“只读用户”；
- [ ] 外部 Tenant 显示为“API 调用方”；
- [ ] 搜索范围文案与真实实现一致：最近 50 条对话标题、文件名、能力名称/代码/标识/简介/标签/已发布业务意图可搜索；更早会话和正文不可搜索；
- [ ] 执行状态和业务结果分列；
- [ ] 没有伪通知、伪监控、伪实时状态；管理首页没有后端聚合契约时只展示系统状态入口，不拼接健康结论。

### 14.5 视觉一致性（P1）

- [ ] 新页面复用现有 Design Tokens 和 `components/ui`，没有无依据的新视觉体系；
- [ ] 六类页面模板、字体层级、间距、密度、栏宽和 Drawer/Sheet 尺寸已冻结；
- [ ] 运行状态和业务结果的颜色、图标、文案映射唯一且不只依赖颜色；
- [ ] 强制浅色主题、200% 缩放和三个响应式区间通过代表页面检查；暗色只做 Token readiness 审计，不把当前不可开启的主题写成体验验收；
- [ ] `--sp-*` 与 Tailwind 间距采用一种统一策略，新增页面不继续扩散无规范的任意像素值；
- [ ] 首页和管理首页通过信息层级评审：只有一个主行动区，最近内容使用紧凑列表，五域卡片之外没有第二层同质卡片墙；
- [ ] 专业工作台信息完整，视觉分层没有隐藏 Prompt、原始配置、Workflow、证据或诊断能力。

## 15. 当前路由能力归属表

| 当前路由 | 新主归属 | 可见对象 | 处理方式 |
|---|---|---|---|
| `/` | 首页 | 所有标准用户 | Phase 1 只重组现有数据和入口；迁移 Phase 6 的 `feature_work_context_v1` 开启后再接入完整 WorkContext 目标区块 |
| `/login` | 身份入口 | 未登录 | 保留 |
| `/settings` | 个人菜单 | 所有用户 | 保留 |
| `/chat`, `/chat/[sessionId]` | 对话 / Chat Shell（历史会话 canonical owner） | 有 Chat 权限 | 桌面 Sidebar“对话”进入工作区，顶部“新建对话”直接创建会话；Chat Shell 的会话侧栏和移动 Sheet 通过分页浏览全部历史，标题过滤和全局搜索暂限最近 50 条，首页只做辅助入口 |
| `/search` | 顶部全局搜索 | 有搜索权限 | 保留，诚实说明范围 |
| `/writing` | 兼容入口 | Member+ | 重定向 `/my-skills?presentation=skill&q=写作`，无主动入口 |
| `/my-skills` | 统一能力中心 | Viewer/Member/Admin | Agent/Skill 唯一列表 owner，支持 presentation/relation/search/category/page URL 状态 |
| `/agents` | 智能体筛选兼容入口 | Viewer/Member/Admin | 重定向 `/my-skills?presentation=agent`，不维护第二套列表 |
| `/market` | 智能体 > 应用广场 | Member+ | 保留安装流程 |
| `/general-tasks` | 智能体 > 可使用（通用文本） | Member+ + `general_engine` | Phase 1 保留现有通用任务启动器；Phase 2 仅在通用 Skill 逐个通过 Product Profile、D-05 判定和启动 parity 后，旧 URL 才可重定向到带“通用文本”筛选的 `/agents`；回滚仍返回本页 |
| `/skill-runs`, `/skill-runs/[runId]` | 任务 > 运行记录 | 按现有权限 | 主入口保留；迁移 Phase 5 的 `feature_execution_view_v1` 开启后再接入统一状态、证据和产物增强字段 |
| `/scheduled-tasks`, `/scheduled-tasks/[taskId]` | 任务 > 计划执行 | Member+ + Flag | 保留 |
| `/skill-run/[skillId]` | 智能体兼容入口 | 按现有权限 | 收敛到 Agent/Skill Run |
| `/skills/[skillId]` | 智能体详情/管理深链 | 按现有权限 | 保留技术详情 |
| `/skills/[skillId]/chat` | Agent Chat/兼容入口 | 按现有权限 | 复用 |
| `/skills/[skillId]/run` | Expert 专业模式 | 按现有权限 | 保留组合运行 |
| `/skills/[skillId]/case` | Expert 病例模式 | 按现有权限 | 保留组合运行 |
| `/skills/[skillId]/workspace` | Expert 工作台 | 按现有权限 | 保留 |
| `/skills/[skillId]/edit` | 管理中心 > 智能体与发布 | Admin/现有编辑者 | 保留 |
| `/reviews`, `/reviews/new`, `/reviews/batch`, `/reviews/[runId]` | 任务兼容入口 | 按现有权限 | 保留重定向/兼容 |
| `/library` | 知识 | 按现有权限 | 主入口保留四视图 |
| `/kb-submissions` | 知识 > 提交/审批 | Member/Department Head | 必须增加可见入口 |
| `/users`, `/departments` | 管理 > 人员与权限 | Admin | 保留并补 Clinical Reviewer |
| `/skills` | 管理 > 智能体与发布 | Admin | 保留 |
| `/skill-studio`, `/skill-studio/ai-create` | 智能体创建/管理 | Member+/Admin | “创建智能体”创建 Skill 草稿；按角色显示产品入口或专业管理入口 |
| `/skill-studio/prompt`, `/skill-studio/prompt/[skillId]` | 管理 > 智能体与发布 | Admin/维护者 | 保留 Prompt/原始配置 |
| `/skill-studio/flow`, `/skill-studio/flow/[skillId]` | 管理 > 智能体与发布 | Admin/维护者 | 保留多能力编排 |
| `/skill-studio/chart`, `/skill-studio/chart/[skillId]` | 管理 > 智能体与发布 | Admin/维护者 | 保留临床方法工作台 |
| `/skill-studio/eval/[skillId]` | 管理 > 智能体与发布 | Admin/维护者 | 保留评测 |
| `/skill-studio/eval/[skillId]/benchmark` | 管理 > 智能体与发布 | Admin/维护者 | 保留 Benchmark |
| `/skill-studio/eval/[skillId]/iterations/[iterationId]` | 管理 > 智能体与发布 | Admin/维护者 | 保留 Iteration |
| `/skill-packages`, `/skill-packages/[packageId]` | 管理 > 智能体与发布 | Admin | 必须进入完整目录 |
| `/skill-assets` | 管理 > 智能体与发布 | Admin | 保留 |
| `/skill-platform/capabilities` | 管理 > 智能体与发布 | Admin | 修正 Sidebar 角色冲突 |
| `/skills/type-registry` | 管理 > 智能体与发布 | Admin | 必须进入完整目录 |
| `/skills/capability-catalog` | 管理 > 智能体与发布 | Admin | 必须进入完整目录 |
| `/skills/nl-author` | 管理 > 智能体与发布 | Admin | 标记遗留但可达 |
| `/admin-market` | 管理 > 智能体与发布 | Admin | 保留 |
| `/releases` | 管理 > 智能体与发布 | Admin | 页面已存在；当前管理目录入口缺失，必须补齐 |
| `/sandbox` | 管理 > 智能体与发布 | Admin | 当前目录缺失，必须补齐 |
| `/sandbox-settings` | 管理 > 智能体与发布 | Admin | 保留构建/镜像能力 |
| `/kb` | 管理 > 知识与规则 | Admin | 保留 |
| `/document-distillation`, `/document-distillation/documents/[documentId]` | 管理 > 知识与规则 | Admin/明确职责 | 保留全生命周期 |
| `/rule-assets` | 知识 > 规则工作台；Admin 同时从管理中心进入 | Member owner/Clinical Reviewer/Admin | 当前目录、职责入口和守卫需按后端真实权限对齐 |
| `/admin-settings` | 管理 > 平台与集成 | Admin | 保留全部设置 Tab |
| `/platform-config` | 管理中心首页 | Admin | 改为完整目录 |
| `/platform-config/branding` | 管理 > 平台与集成 | Admin | 保留 |
| `/external-apis` | 管理 > 平台与集成 | Admin | 保留 |
| `/external-tenants` | 管理 > 平台与集成 | Admin | 展示名改“API 调用方” |
| `/nanobot-config` | 管理 > 平台与集成 | Admin | 保留 |
| `/audits` | 管理 > 运维与审计 | Admin | 保留 |
| `/platform-config/runtime-diagnostics` | 管理 > 运维与审计 | Admin | 保留只读诊断 |
| `/platform-config/api-readiness` | 管理 > 运维与审计 | Admin | 保留只读状态 |
| `/platform-config/offline-delivery` | 管理 > 运维与审计 | Admin | 保留只读回执 |
| `/status/skill-runs-maintenance` | 管理 > 运维与审计/系统状态 | 按现有规则 | 保留维护页 |

## 16. 历史实施缺口与后续优化

**状态：** 下列 P0 已在 Phase 0 关闭，结论见 §13 Phase 0 实施状态；保留清单仅用于防止后续回归。P1 是不阻断本轮 UI/UX 核心完成的体验优化队列。

### P0（已关闭，继续回归）

1. **管理目录不完整。** 当前 `ADMIN_ITEMS` 未覆盖 Release、Sandbox、Rule Assets、Skill Packages、类型治理等完整能力；不能直接用它作为新管理中心数据源。
2. **路由守卫与导航来源不统一。** `ADMIN_ROUTES`、Sidebar 和各页面自有 Guard 分散维护，已经出现能力矩阵等潜在角色冲突；`/rule-assets` 又是 Member+、Owner scope、Clinical Reviewer 签署的混合权限，不能按目录名粗暴归为 Admin-only。
3. **Clinical Reviewer UI 缺失。** 后端用户响应和授权接口已经支持，但前端 `UserItem/CreateUserPayload/UpdateUserPayload` 与用户页未完整展示。
4. **职责入口被隐藏。** `/kb-submissions` 明确存在却在 Sidebar 中故意隐藏，违反能力可达性要求。
5. **Agent 与 Expert 边界必须写入组件契约。** 不能只靠文案约定不删组合运行。

### P1（非阻断优化）

1. Viewer 文案混用“访客/只读”；
2. 管理首页卡片缺少部分说明，分类过于扁平；
3. 资料库桌面三栏在窄宽度下比例失衡，分页文字可能挤压；
4. 搜索快捷面板没有管理能力搜索；
5. 首页管理快捷入口和完整管理目录界限不清；
6. 计划创建表单的重叠执行策略只在详情说明，创建时不够透明；
7. 专业运行页组合能力数量大，需要搜索、分类和已选摘要，不能只靠长列表。

## 17. 最终判断

这次 UI/UX 改造有必要，但必要的是“信息架构重组和产品语义升级”，不是重写现有 Runtime 页面。

目标实施范围：

- 做桌面五入口、移动四导航壳层；
- 做完整管理中心；
- 做统一能力中心、Agent 详情和同一 Skill 启动链；
- 复用现有 Chat、Run、Library、Studio、Workflow 和治理页面；
- 用前端 Product Capability Registry、后端独立鉴权和路由可达性测试保证零能力丢失；
- 用现有 Design Tokens 和组件体系形成下位视觉应用规范，不另建一套视觉系统。

不推荐：

- 先删旧导航再慢慢补入口；
- 为了界面统一重写已有专业编辑器；
- 把单 Skill Agent 约束扩散到 Expert 模式；
- 在 Product Profile、D-05 `AgentExposureContract` 判定和试点验证前全量切换 `/agents`；
- 为了让筛选互斥而隐藏 Agent 的真实安装关系或分发范围；
- 新建 Organization/Workspace/Membership；
- 新建一套与 Skill 平行的 Agent 生命周期。

本文是 `architecture-decisions.md` 之下的 UI/UX Canonical Supplement，不得覆盖 Agent/Skill、权限、Runtime 和迁移决策。Phase 0 可以在本文门禁下启动；全量切换导航则必须同时满足第 14 节 P0 门禁和迁移 Phase 7 前置条件：已开放的真实业务 Agent 稳定运行至少两个发布周期、无权限或版本 P0、首次启动成功率 ≥95% 且有效样本 ≥20、未触发回滚、Product Profile 编辑流程稳定。当前没有真实 Agent 产品需求时 `/agents` 保持关闭，不影响 Phase 1 的非 Agent UI/UX 重构。
