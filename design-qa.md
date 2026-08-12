# Design QA — 能力中心与 Workflow 运行体验

## Comparison target

- Source visual truth:
  - `/Users/ryan/.codex/generated_images/019fecae-7fcb-7590-8921-044ac73a7450/exec-0c8382fc-9438-4254-b8ba-043a83bdb8a7.png` (`1672×941`，能力中心/创作中心结构目标)
  - `/Users/ryan/.codex/generated_images/019fecae-7fcb-7590-8921-044ac73a7450/exec-57266dba-030e-4f8a-85b9-84df926355dc.png` (`1484×1060`，运行结果结构目标)
  - `/Users/ryan/.codex/generated_images/019fecae-7fcb-7590-8921-044ac73a7450/exec-5b66592c-e8af-4f45-a9d5-e84cf0473c8c.png` (`1484×1060`，文字执行记录目标)
- Implementation screenshots:
  - `tasks/capability-studio-workflow-experience-acceptance/my-skills-1440x900.png` (`1440×900`)
  - `tasks/capability-studio-workflow-experience-acceptance/skill-studio-1440x900.png` (`1440×900`)
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-result-1440x900.png` (`1440×900`)
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-execution-log-1440x900.png` (`1440×900`)
- Browser-rendered implementation: `http://127.0.0.1:3100`
- Viewports: `1440×900` and `1280×800` CSS px; implementation captures are 1× density (`1 CSS px = 1 image px`).
- Normalization: source mockups are standalone raster concepts rather than fixed CSS viewports. Combined comparison boards scale/crop source and implementation into matched regions without claiming pixel-identical density.
- State: authenticated admin/ability author; Workflow V2 successful terminal run with result tab and execution-record tab; member permission behavior checked separately through real API.

## Full-view comparison evidence

- `tasks/capability-studio-workflow-experience-acceptance/capability-pages-comparison.png` (`1440×900`): source structural target and actual `/my-skills` + `/skill-studio` captures in one board.
- The implementation preserves the target hierarchy: unified ability library, Skill/Workflow top-level separation, shallow creation-center entry, exactly three equal creation choices, and recent work below.
- The generated mockup's decorative visual language was intentionally not copied. The implementation uses the existing product's typography, spacing, color tokens, sidebar, header, card radii and controls, matching the user's explicit request for consistency with the current platform.

## Focused region comparison evidence

- `tasks/capability-studio-workflow-experience-acceptance/workflow-result-comparison.png` (`1440×520`): run metadata, result/record switch, modular result container and actions.
- `tasks/capability-studio-workflow-experience-acceptance/workflow-log-comparison.png` (`1440×520`): chronological text messages, status hierarchy and folded technical details.
- Focused comparisons were required because the result-module hierarchy and log wording were not legible enough in the full-page board.

## Required fidelity surfaces

- Fonts and typography: existing platform font stack and text tokens are retained; page title, section title, body, metadata and status hierarchy remain readable at both viewports. No broken wrapping or clipped labels found.
- Spacing and layout rhythm: capability cards, three Studio entries, workbench header and tab content use the platform's existing compact spacing/radius system. No horizontal overflow at `1440×900` or `1280×800`.
- Colors and visual tokens: surfaces, borders, primary actions, muted text and semantic success/warning/error colors all come from existing tokens. Contrast and active-tab distinction are preserved.
- Image quality and asset fidelity: these screens require no product imagery, logos or decorative raster assets. Icons use the product's existing Lucide icon family; no inline SVG, CSS art, emoji or placeholder imagery was introduced.
- Copy and content: Skill, Workflow and import are peer concepts; Workflow is described as an independent outcome-producing ability. Execution copy states what happened and the result without exposing commands, paths, payloads or model reasoning.
- Interaction/accessibility: semantic buttons/links/tabs, labels, visible focus styles, scrollable log, disabled/unavailable states, error/empty/loading states and “再次运行” were checked. Admin governance remains in a separate labeled menu.

## Findings

No actionable P0/P1/P2 findings remain.

Residual P3: a text-only mock Workflow naturally produces a sparse result surface. This is expected output-driven behavior, not a fixed-layout defect; DOM tests cover structured, table, evidence, artifact, warning and dedicated-report modules.

## Comparison history

### Iteration 1 — blocked

- [P1] Result and preparation were stacked in one long page after completion.
  - Evidence: the first real Workflow run left the full “运行前准备” form above the completed workbench, increasing cognitive load and contradicting the selected result mockup.
  - Fix: when a general run exists and `execution_view_v1` is enabled, `UnifiedSkillRunPage` now returns the dedicated `RunWorkbenchShell`; “再次运行” resets the run and returns to preparation.

### Iteration 2 — passed

- Post-fix evidence:
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-result-1440x900.png`
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-execution-log-1440x900.png`
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-result-1280x800.png`
  - `tasks/capability-studio-workflow-experience-acceptance/workflow-execution-log-1280x800.png`
- Recheck: `hasPreparation=false`、`hasWorkbench=true`，结果/记录切换和再次运行有效；两种 viewport 无横向溢出；console errors/warnings 为 0。

## Primary interactions tested

- `/my-skills` Skill/Workflow tabs and filters; Workflow “运行” links all resolve to `/skills/{skillId}/run`.
- `/skill-studio` three peer entry cards, recent work and import page.
- Workflow dynamic input, launch, terminal recovery, result/log switch, folded technical details and rerun.
- Browser console errors/warnings: none.

## Implementation checklist

- [x] Match the approved information architecture while retaining the existing product design system.
- [x] Keep Workflow independently runnable from the capability library.
- [x] Separate preparation from post-run workspace.
- [x] Use modular results and a chat-like text execution record.
- [x] Verify desktop/tablet viewports, core interactions and console state.

final result: passed
