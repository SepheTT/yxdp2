# 阶段 3：单份病历用药清单方案

成文：2026-10-01，依据2026-09-30决策及代测报告。状态：**方案可讨论；工具、chat 分流和 skill 接线均未实施，NOT READY**。

本次只新增本文档。没有修改生产代码、数据库、服务、分支或提交。工作树为 `docs/phase3-medication-plan`，HEAD `8b2899802bac1e2602a79bdb4576bd74870c354a`；已有 `frontend/tsconfig.json`、决策记录和提示词的改动保留。没有读取 `.env` 或凭据，没有运行模型、重新抽取、试跑 skill 或浏览器问答。

## 1. 冻结目标与完成条件

**目标：给一次就诊的固定版本返回有出处的全部用药记录，并如实说明哪些内容没有读到、没有拆清或没有确认。** 这里的“用药记录”包括医嘱、麻醉给药记录、病程提及、出院带药和药品计费；这些来源分开呈现，不能统称“已经执行的药”。

工具完成条件：三份既有电子病历样本的可辨认、转录完整电子页，药品条目查全率 ≥95%、字段准确率 ≥98%、药品分类精确率 ≥98%；每份及表格/麻醉/叙述来源分别计分，不靠总平均掩盖漏项。关键字段错误但标为已确认的条目为 0；出处可定位率 100%；原始条目无静默丢失；跨版本/越权引用为 0。未完成 Claude 原页核对及用户抽查不能宣布通过。临床判断另验，不阻塞解析工具。

顺序依决策 M：①清单工具 → ②chat 清单题 → ③pi 小验证及 skill 接入。只解决用药，不重开全部 M4，不把 pi 当作提升召回率的办法。依据：决策记录 `:242–248`、C `:60–73`；`AGENTS.md:19–28`。

## 2. 现场证据与两版摸底

### 2.1 证据边界

