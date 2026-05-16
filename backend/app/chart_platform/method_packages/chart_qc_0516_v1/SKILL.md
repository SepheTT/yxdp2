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

本 Method Package 是 `病历质控0514` 当前 published runtime payload 的 package-backed 继承版本。形式质控子集已抽离到 `source/formal_rules.json` / `compiled/formal_rules.json`，运行时先执行代码化形式质控规则；只有未能由证据明确判定的规则才会展开回原 checkpoint 并回退到 LLM。

## 输入

- 单份住院病历 PDF。
- 不接受 Excel、CSV 或多文件批量输入。

## 方法边界

- 当前版本保留 0514 的 35 个 reasoning units、`max_parallel = 2`、JSON stability contracts、retry/audit/progress/cancel 相关元数据。
- 67 个形式质控 checkpoint 的完整规则文本已从 reasoning units 抽离到 `formal_rules`，reasoning units 中仅保留轻量 `formal_rule_id` stub。
- deterministic 只消费显式结构化字段提示，不推断临床语义；未命中、低置信度或缺证据时展开 formal rule 并回退 LLM。
- PR1 的 examples/expected_outputs 是 PHI-free stubs，仅用于 package schema validation；真实 PHI 样例与 clinical signoff 留到后续受控验证。
