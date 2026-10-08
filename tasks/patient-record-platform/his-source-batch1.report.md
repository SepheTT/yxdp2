READY

> 当前结论见文末“续修结果”。以下原始报告保留上一轮的 BLOCKED 状态与当时证据，不代表本轮验收结果。

# 院内病案接入第 1 批交付报告

2026-10-08；工作区 `yxdp2-wt-hisb1`，分支 `feat/his-source-batch1`。本轮 HEAD 与本地 `origin/main` 均为 `374a19fba6bd3d3768e8945f925cbb0b97fc9445`，未 fetch、commit、push。

实现与测试已落盘，**尚不满足放行条件**。本沙箱拒绝本机 socket：独立 Redis 的 `bind(127.0.0.1, 0)` 和 PG 的 `connect(127.0.0.1, 5432)` 均报 `Operation not permitted`。因此旧 PDF 后端基线、14 项新增 PG 用例和两个完整验收脚本未能通过；不能把静态检查或前端 DOM 当作真实迁移、并发、临床联调证据。

## 目标与实现边界

依据唯一计划第 3、6、7（批 1）、9 节，入口与复用规则以第 11 节为准：同事写本系统的两张来源表；上传权限用户在病历中心打开“院内病案”，筛选、读入、核对主表身份候选并人工确认就诊；原件、版本及转录单元冻结。快照 `is_readable=false`，不成为默认可读版本，不开放快照目录、全文搜索、原文阅读工作区、事实、问答或技能。

实际链路：选择来源主键 → 独立短事务审计 → 同一 repeatable-read/read-only 事务 SELECT 主表与 `mcid=info.id` 明细 → 原始行 hash → 按读入人＋机构＋来源主键串行检查最近版本 → 原件/版本/转录待办原子登记 → 既有 patient_record_worker 异步转录 → 租约、原件 hash 再核验 → 单元/manifest/完成状态同事务发布。身份候选直接从冻结主表生成，随原件登记，不进入 PDF collector，也不调用模型。

- 相同内容的新读入操作复用最近原版本；同幂等键同内容也复用，同键异内容 409。不同 owner 不共享资产；作废版本的复用不自动恢复。
- 原件是固定 SELECT 的原始行 JSON（含解码前 `data_json`、原始空值及辅助列），不是医院 SQL 文件，也不是仅保存规范化后的字段。日期/时间/UUID 转为可回放的文本表示。读取时间不参与原始行内容 hash，来源表自身的时间列仍参与。
- 规范载荷 hash 包含映射版本与读取区间；worker 从原件复算。正文按 Unicode 码点分段，保留换行、空白、emoji 和所有字符；空明细有清单状态，不造文字或页号。正文可读但 JSON 无效时仍转录。
- 单元定位包含精确版、parse_run、原件 hash、manifest hash、明细及字符区间；`page_no/coordinates/table_ref` 均为 NULL。目录归属留给批 2。
- `mda-manifest/v1` 的 hash 覆盖明细、状态、顺序、每单元正文 hash 和定位。manifest 本身不递归嵌入自身 hash；DB 单元的完整 locator 绑定最终 artifact hash。
- `completeness=source_rows_only` 仅表示本次两表读取的行，不声称医院完整住院资料。`business_as_of=null/as_of_basis=unknown`；界面显示“读取时间”。版本保留首次冻结的读取时间，列表的“最近读入时间”来自该用户新的读入操作。

## 改动清单（文件:函数）

路径相对仓库根目录。

