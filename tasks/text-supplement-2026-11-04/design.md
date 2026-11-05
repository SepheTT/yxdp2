# 资料库“正文补录”方案

**结论：复用现有结构修复入口，新增 `repair_kind=text_supplement`。人工对照原图确认后，生成同一资料的新解析版本，只重建该文档的检索投影。保留原 PDF、原始 OCR、旧 IR 和旧投影。**

补录和识别正文具有相同的检索、读取、引用能力。补录来源只作为内部审计字段保存。资料问答、技能结果、批量报告及其出处卡片均不显示“人工补录”或同义标签。资料库的解析内容、切片和原文查看入口显示补录痕迹。

**对齐后修订（2026-11-04）：用户已定，本批58份由Claude对照原图复核后代确认，记录“Claude 代核”；同时实现药师补录与确认界面。写权限维持文档所有者中的管理员。导入与确认仍是两个动作，JSON不能声明已确认。** 具体契约见第11节；逐项对齐见 [alignment.md](alignment.md)。

**当前 content_release 不携带修复后的 IR。中间机补录不会自动出现在验证机。首期应拦截会丢失补录的内容发布；需要两机一致时，在目标机导入草稿并重新确认。自动携带补录另立 Later 阶段。**

## 1. 目标、范围和证据边界

- 目标：修复原件上确实存在的少量漏行、错字和拆开的标题。不能添加原件没有的内容。
- 完成条件：一份真实说明书补录后，资料问答与技能能读取并引用新增正文；引用核对通过；出处卡片无补录标签；资料库可查谁补、谁确认、何时、哪页哪处、原图和前后文本；回退后新请求恢复旧内容，历史回答仍能打开原引用。
- 原因链：原图有字 → MinerU 漏识别或识别错误 → IR 缺失或错误 → 投影缺失或章节错误 → 检索、读取无法取得正确正文。修复应发生在 IR 版本层，不能只给检索库追加几段文字。
- 规模：核实报告统计113份，真丢行49、错字/标题拆开24、原件不全14、误报26。**对齐后修订：按verified-results.json逐份统计，49份真丢行中36份补录、13份换文件；24份错字/拆标题中22份补录、2份换文件。报告正文把需换文件的15份都归入真丢行，分类措辞不准确；58份总量不变。** 本批处理58份；29份换文件，26份本次筛查项不处理。[report.md](../kb-chunking-direction-2026-11-04/verify-manual-list/report.md)，第3–25行。统计口径见第11.6节。
- 上述结论按文档主问题去重。同一文档仍可能有多处不同问题，不能把 58 份当成 58 条补录。
- 原 Excel 缺失、表2的20份名单未取得，报告已说明，不能把113份视为全量覆盖。指定目录本次未找到 `.xlsx` 实体，只有 `说明书人工处理清单-核实版-20261104.xlsx.inspect.ndjson`。已只读核对其第3行的“汇总”表：A6:B16、A19:M132，与报告的49/14/24/26/113/29/58一致。它是导出检查证据，不能替代打开工作簿验证；样式、公式和原工作簿未核实。

核对基线：本机 HEAD `a22b634a7ead18c62a2a854fea5c6f38c34a68cf`，2026-11-04。工作区已有其他未提交修改，本次不处理。以下“现有”均指本机代码，未证明两机已部署。已先读 `AGENTS.md` 第17–30行及 `00_READ_FIRST_FOR_CODER_CLAUDE.md` 第17–31行。本次只读文件、核对代码并写本文；未读 `.env` 或凭据，未调用模型，未运行数据修复、测试、部署或提交。

## 2. 现有机制核对

下表路径均相对仓库根目录。行号为上述基线的实际代码位置。

| 机制 | 文件与行号 | 已核实事实及设计含义 |
| --- | --- | --- |
| 表格修复 | `backend/app/services/document_structure_repair_service.py:372–514` | 校验活动解析、IR/raw/candidate哈希；保存不可变修复与凭据；提交单文档 `structure_repair` 请求。不是普通文本编辑接口。 |
| 扫描表格原图确认 | `backend/app/services/document_failed_table_repair_service.py:203–224` | 服务端校验PDF哈希，重渲染全页，比对图像哈希，绑定页码、bbox、candidate、payload及确认人。可复用方法，不能原样冒充正文确认凭据。 |
| PDF文字层核验 | `backend/app/services/document_structure_repair_service.py:262–338,407–422` | 正常表格使用PDF文字层逐片段比对；失败/不可信表格才走图像确认。本批扫描件无文字层，正文不能强走前一路。 |
| 两种修复及新 IR | `backend/app/services/document_structure_repair_service.py:910–1072` | 深拷贝旧IR，只支持 `table/figure_graph`，未知类型拒绝；重算派生信息、coverage、结构产物，保留raw，记录父版本与修复身份。 |
| 状态 | `backend/app/services/document_structure_repair_service.py:655–730`；`canonical_ingest_service.py:3014–3041` | 精确parse/projection对处于活动才叫active；成功后被替代叫stale；partial映射blocked。v3中结构修复免重复OCR策略确认，但仍受active模式门禁。blocked不等于所有投影校验失败。 |
| 数据库限制 | `backend/app/core/database_pg.py:1826–1852,6628–6670` | 修复表CHECK只允许table/figure_graph。新增枚举必须同步表定义和已有数据库迁移，不能只改Python分支。 |
| API和权限 | `backend/app/api/v1/library.py:1385–1464,1548–1581` | 表格POST、状态GET、流程图POST都要求admin，且 `owner_user_id == current_user.user_id`。不是任意管理员都能修别人文档。 |
| 修复交互 | `frontend/src/components/library/DocumentParsedContentDrawer.tsx:184,556–607,631–675,910–943` | 前端同样限制所有者管理员；原图确认在修改文本后失效；提交期望版本；轮询active/failed/stale/blocked；流程图走同一激活链路。 |
| 入库与激活 | `backend/app/services/canonical_ingest_service.py:3160–3296,696–759,1096–1123,2983–3041,1620–1668,1744–1836` | structure_repair创建新parse，持久化新IR，再生成annotation/projection、写向量、三方核验，最后带lease和旧指针条件激活精确版本对。 |
| 仅重投影 | `backend/app/services/canonical_ingest_service.py:3393–3428` | `projection_repair`固定读取已有IR，不重新解析，也不能改解析事实。它不能直接承担第一次正文补录；可用于补录版本之后重建索引。 |
| 保留修复 | `backend/app/services/canonical_ingest_service.py:3430–3456,3546–3558` | 相同基础身份的ensure优先复用活动人工修复；部分规则升级重建遇人工修复会拒绝覆盖。不能假设所有显式reparse都会自动重放补录。 |
| 版本存储与回退 | `backend/app/services/document_ir_repository_service.py:1–13`；`canonical_ingest_service.py:2087–2268` | 版本化产物按指针读并校验哈希；已有精确parse/projection对回退函数，含旧指针、产物、annotation、三方索引及计数核验。本次未在library/kb路由和资料库组件中找到对应用户回退入口，需补接。 |
| 正文投影 | `backend/app/services/document_retrieval_projection_service.py:1544–1553,1565–1685,1700–1765` | `_emit_windows`生成精确evidence和char范围；正文source_ref由白名单重新组装，不会自动透传IR新增provenance；正文当前未传evidence_segments。需显式接入。 |
| 证据回放与边界 | 同文件 `2220–2238,2316–2328,2470–2546` | 按block及字符区间重放正文；MinerU边界凭据绑定页码、bbox、文件哈希和全文哈希。另换source_type不会自动获得人工真实性证明。 |
| IR哈希 | `backend/app/services/document_distillation_ir_service.py:220–225,292–319` | 公用派生重建负责IR哈希，覆盖block_hash和source_boundary_receipt等。改变正文时还必须重算该块text_hash/block_hash，不能只调用派生重建。 |
| 标题与顺序 | `backend/app/services/document_label_heading_service.py:39–108`；`document_structure_annotation_service.py:91–150,453–503` | 标准【】标题确定性切成虚拟span；排除“参见【】”等正文引用；以页码、page_order_index等建立阅读顺序。边界未通过的块不能建立章节。 |
| 技能读取与审计 | `backend/app/services/tool_runtime/read_skill_kb_section_tool.py:320–348,383–385`；`kb_citation_audit.py:41–84,194–213` | 章节读取open精确canonical child，只交付实际读到的范围；引用按实际交付文本及Host凭据核对。不能凭“是补录”跳过。两处短文件名均在 `services/tool_runtime/` 下。 |
| Evidence Token | `backend/app/services/tool_runtime/evidence_tokens.py:30–48,72–91,95–138` | token保存实际交付引文、chunk及Host不透明source_ref。这里的source_ref是句柄，不是IR结构定位字典；不能把补录JSON塞进去。 |
| 资料问答 revalidate | `backend/app/services/source_qa_service.py:935–969`；`document_source_reading_service.py:279–328,2301–2365` | 发布前重读所选证据、核对精确身份与文本；历史查看可读曾活动的旧投影，仍核验权限与可用性。进行中的旧版本请求应按既有版本冲突处理，不能静默切到补录版。 |
| 历史展示 | `backend/app/services/chat_evidence_display_service.py:43–65,278–315` | 使用回答冻结的parse/projection/IR身份载入历史产物，回放引用文本，不用最新IR替代。 |
| 技能资料身份（#1287对应机制） | `backend/app/services/skill_reference_scope_service.py:68–118,154–184` | 新身份按file_id+文件sha256；旧身份通过同文件、同字节的历史投影证明兼容，历史缺失则拒绝。仅换解析不会构成文件变化。 |
| 说明书确认卡（#1292对应机制） | `backend/app/services/document_file_identity_service.py:9–22,63–83,106–110`；`document_identity_service.py:213–224` | 人工确认按文件身份保留；抽取定位仍按精确投影核对；相同文件激活新投影不撤销人工确认。不应把“确认卡仍确认”理解成定位缓存仍可复用。 |
| 内容发布 | `backend/app/services/content_release_service.py:656–677,858–934`；`content_deployment_service.py:1215–1262,1824–1834` | 引用漂移检查调用matches_current；上传知识包只含原文件及metadata，content_hash不含IR/repair。目标端ensure解析或复用已有同文件，不会收到中间机补录。 |
| 资料库入口 | `frontend/src/components/library/FileDetailPanel.tsx:1206–1218`；`DocumentParsedContentDrawer.tsx:303,356,383–427`；`backend/app/services/document_parsed_content_service.py:168–204` | 原文预览、索引诊断、解析内容是不同入口。解析单元已有source_ref。切片诊断组件为 `frontend/src/components/kb/KbPreviewDrawer.tsx:64–87`，需补展示元数据，不能只改一个弹窗。 |
| 出处展示 | `frontend/src/components/chat/SourceQaSources.tsx:100–108`；`knowledge-sources/AnswerSources.tsx:24–34`；`result-view/SourcePanel.tsx:190–223`；`skill-run/RunResultRenderer.tsx:91–103` | 资料问答显示标题/位置/摘录；通用来源组件只展示投影白名单；技能与批量入口共享结果组件。SourcePanel已有“supplement”表示运行附加资料，与正文补录不是同一概念。 |
| 公开数据与模型视图 | `backend/app/services/knowledge_source_projection_service.py:438–454`；`source_qa_model_view.py:22–45`；`tool_runtime/search_skill_kb_tool.py:632–654` | 公开出处为Host白名单；技能搜索可返回structural_ref；资料问答的去内部身份函数不会自动删任意provenance。因此必须在模型视图和公开DTO中显式隔离补录审计。 |

