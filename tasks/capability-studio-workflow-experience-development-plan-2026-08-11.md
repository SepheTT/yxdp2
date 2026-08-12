# 能力中心、创作中心与 Workflow 运行体验统一开发计划

> 状态：`READY，可进入开发`（Claude 最终 `APPROVE` + Codex 独立 `READY`；尚未授权修改生产代码）
> 日期：2026-08-11
> 基线：`main == origin/main == 6bf4c83706a2ff0360faa1c1a7894fca60c7ba09`（计划取证开始时）
> 计划性质：只规划，不授权修改生产代码、数据库或运行状态
> 目标页面：`/my-skills`、`/skill-studio`、`/skills/[skillId]/run`、`/skill-runs/[runId]`

## 1. 唯一目标与完成条件

### 1.1 唯一目标

把当前已经存在的 Skill、Workflow V2、统一运行和事件底座，收敛成普通成员真正可用的一条产品闭环：

1. 在 `/my-skills` 看到当前账户有权使用或管理的 Skill 与 Workflow，包括自己的未发布草稿；
2. 在 `/skill-studio` 以同一级入口创建 Skill、创建 Workflow、导入为个人草稿；
3. 创建或导入后的个人对象能够继续编辑，不会被重定向到管理员专属页面；
4. 已发布 Workflow 作为独立工作能力运行，不要求用户理解它是否串联了 Skill；
5. 运行结果按实际输出类型组合展示，执行记录用连续文字说明“执行了什么、结果怎样”，不向普通运行者暴露原始技术日志。

### 1.2 可测完成条件

以下条件必须全部成立，才可判定本计划实施完成：

- `member` 能直接进入 `/skill-studio`，并完成“创建 Workflow → 生成个人草稿 → 打开可访问的 Workflow V2 编辑器 → 刷新后草稿仍在”的真实浏览器流程；
- `member` 能从本地文件、受支持网址或仓库导入，确认后只生成 `owner_user_id=本人`、`visibility_scope=user`、`skills.status=draft`、`skill_versions.is_published=0` 的个人草稿；不得创建已发布市场条目，不得自动发布，不得获得系统可见性；
- `/my-skills` 的 `全部 / Skill / Workflow` 三类计数与同一权限规则下的数据库事实一致，每个 `skill_id` 只出现一次；本人草稿可见但不可运行，已有发布版本且同时存在新草稿时显示“已发布 · 有未发布更改”，运行仍固定使用发布版本；
- 已发布 `general_workflow_v2` 能从 `/my-skills` 进入 `/skills/[skillId]/run`，输入字段来自 Workflow 开始节点的真实 schema，结果来自该次运行的真实输出；
- 现有 `general_workflow_v1` 与 `workflow_v1` 仍按各自已存格式进入原编辑器/运行链，不被误送进 V2；本任务不新增 V1 创建入口；
- 普通运行者的执行记录只读取业务安全投影，不包含命令、文件系统路径、完整参数、原始 payload、模型思维内容或内部异常；
- 管理员或能力作者只有在同时拥有该次运行的读取权限时，才可看到“技术详情”入口；普通运行者不可见且直接请求技术事件得到 `403`；
- 1280×800 与 1440×900 下完成视觉验收：沿用现有平台 Header、Main、Card、Button、Badge、颜色与间距体系，无横向溢出，不引入另一套 UI 语言；
- 既有 case-review、Chart-QC、专用结果组件、市场治理、发布门禁和 Workflow V2 运行语义无回归；
- 计划列出的单元、DOM、E2E 和真实本地运行验收全部通过，并保留可复核证据。

## 2. 已冻结的产品决策

### 2.1 信息架构

| 页面 | 唯一职责 | 明确不承担 |
|---|---|---|
| `/my-skills` | 当前账户的能力目录；浏览、筛选、运行、继续编辑自己的对象 | 创建流程细节、平台治理、完整后台管理 |
| `/skill-studio` | 开始或继续创作；三个同级主入口 + 本人的最近工作 | 再维护一套“我的能力”全量列表、临床方法特例、市场/治理入口堆叠 |
| `/skills/[skillId]/run` | 工作区：填写输入、发起运行、查看动态结果 | 展示原始执行拓扑或固定格式的 Workflow 结果 |
| `/skill-runs/[runId]` | 同一运行体验的可恢复详情；结果与执行记录两个视图 | 单独的“运行信息”页签、默认展开原始数据 |
| 现有管理页面 | 系统能力、市场、发布、类型、诊断和平台配置治理 | 普通成员的个人创作主流程 |

### 2.2 页面定稿约束

#### `/my-skills`

- 标题仍为“我的能力”（viewer 为“可用能力”）；
- 主类型切换只保留 `全部 / Skill / Workflow`；Agent 仍可作为展示元数据或标签存在，但不再与 Skill/Workflow 竞争顶级能力类型；
- 不增加“推荐工作流”区域；
- 右上角“进入创作中心”沿用当前平台按钮体系；
- 管理员可从独立的管理菜单进入治理页面，普通成员不看到平台管理入口；
- 卡片根据事实只显示可执行动作：`运行`、`继续编辑`、`查看导入报告`、`安装/卸载` 等，不对草稿展示可运行假象。

#### `/skill-studio`

- 首屏只有三个同级主入口：`新建 Skill`、`新建 Workflow`、`导入能力`；
- 移除普通创作流中的“临床结构化 Method”“新建流程”“Prompt 手工创建”“管理已有”“流程与维护”等并列入口；
- 下方只显示当前用户自己的最近工作，最多 6 条；全量管理回到 `/my-skills`；
- 普通成员和管理员均可进入；viewer 不可进入；
- `新建 Skill` 与 `新建 Workflow` 复用通用对话式创作入口，Workflow 应用后进入 V2 编辑器；
- 不重画 Workflow 编辑器，不在本任务内改造画布交互。

#### 运行体验

- 页面只提供两个用户视图：`工作区` 与 `执行记录`；
- 工作区负责输入和结果，执行记录负责按时间顺序显示业务文字；两者共享同一次 run，不复制状态；
- 结果区采用模块组合，不为所有 Workflow 规定同一套结果字段；
- 执行记录不展示右侧节点树、流程图或强制步骤卡片；复杂 Workflow 仍是可滚动、可增量恢复的文字记录；
- 运行编号、版本、开始/结束时间、耗时等作为紧凑元信息，不再形成独立“运行信息”区域；
- 技术详情仅对授权的管理员/能力作者折叠显示，默认关闭。

### 2.3 Workflow 的产品与数据边界

- Workflow 是独立能力类型，不是“Skill 的一个推荐组合”；用户不需要知道它内部是否调用 Skill、知识、模型或外部操作；
- 数据层不新建 `workflows` 主表。现有事实已经以 `skills` + `skill_versions.runtime_mode=workflow` + `compiled_dsl_json.format=general_workflow_v2` 表示 Workflow；
- 新代码只增加统一投影与路由，不复制版本、发布、运行、审计和权限体系；
- `general_workflow_v2` 关闭或状态未知时必须隐藏/阻断 V2 创建和运行，绝不降级到 V1。

## 3. 当前事实与问题链

### 3.1 代码事实

