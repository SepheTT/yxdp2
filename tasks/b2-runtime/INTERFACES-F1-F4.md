# R1 冻结接口：F1–F4

状态：R 第 0/1 轮运行侧接口已冻结；桥接创建 schema、普通作者路径、真实路由验证不在本轮签收范围。接口版本 `b2-runtime/R1`，基线 `feat/b2-record-runtime-20261109@a23c979d06167f747a32f19d16140b90d3222d35`，以 `checkpoint-R1.json` 文件 hash 为精确实现身份。共享文件变动先通知消费者；不得直接改活动目录后继续引用旧检查点。

## 目标与因果链

目标：v2 声明从版本保存、回读、admission、构包、bind、采纳/一次补问到历史 JSON 完整一致；下一次运行只有在上一份结算后按实际余额重新预检才能准入。

观测断点：创建投影 `CONTENT_FIELDS` 未含 `packet_runtime/answer_contract/judgement_policy`；历史 binder 曾漏 `answer_scope_policy`；旧 gate 先合计两个运行的最坏预留，阻止余额可容纳的单次运行。处理：补运行侧投影白名单，合并 binder 的冻结字段投影 owner，以真实入口零模型链守住全部消费者；gate 只接受一个病例/模式的新版预检。

本轮复用 `per_check_packet/v2`、`check_items/v1`、`create_skill_version`、preview-stream、既有采纳/补问、PG 保存与历史回读。来源描述仅为受检数据结构资产；无新执行器、服务、业务判断、技能、知识包或生产数据修改。技能创建协议已读，用户指定的 R 接线已授权；技能库存/知识文档库存 N/A（本轮不选择或创建业务资产）。现场 owner 见下表与测试链。

## F1：编译输出到版本及 admission

| 字段/位置 | 含义、约束 | owner |
|---|---|---|
| `skill_config.packet_execution` | 显式 `mode=per_check_packet/v2, packet_spec_version=2, group_by=record, page_unit=object_with_all_checks, evidence_policy=layered_evidence/v1`；不能靠缺省升级 v1 | R：`per_check_packet_contract.PacketExecution`；B 生成声明 |
| `output_schema.result_contract` | `schema_version=check_items/v1, kind=patient_record_report, object_collection=record_source_rows`；`source_rows.selections[]` 选原始 `data_types`，可有 `name_field/exact_names/field_value_sets`；稳定 `check_id`，每项原文、`input_scope.complete_object=true` | R：`check_items_contract`、`packet_fact_preparation.SourceRows`；B 创建 schema |
| `packet_runtime` | 必需 `model/temperature/top_p/thinking/max_tokens/concurrency/total_token_limit`；可有阶段/批次额度、tokenizer、独立整理 profile；只从获准宿主配置取得，作者不填路由、池、内部身份 | R：`packet_v2_contract.RuntimeConfig`，运行准入另冻路由/容量；B 传递 |
| `material_plan.fact_preparation` | `schema_version=fact_preparation/v1`；`value_sets/parameters/source_sets/columns/calculations/scope_annotation`。各确认参数及规则 locator 指向冻结正文；不是平台中的专业规则 | R：`packet_fact_preparation.FactPreparation`；B 投影已确认内容 |
| `fact_preparation.source_sets[]` | 背景集合：`id, record_source=source_rows, data_types, unresolved_policy=retain_as_unknown, member_identity_fields, association_fields, source_locator`；可选名称/字段值集合只在该背景范围确有确认时填写。全背景不复制目标名称过滤 | R：`prepare_sets` 与 `packet_v2_input.prepare`；B 声明 |
| `fact_preparation.columns[]` | `id/purpose/preserve/check_ids/reading_scope/selector/required/source_locator`。新桥接明确 `reading_scope=document_types` 与 `selector.record_source={mode:all_hits,document_types:[目录类型],keywords:[]}`；关键词不裁单元。空栏目 `columns=[]`，并删除会再派生栏目的 check context selectors | R：`FullDocumentSource/Column`、`RecordContext.prepare(full_scope=True)`；B 声明 |
| `answer_contract` | `label_aliases` 精确原词→类别；逐 check 的 `allowed_combinations`（可有按形态收窄）；只开放确认的菜单 | R：`AnswerContract`、`packet_layered_evidence`；B 确定性编译 |
| `judgement_policy` | `schema_version=judgement_policy/v1`、政策身份/版本、完整 checkpoint 引用、`platform_policy_ref=layered_evidence/v1`；逐 check 的 `local_policy_state/general_policy_topic_refs/rule_refs/reference_refs` | R：`JudgementPolicy/provenance`；B 保留作者信息 |
| `output_contract` / `answer_scope_policy` | admission 宿主新增 `packet-answer/v2` / `unique-label/v1`。不接受创建端伪造宿主身份，也不给旧运行补默认值 | R：`freeze_packet_version` |