- 代码证据来自上述 worktree HEAD；决策记录包含用户今天已修改的 M 节，以工作树文本为准。
- 指定的 `evidence/local-e2e-20260930/REPORT.md` **不在本 worktree**；实际读取的是主目录同相对路径文件：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/patient-record-platform/evidence/local-e2e-20260930/REPORT.md`。以下“代测报告”均指它，不补拷贝证据。它记录的是当时 main `efc8b6a…`，不能冒充本分支的新一次实测（报告 `:7、29–51、115–128`）。
- 本轮数据库直接查询主库；所有连接带 `options='-c default_transaction_read_only=on'` 或等价 PGOPTIONS，并现场 `SHOW default_transaction_read_only` 得到 `on`。只用 SELECT/SHOW；没有导入应用配置或调用会建表/注册资产的业务函数。
- 查询只取 `encounter_versions.current_fact_generation_id` 指向的批次，不累计历史 generation。单位计数按事实 occurrence；来源分类按 `source_index=0`，不把一条事实的多个出处重复计数。

### 2.2 当前批次

| 项目 | 新版 | 旧版 |
|---|---|---|
| version | `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` | `f9a81953-1c07-4de8-bbce-78ae9feaecd8` |
| encounter | `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` | `662ab911-a778-4791-95cd-c3bfeb8b876d` |
| generation | `96564e18b6fe46b6ab0c16d0209a6d1e` | `a6e4a24f096c46d49107f2531b0994b1` |
| 规则 / 模型 / 状态 | 两版均 `patient_record_facts/22` / `qwen3.8-27b` / `published` | 同左 |
| medication_order | **89：confirmed 65，needs_review 24** | **228：confirmed 158，needs_review 70** |
| 来自长期 / 临时医嘱单 | 5 / 54，全部 confirmed | 19 / 112，全部 confirmed |
| 来自麻醉记录 | p74，15 条，全部 needs_review | 当前文书目录无“麻醉记录”；不能据此断言原件完全没有麻醉相关内容 |
| 其余 medication_order | 15 条，含入院、病程、手术、出院及其他文书 | 97 条，含病程、出院、同意书、护理等 |
| 有 dose / unit / route / frequency | 17 / 8 / 6 / **0** | 27 / 25 / 21 / 14 |
| 有 start_time / stop_time | 65 / 2 | 133 / 7 |
| name 含 `┓` 或 `┛` | **4** | **42** |
| 非空 combination_group | **0** | **0** |
| 整批 coverage：total / failed / needs_review | 3309 / 111 / 199；uncovered=0 | 4390 / 114 / 264；uncovered=0 |

以上为只读 SQL/JSON 汇总 **DB-1**（复现查询见附录）。`confirmed` 是现有原文与字段校验的状态，不是“已经完整拆字段”或“临床认可”。coverage 的单位是处理单元，不能与 89/228 条事实、页面数或界面失败事项混算。

**必要摘录（DB-2）：**

- 新版 p59 行5–6：`0.9%氯化钠注射液 100 ml ┓`；`注射用头孢噻肟钠（国采） 1.5 g iv\n┛\ndrip bid`。起于 `2026-02-26 09:00`、止于 `2026-02-28 08:28`；剂量、单位、途径、频次均未拆，仍为 confirmed。
- 新版 p61 行16–17：`0.9%氯化钠注射液 100 ml ┓`；`注射用头孢噻肟钠（国采） 1.5 g iv drip 术前 ┛`。二者分别存储，均未组成 group。
- 新版 p74：苯磺顺阿曲库铵的 dose 为 `4m g`；还有 `0.0 1m g/k g`、复杂泵入剂量。15 条中亦有“术中体温监测”“术中主动保温”这种非药品。
- 旧版 p62–67：长期19行、临时112行；`5%葡萄糖注射液（科伦） 100 ml ┓` 与 `维生素K1 10 mg iv drip ┛` 等同样未拆组；另有 `1 u im 术前30min` 留在 name，说明补齐一个符号集合还不能解决全部尾缀。
- 新版 p61 行22、23为相同药名、剂量、起始时间的两行葡萄糖氯化钠钾。两行位置不同：不能仅凭字段相同删一条。

代测报告 N2/O1 的漏项在当前分类事实中可以查到，但这只证明这些例子没有在抽取层丢失，不证明整个事实批次完整。报告 `:60、65、78–80、91–93、115–121` 已区分未读到与原病历不存在。

## 3. 根因：分别落在哪一步

### 3.1 表格类医嘱单

链路是 `load_input` 选定转录 → `build_work` 拆表格行 → `_table` 映射列 → `enrich_cells` 拆医嘱内容 → `validate_fact` 检查原文 → `publish` 发布。

| 现象 | 已证实产生位置与原因 | 影响 |
|---|---|---|
| 检验、护理、饮食等混入 | **原合同如此定义。** `patient_record_fact_table_rules.py:literal_mapping :26–38` 把医嘱内容列映射为 medication_order，不筛药；叙述提示词 `patient_record_fact_observations_v1.md:8`、M4协议 `:40、49` 也明确每行包括非药物医嘱。DB-2有护理、饮食、检查实例 | 89/228是医嘱／用药数量，不能当药品数量；直接“修掉非药品事实”会破坏原合同 |
| 成组未识别 | `patient_record_facts.py:combination_groups :119–127` 只认 `┐┌` 开、`┘└` 闭；`mark_continuations` 的续行正则也仅有细线符号（`patient_record_fact_table_rules.py:84–109`）。DB-1的4/42条粗线符号全部 group为空 | 组的起止、共享用法无绑定；不应按相同时间猜组 |
| 整行塞进name、dose/route/frequency空 | `_table :932–949` 取整格name后调用 `enrich_cells`；后者 `:830–846` 要求可完整匹配的尾缀，符号集合不含 `┓┛`。粗线尾符及 `iv ┛ drip bid` 打断词序，dose规则也无法匹配末尾。`术前30min` 亦不在完整频次语法内（`:831–844`） | 原文没丢，但字段解析失败；当前函数没有给“name内仍有给药尾缀”统一加质量提示 |
| 整行仍confirmed | `MedicationOrder` 只有name必填，其他字段可空（`patient_record_fact_schema.py:21–31`）；`validate_fact :577、633、639–668` 主要核对来源、已有字段和结构风险，不要求解析完所有尾缀。粗线也没命中 `_table` 的组合不清标记 | 确认的是保留下来的字段有原文，不能等同工具级字段就绪 |
| 列映射还需模型 | 本机长单表头是“起始日期 / 时间 / 医嘱内容 …”，临时单是“日期 / 时间 / 医嘱内容 …”；并不命中 `literal_mapping` 的单列起始时间规则。DB-3 `state_json.maps` 实际为 name列2、start_time列[0,1]；长单stop_time列[5,6]，执行时间列被ignored。`_table :901–914` 对未命中表头调用模型并缓存 | 已可复用这些实测映射；将日期/时刻双列模板确定化可减27B负担，但不是本轮重建通用表格引擎 |

**本期不删除非药品原事实，也不调整所有医嘱抽取逻辑。** 在独立用药视图内分药品、非药品、待判定，补齐组合和字段解析；用真实表格金标验证后才决定是否把纯解析函数回用于事实抽取。

### 3.2 麻醉记录、病程、出院记录等叙述／半结构来源

- **`4m g` 不能称为已核实的OCR噪声。** DB-3的新p74工作项145中，来源方法是 `text_layer`；`74:tables:0` 单元格分别含 `4m`、`g`。原始文字表格由 `patient_record_pages.py:inspect_page :317–330` 使用 `page.find_tables()` / `table.extract()`保存；`rows_for :90–98`读取格子，`build_work :167`用空格连接。因此已证明噪声至少在**文字层表格切格/拼接阶段**存在。它最初是PDF字形布局还是解析库错误，**未核实**；没有本轮原页逐字复核，不擅自改成4mg。
- p74表格过宽且无可靠列头，工作项为 `kind=text`、`structure_defect=True`、`numeric_alignment=not_aligned`。`build_work :191–237、267–270`在表头/结构不可靠时改走text；`advance :1033–1035`调用 `_grouped :1001–1024`，分维度交模型。提示词 `patient_record_fact_observations_v1.md:4、9` 要求照抄、拆不清留原样。`enrich_cells :826–828`只拆简单剂量单位，不覆盖每公斤剂量、浓度、输注速度。这解释为什么麻醉药名已抽到，复杂剂量仍是原串。
- p74工作项145保留合格事实但有 `FIELD_NOT_IN_EXCERPT`，146失败；77–80虽有麻醉类型文书，事实未产出且存在失败/不可辨认事项（DB-3）。所以“p74有15条”不等于全部麻醉页处理成功，更不等于15条全是药品。
- `validate_fact :633、667`把结构缺陷等传播为needs_review，当前p74的15条确实全部待核对。保留原值和提示是正确边界；工具仍需给出**逐字段未解析原因**，不能替它猜剂量。
- 病程、出院中临时治疗不等于临时医嘱；`patient_record_fact_text_rules.py:enrich_narrative :67–77`已经限制这种推断，`:101–114`要求明确同句治疗日期才补start_time。但现有schema没有“院前/本次”“开立/记录给药/同意/计费”等来源语义字段。旧版38条来自首次病程、5条来自知情同意书，不能直接纳入“本次已用药”（DB-1）。
- 费用药品实际上在 **billing**，并非当前89/228里有一份费用副本：`redirect_dimension :525–546`及admin提示词 `:9`把费用文书项目归billing；本机两版billing分别207/218条（DB-1扩展计数）。用药工具若只查medication_order就看不到药品计费证据。
- 不按药名合并是有意边界。`merge_identity_facts :444–466`只合并身份和费用总计，不合并用药；决策 L 明确医嘱不自动去重。各来源没有可靠的共同执行ID，缺少“同一次给药”并不等于应该补一个按药名去重算法。

### 3.3 chat为什么漏清单

`patient_record_qa_store.py:execute_run :155–161`在source_qa分支直接进入增强问答；`patient_record_sourceqa_reading.py:read :65–98`按检索锚点扩同文书、按字节预算交付，不全扫事实；`patient_record_sourceqa_service.py:execute_run :175–179`调用共享Source QA链路。这是有界原文问答，不是全量枚举合同。

代测N2没读p59/p74，O1也有预算不足提示（报告 `:80、106、118–120`）。可确认的是**答案工作集未覆盖全部用药来源，且没有全量清单入口兜底**；未做该题逐候选排名审计，不能断言具体漏在哪个检索/重排参数，更不能据此全局调大top-k或换模型。

## 4. 推荐做法：事实之上的确定性整理视图

“整理视图”指：读取已有事实和对应原文，计算一种更适合下游使用的表示；**不覆盖原事实，不新增第二份事实真源**。

推荐三层取值顺序：

1. 全量读取固定generation的medication_order及必要billing，保留occurrence和全部sources；不top-k、不让27B挑药名。
2. 对医嘱文书逐页核对转录行：应用已经明确的列结构、组合符号、给药尾缀规则。事实漏行而转录有行时，在视图增加 `derived_from=transcript` 记录，带行出处；事实与原文不同保留冲突。不能仅整理已抽条目，再把缺行当完整。
3. 对麻醉/出院/病程：先复用已抽事实；可证明的标签、单元格关系确定性拆解。复杂叙述缺失由现有病历问答补证，不能将一次检索回答提升为全文完整清单。若金标显示仍有具体漏项，后续只对相应文书的短窗口用qwen3.8-27b补抽；必须新增录制和来源校验，单独批准，不全量重跑八维。

| 选项 | 取舍 |
|---|---|
| **确定性视图（推荐）** | 新旧版本立即可重算；保留M4原合同；规则与药品目录版本可追溯；日常清单查询不增模型调用。代价是要检查转录覆盖，不能承诺靠已有事实找回已漏叙述 |
| 改事实抽取后重跑 | 能改善整个第三层，但需规则版升级、真实模型重跑、八维回归和历史批次处理；当前只修一个维度，不值得先扩大到整层 |
| 每次让模型从全文生成清单 | 再次受模型窗口、预算、排版和召回波动影响；与C节“规则化、降低27B难度”相反，不选 |

纯计算层与运输层分开：前者只算条目/定位，不写库；未来正式调用仍按现有工具流程记调用与“实际返回来源”，这是审计写入，不是改病历事实。本次没有执行它。

## 5. 目标输出契约（提案，尚非现有API）

建议逻辑名称 `patient_record_medication_list`。输入是宿主确认的 `encounter_id + version_id`，开始运行时冻结 `parse_run_id + structure_id + generation_id`；调用者不能绕过权限任意传病历ID。模型不负责切版本，generation更新不在同一次运行中偷偷切换。

### 5.1 返回头

- `schema_version`、`encounter_id`、`version_id`、`parse_run_id`、`structure_id`、`generation_id`、原件hash。
- `projection_version`（整理规则版）、`catalog_ref`（目录来源、版本/hash）、`computed_at`；不把重算时间当医疗数据发生时间。
- `items`（药品记录）、`unresolved_items`（可能是药或语义未判清）、`excluded_items`（已判非药，含原因及定位，可分页）；`total`、`next_cursor`、稳定 `list_id`。所有分页属于同一冻结输入，清单没取完必须显式标记。
- `coverage`、`limitations`。成功返回部分清单用 `partial`；没有published facts但转录可读时可走转录规则，明确 `facts_unavailable`；无法读取输入与真正空清单不同。

### 5.2 每条药品记录

| 字段 | 含义与边界 |
|---|---|
| `item_id`、`fact_refs[]`、`derived_from` | 稳定定位到一个来源记录/拆分成员；fact_refs含generation、occurrence、fact_id。拆分后仍能反查原事实；转录补出不冒充已有fact |
| `name_raw`、`name`、`canonical_name`、`drug_code` | 原医嘱字符串永存；name是拆出的原药名；通用名/目录代码仅作为带目录依据的辅助结果，匹配不了留null |
| `dose_raw`、`dose`、`unit`、`dose_kind` | 同时保留原串与可解析值；区分单次量、每公斤量、浓度、输注速度、规格、未知。包装规格/费用规格不能冒充给药剂量；不按体重换算总量 |
| `route_raw`、`route`、`frequency_raw`、`frequency` | 原值与可证明的拆解；未注明用null+原因，不能因“临时”自动填st或凭常识填途径 |
| `order_type` | 长期/临时/出院带药/其他/未注明；出院记录的历史治疗不是出院带药 |
| `start_time_raw`、`stop_time_raw`、解析时间及精度 | 日期、时刻、相对时间分清；不借文书签署时间补发生日期，不用出院日自动补stop；执行栏独立为recorded_execution_time |
| `source_role` | order（开立）、administration_record（文书记载给药）、narrative_mention、discharge_medication、billing；这是证据类型，不是一律已执行 |
| `encounter_scope`、`assertion` | 本次/院前/不明确；已经记载/计划/否定/同意/不明确，须有原句。院前、同意、计划和否定保留在对应分区，不算本次明确用药条目 |
| `group_id`、`group_member_index`、`group_raw` | 同组药物仍每药一条；仅表示组合医嘱，不表示一次执行 |
| `quality`、`field_quality`、`issues[]` | 记录原事实状态、转录风险、解析状态、分类依据分别是什么；每字段可取明确原值/明确继承/缺失/歧义/冲突。不把所有风险压成一个confirmed |
| `sources[]`、`field_sources` | 每条至少一个出处，每个解析或继承字段指向实际来源；具体见下 |

`issues`至少覆盖：`non_drug_or_unknown`、`group_unclosed`、`group_scope_ambiguous`、`unparsed_administration_suffix`、`dose_unit_noise`、`source_structure_defect`、`prior_or_unknown_scope`、`conflicting_sources`、`missing_field`。原facts的needs_review不能因视图正则成功就升级为confirmed；药名已明确、剂量待核对可分别标，不阻断整条显示。

### 5.3 出处

延用现有单位/事实定位：版本、parse run、文书ID及标题/类型、PDF**物理页**、unit_id、table_id、row_no、可用cell位置、原文摘录、字符范围/content hash、坐标、`can_highlight`、原页入口。row_no保留系统原索引，展示时另转成用户行号；不混用文书印刷页码。

字段继承必须同时保留本药行和共享字段行/合并格/表头的出处，注明 `inherited_from`、规则和适用组；不能只引用药名行证明另一行的bid。没有精确坐标仍能跳正确原页，必须显示“只能定位到页/行”。现有基础是 `validate_fact :618–637`、`patient_record_facts_storage.py:list_facts :292–318`；未来运行引用还需走宿主实际返回校验，见第9节。

**定位来源不等于可引用来源。** 当前分类列表 `patient_record_tools.py:77–83`注册classification_excerpt时没有设置citation_eligible；`patient_record_qa_evidence.py:84–94`默认false，`:24–26`会拒绝此类引用。新工具不能直接把这些回执当正式证据：适配层需读取并校验药名、字段及共享用法对应的原文范围，实际交付这些原文后再签发可引用来源（参照read_original `:233–245`），并测试“只返回导航/未读原文”不能引用。纯视图保存原事实定位；正式工具负责原文交付与回执资格，二者不混淆。

### 5.4 完整性声明

**分开四个问题：页是否识别、转录是否可信、规则是否处理完、药品是否判清。** `published`、coverage.uncovered=0、问答verified均不能替代它们。

`coverage`按来源文书/页列出：预期页与识别失败页、未读取页、已读取页、扫描/手写风险页、文书类型未确认页；每张医嘱表的非空数据行总数、已处理行数、药品成员数、非药品数、待判定行数、未解析组数；麻醉/叙述文书的处理范围及事实抽取失败单元/维度。每行有决定，拆组时另计成员，不把行数和药数相等当成校验。

示例声明：

> 本版本目录列出医嘱单3页，已读取3页，页识别失败0页；59条非空医嘱均有分类结果，其中药品/非药品/待判定各X/Y/Z条（实测后填写）。麻醉记录页已逐页检查；部分单元结构或剂量仍待核对，详见页清单。已读完不代表所有文字均识别正确，当前不能保证全部麻醉给药字段完整；医嘱不代表执行，计费单独列示。

其中新版59行是当前DB-1计数，**不是已完成视图扫描的结果**。将来只有工具实际枚举转录并核对行数后才能发出上述声明；当前p74、78–80还有明确缺口，必须partial。也应检查其他/未识别文书，不能只信目录标签；若未做，这一范围明确unknown。

“无用药”只可表达“在已确认范围未找到药品记录”。只要存在未读/失败/待判定/叙述漏抽风险，就不能给全次就诊无用药结论。完整性边界即使通过样本验收也继续返回。

## 6. 药品与非药品：查实的库存及分类办法

### 6.1 本机实际已有资产（DB-4、文件现场检查）

| 资产 | 已核实的内容 | 本期复用边界 |
|---|---|---|
| `backend/app/retrieval/linearrag/resources/drug_names.txt` | 去注释/空行后11767条且无重复；含头孢噻肟钠、苯磺顺阿曲库铵、戊乙奎醚、咪达唑仑、金振口服液等。`:371–372`记录自动合并来源 | 可复用药名候选词表；没有院内完整覆盖/药品有效期/逐词审核证明，不称医院药品主目录 |
| 同目录 `drug_aliases.txt` | 7338条别名映射；`drug_normalizer.py:_load_alias_map :20–52`和 `normalize_drug_name :59–67`已有消费代码 | 可辅助通用名匹配；盐型/复方可能改变含义，不能靠canonical_name合并原药或转移剂量 |
| KB文档 `3c202a3d-2ba6-4c43-87c2-fe84110ae803` | 数据库标题为“国家基本药物目录（2026年版） - 副本_加水印(1).pdf”，index成功、is_searchable=true；检索表有950条可检索可引用片段，p29有咪达唑仑条目 | 可作为目录候选资产；这里只验证上传标题/入库内容，未核实官方身份、年版真实性、全量覆盖或结构化目录消费路径。**不能“检索不到→不是药”** |
| prescription_review_engine 的 `drug_master.json`、`drug_classes.json`，PPI package同类资产 | drug_master自称 `kb_distilled_partial`，医院药品编码需hospital master；DB规则集 `39b67e70…`已发布、非stale，含相关词典 | PPI等局部业务资产；不是通用全药目录。`facts.py:170–195`、`asset_loader.py:137`确有消费路径，但不接进通用病历中心做PPI判断 |
| 院内完整药品目录接口/表 | 本轮表结构库存没有独立drug master表；尚未拿到院内目录文件/API及版本治理证据 | **缺口 / 未核实**，不推断绝对不存在，不等待它才能做原型 |

LinearRAG已有词表读取和长词匹配实现：`medical_ner.py:34–57、63–102、105–110`。复用的是数据与普通名称匹配，不能把针对任意文本的NER命中直接当医嘱是药品。

### 6.2 分类顺序

1. **先看列结构/来源用途。** 明确药品代码或类别列优先；本机样例医嘱单无独立药品类别列，只有“医嘱内容”，不能假设存在。
2. **拆出名称、剂量等后，目录/词表全名称或受限别名匹配。** 原药名保留盐型、复方、浓度/剂型。最长命中但有未解释剩余文本时，待判定；如“利多卡因皮试”同时含药和操作，需解析用途，不能整行按操作删除。
3. **明确非药项目用可审阅的类别词表/版式规则。** 检查/检验项目、护理、饮食、会诊和出院指导分类型记入excluded，不静默丢弃；不能只靠“不含注射液”或“含药字”判断。药名与非药规则冲突进入unresolved。
4. **未命中留待判定，不能默认非药。** 27B只可对短的歧义记录提出分类候选，带原文和理由；本期原型不调用它。发布为明确药品须目录或经核对的证据支撑。

名称、别名、药品分类知识作为目录/KB资产，带来源与hash；业务药类（PPI、抗菌药等）由skill结合G节规定的知识资产决定。平台仅做结构解析、资产匹配和质量说明，不写儿童/肾病/某药点评规则。院内药品目录不属于病历本次事实，不能拿目录用法补病历未写的途径/剂量。

## 7. 成组拆分、字段解析与多来源呈现

### 7.1 成组规则

- 支持本机实际粗线 `┓┛`及已有细线 `┐┘┌└`、明确竖线续段；保存原字符。用开组→中间成员→闭组的小状态机扫描**完整文书的物理行顺序**，再分页输出，不能每个40单元工作包独立猜组。
- 同一组每个药各一条；溶媒也是一个药品记录，可标“组内溶媒候选”，不并入另一药的name、不删、不重复计算成一次执行。只有没有新药名且有明确版式连接的剂量/用法续行才附到前药。
- 同时间不成组；缺开/闭符、嵌套、同列不一致、冲突时间、跨文书一律不猜。跨页只在同一文书、版式及续组证据明确时续接，否则 `group_unclosed`，保留全部成员待核对。
- 先读独立剂量/单位/途径/频次/时间列；单格医嘱从原字符范围切字段。支持换行、route-frequency两种顺序和明确的 `术前30min` 等相对用法，不能只扩一个字符类结束。
- 原字段优先；共享用法只有组合语法或合并格明确覆盖整组时才能继承。闭组行出现 `iv drip bid`是否代表全组，须原页/样例版式核对，不把相邻另一药的专用用法自动复制；组内独立值冲突时停止继承。**剂量和单位不在药间继承**，除非本药明确跨行，来源保留。
- 新版p59应输出盐水100ml和头孢噻肟钠1.5g两个成员，共享用法若经版式核对明确则记录来源及继承；p61术前组是另一组，不能和长期bid合并。

### 7.2 麻醉与叙述字段

麻醉优先按“麻前用药/麻醉中用药/事件栏”的明确区域整理，保留给药时间与事件时间的区别。`mg/kg`、`ug/kg·min`、`2%`不强塞到“单次毫克”；同药出现推注和泵入不同串时可以拆两条，但各自必须有独立跨度。曲线估读、空勾选、计划性麻醉用药不当作已给药。

像 `4m g`可产生“4 mg”的显示建议，但在没有原页/字形或可靠单元格证据前不替换原值、不标已确认；`0.0 1`不随意合成0.01，更不把 `mg/mg`猜成 `mg/kg`。复杂错误留null/原串+needs_review，照样参与准确率/字段覆盖评分。

病程记录可能是既往治疗或回顾本次治疗；出院记录可能既回顾住院也列继续用药。只有明确栏目/原句能确定本次、计划、带药；不能仅按文书标题分。

### 7.3 不归并成执行事实

| 来源 | 能证明什么 | 工具如何呈现 |
|---|---|---|
| 长期/临时医嘱 | 开立了什么、起止/用法；执行栏另有语义 | 医嘱分区，一行/组内药一条。执行时间有值也保留原栏，不推出完整给药次数 |
| 麻醉给药栏/事件栏 | 文书记载了麻醉相关给药；时间/剂量以该栏为准 | 麻醉记录分区；不是普通“临时医嘱”，原文或结构不清继续待核对 |
| 病程提及 | 医师叙述的治疗、本次/院前/拟用/否定 | 叙述分区，限定语不可丢；与医嘱相似可链接相关记录，但不删掉或借用字段 |
| 出院带药/继续用药 | 出院建议或带药方案 | 单列出院用药；不自动延长住院医嘱stop_time |
| 费用清单 | 药品曾计费，含数量/金额/规格 | 计费分区；数量不等于剂量、计费不等于执行，退费/负数保留 |
| 同意书/麻醉计划 | 同意/拟用，不能证明执行 | 仅放计划/同意相关证据，不能计入本次明确用药查全率 |

允许按通用名提供“相关记录”导航，但一期不建立同一次用药的自动合并ID、不累计剂量、不以来源多数票裁决冲突。只消除**同一个输入来源被程序重复处理**产生的重复；真实重复行保留。

## 8. 真实数据、金标与回归

### 8.1 固定三份电子PDF，旧版另作诊断回归

| 样例 | 原件及页范围（PDF物理页） | 用途 |
|---|---|---|
| **s4，80页** | `docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf`；医嘱p59–61，麻醉记录p74、麻醉小结p75、PACU p77及目录麻醉文书p78–80；出院p12–13，费用p66–73 | 首个开发样例，就是本机新版。现场原件SHA256 `09438881b3386e925390a7c23ca34123a23cb0641017ce52f1aa6e9ddb7a111b`与该version.file_sha256相同（DB-5）；可复现N2遗漏 |
| **s1，49页** | `docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf`；医嘱p28–30，麻醉p44、小结p45、术后随访p48。其他麻醉相关页用于负例，不当用药记录 | 第二个开发样例，检验不同医嘱组/麻醉事件；页范围由既有逐页金标摘要复核 |
| **s5，43页** | `docs/病历导出/山东省_济南市儿童医院_1212419_20260213.pdf`；医嘱p26–28，出院p14–15；现有候选页摘要没有麻醉记录 | 保留样例，阈值/规则冻结后评分，不逐错调参。原页目录还须Claude复核；确实无麻醉则该来源N/A，不能用零分母当100% |

本机旧95页version的医嘱p62–67、病程/出院/计费作为额外回归：42条粗线符号、同意书与院前分区、重复行和 `术前30min`。**它不是s5**。不因旧版没有“麻醉记录”目录就把麻醉内容检出能力算通过。

s1/s5的原文件均存在，本轮文件hash未在主库version中匹配到；既有M4版本是在隔离开发/测试环境，不能伪造主库绑定。实施时使用这些原件和仓库外归档的固定snapshot/recording，核hash后登记manifest；没有对应原件或录制就报告缺口。**本次不上传、不连接其他库执行、不生成金标。**

上述医嘱/麻醉页是必核的专项页，不能充当全次就诊的全部用药来源。冻结金标前还须按三份原件的全部页面做一次来源筛查，记录其他用药段落、院前/计划/同意等负例及未识别文书；已有逐页候选可辅助定位，不能只沿系统检出的页面定分母。若只能完成专项页，就只验收专项页，整份清单仍标partial。

### 8.2 现有M4用药部分可复用，但不是现成药品金标

已现场读取仓库外 `~/.yxdp2/prp-repo-archive/tree/tasks/patient-record-platform/evaluation/gold-candidates/` 的逐页JSON：

- s1：medication_order候选62条；其中医嘱p28/29/30 =16/27/3，麻醉p44=10。
- s4：75条；医嘱p59/60/61 =5/27/27，麻醉p74=13。
- s5：74条；医嘱p26/27/28 =27/4/11，另有叙述条目。

依据为对应 `p028/p029/p030/p044.json`、`s4/p059/p060/p061/p074.json`、`s5/p026/p027/p028.json`的facts数组及page_summary。它们包含非药医嘱，且没有药品分类、来源角色、组共享字段、完整覆盖的金标，因此只能当**候选起点**；不能直接拿62/75/74作药品召回分母。s4麻醉候选13与系统15也不是自动对错，须看原页逐条判定。

M4-STATUS `:71–84`明确最新r22仍未过、值未完成判定；`:42–46`也记用户抽查未完成。现成候选/旧评分不等于已确认金标。冻结原M4协议不改，新增用药专项标签与评分口径。

### 8.3 两层金标与人员

**解析层（现在，产品可标）：** Codex独立看原PDF图片穷举候选，不看系统答案/OCR来定标准值；可复用旧候选但必须补标签和原页核对。Claude复核全部药品与关键字段、全部非药/歧义分类及冲突，另按固定种子抽查一致项≥10%；用户抽查分组继承、复杂麻醉剂量、漏项和“已确认”的字段。当前方案不代表已开展这轮协作。

每个非空医嘱行都有原行金标，再列药品成员；标明药/非药/不可判定、原值、组、字段来源、来源角色、本次/院前/计划/否定、页/行/区域。文书中没有可辨认用药也要有页面覆盖记录。不可辨认单列，不计正确；被系统标待核对照样计分。

**临床合理性层（Later）：** 临床方确定点评范围、指南适用性、硬判规则及病例标准结论。解析通过不证明“药用得对”，本期不生成禁忌/不合理用药金标，也不冒充临床验收。

### 8.4 阈值与评分口径

- **药品查全率 ≥95%**：已匹配正确来源记录/组内药品成员 ÷ 可辨认药品成员；分样例及医嘱/麻醉/叙述来源报告分子分母。非药行不能抬高召回，billing单列，院前/计划也单列。
- **药品分类精确率 ≥98%**：items中确是该语义分区药品的条数 ÷ items全部条数；unresolved独立报告，不能靠把全表塞进unresolved宣布成功。
- **字段准确率 ≥98%**：参考M4核对原值；另加“应有字段覆盖率 ≥95%”。字段准确率分母含金标有值而工具为空的字段（算错），工具多填也计错；与旧M4“两边都有值才比较”分开报告，避免目前dose/频次全空仍高分。原文确实未写的字段N/A；共享值必须同时核对继承关系和出处。规范化规则冻结，仅允许经确认的空白/大小写等，不改数字、精度和单位意义。
- **硬门槛**：关键药名/剂量/单位/途径/频次/时间/来源角色错误却无提示=0；错误标待核对仍参与准确率，不以提示代替通过。字段出处可定位100%；跨就诊/跨版本/未返回来源引用=0；组成员串药/医嘱冒充执行=0；全部数据行分类或待判定，静默丢行=0。
- 扫描/手写/转录不完整页独立报告，不抬高或压低电子完整页门槛；沿 `transcript_coverage.py` 独立划分。**电子页不因解析失败就排除分母**；分组依据是原件与转录，不看本次工具结果。失败页仍进入整份完整性声明。
- 字段缺口不能用原M4“超schema不计分”规则掩盖本工具需求；该工具声明支持的字段都纳入专项评分。小分母按实数计算：13条麻醉金标漏1条即92.3%，不能四舍五入达标。

参考：M4协议 `:67–87、94–101`；`gold-format.md:29、38–44、52–53`。原M4总验收继续暂停，本期通过只表示用药专项通过。

### 8.5 回归保护与通过顺序

1. 冻结原件hash、页清单、gold版本、ruleset、目录hash、事实快照和转录快照；所有含病历原文/录制产物在 `~/.yxdp2/prp-repo-archive/` 或专项私有目录，仓库仅协议、脚本、必要摘录。
2. 新确定性视图在相同快照跑基线/当前评分，先比分类、拆组和字段；不调用模型，不需要重跑整批M4。
3. 若改动事实层或新增叙述模型任务，再用 `patient_record_facts_replay.py:Recorder :37–63`、`Replay :66–94` / `replay :97–129`，先录后离线重放。录制的是模型调用结果/元信息和请求、提示词hash，**不是模型原始HTTP字节流**；不把这个能力说大。
4. `evaluation/regress_m4.py:62`只接受s1–s3；`:75–78`依赖已移到归档的gold、score_m4.py等资产，当前worktree不能原封不动运行三份电子样例回归。新建小的用药专项脚本支持s1/s4/s5，复用评分/录制原则，显式定位归档；不改旧冻结结果。
5. 请求/提示词变化可能 `REPLAY_MISSING`；`regress_m4.py:25–38`会排除受缺失影响的页维度以做同范围比较。这种排除只用于诊断，**专项验收不允许用排除缺失来过线**；缺失请求重新录制前是未验证。
6. 新增27B路径至少对相关短文书跑两次、取较差结果，检查同输入波动；不启动大基准。纯规则视图同输入输出hash必须相同。
7. 最后重问N2/O1原始问法，再做来源角色、原页定位和版本权限检查。工具专项、真实模型、chat显示、pi/skill分别出结果，不合称“测试通过”。

## 9. chat 清单问题（仅接口方案，依赖①）

- 先增加一个病历问答入口的意图分流：明确“全部用药/用药清单”调用 `patient_record_medication_list`；意图不明确维持现有问答。第一期仅用药，检验清单另立项。
- 返回主清单由服务确定性分页/渲染，不让27B从列表再次挑“重要药”。原文补漏走相同固定版本，按目录/失败范围补读，产出带source_role的补充记录；不能从Source QA一句总结倒写成结构化已执行事实。
- 用药理由、病情经过仍走现有 `patient_record_sourceqa_service`，问题混合时“主清单 + 叙述补充”分开，出处和完整性各自说明。只允许同一版本的新增原文证据，不能借KB判断污染病历事实问答。
- 引用保留现有源注册/返回流程；分页未取完、原文补读预算耗尽、无法解析明确显示partial，不能只写“核验通过”。结构化清单缺分类数据时不静默降成号称完整的检索答案。
- 前置依赖：工具专项过线、固定generation与来源定位合同、清单可分页输出/引用表示。预计接触 `patient_record_qa_store.py`、`patient_record_qa_contract.py`、`patient_record_qa_presentation.py` / `patient_record_sourceqa_service.py` 的入口适配；具体函数在实施前再定，不重写整个问答链路。

## 10. skill 接线：按创建协议查库存，先验证再定主轨

本节是接线提案，不创建skill、不调用dry-run或publish。已执行协议步骤1–4的需求整理、主轨核查、库存检查和方案；步骤5因本任务只出文档而不执行。没有可证实的一次就诊skill主轨前，停在验证关口，不自创 `encounter_runtime`。

### 10.1 需求理解

- 任务类型：结合病例事实和指南做单次就诊用药点评。
- 输入：宿主确认的一次就诊固定版本，关注范围可选；不是再传PDF重解析。
- 输出：用药清单、质量与缺口、按方法产生且带病例/知识双来源的点评。
- 正确性：解析层按第8节；临床合理性待临床方，不阻塞工具，但阻止宣称临床验收完成。
- 硬判范围：本轮 **N/A：仅设计事实工具，无已批准的临床硬判规则**；未来skill哪些情况可判不合理尚未确定。非硬判可输出证据和待核实问题；不能把模型看法冒充确定性规则结果。
- 证据：病例字段来自本次实际返回记录；指南结论来自skill绑定知识/已发布规则资产。不能用计费证明执行。

### 10.2 平台路由与现场事实

| 能力 | 已存在什么（owner/调用点） | 对本场景的状态 |
|---|---|---|
| chat固定就诊版本 | `patient_record_chat.py:binding :21–34、bind :37–68、start_context :113–140`；`api/v1/chat.py:1299–1306`创建patient_record并强制legacy | **复用底层权限/版本逻辑**；这不是pi或skill已支持encounter输入的证明。bind拒绝default_skill混用（`:39–40`） |
| 四个查阅工具 | `patient_record_tools.py:_EXECUTORS :259–260、execute_tool :263–272`，概况/分类列表/搜索/原文 | Python代码存在；公共入口要求chat session+binding，内部还会写QA context/来源回执；**扩展skill运行绑定缺口**，不可当无需改造的通用只读HTTP函数 |
| 病历问答 | `patient_record_qa_store.py:155–161`调用source QA；`sourceqa_service.py:175–179`调用共享执行器；代测4个点对点题正确 | 服务和真实运行证据存在，但仍依赖病历chat上下文；pi/skill调用同服务的授权适配 **未核实/接线缺口** |
| 用药清单 | 现有分类列表枚举89/228，并不分类药品或报告清单级完整性；version读API `api/v1/patient_records.py:755–767`支持facts分页读取 | **新建共享整理视图+工具适配**；这是①，不能宣称已有独立清单API或已注册pi工具 |
| Node pi调用Python工具 | `agent_default_tool_spec_service.py:_catalog_schemas :401–412`投影工具；`agent_default_tool_executor_service.py:_dispatch :471–484`调用Python现有tool set；`agent-runtime/src/providers/yxdp-python-tool-gateway.ts`承接ToolSpecs/receipt | **可复用网关/授权/回执**。现有catalog是task/sandbox/artifact/orchestration/network/search_skill_kb，未见病历工具投影；不能说四工具已经在pi可用 |
| pi调用skill | `tool_runtime/orchestration_tools.py:_run_skill_schema :1049–1123`已有run_skill；`:1978–2007`真正调用Python `general_task_service.run_skill_sync`；后者deep_agent分支 `:1823–1824` / `_execute_deep_agent :4690以后`仍是Python执行 | **已存在pi父调度→Python子skill**；不能说pi原生执行SKILL脚本已验证。两者必须在0-②分开验证 |
| “一次就诊”输入声明 | RuntimeAdapter allowlist `schemas/skills.py:61–74`含现有prompt/tool_runtime/clinical等，没有pi adapter；run_skill.content_source只有request/previous_answer/current_evidence/artifact | **结构化encounter绑定传递/launch输入校验缺口**；input_schema可存JSON不等于运行时消费。需扩展现有宿主绑定及输入校验，名称待确认，不靠把ID写在prompt模拟权限 |
| KB与沙箱 | 上述catalog已有sandbox及search_skill_kb；已发布/可检索KB共28份，部分临床指南，DB-4 | **复用，但病历与指南双范围同时授权、来源回执互通尚未验证**；不把任何KB的全部文档自动开放给skill |
| 病历来源门禁 | `patient_record_qa_evidence.py:valid_subset :24–41、register :84–97、validate_citation :113–119、mark_returned :123以后`验证固定范围、实际返回和citation_eligible；分类摘录默认不可引用，需原文交付 | 机制存在，**skill/pi消费这些病例来源回执未接通证据**；不能用pi ToolReceipt或CompletionReceipt替代病例逐字段校验 |
| 现有临床证据机制 | `graph/nodes/bind_evidence.py:24、74`调用 `rule_gate.py:check_evidence_integrity :97以后`；与tool-runtime的文本/token证据机制不同 | 不能因为clinical_case有门禁就说pi报告安全。本期不迁移所有证据系统；只设计病例回执适配，验证各自失败语义 |
| 发布门与结果surface | 用药method registry `skill_normalizer/registry.py:99–119`为after_dryrun；`publish_gate.py:515–530`核已批准dryrun及method断言；`launch_contract_service.py:infer_launch_contract :927以后`、validate `:389以后`负责surface/完成合同 | 旧门只证明现有方法轨，不证明新encounter接入；新输入的真实病历试跑、病例引用门尚待接通。先复用既有结果surface，不新建点评工作台 |

环境能力：本轮用主库验证库存、用代码验证调用点，没有登录管理API、也没有调用pi或模型。API flag是否开启、pi服务此刻可用、当前工具描述是否实际投影、skill沙箱能否跑通均 **未核实**。这是协议允许的代码/库存核查，不是运行通过证明。

### 10.3 库存与复用结论

- **产品/method**：`product_registry_v1.py:32–48`已有单病例PDF用药点评，clinical_case；`:50–70`医嘱安全检查为pilot。它们是旧PDF轨，不是一次就诊输入。扩展共用工具，**不把本场景悄悄塞进临床专用旧轨**。
- **DB skill**：现场有已发布“全量用药分析（样板）” `62330324-5e80-4abc-8e6e-adba1f8d679b`、住院药历等；样板binding指向 `seed-case-platform-reference-kb`。这些名称只能证明库存；没有验证它们真实接入病历中心，先不直接复用为正式点评。BMI计算 `f5f3bcc8…`有已发布版本，但脚本/现代完成合同未核实，不能直接定为0-②样本。
- **package**：仓库6个clinical包，含 `medication_order_safety_v0`、PPI及Chart-QC；DB30个package，包含general bundles。医嘱安全包仅作输入/证据/报告参考，不迁移其临床规则或PPI分类进病历平台。
- **template**：现场 `storage/skill-templates/`有 `medication-table-file-check-spike-v1`、`search-kb-evidence-token-demo-v1`等8个，`backend/app/data/skill_templates/`有yibao_appeal。目录存在已核实；哪个能做pi脚本小验证须再核脚本、沙箱策略、完成合同及可运行版本，不以模板名称代替检查。
- **capability catalog**：`skill_normalizer/capability_catalog.py:124–178`有加载方法、扩展事实、预检索和bind_evidence等pipeline块；它不等于决策F中包含encounter输入的统一创建能力目录。只补本场景需要的能力声明；不先重建全平台目录。
- **知识/规则**：DB7个rule collection、102条rule asset；PPI正式集合已发布，但不代表已有全药点评规则。消费时按**每条rule.status=published**、非过期和来源权限过滤，不能只看collection发布。临床硬判方法和全药指南组合仍需选定。

**结论：** 复用Python病历服务、pi网关、沙箱/KB及来源校验；扩展一次就诊运行绑定；新建共享用药视图。暂不创建正式点评skill，不新造运行引擎/平台协议。优先小验证pi父调度+现有Python子skill；若要“skill自身由pi执行”，必须把0-②原生路径作为单独关口，现状不足以定案。

### 10.4 接线提案与阶段0-②验证

最终希望运行形态为：宿主确认就诊版本 → 为本run绑定病历权限和冻结输入 → 通过Python网关暴露 `patient_record_medication_list`与现有病历问答服务 → skill读清单、按需查叙述、查绑定指南 → 输出有病例和知识出处的点评。**这条encounter接线目前未实现**；拟复用既有宿主授权和ToolSpec扩展，不让pi自查SQL、不让skill自行逐页翻全文。

0-②拆两段，以免工具质量和引擎问题混在一起：

1. **原协议引擎验证**：选一个现场可运行、含沙箱脚本、有宿主可验证完成合同的现有general skill，同输入分别Python和pi路径运行。验证精确skill版本/脚本hash、沙箱文件访问、工具调用及返回、模型路由、输出完成合同、失败/超时处理。若pi只是run_skill调用Python，结果必须标“父调度验证”，不能据此宣布原生迁移成功。
2. **本场景接线验证（依赖①②）**：固定一份s4，同一run取得全部清单分页，再问一个有客观原句的用药背景问题，检索一份绑定指南。验证encounter绑定传到每工具、qwen3.8-27b用于所有病历任务、换版本/作废/权限改变被拒绝、未返回来源不能引用、病例与KB来源可区分、部分清单不产出“无不合理用药”等硬判。越权/错版本等失败注入在隔离测试或mock夹具中，不作废主库测试病历。

阶段0-②规模限定一个现有脚本skill、一个真实就诊、少量正反例，无全迁移/大基准。现在没有查实适合“原生pi+encounter”的完整主轨，正式skill实现停在此门；若验证暴露大改runtime需求，先解释范围/成本再另行批准。

需按协议最终补齐：选定主轨后的专项harness指南、skill/package具体版本与脚本、launch/completion合同、运行时病例回执适配和publish真实试跑。**请确认本节接线边界及0-②路线后再实施。** 依据 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:25–27、64–75`：“最后必须明确询问用户是否确认；未确认前不得进入实现。”本次文档工作已完成，这一确认仅约束后续skill接线。

