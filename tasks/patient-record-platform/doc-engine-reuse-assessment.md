# 文档引擎复用只读评估

**结论：现有体系具备共用文档引擎的核心基础，但不能直接作为满足决策 B、C、D 的病历底座。**主要缺口是归属与权限仍绑定知识库、解析完整性与定位能力不齐、文书边界识别不足，以及问答尚未形成“全次就诊扫描＋逐条核对”的完整闭环。依据见 Q2–Q7。

评估基线：当前 `main` 工作区，HEAD 为 `de09099951bbf9f5558474428fc6af1560b380ec`。仅执行静态读取和行数统计；未运行测试、应用服务、模型调用或数据库操作，未修改文件。需求仅采用指定两份文档，未将其他计划作为事实证据。

下文“事实”指当前代码行为；“推断／判定”指基于代码的复用判断。数据库约束是**代码声明的约束**，未核验实际数据库是否已应用。

## Q1 功能分组

行数来自本次 `wc -l`，是**整个文件的物理行数**，包含注释和空行；跨组共享文件不重复相加。表中列主要文件，不把文件前缀当作功能边界。

| 编号／功能 | 用途、主要文件及行数 | 主要数据表／存储与证据 |
|---|---|---|
| G1 摄入编排 | `backend/app/services/canonical_ingest_service.py` **3612**；`document_ingest_request_service.py` **738**；`document_ingest_contract.py` **673**。管理请求、解析、投影、校验、激活。 | `kb_documents`、`files`、`document_ingest_requests`、`document_parse_runs`；读取绑定见 `backend/app/services/canonical_ingest_service.py:109`，阶段定义见 `backend/app/services/document_ingest_contract.py:82`。 |
| G2 解析适配 | `backend/app/parsing/pdf_router.py` **169**、`fast_parser.py` **70**、`vlm_ocr_parser.py` **1515**、`non_pdf_parser.py` **465**、`native_document_packet.py` **486**；`backend/app/services/document_parse_orchestrator_service.py` **1195**。 | 解析函数返回 `ParseResult`，由编排层持久化；契约见 `backend/app/parsing/types.py:7`，执行入口见 `backend/app/services/document_parse_orchestrator_service.py:534`。 |
| G2 OCR 服务端 | `ocr-adapter/app/backends/mineru_common.py` **419**、`mineru_api.py` **407**、`mineru_selfhost.py` **529**。整理云端／院内 MinerU 返回结果。 | HTTP 返回 `structured_content`，不是直接写业务表；见 `ocr-adapter/app/backends/mineru_api.py:334`、`ocr-adapter/app/backends/mineru_selfhost.py:67`。 |
| G3 IR 构造与存储 | `backend/app/services/document_distillation_ir_service.py` **1153**、`document_mineru_ir_service.py` **2555**、`document_ir_repository_service.py` **333**。构造规范化正文、表格、图形及哈希。 | `document_parse_runs`、`document_blocks`、`document_tables`、`document_table_cells`、`document_figures` 等，以及磁盘 JSON 制品；见 `backend/app/services/document_parse_orchestrator_service.py:784`、`backend/app/services/document_ir_repository_service.py:90`。 |
| G4 文档结构／章节 | `backend/app/services/document_structure_annotation_service.py` **1075**、`document_structure_annotation_repository_service.py` **253**、`document_structure_contract.py` **295**、`document_structure_repair_service.py` **1066**。建立章节、语义组、列表组及人工修复。 | `document_structure_annotations`、`document_structure_nodes`、`document_structure_repairs`；定义见 `backend/app/core/database_pg.py:1434`、`:1464`、`:1509`。 |
| G5 表格与图形处理 | `backend/app/services/document_structure_serialization_service.py` **153**、`document_table_page_safety_service.py` **531**、`document_table_result_service.py` **216**、`document_visual_structure_service.py` **781**、`document_visual_qa_service.py` **461**。负责结构呈现、异常隔离、逐行读取、图形识别／原图问答。 | 表格／单元格、图节点／边／结构审核表；见 `backend/app/core/database_pg.py:1640`、`:1665`、`:1687`、`:1710`、`:1724`、`:1739`；表格读取见 `backend/app/services/document_table_result_service.py:87`。 |
| G6 检索投影／索引 | `backend/app/services/document_retrieval_projection_service.py` **2293**、`document_retrieval_projection_repository_service.py` **260**、`document_source_retrieval_service.py` **616**；`kb_service.py` **2334**。将 IR 转换为可重建的检索文本和身份。 | `document_retrieval_projections`、`kb_chunks`、PG `retrieval_chunks`、Qdrant；见 `backend/app/services/canonical_ingest_service.py:933`、`:1021`、`:1047`。旧 source-run 索引入口见 `backend/app/services/document_source_retrieval_service.py:209`。 |
| G7 检索与范围授权 | `backend/app/services/document_retrieval_gateway.py` **3293**、`document_version_scope_service.py` **404**；`backend/app/retrieval/pg_fts.py` **1136**、`vector_qdrant.py` **1489**、`pg_qdrant_stack.py` **1308**、`reranker.py` **335**。 | 读取 `kb_documents`、`files`、`skill_kb_bindings`、运行／会话绑定；查询 PG、Qdrant。授权入口见 `backend/app/services/document_retrieval_gateway.py:1135`。 |
| G8 原文读取／范围穷举 | `backend/app/services/document_source_reading_service.py` **2105**、`document_reading_group_service.py` **213**、`document_structural_exhaustive_service.py` **352**、`document_structural_qa_adapter.py` **2366**、`document_structural_receipt_service.py` **581**、`source_read_lifecycle_service.py` **100**。 | 读取精确版本的 chunks、IR、结构和投影；签发读取／遍历凭据。见 `backend/app/services/document_source_reading_service.py:250`、`:1504`、`:1609`；穷举见 `backend/app/services/document_structural_exhaustive_service.py:201`。 |
| G9 问答作答 | `backend/app/services/source_qa_service.py` **733**、`source_qa_contract.py` **289**、`source_qa_retrieval_policy.py` **215**、`document_grounded_chat_service.py` **3959**、`document_dual_layer_rag_service.py` **2366**、`document_rag_answerability_runtime.py` **610**。 | `chat_agent_turns`、`chat_sessions`、`chat_messages`，以及底层来源表；source_qa 持久化见 `backend/app/services/source_qa_service.py:515`，双层 RAG 入口见 `backend/app/services/document_dual_layer_rag_service.py:1841`。 |
| G10 引用／证据校验 | `backend/app/services/knowledge_source_projection_service.py` **1212**；`tool_runtime/evidence_tokens.py` **243**、`evidence_contract.py` **310**、`kb_citation_audit.py` **479**；`document_source_quote_publication_service.py` **1662**、`document_source_limited_explanation_service.py` **1831**、`document_rule_citation_service.py` **402**。 | 请求内 receipt/token registry，精确来源数据，运行结果／工具回执；见 `backend/app/services/knowledge_source_projection_service.py:370`、`backend/app/services/tool_runtime/evidence_contract.py:214`。不同格式见 Q7。 |
| G11 知识蒸馏／发布 | `backend/app/services/document_distillation_pipeline.py` **4498**、`document_distillation_lifecycle_service.py` **1374**、`document_distillation_publish_service.py` **830**、`document_distillation_workspace_service.py` **1591**、`document_targeted_derivation_service.py` **900**、`document_target_result_service.py` **506**、`document_target_merge_service.py` **935**、`knowledge_item_service.py` **3247**、`document_distillation_skill_projection_service.py` **697**。 | `distilled_documents`、`distilled_document_versions`、`knowledge_item_collections`、`knowledge_items`、`evidence_capsules`、`document_target_results`、`document_coverage_units`；定义见 `backend/app/core/database_pg.py:1177`、`:1203`、`:1220`、`:1283`、`:1753`、`:1792`、`:1840`。 |
| G12 Chat／pi 接线 | `backend/app/services/document_composable_chat_service.py` **119**、`agent_default_tool_spec_service.py` **527**、`agent_default_tool_executor_service.py` **781**、`agent_default_finalizer_service.py` **1261**、`agent_controlled_excerpt_tool_service.py` **5395**。 | 会话、agent host、domain tool 调用／任务／回执；工具分发见 `backend/app/services/agent_default_tool_executor_service.py:390`，最终来源复核见 `backend/app/services/agent_default_finalizer_service.py:920`。 |
| G13 查阅／前端服务接口 | `backend/app/services/document_parsed_content_service.py` **967**；`backend/app/api/v1/library.py` **2457**、`chat.py` **5165**、`document_distillation.py` **3215**；`frontend/src/components/document-distillation/SourcePdfCanvas.tsx` **75**。 | 原件 `files`、IR／表格／图形、会话及蒸馏表；查阅路由见 `backend/app/api/v1/library.py:1228`、`:1248`、`:1266`，PDF 渲染见 `frontend/src/components/document-distillation/SourcePdfCanvas.tsx:54`。 |
| G14 旧病历扫描／报告 | `backend/app/services/document_section_service.py` **1308**、`document_section_llm_classifier.py` **278**、`document_runtime_service.py` **212**、`document_field_hint_service.py` **605**、`document_report_service.py` **1043**。 | `case_document_sections` 缓存及 case／skill 运行输入；缓存读取见 `backend/app/services/document_section_service.py:1218`，扫描组合见 `backend/app/services/document_runtime_service.py:6`。 |
| G15 诊断／可用性／清理 | `backend/app/services/document_retrieval_diagnostics_service.py` **634**、`document_knowledge_availability_service.py` **183**、`document_rag_reset_service.py` **953**。 | 检索三端、解析／结构／投影和制品关联；诊断三端核验入口见 `backend/app/services/document_retrieval_diagnostics_service.py:213`，清理依赖图见 `backend/app/services/document_rag_reset_service.py:111`。 |

