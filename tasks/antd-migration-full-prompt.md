# 一次性迁移指令（修订版）：antd -> shadcn/ui 全站替换

## 目标

将 `frontend/src` 中所有 Ant Design (`antd`) 组件、Provider、样式残留和类型引用迁移到 shadcn/ui + Tailwind + 少量自建复合组件，最终安全移除 `antd` 依赖。

## 完成定义

以下条件必须同时满足，迁移才算完成：

1. `frontend/src` 中不再存在任何 `from "antd"`、`from "antd/es/*"`、`message.useMessage()`、`contextHolder`、`AntdProvider`、`antd/dist/reset.css` 引用。
2. `frontend/src/app/globals.css` 和 `frontend/src/app/(admin)/library/library.css` 中不再存在 `.ant-*` 样式覆盖。
3. `frontend/tailwind.config.ts` 恢复 `preflight`，且样式未被基础 reset 破坏。
4. `cd frontend && npm run build` 通过。
5. 关键路由手工 smoke test 通过：`/library`、`/skills`、`/admin-market`、`/kb`、`/reviews`、`/reviews/new`、`/reviews/[runId]`、`/reviews/batch`、`/sandbox`。
6. 通知系统只保留一套：`sonner`，不保留自定义 `ToastProvider`。

## 当前仓库基线（先按真实现状执行，不要再假设）

1. 基线构建已验证可通过：`cd frontend && npm run build`。
2. `sonner` 已安装，现有封装在 `frontend/src/components/ui/sonner.tsx`，不要再次执行 `npm install sonner`。
3. 主题 Provider 在 `frontend/src/app/client-layout.tsx` 中，`frontend/src/app/layout.tsx` 当前仍引入 `antd/dist/reset.css`。
4. 应用当前被 `frontend/src/context/theme-provider.tsx` 强制为 light theme；本次迁移**不扩展主题系统范围**，只保证现有 light 模式不回归。
5. 当前仍存在两套通知体系：
   - `frontend/src/components/Toast.tsx` 的自定义 `ToastProvider`
   - `antd message.useMessage()`
6. `frontend/tailwind.config.ts` 当前设置了 `preflight: false`，这是为兼容 antd；只能在 antd 全量移除后恢复。
7. 当前没有前端源码直接引用 `@ant-design/icons`，但它会随 `antd` 一起被卸载。
8. 不要在迁移过程中运行 `npx shadcn@latest add ...`。现有 `src/components/ui/` 已包含大部分基础组件；缺的能力应在仓库内新增本地复合组件，避免引入外部版本漂移。

## 范围与非目标

### 范围

- 仅迁移前端 UI 层和为保持现有交互所必须的本地状态/表单绑定重构。
- 允许为了替换 antd 组件而做局部状态管理改写，例如：
  - `messageApi` -> `toast`/`notify`
  - `antd Form` -> 受控状态或 `react-hook-form`
  - `antd Table` -> 手写表格状态
- 允许抽取少量复用复合组件，前提是服务于现有页面，不改 API 契约。

### 非目标

- 不改后端 API。
- 不改业务权限、接口参数、路由结构。
- 不新增 dark mode 需求。
- 不做与 antd 迁移无关的视觉重设计。

## Step 0：先做审计和基础设施收口

### 0.1 建立真实清单

所有批次必须以代码扫描结果为准，不以人工记忆为准。先执行：

```bash
cd frontend

rg -l 'from "antd"|from "antd/es|from "@ant-design/icons"|antd/dist/reset.css' src | sort
rg -n 'message\.useMessage\(|contextHolder|<AntdProvider|\.ant-' src tailwind.config.ts
```

### 0.2 通知体系统一

1. 在 `frontend/src/app/client-layout.tsx` 中挂载现有 `frontend/src/components/ui/sonner.tsx` 的 `<Toaster />`，位置放在 `AppThemeProvider` 内部。
2. 删除 `frontend/src/components/Toast.tsx` 及其在 `client-layout.tsx` 中的 `ToastProvider` 包裹。
3. 新增一个薄封装，例如 `frontend/src/lib/notify.ts`，统一导出 `success/error/info/warning`，内部调用 `sonner`。
4. 之后所有 `messageApi.*` 都改为 `notify.*` 或直接 `toast.*`；迁移完成后不再保留 `contextHolder`。

