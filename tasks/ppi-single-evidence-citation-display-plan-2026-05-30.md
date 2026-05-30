# PPI-Single 点评原文依据展示改造计划

日期：2026-05-30
作者：Codex
状态：已实施，最终落地为 `record_findings_v1` 富渲染

## 目标

在 PPI-Single 点评结果中，每个“需复核/不合理”的问题点除了给出点评结论、触发原因、实际值与推荐值外，还要同步展示可审计的原文依据：

- 来源文档：说明书、指南、专家共识、文献。
- 定位信息：页码、段落、章节、知识库切片 ID；缺失时不伪造。
- 原文摘录：展示与本次规则命中最相关的 `quote_text`。
- 证据类型：区分知识库依据和处方原始输入证据；本期主目标是展示知识库原文依据。

核心原则：不改变规则判断逻辑，不改变 rule hit 数量，不扩大后端改造范围。KB 证据在生产路径下已经完整，主工作量在外部结果页展示。

## 最终 Review 结论

经过多轮实证后，当前不再争议的事实只有两条：

1. **主目标已经具备后端数据基础。**
   PPI-Single 生产路径下，说明书/指南/文献类 KB 证据已经带有 `doc_title`、`quote_text`、`page_no`、`paragraph_id`、`structured_asset_ref`。因此不需要为了展示原文依据重写后端 KB evidence 投影。

2. **`table_cell` 空壳不是本需求的阻塞项。**
   `rule_hits` 路径下确实存在若干 `{source_type: "kb"}` 空壳 evidence，它们来自处方原始输入 table cell 被投影得不完整。但本需求的核心是展示说明书/指南/文献原文依据；这些空壳可以在前端渲染时过滤，不必作为本计划前置后端 bug 修复。

最终处理原则：

- 本期后端可以不改。
- 前端展示时过滤掉既无 `doc_title` 又无 `quote_text` 的空壳 evidence。
- `table_cell` 行列定位展示属于 nice-to-have 或独立 API 卫生小修，不绑定本计划。
- 不新增 `evidence_citations` 数组；继续在现有 `evidence[]` 上读取字段。
- `result_schema_version` 仍为 `record_findings_v1`。

## 当前现状

后端已具备：

- `backend/app/external/record_findings_projection.py::_project_evidence()` 已投影 KB evidence。
- 生产路径下 KB evidence 已实测包含：
  - `source_type`
  - `doc_title`
  - `quote_text`
  - `page_no`
  - `paragraph_id`
  - `source_chunk_id`
  - `structured_asset_ref`
  - `retrieval_score`

前端缺口（实施前）：

- `frontend/src/components/external-runs/ExternalRunResultView.tsx` 仅识别 `schema_version="case_review_report/v1"`，PPI-Single 的 `result_schema_version="record_findings_v1"` 会落到 JSON dump。
- PPI-Single 的数据结构是 `records[].findings[].evidence[]`，需要独立渲染器遍历记录与问题。
- 既有页面没有优先展示 `doc_title/page_no/paragraph_id/section/quote_text`。
- 没有过滤 `{source_type:"kb"}` 这类无 `doc_title`、无 `quote_text` 的空壳 evidence。
- `frontend/src/lib/api.ts::EvidenceItem` 类型缺少一些已经存在或计划展示的字段。

## 输出展示建议

保持现有外部 API 结构，不新增数组、不升级版本。前端展示时按以下字段读取：

```json
{
  "finding_id": "finding-001",
  "conclusion": "实际疗程84天，长于推荐疗程56天，判定为 PPI 用法用量需复核。",
  "evidence": [
    {
      "source_type": "kb",
      "doc_title": "雷贝拉唑说明书",
      "page_no": 3,
      "paragraph_id": "p12",
      "source_chunk_id": "kb-chunk-xxx",
      "section": "用法用量",
      "quote_text": "……疗程通常为……",
      "structured_asset_ref": {
        "section": "用法用量"
      }
    }
  ]
}
```

前端派生展示：

- 来源标签：`doc_title`。
- 定位标签：优先拼接 `page_no`、`paragraph_id`、`section || structured_asset_ref.section`。
- 原文摘录：`quote_text`。
- 证据类型：`source_type === "kb"` 显示为“说明书/指南/文献依据”。

过滤规则：

- 若 evidence 同时缺少 `doc_title` 和 `quote_text`，默认不在 UI 中展示。
- 保留原始 JSON 里的完整 evidence，过滤只影响可视化卡片。
- 不输出 `null/undefined/None`。

## 实施步骤

### 1. 前端 evidence 展示增强

文件：

- `frontend/src/components/external-runs/ExternalRunResultView.tsx`
- `frontend/src/components/external-runs/RecordFindingsResultView.tsx`
- `frontend/src/components/external-runs/CaseReviewReportResultView.tsx`
- `frontend/src/components/external-runs/result-utils.ts`

改动：

