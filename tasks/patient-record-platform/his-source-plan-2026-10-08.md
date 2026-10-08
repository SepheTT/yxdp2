# 院内病案表接入可执行计划（2026-10-08）

READY：计划可评审；不是接入已完成，也不是开发、模型调用或上线授权。

## 1. 冻结目标、范围与证据

目标只有一个：把一次就诊的 `mda_medcase_info` 主表和 `mda_medcase_data` 明细，接进现有病历中心。做到查阅、全文搜索、按明细看原件、问答带同版引用、用药清单和现有逐项检查可用；旧 PDF 的身份确认、解析、页图、引用和历史报告行为不变。

完成条件：全部源明细有去向，原文逐字可回放；长期医嘱不会被按天展开行重复计数；未经实际交付、跨版本或撤权的引用被拒；新导入不改变旧运行的材料；四批的离线测试与独立 PostgreSQL（下称 PG）测试通过，最后完成有限的真实样例验收。样例缺少的检验、检查、出院、诊断信息专门映射不算本期能力。

本轮独立读了 `AGENTS.md` 的 Decision and Execution Standard、两份优先规范、四份指定输入，以及下文列出的当前代码。当前分支 `plan/his-source-adapter`；HEAD 和本地 `origin/main` 都是 `979e40ada123f4604fa3ae3a868eaa283863c30a`；未 fetch。排查报告基线是 `1341b793…`，本计划重新核对位置，未把旧行号当成当前事实。

证据分开看：代码限制已按当前源码核实；8 个主表、200 条明细、医嘱数量和 JSON 形态来自指定样例分析。本轮以只读事务尝试连接样例库，TCP 和本地 socket 均被执行环境拒绝（`Operation not permitted`），因此没有本轮数据库实测。没有调用模型、SSH、执行测试、启动服务、改数据库或生产文件，没有 commit/push。本文中的命令、测试和新增函数都是后续实施约定，不能当成已通过证据。

**Now（本期）**：管理员开发期导入、不可变快照、身份确认、确定性转录、来源定位、读取/检索、用药与治疗字段映射、已有叙述事实抽取适配、问答及逐项检查来源适配。

**Later（以后）**：真实 HTTP/只读数据库视图连接器、用户 HIS 拉取授权、手动/智能体刷新与超过可配置 10 分钟的运行前刷新；样例缺少类型的专门映射；批量同步。本期只冻结这些入口的边界，不实现、不在界面声称已支持实时 HIS。

**Not needed（不做）**：新数据库/向量库/Agent 引擎、公共 KB 病历副本、假 PDF/假页码、模型直连院内 SQL、跨来源自动去重或合并、写回医院、旧执行器退役、旧报告重写、全库重索引、扩大临床基准测试。

## 2. 骨架逐条核实与修正

路径均相对仓库根目录；`services/` 是 `backend/app/services/`，后文简写的 `schemas/`、`core/` 同属 backend/app，`patient_records.py` 是 backend/app/api/v1/patient_records.py；前端组件名指已列出的对应目录。表中“新增”表示拟开发，其他函数名已在当前源码核对。ACL 指访问权限检查。

| 骨架项 | 当前代码：文件:函数/表 | 核实结果与本计划修正 |
|---|---|---|
| 一.1 规范载荷，解开 JSON | `services/patient_record_fact_schema.py:MedicationOrder/Procedure`；`services/patient_record_facts.py:validate_fact` | 已有药物字段可复用，但没有 MDA 规范载荷。新增严格载荷校验。解码结果是派生数据，必须同时保留原始 `data_json`，不能覆盖原件；见第 3 节。 |
| 一.2 JSON 原件、新版本 | `backend/app/core/database_pg.py:files/documents/encounter_versions/document_parse_runs`；`backend/app/api/v1/patient_records.py:upload_record/_page_count` | files 不限 PDF；上传路由只收真实 PDF，且会启动 PDF 身份/解析任务。新增独立管理员导入入口，保留 file/hash/version/parse_run 身份，不放宽旧上传路由。 |
| 一.2 版本详情/原件响应 | `patient_records.py:get_version/download_original` | **骨架遗漏**：get_version 无条件用 fitz 算页数，原件下载固定 application/pdf；新通道通过 ACL 后仍会失败或类型错误。必须按 source_kind 返回空物理页与 JSON MIME，保留 private/no-store 响应和作废提示。 |
| 一.3 权限、审计都以后做 | `patient_records.py:_writer/_record_event`；`database_pg.py:encounter_lifecycle_events` | 修正：真实拉取 grant 和自动刷新以后做；本期导入必须管理员鉴权，并记成功/失败/重试。现有生命周期事件只容许 void/restore，新增导入操作表，不把 import 塞进旧 CHECK。 |
| 二 原件时间等于数据截至 | `services/patient_record_chat.py:binding_view/start_context`；`patient_records.py:_version_view` | 修正：源业务截至、源快照读取时点、样例导入时点分开。旧 SQL 文件今天导入不等于今天的临床数据。没有可靠截至时间就显示“业务截至未知；样例导入于…”，不显示“数据截至现在”。 |
| 二 一行一单元/长文拆段 | `database_pg.py:document_content_units/encounter_fact_sources`；`services/patient_record_processing.py:content_units/publish_batch` | units.page_no 和事实出处 page_no 都必填；units 只有到 pages 的复合外键。需放宽为来源分支，保留真实页外键，补单独 parse_run 外键，防 NULL 页绕过归属。单元身份限定在版本/代次内，不只用裸明细键。 |
| 二 按 data_source 成文书 | `services/patient_record_structure.py:TYPES/validate_coverage/advance`；`patient_record_structure_storage.py:manifest/load_input/publish/document_content` | 可确定性生成目录；不能把类别分组说成一份真实签署文书。病程每条明细一份，同日多条也不合并；入院/医嘱是类别目录。全局顺序先按分组再按稳定源序排列，否则现有连续覆盖校验不成立。 |
| 二 MEDICATION/TREATMENT 映射 | `patient_record_facts.py:build_work/advance/validate_fact`；`patient_record_fact_schema.py:SCHEMAS` | 修正：两种类型不进入同一维度。药物进入 medication_order；治疗只在名称/类型可证明是操作时进入 procedure，保留“医嘱/计划”，不能声称已完成手术。未知治疗保留转录和待核对项。 |
| 二 V_ 不生成新医嘱 | `patient_record_medication_projection.py:order_rows_from_transcription/project_complete_medications` | 当前只认 PDF 医嘱表头与行。新增快照对象投影；不是按药名去重。每条 MEDICATION 保留独立对象；V_ 唯一关联成功才作为每日在用资料，歧义/孤儿进入缺口，不能静默消失，也不能证明实际给药。 |
| 二 叙述沿用事实抽取 | `patient_record_facts_storage.py:load_input/schedule/publish/list_facts`；`patient_record_fact_schema.py:FactCandidate/SourceFragment` | 抽取与规范化核心可复用；输入、页码 schema、来源校验和排序必须适配。快照跳过 PDF 版面恢复、表头猜测与 OCR 风险规则。跨明细拼字段必须禁止，不能因所有 page=None 被当成同页。 |
| 三 可读/绑定/manifest | `patient_record_versions.py:versions/selection/processing_view`；`patient_record_processing.py:bound_run/progress`；`patient_record_chat.py:bind/page_manifest/start_context`；`patient_record_run_context.py:authorized_version/bind_run/start_run_context/SNAPSHOT_KEYS` | 仍要求上传通道、complete_transcription 和成功页。新增 snapshot_transcription 分支，冻结原件 hash＋单元清单 hash。PDF 的旧 page_manifest 算法与已存上下文原样兼容，不全局换 hash 造成旧运行失效。 |
| 三 概览/搜索/原文/目录 | `patient_record_access.py:page_content/scan_search`；`patient_record_search.py:find_matches/completeness`；`patient_record_tools.py:_patient_record_overview/_patient_record_list_records/_patient_record_search/_patient_record_read_original`；`tool_runtime/bound_record_reader.py:BoundRecordReader.directory/selection/read` | 现为物理页循环。快照按冻结单元集合读/扫描，空列表不能推导“已搜完”；原文支持 unit_id 和原文区间续读。普通工具参数已有可选 page/unit，主要是执行路径不支持。 |
| 三 窗口/共同出口不改 | `patient_record_qa_evidence.py:register/valid_subset`；`patient_record_result_contract.py:_record_ref/render_report`；`check_items_contract.py:resolve_item_basis/render/object_basis_present` | 核心实际交付窗口、角色底线、逐项合同、共同封存机制可保持。**来源适配不能不改**：register 固定造 PNG URL，_record_ref 强制正页；需类型化 locator、服务器生成回放链接及绑定核验。check_items 只需定位展示/对象匹配适配，不造新合同。 |
| 三 索引复用 | `patient_record_sourceqa_chunks.py:fragments/directory_identity`；`patient_record_sourceqa_index.py:projection/build_index/hydrate` | PG FTS（全文检索）和 Qdrant 存储允许空 page；病历构片/回源不允许。新增快照单元构片、同版回源；PDF 保留当前 pr-sourceqa-v4 标识，HIS 用独立投影标识，避免旧索引无故失效。 |
| 三 问答消费者 | `patient_record_sourceqa_reading.py:read/retrieve/revalidate`；`patient_record_sourceqa_service.py:public_result`；`patient_record_qa_service.py:QAService.document_context/read_document_neighbors/annotate_repeats/result` | **骨架遗漏**：Source QA（从原文检索作答）邻接扩展在页范围里走，公开引用携带 physical_spans；默认 six_step 引擎也按页补读。两条已支持的问答路径都补来源适配，不顺带换默认引擎/模型。无页问答用 [S数字]，不能 [S数字,P页]。 |
| 三 用药清单消费者 | `patient_record_medication_contract.py:MedicationScope/validate_medication_list`；`patient_record_medication_service.py:load_medication_snapshot/_coverage`；`patient_record_medication_tool.py:load_list/navigation/bounded_list` | **骨架遗漏**：scope 要求 expected_page_count>=1，合同要求每个来源有页，覆盖按 range(page_count)，工具导航也造页。全链扩展快照分母，不能只改投影函数。 |
| 三 默认材料/逐项检查 | `material_blocks/assembly.py:assemble/Preparation.original`；`material_blocks/skill_input.py:RecordSkillInput.dispatch/_object_delivered`；`material_blocks/record_index.py`；`material_blocks/registry.py:DEFINITIONS` | **骨架遗漏**：assemble.linked 会跳过无页出处，_object_delivered 强制整数页，original 按页展开。必须接 unit/locator，使现有 skill 真拿到原文。只扩定位、参数和来源文案；不改预算/调度/准入规则。 |
| 三 前端 | `frontend/src/lib/api.ts:PatientRecordDocument/Unit/FactSource/SearchHit`；`lib/patient-record-chat.ts:PatientRecordSource`；RecordWorkspace/Reader/Directory/Facts/Search/TableViewer；PatientRecordAnswer/Chat；PatientRecordReport/CheckItemsReport | 成立但不完整：详情路由 `PatientRecordDetailPage`、导入确认页 `PatientRecordUploadPage`、RecordProgress/VersionPanel 也把缺页当页 1/显示页数。增加来源分支与共享位置显示，不只把 TS number 改可空。 |
| 四 身份候选 | `patient_record_identity.py:IdentityValue/identity_state/matching_encounters`；`patient_records.py:confirm_identity`；`patient_record_versions.py:match_identity` | 主表可直接出候选，但现有候选展示与提交依赖页面来源。补主表 JSON 路径回放；visit_date 未确认是入院日期前不填 admission_date。仅病案号不得自动追加，现有 owner/命名空间/冲突/人工确认规则保留。 |
| 四 权限/私有来源 | `patient_record_access.py:version`；`patient_record_run_access.py:bound_run_read_where`；`patient_records.py:list_versions`；`backend/app/core/private_file_sources.py` | 不是删除来源限制，而是按来源种类与私有通道**成对列白名单**；未知通道仍拒绝。文件、就诊、版本、报告都按当前 owner/admin 复核，不信医院 platform_user_id。 |
| 四 通用文件消费者 | `library_file_service.py:get_file_or_raise`；`material_blocks/supplements.py:readable_file`；`document_rag_reset_service.py:build_reset_manifest` | **骨架遗漏**：还有硬编码上传通道排除/保护。快照不能通过通用文件详情、补充材料入口绕开病历 ACL，也不能落入 KB 重置范围。补明确排除/保护；不建设快照补充材料新功能。 |
| 五 样例验收 | 现有单测、PG fixture、frontend DOM 测试；`scripts/acceptance/offline_manifest.json` | 补空病案、错误 JSON、孤儿/多义 V_、跨用户/版本/run、未实际交付、失败重试与旧 PDF 回归。真实逐项检查不仅要病历原文；需规范依据的结论也必须满足当前规则，不能“有明细引用就算临床合格”。 |

