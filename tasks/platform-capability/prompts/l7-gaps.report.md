READY。修复已完成。

- [validate_report](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7gap/backend/app/services/patient_record_result_contract.py:531) 按要求归一化 gaps，审计 `gaps_normalised` 统计修改或丢弃的条目。
- 移除 salvage 对原始 gap 的重复过滤，验证坏 gap 不再阻断删除问题后的补救。
- facts、issues、ledger、身份与证据规则保持原有严格校验。

指定测试结果：

- result_contract：31 项通过。
- material：63 项通过。
- patient_record：977 项，975 通过、2 项缺少可选真实 fixture 而跳过，无失败。

完整测试使用现有离线归档 fixture 和临时路径配置；临时链接已移除。未改 `.env`、未调用真实模型、未提交。