## 3. 最小数据与权限设计（拟新增）

### 3.1 两层保存，避免未确认内容生效

新增一张正文补录草稿表。只管理待确认文本、修订和审核，不直接写IR或检索库。字段：`draft_id`、`revision`、存储状态、文档/基础版本身份、`payload_json`、追加式审核历史、创建/修改/导入账号与时间、`applied_repair_id`。存储可保留草稿与repair/request各自的生命周期字段；**界面只读取服务端统一的8态`ui_state`（第11.2节）**，不透传两种含义不同的stale让前端猜。

确认文本、页码、位置或bbox一经修改，产生新修订，退回pending；旧确认和拒绝事件保留。审核历史由服务端追加。内部approved对应界面confirmed，仅表示允许应用，不表示已经active。

同一文档、同一基础版本的一组approved修订，冻结成现有 `document_structure_repairs` 的**一条** `text_supplement` 记录。`repair_payload_json`放有序操作列表；`source_span_receipts_json`放逐项确认凭据。`source_item_id`使用服务端生成的补录组定位符，不伪造MinerU原始item。草稿修订ID及确认快照随修复保存。

仅扩展现有repair_kind检查及构建分支。继续用现有ingest队列、版本存储、激活锁和状态查询，不新增服务或第二套索引链路。

### 3.2 每项必需数据

| 数据 | 规则 |
| --- | --- |
| 身份 | doc_id、file_id、source_file_sha256、base_parse_run_id、base_document_ir_hash、raw_artifact_hash；绑定当前活动文档，不按文件名猜。 |
| 页与原图 | PDF物理页码，从1开始；编辑器坐标系`page_image_normalized_1000/v1`；服务端原页图哈希、所选区域和渲染参数。保存确认时图像快照；与原始MinerU框的映射见第11.3节。 |
| 插入位置 | 两段之间统一`after`前一正文单元并绑定后一单元；页首`before`第一正文单元，页尾`after`最后正文单元；表格/图形可作外部锚点，页眉页脚不可。段内插入增加char_offset；详见第11.4节。bbox只用于原图对照。 |
| 类型 | `insert_missing_lines`、`correct_text`、`restore_heading`。类型是处理目的，另存插入/区间替换操作。 |
| 原文保护 | 目标块ID、块哈希、被替换的原文及半开字符区间；插入前后短上下文。区间统一按Python Unicode字符计数，前端处理UTF-16差异。 |
| 新文本 | 精确抄录内容。只做确定性的换行编码处理；不自动改数字、单位、符号、繁简或临床措辞。 |
| 审计 | 拟稿来源、实际导入/编辑账号、各修订时间；确认类型`human/claude_proxy`、授权人账号、确认时间、理由及代核执行凭据；服务端生成，不采信JSON自称“已确认”（第11.1节）。 |
| 确认绑定 | draft_id+revision、最终payload_hash、文件/基础IR身份、原页图哈希、bbox、目标锚点哈希。重复提交复用同一冻结凭据。 |

确认前服务端再次校验原PDF字节哈希、页码范围、bbox、目标文本和活动版本，并核对确认方打开的原图哈希。复用现有原图渲染方法，新增正文专用的版本化确认凭据；不是复用`table-image-confirmation/v1`类型名。**图像哈希只证明对照的是哪张图，文字正确仍由人工或已授权的Claude逐字复核承担。**

权限已定，延续“文档所有者中的管理员”。草稿导入、修改、确认、应用和回退均服务端逐文档校验。资料库痕迹只向有文档读取权限的人展示；写权限不因可读而放开。不允许跨所有者代核；本批若属于多个所有者，分别取得其管理员授权。不能授权的条目列为阻塞，不自动转移所有权。

## 4. 从确认到新版本

1. 按doc_id和基础版本归组。校验草稿修订未变、确认仍有效、操作不重叠。一个文档一次应用一组。不同文档各有请求和结果，不假装全批次原子成功。
2. 冻结repair及逐项凭据。入队 `operation_kind=structure_repair`。原文件ID与sha256不变；新的是解析版本与投影版本。界面称“正文版本”，避免误称替换了PDF。
3. 深拷贝活动IR。插入内容形成普通paragraph/section_heading块，ID由修复与操作身份确定。更正只作用于声明区间，生成新版本中的修改块，保存旧块身份与前后文本；旧IR不变。
4. 同一块多处区间均相对同一基础文本校验，再从后往前应用。缺句在段中时支持段内插入，不能强迫挪到段尾。拆标题只允许同页、完整正文序列中相邻的最多两段，取前段后缀和后段前缀作为同一操作组，合成完整【标题】；只移除确认残字，保留剩余正文（第11.4节）。
5. 顺序按基础IR阅读顺序与显式锚点插入。同锚点多条记录使用确认后的sequence。新IR内对受影响页的单元顺序作确定性整数重排，保持原有块、表格、图片的相对次序；同步这些对象实际使用的order字段及跨页顺序映射。不能简单append到blocks末尾，不能用小数page_order_index。
6. 重算所有文字、顺序或来源发生变化的块的text_hash/block_hash，生成确认边界凭据；重建IR派生字段、coverage、结构产物和annotation。raw保持原样。新版本清单保存repair、父版本和累计补录来源。已有人工表格/流程图修复随克隆保留。
7. 用现有v3投影重建**整个该文档**的children、parents、reading groups及章节目录。写kb_chunks、PG FTS和Qdrant；完成现有三方核验后，带旧指针条件激活新parse/projection对。无需全库重建、重新OCR或调用生成模型。未来向量生成仍使用既有embedding链路；本次不执行。
8. 草稿只有在精确新版本对active后才显示“已生效”。失败保留确认快照和失败阶段，可按同一修复重试；不得再生成一组新的重复正文。