## 3. 规范快照、原件与定位合同

### 3.1 规范快照载荷 v1

“规范载荷”是本平台内部统一输入格式；医院接口返回不要求长这样。以下值都是字段说明占位符，不是样例患者数据。新增 `backend/app/schemas/patient_record_snapshots.py:SnapshotPayload/SourceMetadata/DetailRow/SourceLocator`，使用严格 schema：未知来源版本、缺身份关联、重复明细键、非法时间/类型拒绝；原始业务扩展字段放 raw，不能静默丢失。

```json
{
  "schema_version": "mda-snapshot/v1",
  "source": {
    "kind": "mda_medcase",
    "mode": "sample_import",
    "connector_id": null,
    "connector_version": "mda-sample/v1",
    "mapping_version": "mda-medication-treatment/v1",
    "inst_id": "<机构来源键>",
    "source_record_key": "<主表内部键>",
    "mc_code": "<源病案键>",
    "association_mode": "info_id",
    "source_read_started_at": null,
    "source_read_completed_at": null,
    "business_as_of": null,
    "as_of_basis": "unknown",
    "consistency": "sample_export",
    "completeness": "sample_subset"
  },
  "info": {
    "id": "<主表内部键>",
    "inst_id": "<机构来源键>",
    "mc_code": "<源病案键>",
    "visit_type": 2,
    "visit_number": null,
    "visit_date": null
  },
  "data": [
    {
      "id": "<明细内部键>",
      "mcid": "<主表内部键>",
      "source_order": 0,
      "data_source": "LONGTERM_ORDER",
      "data_type": "MEDICATION",
      "visit_date": null,
      "data_content": "<未改写的原始正文>",
      "data_json": {},
      "decode_status": "decoded_object"
    }
  ],
  "raw": {
    "info": {},
    "data": []
  }
}
```

字段与限制：

- 一个载荷只含一个主表对象及其明细；id/mcid 等来源键统一转内部字符串，原始类型和值仍在 raw。机构＋来源种类＋主表键限定来源记录，**不是本平台 encounter_id，也不是临床同次就诊的证明**。v1 只允许 `association_mode=info_id`，逐条检查 mcid；不做 id 或病案号的 OR 查询。主表/明细机构若都有值，必须一致。
- 这里的 inst_id 等是规范字段名，不承诺医院源表同名。实施前 CLI inspect-only 查询 information_schema 并列出源列→规范字段映射及数据类型；本轮无法连库的源列不猜。映射缺少机构/关联键就停止导入并报告。这个核对只输出列名、类型、数量，不输出真实键值。
- info 保留可用身份字段作候选，raw 保存全部原始列，包括可空值；`source.mc_code/inst_id/source_record_key` 必须与 raw/info 一致。缺少就诊号/住院次数不猜；人工指定仍走已有确认页。样例未证明 visit_date=入院日。
- data 每行保留 data_source/data_type/visit_date/body；`header_content/keywords/embedding_content/reference_source` 等原始列放 raw 及单元附加元数据，不替代 data_content。医院 embedding 不导入平台向量库。
- data_json 从 object 原样用；从 JSON string 最多再解一层且结果必须为 object；null 记 missing，非法/数组/额外嵌套记 invalid/unsupported。正文可读的行仍转录，字段映射留失败项；不能假设所有病程行都是结构化 JSON。正文空行仍进覆盖清单，状态 empty/unreadable，不生成假文字。
- raw 与 info/data 一一对应，保留解码前 JSON 字符串、空值、原始正文；normalized 内容必须能由 raw 按指定 mapping_version 重算。规范字段改了而 raw 不对应，拒绝入库。
- source_order 在一次导出内稳定、连续、唯一；固定查询排序后生成，不用数据库自然顺序。原始顺序与目录阅读顺序分开保存。
- source_read_* 是来源读取时段，business_as_of 是医院明确给出的业务截至；as_of_basis 只允许 hospital_declared / consistent_read / unknown。consistent_read 只描述一致读取时点，不冒充业务完整。sample_subset 是样例子集，不能宣称全病案/全住院数据已齐。
- `imported_at/actor_id/operation_id` 由服务器写入。骨架的 fetched_by 不从载荷信任；未来 fetched_at 是系统完成真实拉取的时间，也不由模型填写。本期 sample_import 不假装执行拉取。

