# Case 平台 `patient_facts` 字段级 Schema

## 1. 目标

本文定义批次 `B1` 要落地的 `patient_facts_json` 字段级 schema，作为以下工作的直接依据：

- `extract_patient_facts` 改造
- `case_structured_facts.patient_facts_json` 持久化
- `extract_clinical_facts_v1` 输入契约
- `case` Skill 读取病例底座时的稳定字段约定

本文采用：

- **现有实现来源 + B1 统一目标**

也就是说：

- schema 不是脱离现有代码重新设计
- 但也不机械照搬现状里不完整的输出
- 目标是把现有 `extract_patient_facts` 的多源提取结果统一成一个真正可复用的 `patient_facts_json`

## 2. 现状与 B1 统一原则

### 2.1 现有实现来源

当前 `extract_patient_facts` 的主要来源有三层：

1. 分段 LLM 抽取与合并
   - `backend/app/graph/nodes/extract_patient_facts.py`
   - `_merge_segment_facts()`
2. 全文回退 LLM 抽取
   - `backend/app/llm/prompts/tasks/extract_patient_facts.md`
3. 正则与文档轮廓增强
   - `_extract_document_profile()`
   - `_extract_clinical_flags()`
   - `_extract_document_facts()`

### 2.2 当前代码里的关键断层

当前代码中：

- `llm_merged` 已经具备：
  - `diagnoses`
  - `medications`
  - `lab_results`
  - `vitals`
  - `procedures`
  - `course_events`
  - `allergies`
  - `comorbidities`
  - `chief_complaint`

但最终写回 `state["patient_facts"]` 的对象，当前主要是：

- `manual_notes`
- `chief_complaint`
- `known_allergies`
- `comorbidities`
- `document_profile`
- `clinical_flags`
- `document_signals`
- `missing_fields`

也就是说，当前“抽到了”的结构化事实并没有完整沉淀到最终 `patient_facts` 顶层。

### 2.3 B1 统一原则

`B1` 需要把 `patient_facts_json` 定义成：

- **既兼容现有下游对 `document_profile / clinical_flags` 的依赖**
- **也把结构化提取结果作为顶层稳定字段正式暴露**

因此，`B1` 的 `patient_facts_json` 必须同时包含：

- 顶层结构化事实
- 顶层病例摘要字段
- `document_profile`
- `clinical_flags`
- `document_signals`

## 3. 顶层 Schema

### 3.1 顶层对象

```json
{
  "schema_version": "patient_facts_v1",
  "manual_notes": "",
  "manual_notes_user": "",
  "chief_complaint": "",
  "known_allergies": "",
  "allergies": "",
  "comorbidities": [],
  "diagnoses": [],
  "medications": [],
  "lab_results": [],
  "vitals": [],
  "procedures": [],
  "course_events": [],
  "text_length": 0,
  "document_profile": {},
  "clinical_flags": {},
  "document_signals": {},
  "missing_fields": [],
  "source_refs": []
}
```

### 3.2 字段约束总览

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `schema_version` | string | 是 | 固定为 `patient_facts_v1` |
| `manual_notes` | string | 是 | 系统最终采用的病例摘要 |
| `manual_notes_user` | string | 是 | 用户手工补充说明 |
| `chief_complaint` | string | 是 | 主诉 |
| `known_allergies` | string | 是 | 已知过敏史摘要 |
| `allergies` | string | 是 | 更贴近抽取结果的过敏字段；无则空字符串 |
| `comorbidities` | string[] | 是 | 合并症/既往史 |
| `diagnoses` | string[] | 是 | 诊断列表 |
| `medications` | object[] | 是 | 用药列表 |
| `lab_results` | object[] | 是 | 检验结果 |
| `vitals` | object[] | 是 | 生命体征 |
| `procedures` | string[] | 是 | 手术/检查/操作 |
| `course_events` | object[] | 是 | 病程关键事件 |
| `text_length` | integer | 是 | 病历文本长度 |
| `document_profile` | object | 是 | 面向检索与摘要的文档轮廓 |
| `clinical_flags` | object | 是 | 轻量临床信号 |
| `document_signals` | object | 是 | 抽取与覆盖率信号 |
| `missing_fields` | string[] | 是 | 缺失项列表 |
| `source_refs` | object[] | 是 | 证据回链占位；B1 可允许为空数组 |

