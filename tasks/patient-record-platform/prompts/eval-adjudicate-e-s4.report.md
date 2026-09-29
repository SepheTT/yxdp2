已完成73页、全部 **1312个id** 的初判，逐页写入 [s4.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/adjudication-draft/s4.json)，编号覆盖及格式检查通过。

| 类型 | gold_correct | system_correct | both_wrong | not_countable | undecidable |
|---|---:|---:|---:|---:|---:|
| field_mismatch | 471 | 7 | 12 | 0 | 1 |
| missed | 373 | 5 | 8 | 1 | 0 |
| extra | 81 | 42 | 4 | 277 | 1 |
| agreement | 29 | 0 | 0 | 0 | 0 |
| **合计** | **954** | **54** | **24** | **278** | **2** |

| 维度 | gold_correct | system_correct | both_wrong | not_countable | undecidable |
|---|---:|---:|---:|---:|---:|
| 基本信息 | 181 | 27 | 1 | 226 | 1 |
| 手术操作 | 15 | 5 | 0 | 9 | 0 |
| 费用 | 202 | 0 | 3 | 0 | 0 |
| 用药医嘱 | 25 | 5 | 0 | 15 | 1 |
| 检验 | 389 | 7 | 17 | 7 | 0 |
| 检查报告 | 73 | 0 | 1 | 20 | 0 |
| 诊断 | 42 | 8 | 2 | 1 | 0 |
| 生命体征 | 27 | 2 | 0 | 0 | 0 |

候选答案需修正的判定共 **78个id**：32个已有条目值有误，46个涉及漏列或匹配拆分；另有1个候选条目不应计入。这里按id统计，同一事实可能同时对应missed和extra。主要问题是药名漏“钾”、参考区间和尺寸抄错、编码错误，以及擅自把原页平排单位改成上标。

系统主要问题是遗漏检验报告号、时间和费用单位；金额误归单价；字段串栏、维度错分；漏掉诊断中的“不”字，并把“不用PCIA”抽成实际用药。

**low共2个id**，均对应第74页同一处重叠的麻醉用药文字，已注明无法可靠辨认。以上为初判，待原页复核。