| 文件 | 函数/对象与改动 |
| --- | --- |
| `backend/app/schemas/patient_record_snapshots.py` | `SnapshotPayload/SourceLocator/normalized_rows/decode_json`：严格顶层载荷、raw 对应关系、关联/机构/重复明细/正文校验、JSON 解码与码点区间。 |
| `backend/app/services/patient_record_snapshots.py` | `list_source_records/read_source/normalize_payload/record_import_attempt/import_snapshot`：最小列表、只读一致读取、原始 hash、独立审计、owner 隔离及最近版本复用；`atomic_json/read_original`：私有原件与 hash 复算；`segments/build_units/build_manifest`：完整分段与清单。 |
| 同上 | `pending_snapshots/claim/process_snapshot/run_snapshot_sync/run_snapshot/dispatch_snapshots/retry_snapshot/progress/operation_view`：既有队列上的持久待办、三次自动尝试、过期租约恢复、发布前后 fencing、同操作人工重试、明细进度与闭集错误码。 |
| `backend/app/core/database_pg.py` | `mda_medcase_info/mda_medcase_data/patient_record_snapshot_imports/encounter_versions/document_content_units/encounter_fact_sources/_snapshot_location_check/_ensure_patient_record_snapshot_schema/init_pg_tables`：新表、来源列、来源条件 CHECK、独立 parse_run FK、读取索引及可重复迁移；旧身份任务回填限定 PDF。 |
| `backend/app/core/private_file_sources.py` | `PATIENT_RECORD_SNAPSHOT/PRIVATE_SOURCE_CHANNELS/patient_source_pair`：新增私有通道，闭合的来源＋通道成对白名单。 |
| `backend/app/api/v1/patient_records.py` | `HisRecordsQueryBody/HisRecordReadBody/list_his_records/read_his_record/get_snapshot_import/retry_snapshot_import/snapshot_identity_source`：只接受筛选或选择信息，不接受外部载荷、owner 或 full 模式；身份原始 JSON 字段回放。 |
| 同上 | `_version_view/list_versions/get_version/download_original/confirm_identity/_require_pdf/parse_progress`：来源视图、JSON 原件 MIME、私有缓存头、作废标记、身份确认前原件核验；页图、crop、页清单、页正文、PDF retry 及本批未开放的目录/搜索/事实端点明确拒绝快照。 |
| `backend/app/patient_record_worker.py` | `PatientRecordWorkerSettings`：注册 `run_snapshot` 和具名 `cron:dispatch_snapshots`；queue、max_jobs=1、job_timeout=900 不变。 |
| `backend/app/services/patient_record_identity.py` | `snapshot_candidates`：主表字段候选及 JSON Pointer；不把 visit_date 当入院日期，不修改现有身份优先级/追加/人工 provenance 规则。既有 `identity_state` 可直接消费新候选，无额外改写。 |
| `backend/app/services/patient_record_access.py` | `version`：owner/admin 规则下按来源＋通道配对授权。 |
| `backend/app/services/patient_record_versions.py` | `versions/processing_view`：快照进入版本列表，仍非默认可读；进度按明细，损坏 artifact 拒绝。 |
| `backend/app/services/patient_record_run_access.py` | `bound_run_read_where`：报告列表 SQL 与版本来源白名单一致。 |
| `backend/app/services/patient_record_processing.py` | `bound_run/progress`：精确绑定快照策略及明细进度；未知来源拒绝；旧 PDF backfill/batch 白名单保持。 |
| `backend/app/services/library_file_service.py` | `get_file_or_raise`：共享私有通道排除，管理员亦不能经通用 library 读取快照。 |
| `backend/app/services/material_blocks/supplements.py` | `readable_file`：快照不进入通用补充材料；保留既有 PDF 补充分支。 |
| `backend/app/services/document_rag_reset_service.py` | `DEPENDENCY_REGISTRY/build_reset_manifest`：注册新单元 parse_run FK、快照操作及派生 artifact 保护；识别快照私有通道污染。 |
| `backend/app/services/patient_record_structure_storage.py` | `schedule/pending`：快照不进入 PDF 目录任务，扫描仅取 PDF。 |
| `backend/app/services/patient_record_facts_storage.py` | `schedule`：本批快照不调度事实任务。 |
| `backend/app/services/patient_record_sourceqa_jobs.py` | `schedule_version`：本批快照不调度索引任务。 |
| `scripts/import_his_sample.py` | `read_sample/normalize_sample/main`：开发期只灌两张来源表。仅允许私有样例目录内 SQL 的字面量 INSERT，拒绝 DDL、其他表、函数/SELECT 表达式；目标 DSN 显式从文件读取，事务失败整体回滚，输出仅数量或闭集错误码；无 API 导入或模型调用。 |
| `frontend/src/lib/api.ts` | `PatientRecordVersion/PatientRecordProgress/HisSourceRecord/listHisSourceRecords/readHisSourceRecord/retryPatientRecordSnapshot/getPatientRecordIdentitySource/downloadPatientRecordOriginal`：来源、读取时间、明细进度及入口 API。 |
| `frontend/src/lib/patient-records.ts` | `IdentityCandidate/versionStatusLabel`：允许身份候选无页的字段定位，快照状态不显示分析就绪。 |
| `frontend/src/components/patient-records/HisSourceList.tsx` | `HisSourceList`：病案号/就诊日期筛选、分页、最少元数据、读入与重试保留幂等键；无姓名或正文列。 |
| `frontend/src/components/patient-records/SnapshotIdentityOriginal.tsx` | `SnapshotIdentityOriginal`：只核对所选身份字段及下载冻结 JSON 原件，非批 2 原文阅读器。 |
| `frontend/src/app/(reviewer)/patient-records/page.tsx` | `PatientRecordsPage`：上传权限用户的“院内病案”入口。 |
| `frontend/src/app/(reviewer)/patient-records/uploads/[uploadId]/page.tsx` | `PatientRecordUploadPage`：复用身份确认流程，显示读取时间和原始字段；快照不挂载 PDF Reader。 |
| `frontend/src/app/(reviewer)/patient-records/[encounterId]/page.tsx` | `PatientRecordDetailPage`：确认后的快照仅显示进度/原件，阻止 PDF workspace 和技能入口挂载。 |
| `frontend/src/components/patient-records/RecordProgress.tsx` | `progressText/RecordProgress`：明细计数、转录轮询/人工重试；不请求页 API、不显示文书/事实/索引待自动开始。 |
| `frontend/src/components/patient-records/RecordVersionPanel.tsx` | `RecordVersionPanel`：按来源显示读取时间，保留旧 PDF 上传时间。 |
| `backend/tests/support/his_snapshot.py` | `SnapshotPGBase`：复用现有隔离 schema/HTTP 夹具，只使用合成来源行。 |
| `backend/tests/unit/test_his_snapshot_contract.py` | `SnapshotContractTests`：14 项合同单测。 |
| `backend/tests/unit/test_his_snapshot_import_pg.py` | `SnapshotImportTests`：10 项真实 PG/HTTP 用例，包括一致读、并发复用、冻结、身份确认、隔离与租约。 |
| `backend/tests/unit/test_his_snapshot_migration_pg.py` | `SnapshotMigrationTests`：4 项真实 PG 用例：新/旧迁移两次、PDF writer、字段类型与实际约束/外键拒绝。 |
| `frontend/src/components/patient-records/{PatientRecordUploadPage,PatientRecordDetailPage,RecordProgress,RecordVersionPanel}.dom.test.tsx` | 各新增一项快照 DOM 合同，保留全部 PDF 用例。 |
| `frontend/src/components/patient-records/HisSourceList.dom.test.tsx` | 最小列表、筛选、读入重试及确认页导航。 |
| `frontend/package.json` | `test:patient-records`：加入新列表 DOM；上述已有文件均原本已在执行链内。 |
| `scripts/acceptance/offline_manifest.json` | 新增三个快照 Python 模块；补入 27 个未登记的旧 PDF/来源隔离回归模块，TS 测试不进入 unittest loader。 |
| 本报告 | 实现清单、DDL 决策、验证缺口及部署后步骤。 |

