你是资深运维工程师。把中间机从 `642f09526` 更新到 origin/main 最新提交（必须包含 PR #584 与"文书类型繁简/括号统一"PR；开始前用 `git log origin/main` 确认两者都在，记下目标 commit）。

上次发布的完整做法、SSH 方式、发布目录结构、Compose 链与回退方法，见主目录 `tasks/evidence/patient-record-release-20260929/RELEASE.md`、`ENABLE-PATIENT-RECORD.md`、`release.py`，按同样方式执行（新建本次发布目录，override 只改镜像，不改原 Compose 文件）。

# 这次变更的内容（已由 Claude 审核并在本机验证）

- 后端：`backend/app/services/patient_record_structure.py`、`patient_record_structure_storage.py`。文书类型/边界的模型输出不合规时改为重试一次后降级（该文书标"未识别/待核对"），不再整份病历失败；文书类型先做繁体字与半角括号统一再校验。
- 前端：`RecordFacts.tsx`、`RecordDirectory.tsx`、`lib/api.ts`（失败文案、"类型待核对"标识）。
- **无 DDL、无配置/环境变量变化、整理规则版本 `RULESET` 未变**，已整理好的病历不会被重新整理。

# 要求

1. 备份数据库（按上次方式，校验可读）。记录部署前聊天消息、模型注册表、任务路由、系统设置的计数与哈希，以及 `patient_record_structures` 各 status/error_code 的计数。
2. 构建并切换**所有使用 backend 镜像的服务**（backend、各 Python worker/scheduler、两个病历 worker）和 **frontend** 到目标 commit 的镜像；按上次的方式处理 Runtime 网络重建与 nginx reload。Runtime 代码本次无变化，若无需重建镜像请说明理由。
3. 验证：
   - 运行中各相关容器内的 `patient_record_structure.py` 与前端构建产物哈希与目标 commit 一致；
   - 内部健康、Runtime readyz、前端登录页、公网登录页、病历列表 API 均 200；
   - 两个病历 worker 存活并监听各自队列；
   - 聊天消息、模型注册表、任务路由、系统设置的计数与哈希部署前后一致；
   - `patient_record_structures` 中 status=complete 的行数与部署前一致（证明没有被重新整理）。
4. **只对因本缺陷失败的病历重试**：查出 `patient_record_structures` 中 `status='failed' AND error_code IN ('DOCUMENT_TYPE_INVALID','BOUNDARY_MEMBERSHIP_INVALID')` 的行，列出 structure_id / version_id / 失败时间（不输出病历内容）。若有，执行与 `retry_structure` 等价的更新（status=pending、attempts=0、error_code=NULL、updated_at），等待其整理完成及关键事实发布，报告每份的最终状态、被标"类型待核对"的文书数、`type_invalid_outputs` 中的原值（仅类型字段）。其他失败原因的行不动，只列出计数。
5. 在回执目录新建 `tasks/evidence/patient-record-release-20260930-structure-fix/`，写 `RELEASE.md`：目标 commit、步骤、验证结果、重试结果、回退方法（切回上次 override 的镜像）。

# 停止条件（只针对真实风险）

备份失败、健康检查失败且无法恢复、聊天消息/模型注册表/路由/设置发生变化、complete 行数减少。其他程序性偏差记录后继续。

# 纪律

不读取或打印 `.env`、密钥；MiniMax 永久禁用；不执行数据库恢复或 reset；不删除旧镜像或旧发布目录；不提交代码；不上传病历、不发起问答。

# 最终回复

中文：目标 commit、执行步骤、验证结果、失败病历重试结果、回退方法、遗留问题。
