# 院内病案表接入准备排查（2026-10-08）

READY：只读排查报告已完成。这里的 READY 指报告可评审，**不表示当前代码已经可以接入无页码病案表**。

## 先说结论

**三层存储的方向可以沿用，但现在不能把病案明细直接写成“没有页码的病历单元”，然后让全部工具原样工作。** 阻断集中在四处：上传文件身份、按页存取转录、病历引用资格、按 PDF 医嘱表行构造完整用药清单。前端原件查看也必须补快照文本入口。

建议保留就诊、不可变版本、文书、单元、事实代次和共同结果出口。把物理页改为一种可选定位：PDF 仍用页号，病案表用“快照版本 + 明细 id + 段落及字符区间”。不要把明细行号塞进 `page_no`，也不要为复用工具先生成一个假 PDF。那会让界面、引用和完整性统计把逻辑单元当成真实页。

**可以少改的是共同工具接口及交付/逐项检查核心，不是病历数据适配本身。** 当前基线已经有 `BoundRecordReader`、`DocumentDelivery` 和带精确窗口的 `HostReceiptRegistry`；不能照旧方案再建设一套窗口登记。

## 范围、基线与证据强度

- 唯一目标：找出无 PDF、无物理页的病案快照，在现有身份、转录、读取、引用、检索、整理、界面及权限链路上会被哪里拒绝或丢掉；逐项给最小改法。完成条件是八项均有当前源码位置、触发条件和结果，不实施接入。
- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hisaudit`；分支 `plan/his-source-readiness-audit`。
- 本次读取的 HEAD 与本地 `origin/main` 都是 `1341b79387055120199f9e7495db72567c644ed7`。没有 fetch，不声称远端引用已经刷新。
- 已读 `AGENTS.md` 的 Decision and Execution Standard、优先开发/架构文件、病历平台 README、决策记录和 `.codex-out/mda-schema.md`。三层存储实际在决策记录 **B 节**；A 是平台定位，I/J/L 按要求核对。
- 指定的 `tasks/platform-capability/record-as-bound-document-plan-2026-10-08.md` **不在本分支**。只读取得主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/platform-capability/record-as-bound-document-plan-2026-10-08.md`，重点核对第 6 节五步方案。该方案取证基线为 `db93df83…`，不是本次代码基线；方案中的“拟增能力”不作为当前实现证据。
- 所有“报错/静默错”都是从 SQL 条件、schema 和实际调用点推导的静态结论，**没有制造数据运行复现**。没有连接本地或外部数据库，没有请求在线 API、调用模型、执行测试、启动服务或 SSH。
- 初始已有用户的未跟踪 `.codex-out/`；仅读取其中指定 schema。唯一新增文件是本文，没有改生产代码、计划、索引或 Git 分支，没有 commit/push。

下面的代码路径均相对仓库根目录。大小指关闭该行问题的范围：小＝局部字段/显示/分支；中＝一组数据适配与消费者；大＝存储约束和多个读取/校验入口联动。不是工期估计，也不能把各行简单相加。

## 总表

