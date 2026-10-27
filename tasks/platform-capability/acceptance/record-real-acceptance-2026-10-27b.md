# 病历能力主干增量重新取证（2026-10-27b）

**READY 8/8。** 本轮草稿未批准，8项 approved_by/approved_at 均为 null；正式登记未改。通过仅指输入、材料、来源、算术及失败语义，不批准临床判断。

## 每项结论

| binding | 结论 | 257d19a82 当前真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 10/10报告宿主绑定一致；7例completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 原三项顺序/绑定3/3；1轮两个有效子项均success/completed，不存在项明确failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 预取8个computed逐项来源/复算通过；动态选入5条、保留5条，宿主来源/实际交付/独立复算通过。 |
| `material.record.basics:material_plan` | 通过 | 首包4/4，pending=0，原版报告completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 首包7/7，pending=0，原版报告completed。 |
| `material.record.medications:material_plan` | 通过 | 1例29项台账complete；缺失/多余/重复、行/维度not_checked均0。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确id/version/variant一致；6例当前完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 6例当前完整成功，均有成功原文读取及核实引用。 |

## 目标、方法与边界

目标：在 `257d19a828f63fbf7522e3de59a17bb3ba3c777b`（#1175）上，沿用 [上一轮报告](record-real-acceptance-2026-10-27.md) 及其脚本、原四例、冻结资产重新取证。每项至少一例当前真实成功；精确模板/原文工具各至少三例当前完整成功；计算保留、宿主来源、实际交付和独立复算；前后目录、依赖、实现及监听身份一致。

Now：本次diff影响分析、冻结输入真实重放、受影响上下文/合同逐字段对照、未批准草稿。Later：独立审批、药师复核、未覆盖分支。Not needed：生产修复、资产改造、发布/归档、正式登记、无关全量测试。未发现已证实的生产代码缺陷。

已读AGENTS、开发指南、技能创建协议、能力来源索引和目录验证协议。复用实时库存，无创建/修改/迁移/改接线skill，生产实现及新接线确认N/A。临床硬判/非硬判N/A：只核平台证据合同。

主检出venv在工作区仓库根执行取证脚本，env -i并清空继承环境；开启敏感文件、外网及工作区外写入审计门禁。未读取、打印或搜索.env、backend/.env及密钥/令牌/JWT文件；隔离stale检查/上下文回归仅用内存合成设置，并封锁真实配置加载。API沿用本机已有调试身份，无令牌；只访问127.0.0.1:8000与127.0.0.1:5432/pharmacy_review。全部取证SQL先SET TRANSACTION READ ONLY。

业务写入仅正常运行及其派生审计。未改技能、版本、病历、资料、正式登记或生产代码，未碰PPI表格技能，未发布/归档、重启、访问远端、commit/push。正文、完整病历标识及引用内容仅在内存核对，交付为白名单摘要/hash。

## 变化影响与增量策略

现场git diff e90302afd..257d19a82只有3个生产文件及5个测试文件变化。29项登记依赖中唯一变化为agent_controlled_excerpt_contract_service.py，故8项implementation_hash全变；其余病历输入、材料、算术、模板、读取、结果合同及批量owner本次均未变。21个相关owner逐字节证明及17个历史局部边界见reused-owner-hashes.json、reused-evidence.json。历史成功计数复用为0。

| 变化 | 当前影响及取证 |
|---|---|
| chat.py将accept_message事务移入asyncio.to_thread | 属普通聊天接受路径。本轮现有病历技能走skill-runs/preview/batch-check，不走api_send_message；不宣称聊天延迟或线程池验收。 |
| build_composable_qfo_contract逐份改批量解析 | owner调用点在source_qa_service.py与agent_runtime_phase6_host_service.py；本次病历tool_runtime不调用该QFO builder。以同一真实KB快照执行旧Git对象与当前owner，逐字段比较上下文、顺序及整个冻结合同；病历实际冻结材料另与上一轮逐字段比较。 |
| library_document_chat_service.py新增批量并抽取共享字段构造 | 不在登记29项依赖内，已额外纳入部署字节核验；旧单份/当前批量对未就绪、缺失、重复/逆序输入和空输入直接回归。 |

