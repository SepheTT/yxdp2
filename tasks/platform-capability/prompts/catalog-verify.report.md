# 统一能力清单逐项核验

## 结论与冻结范围

核实为 **42 个静态条目、66 个精确绑定，全部 trial；本轮转正 0 项，42 项保留 trial**。已有成功运行，但没有一项具备已有机制要求的完整、精确绑定的真实验收和审批。不能把运行成功计数补成 `passed`，也不能降低已有规则来完成转正数量。

目标：逐项确认能否放心复用，在已有机制内登记充分证据；不足的明确交给 Claude 补验。完成条件：42/42 条目、66/66 绑定都有审计观察、契约/失败边界、限制和后续验证指针；不捏造真实验收；全量测试逐 test id 对比 main，新增失败 0。**本轮能完成盘点与契约验证，尚不能完成真实验收转正。**

工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog`，分支 `feat/capability-catalog-verify`；起点 HEAD 与当时 origin/main 同为 `dafd34344ec53abc00dda8b474a1de2b40c57aba`（含 #648）。仅新增/修改本任务文件，保留原先未跟踪 `.codex-out/`。

核验中共享 origin/main 前进至 `028d7f2f6492d53d5c9f47e6e52cb6c327341e91`（#649、#650）。当前分支仍在起点；没有 pull、merge、rebase、提交或推送。对两个冻结 main revision 都做干净 git archive 全量测试，最新对比结果见测试章节。#649 改了材料 assembly/runtime，不能用旧分支指纹冒充含修复版本验收。

这里的 42 是按当前原 owner 构建、admin、相关 feature 开启、`include_resources=False` 的**静态能力定义**，不是根据 CSV 数量推测，也不是声称生产当前 flag 全开。组成：7 工具 + 8 输入（encounter 有双绑定）+ 8 材料积木 + 3 样板（check_one_record 两个 variant、PPI 一个）+ 15 workflow 节点 + 1 底线主题（24 profile）。动态文档、集合、已发布 skill、外部操作是 actor/ACL 相关的资源实例，不并入这 42 项；无指定 actor，未宣称已验收任何实例。背景的约 39 项已经过时。

读过两个根目录优先规范及 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`。本轮核验目录数据，不创建/改造 skill 或更改接线，复用现有运行轨；临床硬判/非硬判范围为 N/A，原因是没有作患者临床判断。若 Claude 补验需要新建 skill，仍须遵守该协议，不能猜造平台能力。

## 原因链与现有机制

观察链：原 owner 导出真实定义 → policy 裁决保留/合并/排除 → acceptance 按精确绑定匹配 → 结合角色/flag/资源投影生成目录 → 创建/新声明选择校验 → 原运行权限与证据 owner 执行。当前 acceptance 原本就有 66 条 `real_data/pending`，没有 passed；不是缺一个可手动翻转的 trial 开关。

| 问题 | 当前代码事实 | 意义 |
|---|---|---|
| 成熟度在哪里定义 | `backend/app/schemas/runtime_capability_catalog.py:87` 的 AcceptanceRef；`:152` 的 CatalogEntry.status 闭集 `trial/accepted/unavailable` | 正式的现有词是 `accepted`，不增加 maturity/production 字段 |
| 保留/合并裁决 | `runtime_capability_catalog_policy.json` 与 `runtime_capability_catalog_sources.py` | policy 决定条目身份/去留，不是验收状态开关；无需修改 policy/CSV |
| 如何转正 | `runtime_capability_catalog_service.py:64,142-157` | 每个绑定需 exact id/version/variant、binding_ref、real_data/passed、当前 implementation_hash 和完整依赖映射，以及非空 revision、dataset/protocol/result/hash、approved_by/at；entry 全部绑定通过才 accepted |
| 指纹与漂移 | 同服务 `:100-139` 的 22 个共享依赖文件及 binding 配置；`:64` 将不匹配的 passed 标 stale | 同名、同 variant、日期新都不能替代版本对应；改一个共享依赖可能使其他条目的证明同时失效 |
| 普通用户可见性 | 同服务 `:160-176` | trial 的 block/template/list<encounter> 限 admin/dev；其他输入、工具和 workflow 节点可以仍 selectable。trial **不等于**全面运行禁用 |
| 创建助手目录 | `general_authoring_service.py:300`、`general_authoring_session_service.py:1421` 等读统一目录并调用 validate_catalog_selection；`api/v1/skills.py:87` 暴露目录 | 每轮读、候选校验和新声明拒绝未知/不可用 binding；兼容 tools/nodes 等由同一结果切片 |
| 新声明写入口 | `runtime_capability_catalog_service.py:327`，`skill_service.py:2138,2488,2697`，`local_skill_package_service.py:299,540` | 目录选择资格用在新写入；不向旧运行 dispatcher 注入新资格规则 |
| workflow 编译 | `general_workflow_v2_service.py:1389,2516` | 编译仍检查 shape、版本、连线、I/O 和原 dependency resolver；不是另一个把 trial 一律拒绝的 maturity gate |
| 运行准入 | 仍由 tool_authority、encounter binding、发布证明、资源 ACL、外部操作契约、证据 gate 等 owner 处理 | accepted 不授予访问/写权限，不取代发布事实，不保证临床判断正确 |
| Agent 产品目录 | `agent_catalog_service.py:16,121` 读取启用的 agent_product_profile，再调用 evaluate_agent_exposure | 与创建助手的“运行能力目录”不同；它不直接读取本验收索引，不能声称 accepted 会自动把 skill 变成 Agent |
| 材料仍有第二个门 | `material_blocks/templates.py:94` 的 assert_template_selection 仍读 CHECK_ONE_RECORD_STATUS；skill_service 三处调用 | 即使合成 passed 让目录显示 accepted，普通用户实际保存样板仍可能被旧 gate 拒绝。本轮没有合格转正样板，因此保留此 gate 并列补验前置项 |

