# M5-A 后端交付

基线 `7ec49430153ec4b50ce52a8eb80ffe190d104a5b`，分支 `feat/patient-record-center-phase1`。未 commit、push、切换分支；未改前端、读取 .env、连接 prp_dev、启停服务或调用真实模型/OCR。

## 1. 现状和变更

实施前逐项清单见 `inventory.md`。

**复用**：每次上传创建版本、同请求幂等；身份确认的 new/append；版本绑定的原件/页面/目录/表格/事实/搜索；版本作废与恢复、整条作废及生命周期事件；上传人/管理员 ACL、viewer 只读、chat_first 拒绝。

**新增/修正**：

- `patient_record_versions.py`：明确版本选择、合并 ID 解析、成员版本聚合、处理状态、确认身份匹配。
- `encounter_merges`：保留原始关联的有向合并记录。由既有 `metadata.create_all(checkfirst=True)` 路径建表及索引；没有增加启动时无条件 ALTER/重建索引。
- 默认读取入口、候选接口、合并事务；列表隐藏已合并来源；目标聚合全部来源版本及号码；整条作废覆盖聚合后的全部有效版本。
- 原身份确认候选解析到合并目标及其 revision；不再建议追加到已合并来源。
- 成功页面丢失 artifact_path 时明确 409，避免返回空内容冒充成功。
- reset 登记 M4 保护项；病历对象误入待删除集合，或与已登记的病历文件/文档/解析/制品引用相交时，计划 `ready=false`，包括作废版本。

## 2. 界面接口契约

统一前缀：`/api/v1/patient-records`。成功为 `{success:true,data:...,error:null}`；错误为 HTTP 状态和 `detail`。响应均 `Cache-Control: private, no-store`。

**读权限 R**：工作台 viewer/member/admin；非管理员仅自己的上传。无权资源返回 404。**写权限 W**：工作台 member/admin，上传人或管理员。所有接口先拒绝 chat_first（403）；viewer 写入返回 403。

| 方法、路径 | 权限 | 请求关键字段 | 返回关键字段 |
|---|---|---|---|
| POST `/uploads`（已有） | W | multipart `file`，Header `Idempotency-Key` | `version_id,encounter_id,upload_sequence,created_at,file_sha256,revision,processing,idempotency_key` |
| POST `/versions/{vid}/identity-matches`（复用，适配合并） | W | `revision,action,values:[{field,value}]`，使用确认请求结构 | `items:[{encounter_id,revision,matched_by,conflicts}]`；ID/revision 为当前合并目标 |
| POST `/versions/{vid}/identity-confirmation`（已有） | W | `revision,action:new/append,values,modification_basis`；append 增加 `encounter_id,encounter_revision` | 版本信息；append 指向已合并来源时报 409 |
| GET `/encounters`（增强） | R | `status=active/voided`（默认 active）、`uploaded_by`（管理员）、`limit,offset` | `items,total`；排除合并来源，目标按聚合版本有效性分类 |
| GET `/encounters/{eid}`（增强） | R | 无 | `encounter_id,resolved_encounter_id,redirect_required,revision,resolved_revision`；三个版本指针、聚合计数、号码、voided |
| GET `/encounters/{eid}/versions`（增强） | R | `status=active/voided` 可省略，省略返回全部 | `items,total,resolved_encounter_id`；包含合并来源版本 |
| GET `/versions`（增强） | R | `status` 默认 active、管理员 `uploaded_by`、`limit,offset` | `items,total`；包含待确认上传 |
| GET `/versions/{vid}`（增强） | R | 无 | 版本信息、页数；原件缺失明确 404 |
| GET `/encounters/{eid}/read-version`（新增） | R | 可选 `version_id` | `version_id,encounter_id,resolved_encounter_id,redirect_required,voided,content_base_url` |
| GET `/encounters/{eid}/merge-candidates`（新增） | R | 无 | `items` 可合并，`hints` 仅冲突提示；候选 `encounter_id,revision,source_revision,can_merge,evidence,conflicts,hospital,source,display_summary` |
| POST `/encounters/{source}/merge`（新增） | W | `target_encounter_id,source_revision,target_revision,reason`（非空，最多 2000 字符） | `merge_id,source_encounter_id,target_encounter_id,source_revision,target_revision,created_at,target`；返回 revision 是提交后的值 |
| POST `/versions/{vid}/void`、`/restore`（已有） | W | `revision` 为版本 revision | 原版本信息、新 revision；不重新处理 |
| POST `/encounters/{eid}/void`（增强） | W | `revision` 为目标就诊 revision | 目标详情；实际影响聚合后的全部有效版本 |

