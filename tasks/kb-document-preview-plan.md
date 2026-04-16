# KB 文档预览功能 Plan (v3)

> 本文档已被 `tasks/document-preview-and-evidence-locate-unified-spec.md` 取代。后续如与统一 spec 冲突，以统一 spec 为准；本文仅保留作历史方案记录。

> v3 修复：错误契约前端可消费、HTML 渲染单一方案、状态机覆盖完整 worker 状态流、中文文件名编码。

## 背景

KB 文档导入后，管理员无法在界面上预览解析后的原文内容。需要确认导入质量、检查 OCR 效果、排查分块问题时没有直接查看入口。

---

## 冻结决策

### D1: 受众与入口

**admin-only 功能。**
- 入口仅在 `(admin)/kb/page.tsx`
- API 权限 `require_role("admin")`
- admin 可预览/下载所有 KB 文档，不受 kb_tier/department/owner 限制

### D2: 大文档策略

**后端分页，前端"加载更多"。**
- `page_size=50`，前端底部"加载更多"按钮
- 不做虚拟滚动

### D3: HTML 安全渲染（冻结为静态 iframe）

**选定静态 iframe 方案，不用 DOMPurify，不复用 wrapHtmlArtifact。**

理由：
- OCR 产出的 HTML 可能包含任意标签/样式，sanitizer 的 allowlist 很难覆盖完整
- iframe sandbox 天然隔离，不引入新依赖
- 现有 `wrapHtmlArtifact.ts` 依赖注入脚本和 `allow-scripts`（用于幻灯片导航和高度同步），不适合 chunk 预览场景

实现规格（完全静态 iframe，不做运行时复用）：
- **纯 HTML chunk**（含 HTML 标签，无 Markdown 语法）→ 静态 iframe 渲染
- iframe 属性：`sandbox=""`（无脚本、无表单、无弹窗）
- srcdoc 模板（冻结 CSP + 基础样式）：
  ```html
  <!DOCTYPE html><html><head>
  <meta http-equiv="Content-Security-Policy"
        content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:;">
  <style>body{font-family:sans-serif;font-size:13px;margin:8px;line-height:1.6}
  table{border-collapse:collapse;width:100%} td,th{border:1px solid #ddd;padding:4px 8px}</style>
  </head><body>CHUNK_TEXT_HERE</body></html>
  ```
- 固定高度 `200px`，内部滚动（`overflow-y: auto`），不做运行时高度同步

**chunk 内容分类检测规则（冻结）**：

```typescript
// HTML 标签检测（单次全局匹配，覆盖 OCR 常见产出标签集）
const HTML_TAG_RE = /<(?:table|thead|tbody|tr|td|th|div|p|ul|ol|li|h[1-6]|span|br|img|section|article)\b/i;
const hasHtml = HTML_TAG_RE.test(chunkText);

// Markdown 语法检测（多行模式，覆盖标题/加粗/列表/代码块）
const MD_SYNTAX_RE = /(?:^#{1,6}\s|^\*\*|^[-*]\s|^\d+\.\s|^```)/m;
const hasMd = MD_SYNTAX_RE.test(chunkText);
```

**渲染优先级（冻结）**：

| hasHtml | hasMd | 分类 | 渲染方式 |
|---------|-------|------|---------|
| true | true | 混合 | `<pre>` 原样展示（保持诊断忠实度） |
| true | false | 纯 HTML | iframe sandbox |
| false | true | 纯 Markdown | `MarkdownRenderer` |
| false | false | 纯文本 | `MarkdownRenderer`（降级为文本段落） |

- 混合内容理由：无论走 iframe（丢 Markdown）还是 MarkdownRenderer（丢 HTML 结构）都会失真，原样展示最忠实
- **检测失败回退**：如果正则异常或判断出错，统一回退到 `<pre>` 原样展示（最安全）
- iframe 加载异常也回退到 `<pre>`

**内容分类样例表（实现和测试以本表为准）**：

| 样例 | 示例类型 | hasHtml | hasMd | 预期分类 | 预期渲染 |
|------|----------|---------|-------|----------|----------|
| A | Markdown 标题 + 列表 | false | true | 纯 Markdown | `MarkdownRenderer` |
| B | HTML 段落 + 表格 | true | false | 纯 HTML | iframe sandbox |
| C | Markdown 标题 + HTML 表格 | true | true | 混合 | `<pre>` 原样展示 |
| D | 普通纯文本段落 | false | false | 纯文本 | `MarkdownRenderer` |

样例 A：

```text
# 病历内涵质控规则
- 适用范围：住院病历
- 质控方式：逐项检查
```

样例 B：

```html
<div>病历内涵质控规则</div>
<table>
  <tr><th>项目</th><th>要求</th></tr>
  <tr><td>入院记录</td><td>24 小时内完成</td></tr>
