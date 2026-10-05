# L7 规则必要性审查与精简（0.3.8）

日期：2026-10-05。worktree：`yxdp2-wt-l7rules`；分支：`fix/l7-rule-review`；基点及当前 HEAD：`6576b24d60da38e8264263ce0c63c8ad70181d44`（origin/main，含 #658 / 0.3.7）。未提交、推送、合并；未调用真实模型；真实运行交 Claude。

## 结论与唯一完成条件

原链路把“模型没按宿主形状复述材料”当成“整份临床结论不可用”：单项 facts/issues 拒绝 → 整份重新生成 → 可能退回检索主题、改变其他已形成结论 → 耗尽输入/尝试预算 → 严格 salvage 又无法处理只有 record_evidence_missing 的事实，最后整份失败。规则彼此放大，是本次要消除的根因。

本次目标是：**在 L7 当前按药检索路径中，能定位到实际交付原文、具有真实依据的单项不因展示或其他单项错误被连带重写/删除；无法核实的单项公开留缺口；来源边界保持；分支全量 0 failures / 0 errors。** 不是自动认证医学推理正确，也不是把保存成功当作完成点评。

措施是复用旧回执核验，把“形状修复、局部来源失败、真正的宿主身份错误”分开处理。没有新增模型调用、服务、全局策略、平台协议、数据库修改或前端改动。

## 协议、主轨与库存现场核对

- 已读 `00_READ_FIRST_FOR_CODER_CLAUDE.md`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 及其能力来源索引。用户本次已明确要求实施此范围的精简和升级；没有新增 runtime/接线范围，因此不另设重复确认流程。
- 输入：固定 encounter/version 的病历材料和可选 focus_scope；输出：既有 patient_record_report、逐药台账、公开缺口。临床判断全部 pending_pharmacist_review；宿主只确定来源、实际交付、字面事实和覆盖情况。无确定性临床硬判资格。
- 主轨复用 `deep_agent` / `tool_runtime_v1`，`check_one_record v1 / medication_review`，`material_plan.medication_kb_lookup=true`。实际 owner：`schemas/skills.py:RuntimeAdapter`、`material_blocks/templates.py:TEMPLATES/normalize_material_config`、`material_blocks/runtime.py:run_record_agent`、`deep_agent_tool_runtime_service.py` 的 patient_report 保存路径。后者直接使用材料 runtime 产生的 patient_report，未另作一次丢失交付集合的重验。
- 技能包：复用 `tasks/patient-record-platform/skills/inpatient-medication-review/` 的五字段报告、药品清单、原文回执和出院缺失规则，升级 0.3.8，不新建 skill。只读 DB 按 24 个 run_id 核对到 3 个现有 draft 技能资产；不导入、不改这些现场资产。代码中的 `inpatient_medication_record` 是住院药历 Artifact 蓝图，不是本次用药检查入口，不切换到它。
- 产品/method/capability 导航 owner 已现场核对：`skill_normalizer/product_registry_v1.py`、`registry.py`、`capability_catalog.py`、`publish_gate.py`。本次没有产品创建/发布/绑定变化；不把这些目录或声明当作 API 已启动的证明。API 创建/发布 smoke 为 N/A（不在授权范围），临床 preset 为 N/A（非 clinical_case 轨）。
- KB：复用包的 kb-bindings 和实际按药查找，实际资料是否返回/交付以 delivery/registry 为准。未检索或未交付部分仍公开缺口；未扩建知识库或修改 rule_assets。没有声称“已绑定 ⇒ 全文已读取”。

## 真实运行统计口径

数据源：`.codex-out/l7-run-ids.txt` 的 24 次运行。本机 `general_runs.trace_json.agent_trace.steps`、`llm_call_audit` 使用 PostgreSQL `default_transaction_read_only=on` 查询。只输出运行 ID、计数、规则名、路径/状态；没有保存或打印患者正文、模型答复、密钥或环境文件。

草稿统计只数 `material_draft_check.rejections`，避免把同一稿的末次 `patient_record_result_contract` 再数一遍。这里的“次数”是**拒绝条目数**，可能同一事实先有 source 错误再有 missing，可能同一问题重复 4 轮；不是不同临床错误数。末次审计、材料缺口另列。

24 次运行实际 71 个审计调用、71 个 distinct logical_call_id；12 次运行出现草稿拒绝、合计 28 个失败草稿。按历史“两步主题+报告”基线 48 次，额外有 23 次调用；不把这些全归因于一种规则。

| 轮次 | 调用数 | 失败草稿数 | 有拒绝的运行数 | 最终 general_run failed |
|---|---:|---:|---:|---:|
| l7x | 15 | 4 | 2 | 0 |
| l7y | 17 | 6 | 3 | 0 |
| l7z | 14 | 2 | 2 | 0 |
| l7d36 | 25 | 16 | 5 | 2 |

