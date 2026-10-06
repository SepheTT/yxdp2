# 文档身份卡：药品说明书目录与知识库版本管理

日期：2026-10-06。状态：**用户于 2026-10-06 确认方案；本次授权实施第 1 段 Now-1 / Now-2 / Now-3**。

工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-doccard`；分支：`plan/document-identity-cards`。
本次现场 HEAD 与本地 `origin/main` 均为 `03906f087b26a65d98ba414977d90d92c38c5c11`，主工作目录 HEAD 也相同；未 fetch、切分支、提交或发布。HTTP 能力库存来自现有本机服务，服务进程实际加载的 commit 未核验，不将其等同于本 worktree 的代码。

## 已确认决定

1. 用药检查去掉“同药其他剂型说明书补章”，只用精确对应产品的说明书，缺则明确报缺。此消费改造在第 2 段实施；第 1 段只在卡片里体现剂型、规格、厂家等字段。
2. “本院在用厂家”由药剂科管理员在说明书卡设置，复用 `system_settings` 的 `drug_label_preferences_v1`，不由模型推测。
3. 对 49 篇先由系统预填，再由 Claude 代管理员逐篇核对并标出存疑项，最后由用户 / 药剂科确认。预核对与最终确认是两种动作，各自记录操作者；Claude 的预核对必须可见标注“Claude 代核”。本段只交付流程和只读候选命令，不执行 49 篇迁移确认。

本次工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-doccard1`，分支 `feat/document-identity-cards-1`，实施基线 `551013f3634c9b34285909732d5ab1723ab4ab05`（开始实施时与本地 origin/main 相同）。下文旧方案工作目录、统计与历史运行均为原始调研证据，不表示本段重跑。第 1 段不实施原文版本发布 / 替代、检索资格过滤或 L7 消费。

## 1. 冻结目标和完成条件

一项工作、两个用途：让每篇 KB 文档有可核对的身份和版本；说明书额外有药品产品身份及原文章节位置，使用药检查准确取得适用说明书。

**本次完成条件**：以当前代码、本机库只读统计和保存的 L7 trace 为证据，给出数据、抽取确认、消费、替代、迁移、工作量及验收方案；只写本文件与 `.codex-out` 证据。实现必须在用户核对本方案后另行开始。

**未来实施完成条件**：49 篇有可审核身份卡；11 篇说明书逐份进入“可用／缺字段／定位不可用”的明确状态；新运行通过精确产品身份取确认卡及原文章节，错配为 0；新版经确认发布后旧版不进入默认检索，历史来源可追溯。不能用候选命中或报告 `success` 代替实际章节交付。

观察到的因果链：上传分类、标题及药名写法不一致 → 运行时临时猜文档身份 → 还要经过 skill 绑定和章节顺序/定位 → 即使命中，预算也可能没有交付章节。版本字段现在只作描述，不能阻止同一原文系列的新旧版本并存。身份卡分别解决**身份与章节定位**、**原文版次与默认检索资格**；不扩展到检索算法、模型策略或病历事实抽取重构。

## 2. 现场证据：当前能力与缺口

### 2.1 说明书当前消费链

| 当前 owner / 调用点 | 已有能力 | 本方案需要改变的部分 |
| --- | --- | --- |
| `material_blocks/runtime.py:run_record_agent`，约 L419–433 | `material_plan.medication_kb_lookup` 启动宿主逐药准备，接 `LabelReader` 和 `medication_lookup.lookup` | 保留主轨，改用已确认卡；不是新增 skill/runtime |
| `material_blocks/label_sections.py:core_drug_name/same_drug`，L60–88 | 复用 `drug_names.txt`/`drug_aliases.txt`；剥除采购备注、部分剂型前后缀，匹配标题与整段【药品名称】 | 核心药名仅产生候选；无持久产品身份，未按厂家/规格精确选择 |
| 同文件 `split_sections/assemble`，L21–40、L118 起 | 中英标准标题、字形与原始偏移；OCR 粘连标题；有序窗口连续性核对 | 将定位在入库后提取并确认；保存 exact parse/projection 和各片段锚点，不保存另一份正文 |
| 同文件 `LabelReader.load/__call__/fragments`，L151 起 | 当前 canonical scope 中按标题识别说明书，全量分页浏览；剂量/儿童优先，逐片 mint 原文回执 | 不再每次扫描重建目录；按确认卡读章节；不得跨厂家/剂型拼成一个药的“适用说明书” |
| `medication_lookup.py:lookup/fit`，L28 起 | 按药名、途径、剂型分组；缺章节时继续 `search_skill_kb`；公平预算、截断及实际交付 | 厂家、规格也须进入分组/决策；普通 KB 补充与说明书命中状态分开 |
| `document_retrieval_gateway.py:_resolve_run_constraints/resolve_retrieval_scope/browse_canonical_children/fetch_evidence` | ACL、运行冻结范围、当前 skill 绑定取交集；精确 `(doc,parse,projection)`、有序浏览、原文读取 | 需要有界的宿主目录访问设计，不能把未绑定当“全库没有”，不能绕过 gateway |
| `patient_record_result_contract.py:validate_report`、`material_blocks/runtime.py` 交付记录 | 本运行回执、实际交付字面片段校验；临床提示待药师审核 | 全部复用，卡片不是新的临床证据或新的引用类型 |

**本月问题的现场依据**：

