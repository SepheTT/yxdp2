# Skill / Workflow 创建与高级画布 Design QA

**Source visual truth**

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/ui-mockups/create-capability-direction-3-step-wizard.png`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/ui-mockups/workflow-step-3-advanced-canvas.png`

**Implementation evidence**

- `tasks/ui-qa/create-capability-entry-implementation.png`
- `tasks/ui-qa/workflow-advanced-canvas-implementation.png`
- Combined full views: `tasks/ui-qa/create-capability-entry-comparison.png`, `tasks/ui-qa/workflow-advanced-canvas-comparison.png`
- Focused comparison: `tasks/ui-qa/workflow-condition-inspector-comparison.png`

**Capture normalization**

- CSS viewport: `1487 x 1058`; secondary resilience check: `1024 x 768`.
- Source pixels: `1487 x 1058`; implementation pixels: `1487 x 1058`.
- Device density: source and implementation compared at equal pixel dimensions; no density resampling was needed.
- Theme/auth/state: authenticated desktop, light theme. Entry is step 1 with neither type selected. Workflow is an unpublished `general_workflow_v1` with a condition selected and Yes/No branches visible.

**Full-view comparison evidence**

- Entry preserves the frozen hierarchy: explicit Skill/Workflow choice, three-step progress, no automatic publish promise, clinical Method escape hatch, disabled next action before selection.
- Advanced canvas preserves the three-column editor, six-node palette, graph-directed execution, explicit Yes/No edges, structural status, selected-node inspector, Preview and explicit Publish actions.
- The implementation intentionally uses the current yxdp2 shell width, typography tokens, Lucide icon family and existing button/card primitives. This makes it denser than the illustrative mock, but does not remove, hide, reorder or clip any core control.

**Focused region comparison evidence**

- The condition/inspector comparison confirms that selecting the condition highlights the node, keeps both labeled branch ports visible, and exposes name, ValueRef, operator, comparison value and branch semantics in the right inspector.
- Text remains readable at the native screenshot size. The implementation uses a more compact node card than the mock, classified below as non-blocking P3 polish because branch topology and configuration remain unambiguous.

**Required fidelity surfaces**

- Fonts and typography: existing product font stack and optical hierarchy are consistent; no clipped or colliding labels were observed. Node secondary text is smaller than the illustrative mock but remains readable at the target viewport.
- Spacing and layout rhythm: cards, panels and controls align to the existing yxdp2 shell. The `1024 x 768` entry check had `scrollWidth == innerWidth` and no overlap. The canvas fills the available viewport instead of ending at a fixed 680 px height.
- Colors and tokens: primary blue, muted surfaces, semantic green/red branch states and disabled states use existing product tokens with adequate contrast.
- Image quality and asset fidelity: the target contains no photographic or illustrative product imagery. Implementation uses the existing Lucide icon library; there are no placeholder images, handcrafted SVGs, CSS drawings or emoji substitutes.
- Copy and content: all creation, blocking, draft, Preview and Publish labels are standalone Chinese product copy. “参考来源” semantics are not overstated as per-sentence evidence.
- Accessibility/interaction: choices and palette items are semantic buttons, selected/disabled states are visible, inspector fields retain labels, and the 1024 px check did not hide persistent controls.

**Primary interactions tested**

- Opened the dual-entry page and verified its empty/disabled state.
- Opened the advanced canvas, selected a condition node, and verified the editable inspector and Yes/No topology.
- Verified the entry at `1024 x 768` with no horizontal overflow.
- Browser console-log collection is not exposed by the current in-app Browser API. The rendered pages showed no Next.js error overlay; the temporary Next dev server returned the inspected routes with HTTP 200 and no runtime error output.

**Findings**

- No actionable P0/P1/P2 visual or interaction findings remain.
- [P3] Entry and canvas density are more compact than the illustrative mock because the implementation stays inside the current yxdp2 shell and editor grid. This can be revisited only if later user testing shows a readability problem; it does not block this frozen flow.

**Comparison history**

