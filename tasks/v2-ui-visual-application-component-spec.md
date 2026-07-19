# UI Visual Application & Component Specification

Status: **independent closure review PASS; P1-4 AUTHORIZED; subordinate to the canonical UI/UX plan**
Review closure: 2026-07-19, P1-1 through P1-7 all CLOSED, residual blockers None
Scope: v2.1 Phase 1 visual application rules
Non-goal: this document does not reopen four ordinary entries, five management domains, Agent/Skill identity, permissions or page ownership.

## 1. Existing system is authoritative

New UI must reuse:

- `frontend/src/app/globals.css`: semantic color/surface/text/status tokens, radii, shadows, motion, `--sp-*` reference scale;
- `frontend/tailwind.config.ts`: semantic colors and `page-title / section-heading / card-title / body / caption / badge` typography;
- `frontend/src/components/ui/*`: Button, Input, Textarea, Card, Table, Badge, Tabs, Dialog, Sheet, Alert, Skeleton and accessibility primitives;
- `frontend/src/components/layout/Main`, `Header`, Sidebar primitives and `PageSectionCard`;
- Lucide React as the only icon library.

No Phase 1 page introduces a second palette, font scale, radius scale, shadow scale or icon family. Hard-coded colors are prohibited outside an existing component compatibility fix.

## 2. Spacing decision

Choose **fixed standard Tailwind spacing classes**, not a new `--sp-*` Tailwind mapping in Phase 1.

| Reference | CSS token | Tailwind class examples |
|---:|---|---|
| 4 px | `--sp-1` | `gap-1`, `p-1` |
| 8 px | `--sp-2` | `gap-2`, `p-2` |
| 12 px | `--sp-3` | `gap-3`, `p-3` |
| 16 px | `--sp-4` | `gap-4`, `p-4` |
| 20 px | `--sp-5` | `gap-5`, `p-5` |
| 24 px | `--sp-6` | `gap-6`, `p-6` |
| 32 px | `--sp-8` | `gap-8`, `p-8` |
| 40 px | `--sp-10` | `gap-10`, `p-10` |
| 48 px | `--sp-12` | `gap-12`, `p-12` |

New page/layout code may use this scale only. Do not add `px-[24px]`, `gap-[14px]` or one-off pixel spacing. Existing UI primitives may retain current arbitrary-value internals until a separate mechanical cleanup; pages consume the primitive instead of copying those values.

## 3. Shell dimensions and responsive ranges

Existing shell constants are frozen:

| Element | Size |
|---|---:|
| Header | 60 px |
| Desktop Sidebar | 200 px |
| Collapsed Sidebar | 48 px |
| Mobile Sidebar Sheet | 240 px |
| Normal content max width | 1400 px |

Page padding:

- `<768px`: 16 px horizontal, 16–24 px vertical;
- `768–1279px`: 24 px horizontal/vertical;
- `>=1280px`: 32 px horizontal, 24–32 px vertical.

The existing `Main` remains the normal page owner. Phase 1 may adjust it to the responsive scale above as a single component change; pages must not each invent containers.

This is a global change: `Main` is currently used by 54 source files and uses 24 px below the default `sm=640px` breakpoint and 32 px at/above it. Moving to 16/24/32 px at 768/1280 therefore requires representative regression coverage for existing pages, not only the four new primary entries.

Responsive behavior:

- `>=1280px`: expanded/collapsible Sidebar + full normal layout;
- `768–1279px`: collapsible Sidebar; secondary detail/configuration moves to a right Sheet;
- `<768px`: four ordinary bottom entries for standard users; filters in Sheet; core task/knowledge tables become readable cards where horizontal scrolling would hide the primary action;
- Chat-first keeps its independent Chat Shell;
- Admin professional editors are desktop-first. Mobile guarantees safe viewing and explicit “desktop required” copy, not a crippled editor.

## 4. Typography