| 事实 | 当前证据 | 产生的问题 |
|---|---|---|
| 能力目录 DTO 只有 `presentation=agent|skill` | `backend/app/schemas/capability_library.py:8-9,48-68` | Workflow 被投影为 Skill，无法形成顶级类型 |
| 能力目录只查询 `skills.status='published'` | `backend/app/services/capability_library_service.py:77-112` | 本人草稿、导入草稿和有未发布修改的对象不可见 |
| 前端读取和筛选仍围绕 presentation | `frontend/src/components/capabilities/CapabilityLibraryPage.tsx:362-385` | UI 无法显示 `全部 / Skill / Workflow` |
| 创作中心仍包含特例、管理区，以及一份与 `/my-skills` 职责重复的分页全量列表 | `frontend/src/app/(admin)/skill-studio/page.tsx:35-47,385-415,454-618,855-968` | 创建与管理混在同一层级，成员主路径复杂 |
| 最近工作卡片被 `isAdmin` 限制 | `frontend/src/app/(admin)/skill-studio/page.tsx:385-413` | 普通成员创建后无法从创作中心继续 |
| `/skill-studio`、Prompt/Flow 编辑路由仍多为 admin audience | `frontend/src/lib/product-capability-registry.json:622-735` | 成员能创建草稿，却可能在应用后被 AuthGuard 弹回首页 |
| AuthGuard 真实执行 registry audience | `frontend/src/lib/auth-context.tsx:262-307` | 只改按钮文案不能修复权限闭环 |
| Workflow V2 Studio API 已是 member + owner ACL | `backend/app/api/v1/workflow_v2_studio.py:73-145,203-330` | 可复用后端，无需另建成员 Workflow API |
| Skill 版本创建、编译、验证、发布已是 member + `_require_skill_authoring_access` | `backend/app/api/v1/skills.py:3188-3289` | 核心作者权限已存在，主要缺口在产品路由和安全编辑入口 |
| 本地 package 导入/物化已是 member | `backend/app/api/v1/skills.py:572-619` | 可作为“个人草稿导入”的主底座 |
| 本地物化强制 owner=user、visibility=user，并拒绝成员开启网络 | `backend/app/services/local_skill_package_service.py:461-559` | 安全基础可复用 |
| Markdown/URL 旧入口是 admin，URL GitHub 分支明确 `auto_publish=True` | `backend/app/api/v1/skills.py:665-709,3485-3566` | 不能通过简单放宽角色实现成员导入 |
| GitHub 导入的 `import_skill_from_github` 是耦合网络获取、市场 listing 查重/刷新和 auto-publish 的单体三阶段流程 | `backend/app/services/github_import_service.py:942-1060` | 当前没有可让个人 package stage 直接复用的无副作用 remote fetch helper，PR2 必须先拆边界 |
| URL 回退导入只校验初始 URL，随后以 `follow_redirects=True` 自动跟随 | `backend/app/api/v1/skills.py:3440-3482,3574-3580` | 现有实现不能证明逐跳 SSRF 安全，成员可达的新入口必须新增逐跳校验 |
| 编辑导航现有顺序为 Workflow → Chart/临床工作台 → Prompt | `frontend/src/lib/skill-studio-navigation.ts:93-140` | 新 editor contract 若只区分 Skill/Workflow 会破坏既有 Chart/临床编辑入口 |
| Workflow V2 节点事件已持久化 node started/finished/retry | `backend/app/services/general_workflow_v2_runtime.py:438-459,481-596` | 不缺日志数据，缺业务化投影 |
| `/skill-runs/{runId}/progress` 已去掉 payload/detail | `backend/app/services/skill_run_router_service.py:1867-2097` | 应扩展并复用，不应新建第二套日志系统 |
| 统一运行页和详情页仍请求原始 `/events` | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:864-899`；`frontend/src/components/skill-run/SkillRunDetailPage.tsx:868-916` | 普通 UI 仍拿到技术事件并与结果混排 |
| 结果组件已覆盖文本、结构化结果、证据、产物、表格和 Chart-QC | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:1488-1539,2385-2499` | 应抽取组合渲染，不能另造固定 Workflow 结果 schema |
| `general_run_events` 已有稳定 `(run_id, seq)` 唯一索引 | `backend/app/core/database_pg.py:2193-2206` | 无需新表或新事件序列 |

### 3.2 当前运行与数据清单（2026-08-11 本地只读取证）

- 本地后端、前端、PostgreSQL、Redis、Qdrant、OCR 与 worker 均健康；
- 当前 flags：`skill_studio=true`、`general_engine=true`、`general_workflow_v2=true`、`product_registry_v1=true`、`execution_view_v1=false`；
- 当前 `default` 账户为 admin，仅用于读取现场；角色验收必须另用真实/测试 `member` 与 `viewer`；
- 数据库中 Workflow 版本事实为：`general_workflow_v2` 草稿 4 个、发布 9 个；另有发布的 `general_workflow_v1` 3 个和 `workflow_v1` 2 个；
- `default` 账户拥有 Workflow 能力 10 个，其中 draft 4、published 6；当前 capability library 仍全部返回 `presentation=skill`；
- `default` 账户全部 Skill 容器状态统计为 draft 5、published 12、archived 0，证明“我的能力”必须处理本人草稿而非只列发布对象。

这些数量是开发前基线，不作为硬编码测试数据。验收应动态按权限查询并与投影结果对账。

## 4. Skill 创建协议所要求的能力路由

### 4.1 场景清单

| 场景 | 真实用户动作 | 现有能力 | 本计划路由 |
|---|---|---|---|
| 创建普通 Skill | 用自然语言描述要完成的工作 | General Authoring session/candidate/apply；Skill version runtime | 复用 `/general-authoring/*`，应用为个人未发布 Skill |
| 创建 Workflow | 用自然语言描述完整工作流程，再可视化调整 | General Authoring Workflow V2 candidate/apply；Workflow V2 Studio | 复用，不创建新 runtime |
| 本地导入 | 上传 SKILL.md、ZIP 或目录 | local package stage + materialize | 复用并接入独立导入页 |
| URL/仓库导入 | 粘贴受支持 URL/GitHub 路径 | 旧 admin URL/GitHub importer；package service | 从旧单体 importer 拆出无副作用获取/解析边界，再新增“远程只暂存”适配层；禁止调用 auto-publish/listing 编排 |
| 导入 Workflow V2 | 导入平台支持的 Workflow V2 package | Workflow V2 validator/apply；content deployment parser | 复用验证与草稿应用，拒绝不受支持格式；不得走激活/发布部署路径 |
| 运行 Workflow | 填写 Workflow 开始节点输入并运行 | SkillRunConfig V2；general_workflow_v2 runtime | 复用统一 Skill run 路由 |
| 查看执行记录 | 了解正在做什么、完成了什么 | general/review events；progress projection | 扩展 progress 业务投影，不新建事件存储 |
| 查看结果 | 阅读文本、表格、证据、产物或专用报告 | 现有 run detail + 多类结果组件 | 抽取组合 renderer，不改变运行结果契约 |

### 4.2 明确的能力缺口

当前平台没有以下可直接复用的完整能力，实施时必须补齐，但不得扩展成通用平台工程：