规则：

- 所有字段都必须存在
- 缺失时使用空字符串、空数组、空对象，不用 `null`
- `B1` 不允许每个调用方各自定义裁剪后的 `patient_facts`

## 4. 字段级详细定义

### 4.1 摘要与上下文字段

#### `manual_notes`

- 类型：`string`
- 来源优先级：
  1. `manual_notes_user`
  2. LLM 提取的 `manual_notes`
- 说明：
  - 表示平台最终采用的病例摘要文本

#### `manual_notes_user`

- 类型：`string`
- 来源：
  - `patient_context.manual_notes`

#### `chief_complaint`

- 类型：`string`
- 来源优先级：
  1. LLM 提取
  2. 正则提取 `_extract_chief_complaint`
  3. `patient_context.chief_complaint`

#### `known_allergies`

- 类型：`string`
- 来源优先级：
  1. LLM `allergies`
  2. 正则提取 `_extract_known_allergies`
  3. `patient_context.known_allergies`

#### `allergies`

- 类型：`string`
- 说明：
  - 保存更贴近 LLM 结构化抽取的过敏信息
  - 若只有 `known_allergies`，则可与之相同

#### `comorbidities`

- 类型：`string[]`
- 说明：
  - 合并症/既往史
  - 去重后保留原文或轻量规范化表述

### 4.2 结构化提取字段

#### `diagnoses`

- 类型：`string[]`
- 来源：
  - `llm_merged.diagnoses`
  - 与 `document_profile.diagnoses` 做合并去重

示例：

```json
["脑梗死", "房颤", "高血压"]
```

#### `medications`

- 类型：`object[]`
- 每项结构：

```json
{
  "name": "",
  "dose": "",
  "frequency": "",
  "route": "",
  "start": "",
  "stop": "",
  "source": ""
}
```

字段说明：

- `name`
  - 药名，必填
- `dose`
  - 剂量，允许空字符串
- `frequency`
  - 频次，允许空字符串
- `route`
  - 给药途径，允许空字符串
- `start`
  - 起始时间或相对时间，允许空字符串
- `stop`
  - 停止时间或相对时间，允许空字符串
- `source`
  - `segment_llm | fallback_llm | ner | merged`
  - `B1` 可选，建议保留

示例：

```json
[
  {
    "name": "阿司匹林肠溶片",
    "dose": "100mg",
    "frequency": "qd",
    "route": "po",
    "start": "",
    "stop": "",
    "source": "segment_llm"
  }
]
```

#### `lab_results`

- 类型：`object[]`
- 每项结构：

```json
{
  "item": "",
  "value": "",
  "unit": "",
  "time": ""
}
```

#### `vitals`

- 类型：`object[]`
- 每项结构：

```json
{
  "item": "",
  "value": "",
  "time": ""
}
```

#### `procedures`

- 类型：`string[]`

示例：

```json
["胃镜检查", "冠脉 CTA"]
```

#### `course_events`

- 类型：`object[]`
- 每项结构：

```json
{
  "time": "",
  "event": ""
}
```

示例：

```json
[
  {
    "time": "2026-03-21",
    "event": "出现黑便"
  }
]
```

### 4.3 文档轮廓字段

#### `document_profile`

- 类型：`object`
- 结构：

```json
{
  "diagnoses": [],
  "medication_names": [],
  "medication_lines": [],
  "lab_lines": [],
  "vital_lines": [],
  "imaging_lines": [],
  "procedure_lines": [],
  "course_events": [],
  "focus_terms": [],
  "coverage": {}
}
```

子字段说明：

- `diagnoses`
  - 基于正则和文本轮廓得到的诊断摘要
- `medication_names`
  - 药名摘要
- `medication_lines`
  - 原始用药相关文本片段
- `lab_lines`
  - 检验相关文本片段
