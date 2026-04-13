# Arctic Intelligence UI Redesign Spec

> Full visual redesign of MedAI OS to the Arctic Intelligence design system.
> Functional code untouched. Visual layer only. Layout/spacing/information hierarchy can be redesigned.

## Scope & Constraints

- **Full coverage**: All pages, all components
- **Visual only**: No routes, API, state, logic changes
- **Layout freedom**: Card sizes, info layout, spacing — all redesignable
- **Font**: Space Grotesk (local woff2) + Noto Sans SC (Chinese), Geist Mono (code)
- **Light mode only**
- **Business-system density**: Compact chrome, maximize data area
- **Approach**: Token-first cascade — globals.css → tailwind.config → components → layout → pages

## Design Source

Core: Arctic Intelligence 核心规范 (user-provided)
Extended: Arctic Intelligence 扩展组件规范 (user-provided)
Adjustments: Glass effect only on Sidebar/Dialog/Sheet/Popover/Header. Radius 16/12/8 (not 24/12). CTA glow ultra-subtle.

---

## Part 1: Design Tokens

### Colors

| Token | Value | Notes |
|-------|-------|-------|
| `--background` | `#F8FAFC` | Arctic base, cool ultra-light |
| `--foreground` | `#0F172A` | Deep blue-black |
| `--card` | `#ffffff` | White cards on slate bg |
| `--card-foreground` | `#0F172A` | |
| `--popover` | `#ffffff` | |
| `--popover-foreground` | `#0F172A` | |
| `--primary` | `#0891B2` | Arctic cyan |
| `--primary-foreground` | `#ffffff` | |
| `--secondary` | `#F1F5F9` | Slate-100 |
| `--secondary-foreground` | `#0F172A` | |
| `--muted` | `#F1F5F9` | |
| `--muted-foreground` | `#64748B` | Slate-500 |
| `--accent` | `#F1F5F9` | |
| `--accent-foreground` | `#0F172A` | |
| `--destructive` | `#EF4444` | |
| `--border` | `rgba(226, 232, 240, 0.8)` | Cool slate whisper |
| `--border-faint` | `rgba(226, 232, 240, 0.5)` | Ultra-light |
| `--border-muted` | `rgba(226, 232, 240, 0.8)` | |
| `--border-loud` | `#CBD5E1` | Slate-300 |
| `--input` | `#E2E8F0` | Slate-200 |
| `--ring` | `#0891B2` | Cyan focus ring |

### Sidebar Tokens

| Token | Value | Notes |
|-------|-------|-------|
| `--sidebar` | `#F1F5F9` | Slightly deeper than content bg |
| `--sidebar-foreground` | `#475569` | Slate-600 |
| `--sidebar-primary` | `#0891B2` | Cyan |
| `--sidebar-primary-foreground` | `#ffffff` | |
| `--sidebar-accent` | `rgba(8, 145, 178, 0.08)` | Cyan tint for hover |
| `--sidebar-accent-foreground` | `#0F172A` | |
| `--sidebar-border` | `rgba(226, 232, 240, 0.6)` | |
| `--sidebar-ring` | `#0891B2` | |

### Semantic Colors

| Group | Color | FG | BG | Border |
|-------|-------|----|----|--------|
| Success | `#10B981` | `#059669` | `rgba(16,185,129,0.08)` | `rgba(16,185,129,0.2)` |
| Warning | `#F59E0B` | `#D97706` | `rgba(245,158,11,0.08)` | `rgba(245,158,11,0.2)` |
| Danger | `#EF4444` | `#DC2626` | `rgba(239,68,68,0.08)` | `rgba(239,68,68,0.2)` |
| Info | `#3B82F6` | `#2563EB` | `rgba(59,130,246,0.08)` | `rgba(59,130,246,0.2)` |
| Purple | `#8B5CF6` | `#7C3AED` | `rgba(139,92,246,0.08)` | `rgba(139,92,246,0.2)` |