末次 contract：22 success、2 failed，但分析完成度只有 13 partial、9 not_completed；2 failed 未设置 completion。**没有一次能凭保存状态宣称临床检查完成。** 末次 salvage：l7x s1-r2 删除 1 个问题，l7y s5-r1 删除 3 个问题。

| 草稿拒绝规则 | 条目次数 | 运行数 |
| `issue_fact_not_verified` | 53 | 8 |
| `PATIENT_RECORD_SOURCE_INVALID` | 8 | 2 |
| `record_evidence_missing` | 25 | 4 |
| `issue_invalid_placeholder_or_text` | 6 | 2 |
| `topics_after_lookup` | 2 | 2 |
| `ref_not_delivered_to_model` | 8 | 3 |
| `ledger_shape_invalid` | 3 | 1 |
| `json_parse_error` | 1 | 1 |

`gaps_shape_invalid`、`gap_shape_invalid`、`report_shape_invalid` 在指定 24 次草稿中均为 0；不能把用户列举的其他天运行混入本集合。当前 gaps 项已是宿主归一，不再有 gaps 项严格 gate；`gaps` 顶层非数组仍曾被 report_arrays_required 连带限制，本次 L7 也归一。

末次审计还记录 `issue_not_found` 8 条、`dimension_basis_gap_requires_not_checked` 2 条、`issue_blocked` 9 条，分布在 9 个台账行；这些不是草稿拒绝条目，历史 draft 不保存 ledger_errors，不能推算其所有中间发生次数。末次 contract 拒绝另有 record_evidence_missing 3 条及 issue_fact_not_verified 6 条，均属于两次最终失败。

## 逐规则必要性与处理范围

下面的 0 指“可观测的 24 次草稿拒绝中为 0”，不表示平台历史从未触发。医疗内容例子均为抽象示例，不引用患者资料。没有更简单的现成覆盖时明确说明；几何/展示不再决定全报告命运。