**容易误读的存储事实：**`retrieval_chunks` 的建表及扩列主要在检索模块，而非上述业务表定义附近；其 DDL 见 `backend/app/retrieval/pg_fts.py:85`。IR 正文／单元格全文还依赖磁盘制品，不能只备份 `document_blocks`、`document_table_cells` 就认为保存了完整转录；见 `backend/app/services/document_ir_repository_service.py:114`、`backend/app/core/database_pg.py:1622`、`:1665`。

## Q2 归属耦合

### 当前归属

事实上的 canonical 关系是：

`kb_documents → document_parse_runs → blocks / tables / cells`

同时，parse run 记录 `source_file_id` 和原件 SHA256。Chat 是使用方，并非解析结果的所有者。依据：`backend/app/core/database_pg.py:1384`、`:1402`、`:1625`、`:1643`、`:1668`。

需要特别区分两个字段：

- `document_parse_runs.document_id` 指向 **`distilled_documents`**，是可空的旧蒸馏归属字段；不是通用文件 ID。`backend/app/core/database_pg.py:1387`。
- `source_document_id` 在初始 Table 声明中只是 String，但初始化 DDL 会补上指向 **`kb_documents.doc_id` 的外键**。不能据初始声明判断它已支持任意归属。`backend/app/core/database_pg.py:1391`、`:5761`。

### 阻碍“病历中的一份文件”独立归属的位置

| 耦合点 | 当前约束与影响 |
|---|---|
| Parse run 外键 | `source_document_id → kb_documents`；仅填一个病历文件 ID 会违反代码声明的 FK。`backend/app/core/database_pg.py:5762`。 |
| 摄入请求外键 | `document_ingest_requests.source_document_id` 非空且指向 KB。`backend/app/core/database_pg.py:1324`。 |
| 结构／修复／投影外键 | `document_structure_repairs`、`document_structure_annotations`、`document_retrieval_projections` 均要求 KB 来源；投影还约束 annotation/doc/parse 三元组一致。`backend/app/core/database_pg.py:1437`、`:1467`、`:1564`、`:1601`。 |
| 本地检索投影外键 | `kb_chunks.doc_id → kb_documents`。`backend/app/core/database_pg.py:637`。 |
| 摄入读取假设 | `_load_document()` 必须 JOIN `kb_documents` 与 `files`，并读取 KB 标题、版本、可见性、活动解析指针。`backend/app/services/canonical_ingest_service.py:109`。 |
| 任务互斥／进度所有者 | 请求创建、当前任务、最近阶段都更新 `kb_documents`。`backend/app/services/document_ingest_request_service.py:109`、`:235`、`:584`。 |
| 来源渠道白名单 | canonical 渠道仅列 library/kb/system_kb/chat upload；`external_facade` 明确不进入 canonical。`backend/app/services/canonical_ingest_service.py:46`、`:58`。 |
| 版本解析 | 通过 KB 行上的 `active_parse_run_id`／`active_retrieval_projection_id` 解析当前版本。`backend/app/services/document_version_scope_service.py:169`；字段见 `backend/app/core/database_pg.py:556`。 |
| 授权与可检索性 | “可读文档”要求 KB 可见性、底层文件有效及 `is_searchable=TRUE`；skill 还与参考资料绑定相交。`backend/app/services/library_access_service.py:91`、`:130`。 |
| 文档问答上下文 | canonical source context 仍 JOIN KB；grounded chat 顶层还要求有效 Chat 会话及同一 actor。`backend/app/services/document_distillation_lifecycle_service.py:639`；`backend/app/services/document_grounded_chat_service.py:2463`。 |
| UI 查阅／旧版本 | parsed-content 依赖活动身份；读取服务重解当前授权版本，版本不一致报 `reading_version_changed`。`backend/app/services/document_parsed_content_service.py:335`；`backend/app/services/document_source_reading_service.py:250`。 |