现有机制比“成功调用 + 契约测试 + 失败语义 + 已知限制”更严格，本轮沿用它。**代码只做字段存在/字符串匹配等检查，不读取 result 文件核验 hash，也不核验批准人权限；因此维护者不能填占位审批或 hash 骗过机制。**本轮没有修改这些运行/安全机制。

## 只读审计证据

文件：[`catalog-verify.audit.sql`](../acceptance/catalog-verify.audit.sql)、[`catalog-verify.audit.json`](../acceptance/catalog-verify.audit.json)、[`catalog-verify.assessment.json`](../acceptance/catalog-verify.assessment.json)、[`catalog-verify.protocol.md`](../acceptance/catalog-verify.protocol.md)。assessment 列出全部身份/版本/variant/绑定、现场指纹、22 个依赖 hash、契约模块、观察和限制。

审计快照为 **2026-10-05 13:19:01.808036 +08:00**，窗口起点 **2026-09-28 13:19:01.808036 +08:00**。本机库 `pharmacy_review`，正确字段 `skills.skill_code` 的 chart_qc_0603 哨兵计数为 1。所有查询都在 repeatable-read/read-only 事务内，statement_timeout 30s；只返回白名单能力身份、计数/状态，不输出患者 ID、参数、输入输出、原文、结果 preview、密钥或模型 endpoint。正在运行的任务不作为完成证据。

| 审计对象 | 观察 | 不能据此推断 |
|---|---|---|
| general_runs | deep_agent 105 success / 22 failed；workflow 10 success / 2 failed / 1 cancelled / 2 running | 整次 success 不代表每个能力完整成功或临床业务通过 |
| llm_call_audit（general_run） | patient_record_skill_run HTTP 200=435、400=1；ppi_table_review_v1 HTTP 200=245、400=25、ProxyError=1 | 模型 HTTP 成功不证明结果契约、来源或业务正确；上游 patient_record 事实抽取也不是目录 tool 同一绑定 |
| 工具 steps | patient_record_qa 1 次；search_skill_kb 在 success 父运行 21 次、failed 父运行 10 次；tool_status 都 not_recorded | 不读取 result_preview，不把没有 tool 状态的调用升格为工具成功 |
| 材料预取 | 五种病历材料各见 105 个 success 父运行；topic_search 13 个；original_pages 0 个 | 实际交付不是逐工具回执，也不是“已读完全部数据”；pending_count 单列 |
| computation | 54 个 success 父运行声明 compute.medication_math；没有独立计算结果核对计数 | 声明不证明执行/数字正确；computation 原地注释前序材料，不产生同名 material packet |
| check_one_record/medication_review | 105 个 success：79 partial、26 not_completed；20 failed；completed=0 | 不把 not_completed/partial 或未查药品当成完整成功 |
| workflow 子节点 | success 父运行内 llm 179 success + 8 failed，table_review_result 173 success + 6 failed | PPI 的 continue/逐项失败汇总可以让父运行成功；不得抹去子项失败 |
| 受控文档底线 | 近期活动/入组的受控 profile 会话匹配 0；近期 finalization receipts 匹配 0 | document_source_quote 的旧回执或某一版本通过不能覆盖全部 24 profile |
| 目录指纹来源 | 两类 trace 根上的 catalog_revision、implementation_hash、catalog dependencies 计数均 0 | 不是宣称全库任何位置都没来源；workflow 图 hash/材料 declaration_hash 与目录实现指纹是不同对象，可通过独立部署证据补足对应关系 |

本轮不读取患者内容，因此也无法代替专业人员做真实临床核对。数据库中既有成功记录是待补验线索，不伪装成已审批证据。

## 自动测试索引

