# 病历文件拆解结果查看器开发计划

日期：2026-04-29
状态：Draft v5（已吸收 2026-04-29 第四轮严苛评审）
目标：为上传到资料库 / 病例运行中的病历文件提供一个可视化入口，让用户能按多个维度检查系统对病历的解析、切块、结构化抽取、文书分段、chart assets、证据锚点和质控输出。

## 0. 修订原则

本计划方向不变：先做 run-scoped 的“这次运行到底用了什么病历数据”，再做资料库 file-scoped 的“这个文件历史上被怎样处理过”。

本版修正以下硬约束：

- `case_skill_run` 是兼容视图，不是主表。实现必须以 `qc_run` 为 hub。
- `retrieval_chunks` 不在 SQLAlchemy 主 schema 中，必须通过 `pg_fts.get_retrieval_chunks_table()` 获取 schema-qualified 表名。
- `retrieval_chunks` 混存 case / KB chunks，查询必须带 `source_scope`。
- KB 证据除 `retrieval_chunks(source_scope='kb')` 外，还可能来自 `kb_chunks`。
- 大集合必须拆成 summary endpoint + 分页 endpoint，不做单接口一次性返回所有 JSON。
- legacy `/reviews/[runId]` 路由必须有处理策略。
- Inspector 会扩大 PHI 暴露面，Phase 1 必须有访问审计和 raw 全文权限分级。
- 验收数字必须锚定 fixed golden run。
- `case_structured_facts` 是 case-scoped 单行缓存，不是 run-scoped 历史表。Inspector 不能谎称它一定代表当前 run。
- `case_document_sections` 是 `(case_id, section_schema_hash)` 多行缓存，当前 run 必须按 `source_run_id` / schema hash 明确选择。
- `SkillRunDetailPage` 当前没有 tabs 容器；Phase 1 包含页面布局重构，不是简单“加一个 tab”。
- 已有 `/skill-runs/{run_id}/case-skill-runs` API；新增 inspector API 必须明确职责边界。
- `pdf_page` 有 `raw_text` / `ocr_text` 双文本列；UI 必须支持默认展示与高级对比。
- Phase 4 的 parse cache 命中会改变 workflow/audit 语义，不能只当性能优化。
- PHI 访问审计已有 `review_document_access_log` / `record_review_document_access()`，Inspector 必须复用，不能新造审计链路。
- 证据文档源已有 `document-sources/{source_kind}/{source_id}/meta|download` 与 `kb-chunk-preview`，Phase 3 必须复用。
- `SkillRunDetailPage` 是 `ReviewDetailPageView` 的薄壳，真正的 tabs 容器应落在 `ReviewDetailPageView`。
- Phase 1 查询路径需要补索引：`chart_document.source_file_id`、`case_document_sections.source_run_id`、`case_structured_facts.source_run_id`。
- Running / queued 状态下 Inspector 必须显示 partial state，不允许空白。
- Phase 1 默认手动刷新，不接 SSE / polling；URL 必须保存 tab、页码、搜索和 evidence anchor。
- `pdf_page` 唯一键是 `(source_file_id, page_number)`；Phase 4 启用缓存写路径前必须决定 `ON CONFLICT` 行为。
- Phase 1 必须有测试策略、可观测性、空态/异常态、取消态、非 chart_qc skill 兼容说明。
- 历史数据补齐 / 老 run 数据起始日期矩阵不纳入本计划；只做“当前 run 数据缺失时的诚实空态”。

## 1. 背景

一次 chart_qc / case skill 运行会产生多层中间数据：

- 原始文件资产：`files`
- 文件与病例绑定：`review_case_files`
- 页级文本：`pdf_page`（当前 run/source_file 有缓存则展示；没有则走空态）
- 检索切块：`retrieval_chunks`（通过 retrieval schema 访问）
- 结构化病例事实：`case_structured_facts`
- 文书分段缓存：`case_document_sections`
- Chart assets：`source_file`、`chart_document`、`chart_section`、`document_subtype_audit`
- 运行结果：`findings`、`evidence_links`
- chart_qc 结构化投影：`qc_finding`、`qc_evidence`、`qc_finding_targets`、`qc_projection_manifest`
- 审计轨迹：`audit_runs`、`review_run_events`、`review_runs.trace_json`

这些数据对排查“质控结果为什么这样”很关键。很多问题不是 skill 逻辑错，而是 PDF 解析、文书分段、事实抽取或证据锚定前置环节偏了。

## 2. 核心判断

### 2.1 病例 PDF 是否进入资料库

上传文件一定会进入统一文件资产表 `files`，并存储到本地 storage。

但病例附件默认不等于知识库文档：

- 病例附件：`files` + `review_case_files`
- 知识库文档：`files` + `kb_documents`

因此 UI 文案应使用：

- 资料库文件
- 病例附件
- 病历处理结果
- 病历拆解结果

避免把病例附件直接叫“知识库资料”。

### 2.2 两个入口的职责

第一入口：run-scoped，放在 skill run 详情页。

- 回答：这一次运行到底用了什么病历数据？
- 适合排查某次结果为什么对 / 错。

第二入口：file-scoped，放在资料库文件详情页。

- 回答：这个文件历史上在哪些 case/run 中被怎样处理过？
- 适合从资料库回看文件处理历史。

## 3. 用户价值

用户可以：

- 检查 PDF OCR 是否识别错字、漏页、截断。
- 检查系统是否把病历切成正确的文书段。
- 检查哪些文书被识别为入院记录、病程记录、检查报告、医嘱等。
- 检查结构化事实中诊断、用药、检查、过敏史是否抽取正确。
- 检查每条质控结论引用了哪些病例原文和 KB 证据。
- 判断问题来源是 skill 规则、LLM 判断、病历拆解还是证据检索。

## 4. 事实约束

### 4.1 `qc_run` 是主表，`case_skill_run` 是兼容视图

实现必须以 `qc_run` 为查询 hub。

事实：

