# 前端 UI 换肤方案：对齐 shadcn-admin 风格

## 目标

将现有前端从「暖陶土色 Ant Design 风格」改造为「shadcn-admin 冷灰蓝极简风格」，包括配色、布局、组件风格、暗色模式。

## 组件复用分析

shadcn-admin 仓库 (`satnaing/shadcn-admin`) 中的组件按可复用程度分三类：

### 可直接复制使用（无框架依赖）

这些组件只依赖 Radix UI + Tailwind + `cn()` 工具函数，不依赖 Vite 或 TanStack Router：

| 组件 | 来源路径 | 用途 |
|------|---------|------|
| **sidebar.tsx** | `src/components/ui/sidebar.tsx` | 可折叠侧边栏（核心组件） |
| **table.tsx** | `src/components/ui/table.tsx` | shadcn 风格表格 |
| **command.tsx** | `src/components/ui/command.tsx` | 全局搜索命令面板 |
| **sheet.tsx** | `src/components/ui/sheet.tsx` | 移动端抽屉 |
| **form.tsx** | `src/components/ui/form.tsx` | 表单组件 |
| **avatar.tsx** | `src/components/ui/avatar.tsx` | 头像 |
| **checkbox.tsx** | `src/components/ui/checkbox.tsx` | 复选框 |
| **radio-group.tsx** | `src/components/ui/radio-group.tsx` | 单选组 |
| **alert.tsx** | `src/components/ui/alert.tsx` | 警告提示 |
| **alert-dialog.tsx** | `src/components/ui/alert-dialog.tsx` | 确认对话框 |
| **sonner.tsx** | `src/components/ui/sonner.tsx` | Toast 通知 |
| **calendar.tsx** | `src/components/ui/calendar.tsx` | 日历 |
| **input-otp.tsx** | `src/components/ui/input-otp.tsx` | OTP 输入 |
| **theme.css** | `src/styles/theme.css` | 完整的亮色/暗色 CSS 变量 |
| **header.tsx** | `src/components/layout/header.tsx` | 页面顶栏（无路由依赖） |
| **main.tsx** | `src/components/layout/main.tsx` | 内容区容器（无依赖） |
| **data-table/*.tsx** | `src/components/data-table/` | 表格工具栏、分页、筛选 |

### 需小幅适配（改 1-2 行 import）

| 组件 | 需改动 | 说明 |
|------|--------|------|
| **nav-group.tsx** | `Link` 从 TanStack Router → Next.js `Link` | 导航分组 |
| **nav-user.tsx** | 同上 | 用户菜单 |
| **app-sidebar.tsx** | 路由 Link + 侧边栏数据结构 | 侧边栏主组件 |
| **theme-switch.tsx** | 将内部 API 调用适配为 `next-themes` 的 `useTheme()` | 主题切换按钮 |
| **theme-provider.tsx** | ❌ 不复制，直接用 `next-themes` 的 `ThemeProvider` 替代 | 主题上下文 |

### 不需要 / 不适用

| 组件 | 原因 |
|------|------|
| TanStack Router 相关 | 保持 Next.js App Router |
| Clerk 认证相关 | 保持现有鉴权 |
| `navigation-progress.tsx` | TanStack Router 专用 |
| `config-drawer.tsx` | 布局配置抽屉（可选） |

---

## 分阶段执行计划

### Phase 0：主题基础 + 组件批量导入（0.5 天）
> 导入 shadcn-admin 的主题和 UI 组件，替换配色

**从 shadcn-admin 直接复制：**
- `src/styles/theme.css` → 合并到 `globals.css`（CSS 变量，含亮色/暗色）
- 更新已有的 `components/ui/` 组件为 shadcn-admin 版本（button, badge, card, input, label, select, tabs, dialog, dropdown-menu, popover, scroll-area, separator, skeleton, switch, textarea, tooltip）
- 新增缺少的 UI 组件：`table.tsx`, `command.tsx`, `sheet.tsx`, `form.tsx`, `avatar.tsx`, `checkbox.tsx`, `radio-group.tsx`, `alert.tsx`, `alert-dialog.tsx`, `sonner.tsx`

**本地改动：**
- `tailwind.config.ts` — 色彩扩展对齐 shadcn 标准变量名
- `client-layout.tsx` — Ant Design Theme Token 同步为 slate 冷色调
- 全局搜索替换硬编码 `#ae5630` → CSS 变量引用（共 16 处，分布在 10 个文件）：
  - `client-layout.tsx`（6 处 Token 值，Phase 3 迁入 antd-provider 时一并处理）
  - `globals.css`（1 处 `--accent`）
  - UI 组件：`slider.tsx`（3 处）、`switch.tsx`（1 处）、`badge.tsx`（1 处）、`button.tsx`（1 处）
  - 页面：`chat/[sessionId]/page.tsx`（1 处 `bg-[#ae5630]`）、`skill-studio/ai-create/page.tsx`（1 处）
  - 业务组件：`InlineSkillEditor.tsx`（1 处）、`SkillEditorPage.tsx`（1 处）
- 替换 `components/library/UploadDialog.tsx` 中的 2 个 Ant 图标 → Lucide（`Upload`, `FolderOpen`），之后卸载 `@ant-design/icons`

**验收标准：** 整体配色从暖色调变为冷灰蓝调，所有页面可正常渲染。

---

### Phase 1：侧边栏改造（1.5 天）
> 直接使用 shadcn-admin 的 Sidebar 组件体系

**从 shadcn-admin 直接复制：**
- `src/components/ui/sidebar.tsx` → `components/ui/sidebar.tsx`（覆盖现有简版）
- `src/components/layout/app-sidebar.tsx` → `components/layout/app-sidebar.tsx`
- `src/components/layout/nav-group.tsx` → 适配 Next.js Link
- `src/components/layout/nav-user.tsx` → 适配
- `src/hooks/use-mobile.tsx` → `hooks/use-mobile.ts`

**本地适配：**
- `nav-group.tsx`：`import { Link } from '@tanstack/react-router'` → `import Link from 'next/link'`；`useLocation()` → `usePathname()`
- 创建 `sidebar-data.ts`：重新梳理现有菜单的权限逻辑并迁移。

  > ⚠️ **工作量注意**：shadcn-admin 的菜单数据结构（含 title / url / icon / isActive / 子菜单 / badge）
  > 与现有 `Sidebar.tsx` 里的实现方式不同。当前菜单分 admin 和 reviewer 两个路由组，
  > 含 feature flag 判断逻辑，不能简单填充，需要先梳理现有结构再迁移，预计占 0.5 天。
  > 另外，现有 Sidebar 所有图标均为手写内联 SVG，需全部替换为 Lucide React 图标。

- 根布局（`app/layout.tsx`）接入 `SidebarProvider`（Client Component），注意 App Router 的 `"use client"` 边界：`SidebarProvider` 必须是 Client Component，而 `layout.tsx` 是 Server Component，需要拆成独立的 `components/layout/sidebar-layout.tsx`（`"use client"`）再在 layout 中引用
- 删除旧的 `components/Sidebar.tsx`，同时清理 `globals.css` 中的 `.sidebar { }` 相关样式块，避免残留样式干扰

**验收标准：** 侧边栏可折叠（icon 模式），移动端抽屉模式，admin / reviewer 两组路由均正常高亮。

---

### Phase 2：页面布局骨架（0.5 天）
> 使用 shadcn-admin 的 Header + Main 组件统一所有页面

**从 shadcn-admin 直接复制：**
- `src/components/layout/header.tsx` → `components/layout/header.tsx`（极少改动：若选面包屑方案 A 需增加 breadcrumbs props 接口）
- `src/components/layout/main.tsx` → `components/layout/main.tsx`（零改动）

**本地改动：**
- 23 个页面文件：将 `<div className="page-container">` 替换为 `<Header>` + `<Main>`
- 统一页面标题样式：`<h1 className="text-2xl font-bold tracking-tight">`

**面包屑方案（执行前必须决策）：**

shadcn-admin 的 `header.tsx` 包含面包屑组件，数据来源有两种方式，选其一：

| 方案 | 实现方式 | 优点 | 缺点 |
|------|---------|------|------|
| **A. 每页手动传 props**（推荐） | `<Header breadcrumbs={[{label:"技能管理", href:"/skills"}]}/>` | 简单直接，无黑盒 | 23 个页面各写一次 |
| **B. 从 URL 自动生成** | 用 `usePathname()` + 路由映射表自动推导 | 零维护 | 动态路由（`/reviews/[runId]`）需特殊处理 |

> **建议选 A**：本项目有动态路由（review 详情页需显示 runId 对应的标题），URL 自动推导会在这类页面上失效，统一用手动 props 更可控。

**验收标准：** 所有页面顶部一致：侧边栏折叠按钮 | 面包屑 | 页面内容。

---

### Phase 3：暗色模式（0.5 天）
> 使用 next-themes 实现主题切换，避免 SSR 闪烁

**方案选择：** 使用 `next-themes` 库（专为 Next.js 设计，通过 script 注入避免 FOUC 闪烁），
不直接复制 shadcn-admin 的 theme-provider（它基于 cookie，针对 Vite CSR 设计）。

**从 shadcn-admin 复制：**
- `src/components/theme-switch.tsx` → `components/theme-switch.tsx`（适配 next-themes API）

**本地改动：**
- `npm install next-themes`
- 创建 `context/theme-provider.tsx`（纯 next-themes 封装）：
  ```tsx
  "use client"
  import { ThemeProvider } from "next-themes"
  export function AppThemeProvider({ children }: { children: React.ReactNode }) {
    return (
      <ThemeProvider attribute="class" defaultTheme="system" enableSystem>
        {children}
      </ThemeProvider>
    )
  }
  ```

- **将 `client-layout.tsx` 中的 `ConfigProvider` 拆出为独立的 `components/antd-provider.tsx`**

  > ⚠️ **原因**：`ConfigProvider` 需要调用 `useTheme()`（来自 next-themes）来感知当前亮/暗色，
  > 而 `useTheme()` 是 React hook，只能在 `"use client"` 组件里调用。
  > 原 `client-layout.tsx` 承担了多个职责，直接在里面加 hook 容易造成混乱，拆出来更清晰。

  ```tsx
  // components/antd-provider.tsx
  "use client"
  import { useTheme } from "next-themes"
  import { ConfigProvider, theme } from "antd"

  const lightTokens = {
    global: { colorPrimary: "#0f172a", colorBorder: "#e2e8f0", colorBgBase: "#ffffff" },
    table:  { headerBg: "#f1f5f9", headerColor: "#64748b", rowHoverBg: "#f8fafc", borderColor: "#e2e8f0" },
  }
  const darkTokens = {
    global: { colorPrimary: "#e2e8f0", colorBorder: "#1e293b", colorBgBase: "#020817",
              colorBgContainer: "#0f172a", colorBgElevated: "#1e293b" },
    table:  { headerBg: "#1e293b", headerColor: "#94a3b8", rowHoverBg: "#0f172a", borderColor: "#1e293b" },
  }

  export function AntdProvider({ children }: { children: React.ReactNode }) {
    const { resolvedTheme } = useTheme()
    const isDark = resolvedTheme === "dark"
    const t = isDark ? darkTokens : lightTokens
    return (
      <ConfigProvider theme={{
        algorithm: isDark ? theme.darkAlgorithm : theme.defaultAlgorithm,
        token: { ...t.global },
        components: { Table: t.table },
      }}>
        {children}
      </ConfigProvider>
    )
  }
  ```
  **`app/layout.tsx` 最终 Provider 嵌套层级**（Phase 1 + Phase 3 合并后）：
  ```tsx
  // app/layout.tsx (Server Component)
  <AppThemeProvider>          {/* context/theme-provider.tsx — next-themes */}
    <AntdProvider>            {/* components/antd-provider.tsx — useTheme() + ConfigProvider */}
      <SidebarLayout>         {/* components/layout/sidebar-layout.tsx — SidebarProvider + AppSidebar */}
        {children}
      </SidebarLayout>
    </AntdProvider>
  </AppThemeProvider>
  ```

- **Skill Studio 的 CodeMirror 暗色模式**：在编辑器组件中用 `useTheme()` 监听主题：
  ```tsx
  import { useTheme } from "next-themes"
  import { oneDark } from "@codemirror/theme-one-dark"
  const { resolvedTheme } = useTheme()
  // extensions prop 中：...(resolvedTheme === "dark" ? [oneDark] : [])
  ```

- 在 Header 中放置 ThemeSwitch

**验收标准：** 亮色/暗色切换无闪烁（无 FOUC），Ant Design + shadcn + CodeMirror 全局统一切换。

---

### Phase 4：Ant Design 页面样式对齐（1～1.5 天）
> 19 个直接引用 antd 的文件对齐 shadcn-admin 视觉风格
>
> 包括：18 个页面/组件文件 + `client-layout.tsx`（Phase 3 后残留部分）。
> 其中 library 模块有 4 个组件文件（FileTable / FolderTree / UploadDialog / FileDetailPanel）集中使用 antd。

**策略：不替换 Ant Design 组件，通过 Theme Token + CSS 覆盖对齐风格**

Token 集中管理在 Phase 3 新建的 `components/antd-provider.tsx` 中（亮/暗各一套硬编码值），
本 Phase 在此基础上补充更多组件 Token。

> ⚠️ **注意**：Ant Design Token 值必须是解析后的颜色（hex / rgb），**不能使用 `var(--muted)` 这类
> CSS 变量**——Token 系统通过 CSS-in-JS 生成样式，不经过浏览器 CSS 变量解析，传入 CSS 变量引用
> 会被当作非法字符串，样式静默失效。所有 Token 值均使用与 CSS 变量对应的 hex 硬编码值。

Table Token（已在 `antd-provider.tsx` 的 `lightTokens` / `darkTokens` 中）：
```typescript
// 亮色
table: { headerBg: "#f1f5f9", headerColor: "#64748b", rowHoverBg: "#f8fafc", borderColor: "#e2e8f0" }
// 暗色
table: { headerBg: "#1e293b", headerColor: "#94a3b8", rowHoverBg: "#0f172a", borderColor: "#1e293b" }
```

本 Phase 在 `antd-provider.tsx` 的 token 集中补充其他组件：
```typescript
// 补充到 lightTokens / darkTokens 的 components 字段
// --- 亮暗通用（几何属性）---
Button:  { borderRadius: 8, defaultShadow: "none", primaryShadow: "none" }
Select:  { borderRadius: 8 }
Card:    { paddingLG: 16, headerBg: "transparent" }
Tag:     { borderRadius: 6 }
Modal:   { borderRadius: 16 }

