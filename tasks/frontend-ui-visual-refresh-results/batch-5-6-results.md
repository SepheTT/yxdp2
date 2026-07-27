# 全站前端 UI 视觉统一 — Batch 5 + Batch 6 执行结果

日期：`2026-07-27`
工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh`
分支：`codex/frontend-ui-visual-refresh`
基线 SHA：`6af925cabf322fa5c62ff8eaa355f3d1c0a678ac`（`git rev-parse HEAD` 与 `origin/main` 一致；本轮未 merge / rebase / commit / push）
执行范围：Plan 的 **Batch 5「创作、知识和管理工作区」** 与 **Batch 6「全站收口」**。Batch 0–4 已批准，未重做。
本文件已按 Codex 独立终审的 `CHANGES REQUIRED` 更新到**补丁轮之后**的终态：新增 §3.8（6 处 D2 残留的根因、逐处 diff 与判定）、§5.2（残留清零与构建产物的专项证明），并同步订正 §1 / §3 / §3.2 / §5.1 / §7 / §8 里受影响的计数与结论。
**又按 Codex 第二轮终审的 `CHANGES REQUIRED` 更新到补丁轮 2 之后的终态**：新增 §3.9（`PlatformAuthoringPanel` 两处调色板色纳入 D4、全仓调色板色扫描证明）、§5.3（补丁轮 2 专项证明），删除原 §7 R11 并把这两处改为 D4 已完成项，§5.1 全量验证矩阵已在补丁轮 2 之后重跑一遍。仍未 commit / push / merge / release。
主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 全程未修改；其 `:3000` 实例（`node 51040`）全程未连接、未停止。

---

## 1. 结论先行

Batch 5 的目标是「把剩余 Route Ledger 页面统一到同一设计语言，优先由共享 owner 扩散」。实际测量后，剩余页面的视觉偏差**不是逐页样式差异，而是四类系统性失效**，它们让页面在同一套 token 之外静默渲染出别的颜色：

| 缺陷类 | 根因（真实生成 CSS 层面） | 表现 | 本轮处置 |
|---|---|---|---|
| **D1** `border-border-faint` / `border-border-loud` / `divide-border-faint` | `tailwind.config.ts` 的 `borderColor` 扩展键是 `faint` / `loud`，正确写法是 `border-faint` / `border-loud` / `divide-faint`。写错的类名不生成规则 | 边框退回 Tailwind preflight 默认暖灰 `#E5E7EB` | 确定性改名，**300 处 / 72 个路由可达文件** |
| **D2** `<utility>-<token>/NN` | token 以完整颜色值 `var(--x)` 定义，Tailwind v3 无法给它套 alpha，整条声明被丢弃 | `border-*/NN` → 暖灰；`ring-*/NN` → Tailwind 默认蓝环；`bg-*/NN` → **完全透明**；`text-*/NN` → 继承父色 | 按「是否真实可见且设计上应有该颜色」分级处置（见 §3.2），**不做机械全局替换**；Codex 终审查出的 6 处残留已在补丁轮修完（§3.8） |
| **D3** `hsl(var(--x))` 而 `--x` 是十六进制 | `hsl(#3B82F6)` 是非法值，整条声明被丢弃 | 7 个管理页的 Hero 渐变整条 `background-image` 失效；工作流**激活边高亮根本不渲染** | 渐变删除并换成既有 surface token；激活边改 `var(--info)`，**恢复**语义编码 |
| **D4** 裸 `border` / `border-b` / `divide-y`（无颜色类）与 Tailwind 调色板色（`emerald` / `rose` / `amber` / `sky` / `slate`）、硬编码 `rgba(8,145,178,*)` | 前者取 preflight 默认暖灰；后者根本不在本产品 token 体系内 | 同一页里"语义状态色"和"设计系统语义色"两套并存 | 只在**本轮页面实测可见**的 owner 内补 token / 映射到既有语义 token |

**量化结果**（严格口径，见 §4.2）：Batch 5 的 50 条代表路由 + 4 张 390×844 截图，暖灰边框元素从 **2576 → 0**（排除被不透明 Sidebar 完全遮住的占位 DIV）；大面积渐变 **110 → 0**；毛玻璃 **16 → 0**；`box-shadow` blur > 40px 元素 **0 → 0**；横向溢出 **0**；字体 100% `Space Grotesk`（代码/ID 保留既有等宽）。

同时对 **Batch 4 的 20 条路由做了回归取证**（因为本轮改到了 `ChatView` / `SkillRunDetailPage` / `ReviewDetailPageView` / `FileDetailPanel` 等 Batch 4 owner），暖灰全部为 0，唯一残留是 `/chat/[sessionId]` 的 5 个 `<blockquote>`（Batch 4 R4 已登记，需改只读的 `tailwind.config.ts`）。

---

## 2. Owner / 路由覆盖表（Batch 5 的证明步骤）

先用 import 闭包脚本（`/tmp/uivr-b56-closure.mjs`，仓库外）从 70 个 `page.tsx` + 各层 `layout.tsx` + 全局壳出发，算出每条路由的真实文件闭包，再统计四类缺陷，据此判断「哪些共享 owner 已覆盖、哪些仍需改」。**不用字符串计数代替渲染证据**——每一条都在 3200 上跑了浏览器 computed style 复核。

### 2.1 Batch 0–4 的共享 owner 已覆盖的部分

| 共享 owner | 覆盖证据 |
|---|---|
| `ui/{card,table,badge,button,input,select,dialog,dropdown-menu,popover,tooltip,command,…}` | 闭包统计：50 条 Batch 5 路由的 `ui/*` 部分四类缺陷计数为 0（`ui/{slider,checkbox,radio-group,multi-select,sonner}` 除外，见 §3.5） |
| `shared/{ListToolbar,PageSectionCard,DebugInfoPanel,StructuredResultPreview,EmptyState,SectionSkeleton}` | 同上；`PageSectionCard` 的 `CardHeader` 已是 `border-b border-faint` |
| `layout/{header,main,mobile-primary-nav}` | Batch 1/4 已改；本轮只在 `mobile-primary-nav` 修一处 `bg-primary/10` 失效底色 |
| `globals.css` token + Space Grotesk | 本轮零改动（`git diff` 仅剩 Batch 1 的三个阴影令牌） |
| **冻结 Sidebar**：`layout/app-sidebar.tsx`、`layout/nav-group.tsx`、`ui/sidebar.tsx` | 本轮 `git diff --name-only` 中不出现（已逐条核） |

### 2.2 共享 owner 覆盖不到、必须改的部分

Batch 5 页面的缺陷**集中在页面自有 owner 与 `skill-editor/**`、`chart-skill/**`、`document-distillation/**`、`skills/nl-author/**` 这四个工作区专属组件族**，共享 owner 无法扩散过去：

| 组 | owner 数 | 主要缺陷 | 影响路由 |
|---|---|---|---|
| A. Skill Studio / skill-editor | 40 | D1（`ExternalApiPanel` 24 处、`workflow-mode/*` 合计 ~60 处）、D2、裸 border | #46–#56、#61 |
| B. 工作流画布 | 2 | D3 激活边失效、节点类型渐变 + `emerald/sky/amber-200` | #53、#54 |
| C. 图表工作台 chart-skill | 9 | 20 处裸 `border`、`text-[#64748B]` 越界灰、调色板色 | #48、#49、#61 |
| D. 文档蒸馏 | 10 | sticky 栏 `bg-background/95` 透明、`border-foreground/20`、进度条 `bg-foreground/60` 不可见、裸 border | #10、#11 |
| E. 管理中心 / 运维 7 页 Hero | 7 | D3 失效渐变 + MetricCard `backdrop-blur` + 默认态无表面色 | #2、#6、#14、#15、#21、#33、#69 |
| F. platform-config 三诊断页 | 3 | 60 处 Tailwind 调色板状态色 | #23、#25、#26 |
| G. `skills/nl-author` | 9 | 28px 圆角 + 247327 px² 青绿渐变 Hero + 玻璃卡 + 全套 `rgba(8,145,178,*)` 硬编码 | #66 |
| H. 治理表格页 | 6 | D1 + green/orange/red 状态字 | #57、#64、#65、#67、#40、#41 |
| I. 被本轮改到的 Batch 4 owner | 12 | D2 的条件分支（hover / error / selected 态，Batch 4 快照到不了） | 已做回归取证，见 §4.3 |

