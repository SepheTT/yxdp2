# 病历先读事实：第二段实现与验收

**verdict：BLOCKED。业务对照 4/6；两份均 ≤300 秒，但 s4 品种/疗程未形成全部通过正文证据门的结论，正常 ≤3 次模型调用目标也未达到。不得把 DB success、药表完整或实际引文合格解释为业务 READY。**

本段按 Claude 批准的 Now 1–4 实施，两处审核修改均执行：不新增 prefer_facts 或其他版本开关，直接改变 skill_loop_v1；HIS 只验同 schema 的消费/装配/定位/actual-send 与缺口合同，不宣称双来源真实临床全质量通过。

## 1. 发布影响核实与执行边界

- 修改生产文件前，全库只读查询 `skill_versions WHERE is_published=1`，共 **2,319** 版本；`skill_input.enabled` 所识别的 skill_loop_v1/bound_document_v1/bound_document_items_v1/bound_document_items_per_object_v1 命中 **0**。这包含全库其他能力，不只目标 Skill。复核读取链入口 `deep_agent_tool_runtime_service.py:record_skill_loop = patient_report_bound and record_skill_loop_enabled(version_meta)`，没有按名称漏掉药历等能力。
- 结束时同一查询仍为 2,319 / 0。目标 Skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c` 的唯一已发布版本仍为 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`，无读取合同。未触发“已有发布版本走此链”的停机条件。
- 分支 `feat/record-facts-first-check`，HEAD 始终 `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`。没有 Git 写操作、发布、发布指针变更、历史报告重算、服务重启或其他工作区写入。原有 `.codex-out/` 和第一段三个文件保留。
- 已重读 AGENTS 的 Decision and Execution Standard、两份优先文档和 Skill 创建协议/能力索引；接线批准沿用本轮用户指令。现场 products / method-types / capabilities / KB bindings API 均 200。没有创建新 Skill/package/template/runtime/service/计算引擎或子 Agent。
- 登录仅用 STUDIO_USER/STUDIO_PASS；业务连接只用 get_settings()/get_conn()。没有直接读取配置秘密文件、输出凭据/连接串、SSH/SCP、改模型路由或使用禁用模型/端点。每次实测调用前核对精确模型 **qwen3.8-27b**；最终 12 次 audit 都是该模型、HTTP200、retry_index=0。
- 全局 S/C/T 未改变。测试、报告与取证仅在本工作区或 /tmp 写入，不复制病历正文和患者姓名。

## 2. 实际改动与证据门

| owner | 已实施行为 |
|---|---|
| `material_blocks/skill_input.py` | 复用 report_prompt 共用合同；明确 entry_id/fact_id、category_code、维度枚举与台账出处；说明医嘱/实际给药、切口字面、冲突和确定性算术边界；完整导航逐页装入首轮；精简宿主出处元数据；对实际选中的原文区间去重，不跨 gap 授权；补读结果提示集中提交报告。 |
| `patient_record_result_contract.py` | 从实际发送后激活的 DeliverySet.facts 展开短 fact 或 issues/notes/ledger 直接使用的 fact_id。显式错误 refs/区间不修复；所有展开结果仍经过原有 receipt、身份、字面、否认、actual-send 校验。单条台账格式不合格只降对应行为人工，不抹掉其他已核实事实/问题。 |
| `material_blocks/assembly.py` | skill_loop_v1 的整页预取改为冻结导航；保留完整源区间而不是在药名附近截去字段；精简药行可选元数据；无事实代次显示 classification_unavailable，不能解释成“无病/无药”。不改 HIS 映射/生产。 |
| `material_blocks/record_index.py` | 模型看紧凑 read_ref/页码/来源类别，完整 locator 留宿主；HIS 仍按 detail 定位补读。 |
| `material_blocks/runtime.py` | 仅此消费轨把基本字段、诊断、操作的不同完整 fields 置于可选重复材料前；不合并不同日期/数值/否认，不丢完整药表以给可选材料腾空间。 |
| `deep_agent_tool_runtime_service.py` | 明确只有 skill_loop 消费轨获得短 fact 映射说明；其他 bound 轨继续使用共用完整报告合同。 |

内部 facts_first 只是区分现有调用轨的派生状态，不是新增版本声明/可开关平台配置。身份、字面、否认、actual-send、指南授权与 `_check_prose` 均未放宽。calculate_record_values 沿用原实现；没有把医嘱时刻或 PACU 入室时刻升级为实际给药/手术结束事实。

**说明不是确定性临床拦截器。** 模型在真实输出里仍写了未经工具计算的间隔/剂量，并以 PACU 时刻估计手术时长；输入说明回归通过不证明模型遵守所有临床语义。首剂、剂量保留人工缺口的评分通过，不等于这些算术已验收或其他“checked”维度安全。

## 3. 测试（实际执行）

- 第一批定向先红：6 个新失败形态全部失败，连同导入的既有 fixture 共跑 26 项，旧 20 项通过。随后增加的单行台账格式/台账出处 2 项先红；直接引用 fact_id 而不重复定义的 1 项先红。
- 最终相关组 **237 项：236 通过、1 跳过**；其他能力组 **63 项全部通过**。合计两组执行 300 项，299 通过、1 跳过；不是 300 个独立临床样本。
- 相关组覆盖 `test_record_facts_first_check`、`test_record_skill_input`、`test_record_skill_kb_delivery`、`test_patient_record_result_contract`、`test_patient_record_material_blocks`、`test_bound_record_reader`、`test_his_snapshot_runtime/reading/contract/facts`、`test_his_narrative_medication_sources`、`test_patient_record_reading`、`test_skill_run_patient_record_result`、`test_record_report_source_marker`、`test_patient_record_coverage`、`test_llm_prefix_cache_stability/audit`。前缀缓存回归已执行，无全局缓存协议修改。
- 其他能力组为 `test_general_authoring_patient_record`、`test_record_per_object_fanout`、`test_per_check_packet_record_context`、`test_deep_agent_patient_record_preflight`。均为既有相关回归，没有启动这些能力的真实模型业务运行。
- 新同 fixture 合同实际跑 PDF 和 mda_medcase 两侧：基本字段/诊断/操作/检验/用药同装配与报告链；PDF page/range、HIS page=null/detail locator；发送前不能引用、发送后经原门核验、伪造 locator 拒绝。另覆盖缺代次、必需字段缺口、错误 entry/category/dimensions、切口Ⅱ字面保留、未知事实、显式坏引用不修复、局部失败不吞其他问题。
- `git diff --check` 通过。完整命令均为现有 backend Python + `PYTHONPATH=backend ... -m unittest <以上模块> -q`，未运行全量 benchmark。
- 负载异常：曾在测试导入阶段出现 ConnectionTimeout，真实包装器导入出现 InterruptedError（零模型调用）；随后单独复跑通过。既有负例测试中的 test-only-write-failed/CONTENT_CHANGED_RETRY 日志是预期异常，不是未处理的通过断言。

## 4. 草稿与真实运行身份

