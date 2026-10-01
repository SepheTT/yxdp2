已完成，**READY（本轮正文检查改动）**。未提交、未调用模型、未写主库、未重启服务。

匹配规则：

- 药名复用现有 `drug_names.txt`、`drug_aliases.txt` 加载代码，并加入报告事实的显式药名字段；只对照本问题 `fact_ids` 引用的事实。
- 单位覆盖质量、体积、浓度、时长及体征：`mg/g/kg/ug/ng`、`L/mL/dL/uL`、`mmol/umol/mol/mEq/IU/U`、`h/min/s/d/week/month`、`%/mmHg/kPa/℃/bpm`、`cm/mm/m`、片/粒/支/滴/次，支持复合单位。
- 做全半角、空白、大小写和固定单位同义归一，例如 `毫克=mg`。**不换算、不计算**：`100mg` 不匹配 `0.1g`。
- 数字、日期和时间可匹配该问题引用、本运行实际返回的 KB 段落，记录为 `basis` 来源，不加入患者事实。

结果字段：

- 全部匹配：`prose_check=matched`。
- 未匹配：正文保留，`prose_check=unreferenced_mentions`，问题状态为 `partial`。
- `unreferenced_mentions[]` 保存类型、原文、字段和零起点的 `[start,end)` 字符位置；`prose_mentions[]` 记录匹配来源。
- 报告统计 `unreferenced_issue_count`；非法事实引用、未核实事实或 malformed placeholder 仍阻断。数据库运行状态、回执和保存路径不变。

合成数据渲染示例：

```text
已核实原文事实（仅字面来源校验）
[f1] 头孢噻肟钠2g，预防用药48小时。

模型分析（待药师审核）
问题点：头孢噻肟钠预防用药48小时，建议审核疗程。
建议动作：请核对【未核实】3g剂量。
```

按指定测试库与四组模式执行：

| 集合 | 结果 |
|---|---|
| 专项（含非病历回归、保存复看） | 28，全部通过 |
| patient_record | 739，9 errors |
| skill_run | 148，1 failure |
| deep_agent | 256，通过 |
| citation | 59，通过 |

9 个错误均为旧 replay 文件缺失；1 个失败为原有消费名单断言差异。完整回归仍非全绿。

**已知限制：不能发现语义错误**，包括否定、药名与剂量配错、“已超过”等推理错误；词表外药名、无单位数字和未覆盖格式也可能漏检。

完整单位同义表及验证记录已更新到[交付报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/tasks/patient-record-platform/phase3-step3-report-gate-report.md:79)。