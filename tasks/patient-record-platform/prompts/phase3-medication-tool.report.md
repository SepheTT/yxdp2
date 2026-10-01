本轮 option A 已实现并复评分，结论仍 **NOT READY**。当前结果以 [RESULTS.md](../evaluation/medication/RESULTS.md) 顶部为准，下面保留上一轮报告。

- 通用途径/剂型/末尾注记/相对频次规则和医嘱结构依据已补齐；schema=3在条目、coverage、limitations中统一声明麻醉/叙述reference_only及“仅供参考，可能不全”。所有非空输入保留有效决定，不靠读页标记冒充处理。
- 相同评分器复评旧输出：样例1医嘱召回14/21→20/21，字段201/220→219/220，分类14/14→20/21；样例4仍9/9、69/69。样例5医嘱8/10→8/10，字段100/105→99/105；出院仍2/3、10/17。旧计分修正单独说明，不能算作抽取改善。
- 样例1严格药名字形分歧待Claude裁决；样例5混合括号退回待判定并使原继承丢失，明确报告退化，不看到保留样例失败后调规则。样例 5 已被看过一次，非严格保留。
- 原23个硬门事件逐项还原；旧静默11项中4项有输入补待判定原文决策，7项为金标原名在冻结转录中缺失，召回失败仍保留。新验收硬门三例均0/0/0，全来源参考诊断未警告关键错仍0/2/9，未称修复。
- 83项测试全部通过、0跳过，git diff --check通过。旧版131行及42粗线行全部有决定；4分类/8原因变化均有通用规则解释，无临床用法/剂量值变化。
- 详细产物位于仓库外r3-order-scope：after-report.json、before-rescored-current.json、hard-gate-items.md、review-changes.md、old-regression/regression.md、tests.log，首轮样例5和首轮规则hash单独保留；所有gold与snapshot hash不变。
- 本轮没有连接数据库、调用模型、提交、修改其他worktree或接线API/skill。未完成数值验收、原页人工复核、样例5剩余缺口及退化修复。

---

已补齐计算层、返回契约和只读服务，并完成三例验收；结论是 **NOT READY**。三份原件 SHA256 均与主库匹配，金标和快照冻结后未改值。

以下均为分子/分母；`0/0` 不算通过，计费不设召回阈值。

| 样例 | 来源 | 药品召回 | 字段准确 | 分类精确 | 可定位 |
|---|---|---:|---:|---:|---:|
| 1 | 医嘱 | 14/21 | 178/220 | 14/14 | 140/140 |
| 1 | 麻醉 | 8/10 | 64/90 | 8/9 | 73/73 |
| 1 | 叙述 | 0/6 | 8/40 | 0/1 | 16/16 |
| 1 | 出院 | 0/0 | 0/0 | 0/0 | 0/0 |
| 1 | 计费 | — | 19/19 | 19/19 | 19/19 |
| 4 | 医嘱 | **9/9** | 69/69 | 9/9 | 69/69 |
| 4 | 麻醉 | 9/14 | 58/120 | 9/11 | 72/72 |
| 4 | 叙述 | 2/3 | 7/16 | 2/3 | 12/12 |
| 4 | 出院 | 0/0 | 0/0 | 0/0 | 0/0 |
| 4 | 计费 | — | 11/11 | 11/11 | 11/11 |
| 5 | 医嘱 | 8/10 | 96/105 | 8/9 | 81/81 |
| 5 | 麻醉 | N/A | N/A | N/A | N/A |
| 5 | 叙述 | 11/27 | 44/127 | 11/12 | 62/62 |
| 5 | 出院 | 2/3 | 10/17 | 2/2 | 12/12 |
| 5 | 计费 | — | 10/10 | 9/10 | 10/10 |

计费标签匹配分别为 **19/28、11/17、9/13**；计费误入医嘱、数量冒充剂量均为 **0**。

失败主要是医嘱途径/频次解析不足、麻醉原名漏识别和剂量串歧义、叙述漏项及院前/计划范围误判。硬门结果：

| 样例 | 静默丢项 | 未警告关键字段错 | 跨组污染 |
|---|---:|---:|---:|
| 1 | 2 | 0 | 0 |
| 4 | 0 | 2 | 0 |
| 5 | 9 | 10 | 0 |

全部来源保持 `partial`；样例5麻醉经全页原图筛查确认为 N/A。新增金标仍待 Claude、用户复核。

原页复核的范围修正：

- 样例1：补列计费 p37–43、出院 p11；p34 是目录未收录的物理空白页。
- 样例4：p78 为术前访视、p79 为术后随访；**p80 是心电图**，麻醉范围不能写成 p78–80。p76 为计划评估。
- 样例5：出院 p14–15 正确，p15 明确三药继续用药、无剂量；全43页无麻醉记录。
- 三例医嘱页及其余指定专项页范围均已对原图核实。

标注日志、原图和详细失败全部在仓库外：[样例1日志](/Users/ryan/.yxdp2/prp-phase3-gold/s1/tool-acceptance/labelling-log.md)、[样例4日志](/Users/ryan/.yxdp2/prp-phase3-gold/s4/tool-acceptance/labelling-log.md)、[样例5日志](/Users/ryan/.yxdp2/prp-phase3-gold/s5/tool-acceptance/labelling-log.md)。同目录有 JSON 逐项日志；[总评分报告](/Users/ryan/.yxdp2/prp-phase3-gold/tool-acceptance-report.json)包含全部分歧。

修改了8个文件：

- [计算层](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/app/services/patient_record_medication_projection.py)、[契约](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/app/services/patient_record_medication_contract.py)、[服务层](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/app/services/patient_record_medication_service.py)
- [新增测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/tests/unit/test_patient_record_medication_service.py)
- [评分器](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/score_medication.py)、[回归脚本](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/regress_medication.py)
- [协议](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/PROTOCOL.md)、[结果记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/RESULTS.md)

确认 `app` 来自本 worktree 后，从 `backend/` 执行 **74项测试，全部通过**。三例只读服务实跑与冻结计算条目一致。旧版131行、42条粗线行均有决定，相较已提交原型，分类和决定原因变化均为 **0**。`git diff --check` 通过。

未注册 API 或共享工具，未改 `patient_record_tools.py`，未调用模型、写数据库、重启服务、提交或触碰其他 worktree；未完成新增金标人工复核或临床合理性验收。