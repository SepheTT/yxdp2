# Artifact 面板集成 Plate.js 编辑器 Plan

> 目标不是“一步到位上富文本 + AI”，而是用分阶段方式把 Markdown artifact 从 `react-markdown + textarea` 平滑迁移到 Plate.js，优先控制共享组件风险和导出稳定性。

## 背景

当前 `ArtifactPanel` 的 Markdown 分支有三个明显问题：

- 阅读体验是 `react-markdown`，编辑体验却退化成纯 `textarea`
- `editedCode` 同时承担渲染源、复制源、原格式下载源、Word/PDF 导出源，状态职责混乱
- 导出依赖手写 `markdownToHtml()`，对嵌套列表、代码块、复杂表格支持较弱

同时，`ArtifactPanel` 不是 reviewer chat 的局部组件，而是共享组件，至少覆盖：

- Reviewer Chat
- Skill Run 页
- Skill Studio 的测试/预览链路
- Skill Editor/TestRunner 的 artifact 预览

因此本方案以“先拆 source of truth，再逐步替换 Markdown 分支”为核心，不做一次性大切换。

## 目标

用 Plate.js 逐步替换 artifact 面板里的 Markdown 阅读和编辑能力，最终获得：

1. 更稳定的 Markdown 导入/导出链路
2. 所见即所得编辑体验
3. 保持 HTML artifact / Code artifact 现有行为不变
4. 保持现有导出能力，并逐步提升导出质量
5. AI 编辑能力作为最后一阶段可选开启，而不是首批绑定

## 不改的部分

- HTML artifact：继续走 iframe 沙箱渲染
- Code artifact：继续走 `CodeArtifact` + Shiki
- `parseArtifacts.ts`、`wrapHtmlArtifact.ts`、`useArtifactMessaging.ts`、`detectExternalResources.ts`
- chat 消息气泡中的 `MarkdownRenderer.tsx`
- 后端 artifact 识别、stored html artifact 拉取链路

---

## 一、消费方矩阵

先冻结共享组件在各入口的预期行为，避免实现时行为漂移。

| 入口页面 | 当前用途 | 状态重构后 | 只读渲染 | 编辑态 | 导出 / AI |
|----------|----------|------------|----------|--------|-----------|
| Reviewer Chat | 查看/编辑 Markdown artifact | 保持 legacy | Plate 只读 | 可编辑 Plate | 新导出链路 / 可选 AI |
| Skill Run 页 | 查看结果 | 保持 legacy | Plate 只读 | 仍只读 | 新导出链路 / 不开 AI |
| Skill Studio/TestRunner | 查看结构化输出 | 保持 legacy | Plate 只读 | 可编辑 Plate | 新导出链路 / 不开 AI |
| Skill Editor 预览 | 预览 artifact | 保持 legacy | Plate 只读 | 保持只读 | 如需导出再接入 / 不开 AI |

统一通过 `ArtifactPanel` 传入 `markdownMode` 控制：

```ts
type MarkdownMode =
  | "legacy"
  | "plate-readonly"
  | "plate-edit"
  | "plate-edit-with-ai";
```

默认策略：

- Reviewer Chat：`plate-edit`
- Skill Run：`plate-readonly`
- Skill Studio/TestRunner：`plate-edit`
- 其他未明确入口：先走 `plate-readonly`

---

## 二、Source of Truth 状态模型

迁移前先解决 `ArtifactPanel` 里的状态耦合问题。

### 2.1 当前问题

当前实现中：

- `editedCode` 是唯一主状态
- `displayCode` 是 200k 截断视图
- 复制、原格式下载、Word 导出、PDF 导出都直接依赖 `editedCode`

这会导致：

- 大文档一旦切编辑模式，可能只基于截断内容编辑
- “导出当前版本”和“下载原始 Markdown”无法稳定区分
- 引入富文本编辑器后，Markdown / HTML / 编辑器 doc 没有清晰边界

### 2.2 新状态模型

