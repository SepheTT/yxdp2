# PDF/OCR 解析流水线简化 + Adapter 引入计划（2026-05-22，rev11）

> **目的**：把 PDF 解析栈从"6 个 parser + 5 个死配置 + 3 个上传入口 + 1 个云端 OCR 硬绑定"收敛到"2 个 parser + 1 个 OCR adapter + 业务侧改动最小化"的状态。
>
> **作者**：Ryan（与 Claude 协作）。本文档供 codex 独立 review。
>
> **版本**：rev11（2026-05-23，**P1-B 收尾版**）—— P0/P1-A/P2/P3/P3.8/P1-B 已实现并合入远端 `main`；P4（官方 SDK Server）与 P5（vLLM）从当前主线移出，保留为历史备选方案而非待开发任务。差异详见 §11 修订记录。
>
> **背景**：现状由 explore agent 全量调研产出；OCR 调用方式分析（智谱云 `/layout_parsing` vs 自部署 vLLM/SDK Server）见本文 §1.4。rev10 明确：当前路线采用 adapter 中间层 + `zhipu_cloud` 后端，不继续开发官方 SDK Server / vLLM 后端。
>
> **关键澄清**："业务侧零侵入"承诺已收窄为"**vlm_ocr_parser.py 内部逻辑零侵入**"。业务侧 vlm_ocr 调用点（认证 token + trace header）需一次性改 ~8 行；之后切换后端业务侧无改动。文中所有"一行不动" / "0 行改动" 旧文案已在 rev3 清理。

---

## 0. TL;DR（执行摘要）

| 类别 | 数量变化 |
|---|---|
| Parser 文件（`backend/app/parsing/`） | 8 → 7（阶段 A 后；含兼容期保留的 docling/ocrmypdf/paddle）→ 7（阶段 B 后；保留 types/pdf_router/fast_parser/vlm_ocr_parser/non_pdf_parser/kb_pdf_parser/chunker） |
| PDF 上传 HTTP 端点 | 3 → 1（其余 deprecated；先扩 library contract，再前端迁移） |
| OCR 相关环境变量 | 12 → 7（含 ADAPTER_INTERNAL_TOKEN + ZHIPU_API_KEY 重命名） |
| PDF 解析 strategy 枚举 | 5（legacy/opendataloader/vlm_ocr/adaptive/auto） → 2（`fast`/`vlm_ocr`），legacy 兼容期 1 个 minor version |
| 业务侧 OCR 后端切换的代码改动 | 每次 ~50–200 行 → **adapter 内部改动**；业务侧 vlm_ocr.py 仅认证/trace 一次性改 ~8 行 |

**关键架构变化**：在业务进程与 OCR 后端之间插入一个轻量 FastAPI **Adapter Service**，对外保持智谱云 `/api/paas/v4/layout_parsing` 的 schema 契约，当前仅启用 `zhipu_cloud` 后端。`glmocr_sdk` / `vllm` 曾作为三方案中的自部署备选，但 rev10 起不再纳入当前开发路线。**Adapter 上线时业务侧 vlm_ocr.py 一次性改 ~8 行**（认证 token + trace header），之后 OCR 调用边界固定在 adapter。

**当前完成度**：P0/P1-A/P2/P3/P3.8/P1-B 已完成并合入远端 `main`。`legacy` fallback 已删除；`adaptive` / `opendataloader` 历史行由 DB 初始化归一到 `vlm_ocr`，运行时不再接受旧值。P4/P5 不再作为必做项。

---

## 1. 背景与现状

### 1.1 用户场景

四类 PDF 入口，三个 HTTP 端点：

| 场景 | 前端入口 | HTTP 端点 | 同步/异步 |
|---|---|---|---|
| Case/Review 病历审查 | `UnifiedSkillRunPage.tsx` | `POST /api/v1/files` | 同步上传 + 运行时同步解析 |
| KB 知识库（旧入口） | `(admin)/kb/page.tsx` | `POST /api/v1/kb/documents` | 异步（arq `kb_ingest`） |
| Library 统一库 | `library/UploadDialog.tsx` | `POST /api/v1/library/files/upload` | 异步 + 同步抽 inline |
| Chat 聊天附件 | `chat/[sessionId]/page.tsx` | 同 Library（`upload_origin=chat`） | 同步 inline + 异步全量 |
| Sandbox 沙箱调试 | `SandboxGatePanel.tsx` | `POST /api/v1/files` | 同步 |

### 1.2 当前 Parser 后端清单

| 文件 | 角色 | 状态 |
|---|---|---|
| `pdf_router.py` | 按 strategy 分发 | ✅ 保留 |
| `docling_parser.py` | "legacy" 5 级 fallback（pypdf→heuristic→docling→ocrmypdf→paddle） | ⚠️ 拆解；保留 `ParseResult` |
| `vlm_ocr.py` | 智谱 `/layout_parsing` 调用 | ✅ 保留（指向 adapter） |
| `adaptive_parser.py` | pymupdf + 按页 VLM OCR | ⚠️ 与 vlm_ocr 合并后删除 |
| `opendataloader_parser.py` | ODL（需 Java 11+） | ❌ 删除 |
| `kb_pdf_parser.py` | KB worker 薄封装 | ✅ 保留 |
| `ocrmypdf_runner.py` | ocrmypdf sidecar | ❌ 删除 |
| `paddle_ocr.py` | PaddleOCR fallback | ❌ 删除 |
| `chunker.py` | KB 分块 | ✅ 保留 |
| `graph/nodes/parse_pdf_mineru.py` | MinerU 节点 | ❌ **完全死代码**（节点不挂在任何 workflow，且 `settings.mineru_enabled` 字段不存在） |

### 1.3 死配置/重复

- `MINERU_ENABLED` —— `Settings` dataclass 里压根没这个字段，但有代码读它（AttributeError）。
- `ODL_FORCE_OCR` / `ODL_OCR_LANG` —— Settings 有字段，但 `opendataloader_parser.py` 里完全不读。
- `KB_PDF_ENGINE_ROUTER_ENABLED` —— 与 `PDF_ENGINE_ROUTER_ENABLED` 同义，仅作为 fallback 名存在。
- `ingest_service._extract_pdf_adaptive()` —— 与 `adaptive_parser.parse_pdf_adaptive()` 是近重复实现。
- `docling_parser._parse_with_docling()` —— 生产环境无 docling 包，永远静默失败。
- `paddle_ocr.py` —— 触发条件需 ocrmypdf 也失败 + paddleocr 装了，工程上几乎不进入。

### 1.4 OCR 调用方式现状

`backend/app/parsing/vlm_ocr.py:100-115` 现在做的事：

```python
api_url = s.vlm_ocr_api_base + "/layout_parsing"     # 智谱专用 OCR 端点
payload = {
    "model": s.vlm_ocr_model,                          # "glm-ocr"
    "file": f"data:application/pdf;base64,{b64_data}", # 整 PDF base64
}
```

**关键事实**：`/layout_parsing` 是**智谱云专有端点**。自部署 GLM-OCR 不提供这个 path；因此若未来要换成自部署后端，必须经 adapter 做 schema 适配。

| 历史备选形态 | URL | 接受输入 | 是否含版面分析 |
|---|---|---|---|
| 智谱云 | `POST /api/paas/v4/layout_parsing` | 整 PDF base64 | ✅ 内置 PP-DocLayout-V3 |
| 官方 SDK Server（`pip install glmocr[server]`） | `POST /glmocr/parse` | `images` list 或 `file`（MaaS 兼容字段） | ✅ 内置 PP-DocLayout-V3 |
| vLLM/SGLang | `POST /v1/chat/completions` | **单张图片**，每次一张 | ❌ 需自行做 |

→ **rev10 结论**：当前只落地 adapter + 智谱云 `zhipu_cloud` 后端。SDK Server / vLLM 仍说明为历史备选，不作为当前待开发路线。

### 1.5 合规背景（驱动本计划的根因）

- 项目场景为**药学点评 / 病历审查**，PDF 内含 PHI。
- 当前所有 PDF 整体 base64 上传到智谱云。
- 长期看必须能在内网部署 OCR；短期可能保留云通道作为灾备/对比。

---

## 2. 总体目标

### 2.1 目标态

```
[业务代码]                  [Adapter Service]                [OCR 后端]
backend/app/parsing/        ocr-adapter/                    当前仅启用：
├── pdf_router.py           POST /api/paas/v4/              └── 智谱云 zhipu_cloud
├── fast_parser.py    ─────► layout_parsing
└── vlm_ocr_parser.py       （schema 与智谱云一致）
    └── 内部全部调
       layout_parsing
```

历史备选 `glmocr_sdk` / `vllm` 只保留 placeholder 和边界说明；当前不实现、不验收、不进入部署路径。

**业务侧改动**（rev3 更正：rev1/rev2 早期文案"一行不动"已废止）：
- `VLM_OCR_API_BASE` 指向 adapter（docker-compose env 3 处）
- 业务 OCR 调用点（合并前是 `vlm_ocr.py`、合并后是 `vlm_ocr_parser.py`）改 ~8 行：去掉 vendor key Bearer，改用 `VLM_OCR_INTERNAL_TOKEN`；接受 `trace_context: dict | None` 参数透传给 adapter（业务侧不直接拼 X-* header；详见 §3.3.2.2）
- 详见 §3.3.2.1 认证模型 + §4.2 trace 透传

### 2.2 不在范围（Out of Scope）

- Non-PDF 格式（docx/xlsx/csv/图片）的解析逻辑不动
- 知识库 chunker / embedding 流程不动
- LLM 主链路（MiniMax-M2.5）不动
- 不改 chart_qc 的 `pdf_page` 表写入路径（chart 专用）
- 不改 `ingest_service.extract_inline_context(pdf_mode="text_layer_only")` —— 这是 chat 上传的同步抢首屏路径，**不**经 VLM OCR、**不**经 adapter，本计划完全不动它。chat 异步全量解析才会经 adapter

### 2.3 必须保留的能力

1. **快速纯文本解析**（pymupdf text layer，毫秒级）—— 用于 Chat inline / 小文件抢首屏
2. **VLM OCR 解析**（含版面/表格）—— 用于扫描件 + 含表格的医疗 PDF
3. **页限制行为差异**：review/sandbox = `truncate`（截断不阻塞流程）；KB = `fail`（严格入库）
4. **现有 KB 已存量行**：`kb_documents.parse_strategy` 列里的老枚举值要平滑迁移

---

## 3. 分阶段计划

### Phase P0 · 死代码清理（零风险，1 天）

**依赖**：无。

**目的**：把"任何运行路径都不依赖的代码"删干净，缩小后续阶段的 review 面。

| 改动 | 文件 |
|---|---|
| 删除 mineru 节点 | `backend/app/graph/nodes/parse_pdf_mineru.py` |
| 删除 mineru 相关 import / wiring（如果有） | grep 确认 `parse_pdf_mineru` 无任何 import |
| 删除三个死环境变量字段 | `backend/app/core/config.py`：`mineru_enabled`（如存在）、`odl_force_ocr`、`odl_ocr_lang` |
| 删除 docker-compose 中对应变量 | `docker-compose.prod.yml` 中 `ODL_FORCE_OCR` / `ODL_OCR_LANG`（确认 docker-compose.yml 中无） |
| 加 deprecation 注释 | `KB_PDF_ENGINE_ROUTER_ENABLED` 老名字保留兼容 1 个版本，但加 deprecation warning log |
| **全仓 grep 引用面** | 删字段前 grep 整仓（含 `scripts/`、`.github/workflows/`、`docs/`、`*.example`、`*.env.*`）确认无任何引用 `ODL_FORCE_OCR` / `ODL_OCR_LANG` / `MINERU_ENABLED`；运维同学脚本里若有引用需先通知 |
| **API key 移出默认值** | `docker-compose.yml` 中 `VLM_OCR_API_KEY` 当前明文带真值默认；改成 `${VLM_OCR_API_KEY:-}`（空默认）。真实 key 仅存在于 `.env` / `.env.production`（已在 .gitignore）。同步检查 git history 是否需要 BFG 清理（视泄漏严重度） |

**验收**：
- `grep -r 'mineru\|ODL_FORCE_OCR\|ODL_OCR_LANG' backend/ docker-compose*.yml scripts/ .github/ docs/` 仅命中 git history
- `grep -r 'VLM_OCR_API_KEY:.*ea15' .` 命中数为 0（确认 key 不再在工作区任何文件里）
- 全量单测通过
- `uvicorn` 启动不报 AttributeError

**风险**：极低。所有改动都是删除"无人调用"的代码。

**回滚**：`git revert` 单 commit。

---

### Phase P1 · Parser 收敛（中风险，3~5 天）

**依赖**：P0 完成（避免在死代码基础上重构）。

**目的**：把 6 个 parser 收敛到 2 个；定义清晰的 `fast` / `vlm_ocr` 二态枚举。

#### P1.1 新建抽象类型文件

```
backend/app/parsing/types.py
```

把 `ParseResult` dataclass 从 `docling_parser.py:??` 搬到 `types.py`。所有 parser import 改路径。

#### P1.2 重写 `fast_parser.py`

```python
# backend/app/parsing/fast_parser.py（新）
def parse_pdf_fast(path: Path) -> ParseResult:
    """pymupdf text layer only. <50 字符的页直接留空，不 fallback。

    For: Chat inline 抢首屏 / 已知数字版 PDF。
    """
    # 仅 pymupdf；失败/低字符不再 fallback 到 docling/ocrmypdf/paddle
```

#### P1.3 合并 `adaptive_parser.py` + `vlm_ocr.py` → `vlm_ocr_parser.py`

**关键语义**（应 codex C-P1-2 review，明确写清）：合并后 `parse_pdf_with_vlm` 是 **selective OCR**，不是整 PDF VLM。流程：

1. **Phase 1（始终先跑）**：pymupdf blocks-mode 逐页提文本
2. **Phase 2（仅命中页）**：把 strip 后字符数 `< PAGE_TEXT_THRESHOLD (50)` 的页面拼成临时 PDF，分批送 adapter `/api/paas/v4/layout_parsing`
3. 文本页面 + OCR 页面 merge 为 `ParseResult.pages`