1. Initial advanced-canvas pass found a P2: the editor ended at a fixed 680 px height and fit-to-view made nodes unnecessarily small.
2. Fix: changed the canvas/editor minimum height to the available viewport and added a guarded minimum zoom; the QA fixture positions were normalized so the two branches read left-to-right.
3. Post-fix evidence: `tasks/ui-qa/workflow-advanced-canvas-implementation.png` and both workflow comparison images show a full-height canvas, visible branch labels and an operable right inspector. No P0/P1/P2 issue remained.

**Implementation checklist**

- [x] Same-size source/implementation full-view comparison.
- [x] Focused condition/inspector comparison.
- [x] Alternate desktop-width overflow check.
- [x] Core entry and graph interaction check.
- [x] Post-fix recapture.

## 2026-08-08 M5 补充验收：候选画布与共享 React Flow 样式

**本轮 source visual truth**

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/ui-mockups/workflow-product-review-2026-08-07/copy-v2-03-advanced-canvas.png`（1485 × 1059，高级画布、选中步骤、右侧设置面板）

**本轮 implementation screenshots**

- 新候选首次打开，1280 × 800：`tasks/workflow-v2-qa-2026-08-08/27-workflow-fresh-candidate-canvas-fixed-1280x800.jpg`
- 新候选首次打开，1440 × 900：`tasks/workflow-v2-qa-2026-08-08/28-workflow-fresh-candidate-canvas-fixed-1440x900.jpg`
- 已发布编辑器高级画布，1440 × 900：`tasks/workflow-v2-qa-2026-08-08/29-workflow-published-editor-canvas-fixed-1440x900.jpg`
- 已发布编辑器高级画布，1280 × 800：`tasks/workflow-v2-qa-2026-08-08/30-workflow-published-editor-canvas-fixed-1280x800.jpg`
- 已发布编辑器同 source 尺寸：`tasks/workflow-v2-qa-2026-08-08/31-workflow-published-editor-canvas-reference-size-1485x1059.jpg`
- 已发布编辑器选中“生成回答”步骤、同 source 尺寸：`tasks/workflow-v2-qa-2026-08-08/33-workflow-editor-selected-node-reference-size-1485x1059.jpg`
- 同尺寸合并对照（左 source、右 implementation）：`tasks/workflow-v2-qa-2026-08-08/34-reference-left-current-right-selected-advanced-canvas-1485x1059.jpg`

**本轮 browser pixel evidence**

- `/skill-studio/ai-create` 在 1280 × 800：候选框 510.2 × 448，3 个节点与 2 条连线全部完整位于框内；节点库未嵌入候选框；`body.scrollWidth == innerWidth == 1280`。
- 同页 1440 × 900：候选框 561.6 × 448，3 个节点与 2 条连线全部完整位于框内；`body.scrollWidth == innerWidth == 1440`。
- 两档都验证了首次打开以及“简单步骤 → 高级画布”重开；`.react-flow__viewport` 的 computed `transform-origin` 都是 `0px 0px`。
- 真实卡片原始宽度分别落在 212–256 px，未再出现修复前单卡 506.234 px 把输出节点推到框外的情况。
- 已发布编辑器在 1280 × 800 与 1440 × 900 均保留节点库、3 个完整节点、2 条连线、步骤选择与右侧设置面板；没有水平溢出，卡片截断没有破坏标题或步骤辨识。

**本轮 same-state visual comparison**

- source 与 implementation 都是高级画布、选中一个生成类步骤、右侧设置面板打开的状态，并以 1485 × 1059 同尺寸合并后检查。
- 当前实现延续 source 的三栏结构、节点库、可缩放画布、选中节点强调、右侧配置面板与顶部运行/发布动作；当前简单验收图只有三步横向流程，source 是带条件分支的纵向示例，属于测试数据拓扑差异，不是布局缺失。
- 当前实现在既有 yxdp2 shell 中更紧凑，但没有裁剪核心控制、节点、端口、连线或右侧设置内容；未发现需要继续改 UI 的 P0/P1/P2。

**本轮 interaction / console check**

- 实测切换“业务视图 / 高级画布”、候选“简单步骤 / 高级画布”、节点选择与右侧 inspector 打开。
- 修复前日志中曾出现 React Flow `error#013`（未加载样式）；共同 Skill Studio layout 接管官方 stylesheet 后的多次完整导航与重新渲染没有再出现该警告，也没有 Next.js error overlay 或新增 console error。保留的日志只有开发态 Fast Refresh / React DevTools 信息与一次热更新期 nodeTypes 警告，不影响当前稳定页面。

