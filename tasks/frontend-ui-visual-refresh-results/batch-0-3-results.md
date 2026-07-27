# 全站前端 UI 视觉统一 — Batch 0–3 执行结果

日期：`2026-07-27`
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh`
分支：`codex/frontend-ui-visual-refresh`
执行范围：Plan 的 Batch 0、1、2、3。**Batch 4–6 未开始。**
未提交、未推送、未合并、未发布。主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 全程未修改。

## 1. Base SHA 与工作树状态

| 项 | 值 |
|---|---|
| 开工时 `git rev-parse HEAD` | `6af925cabf322fa5c62ff8eaa355f3d1c0a678ac` |
| 开工时 `git rev-parse origin/main` | `6af925cabf322fa5c62ff8eaa355f3d1c0a678ac` |
| 开工时 `git status -sb` | `## codex/frontend-ui-visual-refresh...origin/main`，仅两个未跟踪项：`tasks/frontend-ui-visual-refresh-baseline-2026-07-26/`、`tasks/frontend-ui-visual-refresh-plan-2026-07-26.md` |

结论：开工前工作树干净，只有已批准的 Plan 与基线图两个未跟踪范围，与要求一致。
本轮期间未对 `origin/main` 做 fetch 之外的操作，未 merge、未 rebase。收尾时 base 仍为 `6af925ca`。

## 2. 修改文件清单

### Batch 1 — 全局令牌与页面壳（3 个文件）

| 文件 | 改动 |
|---|---|
| `frontend/src/app/globals.css` | 仅 `--shadow-sm / --shadow / --shadow-lg` 三行改为 Plan §2.1 固定值；`--shadow-sm` 原有的 `inset` 白色内高光一并去除。`.dark` 段未新增或修改任何阴影覆盖，其余令牌零改动。 |
| `frontend/src/components/layout/header.tsx` | `bg-[rgba(247,251,255,0.85)] backdrop-blur-xl … dark:bg-[rgba(48,55,65,0.84)]` → `bg-surface-raised`（不透明现有表面色，`--surface-raised` 自带 `.dark` 值，故无需再写 dark 覆盖）。处理函数、全局搜索、新建任务全部未动。 |
| `frontend/src/components/layout/mobile-primary-nav.tsx` | `bg-background/95 backdrop-blur-xl` → `bg-surface-raised`。入口数量与 `chat` Flag 语义未动。 |

**Sidebar 未修改。** `app-sidebar.tsx`、`ui/sidebar.tsx`、`nav-group.tsx` 在 Batch 1 前已重新读取，未发现页面壳接缝问题，因此全部保持只读，diff 中不出现。
`frontend/src/components/layout/main.tsx` 在 Batch 1 文件清单内，但无实际视觉偏差，未修改。
`frontend/tailwind.config.ts` 只读核对，未修改。

### Batch 2 — 公共 UI 组件（18 个文件）

按真实使用情况统一，未创建 V2 组件，未改 props / 受控状态 / 事件签名 / accessible name。

