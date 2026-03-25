# Chat 文件上传：异步 OCR + 大文件支持（v3）

## Context

Chat 中上传扫描件 PDF 时，`extract_inline_context` 同步调用 VLM OCR，阻塞上传请求 19+ 秒。前端超时/断开后事务回滚，`inline_context` 丢失。200 页 PDF 更是注定失败。

**关键发现**：上传流程已创建 `kb_documents` 并入队 KB worker。前端已有 `parse-status` 轮询 + 进度展示。`read_uploaded_file` 已优先从 `kb_chunks` 读取（支持分页）。**基础设施完备。**

**范围**：仅修改 Chat 上传路径的 PDF 处理，以及 Chat 附件在服务端的注入/读取链路。不改全局 PDF 默认策略；Library 上传继续沿用现有 PDF inline 提取逻辑；非 PDF 文件保持现有秒 ready 行为。

## 核心思路

```
当前：
  Chat 上传 → 同步 OCR（19s+，阻塞）→ 存 inline_context → 返回
                                         ↑ 事务可能回滚

改为：
  Chat 上传 → pymupdf 快速提取（<1s）→ 存 inline_context → 返回（秒回）
            → 创建 kb_documents(parse_strategy=adaptive) → 入队 KB worker
                                                             ↓
  KB worker 异步：逐页自适应 OCR → 分 chunk → is_searchable=TRUE
                                                             ↓
  前端轮询 parse-status → PDF 等 is_searchable=TRUE 才 ready
                                                             ↓
  read_uploaded_file → 从 kb_chunks 分页读取
```

### ready 语义（按文件类型区分）

| 文件类型 | is_ready 条件 | 说明 |
|---------|--------------|------|
| PDF（有 kb_doc） | `is_searchable=TRUE` | 等 KB worker 完成，内容完整 |
| PDF（kb_doc failed） | `is_ready=false` | 解析失败，提示用户 |
| 非 PDF（txt/md/csv/xlsx） | `inline_context` 非空 | 秒 ready，不等 KB |

**关键**：非 PDF 文件虽然也创建 `kb_documents`，但 ready 判断不依赖 KB 完成状态，保持现有秒 ready 行为。区分条件：**文件后缀是否为 `.pdf`**。

## 改动计划

### 改动 1：Chat/Library 上传来源区分

**问题**：Chat 和 library 共用 `/library/files/upload`，无法区分来源。
**文件**：`backend/app/api/v1/library.py`、`frontend/src/lib/api.ts`

前端 `uploadChatFiles()` 传入 `upload_origin=chat`：

```typescript
// api.ts → uploadChatFiles()
const result = await uploadLibraryFiles({
  files: [file],
  skip_dedup: false,
  upload_origin: "chat",  // 新增
});
```

后端接收并传递：

```python
# library.py → upload_library_files()
upload_origin: Optional[str] = Form(default=None)  # "chat" | None

# 传给 create_pending_kb_document
is_chat_upload = (upload_origin == "chat")
for rec in result.uploaded:
    strategy_override = None
    if is_chat_upload and rec["stored_path"].lower().endswith(".pdf"):
        strategy_override = "adaptive"
    doc_meta = create_pending_kb_document(
        conn, file_record=rec, doc_type=effective_doc_type,
        parse_strategy_override=strategy_override,
    )
```

隔离效果：
- Chat PDF → `parse_strategy='adaptive'`
- Chat 非 PDF → `parse_strategy=None`（走默认 legacy）
- Library 任何文件 → 不传 override，走全局设置

### 改动 2：为 Chat PDF 新增 fast inline 提取模式，不改 Library 现有逻辑

**文件**：`backend/app/services/ingest_service.py`

当前问题：如果直接把 `extract_inline_context()` 的 PDF 分支全局改成 pymupdf-only，会连带影响 Library 上传的 PDF inline 行为，和本方案的 Chat-only 范围冲突。

修改方式：保留现有 `extract_inline_context()` 默认行为，仅为 Chat 上传增加一个 PDF fast mode。

```python
def extract_inline_context(stored_path, *, max_chars=INLINE_CONTEXT_MAX_CHARS,
                           pdf_mode="legacy"):
    ...
    if suffix == ".pdf":
        if pdf_mode == "text_layer_only":
            # Chat PDF fast-path：仅文字层，绝不做同步 OCR
            try:
                import fitz
                doc = fitz.open(str(p))
                pages = [page.get_text() for page in doc]
                doc.close()
                text = "\n".join(pages)
            except Exception:
                text = ""
        else:
            # 保持 Library/其他调用方现有行为
            text = _extract_pdf_adaptive(p)
```

调用方区分：