- 药名修饰词：当前 `core_drug_name` 与 `test_l7_label_sections.py:RealDataRegressions` 明确覆盖“注射用 + 剂型 + 采购备注”对裸药名标题的匹配。说明书不应靠文件名约定长期保证身份。
- OCR 粘连标题：当前 `split_sections` 只排除显式交叉引用，已允许真实章节粘在前一字段后面；同一测试类保留回归。不能另写一个只认行首的卡片 splitter，重新引入漏章。
- 多厂家：当前 `select_documents` 只识别标题里的剂型/途径；`selection_ambiguous` 不解决厂家选择。当前缺剂量/儿童章节还会补同核心药名其他剂型，并带 `formulation_mismatch` 提示。用户本次确认的精确卡方向需要收紧这条行为；不是宣称所有其他剂型内容都临床无价值。
- 未绑定：gateway 的 `skill_run` 分支最终返回 `pinned & readable_bound`。代码里的 `RequestedScope(all_readable=True)` 仍受这个交集约束，并不等于整个说明书目录。

### 2.2 本机库统计：49 篇与 11 篇说明书

采样：2026-10-06，本机 native PostgreSQL `pharmacy_review`，read-only repeatable-read。未导入应用配置、未读 `.env`，未调用生成模型。正文仅在内存用于确定性统计，没有打印或落盘原文。

复查程序：[doccard_inventory.py](../../.codex-out/doccard_inventory.py)；统计：[doccard-inventory.json](../../.codex-out/doccard-inventory.json)。程序通过 AST 取当前 `label_sections` 的纯函数和 `_compact`，读取当前 canonical 投影，避免应用初始化副作用；这证明静态候选/章节情况，不证明 ACL、回执、实际模型交付或临床正确性。

| 指标 | 数量与判断 |
| --- | --- |
| KB 总数 / 标题含说明书、label、prescribing | 49 / 11 |
| 全库 `doc_type` | paper 26；guideline 17；drug_label 6 |
| 11 篇标题说明书的存储分类 | drug_label 5；paper 6，分类确有漂移 |
| 另有 `drug_label` 但标题不命中的记录 | 1；与 11 篇不重合，必须审核，不能直接宣称第 12 篇已确认说明书 |
| 11 篇可检索 / 有 canonical parse+projection | 11 / 11 |
| 仅用现有目录与标题，可得单一核心药名候选 | 8/11；无候选 3/11；多候选 0/11 |
| 当前 `assemble` 成功 / 有可识别章节 | 10/11 / 9/11；1 篇 `label_order_unreliable`，另 1 篇能拼接但不识别主章 |
| 成功拼接的 10 篇：药品名称 / 用法用量 / 儿童用药 / 禁忌章节 | 9 / 9 / 8 / 8；这里只统计中文主章，不把英文人群总章伪装成独立儿童章 |
| 在 10 篇中，标题加整段药品名称进行现有 `same_drug` 候选枚举 | 单一核心键 2；多核心键 7；无候选 1。包含别名、盐型及嵌套名称影响，不等同于 7 篇真实复方药或已发生 7 次错配 |
| 字段标记提示，限成功拼接的 10 篇 | 通用名称 8；商品名 6；厂家 9；规格 9；修订/修改日期标记 6；只是标记存在，不是值已可靠抽取 |
| 标题候选归并出的同核心、多文档组 | 1 组、2 篇；只证明需要消歧，不证明两篇确为不同厂家或不同版次 |
| 11 篇有任意 skill 绑定 | 6；余 5 篇无绑定 |
| 全库已有版本标签 / 生效日期 | 0 / 0 |
| 全库已有 graph_domain / department_id / kb_tier | 46 / 0 / 49；kb_tier 为 system 23、personal 26 |
| 全库 active parse / active projection / is_searchable | 46 / 46 / 48；迁移不得把另外 3 篇自动提升为 canonical |

**结论：现在不能称这 11 篇已能稳定识别完整药品产品身份。** 最多可说 8 篇标题有单一核心药名候选、9 篇可切主章；当前没有经确认的“通用名＋厂家＋剂型＋规格＋版次”身份卡，确认数为 0。不按此统计臆测厂家或版本。

### 2.3 L7 保存的真实运行基线

只读查到了以下六个 `general_runs`，均为 L7 `deep_agent / tool_runtime_v1`，`check_one_record / medication_review / v1`，`patient_record_report`。它们不是 case-review LangGraph finding 链。

| 样本 | 两次保存的 run_id | 每次药分组 / 记录匹配组 / 剂量章节实际交付组 |
| --- | --- | --- |
| s1 | `30b3b0ad-79bc-4c7f-ad36-7dc5f0cc6cd8`；`7c77ad03-86a6-4020-bbf4-8f3849c6e937` | 19 / 1 / 0 |
| s4 | `88fdea65-6803-4967-8af7-75d31cd0cfde`；`344dcf30-33fc-48b0-8594-37cf33c233dc` | 8 / 2 / 2 |
| s5 | `d308b602-6697-4693-96f7-75c5fa39287b`；`67054685-17cf-4c08-9494-05d110e3ad2f` | 12 / 2 / 0；各有 2 组 `label_order_unreliable` |

每次冻结 17 篇 KB，其中标题说明书 5 篇；与当前该 skill 的绑定交集也为 5 篇。六次合计 78 个运行内药分组，记录匹配 10/78（12.82%），剂量章节交付 4/78（5.13%）；匹配不保证章节可读。两次重复均保留，不能当成 78 种独立药品。

数据：[doccard-l7-trace-statistics.json](../../.codex-out/doccard-l7-trace-statistics.json)；脚本：[doccard_l7_trace_stats.py](../../.codex-out/doccard_l7_trace_stats.py)。已去除两种 trace 字段里相同步骤的重复计数，没有导出病例、药名、医嘱值或模型草稿。这些老 trace 没有现有 `label_coverage_summary`；没有药师独立 Gold，因此**历史错配率未知**。以上不是当前 HEAD 重跑后的命中率，也不是当前目录覆盖率。