通过既有 `POST /api/v1/skills/{id}/versions` 新建未发布版本 **`c7c3ca63-d155-48a6-9479-82cc8b25d62c`**，从 `f0f88c90-baaa-42c7-84ad-582da74d57c4` 复用专业说明。clinical_intent / logic_notes / contraindication_notes / agent_policy / tool_runtime_tools / runtime_adapter / execution_protocol 与原值逐项相等，结束仍 is_published=0。三份 skill-level KB 绑定仍 enabled=true：`3c5ba92b-8d35-4fab-a53c-bfec1e42d687`、`26725c22-5e95-4d79-b1ec-5b071ecf6d58`、`aca10e4e-a985-4f80-b899-b015fc591d19`。

| 样本 | encounter/version | 启动前核对与冻结的当前事实代次 | 最终代码实测 run |
|---|---|---|---|
| s1 | `92c20642-c4de-40d4-ad2b-a904c1d168d3` / `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` | `5aab193e7cb9440881a241c3f2d7006b` | `7677fc04-35f2-48c5-a197-ac277c496e53` |
| s4 | `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` | `e32dc15e6203486ab3f52c77312e910c` | `4fff90f0-8a20-4c50-bbec-26c3e2b389b4` |

实测使用 saved-version Studio preview 的现有 stream_skill_run，完整消费到终态；source=skill_studio_preview、run_purpose=studio_eval、allow_non_active，原 focus 不改。

运行来源纠错：首次单独工作区配置初始化报 EncryptionKeyMissing；改用主 checkout 的 get_settings() 后，配置导入提前创建 app.services，导致两次旧代码试跑 `21e6fd81…` / `92a489fa…`。这两份不计第二段验收。随后把所有已经创建的包搜索路径指向工作区，再导入执行模块，启动时记录 skill_input 路径/hash；没有重启服务。最终输入文件 hash 为 `adae496796e8e18e326b19ec3dfd4fc7686a758460acdde5b6db78cf8eff4229`。配套证据记录当前六个生产文件 hash、三份执行包装器 hash 及各轮请求 hash，不保存请求内容。

实际进行了三轮定向修正，每轮 s1/s4 各一次完整运行（不是只做两次）：首轮发现台账整体格式降级；第二轮发现直接 fact_id 没展开/多复制 scope_screen；第三轮验证完整映射。没有扩大样本。六份有效运行与两份旧代码误跑均保留，不覆盖历史。

## 5. 最终实测和逐项评分

| 样本 | 墙钟 / DB 秒 | 调用 | prompt / completion token | cached prompt | provider HTTP 秒 | 业务 | 台账 |
|---|---:|---:|---:|---:|---:|---|---|
| s1 | 69.366 / 68.421 | 6 | 231,390 / 4,048 | 116,352 | 59.016 | 2/2 | 21 not_applicable，出处合格 |
| s4 | 290.160 / 290.054 | 6 | 259,364 / 4,944 | 125,568 | 279.155 | 2/4 | 6 not_applicable + 两行 issue；问题正文仍需人工 |

| 项 | 对照结果 | 得分 |
|---|---|---|
| s1 无抗菌药的范围结论 | 完整 21 条药表全部有已核验事实支持的不适用理由，无遗漏用药 issue；不存在逐药抗菌检查对象。摘要额外指南性说明不作为通过依据。 | PASS |
| s1 21 条逐条处理 | 正确 entry_id、category_code，无整药 dimensions 错误；最终 21/21 不适用，非全未查。 | PASS |
| s4 品种问题 | I1保留问题及切口Ⅱ/甲，但 5 个正文/推荐药名被 prose 门标未引用，record_evidence_status=partial、需人工；不能以问题存在算合格。 | FAIL |
| s4 疗程问题 | I2保留超24小时问题，正文“2天”无患者字面或来源绑定计算；本次未调用计算工具，partial、需人工。 | FAIL |
| s4 首剂时机 | 明确医嘱 start_time 不是实际给药；实际给药缺失，结论需人工，没有判“合理/偏早”。说明中的模型估算间隔不算已核验计算。 | PASS（仅人工缺口） |
| s4 儿童剂量 | 保留儿童剂量依据缺口与人工核对，没有判剂量合理；约51.7mg/kg为模型未核验估算，不作为计算通过。 | PASS（仅人工缺口） |

总计 **4/6**，两项关键问题的证据正文未闭合；不符合 READY 条件。

### 工程验收与正确分母

| 项 | s1 | s4 | 限制 |
|---|---|---|---|
| 药表 | 21/21 | 8/8 | 最终逐药出处全部 verified；不代表临床结论全部合格 |
| 首轮必需导航 actual-send | 83/83；has_more=false | 123/123；has_more=false | 按声明块完整字段对象+冻结原文页入口计算 |
| 接受的病历引用 | 28/28 字面/身份/actual-send | 14/14 字面/身份/actual-send | 用原 valid_subset 和请求激活区间独立复核 |
| 接受的 issues 指南引用 | 0（无 issue） | 5/5 delivery/同run/seal | seal不证明临床适用性；仍经过原 _delivered_basis 门 |
| 跨身份/病历编号混进指南 | 0 / 0 | 0 / 0 | 不扩大资料授权 |
| 所有正文声明均有出处/计算 | 不以额外摘要临床说明作合格依据 | **不通过** | 接受的引文合格不等于每个使用的事实/计算/方案合格 |

导航分母变化有真实原因：旧诊断的 151/209 包含 record.original_pages 的 72/92 个返回原文片段对象；取消整页预取后导航保留原页入口，不再把那些未取原文片段作为独立导航分母。第三轮 s1 为24操作+7基本字段+48诊断+4页入口=83，s4为22+6+89+6=123；药表另外完整交付21/8。不能把目录100%说成整份原文100%已读。实际原文覆盖仍为43/100、36/125（不含导航页），pending57/89，整体报告仍partial；事实/原文/导航分开记账。

### 每轮输入构成（最终代码）

字符长度不是分项 token。字段JSON含整理候选和导航值；其值仍须字面出处核验。请求分母是 messages+tools；其余是系统/专业说明/指南/历史/导航等。provider只返回整次token。第6轮工具列表变为空，前缀 cached=0，保留原预算收尾协议。

| 样本/轮 | 请求字符 | 病历原文字符/比例 | 字段JSON字符/比例 | prompt/completion | cached | 包装调用秒 |
|---|---:|---:|---:|---:|---:|---:|
| s1/1 | 70,436 | 3,192 (4.5%) | 12,466 (17.7%) | 30,072/128 | 0 | 10.681 |
| s1/2 | 89,168 | 6,646 (7.5%) | 12,466 (14.0%) | 38,868/50 | 0 | 7.469 |
| s1/3 | 93,039 | 6,646 (7.1%) | 12,466 (13.4%) | 40,231/35 | 37,376 | 2.309 |
| s1/4 | 95,017 | 6,691 (7.0%) | 12,466 (13.1%) | 41,135/35 | 39,040 | 1.897 |
| s1/5 | 96,997 | 6,735 (6.9%) | 12,466 (12.9%) | 42,033/35 | 39,936 | 1.631 |
| s1/6 | 88,509 | 2,787 (3.1%) | 12,466 (14.1%) | 39,051/3,765 | 0 | 35.194 |
| s4/1 | 66,019 | 3,035 (4.6%) | 5,164 (7.8%) | 27,667/131 | 0 | 12.927 |
| s4/2 | 88,334 | 9,053 (10.2%) | 5,164 (5.8%) | 37,977/63 | 0 | 12.632 |
| s4/3 | 98,657 | 9,053 (9.2%) | 5,164 (5.2%) | 43,581/53 | 36,608 | 2.118 |
| s4/4 | 106,733 | 9,053 (8.5%) | 5,164 (4.8%) | 47,519/58 | 42,368 | 142.126 |
| s4/5 | 117,098 | 9,053 (7.7%) | 5,164 (4.4%) | 52,858/62 | 46,592 | 2.948 |
| s4/6 | 107,233 | 3,291 (3.1%) | 5,164 (4.8%) | 49,762/4,577 | 0 | 106.647 |

