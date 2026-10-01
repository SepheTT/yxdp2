已完成本次宿主契约升级。**READY：离线专项交付；完整回归未全绿。**

模型直接输出报告字段，合成示例：

```json
{
  "encounter_ref": {"encounter_id": "e1", "version_id": "v1"},
  "facts": [{
    "fact_id": "F1",
    "dimension": "medication",
    "record_refs": [{"source_ref": "r1"}]
  }],
  "issues": [{
    "problem": "请核对 {fact:F1}",
    "trigger": "{fact:F1}",
    "reasoning": "依据未核实",
    "fact_ids": ["F1"],
    "basis_refs": [],
    "recommendation": "请药师审核"
  }],
  "ledger": [{
    "entry_id": "M1",
    "verdict": "issue:I1",
    "reason": "见问题 I1"
  }],
  "gaps": [{"code": "basis_not_found", "fact_ids": ["F1"]}]
}
```

示例 ID 均为合成值。实际原文、页码、unit、质量、扫描/手写标记和原页链接由宿主从本运行已交付 receipt 补齐；可选 `subrange:{start,end}` 限定范围。

| 校验情况 | 结果 |
|---|---|
| receipt 缺失、未交付、外来或校验无效 | 事实 blocked，沿用 failed |
| 模型 `raw_fields/assertion` 不匹配 | 模型文字 unverified；保留宿主原文，报告 partial、运行 success |
| 正文提及未匹配宿主原文或所引 KB | 原位标【未核实】，partial |
| 台账漏项、重复、未知 ID、无效问题引用、空 `no_concern` 原因 | partial；记录缺口/审计，已知错误行降为未检查 |
| 未调用用药清单工具 | 台账 N/A，缺口写“未取用药清单” |
| 单层外壳 | 解包一次，警告 `wrapped_output_unwrapped` |
| 多层外壳或其他结构错误 | failed |

旧完整事实格式仍接受，无 ledger 为 N/A。普通 Skill 回归通过。前端已展示宿主原文、页链接、三组逐药台账及顶部红色缺项提示。

改动文件：

- [报告契约](backend/app/services/patient_record_result_contract.py)、[实际交付收集](backend/app/services/deep_agent_tool_runtime_service.py)
- [契约测试](backend/tests/unit/test_patient_record_result_contract.py)、[保存与运行测试](backend/tests/unit/test_skill_run_patient_record_result.py)
- [前端报告](frontend/src/components/skill-run/PatientRecordReport.tsx)、[DOM 测试](frontend/src/components/skill-run/PatientRecordRun.dom.test.tsx)
- [完整交付记录](tasks/patient-record-platform/phase3-report-contract-v03-report.md)

测试结果：

| 集合 | 结果 |
|---|---|
| 契约及保存专项 | 39 tests，通过 |
| `test_patient_record*.py` | 806 tests；27 个历史 replay 文件缺失错误，2 skipped |
| `test_skill_run*.py` | 150 tests；1 个基线已存在的消费名单断言失败 |
| `test_deep_agent*.py` | 256 tests，通过 |
| `tsc`、前端病历脚本、diff 检查 | 通过 |

测试连接仅使用 `pharmacy_review_test`，非本地连接尝试为零。未调用真实模型、重启服务或提交。

6a 包按要求保留；其静态 schema 的字符串 facts、中文 ledger 字段仍与本次指定形状不同，因此本轮不宣称 6b 兼容验收通过。