# 全站前端 UI 视觉统一 — Batch 4 执行结果

日期：`2026-07-27`
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh`
分支：`codex/frontend-ui-visual-refresh`
基线 SHA：`6af925cabf322fa5c62ff8eaa355f3d1c0a678ac`（`git rev-parse HEAD` 与 `origin/main` 一致，本轮未 merge / rebase / commit / push）
执行范围：Plan 的 **Batch 4「核心成员路径」**。Batch 5–6 未开始。
主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 全程未修改；其 `:3000` 实例全程未使用、未停止。

---

## 1. 本轮结论先行

Batch 0–3 的 token / shared-owner 改动**没有**覆盖 Batch 4 页面家族的主要视觉偏差。浏览器实测发现两类**系统性失效的 Tailwind 类名**，它们让"细冷色描边"在全站退化成 Tailwind 预检默认的暖灰 `#E5E7EB`：

| 缺陷 | 证据 | 影响 |
|---|---|---|
| **D1**：`border-border-faint` / `border-border-loud` / `divide-border-faint` **不是有效类名**（Tailwind 配置里 `borderColor` 扩展的键是 `faint` / `loud`，正确写法是 `border-faint` / `border-loud` / `divide-faint`） | 浏览器活体探针：`border-border-faint` → `rgb(229,231,235)`；`border-faint` → `rgba(163,183,210,0.46)`；`divide-border-faint` → `rgb(229,231,235)`；`divide-faint` → `rgba(163,183,210,0.46)` | 全仓 555 处 + 7 处，含**全局 Header 的底部发丝线**、Card、Table、ListToolbar、PageSectionCard 等共享 owner |
| **D2**：`var()` 形态的颜色令牌**不支持 Tailwind 透明度修饰符**（`/NN`） | 同一探针：`border-primary/20` → `rgb(229,231,235)`；`bg-primary/10` → `rgba(0,0,0,0)`；`bg-background/80` → `rgba(0,0,0,0)`；`border-danger-border/60` → `rgb(229,231,235)`；不带修饰符的 `border-primary` / `border-danger-border` 均正常 | 带 `/NN` 的边框静默退回暖灰，带 `/NN` 的背景静默变透明 |

本轮**只修 D1，以及 D2 中"渲染成暖灰边框"的那一半**（把 `/NN` 去掉，回到既有语义 token）。D2 中"背景变透明"的那一半**不修**：透明不是越界颜色，改成实色等于凭空加视觉，超出"只统一颜色/边框/字体/阴影/圆角/控件状态"的授权。

修完后，Batch 4 全部代表页在严格口径下的暖灰边框元素数降到 **0**（口径定义与改造前基数见 §4.4；仍存在的两类残留已在 §4.4 逐个交代）。

---

## 2. Owner 覆盖审计（Batch 4 五个页面家族）

先按路由找真实 owner，再判断"Batch 0–3 是否已覆盖"，只有实测仍不一致才改。

