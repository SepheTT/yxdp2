# TableBatchReportSchema Contract — 批量结果模型

> 状态：**aligned-with-TermsLock-v1（第 18 轮 lint pass，2026-05-09）**
> 日期：2026-05-09
> 来源：第 15 轮 codex review P0-2 — "批量点评结果模型未定义"
> 依赖：ClinicalTableBatchWorkflow（generate_table_batch_report 节点）+ EvidenceItem v2（cell evidence）+ SelectedSkillSnapshot v1（product_id）
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **持久化策略**（TermsLock §6）：写入超 5 MB → blocked；读取走 API 层分页（GET /reviews/{run_id}/report?patients_offset=&patients_limit=）；正文 §5.1-§5.3 已按 TermsLock §6 收口为 fail-closed
> - **PPI 标题硬编码**：正文 §3.1 `report_title: "PPI 表格规则筛查 Pilot 报告"` 应作为 PPI product 的具体取值，**不是** schema 强制；其他 product（如抗凝表格批量）必须有自己的 title preset。schema 字段 `report_title` 来自 SelectedSkillSnapshot v1 的 authoring_bundle_snapshot.report_title（产品配置），不在 schema 写死

---

## §1 目的

**实测事实**：
- `findings` 表（database_pg.py:925-952）是 **run 级扁平** schema：finding_id / run_id / finding_type / risk_level / trigger_conditions / recommendation / capability_type / evidence_status / ...
- **没有** patient_id / prescription_id / row_idx 一级字段
- `generate_report.py:75+` 输出语义是"合理 X 条 / 问题 Y 条 / 待完善 Z 条" + "重点复核用药" — **含临床判断**
- 与 V0 决策"不输出临床判断"（v3 plan §5.12 / 第 11 轮 P1-vii）冲突

如果不先定义 table_batch_report schema：
- UI 不知道按 patient 还是 prescription 渲染
- PDF 不知道分组方式
- audit 不知道按 patient 记还是按 finding 记
- 临床方加入后金标集对照不到位
- Pilot 上线后 UI/PDF/审计返工

本契约钉死：
- table_batch_report 顶层 schema
- per-patient 子结构
- per-prescription 子结构
- finding 在 patient 内的嵌套关系
- evidence 汇总策略
- 文案规范（沿用第 11 轮 P1-vii / 第 12 轮 P0-β）
- 持久化策略：写 review_runs 还是新增表

---

## §2 v1 现状（实测）

### 2.1 findings 表 schema（database_pg.py:925-952）

```sql
findings (
  finding_id PK,
  run_id FK,
  finding_type,           -- "issue" / "needs_plan" / "ok" / "insufficient_info" 等
  risk_level,             -- "high" / "medium" / "low"
  trigger_conditions_json,
  reasoning_path,
  recommendation,         -- 含临床建议（V0 不输出）
  confidence_score,
  blocked,
  case_skill_run_id,
  capability_type,
  source,
  evidence_status,        -- "anchored" / "blocked" / "needs_evidence"
  parent_finding_id,
  severity,
  title,
  payload_json,
  created_at
)
```

无 patient_id / prescription_id / row_idx 一级字段；patient 维度只能塞 payload_json。

### 2.2 generate_report.py 输出语义（line 75+）

```python
return f"已生成 {len(findings)} 条结构化结论：合理 {counts['ok']} 条，问题 {counts['issue']} 条，待完善 {counts['needs_plan']} 条。{med_text}"
```

含"问题 / 合理 / 待完善 / 重点复核用药"——**临床判断字眼**。

### 2.3 与 V0 决策冲突点

| V0 决策 | v1 实测冲突 |
|---|---|
| 不输出"问题/不合理/建议改用" | generate_report 输出含"问题 X 条" |
| 不输出 LLM 临床判断 | findings.recommendation 含 LLM 推荐 |
| 五维事实展示（不是五维点评）| finding_type=issue 暗示"不合理" |
| 报告标题"PPI 表格规则筛查 Pilot"| generate_report 写"已生成 X 条结构化结论" |

---

## §3 v2 schema（本契约定义）

### 3.1 顶层 table_batch_report schema