### 2.4 元数据与生命周期复用边界

现场表定义：`backend/app/core/database_pg.py`，`kb_documents` L743–797；本机 schema/字段也已直接查询。

| 身份卡需求 | 现有字段/机制 | 决策 |
| --- | --- | --- |
| 类别 | `doc_type`；上传校验接受 guideline/paper/consensus/policy/other，`schemas/kb.py` 也未列 drug_label | 扩展入口接受 drug_label；保留既有内部 asset 类型，不改成五类封闭数据库枚举；人工确认可纠正现有分类 |
| 版本标签、生效时间 | `version_label/effective_date` | 继续用；修订日期、出版年份另存，不能互相代填 |
| 文档所属权限层级、可读科室 | `kb_tier/department_id/owner_user_id/visibility_scope` | 继续用于权限；“内容适用科室”另存多值标签，不拿它修改 ACL |
| 内容领域 | `graph_domain/graph_domain_stale`，trigraph owner 根据 bindings 推导 medical/general | 继续用于图检索；不当作疾病标签、专科或人工确认的身份真相 |
| 原文、页码、OCR、定位、引用 | source_file、canonical Document IR、active parse/projection、gateway | 直接复用，卡片只保存引用锚点，不存另一份说明书正文 |
| 是否解析/索引可用 | `availability_state/index_status/is_searchable` | 保留原意义；不挪作原文“被新版替代”状态 |
| 类别确认、主题、出版年份、发行者/权威类别、产品身份、章节索引、原文替代关系 | kb_documents 当前无相应完整字段/确认记录 | 扩展 kb_documents 和一个事件表 |
| 蒸馏版本 | `distilled_documents/versions/version_events`；`activate_version` 将旧派生 KB 投影置为不可检索 | 已存在，但对象是整理/蒸馏结果，不是上传原文的出版版次；不复制一套蒸馏流程、不把普通 PDF 强塞进去 |
| 知识资产 | rule_collections/rule_assets、knowledge_item_collections/items；`knowledge_asset_service.register_asset_identity` 创建非搜索的 asset KB 身份 | 管规则/知识条目，不承载所有上传文档身份；不为身份卡新建知识集合或规则 |
| release | `content_release_service` 的 uploaded_knowledge 导出原文件和少量元数据，distilled_knowledge 导出受审结果版本 | 是交付快照，不是日常原文替代 owner；本期不修改 release schema/部署链 |

本机库存：skills 3,845、packages 46、rule_collections 7、rule_assets 102；knowledge_item_collections/items、distilled_documents/versions 均为 0。存量技能数量不等于可用产品数量，不能据此复用任意技能。版本服务**代码已存在、本机无已登记蒸馏版本**，不能宣称库中已跑通原文替代管理。

### 2.5 默认问答范围和药名对齐

`default_agent_kb_scope_service.resolve_default_agent_kb_doc_ids`（L429–530）先经 `library_access_service.resolve_readable_doc_ids` 做权限/文件有效性/可搜索性判断；有显式 doc/collection/runtime_file 范围时取交集，没有则取全部可读正式来源 KB。文档绑定会话单独映射，无法映射时不退回全库。正式来源有 allowlist，不是整个数据库。普通 skill 仍有其绑定边界。当前这个 resolver 没有原文出版版次的“已替代”过滤，也没有身份卡语义选文档。

药名必须复用三处现有资产与 owner，不能假装已经统一：

1. 病历用药：`patient_record_medication_projection.catalog_from_text/classify`、`patient_record_medication_vocabulary.strip_name_notes/normalize_width` 和 LinearRAG 的 `drug_names.txt/drug_aliases.txt`。保留 `name_raw/name/canonical_name/specification_raw/route/terminology_ref/field_sources`；采购、厂家等括号内容保留为备注，不自动成为别名。
2. 当前 PPI：`ppi_review_content.identify_drug` 使用版本化 `backend/app/data/ppi_review/content.v*.json` 的药名类/别名，并能返回 ambiguous；`prescription_partner_presence` 等还复用已有 clinical dictionaries。较早处方 engine 的 `facts.canonical_drug_name` 是另一消费路径，PPI 类名归一不能直接充当产品等价判定。
3. terminology：`terminology_vocabulary._match_whole_cell` 只接受 **route/frequency**；`patient_record_terminology.annotate` 也只标这两维。本机 1 个 public scope、1 个 release，别名频次 62、途径 45，无 hospital scope。它提供词库冻结、来源、人工发布、歧义状态等机制；**当前没有可复用的药物 concept_id 维度或全院厂家目录**。不新增 drug dimension 或另建药品主数据系统。

本期对齐是一个薄适配：已有药名目录/PPI 已选词表输出候选 canonical name，记录其版本/hash；从原文保留盐型、复方成分、剂型、规格、厂家/持有人及批准文号，再确定能否精确匹配。仅共享候选接口与状态，旧病历及 PPI 冻结词表不在读时升级。不用 PPI 药物类“同属 PPI”或活性母核相同推定说明书相同。

## 3. 存储：扩展 kb_documents，不另建文档或药物库

### 3.1 现有字段继续作为唯一正式值

类别、版本标签、生效日期用原有 `doc_type/version_label/effective_date`。草稿可以提出修改，只有确认事务才写这些正式字段；JSON 里不再维护一份冲突的正式副本。既有 source/权限/解析字段不改变含义。