**Reviews 家族（#28–#31）实测全部是 redirect**：`/reviews` → `/skill-runs`、`/reviews/[runId]` → `/skill-runs/{runId}?tab=case-processing&processingTab=pages`、`/reviews/batch` → `/skill-runs`、`/reviews/new` → `/my-skills`。目标页均为 Batch 4 已验收范围，因此 Reviews 家族标记 `inherited`，**未改任何 redirect / Query 语义**；其详情目标页的 owner `ReviewDetailPageView` 本轮改了 D2 与调色板色，已随 `/skill-runs/[runId]` 一起回归取证。

---

## 3. 实际修改

`git diff --stat` 全量 = **204 个文件，1222 insertions / 1158 deletions**（含 Batch 0–4 的 71 个；补丁轮 §3.8 与 §3.9 合计相对首轮终态 +3/-3，因为 3 处存量行首次被改）。`git diff --check` 退出码 0。所有改动只落在 `frontend/src/**` 与 Batch 3 遗留的两个测试文件（`frontend/src/components/capabilities/CapabilityLibraryPage.test.tsx`、`frontend/tests/e2e/capability-center.spec.ts`）里；`git diff --name-only | grep -v '^frontend/src/'` 只剩后者一个。

### 3.1 D1 — 确定性类名改名（本轮主体）

```
border-border-faint  →  border-faint
border-border-loud   →  border-loud
divide-border-faint  →  divide-faint
```

范围 = **从 70 条路由算出的 import 闭包中确实可达的 72 个文件、300 处**。不改语义、不改颜色意图。

唯一未改的一处：`components/skill-editor/FileBindingsPanel.tsx:143` —— 该文件全仓无任何 import（`grep -rn FileBindingsPanel` 只命中它自己），是死代码，不在任何路由闭包内，按"只清本轮页面真实可见的"边界不动。

### 3.2 D2 — 按可见性分级，不做机械替换

| 子类 | 判定 | 处置 | 数量 |
|---|---|---|---|
| `border-<sem>-border/NN`、`border-<sem>/NN`、`border-destructive/NN`、`border-l-muted-foreground/NN` | 渲染成暖灰 = **越界色**，必修 | 去掉 `/NN`；`border-<sem>/NN`（全饱和色）映射到 `border-<sem>-border`（既有的 0.2–0.24 alpha 语义描边）；`border-l-muted-foreground/30` → `border-l-faint` | 41（其中 1 处在补丁轮补修，见 §3.8） |
| `ring-<sem>/NN` | 激活时渲染成 Tailwind 默认蓝环 = 越界色 | 去掉 `/NN` | 14（其中 1 处在补丁轮补修，见 §3.8） |
| `bg-<sem>-bg/NN`、`bg-<sem>/NN`（5–10%） | **真实可见且设计上应有状态色**：同一行/同一网格里 success/danger 兄弟项已有实体底色，只有它是透明的 | 映射到既有不透明语义 token `bg-<sem>-bg` | 50（其中 4 处在补丁轮补修，见 §3.8） |
| `bg-primary/{5,10}`、`bg-primary/20`、`bg-primary/60` | 图标块 / 选中 tab / slider 轨道 / 状态圆点，**当前完全没有底色或完全不可见** | `bg-accent`（`#E4EEFB`，Batch 4 在 `/my-skills` 已确立的处置）/ `bg-secondary` / `bg-primary` | 12 |
| `text-<token>/NN` | 声明被丢弃 → 继承父色，层级丢失 | 去掉 `/NN`，回到既有语义色 | 45（19 个文件） |
| `hover:bg-destructive/90`、`hover:bg-warning/90` | **hover 时实体红/黄按钮直接变透明** | `hover:bg-danger-fg` / `hover:bg-warning-fg`（既有的更深一档语义前景色） | 2 |
| `bg-foreground/60`（进度条填充）、`bg-foreground/70`（流式光标）、`bg-muted-foreground/35`（抽屉把手）、`hover:bg-muted-foreground/20` | 元素**根本不渲染出来** | `bg-primary` / `bg-foreground` / `bg-text-tertiary` / `hover:bg-secondary` | 4 |
| **`bg-background/NN`、`bg-secondary/NN`、`bg-muted/NN`、`bg-surface-*/NN`（共 176 处）** | 中性布局层，透明**不是越界色**，且这些元素没有可见缺陷 | **不改**。凭空给它们加底色超出授权 | 0 |

例外（在上面的"不改"里被单独挑出来改的 3 处），因为透明造成的是**真实遮挡缺陷**而不是风格问题：

- `document-distillation/DocumentContentReview.tsx` 的 sticky 顶栏与底栏：`bg-background/95 backdrop-blur` → 实测 `backgroundColor: rgba(0,0,0,0)`，正文滚动时直接从 sticky 栏下面透出来。改 `border-faint bg-surface-raised` 并去毛玻璃。
- `chat/rich-artifacts/RichArtifactRenderers.tsx` 的 sticky `<th>`：`bg-muted/85` 透明，表格行从表头下透出。改 `bg-secondary`（= `--muted`）并去毛玻璃。
- 5 个管理页 MetricCard 的默认档 `bg-background/80`：同一行的 success / danger 档已有实体底色，默认档没有。改 `bg-card`。

### 3.3 D3 — 失效的 `hsl(var(--x))`

| 位置 | 改动 | 依据 |
|---|---|---|
| `admin-market` / `audits` / `kb` / `nanobot-config` / `sandbox` / `users` / `general-tasks` 各 1 处 Hero | `bg-[radial-gradient(...),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]` → `bg-card` | 实测改前 `background-image: none`（整条声明被丢弃），该 `<section>` 带 `border` + `shadow-sm` 却没有填充，与全站其它同类容器（白卡片）自相矛盾。与 Batch 4 对 `library.css` 三个面板的处置同源 |
| `workflow-mode/WorkflowCanvas.tsx:1297` 边描边 | `hsl(var(--info))` → `var(--info)` | **这是恢复而不是删除**：非法值让"激活边高亮"这个真实语义编码根本不渲染 |
| 同上 `:1305` 边标签 | `hsl(var(--info-fg))` → `var(--info-fg)`；非激活分支 `rgba(82,82,91,0.78)` → `var(--text-secondary)` | 同上 + 越界灰归一 |
| 同上边描边非激活分支 | `rgba(82,82,91,0.72/0.58)` → `var(--border-loud)` | 越界暖灰归一；dimmed / normal 的区分继续由既有的 `opacity`（0.68 / 1）和 `strokeWidth`（1.8 / 1.5）承载，未丢失 |
| `library.css:55` `var(--secondary, hsl(var(--muted)))` | **不改** | `--secondary` 已定义，fallback 永不生效，是死代码不是缺陷 |

### 3.4 D4 — 裸 border 与越界调色板色

**裸 `border` / `border-b` / `border-t` / `border-l` / `divide-y`**：Plan 与本轮授权都明确「不做全局默认 border 改写」（根治要改只读的 `tailwind.config.ts` 的 `borderColor.DEFAULT`）。因此只在**浏览器实测确实画出暖灰边**的 owner 里就地补 token，共 **13 个文件、67 处**：