```python
# backend/app/parsing/vlm_ocr_parser.py（新）
def parse_pdf_with_vlm(path: Path, *, on_page_limit: str = "fail") -> ParseResult:
    """Selective VLM OCR：先 pymupdf 扫一遍，<50 字符的页才批量送 VLM。

    **不是**整 PDF VLM。文本版 PDF 实测不会触发任何 VLM 调用（成本/速度优势）。
    扫描件 PDF 每页都送 VLM。混合 PDF 只送有图像内容的页。

    For: 含扫描件/表格的医疗 PDF。

    Args:
        on_page_limit: 当批次内待 OCR 的页数超 vlm_ocr_max_pages（默认 100）时：
            "fail" (KB 严格入库) | "truncate" (review/sandbox/inline 不阻塞流程)
    """
    # 复用现 adaptive_parser 的 phase 1 + phase 2 逻辑
    # phase 2 调智谱 /layout_parsing（实际指向 adapter，见 P3）
    # 与现有 49 个 vlm_ocr 单测兼容（response schema 不变）
```

**输出与现 `adaptive_parser.parse_pdf_adaptive()` 等价**（pages 字段含 `page_no` / `text` / `source ∈ {pymupdf, vlm_ocr, ocr_failed}`）。

#### P1.4 改 `pdf_router.py`（策略映射 —— rev2 重写）

**❌ rev1 的方案错了** ── 把 `legacy` 直接映射到 `fast` 会**静默丢失 OCR 能力**：

- `docling_parser.py:472` 显示 legacy 链真的会调 `ocrmypdf` 做 OCR；之后还有 paddle fallback (`:481`)
- `database_pg.py:3614` 把 _所有存量 PDF kb_documents_ backfill 成 `legacy`

直接 `legacy → fast` = 所有存量扫描件 KB 文档失去 OCR，re-parse 后变空文本。

**✅ rev2 正确方案**（分两阶段）：

**阶段 A · 兼容期（已完成；与 P1 同步上线，保留 1 个 minor version）**：
- 新文档默认 strategy = `vlm_ocr`（已含 selective OCR）
- 老 strategy 名仍受支持（运行时映射）：
  | 老值 | 新值 | 兼容期内行为 |
  |---|---|---|
  | `legacy` | （**不映射**） | 仍走 ocrmypdf+paddle fallback 链（保留 `docling_parser.py` 的 PDF 路径作为兼容代码 1 个版本）|
  | `opendataloader` | `vlm_ocr` | 立即映射（生产几乎无人用 ODL；可硬切；rev11 后 DB 初始化归一 + runtime fail-closed） |
  | `adaptive` | `vlm_ocr` | 立即映射（adaptive 即 selective OCR，新 vlm_ocr 行为等价；rev11 后 DB 初始化归一 + runtime fail-closed） |
  | `vlm_ocr` | `vlm_ocr` | 不变 |

**阶段 B · 一次性 backfill（已完成）**：
- `scripts/parse_strategy_backfill.py` 已把存量 `parse_strategy='legacy'` 的 PDF 行按文本层密度标记：
  - 全文本 PDF → 改为 `fast`
  - 含图像页 PDF → 改为 `vlm_ocr`
- apply 阶段只改 `kb_documents.parse_strategy`，不触发 reparse、不入队、不改 chunks。
- `legacy` 行归零后已删除 `docling_parser.py` PDF 路径、`ocrmypdf_runner.py`、`paddle_ocr.py`。
- rev11 追加收敛：`adaptive` / `opendataloader` 历史行由 DB 初始化归一到 `vlm_ocr`，运行时旧值 fail-closed。

**实现位置**：
- P1.4 完成阶段 A
- P1.5 删除 `docling_parser.py` 的 PDF 路径**改到阶段 B 之后**（即 P1.5 仅删确认无用的 opendataloader / paddle / ocrmypdf 中"在阶段 A 仍要的"暂保留）
- 详见修订后的 P1.5

#### P1.4.1 settings API / UI / 类型迁移（rev3 新增，应 codex C2-P1-1）

**历史现状（实施前已验证）**：
- `backend/app/services/system_settings_service.py:15` `_VALID_PDF_STRATEGIES = {"legacy", "opendataloader", "vlm_ocr"}` —— 没有 `fast`
- `frontend/src/app/(admin)/kb/page.tsx:465` 硬编码 SelectItem：Legacy / OpenDataLoader（本地，需 Java） / GLM-OCR（在线）
- `frontend/src/lib/api.ts:1299` 前端类型也只有这三个

**rev3 / rev11 结果清单**（与 P1.4 阶段 A + P1-B 收敛同步）：

| 文件 | 改动 |
|---|---|
| `backend/app/services/system_settings_service.py:15` | `_VALID_PDF_STRATEGIES = {"fast", "vlm_ocr"}`；`legacy` / `adaptive` / `opendataloader` 均为 removed |
| 同上 | `get_kb_default_pdf_parse_strategy()` 默认返回 `"vlm_ocr"`；removed/invalid 值使用配置默认，必要时降到 `"fast"` |
| `frontend/src/app/(admin)/kb/page.tsx:465` | SelectItem 仅保留 `fast`（"文本层，无 OCR"）+ `vlm_ocr`（"GLM-OCR（在线）"） |
| `frontend/src/lib/api.ts:1299` 附近 | 前端 type 同步 |
| `backend/tests/` | strategy 校验单测：fast/vlm_ocr 接受；legacy/ODL/adaptive/unknown fail-closed |
| `backend/app/core/database_pg.py` | DB 初始化将 `adaptive` / `opendataloader` 归一到 `vlm_ocr`；运行时不再保留 alias |

**单测**：
- `backend/tests/unit/test_system_settings_pdf_strategy.py` / `test_pdf_router.py` / `test_pdf_strategy_alias_migration.py`：
  - 老值 `opendataloader` / `adaptive` 经 DB 初始化迁移到 `vlm_ocr`；若运行时仍收到则 fail-closed
  - 新值 `fast` 接受
  - 无效值 `mineru` 拒绝

#### P1.4.2 最终 router 状态矩阵（rev3 新增，应 codex C2-P0-2）

**问题**：rev2 多处写 `VLM_OCR_ENABLED=false` 时"降级到 pymupdf only"，但 `backend/app/parsing/pdf_router.py:115` 实际是降级到 `parse_document()`（legacy 链含 ocrmypdf+paddle）。P1 阶段 B 删 legacy 后 escape hatch 行为又变。本节固化各阶段行为，避免实施期再撞。

**Router 行为矩阵**：

| strategy 值 | P0 现状 | P1-A（兼容期内） | P3（adapter 上线后） | P1-B（backfill 后删 legacy） |
|---|---|---|---|---|
| `fast` | 不支持（rejected） | pymupdf only；空文本不 fallback | 同 P1-A | 同 P1-A |
| `vlm_ocr` | 调智谱 layout_parsing；`VLM_OCR_ENABLED=false` 降级 `parse_document()` | selective OCR（pymupdf + 低文本页送 adapter）；`VLM_OCR_ENABLED=false` 降级 `parse_document()` | 同 P1-A 但 adapter 而非智谱直连 | selective OCR；`VLM_OCR_ENABLED=false` 降级 `fast`（pymupdf only） |
| `legacy` | pypdf→docling→ocrmypdf→paddle | 同 P0 | 同 P0 | **拒绝**（DB backfill 完无此值） |
| `opendataloader` | 走 ODL，失败降级 legacy | 运行时映射 `vlm_ocr` + warning | 同 P1-A | DB 初始化归一到 `vlm_ocr`；运行时拒绝 |
| `adaptive` | 不在 router 默认枚举内 | 运行时映射 `vlm_ocr` + warning | 同 P1-A | DB 初始化归一到 `vlm_ocr`；运行时拒绝 |

**关键决策**：
- **阶段 A `VLM_OCR_ENABLED=false` 行为**：保留当前"降级到 legacy 链"语义（避免 P1 期间双重变更）；事故快速止血开关
- **阶段 B `VLM_OCR_ENABLED=false` 行为**：变更为"降级到 fast"（pymupdf only），因为 legacy 链已删；这是预期的发布行为
- **阶段 B 图像文件行为**：`.png` / `.jpg` / `.jpeg` / `.bmp` / `.tif` / `.tiff` 不再走 PaddleOCR fallback；若需要 OCR，应包装为 PDF 并使用 `vlm_ocr`，或另起显式 image OCR 方案。
- **场景级 fail-closed**：KB 严格入库（`page_limit_mode="fail"`）下，若 strategy=`vlm_ocr` 且 `VLM_OCR_ENABLED=false`，**rev3 选择**：阶段 A 走 legacy（保留 OCR 能力）；阶段 B 走 fast（接受能力降级，因为彻底关 OCR 是用户主动决策）

**docs 同步**：
- `00_READ_FIRST_FOR_CODER_CLAUDE.md` PDF 解析章节贴此矩阵
- KB 页面 UI 提示语在阶段 B 上线时同步改"关闭 VLM_OCR_ENABLED 后扫描件将无法识别"

#### P1.5 拆解 docling_parser.py，分步删除（rev2 分两阶段）

**⚠️ 不能整体删 `docling_parser.py`** —— 它**同时承担 6 种格式的解析**（验证：grep 显示 line 34/86/123/408/520/525 分别处理 docx/xlsx/csv/tsv/md/txt）。

**阶段 A（与 P1.4 兼容期同步）**：

1. **新建** `backend/app/parsing/non_pdf_parser.py`，把以下函数搬过来：
   - `_extract_docx_text()`（docling_parser.py:34）
   - `_extract_xlsx_text()`（line 86）
   - `_extract_csv_text()`（line 123）
   - 以及对应的 docx/xlsx/csv/tsv/md/txt suffix 分发逻辑（line 408 / 520 / 525）
2. **新建** `backend/app/parsing/types.py`，把 `ParseResult` dataclass 搬过来
3. **删除** `backend/app/parsing/opendataloader_parser.py`（ODL 立即下线，几乎无人用）
4. **删除** `backend/app/parsing/adaptive_parser.py`（功能已并入 vlm_ocr_parser.py）
5. 更新所有 `from app.parsing.docling_parser import ParseResult` 到 `from app.parsing.types import ParseResult`

**阶段 A 暂保留**（等待阶段 B 才删）：
- `docling_parser.py` 中 PDF 5 级 fallback 链（pypdf / heuristic / docling / ocrmypdf / paddle）—— 给 `parse_strategy='legacy'` 存量行兜底
- `backend/app/parsing/ocrmypdf_runner.py`
- `backend/app/parsing/paddle_ocr.py`

**阶段 B（兼容期结束 + backfill 完成后）**：
6. 跑 P1.4 阶段 B 的 backfill 脚本（DB 里没有 `parse_strategy='legacy'` 后才能进行）
7. 删 `docling_parser.py` 的 PDF 路径；此时该文件已空，删文件
8. 删 `ocrmypdf_runner.py` / `paddle_ocr.py`

**目标态**（rev3 订正：rev2 误写"5 个文件"）：`backend/app/parsing/` 共 **7 个文件** —— `types.py` / `pdf_router.py` / `fast_parser.py` / `vlm_ocr_parser.py` / `non_pdf_parser.py` / `kb_pdf_parser.py` / `chunker.py`。

#### P1.6 重命名环境变量

- `KB_PDF_ENGINE_ROUTER_ENABLED` 标记 deprecated（仍兼容读）
- 推荐统一用 `PDF_ENGINE_ROUTER_ENABLED`
- `PDF_PARSE_ENGINE_DEFAULT` 枚举值校验：仅接受 `fast` / `vlm_ocr`，老值映射并打 warning

#### P1.7 删 `ingest_service._extract_pdf_adaptive()` 重复实现（rev2 修正参数）

改成调：

```python
result = vlm_ocr_parser.parse_pdf_with_vlm(path, on_page_limit="truncate")
text = "\n\n".join(p["text"] for p in result.pages if p["text"])[:max_chars]
```

**⚠️ 注意 rev1 写错了**：rev1 写 `on_page_limit="fail"` —— 但 inline context 路径是**抢首屏**的同步调用，超 100 页 fail 会导致 chat/library 上传卡死。**改为 `truncate`**（取前 100 页够 inline 用；异步全量解析仍会再跑一次 fail 模式入 KB）。

并发现 codex C-P1-2 担心的"语义改变"实际不存在：因为 P1.3 合并后的 `parse_pdf_with_vlm` 本身就是 selective OCR（pymupdf + 低文本页 VLM），与现 `_extract_pdf_adaptive` 行为等价。但 `on_page_limit` 默认值切错会产生新 bug —— rev2 明确写 `"truncate"`。

#### P1.8 数据库现有数据兼容

`kb_documents.parse_strategy` 列可能有老值。**不**做 DB 迁移；运行时映射即可。监测一个月后再做 backfill。

**验收**：
- 全量单测通过（含 49 个 vlm_ocr 单测）
- **chunker contract test**：新 parser 输出的 `ParseResult.pages` 通过 `chunker.chunk_pages()` 单测（≥3 页 PDF，含每页 `page_no` / `text` / `source` 字段完整）
- **selective OCR 页映射 test（rev3 新增，应 codex C2-P1-4）**：
  - 准备 5 页混合 PDF fixture（第 1/3/5 页有文本层；第 2/4 页是图像扫描）
  - 跑 `vlm_ocr_parser.parse_pdf_with_vlm(fixture)`
  - 断言 `result.pages` 长度 == 5
  - 断言每页 `page_no` 严格递增 1→5（无错位 / 无遗漏 / 无重复）
  - 断言 source 分布：`pages[0/2/4].source == "pymupdf"`；`pages[1/3].source == "vlm_ocr"`（mock VLM 返每页特征字符串如 "OCR_PAGE_2"）
  - 断言文本内容：OCR 页文本含 mock 返回的特征字符串
  - 这关系到后续 evidence 页码引用和审计；当前 `adaptive_parser.py:87` 有 batch 页回填逻辑，但 `vlm_ocr.py` 没有 —— 合并时必须保留
- 跑下面三组真实数据回归：
  - 数字版 PDF（病历模板打印件）×3
  - 扫描件 PDF（拍照 / OCR 件）×3
  - 含表格的 PDF（检验报告 / 医嘱）×3
- 解析结果文本量与改前对比差异 < 5%
- chart_qc 走 review 全链路跑通
- KB 上传 docx / xlsx / csv 各一份能正常入库（验证 `non_pdf_parser.py` 拆分无回归）
- `ingest_service._extract_pdf_adaptive()` 已删，全仓 grep 无残留

**风险**：中。改动跨多个文件，潜在的边缘情况（如老 strategy 名混用）。

