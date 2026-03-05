# 修复聊天卡顿 + Artifact 导出 Word/PDF

## Context

用户在 AI Create 中创建公文 Skill 时，聊天界面频繁卡住不动。原因：
1. **前端**：`status === "streaming"` 阶段完全没有加载反馈，用户以为卡死
2. **后端**：线程池只有 4 个工作线程，同步 LLM 调用（90s）和数据库操作会耗尽线程，阻塞流式响应

此外，用户需要 Artifact 面板支持 Word (.doc) 和 PDF 格式下载。

## Part A: 修复聊天卡顿

### 改动范围

| 文件 | 改动 |
|------|------|
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | "思考中" 条件扩展到 streaming 阶段 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | 同上，streaming 阶段增加加载提示 |
| `backend/app/api/v1/skill_studio.py` | 线程池 4→16 + 工具级分级超时 + 超时日志 |
| `backend/app/core/database.py` | `get_conn()` 补充 `timeout=10` 连接获取超时 |

### Step 1: AI Create 页面 — 流式加载反馈

`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` 第 166 行：

```typescript
// Before
{status === "submitted" && messages.length > 0 && !messages[messages.length - 1]?.content && (
  <div ...>思考中...</div>
)}

// After — submitted 和 streaming 都显示
{(status === "submitted" || status === "streaming") && messages.length > 0 && !messages[messages.length - 1]?.content && (
  <div className="flex justify-start">
    <div className="bg-[#f5f5f0] text-zinc-400 px-4 py-3 rounded-xl text-sm flex items-center gap-2">
      <span className="animate-pulse">●</span>
      {status === "submitted" ? "思考中..." : "生成中..."}
    </div>
  </div>
)}
```

`!messages[messages.length - 1]?.content` 保证文本流入后提示自然消失。tool call 执行期间助手消息 content 为空，提示持续显示。

同时将 ToolResultCard 中工具执行中的静态 `●`（第 330 行）加上 `animate-pulse`。

### Step 2: Chat 页面 — 流式加载反馈

`frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` 第 388 行：

```typescript
// Before
{status === "submitted" && messages[messages.length - 1]?.role === "user" && (
  <div ...>正在思考...</div>
)}

// After
{(status === "submitted" || status === "streaming") &&
  messages[messages.length - 1]?.role === "user" && (
    <div className="flex items-center gap-2 text-zinc-400 text-sm">
      <span className="animate-pulse">●</span>
      {status === "submitted" ? "正在思考..." : "生成中..."}
    </div>
  )}
```

文本流入后 `messages[messages.length - 1]?.role` 变为 `"assistant"`，提示自然消失。

### Step 3: 后端 — 线程池扩容 + 工具级超时治理

`backend/app/api/v1/skill_studio.py`：

**3a. 线程池扩容**（第 49 行）：

```python
# Before
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=4, ...)
# After
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=16, ...)
```

与 `chat.py` 一致。

**3b. 工具级分级超时**（generate() 中，当前统一 100s）：

为不同工具设置更短的合理超时，避免慢任务长期占线程：

```python
TOOL_TIMEOUTS: dict[str, int | None] = {
    "preview_skill": 5,           # 纯计算，不涉及 I/O
    "create_skill_from_chat": 30, # 数据库操作
    "update_skill_prompt": 30,    # 数据库操作
    "test_skill_prompt": None,    # 运行时从 settings.llm_timeout_seconds + 10 派生
}
```

在 generate() 的 tool 执行循环中，替换固定 `tool_timeout` 为按工具名查表，`None` 值动态派生：

```python
configured = TOOL_TIMEOUTS.get(tc["name"], tool_timeout)
per_tool_timeout = (settings.llm_timeout_seconds + 10) if configured is None else configured
result = await asyncio.wait_for(
    loop.run_in_executor(...),
    timeout=per_tool_timeout,
)
```

这样 preview_skill 不会因为默认 100s 超时白白占线程，快速工具快速释放。

**3c. 不可取消任务的治理**：

`asyncio.wait_for` 超时后，底层线程中的同步任务不会被真正取消（Python ThreadPoolExecutor 限制），线程会继续占用直到自然返回。治理策略：

- **LLM 调用（`_call_completion_sync`）**：已有 `httpx.Client(timeout=90s)` 自身超时，线程最多占用 90s 后 httpx 会抛 `TimeoutError` 自行释放
- **数据库操作**：当前 `database.py` 的 `ConnectionPool` 未显式配置获取超时和语句超时。本次改动中为 `get_conn()` 补充 `timeout=settings.pg_timeout_seconds`（连接获取超时，配置驱动，默认 5s），并在 skill_studio 的数据库工具执行器中使用 `SET LOCAL statement_timeout = '15s'`（在显式事务块内生效，事务结束自动重置，不污染连接池中的会话状态）
- **隔离池**：当前 `test_skill_prompt`（长 LLM 调用）和 `preview_skill`（纯计算）共享同一个 16 线程池。如果后续并发成为问题，可拆分为独立池（LLM 池 8 线程 + 快速池 8 线程），但当前单用户场景下 16 线程足够，暂不拆分
- **监控**：在 tool 超时的 `except asyncio.TimeoutError` 分支中增加 `logger.warning`，记录工具名和耗时，便于后续排查

## Part B: Artifact 导出 Word/PDF

### 改动范围

| 文件 | 改动 |
|------|------|
| `frontend/src/components/chat/ArtifactPanel.tsx` | 下载按钮改为 DropdownMenu，新增 Word/PDF handler |

### 技术方案（零新依赖）

