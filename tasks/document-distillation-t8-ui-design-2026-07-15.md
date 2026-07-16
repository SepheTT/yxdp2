# T8 文档蒸馏审核 UI 细化设计

日期：2026-07-15
从属：`tasks/document-distillation-source-coverage-table-ir-plan-2026-07-15.md` 的 T8（补其只有 ~20 行 bullet 的空白，作为可交 Codex 的 UI 实现规格）
基线现状测绘：现有蒸馏前端 ~2750 行成熟工作台（8 组件 + 2 页 + 状态机 + api.ts 该域 ~900 行）

## 0. 目的与边界

- 主计划 T8 用 5 条 bullet 描述了全系统最难的两块 UI（表格查看器 + 覆盖审核），规格严重不足。本文把它落到可实现。
- **前置依赖**：T1（coverage units 落库）、T3（Table IR）、T7（表格 item schema）先完成并经 API 暴露。本设计定义**前端要消费的确切 JSON 形状**（§2），倒逼后端补齐这些 API。
- **不做**：新前端框架、移动端专属布局、PDF 全页可视化渲染、表格在线编辑（本期只审核/标注，不改表格内容）。

## 1. 现状基线：复用什么 / 重写什么 / 缺什么

| 现有 | 复用度 | 说明 |
|---|---|---|
| tab 路由 `documents/[documentId]/page.tsx`（overview/review/feedback/versions） | 扩展 | 新增 `coverage` tab |
| `DocumentContentReview.tsx`（209，候选审核 + 搜索/状态/类型筛选 + 决策） | 复用模式 | 候选列表新增表格候选混排；筛选加表格类型 |
| `DocumentDistillationOverview.tsx`（103，含章节级"覆盖阻断"雏形 + Metric 网格） | 部分复用 | Metric 网格复用；"覆盖阻断"章节级下拉**升级重写**为三级 |
| `DocumentRepairWorkspace.tsx`（458，三栏 + 双人复核） | 范式参照 | 表格查看器的复杂度基准与布局范式参照它 |
| `DocumentDistillationIntakeDialog.tsx`（133，已有 parseStrategy/ocrAuthorized/clearance 字段） | 复用+扩展 | 复用其授权勾选做"重跑 MinerU"对话框；加 MinerU 推荐提示 |
| 发布门禁 gate（`status.coverage.review_ready` + `progress.complete` + `go_qualified`） | 复用+扩展 | 扩为多维发布就绪面板 |
| **表格查看器 / rowspan-colspan 渲染** | **零基础全新** | 无任何现成组件/类型/交互 |
| **api.ts `DocumentDistillationCoverage`（只到 structure_node 章节级）** | **需扩维** | 加 table/row/cell 维度 |

## 2. 前端数据契约（倒逼 T1/T3/T7 的 API；类型示意）

后端必须暴露以下形状（字段名可微调，语义不可缺）。这是 T8 能否实现的硬前置。

```ts
// 概览：解析与覆盖摘要
interface DocParseSummary {
  parse_strategy: "fast_text" | "mineru_table_first" | "hybrid_verify";
  parser_backend: string;          // "pymupdf" | "mineru_api" | ...
  table_status: "none" | "unavailable" | "detected" | "verified" | "blocked";
  coverage_status: "pending" | "in_review" | "complete" | "blocked";
  parse_run_id: string;
}

// 覆盖单元（正文块 / 表 / 行 / 单元格通用）
interface CoverageUnit {
  coverage_unit_id: string;
  unit_type: "block" | "table" | "table_row" | "table_cell" | "figure" | "formula";
  source_id: string;               // 指向 block_id / table_id / row_id / cell_id
  page_numbers: number[];
  coverage_status: "pending" | "extracted" | "no_eligible_knowledge"
                 | "needs_human_review" | "parse_failed" | "excluded_with_reason";
  candidate_item_ids: string[];
  reason?: string;
  reviewed_by?: string;
  reviewed_at?: string;
  value_tier?: "high" | "low";     // 高价值表格标记（见主计划 §2.5 定义）
}

// 表格（供表格查看器）
interface DocTable {
  table_id: string;
  parse_run_id: string;
  caption?: string;                // content.table_caption
  footnotes?: string[];            // content.table_footnote
  page_start: number;
  page_end: number;
  bbox?: number[];
  structure_status: "verified" | "accepted_by_human" | "needs_human_review" | "parse_failed";
  table_html_sanitized?: string;   // 仅后端 strict sanitizer 产出时存在；默认 UI 不注入 HTML
  image_source_url?: string;       // content.image_source 裁切图的可取 URL（见 §7 开放问题）
  cells: DocTableCell[];
  value_tier: "high" | "low";
}
interface DocTableCell {
  cell_id: string;
  row_index: number; column_index: number;
  row_span: number; column_span: number;
  is_header: boolean;
  header_path?: string[];
  coverage_status: CoverageUnit["coverage_status"];
  candidate_item_ids: string[];
  // 注意：cell 正文文本仅用于渲染，不额外落审计外结构
}

// 候选 item 扩展（表格候选）
interface ReviewItemSourceRef {
  source_type: "document_block" | "document_table_row" | "document_table_cell";
  parse_run_id: string;
  table_id?: string; row_id?: string; cell_ids?: string[];
  page_no?: number; bbox?: number[];
  quote_text?: string;
}

// 发布就绪
interface PublishReadiness {
  accepted_item_count: number;
  uncovered_block_count: number;
  table_blocked_count: number;
  parse_strategy: string;
  version_drift: boolean;
  coverage_regression?: { regressed: boolean; baseline_kind: "ir" | "legacy" | "none";
                          diff?: Record<string, number> };
  blocking_reasons: Array<{ code: string; label: string; jump_to?: string }>;
  can_publish: boolean;
}
```

