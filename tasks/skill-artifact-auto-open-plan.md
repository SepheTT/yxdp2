# Skill 输出自动打开 Artifact 面板 + 可编辑 + 可下载

## Context

用户在 Chat 中执行 Skill（如"政府公文生成"），当前输出是 JSON 代码块，需要手动展开。用户期望 Claude Artifacts 体验：Skill 生成带格式内容（HTML/Markdown）→ 右侧自动弹出渲染后的预览面板 → 可在面板中编辑 → 编辑后可下载。

当前问题：
1. `run_skill` 返回 `{"skill_name":"...", "output":"..."}` 被当作 JSON 代码块展示
2. 没有格式检测（不知道输出是 HTML/Markdown/纯文本）
3. ArtifactPanel 是只读的，无编辑功能
4. 需要手动点"放大"按钮才能打开面板

## 改动范围

| 文件 | 改动 |
|------|------|
| `backend/app/llm/chat_tools.py` | `execute_run_skill` 返回值增加 `output_format` 字段 + 格式检测 + 提升截断上限 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | ToolInvocationCard 识别 run_skill 格式化输出 → 自动打开 Artifact 面板 |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 新增编辑模式（预览/编辑切换）+ 编辑后下载 |

## 实施步骤

### Step 1: 后端 — run_skill 输出格式检测

`backend/app/llm/chat_tools.py` 中 `execute_run_skill`：

```python
def _detect_output_format(text: str) -> str:
    """检测输出格式：html > markdown > text"""
    stripped = text.strip()
    # HTML: 包含常见 HTML 标签
    if re.search(r"<(?:html|div|table|h[1-6]|p|ul|ol|section|article)\b", stripped, re.IGNORECASE):
        return "html"
    # Markdown: 包含典型 Markdown 语法
    if re.search(r"(?:^#{1,6}\s|^\*\*|^\- |^\d+\.\s|```)", stripped, re.MULTILINE):
        return "markdown"
    return "text"
```

修改返回值：
```python
output_format = _detect_output_format(output)

return json.dumps({
    "skill_name": row["skill_name"],
    "output": output,
    "output_format": output_format,  # 新增
}, ensure_ascii=False)
```

同时将 `MAX_OUTPUT` 从 4000 提升到 **16000**（格式化文档通常较长）。

### Step 2: 前端 — ToolInvocationCard 自动打开 Artifact

`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` 中 ToolInvocationCard：

当 `run_skill` 结果包含格式化输出时，自动调用 `onOpenArtifact`。

**去重策略**：在 ChatView 组件（或 ToolInvocationCard 外层）维护一个 `useRef<Set<string>>` 记录已触发过的 toolCallId。仅当 toolCallId 不在集合中时触发自动打开，触发后加入集合。这样历史消息回放、切换会话、组件重渲染都不会重复弹面板。

```typescript
// ChatView 级别维护去重集合
const autoOpenedRef = useRef<Set<string>>(new Set());

// 在 ToolInvocationCard 中，通过 props 传入 autoOpenedRef
useEffect(() => {
  if (inv.toolName !== "run_skill" || inv.state !== "result" || !onOpenArtifact) return;
  if (autoOpenedRef.current.has(inv.toolCallId)) return; // 已触发过，跳过
  try {
    const parsed = JSON.parse(resultText);
    if (!parsed?.output || !["html", "markdown"].includes(parsed.output_format)) return;
    autoOpenedRef.current.add(inv.toolCallId); // 标记已触发
    onOpenArtifact({
      id: `skill-${inv.toolCallId}`,
      type: parsed.output_format === "html" ? "html" : "markdown",
      code: parsed.output,
      language: parsed.output_format,
      title: parsed.skill_name || "技能输出",
    });
  } catch { /* ignore */ }
}, [inv.state, inv.toolName, inv.toolCallId, resultText, onOpenArtifact]);
```

注意：`type` 字段对 Markdown 输出使用 `"markdown"`（而非 `"code"`），ArtifactPanel 需新增 markdown 预览分支（见 Step 3）。

同时在 ToolInvocationCard 的展开区域，对 `run_skill` 结果不再显示 JSON 代码块，而是：
- 显示技能名称 Badge
- **Markdown 输出**：用 MarkdownRenderer 渲染 output
- **HTML 输出**：仅显示摘要文本（如"HTML 文档，共 N 字符"），不内联渲染（raw HTML 标签在 MarkdownRenderer 中不安全且无法正确渲染）
- 保留"在面板中打开"按钮（HTML 和 Markdown 均可点击在面板中查看完整渲染）
- **纯文本输出**：保持现有 JSON 代码块展示

### Step 3: ArtifactPanel 增加 Markdown 预览 + 编辑模式

`frontend/src/components/chat/ArtifactPanel.tsx`：

**类型扩展**：`ArtifactPanelData.type` 从 `"code" | "html"` 扩展为 `"code" | "html" | "markdown"`。

新增状态和切换：

```typescript
const [isEditing, setIsEditing] = useState(false);
const [editedCode, setEditedCode] = useState(data.code);