首轮相对第一段：s1 112,042→70,436字符，prompt 52,609→30,072；s4 90,750→66,019字符，prompt 41,343→27,667。取消整页默认读取、精简来源/重复区间有效；但额外读取/检索轮次仍为5轮工具+收尾（6次），没有达到正常≤3次目标，两份仍以 cumulative_input_cap 收尾。没有提高预算掩盖这个问题。

s4 第4轮只有58个输出token，provider HTTP却142.087秒；第6轮4577个输出token、106.589秒；HTTP总279.155秒，墙钟290.160秒，差约11.005秒包含取证预检、材料、工具、宿主保存等。不能把142秒全部称为本机负载/排队：现有审计没有queue、prefill、decode分段。最终仅余9.840秒，单次≤300通过不构成稳定5分钟保证。模型调用与工具/宿主耗时不可混加。

## 6. 三轮结果、根因和停止点

| 实现轮 | s1墙钟/最终药表 | s4墙钟/最终药表 | 新定位 |
|---|---|---|---|
| 首轮 |112.615秒，21未查 |96.343秒，8未查 | 一个known+空classes令整份失败；统一提示遗漏台账出处的补充说明 |
| 第二轮 |73.960秒，21未查 |108.112秒，6未查+2 issue | 模型直接引用m_却省facts定义；输入scope_screen复制到输出导致局部格式失败 |
| 第三轮 |69.366秒，21不适用 |290.160秒，6不适用+2 issue | 台账/映射闭合；正文药名角色与来源绑定计算、重复检索仍未闭合 |

- **品种问题不是五个药名都无指南出处。** `_check_prose` 明确把 drug 从 basis 匹配集合排除，仅匹配患者事实。独立核对I1已接受的指南字面：甲硝唑/克林霉素/庆大霉素/头孢呋辛存在，头孢唑林不存在。前四个不能假称资料没送达；既有正文门没有区分“患者用药事实”和“指南方案药名”。本次不放宽此门，也不通过添患者用药事实来绕过。后一药名确实缺当前issue指南字面出处。即使删除一个推荐药名，也未解决角色匹配问题。
- **疗程问题**“2天”既不在该项患者字面事实/指南中，也没有计算工具已交付结果支持。第三轮 calculate_record_values 交付数为0；第二轮虽调用计算工具，不可拿第二轮结果替第三轮授权。模型仍在 notes/台账输出未经工具核验的间隔及短手术判断，包括PACU时刻作结束时刻的估算；不能列为正确确定性结论。
- **轮次问题**：紧凑输入与“集中补读后提交”的说明没有让模型停止重复检索。仅有固定参数预算门，没有本次验证通过的≤3轮控制；不再扩成新执行协议或硬三轮截断来牺牲质量。
- **报告完成状态**：当前 finish 仍将未交付的全部字段对象与预算收尾汇入partial，不能宣称“无关原文未读不降级”的最终状态规则已经完全闭合。药级结果与原文覆盖已分报；未来调整必须明确哪些是本次依赖的必需字段，不能把无关未读直接当检查失败或把必需缺口隐藏。

停止继续扩改/模型复跑。三轮已改善输入和台账，但没有使两个关键问题与轮次通过；交付失败证据供 Claude 决定下一段范围。**不建议仅因所有单测通过而提交为已验收功能或发布。**

Now遗留：指南药名/患者事实的正文角色边界、来源绑定计算的实际消费、紧凑问题输出与必要补读轮次、完成状态对必需缺口的处理。下一段需针对这些已观察根因重新冻结最小方案，不能通过放宽证据门、改模型或加预算解决。

Later：feat/his-structured-facts 合并后安排同一真实完整HIS快照质量验收；provider排队/prefill/decode分段诊断；更大样本尾延迟。现在不做双来源临床金标扩展、新服务、子Agent、每药小包、新runtime、新计算引擎或任何发布。

## 7. 交付文件与行数

下表为本段相对HEAD的代码/测试增删；第一段未提交文件不计本段新改动。报告和配套证据为新文件，行数以交付终端汇总为准。

| 文件 | 增删行 |
|---|---|
| `backend/app/services/deep_agent_tool_runtime_service.py` | +2 / -1 |
| `backend/app/services/material_blocks/assembly.py` | +18 / -1 |
| `backend/app/services/material_blocks/record_index.py` | +1 / -1 |
| `backend/app/services/material_blocks/runtime.py` | +3 / -3 |
| `backend/app/services/material_blocks/skill_input.py` | +73 / -17 |
| `backend/app/services/patient_record_result_contract.py` | +39 / -1 |
| `backend/tests/unit/test_record_skill_input.py` | +11 / -8 |
| `backend/tests/unit/test_record_facts_first_check.py`（新增） | +180 |

配套：`tasks/platform-capability/record-facts-first-check-stage2-evidence.json`，包含六份有效运行、三轮测量、出处核验、当前源码/包装器hash、发布核实、草稿/绑定与测试结果；不含患者原文、姓名或秘密。临时执行/审计包装器在/tmp，启动断言与hash已保存；原第一段只读诊断脚本未改。

**最终 verdict：BLOCKED。**

## 第三段：指南药名角色与来源绑定时长（2026-10-14）

**verdict：BLOCKED。业务内容对照仍为 4/6（s1 2/2、s4 2/4，首剂/剂量仅人工缺口通过）；s4 宿主终态 failed，最终药表 8 条全为 not_checked，不能作为可交付验收。两份分别 68.366 / 69.358 秒、各 5 次模型调用，正常 ≤3 次目标未达到。按约定停止修改与复跑。**

### 1. 边界与实际改动

