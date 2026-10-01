两条裁决已落实，三例自动门槛均 **PASS**。金标全量复核状态仍为 pending，整体验收仍 **NOT READY**。

| 样例／来源 | 原始召回 前→后 | 原始字段准确 前→后 | 门槛召回 前→后 | 门槛字段准确 前→后 | 门槛 |
|---|---|---|---|---|---|
| 1 医嘱 | 21/21→21/21 | 220/220→220/220 | 21/21→21/21 | 220/220→220/220 | PASS→PASS |
| 1 出院药 | 0/0→0/0 | 0/0→0/0 | 0/0→0/0 | 0/0→0/0 | PASS→PASS |
| 4 医嘱 | 9/9→9/9 | 69/69→69/69 | 9/9→9/9 | 69/69→69/69 | PASS→PASS |
| 4 出院药 | 0/0→0/0 | 0/0→0/0 | 0/0→0/0 | 0/0→0/0 | PASS→PASS |
| 5 医嘱 | 9/10→9/10 | 103/105→105/105 | 9/9→9/9 | 92/94→94/94 | FAIL→PASS |
| 5 出院药 | 3/3→3/3 | 15/18→18/18 | 3/3→3/3 | 15/18→18/18 | FAIL→PASS |

0/0 表示无正例，仅检查无误入。样例5目录缺口仍为待判定，不计原始召回命中。

全部变化：

- **金标**：p15三药仅补 `order_type=discharge`，写入 [裁决记录](/Users/ryan/.yxdp2/prp-phase3-gold/s5/tool-acceptance/gold.adjudications.json)；冻结文件仅更新对应 hash。
- **继承**：样例5 p26 row28恢复 `route=iv drip`、`frequency=qd`，保留双页出处，条目及继承字段来源增加 `inherited_from_unresolved_member`。
- **警告与覆盖**：上述条目移除组歧义及缺字段警告；p27 row2仅移除组歧义，目录缺口保留。两张表的 `unresolved_groups` 各由1变0。
- **其他**：projection版本6→7，派生身份同步更新；新增4项单测并更新协议、结果和报告。样例1/4及旧版无实质变化。[完整逐字段清单](/Users/ryan/.yxdp2/prp-phase3-gold/r6-claude-adjudications/review-changes.md)。

**测试：100项通过，0跳过**；旧版131/131行、42/42粗线行有决定，临床值及出处变化0、未解释变化0；`git diff --check`通过。

数据均在仓库外；未连接数据库、调用模型、提交或触碰其他 worktree。[完整报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-m1/tasks/patient-record-platform/prompts/phase3-medication-tool-r5.report.md)。