# 病历能力主干增量重新取证（2026-10-28）

**READY 8/8。** 本轮草稿未批准，8项 approved_by/approved_at 均为 null；正式登记未改。通过仅指输入、材料、来源、算术及失败语义，不批准临床判断。

## 每项结论

| binding | 结论 | 44a22bee1 当前真实依据 |
|---|---|---|
| `input.encounter:authoring` | 通过 | 6/6报告宿主绑定一致；5例completed。 |
| `input.list<encounter>:workflow_v2` | 通过 | 原三项顺序/绑定3/3；1轮两个有效子项均success/completed，不存在项明确failed。 |
| `material.compute.medication_math:material_plan` | 通过 | 预取8个computed逐项来源/复算通过；动态选入5条、保留5条，宿主来源/实际交付/独立复算通过。 |
| `material.record.basics:material_plan` | 通过 | 首包4/4，pending=0，原版报告completed。 |
| `material.record.diagnoses:material_plan` | 通过 | 首包7/7，pending=0，原版报告completed。 |
| `material.record.medications:material_plan` | 通过 | 1例29项台账complete；缺失/多余/重复、行/维度not_checked均0。 |
| `template.check_one_record:v1:general_record_check` | 通过 | 精确id/version/variant一致；4例当前完整成功。 |
| `tool.patient_record_read_original:deep_agent` | 通过 | 4例当前完整成功，均有成功原文读取及核实引用。 |

## 目标、方法与边界

目标：在 `44a22bee11078261e54d1e3e3241d7ed5d7f8bd6` 上，沿用 [上一轮报告](record-real-acceptance-2026-10-28.md) 的流程、格式、原四例、冻结资产和脚本增量重取。完成条件：每项至少一例当前真实成功；精确模板/原文工具各至少三例当前完整成功；计算保留、宿主来源、实际交付和独立复算；前后目录、依赖、实现及监听身份一致。

Now：diff影响分析、原输入真实重放、实际交付登记核对、未批准草稿。Later：独立审批、临床药师复核、未覆盖分支。Not needed：生产修复、资产改造、发布/归档、正式登记、性能大压测或全量测试。未发现已证实的生产代码缺陷。

已读AGENTS、开发指南、技能创建协议、能力来源索引及目录验证协议。仅复用实时现有资产，未创建/修改/迁移/改接线skill；新接线方案及生产实现确认N/A。临床硬判/非硬判N/A：只核平台证据合同。优先指南所链tasks/skill-framework-v2/goal-2026-10-16.md当前不存在，以当前AGENTS和真实owner为准。

主检出backend/.venv在工作区仓库根运行；env -i并清空继承环境，safety.py开启敏感文件、外网、工作区外写入门禁。未读取、打印或搜索.env、backend/.env及密钥/令牌/JWT文件。stale及owner差分只用内存合成设置、封锁真实配置加载。API沿用本机已有调试身份，无令牌；取证客户端只连127.0.0.1:8000和127.0.0.1:5432/pharmacy_review。所有取证SQL先SET TRANSACTION READ ONLY。

业务写入仅正常运行及其派生审计。不改技能、版本、病历、资料、正式登记或生产代码；不碰PPI表格技能，不发布/归档、访问远端、重启、commit/push。正文、完整病历标识及引用内容仅在内存核对，落盘白名单摘要/hash。

## 变化影响与增量策略

现场git diff 3f6e28abd..44a22bee1核对15个变化文件。29项登记依赖只有structured_table_result_service.py变化，8项implementation_hash全变；完整依赖基线29/29与上一轮证据及3f6e28abd Git对象相符。23个相关未变owner逐字节证明见reused-owner-hashes.json；历史成功计数复用为0。

| 变化 | 当前影响及取证 |
|---|---|
| #1194 structured_table_result_service.py | 唯一变化的登记依赖。纠正机会从每项一次放宽为每项每种缺口一次；pending保存具体缺口，offered按(object,check,gap)去重。见correction-path-proof.json。 |
| #1194 check_items_contract.py | 不在29项依赖内，额外核验部署字节；提示语同步为每项每种缺口一次。 |
| #1193 前端再跑一次 | 无后端生产改动；当前API按上一轮冻结请求重放，不声称前端已验。 |
| runtime_capability_acceptance.json | 3f6e28abd已含上一轮批准登记；本轮仅校验字节，不写回。 |