**本轮结论**

- P1-52 已在真实 1280 / 1440 像素、首次打开、重开、旧编辑器回归和同状态 source 对照四个层面关闭。
- 没有新增 P0/P1/P2 视觉或交互 finding；M5 设计验收通过。

final result: passed

---

# 模型配置四页 Design QA（2026-08-09）

**Source visual truth**

- `tasks/ui-mockups/model-configuration-scenarios-2026-08-09/01-usage-settings-simplified-v2.png`
- `tasks/ui-mockups/model-configuration-scenarios-2026-08-09/02-model-service-connect-simplified-v2.png`
- `tasks/ui-mockups/model-configuration-scenarios-2026-08-09/03-available-models-simplified-v2.png`
- `tasks/ui-mockups/model-configuration-scenarios-2026-08-09/04-advanced-settings-simplified-v2.png`

**Browser-rendered implementation evidence**

- `tasks/ui-qa/model-configuration-2026-08-09/01-usage-settings-implementation.jpg`
- `tasks/ui-qa/model-configuration-2026-08-09/02-model-service-implementation.jpg`
- `tasks/ui-qa/model-configuration-2026-08-09/03-available-models-implementation.jpg`
- `tasks/ui-qa/model-configuration-2026-08-09/04-advanced-settings-implementation.jpg`
- Same-input comparisons: `tasks/ui-qa/model-configuration-2026-08-09/01-usage-settings-comparison.jpg` through `04-advanced-settings-comparison.jpg` (source left, implementation right).

**Capture normalization**

- Auth/theme/state: authenticated administrator, light theme, real local registry data; model-service comparison has the new-connection sheet open.
- CSS viewport and implementation pixels: `1488 x 1058`, device density normalized to one implementation pixel per CSS pixel.
- Source visuals were aspect-fit and white-padded into `1488 x 1058` without cropping; each implementation was captured at `1488 x 1058`. Combined comparisons are `2976 x 1058`.
- The first source image has a wider source aspect ratio than the other three, so its normalization includes top/bottom white padding. The product content itself was not stretched.

**Full-view comparison evidence**

- The implementation preserves the four-screen hierarchy, order and primary actions: 用途设置, 模型服务, 可用模型, 高级设置.
- The implementation intentionally remains inside the existing yxdp2 system-settings shell, including the configuration summary and top-level settings tabs. This makes the content area denser than the illustrative mock but keeps every core control visible and uses the current product tokens and navigation.
- 用途设置 keeps the three requested business scenarios, friendly model labels, secondary raw model IDs, truthful health state and a single save action.
- 模型服务 keeps the connected-service table and right-side connection sheet; the form asks only for source, optional name, complete service address and optional key. Internal provider names, a separate port field and model capability strings are not requested.
- 可用模型 keeps the master/detail layout, friendly names, source, assigned work, generated health evidence, manual fallback and collapsed technical details.
- 高级设置 keeps administrator gating, task-by-task model routing, friendly Chinese task labels, raw route IDs as secondary audit text, impact preview and collapsed technical controls.

**Focused-region comparison evidence**

- The model table and connection form were inspected at native `1488 x 1058` in their combined images because those are the densest surfaces. Column labels, statuses, API address help text and buttons remain readable without clipping.
- A separate crop was not needed after the post-fix full-size comparisons: the forms and table text are already legible at native size, and there are no photographic or illustrative assets requiring crop/quality judgment.

**Required fidelity surfaces**

