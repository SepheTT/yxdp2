# PDF 病历资产化数据库模型

> 日期：2026-04-22
> 范围：**仅数据资产层**。不讨论 LLM prompt、subtype 路由策略、QC 触发逻辑、verifier 判定。
> 关联：本文是 `chart-qc-v2-foundation-redesign-2026-04-22.md` §2 的独立、完整版；若两者冲突以本文为准。

---

## 0. 设计边界与硬性约束

**目标** = 让 PDF 病历可"**资产化**"——任何上层 Skill（QC、DRG、首页审核、摘要、问答）都能：

1. 找到原始 PDF 并调出任一页。
2. 读该页的原始文本 / OCR 文本 / 页图 / bbox。
3. 读"**文书粒度**"的 chart_document（如入院记录、某份 CT 报告）。
4. 读"**段落粒度**"的 chart_section（如"主诉""诊疗计划"）。
5. 从任一 chart_document / chart_section / finding / evidence **一键跳回 PDF 页码 + 文本偏移 + bbox**。
6. 追溯每一次 run（谁在什么 parser 版本下产的这份资产）。
7. 任何 finding 的 evidence quote 都能通过 exact match 在原文命中并落回具体的 (page, offset) 甚至 (bbox)。
8. 多 Skill 复用同一份资产，不重复 OCR / 不重复 split。

**硬性约束（不可破）**：

| # | 约束 | 原因 |
|---|---|---|
| C1 | `source_file` 是 `files` 表（`database_pg.py:219`）的**纯文件级 overlay**；不承载病例归属、不承载 hospital 归属 | 二进制/权限/预览/审计/`review_case_files` 已在 `files` 上运行；case↔file 关系由 `review_case_files` 独立表达 |
| C2 | `qc_run` 是 `review_runs`（`database_pg.py:495`）的**运行 overlay**，不复制生命周期字段 | 进度流/ACL/aggregated_findings/trace 已在 `review_runs` 上运行 |
| C3 | **所有 offset 一律 per-page**，相对 `pdf_page.raw_text` | 单一坐标系；跨页 offset 无法稳定定位 |
| C4 | `chart_document` / `chart_section` 不存裸 offset，只存 `page_spans JSONB` | 多页文书用一组 (page, start, end) 清晰表达 |
| C5 | `qc_evidence.page_number` NOT NULL 且 `(source_file_id, page_number)` **复合外键**锚到 `pdf_page`；viewer 只认 page 级坐标 | 证据必须落在真实页面上——前置到数据层，而不是靠应用层自觉 |
| C6 | `qc_finding` 必须显式 `subject_type` + `subject_ref`；bundle/cross-doc 用 `qc_finding_targets` 表达 | 单文书 finding 和 bundle finding 不能用同一列隐式混用 |
| C7 | `qc_rule.applicable_subtypes` 与 `applicability_scope` 由 DB CHECK 约束收敛为单一真相 | 消除 "`[]` vs `NULL` 表示 all" 的三态歧义 |
| C8 | Skill 只能通过 selector 读 | Repository 层不感知 skill 名称；新增 Skill 不改底层 |
| C9 | `pdf_page` DB CHECK 强制 `raw_text IS NOT NULL OR ocr_text IS NOT NULL`；写入层空串统一归 NULL | 后续 page_spans / evidence / viewer / FTS 都以页文本为锚点；空页直接拒绝入库 |
| C10 | `chart_document` 不以 `text_hash` 做唯一键；实例级唯一改用 `(source_file_id, start_page, end_page, normalized_title)` | 病历中模板化检查单 / 重复打印 / 阶段性同正文记录是合法的；以 text_hash 去重会折叠合法文书 |

---

## 1. ER 图（文字版）

```
                  【现有真相源，不新建】
                  ┌───────────────────┐
                  │   files           │   (binary / 权限 / 预览 / 审计)
                  │   pk: file_id     │   (database_pg.py:219)
                  └────────┬──────────┘
                           │  1:N
                           ▼                             【现有案例关系】
                  ┌───────────────────┐  N:M  ┌───────────────────┐
                  │   source_file     │◀─────▶│ review_case_files │  ── review_cases
                  │   (pure file      │       │   (file_id,       │     (case_id, hospital_id, ...)
                  │    overlay)       │       │    case_id, ...)  │
                  │   UNIQUE(         │       │   database_pg.py: │
                  │    storage_file_id)│      │   484             │
                  │                   │       │                   │
                  └────────┬──────────┘       └───────────────────┘
                           │  NO case_id / hospital_id ON source_file
                           │  案例归属 via review_case_files.file_id = source_file.storage_file_id
                           │
┌──────────────────────────┼───────────────────────────────────────┐
│                    【L2 资产层：新表】                            │
│                          │                                       │
│    ├─ 1:N ─▶  pdf_page                                           │
│    │             pk: id                                          │
│    │             UNIQUE (source_file_id, page_number)            │  ← 供 qc_evidence 复合 FK
│    │             CHECK raw_text IS NOT NULL OR ocr_text NOT NULL │
│    │             │                                               │
│    │             └─ 1:N ─▶  ocr_span   (P1/P2)                   │
│    │                                                             │
│    └─ 1:N ─▶  chart_document                                     │
│                   pk: id                                         │
│                   page_spans: JSONB                              │
│                   UNIQUE (source_file_id, start_page,            │
│                           end_page, normalized_title)            │  ← 实例级
│                   INDEX  (source_file_id, text_hash)             │  ← 候选去重（非唯一）
│                   │                                              │
│                   ├─ 1:N ─▶  chart_section                       │
│                   │             pk: id                           │
│                   │             page_spans: JSONB                │
│                   │                                              │
│                   └─ 1:1 ─▶  document_subtype_audit              │
│                                 pk: id                           │
└──────────────────────────────────────────────────────────────────┘

                  【现有真相源，不新建】
                  ┌───────────────────────┐
                  │   review_runs         │   (生命周期 / 进度 / trace / ACL)
                  │   pk: run_id          │   (database_pg.py:495)
                  │                       │
                  │   review_run_events   │   (进度事件流)
                  └──────────┬────────────┘
                             │  1:1
                             ▼
┌──────────────────────────────────────────────────────────────────┐
│                    【L3 质控产物层：新表】                        │
│                                                                  │
│  qc_run (overlay)  ◀── review_run_id → review_runs.run_id       │
│    pk: id                                                        │
│    │                                                             │
│    ├─ 1:N ─▶  qc_finding                                         │
│    │             pk: id                                          │
│    │             subject_type/subject_ref                        │
│    │             │                                               │
│    │             ├─ 1:N ─▶  qc_evidence                          │
│    │             │             pk: id                            │
│    │             │             FK (source_file_id, page_number)  │
│    │             │             ──▶ pdf_page (复合外键强约束)     │
│    │             │                                               │
│    │             ├─ N:M ─▶  qc_finding_targets ◀─▶ chart_document│
│    │             │             (bundle/cross-doc finding)        │
│    │             │                                               │
│    │             └─ N:1 ─▶  qc_rule (rule_id)                    │
│    │                                                             │
│    └─ 1:N ─▶  qc_run_coverage   (P1，可选)                       │
│                                                                  │
│  qc_rule (独立生命周期)                                           │
│    pk: id                                                        │
└──────────────────────────────────────────────────────────────────┘
```

