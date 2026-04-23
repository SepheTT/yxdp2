# 病历资产化 + 形式/内涵质控 + 可复用数据底座 —— 产品底座重构设计

> 日期：2026-04-22
> 分支：`refactor/chart-qc-v2`
> 作者身份：CTO / 架构负责人 / 医疗质控产品负责人
> 定位：本方案不是理念讨论，是工程落地蓝图。所有章节按用户 prompt 顺序 1:1 对应。
> 核心判断不再争论：checklist 保留、形式质控 checklist-first、内涵质控 semantic-first + verifier、PDF 拆解结果资产化、LLM 降权到“识别 + 候选发现 + 摘要”。

---

## 0. 术语对齐

| 术语 | 含义 | 备注 |
|---|---|---|
| source_file | 原始 PDF 病历文件 | 一份 case 可能有多份 source_file |
| chart_document | 从 PDF 拆解出的“文书实例”，如一份出院记录、一份 CT 报告 | document_type + document_subtype |
| chart_section | 文书内的段落，如“主诉”“诊疗计划” | |
| formal QC | 形式质控：签名、时效、必填项、格式 | checklist-first，可 deterministic |
| content QC | 内涵质控：诊疗思路、诊断依据、处理合理性 | semantic-first + verifier |
| cross-document QC | 跨文书一致性质控 | timeline / bundle / graph |
| Skill | 复用结构化病历的上层业务能力，如 QC、首页审核、DRG、摘要 | 目前只有 QC 在做，但底座必须预留 |
| Verifier | 规则 & 证据验证器 | finding → confirmed / needs_review / suppressed |
| ER-34 | “病理诊断报告单完整性”规则，当前误触发重灾区 | |

---

## 1. 总体架构设计

### 1.1 分层

```
┌────────────────────────────────────────────────────────────┐
│ L0  采集层 Ingestion                                       │
│     - PDF 上传 / 文件哈希 / 原文件存储                     │
│     - 触发解析 pipeline                                    │
├────────────────────────────────────────────────────────────┤
│ L1  资产化解析层 Chart Parser                              │
│     - OCR / text layer 抽取                                │
│     - 页级文本 + 可选 OCR span                             │
│     - Document splitter（heading+rule+LLM 辅助）           │
│     - Subtype router（四层 cascade，见 §7）                │
│     - Section splitter（文书内段落）                       │
│     - 输出：source_file / pdf_page / chart_document /      │
│              chart_section / document_subtype_audit        │
├────────────────────────────────────────────────────────────┤
│ L2  结构化病历数据库 Chart Repository                      │
│     - 统一读写入口 (ChartRepositoryService)                │
│     - 任何 Skill 不得直接 JOIN 底表                        │
│     - 提供稳定 API + 版本号（parser_version）              │
├────────────────────────────────────────────────────────────┤
│ L3  质控引擎层 QC Engines                                  │
│  ┌──────────────┬──────────────────┬──────────────────┐   │
│  │ Formal QC    │ Content QC       │ Cross-Doc QC     │   │
│  │ checklist-   │ semantic scout + │ timeline/bundle/ │   │
│  │ first        │ verifier         │ graph            │   │
│  └──────────────┴──────────────────┴──────────────────┘   │
├────────────────────────────────────────────────────────────┤
│ L4  Rule / Evidence Verifier                               │
│     - quote exact match                                    │
│     - rule applicability gate (含 ER-34 hard gate)         │
│     - 反证检查 / 置信度阈值 / 去重                         │
├────────────────────────────────────────────────────────────┤
│ L5  Report Compiler                                        │
│     - 合并 finding、生成三视图、pdf_viewer_link            │
├────────────────────────────────────────────────────────────┤
│ L6  UI 展示层（原文复核视图 + 管理端）                     │
└────────────────────────────────────────────────────────────┘

侧挂：
  X1  qc_rule 规则库 + rulebase_version
  X2  qc_run 运行清单 + run_manifest（git sha / dirty / prompt_version）
  X3  LLM replay adapter + trace 存档
  X4  其他 Skill（DRG / 首页 / 摘要 / 问答）—— 消费 L2
```

### 1.2 每层职责（模块级）

| 层 | 模块 (Python 包) | 职责 |
|---|---|---|
| L0 | `chart_ingestion/` | 上传接口、file_hash、原文件落地、触发 parse 任务 |
| L1 | `chart_parser/` | `pdf_reader.py` · `ocr_adapter.py` · `document_splitter.py` · `subtype_router.py` · `section_splitter.py` |
| L2 | `chart_repository/` | `service.py` (对外 API) · `models.py` (SQLAlchemy) · `migrations/` · `json_store.py` (P0 过渡) |
| L3 | `qc_formal/` `qc_semantic/` `qc_cross/` | 三条并行执行器，各自产出 candidate findings |
| L4 | `qc_verifier/` | `quote_matcher.py` · `rule_gate.py` · `er34_gate.py` · `dedup.py` · `confidence.py` |
| L5 | `qc_report/` | `compiler.py` · `pdf_link_builder.py` · `schema.py` |
| X1 | `qc_rules/` | `catalog/` (YAML) · `loader.py` · `rule_version.py` |
| X2 | `qc_runtime/` | `run_manifest.py` · `dirty_preflight.py` · `orchestrator.py` |
| X3 | `qc_regression/` | `llm_replay.py` · `fixture_loader.py` · `trace_writer.py` |

### 1.3 保留 / 降级 / 废弃

| 旧能力 | 新状态 | 处理 |
|---|---|---|
| `document_section_llm_classifier.py` subtype 判别 | **保留但降权** | 作为 subtype router 第 3 层（轻量 LLM），P0 stub `return unknown`；W1 起必须输出 positive/negative evidence，结果写 audit，不再直接决定 rule |
| `document_section_service.py` section 写入 | **改为纯函数** | 反复写 result 的编排交给 `qc_runtime/orchestrator.py`；service 只暴露 `classify_one(doc)` / `split_sections(doc)` 两个 pure 接口 |
| `deep_agent_tool_runtime_service` fission 循环 | **降级** | 只用于“探索型 Skill”，QC 主链路不再走 fission |
| P0a smart guard | **保留** | 迁移到 `qc_verifier/rule_gate.py` |
| P0b fission coverage tracking | **保留部分** | coverage summary 保留，fission 机制退出 QC 主链 |
| P1 compiler | **重写为 `qc_report/compiler.py`** | 接入三视图 + pdf_viewer_link |
| `inpatient_cn_base_v1.json` | **保留 + 拆分** | 形式规则抽到 `qc_rules/catalog/formal_*.yaml`，内涵规则摘要抽到 `qc_rules/catalog/content_*.yaml`，subtype 词表抽到 `chart_parser/vocab/` |
| `skill_run_router_service.py::create_skill_run/create_skill_run_stream` | **保留** | Skill 入口不变；QC 主链在 router 内按 skill 类型分发到 `qc_runtime/orchestrator.py`（入口 `api/v1/skill_runs.py`） |

### 1.4 为什么能同时支持形式 + 内涵 + 跨文书

- **形式质控**走 checklist × chart_document 笛卡尔，但 **applicability_scope** 过滤 + verifier evidence exact match，保证可证明覆盖。
- **内涵质控**不做全排列，先由 LLM semantic scout 产 candidate finding，再过 verifier（rule 摘要匹配 + evidence 原文命中 + 反证检查）。
- **跨文书质控**从 chart_repository 构建最小 event timeline / document bundle，再用规则模板 + LLM 对齐。
- 三条引擎共享同一个 Verifier 和 Report Compiler，保证结果结构一致、统计口径一致。

### 1.5 为什么能支持未来 Skill 复用

- L2 是**唯一消费入口**。Skill 不读 PDF 原文，不做 OCR，不做 document split。
- L2 只暴露 selector-based API：`query_documents(DocumentSelector) -> ChartContext`。新 Skill 在 orchestrator 侧的 `qc_runtime/skill_adapter.py` 声明所需 document_type / subtype / section，repository 不感知 skill 名称。
- `parser_version` + `schema_version` + `ChartContext.schema_version` 同时入库，旧 Skill 可以 pin 老版本资产，不会被新解析器推翻。

---

## 2. 数据库 / 数据模型设计

### 2.1 优先级总览

| 实体 | P0（72h 必须有） | P1（2 周内） | P2（后续） |
|---|---|---|---|
| source_file | ✅ | — | — |
| pdf_page | ✅ 基础字段 | 加 page_image_path | — |
| ocr_span | ❌（JSON 挂外） | 🟡 可选 | ✅ bbox 完整 |
| chart_document | ✅ | — | — |
| chart_section | ✅ 基础字段 | 更多 section_type | — |
| document_subtype_audit | ✅ | — | — |
| qc_rule | ✅（只上 form_qc 部分） | content_qc | cross_document_qc |
| qc_run + run_manifest | ✅ | — | — |
| qc_finding | ✅ | — | — |
| qc_evidence | ✅ 基础字段 | bbox | — |

### 2.2 表结构（PostgreSQL，psycopg 风格）

> 命名约定：所有主键 `id UUID` default `gen_random_uuid()`，时间 `created_at TIMESTAMPTZ DEFAULT now()`，软删除统一 `deleted_at`。

#### 2.2.0 全局约定（硬性规则）

1. **`source_file` 是 `files` 表的领域 overlay，不是新的文件真相源。**
   - 二进制/权限/预览/审计/去重/`review_case_files` 关联继续由现有 `backend/app/core/database_pg.py::files` + `review_evidence_preview_service.py` 收口。
   - `source_file` 只承担 "一份 PDF 作为某个 case 病历资产" 的领域身份，通过 `storage_file_id -> files.file_id` 外键指向 binary。
   - 禁止在 `source_file` 上新建 `storage_path/object_url/file_hash`——这些都从 `files` 读。
2. **offset 坐标系全局约定：所有 offset 一律 per-page，相对 `pdf_page.raw_text`。**
   - `chart_document` / `chart_section` 不再存裸 `start_offset/end_offset`，改存 `page_spans JSONB: [{page_number, start_offset, end_offset}, ...]`。
   - `qc_evidence` 以 `(page_number, start_offset, end_offset)` 三元组定位；`page_number` 必填。
   - `pdf_viewer_link` 只需 `(source_file_id, page_number[, start_offset, end_offset])` 即可驱动高亮。
   - 禁止出现"相对 chart_document 整文"或"跨页连续 offset"两种坐标系并存。
3. **finding 主体显式建模：`qc_finding` 用 `subject_type + subject_ref`，并配 `qc_finding_targets` 关联表承载 bundle/cross-doc 多文书关系。** 单文书 finding 时 `chart_document_id/chart_section_id` 仍保留做 denormalized 快路径。
4. **`qc_run` 是 `review_runs` 的 overlay，不是新的 run 真相源。**
   - 生命周期/进度/ACL/aggregated_findings/derived_views/trace/engine_profile/cancel 语义全部继续走现有 `review_runs` + `review_run_events`（见 `backend/app/core/database_pg.py:495`）。
   - `qc_run` 只承担 QC 专属扩展字段：`parser_version / rulebase_version / prompt_version / model_name / git_sha / branch / dirty_tree / run_type`。
   - 通过 `review_run_id -> review_runs.run_id` 一对一外键关联；`skill_runs_view` 无须改动。
   - 禁止在 `qc_run` 上复制 `status / started_at / ended_at / duration` 等与 `review_runs` 重复的生命周期字段。
5. **`qc_rule.applicable_subtypes` 与 `applicability_scope` 表达收敛成一种真相：** `scope='listed_subtypes'` → `applicable_subtypes` 必须是非空数组；其他 scope → `applicable_subtypes` 必须为 NULL。由 DB CHECK 约束保证，消除"`[]` 还是 `NULL` 表示 all"的三态歧义。

