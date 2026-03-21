# Plan: 病例审核接入 PDF 引擎路由（GLM-OCR 优先）

> 聚焦到一个具体问题：
> **让病例审核（review）能使用 GLM-OCR 解析 PDF，提升 200 页病历的解析质量。**
>
> ODL 需要 Java，当前 review 跑在 API 容器（无 Java），ODL 支持留到
> "review 迁 worker"再做。GLM-OCR 是远程 API 调用，API 容器直接可用。

## 部署前提

- **VLM OCR（GLM-OCR）API 为内部部署**，数据不出域，无合规/隐私风险
- 病例 PDF 发送到 VLM API 的安全等级与 KB 文档一致
- 因此 review 可以直接复用 KB 的引擎设置，不需要独立开关

## 关键架构决策

### 本次不迁移 Review 到 Worker

**Review 继续跑在 API 容器后台线程**（`review_service.py:1369`）。
本次改动不涉及 worker 迁移、enqueue、ARQ、Redis 进度通道等任何基础设施变更。

因此以下已有问题均**不在本次改动范围内，也不被本次改动引入或恶化**：
- Review worker Redis DSN 解析问题（`worker.py:95`）→ 已有技术债，独立修复
- Worker health gate / stale run repair → 已有技术债，review 迁 worker 时处理
- Progress backend → 已有技术债：`progress.py:454` 优先尝试 Redis、失败 fallback 到 memory（`progress.py:482`）。本次显式不处理
- Worker timeout（600s vs VLM OCR 耗时）→ 不经过 worker timeout
- Enqueue 失败契约 → 不做 enqueue
- SSE 鉴权 → 已有技术债：`/reviews/{run_id}/progress` 今天就是未鉴权端点。本次不涉及 SSE 改动

### `_parse_strategy` 的注入方式与 `_user_id` 完全一致

现有代码（`review_service.py:1290-1292`）：
```python
runtime_options = payload.runtime_options.model_dump()  # Pydantic → dict
runtime_options["_user_id"] = user_id                   # dict 操作，不经过 Pydantic
```

本次新增的 `_parse_strategy` 用同样模式：
```python
runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
```

- 内部字段在 `model_dump()` 之后以 dict 操作写入，**不经过 Pydantic 校验**
- 写入 DB 时是 `json.dumps(runtime_options)` → `runtime_options_json` 列
- 读回时是 `json.loads()` → dict，也**不经过 Pydantic**
- retry 时（`review_service.py:1518`）直接 `loads_json(base["runtime_options_json"])` 拿到完整 dict
- 因此不存在"Pydantic extra 字段被丢弃"的问题——`_user_id` 今天就这么工作

### VLM_OCR_MAX_PAGES 保持默认 50，但语义从"整份失败"改为"只处理前 N 页"

**问题：** 当前 `vlm_ocr.py:62` 对超过 `vlm_ocr_max_pages` 的 PDF **整份返回 failed**，
不是"处理前 N 页、跳过后面"。200 页 PDF + MAX_PAGES=50 = 整份失败，拿不到任何文本。

**解法：** 给 `parse_pdf_with_vlm` 新增参数 `on_page_limit`，控制超页数行为：

```python
# vlm_ocr.py 修改：
def parse_pdf_with_vlm(path: Path, *, on_page_limit: str = "fail") -> ParseResult:
    ...
    if total_pages > s.vlm_ocr_max_pages:
        if on_page_limit == "fail":
            # 现有行为不变 — KB 路径继续用这个
            doc.close()
            return ParseResult(text="", ..., parse_status="failed", ...)
        # on_page_limit == "truncate" — review 路径用这个
        pages_to_process = s.vlm_ocr_max_pages
        skipped = total_pages - pages_to_process
    else:
        pages_to_process = total_pages
        skipped = 0

    for page_idx in range(pages_to_process):
        ...

    # 返回时区分 skipped 和 failed：
    # parse_failed_pages = 真实 API 失败的页数（不含 skipped）
    # skipped 页数记录到 ParseResult.skipped_pages 正式字段
```

