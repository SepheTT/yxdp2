# NL Clinical Method Authoring v1 — Implementation Sketch（2026-04-17）

> 本文档是主纲 `nl-clinical-method-authoring-v1-roadmap-2026-04-17.md` 的 **实现草案附件**，仅服务 v1 薄链路。
>
> 所有 ADR 延后的能力扩展（clinical_facts_schema / section v2 / iterate unit / output_schema / evidence kind 扩展 / policy 档位扩展 等）**本文档不预埋实现**。
>
> 凡本文档出现的代码路径、字段、API，**均已对照真实代码和真实 DB schema 核实**（2026-04-17）。

---

## 1. 目录结构

### 1.1 新增后端模块

```
backend/app/services/skill_normalizer/
├── __init__.py
├── intent_parse.py          # LLM #1: NL → 6 元组
├── source_binder.py         # 源文档绑定 / clinical_experience 标记
├── ir_generator.py          # LLM #2: 6元组 + source → BlueprintIR YAML
├── validator.py             # 预校 mappings 白名单
├── preview_renderer.py      # reasoning_schema → 医生可读块
├── publish_gate.py          # scoped publish 校验
└── models.py                # Pydantic 模型（请求/响应/内部结构）
```

```
backend/app/api/v1/skill_normalizer.py  # 3 个 HTTP endpoint
```

```
backend/app/llm/prompts/skill_normalizer/
├── intent_parse.md          # 6元组拆分
├── ir_generate.md           # BlueprintIR 生成
└── preview_render.md        # 反向渲染
```

### 1.2 新增前端页面

```
frontend/src/app/(admin)/skills/nl-author/
├── page.tsx                 # 主页（NL 输入 + preview + 修订 + 试跑）
├── components/
│   ├── NLInputPanel.tsx            # PR2-T1
│   ├── SourceBinder.tsx            # PR2-T1
│   ├── PreviewPanel.tsx            # PR2-T2: 显示可读块，不显示 YAML/schema
│   ├── WarningsPanel.tsx           # PR2-T2: 含 insufficient_mapping_coverage / numeric_threshold_downgraded 分类展示
│   ├── RevisionPanel.tsx           # PR2-T2: v1 只支持"重写 NL"
│   ├── ReviewTypeSelector.tsx      # PR2-T2（2026-04-19 新增，B1 决策 #3 承载位）: 下拉 auto + 6 个允许值
│   └── DryRunPanel.tsx             # PR2-T3
└── types.ts
```

```
frontend/src/lib/api/skill_normalizer.ts  # API client
```

### 1.3 新增测试

```
backend/tests/unit/
├── test_skill_normalizer_intent_parse.py      # mock LLM
├── test_skill_normalizer_ir_generator.py      # mock LLM
├── test_skill_normalizer_validator.py         # mapping 白名单校验
├── test_skill_normalizer_preview_renderer.py
├── test_skill_normalizer_publish_gate.py      # scoped 触发
└── test_skill_normalizer_api.py               # HTTP 层

backend/tests/integration/
├── test_normalizer_to_compile_pipeline.py     # 端到端: NL → 现有 compile_blueprint → preview
└── test_nl_authored_skill_publish_gate.py     # scoped gate 隔离其他 skill family
```

### 1.4 新增 fixture

```
backend/tests/fixtures/nl_authoring/
├── canonical_cases/
│   ├── typical_inpatient.json
│   ├── elderly_polypharmacy.json
│   └── oncology_inpatient.json
├── adversarial_case/
│   └── dirty_ocr_missing_sections.json
└── nl_inputs/
    ├── blood_product_review.txt             # 对应代表性 NL 描述
    ├── antimicrobial_periop.txt
    └── ...
```

Fixture 的脱敏病历**不纳入本 PR**；由合规流程单独处理。本 sketch 只提供 path 约定。

---

## 2. DB schema 变更

### 2.1 `skills` 表新增字段

```sql
-- ADR-17: 受限发布标记，与现有 status 枚举正交，不扩展 status 枚举值
ALTER TABLE skills ADD COLUMN IF NOT EXISTS publish_restricted BOOLEAN NOT NULL DEFAULT false;
COMMENT ON COLUMN skills.publish_restricted IS
  'when true, publishing new versions requires extra approval token. Independent from skills.status.';
```

**`authoring_source` 不在 skills 表**（ADR-15 归属版本级）。

### 2.2 `skill_versions` 表新增字段

```sql
-- ADR-15: authoring_source 在版本级，支持同一 skill 多种 authoring path 版本并存
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_source VARCHAR NOT NULL DEFAULT 'manual';
-- 值: 'manual' (默认) / 'imported' / 'nl_clinical_method_authoring_v1' / 未来分支
COMMENT ON COLUMN skill_versions.authoring_source IS
  'authoring pathway identifier for THIS version. publish_version dispatches scoped gates by this value.';

ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_type VARCHAR;
-- 值: 'guideline_doc' / 'hospital_protocol' / 'clinical_experience' / NULL (非 NL authored)

-- ADR-16: method_source_doc_id 是主来源（单数，审计主字段），对齐最高优先级文档要求
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_source_doc_id VARCHAR;
-- 单 UUID, refers to kb_documents.doc_id; NULL when source_type='clinical_experience'
-- 若非空，必须是 source_doc_ids_json 里的一员（publish gate 校验）
COMMENT ON COLUMN skill_versions.method_source_doc_id IS
  'Primary method source doc (singular). Audited per METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md. NULL only for clinical_experience.';

ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_doc_ids_json TEXT;
-- JSON array of kb_documents.doc_id; complete set (primary + supplementary);
-- empty when source_type='clinical_experience'
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_version VARCHAR;
-- semver, e.g. '1.0.0' (与 version_label 区分：version_label 是 skill 内编号; method_version 是方法学版本)
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_compile_hash VARCHAR;
-- SHA-256 hex; see §5.5 for composition
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS last_dryrun_run_id VARCHAR;
-- loose FK (不加硬 FK, runs 表已有); 用于 publish gate 校验试跑
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS dryrun_approved_at TIMESTAMP;
-- 医生在 UI 批准 dryrun 的时刻

-- ADR-15 防漂移守护：确保所有新建版本都显式写 authoring_source
-- (实现：在 ORM 模型层或 trigger 拒绝 authoring_source IS NULL 的 insert，即使有 DEFAULT)
```

**不新增**：`section_schema_preset` / `facts_contract_preset`（preset 引用仍走 `authoring_meta_json.preset_refs` 既有机制）。

### 2.2a `review_runs` + `general_runs` 新增字段（ADR-19, 2026-04-19）

```sql
-- review_runs 和 general_runs 两张底表都要加，因为 skill_runs_view 是 UNION ALL
-- (database_pg.py:2585-2641)，只加一半会让 view 另一半缺列
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review';
ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS run_purpose VARCHAR NOT NULL DEFAULT 'production_review';

COMMENT ON COLUMN review_runs.run_purpose IS
  'production_review | authoring_dryrun. ADR-19. Default production_review.';
COMMENT ON COLUMN general_runs.run_purpose IS
  'production_review | authoring_dryrun. ADR-19. Default production_review.';

-- skill_runs_view 本体要重建以包含新字段（两个 UNION 分支都 SELECT run_purpose）
CREATE OR REPLACE VIEW skill_runs_view AS
  SELECT ..., rr.run_purpose AS run_purpose FROM review_runs rr
  UNION ALL
  SELECT ..., gr.run_purpose AS run_purpose FROM general_runs gr;

-- 新默认视图
CREATE OR REPLACE VIEW production_skill_runs_view AS
  SELECT * FROM skill_runs_view WHERE run_purpose = 'production_review';

COMMENT ON VIEW production_skill_runs_view IS
  'Default view for all non-authoring consumers (list, audit, schedule, monitoring). '
  'Authoring pages explicitly opt-in to skill_runs_view.';
```

**不加 `audit_runs.audit_scope`**（ADR-19 Decision）：冗余字段，`audit_runs.run_id → review_runs.run_purpose` 可 join。

### 2.3 Migration 注意

- `authoring_source` 是 NOT NULL + default `manual`，**旧记录回填 `manual`**（反映实际：它们不是 NL authored）
- 其他新字段允许 NULL，旧记录不回填
- `publish_version` scoped gate 仅对 **`skill_versions.authoring_source='nl_clinical_method_authoring_v1'`** 启动新校验；其他 authoring_source 完全不受影响（P1-4）
- 不改变任何现有 index
- **守护测试**（ADR-15 强制）：新增 `tests/unit/test_authoring_source_dispatch_is_version_scoped.py`，断言 scoped dispatch 只读 `skill_versions.*`，不读 `skills.*` 做分支判断

---

## 3. API 设计

