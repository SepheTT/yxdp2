## 2026-10-01 Claude 两条裁决（当前有效补充）

只落实已明确的金标与共享用法裁决，不改变评分器、词表、门槛或其他来源规则。完成条件：三例以同一评分器重评、样例1/4无退化、旧版无未解释变化、全部字段及出处变化可复核。

- 样例5 p15出院医嘱三项仅补 `order_type=discharge`。仓库外 `s5/tool-acceptance/gold.adjudications.json` 保存逐项位置、字段、原值缺失、新值、Claude、授权理由及日期2026-10-01。只更新gold.freeze的gold hash；其余金标与review_status保持原值。
- projection/7（契约schema仍4）：已明确闭合且通过原有结构、接组、时间与用法冲突检查的括号组，允许 `classification=undetermined` 且 `classification_reason=catalog_gap` 的成员参与共享用法继承。其他未判定/非药成员仍阻断。分类、目录缺口与原文保持，不以继承补药名识别。
- 含目录缺口成员的组发生继承时，接受继承的条目增加 `inherited_from_unresolved_member` issue；继承字段来源同时标明该issue、原提供者、explicit_bracket_usage、组身份，保留接受行与提供行的出处。原本明确的字段不加继承issue。未闭合、错括号、无跨页接组证据、结构/时间/用法歧义均不继承。
- 前值使用修改前现场重算，另保存“仅金标裁决”的复评分以分开金标与规则效果。门槛只计医嘱与出院药；原始召回和目录缺口排除后的门槛分列。金标复核pending时，自动PASS仍不等于最终READY。样例5已被看过，非严格保留。

交付目录：`~/.yxdp2/prp-phase3-gold/r6-claude-adjudications/`，包含前后/仅金标评分、投影、裁决记录、全部变化、旧版回归与测试日志。本轮使用冻结快照，无数据库连接、模型调用、提交或其他worktree操作。

---

## 2026-10-01 单元格换行、跨页括号与出院顿号列表（本轮最新）

目标仅为三项已核实的通用写法修复及指定金标裁决；完成条件为样例1医嘱21/21、样例4医嘱9/9保持，逐项展示样例5原始分数与门槛、旧版无未解释变化、合成测试及全部变化清单。数据库只读；本轮直接重用冻结快照，无数据库连接或模型调用。

- projection/6（契约schema仍4）：单个物理格内中文字符间的换行先连接，再解析尾缀。数字和ASCII片段仍按原有空白处理，不修复数字/单位噪声、不跨行/格。name_raw、raw_cells、原文出处不变。穴位注射已在共用词表中，本轮不重复添加。
- 新增可证明的窄跨页语法：同一唯一医嘱文书、相邻页、上一页末数据行单一开括号、下一页首数据行匹配闭括号、两张表均有相同已识别列布局且无结构缺陷。无元数据/所有权不唯一/版式不同/错配/夹入数据行时保持group_unclosed。组合只建立结构关系；用法继承仍须满足原有全组药品、时间一致、尾缀无歧义、途径/频次无冲突规则。成功继承同时保留双页行出处。现存catalog_gap成员不能因分组被升级为药品。
- 出院栏目同一句明确途径后的、列表逐项生成发生记录。至少一项有目录或同单元原事实药名依据；目的/治疗说明、复查及护理等指令不能成为药名。列表外文本保持原规则。各项保留同一句source及自己的mention_char_start/end，name字段另有精确药名范围，途径指向同句动词。剂量仅读自己的列表项、不借住院医嘱或邻药剂量。无事实的明确列表项derived_from=transcript；已有唯一对应事实按原规则保留transcription_and_facts。
- 本轮实际缺口在投影层，缺失列表药名在冻结事实中已存在，但不在既有目录中；不重抽取、不加样例专用别名。
- 金标裁决当前未执行：实际p15三项都未写order_type，而授权限定两项，目标两项需明确。gold及gold.freeze保持原hash；不能自行修改第三项或review_status。跨页组的catalog_gap明确字段是否允许作为继承提供者，也需明确；本轮保留现有规则。

只使用原冻结金标，评分器及验收门槛未改；原始召回与目录缺口排除后的门槛分开报告。样例 5 已被看过，非严格保留。本轮产物在仓库外r5-cell-page-list，完整逐字段变化在review-changes.{json,md}。

# 清单原型：冻结输入与计分协议

