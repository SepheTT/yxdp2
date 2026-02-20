# 药学点评 MVP：LangGraph 节点规范（v0.1 草案）

> 目标：定义可落地的 LangGraph 工作流节点、状态对象、路由规则和默认运行参数，用于“病例/PDF输入 → 结构化患者事实 → 规则判定 + 证据检索 → 生成药学点评报告 → 审计落库”的 MVP 闭环。

---

## 1) 总体图（文本形式）

```text
START
  ↓
ingest_case
  ├─(input_type=pdf)────────────→ parse_pdf ─→ chunk_and_index ─┐
  └─(input_type=text/json)──────────────────────────────────────┤
                                                                 ↓
                                                      extract_patient_facts
                                                                 ↓
                                                        load_skill_version
                                                                 ↓
                                                          run_rule_engine
                                                                 ↓
                                                         retrieve_evidence
                                                                 ↓
                                                            bind_evidence
                                                                 ↓
                                                          generate_report
                                                                 ↓
                                                            audit_persist
                                                                 ↓
                                                            finalize_run
                                                                 ↓
                                                                END

全局分支（任意节点可触发）：
- failure            → retry(同节点) / fallback / finalize_run(status=failed)
- insufficient_info  → generate_report(mode=need_more_info) → audit_persist → finalize_run(status=needs_input)
- blocked            → finalize_run(status=blocked)
```

---

## 2) 全局状态对象 State schema（草案）

> 说明：LangGraph 中推荐使用单一 State 在节点间流转；下述字段为 MVP 最小集，可按实现语言映射到 `TypedDict`/`Pydantic`/`zod`。

```json
{
  "run_id": "run_20260219_001",
  "tenant_id": "hospital_a",
  "trace_id": "trace_xxx",
  "status": "running",
  "input": {
    "input_type": "pdf",
    "case_id": "case_123",
    "source_uri": "s3://bucket/case123.pdf",
    "raw_text": null,
    "meta": {
      "uploader": "pharmacist_01",
      "uploaded_at": "2026-02-19T12:00:00+08:00"
    }
  },
  "artifacts": {
    "pdf_text": "...",
    "chunks": [
      {"chunk_id": "c1", "text": "...", "page": 1}
    ],
    "index_ref": "vs://case_123",
    "rule_hits": [
      {"rule_id": "R-DOSE-RENAL-001", "severity": "high", "message": "..."}
    ],
    "evidence": [
      {"evidence_id": "e1", "title": "KDIGO ...", "url": "https://...", "score": 0.82}
    ],
    "bound_findings": [
      {
        "finding_id": "f1",
        "claim": "肾功能不全患者剂量偏高",
        "rule_id": "R-DOSE-RENAL-001",
        "evidence_ids": ["e1"],
        "confidence": 0.84
      }
    ],
    "report": {
      "summary": "...",
      "issues": [],
      "recommendations": [],
      "citations": []
    }
  },
  "patient_facts": {
    "demographics": {"age": 68, "sex": "M", "weight_kg": 62},
    "diagnoses": ["慢性肾病"],
    "labs": [{"name": "Scr", "value": 2.1, "unit": "mg/dL", "time": "2026-02-18"}],
    "medications": [{"name": "左氧氟沙星", "dose": "500mg qd", "route": "PO"}],
    "allergies": [],
    "renal": {"egfr": 32, "crcl": 28}
  },
  "skill": {
    "skill_pack": "pharmacy_review",
    "version": "2026.02.1",
    "ruleset_hash": "sha256:..."
  },
  "control": {
    "current_node": "run_rule_engine",
    "retry_count": {
      "parse_pdf": 1,
      "retrieve_evidence": 0
    },
    "max_retry": 2,
    "timeouts_sec": {
      "parse_pdf": 45,
      "retrieve_evidence": 20,
      "generate_report": 30
    }
  },
  "flags": {
    "insufficient_info": false,
    "blocked": false
  },
  "errors": [
    {
      "node": "parse_pdf",
      "code": "OCR_TIMEOUT",
      "message": "...",
      "at": "2026-02-19T12:02:03+08:00",
      "retryable": true
    }
  ],
  "audit": {
    "events": [],
    "cost": {"prompt_tokens": 0, "completion_tokens": 0},
    "latency_ms": {}
  }
}
```

---

## 3) 节点定义（MVP 必选节点）

