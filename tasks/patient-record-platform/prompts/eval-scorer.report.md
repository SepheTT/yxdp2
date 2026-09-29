已完成纯标准库、无模型调用的 [评分脚本](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/score_m4.py) 和 [单测](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_eval_score_m4.py)，并生成了[当前暂定报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evaluation/report-m4.md)、逐样例不一致清单及一致抽样。

**对齐算法：**只评冻结核对页中已有候选答案的页面，系统事实按第一个来源页筛选。同页、同维度内，关键字段先做 NFKC 及去空白后的精确配对，再做名称相互包含配对；按输入顺序稳定贪心，且一对一。包含配对会留下标记。

**指标定义：**召回率为已配对的可辨认标准答案数／可辨认标准答案总数；字段准确率为已配对条目中相同字段数／双方都有值的字段数。`needs_review` 仍参与计分并另行统计。判定文件会修正标准答案后重新对齐、重算；未判定差异按候选答案暂计，不能视为人工确认。

**歧义处理：**双方都缺少同一关键字段时才允许继续按其余键配对；单边缺值列为字段不一致，但不进入字段准确率分母。费用优先比较双方都有的金额，否则比较双方都有的数量。长文本以规范化后“最长连续公共片段／较短文本长度 ≥80%”判一致。`both_wrong` 未提供修正答案时单列待修正，暂不计分。

测试：8 项离线单测通过。用户指定的 `python -m unittest backend.tests.unit.test_eval_score_m4 -v` 在测试包初始化时因沙箱禁止绑定本地 Redis 测试端口而失败；改用 `unittest discover` 运行同一文件，8/8 通过。当前报告仅覆盖 s1 **24/49**、s2 **15/17**、s3 **13/42** 页；候选仍在并行生成，需重跑脚本更新。**尚未完成 Claude 判定和用户抽查，不能宣布验收通过。**