### Shadows

| Token | Value |
|-------|-------|
| `--shadow-sm` | `0 1px 3px rgba(0,0,0,0.02), 0 1px 2px rgba(0,0,0,0.03)` |
| `--shadow` | `0 8px 30px rgba(0,0,0,0.04)` |
| `--shadow-lg` | `0 8px 30px rgba(0,0,0,0.04), 0 20px 50px rgba(0,0,0,0.06)` |

### Border Radius (adjusted from spec)

| Token | Value | Use |
|-------|-------|-----|
| `--radius` | `12px` | Default/cards |
| `--radius-sm` | `8px` | Buttons, inputs, small widgets |
| `--radius-md` | `12px` | Cards, containers |
| `--radius-lg` | `16px` | Large containers, dialogs |
| `--radius-pill` | `9999px` | Badges, pills |

### Font

```
--font-sans: var(--font-space-grotesk), "Noto Sans SC", system fallbacks;
--font-mono: var(--font-geist-mono), "JetBrains Mono", monospace fallbacks;
```

Load Space Grotesk via `next/font/local` with bundled woff2 (already in `public/fonts/`).

### Typography Scale

| Role | Size | Weight | Tracking | Notes |
|------|------|--------|----------|-------|
| H1 / Page Title | 24px | 700 (Bold) | -0.02em | `text-page-title` |
| H2 / Section Head | 20px | 600 (Semibold) | -0.01em | `text-section-heading` |
| H3 / Card Title | 16px | 600 (Semibold) | 0 | `text-card-title` |
| Body | 14px | 500 (Medium) | 0 | `text-body` |
| Small / Caption | 12px | 400 (Regular) | 0.01em | `text-caption` |
| Label / Tag | 11px | 700 (Bold) | 0.05em | `text-label`, uppercase |

### Spacing

- Base unit: 4px
- Page padding: 32px desktop, 16px mobile
- Component gap: 12px / 16px / 24px
- Card inner padding: 20px

### Glass Utility

```css
.glass { background: rgba(255,255,255,0.7); backdrop-filter: blur(20px); }
.glass-subtle { background: rgba(255,255,255,0.5); backdrop-filter: blur(12px); }
```

Apply to: Sidebar, Header, Dialog, Sheet, Popover. NOT to regular cards/tables (performance).

---

## Part 2: Components

### Button

| Variant | Style |
|---------|-------|
| Primary | `bg-cyan-600 text-white`, hover `bg-cyan-700 scale-[1.02]`, subtle outer glow on hover |
| Secondary | `bg-slate-100 text-slate-900`, hover `bg-slate-200` |
| Outline | `border border-slate-200 text-slate-600`, hover `bg-slate-50` |
| Ghost | `text-slate-500`, hover `bg-slate-100` |
| Destructive | `text-red-600`, hover `bg-red-50` |
| Common | h-10 (40px), rounded-sm (8px), font-medium, transition-all |

### Badge/Tag

| Variant | Style |
|---------|-------|
| Default | `bg-[rgba(8,145,178,0.1)] text-[#0891B2]` pill |
| Success | `bg-emerald-50 text-emerald-700 border-emerald-100` |
| Warning | `bg-amber-50 text-amber-700 border-amber-100` |
| Danger | `bg-rose-50 text-rose-700 border-rose-100` |
| Neutral | `bg-slate-100 text-slate-600` |

### Card

- Shell: `rounded-md (12px) border border-border bg-white shadow`
- NO root padding. Children own spacing.
- CardHeader: `px-[20px] pt-[16px] pb-[12px] border-b border-slate-100`
- CardTitle: `text-card-title` (16px/600)
- CardDescription: `text-caption text-slate-500` (12px)
- CardContent: `px-[20px] py-[16px]`

### Input / Select / Textarea