### 2.1 必须冻结的后端 API（否则 T8 前后端会分叉）

仅读 shape 不够，T8 至少需要这些端点；字段可微调，语义不可缺：

- `GET /document-distillation/runs/{run_id}/parse-summary` -> `DocParseSummary`
- `GET /document-distillation/runs/{run_id}/coverage-units?status=&unit_type=&page=&value_tier=` -> `{ coverage_state_hash, units: CoverageUnit[] }`
  - `coverage_state_hash` 必须覆盖每个可变 coverage 字段；不是发布版 `version.coverage_hash`。
- `PATCH /document-distillation/runs/{run_id}/coverage-units/batch`
  - body: `{ coverage_unit_ids: string[], action, reason, expected_coverage_state_hash }`
  - `expected_coverage_state_hash` 必填；hash 不匹配返回 409，前端刷新后重试，避免多人/多 tab 批量覆盖。
- `GET /document-distillation/runs/{run_id}/tables` -> `{ tables: DocTable[] }`（可分页/懒加载 cells）
- `GET /document-distillation/runs/{run_id}/tables/{table_id}` -> `DocTable`
- `PATCH /document-distillation/runs/{run_id}/tables/{table_id}/spot-check`
  - body: `{ row_ids?: string[], cell_ids?: string[], decision, note, expected_coverage_state_hash }`
- `GET /document-distillation/runs/{run_id}/tables/{table_id}/image` -> 鉴权 `FileResponse`（见 §7.3）
- `GET /document-distillation/runs/{run_id}/publish-readiness` -> `PublishReadiness`
- `POST /document-distillation/documents/{document_id}/rerun-parse`
  - body: `{ source_file_id, parse_strategy: "mineru_table_first", ocr_transmission_authorized: true, source_clearance, parent_run_id }`
  - 返回新 `run_id`；旧 run 只读保留，不能 PATCH 原 run 授权。
  - 实现前必须先与现有 intake/redistill API 对齐：优先复用既有 intake 创建 run 的能力；只有既有 API 无法表达“同 source_file 新建 table-first run”时才新增该端点，避免重复入口。

所有写接口均需 admin RBAC、审计 actor、reason/note 记录，并更新 `coverage_state_hash`。

## 3. 信息架构

文档详情页 tab 从 4 个扩为 5 个：`概览 / 内容审核 / 覆盖审核(新) / 问题反馈 / 版本与使用`。

- **概览**：现有 Metric 网格 + 新增 `DocParseSummary` 四指标（解析策略/后端/表格状态/覆盖状态）；当 `table_status ∈ {unavailable, blocked}` 且当前是 fast，显示"表格结构不可用，建议改用 MinerU 重解析"提示 + 重跑入口（§4.3）。
- **内容审核**：候选列表混入表格候选（§4.4），筛选维度加"来源类型（段落/表格）"与表格 item 类型。
- **覆盖审核（新 tab）**：三段——`正文块覆盖 / 表格覆盖 / 未覆盖清单`；顶部覆盖进度条 "X/Y source units 已终态"；批量处理（§4.2）。
- **版本与使用**：现有版本面板 + 显示 current projection / structured table assets 状态。

