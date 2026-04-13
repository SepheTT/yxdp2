# Notion-Style UI Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Transform the entire MedAI OS frontend from teal/Firecrawl-inspired design to Notion's warm-neutral design language, visual layer only.

**Architecture:** Token-first cascade — update CSS variables and Tailwind config first so changes auto-propagate, then update shadcn/ui component variants, then layout shell, then pages. Each page task includes inline hardcoded value cleanup. Complex surfaces (chat, skill editor, workflow) get dedicated passes.

**Tech Stack:** Next.js 14, Tailwind CSS 3.4, shadcn/ui (Radix), CVA, Inter font via next/font/google

**Spec:** `docs/superpowers/specs/2026-04-13-notion-ui-redesign-design.md`

**Dimensional Convention:** Root font-size is 14px. All Tailwind rem utilities resolve at 14px base (e.g. `h-9` = 31.5px, `px-6` = 21px). This plan uses Tailwind arbitrary values (`h-[36px]`, `p-[24px]`) to hit exact pixel targets from the spec. Typography uses custom utility classes with fixed px values.

---

## Task 1: Design Tokens — globals.css

**Files:**
- Modify: `frontend/src/app/globals.css`

This task updates all CSS custom properties in the `:root` block to Notion's color palette, shadow system, border radius, and font tokens. The `.dark` block is left intact but not updated (light-mode only redesign).

- [ ] **Step 1: Update color tokens in `:root`**

Open `frontend/src/app/globals.css`. Replace the light-mode color tokens in the `:root { }` block:

```css
/* --- Core surfaces --- */
--background: #ffffff;
--foreground: rgba(0, 0, 0, 0.95);
--card: #ffffff;
--card-foreground: rgba(0, 0, 0, 0.95);
--popover: #ffffff;
--popover-foreground: rgba(0, 0, 0, 0.95);

/* --- Primary accent --- */
--primary: #0075de;
--primary-foreground: #ffffff;

/* --- Secondary / muted / accent — all warm white --- */
--secondary: #f6f5f4;
--secondary-foreground: #31302e;
--muted: #f6f5f4;
--muted-foreground: #615d59;
--accent: #f6f5f4;
--accent-foreground: #31302e;

/* --- Borders — unified whisper system --- */
--border: rgba(0, 0, 0, 0.1);
--border-faint: rgba(0, 0, 0, 0.06);
--border-muted: rgba(0, 0, 0, 0.08);
--border-loud: rgba(0, 0, 0, 0.1);
--input: rgba(0, 0, 0, 0.1);
--ring: #097fe8;

/* --- Destructive (unchanged) --- */
--destructive: #eb3424;

/* --- Sidebar --- */
--sidebar: #f6f5f4;
--sidebar-foreground: rgba(0, 0, 0, 0.65);
--sidebar-primary: #0075de;
--sidebar-primary-foreground: #ffffff;
--sidebar-accent: rgba(0, 0, 0, 0.06);
--sidebar-accent-foreground: rgba(0, 0, 0, 0.95);
--sidebar-border: rgba(0, 0, 0, 0.06);
--sidebar-ring: #097fe8;

/* --- Extended palette --- */
--content-bg: #ffffff;
--surface: #ffffff;
--surface-hover: rgba(0, 0, 0, 0.04);
--text-primary: rgba(0, 0, 0, 0.95);
--text-secondary: #615d59;
--text-tertiary: #a39e98;
--accent-color: #0075de;
--accent-bg: rgba(0, 117, 222, 0.04);
--accent-hover: #005bab;
--accent-light: #62aef0;
```

Keep all semantic colors (success/warning/danger/info/purple/chart) unchanged.

- [ ] **Step 2: Update shadow tokens**

In the same `:root` block, replace the shadow variables:

```css
--shadow-sm: rgba(0,0,0,0.01) 0px 0.175px 1.04px, rgba(0,0,0,0.02) 0px 0.8px 2.93px;
--shadow: rgba(0,0,0,0.04) 0px 4px 18px, rgba(0,0,0,0.027) 0px 2.025px 7.85px, rgba(0,0,0,0.02) 0px 0.8px 2.93px, rgba(0,0,0,0.01) 0px 0.175px 1.04px;
--shadow-lg: rgba(0,0,0,0.01) 0px 1px 3px, rgba(0,0,0,0.02) 0px 3px 7px, rgba(0,0,0,0.02) 0px 7px 15px, rgba(0,0,0,0.04) 0px 14px 28px, rgba(0,0,0,0.05) 0px 23px 52px;
```

Remove `--shadow-xs` (search for any usages and replace with `--shadow-sm`).

- [ ] **Step 3: Update border radius tokens**

```css
--radius: 12px;
--radius-sm: 4px;
--radius-md: 8px;
--radius-lg: 16px;
--radius-pill: 9999px;
```

Note: `--radius-lg` and `--radius-pill` are new tokens. Add them after the existing radius block.

- [ ] **Step 4: Update font token**

Change the `--font-sans` variable from `var(--font-geist-sans)` to `var(--font-inter)`:

```css
--font-sans: var(--font-inter), "Noto Sans SC", -apple-system, system-ui, "Segoe UI",
  "Helvetica", "Arial", sans-serif;
```

Do this in both `:root` and `.dark` blocks.

- [ ] **Step 5: Update scrollbar styles**

Find the `::-webkit-scrollbar` rules and update:

```css
::-webkit-scrollbar-thumb {
  background: rgba(0, 0, 0, 0.08);
  border-radius: 3px;
}
::-webkit-scrollbar-thumb:hover {
  background: rgba(0, 0, 0, 0.15);
}
```

- [ ] **Step 6: Verify globals.css compiles**

Run: `cd frontend && npm run dev`