运行侧创建投影白名单 `per_check_packet_contract.CONTENT_FIELDS`：`packet_execution, shared_instructions, local_rules, object_scope, packet_runtime, answer_contract, judgement_policy`。`material_plan` 已经由 `_draft_skill_config` 的既有独立通道传递，不另造重复字段。

**B 需要支持的创建 schema 清单（本轮未改 B 文件）：**

- `general_authoring.ResultContract.object_collection` 增 `record_source_rows`，支持完整 `source_rows: SourceRows`，保留全部 checks 原文、稳定 ID 和 v2 input scope。
- `SkillDraftSpec` 保留 `packet_execution` 的全部 v2 字段；增 `packet_runtime: RuntimeConfig`、`answer_contract: AnswerContract`、`judgement_policy: JudgementPolicy`，让 model_dump/session 保存/回读/apply 全程不丢。
- 现有 `material_plan` 通道保留 `fact_preparation` 全部声明，尤其无目标过滤的背景 `source_sets`、栏目 `reading_scope/selector`、参数与 locator；不得只保留 blocks 或使用 entire_input 缺省替代已确认范围。
- 版本内容从 B 的完整已确认稿编译；`source-description-R1.json` 的版本/hash 与实际声明的目录范围保存于 B 既有 checkpoint/生成记录和政策 `authoring_checkpoint_ref`。来源描述不是供作者填写的新技术问卷。
- `output_contract/answer_scope_policy`、实际路由/容量/预算池/运行身份不属于 `SkillDraftSpec` 的作者声明。B 不再实现一套 scope 推断或补问资格算法。

正例：目标 `data_types=[X], name_field=name, exact_names=[甲]`；背景 `data_types=[X,Y]` 不带 exact_names；因此 Y 的原行只进背景，分母仍为 X 的目标×检查项。

反例：将目标 exact_names 复制给全背景；`SkillDraftSpec` 静默丢 answer_contract；把 `packet_execution` 省掉而期待宿主自动用 v2；把 `data_type` 填入目录 document_types；直接从 example-v2 的测试模型/百万额度复制生产配置。

## F2：来源、目录与材料范围

**已核结论：本次 55 份冻结来源可以用现有 `document_types` 无损分离默认整理范围，不增加 `source_data_types`。**

小型来源描述为 `source-description-R1.json`：`schema_version=record-source-description/v1, version=his-inspected-20261109-R1`，含 `source_kind`、目录映射版本、各记录 `data_type/data_sources/document_types/representation/name_field/row_unit`、13 种已核自由文本类型、未知类型策略和证据 hash。它是已核来源描述资产，不是新的全平台运行协议。核对 55 份、35,646 个原始 detail、35,651 个物理单元；每个单元对冻结 source-units 的正文 hash、原始类型、detail 身份、区间及完整分母，再按 detail 拼回原文。仅查结构与原文一致性，未输出病历正文。

现场关系：`patient_record_snapshots.build_units()` 将原始 `data_type/data_source` 写入 `content_json`；`build_directory()` 按 **data_source** 映射 `SOURCE_TYPES` 得目录 **document_type**。两者不是同一命名空间。`unit_type=text` 也不等于自由文本来源。