### 3.1 `POST /skill-normalize/preview`

#### Request — 2026-04-19 修订：加 `applicable_review_type_hint`

```json
{
  "nl_description": "<医生自然语言描述>",
  "source": {
    "type": "guideline_doc" | "hospital_protocol" | "clinical_experience",
    "doc_ids": ["<kb_document.doc_id>", ...]
  },
  "skill_scope_hint": "case",                 // v1 唯一合法值
  "applicable_review_type_hint": null         // 可选（null = 自动推断）；允许值见 B1 决策 #3 白名单 6 值
}
```

**`applicable_review_type_hint` 允许值**（B1 决策 #3）：`chart_qc_case_review` / `medication_analysis_case_review` / `stroke_medication_review` / `pneumonia_medication_review` / `ppi_medication_review` / `antibiotic_medication_review` / `null`。传入 `clinical_event_review` 或 `general_task` 或其他值 → 422 `applicable_review_type_not_allowed`。

#### Response (200) — 2026-04-19 修订：扩 review_type 承载字段

```json
{
  "draft_id": "<uuid>",
  "preview": {
    "trigger_conditions": ["...", "..."],
    "judgment_points": ["...", "..."],
    "required_sections": ["..."],
    "output_format": "<自然语言描述>",
    "evidence_requirement": "<自然语言描述>"
  },
  "warnings": [
    {
      "code": "insufficient_mapping_coverage" | "numeric_threshold_downgraded" | "iterate_required" | "applicable_review_type_undetermined" | ...,
      "detail": "...",
      "missing_items": ["..."]
    }
  ],
  "mapping_coverage": {
    "section_roles_mapped": ["..."],
    "fact_paths_mapped": ["..."],
    "section_roles_missing": ["..."],
    "fact_paths_missing": ["..."]
  },
  "publishable": true | false,

  // 2026-04-19 新增（B1 决策 #3，对齐 Codex P1 要求）
  "applicable_review_type": "chart_qc_case_review",        // 6 个允许值之一或 null
  "review_type_source": "auto_inferred" | "author_hint" | "candidate_pending_confirmation" | "undetermined",
  "candidate_review_types": ["stroke_medication_review"],  // 仅 source='candidate_pending_confirmation' 时非空
  "needs_review_type_confirmation": false                  // source='candidate_pending_confirmation' 时为 true
}
```

- `publishable=false` 时 UI 禁用 publish 按钮 + 显示 warnings
- `draft_id` 是缓存在 Redis 或 DB 的 draft skill_version_id
- **review_type 字段联动 publishable**（决策 #3 推断规则 4 + 3）：
  - `review_type_source='undetermined'` → `publishable=false`，UI 必须让作者从下拉选一个
  - `review_type_source='candidate_pending_confirmation'` → `publishable=false`，UI 预填 `candidate_review_types[0]` 但需作者显式确认（通过 revise 带 `applicable_review_type_hint` 重跑）
  - `review_type_source='auto_inferred'` 或 `'author_hint'` → `publishable` 由其他条件决定（warnings / mapping_coverage）

#### 错误

- 422 `out_of_v1_scope`：NL 描述不是病历驱动（ADR-02）
- 422 `source_doc_not_found`
- 409 `source_type_invalid`

### 3.2 `POST /skill-normalize/revise`

#### Request — 2026-04-19 修订：加 `applicable_review_type_hint`

```json
{
  "draft_id": "<uuid>",
  "revised_nl": "<修订后的 NL 描述>",
  "keep_source": true,                        // 源文档不变
  "applicable_review_type_hint": null         // 同 preview 请求体同名字段；允许作者 revise 时改 review_type
}
```

`applicable_review_type_hint` 允许值同 §3.1（6 个白名单值 + null），校验规则相同。

#### Response

与 preview §3.1 响应体**完全对称**，包含相同的 4 个 review_type 字段：

```json
{
  "draft_id": "<new uuid>",
  "preview": { ... },
  "warnings": [ ... ],
  "mapping_coverage": { ... },
  "publishable": true | false,

  // 2026-04-19 新增（与 preview 响应对称，B1 决策 #3）
  "applicable_review_type": "...",
  "review_type_source": "auto_inferred" | "author_hint" | "candidate_pending_confirmation" | "undetermined",
  "candidate_review_types": [...],
  "needs_review_type_confirmation": false
}
```

旧 draft 保留，UI 可对比。

### 3.3 `POST /skill-normalize/publish`

#### Request

```json
{
  "draft_id": "<uuid>",
  "method_version": "1.0.0",
  "release_note": "..."
}
```

#### Response (200)

两种成功状态，**都是 200**（clinical_experience 不是错误，是预期的成功路径）：

```json
// Case A: 非 clinical_experience → 通用 publish 成功
{
  "skill_id": "<uuid>",
  "skill_version_id": "<uuid>",
  "status": "published",
  "reason": null
}

// Case B: clinical_experience → 专门分支返回 draft_only
{
  "skill_id": "<uuid>",
  "skill_version_id": "<uuid>",
  "status": "draft_only",
  "reason": "clinical_experience_draft_only"
}
```

#### 错误（只对真正的错误场景用 4xx）

- 409 `dryrun_not_approved` — 主纲 §4.3 要求发布前试跑通过
- 422 `canonical_contract_violation` — canonical 字段缺失
- 422 `audit_field_missing` — 审计字段（method_version / method_compile_hash / method_source_doc_id 等）缺失
- 422 `audit_invariant_violation` — method_source_doc_id 不在 source_doc_ids_json 内 / clinical_experience 却带了 doc 字段 等
- 500 `publish_failed`（底层 `publish_version` 异常）

**已移除**：`409 clinical_experience_production_forbidden` 不再作为 API 对外错误返回（见 §5.3 专门分支说明）。

### 3.4 `POST /skill-normalize/dryrun`（2026-04-19 新增，对齐 ADR-19/D6）

#### Request

```json
{
  "draft_version_id": "<skill_version_id>",
  "fixture_id": "<fixture registry id>",
  "stream": false
}
```

#### Response (200)

```json
{
  "run_id": "<run_id>",
  "run_purpose": "authoring_dryrun",
  "status": "queued | running | completed | failed",
  "findings_count": 3
}
```

#### 关键设计

- **不复用 `POST /skill-runs`**：现有 `SkillRunCreateRequest` 只接 `skill_id: str`（`backend/app/schemas/skill_runs.py:29`），且 `_assert_selected_skills` 要求 `is_published=1` 的 version（`review_service.py:1244`），无法跑 draft
- 新入口**只接 `draft_version_id`**，内部用 `resolve_version_for_run(version_id, include_draft=True)` 解析（见 §6a resolver）
- 写 `review_runs` 行时显式置 `run_purpose='authoring_dryrun'`（ADR-19）
- 走 review workflow 主管道（复用现有 LangGraph），但 enqueue 点不经过 skill_run_router 的"必须 is_published=1"校验
- draft 阶段通过 `review_runs.run_purpose='authoring_dryrun'` 作为 method_compile_hash 稳定性的**代理信号**（2026-04-19 修订：原方案塞 `audit_runs.trace_json` 不可行，该列不存在；真实列名是 `retrieval_trace_json`，且该列语义是 retrieval trace，不应承担 method 状态标记）；最终字段级 `method_hash_stable` 设计推迟到 ADR-14 / PR3 范围。对应 G0-T2 smoke 签收项 ④

#### 错误

- 404 `draft_version_not_found`
- 409 `draft_version_already_published`（此入口只接未发布 version；已发布走正常 `/skill-runs`）
- 422 `fixture_content_not_populated`
- 403 `not_authorized_for_draft`（非 owner/admin）

---

## 4. Normalizer 模块细节

### 4.1 `intent_parse.py` — NL → 6 元组

#### LLM 调用

- 使用 `llm_client.call_structured`（非 `httpx.post` 直调，避免 `extract_patient_facts.py` 历史债）
- Pydantic 模型：

```python
class IntentTuple(BaseModel):
    task_goal: str
    applicable_population: str
    judgment_criteria: list[str]
    information_sources: list[str]   # 医生用自然语言说"需要看什么"
    output_requirements: str
    evidence_basis: str              # 医生声明"依据 XX 指南" 或 "基于经验"
```

#### Prompt outline

位置：`backend/app/llm/prompts/skill_normalizer/intent_parse.md`

关键要点：

- 输入是医生的 NL + （可选）源文档片段（不是全文；LLM #1 只看摘要）
- 禁止 LLM 杜撰：如果 NL 里没有某维度，输出 `null` 不要编
- 严格输出 JSON（Pydantic 强约束）

### 4.2 `source_binder.py`（2026-04-19 修订，对齐 D18）