**为什么不直接改共享行为：**
- KB 路径（`kb_pdf_parser.py:40`）直接调用 `parse_pdf_with_vlm(path)`
- KB 落库时 `parse_failed_pages` 会写入 DB（`kb_service.py:350`），如果静默截断，KB 侧看不出丢了 150 页
- 保持 `on_page_limit="fail"` 为默认值 → **KB 行为完全不变**
- `pdf_router.py` 在 review 路径调用时传 `on_page_limit="truncate"`

**效果：** 200 页 PDF + MAX_PAGES=50 + review 路径：
- 前 50 页走 VLM OCR → 有高质量文本 ✅
- 后 150 页被 skipped（不是 failed）
- `parsed_text` 非空 → review 正常继续
- 不引入 API 线程容量风险（50 页 VLM ≈ 30-60 秒）
- KB 路径完全不受影响

**后 150 页的处理（冻结决策）：**
- **本期不补 legacy 后页**
- VLM 返回的 `pages` 列表只包含前 50 页
- 对于"前 40 页临床内容 + 后 160 页检验报告"的场景，50 页已覆盖核心内容
- 后 150 页文本缺失是**明确的已知限制**，不是 bug
- 后续"文档分区"功能可补齐（按内容类型路由，而非固定页码）

### `_parse_strategy` 冻结的是 effective 值

`get_kb_default_pdf_parse_strategy()` 会按 feature flag 折算。
因此 `_parse_strategy` 记录的是**实际生效的引擎**，而非管理员的配置意图。
排障时能直接看到"这次跑的是什么引擎"。如需区分 configured vs effective，可后续补充。

## 范围

### 在范围

| 改动 | 说明 |
|------|------|
| 新建 `pdf_router.py` | 全局路由器，按 strategy 分发到 legacy/ODL/VLM |
| `parse_pdf` 节点接入路由器 | review 走路由器 |
| VLM OCR 超页数改为处理前 N 页 | 不再整份失败 |
| `parse_pdf` 节点解析告警 | 全失败 → errors（run failed）；skipped / 真实失败页 → warnings（run 正常完成） |
| Strategy 注入 review | 创建 run 时冻结到 runtime_options |
| ODL 在 API 容器降级 | strategy=opendataloader 时降级 legacy + warning |
| SQL bug 修复 | reparse 查询缺 parse_strategy |
| 前端设置页 | 提示文案 + ODL 对 review 降级说明 |

### 明确不在范围

| 内容 | 原因 | 跟踪方式 |
|------|------|---------|
| Review 迁 worker | 独立大项 | 后续 ticket |
| Graph blocked/failed 分支改造 | 与引擎路由无关的 graph 状态机问题 | 独立 ticket |
| 调大 VLM_OCR_MAX_PAGES | 不需要——改为处理前 N 页 | 不需要 |
| 快速路径（upload/chat/general_task） | fitz-only，不需要路由器 | 不需要 |
| 预览路径（file_preview/skill_studio） | API 容器 legacy 足够 | 不需要 |
| Sandbox 接入路由器 | 参与发布 gate，降级风险大 | 后续 ticket |
| KB 业务语义变更 | 不在范围：KB 用户语义保持不变；但实现上会把 `kb_pdf_parser.py` 接到新 router 做兼容性收口 | 本期做 KB 回归验证 |
| 已有技术债 | SSE 鉴权、progress split-brain、worker Redis DSN、ACL admin 默认值等 | 各自独立 ticket |

---

## 运行时约束

| 引擎 | API 容器可用 | 说明 |
|------|-------------|------|
| legacy | ✅ | 始终可用 |
| GLM-OCR (VLM) | ✅ | 远程 API 调用，内部部署，需 VLM_OCR_ENABLED=true |
| ODL | ❌ | 需 Java，只在 worker 容器可用 |

**Review 当前跑在 API 容器后台线程**（`review_service.py:1369`），因此：
- strategy=vlm_ocr → 正常走 GLM-OCR ✅
- strategy=opendataloader → **降级 legacy + warning 日志**（API 容器无 Java）
- strategy=legacy → 正常走 legacy

**Sandbox** 不接入路由器。`sandbox_service.py` 构建 state 时不注入 `_parse_strategy`，
`parse_pdf` 节点读到默认值 `"legacy"`，**显式走 legacy**。

---

## Review 执行入口

以下 4 个入口全部走 `create_review_with_progress()`，改一处即全部生效：

