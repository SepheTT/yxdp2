# 药学点评项目：前后端 API 字段映射（MVP）

更新时间：2026-02-19
用途：将 UI 字段与后端接口请求/响应对齐，便于并行开发。

---

## 1. 约定

- Base URL: `/api/v1`
- 数据格式：`application/json`
- 文件上传：`multipart/form-data`
- 时间格式：ISO8601
- 所有 ID 使用字符串（UUID）

标准响应包裹：

```json
{
  "success": true,
  "data": {},
  "error": null
}
```

---

## 2. 用户端 API 映射

## 2.1 新建点评任务

### Endpoint
`POST /reviews`

### UI 来源（页面 B）
- `case_name`
- `patient_id_masked`
- `pdf_files[]`
- `source_type`
- `visit_date`
- `review_types[]`
- `chief_complaint`
- `known_allergies`
- `comorbidities`
- `manual_notes`
- `strict_mode`
- `evidence_detail_level`
- `allow_insufficient_judgement`

### 请求体（JSON）
> 说明：文件先上传拿 `file_ids`，再创建 review。

```json
{
  "case_name": "张三住院病历",
  "patient_id_masked": "P-2026-001",
  "file_ids": ["file_xxx"],
  "source_type": "inpatient",
  "visit_date": "2026-02-18",
  "review_types": ["ppi_review", "antibiotic_review"],
  "patient_context": {
    "chief_complaint": "...",
    "known_allergies": "...",
    "comorbidities": ["高血压"],
    "manual_notes": "..."
  },
  "runtime_options": {
    "strict_mode": true,
    "evidence_detail_level": "full",
    "allow_insufficient_judgement": true
  }
}
```

### 响应
```json
{
  "success": true,
  "data": {
    "run_id": "run_xxx",
    "status": "queued"
  },
  "error": null
}
```

---

## 2.2 上传病历文件

### Endpoint
`POST /files`

### 请求
`multipart/form-data`
- `files[]`: PDF

### 响应
```json
{
  "success": true,
  "data": {
    "file_ids": ["file_xxx", "file_yyy"]
  },
  "error": null
}
```

---

## 2.3 任务列表

### Endpoint
`GET /reviews`

### Query 参数（页面 C）
- `status`
- `review_type`
- `date_from`
- `date_to`
- `keyword`
- `page`
- `page_size`

### 响应字段
- `run_id`
- `case_name`
- `patient_id_masked`
- `review_types`
- `status`
- `created_at`
- `duration_ms`
- `operator`

---

## 2.4 点评详情

### Endpoint
`GET /reviews/{run_id}`

### 响应映射（页面 D）
- 总览：`overall_risk_level`, `overall_summary`, `model_info`, `skill_versions_used`, `kb_snapshot_id`
- findings：`finding_id`, `finding_type`, `risk_level`, `trigger_conditions`, `reasoning_path`, `recommendation`, `confidence_score`
- evidence：`doc_title`, `doc_version`, `page_no`, `paragraph_id`, `quote_text`, `retrieval_score`

---

## 2.5 导出报告

### Endpoint
`GET /reviews/{run_id}/export?format=pdf|markdown`

### 响应
- 文件流下载

---

## 2.6 重跑任务

### Endpoint
`POST /reviews/{run_id}/retry`

### 请求体
```json
{
  "reason": "manual_retry"
}
```

---

## 3. 管理端 API 映射

## 3.1 Skill 列表

### Endpoint
`GET /skills`

### Query
- `category`
- `status`
- `keyword`

### 响应字段（页面 H）
- `skill_id`
- `skill_name`
- `skill_category`
- `current_version`
- `status`
- `updated_at`
- `updated_by`

---

## 3.2 新建 Skill

### Endpoint
`POST /skills`

### 请求体（页面 I）
```json
{
  "skill_name": "PPI点评",
  "skill_code": "ppi_review",
  "skill_category": "drug",
  "applicable_review_type": "ppi_review"
}
```