| 来源形态 | 已核范围 | 名称字段/行单位 | 处理与 owner |
|---|---|---|---|
| 结构原行 | `MEDICATION/V_MEDICATION`、`TREATMENT/V_TREATMENT`、`LAB_ITEM` | 分别 `drug_name/treatment_name/item_name`；一个 snapshot detail 一个对象，不展开嵌套结果 | R：`enumerate_source_rows/bound_source_rows` 保留 raw_fields、所有原行与 locator；B/P 只按来源结构绑定 |
| 自由文本 | 描述资产 `verified_free_text_data_types` 的13种；目录为入院记录、病案首页、日常病程记录、出院记录 | `name_field=null`，一个 detail 可分多个连续单元 | R：按目录读全单元，栏目范围内保留否定、更正与反证，不按关键词裁句 |
| 含文字的结构记录 | `CASE_INFO`，目录病案摘要 | 含 metadata 与 `summary`；不假称纯正文 | **完整原行保留为背景 source_set**，含 summary；不得因为默认不整理结构记录就丢掉它 |
| 新类型/映射漂移 | 此描述之外或同一类别新混入另一种形态 | 未核 | B 不确认该默认范围，返回来源范围缺口交 R；不能当作已排除或未提及 |

对象接口仍是既有 `objects/all_rows/counts/decisions/complete/identity`；`row_id` 绑定来源版本/manifest/detail，保留 `raw_fields/sources/field_sources`。目标只由 `source_rows.selections` 决定；`source_sets` 的背景不能扩大分母。本轮不改 HIS 枚举粒度，不声称一个 detail 内多结果已逐结果枚举。PDF 仍未接 `bound_source_rows`；P 的核准状态/原页定位及任何必须新增的来源字段另交集成人应用，不能用这份描述替 PDF 背书。

正例：目录 `入院记录` 包含 `PRESENT_ILLNESS_HISTORY`，栏目读其全部原始单元；背景集合同时保留结构原行和 CASE_INFO。反例：`document_types=[MEDICATION]`、按 `unit_type=text` 把结构镜像发给整理模型、只读病例名命中的段、按整行 verified 给未核 PDF 字段背书。

只有今后查实目录类型混合且不能无损区分，才评估既定最小扩展 `FullDocumentSource.source_data_types`；本轮严格 schema 仍不接受该字段。类型内部混合或映射不足时加字段也不能自动解决，须先回来源事实。

## F3：冻结内容到实送、采纳、一次补问

唯一运行冻结 owner：`freeze_packet_version()`；绑定投影 owner：`packet_v2_contract.bound_content()`。投影包含 `packet_spec`（版本 `packet_execution` 的同值改名）、`answer_contract/answer_scope_policy/judgement_policy/fact_preparation/output_contract`，及 `route_identity/runtime_config/skill_version_id/content_hash`。投影深拷贝；历史缺失 opt-in 原样缺失。

`TableRowAccumulator.bind_items` → `item_snapshot.packet_v2` → 采纳/补问 → 报告 `coverage_snapshot.packet_v2` 同值；实际请求另读取完整宿主冻结的路由、容量与实送清单。完整声明不用作为无关提示词原样重复发送；发送的是该消费者的确定投影（如 allowed_options、栏目与背景清单）。不得让 compiler 自行再造。

- 输出为 `packet-answer/v2` 的 JSON `{items:[...]}`，本请求的 evidence 编号仅在本请求有效。
- `unique-label/v1` 下，只有标签在本对象/检查的菜单中唯一对应范围时，宿主才能补范围；多义标签仍需合法 scope_code。旧运行不补这个政策。
- 补问由首答实际缺失/格式/菜单缺陷生成集合，最多一次；已采纳首答不重问、不覆盖。跨对象、未送引用、硬证据错误不借补问洗白。非法 JSON、截断、运输费用未知不自动重发。
- 原文定位仍按既有 `recover` 规则：仅本次声明的单元和实际送达区间，容许既有空白规范化但返回真实原始字节；多处匹配拒绝，不跨单元、不模糊救回。