原正式批量、粘连时刻算术、原版单跑、29项材料、8项预取计算均当前重跑。最多三次尝试仅在独立确认模型输出失败后按同一原输入执行，全部保留；达到门槛即止。当前单元/全量测试数为0；隔离owner回归与真实运行分开。

## 交付登记专项（actually_sent）

document-delivery-proof.json：当前6份真实病历运行均按冻结声明走RecordSkillInput（skill_loop_v1）或run_record_agent预取材料轨，不走BoundDocumentInput/DocumentDelivery；无document_delivery_actual_send或document_delivery/v1快照。新adapter的actually_sent字段在这些真实运行上N/A，不能将material_*审计冒称该快照。

真实运行首包与上一轮对应运行逐项比较source区间、页码与原文字节hash，6/6一致；当前全部实际交付区间回到PG源文验证。最终引用均另由checks.py核实际交付范围；计算payload须同时匹配tool-return与actual-send。后续模型选择读取不同，跨运行总窗口数不作为回归依据。

DocumentDelivery不在本次差异中；沿用7组合成同输入隔离回归（字典source、字符串source、无source、截断前缀、变化尾部、错误文本、仅returned），旧新结果均一致。只证明未变owner的局部交付边界，不计8项真实成功。

## #1194纠正路径专项

correction-path-proof.json：本轮6份病历与上一轮对应运行的生产declaration均返回None；无check_items_snapshot、check_items_audit、append_table_rows调用、check_item_correction事件或correction_counts字段。材料轨的report repair和record_finding拒绝属于其他逻辑，不能算作命中#1194。

生产调用点：deep_agent_tool_runtime_service.py:3872解析声明，4117有声明才创建item累积器，4277有声明才bind_items并冻结快照。RecordSkillInput路径及run_record_agent预取路径均另有材料证据合同。当前冻结资产未经过此次纠正分支，真实每缺口纠正效果N/A，明确未覆盖。

旧新_count_item_correction的AST完全相同：offered/attempts/successes逐缺口计，success表示本次重交后该缺口消失。#1194仅把可再提供机会的身份细化为(object,check,gap)，允许后来新出现的缺口各一次；同缺口不重复提供。未修改资产强行命中，未把缺失计数字段声称为持久化0。该说明来自代码差异，不算真实成功证据。

## 资料上下文与冻结合同一致性

context-consistency.json：同一REPEATABLE READ/READ ONLY真实快照，以3f6e28abd和当前owner比较3组资料上下文、2组QFO合同；字段及顺序全部相等。有效绑定资料4份，当前可用3份，未就绪的跳过原因保留。完整字段只在内存比较，落盘hash与计数。

适配器仅剥离只读事务禁止的FOR SHARE行锁，保留真实SELECT/ACL/源指针/chunk/结构限制；使用合成策略，无外部语义授权。不证明锁/并发/真实全局配置或普通聊天回答；病历轨不调用QFO builder，不计真实成功。

frozen-consistency.json：本轮7运行general_input与material/kb/context/contract字段逐字段与上一轮相同；整skill_version_snapshot一致7/7。批量子项按旧父运行+同版本唯一匹配；预取deterministic_checks仅去跨运行fact_ids后比较。

## 版本、部署与指纹

- 分支chore/record-capability-reproof-1028b，初始干净；工作区及主检出HEAD均为44a22bee11078261e54d1e3e3241d7ed5d7f8bd6。
- catalog_revision：`5ac5b9c24fffd5da78876d504ed4e66116ac3bfcc7589a536e49a4ea1740791a`；dependencies_hash：`5c460d7235a0f06b518d3b4a69ace44b6b909f31c5a4bb771f59cac7df532e78`（紧凑有序JSON SHA256）。
- 29项依赖及额外路径共52文件，工作区/主检出/目标Git对象逐字节一致；前后snapshot、冻结资产状态/snapshot_digest、监听PID 76814,76820和cwd一致。
- PG取证窗口：2026-10-28 11:49:09.401480+08:00 至 2026-10-28 12:01:09.207360+08:00。用户提供44a22bee1已重启说明，部署由此说明、监听身份、HEAD/代码字节外部关联；未独立验证进程启动时间，也无逐调用内嵌目录hash。
- stale原脚本配置隔离后前后仍为指定8项，绑定hash均与真实API一致。未写正式登记，保持stale符合未批准状态。