**回滚**：分多个 commit；每个 commit 独立可 revert。

---

### Phase P2 · 上传入口统一（高风险，5~8 天 —— rev2 顺序与契约重写）

**依赖**：P0 完成。**P2.0 必须先于 P2.3 前端迁移**；其他可与 P1 并行。

**目的**：3 个上传 HTTP 端点 → 1 个。

**⚠️ rev2 核心修正**（应 codex C-P0-1 + C-P1-3）：rev1 直接把 case/sandbox 迁到 `/library/files/upload` 会**把病历当 KB 入库**。证据：
- `backend/app/api/v1/files.py:8` 明确"It does NOT create kb_documents or enqueue ingest"
- `backend/app/api/v1/library.py:481` "Create placeholder kb_documents and enqueue async ingest"（无条件对每上传都建 doc）

直接迁移 = PHI 污染 + 权限边界破坏 + 索引投毒。**必须先扩 library 后端契约**再前端迁。

#### P2.0 扩展 library upload 后端契约（前置步骤，必须先做）

**a. 加 4 个 KB metadata 字段 + doc_type enum 对齐**（应 codex C-P1-3 缺失项 + C4-P1-1 doc_type 校验）

`backend/app/api/v1/library.py` `upload_library_files()` 参数加：
```python
version_label: Optional[str] = Form(default=None)
effective_date: Optional[date] = Form(default=None)
kb_tier: Optional[str] = Form(default=None)
department_id: Optional[str] = Form(default=None)
```

校验逻辑从 `backend/app/api/v1/kb.py:86-95` 搬过来。`create_pending_kb_document()` 调用补传 4 字段。

`frontend/src/lib/api.ts` `uploadLibraryFiles()` 类型 + payload + LibraryUploadResponse 同步加 4 字段。

**⚠️ doc_type enum 必须扩展**（rev5 新增）：

| 入口 | 当前 doc_type 默认 | 当前 doc_type 允许值 |
|---|---|---|
| `/kb/documents`（旧） | `guideline` | `guideline` / `paper` / `consensus` / `policy`（UI 见 `kb/page.tsx:98`） |
| `/library/files/upload` | （前端不强传） | **仅** `other` / `paper`（`library.py:319` 强校验） |

直接迁 KB → library 会被 library 的"只接 other/paper"校验挡 99% 流量。

**rev5 修订**：
1. `backend/app/api/v1/library.py:319` 把 enum 扩为 `{guideline, paper, consensus, policy, other}`，default 保留 `other`（library 老调用方）；kb origin 时 default 改 `guideline`
2. 加 default-guideline 上传回归测试（用 `upload_origin=kb` + 不传 doc_type 上传一份 PDF，确认 doc_type 落 `guideline`，可入 KB）
3. P2.3 KB 页面前端迁移时显式传 `doc_type=uploadDocType`（已实现，无新增）

**b. 加 upload_origin 后端分支**（应 codex C-P0-1 灾难性问题 + C5-P1-1 default 订正）

按 `upload_origin` 走不同分支（rev8 完整矩阵，应 codex C6-P1-1 + C7-P1-1/2）：

| upload_origin | source_channel | doc_type default | **skip_dedup** | **check_extension** | **required_role** | **visibility_scope** | **owner** | 对齐目标 |
|---|---|---|---|---|---|---|---|---|
| **`library`**（默认） | `library_upload` | `other` | **True** | **True** | `member`（library 现状） | 用户传值，默认 `user` | 调用者 user_id | `UploadDialog.tsx` 等现状 |
| `kb` | `kb_upload` | `guideline` | **False** | **False** | **`admin`**（强制；非 admin 403） | **`system`**（强制） | **`"system"`**（强制） | 旧 `/kb/documents:71/97-99` 行为等价 |
| `chat` | `chat_upload` | `other` | **True**（rev8 订正：rev7 写反了；`uploadChatFiles` 真实传 `skip_dedup: true`） | **True** | `member` | 用户传值，默认 `user` | 调用者 user_id | `frontend/src/lib/api.ts:2004` 现状 |
| **`case`** | `legacy` | （N/A，不建 doc） | **True** | **False** | `member` | 默认 `user` | 调用者 user_id | `/api/v1/files` 行为等价 |
| **`sandbox`** | `legacy` | （N/A） | **True** | **False** | `member` | 默认 `user` | 调用者 user_id | `/api/v1/files` |

**行为说明**：
- `library`：存 files + 建 kb_documents + 入队 ingest + 抽 inline_context
- `kb`：同 library + 显式 KB 元数据（version_label/effective_date/kb_tier/department_id）
- `chat`：同 library + `parse_strategy_override="vlm_ocr"` + inline 用 `text_layer_only`
- `case`/`sandbox`：**仅存 files，不建 kb_documents，不入队 ingest，不抽 inline_context**

**KB origin 实现要点**（rev9 增补执行顺序提示，应 codex C8-P2-1）：

⚠️ **这段必须在 scope/folder 校验和 `save_uploaded_files()` 之前执行**，否则会先按默认 user scope 走一遍权限/路径逻辑（如 `effective_scope = visibility_scope or "user"` 已落、`folder_id` 已被 user-scope 路径解析），再 override 时 file row 已写错 scope。

```python
# 在所有 scope/folder/save_uploaded_files 调用之前
if upload_origin == "kb":
    # 强制 admin 权限（与旧 /kb/documents:71 等价）
    if not is_admin:
        raise HTTPException(status_code=403, detail="ADMIN_REQUIRED_FOR_KB_UPLOAD")
    # 强制 system scope + owner（与旧 /kb/documents:97-99 等价）
    effective_scope = "system"
    effective_owner = "system"
    effective_kb_tier = kb_tier or "system"
    # folder_id 在 system scope 下的解析逻辑由 library 现有 system_kb 路径处理
```

⚠️ **library 端点本身仍是 `require_role("member")`**（line 269）—— rev8 不改这个；admin-only 的拒绝由内部 origin 分支显式抛 403，保持端点统一签名。

**⚠️ rev5 写"default=kb"是错的**：当前 `UploadDialog.tsx:145` 普通 library 上传不传 `upload_origin`，依赖后端 default。改 default='kb' 会让所有普通 library 上传变 `kb_upload` source_channel，破坏 dedup scope + 强制建 KB doc。rev6 改回 default='library'，行为完全不变；只有 KB 管理员入口（`kb/page.tsx`）显式传 `upload_origin="kb"`。

**c. 响应契约（rev5 统一口径 —— 删除 rev2~rev4 的所有过渡方案）**

⚠️ **本节是 rev5 最终方案**。之前的 rev2 "LibraryUploadResponse(documents=[])" / rev3 "wrapper 合并 files+deduped" / rev4 "保留主 schema + 特殊 schema 二选一" 全部废止 —— 那些方案要么字段不存在（`LibraryUploadResponse` 顶层无 `deduped` 数组，只有 `summary.deduped: number` 计数）、要么前后矛盾。

**统一方案：双 schema，按 origin 分发**

| upload_origin | 后端响应 schema | 前端类型 | 兼容性 |
|---|---|---|---|
| `case` / `sandbox` | `{file_ids: [string, ...]}` 平铺（与 `/api/v1/files:73` 完全一致） | `Promise<string[]>` | 100% 兼容老 `uploadFiles()` |
| `kb` / `chat` | `{summary, files, skipped, failed}`（library 当前 schema 不动） | `LibraryUploadResponse` | 100% 兼容现有 library 调用方 |

**后端实现**（rev6 订正：逐文件循环保顺序，应 codex C5-P1-2）：

⚠️ **rev5 的 `_resolve_uploaded_file_id_for_input(result, i)` 是不存在的伪函数**。`UploadBatchResult` 只有 `uploaded/deduped/skipped/failed` 列表，**无 input_index 字段**。重复文件会进 `deduped` 而非 `uploaded`，按 `range(len(files))` 拿不到原顺序。

**rev6 方案**：case/sandbox 采用**逐文件循环**，与 `/api/v1/files:57` 当前实现一致：

```python
@router.post("/library/files/upload")
def upload_library_files(..., upload_origin: str = Form(default="library"), ...):
    if upload_origin not in {"library", "kb", "chat", "case", "sandbox"}:
        raise HTTPException(422, "invalid upload_origin")

    if upload_origin in {"case", "sandbox"}:
        # 平铺 schema，与 /api/v1/files 完全等价；逐文件保顺序
        # rev7 订正（应 codex C6-P1-2）：完全复刻 /api/v1/files，不传 dedup_as_success
        # 因为 _resolve_uploaded_file_id 只看 uploaded 和 skipped[reason=skipped_duplicate]，
        # 不看 result.deduped。若传 dedup_as_success=True，重复文件进 result.deduped → helper raise 500
        file_ids: list[str] = []
        for file in files:
            try:
                result = save_uploaded_files(
                    conn, files=[file], user_id=user_id,
                    source_channel="legacy",     # 与 /api/v1/files:64 一致
                    skip_dedup=True,              # True=去重命中后进 result.skipped[reason=skipped_duplicate]
                    # 不传 dedup_as_success，与 /api/v1/files 完全一致
                )
            except ValueError as exc:
                msg = str(exc)
                if msg.startswith(("EMPTY_FILE:", "FILE_TOO_LARGE:")):
                    raise HTTPException(400, detail=msg) from exc
                raise
            file_ids.append(resolve_uploaded_file_id(result))   # rev8: 从 upload_service 导入（详见下方 helper 迁移）
        return ok({"file_ids": file_ids})

    # library/kb/chat 走完整 library 流程（建 kb_documents、入队、抽 inline；响应不变）
    ...
```

**关键决策**：
- helper 迁移（rev8 应 codex C7-P2-1）：把 `_resolve_uploaded_file_id` 从 `files.py:27` 搬到 `backend/app/services/upload_service.py` 改名为公共 `resolve_uploaded_file_id(result) -> str`；3 步：
  1. 复制函数定义到 `upload_service.py`，去掉前导下划线
  2. `library.py` 与 `files.py` 都 `from app.services.upload_service import resolve_uploaded_file_id`
  3. 删 `files.py:27` 的私有定义
  - 这样避免 router 互相 import；测试一并搬过去
- 逐文件循环 vs 批量：性能差异可忽略（save_uploaded_files 内部是流式落盘，循环 N 次 = 批量 N 次）；换取的是**确定的顺序契约**
- 异常处理与 `/api/v1/files:60-72` 完全一致，避免边界 case 行为漂移

**前端 wrapper**：

```typescript
// frontend/src/lib/api.ts
export async function uploadCaseFiles(files: File[]): Promise<string[]> {
  const formData = new FormData();
  for (const f of files) formData.append("files", f);
  formData.append("upload_origin", "case");
  const data = await requestFormData<{ file_ids: string[] }>("/library/files/upload", formData, userHeaders());
  return data.file_ids;   // 一行；与老 uploadFiles() 完全同签名
}

export async function uploadSandboxFiles(files: File[]): Promise<string[]> {
  // 同 uploadCaseFiles，upload_origin="sandbox"
}

// 老 uploadFiles() 改为内部调 uploadCaseFiles()
```

**duplicate / extension 语义**（rev5 订正 + 修测试反义）：

⚠️ **`skip_dedup` 真实语义**（来自 `backend/app/services/upload_service.py:75-78` docstring）：
- `skip_dedup=True` → 跳过 SHA256 已存在的文件，**返回 existing_file_id（即去重）**
- `skip_dedup=False`（默认）→ 总是 mint 新 file_id（不去重）

也就是 `/api/v1/files` 用 `skip_dedup=True` 是**复用旧 file_id**。

- `case`/`sandbox` 走 `skip_dedup=True`（**不传 `dedup_as_success`**，与 `/api/v1/files` 完全一致；rev7 删除 rev5 此处的 `dedup_as_success=True` —— 它会破坏 `_resolve_uploaded_file_id` helper）：**重复上传返 existing_file_id**（与 `/api/v1/files` 一致）
- `library` / `chat` 走 library 默认（hash 命中 → 重复文件进 `result.skipped[reason=skipped_duplicate]`，含 `existing_file_id`；`summary.skipped_duplicate` 计数 +1。rev9 订正：非 system_kb 路径**不**进 `result.deduped`）
- `kb` 走 `skip_dedup=False`（与旧 `/kb/documents` 一致；rev8 订正：rev7 把 kb 与 library/chat 归一为"按 hash 去重"是错的，与上方矩阵 kb=False 冲突）：重复上传**新建 file_id**（旧 KB 端点行为）
- extension check（rev9 订正与矩阵对齐，应 codex C8-P1-2）：
  - `library` / `chat` 使用当前 library 白名单（`check_extension=True`，library 现行行为）
  - `kb` / `case` / `sandbox` 为兼容旧端点暂不校验扩展名（`check_extension=False`，与旧 `/kb/documents` 和 `/api/v1/files` 行为一致）
  - 后续如要给 kb/case/sandbox 加白名单，需单独 PR 评审

**d. 单测**（rev6 增补 library 默认回归 + 顺序回归）：

每个 `upload_origin` 一组单测，验证：
- 该建/不建 `kb_documents` 行（DB 直查）
- 该入/不入队（arq queue size 对比）
- 响应 schema 字段完整：
  - `case`/`sandbox` → `{"file_ids": [...]}` 平铺
  - `library`/`kb`/`chat` → `{"summary", "files", "skipped", "failed"}`
- `source_channel` 值正确（与 rev5 订正一致）：
  | upload_origin | 实际 source_channel |
  |---|---|
  | `case`/`sandbox` | `legacy`（与 `/api/v1/files:64` 一致） |
  | `library`（默认） | `library_upload`（不变） |
  | `kb` | **`kb_upload`**（与旧 `/kb/documents:101` 一致；library 后端按 origin=kb 切换 source_channel） |
  | `chat` | `chat_upload`（library 现行值，不变） |
