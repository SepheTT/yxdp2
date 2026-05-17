# Phase 0 Data Path 到 V0 patient_facts 映射

状态：Phase 0 草案

## 1. 代码事实

当前 V0 `patient_facts` 的主要来源：

- `backend/app/llm/structured_output.py::ExtractPatientFactsResult`
- `backend/app/llm/structured_output.py::ExtractSegmentFactsResult`
- `backend/app/graph/nodes/extract_patient_facts.py::_extract_clinical_flags`
- `backend/app/blueprint/validator.py::_PATIENT_FACTS_KEYS`

当前可用顶层字段：

```text
manual_notes
chief_complaint
known_allergies
comorbidities
diagnoses
medications
medication_changes
adverse_events
lab_results
vitals
procedures
course_events
allergies
discharge_medications
followup_plan
medication_timeline
clinical_flags
document_profile
missing_fields
text_length
```

当前可用 `clinical_flags`：

```text
has_gi_bleed_signal
has_pneumonia_or_infection_signal
has_worsening_neuro_signal
has_dual_antiplatelet_signal
has_gpiib_signal
has_antiplatelet_intensity_risk
has_ppi_therapy
has_pcsk9_therapy
has_low_ldl_signal
has_low_potassium_signal
has_low_phosphorus_signal
```

## 2. availability 枚举

Phase 0 在 archetype config 中引入 `availability` 字段，用来避免“看起来有 data_path、实际跑不通”。

| availability | 含义 |
|---|---|
| `direct` | V0 已有结构化字段，可直接读取 |
| `derived` | V0 有近似派生字段，例如 `clinical_flags` |
| `requires_text_scan` | V0 有原始列表/文本，需要 compiler 或 extractor 做二次匹配 |
| `missing_structured` | V0 没有可靠结构化字段，Phase 1+ 必须补 extractor 或人工填表 |

## 3. PPI/SUP decision_tree 映射

| criterion_id | 当前 data_path | availability | 说明 |
|---|---|---|---|
| `mechanical_ventilation_present` | `patient_facts.course_events` | `requires_text_scan` | Phase 3a 仅识别病程/医嘱文本是否提及机械通气，具体时长需人工复核 |
| `coagulopathy` | `patient_facts.lab_results` | `requires_text_scan` | 当前有 lab_results，但没有凝血异常布尔字段 |
| `history_gi_bleeding` | `patient_facts.clinical_flags.has_gi_bleed_signal` | `derived` | 关键词派生，能用于初版决策，但不是严格病史字段 |
| `sepsis_or_shock` | `patient_facts.clinical_flags.sepsis_or_shock` | `requires_text_scan` | Phase 3a 仅识别病历文本是否提及脓毒症、感染性休克、休克或严重感染，需人工复核 |
| `icu_stay` | `patient_facts.clinical_flags.icu_stay` | `requires_text_scan` | Phase 3a 仅识别病历文本是否提及 ICU、重症监护或重症医学科，不判断 ICU 天数 |
| `high_dose_glucocorticoid` | `patient_facts.medications` | `requires_text_scan` | 需要识别激素药名和剂量阈值 |
| `active_gi_bleeding_contraindication` | `patient_facts.clinical_flags.has_gi_bleed_signal` | `derived` | 只能作为出血信号，不能替代禁忌判定 |

Phase 3a 启动前必须决定：

- `requires_text_scan` 字段第一版由 archetype compiler 内置的受限 value resolver 处理，不先扩展全局 `extract_patient_facts`。
- `missing_structured` 字段是否允许进入 published skill；建议不允许，除非 Editor 标为人工确认项。

实施决策：

- Phase 3a `decision_tree` compiler 内置 `clinical_value_resolver`：先读 `patient_facts` 现有结构化列表，再按受控关键词/正则扫描 `parsed_pages` 或原始段落，不把结果写回 `patient_facts`。
- resolver 必须把每个字段标为 `resolved / insufficient_info / manual_review`，并把命中的原文片段写入 artifact evidence/warnings。
- 全局 `extract_patient_facts` 暂不改，避免影响 V0 已有 skill。
- 升级触发：同一 derived/text-scan 字段被两个以上 archetype 复用，或被两个以上试点 published skill 使用时，再提升为 extractor 字段。

## 4. PICU iterative_loop 映射

| state_variable | 当前 data_path | availability | 说明 |
|---|---|---|---|
| `gcs_score` | `patient_facts.vitals` / `patient_facts.course_events` | `requires_text_scan` | V0 没有 GCS 结构化字段 |
| `infection_risk` | `patient_facts.clinical_flags.has_pneumonia_or_infection_signal` | `derived` | 感染风险近似信号 |
| `renal_function_status` | `patient_facts.lab_results` | `requires_text_scan` | 需要肌酐/eGFR等规则 |
| `vasopressor_dose` | `patient_facts.medications` | `requires_text_scan` | 需要血管活性药物识别和剂量解析 |
| `lactate_level` | `patient_facts.lab_results` | `requires_text_scan` | 需要乳酸项目和时间序列 |

Phase 7 启动前建议先做一个 `monitoring_state_extractor`，否则 iterative_loop 会退化成人工填表。

## 5. diff_engine 映射

| 字段 | 当前来源 | availability | 说明 |
|---|---|---|---|
| `preadmission_medications` | `patient_facts.medications` + source/time | `requires_text_scan` | V0 没有明确入院前分类 |
| `inpatient_medications` | `patient_facts.medications` / `medication_changes` | `direct` | 有基础列表和变更记录 |
| `discharge_medications` | `patient_facts.discharge_medications` | `direct` | 出院段落能抽取 |
| `normalized_drug_ingredient` | 无 | `missing_structured` | 需要药物归一化服务 |
| `therapeutic_class` | 无 | `missing_structured` | 需要药品知识库或本院药品字典 |

Phase 5 启动前必须补：

- 药物成分归一。
- 复方制剂拆分。
- 治疗类别匹配。

## 6. multi_axis_analysis 映射

multi_axis 主要复用：

- `patient_facts.diagnoses`
- `patient_facts.medications`
- `patient_facts.lab_results`
- `patient_facts.course_events`
- `patient_facts.adverse_events`
- `patient_facts.clinical_flags`

但“缺失动作识别”通常需要医嘱/处置记录结构化，目前只能从 `course_events` 和原始文本扫描，属于 `requires_text_scan`。

Phase 6 启动前必须保证每个 `structured_fields.fields[].key` 都有 `source_bindings[]`：

- `data_source` 指向 `patient_facts`、`parsed_pages`、`retrieved_assets` 或指定输入资产。
- `availability` 说明是 direct / derived / requires_text_scan / missing_structured。
- `resolution_note` 写清楚 compiler 从哪里找、找不到时如何标记。

没有 `source_bindings` 的字段只能作为纯展示标题，不能进入 cross-axis summary 或 missing-action 判断。

## 7. Phase 1 影响

Phase 1 `linear_artifact` 可先启动，因为它主要是整理和生成，不依赖复杂结构化判定。

但 Phase 3a `decision_tree` 不能在不处理 `requires_text_scan` 的情况下宣称可用。它可以先做：

- Editor
- validator
- compiler skeleton
- 对 `derived/direct` 字段跑通

不能先承诺：

- ICU/PPI 高危因素全自动精准判断
- GCS/乳酸/血管活性药剂量闭环监护