Expected: Dev server starts without CSS parse errors. Open http://127.0.0.1:3000 — colors should visibly shift toward warm neutrals, blue accent. Layout may look off (radius changes affect cards) — that's expected, will be fixed in later tasks.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/app/globals.css
git commit -m "feat(ui): update design tokens to Notion color palette, shadows, radius"
```

---

## Task 2: Design Tokens — tailwind.config.ts + Font Migration

**Files:**
- Modify: `frontend/tailwind.config.ts`
- Modify: `frontend/src/app/layout.tsx`
- Modify: `frontend/src/app/globals.css` (font import)

- [ ] **Step 1: Update tailwind.config.ts border radius**

In `frontend/tailwind.config.ts`, find the `borderRadius` extend block and update:

```ts
borderRadius: {
  lg: "var(--radius)",       // 12px
  md: "var(--radius-md)",    // 8px — was calc(var(--radius) - 2px)
  sm: "var(--radius-sm)",    // 4px — was calc(var(--radius) - 4px)
  "6": "6px",                // keep for backward compat during migration
},
```

- [ ] **Step 2: Add typography utility classes to tailwind config**

In the `extend` block of `tailwind.config.ts`, add a `fontSize` section:

```ts
fontSize: {
  "page-title": ["48px", { lineHeight: "1", fontWeight: "700", letterSpacing: "-1.5px" }],
  "section-heading": ["26px", { lineHeight: "1.23", fontWeight: "700", letterSpacing: "-0.625px" }],
  "card-title": ["22px", { lineHeight: "1.27", fontWeight: "700", letterSpacing: "-0.25px" }],
  "body-lg": ["20px", { lineHeight: "1.4", fontWeight: "600", letterSpacing: "-0.125px" }],
  "body": ["16px", { lineHeight: "1.5", fontWeight: "400" }],
  "body-medium": ["16px", { lineHeight: "1.5", fontWeight: "500" }],
  "nav": ["15px", { lineHeight: "1.33", fontWeight: "600" }],
  "caption": ["14px", { lineHeight: "1.43", fontWeight: "500" }],
  "caption-light": ["14px", { lineHeight: "1.43", fontWeight: "400" }],
  "badge": ["12px", { lineHeight: "1.33", fontWeight: "600", letterSpacing: "0.125px" }],
},
```

- [ ] **Step 3: Add custom spacing values for exact pixel targets**

In the `extend` block, add spacing that maps to common pixel targets at 14px root:

```ts
spacing: {
  "4.5": "18px",   // gap between sections
  "5px": "20px",   // padding targets
  "6px": "24px",   // horizontal padding
},
```

- [ ] **Step 4: Update font family in tailwind config**

Change `fontFamily.sans` to use the new Inter variable:

```ts
fontFamily: {
  sans: [
    "var(--font-inter)",
    "Noto Sans SC",
    "-apple-system",
    "system-ui",
    "Segoe UI",
    "Helvetica",
    "Apple Color Emoji",
    "Arial",
    "Segoe UI Emoji",
    "Segoe UI Symbol",
    "sans-serif",
  ],
  // keep mono unchanged
},
```

- [ ] **Step 5: Replace Geist Sans with Inter in layout.tsx**

Open `frontend/src/app/layout.tsx`. Replace the GeistSans import:

```tsx
// Remove:
import { GeistSans } from "geist/font/sans";

// Add:
import { Inter } from "next/font/google";

const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});
```

Update the `<html>` className to use `inter.variable` instead of `GeistSans.variable`. Keep `GeistMono.variable`.

- [ ] **Step 6: Verify font renders correctly**

Run: `cd frontend && npm run dev`

Open http://127.0.0.1:3000 — text should now render in Inter. Check Chinese characters still render in Noto Sans SC. Inspect `<html>` element to confirm `--font-inter` CSS variable is set.

- [ ] **Step 7: Commit**

```bash
git add frontend/tailwind.config.ts frontend/src/app/layout.tsx frontend/src/app/globals.css
git commit -m "feat(ui): migrate font to Inter, add typography scale and spacing utilities"
```

---

## Task 3: Base Components — Button, Badge, Card

**Files:**
- Modify: `frontend/src/components/ui/button.tsx`
- Modify: `frontend/src/components/ui/badge.tsx`
- Modify: `frontend/src/components/ui/card.tsx`

These three are the most used components and set the visual tone for everything else.

- [ ] **Step 1: Rewrite button.tsx CVA variants**

Replace the `buttonVariants` definition:

**Use semantic tokens wherever possible.** Since Task 1 already maps `--primary` → `#0075de`, `--secondary` → `#f6f5f4`, `--border` → `rgba(0,0,0,0.1)`, `--foreground` → `rgba(0,0,0,0.95)`, etc., the CVA variants should consume these tokens via Tailwind classes (`bg-primary`, `text-foreground`, `border-border`) rather than re-hardcoding the raw values. Only use raw values when no existing token maps (e.g. hover darkened states like `hover:bg-[#005bab]`, translucent overlays like `bg-[rgba(0,0,0,0.05)]`).

```tsx
const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-sm text-nav font-semibold transition-all duration-200 disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0",
  {
    variants: {
      variant: {
        default:
          "bg-primary text-primary-foreground shadow-sm hover:bg-[#005bab] active:scale-[0.97]",
        destructive:
          "bg-destructive text-white shadow-sm hover:bg-destructive/85 active:scale-[0.97] focus-visible:ring-destructive/20",
        outline:
          "border border-border bg-transparent hover:bg-secondary active:scale-[0.97]",
        secondary:
          "bg-[rgba(0,0,0,0.05)] text-foreground hover:bg-[rgba(0,0,0,0.08)] active:scale-[0.97]",
        ghost:
          "hover:bg-[rgba(0,0,0,0.04)] text-foreground",
        link: "text-primary underline-offset-4 hover:underline",
        accent:
          "bg-secondary text-secondary-foreground border border-border hover:bg-[rgba(0,0,0,0.06)]",
      },
      size: {
        default: "h-[36px] px-[16px] py-[8px]",
        sm: "h-[32px] rounded-sm gap-1.5 px-[12px]",
        lg: "h-[40px] rounded-sm px-[24px]",
        icon: "size-[36px]",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);
```

- [ ] **Step 2: Rewrite badge.tsx CVA variants**

Replace the `badgeVariants` definition:

Same token-first principle — use semantic tokens, raw values only where no token exists. The default badge variant uses a custom blue tint (`#f2f9ff` / `#097fe8`) that has no existing token, so raw values are acceptable there.

```tsx
const badgeVariants = cva(
  "inline-flex items-center justify-center rounded-full border px-[8px] py-[2px] text-badge w-fit gap-1 transition-colors",
  {
    variants: {
      variant: {
        default:
          "border-transparent bg-[#f2f9ff] text-[#097fe8]",
        secondary:
          "border-border bg-secondary text-muted-foreground",
        destructive:
          "border-transparent bg-destructive text-white",
        outline:
          "border-border text-foreground",
        success:
          "border-success-border bg-success-bg text-success-fg",
        warning:
          "border-warning-border bg-warning-bg text-warning-fg",
        danger:
          "border-danger-border bg-danger-bg text-danger-fg",
        info:
          "border-info-border bg-info-bg text-info-fg",
        accent:
          "border-purple-border bg-purple-bg text-purple-fg",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);
```

- [ ] **Step 3: Update card.tsx styling**

Update the Card component's base className:

**Padding ownership: children own padding, root owns shell only.** The current architecture has CardHeader/CardContent/CardFooter managing their own px-6 padding while the Card root only sets py-6. We keep this pattern — root provides the outer shell (border, radius, shadow, bg), children own interior spacing. This ensures section dividers (border-b on CardHeader) run edge-to-edge.

```tsx
// Card — root shell only, NO horizontal padding
"flex flex-col rounded-[12px] border border-border bg-card text-card-foreground shadow"

// CardHeader — owns its padding + bottom divider
"px-[20px] pt-[16px] pb-[12px] border-b border-border-faint"

// CardTitle
"text-card-title"

// CardDescription
"text-caption-light text-muted-foreground"

// CardContent — owns its padding
"px-[20px] py-[16px]"

// CardFooter
"flex items-center px-[20px] pb-[16px]"
```

- [ ] **Step 4: Verify in browser**

Run: `cd frontend && npm run dev`