1. **控件焦点态统一**（10 文件，各 1 行）：三种并存的焦点环字面值 `rgba(24,183,200,0.28)`、`rgba(24,183,200,0.25)`、`rgba(8,145,178,0.2)` 统一为 `rgba(43,184,206,0.28)`（即 `--ring: #2BB8CE` @28%）。涉及 `button.tsx`、`input.tsx`、`textarea.tsx`、`select.tsx`、`tabs.tsx`、`checkbox.tsx`、`radio-group.tsx`、`switch.tsx`、`slider.tsx`、`scroll-area.tsx`。
2. **浮层表面回到令牌**：`dropdown-menu.tsx`（2 处）、`popover.tsx` 的 `border-[rgba(226,232,240,0.8)] bg-white` → `border-border bg-popover`；`sheet.tsx` 的 `bg-white` → `border-border bg-popover`。
3. **弹窗密度与圆角**：`dialog.tsx`、`alert-dialog.tsx` 的 `rounded-lg border-border bg-white p-[32px]` → `rounded-md border-border bg-popover p-[24px]`。`shadow-lg` 保留（Plan §2.2 允许 Dialog/Popover/Dropdown 使用浮层阴影）。
4. **Tooltip 回到墨蓝**：`tooltip.tsx` 的 `bg-[#0F172A] / fill-[#0F172A] / text-white` → `bg-foreground / fill-foreground / text-background`。
5. **Skeleton 回到蓝灰族**：`skeleton.tsx` 的 `rgba(205,213,222,0.58)`（中性灰）→ `rgba(148,170,200,0.32)`。
6. **Badge secondary 回到令牌**：`badge.tsx` 的 `rgba(107,114,128,*) / #5B6570` 灰色字面值 → `border-border-faint bg-surface-subtle text-muted-foreground`。
7. **表格页脚**：`table.tsx` 的裸 `border-t bg-secondary` → `border-t border-border-faint bg-surface-raised`（裸 `border-*` 取 Tailwind 默认 gray-200，与蓝灰 `--border` 不一致）。
8. **两套 Toast 只统一视觉**：`components/Toast.tsx` 的 `emerald/red/sky/amber` 原生色 → `success/danger/info/warning` 语义令牌，`rounded-lg` → `rounded-sm`（与 `ui/sonner.tsx` 的 8px 对齐），`bg-card` → `bg-popover`。**Provider、事件、状态、实现完全没有合并，两套仍各自独立。**

未修改的公共组件（无实际视觉偏差，按 Plan「不要为了覆盖清单而改文件」保持不动）：`card.tsx`、`alert.tsx`、`separator.tsx`、`avatar.tsx`、`command.tsx`、`sonner.tsx`、`label.tsx`、`form.tsx`、`collapsible.tsx`、`multi-select.tsx`、`data-table-pagination.tsx`、`CopyableId.tsx`，以及 `components/shared/` 全部 6 个文件。

### Batch 3 — `/my-skills`（1 个生产文件 + 2 个测试文件）

| 文件 | 性质 |
|---|---|
| `frontend/src/components/capabilities/CapabilityLibraryPage.tsx` | 生产文件，仅呈现层 |
| `frontend/src/components/capabilities/CapabilityLibraryPage.test.tsx` | 等价结构适配 + **新增**断言，无删除 |
| `frontend/tests/e2e/capability-center.spec.ts` | 等价结构适配 + 三条 base 既存陈旧断言的定位更新（见 §8），无删除 |

`CapabilityLibraryPage.actions.dom.test.tsx` **未修改**：它通过 `[aria-label="能力摘要"]` 挂载真实页面、并用第一个 `<section>` 定位页头，两个锚点在新结构中都原样保留，测试直接通过。

## 3. Route Ledger

- 文件：`tasks/frontend-ui-visual-refresh-results/route-ledger.md`
- 来源：只读派生自 `frontend/src/lib/product-capability-registry.json`（`schemaVersion = product_capability_registry_v1`）。Registry **未修改**。
- Registry 的 `route / sourceFile / audience / accessProfiles / featureFlag / featureFlagFailurePolicy / compatibility` 原样带入；本轮只新增派生的**页面家族**和**页面壳**两列。
- 70 条全部归入 Plan §5 的家族，无「未归类」：

| 页面家族 | 路由数 |
|---|---|
| Skill Studio | 11 |
| 兼容入口 | 2 |
| 公共入口 | 4 |
| 临床点评 | 4 |
| 对话与任务 | 8 |
| 知识与文档 | 6 |
| 管理中心 | 9 |
| 能力浏览 | 3 |
| 能力治理 | 12 |
| 能力运行 | 6 |
| 平台运维 | 5 |
| **合计** | **70** |

页面壳分布：`SidebarLayout（AppSidebar + SidebarInset）` 56 条、`SidebarLayout + skill-studio/layout.tsx` 9 条、`SidebarLayout + skill-studio/layout.tsx + flow/layout.tsx` 2 条、`SidebarLayout + chat/layout.tsx（chat_first 走 ChatShellHeader 独占壳）` 2 条、`ClientLayout 登录分支（无 Sidebar / 无 AuthGuard）` 1 条。

