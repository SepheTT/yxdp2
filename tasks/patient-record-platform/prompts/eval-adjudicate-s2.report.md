已完成 [s2 初判文件](tasks/patient-record-platform/evaluation/adjudication-draft/s2.json)，逐页查看原图，**203 个 id 全部覆盖**。

以下按输入 id 统计，关联的 missed/extra 分别计数：

| 类型 | gold_correct | system_correct | both_wrong | not_countable | undecidable |
|---|---:|---:|---:|---:|---:|
| missed | 55 | 6 | 3 | 6 | 1 |
| extra | 9 | 18 | 4 | 21 | 0 |
| field_mismatch | 43 | 18 | 5 | 1 | 0 |
| agreement | 13 | 0 | 0 | 0 | 0 |
| **合计** | **120** | **42** | **12** | **28** | **1** |

| 维度 | gold_correct | system_correct | both_wrong | not_countable | undecidable |
|---|---:|---:|---:|---:|---:|
| 基本信息 | 44 | 6 | 2 | 21 | 1 |
| 诊断 | 39 | 13 | 4 | 1 | 0 |
| 医嘱／用药 | 14 | 12 | 0 | 5 | 0 |
| 检验 | 4 | 1 | 5 | 0 | 0 |
| 检查报告 | 12 | 0 | 0 | 0 | 0 |
| 生命体征 | 3 | 8 | 1 | 1 | 0 |
| 手术／操作 | 4 | 2 | 0 | 0 | 0 |
| 费用 | 0 | 0 | 0 | 0 | 0 |

候选答案需纠正 **61 条**：54 条判为 system_correct／both_wrong，另有 7 条候选内容不应计入。主要问题是“胸膜”误抄为“脑膜”、补入文书时间作为事件时间、误标采样时间，以及漏列意识状态等事实。

系统主要问题：混合相邻栏目、遗漏首页编码和独立事实、合并多种药名、添加原页没有的“L”标记，以及多抽签名、计划和重复条目。

**low 共 18 条**。唯一 undecidable 为第 17 页手写入院病区。以上为初判，尚待 Claude 复核及用户抽查。