- **dedup 行为正确（rev5 反义订正）**：
  - `case`/`sandbox` 重复上传 → 返回 **existing_file_id**（与 `/api/v1/files` 一致）
  - **`library` / `chat` 重复上传**（rev9 订正，应 codex C8-P1-1）：因 `dedup_as_success=False`（library.py:392/421/455 跟 `is_system_kb_upload`，非 system_kb 时为 False），重复文件进 `result.skipped[reason=skipped_duplicate, existing_file_id=...]`；前端从 `skipped[0].existing_file_id` 取复用 id（如 `uploadChatFiles` api.ts:2018）。`summary.skipped_duplicate` 计数 +1
  - **`system_kb` 类路径**（仅 admin 在 library 主入口选 system_kb_category 时触发）：`dedup_as_success=True` → 重复进 `result.deduped`，对应 `summary.deduped + files[].dedup_hit=true`
  - **rev7/rev8 误写"library/chat 进 summary.deduped"已订正**：实际只有 system_kb 才走 deduped 路径
  - **`kb` 重复上传 → 新建 file_id**（与旧 `/kb/documents` 一致；不去重）
  - **chat 重复上传从 `skipped[0].existing_file_id` 复用**（rev8 加 codex C7-P1-2 回归）：上传 2 次同 SHA256 文件，第二次 `files.length==0 && skipped.length==1 && skipped[0].existing_file_id == 第一次的 file_id`（保 `uploadChatFiles` api.ts:2004 现状）
  - **kb 权限/归属回归**（rev8 加 codex C7-Miss-1）：
    - 非 admin 调 `upload_origin=kb` 应返 403 `ADMIN_REQUIRED_FOR_KB_UPLOAD`
    - admin 调成功后 DB 直查 file 行：`visibility_scope='system'` + `owner_user_id='system'`
    - 不传 `kb_tier` 时落 `kb_tier='system'`
- 前端 `uploadCaseFiles()` / `uploadSandboxFiles()` 返回类型 `Promise<string[]>` 与老 `uploadFiles()` 等价
- KB 迁移回归：用 `upload_origin=kb` + 不传 doc_type 上传一份 PDF，断言落 `doc_type=guideline`、`source_channel=kb_upload`、可入 KB
- **顺序回归（rev6 新增，应 codex C5-P1-2）**：用 `upload_origin=case` 一次传 5 个文件，其中第 2 / 4 个是已存在的（命中 dedup），断言返回 `file_ids` 长度 == 5 且顺序对齐：`[new_id_1, existing_id_2, new_id_3, existing_id_4, new_id_5]`
- **library 普通上传回归（rev6 新增，应 codex C5-Miss-1）**：用 `UploadDialog.tsx` 现有 payload（不传 `upload_origin`）上传 → 后端应按 default `library` 处理，行为与改造前 100% 等价：
  - 建 kb_documents 行
  - 入 ingest 队列
  - `source_channel = library_upload`
  - `doc_type` 取前端传值（不强制 default）
  - 抽 inline_context
  - DB 抽样对比改造前后 ≥10 行，字段完全一致

#### P2.1 标记老端点 deprecated（不删）

- `POST /api/v1/files` / `POST /api/v1/kb/documents` 保留行为不变
- 响应加 `Deprecation: true` + `Sunset: 2026-Q4` header
- 加 deprecation log 记录调用主体便于追溯
- 1 个 minor version 周期后才删

#### P2.2 `upload_origin` 字段语义文档化

写入 OpenAPI spec + `00_READ_FIRST_FOR_CODER_CLAUDE.md`：

| upload_origin | 用途 | 是否入 KB | inline_context |
|---|---|---|---|
| **`library`**（默认 —— rev7 补充） | Library 主页常规文件上传 | ✅ 是 | legacy 模式 |
| `kb` | KB 管理员上传参考资料 | ✅ 是 | legacy 模式 |
| `chat` | Chat 会话附件 | ✅ 是（异步 selective OCR） | text_layer_only |
| `case` | review 病历输入 | ❌ 否（transient case input） | 不抽 |
| `sandbox` | skill 沙箱测试输入 | ❌ 否 | 不抽 |

#### P2.3 前端组件改动清单（rev6 改 grep 驱动清单，应 codex C5-P1-3）

⚠️ **rev3/rev4 手写 4 项表漏入口**。grep 命令：

```bash
rg "uploadFiles\(|uploadKbDocuments\(" frontend/src --type tsx --type ts
```

**截至 rev6 的完整调用点清单**（每个都要逐个标 origin 改造）：

| 文件 + 行号 | 当前调用 | rev6 目标 origin | 改造 |
|---|---|---|---|
| `frontend/src/app/(admin)/kb/page.tsx:199` | `uploadKbDocuments()` | `kb` | → `uploadKbLibraryDocuments({...})`（rev7：用 wrapper 保持 `{doc_ids, failed, skipped, partial_success}` 形状） |
| `frontend/src/app/(admin)/skills/nl-author/components/SourceBinder.tsx:144` | `uploadKbDocuments()` | `kb` | 同上 |
| `frontend/src/app/(admin)/sandbox/page.tsx:98` | `uploadFiles()` | `sandbox` | → `uploadSandboxFiles()` |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:835` | `uploadFiles()` | `case` | → `uploadCaseFiles()` |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:884` | `uploadFiles()` | `case` | → `uploadCaseFiles()` |
| `frontend/src/components/skill-editor/SandboxGatePanel.tsx:80` | `uploadFiles()` | `sandbox` | → `uploadSandboxFiles()` |
| `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx:211` | `uploadFiles()` | `sandbox`（chart studio 测试上传） | → `uploadSandboxFiles()` |
| `frontend/src/components/library/UploadDialog.tsx:145` | `uploadLibraryFiles()`（不传 origin） | `library`（default） | **不改**，保持现状 |
| `frontend/src/app/chat/...` (chat 上传) | `uploadLibraryFiles({upload_origin:"chat"})` | `chat` | 已正确，无改动 |

**KB wrapper 实现**（rev7 新增，应 codex C6-P1-3）：

旧 `uploadKbDocuments()` 返 `{doc_ids: string[]}` + 可选 `partial_success/failed`，调用方依赖这些字段。新 `LibraryUploadResponse` 的 doc_id 在 `files[].doc_id`，schema 完全不同。直接换调用会让前端 `result.doc_ids.length` 等代码全炸。

解决：加一个**窄 wrapper**，内部调 library 但返回老形状：

```typescript
// frontend/src/lib/api.ts (rev7 新增)
export async function uploadKbLibraryDocuments(payload: {
  files: File[];
  doc_type: string;
  version_label?: string;
  effective_date?: string;
  kb_tier?: string;
  department_id?: string;
}): Promise<{ doc_ids: string[]; failed: any[]; skipped: any[]; partial_success: boolean }> {
  const resp = await uploadLibraryFiles({
    files: payload.files,
    upload_origin: "kb",
    doc_type: payload.doc_type,
    // KB metadata 4 字段（P2.0 a 加完后透传）
    ...(payload.version_label && { version_label: payload.version_label }),
    ...(payload.effective_date && { effective_date: payload.effective_date }),
    ...(payload.kb_tier && { kb_tier: payload.kb_tier }),
    ...(payload.department_id && { department_id: payload.department_id }),
  });

  // 从 files[].doc_id 组装旧形状
  const doc_ids = resp.files
    .map(f => f.doc_id)
    .filter((id): id is string => !!id);

  return {
    doc_ids,
    failed: resp.failed,
    skipped: resp.skipped,
    partial_success: resp.failed.length > 0 && doc_ids.length > 0,
  };
}
```

调用方零改动：`kb/page.tsx:199` 和 `SourceBinder.tsx:144` 只把 import 从 `uploadKbDocuments` 改成 `uploadKbLibraryDocuments`，其他代码完全不动。这是迁移期最稳的方式。

**验收**：
- [ ] 改完后 `rg "uploadFiles\(" frontend/src` 仅命中 `lib/api.ts` 本体定义 + 内部调 uploadCaseFiles 的兼容代码
- [ ] `rg "uploadKbDocuments\(" frontend/src` 仅命中 `lib/api.ts` 本体定义
- [ ] `uploadKbLibraryDocuments()` 返回的 `{doc_ids, failed, skipped, partial_success}` 与旧 `uploadKbDocuments()` 字段集合完全一致（前端调用方测试不需要改）

**验收**：
- P2.0 后端 contract 单测：5 个 upload_origin 各自的行为符合表中规范
- P2.0 后 5 个场景（library/kb/chat/case/sandbox）行为基线对比（rev9 措辞订正，应 codex C8-P2-2）：
  - **library** 与**当前 `/library/files/upload` 行为基线**对比（无真正老端点；改造前 vs 改造后字段差异为 0）
  - **chat** 与**当前 `uploadChatFiles` 行为基线**对比（同上）
  - **kb** 与**老 `/kb/documents`** 对比（含 kb_documents 表行数 / 入队消息数差异 0）
  - **case** / **sandbox** 与**老 `/api/v1/files`** 对比
- KB 元数据 4 字段在迁移前后都能正确持久化（DB 抽样 ≥10 行对比）
- chart_qc / review case 上传后 **数据库直查**：`kb_documents` 表无新增行
- P2.3 前端迁移后老端点 QPS 应归零（监控 1 周确认）

**风险**：高（rev1 误估为中）。case/sandbox 误入 KB 是不可恢复污染。

**回滚**：
- P2.0 后端契约可独立 revert
- P2.3 前端按组件 revert
- 若 P2.0 上线后发现 case 误入 KB：立即关 `upload_origin=case` 分支返回 410，前端 fallback 到老 `/api/v1/files`

---

### Phase P3 · OCR Adapter Service MVP（核心，5~7 天）

**依赖**（rev4 订正，应 codex C3-P1-1）：P0 完成 + **P1.3/P1.7 完成**（合并 adaptive 路径到 vlm_ocr_parser）。

**为什么不能不依赖 P1**：当前 `backend/app/parsing/adaptive_parser.py:89` 和 `backend/app/services/ingest_service.py:149` 都用 `s.vlm_ocr_enabled and s.vlm_ocr_api_key` 做 OCR 前置判断。P3.5 要把业务侧 key 改名为 `VLM_OCR_INTERNAL_TOKEN`，**如果 adaptive_parser/_extract_pdf_adaptive 还在**，这两处 guard 读不到新 key 名 → OCR 被静默跳过 → review 看似成功实则文本为空。

**逃生方案**：若必须 P3 先于 P1 并行，则 P3.5 必须同步把这两处 guard 的 `s.vlm_ocr_api_key` 替换为 `s.vlm_ocr_internal_token`（或更稳的"enabled + endpoint reachable"检查），并加单测覆盖。

**目的**：在业务进程与 OCR 后端之间插入适配层。v1 仅实现"透传云"后端 —— 业务行为完全等价于现状，但拓扑变了。

#### P3.1 新建子项目

**关于 adapter 本身的资源要求**：adapter 是无状态 HTTP 转发层，**CPU only，无任何 GPU/ML 依赖**。Docker image 体积应 < 200MB（python:3.11-slim + fastapi + httpx + pymupdf）。

```
ocr-adapter/
├── pyproject.toml
├── Dockerfile
├── README.md
├── app/
│   ├── main.py              # FastAPI app + /api/paas/v4/layout_parsing
│   ├── config.py            # OCR_BACKEND + 各后端 URL
│   ├── backends/
│   │   ├── __init__.py
│   │   ├── base.py          # Backend 抽象基类
│   │   ├── zhipu_cloud.py   # 透传云（v1 唯一实现）
│   │   ├── glmocr_sdk.py    # placeholder，历史备选；当前不实现
│   │   └── vllm.py          # placeholder，历史备选；当前不实现
│   └── models/
│       └── schemas.py       # Pydantic：LayoutParsingRequest / LayoutParsingResponse
└── tests/
    ├── test_zhipu_cloud_passthrough.py
    └── fixtures/sample.pdf
```

#### P3.2 对外契约（业务 ↔ adapter，schema 与智谱云一致）

```http
POST /api/paas/v4/layout_parsing HTTP/1.1
Content-Type: application/json
Authorization: Bearer <ADAPTER_INTERNAL_TOKEN>     # ← rev2: 内部 token，不是 vendor key

{
  "model": "glm-ocr",
  "file": "data:application/pdf;base64,..."
}
```

```json
// 响应
{
  "md_results": "...",
  "layout_details": [[{"index":0,"content":"..."}]],
  "data_info": {"num_pages": 12},
  "usage": {"total_tokens": 12345},
  "request_id": "..."
}
```

#### P3.2.1 认证模型（rev2 新增，应 codex C-P0-3）

**当前业务代码的认证设计是错的，必须在 P3 期间一并修**：

| 现状 | 问题 |
|---|---|
| `backend/app/parsing/vlm_ocr.py:104` 把 `s.vlm_ocr_api_key` 直接 Bearer 到请求 | 业务代码持有 vendor key（智谱 API key），切换后端需要业务知道用哪家的 key |
| `backend/app/core/config.py:603` 隐式 fallback `vlm_ocr_api_key or llm_api_key` | 一旦 VLM_OCR_API_KEY 漏配，会拿主 LLM key 调 OCR，几乎必然 401 但日志难定位；安全/审计混淆 |

**目标态**（adapter 上线后）：

```
[业务进程]                       [Adapter]                           [OCR 后端]
持有 ADAPTER_INTERNAL_TOKEN  →  验证 token →  签发 vendor key  →   持有 ZHIPU_API_KEY
   ↑
   不持任何 vendor key
```

**契约**：

1. **业务 → adapter 的 Authorization 是 `Bearer $ADAPTER_INTERNAL_TOKEN`**。该 token 是 adapter 与业务共享的"内网通行证"，与 vendor 无关
2. **adapter 不透传 Authorization 给后端**。无论上游带的是什么，adapter 调后端时用自己 env 里的 vendor key 重新签发
3. **业务侧改动**（P3 必做，与 P3.5 的 docker-compose env 改动同步）：
   - `backend/app/core/config.py:603` 删除 `or llm_api_key` 隐式 fallback；改成显式必填或抛配置错误
   - 新增配置 `VLM_OCR_INTERNAL_TOKEN`，业务 vlm_ocr.py 用这个 token 而非 `vlm_ocr_api_key` 调 adapter
   - 现有 `VLM_OCR_API_KEY` env 在迁移期保留作 zhipu vendor key 名，重命名为 `ZHIPU_API_KEY` 并仅注入到 adapter 服务；业务进程不再读

4. **代码量**：业务侧 `vlm_ocr.py:103-105` 改 ~3 行（token 名变量名）+ 加 `trace_context` 参数透传 ~5 行（业务侧序列化 dict 为 `X-Trace-Context: <json>` 单个 header；adapter 解析后映射到内部 X-Request-Id 等给后端 —— 详见 §3.3.2.2）；config.py 改 5 行（删 fallback、新增 token 字段）

