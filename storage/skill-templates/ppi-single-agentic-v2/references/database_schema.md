# SQLite 知识库结构

数据库文件：`/skill/references/ppi_distilled_kb.sqlite`

构建脚本：`/skill/scripts/build_ppi_distilled_kb.py`

## 表

### metadata

数据库元信息。

### drug_aliases

PPI 药品别名表，用于把商品名、通用名、英文名规范为 canonical name。

字段：

- `alias`
- `canonical_name`
- `entry_id`
- `class_id`
- `payload_json`

### indication_concepts

适应证概念关键词表。

字段：

- `concept_id`
- `keywords_json`
- `payload_json`

### conditional_indications

条件适应证表。用于表达“多个信号同时存在时才支持”的场景。

字段：

- `condition_id`
- `display_name`
- `indication_tag`
- `rationale`
- `required_signals_json`
- `payload_json`

### negative_boundaries

负向边界表。用于表达指南明确不推荐或应复核的场景。

字段：

- `boundary_id`
- `display_name`
- `kind`
- `guidance_note`
- `trigger_logic_json`
- `payload_json`

### dose_regimens

说明书蒸馏出的剂量、频次、途径和疗程方案。

字段：

- `regimen_id`
- `drug_name`
- `indication_text`
- `indication_tags_json`
- `route`
- `single_dose_min`
- `single_dose_max`
- `single_dose_text`
- `dose_unit`
- `frequency_text`
- `frequency_normalized_json`
- `duration_min_days`
- `duration_max_days`
- `duration_text`
- `payload_json`

### ddi_interactions

药物相互作用表。

字段：

- `interaction_id`
- `drug`
- `aliases_json`
- `anchor_ppis_json`
- `applies_class_wide`
- `severity`
- `mechanism`
- `monitoring`
- `ppi_management`
- `payload_json`

### administration_constraints

给药约束表，主要用于注射剂和静滴。

字段：

- `constraint_id`
- `drug_name`
- `required_route`
- `route_scope_json`
- `source_note`
- `payload_json`

### evidence_refs

所有 source-backed evidence 的统一表。

字段：

- `ref_id`
- `owner_type`
- `owner_id`
- `doc_id`
- `doc_title`
- `page_no`
- `paragraph_id`
- `section`
- `quote_text`
- `source_chunk_id`
- `source_type`
- `retrieval_score`
- `payload_json`

## 查询工具

优先使用 `/skill/scripts/ppi_review_tools.py`，不要直接写 SQL。

可用命令：

- `normalize-prescription`
- `query-indication`
- `query-dose-regimen`
- `query-ddi`
- `query-administration`
- `get-evidence`

`query-indication` 返回中：

- `concept_matches[].evidence` 是命中普通适应证概念时可引用的说明书/指南依据。
- `conditional_matches[].evidence` 是命中条件适应证时可引用的依据。
- `negative_boundary_matches[].evidence` 是命中负向边界时可引用的依据。
- `indication_scope_evidence` 是当前药品说明书/知识库中的适应证范围依据，可用于“未命中充分适应证，需复核”的说明。
- `conditional_misses` 只描述未满足的条件，不携带、也不得替代 finding evidence。
