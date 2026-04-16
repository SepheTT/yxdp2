# AI 写作工作台（轻量版）实现方案

## Context

在侧边栏新增“AI 创作”入口，点击后进入一个**以写作区为页面主体**的轻量 Markdown/AI 文档工作台。

V1 的目标不是做 Google Docs 式文档中心，而是先把“写”和“AI 辅助写”做顺，满足以下核心能力：

1. 页面主体是可编辑写作区，适合长文本书写
2. 顶部提供 AI 生成栏，可根据主题/要求生成初稿或基于当前内容续写
3. 选中文字后可调用 AI 改写/扩写/翻译/修正
4. 草稿自动保存到服务端，同时保留手动保存
5. 支持导出 Word `.doc`、Markdown `.md` 和打印/PDF
6. 提供“重新开始”入口，便于清空当前草稿开始下一篇

---

## 为什么改成轻量版

原方案的问题主要集中在“多文档管理”而不是“写作体验”：

- 多文档 CRUD 会引入列表、搜索、分页、删除、空状态、跳转和权限边界
- 现有应用根布局自带全局侧边栏，不适合再做一套“无 layout.tsx 的沉浸式文档中心”
- 现有 Plate 组件更适合做**单页写作工作台**，不适合直接包装成完整 Docs 首页

因此 V1 改为：

- **单工作台页面**
- **单个服务端草稿**
- **AI 生成 + AI 选区编辑**

不做：

- 文档列表页
- 多文档管理
- 搜索/分页
- 文档删除/回收站
- 协作、评论、版本历史
- 完整 Word 工具栏

---

## V1 产品决策

### 1. 页面与导航

- 路由只保留一个页面：`/writing`
- 页面放在 `frontend/src/app/(reviewer)/writing/page.tsx`
- 保留应用现有全局侧边栏，不额外绕过根布局
- 侧边栏“AI 创作”入口只对 `member/admin` 可见，`viewer` 不显示

### 2. 数据模型

- 每个用户只有**一个草稿**
- 草稿服务端持久化，刷新页面不丢
- 草稿内容以 Markdown 纯文本存储
- V1 不支持多文档，不需要 `doc_id`

### 3. AI 能力

- **选区编辑**：复用现有 `POST /chat/ai-edit`
- **初稿生成 / 续写**：新增 `POST /writing/ai-compose`
- AI 生成只输出 Markdown 正文，不输出解释、前缀、代码块围栏

### 4. 保存策略

- 标题和正文都进入同一份草稿
- 标题编辑和正文编辑都走 debounce 自动保存
- 页面保留手动保存按钮
- 页面关闭前做 `beforeunload` 提示
- `pagehide` 时执行一次 best-effort flush

### 5. 字数口径

- 草稿返回 `character_count`
- V1 口径简化为：**统计 Markdown 原文中的非空白字符数**
- 后端为最终口径，前端可用同口径做实时预估显示

---

## 可复用组件

| 组件 | 文件 | 用途 |
|------|------|------|
| Plate 编辑器 | `frontend/src/components/chat/PlateMarkdownRenderer.tsx` | 写作区主体，`readOnly=false`、`enableAI=true` |
| AI 浮动工具栏 | `frontend/src/components/chat/PlateAIToolbar.tsx` | 选中文字后改写/扩写/翻译/修正 |
| AI 编辑接口 | `POST /chat/ai-edit` | 流式选区编辑 |
| 导出工具 | `frontend/src/lib/artifact-export.ts` | Word / Markdown / 打印导出 |
| 侧边栏配置 | `frontend/src/components/layout/sidebar-data.ts` | 增加“AI 创作”入口 |
| API 请求封装 | `frontend/src/lib/api.ts` | 复用 `requestJson`、`withQuery`、`userHeaders` |

**额外说明**：

- `PlateMarkdownRenderer` 需要做一次**小幅增强**，新增可选的脏标记回调，用于正文 autosave
- 不扩展成完整富文本工具栏，V1 只做最小编辑包装层增强

---

## 实现步骤

### Step 1：数据库表

**修改** `backend/app/core/database_pg.py`，新增 `writing_drafts` 表：