**门禁**：直接运行现有 `npm run test:route-ledger`（`frontend/scripts/check-product-capability-registry.ts`），未新写任何路由校验脚本。

## 4. 改造前基线（Batch 0 第 3、4 项）

| 证据 | 路径 | 说明 |
|---|---|---|
| E2E 自带视口截图（改造前） | `tasks/frontend-ui-visual-refresh-results/before/my-skills-{360,640,768,1280}.png`、`my-skills-filtered-1280.png` | 由 base SHA 上的 `npm run test:e2e:capability-center`（3102 隔离实例）真实渲染产出后复制留存 |
| Desktop 1440×1024 + Mobile 390×844（改造前） | `tasks/frontend-ui-visual-refresh-results/before-1440/my-skills-{admin,member,viewer}-{desktop-1440x1024,mobile-390x844}.png` | 由工作树自己的 `:3200` dev 实例真实渲染 |
| 同两个视口（改造后） | `tasks/frontend-ui-visual-refresh-results/after-1440/`（同样 6 张） | 同一实例、同一脚本、同一 mock；**闭环修复后已用工作树自己的 `:3200` 重新捕获，覆盖旧图** |

1440/390 两个视口的取证脚本刻意放在仓库外（`/tmp/uivr-capture.mjs`），不向仓库新增文件，也不是新的路由/校验脚本；它复用 `tests/e2e/capability-center.spec.ts` 同一套 API mock，只做「打开真实 `/my-skills` → 量测 → 截图」。全程未创建业务数据、未改数据库、未使用主工作区的 `3000`。

闭环这一轮对该脚本只做两处取证性修改，并在此披露：(a) 量测项从「高度 / 列数 / 溢出 / 动作名 / console」扩展到还量 说明字号、动作按钮尺寸与阴影、类别图标的计算颜色；(b) 8 条 mock 数据的 `display.category` 从「agent 一律 clinical_quality、skill 一律 general」改为按各自名称落到既有 `CATEGORY_OPTIONS` 值（clinical_quality / medication_review / knowledge_assistance / data_analysis / drug / workflow_automation），否则类别→图标映射在单一类别的数据上无法观察。字段名、取值域与真实接口一致，布局类指标（高度、列数、溢出）与 category 无关，因此前后对比仍成立。

### 改造前 / 改造后实测对比（`:3200`，同脚本、同数据）

| 指标 | 改造前 | 改造后（闭环修复后重新捕获） |
|---|---|---|
| 卡片高度 | 324px | **144px**（Plan 目标 140–152，8 张卡片高度集合 = {144}） |
| Desktop 1440 网格列数 | 3 | **4** |
| Mobile 390 网格列数 | 1 | 1 |
| Desktop 1440 横向溢出 | 无（1440 = 1440） | 无（1440 = 1440） |
| Mobile 390 横向溢出 | 无（390 = 390） | 无（390 = 390） |
| 卡片说明字号 | 12px（`text-caption`） | **14px**（`text-body`，`getComputedStyle` 实测 `14px`） |
| 卡片动作按钮 | Footer 内文字按钮 + 40px 图标按钮 | **32×32px**（实测 `32x32`），1px 边框 `rgba(148,170,200,0.55)`，`box-shadow: none` |
| 类别图标 | 全部同一蓝色 Wrench / Bot | **按 `display.category` 分色**：实测 8 张卡片 4 组语义色 —— `rgb(15,118,110)` success、`rgb(27,95,224)` primary、`rgb(37,99,235)` info、`rgb(180,83,9)` warning、`rgb(67,56,202)` purple |
| 卡片可访问动作名（member） | 开始使用 / 查看详情 / 管理 {name} | **完全一致** |
| 卡片可访问动作名（viewer） | 查看详情 / 管理 {name}，无「开始使用」 | **完全一致**；`只读，可浏览` 仍是可见文本（viewer 截图可见） |
| console error/warning | 0 | **0** |

三个角色 × 两个视口共 6 组，全部 4 列（desktop）/ 1 列（mobile）、144px、无溢出、0 console error/warning。

