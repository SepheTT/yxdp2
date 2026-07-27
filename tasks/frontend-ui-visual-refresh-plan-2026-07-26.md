# 全站前端 UI 视觉统一执行计划

状态：`APPROVED_FOR_IMPLEMENTATION`（Claude closure review：`APPROVE`，2026-07-27）
日期：`2026-07-26`，修订于 `2026-07-27`
当前分支：`main`
当前代码快照：`HEAD = main = origin/main = 6af925cabf322fa5c62ff8eaa355f3d1c0a678ac`；Batch 0 开始时必须重新现场记录，不能把本行当作永久基线。
授权边界：用户已授权在 Plan 通过严格审查后，以 Claude 闭环在隔离工作树实施；不授权提交、推送、合并或发布。

## 1. 目标与完成条件

### 唯一目标

在不改变产品行为的前提下，将现有前端统一到已选定的视觉语言：

- 保留当前代码配色：深墨蓝 Sidebar、雾蓝页面、白色卡片、钴蓝主色、冰青辅助色。
- 保留新版 Sidebar 的任务优先结构和完整 UI/UX。
- 使用紧凑、轻边框、低阴影、清晰层级的页面和卡片语言。
- 只改变用户看到的样式、排版和同一功能的视觉承载方式。

选定的视觉基线：

[my-skills 选定效果图](./frontend-ui-visual-refresh-baseline-2026-07-26/my-skills-selected-baseline.png)

### 可验证的完成条件

1. 当前 70 个 `page.tsx` 路由全部进入可核对的 Route Ledger，并归属到明确的页面家族、页面壳、角色和 Feature Flag 组合；Ledger 与实时 `page.tsx` 集合双向求差为 0。
2. 所有可访问页面使用同一套颜色、字体、间距、圆角、边框、阴影和控件状态。
3. Sidebar、Header、移动导航、搜索、表单、表格、卡片、弹窗、空状态和加载状态视觉一致。
4. API 调用、URL、查询参数、权限、Feature Flag、数据源、事件处理和业务文案语义不变。
5. 改造前后，同一角色和 Feature Flag 组合下，路由、Handler、筛选可达性和可执行动作一致。已批准的信息承载调整只有两项：(a) `/my-skills` 的四个关系摘要按钮移入“全部关系”筛选，`created / installed / system / shared` 的筛选值和 facets 计数仍可见；(b) 卡片正文按第 2.3 节收敛为图标、名称、两行说明和真实动作，分类、关系标签、输入、输出摘要从卡片移除。除“智能体 / 技能”展示形态必须保留 accessible 文本外，被移除的四类卡片信息不要求 `sr-only` 兜底。
6. TypeScript、构建、相关既有测试和浏览器验收全部通过。
7. 验收完成后停止，不顺带重构业务逻辑或扩展设计系统。

## 2. 冻结的视觉基线

### 2.1 继续使用当前代码令牌

视觉稿不引入第二套主题。以下现有令牌是实现基线：

| 角色 | 当前值 |
|---|---|
| 页面背景 | `#EEF4FB` |
| 主文字 | `#0F1C2E` |
| 主操作色 | `#1B5FE0` |
| Sidebar | `#0C2743` |
| Sidebar 精度色 | `#33C6DD` |
| 次级表面 | `#E7EFFA` |
| 抬升表面 | `#F4F8FE` |
| 主卡片 | `#FFFFFF` |
| 次级文字 | `#5A6B82` |
| 焦点环 | `#2BB8CE` |

字体继续使用当前 `Space Grotesk`，中文沿用 `PingFang SC` 等现有 fallback。基础字号继续以 14px 为正文中心，不引入新字体。

除本计划明确列出的三个全局阴影值外，`:root`、`.dark` 和 `tailwind.config.ts` 中的颜色、字体、字号、间距、圆角、语义色和动画令牌全部只读；不新增令牌。三个阴影令牌定义在 `:root`，`.dark` 当前没有覆盖，因此改动同时作用于 Light 与 Dark；不得为本轮新增 `.dark` 阴影覆盖。