### 3.2 原件资产与不可变版本

原件指未经改写的输入字节；资产指带 file_id、存储位置和 hash 的私有文件。hash 是内容校验摘要，用来发现原件或派生材料变化。

| 对象 | 字段及规则 |
|---|---|
| 原件 files | 保留 file_id、file_sha256、storage_*、size、owner_user_id；channel 新增 `patient_record_snapshot`，user visibility，固定不含患者身份的文件名。保存请求原始 JSON 字节；SQL 样例由固定 SELECT 返回的原始行封装为 raw JSON，原 SQL 不复制进仓库。不能把解码后 JSON 当唯一原件。每次新操作写独立资产，禁止跨 owner/hash 去重共享。 |
| encounter_versions | 新增 `source_kind` 默认 pdf，取值 pdf / mda_medcase；`source_metadata_json` 默认 `{}`，只对快照要求完整 source、导入时间、截至解释、原始/派生载荷 hash 与映射版本。保留 file_id/hash、uploaded_by（本期管理员导入人即 owner）、序号、revision、状态、幂等键。文书中立 document_id 仍是每版独立。 |
| document_parse_runs | parse_run 名字沿用，HIS 含义是一次转录构建代次；策略 `snapshot_transcription/v1`，parser_backend=`mda_snapshot_v1`。source_document_id/file/hash 仍精确绑定；不建 document_parse_pages 或 PDF batch，不调用 OCR。artifact_paths_json 保存规范载荷、单元清单路径及 hash，parse_status 只表示转录完整，不表示医院业务数据完整。 |
| 单元清单 manifest | 每条源明细的状态、原文 hash、JSON 解码状态、对应全部 unit_ids；每单元的顺序、字符范围、正文 hash、来源定位；detail_count/unit_count/empty_count/unreadable_count、完整性、算法版本、快照 hash。hash 覆盖内容和顺序；不是只 hash 数量。空病案清单明确 empty，不能成为默认可问答版。 |
| 目录/事实代次 | 复用 patient_record_structures 与 encounter_fact_generations；input_hash 纳入原件、manifest、映射/分段版本与术语快照。重生成新派生代次；旧代次与历史 run 不随 current 指针变动。 |
| 操作审计/待办 | 新增 patient_record_snapshot_imports：operation_id、actor_id、trigger=admin_sample_import、kind、idempotency_key、request_hash、开始/结束时间、状态（started/queued/running/succeeded/failed）、error_code、version_id、source_identity_json；转录待办复用此行，补 lease_token/lease_until/attempts，不另建队列系统。敏感来源键只存私有数据库；应用日志/计划/汇总证据只记数量、状态和闭集错误码，不记原文/身份键/SQL/密钥。失败也落库。 |

原件、规范载荷、manifest 都先写临时文件，完成 hash 校验后原子落盘。请求只在一个事务里写原件登记、版本、queued 转录待办后返回；转录/目录由既有 patient_record_worker 异步处理，符合决策 B，不另起服务。worker 在自己的事务内写全部单元、manifest 和完成状态，并校验 lease/hash 后发布目录/readable 指针；崩溃不会让半份清单成为 readable。操作审计在独立短事务先记 started，失败独立记 failed；版本事务 rolled back 也不丢失败记录。过期租约/后台中断只重试同一操作及原版本，旧租约不能晚到发布；最多三次自动重试后明确失败，人工重试仍沿原操作。重试同一幂等键、同一请求 hash 返回原版本；同键异内容返回 409。新的幂等键即便内容相同也形成新版本，旧引用保持原版。重试不得自动恢复已作废版本。

### 3.3 单元与文书字段

unit_id 在 parse_run 内唯一，按 `detail:<来源键的安全编码>:<segment_index>` 生成；同一明细重新导入后的定位必须带新 version/parse_run。正文短行不拆，长正文按保留换行的段落边界拆；超长段必要时按字符拆，**所有字符都归属某段**。不 trim、不重排正文、不把字段名或辅助文本拼进原文。分段算法 `mda-segments/v1`；每段保存原正文的绝对 `[detail_start, detail_end)`，单元内引用区间另算，二者不能混用。

units 复用 full_text/order_index/unit_type/source_json/content_json；source_json.locator 存类型化定位，content_json 保存 data_source/type、source_order、decode_status、字段定位；HIS page_no/coordinates/table_ref 为 null，source.method=`snapshot_text`，不伪装 text_layer 或 OCR。阅读专用分支直接返回正文，避开 selected_source=blocks/tables 的筛选。

文书节点复用 document_id/type/unit_ids/start_unit_id/end_unit_id，增加 source_kind/group_kind/source_code/date_raw/order_index；HIS start_page/end_page=null。按明确 data_source 映射已有 TYPES：LONGTERM_ORDER→医嘱单（长期），TEMPORARY_ORDER→医嘱单（临时）；入院记录、病案首页、病程代码以样例 raw 分布锁入映射表，未知代码→未识别，保留原编码。病程一明细一文书；类别分组不借用另一行表头/日期。未确认的 CASE_INFO/SUMMARY 等不猜精细类型。新分组顺序与单元阅读顺序一致，validate_coverage 仍核查唯一、全覆盖、连续，不放弃校验。

### 3.4 类型化定位与引用资格

“locator（定位）”回答原文在哪；source_ref 是服务器发出的引用凭据，回答本次运行是否实际拿到这些原文。导航位置不能代替引用凭据。

```json
{
  "kind": "snapshot_detail",
  "version_id": "<平台版本键>",
  "parse_run_id": "<转录代次键>",
  "snapshot_sha256": "<原件摘要>",
  "manifest_sha256": "<单元清单摘要>",
  "record_document_id": "<目录文书键>",
  "detail_id": "<来源明细键>",
  "unit_id": "<阅读单元键>",
  "segment_index": 0,
  "field": "data_content",
  "start": 0,
  "end": 1,
  "detail_start": 0,
  "detail_end": 1,
  "json_pointer": null
}
```

- PDF 定位 kind=`pdf_page`，真实正 page_no 必填，unit/区间验证保持原规则；bbox 可选，页图 URL 必须由服务器生成。旧 receipt 没有 kind 时，只能按已冻结 PDF 来源解释，不能通用默认成 HIS。
- 快照定位 page_no/bbox/页图 URL 都为空；必须验证版/代次/hash/明细/单元所属、字符范围与逐字摘录。新增 `GET /api/v1/patient-records/versions/{version_id}/snapshot/details/{detail_id}` 及 units/{unit_id}/content 回放，沿现有 version ACL；路径参数正规编码，禁止客户端传存储路径/任意 URL。页图/crop/retry-PDF API 收到快照返回明确来源不支持，不尝试 fitz。
- 区间采用 Python Unicode 码点、左闭右开；前端以码点换算高亮，不能直接用 JavaScript UTF-16 下标。中文、emoji、换行/转义必须测试。原文坐标绑定原字符串，展示 Markdown 或格式化 JSON 后不能把展示坐标写回原文。
- 字段事实保存 `field_sources`：原始 JSON Pointer（JSON 字段路径，如 `/drug_name`）、原值、data_content 中唯一可验证 span。同值多处出现必须按模板字段行定位，不随便找第一个相同数字。当前样例药物/治疗字段都能回到正文，优先正文引用。
- JSON-only 值：本期保存字段与路径，原件可看；若正文无对应文字，不生成可引用的临床事实，记 FIELD_SOURCE_UNSUPPORTED 待核对。未来若要让纯 JSON 值成为独立引用材料，需定义并实际交付专用字段表示，不能把拼出的文字冒充原正文。该扩展列为用户决定，不偷偷放宽 validate_fact。
- 问答构片可能跨多个单元：原文单元 receipt 携带一个 locator；sourceqa_fragment receipt 顶层 unit_id 可保持内部 chunk_id，但必须携带非空 `locators[]`，每项都是上述 snapshot_detail，并额外有 chunk_start/chunk_end，映射片段字符到真实 unit/detail。顶层 chunk 身份不是原始单元身份。引用子区间按实际相交的 locators 逐项回源，连接用换行是系统分隔符，不是某明细原文。每个引用按钮能打开全部实际依据；不能用 chunk_id 当 detail_id，不能把多单元片段都跳到第一条明细。聚合窗口 hash、原文 hash 与实际发送资格仍由现有机制核验。
- register/valid_subset 增加 locator、original_source_url 等服务器字段的等值核对；PDF 保留 original_page_url。_record_ref 按类型校验，**仅 page=None 不构成合格快照引用**。同版本但不同明细、JSON 路径或 hash 也拒绝。原文下载与历史报告允许按现有规则查看作废版本并显示作废；新运行/新引用发布拒绝作废版本。
- HostReceiptRegistry、DocumentDelivery、证据底线及 common_result_exit_service 的资格/封存算法保持；宿主多携带定位元数据，不把 returned 当实际 sent。目录/搜索/清单导航即便有 locator，也不直接发可引用 source_ref。