1. **账户能力投影缺口**：没有同时覆盖本人草稿、发布版本、安装/共享/系统能力，并把 Workflow 作为独立类型的 DTO；
2. **远程个人草稿导入缺口**：旧 URL/GitHub 路径与管理员市场导入、自动发布耦合；
3. **成员应用后路由缺口**：Skill/Workflow 草稿的默认 editor URL 与产品 registry 权限不一致；
4. **Workflow 业务事件文案缺口**：V2 事件有技术字段，但多数没有 `display_title/display_summary`；
5. **技术事件授权缺口**：原始 `/events` 目前按 run 读取权限开放，没有再限制为管理员/能力作者。

## 5. 目标数据与 API 契约

### 5.1 账户能力投影

在现有 `/capability-library` 上做向后兼容扩展，不新建平行“Workflow Library”接口。

#### 请求

- 新增 `kind=all|skill|workflow`；新 UI 只使用该参数；
- 保留现有 `presentation=all|agent|skill` 一个兼容周期，旧调用和旧 E2E 不立即失效；
- 保留 `relation=all|created|installed|system|shared`；
- 新增 `lifecycle=active|draft|published|archived`，默认 `active`：包含本人 draft/published、本人“已发布且有未发布更改”，以及授权的可用 published；不默认显示 archived；
- `page/page_size/query/category` 语义保持不变。

#### 单条响应（在现有字段上增量增加）

```json
{
  "skill_id": "...",
  "ability_kind": "skill | workflow",
  "presentation": "agent | skill",
  "display": {},
  "relations": {},
  "availability": {
    "can_browse": true,
    "can_launch": false,
    "reason": "draft_not_published"
  },
  "lifecycle": {
    "status": "draft | published | archived",
    "has_published_version": false,
    "has_unpublished_changes": true,
    "editable_version_id": "...",
    "runnable_version_id": null,
    "can_edit": true,
    "can_share": true,
    "can_archive": true,
    "can_delete": true,
    "can_uninstall": false
  },
  "authoring": {
    "editor_kind": "conversation | workflow_v2 | workflow_legacy | chart_studio | package_report | none",
    "editor_url": null,
    "blocked_reason": null
  },
  "launch_contract": {},
  "resolved_version_id": null
}
```

#### 关键语义

- 一条能力只对应一个 `skill_id`；不按版本生成多张卡；
- `runnable_version_id` 只来自权限解析后的有效发布版本；`editable_version_id` 只来自本人可编辑的最新未发布版本；两者不可互相代替；
- Skill 已发布且另有未发布版本时：`status=published`、`has_unpublished_changes=true`，运行发布版本、编辑草稿版本；
- 新草稿：`can_launch=false`、`reason=draft_not_published`，不得伪造空 launch contract；
- 安装、system、shared 关系只允许带入可用 published 对象；其他人的 draft 永远不可见；
- archived 只有 owner/admin 在明确 `lifecycle=archived` 时可见；
- Agent Product Profile 继续决定 `presentation`，但不决定 `ability_kind`。
- `editor_kind` 是后端给出的编辑器类别，不等于前端可自行拼接 URL；`editor_url` 必须同时满足当前角色和资源 ACL，不可访问时为 `null` 并给出稳定 `blocked_reason`；
- Workflow 编辑类别由 `editable_version_id` 指向版本的 `compiled_dsl_json.format` 决定：`general_workflow_v2 → workflow_v2`，`general_workflow_v1/workflow_v1 → workflow_legacy`；混合版本历史不得用 runnable version 或列表第一项替代 editable version；`editor_url` 必须带精确 `version_id`，并交给现有 format dispatcher fail closed；
- 既有 Chart/临床方法分类信号必须保留为 `chart_studio`。它只服务现有管理员上下文入口，不重新出现在 Studio 首页，也不因此向 member 开放 admin-only 临床工作台；
- member 新建的普通 Skill 使用 `conversation`，Workflow V2 使用 `workflow_v2`；成员导入路径继续拒绝 `medical_strict`，因此不会制造“本人可编辑但只有 admin 编辑器”的新 Chart 草稿。

#### 卡片动作真值

- `运行`：仅当 `availability.can_launch=true` 且 `runnable_version_id` 非空；
- `继续编辑`：仅当 `lifecycle.can_edit=true` 且 `authoring.editor_url` 非空；前端不得根据 kind 自行补 URL；
- `查看导入报告`：仅当 `editor_kind=package_report` 且存在 owner-scoped report URL；
- `安装/卸载/分享/归档/删除`：继续服从现有 lifecycle/impact API，不因新增 kind 自动放宽；
- `can_edit=true` 但当前角色没有安全 editor URL 时不显示伪入口，显示稳定原因；这不允许新建流程产生该状态，需由创建/导入验收阻断。

#### `ability_kind` 唯一后端派生规则

按以下顺序在一个共享 helper 中派生，前端不得再用 `skill_category` 猜测：

1. `skills.skill_kind == 'workflow'` → `workflow`；
2. 否则，选定的 editable/runnable version 任一 `runtime_mode == 'workflow'` → `workflow`；
3. 否则，兼容历史行：`skills.skill_category == 'workflow'` → `workflow`；
4. 其余 → `skill`。

当同一 Skill 的版本事实互相冲突时仍按上面规则展示 Workflow，并记录结构化诊断日志；本任务不自动迁移或重写历史数据。

### 5.2 最近工作投影

- 不在 Studio 前端下载全量 Skill 后自行筛选；
- 在 capability library 增加 `relation=created&sort=updated_at&page_size=6` 的受权用法，或增加语义等价的轻量查询参数；
- 只返回当前用户可编辑对象；管理员也只看到“自己最近工作”，不把所有系统 Skill 当作个人最近工作；
- 每条返回 `ability_kind`、状态、更新时间、`editor_kind` 和目标版本 ID；
- 无最近工作时整段隐藏，不增加空白占位大卡。

### 5.3 个人草稿导入

#### UI 与状态机

新建 `/skill-studio/import`，member/admin 可访问：

1. `选择来源`：本地文件/ZIP/目录，或受支持 URL/仓库；
2. `检测中`：创建 owner-scoped `skill_packages` 暂存对象；
3. `待确认`：展示名称、识别类型（Skill/Workflow）、runtime、文件数、兼容性、风险/缺失项；
4. `物化中`：用户点击“导入为个人草稿”；
5. `完成`：返回能力 ID、草稿版本 ID，并给出“继续编辑”或“查看导入报告”；
6. `不兼容`：保留暂存报告，不创建 Skill；用户可替换来源重试。

#### 后端

