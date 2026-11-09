# B2a 运行主体交付

结论：显式 `per_check_packet/v2` 已接入既有 `tool_runtime_v1 → per_check_packet_service → TableRowAccumulator → check_items/v1` 主链；合成 HIS 输入已走通运行、逐页保存、恢复、报告重建和历史回读。本轮没有调用真实模型，尚未证明 35B 生产适配器的真实 JSON/思考分离表现；该小门留待 Claude 审查后另行授权。

基线为 `a23c979d0`（B1），父提交 `623e08b9c`，分支 `feat/b2-record-runtime-20261109`。设计引用的 `367eb7bcb` 到本工作区基线之间，所选运行 owner 无代码漂移。没有修改问卷编译、创建页、入口文档或全局模型/路由配置；没有 add、commit、重启、部署或发布。原有 B1 未跟踪验证产物保留。

## 能力与落点

| 能力 | 实现与边界 |
|---|---|
| 1. 声明、冻结与两种身份 | `per_check_packet_contract.PacketExecution / freeze_packet_version`；`packet_v2_contract.validate`。显式 v2 固定 record 分组、同对象全项页、分层政策；页资源和请求绑定冻结版本、病历版本、目标对、实送清单、政策、补问轮次。对象×项仍是台账身份，页数另计。 |
| 2. HIS 原行与程序事实 | `patient_record_snapshots.enumerate_source_rows / bound_source_rows`；`packet_fact_preparation` 的 `SourceRows / FactPreparation / prepare_sets / calculate / replay_calculation / event_shape`。每条原行独立，未知保留；精确集合、确认别名、可选已确认值域区分“不匹配”与“不认识”。只允许固定运算与固定形态，拒绝额外表达式/脚本/条件树字段。 |
| 3. 全量材料与分页 | `packet_v2_input.prepare / read_source_rows / pages`；`per_check_packet_record_context.RecordContext.prepare` 的 all_hits 分支。全续页、全命中文书原文，保留反证；每页最多 11 对、同对象不拆。单对象超限返回 `packet_single_object_capacity_blocked`，分母保留为未完成。 |
| 4. 单层编号与实送清单 | `packet_v2_input.request / validate_manifest`，`packet_v2_codec.refs`。全部材料共用 E 编号；最终 messages、消息内区间、来源/权限/用途映射和 hash 一起冻结。大小写、补零、分隔符可归一；区间必须全号存在。宿主缓存不赋予引用权。 |
| 5. 分层核对与报告 | `structured_table_result_service.TableRowAccumulator._append_items` 的 v2 分支 → `packet_layered_evidence.append / qualify / evidence / revalidate`；`check_items_contract.build_check_items_report / validate_saved / authorize_saved_sources`。未知/未送编号、错对象、非法标签/范围拒收受影响项；字面、未引对象、未引指南仅警告。合法主动人工、技术未完成、宿主不适用独立计数；所需原文未完整读取属于执行未完成，不混成字面警告或临床人工。全宿主排除为“不适用”。 |
| 6. 补问、持久化与运输 | 既有 `per_check_packet_service.run` 内 `_run_v2 / _execute_v2_page / _adopt_v2`；`workflow_v2_iteration_store.save_packet_attempt / save_packet_progress`。每页只补缺失/重复身份一次；首个唯一回答不可覆盖。响应先签封持久化，再解析落项；进程停在两者之间也可离线恢复。取消和补问失败保留首答；终态 CAS 保留。 |
| 6. 运输/费用的实际 owner | `general_task_service._call_llm_with_tools → _call_packet_v2_json`；`packet_capacity.transport_slot`；`runtime_limits.freeze_packet_pool / reserve_packet_attempt / settle_packet_attempt`。每次 HTTP 独立占槽与预占 U+最大输出；4 个共享槽，退避释放槽。普通拒绝型 429 首次加至多 3 次重试；Retry-After 优先，指数抖动上限 30 秒；已发送超时/5xx 不重放。费用不明保留占额，缓存输入不折扣，reasoning 不重复计。祖先预算范围按根到叶锁定，同一 attempt 在各范围原子预占、逐 attempt 幂等结算；任一超额阻止新发。 |
| 7. 配置与路由冻结 | `packet_v2_contract.RuntimeConfig / freeze_route / resolve_target / freeze_tokenizer`；`general_task_service.freeze_packet_run_options / build_skill_version_snapshot`；`runtime_limits.freeze_version`。模型、0.3、0.95、显式思考、16384、并发/预算和路由身份冻结。输入准入 `patient_record_skill_input.parse_input` 与执行入口均绕开普通病历默认路由，身份漂移阻断；没有改全局默认。 |
| 8. 无工具 JSON 接线 | `_call_llm_with_tools` 的显式 v2 运输分支返回 JSON；`packet_v2_codec.parse / submission` 转成既有逐项接收。没有新增外层执行器或旁路报告写入；v1 继续原单对工具路径。v2 也不触发额外的作者格式整理模型调用。 |
| 9. 口径来源台账 | `packet_v2_contract.provenance`；`packet_layered_evidence.qualify / host_item / missing_item / report / validate_saved / render`。宿主生成 policy ref、local state、topic refs、basis mode、实际 rule/reference refs 与 notice；逐项接收、再核、重建、回读一致。未完成项可查配置，但不写成“已作通用判断”；宿主范围排除不挂通用判断标记。 |

`general_run_lifecycle_service` 和 `skill_run_service` 只增加 v2 签封部分结果的取消保留分支。`database_pg` 仅扩既有 iteration profile 的 CHECK 白名单；本轮 DDL 只在隔离测试库执行。`skill_service` 的省略配置重存路径保留 v2 配置，避免回存时丢声明。

结果分别保留 `raw_answer / normalized_label / adoption_status / execution_status / evidence_warnings / clinical_review_status / origin`，并另有 `clinical_result` 区分模型主动人工。`normalized_label` 使用既有结论 enum；原中文标签留在 raw_answer，conclusion 提供展示词。`expected_pairs = model_pairs + host_pairs + uncompleted_pairs`；拒收项另有 rejected_pairs，不冒充临床人工或正常。

## 与设计的差异及未覆盖项

- 本轮 v2 接受 HIS `record_source_rows`；PDF 已核行适配和 B1 草稿桥接不在本轮。v1 的药物/表格执行保持原路径。
- `columns` 当前采用完整命中文书的原文旁传，不做新的模型语义压缩。这样不删反证，也不增加整理模型循环；代价是长材料可能更早容量阻断。报告保留准备和阅读覆盖，不能称为“语义整理已验证”。
- tokenizer 是可选的技能包本地文件引用，路径及 sha256 冻结；有文件时按本地 tokens 算 `ceil(1.02×L)+2048`，否则显式使用保守 UTF-8 字节上界。全程不下载模型或 tokenizer。单次还受冻结路由较低容量限制，输出留 16384。
- 口径合同采用最小运行投影 `judgement_policy/v1.checks`；B1 原话与规则进入 shared_instructions/local_rules/check instructions。没有实现 B1 完整快照到该投影的编译或自动推断。
- 后端 JSON 台账、文本报告与历史回读已贯通；前端和新增 XLSX 口径/警告列的展示留给桥接轮。现有 XLSX 工件可兼容生成，本轮不声称新增字段已经在该工件展示。
- 预算范围复用现有父子运行层级；每个范围中的总量、阶段与授权批次上限同时生效。没有新增阶段调度协议、模型评估流水线或计费服务。实际 usage 超预占时停新调度并记录差额，估算不是上游账单绝不越额的保证。
- 单病历运行自动冻结本父运行的 attempt 池；已有批次/阶段调用方可在调度前调用 `freeze_packet_pool` 冻结祖先范围。不会把 v1 的输入 C 默认为新费用授权；跨病例调度接线与阶段门未在本轮改造。v2 的发布资格审计也尚未改造旧 `real_trial_audits`，不声称本轮已可发布。
- `tasks/skill-framework-v2/goal-2026-10-16.md` 在本工作区不存在；本轮以用户给定 AGENTS、E/production-design-v2.md 和 E/b1-light.md 为准。

## A1 迁移范围

只读参考 `yxdp2-wt-recsrc@0d1ab5c93`。迁入：HIS 冻结源行枚举、source-only 就诊/结构绑定、相关背景 all_hits 全命中读取的最小能力。筛选换成精确名称/集合/确认别名，取消业务对象合并，不搬 A1 子串筛选。计算走声明式有限操作及回放凭证，复用 main 的日期差算术和既有来源权限/交付 owner。

未迁：整个分支、索引失效/QA 相关改动、模型调用算数工具轮、额外模型纠错轮、原行合并、响应级 snapshot 复用优化。没有移动实验里的药名、途径、检验名称、业务数值或正则到生产实现。

## 离线重放

脚本在 `/Users/ryan/.yxdp2/ppi-small-model-exp/b2-offline/`，不在提交白名单。仓库内只保存无患者原文的 `offline-summary.json`。

| 重放 | 结果 |
|---|---|
| 0g 字段形态 | 55 份冻结输入，93 个对象；单次 32、临时方案 60、未定 1；与 g_scope 全部一致，差异 0。名称/途径只通过声明值域与 49 个精确别名参数进入平台。 |
| 0j 分页/实送 | 128 页、806 个目标对；冻结 messages hash 全部重建一致；新清单 50,093 条，背景原行 1,524 次；128 页均保持原页目标，最大输入 U=164,245。 |
| 0k 分页/实送 | 同为 128 页、806 对、50,093 条、背景原行 1,524 次；冻结 hash 全部一致，最大输入 U=164,300。背景也进入同一送达清单，伪造的宿主未送编号仍不可解析。 |

另核对 112 个实际使用的输入文件（cohort、tokenizer、55 份材料和 55 份源快照）与原始 freeze/source-lock，全部一致，变化 0。每个重放脚本的模型、网络、数据库调用均为 0。0g 的对比范围是冻结候选枚举下的字段形态，候选来源边界保留在外部脚本；不宣称重新验证整套临床范围。0j/0k 验证原计算 JSON 的完整送达与分页守恒，不把它称为新计算器算术同义性或新的准确率成绩。

## 验证

先验证 `app.__file__` 指向本工作区 `backend/app/__init__.py`。测试使用用户指定的主仓库 venv、`PYTHONPATH=$PWD/backend`、`PYTHONPYCACHEPREFIX=/tmp/pycache`。PG 使用专用 `yxdp2_b2_runtime_test` 和逐类私有 schema，测试进程串行；不使用业务库、应用 Redis/Qdrant 或真实模型出口。

可复现命令：预先通过环境提供隔离 TEST_PG_DSN，执行 `zsh tasks/b2-runtime/run-tests.sh`。脚本先打印并断言 app 路径，再按明确模块列表运行 `python -m unittest ... -v`；没有 discover。

最终定向测试 **251 项全部通过，耗时 53.662 秒**。覆盖 v2、运输与原子预算、恢复、v1 packet/check_items、病历输入准入和既有 runtime limits。最终日志为 `tasks/b2-runtime/final-tests.log`，隔离审计在 `tasks/b2-runtime/isolation/`；本地过程日志不列入提交白名单，汇总见 `verification.json`。

故障注入已覆盖：未知号/宿主未送号、可接纳背景、错对象、非法标签/范围、字面警告、一次补问后仍缺、截断/非法 JSON 不猜残片、补问取消保留首答、签封响应恢复不重放、429 退避释放槽、超时/5xx 不重放、预算到限剩余未完成、全宿主排除、逐 attempt 幂等结算/未知保留/超预占停发、父子原子预算及 v1 定向回归。

## 给真实模型小门的建议

建议先两份，第三份可选；不重新调准确率。

| 病例号 | 主要观察 | 旧 0k 冻结输入的主问 U+最大输出量级 |
|---|---|---:|
| MC03463 | 单次形态与逐项宿主排除；JSON/思考分离、口径字段 | 1 页，40,884 tokens |
| MC01674 | 多页目标/背景边界、分母守恒 | 2 页，113,427 tokens |
| MC02321（可选） | 未定形态、较大材料与补问/未完成语义 | 6 页，598,900 tokens |

这些是旧冻结输入的工程量级，不是新平台实际费用。新声明必须先对最终 messages 重新预检；两份主问参照约 154k，连同一次补问可先考虑约 400k 的授权逻辑 token 上限；三份则主问参照约 753k，连同余量约 2M。若实际路由容量更低或预检不够，阻断并报告，不能默改模型/删材料。

必须观察：冻结路由与 0.3/0.95/thinking/16384 的实际请求值；生产适配器是否支持 JSON、完整 finish_reason、思考分离；usage 的 reasoning/cache 口径；首答与补问次数；实送清单、硬拒收/警告、主动人工/未完成/宿主排除分别计数；实际在途≤4；尝试账的预占/结算/未知费用；不增加作者整理或额外纠错模型调用。JSON/usage/截断不合格就停，不换模型或加外层重跑。

## 留给桥接轮的接口

完整合成示例见 `example-v2.json`，可直接经现有技能版本接口保存；不是 B1 编译产物。

| 声明位置 | 字段 |
|---|---|
| skill_config.packet_execution | mode、packet_spec_version、group_by、page_unit、evidence_policy（均显式 v2 值） |
| output_schema.result_contract | schema_version=check_items/v1、kind=patient_record_report、object_collection=record_source_rows；source_rows.selections（data_types/name_field/exact_names/field_value_sets/source_locator）；checks（既有身份/指令/依据角色、source_quote、input_scope、references） |
| skill_config.material_plan.fact_preparation | schema_version=fact_preparation/v1；value_sets（values、可选 known_values、aliases、confirmed、source_locator）；source_sets；parameters；columns；calculations；可选 scope_annotation |
| source_sets | id、record_source=source_rows、data_types、name_field/exact_names_ref、field_value_sets、unresolved_policy=retain_as_unknown、member_identity_fields、association_fields、source_locator |
| calculations | id、固定 operation、source_set_ref、operands（verified_field / confirmed_parameter / host_summary）、check_ids、unit/time_role、可选 window_ref/comparison、source_locator。日期窗口仅固定 field/start/end 的闭区间；未知日期不猜。 |
| scope_annotation | operation=verified_event_shape/v1、source_set_ref、date_field/date_role、required_fields、repeat_member_field/set_ref、display_labels、excluded_check_ids_by_shape、confirmed、source_locator |
| skill_config.answer_contract | 精确 label_aliases → 既有 enum；allowed_combinations[check_id][scope]；可选 allowed_combinations_by_shape，只能收窄允许组合。宿主按实际对象形态再核，不从理由猜标签。 |
| skill_config.packet_runtime | model、temperature=0.3、top_p=0.95、thinking=enabled、max_tokens=16384、concurrency≤4、total_token_limit；可选 stage_token_limit/authorized_batch_token_limit；可选 tokenizer={bundle_path,sha256} |
| skill_config.judgement_policy | schema_version=judgement_policy/v1、policy_id/version、authoring_checkpoint_ref、platform_policy_ref=layered_evidence/v1；checks[check_id]={local_policy_state,general_policy_topic_refs,rule_refs,reference_refs} |
| 技能原话 | shared_instructions、local_rules（既有原文 locator）、check instruction/local_instructions；所有 locator 指向冻结版本 logic_notes 或 bundle 内正文，不能引用任意宿主路径。 |

桥接轮负责把确认快照/正文/资料角色映射成这些字段；B2a 不读取可变 B1 草稿，不自动补阈值、业务名单或答案。正式运行由宿主增加 run/version/content hash、路由身份、tokenizer 身份及材料准备/送达快照，作者不能通过运行 options 注入这些内部字段。

## 退场清单

v2 不使用：单对强制工具回答、针对任意证据缺口的纠正循环、字面缺口统一降人工、最后异常覆盖整页首答、普通病历默认模型/作者整理模型。相关旧代码继续服务 v1，本轮不删除；统一迁移 v1 的调用方后另批退场。问卷编译、前端/新增导出展示、PDF 和真实模型资格验收列为 Later；新执行器、规则 DSL、服务、全量后端测试与准确率调参列为 Not needed。

B2A_READY_FOR_REVIEW

## 修复轮（2026-11-09）

**结论：B2A_FIX_READY_FOR_REVIEW。8 项审查缺口已闭环；容量、生成参数和 v2 计数归属已统一。两份真实小门的内容、脚本、隔离账本和零请求预检已交付；实际发送 NOT READY，原因是当前批准路由的 `model_capacity=null`，不能据 256K 测算假设放行。** 本轮没有模型请求、业务库写入、全局配置修改、服务操作或 Git 暂存/提交。

本轮完成条件：原审查反例不再产生错误宿主完成或继续派发；v2 请求只用冻结容量合同及同一计数凭据；原行必要材料超限明确未完成；两份实际病历可生成最终 messages 和可审查预算计划，真实路由缺口如实阻断。没有并入 L1 选材、病程整理或局部完成。

### 8 项根因、修复与证据

| 项 | 根因与改动 | 失败 → 通过证据 |
|---|---|---|
| P1-1 | `event_shape` 把可能同组行当作正向见证。现在只有关联字段完整、已核且明确属于目标组的行可以见证；目标本身归属不成立就保持未定。未知候选仍阻止唯一性证明。 | `test_packet_v2_fixes.ReviewRegressions.test_p1_1_unknown_association_cannot_witness_but_two_confirmed_can`：修前误得 multiple_dates；修后缺关联、部分关联、目标未知均不能宿主排除；两条确定同组＋第三条未知仍能通过真实 `host_item` 回放资格。另 7 项单位闭环见 `scope-host-closure.log`。 |
| P1-2 | 公开材料丢失 check_ids，目标只带 ID 和标签菜单。`packet_v2_input.request` 现在公开材料的适用 check_ids，目标携带 label/instruction/aspects；编号、送达映射和身份签封仍来自同一请求。 | `test_p1_2_swapping_bindings_changes_wire_and_targets_keep_meaning` 修前两次 messages 完全相同；修后交换规则绑定必然改变 wire payload，并断言目标含义和规则绑定可见。 |
| P1-3 | 检查项 context 入口接受旧单命中模式，歧义等技术读取缺口又没有传入逐项执行门。v2 只接受 all_hits；技术交付缺口绑定到确切 check_ids，传入 pair_input_gaps。完整读取后的字面缺失仍是模型判断材料，不强制升级。已声明参考资料的技术读取缺口同样按其绑定传播；未绑定资料不冒充必读资料。 | 修前 `test_p1_3_all_v2_context_entry_points_require_all_hits` 的拒绝断言失败；修后通过。`test_p1_3_material_read_failure_is_bound_to_affected_checks`、同名栏目不串项/真实缺失反例及既有 EvidenceTests 的 unread-required qualification 均通过：保留 raw_answer，但 adoption=not_adopted、execution=uncompleted。v1 模式不改。 |
| P1-4 | 页执行吞掉致命运输异常，调度器只看到普通页结束。新增内容安全的错误分类与 `PacketRunStopped`，运输或页错误锁存父运行停止原因；每次准入/重试及调度器观察都读取它。取消尚未发页，保留已签封首答。普通页错误仍局限于本页。 | `test_p1_4_fatal_transport_stops_run_and_keeps_first_answer` 修前发生第 3 次调用；修后 401、真实类型 quota、长度拒绝均只保留首问＋失败补问 2 次调用，完成 1/15，余 14 对未完成，父运行保存明确 stop_reason。恢复容量漂移也在 HTTP 前停止，冻结快照不变、attempt=0。父运行仍沿既有“部分报告已保存”的生命周期，逐项执行状态和 completion.stop_reason 不冒充检查成功。 |
| P2-1 | 有限操作虽无脚本，却能组合 compare → 答案查表。`FactPreparation` 现在推导数值/布尔结果类型，比较为终端事实，不能再作其他运算输入；聚合只接受字段集合，数值运算拒绝布尔/容器，查表只产生数值事实。没有业务词黑名单。 | `test_p2_1_comparison_cannot_feed_lookup_or_numeric_operations` 修前条件链声明被接受；修后拒绝。合法数值连续计算、日期/计数/换算及回放仍通过；未知/类型不符保留 unknown，不制造结论。 |
| P2-2 | 真实 guarded_post 在返回 response 前抛 quota，调用者丢失 HTTP 状态和是否发出。Quota 错误现在携带 request_sent、explicit_rejection、status_code；明确未发或拒绝结算为 0，发送后未知继续保留预占。 | `test_p2_2_real_quota_guard_explicit_rejection_and_local_open_are_zero` 使用真实 guard/circuit，只替换 HTTP client：修前实际 HTTP 1 次却未知占额 37094；修后两条 attempt 均结算 0，audit 状态 429 / null。超时/5xx 未知保留和普通 429 重试回归通过。 |
| P2-3 | 分页用 tokenizer U，实际 PacketBudget 又走 v1 字符门，且预占有独立默认计数。v2 页、补问、PacketBudget、运输和原子池共用冻结 capacity_receipt；预占 API 必须显式接收它。v1 字符估算器没有改动。 | 合成请求 U=83714，v1 估算 240546，B=100000：保留的 v1 门确实报 input_cap；v2 准入、真实运输函数和 PG 预占通过且凭据逐字段一致。`test_p2_3_actual_transport_uses_same_tokenizer_receipt_as_admission` 和非基线参数/429 重试测试证明 attempts 的预占值来自同一凭据。 |
| P2-4 | 测试访问隐藏 Studio 运行的错误接口，404 时 if 分支跳过断言。改走 `/api/v1/skill-editor/previews/{run_id}`，无条件断言 200，并比较整个 completion 和全部 items（含口径、警告、采纳/执行状态）。 | 内存负探针仅恢复旧 URL，断言实际得到 404，见 `readback-negative.log`；正确入口的真实 PG/API 回读、15 项逐项相等及恢复测试通过。这里修的是测试，没有声称存在回读产品缺陷。 |