本轮允许调整的阴影值固定为：

| 令牌 | 目标值 |
|---|---|
| `--shadow-sm` | `0 1px 2px rgba(15, 42, 80, 0.045)` |
| `--shadow` | `0 6px 18px rgba(15, 42, 80, 0.06)` |
| `--shadow-lg` | `0 14px 36px rgba(15, 42, 80, 0.10)` |

### 2.2 视觉使用规则

- 页面层级优先依靠间距、对齐和字体，不依靠多层卡片。
- 默认使用 1px 冷灰蓝边框；阴影以现有 `shadow-sm` 为主。
- `shadow` 和 `shadow-lg` 仅用于真正需要浮层语义的 Dialog、Popover、Dropdown。
- 圆角保持现有 8 / 12 / 16px 体系，不增加超大圆角。
- 彩色语义图标只作为小面积识别；大面积主色仍为钴蓝与冰青。
- 不使用渐变背景、玻璃拟态、重阴影、纯黑大面积背景或额外装饰插画。
- Header 改为不透明的现有页面表面色并移除 `backdrop-blur`；未被引用的 `.glass` / `.glass-subtle` 存量定义本轮不删不改。

### 2.3 效果图的规范边界

效果图约束以下内容：

- 页面、标题、筛选、卡片网格的视觉层级和紧凑密度。
- 当前代码配色、轻边框、低阴影、图标小面积彩色识别。
- 卡片信息只保留图标、名称、两行说明和真实动作；说明从卡片内边距起始，与左侧图标对齐。
- Desktop 的四列卡片节奏，以及筛选区不再被七个统计卡片占据。

以下区域不以效果图为产品真源，必须以当前代码和真实数据为准：

- 效果图在“智能体 0 / 技能 532”的纯技能数据中仍给卡片画了“查看详情”图标，这是非规范示意。纯技能卡没有现成详情动作时不得显示该图标。
- `CapabilityManagementToolsMenu`、角色/Feature Flag 控制的 Header 动作、不可启动原因和分页状态即使效果图未画出也必须保留。
- 动作图标数量由每条数据的真实 `launchHref`、`detailHref` 和 lifecycle 权限决定，不要求固定为三个。
- Batch 6 对比截图时，以上代码事实造成的差异视为符合基线，不是视觉偏差。

## 3. 绝对不变的产品契约

以下内容不在本计划的修改权限内：

- `backend/**`、数据库、Worker、任务编排和运行时。
- API 路径、请求参数、返回类型、轮询、SSE 和错误语义。
- 登录、角色、权限、Feature Flag 和路由可见性。
- Sidebar 的导航顺序、最近任务来源、折叠状态、移动端状态和退出登录。
- Chat 的消息发送、流式渲染、附件、产物、会话和任务语义。
- Skill 的启动入口、运行 Shell、生命周期操作和证据链。
- 表单校验、筛选语义、分页语义、CRUD 和确认流程。
- 产品能力注册表及其路由所有权。
- `/my-skills` 管理工具的 10 个永久治理入口、两段分组顺序，以及 `product_registry_v1` 开启时追加的“能力矩阵”入口。

实现时禁止修改 `frontend/src/lib/api.ts`、`frontend/src/lib/product-capability-registry.json`、认证上下文或后端文件来迁就视觉稿。

## 4. 当前代码事实