| 入口 | 文件:行号 |
|------|----------|
| `POST /reviews` | `reviews.py:86` |
| `POST /reviews/batch` | `reviews.py:142` → `review_service.py:1970` 逐个调用 |
| `POST /reviews/{id}/retry` | `reviews.py:247` → `review_service.py:1544` |
| MCP `create_review` | `mcp/tools.py:315` |

`create_review_async()`（`review_service.py:1401`）当前无 API 入口调用，本次不涉及。

---

## 改动方案

### Step 1: 新建 `pdf_router.py`

**新文件:** `backend/app/parsing/pdf_router.py`

```python
def parse_pdf_routed(
    path: Path,
    *,
    parse_strategy: str,                        # 必传
    vlm_page_limit_mode: str = "fail",          # "fail"（KB 默认）| "truncate"（review 用）
) -> ParseResult:
    """PDF 解析路由器。

    路由规则：
    - 非 PDF → parse_document()（忽略 strategy）
    - PDF_ENGINE_ROUTER_ENABLED=false → 强制 legacy
    - "vlm_ocr" → 检查 VLM_OCR_ENABLED，禁用时降级 legacy；
                   超页数时按 vlm_page_limit_mode 决定 fail 或 truncate
    - "opendataloader" → 尝试导入 ODL，不可用时降级 legacy + WARNING
    - "legacy"/其他 → parse_document()
    """
    ...
    if parse_strategy == "vlm_ocr":
        return parse_pdf_with_vlm(path, on_page_limit=vlm_page_limit_mode)
    ...
```

**`kb_pdf_parser.py` 改为薄包装：**
```python
def parse_kb_document(path, *, parse_strategy):
    # vlm_page_limit_mode 不传，使用默认值 "fail" — KB 行为不变
    return parse_pdf_routed(path, parse_strategy=parse_strategy or "legacy")
```

### Step 2: VLM OCR 新增 `on_page_limit` 参数

**文件:** `backend/app/parsing/vlm_ocr.py`

修改 `parse_pdf_with_vlm` 函数签名，新增 `on_page_limit` 参数：

```python
def parse_pdf_with_vlm(path: Path, *, on_page_limit: str = "fail") -> ParseResult:
    ...
    total_pages = len(doc)

    if total_pages > s.vlm_ocr_max_pages:
        if on_page_limit == "fail":
            # 默认行为不变 — KB 路径继续用
            doc.close()
            return ParseResult(text="", ..., parse_status="failed", ...)

        # truncate 模式 — review 路径用
        pages_to_process = s.vlm_ocr_max_pages
        skipped_pages = total_pages - pages_to_process
        logger.info(
            "PDF has %d pages, VLM OCR limit is %d — processing first %d pages (truncate mode)",
            total_pages, s.vlm_ocr_max_pages, pages_to_process,
        )
    else:
        pages_to_process = total_pages
        skipped_pages = 0

    # 渲染循环改为 range(pages_to_process)
    for page_idx in range(pages_to_process):
        ...

    return ParseResult(
        ...
        parse_failed_pages=failed_count,   # 只记真实 API 失败，不含 skipped
        skipped_pages=skipped_pages,       # 新增字段：策略性跳过的页数
        parse_sources=["vlm_ocr"],         # 保持稳定枚举值，不拼动态字符串
    )
```

**`pdf_router.py` 中的调用：**

```python
# review 路径：
return parse_pdf_with_vlm(path, on_page_limit="truncate")

# KB 路径（kb_pdf_parser.py 薄包装，不传参，用默认 "fail"）：
return parse_pdf_with_vlm(path)  # on_page_limit="fail"
```

**关键行为变化：**

| 场景 | KB 路径（on_page_limit="fail"） | Review 路径（on_page_limit="truncate"） |
|------|------|------|
| 200 页 PDF + MAX_PAGES=50 | 整份 failed（行为不变） | 前 50 页 OCR，text 非空 |
| 30 页 PDF + MAX_PAGES=50 | 正常处理全部 30 页 | 行为不变 |
| 50 页 PDF + MAX_PAGES=50 | 正常处理全部 50 页 | 行为不变 |

**ParseResult 新增字段：**
```python
# docling_parser.py — ParseResult dataclass 新增：
skipped_pages: int = 0   # 策略性跳过的页数（truncate 模式）
```