| 格式 | 方案 | 说明 |
|------|------|------|
| Word (.doc) | HTML + Word XML namespace → Blob 下载 | Word/WPS 原生支持打开带样式的 HTML，保留 inline style、字体、颜色 |
| PDF | sandboxed iframe + `srcdoc` + `print()` | 隔离脚本执行，浏览器原生打印，用户选"另存为 PDF"，零依赖 |

**为什么不用 `docx`/`jspdf` 库**：
- `docx` 库需要手动构建文档结构，无法直接消费 HTML（公文场景的 inline style 会丢失）
- `jspdf` + `html2canvas` 200KB+ 且中文字体支持差
- Word HTML 格式 (.doc) 是 MS Office 官方支持的导入格式，保真度高

### Step 4: 下载按钮改为格式选择菜单

复用已有的 `DropdownMenu` 组件（`@/components/ui/dropdown-menu`）：

```typescript
<DropdownMenu>
  <DropdownMenuTrigger asChild>
    <Button className="h-8 w-8 p-0 text-zinc-400 hover:text-zinc-700" size="sm" variant="ghost">
      <Download className="h-4 w-4" />
    </Button>
  </DropdownMenuTrigger>
  <DropdownMenuContent align="end">
    <DropdownMenuItem onClick={handleDownloadRaw}>
      原格式 (.{ext})
    </DropdownMenuItem>
    {data.type === "html" && (
      <>
        <DropdownMenuItem onClick={handleDownloadWord}>
          Word (.doc)
        </DropdownMenuItem>
        <DropdownMenuItem onClick={handleDownloadPDF}>
          PDF（打印）
        </DropdownMenuItem>
      </>
    )}
  </DropdownMenuContent>
</DropdownMenu>
```

Word/PDF 仅对 `type === "html"` 启用（公文场景）。Markdown/code 只提供原格式下载。

### Step 5: Word 导出实现

```typescript
const handleDownloadWord = useCallback(() => {
  const fullHtml = `<html xmlns:o="urn:schemas-microsoft-com:office:office"
    xmlns:w="urn:schemas-microsoft-com:office:word"
    xmlns="http://www.w3.org/TR/REC-html40">
    <head><meta charset="utf-8">
    <style>body { font-family: 仿宋, FangSong, serif; }</style>
    </head><body>${editedCode}</body></html>`;
  const blob = new Blob(['\ufeff' + fullHtml], { type: 'application/msword' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${data.title || 'artifact'}.doc`;
  a.click();
  URL.revokeObjectURL(url);
}, [data.title, editedCode]);
```

BOM (`\ufeff`) 确保 Word 正确识别 UTF-8 编码。

### Step 6: PDF 导出实现（安全隔离 + 正确时序）

**安全策略**：不直接 `window.open()` 注入 HTML（会绕过 sandbox，脚本可访问 `window.opener`）。改用隐藏 iframe + sandbox 渲染，onload 后触发打印。

```typescript
const handleDownloadPDF = useCallback(() => {
  const htmlDoc = `<!DOCTYPE html><html><head>
    <meta charset="utf-8"><title>${data.title || 'Artifact'}</title>
    <style>
      body { font-family: 仿宋, FangSong, serif; font-size: 16px; line-height: 2;
             max-width: 794px; margin: 0 auto; padding: 40px; }
      @media print { body { padding: 0; } }
    </style>
    </head><body>${editedCode}</body></html>`;

  const iframe = document.createElement('iframe');
  iframe.style.position = 'fixed';
  iframe.style.left = '-9999px';
  iframe.style.width = '794px';
  iframe.style.height = '1123px';
  // allow-same-origin: 使 contentWindow.print() 可调用
  // allow-modals: 允许 print() 弹出打印对话框
  // 不含 allow-scripts: 阻止 HTML 中的 <script> 和事件处理器
  iframe.setAttribute('sandbox', 'allow-same-origin allow-modals');

  // 使用 srcdoc 一次性赋值，onload 只触发一次（不会有 about:blank 首帧竞态）
  iframe.srcdoc = htmlDoc;

  iframe.onload = () => {
    const cleanup = () => {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
    };
    // 监听 afterprint 事件，用户完成打印/取消后再清理
    iframe.contentWindow?.addEventListener('afterprint', cleanup);
    // 兜底：60s 后强制清理（防止 afterprint 未触发）
    setTimeout(cleanup, 60_000);
    iframe.contentWindow?.print();
  };

  document.body.appendChild(iframe);
}, [data.title, editedCode]);
```

**安全保障**：
- `sandbox="allow-same-origin allow-modals"`：允许 print() 弹出对话框，但**不含 `allow-scripts`**，阻止脚本执行
- 使用 `srcdoc` 而非 `doc.write()`：iframe 直接从 srcdoc 加载，onload 只触发一次（无 about:blank 首帧竞态）
- 隐藏 iframe 不暴露给用户，打印后自动清理

## 关键文件路径

| 文件 | 作用 |
|------|------|
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx:166` | AI Create "思考中" 条件 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:388` | Chat "正在思考" 条件 |
| `backend/app/api/v1/skill_studio.py:49` | 线程池大小 |
| `frontend/src/components/chat/ArtifactPanel.tsx` | 下载功能 |
| `frontend/src/components/ui/dropdown-menu.tsx` | 复用的下拉菜单组件 |

## 验证

1. AI Create 创建技能 → 工具执行期间显示"生成中..."脉冲动画
2. Chat 执行 run_skill → streaming 阶段显示"生成中..."
3. Artifact 面板下载按钮 → 弹出格式选择菜单（HTML artifact 有三项，其他只有原格式）
4. 选 Word → .doc 文件用 Word/WPS 打开，样式保留
5. 选 PDF → 打印对话框，另存为 PDF
6. `tsc --noEmit` 无错误
7. 后端测试无回归