建议增加以下字段，名字为方案约定，尚未实现：

| 增量字段 | 用途 |
| --- | --- |
| `identity_card_json JSONB` | 当前经确认的扩展元数据、来源、说明书产品与章节锚点；带 schema_version/source_snapshot/extractor_version |
| `identity_card_draft_json JSONB` | 系统抽取及管理员编辑的候选，包括对三个已有正式字段的 proposed_changes；不会被运行时当确认卡消费 |
| `identity_card_revision INTEGER` | 编辑/确认乐观锁；If-Match 防止覆盖并行编辑，不复用 ingest job ID |
| `identity_card_state` | pending/confirmed/needs_review；确认过且仍有新草稿时，旧确认卡只有在源快照仍有效时继续可用 |
| `identity_confirmed_by/identity_confirmed_at` | 最近一次确认的管理员和时间；历史进事件表 |
| `document_family_key` | 同一来源出版系列的稳定键；默认每份原文独立，管理员确认后才归并新版，不能按近似标题自动合并 |
| `source_version_state` | current/staged/superseded；描述原文版次，与蒸馏状态和解析状态独立 |
| `replaced_by_doc_id`（自引用 FK） | 明确哪个新版完整替代本篇；保留旧记录，不覆盖旧原文件 |

扩展 JSON 的内容：

- 通用身份：`publication_year`、`publisher/issuing_body`、`authority_level`、`applicable_departments[]`、`diseases[]`、`drugs[]`，每个抽取值附原文锚点或人工依据。出版年、发布日期、生效日期、说明书修订日各自独立；缺值为 unknown/null，不从上传时间补。
- 权威类别建议使用“监管机构／专业学会或委员会／本院制度／期刊文献／其他／未确认”，显示发行者与确认依据。它是**来源治理类别**，不等于临床证据等级，不让“指南”自动成为强证据，更不改当前 evidence gate/reranker 权重。
- 说明书扩展：通用名、商品名（可空）、厂家与持有人分别记录、盐型/成分限定、剂型、规格列表（值与单位保留）、批准文号（可空）、修订日期；`drug_catalog_ref` 保存实际复用药名资源的版本/hash。一个文档覆盖多规格时仍一张卡，不制造多份原文。
- `sections[]`：章名、状态 ready/missing/unlocatable、片段列表。每片固定 `doc_id/parse_run_id/projection_id/source_unit_id/chunk_id/page_no/char_start/char_end/evidence_text_hash`；偏移相对明确的原文片段，不只存全书拼接偏移。跨页章节逐片保留页码与顺序，不将“用法用量含儿童内容”改名成不存在的【儿童用药】。
- `source_snapshot` 固定 file hash 与 active parse/projection；身份值和章节索引不得落在不同解析快照。位置失效时明示，不重新猜一个相近段落。

索引：保留既有索引，增加 family/current 的 B-tree；对已确认说明书常用的规范药名、剂型做局部表达式索引。只有声明为同一系列的文档施加“最多一篇 current”的约束；不同厂家/剂型/规格适用集不得合并为同一系列。几千篇先用 PostgreSQL，不增加搜索服务、向量库或全量 JSON GIN 组合。

### 3.2 只新增一个事件表

建议 `kb_document_identity_events`：event_id、doc_id、operation_id（幂等唯一）、action、actor、time、reason、before/after revision/hash、确认元数据快照或差异、相关旧/新 doc_id、source_snapshot。

**必要性**：行上的当前 JSON 不足以还原被确认过的身份或撤销替代；现有 `distilled_document_version_events` 强绑定蒸馏 document/version，mcp/run/病历事件也不是上传原文元数据 owner。把普通 PDF 变成蒸馏版本要伪造 run/collection/manifest，路径反而更长。新表只审计这项文档治理，不增加第二套文档/版本主表，不复制正文或临床判断。

本院在用产品选择复用 `system_settings`，专用键 `drug_label_preferences_v1`：明确本院身份、产品候选键→首选 document_family_key、规格/剂型、管理员依据、revision。只由管理员在说明书卡中选择；不改模型配置。若 settings 数据明显增长到独立库存维护需求，再讨论专用表。本期不建 HIS 药品目录、厂家别名库或外部同步服务。

## 4. 抽取与确认：上传不换轨，界面不另立模块

1. **照常上传、OCR、入库**：复用 `/library` 和 canonical ingest。解析投影成功后，对确切 active pair 提取身份候选；失败不会破坏既有原文可用性，不触发重新 OCR。身份提取可重试，结果以 `(doc_id,source_snapshot,extractor_version)` 去重，复用现有 worker/任务状态展示，不加服务。
2. **先确定性抽取**：说明书复用当前 splitter、药名目录、字段标签；通用卡复用现有 medical NER、标题/原文章节、日期与发行者文本产生候选。疾病/药物是内容标签，不是覆盖全部实体的保证；出处不明确、外文主章不完整、投影顺序不可靠时留空/待核对。NER 命中并不自动授予术语或产品等价身份。
3. **管理员一次确认**：复用 `frontend/src/components/library/FileDetailPanel.tsx` 的详情面板，加“文档身份”折叠区与“待核对”筛选；说明书同一表单多显示产品字段、章节清单、各项定位跳转和“本院在用”。目录只是 `/library` 的说明书筛选视图，不增类似病历的导航模块、独立上传或独立存储。
4. **确认事务**：校验管理员权限、expected revision、源快照未漂移；写正式字段、确认 JSON、确认者时间和事件。药品通用名、产品限定信息必须可追溯。未见厂家/规格可以确认“缺字段”，不能伪装已补齐。章节定位 ready 与身份确认分别显示。
5. **再次处理原文**：候选不得覆盖确认值。原文件相同、解析变更后，只有原文字面/hash可验证地重定位的章可确定性刷新；其余标 needs_review/unlocatable。原文新版本须另建 KB 文档并重新确认，原版本确认记录保留。管理员“确认一次”针对一个原文版本，不代表以后改了内容也免核对。