| binding | 当前implementation_hash（前后一致） |
|---|---|
| `input.encounter:authoring` | `451f0a293c8f871438eaf596f2c55b4b711da3417a280f9b22e081ab0c0ad7ac` |
| `input.list<encounter>:workflow_v2` | `dd525525e455d654bfc9743a521e3709642f09778a70c0961338a2549ae1589a` |
| `material.compute.medication_math:material_plan` | `f79b2473e042e8202eaf639b51c41728de209e1796ce0d8f7f850de213b8cc80` |
| `material.record.basics:material_plan` | `6f6854e98f8070ff53c91f90f7d3b822745ca730fa83b4e11daccb93cf9cc44b` |
| `material.record.diagnoses:material_plan` | `3d0a805c8a70d59d85eb7e9c43200f4d931d193f56126b471984ba24b099d12f` |
| `material.record.medications:material_plan` | `5f330ca2b0326a2d9a6b2a3f32b1f0317fed67883163d5c0689859b2b58371e3` |
| `template.check_one_record:v1:general_record_check` | `e9289063db65534f47895ed947560af1bd4ec0d908feb43efb352616ef1e5b75` |
| `tool.patient_record_read_original:deep_agent` | `cadce40b8d99893947c0f5bdb7721b8f3a57f341e394d6a0a59c8c9473fd286e` |

## 数据集与冻结资产

原四例dataset_hash=`e2c27b90716886040c85d01ae746b3e6c1cec1009fe02c3b3b5b4c0b5e5f00fe`；版本/file hash重算一致，沿用record_hash及数组摘要算法，仅保存版本前8位。

| 版本前缀 | 来源 | record_hash |
|---|---|---|
| 7e68b798 | mda_medcase | `a04aa17a463bd20002e9b731e7bf574328bfb5c642f606412403220cf1d4e35d` |
| ddacf3e9 | pdf | `32fe8576974d107e6eb54541e10a26493401fcf3a812c1de5c638aa2cf555cdc` |
| 975afb2d | pdf | `4f73a972be81b901aab29d0b2d26650a03ffd01c774e064c6c848348d89d80cf` |
| 4459ee6d | pdf | `e562c6a517bde2ce98ea9b184601953cf55cd4828cd70b1a75a864ad9381b3e2` |

冻结资产：原版ff216cd0…/d204445a…（archived，管理员preview）；预取2b37e769…/fe86e2d3…（未发布，preview）；原文/算术2b37e769…/43a8eb7b…（正式）；批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。未恢复归档、发布、修改或新建。inventory保存source_run_id、请求SHA256、尝试次序及当前revision。

## 每次真实运行

| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |
|---|---|---|---|---|
| `503e4625-9238-4370-97a4-c645528065de` | 正式批量-975afb2d-不存在-4459ee6d / 1 | — | success / 父运行，无病历报告 | N/A |
| `64f9aad7-421b-4857-93d7-165c59ababe8` | 批量子项 / 1 | 975afb2d | success / completed | 7/7 |
| `f917bf71-8a7f-41d3-b62d-761195d24998` | 批量子项 / 1 | 4459ee6d | success / completed | 8/8 |
| `a7c45604-5a21-4eac-994a-d6f6b3e60840` | 粘连日期时刻-单元定位-7e68b798 / 1 | 7e68b798 | success / completed | 4/4 |
| `f9d94777-ba6a-48af-bfe2-77140343eb63` | 原版单跑-4459ee6d / 1 | 4459ee6d | success / completed | 10/10 |
| `06236917-5e00-4b8d-8256-250b68766965` | 用药材料补证-29项 / 1 | 7e68b798 | success / completed | 2/2 |
| `09b1b1a1-b7df-49d7-aadb-c1bd6595fb05` | 材料计算-ddacf3e9 / 1 | ddacf3e9 | success / partial | 8/8 |

