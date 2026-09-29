# P2 M1 实施交付

2026-09-27；分支 `feat/patient-record-center-phase1`，基线及当前 HEAD 均为 `32213092ed822c25ff3478eb393a158f27f129cd`。

**实现已交付；验收 NOT READY：标准后端模块测试被沙箱端口权限阻止，真实 PostgreSQL、三份样例直接操作和实际浏览器尚未验收。** 不把隔离单测或 DOM 模拟当成这些证据。

## 1. 共用层与兼容性

- `patient_record_access.py` 接管就诊／版本权限、文件／解析绑定、页产物哈希检查、页视图和全页搜索遍历。原 API 保留同名内部别名，HTTP 参数、权限状态码、默认阅读视图、搜索每页 20 条与严格读取错误保持原行为。
- 新工具复用同一层，通过 `physical=True` 搜索物理单元；原文也按物理单元读取，避免阅读视图合并表格／文字后找不到原始分类来源。旧 API 默认仍用阅读投影。
- 表格展示的 500 行限制没有扩大。新工具搜索／读取完整 HTML 行及原生 rows；原生表格的 bbox 等序列化结构数据不作为病历文字搜索。
- 分类存储只增加内部 `generation_id` 参数。旧 API 不传时仍查当前已发布批次；新工具固定一个曾发布的批次，后续变成 superseded 也不换批；逐类别全部遍历后再按传输游标切片。
- 旧页读取 12 项、旧搜索 4 项回归通过，包含记录过的样例转录回放。它们不是实际服务端到端验收。

## 2. 工具契约

公共 Python 入口均为 `(conn, session_id, user, **params)`，统一进入 `execute_tool`。`user` 由调用方服务端认证获得，网络输入不能指定身份、就诊、版本或解析 ID。四个工具均不调用模型。

共用输入：`binding_revision`（必填）、`qa_run_id`（继续同轮）、`cursor`、`page_size`；未知字段拒绝。共用输出：`tool/qa_run_id/tool_call_id/binding_id/binding_revision/encounter_id/version_id/parse_run_id/request`。

| 工具 | 特有输入 | 实际输出与界限 |
|---|---|---|
| patient_record_overview | 无 | `encounter/page_count/dimensions/directory/classification_status/classification_batch_status/generation_id/failed_pages/unfinished_pages/low_confidence_pages/notice`。只呈现原值和计数，不生成病情总结。 |
| patient_record_list_records | `category` | `items/total/next_cursor/status/dimensions/classification_status/generation_id`。每项保留 `fields/normalized/quality/occurrence_id` 等存储字段，全部 `sources` 转为统一出处。默认 100，最多 200；类别内部全量遍历。无批次返回 `classification_unavailable`、`total=null`。 |
| patient_record_search | `keywords/include_other_text` | `items/total/next_cursor/status/unsearched_pages/notice`。命中含关键词、块／页、字符位置、snippet、表示类型、文书、质量与 source。最多 24 词、每词最多 100 字符，每页最多 100 命中；批量词共享一次页读取，所有页都扫描；失败页与零命中分开。 |
| patient_record_read_original | `source_ref` 或 `page_no/unit_id/representation`，以及 `continuation` | `items/continuation/status`；项目含 `text/source/quality/coordinates/structure_defect/table_header/header_source/adjacent_units/usage_restrictions/notice`。页读取逐一遍历物理单元；同单元长文续读不截尾。续读指针是服务端已发出的出处 ID。 |

原文上限用 **8000 UTF-8 字节的保守 token 上界**，并从该预算扣除重复表头；没有把 8000 汉字冒充 8000 token，也没有下载 tokenizer 或选模型。只在真实 `th` 表头且结构无缺陷时附重复表头，不能确定时给原页入口，不猜错位格子。

统一出处字段：

- 必有：`source_ref/qa_run_id/tool_call_id/encounter_id/version_id/parse_run_id/upload_document_id/page_no/unit_id/representation/start/end/excerpt/quality/original_page_url/returned_to/content_hash/citation_eligible/returned/returned_at`。
- 按来源附加：`record_document_id/generation_id/occurrence_id/atom_id/row_no/cell_index/field_spans/match_start/match_end/next_location`。
- 上传 document ID 与切分文书 ID 分字段；页码从 1 开始，字符区间为左闭右开。
- `patient_record_returned_sources` 保存精确摘录与哈希。先暂存，最终权限／快照检查成功且出现在返回结果中的凭据才标 `returned=true`。
- 搜索、分类出处 `citation_eligible=false`；必须经原文工具读取才具事实引用资格。校验重查当前绑定／权限／生命周期，再核对本轮、接收人、身份字段、字符子区间、哈希和逐字摘录。不能用上一轮或数据库中仅存在的材料替代。
- 表格覆盖函数只接受 `(version_id,parse_run_id,unit_id,row_no)`；每个非空格子的归一化值均被同一行 field_spans 明确表达，且上下文已给出才允许跳过。采用精确值匹配，避免 `10` 被 `100` 错误覆盖。叙述文字永不跳过。M1 未将此函数接入消息流程。

