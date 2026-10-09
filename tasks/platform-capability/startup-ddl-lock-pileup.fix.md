# 启动 DDL 与鉴权事务互锁修复

状态：READY。

工作区：`yxdp2-wt-ddllock`；分支：`fix/startup-ddl-lock-pileup`；基线：`8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`。未提交、未推送。

## 目标与根因

目标：已有目标结构的启动检查不执行取表锁的 DDL；必要迁移和迁移 owner 竞争均有 250ms 锁等待上限；鉴权结束后不保留用户事务进入业务连接等待。最终 schema 和既有数据处理规则保持不变。

现场的 scheduler 等 `users`，同时持有多个业务表排他锁；backend 在读取 `users` 后 `idle in transaction`。跨连接等待环是现场推测，本次没有 SSH 现场；本地 PostgreSQL 已复现读事务阻塞无条件 `SET DEFAULT` 的入口。

已定位的代码链：

- backend：`main.startup → init_db → init_pg_tables`；scheduler：`scheduler_main.main → init_pg_tables`。review-worker、kb-worker、scheduled-worker 没有调用该初始化链。LinearRAG 的离线 backfill 也调用 `init_db`，使用同一 owner。
- 原 `init_pg_tables` 使用 `pg_advisory_xact_lock(2026040501)`，从 `metadata.create_all`、早期 `_ensure_*`，一路执行 `_migrations` 和后续回填，到函数尾才提交。这个锁串行化了初始化器，却没有缩短表锁持有时间。
- 后段 `_StartupMigrationConnection` 只对新增列/索引做目录判断。默认值、非空、类型变更、约束/索引删建、触发器/视图重建仍会反复执行；`users.access_profile SET DEFAULT 'standard'` 是无条件操作。
- `get_conn` 和 API 的 `get_db` 默认都使用事务连接。`get_db` 是 yield 依赖，原鉴权用户 SELECT 的事务直到请求结束才提交；业务再等待另一连接时，用户锁仍未释放。全局改成 autocommit 会破坏业务写入原子性，因此只结束鉴权阶段的事务。
- 原 `init_db` 还在另一连接上执行检索表的多语句 DDL 批次，未共享 schema owner。