| 规则/子规则（owner） | 防的真实风险及例子 | 实测次数 | 旧结果 | 更简单手段及 0.3.8 结果 |
|---|---|---:|---|---|
| JSON 严格解析、duplicate_json_key；字符串没有闭合、缺逗号、外层不是对象（report_json / validate_report） | 结构不可解析无法知道哪段是哪条结论；同名 verdict 两种值可能隐去风险。Markdown/外壳本身没有医学风险 | parse 1；duplicate 0；另 1 稿语法自动修复过 | 整份重写，无法修复则无结论 | L7 提取完整 JSON、去外层说明/单报告数组、局部重复字段冲突置空后归一，不任意选临床值；旧缺逗号/引号修复继续复用。真正截断或根本没有报告内容才请求实际报告，不凭空补结论 |
| report_shape_invalid：额外字段、外壳、缺顶层字段 | 展示字段不该冒充 verified/approved；少 ledger 可能漏查 | 0 | 清空 facts/issues/gaps/ledger，整份失败/重写 | 只保留宿主字段，补空数组；忽略模型审批等额外字段；ledger 按宿主清单补未查。只提示路径 |
| encounter_ref_mismatch、运行授权/冻结版本/文档/解析身份改变 | 把 A 就诊内容写入 B 报告；解析已换版但仍用旧来源 | 0 | 整份失败/停止 | 没有可替代的安全映射；宿主身份及权限硬边界保留。缺 encounter_ref 可用宿主值补齐；显式身份冲突不能静默覆盖 |
| report_arrays_required：facts/issues/gaps/ledger 类型错误 | 字段不能遍历；但单对象代替单元素数组不影响医学意思 | 0 | 整份重写 | 单对象/字符串适用时包数组，空值补空数组；坏项局部处理 |
| fact_shape_invalid：必填键、额外键、fact_id 英文标识/重复、dimension 枚举、raw_fields 键名/值、assertion 类型、record_refs 数组 | 缺身份无法绑定；同名 fact 对应不同来源会让问题指向错记录。dimension 拼写或 extra 并不使事实错误 | 0 | 整份清空/重写 | 从实际交付目录补已知事实；维度缺失/未知用 other，错误字段忽略，格式不合规 ID 宿主编号并映射引用；同 ID 不同内容不猜，只有受影响事实/问题留缺口 |
| invalid_record_ref、invalid_subrange、receipt_shape_invalid；wrong offset、模型重复抄写原文不完全一致 | 错字符范围可能选了别条医嘱；一行号写错并非内容错误 | 0（ref_not_delivered_to_model 另见下） | fact blocked，整份失败；salvage 部分原因无法接住 | 先在实际交付材料中按已有事实绑定/真实原文定位，空白、换行、Unicode 拼写归一；回填宿主范围/完整原文。未知位置不可猜；仅该项失败 |
| PATIENT_RECORD_SOURCE_INVALID / ref_not_delivered / ref_not_delivered_to_model | 引了其他运行或只在导航/库中存在、没给模型的原文；可能编造医嘱 | 8 / 0 / 8 | fact blocked + missing，整稿重写；部分最后删除，部分整份失败 | 回执 ID 不是内容正确性的替代品：错 ID 可重新定位，但只扫描本次真正交付 ranges，经旧回执验证后补真实 source_ref。无内容/无实际交付仅删除相关事实及依赖问题 |
| locator_or_quality_missing、candidate_not_citable；frozen_identity_mismatch、frozen_document_mismatch | 上百页病历无法回查；搜索摘要误充原文；错文档/版本 | 各 0 | fact blocked，整稿失败 | page/link/来源身份由宿主回执补，拒绝模型伪造；真实回执也无法提供出处时只该项不作事实证据。权限/宿主身份冲突仍全报告硬失败 |
| valid_subset / resolve_excerpt：returned/user/run/qa identity、content_hash、原文引用元数据、exact range、missing_receipt_or_excerpt、receipt_identity_hash_or_eligibility、incorrect_explicit_range、excerpt_not_literal、ambiguous_excerpt、resolved_range_invalid | 10mg 引成 100mg、否认过敏引成有过敏、伪造摘要或篡改回执 | 各 0 的可观测独立拒绝 | fact blocked，整份重写；严格字面可误伤换行/错区间 | 本次不改宿主回执真实性 validator；模型定位字段可重新生成，宿主记录哈希/权限/实际交付不改。每条最终 fact 都重新走旧 gate。只做拼写归一，不做数值、单位尺度或否定推断 |
| record_evidence_missing；supplement_role_mixed_fact | 没有原文的“事实”；参考指南被当患者补充资料 | missing 25；mixed 0 | 整份重写；缺引用但没有 foreign 错误时旧 salvage 拒绝处理 | 已交付 fact ID 可补 record_refs；至少有真实可定位来源且支持 supplied 字段时无效多余 ref 不拖累该事实。仍无法定位的事实及其依赖问题删除，其他保留 |
| raw_fields / assertion 字面真实性；patient_record_model_text_unverified | 模型抄错剂量/日期却称宿主确定事实 | 拒绝 0；末次 warnings 0 | 原本就只提示，宿主重写 assertion/raw_fields | 保留已有更简单手段：已核实原文是宿主事实，模型提供字面不符只标未核实，不拿模型字符串覆盖事实。用于重新定位的断言必须能匹配，否则不用于绑定 |
| issue_shape_invalid：四正文、fact_ids/basis_refs、额外字段、issue_id 与数组序号不一致、fact_ids 重复/类型 | 漏关联事实/依据；其他字段、序号不是医学风险 | 0 | 清空全部，整份重写 | 自由正文保留，缺 trigger/建议补宿主提示；补、去重 ID 列表，已交付的占位引用可补事实；宿主编号和重映射 ledger。没有问题正文不能造问题，只该项略过 |
| issue_fact_not_verified、facts_required_for_issues | 事实无原文却报告禁忌、超量；单元号写错也会被同样拦住 | 53 / 0 | 全稿重写，反复后有时删除单项，有时整份失败 | 对事实做来源修复后再核验；若确实未核实，只删除该问题。查得到真实原文的其他问题保留 |
| issue_invalid_placeholder_or_text：空正文、未知/空格占位、普通花括号、未闭合占位 | 引用显示不了；未知 fact 引用可能代表未交付内容。但标点不等于医学错误 | 6 | 问题正文清空，全稿重写 | 占位空白、括号作宿主展示归一，实质正文保留；已知事实可补 ID。未知事实仍受 issue_fact_not_verified 限制；普通 braces 不构成门禁 |
| invalid_basis_ref、skill_kb_not_bound、basis_not_returned_this_run、basis_not_delivered_to_model | 从记忆编指南/引用未交付尾部，或引用其他运行资料 | 各 0 | 带 model_delivery 时全稿失败；salvage 删除该问题 | 原 registry 身份/通道/实际 content 共通前缀验证继续使用；source_ref 字符串/多余展示字段归一；确实未交付依据仅移除该问题 |
| 无临床依据但 claims=[]（本次明确收紧到正确性，而不是形状） | 对照推荐剂量但未查任何说明书/指南，药师不能复核依据 | 旧未作为拒绝记录，不能记 0 次发生 | 原 gate 可标 not_found 但留下问题 | 本次临床问题必须至少有本次交付并验证的真实 basis。只有该问题未完成。既有出院记录完整性提示以真实病历缺失为依据，无需指南；不新增通用语义分类器 |
| prose 数字/日期/药名/等级词法检查、unreferenced_mentions | 提醒分析可能引入未核实内容，例如计算结果或替代药。词法不认识一个数/药并不证明临床结论错误 | 没有草稿拒绝；仅可作 advisory，未对患者正文二次统计 | partial + 正文标【未核实】，不失败 | 沿用提示，禁止变成医学正确性白名单/硬 gate；模型分析永远待药师核对，不能升级为宿主确定性事实 |
| supplement_ref_invalid/not_delivered/cross_run/role_mismatch/not_frozen/hash_changed/range_not_delivered、患者附件/参考附件分离、附件冻结身份及页哈希 | 把参考附件当患者、附件换文件后仍引用旧内容 | 各 0（此批无可观测拒绝） | 局部证据原因可导致全稿重写；宿主附件身份变更会停止运行 | 本次不改附件或文件基础设施。来源核验失败仅局部事实/问题移除；宿主授权/文件冻结失败仍停止。参考附件不得成为病历事实；不把旧原文定位算法绕用到附件 |
| gaps：code enum、fact_ids 列表/已知成员、extra | 模型把缺口文字当成新增事实或覆盖证明 | 当前 items 无拒绝；历史名称在这 24 次均 0 | 当前 item 已归一；顶层类型仍全稿失败 | 复用归一；未知 code→coverage_incomplete，去无效 ID，extra 不做医学证据。不设置字数/数量门禁；只提示 |
| ledger_shape_invalid；required_field_missing/string_required/nonempty_string_required/additional_field_forbidden/object_required/unknown_dimension | 台账不好遍历；额外列或没 reason 不证明其他临床结论错误 | 整体 3；历史未保存精细诊断，不能分拆 | 清空整稿、模型重写；0.3.7 更具体但仍重写 | 复用具体 path/rule，新增 action：host_normalize / not_checked。缺 reason 补“模型未说明”，未知维度忽略，坏对象只略过该行，已知维度保留，无新增模型调用 |
| unknown_entry_id、duplicate_entry_id；交付 envelope run/encounter/version/parse 约束 | 把未交付/重复条目当完整清单；model 自称已查所有药 | 末次可观测 0；中间 ledger_errors 未记录 | 未知行丢弃/对应药整行未查、coverage partial | 清单由宿主交付包确定，不能扩充模型 entry。相同重复行去重，冲突重复行只该药未查；其他药不受影响。宿主清单身份验证保留 |
| not_applicable_category_invalid/reason_required/category_code_not_applicable_only/whole_drug_exemption_with_dimensions | 把真药标成全药不适用以掩盖未查；维度与全药豁免混写 | 末次可观测 0 | 对应药整行降级，100 字 reason 超长已是软截断 | 不适用只有既有类别可声称；类别与 dimensions 展示冲突由宿主去冗余并汇总；坏豁免仅该药未查。原 reason 超长截断+标注不使整行失败 |
| invalid_verdict/dimension_verdict_invalid、partial_checked_dimensions_required/no_concern_reason_required | 未知结论误记已查；只有部分维度却称全药安全 | 末次可观测 0；中间枚举未持久化 | 降整个药行；enum diagnostics 还要求全稿重写 | 未知维度枚举仅该维度 not_checked；缺 reason 不撤销可识别结论，只补提示。汇总由宿主，不认可模型自报全药完成；0.3.5 无维度旧结果仍按旧约定可读 |
| issue_not_found / issue_blocked / dimension_basis_gap_requires_not_checked | 台账引用删掉的问题；缺依据却标已查 | 末次 8 / 9 / 2；9 行 | 常连同无关维度整行未查；blocked 引起整稿重写 | 问题移除后宿主重新编号；依赖该问题/缺该依据的维度未查，其他维度已查状态保留 |
| 漏药行/漏维度、ledger_not_applicable、ledger_incomplete、宿主 expected/delivered/pending 与 coverage/analysis_completion | 仅检查 2 个药却隐去第 3 个；上百页资料未齐却称全部完成 | incomplete 只作最终覆盖；ledger_not_applicable 拒绝 0 | 漏项公开；可能整药部分；模式冲突整稿失败 | 当前 L7 使用 medication_entries，不进入 not_applicable ledger 模式。复用 expected 清单补未查，维度汇总保持；无模型断言可替代真实覆盖 |
| topics_after_lookup 两次后停止 | 已有指南却反复只给检索主题，根本没有报告内容；需防预算全部花在循环上 | 2 条 / 2 运行；未观察到第二次 guard 触发 | 第一次具体纠正；第二次停止，旧失败稿可能只能 salvage | 当前 L7 已按药查好直接报告；修复过可用稿即返回，后续主题无机会抹掉有效稿。只剩“尚无报告”的具体纠正及既有资源边界，不把主题列表判成临床错误 |
| model_format_failed/no_valid_judgement、传输失败/5xx/timeout、response_format 4xx fallback | 没返回有效内容/网络失败不代表用药合理；schema 功能不支持不应死循环 | 可观测最终 budget 原因均 0 | 保留有效稿或无结论报告，格式错误可再问；非特定 4xx 仍终止 | 保留既有具体纠正/不支持 schema 的受控 fallback；只有实际不可解析报告才需模型再产出，不因可修的结构消耗 retry |
| 运行资源边界（RunBudget） | 工具循环或反复重写耗尽预算；网络资源失败不能无界等待 | cumulative_input_cap 1；outer_attempt_cap 4；其余最终原因 0 | 停止模型/工具，保留可用稿，否则 no_judgement/salvage；可能报失败 | 不扩大平台资源策略。本次去掉有报告后的形状/证据整稿重试，L7 一个可解析答复即宿主处理返回；预算用于运行/传输，不作为医学质量门禁，剩余未查公开 |