### 0.3 迁移前置约束

1. 先做一轮基础设施提交：
   - `client-layout.tsx`
   - `components/Toast.tsx`
   - `components/ui/sonner.tsx`（如需微调）
2. `frontend/src/app/layout.tsx` 里的 `import "antd/dist/reset.css";` 不要等到最后才想起；它必须出现在最终清理清单里。
3. 本次迁移不要求“每个文件一个 commit”。对于强耦合子系统，按**一个可独立验证的批次**提交。
4. 构建策略调整为：
   - 共享基础设施或耦合子系统：按批次 `npm run build`
   - 独立页面：按页面 `npm run build`

## Step 1：组件替换策略（分清楚哪些能机械替换，哪些不能）

### 1.1 可以近似一对一替换的组件

| antd | 替换方案 | 说明 |
|------|----------|------|
| `Button` | `src/components/ui/button` | 映射 `variant`/`size` |
| `Tag` | `src/components/ui/badge` | 颜色语义改为 Tailwind 类 |
| `Card` | `src/components/ui/card` | 使用 `CardHeader/CardContent/...` |
| `Input` | `src/components/ui/input` | 单行输入 |
| `Input.TextArea` | `src/components/ui/textarea` | 多行输入 |
| `Alert` | `src/components/ui/alert` | 保留标题/描述结构 |
| `Tooltip` | `src/components/ui/tooltip` | 如为纯 hover 提示可直接替换 |
| `Drawer` | `src/components/ui/sheet` | 右侧/底部抽屉 |
| `Modal` | `src/components/ui/dialog` | 标准表单或说明弹窗 |
| `Radio.Group` | `src/components/ui/radio-group` | 单选 |
| `Switch` | `src/components/ui/switch` | 布尔切换 |
| `Skeleton` | `src/components/ui/skeleton` | 骨架屏 |
| `Divider` | `src/components/ui/separator` | 分隔线 |
| `Typography.*` | 语义 HTML + Tailwind | `h*` / `p` / `span` |
| `Spin` | `Loader2` | `animate-spin` |
| `Empty` | 自建空态组件 | 图标 + 文案 |
| `Descriptions` | 自建 `dl`/grid | 保持 label/value 结构 |
| `List` | `div/ul` + `map()` | 手写列表 |
| `message.*` | `notify.*` / `toast.*` | 不再保留 `contextHolder` |

### 1.2 不能一对一替换，必须先设计复用方案的组件

| antd | 不能直接替换的原因 | 必须采用的方案 |
|------|--------------------|----------------|
| `Select` | 现有页面使用了 `showSearch`、`allowClear`、`mode="multiple"`、`optionFilterProp`、`maxTagCount="responsive"`；仓库里的 shadcn `Select` 仅支持标准单选 | 先实现两个复用组件：`SearchableSelect`（单选搜索）和 `MultiSelect`（多选 + tag 展示） |
| `Form` / `Form.Item` / `Form.useForm` / `Form.useWatch` | 承载了校验、提交、依赖字段联动 | 简单页用受控状态；复杂页用 `react-hook-form + zod + src/components/ui/form`；必须逐页保持原校验 |
| `Table` | 现有页面依赖 `scroll.x`、`locale.emptyText`、`rowKey`、`onRow`、筛选栏、分页、宽表横向滚动 | 统一实现共享的表格容器模式：`overflow-x-auto` + toolbar + empty state + pagination |
| `Tree` | `FolderTree` 带创建、重命名、删除、owner 权限、虚拟 scope 节点 | 单独重建 library 用树，不要照搬 `skill-editor/FolderNav.tsx` |
| `Popconfirm` / `Modal.confirm` | 行为是“阻断确认”而不只是样式弹窗 | 统一改为 `AlertDialog` |
| `Steps` | `reviews/new` 用的是纵向进度状态组件 | 单独实现 `VerticalSteps` 复合组件 |
| `Upload` / `Upload.Dragger` | 管理 fileList、拖拽态、批量文件限制 | 手写 `Dropzone` + 原生 `input[type=file]`，保留现有文件校验逻辑 |

