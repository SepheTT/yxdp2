# Route Ledger — 全站前端 UI 视觉统一（Batch 6 终态）

来源：`frontend/src/lib/product-capability-registry.json`（`schemaVersion = product_capability_registry_v1`，只读派生，未修改）。
`route / sourceFile / audience / accessProfiles / featureFlag` 直接取自 Registry 字段；`页面家族` 与 `页面壳` 是本轮为视觉改造派生的两列，不写回 Registry。

- Registry 条目数：**70**
- 物理 `page.tsx` 数：**70**（`find frontend/src/app -name page.tsx | wc -l`）
- 双向求差门禁：`npm run test:route-ledger`（`frontend/scripts/check-product-capability-registry.ts`），Batch 6 终次运行退出码 **0**：`70 physical = 70 tracked = 70 registered`

## 状态口径（Batch 6 新增两列）

| 状态 | 定义 | 判定依据 |
|---|---|---|
| `changed` | 本轮（Batch 5/6）在该路由的 owner 或其 import 闭包内产生了**该路由实测可见**的视觉变化 | 1440×1024 改造前 / 改造后截图的像素差显著高于取证基线，或严格口径暖灰 / 渐变 / 毛玻璃计数下降 |
| `inherited` | 该路由本轮无自有 owner 改动，或改动落在条件分支上、在安全默认状态下不渲染；视觉统一来自共享 owner（Batch 1–4 的 token / `ui/*` / `shared/*` / `layout/*`）或已验收的上游批次 | 改造前后像素差落在取证基线（0.212%，来源=Sidebar「最近任务」两次取证之间的实时数据漂移，非样式变化），且严格口径暖灰计数改造前后均为 0 |
| `unable-to-evidence` | 库中没有可安全只读访问的记录，无法渲染真实内容态 | 后端实测 `total = 0` 或该实体不存在；不创建业务数据 |

**取证基线说明**：`login`（无 Sidebar）与两张 390×844 截图像素差为 `0.000%`；所有带桌面 Sidebar 的页面存在恒定 `0.212%`（3126 px，包围盒 x=14–173 / y=434–956，即「最近任务」列表）的差异，两次取证之间该列表的实时数据不同所致。冻结的 Sidebar owner（`app-sidebar.tsx`、`nav-group.tsx`、`ui/sidebar.tsx`）本轮 `git diff` 中不出现。

## 页面家族分布

| 页面家族 | 路由数 |
|---|---|
| Skill Studio | 11 |
| 临床点评 | 4 |
| 公共入口 | 4 |
| 兼容入口 | 2 |
| 对话与任务 | 8 |
| 平台运维 | 5 |
| 知识与文档 | 6 |
| 管理中心 | 9 |
| 能力治理 | 12 |
| 能力浏览 | 3 |
| 能力运行 | 6 |
| **合计** | **70** |

## 页面壳分布

| 页面壳 | 路由数 |
|---|---|
| ClientLayout 登录分支（无 Sidebar / 无 AuthGuard） | 1 |
| SidebarLayout + chat/layout.tsx（chat_first 走 ChatShellHeader 独占壳） | 2 |
| SidebarLayout + skill-studio/layout.tsx | 9 |
| SidebarLayout + skill-studio/layout.tsx + flow/layout.tsx | 2 |
| SidebarLayout（AppSidebar + SidebarInset） | 56 |

## 状态汇总

| 状态 | 路由数 |
|---|---|
| `changed` | 47 |
| `inherited` | 19 |
| `unable-to-evidence` | 4 |
| **合计** | **70** |

## 全量 Ledger

`像素差` = 1440×1024 改造前 vs 改造后全页截图的差异像素占比（`0.212%` = 取证基线）。`暖灰` = 严格口径 `rgb(229,231,235)` 边框元素数（排除被深墨蓝 Sidebar 完全遮住的 200×1024 占位 DIV），格式为 `改造前 → 改造后`。