## 4. 用药、每日展开与治疗映射

只对确认过的 MDA 模板执行确定性映射（按固定规则转换字段，不调用模型猜字段）。字段缺失或正文冲突保留源行，进入 unresolved/needs_review，不能补默认值或丢出覆盖分母。

| 源行 | 对象/维度 | 字段映射与边界 |
|---|---|---|
| LONGTERM_ORDER＋MEDICATION | 每个明细一个长期 order；medication_order | drug_name→name；dose→原始 dose（有明确数值单位才复用现有拆分/规范化）；frequency/route 对应同名字段；order_start_date→start_time，order_end_date→stop_time。日期精度原样保留；只有日期不能补 00:00 来假装精确时刻。drug_type/insurance_code/day_number 留来源元数据，不当药名/执行次数/剂量。 |
| TEMPORARY_ORDER＋MEDICATION | 每个明细一个临时 order | drug_name/dose/frequency/route 同上。execution_date 先作为清单已有的源事件时间 event_time_raw，并保留字段出处；没有医院对“实际执行”语义确认就不填 administration_time/recorded_execution_time，也不凭它补停止时间。MedicationOrder 没有 execution_date 字段，先放来源元数据，不为此扩八维业务字段。 |
| LONGTERM_ORDER＋V_MEDICATION | daily_expansion；不新增 order | 源行及原文完整保留；优先源医嘱键关联，样例无此键时，在同一快照同一医嘱组内按药名、原剂量、途径、频次、起止原值等完整签名唯一匹配。一个或多个字段缺失导致无法唯一确认则留关联缺口；不按名字合并。日历日期用显式字段/已确认的明细 visit_date，day_number 只保留原值。它表示日展开资料，不证明当天真正给药。 |
| TREATMENT（长期/临时） | 治疗医嘱转录；可验证的操作→procedure | treatment_name→name；treatment_type/frequency/源日期→details/来源字段。仅明确操作类型映射，assertion 标记医嘱/计划；缺少完成证明不写“已实施”。非药物在用药覆盖中有 excluded 决定；无法判断是否药物的项进 unresolved。不得把所有治疗都生成 medication_order 或已完成手术。 |
| V_TREATMENT | daily_expansion；不新增治疗医嘱 | 同上关联与歧义规则，保存每日材料，不把每天的展开算成多次治疗或完成次数。 |
| 叙述、病案首页等 | 原文＋已有普通文本事实抽取 | 沿八维字段 schema、规范化/断言保护；history/计划/否定/收费药名保留原角色。不能因含药名就算当前 order。未知词典药名仍保留未收录对象。 |

同源两条内容相同的 MEDICATION 仍是两条原始对象；不能按字段签名去掉其中一条。签名只用于 V_ 关联，跨来源不适用。药物清单已有的同药聚合显示可以保留，但 occurrences 必须完整，逐项检查冻结的对象数量不能按聚合名称偷减。V_ 不是 administration_record；用 sources 元数据和 detail_decisions 表示其展开角色，不改变既有实际执行记录角色语义。

药物覆盖分母分两层：全部源明细有 detail_decision；MEDICATION 对象逐条有 included/excluded/unresolved；V_ 逐条有 attached/ambiguous/orphan/unsupported。叙述原文继续保留非空字符区间的处理决定。治疗与未知类型有明确去向。只有这份快照包含的源行全部交代，才能说“快照内枚举完整”；不能推导医院提供了整个住院周期。样例缺出院资料时说明“未提供”，不能说患者没有出院带药。

输入报告预计：长期基础 MEDICATION 4 条、临时 66 条，共 70 个源医嘱对象；37 条 V_MEDICATION 不增加对象数。治疗基础 5＋25 条、44 条 V_TREATMENT 分别核对；最终数值须实施时从只读源库重新汇总，按病案分别验，不能只验一个总数。V_ 的字段语义仍需医院确认。

## 5. 开发期入口与未来拉取器边界

本期最短入口是**管理员 JSON API＋一个开发 CLI**，不另做导入管理页面：

1. 新增 `POST /api/v1/patient-records/snapshot-imports`，普通认证之外必须当前 active admin；接原始 JSON 载荷和 Idempotency-Key。管理员可选 processing_mode=readable_only/full，默认 readable_only；full 在整理/引用链未就绪时拒绝，真实模型任务还须满足既有材料/端点授权。只开放该种开发期来源，不能由请求指定 owner/fetched_by 或跳过身份确认。返回操作状态/version_id/确认入口；source 元信息的敏感键不回显到通用日志。
2. 新增 `scripts/import_his_sample.py:read_sample/normalize_sample/main`：JSON 文件直接送 API；SQL 样例采用**已恢复到独立样例库的两表**，脚本只做固定 SELECT，在一个 repeatable-read/read-only 事务内取主表与其明细，生成 raw 与规范载荷，然后调用同一 API。脚本无任意 SQL/表名/where 拼接选项，无数据库写权限。不要在应用库执行医院 INSERT，也不要在后台执行上传 SQL。
3. 若只有新的 SQL 文件，管理员先在仓库外检查并恢复到专用样例库；这属于开发数据准备，不是产品 SQL 执行入口。本期已有分析库可直接读，不需重复恢复。CLI 可按序号选择匿名 sample slot，不在命令/输出打印病案键；认证 token 从权限 600 的仓库外文件读，不能进命令行/日志。
4. 归属为本次导入管理员本人，沿决策 L；不增加“管理员替别人导入”的授权功能。将来真实用户拉取才按用户授权与调用身份归属。当前 source_metadata 明确 mode=sample_import，答案持续展示静态样例与截至解释。

未来连接器只负责取全原始返回、证明分页/关联/一致性、转换规范载荷；调用同一个入库服务。HTTP 配置仍复用已有受管连接的鉴权/超时约束，原始响应分页全部冻结；只读 DB 视图需要另获实现授权，管理员声明 SQL/字段/参数，模型不能生成/执行 SQL。失败/中断/分页不完整不得发布新 readable 快照。

未来刷新调用先检查用户的 HIS 拉取 grant，再拉新快照并完成转录；新绑定/新 run 才选择新版。旧会话/run/report 一律不替换。超过 10 分钟只是触发刷新阈值，不是数据完整证明。刷新失败要明确旧版及旧截至时间，并由后续规则决定是否继续；本期返回“静态样例，不支持刷新”，不伪造成功。接口文档、授权和一致性确认前不接通任何医院连接。

## 6. 数据库扩展、迁移与回滚

本期允许新增列/表、放宽 PDF 专属必填约束并补来源条件约束；不删列、不重写旧快照或报告。所有 DDL 同步写 SQLAlchemy metadata 和 `database_pg.py:init_pg_tables` 调用的新 `_ensure_patient_record_snapshot_schema`，使用现有 schema migration advisory lock。不能只改 Table 定义：create_all 不会更新旧列。