## 5. Batch 0 记录：共享 owner、ARIA/URL/Handler 基线、代表页

**共享 owner**

| owner | 覆盖面 |
|---|---|
| `app/globals.css` + `tailwind.config.ts` | 全站颜色/字体/圆角/阴影/语义色令牌 |
| `layout/header.tsx` | 除 `chat_first` 外的全部 69 条路由页头 |
| `layout/main.tsx` | 同上的内容容器与最大宽度 |
| `layout/app-sidebar.tsx` + `ui/sidebar.tsx` + `layout/nav-group.tsx` | 全局导航壳（本轮只读） |
| `layout/mobile-primary-nav.tsx` | `product_shell_v1` 下非 admin、非 chat_first 的移动底部导航 |
| `components/ui/*`（33 个）+ `components/shared/*`（6 个） | 全站控件、卡片、表格、浮层、空态、骨架 |
| `components/capabilities/CapabilityLibraryPage.tsx` | `/my-skills` 唯一页面 owner |
| `CapabilityManagementToolsMenu`（同文件内导出） | 10 个永久治理入口 + `product_registry_v1` 追加的能力矩阵 |
| `components/Toast.tsx` / `components/ui/sonner.tsx` | 两套并存的 Toast（本轮只统一视觉） |

**`/my-skills` 的 ARIA / URL / Handler 基线（改造前后必须一致，已逐条核对）**

| 类型 | 基线 | 改造后 |
|---|---|---|
| ARIA 容器 | `aria-label="能力摘要"`、`aria-label="能力筛选"`、`aria-label="能力列表"`、`aria-label="正在加载能力"`、`aria-label="能力分页"`、`role="status" aria-label="当前能力筛选"` | 全部保留 |
| ARIA 控件 | `搜索能力`、`按关系筛选`、`按分类筛选`、`能力管理工具`、`能力管理工具菜单`、`清除筛选，查看全部能力`、`{label}：{value} 个能力` + `aria-pressed` | 全部保留；仅 `按展示类型筛选` 随重复 Select 一起删除 |
| 卡片动作 accessible name | `开始使用`、`查看详情`、`管理 {name}` | 全部保留（改为图标承载） |
| URL Query | `presentation`、`relation`、`q`、`category`、`page` | 全部保留 |
| Handler | `load()`、`updateQuery()`、`applySearch()`、`clearFilters()`、`handleShare()`、`requestLifecycle()`、`executeLifecycle()`、`storeScroll()` | 全部保留，未改一行逻辑 |
| 网络请求 | `listCapabilityLibrary({presentation, relation, q, category, page, page_size: 24})`、`getFeatureFlagsResult()`、`getSkillLifecycleImpact()`、`setSkillVisibility()`、`archiveSkill()`、`restoreSkill()`、`deleteSkill()`、`uninstallMarketSkill()` | 全部保留，参数未变 |

**每个页面家族的代表页（供 Batch 4–6 使用）**：`/`（公共入口）、`/chat`（对话与任务）、`/my-skills`（能力浏览）、`/skills/[skillId]/run`（能力运行）、`/skill-studio/flow/[skillId]`（Skill Studio）、`/library`（知识与文档）、`/platform-config`（管理中心）、`/skills`（能力治理）、`/sandbox`（平台运维）、`/reviews`（临床点评）、`/agents`（兼容入口）。

## 6. Batch 3 逐条对照 Plan