## 11. 分步计划：Now / Later / Not needed

以下文件均为**后续批准后**的拟改范围，新文件标“拟新增”；不是本次改动清单。预计规模为工程估算，不含等待人工核对，不承诺未知runtime接线能按固定天数完成。

| 阶段 | 最小交付与范围（文件级） | 验证与停止条件 | 风险 / 预计规模 |
|---|---|---|---|
| **Now-1：1–2天离线原型** | 拟新增 `backend/app/services/patient_record_medication_projection.py` 纯函数：读取固定快照、分类三分、单格尾缀、`┓┛`分组、原值/字段出处；拟新增 `backend/tests/unit/test_patient_record_medication_projection.py`；专项金标协议及 `evaluation/medication/score_medication.py`（拟新增）。暂不接API、不改schema/原facts、不重抽、不写DB | 先冻结s4 p59–61原页金标，再用同一版规则查本机旧p62–67实际42条粗线记录；金标与快照在仓库外。报告药品召回/分类/字段覆盖、各行决定；s4医嘱层达到95/98，组成员串药0、静默丢行0；旧版差异逐条报告，不宣称三份最终过线 | 有限医嘱模板，不含麻醉完整性；约200–400行计算代码+评分/真实夹具测试，3–5个代码/协议文件。若目录或组继承无法证明则留待判定，不为凑线乱补 |
| **Now-2：工具①完整交付** | 扩展projection；拟新增 `patient_record_medication_contract.py`；拟新增小的 `patient_record_medication_service.py`整合facts/转录/coverage；扩展 `patient_record_tools.py`、`patient_record_qa_contract.py`，在 `api/v1/patient_records.py`按现有version权限入口增加薄清单读接口（提案）；定点新增对应unit/contract测试；不改八维生产抽取 | 三份s1/s4/s5全专项页及全文来源筛查，麻醉/叙述及billing分区；原页金标、阈值、分页/固定generation/权限/原文实际交付与可引用回执/缺口说明全部通过，未通过即partial且不进入可靠工具结论 | 麻醉格子和叙述现有缺口可能无法靠规则解决；约4–7天，6–9个服务/合同/API/测试文件。若需模型补抽另交具体失败证据和估算 |
| **Now-3：chat②** | 第9节列出的病历问答入口/表示文件；拟新增清单意图/渲染/补漏回归测试；需要显示超现有合同的结构化分页时再小改对应renderer，实施前列明frontend文件 | N2/O1原问法均含已知漏项；没有source-role越界；主清单无模型删行，部分范围标注准确；点对点问题回归 | 约1–2天，3–5个owner/测试文件；不触碰全局Source QA排序或检验清单 |
| **门后③：0-②及skill** | 先提交独立小验证说明及精确目标skill版本；拟新增专项spike脚本/报告。若暴露病历工具，拟扩 `agent_default_tool_spec_service.py`、`agent_default_tool_executor_service.py` / gateway注册，宿主绑定owner、`orchestration_tools.py`输入合同及必要launch校验；Node只在现有gateway不足时改，具体文件依验证结果冻结 | 先证明父调度与原生pi的区别；第10.4节完成合同、真实就诊、病例/KB证据、反例均过；再经用户确认创建skill、真实病历dry-run后发布 | 小验证约1–2天；正式接线规模**未核实**，至少涉及运行输入、权限、回执。不得把它藏进前两步或承诺无改动即接通 |