`admin-settings/page.tsx`(16)、`chart-skill/ChartSkillWorkbenchV2.tsx`(20)、`document-distillation/DocumentDistillationOverview.tsx`(10)、`DocumentDistillationWorkspaceList.tsx`(5)、`document-distillation/documents/[documentId]/page.tsx`(4)、`document-distillation/page.tsx`(2)、`skill-editor/SkillConfigPanel.tsx`(3)、`skill-editor/RunContractPanel.tsx`(1)、`chart-skill/DraftPipelineSidebar.tsx`(1)、`chart-skill/FactsContractPanel.tsx`(1)、`reasoning-unit/{ReasoningTaskTab,UnitNavigator,ReasoningUnitCard}.tsx`(3)、`document-distillation/{DocumentContentReview,DocumentCoverageReview,CurrentDerivedDocumentView}.tsx` 的 `divide-y`(3)。

**Tailwind 调色板色 → 既有语义 token**（40 个文件，确定性映射，语义状态编码全部保留）：

```
emerald / green / teal / lime  →  success      rose / red        →  danger
amber / orange / yellow        →  warning      blue / sky / cyan  →  info
slate / gray / zinc            →  surface-raised / secondary / faint / muted-foreground
bg-*-50|100 → bg-<sem>-bg      border-*-200|300 → border-<sem>-border
text-*-600+ → text-<sem>-fg    ring-*-400 → ring-<sem>
```

补丁轮 2 按同一张映射表追加 `components/skill-editor/PlatformAuthoringPanel.tsx` 的 2 处（`border-l-blue-500` → `border-l-info`、`border-l-amber-500` → `border-l-warning`，见 §3.9），D4 调色板映射合计 **41 个文件**。

**刻意排除、未改的 7 个文件**（记录在脚本的 `EXCLUDE` 常量里）：
`layout/app-sidebar.tsx`（冻结 owner）、`chat/ChatShellHeader.tsx` 与 `chat/ChatSessionSidebarNav.tsx`（Batch 4 R8：只改这两处会与冻结 Sidebar 的同款写法分叉）、`ai-elements/code-block.tsx`（语法高亮，每种颜色有语义）、`ui/{dialog,sheet,alert-dialog}.tsx`（Batch 2 已验收的 `bg-slate-900/10` 模态遮罩）。

**硬编码 `rgba()` / hex**：
- `skills/nl-author/**` 的 `rgba(8,145,178,*)` / `rgba(248,250,252,*)` / `bg-white` 全部归一（该页是本轮页面且渐变实测 247327 px² 真实可见）。
- `chart-skill/ChartRulePreviewButton.tsx` 的 `text-[#64748B]`（slate-500 越界灰）→ `text-muted-foreground`。
- `login/page.tsx`(30 处) 与 `platform-config/branding/page.tsx` + `BrandIdentity.tsx`(18 处) **不改**：前者是在册配色的硬编码写法（`#1B5FE0`/`#EEF4FB`/`#10244A`），属存量、非越界色，Plan §6.1 明确"存量文件不做无上界扫描"；后者是品牌预览色板，属功能性内容。

### 3.5 Batch 6 收口的三处共享 owner

| owner | 改动 | 依据 |
|---|---|---|
| `ui/sonner.tsx` | 补 `--success-* / --warning-* / --error-* / --info-*` 四组 CSS 变量，映射到既有 token | 改前实测错误 Toast 的边框是 sonner 自带默认 `rgb(255,224,225)` 粉色（`/releases` 上 8 处），是全站唯一没被 token 覆盖的浮层配色。sonner 2.0.7 原生支持这些变量。**只改样式，未合并 Provider / 事件 / 状态实现** |
| `ui/{checkbox,radio-group}.tsx` | `ring-destructive/20` → `ring-destructive` | `aria-invalid` 焦点环改前渲染成 Tailwind 默认蓝环，红色语义丢失 |
| `ui/slider.tsx` | `bg-primary/20` → `bg-secondary`；`border-primary/50` → `border-primary` | 轨道改前完全透明 |

### 3.6 `skills/nl-author` 的结构性归一（本轮视觉变化最大的页，31.196% 像素差）

```
- overflow-hidden rounded-[28px] border border-[rgba(8,145,178,0.15)]
  bg-[linear-gradient(135deg,rgba(8,145,178,0.12),rgba(255,255,255,0.92)_42%,rgba(14,165,233,0.06))] p-6 shadow-sm
+ overflow-hidden rounded-lg border border-faint bg-card p-6 shadow-sm

- rounded-2xl border border-white/70 bg-white/80 px-4 py-3 backdrop-blur      (×3 玻璃卡)
+ rounded-md border border-faint bg-surface-raised px-4 py-3

- rounded-[28px] border border-dashed border-[rgba(8,145,178,0.22)]
  bg-[linear-gradient(180deg,rgba(248,250,252,0.9),rgba(255,255,255,0.96))]   (空态)
+ rounded-lg border border-dashed border-faint bg-surface-raised
```

依据 Plan §2.2「不使用渐变背景、玻璃拟态」「圆角保持现有 8/12/16px 体系，不增加超大圆角」。**页面结构、文案、步骤顺序、按钮与 Handler 全部未动**。

### 3.7 工作流节点类型配色（语义编码保留，不是删除）

```
- start:     border-emerald-200 bg-[linear-gradient(180deg,rgba(236,253,245,0.92),rgba(255,255,255,0.98))]
+ start:     border-success-border bg-success-bg
- skill:     border-faint       bg-[linear-gradient(180deg,rgba(255,255,255,0.98),rgba(248,250,252,0.96))]
+ skill:     border-faint       bg-card
- condition: border-sky-200     bg-[linear-gradient(180deg,rgba(239,246,255,0.94),rgba(255,255,255,0.98))]
+ condition: border-info-border bg-info-bg
- end:       border-amber-200   bg-[linear-gradient(180deg,rgba(255,251,235,0.94),rgba(255,255,255,0.98))]
+ end:       border-warning-border bg-warning-bg
```

四种节点类型仍然是四种可区分的颜色，只是颜色来源从 Tailwind 调色板 + 渐变换成本产品的语义 token。截图 `after-1440/studio-flow-detail-1440.png` 可见 `开始`（青绿）/ `子技能`（白）/ `条件`（蓝）/ `结束`（琥珀）四种识别色都在。

### 3.8 补丁轮 — Codex 终审 `CHANGES REQUIRED` 的 D2 残留（4 文件 / 6 处）

**结论：Codex 的判定成立，已全部修掉。** 原 §3.2 声明「`bg-<sem>-bg/NN` 与 `ring-<sem>/NN` 已按分级处置」，但实际有 6 处漏网，它们与 §3.2 表格里已修的那些是同一失效。

#### 根因（已实测复核，不是推断）

`tailwind.config.ts` 里语义颜色的值是**完整颜色值** `var(--danger-bg)` 这种形式，不含 Tailwind 要求的 `<alpha-value>` 占位符。Tailwind v3.4.19 处理 `<utility>-<token>/NN` 时走 `withAlphaValue()` → `parseColor()` 解析 `var(--x)` 失败 → 返回 `undefined` → **该 utility 整条不生成 CSS 规则**（不是"生成一条半透明规则"，也不是"降级成不透明"）。

实测证据（用本仓库 `frontend/tailwind.config.ts` 直接跑 Tailwind CLI，探针 HTML 同时包含带 `/NN` 和不带 `/NN` 的同一 token）：

    输入探针类名：bg-danger-bg  bg-danger-bg/80  bg-warning-bg  bg-warning-bg/80
                  bg-info-bg    bg-info-bg/80    ring-warning   ring-warning/55
                  border-l-muted-foreground/30   border-l-faint
                  bg-background/80  bg-muted/50

    生成的 CSS（全部输出，无省略）：
      .border-l-faint { border-left-color: var(--border-faint) }
      .bg-danger-bg   { background-color: var(--danger-bg) }
      .bg-info-bg     { background-color: var(--info-bg) }
      .bg-warning-bg  { background-color: var(--warning-bg) }
      .ring-warning   { --tw-ring-color: var(--warning) }

    → 6 个带 /NN 的类名（含 bg-background/80、bg-muted/50）零产出。