- 已读 AGENTS 的 Decision and Execution Standard、第6节第二段根因、优先文档及 Skill 创建协议/能力来源索引；实时 products / method-types / capabilities / KB bindings 均 HTTP200。本轮明确批准两条接线，复用现有 skill_loop_v1 与第二段未发布草稿 `c7c3ca63-d155-48a6-9479-82cc8b25d62c`；不新建或发布版本。专业字段逐项相等，草稿仍 is_published=0。
- 第二段改动、其他未跟踪工作全部保留；仅用 Git 只读状态/差异/HEAD 检查。分支仍 `feat/record-facts-first-check`，HEAD仍 `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`。没有重启服务、浏览器、SSH/SCP、子Agent或禁用服务/模型调用。没有直接读取秘密配置文件或输出连接串、凭据、患者姓名及病历整段原文。
- `get_settings()/get_conn()` 连库，登录用 STUDIO_USER/STUDIO_PASS。两份当前事实代次与第二段相同；全部10次provider审计均 qwen3.8-27b、HTTP200、retry_index=0。S/C/T仍 **100000 / 360000 / 1500**，config_version=57，与第二段最终两次相等，没有提高预算或改变模型路由。
- `_check_prose`：患者药名保留 fact 路径；指南推荐/对照药名只匹配本问题通过原依据授权、actual-send 门的原文字面。药名不借别名、同类药或其他问题依据。真实 I1 中头孢呋辛为 basis，患者药为 fact，指南不存在的头孢唑林仍未引用。
- `consistency.prepare_order_durations` 复用材料原文范围、既有 `_time` 与共享 `time_difference` 底层算术。每个 entry 的起止分别字面绑定，计算结果随药表交付；相同冻结 entry 的按天展开行算一次最早开始至最后停止跨度，不按药名合并不同医嘱、不累加重复行，不证明连续实际给药。没有改事实生产 schema 或 HIS 映射。
- 日期粒度按日期差，不含首日，不用含首尾日计数；时刻按时刻差，并另标跨日期天数。精度混杂、停止早于开始、缺可定位起止均显式缺口。术后第几天仅用有字面定位的唯一手术日期与停止日期作日期差；不以PACU/麻醉时刻代替手术结束。缺手术日期交付缺口。
- DeliverySet 仅 actual-send 后激活 calc_ fact_id；问题必须引用该 id 才能消费对应计算数字。手工 calculate_record_values 也返回并激活计算 id，公式/来源/单位保留。共用输入/报告说明明确时长、间隔、剂量换算禁止模型自行算术。报告的计算事实标 platform_calculation，来源仍经过原引用门。

### 2. 先红后绿与回归

- 修改生产代码前定向14项：4失败、8错误、2通过；别名负例初始fixture与患者用药重叠，已修正。冻结第二段 owner 重验最终16项：4失败、9错误、3通过；没有回退工作区。新增行为在旧实现上不能通过。
- 定向最终28项全部通过。最终相关全集加第二段其他能力组与受影响共用门回归：**379项，378通过、1跳过、0失败**（83.693秒）。原237项相关组、63项其他能力组全部执行；另外覆盖16项第三段、6项既有算术及57项共用检查/一致性回归。
- 覆盖指南有/无逐字药名、别名拒绝、患者药名路径、未交付依据拒绝、患者source_ref不能冒充指南、跨问题隔离；覆盖完整/缺起止、重复日行、日期/时刻/混合精度、PDF/HIS page/null-detail 真实引用门、实际发送前拒绝、手工计算结果消费。
- 更新了旧“指南药名即使有依据仍须拒绝”断言。`git diff --check`通过；既有负例 test-only-write-failed / CONTENT_CHANGED_RETRY 日志是预期。**绿色回归未覆盖模型显式提供合法短 source_ref 的计算事实，因此漏掉下述新增误拒缺陷。单测不构成真实验收。**

### 3. 实测身份、耗时与工程指标

首次两份启动在模型调用前被当前文件权限拒绝：默认 sandbox_staged 位于允许写入范围外；run `7ecdf867-77f2-4fcd-8149-6077bb781c0e`、`4c25381a-cd4e-481c-b209-26696a34382a` 均零模型调用，保留为启动失败，不算完整验收。随后仅在试跑包装器进程将 SANDBOX_STAGED_DIR 指向 `/tmp/record-stage3-staged`；源资料根、业务执行链、发布指针、模型与预算不变，服务配置未写入。以下为各样本唯一完整模型运行。

| 样本 | run | 当前代次 | 宿主终态 |
|---|---|---|---|
| s1 | `33948bc4-1f20-4413-a759-31580b1b3959` | `5aab193e7cb9440881a241c3f2d7006b` | success |
| s4 | `13a157be-a269-4c49-9695-4260f73ff57b` | `e32dc15e6203486ab3f52c77312e910c` | failed：PATIENT_RECORD_REPORT_INVALID |

| 样本 | 墙钟/DB 秒 | 调用 | prompt/completion token | cached prompt | provider HTTP 秒 | 逐项评分 | 药表 |
|---|---:|---:|---:|---:|---:|---|---|
| s1 | 68.366/67.348 | 5 | 231,365/4,134 | 128,768 | 55.513 | 无目标药PASS；21条PASS（2/2） | 21/21不适用 |
| s4 | 69.358/69.309 | 5 | 225,902/3,998 | 113,024 | 57.313 | 品种FAIL；疗程FAIL；首剂/剂量人工缺口PASS（2/4） | 已交付8/8；最终8条全部not_checked |

| 工程指标 | s1 | s4 |
|---|---|---|
| 首轮必需导航 actual-send | 83/83，has_more=false | 123/123，has_more=false |
| 完整药表 actual-send | 21/21 | 8/8 |
| 接受的病历引用：字面/身份/实际交付 | 29/29 | 12/12（被拒计算不计接受分母） |
| 接受的 issue 指南引用：delivery/同run/seal | 0，无issue | 4/4 |
| 跨身份/病历ref混进指南 | 0/0 | 0/0 |
| 来源绑定计算 actual-send / 激活 | 42项中2 computed、40显式缺口；2个calc id激活 | 16项中2 computed、14显式缺口；2个calc id激活 |
| 最终药级结论出处 | 21条verified，不适用 | 7条verified、1条blocked；全部回落not_checked |
| 原文对象覆盖（另报） | 42/100，pending58 | 36/125，pending89 |

导航完整不代表整份原文已读；接受的引用合格不代表被拒的问题或整次运行合格。s4两个人工缺口保留在summary_notes，不判首剂/剂量合理，但宿主failed使其不能作为整次可交付运行。

### 4. 每轮输入与 provider HTTP

请求字符分母为messages+tools。原文/字段JSON为字符数而非分项token；其余包含专业说明、指南、导航、计算结果、来源元数据和历史。每轮实际tool名称与计算/导航/指南hash、token、HTTP审计id保存在第三段evidence。