**skipped 页的观测方式：**
- `ParseResult.skipped_pages`：正式字段，不是动态字符串拼接
- `parse_failed_pages`：只记录 VLM API 真实失败的页数
- review 审计：通过 `runtime_options_json._parse_strategy` 知道用了什么引擎；skipped 信息通过 `state["warnings"]` 中的结构化消息记录
- parse_sources 保持稳定枚举值（`"vlm_ocr"`），不承载结构化元数据

### Step 3: `parse_pdf` 节点接入路由器 + 解析 warning

**文件:** `backend/app/graph/nodes/parse_pdf.py`

```python
from app.parsing.pdf_router import parse_pdf_routed

def parse_pdf(state: GraphState) -> GraphState:
    strategy = state.get("runtime_options", {}).get("_parse_strategy", "legacy")
    files = state.get("files", [])
    file_texts: list[str] = []   # 文件提取文本（不含 manual_notes）
    pages: list[dict] = []
    total_skipped = 0            # VLM truncate 跳过的页数
    total_real_failed = 0        # VLM API 真实失败的页数
    total_pages_all = 0          # 所有文件总页数
    page_offset = 0

    for file_item in files:
        path = Path(file_item["stored_path"])
        parsed = parse_pdf_routed(path, parse_strategy=strategy, vlm_page_limit_mode="truncate")

        if parsed.text:
            file_texts.append(parsed.text)
        for page in parsed.pages:
            ...
        # 累计真实失败页和 skipped 页
        total_real_failed += parsed.parse_failed_pages
        total_skipped += parsed.skipped_pages  # 新增字段，见 Step 2
        total_pages_all += parsed.total_pages
        page_offset += max(1, parsed.total_pages)

    # manual_notes 追加（现有逻辑不变，但单独跟踪）
    all_texts = list(file_texts)
    context = state.get("patient_context", {})
    manual_notes = context.get("manual_notes") or ""
    if manual_notes.strip():
        all_texts.append(f"manual_notes: {manual_notes.strip()}")

    state["parsed_text"] = "\n".join(all_texts)
    state["parsed_pages"] = pages

    # 解析结果告警
    # 关键约束：finalize_run.py:16 规则是 "errors 非空 → status=failed"
    # 因此：致命失败 → errors（run 标 failed），非致命告警 → warnings（run 正常完成）
    file_text_joined = "\n".join(file_texts)

    # 致命：所有文件解析后无文本 → errors → run failed
    if not file_text_joined.strip():
        state.setdefault("errors", []).append({
            "node": "parse_pdf",
            "message": "PDF 解析失败：未能从上传文件中提取任何文本内容",
        })

    # 非致命：skipped 页 → warnings → run 正常完成
    if total_skipped > 0:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"PDF 共 {total_pages_all} 页，仅解析前 {total_pages_all - total_skipped} 页（超出解析引擎页数上限），后续页面未被分析",
        })

    # 非致命：真实 OCR 失败页 → warnings → run 正常完成
    if total_real_failed > 0:
        state.setdefault("warnings", []).append({
            "node": "parse_pdf",
            "message": f"PDF 解析过程中 {total_real_failed} 页 OCR 失败，相关内容可能缺失",
        })

    return state
```

**设计要点：**
- 维护 `file_texts`（文件提取文本）和 `all_texts`（含 manual_notes）两个独立列表，避免备注掩盖全失败
- 全失败判断基于 `file_texts`（不含 manual_notes）
- **致命失败 → `errors`**（`finalize_run.py:16` 规则：errors 非空 → `status="failed"`）
- **非致命告警 → `warnings`**（`finalize_run.py:46` 持久化到 DB `warning_text` 列，不影响 status。review detail API 以 `warnings` 数组返回）
- warnings 使用与 errors 一致的结构化格式：`{"node": "parse_pdf", "message": "..."}`
- skipped 页和真实失败页是非致命的 → 写 `warnings`，run 正常完成
- **不修改 graph 状态机**（不设 `blocked=True`），不改 workflow.py 的条件边
- **已知上线限制：** Web UI 详情页当前只展示 `errors`，不展示 `warnings`。非致命告警通过 API `warnings` 字段可查。前端补 warnings 展示作为独立 UI 改动
- 所有现有 parser 构造 ParseResult 时依赖 `skipped_pages=0` 的默认值即可，无需逐个改调用方