```typescript
type TableBatchReport = {
  // === metadata ===
  schema_version: "v2";
  product_id: "clinical_table_batch_review";
  runtime_adapter: "clinical_table_batch";
  pilot_status: "pilot_unsigned_by_clinician";   // 显式标 Pilot 状态
  report_title: "PPI 表格规则筛查 Pilot 报告";    // 强制不含"点评"
  generated_at: string;                          // ISO 8601
  run_id: string;
  source_file_id: string;                        // run-scoped xlsx file_id

  // === 总览（事实层面，不出临床判断）===
  summary: {
    total_patients: number;
    total_prescriptions: number;
    rules_triggered: {                           // 各规则命中条目数（事实，不评判）
      duplicate_medication: number;
      dose_out_of_range: number;
      ddi_pair_hit: number;
      indication_extracted: number;              // indication_tags 抽取数
      drug_class_categorized: number;            // drug_class_normalized 数
    };
    insufficient_info_count: number;             // 信息不足处方数
    parse_layer_pass_rate: {                     // 解析层 11 项金标
      merged_cell_restoration: number;           // 0-100
      column_mapping_hit: number;
      patient_grouping_consistency: number;
      drug_class_normalization: number;
      dose_split_accuracy: number;
      frequency_normalization: number;
      route_normalization: number;
      duration_extraction: number;
      indication_tags_accuracy: number;
      cell_provenance_completeness: number;
      insufficient_abuse_rate: number;
    };
  };

  // === 每患者维度 ===
  patients: PatientReport[];
};
```

### 3.2 PatientReport 子结构

```typescript
type PatientReport = {
  patient_id: string;            // 来自 parser_preset.patient_id 列
  patient_meta: {
    name_masked?: string;        // PHI 脱敏（mask_patient_name）
    age?: number;
    sex?: string;
    department?: string;
    visit_date?: string;
  };
  source_rows: number[];         // 该 patient 对应的 Excel 行号集合（1-based）

  prescriptions: PrescriptionFact[];

  // 该 patient 的所有 finding（按规则命中类型分组）
  rule_hits: {
    duplicate_medication: RuleHit[];
    dose_out_of_range: RuleHit[];
    ddi_pair_hit: RuleHit[];
  };

  // 五维事实展示（不出 LLM 临床判断；§4 文案规范）
  facts_display: {
    indication_dim: {              // 适应证
      indication_tags: string[];   // ["GERD", "消化性溃疡"] - 仅 fact，不出 LLM 判断
      llm_disabled: true;          // 强制 disabled，待临床方 onboard
    };
    drug_choice_dim: {             // 药物选择
      drug_classes: {drug_class: string; count: number}[];
      llm_disabled: true;
    };
    duplicate_dim: {               // 重复用药（deterministic 输出）
      hits: RuleHit[];             // 引用 rule_hits.duplicate_medication
    };
    dose_dim: {                    // 用法用量（deterministic 输出）
      hits: RuleHit[];             // 引用 rule_hits.dose_out_of_range
    };
    ddi_dim: {                     // DDI（药物对命中，不出 LLM 解释）
      hits: RuleHit[];             // 引用 rule_hits.ddi_pair_hit
      clinical_action_hidden: true; // §4.3 / 第 11 轮 P1-vii：DDI yaml clinical_action 不渲染
    };
  };

  // 信息不足项（按字段缺失）
  insufficient_facts: string[];    // ["medications.dose", "medications.frequency", ...]
};
```

### 3.3 PrescriptionFact 子结构

```typescript
type PrescriptionFact = {
  prescription_id: string;
  prescription_serial_no?: string;
  prescription_date: string;
  source_row_idx: number;          // Excel 行号（1-based）

  // A 组：表格原列字段（沿用 raw value）
  raw_columns: {
    raw_name: string;              // medication 原始名
    medication_grade?: string;
    medication_specification?: string;
    medication_quantity?: string;
    medication_package_unit?: string;
    medication_cost?: string;
    diagnoses?: string;
    doctor_id?: string;
  };

  // B 组：6 类归一字段
  normalized: {
    drug_class_normalized: string;       // PPI / P-CAB / H2RA / antiplatelet / ...
    dose_value: number | null;
    dose_unit: string | null;
    frequency_normalized: string | null; // qd / bid / tid / qn / prn
    route_normalized: string | null;     // oral / iv / im / ...
    duration_days: number | null;
    indication_tags: string[];
  };

  // 该处方触发的规则命中（finding_id 列表）
  triggered_rule_finding_ids: string[];
};
```

### 3.4 RuleHit 子结构