下表引用的模块均相对 `backend/tests/`；完整逐 test id 状态见测试结果文件。T0 是新增的合成转正边界测试，**合成 passed 只存在于测试内，绝未写入生产索引**。表中“有契约测试”只证明它测试覆盖的离线行为，不代表真实验收通过。

| 索引 | 实际测试模块与关键用例 | 范围 |
|---|---|---|
| T0 | `unit.test_runtime_capability_catalog_acceptance`；另有 `test_runtime_capability_catalog`、`test_runtime_catalog_selection` | 全绑定完整/缺字段/非 real_data/hash/variant 漂移、multi-binding、member 投影、flag/权限、旧材料 gate、编译 shape |
| T1 | `test_patient_record_tool_catalog`、`test_patient_record_output_budget`：overview_only_directory_and_counts；category_compact_budget_no_duplicate_or_loss_and_filters；search_budget_and_no_candidate_receipts；page_original_paging_ranges_only_delivered_citable | 六个病历工具共享 schema/宿主身份、分页、预算、引用激活边界 |
| T2 | `test_patient_record_medication_tool`；`test_patient_record_sourceqa_degrade`、`test_patient_record_sourceqa_isolation`；output_budget 的 qa_saved_result_lossless_paging_without_models | 医嘱导航与 QA 失败/隔离/续读；不证明药学正确 |
| T3 | `test_search_skill_kb_tool_builder`；`test_l7_kb_relaxed_limits` 的 shared_kb_returns_whole_chunk_and_mints_only_delivered_prefix、l7_topic_block_and_evidence_token_use_served_raw_text、ppi_quote_beyond_800_is_accepted_but_unserved_tail_and_notice_are_rejected | #648 整段/4000 软截断、Token 文本一致、空/timeout/degraded、绑定 ACL 与查询预算 |
| T4 | `test_patient_record_material_blocks` 的 seven_blocks_full_json_budgets_gaps_and_original_linkage、expected_medications_never_shrinks_to_visible_budget、labs_put_listed_terms_then_abnormal_then_the_rest；另有 material_blocks_pg | 材料装配、覆盖缺口、预算、撤权、实际交付与保存/重新读取 |
| T5 | `test_patient_record_material_compute` 的 durations_same_drug_span_and_per_kg_doses、no_weight_means_no_per_kg_and_nothing_is_invented、daily_dose_uses_matched_timing_and_never_cross_day_average | 确定性算术、单位/频次/体重不足不硬算；不定义临床阈值 |
| T6 | `test_patient_record_templates`、`test_general_authoring_material_templates`、`test_general_authoring_patient_record`、`test_general_authoring_service`；T0 增加 ordinary_input_declarations_validate_types_and_select_options | form/schema、样板 variant、默认 plan、trial 资格、伪造/缺证据拒绝；schema 测试不证明真实输入值逐类型验收 |
| T7 | `test_general_workflow_v2_service` 的 MinimalLegalConfigPerNode；`test_general_workflow_v2_runtime` 的 every_node_type_executes、cancel_request_returns_the_cancelled_terminal_contract、unknown_write_result_needs_manual_confirmation；`test_general_workflow_v2_grounding` | 节点契约/调度/来源传播/失败与写前确认；外部边界用 stub |
| T8 | `test_workflow_grounded_structure_extract` 的 zero_safe_units_skip_extraction_model_and_continue、exact_only_ports_redact_unverified_candidate_text、unsupported_current_scope_is_a_stable_invalid_node_error；`test_grounded_extraction_contract` | 安全单元、出处与未核验候选隔离、unsupported scope |
| T9 | `test_ppi_review_s1s2`、`test_ppi_review_s3s4`、`test_ppi_review_s5`、`test_ppi_result_contract_diagnostics`、T3 的 PPI 交付边界 | 表映射/处方分组/60 张限制、专用路由、逐项回执、跨项/未交付尾部拒绝、导出/恢复 |
| T10 | `test_agent_controlled_excerpt_native_service`、目录 controlled_profiles_are_exact_bindings_not_interchangeable | 各历史 profile 的 typed refs/预算/review/停止/发布边界；旧 profile 不互换 |
| T11 | `test_general_workflow_v2_encounter_batch`、runtime_catalog_selection 的 fixed_batch_catalog_gate_for_trial_and_published_child | list<encounter> 身份、50 上限、顺序与 child 资格、错误/取消、不同运行目的 |

## 逐项建议

公共缺口 G：**当前实现/依赖与真实运行的对应证据、完整 real_data 结果、有效审批均未齐**；表内 G 不能靠填占位值补。所有建议都是 trial；没有偷偷把“已实现”“单测通过”改成正式。数字来自上述单个只读快照；“父成功”与“节点成功”分开。

