# Source QA fix5 离线重新发布

输入：仓库外 Q01–Q24-r1.json；输出：仓库外 fix5-republished。只执行 publication()，不访问模型、数据库或服务。
统计口径：正文非空行；缺口按 kind 计数，缺省 kind 记为 other。报告仅保留每行最多 60 字短摘录。

## 24 题对比

| 题 | 正文行 前→后 | 缺口 前→后 |
|---|---:|---|
| Q01 | 5→5 | {'uncited_text': 1} → {'uncited_text': 1} |
| Q02 | 5→5 | {'qualifier_loss': 4, 'uncited_text': 5} → {'qualifier_loss': 4, 'uncited_text': 5} |
| Q03 | 6→12 | {'other': 1, 'retrieval_absence': 6, 'uncited_text': 1} → {'other': 1, 'uncited_text': 1} |
| Q04 | 6→6 | {} → {} |
| Q05 | 4→4 | {'qualifier_loss': 1, 'uncited_text': 2} → {'qualifier_loss': 1, 'uncited_text': 2} |
| Q06 | 8→8 | {'other': 1, 'uncited_text': 1} → {'other': 1, 'uncited_text': 1} |
| Q07 | 2→2 | {'other': 1, 'quote_mismatch': 2, 'uncited_text': 3} → {'other': 1, 'quote_mismatch': 2, 'uncited_text': 3} |
| Q08 | 2→10 | {'other': 1, 'uncited_text': 10} → {'uncited_text': 2} |
| Q09 | 1→4 | {'quote_mismatch': 5, 'uncited_text': 4} → {'qualifier_loss': 1, 'uncited_text': 4} |
| Q10 | 7→8 | {'other': 1, 'retrieval_absence': 5, 'uncited_text': 5} → {'other': 1, 'retrieval_absence': 5, 'uncited_text': 4} |
| Q11 | 4→23 | {'uncited_text': 20} → {'uncited_text': 1} |
| Q12 | 4→4 | {'other': 1, 'uncited_text': 3} → {'other': 1, 'uncited_text': 3} |
| Q13 | 1→1 | {'other': 1, 'uncited_text': 1} → {'other': 1, 'uncited_text': 1} |
| Q14 | 6→6 | {'other': 1, 'quote_mismatch': 1, 'retrieval_absence': 1, 'uncited_text': 4} → {'other': 1, 'quote_mismatch': 1, 'retrieval_absence': 1, 'uncited_text': 4} |
| Q15 | 7→7 | {'other': 2, 'quote_mismatch': 1, 'uncited_text': 11} → {'other': 1, 'quote_mismatch': 1, 'uncited_text': 11} |
| Q16 | 3→3 | {'uncited_text': 4} → {'uncited_text': 4} |
| Q17 | 2→2 | {'other': 1, 'uncited_text': 1} → {'uncited_text': 1} |
| Q18 | 5→30 | {'other': 3, 'quote_mismatch': 1, 'uncited_text': 42} → {'other': 1, 'quote_mismatch': 1, 'uncited_text': 17} |
| Q19 | 31→31 | {'uncited_text': 3} → {'uncited_text': 3} |
| Q20 | 13→13 | {'other': 1, 'uncited_text': 4} → {'other': 1, 'uncited_text': 4} |
| Q21 | 2→2 | {'other': 1, 'qualifier_loss': 1, 'uncited_text': 5} → {'qualifier_loss': 1, 'uncited_text': 5} |
| Q22 | 18→18 | {'uncited_text': 22} → {'uncited_text': 22} |
| Q23 | 6→6 | {'quote_mismatch': 1, 'retrieval_absence': 1, 'uncited_text': 3} → {'quote_mismatch': 1, 'retrieval_absence': 1, 'uncited_text': 3} |
| Q24 | 9→9 | {'other': 1, 'uncited_text': 5} → {'other': 1, 'uncited_text': 5} |

合计：正文 157→219 行；缺口 {'uncited_text': 160, 'qualifier_loss': 6, 'other': 17, 'retrieval_absence': 13, 'quote_mismatch': 11} → {'uncited_text': 107, 'qualifier_loss': 7, 'other': 11, 'quote_mismatch': 6, 'retrieval_absence': 7}。

## 四题发布正文前 10 行

### Q03