- 前端共有 70 个页面路由。
- 全局认证后壳由 `ClientLayout → SidebarLayout → AppSidebar / SidebarInset` 持有。
- `chat_first` 用户不使用全局 Sidebar，Chat 有独立布局。
- Skill Studio 的上层 `layout.tsx` 持有 Feature Flag / `notFound()` 门控，Flow 的下层 `flow/layout.tsx` 持有 `@xyflow` 样式；两层都不可因视觉改造合并或改行为。
- 全局视觉令牌集中在 `frontend/src/app/globals.css` 与 `frontend/tailwind.config.ts`。
- 公共页面框架集中在 `Header`、`Main`、`Sidebar` 和 `MobilePrimaryNav`。
- 公共控件分布在 `frontend/src/components/ui/` 与 `frontend/src/components/shared/`；后者当前有 6 个文件，包含 `EmptyState`、`PageSectionCard`、`SectionSkeleton`、`ListToolbar`、`StructuredResultPreview` 和 `DebugInfoPanel`。
- Global Search 使用 `ui/command.tsx`，Toast 同时存在 `components/Toast` 与 `ui/sonner.tsx` 两套实现；本轮只统一视觉，不合并实现。
- `/my-skills` 的真实页面所有者是 `CapabilityLibraryPage`。
- `/my-skills` 的管理员治理入口所有者是 `CapabilityManagementToolsMenu`。

因此实施顺序必须从共享所有者向页面扩散，不能逐页复制 className。

## 5. 页面家族与覆盖范围

| 页面家族 | 路由范围 | 主要视觉对象 |
|---|---|---|
| 公共入口 | `/`、`/login`、`/settings`、`/search` | 首页、登录、个人设置、全局搜索 |
| 对话与任务 | `/chat/**`、`/general-tasks`、`/scheduled-tasks/**`、`/skill-runs/**`、`/status/skill-runs-maintenance` | 对话壳、会话列表、任务列表、状态和时间线 |
| 能力浏览 | `/my-skills`、`/market`、`/agents/**` | 筛选、能力卡片、市场卡片、智能体详情 |
| 能力运行 | `/skills/[skillId]/**`、`/skill-run/[skillId]` | 启动页、Chat、Run、Case、Workspace、编辑页 |
| Skill Studio | `/skill-studio/**` | 创建入口、Prompt、Flow、Chart、Eval 和 Benchmark |
| 知识与文档 | `/library`、`/kb`、`/kb-submissions`、`/rule-assets`、`/document-distillation/**` | 文件列表、预览、Drawer、知识状态、文档工作区 |
| 管理中心 | `/platform-config/**`、`/users`、`/departments`、`/admin-settings`、`/audits` | 管理目录、配置页、表格、详情和状态面板 |
| 能力治理 | `/skills`、`/skills/agent-exposure`、`/skills/capability-catalog`、`/skills/nl-author`、`/skills/type-registry`、`/admin-market`、`/releases`、`/skill-assets`、`/skill-packages/**`、`/skill-platform/capabilities` | 管理表格、表单、目录和发布状态 |
| 平台运维 | `/sandbox`、`/sandbox-settings`、`/external-apis`、`/external-tenants`、`/nanobot-config` | 配置表单、诊断、状态和确认流程 |
| 临床点评 | `/reviews/**` | 点评列表、新建、批量和报告详情 |
| 兼容入口 | `/agents`、`/writing` 等兼容路由 | 只验证跳转与最终页面，不改兼容语义 |

## 6. 实施批次

### Batch 0：建立真实基线

只读完成以下工作：

1. 由只读的 `frontend/src/lib/product-capability-registry.json` 导出生成 `tasks/frontend-ui-visual-refresh-results/route-ledger.md`。Registry 现有字段作为 route、sourceFile、audience、accessProfiles、Feature Flag 的唯一真源，本轮只为 Ledger 派生补充“页面家族”和“页面壳”两列。
2. 直接运行现有 `npm run test:route-ledger`，以 `frontend/scripts/check-product-capability-registry.ts` 已实现的 physical pages ↔ tracked pages ↔ registry 双向差集、重复检测和 Flag 审计作为 70 路由门禁；不新写路由校验脚本，不修改 Registry。
3. 捕获代表性页面的改造前截图，包含 Desktop 1440×1024 和现有 Mobile 390×844 状态。
4. 记录每个待改公共组件的现有交互、ARIA、URL 和网络请求。
5. 使用现有本地数据，不新建测试业务数据，不修改数据库。