**边界校验必须新增一个窄分支。**人工块内部使用专用source_type和 `provenance=manual_supplement`，但不能因换类型就绕过校验。结构标注、投影准入及投影验证均验证正文确认凭据：账号/时间来自冻结记录，文件、页图、bbox、payload、基础版本和最终文本哈希一致。未确认、凭据缺失或不一致一律拒绝生成可激活版本。不能伪造 `pymupdf verified` 或 `mineru ocr_accepted`。

更正块含未改OCR正文时，保存分段映射：未改段回指基础IR块及原区间，修改段回指确认凭据。重新组合必须等于新块全文。原OCR整块凭据只能作为基础证据保存，不能原封不动贴到已改文字上。确认凭据绑定文件、基础版本和最终操作文本；新投影在外层绑定新parse及IR哈希，避免把新IR哈希循环写入自身凭据。后续修复继承的确认事实按不可变祖先版本核验，不改写旧确认时间或冒充本轮重新确认。

### 标题挂章节

完整【贮藏】等标题交给现有label-heading识别与annotation。独立标题按heading放到正文前；同块标题由既有虚拟span切分，char偏移仍指向真实IR块。用“标题+正文+下一标题”验证章节范围，覆盖跨页正文。正文里的“参见【禁忌】”仍不能建立新章节。

不能仅修改 `section_path` 或给chunk追加标题标签。当前投影在 `table_page_safety is not None` 时会清空annotation上下文（投影服务第1535–1539行）。首份样本必须查此状态，验证实际路径；不能为补标题关闭表格安全门禁。若因此不能挂章节，应暴露为明确阻塞项，先单独确定必要的最小修复范围，不把“生成了heading块”当成验收通过。

### 状态与回退

**对齐后修订：下面是内部执行状态，不直接作为界面状态。统一8态、继承版本判定、反向草稿与回退预览见第11.2、11.5节。**

- queued/running：尚未生效，继续使用旧活动版本。
- active：精确新parse/projection对已激活。
- failed：执行或验证失败，展示阶段/错误，旧活动版本保持可用。
- blocked：沿用请求partial语义，展示具体门禁原因。不能把任何失败都叫blocked，也不能把blocked显示成“部分正文已生效”。
- stale：基础文件/版本变化，或该修复版本后来被替代。停止轮询。待确认草稿需重新核对定位，不自动搬到新版本。

新增受同权限保护的版本列表和回退入口，调用已有`rollback_active_projection_pair`。提交目标与期望当前的精确版本对、回退影响预览哈希及原因。目标缺产物或索引则明确失败。回退切换整个文档版本，不删除历史。仅撤销一处时，服务端生成`revert_operation`反向草稿，再确认、应用；允许精确删除新增文字或恢复原文，不开放任意删除OCR正文。后续修改重叠时拒绝自动反向（第11.5节）。

## 5. 引用、读取和显示

### 内部证据

投影正文继续使用 `unit_kind=block`、真实block_id、页码、bbox和char_start/char_end。新增Host内部定位：repair_id、operation_id、确认凭据哈希及 `provenance=manual_supplement`。这些字段放入受哈希约束的边界凭据，并显式传入投影source_ref；不能只附在不参加哈希的自由字段里。

`evidence_text`只含真实补录/更正后的正文，`search_text`照常可含章节上下文。两者都不拼接“人工补录”、账号或确认说明。`evidence_segments`使用新块坐标记录OCR段与补录段及其来源；投影窗口保留与自身相交的段，并记录裁切后的对应范围。整段新增只有补录段；混合块不能把未改OCR段全部标成人工抄录。重复更正时从父版本映射累计，不丢上一轮来源。

投影验证除了现有字符回放，还核对补录确认凭据及分段重组。验证入口须能从冻结产物取到所需证明，不能依赖会被继续编辑的草稿现状。旧版本按旧契约校验，不能改写旧IR、旧receipt或旧publication。

### 现有引用链路继续成立

- 资料问答读取当前canonical投影；发布前照常revalidate。不能只按页码认为“原图里大概有这句话”。
- 技能的search/read工具从同一活动投影取正文，保持现有Host读取凭据、实际交付范围、Evidence Token和kb_citation_audit。未读到补录片仍不能引用它。
- IR中的source_ref字典与技能token中的不透明source_ref句柄保持各自语义。无需新增一种公开“人工来源”。
- 来源正文类型仍是paragraph/heading，公开来源仍是原资料。不能设为 `source_kind=supplement`；它在结果组件中已有“运行附加资料”的含义。
- 回答冻结parse、projection、IR、chunk及文本哈希。后续补录或回退不改历史答案。旧答案按旧投影打开；权限撤销、资料不可用或历史产物损坏仍按现有机制拒绝，不退回当前文本冒充旧来源。

### 显示隔离

| 入口 | 显示 |
| --- | --- |
| 资料问答来源、通用聊天出处 | 资料名称、页码/位置、引用正文。无补录标签、操作人、确认人及补录说明。 |
| 技能单次结果、表格/病历批量报告及出处展开 | 同上。覆盖AuthorResult/SourcePanel与AnswerSources两条展示路径，不只测试一个来源chip。 |
| 资料库解析内容、结构/章节单元、切片诊断 | 补录/更正范围高亮；谁拟稿/导入/修改、谁确认、时间、对照PDF第几页、位置、原图、前后文本和版本。未改OCR部分保持原展示。 |
| 资料库原文预览 | 原PDF保持不变。在资料库预览外围提供“本页正文补录”列表及原图区域定位。补录文本不烧录进PDF，不假称扫描原件已改变。 |
| 资料库旧版本 | 显示该版本实际包含的补录，能打开确认时原图。后续版本的补录不能倒灌到旧版。 |

后端公开出处DTO使用白名单；模型可见结果也剥离补录审计，防止模型将标签写回答案。Host原始证据和冻结凭据保留。不能靠前端隐藏一个Badge解决，也不能用全局字符串替换清洗答案。**对齐后修订：推荐统一中性识别提示，不按有无补录分支；表格关系、图中文字等具体风险继续提示。** 内部凭据不得把补录伪称为程序识别，也不得据局部确认声称整份已核验。三案比较及最小接入范围见第11.7节。

资料库读取可返回补录详情；回答来源读取不返回这组详情。相同PDF查看器若复用，痕迹叠层由资料库调用入口开启，不能泄漏到出处卡片里的PDF预览。

## 6. 已发布技能、确认卡、发布和两机

### 已发布技能

按当前本机代码，同file_id、同PDF sha256的补录，不应触发“资料已变”或 `general_skill_published_reference_drift`。不需要改技能绑定、自动重发技能或重写已发布basis/proof。新运行取得新正文版本；历史运行继续保留自己的证据版本。

旧技能若仍保存含parse/projection的历史身份，依赖保留的投影历史兼容。历史缺失、PDF真的替换、文件映射改变或权限变化仍可能合法阻塞，不能一概豁免。该结论仅针对引用身份门禁，不承诺其他试跑、可用性门禁一定通过。

### 说明书确认卡

沿用按文件确认，补录不撤销同文件的既有人工确认。不自动修改已确认的厂家、规格等字段。栏目入口、抽取缓存和引用定位按新投影重新计算；定位失效只重建定位，不能借此把卡片变成待确认，也不能复用旧chunk定位。若补录暴露确认卡本身错误，应通过现有卡片编辑流程另行处理。

### content_release 与同步

当前包内容哈希仅由原文件与metadata计算。只补IR时，包可能完全不变；目标端即使重新OCR，也不能保证得到这次补录。因此“重新发一次技能/原PDF”不等于同步补录，代码部署也不等于同步资料内容。

**Now：**

1. 本机先完成闭环。中间机/验证机是否部署#1287/#1292及本功能，实施前分别核对，不继承本机结论。
2. 增加最小发布预检阻塞：活动IR含正文补录、而包不支持携带时，拒绝导出/发布这份上传知识及依赖它的技能。给出明确原因。只看最新repair_kind不够，后续表格修复可能继承旧补录；应检查活动IR累计来源。回退到不含补录版本后按其实际状态判断。
3. 两机要使用一致正文，必须同步数据。首期复用同一补录草稿JSON，在目标机导入为pending，映射目标doc_id/file_id并核验相同PDF sha256。parse/block ID是本机定位，不能照搬；基础IR不同或锚点不符时，停在待重新定位，由目标管理员对照确认后再生成目标机版本。不能自动接受源机“已批准”字段。
4. 比较两机的文件哈希、最终补录文本、页码/位置、确认结果和检索/引用结果。两机parse/projection ID可以不同。没有目标端验证，状态就是“仅源机生效”，不能报同步完成。这是逐机确认方案，不是自动内容发布。