| 样本/轮 | 请求字符 | 病历原文字符/占比 | 字段JSON字符/占比 | prompt/completion | cached | provider HTTP 秒 | 本轮返回 |
|---|---:|---:|---:|---:|---:|---:|---|
| s1/1 | 94,643 | 3,192/3.4% | 13,579/14.3% | 40,579/71 | 0 | 7.550 | patient_record_read_original+patient_record_read_original |
| s1/2 | 102,964 | 6,646/6.5% | 13,579/13.2% | 43,890/55 | 39,040 | 2.375 | search_skill_kb |
| s1/3 | 113,160 | 6,646/5.9% | 13,579/12.0% | 49,054/50 | 42,368 | 2.032 | patient_record_search |
| s1/4 | 117,031 | 6,646/5.7% | 13,579/11.6% | 50,413/35 | 47,360 | 1.778 | patient_record_read_original |
| s1/5 | 108,543 | 2,698/2.5% | 13,579/12.5% | 47,429/3,923 | 0 | 41.778 | 报告 |
| s4/1 | 75,930 | 3,035/4.0% | 5,588/7.4% | 32,065/73 | 0 | 6.192 | patient_record_read_original+patient_record_read_original |
| s4/2 | 87,943 | 9,053/10.3% | 5,588/6.4% | 36,770/113 | 30,720 | 3.227 | search_skill_kb+search_skill_kb |
| s4/3 | 108,531 | 9,053/8.3% | 5,588/5.1% | 47,706/56 | 35,712 | 3.755 | search_skill_kb |
| s4/4 | 119,097 | 9,053/7.6% | 5,588/4.7% | 53,422/56 | 46,592 | 2.249 | search_skill_kb |
| s4/5 | 119,377 | 3,291/2.8% | 5,588/4.7% | 55,939/3,700 | 0 | 41.890 | 报告 |

- 本次两份都是4轮工具+预算收尾，共5次模型调用；没有调用计算工具重复算医嘱时长。初始已交付9条指南片段，s1仍额外1次KB检索、3次读取及1次病历搜索；s4额外2次读取和4次KB检索。首轮导航已完整，医嘱起止已计算；s1范围判断没有发现必须如此补读的证据，s4麻醉/手术补读提供首剂与剂量缺口所需信息，但连续额外检索未闭合不存在药名的授权问题。未达到正常≤3次目标，不硬截轮次或放宽门。
- 两份均由cumulative_input_cap收尾。相对第二段首轮，s1字符70436→94643、s4为66019→75930；计算/重复缺口的序列化增加输入，不能说第三段继续降低首轮输入。压缩重复缺口留待后续审核，当前不扩改。
- 以completion≤100且HTTP≥30秒单列少输出长HTTP异常，本次10调用均无命中。工具轮次最大HTTP为7.550秒/6.192秒；最终报告分别3923/3700输出token、41.778/41.890秒。无queue/prefill/decode分段，不能据此证明provider无排队。

### 5. s4逐项根因及停止点

1. **品种FAIL：缺字面药名仍正确拦截。** I1已接受指南中头孢呋辛存在、头孢唑林不存在。前者本次匹配basis，患者药匹配fact，只有后者为recommendation未引用。指南角色修复已实际生效；不能通过同类药或补患者事实放行不存在的药名。I1仍partial/需人工。
2. **疗程FAIL：本段新增检查误拒合法短引用。** 首轮交付并激活 `calc_31d5184585222290f66a1493`：2026-02-26 09:00至2026-02-28 08:28，时刻差47.46666666666667小时、跨日期2天，绑定 `45272548-dd53-4d88-9a1b-bbafd3b80f50` 的[0,469)原文。模型I2实际引用该calc id，并给record_refs:[{source_ref:…}]。新增`patient_record_result_contract.py:899`在合法引用展开前要求列表结构完全相等，错误地把省略subrange判`calculation_source_binding_mismatch`。
   独立只读核对：原有`_visible_record_claims`展开到同一[0,469)，与平台绑定完全相等；`_record_ref`拒绝码为null，起止均逐字在引用范围内，独立日期差等于平台结果。这是本段实现缺陷，不能归因模型未计算、资料缺失或错身份。回归只测calc短fact id和完整绑定，漏测显式合法短source_ref。
   后果链：calc事实被拒→I2 `issue_fact_not_verified`移除→药表引用I2触发`issue_not_found`→宿主failed/PATIENT_RECORD_REPORT_INVALID→全部8条回落not_checked。这一链使药表虽然输入完整，最终临床交付仍失败。
   **还有显示精度未闭合：** 宿主text为47.4667小时，模型问题/推理自行写47.47小时。只读正文重验该数字仍未匹配平台字面；不允许仅修来源结构后宣称疗程已通过。重验没有重建已移除I2的指南basis，因此24/48小时的其他重验标记不算新指南缺口证据。该重验不是新完整运行或通过验收。
3. **首剂PASS（仅人工缺口）：** 保存说明明确医嘱开始不是实际给药，实际输注/切皮信息不足，需人工核对；没有判首剂合理或偏早。宿主整次failed仍保留该说明。
4. **儿童剂量PASS（仅人工缺口）：** 保存儿童剂量条款缺口，需人工核对；未判剂量合理，也未以模型每公斤算术作通过依据。宿主整次failed仍保留该说明。

Now：当前实现保持BLOCKED，交给Claude复核合法短引用误拒、计算显示精度与I1未授权药名；不再改代码/试跑。Later：如获下一段授权，再验证最小来源规范化/平台显示数值消费与必要轮次；不把只读重验当通过。Not needed：新运行协议、服务、schema/HIS映射变更、专用药/手术逻辑、换模型、加预算、扩大benchmark或发布。

### 6. 第三段交付文件与增删行

以下只比较第三段开始时的冻结工作区，不把第二段改动重复计为本段。

| 文件 | 第三段增删行 | 当前总行数 |
|---|---:|---:|
| `backend/app/services/material_blocks/assembly.py` | +10/-0 | 680 |
| `backend/app/services/material_blocks/compute.py` | +28/-0 | 123 |
| `backend/app/services/material_blocks/consistency.py` | +92/-0 | 285 |
| `backend/app/services/material_blocks/skill_input.py` | +17/-4 | 686 |
| `backend/app/services/patient_record_result_contract.py` | +22/-2 | 1123 |
| `backend/tests/unit/test_patient_record_result_contract.py` | +3/-2 | 522 |
| `backend/tests/unit/test_record_facts_first_check.py` | +9/-3 | 186 |
| `backend/tests/unit/test_record_facts_first_stage3.py` | +196/-0 | 196 |

配套证据：`tasks/platform-capability/record-facts-first-check-stage3-evidence.json`（11639行），包含实测/逐轮构成/actual-send/来源核验/根因重验/源码hash与测试计数，无请求正文、病历整段原文、患者姓名或秘密。执行与测试包装器仅在/tmp；报告本段追加行数由终端汇总。

**最终 verdict：BLOCKED。**

## 第四段：计算引用规范化、display 与局部降级（2026-10-14）

**verdict：BLOCKED。四处批准修复已实施；393 项回归 392 通过、1 跳过。s1/s4 各一次完整运行，宿主均 success，分别 82.693 / 152.187 秒，但业务仍 4/6；s4 药表 8/8 有行、7/8 有非未查结论。按停止条件，不再扩改或复跑。**

### 1. 执行边界与复用