Navigate to dashboard and any page with cards/buttons/badges. Verify:
- Buttons are blue (#0075de) with 4px radius
- Badges are pill-shaped (full round)
- Cards have 12px radius with subtle multi-layer shadow
- No visual breakage

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ui/button.tsx frontend/src/components/ui/badge.tsx frontend/src/components/ui/card.tsx
git commit -m "feat(ui): update button, badge, card to Notion visual style"
```

---

## Task 4: Base Components — Input, Textarea, Select, Table

**Files:**
- Modify: `frontend/src/components/ui/input.tsx`
- Modify: `frontend/src/components/ui/textarea.tsx`
- Modify: `frontend/src/components/ui/select.tsx`
- Modify: `frontend/src/components/ui/table.tsx`

- [ ] **Step 1: Update input.tsx**

Replace the input className:

```tsx
"flex h-[36px] w-full rounded-[4px] border border-[rgba(0,0,0,0.1)] bg-white px-[12px] py-[6px] text-body transition-colors file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-[rgba(0,0,0,0.95)] placeholder:text-[#a39e98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#097fe8]/30 focus-visible:border-[#097fe8] disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive"
```

- [ ] **Step 2: Update textarea.tsx**

Replace the textarea className:

```tsx
"field-sizing-content min-h-16 w-full rounded-[4px] border border-[rgba(0,0,0,0.1)] bg-white px-[12px] py-[8px] text-body placeholder:text-[#a39e98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#097fe8]/30 focus-visible:border-[#097fe8] disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-destructive"
```

- [ ] **Step 3: Update select.tsx trigger and content**

In `SelectTrigger`, update the base className:

```tsx
"flex h-[36px] w-full items-center justify-between gap-2 rounded-[4px] border border-[rgba(0,0,0,0.1)] bg-white px-[12px] py-[6px] text-body whitespace-nowrap shadow-sm placeholder:text-[#a39e98] focus:outline-none focus:ring-2 focus:ring-[#097fe8]/30 disabled:cursor-not-allowed disabled:opacity-50 [&>span]:line-clamp-1"
```

In `SelectContent`, update:

```tsx
"relative z-50 max-h-96 min-w-[8rem] overflow-hidden rounded-[8px] border border-[rgba(0,0,0,0.1)] bg-white text-[rgba(0,0,0,0.95)] shadow"
```

In `SelectItem`, update:

```tsx
"relative flex w-full cursor-default items-center gap-2 rounded-[4px] py-[8px] px-[12px] text-caption-light outline-none select-none hover:bg-[#f6f5f4] focus:bg-[#f6f5f4] data-[disabled]:pointer-events-none data-[disabled]:opacity-50"
```

- [ ] **Step 4: Update table.tsx**

In `TableHeader`, update:
```tsx
"[&_tr]:border-b [&_tr]:border-[rgba(0,0,0,0.1)]"
```

In `TableHead`, update:
```tsx
"h-[48px] px-[16px] text-left align-middle text-[13px] font-semibold text-[#615d59] [&:has([role=checkbox])]:pr-0 [&>[role=checkbox]]:translate-y-[2px]"
```

In `TableRow`, update:
```tsx
"border-b border-[rgba(0,0,0,0.06)] transition-colors hover:bg-[#f6f5f4] data-[state=selected]:bg-[#f6f5f4]"
```

In `TableCell`, update:
```tsx
"h-[48px] px-[16px] py-[12px] align-middle text-body [&:has([role=checkbox])]:pr-0 [&>[role=checkbox]]:translate-y-[2px]"
```

Remove any `bg-muted/25` or `bg-muted/50` from `TableHeader`.

- [ ] **Step 5: Verify in browser**

Open a page with tables (e.g. `/reviews`). Verify:
- Table headers have no background, just bottom whisper border
- Table header text is 13px semi-bold warm gray
- Rows are 48px height with ultra-light dividers
- Row hover shows warm white (#f6f5f4) background
- Inputs have 4px radius with whisper borders

- [ ] **Step 6: Commit**

```bash
git add frontend/src/components/ui/input.tsx frontend/src/components/ui/textarea.tsx frontend/src/components/ui/select.tsx frontend/src/components/ui/table.tsx
git commit -m "feat(ui): update input, textarea, select, table to Notion style"
```

---

## Task 5: Base Components — Dialog, Sheet, Dropdown, Popover, Tabs

**Files:**
- Modify: `frontend/src/components/ui/dialog.tsx`
- Modify: `frontend/src/components/ui/sheet.tsx`
- Modify: `frontend/src/components/ui/dropdown-menu.tsx`
- Modify: `frontend/src/components/ui/popover.tsx`
- Modify: `frontend/src/components/ui/tabs.tsx`

- [ ] **Step 1: Update dialog.tsx**

`DialogOverlay`:
```tsx
"fixed inset-0 z-50 bg-black/30 ..."
```
(Change `bg-black/50` to `bg-black/30`)

`DialogContent`:
```tsx
"... rounded-[12px] border border-[rgba(0,0,0,0.1)] bg-white shadow-lg ..."
```

- [ ] **Step 2: Update sheet.tsx**

Update `SheetContent` base styling — change `rounded-xs` to nothing (sheets are edge-flush), and add:
```tsx
"shadow-lg border-[rgba(0,0,0,0.1)]"
```

Update `SheetOverlay`:
```tsx
"bg-black/30"
```
(Change from `bg-black/50`)

- [ ] **Step 3: Update dropdown-menu.tsx**

`DropdownMenuContent`:
```tsx
"... rounded-[8px] border border-[rgba(0,0,0,0.1)] bg-white shadow ..."
```

`DropdownMenuItem`:
```tsx
"... rounded-[4px] px-[12px] py-[8px] text-caption-light outline-none hover:bg-[#f6f5f4] focus:bg-[#f6f5f4] ..."
```

Remove any hardcoded OKLCH color values — replace with token-based colors.

- [ ] **Step 4: Update popover.tsx**

`PopoverContent`:
```tsx
"... rounded-[8px] border border-[rgba(0,0,0,0.1)] bg-white p-[16px] shadow outline-none ..."
```

- [ ] **Step 5: Update tabs.tsx**

Replace the tab container and trigger styles for bottom-line variant:

`TabsList`:
```tsx
"inline-flex items-center gap-[4px] border-b border-[rgba(0,0,0,0.1)] bg-transparent"
```

`TabsTrigger`:
```tsx
"inline-flex items-center justify-center whitespace-nowrap px-[12px] py-[8px] text-caption text-[#615d59] font-medium transition-colors hover:text-[rgba(0,0,0,0.95)] focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50 data-[state=active]:text-[rgba(0,0,0,0.95)] data-[state=active]:font-semibold data-[state=active]:border-b-2 data-[state=active]:border-[#0075de] data-[state=active]:shadow-none -mb-px"
```

- [ ] **Step 6: Verify in browser**

Open a page with dialogs (try creating a new review), dropdowns (sidebar user menu), tabs (review detail page). Verify:
- Dialogs have 12px radius, 30% overlay
- Dropdowns have 8px radius, warm white hover
- Tabs use bottom-line style with blue indicator
- No OKLCH color artifacts remain

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/ui/dialog.tsx frontend/src/components/ui/sheet.tsx frontend/src/components/ui/dropdown-menu.tsx frontend/src/components/ui/popover.tsx frontend/src/components/ui/tabs.tsx
git commit -m "feat(ui): update dialog, sheet, dropdown, popover, tabs to Notion style"
```

---

## Task 6: Base Components — Remaining UI Primitives

**Files:**
- Modify: `frontend/src/components/ui/alert.tsx`
- Modify: `frontend/src/components/ui/alert-dialog.tsx`
- Modify: `frontend/src/components/ui/checkbox.tsx`
- Modify: `frontend/src/components/ui/radio-group.tsx`
- Modify: `frontend/src/components/ui/switch.tsx`
- Modify: `frontend/src/components/ui/tooltip.tsx`
- Modify: `frontend/src/components/ui/separator.tsx`
- Modify: `frontend/src/components/ui/skeleton.tsx`
- Modify: `frontend/src/components/ui/scroll-area.tsx`
- Modify: `frontend/src/components/ui/command.tsx`
- Modify: `frontend/src/components/ui/sonner.tsx`
- Modify: `frontend/src/components/ui/slider.tsx`
- Modify: `frontend/src/components/ui/label.tsx`
- Modify: `frontend/src/components/ui/avatar.tsx`
- Modify: `frontend/src/components/ui/multi-select.tsx`
- Modify: `frontend/src/components/ui/data-table-pagination.tsx`
- Modify: `frontend/src/components/ui/form.tsx`

Apply Notion visual patterns to all remaining UI primitives. The pattern for each:

**General rules for all components:**
- Replace `rounded-md` / `rounded-lg` / `rounded-[6px]` with appropriate Notion radius: `rounded-[4px]` for controls, `rounded-[8px]` for containers, `rounded-[12px]` for cards
- Replace `shadow-xs` references with `shadow-sm` (since we removed `--shadow-xs`)
- Replace `bg-primary` → stays as-is (token now resolves to Notion Blue)
- Replace `ring-ring/50` → `ring-[#097fe8]/30`
- Replace any teal-specific hardcoded colors with token references
- Replace `bg-black/50` overlays → `bg-black/30`

- [ ] **Step 1: Update alert.tsx and alert-dialog.tsx**

`Alert`: Change `rounded-lg` to `rounded-[8px]`. Ensure border uses border token.

`AlertDialog`: Same overlay/content pattern as dialog.tsx — `bg-black/30` overlay, `rounded-[12px]` content, `shadow-lg`.

- [ ] **Step 2: Update checkbox, radio-group, switch**

`Checkbox`: Change `rounded-[4px]` — keep as-is (already correct). Update focus ring to `ring-[#097fe8]/30`. Remove `shadow-xs`.

`RadioGroup` items: Keep `rounded-full`. Update focus ring to `ring-[#097fe8]/30`. Remove `shadow-xs`.

`Switch`: Update focus ring. Keep `rounded-full`. Replace `shadow-xs`.

- [ ] **Step 3: Update tooltip, separator, skeleton, scroll-area**

`Tooltip`: Change `bg-primary` to `bg-[#31302e]` (warm dark, more Notion-like for tooltip). Keep `text-primary-foreground`. Change `rounded-md` to `rounded-[4px]`.

`Separator`: Keep `bg-border` (token now resolves to whisper). No change needed.

`Skeleton`: Change `bg-accent` to `bg-[#f6f5f4]` (warm white pulse). Keep `animate-pulse`. Change `rounded-md` to `rounded-[8px]`.

`ScrollArea`: Update scrollbar thumb styling to match the globals.css scrollbar changes. Change `rounded-full` to keep. Update `ring-ring/50` to `ring-[#097fe8]/30`.

- [ ] **Step 4: Update command, sonner, slider**

`Command` (cmdk): Update `rounded-md` to `rounded-[8px]` on outer container. Update item styling to match dropdown items: `rounded-[4px]` items with `hover:bg-[#f6f5f4]`.

`Sonner`: Update CSS variables for theme to use Notion colors — `--normal-bg: #ffffff`, `--normal-border: rgba(0,0,0,0.1)`, `--normal-text: rgba(0,0,0,0.95)`.

`Slider`: Update `bg-primary` (auto-resolved via token), `bg-primary/20` to `bg-[rgba(0,117,222,0.2)]`.

- [ ] **Step 5: Update avatar, multi-select, data-table-pagination, form, label**

`Avatar`: Keep `rounded-full`. Change `bg-muted` — auto-resolved.

`MultiSelect`: Change `rounded-[4px]` border chip to use `border-[#0075de]` instead of `border-primary` if needed. Update hover states.

`DataTablePagination`: Update button references — buttons auto-resolved via token changes. Ensure `text-muted-foreground` is used for labels.

`Form`: Text colors auto-resolved via tokens. No visual changes needed.

`Label`: No visual changes needed — `text-sm font-medium` is fine.

- [ ] **Step 6: Verify in browser**

Navigate through multiple pages to spot-check: checkboxes on forms, tooltips on hover, command palette (Cmd+K if wired), toast notifications, skeleton loading states. Look for any remaining teal color or old radius patterns.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/components/ui/
git commit -m "feat(ui): update all remaining UI primitives to Notion style"
```

---

## Task 7: Layout Shell — Sidebar

**Files:**
- Modify: `frontend/src/components/ui/sidebar.tsx`
- Modify: `frontend/src/components/layout/app-sidebar.tsx`
- Modify: `frontend/src/components/layout/nav-group.tsx`

- [ ] **Step 1: Update sidebar.tsx dimensions and base styling**

Find `SIDEBAR_WIDTH` and `SIDEBAR_WIDTH_ICON` constants. Update:
```ts
const SIDEBAR_WIDTH = "240px"    // was "16rem" (224px at 14px root)
const SIDEBAR_WIDTH_ICON = "48px" // was "3rem" (42px at 14px root)
```

Update `SIDEBAR_WIDTH_MOBILE` to `"288px"` (keep similar).

Update the `SidebarMenuButton` CVA variants — change active/hover states:
- Hover: `hover:bg-[rgba(0,0,0,0.04)]`
- Active: `data-[active=true]:bg-[rgba(0,0,0,0.06)] data-[active=true]:font-semibold data-[active=true]:text-[rgba(0,0,0,0.95)]`

Add a left border indicator for active items:
```tsx
"data-[active=true]:border-l-2 data-[active=true]:border-l-[#0075de]"
```

- [ ] **Step 2: Update app-sidebar.tsx**

Logo area: Replace the 8x8 primary-bg block with a simpler icon + text:
```tsx
<div className="flex items-center gap-2 px-2 py-1.5">
  <div className="flex size-7 items-center justify-center rounded-[4px] bg-[#0075de] text-white text-badge font-bold">
    M
  </div>
  <span className="text-nav text-[rgba(0,0,0,0.95)] group-data-[collapsible=icon]:hidden">
    MedAI OS
  </span>
</div>
```

User footer area: Simplify — remove role text, remove chevron, keep avatar + name:
```tsx
<div className="flex items-center gap-2 px-2">
  <Avatar className="size-7 rounded-full">...</Avatar>
  <span className="text-caption text-[rgba(0,0,0,0.65)] truncate group-data-[collapsible=icon]:hidden">
    {user.display_name}
  </span>
</div>
```

- [ ] **Step 3: Update nav-group.tsx**

Group label styling:
```tsx
"text-badge uppercase tracking-[0.5px] text-[#a39e98] px-2"
```

Menu item text:
```tsx
"text-caption text-[rgba(0,0,0,0.65)]"
```

Active menu item text:
```tsx
"text-[rgba(0,0,0,0.95)] font-semibold"
```

- [ ] **Step 4: Verify sidebar in browser**

Open http://127.0.0.1:3000. Verify:
- Sidebar background is warm white (#f6f5f4)
- Active item has left blue indicator + bold text
- Hover shows subtle warm highlight
- Group labels are uppercase warm gray
- Logo area is compact
- Sidebar width is 240px expanded
- Collapse to icon mode still works

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/ui/sidebar.tsx frontend/src/components/layout/app-sidebar.tsx frontend/src/components/layout/nav-group.tsx
git commit -m "feat(ui): redesign sidebar to Notion warm-white style with blue active indicator"
```

---

## Task 8: Layout Shell — Header and Main

**Files:**
- Modify: `frontend/src/components/layout/header.tsx`
- Modify: `frontend/src/components/layout/main.tsx`
- Modify: `frontend/src/components/shared/PageSectionCard.tsx`
- Modify: `frontend/src/components/shared/EmptyState.tsx`
- Modify: `frontend/src/components/shared/ListToolbar.tsx`
- Modify: `frontend/src/components/shared/SectionSkeleton.tsx`

- [ ] **Step 1: Update header.tsx**

Unify height to 48px:
```tsx
"flex h-[48px] shrink-0 items-center gap-2 border-b border-[rgba(0,0,0,0.06)] bg-white transition-[width,height] ease-linear"
```

Remove the `ThemeSwitch` component and its import (light-mode only). Remove the vertical separator between trigger and breadcrumbs if present.

Update breadcrumb text styling to `text-caption text-[#615d59]`. Current page breadcrumb: `text-[rgba(0,0,0,0.95)]`.

- [ ] **Step 2: Update main.tsx**

Update padding:
```tsx
"p-[24px_24px_24px_24px]"
```

Or use Tailwind shorthand with arbitrary values:
```tsx
"px-[24px] py-[20px]"
```

Keep `overflow-auto` and flex behavior.

- [ ] **Step 3: Update PageSectionCard.tsx**

Since Card component is already updated, this mostly inherits. Update:
- Card header border: `border-b border-[rgba(0,0,0,0.06)]`
- Content padding: `px-[20px]`
- Remove `gap-0` override if the Card gap is now correct

- [ ] **Step 4: Update EmptyState.tsx**

Remove dashed border and background:
```tsx
// Old: "rounded-[6px] border border-dashed border-border bg-muted/20 px-6 py-12"
// New:
"flex flex-col items-center justify-center gap-3 px-[24px] py-[48px]"
```

Icon: `text-[#a39e98]` at 40px size.
Title: `text-body font-semibold text-[rgba(0,0,0,0.95)]`.
Description: `text-caption-light text-[#615d59] max-w-[36ch] text-center`.

- [ ] **Step 5: Update ListToolbar.tsx**

```tsx
"flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between border-b border-[rgba(0,0,0,0.06)] px-[20px] py-[16px]"
```

- [ ] **Step 6: Update SectionSkeleton.tsx**

Update skeleton items to use `bg-[#f6f5f4]` and `rounded-[8px]`.

- [ ] **Step 7: Verify in browser**

Navigate across multiple pages. Verify:
- Header is 48px, clean white with ultra-light bottom border
- Content area has proper 24px/20px padding
- Empty states are clean centered without dashed borders
- Section cards inherit correct card styling
- No theme switch visible

- [ ] **Step 8: Commit**

```bash
git add frontend/src/components/layout/header.tsx frontend/src/components/layout/main.tsx frontend/src/components/shared/
git commit -m "feat(ui): update header, main, shared components to Notion layout"
```

---

## Task 9: Dashboard Page

**Files:**
- Modify: `frontend/src/app/page.tsx`

- [ ] **Step 1: Remove gradient hero section**

The current dashboard has a large hero card with `bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.16),transparent_42%)...]` and decorative circles. Replace the entire hero section with a minimal welcome line:

```tsx
<div className="flex items-center justify-between">
  <div>
    <h1 className="text-section-heading text-[rgba(0,0,0,0.95)]">
      欢迎回来{user?.display_name ? `，${user.display_name}` : ""}
    </h1>
    <p className="text-caption-light text-[#615d59] mt-1">
      {new Date().toLocaleDateString("zh-CN", { weekday: "long", year: "numeric", month: "long", day: "numeric" })}
    </p>
  </div>
  {/* Keep any action buttons here */}
</div>
```

- [ ] **Step 2: Redesign quick links grid**

Replace the current quicklink cards with Notion-style cards:

```tsx
<div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-[16px]">
  {quickLinks.map((link) => (
    <Link key={link.href} href={link.href}>
      <div className="group rounded-[12px] border border-[rgba(0,0,0,0.1)] bg-white p-[16px] shadow-sm hover:shadow transition-shadow min-h-[120px] flex flex-col justify-between">
        <div className="flex size-[40px] items-center justify-center rounded-[8px] bg-[#f6f5f4] text-[#615d59]">
          <link.icon className="size-5" />
        </div>
        <div className="mt-[12px]">
          <div className="text-caption font-semibold text-[rgba(0,0,0,0.95)]">{link.title}</div>
          <div className="text-badge text-[#a39e98] mt-[2px]">{link.description}</div>
        </div>
      </div>
    </Link>
  ))}
</div>
```

- [ ] **Step 3: Redesign recent tasks list**

Replace the current task list items with cleaner row styling:

```tsx
<div className="divide-y divide-[rgba(0,0,0,0.06)]">
  {recentTasks.map((task) => (
    <Link key={task.id} href={`/reviews/${task.run_id}`}>
      <div className="flex items-center gap-[12px] px-[20px] py-[12px] hover:bg-[#f6f5f4] transition-colors">
        <div className="flex-1 min-w-0">
          <div className="text-caption font-medium text-[rgba(0,0,0,0.95)] truncate">{task.case_name}</div>
          <div className="text-badge text-[#a39e98] mt-[2px]">{task.created_at_display}</div>
        </div>
        <Badge variant={statusVariant}>{statusLabel}</Badge>
      </div>
    </Link>
  ))}
</div>
```

- [ ] **Step 4: Clean up hardcoded values in this file**

Search the file for remaining `bg-[`, `text-[`, `rounded-[`, `border-[` values that reference old teal colors (rgba(15,118,110,...)) and replace with Notion palette values. Remove all decorative gradient circles and absolute-positioned decorative elements.

- [ ] **Step 5: Update page grid layout**

Change the grid to a simpler single-column layout since the hero is now minimal:

```tsx
<Main className="mx-auto max-w-[1400px] flex flex-col gap-[20px]">
  {/* Welcome line */}
  {/* Quick links */}
  {/* Recent tasks section */}
  {/* Admin tools section (if admin) */}
</Main>
```

- [ ] **Step 6: Verify in browser**

Open http://127.0.0.1:3000. Verify:
- No gradient hero — clean welcome line
- Quick links are Notion-style cards with warm icon backgrounds
- Recent tasks list is clean with subtle dividers
- No teal color remnants
- Admin section cards follow same Notion pattern

- [ ] **Step 7: Commit**

```bash
git add frontend/src/app/page.tsx
git commit -m "feat(ui): redesign dashboard to Notion minimal style"
```

---

## Task 10: Reviews List Page

**Files:**
- Modify: `frontend/src/app/(reviewer)/reviews/page.tsx`

- [ ] **Step 1: Update filter toolbar styling**

Replace hardcoded colors and spacing in the filter section. Ensure all inputs use the updated Input component. Update filter buttons to use Notion button variants. Replace any `bg-muted/25` or `bg-muted/20` backgrounds.

- [ ] **Step 2: Update table styling**

The Table component is already updated, but page-level table wrappers may have custom classes:
- Remove `bg-muted/25` from table header wrapper
- Update sort icons to use `text-[#a39e98]` / `text-[rgba(0,0,0,0.95)]`
- Update the status badges — they should now be pill-shaped (auto-inherited from badge.tsx)
- Update action dropdown triggers — ensure hover uses `bg-[rgba(0,0,0,0.04)]`

- [ ] **Step 3: Update pagination styling**

Pagination buttons should inherit from the updated button component. Verify `text-[#615d59]` for page info text.

- [ ] **Step 4: Clean up all hardcoded values**

Search this file for `bg-[`, `border-[`, `text-[`, `rounded-[` and update:
- `bg-muted/20` → `bg-[#f6f5f4]` or remove
- `border-border/80` → `border-[rgba(0,0,0,0.06)]`
- `hover:bg-muted/20` → `hover:bg-[#f6f5f4]`
- Any teal references → Notion Blue references

- [ ] **Step 5: Verify in browser**

Open http://127.0.0.1:3000/reviews. Verify:
- Filter bar is compact with whisper-bordered inputs
- Table has no header background
- Row hover is warm white
- Status badges are pill-shaped
- Pagination is clean
- Empty state (if no reviews) uses new empty state style

- [ ] **Step 6: Commit**

```bash
git add frontend/src/app/(reviewer)/reviews/page.tsx
git commit -m "feat(ui): redesign reviews list page to Notion style"
```

---

## Task 11: List Pages — Skills, KB, Users, Audits

**Files:**
- Modify: `frontend/src/app/(admin)/skills/page.tsx`
- Modify: `frontend/src/app/(admin)/kb/page.tsx`
- Modify: `frontend/src/app/(admin)/users/page.tsx`
- Modify: `frontend/src/app/(admin)/audits/page.tsx`
- Modify: `frontend/src/app/(reviewer)/scheduled-tasks/page.tsx`
- Modify: `frontend/src/app/(reviewer)/general-tasks/page.tsx`

Apply the same table page pattern from Task 10:
- Table header: transparent bg, whisper bottom border, 13px/600 warm gray text
- Table rows: 48px, whisper dividers, warm white hover
- Filter toolbars: compact, whisper borders
- Status badges: pill-shaped
- Replace all old teal-accent references
- Replace `bg-muted/*` patterns with `bg-[#f6f5f4]`
- Replace `border-border/80` with `border-[rgba(0,0,0,0.06)]`
- Replace `hover:bg-surface-hover` with `hover:bg-[#f6f5f4]`

- [ ] **Step 1: Update skills page**
- [ ] **Step 2: Update KB page**
- [ ] **Step 3: Update users page**
- [ ] **Step 4: Update audits page**
- [ ] **Step 5: Update scheduled-tasks page**
- [ ] **Step 6: Update general-tasks page**

- [ ] **Step 7: Verify all list pages in browser**

Navigate to each page. Check table styling consistency, badge shapes, hover states, empty states.

- [ ] **Step 8: Commit**

```bash
git add frontend/src/app/(admin)/skills/page.tsx frontend/src/app/(admin)/kb/page.tsx frontend/src/app/(admin)/users/page.tsx frontend/src/app/(admin)/audits/page.tsx frontend/src/app/(reviewer)/scheduled-tasks/page.tsx frontend/src/app/(reviewer)/general-tasks/page.tsx
git commit -m "feat(ui): redesign all list/table pages to Notion style"
```

---

## Task 12: Marketplace and Library Pages

**Files:**
- Modify: `frontend/src/app/(reviewer)/market/page.tsx`
- Modify: `frontend/src/app/my-skills/page.tsx`
- Modify: `frontend/src/app/(admin)/admin-market/page.tsx`
- Modify: `frontend/src/app/(admin)/library/page.tsx`
- Modify: `frontend/src/components/library/FileDetailPanel.tsx`
- Modify: `frontend/src/components/library/UploadDialog.tsx`
- Modify: `frontend/src/components/library/FolderTree.tsx`
- Modify: `frontend/src/components/library/FileTable.tsx`

These pages use card grids rather than tables. Apply Notion card pattern:
- Cards: 12px radius, whisper border, 4-layer shadow, hover shadow intensification
- Card titles: `text-card-title` or `text-caption font-semibold`
- Card descriptions: `text-caption-light text-[#615d59]`
- Grid gaps: `gap-[16px]`
- Replace `group hover:shadow-md` with `group hover:shadow`
- Replace `rounded-[8px]` with `rounded-[12px]`
- Replace teal accents with Notion Blue

- [ ] **Step 1: Update market page**
- [ ] **Step 2: Update my-skills page**
- [ ] **Step 3: Update admin-market page**
- [ ] **Step 4: Update library page and components**

- [ ] **Step 5: Verify in browser**

Check card grids, hover effects, badge styling on skill cards. Verify library file table and detail panel.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/app/(reviewer)/market/page.tsx frontend/src/app/my-skills/page.tsx frontend/src/app/(admin)/admin-market/page.tsx frontend/src/app/(admin)/library/page.tsx frontend/src/components/library/
git commit -m "feat(ui): redesign marketplace and library pages to Notion card style"
```

---

## Task 13: Complex Surface — Chat

**Files:**
- Modify: `frontend/src/components/chat/ChatView.tsx`
- Modify: `frontend/src/components/chat/ChatInputArea.tsx`
- Modify: `frontend/src/components/chat/ArtifactCard.tsx`
- Modify: `frontend/src/components/chat/ArtifactPanel.tsx`
- Modify: `frontend/src/components/chat/CodeArtifact.tsx`
- Modify: `frontend/src/components/chat/RunHistoryDrawer.tsx`
- Modify: `frontend/src/components/chat/SkillContextBadge.tsx`
- Modify: `frontend/src/components/chat/RunProgress.tsx`
- Modify: `frontend/src/components/chat/MarkdownRenderer.tsx`
- Modify: `frontend/src/components/chat/ReferencedFileChips.tsx`
- Modify: `frontend/src/components/chat/SessionFilesPanel.tsx`
- Modify: `frontend/src/app/(reviewer)/chat/layout.tsx`
- Modify: `frontend/src/app/(reviewer)/chat/page.tsx`
- Modify: `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

The chat system has the heaviest bespoke styling. Key changes:

- [ ] **Step 1: Remove teal gradient backgrounds in ChatView.tsx**

Replace the radial-gradient background:
```
bg-[radial-gradient(circle_at_top,rgba(15,118,110,0.08),transparent_26%),...]
```
with a clean white background: `bg-white`

- [ ] **Step 2: Update ChatInputArea.tsx gradient**

Remove the linear-gradient background. Replace with `bg-white` or `bg-[#f6f5f4]` for the input area container.

- [ ] **Step 3: Update chat message bubbles styling**

User messages: `bg-[#f6f5f4] rounded-[12px]`
Assistant messages: `bg-white` with optional whisper border
Code blocks within messages: keep existing shiki themes but update container to `rounded-[8px] border border-[rgba(0,0,0,0.1)]`

- [ ] **Step 4: Update ArtifactCard and ArtifactPanel**

Cards: `rounded-[12px] border border-[rgba(0,0,0,0.1)] shadow-sm`
Panel: Clean white background, whisper border on the left edge

- [ ] **Step 5: Update chat sidebar (layout.tsx)**

Session list sidebar: `bg-[#f6f5f4]` background, whisper right border. Active session: `bg-[rgba(0,0,0,0.06)]` with left blue indicator.

- [ ] **Step 6: Update SkillContextBadge, RunProgress, RunHistoryDrawer**

Badges: pill-shaped, use updated badge component.
Progress indicators: replace teal with Notion Blue.
Drawer: follow Sheet component styling (already updated).

- [ ] **Step 7: Clean up all hardcoded teal references**

Search all chat/ files for `rgba(15,118,110` and `0f766e` and `teal` and replace with Notion palette equivalents.

- [ ] **Step 8: Verify in browser**

Open a chat session. Send a message, check code blocks, artifact rendering, sidebar navigation, file chips. Verify no teal remnants.

- [ ] **Step 9: Commit**

```bash
git add frontend/src/components/chat/ frontend/src/app/(reviewer)/chat/
git commit -m "feat(ui): redesign chat interface to Notion style"
```

---

## Task 14: Complex Surface — Skill Editor

**Files:**
- Modify: `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- Modify: `frontend/src/components/skill-editor/EditorHeader.tsx`
- Modify: `frontend/src/components/skill-editor/PlatformAuthoringPanel.tsx`
- Modify: `frontend/src/components/skill-editor/SkillResourcePanel.tsx`
- Modify: `frontend/src/components/skill-editor/InlineSkillEditor.tsx`
- Modify: `frontend/src/components/skill-editor/PromptEditor.tsx`
- Modify: `frontend/src/components/skill-editor/SchemaEditor.tsx`
- Modify: `frontend/src/components/skill-editor/TestRunner.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowStepCard.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowToolbar.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowNodePanel.tsx`
- Modify: `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeInspector.tsx`

- [ ] **Step 1: Remove blue radial gradients in SkillEditorPage**

Replace `bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.12),transparent_36%),...]` with `bg-white`.

- [ ] **Step 2: Update card patterns (rounded-[28px] → rounded-[12px])**

Search for `rounded-[28px]` throughout skill-editor/ and replace with `rounded-[12px]`. Update associated `border-border/70` to `border-[rgba(0,0,0,0.1)]`.

- [ ] **Step 3: Update PlatformAuthoringPanel**

This is the largest file (1667 lines). Focus on:
- Replace gradient backgrounds
- Update all `text-[8px]`/`text-[9px]`/`text-[10px]`/`text-[11px]` to use `text-badge` (12px) or keep as micro labels with updated colors
- Update border and shadow patterns

- [ ] **Step 4: Update WorkflowCanvas and workflow components**

- Replace `rounded-[24px]` with `rounded-[12px]`
- Update node card styling to use Notion card pattern
- Replace teal accent colors in node type indicators with Notion Blue or semantic colors
- Update toolbar styling to match header pattern

- [ ] **Step 5: Update PromptEditor (CodeMirror wrapper)**

This component wraps CodeMirror and owns its own border-radius, border-color, and editor theme. Update:
- Container: `rounded-[8px] border border-border overflow-hidden`
- Editor theme: ensure background is `#ffffff`, selection color uses warm tint
- Focus state: `ring-2 ring-ring/30`