当前重跑原正式批量、粘连时刻算术、原版单跑、29项材料和8项预取计算。对已诊断的模型占位符/JSON输出错误按原批量输入最多三次尝试，全部保留，不改资产。没有把旧单测/历史成功写成当前通过；本轮单元/全量测试数为0，真实运行与只读数据回归分开记录。

## 资料上下文与冻结合同一致性

context-consistency.json：冻结技能4份有效reference绑定中，旧/新均纳入3份、同一份DOCUMENT_SOURCE_QA_NOT_READY被跳过。3组上下文对照（原集合、逆序/重复/不存在、空集合）字段与顺序一致；有效集合75个叶子字段一致。2组冻结合同（真实绑定scope、无可读请求scope）整体一致；非空合同122个叶子字段及document_identity_hash一致。上下文hash `c2bce42097565b00e4e52ef9767cdf9d01aac220314d3ae67d48e4f063626b3e`；非空合同hash `b3f3af3606484d75afa08409566e5458b17fb0bdf5131ff09c1698fa76c4be9e`。

此回归使用同一REPEATABLE READ/READ ONLY快照、真实SELECT/ACL/源指针/chunk/结构限制及旧Git函数。PostgreSQL只读事务禁止FOR SHARE，适配器仅剥离行锁子句；未模拟查询结果。设置为内存合成开关/lexical_only，无外部语义授权。它不证明行锁并发、真实全局配置、普通聊天回答，也不计为8项真实成功。未人工制造坏指针/重复doc。

frozen-consistency.json：本轮13个运行的general_input及material/kb/context/contract字段与上一轮对应运行逐字段一致；完整skill_version_snapshot一致13/13。批量子项由原父运行+同版本唯一匹配。实际病历快照没有QFO合同，不能将这两种证据混称一条运行链。预取输入/声明hash及确定性结果另见prefetch-consistency.json。

## 版本、部署与指纹

- 分支chore/record-capability-reproof-1027b，初始干净；工作区和主检出HEAD均为257d19a828f63fbf7522e3de59a17bb3ba3c777b。
- catalog_revision：`94c0889e779c8e3504cbd7aab5b2ab9cf3fb30b152c55c4a2ff86b7136216919`；dependencies_hash：`ad6a8c778fa90d8dcfd3168e6f31f45d69131f849da1c8077f74c17b0ede9728`（紧凑有序JSON SHA256）。
- 29项依赖及额外运行路径共51个文件，工作区/主检出/目标Git对象逐字节相同；前后snapshot、冻结资产状态/snapshot_digest、监听PID 36333,36339及cwd一致。
- PG取证窗口：2026-10-27 11:45:36.855079+08:00 至 2026-10-27 11:57:48.645807+08:00。stale隔离原脚本前后均8项，hash与真实目录API相同。未写正式登记，stale保持8项符合未批准状态。
- 部署关联使用用户11:42重启说明、监听身份、HEAD及代码字节；不是逐调用内嵌目录hash。ps进程启动时间查询被系统权限拒绝，未提权；不虚构独立启动时间证明。

| binding | 当前implementation_hash（前后一致） |
|---|---|
| `input.encounter:authoring` | `1253bfd7698a7942152475539d2f77b17bee2a15fcd2136706a39c411d3e82e1` |
| `input.list<encounter>:workflow_v2` | `ea8bfa2c50a77f62f334727e0099665957507d3686a79dfd83c3c36ba1f38a84` |
| `material.compute.medication_math:material_plan` | `80e00fd6b64b7c7e6196f46ff8d550602a5062810d79fac43dd2575d9ecf850f` |
| `material.record.basics:material_plan` | `9426e31549a80b570a864cb9e8297078e6f1ae7dd8150986ab920218a0c98919` |
| `material.record.diagnoses:material_plan` | `2ba276a104956c010f3d60daf3f2ac23b4d05b69c69fe044a2ad3679338026a2` |
| `material.record.medications:material_plan` | `ae23c241e499acc07c600e735c430049e6208f120f2fcbfd2fb210aa66cb2d2d` |
| `template.check_one_record:v1:general_record_check` | `0b18ef4c72eef5a07c4f6b75a60a5bd94c5c0a3d1d8a2f98f5f0f1034f3a8a64` |
| `tool.patient_record_read_original:deep_agent` | `a6aa9ebedcfa8d5153301b10b77320403bc1ebc48cc34f5c578032a568473584` |