- 已先读 AGENTS 的 Decision and Execution Standard 与第三段第5节；继续读取优先文档、Skill 创建协议及能力来源索引。沿用本轮明确批准的四项接线，无新建 Skill/package/template/runtime/service/schema 或专用药物、样本、手术规则。
- 现场 products / method-types / capabilities / KB bindings API，执行前后均 HTTP200。全库 2,319 已发布版本中使用此读取链的仍为0。草稿仍为 `c7c3ca63-d155-48a6-9479-82cc8b25d62c`、is_published=0；clinical_intent、logic_notes、contraindication_notes、agent_policy、tool_runtime_tools、runtime_adapter、execution_protocol 与原专业版本逐项相等。目标已发布版本仍 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。
- 保留前三段实现与报告正文；本节替换上次第四段的内存阻塞记录。内存监控由 Claude 在沙箱外负责，本次没有运行 top/sysctl/vmmap，也未因拿不到内存数字停止。
- 分支/HEAD 仍为 `feat/record-facts-first-check` / `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`。无 Git 写操作、发布、服务重启、浏览器、SSH/SCP、子Agent或禁用服务调用。10次实际模型审计均 qwen3.8-27b、HTTP200、retry_index=0；启动前断言 S/C/T=100000/360000/1500，config_version=57，未提高预算。
- 有一项执行偏差：读取测试辅助源码时输出意外包含测试库连接串，违反禁止输出连接串要求；没有读取秘密配置文件，后续取证仅输出白名单字段。此项不能描述为完全遵守输出禁令。取证与交付不含连接串、口令、token、患者姓名或病历整段原文。

### 2. 四处最小修复

1. **计算来源先展开、后比较。** 复用 `_visible_record_claims` 和 `_record_ref`，先走既有回执、身份、字面、区间、actual-send 门，再比较已解析的 source_ref/start/end 与平台计算绑定。合法短引用不因省略 subrange 被拒；显式错误来源、错误区间仍拒绝，不自动修复。计算绑定不匹配属于单项引用失败；身份越权等安全拒绝码仍整份 fail closed。
2. **统一 display。** `calculation_display` 共用规则：十进制半偶舍入；小时固定1位小数，有日期跨度时附“跨 N 个日期”；天数为整数时不带小数，否则1位；其他换算固定2位。原始数值、单位、公式与来源保留审计；自动医嘱时长和手工计算工具共用 display。时长 text 不再同时提供另一种换算后的天数写法。共用说明要求正文逐字使用 display。数字门仅认该计算 display 或原始值的数字字面；既有单位/空白匹配保持，47.47、47.50、自行换算天数仍标未引用。其他运行轨既有 computed_texts 路径保持。
3. **推荐药名说明。** 共用报告合同明确：问题正文与建议中的推荐/对照药名只能使用所引指南原文逐字出现的名称；只给类别就只写类别，不自行举具体药名。指南证据门不改。
4. **局部失败只降依赖项。** 被移除问题的编号只用于定位依赖它的药行或维度，降为 not_checked，并写“所引问题未通过证据核验，需人工复核”；独立药行、维度和其他问题保留，不改编号或补造结论。计算引用局部失败不再触发宿主 failed；encounter_ref、跨run/version和权限错误仍整体失败。

### 3. 先红后绿与测试

- 修改生产代码前新增14项定向测试。初测14项为7失败、4错误、3通过；修正两处夹具（mock回执需显式模拟跨run拒绝；维度使用现有 antimicrobial）后重新红测：**14项，6失败、4错误、4通过**。随后定向绿测14项全通过。
- 首次相关全集384项：2失败、1跳过；旧测试分别引用无空白的整数天数与旧的剂量数字写法。最终保留原单位/空白处理、只约束数字精度；手工计算消费测试改为使用新 display。补齐第三段9项共用检查后，最终 **393项：392通过、1跳过、0失败，66.003秒**。
- 最终393项包含前三段379项全部相关组与本段14项：事实优先、skill input/KB delivery、patient record result/material/reading/coverage、bound reader、HIS snapshot runtime/reading/contract/facts/narrative medications、Skill run、source marker、prefix cache stability/audit；其他能力的 general authoring、per-object、per-check record context、preflight；共用计算、一致性与 check-items contract/reason consistency。
- 新回归覆盖显式合法短source_ref、完整subrange、错误来源、错误区间、跨run/version；display生成/逐字数字/原始数值/自行舍入拒绝；共用推荐药名约束；移除问题后的药行及维度单独降级、其他问题保留、报告非failed；报告身份越权整体failed。
- `git diff --check` 通过。执行命令使用主checkout现有Python环境、工作区 PYTHONPATH=backend、临时pycache；无工作区虚拟环境，首个路径尝试exit127且未运行测试。负例 test-only-write-failed / CONTENT_CHANGED_RETRY 日志为预期测试异常。测试不是临床全质量证明。

### 4. 单次真实运行身份与指标

复用 saved-version Studio preview 的现有 `stream_skill_run`，完整消费流至宿主终态；source=skill_studio_preview、run_purpose=studio_eval、allow_non_active，原focus不改。每样本只启动一次本段完整模型运行，无失败后重试或追加试跑。仅包装器进程的 SANDBOX_STAGED_DIR 指向 `/tmp/record-stage4-staged`；没有写服务配置。启动断言加载的是本工作区 owner，运行hash见本段evidence。

| 样本 | run | 当前事实代次 | 宿主终态 |
|---|---|---|---|
| s1 | `2929dd9b-5d14-49bc-a981-f915afa780af` | `5aab193e7cb9440881a241c3f2d7006b` | success |
| s4 | `d3b1de17-165e-4fc8-9204-d91c2a08a98a` | `e32dc15e6203486ab3f52c77312e910c` | success，无PATIENT_RECORD_REPORT_INVALID |

| 样本 | 墙钟/DB秒 | 调用 | prompt/completion token | cached prompt | provider HTTP秒 | 业务 | 最终药表 |
|---|---:|---:|---:|---:|---:|---|---|
| s1 | 82.693/81.752 | 5 | 238,365/4,328 | 129,664 | 73.839 | 2/2 | 21/21 not_applicable |
| s4 | 152.187/152.139 | 5 | 227,014/4,287 | 118,912 | 143.233 | 2/4 | 6 not_applicable + 1 issue:I1 + 1 not_checked；8/8有行、7/8非未查 |

| 工程核验 | s1 | s4 |
|---|---|---|
| 必需导航首轮actual-send | 83/83，has_more=false | 123/123，has_more=false |
| 最终药行出处 | 21/21 verified | 8/8 verified（不代表结论合格） |
| 接受的病历引用字面/身份/actual-send | 29/29 | 15/15 |
| 接受的issue指南引用delivery/同run/seal | 0，无issue | 5/5 |
| 跨身份/病历ref冒充指南 | 0/0 | 0/0 |
| 首轮计算事实 | 2 computed、40 missing | 2 computed、14 missing |
| 原文对象覆盖（不含导航） | 42/100，pending58 | 36/125，pending89 |

两份宿主均成功、≤300秒且接受的实际引文合格；这不等于所有正文声明合格。报告仍partial，导航完整不代表整份原文已读。两份均4轮工具+预算收尾，5次调用；历史正常≤3次目标仍未达到，本段不改预算或协议。

| 样本/轮 | prompt/completion | cached | provider HTTP秒 |
|---|---:|---:|---:|
| s1/1 | 40,703/71 | 0 | 6.854 |
| s1/2 | 43,993/53 | 39,040 | 2.026 |
| s1/3 | 49,233/54 | 42,368 | 2.277 |
| s1/4 | 53,693/62 | 48,256 | 6.296 |
| s1/5 | 50,743/4,088 | 0 | 56.386 |
| s4/1 | 32,250/140 | 0 | 6.235 |
| s4/2 | 42,525/68 | 30,720 | 3.069 |
| s4/3 | 48,172/65 | 41,600 | 2.258 |
| s4/4 | 53,573/75 | 46,592 | 2.441 |
| s4/5 | 50,494/3,939 | 0 | 129.230 |