版本信息新增：

- `is_valid`、`voided`、`is_default`；`resolved_encounter_id`（已确认版本）。
- `processing.recognition`：`status` 为 queued/running/success/partial/failed/missing，另含 `total_pages,processed_pages,success_pages,failed_pages,pending_pages`（missing 时没有计数）。
- `processing.directory`：`status`、窗口/文书进度和错误；`processing.classification`：`status,completed,total,failed,error_code`，复用 M3/M4 已存状态。
- `processing_status` 为识别状态；版本列表不返回内部 generation_id/batch_id，不提供整理批次选择。
- `upload_sequence` 保持原就诊中的序号，合并不重编号；跨来源时需结合 `encounter_id` 展示。`version_id` 才是版本唯一键。聚合列表按上传时间排序。

**界面读取顺序**：打开就诊时调用一次 `read-version`；把返回的 `version_id` 固定到 URL/页面状态。后续分页、表格、事实和搜索只调用该版本的接口，不重复解析默认版本。用户主动换版才更换该值。

已有内容接口继续使用明确版本：

| GET 路径（均 R） | 关键请求/用途 |
|---|---|
| `/versions/{vid}/original` | 原 PDF |
| `/versions/{vid}/pages/{n}.png` | 原页图 |
| `/versions/{vid}/pages` | 可选 `parse_run_id,filter,limit,offset` |
| `/versions/{vid}/pages/{n}/content` | `view=reading/all`；可选 `parse_run_id`；包含表格行与稳定 unit_id |
| `/versions/{vid}/pages/{n}/crop.png` | `unit_id`，可选 bbox，必须符合已保存表格范围 |
| `/versions/{vid}/documents`、`/documents/{document_id}` | 文书目录/正文；可选 `parse_run_id` |
| `/versions/{vid}/facts/summary`、`/facts` | 可选 `parse_run_id`；事实列表支持 `dimension,page,page_size,needs_review_only` |
| `/versions/{vid}/search` | `q,page,include_other_text`；返回同版本来源 |
| `/versions/{vid}/progress` | 已保存进度；可选 `parse_run_id` |

历史版本每次重新鉴权。显式读作废版本允许，响应标注 voided；不自动跳到其他版本。页面尚在处理与已成功但制品缺失区别处理；后者 409 `PAGE_ARTIFACT_MISSING_OR_CORRUPT`。绑定不存在/跨版本时 404；指定文书不存在 404；不会回退最新版本。

## 3. 默认版本

- `latest_uploaded_version_id`：最新上传，包含作废记录，用于展示上传历史。
- `latest_active_version_id`：最新有效上传，不要求处理完成。
- `default_readable_version_id`：最新有效且第二层可读的上传。按 `created_at` 排序，同时间用原就诊 ID、上传序号、版本 ID 确定稳定顺序。
- 可读：绑定的文档/文件/哈希/解析策略一致；解析状态 success 或 partial；所有登记页已到终态，至少一页成功/低可信度/疑似空白且有制品路径。partial 的失败页仍显式提示。queued/running/failed 不替代旧可读版本。
- 目录和分类信息可以尚未完成；不会因为分类处理再生成用户版本。
- 作废新版后选择旧有效可读版；全部不可读时指针为 null，默认入口返回 409 `NO_READABLE_VERSION`。显式 version_id 不要求可读，可查看原件和进度，但必须属于该合并组。
- API 从持久化版本和页面状态实时计算，不信任旧缓存指针。数据库原有两个指针仍受“本就诊版本”外键约束，保留为本地缓存；合并后的权威成员集合由合并表提供，因此不搬动版本去迁就缓存外键。

## 4. 合并规则和事务

