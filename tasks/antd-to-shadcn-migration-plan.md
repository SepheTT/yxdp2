# Antd → shadcn/ui 迁移计划

> 状态：待评审（Codex 评审发现审计不完整，需重新扫描）
> 创建：2026-03-15
> 目标：逐步用 shadcn/ui 替换所有 antd 组件，最终移除 antd 依赖

## ⚠️ 已知问题（Codex 评审 2026-03-16）

1. **P1：审计不完整** — 初始扫描只发现 13 个文件，实际有 ~22 个文件 import antd（遗漏 reviews/new、general-tasks、admin-market、sandbox、SkillPreviewModal、SkillRepoImportPanel 等）。开工前必须重新扫描。
2. **P2：FolderTree 不能直接用 FolderNav 替换** — FolderNav 是只读导航，缺少创建/重命名/删除文件夹和权限检查。替换 FolderTree 需要在 FolderNav 基础上补写管理功能。
3. **P2：验收矩阵未覆盖所有页面** — /general-tasks 和 /audits 缺失。

## 现状

- **~22 个文件** import from "antd"（初始审计为 13 个，需重新扫描）
- 29 个 shadcn 组件已安装（`frontend/src/components/ui/`）
- `EnhancedFilePicker.tsx` 和 `FolderNav.tsx` 是纯 shadcn 实现的参考范例

## 审计结果

### Tier 1 — 简单替换（1:1 组件对应，改 import + props）

| 文件 | antd 组件 | shadcn 替换 | 工作量 |
|------|----------|------------|--------|
| `app/(admin)/library/page.tsx` | Button, Drawer | Button, Sheet | 小 |
| `components/antd-provider.tsx` | ConfigProvider, theme | 迁移全部完成后删除 | — |

### Tier 2 — 中等替换（需调整布局/样式，无复杂交互）

| 文件 | antd 组件 | 主要替换工作 | 工作量 |
|------|----------|------------|--------|
| `app/(reviewer)/market/page.tsx` | Button, Card, Col, Row, Input, Space, Tabs, Tag, message | Row/Col→flex, Tabs→shadcn Tabs, Tag→Badge | 中 |
| `components/library/UploadDialog.tsx` | Modal, Button, Radio, Space, Tag, Progress, message | Modal→Dialog, Radio→RadioGroup, Progress 自建 | 中 |
| `components/library/FileTable.tsx` | Button, Input.Search, Select, Space, Table, Tag, message | Table 列定义重写, Tag→Badge | 中 |
| `components/library/FolderTree.tsx` | Button, Input, Popconfirm, Space, Spin, Tree, message | ⚠️ FolderNav 是只读导航，不能直接替换。需在 FolderNav 基础上补写创建/重命名/删除文件夹 + 权限检查（owner_user_id、foreign folder 判断） | 大 |

### Tier 3 — 复杂替换（Table + Form + 多组件联动）

| 文件 | antd 组件数 | 主要替换工作 | 工作量 |
|------|-----------|------------|--------|
| `app/(admin)/audits/page.tsx` | 9 | Table + 筛选器 | 大 |
| `app/(reviewer)/reviews/page.tsx` | 9 | Table + 多筛选器 | 大 |
| `app/(admin)/releases/page.tsx` | 10 | Form + Table + Select 联动 | 大 |
| `app/(admin)/kb/page.tsx` | 13 | 最复杂，Form + Table + Grid + 多 Select | 大 |
| `app/(admin)/skills/page.tsx` | 10 | Form + Table + 文件上传 | 大 |
| `app/(reviewer)/reviews/batch/page.tsx` | 7 | Upload.Dragger 需自建 | 大 |
| `app/(reviewer)/reviews/[runId]/page.tsx` | 11 | 最多组件，List/Typography 替换量大 | 大 |

## 缺失的 shadcn 组件（需自建或安装）