- `case_skill_run` 是 `CREATE OR REPLACE VIEW case_skill_run AS SELECT qc_run_id AS case_skill_run_id, ... FROM qc_run`
- `findings.case_skill_run_id` 外键指向 `qc_run.qc_run_id`

计划和 API 字段可以面向前端保留 `case_skill_run_id` 这个名字，但后端 SQL 只应读 `qc_run`，不应把 `qc_run / case_skill_run` 当成两张表处理。

### 4.2 `retrieval_chunks` 的 schema 与 scope

`retrieval_chunks` 不属于 `database_pg.py` 主 schema 表定义。

实现要求：

- 使用 `app.retrieval.pg_fts.get_retrieval_chunks_table()` 获取 schema-qualified 表名。
- 不直接写死 `retrieval_chunks`。
- case chunks 查询必须带 `WHERE source_scope = 'case'`。
- KB chunks 查询必须带 `WHERE source_scope = 'kb'`。

### 4.3 KB 证据有两条路径

证据跳转不能只考虑病例原文。

病例证据可能来自：

- `pdf_page`
- `chart_section`
- `retrieval_chunks(source_scope='case')`

KB 证据可能来自：

- `kb_chunks`
- `retrieval_chunks(source_scope='kb')`

Phase 3 的 evidence 定位必须同时支持 case 与 KB 两类来源。

### 4.4 `case_structured_facts` 是 case-scoped，会被后续 run 覆盖

事实：

- `case_structured_facts` 主键只有 `case_id`。
- `source_run_id` 只是记录最后一次写入来源，不保留历史版本。
- 同一 case 再跑一次后，`patient_facts_json` / `clinical_facts_json` 会被后续 run 覆盖。

Phase 1 不改 schema，因此 UI 必须承认这个事实：

- 结构化事实 tab 文案为“该病例当前结构化事实”。
- 显示 `source_run_id`。
- 如果 `source_run_id != 当前 run_id`，必须显示警告：`这些结构化事实来自后续/其他 run，不保证等同于当前 run 执行时使用的事实`。
- 不允许在 API 或 UI 中把 `case_structured_facts` 标成“本次 run 的事实快照”。

如果未来要做到严格 run-scoped 历史，需要另开 schema 计划，例如 `(case_id, source_run_id)` 历史表；不属于 Phase 1-3。

### 4.5 `case_document_sections` 是 `(case_id, section_schema_hash)` 多行缓存

事实：

- 同一 case 可能因为不同 skill / section schema 产生多条 `case_document_sections`。
- 仅按 `case_id` 取一条会选错。

Phase 1 选择规则：

1. 以 `review_runs.run_id` 为 root 找到当前 run。
2. 找到当前 run 的 selected skill/version，并从 skill authoring bundle 计算 `section_schema_hash`。
3. 查询 `case_document_sections WHERE case_id = run.case_id AND section_schema_hash = 当前 hash AND source_run_id = 当前 run_id`。
4. 如果找不到，显示“本 run 未生成 sections 或 sections 已由其他 run/cache 生成”，并列出同 case 下其他 ready rows 的 `section_schema_hash/source_run_id/updated_at` 作为诊断信息。

不得无提示地 fallback 到其他 `source_run_id` 的 ready cache，否则 run-scoped inspector 会撒谎。

### 4.6 `qc_run` 没有 `case_id`，API 必须以 `review_runs` 为 root

事实：

- `qc_run` 只有 `review_run_id`，没有 `case_id`。
- case 信息必须通过 `qc_run.review_run_id -> review_runs.run_id -> review_runs.case_id` 获得。

Run-scoped API 的 root 必须是 `review_runs`，再展开 `qc_run`、files、findings、evidence。

### 4.7 `pdf_page` 有 raw/OCR 双文本列

事实：

- `pdf_page.raw_text`：PDF 嵌入文本 / 常规文本层。
- `pdf_page.ocr_text`：OCR 兜底文本。
- `pdf_page.text_source`：当前写入来源。
- 两列理论上可以同时存在。

页面解析 tab 展示规则：

- 默认根据 `text_source` 展示对应主文本。
- 同时显示 `raw_text_len` / `ocr_text_len`。
- 高级模式允许同屏对比 `raw_text` 与 `ocr_text`，用于检查 OCR 错字、截断、文本层污染。
- 不能只固定读一列。

### 4.8 PHI 访问审计已有完整链路

不要新造 PHI 访问审计。

事实：

- 表：`review_document_access_log`
- 写入函数：`app.services.review_evidence_preview_service.record_review_document_access()`
- 查询函数：`app.services.audit_service.list_review_document_access_audits()`
- 现有 evidence preview / document source endpoint 已经调用该函数，并记录 `run_id/user_id/source_kind/source_id/source_chunk_id/page_no/access_type/client_ip/user_agent`。

Phase 1 要求：

- 所有 PHI-bearing read 都走 `record_review_document_access()`。
- 必须扩展并测试 `access_type`，而不是写 `review_run_events` 代替。
- 非 PHI summary 可以不记 raw access，但打开 raw OCR、raw section、full facts、trace download 必须记。

建议新增 access_type：

- `case_processing_summary`
- `page_text`
- `page_text_compare`
- `section_inspect`
- `structured_facts_full`
- `case_chunk_inspect`
- `audit_trace_download`

### 4.9 证据文档源已有预览 / meta endpoint

不要重新发明 evidence 文档源定位。

现有 endpoint：

- `GET /api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/meta`
- `GET /api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/download`
- `GET /api/v1/skill-runs/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview`
- 老路径 `/api/v1/reviews/{run_id}/...` 也有兼容实现。

Phase 3 真实范围：

- 前端 evidence 联动复用现有 KB preview 与 document source meta/download。
- 只补缺失的 case-side preview 能力，例如 `case-section-preview` 或在现有 `document-sources/case/...` 上补 page/section/chunk 定位信息。
- 不再设计一套独立 KB 证据预览协议。

### 4.10 Phase 1 查询路径需要补索引

当前计划会新增这些高频查询：

- 按 `source_file_id` 查 `chart_document`
- 按 `source_run_id` 查 `case_document_sections`
- 按 `source_run_id` 查 `case_structured_facts`