## DDL 说明

来源表按只读《表结构说明》实现；不增加来源表的业务字段、归属外键、mcid 外键或自动改写逻辑。

- `mda_medcase_info`：id varchar(40) PK；userid varchar(40)；platform_user_id uuid；instid varchar(40)；patient_code varchar(50)；patient_name varchar(100)；visit_type int4 NOT NULL DEFAULT 1；visit_number varchar(100)；visit_date date；mc_code varchar(40)；note varchar(100)；created_at/updated_at timestamptz。
- `mda_medcase_data`：id varchar(36) PK；mcid varchar(40) NOT NULL；data_source/data_type varchar(50) NOT NULL；visit_date date；keywords text[] DEFAULT '{}'；data_json jsonb；data_content text NOT NULL；reference_source varchar(200)；header_content/embedding_content text；created_at/updated_at timestamptz。mcid 索引与 SUMMARY＋CASE_INFO 的 department 表达式索引。
- **embedding 决策**：初始化在目标库查询已注册的 `vector` 类型，存在则按该类型所属 schema 创建 `embedding vector`；不存在则省略。启动代码不安装扩展。无条件字段与约束在 SQLAlchemy metadata；可选 embedding 通过 helper 的能力探测 DDL 添加。本轮 PG 连接被拒，**未能核实本机/目标库 pgvector 状态，也没有在实际库创建或省略该列**。部署前须核对；若机器已安装扩展文件而目标库尚未激活 vector，应先在授权目标库激活，再执行初始化，确保使用 vector。
- encounter_versions 增 source_kind NOT NULL DEFAULT pdf（pdf/mda_medcase CHECK）、source_metadata_json JSONB NOT NULL DEFAULT '{}'。旧版本自然获得 pdf 默认，不回填旧报告/快照 hash。
- patient_record_snapshot_imports 增独立操作审计/待办：actor＋幂等键 UNIQUE，version FK，his_read/mda_medcase 触发及来源 CHECK，状态 CHECK，actor/status/time 索引，lease/attempts。旧生命周期事件 CHECK 不变。
- units/fact_sources 的 page_no 放宽；正页仅 PDF 定位，无页必须有完整快照定位/合法区间/hash。缺 JSON 字段通过 COALESCE/CASE 归为 false；保留 units→pages 复合 FK，另加 units→parse_run 独立 FK；读取索引 `(parse_run_id,order_index,unit_id)`。不向 fact_sources 加列，不破坏既有 PDF positional writer。
- `_ensure_patient_record_snapshot_schema` 在 init_pg_tables 的原 schema advisory lock 内运行；ALTER/表创建/索引/约束均具重复执行分支，约束显式 VALIDATE。非法历史行使迁移失败，不自动修改患者数据。这里只说明实现，未宣称真实迁移已通过。
- 回退应关闭快照入口/worker、保留 schema 与历史资产；不执行删表或恢复 NOT NULL 的破坏性 down migration。

## 计划外改动与必要性