**Later：** 临床合理性金标及正式硬判范围；院内药品主目录（有真实资产后再接）；HIS执行ID及跨来源事件关联；确有用药漏项的局部27B补抽；扫描/手写识别提升；批量workflow；通用能力目录全面改造。延后这些仍可先交付可追溯、有边界的电子病历用药工具，但不能宣称已完成临床验收或真实给药对账。

**Not needed：** 新数据库/向量索引/后台服务；全量八维重跑；按药名自动去重/累计给药量；在平台写PPI或专科规则；更换病历模型/全局模型策略；重写全部证据机制；为本场景建设新工作台；批量点评/HIS回写。现有证据没有证明这些能提高当前目标指标。

每步若连续三次改动不改善目标指标，停止调规则，回到原页与失败位置重新诊断。实施、提交、部署另行授权；本文不授权任何一项。

## 12. 只需拍板的结构性决定

1. **清单建在哪里？** A：现有事实之上的可重算整理视图；B：改第三层抽取并重跑。**推荐A**，当前缺口主要是结构解析/分类，保留原事实和M4合同，先减少模型负担。
2. **“全部用药”默认算哪些来源？** A：一个工具按医嘱、麻醉、病程/出院、计费分区，院前/计划/同意单独显示；B：仅医嘱，其他全交问答。**推荐A**，N2的真实漏项含麻醉，只有医嘱会继续漏；它仍不表示全部实际执行。患者真实给药次数对账留到有执行记录时。
3. **目录暂用什么？** A：已有药名/别名资产作带版本的辅助，未知不删、送待判定；B：必须先拿医院全药目录才能开始。**推荐A**，本机资产已存在，目录未覆盖不会冒充非药；以后有院内目录优先替换数据，不改工具结构。
4. **pi小验证先验证到哪？** A：先验证已有pi父调度→Python脚本skill，同时明确检查原生pi执行缺口；B：直接把原生pi skill执行及encounter接线作为开工前提。**推荐A作为第一段，但不能替代E节原生验证**；再过一次就诊接线关口，决定最终主轨。若要求本期一步迁移到原生pi，需另批runtime范围与预算。