### 1. 身份与版本

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/core/database_pg.py:documents/encounters/encounter_versions`，528–575 | `documents` 只存中立身份，无文件/页数必填；`encounters.uploaded_by` 必填。版本的 `file_id` 外键、`file_sha256`、`uploaded_by`、`upload_sequence`、幂等键必填；`parse_run_id` 可空，`document_id` 每版唯一 | document/就诊外壳可用；没有原件资产的版本插入报约束错。不是 encounter 自身要求 PDF/页数 | 建议原始快照保存为真实 JSON 原件资产，沿用 file_id/hash；增加来源类型、来源主键、快照时间等。只有决定原件完全不走 files 时，才放宽文件字段并改所有消费者 | 中 |
| `backend/app/core/database_pg.py:files/document_parse_runs`，373–396、1665–1705 | files 没有 PDF 类型约束；parse run 的 `source_file_id`、hash、strategy、status、created_by 必填；`parser_backend` 可空。没有“OCR 成功”必填列 | 快照文件及转录代次可复用；不能无资产/hash建 run。沿用 PDF strategy 会让来源含义混乱 | 保留真实资产 hash 和不可变转录代次，增加/区分快照转录策略；PDF 专属解析/OCR不执行，不能伪造 OCR 成功 | 中 |
| `backend/app/api/v1/patient_records.py:upload_record/_page_count`，105–114、158–211 | 扩展名非 `.pdf` 返回 `PDF_REQUIRED`；`fitz.open` 且 `is_pdf`、页数≥1，否则 `INVALID_PDF`；接收后自动调身份提取和 `schedule_parse` | JSON/EAV 走上传入口明确 422；仅改扩展名仍被 PDF 校验挡住 | 新增受权的快照入库入口，复用版本/原件保存职责；不让数据库来源走 PDF 上传及 PDF worker | 中 |
| `backend/app/services/patient_record_versions.py:versions/selection`，40–64 | `JOIN files` 且 `f.source_channel='patient_record_upload'`；可读资格要求 strategy 为 `complete_transcription`、存在成功页 artifact、无未完成页 | 新来源被版本列表静默过滤；即使版本存在也不会成为默认可读版 | 按来源校验原件和转录完整性；统一选最新 active/readable 版，HIS 用单元清单/转录完成判可读 | 中 |
| `backend/app/services/patient_record_processing.py:bound_run`，406–412；`patient_record_run_context.py:authorized_version/bind_run/start_run_context`，31–78 | bound_run 精确匹配 document/file/hash/strategy；运行可读要求至少一个成功页 artifact；冻结 file/hash、parse run、`page_manifest`、目录/事实代次 | 缺 parse run 报 `PATIENT_RECORD_PARSE_NOT_FOUND`，无页报 `PATIENT_RECORD_NOT_READABLE`；不能只插版本绕过绑定 | 保留版本和转录代次锁定，将 page manifest 扩为来源单元清单 hash；可读判据按来源分支。读取/提交均复查权限和 hash | 中 |
| `backend/app/services/patient_record_chat.py:bind/page_manifest/start_context/binding_view`，37–67、82–137 | Chat 同样要求成功页；manifest 只 hash 页号/status/artifact；标题与界面版本使用 upload_sequence，没有数据截至时间 | Chat 绑定同样拒绝；只加版本 created_at 仍不满足“数据截至时间”显示及刷新规则 | 快照时间/数据截至时间进版本及绑定展示；刷新发生在新绑定/新运行前，随后锁住选定版本。不要在运行中替换其内容 | 中 |
| `backend/app/services/patient_record_identity.py:collect_candidates/matching_encounters`，312–335、436–495；`patient_record_versions.py:match_identity`，95–134 | 身份候选从 PDF 页抽取；匹配看 owner、医院/来源、病案号/住院号、住院次数/入院日期，不靠名字自动合并 | 表里的身份字段无需 OCR，但不能直接把 patient_code/mc_code 当 encounter_id；已有匹配缺就诊类型等来源语义 | 主表字段直接形成带来源的身份候选，复用确认/冲突/人工合并规则；外部键加机构/来源命名空间，不自动按病案号合并 | 中 |

### 2. 转录层与文书结构

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/core/database_pg.py:document_parse_pages/document_content_units/encounter_fact_sources`，1715–1753、1865–1876 | parse pages 的 page_no 是主键且>0；units.page_no NOT NULL，复合外键指向 parse pages；事实出处 page_no NOT NULL。geometry/coordinates 可空 | 无页单元/事实出处插入报错；page=0也不成立；仅放宽 units.page_no 还未关闭其它阻断 | 物理页可选，单元保留代次、id、顺序和原文定位；调整 units 对 pages 的约束及事实出处列。PDF仍校验真实页 | 大 |
| `backend/app/core/database_pg.py:document_blocks`，2071–2086；`document_distillation_ir_service.py:build_document_ir`，149–165（见函数定义） | 通用 blocks.page_no 可空、locator/source_ref 可存；通用 IR 可携带 page_semantics，默认 physical_page；pipeline 在2064–2066只接受 physical_page/logical_partition | 通用 blocks 不强制页；但病历目前主要读 content_units，不会因为通用 IR 支持逻辑分区就自动支持无页来源 | 复用已有中立 block/locator 思路，病历薄适配仍要改。逻辑分区编号不得显示成 PDF 物理页；无需强制走公共 KB projection | 中 |
| `backend/app/services/patient_record_processing.py:content_units/schedule_parse/publish_batch`，58–74、215–256、282–328 | 单元 id 形如 `页:blocks:序号`；来源携带页/识别方式；批发布核页号集合和原 PDF hash | 导入明细若走 PDF批发布会映射/hash不符；现有 id 不保留明细原始 id | 快照转录单独构建：每条明细保留 id/data_source/data_type/原文 hash，长正文保留分段边界及原正文绝对区间；保持 source version/转录代次限定身份 | 中 |
| `backend/app/services/patient_record_reading.py:page_reading_view/_reading_units/_coordinates`，39–83、98–101、146–208 | 阅读视图用 `selected_source` 与 unit.source.method 选正文，只识别 blocks/selected_text/tables 集合；坐标恢复需要 geometry/页映射。view=all保留全部原单元 | source.method=his 而未给对应 selected_source/collection时，默认阅读正文为空，成为折叠“其它文字”或未输出；没有 bbox主要是不能高亮，不必然丢正文 | HIS直接返回顺序文本，不经 PDF布局选择；若复用投影视图，明确一致的正文来源及集合。定位改为快照字段/字符区间，无bbox不标OCR风险 | 中 |
| `backend/app/services/patient_record_structure_storage.py:manifest/schedule/load_input/current_row`，21–47、83–108、214–218 | ready 要求有页且页均终态；load_input逐页读 artifact及units，再进 reading_input；current_row也依赖相同manifest | 无页不调度/找不到有效结构；只有 units 也不会得到文书目录 | 按快照生成确定性目录，保存相同结构代次/输入hash，覆盖分母改成全部明细/分段单元；不经过PDF边界识别 | 中 |
| `backend/app/services/patient_record_structure.py:reading_input/validate_coverage/advance`，187–275、357–367、374–443；`structure_storage.py:document_content`，241–252 | 分页识别页眉、跨页表，按页序排序，文书起止页必须等于首尾单元页；advance跑边界及类型判定。document_content按结构id取文书并用起止页过滤失败页 | data_source 已知仍跑标题/版面识别可能改坏类型或边界；无page排序/比较失败 | data_source显式映射当前类型，目录以unit_ids/顺序为真源，page范围仅PDF附加信息；结构完整性继续校验，不把“跳模型”等同“跳覆盖校验” | 中 |