- 本地来源继续调用 `/skills/packages/import-local` 与 `/skills/packages/{id}/materialize`；
- 新增 member-safe `POST /skills/packages/import-remote`（JSON `{url}`）只负责下载、扫描、标准化、写入当前用户 package；
- 现状没有完整的无副作用远程适配层：PR2 必须先从 GitHub 单体导入流程中抽取纯获取/解析边界，再由旧 admin 导入与新个人 package stage 分别组合；个人路径不得调用 listing、refresh、publish 或旧 `auto_publish=True` 编排；
- 新边界定义为 `fetch_remote_skill_package(source_url, *, limits, redirect_policy) -> RemotePackageBundle`（名称可按仓库规范调整）：输入只含来源和安全限制，输出只含 canonical source ref、resolved commit/ref、文件清单/内容、manifest 与兼容性原始事实；函数不接收数据库连接，不写 Skill、Version、Package、Listing，不发布；
- `RemotePackageBundle` 再交给 owner-scoped stage 服务落 `skill_packages`；旧 `import_skill_from_github` 改为调用同一纯边界后继续原有 listing/auto-publish 编排，保证旧 admin 语义不变；
- 逐跳 SSRF 校验是 PR2 新增能力，不是现有 `_check_url_safety` 已经具备的能力。HTTP 客户端禁止自动跟随 redirect；最多跟随 5 跳，每个 `Location` 都重新执行 `https`、固定来源 allowlist、host、DNS/IP 检查，拒绝 private/loopback/link-local/reserved/multicast、非 allowlist 跨域和超限链；
- 拒绝 URL userinfo/嵌入凭据和超长 URL；相对 `Location` 先规范化再校验。响应必须流式读取，在传输过程中执行单文件、总字节数、文件数和解压后总量限制；目录/压缩包继续经过现有 path traversal、symlink 和 bundle root 检查，不能下载完再判断超限；
- Skill package 复用 `materialize_local_skill_package`；
- `general_workflow_v2` package 复用 Workflow V2 normalizer/validator 和“应用为未发布个人草稿”服务；不得调用 content deployment 的激活/发布分支；
- 未识别或不兼容格式停留在 package 层，不创建空 Skill；
- 非管理员的 network-enabled agent policy、system visibility、外部连接密钥或未注册 external operation 一律拒绝或剥离并明确报告，不能静默放行；
- 成功物化必须在一个事务内写入 Skill、Version、package materialization receipt；失败回滚，不留下半成品 Skill；
- materialize 保持现有幂等：已物化 package 返回同一 `skill_id/version_id`；
- 远程暂存先在事务外完成受限获取并把仓库 ref 解析到 commit SHA；随后以 `owner_user_id + source_type + canonical_source_ref` 开短事务、加 advisory lock、复查已有非失败 package 后才写 package/持久文件 receipt，避免网络重试/双击生成重复对象，也不得在网络等待期间持有数据库锁；
- 不新增市场 listing；个人后续发布仍走现有发布门禁，而不是导入路径。

### 5.4 成员创作与编辑路由

#### 产品 registry

| 路由 | viewer | member | admin | 说明 |
|---|---:|---:|---:|---|
| `/my-skills` | 读授权发布能力 | 读授权能力 + 本人草稿 | 读授权能力 + 本人草稿 | 管理员治理其他对象仍走独立管理页面；这里不泄露其他用户草稿 |
| `/skill-studio` | 否 | 是 | 是 | 创作首页 |
| `/skill-studio/ai-create` | 否 | 是 | 是 | 已满足 |
| `/skill-studio/import` | 否 | 是 | 是 | 新增 |
| `/skill-studio/flow/[skillId]` | 否 | owner | admin | Workflow V2 owner ACL；registry 只做角色门，后端做资源门 |
| `/skill-studio/prompt/**` | 否 | 否 | 是 | 本任务不把含管理员功能的原始 Prompt 工作台整体开放给成员 |
| 管理/市场/诊断/类型/发布页面 | 否 | 否或按既有策略 | 是 | 不因本任务放宽 |

#### 应用后 editor 选择

- 新建/修订 Skill：普通成员的 `editor_kind=conversation`，进入 `/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=...&version_id=...`；
- 新建/修订 Workflow：`editor_kind=workflow_v2`，进入 `/skill-studio/flow/[skillId]?version_id=...`；
- 既有 V1 Workflow：`editor_kind=workflow_legacy`，`editor_url` 仍指向同一 flow detail 路由并携带精确 `version_id`；由现有 `storedFormatForRequestedVersion/resolveWorkflowEditorFormat` 选择 `general_workflow_v1` 或 `workflow_v1` 编辑器，绝不升级或降级格式；
- 既有 Chart/临床方法 Skill：保留当前 `isChartStudioSkill` 所用的 scope/profile/adapter/capability/category 判定事实，投影为 `editor_kind=chart_studio`；只有 admin 返回 `/skill-studio/chart/[skillId]`，member 不获得该 admin URL；
- 导入 package：兼容通用 Skill 时可进入 conversation revise；需要原始 package 修复时进入 member-safe 导入报告，不跳到 admin Prompt/Package 管理页；
- 管理员仍可从明确的管理入口进入 Prompt 原始工作台；普通产品卡默认也遵循上述 `editor_kind`，避免角色造成完全不同的主流程；
- General Authoring 的 apply response 不再硬编码成员不可访问的 Prompt URL；返回结构化 `editor_kind/skill_id/version_id`，兼容期可继续提供按调用者安全生成的 `editor_url`。

### 5.5 业务执行记录

#### 普通投影：扩展现有 `/skill-runs/{runId}/progress`

```json
{
  "run_id": "...",
  "status": "running",
  "current_step": {},
  "events": [
    {
      "seq": 12,
      "status": "success",
      "category": "workflow",
      "title": "已完成：核对用药信息",
      "summary": "发现 2 项需要复核的内容",
      "created_at": "...",
      "group_key": "opaque-value"
    }
  ],
  "next_after_seq": 12,
  "event_count": 12,
  "technical_access": false
}
```

规则：

- 普通响应永不包含原始 `payload/detail`、node ID、命令、参数、路径或异常堆栈；
- 补齐 `workflow_node_started/finished/retry` 的 category、默认文案与状态映射；
- Workflow V2 producer 在可确认时写 `display_title/display_summary`，内容来自作者标签、稳定状态和安全结果摘要，不调用额外 LLM 生成日志文案；
- `group_key` 是后端生成的不透明分组键，用于把同一步的 started/retry/finished 合成一段记录；前端不得用 node ID 自行推断；
- `after_seq` 保持增量契约；刷新时先取当前全量业务记录，再按 `next_after_seq` 增量轮询；终态停止；网络错误指数退避并保留已显示记录；
- 持久状态仍使用现有 `queued/running/success/failed/cancelled/partial_failed/blocked`；UI 做展示映射，不新增数据库状态；
- `current_step` 必须按 run 终态优先级选择，不能让较早的 running 事件覆盖 completed/failed/cancelled；
- 复杂 Workflow 只渲染简单文字流；同组事件合并，保留完整业务记录，不画流程图。本期不引入窗口化库，先以 500 条安全业务记录做浏览器性能验收；只有实测不达标才另立性能任务。

#### 技术事件

- `/skill-runs/{runId}/events` 改为调试契约；调用者必须先通过该 run 的现有读取 ACL，再满足 `role=admin` 或 `skills.owner_user_id/updated_by=当前用户`；
- 能力作者无权读取的其他用户私有 run 仍然不可见；“作者”条件不能越过 run ACL；
- `/progress` 返回 `technical_access`，前端仅据此显示折叠的“技术详情”；
- 技术详情可复用现有 raw event 和 DebugInfo 组件，但默认关闭，且不得混入普通执行记录；
- 先盘点并迁移当前 `/events` 的生产调用方到 `/progress`，再收紧权限；Studio V2 test-run events 的 owner ACL 与通用 `/events` 独立，因此不受通用路由 ACL 收紧影响，但它读取同一份 `general_run_events` 原始数据，若改动事件内容或共用读取服务必须同步回归验证。