对应的可见后果：`PreviewPanel` 的 danger / warning 提示块**没有底色**（只剩描边，与同组 success 块不同族）；`StorageIntegrityManagerDialog` 的 strict 不兼容告警条和维护中提示条**没有底色**；工作流画布"选中且有反馈"的告警环**整个环不渲染**（`ring-2` 有宽度但 `--tw-ring-color` 未设，落到 Tailwind 默认 `ring-color`）；`PlatformAuthoringPanel` 的"继承态"左竖线**不显示**，与"覆盖态/清空态/一致态"三个兄弟分支的左竖线不对等。

#### 引入方式（两类，不是同一来源）

| # | 文件:行 | 补丁前 | 补丁后 | 来源 |
|---|---|---|---|---|
| 1 | `skills/nl-author/components/PreviewPanel.tsx:27` | `bg-danger-bg/80` | `bg-danger-bg` | 本轮 §3.4 调色板映射把原来**合法**的 `bg-rose-50/80` 机械换成语义 token 时把 `/80` 一起带过来了 |
| 2 | `skills/nl-author/components/PreviewPanel.tsx:29` | `bg-warning-bg/80` | `bg-warning-bg` | 同上（原 `bg-amber-50/80`） |
| 3 | `components/library/StorageIntegrityManagerDialog.tsx:322` | `bg-warning-bg/80` | `bg-warning-bg` | 同上（原 `bg-amber-50/80`） |
| 4 | `components/library/StorageIntegrityManagerDialog.tsx:329` | `bg-info-bg/80` | `bg-info-bg` | 同上（原 `bg-sky-50/80`） |
| 5 | `components/skill-editor/workflow-mode/WorkflowCanvas.tsx:916` | `ring-warning/55` | `ring-warning` | 同上（原 `ring-amber-500/55`）。同一段 `cn()` 的另外 4 个分支（`ring-primary/45`、`ring-info/40`、`ring-success/30`、`ring-danger/35`）本轮已正确去掉 `/NN`，**只有第一个分支漏了**，属漏改而非有意保留 |
| 6 | `components/skill-editor/PlatformAuthoringPanel.tsx:289` | `border-l-muted-foreground/30` | `border-l-faint` | **存量**，不是本轮引入（`git diff` 的 `-` 侧即为此写法）。本轮 §3.2 的 D2 扫描漏了 `border-l-*` 这一形态 |

第 6 处不用"去掉 `/NN`"而用 `border-l-faint`，因为 `border-l-muted-foreground` 是实心正文次级色，直接去修饰符会把一条"弱层级继承提示线"变成显眼深线，改变了它与同函数内另外三个兄弟分支（补丁轮 1 当时是 `border-l-blue-500` / `border-l-amber-500` / `border-l-success`，补丁轮 2 后为 `border-l-info` / `border-l-warning` / `border-l-success`，见 §3.9）的强弱关系。`border-l-faint` 指向 `--border-faint`（浅 `rgba(163,183,210,0.46)` / 暗 `#3A444F`），是设计系统内既有 token、能真实生成 CSS（见上方 CLI 输出），并保持"最弱"这一原意。

#### 补丁轮边界

只改这 4 个文件的这 6 处**类名字符串**。未改逻辑、条件分支、Handler、路由、API、Sidebar、`tailwind.config.ts`、`globals.css`、配置或任何测试。`git diff` 中这 4 个文件的其余改动均为本轮之前已验收的内容，补丁轮未触碰。

> 关于计数口径：终审文字记为「7 处」，仓库实测为 **6 处**（`rg` 全量匹配见 §5.2）。差异在 `PlatformAuthoringPanel:289`——该行返回的是 `"border-l-4 border-l-muted-foreground/30"` 两个类名，其中只有 `border-l-muted-foreground/30` 是失效类（`border-l-4` 是宽度类、正常生成）。4 个文件、4 类缺陷、根因与处置与终审完全一致。

### 3.9 补丁轮 2 — Codex 第二轮终审：原 R11 判定不成立，两处已纳入 D4

**结论：Codex 的判定成立，我上一轮把这两处登记为 R11「不修」是错的，已改掉并删除 R11。**

#### 我上一轮错在哪（逐条对照，不是笼统认错）

| 我上一轮的说法 | 为什么不成立 |
|---|---|
| 「改这两处属扩范围」 | 扩范围的判据是**授权边界**，不是补丁轮 1 的触发原因。Batch 5 已批准的 D4 范围本身就是「路由可达 owner 的 Tailwind 调色板色归一」（§1 缺陷类表 D4 行、§3.4）。我把「补丁轮 1 的触发面（D2 失效类）」误当成了「当前允许改动的全部范围」 |
| 「不是 D2 类失效，所以本轮不处理」 | 分类正确，结论不成立。不是 D2 → 是 D4；D4 已批准，不是未授权区 |
| 「建议与 R2 一起走后续 D4 收尾」 | R2（裸 `border` 默认色）之所以延期，是因为根治要改**只读的** `tailwind.config.ts`。这两处不需要动任何只读文件，改的是本轮已在修改的 owner 里的两个类名字符串，与 R2 不同源，捆绑延期没有依据 |

**本轮 owner 资格的三条事实**（都可复核）：

1. `PlatformAuthoringPanel.tsx` 是**本轮实际修改**的文件（`git diff` 中已有 D1 `border-border-faint`→`border-faint`、D2 `border-destructive/30 bg-destructive/5`→`border-danger-border bg-danger-bg` 等改动）。
2. **路由可达**：`app/(admin)/skill-studio/prompt/page.tsx:52` 直接 import；另经 `SkillEditorPage.tsx:78` 与 `InlineSkillEditor.tsx:41` 被 `/skills/[skillId]/edit` 等编辑器路由闭包引用。不是死代码（与 R4 的 `FileBindingsPanel` 有本质区别）。
3. **同一函数第 289 行刚在补丁轮 1 被修过**（`border-l-muted-foreground/30` → `border-l-faint`），把同函数相邻两行留在调色板色上，恰好制造了 §3.8 想消除的那种「同一处四个兄弟分支两套色系」。

#### 改动（2 行，仅类名字符串）

    frontend/src/components/skill-editor/PlatformAuthoringPanel.tsx

    290  - return "border-l-4 border-l-blue-500";      →  + return "border-l-4 border-l-info";
    291  - return "border-l-4 border-l-amber-500";     →  + return "border-l-4 border-l-warning";

映射依据即 §3.4 的确定性映射表：`blue / sky / cyan → info`、`amber / orange / yellow → warning`。语义编码完整保留：`carryForwardBorderClass` 的四个状态（继承 / 覆盖 / 显式清空 / 与当前版本一致）仍然一一对应四种不同颜色，且四个分支现在全部指向本产品 token：

    继承当前版本 / 默认继承 / 保持清空  →  border-l-faint     （最弱，补丁轮 1）
    覆盖当前版本 / 新增覆盖 / 覆盖 null →  border-l-info      （补丁轮 2）
    显式清空                            →  border-l-warning   （补丁轮 2）
    与当前版本一致                      →  border-l-success   （本轮之前即已是语义 token）

未改函数签名、状态字符串、判断条件、调用点与任何逻辑；该文件 `git diff` 相对补丁轮 1 只多这 2 行。

#### 全仓调色板色扫描（证明无其它未登记项）