| # | 页面家族 | 路由 | 真实 owner | Batch 0–3 是否已覆盖 | 本轮处置 |
|---|---|---|---|---|---|
| 1 | 首页 | `/` | `app/page.tsx` | **否**：22 处暖灰边框（含 `divide-border-faint` 列表分隔线） | 修 D1（含 `divide-*`） |
| 1 | 对话 | `/chat`、`/chat/[sessionId]` | `chat/layout.tsx` + `components/chat/**`（`NewTaskComposer`、`ChatView`、`ChatInputArea`、`ArtifactPanel`、`AssistantTurnCard`、`ChatSessionSidebarNav`、`RunHistoryDrawer`、`RunProgress`、`DocumentGroundedAnswer`、`rich-artifacts/*`） | **否** | 修 D1；`ChatShellHeader` 另修（见 §3.2） |
| 2 | 能力浏览 | `/market` | `app/(reviewer)/market/page.tsx` | **否**：38 处暖灰（宽松口径上限，见 §4.4） | 修 D1 |
| 2 | 能力浏览 | `/my-skills` | `CapabilityLibraryPage.tsx`（Batch 3 已验收） | 部分：卡片边框已是 `--border`，但 18 个类别图标块因 D2 是暖灰 + 无底色 | 只做 D1 + D2 边框修正，**不重做布局/信息结构**（见 §3.4） |
| 2 | 能力浏览 | `/agents`、`/agents/[skillId]` | `/agents` 是 redirect（→ `/my-skills?presentation=agent`，实测跳转正确）；`/agents/[skillId]` 无越界写法 | 是 | **不改**；详情页无安全记录，无法取证（见 §6） |
| 3 | 知识与文档 | `/library` | `app/(admin)/library/page.tsx` + `library.css` + `components/library/**` | **否**：33 处暖灰（宽松口径上限）；三个内容面板**完全没有背景**、阴影是中性黑 | 修 D1 + `library.css`（见 §3.3） |
| 4 | 任务与运行 | `/scheduled-tasks`、`/scheduled-tasks/[taskId]` | 两个 `page.tsx` + `components/scheduled-tasks/TaskDialog` | **否**：暖灰 + 失效渐变 + 无效 `backdrop-blur` | 修 D1 + §3.1 |
| 4 | 任务与运行 | `/skill-runs`、`/skill-runs/[runId]` | `components/skill-run/SkillRunsBoardPage`、`SkillRunDetailPage` → `components/review-detail/**`、`components/workflow/WorkflowTracePanel`、`components/RunReportTableBatch` | **否**：19 / 38 处暖灰 | 修 D1；`PlatformContextSection` 两处裸 `border` 补 token |
| 5 | 能力运行 | `/skills/[skillId]/**` | `components/skill-run/UnifiedSkillRunPage`（`/run`、`/case`）、`SkillWorkspacePage`、`app/skills/[skillId]/page.tsx`（静态兜底页）、`/chat`（resolve 后 redirect）、`/edit` | **否**：`/run` 65 处暖灰（宽松口径上限，见 §4.4） | 修 D1 |

**判定为"已被覆盖、不需要改"的**：`/agents/[skillId]`、`/skills/[skillId]`、`/skills/[skillId]/edit`、`/skills/[skillId]/case`（与 `/run` 同 owner）、`/skills/[skillId]/workspace`（redirect）、`/skill-runs` 的 `Input`/`Select`/`Table`/`Badge`（Batch 2 已统一）。

**修改是"从共享 owner 向页面扩散"的**：`ui/card.tsx`、`ui/table.tsx`、`ui/badge.tsx`、`ui/button.tsx`、`ui/command.tsx`、`shared/{ListToolbar,PageSectionCard,DebugInfoPanel,StructuredResultPreview}.tsx`、`layout/header.tsx`、`layout/mobile-primary-nav.tsx` —— 这 11 个文件的 D1 修正同时惠及全部 70 条路由，不需要逐页复制。

**Sidebar owner 未改**：`components/layout/app-sidebar.tsx`、`components/ui/sidebar.tsx`、`components/layout/nav-group.tsx` 在本轮 diff 中不出现（`git diff --name-only` 已核）。

---

## 3. 实际修改（71 个文件，其中 45 个是 Batch 4 新增）

### 3.1 D1/D2 类名修正（本轮主体）

一次确定性的类名改写，**不改语义、不改颜色意图**：

- `border-border-faint` → `border-faint`
- `border-border-faint/55` → `border-faint`（`/55` 同样失效）
- `border-border-loud` → `border-loud`
- `divide-border-faint` → `divide-faint`
- `border-success-border/60` → `border-success-border`；`border-danger-border/60` → `border-danger-border`（scheduled-tasks 两个统计卡）

范围 = **共享 owner + Batch 4 页面的实际 import 闭包**（用脚本从 17 个 Batch 4 路由文件出发算出 148 个文件的闭包，其中 18 个仍含失效类名）。全仓剩余 **301 处**留给 Batch 5，见 §7。

同时删除两处**已经死掉、且被 Plan §2.2 明令禁止**的写法（零视觉变化，实测确认改动前后 `getComputedStyle` 的 `background-image` 都是 `none`）：

- `scheduled-tasks/page.tsx` ×2、`[taskId]/page.tsx` ×2 的 `bg-[radial-gradient(...),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]` —— `hsl()` 套十六进制令牌是非法值，整条 `background-image` 被浏览器丢弃。
- 两个统计卡上的 `backdrop-blur` —— 其背景 `bg-*/NN` 因 D2 是透明，没有任何东西可以模糊。