### 3. 读取工具、交付窗口和原件

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/services/patient_record_tools.py:_patient_record_overview/_patient_record_search`，40–53、92–122；`patient_record_access.py:scan_search`，104–140 | 概况计页；搜索循环page_rows，再page_content；物理搜索默认要求 method=selected_source | 只存明细无pages时搜索可能返回 `complete`+空items，未搜索页也为空，形成“没找到”的静默错；来源method不一致也会漏 | 保留概况/搜索接口，底层按所有可读单元枚举；完整性统计改为预期明细/单元总数及明确未读集合 | 中 |
| `backend/app/services/patient_record_tools.py:_patient_record_read_original`，168–200、223–240；`patient_record_slim_tools.py:read_original`，89–134、199–208 | 无page返回 `PATIENT_RECORD_LOCATION_REQUIRED`；即使给unit_id也先按page_content取；续读位置含page | 无页原文读失败，不能仅靠明细id；但 UTF-8预算、原文字符切片可保留 | 支持从当前版本按unit_id/source_ref定位；续读保留单元与字符区间，页为可选PDF坐标 | 中 |
| `backend/app/services/tool_runtime/bound_record_reader.py:directory/selection/read/page_url`，48–107、119–137、180–220；`read_skill_kb_section_tool.py:build_read_skill_kb_section_tool`，59–83 | 通用读节已路由 record；units目录要求page；读取要求section或page，然后按section起止页枚举；page_url固定 `.png` | 统一工具接口已经可复用，但当前record适配仍挡无页；只给unit_id报 `record_page_or_section_required`，文书也仍靠page范围 | 文书直接枚举冻结unit_ids；单元目录可按文书/版本列；unit_id可独立定位；返回快照原文链接。角色/权限/续读逻辑保留 | 中 |
| `backend/app/services/patient_record_medication_tool.py:load_list/navigation`，33–50、75–80；`patient_record_medication_service.py:load_medication_snapshot`，24–59 | generation/structure必须存在；`max(page_no)`必须非空；scope带file hash和expected_page_count；导航read_original固定page+unit | 即使MEDICATION已有内容，也报 `PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE`；无法直接转成清单导航 | 同一冻结事实/用药代次，完整性分母增加来源单元；导航给unit_id/区间；用药行适配另见第6项 | 中 |
| `backend/app/services/patient_record_sourceqa_reading.py:read/revalidate`，58–103；`patient_record_sourceqa_service.py:public_result`，73–91 | 原文重建以page缓存，按文书start_page..end_page展开；发布source必须取unit.page_no并注册 | 源问答底层索引/读取未适配前不可用；不是只改生成提示词就能接入 | 按文书单元顺序展开并按同一快照复核原文hash；发布定位带明细/段落及截至时间；增强问答/复核流程不另建 | 中 |
| `backend/app/services/patient_record_qa_store.py:execute_run`，156–161；`patient_record_qa_service.py:QAService.document_context/read_document_neighbors`，274–282、388–407；`tool_runtime/patient_record_tool_catalog.py:原文工具定义`，139–140 | engine按冻结context分流，旧QA实现仍在；无start_page的文书被continue跳过；补读还尝试从unit_id冒号前解析页号；工具说明要求按页读 | 不能以Source QA路径修完代表所有QA路径修完；无页文书在旧QA上下文静默缺失，明细id也不能可靠推页 | 保留当前实际启用路由；若该旧路仍允许HIS运行，同步按单元定位，更新工具说明。删旧路不属于本轮 | 中 |
| `backend/app/services/tool_runtime/document_delivery.py:prepared/input_sent/compact_history`，72–85、99–154、156–201 | 登记依赖source_ref、start/text、来源角色；只实际发送的原文前缀授予资格；无强制page判定 | **窗口核心可用**；HIS若提供合法原文及宿主身份可同样登记。压缩后的回执不能替代未发送原文 | 原样复用窗口/观察器/压缩；仅扩展病历source元数据，实际送达规则不放宽 | 小 |
| `backend/app/services/knowledge_source_projection_service.py:HostReceiptRegistry.mint/prepare_window/resolve_window`，545–657、660–722 | chunk locator只要求chunk_id，page locator才要求page；delivery_window把区间+文本hash加身份键，窗口不受默认4000字符excerpt截短；prepare_window不要求page | **无页chunk及精确窗口可用**。选page locator才报 `host_receipt_page_no_required`。旧方案的窗口缺口在当前基线已有实现 | 使用真实unit/chunk身份及窗口，沿用run/role/hash和导出封印；不新增第二套registry | 小 |
| `backend/app/api/v1/patient_records.py:download_original/render_page/table_crop`，259–281、713–747 | 下载MIME写死application/pdf；原件/裁剪都fitz读取PDF并渲染页图 | JSON原件下载类型错；看原件及裁剪报INVALID_PDF/页错误 | PDF分支保持；快照提供当前版本的原始文本/JSON展示和正确下载类型，原文跳转到明细/区间 | 中 |

### 4. 证据底线与引用

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/services/patient_record_qa_evidence.py:register/valid_subset/lookup`，24–43、86–114 | 注册必传page_no，固定造original_page_url；valid_subset逐字段匹配page/url/unit/版本并验证摘录hash和子区间，本身未强制page正整数 | 可以登记一个None页JSON，却造出`pages/None.png`；后续并不会因此得到合格病历引用 | 保留source_ref、版本/run/权限/hash/区间验证；加入来源定位及原件链接，PDF页与快照行分别校验 | 中 |
| `backend/app/services/patient_record_result_contract.py:_record_ref`，161–204，关键177–179 | **硬要求**page_no为正int、original_page_url和quality非空，否则 `locator_or_quality_missing` | 无页引用判不合格。再精确的明细id/quote也救不了；结构异常还会变`receipt_shape_invalid` | 按定位类型校验：PDF要真实页；快照要同版本明细及原文区间/可回放链接。不能直接删掉定位要求 | 中 |
| `backend/app/services/check_items_contract.py:resolve_item_basis/authorize_source/object_basis_present`，202–247、317–336、455–482 | 模型basis中的page_no**可选**，写了必须一致；record来源仍委托旧 `_record_ref`；对象关联使用 `(page_no,unit_id)`和区间 | 新逐项合同并非强制模型写页码，但无页record仍被旧owner拒绝并局部降级。unit唯一且page均None时匹配核心可用；unit碰撞会串对象 | 先修record定位owner，再保留逐项合同；对象定位显式带版本/明细单元，匹配精确区间；无需重写逐项覆盖 | 中 |
| `backend/app/services/check_items_contract.py:bind_table_input`，537–553 | 已有表格对象无page来源，按sheet/row定位并prepare_window，sources显式page_no=None | **证明共同窗口/逐项核心已有无页用法**；不是授权病历冒充table_object绕开病历ACL | 复用窗口和basis规则；HIS继续走record身份owner，不能靠换source_kind规避权限 | 小 |
| `backend/app/services/evidence_floor_service.py:delivered_sources/qualify_item`，168–173、568–611 | 底线接收已核对basis，按object_original/reference_original所需角色及拒绝理由判定；无统一page正整数门槛 | 底线核心可用；下游看见不合格是病历owner已拒绝，不应归咎底线自带PDF约束 | 原样保留角色、逐项资格和需人工规则；适配在来源核验层完成 | 小 |
| `backend/app/services/table_finding_evidence.py:child_basis/delivered_quote_basis`，312–340、357–463 | 标题引用页可选，有原文可不写页；私有source_ref可匹配；但多处直接读`s['page_no']`，跨单元窗口要求document+page一致 | 给page_no=None可走无页引文；完全省键会KeyError；所有None页同文档不能仅靠此判断跨单元连续性 | 保留原文匹配；明确可空page字段，窗口连续性按同快照/文书及真实单元顺序区间核，不让不相邻行串引 | 小/中 |
| `backend/app/services/common_result_exit_service.py:_patient_floor/submit_result`，98–125、174–218 | 旧报告采纳上游record/basis资格；新items采用accumulator.finish及保存的窗口，不直接要求page | **共同出口可用**；当前上游的无页引用拒绝会带进最终结果。不要又在出口加“必须有页”门槛 | 原样复用封存/底线采用；只适配来源owner及展示，保留旧报告读取 | 小 |
| `backend/app/services/source_qa_contract.py:parse_answer/display_result`，183–218、394–401 | 标准是[S数字]，只验证本次来源；兼容[S1,P2]时才要求真实page一致；display可返回page=None及locator | **[S]本身可用**；无页来源若写[S,P]报 `source_qa_citation_page_mismatch`，不是全部Source QA必须有页 | 无页仍用[S]，宿主显示快照/文书/行定位；不伪造P。病历index/read/public_result另行适配 | 小 |

