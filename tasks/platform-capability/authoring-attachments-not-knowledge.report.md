# 能力随附文件误进知识处理链修复

状态：**READY（工作区实现及指定离线验收完成）**。未提交、发布或改变正在运行的本机服务。

## 目标与范围

只修复 `upload_origin=authoring_form` 的原字节附件上传及资料库显示。完成条件：上传不创建知识文档、不入队、不触发解析/OCR；列表给出中性说明；表单原字节读取、权限、生命周期保持；同一字节仍能显式入库；历史失败记录仅作读取投影；后端、DOM、tsc、平台验收通过且平台零跳过，测试库删除。

工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-assetlib`，分支 `fix/authoring-attachments-not-knowledge`。开始 HEAD 与本地 `origin/main` 均为 `6eec343fe5508fda438bd6e43c58f1e434186541`。原未跟踪 `.codex-out/` 保留，未读未动。已读 AGENTS Decision and Execution Standard、两份优先文档、主仓走查第 17 条。另核对 Skill Creation Protocol：本次修复既有文件运输和显示，不创建/改造业务 skill，不接线新的执行能力，临床硬判 N/A。

## 根因与现场证据

1. `FormPage.tsx` 使用普通资料库上传接口，传 `authoring_form` 来源；旧 `library.upload_library_files` 只用它扩展附件允许类型，保存的来源仍为 `library_upload`。
2. 旧 `document_uploads` 仅排除脚本扩展名。PNG/PDF/MD/DOCX 等能力附件会调用 `create_pending_kb_document` 建立 `pending` 知识文档，再调用 `enqueue_library_ingest → enqueue_canonical_ingest`，进入 canonical worker 解析/分块/索引路径。
3. canonical ingest 的 `_source_path` 在解析前检查支持类型。PNG 不在支持集合，报 `unsupported_source_type: .png`，写失败状态。它不是原文件上传失败，也不是能力目录复制失败。
4. 列表从 `files LEFT JOIN kb_documents` 读取解析、索引、可用性字段；`_attach_latest_ingest_request_fields` 补最新 ingest 状态；`_attach_document_source_qa_summary` 补原文问答状态。前端 `FileTable` 的处理列调用 `ingestStageBadge`，知识列调用 `resolveLibraryDocumentKnowledgeCell`，所以显示“处理失败”和“暂不可用”，并可能叠加目标投影的降级说明。

主库只读证据：`走查样例图.png` 的 file ID 为 `4be69e38-72dc-414f-bbed-ddd80c2b1d0b`，知识文档 ID 为 `b4ad68f2-18cd-45f1-b93a-881f5b55221f`；原文件为 user/active，来源 `library_upload`；知识解析/索引均 failed，错误 `unsupported_source_type: .png`，OCR 页数 0。表单 `d4756b0c-6a3e-4472-bb8d-221b27664d86`（applied）引用它作 `input_sample`。共三次自动 ensure 请求：上传一次、startup repair 两次，均 failed/unsupported_source_type，最后完成阶段为 request_created。没有活跃文档知识绑定。没有写主库、调用 OCR 或重试业务任务。

## 修复与历史兼容

- 新上传将明确来源保存为 `authoring_form_upload`，不按扩展名决定是否入知识链。该来源的 `document_uploads` 为空，跳过知识文档创建、ingest 入队、inline extraction 和 KB worker 警告；原文件存储、返回 file ID、用户范围和 ACL 仍复用原实现。
- “我的文件”保留这个来源。列表新增 `is_authoring_attachment` 读取字段，前端处理列显示中性“能力随附文件”，知识列显示“不进知识库”。原文件物理丢失/不可访问仍显示真实存储问题。
- `authorized_upload/_load_upload` 不改，仍校验当前访问权限、active 生命周期及原文件大小/哈希/身份。跨连接回归核对 PNG/PDF/MD/脚本逐字节一致，归档不可读、恢复可读。
- 不自动入库。原有显式重新处理仍可为同一个 file ID 建立知识文档，此后列表恢复知识状态；相同字节另走普通资料库上传仍生成正常知识文件，不与能力附件跨来源去重。原文件与已生成能力目录不受影响。

**历史来源缺口**：旧代码没有持久 `upload_origin`，不能仅凭 `library_upload`、文件名或表单引用严格恢复上传入口。兼容采用保守的附件用途投影：文件必须为 user/library_upload，确实被所属用户表单的 assets 引用；解析为 unsupported_source_type 失败；不可检索、没有 active parse、没有文档知识绑定；既有 ingest 请求只允许自动 ensure（library_upload/startup_repair）。显式 reparse 或其他人为请求、正常已入库文件、普通解析失败、未被表单引用的文件均保持原状态。主库只读执行该条件，已确认样例符合。

这一规则依据已持久化的附件用途与失败事实，并不宣称恢复了历史上传来源；旧未保存用途、已从表单移除或其他原因失败的文件不能自动判定，保持原记录。曾提出兼容边界选择，未收到回复后按上述保守读取规则执行，不按名称猜测，也不硬编码样例 ID。历史兼容不删除、不更新、不修复知识和 ingest 记录；测试比较列表读取前后完整知识行与请求行一致。

## 验证

| 检查 | 最终实际结果 |
| --- | --- |
| 后端定向及列表 DOM（上传、资料库 API、表单编译 PG、新增附件回归） | 169 项通过，失败/错误/跳过 0；15.038 秒 |
| 资料库列表 DOM | 整套通过，已纳入定向和平台；包括中性状态、正常失败、物理文件丢失及原状态矩阵/投影边界 |
| `tsc --noEmit --incremental false -p frontend/tsconfig.json` | 退出 0，诊断输出为空；该检查后前端代码未改变 |
| 最终冻结版本平台验收 | 2535 项通过，失败 0、错误 0、跳过 0；646.740 秒，exit 0 |
| manifest / 冻结 / Git | 仅末尾追加；8 个代码/测试/manifest 文件哈希保持；`git diff --check` 通过；HEAD、origin/main 均保持起始基线，index 为空 |

证据目录 `/tmp/authoring-attachments-not-knowledge/`：`focused_final.log`、`platform_final.log`、`tsc.log`、`capacity.log`、`*-result.json`、`verification-summary.json`、`cleanup-final.json`、`history-readonly.json`、`history-predicate.json`、`frozen-final-hashes.json`。定向及最终平台的数据库访问日志仅出现对应测试库，非本机网络尝试均为 0。主库现场兼容核验运行在 READ ONLY 事务，只执行读取条件，没有运行部署后的接口或冒充浏览器复验。

新增后端测试覆盖原字节上传不创建知识文档/解析、列表标记、权限与归档恢复、显式重新处理、相同字节显式资料库上传、历史记录不变、普通失败及显式重解析不被覆盖。前端 DOM 覆盖新附件、历史失败附件的中性显示，正常失败保持原状态，存储丢失保持可见。

平台使用共享文件锁并检查 `pg_stat_activity` 总连接及其他 `*_test` 库连接：总数达到 45 或有其他测试连接时每 60 秒重查，不终止他人连接。同一时间仅一套；每套使用新建独立测试库、项目 test bootstrap、离线 mock、专用测试 Redis、DB/网络访问隔离，完成后检查连接为零再删除。manifest 只在末尾追加新组，原分组内容及顺序逐项保持。

各套启动时连接数均为 23、其他测试库连接为 0，因此本次没有触发 ≥45 等待分支。最终 maintenance 只读复查：`yxdp2_attachments_20261010_focused_test`、`yxdp2_attachments_20261010_platform_test`、`yxdp2_attachments_20261010_focused_final_test`、`yxdp2_attachments_20261010_platform_final_test` 均不存在，残留连接为 0。初始化失败后重新创建全新库，没有复用已有测试数据。

开发期第一次定向启动因测试连接参数不是 SQLAlchemy 接受的 URL 形式，初始化失败，尚未执行测试；调整临时测试 runner 后完成 166 项定向。该初始化测试库已删除。兼容修改前启动过平台预检，2532 项通过、失败/错误/跳过 0，不作为最终代码验收。曾计划停止这轮预检以节约时间，但沙箱拒绝进程查询，未定位进程、未发送停止信号；实际等其正常结束并清理后，再串行执行最终 169 项定向及完整 2535 项平台。没有降低门槛或跳过用例。

## 交付边界

Now：本次上传分流、列表中性显示、保守历史读取兼容及指定离线验收，均已完成。Later（可选）：人工按原桌面走查复验。Not needed：新解析器、历史记录迁移/清理、新模型/服务、其他来源行为改造、手机/窄屏适配。

未改主仓，未启动/重启产品服务，未用 SSH、真实模型、浏览器，未 commit/push。临时复用主仓既有 frontend/agent-runtime 依赖，末尾核对目标并移除本工作区的两个临时软链。未自行打开 `.env/.env.*` 或 secrets，未打印环境变量值。读取偏差：初读验收脚本时输出了含占位连接串的注释；不是实际配置或凭据。发现后停止这类宽范围输出并过滤敏感行，未披露实际凭据。