| 能力 | 建议成熟度 | 证据：运行观察 + 自动测试 + 契约/失败语义 | 缺口/已知限制 |
|---|---|---|---|
| tool.patient_record_overview | trial | 近期直接 tool step=0；装配路径有间接用例。T1；只返回目录/计数，不铸证据；宿主绑定/撤权失败拒绝 | G；缺精确工具成功回执，目录数不证明完整 |
| tool.patient_record_list_records | trial | 直接 step=0；前序材料在 105 个父成功运行交付。T1/T4；过滤/分页，候选分类行不可引用 | G；预取记录不能冒充该工具回执；缺原文不等于事实不存在 |
| tool.patient_record_search | trial | 直接 step=0。T1；预算/搜索候选不激活来源回执 | G；缺真实搜索成功/空命中/撤权验证；命中需随后交付原文 |
| tool.patient_record_read_original | trial | 直接 step=0；材料里实际交付原文是间接线索。T1/T4；只交付区间可引用，页/单元续读，越权拒绝 | G；缺精确 dispatcher 成功及续读/撤权回执，不能默认通读 |
| tool.patient_record_qa | trial | 1 次 step，父 success，tool 状态未记录。T1/T2；保存结果续读、不跨 owner/版本、事实问答可不足/降级 | G；缺明确回答成功证据；不作临床判断，不以 envelope 或 insufficient 作成功 |
| tool.patient_record_medication_list | trial | 直接 step=0；record.medications 105 个父成功交付。T1/T2/T4；清单导航/分页、医嘱与出院带药分区 | G；清单不等于完整已查台账，也不直接成为证据 |
| tool.search_skill_kb | trial | step 21 次在父 success、10 次在父 failed，均未单记状态。T3；空/timeout/error/degraded 区分，绑定资料与 Token，4000 字软截断标明 | G；#648 已修复旧 800 截断，仍需修复后真实交付验收；parent_context/未交付尾部不可引用 |
| input.text | trial | 冻结材料样板 schema 在 105 个父成功声明 text。T0/T6；普通字段声明接受，未知 type/非法 options 拒绝 | G；声明与父成功不证明 text 输入值/运行绑定已验收 |
| input.number | trial | 此冻结 schema 观察=0。T0/T6；type 在作者 schema 闭集，options 禁止 | G；缺真实数字输入值与错误值语义验证，schema 不替代运行验证 |
| input.textarea | trial | 观察=0。T0/T6；长文本字段声明，options 禁止 | G；缺真实长文本及边界输入验证；不是文件上传或 encounter 绑定 |
| input.select | trial | 观察=0。T0/T6；必须声明非空 options，未知字段/type 拒绝 | G；缺选择值不在 options 时的真实消费验证 |
| input.date | trial | 观察=0。T0/T6；日期字段声明，options 禁止 | G；缺合法/非法日期实际输入处理证据，不能冒充精确事件时间 |
| input.switch | trial | 观察=0。T0/T6；开关字段声明，options 禁止 | G；缺实际布尔值消费验证，不能关闭宿主安全 gate |
| input.encounter | trial | authoring 冻结 schema 在 105 个父成功声明；workflow 绑定无匹配真实验证。T0/T6/T11；宿主固定有效版本/授权，输出不能声明 encounter | G；**两个 binding 必须分别通过**；不能用上传文件代替 |
| input.list<encounter> | trial | 近期匹配观察=0。T0/T11；50 上限/去重、顺序 child、权限/取消边界 | G；仍 admin/dev，缺真实批量成功/单项失败/取消与 child 发布证明 |
| material.record.medications | trial | 105 个父成功预取，12 个 pending_count>0。T4；预期台账不缩到预算，部分交付明示，引用只限已交付原文 | G；partial 合法但不证明完整；缺每条台账与原文/不适用项真实核对 |
| material.record.basics | trial | 105 个父成功预取，105 个 pending_count>0。T4/T3；年龄/性别/体重/过敏并列，未取到不得推不存在 | G；本分支缺 #649 的重复值误报缺失修复，需含修复版本重验 |
| material.record.diagnoses | trial | 105 个父成功预取，105 个 pending_count>0。T4；原文保留疑似/否定/计划，预算不足明示 | G；缺覆盖/否定语义真实核对；不能合成唯一诊断 |
| material.record.procedures | trial | 105 个父成功预取，105 个 pending_count>0。T4；操作/时间原文，计划不等于已实施 | G；日期不是精确时刻，收费不证明手术；缺真实完整/partial 样本 |
| material.record.key_labs | trial | 105 个父成功预取，101 个 pending_count>0。T4/T3；指定词优先、异常再其余，重复测次/单位保留，缺口明示 | G；不猜同义词或临床阈值；需证明优先保留和未交付项目准确 |
| material.record.original_pages | trial | 近期 block 交付=0、冻结声明=0。T1/T4；指定页/同页单元区间、续读与引用激活 | G；缺真实页/单元/预算/版本变动验证；不能默认通读 |
| material.knowledge.topic_search | trial | 13 个父成功预取，2 个 pending_count>0；5 个父失败仍有预取。T3/T4；共享检索预算，operational failure 明确 gap，实际 content 才可引用 | G；需 #648 后真实整段/Token 对齐，空/partial 不等于完整知识依据 |
| material.compute.medication_math | trial | 54 个父成功声明、5 个父失败声明；无独立同名 packet/计算核对记录。T5/T4；算术注释前序材料，缺体重/频次/单位不硬算 | G；缺真实时长、mg/kg、日剂量逐项核对；不得作临床阈值判断 |
| template.check_one_record / medication_review v1 | trial | 105 success=79 partial+26 not_completed；20 failed。T6/T4/T5；材料先备、主题检索、报告/证据/台账 gate | G；completed=0，需 #649 后重验、药师核对与审批；旧静态选择 gate 另需处理 |
| template.check_one_record / general_record_check v1 | trial | 该 variant 真实匹配=0。T6/T4；基本信息/诊断 plan，来源伪造拒绝 | G；不能用 medication_review 验收覆盖；缺此 variant 完整运行和核对 |
| workflow.start_input v1 | trial | success 父运行中节点 success=10；其他父状态中=4。T7/T0；字段类型/枚举/必填/重复字段与 I/O 校验 | G；需 exact config 的 form/file 输入真实验收；节点成功不验证全流程 |
| workflow.document_extract v1 | trial | 节点观察=0。T7/T8；从可读上传文档取安全文本；IR/解析不足降级，不私自 fallback | G；缺实际格式/降级/撤权运行；抽取不证明完整或医学正确 |
| workflow.grounded_structure_extract v1 | trial | 节点观察=0。T8；安全原文结构化字段与出处，unsupported scope 稳定失败，无安全单元跳过模型 | G；缺精确 schema/来源的真实输出核对，候选文字不可冒充事实 |
| workflow.knowledge_retrieval v1 | trial | success 父运行节点 success=187；其他父状态=86。T7/T3；可读 scope、宿主来源回执、检索命中与采纳分开 | G；缺逐绑定冻结作用域/回执真实验收，检索成功不证明结论 |
| workflow.llm v1 | trial | success 父运行节点 success=179、failed=8。T7/T9；结构/来源声明不合法稳定失败，预算/非白名单错误不盲重试 | G；HTTP 200 不算语义通过；需清楚记录项级失败/临床不足 |
| workflow.template_transform v1 | trial | success 父运行节点 success=187；其他父状态=86。T7；只按模板拼接、变量与输入校验，保留上游来源 | G；缺精确模板配置真实验收；不创造新事实 |
| workflow.list_operator v1 | trial | 节点观察=0。T7；筛选/去重/排序、非 list 输入拒绝，来源随保留项传播 | G；缺真实各操作与错误输入验证；排序结果不证明临床判断 |
| workflow.skill v1 | trial | 节点观察=0。T7；只调用已发布可运行 child，依赖漂移/不可验证 grounding 拒绝，取消传递 | G；缺真实 child 成功/无权/超时及冻结版本验证 |
| workflow.condition v1 | trial | 节点观察=0。T7；首个匹配分支/else、未执行分支不造来源 | G；缺真实分支命中/未命中/引用传播验证；条件命中不是医学正确 |
| workflow.merge v1 | trial | 节点观察=0。T7；独立结果汇合，wait_all 缺分支失败 | G；缺真实汇合/冲突/跳过分支样例；汇合不消除冲突 |
| workflow.iteration v1 | trial | success 父运行节点 success=10；failed 父运行节点 failed=1。T7/T9/T11；普通 50/PPI 60、无嵌套无无限循环、错误策略区分 | G；需区分通用迭代与 PPI continue/批量顺序，缺完整逐项/取消验收 |
| workflow.external_action v1 | trial | 节点观察=0。T7；ready operation、独立 invocation、写前确认，unknown write 需人工而非重送 | G；缺真实外部读/写/失败回执；不能自填 URL 或借 accepted 授权 |
| workflow.output v1 | trial | success 父运行节点 success=10。T7/T9；输出字段/primary、来源采纳与文件导出独立校验 | G；展示/导出成功不代表业务正确；需逐输出格式与权限核对 |
| workflow.table_prepare v1 | trial | success 父运行节点 success=10；其他父状态=4。T9；确认映射后按处方分组、整组准备、结构冲突拒绝 | G；缺真实映射/分组/供药天数准确率核对；药品物理行不是处方 |
| workflow.table_review_result v1 | trial | success 父运行节点 success=173、failed=6。T9/T3；检查 schema 与同项实际交付回执，未核实问题降需人工 | G；父成功可含失败项；缺真实逐项保存/降级/不丢项业务核对 |
| template.ppi_table_review / ppi v1 | trial | workflow 总体 success=10，但这不是 exact profile 验收；模型及子节点观察见上。T9；固定图/60 张/顺序/专用合格路由、已确认映射 | G；逐处方完成/失败统计、恢复与药师审批缺失；只作初评，不能当终审 |
| guarantee.controlled_document_evidence | trial | 近期受控会话/最终交付回执匹配=0；T10/T0，24 个独立 profile，selectable_as 为空 | G；需要逐 profile 精确证明，不能用一个当前版本覆盖历史版本；这是不可关闭底线主题，不是可调用工具 |

