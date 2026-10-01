已实现并重评分，**样例4数值门槛 READY，无新增误判药品**。金标、快照和词表未修改。

| 指标 | 修改前 | 修改后 |
|---|---:|---:|
| 样例4药品召回 | 7/9，77.78% | 9/9，100% |
| 药品分类精确率 | 7/7，100% | 9/9，100% |
| 字段准确率／覆盖／出处定位 | 各69/69 | 各69/69 |
| 三分类正确行数 | 56/59 | 59/59 |
| 非空行有决定 | 59/59 | 59/59 |
| 旧版药品／非药／待判定 | 44／52／35 | 52／52／27 |
| 旧版行保留／粗线行保留 | 131/131、42/42 | 不变 |

串组、静默丢行、关键字段错误无提示均为0。

样例4全部分类变化如下，行号为物理行：

| 位置 | 医嘱 | 变化及原因 |
|---|---|---|
| p61 行12 | 拟定于…全身麻醉下行颈淋巴结切除术 | 待判定→非药；`surgery_arrangement` |
| p61 行22 | 葡萄糖氯化钠钾注射液 200 ml iv drip | 待判定→药品；满足三条件 |
| p61 行23 | 葡萄糖氯化钠钾注射液 200 ml iv drip | 待判定→药品；满足三条件 |

旧版全部8条分类变化，也是新增语法药品清单，**逐条待Claude核对原页**：

| 位置 | 完整解析名称 | 剂量及途径 |
|---|---|---|
| p64 行15 | 注射用矛头蝮蛇血凝酶(巴曲亭) | 1 u，im，术前30min |
| p64 行23 | 葡萄糖氯化钠钾注射液 | 400 ml，iv drip |
| p64 行25 | 注射用矛头蝮蛇血凝酶(巴曲亭) | 1 u，iv drip |
| p65 行10 | 葡萄糖氯化钠钾注射液 | 400 ml，iv drip |
| p65 行12 | 注射用矛头蝮蛇血凝酶(巴曲亭) | 1 u，iv drip |
| p65 行20 | 葡萄糖氯化钠钾注射液 | 400 ml，iv drip |
| p65 行22 | 注射用矛头蝮蛇血凝酶(巴曲亭) | 1 u，iv drip |
| p66 行27 | 注射用水 | 1 ml，皮下注射 |

以上全部为**待判定→药品**，依据 `order_grammar`；保留 `catalog_unmatched`，`canonical_name/drug_code=null`。旧版无金标，不声明准确率通过。

另有3条字段变化：p64行24、p65行11和21，经既有括号共享规则，途径由null变为iv drip；分类不变，双行出处保留。完整前后决定、原因和字段见[仓库外逐行报告](/Users/ryan/.yxdp2/prp-phase3-gold/r2-order-grammar/classification-changes.md)。

本轮修改5个文件：

- [投影模块](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/app/services/patient_record_medication_projection.py)
- [单元测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/backend/tests/unit/test_patient_record_medication_projection.py)
- [规则与计分协议](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/PROTOCOL.md)
- [结果统计](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/evaluation/medication/RESULTS.md)
- [交付报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/prompts/phase3-medication-prototype.report.md)

**49项测试全部通过**，含两份真实快照；缺夹具分支47项通过、2项跳过。本轮未连接数据库、调用模型、提交或触碰其他worktree。

**整体验收 NOT READY**：待旧版新增药品及共享用法原页复核、用户抽查。