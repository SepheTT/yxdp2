# 知识库离线迁移包：本机演练

本轮工具已经实现，但**不能宣布院内可直接导入**：用院内 `e278dcc24` 原代码新建的真实空库，与本机长期运行的源库存在 **43 处实际列类型差异**，预检按要求 STOP。没有改变这个院内模拟库的结构来绕过门禁；另建源结构对照库，使用院内旧代码验证数据通路。本轮未接触中间机、验证机，未调用模型，未重启服务，未提交 Git。

需要 Claude 下一步先读取真实院内库结构，再决定是否确有这些差异；如果存在，仍须停下。另须确认资料的院内可见范围：本包保留 44 份 user、23 份 system 的原 ACL，不迁账号，也不擅自把私有资料改成公共资料。

## 范围与现场

- 开发：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-kbpackage`，`feat/kb-offline-package`，源代码提交 `19b5d913f`；未 commit。
- 院内代码：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hospital-base`，detached `e278dcc24`，只读使用；所有目标命令显式用该目录的 `backend` 作为 `PYTHONPATH`。软链 venv 的 `.pth` 会默认引入主 checkout，因此不能省略 `PYTHONPATH`。
- 只读源：本机业务库 `pharmacy_review`、平台配置中的正式 Qdrant 集合；导出连接明确 `REPEATABLE READ READ ONLY`、时区 UTC。Qdrant 源仅 GET、scroll、retrieve，没有 ensure/create/upsert/delete。
- 真正的院内原结构模拟库：`kbpkg_hospital_test`，由旧代码 `init_pg_tables()` 创建；集合 `kbpkg_test_hospital`。预检 STOP，未导入。
- 兼容对照靶：`kbpkg_compatible_test`，只复制源 schema，不复制源账号、配置或其他业务数据；集合 `kbpkg_test_compatible`。读取程序仍是旧代码，**这不证明原院内 schema 兼容**。
- 目标模拟挂载：`/private/tmp/kbpkg-rehearsal/hospital/data/yxdp2/storage`；IR、结构标注、检索投影分别在相邻 `app-storage/document-ir`、`app-storage/document-structure-annotations`、`app-storage/document-retrieval-projections`。原结构靶与兼容对照靶共用这套模拟路径，实际写入只发生于对照演练；目录不变性用导入前后文件清单单独核对。
- 目标预放 3 份独立资料及原件，解析状态为 failed（不是伪造已完成识别的健康资料）。第二轮全量导入前另放 2 个独立既有向量点，ID 42、43，scope 为 `test_fixture`；与资料解析无关，用于证明回退不删原有向量。

## 复用与最小改动

工具：`scripts/ops/kb_package.py`。原 `scripts/active_kb_snapshot.py` 增加共享当前生效三元组选行函数及递归路径改写函数，原接口保留；原复制接口也用共享三元组校验。新工具不复制原脚本把 owner 改 default、visibility 改 user、目录清空的测试隔离行为。

包只迁当前生效检索版本，另保留正式卡必需的历史证明元数据：源 44 张正式卡都采用没有 `source_file_id` 的旧 snapshot，旧 `document_file_identity_service.file_matches` 会追到历史 parse/projection 验证原件及哈希。因此多带 34 个历史 parse、44 个历史 projection 和 annotation，保留对应不可变产物；不带其旧切片和旧向量。否则 44 张卡会失去确认状态，13 张合格 label 会受影响。这个最小依赖闭包由 Claude 在第 2 轮审核时确认合理，第一轮当时未经主会话确认；卡 JSON、identity hash、embedding identity 均未改写。

仅断开不应在院内继续执行的源任务关系：`kb_documents.current_ingest_request_id/active_job_id`、`document_parse_runs.origin_ingest_request_id/distillation_run_id/document_id` 置空；`latest_parse_run_id` 固定为已选中的 active parse。这些规则在 manifest 中可查，业务内容、权限、资料生命周期及卡事件不改。

## 表清单

以下为全量 67 个当前三元组的包内行数。历史证明只扩 parse/annotation/projection，成员、切片、图谱按当前三元组过滤。每表完整列名、`format_type`、nullable/default/generated、主键、SHA256 见包 manifest。

| 表 | 行数 | 带入理由 |
| --- | ---: | --- |
| library_folders | 0 | 所选资料所用目录及祖先闭包；本机 67 份资料 folder_id 均为空，不复制不相关/空目录。父子目录另用测试库覆盖。 |
| files | 67 | 原件定位、SHA、资料库列表、ACL、生命周期。 |
| documents | 67 | 中立资料身份，严格 owner_kind=knowledge，不含 encounter。 |
| kb_documents | 67 | 生效指针、资料库字段、原 ACL、正式/草稿资料信息卡及确认状态。 |
| document_parse_runs | 101 | 当前 67 + 卡证明历史 34；识别结果及 IR 定位。 |
| document_structure_repairs | 0 | 所选 parse 的 structure_repair_id 必需闭包；递归保留 base parse。其他历史修复不带。 |
| document_parse_pages | 1191 | 当前识别页状态与原文/正文读取。 |
| document_content_units | 0 | 当前完整正文单元；不能因本机为空省略支持。 |
| document_structure_annotations | 111 | 当前与卡证明历史标注；保留不可变 generation 及伴随 manifest。 |
| document_structure_nodes | 5909 | 章节目录、结构导航与按节阅读。 |
| document_retrieval_projections | 111 | 当前 67 + 卡证明历史 44，identity/hash 保持自洽。 |
| document_blocks | 18579 | 当前原文结构块。 |
| document_tables | 525 | 当前表格结构及图片定位。 |
| document_table_cells | 17383 | 当前表格单元格内容。 |
| document_figures | 114 | 当前图片/图示产物与元信息。 |
| document_figure_nodes | 23 | 当前结构图节点。 |
| document_figure_edges | 18 | 当前结构图边。 |
| document_figure_structure_reviews | 0 | 图示阅读/QA 资格可能读取的人工结构审查。 |
| document_coverage_units | 41975 | 当前识别覆盖与定位。 |
| kb_chunks | 23670 | 当前全部投影切片，包含不进入检索索引的片段。 |
| retrieval_chunks | 21857 | 当前 KB 的实际全文/语义检索条目；scope 必须 kb，case_id 必须为空。 |
| trigraph_entities | 17330 | LinearRAG 实际当前 doc/parse/projection 集合；不带旧图谱。 |
| trigraph_edges | 98901 | 同上，保留实际读取的当前边。 |
| kb_document_identity_events | 518 | 卡确认后的事件尾与 revision 连续性，旧 label 判定会读取。 |
| text_supplement_drafts | 0 | 本资料正文补录草稿；测试库另造 1 行覆盖。 |
| text_supplement_events | 0 | 同资料补录事件；测试库另造 1 行覆盖。 |
| text_supplement_page_images | 0 | 同资料补录页图，图像在 png_base64 中；测试库另造 1 行覆盖。 |

不带：

- `document_ingest_requests`、上传请求/后台任务：不是内容阅读依赖，queued/running 请求会在院内启动时重投。对应临时指针按上文断开。
- `distilled_documents`、蒸馏版本/事件/结果、`knowledge_item_collections`、`knowledge_items`、`document_projection_assets`：蒸馏工作台/派生资产生命周期，不是本轮 canonical KB 当前资料、原文、检索或卡读取依赖。parse 的旧蒸馏所有权已断开；本机 projection_assets 为 0。若部署采用其他派生检索 tier，本工具不把它假装成当前三元组导出。
- `document_semantic_search_unit_members`：数据库里的旧遗留表，新旧两套 backend 源码均无读者；不因表仍存在就复制它。
- 病历、encounter、case、运行、聊天、用户、部门、技能、绑定、模型注册/密钥、system_settings 全不带。`label_catalog` 没有独立缓存表，读取 `kb_documents` 卡、文件身份、历史证明及 identity events。源无药品规格偏好配置，不复制全局 system_settings。
- 无 active 三元组的 6 份失败/未生效资料、旧 chunks、旧 vectors、旧图谱不在此包。本机所有目录 15 个不等于所选 KB 关联目录 0 个；中间机同样只带关联及祖先闭包，不携带不明归属的空目录。