> 这破了 rev1 "业务侧零侵入" 的承诺。**rev2 已在文头明确改为"vlm_ocr_parser.py 内部逻辑零侵入"**，认证调用点改动是必要代价。

#### P3.2.2 trace_context 窄契约（rev4 新增，应 codex C3-P1-3）

⚠️ **rev2/rev3 写"加 5 行 header"实操拿不到 run_id/user_id 等值** —— 当前 parser 入口 `parse_pdf_with_vlm(path, on_page_limit)` 没有上下文参数。

**rev4 新增窄契约**（不引入 tracing 平台，只补一个可选参数）：

```python
# backend/app/parsing/vlm_ocr_parser.py
def parse_pdf_with_vlm(
    path: Path,
    *,
    on_page_limit: str = "fail",
    trace_context: dict | None = None,   # ← 新增
) -> ParseResult:
    """...
    trace_context: 可选 dict，键值会被转为 X-* header 发给 adapter。
        review 场景传 {"run_id": ..., "user_id": ..., "selected_skill_ids": [...]}
        KB 场景传 {"doc_id": ..., "owner_user_id": ...}
        若为 None，adapter 自己生成 adapter-<uuid> 兜底。
    """
```

调用点改造（rev4 加到业务侧改动清单）：

| 调用点 | 改造 |
|---|---|
| `backend/app/graph/nodes/parse_pdf.py` | `parse_pdf_routed()` 接 `trace_context={"run_id": state.get("run_id"), "user_id": state.get("user_id"), "selected_skill_ids": state.get("runtime_options",{}).get("selected_skill_ids")}` 透传到 vlm_ocr_parser |
| `backend/app/kb_worker.py` `parse_kb_document` 调用 | `trace_context={"doc_id": row["doc_id"], "owner_user_id": row["owner_user_id"]}` |
| `backend/app/services/ingest_service.py` `extract_inline_context()` 调用 | `trace_context={"file_id": file_id, "user_id": user_id}`（rev6 订正：rev4 写的 `_extract_pdf_adaptive` 已在 P1.7 删，inline_context 走 selective OCR 时也带 trace） |

**字段命名约定**（业务侧发 `X-Trace-Context: <json>` 单 header；adapter 解析 JSON 后映射为内部 X-* header 发给后端 —— rev7 统一口径）：
- key 用 snake_case
- adapter 转 `X-<KebabCase>` header（如 `run_id` → `X-Run-Id`）
- 值过滤：仅接受 str/int/list，list 用逗号分隔；过长截断到 256 字符
- 黑名单：含 `token`/`key`/`password`/`secret` 等敏感字面量的键拒绝

#### P3.3 配置（环境变量）

**Adapter 配置**：
```
OCR_BACKEND=zhipu_cloud           # rev10 当前唯一支持值；glmocr_sdk/vllm 已移出当前路线
ADAPTER_INTERNAL_TOKEN=<random>   # 与业务侧 VLM_OCR_INTERNAL_TOKEN 一致；docker-compose 用同一个 .env 变量注入两边
ZHIPU_API_BASE=https://open.bigmodel.cn/api/paas/v4
ZHIPU_API_KEY=<vendor key>        # adapter 私有；业务进程不持有
# 以下仅作为未来自部署 OCR 方案重启时的历史占位；当前 deploy/healthcheck 会拒绝启用
# GLMOCR_SDK_URL=
# GLMOCR_SDK_KEY=
# VLLM_URL=
# VLLM_KEY=
ADAPTER_BACKEND_TIMEOUT=160       # adapter → 后端 timeout
ADAPTER_LOG_LEVEL=INFO
```

**业务侧配置**（rev2 与 rev1 不同）：
```
VLM_OCR_API_BASE=http://ocr-adapter:8090/api/paas/v4
VLM_OCR_INTERNAL_TOKEN=<random>   # 与 ADAPTER_INTERNAL_TOKEN 一致
# VLM_OCR_API_KEY: 旧名，rev2 起业务进程不再读；仅 adapter 服务作为 ZHIPU_API_KEY 别名读
```

#### P3.4 docker-compose 集成（rev2：不发布宿主端口）

**⚠️ rev1 错了**（应 codex C-P0-2）：rev1 用 `ports: "8090:8090"` 把 adapter 暴露到宿主，但同时声明"v1 不实现鉴权"。等于把无鉴权的病历 OCR 入口挂到宿主网络，PHI 风险高。

**rev2 修正**：adapter **不**发布宿主端口，仅在 docker network 内可达。

```yaml
# docker-compose.yml 加一段
ocr-adapter:
  build: ./ocr-adapter
  environment:
    OCR_BACKEND: ${OCR_BACKEND:-zhipu_cloud}
    ADAPTER_INTERNAL_TOKEN: ${ADAPTER_INTERNAL_TOKEN:?ADAPTER_INTERNAL_TOKEN required}
    ZHIPU_API_BASE: ${ZHIPU_API_BASE:-https://open.bigmodel.cn/api/paas/v4}
    ZHIPU_API_KEY: ${ZHIPU_API_KEY:-}   # rev4: 不在 compose 插值阶段强制；adapter 启动时按 OCR_BACKEND 条件校验（见 P3.5.1 readiness check）
    ADAPTER_BACKEND_TIMEOUT: ${ADAPTER_BACKEND_TIMEOUT:-160}
  command: uvicorn app.main:app --host 0.0.0.0 --port 8090 --workers 4
  expose:                                # ← rev2: expose 不发布到宿主
    - "8090"
  # ports: ["8090:8090"]                 # ← rev2: 删掉宿主端口映射
  restart: unless-stopped
  healthcheck:
    test: ["CMD", "curl", "-f", "http://localhost:8090/ready"]
    interval: 30s
    timeout: 5s
    retries: 3

# 业务侧（backend / worker / kb-worker）改：
backend:
  environment:
    VLM_OCR_API_BASE: http://ocr-adapter:8090/api/paas/v4
    VLM_OCR_INTERNAL_TOKEN: ${ADAPTER_INTERNAL_TOKEN}   # 同源
# worker / kb-worker 同样设置（见 P3.5）
```

**调试期临时暴露**：开发者本地调试 adapter 时，**单独**起一个 dev override compose 文件加 ports；不要污染主 compose。

**生产环境**（与 prod compose 同步修订）：
- 若用 nginx 反代 adapter（如未来给 BI/排查脚本提供只读访问），nginx 必须监听 `127.0.0.1`，不监听 `0.0.0.0`
- nginx 配置需带 basic auth 或 IP 白名单

**Uvicorn worker 数说明**：默认 4。业务并发 = backend FastAPI workers + arq worker + arq kb_worker 数；OCR 是 IO-bound，4 个 uvicorn worker 足够吃住业务侧 ~10 个并发调用方。生产期 QPS 高时再扩。

**HA 说明（重要）**：v1 单副本可接受（业务故障域已被 escape hatch `VLM_OCR_ENABLED=false` 兜住）。如果未来重新启用自部署 OCR 后端或线上 OCR QPS 明显升高，再把 adapter 扩到 2 副本 + nginx upstream；当前 zhipu_cloud adapter 路线不把 HA 扩容作为 P3 后的硬门槛。

#### P3.5 业务侧改动

**3 处 docker-compose env 同步改动**（验证过：`grep -rn 'VLM_OCR_API_BASE' docker-compose*.yml` 命中三个位置）：

| 文件 | 位置 | 改动 |
|---|---|---|
| `docker-compose.yml` | `backend` 服务（line ~87） | `VLM_OCR_API_BASE: http://ocr-adapter:8090/api/paas/v4` |
| `docker-compose.yml` | `worker` / `kb-worker` 服务（line ~352） | 同上 |
| `docker-compose.prod.yml` | global anchor（line ~111） | 同上 |

**`backend/app/parsing/vlm_ocr_parser.py` 改动量**（rev3 更正）：
- **内部解析逻辑 0 行改动**（pymupdf selective + VLM 合并逻辑保留）
- **调用 adapter 的 HTTP client 代码改 ~8 行**：
  - 把 `Authorization: Bearer {vlm_ocr_api_key}` 改成 `Authorization: Bearer {vlm_ocr_internal_token}`
  - 接受 `trace_context: dict | None` 参数；构造 HTTP 请求时序列化为单个 `X-Trace-Context` JSON header 发给 adapter（**业务侧不直接拼 X-Request-Id / X-Skill-Id / X-User-Id** —— 这些是 adapter 内部从 trace_context dict 映射出的实现细节，详见 §3.3.2.2）
  - 删除 `vlm_ocr_api_key or llm_api_key` 隐式 fallback
- **执行落点**：P3 依赖 P1.3 完成（见本节顶 §3.3 依赖段），上述改动直接落在合并后的 `vlm_ocr_parser.py`；若执行期出现并行需求（必须先 P3），则改动在当前 `vlm_ocr.py:103-105` —— 这是 §3.3 给出的 escape path，**不是默认时间表**

**保留 escape hatch**（rev3 修正 escape hatch 真实行为）：
- 业务侧 `VLM_OCR_ENABLED=false` 后 adapter 不被调用；router 当前会降级到 `parse_document()` 即 legacy 链（含 pymupdf + ocrmypdf + paddle fallback）
- **rev1/rev2 文档误写"降级到 pymupdf only"已订正**；详见 §3.1.4 router 状态矩阵
- P1 阶段 B 删除 legacy/ocrmypdf/paddle 之后，escape hatch 行为变为"`fast` 兜底（pymupdf only）"；切换时机需在 §3.1.4 矩阵明示

#### P3.5.1 健康检查端点

adapter 暴露两个端点：

| 端点 | 用途 | 检查内容 |
|---|---|---|
| `GET /health` | liveness | 进程存活 200 OK |
| `GET /ready` | readiness | 进程存活 + 当前 `OCR_BACKEND` 配置完整 + 后端连通（如 `zhipu_cloud` 后端：检查 `ZHIPU_API_KEY` 非空；可选 ping） |

启动 readiness check：若 `OCR_BACKEND=zhipu_cloud` 但 `ZHIPU_API_KEY` 为空，**adapter 立即 exit(1)**，不要等到运行时 401。

#### P3.6 灰度与回滚策略（rev10：当前仅 zhipu_cloud adapter 路线）

应 codex C-P1-5 review，统一表述：

**v1 当前只有一种线上切换方式**，**不**做 in-flight 双发：

**方式 a · 全量切换**：
1. adapter 上线后初始 `OCR_BACKEND=zhipu_cloud`
2. 业务侧 `VLM_OCR_API_BASE` 切到 adapter（**一次切到底**，不双发）
3. 监控 adapter 错误率 / 延迟 / 响应 schema 差异 1 周
4. 异常立即用 `VLM_OCR_ENABLED=false` 全局降级或回滚 env

**方式 b · Shadow replay（历史备选，不纳入当前主线）**：
- 仅当未来重新评估自部署 OCR 后端时再启用。
- 当前不开发 `scripts/ocr_shadow_replay.py`，也不准备 `glmocr_sdk` / `vllm` 双后端对比。
- 若以后重启该方向，必须先重新立项、冻结测试数据与合规边界，再恢复对应 probe / replay 工作。

**§4.3 灰度切换控制点表中"单文档 A/B"行**：v1 不实现，v2 视需要再加。统一表述：rev2 删除"按 case_id hash 分流"等任何"adapter 内 in-flight 分流"承诺。

#### P3.7 单测覆盖

- 后端透传：mock 智谱响应，验证 adapter 原样返回
- 错误处理：4xx/5xx/timeout/无 key 各场景
- Schema 校验：请求字段缺失 / 类型错误时拒绝
- 大文件：50MB 边界
- 多页：100 页边界

**验收**：
- adapter 单测关键路径覆盖 ≥ 95%（rev2：删去"100% 行覆盖"虚承诺）
- 业务全链路跑通（4 个场景）
- 延迟相比直连智谱增加 < 20ms（p95）
- adapter 错误率 < 0.1%（透传场景下应近 0）

**风险**：中。新增一个服务即新增一个故障域；但 v1 透传逻辑极简。

**回滚**：业务侧 `VLM_OCR_API_BASE` 改回智谱直连地址 + `VLM_OCR_INTERNAL_TOKEN` 改回 `VLM_OCR_API_KEY` 体系；adapter 服务保留待修。

#### P3.8 生产构建/部署脚本改造（rev2 新增，应 codex C-P1-4）

应 codex review：rev1 完全漏了生产部署链。已验证：

| 脚本 | 当前状态 | rev2 必改 |
|---|---|---|
| `scripts/build.sh` | line 148-154 硬编码 medai-backend / medai-worker / medai-frontend 三个镜像 | 加 `medai-ocr-adapter:$tag` 构建步骤 |
| `scripts/deploy.sh` | 加载 RELEASE.json + images.tar | 检查 images.tar 含 ocr-adapter 镜像；按 `OCR_BACKEND` 值做 backend-specific env 校验（见下方 RELEASE.json 字段） |
| `scripts/post-deploy-check.sh` | line 64 `expected_services` 硬编码服务列表（postgres redis qdrant backend frontend worker kb-worker external-worker nginx） | 加 `ocr-adapter`；并加 adapter `/ready` 探测 |
| `scripts/healthcheck.sh` | 检查业务关键端点 | 加 adapter `/ready` 检查（内网） |
| `scripts/backup.sh` / `scripts/restore.sh` | 不涉及 adapter（无状态） | 无改动；但 README 写明 adapter 无状态、不需要备份 |

**RELEASE.json 字段**（rev5 改 backend-specific，应 codex C4-P2-3）：

- `images` 列表加 `medai-ocr-adapter`
- `services` 列表加 `ocr-adapter`
- `required_env`（无条件必填）加 `ADAPTER_INTERNAL_TOKEN`
- **`conditional_required_env`** 当前只保留 `zhipu_cloud`：

```json
{
  "conditional_required_env": {
    "OCR_BACKEND": {
      "zhipu_cloud": ["ZHIPU_API_KEY"]
    }
  }
}
```

`deploy.sh` / `healthcheck.sh` 在 rev10 当前路线中显式拒绝 `OCR_BACKEND=glmocr_sdk|vllm`。若未来重启自部署 OCR 方向，再在新方案中恢复对应条件 env，而不是把旧字段当成当前待办。

