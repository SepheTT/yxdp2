# Notion-Style UI Redesign Spec

> Full visual redesign of the MedAI OS frontend to Notion's design language.
> Functional code (routes, API, state, logic) remains untouched.

## Scope & Constraints

- **Full coverage**: All pages, all components
- **Visual only**: No changes to routes, API calls, state management, business logic, data flow
- **Layout freedom**: Card sizes, information layout, spacing, visual hierarchy — all subject to redesign
- **Font**: Inter (English) + Noto Sans SC (Chinese), replacing Geist Sans
- **Light mode only**: Dark mode deferred
- **Business-system density**: Compact non-business areas (sidebar, header, chrome), maximize space for business content (tables, forms, data)
- **Approach**: Token-first cascade — globals.css → tailwind.config → shadcn components → layout → pages → hardcoded value sweep

## Reference

Design system source: `DESIGN.md` (root) — Notion's visual language specification.

---

## Part 1: Design Tokens

### Color Palette

| Token | Current | New | Notes |
|-------|---------|-----|-------|
| `--background` | `#f9f9f9` | `#ffffff` | Pure white canvas |
| `--foreground` | `#262626` | `rgba(0,0,0,0.95)` | Warm near-black |
| `--primary` | `#0f766e` (teal) | `#0075de` (Notion Blue) | Sole saturated accent |
| `--primary-foreground` | `#ffffff` | `#ffffff` | Unchanged |
| `--card` | `#ffffff` | `#ffffff` | Unchanged |
| `--card-foreground` | current | `rgba(0,0,0,0.95)` | Warm near-black |
| `--secondary` | `#f5f5f5` | `#f6f5f4` | Warm white (yellow-brown undertone) |
| `--secondary-foreground` | current | `#31302e` | Warm dark |
| `--muted` | `#f5f5f5` | `#f6f5f4` | Warm white |
| `--muted-foreground` | `rgba(38,38,38,0.52)` | `#615d59` | Warm gray 500 |
| `--accent` | `#f5f5f5` | `#f6f5f4` | Warm white |
| `--accent-foreground` | current | `#31302e` | Warm dark |
| `--border` | 3-tier system | `rgba(0,0,0,0.1)` | Unified whisper border |
| `--border-faint` | `#ededed` | `rgba(0,0,0,0.06)` | Ultra-light dividers |
| `--border-muted` | `#e8e8e8` | `rgba(0,0,0,0.08)` | Mid-weight dividers |
| `--border-loud` | `#e6e6e6` | `rgba(0,0,0,0.1)` | Same as standard |
| `--ring` | teal-based | `#097fe8` | Focus Blue |
| `--destructive` | `#eb3424` | `#eb3424` | Preserved |
| `--input` | current | `rgba(0,0,0,0.1)` | Whisper input border |
| `--popover` | current | `#ffffff` | White |
| `--popover-foreground` | current | `rgba(0,0,0,0.95)` | Warm near-black |

Semantic colors (success/warning/danger/info/purple) remain unchanged — they are functional, not brand.

### Shadow System

| Token | New Value |
|-------|-----------|
| `--shadow-sm` | `rgba(0,0,0,0.01) 0px 0.175px 1.04px, rgba(0,0,0,0.02) 0px 0.8px 2.93px` |
| `--shadow` | `rgba(0,0,0,0.04) 0px 4px 18px, rgba(0,0,0,0.027) 0px 2.025px 7.85px, rgba(0,0,0,0.02) 0px 0.8px 2.93px, rgba(0,0,0,0.01) 0px 0.175px 1.04px` |
| `--shadow-lg` | `rgba(0,0,0,0.01) 0px 1px 3px, rgba(0,0,0,0.02) 0px 3px 7px, rgba(0,0,0,0.02) 0px 7px 15px, rgba(0,0,0,0.04) 0px 14px 28px, rgba(0,0,0,0.05) 0px 23px 52px` |

Remove `--shadow-xs` (merge into `--shadow-sm`).

### Border Radius