## 包与安全行为

目录格式 `kb-offline-package/v1`：`manifest.json`、每表 `tables/<table>.jsonl`、`points.jsonl`、按 SHA256 去重的 `blobs/<sha256>`。大表由 PostgreSQL COPY 流式读出 JSONL，导入 COPY 到无约束临时 staging，正式插入仍保留目标全部约束。内存仅保留有限批次、资料范围及约 41 万点的身份集合，不加载全部向量。

Qdrant 点必须和包内 retrieval_chunks 形成完全一致的一对一集合：chunk_id 必须非空，点 ID 必须为 `int(sha1(chunk_id)[:15],16)`，doc/parse/projection 精确匹配，重复、孤立、漏点均 STOP。包预检也重新检查集合自洽，不能只靠总数相等。

文件保留原件、IR 的完整 generation、annotation/projection 的完整不可变 generation（包括各自命名 manifest）、数据库引用到的其他产物。产物字节保持原样，只有 DB 文本/JSON 中的路径按源前缀→目标配置根改写。目标根由平台 settings/repository_root 读取，没有目标路径命令行开关。资料原件遵循平台 storage_key 优先、stored_path 兜底规则。所有导入文本/JSON 列扫描源根残留。

预检不建临时表、不试写目标目录：验证包 SHA、实际 PG 类型及主键内容、同 SHA 重复资料提示、点内容冲突、Qdrant size/distance、目录访问权限与文件所需空间。目标多出 nullable/default/generated 列放行；缺列仅允许 `library_folders.lifecycle_status='active'`、`lifecycle_history_json='[]'` 且整包该列全默认（0 行也成立）。任何其他缺列/类型不同均 STOP。预检同时提示源私有资料在目标找不到 owner 的数量。

导入先独占发布文件，再一个数据库事务插入，最后分批 upsert 新点；已有同主键/点同内容跳过，不同则停。回执逐表/逐点使用 JSONL sidecar，避免百万主键回执每批向量反复全量重写；回执先持久化再 commit/upsert。全程 session advisory lock 串行化同库的包操作，覆盖 DB commit 之后的向量与文件阶段。

回执绑定不含密码的目标指纹（DB 地址/库名、Qdrant endpoint/collection 的摘要）及根目录。回退校验实际目标全列行哈希、点哈希、文件 SHA 与本次创建 inode/device，按逆依赖删本次对象；默认 dry-run。正文补录 append-only trigger 与 KB identity cleanup trigger 仅在同一个回退事务内针对具名 trigger 暂停/恢复，所有 FK 一直开启；预检要求具备必要 owner 权限。不能把 BEFORE DELETE 的补录保护误当成已验证可回退。

新旧配置在 JWT_SECRET 缺失/空值时会生成密钥文件；工具只在自身进程设置一个不参与认证的非秘密占位，避免这个配置读取副作用。源 STORAGE_ROOT 不存在则 STOP，避免文件 resolver 错配置时 mkdir。DSN/API key 不进命令、包、回执或异常输出。

数据库、Qdrant、文件无法跨系统原子提交；本轮验证正常导入、幂等、正常/故障后回退。未验证断电/磁盘损坏/容器中途消失的全面恢复，不宣称跨系统事务。操作应在停止资料变更的维护窗口内进行，不能让其他程序并发改同一批资料/文件/点。

## 本机证据与结果

证据都在 `/private/tmp/kbpkg-rehearsal`，不含 DSN、API key、患者身份。

- 小样 4 份，含正式卡、表格/图片：先完成 export/preflight/import/verify/重复 import/rollback；3391 点、41071 行。小样验证后才全量。
- 第一轮全量捕获了真实缺陷：只复制名为 manifest.json 的伴随文件，漏了实际 `structure_annotation_manifest.json`/`retrieval_projection_manifest.json`。独立旧代码 loader 报错；修成完整复制 generation，再在预检中强制要求这些必需文件。失败证据 `independent-acceptance/first-target-readback-failure.json` 保留，第一轮不能算产品读取通过。
- 最终全量包：`full-package-v2`；67 当前三元组，101 parse、111 projection、248517 行、21857 点、1296 文件引用；包未压缩约 1.376 GB（约 1.281 GiB），原件/产物逻辑大小 685322275 字节，blobs 去重后 675438769 字节，表 JSONL 363008465 字节，点 JSONL 336775245 字节。导出 23.185 秒，导入 56.393 秒。
- 23670 kb_chunks 与 21857 retrieval_chunks/点相差 1813：恰为源中已 deleted 文件仍保留的投影内片段，源检索表/正式集合已无这些点；保留源生命周期，不复活它们。
- 原结构旧库预检：`hospital-preflight-v2.json`，43 个 `column_type_mismatch`；两列目录白名单已正确放行，旧无读者表已排除，on_disk 的差别不当成维度/距离不兼容。典型差异：源 text→旧 fresh schema varchar，`document_structure_nodes.path_json` 和 `kb_chunks.section_path_json` 源 text→旧 fresh schema jsonb。完整差异 `schema-differences.json`（初版还含已排除旧表，最终以 43 项预检为准）。未修改院内模拟 schema。
- 5 类故障：缺非白名单列、类型不符、多出无默认 NOT NULL 列、主键内容冲突、包文件篡改均真实 STOP，恢复后预检 OK；初轮 `preflight-scenarios.json`、最终工具定向复验 `preflight-scenarios-final.json`。
- 测试库合成补录三表各 1 行、父子目录 2 行、文件关联 1 条，export/import/verify/rollback 通过；`supplement-cycle.json`、`supplement-verify.json`。这是人为合成覆盖，源业务库未造补录数据。
- Cosine 向量先探测 10 点，10240 个 float32 逐位变化 0；最终 verify 对包内全部点向量/载荷作精确比较，不使用容差。
- 外部并发写入使“源全库前后计数全部不变”不能成立：parse_runs 1064→1066、parse_pages 123314→123489、projection 839→840、annotation 741→742、nodes 35210→35256；所有抽样行哈希不变，其余 22 表计数不变。`source-before.json`、`source-after.json`。所选 67 份资料在全部 27 表的行数及逐行哈希集合与包完全一致，`source-selected-stability.json`。工具事务 READ ONLY/RR 已记录；拒绝写入测试只在新建 `kbpkg_compatible_test` 执行，`read-only-probe.json`，未对业务库尝试写 SQL。
- 同 SHA 文件发布竞争故障注入：其他写者在 link 前创建相同内容文件，import STOP，rollback 保留其文件；`file-race-probe.json`，最终工具同一注入复验 `file-race-probe-final.json` 通过。没有把“同 SHA”当成“本次创建”的证据。
- `env -i PATH=/usr/bin:/bin LANG=C LC_ALL=C` 已用最终工具跑完含正式说明书、表格/图片指南的 5 份小样 export/preflight/import/verify/rollback 链：43811 行、3572 点、115 文件引用；verify 精确一致、源前缀残留 0，回退成功。`final-locale-package`、`final-locale-preflight.json`、`final-locale-verify.json`、`final-locale-receipt.json`。过程环境从本机现有配置读连接信息，不落盘；源码 3 个文件均 ASCII。
- 单测：新增列比较/白名单、路径改写/残留、主键内容冲突、JWT 读取副作用共 5 个；原 snapshot 2 个，共 7 个通过。`scripts/dev/test-affected.sh --report-dir /private/tmp/kbpkg-rehearsal/test-affected --workers 2` 因新运维脚本回退全量（1287 后端模块、204 前端基础命令，另有 tsc 与 dist 检查）。原轮 1178.364 秒，结果 **FAIL**：有效 16182 passed、20 failed、29 error、154 skipped；隔离 2 passed、1 failed、1 error（既有登记条件匹配，problems=[]，cleanup_errors=[]）；前端 206 项有 205 失败。
  49 个有效失败全部定位为本工作区缺 frontend/agent-runtime 依赖（tsx、ajv、pi-agent-core 等）。核对两套 package-lock 与主 checkout 逐字相同后，只读借用其现有 node_modules，未安装/升级依赖。只复跑原失败的 **49 个 backend test IDs，49/49 通过**；只复跑原失败的 **205 个前端命令，205/205 通过**，含 tsc/dist。原始 FAIL 报告保留，不伪称重新跑过全部 16k 通过项。`test-rerun-backend/summary.json`、`test-rerun-frontend/summary.json`；最终 7 个相关纯测再次通过。无本批新增未解释测试失败，不创建 waiver，不改测试断言或产品代码。

