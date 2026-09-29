# 启动 DDL 锁复现与修复证据

测试数据库：本机 `pharmacy_review_test`，每个测试类创建并清理独立 PostgreSQL schema；未连接 `pharmacy_review_prp_dev`。未启动或停止服务。

## 根因

`init_pg_tables()` 每次启动都会提交 `ALTER TABLE encounter_versions ADD COLUMN IF NOT EXISTS`。PostgreSQL 在确认列已存在前仍申请 `AccessExclusiveLock`。病历 worker 的读事务持有 `AccessShareLock` 时，启动事务可能阻塞并形成死锁。

## 已改范围

- `_StartupMigrationConnection` 覆盖 `metadata.create_all()` 后的启动 SQL；普通 `ADD COLUMN IF NOT EXISTS` 和 `CREATE INDEX IF NOT EXISTS` 先查 `pg_catalog`，已有对象时不发送 DDL。
- `encounter_versions.parse_run_id`、`current_fact_generation_id` 使用上述检查；`fk_version_fact_generation` 先查 `pg_constraint`。
- 确需执行的上述 DDL 使用 `250ms` `lock_timeout`、最多 3 次尝试；每次在 savepoint 中执行，锁超时或死锁后可安全重试；耗尽后抛出包含对象、尝试次数与锁等待上限的错误。

## 真实 PostgreSQL 验证

执行命令与逐项结果见 [test-results.txt](test-results.txt)。

- 全新 schema 的 `init_pg_tables()` 成功；随后重复初始化，SQLAlchemy 语句监听器记录到 `encounter_versions` DDL 0 条、`ADD COLUMN IF NOT EXISTS` 0 条。
- 删除 `current_fact_generation_id` 后再次初始化，字段及 `fk_version_fact_generation` 均恢复。
- 在另一连接的读事务持有 `encounter_versions` 的 `AccessShareLock` 时，最新 schema 初始化在 10 秒上限内完成。
- 缺字段且读锁未释放时，辅助函数和完整 `init_pg_tables()` 都在最多 3 次尝试后抛出明确 `RuntimeError`，锁释放后可补齐。
- 新索引只建一次，第二次执行相同迁移不发送 `CREATE INDEX`。

## 范围边界

独立统计显示：最新 schema 的完整 `init_pg_tables()` 仍发送约 178 条其他 DDL 类或匿名块/显式锁语句，包括历史 `ALTER COLUMN`、`CREATE TABLE IF NOT EXISTS`、`DO`、触发器、视图等。本次改动没有消除它们；因此**尚未满足整个启动路径“零 DDL”**。这些历史迁移并非病历 M1–M4 补字段路径，扩大到全量清理需要单独确认范围和验证。