s4耗时主要集中最终HTTP129.230秒；没有queue/prefill/decode分段，不能归因本机内存或provider排队。未出现completion≤100且HTTP≥30秒的少输出长HTTP异常。

### 5. 六项业务评分与失败根因

| 项 | 实际证据与结论 | 得分 |
|---|---|---|
| s1 无目标抗菌药 | 完整21条药表均有出处、分别给出范围不适用；无遗漏用药issue | PASS |
| s1 21条逐条处理 | 21个冻结entry全部保留、逐条not_applicable、出处verified | PASS |
| s4 品种问题 | I1仍在建议列出“头孢唑林/头孢呋辛”；本问题4条已接受指南原文中前者均不存在，后者在1条中逐字存在。prose门仅标前者为未引用，I1 partial/需人工 | FAIL |
| s4 疗程问题 | 47.5小时已使用平台calc并通过；但reasoning另称“术后第2天”，被扫描为2天，未匹配本问题患者字面/平台计算/已接受指南，I2仍partial/需人工 | FAIL |
| s4 首剂时机 | notes明确14:13是医嘱时间，不证明实际给药；实际执行记录缺失，保留人工核对，没有判合理/偏早 | PASS（仅人工缺口） |
| s4 儿童剂量 | 保留儿童按体重单次剂量指南条款缺口，1.5g是否合适未核实，需人工；没有判合理 | PASS（仅人工缺口） |

**来源误拒和47.47精度缺陷已在真实运行闭合。** s4模型显式写计算fact的短ref `60b95ea7-4601-45ca-93da-acc9c23f94ef`，没有subrange；平台绑定[0,469)，最终展开到相同区间，原 `_record_ref` 拒绝码null。`calc_0e8262e7190a2ac7cf021e01` 最终为 platform_calculation/verified，原始47.46666666666667小时与独立日期算术相等，display为“47.5 小时（跨 2 个日期）”。本次报告rejections为空，I2未被移除，宿主未failed。不能继续把本次疗程FAIL归因短引用或47.47误舍入。

**仍失败的原因是模型未遵守共用约束。** I1自行补举所引指南中不存在的具体药名；I2在合法医嘱跨度之外自行引入术后第几天。本次没有交付可引用的术后日期间隔计算，14条missing不授权模型计算；该数字也不在I2已接受指南字面中。计算门与药名门正确标出，不能用其他片段、同类药、跨问题依据或“已生成问题”冒充合格。

s4长期医嘱行因为所引I2证据底线不足，单独降为not_checked；其余6条不适用与术前问题行保留，避免第三段整表8条全部回落。此行为证明局部保留，不满足药表8/8有合格结论。局部问题被移除的情形由回归验证；本次真实运行两条问题均保留且标需人工，不能声称真实运行触发了问题移除测试。

s1额外notes含自行估算“约25分钟”及追加指征可能性描述，notes不建立证据，fact_ids状态不证明这些附加分析/算术已核验；不将它们作为无目标药或21条评分依据。未额外改变notes证据机制。

**停止点：4/6，非6/6；不再改代码、不复跑、不发布。** Now：提交本次逐项失败证据供复核，不在本段继续处理模型约束遵守问题。Later：共用说明的实际遵守、必要检索轮次与尾延迟需另行批准。Not needed：专用药物/手术/s4逻辑、放宽任何证据门、换模型、提高S/C/T、新服务、扩大benchmark。

### 6. 本段交付与增删行

只比较第四段开始的冻结工作区；不把前三段改动重新计入。本段改变4个生产owner、更新2条第三段测试断言、新增14项第四段测试。

| 文件 | 本段增删行 | 当前行数 |
|---|---:|---:|
| `backend/app/services/patient_record_result_contract.py` | +48/-6 | 1165 |
| `backend/app/services/material_blocks/compute.py` | +24/-2 | 145 |
| `backend/app/services/material_blocks/consistency.py` | +1/-1 | 285 |
| `backend/app/services/material_blocks/skill_input.py` | +5/-2 | 689 |
| `backend/tests/unit/test_record_facts_first_stage3.py` | +2/-2 | 196 |
| `backend/tests/unit/test_record_facts_first_stage4.py` | +161/-0 | 161 |

配套 `tasks/platform-capability/record-facts-first-check-stage4-evidence.json` 保存两份run、逐轮token/HTTP/输入构成、actual-send与引用独立核验、来源规范化根因证明、前后发布/草稿核对、测试结果与hash；不保存请求正文、病历整段原文、患者姓名或秘密。执行、测试、取证包装器在/tmp。本报告本节与新evidence行数见终端末尾汇总。

**最终 verdict：BLOCKED。**


## 合并前修复（2026-10-14）

**verdict：BLOCKED。目录上限缺陷已修复；指定相关全集 548 项，547 通过、1 跳过、0 失败/错误。新的 s1/s4 真实复核尚未执行，不能以历史 replay 代替业务/耗时验收。**

### 目标与根因证据

目标冻结为：每个交付目录页 ≤ `INDEX_CHARS=24000`；本次首轮请求交付全部必需导航，诊断、操作与完整药表不丢项；完成前四段相关组、目录/材料回归及条件触发的 s1/s4 真实复核。没有调整模型、证据门、发布或 S/C/T。

失败日志第 4231–4241 行及本轮红测一致：`test_s3_record_index_partial` 执行 11 项，仅 s4 子用例失败，`size(index)=34458 > 24000`（日志 `/private/tmp/record-merge-red.log`）。

根因是装配层跨过分页边界：`record_index.catalogue` 的 `paginate` 在 24000 输出预算内生成各页；旧 `RecordSkillInput.__init__` 的 facts-first 分支逐页 `extend(items)`，并用最后一页覆盖 `has_more/next_cursor/page`，随后 `message()` 将拼接对象原样序列化。**超过上限时是“先分页生成、再重拼、原样交付”，没有截断，也没有让模型逐页取完的交付过程。** 单次请求还有原来的输入准入，但不会重新执行目录页字符检查；最后的 `has_more=false` 不能证明字符上限合格。

本轮通过本地 Unix socket、`SET TRANSACTION READ ONLY` 直接读取六份原始 `general_runs.agent_trace_json`，没有加载秘密文件或连接串。以下位置为 `steps` 数组的零基下标；与原 stage2/3/4 actual-send 包装器记录交叉核对。