最终全量 verify：`full-verify-v2.json`，全部 27 表的包内行、1296 个文件引用 SHA、21857 个点/全部向量和载荷精确一致，源根前缀残留 0。重复 import 返回 inserted_rows=0、inserted_points=0。`full-rollback-proof.json` 证明回退后 **192 张 public 表全行计数/哈希、原文件清单/SHA 与导前完全相同，3 份既有资料不变，2 个既有点的完整 float/载荷哈希不变，新建目录残留 0**；不是只比较几个知识库表或清空到空集合。

包内容实际审查：`content-audit.json` 对 27 表 allowlist、knowledge 身份、当前精确三元组点集合及 1145 个产物 JSON 检查，非 KB 行/点 0、非空 credential 键值 0。`actual-secret-byte-scan.json` 另对包内 manifest/表/points/全部 blobs 共 1240 个实际文件逐字节扫描当前配置中 17 项实际密钥/DSN/密码值，命中 0；输出只有字段名/计数，没有保存或打印值。这是当前可读取配置值的精确匹配检查，不声称识别任意未知第三方秘密。

本轮模型/embedding 调用 0；未触及远端两机。会话准确 token 用量没有可读计量接口，不编造数字。

## 独立旧版本读回与自动修复验收

本节真实验收对象为 `kbpkg_compatible_test` / `kbpkg_test_compatible`，由院内模拟提交 `e278dcc24` 的 Python 模块读取。该库为源表结构的隔离对照库；原始院内模拟库 `kbpkg_hospital_test` 因 43 处真实类型差异预检 STOP、未导入。本节通过项不能消除这个结构阻断，也不证明原始院内结构可以直接导入。