### 5. 检索索引

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/services/patient_record_sourceqa_index.py:index_context/projection/build_index/hydrate`，53–105、129–157、216–225 | projection含page_manifest/file_sha；构建只遍历成功且有artifact的页；hydrate按hit.page_no重新生成page_units，payload带file_id/uploader | 无页构建报 `PATIENT_RECORD_INDEX_EMPTY`；只写retrieval_chunks也过不了hydrate和绑定复核 | 以快照hash+文书/单元清单构projection；按单元构建和回源，不沿用旧projection标记；仍严格锁patient_record范围/版本/ACL | 中 |
| `backend/app/services/patient_record_sourceqa_chunks.py:fragments`，16–26、99–118 | 过滤selected_source，fallback是unrecognized-page；标题和文书页数对start/end/page做减法；spans已含unit/字符区间 | 无页或无start/end会KeyError/TypeError；来源method不对会空索引；不能只改page为None | 复用文本分块、原文spans和hash；标题用文书+明细/段落，邻接按单元顺序；长文切块不丢原文坐标 | 中 |
| `backend/app/retrieval/pg_fts.py:ensure_pg_schema/upsert_retrieval_chunks`，86–132、285–300；`vector_qdrant.py:_upsert_qdrant_points`，328–335；`database_pg.py:patient_record_sourceqa_indexes`，1799–1812 | retrieval_chunks.page_no是可空INTEGER，file_id可空；upsert缺页写None；Qdrant payload用.get；索引指针表无页字段 | **检索存储本身可用**，不必因HIS新建向量库/索引表。限制主要在病历构片与回源，不在FTS硬schema | 沿用索引与排序，快照身份/owner/单元定位正确投影；不能直接信任外部embedding_content/embedding为可引用原文 | 小 |

### 6. 整理层与维度

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/services/patient_record_fact_schema.py:Dimension/SCHEMAS/FactCandidate/SourceFragment`，5–95 | 八维事实字段独立于PDF；候选/来源page_no:int必填；MedicationOrder/LabResult仍要求拆开的name、结果等字段 | 字段schema可复用，但data_type不等于可直接入库的一条事实；无page候选不合schema | 复用八维字段；来源坐标按类型扩展。已结构化字段走确认模板映射，正文仍须抽取、校验字段出处 | 中 |
| `backend/app/services/patient_record_facts_storage.py:manifest/load_input/schedule/publish/list_facts`，30–93、182–190、314–334 | facts须complete结构；逐页构snapshot；publish存必填page；列表按page/unit/row排序 | 仅写原始明细不生成第三层；只绕过结构还会触碰存储页约束 | HIS用确定性目录+单位快照进入相同代次机制；重生成/切current指针可复用，排序改来源顺序 | 中 |
| `backend/app/services/patient_record_facts.py:build_work`，131–148、278–306；`patient_record_fact_layout.py:reconstruct/join_text_fields`，134–140、199–209 | build_work先作版面恢复/表格与叙述拆分；恢复仅对text_layer+有效bbox执行，并非全部事实都依赖bbox | 无bbox可以不作版面恢复，不会因此必然报错；但外层page/document定位仍挡无页。按data_type已有语义，无需再次猜表头/标题 | HIS直接构普通文本atoms或结构化字段atoms；跳PDF布局/表头映射，按data_type限定适用维度，再用现有抽取和校验 | 中 |
| `backend/app/services/patient_record_facts.py:validate_fact/redirect_dimension`，582–612、621–637、705–732 | 校验unit/page/row/文书成员、excerpt/field_spans、规范化与断言；method非text_layer且质量不“较可靠”会标需核对。费用文书会重定向维度 | 可复用字段原文约束；JSON字段若正文里没有值会FIELD_NOT_IN_EXCERPT，不能把JSON值伪装正文摘录；HIS误走OCR质量规则会普遍待核对 | 位置校验按快照单元；有JSON值时引用真实JSON路径及原值、字段来源单独可回放。可信度按导入完整性/字段映射，不能自动当人工核对过 | 中 |
| `backend/app/services/patient_record_medication_projection.py:order_rows_from_transcription/project_complete_medications`，476–518、750–764 | order_rows只认类型含“医嘱单”且unit_type=table；已知表头“医嘱内容”+6/7/9/10列，药名取cells[2]；完整投影要求正页并检查页范围 | 无页先报scope错误；纯正文MEDICATION不会进现有医嘱表行链。叙述扫描可能找到药名但不能证明字段及清单完整 | 按来源类型映射真实医嘱对象/字段/出处及覆盖集合，再复用词典、分区、质量和清单分页。没有样例前不能定“零改用药工具” | 中/大 |