- `h-10 (40px), bg-slate-50/50, border-slate-200, rounded-sm (8px)`
- Focus: `ring-2 ring-cyan-500/20 border-cyan-500`
- Placeholder: `text-slate-400`

### Table

- Header: `bg-slate-50/80, text-slate-500, text-[11px], uppercase, tracking-wider`
- Row: `hover:bg-cyan-50/30 transition-colors, border-b border-slate-50`
- Cell padding: `px-4 py-3`

### Dialog / Sheet

- `rounded-lg (16px), shadow-lg, p-8`
- Overlay: `backdrop-blur-sm bg-slate-900/10`
- Glass effect on content panel

### Tabs

- Underline style
- Inactive: `text-slate-500`
- Active: `text-cyan-600 border-b-2 border-cyan-600`
- Smooth indicator slide

### Dropdown / Popover

- `rounded-sm (8px) bg-white shadow-lg border border-slate-100`
- Item: `px-3 py-2 text-sm hover:bg-slate-50 rounded-sm`

### Toast

- `bg-white border-l-4 border-cyan-500 shadow-lg`

### Skeleton

- `bg-slate-200/60 animate-pulse rounded-sm (8px)`

### Empty State

- Centered, `text-slate-400` description
- Clean line-art SVG icon (or lucide icon at 48px)

### Code Block

- Header: `bg-slate-900 px-4 py-2 text-[11px] text-slate-400`, language left, Copy right
- Body: `bg-[#020617]` (deep space black), dark syntax theme
- Line numbers: `text-slate-700 border-r border-slate-800`

### Tooltip

- `bg-[#0F172A] text-white rounded-sm text-xs`

### Checkbox / Radio / Switch

- Checked: `cyan-600`, shadow-sm
- Switch: `w-11 h-6 bg-slate-200 peer-checked:bg-cyan-600`

---

## Part 3: Layout

### Sidebar

- Background: `#F1F5F9` (slightly deeper than content `#F8FAFC`)
- Active item: white card bg + shadow-sm + left 2px `#0891B2` indicator
- Hover: `rgba(8,145,178,0.08)` cyan tint
- Group labels: 11px bold uppercase tracking-wide `text-slate-400`

### Header

- `h-16 (64px), backdrop-blur-md, bg-white/70, border-b border-slate-100`
- Glass effect via `.glass` utility
- Left: breadcrumbs, Right: search + user menu

### Main Content

- `max-w-[1400px] px-[32px] py-[24px]` (desktop), `px-[16px]` (mobile)
- `gap-[24px]` between sections
- Background: `#F8FAFC`

---

## Part 4: Page Patterns

### Dashboard

- Clean welcome heading (24px bold) + date
- Card grid for quick links (12px radius, shadow, hover shadow-lg + slight translate-y)
- Recent tasks list with cyan-50/30 hover

### List/Table Pages

- Table in white card container
- Header uppercase slate tracking-wider
- Row hover cyan tint
- Filter toolbar compact with slate-50 inputs

### Chat

- User bubble: `bg-slate-50 border border-slate-100 rounded-[12px]`
- AI bubble: `bg-white border border-slate-100 rounded-[12px] shadow-sm` (or glass)
- Code in chat: dark block `#020617` with header bar
- Input area: white, border-top slate-100

### Complex Surfaces (Skill Editor, Workflow, Skill Run)

- Remove all gradient backgrounds → `bg-background` (#F8FAFC)
- Card containers: 12px radius, slate borders, soft-tech shadow
- Replace all teal/blue hardcoded accents with cyan-600 tokens

---

## Implementation Order

1. Token layer: globals.css + tailwind.config.ts + layout.tsx (font)
2. All UI components: button, badge, card, input, table, dialog, tabs, dropdown, etc.
3. Layout shell: sidebar, header, main, shared components
4. All pages: dashboard, list pages, chat, skill editor, skill run, detail pages, admin
5. Hardcoded sweep + build verification + PR