完成条件：Route Ledger 双向求差为 0，并且能够说明每个视觉修改由哪个共享所有者负责、哪些页面需要例外处理。Batch 0 不修改产品代码、数据库或运行状态。

### Batch 1：全局令牌与页面壳

本批涉及文件（读写权限见下）：

- `frontend/src/app/globals.css`
- `frontend/src/components/layout/header.tsx`
- `frontend/src/components/layout/main.tsx`
- `frontend/src/components/ui/sidebar.tsx`
- `frontend/src/components/layout/app-sidebar.tsx`
- `frontend/src/components/layout/nav-group.tsx`
- `frontend/src/components/layout/mobile-primary-nav.tsx`

约束：

- `globals.css` 只允许把 `--shadow-sm / --shadow / --shadow-lg` 改为第 2.1 节的固定目标值；`tailwind.config.ts` 只读核对，不修改。
- 颜色值保持第 2 节的当前代码配色，禁止新增 token。
- 优先减少页面对中强阴影的使用，不全局重写语义色。
- 新版 Sidebar 是本轮设计语言来源。`app-sidebar.tsx`、`ui/sidebar.tsx`、`nav-group.tsx` 默认只读；仅当页面壳接缝出现可复现视觉问题时允许改 className，且不得改变其当前深墨蓝视觉、尺寸和任务优先结构。
- Header 使用不透明页面表面色并移除 `backdrop-blur`；不改全局搜索和新建任务处理函数。
- 开始本批前必须重新读取 `app-sidebar.tsx`，不能覆盖其他工作树中的并行 Sidebar 设计。
- 移动端沿用当前入口数量和 `chat` Flag 语义。

完成条件：换壳后所有页面仍能访问，Sidebar 展开/收起和移动导航保持原行为。

### Batch 2：公共 UI 组件

按真实使用频率统一以下现有组件和视觉 owner：

- Button、Input、Textarea、Select、Checkbox、Switch、Radio。
- Card、Badge、Alert、Skeleton、EmptyState。
- Table、分页、Tabs。
- Dialog、AlertDialog、Dropdown、Popover、Tooltip、Sheet。
- `ui/command.tsx`、`ui/sonner.tsx`、Avatar、Separator、ScrollArea。
- `components/shared/` 的 6 个现有组件；只处理 Route Ledger 证明被当前页面使用的视觉状态。

规则：

- 不创建第二套 `V2` 组件。
- 不改受控/非受控状态、事件签名和表单字段。
- 图标按钮必须保留或补齐现有动作的 `aria-label`。
- 危险、警告、成功和禁用状态保持原语义颜色及可读性。
- 两套 Toast 只统一样式，禁止趁机合并 Provider、事件或状态实现。

完成条件：页面家族可以通过公共组件获得大部分视觉变化，不需要逐页复制样式。

### Batch 3：`/my-skills` 首个验收切片

以第 2.3 节定义的效果图规范边界为直接视觉目标，修改 `CapabilityLibraryPage` 的呈现：