## 数据集与冻结资产

原四例dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`；版本/file hash重新计算一致。record_hash及数组摘要算法沿用旧轮，仅保存版本前8位。

| 版本前缀 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

冻结资产：原版ff216cd0…/d204445a…（archived，管理员preview）；预取2b37e769…/fe86e2d3…（未发布，preview）；原文/算术2b37e769…/43a8eb7b…（正式）；批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。未恢复归档、发布、修改或新建资产。inventory保存source_run_id、请求SHA256及当前revision。

## 每次真实运行

| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |
|---|---|---|---|---|
| `b0b236f4-eb92-4df0-a466-aee370b6e7de` | 正式批量-975afb2d-不存在-4459ee6d / 1 | — | success / 父运行，无病历报告 | N/A |
| `2fd6db62-7d8a-4468-bd85-e44e91a689d0` | 批量子项 / 1 | 975afb2d | success / partial | 5/5 |
| `5319f2df-78c0-4371-9499-64c2c3ec262b` | 批量子项 / 1 | 4459ee6d | success / completed | 7/7 |
| `9ac6b554-a332-49b2-9391-38e82e99472c` | 粘连日期时刻-单元定位-7e68b798 / 1 | 7e68b798 | success / completed | 4/4 |
| `83b802ff-bb8c-4920-9d15-f22deabd8f15` | 原版单跑-4459ee6d / 1 | 4459ee6d | success / completed | 10/10 |
| `dbf34a59-6c02-4819-8dc8-701455d9994e` | 用药材料补证-29项 / 1 | 7e68b798 | success / completed | 2/2 |
| `7b10d7da-8b8f-41b6-a26a-41e7911a19e8` | 材料计算-ddacf3e9 / 1 | ddacf3e9 | success / partial | 7/7 |
| `a54994a7-4541-4d3a-9c0e-67cbebb783c7` | 正式批量-975afb2d-不存在-4459ee6d / 2 | — | success / 父运行，无病历报告 | N/A |
| `2b4baf7c-ff9b-41dd-a9e8-c6fb9311be50` | 批量子项 / 2 | 975afb2d | success / not_completed | 5/5 |
| `75c50cfd-bcfa-4c59-8a71-57b61d4a5399` | 批量子项 / 2 | 4459ee6d | success / completed | 7/7 |
| `12d2077d-cdf5-45e5-807f-9d4bc2eecd62` | 正式批量-975afb2d-不存在-4459ee6d / 3 | — | success / 父运行，无病历报告 | N/A |
| `5962c0da-58b5-41ab-8211-3aa634cc26f0` | 批量子项 / 3 | 975afb2d | success / completed | 8/8 |
| `20501bfa-eb2e-4d73-bba5-c46ce0ed93ad` | 批量子项 / 3 | 4459ee6d | success / completed | 9/9 |

合计13运行/10报告，完成度{'partial': 2, 'completed': 7, 'not_completed': 1}。批量每轮均为975afb2d、不存在项、4459ee6d，顺序/绑定3/3；不存在项failed/workflow_batch_record_unavailable，无子运行。父success不抵消子项partial或失败。当前完整成功批量父ID见binding-evidence。

## 计算、来源与材料核对

病历引用64/64、依据17/17通过；核同病历/同运行、逐字、实际交付范围及citation_eligible。19/19材料块expected=delivered+pending。原文调用15次，完整成功6例，实际补读支持引用55处，续读支持引用0处。

- 预取dbf34a59-6c02-4819-8dc8-701455d9994e：computed=0，missing=132，种类{}；输入、材料声明、prefetch双hash和deterministic_checks仅去跨运行fact_ids后逐字段一致。
- 预取7b10d7da-8b8f-41b6-a26a-41e7911a19e8：computed=8，missing=50，种类{"order_duration": 2, "single_dose_per_kg": 3, "daily_dose_per_kg": 1, "order_start_stop": 2}；输入、材料声明、prefetch双hash和deterministic_checks仅去跨运行fact_ids后逐字段一致。

预取8个computed逐条回到实际交付源核字面、单位、体重/频次并独立复算。动态计算10次：computed=9、missing=1；模型最终选入5条、保留5条，选入后丢失0；另3次成功结果在可解析最终报告中未选入；1次因最终报告不可解析而选入状态未知（对应run_id见calculation-proof.selection_unavailable_run_ids）。未知不算未选入或成功保留；不能把工具computed总数说成最终报告保留数。

计算payload精确hash同时匹配tool_return及actual-send；事实record_refs与宿主calculation.record_refs相等，assertion来自宿主文本，输入字面/范围有来源，datetime/Decimal独立复算通过。模型草稿缺record_refs但由宿主绑定的选入事实5条；calculation_source_binding_mismatch=0、计算拒绝=0。粘连日期来源输入4个，数字保持、仅日期/时刻间空白等价，保留事实2条。

基本信息4/4、诊断7/7首包全交付；总材料仍有pending，不证明全文查全。29项台账complete是本轮用药材料成功样例；全not_applicable只表示模型范围分类，不等于290个临床维度逐项检查。8项材料的未查维度/partial原样保留，不能当完整用药成功。

## 当前详情与过程投影

GET详情/进度/事件投影核能力、版本、壳身份、材料绑定；全部GET前后报告hash不变。studio_eval生产详情404是现有隔离；state/label记N/A。普通正式无清单报告仍可为coverage_unknown，不能以analysis_completion=completed声称产品覆盖已查全。事件开始/结束115对，孤立开始0、孤立结束0；病历参数白名单28/28。批量行耗时与DB一致。病历列表的现有ids_only/ran投影另见record-list-projection.json。未访问前端。

## 失败、拒绝与审计

首轮975afb2d partial：两条模型问题的problem/reasoning使用未声明占位符，独立结构核对与两次合同拒绝一致。第二轮同子项not_completed：完整未截断的最终输出缺少逗号（独立JSON错误位置1:1504），宿主malformed_json_wrapper拒绝并保留5条人工核对事实，产品显示未完成。两次均不计成功；全部尝试保留。详见partial-diagnosis.json及second-batch-not-completed-diagnosis.json。当前未证实生产代码缺陷，不修改代码绕过合同。

record_finding调用58次、拒绝9次：{"finding_source_not_delivered": 3, "finding_not_searched": 4, "finding_quote_not_literal": 1, "finding_source_quote_required": 1}。合同拒绝/材料pending/missing/未查维度完整保留；coverage_incomplete缺reasons共5条仍记限制。工具拒绝、父success、HTTP200或partial均不替代完整业务成功。

显式本轮run_id模型HTTP attempts=102，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0。状态码详见summary.model_audit。派生对象：{"skills_in_window": 0, "skill_versions_in_window": 0, "encounter_run_bindings": 10, "qa_contexts": 156, "returned_sources": 455, "output_files": 0}；skills/versions为窗口全库计数，其余按run_id。父子后代集合与inventory完全相等。

## 交付与遗留边界

本报告、registration-draft.json及.evidence/均为新文件。草稿使用当前implementation_hash、29项dependencies、当前真实成功run_id；reused_success_run_ids为空，approved_by/approved_at均为null。schema、报告hash、manifest、内部标识/身份泄露扫描及Git/正式登记边界由verify_delivery.py核对。

少量成功不证明稳定率。临床分类、适用性及药师结论未批准；权限/容量/不存在页/长页续读只局部沿用未变owner的历史证据。未验聊天线程池性能、行锁并发、前端视觉、发布/激活、author-result提醒或未命中的页码分支。发现已证实代码缺陷应停止，不把这些未覆盖分支自动扩成平台改造。

verdict: READY 8/8