```ts
interface ArtifactMarkdownState {
  sourceMarkdown: string;      // 后端返回的完整原始 Markdown，永不被编辑覆盖
  editorValue: Value | null;   // Plate editor value，作为编辑态 source of truth
  isDirty: boolean;            // 是否用户已编辑
  truncated: boolean;          // sourceMarkdown 是否超过安全阈值
}
```

导出与下载规则固定如下：

- 下载“原始版本”：
  始终下载 `sourceMarkdown`
- 下载“当前版本”：
  从 `editorValue` 序列化回 Markdown
- Word/PDF 导出：
  从 `editorValue` 转为受控 HTML，再走导出包装层
- 复制：
  默认复制“当前版本 Markdown”；只读模式下复制 `sourceMarkdown`

### 2.3 大文档保护

此处先**不冻结具体阈值**，避免没有数据前拍脑袋写死。

先冻结原则：

- `PANEL_MAX_CHARS = 200000` 继续作为展示截断上限
- Plate 初始化阈值由 Phase 0 性能基准决定
- Phase 2/3 实现时，只允许在“低于性能阈值”的文档上启用 Plate

Phase 0 必须在以下样本上测量：

- 10KB
- 50KB
- 100KB
- 200KB

测量指标：

- 初始化耗时
- 首次可交互时间
- 连续输入时的卡顿情况
- 滚动与选区操作是否明显掉帧

阈值决策规则：

- 选择“在基线机器上初始化和交互都可接受”的最大档位
- 若 100KB 以上明显不稳，则首版编辑阈值下调
- 若 200KB 仍稳定，可将 Plate 只读阈值和编辑阈值分开配置

---

## Phase 0：Plate 可行性验证（必须先过）

任何正式接入前，先做 5 个 PoC 验证，未通过不得进入开发。

### 0.1 Markdown round-trip 保真

选取 10 个真实 Markdown artifact 样本，覆盖：

- 标题层级
- GFM 表格
- 有序/无序列表
- 嵌套列表
- 代码块（带语言）
- 中文正文
- 引用块

验证链路：

```text
Markdown -> Plate value -> Markdown
```

通过标准：

- 标题、表格、列表结构不丢失
- 代码块语言标注保留
- 允许的差异仅限空格归一化、空行合并

冻结产物：

- 唯一 Markdown 插件组合
- 唯一 Markdown serializer / parser 方案

### 0.2 只读渲染稳定性

验证 Plate 只读渲染是否足以替代 `react-markdown`。

通过标准：

- 同一份 Markdown，在只读模式下不出现明显错位或样式退化
- 表格、代码块、列表渲染可接受
- reviewer chat 和 TestRunner 中打开 artifact 不出现 hydration / selection 异常

### 0.3 导出 HTML 质量

验证链路：

```text
Plate value -> exportHtml -> Word / PDF
```

通过标准：

- Word 中标题、表格、段落间距正确
- PDF 打印样式不比当前更差
- 代码块可读

### 0.4 依赖兼容性与体积评估

验证内容：

- 确认 Plate 目标版本是否兼容**当前仓库的实际版本**：
  - Next `14.2.16`
  - React `18.3.1`
- 若 Plate 最新版要求 React 19 / 更高 Next 版本，则二选一冻结：
  - pin 一个明确兼容 React `18.3.1` + Next `14.2.16` 的 Plate 版本
  - 单列“React/Next 升级”前置项目，不能混入本计划
- 首次加载体积是否可接受
- 编辑器是否需要动态 import 才能避免首屏膨胀

冻结产物：

- 依赖清单（含明确 Plate 版本）
- 是否采用 `dynamic(() => import(...), { ssr: false })`
- 是否拆包
- 是否需要单独的 React/Next 升级项目

### 0.5 性能基准与大文档阈值

验证内容：

- 在 10KB / 50KB / 100KB / 200KB Markdown 样本上测量 Plate 初始化和交互性能
- 对比只读模式与编辑模式的性能差异
- 验证是否需要“只读阈值”和“编辑阈值”两套配置