### 最后保存路径和非 L7 门禁的边界

还核对了 `deep_agent_tool_runtime_service.py` 的最后收口：patient_report_bound 跳过普通 Agent 工具循环、KB text citation/Evidence Token 文件收口和普通 Artifact 路径，直接保存材料 runtime 的报告与 audit。`general_task_service.py:_validate_general_authoring_result_contract` 对 patient_record_report_active 直接返回；`_output_for_storage` 对该报告不做普通输出 32000 字符截断。这些普通 JSON/Artifact/ECL 门禁不能冒充本次 L7 的拒绝来源，不需要修改。

全运行仍会调用 `launch_contract_service.py:finalize_runtime_completion`：显式 v3 的配置/validator 不可用、空 text 或缺合格 Artifact 可以把运行 failed；防的是“有交付契约却没实际交付”，不能用报告形状替代这个条件。legacy/missing 手动运行维持兼容，不因此拒绝。24 个 trace 没有该 gate 的失败事件，completion_contract 元数据也没有独立记录，不能据此宣称完成资格验证通过。此 gate 是执行/交付配置边界，不改成本/Artifact/治理；更简单手段是保持已授权结果 surface 的既有契约，不在 L7 新设文件或输出门禁。

### 资源和软限制逐项说明

`max_prompt_tokens` / `max_total_prompt_tokens` 是运行输入与累计预算，不是输出字数质量门禁；旧累积输入 cap 的一次失败正来自多轮重写。本次不改阈值而消掉多余重写。实际 input 超限采用 `select_materials` 裁剪材料、保留实际 ranges 和 pending/required gaps，不能再引用被裁掉的原文。