配置模块读回路径为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hospital-base/backend/app/core/config.py`。所有独立验收连接持续设置 `connection.read_only=True`，并开启 READ ONLY / REPEATABLE READ；未启动或重启任何服务，未调用模型或远程 embedding，未修改程序、索引或持久配置。验收产物全部位于 `/private/tmp/kbpkg-rehearsal/independent-acceptance/`。

### 内容读回结果

- 67 个当前生效三元组的 IR、结构标注和检索投影全部经过旧代码真实 repository loader 校验，内容哈希与源一致，覆盖 23,670 个投影内切片。包中实际检索行和向量为 21,857 个；差值 1,813 对应源中已删除文件的投影，不能把投影 JSON 内切片数直接当作现存向量数。
- 44 张正式资料信息卡的完整 view、正式卡 JSON、事件数、偏好信息和确认状态均与源一致，均为 confirmed；其中 13 张 drug_label 卡的 label_catalog.qualifies 返回 None，其余 31 张非 drug_label 卡仍返回 label_unconfirmed。
- 5 份资料真实分页读完解析内容及结构导航，再读取表格、图片信息和解析正常文件引用后的原件；返回内容与原件 SHA256 均与源一致。5 份解析内容项数为 327 / 166 / 639 / 146 / 599，结构项数为 418 / 208 / 694 / 165 / 685；均有表格。结构入口的 partial_with_limits 是源中已有状态，迁移后原样保留。
- 使用真实 library_file_base_where 的只读列表条件及 list_folders 服务：包内默认列表为 66 份 active 文件，另 1 份 deleted 不进入默认列表，两侧相同。源这 67 份资料的 folder_id 全空，因此目录相同为 0，不能声称本批真实数据已覆盖非空目录树。
- 将进程配置改为 `EMBEDDING_MODEL_NAME=BAAI/bge-m3`、`EMBEDDING_MODEL_REVISION=main` 后，以上全部内容及下面的检索结果与正常配置下的目标结果完全相同；投影中保存的 `bge-m3 / bge-m3-api-default-v1 / 1024` 未被改写。

首次独立读回发现缺失 structure_annotation_manifest.json，已明确失败并留存 first-target-readback-failure.json。实施方 full-package-v2 补齐 222 个伴随 manifest 后重新导入，再次实跑闭合；本节通过证据来自 v2，不能沿用首次失败前的 verify 当作内容可用证明。

### 10 条固定检索与逐条差异说明

实跑真实 PostgreSQL FTS 读者及 Qdrant search_semantic_remote，均限定相同 67 个精确三元组。语义输入为源中已存向量的冻结回放，并非重新编码这些问题；使用 authoritative query_vector 和 deadline，embedding 与 collection ensure 触达即失败。

实际默认行为：FTS 前 5 切片完全同序为 0/10，冻结向量语义前 5 完全同序为 9/10。两个 checkout 的 pg_fts.py 和 vector_qdrant.py SHA256 分别完全相同。每题双方返回的 top5 正文均能在对侧找到且哈希相同，没有把排序差异解释为内容丢失。

| 问题 | 源各查询词匹配 KB 行中非当前版本占比 | 源 481 条探针截断后有效候选范围 | 目标有效候选范围 | 语义前5 |
|---|---:|---:|---:|---|
| 地塞米松 用法用量 | 74.8%–84.8% | 0–62 | 192–481 | 一致 |
| 甲泼尼龙 用法用量 | 74.8%–83.3% | 0–29 | 139–481 | 一致 |
| 左乙拉西坦 儿童剂量 | 81.9%–87.2% | 0–63 | 7–481 | 一致 |
| 阿托伐他汀 肾功能不全 | 79.2%–86.5% | 0–25 | 5–481 | 一致 |
| 质子泵抑制剂 预防应激性溃疡 | 77.7%–85.5% | 0–60 | 25–481 | 一致 |
| 社区获得性肺炎 抗菌药物治疗 | 81.7%–84.5% | 0–69 | 106–481 | 一致 |
| 儿童流感 奥司他韦 推荐 | 79.6%–84.6% | 1–70 | 70–481 | ANN 排序差异，见下 |
| 多黏菌素 剂量 表 | 81.2%–84.5% | 0–26 | 159–481 | 一致 |
| 连续性肾替代治疗 抗菌药物 剂量调整 | 80.3%–85.4% | 0–50 | 15–481 | 一致 |
| 抗菌药物 药效学 参数 表 | 82.2%–84.8% | 0–26 | 103–481 | 一致 |

10 条 FTS 差异的共同因果链已实测：源 retrieval_chunks 全表为 171,017 行，目标为 21,857 行；两边 body flag 和 title index 都已存在，排除了能力开关差异。现有 FTS 在精确版本/权限过滤之前，对全表各词匹配使用 LIMIT 探针。源中的旧版 KB 和其他作用域先占用候选额度，目标只有本包当前检索行，候选入选集合因此改变。例如第 1 题“地塞”全表匹配源 1,639、其中 KB 1,267、当前 scope 192；先截 481 后只剩 12 条当前可用候选，而目标 192 条均可进入。对源第 1 题仅加只读、当前 scope 的 materialized CTE 约束候选池，其他 SQL 和排序保持原样，源 top5 精确复现目标默认 top5，闭合了历史/包外候选池影响。没有为复现旧排序额外迁移旧版向量，也没有改检索程序。

第 7 题语义差异已用真实 Qdrant `params.exact=true` 只读对照：相同冻结向量及精确三元组下，两侧前 10 名的 ID、文本哈希和分数完全相同，没有分数并列。源默认近似索引漏掉目标第 3/4 名的 0.78872967 / 0.7861111 两点，源默认第 3 名为 0.7616533，属于近似索引布局/候选召回差异。默认程序的排序差异仍然存在；exact 对照仅用于归因，没有改 Qdrant 索引或实际程序的查询参数。

逐题 top5 ID、正文哈希、每个词限制前全局/KB/当前 scope 计数、旧版占比及限制后有效候选，保存于 source-retrieval-diagnosis.json、target-retrieval-diagnosis.json、retrieval-differences.json、diagnosis-summary.json。第 7 题的默认与 exact 分数同样保存在诊断 JSON。

### 启动、后台任务与向量身份零动作

正常配置和院内模型名称/版本写法各实跑一次，均得到：23 类启动/修复候选为 0；66 个 live 文档通过旧 refresh_stale_documents.classify、actions=[]；真实 ensure_kb_chunk_index（包含 _do_repair）返回 0；resume_deferred_ingest 恢复 0；rebuild_remote_index(force=False) total/enqueued 均 0；磁盘 reconcile 扫描 66，missing/restored/unknown/errors 均 0；cleanup 无删除；enqueue、embedding、unlink 的禁止触达计数为 0。

为严格保持只读，目标真实扫描通过只读 CTE 限定本次 67 份资料及其 files，避免把预置既有失败资料算入本包。settle_unfinished_parse_runs 是唯一被替换的写 helper：先用其 SELECT 等价条件实证 0 行，再替换为 no-op；commit 代理为 no-op 保持同一个只读快照。cleanup 孤儿判定仍能读取全部既有 files，避免把院内原有文件误判孤儿。没有实际执行整个 main.startup / init_db DDL，也不宣称做过服务重启验收。

已静态逐一核对旧 main 启动链、init_pg_tables 的知识库/文件回填条件、kb-worker、通用 worker 的 cron、scheduler_main 和 refresh_stale_documents。main._sync_kb_background 是 no-op；kb-worker 启动只做健康检查，worker/scheduler 没有内置知识库向量身份过期扫描。主检索不按 embedding identity 过滤；投影 v3 使用产物自身保存的 identity 自洽校验，未拿进程名字覆盖。人工 force=True 重建和既有用户定时技能任务没有被执行，也不属于自动导入后动作证明。

证据：source-baseline.json、target-readback.json、target-hospital-embedding-readback.json、source-scans.json、target-scans.json、target-hospital-embedding-scans.json、notes.md。所有实际验收脚本均为 ASCII，未输出 DSN、API key 或患者身份。


## 必证项结论

| 项 | 本轮真实结论 |
| --- | --- |
| (a) 全量行、文件、向量、前缀 | 兼容对照靶全部精确核对通过；原院内结构靶预检 STOP，不冒称该结构已导入通过。 |
| (b) 实际旧代码读取与 10 题 | 67 产物、44 卡、13 label、5 份正文/表图及原件通过；FTS 默认 0/10、语义冻结向量 9/10 同序，逐题差异已用候选池/ANN exact 对照归因，内容未丢失。未调用 embedding 编码问题。 |
| (c) 后台与模型名字 | 两种配置各实跑 23 类候选/66 live 分类及实际 repair 入口，均 0 动作；整套服务 startup 未执行，静态链和只读函数证明的边界见上节。 |
| (d) 预检拦截 | 指定 5 类故障分别 STOP，原因指向对应项；最终定向复验通过。 |
| (e) 幂等 | 全量第二次 import 返回 0 行/0 点写入。 |
| (f) 回退 | 192 表、文件清单/SHA、3 原有资料、2 原有点全 hash 恢复，新增目录残留 0。 |
| (g) 源只读 | RO/RR、选定 67 份的 27 表行哈希集合不变通过；全源计数受其他任务并发写入影响，不宣称全库计数不变。拒写测试只在新建测试库。 |
| (h) 内容审查 | 无非 KB 行/点；无用户/技能/运行/会话/模型配置表；当前实际配置秘密值在全包字节扫描 0 命中。 |
| (i) 最小环境与 ASCII | 最终 5 份完整链在 env -i / C locale 下通过；两份脚本和新单测源码 ASCII。 |

检查是确定性迁移核对，不产生业务判断；包内行/文件/点的比对全部自动完成（覆盖 100% 包内对象），这不等于所有验收项通过。不把 43 处结构冲突或缺失 owner 转成“人工放行”。实际院内是否同样有类型差异、44 份私有资料应由哪些既有账号看到，仍需真实环境资料/用户决定；本轮未替用户变更这两个政策。

## 操作命令样例（未上机执行）

以下命令不含连接串/API key。`C` 由部署人员替换成真实 backend 容器名；工具使用容器既有配置，目标 content roots 不手填。中间机源提交必须来自实际发布身份，不能把本机工具 checkout 提交冒认为远端提交；如果容器没有 Git/APP_COMMIT_SHA/GIT_COMMIT，使用受控提交文件。

中间机导出：

    C=yxdp2-backend
    docker exec "$C" mkdir -p /tmp/kbpkg/scripts/ops
    docker cp scripts/ops/kb_package.py "$C:/tmp/kbpkg/scripts/ops/kb_package.py"
    docker cp scripts/active_kb_snapshot.py "$C:/tmp/kbpkg/scripts/active_kb_snapshot.py"
    docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$C" > /private/tmp/kb-source-commit.txt
    docker cp /private/tmp/kb-source-commit.txt "$C:/tmp/kb-source-commit.txt"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py export --package /tmp/kb-offline-package --source-commit-file /tmp/kb-source-commit.txt
    docker cp "$C:/tmp/kb-offline-package" /private/tmp/kb-offline-package

若镜像没有可信完整 commit label，不执行 export；先从已有发布回执取完整 SHA 写入同一个文本文件。`--doc-ids /tmp/doc-ids.txt` 支持一行一个 doc_id 的明确子集；不实现同 ID 覆盖、替换或下线的增量同步。

院内先备份、停资料变更，复制包与两份工具文件：

    C=yxdp2-backend
    R=/data/yxdp2/storage/kb-package-receipts/20261112
    docker exec "$C" mkdir -p /tmp/kbpkg/scripts/ops "$R"
    docker cp scripts/ops/kb_package.py "$C:/tmp/kbpkg/scripts/ops/kb_package.py"
    docker cp scripts/active_kb_snapshot.py "$C:/tmp/kbpkg/scripts/active_kb_snapshot.py"
    docker cp /private/tmp/kb-offline-package "$C:/tmp/kb-offline-package"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py preflight --package /tmp/kb-offline-package --report "$R/preflight.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py import --package /tmp/kb-offline-package --receipt "$R/import.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py verify --package /tmp/kb-offline-package --report "$R/verify.json"
    docker cp "$C:$R" /private/tmp/kb-package-receipts-20261112

只有预检 OK 且 owner/可见范围已核实后才执行 import。`R` 是回执输出目录，不是内容根配置；必须使用实际持久化挂载，并备份整个目录，包括所有 sidecar。任一步非 0 退出都停止后续操作，保存回执，不删除不完整回执后强行重跑。

回退先演练，再明确执行；同样的目标配置与回执目录必须保留：

    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py rollback --receipt "$R/import.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py rollback --receipt "$R/import.json" --execute
    docker cp "$C:$R" /private/tmp/kb-package-receipts-20261112-after-rollback

院内操作前备份：目标 PostgreSQL 完整可恢复备份、目标 Qdrant 集合快照、所有目标内容挂载与原文件清单/哈希、当前容器镜像/发布配置、既有运行任务状态。备份数据本身按院内规则保管，不用工具导出账号/密钥。确认数据库、Qdrant 及文件盘容量；工具只检查自己可见的文件目标盘，不能把 backend 目录剩余空间当成远端 PG/Qdrant 盘剩余空间。

## 中间机规模外推

本机 67 份、21857 点；中间机当前投影约 1672 份、414000 段。倍率分别 24.955、18.941。将本机未压缩 1.376 GB 按这两种倍率外推为 26.1–34.3 GB，因此先按 **约 25–35 GB 未压缩包** 准备空间；实际原件大小、卡历史证明、当前图谱比例未知，不能把旧图谱/旧向量总数全加进当前包。point JSONL 单独约 6.38 GB，不能用 float32 原始 1.7 GB 代替实际 JSON 包大小。

按本机同链导出 23.185 秒、导入 56.393 秒作线性外推：导出 7.3–9.6 分钟、导入 17.8–23.5 分钟。考虑容器存储、缓存与不同机器磁盘，操作窗口建议按导出 8–15 分钟、导入 20–45 分钟准备，另加复制、预检、核对及备份时间。这是基于实测的估计，没有在中间机跑性能实验。

## 保留产物与限制

保留 `/private/tmp/kbpkg-rehearsal` 整个目录（包括修复前失败包、最终 v2 包、篡改样本、回执及 sidecar、测试报告、独立验收脚本/证据和模拟挂载），以及 `/private/tmp/kbpkg_*.py` 演练辅助脚本，由 Claude 后续清理。演练库：`kbpkg_hospital_test`、`kbpkg_compatible_test`、`kbpkg_supplement_test`、`kbpkg_unit_test`；后两个只创建、未用作业务库。集合：`kbpkg_test_hospital`、`kbpkg_test_compatible`、`kbpkg_test_floatprobe`。测试 runner 创建的独立 suite 库名单及清理由它的报告记录，不能误删业务库或正式集合。

测试环境只读借用了两条链接：`frontend/node_modules -> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`、`agent-runtime/node_modules -> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/agent-runtime/node_modules`。恢复本工作区测试环境只需确认仍是这些链接，再分别 `unlink frontend/node_modules`、`unlink agent-runtime/node_modules`；不能对链接目标做 rm -rf。原 backend/.venv 链接未改。

本轮新建后由测试 runner 自动清理的 suite 库：见 `test-affected/summary.json` 和 `test-rerun-backend/summary.json` 的每个 results.database；清理错误均为空。

Now：严格预检、文件/行/点保真与安全回退、实际旧代码读回；已完成结果以最终证据补充为准。Later：每周增量替换/下线、压缩归档、断电恢复演练。不需要：重 OCR、重算向量、改模型、改院内程序、修复/重写检索排序平台。

NEEDS_DECISION


## 第二轮：批准的窄类型等价与全院可见 ACL（2026-11-12）

本节为最新结果；前文保留第一轮严格类型政策下的原始记录和 NEEDS_DECISION。Claude 本轮确认两项具体决定后，**67 份资料已在原院内 schema 的 kbpkg_hospital_test 上完成全量导入、真实旧代码读取、核对、幂等及回退**，不再依赖兼容对照库证明院内类型通路。未改院内 checkout/schema、未迁账号、未调用应用模型/embedding、未重启服务、未接触远端、未 commit。

### 政策及最小实现

- 新包 manifest 记录 `type_policy=kb-package-types/v1`、缺列白名单和真实源列类型。只把无长度的 `text` 与 `character varying` 双向等价；`varchar(n)`、数值、时间和其他差异仍 STOP。历史无 type_policy 的包保持原严格比较。
- 只允许 `text` 到 `json/jsonb`：整列所有非 SQL NULL 值先严格 JSON 解析，再由目标 PostgreSQL READ ONLY SELECT 显式 cast 逐值验证。NaN/Infinity、孤立 surrogate、JSONB 不支持的 NUL、超限数值或语法错误均 STOP。正式插入使用 PG 显式 cast，不将原 JSON 文本再包成 JSON 字符串。
- verify/主键冲突判断对这类列按 JSON 类型和数值语义比较：布尔不等于数字，1 与 1.0 可等价，数组有序，SQL NULL 与 JSON null 区分。新回执按实际目标全列及 JSON SQL-null 位生成精确带类型行哈希，rollback 使用同一策略；保留原 session 锁及 inode/device 文件归属保护。
- export 增加 `--acl keep|system`，默认 keep；import 没有 ACL 参数，只照包写入。system 仅改 `kb_documents.kb_tier/visibility_scope/owner_user_id/department_id` 为 `system/system/system/NULL`，以及 `files`、`library_folders` 的后三项。`uploaded_by`、`source_channel`、生命周期、卡/事件、内容及全部 identity/hash 不改。
- 依据实际系统上传和目录创建：旧 `api/v1/library.py:392-400,438-442,478-481`、`upload_service.py:642-674,730-756`、`library_folder_service.py:155-170`。实际 gateway 从当前 kb_documents ACL 解析授权；FTS/Qdrant 不以切片缓存的 owner/visibility 过滤，Qdrant payload 不存这些 ACL。projection 的语义 hash 不含 ACL；产物整体字节 SHA 也原样保留。因此未静默改切片、投影文件或向量 payload 中其他字段。
- `acl/<table>.jsonl` 保留每行 PK、原 ACL 字段值及其 SHA256、changed 标记；manifest 汇总 examined/changed 和 sidecar 哈希。这些 owner identifier 是原资料已有的所有权引用，不含账号表、姓名/登录资料、密码或配置秘密；不为可追溯性导出账号档案。

### 实际放行列（原 e278dcc24 schema）

父会话独立 preflight 为 OK（20.715 秒），共放行 **41 个无长度文本别名列 + 2 个经整列校验的 JSONB 列**；逐列细节见 `round2/parent-preflight.json`。以下是实际 41 列，方向均为源 text → 目标无长度 character varying：

| 表 | 实际放行的 text → character varying 列 | 数量 |
| --- | --- | ---: |
| files | `storage_last_checked_at`, `storage_missing_detected_at` | 2 |
| kb_documents | `latest_parse_run_id`, `active_parse_run_id`, `active_projection_hash`, `last_ingest_stage`, `current_ingest_request_id`, `availability_state`, `active_retrieval_projection_id`, `retrieval_tier`, `lifecycle_identity`, `lifecycle_hash` | 10 |
| document_parse_runs | `source_document_id`, `origin_ingest_request_id`, `parse_input_identity_hash`, `graph_status`, `graph_error_code`, `parse_fact_identity_hash`, `structure_repair_id`, `base_parse_fact_identity_hash` | 8 |
| document_tables | `matrix_status`, `slot_map_hash` | 2 |
| document_table_cells | `cell_value_state` | 1 |
| document_figures | `bbox_space` | 1 |
| kb_chunks | `parse_run_id`, `chunk_kind`, `text_hash`, `projection_hash`, `projection_status`, `projection_write_token`, `projection_id`, `structure_annotation_id`, `source_unit_id`, `semantic_parent_id`, `evidence_text_hash`, `search_text_hash`, `structure_source_kind`, `retrieval_tier`, `lifecycle_identity`, `lifecycle_hash`, `lexical_analyzer_version` | 17 |

| 表.列 | 源 → 目标 | 非 NULL 逐值校验数 |
| --- | --- | ---: |
| document_structure_nodes.path_json | text → jsonb | 5909 |
| kb_chunks.section_path_json | text → jsonb | 23670 |

本机实数是 41，不是 40。Claude 提供的中间机核实结果为 40 处文本别名；现有材料没有该 40 列逐列清单，不能臆测多出的哪一列，也没有为对齐数字触碰两台机器。院内真实结构仍须在操作时由本工具预检。

目标仍缺 `library_folders.lifecycle_status/lifecycle_history_json`。全量关联目录 0 行时空集合白名单成立；另用真实 2 行父子目录、全为 active/[] 验证两列白名单放行，没有给医院模拟库补列。

### 本轮规模、源只读与精确核对

真实旧结构由原 `e278dcc24` init 创建，公共表 **170 张**；第一轮兼容对照库是 192 张，二者不能混写。导入前保留 3 份既有 failed 资料/原件，新增 3 个仅测试用账户、2 个独立既有向量 fixture（42/43）纳入本轮 BEFORE 快照；不伪造健康解析。

| 对象/步骤 | 本轮实际结果 |
| --- | --- |
| 全量包 | 67 current triples；27 表 248517 行；101 parse、111 annotation/projection（含历史卡证明）；23670 kb_chunks；21857 retrieval/点；1296 文件引用 |
| ACL system | kb_documents examined=67/changed=44，files=67/44，folders=0/0；其余 23 份本已符合标准 |
| 源 export | READ ONLY / REPEATABLE READ，34.133 秒 |
| 原 schema import | 新增 248517 行、21857 点、1296 文件引用，120.753 秒 |
| verify | 27 表全部行、文件 SHA256、全部 21857 向量 float32 位与 payload 一致；源根前缀残留 0；我方 95.835 秒，父会话独立 93.32 秒（并行验收，非独立性能基准） |
| 重复 import | idempotent=true，新增行 0、点 0；未新建文件 |
| rollback dry-run / execute | 248517 行/21857 点/1296 文件；执行 OK |
| 回退后完整快照 | 170 张公共表计数及全行哈希完全等于 BEFORE，3 既有资料/3 原件/3 fixture 账户保留；2 既有点完整向量+payload 摘要相同；receipt 新建目录残留 0 |
| 最终 env -i 后 | 170 表+点数+文件清单仍完全等于 BEFORE；四个根的显式目录/文件 SHA 清单和存在状态前后完全相同 |

67 与 66、23670 与 21857 的区别沿用前文生命周期说明：1 个文件原已 deleted，其保留的 1813 切片不进入实际 retrieval/Qdrant。不得为凑列表或点数改回 active。

本轮源导出前后及最终各 27 张表的计数/主键顺序抽样行哈希全部相同；第 28 个顶层项是事务元数据（read_only=on、repeatable read），不是第 28 张表。选定 67 份全部导出行按已有操作指针规范化及本轮已批准的 system ACL 改写后，27/27 表完整行哈希集合与当前只读源相同。未对业务库发送试写；拒写行为沿用首轮在自建测试库中验证的同一连接策略。

证据根：`/private/tmp/kbpkg-rehearsal/round2/`。主要文件：`full-system/manifest.json`、`parent-preflight.json`、`full-import-result.json`、`full-verify.json`、`parent-full-verify.json`、`full-repeat-import.json`、`full-rollback-dry.json`、`full-rollback-result.json`、`full-rollback-proof.json`、`target-before.json`、`target-after-full.json`、`target-after-final.json`、`source-readonly-proof.json`、`source-selected-stability.json`。

## 第二轮独立真实旧结构验收

本轮目标是原 `kbpkg_hospital_test` / `kbpkg_test_hospital`，由院内模拟提交 `e278dcc24` 代码读取；未使用兼容对照库。配置模块和真实 Library API 模块的读回路径均属于 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-hospital-base/backend/`。目标库结构没有为迁移改列；使用本轮用户批准的类型转换和三表 system ACL 标准化。