| Plan Batch 3 条目 | 实现 |
|---|---|
| 1. 删除标题下方说明文字 | 已删除「统一查看智能体和技能；……」整段 |
| 2. 只保留 `全部/智能体/技能`，带 facets 计数与 `aria-pressed`，容器保留 `aria-label="能力摘要"`；删除重复 Select 但保留 `presentation` Query 与 `updateQuery()` 分支 | 三个按钮为轻量下划线式；`aria-label` 格式仍为 `${label}：${value} 个能力`；重复 Select 已删；按钮写 `updateQuery({ presentation: target, page: 1 })`。**语义说明**：这三个按钮现在只写 `presentation`，与被删除的那个 Select 完全一致；原先它们额外重置 `relation: "all"`，现在不再重置，因为 relation 已是筛选行里一个可见的独立轴，静默重置会与它打架。 |
| 3. 四种关系进入关系 Select，选项显示 facets 计数 | `RELATION_OPTIONS` 的 value 与 `updateQuery()` 完全复用；每个选项渲染 `{label}` + `·` 分隔符 + `{relationCounts[value]}`（如「全部关系 · 8」），Trigger 通过 `SelectItemText` 同样显示。value、Query、Handler 未变，筛选值和计数都未丢失。 |
| 4. 保留搜索/关系/分类/搜索按钮/当前筛选/清除筛选/分页 | 全部保留；清除按钮可见文字改为「清除筛选」，accessible name 仍是 `清除筛选，查看全部能力`（改用 `aria-label`） |
| 5. 管理工具 10 个 href、两段分组、角色门控、`product_registry_v1` 追加能力矩阵 | `CapabilityManagementToolsMenu` 一行未动；由未修改的 `CapabilityLibraryPage.actions.dom.test.tsx` 实测通过 |
| 6. 卡片 1 / `md` 2 / `xl` 4 列；Skeleton 同列、同紧凑高度、4 的倍数 | 网格 `grid-cols-1 md:grid-cols-2 xl:grid-cols-4`；Skeleton 同网格、`h-[144px]`、数量 8 |
| 7. 移除 292px 高度和 Footer 分区，Desktop 140–152px；图标+标题+动作在第一行，两行说明从卡片左内边距开始 | `min-h-[144px]`，实测 8 张卡片全部 144px；`CardFooter` 分区已删；说明为 `<p class="line-clamp-2 text-body">`（14px 正文中心，实测 `14px`），起始于卡片 `p-4` 左内边距，与图标左边缘对齐 |
| 8. 移除展示类型 Badge、分类/使用方式/关系标签、输入、产出；「智能体/技能」保留 `sr-only` | 全部移除；图标容器内保留 `<span className="sr-only">智能体｜技能</span>`，不只依赖 `aria-hidden` 图标。图标本身改由 `display.category` 决定（见下一行），展示形态因此完全由 `sr-only` 承载 |
| 8'. 类别图标（闭环补充） | 新增 `CATEGORY_VISUALS`：**只**读 `item.display.category`（取值域即既有 `CATEGORY_OPTIONS`），确定性映射到既有 lucide 图标 + 既有语义 token 色 —— 用药点评/用药审查→`Pill`+primary、医疗质量→`ClipboardCheck`+success、专病管理→`HeartPulse`+danger、知识辅助→`BookOpen`+info、内容创作→`PenLine`+purple、数据分析→`BarChart3`+warning、流程自动化→`Workflow`+purple、通用效率→`Sparkles`+info、通用任务→`Wrench`+primary、其他/未分类→`Boxes`+中性。不按名称猜测，无新增数据字段、依赖或业务分支；色块面积仍限于 32px 图标容器，符合 Plan §2.2「彩色语义图标只作小面积识别」 |
| 9. 三个动作改图标但保留 href / Handler / Dropdown / accessible name | `开始使用`=Play、`查看详情`=Eye、`管理 {name}`=MoreHorizontal；`launchHref`、`detailHref`、lifecycle Dropdown 全部复用原逻辑。**闭环补充**：从无边框 ghost 裸图标改为 `variant="outline"` 的 32×32px 轻边框图标按钮（`size-[32px] rounded-sm shadow-none`；注意 `html{font-size:14px}` 让 rem 类 `size-8` 只有 28px，故用 `size-[32px]` 钉死真实 32px），表面沿用既有 `bg-surface-raised`、边框 `--border`、`box-shadow: none`。accessible name、href、Handler、Dropdown 全部未变 |
| 10. 不可启动保留锁图标 + 真实可见原因 | `<Lock/>` + `capabilityUnavailableLabel(reason)` 可见文本（viewer 实测显示「只读，可浏览」），不是无文本假图标 |
| 严格规则：Skill 无现成详情不显示详情图标 | `detailHref` 仍只在 `presentation === "agent" && agent_detail_available` 时生成；技能卡不显示详情图标（改造后 admin 截图中 7 张技能卡均无详情图标） |
| 严格规则：不显示不可点击假图标 | 无新增假图标 |
| 严格规则：lifecycle 菜单项与确认 Dialog 完整保留 | 编辑/分享/恢复/归档/卸载/删除六项与 `LifecycleConfirmDialog` 一行未动 |