本期自动抽取以候选与 unknown 为合法结果，不承诺 49 篇所有字段都能自动填满。没有充分证据需要生成模型参与；如后续认为空值过多，再单独确认使用既有合规模型路由生成草稿的必要性、成本和准确性，不在本次引入新模型、供应商或隐藏生成调用。

## 5. 用药检查如何改用说明书卡

### 5.1 精确选择规则

输入保留原医嘱/处方名字和来源；复用其冻结药名资源得到候选通用名，并保留产品限定信息。确认的通用名相同仅是第一步。

选择顺序：已有批准文号/明确产品信息 → 完整通用名及盐型/复方限定 → 剂型、途径 → 适用规格 → 明确厂家/持有人；病历没有厂家时，可使用**与本次机构身份一致、管理员确认的本院在用产品设置**。不得由“集采”推测厂家，不得用不匹配本院的设置静默选择。

- 唯一精确产品且章节 ready：取得卡片对应的 current 原文快照，按锚点读取所需章节。
- 同药多厂家或多规格，输入和本院设置不足以消歧：列候选和各自来源/版本，状态 `needs_product_confirmation`。显示原文中可核对的章节差异或“未完成差异核对”；不让模型拼一个平均规则，也不宣称版本日期不同就临床内容不同。
- 输入明确的厂家/剂型/规格没有对应卡：`no_exact_product_label`，显示“无该药对应厂家/剂型/规格的说明书”。不能拿相近药、同类药或其他剂型顶替。
- 可读目录内完全没有该药卡：`no_drug_label`，显示“当前可用说明书目录无该药说明书”；若范围/身份不完整，改为“未能确认可用说明书”，不能宣称整个医院不存在。无权限时不暴露隐藏候选。
- 有精确卡但未经确认、已替代、源快照失效或缺章：分别报告原因，不归入“库中无该药”。产品未消歧、缺章、交付截断的对应检查维度保持未完成；其他维度可继续。

删除此路径中的异剂型自动补章行为；一般指南/文献仍可通过现有绑定搜索作为**另一类参考依据**返回，保留实际药物与适用性，不能填成“说明书命中”或抹掉说明书缺口。不同厂家/规格医嘱不得在原有分组中合并；拿不到这些字段时保留未知，而不是默认相同。

### 5.2 解决未绑定：宿主目录读取，普通 KB 权限不扩大

当前 scope 绑定交集是已证实的限制，单加表无法解决。建议沿现有 `medication_kb_lookup=true` 的主轨增加**专用于宿主说明书卡读取的有界授权用途**，不新增模型工具：

1. 新运行启动时，宿主按 actor ACL、原文 current、已确认卡以及该运行真实用药候选，确定本次目录候选，冻结到运行 options 的专用 `label_catalog_scope`（身份与章节 hash、选择依据、必要的候选 doc IDs）。不把全院原文正文预取进 prompt。
2. 原有 `search_skill_kb` 的 `kb_scope` 和 skill binding 判定不变。`LabelReader` 的卡片消费分支，经新增内部 purpose 校验，验证持久运行、冻结版本和 `medication_kb_lookup` 声明，只可读该 frozen label scope 与当前 ACL 的交集，不再额外要求每张说明书绑定 skill。
3. purpose 和 frozen scope 只能由宿主持久状态授权；模型传 doc_id/purpose、包内静态配置或单纯 `all_readable=True` 均不能获权。普通检索、其他 skill、非说明书文档继续旧边界。目录身份也不能授权读取未确认或别人的 personal 文档。
4. 读取复用 gateway 的 typed identity、原文 fetch 与 `HostReceiptRegistry`；既有 DeliverySet、fair fit、`validate_report` 仍检查本运行实际交付原文。选择卡时与读取/发回执前重新验证 revision、source pair 和版次资格；漂移报 `label_source_changed`，不悄悄切到新版。

**这是需要实现的新接线设计，当前没有这个目的授权分支或 label_catalog_scope。** 只建立宿主目录读用途，不把它推广成全平台资源协议、不自动给所有 skill 添绑定。迁移不修改老 run 的冻结 options；老 run 回看仍按原快照，新运行才使用新路径。

L7 报告保留原结果合同；增加宿主生成的逐药选择/缺口统计，记录 card revision、来源版本、选择理由、实际交付章/完整度。卡片上的“药品名字一致”不能被统计成已经完成剂量判断。

## 6. 原文版本替代与默认检索

### 6.1 管理员明确“这是哪一篇的新版”

新版仍是新的 KB doc_id、新原文件、新卡。详情面板增加“作为新版替代…”选旧文档，先核对发行者/系列、产品限定、适用范围和版次，不按年份大小、相似标题或 embedding 自动替代。不同厂家属于不同产品系列；说明书日期缺失时可以人工说明替代理由，不能自动补日期。

明确作为新版上传/登记的文档为 staged，旧版保持 current；新解析、身份、章节（说明书）和管理员确认均完成后，按钮“发布新版并替代旧版”在一个 PostgreSQL 事务中锁相关记录、校验双方 revision/expected current、更新新 current/旧 superseded/旧 replaced_by、写事件。并发发布由 current 唯一约束及 expected-current 拒绝；禁止自替代、环、跨权限/跨不兼容系列替代。