```sql
-- A. source_file —— 纯文件级 overlay，不承载 case/hospital 归属
--    案例归属 via review_case_files.file_id = source_file.storage_file_id
--    详细设计见 tasks/chart-assets-db-model-2026-04-22.md §2.1
CREATE TABLE source_file (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  storage_file_id TEXT NOT NULL REFERENCES files(file_id),  -- 指向现有 files 表；file_sha256 / storage_path / storage_key 等从 files 读
  page_count INT,
  parse_status TEXT NOT NULL DEFAULT 'pending',  -- pending|parsing|ok|failed
  parser_version TEXT,
  schema_version TEXT NOT NULL DEFAULT 'v1',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at TIMESTAMPTZ,
  CONSTRAINT uq_source_file_storage UNIQUE (storage_file_id)   -- 每个 file_id 只一条 overlay（可被多 case 复用/重绑）
);
CREATE INDEX idx_source_file_storage ON source_file(storage_file_id);

-- 领域身份上线前，读写操作必须通过 ChartRepositoryService；禁止 Skill 直接 JOIN files。

-- B. pdf_page
CREATE TABLE pdf_page (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id UUID NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  page_number INT NOT NULL,
  raw_text TEXT,                         -- PDF text layer
  ocr_text TEXT,                         -- OCR 产物
  page_image_path TEXT,                  -- P1
  width NUMERIC,
  height NUMERIC,
  text_layer_available BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (source_file_id, page_number)
);

-- C. ocr_span (P1/P2)
CREATE TABLE ocr_span (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id UUID NOT NULL REFERENCES pdf_page(id) ON DELETE CASCADE,
  text TEXT NOT NULL,
  bbox_x1 NUMERIC, bbox_y1 NUMERIC, bbox_x2 NUMERIC, bbox_y2 NUMERIC,
  confidence NUMERIC,
  reading_order INT
);
CREATE INDEX idx_ocr_span_page ON ocr_span(page_id, reading_order);

-- D. chart_document —— 用 page_spans 取代裸 offset
CREATE TABLE chart_document (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id UUID NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  document_type TEXT NOT NULL,           -- admission_record / discharge_record / examination_report / ...
  document_subtype TEXT,                 -- pathology_report / lab_report / unknown_report / ...
  document_title TEXT,
  normalized_title TEXT,
  start_page INT NOT NULL,
  end_page INT NOT NULL,
  page_spans JSONB NOT NULL,             -- [{page_number, start_offset, end_offset}, ...] offset 相对该 pdf_page.raw_text
  issued_at TIMESTAMPTZ,                 -- P1 跨文书 timeline 用；P0 允许 NULL
  text_hash TEXT,
  confidence NUMERIC,
  parser_version TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_chart_doc_file ON chart_document(source_file_id);
CREATE INDEX idx_chart_doc_type ON chart_document(document_type, document_subtype);

-- E. chart_section —— 同样改 page_spans
CREATE TABLE chart_section (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  chart_document_id UUID NOT NULL REFERENCES chart_document(id) ON DELETE CASCADE,
  section_name TEXT,                     -- 原始标题
  section_type TEXT,                     -- 标准化：chief_complaint / present_illness / ...
  text TEXT NOT NULL,
  page_spans JSONB NOT NULL,             -- [{page_number, start_offset, end_offset}, ...]
  confidence NUMERIC
);
CREATE INDEX idx_section_doc ON chart_section(chart_document_id, section_type);

-- F. document_subtype_audit
CREATE TABLE document_subtype_audit (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  chart_document_id UUID NOT NULL REFERENCES chart_document(id) ON DELETE CASCADE,
  raw_candidate_type TEXT,               -- splitter 阶段猜测
  rule_based_subtype TEXT,               -- L1/L2 级联产物
  llm_raw_subtype TEXT,                  -- 轻量 LLM 输出
  final_subtype TEXT NOT NULL,           -- 最终 persist 到 chart_document.document_subtype
  confidence NUMERIC,
  positive_evidence JSONB,               -- [{source, quote, page}]
  negative_evidence JSONB,
  applied_gate TEXT,                     -- 'title_hard' / 'field_struct' / 'llm' / 'unknown'
  suppressed_reason TEXT,                -- e.g. 'negative_signal:心电图'
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- G. qc_rule —— applicable_subtypes × applicability_scope 收敛为单一真相
CREATE TABLE qc_rule (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  rule_code TEXT NOT NULL UNIQUE,        -- ER-34 / AR-01 / IC-03 ...
  rule_name TEXT NOT NULL,
  qc_type TEXT NOT NULL,                 -- form_qc | content_qc | cross_document_qc
  document_type TEXT,
  applicability_scope TEXT NOT NULL,     -- all_subtypes | listed_subtypes | section_only | unscoped
  applicable_subtypes JSONB,             -- 非空数组 iff scope='listed_subtypes'，否则必须 NULL（由 CHECK 约束保证）
  severity TEXT NOT NULL,                -- critical | major | minor
  rule_summary TEXT NOT NULL,            -- 给 LLM semantic scout 看的 1-2 句话
  evidence_policy TEXT NOT NULL,         -- 'required' | 'preferred' | 'optional'
  rule_version TEXT NOT NULL,
  clinical_reviewer TEXT,                -- 医生 sign-off 字段；NULL 时 is_active 必须为 false（仅 shadow run）
  is_active BOOLEAN NOT NULL DEFAULT false,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_rule_subtype_consistency CHECK (
    (applicability_scope = 'listed_subtypes'
       AND applicable_subtypes IS NOT NULL
       AND jsonb_typeof(applicable_subtypes) = 'array'
       AND jsonb_array_length(applicable_subtypes) > 0)
    OR (applicability_scope <> 'listed_subtypes' AND applicable_subtypes IS NULL)
  ),
  CONSTRAINT qc_rule_signoff_gate CHECK (
    is_active = false OR clinical_reviewer IS NOT NULL
  )
);
CREATE INDEX idx_rule_type_doc ON qc_rule(qc_type, document_type);

-- H. qc_run —— overlay on review_runs（不复制生命周期字段）
CREATE TABLE qc_run (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  review_run_id TEXT NOT NULL UNIQUE REFERENCES review_runs(run_id) ON DELETE CASCADE,
  source_file_id UUID NOT NULL REFERENCES source_file(id),
  run_type TEXT NOT NULL,                -- formal | content | cross | full | replay
  -- QC 专属扩展字段（不与 review_runs 重复）
  parser_version TEXT,
  schema_version TEXT,
  rulebase_version TEXT,
  prompt_version TEXT,
  model_name TEXT,
  git_sha TEXT,
  branch TEXT,
  dirty_tree BOOLEAN,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
  -- 生命周期字段（status / started_at / ended_at / duration_ms / final_outcome / error_text /
  --  aggregated_findings_json / derived_views / engine_profile / trace_json / cancel_requested_at）
  -- 全部继续读写 review_runs；进度事件写 review_run_events；ACL 走 review_cases。
);
CREATE INDEX idx_qc_run_review ON qc_run(review_run_id);
CREATE INDEX idx_qc_run_source ON qc_run(source_file_id);

-- I. qc_finding —— 显式 subject 建模；单文书时保留 denormalized 快路径
CREATE TABLE qc_finding (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  qc_run_id UUID NOT NULL REFERENCES qc_run(id) ON DELETE CASCADE,
  source_file_id UUID NOT NULL REFERENCES source_file(id),
  subject_type TEXT NOT NULL,            -- document | section | bundle | case
  subject_ref JSONB NOT NULL,            -- 权威主体：
                                         --   document: {chart_document_id}
                                         --   section:  {chart_document_id, chart_section_id}
                                         --   bundle:   {bundle_name, chart_document_ids:[...]}
                                         --   case:     {case_id}
  -- denormalized 快路径（只在 subject_type in ('document','section') 时填；bundle/case 必须 NULL）
  chart_document_id UUID REFERENCES chart_document(id),
  chart_section_id UUID REFERENCES chart_section(id),
  rule_id UUID REFERENCES qc_rule(id),
  rule_code TEXT NOT NULL,
  qc_type TEXT NOT NULL,
  finding_title TEXT NOT NULL,
  finding_detail TEXT,
  severity TEXT NOT NULL,
  status TEXT NOT NULL,                  -- fail | pass | na | blocked
  confidence NUMERIC,
  verifier_status TEXT NOT NULL,         -- confirmed | needs_review | suppressed
  finding_fingerprint TEXT,              -- dedup 用：hash(rule_code|subject_type|subject_ref_canon|evidence_quotes_canon)
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_finding_subject_ck CHECK (subject_type IN ('document','section','bundle','case'))
);
CREATE INDEX idx_finding_run ON qc_finding(qc_run_id);
CREATE INDEX idx_finding_doc ON qc_finding(chart_document_id);
CREATE INDEX idx_finding_subject ON qc_finding(subject_type);
CREATE UNIQUE INDEX idx_finding_dedup ON qc_finding(qc_run_id, finding_fingerprint) WHERE finding_fingerprint IS NOT NULL;

-- I2. qc_finding_targets —— 承载 bundle / cross-doc 的多文书 N:M 关系（P1 起使用；P0 允许空）
CREATE TABLE qc_finding_targets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id UUID NOT NULL REFERENCES qc_finding(id) ON DELETE CASCADE,
  chart_document_id UUID NOT NULL REFERENCES chart_document(id),
  role TEXT NOT NULL,                    -- primary | related | contradicting | context
  note TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_ft_finding ON qc_finding_targets(finding_id);
CREATE INDEX idx_ft_doc ON qc_finding_targets(chart_document_id);

-- J. qc_evidence —— page_number 必填；offset 相对 pdf_page.raw_text
CREATE TABLE qc_evidence (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id UUID NOT NULL REFERENCES qc_finding(id) ON DELETE CASCADE,
  source_file_id UUID NOT NULL REFERENCES source_file(id),
  page_number INT NOT NULL,              -- 必填：所有证据都必须锚到 pdf_page
  chart_document_id UUID REFERENCES chart_document(id),
  chart_section_id UUID REFERENCES chart_section(id),
  quote_text TEXT NOT NULL,
  start_offset INT,                      -- 相对 pdf_page(source_file_id, page_number).raw_text
  end_offset INT,                        -- 同上
  bbox JSONB,                            -- {x1,y1,x2,y2} 可选（P2 ocr_span 对齐后填）
  evidence_type TEXT NOT NULL            -- positive | negative | context
);
CREATE INDEX idx_evidence_finding ON qc_evidence(finding_id);
CREATE INDEX idx_evidence_page ON qc_evidence(source_file_id, page_number);
```

### 2.3 P0 JSON 过渡契约（完整资产）

P0 阶段不做 DB migration，一刀切走 `chart_repository/json_store.py`。但契约必须覆盖**解析资产 + 质控产物**两端，否则 P0 只能回放半截。

#### 2.3.1 解析资产 —— `storage/chart_assets/<storage_file_id>/`（文件级，不按 hospital/case 分层；case↔file 由 `review_case_files` 承载）

```
source_file.json                 # A 表字段（含 storage_file_id 指向 files.file_id，不再冗余 hash/path）
pages/<page_number>.json         # B 表字段
documents/<chart_document_id>.json   # D 表字段 + page_spans + 对应 subtype_audit 内嵌片段
  (F 表 document_subtype_audit 以内嵌 "subtype_audit" 字段方式写入，P1 起抽独立文件)
sections/<chart_section_id>.json # E 表字段 + page_spans
parser_manifest.json             # parser_version / schema_version / chunk counts / 耗时
```

#### 2.3.2 质控产物 —— `storage/qc_runs/<qc_run_id>/`

```
run_manifest.json        # qc_run 的 QC 专属字段 + review_run_id 指向 review_runs.run_id
                         # 生命周期/进度/ACL 仍以 review_runs + review_run_events 为真相源
findings.jsonl           # 每行 1 条 qc_finding（含 subject_type/subject_ref/finding_fingerprint）
finding_targets.jsonl    # 每行 1 条 qc_finding_targets（bundle/cross 时启用）
evidence.jsonl           # 每行 1 条 qc_evidence（page_number 必填，offset 相对 per-page）
subtype_audit.jsonl      # 每行 1 条 document_subtype_audit（本次 run 用到的）
coverage.json            # rule_families_checked / bundles_scanned / docs_covered
report.json              # §9.1 最终报告 JSON（供 UI 直接消费）
```

#### 2.3.3 契约硬性规则

- **字段命名**：全部使用未来 DB 列名。禁止出现 `doc_id` / `pdf_hash` / `text_offset` 这类别名。
- **版本号**：所有 JSON 顶层必须有 `schema_version: "v1"`。
- **坐标系**：任何 offset 字段必须同时出现 `page_number`。违反即视为 schema 不合规。
- **幂等 key**：`finding_fingerprint = sha256(rule_code|subject_type|subject_ref_canon|evidence_quotes_canon)`；同 run 内重复直接忽略。
- **迁移脚本**：`scripts/migrate_json_store_to_pg.py`（P1 周末做），负责把 §2.3.1 + §2.3.2 一次性 `INSERT ... SELECT from jsonb` 落地。
- **回放脚本**：`scripts/replay_qc_run.py --run-dir storage/qc_runs/<id>`，只读 JSON，不调 LLM，不解析 PDF，能 1:1 重建 report.json 即视为契约合格。