## 7. 验证结果（全部为真实运行，退出码逐条记录）

| # | 命令（cwd = `frontend/`） | 退出码 | 结论 |
|---|---|---|---|
| 1 | `npm run test:route-ledger` | **0** | `70 physical = 70 tracked = 70 registered routes` |
| 2 | `npx tsc --noEmit` | **0** | 无类型错误 |
| 3 | `npm run test:phase0-capabilities` | **0** | 全绿 |
| 4 | `npm run test:capability-center` | **0** | 15 个子项全绿，含 `CapabilityLibraryPage.actions.dom.test.tsx`（未修改，直接通过） |
| 5 | `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` | **0** | **17 passed / 0 failed。完整跑，不是只跑三个用例。三条 base 既存的陈旧断言已按 §8 只改测试定位修复。** |
| 6 | `npm run build` | **0** | 生产构建成功，70 条路由全部产出 |
| 7 | `npm run test:artifacts` | 0 | Batch 2 触碰公共组件后的附加回归，11 passed |
| 8 | `npm run test:document-distillation-phase-c` | 0 | 同上，全绿 |
| 9 | `npm run test:capability-matrix` | 0 | 同上，3 passed |
| 10 | `npm run test:workflow` | 0 | 同上，全绿 |

运行第 5 项前已 `lsof -nP -iTCP:3102 -sTCP:LISTEN` 确认 3102 空闲；`CI=1` 使 `reuseExistingServer=false`，Playwright 用 `.next-dev-e2e` 起自己的实例。全程未使用、未停止主工作区的 `3000`。

浏览器取证（第 7 条要求）用的是工作树自己的 `:3200`（`.next-dev-3200`），已在 §4 记录三角色 × 两视口的溢出、列数、卡片高度、动作可访问名与 console 结果。

## 8. 三条 base 既存的陈旧断言：只改测试定位，未改产品逻辑

这三条在 base SHA `6af925ca` 上就已经失败（**14 passed / 3 failed**），根因都是「侧边栏任务优先改版 / Chat 懒建任务」把测试断言的旧结构换掉了。批准 Plan §7.2 明确授权修改 `frontend/tests/e2e/capability-center.spec.ts`，且完成条件要求该命令通过，因此本轮**只更新测试定位**，一行产品代码都没有为测试改动。

| 用例 | 陈旧断言 | 现在断言什么 | 保留的行为目标 |
|---|---|---|---|
| `Agent catalog flag off keeps ordinary Skills discoverable and launchable` | `getByRole("link", { name: "技能" })` / `{ name: "智能体" }` —— 断言的是已被新侧边栏删掉的二级导航链接 | `/my-skills` 上真实的展示类型按钮：`技能：2 个能力` 的 `aria-pressed="true"`、`智能体：1 个能力` 可见，并断言 agent 卡片确实不在 skill 视图里 | 普通 Skill 可见（`共享问答技能` visible）与 `开始使用` 的 `href` 匹配 `/skills/` **原样保留** |
| `admin management center exposes all governance domains` | `getByRole("button", { name: "管理中心" })` —— 新侧边栏里它是 link，不是可弹出的 button | 点击当前 link → `toHaveURL(/\/platform-config$/)`，再断言 `人员与权限 / 平台与集成 / 运维与审计 / 业务治理` 四个 `region` 与 `能力治理 / 知识治理` 两个 link 全部可见 | 「管理中心暴露全部治理域」的行为目标保留；未改产品去恢复旧弹出按钮。原断言里的 `管理首页 / 能力治理与发布 / 知识与规则` 三个标签在当前代码里**已不存在**（`capability-target-copy.test.ts:27` 正是断言 `能力治理与发布`、`知识与规则` 不得再出现在管理目录），因此按当前真源映射为上述六个治理域 |
| `chat-first profile keeps the dedicated Chat shell without a writing entry` | `toHaveURL(/\/chat\//)` + `heading "新对话"` | `toHaveURL(/\/chat(\/|$)/)`（同时接受 `/chat` 与 `/chat/...`）+ Chat shell 自己的落地标题 `开始一个新任务` + `complementary "任务导航"` 可见 | Chat shell 存在、无 `AI 写作` 入口两条断言**原样保留**。`新对话` 失效的根因是 `/chat` 不再急切建会话（页面快照实测为「开始一个新任务 / 发送第一条消息后，任务会出现在这里」），不是视觉改造造成的 |