cwd = `frontend/`，覆盖 23 个 Tailwind 调色板族 × 11 个 shade × 全部着色 utility（含 `border-[xytrbles]` 各方向、`ring-offset`、`divide`、`decoration`、`caret`、`accent`、`placeholder`、`from/to/via`）：

    rg -n -e '\b(?:bg|text|border|border-[xytrbles]|ring|ring-offset|from|to|via|fill|stroke|
                outline|divide|decoration|caret|accent|placeholder|shadow)-(?:slate|gray|zinc|
                neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|
                indigo|violet|purple|fuchsia|pink|rose)-(?:50|100|200|300|400|500|600|700|800|
                900|950)\b' src/

    → 9 行 / 19 处匹配（部分行含多个）/ 7 个文件，exit=0，且**全部落在既定排除项内**：
       ai-elements/code-block.tsx:274,290,421   语法高亮（每种颜色有语义）
       layout/app-sidebar.tsx:222               冻结 Sidebar
       chat/ChatShellHeader.tsx:112             R7（改它会与冻结 Sidebar 分叉）
       chat/ChatSessionSidebarNav.tsx:333       R7（同上）
       ui/dialog.tsx:40 / sheet.tsx:36 / alert-dialog.tsx:36
                                                Batch 2 已验收的 bg-slate-900/10 模态遮罩

    同一正则加上 -g '!' 排除这 9 项所在的 7 个文件（外加冻结 owner ui/sidebar.tsx、layout/nav-group.tsx）：
    → 无输出，exit=1

对照基线：`git grep -oP` 同一正则在 `HEAD`（`6af925ca`，改造前）为 **254 处匹配**，现为 **19 处匹配**，全部在排除项内。

**相邻类别的如实登记（不是调色板 shade 色，但一并扫了）：**
- `bg-white` / `text-white` 共 **41 处 / 26 个文件**（基线 84 处）。这是 Tailwind 的无彩内建色，不在 §3.4 映射表的 23 个调色板族里，本轮未系统归一；已新登记为 §7 R11。
- `bg-[#hex]` / `ring-[rgba(...)]` 等 arbitrary 值 **88 处**（基线 131 处）。其中 `/login` 30 处、`/platform-config/branding` + `BrandIdentity` 18 处已由 R5 登记；其余是 `ui/*` 与 `admin-settings` 的品牌青/焦点环，属 Batch 0–2 已验收的设计系统既有面，本轮零新增。

---

## 4. 浏览器取证

### 4.1 环境证据

