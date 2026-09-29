你是资深后端工程师。你在仓库工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，其中 M1.1 已提交）中，实施阶段 1 的 **M1.2（上传与原件权限）和 M1.5（作废与恢复）的后端部分**。

# 必读

1. `tasks/patient-record-platform/phase1-plan.md`：重点读 §1.3、§1.5、§2.8、§2.10、§2.12、§3.1、§3.4、§4.1 的角色表，以及 §5 的 M1
2. `tasks/patient-record-platform/prompts/impl-M1.1.report.md`：M1.1 已建好的表及其约束（`backend/app/core/database_pg.py` 中的 `documents`、`encounters`、`encounter_versions`、`encounter_lifecycle_events` 等）
3. `backend/tests/README.md`

# 本任务范围

新增内部产品 API `/api/v1/patient-records`（沿用现有 API 的注册方式、认证依赖和错误格式；先读现有代码，例如 `backend/app/main.py`、`backend/app/api/v1/` 下的 library 相关实现）：

1. **上传**
   - 流式保存 PDF，不能把整个文件读入内存，要支持 100MB 级别的文件。
   - 每次**明确的上传**都建立一个新的 `documents(owner_kind='encounter')` 行和一个 `encounter_versions` 行。
   - 身份尚未确认时 `encounter_id` 为空，状态为待确认。
   - 即使字节完全相同也要建立新版本；**不得**复用 `upload_service` 中"按哈希去重、重复即跳过"的业务语义（见 `backend/app/services/upload_service.py:214` 附近）。
   - 客户端的幂等键只用于合并同一次请求的网络重试。
   - 病历文件使用明确的来源渠道，不能出现在知识库或资料库的列表、重复文件清理之中。
2. **原件读取**
   - 版本化的原件下载，以及按页渲染 PNG（可以复用现有的 PyMuPDF 渲染方式，先读 `backend/app/services/document_parsed_content_service.py` 中的渲染实现）。
   - 返回 PDF 的页数。
   - 服务端根据版本 ID 解析文件路径，不接受任意路径。
3. **列表与详情（最小版本）**
   - 列出当前用户可见的上传版本和就诊，列表支持"有效 / 已作废"筛选。
   - 版本详情包含：页数、状态、上传时间、作废状态。
   - 身份确认属于后续任务 M1.3，本任务不做。
4. **作废与恢复**（按计划 §2.12）
   - 可以作废或恢复单个上传版本，也可以作废整条病历的当前全部有效版本。
   - 操作要写 `encounter_lifecycle_events`，并用 revision 做并发校验。
   - 默认列表排除作废内容；作废不删除任何数据；恢复时沿用原 ID。
   - 通过旧链接访问作废内容时，返回的数据中要带"已作废"标志。
5. **权限**（每个接口都要执行）
   - 上传人本人和管理员可以读写；管理员可以看到全部，并可按上传人筛选。
   - `viewer` 只读。
   - `chat_first` 用户访问所有病历接口都被拒绝。
   - 其他用户看不到、也读不到；计数、下载、页图都必须检查权限。
   - 先读懂现有的角色和 access profile 是怎么判定的，再实现。

# 明确不做

身份识别和确认、解析 / OCR、文书、搜索、第三层、合并、前端、任何知识库行为变更。**严禁使用或配置 MiniMax-M2.7。**

# 测试（先写测试，再改实现）

覆盖以下内容：
- 相同文件上传两次，得到两个版本
- 同一个幂等键重试只生成一个版本
- 大文件采用流式处理
- 下载和页图的权限：用户 A、用户 B、管理员、viewer、chat_first
- 作废 / 恢复单个版本和整条病历
- 默认列表排除作废内容
- revision 冲突
- 病历文件不出现在知识库或资料库的列表中

运行环境：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest <模块> -v

完成后跑一遍全量测试（`-m unittest discover -s backend/tests -p 'test_*.py'`），并与 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt` 逐行比对。**不允许出现新增失败。**你的沙箱不允许执行 `ps`，与此相关的已知失败可以注明原因。

# 纪律

- 只修改必需的文件；不要 commit、push，也不要切换分支；不要连接 `pharmacy_review` 应用库。
- 对现有代码的每个判断都要附 `路径:行号`。
- 把证据文件（测试输出、比对结果）放到 `tasks/patient-record-platform/evidence/m1.2-m1.5/`。

# 最终回复（会被保存为报告）

用中文写，包含：改动文件清单、API 列表（方法、路径、权限）、测试结果统计行、全量比对结果、风险与未核实事项。