**Later：**若要求一次确认随内容包自动分发，再扩展上传知识资产包。包应包含冻结的有效正文/IR、必要基础来源与确认凭据、图像快照及版本来源清单；内容哈希纳入补录事实，与PDF文件哈希分开。目标端校验、映射本地身份，保留源端审核身份与目标应用身份，走同一投影链路验证后激活。目标复用判据也必须包含补录版本，不能只认PDF。旧v1包继续明确“不支持补录”，不能静默降级。具体携带完整IR还是可验证重放包，需单独评审跨环境身份和依赖闭包；本方案不把它冒充现成功能。

## 7. 批量草稿与确认（对齐后修订）

以下为草稿JSON形态示例。占位ID和正文不是真实待应用内容：

```json
{
  "schema_version": "text-supplement-drafts/v1",
  "items": [{
    "client_item_id": "draft-001",
    "doc_id": "<目标文档ID>",
    "page_no": 2,
    "type": "insert_missing_lines",
    "position": {
      "relation": "after",
      "anchor_unit_id": "<包装标题之前的正文单元>",
      "expected_anchor_text": "<前一段精确原文>",
      "next_unit_id": "<包装标题块>",
      "sequence": 0
    },
    "bbox": [100, 720, 480, 755],
    "bbox_space": "page_image_normalized_1000/v1",
    "text": "<逐字对照本份PDF原图填写>"
  }]
}
```

更正草稿另含 `target_ranges: [{block_id, char_start, char_end, expected_text}]`；补标题可使用插入或同组相邻碎片替换。段内插入在position中增加char_offset。可选携带拟稿时file_sha256、base_parse_run_id及IR哈希；缺失时服务端只能为pending草稿补齐当前定位，不能视作已证明原拟稿版本。不能唯一匹配的项标为定位冲突。

新增接口契约见第11.8节，全部待实现，并非现成API。包括草稿导入、按页编辑/原图、修改、确认/拒绝、代核授权及服务端执行、按文档应用、统一状态/清单、版本/回退与重新解析预检。

导入只创建pending草稿，不入ingest队列。服务端验证字段、权限、页码与bbox，固定文件/基础版本和目标原文。缺bbox或图像哈希时仍为pending，`can_confirm=false`，不另造界面状态。定位冲突则为needs_reanchor。拒绝整页替换、跨页范围、非法定位和超限项，逐项返回结果。**单条软提示80字、硬上限256字；单文档有效条目软提示6条、硬上限20条；单框软提示3%、硬上限10%，同页有效框并集不超过20%。** 依据及计数口径见第11.6节。以client_item_id、文件/基础身份和规范payload哈希去重，跨版本重导入必须重新定位。

拟稿注记不是确认凭据；本批实际拟稿/代核来源记录Claude。本次仅从报告截取统计片段，没有制作导入稿或调用模型。未来草稿的实际导入账号、确认人、时间、原图哈希和状态由平台取得；JSON不能指定生效状态。原件不全和整页大块问题不进入这批补录，退回换文件清单。

**日常界面：所有者管理员逐条人工确认。** 左侧原PDF页/局部图，右侧原识别上下文、定位和补录差异。每项可修改、确认或拒绝。修改使旧确认失效。按文档点击“应用已确认的N处”，一次生成新版本；单处提交就是N=1。未确认项留待处理。

**本批58份：Claude逐项对照服务端原页图，授权管理员在中间机用受控服务端脚本完成“导入→代核确认→按文档应用”。** 记录`confirmer_type=claude_proxy`及授权人，不记为人工亲自核验。脚本调用同一业务服务，不直写确认字段、IR或索引，不经浏览器输入密码。授权、逐项复核清单与防伪见第11.1节。日常界面仍逐条确认；全库一键确认、基于“展开过卡片”自动确认及本文档批量人工确认留Later。

## 8. Now / Later / Not needed 与工作量

| 分期 | 工作 | 必要性、验收指标及延后后果 |
| --- | --- | --- |
| Now | 三类小段操作、反向撤销、草稿与批量导入、人工/Claude代核确认、版本冲突与幂等 | 覆盖58份的已见问题；延后核心项会继续漏正文、重复补录或让未核内容进入检索。 |
| Now | 人工原图凭据、IR/排序/章节重建、正文投影与内部来源映射 | 使补录能被精确读取引用；只补显示会继续答不出，只补索引会失去版本与证据一致性。 |
| Now | 资料库三处痕迹、公开/模型视图隔离、版本列表及精确回退 | 直接对应用户要求；延后会出现无法追责、卡片泄漏或无法回退。 |
| Now | 最小content_release阻塞、本机端到端及既有身份回归 | 防止普通包悄悄丢补录；不做自动跨机协议。 |
| Later | 补录资产随内容包分发、跨机一次确认自动应用 | 减少目标机重复确认；延后只增加人工同步成本，不阻碍本机使用。跨环境实现单独定范围。 |
| Later | 更复杂段落合并、跨页编辑、审核分工、冲突自动辅助定位 | 当前小段修复不依赖。遇大块/跨页问题按已定换文件路径处理。 |
| Not needed | 富文本任意改写、修改/重生成原PDF、全库重切/重向量化、另建检索库、自动OCR/模型判正确、自动发布技能、大型benchmark | 不关闭当前问题，或破坏原件对照与确认边界。 |

**对齐后修订：Now包含完整编辑界面、受控代核、全库8态清单、单条撤销、含表格/流程图的回退影响预览及后端拦截，原7–10日估计不再沿用。** Codex实现约28–44小时，Claude独立审核及回归复核8–14小时，合计36–58小时，持续推进约5–8个工作日；熟悉项目的人工工程师约10–14个工作日（80–112小时）。分项和数据处理周期见第11.9节。这是估算，不是当前实测。若表格安全状态阻塞章节，先报告，不默增范围。

自动跨机资产包的旧4–7日仅是人工工程师粗估，因已移Later不在本轮细化或承诺排期。数据处理按“待补处数×抄录与复核耗时”估，不能用文档数直接推总工时。先做M32/M36/M25/M24四个既定代表样本，不启动大规模评测。

## 9. 测试与本机验收（未来执行，本次未运行）

先挑一份原可检索、少量真丢行且本机有同哈希PDF的说明书。缺原PDF时先取得该原文件，不能用报告截图拼成替代原件。另取标题错字与拆标题各一处。报告中的去氨加压素 `86dbc083...` 可作标题更正候选（第825–835行）；倍他司汀 `6d8ceda9...` 虽有清晰贮藏漏行，但报告标为不可检索（第751–761行），不宜把它作为首个唯一样本并混入既有索引问题。

1. **基线。** 保存原文件哈希、旧parse/projection、目标页原图、旧IR/活动chunk确实无目标文字的证据。新增前问答无法从本资料取得目标句，避免模型已有知识被当成功能成功。
2. **未确认。** 导入一条草稿、修改一条、拒绝一条。均不改变活动版本；检索/读取不能拿到待确认文字。非所有者管理员与普通用户写操作均403。伪造确认人或图哈希失败。
3. **应用。** 确认有效项，按文档生成一个新版本。文件sha不变，parse/projection变化。PG/向量/本地chunk身份及计数一致，新增文本可精确回放。原有段落、表格和图片无丢失或重复。
4. **章节与类型。** 验证独立缺行、段内插句、区间错字、相邻碎片标题、同块标题+正文、跨页章节范围；“参见【】”不误挂标题。检查table_page_safety实际状态。
5. **资料问答。** 从资料库明确选这份文档发问，回答包含补录事实；追到读到的chunk、冻结身份和revalidate结果。不能用另一个label_package来源或其他说明书的答案代替验收。
6. **技能。** 用已有支持该资料引用的工具运行时技能验证search与章节read均读到补录；引文只来自已交付范围，Evidence Token/Host凭据及kb_citation_audit通过。若缺合适技能，先按技能创建协议提接线方案，不借验收擅自新建生产技能。
7. **显示。** 资料问答、技能单次、至少一条表格批量与病历批量结果的实际出处路径均无补录字样/同义标签/人员信息；展开原文和PDF预览也检查。资料库解析、结构单元、切片、原文页则能查到完整补录痕迹及对应原图。DOM回归覆盖复用组件；实际运行与浏览器证据分开记录。
8. **故障与并发。** 基础版本变化、目标块变化、审批后再编辑、哈希伪造、重复导入/应用、两人并发、向量失败、激活指针冲突、partial门禁。失败不得暴露半成品，旧版可用；重试不重复插入。未知人工来源或缺凭据不能通过换source_type入库。
9. **历史与回退。** 补录前答案仍开旧引文；补录后答案开新引文。回退到精确旧版本对，新请求不再读到补录，补录后历史答案仍开其冻结版本；再重投影仍保留补录事实。撤权后两类历史均不可越权。连续两次补录保留上一轮来源。
10. **身份与发布。** 既有新/旧技能basis均不因仅补录误报文件变化；真换文件仍被识别。已确认说明书卡保持确认，栏目定位刷新。含补录活动版本的v1内容包明确阻塞。未来跨机另验目标端应用和一致性，不用源端成功替代。