## 本轮优先口径：宽度归一化与目录缺口不阻断（2026-10-01）

目标：消除通用宽度字形造成的匹配失败，明确列出目录缺口并分开报告原始指标与验收门槛；不补患者专用别名、不调其他抽取规则。完成条件：混合括号可剥离、原文保留、指定三例重新评分、样例4医嘱9/9、旧版逐行回归及合成测试完成、金标/快照hash不变。门槛失败照实交付，不扩大修复范围。此节覆盖下方历史口径中的“混合括号不剥离”、schema版本和验收定义。

### 通用归一化与药名计分

- 生产匹配与评分共用 `patient_record_medication_vocabulary.normalize_width`。只做逐字符字形宽度映射：U+FF01–FF5E 的全角ASCII字母/数字/标点转半角，U+3000及不换行空格转普通空格，半角中文句号/引号/顿号转对应常规标点。映射保持字符长度，原文出处和字符范围仍指向冻结输入。
- 先归一化，再剥离名称末尾成对圆括号注记，再查词表；混合 `(注记）` / `（注记)` 也视为闭合。内部、未闭合括号仍不剥离。`name_raw`、展示药名、原始 `name_notes` 保留；`name_for_matching` 是归一化后的基础匹配名。注记不成为药品别名，未验证注记仍可带警告。
- 药名评分在既有空白/大小写规范化上增加同一宽度映射；评分不剥离注记、不比较canonical_name、不做模糊匹配。它只消除字形宽度差异，不合并不同药品：维生素AD≠维生素D、片≠注射液、复方≠单方、不同注记仍不同。禁止通用NFKC兼容折叠，①、Ⅳ、㎎等不转为数字/字母/单位。
- 为隔离提取与计分变化，保存上一轮原报告及其用本轮评分器的复评分。样例1上一轮20/21→本轮21/21来自计分宽度归一化；同一旧投影用本轮评分器也为21/21，不能称新增药品识别。

### 目录缺口：用户已批准 option A

**因词表缺口而待判定的药品候选不阻断slice 1，前提是留在 `unresolved_items`，在coverage/limitations明确列出，并带中文注记“药名未收录于当前词表，待院内药品目录补充”；不得静默丢弃，也不得算作药品召回命中。**

- 此轮可确定性标记的 `catalog_gap`：未命中目录、不含目录药名的未解释残余、无剂型，但存在本行明确剂量/单位/途径，后缀无解析错误、基础名无残缺括号或冲突。分类仍为 `undetermined`，canonical_name仍空。目录、事实或相邻组都不能补药名；相邻组/事实的用法也不能满足缺口前提。其他未知行/未知原文段继续待判定，不自动称为目录缺口。
- 契约schema=4，projection/5。条目有 `catalog_gap` 布尔值与 `catalog_gap_note`；契约顶层和coverage均有 `catalog_gap` 数量，coverage有 `catalog_gap_item_ids`、各来源单列数量；limitations列同一条目ID与中文注记。计数、待判定桶、注记或列举不一致时契约拒绝。
- `by_source.drug_recall` 等原始指标及所有失败明细仍按完整冻结金标计分。目录缺口不增加分子、不删除原始分母。`numerical_target_met` 保留原始数值口径。
- 另列 `acceptance_gate.verdict=PASS/FAIL`（目录缺口排除但列出），同时展示其 `by_source` 指标与 `excluded_catalog_gap_items`。只有已在待判定/coverage/limitations列出、同一来源/页/物理行、宽度归一化后药名严格一致的独立发生才可在**内存中的门槛视图**排除；冻结金标文件绝不改写。该视图排除该缺口成员的数值项，包括召回、字段项；其他成员仍须达到召回95%、字段98%、分类98%、出处100%。原始字段分数也必须同时展示。
- 未知整段文本、转录缺失、额外缺口行与金标名称/位置不一致不获豁免。所有静默丢项、跨组污染、验收来源未警告关键错误继续按原始完整输入判硬门；即使出现在被排除的缺口条目上也不得豁免。
- 全部正例恰为明确列举缺口时，门槛视图召回为0/0/null，只检验无额外已判药品及硬门；不报100%。无明确出院药的范围继续检验无误入。
- `acceptance_gate` 是自动数值门槛；最终 `acceptance=READY` 还要求冻结金标 `review_status=approved`。复核仍pending时可以门槛PASS，但最终NOT READY。