### 7. 前端

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `frontend/src/lib/api.ts:PatientRecordDocument/Unit/FactSource/PatientRecordPageContent/页面请求`，2956–3040、3080–3081、3194–3203；`lib/patient-record-chat.ts:PatientRecordSource`，9–12 | 病历类型page_no/start_page/end_page均number；API只有pages/{page}/content、.png、crop路径 | 无页定位类型不成立，发出错误页请求；仅改TS为可空不能修组件 | 增加快照原文及单元定位类型/API；物理页字段只在PDF分支使用 | 中 |
| `frontend/src/components/patient-records/RecordWorkspace.tsx:RecordWorkspace/locateDocument/locateFact`，90–110、136–165、190–228；`RecordDirectory.tsx:RecordDirectory`，30–41 | 默认compare；加载页清单/当前页content；所有目录、搜索、事实都转page+unit；文书显示起止页 | 无页会空列表/请求页1/无法跳转；没有原图仍默认对照模式 | HIS按文书/单元阅读，默认快照文本；同一版本支持unit定位。PDF仍按页对照，不做其它页面改版 | 中 |
| `frontend/src/components/patient-records/RecordReader.tsx:RecordReader`，35–54、72–89；`RecordTableViewer.tsx:RecordTableViewer`，24–30 | Reader总请求页图，翻页范围1..pageCount；表格裁剪失败回退整页图。bbox只是高亮 | 看原件/表格回退均失败；无bbox本身已有“只能定位到页”退路，但无page没有文本退路 | 原件viewer按来源分支；HIS展示冻结原始明细文本/JSON，字符区间高亮，不生成虚假页图 | 中 |
| `frontend/src/components/patient-records/RecordFacts.tsx:来源按钮`，62–65；`RecordSearch.tsx:分组/结果`，76–82、133–142 | 事实和搜索显示页，点击委托page定位 | 可看到部分正文但位置乱码/跳转错误 | 共享来源位置显示与跳转，快照显示文书/明细/段落，PDF显示页 | 小/中 |
| `frontend/src/components/chat/PatientRecordAnswer.tsx:PatientRecordAnswer`，39–51、78–81；`PatientRecordChat.tsx:openPage`，64–68、105–107 | 引用显示第N版第P页；看原页请求PNG | 无页引用显示undefined或原件弹窗失败；缺“数据截至时间” | 来源类型驱动打开快照原文；答案统一展示版本与数据截至时间 | 中 |
| `frontend/src/components/skill-run/PatientRecordReport.tsx:sourceLocation/报告引用`，32–34、115–119；`CheckItemsReport.tsx:依据显示`，65；`backend/app/services/check_items_contract.py:render`，272–284 | 旧报告除补充表格外显示页；新逐项报告也仍显示“第page_no页”，服务端render同样 | 新合同验过不表示展示正确，仍可能第None/undefined页；旧链接用page参数 | 两种格式共享快照/页定位展示，报告链接保留精确version+unit；旧PDF历史报告按旧坐标读 | 小/中 |

### 8. 权限与审计