> 统一约定：
> - `tool-calling` = 是否必须借助外部工具/函数调用（如 OCR、向量库、规则引擎、DB）。
> - 重试策略建议使用“指数退避 + 抖动（jitter）”，并记录 `errors[]`。
> - 输入/输出示例只展示关键字段，实际实现可扩展。

### 3.1 ingest_case
- **节点名**：`ingest_case`
- **目标**：接收病例输入，规范化为统一输入对象，完成基础校验（case_id、来源、格式）。
- **输入 schema 示例**：
```json
{
  "run_id": "run_001",
  "input": {
    "input_type": "pdf",
    "case_id": "case_123",
    "source_uri": "s3://bucket/case123.pdf",
    "raw_text": null
  }
}
```
- **输出 schema 示例**：
```json
{
  "input": {
    "input_type": "pdf",
    "case_id": "case_123",
    "source_uri": "s3://bucket/case123.pdf"
  },
  "flags": {"blocked": false}
}
```
- **是否必须 tool-calling**：否（本地校验即可；如需对象存储探测可选 tool）
- **失败重试策略**：
  - 参数缺失/格式错误：不重试，直接 `blocked=true`
  - 短暂 I/O 错误：最多重试 1 次
- **超时建议**：5s

### 3.2 parse_pdf
- **节点名**：`parse_pdf`
- **目标**：解析 PDF（文本层 + OCR 兜底），产出可用文本与页码映射。
- **输入 schema 示例**：
```json
{
  "input": {"input_type": "pdf", "source_uri": "s3://bucket/case123.pdf"}
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "pdf_text": "主诉...",
    "pages": [{"page": 1, "text": "..."}]
  }
}
```
- **是否必须 tool-calling**：是（PDF parser/OCR）
- **失败重试策略**：
  - OCR/下载超时：重试 2 次（1s, 3s backoff）
  - 文件损坏/密码保护：不重试，`blocked=true`
- **超时建议**：45s（大文件可 60s）

### 3.3 chunk_and_index
- **节点名**：`chunk_and_index`
- **目标**：文本切块并写入向量索引，为证据检索准备上下文。
- **输入 schema 示例**：
```json
{
  "artifacts": {"pdf_text": "..."},
  "input": {"case_id": "case_123"}
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "chunks": [{"chunk_id": "c1", "text": "...", "page": 1}],
    "index_ref": "vs://case_123"
  }
}
```
- **是否必须 tool-calling**：是（embedding + vector store）
- **失败重试策略**：
  - 向量库连接失败：重试 2 次
  - 文本为空：不重试，置 `insufficient_info=true`
- **超时建议**：20s

### 3.4 extract_patient_facts
- **节点名**：`extract_patient_facts`
- **目标**：从病例文本抽取结构化患者事实（人口学、诊断、检验、用药、过敏、肾功能等）。
- **输入 schema 示例**：
```json
{
  "artifacts": {"pdf_text": "...", "chunks": [{"chunk_id": "c1", "text": "..."}]}
}
```
- **输出 schema 示例**：
```json
{
  "patient_facts": {
    "demographics": {"age": 68, "sex": "M"},
    "labs": [{"name": "Scr", "value": 2.1, "unit": "mg/dL"}],
    "medications": [{"name": "左氧氟沙星", "dose": "500mg qd"}]
  }
}
```
- **是否必须 tool-calling**：否（LLM 结构化输出即可；可选术语标准化工具）
- **失败重试策略**：
  - JSON 结构不合法：重试 1~2 次（强约束 schema）
  - 关键字段缺失（如用药/labs 全空）：置 `insufficient_info=true`
- **超时建议**：25s

### 3.5 load_skill_version
- **节点名**：`load_skill_version`
- **目标**：加载规则包/知识包版本，确保本次审方可追溯。
- **输入 schema 示例**：
```json
{
  "tenant_id": "hospital_a",
  "skill": {"skill_pack": "pharmacy_review"}
}
```
- **输出 schema 示例**：
```json
{
  "skill": {
    "skill_pack": "pharmacy_review",
    "version": "2026.02.1",
    "ruleset_hash": "sha256:abc"
  }
}
```
- **是否必须 tool-calling**：是（配置中心/规则仓库）
- **失败重试策略**：
  - 临时网络错误：重试 2 次
  - 版本不存在：不重试，`blocked=true`
- **超时建议**：10s