## 4. 关键交互设计（逐条解决评审 N3 指出的 5 个 UX 陷阱）

### 4.1 表格查看器（DocTableViewer，最难组件）
- **渲染（默认从结构化 `cells[]` 建表，不注入原始 HTML）**：按 `DocTableCell.row_index` 分组渲染 `<tr>`，每 cell 渲染 `<td rowSpan={row_span} colSpan={column_span}>{text}</td>`（React 自动转义文本→XSS 面≈0；每 cell 是 React 元素→覆盖叠加/spot-check 天然逐 cell）。`table_html_sanitized` 仅作"查看原始 HTML"回退视图（见 §7.1）。
- **覆盖叠加层**：每个 `<td>` 用 `data-cell-id` 关联 `DocTableCell.coverage_status`，CSS 按状态着色（extracted=绿 / pending=灰 / needs_human_review=黄 / parse_failed=红 / excluded=划线）。图例常驻。
- **原图对照**：右侧可切换显示 `image_source_url` 裁切图，人工核对"解析矩阵 vs 真实版式"（这是 MinerU 免费给的，务必用上）。
- **宽表**：`overflow-x:auto` + sticky 表头/caption（复用 `DocumentDistillationWorkspaceList` 已用过的横滚模式）。
- **spot-check**：每 cell/row 一个可持久 checkbox，勾选写 `coverage_unit` 的 `reviewed_by/at`（**替代现状一次性 `window.confirm`**）；高风险表支持逐 cell，普通表支持整行。

### 4.2 覆盖审核批量处理（DocCoverageReview）
- 现状"逐 structure_node 下拉"对 10 页密集 PDF 的几十 block/上百 cell 直接失效。必须：
  - **多选**：行首 checkbox + "全选当前筛选结果"。
  - **批量动作**：批量标 `no_eligible_knowledge` / `excluded_with_reason`（带原因输入）/ `needs_human_review`。
  - **排序**：默认高价值表格 → 未覆盖正文块 → 其它；可按页码/状态排序。
  - **筛选**：status × unit_type × page 三维（复用 ContentReview 的筛选范式）。
  - **跳转联动**：未覆盖 table_row 点击 → 打开表格查看器并滚动定位到该行/cell。

### 4.3 重跑 MinerU 入口（RerunParseDialog）
- 命门：授权是"建 run 时设一次、无 PATCH"（现有 `ocr_transmission_authorized` 机制），所以"fast 发现表缺失 → 改用 MinerU"= **从同一 source_file 新建 run**（默认 `parse_strategy=mineru_table_first` + 勾选外部 OCR 授权；`force_vlm_ocr` 仅在 T2A 已接入 structured payload 的兼容路径中使用）。
- **入口两处**：①概览页表格状态提示旁；②表格查看器中某表 `parse_failed` 时。
- **对话框**：复用 IntakeDialog 的授权勾选与 clearance；**必须醒目显示"会把文档发往外部 OCR（mineru.net）"**；调用重蒸馏/新建 run API。
- **旧 run 归属**：新 run 独立；旧 run 保留只读，直到新 run 发布才 supersede（与 T9 supersede 流程一致）。
- **状态区分**：文档详情页必须同时标明 current published version、当前正在审核的 run、以及 rerun in-progress run；未发布的新 run 不能让用户误以为已经替代 current。

### 4.4 表格候选 vs 段落候选混排
- 候选列表项加 `source_type` 徽标（段落/表格）；表格候选摘要显示 caption + 命中的行/cell 数。
- 筛选加表格 item 类型（`table_fact`/`drug_*_matrix`/`population_specific_recommendation`）。
- 点击表格候选 → 打开表格查看器并高亮被引用的 cells（用 `cell_ids`）。

### 4.5 发布就绪面板（PublishReadinessPanel）
- 替换现状"一行文字 + 按钮"的极简发布区，改为 Metric 网格消费 `PublishReadiness`：accepted / uncovered blocks / table blocked / coverage regression（含 legacy 基线标注）/ parse strategy / version drift。
- 每条 `blocking_reasons` 一行 + 跳转链接到肇事单元；`can_publish=false` 时发布按钮禁用并列全部原因。