**反向可达链路**（从 finding 点回 PDF）：
```
qc_evidence (page_number, start_offset, end_offset)
  → pdf_page (source_file_id, page_number)
    → source_file.storage_file_id
      → files.stored_path / storage_key
        → 前端 PDF viewer(file_id, page, start, end[, bbox])
```

---

## 2. P0 最小表（72h 内必须落地）

> P0 策略：**只落 6 张核心表**——`source_file / pdf_page / chart_document / chart_section / document_subtype_audit / qc_rule`。
> `qc_run / qc_finding / qc_finding_targets / qc_evidence` 也属 P0 语义，但推荐 P0 先走 JSON 过渡（见 §5），W1 再上 DDL。

### 2.1 DDL

```sql
-- ============================================================
-- 前置扩展
-- ============================================================
CREATE EXTENSION IF NOT EXISTS pgcrypto;    -- gen_random_uuid()

-- ============================================================
-- A. source_file —— files 的纯文件级 overlay
-- 不承载 case_id / hospital_id / patient_id。案例归属 via review_case_files。
-- ============================================================
CREATE TABLE source_file (
  id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  storage_file_id TEXT NOT NULL REFERENCES files(file_id),   -- C1: 指向二进制真相源
  page_count      INT,
  parse_status    TEXT NOT NULL DEFAULT 'pending',            -- pending|parsing|ok|failed
  parser_version  TEXT,                                       -- e.g. 'parser-v0.3.1'
  schema_version  TEXT NOT NULL DEFAULT 'v1',
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
  deleted_at      TIMESTAMPTZ,
  CONSTRAINT source_file_parse_status_ck CHECK (parse_status IN ('pending','parsing','ok','failed')),
  -- 一个 files.file_id 只对应一条文件级 overlay（可被多个 case 通过 review_case_files 复用 / 重绑 / 回放）
  CONSTRAINT uq_source_file_storage UNIQUE (storage_file_id)
);
CREATE INDEX idx_source_file_storage ON source_file(storage_file_id);
-- 查 "某 case 的 source_file"：
--   SELECT sf.* FROM source_file sf
--   JOIN review_case_files rcf ON rcf.file_id = sf.storage_file_id
--   WHERE rcf.case_id = $1;

-- ============================================================
-- B. pdf_page —— 每一页的原始/OCR 文本
-- C5 + C9: UNIQUE 命名约束以便被 qc_evidence 复合 FK 引用；
--          CHECK 强制至少一种文本锚点非空。
-- ============================================================
CREATE TABLE pdf_page (
  id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id       UUID NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  page_number          INT NOT NULL,                          -- 1-based
  raw_text             TEXT,                                  -- PDF text layer（可能 NULL，但见下 CHECK）
  ocr_text             TEXT,                                  -- OCR 产物（可能 NULL，但见下 CHECK）
  text_layer_available BOOLEAN NOT NULL DEFAULT false,
  width                NUMERIC,                               -- 逻辑像素
  height               NUMERIC,
  page_image_path      TEXT,                                  -- P1 填
  created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT pdf_page_number_ck CHECK (page_number >= 1),
  -- C9: 至少一种文本非空；写入层必须把空串 / 纯空白统一归 NULL 再入库
  CONSTRAINT pdf_page_has_text_ck CHECK (raw_text IS NOT NULL OR ocr_text IS NOT NULL),
  -- C5: 作为 qc_evidence 复合 FK 的被引用目标（FK 要求 UNIQUE 常量，不能只是 UNIQUE INDEX）
  CONSTRAINT uq_pdf_page_file_number UNIQUE (source_file_id, page_number)
);

-- ============================================================
-- D. chart_document —— 拆解后的"文书实例"
-- C10: 不以 text_hash 做唯一键（合法重复正文不少见）；
--      实例级唯一改用 (source_file_id, start_page, end_page, normalized_title)。
-- ============================================================
CREATE TABLE chart_document (
  id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_file_id   UUID NOT NULL REFERENCES source_file(id) ON DELETE CASCADE,
  document_type    TEXT NOT NULL,                            -- admission_record / discharge_record / examination_report / ...
  document_subtype TEXT,                                     -- pathology_report / lab_report / unknown_report / NULL
  document_title   TEXT,                                     -- 原始标题
  normalized_title TEXT NOT NULL,                            -- 归一化后；作为实例级唯一键的一部分，不允许 NULL（无标题归 '')
  start_page       INT NOT NULL,
  end_page         INT NOT NULL,
  page_spans       JSONB NOT NULL,                           -- C4: 见 §4.1
  issued_at        TIMESTAMPTZ,                              -- 文书自身时间戳（报告时间 / 病程时间）；P1 用于 cross-doc timeline
  text_hash        TEXT,                                     -- sha256(规范化全文) 候选去重/检索用，**不做唯一**
  confidence       NUMERIC,
  parser_version   TEXT NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT chart_document_page_ck CHECK (start_page <= end_page AND start_page >= 1)
);
CREATE INDEX idx_chart_doc_file ON chart_document(source_file_id);
CREATE INDEX idx_chart_doc_type ON chart_document(document_type, document_subtype);
CREATE INDEX idx_chart_doc_issued ON chart_document(issued_at);

-- 实例级唯一（C10）：同一 PDF 内同页段+同标题视为同一实例；允许两份"正文完全一样但页段不同"的报告共存
CREATE UNIQUE INDEX ux_chart_doc_instance
  ON chart_document(source_file_id, start_page, end_page, normalized_title);

-- text_hash 仅作候选去重索引，支持 "是否已有正文相同的候选" 查询，不是唯一
CREATE INDEX idx_chart_doc_text_hash ON chart_document(source_file_id, text_hash)
  WHERE text_hash IS NOT NULL;

-- ============================================================
-- E. chart_section —— 文书内的段落
-- ============================================================
CREATE TABLE chart_section (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  chart_document_id UUID NOT NULL REFERENCES chart_document(id) ON DELETE CASCADE,
  section_name      TEXT,                                    -- 原始标题，如 "主诉"
  section_type      TEXT,                                    -- 标准化：chief_complaint / present_illness / ...
  section_order     INT NOT NULL,                            -- 文书内顺序（便于 UI 按序展示）
  text              TEXT NOT NULL,
  page_spans        JSONB NOT NULL,                          -- C4: 见 §4.1
  confidence        NUMERIC,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX idx_section_doc ON chart_section(chart_document_id, section_order);
CREATE INDEX idx_section_type ON chart_section(section_type);

-- ============================================================
-- F. document_subtype_audit —— 可追溯的 subtype 决策链
-- ============================================================
CREATE TABLE document_subtype_audit (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  chart_document_id   UUID NOT NULL REFERENCES chart_document(id) ON DELETE CASCADE,
  raw_candidate_type  TEXT,                                  -- splitter 阶段猜测
  rule_based_subtype  TEXT,                                  -- 规则级联结果
  llm_raw_subtype     TEXT,                                  -- 轻量 LLM 输出
  final_subtype       TEXT NOT NULL,                         -- 最终写入 chart_document.document_subtype
  confidence          NUMERIC,
  positive_evidence   JSONB,                                 -- 见 §4.2
  negative_evidence   JSONB,                                 -- 同上
  applied_gate        TEXT,                                  -- title_hard | field_struct | llm | unknown | title_conflict
  suppressed_reason   TEXT,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_subtype_audit_doc ON document_subtype_audit(chart_document_id);

-- ============================================================
-- G. qc_rule —— 规则目录（独立生命周期；也供非 QC Skill 复用）
-- ============================================================
CREATE TABLE qc_rule (
  id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  rule_code           TEXT NOT NULL UNIQUE,                  -- ER-34 / AR-01 / IC-03 ...
  rule_name           TEXT NOT NULL,
  qc_type             TEXT NOT NULL,                         -- form_qc | content_qc | cross_document_qc
  document_type       TEXT,
  applicability_scope TEXT NOT NULL,                         -- all_subtypes | listed_subtypes | section_only | unscoped
  applicable_subtypes JSONB,                                 -- C7: 仅 listed_subtypes 非空
  severity            TEXT NOT NULL,                         -- critical | major | minor
  rule_summary        TEXT NOT NULL,
  evidence_policy     TEXT NOT NULL,                         -- required | preferred | optional
  rule_version        TEXT NOT NULL,
  clinical_reviewer   TEXT,                                  -- 医生签核人
  is_active           BOOLEAN NOT NULL DEFAULT false,
  created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_rule_qc_type_ck CHECK (qc_type IN ('form_qc','content_qc','cross_document_qc')),
  CONSTRAINT qc_rule_scope_ck   CHECK (applicability_scope IN ('all_subtypes','listed_subtypes','section_only','unscoped')),
  CONSTRAINT qc_rule_severity_ck CHECK (severity IN ('critical','major','minor')),
  CONSTRAINT qc_rule_evpolicy_ck CHECK (evidence_policy IN ('required','preferred','optional')),
  -- C7 核心：subtype 数组与 scope 一致
  CONSTRAINT qc_rule_subtype_consistency CHECK (
    (applicability_scope = 'listed_subtypes'
      AND applicable_subtypes IS NOT NULL
      AND jsonb_typeof(applicable_subtypes) = 'array'
      AND jsonb_array_length(applicable_subtypes) > 0)
    OR (applicability_scope <> 'listed_subtypes' AND applicable_subtypes IS NULL)
  ),
  -- 没医生签核不得启用
  CONSTRAINT qc_rule_signoff_gate CHECK (is_active = false OR clinical_reviewer IS NOT NULL)
);
CREATE INDEX idx_rule_type_doc ON qc_rule(qc_type, document_type);
CREATE INDEX idx_rule_active ON qc_rule(is_active) WHERE is_active = true;
```