`max_outer_model_attempts` / `max_model_attempts_total` / `max_qa_model_attempts`、`max_run_seconds` / `stop_supplement_seconds`、`max_prefetch_seconds` / `max_prefetch_responses` / `max_prepared_chars` 保留为已有运行保护，避免一次调用/预取无限阻塞或耗用内存；不是声称“超过即结论错”。它们不让已通过单项被作废，剩余材料或未形成结论公开为缺口。此次不把成本/基础设施政策混入正确性改造。

模型 supplement round/call、QA/KB query caps 在本次 L7 的 no-tools 按药检索路径不决定药名检索个数；沿用宿主按完整清单检索。每药相关段落的二段上限、KB 输入预算、单句无法容纳等保留 existing fair delivery，公开 omitted/truncated/pending；不把未交付内容拿来做引文。本次没有观察到必须改检索策略的因果证据，因此不擅自扩查/改成本。

`report_json.repair` 旧的 200k 字符/32 parse/16 insertion 是歧义语法搜索 CPU 边界，完整可解析的大报告不受该长度限制。L7 新解析完整 JSON/外壳/字段冲突不使用此长度门禁；仅仍无法确定性解析的断裂语法才进入旧 bounded 修复，不能随意补被截断患者内容。没有新增结果字数、问题数、fact 数、reason 数量硬限制；台账 reason 原 100 字上限继续软截断+标记。附件数量与授权不是本次输出质量规则，未扩成附件改造。

### 材料缺口：降完成度，不降其他结论

仅统计 22 个带 material_coverage 的末次 success 审计，不能据此覆盖两个失败稿的全部中间材料信号。

| 材料 gap code | 条目数 / 运行数 | 风险 / 结果 |
|---|---|---|
| projection_partial / undetermined_medications | 22/22；22/22 | 清单投影不完整、未判定条目可能漏药；公开 pending，补未查，不否定已交付药结论 |
| record_evidence_missing（assembly） / source_locations_pending | 30/12；72/22 | 条目暂无可定位原文；不能升级成事实，有出处的其他条目保留 |
| original_label_absent | 18/16 | 取到页面但目标标签未见，不能据导航声称患者事实；局部缺口 |
| material_pending / first_input_budget | 88/22；12/6 | 材料未全交付；只限制引用实际交付部分，其他结论保留 |
| exact_procedure_time_unverified | 40/22 | 不能把不精确手术时间用于精确给药时机硬判；提示需复核 |
| reference_range_missing / field_not_found / required_fact_not_delivered | 114/22；6/6；40/10 | 阈值、基本字段或必需事实未齐；依赖该字段的检查未完成，非全药或全稿失败 |

## 每次拒绝：是否其实可用