### 5.6 模块化结果展示

抽取 `RunResultRenderer`，输入仍是现有 `SkillRunDetail`，不创建新的后端“万能结果 schema”。renderer 只负责识别并组合已有模块：

| 模块 | 触发事实 | 复用组件 |
|---|---|---|
| 文本输出 | `analysis_result.output` 为字符串 | 可读文本块，不默认用代码样式 |
| 结构化输出 | output 为对象/数组 | `StructuredResultPreview` |
| 表格批量报告 | 当前 report capability 判定为真 | `RunReportTableBatch` |
| Chart-QC 专用结果 | 对应稳定 result schema/adapter | `ChartQc0603ResultPanel` 等现有专用组件 |
| 证据来源 | `knowledge_grounding` 存在 | `AnswerSourcesWithPreview` |
| 产出文件 | artifacts 非空 | 现有 artifact 卡片/下载链路 |
| 警告/阻断 | warnings/error/final_outcome | Alert + 状态文案 |
| 平台上下文 | `platform_context` 存在且当前 adapter允许 | `PlatformContextSection` |

渲染顺序：终态错误/阻断 → 主结果 → 证据 → 产物 → 警告/补充上下文。运行中可显示已持久化的部分结果，但不得将缺失字段解释成“无结果”。

case-review 的 `ReviewDetailPageView` 和已有专用结果页继续拥有其业务结构；本任务只让统一 Workbench 使用同一 shell/renderer，不把临床详情强行压平成通用卡片。

## 6. 前端页面结构

### 6.1 `/my-skills`

```text
Header: 能力
┌──────────────────────────────────────────────────────────────┐
│ 我的能力                                  [进入创作中心]     │
│ [搜索……]  [全部] [Skill] [Workflow]  [归属/状态筛选]        │
├──────────────────────────────────────────────────────────────┤
│ 能力卡片网格：类型、名称、说明、状态、更新时间、真实动作     │
│ 草稿：继续编辑；已发布：运行；有新草稿：运行 + 继续编辑      │
└──────────────────────────────────────────────────────────────┘
```

- 删除 Agent/Skill 顶级二选一；Agent badge 可留在卡片；
- 管理员管理菜单留在 Header 的次级操作，不插入卡片列表；
- 错误态与真空态分开：接口失败显示重试，`total=0` 才显示没有能力；
- URL 保存 `kind/relation/lifecycle/q/category/page`，后退可恢复。

### 6.2 `/skill-studio`

```text
Header: 创作中心                         [返回我的能力]
┌──────────────┐ ┌──────────────┐ ┌──────────────┐
│ 新建 Skill   │ │ 新建 Workflow│ │ 导入能力     │
│ 描述工作目标 │ │ 描述完整流程 │ │ 文件/网址/库 │
└──────────────┘ └──────────────┘ └──────────────┘

继续最近工作（仅本人，最多 6 条）
┌──────────────────┐ ┌──────────────────┐
│ 类型 / 状态      │ │ 类型 / 状态      │
│ 名称、更新时间   │ │ 名称、更新时间   │
│ [继续编辑]       │ │ [继续编辑]       │
└──────────────────┘ └──────────────────┘
```

- 三张入口卡等宽、同层级、同视觉权重；
- 不显示推荐 Workflow；
- 不显示“我的能力”大表；
- 不显示临床方法特例；
- 管理员治理入口继续由现有独立管理目录承担。

### 6.3 工作区与执行记录

```text
能力名称  [状态]                         [工作区] [执行记录]
元信息：版本 · 开始时间 · 耗时 · 运行编号（可复制）

工作区
┌──────────────── 输入区域 ─────────────────┐
│ 动态字段 / 文件 / 运行按钮                 │
└────────────────────────────────────────────┘
┌──────────────── 结果区域 ─────────────────┐
│ RunResultRenderer 按真实输出组合模块        │
└────────────────────────────────────────────┘

执行记录
10:31 已开始运行
10:31 正在核对用药信息
      已读取 18 条记录
10:32 已完成核对
      发现 2 项需要复核的内容
10:32 已生成结果文件

[技术详情] 仅授权用户可见，默认收起
```

## 7. 分阶段实施与文件级任务

每一阶段单独提交、单独可回滚。后续阶段不得在前一阶段验收失败时继续。

### PR 1：统一能力投影（后端先行，UI 不切换）

**目标**：一个 API 正确表达 Skill/Workflow、本人草稿与发布/编辑双版本事实。

修改范围：

- `backend/app/schemas/capability_library.py`
  - 增加 `ability_kind`、增强 lifecycle/authoring/facets；保留 presentation 兼容字段；
- `backend/app/services/capability_library_service.py`
  - 拆分 entitlement candidate 与 owner candidate；
  - 批量读取最新未发布版本和可运行发布版本，禁止 N+1；
  - 新增唯一 `derive_ability_kind` helper；
  - 新增 caller-aware `derive_editor_contract` helper；按 editable version 的精确 Workflow format、现有 Chart 信号、普通 Skill 顺序派生，禁止把 V1/V2 或 Chart 互相降级；
  - 计算 `has_unpublished_changes/editable_version_id/runnable_version_id`；
  - 草稿不调用需要发布版本的 launch resolver；
- `backend/app/api/v1/capability_library.py`
  - 接收 `kind/lifecycle/sort` 并保持旧参数；
- `backend/tests/unit/test_capability_library_service.py`
- `backend/tests/unit/test_capability_library_api.py`
- `backend/tests/unit/test_capability_library_permission_matrix.py`

必须覆盖：owner draft、owner published+new draft、system/shared/install published、other-user draft、archived、`workflow_v1`、`general_workflow_v1`、`general_workflow_v2`、同一 Skill 混合 V1/V2 历史按 `editable_version_id` 选编辑器、Chart、Agent+Workflow 交叉、分页去重、旧 presentation 兼容、固定查询次数。

**退出条件**：新旧契约测试通过；用当前本地数据库做只读对账，每个返回 skill_id 唯一，Workflow/草稿计数可解释。

### PR 2：个人草稿导入（后端与独立导入页）

**目标**：member 的本地/URL/仓库导入都先暂存、再确认、只生成个人未发布草稿。

后端修改范围：

- `backend/app/api/v1/skills.py` 或新增单一职责 router：增加 member-safe remote package stage；不改旧 admin import 语义；
- `backend/app/services/local_skill_package_service.py`：抽取来源无关的 stage/materialize 共用边界；
- `backend/app/services/github_import_service.py`：重构 `import_skill_from_github`，抽出不接收 `conn`、不写数据库的 `fetch_remote_skill_package(...) -> RemotePackageBundle`（或等价单一职责接口）；旧 admin 流程改为组合该边界后保持 listing/refresh/auto-publish 语义，个人导入只调用纯边界；
- remote fetch 拆分测试必须直接断言：返回 canonical ref、resolved ref、文件/manifest/兼容性事实；不写 package/skill/version/listing；不调用 refresh/publish；网络或解析失败没有数据库副作用；
- `backend/app/services/skill_package_service.py`：owner-scoped canonical source 查重与 receipt；
- `backend/app/services/general_authoring_service.py` / Workflow V2 service：提供“已验证 definition → 个人未发布 Workflow”唯一入口；
- 如现有服务无法在一个事务中保证原子性，先修复服务事务边界，不在 API 层补偿删除。

