# Chat 页面性能优化

## Context

Chat 页面（974 行）在消息较多或流式输出时卡顿、白屏。根因：
1. `MessageBubble` 无 `React.memo`，任何 ChatView state 变化触发全部消息重渲染
2. `modelOpen`/`skillsOpen`/`skillSearch` 等 Toolbar state 在 ChatView 顶层，变化时触发消息列表 re-render
3. `ToolInvocationCard` 无 memo，内含 3 次 JSON 解析每次都重新执行

## 改动范围

| 文件 | 改动 |
|------|------|
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | memo 化 + 提取子组件 |
| `frontend/src/components/chat/ChatInputArea.tsx` | **新建**：从 ChatView 提取输入区域 |
| `frontend/src/components/chat/code-block.tsx` | content-visibility + 大代码块降级 |

不新建过多文件，InputToolbar 内联在 ChatInputArea 中即可。

## Step 1: MessageBubble 加 React.memo

`page.tsx` 第 645 行的 `MessageBubble` 改为 `React.memo` 包装：

```tsx
const MessageBubble = React.memo(function MessageBubble({
  message, onOpenArtifact, autoOpenedRef, hydratedRef
}: { ... }) {
  // 现有逻辑不变
}, (prev, next) => {
  // 其他 props 都是稳定引用（useCallback / useRef），只需比较 message
  if (prev.message === next.message) return true;
  if (prev.message.id !== next.message.id) return false;

  const prevParts = prev.message.parts || [];
  const nextParts = next.message.parts || [];
  if (prevParts.length !== nextParts.length) return false;

  // 逐 part 比较关键渲染信号，覆盖中间位置的 tool 结果变化
  for (let i = 0; i < prevParts.length; i++) {
    const pp = prevParts[i];
    const np = nextParts[i];
    if (pp.type !== np.type) return false;
    if (pp.type === "text" && np.type === "text") {
      if (pp.text !== np.text) return false;
    }
    if (pp.type === "tool-invocation" && np.type === "tool-invocation") {
      if (pp.toolInvocation?.state !== np.toolInvocation?.state) return false;
      if (pp.toolInvocation?.toolCallId !== np.toolInvocation?.toolCallId) return false;
    }
  }

  // fallback: content 字段变化也需要 re-render
  if (prev.message.content !== next.message.content) return false;

  return true;
});
```

**关键验证**：`onOpenArtifact` 来自 `useArtifactPanel()` 的 `useCallback([], [])`（`useArtifactPanel.ts:27`），引用稳定。`autoOpenedRef` 和 `hydratedRef` 是 `useRef`，引用稳定。所以只需关注 `message` 的比较。

## Step 2: ToolInvocationCard 加 React.memo

`page.tsx` 第 706 行的 `ToolInvocationCard` 同样包装：

```tsx
const ToolInvocationCard = React.memo(function ToolInvocationCard({
  inv, onOpenArtifact, autoOpenedRef, hydratedRef
}: { ... }) {
  // 现有逻辑不变
}, (prev, next) => {
  return (
    prev.inv.toolCallId === next.inv.toolCallId &&
    prev.inv.state === next.inv.state &&
    prev.onOpenArtifact === next.onOpenArtifact
  );
});
```

`inv.state` 从 `"call"` → `"result"` 变化时需要 re-render，其余时刻跳过。

## Step 3: 提取 ChatInputArea 组件

将 ChatView 中的整个输入区域（Toolbar + 附件列表 + 输入框 + 发送按钮）提取为独立组件，把 3 个 Toolbar state 下沉：

```tsx
// ChatInputArea.tsx
const ChatInputArea = React.memo(function ChatInputArea({
  // 从 ChatView 传入的稳定 props
  input, onInputChange, onSubmit, onStop,
  status,
  models, currentModel,
  skills,
  attachedFiles, onFileSelect, onRemoveFile, fileInputRef,
  onClearContext, messagesLength,
  onModelChangeInChat,  // ChatView 中 setCurrentModel 的 useCallback 包装
}: { ... }) {
  // UI-only state 完全在子组件内
  const [modelOpen, setModelOpen] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [skillSearch, setSkillSearch] = useState("");

  // 模型选择、技能选择的事件处理也在子组件内实现
  const filteredSkills = useMemo(() =>
    skills.filter(s => s.name.includes(skillSearch) || s.display_name?.includes(skillSearch)),
    [skills, skillSearch]
  );

  const handleModelChange = useCallback((model: string) => {
    onModelChangeInChat(model);
    setModelOpen(false);
  }, [onModelChangeInChat]);

  const handleSkillSelect = useCallback((skill: ...) => {
    // 插入 /skill_name 到 input
    setSkillsOpen(false);
    setSkillSearch("");
  }, []);

  // 现有的 Toolbar + 附件 + 输入框 + 发送按钮 JSX
});
```