**验收标准：**
1. **全失败**（所有文件解析后无文本）→ errors 非空 → `status="failed"`，用户看到解析失败消息
2. **200 页 PDF + VLM_OCR_MAX_PAGES=50** → 前 50 页被 VLM OCR 解析，后 150 页不被解析，run 正常完成（`status="success"`）。warnings 包含"仅解析前 50 页"。这是本期明确的已知限制，不是 bug。后续"文档分区"功能可补齐后页
3. **真实 OCR 失败页**（VLM API 超时/错误）→ warnings 包含失败页数提示，run 正常完成
4. **KB 路径**行为完全不变：超页数 PDF 仍整份 failed（`on_page_limit="fail"`）
5. **warnings 用户可见性（已知上线限制）**：本期 warnings 通过 review detail API 的 `warnings` 数组返回（DB 持久化到 `warning_text` 列）。**当前 Web UI 不展示 warnings**（详情页只展示 errors），这是本期接受的限制。管理员和开发者可通过 API / DB 查看。前端补 warnings 展示作为后续独立 UI 改动
6. **warnings 数据结构**：与 errors 一致，使用 `{"node": "parse_pdf", "message": "..."}` 结构化对象，确保前端后续展示时无需再改后端格式

### Step 4: Strategy 注入 review 创建流程

**文件:** `backend/app/services/review_service.py`

在 `create_review_with_progress()` 构建 runtime_options 时冻结 strategy：

```python
# 在现有 runtime_options 构建逻辑之后（~line 1306）添加：
from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
runtime_options["_parse_strategy"] = get_kb_default_pdf_parse_strategy(conn)
```

**冻结时点：run 创建时（INSERT 前）。**
- 通过 `runtime_options_json` 持久化到 `review_runs` 表
- `_build_workflow_state()` 读回时自动携带
- 后台线程立即执行（当前无队列延迟），冻结 vs 实时读差异极小
- 审计可追溯：`runtime_options_json` 记录了本次审核使用的引擎

**Retry 行为：**
- `retry_review()`（`review_service.py:1518`）从原 run 加载 `runtime_options_json`
- 然后调用 `create_review_with_progress()`，该函数会**重写** `_parse_strategy` 为当前默认值
- retry 使用管理员当前设置的引擎，不继承原 run 的冻结值

### Step 5: 配置变更 — router enabled 开关全链路统一

当前 `kb_pdf_engine_router_enabled` 有 4 个读取点，需要全部同步：

| 文件:行号 | 当前代码 | 改动 |
|-----------|---------|------|
| `config.py:119/359` | 字段定义 + env 读取 | 新增 `pdf_engine_router_enabled` 字段，优先级高于旧字段 |
| `kb_pdf_parser.py:33` | `get_settings().kb_pdf_engine_router_enabled` | 改为 `pdf_router.py` 内统一读取 |
| `system_settings_service.py:43` | `s.kb_pdf_engine_router_enabled` | 改为读新字段（或统一 helper） |
| `features.py:20` | 暴露 `kb_pdf_engine_router_enabled` | 保留旧键名（前端兼容），值从新字段取 |

**实现：**
- `config.py` 新增 `pdf_engine_router_enabled: bool | None`，默认 `None`
- 新增 computed property 或 helper：`None` 时回退 `kb_pdf_engine_router_enabled`
- 所有读取点统一调用此 helper，不各自读字段

### 间接调用链：`parse_pdf_mineru.py`

`parse_pdf_mineru.py:36` 在 `MINERU_ENABLED=false`（当前默认）时 fallback 到 `parse_pdf()` 节点。
- `MINERU_ENABLED=true` 时走 MinerU 独立解析，不受影响
- `MINERU_ENABLED=false` 时走 `parse_pdf()` → 路由器，行为正确
- **无需额外改动**

### Step 6: SQL bug 修复

**文件:** `backend/app/services/kb_service.py`

| 行号 | 函数 | 修复 |
|------|------|------|
| :287 | `_index_document_chunks` | SELECT 补 `parse_strategy` |
| :1180 | `reparse_kb_document` | SELECT 补 `d.parse_strategy`（:1223 读取，当前返回 None） |

### Step 7: 前端设置页改动