| Semantic role | Required class | Use |
|---|---|---|
| Page title | `text-page-title` | exactly one visible page heading |
| Section heading | `text-section-heading` | major page regions |
| Card title | `text-card-title` | card/list group title |
| Body | `text-body` / `text-body-lg` | primary content |
| Emphasized body | `text-body-medium` | medium-weight body/action copy; do not simulate with arbitrary weight classes |
| Navigation | `text-nav` | navigation labels |
| Caption | `text-caption` / `text-caption-light` | helper text, timestamps, metadata |
| Badge | `text-badge` | status/scope tags only |

Do not emulate headings with arbitrary `text-xl font-bold`. Technical IDs, hashes and code use the existing mono font, never the primary body font.

## 5. Six page templates

### 5.1 Home aggregation

- normal 1400 px frame;
- one welcome/primary-action region only;
- beneath it, compact recent lists/status rows rather than another card grid;
- no cross-API WorkContext imitation before `feature_work_context_v1`;
- Admin shortcuts limited to 3–5; full directory lives in management center;
- loading/error/empty is per region.

### 5.2 Catalog cards

- grid: 1 column mobile, 2 tablet, 3 desktop; fourth column only when cards remain at least 280 px;
- card has one title, 2–3 line description, up to 3 visible tags plus overflow count, one primary action and an overflow menu;
- resolved inputs/outputs/shell are compact metadata, never fabricated from Profile;
- avoid nested cards and equal-height whitespace padding;
- Phase 1 “智能体” routes to `/my-skills`; ordinary `/agents` cards are Phase 2.

### 5.3 List/table

- page heading/actions, filter row, result summary, one table/list surface, pagination;
- default header height 40 px and cell vertical padding 12 px (existing Table); compact density uses 8 px only for audit/diagnostic tables;
- primary name/status/action remains visible; wide tables scroll horizontally inside the table surface;
- below 768 px, task/knowledge rows may become cards with the same fields and actions, not a reduced dataset;
- filters and sort state survive detail/back navigation.

Knowledge `/library` is a defined three-pane variant of this template, not a seventh general template:

- `>=1280px`: it may use `max-w-none` while all three panes are visible; columns are 320 px directory, `minmax(0, 1fr)` list and 280 px detail with 16 px gaps;
- `768–1279px`: show the 280 px directory plus `minmax(0, 1fr)` list; move detail to an explicitly full-width right Sheet with `sm:max-w-md`;
- `<768px`: show one list surface; directory/filter and detail each open in a full-width Sheet, preserving the same fields and actions;
- `max-w-none` is allowed only while the multi-pane browser is active; it is not a general exception for ordinary list pages;
- pagination controls, primary file action and selected item remain visible without two-dimensional page scrolling.

### 5.4 Detail two-column

- desktop grid: `minmax(0, 2fr) minmax(320px, 1fr)` with 24 px gap;
- main column minimum useful width 640 px; side column 320–400 px;
- 768–1279 px: side content opens in `SheetContent` using `w-full sm:max-w-md` (448 px maximum);
- mobile: one column; primary status/action precedes metadata;
- sticky action/footer only inside its column and must not hide the final content at 200% zoom.

### 5.5 Professional workbench

- may opt out of 1400 px only when the page has at least three simultaneous panes or a canvas/editor needing horizontal space;
- desktop layering: navigation/configuration 240–320 px, working canvas/editor `minmax(600px, 1fr)`, evidence/diagnostics 320–400 px;
- configuration, run, evidence and diagnostics use distinct surfaces/headers, not hidden tabs whose labels omit capability;
- Prompt, raw configuration, Workflow, Agent Policy, resources, tests, publish, trace and evidence remain reachable when authorized;
- tablet uses drawers for one secondary pane; mobile provides safe view/approve actions and a desktop-required notice for full editing;
- Workflow Canvas retains a keyboard-accessible node list alternative.

### 5.6 Settings form