| # | 路由 | 页面家族 | 页面壳 | id | sourceFile | audience | accessProfiles | featureFlag | 兼容路由 | **状态** | 像素差 | 暖灰 | 证据 / 原因 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `/` | 公共入口 | SidebarLayout | `home.dashboard` | `src/app/page.tsx` | viewer / member / admin | standard | — | — | `inherited` | — | — → 0 | Batch 4 已验收；本轮 regression-1440 `home` 复验暖灰 0、渐变 0、无横向溢出、console 0 |
| 2 | `/admin-market` | 能力治理 | SidebarLayout | `agent_admin.market` | `src/app/(admin)/admin-market/page.tsx` | admin | standard | — | — | `changed` | 5.023% | 16 → 0 | 删失效 `hsl(var(--card))` 渐变→`bg-card`；MetricCard 去 `backdrop-blur`（3→0）并给默认态实体表面；D1 类名 |
| 3 | `/admin-settings` | 管理中心 | SidebarLayout | `platform.settings` | `src/app/(admin)/admin-settings/page.tsx` | admin | standard | — | — | `changed` | 3.087% | 43 → 0 | 18 处裸 `border`/`border-t`/`divide-y` 补 `border-faint`/`divide-faint`；amber/emerald 状态块→`warning`/`success` 语义 token |
| 4 | `/agents` | 兼容入口 | SidebarLayout | `agents.catalog` | `src/app/agents/page.tsx` | viewer / member / admin | standard | `agent_catalog_v1` | 是 | `inherited` | — | — → 0 | 实测 redirect → `/my-skills?presentation=agent`；兼容语义未改；目标页暖灰 0 |
| 5 | `/agents/[skillId]` | 能力浏览 | SidebarLayout | `agents.detail` | `src/app/agents/[skillId]/page.tsx` | viewer / member / admin | standard | `agent_catalog_v1` | — | `unable-to-evidence` | — | — | 后端 `GET /capability-library?presentation=agent` 实测 `total = 0`，库中无 Agent 记录；用真实 skill id 访问只渲染既有「无法打开智能体」错误态（截图 `regression-1440/agents-detail-1440.png`，该错误卡本身暖灰 0、danger 语义色正常）。本轮已修其 `border-primary/20 bg-primary/10` 图标块→`border-border bg-accent`（与 Batch 4 `/my-skills` 同一处置），但正常内容态无法取证；不创建业务数据 |
| 6 | `/audits` | 管理中心 | SidebarLayout | `operations.audits` | `src/app/(admin)/audits/page.tsx` | admin | standard | — | — | `changed` | 5.025% | 20 → 0 | 同 #2 的失效渐变与统计卡处置；`border-*-border/NN`、`bg-*-bg/NN` 去透明度修饰符 |
| 7 | `/chat` | 对话与任务 | SidebarLayout + chat/layout.tsx | `agents.chat` | `src/app/(reviewer)/chat/page.tsx` | viewer / member / admin | standard / chat_first | `chat` | — | `changed` | — | — → 0 | 本轮改动 `ChatView` / `AssistantTurnCard` / `AgentActivityCard` / `ReferencedFile*` / `MessageBlockRenderer`（流式光标 `bg-foreground/70` 失效→完全不可见，改 `bg-foreground`）；regression 复验暖灰 0 |
| 8 | `/chat/[sessionId]` | 对话与任务 | SidebarLayout + chat/layout.tsx | `agents.chat_session` | `src/app/(reviewer)/chat/[sessionId]/page.tsx` | viewer / member / admin | standard / chat_first | `chat` | — | `changed` | — | — → 5 | 同 #7；残留 5 个 `<blockquote>` 为 `@tailwindcss/typography` 默认竖线（Batch 4 R4，需改只读的 `tailwind.config.ts`）。真实会话 `2df460c2-…` |
| 9 | `/departments` | 管理中心 | SidebarLayout | `people.departments` | `src/app/(admin)/departments/page.tsx` | admin | standard | — | — | `inherited` | 0.212%（基线） | 0 → 0 | 无自有越界写法；视觉全部来自 `ui/*` + `shared/*` 共享 owner |
| 10 | `/document-distillation` | 知识与文档 | SidebarLayout | `knowledge_admin.distillation` | `src/app/(admin)/document-distillation/page.tsx` | admin | standard | — | — | `changed` | 0.854% | 8 → 0 | 页面壳与 `DocumentDistillationWorkspaceList` / `DocumentDistillationOverview` 的裸 `border-b`/`border-t` 补 token |
| 11 | `/document-distillation/documents/[documentId]` | 知识与文档 | SidebarLayout | `knowledge_admin.distillation_detail` | `src/app/(admin)/document-distillation/documents/[documentId]/page.tsx` | admin | standard | — | — | `changed` | 0.759%（1440）/ 0.237%（390） | 71 → 0 | 真实文档 `doc_f0fbed99…`；sticky 顶/底栏 `bg-background/95 backdrop-blur`（D2 失效→**完全透明**，正文从其下透出）改 `bg-surface-raised` 并去毛玻璃；`border-foreground/20` 引用竖线→`border-border`；进度条 `bg-foreground/60`（不可见）→`bg-primary` |
| 12 | `/external-apis` | 平台运维 | SidebarLayout | `platform.external_apis` | `src/app/(admin)/external-apis/page.tsx` | admin | standard | — | — | `changed` | 0.396% | 16 → 0 | D1 类名 29 处（本页 14 + `ExternalApiPanel` 24 中的可见部分） |
| 13 | `/external-tenants` | 平台运维 | SidebarLayout | `platform.external_tenants` | `src/app/(admin)/external-tenants/page.tsx` | admin | standard | — | — | `changed` | 0.396% | 16 → 0 | D1 类名 5 处 + 共享 owner |
| 14 | `/general-tasks` | 对话与任务 | SidebarLayout | `agents.general_tasks` | `src/app/(reviewer)/general-tasks/page.tsx` | member / admin | standard | `general_engine` | — | `changed` | 13.914% | 16 → 0 | 删失效 `hsl(var(--card))` Hero 渐变→`bg-card`；MetricCard 去 `backdrop-blur`（3→0）+ 默认态实体表面；D1 7 处 |
| 15 | `/kb` | 知识与文档 | SidebarLayout | `knowledge_admin.kb` | `src/app/(admin)/kb/page.tsx` | admin | standard | — | — | `changed` | 5.281% | 37 → 0 | 同 #14；4 个头部指标卡恢复 success / danger 语义底色与描边（`bg-*-bg/60`、`border-*-border/60` 原本静默失效） |
| 16 | `/kb-submissions` | 知识与文档 | SidebarLayout | `knowledge.submissions` | `src/app/(admin)/kb-submissions/page.tsx` | member / admin | standard | — | — | `changed` | 0.212%（基线） | 0 → 0 | 源码归一：3 处 Tailwind 调色板状态色→语义 token；该状态为条件分支，安全默认态未渲染 |
| 17 | `/library` | 知识与文档 | SidebarLayout | `knowledge.library` | `src/app/(admin)/library/page.tsx` | viewer / member / admin | standard | — | — | `changed` | — | — → 0 | Batch 4 已做 `library.css` 主体；本轮再改 `FileDetailPanel` 的 `hover:bg-destructive/90`（失效→hover 时红色确认按钮变透明）→`hover:bg-danger-fg`，及 `LibraryFilePreviewDialog` 调色板色 |
| 18 | `/login` | 公共入口 | ClientLayout 登录分支 | `auth.login` | `src/app/login/page.tsx` | — | — | — | — | `inherited` | 0.000% | 0 → 0 | 本轮零改动。页内 30 处硬编码 hex 均为在册配色（`#1B5FE0` / `#EEF4FB` / `#10244A`），属存量、非越界色，按 Plan §6.1 不清理 |
| 19 | `/market` | 能力浏览 | SidebarLayout | `agents.market` | `src/app/(reviewer)/market/page.tsx` | member / admin | standard | `skill_market` | — | `inherited` | — | — → 0 | Batch 4 已验收；本轮无自有改动，regression 复验暖灰 0 |
| 20 | `/my-skills` | 能力浏览 | SidebarLayout | `agents.my_skills` | `src/app/my-skills/page.tsx` | viewer / member / admin | standard | — | — | `changed` | — | — → 0 | 仅修 `hover:border-primary/40 hover:bg-primary/10`（D2 失效→hover 时描边变暖灰、底色不出现）→`hover:border-primary hover:bg-accent`。**布局、信息结构、动作、accessible name、Query、Handler 一律未动**，17 条 E2E 全绿可证 |
| 21 | `/nanobot-config` | 平台运维 | SidebarLayout | `platform.nanobot` | `src/app/(admin)/nanobot-config/page.tsx` | admin | standard | — | — | `changed` | 5.253% | 20 → 0 | 同 #14 |
| 22 | `/platform-config` | 管理中心 | SidebarLayout | `platform.directory` | `src/app/(admin)/platform-config/page.tsx` | admin | standard | — | — | `inherited` | 0.212%（基线）/ 390 为 0.000% | 0 → 0 | 管理目录页无自有越界写法；视觉来自 `ui/card` + `shared/*` |
| 23 | `/platform-config/api-readiness` | 管理中心 | SidebarLayout | `operations.api_readiness` | `src/app/(admin)/platform-config/api-readiness/page.tsx` | admin | standard | — | — | `changed` | 7.747% | 0 → 0 | emerald / rose / amber / slate 状态块 17 处→`success` / `danger` / `warning` / `surface` 语义 token |
| 24 | `/platform-config/branding` | 管理中心 | SidebarLayout | `platform.branding` | `src/app/(admin)/platform-config/branding/page.tsx` | admin | standard | — | — | `changed` | 0.212%（基线） | 1 → 0 | D1 类名 1 处。页内 13 处硬编码 hex 为品牌预览色板，属功能性内容，不改 |
| 25 | `/platform-config/offline-delivery` | 管理中心 | SidebarLayout | `operations.offline_delivery` | `src/app/(admin)/platform-config/offline-delivery/page.tsx` | admin | standard | — | — | `changed` | 5.911% | 0 → 0 | 同 #23，20 处 |
| 26 | `/platform-config/runtime-diagnostics` | 管理中心 | SidebarLayout | `operations.runtime_diagnostics` | `src/app/(admin)/platform-config/runtime-diagnostics/page.tsx` | admin | standard | — | — | `changed` | 6.061% | 0 → 0 | 同 #23，23 处 |
| 27 | `/releases` | 能力治理 | SidebarLayout | `agent_admin.releases` | `src/app/(admin)/releases/page.tsx` | admin | standard | — | — | `changed` | 0.371% | 10 → 0 | MetricCard 去 `backdrop-blur`（3→0）+ 默认态实体表面；D1 3 处。console 19 条 Select controlled/uncontrolled 警告**改造前后逐字一致**，为存量 |
| 28 | `/reviews` | 临床点评 | SidebarLayout | `tasks.reviews_compat` | `src/app/(reviewer)/reviews/page.tsx` | viewer / member / admin | standard | — | 是 | `inherited` | 0.212%（基线）/ 390 为 0.000% | 0 → 0 | 实测 redirect → `/skill-runs`（Batch 4 已验收）。兼容语义与 redirect 未改 |
| 29 | `/reviews/[runId]` | 临床点评 | SidebarLayout | `tasks.review_detail_compat` | `src/app/(reviewer)/reviews/[runId]/page.tsx` | viewer / member / admin | standard | — | 是 | `inherited` | 0.214%（基线） | 0 → 0 | 实测 redirect → `/skill-runs/{runId}?tab=case-processing&processingTab=pages`；真实运行 `run-cb8857da…`。目标页 owner（`ReviewDetailPageView`）本轮改了调色板色与 `border-destructive/20`，regression 复验暖灰 0 |
| 30 | `/reviews/batch` | 临床点评 | SidebarLayout | `tasks.review_batch_compat` | `src/app/(reviewer)/reviews/batch/page.tsx` | member / admin | standard | — | 是 | `inherited` | 0.212%（基线） | 0 → 0 | 实测 redirect → `/skill-runs` |
| 31 | `/reviews/new` | 临床点评 | SidebarLayout | `tasks.review_new_compat` | `src/app/(reviewer)/reviews/new/page.tsx` | member / admin | standard | — | 是 | `inherited` | 0.214%（基线） | 0 → 0 | 实测 redirect → `/my-skills` |
| 32 | `/rule-assets` | 知识与文档 | SidebarLayout | `knowledge.rule_assets` | `src/app/(admin)/rule-assets/page.tsx` | member / admin | standard | — | — | `changed` | 0.420% | 20 → 0 | D1 类名 1 处 + `ReasoningUnit*` / `external-runs/*` 闭包内 D1 与裸 border |
| 33 | `/sandbox` | 平台运维 | SidebarLayout | `agent_admin.sandbox` | `src/app/(admin)/sandbox/page.tsx` | admin | standard | — | — | `changed` | 14.504% | 8 → 0 | 删失效 `hsl(var(--card))` Hero 渐变→`bg-card`；`border-success-border/60` / `bg-success-bg/60` 恢复；D1 1 处 |
| 34 | `/sandbox-settings` | 平台运维 | SidebarLayout | `agent_admin.sandbox_settings` | `src/app/(admin)/sandbox-settings/page.tsx` | admin | standard | — | — | `changed` | 0.283% | 8 → 0 | D1 2 处；amber / emerald / red 状态字→语义 token |
| 35 | `/scheduled-tasks` | 对话与任务 | SidebarLayout | `tasks.scheduled` | `src/app/(reviewer)/scheduled-tasks/page.tsx` | member / admin | standard | `scheduler` | — | `changed` | — | — → 0 | Batch 4 已做主体；本轮补 `bg-success-bg/60` / `bg-danger-bg/60` 的透明度修饰符（统计卡底色原本不出现） |
| 36 | `/scheduled-tasks/[taskId]` | 对话与任务 | SidebarLayout | `tasks.scheduled_detail` | `src/app/(reviewer)/scheduled-tasks/[taskId]/page.tsx` | member / admin | standard | `scheduler` | — | `unable-to-evidence` | — | — | 后端 `GET /scheduled-tasks` 实测 `total = 0`，库中无安全定时任务记录。本轮对其 owner 做了与列表页同源的 `border-danger-border/70`、`bg-danger-bg/50` 修正；不创建业务数据 |
| 37 | `/search` | 公共入口 | SidebarLayout | `home.search` | `src/app/(reviewer)/search/page.tsx` | viewer / member / admin | standard | — | — | `changed` | 0.212%（基线） | 0 → 0 | D1 类名 5 处（位于条件筛选区，安全默认态未展开） |
| 38 | `/settings` | 公共入口 | SidebarLayout | `people.personal_settings` | `src/app/settings/page.tsx` | viewer / member / admin | standard | — | — | `changed` | 0.760% | 32 → 0 | D1 9 处 + `bg-primary/10` 图标块（失效→无底色）→`bg-accent`；`account/{Profile,Password}FormSection` D1 |
| 39 | `/skill-assets` | 能力治理 | SidebarLayout | `agent_admin.assets` | `src/app/(admin)/skill-assets/page.tsx` | admin | standard | — | — | `inherited` | 0.214%（基线） | 0 → 0 | 无自有越界写法；`npm run test:skill-assets` 退出码 0 |
| 40 | `/skill-packages` | 能力治理 | SidebarLayout | `agent_admin.packages` | `src/app/(admin)/skill-packages/page.tsx` | admin | standard | — | — | `changed` | 0.464% | 13 → 0 | D1 4 处 + 共享 owner |
| 41 | `/skill-packages/[packageId]` | 能力治理 | SidebarLayout | `agent_admin.package_detail` | `src/app/(admin)/skill-packages/[packageId]/page.tsx` | admin | standard | — | — | `unable-to-evidence` | — | — | 无可安全只读访问的能力包记录（以不存在 id 访问只渲染既有错误态）。本轮已修其 D1 5 处与 `bg-destructive/10`→`bg-danger-bg`；不创建业务数据 |
| 42 | `/skill-platform/capabilities` | 能力治理 | SidebarLayout | `agent_admin.capability_matrix` | `src/app/(admin)/skill-platform/capabilities/page.tsx` | admin | standard | `product_registry_v1` | — | `inherited` | 0.212%（基线） | 0 → 0 | 无自有越界写法 |
| 43 | `/skill-run/[skillId]` | 能力运行 | SidebarLayout | `agents.skill_run_compat` | `src/app/skill-run/[skillId]/page.tsx` | member / admin | standard | — | 是 | `inherited` | — | — → 0 | 实测 redirect → `/skills/{skillId}/run`（Batch 4 已验收） |
| 44 | `/skill-runs` | 对话与任务 | SidebarLayout | `tasks.runs` | `src/app/skill-runs/page.tsx` | viewer / member / admin | standard | — | — | `inherited` | — | — → 0 | Batch 4 已验收；regression 复验暖灰 0 |
| 45 | `/skill-runs/[runId]` | 对话与任务 | SidebarLayout | `tasks.run_detail` | `src/app/skill-runs/[runId]/page.tsx` | viewer / member / admin | standard | — | — | `changed` | — | — → 0 | 本轮改 `SkillRunDetailPage`（`bg-primary/5` 选中 tab→`bg-accent`、调色板色）、`RunExecutionTimelinePanel`、`ReviewDetailPageView`、`CaseProcessingInspector`；真实运行 `run-cb8857da…` 复验暖灰 0 |
| 46 | `/skill-studio` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.studio` | `src/app/(admin)/skill-studio/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 0.291% | 1 → 0 | D1 1 处 |
| 47 | `/skill-studio/ai-create` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.ai_create` | `src/app/(admin)/skill-studio/ai-create/page.tsx` | member / admin | standard | `skill_studio` | — | `changed` | 0.775% | 15 → 0 | D1 9 处 + `ProductTypeSelector` 的 `border-info-border/70` / `bg-info-bg/40` |
| 48 | `/skill-studio/chart` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.chart` | `src/app/(admin)/skill-studio/chart/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 0.214%（基线） | 0 → 0 | D1 2 处 + `text-*/NN` 归一；位于条件区，安全默认态未渲染 |
| 49 | `/skill-studio/chart/[skillId]` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.chart_detail` | `src/app/(admin)/skill-studio/chart/[skillId]/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 0.776% | 8 → 0 | 真实 skill `6be6d766…`；`ChartSkillWorkbenchV2` 20 处裸 `border` 补 token、`DraftPipelineSidebar` 的 `border-l`、`FactsContractPanel` 的 `divide-y`；`ChartRulePreviewButton` 的 `text-[#64748B]`（越界灰）→`text-muted-foreground` |
| 50 | `/skill-studio/eval/[skillId]` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.eval` | `src/app/(admin)/skill-studio/eval/[skillId]/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 3.122% | 24 → 0 | 真实 skill `18fe115b…`；D1 6 处；`border-info/30 bg-info/5` 选中态（失效→暖灰边+无底色）→`border-info-border bg-info-bg` |
| 51 | `/skill-studio/eval/[skillId]/benchmark` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.eval_benchmark` | `src/app/(admin)/skill-studio/eval/[skillId]/benchmark/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 0.410% | 8 → 0 | 同 #50，D1 9 处 |
| 52 | `/skill-studio/eval/[skillId]/iterations/[iterationId]` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.eval_iteration` | `src/app/(admin)/skill-studio/eval/[skillId]/iterations/[iterationId]/page.tsx` | admin | standard | `skill_studio` | — | `unable-to-evidence` | — | — | 无可安全只读访问的 eval iteration 记录（以不存在 id 访问只渲染既有错误态）。本轮已修其 D1 4 处与 `bg-success-bg/60`、`bg-danger-bg/60`；不创建业务数据 |
| 53 | `/skill-studio/flow` | Skill Studio | SidebarLayout + skill-studio/layout.tsx + flow/layout.tsx | `agent_admin.flow` | `src/app/(admin)/skill-studio/flow/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 25.168% | **870 → 0** | D1 70 处；工作流节点 4 种类型的近白渐变 + `border-emerald-200` / `border-sky-200` / `border-amber-200` 改为 `success` / `info` / `warning` / `card` 语义 token —— **节点类型的语义颜色编码完整保留**，只换配色来源；画布容器渐变→`bg-card`；大面积渐变 104 → 0 |
| 54 | `/skill-studio/flow/[skillId]` | Skill Studio | SidebarLayout + skill-studio/layout.tsx + flow/layout.tsx | `agent_admin.flow_detail` | `src/app/(admin)/skill-studio/flow/[skillId]/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 11.900% | **918 → 0** | 同 #53；真实 workflow skill `7f9aef1d…`；另修 `hsl(var(--info))` 边高亮（非法值→整条声明被丢弃，激活边根本不高亮）→`var(--info)`，恢复真实语义 |
| 55 | `/skill-studio/prompt` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.prompt` | `src/app/(admin)/skill-studio/prompt/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 0.821% | 24 → 0 | D1 6 处 + 调色板状态色归一 |
| 56 | `/skill-studio/prompt/[skillId]` | Skill Studio | SidebarLayout + skill-studio/layout.tsx | `agent_admin.prompt_detail` | `src/app/(admin)/skill-studio/prompt/[skillId]/page.tsx` | admin | standard | `skill_studio` | — | `changed` | 2.103%（1440）/ 10.380%（390） | 53 → 0 | 真实 prompt skill `0213e73e…`；D1 75 处（全站最多）；`SkillConfigPanel` / `RunContractPanel` 裸 `border`、`divide-border` 补 token |
| 57 | `/skills` | 能力治理 | SidebarLayout | `agent_admin.skills` | `src/app/(admin)/skills/page.tsx` | admin | standard | — | — | `changed` | 0.424% | 13 → 0 | D1 4 处；green / orange / red 运行状态字→`success` / `warning` / `danger` 语义 token；`SkillRepoImportPanel` 的 `bg-success-bg/60` |
| 58 | `/skills/[skillId]` | 能力运行 | SidebarLayout | `agents.skill_legacy_detail` | `src/app/skills/[skillId]/page.tsx` | admin | standard | — | — | `inherited` | — | — → 0 | Batch 4 已验收；regression 用真实 skill 复验暖灰 0 |
| 59 | `/skills/[skillId]/case` | 能力运行 | SidebarLayout | `agents.skill_case` | `src/app/skills/[skillId]/case/page.tsx` | member / admin | standard | — | — | `inherited` | — | — → 0 | 与 `/run` 同 owner（`UnifiedSkillRunPage`），Batch 4 已验收；regression 复验暖灰 0 |
| 60 | `/skills/[skillId]/chat` | 能力运行 | SidebarLayout | `agents.skill_chat` | `src/app/skills/[skillId]/chat/page.tsx` | member / admin | standard | `chat` | — | `changed` | — | — → 0 | `border-danger/20 bg-danger/5` 错误卡（失效→暖灰边+无底色）→`border-danger-border bg-danger-bg`；console 2 条为改造前既有的后端 422 |
| 61 | `/skills/[skillId]/edit` | 能力治理 | SidebarLayout | `agent_admin.skill_edit` | `src/app/skills/[skillId]/edit/page.tsx` | admin | standard | — | — | `changed` | 0.777% | 8 → 0 | 实测按 skill 类型 redirect（prompt skill → `/skill-studio/chart/{id}?returnTo=/skills`），redirect 语义未改；`bg-primary/10` 图标块→`bg-accent`；`SkillEditorPage` 及 40 个 `skill-editor/*` owner 的 D1 与调色板色 |
| 62 | `/skills/[skillId]/run` | 能力运行 | SidebarLayout | `agents.skill_run` | `src/app/skills/[skillId]/run/page.tsx` | member / admin | standard | — | — | `inherited` | — | — → 0 | Batch 4 已验收；regression 复验暖灰 0 |
| 63 | `/skills/[skillId]/workspace` | 能力运行 | SidebarLayout | `agents.skill_workspace_compat` | `src/app/skills/[skillId]/workspace/page.tsx` | member / admin | standard | — | 是 | `inherited` | — | — → 0 | 实测 redirect → `/skills/{skillId}/chat`；兼容语义未改 |
| 64 | `/skills/agent-exposure` | 能力治理 | SidebarLayout | `agent_admin.exposure` | `src/app/(admin)/skills/agent-exposure/page.tsx` | admin | standard | — | — | `changed` | 1.175% | 80 → 0 | D1 1 处 + `AgentExposureDiagnosticsPanel` / `AgentProductProfilePanel` 闭包内 D1；`page.test.tsx` 未修改仍绿 |
| 65 | `/skills/capability-catalog` | 能力治理 | SidebarLayout | `agent_admin.capability_catalog` | `src/app/(admin)/skills/capability-catalog/page.tsx` | admin | standard | — | — | `changed` | 0.274% | 0 → 0 | amber 提示块 + emerald 状态字 4 处→`warning` / `success` 语义 token |
| 66 | `/skills/nl-author` | 能力治理 | SidebarLayout | `agent_admin.nl_author` | `src/app/(admin)/skills/nl-author/page.tsx` | admin | standard | — | — | `changed` | **31.196%**（全站最大） | 0 → 0 | 删 28px 圆角 + 247327 px² 青绿渐变 Hero → `rounded-lg border-faint bg-card`；删 3 处 `bg-white/80 backdrop-blur` 玻璃卡 → `bg-surface-raised`；`rgba(8,145,178,*)` / `rgba(248,250,252,*)` 硬编码色全部归一到 `info` / `surface-raised`；大面积渐变 3 → 0，毛玻璃 3 → 0 |
| 67 | `/skills/type-registry` | 能力治理 | SidebarLayout | `agent_admin.type_registry` | `src/app/(admin)/skills/type-registry/page.tsx` | admin | standard | — | — | `changed` | 0.214%（基线） | 0 → 0 | 源码归一：4 处调色板状态色→语义 token；该状态为条件分支，安全默认态未渲染 |
| 68 | `/status/skill-runs-maintenance` | 对话与任务 | SidebarLayout | `tasks.maintenance_status` | `src/app/status/skill-runs-maintenance/page.tsx` | viewer / member / admin | standard | — | — | `changed` | 0.446% | 8 → 0 | D1 2 处 |
| 69 | `/users` | 管理中心 | SidebarLayout | `people.users` | `src/app/(admin)/users/page.tsx` | admin | standard | — | — | `changed` | 5.125% | 18 → 0 | 同 #14（失效渐变 + MetricCard 毛玻璃 3→0 + 默认态实体表面）；D1 6 处。焦点/禁用态取证见 `control-states/` |
| 70 | `/writing` | 兼容入口 | SidebarLayout | `agents.writing` | `src/app/(reviewer)/writing/page.tsx` | viewer / member / admin | standard | — | 是 | `inherited` | 0.214%（基线） | 0 → 0 | 实测 redirect → `/my-skills?presentation=skill&q=写作`，Query 语义未改 |