</table>
```

样例 C：

```text
# 病历内涵质控规则

<table>
  <tr><th>项目</th><th>要求</th></tr>
  <tr><td>入院记录</td><td>24 小时内完成</td></tr>
</table>
```

样例 D：

```text
本规则适用于全院住院病历内涵质量检查，重点关注首页、入院记录与病程记录的完整性。
```

### D4: OCR 清洗策略

**后端返回原始 `chunk_text`，不做清洗。** 前端负责安全渲染（D3）。

### D5: 预览状态机（覆盖完整 worker 状态流）

| parse_status | index_status | kb_chunks 状态 | 能否预览 | 前端行为 |
|-------------|-------------|---------------|---------|---------|
| success | success | 最新 | ✅ | 正常预览 |
| success | running/queued | 最新 | ✅ | 正常预览（索引中不影响阅读） |
| success | failed/pending | 最新 | ✅ | 正常预览 + 顶部提示"索引未完成" |
| running | * | 可能旧/空 | ⚠️ | 显示"正在解析中"+ 如有旧 chunks 则 stale 警告 + 显示 |
| failed | * | 可能旧/空 | ⚠️ | 显示"解析失败"+ error + 如有旧 chunks 则 stale 警告 + 显示 |
| pending | * | 可能旧/空 | ⚠️ | 显示"等待解析"+ 如有旧 chunks（重解析场景）则 stale 警告 + 显示 |

**Stale 判定规则（冻结）**：`stale = parse_status != 'success' AND total_chunks > 0`。后端基于文档级 `total_chunks`（全量 count，不是当前页数量）判定，不受分页影响。即 pending/running/failed 任一状态下只要库中有旧 chunks，`stale=true`，前端显示黄色警告条"当前显示的内容可能不是最新解析结果"，不隐藏旧数据。

---

## 后端 API

### `GET /api/v1/kb/documents/{doc_id}/chunks`

**权限**：`require_role("admin")`

**参数**：
- `page`: int, 默认 1, 最小 1
- `page_size`: int, 默认 50, 最小 1, 最大 100

**排序**：后端必须先 `ORDER BY chunk_order ASC` 再分页（`OFFSET / LIMIT`）。前端依赖此顺序做页码分组和连续渲染。

**响应**（始终 200，不用 409）：

```json
{
  "doc_id": "xxx",
  "doc_title": "病历内涵质控规则",
  "parse_status": "success",
  "parse_strategy": "vlm_ocr",
  "index_status": "success",
  "last_parse_error_text": null,
  "total_chunks": 42,
  "total_pages": 8,
  "page": 1,
  "page_size": 50,
  "has_more": false,
  "stale": false,
  "chunks": [
    {
      "chunk_order": 0,
      "page_no": 1,
      "chunk_text": "# 病历内涵质控规则\n\n本文档包含..."
    }
  ]
}
```

**状态型字段说明**：
- `parse_status`：前端据此决定渲染模式（正常/解析中/解析失败/等待解析）
- `index_status`：前端据此显示索引提示
- `last_parse_error_text`：parse_status=failed 时的错误信息
- `stale`：`true` 表示 parse_status 不是 success 但仍有旧 chunks（前端显示 stale 警告）
- `chunks`：可能为空数组（pending 或首次 failed 无旧数据时）

**错误响应**：
- `404`：文档不存在
- `403`：非 admin

**为什么不用 409**：chunks 端点改为 200 状态型响应。前端通过 `parse_status` + `stale` + `chunks.length` 组合判断渲染模式，不需要 catch HTTP 错误来区分业务状态。这样 `requestJson` 可以直接使用，不需要扩展错误模型。

### `GET /api/v1/kb/documents/{doc_id}/download`

**权限**：`require_role("admin")`

**成功响应**（200）：
- `Content-Type`：根据原始文件 MIME 类型
- `Content-Disposition`：`attachment; filename="fallback.pdf"; filename*=UTF-8''%E5%8E%9F%E5%A7%8B%E6%96%87%E4%BB%B6.pdf`
- Body：原始文件二进制内容

**文件名编码规则**：
- 后端同时输出 `filename`（ASCII fallback）和 `filename*=UTF-8''...`（RFC 5987 编码，支持中文）
- `filename`：使用 ASCII-safe 的 fallback（如 `document.pdf`）
- `filename*`：使用 `urllib.parse.quote(original_name)` 编码 `files.original_name`

**路径规范化**：`normalize_stored_path(files.stored_path)`

**错误响应**：
- `404`：文档不存在 / source_file_id 为空 / 文件记录不存在 / 磁盘文件不存在
  - body: `{"detail": "具体中文原因"}`（如"文档不存在"、"原始文件未关联"、"原始文件已丢失"）
  - 不使用细分 error code——前端统一 toast `detail` 文案即可

---

## 前端

### API 客户端

```typescript
// api.ts