**判定：改造后复用。**子表按 parse run 组织是有利基础，但只改 parse run 的一个字段不够；归属、任务状态、授权、版本解析、投影必须一致。上述跨层依赖是判定依据，不代表需要重写 IR 算法。

## Q3 解析能力与决策 B 的符合程度

### 1. 页数上限、截断与内容遗漏

- **存在 OCR 总量上限。**当前配置默认 `VLM_OCR_MAX_PAGES=240`，不是 100；实际部署值未核实。选择性 OCR 按待 OCR 页数量判断，超限默认失败；非 fail 模式取前 N 页。`backend/app/core/config.py:1042`；`backend/app/parsing/vlm_ocr_parser.py:333`。
- canonical 经 `execute_parse_plan → parse_pdf_routed`，未覆盖默认 `fail`，因此不能把它描述为“canonical 默认静默截断”。`backend/app/services/document_parse_orchestrator_service.py:549`；`backend/app/parsing/pdf_router.py:42`。
- 旧 inline 读取明确传入 `on_page_limit="truncate", force_all_pages=True`；当前 forced OCR 在存在 skipped pages 时返回失败，因此该调用未必返回截断后的成功文本。`backend/app/services/ingest_service.py:146`；`backend/app/parsing/vlm_ocr_parser.py:389`。
- 内部 batch 解析仍有截断 PDF 的实现；vLLM adapter 还有每批页数限制。它们与整份文档限制不是同一概念。`backend/app/parsing/vlm_ocr_parser.py:1221`；`ocr-adapter/app/backends/vllm.py:165`。
- **即使不触及页数上限，也存在内容不进入有效转录的路径。**fast parser 将少于 50 个去空白字符的页面文本置空；表格安全降级会在 IR 输入副本中清空排除页，再按规则保留可验证正文。`backend/app/parsing/fast_parser.py:10`、`:53`；`backend/app/services/document_table_page_safety_service.py:160`、`:202`。
- 投影另会排除特定角色、视觉块和边界未解决的块；因此“可检索”不能证明“原文完整可用”。`backend/app/services/document_retrieval_projection_service.py:1444`。

**判定：不满足“不设上限、不截断、如实转录完整”的要求。**安全排除有明确理由，但不能被当作完整病历转录。

### 2. 是否按页选择识别策略

**部分具备。**`vlm_ocr` 逐页判断文本层强弱，在 PyMuPDF 与 OCR 间选择；`force_vlm_ocr`／`mineru_table_first` 强制 OCR，确认空白页可单独标识。`backend/app/parsing/vlm_ocr_parser.py:282`；`backend/app/parsing/pdf_router.py:60`。

**未见统一的逐页策略输入契约。**当前公开路由接收整份文件的 `parse_strategy`，不是“每页策略列表”；也不能据此宣称已有手写／模糊页专用分流。`backend/app/parsing/pdf_router.py:42`。

### 3. MinerU 表格结构完整追踪

| 路径 | 实际保留／转换 |
|---|---|
| MinerU → OCR adapter | 表格保留 HTML、标题、脚注、表级 bbox，同时另生成纯文本；不是只返回纯文本。`ocr-adapter/app/backends/mineru_common.py:327`。 |
| 云端／院内响应 | 两条 backend 都返回 `structured_content`。`ocr-adapter/app/backends/mineru_api.py:334`；`ocr-adapter/app/backends/mineru_selfhost.py:67`。 |
| adapter → parsing | backend 读取结构旁路，合并批次并将局部页号映射回原 PDF。`backend/app/parsing/vlm_ocr_parser.py:360`、`:925`、`:425`。 |
| parsing → canonical | canonical 构造 source packet，同时把 `parsed` 交给 IR 构造器；结构数据没有因 source packet 为文本而必然丢失。`backend/app/services/canonical_ingest_service.py:241`。 |
| IR 表格／单元格 | 从 HTML 或 Markdown **重建** cells，再规范化行列、合并单元格、表头和跨页片段。`backend/app/services/document_distillation_ir_service.py:123`；`backend/app/services/document_mineru_ir_service.py:1947`、`:2285`。 |
| IR → SQL | 表格 bbox 写 `document_tables.bbox_json`；行列、rowspan/colspan、表头路径、哈希、locator 写 `document_table_cells`。`backend/app/services/document_parse_orchestrator_service.py:819`、`:848`。 |
| 全文保存 | IR JSON 保存表格与单元格文本；SQL cells 主要是结构／身份索引，不是全文唯一存储。`backend/app/services/document_ir_repository_service.py:114`；`backend/app/core/database_pg.py:1665`。 |

**关键限制：表级 bbox 有，单元格 bbox 不等于有。**adapter 的表格映射没有转发独立 cell 几何信息；当前 HTML 重建 cells 明确写 `"bbox": None`。因此 `document_table_cells.bbox_json` 虽存在，这条 MinerU 路径不能提供精确单元格框。`ocr-adapter/app/backends/mineru_common.py:343`；`backend/app/services/document_mineru_ir_service.py:2411`。

### 4. 逐页识别方式／可信度