修前证据保存在 `tasks/b2-runtime/fix-evidence/review-unit-before.log`、`review-pg-before.log`。其中另有两个测试夹具初始化/异常类型错误，修正后再验证；不把这些 ERROR 算成产品反例。容量模块最初不存在导致的 red log 也不作为容量产品缺陷证据；P2-3 的有效反例是保留 v1 门与修后 v2 门在同一合成请求上的对照。P2-4 的负探针是旧 URL 的受控回放，不声称旧测试本来就会失败。

### 容量和模型参数统一

- 新 owner `packet_v2_capacity.py`，路由数据仍来自既有 `ResolvedProvider.model_capacity`，增加可校验的 `packet_v2` 容量/参数元数据。冻结 W、独立/effective 输入限制、输出能力、max_tokens 口径、O_total、可选工程限额、模板身份、tokenizer 身份、计数/余量政策、实际请求选项与生成参数。路由不提供这些信息就准入失败，不猜模型标称值。
- `B=min(W−O_total, accepted/effective 输入限制, 可选工程上限)`；`U=ceil(1.02×L)+2048` 只加一次余量，要求 U≤B；池按 U+O_total 预占。O_total 是独立的 `output_reserve_tokens`，不再无条件等同请求 max_tokens。visible-output 口径必须有可核的总输出上限；预留不足拒绝。
- 删除 packet_v2_input、runtime_limits、页执行和运输中的通用 180000 常量。180000 只在明确的 256K 测试路由工程配置中出现。v1 的容量计算和字符估算保持原样。
- RuntimeConfig 接受平台范围内的显式 temperature/top_p/max_tokens/thinking，准入时再与路由批准范围比对。thinking 的运输形状也随路由冻结；resolve_target 与发送处都不再硬编码 enabled。首问、补问、429 重试和恢复读同一快照，没有发送时静默改参。
- tokenizer 文件须与路由批准的 hash 一致，不能由技能任意提供计数器；文件在准入及使用时核 hash。没有本地 tokenizer 时显式冻结 UTF-8 字节上界。模板/计数政策在快照与每次 receipt 中留身份。真实路由元数据或文件漂移拒绝发送；旧的无容量 v2 快照明确拒绝恢复，不补猜值。
- 64K：65536−16384=49152；128K：131072−16384=114688。测试覆盖恰等边界、超 1、较低路由限制、输出预留边界、已核总输出口径、实际尝试和预占一致、未发送页恢复不漂移，以及必要材料装不下时 15 对容量未完成且 0 调用。容量未完成有明确中文原因。
- 256K 的“零变化”按容量改造单独验证：相同技能/准备/有效限额下 messages、顺序、页边界不变；基线 0.3 / 0.95 / 16384 / thinking 的最终 JSON 请求逐字相同。**P1-2 修复必须补检查语义和规则绑定，故整个修复轮相对旧 B2a 的消息会变；不把这件必要变更说成旧请求逐字不变。**

### 两份病历小门：只预检

内容、来源 hash、只读参照、脚本与 README 均在 `tasks/b2-runtime/gate/`。测试技能通过现有版本校验，走已有 HIS 转录/目录/原文读取、v2 prepare/pages 和页账本；没有创建新执行轨。技能接线协议及能力来源索引已读；本轮主轨、病例、内容来源和验证边界由用户本请求明确授权，按该方案复用，没有新增发布或资产接线范围。

| 病例 / 页 | 目标对 | 最终 messages U | U+O_total | 最坏补问 U+O_total | 完整原文 |
|---|---:|---:|---:|---:|---:|
| MC03463 / 1 | 1 | 31842 | 48226 | 48226 | 138 行 |
| MC01674 / 1 | 8 | 48078 | 64462 | 64462 | 两页均保留全 179 行 |
| MC01674 / 2 | 8 | 48078 | 64462 | 64462 | 同上 |

两份总分母 20 对，其中宿主排除 3 对，拟交模型 17 对。枚举全部 511 个合法非空补问子集，最大值等于各自整页。首问预占计划 177150；首问＋各页最坏一次补问 **354300 / 400000**，余 **45700**。明确拒绝型 429 每次结算 0，释放后可重新预占；已发送超时/5xx 不重放。4 个共享 PG 槽和同一个 400000 祖先池约束两份病历，不能各获 400000。

**准入结论分开记录：** 按 W=262144、工程输入上限=180000、O_total=16384 的显式假设，3 页主问及补问均装得下，预算也够；实际注册行 `qwen3.6-35b-a3b.model_capacity=null`，缺少批准的容量、输出口径、tokenizer/模板与参数范围，所以 `actual_route_admitted=false / ready_for_execute=false`。传输授权现有配置核对通过。没有补写全局容量、温度或路由，没有把假设当真值；后续须由管理员核实路由元数据，再重新预检交 Claude 复核。

预检实际记录：**model_requests=0、llm_audit_rows=0、两份运行 budget attempts 均为 0**。明细源为实验冻结快照；只读业务库复制这两份的真实身份头和路由/传输政策投影。所有写入只在 `yxdp2_b2_runtime_test` 私有 `b2_gate_*` schema 与私有临时 storage。原文/完整消息不进白名单。没有按预算挑选或整理叙述，原行完整性覆盖为 138/138、179/179。

只读参照：v1.1 的 MC03463=未见问题、MC01674=有问题；batch0m 的 MC03463 S1=未见问题，MC01674 S2/S3 均=有问题。原始历史 MC01674 的“待人工判断”单独保留，未误标成 v1.1 参照。参照标签不进入模型输入。本平台原文直送/逐原行对象与旧实验整理材料不同，不能据这个门声称新的准确率结果。

准入通过且 Claude 复核相应预检后，一条执行命令（本轮未执行；当前文件会明确被拒绝）：

```bash
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/run-gate.py --execute --reviewed-preflight tasks/b2-runtime/gate/preflight.json --output tasks/b2-runtime/gate/result.json
```

`TEST_PG_DSN` 与源注册表解密密钥从环境安全提供，不打印、不写文档。具体前置条件和只预检命令见 gate/README。执行复用冻结 pending 页；记录 JSON/思考分离长度/finish_reason/usage、首答补问、送达清单、分层状态、预占结算、在途峰值和参照对照。不合格就停止后续病例，没有外层重跑。

### 测试与范围结账

最终 `zsh tasks/b2-runtime/run-tests.sh`：**19 个明确模块、288 tests、56.670 秒、0 失败/错误/跳过**，没有 discover。测试使用主仓既有 venv，但 app.__file__ 指向本工作区；隔离连接审计仅含 `yxdp2_b2_runtime_test`，nonlocal-attempts.log=0 行。最后追加的宿主证明边界断言另跑 7 项，全部通过；产品源码没有因此再变。P2-4 旧 URL 负探针的 1 个预期失败独立记账，不混入通过数。

证据：`fix-evidence/final-tests.log`、`scope-host-closure.log`、`readback-negative.log`、`count-contrast.json`、`gate-preflight.log`，汇总写入 verification.json。日志和原文临时产物不列入文件白名单。`git diff --check` 通过，暂存区为空。未改 B1 用户改动、CLAUDE.md、AGENTS.md 或 node_modules 软链。

- **Now 已完成：** 8 项修复、冻结容量/参数/计数、容量未完成边界、两份测试内容与小门零请求预检。
- **Later：** 管理员批准实际路由元数据、Claude 独立复核后跑这两份真实模型门；L1、病程整理、局部完成各按下一轮方案处理。
- **Not needed：** 新服务/执行器、全局默认模型或温度变更、扩大临床 benchmark、前端/发布/部署、后端全量 discover（由 Claude 负责）。

退场：v2 的旧固定 RuntimeConfig 字面值、散落输入常量、字符估算二次门和无凭据预占默认值已退出。旧估算/运输路径仅继续服务 v1；没有为 v2 保留两个容量 owner。真实模型 JSON/usage/思考分离及临床判断尚未由本轮验证；预检与合成故障测试不冒充真实模型通过。

B2A_FIX_READY_FOR_REVIEW


## 小门预检（含文书）（2026-11-09）

**结论：GATE_PREFLIGHT_READY。容量与完整文书零请求预检已完成，等待 Claude 独立复核；本轮未执行 `--execute`。** 本节更新上一节“小门”关于容量缺口、材料范围和执行前置条件的历史结论，不改变八项修复的交付范围。

根因与改动：旧 gate 脚本只导入 derived-v2 的结构行列表。现在从业务库 READ ONLY 读取原版本的不可变完整 HIS 快照，校验原始 bytes、normalized、manifest、存储单元，并与冻结 snapshot/manifest/parse_run、全部旧结构行、全部 source-units 原文及文本 hash 核对一致，再完整复制 info/data 到隔离 HIS 表。MC03463 从 138 补至 154 条，MC01674 从 179 补至 198 条，新增文书类单元分别 16/19（其中 COURSE_INFO=2/5）。没有从当前可变 HIS 明细补拼，没有整理、筛选或删材料。

所有材料经既有 HIS 导入/转录、目录、授权读取和 v2 prepare 的 all_hits 路径进入最终请求。原测试技能已覆盖全部实际目录类型，本轮无需修改技能内容或平台代码。每页实际 manifest 的 narrative 区间逐字覆盖该病历全部 154/198 个原单元；详细条数、正文 token、序列化条目 token 按实送角色和 source data_type 写入 preflight.json。文书类每页为 16 条/6654 正文 tokens/7466 条目 tokens，及 19 条/5840 正文 tokens/6760 条目 tokens；条目计数不冒充最终 U。

容量只写入本次 b2_gate_* 隔离 schema 的无密钥路由副本：W=262144、工程输入上限=180000、O_total=16384，保留原 tokenizer/template 身份与 0.3/0.95/thinking/16384。出处逐字保留“Claude 代确认（2026-11-09），依据实测校准：E/batch0d/capacity-calibration.json 中输入 221,790 被接受、约 231,3xx 因长度被拒；仅用于本次小门”。预检及未来执行结果均显式标记 TEST_ONLY，administrator_approval=false。业务 model_capacity 复核仍为 null、config_version=60，没有写业务注册表或伪造管理员批准。

| 病例 / 页 | 目标对 | 最终 U | U+O_total | 最坏一次补问 U+O_total | 准入 |
|---|---:|---:|---:|---:|---|
| MC03463 / 1 | 1 | 39754 | 56138 | 56138 | 通过 |
| MC01674 / 1 | 8 | 55257 | 71641 | 71641 | 通过 |
| MC01674 / 2 | 8 | 55264 | 71648 | 71648 | 通过 |

511 个合法非空补问子集全部枚举。首问=199427；各页最坏一次补问=199427；合计 **398854 / 400000，余 1146**。普通明确拒绝 429 结算零、首次加至多三次重试；释放该次预占后重新原子预占，额外逻辑费用余量=0、最大单次临时预占=71648。已发送超时/5xx 不重放，未知费用保留占额。两份共用一个祖先预算池、并发≤4；不增加额外整理/纠错或外层重跑。

验证：真实材料的端到端零模型预检成功；另用独立 READ ONLY SQL 检查恰有两份头/352 条明细、隔离测试容量与无凭据副本、业务容量/版本不变。三页 messages 内 narrative 原文重新拼接后与全部冻结单元逐字/hash 一致；完整 messages 的 U 另用 tokenizer 直接重算，与存储 receipt 一致。**模型请求=0、LLM audit=0、root/child attempts=0、三页均 pending。** 运行表的 success 仅代表预检准备回执，不代表模型已答；17 个模型目标对尚未作答。未跑后端全量 discover，未重复既有修复测试。

本轮只改 gate 测试脚本、来源锁、预检与复核凭据、交付文档/白名单；患者原文、完整 messages、临时 storage 均不列入 files.txt，工作区 gate/.private/ 用 0700 私有目录并由局部 .gitignore 排除。测试进程显式使用仓库内 throwaway storage 开关，没有改 .env 或全局配置。没有 Git add/commit、业务库写入、重启/部署/发布、用户屏幕操作或 node_modules 软链操作。

可审查交接：[gate/PREFLIGHT-SUMMARY.md](gate/PREFLIGHT-SUMMARY.md)、[gate/preflight.json](gate/preflight.json)、[gate/source-provenance.json](gate/source-provenance.json)、[gate/verification.json](gate/verification.json)。预检/后续执行命令见 [gate/README.md](gate/README.md)。

- Now 已完成：隔离容量测试确认、全量文书复制/读取、每页容量及共享预算预检、持久化逐字复核、Claude 摘要与等待标记。
- Later：Claude 独立复核通过后另行执行这两份真实模型小门，核验生产适配器 JSON/思考分离/finish_reason/usage 与结果分层。本轮不执行。
- Not needed：写业务容量注册表、管理员批准记录、修改平台业务规则、扩大病例/模型/整理轮、全量后端 discover 或服务/部署操作。

GATE_PREFLIGHT_READY

## 小门问题修复（2026-11-09）

**结论：GATE_FIX_READY。标签与标准依据角色合同已修复；MC01674 已在原隔离 schema、原 400,000 祖先池内完成零模型新预检，等待 Claude。** MC03463 真实原答回放仍因非法 scope 被拒收，没有将它改写成通过；首轮 result.json 保持 NOT_READY 原样。本轮未执行 `--execute`。

### 根因、最小改动与失败 → 通过

| 问题 | 原始证据与根因 | 改动与边界 | 验证 |
|---|---|---|---|
| 标签菜单与验收不一致 | MC03463 请求的 allowed_combinations 明列英文 `issue/no_concern/manual_required` 等内部码，另有中文 label_aliases；模型原答 `issue` 照抄了合法码。qualify 与 validate_saved 却只查别名字典，得到 null。 | `packet_v2_contract.normalize_label` 统一接收精确冻结码或显式别名，初核、再核、保存校验共用。别名不得重定义内部码；不裁剪空格、不改大小写、不从 reason 推断。 | `test_packet_v2_gate_contract` 覆盖请求菜单与所有别名、未冻结值、大小写/空格和理由反例；真实 PG 从修前 0/15 采纳变为修后 15/15。 |
| 标准文字角色混淆 | 实送 E0225 是 local_rule/G156，原答写 reference_original；旧请求只展示 kind，没有逐条角色菜单。缺少菜单可以解释混淆，但不能据此声称已证明模型内部推理原因。旧宿主按角色字面硬拒收，还要求必须有 reference_original。 | 每条材料增加 `basis_roles`。只对已送达、通过 check 绑定/范围/权限核对的 reference/local_rule/rule，在两种标准角色间按材料身份规范化，记 ref/from_role/to_role 警告，保留 raw_answer。local rule 记真实 rule_refs/local_rule_original，不伪造 KB reference_refs；已有标准依据不再提示 reference_original_basis_missing。病人事实、背景和计算角色不互换；已知规则名误作病人事实的旧软移除例外关闭。 | 双向角色互换、连续编号混合材料、错对象/角色、未送达、错项、越界、权限反例；保存后再核、JSON 回读、API 200 与报告重建逐项一致。 |
| scope 另有独立错误 | 原答 scope=`verified_single_member`，不是请求合法组合的键 `applicable/excluded`。所以组合错误不只是非法 label 的连带结果。 | 请求把宿主形态字段由 scope 改为 `object_shape`，明确回答 scope 只能复制 allowed_combinations 的键。仍硬拒绝形态充当适用范围，不推断、不补造 scope 别名。 | 原真实回答只剩此项拒收；仅改 scope 的内存诊断对照通过，未冒充模型实答或写库。 |

先写 9 项新单位测试和 1 项真实 PG 回归，再改生产文件：`gate-fix-evidence/red.log` 为 **10 tests / 14 个失败断言 / 0 ERROR**，`green.log` 为 **10/10 通过**。两个更早的测试启动器错误（设置缓存、DSN 格式）另记 launcher-error 日志；缓存误连由测试隔离门禁在连接前拒绝，不计为产品复现。没有用测试夹具错误充当修前证据。

`packet_layered_evidence.qualify/revalidate/validate_saved` 共用标签解析及 evidence 路径。新 PG 测试逐项比对原答、采纳/执行状态、规范角色、警告、来源口径和 completion；通过正确 `/api/v1/skill-editor/previews/{run_id}` 回读，随后由原签封 response checkpoint 重建，未再次请求模型。既有 v1 合同保持原路径。

本轮修的是已明确授权的 v2 运行合同；未创建、改造或重新接线技能资产，`skill-content-v2.json` 和冻结 content_hash 均未变。已读 skill 创建协议/能力来源索引并复核现有 request、TableRowAccumulator、页 ledger、HIS 原文与 qualification owner，没有新增机制或业务规则。

### MC03463 真实回答离线重放

从原 schema 的运行 `e6f78d16-77f5-4e3e-9416-f94912f53dc5`，沿实际 `_adopt_v2` 只读重放。验证原结果与响应签封、请求身份、送达窗及实时来源权限；签封密钥只在内存读取，不打印、不落盘。

- 原 label=`issue` → normalized=`issue`；invalid_label 消失。
- 原 E0225/reference_original → 规范为 local_rule_original，并记录 `standard_evidence_role_normalized`；rejected_citations 变为空，reference_original_basis_missing 消失。
- 原 scope=`verified_single_member` 保持不变，hard_failures **仅剩 invalid_label_scope_combination**，adoption 仍 rejected。仍有字面摘录/声明未核警告。
- 原答 hash **499e8927eead31ccfe65b24ffae9802eb5627776b776751e429e99822f90cd24** 未变。另做仅将 scope 设为 applicable 的内存诊断对照，adopted、hard_failures=[]；明确标记 diagnostic_only / real_model_result=false / persisted=false。

此结果证明标签与角色修复，不能声称原真实回答已被采纳或临床判断正确。没有重跑 MC03463，没有覆盖首轮 result.json 或任何已保存响应/报告。公开 [gate/replay-MC03463.json](gate/replay-MC03463.json) 不含原文或理由，仅含 hash、角色和错误/警告代码。

### MC01674 新预检与原池余额

复用 schema `b2_gate_559a0626f6c3431aba1bf67eb292ea15`、祖先 `ed60243819274d498026e1aa16cd623e` 与 MC01674 运行 `2036f013-6096-4b2e-b059-16f7951b72a3`。只更新该病例两个零尝试 pending 页的 request/manifest/计数凭据/包 hash，目标对、准备结果、全部来源、技能文本和冻结技能 hash 不变。没有另建 schema、病历、技能或预算池。

| MC01674 页 | 目标对 | 原 U → 新 U | 新 U+O_total | 最坏补问 U+O_total | 全原文 |
|---|---:|---:|---:|---:|---|
| 1 | 8 | 55257 → 57450 | 73834 | 73834 | 198/198 单元 |
| 2 | 8 | 55264 → 57457 | 73841 | 73841 | 198/198 单元 |

每页穷举 255 个非空补问子集，共 510 个。首问预占合计 **147,675**，各页最坏一次补问合计 **147,675**；所需 **295,350≤358,422**，新余量 **63,072**。连同首轮已结算 **41,578**，最坏累计 **336,928 / 400,000**。明确拒绝的普通 429 结算 0、释放后再原子预占，额外逻辑费用=0；最大单次临时预占 **73,841**。已发送未知费用不重放，并发仍≤4。

最终完整 messages 的 U≤180000，统一余量只加一次。独立 tokenizer 直接重算、请求重新生成、每条依据角色、manifest 和每页 198 个原文单元逐字覆盖均通过。原隔离 TEST_ONLY 容量、administrator_approval=false、模型/参数不变；READ ONLY 复核业务容量仍 null、config_version=60。

预检新增模型请求=0、新审计=0、新预算尝试=0；原库已有审计仍 1 行。祖先 usage 仍 known=41578 / unknown=0 / inflight=0；两个 MC01674 页均 pending、attempt=0、无 response。所有运行、池、审计、已完成页及响应的保护 hash 前后相同，只有允许更新的两个 pending 页输入发生变化；第二次预检重生成与已存页相同。