### 3.6 run_rule_engine
- **节点名**：`run_rule_engine`
- **目标**：基于患者事实 + 规则版本运行药学规则，输出命中问题与严重级别。
- **输入 schema 示例**：
```json
{
  "patient_facts": {"renal": {"crcl": 28}, "medications": [{"name": "左氧氟沙星", "dose": "500mg qd"}]},
  "skill": {"version": "2026.02.1"}
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "rule_hits": [
      {
        "rule_id": "R-DOSE-RENAL-001",
        "severity": "high",
        "message": "CrCl<30 时建议减量"
      }
    ]
  }
}
```
- **是否必须 tool-calling**：是（规则引擎服务）
- **失败重试策略**：
  - 引擎超时：重试 2 次
  - 输入不满足最小条件：`insufficient_info=true`
- **超时建议**：15s

### 3.7 retrieve_evidence
- **节点名**：`retrieve_evidence`
- **目标**：针对规则命中点检索指南/文献/院内规范证据。
- **输入 schema 示例**：
```json
{
  "artifacts": {"rule_hits": [{"rule_id": "R-DOSE-RENAL-001", "message": "..."}], "index_ref": "vs://case_123"},
  "patient_facts": {"renal": {"crcl": 28}}
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "evidence": [
      {"evidence_id": "e1", "title": "药品说明书", "url": "https://...", "score": 0.88},
      {"evidence_id": "e2", "title": "KDIGO 指南", "url": "https://...", "score": 0.81}
    ]
  }
}
```
- **是否必须 tool-calling**：是（检索服务/向量库/搜索 API）
- **失败重试策略**：
  - 检索失败：重试 2 次
  - 低质量结果（score 全低于阈值）：置 `insufficient_info=true`（可继续出“待补充”报告）
- **超时建议**：20s

### 3.8 bind_evidence
- **节点名**：`bind_evidence`
- **目标**：将规则命中与证据进行绑定，形成“结论-依据”对齐对象（可解释性核心）。
- **输入 schema 示例**：
```json
{
  "artifacts": {
    "rule_hits": [{"rule_id": "R-DOSE-RENAL-001", "message": "..."}],
    "evidence": [{"evidence_id": "e1", "score": 0.88}]
  }
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "bound_findings": [
      {
        "finding_id": "f1",
        "rule_id": "R-DOSE-RENAL-001",
        "claim": "肾功能不全患者剂量可能偏高",
        "evidence_ids": ["e1"],
        "confidence": 0.84
      }
    ]
  }
}
```
- **是否必须 tool-calling**：否（LLM + 规则模板可完成）
- **失败重试策略**：
  - 绑定为空：重试 1 次并放宽阈值
  - 仍为空：`insufficient_info=true`
- **超时建议**：15s

### 3.9 generate_report
- **节点名**：`generate_report`
- **目标**：生成药学点评报告（摘要、问题列表、分级、建议、引用）。支持 normal / need_more_info 两种模式。
- **输入 schema 示例**：
```json
{
  "patient_facts": {"demographics": {"age": 68}},
  "artifacts": {"bound_findings": [{"finding_id": "f1", "claim": "..."}]},
  "flags": {"insufficient_info": false}
}
```
- **输出 schema 示例**：
```json
{
  "artifacts": {
    "report": {
      "mode": "normal",
      "summary": "发现 1 条高风险用药问题",
      "issues": [{"severity": "high", "description": "..."}],
      "recommendations": ["建议调整为 ..."],
      "citations": [{"evidence_id": "e1", "title": "..."}]
    }
  }
}
```
- **是否必须 tool-calling**：否（LLM 生成）
- **失败重试策略**：
  - 输出不符合模板：重试 1~2 次
  - LLM 不可用：降级为模板化简报
- **超时建议**：30s

### 3.10 audit_persist
- **节点名**：`audit_persist`
- **目标**：落库审计信息（输入摘要、规则版本、证据链、报告、耗时、token 成本）。
- **输入 schema 示例**：
```json
{
  "run_id": "run_001",
  "skill": {"version": "2026.02.1"},
  "artifacts": {"report": {"summary": "..."}},
  "audit": {"cost": {"prompt_tokens": 3210, "completion_tokens": 820}}
}
```
- **输出 schema 示例**：
```json
{
  "audit": {
    "persisted": true,
    "record_id": "audit_789"
  }
}
```
- **是否必须 tool-calling**：是（数据库/对象存储）
- **失败重试策略**：
  - DB 暂时不可用：重试 2 次
  - 持久化最终失败：不阻断主流程，标记 `errors[]`，`finalize_run` 时带告警