**验收**：
- [ ] `scripts/build.sh` 跑完后 `docker images | grep medai-ocr-adapter` 有结果
- [ ] `scripts/deploy.sh` 在 ADAPTER_INTERNAL_TOKEN 缺失时退出码 ≠ 0
- [ ] `scripts/post-deploy-check.sh` 跑完后报告 ocr-adapter 服务 healthy
- [ ] 离线机部署（无外网）能通过 RELEASE.json + images.tar 正常起 adapter

---

### Phase P4 / P5 · 自部署 OCR 后端（已移出当前路线）

rev9 中 P4/P5 分别代表两条自部署 OCR 备选路线：

- **P4：官方 GLM-OCR SDK Server**：新增 GPU 服务，adapter 内实现 `glmocr_sdk` backend，并通过 contract probe / shadow replay / 临床打分后切流。
- **P5：vLLM/SGLang 后端**：adapter 内自行做 PDF 拆页渲染，逐页调用 `/v1/chat/completions`，再拼回 `md_results` / `layout_details`。

rev10 决策：**这两条路线不再纳入当前开发计划**。本次改造选择的是中间方案：业务侧统一接入 `ocr-adapter`，adapter 当前只启用 `zhipu_cloud` 后端，解决业务解耦、vendor key 隔离、生产部署与后续替换边界问题。只要云 OCR 可接受，能力闭环不依赖 P4/P5。

当前代码约束与该决策一致：

- `ocr-adapter/app/backends/glmocr_sdk.py` 与 `vllm.py` 仅保留 placeholder，返回 `backend_not_implemented`。
- `scripts/deploy.sh` / `scripts/healthcheck.sh` 显式拒绝 `OCR_BACKEND=glmocr_sdk|vllm`。
- 业务侧 `VLM_OCR_API_BASE` 固定指向 adapter，业务进程不直接接 SDK Server / vLLM。

若未来重新启动自部署 OCR 方向，必须另起新方案并重新评审以下硬前置条件：

- GPU 资源与部署拓扑。
- 测试数据与 PHI 合规边界。
- 官方 SDK Server 或 vLLM 的真实 request/response/error contract。
- 与当前 `zhipu_cloud` 输出质量的 shadow replay 对比。

在该新方案批准前，不开发 `probe_glmocr_sdk.py`、`scripts/ocr_shadow_replay.py`、`GlmocrSdkBackend` 或 `VllmBackend`。

---

## 4. 跨阶段事项

### 4.1 测试策略（rev2：现实的覆盖率目标）

| 层级 | 工具 | 覆盖 |
|---|---|---|
| 单元测试 | unittest + pytest | parser / adapter / backend 关键契约和失败路径覆盖率 ≥ 95%（应 codex C-P2-3，不再写"100% 行覆盖"） |
| 契约测试 | adapter 单独跑，假数据 | 当前只锁 `zhipu_cloud` passthrough：认证、schema normalize、错误码、timeout、trace_context；不跑 SDK Server probe |
| 集成测试 | docker-compose + 真实 PDF | 4 场景 × 3 文档类型 = 12 个 case |
| Shadow replay | adapter 旁路 + diff 脚本 | 不在当前路线；仅未来重启自部署 OCR 后端时另起方案 |
| 临床打分 | 人工 | 不在当前路线；若未来比较自部署 OCR 质量，再单独设计样本与流程 |

**CI 拓扑**（GitHub Actions）：

| 触发 | 执行 |
|---|---|
| PR push | backend 单测 + adapter 单测（两个独立 venv） |
| PR push | 起最小 docker-compose（adapter + 1 个 mock zhipu server）跑 4 场景 smoke test |
| 手动触发 | 全 docker-compose 端到端（含真实智谱云调用，需 secret） |
| nightly | 当前不要求 OCR 后端对比；如未来重启 SDK/vLLM 方案再新增 |

### 4.2 监控与可观测性

新增指标（Prometheus / 日志）：

- `ocr_adapter_request_total{backend, status}` —— 请求量
- `ocr_adapter_latency_seconds{backend}` —— p50/p95/p99
- `ocr_adapter_error_total{backend, error_type}` —— 错误分布
- `ocr_adapter_pdf_pages_total{backend}` —— 累积处理页数
- `ocr_adapter_response_text_length` —— 输出文本量分布（用于检测后端切换后的输出退化）

**Trace 透传**（rev5 统一口径 —— **业务侧契约是 `trace_context` dict**，X-* header 是 adapter 内部实现细节）：

业务侧契约：`parse_pdf_with_vlm(path, ..., trace_context: dict | None = None)`（详见 §3.3.2.2）。业务侧**不直接拼任何 X-* header**。

adapter 内部把 `trace_context` dict 映射为 HTTP header 后转发：

| trace_context dict key（业务侧契约） | adapter 转出的 HTTP header | 写日志 | 透传给后端 |
|---|---|---|---|
| `run_id` / `doc_id` / `file_id`（请求关联 id 任选其一） | `X-Request-Id` | ✅ | ✅ |
| `user_id` / `owner_user_id` | `X-User-Id` | ✅ | ❌ |
| `skill_id` / `selected_skill_ids` | `X-Skill-Id` | ✅ | ❌ |
| 其他字段 | `X-<KebabCase>` | ✅ | ❌（仅审计/分析） |

**adapter 自生成兜底**：若 `trace_context=None` 或不含任何关联 id，adapter 生成 `adapter-<uuid>` 写日志 + 作 `X-Request-Id` 发给后端（保证后端日志可关联到 adapter 请求）。

**业务侧改动量**：~5 行 = 接收 `trace_context` 参数 + 序列化为 `X-Trace-Context: <json>` 发给 adapter；adapter 解析 JSON 后做 dict→header 映射。这是 rev5 唯一业务契约口径，不再有"直接发 X-Request-Id"的描述。

### 4.3 灰度切换控制点（rev2：删除 in-flight A/B）

| 控制点 | 方式 |
|---|---|
| 业务 → adapter | `VLM_OCR_API_BASE` env |
| adapter 后端选择 | `OCR_BACKEND=zhipu_cloud`（当前唯一支持值） |
| 后端对比 | 当前不做；SDK/vLLM 已移出主线 |
| 全局开关 | `VLM_OCR_ENABLED=false` → adapter 不被调用，业务直接降级跳过 OCR（保留这个 escape hatch） |

**v1 不做 in-flight A/B，也不做 shadow replay**：rev1 提到的"adapter 按 case_id hash 分流"等承诺一律删除；rev10 又进一步明确 SDK/vLLM 对比不在当前路线。

**Timeout 级联表**（避免级联超时时上游已经放弃）：

| 层级 | 配置项 | 推荐值 |
|---|---|---|
| 业务调 adapter | `VLM_OCR_TIMEOUT_SECONDS` | 180s（不变） |
| adapter 调后端 | `ADAPTER_BACKEND_TIMEOUT` | 160s |
| adapter uvicorn `--timeout-keep-alive` | — | 200s |
| nginx upstream timeout（若有反代） | — | 220s |

**原则**：内层 ≤ 外层 - 20s 余量。

### 4.4 数据兼容（rev2：legacy 不静默映射）

`kb_documents.parse_strategy` 取值与 rev11 最终状态（应 codex C-P1-1）：

| 老值 | rev1 错误方案 | rev11 最终方案 |
|---|---|---|
| `legacy` | ~~映射到 `fast`~~（**会丢 OCR 能力**） | 先按文本层 dry-run/backfill 到 `fast` 或 `vlm_ocr`；运行时拒绝 |
| `opendataloader` | 映射到 `vlm_ocr` | DB-only 归一到 `vlm_ocr`；运行时拒绝 |
| `adaptive` | 映射到 `vlm_ocr` | DB-only 归一到 `vlm_ocr`；运行时拒绝 |
| `vlm_ocr` | 不变 | 不变 |

**为什么 legacy 不能直接映射到 fast**：
- `backend/app/parsing/docling_parser.py:472` 显示 legacy 真会走 `ocrmypdf` 做 OCR
- `backend/app/core/database_pg.py:3614` 把所有存量 PDF kb_documents backfill 成 `legacy`
- 直接映射 = 所有存量扫描件失去 OCR

**Backfill 流程**（已完成）：
1. `scripts/parse_strategy_backfill.py` 用 pymupdf 扫每行 `kb_documents` 的 PDF 文件，统计文本层字符数
2. 全文本 PDF（每页字符数 ≥ 50 占比 ≥ 80%）→ 改为 `fast`
3. 含图像页 PDF → 改为 `vlm_ocr`
4. Apply 只更新 `parse_strategy`，不重解析、不入队、不改 chunks
5. Backfill 完成（DB 无 `legacy` 行）后，已删 `docling_parser.py` PDF 路径 + ocrmypdf + paddle 文件
6. rev11 进一步把 `adaptive` / `opendataloader` 历史 DB 行归一到 `vlm_ocr`，并删除运行时 alias

### 4.5 安全 / 鉴权（rev2 重写，应 codex C-P0-2 + C-P0-3）

**adapter v1 鉴权模型**：
- adapter **仅在 docker network 内可达**（compose 用 `expose` 而非 `ports`，不发布到宿主）
- 业务 ↔ adapter 间用 `ADAPTER_INTERNAL_TOKEN`（共享 secret，不与 vendor key 相关）
- adapter **不透传** 上游 Authorization 给后端；adapter 持有 vendor key 自己签发
- 详见 §3.3.2.1 认证模型

**rev1 错的地方**（已在 §3.3.4 / §3.3.2.1 修正）：
- ~~adapter 发布宿主端口 `ports: "8090:8090"`~~ → 改为 `expose: ["8090"]`
- ~~adapter 透传业务 Authorization~~ → 改为 adapter 用自己 env 里的 vendor key 重签发
- ~~业务持有 `vlm_ocr_api_key`，且配置 fallback 到 `llm_api_key`~~ → 删除 fallback；业务持有 `VLM_OCR_INTERNAL_TOKEN`，不持 vendor key

**生产期补强**（v2，不在本计划范围）：
- nginx 反代 adapter 时监听 `127.0.0.1` + basic auth + IP 白名单
- 加 mTLS（若网络不可信）

v2 视情况补 IP 白名单或 nginx basic auth。

### 4.6 文档产出

需新增/更新的文档：

| 文档 | 内容 |
|---|---|
| `ocr-adapter/README.md` | adapter 部署 + 配置 + 排查 |
| `00_READ_FIRST_FOR_CODER_CLAUDE.md` | 在 PDF 解析章节加 adapter 拓扑图 |
| `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` | 更新 PDF 解析流程图 |
| `docker-compose.yml` 注释 | 解释当前 `OCR_BACKEND=zhipu_cloud` 唯一路线与内部 token / vendor key 边界 |

---

## 5. 风险登记册

| # | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | adapter 故障导致 OCR 调用停摆 | 中 | 高 | 保留 `VLM_OCR_ENABLED=false` 快速止血开关；后续如 QPS/可用性要求提高，再评估 2 副本 + upstream |
| R2 | 未来自部署 OCR 输出质量低于云 | 中 | 高 | 已移出当前路线；若重启，另起方案做 contract probe + shadow replay + 临床抽样 |
| R3 | 未来自部署 OCR 需要 GPU 资源 | 中 | 中 | 已移出当前路线；当前 adapter + `zhipu_cloud` 不需要 GPU |
| R4 | adapter response schema 与云有细微差异 | 中 | 中 | 契约测试 normalized contract diff（剥 request_id / id / created / usage / duration 等动态字段后比对字段名+类型+数组长度）；CI 中加 schema diff |
| R5 | 上游业务代码有"假定 vlm_ocr.py 内部实现细节"的隐式依赖 | 低 | 中 | P1 灰度跑回归；检查 `import` 关系 |
| R6 | kb_documents 老 strategy 值的运行时映射有遗漏 | 低 | 低 | 上线后 1 周内监控 `parse_strategy` 维度的日志 |
| R7 | adapter 自身 timeout 配置不当导致级联超时 | 中 | 中 | 按 §4.3 timeout 级联表：业务 `VLM_OCR_TIMEOUT_SECONDS=180s` > adapter→后端 `ADAPTER_BACKEND_TIMEOUT=160s` > 内层各级 20s 余量 |
| R8 | 4 处前端组件改动遗漏一个 | 低 | 中 | P2 完成后 grep 全部 `uploadFiles` / `uploadKbDocuments` 调用确认 |
| R9 | 未来 SDK Server 服务形态/并发模型不确定 | 中 | 中 | 已移出当前路线；重启时重新评审运行方式，不沿用旧假设 |
| R10 | 现网 KB 已存量文档需要重新解析 | 低 | 低 | 不重新解析；新文档走新链路即可 |
| R11 | 部署时 .env 缺少 ZHIPU_API_KEY 导致 adapter 启动失败 | 低 | 中 | adapter readiness check：启动时若 `OCR_BACKEND=zhipu_cloud` 且 key 为空，立即 exit(1) 不进入服务态；docs 写明部署 checklist 必须项 |
| R12 | adapter 单副本崩溃 = OCR 全停 | 中 | 高 | 业务侧 `VLM_OCR_ENABLED=false` 作为快速止血开关；是否扩到 2 副本由生产 QPS/SLO 单独评估，不再绑定 P4 gate |

---

## 6. 验收 Checklist

### P0 验收
- [ ] `mineru` / `ODL_FORCE_OCR` / `ODL_OCR_LANG` 在 backend/ 和 docker-compose 中均无残留
- [ ] **全仓 grep** `scripts/` / `.github/` / `docs/` / `*.example` 中也无残留（rev2 新增）
- [ ] **VLM_OCR_API_KEY 真值不再出现在 git 工作区任何文件**（rev2 新增）
- [ ] 全量单测通过
- [ ] 启动不报 AttributeError

### P1 验收（rev2 增补两阶段）
**阶段 A 验收**：
- [ ] 新增 `non_pdf_parser.py` 与 `types.py`；docling_parser.py 的 docx/xlsx/csv/tsv/md/txt 处理已搬走
- [ ] `opendataloader_parser.py` / `adaptive_parser.py` 已删；docling_parser.py PDF 路径暂保留
- [ ] 全量单测通过（含合并/重写后的 vlm_ocr 单测）
- [ ] **chunker contract test**：新 parser 输出的 `ParseResult.pages` 通过 chunker 单测（≥3 页 PDF）
- [ ] 数字版/扫描件/含表格 PDF × 各 3 份回归通过；文本量差异 < 5%
- [ ] chart_qc 走 review 全链路跑通
- [ ] KB 上传 docx / xlsx / csv 各一份能正常入库
- [ ] `ingest_service._extract_pdf_adaptive` 已删；调用方改为 `parse_pdf_with_vlm(on_page_limit="truncate")`

