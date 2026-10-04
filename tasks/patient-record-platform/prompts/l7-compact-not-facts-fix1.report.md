已按要求恢复 `linked()` 旧结构，保留紧凑条目无事实字段及逐条裁剪；提示词、测试已同步。

- patient_record：944 项，新增 8 项全过；与基线同为 22 错误。
- FULL：11,526 项，90 失败、273 错误；相对 `origin/main` 无新增失败，整套仍未全绿。

样本 4 非药品出院指导的原文与上游误标证据已写入[报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7compact/tasks/patient-record-platform/prompts/l7-compact-not-facts.report.md)，规则未改。

**READY（本次修正）**。未读取 `.env`、未调用真实模型、未提交。