- **超时建议**：10s

### 3.11 finalize_run
- **节点名**：`finalize_run`
- **目标**：统一收敛流程状态，产出对上游调用方稳定响应。
- **输入 schema 示例**：
```json
{
  "status": "running",
  "flags": {"insufficient_info": false, "blocked": false},
  "errors": []
}
```
- **输出 schema 示例**：
```json
{
  "status": "succeeded",
  "output": {
    "run_id": "run_001",
    "report": {"summary": "..."},
    "error_count": 0
  }
}
```
- **是否必须 tool-calling**：否
- **失败重试策略**：通常不重试（应为纯状态归并）
- **超时建议**：3s

---

## 4) 路由与分支规则（failure / insufficient_info / blocked）

## 4.1 标准主路径
- `ingest_case` 后：
  - `input_type=pdf` → `parse_pdf`
  - `input_type in [text,json]` → 跳过 `parse_pdf/chunk_and_index`，直接 `extract_patient_facts`
- `parse_pdf` 成功 → `chunk_and_index`
- `chunk_and_index` 成功 → `extract_patient_facts`
- 之后按主链路依次执行至 `finalize_run`

## 4.2 failure（失败）
- 触发条件：节点抛异常、超时、外部服务不可用、输出 schema 校验失败。
- 处理规则：
  1. 若 `retryable=true` 且 `retry_count[node] < max_retry` → 同节点重试
  2. 超过重试上限 →
     - 若可降级（如 `generate_report`）则走降级路径
     - 否则进入 `finalize_run(status=failed)`
- 审计要求：每次失败写入 `errors[]`（含 code、message、retryable、timestamp）

## 4.3 insufficient_info（信息不足）
- 触发条件（任一满足）：
  - 抽取后关键事实缺失（如用药、肾功能、核心检验）
  - 检索证据低置信/无可用证据
  - 规则引擎判定前置条件不满足
- 处理规则：
  - 置 `flags.insufficient_info=true`
  - 允许继续至 `generate_report(mode=need_more_info)`，输出“已发现问题 + 缺失信息清单 + 建议补充项”
  - `finalize_run(status=needs_input)`

## 4.4 blocked（阻断）
- 触发条件：
  - 输入非法（缺 case_id、文件不可读、权限不足）
  - 关键依赖不可恢复（规则版本不存在、受控资源无权限）
- 处理规则：
  - 置 `flags.blocked=true`
  - 立即跳转 `finalize_run(status=blocked)`（可选先 `audit_persist` 记录）

---

## 5) MVP 默认参数建议

> 以下为首版推荐，可在 A/B 与线上监控后微调。

### 5.1 LLM 生成/抽取参数
- `extract_patient_facts`：
  - `temperature = 0.1`（降低幻觉，强调结构化稳定性）
  - `top_p = 0.9`
  - `max_output_tokens = 1200`
  - `json_schema_strict = true`
  - `retry_on_schema_error = 2`
- `bind_evidence`：
  - `temperature = 0.2`
  - `top_p = 0.9`
  - `max_output_tokens = 1000`
- `generate_report`：
  - `temperature = 0.3`（兼顾可读性与稳定性）
  - `top_p = 0.9`
  - `max_output_tokens = 1800`
  - `citation_required = true`

### 5.2 检索与索引参数
- `chunk_size = 500`（中文字符，或约 350~450 tokens）
- `chunk_overlap = 80`
- `retrieval_top_k = 5`（MVP）
- `rerank_top_n = 3`
- `min_evidence_score = 0.72`

### 5.3 重试与超时
- 全局 `max_retry = 2`
- 退避策略：`base_delay=1s, factor=2, jitter=0~300ms`
- 节点超时（建议）：
  - parse_pdf: 45s
  - chunk_and_index: 20s
  - extract_patient_facts: 25s
  - load_skill_version: 10s
  - run_rule_engine: 15s
  - retrieve_evidence: 20s
  - bind_evidence: 15s
  - generate_report: 30s
  - audit_persist: 10s
  - finalize_run: 3s

### 5.4 质量与安全阈值
- `hallucination_guard = on`（报告必须引用 evidence_id）
- `high_severity_requires_evidence = true`
- `no_evidence_policy = downgrade_to_need_more_info`
- `pii_masking = true`（审计持久化前脱敏）

