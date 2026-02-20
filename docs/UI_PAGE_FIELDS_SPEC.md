# 药学点评项目：页面字段清单（表单级）

更新时间：2026-02-19
用途：用于原型设计、前后端接口对齐、验收清单。

---

## 1. 用户端字段清单

## 1.1 页面 B：新建点评（Create Review）

### 区块：病历上传
- `case_name`（文本，必填）
- `patient_id_masked`（文本，必填，脱敏ID）
- `pdf_files[]`（文件，必填，支持多PDF）
- `source_type`（枚举：门诊/住院/其他）
- `visit_date`（日期，可选）

### 区块：点评类型
- `review_types[]`（多选，必填）
  - `stroke_medication_review`
  - `pneumonia_medication_review`
  - `ppi_review`
  - `antibiotic_review`

### 区块：附加信息（可选）
- `chief_complaint`（长文本）
- `known_allergies`（文本）
- `comorbidities`（标签输入）
- `manual_notes`（长文本）

### 区块：执行参数
- `strict_mode`（布尔，默认 true）
- `evidence_detail_level`（枚举：brief/full，默认 full）
- `allow_insufficient_judgement`（布尔，默认 true）

### 操作按钮
- `save_draft`
- `start_review`

---

## 1.2 页面 C：点评记录（Review Jobs）

### 列表字段
- `run_id`
- `case_name`
- `patient_id_masked`
- `review_types`
- `status`（queued/running/success/failed）
- `created_at`
- `duration_ms`
- `operator`

### 筛选字段
- `status`
- `review_type`
- `date_from/date_to`
- `keyword`

### 行操作
- `view_detail`
- `retry_run`（失败任务可见）
- `download_report`

---

## 1.3 页面 D：点评结果详情（Review Detail）

### 总览字段
- `run_id`
- `overall_risk_level`（high/medium/low）
- `overall_summary`
- `model_info`（如 Qwen3 32B）
- `skill_versions_used[]`
- `kb_snapshot_id`

### Findings 列表字段（逐条问题）
- `finding_id`
- `finding_type`（合理/不合理/待核实/无法判断）
- `risk_level`
- `trigger_conditions[]`
- `reasoning_path`
- `recommendation`
- `confidence_score`（可选）

### 证据字段（每条 finding 下）
- `evidence_id`
- `doc_title`
- `doc_version`
- `page_no`
- `paragraph_id`
- `quote_text`
- `retrieval_score`

### 操作按钮
- `export_pdf`
- `export_markdown`
- `mark_for_recheck`

---

## 1.4 页面 E：报告中心（Reports）

### 列表字段
- `report_id`
- `run_id`
- `case_name`
- `generated_at`
- `skill_version_bundle`
- `kb_snapshot_id`
- `report_hash`

### 操作
- `download_pdf`
- `download_markdown`

---

## 2. 管理端字段清单

## 2.1 页面 H：Skill 列表（Skill List）

### 列表字段
- `skill_id`
- `skill_name`
- `skill_category`（疾病/药物）
- `current_version`
- `status`（draft/published/archived）
- `updated_at`
- `updated_by`

### 操作
- `create_skill`
- `edit_skill`
- `clone_skill`
- `archive_skill`

---

## 2.2 页面 I：Skill 编辑器（Skill Editor）

### 基础信息
- `skill_name`（必填）
- `skill_code`（唯一，必填）
- `skill_category`（必填）
- `applicable_review_type`（必填）

### 药师自然语言区
- `clinical_intent`（长文本，必填）
- `logic_notes`（长文本，必填）
- `contraindication_notes`（长文本，可选）

### 模板结构区（半结构化）
- `input_schema`（JSON/YAML）
- `output_schema`（JSON/YAML）
- `rule_templates[]`（条件模板）
- `risk_mapping_rules[]`（风险映射）

### 编译结果区
- `compiled_dsl`（只读或可微调）
- `validation_result`（pass/warn/error）
- `validation_messages[]`

### 操作
- `auto_compile`
- `validate_dsl`
- `save_draft`

---

## 2.3 页面 J：知识库管理（KB Manager）

### 文献列表字段
- `doc_id`
- `doc_title`
- `doc_type`（指南/文献/共识）
- `version_label`
- `effective_date`
- `upload_status`
- `parse_status`
- `index_status`

