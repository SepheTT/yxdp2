# 报告输出契约（v0.3.10；兼容历史 S3）

最终只输出 encounter_ref/facts/issues/ledger/gaps 五字段 JSON，不加外壳。

- encounter_ref 为宿主冻结的 encounter_id/version_id。
- facts 是对象数组，每项 fact_id/dimension/record_refs；只引用实际交付原文 source_ref，可选 subrange:{start,end}。原文、页码、质量及字面字段由宿主补齐；raw_fields/assertion 提供时仍按原文字面核对。
- issues 为 problem/trigger/reasoning/fact_ids/basis_refs/recommendation，按数组顺序编号 I1 起。正文使用 {fact:ID}/{basis:source_ref}；basis_refs 只用本次实际交付的短原文回执。临床问题以本次交付病历事实为基础；缺指南依据仍保留并公开依据未核实，需药师确认，算式和事实 ID 写在 reasoning，算术需药师复核。
- ledger 逐维度行为 entry_id/dimensions；药级 verdict/reason 可省略，由宿主汇总。旧格式为 entry_id/verdict/reason/dimensions；verdict 为 no_concern / issue:Ix / partial_checked / not_checked / not_applicable。有结论的医嘱/出院带药 drug entry_id 各一行；遗漏药行由宿主补全部未查；未交付项目由宿主补未检查，不缩小完整清单。
- dimensions 使用 indication/dose/frequency/duration/route/solvent/duplication/interaction/contraindication/antimicrobial 十个键，每项 verdict 为 checked / issue:Ix / not_applicable / not_checked，reason 非空；缺依据的 not_checked 可附 basis_not_found（缺失资料类型）。各维度独立，缺儿童剂量依据只影响剂量；其余适用维度继续检查。药级由宿主汇总：问题优先；所有适用维度已查无问题为 no_concern；部分已查、部分未查为 partial_checked；没有任何已查结论为 not_checked。遗漏维度由宿主补未查，不能静默当已查。全药 not_applicable 不填 dimensions，仍必填固定 category_code 和非空 reason，不计已查/未查。历史 0.3.5 无 dimensions 的台账继续按旧语义读取，不补造历史检查结论。
- gaps 为 code/fact_ids，code 为 record_evidence_missing/basis_not_found/coverage_incomplete/recognition_uncertain。宿主将每个维度的 basis_not_found 汇总到公开 gaps，附 entry_id/name/dimension/basis_type/detail；缺体重只标事实缺口。模型不自行添加这些宿主字段。
- 途径/频次按 route_raw/frequency_raw 原文检查；system_normalization 仅说明系统词库是否收录或能否标准化，不证明病历数据缺失。宿主 unknown/ambiguous 不算每日量的规则不变。

本版本宿主按药检索，模型不请求工具或补充主题，直接交最终五字段报告。

本包保持未发布。离线合同只证明来源/形状/台账接线；临床提示全部待药师审核，真实同版本试跑与管理员事实核对仍未做。

## 出院带药记录完整性（事实问题）

当条目 order_type 为“出院带药”或 discharge，或 source_role 为 discharge_medication，且本次交付的该出院条目 dose 或 frequency 为空/缺失时，每条药品报告一个问题。不得用住院医嘱或其他时期用药的剂量、频次填补出院字段；不猜测院外用法。

- 问题点：出院带药用法用量记录缺失。
- 触发条件：通过 {fact:ID} 引用该出院带药事实及实际交付的出院原文，指出剂量和/或频次未记载。不能从导航字段缺失声称整份病历均无记载；原文未交付或不足以核实缺失时保留事实缺口，不能编造引用。
- 推理链路：该出院带药记录只有药名，缺少剂量和/或频次，无法核对患者居家用药方案；若还记录了其他用法字段，照实说明，不声称仅有药名。
- 建议动作：请医生补全出院医嘱的剂量、频次、途径。

这是病历记录完整性提示，不是药物剂量不合理的临床判断；无需指南依据，basis_refs=[]，病历事实为证据，不为这条问题检索指南或添加 basis_not_found 缺口。fact_ids 列出实际引用的出院事实，ledger 对应条目标 issue:Ix，不得因缺剂量/频次标 not_checked。本规则不替代其他适用的用药检查；其余尚未完成的检查在该行 reason 中说明。


## 0.3.7 模型输入/输出简化

宿主按不同药名逐个检索说明书／指南，不再要求先输出检索主题。按药公平交付剂量依据小节（用法用量/儿童用药与英文对应节），再分配可选小节与检索片段；不设说明书片段条数硬限，输入预算不足时按句界截断、标记并公开未完整交付清单。

逐维度行只需 entry_id/dimensions（仅有结论的键），药级 verdict/reason 由宿主汇总。省略的药行或维度补 not_checked／模型未判断；明确事实缺口或依据缺口仍写 not_checked/原因/basis_not_found。整药不适用保持原 category_code 和 reason 合同。

facts 可仅含 fact_id，或留空由宿主按 issues.fact_ids 补入实际交付目录中的事实，再通过原文 gate。没有原文绑定的导航条目不是事实。显式 record_refs 若写错，宿主在实际交付原文内重新定位并回填真实出处；未知/未交付事实仅移除依赖它的问题。旧完整事实格式保持兼容。

## 0.3.9 规则精简

模型输出格式为生成建议，格式小错由宿主修复并记 path/rule/action，不让整份报告失败。缺 reason 自动补“模型未说明”；编号由宿主重排并重映射台账。台账单维度未知枚举或引用已移除问题时仅该维度未查；其他已查维度保留。

证据红线仍由原回执 gate 核验冻结就诊/版本/解析身份、权限、内容哈希、可引用资格和实际模型交付。错 ref/错范围可通过实际交付事实绑定或空白、换行、Unicode 拼写归一后定位；数字/单位/否定不改写、不用相似度猜出处。无法定位的事实及依赖它的问题单项移除并公开缺口。缺指南问题保留并显示“依据未核实，需药师确认”（not_found/unverified），无效依据引用移除而问题保留；其他结论不降级。出院记录完整性提示以真实原文核实缺失为依据，不要求指南。

未识别词或数值的词法扫描只标未核实分析，不能证明临床错误，保留待药师核对；不得将模型分析升级为宿主确定性事实。无报告内容、就诊身份冲突和权限失败仍需具体修复提示或终止，不伪造报告。

说明书优先交付用法用量/儿童用药，附 doc_id、page_no、section_name、剂型与 section_complete；只引用实际交付 source_ref，不把已绑定或匹配视作已阅读。漏 verdict 的整药溶媒/载体行由宿主结合分类或明确 reason 补 not_applicable，附分类原因；不得把治疗药猜成不适用。

## 0.3.10 输入优先级与剂型回退

用法用量/儿童用药原文与必需病历事实同级，优先于诊断、操作、化验的可选扩展、原文页与主题检索占用既有输入预算。宿主在实际小节取得后按药分配，不为未找到说明书的药预留空额度；同一真实回执下的小节片段去重，但不同小节保留。

首选剂型/途径一致的说明书无法提供所需小节时，宿主可补同核心药名其他剂型的用法用量/儿童用药，片段标 formulation_mismatch，交付包按文档集中提供 label_applicability 提示（来自 applicability_note，避免每片重复占位）。按 mg/kg 儿童剂量可参考，但须核对适应证、年龄与单位，并在维度理由中说明；剂型相关途径、浓度、溶媒与配制等不适用。无可验证阅读顺序的文档仍拒绝拼接，只记单药原因，不整稿失败或伪造证据。