### 2.4 必要索引

| 表 | 索引 | 用途 |
|---|---|---|
| source_file | `(storage_file_id)` UNIQUE | 每个 file_id 只一条 overlay |
| chart_document | `(source_file_id)` + `(document_type, document_subtype)` | 形式质控按类型过滤 |
| chart_section | `(chart_document_id, section_type)` | 规则只看某个段落 |
| qc_finding | `(qc_run_id)` + `(chart_document_id)` + `(subject_type)` + `(qc_run_id, finding_fingerprint) UNIQUE` | 报告合并 + dedup |
| qc_finding_targets | `(finding_id)` + `(chart_document_id)` | bundle 展开 |
| qc_evidence | `(finding_id)` + `(source_file_id, page_number)` | 报告渲染 + PDF viewer |

---

## 3. Chart Repository Service 设计

### 3.1 API 清单

**关键边界**：repository 层**只接受 selector/query object，不接受 skill 名称**。"skill → selector" 映射放在 orchestrator / skill adapter 层（`qc_runtime/skill_adapter.py`）。这样新增 Skill 不改 repository 代码。

```python
# backend/app/chart_repository/service.py

@dataclass(frozen=True)
class DocumentSelector:
    """Skill 通过声明式 selector 取数据；repository 不感知业务语义。"""
    case_id: str
    document_types: list[str] | None = None          # 例：['admission_record', 'discharge_record']
    document_subtypes: list[str] | None = None       # 例：['pathology_report']，None 表示不过滤
    include_unknown: bool = False                    # 明确表达：是否把 unknown_report 纳入
    include_sections: bool = False
    section_types: list[str] | None = None
    issued_between: tuple[datetime, datetime] | None = None
    limit: int | None = None

@dataclass(frozen=True)
class ChartContext:
    """selector 的执行产物；跨 Skill 通用。"""
    schema_version: str                              # SKILL_CONTEXT_SCHEMA_VERSION = "v1"
    case_id: str
    source_file_id: UUID
    documents: list[ChartDocument]
    sections_by_doc: dict[UUID, list[ChartSection]]
    parser_version: str

class ChartRepositoryService:
    # ---- 写入（parser 用） ----
    def upsert_source_file(self, *, storage_file_id: str) -> SourceFile: ...                         # P0
    # source_file 是纯文件级 overlay；不写 case_id / hospital_id。案例归属由 review_case_files 承载。
    def save_parsed_pages(self, source_file_id, pages: list[PageDTO]) -> None: ...                   # P0
    def save_chart_documents(self, source_file_id, docs: list[ChartDocDTO]) -> list[UUID]: ...       # P0
    def save_chart_sections(self, chart_document_id, sections: list[SectionDTO]) -> None: ...        # P0
    def save_subtype_audit(self, chart_document_id, audit: SubtypeAuditDTO) -> None: ...             # P0
    def save_ocr_spans(self, page_id, spans: list[OcrSpanDTO]) -> None: ...                          # P2

    # ---- 读取（Skill 用；全部走 selector）----
    def get_source_file(self, source_file_id) -> SourceFile: ...                                     # P0
    def query_documents(self, selector: DocumentSelector) -> ChartContext: ...                       # P0（取代旧的 get_case_documents / get_documents_by_type）
    def get_document_text(self, document_id) -> str: ...                                             # P0
    def get_evidence_context(self, source_file_id, page_number, offset, window=200) -> ContextSlice: # P0
    def search_chart_text(self, case_id, query, top_k=10) -> list[SearchHit]: ...                    # P1 (FTS)
    def get_pdf_viewer_link(self, source_file_id, page_number,
                            start_offset=None, end_offset=None, bbox=None) -> str: ...               # P0

    # ---- 管理 ----
    def list_subtype_audit(self, case_id) -> list[SubtypeAuditRecord]: ...                           # P0（调参必备）
    def get_parser_version(self, source_file_id) -> str: ...                                         # P0
```

**显式移除**：`build_skill_context(case_id, skill_name)` 不再作为 repository API。此签名让 repository 感知每个新 skill，违反单一职责。改由 orchestrator 侧的 `qc_runtime/skill_adapter.py::context_for_skill(skill_kind)` 产生 `DocumentSelector`，再调 `query_documents`。

### 3.2 Skill 接入约定（contract）

- 所有 Skill 读数据**只能**通过 `query_documents(DocumentSelector)` 或 `search_chart_text`；不得 JOIN 底表，不得读 `files` 表。
- `ChartContext.schema_version` 是公共契约；P0 起冻结为 `v1`，breaking change 走 deprecation。
- `include_unknown` 必须由 Skill 显式声明；默认 `False`，防止 `unknown_report` 意外进入 rule 触发路径。
- W1 末交付 **mock 摘要 Skill** 作为 contract test：只消费 `DocumentSelector(document_types=['admission_record'], limit=1)` → 返回前 200 字。跑不通即 API 不合格。

### 3.3 关键 DTO

```python
@dataclass
class ChartDocDTO:
    document_type: str
    document_subtype: str | None
    document_title: str
    normalized_title: str
    start_page: int
    end_page: int
    page_spans: list[dict]                # [{page_number, start_offset, end_offset}]，per-page offset
    confidence: float
    parser_version: str
    subtype_audit: SubtypeAuditDTO        # 一起写，保证原子性

# ChartContext 已在 §3.1 定义；这里不再重复 SkillContext（旧名已废弃）。
```

### 3.4 设计要点

1. **单一真相源**：Skill 不再传 `sections: list[dict]` 临时 payload，统一通过 `query_documents(selector)` 拿 `ChartContext`。
2. **版本 pin**：`ChartContext` 带 `parser_version` + `schema_version`，Skill 运行记录同时落下该版本，后续可 replay。
3. **避免重复 OCR / split**：`upsert_source_file` 通过 `storage_file_id` UNIQUE 幂等；同一 PDF 被多个 case 复用不会新增 overlay 行。`files` 表的 `file_sha256` 是原始哈希真相，无需在 overlay 层重复存。
4. **pdf_viewer_link**：`/viewer?file=<source_file_id>&page=<n>&start=<off>&end=<off>` —— P0 先只跳页（不传 offset），P1 末接 offset 高亮。
5. **search_chart_text**：P1 落 PG FTS（参照现有 `retrieval_chunks`），复用项目已有能力。

---

## 4. 形式质控 formal QC 设计

### 4.1 适合 checklist-first 的理由

- 形式质控命中条件大多是**结构性 / 字段级 / 时效性**：是否有签名、必填项是否齐、首次病程是否在 8h 内、检验报告是否有报告者姓名。
- 规则稳定、边界明确、可证伪，不需要 LLM 语义推理。
- 医院统计口径需要“每条规则在每份文书上 pass/fail”的矩阵，天然 checklist 形态。

### 4.2 典型规则

| rule_code | 规则 | qc_type | applicability_scope | 实现 |
|---|---|---|---|---|
| AR-01 | 入院记录主诉非空 | form_qc | section_only: chief_complaint | deterministic |
| AR-05 | 入院记录 24h 内完成 | form_qc | listed_subtypes: [] (整个 admission_record) | deterministic (时间解析) |
| FPR-01 | 首次病程记录 8h 内完成 | form_qc | document_type=first_progress_note | deterministic |
| IC-03 | 手术同意书病人/授权人签名 | form_qc | listed_subtypes: [surgery_consent] | regex + 小 LLM（手写签名识别看 P2） |
| ER-21 | 检查报告有报告者 | form_qc | all_subtypes of examination_report | deterministic |
| ER-34 | 病理诊断报告单完整性 | form_qc | **listed_subtypes: [pathology_report] + hard gate** | see §7 |
| DR-02 | 出院记录出院诊断非空 | form_qc | section_only: discharge_diagnosis | deterministic |

### 4.3 执行流程

```
for doc in chart_repository.get_case_documents(case_id):
    for rule in rulebase.filter(qc_type='form_qc', doc_type=doc.document_type):
        if not applicability_ok(rule, doc):          # §4.4
            continue
        if rule.requires_hard_gate:
            if not hard_gate_passes(rule, doc):
                emit(status='na', verifier_status='suppressed', reason='hard_gate_failed')
                continue
        result = checker_registry[rule.rule_code].run(doc, sections)   # deterministic | llm_assist
        emit(result)
```

### 4.4 applicability_scope 语义（含 unknown_report 行为）

| scope | 含义 | `applicable_subtypes` | 对 `unknown_report` 的默认行为 | 例子 |
|---|---|---|---|---|
| `all_subtypes` | document_type 匹配即候选生效 | **必须 NULL** | **默认 `na`**，`suppressed_reason='unknown_subtype_skipped'`；可在规则 YAML 声明 `unknown_report_policy='run'` 才会实际触发 | ER-21 |
| `listed_subtypes` | subtype 必须在白名单且 >= threshold 置信 | **非空数组** | 一律 `na / suppressed`（unknown 不在任何白名单） | ER-34 → `[pathology_report]` |
| `section_only` | 必须在某个 section_type 上 | 必须 NULL | 允许运行（unknown 文书也可能有匹配 section） | AR-01 → `chief_complaint` |
| `unscoped` | case 级，不挂单一 doc | 必须 NULL | 允许运行（与单文书 subtype 无关） | "是否存在病案首页" |

> **表达收敛**（与 §2.2 G CHECK 约束一致）：`applicable_subtypes` 的"空/NULL"不再表示 all——只有 `listed_subtypes` 才能非空，其他 scope 必须 NULL。消除了原 "`[]` vs `NULL`" 的三态歧义。

### 4.5 LLM 的位置

- 形式质控中 LLM 只做 **fallback assist**（占比应 < 20%）：
  - 时间字符串识别不稳定时，用小模型提取时间戳。
  - 签名栏复杂布局时，辅助判断“有无姓名”。
- LLM 不得决定 pass/fail，只能返回 extracted fact；最终 pass/fail 由 checker 代码算。
- 任何 LLM 调用必须经过 replay adapter（§10）。

### 4.6 pass / fail / na 输出

```json
{
  "rule_code": "ER-34",
  "chart_document_id": "...",
  "status": "fail",
  "severity": "major",
  "finding_title": "病理诊断报告单缺少病理号",
  "finding_detail": "...",
  "evidence": [{"page": 45, "quote": "...", "start_offset": 1234, "end_offset": 1280}],
  "confidence": 0.92,
  "verifier_status": "confirmed"
}
```

### 4.7 统计与导出

- `qc_finding` 表 + `qc_run` 表天然可做“医院 × 月份 × 规则 × 缺陷率”报表。
- 导出格式：CSV + Excel（每条 finding 一行）、PDF 汇总报告（report compiler 产出）。

---

## 5. 内涵质控 content QC 设计

### 5.1 执行流程（semantic-first → checklist-aware aggregation）

内涵质控分两步。**第一步仍是 semantic-first**（由 LLM 发现候选）；**第二步必须做 checklist-aware aggregation**，把 finding 列表映射为 `(document × rule) → status` 矩阵，否则医院管理层的月度缺陷率统计做不出来。

```
# Step 1: semantic-first candidate discovery
for bundle in build_content_qc_bundles(case_id):          # bundle 粒度：单文书 / 相关文书组合
    rule_pack = rulebase.summarize_for_bundle(bundle)     # 只给 rule_summary，不给完整规则
    candidates = llm_semantic_scout(bundle, rule_pack)    # LLM 输出 candidate findings JSON
    for cand in candidates:
        verdict = verifier.verify(cand, bundle)           # §8
        persist(cand, verdict)

# Step 2: checklist-aware aggregation（不再调 LLM，仅聚合）
for (doc, rule) in applicable_pairs(case_id, qc_type='content_qc'):
    if verifier_confirmed_finding_exists(doc, rule):
        status = 'fail'
    elif needs_review_finding_exists(doc, rule):
        status = 'needs_review'
    else:
        status = 'pass'
    # pass 也写入，保证矩阵可聚合
    persist_finding(doc, rule, status, qc_type='content_qc')
```