| 改动 | 当前必须做的理由、验证影响、延期后果 |
| --- | --- |
| 三个后续整理/事实/索引服务的拒绝分支；目录 pending SQL 限定 PDF | 共享 bound_run 现在接受快照策略。旧目录扫描会反复选到无页且未建目录的快照，不能把它们当 PDF 或占满每轮 LIMIT 10；明确拒绝自动模型工作，避免阻塞 PDF 排队。本批不新增目录/事实/索引能力。 |
| DetailPage 的最小来源分支及相应 DOM | 现有身份确认成功会跳转该页；不加分支会挂载 PDF workspace、以 pageCount=1 回退并发页请求。分支只保留进度/原件并隐藏运行能力，延期会破坏批 1 的确认后闭环；不是批 2 目录/阅读界面。 |
| 两个固定 POST 入口 `/his-records/query`、`/his-records/read` 的闭合选择 DTO | 筛选的病案号和来源主键置于请求体，避免进入访问日志 URL。仅接筛选/选择信息，不接 raw/data/owner/full；原外部 JSON 导入 API 仍不存在。 |
| `patient_record_snapshots.version` 与 `artifact_paths.patient_record_snapshots` 的 reset 注册项 | 新的版本 FK、无页单元 parse_run FK 和 JSON artifacts 不能成为未分类/可删除 KB 资产。纯 reset 回归已核验 metadata 中的新 FK 有保护分类。 |

其余新增 helpers/测试夹具均直接服务批 1，未增加服务、数据库、模型政策、定时来源同步或第 2–4 批能力。

## 测试结果与证据

所有本轮 Python 检查使用主仓 `backend/.venv/bin/python`，显式 mock/test 环境；测试 DSN 仅为 `his_source_batch1_20261008_test`，未指向 pharmacy_review 或分析库。日志位于 `/tmp/his-b1-*.log`。

| 检查 | 实际结果 |
| --- | --- |
| 生产文件实施前旧 PDF 基线（API、identity/fixb、pages、processing、reading、structure/storage、search_table、m5a、attached_runs、historical_report） | 退出 1；测试 bootstrap 在独立 Redis bind 失败，0 个业务用例执行。`/tmp/his-b1-baseline.log`。 |
| 本机 PG 单独连接探测（跳过 Redis 的连接准备以定位阻断层） | 退出 1；目标测试库与 postgres 维护库均连接被拒，未执行建库语句。`/tmp/his-b1-pg-probe.log`。未改 test_env。 |
| 新快照纯合同＋既有 reset 纯函数回归 | 按文件加载不依赖 DB 的两个模块，且所有 socket connect/connect_ex 均设置“调用即失败”：**26 执行、0 失败、0 错误、0 跳过，退出 0**；其中新合同 14，既有 reset 12。分段测试也将模型函数设为调用即失败。`/tmp/his-b1-pure-final.log`。不替代标准 bootstrap 或 PG 测试。 |
| 新增 PG 用例 | 已写入 10 项 import/HTTP＋4 项 migration；**未执行**。不能宣称 lease/并发/真实 SQL CHECK 已通过。 |
| `npm run test:patient-records` | **退出 0**；TAP 合计 62 项、0 fail/skip；另外 Chat、Picker/Chat、S4 自执行测试及 7 项 authoring DOM 合同均通过。新增列表/身份/进度/版本/确认后详情 5 项在执行链内。`/tmp/his-b1-frontend.log`。这些是模拟接口 DOM，不是实际浏览器联调。 |
| `node node_modules/typescript/bin/tsc --noEmit --incremental false` | 退出 0，空错误日志；等价于本地不安装依赖的 tsc 检查。`/tmp/his-b1-tsc.log`。 |
| Python 改动文件编译、`git diff --check` | 均退出 0。 |
| 私有样例 SQL 只读解析 | 解析 208 个 allowlisted INSERT：主表 8 行、明细 200 行；仅输出数量。未向数据库灌样例，未输出身份/正文，未复制样例进仓库。不是数据库结构或转录验收。 |
| `scripts/acceptance/run_platform_acceptance.sh` | **退出 1**，同一 Redis bind 沙箱错误；业务 suite 尚未加载。`/tmp/his-b1-platform.log`。 |
| `scripts/test-all.sh` | **退出 1**，同一 bootstrap 错误；unittest 的 `Ran 1 / errors=1` 是包加载失败，不是 1 项业务用例；HMAC 后续阶段未执行。`/tmp/his-b1-test-all.log`。 |