**阶段 B 验收**（兼容期后才进行）：
- [x] `scripts/parse_strategy_backfill.py` 跑完，DB 中 `kb_documents.parse_strategy = 'legacy'` 行数为 0
- [x] 删 `docling_parser.py` / `ocrmypdf_runner.py` / `paddle_ocr.py`
- [x] `backend/app/parsing/` 文件清单：types.py / pdf_router.py / fast_parser.py / vlm_ocr_parser.py / non_pdf_parser.py / kb_pdf_parser.py / chunker.py 共 7 个
- [x] `adaptive` / `opendataloader` 历史 DB 行归一到 `vlm_ocr`；运行时旧值 fail-closed

### P2 验收（rev2 强化）
**P2.0 后端契约验收**：
- [ ] library upload 4 个 Form 字段（version_label / effective_date / kb_tier / department_id）实装；前端类型同步
- [ ] 5 个 upload_origin 各自的单测覆盖完整：建/不建 doc、入/不入队、返回 schema
- [ ] case/sandbox 上传后**数据库直查 `kb_documents` 表无新增行**（关键 PHI 边界）
- [ ] KB metadata 4 字段抽样 ≥10 行对比，迁移前后值一致

**P2.3 前端验收**：
- [ ] 5 个上传场景（library/kb/chat/case/sandbox）手测通过
- [ ] 老端点 `Deprecation` / `Sunset` header 已加
- [ ] 前端 `uploadFiles` / `uploadKbDocuments` 调用 grep 已全部改造
- [ ] 前端切换 1 周后老端点 QPS 归零

### P3 验收（rev2 增补认证 + 安全 + 生产脚本）
**P3.1~P3.7 adapter 上线验收**：
- [ ] adapter docker-compose 服务起来
- [ ] adapter 单测关键路径覆盖率 ≥ 95%
- [ ] 业务侧 `VLM_OCR_API_BASE` + `VLM_OCR_INTERNAL_TOKEN` 切到 adapter 后 4 场景跑通
- [ ] `grep -rn 'VLM_OCR_API_BASE' docker-compose*.yml` 命中的所有位置（≥3 处）均已切换
- [ ] **adapter 仅在 docker network 内可达**：宿主 `curl http://127.0.0.1:8090/health` 应失败；容器内 `curl http://ocr-adapter:8090/health` 成功
- [ ] **认证模型验证**：缺 `ADAPTER_INTERNAL_TOKEN` 的请求被 401 拒绝；adapter 调后端时**不**透传上游 Authorization（抓包验证）
- [ ] config.py 中 `vlm_ocr_api_key or llm_api_key` 隐式 fallback 已删除
- [ ] adapter `/health` 与 `/ready` 端点工作正常；缺 vendor key 启动立即 exit(1)
- [ ] adapter p95 延迟相比直连智谱增加 < 20ms
- [ ] adapter 错误率 < 0.1%
- [ ] Prometheus 5 个指标可见
- [ ] `trace_context` 在业务-adapter-后端三段日志中可关联（业务侧传 dict，adapter 转 X-* header；无 context 时 adapter 自生成 `adapter-<uuid>`）

**P3.8 生产构建/部署脚本验收**（rev2 新增）：
- [ ] `scripts/build.sh` 构建产物含 `medai-ocr-adapter:$tag` 镜像
- [ ] `scripts/deploy.sh` 在 `ADAPTER_INTERNAL_TOKEN` 缺失时拒绝执行；且按 `OCR_BACKEND` 值查 `conditional_required_env` 检查对应 vendor key（如 `zhipu_cloud` → 必须 `ZHIPU_API_KEY`）
- [ ] `scripts/post-deploy-check.sh` 报告 ocr-adapter 服务 healthy
- [ ] `RELEASE.json` 中 `images` / `services` / `required_env` 列表已含 adapter
- [ ] 离线机部署（无外网）能通过 RELEASE.json + images.tar 正常起 adapter

### P4/P5 验收（rev10：不适用）
- [ ] **不适用**：P4 官方 SDK Server 与 P5 vLLM 已移出当前路线，不作为本计划验收项
- [ ] 若未来重启自部署 OCR 后端，必须另起方案并重新定义 contract probe / shadow replay / 临床抽样 / 部署拓扑验收

---

## 7. 时间表（rev2 调整顺序 —— 应 codex 建议先修上传语义/认证）

| 周 | 阶段 | 产出 |
|---|---|---|
| W1 | **P2.0**（上传契约+upload_origin 分支）+ P0 | 后端 contract 单测；P0 死代码删除；API key 移出默认值 |
| W2 | P1 阶段 A + P3.2.1（认证模型） | 拆 docling_parser；adaptive 合并到 vlm_ocr_parser；业务 vlm_ocr.py 改 header / token |
| W3 | P3.1~P3.7（adapter 上线） + P3.8（生产脚本） | adapter zhipu_cloud 后端；build/deploy/post-deploy-check 改造 |
| W4 | P2.1~P2.3（前端迁移） + adapter 灰度切到 zhipu 透传 | 老端点 deprecation；前端 4 个组件迁移 |
| W5 | P1 阶段 B 准备 | legacy/docling/ocrmypdf/paddle 使用审计；backfill 脚本设计；删除窗口确认 |
| W6+ | P1 阶段 B（backfill + 删 legacy 代码） | 兼容期结束后执行 |

---

## 8. 开放问题（供 codex / 临床方决策）

1. **P1-B backfill 窗口**：`legacy` 存量行什么时候扫描、什么时候允许删除 legacy fallback？
2. **P1-B reparse 策略**：含图像页 PDF 改成 `vlm_ocr` 后是否立即重解析，还是只影响后续新文档？
3. **PHI 合规审核**：当前仍走智谱云；若未来改为自部署 OCR，是否需要法务/合规重新评审？
4. **adapter 部署位置**：与 backend 同 docker network 即可，还是要独立机器？
5. **deprecation 周期**：老端点 `/api/v1/files` / `/api/v1/kb/documents` 保留多久？建议 1 个 minor version。
6. ~~chart_qc pdf_page 表清理~~ **闭合**：chart_qc 走 review 主链路，会自动经新 `vlm_ocr_parser` → adapter；`pdf_page` 表只是 chart 的解析缓存，不在本计划范围。
7. ~~P4/P5 是否继续~~ **闭合**：rev10 明确当前不做 SDK Server / vLLM；如未来需要自部署 OCR，另起方案。

---

## 9. 附录：现状代码 grep 结果备份

为便于 codex review，记录关键 grep 当前结果（执行于 2026-05-22）：

```bash
# 死代码确认
$ grep -rn 'mineru\|MINERU' backend/ --include='*.py'
# 应仅命中 parse_pdf_mineru.py + 它自己的 import

# layout_parsing 调用点
$ grep -rn 'layout_parsing' backend/ --include='*.py'
backend/app/parsing/vlm_ocr.py:102

# 上传端点
$ grep -rn '@router.post.*files\b\|@router.post.*kb/documents\|@router.post.*library/files' backend/app/api/

# parse_strategy 持久化点
$ grep -rn 'parse_strategy' backend/ --include='*.py' | grep -v test
```

---

## 10. 反思与未决项（自查）

详尽的第三人视角自查见：`pdf-ocr-pipeline-plan-self-review-2026-05-22.md`（与本计划同时提交）。

**已应用到本文档的修订**（按 Blocking → Important 顺序）：
- B1 拆 docling_parser.py（§3.1.5 已重写）
- B2 worker / kb_worker docker-compose env（§3.3.5 已写明 3 处）
- B3 API key 移出默认值（§3.0 P0 已新增子项 + §5 R11）
- B4 inline_context 不在范围（§2.2 已加排除项）
- B5 全仓 grep 检查（§3.0 P0 已加）
- I1 adapter HA 节奏（§3.3.4 已加）
- I2 uvicorn workers（§3.3.4 已加）
- I3 adapter CPU only（§3.3.1 已加）
- I4 测试数据来源（§3.4.3.1 已新增）
- I5 `/health` `/ready`（§3.3.5.1 已新增）
- I6 request_id 透传（§4.2 已加）
- I8 timeout 级联表（§4.3 已加）
- I9 chunker contract test（§3.1 验收已加）
- I10 CI 拓扑（§4.1 已加）

**未应用的修订**（待 codex review 时再议）：
- N 系列 nice-to-have（dashboard / 热更新 / Dockerfile / backfill 脚本 / 错误码表）—— 实施期补即可
- A/B 分流详细实现（v2 再做）

---

### Rev9 已应用修订（Codex 第八轮 review 的 2 P1 + 2 P2，无 P0；最终版）

- **C8-P1-1** §3.2.0 d dedup 描述修正：普通 library/chat 重复进 `summary.skipped_duplicate + skipped[].existing_file_id`；仅 system_kb 类路径走 `result.deduped`；与 upload_service.py:188-205 实际分流逻辑一致
- **C8-P1-2** §3.2.0 c extension check 描述与矩阵对齐：library/chat 走白名单；kb/case/sandbox 不校验
- **C8-P2-1** §3.2.0 b KB 实现要点加执行顺序提示："必须在 scope/folder 校验和 save_uploaded_files() 之前"
- **C8-P2-2** §3.2.0 d 验收措辞订正：library/chat 是"与当前行为基线对比"（无真正老端点）；kb/case/sandbox 才是"与老端点对比"

### Rev8 已应用修订（Codex 第七轮 review 的 3 P1 + 2 P2 + 1 缺失项，无 P0）

- **C7-P1-1** §3.2.0 b 矩阵加 3 列：`required_role` / `visibility_scope` / `owner`；kb origin 强制 admin + system scope + owner=system（与旧 `/kb/documents:71/97-99` 等价）
- **C7-P1-2** §3.2.0 b 矩阵 chat `skip_dedup` 从 False 改回 **True**（rev7 写反了；`uploadChatFiles` api.ts:2004 真实传 True）
- **C7-P1-3** §3.2.0 c/d 后文 dedup 描述与矩阵对齐：library/chat 去重；**kb 不去重**（与旧 KB 端点一致）
- **C7-P2-1** §3.2.0 c `_resolve_uploaded_file_id` 迁移到 `upload_service.py` 改名为公共 `resolve_uploaded_file_id`；3 步迁移清单
- **C7-P2-2** 文案残留 "4 个场景" → "5 个场景" + library 显式列入
- **C7-Miss-1** §3.2.0 d 加 kb 权限/归属验收：非 admin 403、admin 上传后 DB 直查 system scope/owner

### Rev7 已应用修订（Codex 第六轮 review 的 3 P1 + 4 P2，无 P0）

- **C6-P1-1** §3.2.0 b 新增 per-origin **行为矩阵**：明列每个 origin 的 `skip_dedup` / `check_extension` 值；`kb` 显式 `False/False` 与旧 `/kb/documents` 行为等价
- **C6-P1-2** §3.2.0 c **删除 `dedup_as_success=True` 暗冲突**（rev5 残留）：完全复刻 `/api/v1/files`；helper 只看 uploaded + skipped_duplicate，传 `dedup_as_success=True` 会让重复文件进 deduped → helper raise 500
- **C6-P1-3** §3.2.3 新增 `uploadKbLibraryDocuments()` wrapper：从 `files[].doc_id` 组装 `{doc_ids, failed, skipped, partial_success}` 老形状；kb/page.tsx 和 SourceBinder.tsx 调用方零改动
- **C6-P2-1** §3.2.2 文档化表加 `library` 行（5 个 origin 而非 4 个）
- **C6-P2-2** 全文 "4 个 upload_origin" → "5 个 upload_origin"
- **C6-P2-3** §3.3.5 删除 "P3 先于 P1.3 是默认时间表"残留；明示是 escape path
- **C6-P2-4** trace_context 口径统一：业务发 `X-Trace-Context: <json>` 单 header，adapter 解析后映射为内部 X-Request-Id 等给后端

### Rev6 已应用修订（Codex 第五轮 review 的 3 P1 + 3 P2 + 1 缺失项，无 P0）

- **C5-P1-1** `upload_origin` default 改 `library`（不是 kb），保护 UploadDialog.tsx 等现有调用方零回归；KB 入口显式传 `upload_origin="kb"`（§3.2.0 b 重写表）
- **C5-P1-2** case/sandbox 后端改**逐文件循环**，复用 `files.py:57` 已有的 `_resolve_uploaded_file_id` helper；rev5 编造的 `_resolve_uploaded_file_id_for_input` 已删；加 5 文件含 3 重复的顺序回归（§3.2.0 c 重写 + d 验收）
- **C5-P1-3** P2.3 改 **grep 驱动清单**：列出当前所有 `uploadFiles()` / `uploadKbDocuments()` 调用点（含 rev5 漏的 `(admin)/sandbox/page.tsx`、`ChartSkillWorkbenchV2.tsx`、`UnifiedSkillRunPage.tsx:884`）（§3.2.3 重写）
- **C5-P2-1** trace_context 调用点订正：`_extract_pdf_adaptive` 已在 P1.7 删，改成 `extract_inline_context()`（§3.3.2.2 表）
- **C5-P2-2** 标题第一行 rev4 → rev6（line 1）
- **C5-P2-3** P2.3 KB 行显式补 `doc_type=uploadDocType`（§3.2.3 表）
- **C5-Miss-1** 加"library 普通上传不被迁移破坏"回归用例（§3.2.0 d）

### Rev5 已应用修订（Codex 第四轮 review 的 2 P1 + 3 P2，无 P0）

- **C4-P1-1** library doc_type enum 扩到 `{guideline, paper, consensus, policy, other}` + KB 迁移加 default-guideline 回归测试（§3.2.0 a 新增）
- **C4-P1-2** case/sandbox 响应契约**统一口径**：删 rev2/rev3/rev4 三套过渡方案；最终方案 = case/sandbox 后端返平铺 `{file_ids: []}`、kb/chat 保留 library schema 不变；wrapper 简化为一行；测试反义订正"重复返 existing_file_id"（§3.2.0 c/d 全节重写）
- **C4-P2-1** source_channel 真实值订正：`legacy` / `kb_upload` / `chat_upload`（不是我之前写的 library/chat）；并明示迁移期 library 后端按 origin 切换 source_channel（§3.2.0 d）
- **C4-P2-2** trace header 口径统一：业务侧契约只有 `trace_context: dict`；X-* header 是 adapter 内部映射（§3.3.5 + §4.2 文案改写）
- **C4-P2-3** deploy required_env 改 backend-specific：RELEASE.json 加 `conditional_required_env` 字段（§3.3.8）