| 批次 | DDL 与约束 | 迁移/回滚 |
|---|---|---|
| 1 | encounter_versions 增 source_kind（NOT NULL DEFAULT pdf，pdf/mda_medcase CHECK）、source_metadata_json（JSONB NOT NULL DEFAULT {}）；新增 import 操作表及 actor+幂等键唯一约束，version 外键、状态/触发类型 CHECK；索引 actor/status/time。 | 新列默认使旧 PDF 行无需人工补填；不改现有 owner/序号/版本/合并约束。幂等重试比较 request_hash。原版本创建事务与审计写入采用明确列名。 |
| 1 | units.page_no、fact_sources.page_no DROP NOT NULL；保留 units→pages 复合 FK（PG MATCH SIMPLE，非空页继续检验），新增 units.parse_run_id→document_parse_runs 的独立 FK；新增条件 CHECK：正页且非快照 locator，或 NULL 页且 locator.kind=snapshot_detail、明细/版本/代次/hash/合法区间非空。source locator 在现有 source_json/payload_json，不给这两表加列。 | 各 JSON 条件用 COALESCE(...,false)，不能让缺字段通过 SQL NULL。只有 PDF 正页分支可兼容老行无 kind；快照不能正页伪装。fact_sources 的 generation/occurrence FK 保留；事实 generation 与 unit/version 成员关系仍在 publish 应用校验。SQL CHECK 不跨表假装检查策略。 |
| 1 | units 增 `(parse_run_id,order_index,unit_id)` 读取索引。artifact_paths/source JSON 承载 manifest，不新建第二套全文存储表。 | 新旧库迁移均跑两次；检查 pg_constraint/attnotnull/外键实际存在，NOT VALID 如用于缩短建约束阻塞，必须在开放导入前 VALIDATE。孤儿/不合法旧数据使迁移中止并报告，不自动修历史数据。 |
| 2–4 | 无额外必需 DDL；结构/事实/receipt/运行上下文的 JSON 增来源字段；现有检索存储复用。 | 后续若发现实证需要新列，先说明阻断与成本；不能计划之外顺带改通用 IR/KB 数据协议。 |

**为什么不往 fact_sources 加 kind 列**：当前 `patient_record_facts_storage.py:publish` 用无列名 `INSERT … VALUES`；加列会破坏旧 PDF writer。用原有 payload_json 存 locator，避免迁移期旧写入被列数打断。新写入仍改显式列名，使意图清楚，但不借机大规模 SQL 清理。

回滚以关闭本期导入/快照运行入口、保留已写资产/历史查询和扩展 schema 为主。各批开始前保存旧 PDF 数据/索引摘要，在独立测试库证明回退入口后 PDF 仍工作。已有无页行时**不能 SET NOT NULL 或删除快照表**；不能把患者记录删除来让降级成功。导入第一份快照后，不保证早于第 1 批的旧二进制能处理新来源：应保留已合并的最小存储/来源拒绝适配，再回退后续功能。若确需完全旧版本程序回滚，由部署方先隔离快照入口/worker 并确认历史回放安排，单独审批；无破坏性的 down migration。本计划不执行迁移或部署。

## 7. 四批实施与验收

四批按顺序依赖，可各自独立合并。每批结束留一个真实可用的小闭环；未贯通能力返回明确 not-ready，不能接受请求后“空转成功”。导入/问答对快照的开放以该批就绪条件限制，PDF 走原分支。

### 批 1：原件、身份、单元存储与管理员导入

交付：管理员能导入静态样例，看到进度/身份候选并人工确认就诊；原件和版本被冻结。暂不把快照设为默认 readable，不开放快照问答/skill；PDF 原有入口不变。

| 新增/修改 | 文件:函数 | 本批动作与必要性 |
|---|---|---|
| 新增 | `schemas/patient_record_snapshots.py:SnapshotPayload/SourceLocator` | 第 3 节载荷与类型定位校验；拒绝跨病案/重复明细、保留 raw。 |
| 新增 | `services/patient_record_snapshots.py:normalize_payload/import_snapshot/build_units/build_manifest/read_original/record_import_attempt` | hash/原件、幂等/审计、确定性单元/manifest；原子发布。不得复用会按内容跨版去重的上传路径。 |
| 新增/修改 | `patient_record_snapshots.py:claim/process_snapshot/run_snapshot/dispatch_snapshots`；`backend/app/patient_record_worker.py:PatientRecordWorkerSettings` | queued 待办、租约重试与异步转录接入已有 worker/queue，cron 显式命名，保留既有 max_jobs/timeout；停机可恢复、不新起服务。 |
| 新增/修改 | `patient_records.py:import_snapshot/get_snapshot_import`（新增路由）、`_version_view/list_versions/get_version/download_original/render_page/table_crop/retry_parse_pages/parse_pages/page_content` | 管理员鉴权、来源视图、详情页不算 PDF 页数，原件 JSON 下载保留私有缓存头；PDF 专属 API 快照明确拒绝，避免 fitz 读 JSON 或空页列表假装可读。 |
| 修改 | `core/database_pg.py:上述表/init_pg_tables`；`core/private_file_sources.py:PRIVATE_SOURCE_CHANNELS` | 第 6 节迁移；新增来源通道进入私有排除。 |
| 修改 | `patient_record_access.py:version`；`patient_record_versions.py:versions/processing_view`；`patient_record_run_access.py:bound_run_read_where` | 来源＋通道成对白名单，owner/admin 与报告 SQL 同步。此批快照 readable=false，不能因为有版本就允许运行。 |
| 新增/修改 | `patient_record_identity.py:snapshot_candidates`（新增）、`identity_state`；`patient_records.py:confirm_identity` | 主表候选直接落现有身份任务结果，补 JSON 字段回放；不调用 process_identity 的 PDF collector。人工值 provenance/修订依据保留。 |
| 修改 | `patient_record_processing.py:bound_run/progress` | 区分策略/进度；旧 backfill_missing_parse_runs/process_batch 等 PDF-only 白名单继续保持，不能全替换成包含快照的宽过滤。 |
| 修改 | `library_file_service.py:get_file_or_raise`；`material_blocks/supplements.py:readable_file`；`document_rag_reset_service.py:build_reset_manifest` | 排除通用文件/补充入口，补 KB 重置保护。这里只关来源隔离，不扩补充材料功能。 |
| 新增/修改 | `scripts/import_his_sample.py:read_sample/normalize_sample/main`；`frontend/src/lib/api.ts:版本/导入类型`；`PatientRecordUploadPage/RecordProgress/RecordVersionPanel` | 固定只读样例查询；复用现有确认页，字段来源可看；静态快照显示明细进度/截至解释，不假页 1。 |

数据库：全部 DDL 在这一批，见第 6 节。需要源 JSON 字段定位的身份候选不强制页号；不修改身份优先级或自动追加规则。

新增测试 `test_his_snapshot_contract`（单测）、`test_his_snapshot_import_pg`、`test_his_snapshot_migration_pg`；前端扩 `PatientRecordUploadPage.dom.test.tsx`、`RecordProgress.dom.test.tsx`、`RecordVersionPanel.dom.test.tsx`。offline_manifest 新组“院内快照原件与导入”登记三个 Python 模块。

通过标准：双重编码可复算；重复请求只一版，新键相同内容新一版，同键异内容 409；同源不同 owner 不共享；空病案保留原件但不可运行；错误关联整单拒绝，字段坏 JSON 不丢正文；失败/中断可审计和重试，queued 不依赖 Redis 立即可用，过期租约拒绝晚写，重启不增加版本；未确认身份不可绑定；管理员/owner 正例，其他用户、停用账号、chat_first 与未知来源负例；普通 library/补充/重置路径都受保护。新旧 schema 的两次 migration 及旧 PDF writer 均成功，非法 PDF 页/无归属单元被 PG 拒绝。

### 批 2：目录、原文、搜索与病历中心界面

交付：快照能查阅、全文搜、按文书/明细看原件；完成转录与目录后才设 readable。快照问答与 skill 仍 not-ready，避免只有查阅就开放模型。

| 新增/修改 | 文件:函数 | 动作 |
|---|---|---|
| 新增/修改 | `patient_record_snapshots.py:build_directory/unit_content/detail_original/snapshot_readiness`；`patient_record_structure.py:validate_coverage` | 目录确定性映射；单元/明细覆盖与顺序、原件hash校验；PDF 页范围规则只在 PDF 分支。 |
| 修改 | `patient_record_structure_storage.py:manifest/schedule/pending/load_input/publish/current_row/document_content` | 源类型分支；快照不跑 advance 边界/类型模型；后台 pending 不把快照再当 PDF 整理。复用不可变结构 artifact 与发布校验。 |
| 修改 | `patient_record_reading.py:新增 snapshot_reading_view`；`patient_record_access.py:新增 unit_content/scan_search 快照分支`；`patient_record_search.py:find_matches/completeness` | 如实读/按清单扫描；区分缺明细、不可读、未搜索、确实无命中；未知类型不漏。 |
| 修改 | `patient_records.py:snapshot_detail/unit_content`（新增）、`search_version/read_patient_document/document_directory/parse_progress`；`patient_record_versions.py:versions/selection` | 明细/单元 API；目录/readable 判据/计数；hash 损坏拒绝，空快照不可问答。 |
| 修改/新增 | `frontend/src/lib/api.ts/源类型`；`lib/patient-record-location.ts:locationLabel/locationTarget`（新增） | PDF 与 snapshot 的判别联合类型，页面编号只在 PDF 分支可用；共享位置文字和精确版跳转。 |
| 修改/新增 | `PatientRecordDetailPage`、`PatientRecordUploadPage`；`RecordWorkspace/RecordDirectory/RecordSearch/RecordTranscript/RecordReader/RecordTableViewer`；`RecordSnapshotReader.tsx`（新增） | 快照默认文本，按文书/明细导航；原件显示冻结正文/raw JSON，字符高亮；HIS 不请求 pages/PNG/crop，不走 PDF 失败回退。页图键盘/旋转只归 PDF。 |