前端修改范围：

- 新增 `frontend/src/app/(admin)/skill-studio/import/page.tsx`；
- 新增 `frontend/src/components/skill-studio/import/*`，状态机与展示组件不混入旧 `/skills` 管理页；
- `frontend/src/lib/api.ts` 增加 typed remote stage/materialize DTO；
- `frontend/src/lib/product-capability-registry.json` 注册 member/admin 路由；
- `frontend/src/lib/product-capabilities.test.ts` 增加路由与角色断言。

必须覆盖：本地 Skill、远程 Skill、Workflow V2、重复提交、逐跳 redirect SSRF、重定向跨域、private/loopback/link-local/reserved/multicast、跳数/大小超限、缺 SKILL.md、不兼容、network policy、物化回滚、无 listing/无发布/无 system visibility，以及旧 admin GitHub import 的 listing/refresh/auto-publish 回归。

**退出条件**：三种来源真实测试均产生个人草稿；失败场景数据库无半成品 Skill；旧 admin 市场导入测试无回归。

### PR 3：成员创作闭环与两个页面重组

**目标**：按定稿结构重组 `/my-skills` 和 `/skill-studio`，修复成员应用后跳转。

修改范围：

- `frontend/src/lib/product-capability-registry.json`
  - `/skill-studio` → member/admin；
  - 新增 import；
  - `/skill-studio/flow/[skillId]` → member/admin，后端 owner ACL 保持最终裁决；
  - Prompt 与治理路由维持 admin；
- `frontend/src/components/capabilities/CapabilityLibraryPage.tsx`
  - 使用 `kind/lifecycle`；
  - 卡片按 `ability_kind` 与 lifecycle 渲染真实动作；
  - 移除推荐/旧展示类型；保留管理员管理菜单的独立定位；
- `frontend/src/app/(admin)/skill-studio/page.tsx`
  - 删除与 `/my-skills` 职责重复的全量管理列表和特例入口；
  - 三个主入口 + 最近工作；
- `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`
  - 根据结构化 editor contract 跳转；
- `backend/app/services/general_authoring_service.py`
- `backend/app/services/general_authoring_draft_store.py`
  - apply response 返回 member-safe editor contract；旧 editor_url 在兼容期按安全路径生成；
- `frontend/src/lib/skill-studio-navigation.ts`
  - 统一 Skill/Workflow/member-safe 编辑目标；Workflow 改用后端 `ability_kind/editor_kind/editor_url`，保留现有 `workflow-format-dispatch.ts` 对 V1/V2/unsupported 的精确版本判定，同时保留当前 `isChartStudioSkill` 第三分支并迁移为 `chart_studio`；不得在 V1/V2/Chart 之间自动降级；
- 更新对应 DOM/unit/E2E 测试。

**退出条件**：viewer/member/admin 路由矩阵通过；member 创建 Skill、Workflow 后均有可访问的继续编辑路径；现有 V1/V2/Chart 对象继续进入各自正确编辑器；Studio 不再重复 `/my-skills`。

### PR 4：执行记录安全投影与权限

**目标**：普通用户只消费业务 progress，技术事件有二次权限。

修改范围：

- `backend/app/services/skill_run_router_service.py`
  - 补齐 Workflow V2 event category/title/summary/group；
  - 返回 `technical_access`；
  - 抽取并复用 `check_run_technical_access`；
  - 修正当前每次都以 `after_seq=0` 读取全部事件的实现：首次允许返回全量业务投影，增量轮询只读取 `seq > after_seq`；`current_step/event_count/next_after_seq` 用有界 summary/count/latest 查询取得，不在每轮重新水合全部 raw payload；
- `backend/app/api/v1/skill_runs.py`
  - `/events` 应用 run ACL + ability author/admin 二次门；
  - `/progress` 保持 viewer 读取角色，但必须沿用 run 资源 ACL；
- `backend/app/services/general_workflow_v2_runtime.py`
  - 仅补充稳定、安全、可确认的 display payload；不改变执行、重试、并发和终止语义；
- `backend/tests/unit/test_skill_runs_api.py`
- `backend/tests/unit/test_general_workflow_v2_runtime.py`
- `backend/tests/unit/test_workflow_v2_run_projection.py`
  - 增加普通/作者/admin、跨用户、终态优先、增量、敏感信息不泄露测试。

调用方迁移：

- `UnifiedSkillRunPage`、`SkillRunDetailPage` 从 `getUnifiedSkillRunEvents` 切到 `getUnifiedSkillRunProgress`；
- PR4 同时把 `RunExecutionTimelinePanel` 与 `runExecutionTimeline.ts` 的输入最小迁移为 `SkillRunProgressEvent[]`，确保 `FEATURE_EXECUTION_VIEW_V1=false` 的旧页面也只消费安全投影且仍可用；PR5 再改视觉结构，不把安全切换依赖到下一阶段；
- 盘点 `frontend/src/lib/api.ts` 内所有直接调用 `/events` 的 polling helper；有生产调用则迁移，无生产调用则删除或明确标为仅授权技术调试，不能遗留普通入口；
- 搜索并迁移所有生产调用方后，才能收紧 `/events`；测试调用不算生产调用方；
- Studio `/workflow-v2/test-runs/.../events` 保持独立。
- 增加 Studio test-run events 回归：通用 `/events` ACL 收紧后 owner/admin 读取不变；若共用事件读取函数或事件内容有改动，payload 与增量契约仍符合 Studio 现状。

**退出条件**：普通用户响应敏感字段 denylist 测试通过；作者/admin 二次门不越过 run ACL；`after_seq>0` 不再读取/返回旧 raw 事件；flag 关闭的旧页面仍能显示业务进度且不请求 `/events`；既有 progress API 与 Studio test-run events 回归通过。

### PR 5：统一 Workbench shell 与模块化结果

**目标**：实现定稿的“工作区 / 执行记录”，减少状态、结果、技术数据黏合。

修改范围：

- 新增 `frontend/src/components/skill-run/RunWorkbenchShell.tsx`；
- 新增 `frontend/src/components/skill-run/RunResultRenderer.tsx`；
- 将 PR4 已接入 `SkillRunProgressEvent[]` 的 `RunExecutionTimelinePanel` 简化/改名为业务文字记录组件；
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
  - 保留当前动态输入、上传、创建 run 逻辑；
  - 使用 shell/renderer/progress；
  - 移除普通视图的 DebugInfo、raw event、固定 WorkflowTrace 步骤区；
- `frontend/src/components/skill-run/SkillRunDetailPage.tsx`
  - general/Workflow 复用同一 shell；
  - case-review 继续交给 `ReviewDetailPageView`；Chart-QC 复用专用 result adapter；
- `frontend/src/lib/api.ts` 更新 progress 类型；
- 复用 `skillRunStatus.ts`，不复制状态映射。

`FEATURE_EXECUTION_VIEW_V1` 作为切换门：