## 5. 组件清单与工程量

| 组件 | 类型 | 估行 |
|---|---|---|
| `DocTableViewer.tsx` | 新建（最难） | 300–450 |
| `DocumentCoverageReview.tsx` | 新建 | 250–350 |
| `PublishReadinessPanel.tsx` | 新建 | 100–150 |
| `RerunParseDialog.tsx` | 新建或扩 IntakeDialog | 80–120 |
| `DocumentContentReview.tsx` | 改（表格候选混排） | +80 |
| `DocumentDistillationOverview.tsx` | 改（parse 指标 + 重跑入口） | +60 |
| `documents/[documentId]/page.tsx` | 改（新 tab） | +30 |
| `api.ts` | 改（§2 类型 + endpoints） | +150 |
| `IntakeDialog.tsx` | 改（MinerU 推荐提示 + 风险文案） | +40 |

新增 UI 合计 ~1000–1400 行，工程量 ≥ 现有最复杂组件 `DocumentRepairWorkspace`（458）。**印证主计划 T8 用 20 行 bullet 是严重欠规格。**

## 6. 前端验收（扩主计划 §4.3）

- 表格查看器正确还原 rowspan/colspan（合并单元格不错位）；覆盖叠加层按 cell 状态着色；原图切换可用。
- 批量多选 + 批量标注生效；排序/筛选正确；未覆盖行跳转定位到表格查看器对应 cell。
- 重跑入口在 `table_status ∈ {unavailable, blocked}` 时出现；显示外部 OCR 风险；创建新 run。
- 发布就绪面板准确列出 blocking reasons + 跳转；阻断时按钮禁用。
- 表格候选带 source_type 徽标 + 可按表格类型筛选；点击定位被引 cells。
- 未授权外部 OCR 时 intake 显示 fast 风险 + 表格密集文档显示 MinerU 推荐。

## 7. 推荐默认（Codex 直接采用，除非用户改；均落在现有代码惯例上）

1. **不注入原始 HTML；主渲染走结构化 `cells[]`**（见 §4.1）。默认不提供可执行 HTML 预览；"查看原始 HTML"只以 escaped `<pre>` 文本展示。若确需 HTML 回退预览，必须由后端专用 strict sanitizer 产出 `DocTable.table_html_sanitized`：只允许 `table/thead/tbody/tr/th/td`，`rowspan/colspan` 必须解析为安全整数并限幅，禁止 style/event/url/data-* 等所有属性；前端只渲染该后端字段，不自行清洗 untrusted HTML。不得直接复用 `frontend/src/lib/artifact-export.ts` 的导出 sanitizer 做浏览器内渲染；它是导出用途的正则清洗，不是 untrusted HTML viewer。**不引入 DOMPurify 等新依赖，除非另开安全评审。**
2. **覆盖粒度默认行级**：每 `table_row` 一个 CoverageUnit；**高价值表**额外生成 cell 级单元供 spot-check。查看器默认行级着色，高价值表提供"下钻到 cell"开关（依据主计划 §2.5：表格至少行级，高风险支持 cell 级）。
3. **裁切图走鉴权 artifact 端点，不 base64、不暴露路径**：新增 `GET /document-distillation/runs/{run_id}/tables/{table_id}/image`，返回 `FileResponse`（**复用现有 FileResponse 惯例**：library.py:989 / reviews.py:399 / branding.py:25），带 RBAC + `_resolve_run_dir` 防路径逃逸；`DocTable.image_source_url` 即指向该端点。服务端必须从 DB/IR 的 `table_id -> image artifact` 映射取路径，不能接收前端传入的 path；返回前校验 resolved path 在 run_dir 内、非 symlink、扩展名/MIME 只允许 jpg/png/webp；记录访问审计并设置 `Cache-Control: private, no-store`。符合 §1.4 的 local_only 边界——图经鉴权端点流出，workbench 绝对路径永不暴露给前端。
4. **cell 文本仅渲染不导出**（保持）：查看器渲染 cell 文本属"审核必要展示"，但不得进入验收报告/导出（延续"验收只交 IDs/counts/hashes/captions"约束）。
5. **大表渲染 fail-safe**：默认直接渲染；当表格超过 200 行或 2,000 cells 时，启用分页/懒加载 cells，并禁用一次性全表高亮重排。宽表继续横向滚动，避免审核页卡死。