未删除任何启动、详情、viewer、lifecycle、管理中心、URL Query、viewport、键盘或兼容路由测试；`只读，可浏览` 仍是可见文本断言。最终 `17 passed`，退出码 **0**（完整运行，非只跑三条）。

## 9. 工作树副作用：已清理

`npm run test:e2e:capability-center` 会覆写仓库内已跟踪的截图产物。本轮每次运行后都执行了 `git checkout -- tasks/capability-center-screenshots/`，把这 5 个文件精确恢复为当前 HEAD 版本：

```
tasks/capability-center-screenshots/my-skills-{360,640,768,1280}.png
tasks/capability-center-screenshots/my-skills-filtered-1280.png
```

最终 `git status --short` 中**不含**这 5 个文件，`git diff --stat -- tasks/capability-center-screenshots/` 为空，即它们没有任何二进制 diff。before/after 的证据目录（`tasks/frontend-ui-visual-refresh-results/before/`、`before-1440/`、`after-1440/`）继续保留。

另外，`npm run dev -- --port 3200` 会让 Next 往 `frontend/tsconfig.json` 的 `include` 追加一条 `.next-dev-3200/types/**/*.ts`（已被既有的 `.next-dev-*/types/**/*.ts` 覆盖，纯冗余）。该行已 `git checkout` 还原，最终 diff 中不含 `tsconfig.json`。取证用的 `:3200` dev 实例已停止；主工作区的 `3000` 全程未使用、未停止。

## 10. 未完成项与是否阻塞 Batch 4

| 项 | 状态 | 是否阻塞 Batch 4 |
|---|---|---|
| Batch 0 全部 5 条 | 完成 | 否 |
| Batch 1 全部 | 完成 | 否 |
| Batch 2 全部 | 完成 | 否 |
| Batch 3 全部 10 条 + 4 条严格规则 | 完成 | 否 |
| E2E 3 条 base 既存陈旧断言 | 已按 §8 只改测试定位修复，`test:e2e:capability-center` 退出码 **0** | 否 |
| Plan §7.3 固定浏览器矩阵中 `/chat`、`/library`、`/document-distillation`、`/platform-config`、`/skill-studio/flow/[skillId]`、`/reviews` 的人工验收 | 未做 | 否，这些属于 Batch 4/5 的页面家族 |
| 裸 `border-*` 工具类取 Tailwind 默认 gray-200 而非 `--border`（全站性问题） | 仅在本轮触碰的 `table.tsx` 就地修正；根治需要改 `tailwind.config.ts` 的 `borderColor.DEFAULT`，而 Plan 明确 `tailwind.config.ts` 只读 | 否，记录为待批准项 |
| Dark Mode 视觉 | 按 Plan 留在 Later，且 `ThemeProvider` 仍是 `forcedTheme="light"`，本轮未碰 | 否 |

## 11. 边界自查