复跑两个总验收的环境已用：

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/his_source_batch1_20261008_test'
export PYTHON_BIN='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
export PYTHONPATH="$PWD/backend:$PWD"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/his-b1-pycache
bash scripts/acceptance/run_platform_acceptance.sh
bash scripts/test-all.sh
```

本轮没有成功创建测试库，因而没有本轮创建的数据库待删除；也没有访问/写入生产库。当前沙箱无法查询 pg_database 核实目标名称是否原已存在，不应据此声称已删库。恢复本机网络执行能力后应换一个新名字的 `*_test` 库完成真实测试，用后确认测试连接退出，再仅删除该次创建的库。需要时临时软链主仓 agent-runtime/node_modules，用后删除；本轮后端在 bootstrap 前失败，未创建该软链。frontend/node_modules 的临时主仓软链在检查后删除。

本轮没有重启服务、调用模型、SSH 或写 pharmacy_review；没有碰原有未跟踪 `.codex-out/`。真实电子/扫描 PDF 的私有原件回放未执行；不能声称旧 PDF 全部后端/真实材料行为已验证不变。

## 本机部署后的验证步骤（本轮未执行）

先在允许本机 socket 的执行环境补齐上述测试及旧 PDF 基线/回归；全部通过后，再单独授权部署。以下只描述部署后的验证，不是本轮的生产写入授权。

1. **建表与核对**：在授权目标库查询 pg_available_extensions/pg_type，决定 vector；有安装文件但未激活时先 `CREATE EXTENSION IF NOT EXISTS vector`。使用该部署的明确 PG_DSN、隔离 STORAGE_ROOT 和已有初始化路径运行 `init_pg_tables()` 两次；只查 information_schema/pg_constraint 的列名、类型、默认、NOT NULL、FK 和 convalidated。不输出患者行。核对本报告两表字段；无 vector 时确认 embedding 确实省略，并把实际决定补到部署记录，供同事对齐。
2. **灌样例（仅授权验收目标）**：SQL 保留在 `~/.yxdp2/his-samples/`；DSN 文件在仓库外。运行 `"$PYTHON_BIN" scripts/import_his_sample.py --sql-file /private/path/to/private-sample.sql --target-dsn-file /private/path/target-dsn.txt`，其中 SQL 必须实际位于该私有样例目录。脚本只做两表 INSERT；空目标一次应写入 208 行。重复灌同主键会失败并回滚，不能拿它当同步器；不得用清空来源表解决冲突。本轮没有执行此命令。
3. **读入**：已部署的后端和既有 patient_record_worker 就绪后，用 member/admin 标准账号打开病历中心→院内病案，按病案号/就诊日期筛选，核对明细数量、最近读入时间；点读入，跳转现有确认页。没有姓名/正文列；viewer/chat_first/停用账号应被拒绝。后端 POST 选择只接 source_record_id，不能接受 owner、外部 raw 或 full。
4. **确认身份**：点击候选“查看原始字段”，核对 `/info/...` 与精确版原件；下载 JSON 对照原始行。未证明 visit_date 是入院日，因此不自动填入院日期；需要追加到既有就诊时按原流程提供确认依据。确认成功后仅显示进度/原件，version 无物理页，不发 PNG/crop/page 请求，无运行能力入口。
5. **转录/冻结**：等待进度转为全部明细处理完成；5 个空病案也应保留原件、显式 0 明细。核对 document_parse_runs 的快照策略及 manifest/hash，全单元拼接逐字等于冻结正文；无 document_parse_pages、PDF batch、结构/事实/索引待办。只输出匿名样本序号、数量及错误码。
6. **复用/权限/恢复**：重复读入相同来源应返回同 version_id；由同事在验收目标改一条源行后用新操作读入才产生新版，旧版原件不变；另一 owner 形成独立资产。仅在授权测试库模拟 lease 过期/三次失败/人工重试，验证重试同操作同版本、旧租约不能发布、作废版本不被恢复。确认后 default_readable_version_id 仍为空或沿用已有 PDF 默认；问答/skill 绑定快照返回 not-readable。
7. **旧 PDF**：继续使用原 PDF 上传入口执行对应基线与前端回归；原件 MIME、页图、候选/确认、默认版本、历史报告及实际私有材料回放分别记录证据。只有离线/真实 PG/必要私有回放门槛关闭后才能改为 READY。

剩余阻断是验证环境与未执行的真实 PG/后端回归；批 2–4 的能力继续留在原计划中，本批不实施。

## 续修结果

**READY：本轮指定命令按顺序全部退出 0。** 上文保留上一轮冻结报告。本轮没有修改批 2–4 能力。全量 `test-all.sh` 仍有仓库原有的 81 项可选/退休场景跳过，不能宣称全量零跳过；本轮没有新增 skip、将失败改成 skip、删除测试或放宽断言。新增模块、批 1 旧模块、平台验收与前端均零跳过。

### 原始 9 个失败：同一生产代码根因

按用户命令真实复现：28 项，failures=4、errors=5。直接调用 `import_snapshot` 并检查异常链，得到 PostgreSQL `CheckViolation / ck_files_storage_status`：新原件 INSERT 写入 `present`，既有平台存储合同仅允许 `available/missing/unknown`。该异常被入口转换为 `422 HIS_READ_FAILED`。

修复 `backend/app/services/patient_record_snapshots.py:import_snapshot`，已落盘的本地原件使用现有 `available` 状态。不修改 CHECK、不新增状态，不跳过或修改这 28 项的任何断言。原始失败逐项对应如下。

| 用例（SnapshotImportTests） | 表现与根因判定 | 修法 |
| --- | --- | --- |
| `test_source_is_read_in_one_repeatable_read_read_only_transaction` | 返回 422；原件 INSERT 违反存储状态约束，不能据此认定只读事务有错。 | 改用 `available`；原来的 isolation/read-only 断言保持。 |
| `test_repeatable_read_freezes_detail_change_between_selects` | 返回 422；同一约束错误，冻结内容检查尚未走到。 | 同上；仍在两个 SELECT 之间真实更新测试来源行，并要求旧正文被冻存。 |
| `test_parallel_reads_make_only_one_owner_version` | 两个请求均 422；同一约束错误。 | 同上；并发请求和单版本计数断言保持。 |
| `test_reuse_changed_rows_owner_isolation_and_original_freeze` | 首次读取即 422；同一约束错误。 | 同上；幂等冲突、owner 隔离、原件和 MIME 断言保持。 |
| `test_expired_leases_fenced_three_attempts_and_manual_retry` | 错误响应没有 `data`，测试报 KeyError；上游同一 INSERT 失败。 | 修生产入口，保留真实租约过期、三次尝试和人工重试流程。 |
| `test_failure_audited_retry_empty_void_not_restored` | 空来源的成功读入没有 `data`；即使无明细也需登记原件，仍触发同一约束。 | 修生产入口，保留失败审计、0 明细、作废后复用但不恢复断言。 |
| `test_private_library_supplement_reset_and_pdf_upload` | 没有 `data`；资产未建立，后续隔离检查尚未执行。 | 修生产入口，保留 library/supplement/reset/PDF 检查。 |
| `test_source_channel_pair_and_not_ready_binding` | 没有 `data`；资产未建立。 | 修生产入口，保留来源通道配对和 not-readable 拒绝。 |
| `test_transcription_manifest_identity_confirmation_not_readable` | 没有 `data`；转录与确认流程尚未执行。 | 修生产入口，保留全文逐字、无页单元、manifest、身份确认及默认可读为空断言。 |

首次修正后 28 项全部通过。完整测试进一步暴露的错误也逐项处理，未以跳过规避。

### 后续暴露问题与修法

| 问题 / 用例 | 判定依据与根因 | 本轮修法 |
| --- | --- | --- |
| 平台首跑 20 项跳过 | 默认 `~/.yxdp2/prp-real-evidence` 不存在；真实 OCR/PDF 和药物快照已在私有归档中。脚本虽输出“通过”，仍因 skipped 返回 1，不算验收通过。 | 以归档 transcript 的 `file_hash` 核对三份私有 PDF；在 `/tmp/hisb1-private-replay` 建软链，每个实际文件解析到 `~/.yxdp2`。使用现有 `PRP_REAL_EVIDENCE_DIR`、`PRP_REPO_FIXTURES_DIR`；不改私有路径校验、不造夹具、不复制病历进仓库。 |
| `test_numeric_conflict_never_replaces_native_values` | `NameError: S1`；测试已迁移到 `sample(number)`，唯此处仍引用已删除常量。 | 使用同一真实原件解析器 `sample(1)`；数值、质量与表格冲突断言原样保留。 |
| `test_dispatch_queue_and_worker_isolation` | 断言 cron 数量为 2，实际为 3；批 1 已增加必要的 `dispatch_snapshots`。 | 改为精确核对三项名称集合，保留作业名唯一、专用队列、max_jobs=1、超时小于租约和 enqueue 队列检查。不是接受任意更多 cron。 |
| `test_old_42_thick_rows_decided` | 所选旧快照有 131 行但粗括号 0 行；既有 v4 冻结快照及 manifest 保留了 42 行。 | 仅改本轮环境的夹具路径到 `snapshots/v4`；不改测试、数据或 42 行断言。 |
| `StartupDdlLockTests.test_a_latest_database_skips_patient_record_ddl`、`test_c_reader_does_not_block_latest_initialization`，以及后续锁等待 | 新快照迁移每次启动无条件 ALTER/VALIDATE/CREATE INDEX；IF NOT EXISTS 不能避免 ALTER 申请表锁。最新库重复初始化仍执行 DDL，并被读事务阻塞。 | `database_pg.py` 复用 `_ensure_schema_ddl` 与 `_execute_additive_migration`：已存在列、可空页、索引、约束直接跳过；仅对未验证约束执行 VALIDATE，使用既有 savepoint/有界锁重试。新建/旧库迁移、非法数据拒绝语义保持。首轮全量因此中断，不计通过；DDL＋快照迁移 11 项真实 PG 复核通过。 |
| `FactReplayTests.test_scan_lab_numeric_values_are_copied` | 真实输出同时含 3 条合法 `basic_info(name/value)` 和 `lab_result`；所有 lab_result 均有 result。原测试把 basic_info 当数值事实索引，报 KeyError。 | 测试限定 `dimension=lab_result`，仍强制原数值 `58.80 U/L` 与 `133.20 ↓`，不更改生产提取器，不把必填 result 改为可缺省。 |
| `BoundedCandidate.test_saved_real_answer_bodies` 的 Q05-r1/r2、Q07-r1/r2、Q10-r1/r2、Q24-r1/r2、Q20-r2 共 9 个 subTest | `/tmp` 暂存入口未连接 `p2-sourceqa-degrade`，路径解析不到私有归档，触发原有私有路径拒绝。 | 增加指向原归档同名目录的临时软链；9 份原答案仍经严格路径校验、完整拼接、引用及分段上限检查。 |
| `BlankPageAndFormTests.setUpClass` | 同上，未连接 `m2a-real/s3.json`。 | 增加原归档 `m2a-real` 目录软链；保留真实空白页与文书范围检查。 |
| `PolicyTests.test_all_registered_keys_are_covered_and_new_keys_fail` | 本批 reset 已注册两项依赖，但目录的显式覆盖清单没有对应键，fail closed 报 uncovered。 | 在现有离线编译器 `NEW_CODE_KEYS` 登记 `artifact_paths.patient_record_snapshots` 和 `patient_record_snapshots.version`，生成对应 `support` 记录并引用本批计划；不增加授权、调用能力或放宽未知键拒绝。生成 JSON 只增加两项 decision 和两项 support target。 |

全量首个完成的失败结果为 13736 项、errors=12、skipped=81、退出 1；HMAC 阶段未执行。上表最后四类错误对应的四个模块修后共 30 项通过，无失败/错误/跳过。后续以最终顺序重跑为准。

### 最终命令与隔离结果

最后一次顺序执行使用下面的环境；Python 为 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`。日志前缀 `/tmp/hisb1-resume-closure-`；阶段退出记录为 `/tmp/hisb1-resume-stages.log`。以下每条均实际完成，未将前面失败/中断的运行计为通过。