未来验收可能需要调用已选模型及embedding，只在实施/验收获授权后执行。本次不调用。测试报告必须分别标明单测、真实运行、数据库/投影证据、浏览器结果；不得把计划项写成通过项。

## 10. 风险、未核实项与退场清单

- **文字真实性。** 人工确认仍会抄错，尤其剂量、单位、否定词。逐字差异与原图同屏是必要控制；不能把哈希当医学内容正确证明。不能借其他厂家/版本补齐本原件没有的字。
- **章节与布局。** 多栏、转向页、段内缺句及拆标题有不同定位。显式锚点优先；bbox不能决定阅读顺序。表格安全状态对annotation的影响须首份实测。
- **历史保留。** 回退和旧身份兼容依赖历史IR/投影及索引。本文未查运行库、清理策略或两机存储；实施前核对保留条件，不能承诺已满足。
- **图像快照。** 渲染版本升级可能改变PNG哈希。保存确认时图像及渲染参数，后续展示校验快照；重新确认时再校验当前PDF与重新渲染。源图哈希一致不证明操作者认真核对。
- **再次解析。** ensure/projection_repair已有保留路径；显式reparse或换文件不能自动重放旧补录。Now入口应提示并阻止无说明覆盖，要求明确选择新解析及后续重新核对；不在本次引入通用自动rebase。
- **部署状态。** #1287/#1292对应机制已在本机核到。未核实中间机/验证机实际镜像、数据版本及运行权限。不能把本机代码当两机上线事实。
- **数据范围。** .xlsx实体缺失；表2名单缺失；58份是文档主结论推导，不是逐项操作清单。本次未逐页重新识别，也未证明113份全文无其他错误。
- **对齐后修订。** 代核、界面、权限、跨机分期已定，不再作为待定项。仅Q2的统一中性文案保留一个用户选择，推荐采用。长度/数量上限为有证据约束的设计值，完整抄录清单尚未形成。
- **未完成验证。** 新repair_kind、草稿表、人工边界分支、显示隔离、发布阻塞、回退入口及批量接口均未实现。没有本机端到端通过结论；没有跨机同步结论。

退场清单：本文新增正文能力，不取代表格修复、流程图修订或换文件入口；它们各自解决不同已见问题，继续保留。实施时不得同时保留“直接改chunk/索引”或“把补录另存附加资料”的临时生效路径。已有旧版本与旧引用契约保留，原因是历史回放与回退，不能当作可清除的重复实现。若后续完成自动内容包分发，逐机草稿确认可作为人工入口继续存在，但不能同时宣称旧v1包已能自动携带补录。

**设计对齐就绪度：READY（仅Q2文案建议待用户决定）；功能及发布就绪度：NOT READY（尚未实现与验收）。**

## 11. 对齐后修订：实施契约（2026-11-04）

本节覆盖旧稿中尚未定数值、路由、确认方式的内容。仅是设计；本次未连接运行库/中间机、未执行导入代核、未调用模型，未证明功能已存在。交互稿不在本次允许修改范围，冲突以[alignment.md](alignment.md)逐项结论交给交互实施方。

### 11.1 Q1：代核是受授权的服务端动作

**权限不扩大。** 所有写动作检查真实身份`role=admin AND owner_user_id=current_user.user_id`；服务端脚本另检查该所有者管理员授予的批次授权。读权限不等于写权限。脚本不可仅凭`--user-id`、JSON中的授权人名称或客户端`confirmer_type`冒充管理员。

授权沿用现有登录身份：所有者管理员发起`POST /api/v1/library/text-supplements/proxy-authorizations`，提交本批文件/文档及草稿修订清单、`purpose=claude_proxy`。服务端从当前身份记录`authorized_by_user_id`、账号快照、`authorized_at`，固定授权清单及其哈希，24小时有效，可撤销；只授权该清单里的每个修订确认一次。授权记录复用本功能追加式审计保存，不新增身份服务。改稿后必须重新授权该修订。授权不等于确认，更不等于应用。

推荐的中间机执行路径：

1. 所有者管理员通过已有认证的导入接口或其受信服务端命令先导入pending；只允许导入自己拥有的文档。此时不确认、不应用，也不让自动化在浏览器输入密码。
2. 所有者管理员使用现有已认证会话授权，冻结已导入的draft修订清单。服务端受控脚本在受信任的部署运维身份下运行，以`authorization_id`查服务端授权，再逐文档核验当前所有权/角色/有效期。授权ID不是公共接口的免登录凭据；普通导入与确认API不能仅凭它代核。生成服务端复核包：原PDF字节哈希、逐页原图、渲染参数/图哈希、逐条定位/前后文/最终差异及修订哈希；不得先看离线旧截图再声称已看过平台原页图。
3. Claude逐项对照该复核包的原图，不确定项留pending或拒绝。复核结果清单固定`draft_id/revision/payload_hash/page_image_sha256/page_no/bbox/decision`，附复核报告哈希。受控脚本逐项调用正文专用`confirm_proxy`业务方法；不要求平台模型API承担该复核，也不在本次调用Claude。图片与报告哈希只能证明绑定对象，不能数学证明Claude认真看图或抄录无误。
4. `confirm_proxy`检查授权、复核执行记录、基础活动版本、PDF及图像哈希、范围/锚点/文本哈希、限额，才生成不可变`text-supplement-confirmation/v1`凭据。记录`confirmer_type=claude_proxy`、`proxy_name=Claude`、`authorized_by_user_id/account_snapshot`、`authorization_id`、`review_run_id/report_sha256`、`executed_by`、服务端`confirmed_at`、原页图哈希及快照引用、页码/bbox、draft修订/最终payload哈希、基础身份/锚点哈希。人工确认则记录`confirmer_type=human`与当前确认账号。代核不伪造一个Claude用户账号。
5. 再按文档调用同一apply服务，冻结已确认项、入既有队列。逐文档报告成功/失败/待定位/未确认，不把58份打成一次原子事务。授权到期不追溯撤销已确认凭据；应用时仍重验版本及写权限。

**防JSON自证：** 导入/修改的请求schema不接受`status/approved/confirmation_receipt/confirmer_type/authorized_by/confirmed_at`等权威字段，出现即422，不默默采信。拟稿来源只是不可信的导入注记。代理确认业务入口仅供受信服务端脚本，普通人工确认接口固定`human`。授权与确认均由服务端审计生成，不从跨机导入清单恢复；幂等键绑定授权、draft修订及payload哈希。同一项重放返回原确认，不再次应用。无授权/非所有者403，授权或修订/图像不符409。

目标机也先导入pending并重新确认；本批可由该机所有者管理员另行授权Claude代核，仍需对照该机服务端原图。不能携带源机授权当作目标机确认，也不能为通过普通发布伪造“已同步”。

### 11.2 单一界面状态、计数与全库筛选

返回`ui_state`及固定中文名`ui_state_label`，前端不拼草稿状态与request状态。每条另给`reason_code/message/can_edit/can_confirm/can_apply/can_retry/can_revert/read_only`；它们描述动作可用性，不是第二套状态。