---

## 3.3 保存 Skill 草稿版本

### Endpoint
`POST /skills/{skill_id}/versions`

### 请求体
```json
{
  "clinical_intent": "...",
  "logic_notes": "...",
  "contraindication_notes": "...",
  "input_schema": {},
  "output_schema": {},
  "rule_templates": [],
  "risk_mapping_rules": []
}
```

---

## 3.4 自动编译 Skill

### Endpoint
`POST /skills/{skill_id}/compile`

### 请求体
```json
{
  "version_id": "sv_xxx"
}
```

### 响应
```json
{
  "success": true,
  "data": {
    "compiled_dsl": {},
    "validation_result": "warn",
    "validation_messages": ["..."]
  },
  "error": null
}
```

---

## 3.5 校验 Skill DSL

### Endpoint
`POST /skills/{skill_id}/validate`

### 请求体
```json
{
  "version_id": "sv_xxx",
  "compiled_dsl": {}
}
```

---

## 3.6 发布 Skill 版本

### Endpoint
`POST /skills/{skill_id}/publish`

### 请求体
```json
{
  "version_id": "sv_xxx",
  "release_note": "调整PPI风险映射"
}
```

---

## 3.7 回滚 Skill 版本

### Endpoint
`POST /skills/{skill_id}/rollback`

### 请求体
```json
{
  "target_version": "v1.2.0",
  "rollback_reason": "线上误判率升高"
}
```

---

## 3.8 知识库上传

### Endpoint
`POST /kb/documents`

### 请求
`multipart/form-data`
- `files[]`
- `doc_type`（guideline/paper/consensus）
- `version_label`
- `effective_date`

---

## 3.9 知识库列表

### Endpoint
`GET /kb/documents`

### 响应字段（页面 J）
- `doc_id`, `doc_title`, `doc_type`, `version_label`, `effective_date`
- `upload_status`, `parse_status`, `index_status`
- `total_pages`, `ocr_pages`, `parse_failed_pages`, `quality_score`

---

## 3.10 Skill 绑定知识库

### Endpoint
`POST /skills/{skill_id}/kb-bindings`

### 请求体
```json
{
  "document_ids": ["doc_xxx"],
  "binding_scope": "specific_skill"
}
```

---

## 3.11 沙箱试跑

### Endpoint
`POST /sandbox/runs`

### 请求体（页面 K）
```json
{
  "skill_version_id": "sv_xxx",
  "test_file_id": "file_xxx",
  "kb_snapshot_id": "kb_snap_xxx",
  "run_mode": "quick"
}
```

### 响应
- `matched_rules[]`
- `generated_findings[]`
- `evidence_hits[]`
- `warnings[]`
- `hard_blockers[]`

---

## 3.12 审计列表

### Endpoint
`GET /audits`

### Query
- `status`
- `skill_id`
- `date_from`
- `date_to`

### 响应字段（页面 M）
- `run_id`, `case_id`, `skill_version`, `kb_snapshot_id`
- `model_name`, `prompt_hash`, `retrieval_trace_id`
- `started_at`, `ended_at`, `status`
- `finding_count`, `evidence_link_rate`, `insufficient_judgement_count`, `error_type`

---

## 4. 后端内部工具接口与 API 对应

- `search_chunks(query, filters)` -> 内部由 `/reviews/*`、`/sandbox/*` 流程调用
- `get_chunk(chunk_id)` -> `/reviews/{run_id}` 组装 evidence 时调用
- `validate_skill_dsl(dsl)` -> `/skills/{id}/validate`
- `run_rule(rule, patient_facts)` -> `/reviews/*` 与 `/sandbox/runs`
- `bind_evidence(finding_id, chunk_ids)` -> `/reviews/*`
- `write_audit(run_payload)` -> 所有执行流程结束时自动调用

---

## 5. MVP 最小接口集合（先实现）