| 位置（文件:函数/行） | 现在的假设与证据 | 接入病案表时会怎样 | 最小改法 | 大小 |
|---|---|---|---|---|
| `backend/app/services/patient_record_access.py:require_reader/version/encounter`，16–44；`api/v1/patient_records.py:_scope/list_versions/merge_encounters`，51–54、231–248、431–451 | owner叫uploaded_by；非admin仅owner可读；version查询还强制上传通道；合并要求同owner | 拉取人可以承担owner语义，但新通道先返回404。不能按外部platform_user_id自动授权当前调用人 | 归属仍按决策L：拉取人/外部调用身份，管理员全读；去掉仅上传的来源过滤，保留同owner合并、撤权与版本作废复查 | 中 |
| `backend/app/services/patient_record_run_access.py:bound_run_read_access/bound_run_read_where`，8–45 | Python鉴权和列表SQL都要求上传版本；SQL JOIN files并筛patient_record_upload，owner字段在encounter/version双核 | 即使读取工具修好，报告列表/读取仍可能被拒绝或静默消失 | 同步改Python与SQL ACL，快照原件/报告也按病历域授权，不放进公共library | 中 |
| `backend/app/core/private_file_sources.py:PRIVATE_SOURCE_CHANNELS`，3–10 | 通用文件路径排除external_facade及patient_record_upload两种private来源 | 如用新HIS文件通道却未加入排除规则，失去该处通用路径隔离；不能因此断言所有通用API都会泄漏，仍有各自ACL | 快照资产登记为private来源并核对使用该过滤器的入口；不得为了通过上传通道校验谎称PDF上传 | 小 |
| `backend/app/core/database_pg.py:encounter_lifecycle_events`，728–740；`api/v1/patient_records.py:_record_event`，472–479 | 已有actor_id/时间/就诊/版本/前后状态审计，但action只允许void/restore | 不能把pull写进现有表，直接写报CHECK错误；created_by/uploaded_by不是完整拉取审计 | 增加拉取事件或扩现有审计种类：操作人/触发方式/患者及来源键/开始结束时间/结果/新版本/hash/截至时间；失败亦可审计 | 中 |
| `backend/app/schemas/managed_external_connections.py:CreateExternalConnectionRequest/ExternalOperationPayload`，50–61、85–95；`managed_external_connection_service.py:URL校验`，99–100；`managed_external_operation_executor.py:传输`，536–575 | 连接配置是base_url+HTTP method/path，base_url仅http/https；执行器httpx。病历代码范围未找到mda/HIS拉取专门入口及权限 | **只读DB视图连接及管理员开通拉取权限尚是缺口**；不能把已有“能读病历”或HTTP read权限当成可拉院内库 | 单独补最小只读来源适配、管理员预配置SQL/字段、用户拉取grant；系统拉取入快照，模型只读入库材料 | 中 |

## 因果链：哪些是必须关闭的阻断

无页来源当前最早会在入库/选版处停住：

`病案表明细 → PDF入口422 / 无file约束错 → 新来源不在versions/access查询 → 没有成功page不能绑定 → 工具找不到page → 无页record引用被_record_ref拒绝`。

即使逐个绕过这些硬拒绝，还有三类更难看见的错误：

1. **空搜索被说成查完没找到。** page_rows为空时scan_search没有迭代，unsearched也为空；现有工具可以给complete。接入后必须用原快照的明细/单元清单作分母，不能继续用“失败页为空”证明完整。
2. **正文变成其他文字。** 默认阅读、结构输入和Source QA构片都依赖正文来源选择。`method=his`没接上selected_source/collection，即使正文入库也可能没被消费。
3. **有用药分类却无完整用药对象。** 当前医嘱对象按PDF表头/物理行提取；data_type=MEDICATION只能说明这段谈用药，不能证明一行一个药、剂量途径已拆好、全部药都枚举到了。

因此，**不能只把page_no改nullable，也不能只把读取工具改接受unit_id就宣布完成**。共同窗口和底线保持不动，必须沿上面这条链改病历适配与来源定位。

## 三层在病案表上如何落地，复用到哪一步

### 原件层：保存快照，保留文件资产是更短的路

files表本身不要求PDF。建议把每次拉取的主表、明细及拉取元数据保存为真实不可变快照原件，并保留资产id/hash；不是把数据库行冒充上传PDF。这样无需立即删除贯穿version/run/medication/index的file_id和hash。

最少需要的来源信息（**建议字段，不是当前已有接口**）：来源种类/连接标识/映射模板版本、机构及病案主键、源病案号/就诊号/类型、快照资产/hash、拉取操作人、拉取完成时间、数据截至时间、明细集合/数量和转录清单hash。保留当前version_id、序号、状态、revision及幂等约束；一次新拉取形成新版本，重试同一操作才复用幂等键，不能按内容hash把后续拉取吞掉。

`parse_run_id`可先保留为转录构建代次，snapshot策略不跑解析/OCR。这比把parse_run从所有身份/事实/检索/引用中拆掉更小；名称未改不代表实际执行PDF parser。页面数只在PDF来源有意义，HIS进度应显示已拉取/已转录明细或单元数。

拉取时间与“数据截至时间”应分开：updated_at最大值不是完整快照时点，visit_date也不是实时更新时间。若源库不给可信业务截至时间，必须显示为“快照读取截至/拉取完成时间”，不要暗示已覆盖此刻所有临床数据。主表与明细分多批查询的时间一致性，要由真实接口/视图能力确认。

### 转录层：已知类型直接成目录，保留稳定明细定位