- false：保留现有详情页/运行页；
- true：启用新 shell；
- flag 获取失败按现有策略 fail closed 回旧页面；
- Workflow V2 runtime flag 仍独立 fail closed。

**退出条件**：文本、结构化、表格、artifact、evidence、Workflow V2、失败、blocked、cancelled、运行中刷新恢复全部通过；新页面关闭 flag 可即时回旧页面。

### PR 6：整体 E2E、视觉验收与本地真实运行

**目标**：证明四条链路组成同一个可用产品，而非分别通过单测。

修改/产出：

- 扩展 `frontend/tests/e2e/capability-center.spec.ts`；
- 扩展 `frontend/tests/e2e/workflow-editor.smoke.spec.ts`；
- 新增 member create/import/run journey E2E；
- 新增 1280×800、1440×900 截图证据到本次任务专属目录；
- 产出不含敏感输入的真实本地 Workflow V2 run ID、事件序列与结果摘要；
- 将验收记录写入新的 `tasks/...-acceptance.md`，不把运行证据混入本计划。

**退出条件**：第 1.2 节全部完成条件有对应证据；没有 P0/P1 未关闭；由独立 review 给出 `READY`。

## 8. 测试与验收矩阵

### 8.1 后端单元/API

| 领域 | 必测 |
|---|---|
| 能力投影 | kind 派生、owner draft、发布+新草稿、other draft 不可见、安装/system/shared、archived、Agent overlay、去重、分页、旧 presentation 兼容 |
| 权限 | viewer/member/admin；owner/non-owner；system visibility；flow draft owner；run ACL 与技术二次门的交集 |
| 导入 | local/url/repo、Workflow V2、兼容性失败、SSRF/redirect、大小、网络策略、重复提交、事务回滚、无 listing/无 publish |
| Authoring | Skill/Workflow apply 的 editor contract；member 路由；flag off 不降级 |
| Progress | V2 started/retry/finished、并发 seq、after_seq、终态 current step、group、敏感信息剥离、technical_access |
| 结果 | 不改 runtime result persistence；现有 SkillRunDetail DTO 兼容 |

### 8.2 前端 DOM/unit

- `/my-skills` 三种 kind、lifecycle、真实动作、错误/空状态、URL 恢复；
- Studio 恰有三个主入口，无推荐 Workflow、临床特例、重复能力表；成员显示自己的最近工作；
- AuthGuard/registry 对 member 允许 Studio、Import、owner Flow detail，对 Prompt/治理仍拒绝；
- editor contract 路由不生成成员不可访问 URL；
- ResultRenderer 每类模块单独 fixture，组合顺序稳定；
- 执行记录不读取 payload/detail，不显示 node ID/命令/路径；
- 500 条业务记录仍可滚动访问首尾记录、无明显输入卡顿且不截断；本期不为此引入窗口化依赖；
- flag off 回旧页面。

### 8.3 浏览器 E2E

1. viewer：能浏览授权发布能力，不能进入 Studio/Import，不能看到编辑动作；
2. member：创建 Skill 草稿并回到最近工作/我的能力继续对话修改；
3. member：创建 Workflow V2，进入 owner 编辑器，刷新保留，另一个 member 403；
4. member：本地导入为草稿，确认数据库四个关键字段，无可运行按钮；
5. member：URL/仓库导入同样为草稿，无 listing；
6. member：运行已发布 Workflow，动态输入正确、状态更新、结果模块正确、执行记录为文字；
7. member：运行别人发布的能力，只能看业务执行记录；
8. author：运行自己的能力且 run ACL 允许时看到折叠技术详情；
9. admin：治理入口仍可达，成员主界面不混入治理动作；
10. 运行中刷新、短时 API 失败恢复、终态停止轮询；
11. feature flag 关闭时正确回退；
12. 1280 与 1440 视觉对照现有平台风格。

### 8.4 真实本地验收

- 使用新建的无敏感数据 Workflow V2，至少包含：输入、一个 Skill/模型节点、条件或迭代之一、输出；
- 发起真实 general run，证明 config version 与执行 version 一致；
- 查询 `general_runs/general_run_events`，与 `/progress` 对账 seq 与终态；
- 证明普通 progress 没有敏感技术字段；
- 证明 result renderer 展示来自该 run 的持久化结果，不是 fixture；
- 不使用真实患者信息或把本地路径写入验收文档。

## 9. 错误、刷新、重试与并发语义

| 场景 | 产品行为 | 数据行为 |
|---|---|---|
| 能力目录失败 | 显示“加载失败 + 重试”，保留当前筛选 | 不把失败当空列表 |
| Authoring apply 超时 | 重新读取 session/apply receipt | 不重复创建 Skill/Version |
| Import stage 失败 | 显示稳定错误码与可行动建议 | 无 Skill；失败 package 可记录报告 |
| Import materialize 重试 | 返回同一 materialized IDs | 不重复物化 |
| Workflow autosave 409 | 使用现有 ETag 冲突恢复 | 不 last-write-wins |
| Run create 重复提交 | 沿用已有创建门/按钮锁；若 API 已有 idempotency 则复用 | 不在本 UI 层伪造成功 |
| Progress 短时失败 | 指数退避，保留已有文字，允许手动刷新 | after_seq 从最后确认值继续 |
| Run 终态 | 停止轮询，显示最终结果/错误 | 不再让旧 running 事件成为 current step |
| 一般 Workflow 取消 | 当前 `/skill-runs/{id}/cancel` 明确不支持 general | 新 UI 只有后端显式 `can_cancel=true` 才显示取消；本任务不补造统一取消语义 |
| 技术事件越权 | UI 不显示；直接请求 403 | 不回退为业务数据，不泄露存在性之外的内容 |

## 10. 性能、可观察性与安全

### 10.1 性能

- capability library 查询次数必须与 page size 无关；为 owner draft/version 读取使用批量 SQL；
- 最近工作只请求 6 条，不再下载全量 Skill 到 Studio；
- progress 在首次加载后只按 `after_seq` 读取增量；`current_step/event_count` 使用有界 summary 查询，不在每次轮询重取全部 raw payload；
- 500 条文字记录用现有简单 DOM/CSS 做基准验收；结果模块按现有 detail 一次读取，不为每个模块重复请求相同 run。

### 10.2 可观察性

增加结构化日志/指标，不记录输入正文、PHI、命令或文件路径：

- capability library：role、kind、lifecycle、candidate_count、returned_count、query_count、duration；
- import：source_type、compatibility_status、ability_kind、stage/materialize outcome、stable error code、package_id；
- progress：runner_scope、raw_event_count、projected_event_count、unknown_event_type_count；
- technical access：allow/deny、role、is_skill_owner（不记录事件内容）；
- 前端仅记录页面/动作/错误码，不记录导入 URL 中的凭据或运行输入。

### 10.3 安全不变量

- 不能因 UI audience 放宽而放宽 backend owner/resource ACL；
- member 永远不能通过导入获得 system visibility、外部系统密钥、network-enabled policy 或自动发布；
- Workflow/Skill 的发布仍经过现有 validator、测试证明和发布门禁；
- 业务 progress 是 allowlist 投影，不是对 raw payload 做字符串遮罩；
- 作者查看技术详情也必须先通过 run 读取 ACL；
- 所有临床结果继续遵守当前 evidence enforcement，不在 UI 重算结论。