**否定语义**：`explicit_absent` 是模型对可找回原句的“原文明示否定”标注，不是宿主证明的阴性事实。`unmentioned` 仅指已完整整理范围内没有摘到相关记载；不得替换为“原文明确没有”。被拒提议无论标 present 还是 explicit_absent 都不进入事实；仅拒绝提议的栏目是 `undetermined` 并有质量提醒。范围/读取/整理失败是 incomplete，不能用 unmentioned 掩盖。保留更正/撤回两侧；不设每栏固定条数，不用更高定位比例冒充更高事实召回。

正例：quote=`原文明确未发现甲。` 能在声明单元唯一找回，保留原句和模型标注。反例：quote=`甲不存在` 原文未出现，即使 explicit_absent 也丢弃并提示；栏目关键词不是否定原句；在兄弟单元找得到也不跨单元搬救。

## F4：报告到页面与历史

| 字段 | 页面/历史含义 | owner |
|---|---|---|
| `raw_answer` / `normalized_label` | 原回答原词与确定性规范类别分开；别从 reason 猜类别 | R 生成/保存；F 展示 |
| `adoption_status` | `adopted/rejected/not_adopted`，采纳资格，不是临床判断 | R |
| `execution_status` | 模型 `completed/uncompleted`；宿主凭证 `host_completed`。完成格式与采纳资格还须结合读取 | R；F 不自行改状态 |
| `origin` | `model/host_scope/host_missing`；宿主排除、缺失与主动人工不混淆 | R |
| `evidence_warnings` / `preparation_warnings` | 现行政策的可追溯提醒；不能反向升成来源授权或伪造结论 | R 生成；F 保留 |
| `clinical_review_status` | 现行值 `pending_pharmacist_review`，机器完成不表示专业审核完成 | R；F 展示 |
| `completion` | `expected_pairs/resolved_pairs/model_pairs/host_pairs/uncompleted_pairs/clinical_manual_pairs`；状态 complete/partial/not_completed | R；F 以此显示完成程度 |
| `coverage_snapshot.packet_v2` | 历史冻结合同；含全部 F3 声明。不得拿当前技能/政策重写旧报告 | R 保存/核验，F 只读 |

正例：expected=6、model=1、uncompleted=5 显示部分未完成；模型采纳 manual_required 计主动人工而非技术缺失；全部有宿主凭证排除时独立“不适用”。反例：HTTP200 或外层 status=success 就显示6项检查成功；技术未完成塞入作者“需人工”；只正常计数而静默省掉没检查的项目。

## fix11 gate 单次准入（仅准备，未执行）

新版预检 schema `b2c-gate-preflight-11/v2`，`admission_policy=single-run-settle-repreflight/v1`，**cases 恰好1**，显式选择整理 enabled 或 disabled。旧 `preflight-11.json` 保留历史双次保证的 FIX11_BLOCKED，不改其 ready 标志；新版执行器拒绝这个旧 schema。

一次全过程持有同祖先池/测试 schema 的 PG session advisory lease；另一模式也不能并行准入。先查 reviewed sources、单次完整保守界，再取 lease、查原池占额与已审预检完全一致、确认 unknown/inflight=0，之后才解析付费路由凭据、更新隔离副本和保存版本。创建/发送前再查一次。下一份须用上一份的实际结算重新生成新预检；余额不足只记未执行，不承诺两个最坏情况都完成。进程异常释放 lease，但未知费用/在途占额仍阻断下一份；即使首笔预占前崩溃，上一 gate11 运行未终态也拒绝重新准入。上一份的路由/协议停点仍须先审核，不因新建预检而被清除。

历史余额3,329,720；开启单次界2,429,339、关闭单次界2,167,195，各自可容纳；两次合计4,596,534不能预先保证。这里只是历史证据上的算术测试，**本轮未运行 gate 或新预检，也未形成可执行预检文件**。未来预检入口必须显式 `--extract-thinking`，产生未占用的新文件（默认 `preflight-11-{enabled|disabled}-R1.json`）；执行时所选模式必须与该文件一致，不能复用旧余额。