PostgreSQL 的表锁直到事务结束才释放：[官方锁文档](https://www.postgresql.org/docs/16/sql-lock.html)。

## 修复

1. 沿用 advisory lock ID，改为会话锁；它跨小事务提交仍有效。只有取得该锁的初始化器执行迁移。等待 owner 和执行迁移都使用会话级 `lock_timeout=250ms`，结束时释放锁并恢复设置；无法安全恢复的连接不返回池。
2. `metadata.create_all` 的表/索引/FK创建逐语句提交；后续迁移默认逐语句提交。只有同一表的约束替换、触发器替换、KB身份回填安装、BOOLEAN 类型转换保留明确的短原子事务；两个多表 FK DO 批次已拆开。
3. 列存在性、默认值、nullable、类型、约束、索引、函数/触发器、视图和 schema 均先查目录。历史无条件约束替换和聊天索引替换已有目标判断。VARCHAR/TEXT 的冗余 CHECK casts 做有限规范化，保留逻辑分组；未改变约束含义。
4. PostgreSQL 16 的视图目录定义使用固定指纹，约束使用原目标的目录定义。对应 SELECT/CHECK 将来变化时须同步目标定义；本次与基线的最终目录已逐项对比。
5. `55P03`/`40P01` 记录 `SCHEMA_MIGRATION_DEFERRED`，包括语句和 timeout；退出本轮迁移，不继续执行依赖缺失结构的后续语句。已完成的小事务保留，下一次启动重试。非锁错误继续抛出，身份冲突等原有失败语义保持。
6. 独立/raw schema 辅助函数调用保留原先有界 savepoint/错误契约；启动 owner 内不做多次重试。现有直接调用测试保持有效；既有“完整启动遇锁应抛错”的断言更新为“记录延期并返回”，符合本次要求。
7. 检索表 DDL纳入同一启动连接；独立初始化入口也用同一 advisory lock 和小事务。scheduler 不再为初始化借用一个闲置的额外连接。
8. `get_current_user` 在返回身份前提交鉴权事务，异常回滚；API key 使用时间、debug/legacy 用户创建仍会落库。密码登录只读事务在身份校验后回滚释放，再生成 JWT。普通业务连接的事务规则未改。

## 验证

测试环境全部显式设置 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/<独立库名>_test`，由既有 test_env 隔离目录、Redis、网络和模型配置。

- 原实现：新增回归在持有 `users` 读事务时卡在原始 `ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'standard'`，由测试专用 3s statement_timeout 终止。不是在现场终止连接。
- 新锁链回归：11项通过，覆盖用户读事务下免DDL、必要用户DDL的250ms延期/下一次启动恢复、所有业务表及视图同时持读锁、跨提交的多服务串行化、owner忙时服务继续、实际 FastAPI 鉴权后第二连接立即获取用户锁、鉴权异常回滚、TEXT旧列目标CHECK、目录定义保持。
- 锁链 + 既有启动schema测试 + 源码契约测试：26项通过，0失败、0错误。
- schema基线等价检查：先运行修复版，再运行 `8d7a0da37` 原初始化器，目录完全相同。2623字段、673约束、569索引、8触发器、7视图、6函数；规范化JSON SHA256：`e3bad0f9da0663aa531784ade1a2d9ee504a784c5afeed23ad0838e9f9e75cec`。
- 默认未启用的PG schema模块补跑：显式启用 `LIBRARY_PR1_INTEGRATION=1`、`SKILL_REGRESSION_SUITE_PG_INTEGRATION=1`、`RUN_PG_INTEGRATION_TESTS=1`，Library PR1、skill_regression_suites旧结构迁移、Agent产品profile迁移共37项通过，0跳过；日志 `/tmp/startup-ddl-schema-optin.log`。全量114项跳过包含这些默认opt-in项，其余有私有历史材料缺失、退役合同、真实沙箱/宿主进程元数据等条件；不把跳过算作已验证。
- 前端DOM与Document IR schema源码回归：6项通过，0失败、0错误；未安装依赖。
- `offline_manifest.json` 默认登记“启动DDL与鉴权事务锁链”，包括新增11项和既有启动schema模块7项。
- 最终平台验收：1482项通过，0失败、0错误、0跳过；834.219s，退出码0。日志 `/tmp/startup-ddl-platform-acceptance-final.log`。
- 最终 `scripts/test-all.sh`：13811项，0失败、0错误、114项既有默认跳过；1590.819s。HMAC proxy 3项通过；脚本退出码0。日志 `/tmp/startup-ddl-test-all-final.log`。

首轮完整测试在直接/raw辅助函数路径等待；仅取消了独立 `startup_ddl_full_20261009_test` 库中该测试的 `ALTER TABLE ddl_lock_probe ADD COLUMN...`。恢复其有界契约后通过相关测试，并对最终代码重新运行完整门禁。首轮结果不作为最终通过证据。

## 收尾与边界

Now：完成上述锁链修复、PG复现和两道规定门禁。

Later：若需要独立迁移服务或正式版本化迁移管理，另行讨论；本次没有引入服务。

Not needed：现场库改写、重启服务、SSH、模型调用、全局autocommit、删数据、提交/推送。

锁冲突导致延期时，仍需下一次启动才能补齐缺失结构；本次不承诺未完成迁移的旧schema具备新列相关业务能力。已有目标结构的现场场景已用PG读锁回归验证。

7套本次独立测试库已删除，并从 `pg_database` 验证全部不存在：

- `startup_ddl_20261009_test`
- `startup_ddl_acceptance_20261009_test`
- `startup_ddl_equivalence_20261009_test`
- `startup_ddl_acceptance_final_20261009_test`
- `startup_ddl_full_20261009_test`
- `startup_ddl_full_final_20261009_test`
- `startup_ddl_schema_optin_20261009_test`

临时复用的主仓 `backend/.venv`、`agent-runtime/node_modules`、`frontend/node_modules` 软链已删除。未安装依赖。原有 `.codex-out/` 保留；HEAD和分支不变，索引为空，`git diff --check`通过。