**文件:** `frontend/src/app/(admin)/kb/page.tsx`

1. **:227 提示文案**：从"仅影响后续新上传的 PDF"改为"影响后续新上传的 PDF 和新建的病例审核"
2. **ODL 选项补充说明**：当 strategy=opendataloader 时，补提示"病例审核将使用默认解析器（ODL 当前仅对知识库生效）"
3. **VLM 确认框**：改为"将使用内部 VLM API 进行 OCR 解析"（当前部署为内部 VLM）

**设置 API：** `get_pdf_engine_info()`（`system_settings_service.py:98`）返回的 `available_engines` 定义为 **KB 视角的可用引擎列表**。review 侧 ODL 降级到 legacy 是路由器运行时行为。

本期不新增 API 字段（避免前端类型变更的范围膨胀）。差异通过以下方式传达：
- 前端设置页 ODL 选项旁的文案说明（Step 7）
- 接口代码注释标注"KB 视角"

### Step 8: 产品语义记录

已有契约：管理员切换默认引擎只影响新 KB 文档。

本次扩展：**默认引擎同时影响新建的病例审核。**
- review 复用 KB 的引擎设置（系统部署内部 VLM，安全等级一致）
- ODL 在 review 中暂降级 legacy（API 容器无 Java），前端设置页体现此差异
- review 专属引擎设置留待后续按需迭代

---

## 降级行为

| 场景 | 行为 | 日志 |
|------|------|------|
| strategy=vlm_ocr + VLM 启用 | 走 GLM-OCR | INFO |
| strategy=vlm_ocr + VLM 禁用 | 降级 legacy | WARNING |
| strategy=opendataloader + API 容器（无 Java） | 降级 legacy | WARNING |
| strategy=opendataloader + Worker 容器（有 Java） | 走 ODL | INFO |
| strategy=legacy | 走 legacy | — |
| PDF_ENGINE_ROUTER_ENABLED=false | 强制 legacy | — |
| VLM OCR 超页数（200 页 + MAX=50，review 路径） | truncate：处理前 50 页，skipped_pages=150，warnings 记录 | INFO |
| VLM OCR 超页数（200 页 + MAX=50，KB 路径） | fail：整份 failed（行为不变） | ERROR |
| VLM OCR 全失败（API 不可达） | ParseResult(text="") → parse_pdf 写结构化 error | ERROR |
| VLM OCR 部分页真实失败 | ParseResult(parse_failed_pages>0) → 正常继续 | WARNING |

---

## 已知上线限制

| 限制 | 用户影响 | 后续方案 |
|------|---------|---------|
| **Web UI 详情页不展示 warnings（需产品签收）** | 200 页 PDF 只分析前 50 页时，用户看到 status=success 但看不到 skipped 提示。API `warnings` 字段可查。**上线前需产品确认接受此限制**，否则需将最小 warnings 展示纳入本期 | 后续独立 UI PR |
| ODL 在 review 中降级 legacy | 管理员选 ODL 时 review 实际用 legacy | Review 迁 worker 后解决 |
| VLM OCR 默认 50 页上限（truncate） | 超出部分不走 VLM OCR | 文档分区解析 |
| Sandbox 不走路由器 | Sandbox 用 legacy，可能与 review 结果不同 | Sandbox 迁 worker 后解决 |
| 后 150 页不补 legacy | 200 页 PDF 后半部分内容不被分析 | 文档分区解析 |

---

## 验证计划

### 单元测试 — `test_pdf_router.py`（新建）

| 用例 | 验证 |
|------|------|
| strategy="vlm_ocr" + VLM 启用 | 调用 VLM parser |
| strategy="vlm_ocr" + VLM 禁用 | 降级 legacy + warning 日志 |
| strategy="opendataloader" + ODL 可用 | 调用 ODL parser |
| strategy="opendataloader" + ODL 不可用 | 降级 legacy + warning 日志 |
| strategy="legacy" | 调用 parse_document |
| 非 PDF 文件 | 直接 parse_document |
| ROUTER_ENABLED=false | 强制 legacy |
| 新旧 flag 优先级 | 新 flag 显式 false 覆盖旧 flag |

### 单元测试 — VLM OCR `on_page_limit`