```typescript
type RuleHit = {
  finding_id: string;
  rule_id: string;                // KB rule_id（必带）
  rule_kind: "deterministic";     // V0 仅 deterministic；LLM 维度 disabled
  trigger_description: string;    // 事实描述："7 天内同一通用名 ≥2 条"（不出"不合理"）
  involved_prescription_ids: string[];  // 涉及的处方
  involved_source_rows: number[];       // 涉及 Excel 行号

  // evidence（双源：cell + KB）
  evidence: {
    table_cell_evidences: TableCellRef[];   // 至少 1 条，引用 EvidenceItem v2 §3.1 schema
    kb_chunk_evidences: KbChunkRef[];       // 至少 1 条，KB rule reference
  };

  // V0 文案规范（强制）
  display_text: string;           // "命中规则 X：rule_id=ddi_omeprazole_clopidogrel"（§4.1 规范）

  // V0 不输出
  llm_explanation: null;          // 强制 null
  clinical_action: null;          // 强制 null（DDI yaml clinical_action 不渲染）
  recommendation: null;           // 强制 null

  // 评估状态
  evidence_status: "anchored" | "blocked" | "needs_evidence";
  needs_pharmacist_review: boolean;  // V0 默认 true（药师复核）
};

type TableCellRef = {
  evidence_id: string;
  source_id: string;              // {file_id}:{sheet_b64u}:{cell_coord}
  provenance: {                   // EvidenceItem v2 §3.2 完整 schema
    row_idx: number;
    sheet_name: string;
    col_letter: string;
    col_name: string;
    raw_value: string;
    merged_from_coord?: string;
    unmerged_from?: string;
    evidence_subtype: "primary" | "fallback" | "cross_row";
  };
};

type KbChunkRef = {
  evidence_id: string;
  doc_title: string;
  doc_version?: string;
  page_no?: number;
  paragraph_id?: string;
  source_chunk_id: string;
  rule_ref?: string;              // KB 文档中的 rule_id
};
```

---

## §4 V0 文案规范（强制）

### 4.1 允许字眼

- ✅ "命中规则 X" / "rule_id=X 触发"
- ✅ "需药师复核" / "已标记为待人工审核"
- ✅ "证据：KB 文档 Y, §3.2.1 + 表格 Cell J5"
- ✅ "规则来源：[KB rule_id, version, source_doc]"
- ✅ "信息不足：缺少 medications.dose 字段"
- ✅ "适应证标签：GERD, 消化性溃疡"（仅展示 indication_tags 抽取结果）

### 4.2 禁止字眼

- ❌ "不合理" / "违例" / "违反" / "不符合"
- ❌ "建议改用 X" / "应该 Y" / "推荐 Z"
- ❌ "临床推荐" / "临床判断"
- ❌ "问题 X 条" / "合理 Y 条" / "待完善 Z 条"（generate_report.py:75 v1 字眼）
- ❌ DDI clinical_action 文本（V0 不渲染）

### 4.3 LLM 维度 disabled 渲染策略

当 `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS=False`（V0 默认）：
- `indication_dim.indication_tags`：只展示抽取列表，不出"是否符合适应证"判断
- `drug_choice_dim.drug_classes`：只展示分类计数，不出"是否合理"判断
- `ddi_dim.hits[].clinical_action_hidden=true`：DDI 渲染时隐藏 mechanism / clinical_action 字段，仅显示 rule_id / source_doc / version
- 报告标题：`"PPI 表格规则筛查 Pilot 报告（待药师复核）"`，**不**含"点评"二字

### 4.4 CI 文案审查

land 前必须有自动化 grep CI：
```bash
# CI 命令（land 前必跑）
grep -rn "不合理\|违例\|违反\|建议改用\|应该\|推荐\|临床推荐\|临床判断\|问题.*条\|合理.*条\|待完善.*条" \
  backend/app/graph/nodes/generate_table_batch_report.py \
  frontend/src/components/RunReport*.tsx \
  backend/app/services/report_export_service.py 2>/dev/null
# 预期：0 命中
```

---

## §5 持久化策略

### 5.1 决策：不新增表，写 review_runs.analysis_result

**事实约束**：
- review_runs 已有 analysis_result_json 字段（沿用现有）
- findings 表沿用（**不**改 schema 加 patient_id 一级字段——破坏现有 chart_qc / NL）
- evidence_links 表沿用（已加 provenance_json，EvidenceItem v2 §4.5）

**v2 决策**：
- table_batch_report 整体作为 dict 写入 `review_runs.analysis_result_json`
- findings 表仍按 finding 维度持久化（patient_id 通过 trigger_conditions / payload_json 字段冗余存）
- 查询路径：UI / 报告渲染时读 review_runs.analysis_result_json（不查 findings）；审计 / 跨 run 统计时查 findings 表

### 5.2 双写设计

| 数据 | findings 表 | review_runs.analysis_result_json | 用途 |
|---|---|---|---|
| 每条 rule hit finding | ✓ 一行 | 嵌套在 patients[i].rule_hits | findings 表用于查询 / 审计；analysis_result 用于 UI 渲染 |
| evidence | evidence_links 一行 / 个 | 嵌套引用 evidence_id | evidence_links 用于 evidence 链；analysis_result 用于报告渲染时不需 JOIN |
| patient summary | ❌ | patients[i] 顶层 | 仅 UI 用 |
| Excel parse 元信息 | ❌ | summary.parse_layer_pass_rate | 仅 UI / 验收用 |

### 5.3 容量约束（**第 15 轮 P2 缺失内容补**）