现有 schema 缺少对应索引。Phase 1 后端任务必须包含：

- `idx_chart_document_source_file(source_file_id)`
- `idx_case_doc_sections_source_run(source_run_id)`
- `idx_case_structured_facts_source_run(source_run_id)`

生产已有库使用显式迁移；大表索引优先考虑 `CREATE INDEX CONCURRENTLY`。

### 4.11 Inspector 必须支持 run 运行中状态

用户经常会在 run `queued/running` 时打开详情页。

各 tab 必须定义 partial state：

- 页面解析：`source_file` 已有、`pdf_page` 未写完时显示“解析中”。
- 文书分段：`section_status='pending'` 显示“分段中”。
- 结构化事实：`structured_status='pending'` 显示“抽取中”。
- findings/evidence：run 未 finalize 时显示“评审中”。
- audit：没有 `audit_runs` 时显示“审计尚未生成”。

Phase 1 默认只提供手动刷新，不做 SSE 增量刷新或自动 polling。

### 4.12 `pdf_page` 唯一键会影响 Phase 4 缓存写策略

事实：

- `pdf_page` 唯一键是 `(source_file_id, page_number)`。

Phase 4b 启用“缓存命中成为正式解析路径”前必须决定：

- `ON CONFLICT DO UPDATE`：覆盖旧 parser 输出。
- `ON CONFLICT DO NOTHING`：保留旧 parser 输出。
- 或调整 schema 把 parser/version 纳入缓存键。

这个决策会影响审计可追溯性，不能在实现时临时拍脑袋。

### 4.13 非 chart_qc skill 必须兼容

Inspector 挂在 `/skill-runs/{run_id}`，不是只给 `chart_qc` 使用。

适用性规则：

- `页面解析`：适用于所有 case skill，只要有关联病例文件。
- `文书分段`：适用于有 section schema / document sections 的 run；无 schema 时显示“不适用”。
- `结构化事实`：适用于产生 `case_structured_facts` 的 case run；没有则显示 pending/failed/not_available。
- `证据与质控输出`：适用于所有有 `findings/evidence_links` 的 run。
- `Chart Assets` / `qc_projection`：仅 `capability_type='chart_qc'` 或存在 chart assets/projection 数据时显示。
- `KB evidence`：仅存在 KB evidence 时显示。

非 chart_qc skill 不应看到一排空的 chart_qc 专属 tab。

### 4.14 取消态、删除态与 snapshot fallback

Run 可能被取消，skill / skill_version 也可能在之后被删除。

Phase 1 行为：

- `review_runs.status='cancelled'` 或 `cancel_requested_at IS NOT NULL`：Inspector 可打开，显示“已取消，以下为已生成的部分数据”。
- 部分写入的数据按 tab 展示 partial state；缺失的下游结果不是 error。
- skill / skill_version 找不到时，不阻断页面；优先使用 `review_runs.skill_snapshot_json` / selected skill snapshot 展示名称、版本和 capability。
- 如果 snapshot 也缺失，显示“Skill 已删除，运行数据仍可查看”。

### 4.15 空态 / 异常态必须按 tab 定义

Phase 1 不接受“summary count=0”这种含混空态。

每个 tab 至少区分：

- `not_started`：上游还没产出。
- `pending`：上游正在处理。
- `ready_empty`：处理成功但结果为空。
- `ready`：有可展示数据。
- `failed`：处理失败，展示 `error_text` / 事件信息。
- `not_applicable`：该 skill/capability 不适用。

典型文案：

- 页面解析：`source_file` 未建 -> “文件尚未进入解析阶段”；`pdf_page` 为空但 run 已终止 -> “本次运行未产生页级缓存”。
- 检索切块：无 `source_scope='case'` chunks -> “本次运行未生成病例检索切块”。
- 结构化事实：`structured_status='failed'` -> 展示 `error_text`。
- 文书分段：schema hash 不匹配 -> “本 run/schema 未生成文书分段”。
- Chart Assets：非 chart_qc -> 隐藏或显示“不适用于当前 skill”。
- 证据：blocked / insufficient finding 无 evidence -> 展示阻断原因，不当作加载失败。
- 审计：无 `audit_runs` -> “审计尚未生成”。

## 5. 产品入口设计

### 5.1 第一入口：Skill Run 详情页

位置：

- `/skill-runs/{run_id}`

新增入口：

- 当前 `frontend/src/components/skill-run/SkillRunDetailPage.tsx` 没有 tabs 容器；Phase 1 不是简单增加一个 tab，而是先重构出 `Tabs` 骨架。
- `SkillRunDetailPage` 实际只是拉取 unified detail 后渲染 `ReviewDetailPageView` 的薄壳；真正要改 tabs 骨架的是 `frontend/src/components/review-detail/ReviewDetailPageView.tsx`。
- 现有 run 概览、finding/evidence、事件/状态等内容要被收编到默认 tab（例如 `运行结果`）。
- 新增 `病历拆解` tab / button 后进入 run-scoped inspector。

legacy 路由处理：

- 现存 `/reviews/[runId]` 是 legacy review detail。
- Phase 1 必须在 legacy 页提供跳转到 canonical `/skill-runs/{run_id}?tab=case-processing` 的入口，或确认 legacy 页已 sunset 并会重定向。
- 不允许出现“新 run detail 有病历拆解，老 review 链接看不到入口”的状态。

### 5.2 第二入口：资料库文件详情页

位置：

- 资料库文件列表 -> 文件详情。

第一版只做轻入口：

- 文件级处理摘要。
- 关联病例 / 关联运行列表。
- 点击某个 run 跳转到 `/skill-runs/{run_id}?tab=case-processing`。

资料库入口不应把多个 case/run 的处理结果强行合并成一个“文件拆解结果”。

## 6. 数据范围

### 6.1 文件层数据

来源：

- `files`
- `source_file`
- `pdf_page`

展示：

- 文件名、大小、sha256、上传时间、存储状态。
- 原 PDF 预览 / 下载。
- 每页解析文本，包含 `text_source`、页码、`raw_text_len`、`ocr_text_len`、默认主文本。
- 高级模式对比 `raw_text` 与 `ocr_text`。