- 未改 `backend/**`、数据库、API、认证、权限、Feature Flag、路由、Query 语义、Handler、数据获取与生命周期。
- 未改 `frontend/src/lib/api.ts`、`frontend/src/lib/product-capability-registry.json`、`auth-context`、`theme-provider`。
- 未改 `app-sidebar.tsx`、`ui/sidebar.tsx`、`nav-group.tsx`。
- 未新增依赖、组件库、V2 组件、路由或动作（`package.json` / `package-lock.json` 无变更）。
- 未修改已批准 Plan 与选定基线图。
- 未删除任何行为测试；两个测试文件只做等价定位适配，`CapabilityLibraryPage.test.tsx` 是净增 4 条断言。
- `git diff --check` 通过，无空白错误。
- 最终 `git status --short` 只有 26 个已跟踪文件被修改（全部在 `frontend/src` 与 `frontend/tests`）+ 3 个本轮文档/证据未跟踪目录；`tasks/capability-center-screenshots/` 的 5 张 PNG 无 diff。
- 未提交、未推送、未合并、未发布；未进入 Batch 4–6；主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 全程未修改。

## 12. Codex 复核 findings 的闭环记录（closure-only）

| Finding | 处置 | 证据 |
|---|---|---|
| **P1-1** 必过 E2E 仍为退出码 1 | **已关闭**。三条陈旧断言只改测试定位（§8 逐条列出改了什么、保留了什么），未为测试改任何产品逻辑 | 完整 `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` → `17 passed`，退出码 **0** |
| **P1-2** 测试副作用污染 diff | **已关闭**。5 张已跟踪截图在最后一次 E2E 后 `git checkout` 精确恢复为 HEAD 版本 | `git status --short` 不含这 5 个文件；`git diff --stat -- tasks/capability-center-screenshots/` 为空。before/after 证据目录保留 |
| **P1-3** `/my-skills` 与基线的视觉差距 | **已关闭**：(a) 三个动作 → 32×32px 轻边框图标按钮、既有表面、无阴影；(b) 说明 `text-caption` → `text-body`（14px），仍两行、与图标左边缘对齐、卡片 144px；(c) 类别→图标/语义色确定性映射，只读 `display.category`；(d) 关系 Select 加 `·` 分隔 | §4 量测表（32x32 / `box-shadow: none` / 14px / 5 组语义色 / 144px / 4 列 / 无溢出 / 0 console）+ `after-1440/` 6 张截图 |
| **P1-3 附带项**「删除已不再使用的 `PRESENTATION_OPTIONS` import」 | **不成立，未采纳**。该 import 仍是 load-bearing：`CapabilityLibraryPage.tsx` 的 `activeFilterLabels` 用它把当前 `presentation` 解析成「当前筛选」状态栏里的中文标签。删除后 `npx tsc --noEmit` 直接报 `TS2552: Cannot find name 'PRESENTATION_OPTIONS'`（已实测），且会让「当前筛选」丢掉展示类型标签 | 已在 import 处加注释说明其去向；`npx tsc --noEmit` 退出码 0 |
| **P1-4** Results 与最终事实一致 | **已关闭**。§4 换成闭环后重新捕获的量测、§6 补齐 8'/9 的实际做法、§7 第 5 项改为退出码 0/17 passed、§8 重写为「只改测试定位」、§9 改为「副作用已清理」、§10 移除「未修」条目 | 本文档 |

### 闭环后重新运行的全部命令（cwd = `frontend/`，逐条真实退出码）

| 命令 | 退出码 |
|---|---|
| `git diff --check`（cwd = 仓库根） | 0 |
| `npx tsc --noEmit` | 0 |
| `npm run test:capability-center` | 0 |
| `npm run test:phase0-capabilities` | 0 |
| `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` | **0**（17 passed） |
| `npm run build` | 0 |
| `npm run test:route-ledger` | 0 |
| `npm run test:artifacts` | 0 |
| `npm run test:document-distillation-phase-c` | 0 |
| `npm run test:capability-matrix` | 0 |
| `npm run test:workflow` | 0 |

### 闭环后的截图证据路径

- `tasks/frontend-ui-visual-refresh-results/after-1440/my-skills-{admin,member,viewer}-{desktop-1440x1024,mobile-390x844}.png`（6 张，均由本工作树 `:3200` 实例重新渲染）
- 对照：`before-1440/`（同 6 张）、`before/`（E2E 四视口 + filtered）、`../frontend-ui-visual-refresh-baseline-2026-07-26/my-skills-selected-baseline.png`