1. 删除标题下方说明文字。
2. 保留 `全部 / 智能体 / 技能` 作为唯一展示类型入口，使用带 facets 计数、`aria-pressed` 状态的轻量按钮；其容器继续使用 `aria-label="能力摘要"`。删除筛选行中语义重复的“按展示类型筛选” Select，但不删除 `presentation` Query 参数或 `updateQuery()` 分支。
3. 不再单独展示“我创建的 / 已安装 / 全院可用 / 已共享”摘要按钮。四种关系继续复用现有“按关系筛选” Select、`RELATION_OPTIONS` value 和 `updateQuery()`；下拉项显示对应 facets 计数，因而筛选能力和计数信息都不丢失。
4. 保留搜索、关系、分类、搜索按钮、当前筛选状态、清除筛选和分页。清除按钮继续保留 accessible name `清除筛选，查看全部能力`，视觉文字可以显示为“清除筛选”。
5. `CapabilityManagementToolsMenu` 的存在性、10 个永久 href、两段分组顺序、角色门控，以及 `product_registry_v1` 开启时追加的“能力矩阵”保持不变；效果图未画出它，此处以代码为准。
6. 卡片网格采用 Mobile 1 列、`md` 2 列、`xl` 4 列；加载 Skeleton 使用相同列数、相同紧凑高度和 4 的倍数数量，避免加载与结果跳变。
7. 卡片移除 292px 高度和 Footer 分区，Desktop 目标高度为 140–152px；图标、标题、真实动作位于第一行，最多两行的说明从卡片左内边距开始，与图标左边缘对齐。
8. 移除展示类型 Badge、分类/使用方式/关系标签、输入和产出；只为“智能体 / 技能”展示形态保留 `sr-only` 文本或等价 accessible name，不可只依赖 `aria-hidden` 图标。
9. “开始使用”“查看详情”和管理动作改为图标承载，但继续复用现有 `href`、Handler 和 Dropdown；各动作必须保留 accessible name `开始使用`、`查看详情`、`管理 {name}`。
10. 不可启动卡片保留锁定图标和真实、可见的不可用原因（例如 `只读，可浏览`），不得用无文本假图标代替。

严格行为规则：

- Agent 已存在 `detailHref` 时可显示“查看详情”图标。
- Skill 当前没有现成详情动作时，不为了与效果图凑齐三个图标而新增路由或点击行为。
- 不显示不可点击的假图标。
- 不可启动状态继续显示真实不可用原因或具备可访问名称的锁定状态。
- 管理、分享、归档、删除、卸载等 lifecycle 菜单项及确认 Dialog 完整保留。

允许同步修改的前端 UI 测试仅限于适配新的等价控件：

- `CapabilityLibraryPage.test.tsx`：继续断言 `aria-pressed={active}`、当前筛选、清除筛选、管理工具 owner 和禁止项；只允许更新已经被新视觉结构替代的源码定位。
- `CapabilityLibraryPage.actions.dom.test.tsx`：继续通过 `[aria-label="能力摘要"]` 挂载真实页面，并完整保留管理员治理入口、角色和 Flag 断言。
- `tests/e2e/capability-center.spec.ts`：展示类型测试从旧 Select 改为新的 `aria-pressed` 类型按钮；关系摘要按钮测试改为关系 Select 的等价选中状态与 facets 计数；键盘顺序改为删除重复 Select 后的真实顺序。
- 不得删除任何启动、详情、viewer、lifecycle、管理中心、URL Query、viewport、键盘或兼容路由测试。`只读，可浏览` 继续作为可见文本断言。

完成条件：视觉接近选定效果图，同时筛选、分页、启动、详情、管理和生命周期操作语义不变。

### Batch 4：核心成员路径

依次处理：

1. `/`、`/chat/**`
2. `/my-skills`、`/market`、`/agents/**`
3. `/library`
4. `/scheduled-tasks/**`、`/skill-runs/**`
5. `/skills/[skillId]/**`

每完成一个页面家族即执行本家族测试和浏览器验收，不积累到最后一次性修复。

### Batch 5：创作、知识和管理工作区

依次处理：

1. Skill Studio 及 Prompt / Flow / Chart / Eval。
2. 文档知识、文档蒸馏、知识库和规则资产。
3. 管理中心、人员、能力治理、发布和运维页面。
4. 临床点评页面。

高密度工作区只映射颜色、边框、字体和控件状态，不强行套用 `/my-skills` 四列卡片布局。

完成条件：工作区信息密度和操作顺序保持原状，但视觉属于同一产品。

