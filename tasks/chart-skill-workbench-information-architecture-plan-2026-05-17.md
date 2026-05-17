# Chart Skill Workbench Information Architecture Plan

Date: 2026-05-17

Target page:

- `/skill-studio/chart/[skillId]`
- Primary implementation file: `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`

Reference URL from the current discussion:

- `/skill-studio/chart/72b73574-b96a-481c-9dc5-2ab2f67df768?from=studio&returnTo=%2Fskill-studio`

## 1. Overall Judgment

The current page is functional but not well-structured for real use.

It currently lays several different task types vertically in one scrolling column:

- `资源视图`
- `临床覆盖`
- `技能概要`
- `审查单元`
- `全局设置`
- `版本快照`

That layout makes the first screen feel like a miscellaneous admin dump. It hides the primary job of this page: understanding and maintaining the clinical review logic of a Chart-QC skill.

The better structure is not just "make three tabs." The page should be organized by user task:

- Configure or inspect checkpoints.
- Prepare rules, KB, package assets, and evidence coverage for doctor review.
- Manage publication and external API exposure.
- Edit low-frequency skill metadata and global settings.

This plan proposes a frontend-only information architecture refactor. It does not change runtime behavior, published skill versions, package contents, database schema, or Chart-QC execution semantics.

## 2. Current Code Facts

The current workbench has these relevant blocks in `ChartSkillWorkbenchV2.tsx`:

- Top toolbar:
  - Back button.
  - Skill title/version/status.
  - `规则依据/清单` via `ChartRulePreviewButton`.
  - `导入标准` via `ImportCheckpointsButton`.
  - `开放 API` dialog with `ExternalApiPanel`.
  - Save/publish actions.
- Publish readiness strip:
  - `PublishReadinessChecklistPanel` is imported and rendered when `publishReadiness` is present. This is existing content and belongs in the future `发布与开放` tab.
- Main left column:
  - `PackageBackedTableBatchPanel` for package-backed table-batch skills. This is a local function in `ChartSkillWorkbenchV2.tsx`, not a separate imported component.
  - `SkillResourcesOverviewPanel` titled `资源视图`.
  - `ClinicalOverlayGovernancePanel`.
  - `技能概要` card.
  - `审查单元` area with `ReasoningUnitList` and `UnitDryRunPanel`.
  - `全局设置` card.
  - `版本快照` card.
- Right sidebar:
  - `DraftPipelineSidebar`.
- Local helper functions:
  - `PackageBackedTableBatchPanel` is defined inside this file.
  - `ImportCheckpointsButton` is also defined inside this file.

Important constraints:

- `ExternalApiPanel` is already exposed as a dialog from the top toolbar and should remain an operational shortcut.
- `ChartRulePreviewButton` is an important shortcut and must not disappear.
- Package-backed skills, including table-batch and Chart-QC 0516-like packages, are partially read-only and need visible package/source-of-truth framing.
- `DraftPipelineSidebar` should remain a lightweight status/readiness sidebar, not a full content area.
- `reasoningSchema` is top-level component state, but child component UI state can still reset if tab content is unmounted.
- RBAC note: the page lives under the `(admin)/skill-studio` route group, but the current client route guard does not list `/skill-studio` in `ADMIN_ROUTES`; access is primarily gated by the Skill Studio feature layout plus the app auth shell. Therefore this plan should not assume doctors directly access the page. The safer target audience is admin/skill maintainer using the page to prepare or present doctor-review material.

## 3. Goals

1. Make `审查单元` the default working surface for ordinary Chart-QC editing.
2. Make doctor-review preparation of checkpoints, rules, KB, and package assets explicit for admins/skill maintainers, rather than hidden inside a generic resource view.
3. Keep package-backed source-of-truth status visible and understandable.
4. Keep publication and external API operations discoverable but not mixed with clinical editing content.
5. Preserve current toolbar actions: `规则依据/清单`, `导入标准`, `开放 API`, save, publish.
6. Avoid changing backend/runtime behavior.