### 2.2 字段说明要点

| 表 | 字段 | 说明 |
|---|---|---|
| source_file | `storage_file_id` | 必须 FK 到 `files.file_id`，binary 永不在 overlay 层重复落盘；UNIQUE（每个 file_id 只一条 overlay）|
| source_file | —— | **不存 `case_id` / `hospital_id` / `patient_id`**。案例归属通过 `review_case_files.file_id = source_file.storage_file_id` 反查（C1）|
| source_file | `parser_version` | 每次重解析会变；旧 Skill 可 pin 老版本读旧资产 |
| source_file | `parse_status` | 状态机：pending → parsing → (ok\|failed)；worker 写 |
| pdf_page | `raw_text` / `ocr_text` | 至少一个非空（C9 DB CHECK 强制）；写入层空串归 NULL 再入库 |
| pdf_page | `text_layer_available` | 区分 "PDF 自带文本层" vs "纯扫描件" |
| pdf_page | `(source_file_id, page_number)` | 命名 UNIQUE 约束，供 qc_evidence 复合 FK 引用（C5）|
| chart_document | `normalized_title` | NOT NULL；无标题归 `''`。作为实例级唯一键的一部分 |
| chart_document | `page_spans` | 见 §4.1；跨页文书按页切片记录每页 offset |
| chart_document | `text_hash` | sha256(trim+collapse_ws(正文))，**仅做候选去重索引**，不做唯一（C10）|
| chart_document | 实例级唯一 | `(source_file_id, start_page, end_page, normalized_title)`；允许两份"正文相同但页段不同"的合法重复 |
| chart_document | `issued_at` | 文书时间戳（报告时间/病程记录时间）；允许 NULL；P1 timeline 依赖 |
| chart_section | `section_order` | 文书内顺序；UI 按此渲染侧边栏 |
| chart_section | `page_spans` | 同 chart_document；section 可能跨页 |
| document_subtype_audit | `applied_gate` | `title_hard` / `field_struct` / `llm` / `title_conflict` / `unknown`——落决策链节点 |
| document_subtype_audit | `positive_evidence` / `negative_evidence` | JSONB 数组，每元素形如 `{source, quote, page}`；见 §4.2 |
| qc_rule | `rule_version` | 规则本身的版本；与 `source_file.parser_version` 独立 |

---

## 3. P1 扩展表（2 周内）

### 3.1 DDL