```python
writing_drafts = Table(
    "writing_drafts",
    metadata,
    Column("user_id", String, primary_key=True),
    Column("title", String, nullable=False, server_default="无标题草稿"),
    Column("content", Text, nullable=False, server_default=""),
    Column("character_count", Integer, nullable=False, server_default="0"),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
)
```

约束：

- `user_id` 直接作为主键，一人一稿
- 不加 `visibility_scope` / `owner_user_id` / `doc_id`
- 内容字段存 Markdown 原文

### Step 2：后端 Service

**新建** `backend/app/services/writing_service.py`

提供 4 个核心函数：

- `get_or_create_draft(conn, user_id)`  
  如果不存在则创建空草稿并返回

- `update_draft(conn, user_id, title=None, content=None)`  
  局部更新标题/正文，正文变化时重算 `character_count`

- `compute_character_count(markdown)`  
  统计 Markdown 原文中的非空白字符数

- `clear_draft(conn, user_id)`  
  删除当前草稿；下次 `GET /writing/draft` 时自动重建空草稿

实现约束：

- 更新后统一刷新 `updated_at`
- 只允许更新传入字段，不传则保持原值
- `character_count` 以后端计算结果为准

### Step 3：后端 Router + Schema

**新建** `backend/app/schemas/writing.py`

建议模型：

- `WritingDraftResponse`
- `UpdateWritingDraftRequest`
- `WritingComposeRequest`
- `ClearWritingDraftResponse`

**新建** `backend/app/api/v1/writing.py`

路由保留 4 个：

| Method | Path | 说明 |
|--------|------|------|
| GET | `/writing/draft` | 获取当前用户草稿；不存在则自动创建 |
| PATCH | `/writing/draft` | 更新标题/正文 |
| POST | `/writing/ai-compose` | AI 生成初稿或续写，流式返回 Markdown |
| DELETE | `/writing/draft` | 清空当前草稿，重新开始 |

接口约定：

#### `GET /writing/draft`

- 鉴权：复用现有 `app.api.deps.require_role("member")`
- 行为：若当前用户无草稿，自动插入空草稿并返回

返回：

```json
{
  "user_id": "...",
  "title": "无标题草稿",
  "content": "",
  "character_count": 0,
  "created_at": "...",
  "updated_at": "..."
}
```

#### `PATCH /writing/draft`

请求体：

```json
{
  "title": "可选",
  "content": "可选"
}
```

规则：

- 至少包含一个字段
- `title` 最大 120 字符
- `content` 最大 200000 字符
- 成功后返回完整草稿

#### `POST /writing/ai-compose`

请求体：

```json
{
  "prompt": "写作要求",
  "current_content": "可选，当前正文",
  "title": "可选，当前标题",
  "mode": "generate"
}
```

`mode` 取值：

- `generate`：根据 prompt 生成一版完整初稿
- `continue`：基于 `current_content` 继续往下写

行为约束：

- 复用 `chat.py` 中 `stream_chat_completion` 的流式返回方式
- 复用 `ai-edit` 的超时和限流思路
- system prompt 明确要求：只输出 Markdown 正文，不输出说明文字

#### `DELETE /writing/draft`

- 鉴权：复用现有 `app.api.deps.require_role("member")`
- 行为：删除当前用户草稿记录
- 删除成功后前端立即重新请求 `GET /writing/draft`，拿到新的空草稿

### Step 4：注册后端路由

**修改** `backend/app/main.py`

- 注册 `writing_router`
- V1 不新增 feature flag，默认随应用发布

### Step 5：前端 API

**修改** `frontend/src/lib/api.ts`

新增类型：

- `WritingDraft`
- `UpdateWritingDraftBody`
- `WritingComposeParams`

新增函数：

- `getWritingDraft()`
- `updateWritingDraft(data)`
- `streamWritingCompose(params, signal?)`
- `deleteWritingDraft()`

实现要求：

- `GET/PATCH` 走 `requestJson`
- `ai-compose` 走原生 `fetch`，模式同 `streamAIEdit`
- 统一复用 `userHeaders`

### Step 6：侧边栏入口

**修改** `frontend/src/components/layout/sidebar-data.ts`

新增：

```typescript
import { PenLine } from "lucide-react";

export const WRITING_ITEM = {
  title: "AI 创作",
  url: "/writing",
  icon: PenLine,
};
```

插入方式：