一般上传尚未声明替代关系时仍沿现有 KB 可用性流程，卡片待核对不自动关掉普通原文检索；可能的新旧关系只是审核提示。两版暂时并存必须可见，不能声称已经完成替代治理。“新版发布”在本功能中指确认上述原文关系，**不是**代码 release、skill 发布或派生知识 activate。

本期只支持完整替代。部分章节修订/补充文件标补充关系和提示，不能自动使整份旧版退出。撤销替代需管理员带理由，原事务反向校验 current 并记事件，不能随意批量设回 current。

### 6.2 检索资格与可追溯性分开

不单靠 `is_searchable=false` 实现旧版排除：`kb_worker.py` 的索引成功分支和 canonical activation 都会设置 true，且 `library_access_service` 将它用于可读文档集合。否则重索引会复活旧版，历史访问也可能被误挡。

新增一个小的原文版次资格过滤 owner，复用现有 ACL 与 gateway；它只判断本项状态，不接管解析或蒸馏生命周期：

| 场景 | 行为 |
| --- | --- |
| Default Agent 无显式文档范围 | 原有“可读正式 KB”结果再交 current 原文资格；staged/superseded 排除，记录排除数量；不按内容科室/疾病自动选文档 |
| 新 skill/L7 默认搜索和说明书目录 | 绑定/宿主目录范围再交 current；过滤在候选召回之前进入 PG/Qdrant/图检索 doc scope，并在交付前复核，不能只在前端隐藏或 top_k 后丢弃 |
| 用户明确选择旧版原文进行问答 | 只能由持久化、经 ACL 验证的显式旧文档选择进入历史用途；显示“已替代”及新版入口，范围限定旧文档，不由模型参数自行开启 |
| 历史报告/引用回看 | 保留原 file、doc、parse/projection、回执/实际交付引用，不将旧引用换成新原文；复用报告资源 ACL。旧版非默认可检索不等于删除或撤销历史出处 |
| 运行过程中替代发生 | 已交付证据仍保留原版本出处并提示版本变化；之后的默认说明书读取不静默换源，局部报 source changed/待重新检查；新运行取新版 |
| 重索引、失败重解析、恢复 | source_version_state 不由 ingest/repair 覆盖；原文与派生版本的两种过滤同时生效，各守各的 owner |

这需要覆盖 resolver、gateway 及仍直接消费检索服务的默认查询调用点；实施时列出调用点白名单，确认没有无 scope 的默认 KB 查询绕过。现有源码证明的是 parse/projection 锁定与派生版本资格，不能据此声称原文 superseded 已获保护。

本期不删除旧向量或旧 chunk，不搬家数据、不重建全部索引。源状态从 PostgreSQL 取真；即使向量/图镜像尚未刷新，也不得交付默认范围外的旧版。历史显式读用途同样不是 bypass ACL。

release 的 uploaded_knowledge 当前只携带标题、类别、version/effective 等旧元数据；**不具备本项身份确认/替代关系的可移植证明**。本期仅记录未来导出 `identity_card` 和 lineage 的接口要求，不能将旧 release 当完整治理备份。跨院导入要重新确认来源和本院首选产品，不携带个人/本院授权；实际 release 改造另立范围，不包含在本期工作量中。

## 7. 迁移现有 49 篇

1. 加法迁移：49 个原 doc_id、file、既有绑定、ACL、解析指针和引用不变；每篇初始独立 family/current、card pending。此处 current 仅表达“尚未声明已替代”，不证明它是全球最新版本。不从空版本日期推断新旧。
2. 只读生成 49 份候选和统计，保留原分类/元数据供对照。管理员确认后才纠正分类或填正式日期。11 篇标题说明书优先；额外 1 篇仅 doc_type 命中的记录列待核对，不纳入已确认说明书分母。
3. 说明书按现有解析质量分别处理：9 篇能切章的审核身份、产品和位置；1 篇主章未识别、1 篇顺序不可靠的卡公开缺口，复用已有原文预览/文档结构核对与修复入口。有章才能 ready，不新增 OCR 容差、补字或伪造连续性。若修复超出卡片接线范围，单列根因和追加授权，不拿不可用章节通过验收。
4. 其余文档确认类别、发行者/权威类别、年份、内容科室与主题。未核实保留 unknown；不改成“低权威”，不扩大 personal KB 可见性；不自动把非 canonical 的 3 篇转成 canonical。
5. 将确有证据的版本系列人工归并；没有证据就保持独立。先生成替代预览和受影响默认 scope 数量，再由管理员做逐项发布替代。只有新状态事务成功，旧版才退出默认查询。
6. 小批完成说明书确认与 L7 精确读验收后启用消费；再完成 49 篇台账。可按事件撤销本任务元数据与替代操作，既有文档内容无需回滚。启用新目录不重写六个老 run；不自动给 3,845 个 skill 添绑定。

## 8. 本期仅预留的接口：几百篇后另验收

只在方案中定义契约，不添加空 endpoint、后台任务或默认开关：