**历史失败 draft 的原始正文没有保存在 material_draft_check 中；llm_call_audit 也没有 request/response 文本。** 末次 audit 的 blocked issue 正文已经清空，不能从后来的成功稿推断最初被挡的观点正确。不能证明的均写“需看原文”，不擅自断言是 ref 拼错、事实正确或判断错误。

每行是一稿；同一理由的多个路径均列出，数目即具体触发次数。只将规则名/路径组合压缩，不遗漏反复触发。topics 列表不是报告，这一点可从协议和 trace 判断；形状/解析失败通常可修，但没有原稿不能证明这一稿能无歧义修好。

| 运行 / round | 每次触发（reason → paths） | 可用性判断 | 当次/末次结果 |
| l7x s1-r1 / 2 | `issue_fact_not_verified` → `issues[3]`,`issues[4]`,`issues[5]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7x s1-r2 / 2 | `issue_fact_not_verified` → `issues[3]`,`issues[4]`（2） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 1；保存 success |
| l7x s1-r2 / 3 | `issue_fact_not_verified` → `issues[3]`（1） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 1；保存 success |
| l7x s1-r2 / 4 | `issue_fact_not_verified` → `issues[3]`（1） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 1；保存 success |
| l7y s1-r2 / 2 | `PATIENT_RECORD_SOURCE_INVALID` → `facts[9]`,`facts[10]`,`facts[11]`,`facts[12]`,`facts[13]`（5）；`record_evidence_missing` → `facts[9]`,`facts[10]`,`facts[11]`,`facts[12]`,`facts[13]`（5） | 需看原文：能证明引用不存在于该运行回执，不能证明该事实不存在于其他已交付原文；需看原文：该次没有通过核验的原文；不能把它等同临床结论错 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7y s5-r1 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`,`issues[5]`（4）；`issue_invalid_placeholder_or_text` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确；需看原文：展示或缺事实都可能；不能据此判整份不可用 | 要求整份纠正/重写；最后单项删除 3；保存 success |
| l7y s5-r1 / 3 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 3；保存 success |
| l7y s5-r1 / 4 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 3；保存 success |
| l7y s5-r1 / 5 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后单项删除 3；保存 success |
| l7y s5-r2 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7z s5-r1 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7z s5-r2 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7d36 s1-r2 / 2 | `topics_after_lookup` → `report`（1） | 可判：该次只给检索主题，尚无可用报告；不是临床内容被证伪 | 具体提示进入报告步骤；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7d36 s1-r2 / 3 | `ref_not_delivered_to_model` → `facts[1]`,`facts[8]`（2）；`record_evidence_missing` → `facts[1]`,`facts[8]`（2） | 需看原文：原请求范围未实际交付，可能只是范围太大或 ref 写错；需看原文：该次没有通过核验的原文；不能把它等同临床结论错 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7d36 s1-r2 / 4 | `PATIENT_RECORD_SOURCE_INVALID` → `facts[6]`,`facts[7]`,`facts[8]`（3）；`record_evidence_missing` → `facts[6]`,`facts[7]`,`facts[8]`（3） | 需看原文：能证明引用不存在于该运行回执，不能证明该事实不存在于其他已交付原文；需看原文：该次没有通过核验的原文；不能把它等同临床结论错 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7d36 s4-r1 / 2 | `topics_after_lookup` → `report`（1） | 可判：该次只给检索主题，尚无可用报告；不是临床内容被证伪 | 具体提示进入报告步骤；预算后无检查结论报告（保存 success） |
| l7d36 s4-r1 / 3 | `ledger_shape_invalid` → `report`（1） | 形状不证明结论错；需看原文及具体字段才能判可修程度 | 要求整份纠正/重写；预算后无检查结论报告（保存 success） |
| l7d36 s4-r1 / 4 | `ledger_shape_invalid` → `report`（1） | 形状不证明结论错；需看原文及具体字段才能判可修程度 | 要求整份纠正/重写；预算后无检查结论报告（保存 success） |
| l7d36 s4-r1 / 5 | `ledger_shape_invalid` → `report`（1） | 形状不证明结论错；需看原文及具体字段才能判可修程度 | 要求整份纠正/重写；预算后无检查结论报告（保存 success） |
| l7d36 s4-r2 / 2 | `json_parse_error` → `report`（1） | 语法错误不能判断观点；需看原文才能判是否可无歧义自动修复 | 要求整份纠正/重写；后续稿/末次保存 success，不能证明初稿结论被保留 |
| l7d36 s5-r1 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3）；`issue_invalid_placeholder_or_text` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确；需看原文：展示或缺事实都可能；不能据此判整份不可用 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r1 / 3 | `record_evidence_missing` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：该次没有通过核验的原文；不能把它等同临床结论错；需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r1 / 4 | `ref_not_delivered_to_model` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`record_evidence_missing` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：原请求范围未实际交付，可能只是范围太大或 ref 写错；需看原文：该次没有通过核验的原文；不能把它等同临床结论错；需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r1 / 5 | `record_evidence_missing` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：该次没有通过核验的原文；不能把它等同临床结论错；需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r2 / 2 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r2 / 3 | `record_evidence_missing` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：该次没有通过核验的原文；不能把它等同临床结论错；需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r2 / 4 | `ref_not_delivered_to_model` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`record_evidence_missing` → `facts[1]`,`facts[2]`,`facts[3]`（3）；`issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：原请求范围未实际交付，可能只是范围太大或 ref 写错；需看原文：该次没有通过核验的原文；不能把它等同临床结论错；需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |
| l7d36 s5-r2 / 5 | `issue_fact_not_verified` → `issues[0]`,`issues[1]`,`issues[2]`（3） | 需看原文：缺引用、编号误写和实质未交付均可能，单凭路径不能判临床正确 | 要求整份纠正/重写；最后整份 failed |

无草稿拒绝的 12 次：l7x s4-r1/r2、s5-r1/r2；l7y s1-r1、s4-r1/r2；l7z s1-r1/r2、s4-r1/r2；l7d36 s1-r1。零拒绝也不代表已完整检查或药学正确。

运行 ID 的完整映射保存于原 `.codex-out/l7-run-ids.txt`；去患者内容的逐步证据 `.codex-out/l7-rule-audit.safe.json`。本报告不带正文附件。

## 实施内容、为什么这样做

1. `patient_record_result_contract.py:validate_report` 添加内部 `local_review` 入口，复用原 gate；默认不改其他病历/Chat/PPI 契约。`material_blocks/runtime.py` 只在已有 `medication_kb_lookup` 路径启用，和当前 L7 接线一致；不是新增用户可自行绕过 gate 的工具参数。
2. `material_blocks/l7_report.py` 做确定性形状归一、编号/引用展示修复、实际交付原文重新定位；每条最终 fact/basis 再走旧 gate。定位只访问当前 delivery 的 ranges，不扫描整库“找类似内容”，不调用模型，不按 nearest ID 或模糊相似度造出处。已知实际交付 fact_id 也是宿主定位凭证；若同时提供原文/字面字段，则需能支持它，不能把明显相反的断言强行绑定。
3. 证据不合格 facts/issues 局部移除；宿主重排 issues，重映射 ledger。对应问题的维度 not_checked，其他维度保留；总完成度 partial/not_completed，公开 removed_issue_count/removed_fact_count/coverage gap。shape diagnostics 保留 path/rule，增加 action；local_rejections 保留原具体理由。本次没有把 reason 名丢成笼统“格式错误”。
4. 临床问题无实际交付 basis 时仅该项未完成；旧出院记录缺失提示复用实际药品条目及原文验证，不要求指南，不把导航字段空值独立当成整份病历未记载。词法 prose 扫描仍为提示，不新建医学词/数字硬门禁。
5. 可处理报告直接返回宿主结果，停止“台账语义诊断/单项证据错误 → 完整稿重写”的循环；真正没有报告、传输失败或宿主身份冲突仍走既有具体纠正/运行保护。其他 material_plan 历史/QA 轨默认行为保留；0.3.5 无 dimensions 结果可读。
6. 包升 0.3.8；同步 SKILL、output_contract、schema 的生成建议及宿主行为说明；更新两处版本合同测试、旧二次重写测试预期，新增单项安全回归。仍未发布或导入现场资产。

## 验证与前后对照

### 可证明的离线历史部分

读取 l7d36 两次 s5 failed 末次 audit 中的事实关联及实际 model delivery 范围、当前存储的原文回执，全部留在进程内；用只读快照 mock 掉 live context/receipt DB 调用，再执行旧 gate / 新 L7 wrapper。blocked issue 原正文已被清空，故换为**仅带既有 fact_ids 的合成占位正文**；原指南 claims 也已不在失败审计中。这是关联/局部失效回放，不是原始临床答复重演；不能证明这些被删问题原本正确，不能计算真实模型可用性改善率。

| 保存的末次关联 | 旧 gate | 新 L7 wrapper | 保留的已核实事实 | 单项处理 |
|---|---|---|---:|---|
| l7d36 s5-r1 | failed；facts[1..3] missing + issues[0..2] 未核实 | success，公开缺口 | 1 → 1 | 3 个无法定位事实和 3 个依赖问题删除 |
| l7d36 s5-r2 | failed；issues[0..2] 未核实 | success，公开缺口 | 12 → 12 | 3 个依赖问题删除，已有事实保留 |

脚本 `.codex-out/l7-replay.py`；结果 `.codex-out/l7-replay.safe.json` 仅有计数/规则/路径。读取生产快照用独立 read-only 连接，在测试 guard 初始化前打开；所有 gate 验证调用 mock 掉生产 DB 上下文，不写 production。历史 ledger_shape_invalid 和最初问题正文未保存，无法做原稿精确前后重放，必须由 Claude 实测 0.3.8。

### 合成安全/正确性测试

覆盖：外壳/extra/单对象/缺 reason、可见 ID 错 ref/错区间、未知 ID 但原文换行可定位、错误药名/数字/否定不能重新定位、数据库有回执但未实际交付不能引用、篡改哈希/不可引用/跨文档不能通过、单项删除和编号重映射、临床 basis 缺失/未返回只影响单项、出院缺失无需指南、prose 不作为词法医学裁判、非法 label 宿主修复、多余坏 ref 不拖累可定位事实、JSON extra prose/重复字段冲突只影响字段、其他轨原 gate 回归及包 hashes。

新 L7 合成格式/证据处理均断言一次报告模型调用完成，既有 runtime 测试包含对历史严格轨的反例；真实模型次数/延迟及药师正确率不在本次宣称范围。

### 最终执行记录

- 最终分支全量：**12,203 tests，0 failures，0 errors，114 skips，395.248s**。日志 `.codex-out/l7-full-suite-final.log` 的 unittest 汇总为 `OK (skipped=114)`；日志中的模拟异常/ERROR 是负例输出，不是 unittest failure。
- 最终定向：123 tests，0 failures / 0 errors；日志 `.codex-out/l7-final-focused.log`。包版本的另一处合同断言随后同步 0.3.8，并在最终全量中通过。
- skip 的既有条件已核对：未开启显式 PG/Docker opt-in、已退役的 Python Chat/Skill 编辑接口、未编译 Node projector、缺库外真实病历/历史录制/外部模型 capture pack、宿主 OS ps lstart 不可用以及 ECL FK ready-version 夹具条件；不把这些 skip 当通过，不调用真实模型去补齐。补查 skip 来源的安全摘要 `.codex-out/l7-skip-audit.safe.json`、`.codex-out/l7-skip-audit-extra.safe.json`；动态环境条件独立复查结果不假装等于全量顺序下逐条分类。
- 0.3.8 包：`portable_method_package_contract.compute_package_hash`、`build_checksums_manifest`、`validate_checksums_manifest` 复算一致；6 个被列入 checksums 的文件有效。package_hash：`sha256:e1fab883a910340ca426469b934855847d61cf6bda370356b1994b37c39516f4`。该包是既有 deep_agent_bundle，不将这些校验冒充临床 clinical_method_bundle 的全套发布验证。
- `git diff --check` 通过；未改前端，不要求/不宣称 tsc；没有导出 main 副本、没有 npm install、没有改主 worktree 或模型配置。

最终全量在本 worktree 的 backend/ 内执行：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TMPDIR=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7rules/.codex-out/tmp \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/l7_rule_review_20261005_test \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-l7rules/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py'
```

