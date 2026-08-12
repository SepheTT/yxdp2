# Design QA — `/my-skills` 紧凑能力卡片

## Comparison target

- Source visual truth: `/Users/ryan/.codex/generated_images/019fecae-7fcb-7590-8921-044ac73a7450/exec-207afd2e-6e2e-4df6-8545-c332640121a5.png` (`1672×941`), plus the approved product correction that type/status/date share the footer row to the left of the action.
- Browser-rendered implementation: `http://127.0.0.1:3000/my-skills` on the main checkout.
- Implementation screenshot: `/tmp/yxdp2-workflow-height-after.png` (`1280×720`).
- Viewport: `1280×720` CSS px, density `1 CSS px = 1 image px`.
- Normalization: source visual scaled proportionally to `/tmp/yxdp2-card-target-1280.png` (`1280×720`); implementation required no scaling.
- State: authenticated administrator, “Workflow / 当前有效”, current live capability data.

## Full-view comparison evidence

- `/tmp/yxdp2-workflow-height-comparison.png` places the reported unequal-height state and the corrected Workflow grid in the same comparison input.
- The implementation retains the real product shell and tokens while matching the approved card direction: three compact columns, warm-white surfaces, restrained border/elevation, no internal divider, no invented detail entry and a small neutral outline run action.
- The final revision gives the title and description an uninterrupted reading sequence, then groups type/status/date with the related run/edit action in the footer.

## Focused region comparison evidence

- `/tmp/yxdp2-workflow-row-comparison.png` stacks the reported first-row mismatch over the corrected first row.
- The focused comparison confirms icon scale, title emphasis, muted type/status metadata, two-line description treatment, subtle card edge and compact run affordance.
- No image-asset crop was required because the card uses existing product icons and text only.

## Required fidelity surfaces

- Fonts and typography: the platform font stack and existing title/body tokens are retained. All visible capability titles remain readable at `330px`; descriptions clamp at two lines; footer metadata uses a quiet `10–11px` hierarchy without overlapping the action.
- Spacing and layout rhythm: every measured Workflow card is `126px` high. A two-line `35px` description slot and a single-row `28px` footer remove row gaps without returning to oversized cards. The grid remains three columns at `1280px` and has no horizontal overflow.
- Colors and visual tokens: existing background, foreground, border, accent and category tokens are used. Card elevation is deliberately light; run controls are transparent with a neutral border rather than solid blue.
- Image quality and asset fidelity: no raster product assets are required. Existing Lucide category, play, edit and management icons are used; no custom SVG, CSS drawing, emoji or placeholder asset was introduced.
- Copy and content: only persisted capability name, description, type, lifecycle status and update date are shown. “适合” and universal “查看详情” are absent. Productized Agents alone may link to their real detail page.
- Interaction and accessibility: run links preserve the resolved Skill/Workflow entry route; the labeled management menu remains keyboard-addressable; focus styles come from existing Button/Dropdown components; draft and unpublished-change actions follow real lifecycle data. The complete footer metadata remains available through the native title tooltip when the low-priority update date is visually truncated.

## Findings

No actionable P0/P1/P2 findings remain.

No residual P3 visual finding remains for the approved desktop state. Complex lifecycle states keep all actions on one line and truncate only low-priority metadata when space is constrained.

## Comparison history

### Iteration 1 — blocked

- [P2] Metadata hierarchy differed from the selected target.
  - Evidence: `/tmp/yxdp2-card-density-final-visible.png` kept status/date in the footer.
  - Fix: moved type and status metadata toward the card header and retained only actions in the footer.

### Iteration 2 — blocked

- [P2] Exact target-row placement truncated important capability names.
  - Evidence: `/tmp/yxdp2-card-density-final-v2.png` reduced titles such as “病历质控（样板）” to “病历质控（...”.
  - Fix: gave the title the full first row and placed type plus status/date in a compact second row.

### Iteration 3 — passed

- Post-fix evidence: `/tmp/yxdp2-card-density-accepted.png`, `/tmp/yxdp2-card-design-comparison-accepted.png`, and `/tmp/yxdp2-card-row-comparison-accepted.png`.
- Cards measure `128–146px`, all visible titles retain their available width, run controls are `28px` high and transparent, and the page has `clientWidth = scrollWidth = 1280`.

### Iteration 4 — passed

- Approved correction: move type/status/date from the header area to the footer, immediately left of the action.
- Post-fix evidence: `/tmp/yxdp2-card-footer-metadata.png`, `/tmp/yxdp2-card-footer-comparison.png`, and `/tmp/yxdp2-card-footer-row-comparison.png`.
- Recheck: all nine measured cards keep metadata and run action on the same footer row; badge/run vertical positions differ by only `6px` because the button is taller. Cards now measure `109–126px` with no horizontal overflow.

### Iteration 5 — blocked

- [P2] Workflow cards in the same grid had visibly inconsistent heights.
  - Evidence: `/tmp/yxdp2-workflow-height-before.png`; measured heights were `109 / 126 / 133 / 151px`.
  - Cause: one- versus two-line descriptions added `17px`, while double-action footers wrapped to two rows and added another `25px`.

### Iteration 6 — passed

- Fix: reserve exactly two description lines and use a `minmax(0,1fr) + auto` footer grid so metadata yields space before actions wrap.
- Post-fix evidence: `/tmp/yxdp2-workflow-height-after.png`, `/tmp/yxdp2-workflow-height-comparison.png`, and `/tmp/yxdp2-workflow-row-comparison.png`.
- Recheck: all 11 Workflow cards measure `126px`; every description slot is `35px`, every footer is `28px`, actions align within each row, and `clientWidth = scrollWidth = 1280`.

## Primary interactions tested

- Opened the first card management menu; live actions were `分享`, `归档`, and `删除` according to current permissions.
- Confirmed 24 visible run links; the first resolved to `/skills/ef908677-b8ed-4039-b9d4-e885d7c59047/case`.
- Confirmed ordinary published cards show neither a fake “查看详情” nor an inapplicable “继续编辑”.
- DOM coverage confirms: draft shows only “继续编辑”; published capability with unpublished changes shows both “运行” and “继续编辑”; productized Agent alone receives `/agents/{skillId}` detail access.
- Browser console errors: `0`; only development-mode informational/Fast Refresh logs were present.

## Implementation checklist

- [x] Remove fixed card height and internal divider.
- [x] Replace large solid run CTA with a compact outline action.
- [x] Keep ordinary Skill/Workflow cards free of nonexistent detail links.
- [x] Preserve lifecycle-specific run/edit semantics and permission-aware management actions.
- [x] Group type/status/date at the lower left and actions at the lower right; keep actions unwrapped and truncate metadata first when space is constrained.
- [x] Normalize Workflow cards to `126px` without adding empty fixed-height space.
- [x] Match the approved card texture while keeping the existing product design system.
- [x] Verify rendered density, routes, menus, overflow, automated tests and console state.

final result: passed
