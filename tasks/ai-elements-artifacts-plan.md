# AI Elements Artifacts 集成计划（V1）

## 1. 目标与范围

### 1.1 目标

在现有 `ReactMarkdown + remark-gfm` 渲染链路不变的前提下，为所有 LLM 输出核心场景提供统一 artifacts 体验：

- 代码块语法高亮（Shiki）
- 代码复制
- 右侧 Artifact 面板查看（Code / HTML）
- 移动端可用（非固定分栏）

### 1.2 一期范围（必须完成）

覆盖以下 3 个页面，并且**三处都支持右侧面板**：

1. Chat：`src/app/(reviewer)/chat/[sessionId]/page.tsx`
2. Skill Studio AI Create：`src/app/(admin)/skill-studio/ai-create/page.tsx`
3. Skill Editor TestRunner：`src/components/skill-editor/TestRunner.tsx`

### 1.3 非目标（一期不做）

- 不替换为 MessageResponse / Streamdown
- 不引入 Reasoning 渲染链路（`<think>`）
- 不改后端流协议

---

## 2. 技术栈与现状

- Next.js 14.2.16 + React 18.3.1 + TypeScript + Tailwind 3
- AI SDK：`@ai-sdk/react` ^1.2.12，`ai` ^4.3.19
- Markdown：`react-markdown` ^9 + `remark-gfm` ^4
- UI：shadcn/ui（`cssVariables: false`）+ AntD

当前痛点：

- fenced code block 无高亮、无复制
- Tool JSON 仅 `<pre>`，可读性差
- 无统一 artifact 侧栏能力
- TestRunner 输出为纯文本，无法按代码语义查看

---

## 3. 页面能力矩阵（一期验收基线）

| 页面 | Markdown 高亮 | Tool JSON 高亮 | 右侧 Artifact 面板 | HTML 预览 |
|---|---|---|---|---|
| Chat | 是 | 是 | 是 | 是（严格沙箱） |
| Skill Studio AI Create | 是 | 是 | 是 | 是（严格沙箱） |
| TestRunner | 是 | N/A | 是 | 是（严格沙箱） |

说明：一期“全场景 artifacts”定义以上矩阵为准，避免范围歧义。

---

## 4. 依赖与可复现策略

## 4.1 新增依赖

```bash
cd frontend
npm install shiki
```

## 4.2 AI Elements 组件来源固定（禁止 `@latest`）

不使用 `npx ai-elements@latest` 作为实施命令。采用固定基线：

- 基线来源：AI Elements `v1.8.4`（或明确 commit SHA）
- 组件以 vendor 方式落到 `src/components/ai-elements/*`
- 每个 vendor 文件头部加注释：来源 tag/commit + 拉取日期

示例注释：

```ts
// Source: vercel/ai-elements v1.8.4 (commit: <sha>)
// Imported on: 2026-03-05
```

---

## 5. 组件与接口设计

## 5.1 新增文件

1. `src/components/ai-elements/code-block.tsx`
2. `src/components/ai-elements/artifact.tsx`
3. `src/components/ai-elements/web-preview.tsx`
4. `src/components/chat/MarkdownRenderer.tsx`
5. `src/components/chat/CodeArtifact.tsx`
6. `src/components/chat/ArtifactPanel.tsx`
7. `src/components/chat/useArtifactPanel.ts`（可选，用于三页面复用）

> 一期不新增 `reasoning.tsx` / `ReasoningBlock.tsx`。

## 5.2 关键类型

```ts
export type ArtifactPanelData = {
  id: string;
  type: "code" | "html";
  code: string;
  language: string; // 无 language 时统一为 "text"
  title?: string;
  source: "chat-message" | "chat-tool" | "studio-message" | "studio-tool" | "test-runner";
  truncated?: boolean;
};
```

```ts
type MarkdownRendererProps = {
  content: string;
  enableArtifactPanel?: boolean;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  className?: string;
};
```

```ts
type CodeArtifactProps = {
  code: string;
  language?: string;
  title?: string;
  showOpenInPanel?: boolean;
  onOpenInPanel?: (data: ArtifactPanelData) => void;
  maxInlineChars?: number;
};
```

---

## 6. 性能预算与降级策略（强约束）

## 6.1 阈值

- `INLINE_HIGHLIGHT_MAX_CHARS = 20_000`
- `PANEL_MAX_CHARS = 200_000`
- `STREAM_RENDER_DEBOUNCE_MS = 120`（TestRunner 运行中）
- `LARGE_JSON_COLLAPSE_THRESHOLD = 8_000`（Tool JSON 默认折叠）

## 6.2 规则

1. 代码块长度 `<= INLINE_HIGHLIGHT_MAX_CHARS`：正常 Shiki 高亮。
2. 超过 inline 阈值：
   - 聊天气泡内显示截断文本 + 提示 + “在面板中打开”。
   - 避免在气泡内做重高亮。
3. 面板内内容 `> PANEL_MAX_CHARS`：
   - 截断并明确标记“已截断显示”。
   - 复制支持“当前可见内容”；下载文件名含 `-truncated` 后缀。
