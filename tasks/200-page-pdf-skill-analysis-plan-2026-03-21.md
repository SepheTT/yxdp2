# 200 页 PDF 的 Skill 无损分析读取方案

## Summary

- 主方案用 `filesystem-context`，辅助用 `context-compression`。核心不是把 200 页一次性塞进模型，而是把全文高保真落盘或入索引，让 skill 按需读取。
- “又快又准又不损失信息”的实现方式是分层读取：`原始 PDF` -> `逐页解析结果` -> `段落/块索引` -> `按问题召回` -> `最终覆盖检查`。
- 当前仓库已经有接近的骨架：`backend/app/graph/nodes/parse_pdf.py` 会产出 `parsed_pages`，`backend/app/parsing/chunker.py` 已经按页和段落生成 `page_no + paragraph_id`，`backend/app/parsing/kb_pdf_parser.py` 已经支持 PDF 解析路由。实现时应扩展这条链，不要另起一套“全文喂给 skill”的旁路。

## Key Changes

- 解析阶段只做一次，不让每个 skill 反复读 PDF。上传后立刻生成并持久化这些工件：
  - `raw.pdf`
  - `pages.jsonl`：每页一条，至少含 `page_no`、`text`、`source`、`file_name`
  - `chunks.jsonl`：每块一条，至少含 `chunk_id`、`page_no`、`paragraph_id`、`text`
  - `manifest.json`：页数、目录或标题、章节范围、关键词、表格页、低置信页、解析来源
  - `coverage.json`：每页或每章是否已被读取、是否已被引用、是否需要复核
- 读取协议改成“三遍法”：
  - 第一遍读 `manifest.json`，只建立全局地图，不做结论。
  - 第二遍按任务检索 `chunks.jsonl`，每次只把命中的块、相邻块、同页标题块送给 skill。
  - 第三遍跑 `coverage.json`，强制检查未命中的章节、附录、表格页，防止遗漏。
- 召回单位不要用整页，默认用“段落块 + 邻接扩展”：
  - 块大小保持在 500-800 字符。
  - overlap 保持在 80-120 字符。
  - 命中后自动补 `同 paragraph`、`前后 chunk`、`同页标题`，必要时补 `前后页`。
- 摘要只能做导航，不能做证据。skill 的最终输出必须引用原始锚点：
  - `page_no`
  - `paragraph_id`
  - `quote_text`
  - `source`
- 对扫描件、表格、双栏页单独兜底：
  - 先走文本层；文本质量差时再走 OCR。
  - 表格页保留结构化抽取结果，不只保留纯文本。
  - OCR 低置信页写入 `manifest.json`，要求二次复核。
- 如果一个 skill 需要“通读全文”，也不要把全文放进 prompt。正确做法是：
  - 先生成章节级地图和页级摘要文件。
  - skill 先读地图。
  - 再按章节逐段拉取原文。
  - 中间结论写回文件，后续只读取结论文件和必要原文，避免上下文反复膨胀。

## Public Interfaces / Runtime Artifacts

- 保留现有 `ParseResult` 和 `parsed_pages` 作为底座，新增三个稳定工件：
  - `DocumentManifest`
  - `ChunkRecord`
  - `CoverageMap`
- 建议字段最少如下：
  - `DocumentManifest`: `doc_id`, `page_count`, `sections`, `table_pages`, `low_confidence_pages`, `parse_sources`
  - `ChunkRecord`: `chunk_id`, `page_no`, `paragraph_id`, `text`, `section_hint`, `neighbors`
  - `CoverageMap`: `page_no`, `section_id`, `read_stage`, `retrieved`, `cited`, `needs_review`
- skill 的输入接口不要直接收整本 PDF 文本，改为收：
  - `doc_id`
  - `task_goal`
  - `manifest_path`
  - `retrieval_policy`
  - `max_chunks_per_round`

## Test Plan

- 文本型 PDF：确认不走 OCR 也能完整召回正文与页码。
- 扫描型 PDF：确认 OCR 页能进入 `low_confidence_pages`，且可被 skill 二次复核。
- 混合型 PDF：部分页文本层、部分页 OCR，确认页码和段落锚点不乱。
- 双栏、表格、附录 PDF：确认不会把表格打碎到不可用，也不会完全漏掉附录。
- 长段跨页：确认相邻块扩展后，skill 能拿到完整上下文。
- 漏检回归：人为放一个只在附录出现的关键信息，确认第三遍覆盖检查能命中。
- 证据审计：随机抽 10 条结论，必须能反查到 `page_no + paragraph_id + quote_text`。

## Assumptions

- 默认目标是“让 skill 做分析、抽取、判断”，不是让模型像人一样把 200 页整本读进上下文。
- “不损失信息”定义为：原文不丢、锚点不丢、随时可回查；不是“全文一次性进入 prompt”。
- 默认沿用现有项目的页级解析和段落切块思路，只补充 `manifest`、`coverage`、邻接召回和低置信页治理。
- 默认推荐顺序是：`全文落盘` -> `页级/段落级索引` -> `检索式分析` -> `覆盖复查`。这是速度、准确率和可审计性最稳的平衡点。