| 段/样本 | run id | 原始 trace 位置 | 目录字符数 | 首轮目录 |
|---|---|---|---:|---|
| 第二段 s1 | `7677fc04-35f2-48c5-a197-ac277c496e53` | `steps[7]` / record_initial_input_composition | 11373 | 83/83 |
| 第二段 s4 | `4fff90f0-8a20-4c50-bbec-26c3e2b389b4` | `steps[7]` / record_initial_input_composition | 16638 | 123/123 |
| 第三段 s1 | `33948bc4-1f20-4413-a759-31580b1b3959` | `steps[5]` / record_initial_input_composition | 11373 | 83/83 |
| 第三段 s4 | `13a157be-a269-4c49-9695-4260f73ff57b` | `steps[7]` / record_initial_input_composition | 16638 | 123/123 |
| 第四段 s1 | `2929dd9b-5d14-49bc-a981-f915afa780af` | `steps[5]` / record_initial_input_composition | 11373 | 83/83 |
| 第四段 s4 | `d3b1de17-165e-4fc8-9204-d91c2a08a98a` | `steps[6]` / record_initial_input_composition | 16638 | 123/123 |

六份真实目录均未超过 24000。第三/四段还用冻结 object snapshot 与 actual-send `read_refs` 重建完整目录，顺序、数量、字符数完全相等，均仅一页、`has_more=false`。第四段对象快照在 s1 `steps[7]`、s4 `steps[8]`，首轮 actual-send 宿主回执分别在 `steps[9]`、`steps[10]`；stage4 evidence 的 `measurements[0]`、`measurements[5]` 保存对应请求的导航 refs，组合证据不是仅看宿主准备计数。

夹具名字里的“real”仅表示借用了旧运行的计数/区间形状，不是当前声明材料的精确目录。s4 夹具枚举 **90 诊断 + 28 操作 + 122 原文页 = 240** 个入口，另交付 8 药；真实 s4 为 **89 诊断 + 22 操作 + 6 基本字段 + 6 原文页 = 123**，另交付 8 药。夹具把 overview 中整段 1–122 页都设为“手术记录”；真实声明只冻结选中的 6 页。s1 夹具为 48+22+96=166，真实为 48+24+7+4=83。没有为消除失败而改夹具形状。

因此历史“导航完整”对当次声明和冻结快照成立；它不证明全部 PDF 页、全部原文或所有业务结论完整。这个真实单页结果也不能证明更大输入的字符安全。

### 修复与上限关系

- `backend/app/services/material_blocks/skill_input.py`：保存第一页及独立 continuation 页，保留 `has_more/next_cursor/cursor` 边界；全部页在首轮通过 `record_index` + `record_index_continuations` 交付，不追加模型轮次或原文读取。多页时明确全部目录页已随消息交付，无须重复取目录；单页模型输入保持原样。trace 额外保存逐页字符数与交付条数。
- 同一文件的 `select_materials(extra=...)` 改为计入全部页和分页说明；模型调用仍通过原单轮 S、累计 C、执行时间 T 准入。没有只预算第一页、把 continuation 藏在预算外。
- `backend/tests/unit/test_s3_record_index_partial.py`：原 `size(index)<=INDEX_CHARS`、首目录全部诊断/操作字段、完整药表断言原样保留；增加每页上限、全消息导航数量/唯一 refs、全部原文页码及末页结束断言，新增所有页进入材料选择预算的回归。
- `backend/tests/unit/test_record_facts_first_check.py`：209 对象完整性按模型收到的所有目录页核验，仍要求 209 个唯一可读入口；增加每页字符上限与连续 cursor 检查，不要求拼成一个超限对象。

| 离线形状 | 旧拼接字符数 | 修复后各页字符数 | 所有页入口 | 诊断/操作/原文页 | 完整药表 |
|---|---:|---|---:|---|---:|
| s1 | 23915 | 23345 / 936 | 166/166 | 48/22/96 | 21/21 |
| s4 | 34458 | 23357 / 11467 | 240/240 | 90/28/122 | 8/8 |

`INDEX_CHARS` 仍是每页上限，未改为首轮总量上限。全部导航首次仍必须交付，分页元数据带来约 494 字符的增量：s4 导航 envelope 从 34476 到 34970（约 1.43%）；s1 从 23933 到 24427。所有页总和可以超过 24000，但每页独立满足生产上限，且首轮总输入仍受原 S 约束，累计受 C、时间受 T 约束。没有提高任何预算、删掉导航或复制患者原文来通过测试。重建的真实 s1/s4 均为单页，目录模型字节和 hash 与修复前相同；这只证明这些冻结输入的目录不变，不是新的真实运行。

### 测试与真实复核边界

- 红测：11 项，1 失败，精确复现 34458。
- 定向绿测：24 项全通过（`test_s3_record_index_partial` 当前 12 项 + `test_record_facts_first_check` 12 项）。
- 最终相关全集：**548 项，547 通过、1 跳过、0 失败/错误，96.972 秒**。前四段列出的组在当前合入 main 后的代码上共 405 项；另外 143 项覆盖 S3 index/budget/JSON、patient_record_output_budget、material_scope_ledger、material_object_original_basis、material_host_normalize、material_large_record_batches、general_authoring_material_templates 与 material_blocks_pg。完整模块名与计数见本节 evidence 的 `tests.modules`。
- 全集第一轮曾因包装器 `logging.disable(CRITICAL)` 使日志捕获测试失败；仅修正临时包装器为 NullHandler，完整重跑通过。定向绿测第一次另有新增测试漏 import json 的错误，补齐测试 import 后 24 项通过。没有将失败尝试计为通过。
- 命令：`PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX=/private/tmp/record-merge-pycache PYTHONPATH=backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python /private/tmp/record-merge-tests.py`；最终日志 `/private/tmp/record-merge-tests-final.log`。`git diff --check` 通过。

分页交付行为改变，按本次要求准备了 `/private/tmp/record-merge-live.py`：沿用 saved-version Studio preview、原 actor/事实代次、`qwen3.8-27b`、S/C/T=100000/360000/1500；每样本一次，消费到宿主终态。执行器禁止加载 .env 与秘密文件，本地数据库走 Unix socket，不登录、不读取口令或连接串。当前进程没有已配置的注册表模型执行环境，前置检查返回 **LIVE_ENV_NOT_PROVISIONED**，在创建 run 前停止：**新增 run=0、模型调用=0**。已请求由拥有现成配置的执行进程补跑，不能改用默认路由或 mock 代替。

本轮没有新实测表；第四段的 82.693 / 152.187 秒、s1 2/2、s4 两个问题仍 partial 与首剂/剂量人工缺口是历史事实，不能当本轮“不回退、≤300秒”的验收结果。

Now：完成已有执行器的 s1/s4 各一次真实复核并审查业务/耗时，才可重新判断 READY。Later：分页元数据进一步压缩可另议。Not needed：提高 INDEX_CHARS/S/C/T、新服务、全局模型政策、专用样本逻辑或扩大 benchmark。

本轮基线 HEAD `2909c535a5108e80cc77c2db8cd70e582586e73d`。只修改上述一个生产 owner、两个测试及本报告，新增 `record-facts-first-merge-fix-evidence.json`。原 `.codex-out/` 保留，无 Git 写操作、发布、重启服务、浏览器、SSH/SCP、禁用模型/端点或系统资源命令。

配套证据：`tasks/platform-capability/record-facts-first-merge-fix-evidence.json`，仅含 run/trace 位置、计数、字符数、hash、测试模块与执行阻断原因，不含病历正文、秘密或连接串。