// data 变化时重置
useEffect(() => {
  setEditedCode(data.code);
  setIsEditing(false);
}, [data.id, data.code]);
```

Header 按钮区新增"编辑"按钮（Pencil 图标）：
- 点击切换 `isEditing` 状态
- 编辑中图标变为 Eye（预览）

内容区域（三种类型 × 两种模式）：

| type | 预览模式 (`!isEditing`) | 编辑模式 (`isEditing`) |
|------|------------------------|----------------------|
| `"html"` | iframe 渲染 `editedCode`（已有逻辑） | textarea 编辑 HTML 源码 |
| `"markdown"` | `MarkdownRenderer` 渲染 `editedCode` | textarea 编辑 Markdown 源码 |
| `"code"` | `CodeArtifact` 显示（已有逻辑） | textarea 编辑代码 |

```typescript
// 内容区域渲染逻辑
{isEditing ? (
  <textarea
    value={editedCode}
    onChange={(e) => setEditedCode(e.target.value)}
    className="w-full h-full min-h-[400px] p-4 font-mono text-sm resize-none border-0 focus:outline-none"
  />
) : data.type === "html" ? (
  <iframe srcDoc={`<!DOCTYPE html>...${editedCode}...`} ... />
) : data.type === "markdown" ? (
  <div className="p-4 overflow-auto h-full">
    <MarkdownRenderer content={editedCode} />
  </div>
) : (
  <CodeArtifact code={editedCode} language={data.language} />
)}
```

下载功能使用 `editedCode`（而非 `data.code`），确保下载的是编辑后的版本。Markdown 下载扩展名为 `.md`。

复制功能同样使用 `editedCode`。

### Step 4: TOOL_DISPLAY_NAMES 补充

Chat 页面的 `TOOL_DISPLAY_NAMES` 映射中添加：
```typescript
run_skill: "执行技能",
```

## 关键文件路径

| 文件 | 作用 |
|------|------|
| `backend/app/llm/chat_tools.py:208-289` | run_skill 执行器，需修改返回格式 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:689-761` | ToolInvocationCard，需增加自动打开逻辑 |
| `frontend/src/components/chat/ArtifactPanel.tsx` | Artifact 面板，需增加编辑模式 |
| `frontend/src/components/chat/useArtifactPanel.ts` | 面板状态管理（不需改动） |
| `frontend/src/components/chat/CodeArtifact.tsx` | 代码展示组件（不需改动） |

## 复用的现有代码

- `ArtifactPanel` 现有的 iframe HTML 预览（`srcDoc` + CSP sandbox）
- `MarkdownRenderer` 用于渲染 Markdown 输出
- `useArtifactPanel` hook 的 `openArtifact` 回调
- `CodeArtifact` 的 `panelData` 构造模式

## Part B: AI SDK 原生能力替换（useChat hook 改进）

### 背景

当前使用 `@ai-sdk/react` v1.2.12 + `ai` v4.3.19。经调研：
- `isLoading` 已标记 `@deprecated`，应迁移到 `status`（v1.2.12 已支持）
- `reload()` 已可用但未使用，可一行解构 + 加重试按钮
- `sendMessage` 是 v5.0 新 API，当前版本不存在，`experimental_prepareRequestBody` 暂保留

### 改动范围（追加）

| 文件 | 改动 |
|------|------|
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | `isLoading` → `status` + 解构 `reload` + 错误栏加重试按钮 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | `isLoading` → `status` + 解构 `reload` + 错误栏加重试按钮 |

### Step 5: isLoading → status 迁移

**Chat 页面** (`chat/[sessionId]/page.tsx`)：

useChat 解构替换：
```typescript
// Before
const { ..., isLoading, ... } = useChat({...});

// After
const { ..., status, reload, ... } = useChat({...});
```

所有 `isLoading` 引用替换为 `status` 表达式：