## 11. 发布、回滚与兼容

### 11.1 发布顺序

1. 先发布 PR1 的 additive backend DTO，旧前端继续工作；
2. 发布个人导入 API/页面，但入口暂不展示，完成安全验收；
3. 发布 registry + Studio/My Skills UI，开放 member；
4. 发布 progress/technical ACL，在切换权限前确认所有生产调用方已迁移；
5. 发布 Workbench shell，保持 `FEATURE_EXECUTION_VIEW_V1=false`；
6. 测试环境/本地打开 flag 完成真实验收，再在目标环境打开；
7. 观察错误率、403、unknown event 与 import failure 后完成发布。

### 11.2 回滚

- PR1 DTO 为 additive，旧前端可直接继续用 presentation；
- Studio/My Skills 可按提交回滚；后端新增字段不影响旧 UI；
- 导入入口回滚只隐藏新入口，已创建的合法个人草稿仍由 `/my-skills` 可见，不删除用户数据；
- Workbench 通过 `FEATURE_EXECUTION_VIEW_V1=false` 即时回旧页面；
- 不通过回滚删除 Skill、Version、Package、Run 或 Event；
- `/events` 权限收紧如发现未迁移生产调用方，应回滚该权限提交，不放宽 `/progress` 的安全投影。

### 11.3 数据迁移

- 计划不新增主表，不迁移 Workflow 到新实体；
- 计划不批量重写 `skill_kind/skill_category/runtime_mode` 历史数据；
- 计划不新增事件表；
- 若实现中发现没有 schema 变更就无法满足事务或查询约束，必须单独提出必要性、迁移/回滚方案并获得用户批准，不能在开发中顺手扩表。

## 12. Now / Later / Not needed

### Now

- 统一 Skill/Workflow 账户投影，包含本人草稿；
- `/my-skills` 与 `/skill-studio` 定稿结构；
- member 创建 Workflow、导入个人草稿和继续编辑权限闭环；
- Workflow 独立运行入口；
- 模块化结果 + 业务文字执行记录；
- 技术事件二次授权；
- 测试、视觉、真实运行、flag 回退。

### Later（有独立需求和证据后再做）

- general run 统一取消；
- 跨组织/多租户能力分发；
- Workflow 模板、推荐和市场化发现；
- 执行记录全文搜索、导出或长期归档；
- 只有 500 条基准或真实运行证明简单文字列表性能不达标时，才增加窗口化/历史分页；
- Prompt 原始工作台的完整 member-safe 分层；
- 历史 Workflow 元数据清洗；
- 移动端专门布局。

### Not needed

- 新建 Workflow 主表或第二套版本/发布/运行系统；
- 为不同 Workflow 强制统一结果 JSON；
- 在运行页画 Workflow 图、节点树或复杂右侧步骤面板；
- 用 LLM 实时美化每条日志；
- 在 Studio 复制一套全量“我的能力”；
- 普通创作入口中的临床结构化 Method 特例；
- 借本任务重做 Workflow 编辑器画布、平台管理中心或市场治理。

## 13. Claude 首轮评审关闭记录

首轮原始评审保存在 `tasks/capability-studio-workflow-experience-development-plan-2026-08-11.claude-review-1.md`。以下修订必须由 closure-only 复审重新判定，不以 Codex 自述代替关闭证据。

| Finding | 首轮级别 | 修订位置 | 关闭事实 |
|---|---:|---|---|
| `editor-kind-chart-gap` | P1 | §3.1、§5.1、§5.4、PR3 | `editor_kind` 增加 `chart_studio`；保留现有 Workflow → Chart → 普通 Skill 三分支；Chart URL 仍只给 admin，不把临床特例放回 Studio 首页 |
| `github-import-monolith` | P1 | §3.1、§5.3、PR2 | 不再声称已有可复用 helper；显式抽取无 `conn`、无 DB/market/publish 副作用的 remote fetch/parse 边界，并为旧 admin 编排做回归 |
| `ssrf-redirect-gap` | P2 | §3.1、§5.3、PR2 测试 | 明确现有初始 URL 检查不等于逐跳防护；新成员入口禁用自动跳转，每跳重新校验并限制跳数 |
| `stale-list-cite` | P2 | §3.1、PR3 | 改为“一份与 `/my-skills` 职责重复的全量列表”，不再误称页面内有两份列表 |
| `studio-shared-source` | P2 | §5.5、PR4 | 区分独立 ACL 与共享事件数据/读取函数；增加 Studio test-run events 回归 |

Claude closure-only 复审见 `tasks/capability-studio-workflow-experience-development-plan-2026-08-11.claude-review-2.md`，五项均为 `CLOSED`，结论为 `APPROVE`。

## 14. Codex 独立复核与最终 Claude 门禁

| 独立 finding | 级别 | 代码根因 | 关闭位置 |
|---|---:|---|---|
| `legacy-workflow-editor-format` | P1 | 当前存在三种 Workflow format，原计划只定义 `workflow_v2` editor，混合版本还可能被“列表第一项”误导 | §1.2、§5.1、§5.4、PR1、PR3；按 `editable_version_id` 精确派生 `workflow_v2/workflow_legacy`，复用现有 fail-closed dispatcher |
| `progress-migration-order` | P1 | PR4 收紧 `/events` 而 PR5 才改变 timeline 输入，会让 flag=false 的旧页面先失效 | PR4 同阶段迁移两个页面、timeline mapper 和所有 polling caller；PR5 只做视觉重组 |

Claude 对当前完整版本的最终评审见 `tasks/capability-studio-workflow-experience-development-plan-2026-08-11.claude-review-3.md`：上述两项均 `CLOSED`，`blocking_findings=[]`，结论为 `APPROVE`。

Codex 独立复核结论：

- 唯一目标与完成条件可测，范围与已确认效果图一致；
- PR1 → PR6 的依赖顺序、兼容窗口、flag、回滚和退出条件闭合；
- 普通成员创建 Workflow、个人草稿导入和继续编辑具有真实权限链；
- 旧 Workflow、Chart/临床工作台、case-review 和专用结果没有被新产品投影错误吞并；
- 个人远程导入不复用市场发布副作用，网络安全、幂等和事务边界有明确任务与测试；
- `/events` 收权发生在全部普通调用方迁移之后，业务日志与原始技术事件分层；
- 没有未关闭 P0/P1。结论：`READY`。

## 15. 开发前最终门禁

以下门禁已经满足，因此状态为“READY，可进入开发”：

1. Claude 按严格开发计划 rubric 阅读当前代码、协议和本计划，结论为 `APPROVE`；
2. Codex 对 Claude 的每条 P0/P1/P2 给出关闭证据，不能只声明“已修复”；
3. Codex 独立复核目标、权限、数据契约、调用链、测试、发布和回滚，结论为 `READY`；
4. 用户已经确认产品效果图，并在本轮明确要求形成计划、让 Claude review、由 Codex 修复直到可进入开发；这授权计划与评审，不授权实际修改生产代码、commit、push、merge 或发布；
5. 开发开始前重新读取 git/worktree 状态，避开当前用户的 Library 上传相关改动。