冻结产物：

- Plate 只读阈值
- Plate 编辑阈值
- 是否继续保留 legacy 大文档降级路径

### 0.6 PoC 产出物

- `poc/plate-artifact-demo/` 目录
- 10 份样本的 round-trip 报告
- 导出对比截图或说明
- 最终冻结的依赖与技术选择

决策门：

- 5 项核心验证全部通过：进入 Phase 1
- 只读通过但 round-trip 不稳定：只推进只读渲染，不推进编辑态
- 任意核心项失败：暂停 Plate 方案

---

## Phase 1：ArtifactPanel 状态重构

这一阶段不引入 Plate，只先把共享组件的状态和导出链路理顺。

### 1.1 重构状态

在 `ArtifactPanel` 中拆出：

- `sourceMarkdown`
- `isDirty`
- `markdownMode`
- 编辑器实例 ref 占位

移除“所有行为都依赖 `editedCode`”的隐式耦合。

### 1.2 重构导出接口

新增 `frontend/src/lib/artifact-export.ts`，统一导出转换层：

```ts
export function exportMarkdownToWordHtml(markdown: string): string;
export function exportEditorHtmlToWordHtml(html: string): string;
export function exportEditorHtmlToPrintHtml(html: string): string;
```

规则：

- Phase 1 仍允许 Markdown 走旧导出
- 先把 Word/PDF 导出逻辑从 `ArtifactPanel.tsx` 拆出去
- `ArtifactPanel` 只保留“选择哪条导出链路”的职责

### 1.3 增加双下载语义

Markdown artifact 的下载菜单改为两类：

- 原始版本（raw markdown）
- 当前版本（若未进入编辑态则等于原始版本）

这样后续接 Plate 后，用户不会丢失原始 artifact 文本。

### 1.4 增加 feature flag

新增前端开关：

```text
NEXT_PUBLIC_FEATURE_ARTIFACT_PLATE=false
```

开关行为：

- `false`：继续 legacy 路径
- `true`：允许进入 `plate-readonly` 或后续模式

---

## Phase 2：只读 Plate 渲染替换

这一步先替换“阅读器”，不替换“编辑器”。

### 2.1 新建 `PlateMarkdownRenderer`

新增：

- `frontend/src/components/chat/PlateMarkdownRenderer.tsx`

职责：

- 接收 Markdown 文本
- 转成 Plate value
- 用同一套初始化逻辑渲染 Plate
- 通过 `readOnly: boolean` 控制只读 / 编辑

```ts
interface PlateMarkdownRendererProps {
  markdown: string;
  readOnly: boolean;
  onValueChange?: (value: Value) => void;
  onReady?: (api: PlateArtifactApi) => void;
}
```

原因：

- Plate 本身支持 `readOnly` 模式
- 保持一套导入/序列化/插件初始化逻辑，避免维护 Viewer / Editor 两套分叉实现

### 2.2 `ArtifactPanel` Markdown 分支切换

Markdown 分支改成：

- 大文档：仍用 `MarkdownRenderer`
- feature flag 关闭：仍用 `MarkdownRenderer`
- feature flag 开启且文档安全：走 `PlateMarkdownRenderer(readOnly=true)`

这样在共享组件里先验证只读渲染，不引入编辑状态复杂度。

### 2.3 回归要求

必须验证以下行为完全不变：

- HTML artifact 仍走 iframe
- code artifact 仍走 `CodeArtifact`
- stored html artifact 的加载重试不受影响
- 面板开关、移动端 Dialog 行为不受影响

---

## Phase 3：可编辑 Plate 接入

只在 Phase 2 稳定后开启。

### 3.1 在同一组件上开启编辑态

不新增第二套编辑组件，继续复用：

- `frontend/src/components/chat/PlateMarkdownRenderer.tsx`

Phase 3 仅把 `readOnly` 从 `true` 切到 `false`，并补齐：

