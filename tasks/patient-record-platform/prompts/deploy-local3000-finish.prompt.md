你是资深运维工程师。接续 `deploy-continue-642f09526`：中间机已完成部署，病历功能已开启，回执在 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/evidence/patient-record-release-20260929/`。本任务只处理**本机主系统（端口 3000）**。

# 当前状态（Claude 已处理）

- 主目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 已快进到 `642f09526`。
  - 与上游冲突的 13 个未跟踪旧文件（09-26 的早期草稿）已移到 `~/.yxdp2/prp-repo-archive/main-checkout-untracked-20260929/`；
  - 本地 `tasks/lessons.md` 原有的 +26 行已追加回文件末尾，保持未提交状态。
- 本机服务目前**仍在运行旧代码进程**。上一轮已按停服后的状态补做并校验了备份（见回执）。在本次重启之前，如果本机又有新的数据写入，请重新备份一次。

# 要求

1. 用 `scripts/dev/stop-local-stack.sh` 停掉服务，再用 `scripts/dev/start-local-stack.sh` 启动新代码。
   - 这个脚本本身已经包含 `patient-record-worker` 和 `patient-record-facts-worker`；
   - 启动时会执行增量 DDL；
   - 注意之前出现过的 DDL 锁风险：确认后端启动完成后再启动各 worker，沿用上一轮的做法。
2. 病历问答配置：脚本会从 `.env` / `backend/.env` 读取环境变量。在**仓库根目录的 `.env` 末尾追加**以下 4 项（只追加，不读取、不打印、不修改已有内容；追加之前可以用"文件末尾是否已有这几个键"之类不输出内容的方式判断，避免重复追加）：
   - `PATIENT_RECORD_QA_ENGINE=source_qa`
   - `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS=<本机实际的 embedding 或 LLM base 与 Qdrant base，逗号分隔>`（取值方法参照中间机：从运行时的有效配置中只取主机和路径，不含凭据；隔离开发环境用的是 LLM base 加 `http://127.0.0.1:6333`，本机重排为本地模式）
   - `PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS=30`
   - `PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS=300`
   - 追加后需要重启后端和两个病历 worker，才能生效（可以在第 1 步重启之前就先追加好）。
3. 病历授权：按中间机 `ENABLE-PATIENT-RECORD.md` 的做法，只 UPDATE 本机 `pharmacy_review` 中的 `patient_record_processing_policy` 这一行：
   - OCR 和模型都开启外部传输授权，端点使用本机实际的 OCR adapter 和病历模型供应商端点，可对照隔离开发库 `pharmacy_review_prp_dev` 中已经验证可用的该项取值结构；
   - 记录 `updated_by` 和时间戳；
   - 其他设置不改动。
4. 验证：
   - 后端健康、Runtime readyz、前端登录页均返回 200；
   - `documents` 表行数等于知识库文档数，两个身份触发器存在；
   - 新增的病历路由全部指向 qwen3.8-27b，没有任何 MiniMax；
   - 两个病历 worker 以及其他所有 worker 进程都存活，`arq --check` 通过；
   - 聊天消息、模型注册表的计数和哈希在重启前后一致；
   - 不发起真实问答，不上传病历。
5. 在回执目录中追加 `LOCAL-3000.md`，写明执行步骤、验证结果、配置变更（只写文件名和键名，不写值）、回退方法（停服，用备份恢复数据库，`git checkout de0909995`，删除追加的 4 行）。

# 停止条件（只针对真实风险）

以下情况立即停止：备份失败、健康检查失败、DDL 报错、聊天消息或模型注册表发生变化、已有设置被改动。其他程序性偏差记录下来后继续执行。

# 纪律

不读取或打印 `.env` 及任何密钥；MiniMax 永久禁用；不执行数据库恢复或 reset，除非健康检查失败且必须回退，此时停止并报告，不要自行恢复；不提交代码。

# 最终回复

用中文说明：执行步骤、验证结果、配置变更（只写键名）、回退方法、遗留问题。
