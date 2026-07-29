# Login Branding Design QA

## Comparison target

- Source visual truth: `/Users/ryan/.codex/generated_images/019f8293-a9bf-7122-97cb-41022a68c033/exec-461bc897-a3bb-451f-bfc3-0cf9480b5d4c.png`
- Implementation route: `http://127.0.0.1:3000/login`
- Implementation screenshot: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/implemented-login-final-desktop.png`
- Desktop viewport: `1440 x 1024`
- State: unauthenticated login, public branding loaded, current Qilu deployment using a custom institution logo and the default product mark
- Full-view comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-design-comparison-final.png`
- Focused brand-region comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-brand-region-comparison.png`
- Focused form-region comparison: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/login-form-region-comparison.png`
- Mobile evidence: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/implemented-login-mobile-final.png` at `390 x 844`
- Admin configuration evidence: `/Users/ryan/.codex/visualizations/2026/07/21/019f8293-a9bf-7122-97cb-41022a68c033/branding-admin-page-viewport.png`

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: the Chinese editorial headline, product hierarchy, form labels, and button type preserve the source hierarchy and readable optical weight. The implementation uses the project's installed font stack plus a system serif fallback for the editorial headline; minor glyph-shape differences from the generated mock are acceptable P3 variation.
- Spacing and layout rhythm: the desktop split, left brand grid, form width, field heights, button placement, support line, and footer divider align with the source at the same viewport. The mobile layout collapses to a single focused login surface without horizontal overflow.
- Colors and visual tokens: ice-white, pale mist-blue, deep ink-blue, cobalt, and restrained institutional green match the selected direction and the existing product tokens. Contrast remains sufficient for labels, inputs, button copy, and supporting text.
- Image quality and asset fidelity: the real uploaded Qilu institution lockup is used and remains sharp. It contains the deployment's additional institutional wording, so it intentionally differs from the simplified generated mock. No placeholder, CSS-drawn logo, or handcrafted SVG replaces a source asset.
- Copy and content: all approved login copy is present and supplied by public branding configuration. Empty optional copy collapses instead of reserving blank space.
- Icons and controls: standard library icons are aligned consistently. Username, password visibility, loading, error, and submit controls are implemented as semantic interactive elements.
- Accessibility and behavior: labels are associated with fields, the password toggle has a dynamic accessible name, errors use `role=alert`, focus styles remain visible, and the mobile surface keeps primary actions within the viewport.

## Comparison history

### Pass 1

- P2: the left support line was anchored too close to the viewport bottom, while the form gaps were too compressed.
- P2: autofocus introduced a blue focus state absent from the selected source.
- P2: the existing white-backed institution asset looked like a separate card on the pale brand surface.
- Fixes: moved the support line into the editorial rhythm, expanded form spacing, removed initial autofocus, blended the real logo's white background into the surface, and reduced button shadow.
- Post-fix evidence: `implemented-login-v2.png` and `login-design-comparison-v2.png`.

### Pass 2

- P2: the centered form group still sat above the source alignment after its internal spacing increased.
- P2: the mobile institution image overrode its container max width and caused horizontal overflow.
- Fixes: shifted the desktop form group down, restored the institution asset's responsive max width, and rechecked the password toggle and all visible mobile content at `390 x 844`.
- Post-fix evidence: `implemented-login-final-desktop.png`, `implemented-login-mobile-final.png`, and `login-design-comparison-final.png`.

### Final pass

- Full and focused comparisons show matching hierarchy, proportions, form geometry, and editorial rhythm.
- Browser console warnings/errors checked on the final login route: `0`.
- Primary interactions tested: password visibility toggle changes the input to text; admin institution-image mode switches between custom, system default, and hidden without saving or mutating current deployment data.

## Follow-up polish

- P3: a transparent PNG version of the Qilu lockup would provide slightly cleaner antialiasing than the existing white-backed upload, but the current rendering is visually integrated and does not block handoff.

## Claude review closure

- The desktop institution wrapper is now rendered only when the institution identity has visible content. Hidden/empty and custom-without-image states return no identity DOM and reserve no 72px block.
- Uploading one image slot now reconciles only that slot's server-persisted mode. An unsaved mode edit in the other slot is preserved; the product-upload and institution-upload directions are covered by a pure state regression test.
- The branding context exposes an initial-load state. Browser navigation and reload both showed only a neutral loading surface on the first DOM snapshot, followed by the configured Qilu identity after the public branding request completed; `MedAI OS` was never rendered as the loading frame.
- The final mobile DOM measured `390px` viewport, document, and main widths with no horizontal overflow. Browser console warnings/errors remained `0`.
- Added direct regressions for institution/product image modes, hidden/custom-missing collapse, legacy `login_logo_url` normalization, relative asset URL resolution, invalid mode fallback, product-logo write rollback, and missing stored product files.
- Closure verification: 15 backend unit tests passed; all three focused frontend test files passed; `tsc --noEmit`, `npm run build`, and `git diff --check` passed.

final result: passed

---

# Sidebar selection hierarchy design QA

## Comparison target

- Source visual truth: `/Users/ryan/.codex/generated_images/019f9f3b-471d-7380-89c0-63e87460c1ef/call_MwXT2PrnNvLhZcWxrDGshqZI.png`
- Browser-rendered implementation: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/sidebar-selection-hierarchy-implementation-1440x936.jpg`
- Same-input comparison: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/sidebar-selection-hierarchy-design-qa-comparison.png`
- Viewport and implementation pixels: `1440 x 936`, device density `1`
- Source pixels: `1023 x 1537`; normalized to `624 x 936` in the comparison
- Implementation comparison crop: left `624 x 936` pixels from the full browser capture
- State: authenticated Admin, `/library`, expanded product shell, `知识` selected, task search empty

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: the project font stack and existing compact navigation type scale are intentionally preserved. The active label has the source's stronger white weight and short cyan underline without changing product-wide typography.
- Spacing and layout rhythm: the production sidebar remains denser than the generated concept because it must retain the real recent-task list. The three target controls now have distinct silhouettes: compact filled CTA, quiet tonal navigation band, and transparent utility search row.
- Colors and visual tokens: the existing navy, royal blue, cyan, and muted slate tokens are reused. The active band is reduced to `rgba(93, 140, 192, 0.13)` and no longer carries the previous bright outline or shadow.
- Image quality and asset fidelity: no new raster assets are required. Existing product branding and Lucide navigation icons are preserved; no placeholder or handcrafted icon replacement was introduced.
- Copy and content: all existing Chinese labels and real task content are unchanged.
- Accessibility and behavior: the task search remains a semantic `searchbox`, its focus state uses the cyan divider, and filtering was exercised against the real task list. The concept's `⌘K` hint was intentionally omitted because the real product already assigns `⌘K` to global search; showing the same shortcut here would be misleading.

## Full-view comparison

- The source and implementation appear together in `tasks/sidebar-selection-hierarchy-design-qa-comparison.png`.
- The directly comparable hierarchy matches: only `新建任务` reads as a primary button, `知识` reads as current location, and `搜索任务` reads as a subdued utility input.
- The implementation retains the real page and task-list density rather than enlarging the entire sidebar to the concept image's presentation scale.

## Focused-region comparison

- The left sidebar region is readable at native browser density in the full capture, so a separate focused crop is not required.
- Browser-computed and visible evidence confirm that the selected row has no left border, no shadow, a low-contrast band, and a short cyan label underline.

## Comparison history

### Pass 1

- P2: the existing active-state Tailwind utilities overrode the first custom band rule, leaving the old bright outline/shadow visible.
- Fix: scoped the product-shell selection style and made its active background, border, radius, overflow, and shadow declarations authoritative.
- Post-fix evidence: the browser capture shows the quiet band and underline with the old pill outline removed.

### Pass 2

- P1: directly implementing the generated `⌘K` hint would conflict with the existing global-search shortcut and misstate behavior.
- Fix: retained the transparent search-row treatment but removed the duplicate hint and listener.
- Post-fix evidence: sidebar filtering returned five matching real tasks for `validation-default`; the final default-state capture shows the neutral empty search row.

### Final pass

- Browser console warnings/errors on the final `/library` state: `0`.
- Primary interaction tested: sidebar task search accepts input, filters the real recent-task list, and preserves the selected `知识` navigation state.
- TypeScript and focused sidebar feature-flag tests passed.

## Follow-up polish

- None required for the requested hierarchy correction.

final result: passed

---

# Management center section spacing design QA

## Comparison target

- Source visual truth: `/var/folders/60/1kx6j9_90fs6yp24pzy0rm200000gn/T/codex-clipboard-f9801f60-c6d0-491c-9d6f-39cace745777.png`
- Browser-rendered implementation: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-desktop.png`
- Same-input comparison: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-comparison.png`
- Desktop viewport and implementation pixels: `1547 x 624`, device density `1`
- Source pixels: `3094 x 1248`; normalized to `1547 x 624` for comparison
- Mobile evidence: `/Users/ryan/.codex/visualizations/2026/07/26/management-center-section-spacing-mobile.png` at `390 x 844`
- State: authenticated Admin, standard product shell, management center directory

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: unchanged from the approved implementation; group headings and entry hierarchy remain consistent.
- Spacing and layout rhythm: the three desktop inter-section gaps now measure `49px` at the project's `14px` root font size, up from the previous approximately `28px`. Mobile gaps measure `42px`. Entry-level spacing and grid columns are unchanged.
- Colors and visual tokens: unchanged.
- Image quality and asset fidelity: no image assets are involved; existing Lucide icons remain unchanged.
- Copy and content: unchanged.
- Responsiveness: the `390px` viewport has four sections, `42px` inter-section gaps, and no horizontal overflow (`scrollWidth = clientWidth = 390`).
- Browser console warnings/errors: `0`.
- Primary interactions: none required for this spacing-only change; route rendering and all entry links remain covered by the focused DOM test.

## Full-view comparison

- The source and implementation are combined in `management-center-section-spacing-comparison.png`.
- The source omits the product shell while the implementation includes it, so shell geometry is intentionally excluded from judgment. The directly comparable content region shows clearer separation between all four groups without changing entry density.

## Focused-region comparison

- Not needed: the requested change affects the full-page vertical rhythm, and the group headings and entry rows are readable in the normalized full-view comparison.

## Comparison history

### Pass 1

- P2: the four groups used the same compact `space-y-8` separation, producing approximately `28px` of visible desktop gap and making the categories read as one compressed block.
- Fix: changed only the shelf root to `space-y-12 lg:space-y-14`.
- Post-fix evidence: desktop gaps are consistently `49px`; mobile gaps are consistently `42px`; entry grids, copy, icons, and routes are unchanged.

## Follow-up polish

- None required for the requested spacing correction.

final result: passed

---

# Chat conversation-first design QA

## Compared surfaces

- Reference: `/Users/ryan/.codex/generated_images/019f8fd7-0a30-7e30-b20c-e2c6d70cb72f/exec-f28204b9-a3ee-42ae-8059-c6afd9415ba7.png`
- Real implementation: `tasks/chat-ui-conversation-first-evidence/real-plain-standard-admin-1440x900.png`
- Same-input comparison: `tasks/chat-ui-conversation-first-evidence/reference-vs-implementation.png`
- Viewport: `1440x900`
- State: standard shell, expanded saved global navigation, historical plain-answer session

## Visual review

- P0: none.
- P1: none.
- P2: none.
- The answer is the dominant surface; legacy “结果 / 查看结果 / 查看执行详情” wrapping is absent.
- Header, session navigation, message column, and bottom composer preserve the reference hierarchy without replacing the existing product shell.
- The real expanded global navigation and full historical session list are intentionally retained because the approved scope preserves the user's saved navigation state and existing data.
- No horizontal overflow, clipped primary action, duplicate assistant body, or duplicate file name was observed.

## Interaction review

- Composer add/tool menus, input focus, capability selection, file download, evidence display, mobile session Sheet, and saved expanded/collapsed navigation states passed browser automation.
- Real plain, file-result, grounded-answer, and partial/selection sessions loaded with zero browser console warnings or errors during the final manual smoke.

final result: passed

---

# Sidebar navigation spacing design QA

## Comparison target

- Source visual truth: `/Users/ryan/.codex/generated_images/019f9f3b-471d-7380-89c0-63e87460c1ef/call_Zj0IvGV9EmMBaR2Ypinpehc7.png`
- Browser-rendered implementation: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/sidebar-navigation-spacing-option-2-implementation-1440x936.jpg`
- Same-input comparison: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/sidebar-navigation-spacing-option-2-design-qa-comparison.jpg`
- Viewport and implementation pixels: `1440 x 936`, device density `1`
- Source pixels: `1555 x 1011`; normalized to `1440 x 936` for comparison
- State: authenticated Admin, `/library`, expanded product shell, `知识` selected, task search empty

## Findings

- No actionable P0, P1, or P2 differences remain.
- Fonts and typography: unchanged; the existing compact Chinese navigation labels, weights, and icon sizes remain consistent with the selected reference.
- Spacing and layout rhythm: product-shell navigation now measures `35px` row height and `5.25px` inter-row gap under the project's `14px` root scale (`h-10` and `gap-1.5`). The six-item block is visibly more breathable while retaining several recent tasks above the fold.
- Colors and visual tokens: unchanged; the active low-contrast band and cyan underline remain intact.
- Image quality and asset fidelity: no new UI assets were required. Existing brand and Lucide icons remain unchanged.
- Copy and content: all labels, task titles, and library content are unchanged.
- Accessibility and behavior: semantic links, active route state, collapsed-sidebar sizing, task search, and keyboard focus behavior are preserved. Browser console warnings/errors: `0`.

## Full-view comparison

- The selected source and browser implementation are combined in `tasks/sidebar-navigation-spacing-option-2-design-qa-comparison.jpg`.
- Both show the intended balanced rhythm without turning navigation entries into separate cards or displacing the search and recent-task regions.

## Focused-region comparison

- The sidebar is readable at native density in the full comparison; no separate crop is required.
- Browser measurements cover all six production navigation links and confirm uniform row height and gap.

## Comparison history

### Final pass

- First visual comparison found no actionable P0/P1/P2 mismatch.
- No post-comparison code changes were required.
- Primary interactions remain covered by the focused sidebar DOM test and the existing Phase 0 capability suite.

## Follow-up polish

- None required for the selected spacing adjustment.

final result: passed

---

# 文档按目标整理工作台：设计 QA

## 结论

本轮没有遗留可操作的 P0/P1/P2；审核工作台在既有产品 UI 语言内实现了参考图要求的三栏关系、审核操作层级和固定发布信息。

## 比对对象与状态

- 视觉事实源：`tasks/document-distillation-review-workbench-fidelity-reference-2026-07-29.png`
- 实现截图：`design-qa-implementation-1672x941.png`
- 全视图并列比对：`design-qa-comparison.png`
- 证据检查器聚焦并列比对：`design-qa-comparison-inspector.png`
- 路由状态：`tab=review&run=targeted_3d7be5723e99405ba040e1a80cbb8002`；真实本地文档数据、首条待决定候选、未执行任何审核/发布写操作。
- CSS 视口：1672×941；另外在 1280×941 检查纵向回落。
- 源图：1672×941 PNG、72 dpi；实现捕获：1615×941 JPEG、72 dpi。浏览器捕获层在相同 CSS 视口下输出 1615px 宽，故全视图没有把任一面横向拉伸；以相同高度并列、并用聚焦证据栏图核对内容区。两面均以其原始像素密度展示。

## 比对历史

### Pass 1 — blocked

- [P1] 表格表头节点在证据区被字符串化。
  - 位置：审核工作台的右侧证据检查器；同一 API 形状也会在发布后的“当前整理结果”页出现。
  - 证据：浏览器初次捕获中可见 `表头路径：[object Object]`。
  - 影响：来源表格路径不可读，直接损害人工审核中最重要的原文证据核对。
  - 修复：`DocumentContentReview.tsx` 和 `CurrentDerivedDocumentView.tsx` 只提取路径节点的可读 `text`，兼容旧字符串数组并忽略无文本节点；DOM 回归覆盖两种阅读面。

### Pass 2 — passed

- 复捕获后，右侧证据区展示 `表头路径：证据来源；定义；证据级别`，不再出现 `[object Object]`；控制台错误数为 0。
- 1280px 下目标队列、候选表和证据检查器都仍存在，并依“目标 → 候选 → 证据”纵向排列；没有重叠或隐藏持久操作。

## 必检保真面

- **字体与排版：** 保留现有应用的字体、字号层级与小号辅助文本，而不是照抄参考图的另一套视觉风格；标题、筛选、表格、检查器和固定栏的层级可扫读。真实文档内容比效果图更长，表格采用截断与换行，没有压到相邻列。
- **间距与布局节奏：** 1672px 下左侧目标队列、中部扁平候选表、右侧单一证据检查器同时可见，固定进度/发布栏始终可见；聚焦图确认检查器的操作、来源和路径按正确顺序分组。1280px 回落没有形成第二套信息架构。
- **颜色与视觉 token：** 使用现有深色侧栏、语义 Badge、边框、按钮与状态 token；未照搬参考图中会破坏当前产品语言的蓝色和字体。待决定/已保留/已排除均有文字，状态不只依赖颜色。
- **图片与资产质量：** 本页无需要复刻的照片、插画或自定义图形资产；图标继续使用项目已有的图标库，没有以 CSS/文本伪造参考图资产。
- **文案与内容：** 使用后端真实字段：`来源解析批次`、`原文依据 N 条`、`表格待核对`、`发布 A 条保留内容`。未复制参考图里不存在可靠数据契约的 `v3`、证据强度、上传新版本等文案。

## 交互与可访问性核对

- 左侧目标卡以 URL `run` 选择，当前目标有文字与 `aria-current` 标识；新建入口始终可见，执行中的目标只阻止新建，不挤走待审核目标。
- 候选采用语义 `table`；选择框、单条保留/排除、分页与检查器上下条都有可读标签。
- 已选数量与检查器当前位置分开显示；表头全选仅选择当前页，筛选变化会清空选择。
- 未对真实文档执行保留、排除、发布、丢弃或重新解析。

## 验证记录与残余测试缺口

- 通过：`npx tsx src/components/document-distillation/DocumentDistillationProductUx.dom.test.tsx`。
- Claude closure：补齐“当前整理结果”中旧式字符串与对象式表头节点混排的断言；P0/P1/P2 均为 none，结论 READY。
- 通过：`npx tsx src/components/document-distillation/DocumentReviewTargetQueue.dom.test.tsx`。
- 通过：`npm run test:library-document-knowledge`（仅有既存 React ref 警告）。
- 通过：`npm run build`。
- 通过：后端定向 117 项（目标并存、发布运行身份、旧基线冲突、决定快照等）。
- 残余基线缺口：`DocumentSourceWorkspace.dom.test.tsx` 在本 worktree 与未改动的 `main` 都以退出码 137 被系统终止，没有断言输出；因此串行 `test:document-distillation-phase-c` 已依次通过新增及前置用例，但在该既有资源终止处不能跑到末尾。它不由本次变更引起，未在本任务中修改。

## 实施检查单

- [x] 目标队列、候选表、单一证据检查器和固定发布栏落地。
- [x] 目标 URL、审核快照、表格门禁和发布 CAS 均保持既有调用边界。
- [x] 两个证据阅读面均可读地展示对象式表头路径。
- [x] 1672px 与 1280px 浏览器复验，无新增控制台错误。

final result: passed