```python
# library.py
is_chat_upload = (upload_origin == "chat")
for rec in result.uploaded:
    is_pdf = rec["stored_path"].lower().endswith(".pdf")
    pdf_mode = "text_layer_only" if (is_chat_upload and is_pdf) else "legacy"
    max_chars = 16000 if is_chat_upload else INLINE_CONTEXT_MAX_CHARS
    inline_ctx = extract_inline_context(
        rec["stored_path"],
        max_chars=max_chars,
        pdf_mode=pdf_mode,
    )
```

隔离效果：
- Chat PDF：pymupdf-only，上传秒回
- Chat 非 PDF：沿用现有 inline 提取
- Library PDF：继续走现有 `extract_inline_context()` 逻辑，不因本方案退化

### 改动 3：`_get_file_parse_status` 按文件类型区分 ready 语义

**文件**：`backend/app/api/v1/chat.py`

```python
def _get_file_parse_status(conn, file_id):
    # 获取文件后缀
    file_row = fetch_one(conn, "SELECT stored_path, inline_context FROM files WHERE file_id = %s", (file_id,))
    if not file_row:
        return {"file_id": file_id, "parse_status": "no_doc", "is_ready": False, "progress": 0}

    is_pdf = (file_row.get("stored_path") or "").lower().endswith(".pdf")
    has_inline = bool((file_row.get("inline_context") or "").strip())

    doc = fetch_one(conn, """
        SELECT doc_id, parse_status, index_status, is_searchable, parse_failed_pages
        FROM kb_documents
        WHERE source_file_id = %s
        ORDER BY created_at DESC LIMIT 1
    """, (file_id,))

    if not doc:
        # 无 KB doc → 纯 inline_context 判断（非 PDF 或旧数据）
        return {"file_id": file_id, "parse_status": "ready" if has_inline else "no_doc",
                "is_ready": has_inline, "progress": 100 if has_inline else 0}

    is_searchable = doc.get("is_searchable", False)
    ps = doc["parse_status"]
    xs = doc["index_status"]

    if is_pdf:
        # PDF：必须等 KB 完成
        is_ready = is_searchable
    else:
        # 非 PDF：有 inline_context 就 ready（不等 KB）
        is_ready = has_inline or is_searchable

    # 进度计算
    if is_ready:
        progress = 100
    elif ps == "failed":
        progress = 100
        is_ready = False
    elif ps == "success" and xs in ("pending", "queued", "running"):
        progress = 70
    elif ps == "running":
        progress = 40
    else:
        progress = 10

    result = {
        "file_id": file_id,
        "parse_status": ps,
        "index_status": xs,
        "is_ready": is_ready,
        "progress": progress,
    }

    # 可选：partial success 提示
    if is_searchable and doc.get("parse_failed_pages", 0) > 0:
        result["warning"] = f"文档已解析，但有 {doc['parse_failed_pages']} 页无法识别"

    return result
```

### 改动 4：服务端附件注入链路对未 ready PDF 做硬性 gating

**文件**：`backend/app/api/v1/chat.py`

```python
# _materialize_snapshots()
is_pdf = (row.get("stored_path") or "").lower().endswith(".pdf")

if is_pdf and not row.get("is_searchable"):
    # 服务端硬性保证：未 ready 的 PDF 不注入 partial inline_context
    content = "[PDF 正在后台解析中，暂不可用于问答]"
elif not row.get("is_searchable") and row.get("inline_context"):
    content = row["inline_context"]
else:
    content = _read_file_content(row["stored_path"], file_id=fid)
```

这样即使前端漏拦、轮询竞态，未完成的 PDF 也不会在服务端被提前塞进 prompt。

### 改动 5：`_read_file_content` PDF 回退链路

**文件**：`backend/app/api/v1/chat.py`

```python
def _read_file_content(stored_path, file_id=None):
    # 1. KB parsed result（最优）
    if file_id:
        kb_text = _get_kb_parsed_text(conn, file_id)
        if kb_text and kb_text.strip():
            return kb_text

    p = Path(normalize_stored_path(stored_path))
    suffix = p.suffix.lower()

    # 2. PDF：只读取已存 inline_context，不重新触发同步 OCR
    if suffix == ".pdf":
        if file_id:
            row = fetch_one(conn, "SELECT inline_context FROM files WHERE file_id = %s", (file_id,))
            if row and (row.get("inline_context") or "").strip():
                return row["inline_context"]
        return ""

    # 3. 非 PDF：extract_inline_context（快速）
    from app.services.ingest_service import extract_inline_context
    result = extract_inline_context(stored_path)
    if result and result.strip():
        return result

    # 4. Fallback
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
```

### 改动 6：新增 `adaptive` 解析策略

**文件**：新建 `backend/app/parsing/adaptive_parser.py`

