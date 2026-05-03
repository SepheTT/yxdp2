# Content Overlay Fixed Height and Inner Scroll Plan

> Status: Draft for Claude review
> Created: 2026-05-03
> Scope: Frontend only. No backend, API, schema, or data behavior change.

## Background

On `/skill-studio/chart?from=studio-start&returnTo=%2Fskill-studio`, the `规则依据/清单` dialog no longer needs to behave like a compact confirmation modal. It is a content inspection surface: users compare rule source, rule counts, global review logic, and checklist items.

The width problem was caused by the base `DialogContent` `sm:max-w-lg` constraint. A separate issue remains: dialog height is still content-driven. Switching between `规则依据` and `规则清单` changes the dialog height depending on whether the active tab has empty, sparse, or long content.

This plan covers the height stability problem and checks the same content-overlay pattern across nearby feature pages.

## UX Requirement

Content-heavy overlays must keep a stable outer frame while internal content scrolls.

For the `规则依据/清单` dialog:

- The outer dialog height must remain consistent when switching tabs.
- Header and tab bar must stay fixed.
- Each tab panel must use its own internal scrolling region.
- Empty states must occupy the same body region instead of shrinking the whole dialog.
- Long rule lists must not grow the dialog past the viewport.

The phrase "tab 内翻页" is interpreted as "tab content is paged or independently scrollable inside a fixed overlay frame." The initial implementation should use inner scroll. True pagination can be added later if checklist datasets are large enough to need page controls.

## Confirmed Primary Issue

### Component

`frontend/src/components/chart-skill/ChartRulePreviewButton.tsx`

### Used By

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`

### Current Structural Problem

The component uses a flex dialog shell and a scrollable body area, but the outer dialog is still only bounded by `max-h`.

The problematic shape is:

```tsx
<DialogContent className="... max-h-[86vh] ...">
  <DialogHeader ... />
  <Tabs className="flex min-h-0 flex-1 flex-col">
    <tab bar />
    <div className="min-h-0 flex-1 overflow-y-auto">
      <TabsContent value="basis">...</TabsContent>
      <TabsContent value="checklists">...</TabsContent>
    </div>
  </Tabs>
</DialogContent>
```

Because the outer dialog has no fixed `height`, `flex-1` does not create a stable body height. The currently active `TabsContent` still determines the outer dialog's actual height.

## Proposed Standard

For content-heavy dialogs:

```tsx
<DialogContent className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(760px,86vh)] sm:w-[92vw] sm:!max-w-[1100px]">
  <DialogHeader className="shrink-0 ...">...</DialogHeader>
  <div className="min-h-0 flex-1 overflow-hidden">
    ...
  </div>
</DialogContent>
```

For tabbed content-heavy dialogs:

```tsx
<Tabs className="flex min-h-0 flex-1 flex-col">
  <div className="shrink-0">...</div>
  <TabsContent className="min-h-0 flex-1 overflow-y-auto">...</TabsContent>
  <TabsContent className="min-h-0 flex-1 overflow-y-auto">...</TabsContent>
</Tabs>
```

Important details:

- Use fixed `h-[min(...)]`, not only `max-h`.
- Use mobile `dvh`, for example `h-[calc(100dvh-2rem)]`, so mobile browser chrome and viewport changes do not crop the dialog.
- Use `overflow-hidden` on the outer shell.
- Use `min-h-0` on every flex parent that contains a scrollable child.
- Use `gap-0` on custom content shells because the base `DialogContent` has `grid gap-4`.
- Put `overflow-y-auto` on the panel body, not on the whole dialog.
- Empty states should use `flex h-full items-center justify-center` or equivalent.

## Inventory

### P0: Must Fix

#### 1. Chart Rule Preview Dialog

Files:

- `frontend/src/components/chart-skill/ChartRulePreviewButton.tsx`
- Reused by `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- Reused by `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`

Problems:

- `规则依据` and `规则清单` change the dialog height when content differs.
- Empty checklist state shrinks the dialog.
- Long checklist content can push toward the viewport limit instead of clearly scrolling inside the tab.