## Step 2：权威迁移清单（按真实扫描结果维护）

以下 22 个文件是当前实际 antd 入口，任何迁移计划都必须覆盖它们：

1. `frontend/src/app/(admin)/library/page.tsx`
   - `Button`, `Drawer`
   - 注意：它依赖的 library 子组件全部仍是 antd，不能单独完成
2. `frontend/src/components/library/FolderTree.tsx`
   - `Tree`, `Popconfirm`, `Spin`, `Input`, `Button`, `message`
   - 带文件夹 CRUD、owner 权限、scope 虚拟节点
3. `frontend/src/components/library/FileTable.tsx`
   - `Table`, `Input`, `Select`, `Space`, `Tag`, `message`
   - 有行点击、分页、搜索、筛选、横向滚动
4. `frontend/src/components/library/FileDetailPanel.tsx`
   - `Descriptions`, `Popconfirm`, `Spin`, `Select`, `Input`, `Tag`, `message`
   - 带重命名、移动、归档、重处理、删除
5. `frontend/src/components/library/UploadDialog.tsx`
   - `Modal`, `Radio`, `Progress`, `Tag`, `message`
   - 带拖拽/多文件上传/结果汇总
6. `frontend/src/app/(reviewer)/market/page.tsx`
   - `Button`, `Card`, `Row`, `Col`, `Input`, `Tabs`, `Tag`, `message`
7. `frontend/src/app/(reviewer)/general-tasks/page.tsx`
   - `Button`, `Card`, `Input`, `Select`, `Space`, `Tag`, `message`
8. `frontend/src/app/(admin)/audits/page.tsx`
   - `Card`, `Table`, `Input`, `Select`, `Tag`, `Typography`, `message`
   - 依赖可搜索单选和宽表滚动
9. `frontend/src/app/(admin)/admin-market/page.tsx`
   - `Table`, `Form`, `Modal`, `Modal.confirm`, `Input.Password`, `Input.TextArea`, `Tag`, `message`
10. `frontend/src/app/(admin)/nanobot-config/page.tsx`
    - `Alert`, `Card`, `Table`, `Input.TextArea`, `Tag`, `Typography`, `message`
11. `frontend/src/app/(admin)/releases/page.tsx`
    - `Card`, `Empty`, `Form`, `Table`, `Input`, `Select`, `Tag`, `message`
12. `frontend/src/app/(admin)/sandbox/page.tsx`
    - `Alert`, `Card`, `Empty`, `Form`, `Select`, `Table`, `Tag`, `Typography`, `message`
    - 这是旧稿漏掉的页面，必须补入
13. `frontend/src/app/(admin)/skills/page.tsx`
    - `Card`, `Form`, `Table`, `Select`, `Tag`, `message`
    - 依赖仓库导入 Drawer 子组件
14. `frontend/src/app/(admin)/skills/SkillPreviewModal.tsx`
    - `Modal`, `Descriptions`, `Skeleton`, `Switch`, `Tag`, `Typography`, `Alert`, `message`
15. `frontend/src/app/(admin)/skills/SkillRepoImportPanel.tsx`
    - `Drawer`, `Alert`, `Empty`, `Input`, `Select`, `Skeleton`, `Tooltip`, `Tag`, `message`
16. `frontend/src/app/(reviewer)/reviews/new/page.tsx`
    - `Form`, `Select`, `Steps`, `Switch`, `Alert`, `Tag`, `Typography`, `message`
    - 依赖多选 Select、纵向进度条、草稿恢复
17. `frontend/src/app/(reviewer)/reviews/page.tsx`
    - `Card`, `Table`, `Input`, `Select`, `Tag`, `message`