### Batch 6：全站收口

1. 只清理本轮 diff 新增的局部硬编码颜色、重复阴影和重复圆角；存量文件不做无上界扫描或顺手清理。
2. 检查 Light Mode 全站一致性。
3. 当前 `context/theme-provider.tsx` 使用 `forcedTheme="light"`，应用内没有 Dark Mode 入口。本轮不得修改 ThemeProvider 或主题行为：先用 diff 证明 `globals.css` 的 `.dark` 段没有新增或修改阴影覆盖；如需视觉取证，只允许在浏览器 DevTools 临时给 `<html>` 加 `dark` class，截一个卡片页和一个含 Dialog 或 Dropdown 的页面，不把该临时状态写入代码。
4. 生成改造后截图，与选定视觉基线和改造前截图对比。
5. 输出 Results 文档，记录实际修改文件、测试、浏览器证据和明确剩余项。

## 7. 验收与测试

### 7.1 必须通过

```bash
cd frontend
npx tsc --noEmit
npm run test:phase0-capabilities
npm run test:capability-center
npm run test:e2e:capability-center
npm run build
```

### 7.2 按受影响页面家族追加

```bash
npm run test:artifacts
npm run test:workflow
npm run test:document-distillation-phase-c
npm run test:library-document-knowledge
npm run test:skill-assets
npm run test:capability-matrix
```

只运行与本批次相关的既有测试；不为纯视觉改造建立新的测试平台。允许为新视觉结构更新现有前端 DOM / E2E 定位，但不得删除行为覆盖或降低断言语义。

### 7.3 浏览器验收

浏览器取证必须来自隔离工作树自己的前端实例：

1. 在隔离工作树的 `frontend/` 内执行 `npm ci`，再以 `npm run dev -- --port 3200` 启动；该脚本会使用独立的 `.next-dev-3200`。
2. 截图和人工验收前同时确认地址栏端口为 `3200`，并核对该端口监听进程的 cwd 属于隔离工作树；不得使用主工作区的 `3000`。
3. E2E 使用独立端口：先确认 `3102` 没有遗留监听，再以 `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` 运行，禁止 `reuseExistingServer` 复用旧页面。如果 `3102` 被其他合法进程占用，选择一个确认空闲的新端口并同步设置 `PLAYWRIGHT_BASE_URL`，不得停止不属于本工作树的进程。

该 E2E 已有 `/my-skills` 筛选、启动、viewer、viewport 溢出和键盘可达覆盖；人工只补充它未覆盖的视觉项。

固定浏览器矩阵：

| 路由 | 角色 / Access Profile | Feature Flag |
|---|---|---|
| `/my-skills` | admin / standard | `skill_market`、`skill_studio`、`product_registry_v1` 开 |
| `/my-skills` | member / standard | `skill_market`、`skill_studio` 开 |
| `/my-skills` | viewer / standard | 使用现有 viewer fixture |
| `/chat` 与一个现有会话 | member / standard | `chat` 开 |
| `/chat` | member / chat_first | `chat` 开 |
| `/library`、`/document-distillation`、`/platform-config` | 当前代码允许访问的 admin fixture | 对应 Flag 按 Route Ledger |
| `/skill-studio/flow/[skillId]` | admin / standard，使用现有安全 skill | `skill_studio` 开 |
| `/reviews` 与一个现有详情 | 当前代码允许访问的角色 | 按 Route Ledger |

每个页面家族至少选一个 Route Ledger 中的可访问代表页，在 Desktop 1440×1024 验收；`/my-skills`、`/chat`、`/library` 追加 Mobile 390×844。必须验证：