This file is used by SkillEditorPage, InlineSkillEditor, and the skill-studio prompt route — missing it would leave obvious old styling inside the editor.

- [ ] **Step 6: Update EditorHeader and remaining components**

Header: Follow the same header pattern (48px, whisper border, white bg).
SchemaEditor: Update code area borders and backgrounds.
TestRunner: Update result card styling.

- [ ] **Step 7: Verify in browser**

Open skill editor at `/skill-studio`. Create or edit a skill. Check:
- No blue/teal gradient backgrounds
- Card styling is consistent Notion pattern
- Workflow canvas nodes have updated styling
- PromptEditor (CodeMirror) has updated borders and focus state
- Editor panels have clean borders

- [ ] **Step 8: Commit**

```bash
git add frontend/src/components/skill-editor/ frontend/src/app/(admin)/skill-studio/
git commit -m "feat(ui): redesign skill editor and workflow canvas to Notion style"
```

---

## Task 15: Complex Surface — Skill Run

**Files:**
- Modify: `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- Modify: `frontend/src/components/skill-run/SkillWorkspacePage.tsx`
- Modify: `frontend/src/components/skill-run/SkillRunPanel.tsx`
- Modify: `frontend/src/components/skill-run/SkillRunBar.tsx`
- Modify: `frontend/src/components/skill-run/PinnedSkillInputPanel.tsx`
- Modify: `frontend/src/components/skill-run/StructuredInputBar.tsx`

- [ ] **Step 1: Remove gradient backgrounds**

UnifiedSkillRunPage.tsx: Replace `bg-[radial-gradient(circle_at_top_left,rgba(14,165,233,0.12),transparent_36%),...]` with `bg-white`.

SkillWorkspacePage.tsx: Replace `bg-[radial-gradient(circle_at_top_left,rgba(16,185,129,0.12),transparent_36%),...]` with `bg-white`.

- [ ] **Step 2: Update card patterns**

Replace `rounded-[28px]` with `rounded-[12px]`. Update borders and shadows.

- [ ] **Step 3: Update run panels and bars**

Input panel: Notion-style card with whisper borders.
Run bar: Clean white bar with whisper top border.
Skeleton states: Update `h-[420px]` and similar to use `bg-[#f6f5f4]` and `rounded-[12px]`.

- [ ] **Step 4: Verify in browser**

Navigate to `/skill-run/[any-skill-id]`. Check run interface styling.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/components/skill-run/
git commit -m "feat(ui): redesign skill run interface to Notion style"
```

---

## Task 16: Detail Pages — Reviews, Settings, Admin

**Files:**
- Modify: `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
- Modify: `frontend/src/app/(reviewer)/reviews/new/page.tsx`
- Modify: `frontend/src/app/(reviewer)/reviews/batch/page.tsx`
- Modify: `frontend/src/app/settings/page.tsx`
- Modify: `frontend/src/app/login/page.tsx`
- Modify: `frontend/src/app/(admin)/admin-settings/page.tsx`
- Modify: `frontend/src/app/(admin)/sandbox-settings/page.tsx`
- Modify: `frontend/src/app/(admin)/nanobot-config/page.tsx`
- Modify: `frontend/src/app/(admin)/platform-config/page.tsx`
- Modify: `frontend/src/app/(admin)/departments/page.tsx`
- Modify: `frontend/src/app/(admin)/releases/page.tsx`
- Modify: `frontend/src/app/(admin)/kb-submissions/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-packages/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-packages/[packageId]/page.tsx`
- Modify: `frontend/src/app/(reviewer)/writing/page.tsx`
- Modify: `frontend/src/components/review-detail/PlatformContextSection.tsx`
- Modify: `frontend/src/components/kb/KbPreviewDrawer.tsx`
- Modify: `frontend/src/components/scheduled-tasks/TaskDialog.tsx`
- Modify: `frontend/src/components/reasoning-unit/ReasoningUnitCard.tsx`

Apply Notion patterns per page type:

**Form pages** (reviews/new, settings, admin-settings, sandbox-settings, nanobot-config, platform-config):
- Section cards: `rounded-[12px]`, whisper borders, compact padding
- Form labels: `text-caption font-semibold`
- Input groups: `gap-[16px]`
- Section dividers: `border-[rgba(0,0,0,0.06)]`

**Detail pages** (reviews/[runId], scheduled-tasks/[taskId]):
- Tab content areas: Clean white, whisper borders
- Data display: label/value pairs with warm gray labels
- Status indicators: pill badges

**Login page**:
- Card: `rounded-[12px]` with `shadow-lg`
- Brand accent: Notion Blue button
- Remove teal accent colors

**Reasoning unit cards**:
- Replace `TYPE_COLORS` hardcoded Tailwind classes with Notion-aligned colors
- Remove `dark:` variants (light-mode only)

- [ ] **Step 1: Update review detail page (1268 lines — largest)**
- [ ] **Step 2: Update review creation page**
- [ ] **Step 3: Update settings and admin config pages**
- [ ] **Step 4: Update login page**
- [ ] **Step 5: Update remaining admin pages (departments, releases, kb-submissions, packages)**
- [ ] **Step 6: Update feature components (review-detail, kb, scheduled-tasks, reasoning-unit)**
- [ ] **Step 7: Update writing page**

- [ ] **Step 8: Verify all pages in browser**

Walk through every route manually:
- Login → Dashboard → Reviews → Review Detail → Create Review
- Chat → Skill Editor → Skill Run → Market → My Skills
- Settings → Admin pages (users, KB, audits, etc.)

- [ ] **Step 9: Commit**

```bash
git add frontend/src/app/ frontend/src/components/review-detail/ frontend/src/components/kb/ frontend/src/components/scheduled-tasks/ frontend/src/components/reasoning-unit/
git commit -m "feat(ui): redesign all detail, form, and admin pages to Notion style"
```

---

## Task 17: Remaining Pages + AI Elements

**Files:**
- Modify: `frontend/src/components/ai-elements/code-block.tsx`
- Modify: `frontend/src/components/ai-elements/artifact.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/eval/[skillId]/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/eval/[skillId]/benchmark/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/eval/[skillId]/iterations/[iterationId]/page.tsx`
- Modify: `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

- [ ] **Step 1: Update code-block.tsx and artifact.tsx**

Code block container: `rounded-[8px] border border-[rgba(0,0,0,0.1)] overflow-hidden`
Code header bar: `bg-[#f6f5f4] border-b border-[rgba(0,0,0,0.06)] px-[16px] py-[8px]`
Keep shiki syntax highlighting colors (they're theme-specific, not brand).

Artifact container: Same card pattern — `rounded-[12px] border border-[rgba(0,0,0,0.1)] shadow-sm`

- [ ] **Step 2: Update skill studio sub-pages**

Apply standard page patterns:
- Cards: 12px radius, whisper borders
- Replace gradient backgrounds
- Replace teal accents with Notion Blue

- [ ] **Step 3: Verify in browser**

Check code blocks in chat and skill run pages. Check skill studio sub-routes.

- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/ai-elements/ frontend/src/app/(admin)/skill-studio/
git commit -m "feat(ui): redesign code blocks, artifacts, and skill studio sub-pages"
```

---

## Task 18: Final Hardcoded Value Sweep

**Files:**
- All files under `frontend/src/`

- [ ] **Step 1: Search for remaining teal color references**

```bash
cd frontend && grep -rn "0f766e\|15,118,110\|0d9488\|14b8a6\|teal" src/ --include="*.tsx" --include="*.ts" --include="*.css"
```

Replace every instance with the corresponding Notion palette color.

- [ ] **Step 2: Search for remaining old radius patterns**

```bash
cd frontend && grep -rn "rounded-\[6px\]\|rounded-\[10px\]" src/ --include="*.tsx" --include="*.ts"
```

Replace `rounded-[6px]` with appropriate Notion radius (`rounded-[4px]`, `rounded-[8px]`, or `rounded-[12px]` depending on context).
Replace `rounded-[10px]` with `rounded-[12px]`.

- [ ] **Step 3: Search for remaining old shadow references**

```bash
cd frontend && grep -rn "shadow-xs\|shadow-\[0" src/ --include="*.tsx" --include="*.ts"
```

Replace `shadow-xs` with `shadow-sm`. Replace custom `shadow-[...]` with token-based shadows.

- [ ] **Step 4: Search for remaining opacity border patterns**

```bash
cd frontend && grep -rn "border-border/80\|border-border/50\|border-border/70" src/ --include="*.tsx" --include="*.ts"
```

Replace all with `border-[rgba(0,0,0,0.06)]` or `border-[rgba(0,0,0,0.1)]` depending on weight.

- [ ] **Step 5: Search for remaining muted background patterns**

```bash
cd frontend && grep -rn "bg-muted/20\|bg-muted/25\|bg-muted/30\|bg-muted/50" src/ --include="*.tsx" --include="*.ts"
```

Replace with `bg-[#f6f5f4]` or remove entirely depending on context.

- [ ] **Step 6: Verify full app in browser**

Do a complete walkthrough of every route. Check for visual inconsistencies, remaining old colors, broken layouts.

- [ ] **Step 7: Commit**

```bash
git add frontend/src/
git commit -m "feat(ui): final hardcoded value sweep — align all remaining values to Notion tokens"
```

---

## Task 19: Polish and Verification

- [ ] **Step 1: Cross-check against DESIGN.md spec**

Open `DESIGN.md` and compare each section against the implemented result:
- [ ] Color palette matches
- [ ] Typography scale matches
- [ ] Shadow system matches
- [ ] Border radius scale matches
- [ ] Button styles match
- [ ] Card styles match
- [ ] Table styles match
- [ ] Sidebar styling matches
- [ ] Header styling matches

- [ ] **Step 2: Check responsive behavior**

Resize browser window through breakpoints:
- [ ] Mobile (<400px): Single column, stacked layout works
- [ ] Tablet (768px): 2-column grids, sidebar collapses
- [ ] Desktop (1200px+): Full layout, 1400px max-width centered

- [ ] **Step 3: Check interactive states**

- [ ] Button hover/active/focus states
- [ ] Input focus ring is blue (#097fe8)
- [ ] Table row hover shows warm white
- [ ] Sidebar active item has blue left indicator
- [ ] Link hover shows underline
- [ ] Dialog overlay is 30% opacity

- [ ] **Step 4: Fix any issues found**

Address each inconsistency found in steps 1-3.

- [ ] **Step 5: Production build gate**

```bash
cd frontend && npm run build
```

Expected: Build completes with exit code 0. This catches TypeScript errors, Tailwind class scanning issues, and bundling regressions that `npm run dev` won't surface. **Do not proceed to final commit if the build fails.** Fix all build errors first.

- [ ] **Step 6: Final commit**

```bash
git add frontend/src/
git commit -m "feat(ui): polish — fix visual inconsistencies from cross-check"
```