| ui_state | 中文名 | 服务端判定与动作 |
| --- | --- | --- |
| pending | 待确认 | 当前修订无有效确认；缺框/原图也在此态，can_confirm=false并说明原因。 |
| confirmed | 已确认，未应用 | 当前修订确认有效、尚未排队；可应用。 |
| applying | 正在生效 | 同一repair/request处于queued/running；可继续写其他草稿，同文档不并发应用。 |
| active | 已生效 | 当前活动IR累计操作清单仍包含这条的有效内容；即使后来又补别处或修表格，也仍为active。 |
| failed | 没有生效 | 请求failed或partial/blocked；保留错误阶段。只有可重试且基础身份未变时can_retry=true；门禁未解决时不显示无效重试。 |
| needs_reanchor | 需要重新选位置 | 未生效草稿的文件/基础IR/锚点已变化，或导入不能唯一定位；旧确认失效。 |
| superseded | 已被后来的版本替代 | 曾生效的内容现已被回退、反向撤销、重新解析或后续更正完全撤下；不因精确旧parse/projection不再active就误判。 |
| rejected | 已拒绝 | 明确拒绝并保留原因。`reason=replace_file`显示“应换文件”，不能说“已转换文件处理”，因为没有创建换文件任务。 |

计算顺序：有进行中的有效请求→applying；有生效历史则按当前IR累计有效范围判active/superseded；未生效且显式拒绝→rejected；其他项先检查基础身份（不符→needs_reanchor），再映射failed、confirmed、pending。同一草稿编辑生成新修订；历史修订仅在审计中展开。旧条目“再改一次/重新提交”生成新draft并关联`supersedes_draft_id`，不覆盖旧记录。旧操作仍剩部分有效范围时保留active，并返回实际有效范围。

文档详情现有DTO增加`text_supplement_summary={counts:{全部8态键，零也返回},effective_count,can_write,actionable_pending_count}`，一次查询得到角标。计数单位为逻辑条目/操作组；跨两段合成一个标题计1处。`actionable_pending_count`仅计当前用户可写文档中的pending，needs_reanchor单列，不混入“待确认”角标。

全库`GET /api/v1/library/text-supplements?ui_state=pending,needs_reanchor&only_mine=true&q=...&cursor=...&limit=20`：仅返回当前用户可读文档，按文档分组；only_mine=文档所有者是当前用户，不是拟稿/导入人。管理员可看其有读权限的他人文档，组与条目均标can_write=false。普通成员不开放全库管理入口，但文档内可读痕迹。limit按文档计，最大100；组内首50条，更多走文档条目分页。返回`counts_by_state`（应用q/only_mine/读权限后、ui_state筛选前）、`matching_count`、每组完整8态计数、`next_cursor`；管理菜单角标只取`actionable_pending_count`，不累计别人的只读条目。

### 11.3 按页编辑数据、原文与旋转坐标

`GET /api/v1/library/documents/{doc_id}/text-supplements/editor?page_no=5`一次返回该页**完整IR单元集合**，无全文50条分页/截断；包括正文、标题、页眉页脚/页码、表格和图形占位。已有IR丢弃的原始页眉页脚从同版本raw追加为只读单元，标`origin=raw_only`，不能伪装成可编辑IR块。返回：

- 版本身份：`file_id/source_file_sha256/base_parse_run_id/base_projection_id/base_document_ir_hash/raw_artifact_hash`、page_no/page_count。
- `units[]`：`unit_id/kind/origin/block_id`（raw_only无block_id）、`text`、`text_hash/block_hash`、`bbox/source_bbox/source_bbox_space`、`coordinate_status`、`page_order_index`、`body_order_index`、`editable/anchor_allowed`。文本直接取IR实际正文，不trim、不sanitize、不合并空白/换行；只读raw单元明确来源。序号为整数，隐藏页眉页脚不重编号。text_hash对原文UTF-8计算；所有字符区间按Python Unicode码点半开区间`[start,end)`，JS显式换算UTF-16，不按字形簇猜。
- `page_image={render_id,url,sha256,width_px,height_px,pdf_rotation,render_spec,bbox_space}`及同页草稿/当前版本痕迹。哈希对服务端输出的完整PNG字节计算，前端校验下载字节后确认；错误/失效时只能写草稿。确认快照复用同一不可变图资产，不能用当前重渲染图替代历史快照。

**坐标唯一基准：** bbox=[x0,y0,x1,y1]，原点为服务端整页图左上，x向右、y向下，范围0–1000，`bbox_space=page_image_normalized_1000/v1`。服务端沿现有全页渲染方式（page.rect、2倍、PNG、alpha=false，固定渲染器版本）保留PDF页面自身旋转，不做OCR转正/裁边。render_spec冻结渲染器版本、比例、实际页框和PDF rotation；它们随哈希绑定。客户端转90°只是显示，提交前逆变换到该坐标；顺时针90°归一化点变换为`(x,y)→(1000-y,x)`，框变换四角后再取包围矩形。

**不能笼统保证MinerU所有框都在转正前坐标。** 当前renderer直接以page.rect缩放旧MinerU框（`document_parsed_content_service.py:872–919`）；M36第5页快照为842×595，原图文字侧转，raw框也呈纵向分布，支持该样本使用原页图方向；快照没有保存PDF rotation，不能外推全库。编辑器服务对已知解析产物记录`source_to_page_image_transform`；已证同向为identity，否则使用明确元数据转换。方向无法证明的单元bbox=null、coordinate_status=unknown，不画猜测框；仍可按原文点锚点，用户在整页图自行框选新补录位置。新确认凭据只绑定新坐标基准，投影准入按其版本转换，不能只把旧bbox_space字符串换名。

### 11.4 锚点与相邻两段标题

- 完整正文序列包括paragraph/heading/table/figure，不含页眉/页脚/页码及raw_only。表格、图形可作前后外部锚点，不能在其内部改字；这不是新增表格编辑器。
- 两单元A、B间统一存`relation=after,anchor_unit_id=A,next_unit_id=B`及双方哈希；页首存`before`本页第一正文单元，页尾存`after`最后正文单元。页眉页脚一律不能作锚点。整页无正文锚点时拒绝正文补录，分流换文件；不开放“空页手抄”。
- 同一空隙多项sequence从0递增、按确认清单固定；服务端拒绝重复/缺口及同时以`after A`、`before B`两套表示同一空隙。调整顺序也修改revision并使相关确认失效。不同段内同offset插入使用同一规则；落入其他替换区间的插入拒绝，不靠提交先后碰运气。
- “相邻两段合成标题”=同页、完整正文序列中相邻且都是可编辑文字的两单元；最多2段，中间有表格/图形不算相邻。只取A后缀及B前缀，保存两个精确范围、expected_text与哈希；若A/B含剩余正文，原样保留。最终标题来自这两片原图所示完整标题，只允许用户逐字订正，不自动消除有意义的空格。作为一个restore_heading原子操作组，在A所选后缀起点建立标题边界，删除B对应残片并保留B其余正文。A前缀/B后缀若仍含正文，按阅读顺序保留为前/后正文；空残块不留空段。
- 界面改用“选前段末尾→选紧邻后段开头→预览合成”两次明确选择。保留手势数量之外的最小精确控制，不要求浏览器跨多个编辑控件自由拖选。后端校验真实相邻性和选区，不相信前端编号。

确认定位采用`comparison_regions`：普通操作1个框，双片标题可有2个框，均在同页/同一原图基准，逐框绑定文本范围并写入payload及确认凭据。旧式单bbox导入只规范化为1个region；外接bbox仅用于滚动/高亮，不拿两个远处分片的巨大外接矩形误算面积。限额按这些精确区域的并集计算，不能上传无限多碎框绕过单条上限。

### 11.5 反向操作、正文版本与回退

`POST .../text-supplements/{draft_id}/revert-draft`只接受`expected_active_pair`和原operation_id，服务端从冻结操作与当前有效范围生成pending反向草稿：

- 原操作新增一段→删除其对应新块；段内新增→仅替换对应范围为空串；更正→把该更正范围恢复为旧精确文字；两段标题→按旧分段恢复。全部绑定当前块哈希、原确认位置/快照及`reverts_operation_id`。空串只允许这种服务端生成的逆操作，普通correct_text不接受任意清空OCR段落。
- 仍须对照原图确认、生成新版本并重建单文档投影。当前文字/结构被后续修改覆盖则409 `supplement_inverse_conflict`，返回依赖操作清单；用户先撤相关后续操作，或选择整版回退。不得为凑出逆操作猜测文本。撤销新增块时允许移除该专有块，但不能顺手删除后来附入的非目标内容。
- 逆操作确认的`decision=confirm_revert`表示确认撤销意图，界面明确“将恢复旧识别内容，可能包含原错字”；不是证明旧OCR文字正确。恢复段继承冻结原版本的来源凭据/区间与识别风险，不能套上“人工抄录正确”的来源。缺少可验证旧来源时拒绝生成新版本，不能用一次撤销确认补造真实性证明。
- 历史原操作和反向操作都保留。当前effective_count按尚有效的补录内容计；已完全撤销的原项为superseded。重新生效需新草稿重新定位确认，不能更改旧receipt。