### 解析质量字段
- `total_pages`
- `ocr_pages`
- `parse_failed_pages`
- `quality_score`

### 绑定关系
- `bound_skills[]`
- `binding_scope`（global/specific_skill）

### 操作
- `upload_docs`
- `reparse_doc`
- `reindex_doc`
- `bind_to_skill`

---

## 2.4 页面 K：沙箱试跑（Sandbox）

### 输入字段
- `skill_version_id`（必填）
- `test_case_file`（必填）
- `kb_snapshot_id`（可选，默认当前）
- `run_mode`（quick/full）

### 输出字段
- `matched_rules[]`
- `generated_findings[]`
- `evidence_hits[]`
- `warnings[]`
- `hard_blockers[]`（如“有结论无证据”）

### 操作
- `run_sandbox`
- `save_as_baseline_case`

---

## 2.5 页面 L：发布中心（Release Center）

### 发布字段
- `skill_id`
- `from_version`
- `to_version`
- `release_note`
- `release_by`
- `released_at`

### 回滚字段
- `rollback_target_version`
- `rollback_reason`

### 操作
- `publish`
- `rollback`
- `compare_versions`

---

## 2.6 页面 M：运行审计（Audit & Trace）

### 审计字段
- `run_id`
- `case_id`
- `skill_version`
- `kb_snapshot_id`
- `model_name`
- `prompt_hash`
- `retrieval_trace_id`
- `started_at/ended_at`
- `status`

### 质量字段
- `finding_count`
- `evidence_link_rate`
- `insufficient_judgement_count`
- `error_type`

### 操作
- `view_trace`
- `export_audit`
- `replay_run`（仅管理员）

---

## 2.7 页面 N：系统设置（System Admin）

### 模型配置
- `default_model`（Qwen3 32B）
- `temperature`
- `max_tokens`
- `timeout_seconds`
- `retry_policy`

### 工具调用配置
- `tool_calling_enabled`
- `required_tools[]`
- `tool_timeout_ms`

### 队列配置
- `max_concurrency`
- `queue_limit`
- `retry_on_failure`

### 操作
- `save_settings`
- `reset_to_default`

---

## 3. MVP 首批实现字段（建议）

若先做最小闭环，优先实现：
- 页面 B：上传、点评类型、开始点评
- 页面 C：任务状态列表
- 页面 D：finding + evidence 展示
- 页面 H/I：skill 列表 + 编辑 + 编译校验
- 页面 J：文档上传 + 解析/索引状态
- 页面 K：沙箱试跑
- 页面 L：发布/回滚

其余字段可在二迭代补齐。


## 2. 管理端字段清单（Document-first）

### 2.1 页面 M1：规则文档导入
- `rule_doc_file`（文件，必填，支持 pdf/docx/md）
- `rule_doc_type`（枚举：disease_review/prescription_review/drug_topic_review）
- `target_review_types[]`（多选，必填）
- `source_guideline_version`（文本，可选）
- `auto_compile`（布尔，默认 true）

### 2.2 页面 M2：解析结果校核
- `parse_job_id`
- `policy_facts[]`
- `dsl_draft`
- `conflict_items[]`
- `missing_items[]`
- `review_comment`
- `manual_patch`（高级修订，可选）

### 2.3 页面 M3：发布中心
- `skill_version_candidate`
- `sandbox_result`
- `approval_status`
- `publish_action`
- `rollback_to_version`

## 4. Method Distillation 字段映射 (2026-02-20)

### 4.1 Method Distillation Viewer (原 Skill Editor)
- **输入:** `source_doc_id`
- **展示:**
    - `thinking_logic_tree`: 树状或流程图展示 Method 的决策逻辑。
    - `evidence_requirements`: 每个逻辑节点需要的证据类型（e.g., "Need Contraindication Table"）。
    - `compile_hash`: 编译后的指纹。

### 4.2 Review Detail (Enhanced)
- **新增字段:**
    - `method_version_used`: (e.g., "v1.2")
    - `method_source`: (e.g., "Guideline 2026-02.pdf")
    - `thinking_trace`: 展示 Method 决策树的执行路径 (Highlighed Path)。

---
**版本声明：** 本文件已与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 对齐；如冲突以新文档为准（截至2026-02-20）。