按实际结算/余额够继续、各祖先/阶段原子预占与未知占额、顶层 enable_thinking 审计均保留。网关思考/总输出上界仍是 UNVERIFIED：官方文档保守预留不等于中转物理保证；missing reasoning usage 仍为 null，不能写成显式0。路由证据复核、独立审核和真实付费调用留给 L；R1_READY 不表示 ready_for_execute。

## 验证与交接边界

`test_b2_r1_chain_pg`：真实版本 API保存→版本列表回读→admission→bind_items→完整文书整理构包→判断构包→采纳→一次补问→PG报告保存→历史 JSON 回读；替换的只有模型回答边界，真实模型调用0。合成来源含2目标、目标外背景、独立正文；3检查，首答1/6、补问5/6；正文栏目只收到声明目录单元，背景不变目标。字段逐消费者断言，另有报告与链路回执。

故障证据复用定向真实 PG 测试：分母守恒、取消/失败保留首答、未知费用不重发、跨子池并发原子预占、超预占按实际结算与幂等、阶段不足不留半预占；新加 gate lease 两连接竞争与异常释放；v1 定向回归与历史 opt-in 缺失保持旧语义。日志、复现脚本、文件 hash 在 `r1-evidence/` 与 `checkpoint-R1.json`。

Now：本轮运行收口与接口交付。Later：B 的创建 schema/普通稿接入与 O 对拍；L 路由复核和授权实跑；P 的 PDF核准/接入。Not needed：source_data_types 预扩展、新运行器、第二次补问、模糊定位、每栏条数上限、扩大费用池、全仓 discover、发布/部署。

## R2 汇合一补充（不替换 R1 历史回执）

两个服务器读取点已经实现，与 B 提出的函数签名一致：

- `patient_record_snapshots.authoring_bridge_sources(conn,user_id,is_admin)`：返回 version/sources/narrative_scope、来源结构与默认背景。源资产为 `backend/app/assets/record_source_description.json`，是 R1 已核描述的无病历正文结构投影。来源 ID 来自结构字段；UI 显示 label，不让作者填写技术映射。候选与实际 bridge 运行均检查被核来源类型/映射/自由文本形态，越界明确失败。
- `packet_v2_contract.authoring_bridge_runtime(conn,user_id,is_admin)`：从精确 `patient_record_skill_run` 路由的 `model_capacity.packet_v2.authoring_defaults` 读取完整管理员批准；缺失 HTTP 503，不借用实验技能。批准方法与全部字段见 `APPROVED-RUNTIME-R2.md`。admission 同样使用精确路由并核当前批准；参数/额度只在测试库登记过。

与阻断直接相关的 B 文件最小修改仅 `authoring_runtime_bridge.py` 两处：generation_key 纳入 capabilities hash，避免生成参数/来源更新后复用旧代；真实样例读取调用来源 owner 的已核范围验证。其他 authoring 文件不改。

`skill_reference_scope_service` 对 bridge 版本改用 generation_key + version_id + PG-owned form_source/candidate_hash/checkpoint 见证；attach 使用本代 candidate.resources/ref basis 的已确认资产，不热读当前 basis_file_ids，不按 source_revision 猜代。当前问卷编辑不会失效旧版；ACL/身份/字节仍由现有 validate_members 实时校验，失权保持既有可见资料缺口语义，字节或身份漂移仍硬拒。普通旧表单/发布基线保护未放开。

零模型两类 B1/API 链已覆盖保存→版本列表→preview-stream→admission→bind→完整自由文本整理→判断→一次补问→报告保存→历史回读；每份4对，3对采纳（含主动人工1）、技术未完成1。`runtime_config` 整理阶段按明确的独立 profile 校验，其余冻结字段跨消费者同值。最终回执与精确代码身份见 `REPORT.md` 汇合一和 `checkpoint-R2.json`。

## R3 汇合二准备：F4 真实阶段投影

新增**可选** `packet_progress` 到现有 `GET /api/v1/skill-editor/previews/{run_id}`。仅 run 快照显式 `packet_execution.mode=per_check_packet/v2` 时存在；旧运行不加字段。仍先通过当前 preview owner、studio_eval 和绑定来源 ACL，不新增跨用户查询。前端按 preview-stream 的 `X-Run-Id` 轮询此接口；正文 stream 协议和最终 output_object 不变。`/general-tasks/{id}` 不是 Studio 进度入口。