```sql
-- ============================================================
-- C. ocr_span —— 每页的 OCR token + bbox（bbox 精准高亮前提）
-- ============================================================
CREATE TABLE ocr_span (
  id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  page_id       UUID NOT NULL REFERENCES pdf_page(id) ON DELETE CASCADE,
  reading_order INT NOT NULL,                            -- 同页内阅读顺序
  text          TEXT NOT NULL,
  bbox_x1       NUMERIC, bbox_y1 NUMERIC,
  bbox_x2       NUMERIC, bbox_y2 NUMERIC,
  confidence    NUMERIC,
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX ux_ocr_span_page_order ON ocr_span(page_id, reading_order);
CREATE INDEX idx_ocr_span_bbox ON ocr_span USING gist (
  box(point(bbox_x1, bbox_y1), point(bbox_x2, bbox_y2))
);  -- P2 真正用 GiST 才建

-- ============================================================
-- H. qc_run —— review_runs 的运行 overlay
-- ============================================================
CREATE TABLE qc_run (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  review_run_id     TEXT NOT NULL UNIQUE REFERENCES review_runs(run_id) ON DELETE CASCADE,  -- C2
  source_file_id    UUID NOT NULL REFERENCES source_file(id),
  run_type          TEXT NOT NULL,                       -- formal | content | cross | full | replay
  parser_version    TEXT,
  schema_version    TEXT,
  rulebase_version  TEXT,
  prompt_version    TEXT,
  model_name        TEXT,
  git_sha           TEXT,
  branch            TEXT,
  dirty_tree        BOOLEAN,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_run_type_ck CHECK (run_type IN ('formal','content','cross','full','replay'))
  -- NOTE: 生命周期字段（status/started_at/ended_at/duration/final_outcome/
  --       aggregated_findings_json/derived_views/trace_json/cancel_requested_at）
  --       全部继续读写 review_runs；进度事件走 review_run_events。
);
CREATE INDEX idx_qc_run_source ON qc_run(source_file_id);

-- ============================================================
-- I. qc_finding —— 显式 subject 建模
-- ============================================================
CREATE TABLE qc_finding (
  id                    UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  qc_run_id             UUID NOT NULL REFERENCES qc_run(id) ON DELETE CASCADE,
  source_file_id        UUID NOT NULL REFERENCES source_file(id),
  subject_type          TEXT NOT NULL,                   -- document | section | bundle | case
  subject_ref           JSONB NOT NULL,                  -- 见 §4.3
  -- denormalized 快路径（subject_type in ('document','section') 时填；bundle/case 必须 NULL）
  chart_document_id     UUID REFERENCES chart_document(id),
  chart_section_id      UUID REFERENCES chart_section(id),
  rule_id               UUID REFERENCES qc_rule(id),
  rule_code             TEXT NOT NULL,                   -- 冗余，便于报表不 JOIN
  qc_type               TEXT NOT NULL,
  finding_title         TEXT NOT NULL,
  finding_detail        TEXT,
  severity              TEXT NOT NULL,
  status                TEXT NOT NULL,                   -- fail | pass | na | blocked
  confidence            NUMERIC,
  verifier_status       TEXT NOT NULL,                   -- confirmed | needs_review | suppressed
  finding_fingerprint   TEXT,                            -- 见 §4.4
  created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_finding_subject_ck  CHECK (subject_type IN ('document','section','bundle','case')),
  CONSTRAINT qc_finding_status_ck   CHECK (status IN ('fail','pass','na','blocked')),
  CONSTRAINT qc_finding_verifier_ck CHECK (verifier_status IN ('confirmed','needs_review','suppressed')),
  CONSTRAINT qc_finding_severity_ck CHECK (severity IN ('critical','major','minor')),
  -- denormalized 快路径与 subject_type 一致
  CONSTRAINT qc_finding_denorm_ck CHECK (
    (subject_type = 'document' AND chart_document_id IS NOT NULL AND chart_section_id IS NULL)
    OR (subject_type = 'section' AND chart_document_id IS NOT NULL AND chart_section_id IS NOT NULL)
    OR (subject_type IN ('bundle','case') AND chart_document_id IS NULL AND chart_section_id IS NULL)
  )
);
CREATE INDEX idx_finding_run ON qc_finding(qc_run_id);
CREATE INDEX idx_finding_doc ON qc_finding(chart_document_id);
CREATE INDEX idx_finding_subject ON qc_finding(subject_type);
CREATE INDEX idx_finding_rule ON qc_finding(rule_code);
CREATE UNIQUE INDEX ux_finding_dedup ON qc_finding(qc_run_id, finding_fingerprint)
  WHERE finding_fingerprint IS NOT NULL;

-- ============================================================
-- I2. qc_finding_targets —— bundle / cross-doc 的 N:M 主体
-- ============================================================
CREATE TABLE qc_finding_targets (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id        UUID NOT NULL REFERENCES qc_finding(id) ON DELETE CASCADE,
  chart_document_id UUID NOT NULL REFERENCES chart_document(id),
  role              TEXT NOT NULL,                       -- primary | related | contradicting | context
  note              TEXT,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_finding_targets_role_ck CHECK (role IN ('primary','related','contradicting','context'))
);
CREATE UNIQUE INDEX ux_ft_unique ON qc_finding_targets(finding_id, chart_document_id, role);
CREATE INDEX idx_ft_doc ON qc_finding_targets(chart_document_id);

-- ============================================================
-- J. qc_evidence —— page-level anchor；必填 page_number
-- C5: 复合外键 (source_file_id, page_number) 强约束到 pdf_page，
--     不允许写入"页不存在"的 evidence。
-- ============================================================
CREATE TABLE qc_evidence (
  id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  finding_id        UUID NOT NULL REFERENCES qc_finding(id) ON DELETE CASCADE,
  source_file_id    UUID NOT NULL REFERENCES source_file(id),
  page_number       INT NOT NULL,                        -- C5
  chart_document_id UUID REFERENCES chart_document(id),
  chart_section_id  UUID REFERENCES chart_section(id),
  quote_text        TEXT NOT NULL,
  start_offset      INT,                                 -- C3: 相对 pdf_page(source_file_id,page_number).raw_text
  end_offset        INT,
  bbox              JSONB,                               -- {x1,y1,x2,y2}；P2 由 ocr_span 对齐
  evidence_type     TEXT NOT NULL,                       -- positive | negative | context
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  CONSTRAINT qc_evidence_type_ck CHECK (evidence_type IN ('positive','negative','context')),
  CONSTRAINT qc_evidence_offset_ck CHECK (
    (start_offset IS NULL AND end_offset IS NULL)
    OR (start_offset IS NOT NULL AND end_offset IS NOT NULL AND start_offset <= end_offset)
  ),
  -- C5: page_number 必须指向真实存在的 pdf_page；ON DELETE RESTRICT 防止误删页导致证据断链
  CONSTRAINT qc_evidence_page_fk
    FOREIGN KEY (source_file_id, page_number)
    REFERENCES pdf_page (source_file_id, page_number)
    ON DELETE RESTRICT
    DEFERRABLE INITIALLY DEFERRED                         -- 允许同事务内先写 page 再写 evidence
);
CREATE INDEX idx_evidence_finding ON qc_evidence(finding_id);
CREATE INDEX idx_evidence_page ON qc_evidence(source_file_id, page_number);
```

