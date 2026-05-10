---
name: "PPI 表格批量点评"
description: "面向 Excel、XLS、CSV 处方表的 PPI 表格批量点评 Pilot，输出带单元格来源的规则命中报告，供药师复核。"
execution_profile: "medical_strict"
category: "record"
review_type: "ppi_medication_review"
capability_type: "medication_analysis"
skill_scope: "case"
runtime_adapter: "clinical_table_batch"
portable_package: true
---

# PPI 表格批量点评

本 Method Package 面向处方表上传场景，将表格解析、处方分组、PPI 相关药品识别、规则命中和报告输出拆成可审计资产。

当前状态为 Pilot。输出内容是规则命中与证据定位，不代表最终临床签核。

## 输入

- Excel / XLS / CSV 处方表。
- 默认工作表：处方点评工作表。
- 分组键：序号。

## 方法边界

- 本包保留五个点评维度的结构化规则框架：适应证、药物选择、重复用药、用法用量、DDI。
- 当前 runtime 仅执行已接入的确定性表格规则；其余维度在后续 PR32 中接入 package rule evaluator。
- 所有输出均需药师复核。