owner：`packet_v2_progress.read_progress/project`；接线 `api/v1/skill_test._project_saved_version_preview`。没有新执行器或计时状态机。三个宿主步骤在真实进入时写既有 `general_run_events` 的 `packet_stage`：source_read（开始来源准备）、narrative（完成读取后进入原文整理）、summarizing（页台账消费完毕后开始报告汇总）。整理分段、判断页和一次补问读既有 `workflow_v2_iteration_items` 的窄投影，不把正文/原始模型回复载入公共进度。

| 字段 | 语义 |
|---|---|
| schema_version | packet-progress/v1 |
| stage / label | waiting 等待执行记录；source_read 读取来源；narrative 整理原文要点；judgement 逐项判断/准备判断；followup 补问缺失项；summarizing 汇总结果；finished 结果已保存；stopped 本次执行已停止。label由宿主提供，可直接显示 |
| run_status | 原general_runs.status；不重写报告完成状态 |
| stages[] | 固定code/label；state为 pending/running/completed/not_required/stopped。completed仅表示该步骤返回，不证明原材料完整或检查成功；已失败分段/页在下述计数继续保留 |
| narrative.segments | null或 `{total,completed,failed,running,pending}`，从当前run拥有的narrative_prepare/v1分段台账读；复用缓存而本run无分段时为null，不伪造0/N |
| judgement.pages | 同样的计数，来自per_check_packet/v2页台账。页success也可能含未完成项；不能把completed页当完成检查数 |
| followup.requested_pages | 最近一次page attempt已提交logical_calls>=2的页数；表示进入唯一补问调用，未担保HTTP已发/返回 |
| followup.response_pages | 同一attempt中已有round=1持久回复的页数；不是补问采纳数 |
| completion | 仅复制已保存v2报告的原completion；运行中/无报告为null；failed/cancelled仍可保留一份合法partial报告 |
| basis / notice | persisted_execution_ledger；“阶段结束表示该步骤已返回；检查完成程度以最终报告为准。” |

投影优先级：已保存报告→终态无报告→真实summarizing事件→在途补问→判断页→已缓存准备→整理分段/事件→读取事件→等待。并发页可能一个判断、一个补问，顶层优先显示补问，stages和pages仍保留并行状态，不宣称阶段严格互斥。未知分母为null，不使用当前技能推算历史状态；没有真实事件/台账时保持等待，即使等很久也不推进。

正例：round0已采纳1/4，round1刚入账 → stage=followup，requested_pages=1、response_pages=0；最终3/4采纳、技术未完成1 → stage=finished，但completion.status=partial，主动人工独立计数。反例：把logical_calls=2当两项完成、把HTTP200/页success当检查complete、根据等待秒数显示80%、把没出现的补问强制显示已执行。

定向PG证据 `r3-evidence/member-progress.json`：两类完整B1合成稿，member真实API链（仅模型响应替身、进程内合成目录证明），每份实时轮询得到narrative→judgement→followup，三个宿主阶段事件顺序正确，最终报告仍partial。此前R2的admin回执不改写；本证据不等于真实目录验收、真实模型质量或前端验收。

### R3 member 门接线

`material_blocks/templates.assert_template_selection` 开头复用D的 `assert_packet_v2_catalog_selection`；仅返回True的显式v2跳过旧“无template须admin”分支。非v2仍执行旧条件，pending/错误绑定/版本拒绝。目录现行的“完整获批证明遇代码漂移可标stale且仍有资格”政策原样保留，本轮不私改目录门。

真实member闭环另发现 `per_check_packet_service.authority` 固定admin门。对studio_eval非admin也调用相同v2 guard；只有guard返回True才解除这一个门，非v2仍 `packet_admin_trial_required`。来源实时revalidate、版本/分母身份、当前路由批准、预算和证据检查均由原owner继续执行。没有给所有material_plan放行、没有把pending元数据登记成passed。
