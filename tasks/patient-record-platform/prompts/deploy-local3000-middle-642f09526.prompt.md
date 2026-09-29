你是资深运维／全栈工程师。任务：把**本机 3000 端口在跑的主系统**和**中间机**都更新到远端 main `642f09526`（PR #581 合并提交：患者病历平台阶段 1–2，加上 main #574–#580）。用户已明确要求执行（2026-09-29）。

# 背景与已知事实

- 代码事实源是远端 `main`（https://github.com/SepheTT/yxdp2.git）。合并前已在隔离环境验证：后端全量 11175 项，与 main 基线相比无新增失败；病历问答和普通资料问答都做过真实模型复验。
- **本次首次启动会执行增量数据库改动**：新建约 20 张病历相关表；新建 `documents` 身份表并回填全部知识库文档；把知识库相关几张表的外键改为指向 `documents`；新增 `kb_documents` 触发器（`trg_kb_document_identity_write` / `_cleanup`）。设计上兼容旧数据，但**不会自动撤回**。所以**启动新代码前必须先完成数据库备份并校验备份**。
- 主系统行为变化（用户已接受，"B 方案"）：资料问答增强模式在"部分有依据"时，标注"部分内容未经核实"后发布，不再整题不发布。
- 病历功能要正常使用，需要以下条件：
  - 两个 worker：`python -m arq app.patient_record_worker.PatientRecordWorkerSettings`（OCR／文书）和 `app.patient_record_worker.PatientRecordFactsWorkerSettings`（事实整理，独立队列 `arq:patient_record_facts`）；
  - 病历问答引擎开关 `PATIENT_RECORD_QA_ENGINE=source_qa`，外加 `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS`（embedding／LLM base 与 Qdrant base 的白名单）、`PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS=30`、`PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS=300`；
  - 管理员在系统设置中开启病历处理和 OCR 授权。
  - 参考 `tasks/patient-record-platform/dev-env.sh`（隔离开发环境的写法）以及 `tasks/patient-record-platform/README.md` 中"上线前必须完成"一节。

# 第一部分：本机主系统（端口 3000）

1. **只读摸底**，结果写入报告：
   - 3000（前端）、后端端口、8091（pi Agent Runtime）以及各 worker 分别由哪些进程、从哪个目录、用什么脚本启动；
   - 主工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 的当前分支、HEAD，以及已跟踪文件是否有改动（已知 `tasks/lessons.md` 有改动，还有大量未跟踪文件，**均不得丢失**）；
   - 使用的数据库（预期为 `pharmacy_review`）。
2. **备份** 本机 `pharmacy_review` 数据库（`pg_dump`，放到仓库外的 `~/.yxdp2/backups/`，文件名带时间戳和 HEAD 短哈希），并校验备份可读。
3. **更新代码**：在主工作目录执行 `git fetch origin main && git merge --ff-only origin/main`。
   - 已跟踪文件的本地改动（`tasks/lessons.md`）如果与合并冲突，先把改动另存到仓库外，**报告后停止**，不要 stash、reset 或覆盖。
   - 不能快进时同样停止并报告。
4. **按原启动方式重启**全部服务，包括后端、各 worker、Agent Runtime 和前端。前端如需重新构建，按原方式处理。
   - 另外启动两个病历 worker，并为后端和 worker 设置上述病历问答相关的环境变量。环境变量加在原启动脚本或原配置的位置，写明具体改了哪个文件的哪一行。
   - **不读取、不打印 `.env` 的内容**，如需新增配置项，只追加该项，并告诉 Claude 追加了什么。
5. **验证**：
   - 后端健康检查、Agent Runtime 的 readyz、前端登录页返回 200；
   - 启动日志中数据库改动执行成功（`documents` 表存在且行数等于知识库文档数，触发器存在）；
   - 用 `/api/v1/kb/documents` 列表接口确认知识库正常；
   - 病历 worker 进程在运行。
   - **不要发起真实问答**，真实问答由用户自己在界面上验证。

# 第二部分：中间机

1. **按最近一次发布的做法执行**：`tasks/evidence/find-scope-release-20260916/RELEASE.md` 和同目录的 `release.py`。运行目录 `/opt/medai-validation`，Compose 项目 `medai-os-prod`。中间机地址、SSH 方式和密钥沿用那次发布的记录，找不到时停止并报告，不要猜。
2. **只读摸底**：
   - 当前运行镜像对应的提交；
   - Compose override 链；
   - 服务列表；
   - `/opt/yxdp2-main.new` 维持原样不动（它是脏的旧目录，不代表当前运行版本）。
3. **部署前数据库备份**：与上次一致，并做 gzip 完整性校验，保存在新的发布目录中。
4. **构建并切换**：从 `642f09526` 的独立 git archive 构建镜像，服务范围与上次相同（后端、Python worker／scheduler、Agent Runtime、前端）。保留完整的原有 override 链，新 override 只修改镜像；保留旧镜像清单，用于回退。
5. **中间机不开启病历功能**：
   - 不新增病历 worker；
   - 不设置 `PATIENT_RECORD_QA_ENGINE`；
   - 不修改病历处理和 OCR 授权设置。
   - 原因：中间机有公网访问，病历内容会发往云端 OCR 和模型，需要用户另行决定。病历相关的表会因启动时的 DDL 而创建，这是预期行为。
6. **验证**（与上次一致）：
   - 运行镜像逐文件哈希与提交源码一致；
   - 内部健康检查、Runtime readyz、前端登录页返回 200，公网登录页可达；
   - 部署前后聊天消息、模型注册表、系统设置的计数或哈希一致；
   - 知识库文档数与 `documents` 表行数一致；
   - 不发起真实问答。
7. 写发布回执，放到 `tasks/evidence/patient-record-release-20260929/`，格式参照上次的 `RELEASE.md`，并附回退方法。

# 纪律与停止条件

- MiniMax 永久禁用。不读取、不打印 `.env` 和任何密钥。
- 任何一步出现以下情况，**立即停止**并在报告中说明现场状态，不要自行补救：
  - 备份失败；
  - 快进失败；
  - 健康检查失败；
  - 数据库改动报错；
  - 数据计数前后不一致；
  - 找不到中间机连接信息。
- 不执行数据库恢复、reset、强制覆盖，不删除任何旧目录或旧镜像。
- 本机与中间机彼此独立：本机失败不影响中间机的执行判断，反之亦然，但两边都要如实报告。
- 不提交代码。如果需要在仓库中保存回执，只把回执文件写入 `tasks/evidence/...`，由 Claude 决定是否提交。

# 最终回复

用中文分"本机"和"中间机"两部分说明：
- 摸底结果；
- 备份文件位置及校验结果；
- 执行步骤；
- 验证结果；
- 改动过的配置（写明文件和配置项名，不含值）；
- 回退方法；
- 遗留问题。