另发现 gate 准备阶段于 **05:16 UTC** 启动 `_packet_parent_started_at`，原冻结 T=1500 秒会把人工复核等待计为执行，阻止之后接力。只在测试脚本增加保护：gate v3 到真正执行时，且整份病例全部 pending、零尝试/usage/审计，才启动原执行额度；已尝试病例拒绝重置。**本轮没有写原 schema 的计时字段**，未改 T、生产运行时或 token 池。独立 PG 测试验证起计只改该字段，出现已尝试页后拒绝且原状态不变。

### 验证与交接

`zsh tasks/b2-runtime/run-tests.sh`：原 19 个明确模块加新合同模块，**298 tests / 58.191 秒 / 0 失败、错误、跳过**；随后新增 gate 计时保护单测 **1/1 通过**。未跑后端全量 discover。日志：`gate-fix-evidence/final-tests.log`、`clock-test.log`；定向测试连接只涉及 `yxdp2_b2_runtime_test`，非本地连接日志为空。`git diff --check` 通过，暂存区为空。

交接材料：[gate/PREFLIGHT-SUMMARY-2.md](gate/PREFLIGHT-SUMMARY-2.md)、[gate/preflight-2.json](gate/preflight-2.json)、[gate/verification-2.json](gate/verification-2.json)、[gate/README.md](gate/README.md)。新预检只有 MC01674；README 已给出 Claude 复核后使用 preflight-2.json、输出 result-2.json 的执行命令，不覆盖旧实跑结果。

- Now：合同修复、失败→通过测试、实际签封原答只读回放、保存/回读/重建一致性、同 schema/同祖先池的 MC01674 预检完成。
- Later：Claude 独立复核后执行 MC01674，核验真实模型及临床结果分层；原 scope 不能由宿主猜补。
- Not needed：新规则/技能正文、新预算池/服务、整理/裁剪材料、重跑 MC03463、全量 discover、重启/部署/发布。

files.txt 已更新，患者原文、完整 messages、密钥与临时日志不列入白名单。没有 Git add/commit、业务库写入、服务操作、用户屏幕/Chrome 操作、入口文档或 node_modules 软链变更。

GATE_FIX_READY


## B2c 病程整理（2026-11-09）

**实现、离线验证与冻结源码小门预检均已完成。本轮模型调用为 0。** 本节的 READY 只针对离线实现可审查，不代表整理精度、临床效果或医院真实窗口已通过。

目标：全范围读取 → 逐段整理并恢复精确原文 → 对象完整分页 → 既有分层核对。必需材料不裁；只有受影响的对象×项未完成，分母始终满足 `expected = model + host + uncompleted`。未做 L1 可选材料选择。

### 落点与根因闭环

| 落点 | 改动及必要性 |
|---|---|
| `packet_fact_preparation.Column`、`per_check_packet_record_context` | 栏目冻结读取范围、目的、保留要求、check 绑定及 required；默认 `entire_input`，另可明确选文书类型。v2 两个入口均按完整目录/全部声明文书读取，关键词不再证明读全；v1 选取行为保留。 |
| `packet_narrative_preparation.py` | 通用纯函数：按版本/文书/单元/位置稳定排序，合并已核续读区间；贪心按最终材料数组紧凑 JSON 字符数和最终 messages 的 U 双重分段，不跨父单元。逐条状态、记录时间、事件时间和明示关系分列；唯一精确片段恢复、物理去重、逐段/逐栏/整份计数与区间守恒。 |
| `packet_narrative_runtime.py`、`workflow_v2_iteration_store`、`database_pg` | 现有 packet owner 内的准备阶段；新增唯一 `preparation_key` 索引表，段使用独立 `narrative_prepare/v1` profile/node，不混入判断页。原始响应先签封持久化，再解析/恢复/段结果 CAS。准备键锁串行选构建者；成功段不重跑，未知尝试不重发。 |
| `packet_v2_contract`、`per_check_packet_contract` | `extract_profile` 和判断 capacity/runtime 快照各自冻结；整理 thinking/max_tokens/O_total 可独立配置，默认继承判断。整理模型与判断相同。准备身份排除 run/page、累计额度和并发，包含冻结版本、内容、原文/范围、策略、模型与有效参数。 |
| 原 `general_task_service._call_packet_v2_json`、`PacketBudget`、`runtime_limits` | 没有第二个 HTTP/费用/429 owner。两阶段共用真实 guard、原子祖先池、全局四槽、普通 429 首次加至多三次重试；实际 payload、分页/段、补问、预占使用同一冻结计数凭据。 |
| `packet_v2_input.prepare/request/pages`、`per_check_packet_service` | 原文取得与整理注入分开；判断只消费精确片段及独立标注，标准/完整对象行/有限计算仍保留。分页返回可执行页与阻断对账，准备失败和单对象超限不再抛成整份容量失败。 |
| `packet_layered_evidence`、codec、页执行/回读 | 一页最多一次缺失/重复/纯格式菜单补问，逐项给原因与允许选项；同时有证据硬错或执行缺口的项不进入。已采纳首答不覆盖；可修复的未采纳首答保留在 `prior_answers` 与原签封响应中。保存、重建与恢复共用相同判断。 |
| `test_authoring_question_groups_pg.py` | 默认不写已提交证据；仅显式 `B1_BURDEN_EVIDENCE_PATH` 才输出。完整 B1 往返测试后，原 `burden-pg-evidence.json` hash 不变。 |

准备缓存只复用源区间、事实和覆盖，命中时仍重新读取/鉴权当前输入，并绑定本运行 source_ref；不复用旧 receipt、送达状态或判断结果。绑定批次只核一次不可变输入，实际发送和采纳仍逐次走原 authority gate。段的响应前/后两个崩溃点、竞争、取消、不同版本及撤权均有离线反例。当前运行一旦封存准备快照就固定使用；另一个授权运行可续接确定未发送段，结果未知段保持未完成。

### 与设计的取舍

- 本轮只接 runtime。受控测试内容来自既有 46 栏，加每个检查方面一个兜底栏目，共 50 栏；未调用模型生成栏目，也未将手写试验内容宣称为普通作者链路完成。自动栏目候选/确认 UI 属于桥接工作。
- 默认全授权输入，包括快照中结构行的原文镜像；宿主仍独立取得结构字段与计算，整理不生成对象/计算输入。没有按业务 data_type 词表删材料。这与旧实验抽取范围有差异，费用和效果不能直接归因于整理方式。
- 单运行的整理段先串行执行，仍共用原运输四槽；判断分页沿原 dispatcher。没有新增服务、线程池或调度器。跨运行争同准备键与整理/判断混合运输的并发界限分别验证。
- 普通超长单元只在完整段落/句子/行边界拆分；无法证明表头/条件可分的表格组整体超限就记未完成。没有截前 N 字、语义去重、总结再总结或整理裁判。
- 事件时间只核对其是否字面存在于精确引文，保留未知/异常标注；未做日期标准化，也不作为宿主已核计算输入。旧资产缺失的状态/事件时间显式为 unknown。
- 已存原文直送请求、旧输出合同和旧响应保留供验签回读；新冻结版本走新约定和整理链。本轮不再追加旧路径真实小门。

### 输出约定与真实回答回归

新 wire 使用 `packet-answer/v2`：`scenario` 为自由文字；封闭范围改名 `scope_code`，只在确有多个可选范围时由模型填写。目标旁逐条列出 `allowed_options`。某项仅有一个范围时由宿主填写，不再要求模型选择。旧 `scope`、场景文字、形态名称均不猜补成合法范围；标签也只接收冻结精确值或显式别名。

从原隔离库沿 `_adopt_v2` 验证旧签封、原请求、送达窗和当前来源权限后，只读重放。**没有修改任何真实回答字段，没有产生补问或写回报告。** 新合同诊断使用原证据映射；原回答没有看过新 wire，因此不能称为新模型测试。

| 病例 | 原回答项数 | 新约定下采纳 | 可补纯格式/菜单 | 因同时有证据硬错排除 |
|---|---:|---:|---:|---:|
| MC03463 | 1 | 0 | 1 | 0 |
| MC01674 | 16 | 0 | 14 | 2 |

全部仍有 `invalid_label_scope_combination`；旧 `scope` 作为新合同未要求字段，还形成结构错误。MC01674 的另两项分别保留 `object_or_evidence_role_mismatch`、`invalid_basis_claim`。已知标准材料角色仍沿 B2a 的身份规范化并记警告；普通字面提示政策不变。详见 [replay-real-b2c.json](gate/replay-real-b2c.json)，前后保护 hash 相同。

### 设计 §6.1 离线门

| 验证 | 实际结果 |
|---|---|
| 旧提议恢复 | 55 例、83 份次；8,093 条提议 → 8,050 条精确片段、43 条歧义丢弃，与已保存恢复资产逐条区间/原文/栏目集合相同。旧 3 个顶层 list 全部识别为整理失败。 |
| 物理去重 | 旧资产重复为 0；合成反例验证同址多栏目/断言合并、不同源/版本/日期保留、重叠原文回放、明确否定和更正两侧均保留。明示关系跨栏目时两侧一起投影；去重前后可按段/提议下标定位。 |
| 真构包与分页 | 实验资产经只读适配进入当前 `prepare/request/pages/validate_manifest`；逐页核对所有必需材料有清单凭据或阻断账，不是旧 messages hash 重放。64K/128K 结果见下。 |
| 局部完成 | 单段/单栏失败、全共享栏目失败、单对象超限均验证。真实隔离 PG 的单共享栏失败为 `15 = 10 model + 0 host + 5 uncompleted`，其余检查继续；全共享依赖失败为 15 项未完成、零判断。 |
| 引用反例 | 伪造编号、错对象/角色/项、跨请求、缓存有但本次未送、显式越过精确片段边界均拒绝；普通字面警告不升级为临床结论。 |
| 持久化/恢复 | 响应保存前故障不重发该段；保存后故障从签封响应离线恢复；成功段不重跑。取消保留成功段和首答；两个运行竞争同键每段只调用一次。命中缓存重新鉴权/核字节，版本变化不能复用旧来源。 |
| 失败语义 | length、非法 JSON、重复键、facts 缺失/非数组、字段全丢、坏栏目与更正关系组合、关系必要一侧丢失、目录不完整，均不生成“未提及”。合法空范围/合法空 facts 才可产生范围限定的未摘到记载。 |
| 预算/运输 | 实际 guard 的普通 429、额度/鉴权拒绝、本地未发送、超时未知及共用四槽验证通过；整理关思考与判断混合请求仍走同一池，计数凭据与最终 payload 一致。 |
| 栏目/桥接接缝 | 换 check 绑定改变 wire；新栏目 schema JSON 往返不丢字段；两个中性内容例子无平台业务分支；修改候选不改旧版本。此项不冒充自动桥接 UI 验收。 |

按冻结 tokenizer 统计精确文本：旧抽取范围原文 3,005,952 tokens，已恢复引文 562,670（18.72%）；新全输入原文 4,845,535，引文占 11.61%。此处只计文本，不含 JSON/栏目/标准/系统合同和输出思考，且新旧读取范围不同；不是新整理模型的压缩率或端到端费用节省。

容量合同为 `U = ceil(1.02 × L) + 2048`，`O_total = 16384`；64K/128K 的 B 分别为 49152/114688。以下是旧资产**容量可执行性**，不是模型完成或临床准确率；平台现在逐原行对象，不能与旧合并对象的分母直接比较。

| 窗口 | 完整对象 / 总对象 | 容量未完成对象 | 可执行对 | 宿主对 | 未完成对 | 页数 | 全部对象可装下的份次 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 64K | 95 / 192 | 97 | 251 | 147 | 370 | 62 | 69 / 83 |
| 128K | 185 / 192 | 7 | 593 | 147 | 28 | 106 | 82 / 83 |

两种窗口分母均为 768，对应 `251+147+370=768`、`593+147+28=768`；55 例中所有已有版本都可装下的病例分别为 46、54。逐份请求数、每页 U/输出预留、材料类型文本 token 构成、恢复/丢弃/去重、对象及逐对覆盖见 [offline-summary.json](b2c-evidence/offline-summary.json)。旧 3 个 list 的失败语义单列验证；容量表不伪造这些旧响应的缺失状态或成功准备回执。

重放脚本：`/Users/ryan/.yxdp2/ppi-small-model-exp/b2-offline/replay_b2c.py`。原始资产只在 E/内存，仓库测试夹具全部合成；输出为汇总。112 个输入 checksum 全部通过，网络/数据库尝试/模型调用均为 0。

### 整理小门预检与预算

冻结源码重跑已通过，产物为 [preflight-3.json](gate/preflight-3.json)，verdict=`B2C_GATE_PREFLIGHT_READY_FOR_REVIEW`。病例为 MC03463 / MC01674 / 可选 MC00413；v1.1 参照依次为未见问题 / 有问题 / 待人工判断。两种变体只改变整理 thinking；判断均为 `qwen3.6-35b-a3b`、temperature=0.3、top_p=0.95、thinking=enabled、max_tokens/O_total=16384。

本门沿用 **TEST_ONLY Claude 代确认 256K**，工程输入预算 B=180000、每次输出预留 O=16384，计数为最终 messages 的 `U = ceil(1.02 × L) + 2048`，统一余量只加一次。此门不构成医院 64K/128K 生产容量证明。新整理模型尚未调用，以下判断页只用旧精确片段预测；正式执行必须重新整理、重新计数。

| 病例 | 整理思考 | 段数 | 各段 U（按顺序） | 整理预占 Σ(U+O) |
|---|---|---:|---|---:|
| MC03463 | 开 | 2 | 19,127, 15,086 | 66,981 |
| MC01674 | 开 | 2 | 18,898, 18,172 | 69,838 |
| MC00413 | 开 | 11 | 17,746, 17,915, 18,971, 18,947, 19,038, 19,130, 19,062, 19,137, 19,176, 19,027, 11,278 | 379,651 |
| MC03463 | 关 | 2 | 19,127, 15,086 | 66,981 |
| MC01674 | 关 | 2 | 18,898, 18,172 | 69,838 |
| MC00413 | 关 | 11 | 17,746, 17,915, 18,971, 18,947, 19,038, 19,130, 19,062, 19,137, 19,176, 19,027, 11,278 | 379,651 |

全部 30 个变体段的最终材料数组均≤20000 字符，U 均≤180000；整理阻断区间为 0。开/关思考的整理 messages 和最大输出额度相同，因此预占相同；实际思考用量及节省尚未验证。

两种变体的判断参数与各页 messages hash 一致。预测页及一次补问如下；补问枚举每页全部非空目标子集，并使用修复原因全集作保守包络。

| 病例 / 页 | 目标对 | 主问 U | 最坏一次补问 U | 主问 U+O | 补问 U+O | 穷举子集 |
|---|---:|---:|---:|---:|---:|---:|
| MC03463 / 1 | 1 | 24,792 | 24,956 | 41,176 | 41,340 | 1 |
| MC01674 / 1 | 8 | 56,394 | 57,758 | 72,778 | 74,142 | 255 |
| MC01674 / 2 | 8 | 56,396 | 57,768 | 72,780 | 74,152 | 255 |
| MC00413 / 1 | 9 | 63,166 | 64,599 | 79,550 | 80,983 | 511 |

每种变体共穷举 1,022 个补问子集，全部预测页和补问均可装下，预测阻断对为 0。以上不是新整理的精度或完成率证明。新要点可能改变页数与 U，因此硬上界不用旧资产预测：每个有模型判断资格的完整对象至多一页，每页首问及一次补问各按 `B+O=196384` 预占；超限对象记未完成，不发送。整理段不作格式补问。

**每份硬上界 = 整理预占 + 2 × 最大判断页数 × 196384**。下表含整理及全部判断页首问＋最多一次补问，开/关思考分别适用。

| 病例 | 最大判断页数 | 旧资产预测总预占 | 总预占硬上界 |
|---|---:|---:|---:|
| MC03463 | 1 | 149,497 | 459,749 |
| MC01674 | 4 | 363,690 | 1,640,910 |
| MC00413 | 3 | 540,184 | 1,557,955 |

| 份数 | 整理变体 | 旧资产预测总预占 | 总预占硬上界 |
|---|---|---:|---:|
| 2 | 开 | 513,187 | 2,100,659 |
| 2 | 关 | 513,187 | 2,100,659 |
| 2 | 开＋关各一轮 | 1,026,374 | 4,201,318 |
| 3 | 开 | 1,053,371 | 3,658,614 |
| 3 | 关 | 1,053,371 | 3,658,614 |
| 3 | 开＋关各一轮 | 2,106,742 | 7,317,228 |

两份固定为 MC03463＋MC01674；三份再加 MC00413。新独立祖先池上限为 **7,318,000 tokens**，覆盖三份双变体硬上界 7,317,228，余量 772；不复用 B2a 的预算池。该数值仅为预检待复核额度，**本轮花费授权为 0**。普通明确拒绝 429 首次加至多三次重试，每次结算 0 后重占，额外逻辑费用为 0；已发送而结果未知的费用保持占用且不重发。实际两阶段共用原费用池与四槽运输。

独立 READ ONLY 回读 schema `b2_gate_c_7c4b0a258aae45d8a55d664c47df0238`：模型审计=0、执行台账=0、整理准备记录=0、全部七个运行的预算尝试=0；祖先池 known/unknown/inflight 均为 0。六个病例/变体运行只有 `B2C_PREFLIGHT_ONLY` 技术回执，模型判断对为 0，未保存新整理结果或真实判断页。业务路由容量仍为 null、config_version=60，与预检开始时相同。

预检开始/结束的 29 个源码/内容 hash 一致；本次接手冻结的 49 个文件均未漂移。来源快照、完整原文单元及旧资产校验通过；两变体判断 wire 一致与预算算术也已独立回算。详见 [verification.json](b2c-evidence/verification.json) 和 [预检日志](b2c-evidence/continuation-preflight-3.log)。`ready_for_execute=false`、`claude_review_status=PENDING` 保持不变。

### 测试与交接

本次续接先在原隔离库 `yxdp2_b2_runtime_test` 串行运行定向测试，再启动整理预检；没有改产品代码。命令中的 `TEST_PG_DSN` 由父进程在内存安全传入，不输出连接串。

```bash
zsh tasks/b2-runtime/run-tests.sh
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/run-gate-b2c.py
```

第一条命令的本次结果为 **325 tests / 79.824 秒 / 0 失败、错误、跳过**，退出码 0；日志见 [continuation-tests.log](b2c-evidence/continuation-tests.log)。没有跑后端全量 discover。隔离连接日志仅含 `yxdp2_b2_runtime_test`，非本地连接尝试日志为 0 字节。第一次启动因续接包装器传入了非 URL 格式的 DSN，在加载测试前退出；改为 URL 后完整重跑通过，没有为此修改脚本或产品代码。

上轮补充的定向/测试卫生检查为 **35 tests / 251.495 秒 / OK**，包括完整 B1 合成包往返；日志见 [final-directed-hygiene.log](b2c-evidence/final-directed-hygiene.log)。当前 `burden-pg-evidence.json` 仍与上轮冻结 hash 一致。本次 325 项已包含最新整理解析、恢复和输出合同用例；上轮旧资产重放的 112 个输入校验及离线容量结果保留，所记四个源码/内容 hash 与本次冻结版本一致。

真实回答只读重放也已在本次冻结源码上重跑，命令如下，退出码 0；MC03463 / MC01674 的原回答数仍为 1 / 16，可补格式项仍为 1 / 14，另 2 项仍因证据硬错排除。原回答没有改写，原隔离库保护 hash 前后相同，审计器源码 hash 已刷新到当前版本。日志见 [continuation-real-response-replay.log](b2c-evidence/continuation-real-response-replay.log)。

```bash
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/replay-real-b2c.py
```

[verification.json](b2c-evidence/verification.json) 记录本次定向测试、预检实际回读、预算独立回算、源码冻结、旧资产及真实回答重放证据的一致性。`git diff --check` 通过，暂存区为空，HEAD 未变；B1 已提交证据、node_modules 软链均未变。本次续接没有产品代码修改、Git add/commit、业务库写入、服务重启/部署/发布或模型请求，没有执行 `--execute`。

交接材料为 [PREFLIGHT-SUMMARY-3.md](gate/PREFLIGHT-SUMMARY-3.md)、[preflight-3.json](gate/preflight-3.json)、[README-B2C.md](gate/README-B2C.md) 和 [WAITING_FOR_CLAUDE_3](gate/WAITING_FOR_CLAUDE_3)。`files.txt` 已补齐实际交付；私有患者原文、完整 messages、凭据及隔离存储不进入清单。等待 Claude 独立复核；后续模型执行仍需单独授权。

Now：runtime 整理、精确来源、局部完成、格式菜单补问、输出约定、持久化复用和零请求小门准备。Later：Claude 独立复核后再授权真实整理/判断小门；随后检查语义召回、否定/时序和 v1.1 对照，自动作者桥接另行验收。Not needed：L1 可选材料选择、新模型/服务/检索、语义去重、追加裁判、全量后端 discover、重启/部署/发布。