- 校验 `source.type`
- `guideline_doc` / `hospital_protocol`：doc_ids 必须非空且对调用者 viewer **可读 + 允许作为 production source**
- `clinical_experience`：doc_ids 必须空

#### Production source 权限校验（对齐现有权限栈，不发明新谓词）

核实的真实 schema：`kb_documents` 有三个独立维度 `visibility_scope`（取值 `{user, shared, system}`）、`kb_tier`（取值 `{system, department, personal}` 或 NULL）、`department_id`（`database_pg.py:364, 380-381`）。部门访问控制走 `kb_tier='department' AND department_id=?`（`library_access_service.py:67`），**不是** `visibility_scope='department'`。

Production source（`guideline_doc` / `hospital_protocol`）要求 doc 满足下列**任一**：

1. `kb_tier = 'system'`
2. `kb_tier = 'department' AND department_id = viewer.department`（`library_access_service.py:67`）
3. `kb_tier IS NULL AND visibility_scope IN ('system', 'shared')`（legacy fallback，对齐 `kb_service.py:851`）

**明确拒绝**：`kb_tier = 'personal'` 或 `kb_tier IS NULL AND visibility_scope = 'user'`（用户私有文档不能作为 production method source，避免审计链依赖无权访问的 doc）。

**实现**（2026-04-19 修订，对齐真实 library_access_service 接口）：

- **viewer 可读校验**：对每个 `doc_id` 调 `library_access_service.check_user_can_read_doc(conn, user_id=..., is_admin=..., doc_id=...)`（真实函数见 `library_access_service.py:144`；**conn 之后全是 keyword-only**，必须 kwargs），返回 False → 抛 422 `source_doc_not_accessible`
- **production source 额外 predicate**：`source_type ∈ {guideline_doc, hospital_protocol}` 时，对每个 doc_id 额外查 `kb_tier` + `visibility_scope`，拒 `kb_tier='personal'` 和 `kb_tier IS NULL AND visibility_scope='user'`，抛 422 `source_doc_not_allowed_as_production`
- **不调用** `_build_kb_tier_visibility`（下划线开头是内部实现）；**不存在** `visibility_where_for_docs`，不要发明
- viewer 身份由 API 层注入 `user_id / is_admin / department`（API 层可从 `current_user: CurrentUser` 读取）

**Publish-time 二次校验**（2026-04-19 新增，对齐 Codex P1 反馈）：publish_gate 必须重跑这套检查，见 §4.6。preview 和 publish 之间 doc 权限可能变更（作者或管理员调 kb_tier/visibility_scope），不重校会漏出。

#### 源文档内容供 LLM 使用

若源文档有 doc_id，加载 doc 的文本片段（从 `kb_chunks` 或 `kb_documents.inline_context`）供 LLM #1 和 LLM #2 对齐参考。原 v3 的"章节摘要"表述不准确——`kb_documents` 表本身无该列（`database_pg.py:346-382`）；实际实现上使用已 ready 的 chunks 或 inline_context。

**前置约束**：source doc 必须 `parse_status` 已完成。pending 文档拒绝作为 source（`source_doc_not_ready` 422）。

实现注意：`kb_documents` 表已有 `doc_id` 主键（`database_pg.py:349`），`fetch_one` + 上述权限 WHERE 联合校验。

### 4.3 `ir_generator.py` — 6 元组 → BlueprintIR YAML

#### 核心约束

```python
ALLOWED_SECTION_ROLES = load_from_mappings("SECTION_NAME_MAP").values()  
# mappings.py:22-34, 9 项
ALLOWED_FACT_PATHS = load_from_mappings("FACT_NAME_MAP").values()
# mappings.py:37-54, 5 项左右

ALLOWED_OPS = {"truthy", "equals", "not_equals", "contains"}  # compiler.py:179
```

LLM 被 Pydantic schema 约束只能生成这些允许值。超出的被 validator 捕获。

#### Pydantic 模型

```python
class ClinicalLineDraft(BaseModel):
    name: str
    judge: str
    applies_when: list[str | StructuredPrecondition]
    pass_when: list[str]
    needs_plan_when: list[str]
    issue_when: list[str]
    ignore: list[str] = []
    sections_required: list[AllowedSectionRoleName]
    sections_optional: list[AllowedSectionRoleName] = []
    facts_required: list[AllowedFactName]
    facts_optional: list[AllowedFactName] = []
    source_anchor: str | None   # 源文档条款引用（可选，增强审计）

class BlueprintDraft(BaseModel):
    blueprint_version: str
    review_goal: str
    applies_to_include: str
    applies_to_exclude: str = ""
    clinical_lines: list[ClinicalLineDraft]
```

#### LLM 调用

- 输入：6 元组 + 源文档章节摘要 + ALLOWED_* 列表（作为 prompt context，不是 enum 硬约束——enum 是 Pydantic 层的）
- 输出：`BlueprintDraft` 实例
- 失败（LLM 输出不符 schema / 超出 enum）→ warnings 记录 + 返回 `insufficient_mapping_coverage`

Prompt：`backend/app/llm/prompts/skill_normalizer/ir_generate.md`

#### applicable_review_type 推断（2026-04-19 新增，B1 决策 #3）

`ir_generator` 在生成 BlueprintIR 的同时推断 `applicable_review_type`，按**以下顺序**逐条判断，命中即停：

```
优先级 0（最高）：作者显式指定 hint
  - request body 带 applicable_review_type_hint != null → 验值在白名单内 → 直接采纳
  - review_type_source = 'author_hint'

优先级 1：NL 描述关键词命中"病历质控"
  - 含【病历质控 / 质量 / 规范 / 完整性 / 格式】等 → chart_qc_case_review
  - review_type_source = 'auto_inferred'

优先级 2：NL 描述关键词命中"用药分析"且不限定病种
  - 含【用药分析 / 合理性 / 综合评估 / 全量用药】等 → medication_analysis_case_review
  - review_type_source = 'auto_inferred'

优先级 3：NL 描述命中特定病种/药物专项（候选，不自动采纳）
  - 含【脑卒中 / 卒中】 → 候选 stroke_medication_review
  - 含【肺炎】 → 候选 pneumonia_medication_review
  - 含【PPI / 质子泵】 → 候选 ppi_medication_review
  - 含【抗菌药 / 抗生素】 → 候选 antibiotic_medication_review
  - review_type_source = 'candidate_pending_confirmation' + candidate_review_types=[候选值]
  - publishable = false（必须作者通过 revise 传 hint 显式确认）

优先级 4：无法确定
  - review_type_source = 'undetermined'
  - applicable_review_type = null
  - publishable = false
  - warnings += 'applicable_review_type_undetermined'
```

**白名单校验**：在任何分支给 `applicable_review_type` 赋值前，一律校验值在 6 个白名单内（B1 决策 #3），违反 → warnings + `review_type_source='undetermined'`。

### 4.4 `validator.py`

在 `ir_generator` Pydantic 校验通过后二次校验：

- 每 `ClinicalLineDraft` 至少 1 个 `sections_required`（保证 platform 路径有 section 消费）
- 每 `applies_when` 结构化条件的 `path` 在 `FACT_NAME_MAP` values 内
- `judge` 字段非空 + 长度合理（10-500 字符）
- `review_goal` 非空

**不超范围**：不做语义级评估（"这个 judge 有没有临床意义"），那是 reviewer 的工作。

### 4.5 `preview_renderer.py`

输入 `reasoning_schema`（由现有 `compile_blueprint` 输出）→ 输出人类可读结构：

```python
{
    "trigger_conditions": [
        # 从 reasoning_units[*].preconditions 翻译
        "当患者肌酐 > 200 时触发 ..."
    ],
    "judgment_points": [
        # 从 reasoning_units[*].checkpoints + task_template 翻译
        "检查 ... 是否 ..."
    ],
    "required_sections": [
        # 从 reasoning_units[*].section_selectors 翻译
        "长期医嘱单", "检验报告"
    ],
    "output_format": "...",       # 从 unit_type + task_template 推断描述
    "evidence_requirement": "..." # 从 completion_policy.missing_evidence_action 翻译
}
```

**关键约束**：reviewer UI 不显示原始 YAML / reasoning_schema / selectors 字段名。

#### 退化路径的红标视觉输出（2026-04-19 新增，B1 决策 #2 配套）

`preview_renderer.render()` 的输出在 `warnings` 基础上附加**红标标记**，供 UI 展示层（PR2-T2 `PreviewPanel` / `WarningsPanel`）识别并渲染红色/高亮：

```python
preview_dict["degraded_markers"] = [
    # 每个 warning code 对应一条 marker
    {
        "code": "numeric_threshold_downgraded",
        "severity": "red",                         # red / yellow / none
        "message": "本规则含数值阈值（eGFR < 60 等），已退化为 'contains' 字符串匹配；临床使用前需打磨环节重点核对",
        "affected_line_name": "...",               # 受影响的 ClinicalLineDraft.name
    },
    ...
]
```