合计7运行/6报告，完成度{'completed': 5, 'partial': 1}。每轮批量顺序固定975afb2d、不存在项、4459ee6d，3/3绑定相同；不存在项failed/workflow_batch_record_unavailable且无子运行。父success不抵消子项失败或partial。

## 计算、来源与材料核对

病历引用39/39、依据12/12通过，同记录/同运行、逐字、实际交付范围及citation_eligible均核对。15/15材料块expected=delivered+pending。原文调用6次，完整成功4例，补读支持引用29处，续读支持引用0处。

- 预取06236917-5e00-4b8d-8256-250b68766965：computed=0，missing=132，种类{}；输入、材料声明、prefetch双hash及去fact_ids后的确定性结果与上一轮一致。
- 预取09b1b1a1-b7df-49d7-aadb-c1bd6595fb05：computed=8，missing=50，种类{"order_duration": 2, "single_dose_per_kg": 3, "daily_dose_per_kg": 1, "order_start_stop": 2}；输入、材料声明、prefetch双hash及去fact_ids后的确定性结果与上一轮一致。

8个预取computed回到实际交付源核数值字面、单位、体重/频次并独立复算。动态调用7次，computed=5、missing=2；模型选入5条、最终保留5条，选入后丢失0。另0次computed在可解析最终报告中未选入，0次选入状态未知；不能将computed总数称为报告保留数。

计算payload精确hash匹配tool_return及actual-send；事实record_refs等于宿主calculation.record_refs，assertion来自宿主文本，输入字面/范围可追溯，datetime/Decimal独立复算通过。缺record_refs由宿主绑定的选入事实2条；计算拒绝0，来源绑定不一致0。粘连时刻来源输入4个、保留事实2条；数字保持，仅日期/时刻间空白等价。

基本信息4/4、诊断7/7首包全交付；总材料pending不代表全文查全。29项台账complete是用药材料当前成功样例；not_applicable仅模型范围判断，不等于290个临床维度逐项已查。8项材料的missing/未查维度/partial按实保留。

## 当前详情与过程投影

GET详情/进度/事件投影核能力、版本、批量壳身份及材料绑定，全部GET前后报告hash不变。studio_eval生产详情404为现有隔离，state/label为N/A。无清单正式报告可仍coverage_unknown，不以completed声称查全。开始/结束事件43对，孤立开始0、孤立结束0；病历参数白名单9/9；批量行耗时与DB一致。病历列表ids_only/ran投影见record-list-projection.json；未访问前端。

## 失败、拒绝与审计

所有尝试保留。partial/未完成诊断见partial-diagnosis.json；本轮报告完成度{'completed': 5, 'partial': 1}，只有success/completed且证据核对通过者计成功；8项预取材料即使partial也只计确定性计算证据，不计用药完整成功。record_finding调用22次、拒绝4次：{"finding_quote_not_literal": 2, "finding_not_searched": 2}。合同拒绝/材料pending/missing/未查维度保留；coverage_incomplete缺reasons共2条为限制。工具拒绝、父success、HTTP200均不替代完整成功。

显式本轮run_id模型HTTP attempts=57，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0。每次状态码见summary.model_audit。派生对象：{"skills_in_window": 0, "skill_versions_in_window": 0, "encounter_run_bindings": 6, "qa_contexts": 132, "returned_sources": 375, "output_files": 0}；skills/versions按窗口全库计数，其余按run_id。后代集合与inventory完全相等。

## 交付与遗留边界

新报告、.registration-draft.json及.evidence/使用当前implementation_hash、完整29项dependencies与当前真实成功run_id，reused_success_run_ids为空，approved_by/approved_at为null。verify_delivery.py核schema、门槛、文件hash、manifest、身份泄露扫描、Git及正式登记边界。可复核脚本均在.evidence/，旧证据留原路径并有读取hash回执。

少量成功不证明稳定率；临床适用性及药师判断未批准。权限/容量/不存在页/长页续读仅局部沿用未变owner历史边界。不验前端、发布/激活、普通聊天/性能、并发锁和未命中的bound_document/check_items真实分支。不把未覆盖分支扩大为平台改造。

verdict: READY 8/8