Target:

- Fixed outer height on desktop and mobile.
- Fixed header and fixed tab bar.
- Independent tab body scroll.
- Empty, sparse, and long content all keep the same dialog frame.

### P1: Similar Content-State Height Risks

These are not tabbed dialogs, but they share the same "outer dialog height changes by content state" risk.

#### 2. Storage Integrity Manager

File:

- `frontend/src/components/library/StorageIntegrityManagerDialog.tsx`

Current shape:

- `DialogContent` uses `max-h-[min(84vh,760px)]`.
- Body uses `ScrollArea` with max height.
- Loading, empty, and populated states can produce different outer heights.

Target:

- Convert to fixed-height manager shell.
- Keep title and action toolbar fixed.
- Make scan results body scroll.
- Empty/loading states occupy the same body height.

#### 3. Duplicate File Manager

File:

- `frontend/src/components/library/DuplicateFileManagerDialog.tsx`

Current shape:

- `DialogContent` uses `max-h-[min(88vh,780px)]`.
- Loading, empty, and populated states have different natural heights.

Target:

- Convert to fixed-height manager shell.
- Keep header and action toolbar fixed.
- Make duplicate-group list scroll internally.
- Empty state is centered in the fixed body region.

#### 4. KB Evidence Chunk Preview

File:

- `frontend/src/components/review-detail/KbEvidenceChunkPreviewDialog.tsx`

Current shape:

- `DialogContent` has wide `max-w` and `p-0`, which is good.
- Inner container uses `max-h-[85vh]`, not fixed height.
- Loading, error, and ready states can change the outer dialog height.

Target:

- Fixed-height evidence viewer shell.
- Header and metadata/actions remain fixed.
- Evidence content area scrolls internally.
- Replace the fixed `chunk` `ScrollArea h-[360px]` with a `flex-1 min-h-0` region that fills the remaining evidence body.
- Avoid nested scroll traps by keeping at most one primary scroll region in the ready-state body.

#### 5. Document Source Preview

File:

- `frontend/src/components/review-detail/DocumentSourcePreviewDialog.tsx`

Current shape:

- `DialogContent` has wide `max-w` and `p-0`, which is good.
- Inner container uses `max-h-[88vh]`, not fixed height.
- Ready PDF content uses viewport-derived height, but loading, unsupported, render-error, and not-found states can still produce different outer heights.

Target:

- Fixed-height source viewer shell.
- Header and PDF controls remain fixed.
- Loading, unsupported, error, and ready states all occupy the same body region.
- The PDF scroller remains inside the fixed body region.

#### 6. Library File Preview

File:

- `frontend/src/components/library/LibraryFilePreviewDialog.tsx`

Current shape:

- Width explicitly overrides the base dialog, which is good.
- Inner container uses `max-h-[88vh]`, not fixed height.
- PDF, image, text, unsupported, and error modes have different body height behavior.

Target:

- Fixed-height file preview shell.
- Header and preview toolbar remain fixed.
- PDF/image/text/unsupported/error modes all render inside the same fixed body region.
- Image and text content should scroll or contain inside their mode body instead of changing the outer frame.

### P2: Audit and Leave As-Is Unless Visual Testing Fails

These already have stronger content-overlay patterns or are less likely to suffer from the exact tab-height issue.

#### 7. Enhanced File Picker and Referenced File Picker

Files:

- `frontend/src/components/skill-editor/EnhancedFilePicker.tsx`
- `frontend/src/components/chat/ReferencedFilePicker.tsx`

Notes:

- These are already good examples.
- Both use fixed-height picker shells with fixed header/footer and internal scrolling.

Action:

- Use as reference implementation.

### Out of Scope

Do not globally change base `DialogContent`.

Do not force fixed large heights on small transaction dialogs, such as:

- create/edit users
- create/edit departments
- alert confirmation dialogs
- small import/confirm forms
- scheduled-task form unless separately redesigned as a full editor

These should remain compact unless a specific UX issue is observed.