注意：

- `pdf_page` 是 `source_file` 级页缓存。
- 老数据可能为空，需要显示“此 run 产生于页级缓存落库前”。

### 6.2 Case 层数据

来源：

- `review_cases`
- `review_case_files`
- `case_structured_facts`
- `case_document_sections`
- `retrieval_chunks`（通过 `get_retrieval_chunks_table()`，且 `source_scope='case'`）

展示：

- case 信息、case_version。
- 当前病例结构化事实：患者事实、诊断、用药、检查、生命体征、病程事件。
- 结构化事实必须显示 `source_run_id`，并在不等于当前 run 时提示“非本次 run 快照”。
- 本 run 生成的文书分段 summary 与 section 列表。
- case chunks 列表，支持页码 / 文本搜索。

注意：

- `case_structured_facts` 当前按 `case_id` 缓存，会被同 case 后续 run 覆盖。
- `case_document_sections` 当前按 `case_id + section_schema_hash` 缓存，Phase 1 必须优先 `source_run_id = 当前 run_id`。
- `retrieval_chunks` 当前按 `case_id/case_version/run_id` 写入或 upsert。

### 6.3 Skill / Run 层数据

来源：

- `review_runs`
- `qc_run`
- 兼容视图：`case_skill_run`（只作为老代码兼容，不作为本功能主查询目标）
- `findings`
- `evidence_links`
- `qc_finding`
- `qc_evidence`
- `qc_finding_targets`
- `qc_projection_manifest`
- `audit_runs`
- `review_run_events`

展示：

- execution_path：`v1` / `v2_declarative`
- skill、version、capability、status。
- findings 与 evidence 对照。
- chart_qc 结构化投影。
- audit hash、warnings、耗时、关键 trace summary。

## 7. 后端 API 设计

### 7.0 与现有 `/case-skill-runs` API 的职责边界

现有接口继续保留为 skill run attempt/status/retry 的 source of truth：

- `GET /api/v1/skill-runs/{run_id}/case-skill-runs`
- `POST /api/v1/skill-runs/{run_id}/case-skill-runs/{case_skill_run_id}/retry`
- 兼容老路径：`GET /api/v1/reviews/{run_id}/case-skill-runs`

新增 `case-processing/*` 只服务 inspector：

- 页级解析、raw/OCR 对比。
- 文书分段。
- 结构化事实。
- chunk 检索视图。
- evidence 定位。
- chart assets / projection。
- audit summary。

不把 retry、attempt 状态机、case-skill-run 列表的 source of truth 复制到 inspector API。

曾考虑给 `/case-skill-runs` 增加 `?include=processing`，但这会把 PHI 大字段和运行状态接口绑在一起，不适合懒加载与权限分级。因此 Phase 1 采用独立 inspector API，并在 summary 中只引用 `qc_run_id/case_skill_run_id`。

### 7.1 Run-scoped summary endpoint

新增：

```http
GET /api/v1/skill-runs/{run_id}/case-processing/summary
```

职责：

- 只返回 metadata、counts、各 tab 状态摘要。
- 不返回完整 `sections_json`、`patient_facts_json`、`trace_json`、大量 chunks。
- 以 `review_runs` 为 root 查询当前 run，再通过 `review_runs.run_id -> qc_run.review_run_id` 展开 skill run 数据。
- 不从 `qc_run` 反推 case，因为 `qc_run` 没有 `case_id`。
- `structured_facts` 必须返回 `source_run_id` 与 `is_current_run_source`。
- `document_sections` 必须返回当前 run/schema 是否命中；没命中时只返回诊断摘要，不静默 fallback。

返回结构建议：

```json
{
  "run": {},
  "case": {},
  "files": [],
  "tabs": {
    "files": {"status": "ready", "count": 1},
    "pages": {"status": "ready", "count": 24},
    "chunks": {"status": "ready", "count": 99},
    "structured_facts": {
      "status": "ready",
      "source_run_id": "ac5c1051-17e5-4a55-88ad-176225caceda",
      "is_current_run_source": true
    },
    "document_sections": {
      "status": "ready",
      "count": 28,
      "section_schema_hash": "98a3689c119c6aa9",
      "source_run_id": "ac5c1051-17e5-4a55-88ad-176225caceda"
    },
    "chart_assets": {"status": "ready", "documents": 28, "sections": 28},
    "evidence": {"status": "ready", "findings": 13, "evidence_links": 25},
    "audit": {"status": "ready", "events": 4, "warnings": 2}
  },
  "refresh": {
    "mode": "manual",
    "run_status": "success",
    "is_terminal": true
  }
}
```

### 7.2 Run-scoped tab endpoints

新增分页 / 懒加载 endpoints：

```http
GET /api/v1/skill-runs/{run_id}/case-processing/files
GET /api/v1/skill-runs/{run_id}/case-processing/pages?file_id=&page=&q=&compare_raw_ocr=
GET /api/v1/skill-runs/{run_id}/case-processing/chunks?page=&q=
GET /api/v1/skill-runs/{run_id}/case-processing/structured-facts?mode=summary|full
GET /api/v1/skill-runs/{run_id}/case-processing/document-sections?section_type=&page=&q=
GET /api/v1/skill-runs/{run_id}/case-processing/chart-assets?kind=document|section|subtype_audit
GET /api/v1/skill-runs/{run_id}/case-processing/evidence?finding_id=&source_scope=
GET /api/v1/skill-runs/{run_id}/case-processing/audit?mode=summary|download
```

约束：

- `pages`、`chunks`、`document-sections` 必须分页。
- `pages` 默认按 `text_source` 返回主文本；`compare_raw_ocr=true` 才返回 raw/OCR 双文本。
- `structured-facts?mode=summary` 默认只返回摘要和字段计数。
- `structured-facts?mode=full` 需要更高权限，并必须返回 `source_run_id` / `is_current_run_source`。
- `document-sections` 只返回当前 run/schema 命中的 row；没命中时返回空列表 + diagnostic rows summary。
- `evidence` 只返回 finding/evidence 关系、证据类型、preview URL / source ids；PHI 文档正文继续走现有 preview/download endpoint。
- `audit?mode=summary` 默认不返回完整 LLM I/O。
- 完整 trace JSON 只通过 download endpoint 返回。