- **解析中间结果有逐页方式**：`pymupdf`、`vlm_ocr`、`confirmed_blank`、`ocr_failed`。`backend/app/parsing/vlm_ocr_parser.py:287`、`:294`、`:382`。
- **尚不能确认有满足要求的逐页可信度。**所查 `ParseResult`、逐页结果构造和 adapter 结构映射没有统一的每页 OCR confidence 契约。`backend/app/parsing/types.py:7`；`backend/app/parsing/vlm_ocr_parser.py:1455`；`ocr-adapter/app/backends/mineru_common.py:327`。
- `structure_confidence`、分页可信标志、边界验证状态表达不同问题，不能混用为识别准确率。source packet 的 `structure_confidence` 仅为 `heuristic/flat_text`；整份 IR 保存 `parser_sources`。`backend/app/services/document_distillation_pipeline.py:365`；`backend/app/services/document_distillation_ir_service.py:158`。
- **逐页方式能否完整持久化并由 UI 查询，未核实完整闭环。**source packet 构造没有保留 `page.source`，不能仅凭 parsing 中存在字段就判定需求已完成。`backend/app/services/document_distillation_pipeline.py:334`、`:355`。

### 5. 原页图片

**具备独立于 OCR 的渲染能力。**后端用 PyMuPDF 按页／bbox 渲染 PNG；结构候选支持 `full_page=true`；前端用 `react-pdf` 渲染指定页。`backend/app/services/document_parsed_content_service.py:858`、`:949`；`backend/app/api/v1/library.py:1283`；`frontend/src/components/document-distillation/SourcePdfCanvas.tsx:54`。

**推断：渲染本身可直接复用；“任何病历引用均一键打开对应历史原页”尚不能判定已具备。**现有候选接口解析活动版本，历史版本行为还受 Q2 的版本约束影响。`backend/app/api/v1/library.py:1292`。

## Q4 文书切分

**存在可复用的结构表示和部分边界识别，但没有核实到满足“先定文书起止、再判类型”的通用病历切分器。**

1. `document_structure_nodes` 能表示章节起止页、页内顺序、起止 source unit，并支持父子关系。因此表示“不到一页或跨页的范围”有基础，粒度主要是 source unit。`backend/app/core/database_pg.py:1518`。
2. 识别过程依赖 parser heading、确定性编号、标题与列表规则；生成 section／semantic_group／list_group。它仍然是**标题／结构驱动**，不能直接推导为文书边界识别已完成。`backend/app/services/document_structure_annotation_service.py:490`、`:624`。
3. 无可靠章节或存在冲突时会标 unresolved；但这是结构解析状态，不等于创建一份类型为“未识别”的独立文书。`backend/app/services/document_structure_annotation_service.py:727`。
4. `document_section_service.py` 是另一条文本扫描路径：按识别出的标题字符位置切到下一个标题，并可合并短节或同类型单实例节。`backend/app/services/document_section_service.py:885`、`:921`。
5. 旧切分器缓存到 `case_document_sections`，经 `document_runtime_service` 被病历扫描／旧运行时使用；canonical 结构标注则从 IR 构造。二者不是同一个存储与执行流程。`backend/app/services/document_section_service.py:1218`；`backend/app/services/document_runtime_service.py:6`；`backend/app/services/canonical_ingest_service.py:599`。

**判定：结构节点与来源范围可改造后复用；旧正则切分器不宜作为新文书边界的权威。**例如没有识别出的新标题不会产生新切点，这是其算法与需求不符的直接原因。`backend/app/services/document_section_service.py:893`。

## Q5 检索范围

**能限定到一组文档，但当前是“一组获得授权的 KB 文档及其精确版本”，不是任意业务对象集合。**

### 上层参数与授权

- 网关 `RequestedScope` 支持 `requested_doc_ids`、`folder_ids`、`all_readable`、`document_source_run_ids`。`backend/app/services/document_retrieval_gateway.py:329`。
- 实际范围为 requested ∩ readable，再与运行绑定相交；随后解析活动版本。拒绝的显式 ID 单独返回。`backend/app/services/document_retrieval_gateway.py:1135`。
- **推断：**“一次就诊全部文件”可以利用现有集合过滤机制，但目前尚缺就诊身份到授权文档集合的语义接线；不能把客户端传来的 doc_ids 自身当作授权。现有授权类型及字段见 `backend/app/services/document_retrieval_gateway.py:307`。

### PG 全文检索

`search` 参数包括 `doc_ids`、`doc_run_pairs`、`doc_run_projection_triples` 对应的精确版本范围，以及 legacy/lifecycle 范围；接口见 `backend/app/retrieval/pg_fts.py:364`。

实际谓词：

- 普通集合：`doc_id = ANY(%s)`。
- 精确版本：`(doc_id, run_id, projection_id) IN (SELECT * FROM unnest(...))`。
- 二元组兼容：`(doc_id, run_id) IN (...)`，不是三个独立集合交叉组合。
- `require_searchable` 时再加 active lifecycle 和 searchable。

依据：`backend/app/retrieval/pg_fts.py:529`、`:537`、`:554`、`:562`。

### Qdrant

- 支持 query-time `doc_ids` 过滤，不是取回结果后才过滤。
- 精确版本使用每组 `doc_id + run_id + projection_id` 的嵌套 `must`，多个版本组由 `should` 合并。
- 普通文档集合用 `match.any`。

依据：`backend/app/retrieval/vector_qdrant.py:674`、`:757`、`:801`。

**重要边界：Qdrant 此处没有追加 `lifecycle_status/is_searchable` payload 过滤**，代码明确依赖上游 active/readable resolver；直接绕过网关调用底层向量检索会失去这部分约束。`backend/app/retrieval/vector_qdrant.py:817`。

## Q6 问答作答

### 各链路能复用什么

| 链路 | 已有能力 | 病历复用边界 |
|---|---|---|
| `source_qa` | 冻结授权文档、检索候选、读取原文、签发 S 引用、有限补查、提交前重新验证来源。`backend/app/services/source_qa_service.py:34`、`:215`、`:444`、`:633`。 | **可复用零件，不能直接承担决策 C。**依赖 Chat turn/session；明确 `semantic_review="not_performed"`。`backend/app/services/source_qa_service.py:551`。 |
| `document_grounded_chat` | canonical／legacy source 范围转换、结构问答、原图问答、受控摘录和双层 RAG 接入。`backend/app/services/document_grounded_chat_service.py:2341`、`:2451`、`:2509`。 | 顶层要求 Chat 身份；包含蒸馏 source-run 和 KB 兼容语义。适合作为能力来源，不适合原样变成跨 runtime 的病历服务。`backend/app/services/document_grounded_chat_service.py:2463`、`:2478`。 |
| `document_dual_layer_rag` | 候选检索、可回答性判定、声明—证据绑定；校验候选可见、原句包含、对象一致。`backend/app/services/document_dual_layer_rag_service.py:1841`、`:1213`、`:1262`。 | 同时支持 ordinary KB、approved-derived／legacy 来源；这些来源策略不是病历事实层。候选支持检查也不是全记录完整性证明。`backend/app/services/document_dual_layer_rag_service.py:613`、`:647`、`:796`。 |
| 受控读取／解释 | query/find/open/read，解释候选、隔离 review、修订及发布复核。`backend/app/services/agent_controlled_excerpt_tool_service.py:4441`、`:4656`、`:4811`。 | 比 source_qa 多语义 review，但依赖已读材料、agent invocation 和具体协议；不能据此声称已扫描整次就诊。候选绑定与逐段支持契约见 `backend/app/services/document_source_limited_explanation_service.py:61`、`:382`。 |