B2C_READY_FOR_REVIEW

## B2c 修复轮（2026-11-09）

五项 P1 与本轮指定的两项 P2 已完成代码修复；**最终定向回归 337 项全部通过，0 失败、错误、跳过**。真实模型请求为 0。用户选择的方案 A 固定为 MC03463、MC01674 × 整理开/关思考各一轮，上限 4,202,000；本轮只预检，Claude 尚未复核，不执行小门。

### 根因、修复与失败 → 通过证据

以下失败测试均在相应生产修复之前运行；夹具全部合成。通过证据以最终源码的 [49 项边界回归](b2c-fix-evidence/targeted-final-3.log) 和 [337 项定向回归](b2c-fix-evidence/regression-final.log) 为准。中间日志的文件名不代表通过状态，不作为最终验收证据。

| 项目 | 已复现根因 | 当前修复 | 失败 → 通过 |
|---|---|---|---|
| P1-1 | 合法 a 提议与未知/缺失/部分非法栏目混合时，丢条无法归属，缺口为空；b 可变成无缺口“未提及”。 | 拒绝项记录 `affected_column_ids`。归属不可靠时按已送单元的全部适用栏目传播；单元也无法确认时按本段适用栏目传播。合法事实保留。 | [red](b2c-fix-evidence/p1-1-2-red.log)：三个混合反例均得到空缺口；最终 `test_unattributable_rejection_gaps_all_applicable_columns_and_blocks_pairs` 通过：a/b 均有缺口、无“未提及”，4 对阻断，另外 2 对保留执行资格。 |
| P1-2 | A→B→C 的有效事实投影计算闭包，C 被拒后的缺口却只传一跳。 | 对全部提议位置（含拒绝位置）计算同一明示关系闭包，同时决定各事实的检查项绑定和整组缺口。 | [red](b2c-fix-evidence/p1-1-2-red.log)：只有 b/c 缺口；最终 `test_three_node_relation_failure_closes_material_and_gap_dependencies` 通过：三栏依赖的 6 对全部阻断；恢复 C 后，实际送出的关系引用全部闭合。 |
| P1-3 | 内层重复 import 使异常类成为函数局部变量；段边界抛停止信号时，外层 except 自身抛 `UnboundLocalError`。 | 统一使用模块级异常类，删除内层重复 import。 | [red](b2c-fix-evidence/p1-3-4-red.log)：首段前/段间/全部完成后 × 取消/时间上限，6 个子场景均无可封存报告；最终 `test_boundary_stops_before_between_and_after_segments_seal_partial_results` 全通过，已完成段保持、停止原因正确、分母对平。 |
| P1-4 | `logical_calls=1` 被当成已发送；预算准入前拒绝和排队取消都永久污染共享准备缓存。 | 原 `attempts_json` 内增加 `claimed / not_sent / sent_unknown / responded` 凭据；运输在预算尝试打开、预占、发送前和结算后回记同一段。关联 `logical_call_id / retry_index / budget attempt_id / reservation`，费用仍由既有池拥有。确定未发送且无未决费用时，通过锁＋CAS 换绑定运行并追加新尝试；发送未知或缺少旧运输证明时不重发。 | [red](b2c-fix-evidence/p1-3-4-red.log)：预算拒绝、排队取消后仍停在 attempt=1。最终 `test_pre_send_refusal_can_resume_across_runs_but_sent_timeout_cannot`、`test_transport_fee_evidence_controls_cross_run_resume` 全通过。后者经过真实运输函数、真实隔离 PG 费用池，仅 HTTP 用替身：前两类新运行 attempt=2 成功；已发送超时 attempt=1、unknown 费用保留、总发送替身调用仍为 1。 |
| P1-5 | 可执行页先提交，阻断账后提交；中间退出留下半份计划。 | 页、阻断账、`_packet_v2_plan` 身份在同一事务提交。恢复时从冻结准备重新规划，比对准备 hash、每页完整资源/请求、容量、阻断账与计划身份。旧半提交仅在全部一致时补齐元数据；不关闭覆盖检查。JSONB 会改变键顺序，因此先核语义 hash，再用原页保存的准备表示重建原 wire。 | [red](b2c-fix-evidence/p1-5-red.log)：首次页提交后阻断账为 0。最终 `test_page_plan_atomic_commit_and_legacy_half_commit_recovery` 通过：同一次提交含页/账/身份；移除元数据模拟旧半提交后恢复为 **6 = 5 model + 0 host + 1 uncompleted**。另外两项测试证明提交前故障不留页，页请求或准备漂移时零新发送并拒绝恢复。 |
| P2-2 | 四个解析负例缺少 stop，先被 finish_reason 门挡下，测不到 JSON/schema。 | 所有目标解析负例显式 `finish_reason=stop`；缺 facts 使用其余顶层字段齐全的响应。 | 最终解析测试逐条断言 `narrative_invalid_json / narrative_response_shape_invalid / narrative_output_truncated / narrative_no_valid_facts`，含重复键；均检查精确受影响栏目与 observation_state 为空。合法空 facts 的范围限定“未提及”仍单独通过。 |
| P2-1（前两步） | 栏目读取先于宿主排除计算，零对象、全部排除、仅绑定全排除项的栏目也会整理。 | 先取得宿主独立形态见证，再筛选尚有判断目标的栏目与 input-scope 派生栏目。测试技能显式冻结文书读取范围；结构原行、计算见证及必要背景保持在判断材料中。 | [red](b2c-fix-evidence/p2-1-red.log)：三种情形都有整理调用；最终 `test_no_eligible_pairs_and_host_excluded_only_columns_skip_narrative` 全通过：零对象、全宿主排除、栏目只绑定被排除检查项均为零整理调用；仍有资格的其他检查正常执行。 |

P1-2 的物理去重补充反例也先失败后修复：[relation-dedup-red.log](b2c-fix-evidence/relation-dedup-red.log)。同一原句分别属于断裂关系组和无关检查时，物理去重会混合标注，令无关检查收到 `target_refs=[]`。现在每条标注带上与材料/缺口相同闭包算出的 `check_ids`，实际判断页只投影绑定本页检查项的标注。最终 `test_physical_dedup_cannot_leak_a_broken_relation_into_an_independent_check` 通过：原句只存一份，无关 2 对仍可执行，断裂标注不外溢。

P1-4 的接线补充反例：[audit-hook-red.log](b2c-fix-evidence/audit-hook-red.log) 证明新增整理账回写失败曾可能跳过既有运输审计。现将结算事件的整理账回写放在既有运输审计之后；最终 `test_narrative_ledger_failure_does_not_erase_existing_transport_audit` 通过，运输审计和已知费用都保留。没有新建运输、费用或并发 owner。

### P2-1 的读取范围与取舍

已按 [build-reading-scope.py](gate/build-reading-scope.py) 只读核对 `E/twostage/materials`、`extraction-parts` 与冻结版本的实时目录；分段中的原文、区间和原始类型逐条核对。原始 `data_type` 与 `reading_scope=document_types` 使用的目录 `document_type` 是不同命名空间，必须通过同一来源单元的目录归属绑定，不能直接把前者当后者填入。两份旧材料共有 18 种原始单元类型，映射为 8 类目录文书；完整清单与输入 checksum 在 [reading-scope.json](gate/reading-scope.json)。55 例的只读类型盘点另见 [reading-scope-inventory.json](b2c-fix-evidence/reading-scope-inventory.json)，不是本轮执行或评估范围。

8 个实际目录类型值只写在 tasks 下的测试技能：入院记录、出院记录、医嘱单（临时）、医嘱单（长期）、日常病程记录、检验报告、病案摘要、病案首页。`build-content-b2c.py` 生成带来源定位的 `reading_scope=document_types` 栏目声明。v2 全文书读取已有精确类型选择，但原校验复用了 v1 必须填写关键词的 selector；本轮仅补齐 v2 的全文书 selector 校验，允许不填关键词，类型数量上限仍为 12。v1 校验与关键词路径保持原规则。`test_explicit_document_scope_has_no_keyword_filter_and_changes_preparation_identity` 验证无关键词也读取完整声明文书，其他类型不读，范围改变进入准备计划/身份；v1 仍拒绝缺少关键词的旧式 hit selector。

| 病例 | 旧 E 材料单元 | 本次声明范围的完整单元 | 旧单元遗漏 | 整篇读取额外保留 |
|---|---:|---:|---:|---:|
| MC03463 | 154 | 154 | 0 | 0 |
| MC01674 | 194 | 198 | 0 | 4 |

这里对齐的是**明确文书类型范围**，没有重建旧关键词/向量命中的逐单元子集。MC01674 的 4 个额外单元随完整文书保留；不据命中、关键词或长度删掉。旧 E 材料本身包含结构行镜像，因此这一步不能宣称已消除镜像费用，也不能把全范围 4,845,535 与旧范围 3,005,952 text tokens 的差额承诺成省费比例。当前可确认的零整理场景及栏目减少，由合成运行与预检直接证明。

**Later（未实现）：来源适配层的技术属性草案。** 不新增服务、不按现有 `unit_type=text`、JSON 可解码或业务关键词猜类型。建议由拥有原始转换链的适配层提供：

```json
{
  "source_projection": {
    "kind": "free_text | structured_mirror | mixed_or_unknown",
    "adapter_id": "technical adapter identity",
    "adapter_version": "frozen conversion version",
    "basis": {
      "canonical_row_ref": "retained source row identity or null",
      "field_paths": [],
      "mirror_template_version": "deterministic template identity or null",
      "unit_text_hash": "source bytes hash",
      "byte_mapping_hash": "field-to-text mapping proof or null"
    }
  }
}
```

这只是待讨论接口：无属性或证明不足统一 `mixed_or_unknown` 并保留；只有适配层能证明文字是已保留结构字段的确定性镜像，且冻结合同允许时，才跳过对应整理。属性、证明版本及最终范围必须进入准备身份与覆盖账。结构对象原行、计算见证和必要背景继续进入判断包。该通用默认属于 Later，本轮未接线、未迁移来源、未做省费对照。

### 本轮实际验证

```bash
# 从原 B2 定向清单选择测试，不使用后端全量 discover；DSN 仅在内存转为隔离本地 *_test 地址。
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  tasks/b2-runtime/run-fix-tests.py $(rg -o 'tests\.unit\.[a-z0-9_]+' tasks/b2-runtime/run-tests.sh)

PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/build-reading-scope.py
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/build-content-b2c.py
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/preflight-4.py
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/verify-fix.py
```

最终完整定向回归为 **337 tests / 97.480 秒 / OK**，其中 49 项覆盖整理纯函数、整理 PG 生命周期和真实运输/预算 owner（HTTP 替身）。没有把替身响应称为真实模型测试；没有重跑 55 例语义评估或医院 64K/128K 全量容量实验。失败证据、最终测试、预检和独立回算各证明各自范围。

### 整理小门 preflight-4（最终冻结源码，零模型请求）

本轮最终产物为 [preflight-4.json](gate/preflight-4.json)。独立只读回算见 [verification.json](b2c-fix-evidence/verification.json)：32 个源码/内容 hash 一致，预算逐项独立回算一致。以下只覆盖用户方案 A 的两份、双变体，不包含第三份。

容量沿用 TEST_ONLY Claude 代确认 256K；判断 B=180,000、每次总输出预留 O=16,384，U 按冻结 tokenizer 的最终 messages 计算，统一余量只加一次。判断参数保持不变；只有整理 thinking 分开冻结。不是医院 64K/128K 的生产容量确认。

| 病例 | 整理思考 | 段数 | 各段 U | 整理预占 Σ(U+O) | 旧资产判断页预测 U | 最大判断页数 | 旧资产预测总预占 | 硬上界 |
|---|---|---:|---|---:|---|---:|---:|---:|
| MC03463 | 开 | 2 | 18,553, 14,510 | 65,831 | 23,924 | 1 | 146,611 | 458,599 |
| MC01674 | 开 | 2 | 18,897, 18,176 | 69,841 | 56,399, 56,391 | 4 | 363,693 | 1,640,913 |
| MC03463 | 关 | 2 | 18,553, 14,510 | 65,831 | 23,924 | 1 | 146,611 | 458,599 |
| MC01674 | 关 | 2 | 18,897, 18,176 | 69,841 | 56,399, 56,391 | 4 | 363,693 | 1,640,913 |

两变体的判断参数及每页 messages hash 相同。首问与一次最坏补问的预测如下（两变体共用）；每页全部非空目标子集逐一计数，修复原因使用全集包络，总计核对 1,022 个补问子集。

| 病例/页 | 目标对 | 主问 U | 一次最坏补问 U | 主问 U+O | 补问 U+O |
|---|---:|---:|---:|---:|---:|
| MC03463/1 | 1 | 23,924 | 24,088 | 40,308 | 40,472 |
| MC01674/1 | 8 | 56,399 | 57,783 | 72,783 | 74,167 |
| MC01674/2 | 8 | 56,391 | 57,743 | 72,775 | 74,127 |

**硬上界 = 整理预占 + 2 × 最大判断页数 × (B+O)**。最大判断页数按仍具判断资格的对象数计；首问及最多一次补问各以 B+O 预占。新整理要点仍须实际重新计数，装不下的对象记未完成；整理不作格式补问。8 个整理变体段均满足材料数组 ≤20,000 字符、U ≤B，整理容量阻断为 0；旧资产预测判断阻断为 0。这些是容量预测，尚无新的整理输出或模型判断结果。

| 方案 | 旧资产预测总预占 | 总预占硬上界 |
|---|---:|---:|
| 两份 × 开思考一轮 | 510,304 | 2,099,512 |
| 两份 × 关思考一轮 | 510,304 | 2,099,512 |
| 两份 × 开/关各一轮 | 1,020,608 | 4,199,024 |

**方案 A 硬上界 4,199,024 ≤ 用户额度 4,202,000，余量 2,976；旧资产预测总预占 1,020,608。** 独立祖先池上限固定为 4,202,000，不再为第三份预留额度。普通明确拒绝 429 的额外逻辑费用为 0；发送未知费用保留，不能重发或释放。

最终隔离 schema `b2_gate_c_ca1382bf31b44f7aba376a0626ac348c` 只读回读：模型审计 0、执行台账 0、整理准备 0、预算尝试 0；根池 known/unknown/inflight 全为 0。四个运行均为技术预检回执，未保存新整理结果或真实判断页。业务路由容量与 config_version 未变；模型网络请求为 0。测试连接日志仅含隔离库 `yxdp2_b2_runtime_test`，非本地网络尝试日志为 0 字节。

最终预检日志为 [preflight-4-frozen-final.log](b2c-fix-evidence/preflight-4-frozen-final.log)。中途曾因原始类型与目录类型命名空间不一致导致预检拒绝，已通过来源单元归属纠正；一次运行因源码继续修复而在写出前被 hash 门拒绝，不能作为最终通过证据。最终通过产物与独立回读使用同一冻结源码。

HEAD 保持 `a23c979d06167f747a32f19d16140b90d3222d35`，分支仍为 `feat/b2-record-runtime-20261109`；暂存区为空，`git diff --check` 通过。已有 B1 证据及 node_modules 软链未变；仅修改本工作区，没有业务库写入、Git add/commit、服务重启/部署/发布或屏幕操作。

Now：五项 P1、解析分支有效性、零目标零整理、测试内容显式文书范围、两份双变体零模型预检。Later：上述来源技术属性及其默认省费策略；Claude 复核通过后才可进入真实小门。Not needed：新运输/费用 owner、新服务、语义去重、业务词表、额外裁判、全量 discover 或大规模评估。

交接标记为 [WAITING_FOR_CLAUDE_4](gate/WAITING_FOR_CLAUDE_4)，`ready_for_execute=false`、`claude_review_status=PENDING`。本轮到此结束，不执行小门。

B2C_FIX_READY_FOR_REVIEW


## 整理小门口径调整（2026-11-09）

**坏提议已统一为丢弃并提醒，整段失败继续阻断；方案 A 的续跑准备就绪。** 最终 B2 定向回归 **352 项全部通过，0 失败、错误、跳过**；判断协议错误码补齐后，另行复跑 gate 的 4 项测试通过。MC03463 开思考两段原始响应已通过原签封离线重放，仍为 76 条提议 / 70 条保留 / 6 条丢弃，41 栏全部整理完成，唯一待模型判断的 check_1 恢复执行资格。本轮没有产生新的模型判断或临床结论。

### 根因与本轮口径

首跑的 6 条拒绝都是 `not_found`，分布在 weight 1、organ_function 1、diagnoses 2、chemotherapy 1、prior_gi 1。旧 `process()` 在**每段**内用 `discarded_columns - good_columns` 形成缺口，再由 `finalize()` 合并各段缺口。weight 的坏提议所在段没有同栏有效要点，于是留下缺口；另一段虽然有 1 条有效 weight 要点，也无法消除先前的缺口。其他受影响栏在拒绝所在段仍有有效提议，因而没有缺口。这解释了整体 weight 为“2 条提议、1 条有效、1 条拒绝”却单独 incomplete 的现象。

weight 绑定 check_1～check_4。宿主先独立排除了 check_2～check_4，所以最终仅 check_1 被 `material_preparation_incomplete` 阻断，判断请求数为 0，分母仍为 **4 = 0 model + 3 host + 1 uncompleted**。旧 gate 又以 `completion.uncompleted_pairs > 0` 直接 break，导致后面三次运行完全未开始。原首跑报告保留用于对照，详见 [result-4.json](gate/result-4.json)。

本次明确按用户原则调整 astra **P1-1 / P1-2** 的处理口径：可信归属、单元适用栏目、整段适用栏目和明示关系的传递闭包继续保留；它们传播的是质量提醒。坏提议本身不再传播执行阻断。关系缺端会记录缺失提议位置，提示依赖该关系的全部项，保留可核对的有效片段。

| 情况 | 准备结果和判断资格 | 观察状态与提醒 |
|---|---|---|
| 单条提议拒绝，同栏还有有效要点 | 丢弃该条，栏目 completed，照常判断 | 保留有效要点的状态；栏目及对象×项记录提醒 |
| 一栏的提议全部拒绝，包括条目形状坏掉 | 栏目 completed，零有效要点，照常判断 | `undetermined`，明确不能据此认定原文未记载 |
| 栏目不可归属 / 未知单元 | 按可信单元适用栏目传播；无单元时按段适用栏目传播，照常判断 | 没有有效要点的受影响栏为 `undetermined` |
| A→B→C 明示关系缺一端 | 同一闭包决定材料绑定和提醒范围，照常判断 | 提醒带关系缺口和缺失位置；不补写缺端内容 |
| 无有效响应、截断、非法 JSON、未知结果、读取失败、容量超限 | 保持执行缺口，阻断相关对象×项 | 不生成“未提及”；分母与未完成账保留 |

每栏有一条汇总质量提醒；每个对象×检查项也只有一条汇总提醒。同一坏提议涉及多个栏目时，按 `(segment_id, proposal_index)` 去重计数。质量提醒进入实际判断材料的栏目覆盖信息、准备结果和最终逐项报告，报告回读会重新生成并核对提醒。既有造假、来源身份、ACL、未发送引用等硬拦规则保持；质量提醒不改变已接纳的判断或把它转成人工。

### 签封响应复用与运行身份

派生结果新增 `result_policy=narrative-drop-and-notice/v2`。整理请求的 `narrative-prepare/v1`、messages、分段、输入范围、技能版本、模型参数、准备缓存键均不变。旧派生结果版本不一致时，运行时核对原响应签封、原请求和 delivered messages hash，再离线重做后处理；已有响应不会重新发送，未知发送仍禁止重发。当前策略结果可直接复用。

[replay-narrative-5.json](gate/replay-narrative-5.json) 记录两个原签封响应的重放。准备键保持 `aafeb2983e690c4652c4139206bd63ad5250b61f4392976bdeec889738a951f0`，派生结果 hash 从 `dbe56ec3…` 变为 `703b8d9f…`，新增整理调用 **0**，新增费用 **0**。5 个受影响栏均为 completed / present：weight 仍保留 1 条有效要点；各栏分别提醒丢弃 1 / 1 / 2 / 1 / 1 条。4 个对象×项各有一条汇总提醒，去重后的丢弃数均为 6。

旧首跑已有冻结的准备、阻断账及计划身份。新口径通过同技能版本、同输入的替代运行接续，保留旧报告作证据；准备缓存键继续复用。本次预检为四个变体各创建新的技术运行并绑定**原祖先池**，其各自模型审计、判断页台账和预算尝试均为 0；它们是 `B2C_PREFLIGHT_ONLY` 回执。MC03463 enabled 的准备来自本次真实响应重放，其余三个的判断页大小仍为旧资产预测。

### gate 继续条件与自动结论率