| 用例 | 验证 |
|------|------|
| 200 页 + MAX=50 + on_page_limit="truncate" | 前 50 页有文本，skipped_pages=150，parse_failed_pages 不含 skipped，parse_sources=["vlm_ocr"] |
| 200 页 + MAX=50 + on_page_limit="fail"（默认） | 整份 failed，text=""（KB 行为不变） |
| 30 页 + MAX=50 | 正常处理全部 30 页（两种模式行为一致） |
| 50 页 + MAX=50 | 正常处理全部 50 页（两种模式行为一致） |

### 单元测试 — parse_pdf 节点解析告警

| 用例 | 验证 |
|------|------|
| 所有文件解析后 file_texts 为空 | **errors** 包含 `{"node":"parse_pdf","message":"PDF 解析失败..."}` |
| file_texts 为空但 manual_notes 非空 | 仍触发全失败 **error**（manual_notes 不掩盖） |
| file_texts 非空 + manual_notes 存在 | 无 error，无 warning |
| VLM truncate 跳过 150 页 | **warnings** 包含"仅解析前 50 页"（非 errors，run 不 failed） |
| 前 50 页中 5 页 VLM API 真实失败 | **warnings** 包含"5 页 OCR 失败"（非 errors，run 不 failed） |
| legacy 解析正常 | 无 error，无 warning |

### KB 回归测试

| 用例 | 验证 |
|------|------|
| KB 上传 200 页 PDF + strategy=vlm_ocr | 仍整份 failed（on_page_limit="fail" 默认行为不变） |
| KB 上传 30 页 PDF + strategy=vlm_ocr | 正常处理（行为不变） |
| KB reparse | 修复后正确读取 doc row parse_strategy |

### 集成验证

| 场景 | 验证 |
|------|------|
| 新审核 + strategy=vlm_ocr + VLM_OCR_ENABLED=true | review 走 GLM-OCR |
| 新审核 + 200 页 PDF + strategy=vlm_ocr | 前 50 页 VLM OCR，run status=success，warnings 包含 skipped 提示 |
| 新审核 + strategy=legacy | review 走 legacy |
| 新审核 + strategy=opendataloader（API 容器） | 降级 legacy + warning 日志 |
| 管理员切换引擎 → 新审核 | 新审核用新 strategy |
| retry 审核 | 使用当前默认 strategy（非继承） |
| KB reparse | 修复后正确读取 doc row strategy |
| 快速路径（upload/chat） | 不受影响 |
| Sandbox | 不受影响，走 legacy |
| VLM 全失败（mock API 不可达） | errors 包含解析失败消息，status=failed |

### Warnings round-trip 测试

| 场景 | 验证 |
|------|------|
| parse_pdf 写入结构化 warnings → finalize_run 持久化 | DB `warning_text` 列包含 JSON 数组 |
| GET /reviews/{run_id} 返回 detail | `warnings` 字段包含结构化对象 `[{"node":"parse_pdf","message":"..."}]` |
| 有 warnings 无 errors 的 run | status=success（不是 failed） |

### 设置页回归

| 场景 | 验证 |
|------|------|
| 切换到 vlm_ocr | 提示文案正确 |
| 切换到 opendataloader | review 降级说明可见 |
| 切换到 legacy | 无额外提示 |

### 非功能验证 — API 线程模型

| 场景 | 验证 |
|------|------|
| 预发环境，单个 50 页 review + strategy=vlm_ocr | 从 `queued` 到终态完成时间符合当前基线（目标 30-90 秒；若稳定超过 120 秒，需要在发布单解释并重新评估是否上线） |
| 预发环境，并发 3 个 50 页 review + strategy=vlm_ocr | 不出现 PG 连接池获取超时、API 5xx、run 长时间卡在 `queued/running` |
| 灰度窗口观测 | `review_runs.duration_ms`、VLM truncate 次数、VLM 全失败/真实失败页告警、ODL/VLM 降级日志可被追踪并人工核对 |

---

## 文件改动清单