`components/review-detail/PlatformContextSection.tsx` 两处裸 `border`（无颜色类）补成 `border border-faint`。

### 3.2 `ChatShellHeader`（chat_first 独占壳）

```
- <header className="border-b border-border-faint bg-background/90 backdrop-blur-md">
+ <header className="border-b border-faint bg-surface-raised">
```

依据 Plan §2.2「Header 改为不透明的现有页面表面色并移除 `backdrop-blur`」。Batch 1 只改了全局 `layout/header.tsx`，chat_first 走的是这个独立 Header，被漏掉。而且 `bg-background/90` 因 D2 实际渲染为**完全透明**——内容会直接从 header 下面透出来，这是真实的遮挡风险，不只是风格问题。

### 3.3 `app/(admin)/library/library.css`

| 选择器 | 改动 | 依据 |
|---|---|---|
| `.library-sidebar / .library-main / .library-detail` | `background:` 失效渐变 → `var(--card)`；`box-shadow: 0 1px 3px rgba(0,0,0,.04), 0 1px 2px rgba(0,0,0,.06)` → `var(--shadow-sm)` | 实测三个面板 `backgroundColor` = `rgba(0,0,0,0)`，即目录树/文件表/详情**直接坐在页面底色上**，而全站其他页面同类容器都是白卡片；中性黑阴影也不属于本轮冷色阴影令牌 |
| `.library-hero` | 删除失效渐变（本就渲染为 `none`）；`box-shadow: 0 12px 40px rgba(15,23,42,.06)` → `var(--shadow-sm)` | Plan §2.2「低阴影」「不使用渐变背景」 |
| `.library-pane-header` | `linear-gradient(...hsl(var(--card))...)` → `var(--surface-raised)` | 同上；`bg-surface-raised` 是 `ui/card.tsx` 卡头已用的表面 |
| `.library-hero-badge` | `hsl(var(--card) / 0.88)` → `var(--card)` | 非法值 |
| `.file-row-selected` | `var(--accent-light)`（= `#22B8C8` 满饱和青）→ `var(--accent)`（`#E4EEFB`） | 选中行整行铺满饱和青，违反 §2.2「彩色只作小面积识别」；`--accent` 是既有的选中态浅蓝表面 |

### 3.4 `/my-skills` 类别图标块（D2 收尾，非重做）

`CATEGORY_VISUALS` 里 10 个条目有 7 个用的是完整语义 token（`border-success-border bg-success-bg text-success-fg` 这类，**正常渲染**），只有 3 个 primary 条目用了 `border-primary/20 bg-primary/10`，因 D2 渲染成"暖灰边框 + 无底色"。同一张卡片网格里 18 个图标块和其它彩色图标块长得不一样，是可见的自相矛盾。

```
- "border-primary/20 bg-primary/10 text-primary"
+ "border-border bg-accent text-primary"
```

只用既有令牌，恢复 Batch 3 文档里写明的「小面积语义色识别」意图。**布局、信息结构、动作、accessible name、Query、Handler 一律未动**，`npm run test:capability-center` 与 17 条 E2E 全绿可证。

---

## 4. 浏览器取证

### 4.1 环境证据（端口 / cwd / 角色 / 数据）

