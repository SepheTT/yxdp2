# GLM-OCR 集成计划（修订版）

## Context

现有 `vlm_ocr.py` 使用 OpenAI chat/completions 逐页调用，但智谱平台不支持该格式（返回 400）。
智谱 GLM-OCR 专用 `layout_parsing` 端点已验证可用（23 页 PDF 17.7s，整 PDF 一次请求）。

**核心决策：保留 `vlm_ocr` 作为策略键，只替换底层实现为 `layout_parsing`。**

不新增策略键 → 无 DB 迁移、无前端类型改造、无设置接口变更。

## API 契约（基于实测，已冻结）

### 请求

```
POST {api_base}/layout_parsing
Authorization: Bearer {api_key}
Content-Type: application/json

{
  "model": "glm-ocr",
  "file": "data:application/pdf;base64,{b64}"
}
```

### 响应（200）

```json
{
  "created": 1774150776,
  "id": "...",
  "model": "glm-ocr",
  "request_id": "...",
  "data_info": {
    "num_pages": 23,
    "pages": [{"height": 2806, "width": 1984}, ...]
  },
  "md_results": "# Title\n\nContent...",       // str, 全文 Markdown
  "layout_details": [                            // list[list[dict]], 每页一组
    [
      {
        "bbox_2d": [94, 305, 938, 359],
        "content": "# Title",
        "height": 2339,
        "index": 0,
        "label": "text",
        "native_label": "doc_title",
        "width": 1654
      },
      ...
    ],
    ...
  ],
  "layout_visualization": "...",
  "usage": {
    "completion_tokens": 18822,
    "prompt_tokens": 75405,
    "total_tokens": 94227
  }
}
```

### Provider 限制（实测 + 文档）

- 单张图片 ≤ 10MB，PDF ≤ 50MB
- 最大 100 页
- 定价：0.2 元/百万 Tokens

## 改动文件

### 1. `backend/app/parsing/vlm_ocr.py` — 重写实现

**保持不变的：**
- 函数签名 `parse_pdf_with_vlm(path, *, on_page_limit="fail") -> ParseResult`
- 返回 `ParseResult` 字段语义（`text`, `pages`, `total_pages`, `skipped_pages`, `parse_failed_pages`, `parse_sources=["vlm_ocr"]`）

**新流程：**
```
1. pymupdf 打开 PDF → 获取 total_pages
2. 页数检查：total_pages > vlm_ocr_max_pages →
   - fail 模式：返回 failed ParseResult
   - truncate 模式：pymupdf 提取前 N 页到临时 PDF，只发截断版本
     - 临时 PDF 必须在 finally 中删除
     - 临时 PDF 写入失败 → failed，不发请求
3. 确定实际待上传文件（原文件或截断临时 PDF）
4. 文件大小检查：待上传文件 > 50MB → failed（API 限制）
   - 注意：不能只检查原文件大小；truncate 模式下即使原文件 > 50MB，只要前 N 页生成的临时 PDF <= 50MB，仍应允许继续请求
5. base64 编码（实际待上传文件）
   - 注意：50MB PDF base64 后约 67MB，加上响应体，单次请求内存峰值可达 ~150MB
   - arq worker 单并发下可接受；如需提高并发度应评估内存预算
6. POST {api_base}/layout_parsing，body: {"model": vlm_ocr_model, "file": "data:application/pdf;base64,{b64}"}
7. 解析响应 → ParseResult
```

**响应解析（含兜底）：**
- `md_results`：优先按 str 处理；若为 list 则 join("\n\n")；缺失或空 → failed
- `processed_pages = total_pages`（正常）或 `vlm_ocr_max_pages`（truncate）
- `layout_details`：只有在 `list[list[dict]]` 且长度等于 `processed_pages` 时才视为有效
  - 每页 elements 按 `element["index"]` 升序排列后拼接（API 通常有序，但不依赖隐式顺序）
  - 拼接规则：`"\n\n".join(e["content"] for e in sorted_elements if e.get("content", "").strip())`
  - 空 `content` 或纯空白的 element 跳过
  - 拼接结果作为 `pages[i]["text"]`，`pages[i]["page_no"] = i + 1`（1-indexed，与原 PDF 页码一致）
  - truncate 模式下 page_no 同样从 1 开始到 N，与 pymupdf 截取的前 N 页对应
- **`ParseResult.text` 来源规则（保证 text/pages 一致性）：**
  - 当 `layout_details` 有效时：`text = "\n\n".join(page["text"] for page in pages)`（与当前逐页实现一致）
  - 仅在单页退化模式下（`layout_details` 缺失且 `processed_pages == 1`）：`text = md_results`
  - `md_results` 不直接作为多页场景的 `text`，避免与 `pages` 内容不一致导致 chunk 页码偏移
