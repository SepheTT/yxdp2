你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支 `feat/patient-record-center-phase1`。

# 问题

后端启动时，`init_db()` → `init_pg_tables()` 会执行一系列 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS ...`。在 PostgreSQL 中，**即使字段已经存在，这条语句也会先申请表级的 AccessExclusiveLock**。

2026-09-27 在开发环境中实际发生过：后端启动时，病历 worker 正在读这些表，于是出现死锁，后端启动失败。日志如下：

    psycopg.errors.DeadlockDetected: deadlock detected
    Process 54554 waits for AccessExclusiveLock on relation ...; blocked by process 54559.
    Process 54559 waits for AccessShareLock on relation ...; blocked by process 54554.
    [SQL: ALTER TABLE encounter_versions ADD COLUMN IF NOT EXISTS parse_run_id VARCHAR REFERENCES document_parse_runs(parse_run_id)]
    ERROR: Application startup failed. Exiting.

正式部署时，只要后端重启而 worker 仍在运行，同样可能启动失败。

# 要求

**根因修复**：启动时补建字段、约束、索引之前，先查 `information_schema` 或 `pg_catalog`。对象已经存在时，**不执行 ALTER，不申请锁**。只有真正需要变更时才执行 DDL，并满足以下三点：

- 设置较短的 `lock_timeout`；
- 超时后有限重试；
- 仍然失败时给出明确的错误信息，不要静默跳过需要的变更。

**范围**：

- 先检查 `backend/app/core/database_pg.py` 中病历平台（M1–M4）新增的 DDL，以及其中的通用补字段辅助函数。
- 如果存在一个统一的 `ADD COLUMN IF NOT EXISTS` 帮助函数或模式，在那一处修复，使所有调用方受益。
- 这会影响主系统的启动路径，**修改必须保持行为等价**：
  - 新库：照常建出全部对象；
  - 旧库：补齐缺少的对象；
  - 已经是最新的库：不执行任何 DDL。

**测试**（使用真实 PostgreSQL 测试库）：

- 已是最新的库重复初始化时，不执行 DDL，可以通过统计执行的语句验证；
- 缺字段时能补上；
- 模拟并发读事务持有表锁时，已是最新的库能立即完成初始化，不会被阻塞；
- 需要变更时，锁超时会报出明确的错误。

开发过程中只跑改动涉及的测试，以及数据库初始化、迁移相关的测试。**不要跑后端全量测试**，Claude 会跑。

# 纪律

- 不要 commit、push 或切换分支；不要启动或停止服务；不要连接 `pharmacy_review_prp_dev`；不要读取 `.env`。
- 证据放到 `tasks/patient-record-platform/evidence/startup-ddl-lock/`。

# 最终回复

用中文写明：根因，修改点（哪些 DDL、辅助函数），行为等价性的论证，测试结果。