正文版本列表以曾服务过的精确parse/projection对为单位，返回`body_version_id/parse_run_id/projection_id/ir_hash/parent_pair/current/created_at/activated_at/change_kind/actor/confirmation_summary/delta_operations/effective_supplements/repair_manifest/can_rollback/blocked_reason`。change_kind包括initial_parse、reparse、text_supplement、table_repair、figure_repair、projection_rebuild；projection_rebuild标“重建索引（正文未变）”。回退另记激活审计事件`change_kind=rollback/from_pair/to_pair/reason/actor/time`，不伪造一个新解析版本。旧版若无可靠操作者来源，显示“系统/历史记录未提供”，不补造人名。

每个版本展开分别给出本次新增/更正/撤销和该版本累计有效补录、表格/流程图修复，带页码、摘要、来源操作ID、确认类型及时间；原PDF与正文版本分开标识。后续补录不倒灌旧版本。

`POST .../body-versions/rollback-preview`提交目标与期望当前版本对，返回两份不可变manifest的语义差异：`removed_changes/restored_changes/retained_count/preview_hash/can_rollback/blocked_reason`。**不是简单按时间列出后面版本**，需列出所有将不再生效或恢复的补录、表格修复、流程图修订；纯索引重建注明正文未变。没有足够历史产物证明差异或不能精确回退则拒绝预览/执行，不能提示“只撤2处补录”但暗中撤表格。

`POST .../body-versions/rollback`要求相同目标、期望当前对、preview_hash、必填reason；服务端锁内重算差异并比较哈希，再调用已有回退函数。基础状态或可用性变化409；产物/索引缺失给明确阻塞，不直接改指针。新请求使用回退后的版本，历史回答继续使用冻结版本。

### 11.6 小段上限：实际可统计的范围与设计值

本次仅用Python标准库只读统计[verified-results.json](../kb-chunking-direction-2026-11-04/verify-manual-list/verified-results.json)，并逐项与[report.md](../kb-chunking-direction-2026-11-04/verify-manual-list/report.md)原句核对。筛选`category=真丢行 AND replace_file=false`得36份；22份只缺短标题，14份还含整行/分子式缺失。另22份错字/拆标题，共58份。29份换文件=14份原件不全+13份真丢行+2份密集错字。

**报告是核实摘要，不是可直接导入的逐字稿。** 14份中12份给出了可完整截取的缺行文字片段，另2份分子式只写“分子式：……”/同版式，无法算实际长度。只缺标题的22份明确提到26处标题，含【】长度4–6码点（4字12处、5字5处、6字9处）；36e3afa1另缺2标题和序号修正，不计入该22份。此处不把details整段叙述长度冒充缺行长度，也不把省略号当分子式。

| doc_id前8位 | 报告可逐字截取的缺行片段 | 码点数 |
| --- | --- | ---: |
| 36e3afa1 | 【有效期】36个月 | 9 |
| e85b2fde | 【贮藏】密封，室温保存。 | 12 |
| 9f89bee1 | 【生产企业】企业名称：齐鲁制药（海南）有限公司 | 23 |
| f43048a1 | 【禁忌】对红霉素类药物过敏者禁用。 | 17 |
| 99d9f7ab | 【贮藏】密闭保存。 | 9 |
| 62de9eed | 【贮藏】30℃以下保存。 | 12 |
| 1b1b2716 | 【贮藏】室温（10℃～30℃）密闭保存 | 19 |
| 6712cf43 | 【有效期】36个月 | 9 |
| cfa0c952 | 【批准文号】国药准字H20000543 | 19 |
| e32fd930 | 【禁忌】本品过敏的患者禁用 | 13 |
| f4b8a778 | 【贮藏】避光，密封，在阴凉处（不超过20℃）保存 | 24 |
| 6d8ceda9 | 【贮藏】密封，25℃以下干燥处保存 | 17 |

12片段：1–10字3处、11–20字7处、21–30字2处；min=9，median=15，P90=23（nearest-rank），max=24。保留报告现有标点，不补标点；实际导入必须重新对图，不能以此表替代原件。9f89bee1报告标为沿用历史核实，本批仍需重看服务端图。

表4中明确为漏内容的5个空缺带（160378f4两标题、0aa77c17/3a1f99a0各一分子式、24dd4a88一标题）面积依次0.6897%、0.8190%、1.8941%、1.8941%、0.5784%，计算`(x1-x0)*(y1-y0)/1,000,000`。这些是检测空缺带，不是已确认的紧框，更不是全58份框面积分布。

| 配置（服务端单一来源） | 软提示 | 硬限制 | 当前选择的依据 |
| --- | ---: | ---: | --- |
| max_operation_codepoints | >80 | >256拒绝 | 已知最长片段24，80给多行/单位保留余量，256为长公式预留空间但仍排除大段手抄；不是声称未知分子式必然符合，也不是P99=256。 |
| max_effective_operations_per_document | >6 | >20拒绝 | 已知标题与整行组合有同文档至少3处，完整条数清单尚无；6提示复核范围、20作为当前产品边界。累计有效条目计数，拆批不能绕过。 |
| max_operation_bbox_ratio | >3% | >10%拒绝 | 已知5个漏行带最大1.8941%；3%提示有余量，10%为宽松但明确的小块边界，兼顾旋转长框。 |
| max_page_bbox_union_ratio | — | >20%拒绝 | 防止把一页大缺块拆成许多小框绕过；这是防绕过边界，不是样本统计结论。 |

字符数按单个逻辑操作内`max(新增总码点数,被替换/移除总码点数)`计，双段标题算一组，保留换行与空白。条数与面积在确认/应用时同时检查“当前仍有效+本次待应用”集合，撤销/替换已完全撤掉的范围不重复累计；页框取并集不重复计算重叠区域。超过软线可说明“这只是几行”继续，记录`small_scope_ack=true`；超过硬线422 `text_supplement_limit_exceeded`并返回dimension/actual/limit及换文件路径，不开放管理员绕过。反向草稿按撤销后的有效集合检查，不能因当前已到20条就禁止撤销。

编辑数据和导入结果均返回`limits={schema_version:text-supplement-limits/v1,...}`，前端不得复制常量。遇真实短句因公式/转向框超限，先保存未确认内容并报该样本，不暗改阈值或扩大到整页；要改限额另附原图证据。这不阻塞当前设计对齐，也不承诺未知2处分子式一定在256字以内。

### 11.7 Q2三案、模型视图与复用预览隔离

| 方案 | 判断 | 理由与代价 |
| --- | --- | --- |
| A 保持“程序识别；人工核验状态未确认” | 不推荐 | 若它只是文档级提示，局部补录确实不代表整份核验，保留有合理性。但当前代码是按每个source输出；`block_snapshot`绑定chunk与content_hash，不能把现实现状笼统解释成文档级。已确认段仍挂该句会误导。零文案改动，但遗留语义矛盾。 |
| B 所有相应来源统一中性说法 | **推荐（待用户决定）** | 统一“内容据原件整理，使用时请对照原文。”，不按补录状态分支，不暗示整份已核验。对图中文字用“图中文字，请对照原图；不包含图中连线或路径。”保留能力边界；授权label_package原分支不变。需同步本路径公开/模型DTO的泛化提示，表格具体关系风险保留。 |
| C 仅补录段改为已核验/人工整理 | 反对 | 会由出处文案暴露补录，混合chunk也无法用整段“已核验”描述；违反已定边界。 |

实施边界：`source_qa_contract.py:483–485`不是唯一修改点。`document_evidence_status_service.py`现有快照对origin/human_review有严格约束，`source_qa_model_view.py:compact_source`还会补回旧notice。原OCR快照继续按其旧契约验证；补录/混合文字新增窄的Host凭据适配，按已冻结分段核实，不伪造`origin=program_recognized,human_review=unknown`来过旧validator。旧publication保持旧快照与文案契约；新回答才使用新版展示投影。

模型与公开出处**所有普通正文**采用同一白名单投影：实际正文、正常文档/章节/页位、已有必要读取句柄、会改变解释的风险限制。不返回`provenance/manual_supplement`、草稿/操作/确认人/授权人、审计时间、receipt、原图哈希/快照URL及“代核”字样。供模型的structural_ref也重建白名单，不只删顶层字段。旧snapshot中会误称补录来源的origin/human_review/通用notice不透传；在新投影对所有普通正文一致处理，只保留实际相关风险。Host冻结证据仍持有真实来源、分段与凭据，不降低引用核验或医学关系判断标准。不得删除OCR段的具体缺损/关系限制来美化结果，不全局关闭recognition_policy。Q2未获确认前不改代码，也不以推荐案冒充用户已拍板。