- `processed_pages == 1` 且 `layout_details` 缺失/畸形时，允许退化为单页模式（`md_results` 作为唯一 page）
- `processed_pages > 1` 且 `layout_details` 缺失/畸形或页数不匹配时，直接 failed；不能静默退化为单页，否则会污染下游页码
- `data_info["num_pages"]` 仅用于日志校验；若与本地 `processed_pages` 不一致，记录 warning，但不覆盖本地页数

**错误分类 & 日志：**
| 场景 | error_type | 行为 |
|------|-----------|------|
| pymupdf 打开失败 | pdf_open_failed | failed，不发请求 |
| 待上传 PDF（原文件或截断临时文件） > 50MB | pdf_too_large | failed，不发请求 |
| 页数超限且 `on_page_limit="fail"` | page_limit_exceeded | failed，不发请求 |
| 临时 PDF 写入失败 | truncate_write_failed | failed，不发请求 |
| HTTP 4xx | api_client_error | failed，log status + body[:200] |
| HTTP 5xx | api_server_error | failed，log |
| 超时 | api_timeout | failed，log |
| md_results 为空 | empty_response | failed，log |
| `layout_details` 页数不匹配/畸形 | response_page_mismatch | failed，log |
| 响应 JSON 解析失败 | response_parse_error | failed，log |

**ParseResult 字段语义（冻结）：**
| 场景 | parse_status | total_pages | ocr_pages | parse_failed_pages | skipped_pages |
|------|-------------|-------------|-----------|--------------------|---------------|
| 正常成功 | success | 原始 PDF 总页数 | `processed_pages` | 0 | 0 |
| truncate 成功 | success | 原始 PDF 总页数 | `processed_pages` | 0 | `total_pages - processed_pages` |
| 页数超限 fail 模式 | failed | 原始 PDF 总页数 | 0 | 0 | 0 |
| 文件过大 / API 失败 / 响应畸形 | failed | 若已成功打开 PDF 则为原始总页数，否则 0 | 0 | 0 | 0 |

**日志与观测：**
- 失败日志统一：`logger.warning("VLM OCR %s for %s: %s", error_type, path.name, detail)`
- 成功日志统一记录：`request_id`, `elapsed_ms`, `total_pages`, `processed_pages`, `skipped_pages`, `usage.total_tokens`
- 不新增公共 API 字段；观测信息只进日志，不写入 `ParseResult`

**删除的代码：**
- `_PAGE_PROMPT`（不再需要 page-level prompt）
- `_process_pages_async()`
- `_process_single_page()`
- 所有 asyncio / 并发逻辑
- PNG 渲染逻辑

### 2. `backend/app/core/config.py` — 默认值调整

保留新实现仍实际使用的 `vlm_ocr_*` 字段（`enabled/api_base/api_key/model/max_pages/timeout_seconds`），只改默认值：
- `vlm_ocr_model`: `"glm-4v-flash"` → `"glm-ocr"`
- `vlm_ocr_max_pages`: `50` → `100`
- `vlm_ocr_timeout_seconds`: `60` → `180`（实测 23 页 = 17.7s，线性外推 100 页 ≈ 77s；180s 留有余量。生产环境可根据监控数据调优）

`vlm_ocr_render_dpi`, `vlm_ocr_concurrency`, `vlm_ocr_render_max_mb` 直接从 config 类和环境变量解析中删除。内部项目无外部兼容性要求，保留废弃字段只会误导后续开发者。当前配置加载是手写 `os.getenv(...)` + dataclass，未读取的环境变量会被静默忽略，不会产生副作用。

### 3. `frontend/src/app/(admin)/kb/page.tsx` — 文案修正

line 117 改为：
```
"切换到 GLM-OCR（在线模式）\n\nGLM-OCR 将整份 PDF 发送至智谱 OCR API 进行解析，支持最多 100 页。\n\n此设置同时影响知识库新文档和新建的病例审核。\n\n确认切换？"
```

### 4. `backend/tests/unit/test_pdf_router.py` — 更新测试

更新 `TestVlmOcrOnPageLimit` 测试类：
- mock 目标改为新的同步 httpx 调用（不再 mock `_process_pages_async`）
- 新增测试用例：
  - 200 OK 正常响应 → 正确 ParseResult
  - 4xx/5xx → failed
  - 超时 → failed
  - 空 md_results → failed
  - 单页 PDF + layout_details 缺失 → 退化单页模式
  - 多页 PDF + layout_details 缺失/页数不匹配 → failed
  - 文件 > 50MB → failed（不发请求）
  - truncate 模式下 pymupdf 截断 → 正确的 skipped_pages/total_pages
  - truncate 模式下临时 PDF 清理
  - `data_info.num_pages` 与本地页数不一致 → warning，但本地页数不变
  - layout_details 中 element index 乱序 → 排序后正确拼接
  - layout_details 中含空 content element → 跳过，不产生空行
  - 请求 body 验证：base64 编码和 model 字段正确

### 5. `backend/tests/unit/test_config_pdf_ocr_defaults.py` — 新增