`run_selected_cases()` 接受合法的“部分未完成”，不再按未完成项数结束方案 A。报告合同/身份错误、运输结果未知、认证/额度拒绝、整理或判断的非法 JSON / 顶层形状等协议错误会停止后续运行。截断、局部容量损失、时间限制等保留为合法执行未完成，后续变体继续。

每次未来真实运行都会输出两种比率：

- 模型自动结论率 = 模型已接纳且非主动人工的项数 /（全部对象×项 − 宿主已排除项）。拒绝、主动人工、未完成都不进入分子。
- 总自动结论率 =（上述模型自动项 + 宿主不适用项）/ 全部对象×项；零分母为 null。另保留既有 issue/no_concern 的窄口径计数。

原首跑实际为模型 **0/1 = 0%**、含宿主后 **3/4 = 75%**。本轮只证明恢复判断资格，修后的自动结论率与准确率均待真实续跑，不把重放、替身测试或容量预测当作模型判断成绩。

### 最终预检与剩余额度

最终产物为 [preflight-5.json](gate/preflight-5.json)，独立只读复核为 [verification.json](gate-policy-evidence/verification.json)。沿用原 TEST_ONLY Claude 代确认容量：B=180,000，O_total=16,384，冻结 tokenizer 按最终 messages 计数，余量只加一次；业务路由容量及 config_version 未变。

| 病例 / 整理思考 | 剩余整理预占 | 判断页 U | 剩余硬上界 | 剩余首问＋一次最坏补问预测 |
|---|---:|---|---:|---:|
| MC03463 / enabled | 0（复用原两段） | 39,672（真实响应重放） | 392,768 | 112,275 |
| MC01674 / enabled | 69,841 | 56,399 / 56,391（旧资产预测） | 1,640,913 | 363,693 |
| MC03463 / disabled | 65,831 | 23,924（旧资产预测） | 458,599 | 146,611 |
| MC01674 / disabled | 69,841 | 56,399 / 56,391（旧资产预测） | 1,640,913 | 363,693 |
| 合计 | 205,513 | | **4,133,193** | **986,272** |

剩余硬上界仍按“剩余整理预占 + 2 × 有资格对象数 × (B+O)”计算，判断首问及最多一次格式补问均在内。所有整理段及预测判断页容量阻断为 0。实际新整理输出仍需在发送判断前重新计数；容量预测不能保证新输出大小。

祖先池 known=**56,998**、unknown=**0**、inflight=**0**，与 result-4 完全一致。可用额度 **4,145,002** ≥ 剩余硬上界 **4,133,193**；含首跑已用的总硬上界 **4,190,191 ≤ 4,202,000**，余量 **11,809**。含已用的预测总占用为 1,043,270。若重新花费首跑两段的预占，含已用硬上界会变成 4,256,022、超过额度 54,022；本方案通过签封复用避免这笔预占，没有重置或新建祖先费用池。

### 实际验证、预演记录与交接

[policy-red.log](gate-policy-evidence/policy-red.log) 记录旧实现对全拒绝、不可归属及关系缺端的阻断反例。最终 [regression-final.log](gate-policy-evidence/regression-final.log) 为 **352 tests / 93.021 秒 / OK**，包括五类边界、跨段 weight 形态、同条多栏目提醒去重、报告回读、签封缓存策略迁移、PG 台账及既有运输/费用 owner。模型均为测试替身；模型请求为 0。gate 最后补齐判断协议码后，[gate-final.log](gate-policy-evidence/gate-final.log) 的 **4 项 / OK** 覆盖四次 partial 均继续、协议/运输停止、合法局部未完成及两种自动率。

预检包装器中途两次预演未形成最终预检：一次输入封装不匹配，一次遗漏同步调度。后者留下 2 条 `not_sent` 准备记录，运输 attempts 为空，没有预算预占或模型审计新增。已停止该进程，将已证明零发送的旧技术运行标为预演失败，保留台账；最终包装器使用同步执行和直到进程退出的本机 PG 网络封锁。最终隔离库共有原真实审计 2 条、原签封响应 2 段及上述 `not_sent` 记录 2 条。根池、原首跑报告、原始响应与审计 hash 均未变。这些现场记录不算模型试跑结果。

```bash
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/run-fix-tests.py $(rg -o 'tests\.unit\.[a-z0-9_]+' tasks/b2-runtime/run-tests.sh)
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/preflight-5.py
PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/gate/verify-policy-5.py
```

HEAD 仍为 `a23c979d06167f747a32f19d16140b90d3222d35`，分支 `feat/b2-record-runtime-20261109`；暂存区为空、`git diff --check` 通过、node_modules 软链和 B1 保护证据未变。测试连接日志仅含隔离库，非本地连接日志为 0 字节。没有 git add/commit、业务库写入、模型调用、`--execute`、服务重启/部署/发布或屏幕操作。

Now：上述口径、定向验证、原响应复用、四运行预检和原池续接。Later：Claude 独立复核后，按后续授权执行方案 A，实测自动结论率及结果质量。Not needed：改业务规则、改模型/服务/全局容量策略、新费用 owner、作者接线、额外裁判、全量 discover 或扩大评估。

交接为 [PREFLIGHT-SUMMARY-5.md](gate/PREFLIGHT-SUMMARY-5.md) 和 [WAITING_FOR_CLAUDE_5](gate/WAITING_FOR_CLAUDE_5)。`ready_for_execute=false`、`claude_review_status=PENDING`；本轮到此结束，不执行小门。

GATE_POLICY_READY


## 方案 A 续跑诊断（2026-11-09）

**GATE6_READY。关思考启动失败已修复，362 项定向回归全部通过；剩余两次运行及可选重跑均在原池内。** 本轮模型请求 0，未执行 `--execute`；业务库及原隔离 schema 均无写入。MC01674 同一签封回答在新合同下可采纳 15/16，但其中 2 项为模型主动人工，自动结论仅 **13/16 = 81.25%**，另 1 项证据硬错。该数字是离线重新资格核对，既不是新实跑成绩，也没有改写原 9/16 结果。

### 关思考启动失败：旧预演汇总签封身份不同，尚未进入接续

只读回读得到精确错误：`source_identity / narrative_checkpoint_seal_invalid`。失败发生在 `packet_narrative_runtime.prepare()` 读取汇总缓存时；当前准备键与旧预演相同，整理参数和计划 hash 一致。旧汇总为 `complete=false`、提议 **0**、两段 `narrative_not_started`。它在环境签封身份下验签通过，在正式续跑固定使用的原响应签封身份下失败；输入、版本、结果等各项身份 hash 本身均对得上。正式真实响应反过来只在原响应签封身份下通过。**可确认的是两种签封上下文混用；异步预演退出时收尾越过临时签封上下文，是与现场一致的解释，记录本身不能证明线程退出的精确时序。** 密钥值未输出或落盘。

同键两条段账均为 `not_sent`，运输 attempts **0**、原始响应 **0**、预算预占 **0**。因此不是关思考参数被供应商拒绝，也不是准备键漂移或 P1-4 的 CAS 失败：旧实现先校验不完整汇总并抛错，根本没走到段账接续。

显示的 **28 条**来自失败运行中仍残留的 `B2C_PREFLIGHT_ONLY` 技术报告，正是旧资产预测的 28 条；不是当前汇总缓存的提议，更不是那两条未发送段账的模型产物。gate 之前不区分残留预检报告与真实运行报告，遂把预测覆盖信息带入 result-5。新增抑制逻辑保留失败码，但不再把预检报告的覆盖数、结论和自动率报成真实结果。

修复只允许**不完整且签封失效的派生汇总**退回不可变段账重建；不接纳其中的任何要点。每段仍须核对冻结输入，已有原始响应仍须验签；只有已证明未发送且无未决费用的段可以 CAS 接续，发送未知仍禁止重发。失效汇总的原封装及 hash 保留在替代汇总的签封恢复凭据中，没有删除台账或清库。完整汇总签封失效仍硬拦。后续授权执行时才会重建原缓存，本轮原现场保持不变。详见 [diagnosis-6.json](gate/diagnosis-6.json)。

PG 同形测试使用**关思考、旧签封身份、不完整汇总、确定未发送**组合：相同准备键恢复，attempt 1 留存、attempt 2 成功，旧汇总被留存而不被采纳。同时验证了完整汇总失效仍失败、发送未知不重发，以及替代运行复用原池、原输入、原技能版本并保留旧报告。

### MC01674：首问没有缺答，补问真漏了 6 项，另 1 项根本不应补问

原签封首问两页各 **8** 项：缺答 **0**、重复 **0**、非法标签 `invalid_label` **0**、结构错误 **0**；`invalid_label_scope_combination` **10**，其中缺少 `scope_code` **6**，标签不在该目标菜单 **4**。另有 `object_or_evidence_role_mismatch` **1**，与上述菜单错误重叠。首问采纳 **6**。

补问资格为 **5 + 4 = 9** 项；硬证据错误的那项没有进入补问。两次原响应均 `stop`，JSON 和形状合法；各只返回 **2 / 1** 项，均合格，另 **3 / 3** 项完全没返回。因此补问新增采纳 **3**，原总采纳 **9/16**。不存在截断、重复或补问再次填错范围码。下面 O1～O4 按冻结页序及页内对象序编号，技术 ID 对照保留在诊断 JSON；不展示患者原文。

| 对象×项代码 | 首问原始问题代码与计数 | 补问原始问题代码与计数 | 新合同同字节核对 |
|---|---|---|---|
| O2 × check_2 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `no_concern=1` |
| O2 × check_3 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `issue=1` |
| O2 × check_4 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `manual_required=1` |
| O4 × check_2 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `no_concern=1` |
| O4 × check_3 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `issue=1` |
| O4 × check_4 | `invalid_label_scope_combination=1`；`scope_code_missing=1` | `missing=1` | `manual_required=1` |
| O3 × check_3 | `invalid_label_scope_combination=1`；`object_or_evidence_role_mismatch=1` | `not_requested_hard_evidence=1` | `rejected=1` |

`scope_code_missing` 与 `not_requested_hard_evidence` 是本次诊断分类，原验证器实际码如表前列。页级 `missing_or_duplicate_after_followup` 把局部执行状态统称在一起，不能据此说 7 项均未答或均重复。真正补问漏回的是 **6** 项；第 7 项是保留的硬拒绝。

### 请求合同修复与原回答离线重放

6 项首答均已有合法标签，且该目标菜单中每个标签只对应一个范围码。强制模型再填同义范围码是冗余字段，首问 JSON 示例也未展示这个条件字段。补问虽已列出全部目标及菜单，模型只返回宿主范围的对象，遗漏了需要填范围码的另一对象；这能证明关联模式，不能证明模型内部原因。

新冻结运行增加 `answer_scope_policy=unique-label/v1`：**只有缺少范围字段且规范化标签唯一对应一个允许范围时，才作确定性解码**。多义标签仍要明确范围；显式冲突、未知范围、旧 `scope`、无效标签及任何证据硬错仍拒绝；不从场景、理由或对象形态猜范围。标签、理由和原回答字节均不改。新请求明确 `scope_owner=label`，并给出全部应答对象×项及数量；补问仍每页最多一次。补问后仍缺的项写入覆盖缺口，不再发第三问。

旧冻结运行不含该策略标记，继续按旧合同重建原请求和回读签封结果，避免修改提示词后破坏历史补问身份。后续 gate 为三个计划分别建立同版本、同输入的替代运行，保留旧报告；不是直接继续旧快照。替代 admission 已有 PG 合成全链验证：admission 本身零模型、零整理、零判断页，执行时挂原祖先池；可选开思考重跑仍复用两段已签封整理。

[原签封重放](gate/diagnosis-6.json) 已验证历史请求、响应签封和原来源权限：按新合同重新资格核对，首问采纳 **12**，加历史补问的 **3** 项后采纳 **15**；其中 `issue=6`、`no_concern=7`、`manual_required=2`，另 `rejected=1`。因此可采纳率 **93.75%**，自动结论率 **81.25%**；原 56.25% 实跑结果及原费用不变。此处没有把主动人工算成自动，也没有把硬错改成格式问题。新提示词下模型能否照此完成，仍需另行授权的真实续跑验证。

### MC03463：背景原行和整理投影不同，不能当成同输入推理对照

[对照证据](gate/comparison-6.json) 核对了 v1.1 冻结参照、[rules-v1.1.md](/Users/ryan/.yxdp2/ppi-small-model-exp/reference-v1.1/rules-v1.1.md)、batch0m 的已发送证据映射、原回答及本次真实 manifest：

- **对象划分**：目标是同一条原始临时医嘱，本次 1 对象 × 4 项，宿主排除 3 项；batch0m 也只回答 check_1。对象划分不是本例主要差异。
- **背景输入**：batch0m 明确发送并引用了抗凝用药背景原行；本次该原行为 `excluded / exact_value_not_selected`，不在发送 manifest 中。不能声称两边给了相同强度的用药证据。
- **整理投影**：药名仍出现在一段 **2,031 字**的叙述材料中，但仅标到 diagnoses，没有独立抗凝要点；anticoagulant、antiplatelet、nsaid 栏均为 `unmentioned`。本次判断没有引用这段材料。因此既有明确背景原行缺失，也有长段中相关内容未被整理到相应栏及判断未采用的问题，不能只归咎于纯模型推理。
- **规则与判断**：batch0m 走 R3 的独立预防场景，回答未见问题；本次引用 R1/R4，按单次仅评适应证并作无适应证判断，未采用 R3 路径。R3 原文已存在于本次请求。v1.1 的 A/B 修订处理临时方案和出院疗程，本例分歧在 check_1，不能用 A/B 解释参照差异。v1.1 也明确不重审 A/B 之外的旧理由，参照不是一次重新裁判。

仅保留两处摘录，合计 **20 字符**：“符合规则3”；“利伐沙班片(10mg)一天1次”。本轮不调整读取范围、业务规则、技能条款、对象合并或判定阈值，也不宣称已证明哪一个临床结论正确。

### 剩余运行预检、原池和交接

最终 [preflight-6.json](gate/preflight-6.json) 全程只读原隔离 schema；原 9 条审计、9 条执行账、3 条整理缓存及全部表内容 hash 均未变。原祖先池 known=**336,253**、unknown=**0**、inflight=**0**；上限 **4,202,000**，剩余 **3,865,747**。沿用原 TEST_ONLY 容量，B=180,000、O_total=16,384；业务模型路由、容量和 config_version 不变，判断思考参数不变。

| 后续计划 | 整理段 U / 复用 | 剩余整理预占 | 判断页 U | 剩余硬上界 | 首问＋一次最坏补问预测 |
|---|---|---:|---|---:|---:|
| MC03463 / 整理关思考 | 18,553 / 14,510 | 65,831 | 39,681 | 458,599 | 178,125 |
| MC01674 / 整理关思考 | 18,897 / 18,176 | 69,841 | 43,172 / 43,131 | 1,640,913 | 310,719 |
| 可选 MC01674 / 整理开思考重跑 | 复用两段真实整理 | 0 | 43,172 / 43,131 | 1,571,072 | 240,878 |

关思考判断大小借用同病例开思考真实整理作为容量预测，绝不保存成关思考整理结果；实际新输出须在发送前重新计数。整理计划及每段 messages hash 与原计划完全一致，预检容量阻断 **0**。硬上界仍以最多每个有资格对象一页、每页一次首问＋最多一次补问保守计算，不依赖预测最终页数。

两次必需运行剩余硬上界 **2,099,512**，含已用总计 **2,435,765**，额度余量 **1,766,235**。若加上可选重跑，剩余合计 **3,670,584**，含已用总计 **4,006,837 ≤ 4,202,000**，余量 **195,163**。两次预测合计 **488,844**；含可选为 **729,722**，均另加原已用 336,253，不把预测当额度保证。没有新建或重置祖先池。

### 验证与边界

[最终定向回归](gate6-final-tests.log)：**362 项 / OK，0 失败、错误、跳过**；未运行后端全量 discover。另有[关思考旧签封身份同形测试](gate6-disabled-key-test.log)和[替代 admission 测试](gate6-admission.log)。[历史范围合同反例](gate6-scope-red.log)在受控历史解析分支下复现 4 类标签被拒，证明不是改写答案得到通过。HTTP/模型全为合成替身或被禁止，没有真实模型请求。

[最终独立回读](gate/verification-6.json) 验证 36 个源码 hash、原 schema 全表 hash、原池与 result-5 的逐字段一致、引用实验资产 hash、HEAD/分支及空暂存区、B1 保护证据、node_modules 软链和 `git diff --check`。测试连接仅为隔离库，非本地网络尝试 **0**。没有 Git add/commit、业务库写入、原隔离记录写入、服务重启/部署/发布或屏幕操作。

Now：启动恢复、残留预测抑制、唯一标签范围解码、签封离线诊断及剩余预检。Later：Claude 独立复核并另获执行授权后，按新快照运行两次关思考；可选 MC01674 开思考重跑默认不执行，须显式选择。MC03463 的背景输入与整理遗漏保留为诊断，若要改读取/技能口径需另议。Not needed：清台账、切换签封密钥来绕过校验、第三次补问、放宽证据硬错、改模型/全局容量/费用 owner、新服务或扩大评估。

交接为 [PREFLIGHT-SUMMARY-6.md](gate/PREFLIGHT-SUMMARY-6.md) 与 [WAITING_FOR_CLAUDE_6](gate/WAITING_FOR_CLAUDE_6)，`claude_review_status=PENDING`、`ready_for_execute=false`。本轮到此结束。

GATE6_READY

## 补背景原行与预检 7

**GATE7_READY：背景原行缺口已通过测试技能声明补齐，指定三个运行的剩余硬上界为 2,492,280，低于原池剩余 3,865,747。** 本轮模型请求 0，未执行运行，未写业务库和原隔离 schema，未改平台代码。当前交接改为 [PREFLIGHT-SUMMARY-7.md](gate/PREFLIGHT-SUMMARY-7.md)、[preflight-7.json](gate/preflight-7.json) 和 [WAITING_FOR_CLAUDE_7](gate/WAITING_FOR_CLAUDE_7)；gate6 及更早产物保留为历史证据。

### 目标、根因与最小接线

目标是让判断请求确实包含同病历的用药背景原行，同时保持原目标分母、规则和整理请求，并完成三个运行的零调用预检。完成条件为：按类型完整选背景；MC03463 的 batch0m 背景证据行哈希与新 manifest 匹配；目标和整理字节不变；三个运行的硬上界及预测均在原剩余额度内。

根因不是模型看到了原行仍推理失败：原目标选择中的精确名称过滤把该行排除，而文书类型限定的整理输入也不包含这些结构行。原技能只声明了用于目标事件形态/计算的精确筛选 source set，缺少不按目标名称筛选的背景 source set。因此新增一个按数据类型完整读取的背景声明即可闭合输入缺口，不修改判断规则或平台筛选机制。

已读 [SKILL_CREATION_PROTOCOL.md](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md)，并按本轮用户明确指定的接线方案实施；不改生产文件、不创建生产技能或发布资产。输入仍为原绑定病历与原冻结规则/资料；输出仍为原 `check_items/v1`，硬判范围和证据策略沿用已冻结合同；背景只供模型判断，不能转成宿主临床结论。主轨仍为 `per_check_packet/v2`。现有技能、规则、资料和 token/容量资产均复用；只派生 gate 下测试技能新内容，不新建 package/template/规则。生产发布和界面实现为 N/A，本轮仅离线预检。

现场能力依据：

- `packet_fact_preparation.py:SourceSet / prepare_sets` 已支持仅按 `data_types` 选择结构原行；`exact_names_ref` 和字段值过滤可不声明。
- `packet_v2_input.py:prepare` 从完整 `all_rows` 为全部 source set 收集成员并读原行，另由原 `source_rows.selections` 决定作答对象。`request` 将非本页目标原行放入 `background_do_not_answer`，`material_basis_roles` 限定其角色为 `background`。
- `packet_narrative_runtime.py:replay_checkpoint` 只接受原签封身份及完全相同的已送整理请求；`packet_narrative_preparation.py:inject` 和 `source_binder` 已能把核验后的物理原文区间绑定到当前运行的授权读取凭据。无需新增通用平台能力。

实现为 [build-background-content-7.py](gate/build-background-content-7.py) → [skill-content-b2c-7.json](gate/skill-content-b2c-7.json)：仅向旧内容追加一段作者可读声明和 `background_rows` source set，`data_types=[MEDICATION,V_MEDICATION]`，不含 `name_field / exact_names_ref / field_value_sets`。`member_identity_fields` 和关联字段均用 `detail_id`，新 set 不被事件形态或计算引用。保留全部原目标精确名称与字段条件；没有背景药名名单，也不按途径、临时/长期医嘱筛背景。

### 行哈希与 token 增量

