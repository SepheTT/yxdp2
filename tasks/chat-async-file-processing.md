# Plan: Chat 附件异步处理 + 进度展示

## 问题

当前 Chat 上传 PDF 后，用 pymupdf/parse_document 同步提取文本，表格型/扫描型 PDF 质量差。
而 KB 入库路径已经能用 ODL/GLM-OCR 做高质量解析，且文件上传到 Chat 时会自动创建 KB 文档异步入库。

## 目标

1. 用户在 Chat 上传文件后，显示处理进度（百分比）
2. 处理期间禁止发送消息
3. 使用最合适的解析方式（复用 KB 入库结果 > GLM-OCR > ODL > legacy）
4. 处理完成后，Chat 使用高质量的解析文本

## 设计思路

### 核心思路：复用 KB 入库结果

Chat 上传的文件已经会自动创建 `kb_documents` 并异步入库（通过 KB worker）。入库完成后，
高质量解析结果已经在 `kb_chunks` 和 `retrieval_chunks` 里了。

**不需要新建解析流程**——只需要等 KB 入库完成，然后读取结果。

### 流程

```
用户上传文件
  ↓
前端：显示文件 + "解析中..." 进度条
前端：禁用发送按钮
  ↓
后端：文件存储 → 创建 kb_document → enqueue KB worker（已有流程）
后端：新增轮询接口 GET /chat/files/{file_id}/status
  ↓
前端：定时轮询状态（每 2 秒）
  - pending → 显示 "等待解析..."
  - running → 显示 "正在解析... X%"
  - success → 显示 "解析完成 ✓"
  - failed → 显示 "解析失败，将使用基础提取"
  ↓
解析完成后：
前端：启用发送按钮
后端：_materialize_snapshots 优先读取 KB 解析结果而非 fitz 裸提取
```

### 后端改动

#### 1. 新增文件状态查询接口

```python
# chat.py
@router.get("/chat/files/{file_id}/status")
def get_chat_file_status(file_id: str, ...):
    """查询 Chat 附件的解析状态。"""
    # 查 kb_documents 表的 parse_status + index_status
    return {
        "file_id": file_id,
        "parse_status": "pending" | "running" | "success" | "failed",
        "is_ready": True | False,  # success 且 is_searchable
        "progress": 0-100,  # 估算：pending=10, running=50, success=100
    }
```

#### 2. 修改 _materialize_snapshots 优先用 KB 解析结果

```python
# _materialize_snapshots 或 _read_file_content 中：
def _read_file_content(stored_path: str, file_id: str = None) -> str:
    # 1. 优先查 KB 入库结果
    if file_id:
        kb_text = _get_kb_parsed_text(file_id)
        if kb_text:
            return kb_text
    # 2. fallback 到 parse_document
    return extract_inline_context(stored_path)

def _get_kb_parsed_text(file_id: str) -> str | None:
    """从 kb_chunks 读取已入库的高质量解析文本。"""
    with get_conn() as conn:
        doc = fetch_one(conn,
            "SELECT doc_id, is_searchable FROM kb_documents WHERE source_file_id = %s AND is_searchable = true",
            (file_id,))
        if not doc:
            return None
        chunks = fetch_all(conn,
            "SELECT chunk_text FROM kb_chunks WHERE doc_id = %s ORDER BY chunk_order",
            (doc["doc_id"],))
        if not chunks:
            return None
        return "\n\n".join(c["chunk_text"] for c in chunks)
```

#### 3. 确保 Chat 上传路径创建 KB 文档

当前 Chat 附件上传在 `api/v1/chat.py` 中通过 `_fetch_upload_rows` 获取文件。
需要确认上传时是否已经创建了 `kb_documents` 并 enqueue。

如果 Chat 上传路径没有自动创建 KB 文档，需要在 `_load_attachment_contents` 中补充：
- 检查文件是否已有 `kb_documents`
- 没有则调用 `create_pending_kb_document` + `enqueue_library_ingest`

### 前端改动

#### 1. 文件上传组件增加状态显示

```tsx
// 在 Chat 输入区域的附件预览上
<AttachmentPreview>
  <FileIcon />
  <FileName>{file.name}</FileName>
  {file.parseStatus === "pending" && <ProgressBar value={10} label="等待解析..." />}
  {file.parseStatus === "running" && <ProgressBar value={50} label="正在解析..." />}
  {file.parseStatus === "success" && <CheckIcon className="text-green-500" />}
  {file.parseStatus === "failed" && <AlertIcon className="text-yellow-500" title="将使用基础提取" />}
</AttachmentPreview>
```

#### 2. 发送按钮禁用逻辑

```tsx
const allFilesReady = attachedFiles.every(
  f => f.parseStatus === "success" || f.parseStatus === "failed"
);
<SendButton disabled={!allFilesReady || !message.trim()} />
```

#### 3. 轮询逻辑

```tsx
useEffect(() => {
  if (!pendingFiles.length) return;
  const interval = setInterval(async () => {
    for (const file of pendingFiles) {
      const status = await api.getChatFileStatus(file.file_id);
      updateFileStatus(file.file_id, status);
    }
  }, 2000);
  return () => clearInterval(interval);
}, [pendingFiles]);
```

### 不在范围

- 不新建解析流程——复用 KB worker 现有的异步入库
- 不改 KB worker 逻辑
- 不改解析引擎选择——KB 入库已经走 pdf_router

### 文件改动清单

| 文件 | 操作 |
|------|------|
| `backend/app/api/v1/chat.py` | 新增 GET /chat/files/{id}/status；_read_file_content 优先用 KB 结果 |
| `frontend/src/app/(reviewer)/chat/` | 附件进度 UI + 轮询 + 发送按钮禁用 |
| `frontend/src/lib/api.ts` | 新增 getChatFileStatus API |

### 预估工作量

- 后端：~50 行（状态接口 + KB 结果读取）
- 前端：~100 行（进度 UI + 轮询 + 禁用逻辑）
- 总计约半天工作量
