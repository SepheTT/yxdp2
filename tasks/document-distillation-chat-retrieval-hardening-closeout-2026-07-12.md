# Document Distillation Chat Retrieval Acceptance

- Phase: `all`
- Go qualified: `false`
- Status pass: `29 / 30`
- Strict pass: `29 / 30`
- Approved: `6 / 6`
- Gap recall: `18 / 18`
- Direct locator: `18 / 18`
- Negatives: `5 / 6`
- Knowledge mutated: `false`
- Persistent artifacts mutated: `false`
- Holdout: discipline-based engineering holdout, not blind evaluation

## Not-Go Reason

Holdout case `25` remained a cross-topic false positive. The tumor-chemotherapy dose question matched an anti-seizure recommendation through the generic action terms `方案 / 剂量 / 调整` while the topic terms `肿瘤 / 化疗` were absent. The frozen holdout policy forbids changing weights, floors, term rules, or ranking formulae after this measurement, so the result remains honestly `not_go_qualified` despite the improvement from `11/30` to `29/30` strict passes.

## Verification

- Backend: `78 passed`
- Frontend workbench: `5 passed`
- Frontend scope: `2 passed`
- TypeScript: passed
- Production build: passed
- Knowledge mutated: `false`
- Persistent artifact hashes changed: `false`

| # | Expected | Actual | Item | Locator | Strict | Question |
|---:|---|---|---|---|---|---|
| 1 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 苯妥英钠过量时需要关注哪些心脏风险？ |
| 2 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 苯妥英钠用药期间需要做什么心脏监测？ |
| 3 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 开始使用抗癫痫药前应如何评估心血管风险？ |
| 4 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 有多个心血管危险因素时，抗癫痫药应如何选择？ |
| 5 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 抗癫痫药治疗期间需要监测血压和心电图吗？ |
| 6 | covered_by_approved_knowledge | covered_by_approved_knowledge | yes | - | PASS | 使用抗癫痫药前需要向患者说明哪些心脏不良事件？ |
| 7 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 开始抗癫痫药治疗前如何评估神经精神不良反应风险？ |
| 8 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 怎样通过剂量和加量速度减少抗癫痫药的神经精神不良反应？ |
| 9 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 抗癫痫药治疗期间如何评估患者精神状态？ |
| 10 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 出现严重神经精神不良反应时应该怎样处理？ |
| 11 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 既往精神障碍史是否增加抗癫痫药相关精神不良事件风险？ |
| 12 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 多药治疗是否会增加认知缺陷或抑郁风险？ |
| 13 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 静脉使用抗癫痫药时注射速度会影响心血管不良反应吗？ |
| 14 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 老年患者服用苯妥英钠前需要做心电图和心脏超声吗？ |
| 15 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 如何减少抗癫痫药之间的相互作用和心律失常风险？ |
| 16 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 妊娠期使用抗癫痫药有哪些胎儿致畸风险？ |
| 17 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 育龄女性使用抗癫痫药前应如何评估致畸风险？ |
| 18 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 癫痫妊娠患者是否需要补充叶酸？ |
| 19 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 妊娠期服用抗癫痫药需要监测血药浓度吗？ |
| 20 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 妊娠期联合用药与单药治疗应该如何选择？ |
| 21 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 妊娠期应避免使用哪些抗癫痫药？ |
| 22 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 拉莫三嗪和左乙拉西坦在妊娠期是否相对安全？ |
| 23 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 丙戊酸剂量与胎儿畸形风险有什么关系？ |
| 24 | possible_distillation_gap | possible_distillation_gap | yes | direct | PASS | 妊娠女性如何根据癫痫控制情况调整抗癫痫药？ |
| 25 | not_found_in_document | possible_distillation_gap | no | direct | FAIL | 肿瘤化疗方案的剂量应该如何调整？ |
| 26 | not_found_in_document | not_found_in_document | yes | - | PASS | 高血压患者应该选择哪种降压治疗方案？ |
| 27 | not_found_in_document | not_found_in_document | yes | - | PASS | 糖尿病患者的胰岛素剂量如何计算？ |
| 28 | not_found_in_document | not_found_in_document | yes | - | PASS | 社区获得性肺炎应该使用什么抗生素？ |
| 29 | not_found_in_document | not_found_in_document | yes | - | PASS | 慢性肾病患者何时应该开始透析？ |
| 30 | not_found_in_document | not_found_in_document | yes | - | PASS | 这份指南是否推荐使用质子泵抑制剂？ |