---

## 6) 实施备注（MVP）

1. **先保证可追溯，再优化效果**：`run_id + skill.version + ruleset_hash + evidence_id` 必须可回放。  
2. **先规则后生成**：报告内容应由 `rule_hits + bound_findings` 驱动，LLM 仅负责组织表达。  
3. **失败可见**：所有失败都进入 `errors[]`，且在最终响应中暴露 `status/error_count`。  
4. **允许“有保留结论”**：信息不足时输出 need_more_info 报告优于静默失败。  

---

## 7) 最小响应契约（对上游 API）

```json
{
  "run_id": "run_001",
  "status": "succeeded | failed | needs_input | blocked",
  "report": {},
  "missing_fields": [],
  "errors": [],
  "meta": {
    "skill_version": "2026.02.1",
    "latency_ms": 12345
  }
}
```

> 以上规范用于 MVP；后续可扩展多病例批处理、人工复核节点（human-in-the-loop）、以及多策略融合（规则+统计+LLM ensemble）。


## 口径锁定补充（2026-02-19）
- 终态仅允许：`success | failed | blocked`（运行中含 `queued/running`）。
- `insufficient_info` 作为业务 outcome，不作为 run.status。
- `review_types` 统一：`stroke_medication_review`、`pneumonia_medication_review`、`ppi_medication_review`、`antibiotic_medication_review`。
- Router 规则：
  - 若存在非 `insufficient_info` finding 且无 evidence -> `blocked` 分支。
  - 若仅信息不足 -> 可 `success`，并设置 `final_outcome=insufficient_info`。


## 12) Document-first 规则摄取子图（新增）

```text
START
  ↓
ingest_rule_doc
  ↓
extract_policy_facts
  ↓
compile_rule_dsl
  ↓
policy_review_gate
  ├─(approved)→ publish_skill_version → END
  └─(needs_fix)→ manual_patch_or_reparse → compile_rule_dsl
```

### 12.1 ingest_rule_doc
- 输入：`rule_doc_file`（pdf/docx/md）, `rule_doc_type`, `target_review_types[]`
- 输出：`doc_id`, `parse_job_id`, `normalized_text`

### 12.2 extract_policy_facts
- 目标：从规则文档抽取可执行要素（适应证、禁忌、剂量、疗程、监测、例外）
- 输出：`policy_facts[]`（带来源段落坐标）

### 12.3 compile_rule_dsl
- 目标：将 `policy_facts` 编译为 `dsl_draft`
- 同步产出：`conflict_items[]`, `missing_items[]`, `validation_report`

### 12.4 policy_review_gate
- 规则：
  - `validation_report.pass=true` 且人工校核通过 -> `approved`
  - 否则 -> `needs_fix`
- 发布前置：必须有可追溯文档来源与版本信息。

## 13. Method Distillation 节点补充 (2026-02-20)

为支持 "Three-Layer Cognitive Model" 和 "Method Distillation"，新增以下节点与逻辑：

### 13.1 `load_method_bundle` (替换 `load_skill_version`)
- **功能:** 根据 `method_version` 加载编译好的 Method Bundle (Flowchart + Prompts + Config)。
- **Output:** `method_bundle` 对象，包含 `thinking_prompt`, `evidence_constraints` 等。

### 13.2 `thinking_engine` (Thinking Layer)
- **输入:** Patient Facts + Method Bundle
- **功能:** 按照 Method 定义的逻辑树进行推理。
- **输出:** `proposed_plan` (e.g., "Need to check Contraindication X", "Need to verify Dosage Y").
- **注意:** 此步骤不查库，只做逻辑推演。

### 13.3 `evidence_validator` (Evidence Layer)
- **输入:** `proposed_plan`
- **功能:** 针对 Plan 中的每个断言/检查点，调用检索工具寻找证据。
- **输出:** `validated_findings` (附带 `citation` 或 `missing_evidence` 标记)。

### 13.4 Subgraph: Method Distillation (Build Time)
- `upload_doc` -> `parse_doc` -> `distill_method` -> `human_review` -> `compile_bundle` -> `publish_method`
- **Audit Fields:** 产生 `method_compile_hash` 和 `method_source_doc_id`。

---
**版本声明：** 本文件已与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 对齐；如冲突以新文档为准（截至2026-02-20）。

