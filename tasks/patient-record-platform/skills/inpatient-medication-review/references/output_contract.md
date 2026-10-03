# 报告输出契约（v0.3.1；复用当前 S3）

最终只输出 encounter_ref/facts/issues/ledger/gaps 五字段 JSON，不加外壳。

- encounter_ref 为宿主冻结的 encounter_id/version_id。
- facts 是对象数组，每项 fact_id/dimension/record_refs；只引用实际交付原文 source_ref，可选 subrange:{start,end}。原文、页码、质量及字面字段由宿主补齐；raw_fields/assertion 提供时仍按原文字面核对。
- issues 为 problem/trigger/reasoning/fact_ids/basis_refs/recommendation，按数组顺序编号 I1 起。正文使用 {fact:ID}/{basis:source_ref}；basis_refs 只用本次实际交付的短原文回执。没依据写未核实，算式和事实 ID 写在 reasoning，算术需药师复核。
- ledger 为 entry_id/verdict/reason，实际交付的医嘱/出院带药 drug entry_id 恰好一行。verdict 为 no_concern / issue:Ix / not_checked。no_concern 必须完成所有适用项，至少适应证、剂量、频次/疗程、途径/溶媒；范围外或未细看写 not_checked。未交付项目由宿主补未检查，不缩小完整清单。
- gaps 为 code/fact_ids，code 为 record_evidence_missing/basis_not_found/coverage_incomplete/recognition_uncertain。

第一轮候选可附有限补充请求，运行内部 envelope 为 {draft_report:<报告>,supplement_requests:[{tool:工具名,args:{}}]}；不改变公开报告顶层。

本包保持未发布。离线合同只证明来源/形状/台账接线；临床提示全部待药师审核，真实同版本试跑与管理员事实核对仍未做。