```bash
export TEST_PG_DSN='postgresql://postgres:postgres@127.0.0.1:5432/hisb1_resume_20261008_1037_test'
export PYTHON_BIN='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
export FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules'
export PYTHONPATH="$PWD/backend:$PWD"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPYCACHEPREFIX=/tmp/hisb1-resume-pycache
export PRP_REAL_EVIDENCE_DIR=/tmp/hisb1-private-replay
export PRP_REPO_FIXTURES_DIR=/Users/ryan/.yxdp2/prp-phase3-gold/snapshots/v4

"$PYTHON_BIN" -m unittest backend.tests.unit.test_his_snapshot_contract backend.tests.unit.test_his_snapshot_import_pg backend.tests.unit.test_his_snapshot_migration_pg -v
"$PYTHON_BIN" -m unittest tests.unit.test_patient_record_api tests.unit.test_patient_record_identity tests.unit.test_patient_record_identity_fixb -v
bash scripts/acceptance/run_platform_acceptance.sh
bash scripts/test-all.sh
cd frontend
npm run test:patient-records
npx --no-install tsc --noEmit --incremental false
```

`PRP_REAL_EVIDENCE_DIR` 当时为临时软链目录：samples/s1–s3 指向 hash 与私有归档 transcript 一致的原 PDF；另有 `emr-probe-2026-09-26`、`m2a-real`、`p2-sourceqa-degrade` 指向原私有归档目录。每个文件经过现有 helper 的 resolve 校验，仍落在 `~/.yxdp2`。这些链接已清理，复跑需要按相同 hash 重新建立，不能用空目录或合成正文代替。前端使用依赖软链及用户指定 node_modules，不安装依赖。