18. `frontend/src/app/(reviewer)/reviews/batch/page.tsx`
    - `Upload.Dragger`, `Table`, `Select mode="multiple"`, `Card`, `message`
19. `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
    - `Alert`, `Card`, `Divider`, `Empty`, `List`, `Table`, `Tag`, `Typography`, `message`
20. `frontend/src/app/(admin)/kb/page.tsx`
    - `Alert`, `Button`, `Card`, `Col`, `Form`, `Input`, `Row`, `Select`, `Space`, `Table`, `Tag`, `Tooltip`, `message`
    - 13 个 antd 组件，最重的页面之一
21. `frontend/src/components/antd-provider.tsx`
    - `ConfigProvider`, `theme`
22. `frontend/src/app/layout.tsx`
    - `import "antd/dist/reset.css";`

### 支撑性清理文件（不一定直接 import antd，但必须纳入迁移）

1. `frontend/src/app/client-layout.tsx`
   - 当前挂着 `AntdProvider` 和 `ToastProvider`
2. `frontend/src/components/Toast.tsx`
   - 自定义 toast 体系，迁移后应删除
3. `frontend/src/app/globals.css`
   - 仍存在 `.ant-input`、`.ant-message` 覆盖和旧 toast 样式
4. `frontend/src/app/(admin)/library/library.css`
   - 仍存在 `.ant-tree` 和 `.ant-descriptions-*` 样式
5. `frontend/tailwind.config.ts`
   - `preflight: false`

## Step 3：共享复合组件先落地，再迁页面

在开始迁页面前，先完成以下复用能力：

1. `notify` 封装
   - 替换 `message.useMessage()`
   - 不再需要 `contextHolder`
2. `SearchableSelect`
   - 支持单选、搜索、可清空
   - 供 `audits`、`sandbox`、`kb` 等页使用
3. `MultiSelect`
   - 支持多选、已选 tag 展示、可清空
   - 供 `reviews/new`、`reviews/batch`、`kb` 使用
4. `TableShell` 模式
   - 至少包含：
     - `div.rounded-md.border`
     - `overflow-x-auto`
     - 统一表头样式
     - `empty state`
     - 分页区
5. `VerticalSteps`
   - 给 `reviews/new` 的进度面板使用
6. `ConfirmDialog` 模式
   - 承接 `Popconfirm` 和 `Modal.confirm`
7. `Dropzone`
   - 承接 `Upload.Dragger`

## Step 4：迁移顺序（按依赖关系，而不是表面“页面简单”）

### Batch A：基础设施与共享能力

1. `frontend/src/app/client-layout.tsx`
2. `frontend/src/components/Toast.tsx`
3. `frontend/src/components/ui/sonner.tsx`（如需微调）
4. `frontend/src/lib/notify.ts`
5. `SearchableSelect`
6. `MultiSelect`
7. `VerticalSteps`
8. `Dropzone`
9. `ConfirmDialog`
10. 通用 `TableShell` 约定

提交后执行：

```bash
cd frontend
npm run build
```

### Batch B：library 子系统整体迁移（必须整体提交）

以下文件必须一起迁，不要拆散：

1. `frontend/src/app/(admin)/library/page.tsx`
2. `frontend/src/components/library/FolderTree.tsx`
3. `frontend/src/components/library/FileTable.tsx`
4. `frontend/src/components/library/FileDetailPanel.tsx`
5. `frontend/src/components/library/UploadDialog.tsx`
6. `frontend/src/app/(admin)/library/library.css`

特别要求：

- `FolderTree` 不要直接照抄 `skill-editor/FolderNav.tsx`，只能参考视觉风格，不能丢 CRUD、权限和 owner 透传。
- mobile 详情面板继续保留底部抽屉行为，用 `Sheet` 实现。
- 上传、重命名、移动、归档、删除、重新处理全部要保留。

提交后执行：

```bash
cd frontend
npm run build
```

### Batch C：低耦合页面

1. `frontend/src/app/(reviewer)/market/page.tsx`
2. `frontend/src/app/(reviewer)/general-tasks/page.tsx`
3. `frontend/src/app/(admin)/audits/page.tsx`

每页独立提交，每页提交后执行 `npm run build`。

### Batch D：技能与市场管理相关弹层/页面

1. `frontend/src/app/(admin)/skills/SkillPreviewModal.tsx`
2. `frontend/src/app/(admin)/skills/SkillRepoImportPanel.tsx`
3. `frontend/src/app/(admin)/admin-market/page.tsx`
4. `frontend/src/app/(admin)/skills/page.tsx`

特别要求：

- `SkillPreviewModal` 需要覆盖 `Descriptions`、`Skeleton`、`Switch`、兼容性告警块。
- `SkillRepoImportPanel` 是 Drawer，不是 Card 页面；保留 token、源选择、搜索、rate limit 告警、预览入口。
- `admin-market` 中的 `Modal.confirm` 必须改为 `AlertDialog`，不能漏掉运行模式升级确认。

### Batch E：表单和提交流程页面

1. `frontend/src/app/(admin)/releases/page.tsx`
2. `frontend/src/app/(admin)/sandbox/page.tsx`
3. `frontend/src/app/(reviewer)/reviews/new/page.tsx`

特别要求：

- `sandbox` 需要保留 `showSearch` 选技能、结果表格、空态和提示卡片。
- `reviews/new` 需要保留：
  - 草稿恢复
  - 多文件上传
  - 多选点评类型
  - 指定 Skill 多选
  - 纵向进度步骤
  - 严格模式/允许信息不足两个开关

### Batch F：点评结果与重度表格页面

1. `frontend/src/app/(reviewer)/reviews/page.tsx`
2. `frontend/src/app/(reviewer)/reviews/batch/page.tsx`
3. `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
4. `frontend/src/app/(admin)/nanobot-config/page.tsx`