### 与决策 C 的固定步骤对照

| 要求 | 当前核实结果 |
|---|---|
| 展开查找清单 | 双层 RAG 有 `question_targets`、resolved/unresolved claims；但未核实到覆盖病历维度的统一查找清单及“用户重点只做加法”的合并契约。`backend/app/services/document_dual_layer_rag_service.py:1221`、`:1323`。 |
| 全量扫描结构化数据 | 有**单文档、单章节／列表**穷举；多文档直接返回 limitation，且要求唯一、exhaustive-eligible 的锚点。`backend/app/services/document_structural_exhaustive_service.py:201`。 |
| 全表扫描 | 有按 IR 行列遍历、精确单元格条件选择及完整性检查；范围是一张表，不是全部病历。`backend/app/services/document_table_result_service.py:63`、`:71`。 |
| 检索原文／组织答案 | 已具备，且候选命中与真正读到的可引用单元有区分。`backend/app/services/source_qa_service.py:248`、`:258`、`:299`。 |
| 有界追线索 | source_qa 有补查，但由 `supplemented` 和调用／读取预算限制；不是需求指定的统一“最多两轮”流程。`backend/app/services/source_qa_service.py:630`、`:636`、`:695`。 |
| 逐条核对 | 受控解释存在逐段证据 review；双层 RAG 有逐 claim 绑定；source_qa 则主要做机械引用与局部名称检查，明确无独立模型核查。`backend/app/services/document_source_limited_explanation_service.py:61`；`backend/app/services/document_dual_layer_rag_service.py:1248`；`backend/app/services/source_qa_contract.py:160`；`backend/app/services/source_qa_service.py:560`。 |
| 找到／未找到／查找来源清单 | 范围遍历 receipt 有 returned/empty/unknown/partial ledger，但还不是跨文件、跨病历维度的统一结果契约。`backend/app/services/document_structural_exhaustive_service.py:328`。 |

另一个直接复用限制：`source_qa` 当前运行代码要求特定模型名及 thinking 关闭，否则报路由不匹配。它不是模型无关的领域问答服务。`backend/app/services/source_qa_service.py:620`。

**判定：检索、精确读取、来源绑定、范围覆盖凭据值得复用；现有任何一条完整顶层链路均不能直接认定满足病历问答。**

## Q7 引用与证据

### 已有格式及校验器

| 格式／机制 | 实际保证 |
|---|---|
| `《文档名》第 N 页` | 文本引用审计，从本次返回结果验证标题／页并处理未验证引用；不携带完整版本／块／bbox。`backend/app/services/tool_runtime/kb_citation_audit.py:17`、`:37`、`:330`。 |
| `[S1]` 等 source_qa 引用 | 必须是本次 sources 中已签发编号；检查语法、未知引用及外部链接伪装。不是逐句语义支持证明。`backend/app/services/source_qa_contract.py:99`。 |
| `source_ref`／HostReceiptRegistry | 请求／运行内 opaque handle，绑定 document、chunk、page、精确版本范围及文本哈希；持久化 receipt 有服务端 HMAC seal。`backend/app/services/knowledge_source_projection_service.py:250`、`:370`、`:488`。 |
| EvidenceToken | host 将工具真正返回的结果铸成 token；结果 JSON 不得混入 agent 自填平台来源字段，未知 token 被拒绝。`backend/app/services/tool_runtime/evidence_tokens.py:29`；`backend/app/services/tool_runtime/evidence_contract.py:214`。 |
| 原文读取 unit／结构 receipt | 绑定 doc/parse/projection，提交前重读并核对；穷举凭据另保存预期／返回／空／未知单元。`backend/app/services/document_source_reading_service.py:1909`；`backend/app/services/document_structural_exhaustive_service.py:328`。 |
| 受控解释 segment/evidence_refs | 逐段引用已读证据，review 的支持结论必须绑定该段自己的引用。`backend/app/services/document_source_limited_explanation_service.py:61`、`:122`、`:276`。 |
| rule_ref | 从规则资产或参考目录解析规则条目与摘录，是规则出处路径，不是通用病历原件定位。`backend/app/services/document_rule_citation_service.py:105`、`:194`、`:277`。 |

### 能否统一到“文件／版本／页／块／bbox”

**底层能覆盖大部分信息，但当前没有贯穿所有运行时的完整统一定位格式。**

- 文件／原件哈希：parse run 有 `source_file_id/source_file_sha256`。`backend/app/core/database_pg.py:1402`。
- 解析／检索版本：精确 scope 已有 doc/parse/projection 三元组，但不是“就诊数据版本”的业务定义。`backend/app/services/document_version_scope_service.py:88`。
- 页／块／bbox：canonical 投影 `source_ref` 保留 block、page、locator、bbox。`backend/app/services/document_retrieval_projection_service.py:1491`。
- 表格／行／单元格：IR 有身份、行列和定位，但 HTML 来源 cell bbox 为空。`backend/app/services/document_mineru_ir_service.py:2396`。
- SourceReceipt 和 EvidenceToken 当前本体没有统一的 file/block/bbox 显式字段；需通过精确来源关系取回，不能只靠展示引用字符串。`backend/app/services/knowledge_source_projection_service.py:370`；`backend/app/services/tool_runtime/evidence_tokens.py:29`。
- 历史读取存在冲突：当前绑定读取会重新解析活动版本，旧绑定可能报版本变化。因此“防止悄悄读新版本”已有机制，“旧分析永远可以重开旧原件／旧证据”未核实完成。`backend/app/services/document_source_reading_service.py:277`。

**判定：改造后复用。**D 节要求的“引用必须来自本次工具实际返回”已有强基础；统一定位和历史回放尚不能判定完成。