- Fonts and typography: uses the existing yxdp2 font stack and heading/body hierarchy. Long model IDs and route IDs are secondary text and truncate or wrap without displacing primary labels.
- Spacing and layout rhythm: matches the mock's tab → title/action → card/table pattern while retaining the existing configuration-summary shell. Cards, dividers, radii and row spacing use existing shared components.
- Colors and tokens: primary blue, semantic teal success, amber administrator/warning state and muted surfaces all use product tokens. Selected, focused, disabled and failed-health states are visually distinct.
- Image quality and asset fidelity: the target contains no photography or custom illustrations. All visible icons come from the existing Lucide family; no emoji, handcrafted SVG, CSS art or placeholder imagery was introduced.
- Copy and content: ordinary users see business-language purposes and guidance. API, model IDs, internal routes and capability behavior appear only as secondary copy, manual-fallback copy or collapsed administrator details.
- Accessibility and interaction: tabs and actions are semantic controls, all three usage selects have explicit accessible names, connection inputs have explicit labels, focus is placed into the first text field rather than making a source choice look selected, and the mobile check found no horizontal overflow.

**Primary interactions tested**

- Switched through all four inner tabs on the live `/admin-settings` route.
- Opened and closed the “连接模型服务” sheet; verified the minimal fields and collapsed technical details without submitting or changing the live configuration.
- Verified real registry projection: 3 usable models, 1 disabled model, friendly provider name, scenario assignments and latest model health results.
- Verified a `390 x 844` responsive viewport: `document.scrollWidth == innerWidth == 390`, main content `384 == 384`, four tabs remain in one horizontal strip, each purpose select measures 319 px and the save button measures 356 px.
- Browser console errors checked after the interactions: zero error-level entries and no Next.js error overlay.

**Findings**

- No actionable P0/P1/P2 visual, copy or interaction findings remain.
- [P3] The current settings shell retains a configuration-summary block above the four model tabs, so the model content starts lower than in the illustrative mock. This is an intentional information-architecture constraint shared with the other system settings and does not hide any action.

**Comparison history**

1. Initial live pass found a P2 in 可用模型: the four-column model table exceeded the left master panel at 1280 px and clipped the validation header. Fix: reduced minimum tracks and gaps, tightened horizontal padding and added bounded overflow. Post-fix `03-available-models-comparison.jpg` shows all four columns and statuses.
2. Initial live pass found a P2 in 模型服务: the persisted bootstrap label and total model count exposed technical wording and reported four models although only three were enabled. Fix: project the bootstrap service as “默认模型服务” and count usable models separately while preserving the disabled model in the model list. Post-fix `02-model-service-comparison.jpg` and `03-available-models-comparison.jpg` show the friendly projection.
3. Initial sheet pass found a P2 focus-state ambiguity: automatic dialog focus outlined the first service-source choice while the second choice was selected. Fix: autofocus the service-name input and preserve the selected source border. Post-fix `02-model-service-comparison.jpg` shows one selected source and a distinct text-field focus state.
4. The implementation was recaptured at the same viewport and states after all three fixes. No P0/P1/P2 issue remained.

**Implementation checklist**

- [x] Four source/implementation same-input comparisons.
- [x] Real registry, health and scenario data projection.
- [x] Connection sheet, manual fallback and collapsed technical-detail states.
- [x] Desktop and 390 px responsive overflow checks.
- [x] Browser console/error-overlay check.
- [x] Post-fix recapture.

final result: passed

---

# Offline content release V1 design QA

**Comparison artifacts**

- Source visual truth path: unavailable. The approved mockup exists only in prior conversation state and is not present as an openable workspace file or current-session image artifact.
- Implementation: `http://127.0.0.1:3000/skill-assets`, authenticated local application.
- Implementation screenshot path: not persisted; captured through the in-app Browser during this QA run.
- Viewports captured: 1440 × 900 CSS px and 1280 × 800 CSS px.
- Source pixel dimensions / density: unavailable.
- Implementation pixel dimensions / density: browser captures matched the CSS viewport dimensions; device density was not exposed.
- States captured: target initial upload state; source export empty state; source search result for `chart_qc_0603`.

**Findings**

- No actionable P0/P1/P2 implementation-only layout issue was observed at either viewport.
- QA blocker: the approved source image cannot be opened alongside the implementation, so exact visual fidelity cannot be judged under the required comparison protocol.

**Full-view implementation evidence**