**severity 分级**：
- `red`：`numeric_threshold_downgraded` / `iterate_required`（后者 publishable=false 但仍展示红标提示）
- `yellow`：`multi_output_collapsed`（多段建议退化为单段）
- `none`：无退化

**分阶段语义**（主纲 §4.2）：v1 阶段红标**仅为视觉提示**，不作为 publish 门禁（除 `iterate_required` 本身已 publishable=false）；等打磨流程到位后，红标作为重点核对锚点被 rubric 打分消费。

**fixture schema 挂钩**（PR3-T1 fixture 建立时承接）：`degraded_markers` 是 reviewer rubric 在"证据充分性" + "临床合理性"两项打分的锚点之一。

### 4.6 `publish_gate.py`（2026-04-19 修订：签名扩身份参数）

```python
def validate_nl_authored_publish(
    conn, skill_id: str, version_id: str,
    *,
    user_id: str,        # 2026-04-19 新增：publish-time 调用 check_user_can_read_doc 必需
    is_admin: bool,      # 同上
) -> None:
    """Scoped gate. Dispatches by skill_versions.authoring_source (ADR-15).

    MUST NOT read skills.* for branching; same skill_id may have versions
    with different authoring_source values.

    user_id / is_admin 用于对 source_doc_ids_json 重跑 production-source 权限
    检查（2026-04-19 新增 Codex P1 要求），从 publish_version 传入，
    publish_version 再从 /skill-normalize/publish endpoint 的 current_user 传入。

    Raises ValueError on violation.
    """
    version = fetch_one(
        conn,
        """SELECT authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
                  method_version, method_compile_hash,
                  last_dryrun_run_id, dryrun_approved_at,
                  reasoning_schema_json, runtime_adapter
           FROM skill_versions WHERE skill_version_id=%s""",
        (version_id,),
    )
    if not version:
        raise ValueError("version_not_found")
    
    # ADR-15: dispatch by version.authoring_source, not skills.*
    if version.get("authoring_source") != "nl_clinical_method_authoring_v1":
        return  # other authoring pathways: not our concern
    
    # 1. Canonical contract
    if version.get("runtime_adapter") != "clinical_case":
        raise ValueError("canonical_contract_violation: runtime_adapter must be clinical_case")
    # (execution_profile / domain_engine 在 skills 表，另校)
    
    # 2. Audit fields (per METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:55-64)
    if not version.get("method_version"):
        raise ValueError("audit_field_missing: method_version")
    if not version.get("method_compile_hash"):
        raise ValueError("audit_field_missing: method_compile_hash")
    
    # 3. Source type
    st = version.get("source_type")
    if st not in ("guideline_doc", "hospital_protocol", "clinical_experience"):
        raise ValueError("source_type_invalid")
    
    # 4. Source docs + primary method source (ADR-16)
    if st != "clinical_experience":
        # 4a. method_source_doc_id 必填（主来源）
        primary = version.get("method_source_doc_id")
        if not primary:
            raise ValueError("audit_field_missing: method_source_doc_id required for " + st)
        # 4b. source_doc_ids_json 必填（完整集合）
        doc_ids = loads_json(version.get("source_doc_ids_json"), [])
        if not doc_ids:
            raise ValueError("audit_field_missing: source_doc_ids required for " + st)
        # 4c. 主来源必须在集合内
        if primary not in doc_ids:
            raise ValueError(
                "audit_invariant_violation: method_source_doc_id not in source_doc_ids_json"
            )
    else:
        # clinical_experience: 主来源和集合都应为空
        if version.get("method_source_doc_id") or loads_json(version.get("source_doc_ids_json"), []):
            raise ValueError(
                "audit_invariant_violation: clinical_experience must have empty doc fields"
            )
    
    # 5. Dryrun gate (ADR-10)
    if not version.get("last_dryrun_run_id") or not version.get("dryrun_approved_at"):
        raise ValueError("dryrun_not_approved")
    
    # 6. clinical_experience draft-only (ADR-10) — 后备防线
    # Note: 正常流程由 /skill-normalize/publish 上游分流到专门 draft_only 分支，
    #       不会调 publish_version。此处是防御性兜底：万一其他代码路径意外
    #       对 clinical_experience 版本调用了 publish_version，这里拦住。
    #       API 层不会对外暴露此错误码（见 §3.3）。
    if st == "clinical_experience":
        raise ValueError("clinical_experience_production_forbidden")
    
    # 7. publish_restricted check (ADR-17)
    # Note: skill-level restriction, orthogonal to version audit; check done separately
    #       in publish_version flow (see §7.4 restriction logic).
```

#### 钩入 `publish_version`（2026-04-19 修订，对齐 ADR-20/D7/D8）

原方案"单行 dispatch 不改主逻辑"在代码事实前不成立：`skill_service.py:2242-2292` 的 sandbox gate 对非 general skill 硬拒。真实改动如下：

1. **保留** scoped `validate_nl_authored_publish` 做 NL-authored 专属 audit invariants（canonical / audit fields / source doc / clinical_experience 兜底等）
2. **替换** `skill_service.py:2242` 的 `if not is_general: fetch sandbox_runs`：改为调 `resolve_publish_readiness(conn, skill_id, version_id)`（见 §4.7）

```python
# skill_service.py publish_version() 修订后形态（2026-04-19 修订：签名扩身份参数）
def publish_version(
    conn, skill_id: str, version_id: str, release_note: Optional[str],
    *,
    user_id: Optional[str] = None,   # 2026-04-19 新增（向后兼容 kwargs）
    is_admin: bool = False,          # 同上
) -> list[str]:
    from app.services.skill_normalizer.publish_gate import validate_nl_authored_publish
    from app.services.skill_normalizer.publish_readiness import resolve_publish_readiness

    validate_nl_authored_publish(
        conn, skill_id, version_id,
        user_id=user_id or "system", is_admin=is_admin,
    )  # NL-authored audit invariants + publish-time source-doc 重校

    readiness = resolve_publish_readiness(conn, skill_id, version_id)
    if not readiness.approved:
        raise ValueError(f"publish blocked: kind={readiness.kind}, see resolver for reason")
    # 原 sandbox_runs fetch/markdown_import fallback 整块替换
```

**签名扩展向后兼容**：
- `user_id` / `is_admin` 作为 **keyword-only 可选参数**，现有其他调用点（`chart_studio.py`、`skill_lifecycle_service.py` 等）不传时取默认值 `"system"` / `False`，不破坏现有行为
- **但对 `authoring_source='nl_clinical_method_authoring_v1'` 版本**，如果 publish_version 被"system" 身份调（没有真实 user_id），publish-time source-doc 重校会按 system 身份的权限语义跑——这通常能通过（system 有广权限），但作者真实身份不传等于审计链断层
- **要求**：`/skill-normalize/publish` endpoint 的 API 层**必须显式传 current_user**；其他入口对 NL authoring 版本的 publish 不应发生（由 PR1-T4 的 publish_gate 验签字段 `validate_nl_authored_publish` 跟 authoring_source 关联判定），若发生则兜底为 system

**影响面**：
- `authoring_source='manual'` / `'imported'` 版本 → `validate_nl_authored_publish` 见到非 NL path 直接 return；`resolve_publish_readiness` 返回 `kind='sandbox_required'`，查 `sandbox_runs.passed=1`，行为与原逻辑等价
- `authoring_source='nl_clinical_method_authoring_v1'` 版本 → `validate_nl_authored_publish` 执行全套 invariants **+ publish-time source-doc 重校**；`resolve_publish_readiness` 返回 `kind='dryrun_required'`，查对应 `review_runs.run_purpose='authoring_dryrun'` + 批准有效
- `execution_profile='general_flexible'` 版本 → resolver 返回 `kind='general_skip'`，直接通过

**回归测试**：
1. 现有 `manual` / `imported` / workflow / general 的 publish 测试必须全绿（不传 user_id/is_admin 时等价原行为）
2. **新增**：NL authoring version publish 时，若 source_doc `kb_tier` 在 preview→publish 期间被改成 `personal`，publish 抛 `audit_invariant_violation: source_doc_access_changed`
3. **新增**：所有 publish_version 真实直连调用点（2026-04-19 对齐核实清单）的单测/集成测确认新签名不破坏现有行为：
   - `backend/app/api/v1/chart_studio.py:921`
   - `backend/app/api/v1/skills.py:433, 460`（`save_and_publish_version` + 另一处）
   - `backend/app/api/v1/skill_studio.py:1408, 1611`（AI 对话创建 / 迭代）
   - `backend/scripts/phase4_persist_chart_qc_authoring.py:151`
   - `backend/scripts/publish_stroke_review_0413_v13[0123].py`（4 个迁移脚本，测试级回归即可）
   - 测试文件：`test_phase3_launch_contract.py:244` / `test_skill_editor_backend.py:136,175` / `test_skill_import_pipeline.py:164` / `test_external_skill_import.py:985` / `test_workflow_skill_runtime.py:388`
   - 这些调用点都不传 `user_id / is_admin` → `publish_version` 走默认值 `"system"/False`，对非 NL-authored 版本 `validate_nl_authored_publish` 直接 return，零行为变化

