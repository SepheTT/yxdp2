**限定语误伤已修复，但六题完整发布的目标尚未达成。** 回放证实：旧逻辑要求答案句复述被引文书片段中的所有限定语，导致 Q01、Q04、Q08、Q11 原先均为空正文。改为按对象绑定后，六题的 `qualifier_loss` 都降为 0；Q08 的费用主段仍被既有无引用规则拒绝。

第三层 [`patient_record_fact_assertions.py`](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_fact_assertions.py:9) 的 `MARKERS`、`DIRECT` 及[标点内紧邻对象的判断](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_fact_assertions.py:39)已复用。`protect()` 需要结构化 fact、atom 和字段 span，不能直接接收 Source QA 答案句；适配写在 [`patient_record_sourceqa_service.py`](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_service.py:70)，第三层行为未改。对象经空白及全角半角归一后长度至少为 2；答案未提该对象时不要求复述限定语。继承行走同一检查。`EBER(-)`、`EBER阴性`及染色项目的后置阴性符号单独绑定对象，丢失或改成阳性会被拒绝。

| 原文限定语 | 答案允许的额外等价写法 |
|---|---|
| 否认 | 无 |
| 无 | 否认、未见 |
| 未见 | 无 |

原样写法均允许；表外不等价，也不作传递推导。`(-)` 与“阴性”不互换。

| 回放 | 修复前正文 / 缺口 | 修复后正文 / 缺口 |
|---|---|---|
| Q01 | 空；限定语 10、无引用 1、引号不符 2 | 302 字，入出院时间、科室及天数发布；无引用 1、引号不符 2 |
| Q04 | 空；限定语 7、无引用 1 | 288 字，四项血常规及两个时间发布；无引用 1 |
| Q08 | 空；限定语 2、无引用 10、引号不符 1 | 55 字，**费用主段仍未发布**；无引用 10、引号不符 1 |
| Q11 | 空；限定语 3、无引用 1 | 286 字，免疫组化、原位杂交、特殊染色发布；无引用 1 |
| Q03 | 752 字；限定语 1、未找到类 1、其他 1 | 780 字，13 个表格数据行保留；未找到类 1、其他 1 |
| Q06 | 145 字；限定语 1、无引用 1 | 180 字，5 个血氧读数保留；无引用 1 |

[六题修复前后完整发布正文及逐条拒绝原因](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix4/replay_comparison.md:1)已存入 fix4。Q08 的 `[S1]` 后费用叙述及九个列表行没有各自的引用，末句另有引号摘录不符；这些是原有规则的拦截。本次按“其余规则不变”的要求没有放宽它们。Q03 的“原文未显示停止时间”仍触发旧 `retrieval_absence`，属于空白格解释的既有误伤。

先写测试时，旧实现出现 15 个失败子用例、1 个错误子用例。最终指定离线命令 **44/44 通过**；fix2、fix4 和第三层 fix11 相关测试 **43/43 通过**，合计 **87/87**。11 个不安全断言反例均拒绝，11 个原样或允许等价的正例均通过；没有调用真实模型、连接数据库或启停服务。