### 3.2 P1 其他可选

| 表 | 用途 | 是否必须 |
|---|---|---|
| `qc_run_coverage` | run 级 coverage summary（rule_families_checked/docs_covered）| 可直接挂 `qc_run.coverage_json JSONB`，不一定建表 |
| `chart_document_link` | 文书之间的语义关联（同意书↔手术记录）| P1 末 / P2 初 |
| `event_timeline` | cross-doc QC 用的事件轴 | P2，见 §3.3 |

---

## 4. JSON 字段规范

### 4.1 `page_spans` — 跨页文本区间

**用在** `chart_document` 和 `chart_section`。

```json
[
  {"page_number": 45, "start_offset": 0,    "end_offset": 1200},
  {"page_number": 46, "start_offset": 0,    "end_offset": 340}
]
```

- 必须是数组；至少一个元素。
- 每元素字段：`page_number` (int ≥ 1), `start_offset` (int ≥ 0), `end_offset` (int ≥ start_offset)。
- offset 相对 `pdf_page(source_file_id, page_number).raw_text`。
- 同文书内 `page_number` 单调递增；不允许同页多片（同页多片改用多条 `chart_section`）。
- 重建全文：`''.join(pdf_page.raw_text[s.start:s.end] for s in page_spans)`。

**推荐的 pydantic 校验器**：

```python
class PageSpan(BaseModel):
    page_number: int = Field(ge=1)
    start_offset: int = Field(ge=0)
    end_offset: int
    @model_validator(mode='after')
    def _check(self):
        assert self.end_offset >= self.start_offset
        return self
```

### 4.2 `positive_evidence` / `negative_evidence`（document_subtype_audit）

```json
[
  {"source": "title_hard",    "quote": "病理诊断报告", "page": 45},
  {"source": "field_struct",  "quote": "镜下所见",     "page": 45}
]
```

- `source` 枚举：`title_hard` / `field_struct` / `llm` / `negative_signal` / `manual`。
- `quote` 必须是原文片段；`page` 可选（但推荐必填便于回跳）。

### 4.3 `subject_ref`（qc_finding）

**按 `subject_type` 分类**：

```json
// document
{"chart_document_id": "c1a2..."}

// section
{"chart_document_id": "c1a2...", "chart_section_id": "s3e4..."}

// bundle
{"bundle_name": "transfusion_chain",
 "chart_document_ids": ["d1...", "d2...", "d3..."]}

// case
{"case_id": "CASE-2026-00123"}
```

- 强校验见 `qc_finding_denorm_ck`。
- bundle 时仍然落 `qc_finding_targets` 每条 `chart_document_id` + `role`，便于 JOIN；`subject_ref` 是规范化快照。

### 4.4 `finding_fingerprint`（幂等 / 去重）

```
fingerprint = sha256_hex(
    rule_code
    || '|' || subject_type
    || '|' || canonical_json(subject_ref)          -- 键排序
    || '|' || canonical_join(sorted(evidence.quote_text for e in evidences))
)
```

- 同一 `qc_run_id` 内重复写入直接忽略（由 `ux_finding_dedup` 唯一约束保证）。
- 跨 run 不去重（因为 rule_version / parser_version 可能已变）。

### 4.5 `bbox`（qc_evidence）

```json
{"x1": 123.4, "y1": 240.0, "x2": 556.8, "y2": 262.5}
```

- 单位与 `pdf_page.width/height` 一致（逻辑像素，通常 PDF point）。
- P0 允许 NULL；P1 起若 ocr_span 可用则自动回填。

---

## 5. 无 DB 过渡：JSON 文件结构

P0 若不立即上 migration，用 `chart_repository/json_store.py`。字段名 **必须**与未来 DB 列一致，便于 `INSERT ... SELECT from jsonb` 一次性迁移。

**目录分两区**：`chart_assets/` 按文件组织（与 `source_file` 是文件级 overlay 的语义一致），**不再按 hospital/case 分层**；case→file 关系由 `review_case_files` 存储。

```
storage/
├── chart_assets/
│   └── <storage_file_id>/                          # = files.file_id（文件级，无 hospital/case 分层）
│       ├── source_file.json                        # 表 A 一条记录（不含 case_id/hospital_id）
│       ├── parser_manifest.json                    # parser_version/chunk_counts/耗时/错误
│       ├── pages/
│       │   ├── 0001.json                           # 表 B：raw_text/ocr_text/width/height（空文本归 null）
│       │   ├── 0001.image.png                      # P1：页图
│       │   └── 0001.ocr.jsonl                      # P1：ocr_span 一行一个
│       ├── documents/
│       │   └── <chart_document_id>.json            # 表 D（不得内嵌 subtype_audit）
│       ├── sections/
│       │   └── <chart_section_id>.json             # 表 E
│       └── subtype_audit/                          # canonical source of truth
│           └── <chart_document_id>.json            # 表 F，1:1
│
└── qc_runs/
    └── <qc_run_id>/
        ├── run_manifest.json                       # 表 H + review_run_id 指向 review_runs
        ├── findings.jsonl                          # 表 I 每行一条
        ├── finding_targets.jsonl                   # 表 I2 每行一条
        ├── evidence.jsonl                          # 表 J 每行一条
        ├── coverage.json                           # rule_families_checked 等
        └── report.json                             # UI 直接消费（衍生物）
```

> **case↔file 查找**：读 `chart_assets/<storage_file_id>/` 之前，从 `review_case_files` 解析出 `file_id`；无 `review_case_files` 的场景（例如离线回放）可用一个独立的 `case_file_index.jsonl` 作为等价物，但它是**派生索引**、不是真相源。

**硬性契约**：

1. 所有 JSON 顶层必须有 `schema_version: "v1"`。
2. 字段名严格匹配 DB 列名（包括 `storage_file_id` / `page_spans` / `subject_type` 等）。
3. 任何 offset 字段必须伴随 `page_number`。
4. `.jsonl` 一行一条记录；禁止多行 JSON。
5. 文件命名大小写敏感；UUID 全小写；`page_number` 零填充 4 位。
6. **subtype_audit 的 canonical 位置是 `subtype_audit/<chart_document_id>.json`**。`documents/*.json` **禁止**内嵌 subtype_audit 字段——消除双真相源。如需 UI 合并视图，由 replay / API 在读取时做 JOIN，不要落第二份持久化文件。
7. `source_file.json` 不写 `case_id` / `hospital_id` / `patient_id`。