4. TestRunner 流式输出中：
   - 运行中使用轻量 `<pre>`（不高亮）。
   - 结束后一次性切换到 `MarkdownRenderer` 高亮。
5. Tool JSON 大于 `LARGE_JSON_COLLAPSE_THRESHOLD`：默认折叠。

---

## 7. 安全策略（HTML 预览）

HTML 预览默认严格沙箱：

- `iframe sandbox=""`（不加 `allow-scripts`）
- `srcDoc` 注入 CSP（最小权限）：
  - `default-src 'none'`
  - `img-src data:`
  - `style-src 'unsafe-inline'`

一期不提供“执行脚本模式”切换。

---

## 8. 详细实施步骤

## Step 1: 引入 vendor 组件与样式适配

- 将 `CodeBlock / Artifact / WebPreview` 拷贝到 `src/components/ai-elements/`
- 统一样式：
  - `rounded-xl`、`border-zinc-200`、`bg-zinc-50`
  - 主题：`github-light`
- 处理 `cssVariables: false`：移除 `hsl(var(--...))` 依赖，改用 Tailwind 类

## Step 2: 落地 `MarkdownRenderer`

核心规则：**所有 `!inline` 代码块都走 `CodeArtifact`**，language 缺失回退 `text`。

```tsx
code({ inline, className, children }) {
  const raw = String(children ?? "").replace(/\n$/, "");
  if (inline) return <code className={className}>{children}</code>;

  const match = /language-([\w-]+)/.exec(className || "");
  const language = match?.[1] || "text";

  return (
    <CodeArtifact
      code={raw}
      language={language}
      showOpenInPanel={enableArtifactPanel}
      onOpenInPanel={onOpenArtifact}
    />
  );
}
```

## Step 3: 落地 `CodeArtifact`

- Header：语言标签、复制按钮、在面板打开按钮
- 注入性能阈值逻辑（inline 截断）
- 统一输出 `ArtifactPanelData`

## Step 4: 落地 `ArtifactPanel`

- 支持 `code/html`
- Header：标题 + 复制 + 下载 + 关闭
- HTML 采用严格沙箱策略（第 7 节）
- Content 区可滚动，支持超长内容

## Step 5: Chat 页面集成

- 替换消息 Markdown 为 `MarkdownRenderer`
- Tool JSON `<pre>` 替换为 `CodeArtifact`
- 增加面板状态 `artifactData`
- 响应式布局：
  - `lg`：左右分栏（主区 `w-[55%]`，面板 `w-[45%]`）
  - `<lg`：面板改 `Dialog` 全屏覆盖（不使用固定 55/45）

## Step 6: Skill Studio AI Create 集成

- 同步替换消息/工具 JSON 渲染
- 增加 artifact 面板状态与打开逻辑
- 响应式同 Chat

## Step 7: TestRunner 集成

- 输出区在运行中保留轻量文本渲染
- 运行完成后切换到 `MarkdownRenderer`
- 支持从输出代码块“在面板打开”
- `<lg` 面板使用 `Dialog`

## Step 8: 视觉与交互统一

- 三页面按钮文案统一：`在面板中打开`
- 复制成功反馈统一（2s）
- 面板关闭后焦点回到触发按钮

---

## 9. 修改文件清单

### 9.1 需修改

1. `src/app/(reviewer)/chat/[sessionId]/page.tsx`
2. `src/app/(admin)/skill-studio/ai-create/page.tsx`
3. `src/components/skill-editor/TestRunner.tsx`

### 9.2 需新增

见第 5.1 列表。

---

## 10. 验证与验收

## 10.1 功能验收

1. 三页面 fenced code block 都有高亮与复制。
2. 无 language 的 fenced code 仍按块级渲染（language=`text`）。
3. 三页面都可打开右侧 artifact 面板。
4. Tool JSON 大内容默认折叠且可展开。
5. HTML 预览可显示静态内容，脚本不执行。
6. 移动端不出现固定 55/45 挤压布局，面板为全屏弹层。

## 10.2 性能验收

1. 大 JSON（>20k chars）不会导致输入卡顿。
2. TestRunner 流式运行中无明显掉帧，结束后再高亮。
3. 面板超长内容渲染有上限与明确提示。

## 10.3 工程验收

```bash
cd frontend
npx tsc --noEmit
npm run build
```

---

## 11. 风险与缓解

| 风险 | 缓解 |
|---|---|
| vendor 组件漂移 | 固定 AI Elements tag/commit，文件头记录来源 |
| Shiki 包体与计算开销 | 设置 inline/panel 双阈值 + 流式降级渲染 |
| 移动端体验退化 | `<lg` 全屏弹层，不用固定分栏 |
| HTML 注入风险 | 严格沙箱 + 最小 CSP，不启用脚本 |
| 样式体系冲突（Tailwind/AntD） | 组件类名隔离，避免依赖 CSS variables |

---

## 12. 默认决策（避免实现阶段二次拍板）

1. 一期三页面都接入右侧面板（Chat/Studio/TestRunner）。
2. HTML 预览默认严格沙箱，不执行脚本。
3. 一期不做 Reasoning/streamdown。
4. 大文本策略按第 6 节阈值执行，阈值作为常量集中管理。