- **关键**：内涵 QC 与形式 QC 的下游表达都是 `(document × rule) → status`，统计口径完全一致。
- LLM 仍然 semantic-first，不做机械判断；**aggregation 只是把 scout + verifier 的结果映射到 checklist 矩阵**，没有新增 LLM 调用，也没有退回 section × item 机械遍历。
- `applicable_pairs` 的枚举仅覆盖 `is_active=true` 且通过 §4.4 applicability 过滤的组合，unknown_report 按 §4.4 默认 `na` 处理。

### 5.2 LLM prompt 职责边界

LLM **可以做**：
- 基于文书内容，指出哪里可能违反 rule_pack 里的某条规则。
- 给出 positive evidence quote（必须从原文复制）。
- 给出 reasoning_summary（2-4 句话）。
- 给出 recommended_action。

LLM **禁止做**：
- 引用 rule_pack 之外的规则。
- 编造 evidence（verifier 会原文 exact match 抓你）。
- 给 final severity（severity 从 qc_rule 表取）。
- 直接写库 / 产最终报告。

### 5.3 candidate finding JSON schema

```json
{
  "rule_ref": "CR-AR-01",
  "bundle_ref": {"type": "single_doc", "chart_document_id": "..."},
  "candidate_title": "入院记录诊疗计划与初步诊断不匹配",
  "evidence_quotes": [
    {"quote": "...", "hint_page": 3},
    {"quote": "...", "hint_page": 4}
  ],
  "reasoning_summary": "...",
  "recommended_action": "...",
  "model_confidence": 0.72
}
```

### 5.4 verifier 判定

- **confirmed**：所有 evidence_quote 在原文 exact match，rule 适用，置信度 >= 0.6，无强反证。
- **needs_review**：任一 quote 不能 exact match 或置信度 0.4-0.6 或命中反证词表 —— 进入医生工作台。
- **suppressed**：rule 不存在 / rule 不适用该 document_type / 与已有 finding 重复 / 置信度 < 0.4。

### 5.5 防止自由发挥

- rule_pack 显式传 `allowed_rule_refs: [...]`，超出即 suppressed。
- LLM 输出被 pydantic 强 schema 校验；多余字段丢弃。
- 每个 bundle 只调一次 LLM；禁止 fission / retry loop。失败就 `status=blocked`。
- 记录 `checked_rule_families / bundle_count / covered_doc_ids` 到 qc_run。

### 5.6 coverage summary

```json
{
  "qc_run_id": "...",
  "bundles_total": 12,
  "bundles_scanned": 12,
  "rule_families_checked": ["CR-AR", "CR-FPN", "CR-IC", "CR-ER", "CR-DR"],
  "docs_covered": ["admission_record#1", "first_progress_note#1", ...],
  "docs_skipped": []
}
```

### 5.7 5 个典型内涵质控场景

| # | 场景 | bundle 组成 | rule_ref | 关键检查 |
|---|---|---|---|---|
| 1 | 入院记录诊疗计划 vs 初步诊断 | admission_record | CR-AR-01 | 诊断与计划是否呼应 |
| 2 | 首次病程记录诊疗思路不完整 | first_progress_note | CR-FPN-02 | 是否包含鉴别诊断 / 依据 |
| 3 | 手术风险告知不充分 | surgery_consent + surgery_record | CR-IC-07 | 同意书是否覆盖实际术中风险 |
| 4 | 异常检查无病程处理 | examination_report(abnormal) + progress_note | CR-ER-12 | 异常值是否在 48h 内被病程提及 |
| 5 | 出院诊断 vs 住院过程 | discharge_record + progress_note(last 3 天) | CR-DR-04 | 出院诊断是否在病程出现 |

---

## 6. 跨文书一致性质控设计

### 6.1 最小数据结构

- **event_timeline**：`(timestamp, doc_id, event_type, payload)` 列表
  - event_type 例：admission / discharge / surgery / lab_abnormal / critical_value / transfusion_order / transfusion_record / drug_order
- **problem_list**：从诊断、鉴别诊断、主诉抽取的语义 tag
- **document_graph**：节点=chart_document，边=语义/时间关联（如 surgery_consent -> surgery_record）

### 6.2 最小实现

```
cross_doc_context = {
  "timeline": [...],
  "problems": [...],
  "bundles": [
    {"name": "transfusion_chain",
     "docs": [transfusion_order, transfusion_consent, crossmatch_record, transfusion_record]},
    {"name": "surgery_chain",
     "docs": [surgery_consent, anesthesia_consent, surgery_record, anesthesia_record]},
    {"name": "diagnosis_consistency",
     "docs": [admission_record, discharge_record, progress_notes]},
  ]
}
```

每个 bundle 走 content QC 同一 pipeline（LLM semantic scout + verifier），不再单独造引擎。

### 6.3 P0 / P1 / P2 拆分

| 阶段 | 范围 |
|---|---|
| P0 | **不做**。只在 chart_document 上挂 `issued_at` 字段，为 P1 做数据准备 |
| P1 | timeline 最小版：入院/出院/手术/输血/危急值 五类事件；落 `transfusion_chain` 和 `diagnosis_consistency` 两个 bundle |
| P2 | problem_list + document_graph + drug-lab 一致性 |

---

## 7. Subtype Router 与 ER-34 Hard Gate 设计

### 7.1 四层 cascade 伪代码

```python
def route_subtype(doc: RawChartDocument) -> SubtypeAuditDTO:
    title = normalize_title(doc.title)
    text_head = doc.text[:2000]
    feats = extract_features(doc)           # 字段头、首 300 字、关键词、反向关键词

    # Layer 1: 标题强规则（含冲突裁决）
    hits = match_title_hard_all(title)      # 收集所有命中，按 specificity_rank 排序
    if len(hits) == 1:
        m = hits[0]
        return _audit(final=m.subtype, gate='title_hard', pos=[m.hit], conf=0.95)
    if len(hits) >= 2:
        # 同一标题出现多类 subtype 冲突（如 "CT 引导下穿刺病理报告"）→ 不赌，降 unknown
        return _audit(
            final='unknown_report',
            gate='title_conflict',
            pos=[h.hit for h in hits],
            suppressed_reason=f'title_conflict({",".join(h.subtype for h in hits)})',
            conf=0.0,
        )

    # Layer 2: 字段结构规则
    m = match_field_struct(feats)
    if m and m.score >= FIELD_THRESHOLD:
        return _audit(final=m.subtype, gate='field_struct', pos=m.hits, conf=0.85)

    # Layer 3: 轻量 LLM（P0 stub = return unknown；W1 起真正接入）
    llm = llm_subtype_assist(compact_features=feats)   # 不传全文
    if llm and llm.confidence >= 0.75 and not has_strong_negative(llm.negative_evidence, feats):
        return _audit(
            final=llm.subtype,
            gate='llm',
            pos=llm.positive_evidence,
            neg=llm.negative_evidence,
            conf=llm.confidence,
        )

    # Layer 4: unknown_report —— 合法终态；rule applicability 按 §4.4 默认 na
    return _audit(
        final='unknown_report',
        gate='unknown',
        suppressed_reason=f'low_conf_or_negative_signal({getattr(llm,"subtype",None)}/{getattr(llm,"confidence",0.0)})',
        conf=llm.confidence if llm else 0.0,
    )
```

### 7.2 title / field-struct 规则表（具 specificity_rank，抽到 YAML 并带医生 sign-off）

实际规则抽到 `chart_parser/vocab/subtypes.yaml`，条目必须有 `specificity_rank`（数字越大越具体）+ `clinical_reviewer` 字段。未 sign-off 的条目 `is_active=false`，仅 shadow 预测，不参与路由。

```python
TITLE_HARD = [
    # (regex, subtype, specificity_rank)
    (r'病理诊断报告|病理检查报告|活检报告|细胞学报告', 'pathology_report',   90),
    (r'心电图报告|心电图检查|ECG',                       'ecg_report',         70),
    (r'CT报告|MRI报告|DR报告|X线|超声|彩超|B超|影像学',    'imaging_report',     60),
    (r'血常规|尿常规|生化|凝血|肝功|肾功|血气',           'lab_report',         60),
    (r'细菌培养|药敏|真菌培养|血培养|MIC',                'microbiology_report',80),
]

FIELD_STRUCT = {
    'lab_report':      ['检验项目', '结果', '单位', '参考范围'],
    'imaging_report':  ['检查所见', '影像学表现', '检查结论'],
    'ecg_report':      ['心率', 'PR间期', 'QRS', 'QTc', 'ST-T'],
    'pathology_report':['标本名称', '肉眼所见', '镜下所见', '病理诊断', '病理号', 'HE染色', '免疫组化'],
    'microbiology_report': ['培养结果', '药敏试验', '菌株', 'MIC'],
}
```

**冲突裁决**：`match_title_hard_all(title)` 返回所有命中。若同一标题仅命中一种 subtype（忽略 rank），返回单命中；若命中两类及以上 subtype（例 "CT 引导下穿刺病理报告"），**不按 rank 择一，而是直接降 unknown_report**——更保守，避免 ER-34 误触。rank 只在同类多条 regex 之间裁决（如"活检报告" vs "病理诊断报告"同归 pathology）。

### 7.3 强反向信号

`has_strong_negative` 在 LLM 判 `pathology_report` 时至少检查：
- 出现 `心率|QRS|QTc|导联` → 反 ecg
- 出现 `检验项目|参考范围` 且无 `镜下所见` → 反 lab
- 出现 `检查所见|影像学表现` → 反 imaging
- 这些出现即拒绝 LLM subtype，降为 unknown_report。

### 7.4 ER-34 Hard Gate

```python
def er34_gate_passes(doc: ChartDocument, audit: SubtypeAuditDTO) -> GateResult:
    conditions = []
    conditions.append(('doc_type_ok', doc.document_type == 'examination_report'))
    conditions.append(('subtype_ok',  doc.document_subtype == 'pathology_report'))
    conditions.append(('final_gate_strong',
                       audit.applied_gate in ('title_hard', 'field_struct')
                       or (audit.applied_gate == 'llm' and audit.confidence >= 0.85)))
    conditions.append(('positive_count>=2',
                       count_positive_pathology_signals(doc.text) >= 2))
    conditions.append(('no_negative_modality',
                       not has_strong_negative_modality(doc.text)))
    ok = all(v for _, v in conditions)
    return GateResult(passed=ok, details=conditions)
```

- `count_positive_pathology_signals` 数：病理诊断 / 镜下所见 / 肉眼所见 / 标本 / 病理号 / HE 染色。阈值 >=2。
- 不通过 → ER-34 `status=na, verifier_status=suppressed, suppressed_reason='er34_hard_gate_failed:<cond>'`。

### 7.5 audit 字段对应

| 字段 | 取值 |
|---|---|
| `applied_gate` | `title_hard` / `field_struct` / `llm` / `unknown` |
| `positive_evidence` | `[{source:'title_hard', quote:'病理诊断报告', page:45}]` |
| `negative_evidence` | `[{source:'negative_signal', quote:'QRS', page:45}]` |
| `suppressed_reason` | `er34_hard_gate_failed:positive_count<2` 等 |

### 7.6 自证：尿常规 / CT / 心电图不触发 ER-34

| 文书 | Layer1 结果 | gate_passes | ER-34 最终 |
|---|---|---|---|
| 尿常规 | `lab_report` (title_hard) | subtype_ok=false | na/suppressed |
| CT 胸部 | `imaging_report` (title_hard) | subtype_ok=false | na/suppressed |
| 心电图 | `ecg_report` (title_hard) | subtype_ok=false | na/suppressed |
| 真病理报告 | `pathology_report` (title_hard) | 全条件 pass | 正常触发 ER-34 |

---

## 8. Rule / Evidence Verifier 设计

### 8.1 pipeline

```
candidate_finding ──▶ [1] quote_exact_match
                   ──▶ [2] offset/page resolver（per-page offset，必要时重建）
                   ──▶ [3] rule_exists + rule_version_matches
                   ──▶ [4] applicability_gate (doc_type / subtype / section)
                          └─ unknown_report 硬规则（见下）
                   ──▶ [5] hard_gate (ER-34 等)
                   ──▶ [6] negative_signal_check
                   ──▶ [7] confidence_threshold
                   ──▶ [8] dedup（finding_fingerprint 去重）
                   ──▶ [9] emit: confirmed | needs_review | suppressed
```

**Step 4 unknown_report 硬规则（与 §4.4 一致）**：