**回放验收**：`scripts/replay_qc_run.py --run-dir storage/qc_runs/<id>` 只读 JSON，不调 LLM，不解析 PDF，能 1:1 重建 `report.json` 即视为契约合格。

---

## 6. 索引与唯一约束汇总

| 表 | 索引 / 约束 | 类型 | 用途 |
|---|---|---|---|
| source_file | `(storage_file_id)` | UNIQUE | 每个 file_id 只一条文件级 overlay（可被多 case 复用/重绑）|
| source_file | `(storage_file_id)` | B-tree | 反查 files（与 UNIQUE 同列，索引由 UNIQUE 顺带提供）|
| pdf_page | `(source_file_id, page_number)` | UNIQUE CONSTRAINT | 幂等写页 + 供 qc_evidence 复合 FK 引用 |
| pdf_page | `pdf_page_has_text_ck` | CHECK | 至少 raw_text 或 ocr_text 非空（C9）|
| ocr_span | `(page_id, reading_order)` | UNIQUE | 同页顺序稳定 |
| ocr_span | `bbox` | GiST | P2 bbox 命中查询 |
| chart_document | `(source_file_id)` | B-tree | 列当前 PDF 的文书 |
| chart_document | `(document_type, document_subtype)` | B-tree | 按类型过滤 |
| chart_document | `(issued_at)` | B-tree | P1 timeline |
| chart_document | `(source_file_id, start_page, end_page, normalized_title)` | UNIQUE | 实例级唯一（C10）|
| chart_document | `(source_file_id, text_hash)` WHERE text_hash NOT NULL | B-tree | 候选去重/检索，**非唯一** |
| chart_section | `(chart_document_id, section_order)` | B-tree | 顺序列 section |
| chart_section | `(section_type)` | B-tree | 形式规则按 section_type 过滤 |
| document_subtype_audit | `(chart_document_id)` | UNIQUE | 1:1 保证 |
| qc_rule | `rule_code` | UNIQUE | 业务主键 |
| qc_rule | `(qc_type, document_type)` | B-tree | 规则目录过滤 |
| qc_rule | `(is_active)` WHERE is_active | partial | 仅活跃规则 |
| qc_rule | `qc_rule_subtype_consistency` | CHECK | scope × applicable_subtypes 一致 |
| qc_rule | `qc_rule_signoff_gate` | CHECK | 未签核不得启用 |
| qc_run | `review_run_id` | UNIQUE | 1:1 overlay |
| qc_run | `(source_file_id)` | B-tree | PDF 级列 run |
| qc_finding | `(qc_run_id)` + `(chart_document_id)` + `(subject_type)` + `(rule_code)` | B-tree | 报告装配 |
| qc_finding | `(qc_run_id, finding_fingerprint)` | UNIQUE partial | 同 run 幂等 |
| qc_finding | `qc_finding_denorm_ck` | CHECK | subject_type 与 denorm 字段一致 |
| qc_finding_targets | `(finding_id, chart_document_id, role)` | UNIQUE | bundle 去重 |
| qc_finding_targets | `(chart_document_id)` | B-tree | 反查"这份文书涉及哪些 finding" |
| qc_evidence | `(finding_id)` | B-tree | 报告渲染 |
| qc_evidence | `(source_file_id, page_number)` | B-tree | 原文复核视图 |
| qc_evidence | `qc_evidence_page_fk → pdf_page(source_file_id, page_number)` | 复合 FK | C5：证据页必须真实存在 |

---

## 7. P0 / P1 / P2 分层

### P0（72h）
- DDL：`source_file` / `pdf_page` / `chart_document` / `chart_section` / `document_subtype_audit` / `qc_rule`
- 或：直接走 §5 JSON store，所有字段名与 DB 一致；DDL 推到 W1
- 其余（qc_run/qc_finding/qc_finding_targets/qc_evidence）**只走 JSON**

### P1（2 周内）
- 上 DDL：`qc_run` / `qc_finding` / `qc_finding_targets` / `qc_evidence`
- `ocr_span` 单表（仅存 text + reading_order，bbox 可 NULL）
- `chart_document.issued_at` 回填
- `chart_document_link`（P1 末，若启动 cross-doc）
- `qc_run.coverage_json` 填充
- 迁移脚本 `scripts/migrate_json_store_to_pg.py` 上线

### P2（MVP 后）
- `ocr_span.bbox_*` 完整，GiST 索引
- `event_timeline` 独立表（若 cross-doc 数量上升）
- `finding_ns`（qc_finding 增加 namespace 列，供非 QC Skill 复用 finding 形状）
- 分区：`qc_finding` / `qc_evidence` 按 `qc_run_id` hash 分区
- `pdf_page` 全文 FTS（`tsvector` 列 + GIN 索引，与现有 `retrieval_chunks` 一致）

---

## 8. 从当前 run 输出迁移到此模型

### 8.1 当前状态梳理

当前 QC run 产物分散在：

| 源 | 存放 | 典型字段 |
|---|---|---|
| LangGraph `GraphState` | 内存 + `review_runs.trace_json` | `parsed_text`, `parsed_pages`, `chunks`, `findings`, `report` |
| `review_runs.aggregated_findings_json` | PG | list of finding dicts |
| `review_runs.derived_views_json` | PG | report 衍生视图 |
| `review_case_files` → `files` | PG | PDF binary 真相 |
| `retrieval_chunks` | PG | 已切分 chunk（FTS） |
| 临时 JSON 落盘 | 磁盘 | Skill fission 中间产物（下线中） |

### 8.2 迁移脚本 `scripts/migrate_run_to_chart_assets.py`

**目的**：把 `review_runs.run_id` 的一次运行、结合其关联的 `review_case_files` → `files`，**幂等**地灌入新资产层。

**伪代码**：