## 4. Non-Goals

- Do not change Chart-QC runtime execution.
- Do not change reasoning schema, package files, method hashes, or published DB versions.
- Do not add a new backend API in this PR.
- Do not rebuild the doctor review package export flow.
- Do not change External API creation semantics.
- Do not modify `max_parallel`.
- Do not rewrite `ReasoningUnitList`, `SkillResourcesOverviewPanel`, or `DraftPipelineSidebar` internals unless strictly necessary for layout.

## 5. Target Information Architecture

### 5.1 Top Fixed Workbench Header

The top toolbar remains the persistent control strip.

It should contain:

- Back.
- Skill name, code, version label, published/draft badge.
- Dirty state.
- `规则依据/清单`.
- `导入标准`.
- `开放 API`.
- Save draft.
- Publish.

The header should continue to be visible above all tabs. Users must not lose save/publish state when switching tabs.

### 5.2 Main Tabs

Introduce first-level tabs inside the main left content area:

1. `检查点`
2. `规则依据`
3. `发布与开放`
4. `技能设置`

Default tab: `检查点`.

Mounting rule:

- Use Radix `TabsContent forceMount` or an equivalent `hidden`/CSS approach so tab contents remain mounted while hidden.
- If using Radix `TabsContent forceMount`, it must be paired with explicit visual hiding for inactive panels, such as `[data-state="inactive"][role="tabpanel"] { display: none; }` or a `hidden={activeTab !== "..."}`
  style guard. `forceMount` alone preserves DOM but can render every tab body at once.
- Do not implement tab switching as `{activeTab === "x" && <TabBody />}` for heavy editor panels.
- This is required to preserve scroll position, expansion state, and local input state inside `ReasoningUnitList`, resource panels, and settings cards.

#### Tab A: 检查点

Purpose:

- Primary authoring and inspection surface.
- Shows what the skill checks and how checkpoints are organized.

Contains:

- Existing package/table-batch status banner if the skill is package-backed.
- Existing catalog-driven skill alert when `catalogId` exists.
- `ReasoningUnitList`.
- `UnitDryRunPanel`.

Acceptance:

- A user entering the page can immediately see the review/checkpoint structure.
- No resource/governance cards appear above the checkpoint list.
- Existing `UnitNavigator` behavior remains intact.
- Package-backed skills still clearly explain why old checkpoint editing may be read-only or not the runtime source of truth.

#### Tab B: 规则依据

Purpose:

- Admin/skill-maintainer-facing audit/review surface for "why this skill checks these things."
- This tab prepares material for doctor review; it does not assume the doctor role can directly access the Skill Studio route.
- This tab should answer: what are the checkpoints, what rule text backs them, what KB documents are used, and what package files exist?

Contains:

- `SkillResourcesOverviewPanel`, title adjusted from generic `资源视图` to a doctor/operator-facing label such as `规则、知识库与资源`.
- `ClinicalOverlayGovernancePanel`, but presented as a compact governance note rather than a dominant first-screen card.
- Package status/source-of-truth summary:
  - package id/version if present.
  - read-only status if package-backed.
  - count summaries where already available or cheap: reasoning units, checkpoints, KB bindings, package files.
- V0 doctor-review note as defined in Section 7; do not create a fake entry/download section.

Acceptance:

- An admin or skill maintainer can find KB/rule/package evidence without scrolling through editing controls.
- The tab does not imply full guideline coverage unless that has been independently verified.
- It must not expose local filesystem paths or PHI-bearing local filenames.

#### Tab C: 发布与开放

Purpose:

- Publication/API operational status, not clinical editing.

Contains:

- Existing `PublishReadinessChecklistPanel` when `publishReadiness` is present.
- `开放 API` entry point:
  - Keep top toolbar `开放 API` button.
  - In this tab, show a status summary and a button opening the same dialog.
- External API should not be buried only in a floating dialog.

Acceptance:

