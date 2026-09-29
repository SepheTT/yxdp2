**根因**：PostgreSQL 对 `ADD COLUMN IF NOT EXISTS` 仍先申请表锁。后端重复初始化 `encounter_versions` 时，可能与病历 worker 的读事务形成死锁。

**已修改**：[database_pg.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/database_pg.py:4528) 为启动期补字段、补索引加入 `pg_catalog` 存在性检查；`encounter_versions` 的两个字段和 `fk_version_fact_generation` 约束也先检查再执行 DDL。确需变更时使用 250 ms `lock_timeout`、最多 3 次尝试，失败会明确报出对象和原因。

**行为验证**：真实 PostgreSQL 的独立测试 schema 可完成新库初始化；删除病历字段后，旧库能补回字段和约束；最新库重复初始化时，病历表 DDL 与 `ADD COLUMN IF NOT EXISTS` 均为 **0 条**，持有读锁时也能完成。相关测试 **10/10 通过**，记录见[证据目录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/startup-ddl-lock/README.md)。

**尚未满足全路径零 DDL**：完整重复初始化仍发出约 178 条其他历史 DDL、`DO` 或显式锁语句。因此不能宣称“最新库启动不执行任何 DDL”。按仓库的范围扩张要求，我已请求确认是否将这些无关迁移纳入本次清理；当前未提交、推送或切换分支。