## 变更与理由

1. 修改 `backend/app/services/runtime_capability_acceptance.json`：保留原 66 条 real_data/pending、不填审批；挂本次安全 audit 指针与真实文件 SHA256，逐项 observations/limitations 取代同一句泛泛“待验收”。metrics 明写 `read_only_observation_not_acceptance`。这样创建目录能说明为什么仍 trial，不伪造转正。
2. 新增 `backend/tests/unit/test_runtime_capability_catalog_acceptance.py`：9 个离线测试，验证已有转正边界和消费者效果，包括真实发现的第二个材料选择门。
3. 新增 audit SQL/JSON、assessment JSON、protocol 和本报告；新增测试比较文件。无新表、无新执行器、无新平台机制。policy、runtime 服务和业务实现未修改。

接受索引变化使 catalog_revision 改变，**实现/依赖指纹不因本轮数据挂证据而改变**。所有 trial 可见性/selection 行为保留。result 指针是待验观察结果，不是临床验收批准。无患者内容/患者 ID 放进仓库，没有读取/打印 .env/密钥，没有真实模型调用，没有修改 MiniMax 配置。

## 转正后行为的实际验证

- 合成完整 real_data proofs 只在测试内使用，member 得到全部静态 entries=accepted；兼容目录 catalog_status 一致，原不可声明的 guarantee 仍不可选。
- 缺任一必填证明字段、只有 offline_contract/business_review/consistency/authoring_regression、hash/dependencies/variant 不匹配，都不转正。
- encounter 的两个绑定与受控主题的 24 个绑定，少任何一个均保留 trial。
- feature 关闭、inactive/viewer 或无可用运行绑定仍不可选；accepted 没有打开 flag 或生成运行授权。
- trial 材料样板原先在 member 创建选择中被拒；合成转正后 `_refuse_unavailable_selection` 与统一选择校验可通过，但旧 assert_template_selection 仍会拒绝普通用户保存。该事实明确保留，未以目录测试冒充实际写入/发布通过。
- workflow 编译在合成转正前后返回相同合法图；非法 config 仍 error。普通节点 trial 本来就可选，转正只改目录状态，不扩编译闭集或证据机制。