```python
def migrate(run_id: str, *, dry_run: bool = True):
    review_run = fetch_review_run(run_id)
    graph_state = load_graph_state(review_run)   # 从 trace_json 或 worker checkpoint
    case_id = review_run.case_id

    for case_file in review_case_files_for(case_id):
        file_row = files_by_id(case_file.file_id)          # 现有 files 表

        # 1. source_file overlay —— 纯文件级，不写 case_id / hospital_id
        #    案例归属由 review_case_files 维护；同一 file 被多 case 复用时此行只写一次
        src = upsert_source_file(
            storage_file_id = file_row.file_id,            # C1 + 唯一键
            page_count      = graph_state.parsed_pages_count(file_row.file_id),
            parser_version  = graph_state.parser_version,
        )   # ON CONFLICT (storage_file_id) DO UPDATE parser_version/parse_status/page_count

        # 2. pdf_page 逐页
        for p in graph_state.parsed_pages_of(file_row.file_id):
            upsert_pdf_page(source_file_id=src.id,
                            page_number=p.page_number,
                            raw_text=p.text,
                            text_layer_available=p.has_text_layer,
                            width=p.width, height=p.height)

        # 3. chart_document + chart_section（要做 offset 转换）
        for doc_legacy in graph_state.documents_of(file_row.file_id):
            page_spans = convert_global_to_page_offsets(     # 见 §8.3
                doc_legacy.global_start, doc_legacy.global_end,
                page_boundaries=graph_state.page_boundaries_of(file_row.file_id)
            )
            doc_id = upsert_chart_document(
                source_file_id=src.id,
                document_type=doc_legacy.type,
                document_subtype=doc_legacy.subtype,
                start_page=page_spans[0].page_number,
                end_page=page_spans[-1].page_number,
                page_spans=page_spans,
                text_hash=sha256_canon(doc_legacy.text),
                parser_version=graph_state.parser_version,
            )
            for sec_legacy in doc_legacy.sections:
                sec_spans = convert_global_to_page_offsets(...)
                upsert_chart_section(chart_document_id=doc_id,
                                     section_type=sec_legacy.type,
                                     section_order=sec_legacy.order,
                                     text=sec_legacy.text,
                                     page_spans=sec_spans)
            upsert_subtype_audit(chart_document_id=doc_id,
                                 final_subtype=doc_legacy.subtype,
                                 applied_gate=doc_legacy.decision_gate or 'legacy',
                                 ...)

    # 4. qc_run overlay
    qc_run = upsert_qc_run(
        review_run_id = review_run.run_id,                 # C2
        source_file_id = primary_src_id,
        run_type = derive_run_type(review_run),
        parser_version = graph_state.parser_version,
        rulebase_version = review_run.skill_snapshot.rulebase_version,
        prompt_version = review_run.skill_snapshot.prompt_version,
        model_name = review_run.engine_profile,
        git_sha = None, branch = None, dirty_tree = None,  # 历史 run 未记录
    )

    # 5. findings + evidence
    for f in review_run.aggregated_findings:
        subject_type, subject_ref, denorm = map_subject(f, docs_index)
        finding_id = upsert_qc_finding(
            qc_run_id=qc_run.id,
            source_file_id=primary_src_id,
            subject_type=subject_type, subject_ref=subject_ref,
            chart_document_id=denorm.doc_id,
            chart_section_id=denorm.sec_id,
            rule_code=f.rule_code,
            rule_id=rule_id_by_code(f.rule_code),          # 可能 NULL（历史规则未进 qc_rule）
            qc_type=f.qc_type, severity=f.severity,
            status=f.status, verifier_status=f.verifier_status or 'confirmed',
            finding_title=f.title, finding_detail=f.detail,
            confidence=f.confidence,
            finding_fingerprint=compute_fingerprint(f),
        )
        for ev in f.evidence:
            page_no, s, e = locate_quote(ev.quote, pages_index)   # exact match
            upsert_qc_evidence(finding_id=finding_id,
                               source_file_id=primary_src_id,
                               page_number=page_no,
                               start_offset=s, end_offset=e,
                               quote_text=ev.quote,
                               evidence_type=ev.type or 'positive')
        if subject_type == 'bundle':
            for doc_id in subject_ref['chart_document_ids']:
                upsert_qc_finding_targets(finding_id, doc_id, role='primary')

    if dry_run:
        rollback(); print_diff()
    else:
        commit()
```

### 8.3 offset 转换：global → per-page

老数据常见形式是"相对整份文档的 global_offset"。转换函数：

```python
def convert_global_to_page_offsets(g_start: int, g_end: int,
                                   page_boundaries: list[tuple[int,int,int]]
                                   # [(page_number, page_global_start, page_global_end), ...]
                                   ) -> list[PageSpan]:
    spans = []
    for (pn, gs, ge) in page_boundaries:
        if g_end <= gs or g_start >= ge:
            continue
        s = max(g_start, gs) - gs      # 相对该页
        e = min(g_end,   ge) - gs
        spans.append(PageSpan(page_number=pn, start_offset=s, end_offset=e))
    return spans
```

`page_boundaries` 由 `pdf_page.raw_text` 逐页长度累加得到，迁移前一次性计算。

### 8.4 幂等与回滚

| 操作 | 幂等 key | 冲突策略 |
|---|---|---|
| source_file | `(storage_file_id)` UNIQUE | ON CONFLICT DO UPDATE parser_version/parse_status/page_count |
| pdf_page | `(source_file_id, page_number)` UNIQUE | ON CONFLICT DO UPDATE raw_text/ocr_text（空串先归 NULL）|
| chart_document | `(source_file_id, start_page, end_page, normalized_title)` UNIQUE | ON CONFLICT DO UPDATE page_spans/document_subtype/confidence/parser_version |
| chart_section | 无自然 key | 迁移前先 DELETE by chart_document_id（重建）|
| qc_run | `review_run_id` UNIQUE | ON CONFLICT DO UPDATE parser_version 等 |
| qc_finding | `(qc_run_id, finding_fingerprint)` UNIQUE | ON CONFLICT DO NOTHING |
| qc_evidence | 无自然 key；受 `(source_file_id, page_number)` 复合 FK 约束 | 按 finding_id 清理后重写；写入前保证对应 pdf_page 已存在（同事务 DEFERRABLE）|

> **写入顺序硬性要求**（C5）：同事务内 `pdf_page` 必须先于 `qc_evidence` INSERT，或依赖 `DEFERRABLE INITIALLY DEFERRED` 在 COMMIT 时统一校验。历史迁移脚本推荐分两 pass：先全量补齐 `pdf_page`，再写 `qc_evidence`。

- **Dry-run** 模式：只生成 SQL diff + JSON 预览，不 commit。
- **灾备**：`BEGIN; ... COMMIT;` 按 `review_run_id` 分事务；单 run 失败不影响其他。
- **回滚开关**：新链路挂 env `CHART_ASSETS_ENABLED=true`；关闭后读写回退到 `review_runs.aggregated_findings_json`。

### 8.5 迁移顺序