| 顺序 / 实际命令 | 输出摘要 | 退出 / 日志 |
| --- | --- | --- |
| 1. 上述三个快照模块 | Ran **28**；failures=0、errors=0、skipped=0；4.366s。 | 0；`/tmp/hisb1-resume-closure-modules.log` |
| 2. 第 8 节批 1 的三个相关旧模块 | Ran **42**；failures=0、errors=0、skipped=0；9.270s。 | 0；`/tmp/hisb1-resume-closure-old.log` |
| 3. `scripts/acceptance/run_platform_acceptance.sh` | **1413**；失败=0、错误=0、跳过=0；342.448s。包括新增 28 项和登记的旧 PDF/来源隔离回归。 | 0；`/tmp/hisb1-resume-closure-platform.log` |
| 4. `scripts/test-all.sh` | unittest Ran **13738**；failures=0、errors=0、skipped=81；实际通过 **13657**；866.144s。随后 HMAC pytest **3 passed**，0.13s；完整脚本到达 `All test suites complete`。 | 0；`/tmp/hisb1-resume-closure-all.log` |
| 5. `npm run test:patient-records` | TAP 合计 **62**，pass=62、fail/cancelled/skipped/todo=0；另有 Chat、Picker/Chat、S4 自执行检查与 **7** 项 authoring DOM 合同通过。 | 0；`/tmp/hisb1-resume-closure-frontend.log` |
| 6. `npx --no-install tsc --noEmit --incremental false` | 无类型错误，错误日志为空。 | 0；`/tmp/hisb1-resume-closure-tsc.log` |
| 补充定位复核：DDL 锁＋快照迁移 | **11** 项通过，0 failure/error/skip；4.932s。 | 0；`/tmp/hisb1-resume-ddl-fixed.log` |
| 补充定位复核：最后四个错误模块 | **30** 项通过，0 failure/error/skip；23.196s。 | 0；`/tmp/hisb1-resume-full-errors-fixed.log` |
| 收尾 `git diff --check` | 无空白错误。 | 0 |