```
if chart_document.document_subtype == 'unknown_report':
    if rule.applicability_scope == 'listed_subtypes':
        emit suppressed, reason='unknown_subtype_not_in_whitelist'
    elif rule.applicability_scope == 'all_subtypes':
        if rule.unknown_report_policy == 'run':   # YAML 显式 opt-in
            proceed
        else:
            emit na, reason='unknown_subtype_skipped'
    elif rule.applicability_scope in ('section_only', 'unscoped'):
        proceed
```

### 8.2 每步输入输出

| # | 输入 | 输出 | 失败处理 |
|---|---|---|---|
| 1 | candidate + source_file 原文 | `hit: bool, offsets: [(start,end)]` | 0 命中 → needs_review |
| 2 | offsets | page/bbox（若 ocr_span 存在） | 找不到 page → needs_review |
| 3 | rule_ref | qc_rule 记录 | 不存在 → suppressed |
| 4 | qc_rule + chart_document | bool | false → suppressed |
| 5 | rule.hard_gate | GateResult | false → suppressed |
| 6 | candidate + 反证词表 | bool | true → needs_review 或 suppressed |
| 7 | confidence | pass/needs_review/suppress | < 0.4 suppress，0.4-0.6 needs_review |
| 8 | 已有 finding 指纹 | dup? | dup → suppressed |
| 9 | 前 8 步汇总 | verifier_status + reasons[] | — |

### 8.3 判定矩阵

| quote hit | rule applicable | hard_gate | confidence | negative | 结果 |
|---|---|---|---|---|---|
| ✅ | ✅ | ✅/na | >=0.6 | 无 | **confirmed** |
| ❌ | — | — | — | — | needs_review |
| ✅ | ❌ | — | — | — | suppressed (rule_not_applicable) |
| ✅ | ✅ | ❌ | — | — | suppressed (hard_gate_failed) |
| ✅ | ✅ | ✅ | 0.4-0.6 | — | needs_review |
| ✅ | ✅ | ✅ | >=0.6 | 有 | needs_review (negative_signal) |
| ✅ | ✅ | ✅ | <0.4 | — | suppressed (low_conf) |

### 8.4 防幻觉

- quote match 走 Unicode normalize + 空白归并，但**禁止模糊匹配 / edit distance**。命中不了就是不命中。
- 每次写 qc_evidence 必带 `page_number` 和 `start_offset/end_offset` ——这些值由 verifier 计算，而非 LLM 自报。

---

## 9. Report Compiler 与 UI 点击回原文

### 9.1 report 结构

```json
{
  "qc_run_id": "...",
  "review_run_id": "...",                          // 指向 review_runs.run_id（真相源）
  "source_file_id": "...",
  "case_id": "...",
  "summary": {
    "total": 42, "critical": 3, "major": 12, "minor": 27,
    "formal": 30, "content": 10, "cross": 2,
    "needs_review": 5,
    "unknown_documents": [                         // 必填：unknown_report 不能被隐藏
      {"chart_document_id": "...", "document_title": "...", "start_page": 45,
       "reason": "title_conflict(pathology,imaging)",
       "suggested_subtypes": ["pathology_report", "imaging_report"]}
    ]
  },
  "views": {
    "formal": [ /* FormalRow */ ],
    "content": [ /* ContentRow */ ],
    "source_review": { /* 原文复核映射 */ }
  },
  "coverage": { "rule_families_checked": [...], "docs_covered": [...] }
}
```

> **`summary.unknown_documents` 为必填字段**。UI 必须提供"未识别文书"独立 tab，让医生在原文复核视图里手动指派 subtype 并触发复跑（P1 UI）；P0 只要求字段存在，tab 可简化为只读列表。

`FormalRow`:
```json
{
  "chart_document_id": "...",
  "document_title": "病理诊断报告单",
  "rule_code": "ER-34",
  "checklist_item": "病理诊断报告单完整性",
  "status": "fail",
  "severity": "major",
  "evidence": [{"page": 45, "quote": "...", "viewer_link": "/viewer?file=...&page=45"}],
  "recommendation": "补录病理号"
}
```

`ContentRow`:
```json
{
  "bundle_name": "admission_record#1",
  "finding_title": "入院记录诊疗计划与诊断不匹配",
  "rules": [{"code": "CR-AR-01", "summary": "..."}],
  "evidence": [...],
  "explanation": "...",
  "recommendation": "...",
  "verifier_status": "confirmed"
}
```

### 9.2 合并 / 去重 / 排序

- **合并**：同一 rule_code + chart_document_id 在 form+content 同时触发 → 以 form 为主，content 作为补充说明（挂到同一 row）。
- **去重**：同 rule + document + 相同 evidence_quote 的 hash 相等视为重复。
- **排序**：severity desc → qc_type(formal>content>cross) asc → chart_document start_page asc。

### 9.3 summary / needs_review

- summary 数字从 qc_finding 聚合，`verifier_status='needs_review'` 单独计数，不计入 fail。
- needs_review 专门渲染独立 tab，提示医生“这些 LLM 发现但未通过 verifier”。

### 9.4 pdf_viewer_link

- P0：`/viewer?file=<source_file_id>&page=<n>` —— 只跳页。
- P1：带 highlight：`/viewer?file=<id>&page=<n>&start=<off>&end=<off>`（前端用 page 文本做客户端高亮）。
- P2：bbox 高亮（依赖 ocr_span）。

### 9.5 前端数据结构

前端只需请求 `GET /api/v1/qc/runs/{run_id}/report`，服务端返回 §9.1 JSON。三视图由同一 JSON 渲染，原文复核视图用 `qc_evidence.source_file_id + page_number` 驱动 PDF 查看器。

---

## 10. LLM 调用与 Replay Regression 设计

### 10.1 Trace JSON schema

```json
{
  "trace_id": "uuid",
  "task_name": "subtype_assist",
  "prompt_version": "2026-04-22-v1",
  "model_name": "MiniMax-M2.5",
  "request": {
    "system": "...",
    "messages": [...],
    "tools": [...],
    "params": {"temperature": 0.0, "max_tokens": 1024}
  },
  "response": {
    "choices": [...],
    "usage": {...}
  },
  "recorded_at": "2026-04-22T12:00:00Z",
  "fingerprint": "sha256(task_name|prompt_version|model|messages_canon)"
}
```

### 10.2 Replay adapter

```python
# backend/app/qc_regression/llm_replay.py

class ReplayLLMAdapter:
    def __init__(self, store: TraceStore, mode: str = 'replay'):
        self.store = store
        self.mode = mode        # 'record' | 'replay' | 'live'

    def call(self, *, task_name, prompt_version, model_name, messages, params) -> LLMResponse:
        fp = fingerprint(task_name, prompt_version, model_name, messages)
        if self.mode == 'replay':
            hit = self.store.lookup(fp)
            if hit: return hit.response
            raise ReplayMissError(fp)
        if self.mode == 'record':
            resp = live_call(...)
            self.store.save(Trace(fp=fp, request=..., response=resp))
            return resp
        return live_call(...)
```

### 10.3 挂接点

当前仓库里真实的 LLM 落点是 `backend/app/services/general_task_service.py:3829` 的私有函数 `_call_llm_raw_messages`（公共 `call_llm_raw_messages_with_meta` 并不存在）。

在该私有函数内部注入 adapter，签名不变，所有上层调用者零改动：

```python
# backend/app/services/general_task_service.py  (line ~3829)
def _call_llm_raw_messages(messages, *, task_name, prompt_version, params, ...):
    adapter = llm_adapter_factory()   # 由 env QC_LLM_MODE 控制
    return adapter.call(
        task_name=task_name,
        prompt_version=prompt_version,
        model_name=settings.LLM_MODEL_NAME,
        messages=messages,
        params=params,
    )
```

环境变量：
- `QC_LLM_MODE=live|record|replay`（P0 默认 live + record；W1 起 CI 强制 replay）
- `QC_LLM_TRACE_DIR=storage/llm_traces/`

### 10.4 replay vs live 分层

| 测试类型 | 模式 | 频率 |
|---|---|---|
| unit 测试（parser、verifier、rule engine） | 无 LLM / stub | 每次 PR |
| micro-fixture（5-20 份迷你病历片段） | replay | 每次 PR |
| prompt 回归（prompt 变动 / 模型升级） | record 一次 → 审阅 → 固定 | 有变更时 |
| 大病历端到端 | live（人工触发） | 每周 |

### 10.5 避免 replay 掩盖问题

- `prompt_version` 变更时 fingerprint 全变，强制重新 record。
- ReplayMissError 必须报错而不是静默走 live。
- 每周有 1 次 live run 对 3 份 golden case 做 cross-check，对比报告差异。

---

## 11. 当前代码迁移路径

### 11.1 处置表（已按当前仓库真实锚点对齐，2026-04-22 评审修订）

> 本表每个"现有位置"均已 `grep` 核实于当前 `refactor/chart-qc-v2` 分支；不再引用已不存在的符号。

| 现有位置（真实锚点） | 处置 | 动作 |
|---|---|---|
| `backend/app/services/document_section_llm_classifier.py` | **降级** | subtype LLM 判断抽到 `chart_parser/subtype_router.py::layer3_llm_assist`（P0 先 stub `return unknown`）；老 classifier 保留做 adapter/fallback |
| `backend/app/services/document_section_service.py`（section 写入入口） | **保留并改纯函数化** | 反复写 result 的编排交给 `qc_runtime/orchestrator.py`；service 只暴露 `classify_one(doc)->SubtypeAuditDTO` / `split_sections(doc)->list[SectionDTO]` 两个 pure 接口 |
| `backend/app/services/document_runtime_service.py` | **评估后决定** | P0 不动；W1 核对其与 `document_section_service.py` 的职责重叠，决定合并还是保留 |
| `backend/app/services/skill_run_router_service.py::create_skill_run` / `create_skill_run_stream`（入口：`api/v1/skill_runs.py` + `api/v1/reviews.py`） | **保留** | Skill 入口链不动；QC 主链新增 `qc_runtime/orchestrator.py`，由 router 按 `skill_kind` 路由到 QC orchestrator |
| `backend/app/services/general_task_service.py::_call_llm_raw_messages`（私有，第 3829 行） | **保留签名，内部注入 adapter** | adapter 由 `qc_regression/llm_replay.py` 提供；`QC_LLM_MODE=live/record/replay` env 控制；所有上层调用者零改动 |
| `backend/app/services/deep_agent_tool_runtime_service.py` | **保留但剥离 QC 主链** | QC 不再走 fission；仅供探索型 Skill |
| `backend/app/services/review_evidence_preview_service.py` + `backend/app/core/database_pg.py::files` | **继续作为文件真相源** | 二进制/权限/预览/审计不变；`source_file` overlay 通过 `storage_file_id -> files.file_id` 指回 |
| `backend/app/core/database_pg.py::review_case_files` | **保留** | review_case_files 继续挂 `files.file_id`；`source_file` 只是领域 overlay |
| `backend/app/core/database_pg.py::review_runs` + `review_run_events` + `skill_runs_view` | **继续作为 run 真相源** | 生命周期/进度/ACL/aggregated_findings/derived_views/trace/engine_profile 不动；`qc_run` 是 `review_runs` 的 overlay（`review_run_id -> review_runs.run_id`），仅承载 QC 扩展字段 |
| `inpatient_cn_base_v1.json` | **拆分** | → `qc_rules/catalog/formal_*.yaml` / `content_*.yaml` / `chart_parser/vocab/subtypes.yaml`；旧文件保留 1 个版本做 A/B |
| P0a smart guard | **迁移** | → `qc_verifier/rule_gate.py` |
| P0b fission | **退役** | coverage summary 保留，fission 本体下线（env flag 以防回滚） |
| P1 compiler | **重写** | → `qc_report/compiler.py` |

> **Skill 入口不走 chat**：原文档中对 `api/v1/chat.py::_start_skill_run` 的引用已删除——该符号在当前仓库不存在。Skill 触发由 `api/v1/skill_runs.py::create_skill_run_endpoint` → `skill_run_router_service.create_skill_run*` 统一入口，QC 走同一入口，router 按 skill 类型分发到 `qc_runtime/orchestrator.py`。

### 11.2 新包目录建议