| antd 组件 | 替换方案 | 需要安装？ |
|----------|---------|----------|
| `message` (全局 toast) | `sonner` | 是，需 `npm i sonner` |
| `Progress` | 自建：`<div>` + width% + Tailwind | 否 |
| `Upload.Dragger` | 自建拖拽上传区域 | 否 |
| `Empty` | 自建简单占位组件 | 否 |
| `Popconfirm` | shadcn `AlertDialog` | 已有 |
| `Drawer` | shadcn `Sheet` | 已有 |
| `Modal` | shadcn `Dialog` | 已有 |
| `Space` / `Row` / `Col` | Tailwind `flex` + `gap` | 否 |
| `Typography` | 原生 HTML + Tailwind 类 | 否 |
| `Spin` | `Loader2` icon (lucide-react) | 否 |
| `List` | `div` + `map` + Tailwind | 否 |
| `Tree` | 已有 FolderNav 实现 | 否 |
| `Radio.Group` | shadcn `RadioGroup` | 已有 |

## 执行计划

### Phase 0：基础设施（前置依赖）
- [ ] 安装 `sonner`：`npm i sonner`
- [ ] 在根 layout 添加 `<Toaster />`
- [ ] 创建 `toast` wrapper 统一 API（替代 antd `message`）

### Phase 1：Tier 1 简单替换
- [ ] `library/page.tsx`：Button→shadcn Button, Drawer→Sheet
- [ ] 验证资料库页面功能正常

### Phase 2：Tier 2 中等替换
- [ ] `market/page.tsx`：Row/Col→flex grid, Tabs→shadcn Tabs, Tag→Badge
- [ ] `UploadDialog.tsx`：Modal→Dialog, Radio→RadioGroup, 自建 Progress
- [ ] `FileTable.tsx`：重写 Table 列定义 + Tag→Badge + Select→shadcn Select
- [ ] `FolderTree.tsx`：基于 FolderNav 重建完整版（补写创建/重命名/删除 + 权限检查 + Popconfirm→AlertDialog）。⚠️ 工作量大，不能直接复用 FolderNav
- [ ] 每个文件替换后单独验证

### Phase 3：Tier 3 复杂替换（按页面逐个推进）
- [ ] `audits/page.tsx`（最简单的 Table 页，先练手）
- [ ] `reviews/page.tsx`
- [ ] `releases/page.tsx`
- [ ] `kb/page.tsx`
- [ ] `skills/page.tsx`
- [ ] `reviews/batch/page.tsx`（含 Dragger 自建）
- [ ] `reviews/[runId]/page.tsx`（最复杂，11 个组件）

### Phase 4：清理
- [ ] 删除 `components/antd-provider.tsx`
- [ ] 从根 layout 移除 AntdProvider
- [ ] `npm uninstall antd @ant-design/icons`
- [ ] 删除 `library.css` 中残留的 `.ant-*` 样式覆盖
- [ ] `npm run build` 验证无报错
- [ ] 全站手工回归

## FileDetailPanel 补充说明

`components/library/FileDetailPanel.tsx` 也使用了 antd（从 `antd` import Button, Descriptions, Input, Popconfirm, Select, Space, Spin, Tag, message），但审计时未被单独列出因为它的 import 路径已在文件中。替换策略：

- `Descriptions` → 自建 key-value 列表（div + grid）
- `Popconfirm` → AlertDialog
- 其余组件有 shadcn 对应

## 验证标准

每个 Phase 完成后：
- `npm run build` 无错误
- 对应页面功能手工验证通过
- 视觉风格与 EnhancedFilePicker 一致（宽松间距、扁平按钮、干净 border）

## 风险点

1. **antd Table 功能丰富**（排序、筛选、分页内建）→ shadcn Table 是无头组件，需手动实现分页/排序
2. **antd Form 校验**（Form.useForm + rules）→ 需改用 react-hook-form + zod（shadcn Form 基于此）
3. **antd message 全局调用**（`message.success()`）→ sonner 的 `toast()` 是函数调用，迁移简单
4. **CSS 变量冲突**：antd 和 shadcn 都定义 CSS 变量，迁移期间可能出现样式冲突
5. **bundle size**：antd 体积较大（~1MB），移除后首屏加载会显著改善