| Token | Current | New |
|-------|---------|-----|
| `--radius` | `6px` | `12px` (standard cards) |
| `--radius-sm` | `2px` | `4px` (buttons, inputs) |
| `--radius-md` | `4px` | `8px` (small cards, dropdowns) |
| `--radius-lg` | — | `16px` (hero cards, featured) |
| `--radius-pill` | — | `9999px` (badges, pills) |

### Font System

```css
--font-sans: "Inter", "Noto Sans SC", -apple-system, system-ui, "Segoe UI", "Helvetica", "Arial", sans-serif;
--font-mono: "Geist Mono", "SF Mono", "Fira Code", "Consolas", monospace; /* unchanged */
```

**Migration path** (all four must change together):
1. `layout.tsx`: Replace `GeistSans` import with `import { Inter } from 'next/font/google'`, configure `Inter({ subsets: ['latin'], variable: '--font-inter' })`. Keep Noto Sans SC via Google Fonts `@import` for Chinese.
2. `layout.tsx`: Apply `inter.variable` to `<html>` className (replacing `GeistSans.variable`). Keep `GeistMono.variable` for code.
3. `globals.css`: Update `--font-sans` from `var(--font-geist-sans)` to `var(--font-inter)` in both `:root` and `.dark` blocks. This is the token that `body { font-family: var(--font-sans) }` resolves — missing this step leaves body text on Geist.
4. `tailwind.config.ts`: Change `fontFamily.sans` from `var(--font-geist-sans)` to `var(--font-inter)`, keep Noto Sans SC and system fallbacks.

This ensures both CSS-variable consumers (`var(--font-sans)`) and Tailwind utility consumers (`font-sans`) resolve to Inter without a dual font-loading path.

### Typography Scale

| Role | Size | Weight | Line Height | Letter Spacing |
|------|------|--------|-------------|----------------|
| Page title | 48px | 700 | 1.00 | -1.5px |
| Section heading | 26px | 700 | 1.23 | -0.625px |
| Card title | 22px | 700 | 1.27 | -0.25px |
| Body large | 20px | 600 | 1.40 | -0.125px |
| Body (base) | 16px | 400 | 1.50 | normal |
| Body medium | 16px | 500 | 1.50 | normal |
| Nav / Button | 15px | 600 | 1.33 | normal |
| Caption | 14px | 500 | 1.43 | normal |
| Caption light | 14px | 400 | 1.43 | normal |
| Badge / Micro | 12px | 600 | 1.33 | 0.125px |

**Root font size: keep 14px.** The codebase uses rem-based Tailwind utilities extensively (sidebar widths, header heights, button/input sizing). Changing the root to 16px would rescale all geometry before any component work begins. Instead, introduce explicit Tailwind utility classes for the typography scale above (e.g. `text-page-title`, `text-section-heading`, `text-card-title`, `text-body-lg`) that use fixed `px` values. Body text at 16px is achieved via these classes, not root font-size change.

### Dimensional Convention

**All dimensional values in this spec are pixel targets.** Because root font-size is 14px, Tailwind's default rem utilities produce non-standard pixel values (e.g. `px-6` = 21px, `h-9` = 31.5px, `gap-5` = 17.5px). When implementing:

- Use Tailwind arbitrary values (`p-[24px]`, `h-[36px]`, `gap-[20px]`) to hit exact pixel targets
- Or extend `tailwind.config.ts` with a custom spacing scale mapped to px values
- The spec always states the **intended pixel value** — implementers must not assume standard 16px-based rem mapping

Common reference at 14px root: `1rem=14px`, `px-4=14px`, `px-6=21px`, `py-5=17.5px`, `h-9=31.5px`, `h-12=42px`, `gap-6=21px`.

### Text Hierarchy

| Token | Current | New |
|-------|---------|-----|
| `--text-primary` | `#262626` | `rgba(0,0,0,0.95)` |
| `--text-secondary` | `rgba(38,38,38,0.64)` | `#615d59` |
| `--text-tertiary` | `rgba(38,38,38,0.40)` | `#a39e98` |