```
backend/app/
├── chart_ingestion/
│   ├── api.py              # POST /chart/upload
│   └── uploader.py
├── chart_parser/
│   ├── pdf_reader.py
│   ├── ocr_adapter.py
│   ├── document_splitter.py
│   ├── subtype_router.py   # 四层 cascade
│   ├── section_splitter.py
│   └── vocab/
│       ├── subtypes.yaml
│       └── negative_signals.yaml
├── chart_repository/
│   ├── service.py          # ChartRepositoryService
│   ├── models.py           # SQLAlchemy
│   ├── json_store.py       # P0 过渡
│   └── migrations/
├── qc_rules/
│   ├── loader.py
│   └── catalog/
│       ├── formal_admission.yaml
│       ├── formal_examination.yaml   # 含 ER-34
│       ├── content_admission.yaml
│       └── cross_transfusion.yaml    # P1
├── qc_formal/
│   ├── engine.py
│   └── checkers/           # 每条 rule 一个文件
├── qc_semantic/
│   ├── scout.py            # LLM semantic scout
│   └── bundles.py
├── qc_cross/               # P1
│   ├── timeline.py
│   └── bundles.py
├── qc_verifier/
│   ├── quote_matcher.py
│   ├── rule_gate.py
│   ├── er34_gate.py
│   ├── confidence.py
│   └── dedup.py
├── qc_report/
│   ├── compiler.py
│   ├── pdf_link_builder.py
│   └── schema.py
├── qc_runtime/
│   ├── orchestrator.py     # QC 主链路入口（挂接 skill_run_router_service）
│   ├── run_manifest.py     # qc_run overlay 写入；review_run_id 指向 review_runs.run_id
│   ├── dirty_preflight.py
│   └── skill_adapter.py    # skill_kind → DocumentSelector；repository 不感知 skill 名称
└── qc_regression/
    ├── llm_replay.py
    ├── fixture_loader.py
    └── trace_writer.py
```

### 11.3 迁移顺序

1. **D1** `qc_verifier/er34_gate.py` + audit 表落地（最紧急，止血）
2. **D2** `qc_runtime/run_manifest.py` + `dirty_preflight.py`（止演示翻车）
3. **D3** `qc_regression/llm_replay.py`（止长回归）
4. **W1** `chart_repository`（JSON store 先行）+ `chart_parser/subtype_router.py` 落地
5. **W1** `qc_formal/engine.py` 重写
6. **W2** `qc_semantic/scout.py` 原型 + `qc_report/compiler.py`
7. **W3+** `qc_cross/`、DB migration、OCR span

---

## 12. 72 小时 P0 计划

> 目标：演示不炸；ER-34 荒谬假阳性归零；run 可追溯；资产化最小入库；秒级回归起步。

### Day 1 — ER-34 hard gate + unknown_report + subtype audit + negative suppression