每条原始明细都保留，不预先过滤OTHER/UNKNOWN，也不只取药学相关行。单元身份以当前版本/转录代次限定，单元编号可为明细id+段落序号；还要保留原始正文区间及分段算法/映射版本。重新拉取同一明细id可以出现新正文，不能让旧引用跟随它更新。

目录按data_source生成，显式映射当前文书类型：如LONGTERM_ORDER→医嘱单（长期）、TEMPORARY_ORDER→医嘱单（临时）、LABORATORY_REPORT→检验报告、影像/超声/ECG→检查报告。CASE_INFO/SUMMARY/OTHER等没有一对一当前类型时保留原始编码并标清映射结果；不要让模型猜一个不存在的精细类型。跳过PDF边界、标题类型判定和版面恢复，保留目录覆盖/唯一身份/原件hash核验。

“每个data_source一份文书”可以先作为**目录分组**，但不一定等于真实一份文书。多天的检验、多个报告或多次病程记录可能共用data_source。样例若能给报告/记录实例id，按实例组；若不能，保留每行/日期/原始id且明确这是类别分组，不能推断跨行共享报告日期、表头或医嘱成组关系。单元顺序要冻结，不能依赖数据库自然返回顺序。

原文定位至少能回答：哪次就诊、哪版快照、哪份文书/分组、哪条明细、哪个字段/正文段落、哪个字符区间。PDF才附page/bbox；快照附data_content区间或data_json路径及原值。正文阅读使用真实data_content，keywords/embedding_content/header_content作为附加元数据，不能替代原文。

### 整理层：复用八维与校验，不能只做编码改名

可以复用事实schema、规范化/断言保护、原文成员及摘录校验、覆盖清单、generation保存与current指针、分类信息分页、术语词典和重生成方式。source_locator适配后，这些不需要另建事实系统。

data_type用于选整理入口/允许的维度。例如MEDICATION/V_MEDICATION优先medication_order，LAB_ITEM优先lab_result，DIAGNOSIS_INFO/PRELIMINARY_DIAGNOSIS优先diagnosis；其余需结合data_source和内容。TREATMENT不能默认都是用药或已完成手术，PHYSICAL_EXAM既可能是叙述查体也可能含测量，AUXILIARY_EXAMINATION可能同时含检验与检查。现病史/病程原文不能整段硬塞basic_info，它可以留在转录层，必要时抽其中的八维事实。

如果data_json已有明确药名、剂量、结果等，确认字段模板后走确定性映射，保留字段级来源和完整性。**data_json可选，不等于每行已经结构化**；正文仍需抽取时复用现有普通文本工作项、抽取和校验，跳过PDF表格复原/表头猜测。现有validate_fact只认可正文/字段span的值，JSON-only值必须有真实JSON引用资格，不能人为把值拼到正文再当原始摘录。

用药清单要单独适配明细到对象枚举：保留长期/临时/出院带药、执行记录、历史/计划/否定、收费等角色及无法判断项。不能因MEDICATION标签直接把病程中的药名算成当前有效医嘱；也不能把“没有匹配到词典”的药丢出完整性分母。接入多个来源不自动医嘱去重，疑似重复保留各自出处，符合决策L。

## 与绑定文档五步方案的关系

该方案要解决读取/交付/结果核对的重复机制；本任务要解决来源不是PDF。两者可以在同一病历薄适配上衔接，但不能把旧方案当成“HIS已经支持”。

- 第1步“冻结对象+目录/读取”：当前基线已存在BoundRecordReader及通用读节路由，但仍按物理页。HIS扩展放在这里：快照身份、文书单元目录、按unit_id读原文、原件回放。
- 第2步“实际交付窗口”：当前registry已有区间/text hash及prepare/return/send，DocumentDelivery已有实际发送观察。无页来源沿用，不再造窗口协议。
- 第3步“逐项合同+共同出口”：当前check_items_contract已有page可选的basis，但record owner还强制正页和页图链接。最小切口是owner的类型化定位，以及用药对象来源/显示；不能为HIS另开报告合同。
- 第4/5步的发布迁移、退役删除不是此次排查或首个HIS适配的授权；不改旧PDF精确版本、不重写旧报告、不顺带换执行器。

## 建议最小切入顺序（Now）

1. **先确认一份脱敏主表+明细样例及字段对应。** 定病案/就诊匹配、MEDICATION/LAB_ITEM粒度、真实记录实例与原文/JSON来源；冻结所需定位与覆盖分母。没有样例也能确认上述代码阻断，不能据表结构承诺清单完整。
2. **接原件快照、归属和新版本。** 真实快照资产+hash，来源类型和截至时间，幂等/操作审计；修versions/access/报告ACL的上传通道限制。外部数据库读取由管理员预配置且用户具备拉取权限，模型不碰SQL。
3. **接确定性转录和单元定位。** 放宽病历物理页必填约束；保留转录代次/清单hash；每个明细有可回放单元，已知data_source成目录，跳PDF/OCR/边界模型。此时先做到能查阅、搜、按明细看原件，界面补对应定位。
4. **贯通读取和引用资格。** 修改BoundRecordReader、Chat原文读取、source注册及_record_ref；沿用DocumentDelivery、HostReceiptRegistry、check_items和共同出口。验证引用能跳到精确快照/正文区间，旧PDF定位仍成立。
5. **接检索和整理。** 复用FTS/Qdrant，改病历构片/回源；按data_type走字段映射或普通文本抽取。用药对象另做明细适配，并以源对象/区间清单证明不漏；然后接药物清单和逐项检查。模型调用、实际数据库接入及真实验收在后续实施授权中进行，本轮为零。
6. **最后接刷新时机。** 按I节在绑定/运行前判断超过可配置10分钟，刷新成功建立新版本再绑定；当前运行、旧问答与历史报告继续用旧版。刷新失败明确显示旧版及截至时间，不能静默宣称新数据。