| 项 | 值 |
|---|---|
| 启动前 `lsof -nP -iTCP:3200 -sTCP:LISTEN` | 无输出（`3200 FREE`） |
| 启动命令（cwd = 隔离工作树 `frontend/`） | `npm run dev -- --port 3200`，日志 `✓ Ready`，dist = `.next-dev-3200` |
| 监听进程 cwd（`lsof -p 2556`） | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh/frontend` ✅ |
| 主工作区 `:3000` | `lsof` 确认由 `node 51040` 持有，本轮**未连接、未停止** |
| 后端 | 本机既有 `127.0.0.1:8000`（`/health` = 200），**真实数据，非 mock** |
| 角色 | 通过真实 `/login` 页面以既有 `admin / admin123` 登录（`role=admin`、`access_profile=standard`），全程只读浏览 |
| 业务数据 | 全部使用库里已存在的记录，**未创建 / 修改 / 删除任何业务记录** |

取证脚本刻意放在仓库外（`/tmp/uivr-batch4-capture.mjs`、`/tmp/uivr-b4-scan.mjs`、`/tmp/uivr-b4-gray.mjs`、`/tmp/uivr-b4-probe.mjs`、`/tmp/uivr-b4-chatfirst.mjs`），不向仓库新增文件，也不是新的路由/校验脚本。

使用的真实记录：会话 `2df460c2-5350-4b57-8408-5a5610be8d39`、运行 `f2196d40-7f03-4851-af06-4e6ac57f79c5`、技能 `18fe115b-9344-43f2-8d6a-63cbbbdb7c09`（PPI点评）。

### 4.2 页面 / 视口 / 溢出 / console 矩阵

改造前：`batch-4/before-1440/`（17 张 + `metrics.json`）。改造后：`batch-4/after-1440/`（同 17 张 + `metrics.json`）。

| 家族 | 页面 | 视口 | 横向溢出（scrollWidth / innerWidth） | 新增 console error/warning |
|---|---|---|---|---|
| 1 | `/` | 1440×1024 | 1440 / 1440，无 | 0 |
| 1 | `/chat` | 1440×1024 + **390×844** | 1440/1440、390/390，无 | 0 |
| 1 | `/chat/[sessionId]` | 1440×1024 + **390×844** | 1440/1440、390/390，无 | 0 |
| 2 | `/my-skills`（回归） | 1440×1024 | 1440 / 1440，无 | 0 |
| 2 | `/market` | 1440×1024 | 1440 / 1440，无 | 0 |
| 2 | `/agents`（兼容跳转） | 1440×1024 | 1440 / 1440，无 | 1 条 **改造前就存在**：`Skipping auto-scroll behavior due to position: sticky or fixed`（before/after 完全一致） |
| 3 | `/library` | 1440×1024 + **390×844** | 1440/1440、390/390，无 | 0 |
| 4 | `/scheduled-tasks` | 1440×1024 | 1440 / 1440，无 | 0 |
| 4 | `/skill-runs` | 1440×1024 | 1440 / 1440，无 | 0 |
| 4 | `/skill-runs/[runId]` | 1440×1024 | 1440 / 1440，无 | 0 |
| 5 | `/skills/[skillId]` | 1440×1024 | 1440 / 1440，无 | 0 |
| 5 | `/skills/[skillId]/run` | 1440×1024 | 1440 / 1440，无 | 0 |
| 5 | `/skills/[skillId]/chat` | 1440×1024 | 1440 / 1440，无 | 2 条 **改造前就存在**：后端 422（该技能没有可用的会话入口，`resolvePinnedSession` 失败 → 页面渲染既有的错误卡）。before/after 逐字相同，与视觉改造无关 |

`metrics.json` 里同时记录了每页的 `gradients` 与 `blurred` 列表：改造后**全部为空数组**（`/scheduled-tasks` 改造前有 4 个 `backdrop-blur` 元素，改造后 0）。

### 4.3 chat_first 独占壳（`ChatShellHeader`）

库里存在 chat_first 账号（`cf_qa`、`vvv` 等），但**没有可用凭据，且不允许创建或修改账号**。因此采用与 Batch 0–3 同类的浏览器侧 mock：只把 `/auth/me` 的 `access_profile` 改写成 `chat_first`，其余请求仍打真实后端、用真实 admin 会话。证据：`batch-4/chat-first/`。

| 项 | desktop 1440×1024 | mobile 390×844 |
|---|---|---|
| `<header>` 存在 | 是 | 是 |
| `backgroundColor` | `rgb(244, 248, 254)`（= `--surface-raised`，**不透明**） | 同 |
| `backdropFilter` | `none` | `none` |
| 底部边框 | `rgba(163, 183, 210, 0.46)`（= `--border-faint`，不再是暖灰） | 同 |
| 全局 Sidebar | 不存在（独占壳保持） | 不存在 |
| `aria-label="任务导航"` | 可见 | 可见 |
| 输入框（composer） | 可见未被遮挡 | 可见未被遮挡 |
| 横向溢出 | 1440 / 1440，无 | 390 / 390，无 |
| console error/warning | 0 | 0 |

### 4.4 计算样式量化对比

**先声明口径，因为两把尺子不一样：**

- **严格口径**（`gray200-elements-after.txt`，脚本 `/tmp/uivr-b4-gray.mjs`）：把颜色和**该边真实的绘制宽度**配对，只统计 `≥8px` 的元素。一个只写 `border-b` 的元素，其 top/left/right 三边虽然报告预检默认暖灰，但宽度为 0、不落笔，不计入。**这是本节的权威指标。**
- **宽松口径**（`computed-style-scan-before-loose-metric.json`，改造前那一轮）：在 top/bottom/left 里取第一个非透明色，不检查该边是否有宽度，因此会把"只画了一条底边"的元素重复算成暖灰。**它高估了缺陷数量**，仅可用来看颜色分布的量级，不能当精确计数。改造后的 `computed-style-scan-after.json` 已改用严格口径重新生成。

**严格口径的改造前 → 改造后**（改造前只对下列 5 个页面跑过严格口径，如实标注）：

| 页面 | 严格口径·改造前 | 严格口径·改造后 |
|---|---|---|
| `/` | 22（含全局 Header 底边、常用入口 6+4 条分隔线、7 个入口图标块） | **0** |
| `/scheduled-tasks` | 12（含 4 个统计卡、3 个 Badge、Header、工具栏） | **0** |
| `/skill-runs` | 19（含 9 行表格行分隔线、Header、工具栏、分页条） | **0** |
| `/skill-runs/[runId]` | 38（含 13+9 个概览字段块、7 个卡头、虚线空态框） | **0** |
| `/my-skills` | 21（含 18 个类别图标块） | **0** |

`/market`、`/library`、`/skills/[skillId]/run` 改造前**只跑过宽松口径**（分别为 38 / 33 / 65，属上限），改造后严格口径均为 **0**。

改造后各页最高频边框色变成 `rgba(163,183,210,0.46)`（`--border-faint`）与 `rgba(148,170,200,0.55)`（`--border`），另有 `rgb(211,224,238)`（`--input`，输入控件本来的边框色）和四组语义色 `success/warning/danger/info`。字体在所有页面均为单一 `__spaceGrotesk`（`/skills/.../run` 另有 3 个 `__GeistMono`，是代码/ID 的既有等宽用法）。

**严格口径下仍然存在的暖灰元素，逐个交代**（`gray200-elements-after.txt` 全文即下述两类）：

1. 每页 1 个 `ui/sidebar.tsx` 的 200×1024 占位 DIV —— 整块被不透明的深墨蓝 Sidebar 盖住，不可见，且属于**冻结的 Sidebar owner**，本轮不碰。
2. `/chat/[sessionId]` 里 5 个 `<blockquote>` —— `@tailwindcss/typography` 的引用块左竖线，默认色写死在 typography 主题里，改它必须动 `tailwind.config.ts`（Plan 只读）。见 §7 R4。

**静态可复核的同一事实**（`grep` 即可验证，不依赖浏览器）：Batch 4 的 import 闭包（148 个文件）里，失效类名从 **272 处 / 55 个文件**降为 **0**；全仓从 562 处降为 **301 处**，剩余全部落在 Batch 5 页面。

### 4.5 我实际看图看到的（不是"测试通过"的替代品）

- `/` 首页：常用入口列表的分隔线由暖灰变冷灰，与白卡片边框同族；卡片、按钮、状态 pill 未变。
- `/market`：24 张市场卡片的边框、"官方 / 未认证"徽章、安装按钮全部与 `/my-skills` 同一族；卡片内的"需要 / 产出"高密度信息**原样保留**，没有套用 `/my-skills` 的四列卡片布局。
- `/library`：改造前目录树 / 文件列表 / 文件详情三个面板**与页面底色同色**，只有一圈描边；改造后三块都是白卡片、卡头是 `--surface-raised`，和 `/skill-runs`、`/market` 的卡片语言一致。这是本轮视觉上变化最大的一页。
- `/scheduled-tasks`：右上四个统计卡里，"运行中"恢复了 success 描边、"异常"恢复了 danger 描边（改造前两者都是暖灰，语义丢失）；表格、筛选行、空状态未动。
- `/skill-runs/[runId]`：信息密度、分栏、tab 顺序、导出/重跑按钮位置完全未变，只有发丝线变冷。
- `/my-skills`：四列卡片、144px 卡高、图标 + 名称 + 两行说明 + 真实动作**全部保持 Batch 3 验收状态**；变化只有类别图标块从"暖灰边 + 无底色"变成"冷灰边 + 浅蓝底 + 钴蓝图标"，与同网格里已经正常的 success / info / warning / purple 图标块统一。
- `/chat` 与 `/chat/[sessionId]`：布局、消息区、附件、产物区、输入 dock 的尺寸和顺序未动；390×844 下输入框与工具行仍完整可见、无遮挡。

---

## 5. 测试（全部真实运行，逐条退出码）

cwd = `frontend/`

| # | 命令 | 退出码 |
|---|---|---|
| 1 | `npx tsc --noEmit` | **0** |
| 2 | `npm run test:route-ledger` | **0** |
| 3 | `npm run test:phase0-capabilities` | **0** |
| 4 | `npm run test:capability-center` | **0** |
| 5 | `npm run test:artifacts` | **0** |
| 6 | `npm run test:workflow` | **0** |
| 7 | `npm run test:library-document-knowledge` | **0** |
| 8 | `npm run test:skill-assets` | **0** |
| 9 | `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` | **0**（17 passed） |
| 10 | `npm run build` | **0**（`✓ Compiled successfully`，`Generating static pages (53/53)`） |
| 11 | `git diff --check`（cwd = 仓库根） | **0** |

第 9 项运行前已 `lsof -nP -iTCP:3102 -sTCP:LISTEN` 确认 3102 空闲；`CI=1` 使 `reuseExistingServer=false`，Playwright 起自己的实例。E2E 覆盖的 owner（`CapabilityLibraryPage`、`header`、`ui/*`、`card`、`table`）本轮都被改动，因此按要求跑了完整 E2E 而不是抽样。

### 工作区副作用已恢复

- `npm run test:e2e:capability-center` 会覆写 5 张已跟踪截图。已先复制到 `batch-4/e2e-viewports/` 留证，再 `git checkout -- tasks/capability-center-screenshots/` 精确还原。
- `npm run dev -- --port 3200` 会往 `frontend/tsconfig.json` 追加冗余 `include` 行，已 `git checkout -- frontend/tsconfig.json` 还原。
- 最终 `git status --short` 中**不含** `tsconfig.json` 与那 5 个 PNG。

---

## 6. 无法取证的项（不造数据）

| 路由 | 原因 | 处置 |
|---|---|---|
| `/agents/[skillId]` | `GET /capability-library?presentation=agent` 实测 `total = 0`，库里没有任何 Agent 记录 | 记为**无法取证**。该页面 owner 经代码审计无越界写法（0 处 palette 色 / 0 处硬编码 hex / 0 处大阴影），本轮未改 |
| `/scheduled-tasks/[taskId]` | `GET /scheduled-tasks` 实测 `total = 0`，没有安全的定时任务记录 | 列表页（空状态）已取证；详情页记为**无法取证**。其 owner 的 D1/D2 修正与列表页同源、同一段代码模式 |
| chat_first 真实账号登录 | 账号存在但无凭据，且不得创建/修改账号 | 用浏览器侧 `/auth/me` 字段改写取证，已在 §4.3 明确披露方法与边界 |

---

## 7. 明确剩余问题

| # | 问题 | 状态 | 归属 |
|---|---|---|---|
| R1 | 全仓仍有 **301 处** `border-border-faint` / `border-border-loud` / `divide-border-faint`，集中在 Skill Studio、`/reviews`、管理中心、平台运维等 **Batch 5** 页面 | 未修 | Batch 5。修法与本轮完全相同，是确定性改名 |
| R2 | **D2 的另一半**：`bg-<token>/<opacity>` 静默渲染为透明（如 `bg-background/80`、`bg-success-bg/60`、`bg-primary/10`）。根因是令牌以完整颜色值 `var(--x)` 形式定义，Tailwind v3 无法套 alpha；根治需要把令牌改成 RGB 三元组并改 `tailwind.config.ts` —— 两者都被 Plan §2.1 列为只读 | **未修，需批准** | 需要单独授权。当前表现是"少了一层浅底色"，不是越界颜色，因此不阻塞 |
| R3 | 裸 `border` 工具类取 Tailwind 默认 `gray-200`（Batch 0–3 §10 已记录的全站性问题）。根治要改 `tailwind.config.ts` 的 `borderColor.DEFAULT`，Plan 只读 | 本轮只就地修了 Batch 4 owner 里实际渲染出来的那几处 | 待批准 |
| R4 | Chat 的 Markdown `<blockquote>` 左侧竖线仍是 `@tailwindcss/typography` 默认暖灰。改它需要在 `tailwind.config.ts` 里定制 `typography` 主题 | 未修 | 待批准（同 R3 口径） |
| R5 | `/skill-runs` 的开始/结束日期用原生 `<input type="date">`（已经走共享 `Input` 组件），日历图标与 `mm/dd/yyyy` 占位符是浏览器 UA 样式，无法在不引入日期选择器的前提下统一 | 不修 | 引入组件属于新增依赖，Plan §9「Not needed」 |
| R6 | `/skills/[skillId]`（静态兜底页）和 `/skills/[skillId]/run` 不渲染面包屑 Header，与其它页面结构不同 | 不修 | 这是既有信息架构决策，加 Header 属于结构改动，超出"只统一视觉表现"的授权 |
| R7 | `rounded-xl`(10.5px) / `rounded-2xl`(14px) 在 scheduled-tasks、`SkillRunDetailPage`、`UnifiedSkillRunPage` 仍与 8/12/16 体系并存 | 不修 | 与 12/16px 的肉眼差 ≤2px，非"超大圆角"，机械改写 60+ 处收益为零 |
| R8 | `text-red-600 focus:bg-red-50`（退出登录/删除菜单项）在 `ChatShellHeader`、`ChatSessionSidebarNav` 与**冻结的** `app-sidebar.tsx` 中三处写法一致 | 不修 | 只改前两处会与冻结的 Sidebar 基线分叉；`red-600` 与 `--danger-fg` 肉眼几乎不可分 |
| R9 | Dark Mode | 未做 | 按 Plan 留在 Later；`.dark` 段本轮零改动（`git diff -- globals.css` 可证，本轮 globals.css 无新增改动） |

---

## 8. 边界自查

- 未改 `backend/**`、数据库、API、认证、权限、Feature Flag、路由、redirect、Query 语义、Handler、数据字段、业务逻辑、业务文案。
- 未改 `frontend/src/lib/api.ts`、`frontend/src/lib/product-capability-registry.json`、`auth-context`、`theme-provider`、`tailwind.config.ts`、`package.json` / `package-lock.json`（`git diff --name-only` 逐条核对，均不在列）。
- 未改 Sidebar owner：`components/layout/app-sidebar.tsx`、`components/ui/sidebar.tsx`、`components/layout/nav-group.tsx`。
- 未改 `frontend/src/app/globals.css`（本轮零改动，diff 中仍只有 Batch 1 的三个阴影令牌）。
- 未新增假入口、假按钮、假数据、路由、依赖、组件或设计令牌。
- 未新增 / 删除任何测试；Batch 4 未修改任何测试文件（`git diff --name-only` 里唯一的测试文件是 Batch 3 遗留的两个）。
- 高密度工作区（Chat、`/library`、`/skill-runs/[runId]`、`/skills/[skillId]/run`、`/market`）的布局、信息密度、操作顺序、区域尺寸全部保持原状。
- 保留了本任务已有的 dirty diff 与全部证据目录，未恢复或覆盖 Batch 0–3 的成果。
- 未提交、未推送、未合并、未发布；未创建 / 删除任何业务记录。
- `:3200` 实例已停止；主工作区 `:3000` 全程未使用、未停止。

---

## 9. 证据清单

```
tasks/frontend-ui-visual-refresh-results/batch-4/
  before-1440/            17 张改造前截图 + metrics.json（溢出 / 渐变 / backdrop / console）
  after-1440/             17 张改造后截图 + metrics.json（同一脚本、同一账号、同一记录）
  chat-first/             chat_first 独占壳 desktop + mobile 截图 + metrics.json
  e2e-viewports/          E2E 自带 360/640/768/1280 + filtered-1280（改造后，已从工作区还原前复制留存）
  computed-style-scan-before-loose-metric.json   改造前边框色分布（宽松口径，见 §4.4）
  computed-style-scan-after.json                改造后边框色分布（严格口径）
  gray200-elements-after.txt                    改造后逐元素暖灰清单（严格口径，权威指标）
tasks/frontend-ui-visual-refresh-results/batch-4-results.md   本文件
```