- `ExternalRunResultView` 增加 `result_schema_version === "record_findings_v1"` 分支。
- 新增 `RecordFindingsResultView`，按 `records[] -> findings[] -> evidence[]` 展示 PPI-Single 结果。
- 新增或局部实现 display helper：
  - `evidenceQuoteText(item)`：优先 `quote_text`，兼容 `quote/text/content`。
  - `evidenceSourceTitle(item)`：优先 `doc_title`，兼容 `source/title`。
  - `evidenceLocationText(item)`：拼接 `page_no`、`paragraph_id`、`section`、`structured_asset_ref.section`。
  - `isDisplayableEvidence(item)`：过滤无 `doc_title/source/title` 且无 `quote_text/quote/text/content` 的空壳。
- `查看依据摘录` 中展示：
  - 文档名。
  - 页码/段落/章节。
  - 原文摘录。
  - 证据类型 badge。

注意：

- 不把证据原文塞进 `conclusion`。
- 默认折叠，用户点开查看。
- UI 默认最多展示 3 条最相关依据；这是展示密度控制，不是后端证据上限。
- 原始 JSON 调试区继续保留完整 result。

### 2. 更新 TypeScript 类型

文件：

- `frontend/src/lib/api.ts`

`EvidenceItem` 新增可选字段：

- `source_type?: "kb" | "table_cell" | string | null`
- `source_label?: string | null`
- `citation_label?: string | null`
- `location_text?: string | null`
- `section?: string | null`
- `quote_hash?: string | null`
- `structured_asset_ref?: Record<string, unknown> | null`

说明：

- `citation_label/location_text/source_label` 可先作为前端派生字段，不要求后端本期必须输出。
- 类型先兼容这些字段，方便后续若后端补充时无需再改前端类型。

### 3. 更新契约文档

文件：

- `tasks/ppi-single-external-api-contract-2026-05-22.md`

补充 `evidence[]` 字段说明：

- `doc_title`：依据文档名。
- `quote_text`：原文摘录。
- `page_no`：页码，可能缺省。
- `paragraph_id`：段落 ID，可能缺省。
- `source_chunk_id`：知识库切片 ID，可能缺省。
- `structured_asset_ref`：结构化蒸馏资产引用，可能包含 `section`、`quote_hash` 等。
- `source_type=kb`：说明书/指南/文献依据。
- `source_type=table_cell`：处方原始输入证据；本期 UI 可过滤不完整 table cell 空壳。

`result_schema_version` 仍为 `record_findings_v1`。

### 4. 可选后端卫生小修

该项非本计划阻塞项，可单独拆出：

- 修复 `record_findings_projection._project_evidence()` 对 `table_cell_evidences[]` 的投影。
- 输出 `source_type="table_cell"`、`provenance`、`quote_text=provenance.raw_value`。
- 清理当前 `{source_type:"kb"}` 空壳。

是否执行该项由后续排期决定；不影响本计划主目标验收。

## 测试与验证

前端验证：

- 构造或使用真实 PPI-Single 外部结果，包含 KB evidence 和若干空壳 evidence。
- 展开 finding 的“查看依据摘录”。
- 确认可见：
  - 文档名。
  - 原文摘录。
  - 页码/段落/章节中已有的定位字段。
- 确认不可见：
  - `{source_type:"kb"}` 空壳。
  - `undefined/null/None` 文案。

后端验证：

- 本期没有必要新增后端修复测试。
- 若选择执行可选后端卫生小修，则补一条带 `rule_hits` 的投影单测，断言 table cell 不再被误标为 KB。

手工验证：

1. 跑一遍 PPI-Single 20 条样例。
2. 打开外部 run result 页面。
3. 展开任意“用法用量”“适应证”“相互作用” finding。
4. 确认可看到说明书/指南/文献原文依据。
5. 确认空壳 evidence 不污染 UI。

## 验收标准

- PPI-Single 外部结果页可展开查看说明书/指南/文献原文依据。
- 每条可展示 evidence 至少有文档名或原文摘录。
- 已有 `page_no/paragraph_id/section` 时展示定位；缺失时不伪造。
- UI 不展示只有 `{source_type}` 的空壳 evidence。
- 不改变合理性判断数量。
- 不改变外部 API 版本。
- 不改变后端 rule hit 触发逻辑。

## 风险与边界

- 真实页码依赖 KB 文档解析阶段。如果说明书来源是 Markdown 精简包，可能无法给出 PDF 页码，只能给章节和摘录。
- `section` 并非所有路径都有；部分情况下只在 `structured_asset_ref.section` 中存在。
- `quote_text` 有截断策略，适合审计摘要，不适合当作完整文献复印件。
- blocked finding 当前投影会清空 evidence 并返回 `EVIDENCE_BLOCKED`，验收不能要求 blocked finding 展示证据。
- `table_cell` 空壳是 API 卫生问题，本计划通过 UI 过滤规避；如要彻底清理，可后续独立小修。

## Review 决议

- 不新增 `evidence_citations` 数组。
- 本期后端可以不改。
- TypeScript 类型和契约文档补字段。
- 外部 run 页面局部实现，不抽 `EvidenceTableBlock` 通用组件。
- PPI-Single 必须通过 `record_findings_v1` 分支渲染；`CaseReviewReportResultView` 只覆盖 `case_review_report/v1`，不能作为 PPI-Single 的入口。
- 前端过滤空壳 evidence，避免把次要 API 卫生问题升级为展示需求阻塞项。