优先级 P0：
1. `POST /files`
2. `POST /reviews`
3. `GET /reviews`
4. `GET /reviews/{run_id}`
5. `GET /reviews/{run_id}/export`
6. `GET /skills`
7. `POST /skills`
8. `POST /skills/{id}/versions`
9. `POST /skills/{id}/compile`
10. `POST /skills/{id}/validate`
11. `POST /skills/{id}/publish`
12. `POST /kb/documents`
13. `GET /kb/documents`
14. `POST /skills/{id}/kb-bindings`
15. `POST /sandbox/runs`
16. `GET /audits`

---

## 6. 质量门禁（接口级）

- 若 finding 无 evidence，`/reviews/{run_id}` 返回时必须标记 `blocked=true`
- `/skills/{id}/publish` 必须要求最近一次 sandbox 通过
- `/reviews` 创建时若 `review_types` 为空，直接 400
- `/kb/documents` 入库后必须有 parse/index 状态追踪


## 口径锁定补充（2026-02-19）
- `review_types` 请求枚举统一为：
  - `stroke_medication_review`
  - `pneumonia_medication_review`
  - `ppi_medication_review`
  - `antibiotic_medication_review`
- `review_runs.status` 返回值统一：`queued|running|success|failed|blocked`。
- 业务结果另设字段：`final_outcome`（`normal|insufficient_info`）。
- 质量门禁：非 `insufficient_info` finding 无 evidence 时，返回 `status=blocked`。


## 4. 管理端 API（Document-first 新增）

### 4.1 上传规则文档
- `POST /rule-docs/upload`
- 入参：`rule_doc_file`, `rule_doc_type`, `target_review_types[]`, `source_guideline_version`
- 出参：`doc_id`, `parse_job_id`

### 4.2 查询解析任务状态
- `GET /rule-docs/parse-jobs/{parse_job_id}`
- 出参：`status`（queued/running/success/failed）, `progress`, `error`

### 4.3 解析结果预览
- `GET /rule-docs/{doc_id}/preview`
- 出参：`policy_facts[]`, `dsl_draft`, `conflict_items[]`, `missing_items[]`

### 4.4 编译校验与沙箱试跑
- `POST /skills/compile-validate`
- 入参：`doc_id`, `dsl_patch?`, `test_cases?`
- 出参：`validated_dsl`, `validation_report`, `sandbox_result`

### 4.5 发布规则版本
- `POST /skills/publish`
- 入参：`validated_dsl`, `target_review_types[]`, `approval_comment`
- 出参：`skill_version`, `published_at`

> 说明：网页“逐条手工编辑规则”不再是默认主路径，仅保留 `/skills/manual-edit` 作为高级修订接口。

## 7. Method Distillation API (2026-02-20)

### 7.1 Method Management
- `POST /methods/upload_source`
    - Input: `file` (PDF), `review_type`
    - Output: `source_id`, `job_id`
- `GET /methods/{source_id}/distill_status`
- `GET /methods/{source_id}/distilled_logic`
    - Output: `thinking_logic_tree`, `evidence_requirements`
- `POST /methods/{source_id}/compile`
    - Input: `approved_logic_json`
    - Output: `method_bundle_id`, `compile_hash`
- `POST /methods/{method_bundle_id}/publish`
    - Input: `version_label` (e.g., "v1.2")

### 7.2 Execution & Audit (New Fields)
- `POST /reviews` (Enhanced)
    - Input: `method_version` (optional, defaults to latest)
- `GET /reviews/{run_id}` (Enhanced Response)
    - `audit`: {
        `method_version`: "v1.2",
        `method_source_doc_id`: "uuid...",
        `method_compile_hash`: "sha256...",
        `thinking_trace`: [...],
        `evidence_check_results`: [...]
    }

---
**版本声明：** 本文件已与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 对齐；如冲突以新文档为准（截至2026-02-20）。