- content max width 960 px; long technical forms may use 1120 px when a preview is adjacent;
- related fields grouped in `PageSectionCard`; one save action per transactional boundary;
- controls use existing 40 px Input/Button and 80 px minimum Textarea;
- field gap 16 px, section gap 24 px, label/helper/error stay adjacent;
- dangerous actions are isolated at the end and require explicit confirmation.

## 6. Density

| Surface | Default | Compact | Compact allowed when |
|---|---|---|---|
| Card | existing 20 px horizontal / 16 px vertical content | 16/12 | dashboard list item or diagnostics summary, not primary catalog card |
| Table | 40 px head; cells 16 px horizontal / 12 px vertical | 12 px horizontal / 8 px vertical | audit/diagnostics or user-selected density; action target remains ≥36 px desktop |
| Form | 40 px controls, 16 px field gap | no compact authoring form | only a small inline filter row |

Density never removes fields. If space is insufficient, use disclosure, Sheet or horizontal scroll.

## 7. Dialog, Drawer and scrolling

- normal confirmation/dialog: existing `sm:max-w-lg` (512 px);
- complex form dialog: `sm:max-w-2xl` only when content cannot be a full page;
- normal right detail Sheet: pass an explicit `w-full sm:max-w-md` override (448 px maximum); the current base component defaults to `w-3/4 sm:max-w-sm` and must not be relied on for this layout;
- wide Admin diagnostics Sheet: explicitly override with `w-full sm:max-w-xl` (576 px) only with evidence that a page is unnecessary;
- mobile filter/detail Sheet explicitly overrides the base `w-3/4` to full width; the main navigation Sheet alone keeps its existing 240 px width;
- the Chat conversation sidebar is a separate 256 px surface and is not governed by the main-navigation 240 px rule;
- header/footer may be sticky; only the body scrolls; focus is trapped and returns to the trigger;
- destructive confirmation defaults focus to Cancel, not Delete.

## 8. Status and business outcome mapping

Execution status uses `getStatusLabelMeta` / `skillRunStatus.ts` as the single frontend mapping:

| Semantics | Badge token | Label | Lucide icon |
|---|---|---|---|
| queued/enqueueing | secondary | 排队中 | `Clock3` |
| running | info | 运行中 | `Loader2` (animated with reduced-motion fallback) |
| cancel_requested | warning | 取消中 | `Clock3` |
| success/succeeded | success | 成功 | `CheckCircle2` |
| partial_failed | warning | 部分失败 | `CircleAlert` |
| blocked | warning | 阻断 | `ShieldAlert` |
| failed | danger | 失败 | `XCircle` |
| cancelled | secondary | 已取消 | `CircleSlash2` |

Review outcome is a separate field:

| Outcome | Token | Label | Icon |
|---|---|---|---|
| `normal` | success | 未发现明确问题 | `CheckCircle2` |
| `ok` | success | 全部符合 | `BadgeCheck` |
| `issue` | danger | 发现问题 | `AlertTriangle` |
| `review_needed` | warning | 需要复核 | `ClipboardCheck` |
| `blocked` | warning | 结论被阻断 | `ShieldAlert` |
| `insufficient_info` | info | 信息/证据不足 | `CircleHelp` |

Every status includes text and, where space allows, icon; color alone is never the signal. Phase 1 must change the current `status-map.ts` fallback: ordinary user surfaces show `未知状态` for any unknown non-empty value, while Admin diagnostics may show the escaped raw value in a separate field.

Execution status icon selection must not be reimplemented in individual pages. Extend the existing `SKILL_RUN_STATUS_META` / `getSkillRunStatusMeta` contract with a single icon key/component mapping and consume it from shared status presentation. `status-map.ts` remains the broad text/badge mapper for non-run lifecycle values.

## 9. Mobile primary navigation

The four-entry mobile bottom navigation is a new Phase 1 component and follows this contract:

- rendered only for standard-user product shell at `<768px`; Chat-first and Admin professional workbenches keep their independent shells;
- fixed to the viewport bottom with `z-40`; Header remains visible for page title/actions, and Sheet/Dialog overlays at `z-50` cover the navigation;
- four equal-width items in one row; inner content height 64 px plus `padding-bottom: env(safe-area-inset-bottom)`;
- each item has a 20 px Lucide icon, `text-caption` label and at least 44×44 px touch target;
- selected item uses semantic accent surface + primary text/icon and `aria-current="page"`; unselected items use muted foreground; color is not the only selected signal;
- remains visible while scrolling and never auto-hides; no notification badge is introduced;
- the page shell adds bottom content padding equal to the navigation height plus safe-area inset so final actions/content are never covered.

## 10. Component states

- hover: surface/border change only; no layout movement;
- focus-visible: existing 2 px ring; all interactive items keyboard reachable;
- selected: semantic accent surface + text/icon indication;
- disabled: native disabled behavior, 50% opacity and explanation when the reason is not obvious;
- loading: action button spinner preserves label/width; page/section uses Skeleton matching final shape;
- error: Alert with stable, actionable copy and retry only when safe;
- empty: 24–40 px Lucide icon, concise cause, one next action; no patient data or decorative stock illustration;
- feature disabled: explain the legacy path; do not render a dead action.

Touch targets are at least 44×44 px on mobile. At 200% zoom, the primary action, status and error text remain visible without two-dimensional page scrolling.

## 11. Icon rules

- Lucide React only; outline style; default stroke inherited from semantic text color;
- 16 px inline action/status, 20 px navigation, 24 px section/empty state, 32–40 px only for the single home hero or empty state;
- stable meanings: `Plus` create, `Play` run, `Search` search, `Filter` filters, `Pencil` edit, `Trash2` delete, `Archive` archive, `RotateCcw` restore/retry, `Download` download, `ExternalLink` open detail;
- do not use `Sparkles`, `Bot` and `Wand` interchangeably for the same Agent concept;
- icon-only buttons require an accessible name and Tooltip.

## 12. Theme scope

`AppThemeProvider` currently enforces `forcedTheme="light"`; v2.1 keeps light as the shipped theme. New code still uses semantic tokens so the existing `.dark` token block remains structurally ready. Acceptance tests do not promise a dark-mode switch, and Phase 1 must not remove the forced theme.

## 13. Acceptance checklist

- [ ] representative page for each of six templates uses existing tokens/components;
- [ ] no new arbitrary pixel spacing or hard-coded page colors;
- [ ] homepage has one primary action region and no repeated card wall;
- [ ] management center uses one five-domain card group; recent/status content is list rows;
- [ ] execution and business outcome are separate;
- [ ] `cancel_requested` and `ok` use the frozen mapping; unknown raw values are hidden from ordinary surfaces;
- [ ] execution status icons come from the shared mapping rather than page-local switches;
- [ ] `/library` follows the three-pane/two-pane/Sheet degradation contract and keeps pagination/actions usable;
- [ ] mobile bottom navigation passes 360 px and safe-area checks, Sheets overlay it, and final page content is not covered;
- [ ] authorized professional capabilities remain reachable;
- [ ] 360 px, 768 px, 1280 px and 200% zoom checks pass;
- [ ] representative existing `/skill-runs`, `/library` and `/admin-settings` pages have no Main-padding regression at 360/768/1280 px;
- [ ] keyboard/focus/Sheet return behavior passes;
- [ ] loading, empty, error, disabled and partial-failure states are demonstrated;
- [ ] light theme passes; dark token readiness has no raw white/black page dependency introduced.

## 14. Verdict

The visual application contract is **APPROVED AS THE P1-4 IMPLEMENTATION BASIS**. It reuses the current design system and freezes the status/outcome mapping, Sheet overrides, knowledge-browser degradation, mobile bottom navigation and global Main regression boundary. Independent closure review accepted every finding with no residual blocker.
