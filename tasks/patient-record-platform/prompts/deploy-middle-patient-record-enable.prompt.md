你是资深运维工程师。前置任务：`deploy-local3000-middle-642f09526` 已将中间机更新到 `642f09526`，但**未开启病历功能**。回执见 `tasks/evidence/patient-record-release-20260929/`，以及 `deploy-local3000-middle-642f09526.report.md`。

# 用户决定（2026-09-29）

中间机开启病历功能。用户确认：本机和中间机使用的测试病历都已完全去除真实患者隐私，允许走云端 MinerU 和外部模型接口。决策记录在 `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md` 的 C 节。

# 要求（按上次发布的方式执行：`release.py`、override 链，只追加不改原有内容）

1. **只读摸底**：
   - 确认当前运行的是 `642f09526`，各服务健康；
   - 确认病历相关表已由启动 DDL 创建；
   - 确认后端容器实际使用的 embedding、LLM、Qdrant 的 base URL（只查主机和路径，不打印密钥）。
2. **新增 override**，只追加：
   - 新增服务 `patient-record-worker`：`python -m arq app.patient_record_worker.PatientRecordWorkerSettings`，负责 OCR 和文书处理，`max_jobs=1`；
   - 新增服务 `patient-record-facts-worker`：`python -m arq app.patient_record_worker.PatientRecordFactsWorkerSettings`，独立队列 `arq:patient_record_facts`；
   - 两个服务都使用与后端相同的镜像、网络、存储卷和环境；
   - 后端和这两个 worker 追加以下环境变量：
     - `PATIENT_RECORD_QA_ENGINE=source_qa`
     - `PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS=<中间机实际的 embedding 或 LLM base 与 Qdrant base，逗号分隔>`
     - `PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS=30`
     - `PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS=300`
   - 并发保持代码默认值（`PATIENT_RECORD_FACT_MAX_JOBS` 与 `PATIENT_RECORD_FACT_CONCURRENCY` 不设置）。
   - 参考 `tasks/patient-record-platform/dev-env.sh` 和 README 中"上线前必须完成"一节。
3. **重建后端并启动两个 worker**，其他服务不动。
4. **系统设置中的病历处理与 OCR 授权**，也就是 `patient_record_processing_policy` 以及病历 OCR 相关设置：
   - 先查看本机 3000 环境和隔离开发环境是如何开启的（优先通过界面或管理 API 开启，**不要直接写数据库**，除非代码中没有别的入口）；
   - 在中间机按同样方式开启；
   - 在报告中写明具体做法；
   - 如果需要管理员账号或密码才能操作，**停止**，并说明需要用户在界面上完成的操作步骤。
5. **验证**：
   - 两个 worker 容器在运行，并且日志中能看到监听了对应的队列；
   - 后端健康检查正常，前端登录页正常；
   - 病历列表接口返回 200；
   - **不上传病历，也不发起真实问答**，由用户自行验证。
6. 在回执目录中追加 `ENABLE-PATIENT-RECORD.md`，写明改动内容和回退方法（删除新增的 override 即可恢复）。

# 纪律

- 部署前后聊天消息、模型注册表的计数与哈希必须一致；系统设置只允许出现上述病历设置这一项预期内的变化，并在报告中列出。
- 不读取、不打印 `.env` 或任何密钥。MiniMax 永久禁用。
- 遇到异常立即停止并报告。不执行数据库恢复或 reset，不删除旧镜像或旧目录。

# 最终回复

用中文说明：摸底结果、改动的 override 与环境变量名（不写值）、授权是如何开启的（或者需要用户做什么）、验证结果、回退方法。