95/98阈值、三份样例、人工分工为验收建议，确认专项协议时冻结；临床硬判范围仍待临床方，与本轮工具结构决定分开。是否确认以上推荐及第10节接线方案？未确认前不进入生产实现。

## 附录：只读证据复现索引

引用行号均为当前工作树文件。`DB-1`至`DB-5`为本轮直接主库查询摘要，不是Claude摘要。运行下面查询前必须在连接层设 `default_transaction_read_only=on`，先SHOW确认；不要通过应用启动/初始化函数取连接。这里不写连接凭据。

```sql
SHOW default_transaction_read_only;
-- DB-1：只看当前发布批次，不能把多代事实累加。
WITH selected AS (
 SELECT v.version_id, g.generation_id, g.ruleset, g.model_name, g.status
 FROM encounter_versions v
 JOIN encounter_fact_generations g ON g.generation_id=v.current_fact_generation_id
 WHERE v.version_id IN (
 '3ee31eea-2c07-4795-ab39-1b12b2ecb8c2',
 'f9a81953-1c07-4de8-bbce-78ae9feaecd8')
)
SELECT s.version_id,s.generation_id,s.ruleset,s.model_name,s.status,
       f.dimension,f.quality,count(*)
FROM selected s JOIN encounter_facts f USING(generation_id)
GROUP BY 1,2,3,4,5,6,7 ORDER BY 1,6,7;
-- DB-2：限定必要页，payload只用于现场复核，不把全病历输出进仓库。
SELECT s.page_no,s.row_no,f.quality,
       f.payload_json::jsonb->'fields' AS fields,
       f.payload_json::jsonb->>'combination_group' AS combination_group
FROM encounter_versions v
JOIN encounter_facts f ON f.generation_id=v.current_fact_generation_id
JOIN encounter_fact_sources s USING(generation_id,occurrence_id)
WHERE v.version_id='3ee31eea-2c07-4795-ab39-1b12b2ecb8c2'
  AND f.dimension='medication_order' AND s.source_index=0
  AND s.page_no IN (59,61,74)
ORDER BY s.page_no,s.row_no;
-- DB-3：JSON按需解码maps、工作项kind/header/原子method/质量/结果；
-- 不直接打印snapshot、coverage.units或完整result，避免整份病历落入日志。
SELECT g.generation_id,g.state_json::jsonb->'maps' AS maps
FROM encounter_versions v JOIN encounter_fact_generations g
 ON g.generation_id=v.current_fact_generation_id
WHERE v.version_id IN ('3ee31eea-2c07-4795-ab39-1b12b2ecb8c2',
 'f9a81953-1c07-4de8-bbce-78ae9feaecd8');
-- DB-4：资产存在/已索引与全目录可用是两个结论。
SELECT doc_id,doc_title,index_status,is_searchable
FROM kb_documents WHERE doc_id='3c202a3d-2ba6-4c43-87c2-fe84110ae803';
SELECT count(*),count(*) FILTER(WHERE is_citable),
       count(*) FILTER(WHERE is_searchable),min(page_no),max(page_no)
FROM retrieval_chunks WHERE doc_id='3c202a3d-2ba6-4c43-87c2-fe84110ae803';
SELECT collection_id,collection_name,status,stale
FROM rule_collections;
SELECT collection_id,status,count(*) FROM rule_assets GROUP BY 1,2;
-- DB-5：用本地原件SHA256与version绑定，不以相似文件名认定同一版。
SELECT version_id,file_sha256 FROM encounter_versions
WHERE version_id='3ee31eea-2c07-4795-ab39-1b12b2ecb8c2';
```

后续验证命令属于计划，本文没有运行专项评分、replay、真实模型、chat或pi测试。最终接受只能以第1节原始目标和分层证据判断，不能以“服务返回成功”代替。