## 测试与逐 ID 对比

结果文件：[`catalog-verify.tests.json`](../acceptance/catalog-verify.tests.json)。保留全量逐 identity 的 branch/两份 main 状态、fixture 错误、新增/缺失 ID、原始日志 SHA256 和隔离计数；unittest summary 的执行数与去重后的 identity 数不同，subtest 失败归父 test id。

| 运行 | 测试数 | failure / error / skipped | 耗时 | 相对该 main 新增失败 |
|---|---:|---:|---:|---:|
| 起点 main `dafd3434`，干净 archive | 11,960 | 92 / 295 / 66 | 499.557s | 基线 |
| 最新 main `028d7f2f`，干净 archive | 11,961 | 91 / 295 / 66 | 514.339s | 基线 |
| 本任务分支 | 11,969 | 90 / 294 / 66 | 482.556s | **对两份基线均为 0** |
| 定向目录/选择/新增转正边界 | 38 | 0 / 0 / 0 | 4.015s | 全通过 |

全量进程退出码均为 1，原因是这些已存在的 failure/error，不能宣称全仓绿色。逐项 assessment 引用的 **26 个契约模块、527 个 test id 全部 pass**；本任务新增 9 个 test id 全部 pass。其他状态改善来自不同 checkout/环境或原有波动，未归功于本轮目录元数据修改。

相对起点 main 缺失 ID=0、新增 ID=9。相对最新 main 缺失 ID=1：`unit.test_l7_kb_relaxed_limits.RelaxedLimitsTests.test_skipped_repeat_of_a_delivered_field_is_not_a_missing_fact`，这是 #649 新增且本分支未同步的回归；新增 ID=9。它不算本轮新失败，但确实是当前分支的已知覆盖/修复缺口，材料转正前必须在含修复版本重验。没有为了满足 0 新失败而跳过已存在测试。

执行方法（每条确实从相应 backend/ 运行；不在主目录执行）：

