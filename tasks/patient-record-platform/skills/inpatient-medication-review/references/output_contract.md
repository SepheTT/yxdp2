# 报告输出契约（v0.3.4；复用当前 S3）

最终只输出 encounter_ref/facts/issues/ledger/gaps 五字段 JSON，不加外壳。

- encounter_ref 为宿主冻结的 encounter_id/version_id。
- facts 是对象数组，每项 fact_id/dimension/record_refs；只引用实际交付原文 source_ref，可选 subrange:{start,end}。原文、页码、质量及字面字段由宿主补齐；raw_fields/assertion 提供时仍按原文字面核对。
- issues 为 problem/trigger/reasoning/fact_ids/basis_refs/recommendation，按数组顺序编号 I1 起。正文使用 {fact:ID}/{basis:source_ref}；basis_refs 只用本次实际交付的短原文回执。没依据写未核实，算式和事实 ID 写在 reasoning，算术需药师复核。
- ledger 为 entry_id/verdict/reason，实际交付的医嘱/出院带药 drug entry_id 恰好一行。verdict 为 no_concern / issue:Ix / not_checked / not_applicable。not_applicable 额外必填 category_code，仅 solvent_or_carrier/basic_infusion/contrast_agent/topical_disinfectant，reason 为1–100字非空理由；不计已查/未查，单列不适用。no_concern 必须完成所有适用项，至少适应证、剂量、频次/疗程、途径/溶媒；范围外或未细看写 not_checked。未交付项目由宿主补未检查，不缩小完整清单。
- gaps 为 code/fact_ids，code 为 record_evidence_missing/basis_not_found/coverage_incomplete/recognition_uncertain。

第一轮候选可附有限补充请求，运行内部 envelope 为 {draft_report:<报告>,supplement_requests:[{tool:工具名,args:{}}]}；不改变公开报告顶层。

本包保持未发布。离线合同只证明来源/形状/台账接线；临床提示全部待药师审核，真实同版本试跑与管理员事实核对仍未做。

## 出院带药记录完整性（事实问题）

当条目 order_type 为“出院带药”或 discharge，或 source_role 为 discharge_medication，且本次交付的该出院条目 dose 或 frequency 为空/缺失时，每条药品报告一个问题。不得用住院医嘱或其他时期用药的剂量、频次填补出院字段；不猜测院外用法。

- 问题点：出院带药用法用量记录缺失。
- 触发条件：通过 {fact:ID} 引用该出院带药事实及实际交付的出院原文，指出剂量和/或频次未记载。不能从导航字段缺失声称整份病历均无记载；原文未交付或不足以核实缺失时保留事实缺口，不能编造引用。
- 推理链路：该出院带药记录只有药名，缺少剂量和/或频次，无法核对患者居家用药方案；若还记录了其他用法字段，照实说明，不声称仅有药名。
- 建议动作：请医生补全出院医嘱的剂量、频次、途径。

这是病历记录完整性提示，不是药物剂量不合理的临床判断；无需指南依据，basis_refs=[]，病历事实为证据，不为这条问题检索指南或添加 basis_not_found 缺口。fact_ids 列出实际引用的出院事实，ledger 对应条目标 issue:Ix，不得因缺剂量/频次标 not_checked。本规则不替代其他适用的用药检查；其余尚未完成的检查在该行 reason 中说明。
