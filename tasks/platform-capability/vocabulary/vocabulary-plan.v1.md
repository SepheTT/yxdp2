# 跨医院术语词库：方案 v1（当前代码核实版）

日期：2026-10-05。状态：**READY（可供用户确认的实施计划，不代表实现或真实验收完成）**。

本轮只写本文件，不改生产代码、数据库、运行状态、`.env`、模型配置，不调用模型、不提交。Claude 骨架保留原样。用户同意“开始做”与骨架约定的“确认接线方案后实现”是两个阶段；本文件不是实施授权。

核对基线：工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-vocab`，分支 `docs/vocabulary-plan`，HEAD `136d68cff10cbe73b892d598d7bb499c7d38f959`（2026-10-05，合并 PPI result-contract 修复）。以下 `file:line` 均对应此 HEAD 的实际文件，不能沿用研究时 `792cd61c8d5950170675f8c8557a672259a2baba` 的行号。没有 fetch，未宣称此 HEAD 是远端最新状态。开始时 vocabulary 目录已有未跟踪骨架与 prompts/log，均不覆盖。

已读：骨架、AGENTS.md 的 Decision and Execution Standard、两份优先架构文档，以及只读研究目录的 `PROPOSAL.md`、`CODE_MAP.md`、`SOURCES.md`、`tables/README.md`；16 张 CSV 均用 CSV reader 读取核对行数，第一批相关表逐项核对。研究资料是 2026-10-04 的本地来源快照，本轮未重新查询网上标准或许可、未读取患者数据库。

## 一句话与冻结目标

不同医院对同一频次或给药途径有不同写法，平台使用“国家标准概念底座＋人工批准的公共/医院别名＋待审建议”识别；所有计算只消费确定命中的结构化含义，所有运行固定所用词库，原文与出处不改。

**唯一目标：**在既有病历整理、用药清单、material blocks、PPI 表格供药天数及既有确定性处方审核中，频次和途径使用同一个可发布、可固定版本的识别入口；部署时从已整理资料收集写法，人工批量确认后供新运行使用。

**完成条件：**通过第八节的确定性用例、两医院隔离、发布/恢复/旧版本回放、待审幂等与权限验证；现有 3 份样例形成带人工分母的收集清单及前后对比，原文定位与现有计算不退步。识别率必须基于人工确认的真实字段出现次数，不能用“非空率”代替准确率。若样例已全部命中，允许识别率持平，新增别名用例必须通过；不为了提高数字引入猜测。样例身份、可访问性和既有运行需在实施验收时确认，本轮未验证“仅一家医院、仅 3 份样例”这个历史描述。

**已观察的因果链：**多个独立词表 → 同一写法在不同入口漏识别或误映射 → 非空未知值又被计入归一化成功 → 下游计算/临床规则消费不一致。另有新风险：如果每个步骤读取最新词库，发布别名会改变重建材料/输入哈希，使正在恢复的任务漂移。解决这条链即可；本步不扩展为全平台术语、数值换算或新临床政策工程。

## 用户已定与底线（完整保留）

1. 三层：国标基础词库；医院别名（管理员在界面维护，无需改代码）；词表外写法登记待审，模型将来只给建议，人工确认后才可入表。
2. 部署时导入该院一批病历自动收集写法，人工批量确认，之后增量审核。
3. 第一批仅 **frequency、route**。剂量单位、换算倍数与体重是第二批。
4. 词库只负责“写法属于哪个概念”；数字、时刻、疗程、断言、表格归属与原文证据由现有解析器负责。
5. `bid` 不等于 `q12h`；保留“每日两次”与“每 12 小时一次”的不同时间结构，只在适用计算中派生每日次数。同理 `q24h` 不改写为 `qd`。
6. `iv_drip` 不等于 `iv_injection`；两者可关联国标 404 上位项，但不互相合并。单独 `iv` 无来源约定时是歧义，不猜注射方式。
7. `st`、`prn`、必要时、术前/术中事件不给固定每日次数。
8. 未知、歧义、仅模型建议不能算“已识别”，不能进入依赖该语义的剂量计算。未命中不能塞进国标“其他”。
9. 医院 A 的别名不影响 B；未知来源只用国标及已批准公共别名。运行固定词库版本，编辑/发布不改变旧结果；重新处理必须显式建立新运行/新事实 generation。
10. 原始写法始终保留，规范值作为附加字段；证据仍引用原文，不把规范值伪装成原文。
11. 保持现有证据、安全与权限门；不改模型路由/策略，不绕过禁止模型规则，不增加外部服务。模型建议留在 Later，正式词库写入接口只允许人工身份。

## 范围：Now / Later / Not needed

**Now（本次第一批的完整闭环，不等于一个巨大首切片）：**

- 两维度的版本化概念/别名/来源种子及统一纯匹配器。
- 医院来源命名空间、别名草稿、增改/停用/发布；不可变发布快照；新运行无需重启读取发布指针。
- 病历用药清单的表格与叙述分支、M4 的词法拆分/续行/规范化、material blocks 的每日次数计算。
- **补入骨架漏项：**新 PPI 表格材料的 `table_supply_days.py` 频次与注射途径识别；旧 `prescription_review_engine` 的频次/途径归一化、识别率与每日次数消费者。两条 PPI 路径分别接线，不能把改旧引擎当成改了新表审核。
- 待审生词/歧义队列、基于既有转录与整理结果的部署收集工具、逐条/批量人工确认界面。
- 创建/恢复/重放固定快照；保留历史 legacy 行为与版本标签，不批量重算历史。

**Later：**剂量单位与量纲/倍率、体重别名与测量时点选择、医嘱类别、药名/剂型/产品统一；待审词模型建议；多医院别名提升为公共层的流程；独立旧 LangGraph PDF 抽取和 grounded-extraction 试验路径。若要求它们也同时切换，需另行确认范围与该运行入口的持久化方案。

**Not needed：**知识图谱、外部术语服务、新队列基础设施、自动模型学习入表、改写历史数据、扩大到大规模模型评测、修改临床字典允许范围、修改编译 Skill 包。

## 一、核实项 1：所有相关硬编码及第一批必须接入点

检索范围：当前 `backend/app`、`frontend/src`、`scripts` 的源码与相关临床资产；结合 CODE_MAP 逐项确认用途，排除 qdrant、batch id 的 bid、样例、引文、展示和提示词。这里的“所有”指静态源码可见位置，不包括本轮未查询的动态 DB 资产、院内自定义包。新术语层不能声称已接管表内每一个旧引用。

### 1.1 第一批的识别/计算入口

| 当前文件:行 | 实际现状与问题 | 第一批动作 |
|---|---|---|
| `backend/app/services/patient_record_medication_vocabulary.py:8`、`:13`、`:14` | route 中文表＋`iv drip/iv/im/po/ih/sc`；frequency `qd/bid/tid/qid/qod/qn/prn/st/q数字h/术前/术中`。无 ivgtt、中文每日次数。模块同时含剂型和等长全半角转换，不是规范概念库 | 将 route/frequency 获取改为接收快照的词法匹配入口；剂型与 `normalize_width:21` 不迁移 |
| `backend/app/services/patient_record_medication_projection.py:63`、`:85`、`:104`、`:111` | 药名/完整行判定与 parse_cell 后缀分词共用 ROUTE/FREQ；当前 route/frequency 是原文写法。只替换最终 normalized 会在上游已漏掉新词 | 名字过滤、完整后缀识别也用同一快照；保留原文、完整语法、冲突与余文 |
| 同文件 `:428`、`:513`、`:560`、`:582`、`:853` | `_usage`、叙述/麻醉候选及前置 route 定位也依赖相同常量，ASCII 有边界要求 | 表格和叙述同时传入快照；不能只改 parse_cell；参考来源不提升为完整性保证 |
| `backend/app/services/patient_record_facts.py:568` | 只由频次/途径组成的行不能作为药名事实；名单独立硬编码 | 共享纯 token 判定，保留 TABLE_ROW_UNMAPPED 语义，不能因词表扩大把非药医嘱当药物 |
| 同文件 `:801`（频次 `:805`、route `:817`）、`:876`、`:877`、`:898`、`:900` | 2026-10-04 后已有 `split_order_dose`，完整单元格后缀、倒序 route/frequency、route 单元格混合拆分；组合符号会阻止拼造 iv drip | 从快照供词项，保留完整后缀/组合符号/同 cell 约束；不按旧 CODE_MAP 的 831/832 简单替换 |
| 同文件 `:353`、`:654`、`:655`、`:491` | normalize 只处理数值/日期/原单位；验证模型 normalized 与宿主重算值完全相符；发布重验 stored fact | 证据验完后宿主附加术语结果；模型不能填写新语义元数据；发布/重验用 generation 固定版本 |
| `backend/app/services/patient_record_fact_table_rules.py:84`、`:98` | 续行又有独立短词表；时间/名称/其它列非空等规则控制是否续行 | 只共享词法识别，不放宽续行归属、跨行来源规则 |
| `backend/app/services/material_blocks/compute.py:10`、`:77` | 次/日固定 qd=1、bid=2、tid=3、qid=4、q12h=2、q8h=3、q6h=4、q4h=6、qn=1 | 消费命中频次的计算投影；保留时长、单位质量换算和体重选取行为；未知频次只禁 daily_per_kg，不删除有证据的单次计算 |
| `backend/app/services/table_supply_days.py:15`、`:32`、`:74` | **新漏项**：固定含 qm、qn、qod=0.5、q24h、部分中文写法；还独立解析“每日 N 次”“N 次/日、天、d”“qNh”（含小数） | 共享概念/时间结构与匹配状态；参数数字仍由解析器读取；参数化频次语法按固定版本注册，不把所有余文自动识别 |
| 同文件 `:110`、`:124` | route 正则＋药名/剂型判定注射，一次性支/瓶使用 ceil 的计算分支 | route 部分改用已确定的注射概念/属性；药名/剂型证据分支保持；模糊 iv 不据此采用注射容器公式；不扩大临床推断 |
| `backend/app/skills_runtime/prescription_review_engine/facts.py:209`、`:258` | 子串匹配；q24h→qd；ivgtt 会因 iv 子串落入 iv；未知返回前 40 字符 | 精确单元格/带边界 token 匹配＋明确未知状态；raw 完整保存，规范值不塞未知原词 |
| 同文件 `:799`、`:825`、`:837`、`:878`、`:966` | build_table_patient_facts 的频次/途径非空即计入“归一化”，未知也算成功；missing 同样判断非空 | 统计 matched 且足够细化的结果，unknown/ambiguous 为缺口，区分语义命中与可计算 |
| `backend/app/skills_runtime/prescription_review_engine/engine.py:749`、`:929`、`:1400`、`:1715` | qd/qn/bid/q12h/tid/qod 独立 multiplier，既用于实际剂量，也用于推荐 regimen 范围 | 统一调用频次计算投影；**病人频次**必须由匹配状态门控；**规则推荐频次**仍来自原临床资产，不能读取医院别名来改其含义 |
| `backend/app/skills_runtime/prescription_review_engine/json_parser.py:120` | freq_per_day 无频次时生成 N/day，旧 normalizer 不完整支持 | 保留原 JSON 数值出处，解析为 count/day 结构，不冒造原词 qd/bid；也纳入频次覆盖测试 |

### 1.2 硬编码仍存在，但本批不迁移的入口

| 当前文件:行 | 用途及排除原因 |
|---|---|
| `backend/app/graph/nodes/extract_patient_facts.py:25`、`:27`、`:32`、`:93`、`:854`、`:856` | 独立旧 PDF 药物抽取及药名前缀清理；不是病历中心 M4。包含频次、中文途径硬编码；Later，不能宣称“全平台已去硬编码” |
| `backend/app/services/grounded_extraction/current_engine.py:8` | 独立 grounded 候选抽取正则，route/frequency 嵌在整体药物语法中；Later |
| `backend/app/skills_runtime/rule_engine.py:89`；`backend/app/nlp/medical_ner.py:63` | 药名前缀清理、否定上下文；不是词值规范化；保持原规则 |
| `backend/app/tools/bind_evidence.py:96`；`backend/app/graph/nodes/retrieve_evidence.py:427` | 用药证据类型提示词，不是 frequency/route 识别率；不削弱证据校验 |
| `backend/app/graph/nodes/structured_reasoning.py:240`；`backend/app/graph/nodes/assess_findings_with_llm.py:393` | 引文用药 hint；不迁移为值别名匹配器 |
| `backend/app/services/patient_record_fact_table_rules.py:26`、`:35`；`patient_record_fact_text_rules.py:73`；`patient_record_structure.py:18` | 医嘱表头/文档名/类别，另一个维度；本批不借词库扩大结构识别 |
| `backend/app/skills_runtime/prescription_review_engine/table_parser.py:14`、`:57`；`backend/app/services/table_review_entry_service.py:16`、`:24` | 两套表头映射。旧 parser_preset.column_mapping 是表头别名列表，新 PPI 是坐标映射；都不是医院值别名表 |
| `backend/app/skills_runtime/prescription_review_engine/engine.py:41`、`:842`、`:868`；`data/ppi_dosage.yaml:44` | route 展示/推荐方案 exact compare、临床 allowed_routes。需消费边界适配，不能直接替换资产允许值；iv 临床代码兼容见第三节 |
| `backend/app/services/ppi_review_content.py:19`、`table_prescription_material.py:198` | 新 PPI 的 vocabulary_version 是**药名字典**版本，不是频次/途径版本，新增术语版本需独立命名 |
| `scripts/medication_order_safety_real_case_closure.py:66`；`scripts/grounded_document_real_comparison.py:63` | 验证探针自己的词表，不是产品已支持证明；需要时更新验收映射，但不据此扩大生产范围 |

剂量单位、体重、药名的 CODE_MAP 项属于第二批：`material_blocks/compute.py:11/:25`、`material_blocks/assembly.py:312`、`templates.py:66`、`patient_record_result_contract.py:158`、`document_retrieval_gateway.py:2295`、`query_priority_terms.py:165`、linearrag 字典和 medication_constants 均保持。CSV 中深圳“出院带药”、医保产品和 UCUM 也不进入本批。

## 二、核实项 2：存储、发布与版本快照

### 2.1 为什么不能直接塞现有配置/规则资产

- `backend/app/core/database_pg.py:713` 的 system_settings 只有 key、可变 JSON、updated_at/by，无不可变版本和引用关系。复用数据库连接/事务风格，**不把全部词库、历史、队列塞进一个 setting**。
- `database_pg.py:1227` 的 rule_collections 属于临床规则集合；`rule_asset_service.py:940` 要求有 published rule，`:958` 原地更新版本/hash/clinical_dictionaries。不能为词库捏造临床规则，亦不能因此保证旧发布仍可读。
- `database_pg.py:1672` 的事实 generation 已有 snapshot_json、input_hash，可承载固定词库与来源上下文；`:1710` 的事实 payload_json 可附加术语结果；无需为每个事实新增一套业务表。
- PPI `general_runs.inputs_json` 中 `_table_review` 与 `workflow_v2_iteration_items.frozen_input_json` 已持久化材料（`table_review_service.py:110`、`:118`，`workflow_v2_iteration_store.py:77`）。复用现有冻结边界，不建新运行系统。

### 2.2 最小新增存储（均在现有 PostgreSQL）

建议四张专用表；这是计划中明列的必要新增，不是现有平台能力。具体 DDL/迁移在用户批准实现后冻结。

| 建议表 | 最小内容 | 为什么现在需要；若不做 |
|---|---|---|
| `terminology_scopes` | scope_id、kind(public/hospital)、经人工批准的来源医院名称匹配键、draft_json、revision、active_release_id、updated_by/at | 一张小表同时承担医院命名空间和两维度草稿，不新增完整组织管理系统。缺它无法隔离医院和并发编辑 |
| `terminology_releases` | release_id、scope_id、base_public_release_id、schema_version、matcher_version、effective_payload_json、content_hash、published_by/at | 发布完整有效概念＋别名＋来源快照，只追加不覆盖；缺它旧运行无法复现 |
| `terminology_candidates` | candidate_id、scope_id/unknown-source、dimension(frequency/route/待分类)、raw_text、match_key、status、suggestion_json（本批空）、review revision/by/at、decision/reason、draft alias/release 关联 | 审核聚合、拒绝/歧义/草稿/已发布状态；缺它新词无人工闭环 |
| `terminology_occurrences` | 候选 FK、来源 owner、version_id/parse_run_id/generation_id、document/unit/page/row/cell/span 引用、原词 hash、parser/matcher/release、唯一 occurrence key | 精确计数、重跑去重、按文档 ACL 过滤出处。独立表避免同一候选混合多位上传者的患者资料后越权 |

不单建概念/别名行级数据库、发布事件总线或 Redis 缓存失效服务：本批只有两维度、草稿以小型 JSON 在 revision 锁内更新，发布保存完整内容即可。概念定义在审核过的种子数据中；医院只增改 alias，不能改概念计算语义。如规模证据证明 JSON 已成为瓶颈，再议行级表。

发布事务：校验草稿 revision 与 base → 校验目标概念/歧义/标准保护/来源 → 写不可变 release → CAS 更新 scope.active_release_id → 标记相关候选 published。任一步失败回滚；相同草稿哈希重复发布幂等。停用只影响下次 release；旧 release 和原 occurrence 不删。单靠应用名为“immutable”不足，存储接口及 DB 权限/约束必须保证无更新覆盖路径。

医院 release 内包含所基于公共版本的有效词表；公共新版不自动改变已发布医院快照。管理员显式选择新公共底座、审核冲突、再发布该院新版。这样无需在每个匹配点拼接实时可变数据；医院公共版本滞后在界面提示。公共别名提升流程仍 Later，本批只维护批准的公共种子和院内别名。

每个**新运行边界**只读一次 active_release，之后所有步骤用 release_id/hash 固定快照。缓存只按不可变 release_id/hash 缓存，不永久缓存“医院→当前版本”；新运行查询 DB 发布指针，因此无需重启，也无需新增服务。release 不存在或 hash 不符为可见缺口/失败，不回落最新词表。

### 2.3 原词到规范概念的最小返回结构

拟定宿主结果（接口名为设计建议，不是已有机制）：`raw_text`、`dimension`、`status`、`concept_id`、`standard_mappings[]`、`scope_id`、`release_id/hash`、`matched_alias/source`、`source_span_ref`；frequency 另有 `timing`。status 区分 `matched / unknown / ambiguous / broader_only`，空字段属于 missing，不与 unknown 混为一类。

M4 当前 `patient_record_fact_schema.py:95` 的候选 normalized 是 `dict[str,str]`，不能往里面直接塞 timing 嵌套对象。事实保留原 fields，规范字符串可附加到宿主 normalized；详细状态/timing/ref 放宿主返回与持久化 payload 的独立 `terminology` 字段。模型候选 schema 不开放该字段，重验时从固定快照重算；compact 明确保留必要状态与原写法，避免类型不兼容或模型自行填写语义。

`enrich_cells` 当前 `patient_record_facts.py:893` 会 pop 混合 route 单元格，再只留下匹配到的部分，`:903` 把余文标 unclear。实施必须在破坏性拆分前保存原单元格及出处，未识别余文作为宿主 raw/observation 附加数据保留；不能等 validate_fact 后扫描已有 frequency/route 才补救已丢失的词。新元数据不自动获得原文证据资格。

- 频次 timing 至少分 `count_per_day`、`interval_hours`、`alternate_day`、`nightly/morning/bedtime`、`as_needed`、`once_now`、`event`、`weekly`。每日次数是宿主计算投影，可为 null；qod=0.5 只标为跨日平均。weekly、Hs 等被识别不等于每个消费者支持计算。
- route 内部 ID 区分 oral、iv_drip、iv_injection；国标 404 是上位概念，不决定注射方式。泵入、管路冲洗、造影用等不能直接映射静脉：保留 administration_note/方式信息或 broader_only/待分类，不能伪造解剖途径。
- 固定词项用数据驱动，ASCII 全词边界、中文最长匹配；一个单元格存在多个不同候选则报冲突，不用首个覆盖。参数化 qNh/每天 N 次是版本化语法，数字依然由解析器识别，结构化数值不伪造国家 code。
- 保留 `normalize_width` 的等长映射边界。匹配键压缩空白/大小写不影响原文字符串和位置；需要跨空白匹配时提供字符 offset 映射，禁止拿压缩后的下标直接定位原文。
- 标准确列值不得被院内 alias 改义；院内别名仅在确认 scope 内生效。院内约定与公共别名不同义时必须展示冲突并人工明确其局部覆盖范围；同 scope/同上下文多目标不得发布，不能靠遍历顺序决定。
- 本批只允许明确值字段或完整医嘱后缀的上下文；任意 regex 别名、按历史时刻选择规则、泛化跨段落推断均不做。

## 三、核实项 3：医院身份与第一批种子决策

### 3.1 代码中确实有什么

`patient_record_identity.py:23` 有 `hospital`、`source` 两个 identity 字段，`IdentityValue:31` 是字符串，`:136` 的自动医院标题规则只认特定中文“医院”标题，不保证跨院召回。`api/v1/patient_records.py:606` 仅要求至少一个患者编号，**医院不是必填**。新就诊时 `:623` 将 hospital/source 写入 `encounters`，追加时 `:618` 不更新该汇总字段，但 `:636` 对每个 version 留下 confirmed_values_json 与确认人/时间。

`database_pg.py:541` 的 encounters.hospital/source 都可空，没有 hospital_id 外键；`:600` 是上传版本的人工确认记录；hospital 没有存进 encounter_identifiers（API `:629` 只存编号/次数/日期）。不能把编号表、品牌 institution_name、登录用户部门或 encounter_id 当来源医院。

### 3.2 本计划推荐、需随计划确认的三项

1. **医院来源：**优先读该 `version_id` 的 identity_confirmation 中人工确认 hospital，冻结 confirmation_id、raw hospital、匹配 scope_id。只有与管理员批准的名称键精确对应才启用医院 alias；空/多个矛盾确认/无法对应时只用公共快照并显式提示。encounters.hospital 只作提示和核对，不能在追加场景覆盖上传原始来源。此设计不重写现有就诊合并逻辑。
2. **谁能确认：**不是凭“药师”职业文字授权。现有 `api/deps.py:261` 角色只有 viewer/member/admin，另有 `:293` 的 `is_clinical_reviewer` 能力。推荐 admin 管理医院 scope 与发布；admin 或具 is_clinical_reviewer 的非 viewer 用户确认候选/编辑院内草稿。不是自动新增 pharmacist 角色。证据仍受患者 ACL 限制；临床审核能力不等于可看所有上传者病历。
3. **种子：**国标 26 route＋14 frequency 记录作为基础概念；安全审查后的现有写法和用户明确示例作为独立公共别名种子；3 份样例的新增写法经人工确认后进入该院 overlay。现有代码词项不是已经临床批准的依据，不原样搬入。

第一批种子必须处理：`q24h→qd` 禁用；`iv→iv_injection` 不默认启用（发行方表虽列 iv=静注，也不能覆盖用户底线）；ivgtt→iv_drip；po→oral；st/prn 无固定次数；qod 保留隔日语义；qn、qm 与 Hs 不因日次数相同合并。未知为“其他”或泵入为静脉的映射不允许。

CSV 读取 UTF-8 BOM；code 按字符串保留 01/09，不作为 int。来源版本、文件哈希、表号与许可逐条保存。基于研究提取表的种子引用：

| 表 | 行数 / SHA-256 | 使用 |
|---|---|---|
| `national_frequencies.csv` | 14 / `97a93508689d123f0b6933106c28f69fc874ecb9c8b83b5de1cbf3ba01af6e0b` | WS/T 364.12—2023 表48，CV06.00.228 |
| `national_routes.csv` | 26 / `fba2ab7bd217237a90eebc8f4e182dc23e44a202a91fdbaad29425894743b7e5` | 同标准表2，CV06.00.102；含上位项 |
| `hl7_timing_codes.csv` | 16 / `c3c8ecd95c4aa2337ba86838a208d4b03405cbdaeca390ae5c9b381ef954dbe8` | 来源 5.0.0 的国际补充，不能伪造中文国标 code；本批仅选必要概念，不全量扩充匹配别名 |
| `publisher_medical_abbreviations.csv` | 10 / `8eb408a0fb9b4aba3fb5a07552d4218dd878e193213cacd5ae4a30e61c3570bd` | 候选出处；iv 解释冲突必须剔除默认种子 |

公开下载不等于整份标准可再分发。保留来源/版权说明，生产包只带审核所需术语事实与元数据，不复制全部原 PDF；再分发许可的具体选择在种子审核时解决。医保四表校验冲突与剂量/体重不影响本批，但不得混入生产种子。研究目录继续只读，实施时产出 repo 内独立种子，不让生产依赖个人 home 路径。

### 3.3 临床代码兼容冲突的处理

旧 PPI 临床资产把 `iv` 作为静脉注射规范码（engine.py:41 和 ppi_dosage.yaml:45），新词库内部使用 iv_injection。不批量改这些临床资产或编译包：在旧引擎边界 **仅对确定 matched 的 iv_injection** 投影为既有 clinical code `iv`，同时保留内部 concept_id、原词、匹配状态。裸原词 iv 在未知医院语境下不会走此投影。iv_drip 仍投影为 iv_drip。

类似 q24h 只保留 interval_hours=24；若现有临床 allowed_frequency 只有 qd，不能自动当作同一推荐方案。计算可得 1/day；规则是否等价需单独临床确认，本批宁可显示“不支持本规则判定”而不改规则。识别成功不承诺临床判定支持。

旧引擎还需要**实际规则门控**，不能只把未知 normalized 改成 null：`engine.py:1785/:1804` 是直接 not-in 判断，null/空串仍可能触发 route/frequency 不允许的 finding。只对 matched 且足够细化、已有临床码支持的输入执行依赖它的规则；未知/歧义/上位项列入 patient insufficient_facts 与相应规则未判断信息，报告不能将“没有 finding”解读为已通过。已确定的给药概念确实不在允许值中时仍保留原违规则。qod 平均次数只用于明确的平均供药计算，不当作某天实际日剂量与临床日剂量阈值比较；这项预期差异须在 S6 报告单列。

## 四、核实项 4：待审队列与最小审核界面

### 4.1 收集与写入边界

只记录实际出现的未知/歧义原词，聚合键为来源 scope＋维度＋原词（保留 raw 变体与独立次数；match_key 可用于展示归组，不能丢掉原词）。出处只存引用与必要的短词，不复制整页/病历、患者名、全文到日志或导出。

频次/途径独立字段未知可直接归类；混合余文无法可靠分维度时先列为“待分类的用法余文”，不冒称 route/frequency 已找到。人确认维度和 span 后才可生成 alias。原有失败/未覆盖表格行、no_fact、未解析 suffix 单独列在覆盖缺口；不能只扫描成功事实。缺口无法确定具体术语时不乱造生词。

**不能在现有只读服务里 INSERT：**`patient_record_medication_service.py:24` 强制 repeatable-read/read-only；`patient_record_medication_tool.py:39` 自开只读事务。纯解析返回 observations，写入由部署收集命令或 M4 事实处理的写事务协调者负责。新 generation 的确定性识别过程产出 observations，连同 work result 持久化/幂等入队；未生成事实的原用法余文也可记录。只读运行发现的额外缺口展示出来，由收集/后续处理纳入队列，不为“自动收集”破坏读事务。

复用现有事实 worker 的协调/租约边界，必要插入点是 `patient_record_facts_storage.py:138` 工作检查点与 `:170` 发布事务；不让模型线程写 DB（`:205`）。收集计算在短事务外进行、结果带固定 source hash，写入前检查版本/租约；唯一 occurrence key 保证重试与部署重跑不累计假次数。候选存储失败为可恢复可见错误，不悄悄丢事件，也不因此把未经校验的事实发布。

拒绝保存理由；后续同词新增出现只增加出处/次数，不自动变成批准。人工 approve 进入 draft，**发布以后**才参与匹配；停用/修改已发布 alias 生成新 release。发布后用该 release 重新匹配已有候选，只更新当前审核视图，不改历史 observations 或旧结果。

### 4.2 复用到什么程度

建议新增一个小型 `/vocabulary` 管理页，复用 `(admin)/rule-assets/page.tsx:14` 的 Header/Main、PageSectionCard、Table、Select、Dialog、Toast 与分页/批量选择样式；不改规则资产数据语义。admin-settings/page.tsx:630 是模型/重排/网络/文档等设置 Tab，放完整患者出处审阅工作流会混入模型设置且妨碍审核者权限，不建议挤进去。

页面仅四块：来源医院与当前版本；别名草稿（增改/停用）；待审列表（原词、维度、次数、可访问出处、目标概念、理由；逐条/选中同目标批量确认/拒绝）；发布预览（新增/改义/停用/冲突差异＋版本）。不是一键自动接受模型建议。

拟定 API（新设计，不声称已存在）：概念查询、scope/草稿读取与 revision 编辑、候选分页与 batch decision、发布及版本读取。API 复用 `get_db/get_current_user`、现有响应 envelope；发布/管理医院 scope admin-only，候选确认用上节能力校验。批量决定携带 candidate revisions，任一漂移返回 409，不部分静默成功。

导航仅添加这个页面所需入口与授权声明，复用 `sidebar-data.ts:95` 的资产入口模式和 `frontend/src/lib/product-capability-registry.json` 注册方式；不重构能力目录。普通用户只查看批准词表及自己有权看的出处；审阅者也按 `patient_record_access.py:21/:32` 检查每个版本；admin 当前规则可读全部，沿用既有规则。聚合次数按可见 occurrence 计算，不能用全院总数泄漏不可读患者资料。未来跨所有上传者集中药师审核若需要额外患者授权，是独立权限决定，本批不自动授予。

## 五、核实项 5：部署收集工具（不重新识别文档）

拟新增 `scripts/collect_hospital_vocabulary.py`；输入一份显式 version_id/generation_id 清单、执行用户、源医院 scope 或 unknown-source。默认 dry-run 导出结果；人工选择写入候选需显式 `--record-candidates`，不批准/发布 alias，不运行 OCR、结构模型、事实模型或新 LLM。

读取路径复用：`patient_record_facts_storage.py:39` 的已解析页/IR/结构读取边界，或 `patient_record_medication_service.py:24` 的固定 generation snapshot（`:37` 中 units/documents）；成功事实来自 encounter_facts/sources。每份输入先 ACL＋file/parse/artifact hash 校验；pin generation、医院确认引用和待检查 release。全部使用现有整理/转录结果。

工具做的是**对已有文本的确定性词法盘点/词库匹配**，不是重新识别图片或重新生成事实。优先列出已证据验证的 route/frequency fields，再从已映射用法单元格与原转录中按现有完整后缀/续行边界补收集；不能依赖新词库先识别成功才进清单。对结构无法划到字段的内容输出“未覆盖/待分类”，不任意从病程切词并称全部频次。

输出两部分：

1. 明确字段/可定位候选：医院、维度、原词、出现次数、matched/unknown/ambiguous/broader_only、当前概念、出处引用、人工决定、词库/解析器版本。
2. 覆盖清单：请求的版本/页/医嘱行数量、处理成功/缺失结构/缺失 generation/损坏 artifact/待分类余文数量、跳过原因。只有目标输入全覆盖才能称“这批已整理字段的全部写法”；不能承诺全文自然语言写法已经穷尽。

unknown-source 不跟医院 A 聚合。人工指定医院不是静默替换系统身份：需记录管理员确认依据/override，在本次收集批次冻结；不改病历 identity。PPI Excel 不在病历 identity 链中，默认公共；要用医院 alias 须有管理员确认的来源 scope 输入并冻结，不能推断文件上传者所在院。第一批真实部署验收仍只用指定 3 份病历，另用合成表验 supply-days。

dry-run 不写 DB；record 模式只写 candidates/occurrences。相同 occurrence 重跑次数不变；新的 generation 同一物理词位置不当“又出现一次”，另记录观察版本。统计键优先 version＋parse_run＋物理 cell/span＋dimension/raw hash，generation/matcher 是观察履历；不同原文 parse 版本在报告分开展示，不累计成患者真实出现次数。

## 六、核实项 6：接线改动清单与版本冻结细节

### 6.1 实施文件清单（不是本轮实际 diff）

新增文件没有既有行号，以“拟新增”明确区分；既有 file:line 是本轮核实的接线锚点。实施前重新核对 HEAD/哈希，发生外部改动重读，不把此清单当无条件 staging whitelist。

| 实施文件/锚点 | 预计修改与必要性 | 所属切片 |
|---|---|---|
| 拟新增 `backend/app/services/terminology_vocabulary.py`、`backend/app/data/terminology/frequency-route.v1.json`、种子 manifest | 纯解析/快照 loader/计算投影＋来源与版本；消除重复表，不依赖 home | S1 |
| `backend/app/services/table_supply_days.py:15/:32/:110` | 首个消费者；频次与 route 使用同一 seed，单位/包装/ceil 算法保留 | S1 |
| `backend/app/services/table_prescription_material.py:37/:176/:198` | 显式传 snapshot；结果与各 prescription 保存独立 terminology_ref（不能覆盖药名字典 vocabulary_version） | S1 |
| `backend/app/services/table_review_service.py:58/:86/:128`；`workflow_v2_iteration_store.py:77`（优先复用 JSON，不必改表） | 创建/预览固定术语版本，revalidate/read_material 按 marker 原版本重建；新旧材料适配 | S1、S2 |
| `backend/app/core/database_pg.py:713/:1672` 附近及 init_pg_tables 迁移入口 | 新增四张专用表/唯一约束/幂等迁移，不修改 `.env`；事实 payload/snapshot 复用 | S2、S4 |
| 拟新增 `backend/app/services/terminology_vocabulary_store.py` | scope 映射、draft/release/CAS、按 release_id 读取；后续候选持久化 | S2、S4 |
| `backend/app/services/patient_record_identity.py:23`、`api/v1/patient_records.py:636` 为只读依据 | 新 store 读取确认记录、映射 scope；默认不改 identity 写入/合并代码 | S2 |
| `patient_record_facts_storage.py:28/:63/:131/:195/:219` | 创建时固定医院/词库、hash 包含版本；resume/发布重验按 job 原 snapshot 计算 | S3 |
| `patient_record_facts.py:129/:491/:549/:654/:801/:840/:943/:1078`；`patient_record_fact_table_rules.py:84` | work 带快照，词法共享，normalized 宿主产生，重验同版本；保留 field_spans/组合符号/覆盖率门 | S3 |
| `patient_record_medication_vocabulary.py:8`；`patient_record_medication_projection.py:63/:85/:513/:560/:853` | 共享 seed/snapshot token；raw＋附加规范结果，保持药名判断、行/源角色/断言 | S3 |
| `patient_record_medication_service.py:24/:139/:151`、`patient_record_medication_contract.py:13/:54` | 固定快照参数、list_id/hash 与术语版本绑定，升级/兼容结果契约；仍只读 | S3 |
| `patient_record_run_context.py:12/:45`、`patient_record_chat.py:113`、`patient_record_medication_tool.py:31/:124` | 病历技能运行与普通病历对话均 pin 术语/投影模式，沿源 generation 取值；compact 传状态不丢 raw | S3 |
| `material_blocks/assembly.py:23/:27/:375`、`material_blocks/compute.py:10/:77` | 确保缩减清单仍携带 frequency normalization/status/ref；计算只消费已命中数据 | S3 |
| 拟新增 `scripts/collect_hospital_vocabulary.py`；`patient_record_facts_storage.py:138` | 部署盘点/增量 observations 去重写入、只处理既有输入 | S4 |
| 拟新增 `backend/app/api/v1/vocabulary.py`、对应 schemas；`backend/app/main.py:476` 路由注册区域；`frontend/src/lib/api.ts` | 最小审核/发布端点与类型，既有认证/响应机制 | S5 |
| 拟新增 `frontend/src/app/(admin)/vocabulary/page.tsx` 及局部组件；`sidebar-data.ts:95`、产品 capability registry（必要的页面条目） | 可供指定审核者使用的维护/批量确认界面，不改变规则资产页面 | S5 |
| `prescription_review_engine/facts.py:209/:258/:799/:837`、`engine.py:749/:1400/:1715/:1785/:1804/:1911`、`json_parser.py:120` | 旧审核的状态/metric/临床兼容码/计算统一；未知规则门控与未判断摘要 | S6 |
| `graph/nodes/extract_table_facts.py:34/:41`、`review_service.py:1776` 选中运行 snapshot 边界、`graph/state.py` | 旧表审核 host 选取并持久化术语 ref，node 传给 facts；不在纯引擎临时查询 DB | S6 |
| `graph/nodes/generate_table_batch_report.py:162/:387/:423` | 旧审核报告保留 frequency/route raw 与状态、未判断缺口，不能只有规范串而丢掉原写法 | S6 |
| 拟新增/扩充第八节所列测试、轻量收集/对比报告 | 分别证明语义、存储、入口接线和真实结果；不伪造测试已通过 | 各片 |

以上 Now 接线会触及既有宿主运行/产品界面，理由与边界已明确；没有扩大为新 runtime、Artifact 系统或通用治理协议。若实施需要修改 Skill 源配置/编译包、增加新 capability mechanism 或全局部署政策，须停在该扩展前按 AGENTS.md 另行提交接线方案；本计划不默认授权。

### 6.2 固定版本不是“记录一个版本号”就完成

**M4：**schedule 创建 generation 时取一次 scope/release，把完整 ref（必要的有效快照或可保留的 release FK）、identity_confirmation_id 和 matcher_version 放 snapshot_json/work；input_hash 纳入这些值。`manifest` 需要分“创建新任务选当前版本”与“验证已有任务使用其固定版本”。当前 commit/resume（`:131/:195`）若仍读最新版本重算，会错误 supersede 在途任务；必须给它们 pinned snapshot，不忽略原文件/结构真正的漂移。发布前的 `revalidate_stored_fact` 也用同一个固定上下文。词表发布不主动 schedule 所有老病历。

**用药清单 / L7 / 病历对话：**generation 固定术语。新 run/context 从所选 generation 继承 ref，不用最新医院词表补齐旧事实；希望套用新版时显式新建处理 generation 后再运行。list_id 除现有 stable＋projection version＋drug catalog_ref（service.py:151）外包含术语 hash，compact 不丢状态。材料计算消费这个 ref 的结构化 timing，不再次查询当前词表。旧 run/context 没有术语标记走明确 legacy projection，不在读取时按新 seed 改写；保留必要旧函数为历史适配，不能在实现统一后全部删除。

**新 PPI 表审核：**prepare 时固定术语 ref，preview material_hash 含它；初次 freeze 的 marker 保存 ref，各 frozen prescription 也带 ref。`:155` 重建材料必须传 marker 固定版本；不能因 alias 发布就 drift。原文件、坐标、知识/模型当前安全校验保持。旧 marker 缺 ref 使用明确 legacy 算法；遇到未知 legacy 版本失败说明缺口，不猜一个旧版本。已保存结果读取保持原样。

**旧确定性表审核：**在 review 创建的宿主 snapshot 边界固定 ref，再通过 state 给 extract_table_facts；不能在 facts.py 每行读最新 DB。临床允许码由匹配结果边界转换，规则推荐值不是医院文本，避免输入和规则互相污染。

“旧版本重放”指固定原词库/解析器与同一转录输入的**确定性解析和计算**可复现，及已保存结果可读。模型输出的逐字再现不由词库保证；原文件权限/知识版本/模型健康的现有 revalidate 仍可能阻止重新执行，本计划不放宽它们。本轮只能确认这些持久化位置存在，不能声称所有历史行已经具备可重放信息。

## 七、实施切片顺序（每片都能单独验收）

按 S1→S2→S3→S4→S5→S6→S7。不是先建整套管理 UI 再找消费者；每片通过自己的离线/存储用例才进入下一片。第一批完成指全部切片闭环，S1 完成不能对外称跨医院词库已上线。

| 切片 | 可交付内容与独立完成条件 | 为什么现在做 / 延后影响 |
|---|---|---|
| **S1：版本化词库＋seed＋一个消费者（supply-days）** | 审核 seed、纯 matcher/timing/计算投影；仅 compute_supply_days 接入；table material/marker 携带固定 seed hash、历史 legacy 适配。离线证明中文频次/ivgtt、st/prn 拒算、qod平均标签、原数量/单位/包装与注射 ceil 不退步；发布指针暂不开放 | 同一纯函数覆盖两维度且不依赖患者模型，最短验证底线的方法；不同时迁移 M4/旧引擎 |
| **S2：医院 scope＋草稿/不可变 release 存储** | scope/release 表、人工名称映射、draft revision/CAS/publish、种子导入幂等；S1 消费者可从宿主传院内 release，来源不明仅公共。用 PG 合成两院数据验证隔离、并发发布、无重启新运行可见、旧材料重建一致 | 没有真实快照发布，后续接线只能做静态词表；先把版本与身份封住 |
| **S3：M4＋用药清单＋material blocks 成组接线** | facts 创建/恢复/发布固定版本；所有拆词/续行与两条 projection 分支；list/context/compact 保留 raw/状态；每日量消费已命中 timing。仅录制/合成输入离线回放，不新增模型调用。逐项验证原 spans/覆盖率/分组/来源策略与历史适配 | 这三者依赖同一病历链，拆成互不一致的发布会在上游漏词/下游重算；成组是必要耦合，不迁移单位/体重 |
| **S4：部署盘点＋待审/occurrence 存储＋增量收集** | 默认 dry-run 工具、明确覆盖缺口、record 幂等、处理中的 observations 写入；合成资料证明成功/失败/余文均不消失、重跑不重复、未知不计算 | 只查成功事实会漏掉目标问题，缺这个闭环管理员无从知道要维护什么 |
| **S5：最小管理/批量审核界面** | scope、草稿/停用、pending 列表、批量确认与发布差异；现有 admin/reviewer 能力和出处 ACL。浏览器证明批准→草稿→发布→新运行，旧运行不变 | 用户已定“无需改代码、人工批量确认”；API-only 不能满足此目标。到此可完成病历侧部署闭环 |
| **S6：旧 prescription_review_engine 接线** | facts normalize/metric、engine multiplier、JSON N/day、宿主固定 ref、iv 临床码 adapter 与 raw 报告；只跑其确定性回归，临床资产及编译包不修改 | 不接则旧路径仍误认 ivgtt/统计未知为成功；这属于当前目标，但与新 PPI 不互相冒充 |
| **S7：3 份样例收集与小规模真实验收** | 在有授权的本地运行中 freeze 输入/版本/基线；dry-run→人工批量决定→发布→明确新 generation/运行；做病历整理＋L7 对比，新 PPI 另用合成表与保存材料对比；列出命中提升与缺口 | 离线匹配不能证明原病历链改善；不启动大 benchmark，也不切换模型或扩大样例 |

S1-S6 过程中需要的精确 seed 映射（公共来源和现有词项冲突）随 plan/seed 审核确认，不把临床语义选择藏在代码默认值。各片停用/回退只改变新运行选取版本与入口模式，旧 release 永久保留；不得通过删词库、改旧 marker 或重算历史实现回退。

## 八、测试计划（均尚未执行）

本轮只做静态阅读/CSV 行数哈希检查，没有运行应用测试、访问生产 DB、启动服务、调用模型或浏览器。以下是实施后的验证要求，不能引用为通过记录。

### 8.1 纯语义 / S1

- 正向：每日一次、每日1次、1次/日、qd→qd；每日两次/bid→bid；q12h 保留 interval=12；静滴/静点/ivgtt/静脉滴注→iv_drip；静注/静脉注射→iv_injection；po/口服→oral。
- 边界：bid 与 q12h、qd 与 q24h concept/timing 不同但适用计算倍数相同；ivgtt 不匹配 iv 子串；裸 iv ambiguous；“静脉注射或静脉滴注”仅上位，不猜细分；`pivot`、药名中的 po/bid 字母、多个途径/频次、带按需条件的复合单元格不能首匹配成功。
- 非固定：st/prn/必要时/术前30min/术中都不得产生 daily_dose/supply 固定除数；qod 只 average；qm/qn/Hs 有不同事件语义。未知与真实“其他”不同；missing 与 unknown 分开。
- 参数化：qNh、每 N 小时、每日 N 次、N 次/日、JSON N/day 的数字由语法处理并保留 raw/出处；负数、零、乱码、混合两种频次、未登记语法不算 matched；参数频次没有国标码时留空。
- Unicode/原文：全半角、混合空白、中文同 cell 换行仍可追溯原 offset；不拼跨 cell、跨行、跨数字；组合符号中断 iv drip 不拼造。
- supply-days 延续 `test_ppi_review_s1s2.py`、`test_ppi_review_s3s4.py:17` 的数量/规格/包装/跨量纲拒算/注射容器 ceil；已有 qm=28、qn=28、qod=56 与 st/prn gap 的预期明确保留，qod 附加平均语义。路线无法确认且容器公式取决于路线时 gap，不静默走分数容器计算；药名已明确注射剂的原分支可独立保留。单位换算不迁移，只检查无附带变化。

### 8.2 存储 / S2、S4、S5

- 临时隔离 PG 数据：seed 重复导入幂等、代码前导零、release hash、不可变写入、draft CAS 409、并发发布单一 active pointer、事务失败无半发布。
- 两院同词不同目标；A 发布不改变 B/unknown-source/公共；标准词改义阻止发布；公共底座升级不静默改院内快照。
- 两个上传版本医院不同、医院空、追加后汇总 hospital 仍旧、manual 来源确认缺依据、未登记名称、PPI 表无医院：均测试实际选择与 fallback。
- approve 但未 publish 仍不能匹配/计算；reject 后新增 occurrence 不变 approved；stop alias 只影响新 release；模型 suggestion 无正式词库写权限（本批根本不启用模型建议写接口）。
- 重跑、失败重试、另 generation 同源词位置不重复计数；损坏 artifact 和无结构行显示缺口；dry-run DB 零写入，record 仅两张队列表写入；queue 失败可恢复不吞掉。
- viewer/member/clinical reviewer/admin 权限矩阵；未读授权的文档在详情/短片段/聚合次数均不可见；inactive、chat_first 等沿原 patient_record ACL 失败；候选信息不写患者全文日志。

### 8.3 病历入口 / S3

扩充 `test_patient_record_medication_projection.py`、`test_patient_record_medication_service.py`、`test_patient_record_medication_tool.py`、`test_patient_record_facts.py` 及命中拆分/续行的 fix 系列、`test_patient_record_facts_storage.py`、`test_patient_record_run_context.py`、`test_patient_record_material_compute.py`；按修改函数选择相关既有测试，不盲跑所有 fix 文件。

必须覆盖：parse_cell 与 _usage、药名判定、续行、split_order_dose、新 route 识别但不合并分组/断言、非药医嘱不变药、field_columns/field_spans 门不松动；未知值保留且非 matched；compact 后 still raw/status；单位/时长/体重选取原行为不变。

并发发布于 generation pending/running、工作重试、发布重验、run 恢复、分页下一次调用之间：同一任务仍使用 V1；新显式 generation 用 V2；V1 list_id/hash/计算稳定；真实内容漂移仍失败。历史无 ref 的状态不会被新词表改写。此处用已记录模型响应/合成 fixture，不能把未来模型调用计入离线验证。

### 8.4 两条 PPI / S1、S6

- 新表路径：`test_ppi_review_s1s2.py`、`test_ppi_review_s3s4.py`、`test_table_review_pg.py`；prepare_table_prescriptions→marker→frozen_input→revalidate 按原 ref 重建；preview 后词库发布的差异需重新确认新预览或沿原版本，不静默切换。未知频次 supply gap；未知 route 缺口不自动产生临床不合理结论。
- 旧表路径：`test_prescription_review_engine_v0.py`、相关 `test_ppi_table_batch_*`、`test_ppi_indication_and_sup_scenarios.py`。未知不计 normalize%，也不能因 null not-in 误触发“不合理”或因无 finding 被报告为已通过；ivgtt 为 iv_drip，matched iv_injection 才投影 clinical iv，裸 iv 需人工；dose allowed 值不扩大；q24h 不自动获得 qd 临床准入；JSON N/day 与正规频次拥有一致计算状态；qod 平均不充当某天实际日剂量。
- 两条路径共享输入的语义匹配结果/每日次数一致；输出临床规则允许码、raw、供药天数各自验证，不能只比较最终“合理”个数。

### 8.5 UI 与 3 份真实样例 / S5、S7

UI 用局部 DOM/API 测试验证批量选项、revision 冲突、无权限按钮/服务端拒绝、批准未发布提示；浏览器验证真实“收集→选目标→批量确认→发布→新运行读取”链。真实资料导出仅用去标识的引用编号/词项，详情通过已有权限页面看。

基线包冻结：当前代码 SHA、3 份输入的 file/parse/generation/structure 与医院确认来源、现有 projection/ruleset、词库/模型及已有输出、人工频次/途径清单。旧识别器基线按人工相同分母重新计算，不能拿旧引擎的非空百分比直接对比新指标。

验收报告分别列：字段覆盖、正确命中、未知、歧义、误识别、可计算数量与 gap；每次/每日剂量与时长/供药天数的逐项差异；来源/证据/原词有无变化。可判断样例误识别=0、正确已识别不退步；安全语义纠正（如裸 iv、q24h）单列为预期差异，人工确认，不能当漏识别回退旧错误。L7 真实输出还需人工核对，词库正确不等于模型报告正确。

本计划不授权发起真实模型运行；S7 在用户批准实施和对应真实验证范围后执行。不切默认模型、不改全局政策；无可访问样例/录制响应时明确缺口，不自造“已过真实验证”。

## 九、骨架与当前代码的冲突、风险和停止条件

| 冲突/风险 | 证据 | v1 处理与影响 |
|---|---|---|
| 骨架称“两条解析路径”，容易漏新 PPI 与 M4 续行 | compute.py:10；facts.py:801；table_supply_days.py:15；旧 facts.py:209 | Now 列出完整消费链，新旧 PPI 分开；首片仍只有 supply-days 消费者 |
| 骨架只说“医院字段”，代码无稳定 ID且可空，追加不更新汇总 | database_pg.py:541；patient_records.py:618/:636 | 用 version 人工确认→批准 scope，不采用登录机构/患者 encounter ID；未知只公共 |
| 老调研 facts 的 826/831/832 已过时，M4新增完整后缀/组合保护 | patient_record_facts.py:801/:829/:876 | 保留新语法和证据门，用当前函数边界接线；不机械替换旧正则 |
| 已有 PPI vocabulary_version 看似可复用，实为药名字典 | table_prescription_material.py:198；ppi_review_content.py:19 | 独立 terminology_ref，不能覆盖现有药名字典审计 |
| 原 normalize 未知也返回非空、ivgtt→iv、q24h→qd | prescription facts.py:223/:252/:266/:837 | 状态门控和精确匹配；兼容的是明确临床码，不保留错误映射 |
| 未知规范值设空后，旧规则仍可能把空值当作不允许；跳过又可能被误读为通过 | engine.py:1785/:1804；generate_table_batch_report.py:387 | 在依赖该字段的规则处门控，并保留未判断/insufficient 信息；不是只修改 normalizer |
| qod、qm 在 supply-days 有已写回归，但 material compute 不含 | table_supply_days.py:15；test_ppi_review_s3s4.py:20；compute.py:10 | 同一识别语义，按消费者适用性选择投影；qod 为平均值，material 本批不扩展其每日量算法 |
| 直接取最新词库会制造输入漂移/改变旧结果 | facts_storage.py:131/:195；table_review_service.py:155 | 创建与恢复 API 分开、旧 ref 固定；测试在途发布而非只查历史 version 字段 |
| 用药清单是只读即时投影，不是现成写入生词的地方 | medication_service.py:24；medication_tool.py:39 | 纯函数返回 observation，由处理协调者/收集工具写；不新增 read-time 隐式写入 |
| “全部写法”从成功 facts 得不到，全文未知词也不能无模型穷尽 | medication_service.py:41/:144；projection.py:126；facts work outcomes | 扫已转录的映射 cell/余文，报告未覆盖结构和待分类项；不把模型猜测补成已识别 |
| 指定药师缺完整角色且不能自然跨用户看病历 | deps.py:261/:293；patient_record_access.py:32 | 复用 is_clinical_reviewer＋ACL；额外跨用户患者授权另行决策 |
| 全覆盖去硬编码会跨入旧 PDF抽取、检索/证据、单位/体重、Skill包 | 本文 1.2 与第二批清单 | 明确 Later，不借“统一词库”重构无关层；没有扩大授权 |
| seed 原样搬现有词项会违反 iv、q24h 等红线，标准许可也非全开源 | 已读 CSV 与 SOURCES.md | 精确审核 seed mapping和来源；不复制原 PDF/医保目录，不把研究候选直接发布 |
| 原文写法在 compact 或旧报告中可能丢失 | assembly.py:23/:29；旧 facts.py:860；generate_table_batch_report.py:162 | 明确 raw/术语状态传递与报告字段变更；不在压缩时仅留下规范值 |
| M4 混合用法 cell 在拆分中可能丢掉未知余文 | patient_record_facts.py:893/:903 | 拆分前留原单元格/出处与余文 observation，不只在成功规范化后补日志 |

风险分层：本计划解决术语正确性、词库数据一致性和原文证据边界；不承诺改善 OCR、结构分类、模型医疗推理、全院文档召回或端到端延迟。词库未命中不能通过扩大模型权限或回落模糊子串来“修复”。临床含义不清的别名保留待审，这不是实现失败。

**停止条件：**各片达到自己的用例与上述全局完成条件即停止，不追加第二批。若连续三项动作未改变目标覆盖/正确命中/版本一致性，回到因果链核查上游结构与真实消费者；若需要改临床规则、Skill包、医院组织体系、跨患者权限、新服务或大规模评估，先明确范围、必要性和成本，请用户另行确认，不顺手做。

**本轮交付结论：READY，供用户确认此接线方案。**待确认决策集中在第三节的医院来源策略、审核角色/发布分工、种子具体映射；所有生产改动与未来测试仍未执行。可先按 S1 启动实施，后续逐片验收，保持三层和所有底线不变。

交付前复核：HEAD 仍为上述 `136d68c`，27 个完整路径引用的既有文件与 HEAD 内容一致；骨架 SHA-256 仍为 `cce613aede99f6dfc114f183cf407944221ce6b44ecf0eb8677929ea664cfdff`。过程中外部更新了 origin/main 跟踪引用，当前 status 显示本分支 behind 2，本轮未 fetch/切换/合并；实施前需重新核对这些新增提交是否影响接线。