### 7.3 File-scoped endpoints

新增：

```http
GET /api/v1/files/{file_id}/processing
GET /api/v1/files/{file_id}/usages
```

职责分工：

- `/files/{file_id}/processing`：只返回文件级处理结果，如 `files`、`source_file`、`pdf_page`、与该 source_file 直接相关的 `chart_document/chart_section` summary。
- `/files/{file_id}/usages`：返回关联 case/run 列表，包括 `review_case_files`、`review_runs`、`qc_run`。

避免使用 `/files/{file_id}/processing/runs`，因为它会和 processing 响应中的 runs 字段职责重叠。

### 7.4 复用现有 evidence preview / document source endpoints

Inspector 不新增 KB 预览协议。

复用：

```http
GET /api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/meta
GET /api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/download
GET /api/v1/skill-runs/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview
```

Phase 3 仅补 case-side 缺口：

- 若现有 `document-sources/case/...` 已能满足定位页 / 下载原文件，则直接复用。
- 如果需要定位 `chart_section` / `retrieval_chunk(source_scope='case')` 的高亮片段，再新增窄接口，例如 `GET /api/v1/skill-runs/{run_id}/evidence-links/{evidence_id}/case-source-preview`。
- 新接口仍必须调用 `record_review_document_access()`。

## 8. 前端 UI 设计

### 8.0 前置任务：`ReviewDetailPageView` tabs 容器重构

当前 `frontend/src/components/skill-run/SkillRunDetailPage.tsx` 没有现成 tabs 容器，而且它只是 `ReviewDetailPageView` 的薄壳。

Phase 1 必须先做页面结构重构：

- 在 `frontend/src/components/review-detail/ReviewDetailPageView.tsx` 中引入 tabs 骨架。
- 引入现有设计系统里的 Tabs 组件。
- 把当前 run 概览、finding/evidence、状态事件等内容迁入默认 tab，例如 `运行结果`。
- 新增 `病历拆解` tab，挂载 `CaseProcessingInspector`。
- 支持 `?tab=case-processing` 直接打开拆解 tab。
- legacy `/reviews/[runId]` 入口跳转时也带上该 query。
- 重构期间不能改变现有 finding 展示、retry、execution_path 显示和状态提示行为。

因此 Phase 1 工时要按“`ReviewDetailPageView` tabs 骨架重构 + 4 个 inspector tabs”估算，不是单纯新增一个按钮。

### 8.1 Phase 1 tabs

Phase 1 只做 4 个核心 tabs：

1. `页面解析`
2. `文书分段`
3. `结构化事实`
4. `证据与质控输出`

目标是先解决用户排查“这次质控为什么这样”的核心路径。

### 8.2 Phase 2 tabs

Phase 2 补齐：

1. `原始文件`
2. `检索切块`
3. `Chart Assets`

同时增加资料库文件详情入口和 `/files/{file_id}/usages`。

Capability 适用性：

- `Chart Assets` 仅 chart_qc 或存在 chart assets 数据时显示。
- `检索切块` 对所有 case skill 可用，但无 case chunks 时显示明确空态。
- `原始文件` 对所有有病例附件的 run 可用。

### 8.3 Phase 3 tabs

Phase 3 增强：

1. `审计轨迹`
2. evidence 联动高亮
3. KB evidence 跳转

### 8.4 组件建议

新增组件：

- `CaseProcessingInspector`
- `CaseProcessingSummary`
- `ParsedPagesTab`
- `DocumentSectionsTab`
- `StructuredFactsTab`
- `EvidenceTraceTab`
- `RetrievalChunksTab`
- `ChartAssetsTab`
- `AuditTraceTab`

交互要求：

- 表格优先，不直接堆 JSON。
- 每个 tab 顶部显示 summary：数量、状态、缺失项、最后更新时间。
- 支持搜索、页码过滤、文书类型过滤。
- 每条 finding 可以反查 evidence source，并跳到对应页 / section / chunk。

组件边界：

- `CaseProcessingInspector` 挂载在 `ReviewDetailPageView` 的 `病历拆解` tab 内。
- 不新建与 `ReviewDetailPageView` 平级的第二套 run detail 页面。
- evidence source meta / preview 尽量复用现有前端 API client：`getDocumentSourceMeta`、`downloadDocumentSource`、`getKbChunkPreview`。

### 8.5 URL state 协议

Phase 1 必须支持可分享、可刷新不丢上下文的 URL state。

建议：

- `?tab=case-processing`
- `?processingTab=pages&page=12&q=肝功`
- `?processingTab=sections&sectionType=progress_note&q=抗凝`
- `?processingTab=evidence&finding=fnd_xxx&evidence=ev_xxx`
- `?processingTab=chunks&page=2&q=肌酐`

从 finding 详情点击 evidence 时，应跳转到对应 URL 并定位到 evidence row；刷新页面后保持定位。

### 8.6 运行中状态与刷新策略

Phase 1 默认不做 SSE 增量刷新，也不做自动 polling。

UI 行为：

- summary 顶部显示 run 当前状态。
- 非终态 run 显示“数据仍在生成，点击刷新查看最新结果”。
- 每个 tab 显示自己的 partial-state 文案，不以空表格代替。
- 提供手动刷新按钮，复用页面现有 refresh 行为。

SSE / polling / 自动局部刷新放到 Phase 5+，避免 Phase 1 把后端打成频繁查询。

## 9. PHI 权限与访问审计

Inspector 会集中展示整本病历 OCR 全文、患者事实和文书全文，PHI 暴露面显著大于普通 finding 卡片。

Phase 1 必须实现：