本轮患者产物与完整变化均在 `~/.yxdp2/prp-phase3-gold/r4-width-catalog-gap/`。三例使用原 `s1/s4/s5/tool-acceptance` 冻结金标和快照；旧版使用上一轮同一 `snapshots/v4` 夹具。未连接数据库、调用模型、写金标或提交。样例5已经看过，非严格保留。


## 本轮有效口径：slice-1 option A（2026-10-01）

目标仅为补齐通用医嘱规则、保留逐输入决定、标记参考来源并复评分。完成条件是可复核规则与前后逐行证据、样例4医嘱9/9保持、无输入静默丢项；数值验收失败照实交付 NOT READY，不扩展抽取或调保留样例。

- 只有 `order` / `discharge_medication` 参加数值门槛：召回≥95%、字段准确≥98%、分类精确≥98%、字段出处可定位100%。空出院来源只检验无误入，不虚报100%召回。`required_field_coverage` 为诊断。
- `administration_record` / `narrative_mention` 在条目、source_policy、coverage.sources 和 limitations 统一带 `reference_only=true` 及中文注记“仅供参考，可能不全”；不参与数值及关键字段警告验收。原始字段错误仍逐项计分，另列 `all_source_hard_gates`，不能把参考标记当作已修复。计费仍单列报告、不设召回门槛。
- 静默丢项和跨组污染不因 reference_only 豁免。医嘱查全部非空物理数据行及事实出处；其他转录查全部非空 full_text 范围，逐段保留未识别原文为 `unclassified_source_span / undetermined / needs_review`，`name=null`，不计药品召回，不推断药名或剂量。字符决策必须绑定真实条目；仅 page-read 不算决定。schema=3 契约还检查期待行和字符区间，移除决定或条目必须失败。
- 原图有金标药名而冻结转录中不存在该原名时（仅空白/大小写规范化），保留召回失败和 `gold_name_not_in_frozen_transcription`，单列输入缺口，不把无输入的名字计作输入静默丢项。这是按本轮定义纠正旧诊断，不是把漏药改成正确。
- 医嘱结构默认 `recorded_order/current` 原本存在；本轮增加 `structural_default` 字段质量及 `encounter_order_sheet_default` 出处依据：当前就诊医嘱单中的物理行表示记录医嘱，不能推断已执行。麻醉、叙述、计费均不能继承此默认。

