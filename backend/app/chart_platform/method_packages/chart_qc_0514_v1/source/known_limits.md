# 病历质控0514 Known Limits

- V0 只处理住院病历 PDF；不接收 Excel、CSV、XLS，也不使用 PPI table parser。
- 规则目录以 `chart_qc_shandong_inpatient_v1` 的 PDF 可判定项为主，不能宣称覆盖所有国家/地方病历质控条款。
- 电子签名、医生资质、医嘱执行、手麻系统、HIS/EMR 操作日志等外部系统数据不足时，必须输出 `needs_system_data` 或 `insufficient_info`，不得硬判违规。
- 内涵质控语义判断只允许作为证据约束的复核层；无病历原文片段和标准依据时，不得输出明确问题。
- 输出是质控辅助结果，最终仍需病案/医务/临床质控人员复核。