特别要求：

- `reviews/batch` 的拖拽上传必须保留原有限制逻辑。
- `reviews/[runId]` 里 `Alert`、`Empty`、`List`、`Divider`、`Typography`、`Table` 混用最重，需逐块迁移，不要一次性大改。
- `nanobot-config` 需要保留环境变量表格的行内编辑。

### Batch G：最复杂页面最后迁

1. `frontend/src/app/(admin)/kb/page.tsx`

特别要求：

- 依赖 `SearchableSelect`、`MultiSelect`、表格壳、上传输入、tooltip。
- 需要保留：
  - 文档上传
  - 文档绑定
  - 重新解析 / 重新索引
  - 多选文档绑定
  - 空态与错误态

## Step 5：样式规范（保留，但以现有设计系统 token 为准）

### 颜色

- 主文字：`text-foreground`
- 次要文字：`text-muted-foreground`
- 成功：`text-green-600`
- 警告：`text-amber-600`
- 错误：`text-destructive`
- 背景高亮：`bg-muted`

### 边框与圆角

- 卡片/对话框：`rounded-lg border`
- 输入框/按钮：`rounded-md`
- 不允许硬编码 `#ddd`、`#e8e8e8`、`#f0f0f0`

### 表格

- 外层：`rounded-md border`
- 容器：`overflow-x-auto`
- 表头：`bg-muted/50 text-xs font-medium uppercase text-muted-foreground`
- 行 hover：`hover:bg-muted/50`
- 单元格：`px-4 py-3`

### 空态

- 统一：图标 + 文案 + 辅助说明
- 不再使用 antd `Empty.PRESENTED_IMAGE_SIMPLE`

## Step 6：最终清理

所有页面迁移完成后，再统一执行以下步骤：

1. 删除 `frontend/src/components/antd-provider.tsx`
2. 从 `frontend/src/app/client-layout.tsx` 中移除 `AntdProvider`
3. 从 `frontend/src/app/layout.tsx` 中移除 `import "antd/dist/reset.css";`
4. 删除 `frontend/src/components/Toast.tsx`
5. 清理 `frontend/src/app/globals.css` 中的：
   - `.ant-input*`
   - `.ant-message*`
   - 旧 `.toast-*`