```bash
# 分支：cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-catalog/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_catalog_verify_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-catalog-verify \
TEST_ISOLATION_REPORT_DIR=/private/tmp/catalog-verify-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 起点 main：git archive dafd34344ec53abc00dda8b474a1de2b40c57aba
# cwd=/private/tmp/yxdp2-catalog-verify-main/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_catalog_verify_main_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-catalog-verify-main \
TEST_ISOLATION_REPORT_DIR=/private/tmp/catalog-verify-main-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v

# 最新 main：git archive 028d7f2f6492d53d5c9f47e6e52cb6c327341e91
# cwd=/private/tmp/yxdp2-catalog-verify-main-028d/backend
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_catalog_verify_main028d_test \
PYTHONPYCACHEPREFIX=/tmp/pycache-catalog-verify-main028d \
TEST_ISOLATION_REPORT_DIR=/private/tmp/catalog-verify-main028d-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s tests -p 'test_*.py' -v
```

三库均先用 createdb 显式创建，是本任务独立测试库。全量隔离日志只出现各自专用库：branch 5960、起点 main 5966、最新 main 见 JSON；nonlocal-attempts 三轮均 0。tests.support.test_env 在 app 导入前禁用 .env、强制 mock、隔离 Redis/存储并拦截非 loopback/生产 Redis-Qdrant 连接。没有使用 pharmacy_review_test 等共享库写测试数据，也没有导入主目录 app 代码。

原始日志只在临时目录：`/private/tmp/catalog-verify-fullsuite.log`、`catalog-verify-main-fullsuite.log`、`catalog-verify-main028d-fullsuite.log`、`catalog-verify-targeted.log`；仓库交付的是安全 test id/状态，不复制原始 traceback/测试输出。`git diff --check` 通过。

没有前端改动，tsc 为 N/A。没有浏览器验收、100 题真实模型回归、临床核对或部署；这些不写成已通过。

## Claude 需执行的验证清单

按 G1→G7 复用当前已有资产验证，不为每个能力重复跑一个完整模型任务，也不扩成大 benchmark。先取得部署 revision/冻结配置与当前目录 binding/dependency hash 的对应证据；当前任务分支缺 #649，**材料路径必须在含修复的实际版本重验并按那个版本重新构建指纹**。不调用/切换禁用模型，不读 .env/密钥；API 使用现有合法登录会话。找不到可用资产/路由/绑定即记录资源缺口，不能自造机制。

| 组/对应能力 | 具体执行路径 | 必看指标/判定 |
|---|---|---|
| G1：六个普通输入 | 取当前可运行且已发布、实际声明 text/number/textarea/select/date/switch 的 skill；通过 `POST /api/v1/skill-runs` 固定 skill_version_id 与 general_input 运行。在现有创建助手中检查这六种声明的候选/保存消费。某类型无对应资产就记录缺口；不要未经确认新建 skill | 每类正输入按声明消费；缺必填/错类型/越界选项/非法日期有明确失败；输出不把输入自动认定证据。冻结 schema 与部署实现可回查。模型若不需要不额外调用 |
| G2：encounter、6 病历工具、5 病历材料、original_pages、compute | 使用现有病历工具轨和含修复的 check_one_record/medication_review 精确已发布版本；`POST /api/v1/skill-runs` 的 general_input 绑定授权 encounter。指定页原文、QA 等须在已有允许工具/计划的资产上分别真实调用，不能用预取计数顶替。原件和核对结果留 `~/.yxdp2/` | 固定版本/授权，每个工具回执状态与实际返回/续读一致；候选不可引用、已交付区间才可引用；台账 expected/delivered/pending 不丢项；年龄/性别/体重重复被裁剪不再误报缺失；时长/单位/mg/kg/日剂量对原始值核对，缺输入不硬算；撤权/版本漂移/取消不发成功 |
| G3：search_skill_kb、topic_search、workflow.knowledge_retrieval | 复用 G2 与 G6 的已绑定可读资料，选择包含 >800 字有效依据与 >4000 字原段的检索场景；补空命中、不可读 scope、超时/降级场景；只在对应现有 runtime 精确 binding 上测 | #648 后不再 800 静默截断；4000 软截断有标记/实际 delivered_end；来源/Token 文本等于已交付范围，尾部/notice/parent_context 不可引用；empty/failed/degraded 区分；查询/材料预算与停补语义一致 |
| G4：两种 check_one_record 样板 | medication_review 和 general_record_check 各用已发布精确 variant/version 运行；不是把前者验收复制给后者。经授权专业人员在仓库外核对来源、台账和问题/不足，产出无患者内容摘要及审批 | 业务契约范围内成功样例完整完成；partial/not_completed 是降级测试，不顶替完整成功；无来源问题 blocked/去除，药品未查与不适用明确。样板转正前还须解决旧 assert_template_selection 与目录状态分离，实测普通用户候选→保存及独立发布 gate；本轮没有授权临床审批事实写入 |
| G5：通用 workflow 节点及 encounter workflow 绑定 | 用现有已发布图经 `POST /api/v1/skill-runs` 执行：start_input→document_extract/grounded_structure_extract；列表筛选/排序/去重→iteration；condition 正/else→merge；已发布 child skill→output。读取 `GET /api/v1/skill-runs/{run_id}` / events，取得 node type/version/status 与冻结依赖。某节点没可用图就列资产缺口；需新接线先按创建协议确认 | 节点真执行不是 skipped；合法输入/输出/引用传播核对；unsupported scope/空安全单元/无权 child/依赖漂移/错误连线/预算/取消稳定失败或明确降级；遇到 continue-policy 统计每项，父成功不覆盖失败。encounter 的 workflow 与 authoring 绑定分开记证据，普通迭代 50 上限不冒充 PPI 60 |
| G6：PPI 样板、table_prepare/table_review_result、llm、iteration/output | 在现有已发布 PPI workflow 上用 `POST /api/v1/skill-runs/table-review/preview` 确认映射，再 `POST /api/v1/skill-runs/table-review/start`（参数以现场 schema 为准）执行；包含多行同处方、非 PPI、缺/冲突指南、截断边界、单项失败与取消后恢复 | confirmed mapping/hash 可回查；按整张处方分组，不丢/重处方；供药天数独立核对；限定合格专用路由及顺序/60 张；模型 HTTP 200 后逐项结果仍过 schema/evidence；同项/已交付指南支持问题，跨项/伪造/尾部降需人工；success/failed/skipped/not_checked 与数据库保存/恢复/导出一致；药师终审与目录 proof 审批分开 |
| G7：external_action 与 24 profile 底线 | external_action 用信息中心已配置、当前 ready 的既有外部读/写操作，通过已有授权图执行；受控底线用已存在的对应 profile 会话/受控验证轨，核对实际 tool/Model/Completion/Finalization receipt 链 | 外部读成功、失败、未知写结果、确认/幂等/取消可回查；无 ready operation 保留 gap。profile 必须 exact 版本，有实际交付及最终 publication/拒绝语义；当前版本不覆盖历史 24 个；无合法旧 profile 验证路径则保持该 binding pending，不改全局 profile 默认，也不造旧版本入口 |