所有独立连接持续设置 `connection.read_only=True`，并使用 READ ONLY / REPEATABLE READ。未改仓库、院内程序、索引或持久配置，未启停服务、访问远端或调用应用模型/embedding。验收文件均在 `/private/tmp/kbpkg-rehearsal/independent-acceptance-round2/`，脚本全部 ASCII。以下内容、权限及零动作验收结论为 READY。

### 完整内容、卡片与类型转换后的真实读回

- 67 个当前三元组的 IR、结构标注和检索投影全部通过旧代码真实 loader 校验，与本轮 fresh 源基准相同，覆盖投影 JSON 中 23,670 个切片。
- 44 张资料信息正式卡的卡 JSON、源快照、事件、正式字段、确认状态和 label_catalog 判定均与源一致。仅将 view.access_scope 的 kb_tier / visibility_scope / owner_user_id / department_id 这 4 个明确获批 ACL 字段分别归一化后比较，不忽略其他字段。44 张卡仍 confirmed，13 张 drug_label 卡 qualifies=None（函数返回 None 表示无排除原因，即可用），其余 31 张非 drug_label 卡仍 label_unconfirmed。
- 5 份资料通过旧代码真实分页读完原文章节及结构导航，读取表格和图片信息，并核对正常文件引用解析后的原件 SHA256；内容均与源相同。解析项数为 327 / 166 / 639 / 146 / 599，结构项数为 418 / 208 / 694 / 165 / 685。原有 partial_with_limits 状态保持不变。
- 本包默认列表为 66 个 active 文件，另 1 个原 deleted 文件保留 deleted。全量源 scope 没有目录，因此本包目录数是 0；目录非空覆盖由独立合成场景证明，不混入原 67 份数据。
- 改用院内进程写法 BAAI/bge-m3 / main 后，67 个产物、44 张卡、5 份原文表图、列表及 10 题检索输出均与目标正常配置完全相同，保存的向量身份及投影 hash 未被改写。