- 仅双方同上传人、有效确认版本、同医院**或**同来源。管理员也无跨上传人例外。
- 每对确认记录独立比较全部已确认号码：病案号+住院次数优先，其次住院号；不跨上传版本拼出身份。姓名不参与匹配。
- 匹配号码对应的住院次数/入院日期冲突时进入 hints，并禁止提交；只有病案号但未建立同次住院也仅提示。
- 请求授权后取得上传人级事务 advisory lock，再按 ID 稳定顺序锁双方就诊，重新检查 owner、两个 revision、有效确认身份和合并图。append/作废/恢复共用该写锁，防止候选展示到提交之间发生成员/身份变化。
- 来源和目标必须都是当前根 ID。拒绝自合并、反向合并、已合并来源再次提交；允许 A→B 后 B→C，旧 A 解析到 C。并发使用旧 revision 的后提交者返回 409；失败事务不留下合并记录或 revision 更新。
- 一个事务写入 merge_id、双方原 ID、确认人、理由、双方提交前 revision、确认记录/版本证据和时间；双方 revision 加一。
- 版本、号码、原上传序号、确认记录、事实、来源、文件/制品不搬移、不改写。目标只聚合版本列表；每次内容读取仍选一个版本，不混合事实、不去重、不拼 PDF。
- 旧就诊详情返回 `redirect_required=true,resolved_encounter_id`，由界面处理重定向。原版本链接继续直接回放。
- **一期不做合并撤销**：计划未要求；恢复仅针对作废版本，不是拆分已合并就诊。恢复使用原 ID、哈希及进度。

## 5. 保护

既有保护原件、文档身份、解析结果、页面制品、原响应、历史制品、文书制品。本次增加事实批次、工作项、事实及来源、覆盖统计/失败记录/页面覆盖信号、`patient_record_facts/{generation_id}/calls.jsonl` 录制文件、合并记录。

保护没有 active 状态过滤，作废和旧批次均保留。reset 的待删除对象带病历标记，或与已声明保护的文件 ID、文档 ID、解析 ID、制品路径（含 previous_artifact）相交时，阻止生成可执行计划。

真实测试库验证：管理员也无法通过 KB 文件删除/重新解析入口操作病历；作废前后恢复保持 ID/哈希/进度；基于真实版本、事实批次、页面和录制文件的 reset 清单 disposition 为 preserve，字节与记录不变。

**边界**：现有 `document_rag_reset.py --execute` 本来就拒绝物理执行，仓库没有可用于本任务的物理 reset adapter。本次验证 reset 保护登记、污染阻断和 dry-run 契约，不声称执行过真实物理 reset。M5.4 的三份样例浏览器验收未执行，留给界面任务。

## 6. 验证证据

- `tests-before.log`：首批 8 项，6 failures + 1 error；缺失合并接口/默认规则为预期红灯，已有历史缺失读取通过。
- `protection-before.log`：新增保护项及成功页面制品指针缺失的红灯。
- `alias-before.log`、`multiple-identifiers-before.log`：合并后身份候选、多个确认号码的红灯与补齐依据。
- `reset-overlap-before.log`：无 owner 标签的待删文件仍与病历引用相交却 ready=true 的红灯。
- `patient-record-tests.log`：病历模块 **325 项通过**（199.210s；该轮之后新增的定向测试单列）。未跑后端全量。
- `m5a-identity-tests.log`：M5-A 和原身份模块 **31 项通过**。
- `m5a-final-tests.log`：最终 M5-A **13 项通过**（11.358s），含真实库并发、回滚、非空事实与重复事实保留、权限、默认选择、旧链接、保护和恢复。
- `reset-final-tests.log`：最终 reset 服务/CLI **14 项** + 真实库保护 **1 项**，共 **15 项通过**（1.872s）。
- `isolation/database-connections.log`、`isolation/nonlocal-attempts.log`：最终定向运行的数据库/外部网络隔离记录：唯一数据库 pharmacy_review_prp_test，非本地网络尝试 0。

测试中的模型输出为固定本地替身，PDF 为本地原生解析；没有真实模型/OCR请求。模块回归中 MuPDF 损坏样例诊断、FACT_SCHEDULE_DEFERRED 故障注入日志、既有连接 ResourceWarning 不代表断言失败。

结论：M5-A 后端 READY；M5 整体浏览器/界面验收未完成。