- run/file 权限复用现有访问控制。
- raw PHI 视图额外加 owner 防护：当 case/file owner 为 `default`、`system`、`legacy_default` 时，除 admin 外拒绝打开 raw OCR、raw section text、完整 structured facts、完整 trace JSON。
- 开发态 `AUTH_DEBUG_MODE` 产生的 default owner 不能自动等价于 PHI 访问授权。
- raw OCR、raw section text、完整 structured facts、完整 trace JSON 按角色分级。
- 普通 reviewer 默认看 summary 与 evidence 片段。
- admin / privileged reviewer 才能打开 raw 全文和完整 JSON。
- 每次打开 inspector 记录访问审计。

访问审计要求：

- 复用 `review_document_access_log`。
- 复用 `record_review_document_access()`，必要时扩展 `access_type` 的类型标注与测试。
- 不用 `review_run_events` 代替 PHI access log。
- 不写 `audit_runs`，因为 `audit_runs` 是工作流执行审计，不是用户访问审计。
- API 必须传入 `client_ip` 与 `User-Agent`。

Phase 1 access_type 建议：

- summary / metadata：`case_processing_summary`
- 页级正文：`page_text`
- raw/OCR 对比：`page_text_compare`
- 文书段正文：`section_inspect`
- 结构化事实 full JSON：`structured_facts_full`
- case chunk 正文：`case_chunk_inspect`
- 完整 trace 下载：`audit_trace_download`

## 10. 缓存与复用策略

### 10.1 当前状态

当前系统已有部分缓存 / upsert：

- `files.file_sha256` 支持上传去重。
- `case_document_sections` 可以复用 ready 缓存。
- `case_structured_facts` 会保存结构化结果，但当前更多是写缓存，不是强读缓存。
- `retrieval_chunks` 按稳定 chunk_id upsert。
- `source_file/chart_document/chart_section` 按稳定 key upsert。
- `pdf_page` 在新修复后会写入页级缓存。

### 10.2 当前不足

同一个 PDF 再上传 / 再运行还不能完全免处理。

原因：

- 如果生成新的 case_id，很多缓存仍按 case 存。
- `parse_pdf` 当前没有优先读 `pdf_page` 缓存。
- `case_structured_facts` 没有以 file hash 为中心的复用策略。
- `case_document_sections` 的缓存键包含 `case_id`，不是纯 file hash。

### 10.3 Phase 4+ 长期目标

Phase 4+ 才评估文件级处理缓存。

方向：

- 以 `file_sha256` / `source_file_id` 为核心。
- 缓存页级解析、基础文书切分、文档类型识别。
- case 层保存引用、case_version、skill-specific section schema 结果。

本计划 Phase 1-3 不新增大规模 file-level cache schema。具体表设计另开计划，避免和当前查看器范围混在一起。

## 10.4 历史数据兼容不纳入本计划

本计划不做老 run 数据补齐，也不维护“每张表的数据起始日期 / 起始 skill_version”矩阵。

边界：

- 对历史 run / 缺失表数据，只做诚实空态和诊断提示。
- 不回填 `pdf_page`、`chart_document/chart_section`、`case_document_sections`、`case_structured_facts`、`qc_finding` 等历史数据。
- Golden run 验收只针对指定 run 与新实现后的可复现 run。

## 11. 分阶段实施

### Phase 1：Run 详情页核心只读查看器

目标：

- `/skill-runs/{run_id}` 可以查看本次运行对应的核心病历拆解。

后端：

- 新增 summary endpoint。
- 新增 4 个核心 tab endpoint：`pages`、`document-sections`、`structured-facts`、`evidence`。
- 所有大集合分页 / 懒加载。
- 权限分级与访问审计落地，并复用 `record_review_document_access()` / `review_document_access_log`。
- 补索引：`chart_document.source_file_id`、`case_document_sections.source_run_id`、`case_structured_facts.source_run_id`。
- 定义 queued/running/partial 数据状态的返回结构。
- 定义 cancelled、skill deleted、not_applicable、failed 空态。
- legacy `/reviews/[runId]` 增加跳转入口或确认重定向。

前端：

- 先重构 `ReviewDetailPageView` 为 tabs 容器。
- 将现有 run 结果迁入默认 `运行结果` tab。
- 新增 `病历拆解` tab。
- 实现 Phase 1 的 4 个 tabs。
- 实现 URL state：`tab/processingTab/page/q/finding/evidence`。
- Phase 1 仅支持手动刷新，不接 SSE / polling。

验收：

- Golden run 能看到页级文本、文书分段、结构化事实、findings/evidence。
- 结构化事实 tab 显示 `source_run_id`；当不是当前 run 时明确提示。
- 文书分段只展示当前 run/schema 命中的 sections；没命中时展示诊断信息，不偷偷显示其他 run 的缓存。
- 当前 run 缺 `pdf_page` 时页面给出明确提示。
- 普通角色无法直接打开 raw 全文。
- `default/system/legacy_default` owner 的 raw PHI 视图对非 admin 拒绝。
- 打开 raw PHI / full JSON / trace download 会写 `review_document_access_log`。
- run `running` 时各 tab 显示“解析中 / 分段中 / 抽取中 / 评审中”，不是空白页。
- run `cancelled` 时显示“已取消，部分数据可见”。
- 非 chart_qc skill 不显示 chart_qc 专属 tab。
- skill 已删除时仍可通过 snapshot 显示 run 数据。
- 刷新页面后 URL 中的 tab、页码、搜索词、finding/evidence 定位不丢失。

### Phase 2：资料库文件详情入口 + 补齐 run tabs

目标：

- 文件详情页可以查看文件级处理结果和关联运行。
- Run detail 补齐原始文件、检索切块、Chart Assets tabs。

后端：

- 新增 `/files/{file_id}/processing`。
- 新增 `/files/{file_id}/usages`。
- 新增 run-scoped `files`、`chunks`、`chart-assets` endpoints。

前端：

- 资料库文件详情新增 `病历拆解` tab。
- 首屏显示文件级页解析 summary + 关联病例/运行列表。
- 点击 run 跳转到 run-scoped inspector。

验收：

- 从资料库文件列表能进入某个 PDF 的处理摘要。
- 能看到关联 case/run。
- 能跳回某次 skill run 的完整拆解视图。