## 3. 绑定与消息入口

- 表：`database_pg.py:3946` 的 `chat_patient_record_bindings`，字段 `binding_id/session_id/encounter_id/version_id/bound_by/revision/is_bound/created_at`；另有 `patient_record_qa_runs` 和出处表。沿用 SQLAlchemy checkfirst 建表；补字段走 `_ensure_schema_ddl` 的存在检查。
- `patient_record_chat.py:37`：锁会话，检查无消息、读取权限、合并别名归属、有效版本与转录可读性后绑定。作废版本不能新操作，历史仍重新授权后可看。取消绑定保留递增修订号，避免旧标签页通过取消／重绑后的同号检查。
- `chat.py:5206`：PUT 绑定；GET 当前绑定／新版信息、DELETE 取消绑定；历史和来源各有受权限保护的读取入口。
- `chat.py:1296`：`patient_record` 创建在普通 pi 创建逻辑之前，使用 Python 会话，不创建 Node 会话。
- `chat.py:4300`：消息归属检查后先分流病历；`pi_ordinary` 检查在 `4324`。病历操作在线程执行，完成后以既有 data-stream v1 返回 `patient_record_result`（含 message_id 和 qa_run_id）。
- 直接操作、消息和凭据使用同一个事务提交；client_message_id 重试回放持久化结果，参数冲突拒绝。自由文本明确返回“病历问答将在下一步开放”。附件、KB、skill 以及其他问答模式均拒绝。
- 前端：新任务／普通空会话输入入口与附件选择平级；已有消息时另建病历会话。`PatientRecordChat` 独立呈现固定识别号与版本、四种原始记录卡、分页、原页、作废提示、新版新建对话。点击出处先重新授权来源，再加载该固定版本原页。

## 4. 验证结果

| 检查 | 结果 |
|---|---|
| 先写后端测试，标准启动 | 端口限制，尚未加载业务用例，见 red-backend.log。 |
| 先写前端测试 | 标准 tsx IPC 被禁；使用 node --import tsx 后确认缺实现而失败，见 red-frontend-no-ipc.log。 |
| 禁止 socket／DB 的独立后端回归 | **62/62 通过**：新增 M1 25 项、原页读取 12 项、搜索 4 项、chat 服务／schema／流格式 21 项。见 offline-unit.log、run-offline-unit.py。runner 仅绕过会启动服务的统一 fixture，引入禁止连接／绑定的守卫，不连接任何数据库、不读 .env。 |
| 新增 PostgreSQL 集成测试 | 写好 **3 项**，包含五种身份、pi 关闭、固定绑定、消息幂等、混合输入拒绝、作废恢复、历史权限及取消重绑修订；本环境未执行。 |
| 指定病历模块命令 | 已执行，**4 个发现阶段导入错误，0 个业务测试执行**；隔离 Redis 申请 127.0.0.1 端口时报 `PermissionError: Operation not permitted`。见 patient-record-module.log。未跑后端全量。 |
| npm run test:patient-records | **16 个文件全部通过**：现有 51 个 node:test 用例，加新增契约脚本 10 项断言与选择器／病历会话 DOM 脚本。见 patient-records-final.log。 |
| npm run test:phase0-capabilities | 通过；75 条路由登记检查、能力／开关／侧栏脚本及 8 个 node:test 用例。见 phase0-standard.log。 |
| npx tsc --noEmit -p tsconfig.json | 通过，tsc.log 为空。未修改已有 tsconfig.json 外部改动。 |
| chat 前端回归 | 11 个现有测试文件通过：first-turn、pi API、pi DOM、ChatInputArea、task-first、统一 KB 入口、文档问答、证据展示、DocumentGroundedAnswer、受控摘录、复制。标准 pi 脚本因 tsx IPC 受限，使用相同文件的 node --import tsx 执行。枚举会话类型的旧断言增加 patient_record，默认 chat 保持不变。 |

## 5. 尚待验证／风险

1. **Now 待验证**：Claude 在允许本机端口的环境运行指定病历模块，确认 PostgreSQL 新表、外键、事务和并发锁的实际行为；三份固定样例遍历、旧版原页和真实浏览器操作尚未执行。未连接开发库，未启停服务。
2. 每个搜索分页请求仍重扫完整固定版本；保证不漏页，但长病历延迟和内存占用未实测。M1 没有新增缓存或服务。
3. 字符／本轮凭据核验不证明临床语义支持。这里交付原始记录，六步问答与最终语义核验属于 M2；不要将 M1 搜索结果当作已核验答案。
4. 不改变 OCR、M4 内容状态或模型路由。其他任务期间新增的电子版／扫描件验收口径不改变本次工具和绑定范围。

**Later**：M2 六步问答；真实运行／完整交互验收。**Not needed**：pi 网关、向量、skill 混用、新服务、agent-runtime 改动。

未 commit、push、切分支、启停服务；未读 .env、未连接 pharmacy_review_prp_dev、未发出模型请求；未修改 evaluation/phase2 或 evidence/phase1-closeout。其他任务修改的 README／决策／计划及原有 tsconfig 保留。