// --- 需区分亮/暗 ---
// lightTokens:
Input:   { borderRadius: 8, activeShadow: "0 0 0 2px rgb(148 163 184 / 0.3)" }  // slate-400/30%
// darkTokens:
Input:   { borderRadius: 8, activeShadow: "0 0 0 2px rgb(203 213 225 / 0.3)" }  // slate-300/30%，暗色背景上更易识别
```

其他 Ant 组件对齐：
- Button：圆角缩小，去阴影，primary 改为深色
- Input/Select：边框变细，focus 改为 ring 风格
- Card：padding 减小，边框变淡
- Tag：去掉圆润样式，改为 shadcn badge 风格
- Modal：圆角对齐

**验收标准：** Ant Design 页面和 shadcn 页面视觉一致，无"两个风格"的割裂感。

---

### Phase 5：渐进替换 Ant Design → shadcn（持续）
> 长期目标：逐步用 shadcn 组件替换 Ant Design，最终移除 antd 依赖

**优先级排序：**

| 优先级 | Ant 组件 | 替代方案 | 涉及页面数 |
|--------|---------|---------|-----------|
| 高 | Table | shadcn data-table（直接从 shadcn-admin 复制） | 9（含 FileTable.tsx 组件） |
| 高 | Button | 已有 shadcn button | 15+ |
| 中 | Form + Input | shadcn form（react-hook-form + zod） | 5 |
| 中 | Modal | 已有 shadcn dialog | 6 |
| 中 | Select | 已有 shadcn select | 4 |
| 低 | Tag | shadcn badge | 5 |
| 低 | Tabs | 已有 shadcn tabs | 3 |
| 低 | message/notification | sonner（从 shadcn-admin 复制） | 全局 |

**每替换完一个 Ant 组件类型：**
1. 检查是否还有页面使用该 Ant 组件
2. 如果没有，从 `components/antd-provider.tsx` 移除对应组件 Token
3. 最终目标：所有 Ant 组件替换完毕后，删除 `antd-provider.tsx`，`npm uninstall antd`

**这个阶段不急，可以随功能开发逐步推进。**

---

## 文件影响清单

| 文件 | Phase | 操作 |
|------|-------|------|
| `globals.css` | 0, 3 | 替换 CSS 变量为 shadcn-admin theme.css |
| `tailwind.config.ts` | 0 | 色彩对齐 |
| `client-layout.tsx` | 0 → 3 | Phase 0 调整 Token 为 slate 冷调；Phase 3 将 ConfigProvider 迁出至 `antd-provider.tsx` 后，仅保留其他 Context（如 QueryProvider）；若无其他职责则删除 |
| `components/antd-provider.tsx` | 3, 4 | 新建：Client Component，useTheme() + 亮/暗双套 Token |
| `components/ui/*.tsx` (16 个) | 0 | 更新为 shadcn-admin 版本（button, badge, card, input, label, select, tabs, dialog, dropdown-menu, popover, scroll-area, separator, skeleton, switch, textarea, tooltip） |
| `components/ui/*.tsx` (10+ 个) | 0 | 新增 shadcn-admin 组件 |
| `components/layout/sidebar-layout.tsx` | 1 | 新建：`"use client"` 包裹 SidebarProvider + AppSidebar，解决 layout.tsx Server Component 边界 |
| `components/Sidebar.tsx` | 1 | 删除，替换为 shadcn sidebar 体系 |
| `components/ui/sidebar.tsx` | 1 | 从 shadcn-admin 复制 |
| `components/layout/*.tsx` | 1, 2 | 从 shadcn-admin 复制 + 适配 |
| `hooks/use-mobile.ts` | 1 | 从 shadcn-admin 复制 |
| `context/theme-provider.tsx` | 3 | 基于 next-themes 新建 |
| `components/theme-switch.tsx` | 3 | 从 shadcn-admin 复制 |
| 23 个页面文件 | 2 | 套用新布局（Header + Main） |
| 19 个 antd 文件 | 4 | Ant Token 样式对齐（含 library 模块 4 个组件） |

## 依赖变化

```bash
# 新增
npm install next-themes sonner cmdk react-day-picker react-hook-form @hookform/resolvers zod
# ↑ react-hook-form / @hookform/resolvers / zod 是 Phase 0 复制的 form.tsx 的编译依赖，
#   即使 Phase 5 才真正使用，文件存在于项目中 Next.js 构建时就会解析其 import

# Phase 3 CodeMirror 暗色主题（先确认是否已安装，未安装则补充）
npm install @codemirror/theme-one-dark

# 卸载（Phase 0 完成后）
npm uninstall @ant-design/icons

# 现有已满足（无需重复安装）
# lucide-react@^0.577.0 — 已安装
# @radix-ui/* — 已安装
# class-variance-authority — 已安装
# clsx / tailwind-merge — 已安装
```

## 风险和权衡

### Tailwind 3 vs 4 兼容性
shadcn-admin 用 Tailwind 4（`@import 'tailwindcss'` 语法），我们用 Tailwind 3。
- UI 组件的 Tailwind class 基本兼容（`bg-primary`, `text-muted-foreground` 等）
- `theme.css` 中的 `@theme inline {}` 是 TW4 语法，需要转换为 TW3 的 `tailwind.config.ts` 扩展
- oklch 色值需要转换为 hex/rgb（或使用 CSS 变量 + fallback）

### 处理方式
Phase 0 中：
1. 将 oklch 值转换为 hex 写入 CSS 变量（建议先写一个一次性脚本批量转换 shadcn-admin `theme.css` 中所有 oklch 值，生成 oklch→hex 映射表，避免逐个手动转换出错）
2. `@theme inline {}` 块转换为 `tailwind.config.ts` 中的 `theme.extend.colors`
3. UI 组件中的 Tailwind class 直接兼容

### 回退方案
独立分支 `feature/ui-reskin`，随时可停，不影响 main 分支功能开发。

---

## 时间估算

| Phase | 内容 | 预估时间 |
|-------|------|---------|
| 0 | 主题 + 组件批量导入 | 0.5 天 |
| 1 | 侧边栏 | 1.5～2 天（sidebar-data 迁移含 admin/reviewer 双路由组 + feature flag 逻辑，踩坑风险较高） |
| 2 | 头部 + 布局 | 0.5 天 |
| 3 | 暗色模式 | 0.5 天 |
| 4 | Ant Design 样式对齐 | 1～1.5 天（实际 19 个文件，比初估多 6 个） |
| **Phase 0-4 合计** | | **4～5 天** |
| 5 | 渐进替换 Ant → shadcn | 持续推进 |

## 验证方式

每个 Phase 完成后截图对比：
1. 侧边栏展开/收起
2. 数据表格页面（技能列表、审计日志）
3. 表单页面（新建 review）
4. Chat 页面
5. 亮色/暗色模式切换