6. 清理 `frontend/src/app/(admin)/library/library.css` 中的：
   - `.ant-tree`
   - `.ant-descriptions-*`
7. 恢复 `frontend/tailwind.config.ts` 的 preflight
8. 卸载依赖：

```bash
cd frontend
npm uninstall antd @ant-design/icons
```

9. 更新 lockfile
10. 最终构建验证：

```bash
cd frontend
npm run build
```

## Step 7：最终验收命令

构建通过后，必须再跑下面的残留扫描：

```bash
cd frontend

rg -n 'from "antd"|from "antd/es|from "@ant-design/icons"|antd/dist/reset.css|message\.useMessage\(|contextHolder|AntdProvider' src
rg -n '\.ant-' src/app/globals.css 'src/app/(admin)/library/library.css'
```

预期结果：

- 第一条没有任何输出
- 第二条没有任何输出

## Step 8：手工验收矩阵

### 必测路由

1. `/library`
   - 选择 scope / 文件夹
   - 新建文件夹
   - 删除空文件夹
   - 上传文件
   - 选中文件后查看详情
   - mobile 底部详情抽屉
2. `/skills`
   - 创建 Skill
   - 导入 Markdown
   - URL 导入
   - 打开仓库导入 Drawer
   - 打开预览弹窗
3. `/admin-market`
   - 保存 token
   - 创建 listing
   - 发布 / 下线
   - 刷新 / 校验
   - 运行模式升级确认
4. `/releases`
   - 选择 skill
   - 发布版本
   - 回滚版本
5. `/sandbox`
   - 选择 skill / version
   - 上传文件
   - 运行试跑
   - 查看结果表格
6. `/kb`
   - 上传文档
   - 绑定文档到 skill
   - 重新解析 / 重新索引
   - 文档列表筛选与操作
7. `/reviews/new`
   - 恢复草稿
   - 多文件上传
   - 多选点评类型
   - 多选指定 Skill
   - 提交任务
   - 进度面板显示
8. `/reviews`
   - 筛选
   - 重跑
   - 导出
9. `/reviews/batch`
   - 拖拽上传
   - 多选点评类型
   - 提交批量任务
10. `/reviews/[runId]`
    - 各类 Alert / Empty / List / Table / Divider 正常显示
    - 导出
    - 重跑
11. `/nanobot-config`
    - 环境变量编辑与保存
    - Agent 文本保存
12. `/market`
    - 浏览技能列表
    - 安装 / 卸载技能
    - 搜索和标签筛选
    - 已安装 Tab 切换
13. `/general-tasks`
    - 任务列表筛选
    - 搜索
    - 查看任务详情
14. `/audits`
    - 审计记录筛选（日期、状态、技能）
    - 表格翻页
    - 查看详情

### 移动端检查

以下页面至少在 768px 以下宽度验证一次：

1. `/library`
2. `/market`
3. `/reviews/new`
4. `/reviews/[runId]`

## 提交策略

1. 基础设施与共享能力：1 个 commit
2. library 子系统：1 个 commit
3. 其余页面：每页或每个强耦合面板 1 个 commit
4. 最终清理：1 个 commit

推荐 commit message 模式：

- `refactor: add shared shadcn migration primitives`
- `refactor: migrate library workspace off antd`
- `refactor: migrate reviews new page off antd`
- `chore: remove antd dependency and cleanup residual styles`

## 额外注意事项

1. 任何使用 `message.useMessage()` 的文件，迁移后必须同步删除 `contextHolder`。
2. `Select` 不能继续按旧稿写成“直接换成 shadcn Select”；所有多选和搜索场景都必须走复用组件。
3. `FolderTree` 不能简单参考 `skill-editor/FolderNav.tsx` 直接重写；最多只复用视觉风格。
4. `reviews/[runId]` 和 `kb` 是最后收口的高风险页面，不要在前面阶段低估工作量。
5. 最终验收不是“页面能打开”，而是“零残留 + build 通过 + 关键流转走通”。