## Implementation Plan

### Phase 0: Confirm Inventory and Baseline

Tasks:

- Run a final source sweep before implementation:

```bash
rg -n "DialogContent" frontend/src --glob "*.tsx" --glob "!frontend/src/components/ui/dialog.tsx"
```

- Confirm every remaining dialog is either included in this plan or intentionally left compact as a small transaction dialog.
- If the sweep finds another content-heavy dialog, add it to this plan first. Do not silently expand implementation scope inside the code-change PR.
- Capture manual baseline screenshots only; do not add Playwright `toHaveScreenshot()` PNG baselines to CI.
- Baseline the P0/P1 overlays at desktop and mobile sizes before implementation.

### Phase 1: Fix ChartRulePreviewButton

Tasks:

- Replace `max-h-[86vh]` with a fixed responsive height: mobile `h-[calc(100dvh-2rem)]`, desktop `sm:h-[min(760px,86vh)]`.
- Keep explicit width override for the base `sm:max-w-lg` constraint.
- Keep `gap-0`; the base `DialogContent` has `grid gap-4`, and this custom shell should own all internal spacing.
- Add `data-testid="chart-rule-preview-dialog"` to the dialog content for stable e2e selection.
- Make loading and no-preview states occupy the same fixed body height.
- Remove the loading-state `h-[420px]` magic number; the fixed dialog body should determine loading height.
- Move scrolling from the wrapper around all tab content to each tab panel, or ensure the active panel fills the fixed body.
- Give `Tabs` a full-height flex shell.
- Give `规则依据` tab a scrollable body.
- Give `规则清单` tab a scrollable body.
- Center the empty checklist state inside the tab body.
- Preserve keyboard accessibility and Radix tab semantics.

Suggested target structure:

```tsx
<DialogContent
  data-testid="chart-rule-preview-dialog"
  className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(760px,86vh)] sm:w-[92vw] sm:!max-w-[1100px]"
>
  <DialogHeader className="shrink-0 ...">...</DialogHeader>

  {loading ? (
    <div className="flex min-h-0 flex-1 items-center justify-center">...</div>
  ) : !preview ? (
    <div className="flex min-h-0 flex-1 items-center justify-center px-6 py-4">...</div>
  ) : (
    <Tabs className="flex min-h-0 flex-1 flex-col">
      <div className="shrink-0 ...">
        <TabsList>...</TabsList>
      </div>
      <TabsContent value="basis" className="min-h-0 flex-1 overflow-y-auto px-6 py-4">...</TabsContent>
      <TabsContent value="checklists" className="min-h-0 flex-1 overflow-y-auto px-6 py-4">...</TabsContent>
    </Tabs>
  )}
</DialogContent>
```

Implementation note:

- Radix Tabs defaults to mount-on-active behavior unless `forceMount` is used. The active panel should derive its height from the fixed body wrapper; `forceMount` is not needed for this dialog.

### Phase 2: Normalize Manager Dialogs

Targets:

- `StorageIntegrityManagerDialog`
- `DuplicateFileManagerDialog`

Target sizes:

- `StorageIntegrityManagerDialog`: mobile `h-[calc(100dvh-2rem)]`; desktop `sm:h-[min(760px,84vh)]`.
- `DuplicateFileManagerDialog`: mobile `h-[calc(100dvh-2rem)]`; desktop `sm:h-[min(780px,88vh)]`.

Tasks:

- Replace `max-h` outer shell with fixed `h-[min(...)]`.
- Keep header and toolbar as `shrink-0`.
- Use `min-h-0 flex-1 overflow-hidden` for body container.
- Prefer native `overflow-y-auto` for newly introduced scroll regions. Existing `ScrollArea` can remain when preserving local behavior reduces churn.
- Make loading and empty states fill the body area.

### Phase 3: Normalize Evidence and File Viewers

Targets:

- `KbEvidenceChunkPreviewDialog`
- `DocumentSourcePreviewDialog`
- `LibraryFilePreviewDialog`

Target sizes:

- `KbEvidenceChunkPreviewDialog`: mobile `h-[calc(100dvh-2rem)]`; desktop `sm:h-[min(720px,85vh)]`.
- `DocumentSourcePreviewDialog`: mobile `h-[calc(100dvh-2rem)]`; desktop `sm:h-[min(820px,88vh)]`.
- `LibraryFilePreviewDialog`: mobile `h-[calc(100dvh-2rem)]`; desktop `sm:h-[min(820px,88vh)]`.

Structural decision:

- Follow the Proposed Standard: lift fixed height onto the outer `DialogContent`.
- Remove redundant outer-plus-inner flex-height wrappers where possible. Do not leave height ownership split between `DialogContent` and an inner `div`.

Tasks:

- Convert all three to fixed-height shells, not audit-only, because loading/error/ready or mode changes can otherwise resize the outer dialog.
- Preserve nested `DocumentSourcePreviewDialog` behavior when opened from `KbEvidenceChunkPreviewDialog`.
- Keep headers, metadata bars, PDF controls, and preview toolbars fixed.
- Make loading, error, unsupported, image, text, PDF, and ready states occupy a stable `min-h-0 flex-1` body region.
- For `KbEvidenceChunkPreviewDialog`, replace `ScrollArea h-[360px]` with a `flex-1 min-h-0` chunk region after quote/metadata content.
- Avoid nested scroll traps; when a specialized inner scroll region is necessary, make it the only scrollable region inside that viewer body.

### Phase 4: Visual Regression Check

Use Playwright or browser-use screenshots for manual review at:

- Desktop: `1440x900`
- Laptop: `1280x800`
- Mobile: `390x844`

Check:

- `/skill-studio/chart?from=studio-start&returnTo=%2Fskill-studio`
- `/skill-studio/chart/[skillId]`
- Library storage integrity dialog
- Duplicate file manager dialog
- Evidence chunk preview dialog if reachable with seeded data
- Document source preview dialog if reachable with seeded data
- Library file preview dialog across PDF/image/text/unsupported modes when fixtures exist
- From `KbEvidenceChunkPreviewDialog`, open `DocumentSourcePreviewDialog` and confirm stacked portal behavior: source preview appears above evidence preview, `Esc` closes only the top dialog first, and the lower dialog frame does not resize.

For `ChartRulePreviewButton`, capture states:

- loading
- no preview
- `规则依据` with sparse content
- `规则依据` with longer source/global rules
- `规则清单` empty
- `规则清单` populated and long enough to scroll

## Acceptance Criteria

### Chart Rule Preview

- Switching between `规则依据` and `规则清单` does not change outer dialog height.
- Empty checklist state keeps the same outer dialog height as populated content.
- Long checklist content scrolls inside the tab body.
- Header and tab bar remain visible while tab content scrolls.
- Dialog remains within viewport on desktop and mobile.
- On mobile, the dialog is not cropped by browser chrome and the close button remains reachable.
- Width remains fixed at the intended wide content-viewer size.
- No overlapping close button, title, tabs, or scrollbars.

### Manager Dialogs

- Loading, empty, and populated states keep a stable outer frame.
- Action toolbar remains visible while content scrolls.
- Body scroll does not scroll the page behind the dialog.

### Evidence and File Viewers

- Loading, error, unsupported, and ready states keep a stable outer frame.
- PDF/image/text mode changes in `LibraryFilePreviewDialog` do not resize the outer frame.
- `DocumentSourcePreviewDialog` keeps the same frame across loading, unsupported, render-error, and ready PDF states.
- `KbEvidenceChunkPreviewDialog` avoids nested scroll traps; quote/metadata remains readable and chunk content scrolls predictably.

### General

- No global base dialog width or height changes.
- Compact transaction dialogs remain compact.
- `npm run build` passes.

## Test Plan

### Automated

Add targeted Playwright tests if the existing e2e setup can reach seeded data reliably:

- Open chart list.
- Click first `规则依据/清单`.
- Record dialog bounding box height.
- Switch to `规则清单`.
- Assert dialog bounding box height is unchanged within a small tolerance.
- If the first skill has empty checklist data, assert empty state is visible and height is unchanged.
- For long checklist fixtures, verify scrolling either manually or with a targeted scroll-height assertion.

Potential test shape:

```ts
const dialog = page.getByTestId("chart-rule-preview-dialog");
await expect(dialog).toHaveAttribute("data-state", "open");
await expect(page.locator(".animate-spin")).toHaveCount(0);
const basisBox = await dialog.boundingBox();
await page.getByRole('tab', { name: '规则清单' }).click();
const checklistBox = await dialog.boundingBox();
expect(Math.abs((basisBox?.height ?? 0) - (checklistBox?.height ?? 0))).toBeLessThanOrEqual(4);
```

Do not overfit the test to exact pixel height. Assert stability, not a magic number.
Use a small tolerance because dialog open animation and device scale can create low-pixel noise.
Wait for the dialog to be open and data loading to finish before measuring, so the test does not compare loading state against ready state.
If seeded data can guarantee a long checklist, add:

```ts
const panel = page.getByRole("tabpanel", { name: "规则清单" });
const scrollable = await panel.evaluate((el) => el.scrollHeight > el.clientHeight);
expect(scrollable).toBe(true);
```

If long checklist data is not deterministic, keep this as manual verification rather than a flaky automated gate.

### Manual / Visual

- Use desktop and mobile screenshots before/after.
- Treat screenshots as manual review artifacts only; do not add CI screenshot baselines unless a separate visual-regression policy is approved.
- Confirm scroll wheel behavior in the active tab.
- Confirm `Esc` closes the dialog.
- Confirm focus remains inside the dialog.
- Confirm the close button is still reachable.

## Risks

### Risk 1: Nested Scroll Confusion

If a tab panel contains another fixed-height `ScrollArea`, users may encounter nested scroll regions.

Mitigation:

- Prefer one scrollable region per tab.
- For `KbEvidenceChunkPreviewDialog`, do not keep `chunk` as a fixed `h-[360px]` nested scroll after the outer viewer becomes fixed-height; make it fill the remaining body instead.
- For code/PDF/chunk viewers, keep a nested specialized scroll only when it is clearly framed and is the primary scroll area for that viewer body.

### Risk 2: Mobile Height Too Tall

`h-[min(760px,86vh)]` can still leave limited space on mobile depending on browser chrome.

Mitigation:

- Use mobile-specific `h-[calc(100dvh-2rem)]` for the P0 chart rule preview dialog.
- Apply the same `dvh` pattern to P1 viewer/manager dialogs if mobile testing shows cropping.
- Keep header text concise and allow wrapping only where needed.

### Risk 3: Radix Tabs Panel Mounting

Radix Tabs defaults to mount-on-active behavior unless `forceMount` is set. The active panel's height must therefore be determined by a fixed-height parent body, not by inactive panels.

Mitigation:

- Test both tabs after switching multiple times.
- Keep a fixed-height body wrapper and give the active panel `min-h-0 flex-1 overflow-y-auto`.
- Do not add `forceMount` unless there is a specific state-preservation need.

### Risk 4: Visual Over-standardization

Small forms should not become large empty dialogs.

Mitigation:

- Limit this plan to content-heavy overlays and manager/viewer dialogs.
- Do not modify base `DialogContent`.

## Suggested Claude Review Prompt

Please review `tasks/content-overlay-fixed-height-scroll-plan-2026-05-03.md`.

Focus on:

- Whether the root cause for tab-driven dialog height changes is correctly identified.
- Whether the proposed fixed-height + internal-scroll structure is technically valid with Radix Tabs and the local `DialogContent` implementation.
- Whether the inventory correctly separates true content-overlay problems from compact CRUD dialogs.
- Whether P0/P1/P2 prioritization is right.
- Whether any acceptance criteria or Playwright assertions are missing.
- Whether the plan risks nested scroll traps or mobile viewport issues.

Please return findings as P0/P1/P2/P3 with concrete file references and recommended plan edits.