## Q8 使用方与隐藏依赖

以下是已核实的静态调用／导入关系；不代表这些分支在当前部署均已开启。

| 功能组 | 已核实使用方 |
|---|---|
| G1 摄入 | `kb_worker` 两处进入 canonical ingest。`backend/app/kb_worker.py:60`、`:343`。蒸馏 API 也接摄入请求。`backend/app/api/v1/document_distillation.py:1658`。 |
| G2 解析 | canonical、旧 inline context、workflow 文件读取均使用解析器，但参数不同；workflow 的所查路径是 `fast`。`backend/app/services/canonical_ingest_service.py:143`；`backend/app/services/ingest_service.py:138`；`backend/app/services/general_workflow_v2_executors.py:830`。 |
| G3 IR | canonical、parsed-content、结构 QA、workflow grounded extraction 使用。**workflow 不只是检索，还直接加载 IR。**`backend/app/services/canonical_ingest_service.py:242`；`backend/app/services/document_parsed_content_service.py:22`；`backend/app/services/document_structural_qa_adapter.py:20`；`backend/app/services/general_workflow_v2_executors.py:727`。 |
| G4 结构 | canonical 生成；投影、结构 QA、诊断读取；library 提供结构查阅／修复。`backend/app/services/canonical_ingest_service.py:599`；`backend/app/services/document_retrieval_projection_service.py:1227`；`backend/app/services/document_structural_qa_adapter.py:25`；`backend/app/api/v1/library.py:1248`、`:1325`。 |
| G5 表格／图形 | source_qa 表格读取、grounded chat 原图问答、library 结构检查；表格降级还影响 general task、workflow、Chat 的文件读取。`backend/app/services/source_qa_service.py:457`；`backend/app/services/document_grounded_chat_service.py:2509`；`backend/app/services/general_task_service.py:3470`；`backend/app/services/general_workflow_v2_executors.py:714`；`backend/app/api/v1/chat.py:990`。 |
| G6 索引 | canonical 写本地／PG／Qdrant；旧蒸馏 pipeline 和 kb_service 仍引用 source-run chunk 构造器。`backend/app/services/canonical_ingest_service.py:933`、`:1021`、`:1047`；`backend/app/services/document_distillation_pipeline.py:30`；`backend/app/services/kb_service.py:480`。 |
| G7 检索 | `search_skill_kb_tool`、kb_service、双层 RAG、MCP、旧 Chat tools、内容发布验证、LangGraph 审方节点。`backend/app/services/tool_runtime/search_skill_kb_tool.py:449`、`:570`；`backend/app/services/kb_service.py:1623`；`backend/app/mcp/tools.py:446`；`backend/app/llm/chat_tools.py:295`；`backend/app/services/content_deployment_service.py:1533`；`backend/app/graph/nodes/pre_retrieve_kb.py:21`、`backend/app/graph/nodes/retrieve_evidence.py:20`。 |
| G8 原文读取／穷举 | source_qa、受控摘录工具、表格结果服务；source-read 生命周期还被 agent host／adapter／executor 引用。`backend/app/services/source_qa_service.py:219`；`backend/app/services/agent_controlled_excerpt_tool_service.py:88`；`backend/app/services/document_table_result_service.py:8`；`backend/app/services/agent_runtime_phase6_host_service.py:629`；`backend/app/services/agent_runtime_chat_adapter.py:434`。 |
| G9 作答 | Chat 中单文档／多文档 handler 调 grounded；source_qa 由 Chat 接收后交 worker，adapter 负责分发／状态恢复。`backend/app/api/v1/chat.py:3249`、`:3339`、`:4563`；`backend/app/worker.py:926`；`backend/app/services/agent_runtime_chat_adapter.py:664`、`:1161`。 |
| G10 引用校验 | general task、deep_agent、workflow v2、pi finalizer 都依赖共用知识来源投影；不是 KB UI 独占。`backend/app/services/general_task_service.py:39`；`backend/app/services/deep_agent_tool_runtime_service.py:86`；`backend/app/services/general_workflow_v2_runtime.py:50`；`backend/app/services/agent_default_finalizer_service.py:24`。 |
| G11 蒸馏 | document_distillation API、工作台、发布、skill 知识投影；canonical **也依赖其 IR、scope 和 source packet 辅助函数**。`backend/app/api/v1/document_distillation.py:20`、`:86`、`:102`；`backend/app/services/canonical_ingest_service.py:217`。 |
| G12 Chat／pi | `agent_default_tool_spec_service` 暴露工具；executor 将 `document_source_quote` 交 Python 受控读取；finalizer 在发布前再验证。Node provider 也识别该工具协议。`backend/app/services/agent_default_tool_spec_service.py:490`；`backend/app/services/agent_default_tool_executor_service.py:390`；`backend/app/services/agent_default_finalizer_service.py:1061`；`agent-runtime/src/providers/yxdp-python-gateway.ts:283`。 |
| G13 前端接口 | 前端 API 调 library 的解析内容／表格／图形／修复接口；Chat 有来源展开接口及 source_qa 再验证。`frontend/src/lib/api.ts:9254`、`:9275`、`:9297`、`:9319`；`backend/app/api/v1/chat.py:4128`。 |
| G14 旧病历路径 | LangGraph build_document_sections、chart QC、general_agent_runtime、deep_agent；此外 **bootstrap、skill 创建、Chart Studio 也引用旧 section preset**。`backend/app/graph/nodes/build_document_sections.py:20`；`backend/app/graph/nodes/chart_qc_0603.py:24`；`backend/app/services/general_agent_runtime_service.py:203`；`backend/app/services/deep_agent_tool_runtime_service.py:24`；`backend/app/services/bootstrap.py:1279`；`backend/app/services/skill_authoring_service.py:8`；`backend/app/api/v1/chart_studio.py:29`。 |
| G15 运维／可用性 | KB API 使用检索诊断；parsed-content 也依赖诊断；library 使用知识可用性服务。`backend/app/api/v1/kb.py:39`；`backend/app/services/document_parsed_content_service.py:25`；`backend/app/api/v1/library.py:82`。 |

三个需要单独说明的运行环境：