数据库：无新 DDL。新增 `test_his_snapshot_reading`、`test_his_snapshot_reading_pg`；前端扩 Workspace/Reader/Transcript/DetailPage 的 DOM 测试，新增 `RecordSnapshotReader.dom.test.tsx`、`RecordSearch.dom.test.tsx`。offline_manifest 登记“院内快照查阅与扫描”。DOM 是模拟接口的组件行为测试，不等于浏览器真实联调。

通过标准：源报告的 200 条都在 manifest 中，长文分段拼接严格等于原文；每条只归属一个目录位置；同日多份病程不合并；未知/空正文有去向。搜索目标放在第一、中间、最后明细及后续分页，全部命中；漏一单元/坏 hash→partial/拒绝，不返回 complete。空源、空关键词结果不混淆。按原文/JSON 看原件时定位不跳最新版；前端 Unicode 区间正确，快照请求里零 PNG/页 API，PDF 页图/筛选/重试不变。

### 批 3：事实整理、用药对象与覆盖合同

交付：药物和治疗确定性映射，叙述走既有工作项抽取；可以看八维事实与完整药物来源/缺口。仍不提前开放未贯通引用的问答/检查。

| 新增/修改 | 文件:函数 | 动作 |
|---|---|---|
| 新增 | `services/patient_record_his_mapping.py:map_fields/map_order/map_treatment/attach_daily_rows` | 第 4 节规则、字段原文 span、V_ 唯一关联、坏字段决策。映射版本进事实 input_hash。 |
| 修改 | `patient_record_fact_schema.py:FactCandidate/SourceFragment`；`patient_record_facts.py:build_work/advance/validate_fact/coverage` | 允许经过 locator 验证的无页源；结构化映射不调用抽取模型；叙述普通文本工作项保留断言/摘录/规范化校验。不改八维分类。 |
| 修改 | `patient_record_fact_assembly.py:adjacent/chains/repair_splits` 的来源条件 | 快照的明细边界是硬边界，不能把 page=None 的不同明细拼成一个字段/同药成组；PDF 现有版面规则原样。 |
| 修改 | `patient_record_facts_storage.py:manifest/load_input/schedule/pending/process_step/publish/list_facts` | 从快照单元构相同 generation，发布及 current 原子切换；source JSON 存定位，显式 INSERT 列表；排序按冻结 order_index，不靠 NULL 页/明细字符串字典序。所有自动/人工入口核对版本 processing_mode；readable_only 不因后台扫描被自动升级到 full/触发叙述模型。 |
| 修改 | `patient_record_medication_projection.py:project_complete_medications` | 按来源选择新 HIS 投影，PDF order_rows_from_transcription 保留；所有源对象/V_/治疗/叙述有决定。 |
| 修改 | `patient_record_medication_contract.py:MedicationScope/validate_medication_list`；`patient_record_medication_service.py:load_medication_snapshot/_coverage/compute_medication_list` | scope 新增 source_kind/manifest_ref/expected_detail_count，PDF expected_page_count>=1 条件保持，HIS page_count=null。保留只读 repeatable-read 与固定代次，覆盖按明细/区间，sources 类型核验。新快照格式分支，旧 schema/历史消费不升级。 |
| 修改 | `patient_record_medication_tool.py:load_list/navigation/slim_list/bounded_list` | 导航传 unit/locator，不造页；清单身份固定 generation。按源对象显示而不混入每天展开，分页带缺口。 |
| 修改 | `frontend/src/lib/api.ts:PatientRecordFactSource`；`RecordFacts/RecordProgress` | 字段来源显示文书/日期/明细，缺口与质量可看；计数不表示医院业务完整。 |

数据库：无新 DDL。新增 `test_his_snapshot_facts`、`test_his_snapshot_medications`、`test_his_snapshot_facts_pg`；扩现有 medication_service/tool、facts_storage 和 RecordFacts DOM。offline_manifest 登记“院内快照字段与用药覆盖”。

通过标准：样例重新汇总的 MEDICATION 基础对象一一保留，V_ 不增加基础对象数；两条相同 MEDICATION 不被误删。V_ 有唯一、多义、孤儿三种负例；逐项有去向。剂量/途径/频次/日期回到各自字段 span；空值、正文冲突、错误 JSON、同值多处不被猜补。治疗不冒充药物/已完成操作；叙述药名仍是叙述角色。JSON-only 明确待核对、不获引用资格；未知药名不丢。重生成不改旧 frozen generation；用药读取仍只读 repeatable-read。结构化映射分支模型调用次数=0，叙述离线测试只用模型替身；readable_only 连续后台扫描后仍零模型/向量请求。

### 批 4：问答、实际交付、引用与已有逐项检查闭环

交付：两条当前问答路径和现有逐项检查从快照读到原文并按类型引用；完成离线闭环后才开放相应入口。使用已有发布 skill，不在本期创建/改造 skill 包。

| 新增/修改 | 文件:函数 | 动作 |
|---|---|---|
| 修改 | `patient_record_chat.py:bind/page_manifest/start_context/binding_view`；`patient_record_run_context.py:authorized_version/bind_run/start_run_context/revalidate/SNAPSHOT_KEYS/context_view` | 共用来源可读校验、来源清单身份；HIS 上下文冻结截至解释、原件/manifest。旧 PDF 上下文算法/字段兼容，重导入不跟随 latest/current。 |
| 修改 | `patient_record_tools.py:四个 _patient_record_*`；`patient_record_qa_contract.py:ToolInput`；`tool_runtime/patient_record_tool_catalog.py:工具 schema/说明`；`BoundRecordReader.directory/selection/read` | unit/文书/续读选取，不靠页遍历；目录无引用资格；read 成功且实际交付才可引用。保持现有数量/字节上限与 run-local cursor，跨 run cursor 拒绝。 |
| 修改 | `patient_record_qa_evidence.py:register/valid_subset`；`patient_record_result_contract.py:_record_ref/render_report` | PDF/HIS 定位核验、服务器回放链接、窗口内摘录；旧原页链接兼容。补第 3.4 节字段等值比较。 |
| 修改 | `patient_record_sourceqa_chunks.py:fragments/directory_identity`；`patient_record_sourceqa_index.py:projection/index_context/build_index/hydrate`；`patient_record_sourceqa_jobs.py:schedule_version/pending/process_index` | 按单元构片与回源、快照独立 projection、源清单分母与 owner/ACL；未全部写成索引不给 ready 指针，索引失败不报无命中。readable_only 的自动/人工索引入口均拒绝外部任务，full 仍检查既有端点授权；复用 FTS/Qdrant，禁止医院 embedding。 |
| 修改 | `patient_record_sourceqa_reading.py:read/retrieve/revalidate`；`patient_record_sourceqa_service.py:public_result` | 同文书邻接按 unit 顺序，页提问只针对 PDF；片段到多个原明细映射可回放，结果包含截至解释，仍用原文 Source QA 合同。 |
| 修改 | `patient_record_qa_service.py:QAService.document_context/read_document_neighbors/annotate_repeats/result`；`patient_record_qa_presentation.py:位置判断/展示` | 默认 six_step 的补读/位置文案适配；不能只改可选 Source QA 然后依赖切默认。预算、模型与发布判据保持。 |
| 修改 | `material_blocks/assembly.py:assemble/Preparation.original`；`material_blocks/skill_input.py:RecordSkillInput.dispatch/_object_delivered`；`material_blocks/record_index.py`、`registry.py:原文块定位 schema` | 默认材料、追加原文、对象交付按 locator；快照文书展开 unit_ids；不再漏无页原文。固定对象台账、预算截断显式缺口、引用和实际 sent 仍沿原机制。 |
| 修改 | `check_items_contract.py:render/reason_object_claims/object_basis_present` | 定位文字及固定对象来源键兼容；不能只用 (None,unit) 跨版匹配。resolve_item_basis 的已交付/同run要求保持。 |
| 修改 | `PatientRecordAnswer/PatientRecordChat/PatientRecordReport/CheckItemsReport`；`frontend/src/lib/patient-record-chat.ts`；共享 location 工具 | 快照答案显示截至解释，按钮打开精确版明细；两种报告共用位置文字；保留旧 PDF/表格/补充材料报告分支。 |
| 新增 | `scripts/acceptance/his_source_acceptance.py:verify_snapshot/verify_medications/verify_replay/main` | 小型本机样例核对脚本，仅比较这份快照与私有原件、返回数量/错误码；不造大规模评测框架，默认不发模型请求。真实 QA/skill 结果只读取明确提供的运行，不默认创建。 |