- `onValueChange`
- `serializeToMarkdown()`
- `serializeToHtml()`

### 3.2 编辑模式启用范围

首批只在两处启用：

- Reviewer Chat
- Skill Studio/TestRunner

其余入口继续只读。

### 3.3 编辑能力范围

首批只启用：

- 段落 / 标题
- 列表
- 表格
- 引用块
- 代码块
- 加粗 / 斜体 / 行内代码

首批明确不做：

- AI
- slash command
- 拖拽排序
- 协同编辑
- 图片上传

### 3.4 原格式下载与复制

冻结行为：

- 当前版本下载：`Plate value -> Markdown`
- 当前编辑版本（HTML）：`Plate value -> exportHtml`
- 原始版本下载：`sourceMarkdown`
- 复制按钮：在编辑模式复制当前版本 Markdown

下载菜单固定为三项：

1. 原始 Markdown
2. 当前编辑版本（Markdown）
3. 当前编辑版本（HTML）

原因：

- 当 Markdown 序列化出现边界差异时，用户仍可下载当前编辑版本的 HTML 作为 fallback
- 保留原始 Markdown，避免用户丢失后端原文

---

## Phase 4：导出链路切换

编辑态稳定后，再把 Word/PDF 导出切换到新链路。

### 4.1 新导出 source of truth

冻结为：

```text
Plate value -> exportHtml -> Word/PDF
```

不允许：

- 从编辑器 DOM 直接抓取页面 HTML
- 直接复用面板内部渲染节点

### 4.2 导出转换层要求

导出 HTML 只允许白名单节点：

- `h1`-`h6`
- `p`
- `ul` / `ol` / `li`
- `blockquote`
- `table` / `thead` / `tbody` / `tr` / `th` / `td`
- `pre` / `code`
- `strong` / `em` / `br`

转换层职责：

- 统一字体、间距、行高
- 为 table 注入边框样式
- 为 code block 注入等宽字体和背景
- 移除 editor-only 属性和 class

### 4.3 回退机制

若当前 artifact 未进入编辑态，允许保留旧导出链路作为兜底。

即：

- 编辑态：新导出链路
- 只读态：可配置走旧导出或新导出

默认先保持：

- 只读态继续旧链路
- 编辑态使用新链路

---

## Phase 5：可选 AI 编辑能力

AI 单独成阶段，避免首批把风险绑死。

### 5.1 启用前提

只有在以下条件全部满足后才允许推进：

- Plate 编辑态已稳定 1 个迭代
- 新导出链路已稳定
- Markdown round-trip 在真实样本上没有新增回归
- 后端 Redis rate limit 中间件或等价机制已实现并可复用
- AI 接口合同已冻结，包括响应协议、错误响应 schema、超时值、审计落表位置

### 5.2 后端接口

新增：

- `POST /api/v1/chat/ai-edit`

请求字段：

- `selected_text`
- `instruction`
- `context_before`
- `context_after`
- `session_id`（可选，用于审计）

约束：

- `selected_text <= 4000 chars`
- `instruction <= 200 chars`
- 上下文各自上限 2000 chars

### 5.3 前端接入方式

不在首版强绑定 Plate 的官方 AI 插件。

优先方案：

- 自己实现 selection toolbar
- 调本项目自定义 `/ai-edit`
- 以“替换选区文本”方式落回 Plate transaction

原因：

- 这样更容易和现有认证、header、错误处理、审计对齐
- 比直接绑定第三方 AI completion 协议更可控

### 5.4 首批 AI 能力

只做 4 个固定动作：

- 改写
- 扩写
- 翻译
- 修正语法

首批不做：

- slash command
- 自由续写
- 全文总结
- 多步 agent 式编辑

---

## 测试计划

### 测试框架冻结

- 单元测试：Vitest（本计划内补 `devDependency` 和脚本）
- 组件测试：Playwright component test
- E2E：Playwright

说明：

- 仓库当前已有 Playwright 相关 lock 依赖和产物目录，默认继续沿用
- 若 Playwright component test 落地成本超出预期，需单列调整，不得在执行中临时省略组件测试