| 维度 | V0 上限 | 行为 |
|---|---|---|
| Excel 行数 | 5000 | > 5000 → blocked + "请拆分为多个 run" |
| Excel 患者数 | 500 | > 500 → blocked |
| Excel sheet 数 | 5 | > 5 → blocked |
| 单文件大小 | 50 MB | > 50 MB → blocked |
| findings 数 / run | 10000 | > 10000 → blocked；不写入 partial table_batch_report |
| evidence_links 数 / finding | 50 | > 50 → blocked；不写入 partial finding evidence |
| analysis_result_json 估算 / 写入大小 | 5 MB | parse 阶段估算或 persist 阶段发现 > 5 MB → blocked；不在写入侧拆分 patients |
| Excel 解析超时 | 60 秒 | 超时 → blocked + retry 建议 |

容量超限统一走 blocked 路径，**不静默截断 / 不写 warning 后继续 / 不抛 5xx**。`patients_offset` / `patients_limit` 只属于 successful report 的读取 API 分页，不是 `analysis_result_json` 写入侧拆分策略。

---

## §6 UI / PDF 渲染契约

### 6.1 UI 列表视图（review_runs 详情）

按 patient 分组渲染：
- 每个 patient 一个折叠卡片
- 卡片头：patient_id + name_masked + 触发规则数
- 展开后显示：prescription 列表 + 五维事实展示 + insufficient_facts

### 6.2 PDF 导出格式

- 强制水印："Pilot 阶段，未完成临床签核"
- 强制标题："PPI 表格规则筛查 Pilot 报告"
- 按 patient 分页（每患者占独立 section）
- 每条 rule_hit 展示：trigger_description + 涉及行号 + cell anchor + KB rule reference
- **不**渲染 clinical_action / mechanism

### 6.3 cell anchor 跳转

UI 中每个 RuleHit 含 cell anchor 链接，点击调 `/{run_id}/document-sources/table_cell/{source_id}/meta` 跳转回原 Excel cell（EvidenceItem v2 §6.6）。

---

## §7 触面清单

### 7.1 写入触面

| # | 文件 | 改动 |
|---|---|---|
| W1 | `backend/app/graph/nodes/generate_table_batch_report.py` | 新建，输出 TableBatchReport schema |
| W2 | `backend/app/services/review_service.py` 持久化路径 | 写 review_runs.analysis_result_json（沿用现有） |
| W3 | `backend/app/graph/workflow.py:_persist_findings` | findings 表沿用；patient_id 冗余存 payload_json |
| W4 | `backend/app/services/report_export_service.py`（如不存在则新建） | PDF 导出按 §6.2 格式 |
| W5 | `frontend/src/components/RunReport*.tsx` | 按 §6.1 渲染 |

### 7.2 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `backend/tests/contracts/test_table_batch_report_schema.py` | schema validate（typescript-equiv） |
| T2 | `backend/tests/contracts/test_v0_text_safety.py` | grep 禁止字眼 = 0 命中 |
| T3 | `backend/tests/integration/test_capacity_limits.py` | 5001 行 Excel → blocked；超时 → blocked |
| T4 | `backend/tests/integration/test_phi_in_report.py` | PDF 中不含未脱敏 patient_name |
| T5 | `frontend/src/__tests__/RunReport.table_batch.test.tsx` | UI 按 patient 分组 |

---

## §8 land 前 reviewer 审查重点

1. **schema 层级深度**：3 层嵌套（report > patient > prescription > rule_hit）是否过深；前端解构 + JSON parse 性能（5000 行 Excel 时 analysis_result_json 多大）
2. **persisting 策略**：双写（findings 表 + analysis_result_json）会不会出现一致性问题（findings 写成功但 analysis_result 写失败 / vice versa）；事务边界
3. **PHI 脱敏在哪一层做**：parser 阶段 / engine 阶段 / report 阶段（建议 report 阶段统一，避免内部链路漏脱敏）
4. **V0 vs LLM_DIMS 启用后 schema 演进**：临床方加入后启用 LLM 维度，schema 加 llm_judgments 字段；如何与 V0 schema 兼容（schema_version v2 → v3）
5. **容量上限的医院落地**：5000 行 / 500 患者是否够（实测 PPI 0508 多大；其他医院报告呢）
6. **审计颗粒度**：findings 表按 finding 维度审计，TableBatchReport 不进 findings 的字段（如 parse_layer_pass_rate）走哪个审计路径
7. **report_title 强制**：是否需要做成 launch_contract / preset 配置项（支持其他 product 复用 schema）

---

## §9 不在范围

- LLM_DIMS 启用后的 schema 演进（v3）
- 跨 run 统计 / dashboard 视图
- 报告对比（同一 patient 在不同 run 的 finding 差异）
- 报告导出 to Excel / docx（V0 仅 PDF）
- 多文件 batch（V0 仅单文件）