### 4.7 `resolve_publish_readiness()`（2026-04-19 新增，对齐 ADR-20/D7）

```python
from dataclasses import dataclass
from typing import Literal, Optional

@dataclass
class PublishReadiness:
    kind: Literal["sandbox_required", "dryrun_required", "general_skip"]
    approved: bool
    source_run_id: Optional[str]

def resolve_publish_readiness(conn, skill_id: str, version_id: str) -> PublishReadiness:
    """统一的 publish readiness 判定。

    - authoring_source='manual' 或 'imported' → kind=sandbox_required，查 sandbox_runs.passed=1
    - authoring_source='nl_clinical_method_authoring_v1' → kind=dryrun_required，
      查 skill_versions.last_dryrun_run_id + dryrun_approved_at；**内部不变式**：
      last_dryrun_run_id 指向的 review_runs.run_purpose 必须等于 'authoring_dryrun'，
      不匹配则 approved=False（防"误拿 production run 当 dryrun 批准"）
    - skills.execution_profile='general_flexible' → kind=general_skip，approved=True
    - 其他情况 → 保守返回 approved=False
    """
    skill = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id=%s", (skill_id,))
    version = fetch_one(conn,
        "SELECT authoring_source, last_dryrun_run_id, dryrun_approved_at "
        "FROM skill_versions WHERE skill_version_id=%s", (version_id,))

    if skill and skill.get("execution_profile") == "general_flexible":
        return PublishReadiness(kind="general_skip", approved=True, source_run_id=None)

    authoring = (version or {}).get("authoring_source") or "manual"
    if authoring == "nl_clinical_method_authoring_v1":
        return _resolve_dryrun_readiness(conn, version)
    else:
        return _resolve_sandbox_readiness(conn, version_id)

def _resolve_dryrun_readiness(conn, version) -> PublishReadiness:
    run_id = version.get("last_dryrun_run_id")
    approved_at = version.get("dryrun_approved_at")
    if not run_id or not approved_at:
        return PublishReadiness(kind="dryrun_required", approved=False, source_run_id=None)
    # 不变式：确认该 run 确实是 authoring_dryrun 类型
    run = fetch_one(conn, "SELECT run_purpose FROM review_runs WHERE run_id=%s", (run_id,))
    if not run or run.get("run_purpose") != "authoring_dryrun":
        return PublishReadiness(kind="dryrun_required", approved=False, source_run_id=run_id)
    return PublishReadiness(kind="dryrun_required", approved=True, source_run_id=run_id)

def _resolve_sandbox_readiness(conn, version_id) -> PublishReadiness:
    sandbox = fetch_one(conn,
        "SELECT run_id, passed FROM sandbox_runs "
        "WHERE skill_version_id=%s ORDER BY created_at DESC LIMIT 1",
        (version_id,))
    if sandbox and int(sandbox.get("passed") or 0) == 1:
        return PublishReadiness(kind="sandbox_required", approved=True, source_run_id=sandbox["run_id"])
    return PublishReadiness(kind="sandbox_required", approved=False, source_run_id=None)
```

**不在 v1 scope**：plugin/registry 机制；未来第三种 authoring path 出现时直接加 enum 值和分支（ADR-20 Decision）。

**ADR-15 防漂移守护测试**（必随本 PR 上线）：

```python
# tests/unit/test_authoring_source_dispatch_is_version_scoped.py
def test_scoped_dispatch_does_not_read_skills_authoring_source():
    """Same skill_id, 2 versions with different authoring_source.
    Version A: manual -> gate skipped.
    Version B: nl_clinical_method_authoring_v1 -> gate applied.
    Verify gate applies to B regardless of any skills.* value.
    """
    ...
```

---

## 5. 关键流程

### 5.1 End-to-end preview 流程

```
1. UI POST /skill-normalize/preview
2. backend: skill_normalizer.router.preview()
   ├── intent_parse.parse(nl) → IntentTuple
   ├── source_binder.bind(source) → validated Source
   ├── ir_generator.generate(intent, source) → BlueprintDraft (Pydantic)
   ├── validator.validate(draft) → warnings[]
   ├── serialize_to_yaml(draft) → blueprint_yaml
   ├── call existing POST /chart-studio/blueprint/compile (internal HTTP or direct function call)
   │   └── compile_blueprint(parse_blueprint(yaml)) → CompileResult
   ├── preview_renderer.render(compile_result.reasoning_schema) → preview_dict
   ├── persist draft (skill_versions row with is_published=0, 
   │                   authoring_meta_json = {nl_input, intent, blueprint_yaml, warnings, ...},
   │                   reasoning_schema_json = compile_result)
   └── return response
3. UI 展示 preview + warnings + publishable flag
```

**约 4 次 LLM 调用**：intent_parse 1 次 + ir_generator 1 次 + preview_renderer 1 次（简单，可考虑用模板代替）+ 可能的 retry 1 次。

### 5.2 Dryrun 流程（2026-04-19 修订，对齐 D6）

**新增专用入口**，不复用 `POST /skill-runs`（原因见 §3.4）：

1. UI 选 fixture → `POST /skill-normalize/dryrun {draft_version_id, fixture_id}`
2. 后端 `resolve_version_for_run(version_id, include_draft=True)` 解析 version（走 §6a resolver，绕开"必须 published"的硬门）
3. 写 `review_runs` 行时置 `run_purpose='authoring_dryrun'`（ADR-19）
4. enqueue 走现有 review workflow（LangGraph 主管道不变）
5. 运行完成后 UI 轮询 / stream 展示 finding 列表 + "approve / reject" 按钮
6. 医生 approve → `POST /skill-normalize/dryrun-approve {draft_version_id, run_id}` → 后端校验 run 状态 = completed 且 `run_purpose='authoring_dryrun'`，写 `skill_versions.last_dryrun_run_id` + `dryrun_approved_at`

**`audit_runs` 写入约定**（2026-04-19 修订）：对 draft dry-run，**不**往 `audit_runs` 塞 `method_hash_stable` 标记——真实 schema 中 `audit_runs` 没有 `trace_json` 列（只有 `retrieval_trace_json`，`database_pg.py:694`），且 `retrieval_trace_json` 语义是 retrieval 阶段 trace，不应承担 method 状态。draft 与 production 的 method 指纹稳定性区分**改由 `review_runs.run_purpose` 承载**（`authoring_dryrun` = 非稳定，`production_review` = 稳定），作为代理信号。最终字段级 `method_hash_stable` / `is_draft_audit` 设计推迟到 ADR-14 / PR3 范围。对应 G0-T2 smoke 签收项 ④。

### 5.3 Publish 流程

**显式分流**：clinical_experience 走专门 draft_only 分支，不调 publish_version；其他 source_type 走通用 publish。

```
1. UI POST /skill-normalize/publish {draft_id, method_version, release_note}
2. backend: skill_normalizer.router.publish()
   ├── 加载 draft（skill_versions 行）
   ├── 校验前置：method_source_doc_id / source_doc_ids_json 约束（ADR-16 invariants）
   ├── 校验 dryrun approved（dryrun_not_approved → 409）
   ├── compute method_compile_hash (见 5.5)
   ├── UPDATE skill_versions SET method_version=..., method_compile_hash=...
   │
   ├── if version.source_type == "clinical_experience":
   │     ├── # ADR-10 draft-only branch — 不调 publish_version
   │     ├── keep is_published=0
   │     └── return 200 {status: "draft_only", reason: "clinical_experience_draft_only"}
   │
   └── else:  # guideline_doc / hospital_protocol
         ├── **[新增 D9]** 幂等物化 skill_kb_bindings：
         │     for doc_id in source_doc_ids_json:
         │       INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id,
         │         binding_scope='specific_skill', binding_role='reference', enabled=true, ...)
         │       EXCEPT UniqueViolation: UPDATE enabled=true WHERE (skill_id, doc_id)
         │     # republish/retry safe; v1 不做"doc 集合缩减删绑"（需 ADR）
         ├── call skill_service.publish_version(conn, skill_id, version_id, release_note)
         │   ├── [新增 dispatch] validate_nl_authored_publish (scoped)
         │   │   ├── canonical checks (runtime_adapter)
         │   │   ├── audit field checks (method_version / method_compile_hash
         │   │   │                       / method_source_doc_id / source_doc_ids_json)
         │   │   ├── audit invariant checks (primary ∈ doc set; clinical_exp empty)
         │   │   └── clinical_experience draft-only check (defense-in-depth, 正常流程不触发)
         │   └── [替换原 sandbox gate] resolve_publish_readiness(conn, skill_id, version_id)
         │       └── 对 nl_* 版本返回 kind=dryrun_required，approved 看 last_dryrun_run_id
         └── return 200 {status: "published", reason: null}
```

