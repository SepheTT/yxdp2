---
name: "病历质控0514"
description: "基于住院病历 PDF、结构化文书事实、山东病历质控规则目录与证据锚点的病历质控方法包。"
execution_profile: "medical_strict"
category: "record"
review_type: "chart_qc_case_review"
capability_type: "chart_qc"
skill_scope: "case"
runtime_adapter: "clinical_case"
portable_package: true
---

# 病历质控0514

本 Method Package 面向住院病历 PDF 质控，采用“规则目录 + 结构化事实 + 证据锚点”的写法。它借鉴 PPI 表格批量点评的可审计包结构，但不继承 Excel/table 解析能力。

## 输入

- 单份住院病历 PDF。
- 需要文书结构识别、病历原文片段、时间锚点和规则目录依据。

## 方法边界

- 明确问题必须绑定病历原文证据与规则/知识库依据。
- 需要电子签名、HIS/EMR、医嘱执行、手麻系统或医生资质等外部系统数据的项目，不做硬判，进入 `needs_system_data`。
- 本包是 0514 V0，不宣称完整覆盖所有病历质控标准条款。