| 任务 | 涉及文件 | 改动要点 | 验收标准 | 风险 | 回滚 |
|---|---|---|---|---|---|
| T1.1 `document_subtype_audit` **只走 JSON**（不做 DB migration） | `chart_repository/json_store.py` | §2.3.1 documents/*.json 内嵌 `subtype_audit` 字段；P1 再抽独立 jsonl / 上 PG | 每个 chart_document json 中均有 `subtype_audit` 块 | 磁盘权限 | 降级写 `/tmp` |
| T1.2 `chart_parser/subtype_router.py` layer 1/2/4 | 新文件 + adapter 指向 `backend/app/services/document_section_llm_classifier.py` | §7.1 伪代码；**layer-3 LLM P0 stub 为 `return unknown`**，不接 live LLM；title 冲突裁决按 §17.2-F2 修订 | 单测 ≥ 15 用例通过（title/field/冲突降 unknown 各若干） | layer-3 LLM 后续接入时 fingerprint 漂移 | layer-3 保持 stub；整条 cascade 依然可跑 |
| T1.3 ER-34 hard gate | `qc_verifier/er34_gate.py` | 实现 §7.4；接入 rule_gate；unknown_report + all_subtypes 走 §17.2-F4 保守态 | 尿常规/CT/心电图 3 个 fixture 全 na/suppressed；真病理 1 个 fail | 反证词表遗漏 | env `ER34_HARD_GATE=off` |
| T1.4 subtype negative signal suppression | `chart_parser/vocab/negative_signals.yaml` | 词表 + `has_strong_negative` 函数 | 尿常规被误判 pathology 也会降 unknown | 误伤真病理 | 词表逐条 PR |
| T1.5 subtype audit 写入接线 | 编排层调用 `document_section_service.py` 改造后的 pure `classify_one` → 写入 json_store | parser 每个 chart_document 强制产 1 条 audit | `ls documents/*.json | xargs jq '.subtype_audit'` 全部非 null | 事务边界 | 降为 warning 日志 |
| T1.6 title 冲突裁决 + vocab YAML sign-off flag | `chart_parser/vocab/subtypes.yaml` + `chart_parser/subtype_router.py::match_title_hard` | 多条命中按 `specificity_rank` 排序；冲突即降 unknown；`is_active=false` 条目仅 shadow 预测 | 覆盖 "CT 引导下穿刺病理报告"/"心电监护下手术病理记录" 两条冲突 fixture | 医生 sign-off 延迟 | 仅走 title/field 默认词表 |

Day 1 收工标准：**儿童医院完整病历重跑，ER-34 仅在真正的病理报告上出现，subtype audit 表每个 chart_document 有一行。**

### Day 2 — run manifest + dirty preflight + 最小资产化入库

| 任务 | 涉及文件 | 改动要点 | 验收 | 风险 | 回滚 |
|---|---|---|---|---|---|
| T2.1 `qc_runtime/run_manifest.py`（qc_run overlay） | 新文件 | 启动 run 时先由 `skill_run_router_service.create_skill_run*` 落一条 `review_runs` 记录，取其 `run_id` 作为 `review_run_id`；再写 qc_run overlay 的 QC 扩展字段（git_sha/branch/dirty/parser_version/prompt_version/model_name）；落 `storage/qc_runs/<qc_run_id>/run_manifest.json` | run_manifest.json 含 `review_run_id`；进度/状态仍走 `review_run_events`；`skill_runs_view` 无 schema 变更 | 无 | 关闭即回落现有 `review_runs` 单表流程 |
| T2.2 dirty preflight | `qc_runtime/dirty_preflight.py` | `run_type=demo` 时若 dirty_tree=true → 拒绝启动并给友好错误 | 演示命令在 dirty 时直接 fail | 开发侧不爽 | env `ALLOW_DIRTY_DEMO=true` 降级为 warning |
| T2.3 禁止 uvicorn --reload 污染 | `scripts/run_demo.sh` 新文件 | 用独立 worktree + 固定 SHA 跑 demo；不再共享 dev 进程 | 演示脚本冻结一个 commit 跑 | 多 worktree 切换负担 | 回到现有 dev server |
| T2.4 解析资产 JSON 落地（§2.3.1） | `chart_repository/json_store.py` | `storage/chart_assets/<storage_file_id>/{source_file.json, pages/*, documents/*, sections/*, subtype_audit/*, parser_manifest.json}` —— 文件级目录，不按 hospital/case 分层 | 跑完一份病历目录齐全；`source_file.json` 不含 case_id/hospital_id；`documents/*.json` 不内嵌 subtype_audit；case↔file 关系仍在 `review_case_files` | 磁盘权限 | 降级写 `/tmp` |
| T2.5 质控产物 JSON 落地（§2.3.2） | `chart_repository/json_store.py` + `qc_report/compiler.py` | `storage/qc_runs/<run_id>/{findings.jsonl, finding_targets.jsonl, evidence.jsonl, subtype_audit.jsonl, coverage.json, report.json}`；所有 finding 必含 `subject_type/subject_ref/finding_fingerprint` | 一份病历跑完上述 6 个文件齐；`scripts/replay_qc_run.py` 能 1:1 重建 report.json | compiler 字段缺失 | 缺字段即告警，先写旧格式 |
| T2.6 **坐标系与 source_file overlay 冻结** | `chart_parser/schema.py` + `chart_repository/schema.py` | 实现 §2.2.0 全局约定：per-page offset、`page_spans`、`source_file.storage_file_id -> files.file_id`、`qc_finding.subject_type/subject_ref`；加 Pydantic schema 强制校验 | 非法 offset / 缺 page_number / 缺 storage_file_id 的写入直接抛错 | 老路径有残留裸 offset | 新路径 only；旧路径走 legacy flag |

Day 2 收工标准：**每次 run 有完整 manifest；演示脚本和 dev 进程隔离；PDF 拆解结果和 findings 都以可迁移 JSON 存档。**

### Day 3 — micro-fixture + replay adapter + 5 个种子

| 任务 | 涉及文件 | 改动要点 | 验收 | 风险 | 回滚 |
|---|---|---|---|---|---|
| T3.1 `qc_regression/llm_replay.py` 骨架 | 新文件 | 实现 §10.2；**P0 只做 record 模式**，replay CI 模式推到 W1 | record 一次能产 trace；`QC_LLM_MODE=record` 可用 | fingerprint 漂移 | 降级 live |
| T3.2 接入 `_call_llm_raw_messages` | `backend/app/services/general_task_service.py:3829` | 在私有函数内部注入 adapter；保留签名不变；`QC_LLM_MODE` env 控制；所有上层调用者零改动 | live/record 两档回归无差异；所有现有 test 通过 | 参数遗漏 | `QC_LLM_MODE=live` 回旧行为 |
| T3.3 5 个种子 fixture | `backend/tests/fixtures/chart_qc/` | `urinalysis.json`, `ct_chest.json`, `ecg.json`, `cbc.json`, `true_pathology.json`；每份带 subtype_audit 预期 + ER-34 预期 + 冲突标题 2 例 | pytest 通过；冲突标题 fixture 全部降 unknown | fixture 太薄 | 用既有 raw 案例裁剪 |
| T3.4 **5 个 subtype 边界 fixture**（P0 版，20 个 full set 推到 W1D3） | 同上 | 覆盖 layer 1 hit / layer 2 hit / layer 1+2 conflict / unknown / true_pathology 各 1 例；脚本 `scripts/run_micro_regression.sh` | 5+5 = 10 fixture < 30 秒 | 时间压不到 | 先跑 60 秒也接受 |
| T3.5 CI/本地秒级回归入口 | `Makefile` + `.github/workflows/` | `make qc-regression` 秒级跑完 | CI 绿 | CI 额度 | 只跑本地 |
| T3.6 **`DocumentSelector` + `ChartContext` schema 冻结 + 版本号** | `chart_repository/schema.py` | 即便 W1 才有第二消费方，P0 先把 `DocumentSelector` + `ChartContext` Pydantic schema + `SKILL_CONTEXT_SCHEMA_VERSION="v1"` 冻结；breaking change 走 deprecation；禁止在 repository 层增加任何 `skill_name` 参数 | schema 文件存在；单测覆盖 selector 序列化/反序列化 | 需求变化导致早 freeze | schema v1 → v2 走 deprecation |

Day 3 收工标准：**`make qc-regression` 跑 5 份种子 + 20 个 micro 全绿；改动 ER-34 / subtype 逻辑时秒级看到结果。**

### 总回滚策略

所有 Day 1-3 功能均挂 env flag（`ER34_HARD_GATE` / `SUBTYPE_AUDIT` / `RUN_MANIFEST` / `QC_LLM_MODE`），一条命令可全退回旧行为。

---

## 13. 2 周 MVP 计划

### Week 1（W1）：资产层 + 形式质控稳定化 + evidence linker

| 日 | 里程碑 | 涉及 |
|---|---|---|
| W1D1 | chart_repository JSON store 正式化 + 读接口 ≥ 6 个 | `chart_repository/service.py` |
| W1D2 | `qc_formal/engine.py` 重写，接 checker registry | `qc_formal/` |
| W1D3 | 形式质控 15 条核心规则迁到 YAML catalog + 单元测试覆盖 | `qc_rules/catalog/` |
| W1D4 | verifier pipeline 八步完整 + quote exact match | `qc_verifier/` |
| W1D5 | report compiler 三视图骨架 + pdf_viewer_link P0（跳页） | `qc_report/` |

W1 验收：
- 一份完整病历走新链路 < 10 分钟。
- 形式质控 fail/pass/na 100% 可追回 chart_document + page。
- ER-34 / AR-01 / FPR-01 / IC-03 / DR-02 五条规则在 5 份种子病历全部正确。

### Week 2（W2）：内涵质控 + A/B + 医生 UI

| 日 | 里程碑 | 涉及 |
|---|---|---|
| W2D1 | `qc_semantic/scout.py` 原型：入院记录 bundle + 内涵 3 条规则 | `qc_semantic/` |
| W2D2 | 第 2 类 bundle：知情同意书（含手术/输血） | `qc_semantic/bundles.py` |
| W2D3 | 第 3 类 bundle：检查检验报告（异常值） | |
| W2D4 | A/B harness：同一病历跑旧链路 vs 新链路，输出 diff 报告 | `scripts/ab_compare.py` |
| W2D5 | 原文复核 UI：findings + chart_document + PDF 查看器（跳页即可） | `frontend/src/app/(reviewer)/chart-qc/[id]/` |

W2 验收：
- 3 份真实病历 A/B：新链路时间 < 旧 60%，严重误报 < 旧 30%。
- 内涵 finding 100% 带 rule_ref + 原文命中。
- 医生能在 UI 点击 finding 跳到 PDF 对应页。

---

## 14. A/B 对比指标

| # | 指标 | 计算 | P0 | 人工标注 |
|---|---|---|---|---|
| 1 | 总运行时间 | qc_run.duration_seconds | ✅ | 否 |
| 2 | 明显荒谬假阳性数 | finding 中 rule_ref 与 document 明显不匹配的数量（抽样 50） | ✅ | 是（抽样） |
| 3 | ER-34 false application | ER-34 fail 但 document 不是病理的 finding 数 | ✅ | 否（规则可判） |
| 4 | evidence quote 命中率 | quote 原文 exact match 比例 | ✅ | 否 |
| 5 | rule 引用准确率 | finding.rule_ref 是否属于 applicable rules | ✅ | 否 |
| 6 | 重大问题召回率 | 医生预标注 gold findings 命中 / 总 | ❌ P1 | 是 |
| 7 | 医生可读性评分 | 1-5 分调查 | ❌ P1 | 是 |
| 8 | needs_review 比例 | needs_review / total finding | ✅ | 否 |
| 9 | 重复 run 稳定性 | 同病历跑 3 次，finding jaccard 相似度 | ✅ | 否 |
| 10 | 人工复核耗时 | 医生 per case 平均分钟 | P1 | 是 |
| 11 | 能否点回原文 | qc_evidence 有 page_number 比例 | ✅ | 否 |
| 12 | 其他 Skill 可复用 | `ChartRepositoryService.query_documents(DocumentSelector)` 被非 QC Skill（mock 摘要 / DRG / 首页）调用次数 | P1 | 否 |

验证路径：挑 3-5 份真实病历（小、中、ICU、儿童、含病理），由一位医生产出 gold findings（指标 6/7/10），其余自动化计算。

---

## 15. 风险与反对意见

| 风险 | 缓解 |
|---|---|
| **资产化让 P0 变大** | P0 只落 JSON store，不做 DB migration；Day 2 就能跑通。全 DB 推迟到 W1D1。 |
| **形式 + 内涵分流增加复杂度** | 分流本质是拆掉现有的 2400 次混合判断。代码量总量反而下降；复杂度通过共享 Verifier + Compiler 收敛。 |
| **LLM semantic scout 漏检** | W2 内只上 3 类 bundle，与旧链路并行跑，由医生 gold 标注算召回；不达标就延迟替代旧链路。 |
| **verifier 过严 → 召回下降** | verifier 分三档（confirmed / needs_review / suppressed），needs_review 仍会给医生看；medic 不会丢问题，只会要二次确认。 |
| **OCR bbox 做不到** | P0 只要 page；P1 用文本 offset 做客户端高亮；bbox 留 P2。 |
| **时间紧重构拖死演示** | 72h P0 设计就是"演示保底"，所有新代码挂 env flag；一旦新链路异常，一行 env 回到旧链路。 |
| **医生 schema review 不足** | 形式 15 条、内涵 3 条先走，数量少易 review；每条规则 YAML 里带 `clinical_reviewer` 字段，无 reviewer 的 rule 默认 `is_active=false`。 |
| **做成大平台但短期不可用** | 所有章节都绑 P0/P1/P2；L2 资产层即便只有 JSON 也能支撑 QC；"其他 Skill 复用"只是接口预留，不做实现。 |
| **LLM replay 掩盖 prompt bug** | 每周 1 次 live run 交叉验证；prompt_version 变更强制 record，不允许直接 replay。 |
| **subtype router 规则漂移** | vocab yaml 独立 review；变动要跑 5 种子 fixture 的 subtype 回归。 |

---

## 16. 最终决策建议

### 16.1 直接结论

| 问题 | 回答 |
|---|---|
| 继续旧架构补丁？ | **不**。止血补丁只做 3 项（§12 D1）；除此以外不再围绕旧 enricher + fission 循环打补丁。 |
| 启动病历资产层重构？ | **是**。D2 起 JSON store，W1 起数据库；这是所有后续 Skill 的前置。 |
| 马上做内涵质控 semantic scout？ | **W2 做原型**，W2 末做 A/B。P0 不碰，P0 只稳住形式质控。 |

### 16.2 任务优先级

**P0 必做（72 小时内）**
- ER-34 hard gate + subtype 四层 cascade + unknown_report
- document_subtype_audit 入库（JSON 或 DB）
- run_manifest + dirty_preflight
- LLM replay adapter + 5 种子 fixture + 20 micro-fixture
- 演示脚本与 dev 进程隔离

**P1 应做（2 周内）**
- chart_repository 完整（含 DB migration）
- qc_formal 15 条核心规则全量迁移
- qc_verifier 八步 pipeline
- qc_semantic scout 3 类 bundle 原型
- qc_report 三视图 + pdf_viewer_link（跳页）
- A/B harness + 3 份真实病历人工 gold
- 原文复核 UI（跳页）

**P2 再做（MVP 之后）**
- 跨文书一致性（event_timeline / bundles）
- problem_list / document_graph
- ocr_span + bbox 精准高亮
- 其他 Skill 接入（DRG / 首页 / 摘要）
- FTS 搜索 / 医院运营统计仪表
- 形式质控规则扩展到 50+

**暂不做**
- 纯 LLM-first 端到端裁决
- LLM write/merge/retry/fission 回归 QC 主链
- 任何 subtype label 直接触发 rule 的捷径
- 大规模 bbox OCR 基建（除非第三方供给）
- 多模型集成 / 投票机制（先把单模型 replay 做好）

### 16.3 一句话方针

> **先把 PDF 变成可点回原文、可被所有 Skill 复用的结构化病历资产；形式质控 checklist-first 立即稳住，内涵质控走 semantic scout + verifier；LLM 只做识别、候选和摘要，永远不写、不合并、不裁决。**

---

## 附：验收 / 上线 Checklist

- [ ] Day 1：5 种子 fixture 的 ER-34 全部正确；儿童完整病历 ER-34 假阳归零
- [ ] Day 2：demo 脚本可在 dirty 时拒启动；一份病历产出完整 JSON 资产
- [ ] Day 3：`make qc-regression` < 60 秒，CI 绿
- [ ] W1：完整病历新链路 < 10 分钟，形式质控 15 条全 evidence 可追溯
- [ ] W2：A/B 对比 3 份病历；严重假阳 < 旧 30%；医生能点回原文
- [ ] W3+：DB migration on；qc_cross 首个 bundle（transfusion_chain）上线

---

## 17. 严苛自检与修订（2026-04-22）

> **状态：第一/第二轮评审的所有修订均已回灌正文** —— §1-§16 已经更新，不再存在"附录覆盖正文"的双口径问题。本节保留作为设计变更的追溯记录，工程师派工时**只需读正文**。
>
> 凡本节条目若与正文冲突（不应出现），一律以正文为准。

### 17.1 10 项逐检结论

| # | 自检项 | 判定 | 软肋 |
|---|---|---|---|
| 1 | checklist 是否弱化过头 | 半个问题 | 形式 QC 仍矩阵可统计；**内涵 QC 只剩 finding 列表**，"`admission_record × CR-AR-01` 月度 fail 率"做不出 |
| 2 | 内涵 QC 是否退回 section×item 机械判断 | 否，但未堵死 | `build_content_qc_bundles` 构造规则未写清；下游若偷懒会退回按 doc 遍历 |
| 3 | LLM 是否又拿回 write/merge/retry/fission | 基本否，有小口子 | "每 bundle 只调一次 LLM" 在 bundle 过长时实现方会悄悄加 chunk+merge |
| 4 | ER-34 能否挡住尿常规/CT/心电图 | 条件通过 | 前提是 title regex 无冲突；"CT 引导下穿刺病理报告"会双命中 |
| 5 | unknown_report 是否贯穿全链路 | parser 贯穿；rule/compiler 未贯穿 | `all_subtypes` 规则仍会套到 unknown；compiler 无 unknown tab；UI 无复核入口 |
| 6 | DB 是否支持点回 PDF | 字段够，语义未定义 | `start_offset/end_offset` 是相对文档还是相对 page 没规定；前端高亮不一致 |
| 7 | Chart Repository 是否可复用 | API 有，契约未验证 | 没有第二个 Skill 消费；`build_skill_context` 是空壳 |
| 8 | P0 72h 是否吃得下 | 超载约 30% | Day 1 四层 cascade + LLM adapter；Day 3 的 20 个 micro-fixture 不现实 |
| 9 | 哪些该 JSON 过渡 | 暧昧 | 原方案"audit 可 JSON 可 DB"两边都适配，反而慢；应一刀切 |
| 10 | 医生 vs 工程边界 | 标注不够 | severity / recommended_action / gold / 内涵 rule_summary 都需医生签核，原文未点名 |

### 17.2 最容易失败的 5 个点与修正（全部已回灌正文）

| # | 主题 | 回灌位置 | 状态 |
|---|---|---|---|
| F1 | P0 72h 瘦身 | §12 Day 1 T1.2 layer-3 stub；Day 3 T3.4 fixture 减至 10 | ✅ superseded |
| F2 | ER-34 title 冲突裁决 | §7.1 `match_title_hard_all` + 冲突降 unknown；§7.2 vocab YAML + specificity_rank + clinical_reviewer | ✅ superseded |
| F3 | 内涵 QC checklist-aware aggregation | §5.1 Step 2 聚合；`qc_rule` 每条都可产 `(document × rule) → status` | ✅ superseded |
| F4 | unknown_report 全链路 + offset 统一 | §2.2.0 全局约定；§2.2 D/E page_spans；§2.2 J page_number NOT NULL；§4.4 scope × unknown 行为表；§8.1 Step 4 unknown 硬规则；§9.1 `summary.unknown_documents` 必填 | ✅ superseded |
| F5 | Chart Repository contract test | §3.1 selector-based API（移除 `build_skill_context(..., skill_name)`）；§3.2 contract；§12 T3.6 schema 冻结；W1 末 mock 摘要 Skill | ✅ superseded |

> 以下详述保留作为决策日志；细节以正文为准。

#### F1. P0 72h 实际吃不下

- 风险：Day 1 subtype_router LLM layer-3 接线未就绪 → 整条 cascade 上不了线 → ER-34 gate 挂空；Day 3 的 20 个 micro-fixture 一天做不完；一项滑坡拖垮演示。
- **修正**：
  - subtype_router P0 **只做 layer 1（标题）+ layer 2（字段结构）+ layer 4（unknown 兜底）**，LLM layer-3 降级为 stub `return unknown`，推到 P1。后果正好合规：cover 不到即 unknown。
  - P0 只做 **5 个种子 fixture**，20 个 micro-fixture 推到 W1。
  - LLM replay adapter P0 只做 **骨架 + record 模式**；CI replay 模式推到 W1。

#### F2. ER-34 依赖无优先级的 title regex，在奇异标题上翻车

- 风险：现 `TITLE_HARD` 按数组顺序首命中返回，未按 specificity 排序。
  - "CT 引导下穿刺活检病理报告" 双命中
  - "心电监护下手术病理记录" 双命中
  - "超声引导下细针穿刺细胞学" 未覆盖"细胞学"
- **修正**：
  1. title 匹配改"最长匹配 + 冲突裁决"：多条命中按 `specificity_rank` 选（病理 > 影像 > 心电），同一标题冲突**直接降 unknown_report，不赌**。
  2. pathology 关键词扩到 `{病理|活检|镜下|细胞学|HE|免疫组化|标本}`。
  3. regex + specificity 抽到 `chart_parser/vocab/subtypes.yaml`，**必须医生 sign-off 后才 `is_active=true`**，未 sign-off 的条目仅 shadow 预测。

#### F3. 内涵 QC 不可统计 → 医院管理层报表做不出

- 风险：现设计内涵只有 finding 列表，无法产"本月入院记录 CR-AR-01 fail 率 18%"。产品级 blocker。
- **修正**：`qc_semantic` 输出后补一层 **checklist-aware aggregation**（非新增 LLM 调用，仅聚合）：

  ```
  for each applicable (chart_document, content_rule):
      if verifier_confirmed_finding_exists(doc, rule): status = fail
      elif needs_review_finding_exists(doc, rule):     status = needs_review
      else:                                            status = pass
  write qc_finding (status + rule_code + document_id)  # pass 也写一行
  ```

  形式和内涵都是 `(document × rule) → status` 矩阵，可直接聚合。LLM 仍 semantic-first，下游表达是 checklist-shaped，**不是机械 LLM 判断**，只是把 scout 结果映射到矩阵。

#### F4. unknown_report 未在 rule applicability / report compiler 落地

- 风险：
  - `all_subtypes` 规则对 unknown 未定义 → 默认触发 → 产出无价值 finding
  - compiler 无 unknown tab → 医生以为都识别对了
  - offset 语义未统一 → 前端高亮做不出
- **修正**：
  - `qc_verifier/rule_gate.py` 硬规则：**`document.subtype == 'unknown_report'` 时，所有 subtype-specific rule 全 `na/suppressed`；`section_only` + `unscoped` 可过；`all_subtypes` 默认 `na` 并记录原因 `unknown_subtype_skipped`**（保守派）。
  - report compiler 输出 `summary.unknown_documents[]`；UI 独立"未识别文书"栏，医生可手动指定 subtype 触发复跑。
  - **offset 统一为 per-page 相对 `pdf_page.raw_text`**。chart_document 不存自己的 offset，改存 `page_spans: [(page_number, start, end), ...]`；chart_section 同。pdf_viewer_link 只需 page + offset，前端高亮一致。

#### F5. Chart Repository 复用性无契约验证

- 风险：没有第二个消费方 → API 被 QC 独占 → 变"只给 QC 用的中间表"。
- **修正**：
  - W1 末**强制**写一个"病历摘要 mock Skill"，只调 `build_skill_context`，不碰底表。跑不通即 API 不合格。mock 不接真 LLM，返回"第一份入院记录前 200 字"即可，**目的是 contract test**。
  - P0 把 `build_skill_context` 返回结构**冻结**在 `chart_repository/schema.py` 并加版本号，breaking change 走 deprecation。

### 17.3 修正后的 P0 / P1 / P2

#### P0（72h，已瘦身）

| 任务 | 状态 |
|---|---|
| ER-34 hard gate | 保留 |
| subtype_router **layer 1/2/4**（LLM layer 3 = stub `return unknown`） | **缩** |
| `document_subtype_audit` **只走 JSON store**（不做 DB migration） | **缩** |
| unknown_report 在 rule_gate 的保守行为（subtype-specific 全 na；all_subtypes 默认 na） | **补** |
| title regex 冲突裁决 + vocab YAML + 医生 sign-off flag | **补** |
| offset 语义冻结为 per-page 相对 `pdf_page.raw_text` | **补** |
| run_manifest + dirty_preflight + demo 隔离脚本 | 保留 |
| LLM replay adapter 骨架（record 模式可用；replay CI 模式 W1 再上） | **缩** |
| 5 个种子 fixture（尿常规 / CT / 心电图 / 血常规 / 真病理） | 保留 |
| pdf_viewer_link P0：只跳页（不做 offset 高亮） | 保留 |
| `build_skill_context` 返回结构冻结 + 版本号 | **补** |

P0 **砍掉**：LLM layer-3 live 接线、20 micro-fixture、任何 DB migration、chart_repository 完整 API、qc_formal/qc_semantic/qc_report 重写。

#### P1（2 周内）

| 任务 | 新增/原有 |
|---|---|
| subtype_router LLM layer-3 上线 + vocab 医生 review pass | 原有（从 P0 下放） |
| 20 micro-fixture + CI replay 模式 | 原有（从 P0 下放） |
| chart_repository 完整 API + per-page offset 规范落地 + DB migration | 原有 + 补规范 |
| qc_formal engine 重写 + 15 条规则迁 YAML + 医生 sign-off | 原有 |
| qc_verifier 8 步 pipeline + unknown_report 行为 + `all_subtypes` 对 unknown 的默认态 | 原有 + 补 |
| **qc_semantic scout + checklist-aware aggregation** | **新增（F3）** |
| qc_report 三视图 + **unknown_documents tab** | 原有 + 补 |
| **Chart Repository contract test: mock 摘要 Skill** | **新增（F5）** |
| A/B harness + 3 份真实病历人工 gold 标注（医生） | 原有 |
| pdf_viewer_link 升级到 offset 高亮（P1 末） | 原有 |

#### P2（MVP 后）

- qc_cross（event_timeline / transfusion_chain / diagnosis_consistency）
- ocr_span + bbox 精准高亮
- 第二个真实 Skill（DRG 或首页审核）接入 chart_repository
- 形式质控规则扩展到 50+（需医生批量 sign-off）
- FTS 搜索、医院统计仪表盘

#### 暂不做（不变）

- 纯 LLM-first 裁决
- LLM write/merge/retry/fission 回主链
- subtype label 直接触发 rule 的捷径
- 多模型投票 / 多模型集成

### 17.4 医生 vs 工程边界（P0/P1 均适用）

| 只能医生定稿 | 工程先 draft，医生后 sign-off | 工程独立完成 |
|---|---|---|
| severity（critical/major/minor） | rule_summary 文本 | 数据库 schema / offset 规范 |
| recommended_action 医学表述 | subtype vocab（title 正则 + 字段关键词） | subtype_router cascade 骨架 |
| gold findings 标注（A/B 用） | 内涵 rule_pack 允许列表 | verifier pipeline 逻辑 |
| unknown 文书的人工仲裁 UI 流程 | negative_signals 词表 | replay adapter / fixture 基建 |
| ER-34 临床正负证据清单 | hard gate 条件组合（代码层） | run_manifest / dirty_preflight |

**原则**：任何规则在 `qc_rule.is_active=true` 之前必须有 `clinical_reviewer` 字段；否则只能 shadow run（写 audit，不进 compiler）。

### 17.5 对 §12 Day 1-3 的落地调整

- Day 1：**删除** T1.2 中的 layer-3 LLM 接线；layer-3 仅留 `return unknown` 占位。audit 表 **只走 JSON**，删除 "alembic upgrade head" 验收项。
- Day 1：**新增** T1.6 title 冲突裁决 + specificity_rank + vocab YAML `is_active` flag。
- Day 2：**新增** T2.6 offset 语义冻结到 `chart_parser/schema.py` 文档；所有 page_spans/section_spans 用 per-page offset。
- Day 3：micro-fixture 目标从 20 个**降至 5 个种子 + 5 个 subtype 边界**；20 个完整版推到 W1D3。
- Day 3：**新增** T3.6 `build_skill_context` schema 冻结 + 版本号（即便 W1 才有第二消费方，schema 先定死）。

### 17.6 第二轮评审修订已落位主方案（2026-04-22 追加）

本轮评审（参见 reviewer 反馈原文）指出 5 项问题，**均已直接改入主方案相应段落**，不再仅保留在 §17 附录。原主方案与本节若有冲突，以主方案为准；此处仅列修订索引便于追溯。

| 评审项 | 原文位置 | 主方案落位 | 修订内容摘要 |
|---|---|---|---|
| [P1] 迁移锚点不存在 | §11.1 | **§11.1 已按真实锚点重写** | `document_section_llm_classifier.py` + `document_section_service.py`；`general_task_service.py::_call_llm_raw_messages`（第 3829 行，私有）；`skill_run_router_service.py::create_skill_run/create_skill_run_stream`（入口 `api/v1/skill_runs.py` + `api/v1/reviews.py`）；删除不存在的 `chat.py::_start_skill_run` 引用 |
| [P1] `source_file` 与 `files` 脱节 | §2.2 A 表 | **§2.2.0 + §2.2 A 重写** | `source_file` 明确为 `files` 的领域 overlay；通过 `storage_file_id -> files.file_id` 外键指向 binary；`file_hash/storage_path/object_url` 全部删除——从 `files.file_sha256/stored_path` 读；`review_case_files`/预览/权限/审计继续走现有体系 |
| [P1] offset 坐标系未定义 | §2.2 D/E/J 表 | **§2.2.0 全局约定 + §2.2 D/E/J 重写** | 全局硬规则：所有 offset 一律 per-page 相对 `pdf_page.raw_text`；`chart_document/chart_section` 用 `page_spans JSONB`，不存裸 offset；`qc_evidence.page_number` 升为必填；`pdf_viewer_link` 签名为 `(source_file_id, page_number[, start_offset, end_offset])` |
| [P2] JSON 过渡契约不完整 | §2.3 | **§2.3 已拆为 §2.3.1/2.3.2/2.3.3** | 新增 `storage/qc_runs/<run_id>/{run_manifest.json, findings.jsonl, finding_targets.jsonl, evidence.jsonl, subtype_audit.jsonl, coverage.json, report.json}` 完整资产契约；附幂等 key、版本号、回放脚本 `scripts/replay_qc_run.py` 验收标准 |
| [P2] `qc_finding` 主体建模过窄 | §2.2 I 表 | **§2.2 I 重写 + 新增 I2 表** | `qc_finding` 增 `subject_type (document/section/bundle/case)` + `subject_ref JSONB` + `finding_fingerprint` 幂等键；新增 `qc_finding_targets` N:M 关联表承载 bundle/cross-doc 多文书关系；`chart_document_id/chart_section_id` 保留为 denormalized 快路径 |

**同步派生的主方案改动**：
- §2.4 索引表：加 `(subject_type)` / `(qc_run_id, finding_fingerprint) UNIQUE` / `(source_file_id, page_number)` / `finding_targets` 索引。
- §12 Day 2 新增 T2.6 "坐标系与 source_file overlay 冻结"：落地 `chart_parser/schema.py` + `chart_repository/schema.py`，Pydantic 强校验。
- §12 Day 1 T1.2 改引用 `document_section_llm_classifier.py`；Day 3 T3.2 改引用 `_call_llm_raw_messages` 第 3829 行。

**结果**：本文档从"好想法集合"推进到"贴着当前仓库、明天就能拆任务"的可执行蓝图。派工时只读主方案即可；§17 保留作为设计变更的追溯记录。

### 17.7 第三轮评审修订已全部回灌正文（2026-04-22 追加）

reviewer 在本轮指出：§17 修正需要直接改入正文并把旧条目标记为 superseded，且提出两项新的 P1 必改 + 两项 P2 优化。全部处理如下：

| # | 评审项 | 主方案落位 | 状态 |
|---|---|---|---|
| 1 | §17 修正需要回灌正文，不能靠附录覆盖 | §1.3 / §3 / §4.4 / §5.1 / §7.1-7.2 / §8.1 / §9.1 / §11.1 / §12 Day 1-3 全部改写；§17.2 顶部加 superseded 映射表 | ✅ 完成 |
| 2 | `qc_run` 不要平行复制 `review_runs` | §2.2.0 新增第 4 条硬规则：qc_run 是 review_runs 的 overlay；§2.2 H 重写为含 `review_run_id -> review_runs.run_id` + 仅 QC 扩展字段；§11.1 迁移表补充 review_runs/review_run_events/skill_runs_view 保留说明；§12 T2.1 改为 "先落 review_runs，再写 qc_run overlay"；§2.3.2 `run_manifest.json` 注释指明 `review_run_id` 是真相源 | ✅ 完成 |
| 3 | `build_skill_context(case_id, skill_name)` 太高层 | §3.1 改为 selector-based：`query_documents(DocumentSelector) -> ChartContext`；skill→selector 映射移到 `qc_runtime/skill_adapter.py`（§11.2 包目录已加）；显式声明移除原 `build_skill_context(..., skill_name)` | ✅ 完成 |
| 4 | `applicable_subtypes` × `applicability_scope` 重复表达 | §2.2 G 加 `qc_rule_subtype_consistency` CHECK 约束；§4.4 表新增一列 `applicable_subtypes` 取值约束，明确只在 `listed_subtypes` 非空、其他 scope 必须 NULL；顶部补"表达收敛"说明 | ✅ 完成 |
| 5 | 更多复用 Skill contract test | §3.2 contract 段保留 mock 摘要 Skill 作为 W1 末硬验收；P2 再引入第二个真实 Skill（DRG / 首页） | 部分（P2 事项已在 §17.3 P2 列表） |

**派工唯一来源**：正文（§1-§16）。§17 仅用作设计变更日志。