`ALLOW_UNSAFE_REPO_STORAGE` 仅用于明确的一次性模拟测试存储：测试 harness 的 tempfile 随 TMPDIR 放进本任务 .codex-out，避免临时文件到仓库外；没有患者上传/生产存储或配置改变。专用库由本任务创建；已在结束前 drop，`.codex-out/pycache` 与本任务 `.codex-out/tmp` 已删除。保留报告和去患者内容的计数/路径证据。

## 风险、Now / Later / Not needed

- **Now（已完成）**：现有 L7 当前轨的宿主修复及局部失效，实际交付证据边界、精细路径诊断、0.3.8 包哈希、离线可复现部分和本分支全量验证。
- **Later（Claude）**：用同三样本真实 0.3.8 运行，核对 retained issues 是否定位到原文、指南是否真支持结论，以及 partial/not_completed 是否减少；对每个未核实分析做药师判断。报告可保存不等于医学结论正确。不要先开新一轮大 benchmark 或更改模型/部署。
- **Not needed**：给格式/编号加新门禁、为了缺一个维度把全药未查、先把事实空 ref 推成整份失败再多轮“抢救”、给 prose 做硬医学词法白名单、新服务/平台协议、改变 MiniMax 或其他模型配置、扩改 PPI、前端和 Artifact、重建主目录/main 基线。
- 重新定位是字符/Unicode 归一及宿主已交付 fact 绑定，**不做语义猜测**。无可定位文本又无已交付事实 ID 的引用仍只该项未完成。原文存在不证明临床推理正确；缺正文的历史稿不能事后认证。
- 临床 basis 这里只证明真实交付来源，不自动证明指南适用于该患者或医学解释合理；source_verified 不是 clinical approval。模型自由推理继续待药师审核，词法未核实提示显式保留。把其升级为医学确定性判定需要独立需求与验证，当前不做。
- 0.3.8 生产/runtime 行为只限已有按药检索路径；其他病历/QA 轨严格契约没有一起泛化。包未导入、现场 3 个 draft 资产未改，也没有宣布上线/真实试跑通过。

READY
