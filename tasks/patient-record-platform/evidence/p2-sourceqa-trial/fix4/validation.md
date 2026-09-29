# fix4 离线验证

## 根因和复用边界

- 修复前六题均有 `qualifier_loss`，Q01/Q04/Q08/Q11 发布正文为空。被引文书片段跨越多个事实句，旧规则要求一个答案句包含该片段中的每个限定语短句。
- `patient_record_fact_assertions.py:9-10` 提供同一套最长优先限定语词表 `MARKERS` 和“限定语紧邻对象”语法 `DIRECT`；`patient_record_fact_assertions.py:39-49` 按对象定位并在标点边界内查找限定语。Source QA 复用这两个常量和对象判断原则。
- `protect()` 不能直接调用：`patient_record_fact_assertions.py:15-38` 要求结构化 fact、atom、字段 span、lookup；其 `exam_report` 分支（18-26）仍按整份报告判 uncertain。Source QA 只有引用原文和答案句，适配位于 `patient_record_sourceqa_service.py:70-125`。第三层文件未修改。
- 化验极性后置（`EBER(-)`、`EBER阴性`、`抗酸（-，未见阳性杆菌）`）不在第三层前置词表中，Source QA 显式绑定检测对象与后置符号；只接受原符号本身，全角半角差异可归一。

## 等价限定语

| 原文 | 答案允许的额外写法 |
|---|---|
| 否认 | 无 |
| 无 | 否认、未见 |
| 未见 | 无 |

原样写法均允许。表外不等价，不做传递推导：例如“否认”与“未见”、“拟行”与“计划”、“排除”与“不排除”均不能互换。`(-)` 与“阴性”也不互换。测试覆盖表内、表外及全角半角。

## 测试

- 先写 `test_patient_record_sourceqa_fix4.py` 并运行：7 个测试，旧逻辑出现 15 个失败子用例、1 个错误子用例；四题正文为空，后置阴性丢失未被拦截。
- 指定命令：`"$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py backend.tests.unit.test_patient_record_sourceqa_isolation backend.tests.unit.test_patient_record_sourceqa_trial`，44 tests，OK。
- 相关回归：同一 runner 加 `backend.tests.unit.test_patient_record_sourceqa_fix2 backend.tests.unit.test_patient_record_sourceqa_fix4 backend.tests.unit.test_patient_record_facts_fix11`，43 tests，OK。合计 87 tests，0 failures，0 errors。
- 反例包括 5 个必需场景及额外的“阴性→阳性”、符号丢失、同句第二次无条件断言，均拒绝；正例包括无关限定语、表内等价、疑似原样、`EBER(-)` 和抗酸染色原样，均通过。继承列表行使用同一限定语检查，未通过的两行被拒绝。
- 离线 runner 拦截 socket、子进程、数据库连接和私有输入读取。测试日志中的连接池重试均被数据库拦截器拒绝，没有连入数据库。

六题发布正文、状态和逐类缺口见 `replay_comparison.md`，机器可读原始记录见 `before.json`、`after.json`。