### Phase 3：证据联动、高亮与审计轨迹

目标：

- finding / evidence / page / section / chunk 可以互相跳转。
- 支持病例证据与 KB 证据。
- 审计轨迹可读但不默认加载完整 LLM I/O。

功能：

- 点击 finding -> 展开证据。
- 点击 case evidence -> 复用 `document-sources/case/.../meta|download`，必要时补一个窄的 case-side preview endpoint 定位 `pdf_page` / `chart_section` / `retrieval_chunks(source_scope='case')`。
- 点击 KB evidence -> 复用现有 `evidence-links/{evidence_id}/kb-chunk-preview` 与 `document-sources/kb/.../meta|download`。
- quote_text 高亮。
- audit tab 默认只展示 hash、step 列表、耗时、warnings。
- 完整 trace JSON 通过下载按钮获取。

验收：

- 每条已锚定 finding 都能追踪到病例原文或 KB 证据。
- 无证据 / blocked finding 显示阻断原因。
- audit tab 不会在首屏拉取 >1MB trace。

### Phase 4a：文件级解析缓存只读对照

目标：

- 先验证 `source_file/pdf_page` 缓存是否能可靠代表重新解析结果。
- 不改变工作流正式解析路径。

改造方向：

- 在开关控制下，对同一文件同时记录“缓存页文本 summary”与“本次真实 parse summary”的差异。
- diff 维度包括页数、字符数、text_source、parser_version、parse_strategy、每页 hash。
- UI / audit summary 可以看到 cache 对照结果，但 workflow 仍以真实 parse 输出为准。

验收：

- 同文件重复运行时，能判断 cache 是否与本次 parse 等价。
- 不因 cache 对照影响 findings、evidence、report。

### Phase 4b：缓存命中成为正式解析路径

目标：

- 在 4a 证明稳定后，再允许 parse 节点命中缓存并跳过真实解析。

这是 workflow/audit 语义变更，不是单纯性能优化。

必须补齐：

- feature flag，默认关闭。
- cache key 至少包含 `file_sha256`、`parse_strategy`、`parser_version`、`text_source`。
- `pdf_page` 写入必须显式决定 `ON CONFLICT (source_file_id, page_number)` 行为，不能依赖默认异常。
- audit 记录 `parse_cache_hit=true/false`、cache 来源、parser/strategy、source_file_id。
- 切换 `mineru/pymupdf/vlm_ocr/docling` 或 parser version 后旧 cache 失效。
- UI 明确显示“本次 run 使用缓存解析结果”。

验收：

- 同文件重复运行时 parse 时间明显下降。
- 缓存命中可在 UI / audit summary 中看到。
- audit 能解释本次 run 的 parsed_text 来自缓存而不是重新解析。

## 12. 风险与边界

### 12.1 大 JSON 展示风险

大字段包括：

- `case_document_sections.sections_json`
- `case_structured_facts.patient_facts_json`
- `review_runs.trace_json`
- `audit_runs` 中可能包含的 trace payload

按 golden run 规模粗估，如果单 hub 直接返回所有集合，响应可能达到数百 KB 到 2MB+：

- 24 页 raw/OCR 文本：约 36KB+
- 99 个 chunks：约 79KB+
- 28 个 chart sections：约 56KB+
- findings/evidence/projection：约 45KB+
- `audit_runs.retrieval_trace_json` / `review_runs.trace_json`：10KB 到 1MB+ 不等

策略：

- summary endpoint 不返回完整大 JSON。
- summary endpoint 目标 < 20KB。
- tab endpoint 默认响应目标 < 200KB。
- 大字段按 tab 懒加载。
- `pages/chunks/document-sections/chart-assets/evidence` 必须分页，默认 page_size 不超过 20-50。
- 原始 JSON 放高级模式。
- 完整 trace 走下载按钮。

### 12.2 用户误解风险

资料库文件不等于知识库文档。

策略：

- UI 文案使用“病例附件 / 处理结果”。
- KB 文档仍显示“知识库索引状态”。

### 12.3 多 case / 多 run 混淆

同一文件可能被多个病例使用。

策略：

- file-scoped 页面只展示文件级数据。
- case/run 层数据必须要求用户选择具体 run。

### 12.4 隐私与权限

不允许把完整病历 raw text 当普通 debug 信息直接暴露。

策略：

- API 层按角色裁剪字段。
- raw access 单独记日志。
- 下载完整 JSON 也必须记日志。

### 12.5 Run-scoped 数据与 case-scoped 缓存不一致

`case_structured_facts` 是 case-scoped 单行缓存，会被同 case 后续 run 覆盖。

策略：

- UI 明确标注“当前病例结构化事实”。
- 显示来源 `source_run_id`。
- 来源不是当前 run 时强提示，不参与 golden run 的“本次事实快照”等价判断。

### 12.6 Phase 4 缓存命中改变审计语义

parse cache 命中会改变 `parse_pdf` 节点的含义。

策略：

- Phase 4a 只做只读对照，不改变 workflow 输出。
- Phase 4b 才允许正式命中缓存。
- 4b 必须带 feature flag、cache key、audit 字段和 UI 提示。

### 12.7 重复造轮子风险

仓库已有 evidence preview / document source / PHI access audit 链路。

策略：

- 新 inspector endpoint 只负责“病历拆解视图聚合与分页”。
- 文档源 meta/download 复用已有 endpoint。
- KB chunk preview 复用已有 endpoint。
- PHI access log 复用 `record_review_document_access()`。

### 12.8 运行中打开的生命周期风险

运行未结束时数据天然不完整。

策略：

- 每个 tab 有明确 partial-state 文案。
- Phase 1 使用手动刷新。
- SSE / polling 留到 Phase 5+。

### 12.9 URL 状态缺失风险

Inspector 如果不能深链，finding -> evidence 定位和用户协作会很难用。

策略：

- Phase 1 URL 保存 tab、内部 tab、页码、搜索词、finding/evidence anchor。
- 刷新页面后保持定位。

### 12.10 跨 run 对比不做但需声明边界