---

## Part 2: Layout Skeleton

### Sidebar

| Property | Current | New |
|----------|---------|-----|
| Expanded width | 256px | **240px** |
| Collapsed width | 48px | 48px |
| Background | `--sidebar` token | `#f6f5f4` (warm white) |
| Right border | sidebar-border | `1px solid rgba(0,0,0,0.06)` |
| Logo | 8x8 rounded block + "M" | Icon + product name, 15px/600 |
| Group label | current | 12px/600, `#a39e98`, letter-spacing 0.5px |
| Menu item text | current | 14px/500, `rgba(0,0,0,0.65)` |
| Menu item active | bg-sidebar-accent | `rgba(0,0,0,0.06)` bg + left 2px `#0075de` indicator |
| Menu item hover | current | `rgba(0,0,0,0.04)` bg |
| Menu active text | current | `rgba(0,0,0,0.95)` + weight 600 |
| User area | Avatar + name + role + chevron | Avatar + name only, hover for dropdown |

### Header

| Property | Current | New |
|----------|---------|-----|
| Height | 56px / 48px | **48px** unified |
| Background | `bg-card` | `#ffffff` |
| Border | border-bottom | `1px solid rgba(0,0,0,0.06)` |
| Content | trigger + separator + breadcrumbs + theme switch | trigger + breadcrumbs + right action area |
| Breadcrumb | current | 14px/500, `#615d59`, current page `rgba(0,0,0,0.95)` |
| Theme switch | present | **Remove** (light-only) |

### Main Content Area

| Property | Current | New |
|----------|---------|-----|
| Max width | 1400px | **1400px** (unchanged, business needs width) |
| Padding | ~14px/21px | **24px horizontal, 20px vertical** |
| Background | inherited | `#ffffff` (pure white) |
| Section gap | ~21px | **20px** (functional spacing) |

### Card Container

| Property | Current | New |
|----------|---------|-----|
| Border radius | 6px | **12px** |
| Border | `1px solid border` | `1px solid rgba(0,0,0,0.1)` whisper |
| Shadow | none | 4-layer stack (max opacity 0.04) |
| Padding | ~21px/21px | **20px horizontal, 16px vertical** (compact) |
| Title | font-semibold | **22px/700, letter-spacing -0.25px** |
| Description | text-sm muted | **14px/400, `#615d59`** |
| Header/content divider | border-border/80 | `1px solid rgba(0,0,0,0.06)` |

### Dashboard Redesign

- **Remove gradient hero** → Minimal welcome line: page title + date/time, single row
- **Quick links** → 2x2 or 3-col card grid, 12px radius + whisper border + 4-layer shadow, hover shadow intensification
- **Recent tasks** → Clean list, rows divided by `rgba(0,0,0,0.06)`, hover `#f6f5f4`
- **Overall**: Generous but efficient, Notion workspace feel without wasting vertical space

### List / Table Pages

- **Filter toolbar** → Compact, inputs with whisper border + 4px radius
- **Table header** → Transparent bg, bottom whisper border only, 13px/600 `#615d59`
- **Table rows** → 48px height, `rgba(0,0,0,0.06)` dividers, hover `#f6f5f4`
- **Cell padding** → **16px horizontal, 12px vertical**
- **Empty state** → No dashed border, no bg — centered icon + text + button

---

## Part 3: Component Visual Redesign

### Button

| Variant | Style |
|---------|-------|
| **Primary** | `#0075de` bg, `#ffffff` text, 4px radius, hover `#005bab`, active `scale(0.97)` |
| **Secondary** | `rgba(0,0,0,0.05)` bg, near-black text, 4px radius, hover `rgba(0,0,0,0.08)` |
| **Outline** | `1px solid rgba(0,0,0,0.1)`, transparent bg, 4px radius, hover `#f6f5f4` |
| **Ghost** | Transparent, hover `rgba(0,0,0,0.04)`, text `rgba(0,0,0,0.95)` |
| **Destructive** | Keep red, radius → 4px |
| **Link** | `#0075de` text, hover underline |
| **Common** | 15px/600, **8px 16px padding** (use arbitrary `py-[8px] px-[16px]`) |