- 仅对 `member/admin` 显示
- 放在 `CHAT_ITEM` 之后
- `viewer` 不显示

### Step 7：增强 Plate 编辑器包装层（轻量脏标记）

**修改** `frontend/src/components/chat/PlateMarkdownRenderer.tsx`

增加一个可选 props：

```typescript
onContentDirty?: () => void
```

实现要求：

- 复用 Plate 的 `onValueChange` / `onChange` 能力
- 编辑器内容变化后，只通知页面“正文已变化”
- **不要**在 `PlateMarkdownRenderer` 内部每次按键都调用 `serializeMd()`
- 保留现有 `apiRef`、`enableAI`、`readOnly` 逻辑不变
- 不扩展工具栏，不改 AI 选区桥接

这样正文保存就不需要靠轮询 `setInterval`，也不会在编辑热路径上做整篇文档序列化

### Step 8：前端页面

**新建** `frontend/src/app/(reviewer)/writing/page.tsx`

页面结构：

```text
┌──────────────────────────────────────────────────────────────┐
│ AI 创作                                                     │
│ 轻量 Markdown / AI 写作工作台                               │
├──────────────────────────────────────────────────────────────┤
│ [AI 生成输入框.................................] [生成初稿]   │
│ [基于当前内容续写]                                           │
├──────────────────────────────────────────────────────────────┤
│ 标题输入框                                      [重新开始]   │
├──────────────────────────────────────────────────────────────┤
│                                                              │
│   PlateMarkdownRenderer 写作区                               │
│   选中文字 -> AI 浮动工具栏                                   │
│                                                              │
├──────────────────────────────────────────────────────────────┤
│ AI 生成预览区（仅在 streaming 时显示）                        │
├──────────────────────────────────────────────────────────────┤
│ [已保存/保存中/保存失败] [xxx 字]        [导出 ▼] [保存]      │
└──────────────────────────────────────────────────────────────┘
```

布局要求：

- 页面仍在全局侧边栏内
- 页面主体采用 `max-w-[980px] mx-auto`
- 编辑器正文区域采用居中白底卡片或纸张式容器
- 不做“返回列表”按钮，因为 V1 没有列表页

关键行为：

#### 1. 初始加载

- 页面挂载时调用 `getWritingDraft()`
- 返回内容写入本地 state：
  - `title`
  - `editorSeedContent`
  - `lastSavedTitle`
  - `lastSavedContent`
  - `saveStatus`
  - `streamingPreview`

#### 2. 标题编辑

- 标题用顶部大号无边框 `<input>`
- `onChange` 更新本地 state
- debounce `800ms` 调用 `updateWritingDraft({ title })`

#### 3. 正文编辑

- 将 `editorSeedContent` 传给 `PlateMarkdownRenderer`
- 通过 `onContentDirty` 只做脏标记：
  - `setSaveStatus("dirty")`
  - 调用 `debouncedSaveContent()`
- `debouncedSaveContent()` 到期后，才通过 `apiRef.current.serializeToMarkdown()` 取一次最新 Markdown
- 若序列化结果与 `lastSavedContent` 不同，再调用 `updateWritingDraft({ content })`

#### 4. 保存状态

状态定义：

- `saved`
- `saving`
- `dirty`
- `error`

状态切换规则：

- 标题或正文变化后立即标记为 `dirty`
- 发起请求时标记 `saving`
- 请求成功后更新 `lastSaved*` 并标记 `saved`
- 请求失败后标记 `error`，显示 toast

#### 5. 手动保存

- 右下角保留“保存”按钮
- 点击后立即 flush 当前标题和正文
- 若当前无变更则不重复请求

#### 6. AI 生成栏

栏位：

- 一个 prompt 输入框
- 一个“生成初稿”按钮
- 一个“基于当前内容续写”按钮

行为：

- `生成初稿`
  - 当正文为空时：开始流式请求，将 chunk 累积到 `streamingPreview`
  - 当正文非空时：先弹确认，再开始流式请求
  - 流式阶段**不直接写入 Plate 编辑器**
  - 流结束后：将最终结果写入 `editorSeedContent`，触发编辑器基于新 Markdown 重建
  - 完成后同步更新 `lastSavedContent` 或触发一次立即保存

