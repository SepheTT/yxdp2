不能只改技能正文：运行层已有“只选基础医嘱”的声明能力，但创建页现在把基础医嘱和每日展开记录绑在一起，最短办法是给现有“记录类别”增加一个基础医嘱选项。
本机该技能用过的 35 份病历中，找不到基础行的展开记录是 0 份、0 行；另有 296 行能对应多条基础行，均不在当前 PPI 对象名称范围内，不合并、不补造基础医嘱。
第二轮须先确认这个创建页可见的小改，再补来源选项、从原技能草稿生成新版本、用两份指定病历试跑核对，最后验收发布并核对批量入口跟随；本轮以上动作均未执行。

# 范围、完成条件与现场

- 工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppibase`，分支 `feat/ppi-base-order-unit`，HEAD / 本地 `origin/main` 基线 `2f153de73e332aa508803062ec47e2f40a3fc5b5`。起始只有本任务目录未跟踪，其中已有 REPORT.md；未修改它。
- 数据快照：**2026-11-12 22:47:32 +08:00**，同一只读、可重复读事务；该技能 **120 次运行，不限成功状态**，全部能取回病历引用，共 **35 encounter / 35 version / 35 来源病历**。调研期间其他会话新增运行，早期查询为 116/118 次；本文统一用最后这份 120 次快照，病历集合未变。
- 目标：同一冻结病历中，当前精确名称范围内的每条 MEDICATION 各出四方面结论；V_MEDICATION 全部保留为背景，独立结论数为零。不是按药名、正文或疗程去重。
- 完成条件：指定小例 4 对象/16 项→1 对象/4 项；大例 19/76→5/20；所有选中的基础明细完整覆盖，临时医嘱保留，背景原文与出处可核对，批量新运行绑定新单份版本。内容正确性、自动结论率与 token 单独报告，不把数量减少当准确率提高。
- 非目标：改变四方面临床标准、药名同义词、模型/容量/并发政策、证据门、结果页、回答编号规则、数据导入、全平台去重或孤儿补偿机制。硬判范围沿用原技能四方面；平台只确定来源与覆盖，不作临床判断。新临床阈值、新规则资产、新 runtime / package / template 均为 N/A：本轮改的是既有技能的对象来源。
- 已读 [创建协议](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md)、[能力来源索引](../../docs/skill-authoring/SKILL_CAPABILITY_SOURCES.md)、开发指南及 [排查报告“问题一”](REPORT.md)。协议第 1–4 步的事实和接线如下；第 5 步实现留给确认后的第二轮。

# 一、现版本到底冻结了什么

技能 `d4898708-9617-402f-8d56-159197c6c4ce`，发布版本 `08357c6f-e9ef-4354-abc0-7ccac21f484d`，当前 skills 名称“住院PPI用药点评”。SELECT 取得的原声明在 [ppi-current-declaration.safe.json](ppi-current-declaration.safe.json)，完整合同在 [ppi-result-contract.safe.json](ppi-result-contract.safe.json)，完整技能配置及版本元数据在 [ppi-current-version.safe.json](ppi-current-version.safe.json)。它们是库快照，不是根据报告还原的内容。

| 位置 | 现值 |
| --- | --- |
| `output_schema_json.result_contract` | `check_items/v1`，`object_collection=record_source_rows` |
| `source_rows.selections[0].data_types` | `[MEDICATION, V_MEDICATION]` |
| 名称与筛选 | `name_field=drug_name`；`exact_names.confirmed=true`，18 个精确原名，`aliases={}`，`field_value_sets={}`；全部原名及 locator 在声明快照，不扩展同义名 |
| 名称声明出处 | `references/authoring-rules.md`，字符 `[3768,4006)`，hash `13d25e1c…67af62b9` |
| 四方面 | 适应证、剂量频次、静脉转口服、疗程；原 check_id 一并保留 |
| `background_selection` | `schema_version=background-selection/v1`，`mode=all`，覆盖全部四个 check_id |
| 背景集合 1 | `background_1a7b2da50afd651f727d81aa`，`data_types=[CASE_INFO]` |
| 背景集合 2 | `background_b7acf383f82e241d280d0dba`，`data_types=[MEDICATION,V_MEDICATION]` |
| 两集合共有字段 | `record_source=source_rows`，`unresolved_policy=retain_as_unknown`，`member_identity_fields=[detail_id]`，`association_fields=[detail_id]`；没有名称限制 |
| 背景候选引用 | 正是以上两个 source_set id；不是额外的另一套数据 |

作者正文完整保存为 [ppi-author-body.md](ppi-author-body.md)，与版本 `shared_instructions` 一致。关键原话：

- 第 9–10 行 / 第 71–72 行：“本次住院中选定名称的每条PPI用药记录，包括出院带药。”“每条原始用药记录独立给结果；其他用药和病案摘要作背景。”
- 第 14–15 行 / 第 75–76 行：“用药原行证明实际用药与时间；病程和诊断用来找适应证、进食/鼻饲与改静脉理由，肯定、否定和更正都要保留；其他用药（抗血小板、抗凝、NSAIDs、激素）只作背景。”“概括性病程可以提示适应证，但不能单独证明已实施用药。”该段也冻结在 `background_selection.author_requirement`。
- 第 28 行 / 第 89 行：“相关记录合在一起判断；结合同一病历其他记录理解背景，每条用药仍独立给结果。”
- 第 68 行是编译器附加的“每条原始记录分别判断；同名多条记录分别检查。”它不是对象合并规则。
- 第 44–54 行含四方面完整判断标准；本任务不改这些标准。尤其“临时”不自动等于“真正单次”。

来源草稿 `543d6f8e-e327-4bd7-9b4b-967a8537d5a2`，revision=19，state=applied；checkpoint `b99aeb9d-e1ec-4140-9551-559f31e44425`。其 bridge 为 `target.source_id=drug_name`、`mode=exact_names`、11 个样例版本、`background_source_ids=[CASE_INFO,drug_name]`、`background_mode=all`。C2/C4/C8 的原作者字段和确认在 [ppi-form.safe.json](ppi-form.safe.json)。草稿名称仍带“参照口径·准确率验证 v2”后缀，第二轮须使用现 skills 名称，避免生成时把名称改回旧实验名。

# 二、现有能力、缺口与最短路径

## 现场库存与主轨

实际主轨是 `deep_agent / tool_runtime_v1 → per_check_packet/v2 → record_source_rows → check_items/v1`，不是旧 PDF 用药投影，也不是 checker。dispatch/冻结依据：`authoring_runtime_bridge.py:293–307`、`per_check_packet_service.py`、`packet_v2_contract.py`。当前路由 owner 只读查询返回 `qwen3.6-35b-a3b`，本轮没有更换配置或调用模型。

通过实时 owner `build_runtime_capability_catalog()`、`load_capabilities()` 和 SELECT 查库存，结果在 [ppi-live-inventory.safe.json](ppi-live-inventory.safe.json)：

- 目录 revision `a39db727…61a15bcf`；`input.record_source_rows`、`guarantee.per_check_packet`、`material.record.background_source_rows` 当前 available=true，但成熟度仍标 **trial**，不宣称全平台已正式验收。
- 创建来源当前仅有病案摘要、检验项目、用药记录、治疗记录。用药类别类型是 MEDICATION+V_MEDICATION；治疗类别同样是 TREATMENT+V_TREATMENT。`patient_record_snapshots.py:282–310` 是 owner。
- 复用现技能及其原创建草稿；复用既有 `record.original_pages`、四个病程栏目、逐项合同、试跑/事实核对/发布链。模板注册见 `material_blocks/templates.py:1–90`，不把旧模板默认值覆盖到本技能。
- 该版本关联 package `13e328b3-f686-4331-840c-0ea22eb8a74f`，`pack_format=prompt_bundle`、`import_status=staged`，没有 materialized skill/version；它不是本次重导入或新建技能的理由。
- 当前启用的参考绑定只有 `d11fb7ad-f11f-446b-a295-f939817dfc5d` / file `0c54cee6-2ead-48c3-973a-081b9eb6f63c`：《质子泵抑制剂临床应用指导原则(2020年版).pdf》。四方面已有 `confirmed_scope`，复用原精确身份和范围，不重新语义选材。
- 规则资产表当前 102 条均 published；本版本的实际消费是上述资料及冻结 local_rules，并未据库存总数推断绑定了这些规则。本次不新建或接入规则资产。

## 能否表达

| 问题 | 现场结论与依据 |
| --- | --- |
| 运行合同能只选择 MEDICATION 吗 | 能。`packet_fact_preparation.py:42–67` 的 RowSelection/SourceRows 允许精确 data_types；`patient_record_snapshots.py:801–869` 只为所选类型建对象，其他类型仍在 all_rows |
| 正文写“每日行不作答”能减少分母吗 | 不能。覆盖先按声明枚举；正文不能取消这些 object×check，强行少答会留下未完成项 |
| 创建草稿现在能细选类型吗 | 不能。`BridgeTarget`（`schemas/authoring_form.py:309–315`）只有 source_id/mode/exact_names/sample_version_ids，extra=forbid；没有 data_types 或 field_value_sets。`compile_bridge():207` 全量复制所选类别的 data_types |
| 现成创建接口能绕开这个捆绑吗 | 本次正规链的 GET/PUT bridge、candidates、preview 都按 source_id 取同一来源描述（`api/v1/general_authoring.py:110–141`，bridge owner `:352–415,649–698`），不能请求类型子集。通用 SkillDraftSpec/结果合同 schema 可承载精确声明，不等于该草稿有可操作的子集接口；未证明其他入口能保留这份创建确认链，故不选旁路 |
| V_MEDICATION 能只作背景吗 | 能，而且当前已经在背景内。SourceSet 支持 data_types、可选 name_field/exact_names_ref/field_value_sets 及明确关联字段（`packet_fact_preparation.py:69–81,295`）；背景只备料，不改结果分母 |
| 背景选择有哪些方式 | `BackgroundSelection` 支持 all / author_relevant、candidate_source_set_refs、check_ids、作者 facts/limit/overview 及出处（`packet_material_selection.py:22–45`）。all 不做语义挑选；author_relevant 会走额外准备阶段。本次保留 all |
| 展开行是否会真的送到判断页 | `packet_v2_input.py:73–91` → `packet_v2_required_sources.py:9–48` 联集所声明背景与本对象原行，之后 read_source_rows；背景原文交付有 `validate_delivery():60`。不是只把集合名写进声明就算接通 |
| 引用角色是什么 | 当前版本输入投影 packet-input/v2、宿主角色规则 host-evidence-role/v1：本对象原行为 object_original；展开行及其他对象行作 background，资料作 reference_original；见 `packet_v2_input.py` 与 `tasks/b2-64k/REPORT-N15.md:9–13`。保持现分层核对，不能把每日展开当作实际给药凭据 |

## 选定路径：补一个来源选项，复用全部现成界面和接口

**需要平台小改，但不需要新增筛选字段、对象合并算法或执行轨。** 在现有来源说明与 `authoring_bridge_sources()` 输出中，增加来源：

    id: MEDICATION
    label: 基础用药医嘱（长期、临时）
    data_types: [MEDICATION]
    name_field: drug_name
    object_unit: source_row
    unit_label: 原始记录
    target_supported: true

现有 `drug_name / 用药记录 / [MEDICATION,V_MEDICATION]` 必须保留：它仍是本次需要的“全部用药背景”，也承载其他作者已确认的整体类别，未被基础行类别取代。

最小生产改动限两处：

1. `backend/app/assets/record_source_description.json`：在现有来源标签元数据里登记 MEDICATION 的普通用户名称；类型含义依据现有 entries:140、:240 和 attach_daily_rows，不按 PPI 业务推断。
2. `backend/app/services/patient_record_snapshots.py:282`：在原聚合类别之外，按**已核准的精确类型标签**投影额外单类型来源描述。投影只读取来源元数据和既有字段，不写 skill_id、药名、PPI、LONGTERM_ONLY 等业务分支；验证类型确属现有 structured_row 条目、name_field 和来源身份来自原目录。无需给未声明标签的全部类型铺开新选项。

现有创建页 `BridgeGeneratePanel.tsx:66` 已能渲染任意来源类别；schema 和 `source_map()` 已能接收上述结构；选 MEDICATION 后，编译、样例名称、预览和运行天然使用这个单类型集合。**不新增 BridgeTarget.data_types，不改前端组件，不改编译器固定逐行语义，不拆旧背景类别。** 本轮尚未实施此投影；“可复用”有 owner 依据，“新选项可从界面走通”留待第二轮验收。

来源目录变化会改变 capabilities_hash（`authoring_runtime_bridge.py:58,113,819`），正在编辑的旧确认可能要重新核对；不得批量改写确认或把旧 hash 伪装为新目录。已生成/已发布版本按自身冻结声明读取，须回归旧版重开和原结果回读。若新增一个来源选项竟迫使改动运行器或迁移全部版本，停下交 Claude 复核，不继续扩大。

### 三类对象检验（R16/R17）

| 对象 | 对这项改动的检验 | 边界 |
| --- | --- | --- |
| 用药 | 用真实 MEDICATION 精确来源作对象，混合用药类别作背景；临时和长期均在 MEDICATION 内 | 不分类药物、不合并方案、不确定是否合理 |
| 医保／收费 | 本机这份 HIS 来源目录**没有收费来源条目**，不能宣称已接通病历收费检查。现有表格入口不经过本来源目录，必须验证其合同不变；来源投影的通用函数用非用药的结构元数据 fixture 验证无药学依赖 | 不虚构收费 data_type、不得借此新增收费适配器或业务筛选规则；真实病历收费接线仍是另一个缺口 |
| 检查检验 | 真实 LAB_ITEM 来源、其名称筛选/样例/对象数及背景仍不变；TREATMENT/V_TREATMENT 现有聚合类别也不拆 | 不因本次改动给检验或治疗技能默认改变分母 |

这是把来源范围交给作者选的结构能力，不是由平台决定业务应检查什么。三个对象领域不需要为本任务各跑模型或铺新技能。

# 三、孤儿行与临时医嘱

脚本 [inspect_ppi_base_order.py](inspect_ppi_base_order.py) 直接调用 `patient_record_his_mapping.attach_daily_rows():73–112`，未重写关联规则。先 `load_snapshot()` 校验 original、normalized、manifest 与落库原文单元，再对全部 MEDICATION/V_MEDICATION 调用纯函数；另外 SELECT 当前来源表、用现有 normalize_payload 重建核对，**35/35 份当前明细与冻结快照一致**。没有关联逻辑报错或无法读取的病历。

该函数先用显式 order_id 找基础明细；没有 order_id 时，用药名、剂量、途径、频次、起止日期的**完整原值签名**关联长期基础行，并核正文绑定。一条匹配为 attached、多条为 ambiguous、零匹配为 orphan；字段或模板问题另列 unsupported。签名只用于关联，不能当去重键。

| 范围（每病历版本只计一次） | 病历数 | MEDICATION 行 | V_MEDICATION 行 | 唯一关联 | 多基础行歧义 | orphan / unsupported | 当前精确 PPI：基础 / 展开 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 该技能全部用过病历 | 35 | 4,145 | 2,982 | 2,686 | 296 | 0 / 0 | 108 / 127 |
| 指定批量 47d24f99 的子集 | 13 | 937 | 391 | 193 | 198 | 0 / 0 | 34 / 28 |

严格按“没有对应基础行”统计：两范围都是 **0 份、0 行**；即便把 unsupported 且没有 matches 的情况也算待查，本次仍为零。当前选定 PPI 的 127 条展开行全部唯一关联。完整逐病历统计与非唯一关联行在 [ppi-orphans.safe.json](ppi-orphans.safe.json)，运行范围在 [ppi-run-index.safe.json](ppi-run-index.safe.json)。

没有孤儿行，不能提供一个虚构的孤儿样例。区别示例：病历 encounter `45228728-a980-46ae-bf45-ed7eac845b55` / version `194818a4-a220-423c-be99-1d23fc273a3c`，展开 detail `QDKhL9BhOE` 是氯化钾注射液，现有函数给两个基础 detail `3yq87K4bie`、`Xch9ufTKKf`，status=ambiguous，非 PPI。这样的歧义涉及全范围 6 份/296 行，批量内 3 份/198 行；基础对象仍分别保留，不选择其中一条、不合并、不丢背景。

**漏检判断**：在这 35 份、当前精确名称范围内，按基础医嘱不漏掉只在展开记录出现的 PPI，因为没有这种行；这不证明未来所有导入都不会有孤儿。第二轮生成前重查同一范围及新验收病例。若发现新的 PPI 孤儿，停在发布前报告，不能默默排除、按药名补关联、由模型补一条基础医嘱或悄悄改成“孤儿也独立作答”。选择修正来源补基础行，或允许孤儿独立给结论，会改变数据或对象口径，届时要用户定；**本次无须为零孤儿另定政策或新增门禁**。

**临时医嘱照常检查**：MEDICATION 的合法来源包括 LONGTERM_ORDER 和 TEMPORARY_ORDER（来源说明:140–148；`map_order():44–59`）。新选项只限制 data_type，不限制 data_source。35 份里被当前名称选中的基础医嘱为长期 27 行、临时 **81 行**。大例含临时 1 条+长期 4 条，不能误改成只保留长期；也不能把同日同内容的两条 MEDICATION 合并。

# 四、批量入口是固定版本，靠发布钩子跟随

批量技能 `b07cb1f2-2607-44f8-833e-7ccecc707034`，现发布版本 `c1ef9557-b019-4000-a449-ddae9ef5fa3a`。其 iteration 子节点 `check_record.config.skill_version_id` 与 `frozen_dependencies.skills.check_record.skill_version_id` 都精确固定 `08357c6f-e9ef-4354-abc0-7ccac21f484d`，不是每次运行时查“最新”。库快照见 [ppi-batch-versions.safe.json](ppi-batch-versions.safe.json)。

正规 `POST /skills/{id}/publish` 提交单份发布后，`api/v1/skills.py:3432–3450` 调 `_try_record_batch_draft()`；`authoring_record_batch_service.py:118–167,176–194` 对原生成壳派生新版本并跟随发布。本轮 SELECT+纯识别函数 `generated_record_batch_child()` 返回有效子版本，证明**当前壳未被作者改离固定模板，具备自动跟随条件**。

第二轮不预先手改批量 DSL，也不改原批量版本。单份发布后须回读：同一个 b07cb1f2 下出现新的已发布壳版本、节点 pin 和 frozen_dependencies 都等于新单份版本、authoring_meta.record_batch_entry 对应正确；再通过批量入口跑一个已验收小样，核实际 child_run.skill_version_id。钩子是 best-effort，若返回 warning、仅生成草稿或发现作者并发改壳，就在现工作流编辑器核对更新/发布，不把单份已发布当批量已更新。历史批量和旧 run 继续绑定旧冻结，不迁移它们。

# 五、64K 参照怎么保留可比性

先查了 `tasks/b2-64k/`。这里有两种不同参照，不能混用：

1. **容量/工程冻结**：`REPORT-R0R1.md:157–172` 的九个“领域×病历”测量单元，以及 R1/R2/N1.5 的保存页控制，单位是完整页 messages/manifest、原行对象×方面和 token，曾固定 170 页/1,636 对；不是一张基础医嘱的临床正确标签。旧控制文件不改；新口径另建新版本的计数回执，报告原对象数、基础对象数、新页数、U 和实耗，不能把删掉展开结论造成的页数下降算成原编码算法优化，也不能拿旧准备缓存冒充新身份。
2. **临床冻结**：沿 64K 主线链接定位到 `~/.yxdp2/ppi-small-model-exp/realrun3/REPORT.md:105–129`、`cohort.json`、`cohort55.json` 和 `score.py`。实际是 **11 份病历各一个参照标签**，不是每个原行×方面都有人工金标；由早期主 cohort 的 3 份和后补 8 份组成。另两份无参照，只计完成度。v1.1 原始 55 例参照仍在 `~/.yxdp2/ppi-small-model-exp/reference-v1.1/cohort.json`，不覆盖它。

已抽取精确 encounter/version、参照标签及来源文件 hash 到 [ppi-frozen-reference.safe.json](ppi-frozen-reference.safe.json)。指定小例 b97c05dd/eeb87d84 的病例参照为“有问题”；大例 8c09c370/605e53a4 **没有病例参照**。不能为大例补造金标。

新口径比较分三层：

- **来源/覆盖**：按同一 version、parse、manifest 与 detail_id 对齐基础行。row_id 的生成不含技能选择范围（`patient_record_snapshots.py:811–832`），相同基础明细在旧/新声明下 ID 保持不变。检查每条基础行四个 check_id；展开行仅在背景覆盖中。
- **逐项变化**：新基础行结果先与旧结果中该基础行的相同 check_id 对齐，再列出 attach_daily_rows 给出的整个组内旧标签集合。一组标签全一致时可直接报告一致率；一组旧标签本身有分歧时列明，不按多数、最严重或药名把它伪装成一个人工参照。改判要读实送原文、阶段和证据，由 Claude 逐项核对；不因改判扩大成新一轮准确率调参。
- **病例参照**：以后扩大到原 11 份时，继续按原优先序：任何 issue→有问题；否则有 manual_required/not_checked 或未完整→待人工；否则已有结果→未见问题。只在新基础对象结果上聚合，标明“基础医嘱口径”，与原病例参照对比；旧结果原值保留。第二轮只跑指定小样，不为补齐 11/13 份发起大批量。

特别是旧运行 `1c9540fc`：四个长期组为 7、7、2、2 个原行，组内的适应证/转口服/疗程有标签分歧。旧结果不是统一答案；不能将“新结果与所有展开行一致”设为无法满足的硬条件。逐项无分歧样本与有分歧样本分别报分母。

# 六、第二轮操作顺序、改什么及回退

以下是批准后的执行清单，**不是本轮已执行事项**。第二轮开始先复查 main 基线和其他会话改动；不编辑 noid/resultview 会话的文件。

| 步骤 | 改什么、为什么 | 验证与回退 |
| --- | --- | --- |
| 0. 收口批准 | Claude 审本方案；取得下节所列新增来源选项的用户确认，再派第二轮 | 未确认前只保留本方案，不改生产文件或草稿 |
| 1. 来源小改 | 只改上列来源说明标签和来源描述 owner，复用现有下拉框；使作者能明确选基础行 | 验证原 drug_name 聚合类别、背景能力、LAB_ITEM/治疗类别不变；代码回退用本次精确 diff，不还原他人修改 |
| 2. 从精确旧版重开 | 走 `POST /general-authoring/forms/reopen`，指定 d4898708/08357c6f，记录返回的 form_draft_id/revision；owner `authoring_form_service.py:157–242` 可能复用或派生草稿，不假设原 id 永远可写 | 先保存当前确认与版本锚点；不建第二个技能、不覆盖原发布版本；放弃时留草稿未发布即可，不删用户记录 |
| 3. 改作者字段 | `authoring_questions.core_answers.C2.unit/range` 明确“仅基础用药医嘱（长期和临时），每日展开只作背景”；C4.facts/limit 明确每日展开不单独作答、也不据此认定已给药；C8.rule 明确相关记录可共同参考，但每条基础明细独立出结果。form.name 使用现 skills 名称 | 走现问题保存/确认与 complete/checkpoint 流程，重读正文。只改检查单位及材料角色，四方面标准、精确名称和适用口径保持；不只改渲染后的 body 或 bundle 字符串 |
| 4. 确认接线 | `target.source_id=MEDICATION`，原 exact_names 18 项和样例范围保留；背景明确选 `[CASE_INFO,drug_name]`，mode=all；保留原四个栏目、资料角色和 confirmed_scope | 更换来源时现 UI 会重置名称/推荐背景/栏目（BridgeWorkspace.tsx:191）；须逐一恢复并核对，尤其去掉自动建议的重复 MEDICATION 背景集合，保留混合 drug_name 背景。新的目录 hash 正规重确认，不手写旧 hash 或 locator |
| 5. 预览再生成 | 两份指定病历先走 bridge/preview，确认 1×4、5×4；再走 prepare→generate 形成同一技能的新未发布版本 | 新版 source_rows 仅 MEDICATION；背景仍两类用药；样例名称证据来自基础行。重读版本合同/正文/引用范围/hash。任何 locator/资料身份失败先停，不手改数据库修批准 |
| 6. 小样真实试跑 | 按下节顺序，每份先一次；Claude 查内容与出处，再选择大例重复一次验证稳定性 | 不边跑边调口径；失败或目标不符时停下定位。未发布候选不影响普通入口；原运行留存 |
| 7. 核对与发布 | Claude 按 R7 对新版本真实 studio_eval 做事实/出处核对，经既有 encounter-trial-readiness / encounter-trial-approval 后正规 publish | 不复制旧版 approval 或 dry-run。门禁不通过不跳过。发布后以返回值和 SELECT/界面核对新单份、自动批量版本与实际子运行 |
| 8. 保存回执并结束 | 记录新单份/批量版本、实际试跑、自动结论率、token、退场及回退锚点，交 Claude 更新原交接记录 | 本任务不 commit/push/merge，不部署、不做两机数据操作；这些不由试跑/发布推定授权 |

内容回退：通过既有发布/回滚 API 恢复单份旧版本 `08357c6f…`，并核对批量恢复到固定该版本的 `c1ef9557…`（`skills.py:3591`、`skill_service.rollback_skill():3570` 仍执行发布门禁，不保证绕过引用漂移）。必要时两者分别回滚并回读实际 pin；不能只回滚单份后声称批量已回退。先回内容，再考虑回来源目录代码；直接撤掉新目录选项会使引用它的草稿无法继续编辑。历史版本与旧运行留作追溯，新版替代旧版的当前发布位置；不清理历史数据。

# 七、第二轮验证（小样）

## 确定性检查先行，不调用模型

- 运行受影响选测 `scripts/dev/test-affected.sh origin/main`（按脚本实际受影响范围；若来源资产被策略归入共用清单而回退全量，遵循其结果）。独立测试库验证，禁止业务库测试写入。
- 覆盖现有 `test_b2_junction1`、`test_authoring_runtime_bridge` / `_pg`、`test_authoring_bridge_f5`，重点验证新来源选择经过名称证明→预览→编译冻结→回读后仍只枚举 MEDICATION，而背景 MEDICATION+V_MEDICATION 完整；复用相关旧版回读/背景交付测试。不是为标签映射写一批机械镜像测试。
- 新来源元数据不得使非 PPI 技能默认换来源；收费表格不走本目录，保留原合同；检验/治疗的原来源声明、对象数不变。旧版本/保存结果回读不串新声明。
- 本轮已做的只读反事实枚举在 [ppi-example-baselines.safe.json](ppi-example-baselines.safe.json)：相同来源快照下，只将内存 selection.data_types 缩到 MEDICATION，得到 4→1、19→5，保留基础 object_id。**这不是新版本生成、试跑或模型验证。**

## 真实试跑顺序

| 顺序 | 精确病历与旧运行 | 新版预期 |
| --- | --- | --- |
| 1 | encounter `b97c05dd-9440-428a-a08e-26df74db533e` / version `eeb87d84-c982-499b-952c-a6331d303e6c`；旧 `33bcc356-1ee6-47e3-9ab6-9f6e27f9e03b` | 1 基础对象、4 项；3 条展开原行继续作为背景。旧同组四行在四方面标签一致，可直接逐项比较 |
| 2 | encounter `8c09c370-9985-407d-9374-3385b674d445` / version `605e53a4-b45b-445d-9779-c725afbc0909`；旧 `1c9540fc-e8cf-4142-996c-747a16d1878d` | 5 基础对象、20 项＝4 长期+1 临时；14 条展开作背景；不再把 5 条基础医嘱压成一条疗程 |
| 3 | 有孤儿的病历 | 本机未发现，不虚构、不新导入凑例；生成前复查若仍为零，此项 N/A。若新增 PPI 孤儿，先停发布并交用户定口径 |
| 4 | 大例再试一次，精确同新版和同病历版本 | 只为 R31 检查难例结论稳定性：20 个基础行×方面标签一致率至少 80%；分别报告临床标签变化、技术未完成和缓存复用，不能用流程成功代替稳定性 |

每次检查：

1. **分母和来源**：对象集合恰为精确名称命中的 MEDICATION 明细，每条四项，不增不漏；V_MEDICATION 对象数=0，其他基础明细不按同名或正文删掉。
2. **实送和出处**：查 source_enumeration、source_sets/originals coverage、判断页 sent_manifest/host_map；全部声明背景原区间读取完整，当前页本对象原文送达；展开只作 background。逐条点开新基础医嘱的出处，四方面资料来源保持原 confirmed_scope；引用警告与临床结论分开，造假类硬失败为零，不抹掉已有细节核对警告。
3. **内容对比**：按 `基础 detail_id/object_id × check_id` 比旧基础标签、理由与出处，再附旧整个组的标签集合和差异。小例四项旧标签依次 issue/no_concern/not_applicable/manual_required；大例的旧组内分歧按第五节处理。每条变动由 Claude 读原文核对，不能自动以旧标签判新结果正确。
4. **自动结论率**：同时报 automatic_pairs/expected_pairs、manual_required、not_applicable、not_checked 和证据警告数；再在同一保留基础行分母上比较新旧，不能把被删展开行算自动完成。旧全对象口径：小例 8/16=50%，大例 46/76≈60.5%；这些不是新口径基线正确率。未完项不计正常，转人工不算解决目标。
5. **成本**：分别记录病程准备、背景选择（all 下不应新增选择调用）、判断首答/补问的实际调用、prompt/completion/total token、缓存命中与未知费用；同一保留基础行和整份都列数。旧已知 token 账本分别 41,848 / 362,384，取自 `_runtime_input_pool.packet_usage.known`，不是本轮新模型实测；不要把 actual=0 字段误报成免费。新声明必须重算最终页 U，不能按 4→1/19→5 的比例推算 token。
6. **普通用户入口**：以作者身份从原创建页选来源、预览、生成、试跑、重新打开、核对版本摘要；发布后从批量入口选已验证小例，回读新 child pin 与保存结果。新来源选项文字能看懂，普通作者不需要编辑 JSON 或数据库。界面其他会话尚未交付的变化单列，不扩到本任务。

通过标准：数量/覆盖/实送/身份均符合目标，所有变动项已说明且没有确认的漏检或新增错误，自动结论率无未解释下降，大例两次稳定性达标；若未达，不改模型、不启动全量调参。发布仍须既有门禁和 Claude 事实/出处验收通过。本轮模型调用 **0**；新口径自动结论率、稳定性、新 token 均尚未测得。

# 八、两台测试机后续内容发布注意项（本轮不做）

- 逐台取得本次发布/部署及随附数据变化的确认，先备份，核当前代码支持本版本 contract、来源目录、tokenizer/运行资料与院内单模型能力；不能把本机 live owner 的可用性当两机已具备。若要在两机重新编辑生成，代码包须包含新的来源选项；只执行已冻结技能时不在目标端重编译来源选择。
- 走现有内容发布界面/预检/激活，不手改目标库或拷目录。general_skill 选精确新发布版本，带绑定知识依赖，核 confirmed_scope 的文件、IR/parse/projection/注解身份与字节，以及 published_reference_basis；`content_release_service.py:689–728` 会拒绝 published_reference_drift，不能重绑同名文档绕过。
- 病历批量壳是目标环境派生资产：导出来源声明见 `content_release_service.py:678`，目标激活后 `content_deployment_service.py:3182–3201` 会 reconcile。不能把本机 b07cb1f2/c1ef9557 的 UUID 原样当目标机身份；逐台核目标单份版本、派生壳状态和实际 child pin。手改过的目标壳可能不自动跟随，失败告警须处理。
- 按目标环境完整期望状态做预检，读清新增/替换/移除清单；不要为本技能增量发布意外覆盖其他受管资产。原先已批准下线的旧技能若出现在移除列表，仍须随这一次目标激活确认，不能凭本机已删除推定两机已下线。
- 不随本任务切全局模型、调容量、重做病历或重建知识库；确需改变代码/数据时另说明必要性。切版本前在跑任务为零，代码部署前按精确 main 跑要求的全量，前端构建走固定脚本。目标机验收用最小样例，回退保留旧内容发布回执及单份/批量对应关系。

# 九、风险与待确认

| 项目 | 选择、后果与本方案建议 |
| --- | --- |
| **唯一当前待用户定：是否允许增加“基础用药医嘱（长期、临时）”来源选项** | 同意：只补两处来源 owner/标签，现有创建页即可正规改版；代价是来源目录 hash 变化，未完成草稿需重新核对。不同意：当前正规创建链无法单选 MEDICATION，本轮停在方案，不能手改库/冻结配置冒充正规接线。建议同意这个小范围改动，不新造子集字段或编辑器 |
| 为什么不是 Claude 直接代确认全部 | `docs/handoff/RULES.md:38` R7 明文：“新的临床或业务口径、新方向、用户可见的变化仍然要问。”基础行口径已获授权；新增作者可见选项属于这个例外之外。`AGENTS.md:23` 也要求跨入 UI/平台范围先说明并获批。本方案已把改动与成本具体列出，由 Claude 转达这一点；不是重复询问基础医嘱口径 |
| 孤儿政策 | 当前 0，Now 不新增政策。未来发现时“修来源”或“允许孤儿出结论”会改变不同对象/数据范围，届时再请用户定，不预授权 |
| 旧标签摇摆 | 旧大例组内本就不一致，保留原数据，按基础明细逐项对比并由 Claude 核内容；不重写冻结参照来制造通过 |
| 并发修改 | 其他会话可能产生新版本/新运行；第二轮开始重新读技能发布状态、草稿 revision 和批量 pin。若已另发新版，先由 Claude 合并接线目标，不能从 08357c6f 盲目覆盖对方已完成的内容 |

**Now**：上述来源小改+本技能新版本+指定小样+批量跟随核对。**Later**：两机逐次确认后的内容发布；出现真实 PPI 孤儿后再定处理。**Not needed**：按药名去重、对象合并框架、孤儿自动补造、背景语义筛选、模型替换、改结果页、重跑 55 例或全量临床基准。

复现只读调查：在仓库根运行 `PYTHONDONTWRITEBYTECODE=1 /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/record-object-dup-2026-11-12/inspect_ppi_base_order.py`。脚本仅连回环 PG，所有显式 SQL 均为 SELECT，事务强制只读+可重复读；仅写本任务脱敏证据，不创建版本、调用模型或连测试机。重复运行会刷新本目录证据时间与运行计数，复审本报告时应先保留这一份快照。

NEEDS_USER_DECISION（是否允许在现有创建页新增“基础用药医嘱（长期、临时）”来源选项；原定基础医嘱口径、孤儿统计及接线路径已明确）