```python
"""Per-page adaptive PDF parser.

逐页 pymupdf 提取，文字稀疏页批量 VLM OCR。
批次切分：页数 + 文件大小双重约束。
"""
PAGE_TEXT_THRESHOLD = 50
BATCH_MAX_PAGES = 80
BATCH_MAX_SIZE_MB = 40


def parse_pdf_adaptive(path: Path) -> ParseResult:
    # Phase 1: pymupdf per-page
    for each page:
        text = page.get_text()
        if effective_chars(text) >= THRESHOLD: use text
        else: mark as ocr_needed, estimate page size

    if no ocr pages: return result (pure text PDF, 0 OCR calls)

    # Phase 2: split into batches by (page_count, estimated_size)
    batches = _split_ocr_batches(ocr_pages)

    # Phase 3: batch OCR
    for batch in batches:
        try:
            extract pages → temp PDF → VLM OCR → merge results
            ocr_ok_count += len(batch)
        except:
            ocr_fail_count += len(batch)
            log error, continue to next batch

    # Phase 4: determine overall status
    has_any_content = any(page has text)  # 包括 pymupdf 文字页
    if has_any_content:
        parse_status = "success"
        parse_failed_pages = ocr_fail_count
    else:
        parse_status = "failed"  # 全部为空（极端情况）

    return ParseResult(...)
```

**整体成功/失败判定**：基于"是否有可索引内容"（包括文字页 + OCR 成功页），而非仅看 OCR 成功数。混合 PDF 的文字页即使 OCR 全失败也不会被判定为 failed。

**批次切分规则**：
- 每批 ≤ 80 页（留 20 页 margin，API 限制 100）
- 每批临时 PDF ≤ 40MB（API 限制 50MB）
- 不按超时预算切分（全局 timeout 180s 由 VLM OCR client 控制，不在此层干预）

在 `pdf_router.py` 注册：

```python
if strategy == "adaptive":
    from app.parsing.adaptive_parser import parse_pdf_adaptive
    return parse_pdf_adaptive(path)
```

### 改动 7：`create_pending_kb_document` 支持 strategy override

**文件**：`backend/app/services/upload_service.py`

```python
def create_pending_kb_document(conn, *, file_record, doc_type,
                                parse_strategy_override=None):
    ...
    if stored_path.lower().endswith(".pdf"):
        if parse_strategy_override:
            parse_strategy = parse_strategy_override
        else:
            parse_strategy = get_kb_default_pdf_parse_strategy(conn)
```

### 改动 8：KB worker partial success 落库

**文件**：`backend/app/kb_worker.py`

当前问题：成功时清空 `last_parse_error_text`（L215），partial success 的失败原因丢失。

修改：`parse_failed_pages > 0` 时保留 `last_parse_error_text`：

```python
# success path (L212-230)
update_fields = {
    "parse_status": "success",
    "index_status": "success",
    "is_searchable": True,
    "active_job_id": None,
}
if parsed.parse_failed_pages > 0:
    update_fields["parse_failed_pages"] = parsed.parse_failed_pages
    update_fields["last_parse_error_text"] = f"adaptive OCR: {parsed.parse_failed_pages} pages failed"
else:
    update_fields["last_parse_error_text"] = None  # 全部成功才清空
```

### 改动 9：`read_uploaded_file` 工具避免对未完成 PDF 重新同步 OCR

**文件**：`backend/app/services/general_task_service.py`

当前问题：工具 fallback 仍会直接调用 `extract_inline_context()`，如果沿用旧 PDF 路径，仍可能重新触发同步 OCR。

修改：PDF 文件在 KB 未完成时，只返回已存的 `files.inline_context` 或空，不重新提取。

```python
# general_task_service.py → _exec_read_uploaded()
doc_row = fetch_one(conn,
    "SELECT doc_id FROM kb_documents WHERE source_file_id = %s AND is_searchable = TRUE",
    (fid,))
if doc_row:
    return kb_chunks

rf = matched_runtime_file(...)
suffix = Path(rf["stored_path"]).suffix.lower()
if suffix == ".pdf":
    row = fetch_one(conn, "SELECT inline_context FROM files WHERE file_id = %s", (fid,))
    return {
        "file_id": fid,
        "source": "inline_stored",
        "content": row.get("inline_context") or "",
    }

# 非 PDF 保持现有 fallback
text = extract_inline_context(rf["stored_path"], max_chars=_CONTENT_LIMIT)
```

### 不改动的部分

- **`config.py`**：不改全局 `PDF_PARSE_ENGINE_DEFAULT`（保持 legacy）
- **`system_settings_service.py`**：暂不把 adaptive 加入全局策略枚举。adaptive 仅通过 `parse_strategy_override` 内部使用，不暴露给管理员全局设置
- **前端 parse-status 轮询**：已有，无需改动

## 关键文件