- `基于当前内容续写`
  - 通过 `apiRef.current.serializeToMarkdown()` 读取当前正文
  - 调 `streamWritingCompose({ prompt, current_content, title, mode: "continue" })`
  - 流式阶段将新增内容展示在 `streamingPreview`
  - 流结束后执行：
    `editorSeedContent = currentContent + "\n\n" + aiResult`
  - 更新 state 后重建编辑器

流式交互要求：

- 生成期间禁用重复提交
- 生成期间用户看到的是只读预览区，不要求编辑器内逐字出现
- 生成结果写回正文后立即标记 `dirty`
- 流结束后触发一次保存

#### 7. 选区 AI 编辑

- 继续复用 `PlateAIToolbar`
- 仅支持当前已有的：
  - 改写
  - 扩写
  - 翻译
  - 修正

不新增右侧聊天助手

#### 8. 导出

导出下拉菜单提供 3 项：

- 导出 Word `.doc`
  - `serializeToHtml()`
  - `sanitizePlateHtmlForExport()`
  - `wrapWordHtml()`
  - `downloadBlob()`

- 导出 Markdown `.md`
  - 直接使用当前 Markdown 内容

- 打印 / PDF
  - `wrapPrintHtml()`
  - `printHtmlInIframe()`

#### 9. 离开页面保护

- 页面有未保存变更时注册 `beforeunload`
- `pagehide` 时做一次 best-effort `flushSave()`
- 不做复杂路由拦截逻辑，V1 以 debounce + 手动保存 + unload 提示为准

#### 10. 重新开始

- 页面顶部提供“重新开始”按钮
- 点击后弹确认框：
  “确认清空当前草稿并开始新写作？”
- 确认后调用 `deleteWritingDraft()`
- 删除成功后立即重新请求 `getWritingDraft()`
- 页面恢复为空标题、空正文、`saved` 状态

---

## 文件变更总览

| 操作 | 文件 | 预估行数 |
|------|------|---------|
| 修改 | `backend/app/core/database_pg.py` | +10 |
| 新建 | `backend/app/services/writing_service.py` | ~90 |
| 新建 | `backend/app/schemas/writing.py` | ~45 |
| 新建 | `backend/app/api/v1/writing.py` | ~125 |
| 修改 | `backend/app/main.py` | +2 |
| 修改 | `frontend/src/lib/api.ts` | +60 |
| 修改 | `frontend/src/components/layout/sidebar-data.ts` | +8 |
| 修改 | `frontend/src/components/chat/PlateMarkdownRenderer.tsx` | ~20 |
| 新建 | `frontend/src/app/(reviewer)/writing/page.tsx` | ~290 |

**合计约 ~585 行**

相比旧方案，明确删除：

- 文档列表页
- `[docId]` 编辑页
- 文档 CRUD 列表接口
- 搜索/分页/删除逻辑

---

## 验证方案

### 后端

1. 启动应用，确认 `writing_drafts` 表自动创建
2. `GET /writing/draft` 首次访问时自动创建空草稿
3. `PATCH /writing/draft` 可分别更新标题、正文、标题+正文
4. `POST /writing/ai-compose` 可流式返回 Markdown
5. `DELETE /writing/draft` 后再次 `GET` 会返回新的空草稿
6. `viewer` 调用 writing 接口返回 `403`

### 前端

1. 侧边栏出现“AI 创作”，点击进入 `/writing`
2. 页面加载后显示当前草稿标题和正文
3. 编辑标题后自动保存，刷新不丢
4. 编辑正文后自动保存，刷新不丢
5. 保存失败时状态变为 `error`，并显示 toast
6. 点击“保存”可立即 flush
7. 空白正文时可通过 prompt 生成初稿
8. 有正文时可基于当前内容续写
9. AI 流式阶段显示只读预览区，结束后再写回编辑器
10. 选中文字后 AI 浮动工具栏可改写/扩写/翻译/修正
11. 点击“重新开始”后草稿被清空并恢复为空白状态
12. Word / Markdown / 打印导出正常

### 验收标准

- 用户可以从侧边栏进入一个以写作为中心的页面
- 用户可以直接写作，并在刷新后看到相同草稿
- 用户可以通过顶部 AI 生成栏生成初稿或续写
- 用户可以通过选区 AI 对局部文字做改写/扩写
- 不需要进入任何“文档列表页”也能完整完成一次写作流程