### Badge

| Property | New |
|----------|-----|
| Radius | **9999px** (pill) |
| Default | `#f2f9ff` bg, `#097fe8` text |
| Font | 12px/600, letter-spacing 0.125px |
| Semantic variants | Keep colors, radius → 9999px |

### Input

| Property | New |
|----------|-----|
| Border | `1px solid rgba(0,0,0,0.1)` |
| Radius | **4px** |
| Background | `#ffffff` |
| Focus | `#097fe8` outline ring |
| Placeholder | `#a39e98` |
| Height | **36px** (use `h-[36px]`, not `h-9` which is 31.5px at 14px root) |

### Table

| Property | New |
|----------|-----|
| Header bg | **Transparent**, bottom whisper border only |
| Header text | 13px/600, `#615d59` |
| Row height | **48px** (use `h-[48px]`) |
| Row divider | `1px solid rgba(0,0,0,0.06)` |
| Row hover | `#f6f5f4` |
| Cell padding | **16px horizontal, 12px vertical** |

### Dialog / Sheet

| Property | New |
|----------|-----|
| Radius | **12px** |
| Shadow | 5-layer deep shadow (max 0.05, 52px blur) |
| Border | whisper |
| Overlay | `rgba(0,0,0,0.3)` |

### Dropdown / Popover

| Property | New |
|----------|-----|
| Radius | **8px** |
| Shadow | 4-layer card shadow |
| Item text | 14px/400 |
| Item hover | `#f6f5f4` |
| Item height | **36px**, padding **8px 12px** |

### Tabs

| Property | New |
|----------|-----|
| Style | Bottom-line: inactive `#615d59`, active `rgba(0,0,0,0.95)` + 2px `#0075de` underline |
| Font | 14px/500, active 600 |

### Empty State

| Property | New |
|----------|-----|
| Border | **None** |
| Background | Transparent |
| Icon | `#a39e98`, 40px |
| Title | 16px/600, `rgba(0,0,0,0.95)` |
| Description | 14px/400, `#615d59` |
| Action | Primary blue button |

### Scrollbar

| Property | New |
|----------|-----|
| Width | 6px (unchanged) |
| Thumb | `rgba(0,0,0,0.08)` (lighter), radius 3px |
| Thumb hover | `rgba(0,0,0,0.15)` |

---

## Implementation Order

1. **Token layer**: `globals.css` CSS variables + `tailwind.config.ts` + font migration (Inter via `next/font/google` + layout.tsx + tailwind config) + typography utility classes
2. **Base components (full inventory)**: `components/ui/` — button, badge, card, input, textarea, select, table, dialog, sheet, dropdown-menu, popover, tabs, tooltip, alert, alert-dialog, checkbox, radio-group, switch, scroll-area, separator, skeleton, empty-state, command (cmdk), sonner/toast, form, label, data-table-pagination
3. **Layout shell**: sidebar-layout, app-sidebar, header, main, nav-group
4. **Dashboard page**: Remove hero gradient, redesign welcome + quick links + recent tasks. **Includes inline hardcoded value cleanup for this route.**
5. **List/table pages**: reviews, skills, KB, users — filter toolbar + table + pagination. **Includes inline hardcoded value cleanup per route.**
6. **Complex surfaces**: Skill editor (CodeMirror, PromptEditor, SchemaEditor), Chat (ChatView, ChatInputArea, MarkdownRenderer, ArtifactCard), Workflow canvas (ReactFlow), Plate editor. These have extensive bespoke styling that won't inherit from tokens — each requires dedicated visual pass.
7. **Remaining pages + final hardcoded sweep**: settings, login, market, scheduled-tasks, admin pages. Grep for `bg-[`, `border-[`, `text-[`, `rounded-[`, `shadow-[` across entire `src/` and align remaining mismatches.
8. **Polish**: Verify visual consistency across all routes, cross-check against DESIGN.md spec