- A user can discover API exposure from the main content tab and from the toolbar.
- No duplicate API state machine is implemented in this page; continue using `ExternalApiPanel`.
- Existing `ExternalApiPanel` remains the source of truth for create/test/recent external runs.
- Existing publish readiness information remains visible after the refactor.
- Cross-tab readiness decision:
  - The full `PublishReadinessChecklistPanel` lives in `发布与开放`.
  - `DraftPipelineSidebar` currently shows validation/configuration readiness-adjacent signals, but it does not own `publishReadiness` or blocker counts.
  - Therefore PR 1 should add a small cross-tab indicator on the `发布与开放` tab trigger and/or publish button when `publishReadiness` exists or contains blockers.
  - Do not duplicate the full checklist in every tab.
  - If a publish action produces `publishReadiness` blockers while the user is on another tab, switch the active tab to `发布与开放` so the failure reason is visible immediately.

#### Tab D: 技能设置

Purpose:

- Low-frequency metadata and configuration.

Contains:

- Existing `技能概要` card:
  - clinical intent.
  - logic notes.
  - `InputAssetsPanel`.
  - `DraftGeneratorCard` where applicable.
- Existing `全局设置` card:
  - `CaseReadingPanel`.
  - `FactBuildingPanel`.
  - clinical-event config where applicable.
- Existing `版本快照`.

Acceptance:

- Metadata/settings remain available but no longer dominate the first screen.
- Save/publish dirty behavior stays unchanged.

### 5.3 Right Sidebar

Keep `DraftPipelineSidebar`.

It should remain a summary/action sidebar:

- validation state.
- enabled extension count.
- KB binding count.
- required case views.
- validation/configuration readiness signals.

Current fact:

- `DraftPipelineSidebar` does not currently receive `publishReadiness` or blocker counts.
- Do not rely on it as the only cross-tab publish-readiness indicator unless PR 1 explicitly adds those props and UI.

Do not move large read-only resource tables or doctor review content into the right sidebar.

## 6. Package-Backed Skill Rules

Package-backed skills need special handling.

For package-backed skills:

- Show a compact package/source-of-truth banner at the top of the `检查点` tab.
- Show full package/resource details in `规则依据`.
- Preserve read-only messaging.
- Do not imply old Chart Studio save changes package runtime files.

Specific package-backed cases:

- PPI table-batch:
  - `PackageBackedTableBatchPanel` should remain visible and high-priority.
  - It is a local function in `ChartSkillWorkbenchV2.tsx`, so moving it is a JSX placement change, not an import/module boundary change.
  - Put it at the top of `检查点` for V0 so the table-batch dry-run/readiness path stays visible before any old editor surfaces.
- Chart-QC 0516-like package:
  - formal rules and package files should be discoverable in `规则依据`.
  - checkpoint editing limitations must be clear if applicable.

Decision for PR V0:

- Move `PackageBackedTableBatchPanel` into the tab structure, at the top of `检查点`.
- Do not leave it above every tab. The old "above tabs" escape hatch is not needed because the panel is local JSX and its callbacks are already owned by this component.
- Regression risk is about preserving the table-batch dry-run/publish flow behavior, not about component import structure.

## 7. Doctor Review Surface

The doctor review requirement is not satisfied by a generic resource list alone.

V0 should avoid pretending a doctor-review download flow exists in the UI.

In `规则依据`, show only a concise note:

- "当前页展示运行时可见资源；医生审核包通过离线脚本导出，尚未接入页面下载。"
- If naming the script is useful for maintainers, mention `scripts/export_chart_qc_0516_doctor_review_pack.py`.
- Do not create a large `医生审核材料` section in V0 unless a durable API/download source is wired.

Show what is currently available without over-promising:

- checkpoint/resource view from runtime.
- KB binding/resource rows.
- package files.

Future V1:

- Add a dedicated downloadable doctor review pack endpoint or package file viewer integration:
  - checkpoint list.
  - rule clause/source.
  - KB doc/source.
  - implementation path.
  - doctor signoff fields.