- 通用“先选文档再找段落”：未来 `select_documents(query, content_filters, current_only)` 输出限定 doc_ids、选择理由、身份 revision 和范围快照，再交现有 gateway 段落搜索；不得新建正文索引或跳过 ACL。说明书本期的产品键查目录是确定性精确定位，不等于实施通用语义选文档。
- 领域限定：未来请求可显式提供 `doc_types/applicable_departments/diseases/drugs/publication_year_range/authority_level`，与可读正式范围及 current 相交；内容科室不是权限科室。匹配为空或元数据不足时公开原因，不暗中退回全库。
- 本期 `kb_scope.doc_ids/collection_ids` 等现有显式范围继续原行为；不会读取上述字段做自动问答路由或重排，不改变 Default Agent 默认覆盖全部可读正式 current KB 的方向。
- 几百篇为重新评估触发点，不是自动开启门槛；届时用选择准确率、漏检、延迟和 unknown 标签比例决定是否实施。几千篇准备依靠本期身份键、版本状态、可索引字段和来源审计，不先做大规模 benchmark。

## 9. Skill 创建协议的接线核对

已读 [SKILL_CREATION_PROTOCOL.md](../../docs/skill-authoring/SKILL_CREATION_PROTOCOL.md) 及其能力来源索引。涉及 L7 消费接线，因此即便不创建新 skill，也提交本节供确认。

**需求理解**：任务为平台文档治理＋现有用药检查材料输入；输入现有 KB 原文和已冻结病历/处方用药；输出确认卡、精确说明书原文章节和未命中/未消歧原因。硬判仅为身份键、版本资格、ACL、字面位置和实际交付；临床合理性、厂家内容的临床等效性为非硬判，待药师审核。身份卡本身不作临床 finding；药物 concept_id 注册与新 skill 输出格式为 N/A，因本期不创建二者。

**平台路由**：卡片治理由 KB/Library 服务负责；L7 主执行轨为既有 `deep_agent / tool_runtime_v1` 的 `run_record_agent`，依据 owner 调用链与六个真实运行版本确认。PPI 只复用已有版本化药名识别资产，本期不迁移其 runtime 或改其临床规则；若之后将卡片章节接入 PPI 具体检查，再对该路径另验其 delivery/gate，不能复制 L7 的临床接受结论。

**实时库存**：本机只读 GET `/api/v1/skill-platform/products`、`/skill-normalize/capabilities`、`/skill-normalize/method-types` 均 HTTP 200，分别返回 11 个产品、23 个能力、13 个 method 类型，见 [doccard-platform-api-inventory.json](../../.codex-out/doccard-platform-api-inventory.json)。能力有 parse/build_document_sections/retrieve_evidence/bind_evidence 等，但没有证明持久身份卡或上述宿主目录 purpose 已存在；这些是明确增量。接口运行事实与本 worktree source owner 分开记录。

| 库存项 | 结论 |
| --- | --- |
| 现有 L7 skill 与 material template | 复用已证明主轨及选药/预算/报告机制；不另创“说明书检查 skill” |
| product/method/capability registry | 复用，不添加 method 类型；卡片抽取是 KB 元数据任务，不借临床 publish gate 当管理员身份确认门 |
| repo package/template | 已现场列 `chart_platform/method_packages`、`storage/skill-templates`、`backend/app/data/skill_templates`；现有药表/PPI/说明书 QA 试验模板不定义新的平台目录，也不作为本期新包来源 |
| 文档及绑定 | 复用 49 篇原文；确认卡不是普通 skill binding 的替代权限；宿主目录授权用途需要实现 |
| terminology / 药名资源 | route/frequency 冻结继续复用；药名目录与 PPI 版本词表薄适配；无已证实统一 drug concept_id，报告缺口而不另造 |
| 蒸馏 / knowledge asset / release | 保留现有 owner；不为身份卡创建 collections、rules、派生版本或发布资产 |

**验证来源与边界**：卡片字段来自指定原文和管理员确认；章节来自 canonical exact pair；临床报告仍使用本运行 receipt、实际 delivery 和 `patient_record_result_contract.validate_report`，不能用 case-review `check_evidence_integrity` 的说明冒充本路径 gate。

原方案调研时协议第 4 步要求“最后必须明确询问用户是否确认；未确认前不得进入实现”。用户于 2026-10-06 已确认；本段实施与自证仅覆盖 Now-1/2/3。用户核对的具体选择为本方案的数据字段/一张事件表、宿主专用目录读用途、停止异产品替代、原文版次状态过滤与最小 Library 界面；生成模型抽取、通用两步检索、领域路由、release 改造均不在确认实施范围。

## 10. Now / Later / Not needed 与工作量

| 阶段 | 工作 | 工程人日估算 | 交付/必要性 |
| --- | --- | --- | --- |
| Now-1 | kb_documents 加法字段、事件表、确认/版次小服务、乐观锁 | 1–1.5 | 正式身份与候选分离；能审计确认与替代 |
| Now-2 | 源快照提取、复用 splitter/NER/药名薄适配、49 篇候选工具 | 1.5–2 | 运行时不再临时猜身份；公开空值与位置缺口 |
| Now-3 | Library 详情确认表单、说明书筛选、章位置与本院首选 | 1–1.5 | 管理员一次核对，不增加独立模块 |
| Now-4 | L7 持久目录 scope＋内部目的校验＋精确卡读取与缺口统计 | 1.5–2 | 解决未绑定和异产品凑证据；保留原 receipt/delivery gate |
| Now-5 | 新版 staged→current、旧版 superseded、默认 scope 过滤、历史访问 | 1.5–2 | 新旧原文不混用；重索引不复活、旧引用不换源 |
| Now-6 | 49 篇迁移审核支持、真实 L7 材料重放及针对性回归 | 1–1.5 | 原复现闭环、命中与错配可量化 |

