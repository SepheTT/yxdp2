# 报告输出契约（用户指定 v0.3）

只输出 JSON 对象本身。机器可读形状见 output_contract.schema.json。不得增加示例名、result、data 等外壳。

| 字段 | 约束 |
|---|---|
| encounter_ref | 宿主绑定的 encounter_id/version_id；不能自行选择其他版本 |
| facts | 去重事实 ID 数组，来自本次原文实际交付；不抄写原文、字段或页码 |
| issues | problem/trigger/reasoning/fact_ids/basis_refs/recommendation；数组序号从 I1 起作为问题编号 |
| ledger | 每药品条目一行 medication_fact_id/conclusion/reason；未见可疑须说明实际完成检查项 |
| gaps | code/fact_ids；未取得事实可用空数组，不能编造 ID |

issues 正文的患者事实使用 `{fact:ID}`，知识依据使用 `{basis:source_ref}`。每项 basis_refs 只能有 source_ref，必须是本次 search_skill_kb 实际返回的来源。缺依据时用空数组并写“依据未核实”。算术写明公式、事实 ID 与模型计算属性；不得自报系统已核实计算结果。

ledger.conclusion 只能是“未见可疑”“见问题 Ix”“未检查（原因）”。未见可疑要求实际完成所有适用项（至少适应证、剂量、频次/疗程、途径/溶媒）；范围外或未细看写未检查，reason 说明原因。跨事实引用、问题编号存在性和药品覆盖还需宿主/后续验收，JSON Schema 本身不证明。

**已确认的平台差异：** main 561d89b7f 的 patient_record_result_contract.py 只接受 encounter_ref/facts/issues/gaps 四个字段；facts 是含原文字面 assertion/raw_fields/record_refs 的对象数组，不是 ID 数组，且没有 ledger。该 owner 也没有在此路径将 ID-only facts 补齐的实现。本包按用户此次明确要求保存，不能称为已兼容 S3，保持未发布；6a 不运行、不修改宿主。该差异必须在 6b 前解决。