- At 1440 × 900, the fixed five-step horizontal stepper, 104 px package strip, and lower evidence/conclusion areas were fully visible without horizontal overflow. The lower columns preserved the intended approximately 64/36 balance.
- At 1280 × 800, the same hierarchy remained intact with no horizontal overflow, clipping, overlapping controls, or off-screen primary action.
- The package strip stays compact and does not dominate the page. The lower right conclusion panel remains occupied rather than collapsing to blank space.

**Focused region evidence**

- Stepper: one horizontal progress owner; future steps are visibly disabled and there is no duplicated vertical deployment flow or floating bottom deployment button.
- Package/detail region: the asset-detail entry is colocated with package identity and summary data.
- Lower panels: evidence/action content remains on the left and the server-owned conclusion/unique next action remains on the right.
- Source mode: candidate groups, search field, target environment, target Git SHA, package generation, and receipt import remain within one screen at 1280 × 800.
- A source-to-implementation focused pixel comparison was not possible because the source visual artifact is unavailable.

**Required fidelity surfaces**

- Fonts and typography: existing yxdp2 font stack, weights, sizes, line heights, truncation, and hierarchy rendered consistently; no broken wrapping was observed.
- Spacing and layout rhythm: page margin, 16 px section gaps, card padding, borders, radii, step spacing, and column proportions were internally consistent at both viewports.
- Colors and visual tokens: the implementation uses the existing semantic background, border, muted, primary, success, warning, and destructive tokens; active/disabled states were visually distinct.
- Image quality and asset fidelity: the approved interface does not require raster imagery. Visible controls use the existing Lucide icon library; no emoji, CSS illustration, custom SVG substitute, or placeholder image was introduced.
- Copy and content: labels follow the approved five-step user flow and clearly distinguish test-platform export from hospital deployment, automated evidence from conclusion, and activation from host-owned restore.

**Interactions and runtime checks**

- Mode switching between `院内部署` and `测试平台导出`: passed.
- Candidate API load and search narrowing to the `chart_qc_0603` clinical Skill: passed.
- Target initial-state disabled primary action and explanatory conclusion: passed.
- Console errors/warnings after both viewport captures and mode/search interactions: none.
- The Radix checkbox was clicked without a browser action error, but the follow-up probe read the non-existent native `checked` property instead of `aria-checked`; selected-state persistence is therefore recorded as an unverified probe, not as a product defect or a pass.

**Comparison history**

- No P0/P1/P2 visual fix iteration was made during this QA pass. The implementation-only review found no such issue, while source comparison was blocked before a valid first comparison could occur.

**Implementation checklist**

- Reattach or save the approved mockup as a workspace image.
- Capture the same target state at the same viewport.
- Run one combined source/implementation comparison and update this report to `passed` only if no actionable P0/P1/P2 mismatch remains.

**Follow-up polish**

- None identified from the implementation-only captures.

final result: blocked

---

# 资料库上传弹窗 Design QA（2026-08-11）

**Source visual truth**

- `/Users/ryan/.codex/generated_images/019ff0e6-4ebe-75c1-aa5e-e07d22768c39/exec-c943327b-d1e8-4ee0-a3ee-07658e7fd30a.png`

**Implementation evidence**

- Desktop processing state: `tasks/ui-qa/library-upload-dialog-2026-08-11-final-processing.png`
- Same-input comparison: `tasks/ui-qa/library-upload-dialog-2026-08-11-final-comparison.png`
- Final narrow-screen state: `tasks/ui-qa/library-upload-dialog-2026-08-11-mobile-v2.png`

**Capture normalization**

- Desktop CSS viewport and implementation pixels: `1300 × 867`, light theme, authenticated local `/library`.
- Source pixels: `1536 × 1024`; aspect-preserving normalization to `1300 × 867` is stored at `tasks/ui-qa/library-upload-dialog-2026-08-11-source-normalized.png`.
- Combined comparison pixels: `2600 × 867`; source is left and browser-rendered implementation is right.
- Source state is one uploaded PDF in `OCR / 解析中`; implementation captures a real uploaded PDF in the same non-terminal processing bucket at `等待后台处理`. The live presenter subsequently advanced without reload and reached a terminal failure for that deliberately synthetic repeated-page fixture. The state-label difference is real runtime data, not a layout substitution.