全量脚本原有 81 项 skipped 的原因与数量如下；没有把本轮报错用例留在其中，也没有修改这些门禁。

| 既有门禁类别 | skipped 数量 |
| --- | --- |
| 未开启额外 PG 集成/专用 DSN：RUN_PG、DEFAULT_AGENT_KB_RETRIEVAL、KB_REPAIR、LLM_MODEL_SWITCH、SKILL_ASSET_IMPORT、ISOLATED_GROUNDED_AUDIT、MODEL_REFERENCE、RUN_DB、LIBRARY_PR1、LIVENESS、RERANKER、SKILL_REGRESSION_SUITE | 61 |
| 已退休的旧 Python Default Agent 与 direct Skill authoring 合同 | 12 |
| 缺少其它私有捕获/真实 sanity/冻结 L7/历史 private.json | 4 |
| 未指定编译后的 Node review projector | 1 |
| 当前执行权限不提供 `ps lstart` 的真实跨进程 metadata | 2 |
| 未开启真实 Docker sandbox image smoke，未满足 daemon/image 门禁 | 1 |
| 合计 | **81** |

### 隔离、清理与本轮改动范围

- 独立测试库为 `hisb1_resume_20261008_1037_test`；未写 `pharmacy_review`，未访问分析库 `mda_sample_20261008_test`。没有从应用库复制患者数据。四条后端最终命令的持久隔离日志仅记录该测试库名，外网/应用 Redis/Qdrant 端口拒绝日志均为 0 条。日志保留于 `/tmp/hisb1-resume-isolation-closure-{modules,old,platform,all}/`。
- 每个 Python 测试进程使用 bootstrap 的临时 storage 和私有 Redis，未使用运行中 6379/6333。测试进程退出后，删除前确认目标测试库连接数 **0**；随后仅 DROP 本轮目标库，并查询 `pg_database` 证明其不存在。没有强制终止数据库连接。证据：`/tmp/hisb1-resume-cleanup.log`。
- 测试库未注册 vector 类型，`mda_medcase_data.embedding` 确实省略；没有安装扩展或更改业务库。此事实只适用于本轮独立库，部署目标仍需单独核对。
- `backend/.venv`、`frontend/node_modules`、`agent-runtime/node_modules` 三个临时软链逐个核对目标后删除；临时私有回放链接、PDF 映射文件与诊断脚本已删除，原 `~/.yxdp2` 文件未改动。测试日志留在 `/tmp`，未把病历正文或身份写入本报告。
- 本轮生产改动仅为存储状态、快照迁移的目录检查/有界 DDL，以及两个已有 reset 依赖的目录登记（含离线编译器与生成 JSON）。测试修正仅三处：真实 PDF 解析器引用、精确 cron 名集合、数值事实的 dimension 选择。原有 dirty/untracked 工作保留，未清理 `.codex-out/`。
- 没有重启应用服务、调用真实模型、SSH、选择或路由至禁用模型、commit/push。前端证据为 DOM 与类型检查，不宣称实际浏览器或部署联调。停止于本轮指定验收和清理，不启动批 2–4。

### 合并时调整（Claude）
默认离线验收不得依赖仓库外私有病历资料（脚本把 skipped 计为失败）。以下 6 个旧 PDF 回归模块需要 `PRP_REAL_EVIDENCE_DIR` / `PRP_REPO_FIXTURES_DIR`，已从 offline_manifest 默认组移出，改为私有回放命令，在接入改动涉及旧 PDF 链路时于本机单独执行：

    PRP_REAL_EVIDENCE_DIR=<私有回放目录> PRP_REPO_FIXTURES_DIR=$HOME/.yxdp2/prp-phase3-gold/snapshots/v4 \
      backend/.venv/bin/python -m unittest tests.unit.test_patient_record_pages tests.unit.test_patient_record_processing \
      tests.unit.test_patient_record_reading tests.unit.test_patient_record_structure tests.unit.test_patient_record_search_table \
      tests.unit.test_patient_record_medication_projection -v

本批续修已按此方式实跑通过（见上文最终命令）。