| 项 | 值 |
|---|---|
| 启动前 `lsof -nP -iTCP:3200 -sTCP:LISTEN` | 无输出（3200 FREE） |
| 启动命令（cwd = 隔离工作树 `frontend/`） | `npm run dev -- --port 3200`，`✓ Ready in 1840ms`，dist = `.next-dev-3200` |
| 监听进程 cwd（`lsof -p 17737`） | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-ui-visual-refresh/frontend` ✅ |
| 主工作区 `:3000` | `lsof` 确认由 `node 51040` 持有，本轮**未连接、未停止** |
| 后端 | 本机既有 `127.0.0.1:8000`（`/api/v1` `/health` = 200），**真实数据，非 mock** |
| 角色 | 通过真实 `/login` 以既有 `admin / admin123` 登录（`role=admin`、`access_profile=standard`），全程只读浏览 |
| 业务数据 | 全部使用库里已存在的记录（`/skills` total=974、`/reviews` total=1122、`/document-distillation/documents` total=4）。**未创建 / 修改 / 删除任何业务记录** |

使用的真实记录：prompt skill `0213e73e-5fe4-4e48-b7df-e74a3846d37a`（住院药历生成 v2）、workflow skill `7f9aef1d-8dfb-49c8-89e0-2b0c74b9ca32`（workflowtest）、chart skill `6be6d766-3256-4128-9749-39808aaddf08`（病历质控0514）、eval skill `18fe115b-9344-43f2-8d6a-63cbbbdb7c09`（PPI点评）、run `run-cb8857da84764e549f8777b7d294bf77`、会话 `2df460c2-5350-4b57-8408-5a5610be8d39`、文档 `doc_f0fbed99b708f90681006c7df1ae5a2d`。

取证脚本一律放在仓库外（`/tmp/uivr-b56-{closure,capture,rest,states,dark,diff,diffbox,d2,palette,barefix,bare,owners,probe1}.mjs`），不向仓库新增文件，也不是新的路由 / 校验脚本。

### 4.2 页面 / 视口 / 溢出 / console 矩阵（Batch 5，54 张截图）

`before-1440/` 与 `after-1440/` 各 50 张 1440×1024 + 4 张 390×844 + `metrics.json`（同一脚本、同一账号、同一记录）。

| 指标（54 次采样合计） | 改造前 | 改造后 |
|---|---|---|
| 严格口径暖灰边框元素（排除 Sidebar 遮挡占位 DIV） | **2576** | **0** |
| 大面积渐变（>20000 px²） | 110 | **0** |
| `backdrop-filter ≠ none` | 16 | **0** |
| `box-shadow` blur > 40px | 0 | **0** |
| 横向溢出（`scrollWidth > innerWidth`） | 0 | **0** |
| 字体（叶子文本节点） | — | `__spaceGrotesk` 20308 / `__GeistMono` 412（代码与 ID 的既有等宽用法）/ 其余 6 个节点为 prose 与 mono fallback |

**边框色分布（改造后全量并集）**，全部落在 token 上：
`rgba(148,170,200,0.55)`=`--border` 16264、`rgba(163,183,210,0.46)`=`--border-faint` 7300、`rgba(14,165,183,0.2)` 1328、`rgba(20,184,166,0.22)`=`--success-border` 1272、`rgba(59,130,246,0.2)`=`--info-border` 1048、`rgb(211,224,238)`=`--input` 864、`rgba(245,158,11,0.24)`=`--warning-border` 412、`rgba(150,180,216,0.18)`=`--sidebar-border` 392、`rgba(239,68,68,0.22)`=`--danger-border` 196。

仅剩 `rgb(229,231,235)` 49 处 = 每页 1 个的 `ui/sidebar.tsx` 200×1024 占位 DIV，被不透明深墨蓝 Sidebar 完全盖住、不可见，且属**冻结 owner**，本轮不碰。另有 `rgb(238,238,238)` 2 处 = React Flow 内建 Controls 的库自带默认边框（第三方样式，非本产品类名）。

**console 新增错误 = 0**。改造后仍有 console 输出的 6 个页面，改造前后逐字一致：
- `/releases` 19 条 `Select is changing from uncontrolled to controlled` 警告（存量）
- `/reviews`、`/reviews/*`、`/writing` 各 1 条 `Skipping auto-scroll behavior due to position: sticky or fixed`（存量）

### 4.3 Batch 4 回归取证（20 条路由，`regression-1440/`）

因为本轮改到了 12 个 Batch 4 owner（`ChatView`、`AssistantTurnCard`、`AgentActivityCard`、`ReferencedFile*`、`MessageBlockRenderer`、`PlateMarkdownRenderer`、`SkillRunDetailPage`、`RunExecutionTimelinePanel`、`ReviewDetailPageView`、`CaseProcessingInspector`、`FileDetailPanel`、`LibraryFilePreviewDialog`、`CapabilityLibraryPage`、`mobile-primary-nav`），对 Batch 4 全部路由重跑了取证：

| 路由 | 暖灰（非 Sidebar） | 渐变 | 毛玻璃 | 溢出 | console |
|---|---|---|---|---|---|
| `/`、`/chat`、`/my-skills`、`/market`、`/library`、`/scheduled-tasks`、`/skill-runs`、`/skill-runs/[runId]`、`/skills/[skillId]`、`/skills/[skillId]/{case,run}` | 0 | 0 | 0 | 无 | 0 |
| `/chat/[sessionId]` | **5** | 0 | 0 | 无 | 0 |
| `/agents`（→`/my-skills?presentation=agent`）、`/skills/[skillId]/workspace`（→`/chat`）、`/skill-run/[skillId]`（→`/run`） | 0 | 0 | 0 | 无 | 1–3 条存量 |

`/chat/[sessionId]` 的 5 处是 `@tailwindcss/typography` 的 `<blockquote>` 默认左竖线（Batch 4 R4 已登记，需改只读的 `tailwind.config.ts`）。

`/my-skills` 的 Batch 3 验收状态完整保持：四列卡片、卡高、图标 + 名称 + 两行说明 + 真实动作、`aria-pressed` 类型按钮、关系 Select + facets 计数、管理工具 owner 的 10 个治理入口，全部由 17 条 E2E 与 `test:capability-center` 证明未变。本轮对它的唯一改动是 `hover:border-primary/40 hover:bg-primary/10` → `hover:border-primary hover:bg-accent`（hover 时描边原本变暖灰、底色原本不出现）。

### 4.4 控件状态取证（`control-states/`）

| 状态 | 实测值 | 判定 |
|---|---|---|
| Input focus（`/users`） | `borderColor: rgb(43,184,206)` = `--ring` 焦点环色 | ✅ 冷青焦点色 |
| Disabled（`/users`） | `opacity: 0.5`、`color: rgb(90,107,130)`=`--text-secondary`、`bg: rgb(244,248,254)`=`--surface-raised`、`cursor: default` | ✅ |
| Selected（`/skill-studio/prompt/[skillId]` tab / 列表行） | 选中 tab `bg: rgb(255,255,255)`、`color: rgb(15,28,46)`=`--foreground` | ✅ 无暖灰残留（`borderBottomWidth: 0px`） |
| Dropdown（`/skills` 行操作菜单） | `bg: rgb(255,255,255)`、`border: rgba(148,170,200,0.55)`=`--border`、`shadow: rgba(15,42,80,0.1) 0 14px 36px`=`--shadow-lg`、`radius: 8px` | ✅ 符合 Plan §2.2「`shadow-lg` 仅用于浮层」 |
| 字体（5 个 Batch 5 页面） | 100% `__spaceGrotesk` | ✅ |

### 4.5 Dark Mode 核对（Plan §6.3，DevTools 临时态，未写入代码）

- `git diff -- frontend/src/app/globals.css` 全文 = 只有 Batch 1 的三个 `--shadow-*` 令牌；`.dark` 段**没有**任何阴影覆盖（`sed -n '/^\.dark/,/^}/p' | grep shadow` 无输出）。
- `context/theme-provider.tsx`、`tailwind.config.ts` 本轮 `git diff --name-only` 中不出现。
- 浏览器里临时给 `<html>` 加 `dark` class，截了一个卡片页（`/kb`）和一个含 Dropdown 的页（`/skills`）：`dark-temp/`。该临时状态未写入代码，应用内仍是 `forcedTheme="light"`（截图中 `htmlClass` 显示 `light dark` 是脚本强加的结果）。Dropdown 在 dark 下仍用同一 `--shadow-lg`，浮层与卡片的**暗色配色本身仍是 Later 事项**（见 §7 R9）。

### 4.6 我实际看图看到的

- `/skills/nl-author`：改造前是一整块 28px 圆角的青绿→白渐变 Hero，上面浮着 3 张半透明玻璃卡；改造后是白卡片 + 1px 冷灰蓝描边 + `shadow-sm`，3 张状态卡变成 `--surface-raised` 实体卡，五个步骤 pill 从"无底色"变成浅蓝底。文案、步骤顺序、按钮全同。
- `/kb`：头部四个指标块改造前只有一圈暖灰描边、无底色；改造后"已可检索"是青绿语义底 + 描边、"需要修复"是红色语义底 + 描边，其余两个是白卡片 + 冷描边。信息密度、栏位顺序未动。
- `/admin-settings`：三层配置块（`bg-surface` / `bg-surface-subtle` / `border-t` 分隔）的边全部从暖灰变冷灰；"运行路由已接管"横幅与选中模型卡从 emerald/blue 调色板色变成 `success` / `info` 语义色。tab 顺序、字段顺序、下拉全同。
- `/skill-studio/flow/[skillId]`：画布连线从暖灰紫（`rgba(82,82,91,*)`）变成冷灰蓝；节点四色语义保留；左侧"可编排子技能"面板、右侧属性/草稿状态/快速编辑三段、底部状态条的尺寸与顺序完全未变。
- `/document-distillation/documents/[documentId]`：sticky 顶栏/底栏从"透明、正文透出"变成 `--surface-raised` 实体条；引用左竖线从暖灰变冷灰；进度条填充从"完全看不见"变成钴蓝。390×844 下无横向溢出、栏位可用。
- `/platform-config/{api-readiness,offline-delivery,runtime-diagnostics}`：三页的 emerald/rose/amber/slate 状态块换成 success/danger/warning/surface，与 `/kb`、`/admin-settings` 的状态色现在完全同族。
- `/reviews` 家族：四条全部 redirect，落地页与 Batch 4 验收状态一致。

---

## 5. 强制验证（全部真实运行，逐条退出码）

### 5.1 全量命令矩阵

cwd = `frontend/`（第 11 项在仓库根）。下表是 **§3.9 补丁轮 2 之后**重跑的一遍，即当前工作树终态的验证结果；补丁轮 1 之后、补丁轮 1 之前也各跑过同一组，结论相同。

| # | 命令 | 退出码 | 关键输出 |
|---|---|---|---|
| 1 | `npx tsc --noEmit` | **0** | — |
| 2 | `npm run test:route-ledger` | **0** | `70 physical = 70 tracked = 70 registered routes` |
| 3 | `npm run test:phase0-capabilities` | **0** | `pass 5 / fail 0` |
| 4 | `npm run test:capability-center` | **0** | `5 passed, 0 failed` + `agent catalog presenter tests passed` |
| 5 | `npm run test:artifacts` | **0** | `11 passed, 0 failed` |
| 6 | `npm run test:workflow` | **0** | `skillRunReportShell tests passed` + `ppi-rule-dimensions tests passed` |
| 7 | `npm run test:library-document-knowledge` | **0** | `FileDetailPanel document-knowledge DOM test: passed` |
| 8 | `npm run test:skill-assets` | **0** | `skill-assets helpers passed` |
| 9 | `CI=1 PLAYWRIGHT_BASE_URL=http://127.0.0.1:3102 npm run test:e2e:capability-center` | **0** | `17 passed (18.7s)`（17/17 逐条 ✓） |
| 10 | `npm run build` | **0** | 53 条路由全部产出，无编译错误 |
| 11 | `git diff --check`（cwd = 仓库根） | **0** | — |

补丁轮 2 额外跑了改动文件自带的两个测试（它们**不在任何 npm script 里**，故不在上表）：`PlatformAuthoringPanel.test.ts` → `11 passed, 0 failed`；`PlatformAuthoringPanel.dom.test.tsx` → `2 passed, 1 failed`。该 1 条失败（`structured list add/delete updates rendered JSON draft state`）与类名无关，已用「把这 2 行改回去」和「把整个文件换成 `HEAD` 版本」两种方式各跑一遍，**失败完全一致**，属改造前既有失败，已登记为 §7 R12。

第 9 项运行前已 `lsof -nP -iTCP:3102 -sTCP:LISTEN` 确认 3102 空闲（无输出）；`CI=1` 使 `reuseExistingServer=false`，Playwright 起自己的实例。E2E 覆写的 5 张已跟踪截图已 `git checkout -- tasks/capability-center-screenshots/` 还原，还原后 `git status --short -- tasks/capability-center-screenshots/ frontend/tsconfig.json` 为空。

### 5.2 补丁轮专项证明

**(a) 除已明确延期的中性 bg token 外，全仓无 semantic `/NN`。** cwd = `frontend/`：

    rg -n -e '\b(?:bg|text|border|border-[xytrbles]|ring|ring-offset|from|to|via|fill|stroke|
                outline|divide|decoration|caret|accent|placeholder|shadow)-(?:danger|warning|info|
                success|purple|primary|secondary|muted|accent|destructive|surface|sidebar|card|
                popover|chart|text|content|border|input|ring|foreground|background)[a-z-]*/[0-9]+' src/ \
      | rg -v '\b(?:bg-background|bg-muted|bg-secondary|bg-surface-subtle|bg-surface-raised|bg-surface|bg-card)/[0-9]+'

    → 无输出，exit=1