痕迹只走资料库专用读接口。原文件blob/text-preview、公开来源、附件、试跑对照、模型工具响应不扩充补录审计字段。优先在资料库外层容器组合“PDF组件+本页补录面板”，由资料库容器请求`GET .../text-supplements/trace?page_no=...&parse_run_id=...&projection_id=...`；历史页指定冻结版本对。共享`LibraryFilePreviewBody`只加必要的页码变化/定位回调，**不内置自动取痕迹的副作用**；若确需显式开关，默认false且只有资料库外层注入数据。`TrialCompare/OutputSample`继续使用无痕迹预览，不传资料库扩展。测试需覆盖资料库开启、试跑/出处/附件不请求trace且无审计字段；不能只验证Badge不可见。

### 11.8 路由清单、重新解析与发布拦截

以下均拟新增/扩展；`D=/api/v1/library/documents/{doc_id}`，`S=D/text-supplements`。所有写接口逐文档执行同一所有者管理员校验，读接口执行现有文档读权限；全库管理接口另限admin。

| 方法/路径 | 输入与关键返回 |
| --- | --- |
| GET S/editor；GET S/page-image | page_no；editor返回第11.3节完整页数据，page-image按render_id返回PNG及图哈希，不能传任意文件路径。 |
| POST /api/v1/library/text-supplements/import | 草稿items；逐项created/duplicate/error、draft_id/revision/ui_state、limits，不含确认动作。 |
| GET S；GET S/{draft_id}；POST S；PATCH S/{draft_id} | 文档清单/详情/新增/编辑；PATCH带expected_revision与基础身份。冲突时如先保留新文本为未绑定草稿，409必须返回saved_draft_id/revision、ui_state=needs_reanchor；未持久化则前端保留本地输入，不能说“已保存”。 |
| POST S/{draft_id}/confirm；POST S/{draft_id}/reject | expected_revision/payload_hash、确认时render_id/image_sha256、拒绝原因；确认人固定当前human身份，服务端生成receipt。 |
| POST /api/v1/library/text-supplements/proxy-authorizations | 已认证所有者管理员冻结代核清单；代理确认由受控服务端脚本调用业务服务，不开放凭JSON切换确认人。 |
| POST S/apply；POST S/{draft_id}/retry | apply带明确confirmed draft_id/revision清单与expected_active_pair、幂等键；retry复用原repair，返回统一8态与request_id；同文档并发409。 |
| POST S/{draft_id}/revert-draft | 绑定原操作和当前版本，返回反向pending草稿，不直接删除。 |
| GET /api/v1/library/text-supplements | 按状态/所有者/文档名筛选分组；计数与分页见第11.2节。 |
| GET S/trace | 页码与精确版本对，返回该版实际痕迹/审计及确认快照，不改共享文件预览DTO。 |
| GET D/body-versions；POST D/body-versions/rollback-preview；POST D/body-versions/rollback | 第11.5节版本/差异预览/精确回退。 |
| POST D/reparse-preflight | intent=library_reprocess/mineru_rebuild/kb_reparse，返回实际会替换的活动版本对、累计补录数、影响及ack_hash；是否需确认由实际解析路径决定。 |

**重新解析：** 扩展现有`POST /api/v1/library/files/{file_id}/reprocess`（普通与target_parse_strategy=mineru_table_first两个入口）及`POST /api/v1/kb/documents/{doc_id}/reparse`请求体，增加`text_supplement_ack={ack_hash,acknowledged:true}`与`expected_active_pair`。没有会被替换的补录时保持原接口兼容；有补录但未确认则409 `text_supplement_reparse_confirmation_required`，返回doc/file/title、effective_count、preflight入口与文案：“这份文件有N处正文补录。本次重新解析不会自动带入，请确认后重新定位并核对。”

确认摘要绑定file/当前pair/累计补录清单哈希及具体intent；排队和激活前复查，不能拿旧勾选覆盖后来新增的补录。冲突409，不激活新版本。公共业务服务统一拦截，不能只挡这三个路由漏掉后台/脚本调用；只读诊断、保留IR的projection_repair和既有安全ensure不强加破坏性确认。普通reprocess实际是否触及canonical版本需实施时追调用链，preflight不能因按钮叫“重新解析”就虚报会丢补录。失败仍保留原活动版与全部审计。

**普通内容发布：** content_release导出/发布预检与包实际构建都检查依赖闭包的活动IR累计有效补录（包括表格修复继承的补录），不是只查最后repair_kind。若含补录，409 `content_release_text_supplement_unsupported`，`blocking_documents=[{doc_id,file_id,title,effective_count}]`，`next_action=manual_import_and_reconfirm`，文案：“这些资料在本机有正文补录，普通内容发布暂不携带。请在目标机导入同样的补录并重新确认。当前发布已阻止。”所有目标文件重新按本地doc/file映射，不照搬parse/block ID。

**必须说明的限制：** 目标机已手工补录也不解除源机普通包拦截；Now没有跨机证明协议，源机无法据此判定“可以安全发”。目标端确认解决资料使用一致性，不代表普通内容发布已完成。初次传送原PDF走已有文件导入渠道，修复草稿走本功能；不能悄悄去掉补录继续打包或临时回退源机只为绕过拦截。自动携带、远端已确认核验及解除该类发布限制统一Later。

### 11.9 工作量与范围收敛

| Now工作 | Codex实现/修正小时 | Claude独立审核/复核小时 | 熟悉项目的人工工程师工作日 |
| --- | ---: | ---: | ---: |
| 草稿、人工/代核授权凭据、状态与批量导入 | 6–10 | 2–3 | 2–3 |
| IR操作/反向撤销、投影/章节/来源验证 | 6–10 | 2–4 | 2–3 |
| 编辑器、三处入口/痕迹、全库清单、版本/回退 | 10–14 | 2–4 | 4–5 |
| 两处后端拦截、并发/历史/隔离回归及代表样本 | 6–10 | 2–3 | 2–3 |
| 合计 | **28–44** | **8–14** | **10–14（80–112小时）** |

Codex+Claude合计36–58小时、约5–8个工作日的连续实际推进周期，按关键步骤串行（核心IR→界面→集成→审核修正）估，不把“AI写文件快”换算为几十分钟交付。包含比例适当的自动检查、代表原件实测与浏览器验证、一次审核修正；不含等待授权、环境故障、发布部署或大型回归。

58份数据另计：先M32/M36/M25/M24四个既定代表样本验证三栏、旋转、标题和错字，不启动大型评测。然后记录真实操作处数及每处抄录/代核耗时；按每机暂预留1–3个工作日进行抄录、逐项复核、导入和例外处理，非已测承诺。两机全部生效约在开发验收后再2–6个工作日，取决于处数和同哈希原PDF是否齐备；不能用58×一次点击估。Codex实施与Claude审核是未来分工估计，本次未委派或调用另一模型。

**Now保留：** 已定界面、逐条人工确认、本批受控代核、统一状态和计数、明确锚点/双片标题、小段阈值、反向撤销、完整回退影响预览、按实际路径的重解析确认、普通发布阻塞、目标机重导入确认、资料库/模型/出处隔离。

**Later：** 自动跨机携带；整篇逐字diff；自动疑似漏字；画框推荐锚点/最近空隙高亮（多栏/旋转不等于阅读邻接）；本文档批量人工确认；代核升级人工复核；表格修复整套UI统一。延后只减少自动化便利，不影响逐项确认生效。差异预览中“后文将归入某标题”改成“预计归入，生效后检查章节”，不能把未运行annotation当已证事实。

**Not needed：** 前端“展开过”作为真实性证明、浏览器代输密码、JSON声明已确认、任意删OCR、全库一键确认、新身份服务、单独补录索引、源机普通包放行例外。

新增验收用例：伪造代核JSON/授权/图哈希均失败；两个stale分别映射needs_reanchor/superseded；继承补录后修表格仍为active；12片段统计可复算；阈值累计防拆批；撤销一处及依赖冲突；回退预览包含表格/流程图；重解析缺ack/旧ack拒绝；发布列出所有阻塞文档；TrialCompare/出处不请求trace且模型无审计字段。它们均为未来验收要求，本次未运行生产测试。