- `vital_lines`
  - 生命体征相关文本片段
- `imaging_lines`
  - 影像相关文本片段
- `procedure_lines`
  - 操作/检查相关文本片段
- `course_events`
  - 轻量病程事件摘要
- `focus_terms`
  - 下游检索、总结和规则执行可用的焦点词
- `coverage`
  - 文档覆盖率统计

#### `document_profile.coverage`

结构：

```json
{
  "diagnosis_count": 0,
  "medication_count": 0,
  "lab_line_count": 0,
  "vital_line_count": 0,
  "imaging_line_count": 0,
  "procedure_line_count": 0,
  "course_event_count": 0,
  "line_count": 0,
  "domain_hit_count": 0
}
```

### 4.4 轻量临床信号字段

#### `clinical_flags`

- 类型：`object`
- 结构：

```json
{
  "has_gi_bleed_signal": false,
  "has_pneumonia_or_infection_signal": false,
  "has_worsening_neuro_signal": false,
  "has_dual_antiplatelet_signal": false,
  "has_gpiib_signal": false,
  "has_antiplatelet_intensity_risk": false,
  "has_ppi_therapy": false,
  "has_pcsk9_therapy": false,
  "has_low_ldl_signal": false,
  "has_low_potassium_signal": false,
  "has_low_phosphorus_signal": false,
  "lowest_ldl": null,
  "lowest_potassium": null,
  "lowest_phosphorus": null,
  "ldl_values": []
}
```

说明：

- 这些字段来自现有 `_extract_clinical_flags()`
- 它们是轻量临床信号，不等于 `clinical_facts_v1`
- `B1` 保留它们，避免打断现有规则与摘要逻辑

### 4.5 抽取与覆盖率信号字段

#### `document_signals`

- 类型：`object`
- 结构：

```json
{
  "meaningful_char_count": 0,
  "chief_from_document": false,
  "allergy_from_document": false,
  "comorbidity_count_from_document": 0,
  "domain_hit_count": 0,
  "llm_segment_count": 0,
  "llm_medication_count": 0,
  "llm_diagnosis_count": 0
}
```

#### `missing_fields`

- 类型：`string[]`
- 当前已知值包括：
  - `chief_complaint`
  - `document_text`
  - `domain_coverage`

#### `source_refs`

- 类型：`object[]`
- `B1` 允许为空数组
- 建议结构：

```json
[
  {
    "source_type": "chunk",
    "chunk_id": "chunk_xxx",
    "label": "主诉所在文本"
  }
]
```

## 5. B1 实现要求

### 5.1 必须做的统一

`extract_patient_facts` 在 `B1` 必须：

- 保留当前已有顶层摘要字段
- 把 `llm_merged` 中的结构化提取字段正式写入 `patient_facts_json` 顶层
- 保留 `document_profile` 与 `clinical_flags`
- 增加 `schema_version`
- 补齐 `source_refs`
  - 若本批次暂时无法精准回链，可先写空数组

### 5.2 不允许的做法

- 不允许只把结构化事实留在局部变量 `llm_merged`
- 不允许不同下游各自猜 `patient_facts` 长什么样
- 不允许 `extract_clinical_facts_v1` 再去重复解析病历原文补 `patient_facts`

## 6. 对下游的使用建议

### 6.1 新链路优先读取

新链路优先从 `patient_facts_json` 顶层读取：

- `diagnoses`
- `medications`
- `lab_results`
- `vitals`
- `procedures`
- `course_events`

### 6.2 兼容字段暂时保留

以下字段在 `B1/B2` 继续保留，供旧逻辑兼容：

- `document_profile`
- `clinical_flags`
- `document_signals`

## 7. 验收标准

- `case_structured_facts.patient_facts_json` 具备本文定义的全部顶层字段
- `diagnoses / medications / lab_results / course_events` 不再只存在于中间变量
- `document_profile` 与 `clinical_flags` 保持现有可用性
- `extract_clinical_facts_v1` 与 `case` Skill 可以只依赖 `patient_facts_json` 契约，不需要猜字段