export interface KbChunkItem {
  chunk_order: number;
  page_no: number | null;
  chunk_text: string;
}

export interface KbChunksResponse {
  doc_id: string;
  doc_title: string;
  parse_status: string;
  parse_strategy: string | null;
  index_status: string;
  last_parse_error_text: string | null;
  total_chunks: number;
  total_pages: number | null;
  page: number;
  page_size: number;
  has_more: boolean;
  stale: boolean;
  chunks: KbChunkItem[];
}

// 正常 requestJson，不需要特殊错误处理——业务状态在 200 body 里
export async function getKbDocumentChunks(
  docId: string,
  page?: number,
  pageSize?: number,
): Promise<KbChunksResponse> {
  return requestJson<KbChunksResponse>(
    withQuery(`/kb/documents/${docId}/chunks`, {
      page: page ? String(page) : undefined,
      page_size: pageSize ? String(pageSize) : undefined,
    }),
  );
}

export async function downloadKbDocument(docId: string): Promise<void> {
  const resp = await fetch(
    `${API_BASE}/kb/documents/${docId}/download`,
    { headers: userHeaders() },
  );
  if (!resp.ok) {
    // 尝试解析 JSON 错误体
    let detail = "下载失败";
    try {
      const body = await resp.json();
      detail = body?.detail || detail;
    } catch { /* ignore */ }
    throw new ApiRequestError(resp.status, detail);
  }
  const blob = await resp.blob();
  const disposition = resp.headers.get("Content-Disposition") || "";
  // RFC 5987: 优先解析 filename*=UTF-8''..., 再 fallback 到 filename=
  let filename = "document";
  const starMatch = disposition.match(/filename\*=UTF-8''([^\s;]+)/i);
  if (starMatch) {
    filename = decodeURIComponent(starMatch[1]);
  } else {
    const basicMatch = disposition.match(/filename="?([^";]+)"?/);
    if (basicMatch) filename = basicMatch[1];
  }
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
```

### KbPreviewDrawer 组件

新建 `frontend/src/components/kb/KbPreviewDrawer.tsx`

**预览按钮可用性**：始终可点击。所有 parse_status 都有诊断价值——success 看最新内容，running/pending 看旧内容排查，failed 看错误信息。抽屉内部根据状态展示不同 UI。

**渲染逻辑**（基于 `KbChunksResponse` 字段组合判断）：

```
if parse_status === "pending" && stale && chunks.length > 0:
  → 显示"等待解析"提示 + 黄色警告"当前显示旧版解析内容" + 显示旧 chunks