合计 **约 7.5–10.5 工程人日**，不含等待管理员/药师确认。49 篇审核按普通文档 5–10 分钟、说明书 10–20 分钟粗估约 5–10 小时；复杂多版本/定位异常另记，不把阅读全文的时间压进这个估计。原文投影修复若须改 parser，或确定性抽取覆盖不足需生成模型，均是追加范围，不默默计入。

**Later**：通用选文档→段落检索、领域限定/自动路由；药物术语维度或 HIS 在用目录同步；复杂部分替代；卡片/lineage release 传输；必要时模型草稿抽取；PPI 卡片章节消费接线。只保留上节接口设计，未实施。

**Not needed**：独立说明书模块、第二份文档/OCR/正文或向量索引、全院新药物主数据、统一所有 runtime 的证据协议、新服务/部署、全局模型或召回策略修改、几千篇大规模评测、批量重绑定所有 skill、删除旧版本。没有证据支持这些扩大本期范围。

## 11. 验收：真实 L7 材料，错配为 0

### 11.1 分母先冻结

后续实施验收复用 s1/s4/s5 两次运行对应的真实就诊版本、完整用药清单、源/词库版本和同一批准后的说明书目录。重放范围、文件/parse/projection hash 及每组产品是否可确定先登记；独立药师建立对应说明书/规格/厂家/章节 Gold，不能把被测 matcher 的输出当 Gold。当前任务未建该 Gold，未做新真实模型运行。

先对当前 HEAD 和实施版本以同一冻结材料做确定性选卡、取章、fit/交付重放（临时结果只留去标识计数、hash和原因码）。保存的 78 组老 trace 仅作历史线索；新增源码按 entry 统计时另列分母，不与旧 grouping 百分比混算。

| 指标 | 口径及通过标准 |
| --- | --- |
| 总药条目/产品分组数 | 完整清单中的药分类条目；明确不同厂家/规格不得合并。未知/未分类另列，不能删掉困难项提高命中率 |
| 库存覆盖率 | Gold 中有对应原文的药数 / 全部应查药数；另列无库存、无权限、未确认、产品身份不明、章节不可用；不要求用 11 篇覆盖所有 L7 药 |
| 精确卡命中率 | 身份可确定且可读、current、已确认、原文对应明确的 Gold 产品中，正确选中卡数 / 该完整分母；**100%**。章缺失仍属于卡命中分母，不能为提高命中率排除 |
| 说明书错配 | 错药、错盐型/成分、错剂型/途径、错厂家或不适用规格、旧版被当默认新版；**0 次**。有歧义时提出确认不算命中，但不得拿候选冒充适用资料 |
| 章节读取和交付 | Gold 中原文有章且可定位者，锚点/页码/字面片段准确率 **100%**；分别列 candidate/read/admitted/actually delivered 和 complete/partial。同既有预算重放须报告实际剂量章交付率，并逐项解释缺口，不能只报 matched_doc_ids |
| 缺口表达 | 没有精确卡的阴性项、产品歧义、缺章、源改变、预算未交付全部有原因；“无该药说明书”不能由未绑定/未执行检索推导；相近产品回退次数 **0** |

全清单实际交付率须与新的严格匹配基线对照，提升来源必须是正确产品的可引用章节。原先靠异剂型回退取得的命中允许因精确要求下降，不能为超过旧 12.82% 而保留错配；若安全收紧导致可用资料不足，列补充对应厂家/剂型说明书的需求，不偷改分母。临床“剂量已检查”仍需真实输出和药师核对，确定性输入重放不证明它。

### 11.2 版本与元数据验收

- 49 篇各有候选/确认或明确缺口；11 篇逐份有审核结论，额外 doc_type-only 记录有分类结论。源文件、doc_id、ACL、历史引用与现有绑定保持可追溯；无原文导出。
- 成功发布新版后，在 Default Agent 默认范围、新 skill/L7、PG/vector/图各默认路径中旧版交付数均为 **0**；失败/中止发布保留旧 current，重索引旧文档仍不进入默认范围。两管理员同时发布只有一个 expected-current 成功；无替代环。
- 显式历史问答、旧报告来源导航有权限者可见原版本和已替代提示，无权限者不可见；历史出处不会变成新版页码。
- 不同厂家不会互相替代；未确认元数据不自动改变正式类别/权限/权威排序；新字段不触发通用领域路由，两步检索没有生产实现。

### 11.3 比例合适的验证与停止条件

实施后先跑聚焦的 label/medication lookup、run-scope/ACL、版本并发与检索资格、确认 CAS/源漂移回归；新例必须覆盖真实的修饰词、粘连标题、未知盐型/复方、多厂家/多规格、无绑定、缺章/顺序异常、替代后重索引。再用上述真实材料复现核对。此方案阶段只执行只读统计、接口库存和文件检查，**没有执行这些未来测试，不能标成已通过**。

本次不调用真实生成模型。实施期如需临床报告验收，须另行获准使用现有 L7 实际模型运行；选卡错配/定位/默认版本这些指标先用无模型真实材料重放证明，不用大型 benchmark 或修改模型掩盖问题。

达到冻结条件即停止；连续三次动作没有改善对应命中/错配/旧版交付指标，停下来重核选药、权限、定位或预算的实际失败层，不扩建平台。尚未确认的字段、不可用章节、未来 PPI/release/路由工作保留为明确后续项。

## 12. 供用户核对

建议按上面的最小范围实施：一套 KB 身份卡、说明书扩展、一次管理员确认；L7 使用宿主精确目录读取；原文明确替代后退出默认检索；通用两步检索与领域范围仅预留契约。

用户已确认方案及 Now 范围。本段实施 Now-1/2/3，其余分段实施；不包含推送、合并、release 或部署。

READY