证据：source-baseline.json、target-readback.json、target-hospital-embedding-readback.json、diagnosis-summary.json。源/目标列存储差异已真实经过旧读取链路，返回内容相同；没有用整个原始行的字节比较取代接口语义比较。

### 真实账户权限、默认列表与原有数据

从目标 users 表实际读取并断言三个账户存在、active 且角色/部门正确：

| 账户 | 角色 | 部门 | 本包默认列表 / readable resolver / gateway | 全库默认列表 |
|---|---|---|---:|---:|
| kbpkg_r2_member_department | member | kbpkg_r2_department | 66 / 66 / 66 | 69 |
| kbpkg_r2_member_unassigned | member | NULL | 66 / 66 / 66 | 69 |
| kbpkg_r2_admin | admin | NULL | 66 / 66 / 66 | 69 |

69 是本包 66 个默认可用资料加目标预置 3 份既有资料，不能写成全库总数等于源。三个账户均实际通过旧 library_file_base_where、object_access_policy、resolve_readable_doc_ids、数据库重新鉴权的 user_chat retrieval gateway；对每份 active 资料实际读取 parsed-content API 和 open_canonical_children 证据，共 3×66 份均成功。5 份选定资料还读取真实结构和表格 API。两类 member 对系统资料的修改/删除 guard 均拒绝，admin 对 66 个 active 文件的 guard 均允许。只调用权限检查及 check_file_delete，没有真实修改或删除文件。