- **general task／deep_agent：**两者复用 `search_skill_kb` 构造器，不等于直接调用 `source_qa`。前者构造工具 executor，后者建立 tool catalog。`backend/app/services/general_task_service.py:3286`、`:3343`；`backend/app/services/deep_agent_tool_runtime_service.py:2337`。
- **workflow v2：**知识检索节点调用 general task 的工具构造器，再执行 `search_skill_kb`，范围与 skill 参考资料绑定及 ACL 相交；这是隐藏的运行时依赖。`backend/app/services/general_workflow_v2_executors.py:933`。
- **external：**通过 adapter 间接进入 general task 或 review service。generic JSON/file adapter 当前拒绝外部传 `kb_doc_ids`；case-review adapter 则接受／要求相应 KB 输入。这不是已经通用化的病历问答入口。`backend/app/external/adapters.py:225`、`:329`、`:931`。

## Q9 知识库／蒸馏专用部分

以下是**病历事实底座不需要原样继承**的业务部分，而不是按文件名整包删除。

1. **知识条目审核、知识集合、蒸馏版本发布、target 合并、skill 派生知识投影。**其数据对象是 knowledge items、distilled versions、approved grounding candidates，不是就诊事实记录。  
   依据：`backend/app/services/document_distillation_publish_service.py:138`、`:582`；`backend/app/services/document_distillation_skill_projection_service.py:18`；`backend/app/core/database_pg.py:1283`。

2. **普通知识、审核派生知识、seed 的检索分层和生命周期。**病历原始事实没有自动成为 approved-derived／seed 知识的需求。  
   依据：`backend/app/services/canonical_ingest_service.py:53`；`backend/app/services/document_retrieval_gateway.py:1222`。

3. **规则集合的知识资产身份、绑定和规则引用。**例如 `knowledge_asset_service` 为 rule collection 创建非检索 KB 身份，`document_rule_citation_service` 解析规则资产出处。  
   依据：`backend/app/services/knowledge_asset_service.py:26`；`backend/app/services/document_rule_citation_service.py:277`。

4. **KB 分层／科室可见性、skill reference 绑定策略。**检索算法可共用，但这些授权语义不能直接充当“就诊绑定即权限边界”。  
   依据：`backend/app/services/library_access_service.py:100`、`:149`。

5. **蒸馏输入治理。**旧 manifest 明确拒绝 `phi_attestation=True`，带知识来源 authority/clearance 和提交策略。不能原样作为病历摄入入口。  
   依据：`backend/app/services/document_distillation_pipeline.py:190`、`:213`、`:244`。

**不能误判为知识库专用的部分：**

- `document_distillation_ir_service`、scope 辅助函数、pipeline 中 `build_source_packet` 已被 canonical 共用。`backend/app/services/canonical_ingest_service.py:217`。
- `knowledge_source_projection_service` 是多个运行时的来源凭据基础，名称虽有 knowledge，却不只是知识蒸馏。使用方见 Q8。
- `knowledge_ocr_policy_service` 当前是知识文档 OCR 授权策略，但它控制 canonical 外传／可信本地 OCR 的边界；病历要适配其策略，不能直接绕过。`backend/app/services/knowledge_ocr_policy_service.py:1`；`backend/app/services/document_parse_orchestrator_service.py:547`。
- `document_source_coverage_service` 可借用遍历和哈希能力，但其状态包含 `no_eligible_knowledge`，不能直接等同于“病历未发现某事实”。`backend/app/services/document_source_coverage_service.py:9`。

## Q10 复用判定、最大风险与未核实事项

改动量是**静态范围估计，不是排期**：小＝局部适配；中＝多个接口／存储契约联动；大＝当前完整行为尚不存在。均为评审推断。

| 功能组 | 判定 | 改动量与理由 |
|---|---|---|
| G1 摄入编排 | **改造后复用** | **中**：异步请求、阶段、激活已有；所有者和状态仍在 KB。`backend/app/services/document_ingest_request_service.py:109`、`:584`。 |
| G2 解析适配 | **改造后复用** | **中**：已有逐页文本/OCR 分流和结构旁路，但存在页数上限、短页置空及可信度缺口。`backend/app/parsing/vlm_ocr_parser.py:282`、`:333`；`backend/app/parsing/fast_parser.py:53`。 |
| G3 IR | **改造后复用** | **中**：块／表／单元格结构值得保留；归属 FK 和完整转录语义需适配。`backend/app/core/database_pg.py:5762`；`backend/app/services/document_table_page_safety_service.py:202`。 |
| G4 文档结构 | **改造后复用** | **中**：范围与层级可用；当前标题驱动逻辑不能直接完成文书边界识别。`backend/app/core/database_pg.py:1527`；`backend/app/services/document_structure_annotation_service.py:490`。 |
| G5 表格／图形 | **改造后复用** | **中**：表格结构、逐行读取、渲染已有；cell bbox 和降级完整性限制仍在。`backend/app/services/document_mineru_ir_service.py:2411`；`backend/app/services/document_table_result_service.py:71`。 |
| G6 投影／索引 | **改造后复用** | **中**：canonical 投影及精确身份可用，KB 所有权和排除策略需适配。`backend/app/core/database_pg.py:1564`；`backend/app/services/document_retrieval_projection_service.py:1444`。 |
| G7 检索 | **改造后复用** | **中**：PG/Qdrant 集合过滤算法可直接沿用，授权与就诊范围需改造。`backend/app/retrieval/pg_fts.py:529`；`backend/app/retrieval/vector_qdrant.py:757`；`backend/app/services/document_retrieval_gateway.py:1135`。 |
| G8 读取／穷举 | **改造后复用** | **中**：精确读取、遍历 ledger 可用；当前穷举仅单文档局部范围。`backend/app/services/document_structural_exhaustive_service.py:201`。 |
| G9 病历问答底座 | **改造后复用** | **大**：组件齐备不等于决策 C 闭环已具备；source_qa 无独立语义核验，全就诊扫描未核实实现。`backend/app/services/source_qa_service.py:551`；`backend/app/services/document_structural_exhaustive_service.py:211`。 |
| G10 引用／证据 | **改造后复用** | **中**：本次返回来源约束可用；统一定位、不同 receipt/token 贯通和历史回放需适配。`backend/app/services/knowledge_source_projection_service.py:370`；`backend/app/services/tool_runtime/evidence_tokens.py:29`；`backend/app/services/document_source_reading_service.py:291`。 |
| G11 知识蒸馏业务 | **知识库专用（保留但病历不用）** | 病历不接入其业务闭环；**小**，限业务依赖隔离，不含共享 IR。`backend/app/services/document_distillation_publish_service.py:582`；`backend/app/services/canonical_ingest_service.py:217`。 |
| G12 Chat／pi 接线 | **改造后复用** | **中**：工具网关及发布校验可保留，绑定和调用契约仍是 document/KB/chat。`backend/app/services/agent_default_tool_executor_service.py:390`；`backend/app/services/source_qa_service.py:34`。 |
| G13 查阅／接口 | **改造后复用** | **中**；其中 **PDF 渲染函数／组件可直接复用，小**。文件授权、当前版本及引用跳转需适配。`backend/app/api/v1/library.py:1240`、`:1292`；`frontend/src/components/document-distillation/SourcePdfCanvas.tsx:54`。 |
| G14 旧病历扫描／报告 | **建议淘汰** | **中**：标题切分、合并及 case 缓存不符合新文书契约，且仍有多个旧运行时依赖；不是现在删除的授权。`backend/app/services/document_section_service.py:885`、`:921`、`:1218`；`backend/app/services/deep_agent_tool_runtime_service.py:23`。 |
| G15 诊断／生命周期工具 | **改造后复用** | **中**：三端一致性检查有价值；清理依赖图必须跟随新归属，否则易漏删／误处理。`backend/app/services/document_retrieval_diagnostics_service.py:213`；`backend/app/services/document_rag_reset_service.py:111`。 |