### Rev4 已应用修订（Codex 第三轮 review 的 3 P1 + 3 P2）

- **C3-P1-1** P3 加依赖 P1.3/P1.7（或 P3.5 同步改 adaptive/ingest guard）（§3.3 依赖段）
- **C3-P1-2** `skip_dedup` 语义订正：rev3 写反了，实际 `True=去重返 existing_file_id`；case/sandbox 后端改成返平铺 `{file_ids: []}` 与现有 /api/v1/files 完全等价（§3.2.0 dedup 节 + 备选方案）
- **C3-P1-3** trace_context 窄契约（§3.3.2.2 新增）：parser 入口加 `trace_context: dict | None`；review/KB/ingest 各自传 run_id/doc_id 等；adapter 把 dict 转 X-* header
- **C3-P2-1** P2.3 文案改用 wrapper 函数（§3.2.3）
- **C3-P2-2** ZHIPU_API_KEY compose 插值不再强制（§3.3.4），改由 adapter readiness check 条件校验
- **C3-P2-3** 风险登记册 R4 改 normalized diff、R7 改 ADAPTER_BACKEND_TIMEOUT（§5）

### Rev3 已应用修订（Codex 第二轮 review 的 2 P0 + 4 P1 + 3 P2）

- **C2-P0-1** 安全契约统一 + SDK Server 不发布宿主端口（§2.2 删旧文案 + §3.4.1 `expose` + 安全验收表）
- **C2-P0-2** 最终 router 状态矩阵 + escape hatch 行为（§3.1.4.2 新增）
- **C2-P1-1** settings API / UI / 类型迁移（§3.1.4.1 新增）
- **C2-P1-2** case/sandbox upload 响应契约对齐 + 前端兼容封装（§3.2.0 c/d 重写）
- **C2-P1-3** vlm_ocr.py 文案统一（清掉"0 行" / "一行不动"残留 + §3.3.5 改动量明示）
- **C2-P1-4** selective OCR 页映射测试 fixture（§3.1 验收已加）
- **C2-P2-1** P4 W5 启动前 3 项硬 gate（§3.4.3.1）
- **C2-P2-2** byte-for-byte → normalized contract diff（§4.1）
- **C2-P2-3** P1.5 目标态文件数订正（§3.1.5 + TL;DR）

### Rev2 已应用修订（Codex 第一轮 review 的 3 P0 + 5 P1 + 4 P2）

- **C-P0-1** upload_origin 后端分支区分 case/sandbox（§3.2.0 完全重写 P2）
- **C-P0-2** adapter 不发布宿主端口（§3.3.4 ports → expose）
- **C-P0-3** 认证模型彻底重设（§3.3.2.1 新增；§3.3.3 配置改造；§4.5 重写）
- **C-P1-1** legacy 不静默映射到 fast（§3.1.4 + §4.4 重写两阶段方案）
- **C-P1-2** parse_pdf_with_vlm = selective OCR（§3.1.3 明确语义）；inline 用 truncate（§3.1.7 修正）
- **C-P1-3** library upload 加 4 个 KB metadata 字段（§3.2.0）
- **C-P1-4** 生产 build/deploy/post-deploy-check 脚本改造（§3.3.8 新增）
- **C-P1-5** shadow replay only，删 in-flight A/B（§3.3.6 + §4.3）
- **C-P2-1** request_id 业务侧加 5 行（§4.2 降低承诺）
- **C-P2-2** P0 checklist scripts/.github/docs（§6 已加）
- **C-P2-3** 测试覆盖率改"关键路径 ≥ 95%"（§4.1）
- **C-P2-4** SDK Server contract probe（§3.4.0 新增）

---

## 11. 修订记录

| 版本 | 日期 | 主要变化 | 来源 |
|---|---|---|---|
| rev1 | 2026-05-22 上午 | 初稿 + Claude 自查应用（5 B + 10 I） | 自查 |
| rev2 | 2026-05-22 晚 | Codex 第一轮 review 应用（3 P0 + 5 P1 + 4 P2） | codex review |
| rev3 | 2026-05-22 深夜 | Codex 第二轮 review 应用（2 P0 + 4 P1 + 3 P2） | codex review |
| rev4 | 2026-05-22 凌晨 | Codex 第三轮 review 应用（3 P1 + 3 P2，无 P0） | codex review |
| rev5 | 2026-05-22 | Codex 第四轮 review 应用（2 P1 + 3 P2，无 P0；统一内部契约） | codex review |
| rev6 | 2026-05-22 | Codex 第五轮 review 应用（3 P1 + 3 P2 + 1 缺失项，无 P0；上传契约可实现化） | codex review |
| rev7 | 2026-05-22 | Codex 第六轮 review 应用（3 P1 + 4 P2，无 P0；per-origin 行为矩阵 + 删除 dedup 暗冲突 + KB wrapper） | codex review |
| rev8 | 2026-05-22 | Codex 第七轮 review 应用（3 P1 + 2 P2 + 1 缺失项，无 P0；KB admin/system 强制 + chat dedup 订正 + helper 迁移） | codex review |
| **rev9** | 2026-05-22 | Codex 第八轮 review 应用（2 P1 + 2 P2，无 P0；**最终版**：dedup 结果位置 + extension/kb 顺序提示） | codex review |
| **rev10** | 2026-05-22 | 范围收敛：P0/P1-A/P2/P3/P3.8 已完成；P4 SDK Server / P5 vLLM 移出当前主线，下一步转 P1-B legacy cleanup 审计与 backfill 准备 | implementation follow-up |
| **rev11** | 2026-05-23 | P1-B final deletion 已完成：legacy fallback 删除；`adaptive` / `opendataloader` DB-only 归一到 `vlm_ocr` 后运行时拒绝；图像文件 PaddleOCR 退役行为已写入 ops note | implementation follow-up |

**rev1 → rev2 主要语义破坏性变化**（实施者需特别注意）：

1. **"业务侧零侵入"承诺收窄**：现为"vlm_ocr_parser.py 内部逻辑零侵入"；认证调用点 + header 透传共需业务侧改 ~8 行
2. **配置改名**：`VLM_OCR_API_KEY` 业务侧不再读，改读 `VLM_OCR_INTERNAL_TOKEN`；vendor key 重命名 `ZHIPU_API_KEY`，仅 adapter 服务读
3. **`legacy` 不再静默映射到 `fast`**：保留 fallback 链一个 minor version + backfill 后才能删
4. **P2 顺序倒序**：先扩 library 后端 contract（含 upload_origin 分支），再前端迁移
5. **adapter 不发布宿主端口**：`expose` 而非 `ports`
6. **删除所有 in-flight A/B / hash 分流**承诺；质量对比改 shadow replay
7. **生产 build/deploy/post-deploy-check 脚本必改**

**rev2 → rev3 主要语义破坏性变化**：

1. **SDK Server 端口不再发布宿主**：`expose` 而非 `ports: ["5002:5002"]`；安全验收加宿主 curl 必败用例
2. **删除"adapter 不引入鉴权（v1）"残留文案**：v1 即要求 `ADAPTER_INTERNAL_TOKEN`，不存在"不鉴权"窗口
3. **新增最终 router/strategy 状态矩阵**（§3.1.4.2）：明确 `VLM_OCR_ENABLED=false` 在 P1-A/P3/P1-B 三阶段的不同 fallback 行为；阶段 B 后由"降级 legacy"变为"降级 fast"，需在发布说明里写明
4. **新增 settings API / UI / 类型迁移**（§3.1.4.1）：`_VALID_PDF_STRATEGIES` / KB 页面 SelectItem / 前端 type 必须同步加 `fast`
5. **case/sandbox upload 响应不复用 LibraryUploadResponse**：后端 library 响应字段统一为 `{summary, files, documents, skipped, failed}`；前端新增 `uploadCaseFiles()` / `uploadSandboxFiles()` 兼容封装保持 `Promise<string[]>` 签名
6. **vlm_ocr.py 改动量明示**：合并前改 `vlm_ocr.py`、合并后改 `vlm_ocr_parser.py`；不再有"0 行改动"
7. **P4 W5 启动前 3 项硬 gate**：测试数据 / 业务峰值 / GPU 资源；W4 结束前未冻结则 P4 推到 W6+
8. **selective OCR 页映射测试为 P1 验收硬项**：5 页混合 PDF fixture，断言页序保持
9. **schema diff 改 normalized**：剥 request_id / id / created / usage / duration 等动态字段

**rev3 → rev4 主要语义破坏性变化**（最小修订）：

1. **P3 依赖 P1.3/P1.7 完成**（或同步改业务侧 2 处旧 guard）：避免认证改名后 OCR 静默跳过
2. **case/sandbox 后端响应改成平铺 `{file_ids: []}`**（含 deduped）：与现有 `/api/v1/files` 完全等价；前端 wrapper 一行返回即可
3. **`skip_dedup` 语义订正**：rev3 写"true=不去重每次新 id"是反的；真实 `True=去重命中返 existing_file_id`
4. **新增 `trace_context: dict | None = None` 参数**到 `parse_pdf_with_vlm`：避免实现期发现拿不到 run_id/user_id
5. **ZHIPU_API_KEY compose 插值改条件校验**：未来 `OCR_BACKEND=glmocr_sdk` 时不必填云 key
6. **风险登记册 R4/R7 同步**到 rev3 已改的 normalized diff + ADAPTER_BACKEND_TIMEOUT

**rev4 → rev5 主要语义破坏性变化**（仅统一内部契约，不引入新概念）：

1. **case/sandbox 后端响应只走平铺 `{file_ids: []}`**：rev2/rev3/rev4 的三套过渡方案（含错误的 `resp.deduped` 字段引用）全部废止
2. **dedup 测试反义订正**：case 重复上传**返 existing_file_id**（不是返不同 file_id）
3. **source_channel 真实值**：`legacy` / `kb_upload` / `chat_upload`（rev3/rev4 写的 library/chat 是错的）
4. **library doc_type 必须扩 enum**：从 `{other, paper}` 扩到 `{guideline, paper, consensus, policy, other}` 才不挡 KB 迁移
5. **trace header 业务侧契约 = `trace_context` dict**：X-* header 全部成为 adapter 内部实现细节
6. **RELEASE.json `conditional_required_env` 字段**：vendor key 按 `OCR_BACKEND` 条件必填

**rev5 → rev6 主要语义破坏性变化**（统一可实现性，不引入新概念）：

1. **`upload_origin` 默认值 `kb` → `library`**：避免破坏 `UploadDialog.tsx` 等现有调用方；KB 入口必须显式传 `upload_origin="kb"`
2. **case/sandbox 后端实现改逐文件循环**：rev5 编造的 `_resolve_uploaded_file_id_for_input(result, i)` helper 删除；改用 `files.py:57` 已有的 `_resolve_uploaded_file_id(result)`，与现有 `/api/v1/files` 完全等价
3. **P2.3 前端清单改 grep 驱动**：rev5 漏了 `(admin)/sandbox/page.tsx`、`ChartSkillWorkbenchV2.tsx`、`UnifiedSkillRunPage.tsx:884`，rev6 用 `rg "uploadFiles\|uploadKbDocuments"` 全量盘点
4. **新增 `library` 普通上传回归用例**：避免迁移期意外破坏现有 library default 行为
5. **新增 5 文件含 3 重复的顺序回归**：避免实现期发现顺序契约不可实现

**rev6 → rev7 主要语义破坏性变化**（契约可执行化收尾）：

1. **per-origin 行为矩阵**：kb origin 显式 `skip_dedup=False / check_extension=False` 与旧端点完全等价；library/chat/case/sandbox 各自有自己的 flag 组合；这是 P2.0 实施者照表写代码即可
2. **删除 `dedup_as_success=True`**：与 `_resolve_uploaded_file_id` helper 暗冲突的最后一处隐患修复；case/sandbox 完全复刻 `/api/v1/files` 调用方式
3. **新增 `uploadKbLibraryDocuments()` wrapper**：kb/page.tsx 和 SourceBinder.tsx 调用方零改动；从 `files[].doc_id` 组装老 `{doc_ids, ...}` 形状
4. **trace 单 header 契约**：业务侧发 `X-Trace-Context: <json>`；adapter 内部映射到 X-Request-Id 等；不再有"业务直接发 X-* header"的描述

**rev7 → rev8 主要语义破坏性变化**（最后一轮收尾）：

1. **kb origin 加 admin/system/owner 强制**：
   - 必须 admin 才能调；非 admin 返 403
   - `visibility_scope` 强制 `system`（不接受用户传值）
   - `owner_user_id` 强制 `"system"`
   - 这是和旧 `/kb/documents` 等价的最后一块拼图
2. **chat skip_dedup 改回 True**：rev7 矩阵写反了；现实 `uploadChatFiles` 传 True，重复用 existing_file_id 复用
3. **kb 不去重 ≠ library/chat 去重**：后文 dedup 测试与矩阵对齐
4. **`_resolve_uploaded_file_id` 迁移**：从 router 私有搬到 upload_service 公共 helper

**rev8 → rev9 主要语义破坏性变化**（最后一处事实订正 + 文档收尾）：

1. **library/chat 重复上传走 `result.skipped` 不是 `result.deduped`**：rev7/rev8 一直写错；`library.py:392/421/455` 全部 `dedup_as_success=is_system_kb_upload`，非 system_kb 时为 False；`upload_service.py:188-205` 显示 False 时进 skipped；前端 `uploadChatFiles api.ts:2018` 也从 skipped 取值证实
2. **extension check 完全按矩阵分流**：library/chat 校验；kb/case/sandbox 不校验
3. **KB 实现顺序硬约束**：admin 校验 + scope/owner override 必须**先于** scope/folder 校验和 save_uploaded_files()
4. **5 场景对比措辞**：library/chat 与当前行为基线对比；kb/case/sandbox 与各自老端点对比

> **rev9 是实施前最终版；rev10 是实施后范围收敛版**。P0/P1-A/P2/P3/P3.8 已完成后，当前不再把 P4 SDK Server / P5 vLLM 作为待办；后续主线转入 P1-B legacy cleanup 审计、backfill 与删除准备。