## 8. URL / Navigation Behavior

Recommended V0:

- Keep default tab local state only.
- Do not overload existing `from` / `returnTo` query params.

Optional V0+:

- Add `workbench_tab=checkpoints|evidence|release|settings`.
- `release` is the V0 URL key for the combined `发布与开放` tab. If publish and exposure split into separate tabs later, rename the key in a dedicated migration.
- Preserve `from` and `returnTo` when updating the URL.

If URL sync is added:

- Tab changes should use `router.replace`, not `router.push`, so switching tabs does not add noisy history entries.
- Unknown tab values must fall back to `checkpoints` and may use `console.warn`; do not show a toast for malformed URLs.
- Existing `from` and `returnTo` query params must be preserved exactly.
- The implementation must not break existing links such as:
  - `/skill-studio/chart/<skillId>?from=studio&returnTo=%2Fskill-studio`

## 9. Implementation Plan

### PR 1: Layout + Wording Refactor

Scope:

- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`
- existing frontend tests only if they inspect this file.

Tasks:

1. Import/use existing UI tabs.
2. Introduce tab shell in the main content area.
   - Use `TabsContent forceMount` or equivalent hidden rendering to avoid unmounting heavy editor panels on tab change.
   - Pair `forceMount` with explicit inactive-panel hiding via CSS or `hidden`, so inactive tab bodies stay mounted but are not visible.
3. Move existing blocks into:
   - `检查点`
   - `规则依据`
   - `发布与开放`
   - `技能设置`
   - Move existing `PublishReadinessChecklistPanel` into `发布与开放`.
4. Add the concise doctor-review offline-export note in `规则依据`; do not create a fake download/entry section.
5. Clarify package-backed source-of-truth language while moving panels.
6. Make `ClinicalOverlayGovernancePanel` visually subordinate to rule/resource evidence.
7. Keep toolbar actions unchanged.
8. Keep `DraftPipelineSidebar` unchanged.
9. Preserve all existing state variables, callbacks, local editor state, and scroll/expanded-state behavior across tab switches.
10. Add a lightweight readiness indicator to the `发布与开放` tab trigger and/or publish button when `publishReadiness` exists or contains blockers.
11. If a publish readiness blocker is created by the publish button, make the `发布与开放` tab active so the checklist is visible.

Acceptance:

- Page compiles.
- Save/publish behavior unchanged.
- `规则依据/清单`, `导入标准`, `开放 API` still visible in top toolbar.
- Default first view is checkpoint-oriented.
- Switching tabs does not reset expanded editor state or child input state.
- `PublishReadinessChecklistPanel` is still reachable when `publishReadiness` exists.
- Publish readiness blockers are not silently hidden on another tab after a publish-button attempt.
- Existing publish-readiness blockers on page load have a subtle indicator on `发布与开放` or the publish button.
- Doctor-review language stays limited to runtime-visible resources and offline export guidance.
- No backend code changes.

Validation:

```bash
cd frontend
npx tsx src/lib/external-facade.test.ts
npm run build
```

Add or update one lightweight test if current tests assert the old vertical layout.

### PR 2: Optional URL Tab State

Scope:

- `ChartSkillWorkbenchV2.tsx`.

Tasks:

1. Read `workbench_tab` from the URL on mount.
   - Missing value falls back to `checkpoints`.
   - Invalid value falls back to `checkpoints` plus non-intrusive `console.warn`.
2. Write `workbench_tab` via `router.replace` on tab change.
3. Preserve `from` and `returnTo`.

Acceptance:

- Direct links can open `规则依据` or `发布与开放`.
- Existing links continue to work.

Validation:

```bash
cd frontend
npm run build
```

## 10. Risks And Mitigations

### Risk 1: Package-backed table-batch publish flow regresses

Mitigation:

- `PackageBackedTableBatchPanel` is a local function, so moving it is a JSX placement change.
- Put it at the top of `检查点` and keep all callbacks unchanged.
- Validate that the table-batch dry-run/publish-readiness flow still renders and triggers the same reload callback.

### Risk 2: Users cannot find External API after refactor

Mitigation:

- Keep toolbar `开放 API`.
- Add summary/entry in `发布与开放`.
- Keep `/external-apis` global console link available through sidebar `平台配置`.

### Risk 3: Doctor review surface over-promises coverage

Mitigation:

- Use honest language: runtime-visible resources vs full guideline coverage.
- Link generated review packs only if a durable source/API exists.

### Risk 4: Dirty/save behavior becomes confusing across tabs

Mitigation:

- Keep dirty state in header.
- Do not put save/publish only inside one tab.
- Detailed publish readiness lives in `发布与开放`.
- `DraftPipelineSidebar` is not treated as the publish-readiness source unless PR 1 explicitly adds blocker props/UI.
- Use a lightweight tab-label or publish-button indicator for existing readiness blockers.
- When a publish-button attempt creates readiness blockers, switch to `发布与开放` so the full checklist is visible immediately.

### Risk 5: Tab count becomes too high

Mitigation:

- V0 uses four tabs, not five. `试跑验证` is intentionally deferred until there is real validation data to show.
- Do not add placeholder-only tabs.

### Risk 6: Existing users lose muscle memory

Mitigation:

- Keep the top toolbar and right sidebar stable.
- Put former bottom-of-page metadata/settings in `技能设置`, with clear tab labels.
- Add a short PR/release note screenshot or before/after note so existing users know where `全局设置` and `版本快照` moved.

## 11. Manual QA Checklist

Run with at least one normal Chart-QC skill and one package-backed skill.

1. Open `/skill-studio/chart/<skillId>?from=studio&returnTo=%2Fskill-studio`.
2. Confirm default tab is `检查点`.
3. Confirm `规则依据/清单`, `导入标准`, `开放 API`, save, publish remain visible.
4. Confirm switching to another tab and back preserves the actual mounted-state promises: `ReasoningUnitList` expanded-unit state, `UnitDryRunPanel` in-progress input, settings-card draft inputs such as `CaseReadingPanel` / `FactBuildingPanel`, and scroll position where practical.
5. Confirm `规则依据` contains resource view and clinical coverage/governance messaging.
6. Confirm `技能设置` contains skill overview, global settings, and version history.
7. Confirm package-backed skill enters `检查点` with the package/table-batch panel visible at the top, and that its dry-run/publish-readiness path still works.
8. Confirm right sidebar still renders and does not scroll away from main tab content unexpectedly.
9. Confirm `PublishReadinessChecklistPanel` is reachable in `发布与开放` when publish readiness exists.
10. From a non-`发布与开放` tab, trigger a publish readiness blocker via the publish button and confirm the UI switches to `发布与开放` or otherwise exposes the blocker immediately.
11. Confirm a non-admin user attempting `/skill-studio/chart/<id>` follows the current policy unchanged: either access is allowed by existing Skill Studio policy or rejected by existing auth/feature gating; this PR must not change that behavior.
12. Confirm `npm run build` passes.

## 12. Out Of Scope Backlog

- Dedicated doctor review pack API.
- Download button for doctor review spreadsheets.
- Full guideline coverage matrix embedded in UI.
- Runtime validation history API.
- `试跑验证` tab, until real validation data/API exists.
- External API run history embedded directly in Chart workbench beyond the existing `ExternalApiPanel`.
- Any package publication or materialization changes.

## 13. One-Line Conclusion

Refactor the Chart Skill workbench from a vertical dump of resource/governance/metadata/editor cards into a task-oriented tabbed workspace: `检查点`, `规则依据`, `发布与开放`, and `技能设置`, while preserving the top toolbar, `PublishReadinessChecklistPanel`, right readiness sidebar, package-backed safety messaging, mounted editor state, and all existing runtime behavior.
