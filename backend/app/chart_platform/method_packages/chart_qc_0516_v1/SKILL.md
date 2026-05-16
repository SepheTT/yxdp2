---
name: "病历质控0516"
description: "基于当前 published 病历质控0514 等价快照生成的 package-backed 住院病历 PDF 质控方法包。"
execution_profile: "medical_strict"
category: "record"
review_type: "chart_qc_case_review"
capability_type: "chart_qc"
skill_scope: "case"
runtime_adapter: "clinical_case"
portable_package: true
---

# 病历质控0516

本 Method Package 是 `病历质控0514` 当前 published runtime payload 的 package-backed 等价快照。PR2 在该快照上显式标记形式质控 deterministic 子集；只有当结构化 `field_hints` 提供足够置信度和证据时才会跳过 LLM，否则继续回退到原 LLM 路径。

## 输入

- 单份住院病历 PDF。
- 不接受 Excel、CSV 或多文件批量输入。

## 方法边界

- 当前版本保留 0514 的 35 个 reasoning units、`max_parallel = 2`、JSON stability contracts、retry/audit/progress/cancel 相关元数据。
- `shandong_checklist` 形式质控点带 `deterministic_formal_qc` marker；运行时执行点是 `run_reasoning_units` 的 deterministic-hint short-circuit。
- deterministic 只消费显式结构化字段提示，不推断临床语义；未命中或低置信度时回退 LLM。
- PR1 的 examples/expected_outputs 是 PHI-free stubs，仅用于 package schema validation；真实 PHI 样例与 clinical signoff 留到后续受控验证。