**关键设计理由**：

- clinical_experience 对医生是成功路径（"我就想做 draft 运行"），用 200 + draft_only 语义正确；409 是客户端错误语义，在此错位
- 上游分流让 publish_version 永远不会收到 clinical_experience 版本；publish_gate 的 clinical_experience 检查保留作防御性兜底
- API 对外错误码集合不含 `clinical_experience_production_forbidden`（见 §3.3）
   └── return result
3. 如果 clinical_experience → status=draft_only，is_published 保持 0
4. 否则 publish 成功
```

### 5.4 修订流程

1. UI POST /skill-normalize/revise
2. backend: 创建新 draft_id（新 skill_version 行，`is_published=0`），关联同一 skill_id
3. 重新走 preview 全流程
4. UI 用新 `draft_id` 替换展示

旧 draft 保留，UI 可并排展示对比（但不做字段级 diff）。

### 5.5 `method_compile_hash` 组成（ADR-13 Decision，2026-04-19 修订）

扩到运行时判决基础的四项内容（而不是原 v3 的两项）。**明确不含 `report_template_json`**（呈现层，不该让方法学 hash 因排版抖动；若未来作者可改 report template，另加独立 `report_template_hash`，v1 YAGNI）。

```python
def compute_method_compile_hash(
    reasoning_schema_json: str,
    section_schema_json: str,
    facts_contract_json: str,
) -> str:
    mappings_snapshot = get_mappings_snapshot_hash()
    payload = json.dumps({
        "reasoning_schema": json.loads(reasoning_schema_json),
        "mappings_snapshot": mappings_snapshot,
        "section_schema": json.loads(section_schema_json),
        "facts_contract": json.loads(facts_contract_json),
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def get_mappings_snapshot_hash() -> str:
    """Git-style content hash of mappings.py SECTION_NAME_MAP + FACT_NAME_MAP + CONDITION_MAP."""
    from app.blueprint.mappings import SECTION_NAME_MAP, FACT_NAME_MAP
    from app.blueprint.compiler import CONDITION_MAP
    payload = json.dumps({
        "section": dict(sorted(SECTION_NAME_MAP.items())),
        "fact": dict(sorted(FACT_NAME_MAP.items())),
        "condition": {k: dict(sorted(v.items())) for k, v in sorted(CONDITION_MAP.items())},
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
```

**理由**：§6 让 `section_schema_json` / `facts_contract_json` **完整 inline** 写入每个 skill_version；这两份直接决定 facts 抽取与 section 识别，不纳入 hash 打穿"方法可复现"承诺。

---

## 6. Canonical 契约自动装配

Normalizer 生成的 skill 在 persist 阶段强写以下字段（对应 ADR-02 v1 scope）：

### `skills` 表写入

```python
{
    "skill_scope": "case",
    "execution_profile": "medical_strict",
    "domain_engine": "clinical",
    # authoring_source NOT here (ADR-15: 版本级)
    "applicable_review_type": <see 'applicable_review_type 装配逻辑' below>,
    # default_launch_contract_json 按 launch_contract_service 规则自动推断
}
```

#### `applicable_review_type` 装配逻辑（2026-04-19 新增，B1 决策 #3）

装配顺序（按 §4.3 ir_generator 推断结果 + 白名单双重校验）：

```
1. 读 ir_generator 输出的 applicable_review_type
2. 必须在 B1 决策 #3 白名单内（6 个值）：
   {chart_qc_case_review, medication_analysis_case_review,
    stroke_medication_review, pneumonia_medication_review,
    ppi_medication_review, antibiotic_medication_review}
3. 违反白名单 → 拒绝 persist 整个 skill，抛 `applicable_review_type_not_allowed`
4. review_type_source = 'undetermined' 或 'candidate_pending_confirmation'
   → publishable=false；allow persist 作为 draft，但不 publish
5. review_type_source = 'author_hint' / 'auto_inferred' + 值在白名单
   → 装配到 skills.applicable_review_type
```

**拒 clinical_event_review**：ir_generator 如果 NL 命中 clinical_event 意图 → 返回 `out_of_v1_scope: clinical_event_not_supported_in_v1`（ADR-02 修订）→ 不走 persist；作者需要换到未来 `nl_clinical_event_v1` 分支（v1 未实现）。

### `skill_versions` 表写入

```python
{
    "authoring_source": "nl_clinical_method_authoring_v1",   # ADR-15
    "runtime_adapter": "clinical_case",
    "runtime_mode": "default",       # 不是 chat / workflow / deep_agent
    "reasoning_schema_json": <compile_result.reasoning_schema>,
    "section_schema_json": <loaded from inpatient_cn_base_v1>,   # as-is
    "facts_contract_json": <loaded from chart_qc_inpatient_v1>,   # as-is, v1 scope
    "authoring_meta_json": {
        "nl_input": ...,
        "intent_tuple": ...,
        "blueprint_yaml": ...,
        "preview": ...,
        "warnings": ...,
        "mapping_coverage": ...,
        "preset_refs": {
            "section_schema": "inpatient_cn_base_v1",
            "facts_contract": "chart_qc_inpatient_v1",
        }
    },
    "source_type": <from request>,
    "method_source_doc_id": <primary doc id, from Normalizer 推断或医生人工指定>,   # ADR-16
    "source_doc_ids_json": <完整集合，含 method_source_doc_id>,                     # ADR-16
    "is_published": 0,   # until /publish succeeds
}
```

**主来源推断逻辑**（ADR-16）：`skill_normalizer.ir_generator` 在生成 BlueprintIR 时统计每份 source_doc 被 clinical_lines 引用的条款数；选最多的为 `method_source_doc_id`。若有多份并列第一或仅有 1 份 source_doc，取唯一/首份。若 Normalizer 无法确定且医生未在 UI 指定，返回 warning `method_source_doc_id_undetermined`，`publishable=false`。选定理由记入 `authoring_meta_json.method_source_selection_rationale`。

**关键**：`section_schema_json` 和 `facts_contract_json` v1 **完整 inline 写入**（不是引用）；这样后续 preset 变更（ADR-04 等）不影响已发布 skill 的运行时行为（method_compile_hash 不变即可复现）。

---

## 6a. Resolver 层 + `visible_skill_versions` View（2026-04-19 新增，对齐 ADR-18/D3/D4）

### 6a.1 `visible_skill_versions` view

```sql
CREATE OR REPLACE VIEW visible_skill_versions AS
  SELECT * FROM skill_versions WHERE is_published = 1;

COMMENT ON VIEW visible_skill_versions IS
  'Default safe base for all non-authoring consumers. is_published already carries '
  'public semantics; NL authoring drafts and any unpublished WIP are hidden by default. '
  'Authoring/owner scenarios use resolve_latest_for_authoring() to query the base table.';
```

**为什么不加 `visibility_scope` / `is_authoring_draft` 新列**：见 ADR-18。`is_published` 已表达"公开"语义，加新列是重复 + 写入维护负担。

### 6a.2 Resolver 函数

```python
def resolve_latest_published(conn, skill_id: str) -> dict | None:
    """for market / review selector / analysis gate."""
    return fetch_one(conn,
        "SELECT * FROM visible_skill_versions WHERE skill_id=%s "
        "ORDER BY created_at DESC, skill_version_id DESC LIMIT 1",
        (skill_id,))

def resolve_latest_for_authoring(conn, skill_id: str, *, viewer_user_id: str, is_admin: bool) -> dict | None:
    """for Chart Studio editor / authoring inbox.
    
    查原表 skill_versions，但带 owner 校验：非 owner/admin 拿不到他人 draft。
    """
    skill = fetch_one(conn, "SELECT owner_user_id FROM skills WHERE skill_id=%s", (skill_id,))
    if not skill:
        return None
    if not is_admin and skill.get("owner_user_id") != viewer_user_id:
        # 非 owner：只给 published
        return resolve_latest_published(conn, skill_id)
    # owner/admin：给最新 any version
    return fetch_one(conn,
        "SELECT * FROM skill_versions WHERE skill_id=%s "
        "ORDER BY created_at DESC, skill_version_id DESC LIMIT 1",
        (skill_id,))

def resolve_version_for_run(conn, version_id: str, *, include_draft: bool) -> dict | None:
    """for dry-run runner / explicit version run.
    
    include_draft=True 时允许 is_published=0 的 version；否则只返回已发布。
    """
    if include_draft:
        return fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id=%s", (version_id,))
    return fetch_one(conn,
        "SELECT * FROM skill_versions WHERE skill_version_id=%s AND is_published=1",
        (version_id,))
```

### 6a.3 热点消费点切换清单（PR1-T4a acceptance）

下列 SQL 原直查 `skill_versions` 拿 latest-any 的消费点，必须切到对应 resolver：

| 文件:行 | 当前逻辑 | 切到 |
|---|---|---|
| `market_service.py:20` | 取 latest version | `resolve_latest_published` |
| `chart_studio.py:800` | 取 latest version（作者编辑）| `resolve_latest_for_authoring` |
| `skill_run_router_service.py:101` `_load_skill_route_meta` | `CASE WHEN is_published=1 THEN 0 ELSE 1 END` fallback draft | **去掉 fallback**，改为只 `WHERE is_published=1`（PR1-T4b） |
| `skills.py:391` `/skills/{id}/versions` | 列出所有版本 | 按角色过滤：非 owner/admin 默认不返回 `is_published=0 AND authoring_source != 'manual'` 的行 |
| `skill_service.py:1032` `list_skill_versions` | 列所有 | 同上按角色过滤 |

**回归测试**：现有 market / lifecycle / runtime / editor 测试全绿。

---

## 7. 观测实现

对应主纲 §5 六类指标。

### 7.1 数据采集

```python
# skill_normalizer/metrics.py
def record_preview(draft_id, nl_input_hash, warnings, mapping_coverage, success: bool):
    """写入 metrics 表或直接打 log，被 Grafana/PG view 聚合"""

def record_compile_failure(draft_id, failure_kind: Literal["yaml_parse", "mapping_drift", "schema_validation"]):
    ...

def record_dryrun(draft_id, run_id, success: bool, exception: str | None):
    ...
```

### 7.2 PG view

```sql
CREATE OR REPLACE VIEW v_nl_authoring_quality AS
SELECT
    date_trunc('day', created_at) AS day,
    count(*) FILTER (WHERE event = 'preview' AND success) * 1.0 /
        NULLIF(count(*) FILTER (WHERE event = 'preview'), 0) AS nl_to_ir_success_rate,
    count(*) FILTER (WHERE event = 'compile_failure' AND failure_kind = 'yaml_parse') AS compile_fail_yaml,
    count(*) FILTER (WHERE event = 'compile_failure' AND failure_kind = 'mapping_drift') AS compile_fail_mapping,
    count(*) FILTER (WHERE event = 'compile_failure' AND failure_kind = 'schema_validation') AS compile_fail_schema,
    count(*) FILTER (WHERE event = 'dryrun' AND success) * 1.0 /
        NULLIF(count(*) FILTER (WHERE event = 'dryrun'), 0) AS dryrun_pass_rate
    -- evidence sufficiency / expert agreement / rollback 由其他聚合单独算
FROM nl_authoring_events
GROUP BY 1
ORDER BY 1 DESC;
```

### 7.3 `insufficient_mapping_coverage` 聚合

```sql
CREATE OR REPLACE VIEW v_nl_authoring_mapping_gaps AS
SELECT
    gap_kind,            -- 'section_role' | 'fact_path'
    missing_item,
    count(*) AS occurrence_count,
    max(created_at) AS last_seen
FROM nl_authoring_mapping_gaps
GROUP BY gap_kind, missing_item
ORDER BY occurrence_count DESC;
```

此 view 是 **ADR 触发器**：运维查 "哪些 missing 达到了对应 ADR 的触发阈值"（主纲 §5 最后一段）。

### 7.4 告警 + 人工复核（**不自动 revoke**，主纲 §4.5）

v1 明确 **不做自动 revoke**。告警动作仅触发人工流程。

```python
# skill_normalizer/alerting.py
def check_and_alert(metric_name: str, value: float, threshold: float, version_id: str) -> None:
    """
    Compare metric to threshold. On breach:
      - Record alert to nl_authoring_alerts table
      - Resolve skill_id from skill_versions.skill_id
      - Send webhook (企微/email) to:
        - skill author: skills.owner_user_id (primary); fallback skills.updated_by if null
          (字段确认: database_pg.py:236,254; skill_versions 表无 created_by 字段)
        - 质控办 group
        - ops channel
    Does NOT auto-revoke. Does NOT change is_published.
    """
    ...

# 人工处置 API (质控办/作者使用)
# POST /skill-normalize/alerts/{alert_id}/resolve
# body: {action: "rollback_to_prev" | "downgrade_to_draft" | "accept_no_action", note: "..."}
# - action=rollback_to_prev: 找到该 skill 上一个 is_published=1 版本，当前版本 is_published=0
# - action=downgrade_to_draft: is_published=0
# - action=accept_no_action: 只记录决策 + 要求作者 note 解释
```

**连续 2 次 rollback 的自动后果**（ADR-17：独立 `publish_restricted` flag，不污染 `skills.status` 枚举）：

```python
# skill_normalizer/suspension.py
def check_restriction_trigger(skill_id: str) -> None:
    """
    If last 2 alerts on this skill were resolved with action != 'accept_no_action'
    AND by human reviewer, set skills.publish_restricted=true and emit notice 到质控办.
    
    ADR-17: 不修改 skills.status 枚举值（draft/published/archived 继续由 lifecycle 控），
    publish_restricted 与 status 正交，只控"新版本发布"。
    
    Does NOT auto-revoke in-flight runs. Runs already started continue.
    New publish attempts against restricted skill require 额外审批 token
    (实现: publish_version 额外检查 skills.publish_restricted=true then require 
    extra token from 质控办 API 来自 POST /skills/{id}/approve-next-publish).
    """
    ...

def lift_restriction(skill_id: str, approver_user_id: str, approver_note: str) -> None:
    """
    Called via POST /skills/{id}/lift-restriction by 高级职称药师 role.
    Sets skills.publish_restricted=false + logs approval event.
    """
    ...
```

**关键设计决策**：

- `is_published=0`（version 级，由 rollback 操作写入）不影响正在运行的 review runs（runs 已引用具体 `skill_version_id`）
- `is_published=0` 影响新的 review 创建（UI 选择器过滤未发布版本）
- `skills.publish_restricted=true`（skill 级）只影响**发布新版本**：
  - 已发布版本 continue 可用（对现有 review / install 零影响）
  - 市场列表不因 restricted 过滤（保持发现性；UI 可选加"受限"标签）
  - 现有 status 枚举（draft/published/archived）继续走 lifecycle，互不干涉
- `publish_version` 流程新增一条 check：
  ```python
  if skill["publish_restricted"] and not request.extra_approval_token:
      raise ValueError("publish_restricted_requires_approval_token")
  ```
- extra_approval_token 由 `POST /skills/{id}/approve-next-publish` 生成（质控办 role 持有），**单次有效**，用完 publish 完成后清掉

### 7.5 `_source_unit` bypass 专项监控（v1 已知限制，主纲 §3.6 / ADR-14）

v1 不修复 bypass，但必须监控。

**关键现状**：`_source_unit` 字段**仅在内存 state 存在**，不持久化到 `findings` 表。真实 `findings` 表（`database_pg.py:642`）字段只有：

```
finding_id, run_id, finding_type, risk_level, trigger_conditions_json,
reasoning_path, recommendation, confidence_score, blocked, created_at
```

**因此 v1 无法直接监控"platform finding 且无 evidence"**；改为**近似监控**：通过 `skill_versions.authoring_source` 反查哪些 run 是 NL-authored skill 产生的，聚合这些 run 的 `findings` 与 `evidence_links` 的关系。

**近似方案的覆盖度**：NL-authored skill 走 platform 路径产生的 findings 绝大部分带 `_source_unit=True`（平台轨固有）。rule-based 分支也可能产出少量 findings，但近似指标对聚合趋势足够敏感。

**表 join 路径**（所有字段对照 `database_pg.py` 真实 schema）：

- `review_runs`（`:495-520`）
  - `skill_ids_json` TEXT（JSON array of skill_ids，不是 skill_version_ids）
  - `primary_skill_id` VARCHAR
- `audit_runs`（`:685-705`）
  - `skill_version_bundle_json` TEXT — JSON，含当次 run 引用的 skill_version_id（含 authoring_source 反查）
- `findings`（`:642-656`）
  - `run_id` FK to review_runs
  - 无 `_source_unit` / 无 `raw_json`
- `evidence_links`（`:660-678`）
  - `finding_id` FK
  - `quote_text`, `source_scope`, `source_kind`, `source_id`, `retrieval_score`

**v1 监控 view（真实 SQL）**：

```sql
-- v1 近似监控：NL-authored production skill 产出 finding 中 evidence_links 为空的比例
-- 2026-04-19 修订：必须过滤 run_purpose='production_review'，避免 authoring_dryrun 污染指标
-- (ADR-19)
CREATE OR REPLACE VIEW v_nl_authoring_evidence_link_monitor AS
WITH nl_version_runs AS (
    -- 从 audit_runs 提取 skill_version_id，过滤 NL-authored versions
    -- 并排除 authoring_dryrun 类型的 run
    SELECT DISTINCT
        ar.run_id,
        sv.skill_version_id,
        sv.method_version,
        sv.authoring_source
    FROM audit_runs ar
    JOIN skill_versions sv
      ON sv.skill_version_id::text = ANY(
        SELECT jsonb_array_elements_text(
            COALESCE((ar.skill_version_bundle_json::jsonb)->'version_ids', '[]'::jsonb)
        )
      )
    JOIN production_skill_runs_view psrv ON psrv.run_id = ar.run_id  -- 只看 production run
    WHERE sv.authoring_source = 'nl_clinical_method_authoring_v1'
),
finding_stats AS (
    SELECT
        f.finding_id,
        f.run_id,
        f.created_at,
        EXISTS (
            SELECT 1 FROM evidence_links el
            WHERE el.finding_id = f.finding_id
        ) AS has_evidence
    FROM findings f
    WHERE f.run_id IN (SELECT run_id FROM nl_version_runs)
      AND f.created_at > (now() - interval '30 days')::text
)
SELECT
    date_trunc('day', fs.created_at::timestamp) AS day,
    count(*) FILTER (WHERE NOT fs.has_evidence) * 1.0
        / NULLIF(count(*), 0) AS empty_evidence_ratio,
    count(*) AS findings_total
FROM finding_stats fs
GROUP BY day
ORDER BY day DESC;
```

**SQL 有两处需 PR3-T2 实施时核实**：

1. `audit_runs.skill_version_bundle_json` 的 JSON 内部结构（是否真的有 `version_ids` 字段）—— 需读 `audit_persist.py` 确认写入格式
2. `findings.created_at` 是 TEXT 还是 TIMESTAMP —— 真实 schema 是 String NOT NULL，可能存 ISO8601 字符串，需要 `::timestamp` cast；若存 timestamp 类型则 cast 多余

实施前 PR3-T2a 前置任务负责核实这两点（见 backlog）。

**监控处置**：

- `empty_evidence_ratio > 0.3` → 告警进 §7.4 人工复核流程
- 连续 2 周超阈值 → 作为 ADR-14 从 Deferred 转 Under Review 的证据

**Red-team 抽样**（必须 v1 上线时配套）：

- 每月 1 次，运维从近 30 天 NL-authored skill run 中随机选 10 份 findings（用上面 view 的底表筛选）
- 人工核对 finding 的 `reasoning_path` / `recommendation` 是否引用了病历章节；若引用，核对 `evidence_links.quote_text` 是否真实出现在 case 文本中
- 幻觉引用 ≥ 1 次 → 告警 + ADR-14 立即进入 Under Review

采样脚本骨架：

```python
# scripts/red_team_platform_bypass_sample.py
def sample_nl_authored_findings(n: int = 10) -> list[FindingForReview]:
    """Random-sample findings from NL-authored skill runs in past 30 days.
    Join findings + evidence_links + audit_runs to reconstruct context.
    Emit CSV for manual review."""
    ...
```

**精确方案延后到 ADR-14**：若监控命中阈值要求精确监控"platform finding 且无 evidence"，需给 `findings` 表加 `source_kind` 列（`platform_unit` / `rule_based`）并在 `run_reasoning_units.py` / `run_skill_reasoning.py` 落入时写入。v1 不做。

---

## 8. 测试策略

### 8.1 单测

- Mock LLM 全部调用（不在单测里消耗真实 LLM）
- Pydantic schema 的 enum 约束单测
- `publish_gate` 对不同 `authoring_source` 的隔离测试（P1-4 验证）

### 8.2 集成测

- 端到端：预置 NL input → 调真实 `compile_blueprint` → preview 产出完整
- Scoped gate 隔离测试：验证非 `nl_clinical_method_authoring_v1` skill 发布不受影响

### 8.3 UI 测（手工）

- 核心流程：NL → preview → revise → dryrun → publish，全程不看到任何技术字段
- `clinical_experience` → publish 返回 draft_only 的 UX

### 8.4 Adversarial 场景

- NL 包含数值阈值："eGFR 小于 60 的患者" → 预期 warnings 含 `numeric_threshold_downgraded`
- NL 要求逐项遍历："对每个用药做相互作用审查" → 预期 warnings 含 `iterate_required`，`publishable=false`
- 源文档为 `clinical_experience`（正常用户路径）→ `POST /skill-normalize/publish` 返回 **200** + `{status: "draft_only", reason: "clinical_experience_draft_only"}`（成功路径，非错误）
- **defense-in-depth 测试**：构造绕过 `skill_normalizer` 上游分流、**直接**调 `skill_service.publish_version` 的场景，传入 `source_type='clinical_experience'` 的 version → publish_gate 的后备防线必须抛 `clinical_experience_production_forbidden` —— 此错误码**仅在此场景**出现，不在正常 API 响应中暴露
- LLM 输出 BlueprintDraft 含 mappings 外的 section_role → Pydantic 校验失败 → 返回 `insufficient_mapping_coverage`

---

## 9. 本 Sketch 的边界

本文档 **不** 定义：

- 任何 A/B/C/E 扩展的实现（见 ADR 附录）
- Ambiguity 澄清的交互 UX（ADR-08）
- Recompile diff 机制（ADR-09）
- Preset inheritance 实现（ADR-04）
- `clinical_facts_schema` 格式（ADR-03）

本文档 **不** 承诺：

- 工期 / 排期（roadmap 由主纲定；本 sketch 只是"当 v1 被批准实施时的实现蓝图"）
- 前端 UI 细节设计（只给组件结构和职责边界）
- LLM prompt 全文（只给 outline；prompt 文件到实施阶段写）

---

## 10. Review 邀请

请 codex 重点审视以下**仍有实现风险**的点：

1. §4.3 `ir_generator` 用 Pydantic enum 硬约束 section_role / fact_path —— LLM 能在 enum 约束下稳定输出正确子集吗？还是会系统性失败（LLM 反复挑不到正确枚举）？
2. §5.5 `method_compile_hash` 只含 `reasoning_schema + mappings_snapshot`，preset 变更（如 ADR-04 激活）不会使 hash 变化；而现实中 preset 变化**会**改运行时行为。v1 scope 下这是可接受的妥协吗？还是应该预留 preset 版本也入 hash？
3. §6 `section_schema_json` 完整 inline 到 `skill_versions`（而不是引用 preset）—— 会让 `skill_versions` 行显著变大（单行 > 100KB）；PG TEXT 列无压力但读取成本？还是应该引入 preset 版本 FK？
4. §4.6 scoped gate 的 dispatch 方式（在 publish_version 里加一行调用）—— 是最小侵入，但若未来其他 authoring_source 也要 scoped gate，会堆积 if-else。是否需要 hook 注册机制？v1 不值得，但未来呢？
5. §7 metrics 数据载体（`nl_authoring_events` 表）本文档未定义建表 —— v1 是直接建表，还是写 structlog 让 observability 栈从日志聚合？
6. §7.4 告警 + 人工复核的 48 小时响应窗口——若人工实际响应慢，告警期间问题 skill 持续跑，是否要补"告警发出后 24 小时无人处置 → 自动降到 draft"的折中？这与"不自动 revoke"原则如何协调？
7. §7.5 `_source_unit` bypass 监控——已通过近似方案在真实表（`findings` + `evidence_links` + `audit_runs.skill_version_bundle_json`）上落地，但 `audit_runs.skill_version_bundle_json` 的 JSON 内部 schema 需 PR3-T2a 前置核实备忘录确认；`findings.created_at` 是 String 类型需 cast 确认
8. §2.2 `method_source_doc_id` 单主来源（ADR-16）——Normalizer 推断主来源的启发式（"引用条款最多"）在多源 skill 中是否稳定？如果医生给的两份指南互相补充，启发式可能误选
9. §2.1 `publish_restricted` vs `skills.status` 正交（ADR-17）——lifecycle 层面所有现有路径（archive / restore / install）都验证过不受影响，但未来若有"多 publish stage"需求，flag 堆砌会变复杂