数据库：无新 DDL。新增 `test_his_snapshot_runtime`、`test_his_snapshot_runtime_pg`；扩 bound_record_reader、bound_document_delivery、check_items_basis_identity、patient_record_result_contract、sourceqa_isolation/auto_index、record_skill_input 测试。前端扩 Answer/Chat、PatientRecordRun、PatientRecordReport.items DOM，新增 CheckItemsReport 定位 DOM。offline_manifest 登记“院内快照绑定与引用闭环”。

通过标准：单元/文书长文续读最终覆盖完整、预算截断明确；没读/只 prepare/只 returned、窗口外、跨版/跨parse/run/user、撤权、账号停用、作废、改 hash、伪链接引用全部拒绝；已实际发送的合法区间被接受。两个问答引擎均能发布带可回放明细引用的离线替身结果；默认材料含所选药物的实际原文，不是只有字段。对象清单分页与逐项台账应查数一致，每对象有判定或明确缺口，假造定位不通过。报告规范依据按原底线校验，不因“有病历原文”放宽。新导入后旧问答、旧 run/report 仍定位旧版；PDF 旧页图/引用不变。

## 8. 验收命令与证据记录

以下均为**将来的实施验收命令**。新增脚本/模块本轮尚不存在；开发者须按此落地后运行。`PYTHON_BIN` 指实际安装依赖的本地解释器；本 worktree 没有 .venv 时显式指定，不用启动服务去补环境。PG 测试连接新建的独立 `*_test` 库，测试夹具会建表/清理，**禁止指向含患者的 mda_sample_20261008_test 或应用库**。

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/his_source_adapter_acceptance_test'
export PYTHON_BIN='/absolute/path/to/backend/.venv/bin/python'
export PYTHONPATH="$PWD/backend:$PWD"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/his-source-plan-pycache

# 批 1
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_contract tests.unit.test_his_snapshot_import_pg tests.unit.test_his_snapshot_migration_pg tests.unit.test_patient_record_api tests.unit.test_patient_record_identity tests.unit.test_patient_record_identity_fixb -v
# 批 2
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_reading tests.unit.test_his_snapshot_reading_pg tests.unit.test_patient_record_processing tests.unit.test_patient_record_reading tests.unit.test_patient_record_structure_storage tests.unit.test_patient_record_search_table -v
# 批 3
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_facts tests.unit.test_his_snapshot_medications tests.unit.test_his_snapshot_facts_pg tests.unit.test_patient_record_facts_storage tests.unit.test_patient_record_facts_revalidate tests.unit.test_patient_record_medication_projection tests.unit.test_patient_record_medication_service tests.unit.test_patient_record_medication_tool -v
# 批 4
"$PYTHON_BIN" -m unittest tests.unit.test_his_snapshot_runtime tests.unit.test_his_snapshot_runtime_pg tests.unit.test_bound_record_reader tests.unit.test_bound_document_delivery tests.unit.test_check_items_basis_identity tests.unit.test_check_items_contract tests.unit.test_patient_record_result_contract tests.unit.test_patient_record_historical_report tests.unit.test_patient_record_sourceqa_isolation tests.unit.test_patient_record_sourceqa_auto_index tests.unit.test_record_skill_input -v

# 四批最终：跑更新后的完整 offline_manifest；该脚本拒绝 skipped
bash scripts/acceptance/run_platform_acceptance.sh
```

前端每批在 `frontend` 执行 `npm run test:patient-records`；新快照 DOM 必须加入这个现有 script（含新 SnapshotReader、Search、CheckItemsReport，以及现有 Answer/报告定位测试，不能只写文件忘了执行）。类型检查用 `npx --no-install tsc --noEmit`。每批通过标准：命令退出 0，失败/错误/跳过均 0；不出现非预期模型/网络请求；必须注明执行用例数、库隔离及每个命令结果，不能把合成数据测试称为真实临床验收。offline_manifest 只登记 Python 模块；前端另列命令与结果，不能把 TS 路径塞进 unittest loader。

结构化药物/治疗及转录测试在模型函数上加“被调用就失败”的替身；叙述、问答与检查只用预设输出替身；embedding/Qdrant/rerank 外部调用替身覆盖成功/失败，不连运行中 6333/6379。真正 PG 写入/约束/并发用真实测试库，不用 Mock SQL 证明迁移成功。

### 原始样例与有限真实联调（需实施阶段单独授权）

CLI 参数为新增合同，实施时写 `--help` 并严格区分只读核对/导入/读取既有运行三种动作。readable-only 不启动叙述模型或向量模型任务；verify-data 对转录和确定性字段/对象规则作只读复算，不伪称已有完整事实 generation。真实问答/skill 前，单独获授权后对一个匿名 sample slot 用 full 模式形成新版本、完成事实/索引并重新确认绑定，更新仓库外 imports-file；不能把此步省略后拿不可分析的旧版跑 skill。

```bash
# 只读核对已有样例库：只输出数量、类型、字段结构，不输出身份/正文
"$PYTHON_BIN" scripts/import_his_sample.py --inspect-only --sample-dsn-file /private/path/source-dsn.txt

# 管理员导入：应用目标必须是单独验收环境；本期可先只做可查阅
"$PYTHON_BIN" scripts/import_his_sample.py --sample-dsn-file /private/path/source-dsn.txt --all-sample-slots --api-base http://127.0.0.1:8000 --token-file /private/path/admin-token.txt --mode readable-only --result-file /private/path/import-result.json

# 逐字核对导入/转录/用药；运行输出只给数量与闭集错误码
"$PYTHON_BIN" scripts/acceptance/his_source_acceptance.py --imports-file /private/path/import-result.json --api-base http://127.0.0.1:8000 --token-file /private/path/admin-token.txt --verify-data --output-dir /private/path/his-source-check