以上是切口顺序，不是新增平台改造项目。第2/3/4项缺任何一项，都不能称无页来源已经可安全使用。只读数据库连接属于I节已定但尚未实现的能力，具体实现范围仍需在拿到视图/接口及样例后确认。

## 可以原样复用 / 必须改 / Later / Not needed

| 判断 | 内容 |
|---|---|
| 可原样复用核心 | 中立documents身份；就诊版本/作废/人工身份确认的业务规则；真实原件资产hash；HostReceiptRegistry精确窗口与DocumentDelivery观察；共同底线角色规则、逐项覆盖及结果封存；FTS/Qdrant存储与排序；八维事实字段、术语和原文校验核心 |
| 必须改适配 | 上传通道过滤和快照创建；病历units/fact_sources的必填物理页约束；可读/manifest/目录判据；按页读取、搜索及索引回源；_record_ref硬页/页图要求；PDF医嘱表行到HIS用药对象；快照原文查看/引用跳转；截至时间、拉取权限与审计 |
| Later | 更多医院字段模板、特殊data_json结构、非本院新增来源、批量导入与大规模临床效果验收、旧执行分支物理删除；这些没有必要在第一份病案快照接入时一起做 |
| Not needed | 新向量库/新数据库/新Agent运行时；把病历复制进公共KB；为无页生成PDF或假页码；模型直连院内库；重新做全部OCR；自动合并病案/自动去重跨来源医嘱；无关全库重索引、历史报告重写 |

## 需要样例或院内接口信息才能定的问题

| 问题 | 为什么会改变接法 |
|---|---|
| MEDICATION/V_MEDICATION每行是一条医嘱、一个成组医嘱，还是整段/整张单？带*变体的实际含义？ | 决定对象枚举、剂量/途径/频次/起止时间抽取、组合关系及完整性分母；不能根据编码推断 |
| LAB_ITEM是一项结果、一组报告还是叙述？报告id、采样/报告时间、单位/参考范围/异常标志在哪里？ | 决定能否确定性投影，及能否跨行共享报告元信息；当前schema不接受多个项目合成一条结果 |
| data_json实际键、值类型、空值/嵌套/数组例子、模式是否随data_type变化？与data_content冲突时谁权威？ | 决定字段模板和JSON路径引用，避免正文校验拒绝或字段被静默删除；本次只有“可能有department”的说明 |
| mcid=info.id和mcid=mc_code的历史比例/歧义；同机构不同就诊会不会共用病案号？ | 决定查询不能简单OR后去重/合并；要先按机构/来源验证关联，歧义需人工处理，不串住院 |
| visit_number是一次就诊号还是患者固定住院号？visit_date是否就是入院日？门诊/住院及住院次数、出院日期、机构命名空间在哪里？ | 决定匹配当前身份规则还是须追加字段；相同病案号/姓名不证明同次就诊 |
| 一个data_source有几份实际文书？header_content/reference_source/data_json有没有报告/记录实例id？明细何种顺序有意义？ | 决定data_source可否作为文书，还是只能类别分组；稳定排序、防跨报告借日期/表头 |
| 正文是纯文本、HTML、Markdown、转义字符串还是含表格/图片引用？长文断段是否会切断字段、成组关系？ | 决定如实转录及字符坐标；转换显示与原文必须分开。温度图/知情同意若无可读正文不能声称完整转录 |
| data_content为空字符串时含义是什么？未识别或未知data_source/data_type占比？ | text NOT NULL不保证可读；空值/缺字段需留缺口，不能跳过后报全部可用 |
| 两表读取能否在一个一致事务/视图快照内完成，分页期间会不会增改删？有没有真实数据截至时间、删除/作废信息？ | 决定全量快照一致性、刷新覆盖和数据截至标签；仅max(updated_at)不能证明完整 |
| platform_user_id/userid与本平台users怎么映射？谁授权拉取、失败或自动刷新记哪个actor？重复拉取人不同怎样归属？ | 决策L是归拉取人，不是自动归外部字段；当前owner+同owner合并，必须避免跨用户合并和后台账号替换归属 |
| 只读视图账号、管理员预设SQL/参数/字段白名单、分页限制、查询超时和允许拉取范围是什么？ | 当前只有HTTP连接，需要真实最小DB读取边界；本轮不连接、不猜生产SQL |
| 有无完整脱敏样例：至少含长期/临时/出院用药、检验、叙述、JSON-only字段和同号不同就诊？ | 后续才能验证对象不漏、快照引用回放和负例拒绝；表结构不能替代验收样本 |

## 后续实施的最小验收口径（本轮未执行）

只需围绕上述根因验收，不启动大规模模型评测：全部源明细/分段单元有去向，正文与快照原值可对照；无页来源目录、搜索、原文读取不空转；已发送区间可引用，未发送/跨版本/跨run/撤权/作废拒绝；每条引用能打开同版原始明细并显示截至时间；用药对象逐项交代、缺字段明确；刷新不覆盖旧版；一份旧PDF的页图、定位和引用仍正常。

本报告只证明源码中的接入假设与切口，未证明真实视图可连接、样例字段足够、事实抽取准确或院内临床可用。**READY：排查交付完成；当前无页病案来源接入仍需上述适配。**