延期集合（§7 R1，本轮不改）实测仍是 **176 处 / 52 个文件**，与 R1 登记数一致：
`bg-background` 64、`bg-muted` 48、`bg-secondary` 44、`bg-surface-subtle` 17、`bg-card` 3。

**(b) 修好的 5 个类名在生产构建产物里确实存在。** 从 `npm run build` 的输出 CSS 里直接取（`.next-build/static/css/b70cb9f4f940ca6a.css`）：

    .bg-danger-bg   { background-color: var(--danger-bg) }
    .bg-warning-bg  { background-color: var(--warning-bg) }
    .bg-info-bg     { background-color: var(--info-bg) }
    .ring-warning   { --tw-ring-color: var(--warning) }
    .border-l-faint { border-left-color: var(--border-faint) }

即这 6 处从"整条声明不生成"变成"生成并指向既有语义 token"，属**恢复**，不是新增设计面。

**(c) 未取证项。** 这 6 处全部落在条件分支上（danger/warning 预览态、strict 不兼容告警、维护中提示、节点选中且有反馈、继承态左竖线），触发它们需要生成草稿或制造失败请求，与 §6 的登记一致，**渲染态未做浏览器复核**，证据止于「构建产物含该规则 + 类名字符串正确」。

### 5.3 补丁轮 2 专项证明

**(a) 改动范围就是 2 行。** `git diff -- frontend/src/components/skill-editor/PlatformAuthoringPanel.tsx` 相对补丁轮 1 只多这两行；`git diff --name-only` 仍为 **204 个文件**，其中非 `frontend/src/` 的只有 Batch 3 遗留的 `frontend/tests/e2e/capability-center.spec.ts`，与 §8 的登记逐字一致。未新增 / 删除任何文件。

**(b) 两个新类名在生产构建产物里确实存在，四个兄弟分支已同族。** 从补丁轮 2 之后的 `npm run build` 输出 CSS 直接取：

    .border-l-faint   { border-left-color: var(--border-faint) }
    .border-l-info    { border-left-color: var(--info) }
    .border-l-warning { border-left-color: var(--warning) }
    .border-l-success { border-left-color: var(--success) }

同一批产物里 `border-l-blue-500` / `border-l-amber-500` 已扫不到（`rg` 全部 CSS 产物，无输出）。这两个类名原本能正常生成 CSS（不是 D2 失效），所以本次是**同色系归一**而非「恢复渲染」——这一点与补丁轮 1 的 6 处性质不同，不应混为一谈。

**(c) 未取证项（精确口径）。** `carryForwardCards` 的卡片容器本身**总是渲染**，`carryForwardBorderClass` 只决定用哪条左竖线。打开页面的默认状态是「默认/继承」「继承当前版本」，命中的是 `border-l-faint`（补丁轮 1 那处）。本轮改的 `border-l-info`（覆盖 / 新增覆盖 / 覆盖 null）与 `border-l-warning`（显式清空）**只在草稿与已加载版本存在差异时才出现**，要看到必须在 `/skill-studio/prompt` 里手工编辑 authoring meta 字段制造差异。与 §6「各类条件状态」的登记一致：**这两条分支的渲染态未做浏览器复核**，证据止于「构建产物含该规则 + 类名字符串正确 + §3.4 映射表确定性」。

### 工作区副作用已精确还原

- `npm run test:e2e:capability-center` 会覆写 5 张已跟踪截图。已先复制到 `batch-5-6/e2e-viewports/` 留证，再 `git checkout -- tasks/capability-center-screenshots/` 还原。最终 `git status --short -- tasks/capability-center-screenshots/` 为空。
- `npm run dev -- --port 3200` 会往 `frontend/tsconfig.json` 追加冗余 `include` 行，已在停止 3200 后 `git checkout -- frontend/tsconfig.json` 还原。最终 `git status --short` 中不含 `tsconfig.json` 与那 5 个 PNG。
- 本任务开始前已存在的 dirty diff 与未跟踪项（`tasks/frontend-ui-visual-refresh-baseline-2026-07-26/`、`tasks/frontend-ui-visual-refresh-plan-2026-07-26.md`、`tasks/frontend-ui-visual-refresh-results/`）全部保留，未恢复、未覆盖、未删除。

---

## 6. 无法取证的项（不造数据）

| 路由 | 原因 | 处置 |
|---|---|---|
| `/agents/[skillId]` | `GET /capability-library?presentation=agent` 实测 `total = 0`，库中无 Agent 记录。用真实 skill id 访问只渲染既有的「无法打开智能体」错误态 | 记为 `unable-to-evidence`。错误态本身已取证（`regression-1440/agents-detail-1440.png`，暖灰 0、danger 语义色正常）。已修其 `border-primary/20 bg-primary/10` 图标块，与 Batch 4 `/my-skills` 同一处置，但**正常内容态无法取证** |
| `/scheduled-tasks/[taskId]` | `GET /scheduled-tasks` 实测 `total = 0` | 列表页（空状态）已取证；详情页记为 `unable-to-evidence`。其 owner 的 D2 修正与列表页同源、同一段代码模式 |
| `/skill-packages/[packageId]` | 无可安全只读访问的能力包记录 | 同上。已修其 D1 5 处与 `bg-destructive/10` |
| `/skill-studio/eval/[skillId]/iterations/[iterationId]` | 无可安全只读访问的 eval iteration 记录 | 同上。已修其 D1 4 处与 `bg-*-bg/60` |
| `/skills/nl-author` 的"生成预览之后"面板族（`PreviewPanel`、`MethodReadinessPanel`、`DryRunPanel`、`RevisionPanel`、`SourceBinder`、`WarningsPanel`、`ReviewTypeSelector`） | 渲染这些面板必须先**生成一份草稿**，等于创建业务数据 | 源码已按同一确定性映射归一（`rgba(8,145,178,*)`→`info`、`rgba(248,250,252,*)`→`surface-raised`、调色板色→语义 token），但**渲染态未取证**。初始态（Hero + NLInputPanel + 空态）已取证 |
| chat_first 独占壳 | 账号存在但无凭据，且不得创建/修改账号 | 本轮未再改 `ChatShellHeader`（Batch 4 已处置并用浏览器侧 `/auth/me` 改写取过证），沿用 Batch 4 §4.3 的结论 |
| 各类条件状态（error / empty / hover / selected / dirty 表单） | 触发部分状态需要写入或失败请求 | `bg-*-bg`、`border-*-border`、`hover:*` 这类修正中约 30 处落在条件分支上，源码已改、渲染态未逐一取证。已在 Route Ledger 逐条标注为「条件分支，安全默认态未渲染」 |

---

## 7. 明确剩余问题