if parse_status === "pending" && chunks.length === 0:
  → 显示"等待解析"空状态

if parse_status === "running":
  → 显示"正在解析中"提示
  → 如有 chunks（stale=true）：黄色警告条 + 显示旧 chunks

if parse_status === "failed":
  → 显示"解析失败"+ last_parse_error_text
  → 如有 chunks（stale=true）：黄色警告条 + 显示旧 chunks

if parse_status === "success":
  → 正常渲染 chunks
  → index_status !== "success" 时顶部提示"索引未完成，不影响预览"
```

**chunk 渲染规则**：
- `page_no` 变化时显示分页标签 `── Page N ──`
- `page_no` 为 null 时不显示分页标签
- chunk 之间用细分割线区分
- **渲染分类**：按 D3 的 `hasHtml` / `hasMd` 分类表执行，检测失败统一回退 `<pre>`

---

## 改动域清单

| 域 | 文件 | 说明 |
|----|------|------|
| 后端 API | `backend/app/api/v1/kb.py` | 新增 chunks + download 端点 |
| 前端 API | `frontend/src/lib/api.ts` | 新增类型 + 客户端函数 |
| 前端组件 | `frontend/src/components/kb/KbPreviewDrawer.tsx`（新） | 预览抽屉 |
| 前端页面 | `frontend/src/app/(admin)/kb/page.tsx` | 表格增加"预览"按钮 |

---

## 测试矩阵

### 后端

- [ ] chunks：parse_status=success → 200 + chunks
- [ ] chunks：parse_status=running + 有旧 chunks → 200 + stale=true + chunks
- [ ] chunks：parse_status=running + 无 chunks → 200 + stale=false + chunks=[]
- [ ] chunks：parse_status=failed → 200 + last_parse_error_text + stale flag
- [ ] chunks：parse_status=pending + 无旧 chunks → 200 + stale=false + chunks=[]
- [ ] chunks：parse_status=pending + 有旧 chunks（重解析场景）→ 200 + stale=true + 旧 chunks
- [ ] chunks：doc 不存在 → 404
- [ ] chunks：非 admin → 403
- [ ] chunks：分页 page=1 page_size=10 → 前 10 chunks + has_more=true + chunk_order 连续递增
- [ ] chunks：分页 page=2 page_size=10 → chunk_order 从第 11 个开始，与 page=1 不重叠
- [ ] download：文件存在 → 200 + 二进制 + Content-Disposition 含 filename*
- [ ] download：source_file_id 为空 → 404 + detail "原始文件未关联"
- [ ] download：磁盘文件不存在 → 404 + detail "原始文件已丢失"
- [ ] download：非 admin → 403
- [ ] download：中文文件名 → filename* 正确编码

### 前端

- [ ] 预览按钮：始终可点击（所有 parse_status 都有诊断价值）
- [ ] 抽屉：success → 正常渲染 chunks
- [ ] 抽屉：running + stale → 黄色警告 + 旧 chunks
- [ ] 抽屉：failed → 错误信息 + 旧 chunks（如有）
- [ ] 抽屉：pending + 无 chunks → 空状态
- [ ] 抽屉：pending + stale → 黄色警告 + 旧 chunks
- [ ] 抽屉：纯 HTML chunk → iframe sandbox 渲染
- [ ] 抽屉：纯 Markdown chunk → MarkdownRenderer
- [ ] 抽屉：混合 Markdown + HTML chunk → `<pre>` 原样展示
- [ ] 抽屉："加载更多"按钮
- [ ] 下载：中文文件名正确

---

## 上线与回滚

- 后端先发，前端后发
- 回滚：前端回滚即可
- 观测：chunks API P95 延迟、download API 错误率

---

## 工期

```
Step 1  后端 API          0.5 天
Step 2  前端组件 + 集成   1-1.5 天
```