- 按病案首页手术日期 2026-02-26 [S4]
- 1. 2026-02-26 08:35 肠胃散 2 g 外用 qd；停止：2026-02-26 11:15 [S2]
- 2. 2026-02-26 08:35 酪酸梭菌活菌散剂（宝乐安） 500 mg po bid；停止：2026-02-2
- 3. 2026-02-26 11:15 介入科术后护理常规；停止时间：— [S2]
- 4. 2026-02-26 11:15 心电监护；停止：2026-02-26 13:15 [S2]
- 5. 2026-02-26 11:15 脉氧监测；停止：2026-02-26 13:15 [S2]
- 6. 2026-02-26 11:15 吸氧prn；停止：2026-02-26 13:15 [S2]
- 7. 2026-02-26 11:15 Ⅰ级护理；停止时间：— [S2]
- 8. 2026-02-26 11:15 4小时后流质饮食；停止时间：— [S2]
- 9. 2026-02-26 11:15 5%葡萄糖注射液 50 ml ┓；注射用甲泼尼龙琥珀酸钠（国采） 8 mg ┛；

### Q08

- 根据病案首页第2页[S1]
- 1. 综合医疗服务类：一般医疗服务费0；护理费10；其他费用0。
- 2. 诊断类：病理诊断费0；实验室诊断费404.40；影像学诊断费3170；临床诊断项目费62。
- 4. 康复类：康复费0。
- 5. 西药类：西药费2963.76。
- 6. 中药类：中成药费56.04；中草药费0。
- 7. 血液和血液制品类：血费0；白蛋白类制品费0；球蛋白类制品费0；凝血因子类制品费0。
- 8. 耗材类：检查用一次性医用材料费0；治疗用一次性医用材料费19.77；手术用一次性医用材料费48。
- 9. 其他类：其他费1748.64。
- 另有两项显示为“--”：一般治疗操作费、中医治疗费[S1]。若只统计非零金额，分项为：护理费10、实验室诊断费404.4

### Q11

- 根据本次已读的病理检查报告单[S1]
- **免疫组化（2026-02521-3）**[S1]
- - CD3：T细胞+
- - CD20：B细胞+
- - S100：少量+
- - CK：少量+
- - CD68：组织细胞+
- - CD163：组织细胞+
- - Langerin：少量+
- - CD123：+

### Q18

- 5. 右上肢静脉血栓形成 [S1]。
- 1. 颅内出血恢复期
- （1）意识障碍
- （2）四肢瘫痪
- （3）认知障碍
- （4）言语障碍
- 2. 动静脉瘘切除术后
- 3. 脑积水
- 4. 脑电图异常
- 5. 右上肢静脉血栓形成 [S4]。

## 剩余拒绝的原因与判断

- Q03：11 条编号医嘱全部发布，字段级停止时间空白已写成 `—`；残余 1 个无引用缺口来自首句引用后的未引用尾句。
- Q08：9 个费用类别发布 8 个。治疗类行带原文没有的“其中”二字，逐字核对拒绝，属于真拦截；首句引用后的尾句没有自己的引用，属于排版误伤，仍不能按本规则发布。
- Q11：16 项免疫组化、1 项原位杂交、2 项特殊染色共 19 项全部发布；残余 1 个首句无引用尾段。
- Q18：37 个编号诊断出现位置发布 29 个。第一组的前 8 行在该组末行 `[S1]` 之前，按“只继承上方”无法发布，是引用位置造成的误伤，但不满足放行条件；其余 3 组诊断子项已发布。其余缺口为无引用标题/引导语、引号原文不符及缺失表述。
- Q02、Q07、Q12、Q14：无引用引导语或小标题不发布；含限定语丢失、引号摘录不符、整句“未读到/未找到”的内容继续拦截。这些是对应逐行安全门禁，不能据缺口数推定其医学真伪。
- Q09：引号内 Markdown 加粗标记造成的 5 个误伤已消除；仍有无引用引导语及 1 个对象限定语检查未过，继续拦截。
- Q15、Q16、Q22：模型将引用放在表格单元格内，表头无引用，发布器按行/引用片段处理，表格仍有结构性误伤；没有整行可核对的引用时不补发。这属于与本次向下块继承不同的表格引用问题。
- Q20、Q24：无引用章节标题和整句“未见/未提供”说明继续拦截；属于引用不足及缺失事实门禁。
- Q21：影像所见的显式引用段触发对象限定语丢失，后续无引用诊断项因此没有有效上方引用块；这是门禁连续作用，不能绕过限定语后补发。
- Q01、Q04–Q06、Q10、Q13、Q17、Q19、Q23：无新的大段继承丢失；残余缺口沿用逐行原文、引用、限定语或缺失规则。

## 验证

Q11 回放断言 19 个项目逐项存在；Q18 回放断言 29 个合法锚定的编号出现位置及全部 10 个不同诊断名。错误药名、数值、结论、限定语和无锚点行均有反例测试。
未运行金标评分：`~/.yxdp2/prp-phase2-gold/` 禁止读取。仅验证 24 个产物均可由 `prescore.answer_facts()` 读取。