# 经授权在应用里跑问答与一个已有逐项检查后，只读核验指定运行
"$PYTHON_BIN" scripts/acceptance/his_source_acceptance.py --imports-file /private/path/import-result.json --run-selection-file /private/path/selected-runs.json --api-base http://127.0.0.1:8000 --token-file /private/path/admin-token.txt --verify-runs --output-dir /private/path/his-source-check
```

上述 /private/path 是仓库外受控目录占位符；原始材料、token、来源 DSN、平台版本/运行键清单均保存在那里，报告只记匿名样本序号与汇总，不能把它们作为 git 附件。现成 8000 如果是生产/用户工作环境不得直接照抄导入命令，先配置授权验收目标；本计划不启动/切换环境。

原始样例核对 8 个主表、3 个非空病案全部 200 明细及 5 个空病案；不能只挑某个非空病案验。核对医嘱对象与 V_ 按病案分别统计，正文/字段逐字相等，empty/unknown/失败清单明示。样例子集不能证明整份住院材料齐全。

真实模型验收范围限于：一条有明确答案的用药事实问答、一条未知/缺资料问题、一个现有逐项用药检查 skill，对一个适合的非空样例；必要的来源/索引联调沿已有授权端点。通过需实际完成发布、引用回放、对象覆盖与历史冻结；HTTP 200、工具 complete 或生成了 completion receipt（完成凭据）本身不足以证明答案成功。缺规范依据/缺材料时按现有规则给缺口/不足，不能为过验收改模型或降低底线。临床合理性仍由院内药师确认；本期不保证样例支持某个特定 PPI 问题，也不创建专用 skill。

## 9. 旧 PDF 不变的保障

生产代码实施前在同一基线跑下面范围，实施后跑同样范围；只比较离线/原始材料可证事实，不把本期来源接入当作旧 PDF 性能或临床质量提升。旧 snapshot/receipt 的 hash 算法、索引前缀与 report JSON 不回填。

| 必过范围 | 已有测试/真实材料 | 通过标准 |
|---|---|---|
| PDF 上传、身份候选、确认/人工追加、版本/权限/作废恢复 | `test_patient_record_api/identity/identity_fixb/m5a/attached_runs/historical_report` | 非 PDF 旧入口仍 422；旧 PDF writer 约束正常；不同 owner 不可合并；同号无日期不自动追加；历史报告精确版仍可看。 |
| PDF 解析与转录 | `test_patient_record_pages/processing/reading/structure/structure_storage/search_table/scan_hint/inline_images` | 页号>0、原页映射/坐标、高亮、页图及 OCR/手写提示保持；无来源错认。 |
| 八维整理与用药 | `test_patient_record_facts/facts_storage/facts_revalidate/facts_coverage`；medication_projection/service/tool | 页来源字段仍严格核验；PDF 表格组关系/分区/不漏对象规则不变；HIS 无页不让 PDF 非法页通过。 |
| Chat/run/索引/实际交付与报告 | `test_patient_record_p2m1_pg/p2m2_pg/run_context/result_contract/sourceqa_isolation/sourceqa_auto_index`；bound_record_reader/bound_document_delivery/check_items_basis_identity/record_skill_input | 默认 six_step 与可选 Source QA 的 PDF 输出不变；旧冻结上下文/索引可继续；未发送/撤权仍拒；两种报告与补充材料/表格位置仍正确。 |
| 前端页体验 | 现有 `npm run test:patient-records` 加入 Answer/报告 DOM；PatientRecordDetailPage/Reader/TableViewer/Transcript/Workspace 的已有 DOM | 默认页对照、页导航、看原页、表格裁剪退路、引用精确跳转和历史版本切换无回归。 |
| 真实电子 PDF | 使用既有私有样本 1 的原件、捕获转录/事实/报告及 hash，匿名登记；通过新验收脚本 `--pdf-selection-file /private/path/pdf-selection.json --verify-pdf-replay` | 至少一份原页 PNG 渲染 hash、目录/转录与抽样字段/药物对象数、正反引用资格一致；历史报告引用打开同版原页。无新增模型/OCR请求的捕获回放不能宣称新模型准确率。 |
| 扫描 PDF 辅助回归 | 原私有样本 2 或 3 的原件及捕获 OCR，复用 `patient_record_pages.ReplayOCR` | 页数/选源/页图/风险提示保持，尤其手写及失败页仍提示；不把扫描指标升为本期电子版质量门槛。 |

上述旧回归模块补入 offline_manifest 对应组；最终完整运行覆盖。真实 PDF 原件由已有受控本机位置读取，脚本接配置文件且只输出匿名样本/汇总/hash；不在新计划、脚本默认参数或报告写患者文件名。旧 `evidence/m2a/replay_samples.py` 有硬编码私有样本位置且会写证据文件，本期不要直接运行它去重写已存证据；只复用捕获回放能力。真实材料缺失则标该项未验，不能声称“旧 PDF 全部行为不变”；这阻止最终接入放行，但不阻止已验过的前序小批合并。

## 10. 风险、医院确认与用户决定

| 风险/待确认 | 本期安全处理 | 何时成为阻断 |
|---|---|---|
| 病案号是否每次住院不同，主表 visit_date 是否入院日，缺就诊号/次数 | 不把来源键当临床身份；人工确认/手工指定；日期未确认不自动映射入院日期 | 自动匹配/真实重复拉取追加前必须医院确认，不是“不阻塞所有开发”。 |
| V_ 真的是每日展开吗，有无原医嘱键、日期和停嘱/作废语义 | 按样例模板试映射，唯一关联；每日资料不当执行，歧义保留 | 要宣称某天在用、实际执行、当前有效医嘱前医院确认；缺答案不扩大推断。 |
| execution_date 语义、dose 单位/单次或每日剂量、频次/治疗类型编码 | 原值保留＋字段来源；不补实际给药/完成状态；计算只用已明确的数值和精度 | 相关临床判定/算术需要的字段不明确时给缺口；不能靠模型猜。 |
| data_json 与正文冲突、模板版本变化、JSON-only 字段 | 转录保留、映射 needs_review/unsupported；不静默选一方 | 不能确定字段权威或支撑临床值时，该对象不得出肯定结论。 |
| data_source 类别不能证明文书实例 | 明确类别目录、病程每行一份，不跨行借上下文 | 需要同份报告的跨行事实时，等待医院实例键/日期定义。 |
| 5 个空病案与 200 行是否截取 | 空病案原件保存，不可问答；非空样例也标 sample_subset | 生产声称全量接入/全住院完整前必须确认同步/截取原因。 |
| 本样例没有检验/检查/出院/独立诊断信息 | 不实现专门映射，未知类型照存照读；缺资料明确 | 相关 skill 本身需要这些资料则运行给不足；不能以本样例宣布全部药学点评可临床使用。 |
| 源读取的一致性、分页最大量、真实业务截至/删除事件 | 静态样例标未知/子集；单事务只读；future connector 必须证明完整性 | 接真实医院接口前确认 HTTP/DB 规范、鉴权、字段白名单、超时/分页与删改语义。 |
| 派生文件/DB 写入中断、worker 误接 PDF、索引半写 | manifest/hash/readiness 原子发布；来源分支；不开放半成品；恢复仅重试同一操作 | 不能恢复或原件不可回放则不可绑定/发布。 |
| 患者材料及模型端点授权 | 实施/证据只用仓库外私有材料；真实试跑沿现有授权，无新增外传或全局模型政策变化 | 未获数据/端点授权不得跑真实模型验收；离线测试继续可做。 |

**需用户决定（不擅自扩大）**：

1. 同意本期交付是“静态样例适配”，真实拉取/刷新留到接口文档后吗？骨架已经这样缩期，本计划据此落地，但它不是决策 I 的完整实时 HIS 交付。若要本期同时实现 10 分钟刷新、真实 HTTP/DB connector 与拉取 grant，需单独确认范围与验收成本，不能靠空适配口冒充完成。
2. 若医院最终只提供 JSON 字段而无正文依据，是否增加 JSON-only 的可交付/可引用表示？当前样例不需要；本期明确 unsupported。增加会涉及新的表示资格与字段摘录测试，须另批批准。
3. 若要管理员导入归别的用户、跨来源自动合并/去重、批量同步或特定 PPI skill 改造，属于本期之外；不默认加入。必要的 skill 包变更须另按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 查询实时能力并确认接线方案。

以上待决定不阻止审阅这份计划，也不授权实施。先关闭源码里已证实的无页阻断；没有独立样例/医院语义支持的能力不承诺。每批达到自己的通过标准就停，不顺带扩平台改造。

## 11. 用户决定（2026-10-08 晚，覆盖本计划中与之冲突的入口设计）

1. **数据来源**：`mda_medcase_info` / `mda_medcase_data` 两张表由同事的接口程序从医院拉取后写入。我方**不对接医院接口**，只从这两张表读取并转换进病历中心。**这两张表由我方在本系统数据库中按《表结构说明》原样创建**（表名、字段名、类型一致；`embedding` 列按本机是否装有 pgvector 决定用 vector 或省略并在报告中写明，供同事写入时对齐）；同事随后往表里写数据。
2. **入口采用方式 A**：病历中心增加"院内病案"列表（读 `mda_medcase_info`，可按病案号、就诊日期筛选，显示明细条数），用户选中一条点"读入"→ 固定只读查询该主表行及其明细（同一 repeatable-read 只读事务）→ 规范快照载荷 → 第 3 节原件/版本/转录。原第 5 节"管理员 JSON 导入 API + 读外部样例库 CLI"改为：**服务端直接读本库两表**；保留一个开发用脚本只负责把样例 SQL 灌入这两张表（样例数据不进仓库）。不做定时自动同步（方式 B 以后再说）。
3. **版本复用**：读入时若规范载荷（原始行内容）hash 与该来源记录最近一次读入版本一致，**直接返回原版本**，不新建；有变化才新建版本。覆盖第 3.2 节"新的幂等键即便内容相同也形成新版本"。
4. **权限**：能上传病历的用户即可浏览列表并读入；读入人为该版本 owner（决策 L）；列表本身只显示读入所需的最少字段（病案号、就诊类型/日期、明细条数、最近读入时间），不在列表展示明细正文。
5. **截至时间**：显示"读取时间"（我方从两表读出的时间）；两表若无可信业务截至字段，不显示"数据截至现在"。
6. **运行前刷新**（超过 10 分钟重新读入）放到第 4 批之后作为小改动，不在第 1 批实现。
7. 其余（不做跨来源去重/合并、不代他人读入、JSON-only 字段不作引用）维持第 10 节结论。