类型与数量经冻结实验来源、当前业务库只读快照逐行/逐单元核对：MC03463 有 `MEDICATION=20`；MC01674 有 `MEDICATION=33 / V_MEDICATION=23`。此前判断请求分别含 1 / 4 条结构原行，现在为 20 / 56，新增 19 / 52。目标仍为 1对象×4项 / 4对象×4项；宿主排除、事件形态和计算语义逐项比较不变。每页的其他原行只作背景：MC03463 为 19 条；MC01674 为 54 条，包含另页的 2 条目标。

MC03463 的 batch0m `F0024` 已发送且被原回答引用。该原行 hash 为 `5d89b9c284bbb401820a434fec0dd685a8fdd72e24c84d8adca44d35683aff99`；对应原文文本 SHA-256 为 `d5a274a4a1c8244b0b85890cf86574786ad616b6568a3570fe6025827f1424c9`。新开/关思考判断请求的 manifest 均包含同一行（`E0020 / background_row`），仅允许 `background`，不进入 targets。比对同时验证当前原始行 hash、原始单元字节、请求中的完整原文范围及 manifest hash；不贴原文。证据在 [background-manifests-7.json](gate/background-manifests-7.json)、[verification-7.json](gate/verification-7.json)。这证明离线请求构造已含原行，不冒充新运行已真实送达。

| 判断页 | 本地 token 前→后 | 本地增量 | 预算 U 前→后 | U 增量 |
|---|---:|---:|---:|---:|
| MC03463（开/关各一页） | 36,895→39,078 | 2,183 | 39,681→41,908 | 2,227 |
| MC01674 / 第1页 | 40,317→47,137 | 6,820 | 43,172→50,128 | 6,956 |
| MC01674 / 第2页 | 40,277→47,097 | 6,820 | 43,131→50,087 | 6,956 |

因此，两份病历分别增加本地 token **2,183 / 13,640**，预算 U 分别增加 **2,227 / 13,912**；三个运行合计首问增加本地 token **18,006**、U **18,366**。同一冻结 tokenizer 重计全部最终 messages，本地数含包装 64，U=`ceil(1.02×本地数)+2048`。前后均使用 `answer_scope_policy=unique-label/v1`，未把范围策略变化计入背景增量。MC03463 开思考使用原两段已签封整理；两份关思考整理尚未发生，其判断页大小借用已签封开思考材料作预测，不保证关思考输出长度相同。

### 三运行预算与复用边界

| 后续运行 | 剩余整理预占 | 判断页 U | 剩余硬上界 | 首问＋一次最坏补问预测 |
|---|---:|---|---:|---:|
| MC03463 / 整理开思考 | 0（复用已签封两段） | 41,908 | 392,768 | 116,747 |
| MC03463 / 整理关思考 | 65,831 | 41,908 | 458,599 | 182,578 |
| MC01674 / 整理关思考 | 69,841 | 50,128 / 50,087 | 1,640,913 | 338,543 |

原祖先池上限 **4,202,000**；known=**336,253**、unknown=**0**、inflight=**0**，剩余 **3,865,747**。三个运行剩余硬上界 **2,492,280**，含已用总硬上界 **2,828,533**，额度余量 **1,373,467**；剩余预测 **637,868**，含已用预测 **974,121**。本次不含 MC01674 开思考重跑，无可选第四次运行，不新建或重置原费用池。

硬上界按最多 1 / 1 / 4 个对象页，每页首问和最多一次补问，每次最多 `180,000+16,384` 预占，另加关思考整理预占计算；不依赖预测页数。补问穷举每页全部非空目标子集，分别 1 / 1 / 255 / 255 种，容量阻断为 0。判断模型、参数、路由、容量、费用 owner 均与原冻结值相同。实际关思考整理完成后仍须重计最终 messages，容量或剩余额度不满足时硬拦，不能依赖预测放行。

新内容的版本身份会改变。两段整理的原计划、分段、messages 与当前声明逐字比较不变，原始响应按**原技能版本、原准备键、原段账**验签重放；不能称新旧版本准备键相同。本轮只读，没有创建新版本或运行，也没有复制聚合缓存或旧发送状态。后续 admission 必须创建新测试技能版本和新技术运行、挂原池；开思考通过现有 `replay_checkpoint → finalize → inject/source_binder` 在原身份验签后重绑新运行原文凭据，仍为零新增整理调用。**gate6 原同版本 admission 不可原样用于新内容**；这些要求已写入 `preflight-7.json.execution_admission`，旧 run_id 仅作证据来源。

### 生产桥接接口要求

“背景原行”由技能按数据类型声明，目标选择与背景选择是两个独立范围。桥接生成版本时应展示作者可一眼确认的说明，例如：**“同一病历的全部用药记录作为参考背景”**；不要求作者枚举药名。类型应从实际数据结构与平台能力核对，冻结类型范围、声明来源 `source_locator` 及版本 hash；未知或未支持类型报告缺口，不猜测映射。

运行时完整读取同一绑定病历内声明类型的原行，放入 `background_do_not_answer`；只允许背景证据角色，既不能扩大作答分母，也不能替代目标原行。背景实际送达清单、原行/文本 hash 与覆盖计数应可追溯，最终请求重新计数并受既有容量/预算门控。桥接不能把目标名称过滤直接复用为背景过滤，也不能依赖文书整理替代结构原行的交付。本轮只冻结测试内容和接口要求，未实现生产桥接 UI。

### 验证与交接

[背景定向测试](gate/tests-background-7.log) **7项 / OK**，含仅按类型选择任意名称/途径及未知字段、目标分母不扩大、真实 `prepare → pages → manifest` 链、背景仅允许背景角色、背景越答不扩大分母、原文字节篡改被拒、候选内容仅有约定增量。[已有类型/证据、唯一标签范围和容量回归](gate/tests-regression-7.log) **36项 / OK**。合计 **43项通过，0失败、错误、跳过**，没有全量 discover。回归启动器初次因提前导入应用缓存了业务配置，被测试库门禁拒绝；未连接写入业务库。保留 [启动日志](gate/tests-bootstrap-7.log)，已改为先隔离配置再导入，纯回归禁用不必要的 schema 初始化并强制连接只读；最终结果以上述36项为准。

[最终独立回读](gate/verification-7.json) 核对原 schema 全表 hash、原池、9条审计、9条执行账、3条准备缓存不变，并重新验签 MC03463 两段原始响应；919个外围文件、54个历史 gate 文件、HEAD/暂存区、node_modules 软链保持不变。`git diff --check` 通过。修改范围仅 gate 下新增测试内容、预检/验证产物与本报告、files.txt；不 git add/commit，不打印密钥，不写业务库，不触碰 node_modules。

Now：已完成类型背景声明、原行哈希核对、43项定向验证和三个运行零调用预检。Later：Claude 独立复核；另获执行授权后按上述新版本 admission/签封重绑要求运行，并重计实际关思考判断请求。Not needed：MC01674 开思考重跑、背景药名名单、平台代码/业务规则改动、新服务、全量评估、重置费用池或放宽证据硬错。

`claude_review_status=PENDING`、`ready_for_execute=false`。创建 WAITING_FOR_CLAUDE_7 后停止，本轮无模型花费授权。

GATE7_READY


## 预检 8

**GATE8_READY：新执行器已支持预检7的新技能内容；三个运行均改为新版本、新技术运行、重新整理。** 模型调用0，未执行 `--execute`，未创建版本或运行，未写业务库或原隔离 schema。交接为 [PREFLIGHT-SUMMARY-8.md](gate/PREFLIGHT-SUMMARY-8.md)、[preflight-8.json](gate/preflight-8.json)、[WAITING_FOR_CLAUDE_8](gate/WAITING_FOR_CLAUDE_8)。预检7中有关跨版本签封重绑和开思考复用的未来接线已由本节决定取代；历史文件原样留作证据。

### 目标、因果链与接线

原执行器 `admit_replacement` 限定同一技能版本；gate7候选内容已改变，不能用该 admission 安装。用户本轮明确选择三个运行全部重新整理，省去跨版本签封和缓存协议。完成条件是新入口可按候选文件创建三个独立版本及运行、挂回原池、保留部分完成行为和统计输出，且零调用预检的硬上界不超过剩余额度。

已读技能创建协议与能力来源索引，按用户本轮已确认的“现有候选内容＋新版本/运行＋重新整理”方案实施；不修改生产文件，不创建业务技能，不做发布。主轨仍为 `per_check_packet/v2`；输入、硬判/非硬判范围、来源证据和 `check_items/v1` 输出沿用gate7，只有整理思考参数按指定变体设置。现有技能/规则/资料/tokenizer资产复用，新建package/template/知识资产为N/A（没有新增业务能力）。

现场owner与路径为 `skill_service.create_skill_version`、`skill_test.preview-stream`、`general_task_service.freeze_packet_run_options`、`per_check_packet_service.continue_parent/_run_v2`；`packet_narrative_preparation.preparation_key` 将技能版本、内容、隔离域、病历来源、整理计划和路由/tokenizer共同纳入身份。源码及原池/资产现场只读核验，不假设跨版本相同准备键。

新增 [run-gate-b2c-8.py](gate/run-gate-b2c-8.py)，保留旧执行器和gate1～7产物。未来每次运行各创建独立版本和新bundle，使用 `candidate_content_file`，仅覆写其整理thinking；真实预览冻结合同并核对目标分母、类型背景数、整理计划和新准备键不存在，再绑定原祖先池，通过 `continue_parent` 正常执行。全程没有旧签封密钥查找、原身份重放/重绑、旧聚合缓存或发送状态移植路径。新运行实际读取、逐段整理、分页、发送、用量结算由原平台owner负责。默认入口只读，执行须显式给出已复核预检和原池总授权；拒绝覆盖现有结果。

“部分未完成”、局部读取/容量缺口、补问后缺项不拦后续运行；响应协议、运输/鉴权/供应商拒绝、未知结果和身份漂移才停止。原池unknown/inflight不为零时禁止新接纳。新结果逐运行保存，原版本、运行、段账、准备缓存和审计按原行hash保护，原池限额和旧尝试不变。

结果输出包含每次物理调用的输入/缓存输入/输出用量与逻辑调用/重试信息（未知用量单独计数），整理提议/恢复/丢弃/物理去重、栏目和对象×项质量提醒、分母完整性、模型自动结论率/含宿主总率、病例结论与v1.1参照。临床匹配与执行完整性分别报告，不用“发现问题”掩盖未完成项；旧预演结果被抑制，不冒充新结论。

### 三运行重新整理的预算

| 未来运行 | 整理预占 | 判断页U（预测） | 剩余硬上界 | 首问＋一次最坏补问预测 |
|---|---:|---|---:|---:|
| MC03463 / 整理开思考 | 65,831 | 41,908 | 458,599 | 182,578 |
| MC03463 / 整理关思考 | 65,831 | 41,908 | 458,599 | 182,578 |
| MC01674 / 整理关思考 | 69,841 | 50,128 / 50,087 | 1,640,913 | 338,543 |

原池上限 **4,202,000**；known=**336,253**、unknown=**0**、inflight=**0**，剩余 **3,865,747**。三运行剩余硬上界 **2,558,111**，含已用总硬上界 **2,894,364**，余量 **1,307,636**。剩余预测 **703,699**，含已用预测 **1,039,952**。相对预检7增加开思考重新整理 **65,831**，不含MC01674开思考第四次运行，不新建/重置祖先池。

整理段U：MC03463两变体均为18,553 / 14,510；MC01674关思考为18,897 / 18,176。硬上界按最多1 / 1 / 4个对象页、每页首问＋一次补问、每次180,000＋16,384，再加三个运行全部整理预占；不依赖预测分页。四个判断页补问非空子集穷举1 / 1 / 255 / 255，阻断0。所有新整理均尚未发生，历史开思考材料仅用于预测大小，包括本次开思考也不复用；每次实际发送必须重新计数。

gate7候选文件未改，类型背景仍20 / 56条、目标仍1×4 / 4×4。两个MC03463预测manifest均含F0024对应背景原行：行hash=`5d89b9c284bbb401820a434fec0dd685a8fdd72e24c84d8adca44d35683aff99`，文本SHA-256=`d5a274a4a1c8244b0b85890cf86574786ad616b6568a3570fe6025827f1424c9`。见 [background-manifests-8.json](gate/background-manifests-8.json)；它是离线构造证明，尚非真实送达回执。预检的 `projected_*` 身份仅在内存存在，不冒充新持久化版本或准备结果。

### 验证与停点

[新执行器16项](gate/tests-executor-8.log)、[背景7项](gate/tests-background-8.log)、[既有范围/容量36项](gate/tests-regression-8.log)，合计 **59项通过，0失败、错误、跳过**。新测试包括新版本bundle/运行admission合成替身、旧缓存/准备键/分母/整理计划/冻结合同反例、部分完成继续与协议/运输/身份停机、每次用量/统计/参照以及默认只读和授权/防覆盖。测试禁止模型和写库，没有全量discover。真实只读预检使用生产冻结/整理分段/分页/manifest路径；没有持久化新版本/运行admission或真实模型执行的验证，留待复核后授权执行。

[最终只读验证](gate/verification-8.json)确认原schema全表指纹、9条模型审计、9条段/页执行账、3条整理缓存和原池不变；919个外围文件、73个历史gate文件、原REPORT前缀、HEAD/暂存区、node_modules软链不变，`git diff --check`通过。不git add/commit，不写外部实验目录，不打印密钥，不重启/部署/发布。

执行命令见 [PREFLIGHT-SUMMARY-8.md](gate/PREFLIGHT-SUMMARY-8.md)。`--authorized-tokens 4202000` 指含已用的原池总上限；输出为尚不存在的 `gate/result-8.json`。**本轮未执行该命令。** `claude_review_status=PENDING`、`ready_for_execute=false`、本轮花费授权0。

Now：执行器、新内容接线、三次全部整理的预算与零调用验证已完成。Later：Claude独立复核，另获授权后执行。Not needed：跨版本签封重绑/缓存复用、第四次运行、平台代码/模型政策改动、新服务、大规模评测。创建WAITING_FOR_CLAUDE_8后停止。

GATE8_READY


## 方案 A 结果诊断 9（只读，2026-11-09）

**DIAG9_DONE。诊断完成；现有结果不足以支持生产切换整理关思考：NOT READY。** 详见 [DIAGNOSIS-9.md](gate/DIAGNOSIS-9.md)、[脱敏逐项证据](gate/diagnosis-9.json)及[只读复现脚本](gate/diagnose-9.py)。本节基于已产生的 result-8、旧 result-5/result-4 和隔离审计；上面的预检 8 停点保留为历史记录。

- **MC03463：关键原行未漏送。** batch0m 的 F0024 与 result-8 的 E0020 是同一段 72 字原文，临时标记和执行日期都保留，背景与目标执行日期同日；两次新回答未引用该行或 R3。原文直送曾明确解释为出院带药，冻结出院文书也有同药，但不能凭此消除结构行执行语义的歧义。新两次理由没有说明该时段判断，不能替其推定内部推理。v1.1 只是 A/B 未命中而保留原标签；参照不能被当作再次独立确认，也没有证据直接判其必错。本轮不改技能口径。
- **MC01674：unique-label/v1 在实际采纳链丢失。** 冻结执行合同/请求有该字段，`bind_items` 的覆盖快照投影遗漏，采纳器及补问仍按旧范围规则工作。首问缺 7 项，第二页 `items` 另含 98 个字符串；两页补问都已答全。最终 7 项未完成包括 4 项证据硬错、2 项纯范围码错、1 项标签菜单错，另有一项硬错同时伴范围码错；不是 7 项仍缺答或主动人工。旧回答离线重算 15/16 可复现，新回答同字节补齐政策仅为 12/16，均非新模型实跑。
- **关思考未证实生效。** 实送 hash 验证只有嵌套 `chat_template_kwargs.enable_thinking=false`，无顶层关闭字段；MC03463 两段仍返回 reasoning tokens 7,908/11,018，MC01674 为 4,982/11,140。原始思考文本及字符长度未被 packet 解析器保存，不能填 0。MC03463 两次 enabled 请求 hash 完全相同，输出变化来自返回提议数量/粒度与思考长度变化；没有服务端证据可进一步归因。建议先维持显式 enabled，后续获授权再核实当前网关开关和输出上限。
- **实际用量：** 方案 A 共 21 次，输入 604,916、输出 208,067，合计 **812,983 tokens**；其中整理 266,077、判断首问 342,969、补问 203,937，与原池 known 完全对齐。按官方公开输入 1.8/输出 10.8 元每百万的参考价约 **3.3360 元**，不等于中转实际账单；本轮三份次平均 158,910 tokens、约 0.6489 元。原文直送独立池另有 3 次/169,984 tokens；含对照共 **24 次/982,967 tokens**。详细逐阶段及不同均值分母见诊断报告。

本轮模型调用0、gate执行0、数据库写入0，未改产品代码/技能/配置/运行状态。主隔离 schema 173 表前后及独立连接回读指纹一致，B2a 对照 schema 也核对前后不变；21次实际 payload hash 全部与审计匹配，判断检查点验签及 batch0m 冻结 messages hash 复原通过，预检8冻结 runtime 文件 hash 不变。`git diff --check`、交付链接/清单及用量校核通过。没有运行测试或 gate 代替上述证据。

Now：只读诊断与逐项计数交付完成。Later：授权后修复政策投影/一致性断言、核实思考参数和来源执行语义。Not needed：本轮补跑、放宽证据硬错、增加补问轮数、改业务规则或启动大评测。

DIAG9_DONE


## 诊断 9 修复

**FIX10_READY，等待 Claude 复核。** 范围政策漏传和证据分层口径已修；MC01674 开思考复跑预检通过，思考开关探针只准备未执行。交接、预算与两条执行命令见 [PREFLIGHT-SUMMARY-10.md](gate/PREFLIGHT-SUMMARY-10.md)。本轮模型调用0、探针调用0、真实执行0、业务库及原隔离库写入0；不 git add/commit，不重启/部署/发布，不动 node_modules。

范围根因是 `bind_items` 投影丢失冻结的 `answer_scope_policy`。已先写真实 source-row 绑定路径的失败测试，再让 binder 深拷贝该字段；请求、覆盖快照、采纳与补问 `scope_owner` 现一致。只复制实际存在的政策，旧快照不补默认值；唯一标签可推导范围，冲突/多义或非法组合仍拒收。

证据口径按用户11-08政策及本次明确裁定调整：本请求真实送达的标准材料即便绑定其他检查项，采纳并记 `evidence_bound_to_other_check`；真实叙述/背景被标为非对象角色时规范为背景，记 `background_evidence_role_normalized`。原始标签与回答留存；警告不降级、不触发无必要补问。未知/未送编号、跨对象冒充原行、非法标签×范围、伪造来源身份，以及来源权限/窗口/manifest 错误继续硬拦。首次核对、保存再核、无问题复核、重建与回读一致。**诊断9将前两类真实材料问题视为硬错的旧建议由本次用户裁定取代**；历史文件不改。平台仅修改两个通用服务文件，没有业务词或病例特判。

### 已签封回答重算

[replay-10.py](gate/replay-10.py) 对10份唯一判断/补问检查点逐轮验签，使用本请求实送 manifest 和来源授权，只读重算，保留首个已采纳答案；不改任何旧回答或结果。证据见 [replay-10.json](gate/replay-10.json)。

| 来源 / 病例 / 整理 | 采纳 / 分母 | 模型自动 | 主动人工 | 宿主不适用 | 硬拒 |
|---|---:|---:|---:|---:|---:|
| result-8 / MC01674 / 关 | 15/16 | 12 | 3 | 0 | 1 |
| result-5 / MC01674 / 开 | 15/16 | 13 | 2 | 0 | 1 |
| result-8 / MC03463 / 开 | 4/4 | 1 | 0 | 3 | 0 |
| result-8 / MC03463 / 关 | 4/4 | 1 | 0 | 3 | 0 |

MC01674 关思考 A2、A3 的真实标准引用转为警告，D3 的 E0208 规范背景；B3 保留原本就该采纳的首答主动人工，忽略旧补问。只剩 C4/check_4 的非法 `not_applicable`；旧开思考只剩 C3/check_3 的同类非法组合，均为 `invalid_label_scope_combination`。模型自动率分别 **75% / 81.25%**，不把主动人工计作自动结论。MC03463 的模型项仍为 `issue`，本轮不改技能业务规则或参照结论。

旧 result-5 当时没有冻结新范围政策，所以15/16明确是修复后合同的内存反事实投影；保留历史范围语义、仅应用新证据口径仍为9/16。result-8 同样保留其缺政策覆盖快照时为12/16。JSON并列记录这些口径，未给旧运行静默升级。重放不等于新实跑，补问集合与新整理结果都可能变化。

### MC01674 开思考复跑预检与探针