| 文件 | 改动 | 说明 |
|------|------|------|
| `frontend/src/lib/api.ts` | `uploadChatFiles` 传 `upload_origin=chat` | 来源区分 |
| `backend/app/api/v1/library.py` | 接收 `upload_origin`，Chat PDF 传 strategy override | 来源隔离 |
| `backend/app/services/upload_service.py` | `parse_strategy_override` 参数 | 支持显式指定策略 |
| `backend/app/services/ingest_service.py` | 新增 Chat PDF fast inline 模式 | Chat 秒回，Library 不受影响 |
| `backend/app/api/v1/chat.py` | parse-status 按文件类型区分 ready；附件注入链路与 `_read_file_content` 对 PDF 做 gating | 服务端闭环 |
| `backend/app/parsing/adaptive_parser.py` | **新建**：逐页自适应 + 批量 OCR | 核心解析能力 |
| `backend/app/parsing/pdf_router.py` | 注册 adaptive 策略（一行 import + 分支） | 路由 |
| `backend/app/kb_worker.py` | partial success 时保留 last_parse_error_text | 失败原因可查 |
| `backend/app/services/general_task_service.py` | `read_uploaded_file` PDF fallback 不重新同步 OCR | 工具链路闭环 |

## 200 页 PDF 完整流程

```
1. 上传 200 页混合 PDF（50 文字页 + 150 图片页）
2. < 1 秒返回：
   - pymupdf 提取 50 页文字 → inline_context
   - kb_documents(parse_strategy=adaptive, parse_status=pending)
   - 入队 KB worker
3. 前端：is_ready=false（PDF 等 KB），显示"解析中 10%"
4. KB worker（adaptive_parser）：
   - 50 文字页直接用
   - 150 图片页 → 切 2 批（80+70）
   - 批次 1 OCR ~2min → 成功
   - 批次 2 OCR ~1.5min → 成功（或失败）
   - 合并 → chunk → embed → index → is_searchable=TRUE
5. 前端：10% → 40% → 70% → 100%（ready）
6. read_uploaded_file → kb_chunks 分页读取
```

批次 2 失败时：50 文字页 + 80 OCR 页 = 130 页可用，`parse_failed_pages=70`，`last_parse_error_text` 记录原因，仍然 `is_searchable=TRUE`。

## 回滚方案

1. 前端 `uploadChatFiles` 删除 `upload_origin` → Chat PDF 回到全局默认策略
2. `_get_file_parse_status` 恢复 inline_context fallback → PDF 回到"有 inline 就 ready"
3. 去掉 `_materialize_snapshots` 的 PDF gating → 附件恢复旧的服务端注入行为
4. `adaptive_parser.py` 独立文件，不影响其他策略

## Phase Gate

**实施前必须通过的 PoC**：
- 构建 80 页纯扫描 PDF（从真实病历提取），提交 GLM-OCR，验证：文件大小 < 50MB、耗时 < 180s、API 无限流
- 如果不通过：降低 `BATCH_MAX_PAGES` 到 PoC 确定的安全值，或改用逐页 OCR（每页单独请求，慢但可靠）

## 验证

### 自动化测试
1. **来源隔离**：Chat 上传 PDF → `kb_documents.parse_strategy='adaptive'`；Library 上传 PDF → `parse_strategy` 走全局设置
2. **parse-status 语义**：
   - Chat PDF（KB pending）→ is_ready=false, progress=10
   - Chat PDF（is_searchable=true）→ is_ready=true, progress=100
   - Chat PDF（parse failed）→ is_ready=false, progress=100
   - Chat txt/md/csv（有 inline_context）→ is_ready=true, progress=100（不等 KB）
3. **服务端附件注入 gating**：Chat PDF 未 ready 时，`_materialize_snapshots` 返回固定占位，不把 partial inline_context 注入 prompt
4. **read_uploaded_file 回退**：KB 未完成的 PDF → 返回 stored inline_context 或空，且不触发同步 OCR；KB 完成 → kb_chunks
5. **adaptive 解析**：纯文字 PDF → 0 OCR；纯扫描 → 全 OCR；混合 → 仅图片页 OCR
6. **partial success**：模拟 OCR 批次失败 → parse_failed_pages 正确，is_searchable=true，last_parse_error_text 保留

### 关键回归测试
7. **Library PDF 不受影响**：Library 上传 PDF → parse_strategy 不变（非 adaptive），且仍走原有 PDF inline 提取逻辑
8. **Chat 非 PDF 秒 ready**：Chat 上传 txt/csv/xlsx → inline_context 立即可用，is_ready=true
9. **未 ready PDF 不进 prompt**：构造 Chat PDF `is_searchable=false` 场景，确认消息发送时附件内容不是 partial inline_context

### 手动验证
10. 文字 PDF：秒回 + 进度 + ready
11. 扫描 PDF（12 页）：秒回 + KB OCR ~20s + ready
12. 大文件 PDF（如有 200 页）：秒回 + 分批 OCR + 3-5min ready
