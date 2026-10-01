已完成两项改动，未提交。

工具只在宿主提供 encounter context 时暴露；模型只能传 `partition`、`cursor`、`page_size`。默认返回医嘱和出院带药的药品，字段相同的重复项合并，保留 occurrences；麻醉、叙述、计费只返回计数摘要及“仅供参考，可能不全”。指定分区可分页展开。待判定项、词表缺口返回计数和最多 5 个示例，并保留 coverage、limitations 和 `partial`。

合成示例（省略部分字段）：

```json
{
  "status": "partial",
  "items": [{
    "entry_id": "E1",
    "name": "甲药",
    "dose": "1",
    "unit": "mg",
    "route": "口服",
    "source_role": "discharge_medication",
    "citation_eligible": false,
    "occurrences": [
      {"item_id": "M1", "sources": [{"page_no": 1, "unit_id": "U1"}]},
      {"item_id": "M2", "sources": [{"page_no": 2, "unit_id": "U2"}]}
    ]
  }],
  "partitions": {
    "billing": {
      "count": 3,
      "reference_only": true,
      "reference_note": "仅供参考，可能不全"
    }
  },
  "undetermined": {"count": 0, "items": []},
  "catalog_gaps": {"count": 0, "items": []},
  "coverage": {"status": "partial"},
  "limitations": [],
  "total": 2,
  "next_cursor": 1
}
```

引用采用 **方案 A：条目 ID＋原文定位**。清单不签发可引用回执，模型须调用 `read_original`。这样既控制输入量，也复用第 1 步的交付校验。正反例已验证：未交付原文的条目不能引用；原文交付后才可引用，伪造摘录仍被拒绝。

历史报告在版本作废后，上传人和管理员仍可查看；结果页和病历“分析结果”列表显示 **“引用的病历版本已作废”**。无病历权限者仍被拒绝，新运行仍拒绝作废版本。

改动共 13 个文件：

- 工具：新增 `patient_record_medication_tool.py`，修改 `tool_runtime/patient_record_tool_catalog.py`。
- 权限/API：`patient_record_run_access.py`、`skill_run_router_service.py`、`api/v1/patient_records.py`。
- 前端：`RecordRunSection.tsx`、`RunResultRenderer.tsx`、`lib/api.ts`。
- 测试：`test_patient_record_medication_tool.py`、`test_patient_record_historical_report.py`、`test_patient_record_tool_catalog.py`、`test_patient_record_attached_runs.py`、`PatientRecordRun.dom.test.tsx`。

测试结果：

| 验证 | 结果 |
|---|---|
| 功能、权限及 chat 专项 | 60 项通过 |
| `test_patient_record*.py` | 852 项；9 个历史回放文件缺失错误，2 跳过，无失败 |
| `test_skill_run*.py` | 148 项；1 个已有消费点清单断言失败 |
| `test_tool_runtime*.py` | 202 项；2 个已有 schema golden 失败 |
| TypeScript、前端 patient-records / skill-platform | 全通过 |
| `git diff --check` | 通过 |

已有失败已与 HEAD 基线核对。仅连接测试库，未调用真实模型、重启服务或写主库。

**READY：本次两项功能；完整回归非全绿。**