已读技能创建协议和现场能力/资产来源，按用户本次已明确的方案复用 `per_check_packet/v2`、原技能/规则/资料、背景声明和原池。未来由 [run-gate-b2c-10.py](gate/run-gate-b2c-10.py) 创建1个新测试技能版本、1个新技术运行，全新整理；[skill-content-b2c-10.json](gate/skill-content-b2c-10.json) 与gate7业务内容字节相同，新版本冻结 `packet-answer/v2 + unique-label/v1` 并由修复后 binder 保留。package/template/新知识规则资产、生产发布和UI均N/A，没有新业务能力或发布需求。

[preflight-10.json](gate/preflight-10.json) 通过实际只读冻结、source-row绑定、准备、分页、manifest和补问路径核对：仍4对象×4项，背景按类型完整读取33/23条；两预测页各2条目标、54条背景，政策和补问owner一致。两段整理U=18,897/18,176，整理预占69,841；判断页U=50,128/50,087，最坏一次补问U=51,512/51,439；每页255个非空补问子集容量阻断0。

原池上限 **4,202,000**，已用 **812,983**、unknown/inflight=0，剩余 **3,389,017**。本次预占硬上界 **1,640,913**，含已用 **2,453,896**，余量 **1,748,104**；本次预测 **338,543**，含已用 **1,151,526**。硬上界为69,841＋最多4对象页×2次×(180,000＋16,384)，不是依赖预测分页的估计。该上界依赖冻结输出容量合同；供应商曾违反 `max_tokens`，物理用量绝对上限尚未证实。当前不改容量/传输政策；历史开思考只预测大小，不复用其准备身份或响应，每次实际发送重新计数。

[probe-thinking.py](gate/probe-thinking.py) 仅准备：固定合成算术文本、3种关思考位置＋1个开启对照，每次max_tokens=512，本地总估计 **2,860 < 5,000**，执行须显式4,999授权。形状依据官方Qwen/阿里云兼容文档及现有transport支持；未验证当前中转支持，不改全局配置。只记录变体、HTTP状态、reasoning_tokens、content长度、是否超max_tokens，缺字段留null；不记录密钥、地址、正文或思考文本。无重试/重定向，异常或超限即停；探针入口本轮从未执行。由Claude复核后按交接文件命令运行，独立于祖先池账。

### 验证与停点

先写7项复现，修前13个断言失败，修后 [7项通过](gate/tests-fix10.log)；[既有回归55项](gate/tests-regression-10.log)、[新执行器合成admission等16项](gate/tests-executor-10.log)、[探针纯函数/AST检查4项](gate/tests-probe-preparation-10.log)，合计 **82项通过，0失败、错误或跳过**。探针测试不执行入口；无后端全量discover，没有持久化新admission或新模型实跑验证。

[最终只读验证](gate/verification-10.json) 核对原隔离schema173表、原池及21条审计前后不变，并另开连接回读；历史gate及其他工作区文件、报告旧前缀、HEAD/暂存区和node_modules软链不变，`git diff --check`通过。相关日志、脚本和清单均在本工作区，实验目录只读。

Now：本次修复、四份真实回答重放、MC01674开思考预检与探针准备完成。Later：Claude独立复核及授权执行；核实中转思考/输出上限和MC03463来源语义。Not needed：第二轮补问、扩大标签菜单、改业务判断、跨版本缓存协议、新服务或大评测。`claude_review_status=PENDING`，`ready_for_execute=false`，本轮花费授权0；创建WAITING_FOR_CLAUDE_10后停止。

FIX10_READY


## 修复 11

**FIX11_BLOCKED：代码修复与离线验证完成，双复跑的完整运行预算保证不足。** [交接摘要及两条 gate / 一条探针命令](gate/PREFLIGHT-SUMMARY-11.md)。本轮模型、探针、gate实跑均0；业务库、原实验schema写入0，未新建实验技能版本/运行，不 git add/commit，node_modules软链不变。

### 查实与改动