原 deleted 资料的边界独立记录：三个账户的默认列表、readable resolver、gateway 都排除它，生命周期没有被改为 active；但旧 get_file_or_raise 没有 lifecycle 门禁，已知 file_id 调旧 parsed-content、structure、table API 均能读取，parsed total=1349。两类 member 写删仍 PERMISSION_DENIED，admin 删除预检为 ALREADY_DELETED。该旧入口行为已由主会话确认按现状保留，不能宣传成“所有已知 ID 直读接口都拒绝 deleted”。

API 验证采用真实旧路由函数并显式传入 actor 参数，gateway 再从数据库验证用户角色；未启动 HTTP 服务或验证登录/token 流程，未创建技能、绑定或执行模型。

证据：target-roles.json。

### ACL system、默认 keep 和合成目录

- full-system：逐行独立核对 67 个 kb_documents 和 67 个 files，全部符合批准的 system / system / NULL 标准值；其中各 44 行相对源发生 ACL 改变，其余本已符合。原 scope 的 library_folders=0。
- 默认 keep 小样：5 个 kb_documents / 5 个 files 的 ACL 与原 ACL 审计、目标库逐字段完全相同，changed=0；未把 system 权限断言用于 keep 私有样例。
- 合成父子目录场景：5 份资料 / 5 个文件 / 2 个文件夹，原私有字段均改为批准的 system 值。原医院 schema 缺两列但包内真实两行全是 active / []，白名单放行后，三个实际账户各见本包 5 份及两层目录；resolver/gateway、真实 parsed API 和证据读取均成功。两类 member 的文件及目录写删 guard 均拒绝，admin 允许。该场景全库列表 8=合成 5+既有 3，与全量原 67 份场景分开。

证据：full-system-acl.json、keep-sample-acl.json、folder-system-acl.json、folder-system-roles.json。

### 零重建、零重新识别、零向量调用

正常配置与 BAAI/bge-m3 / main 各实跑一次，均得到：23 类启动/修复候选为 0；66 个 live 文档经旧 refresh_stale_documents.classify 后 actions=[]；真实 ensure_kb_chunk_index（含 _do_repair）=0；resume_deferred=0；rebuild_remote_index(force=False) total/enqueued=0；磁盘 reconcile scanned=66 且 missing/restored/unknown/errors 均 0；cleanup 无删除；禁止的 enqueue、embedding、unlink 触达计数为 0。

源只运行候选 SELECT 和只读 classify，不调用 _do_repair。目标扫描以只读 CTE 限定本次 67 份资料及其 files，避免把目标预置资料状态归到本包。唯一替换的写 helper 是 settle_unfinished_parse_runs：先以真实 SELECT 等价条件证明 0 行，再返回 no-op；commit 代理 no-op 保持快照。cleanup 孤儿判定仍读取全部既有 files。没有执行整个 main.startup / init_db DDL 或重启后台服务，也不把分支验收称为完整服务重启。

证据：source-scans.json、target-scans.json、target-hospital-embedding-scans.json。旧启动/定时入口的静态机制核对沿用首轮 notes.md：无自动远程全量重建，kb-worker/worker/scheduler 无 KB 向量身份扫描，主检索不按 embedding identity 过滤，投影使用保存身份自洽校验。

### 本轮实际 10 题排序及逐条归因

每题真实调用 PostgreSQL FTS 和 Qdrant semantic 读者，限定相同精确三元组；语义使用已存向量的冻结回放，不是问题重新编码。默认 FTS 前 5 完全同序为 0/10，默认语义为 9/10，第 7 题不同；正常与院内名称配置下的目标输出完全相同。

10 条 FTS 差异均因已有候选池采样机制：源检索表全表 171,017 行，目标 21,857 行；两边 body flag / title index 都存在。现有代码先对全表词命中做 481 条探针，再做当前三元组和权限过滤。源中大量非当前 KB 行及包外行先占额度，而目标只有本包当前检索行。每题双方实际 top5 正文在对侧都存在且哈希相同。第 1 题在源仅加只读当前 scope materialized CTE、保留其余 SQL 后，源 top5 精确复现目标默认 top5，完成当轮因果验证。

第 7 题语义用真实 Qdrant params.exact=true 只读对照，源/目标前 10 个 ID、文本 hash、分数全部一致，且无分数并列；源默认 ANN 漏掉 0.78872967 / 0.7861111 两个更高分点，默认第三名仅 0.7616533。没有改程序/索引/query 默认参数，没有为复现旧排序迁移旧版向量。默认程序仍有这些实际排序差异，不能写成 10 题排序全同。

| 问题 | 源匹配KB行的非当前scope占比 | 源探针后有效候选 | 目标探针后有效候选 | 语义前5 |
|---|---:|---:|---:|---|
| 地塞米松 用法用量 | 74.8%–84.8% | 0–62 | 192–481 | 一致 |
| 甲泼尼龙 用法用量 | 74.8%–83.3% | 0–29 | 139–481 | 一致 |
| 左乙拉西坦 儿童剂量 | 81.9%–87.2% | 0–63 | 7–481 | 一致 |
| 阿托伐他汀 肾功能不全 | 79.2%–86.5% | 0–25 | 5–481 | 一致 |
| 质子泵抑制剂 预防应激性溃疡 | 77.7%–85.5% | 0–60 | 25–481 | 一致 |
| 社区获得性肺炎 抗菌药物治疗 | 81.7%–84.5% | 0–69 | 106–481 | 一致 |
| 儿童流感 奥司他韦 推荐 | 79.6%–84.6% | 1–70 | 70–481 | ANN差异，exact对照一致 |
| 多黏菌素 剂量 表 | 81.2%–84.5% | 0–26 | 159–481 | 一致 |
| 连续性肾替代治疗 抗菌药物 剂量调整 | 80.3%–85.4% | 0–50 | 15–481 | 一致 |
| 抗菌药物 药效学 参数 表 | 82.2%–84.8% | 0–26 | 103–481 | 一致 |

逐题计数亦见同目录 query-table.md；完整 source/target top5 ID、正文哈希、每词限制前后计数/旧版占比、默认与 exact 分数见 source-retrieval-diagnosis.json、target-retrieval-diagnosis.json。上述机制是本轮在原医院结构上的再次实测结果。

独立本轮结论：READY（原医院结构的内容读取、批准的 ACL 权限及零自动重建范围；默认排序差异和 deleted 已知 ID 旧边界如实保留）。

### 新负例、默认 keep、干净环境与相关测试

