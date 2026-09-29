已实现按段落块继承引用，并离线重新发布 24 题。**Q18“全部子项发布”仍未完成**：原始答案第一组有 8 个诊断子项写在该组唯一引用之前，按“只继承上方引用、无引用块必须拒绝”的规则不能放行。

- **块继承**：有有效引用的行开启块；无自带引用的后续行使用上方最近的有效引用。单个空行不断块，连续两个空行或 Markdown 标题断块；自带引用的行使用自己的引用。每行独立核对原文、数值、单位、限定语和“未找到”表述，失败只拒绝该行。
- **空白字段**：列表或编号项中的“停止：原文未显示”“停止时间：空白”等字段改写为 `—`；整句表达“未找到/未显示”仍按缺失规则拒绝。

24 题正文非空行合计 **157→219**。主要变化为 Q03 **6→12**、Q08 **2→10**、Q09 **1→4**、Q11 **4→23**、Q18 **5→30**；其余逐题行数、各类缺口计数，以及 Q03/Q08/Q11/Q18 正文前 10 行短摘录见[回放报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/fix5/REPORT.md)。无引用缺口合计 **160→107**，引号不符 **11→6**，缺失表述 **13→7**；限定语缺口 **6→7**，其中 Q09 的加粗格式误伤消除后，另一个限定语问题得以显现。

Q11 的 **19/19 项**已发布；Q03 的 **11 条编号医嘱**已发布。Q08 的 **9 个费用类别发布 8 个**：治疗类行含引用原文没有的“其中”，属逐字核对的真拦截。Q18 的 **37 个诊断子项出现位置发布 29 个**；未发布的首组 8 行是引用位置造成的误伤，但不满足当前放行规则。Q15、Q16、Q22 仍有表格单元格内引用造成的结构性缺口；Q21 的限定语检查未过，后续无引用项也不能借此放行。各题判断已列在报告中。

离线回归 **75/75 通过**，覆盖错误药名、数值、结论、限定语和无引用块反例。未读取私有金标或运行金标评分；已确认 24 个输出可由 `prescore.answer_facts()` 读取。原始记录及重新发布的完整结果均留在仓库外。

[republish.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-trial/republish.py) 用法：

```bash
PYTHONPATH=backend "$PRP_PY" tasks/patient-record-platform/evidence/p2-sourceqa-trial/republish.py \
  --output-dir /Users/ryan/.yxdp2/prp-sourceqa-replays/fix5-republished
```

**需要你决定 Q18 的冲突规则**：继续坚持只向下继承，则首组 8 行保持拒绝；若要求 37 个位置全部发布，则须明确允许列表末尾引用向上覆盖该组。