- Sidebar 展开、收起、选中态、最近任务、账户菜单。
- Global Search 和新建任务。
- `/my-skills` 类型筛选、关系筛选、分类、搜索、清除、分页和卡片动作。
- Chat 输入、消息、附件和产物区域没有被视觉层遮挡。
- 表格、Dialog、Dropdown、Drawer 和 Toast 的正常、禁用、错误状态。
- Desktop 1440×1024 无横向溢出。
- Mobile 390×844 保持现有导航和核心操作可用。
- 代表性页面无新增 console error/warning。

动态路由使用现有本地数据中的安全记录验证，不创建或删除业务记录。

## 8. 脏工作区与并行开发保护

计划开始时已存在用户修改和未跟踪文件，包括：

- `tasks/chat-ui-conversation-first-evidence/*.png`
- `tasks/sidebar-task-first-navigation-and-lazy-task-creation-plan-2026-07-25.md`
- `.superpowers/`
- `tasks/platform-config-management-directory-audit-2026-07-25.md`

这些内容均不属于本计划。实施前必须重新读取 Git 状态；不得覆盖、恢复、删除、格式化或顺带提交它们。若并行改动进入同一 UI 文件，必须重新读取并重新判断，不能按旧快照覆盖。

Plan 通过后，实施必须使用以下隔离机制：

1. 从实施当时重新获取并确认的干净 `origin/main` 创建分支 `codex/frontend-ui-visual-refresh`。
2. 创建工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh`；主工作区全程不修改产品文件。
3. 把本 Plan 和选定基线图复制到隔离工作树后再开始 Batch 0。
4. Batch 1 前重新读取 `components/layout/app-sidebar.tsx`、`components/layout/nav-group.tsx` 和 `globals.css`；Batch 5 前重新读取 `components/library/**`、`components/document-distillation/**`、`app/(admin)/platform-config/**` 的当前版本。
5. 发现并行分支已触及同一文件时先停止该文件的修改并报告；不得按旧内容覆盖。
6. 不得停止、重启或改动主工作区当前在 `127.0.0.1:3000` 上的前端实例。
7. 提交、推送、合并和发布需另行授权。

## 9. Now / Later / Not needed

### Now

- 当前 Light Mode 的全站视觉统一。
- 新版 Sidebar、Header、公共组件和 70 个路由的页面家族覆盖。
- `/my-skills` 作为首个视觉和功能验收切片。
- 既有 Desktop 与 Mobile 行为保持。

### Later

- Dark Mode 的独立视觉基线与全站重新设计。
- 非阻塞的动效细化。
- 在真实使用反馈基础上的页面 UX 重构。

以上内容需要单独目标和单独批准，不能借本次 UI 改造进入。

### Not needed

- 新设计组件库或 UI 框架。
- 新字体、图标库、动画库或主题服务。
- 后端、数据库、API、路由、权限和业务逻辑修改。
- 为了效果图统一而创造不存在的卡片动作。
- 全站页面结构重构。

## 10. 已确认的实施授权与停止条件

用户已经确认：

1. 本计划和第 2.3 节限定后的选定效果图共同构成实施基线。
2. 卡片动作以现有真实功能为准，不为了视觉上固定三个图标而新增交互。
3. “我创建的 / 已安装 / 全院可用 / 已共享”是关系筛选；允许从独立摘要按钮移入搜索筛选区，但筛选值和 facets 计数必须保留。
4. 卡片只保留图标、名称、两行说明和真实动作；分类、关系标签、输入、输出摘要从卡片移除。
5. 删除 `/my-skills` 标题下方说明文字。
6. Plan 通过严格审查后，由 Claude 在隔离工作树开发，Codex 独立复核并把 findings 交回 Claude，直到 READY。

停止条件：

- 70 个路由的 Route Ledger 双向求差为 0。
- 所有批次完成，必需测试和固定浏览器矩阵通过，Results 文档记录证据。
- 没有跨越 UI 表现层的 diff，没有新增交互、路由、API、依赖或设计系统。
- 达到以上条件立即停止；Dark Mode 重做、业务重构、存量硬编码清理、响应式重构和额外动效全部留在 Later。
