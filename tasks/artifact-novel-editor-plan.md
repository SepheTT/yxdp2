# Artifact 面板集成 Novel 编辑器 Plan (v2)

> v2 基于 Codex 评审反馈重写，补充 Phase 0 PoC、消费方矩阵、状态模型设计、接口合同和上线方案。

## 背景

当前 artifact 面板的 Markdown 类型使用 react-markdown 渲染 + textarea 编辑，体验粗糙：
- 编辑时只能改 Markdown 源码，没有所见即所得
- 没有 AI 辅助编辑能力
- Word 导出依赖手写的简易 `markdownToHtml`，不支持嵌套列表、代码块等

## 目标

用 [Novel](https://novel.sh/)（基于 Tiptap + Vercel AI SDK）替换 Markdown 类型的渲染和编辑。

## 不改的部分

- HTML artifact → iframe 沙箱
- Code artifact → Shiki 高亮
- `parseArtifacts.ts`、`wrapHtmlArtifact.ts`、`useArtifactMessaging.ts`、`detectExternalResources.ts`
- chat 消息气泡中的 `MarkdownRenderer.tsx`

---

## 一、消费方矩阵

ArtifactPanel 是共享组件，先定清每个入口的行为。

| 入口页面 | 文件位置 | Markdown 模式 | 允许编辑 | 允许 AI | 允许导出 |
|----------|----------|--------------|---------|--------|---------|
| Reviewer Chat | `(reviewer)/chat/[sessionId]/page.tsx` | WYSIWYG | ✅ | ✅ | ✅ |
| Skill Run 详情 | `(admin)/skill-runs/*/page.tsx` | 只读 WYSIWYG | ❌ | ❌ | ✅ |
| Skill Studio 测试 | `(admin)/skills/[id]/test/page.tsx` | WYSIWYG | ✅ | ❌ | ✅ |
| Skill Editor 预览 | `(admin)/skills/[id]/editor/page.tsx` | 只读 WYSIWYG | ❌ | ❌ | ❌ |

**实现方式**：`NovelEditor` 接收 `mode: "readonly" | "edit" | "edit-with-ai"` prop，由各入口页面决定。

---

## 二、Source of Truth 状态模型

### 当前问题

`editedCode` 同时充当复制源、下载源、导出源和截断视图源，职责混淆。`displayCode` 是 200k 截断版本，大文档时编辑会覆盖完整原文。

### 新状态模型

```typescript
// ArtifactPanel 内部状态
interface ArtifactState {
  // 原始数据（不可变，来自后端）
  sourceMarkdown: string;          // 完整 Markdown 原文，始终保留

  // 编辑器状态（可变，Novel 内部管理）
  editorDoc: JSONContent | null;   // Tiptap JSON document，编辑器的 source of truth

  // 导出用途（按需生成，不缓存）
  // exportHtml: () => string       → editor.getHTML()，经过导出转换层处理
  // exportMarkdown: () => string   → editor 序列化回 Markdown

  // 显示控制
  truncated: boolean;              // sourceMarkdown > PANEL_MAX_CHARS 时为 true
}
```

**数据流**：

```
后端返回 Markdown
    ↓
sourceMarkdown（保存原文，不丢弃）
    ↓
markdownToTiptapDoc()（导入转换）
    ↓
editorDoc → Novel Editor 渲染和编辑
    ↓ (导出时)
    ├── editor.getHTML() → exportTransformLayer() → Word/PDF
    ├── tiptapDocToMarkdown() → 原格式下载
    └── sourceMarkdown → "下载原始版本"（始终可用）
```

**关键规则**：
- `sourceMarkdown` 只在首次加载和"重置为原始版本"时写入
- 编辑器内容变更不回写 `sourceMarkdown`
- 导出始终从 `editorDoc` 实时生成，不使用中间缓存
- 大文档（> PANEL_MAX_CHARS）降级为只读 react-markdown + 原格式下载，不加载 Novel

---

## Phase 0: 技术验证 PoC（必须先过）

在真实 artifact 样本上验证 4 个核心前提，任一失败则暂停计划。

### 0.1 Markdown 导入保真

**验证方法**：取 10 个真实 skill 输出的 Markdown artifact（病历质控报告、数管通知大纲、PPT 大纲等），导入 Novel 编辑器，对比渲染结果。

**通过标准**：
- 标题层级正确
- 表格渲染无丢列
- 有序/无序列表嵌套正确
- 代码块保留语言标注
- 中文排版无乱码

**冻结产物**：确定唯一的 Markdown → Tiptap 转换库（`tiptap-markdown` 或 `@tiptap/extension-markdown`，二选一冻结）。

### 0.2 编辑后导出 Markdown 保真

**验证方法**：导入上述样本 → 不做编辑 → 导出回 Markdown → diff 对比。

**通过标准**：
- 标题、列表、表格结构不变
- 不引入多余空行或格式变化
- 可接受的差异：空格规范化、连续空行合并

**冻结产物**：确定唯一的 Tiptap → Markdown 序列化方案（`tiptap-markdown` 内置 或 `turndown`，二选一冻结）。

### 0.3 editor.getHTML() 导出质量

**验证方法**：取样本 → 编辑器渲染 → `editor.getHTML()` → 注入现有 Office XML 包装 → 用 WPS/Word 打开。

**通过标准**：
- 标题、正文字体正确
- 表格边框和对齐正确
- 代码块有等宽字体
- 任务列表（如有）有 checkbox 样式

**冻结产物**：导出转换层的节点白名单和 CSS 注入规则。

### 0.4 AI completion 与流式协议兼容性

**验证方法**：搭建最小 Demo — Novel 编辑器 + 后端 `/ai-edit` 端点 → 选中文字 → 触发 AI → 观察流式替换。

**验证点**：
- Novel 的 `completionApi` 是否支持自定义 headers（需要 Authorization）
- 流式响应格式是否与 Novel 预期一致（text/event-stream 或 NDJSON）
- 取消请求（AbortController）是否生效
- 错误返回是否被 Novel 正确处理

**冻结产物**：AI completion 的请求/响应协议和 Novel 配置方式。

### 0.5 PoC 产出物

- [ ] `poc/novel-artifact-demo/` 目录，包含可运行的 PoC 代码
- [ ] 4 项验证的通过/失败报告
- [ ] 冻结的技术决策文档：转换库、序列化方案、导出规则、AI 协议

**决策门**：4 项全部通过 → 进入 Phase 1。任一失败 → 评估替代方案或修改计划。

---

## Phase 1: ArtifactPanel 状态重构

**在引入 Novel 之前**，先重构状态模型，降低后续风险。

### 1.1 拆分状态

将当前 `editedCode: string` 拆为上述状态模型：

```typescript
const [sourceMarkdown, setSourceMarkdown] = useState("");
const [isEditing, setIsEditing] = useState(false);
const editorRef = useRef<Editor | null>(null);
const truncated = sourceMarkdown.length > PANEL_MAX_CHARS;
```

### 1.2 更新导出链路

- 复制按钮 → 从 `editorRef.current` 获取当前内容（Markdown 序列化）
- 原格式下载 → `sourceMarkdown`（未编辑）或编辑器序列化（已编辑）
- Word 导出 → `editor.getHTML()` + 导出转换层
- PDF 导出 → `editor.getHTML()` + 打印样式

### 1.3 导出转换层

新增 `lib/artifact-export.ts`：

```typescript
export function editorHtmlToWordHtml(rawHtml: string): string {
  // 1. 白名单过滤（只保留 h1-h6, p, ul, ol, li, table, tr, td, th, pre, code, strong, em, br）
  // 2. 注入 Word 兼容样式（字体、行距、表格边框）
  // 3. 处理 task-list → checkbox 文本替代
  // 4. 处理 code-block → 灰色背景等宽字体
  return processedHtml;
}

export function editorHtmlToPrintHtml(rawHtml: string): string {
  // 打印友好样式（分页、边距、字号）
  return processedHtml;
}
```

### 1.4 大文档降级

```typescript
if (truncated) {
  // 降级：只读 react-markdown + 原格式下载按钮
  return <MarkdownRenderer content={sourceMarkdown.slice(0, PANEL_MAX_CHARS)} />;
}
```

---

## Phase 2: Novel 编辑器集成

### 2.1 安装依赖

```bash
cd frontend && npm install novel
```

冻结版本，pin 在 `package.json`。

### 2.2 NovelEditor 组件

新建 `components/chat/NovelEditor.tsx`：

```typescript
interface NovelEditorProps {
  content: string;              // Markdown 输入
  mode: "readonly" | "edit" | "edit-with-ai";
  onEditorReady?: (editor: Editor) => void;
  aiCompletionApi?: string;     // AI 端点，仅 edit-with-ai 模式
}
```

- `readonly` → 禁用编辑，隐藏工具栏
- `edit` → WYSIWYG + 工具栏，无 AI
- `edit-with-ai` → WYSIWYG + 工具栏 + AI bubble menu + slash command

### 2.3 替换 ArtifactPanel Markdown 分支

```tsx
if (data.type === "markdown") {
  if (truncated) {
    return <MarkdownRenderer content={displaySlice} />;
  }
  return (
    <NovelEditor
      content={sourceMarkdown}
      mode={resolveEditorMode(pageContext)}
      onEditorReady={(e) => { editorRef.current = e; }}
      aiCompletionApi={mode === "edit-with-ai" ? "/api/v1/chat/ai-edit" : undefined}
    />
  );
}
```

### 2.4 样式适配

- 继承 shadcn/ui 的 CSS 变量（`--background`, `--foreground`, `--muted` 等）
- 工具栏用 shadcn Button/Popover 包装
- 暗色模式通过 CSS 变量自动适配

---

## Phase 3: AI 编辑端点

### 3.1 接口合同

```
POST /api/v1/chat/ai-edit
Authorization: Bearer <token>
Content-Type: application/json

Request:
{
  "selected_text": string,       // 选中的文本，必填，max 4000 chars
  "instruction": string,         // 编辑指令，必填，max 200 chars
  "context_before": string,      // 选中文本之前的上下文，可选，max 2000 chars
  "context_after": string,       // 选中文本之后的上下文，可选，max 2000 chars
  "session_id": string | null    // 关联的 chat session（用于审计），可选
}

Response (streaming):
Content-Type: text/plain; charset=utf-8
Transfer-Encoding: chunked

正常：流式返回替换文本（纯文本，逐 token）
错误：HTTP 4xx/5xx + JSON body {"error": string, "code": string}

错误码：
- 400 "invalid_input"     — 参数校验失败
- 401 "unauthorized"      — 未登录
- 429 "rate_limited"      — 超频（每用户 10 次/分钟）
- 500 "llm_error"         — LLM 调用失败
- 504 "timeout"           — 超时（30 秒）
```

### 3.2 后端实现

```python
@router.post("/ai-edit")
async def ai_edit(req: AIEditRequest, user_id: str = Depends(get_user_id)):
    # 1. 参数校验（长度限制）
    # 2. rate limit 检查（Redis，per user_id, 10/min）
    # 3. 构造 prompt
    # 4. 调用 llm_client.call_streaming(...)
    # 5. 审计日志写入 mcp_audit_log
    # 6. StreamingResponse 返回
```

### 3.3 取消支持

- 前端：Novel 的 AI completion 内置 AbortController
- 后端：`request.is_disconnected()` 检测断开后停止 LLM 流

### 3.4 Accept / Reject 客户端状态

- Accept → Tiptap transaction commit（已在编辑器中）
- Reject → `editor.chain().undo().run()`（撤销 AI 替换）
- 状态在编辑器内部管理，不需要额外 state

---

## Phase 4: 测试与上线

### 4.1 测试计划

**单元测试**：
- `artifact-export.ts`：`editorHtmlToWordHtml` 对各种节点类型的转换正确性
- Markdown → Tiptap → Markdown round-trip 保真测试
- `NovelEditor` mode 权限测试（readonly 不可编辑、edit 无 AI、edit-with-ai 有 AI）

**组件测试**（Playwright component test）：
- ArtifactPanel 打开 Markdown artifact → 渲染为 NovelEditor
- ArtifactPanel 打开 HTML artifact → 仍为 iframe（回归）
- 大文档降级 → MarkdownRenderer

**E2E 测试**：
- Chat 中执行 skill → Markdown 输出 → artifact 面板 WYSIWYG 渲染 → 编辑 → Word 导出 → 文件可打开
- AI 编辑：选中文字 → 触发 AI → 流式替换 → Accept/Reject

### 4.2 Feature Flag

```
FEATURE_NOVEL_EDITOR=false   # 默认关闭
```

- `false` → 走现有 react-markdown + textarea 路径
- `true` → 走 NovelEditor 路径

ArtifactPanel 中用 feature flag 控制分支，确保可随时回滚。

### 4.3 上线步骤

1. 合并到 main（feature flag off）
2. 内部测试环境打开 flag，跑 2-3 天
3. 确认无问题后，生产环境打开 flag
4. 观察 1 周，确认导出质量和性能
5. 移除 flag 和旧代码路径

### 4.4 监控指标

- Novel 编辑器初始化耗时（P50/P95）
- AI 编辑请求成功率和延迟
- Word/PDF 导出成功率
- 前端错误上报中 Novel 相关异常数量

### 4.5 回滚方案

- 关闭 `FEATURE_NOVEL_EDITOR` → 立即回到旧路径
- 无需回滚代码或数据库

---

## 改动域清单

| 域 | 涉及文件 | 说明 |
|----|----------|------|
| **前端组件** | `NovelEditor.tsx`(新), `ArtifactPanel.tsx`, `useArtifactPanel.ts` | 编辑器组件、面板分支、状态模型 |
| **前端 lib** | `artifact-export.ts`(新), `run-skill-artifacts.ts` | 导出转换层、artifact 类型判断 |
| **前端 API** | `api.ts` | 新增 `aiEdit()` 客户端函数 |
| **前端类型** | `api.ts` 类型区域 | `AIEditRequest`/`AIEditResponse` 类型 |
| **前端样式** | `globals.css` 或 Novel 主题文件 | 编辑器样式适配 shadcn |
| **前端配置** | `package.json`, feature flag | 依赖、开关 |
| **后端 API** | `chat.py` | `/ai-edit` 端点 |
| **后端 schema** | `schemas/chat.py` | `AIEditRequest` Pydantic model |
| **后端限流** | `middleware/` 或 endpoint 内 | Redis rate limit |
| **后端审计** | `mcp_audit_log` 写入 | AI edit 操作记录 |
| **测试** | `tests/unit/test_artifact_export.ts`(新), Playwright 测试 | 单测 + 组件测试 + E2E |

---

## 风险与缓解

| 风险 | 影响 | 缓解 |
|------|------|------|
| Markdown round-trip 丢格式 | 用户编辑后下载的 Markdown 与原始不同 | Phase 0 验证 + 保留 sourceMarkdown 提供"下载原始版本" |
| Novel AI completion 协议不兼容 | AI 功能无法对接 | Phase 0 验证 + 降级为无 AI 的 edit 模式 |
| editor.getHTML() 导出变形 | Word 打开后格式错乱 | 独立导出转换层 + 节点白名单 + 回归测试 |
| 大文档卡顿 | 编辑器不流畅 | 降级为只读 MarkdownRenderer（已设计） |
| 共享面板行为分叉 | 不同页面表现不一致 | 消费方矩阵 + mode prop 统一控制 |

---

## 执行顺序

```
Phase 0 PoC（1-2 天）
  ↓ 全部通过
Phase 1 状态重构（1-2 天）
  ↓
Phase 2 Novel 集成（2-3 天）
  ↓
Phase 3 AI 端点（1-2 天）
  ↓
Phase 4 测试与上线（2-3 天）
```

Phase 0 未通过 → 暂停，评估替代方案。