同一 case 多次运行结果不同，是高价值 debug 场景。

Phase 1-3 只做单 run inspector，不做双 run diff。

后续可另开计划：

- 同 case 两个 run 的 facts diff。
- sections diff。
- findings/evidence diff。
- parse/cache diff。

本计划里只在 file-scoped `/files/{file_id}/usages` 中提供关联 run 列表与跳转，不承担跨 run 对比。

## 13. 不做项

Phase 1-3 不做：

- 编辑拆解结果。
- 人工修正 OCR 后回写。
- 自动重跑缓存。
- 新增大规模 file-level cache schema。
- 把病例附件自动变成 KB 文档。
- 历史 run 数据补齐。
- 老数据起始日期 / 起始 skill_version 矩阵。
- 跨 run 对比视图。

## 14. 测试策略

Phase 1 不允许只靠手工验收。

### 14.1 后端测试

至少新增 3 个 integration tests：

1. finalized run：golden run 或 fixture run 能返回 summary、pages、document-sections、structured-facts、evidence，且分页与权限裁剪正确。
2. running run：queued/running 状态下各 tab 返回 partial state，不抛 500，不把空数据误判为 ready。
3. 缺页级缓存 / 缺下游表数据：返回明确 empty/not_available 状态，不要求历史数据回填。

补充 unit tests：

- `record_review_document_access()` 被 PHI-bearing endpoint 调用，access_type 正确。
- 非 chart_qc skill 隐藏 chart_qc 专属 tab。
- skill/version 删除时使用 snapshot fallback。
- `document-sections` 只选当前 run/schema，不 fallback 到其他 run。
- `structured-facts` source_run_id 不等于当前 run 时返回 warning。

### 14.2 前端测试

至少覆盖：

- `ReviewDetailPageView` tabs 重构后原有运行结果页仍正常显示。
- `CaseProcessingInspector` summary ready/loading/error 三态。
- `页面解析` tab 的 ready / pending / empty / error。
- `文书分段` tab 的 ready / schema mismatch / failed。
- `结构化事实` tab 的 source_run warning / full access denied。
- `证据与质控输出` tab 的 blocked finding / anchored evidence / KB preview link。
- 非 chart_qc run 不显示 Chart Assets / qc projection tab。
- URL state 刷新后保留 tab、页码、搜索词、finding/evidence anchor。

### 14.3 E2E 验收

至少 1 条 e2e：

1. 上传 PDF。
2. 创建并运行 `病历质控new2`。
3. 打开 `/skill-runs/{run_id}?tab=case-processing`。
4. 验证页面解析、文书分段、结构化事实、证据与质控输出四个核心 tab。
5. 点击 evidence，能打开对应文档源 meta / preview，并写入 `review_document_access_log`。

### 14.4 回归测试

必须保证：

- 原 `ReviewDetailPageView` findings/evidence 展示不回归。
- retry / execution_path / status badge 不回归。
- legacy `/reviews/{run_id}` 跳转策略不回归。
- 现有 `kb-chunk-preview`、`document-sources/*/meta|download` 测试继续通过。

## 15. 可观测性

Phase 1 新 API 必须有基础观测。

日志：

- endpoint、run_id、tab、page/page_size、capability_type、status、duration_ms、payload_size_bytes。
- PHI-bearing read 还必须通过 `review_document_access_log` 记录。

指标：

- `case_processing_api_duration_ms{endpoint,tab,status}`
- `case_processing_payload_bytes{endpoint,tab}`
- `case_processing_access_total{tab,access_type}`
- `case_processing_error_total{endpoint,tab,error_code}`

阈值建议：

- summary p95 < 500ms。
- tab endpoint p95 < 1500ms。
- 默认 payload < 200KB。
- 5xx 错误率 > 1% 触发告警。

Phase 1 不要求完整 tracing，但日志与指标字段必须足够定位“哪个 tab 慢 / 哪个查询失败 / 哪个 payload 过大”。

## 16. Golden Run 验收锚点

固定 golden run：

- skill：`病历质控new2`
- skill_id：`a97eaba1-5715-4e54-9018-7a6de85d059f`
- skill_version_id：`c3f69ed2-7f9c-4eb5-80f4-c6f8c99a9011`
- version_label：`new2.1-20260429000635`
- run_id：`ac5c1051-17e5-4a55-88ad-176225caceda`
- case_id：`89c62c25-e40d-4ed8-b44c-6316dda80462`
- file_id：`e64e3be2-08ef-43be-9dc6-c4f4f46add70`
- source_file_id：`sf-aeed5f66ed6bd80e0e953a6a`

当前 golden run 基线：

- PDF 页数：24
- case chunks：99
- document sections：28
- chart_document：28
- chart_section：28
- findings：13
- evidence_links：25
- audit_runs：1
- V2 execution_path：`v2_declarative`

内部一致性基线：

- findings 总数：13
- anchored findings：8
  - `finding_type='issue'`：5
  - `finding_type='needs_plan'`：2
  - `finding_type='insufficient'`：1
- `evidence_status='needs_evidence'` 且 `finding_type='insufficient'`：5
- blocked findings：0
- evidence_links 总数：25
- case evidence：15
- KB evidence：10

注意：

- 正式验收优先重跑同一 skill/case 生成新 golden run，并额外验证 `pdf_page > 0`、`qc_finding > 0`、`qc_projection_manifest(kind='primary')` 存在。
- 上方固定 run 可作为既有基线参考；若缺少新表数据，不要求为历史 run 做补齐。
- 验收不能只看 13/25 总数；必须校验 anchored/needs_evidence/blocked/evidence scope 分布，避免“数字对但全是 blocked 或证据挂错 finding”的假阳性。

## 17. 推荐下一步

先做 Phase 1。

原因：

- 最贴近用户当前问题。
- 不需要先重构资料库。
- 能马上验证 V2 runner、new2 skill、chart_qc projection、pdf_page 缓存是否完整闭环。

Phase 1 完成后，再把同一组件嵌入资料库文件详情页，形成 file-scoped 总入口。