旧 `document_source` 独立索引属于**兼容路径的淘汰候选**，不是可以立即删除的死代码：当前仍保留未收敛文档的 fallback，并有实际使用方。`backend/app/services/document_grounded_chat_service.py:2341`；`backend/app/services/kb_service.py:480`。

### 最大风险

1. **遗漏被误当成“没有”。**短页置空、表格页隔离、视觉块不入投影、局部穷举都可能造成事实缺失；检索空结果不能推出病历未记载。`backend/app/parsing/fast_parser.py:53`；`backend/app/services/document_table_page_safety_service.py:202`；`backend/app/services/document_retrieval_projection_service.py:1459`。
2. **将 KB 可见性误用为患者权限。**当前授权来自 KB 可见性／skill reference 绑定，向量层又依赖上游 resolver；仅传就诊 doc_ids 不足以建立权限边界。`backend/app/services/library_access_service.py:107`、`:149`；`backend/app/retrieval/vector_qdrant.py:817`。
3. **版本身份存在，但历史回放不一定成立。**读取服务会拒绝与当前活动版本不一致的绑定，和“历史分析仍引用旧版本”的需求不能直接画等号。`backend/app/services/document_source_reading_service.py:291`。
4. **把来源校验误当逐条事实核对。**source_qa 明确无独立语义核验；合法 S 引用只证明引用被签发，不能证明每条答案都被支持或事实找全。`backend/app/services/source_qa_contract.py:129`；`backend/app/services/source_qa_service.py:551`。
5. **按名称清理会破坏共用底座。**canonical 依赖蒸馏文件中的 IR 辅助函数；workflow、MCP、pi 和旧临床节点都依赖检索／证据服务。`backend/app/services/canonical_ingest_service.py:217`；`backend/app/services/general_workflow_v2_executors.py:933`；`backend/app/mcp/tools.py:446`。

### 没有核实清楚的事项

- **实际数据库约束与数据状态：未核实。**本次未连库，不能确认初始化 FK、活动指针、IR 制品和三端索引在现有数据上均一致；代码声明与实际落库是两种证据。
- **当前启用分支：未核实。**未读取部署运行状态，不能确认 source_qa、受控解释、结构 QA、visual QA、legacy 分支的实际流量占比。
- **院内 MinerU 能力：未核实。**未调用真实服务；分页可靠性、复杂合并表、扫描质量、单元格几何及速度没有运行证据。院内部署仍存在分页降级路径，canonical 有相应拒绝检查。`ocr-adapter/app/backends/mineru_selfhost.py:525`；`backend/app/services/document_parse_orchestrator_service.py:572`。
- **逐页可信度持久化／展示闭环：未核实。**已确认逐页 source，但没有确认统一 confidence 及完整 UI 消费路径；不能认定满足决策 B。
- **所有历史引用都能重开旧文件／旧 IR：未核实。**已确认当前读取的版本漂移保护，未完成所有历史来源接口的回放核查。`backend/app/services/document_source_reading_service.py:250`。
- **动态调用与删除安全：未完全核实。**Q8 是静态已证实使用方，不是运行覆盖率报告，不能据此直接形成安全删除清单。
- **Excel／HIS 到第 3 层病历维度的完整链路：未核实。**通用文件解析或 native table packet 的存在，不构成按就诊归属及维度整理已经实现的证据。

**评审结论：NOT READY——当前体系尚不能直接满足病历中心与病历问答验收；“共用现有文档引擎、按功能改造复用”的方向具有明确代码基础。**


---

## 附：Claude 核对记录（2026-09-26）

本报告由 Codex `gpt-6-astra`（推理强度 medium，只读）生成，提示词见 `prompts/doc-engine-reuse-assessment.prompt.md`，运行日志见 `prompts/doc-engine-reuse-assessment.codex.log`。Claude 对其中会影响设计决策的结论逐条对照代码核实，**全部属实**：

| 结论 | 核对位置 | 结果 |
|---|---|---|
| parse run 与摄入请求被外键绑定到 `kb_documents` | `core/database_pg.py:5761-5763`、`:1324` | 属实 |
| fast 解析会把去除空白后不足 50 字的页面置为空 | `parsing/fast_parser.py:10`、`:53` | 属实 |
| 从 MinerU HTML 重建的单元格，其 bbox 写死为 None | `services/document_mineru_ir_service.py:2411` | 属实 |
| 读取服务在版本变化时报 `reading_version_changed`（历史回放不成立） | `services/document_source_reading_service.py` 约 `:292` | 属实 |
| source_qa 写死模型为 `qwen3.8-27b`，且要求 thinking 关闭 | `services/source_qa_service.py:620` | 属实 |
| 结构穷举只支持单个文档，多文档直接返回限制 | `services/document_structural_exhaustive_service.py:211` | 属实 |
| canonical 解析未使用截断模式 | `services/document_parse_orchestrator_service.py:549` | 属实（此前会话中已核实） |

补充报告中标为"未核实"的一项：本机**实际部署**的 `VLM_OCR_MAX_PAGES` 为 **100**（代码默认值为 240）。依据：2026-09-26 解析 119 页样例时报错 `119 OCR pages > limit 100`，见 `emr-sample-parse-probe-2026-09-26.md`。