**Full-view comparison evidence**

- The implementation preserves the selected hierarchy: upload title and background-processing summary, compact target/type context, one lightweight add-more surface, one three-column processing queue, and a separated two-action footer.
- It removes the old duplicated success badge, long explanatory paragraph, repeated file heading, determinate parsing percentage, row-level cancel action, and misleading `完成` button.
- The final desktop modal uses the same large, calm footprint as the selected visual while retaining the real `/library` shell beneath the standard blurred dialog overlay.

**Focused region comparison evidence**

- The queue row and footer are legible at native `1300 × 867` inside the combined image; a separate crop was not needed because the source and implementation are component-only and every label remains readable at the normalized size.
- A separate `390 × 844` browser capture verifies the compact context controls and both file actions. The final document has `scrollWidth == innerWidth == 390`; the dialog measures `362 px` wide and remains fully inside the viewport.

**Required fidelity surfaces**

- Fonts and typography: the implementation uses the existing yxdp2 Chinese/system font stack with the selected title/body/status hierarchy. No clipping, collision, or unreadable helper copy remains.
- Spacing and layout rhythm: header, context, drop surface, queue and footer are separated by spacing and hairlines instead of nested cards. The final `1040 px` desktop width and `600 px` processing-state minimum height close the initial scale/density mismatch.
- Colors and visual tokens: porcelain white surfaces, ink foreground, cobalt active state, teal success state, muted blue-gray text and faint satin borders all use existing product tokens.
- Image quality and asset fidelity: the target has no photographic or illustrative assets. The implementation uses the product's existing Lucide icon family; no handcrafted SVG, CSS drawing, emoji, gradient, or placeholder asset was introduced.
- Copy and content: `关闭窗口` accurately describes the action while background work continues; status labels come from the canonical ingest ledger and never expose a fabricated percentage.
- Accessibility and interaction: file/type controls are semantic buttons, the drop surface uses two sibling actions rather than nested interactive elements, the dialog has a real description, and focus/disabled states remain visible.

**Primary interactions and runtime checks**

- Switched the document type to `医疗文献`, opened the native file chooser and uploaded real de-identified fixture PDFs.
- Verified the queue states `正在上传`, `等待后台处理`, a later canonical stage, and terminal handling without reloading the dialog.
- Verified `继续上传`, `关闭窗口`, and close-while-uploading through browser and DOM tests; closing never cancels the request or worker.
- Verified the final `390 × 844` narrow-screen layout with no horizontal overflow and fully visible `选择文件` / `选择文件夹` actions.
- Browser console errors after upload, polling, close and responsive checks: zero.
- Both temporary live-upload records were soft-deleted through the product API after validation; the generated multi-page fixture was moved to Trash.

**Findings**

- No actionable P0/P1/P2 visual, copy, accessibility, responsive, or interaction findings remain.
- [P3] The implementation uses the existing outline `FileText` icon instead of the illustrative mock's solid red PDF glyph. This intentionally preserves the product icon family and does not affect file recognition.

**Comparison history**

1. First desktop comparison found a P2: the `760 px` modal and smaller typography made the implementation materially denser than the selected visual. Fix: expanded the processing modal to `1040 px`, added a `600 px` processing-state minimum height, and increased title, body, row and footer rhythm. The post-fix combined comparison shows equivalent information hierarchy and comparable modal scale.
2. First `390 × 844` pass found a P2: the horizontal folder action truncated the visible `选择文件` call to action. Fix: stacked the two actions on narrow screens and then separated them into semantic sibling buttons. The final narrow-screen capture shows both complete labels with zero horizontal overflow.
3. Post-fix component tests, browser interactions, console check and production build found no remaining P0/P1/P2 issue.

**Implementation checklist**

- [x] Same-size source/implementation comparison.
- [x] Real upload and canonical-stage polling.
- [x] Close and continue-upload interactions.
- [x] Narrow-screen overflow and action-label check.
- [x] Console error check and post-fix recapture.

final result: passed