| 原代码 | 替换为 | 说明 |
|--------|--------|------|
| `isLoading` (思考状态条件) | `status === 'submitted'` | "正在思考..."仅在已提交、等待首个 token 时显示 |
| `disabled={isLoading}` (发送按钮等) | `disabled={status === 'submitted' \|\| status === 'streaming'}` | 提交中和流式阶段禁用，error 状态不锁死输入 |
| `{isLoading ? <停止按钮> : <发送按钮>}` | `{(status === 'submitted' \|\| status === 'streaming') ? <停止按钮> : <发送按钮>}` | 提交和流式阶段都显示停止按钮 |

**AI Create 页面** (`skill-studio/ai-create/page.tsx`)：

同样替换：
```typescript
// Before
const { ..., isLoading, ... } = useChat({...});

// After
const { ..., status, reload, ... } = useChat({...});
```

| 原代码 | 替换为 |
|--------|--------|
| `isLoading && messages.length > 0 && ...` (思考中) | `status === 'submitted' && messages.length > 0 && ...` |
| `disabled={isLoading \|\| !input.trim()}` | `disabled={(status === 'submitted' \|\| status === 'streaming') \|\| !input.trim()}` |

### Step 6: reload() 重试功能

**两个页面**都从 `useChat` 解构 `reload`（Step 5 中已包含）。

**Chat 页面**错误栏增加重试按钮：

**附件场景处理**：当前 `onFinish` 回调中会清空 `attachedFiles` 状态。但 `reload()` 重放的是最后一条 user message（已持久化到 messages 中），而 `experimental_prepareRequestBody` 只从 `attachedFiles` 状态读取 file_ids。因此需要：
- 在 `onError` 时 **不清空** `attachedFiles`（当前 `onFinish` 中清空，error 路径不触发 `onFinish`，所以实际已经保留了附件状态——需确认这一点）
- `reload()` 会重新走 `experimental_prepareRequestBody`，此时 `attachedFiles` 仍在，file_ids 能正确附带
- 如果 `onFinish` 在 error 时也触发了（`finishReason === "error"`），需要在该分支 **跳过** 清空附件逻辑

```typescript
// onFinish 中条件清空附件
onFinish: (_message, options) => {
  if (options.finishReason !== "error") {
    setAttachedFiles([]); // 仅成功时清空
  }
  if (options.finishReason === "error") {
    setStreamError("生成回复时出错，请重试");
  }
},
```

错误栏 UI：
```typescript
{(streamError || error) && (
  <div className="px-3.5 py-2.5 rounded-lg bg-red-50 text-red-600 text-sm mt-2 flex items-center justify-between">
    <span>{streamError || error?.message || "发生错误"}</span>
    <button
      onClick={() => { setStreamError(null); reload(); }}
      className="text-xs text-red-700 hover:text-red-900 underline ml-2 shrink-0"
    >
      重试
    </button>
  </div>
)}
```

**AI Create 页面**错误栏同样：
```typescript
{(streamError || error) && (
  <div className="px-4 py-2 bg-red-50 text-red-600 text-xs border-t border-red-100 flex items-center justify-between">
    <span>{streamError || error?.message}</span>
    <button
      onClick={() => { setStreamError(null); reload(); }}
      className="text-xs text-red-700 hover:text-red-900 underline ml-2 shrink-0"
    >
      重试
    </button>
  </div>
)}
```

### 不做的事（已评估但暂缓）

| 项目 | 原因 |
|------|------|
| `experimental_prepareRequestBody` → `sendMessage` | `sendMessage` 是 AI SDK v5.0 新 API，v4.x 不支持。升级 v5 是独立的大改动，暂保留现有方式 |
| 文件附件改用 `FileUIPart` | 当前自定义上传+引用逻辑与后端 API 深度耦合，改动成本高收益低 |

## 验证

1. 创建一个"政府公文生成"Skill，prompt 中要求输出 HTML 格式
2. 在 Chat 中执行该 Skill → 右侧自动弹出 Artifact 面板，显示渲染后的公文
3. 点击"编辑"按钮 → 切换到 HTML 源码编辑模式
4. 修改内容 → 点击"预览"按钮 → 看到更新后的渲染结果
5. 点击"下载"按钮 → 下载的文件包含编辑后的内容
6. 测试 Markdown 格式输出的 Skill → 同样自动打开面板
7. 测试纯文本输出的 Skill → 不自动打开面板（保持现有行为）
8. Chat 页面"正在思考..."仅在 `status === 'submitted'` 时显示（而非整个 streaming 阶段）
9. 流式输出阶段和已提交阶段都显示"停止"按钮
10. 错误栏显示"重试"按钮，点击后调用 `reload()` 重新生成
11. AI Create 页面同样验证 status + reload 行为
12. `tsc --noEmit` 无错误
13. 后端测试无回归