- 已签封记录和原池查明：整理第2段预占34,560、实际38,652，超4,092；原 `settle_packet_attempt` 设置 `packet_overrun`，后续 `reserve_packet_attempt` 直接因标记返回 `total_token_cap`。原池实际只用872,280/4,202,000，子池59,297/10,000,000，两个判断页均未发。现在按实际结算、保留超额披露；所有祖先/阶段池余额能覆盖本次预占就继续，只有真不足才停，留 owner/额度/余额/缺口。先检查全部owner再写预占，保留未知占额和幂等结算。
- 容量合同区分正文和思考，支持经验证路由的顶层 `thinking_budget`；当前中转支持未验证，保持unsupported。已核对[官方参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)和[模型卡](https://help.aliyun.cn/zh/model-studio/qwen3-6-35b-a3b)：新测试合同暂按正文16,384＋最大思考131,072预留147,456；关思考预留16,384。文档界不能冒充中转物理界已证实。
- 隔离候选路由改为顶层 `enable_thinking`，只准备未来写隔离副本。实际payload形状、返回reasoning状态、预占/实际/超额进入审计；missing usage保留null。关思考若返回reasoning，先结算再停，不能算作真关对照。判断模型、采样、max_tokens、开思考及并发不变；增加的只是容量记账预留。
- 整理提示词强调逐字原句、原unit_ref、不以栏目关键词当quote、不把未提及填成明确否定，合并同引文多栏目并紧凑输出。没有新增处理侧条数/长度截断、模糊找回或跨单元救回；平台代码无新增业务词。

### 签封响应与离线误伤检查

[analysis-11.json](gate/analysis-11.json) 验签六个检查点，逐字核对请求/实送hash与原处理对象；三次同段messages一致。

| 来源 | 第1段找回/提议 | 第2段找回/提议 | 合计 |
|---|---:|---:|---:|
| result-5 | 4/5 | 36/36 | 40/41 |
| result-8 | 4/4 | 44/44 | 48/48 |
| result-10 | 4/4 | 32/147 | 36/151 |

最新第2段丢弃115条：not_found113、ambiguous2，栏目/单元/字段格式错0，截断0。109条not_found被标成explicit_absent而仅给短quote，大量为栏目关键词；另4条present能在其他单元找到，2条present有多处匹配。三次均finish_reason=stop，最新JSON正文本地9,808 tokens，供应商completion22,888不是正文长度。原文找回失败主要为无效摘录/归属，不是JSON被截。

改后重放与原签封处理对象完全相同，**124/124** 原有效提议保留，原拒绝不变，额外误伤0。新提示词能否改善模型行为未实跑，不能由重放宣称已提升找回率。历史模板关闭结果也不能当真关思考证据。

### 双复跑预检与阻塞

已读技能创建协议及能力来源索引，按本轮明确接线复用原per_check_packet/v2、skill、资料/规则及背景声明；未来两个新测试版本/运行，各自重新整理，原池不重置，无跨版本缓存/签封重绑。目标4×4=16不变，背景MEDICATION33/V_MEDICATION23不变，source-row绑定和补问owner一致，预测页每页255个补问子集容量阻断0。

[preflight-11.json](gate/preflight-11.json)：原池余额 **3,329,720**。整理开启/真关闭的完整运行保守硬界分别 **2,429,339 / 2,167,195**，合计 **4,596,534**，含已用 **5,468,814**，比原总额度多 **1,266,814**。硬界按最多4对象页×首问/一次补问×(114,688+147,456)，不能用历史两页替换。历史材料预测分页预占合计1,988,210；历史实际用量加真关闭本地正文估计约571,155–577,906，仅为粗估，不替代硬界。

因此当前两条执行命令会在凭据、写注册表、创建版本及发送前拒绝 `joint_hard_bound_exceeds_original_pool`，未扩大费用池或暗改判断参数。**修复本身解除错误锁存，不代表两次最坏情况已获得预算保证。**

小探针 [probe-thinking-budget-11.py](gate/probe-thinking-budget-11.py) 只用合成算术短文；默认顶层关闭，加可选参数才测32/128思考预算。正文各128，本地预计1,483 tokens<3,000，授权2999。缺reasoning usage/缺预算压力不判有效，HTTP/未知费用/超预算即停，无重试，不输出密钥或原文。服务端若忽略思考上限，无法以客户端参数保证物理费用绝对低于3,000；本轮未运行。

### 验证与停点

最终定向回归 **74项**、执行器/探针纯准备检查 **7项**、真实PG事务 **4项**，共 **85项通过**。真实PG仅使用新建合成schema `b2_fix11_4d9c17d909cc49cba39638a622b2df4f`，保留复核；原实验173表与原池不变。没有全量discover，也没有把未执行的整类PG回归算作通过。最终完整性回读见 [verification-11.json](gate/verification-11.json)。

Now：修复、审计、离线分析和预检/探针准备完成。Later：Claude复核及合成探针；核实输出界后重新预检，仍不满足时另定约束。Not needed：新费用池、扩大额度、擅改判断预算、模糊摘录匹配、新服务或大评测。

`claude_review_status=PENDING`、`execution_budget_ready=false`、`ready_for_execute=false`。创建WAITING_FOR_CLAUDE_11后停止。

FIX11_BLOCKED

## R 第 0/1 轮

**R1_READY：运行侧有界收口、真实零模型合同链和冻结接口完成。** 这只签收本轮 R；不代表桥接创建侧、普通作者路径、PDF 或真实路由已放行。接口见 [INTERFACES-F1-F4.md](INTERFACES-F1-F4.md)，可追踪文件清单见 [files.txt](files.txt) 与 [checkpoint-R1.json](checkpoint-R1.json)。

### 本轮修改与根因

1. **fix11 改为单次准入，未执行。** `run-gate-b2c-11.py` / `preflight-11.py` 使用新预检 schema v2、一个显式模式、一个运行；旧双次 `preflight-11.json` 保留 FIX11_BLOCKED 历史。原余额3,329,720，开启/关闭的单次保守界2,429,339 / 2,167,195，各自可容纳，但不保证两次最坏情况合计。持有同池 PG session lease 才能准入；当前余额须与预检一致，unknown/inflight必须为0。上一运行未结束（含首笔预占前崩溃）或留下路由/协议停点，不能借新预检绕过。结算后按实际占用重新预检下一份；不重置池、不提额度、不改判断配置。没有生成新的可执行预检或创建真实版本/运行。
2. **F1 白名单与冻结投影收敛。** `CONTENT_FIELDS` 补 `packet_runtime/answer_contract/judgement_policy`；`material_plan` 保留既有独立通道。`packet_v2_contract.bound_content` 成为 binder 投影 owner，保留 packet_spec（版本 packet_execution 的同值表示）、答案/范围/判断/准备/输出合同及身份；必需声明缺失即报错，历史 opt-in 缺失不补默认值。创建侧 `ResultContract/SkillDraftSpec` 所需字段已逐项写在接口文档，未改 B 的 schema、authoring 或前端文件。
3. **F2 查实后不加字段。** [来源描述](source-description-R1.json) 冻结55份原始来源、35,646 detail、35,651物理单元、19种原始类型。原始 data_type 与由 data_source 生成的目录 document_type 是两个命名空间；单元正文hash、类型、detail身份、区间、全分母均对冻结资料核对。13种已核正文类型与结构类型当前可按现有目录无损分开，故不增加 source_data_types。CASE_INFO 是含 summary 的结构记录，必须通过背景 source_sets 保留完整原行；未知类型不自动推断。本描述不是通用HIS字典，也不证明一个detail中的嵌套结果已逐结果枚举。
4. **否定语义保持来源边界。** 现有 fix11 提示已区分 explicit_absent 与未提及，本轮补正反例验证：可定位原句才保留模型标注；被拒提议不形成事实，只有拒绝提议时栏目为 undetermined并提醒；完整整理未摘到才为unmentioned。原定位规则、歧义拒绝、单元边界保留；不做模糊救回、不跨单元搬救、不设每栏固定条数。

按实际结算/余额够继续、顶层enable_thinking、reasoning缺失留null等既有fix11代码原样保留（文件hash与本轮起点一致）。中转思考和总输出上界仍 UNVERIFIED；历史官方文档预留不冒充中转物理保证，R1_READY 不等于 ready_for_execute。

### 真实消费者链与验证

新增 `test_b2_r1_chain_pg` 经真实版本API保存、版本列表回读、admission、构包、bind_items、采纳/一次补问、PG报告保存和历史JSON回读。仅替换模型响应边界；来源、枚举、准备、binder、台账、采纳与保存均走现有owner。非空背景 source_sets、栏目 reading_scope、参数、计算、答案/判断政策等在消费者处逐字段对比；2目标×3项=6，首答1项、补问只问其余5项，首答保留，目标外背景不增分母，正文整理只收到声明目录的完整原单元。最新 [链路回执](r1-evidence/chain-receipt.json)、[合成报告](r1-evidence/chain-report.json) 与 [复验日志](r1-evidence/chain-pg-final.log) 已保留；独立测试schema由fixture清理，不写业务库。

定向验证 **141项通过，0失败/错误/跳过**，无后端全量discover：

| 证据 | 数量 | 证明范围 |
|---|---:|---|
| [纯测试](r1-evidence/pure-regression-final.log) | 100 | 新白名单/投影、历史opt-in兼容、否定/拒绝语义、单次预算/重预检、原fix10/11与v1合同回归；纯测试禁数据库连接 |
| [真实PG运行回归](r1-evidence/runtime-pg-final.log) | 23 | 版本/历史合同链，分母、首答保留、取消/补问失败、未知结果恢复、旧v1实链及保存回读；当前非空参数/计算的链路另复验1项通过，不重复计入总数 |
| [运输/预算/准入PG](r1-evidence/transport-pool-final.log) | 18 | 未知费用不重发、祖先/阶段原子预占、并发、实际超额/迟到回执/幂等、真不足、单次lease竞争与异常释放 |

首次PG回归的两个旧替身在关闭思考时仍固定回报 reasoning_tokens=10，触发了正确的违规守卫。已只修正这两处成功场景替身为0并复验；“返回思考仍须按实际收费后停且不重试”的负例继续通过，生产守卫未放松。初始失败日志保留，不算通过证据。

[最终只读核验](r1-evidence/verification.json)：原gate隔离schema全表指纹、原祖先池完全不变；历史报告前缀、Git HEAD/暂存区、node_modules软链不变；`git diff --check`通过。本轮生产文件只改3个运行owner：`per_check_packet_contract.py`、`packet_v2_contract.py`、`structured_table_result_service.py`。模型调用0、gate入口执行0、新预检入口执行0、业务库写入0；未git add/commit，未改sol D的offline目录。

### 检查点与后续边界

`checkpoint-R1.json` 给出白名单每个文件sha256、已有B2继承/本轮修改/新增的区分与累计tracked diff；新文件按白名单原路径交付，不拷活动树。`database_pg.py` 的既有B2差异未由R改动，接入仍归集成人；目录service和authoring测试的两个既有改动不纳入R补丁，其依赖hash单列给各owner，不能当R新写入。

Now：本轮收口、接口、可追踪检查点完成。Later：B创建schema及普通稿真实接入、O对拍；L复核路由证据和授权实跑；P核准/适配PDF。Not needed：新增运行器/来源协议、每栏限条、模糊定位、第二轮补问、扩大费用池、发布/部署。

verdict：R1_READY

## 汇合一（R2，2026-11-09）

**JUNCTION1_READY。三个桥接阻断已关闭；两份完整 B1 合成稿通过真实 API，从作者确认生成到未发布版本、试跑、整理/判断/一次补问、报告保存及回读。真实模型调用0，业务库写入0。** 这签收的是零模型合同闭环，不是普通 member 或真实模型验收。

### 目标、根因与最小接线

本轮完成条件：不手改运行 JSON，桥接的用药类、检验类完整稿均走现有 preview-stream，十个冻结字段跨保存/admission/bind/请求/采纳/报告/回读不丢；资料未采用编辑不影响旧版；分母、部分完成及主动人工可对账。技能创建协议和能力来源索引已读；用户本轮明确授权这份接线实现，不重复索要确认。复用当前 `per_check_packet/v2`、既有注册表、原行枚举、整理、预算、补问、报告与 API。业务 skill/知识包库存 N/A：只用两份合成稿，不选择业务资产。引用/判断安全沿 F1–F4 实际 owner 验证，不签临床正确性。旧 guide 引用的 `tasks/skill-framework-v2/goal-2026-10-16.md` 在本工作区缺失，本轮以当前代码、用户总计划和已确认接口为依据。

1. **获准配置**：B 的 load_capabilities 没有生产读取点；不能从实验技能或业务空 model_capacity 猜值。新增 `packet_v2_contract.authoring_bridge_runtime`，从现有精确 `patient_record_skill_run` 任务路由读取 `model_capacity.packet_v2.authoring_defaults`。这是管理员批准的平台默认生成参数，完整字段必须显式给出，nullable 也不可漏。两阶段均经同一容量 owner 校验；tokenizer=null 明确批准既有保守字节上界，非 null 因缺打包路径拒绝。桥接 admission 沿同一精确任务路由冻结模型/提供方/配置版本，核当前批准与保存参数一致；批准缺失或变化时，生成返回503，试跑在创建 general_run/发送前拒绝。批准方式见 [APPROVED-RUNTIME-R2.md](APPROVED-RUNTIME-R2.md)。本轮仅测试库合成登记；业务真实批准仍留给 Claude 向用户确认。
2. **来源读取**：`patient_record_snapshots.authoring_bridge_sources` 直接读取 R1 已核描述的结构投影 `backend/app/assets/record_source_description.json`（已加入 wheel package-data）。提供记录类型、名称字段、原行单位、目录范围、版本及上游描述hash，不读业务病历，不给作者技术映射输入。候选仍走真实版本 ACL/枚举；桥接实际运行也核来源类型、映射版本及自由文本原文形态，新类型/漂移明确报未核范围，不按任务名或关键词猜。
3. **资料冻结**：旧 `validate_source` 把当前 editable revision/raw hash 当成已生成版本身份。桥接改用确切 generation_key、skill/version、PG-owned form_source、candidate_hash 和 checkpoint 见证；attach 按 generation_key 选代，读取本代确认 candidate.resources/reference_basis。当前 basis_file_ids 不再热读。同 revision 多代与未采用文字/资产修改不影响旧版；ACL 继续产生既有可见资料缺口，身份/字节漂移硬拒；普通旧表单和发布基线保护保留。原脚本 `tasks/b2-bridge/reproduce-reference-source-gap.py` 现 exit0；before/after均准入、checkpoint与旧版本不变，结果归档到 `r2-evidence/reference-source-gap.json`。

与上述阻断直接相关的桥接生产文件最小改动只有 `authoring_runtime_bridge.py`：generation_key 纳入 capabilities hash，避免生成参数/来源变更后复用旧代；read_sample 调来源 owner 的已核范围验证。没有改其他 authoring 文件、frontend、能力目录/验收元数据、offline 或数据库 schema。运行读取和冻结依然各有唯一 owner，不新增执行器、表或服务。

### D01 / D02 核对

- **D01**：compiler 的 source_rows 只声明已选类别及作者勾选的精确名称，`field_value_sets={}`；不带途径筛选。合成资料同名两条的 route 分别A/B，两条均被枚举且分别保留为对象。旧实验按途径过滤与当前作者确认语义不同，不能为了追平旧分母添加过滤。
- **D02**：栏目只声明 R1 13种已核自由文本所对应的四类目录：入院记录、病案首页、日常病程记录、出院记录。结构目录无交集，不加 source_data_types。实际整理只收到一条完整病程正文（含明确否定与后续更正），未收到结构镜像；CASE_INFO的summary作为完整结构背景保留。

### 零模型 API 实链及断言

测试 `test_b2_junction1_pg.Junction1PG` 复用 B 的两份完整问卷答案，经创建/编辑/十题确认/complete、GET/PUT bridge、真实样例 candidates/preview、prepare、**POST generate**、版本列表回读，再用结果给出的现有 preview-stream 入口启动。没有用手写 skill content 替代编译输出，没有把 stream/admission/报告替换成理想对象。只在 `_call_llm_with_tools` 进程内返回合成响应；真实源读取、预算预占/结算、整理签封、绑定、采纳/补问及持久化照常执行。数据库连接工厂和临时 feature flags 仅用于隔离测试环境；没有豁免目录/权限/容量/运行门。

| 稿件 | 原始detail / 目标 | 背景成员 | 首答→一次补问 | 最终分母 / 采纳 / 技术未完成 / 主动人工 |
|---|---|---|---|---|
| 用药类 | 8 / 2 | 7（含目标2，不另加分母） | 请求4对采纳1；仅缺失3对补问，采纳2 | 4 / 3 / 1 / 1 |
| 检验类 | 8 / 2 | 7（含目标2，不另加分母） | 请求4对采纳1；仅缺失3对补问，采纳2 | 4 / 3 / 1 / 1 |

每份整理1次。实送中目标2条、目标外背景5条；背景不作答。`expected=4=model3+host0+uncompleted1`；主动人工1是model3的子集，不重复计分母。未完成项仍为技术缺口，不能变成作者的“资料不足”。首答已采纳对不进补问。两份报告状态均partial，原对象×方面全保留。

十个冻结字段逐消费者同值：packet_spec、judgement_policy、answer_contract、fact_preparation、route_identity、runtime_config、skill_version_id、content_hash、output_contract、answer_scope_policy。整理 runtime_config 明确按已批准独立 profile 比较（判断max_tokens=4096、整理=2048仅为测试值），不是误要求两阶段参数相同；实际两个 capacity_contract 也各自对照 admission 快照。版本列表与compiler声明同值，报告API回读与PG JSON全等，未采用编辑后仍可试跑，生成历史可恢复确切run_id。

合成报告、十字段与逐消费者回执：`r2-evidence/{medication,laboratory}-report.json`、`junction1-receipt.json`；请求/包hash摘要见两份diagnostic。测试 schema 与临时文件退出清理，报告是保留的证据副本；没有浏览器/发布验证。

### 验证回执

可重现命令（仅本地隔离测试库；不读业务.env）：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_b2_bridge_test \
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b2-r2-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/run-r2-tests.py
```

- `r2-evidence/focused-regression.log`：**194 passed，147.365s**。新接点/两类完整B1闭环、缺失/变化批准、来源漂移、R1字段链、v2容量/运输/整理/采纳/一次补问/取消恢复、桥接与v1合同、四项旧资料门定向回归。未跑全量discover。
- 追加真实attach边界的同revision串代反例与完整来源/背景分母断言后，`junction1-final.log`：**3 passed**。是上述3项PG测试的补强复验，不重复计入194个独立测试。原复现脚本另行exit0。
- 原资料反例已通过；新增安全反例仍拒绝伪造/缺失generation、资料身份和字节变化，撤权仍实时产生资料不可用缺口；缺失/改变批准不创建运行，也不触发模型。
- `isolation/database-connections.log`、`repro-isolation/database-connections.log` 只有 `yxdp2_b2_bridge_test`，两份nonlocal-attempts均0字节。模型运输出口设抛错；无真实模型/探针/gate执行、无业务库写入、无服务重启/部署、无git add/commit。`git diff --check`通过，HEAD保持a23c979d0、暂存区为空。

### 汇合二仍差什么

**能力资格**：sol D 当前四条精确packet v2目录能力与实际使用的material/tool绑定仍需当前实现hash下的真实member验收；pending不能写成passed。还存在 D 在 `offline/REQUEST-A-CATALOG.md` 提出的旧 `material_blocks/templates.py:assert_template_selection` 硬门：material_plan无template的member先被 `material_blocks_trial_admin_required` 拒绝。需在汇合二按其精确目录guard接线并验证，目录passed本身不会解除旧门。本轮不扩成member放行，也不把admin合成通过当真实验收。

**获准路由**：管理员尚需基于实际网关证据批准完整model_capacity.packet_v2及平台authoring_defaults、真实额度与计数策略；业务库此前空配置的状态本轮未重查、未改。审批点已具备，真实配置未批准；沿L证据确认思考参数位置/效果与总输出界，不能复制测试库或旧实验值。

**真实运行**：在获准普通member账号、真实来源/依据资料ACL、冻结当前代码/配置/精确绑定下，用两类真实B1生成版本走真实模型与报告回读，由C独立核对。真实模型质量、专业正确性、真实KB引用闭环、浏览器用户路径本轮未证；合法partial只证明隔离与完成语义，不充完整成功。真实调用与所需预算另按既有授权，不自动调用。

Now：本轮三个阻断、D01/D02及零模型汇合一已闭合，停止扩写运行主体。Later：上述member/路由/真实模型汇合二、PDF核准来源及既有独立范围。Not needed：新执行器、业务词分支、第二轮补问、抄实验参数、扩大评测/额度、发布/部署。

交接：`checkpoint-R2.json` 与 `files-R2.txt` 列本轮白名单和sha256，`checkpoint-R2.patch` 只含白名单tracked累计差异；未跟踪文件按白名单读取。R1与B依赖、D并发目录依赖分别单列hash，不导出或覆盖D文件；没有复制整棵活动树。

verdict：JUNCTION1_READY

## 汇合二准备（R3，2026-11-09）

**J2PREP_READY。member旧模板门及实链中新发现的运行admin门已按同一目录guard接通；真实台账阶段投影、合成探针、完整PATCH草案和两类真实B1验收步骤已交付。139个不同定向测试通过。模型调用0、探针执行0、业务库写入0。** 这是准备就绪，`ready_for_execute=false`；没有把真实目录审核、中转硬界、管理员批准或真实member验收签成通过。

### 目标、根因与接线

本轮完成条件：普通member在目录具备资格时可保存/试跑显式v2，pending仍拒绝，旧轨行为不变；前端可读真实阶段；当前精确路由的全部容量消费者和最小影响PATCH可审核；真实试跑步骤/预算/停点可执行前复核。已读总计划、R2报告/批准读取点、创建协议及现场能力来源。用户已明确授权这份接线；不创建业务技能/知识资产，业务硬判N/A。复用现有packet v2、目录guard、台账、preview API、注册表和原预算owner，不扩大架构。

1. **处理REQUEST-A-CATALOG。** `material_blocks/templates.assert_template_selection` 开头接D现有 `assert_packet_v2_catalog_selection`；只有明确v2且目录guard通过才跳过旧无template硬门。pending、错误版本/绑定/材料证明仍拒，非v2继续旧模板判断。没有改D文件、pending记录或另造模板。目录现有“完整获批证明在实现漂移后可标stale且保持资格”的政策保留，不私自改变为一律拒绝。
2. **实链发现第二硬门。** 真实member版本保存/启动后，在 `per_check_packet_service.authority` 被固定 `packet_admin_trial_required` 拒绝。这与本轮member目标同一因果链；对非admin的studio_eval同样复用精确v2 guard，非v2仍原admin限制。来源实时revalidate、版本/分母身份、路由批准、预算及证据门继续原样执行。新增反例验证运行中也重查目录，不能靠保存时通过永久绕过。
3. **F4真实进度。** 新的薄投影 `packet_v2_progress` 接到 `GET /api/v1/skill-editor/previews/{run_id}` 的可选 `packet_progress`，只对显式v2且通过既有owner/来源ACL的运行开放。读取来源/整理/汇总在实际进入步骤时写既有事件；整理分段、判断页、补问读持久台账。无计时百分比，不把页success当检查complete；最终completion直接保留partial/技术未完成/主动人工分母。处理了claim已提交但首次调用计数尚不存在的真实轮询窗口。字段、阶段优先级、并行和历史语义已追加到 [F4接口](INTERFACES-F1-F4.md)。C可直接按X-Run-Id轮询，stream正文不变。

本轮生产修改仅3个既有owner（templates、per_check_packet_service、skill_test API）及1个进度投影模块。**authoring_runtime_bridge.py、frontend/、runtime_capability_catalog_*、验收元数据与offline/均未由A改动。** 给C/D的交接分别为 `NOTICE-C-R3.md` / `NOTICE-D-R3.md`；取证须重取运行文件hash，不能继续拿旧snapshot当当前证明。

### 当前路由与落地草案

业务库只读核实并前后复查：精确 `patient_record_skill_run/chat` 当前指向 **qwen3.8-27b**，model_id=`llmm_50f0f6860d0547d08b39fb91f74a435b`，config_version=**60**；同模型为默认chat并有37条精确绑定。顶层容量已存在：191239 / 100000 / 16384及旧source。这个现场事实更新了R2“此前空配置未复查”的历史限制；不能据旧gate的3.6-35b决定本次模型或界限。仅查询路由、非密钥元数据；endpoint只保留hash。

[APPROVAL-PATCH-DRAFT.md](APPROVAL-PATCH-DRAFT.md) 列全直接/间接消费者：注册表/快照与管理API、runtime_limits、v1技能、普通/结构化/stream transport、工作流、Pi对话宿主/网关/输入提示、资料问答、v2生成/准入/整理/计数/预占。现场rg清单也保留。结论：**保留所有顶层原值再追加合法packet_v2可保持普通消费者S/O不变**；只发packet_v2的局部capacity会422，因为API整块替换且要求三个顶层数。非法packet_v2会连普通capacity校验一起失败，不能以“旧路径不用它”省略验证。

完整JSON见 `approval-patch-draft.json`，文档含准确PATCH路径、If-Match="60"示例、实施前重新GET配置版本的要求及每个数值依据/待核项。不会写config_version进不支持的body，不改默认模型或任务路由。全局版本递增/缓存失效、v2在途一致性门与确认hash变化是实际副作用，已单列；不宣称绝对无影响。草案的中转输出界/模板身份含DRAFT_ONLY、单次100万是待批准的额度提案，不是授权或已验证容量。本轮只验证结构与两阶段核算，不执行PATCH。

### 合成探针与实际执行前缺口

交付 [probe-thinking-budget.py](gate/probe-thinking-budget.py) 及[Claude命令/判读规则](gate/PROBE-THINKING-BUDGET.md)。三份合成短题：关闭、顶层思考budget32、budget128，可见max_tokens均32；参数形状复用当前transport。记录HTTP状态、usage/finish_reason、是否超过max_tokens/请求思考预算/审核总界，不打印key、endpoint、消息或模型/服务端错误正文。无重试、未知usage/运输或超界立即停，reasoning缺失保留null、计费不重复加reasoning。

现场官方文档：[Chat参数](https://help.aliyun.com/zh/model-studio/qwen-api-via-openai-chat-completions)、[当前模型卡](https://help.aliyun.com/zh/model-studio/qwen3-8-27b)。当前3.8文档将小thinking_budget映射为思考档位，32/128不能当已保证的小硬界；max_tokens对这类模型按可见回复解释。没有中转独立总输出界时，严格小于3000的物理费用保证尚不能成立；按4096档预留单个开启请求就超本探针2999授权。

因此脚本在读凭据/HTTP前要求绑定当前路由/配置的已审核中转总输出界证据，计算三次总界<3000；空的 `probe-thinking-budget-bound.example.json` 有意保持pending，不能直接运行。若Claude查不到既有中转界，保持不执行，不自动换模型/提额度/加生产传输参数。短探针观察也不证明长输入容量或物理上界；无压力明确unverified。本轮仅导入纯函数检查payload、usage与预算算术，没有调用探针main/run或生成执行回执。

### 汇合二真实验收草案

[JUNCTION2-ACCEPTANCE-DRAFT.md](JUNCTION2-ACCEPTANCE-DRAFT.md) 给出普通member真实B1两类稿，从十题确认、跨样例候选/显式预览、生成版本/重开、admission预算核算、实际preview-stream、F4轮询到报告/原始台账回读的步骤。F5最终DTO由C交付，不手改runtime JSON。运行前必须核本机实际进程代码、目录资格、真实ACL、当前获准路由及明确累计授权。

预算用真实材料的既有plan/count owner：整理按真实分段ΣR，判断最坏每对象一页、每页首问加一次补问；每次R=实际输入上界+获准总输出预留。每份前查各已有祖先/阶段/run的known+unknown+inflight，第一份结算后按实际余额重预检第二份；不为保证两份最坏情况先合并阻断第一份，不清原池。两个独立preview没有自动共享batch池的事实已写明，不能以字段名字代替累计授权。硬界/身份/权限/分母失真与费用未知停止；合法局部失败保留结果。packet_overrun历史标记本身不永久封余额足够的池，先按实际结算再区分根因。真实两份至多各一次，不追标签/好结果。

### 验证与检查点

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_b2_bridge_test \
TEST_ISOLATION_REPORT_DIR="$PWD/tasks/b2-runtime/r3-evidence/final-isolation" \
B2_JUNCTION1_EVIDENCE="$PWD/tasks/b2-runtime/r3-evidence" \
PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/b2-r3-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/run-r3-tests.py
```

- `r3-evidence/focused-regression.log`：**138 passed，94.702s**，全部命名测试，无discover。覆盖目录门、旧模板、v1合同/限额、两阶段capacity、真实PG v2/整理/取消/恢复/运输及预算。
- 最后收紧SQL为仅投影最新attempt的计数/round，处理首次调用前null窗口后，`projection-final.log`：**15 passed，14.688s**（含新增1项、其他14项复验），故共 **139个不同测试**，无失败/错误/跳过。6项探针/配置纯准备测试已含在138，不另累加。
- 两类完整合成B1的普通member真实API链：每份整理1次、判断首问4对、只补缺失3对；最终expected4=model3+host0+uncompleted1，主动人工1独立。真实轮询依次narrative→judgement→followup，claim首次调用前窗口正常；最终finished仍partial。证据为 `r3-evidence/member-progress.json`、两份report与原十字段回执。只替换模型响应边界，目录passed证明仅在测试进程内合成；不是业务真实能力验收。
- 初次测试真实暴露运行admin门，已按同一guard收口；另一个测试曾错误预设stale必拒，核对目录现行owner后改为验证既有政策保持，不改D代码。初始失败日志保留，不计通过。
- `r3-evidence/verification.json`：两份最终隔离日志仅yxdp2_b2_bridge_test，nonlocal-attempts均0字节；业务路由/容量/版本60前后未变、两次事务只读；桥接及D四文件起终hash不变；HEAD和空暂存区不变，git diff --check通过。R2报告前缀完整保留。

`checkpoint-R3.json` 列R3白名单、每文件sha256、起点身份和不导出的C/D/既有运行依赖。并发接入先核hash，不复制活动树或覆盖其他owner；未git add/commit，未重启/部署，未跑后端全量discover。

Now：本轮准备与定向机械验证完成。Later：Claude核中转证据/参数与额度批准、D真实目录审核、普通member两类真实B1模型运行及C前端独立验收。Not needed：新执行器/费用池、业务词分支、改全局模型、第二轮补问、长输入/准确率大评测、发布/部署。

verdict：J2PREP_READY


## 单模型切换准备（R4，2026-11-10；依据11-09用户决定）

**NOT READY / SWITCH_PREP_BLOCKED。单一大模型的现值清单、完整合法配置草案、串行管理员命令、恢复脚本及逐功能回归清单已交付；27项草案断言及63项现有离线单测通过（口径分开）。现有代码/接口尚不能完成“只改配置、全部入口统一且完整回滚”，不能执行写入。** 本轮模型调用0、业务库写入0、真实管理员HTTP请求0；两台测试机不动。

### 目标与现场

本机唯一大模型改为注册表思考版 `qwen3.6-35b-a3b`，准确model_id=`llmm_20c2c065f6864a4aa8fc458d74c25c53`，不是非思考SKU；向量/重排小模型保持原值。本轮只准备文件，不实现运行时代码。这个用户新决定取代R3“只给27B追加packet_v2、不换模型”的范围；旧APPROVAL-PATCH-DRAFT与approval-patch-draft.json作为历史保留，不能执行。

业务库在REPEATABLE READ READ ONLY事务中多次读取并rollback，起终config_version均**60**；7条模型、默认M27和37条精确路由起终完全一致。M35目前enabled、capabilities只有chat/reasoning、model_capacity=NULL；37/37路由及默认仍为qwen3.8-27b。另查到70条显式旧会话选择（70条均selection_locked）、416条旧模型active技术绑定；167个skill版本的实际运行配置字段没有模型覆盖，但108份authoring_meta保留M27创建溯源，不能改写历史。general_runs持久状态无running/queued；212条agent_run未terminal_confirmed和1条10-12旧heartbeat的非terminal host仍需核对，不据计数推断真实在途数。

完整原值（含JSONB的::text原值）、能力/资格检查、会话/运行元数据与endpoint hash见[r4-evidence/inventory-extended.json](r4-evidence/inventory-extended.json)；最终复读为[after-config.json](r4-evidence/after-config.json)。不查询患者正文，不保存key或含口令连接串，不打印provider明文endpoint。

### 交付与最小执行路径

- [SINGLE-MODEL-SWITCH.md](SINGLE-MODEL-SWITCH.md)：全部7个大模型、37条路由前后表、默认/会话/环境旁路、每个容量/生成数值依据、缓存/在途/确认影响、最小回归清单与Claude命令。
- [approval-patch-final.json](approval-patch-final.json)：仅给M35的完整model_capacity。accepted=221790（实测最大provider接受输入）、effective/engineering=180000、W=262144、visible output/max_tokens=16384、总输出工程预留32768；两阶段temperature0.3/top_p0.95/思考开、concurrency4、run累计100万建议、stage/batch=null、tokenizer=null；整理同参数、char_cap20000。32768高于既有逐次audit最大22888，但**不是网关物理输出硬界**，不能据此担保绝不超预算。
- [single-model-admin-draft.py](single-model-admin-draft.py)：先GET当前版本，再逐次If-Match/写后GET；当前apply/retire均在任何写入前阻断。未来最小路由顺序是PATCH容量→PUT **28条显式路由**→promote-default（自动同步其余**9条bootstrap**，保留标记）→确认/另批预算的验收→禁用其余5个enabled大模型。没有对全部37条PUT而破坏bootstrap，也不另调scenario-assignments重复写。
- 原值与恢复正文：r4-evidence/rollback-routes.json、rollback-model-capacity.json、session-switch-final.json、execution-plan.json。恢复稿先enable旧条目、恢复旧默认/9条bootstrap、PUT回28条原路由；容量原null目前无法恢复，脚本必须明确ROLLBACK_INCOMPLETE，不能假装成功。对本轮无写入receipt的回滚是NOOP。

### 实质阻点与原因

1. **管理员门与真实能力。** 只读调用现有前置检查：M35的vision为model_capability_not_supported，authoring为authoring_model_unqualified，default-agent资格也false。3条视觉路由和创建助手不能直接切；有历史资格记录不等于当前合格。不得凭模型名加vision或复制27B资格，Claude须另批真实调用预算并按最终能力身份评测。
2. **配置覆盖不了旧运行时代码。** patient_record_models固定27B、运行/启动ensure会改回15条病历路由，旧skill resolver也校验27B；旧check_runner每次resolve会改回3条路由。SourceQA及病历问答还校验27B/disabled；LLMClient的Qwen3.6工具和结构化提交会强制发送关闭思考参数。packet_v2批准不能覆盖这些路径。本轮只定位，不修改生产代码。
3. **完整回滚缺口。** update_model对capacity使用COALESCE；发null或省略都保留新对象，无法恢复当前SQL NULL。现有API也无快照restore入口；不能SQL直改或删建模型绕过。最小后续是管理员PATCH区分缺字段与显式null。
4. **实际运行身份与历史选择。** 8000监听pid3029的cwd为主checkout，其磁盘容量validator不接受packet_v2且缺packet_v2_capacity.py；cwd不证明已加载模块路径，因此不能把工作区离线通过当监听API通过。70条锁定旧会话不能由现有session PATCH批量换模型；最短既有路径是合格35B新会话，要求原会话续接则须另定授权迁移，416条技术绑定按正常rebind处理。本轮不触发重启、迁移、内部API或回执修复。

思考模式草案只允许enabled；现有RoutePolicy需受支持transport，沿B2发冗余顶层true，型号决定思考语义，不发false或thinking_budget。若要求连true也省略，当前owner没有native/omit枚举，须另修owner，不能自创schema。非packet路径仍发false是上述独立阻点。

### 验证与授权边界

```sh
PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/validate-single-model-draft.py
```

[offline-validation.json](r4-evidence/offline-validation.json)：**27项离线断言通过**，使用现有ModelUpdate、validate_capacity、RoutePolicy、GenerationDefaults/RuntimeConfig、freeze_capacity、payload/count/receipt owner；判断与整理均input_budget180000、reserve32768。覆盖28+9路由完整性、不完整批准/关闭思考/过小预留反例、思考文本分离及管理员脚本GET-only假客户端回放。socket与psycopg均被禁止，网络尝试0；没有导入测试bootstrap、没有discover、没有模型调用，也没有把假客户端结果称真实API/Node/浏览器验收。

[named-offline-regression.json](r4-evidence/named-offline-regression.json)：另显式加载request_options13、agent_model_stream18、SourceQaContractTests5、KB citation audit27，共**63 tests，0 failures/errors/skipped**；不导入test bootstrap，网络/数据库连接尝试0。它们证明当前选项/假流/解析/引文门既有行为，不证明目标SKU真实能力；现有“关闭思考”行为的测试通过也不能消除切换阻点。复现：`PYTHONPATH=backend PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/b2-runtime/run-single-model-offline.py`。

[verification.json](r4-evidence/verification.json)：起终模型/路由/版本一致；1895个生产源码文件hash起终一致；HEAD与空暂存区不变；JSON/语法/文件链接和新增文件无口令模式检查通过，git diff --check通过。frontend、authoring_runtime_bridge.py、能力目录文件均未修改。原REPORT前缀完整保留，未git add/commit，未重启/部署。

Now：只读准备与草案校验完成。Later：独立批准的最小运行时/回滚API修复、服务代码身份核对、Claude另批预算的资格/最小回归，再重建现值与执行稿。Not needed：保留第二大模型绕问题、改变向量/重排、新配置/路由/费用服务、改桥接/目录/前端、大基准评测或本轮发布。

verdict：SWITCH_PREP_BLOCKED