| 文件 | 操作 |
|------|------|
| `backend/app/parsing/pdf_router.py` | **新建** — 路由器 |
| `backend/app/parsing/kb_pdf_parser.py` | 改为 pdf_router 薄包装 |
| `backend/app/parsing/docling_parser.py` | ParseResult dataclass 新增 `skipped_pages: int = 0` 字段 |
| `backend/app/parsing/vlm_ocr.py` | 新增 `on_page_limit` 参数，truncate 模式处理前 N 页，返回 `skipped_pages` |
| `backend/app/graph/nodes/parse_pdf.py` | 换 import + 读 strategy + 解析 warning |
| `backend/app/services/review_service.py` | `create_review_with_progress` 注入 `_parse_strategy` |
| `backend/app/services/kb_service.py` | :287/:1180 SQL 补 `parse_strategy` |
| `backend/app/core/config.py` | 新增 `pdf_engine_router_enabled` 字段 + computed helper |
| `backend/app/services/system_settings_service.py` | :43 改为读新字段；`get_pdf_engine_info()` 补代码注释标注 KB 视角 |
| `backend/app/api/v1/features.py` | :20 值从新字段取，保留旧键名 |
| `frontend/src/app/(admin)/kb/page.tsx` | 提示文案 + ODL 降级说明 + VLM 确认文案 |
| `backend/tests/unit/test_pdf_router.py` | **新建** |

## 发布、观测与回滚

### 上线前提

- [ ] 产品负责人在发布单或 PR checklist 中明确签收"Web UI 不展示 warnings"限制（或决定本期补最小 UI）
- [ ] 预发完成单个 50 页 review 与并发 3 个 50 页 review 的基线验证，并将结果附在发布单中

### 观测项

| 信号 | 来源 | 关注点 |
|------|------|--------|
| VLM OCR truncate 次数 | 日志 `"processing first %d pages (truncate mode)"` | 判断 50 页上限是否合理 |
| VLM OCR 真实失败页 | `warning_text` 中 "OCR 失败" 消息 | API 可用性 |
| ODL 降级次数 | 日志 `"ODL unavailable, falling back to legacy"` | 预期发生在 API 容器，worker 中出现则是部署异常 |
| VLM 禁用降级 | 日志 `"VLM disabled"` | 预期行为 |
| Review run 的 `_parse_strategy` 分布 | `review_runs.runtime_options_json` | 确认管理员设置生效 |
| Review duration | `review_runs.duration_ms` | 50 页 review 是否稳定落在预期时延内 |
| 连接池/获取超时 | API 日志中的 PG pool acquire timeout / DB 连接异常 | API 线程模型是否被压垮 |

### 回滚

**触发条件（最小执行版）：**
- 灰度窗口内连续 3 个 review 因 VLM 全失败进入 `status=failed`
- 预发/灰度并发验证出现 PG 连接池获取超时、明显 API 5xx、或 run 长时间卡在 `queued/running`
- 50 页 review 的完成时间稳定超过 120 秒，且不是外部环境偶发抖动

**回滚步骤：**
1. 设置环境变量 `PDF_ENGINE_ROUTER_ENABLED=false`
2. 重启 API 服务
3. 所有 PDF 解析（KB + review）强制走 legacy
4. 已创建的 run 中 `_parse_strategy` 已冻结，但路由器会忽略它（router disabled → 强制 legacy）

### 灰度

**控制面说明：**
- `get_kb_default_pdf_parse_strategy()` 先读 `system_settings.kb_default_pdf_parse_strategy`，只有未配置时才回退 `PDF_PARSE_ENGINE_DEFAULT`
- 因此在灰度/生产环境中，**以系统设置为准**；`PDF_PARSE_ENGINE_DEFAULT` 仅用于本地开发、初始化或 DB 尚未配置时
- 该默认引擎是**全局默认值**：同时影响新 KB 文档和新建 review；**本期不提供 review-only 灰度开关**

**灰度步骤：**
1. 保持默认引擎为 `legacy`，先验证路由器接线和回滚链路本身可用
2. 由管理员通过系统设置将默认引擎切到 `vlm_ocr`，在小范围灰度窗口观察上述观测项
3. 若观测项不满足阈值，先将系统设置切回 `legacy`
4. 若需要立即全量止损，再关闭 `PDF_ENGINE_ROUTER_ENABLED` 并重启 API

## 实施顺序

1. **PR-1**: SQL bug 修复（:287, :1180）
2. **PR-2**: vlm_ocr.py 超页数改为前 N 页 + pdf_router.py + parse_pdf 接入 + strategy 注入 + config 全链路 + 前端 + 测试