### 单元测试

- Markdown -> Plate -> Markdown round-trip
- `artifact-export.ts` 的节点转换
- 大文档降级判断
- 下载“原始版本 / 当前版本”分流逻辑

### 组件测试

- `ArtifactPanel` 在 `plate-readonly` 模式渲染 Markdown
- `ArtifactPanel` 在 `plate-edit` 模式进入编辑态
- 大文档仍使用 legacy renderer
- HTML / code artifact 回归

### E2E 测试

- Reviewer Chat 打开 Markdown artifact，进入编辑，导出 Word
- Skill Run 页打开 Markdown artifact，只读渲染正常
- TestRunner 打开 Markdown artifact，可编辑但无 AI
- 关闭 feature flag 后，全链路回到 legacy 行为

### AI 阶段额外测试

- 选区替换成功
- Abort / 超时处理
- 401/429/500 提示
- Reject 后恢复编辑前内容

---

## 上线与回滚

### 上线顺序

1. 合入 Phase 1，flag 关闭
2. 打开 Phase 2 只读渲染，先给内部环境
3. 稳定后开启 Phase 3 编辑态，仅 reviewer chat + TestRunner
4. 稳定后切 Phase 4 导出
5. 最后单独评估是否要开 Phase 5 AI

### 回滚策略

- 任意阶段只需关闭 `NEXT_PUBLIC_FEATURE_ARTIFACT_PLATE`
- 若 Phase 3/4 已上线，保留 legacy 代码路径至少 1 个版本周期
- AI 如上线，单独用后端 feature flag 控制，不与 Plate 本体绑定

---

## 改动域清单

| 域 | 涉及文件 | 说明 |
|----|----------|------|
| 前端组件 | `ArtifactPanel.tsx`, `PlateMarkdownRenderer.tsx`(新) | 同一组件覆盖只读/编辑两种 Plate 模式 |
| 前端 lib | `artifact-export.ts`(新), `api.ts` | 导出层、AI 客户端 |
| 前端状态 | `useArtifactPanel.ts` 及调用方 | 共享面板模式和入口控制 |
| 前端配置 | `frontend/package.json`, feature flag, Playwright/Vitest 配置 | Plate 依赖、灰度开关、测试框架 |
| 后端 API | `backend/app/api/v1/chat.py` | Phase 5 的 `/ai-edit` |
| 后端 schema | `backend/app/schemas/*` | AI 编辑请求模型 |
| 测试 | 组件测试 + artifact e2e | 分阶段覆盖回归 |

---

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| Plate 目标版本与 React 18.3 / Next 14.2 不兼容 | 方案前提不成立 | Phase 0.4 先冻结兼容版本；若需 React 升级则单列项目 |
| Plate 接入体积偏大 | 首屏负担上升 | 只读/编辑拆包，必要时 dynamic import |
| Markdown round-trip 仍有细节偏差 | 当前版本下载失真 | 始终保留“下载原始版本” |
| 共享组件行为漂移 | 不同入口体验分叉 | 先冻结消费方矩阵，再按矩阵推进 |
| 大文档卡顿 | 编辑体验不稳定 | 通过 10/50/100/200KB 基准测试定阈值，不预设固定值 |
| AI 与鉴权/协议耦合复杂 | 联调返工 | AI 单列后置阶段，不和 Plate 首版绑定，且要求先有可复用限流机制 |

---

## 执行顺序与工期建议

```text
Phase 0 PoC                1-2 天
Phase 1 状态重构           1-2 天
Phase 2 只读渲染替换       1-2 天
Phase 3 编辑态接入         2-3 天
Phase 4 导出切换           1-2 天
Phase 5 AI（可选）         2-3 天
```

建议收口方式：

- 先把 Phase 0-2 做完，再判断是否继续 Phase 3-5
- 不把 AI 和 Plate 本体打包为一个必须同时上线的大项目