- 验证 `get_settings()` 的新默认值：
  - `vlm_ocr_model == "glm-ocr"`
  - `vlm_ocr_max_pages == 100`
  - `vlm_ocr_timeout_seconds == 180`
- 锁住回归，防止后续默认值被改回旧的逐页视觉模型配置

### 6. `.env` / `.env.example` — 配置

```env
VLM_OCR_ENABLED=true
VLM_OCR_API_BASE=https://open.bigmodel.cn/api/paas/v4
VLM_OCR_API_KEY=<在 .env / secret manager 中设置，不入版本管理>
VLM_OCR_MODEL=glm-ocr
VLM_OCR_MAX_PAGES=100
VLM_OCR_TIMEOUT_SECONDS=180
PDF_PARSE_ENGINE_DEFAULT=vlm_ocr
```

要求：
- `.env.example` 和 `backend/.env.example` 只写占位值，不写真实 key
- 真实 key 只放 `.env` 或密钥管理系统
- 两个 `.env.example` 当前均无 VLM_OCR 相关变量，需新增以下内容：
  ```env
  # --- GLM-OCR (VLM) ---
  VLM_OCR_ENABLED=false
  VLM_OCR_API_BASE=https://open.bigmodel.cn/api/paas/v4
  VLM_OCR_API_KEY=your-api-key-here
  VLM_OCR_MODEL=glm-ocr
  VLM_OCR_MAX_PAGES=100
  VLM_OCR_TIMEOUT_SECONDS=180
  # PDF_PARSE_ENGINE_DEFAULT=legacy  # 切换到 vlm_ocr 需同时设置 VLM_OCR_ENABLED=true
  ```

### 7. 安全
- 轮换 GLM API key（开发过程中可能已泄漏到 git 历史），并同步更新本地 `.env` / 密钥管理系统
- 确认仓库中无硬编码 API key（`git log -p | grep -i "api_key\|bearer" | head -20`）

## 不改动

| 文件 | 原因 |
|------|------|
| `pdf_router.py` | 已有 `vlm_ocr` 路由，无需变更 |
| `system_settings_service.py` | `vlm_ocr` 已在 `_VALID_PDF_STRATEGIES` |
| `kb_pdf_parser.py` | 仅包装 `pdf_router` |
| `parse_pdf.py`（graph node）| 仅调用 `parse_pdf_routed()` |
| DB schema | `parse_strategy` 值保持 `"vlm_ocr"` |
| 前端类型/下拉选项 | `vlm_ocr` 键不变 |

## 上线切换

### 新环境
`.env` 按上述配置设置，且必须包含 `PDF_PARSE_ENGINE_DEFAULT=vlm_ocr`；`init_db` 才会把默认引擎写入 system_settings。

### 已有环境
需手动通过管理后台切换默认引擎为 GLM-OCR，或执行：
```sql
UPDATE system_settings
SET setting_value_json = '"vlm_ocr"', updated_at = NOW(), updated_by = 'migration'
WHERE setting_key = 'kb_default_pdf_parse_strategy';
```

注意：
- 上述切换只影响**新上传 KB 文档**和**新建的病例审核 run**
- 已有 `kb_documents` 的 `parse_strategy` 不会自动变更；现有文档点击“重解析”时仍会沿用各自当前持久化的 `parse_strategy`
- 如需让存量 PDF 文档也切到 GLM-OCR，必须先批量回填 `kb_documents.parse_strategy='vlm_ocr'`，再触发重解析；仅修改 `system_settings` 不够

如需回填存量 PDF 文档策略，可执行：
```sql
UPDATE kb_documents AS d
SET parse_strategy = 'vlm_ocr', status_updated_at = NOW()
FROM files AS f
WHERE d.source_file_id = f.file_id
  AND LOWER(f.stored_path) LIKE '%.pdf';
```

切换后需验证：
- 管理后台显示 `default_engine=vlm_ocr`
- 新上传 KB 文档的 `parse_strategy` 为 `vlm_ocr`
- 已有 KB 文档若未做 backfill，其 `parse_strategy` 保持原值；这是预期行为，不应误判为切换失败

### 回滚
- `.env` 中 `VLM_OCR_ENABLED=false` 即可切回 legacy
- 如需恢复旧实现，git revert 即可（函数签名和 ParseResult 契约未变）

## 验证

1. 单元测试：`python -m unittest backend.tests.unit.test_pdf_router backend.tests.unit.test_config_pdf_ocr_defaults -v`
2. 用测试 PDF 调用 `parse_pdf_with_vlm()` 验证实际 API 返回
3. 启动 dev server → 管理后台切换到 GLM-OCR → 上传 PDF 到 KB → 确认解析结果
4. Review 链路：创建病例审核 → 确认 PDF 解析走 vlm_ocr 路径
5. 边界测试：>100 页 PDF 在 fail/truncate 模式下的行为
6. 页码保真：多页 PDF 的 chunk / evidence 引用页码与原 PDF 保持一致