```
Phase A（只迁资产，不迁 findings）
  1. dry-run 全量 review_runs → chart_assets，核对 page_spans 正确率 ≥ 99%
  2. 真迁最近 30 天 review_runs
  3. 新 run 双写（旧链路 + 新资产层）

Phase B（开始迁 findings）
  1. 迁最近 7 天 run 的 findings/evidence，人工抽检 page 定位
  2. Skill contract test 通过后扩大到全量

Phase C（切流）
  1. 新 run 只写资产层；旧字段（review_runs.aggregated_findings_json）进入只读
  2. 保留旧字段 90 天回退窗口，再废弃
```

---

## 9. 验收 Checklist（资产层专项）

- [ ] 同一 PDF 被两个 case 绑定：`source_file` 仍只一条（`storage_file_id` UNIQUE）；case→file 通过 `review_case_files` 双挂
- [ ] `source_file` 表 schema 中不存在 `case_id / hospital_id / patient_id` 列（grep DDL 证实）
- [ ] `pdf_page` 写入 `raw_text=''` 且 `ocr_text=''` 被 DB CHECK 拒绝（写入层须先归 NULL）
- [ ] 50 页病历解析后：`pdf_page` 行数 = 50；每行至少一种文本非空
- [ ] 跨页文书：`chart_document.page_spans` 长度 ≥ 2，重建全文与原文字符匹配
- [ ] 同一 PDF 内两份"正文完全相同但 start_page 不同"的文书能共存（text_hash 相同但实例 UNIQUE 不冲突）
- [ ] 同一 PDF 内两次写入同 `(source_file_id, start_page, end_page, normalized_title)` 触发 UPSERT 而非报错
- [ ] `chart_section.section_order` 在同文书内严格递增
- [ ] `document_subtype_audit` 每个 `chart_document` 有且只有一条；JSON 过渡中 `documents/*.json` 不含 `subtype_audit` 字段
- [ ] `qc_rule` 写入非法组合（`scope='all_subtypes'` + `applicable_subtypes=[...]`）被 DB CHECK 拒绝
- [ ] `qc_rule` 无 `clinical_reviewer` 时 `is_active=true` 被 DB CHECK 拒绝
- [ ] `qc_run.review_run_id` UNIQUE 命中保证 1:1 overlay
- [ ] `qc_finding_denorm_ck` 拒绝 `subject_type='bundle'` 但填了 `chart_document_id` 的写入
- [ ] `qc_evidence.page_number IS NOT NULL` 100% 成立
- [ ] `qc_evidence_page_fk`：向不存在的 `(source_file_id, page_number)` 写 evidence 被 DB FK 拒绝（历史迁移必须分两 pass）
- [ ] 每条 evidence 的 `quote_text` 在对应 `pdf_page.raw_text[start_offset:end_offset]` exact match
- [ ] `scripts/replay_qc_run.py` 能从 JSON 重建 `report.json` 且 diff = 0
- [ ] Skill contract test：mock 摘要 Skill 调 `query_documents(DocumentSelector(document_types=['admission_record']))` 成功返回 ChartContext

---

## 10. 变更日志（2026-04-22 第二轮评审修订）

reviewer 指出 5 项必改，已全部直接改入正文。摘要：

| # | 评审项 | 修订位置 | 修订内容 |
|---|---|---|---|
| F1 [P1] | `source_file` 混合文件身份与病例绑定 | §0 C1 / §1 ER / §2.1 A / §2.2 字段说明 / §5 JSON / §6 索引 / §8.2 迁移脚本 / §8.4 冲突表 | `source_file` 瘦身为纯文件级 overlay：删除 `hospital_id / case_id / patient_id`；UNIQUE 改为 `(storage_file_id)`；案例归属一律通过 `review_case_files.file_id = source_file.storage_file_id` 反查；JSON 目录从 `<hospital>/<case>/<file_id>/` 扁平化为 `<storage_file_id>/` |
| F2 [P1] | `pdf_page` 缺 "至少一种文本" DB 约束 | §0 C9 / §2.1 B / §6 索引 / §9 验收 | 新增 `CONSTRAINT pdf_page_has_text_ck CHECK (raw_text IS NOT NULL OR ocr_text IS NOT NULL)`；写入层统一把空串 / 纯空白归 NULL |
| F3 [P1] | `chart_document (source_file_id, text_hash)` UNIQUE 会折叠合法重复文书 | §0 C10 / §2.1 D / §2.2 字段说明 / §6 索引 / §8.4 冲突表 / §9 验收 | text_hash UNIQUE 降级为 B-tree 候选索引；实例级唯一改为 `(source_file_id, start_page, end_page, normalized_title)`；`normalized_title` 升为 NOT NULL（无标题 `''`）；模板化检查单 / 重复打印 / 阶段性同正文记录可合法共存 |
| F4 [P1] | `qc_evidence` 页锚点未做数据库层 FK | §0 C5 / §1 ER / §2.1 B（pdf_page UNIQUE 命名约束）/ §3.1 J / §6 索引 / §8.4 冲突表 / §9 验收 | `pdf_page` 的 `(source_file_id, page_number)` 从 UNIQUE INDEX 升为命名 UNIQUE CONSTRAINT；`qc_evidence` 加 `FOREIGN KEY (source_file_id, page_number) REFERENCES pdf_page (source_file_id, page_number) ON DELETE RESTRICT DEFERRABLE INITIALLY DEFERRED`；迁移脚本分两 pass（先 pdf_page 后 qc_evidence）|
| F5 [P2] | JSON 过渡 subtype_audit 双真相源 | §5 JSON 过渡 | canonical 固定为 `subtype_audit/<chart_document_id>.json`；`documents/*.json` **禁止**内嵌 `subtype_audit` 字段；UI 合并视图走 read-time JOIN，不落第二份持久化文件 |

### 10.1 对 `chart-qc-v2-foundation-redesign-2026-04-22.md` 的同步需求

本轮 F1 改动会让 foundation 文档里以下位置出现旧签名，**需同步更新**：

- §3.1 `create_source_file(self, *, hospital_id, case_id, storage_file_id)` → `upsert_source_file(self, *, storage_file_id)`；hospital/case 相关读查询改走 selector 内部 JOIN `review_case_files`。
- §2.2 `ux_source_file_hospital_storage` → `uq_source_file_storage`（列变更）。
- §2.3.1 JSON 目录 `storage/chart_assets/<hospital>/<case>/<storage_file_id>/` → `storage/chart_assets/<storage_file_id>/`。
- §12 Day 2 T2.4 的 "跑完一份病历目录齐全" 验收：目录路径需同步为 `<storage_file_id>`。

> 上述同步不改变架构决策，仅是字段/路径层面的机械对齐，可在 Day 1 开工前 15 分钟一次性完成。