| # | 问题 | 状态 | 归属 |
|---|---|---|---|
| R1 | `bg-background/NN`、`bg-secondary/NN`、`bg-muted/NN`、`bg-surface-*/NN` 共 **176 处**仍静默渲染为透明。根治需要把 token 改成 RGB 三元组并改 `tailwind.config.ts`（两者本轮均只读） | **未修，需批准** | 这些是中性布局层、无可见缺陷；凭空加底色超出授权。真正造成遮挡的 3 处已在 §3.2 单独修掉 |
| R2 | 裸 `border` 工具类取 Tailwind 默认 `gray-200`，全站性问题。本轮只就地修了实测画出暖灰的 13 个 owner、67 处；未渲染到的分支仍会命中 | 部分修 | 根治要改 `tailwind.config.ts` 的 `borderColor.DEFAULT`，Plan 只读。**待批准** |
| R3 | `/chat/[sessionId]` 的 Markdown `<blockquote>` 左竖线仍是 `@tailwindcss/typography` 默认暖灰（5 处） | 未修 | 需在 `tailwind.config.ts` 定制 `typography` 主题，只读。同 Batch 4 R4 |
| R4 | `components/skill-editor/FileBindingsPanel.tsx` 仍有 1 处 D1 失效类名 | 未修 | 全仓无 import 的死代码，不在任何路由闭包内。建议单独走死代码清理，不混进视觉改造 |
| R5 | `/login`(30 处) 与 `/platform-config/branding` + `BrandIdentity`(18 处) 的硬编码 hex | 不修 | 均为在册配色的硬编码写法或品牌预览色板，属存量、非越界色。Plan §6.1「存量文件不做无上界扫描」 |
| R6 | React Flow 内建 Controls 的 `rgb(238,238,238)` 边框（`/skill-studio/flow*` 各 2 处） | 不修 | 第三方库自带样式，不经过本产品类名；覆盖它要写全局选择器，属新增设计系统面 |
| R7 | `text-red-600 focus:bg-red-50`（退出登录/删除菜单项）在 `ChatShellHeader`、`ChatSessionSidebarNav` 与**冻结的** `app-sidebar.tsx` 中三处写法一致 | 不修 | 同 Batch 4 R8：只改前两处会与冻结 Sidebar 基线分叉 |
| R8 | `rounded-xl`(10.5px) / `rounded-2xl`(14px) 与 8/12/16 体系并存（60+ 处） | 不修 | 同 Batch 4 R7；肉眼差 ≤2px。本轮只在因别的原因（删 28px 超大圆角、删玻璃卡）已经改写的行上顺带对齐 |
| R9 | Dark Mode | 未做 | 按 Plan 留在 Later。`.dark` 段本轮零改动（`git diff` 可证）。`ui/sonner.tsx` 新增的四组语义变量指向的 token 在 `.dark` 里有既有定义，不引入新的 dark 行为 |
| R10 | `/releases` 的 19 条 `Select controlled/uncontrolled` console 警告 | 不修 | 存量受控/非受控实现问题，属行为层，改它超出「只改 UI 表现」的授权。已核实改造前后逐字一致 |
| R11 | `bg-white` / `text-white` 共 **41 处 / 26 个文件**（基线 84 处）未归一到 `bg-card` / `text-primary-foreground` 等 token | 未修，**新登记** | Tailwind 无彩内建色，不在 §3.4 那 23 个调色板族里，本轮 D4 未把它列入映射表。浅色下与 `--card` 同为白、无可见缺陷；真正影响的是 Dark Mode（R9，按 Plan 留在 Later）。补丁轮 2 的全仓扫描（§3.9）扫到并如实登记，未擅自扩改 |
| R12 | `PlatformAuthoringPanel.dom.test.tsx` 的 `structured list add/delete updates rendered JSON draft state` 一直失败 | 未修 | **改造前既有失败**：把补丁轮 2 那 2 行改回去、以及把整个文件换成 `HEAD` 版本，各跑一遍失败完全一致。该文件不在任何 npm script 里，从未被门禁覆盖，与类名和视觉改造无关，不应混进本轮 |

> 原 R11（`PlatformAuthoringPanel.tsx:290/291` 的 `border-l-blue-500` / `border-l-amber-500` 记为「不修 / 扩范围」）**已删除**：Codex 第二轮终审判定该结论不成立，理由与逐条对照见 §3.9，两处已按 D4 映射表改为 `border-l-info` / `border-l-warning`。

---

## 8. 边界自查

- **未改** `backend/**`、数据库、API、认证、权限、Feature Flag、路由、redirect、Query / SearchParams 语义、事件 Handler、数据字段、CRUD、确认流程、业务文案、产品能力注册表。`git diff --name-only | grep -v '^frontend/src/'` 只剩 Batch 3 遗留的 `frontend/tests/e2e/capability-center.spec.ts`。
- **§3.8 补丁轮同样守住这条边界**：只改 4 个文件的 6 个类名字符串，未动逻辑、条件、Handler、路由、API、Sidebar、`tailwind.config.ts`、`globals.css`、配置或测试语义。
- **§3.9 补丁轮 2 同样守住这条边界**：只改 `PlatformAuthoringPanel.tsx` 的 2 个类名字符串，未动其它任何文件、未动逻辑、条件、状态字符串、Handler、路由、API、Sidebar、`tailwind.config.ts`、`globals.css`、配置或测试。`git diff --name-only` 仍为 204 个文件，与补丁轮 1 后完全一致。
- **未改** `frontend/src/lib/api.ts`、`frontend/src/lib/product-capability-registry.json`、`context/theme-provider.tsx`、`tailwind.config.ts`、`package.json` / `package-lock.json`（逐条 `git diff --name-only` 核对，均不在列）。
- **未改冻结 Sidebar owner**：`components/layout/app-sidebar.tsx`、`components/ui/sidebar.tsx`、`components/layout/nav-group.tsx`。
- **未改** `frontend/src/app/globals.css`（本轮零改动；diff 中仍只有 Batch 1 的三个阴影令牌）。`.dark` 段无任何新增或修改。
- **未新增**假入口、假按钮、假数据、路由、依赖、组件、设计令牌或 CSS 变量（`ui/sonner.tsx` 新增的是把既有 token 接到 sonner 已有变量上，不是新令牌）。
- **未新增 / 删除任何测试**；本轮**未修改任何测试文件**（`git diff --name-only` 里的两个测试文件是 Batch 3 遗留）。
- **未重做 Batch 0–4**：`/my-skills` 的布局、信息密度、筛选结构与真实动作零改动（17 条 E2E + `test:capability-center` 全绿）；对 Batch 4 owner 的改动限于其**条件分支上的失效类名**，并已做 20 条路由回归取证。
- **高密度工作区**（Skill Studio、chart 工作台、文档蒸馏、`/kb`、`/admin-settings`、`/skill-runs/[runId]`、Chat）的布局、信息密度、区域顺序、操作顺序、区域尺寸全部保持原状；未套用 `/my-skills` 的四列卡片布局。
- **Light Mode 保持**：未改 ThemeProvider、未改 dark 行为、未做暗色适配扩展。
- **未提交、未推送、未合并、未发布**；未创建 / 修改 / 删除任何业务记录。
- `:3200` 实例已停止；主工作区 `:3000` 全程未使用、未停止；`3102` 只在 E2E 期间由 Playwright 自建自销。
- 本任务开始前的 dirty diff 与未跟踪文件全部保留，未覆盖、未恢复、未格式化、未顺带提交。

---

## 9. 证据清单

```
tasks/frontend-ui-visual-refresh-results/
  route-ledger.md                     70 路由终态（changed / inherited / unable-to-evidence 逐条 + 原因）
  batch-5-6-results.md                本文件
  batch-5-6/
    before-1440/    50 张 1440×1024 + 4 张 390×844 改造前截图 + metrics.json
    after-1440/     同一组改造后截图 + metrics.json（同脚本 / 同账号 / 同记录）
    regression-1440/ 20 张 Batch 4 路由回归截图 + metrics.json
    control-states/  focus / disabled / selected / dropdown 截图 + control-states.json
    dark-temp/       DevTools 临时 dark class 的卡片页与 Dropdown 页截图（未写入代码）
    e2e-viewports/   E2E 自带 360/640/768/1280 + filtered-1280（改造后，已在还原工作区前留存）
```

代表页 1440×1024（Plan 要求的四类）：`after-1440/studio-{prompt-detail,flow-detail,chart-detail,eval}-1440.png`、`after-1440/{doc-distillation-detail,kb}-1440.png`、`after-1440/{platform-config,admin-settings,users}-1440.png`、`regression-1440/{skill-run-detail}-1440.png`（`/reviews/[runId]` 的实际落地页）。
高密度代表页 390×844：`after-1440/{studio-prompt-detail,doc-distillation-detail,platform-config,reviews}-390.png`。