`list<encounter>` 另用现有 `GET /api/v1/skill-runs/batch-check/readiness` 与 `POST /api/v1/skill-runs/batch-check`：已发布合格 child、授权就诊集合、串行顺序与取消/单项失败；统计每项状态、无串病历/跨版本引用、50 上限。近期没有真实批量证据，不能只凭 T11 转正。

Claude 登记步骤：

1. 每个 exact binding 在仓库外保留含患者内容的原始证据；仓库内只记录脱敏数据集身份/hash、部署 revision、配置/目录 implementation_hash/dependencies、计数/状态/失败语义和限制。
2. 执行对应上表成功与失败路径；先读现有契约和最新原 owner，不根据本报告猜参数。真实专业核对与合法审批缺一项就继续 pending。
3. 写现有 AcceptanceRef 的真实 real_data/passed、文件指针/hash 与实际 approved_by/at。result/dataset 指针是安全仓库相对摘要，不能是患者原件路径；不把 offline 测试换成 real_data。
4. 重建同角色目录，确认精确版本/variant/全 binding accepted；重跑 T0、T6/T7 及涉及保存/发布的真实边界。feature/ACL/child 发布事实/临床 evidence gate 继续独立检查。

## 风险与 Now / Later / Not needed

| 分类 | 工作 | 决策 |
|---|---|---|
| Now | 全42/66盘点、安全审计、逐项 pending 理由、合成转正/消费者测试、全量基线对比 | 本轮交付；不等待模型，不降低规则 |
| Now（Claude/资源前置） | 在含#649修复的实际版本补精确部署/绑定证据、成功/失败业务核对与审批；材料转正时处理第二个选择门 | 缺这些资源，无法承诺正式且普通用户全路径可用；没有审批就不填 passed |
| Later | 收窄全目录共享依赖指纹范围、按 binding 细分历史 profile 的成熟度展示、可信审批/文件hash验证增强 | 现有机制有保守失效/字段存在校验限制；不是当前转正的捷径，需必要性与单独范围确认 |
| Not needed | 新数据库表、新注册机制、新执行器、全局模型/部署策略、100题大规模真实回归、隐藏全部trial或改旧运行授权 | 当前问题是验收不足；这些不能补足真实业务证明 |

缺失资源明确为：**精确实现/依赖对应的完整真实验收结果、合法审批，以及材料路径在含 #649 修复版本的重验；材料转正后的普通用户保存还需第二个选择门一致性处理。**不是缺少一个“是否放宽证据规则”的决定。当前不具备任何一项的正式资格，不能承诺 skill/workflow 已能放心调用所有条目。

BLOCKED