**职责边界**：`modelOpen`/`skillsOpen`/`skillSearch` 及其派生逻辑（`filteredSkills`、`handleModelChange`、`handleSkillSelect`）全部在 `ChatInputArea` 内实现。ChatView 只传入数据源（`models`、`skills`、`currentModel`）和一个稳定的 `onModelChangeInChat` 回调。

**效果**：用户点击模型选择器 → `modelOpen` 变化 → 只有 `ChatInputArea` re-render，消息列表完全不受影响。

**ChatView 中的变化**：
- 删除 `modelOpen`、`skillsOpen`、`skillSearch` 三个 useState
- 删除 `filteredSkills` useMemo
- 删除 `handleModelChange`、`handleSkillSelect` useCallback
- 新增 `onModelChangeInChat = useCallback((m) => setCurrentModel(m), [])` 传给子组件
- 输入区域替换为 `<ChatInputArea ... />`

## Step 4: ChatView 中稳定化传给子组件的回调

确保传给 `ChatInputArea` 的回调都用 `useCallback` 包装，避免 ChatInputArea 因父组件 re-render 而跟着重渲染：

```tsx
// 这些已有 useCallback：wrappedHandleSubmit, handleKeyDown, handleFileSelect, removeFile, handleClearContext
// useChat 返回的 handleInputChange 已稳定，直接传即可
// 需要新增：
const onModelChangeInChat = useCallback((model: string) => setCurrentModel(model), []);
```

注意：useChat 返回的 `handleInputChange` 已经是稳定引用，无需再包装。直接作为 `onInputChange` 传给 `ChatInputArea`。

## Step 5: 代码块 content-visibility + 异步高亮降级

memo + state 下沉解决的是「不必要的 re-render」，但 Shiki 阻塞主线程和 react-markdown 同步解析仍会导致首次渲染白屏。本步做最小化的主线程治理：

**5a. 代码块 CSS content-visibility**

在 `code-block.tsx` 的外层容器加 `content-visibility: auto`，让不在视口内的代码块跳过渲染和高亮：

```tsx
// code-block.tsx 外层 div
<div style={{ contentVisibility: 'auto', containIntrinsicSize: '0 200px' }}>
  {/* 现有的 Shiki 高亮逻辑 */}
</div>
```

**5b. 大代码块降级为纯文本**

超过 500 行的代码块不触发 Shiki 高亮，直接用 `<pre><code>` 渲染：

```tsx
const HIGHLIGHT_LINE_LIMIT = 500;
const lines = code.split('\n').length;
if (lines > HIGHLIGHT_LINE_LIMIT) {
  return <pre><code className="text-sm">{code}</code></pre>;
}
// 正常 Shiki 高亮
```

**改动文件**：`frontend/src/components/chat/code-block.tsx`

## 不做的事

| 项目 | 原因 |
|------|------|
| 虚拟滚动 | 消息动态高度实现复杂，memo + state 下沉 + content-visibility 后先看效果 |
| Shiki Web Worker | 改动大，content-visibility + 大块降级已能覆盖多数场景 |
| AI Create 页面优化 | 消息量少（通常 <20），优先级低 |

## 关键文件

| 文件 | 作用 |
|------|------|
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:645` | MessageBubble 定义 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:706` | ToolInvocationCard 定义 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:408-620` | 输入区域（将提取） |
| `frontend/src/components/chat/useArtifactPanel.ts:27` | openArtifact useCallback 确认 |
| `frontend/src/components/chat/code-block.tsx` | Shiki 高亮 + content-visibility |

## 验证

1. `tsc --noEmit` 无错误
2. 打开有 50+ 条消息的 Chat 会话 → 无白屏
3. 点击模型选择器/技能浏览器 → 消息区域不闪烁（React DevTools Profiler 确认无 re-render）
4. 流式输出时 → 只有最新消息更新，历史消息不 re-render
5. Tool call 状态变化（执行中 → 完成）→ 只有该 Tool 卡片更新
6. run_skill 自动打开 Artifact → 仍正常工作
7. 文件附件上传/删除 → 消息区域不 re-render
8. 重试按钮 → 正常工作