通用词表在 `backend/app/services/patient_record_medication_vocabulary.py`：医嘱与其他来源共用既有完整来源词表，包含外用、喷口腔、瘤体内注射、管路冲洗、穴位注射、涂患处；原值保留，不归并临床途径。参照国家卫健委的[用药途径代码表](https://www.nhc.gov.cn/ewebeditor/uploadfile/2016/04/20160411143712714.pdf)区分注射、吸入、局部等大类；上述具体医嘱写法是项目词表，不声称它们都是该标准的代码值。加入散/散剂，现有合并名称/别名资源分别有76/1个结尾命中；[国家药品目录剂型归类说明](https://www.gov.cn/zhengce/zhengceku/202411/P020241128820415409368.pdf)也列有散剂归类。目录未命中仍必须同时有剂型、本行剂量单位、本行途径，不靠相邻组或事实补分类。

末尾成对中英文括号注记逐一剥离后匹配，不解析为别名；原 name/name_raw 保留，增加 name_for_matching/name_notes。注记含采购、厂家、商品名或用途但内容保持不解释；目录未覆盖注记时给出 name_annotation_unverified，不能把基础名匹配说成商品注记已验证。内部、未闭合和混合括号不剥离。相对用法术前、术前30min、术中写入frequency并保留raw，不转换成绝对给药时间。保留旧括号组状态机。

规则只以样例1失败与以上通用依据设计。首次样例5评分前的代码hash保留在仓库外 `r3-order-scope/first-rules-before-holdout.freeze.json`。样例5最后评分，明确“样例 5 已被看过一次，非严格保留”；之后没有改变识别规则，仅补齐已剥离注记的输出元数据，并修正旧评分器把同一物理行的已返回字段算空的错误。召回仍严格匹配原名，字段诊断独立比较各桶真实返回值；单行唯一条目可用于字段比较，不作为正确药名或召回。旧输出按新计分器复评分，避免把计分修正算作提取改善。首轮结果和最终hash均保留。

所有患者产物、旧代码副本、逐项硬门、逐行变化、评分和测试日志位于仓库外 `~/.yxdp2/prp-phase3-gold/r3-order-scope/`。本轮不连接数据库、不调用模型、不改冻结输入或金标、不提交、不接线skill/API。下文是历史口径，本节优先。

当前范围：Now-2，纯计算、版本化返回契约及只读服务；三份电子病历验收。下文 projection/2 与单样例口径作为 Now-1 历史保留。无 API、共享工具注册、运行接线、模型或临床结论。

## Now-2 固定范围及新增口径（2026-10-01）

目标：固定版本/批次读取转录、事实与覆盖，枚举独立来源记录并执行三样例验收；通过与否由原件独立金标、四个数值门槛及三个硬门判定，不以服务返回或单元测试通过代替验收。

- 原件全部先核 SHA256 与 encounter_versions.file_sha256，三份一致后才读取 catalogue。原图逐页来源筛查 49+80+43=172 页，再冻结金标和标注日志，最后读取事实/转录。金标复核状态为 pending_claude_and_user；不改既有样例4医嘱金标。
- 主库只读连接与 REPEATABLE READ READ ONLY。服务接收完整 MedicationScope，按给定 generation_id 查询，拒绝身份/hash 不一致，不追随 current_fact_generation_id。facts 未 published 时仅使用该冻结转录并标 facts_unavailable。
- schema_version=2，complete projection/3。既有医嘱语法/分组状态机保持原样；不累计剂量，不按标准药名归并发生记录。全量返回，total 包含三个条目桶，next_cursor=null；list_id 不含重算时间。
- 麻醉面板与事件格分别定位；事件时间独立于 administration_time/start_time。mg/kg、ug/kg·min、% 原样保留；数字/单位碎片、mg/mg、重叠剂量不修复，保留原串及 needs_review。原事实有风险不能升级。
- 叙述按同一文书的单元顺序保留栏目上下文，包括跨页出院栏目。院前/计划/否定/同意分区独立。栏目标题也保留出处；未知语义进入 unresolved，不凭文书标题把词表命中当已给药。
- 计费仅读名称、数量、规格、金额的明确列；数量和规格不写入 dose/unit。无法识别模板或全名称仍保留风险/待判定；不使用费用药品补齐医嘱或麻醉。
- coverage 独立列出预期/读取/失败/扫描/手写风险、目录类型验证边界、逐文书页清单、每张医嘱表非空行与决定数、待判定行和未解析组、原事实失败单元。读完转录不证明原文字段可信或药品判清。完整性未建立时所有来源保持 partial；目录找不到麻醉只能 not_found_in_catalogue，原图全页确认缺失的样例5评分才是 N/A。
- 所有来源为导航，citation_eligible=false；不生成引用资格或原文交付回执。空清单只表示在 confirmed_scope 内未找到药品记录。

按样例 × 医嘱 / 麻醉 / 叙述 / 出院 / 计费分别报告原始分子/分母。医嘱延用逐物理行对齐和字段继承核查；其他来源仅按原页、原药名（空白/大小写规范化）及麻醉区域匹配独立发生，不用 canonical/fuzzy 名称匹配。未警告关键字段错误、静默丢项、跨组污染各须为0。保守断组/缺失继承属于召回或字段失败；只有实际跨金标组成员或跨范围继承计串组。

字段准确率包含金标有而工具空、明确空而多填、错误值和额外药品的实际字段；新增 assertion/encounter_scope、麻醉区域/事件时间及新医嘱金标记录的执行栏单独计入。旧样例4金标没有标注的新字段不作为明确 null；保持原69字段回归口径。这些未标字段不能据此宣称通过。计费字段准确率只验证未把计费值当给药字段，药品标签覆盖另列；计费不设召回阈值。非空字段的页/单元/版本/parse/generation 定位全部核查，跨页栏目出处可以是独立页，不能冒充坐标高亮。

门槛：召回≥95%、字段准确率≥98%、分类精确率≥98%、可定位100%。required_field_coverage 保留为诊断，不添加新的 Now-2 门槛。分母0返回 null；样例5麻醉 N/A，不算100%；样例1/4无明确出院药只能通过无误入隔离检查，不是召回通过。计费没有召回门槛；标签未判清仍 partial。页级同意/计划负例记录在日志中，尚未完成逐成员人工复核，不能据此声明负例全集分类准确率。

首轮暴露的分层问题：旧金标未标注字段与保守断组评分口径；同文书栏目被单元边界截断；麻醉访视中的检验/普通词被标题错误升级。回到原页核对后修正通用上下文与分类前提，并用合成契约测试验证；未改词表、患者特定别名或医嘱规则，未用金标值补输出。最终未达标项照实保留，停止调规则。

三样例批量重跑（所有患者产物均在仓库外）：

```bash
cd backend
PYTHONPYCACHEPREFIX=/private/tmp/prp-medication-pycache .venv/bin/python \
  ../tasks/patient-record-platform/evaluation/medication/score_medication.py \
  --acceptance-root "$HOME/.yxdp2/prp-phase3-gold" \
  --output "$HOME/.yxdp2/prp-phase3-gold/tool-acceptance-report.json"

PYTHONPYCACHEPREFIX=/private/tmp/prp-medication-pycache .venv/bin/python \
  ../tasks/patient-record-platform/evaluation/medication/regress_medication.py \
  --snapshot <external-old-snapshot.json> --baseline-projection <external-prototype-projection.json> \
  --output-dir <external-report-directory>
```

病历、页面图、金标、原文→决定日志、快照、逐项失败和旧版逐行对比均在 `~/.yxdp2/prp-phase3-gold/`。仓库只保存代码、协议及去标识统计。正式工具接线/API 与临床/人工复核不在本轮完成声明内。

## 输入与来源

- 主库 `pharmacy_review`，Unix socket、postgres 本地角色；连接强制 `default_transaction_read_only=on`，先 SHOW，再使用 REPEATABLE READ READ ONLY；不加载应用配置或 .env。
- 使用当前 published generation 的 `snapshot_json`，不重建输入、不调用抽取。冻结 version / generation / parse_run / structure / file_sha256 / input_hash，并记录快照文件 SHA256。
- 医嘱行选用 published facts 当时使用的电子表格 `table_ref.raw_structure.rows`；保留 OCR 备选表格。OCR 可能漏组合括号，不能覆盖电子原文。
- row_no 是冻结转录原索引；physical_row 是去掉表头后的物理数据行号。金标先按原图 physical_row 标注，评分时只映射定位索引，不按药名对齐，不修改标准值。
- 全文书物理行序扫描后输出；不可按工作包独立建组。缺开闭、错配、嵌套、跨文书、无续组证据跨页、时间冲突、未解析尾缀均不继承共享用法。剂量不在不同药品间继承。
- 目录未匹配药名仅在下述三条件医嘱语法成立时识别为药品；其余保持原行为。不增加患者特定别名，不以子串命中填写复方标准名。原事实质量与各来源完整保留；专项页外来源显示为未验证，整体 coverage=partial。

## 2026-10-01 已批准的确定性规则（projection/2）

目标：修复已核实的目录缺口和手术安排漏分类；冻结金标不变，召回≥95%、精确率≥98%，保留所有行与字段出处。只改离线投影，不扩展API、数据库、模型或skill。

药品语法必须同时满足：解析后的名称具有下表剂型；本行可解析数字剂量和单位；本行可解析给药途径。使用既有 DOSE / UNIT / ROUTE 定义；本行独立字段格也须逐值全匹配，事实记录、相邻行、括号共享用法不能用于满足这三个条件。

剂型为有限静态表，按名称结尾匹配，且结尾前必须有名称字符。沿用已有的浓度前缀及有限采购/厂家注记规范化；不增加未知商品名括号剥离。`注射用…` 单列为前缀剂型：后接非空中英文、数字、间点或连字符名称，可带一个同字符范围的末尾商品名括号；括号内容只保留，不解析为别名。除此之外不按“包含剂型字样”接受。

| 剂型结尾 | 现有名称/别名词表命中数 |
|---|---:|
| 注射液 | 683 |
| 注射剂 | 0（用户明确批准的剂型） |
| 片 | 1511 |
| 胶囊 | 1068 |
| 颗粒 | 450 |
| 口服液 | 109 |
| 口服溶液 | 48 |
| 混悬液 | 17 |
| 乳膏 | 51 |
| 软膏 | 47 |
| 气雾剂 | 24 |
| 栓 | 42 |
| 滴眼液 | 64 |
| 溶液 | 91 |
| 滴剂 | 9 |

另有438个现有词表键以`注射用`开头。计数基于 catalog_from_text 合并后的名称与别名键；不同剂型计数可能重叠，不代表药品总数。冻结真实医嘱中存在注射液和注射用前缀写法，逐行例证放仓库外。

目录精确命中保持原依据；目录未匹配而三条件成立时 `classification_reason=order_grammar`，完整原名称保留，`canonical_name=null`、`drug_code=null`，条目及汇总 issues 均保留 `catalog_unmatched`，质量仍为 needs_review。部分目录命中永不成为标准名。

手术安排规则为整行规范化文本上的 `(?:拟定于.+?下行|拟行).+?术`，支持原记录换行与方括号；返回 `non_drug / surgery_arrangement`。若与目录精确命中、完整药品语法或同一手术行的已知药名提及冲突，返回 `undetermined / drug_non_drug_conflict`，不强制择一。

规则代码及剂型表在重评分前冻结于仓库外 `r2-order-grammar/rule.freeze.json`；不得根据金标误判调表。原有括号共享用法规则不变；新成员变为药品后若整组满足原规则，可能使原先缺失的共享途径可继承，必须单独列出字段变化。

## 独立金标

原件核 SHA256 后渲染 PDF 物理 p59–61，直接看 PNG 标每条非空医嘱、药品成员、括号、剂量、单位、用法、起止及长期/临时。先冻结 gold.json 和页面图 SHA256，再读取事实及 OCR。

所有金标、逐行原文→决定→原因日志、图片、快照、详细分歧和回归结果只放在 `~/.yxdp2/prp-phase3-gold/`。原图不可辨认项目单列。签名不是用药字段。Claude 与用户复核状态必须单独报告；本轮为 pending，不能声明最终验收。

## §8.4 计分

以样例和 source_role 分别报告原始分子/分母；无分母为 N/A，不能通过；只按未四舍五入的比例判断门槛。

- 药品召回：items 内正确来源、正确名称的药品成员 / 金标可辨认药品成员；待判定药品不计召回。
- 分类精确率：items 内确为该分区药品的成员 / items 全部成员。另报告三分类正确行数与待判定行数。
- 字段准确率：逐来源行比较金标与工具**各分区实际返回**的 name / dose / unit / route / frequency / start / stop / order_type / source_role / administration_note。字段与分类独立；待判定记录实际返回的字段仍要核对，不能虚报为空。金标有而工具空、工具多填、错药名均错。双方都空为 N/A。额外药品的声明字段也计错。
- 应有字段覆盖：金标有值且工具返回非空 / 金标有值。覆盖不证明正确。
- 只允许空白与大小写规范化；不改数字、精度、单位意义，不扩别名来匹配金标。
- 每个非空字段必须有正确版本、parse run、页/行出处；继承字段同时核对本药行、实际共享字段行和继承关系。当前定位精度为页/行/格，不能宣称精确高亮。
- 串组、静默丢行、错误关键字段无相关提示为硬门；查所有原始行及所有 fact sources 是否保留，row_decisions 不能指向不存在的条目。
- 门槛 95% / 98% / 98%，字段覆盖 95%，字段出处 100%；任何硬门不为 0、或人工复核未完成，均 NOT READY。不会用待核对提示代替正确率。

## 重跑

在仓库根目录运行 export_snapshot.py；指定新输出目录可以生成新冻结快照，不覆盖旧快照。--source-file 可校验原件 hash。所有脚本拒绝将患者输出写入仓库。

```bash
backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/export_snapshot.py \
  --version <version> --source-file <original-pdf> --output-dir <external-new-directory>

backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/score_medication.py \
  --snapshot <external-snapshot.json> --gold <external-gold.json> \
  --output <external-score.json> --projection-output <external-projection.json>

backend/.venv/bin/python tasks/patient-record-platform/evaluation/medication/regress_medication.py \
  --snapshot <external-old-snapshot.json> --output-dir <external-report-directory>

cd backend
PRP_REAL_FIXTURES_DIR="$HOME/.yxdp2/prp-phase3-gold/snapshots/v4" \
  PYTHONPYCACHEPREFIX=/private/tmp/prp-medication-pycache \
  .venv/bin/python -m unittest tests.unit.test_patient_record_medication_projection -v
```

真实夹具通过已有 resolve_real_fixture 查找；缺失时跳过，不复制患者文件进 repo。旧版仅诊断，无金标，不给 pass/fail。原件读取、临床审核、整份病历完整性是不同证据。
