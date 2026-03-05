# Chat UI 迁移到 AI Elements

## Context

用户在 Chat 界面体验差：内容生成慢、页面卡顿甚至白屏。根因分析：
1. **消息全量渲染**：无虚拟滚动，50+ 消息时所有 DOM 全部 re-render
2. **MessageBubble 无 React.memo**：任何 state 变化触发全部消息重渲染
3. **Shiki 阻塞主线程**：大代码块 codeToTokens() 50-200ms
4. **react-markdown 同步解析**：每次 re-render 重新解析所有 Markdown
5. **ChatView 10+ state 共享**：开模型选择器 → 所有消息 re-render

**决策**：用 [Vercel AI Elements](https://github.com/vercel/ai-elements)（v1.8.4）渐进式替换性能关键组件。AI Elements 是 Vercel 官方组件库，基于 shadcn/ui，与项目已有的 `@ai-sdk/react` v4 + Tailwind 原生兼容。

## 迁移范围

### 替换的组件

| 当前组件 | AI Elements 替换 | 性能收益 |
|---------|-----------------|---------|
| `messages.map()` 全量渲染 | `Conversation` + `ConversationContent` | 自动滚动管理、scroll button |
| `MessageBubble`（无 memo） | `Message` + `MessageContent` + `MessageResponse` | 内置流式 Markdown、不完整块修复 |
| `MarkdownRenderer`（react-markdown 同步） | `MessageResponse`（内置 remark-gfm + KaTeX） | 流式 Markdown 解析、不完整代码块处理 |
| `CodeArtifact` + `code-block.tsx`（Shiki 阻塞） | `CodeBlock` + 子组件 | `contentVisibility` 优化、内置 copy |
| `ToolInvocationCard`（JSON 三次解析） | `Tool` + `ToolHeader` + `ToolOutput` | 状态 badge、collapsible、结构化展示 |
| Textarea + 工具栏（自建） | `PromptInput` + 子组件 | 文件拖拽、模型选择、自动 resize |

### 保留不动的组件

| 组件 | 原因 |
|------|------|
| `ArtifactPanel.tsx` | 编辑模式 + Word/PDF 导出 — AI Elements 无等价功能 |
| `useArtifactPanel.ts` | 面板状态管理 |
| `KBSearchResults` | KB 搜索结果专用展示 |
| autoOpenedRef + hydratedRef | run_skill 自动打开 Artifact 逻辑 |
| 文件附件上传逻辑 | 与后端 API 深度耦合（uploadFiles → file_ids） |

## 实施步骤

### Phase 0: 安装 AI Elements（0.5 天）

```bash
cd frontend
npx ai-elements@latest
```

AI Elements 采用 shadcn/ui copy-paste 模型：组件源码复制到项目中（如 `components/ui/` 或 `components/ai-elements/`），可自由修改。

确认项目已有的 shadcn/ui 基础设施兼容（@radix-ui、tailwind CSS variables）。

### Phase 1: 替换消息渲染核心（1 天）

**改动文件**：`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

1. 用 `Conversation` + `ConversationContent` 替换外层 `<div ref={scrollRef}>` + 手动 auto-scroll
2. 用 `Message` + `MessageResponse` 替换 `MessageBubble` 组件
3. `MessageResponse` 内置流式 Markdown（替换 `MarkdownRenderer`），配置 `parseIncompleteMarkdown: true`
4. 保留 `MessageBubble` 中的 tool-invocation 分支，暂时不替换 ToolInvocationCard（Phase 3 做）
5. 保留 run_skill 自动打开 Artifact 的 useEffect 逻辑

**关键集成点**：
```tsx
// 消息渲染从
{messages.map((msg) => <MessageBubble key={msg.id} ... />)}
// 变为
<Conversation>
  <ConversationContent>
    {messages.map((msg) => (
      <Message key={msg.id} role={msg.role}>
        <MessageContent>
          {msg.parts?.map((part, i) => {
            if (part.type === "text") {
              return <MessageResponse key={i} content={part.text} />;
            }
            if (part.type === "tool-invocation") {
              return <ToolInvocationCard key={i} inv={part.toolInvocation} ... />;
            }
          })}
        </MessageContent>
      </Message>
    ))}
  </ConversationContent>
</Conversation>
```

### Phase 2: 替换代码高亮（1 天）

**改动文件**：
- `frontend/src/components/chat/CodeArtifact.tsx`（可能整体替换）
- `frontend/src/components/chat/code-block.tsx`（可能整体替换）

1. 用 AI Elements 的 `CodeBlock` 替换自建的 Shiki 高亮逻辑
2. `CodeBlock` 使用 `contentVisibility` CSS 优化，不在视口外的代码块不渲染
3. 内置 `CodeBlockCopyButton`，替换自建 copy 逻辑
4. `MessageResponse` 的 Markdown 渲染中，代码块自动使用 `CodeBlock`（通过 `components` prop 配置）
5. **注意**：AI Elements CodeBlock 也用 Shiki，但有 `contentVisibility` 优化。如果仍有性能问题，后续可考虑加 Web Worker

### Phase 3: 替换 Tool 展示（1 天）

**改动文件**：`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`（ToolInvocationCard 部分）

1. 用 `Tool` + `ToolHeader` + `ToolContent` + `ToolOutput` 替换 `ToolInvocationCard`
2. AI Elements Tool 组件内置 4 种状态展示（input-streaming / input-available / output-available / output-error）+ 状态 badge
3. **保留自定义逻辑**：
   - run_skill 格式化输出的特殊渲染（Markdown 渲染 / HTML 摘要 / "在面板中打开"按钮）
   - KB 搜索结果的专用展示（KBSearchResults）
   - autoOpenedRef 自动打开 Artifact 逻辑
4. 这些自定义逻辑通过 `ToolOutput` 的 `output` prop（接受 ReactNode）注入

### Phase 4: 替换输入框（0.5 天）

**改动文件**：`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`（Input area 部分）

1. 用 `PromptInput` 替换 Textarea + 工具栏
2. 用 `PromptInputActionMenu` 替换文件附件按钮
3. 用 `PromptInputSelect` 替换模型选择器 Popover
4. 用 `PromptInputSubmit` 替换发送/停止按钮（自动根据 status 切换图标）
5. **保留**：skills 浏览器 Popover、清空上下文按钮（作为额外的 PromptInputButton）
6. **保留**：`experimental_prepareRequestBody`（附件 file_ids 逻辑不变）

### Phase 5: 同步 AI Create 页面（0.5 天）

**改动文件**：`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

将 Phase 1-4 的 AI Elements 组件同步应用到 AI Create 页面。该页面更简单（无附件、无模型选择、无 skills 浏览器），改动量小。

## 关键文件

| 文件 | 行数 | 改动类型 |
|------|------|---------|
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | 974 | 重构核心 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 452 | 同步重构 |
| `frontend/src/components/chat/MarkdownRenderer.tsx` | 62 | 可能废弃（被 MessageResponse 替代） |
| `frontend/src/components/chat/CodeArtifact.tsx` | 97 | 可能替换 |
| `frontend/src/components/chat/code-block.tsx` | 418 | 可能废弃 |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 175 | **保留不动** |
| `frontend/src/components/ai-elements/artifact.tsx` | — | **保留不动**（ArtifactPanel 的骨架） |

## 风险与缓解

| 风险 | 缓解 |
|------|------|
| AI Elements Conversation 无虚拟滚动 | 文档确认无虚拟滚动，但 auto-scroll + contentVisibility 已能改善。如不够，后续加 @tanstack/react-virtual |
| CodeBlock 仍用 Shiki（可能仍有主线程阻塞） | contentVisibility 确保不在视口的代码块不触发高亮。如仍有问题，可 fork CodeBlock 加 Web Worker |
| PromptInput 的文件附件与后端 API 耦合 | 保留 experimental_prepareRequestBody，PromptInput 只负责 UI，上传逻辑不变 |
| MessageResponse 的 Markdown 渲染可能与当前 MarkdownRenderer 输出不完全一致 | MessageResponse 支持 components prop 自定义渲染，可微调 |

## 验证

1. `npx ai-elements@latest` 安装成功
2. `tsc --noEmit` 无错误
3. **性能**：50+ 条消息会话打开无白屏（<1s）
4. **流式**：streaming 输出渲染流畅，无卡顿
5. **Markdown**：表格、代码块、列表正确渲染
6. **Tool call**：run_skill 自动打开 Artifact，KB 搜索结果正常展示
7. **Artifact**：编辑、复制、Word/PDF 导出功能保留
8. **附件**：文件上传、显示、随消息发送正常
9. **模型**：切换模型功能正常
10. **停止**：streaming 阶段停止按钮正常
11. **重试**：错误栏重试按钮（reload）正常
12. 后端测试无回归