- 新负例 1：包声明 `kb_documents.parse_sources_json` 为 `character varying(80)`，目标为 text，STOP `column_type_mismatch:kb_documents.parse_sources_json`。
- 新负例 2：text → jsonb 列 `kb_chunks.section_path_json` 注入非法 JSON，STOP `invalid_json_value:kb_chunks.section_path_json`；表 SHA 已重新计算，因此不是用文件损坏门禁代替类型校验。6 个 JSON 边界样例全部拒绝，含 PG 独立拒绝 NUL 和 numeric 越界。见 `new-negative-summary.json` 及两份 `negative-*-preflight.json`。
- 默认不传 --acl 的 keep 小样 5 份已 export/import/verify/rollback，独立逐字段审计 old ACL changed=0。system 五份小样也先跑通，再全量；父子目录单独真实通过旧 schema 缺列白名单和三个账户权限。各回执已 rolled_back。
- `env -i PATH=/usr/bin:/bin LANG=C LC_ALL=C` 加显式解释器/PYTHONPATH 后，5 份 system 小样完整执行 export/preflight/import/verify/rollback dry-run/execute：3572 点、43811 行、115 文件引用、源前缀残留 0。初始没有 DSN/API key 环境，runner 仅在子进程从本机既有配置读取，未把值落盘。四个目标根的实际目录、文件及 SHA 清单前后完全一致。见 `env-i-chain.json`、`env-i-roots-before/after.json`。这是真实五份小样全链，不冒称在 env-i 下再次导入全部 67 份。
- `test-affected.sh --dry-run --report-dir /private/tmp/kbpkg-rehearsal/round2/selection-dry-run` 仍诚实产生 fallback 全量计划（1287 后端模块、204 前端命令），原因是新增 ops 脚本无静态覆盖。本轮按用户限定从该计划筛出实际相关 `unit.test_kb_package`、`unit.test_active_kb_snapshot` 执行；**11 passed，0 failed/error/missing/extra/cleanup error**（2.891 秒）。父会话另独立复跑同 11 项通过。不称这次完整 test-affected 全量通过，不改 selector、隔离清单或门禁。第一轮全量真实结果和依赖补齐后的仅失败项复测原样保留。
- 新纯测试覆盖窄类型规则、严格 JSON/布尔数字/大数/SQL NULL 区分、限定三表 ACL 与 hash/lifecycle 不变、精确回执行哈希。三份源码保持 ASCII，git diff --check 通过；工具 SHA256 `452111c1751ca9a3e49b52a7af453a7a9fd39af793d4248ec407b4654d38020a`。

包审查：`content-audit.json` 实际核 27 表 allowlist、knowledge owner、历史证明 doc 集合、切片/图谱精确三元组、retrieval/点一对一，非 KB 行/点为 0；扫描 1145 个唯一 JSON 产物，无 credential-key 非空值。`actual-secret-byte-scan.json` 将当前配置实际 17 个敏感字段值仅留内存，对包内 1243 个实际文件（含表、点、原件及产物 blob、ACL sidecar）流式字节审查，0 命中；报告只保留字段名/计数，不保存敏感值。自动核对覆盖包内对象 100%，默认排序及旧 deleted 直读边界按上文逐项解释，不以 all_equal=true 掩盖。

### 本轮操作命令与中间机预计 ACL 改写

部署前备份和维护窗口要求沿用前文。下列示例未在远端执行，C/R 按现场真实容器/持久回执目录选择；源提交文件只含可信完整提交号，不含配置。源与目标各自使用自己的平台配置根，导入不另选 ACL。

    C=yxdp2-backend
    docker exec "$C" mkdir -p /tmp/kbpkg/scripts/ops
    docker cp scripts/ops/kb_package.py "$C:/tmp/kbpkg/scripts/ops/kb_package.py"
    docker cp scripts/active_kb_snapshot.py "$C:/tmp/kbpkg/scripts/active_kb_snapshot.py"
    docker inspect --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' "$C" > /private/tmp/kb-source-commit.txt
    docker cp /private/tmp/kb-source-commit.txt "$C:/tmp/kb-source-commit.txt"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py export --package /tmp/kb-offline-package --acl system --source-commit-file /tmp/kb-source-commit.txt
    docker cp "$C:/tmp/kb-offline-package" /private/tmp/kb-offline-package

复制到院内后执行（每一步必须 OK，失败即停）：

    C=yxdp2-backend
    R=/data/yxdp2/storage/kb-package-receipts/20261112
    docker exec "$C" mkdir -p /tmp/kbpkg/scripts/ops "$R"
    docker cp scripts/ops/kb_package.py "$C:/tmp/kbpkg/scripts/ops/kb_package.py"
    docker cp scripts/active_kb_snapshot.py "$C:/tmp/kbpkg/scripts/active_kb_snapshot.py"
    docker cp /private/tmp/kb-offline-package "$C:/tmp/kb-offline-package"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py preflight --package /tmp/kb-offline-package --report "$R/preflight.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py import --package /tmp/kb-offline-package --receipt "$R/import.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py verify --package /tmp/kb-offline-package --report "$R/verify.json"
    docker cp "$C:$R" /private/tmp/kb-package-receipts-20261112

回退只依据本次完整回执（保留全部 JSONL sidecar）：

    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py rollback --receipt "$R/import.json"
    docker exec -e PYTHONPATH=/app "$C" python /tmp/kbpkg/scripts/ops/kb_package.py rollback --receipt "$R/import.json" --execute

若选择保留原权限，导出显式 --acl keep 或省略此项；私有资料的目标 owner 不存在会在预检提示，工具不迁账号、不替用户自动映射 owner。--doc-ids 文件仍只支持子集，不实现替换/下线。

Claude 已核实中间机 1672 个当前资料中 1658 personal、14 system：选择 system 时，至少 **1658 个 kb_documents 必改**（kb_tier personal→system）；14 个原 system 的其余 ACL 是否已标准，由实际逐行 manifest 再算，不能把 examined=1672 直接写成 changed=1672。files 预计 examined=1672，其 changed 也必须独立按原 ACL 实算。folders examined 为关联及祖先闭包的实际数量，不是未经核对的 36 个总目录；changed 同样由字段比较得出。这里仅使用 Claude 提供的元数据，没有读取远端。

### 外推、保留资源与当前边界

第一轮约 25–35 GB 未压缩包的外推保留。本轮实际包 1,375,973,800 字节，ACL sidecar 增量很小；仍按本机 67 份/21857 点与中间机 1672 份/414000 段的 24.955/18.941 倍粗估。用本轮 34.133 秒 export 和 120.753 秒 import 线性外推为 **导出 10.8–14.2 分钟、导入 38.1–50.2 分钟**。旧第一轮兼容靶 23.185/56.393 秒估计也保留，说明真实波动；院内导入窗口宜按约 40–75 分钟，另外加备份、文件复制、预检和核对。图谱当前闭包、磁盘和容器 IO 未实测，不能当成远端时限保证；不另起性能实验。

第二轮全部产物保留在 `/private/tmp/kbpkg-rehearsal/round2`、`independent-acceptance-round2` 及 `/private/tmp/kbpkg_envrun.py` 等原辅助脚本；full-system、system/keep 小样、合成目录包、负例包、env-i 包和每份回执 sidecar 均保留。原 4 个测试库和 3 个测试集合仍保留，由 Claude 清理；原 hospital 目标最终为 3 份既有资料/3 原件、3 个 fixture 账户、2 个既有点。第二轮相关 runner 临时库 `yxdp2_suite_1112174952_233c193c_1_test` 已自动清理且无错误。两条 node_modules 借用链接仍按前文保留，恢复只 unlink 链接，不动目标依赖。

工具实现与本机演练范围 READY：原院内结构数据通路、批准的全院可见 ACL、精确行/文件/向量核对、幂等与原数据安全回退均有实跑证据；10 题默认排序差异与 deleted 已知 ID 的既有读取边界已具体说明。Claude 后续按现场预检、备份和既定模型同源核对再进院；本报告不声称已在两台机器或真实院内执行。

PACKAGE_TOOL_READY
