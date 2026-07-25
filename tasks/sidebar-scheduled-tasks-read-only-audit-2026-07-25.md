# Sidebar 定时任务只读审计

- 查询时间：2026-07-25T03:15:05Z（Asia/Shanghai 2026-07-25 11:15:05）
- 审计方式：只读进程、配置、PostgreSQL 和 HTTP API 查询
- 未执行：恢复、导入、删除、更新、迁移或 scheduler 启停

## 1. 当前目标运行环境

当前 `127.0.0.1:3000` 和 `127.0.0.1:8000` 均由主工作区
`/Users/ryan/Documents/dev/vscodeprjs/yxdp2` 提供，不是本次实现 worktree：

| 端口 | PID | cwd | 结论 |
| --- | ---: | --- | --- |
| 3000 | 86852 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend` | 当前前端 |
| 8000 | 86653 | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2` | 当前后端 |

`scripts/dev/status-local-stack.sh` 报告的目标 DSN 与主工作区
`backend/.env` 一致，脱敏后为：

```text
postgresql://postgres:***@127.0.0.1:5432/pharmacy_review
```

数据库身份：

| 项 | 值 |
| --- | --- |
| database / user | `pharmacy_review` / `postgres` |
| server | `127.0.0.1:5432` |
| PostgreSQL | `16.14 (Homebrew)` |
| system identifier | `7648554768448373673` |
| data directory | `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/dev-local/postgres` |
| postmaster start (UTC) | `2026-07-22 05:50:08.169818` |

## 2. `scheduled_tasks` 当前数据

对当前目标库执行聚合查询：

```sql
SELECT
  COUNT(*) AS total,
  COUNT(*) FILTER (WHERE is_active) AS active,
  COALESCE(MAX(updated_at), '') AS latest_updated_at
FROM scheduled_tasks;
```

结果：

| total | active | latest_updated_at |
| ---: | ---: | --- |
| 0 | 0 | 空 |

因此能够确认：**当前 localhost 运行环境实际连接的目标库中没有定时任务。**

## 3. Scheduler API 对照

使用当前库中一个 active Admin 身份签发短生命周期本地 JWT，只调用只读列表接口：

```text
GET http://127.0.0.1:8000/api/v1/scheduled-tasks?limit=100&offset=0
HTTP 200
total=0
items=0
```

API 与数据库聚合结果一致。该过程没有创建 API Token 记录，也没有修改用户或任务数据。

## 4. 旧数据库与备份候选

只读检查结果：

- 主工作区实际配置只发现 `backend/.env` 的上述 localhost DSN。
- 仓库生产模板由部署时组装数据库连接，不能证明任何历史部署实际连接目标。
- 主工作区 `backups/` 只有 Skill JSON 和日志，没有 PostgreSQL
  `.sql`、`.dump` 或 `.backup` 文件。
- 当前可访问的外置卷范围内未发现 PostgreSQL `.sql`、`.dump` 或 `.backup` 候选。
- 未获得医院、生产机、旧开发机、旧容器卷或外部备份系统的运行配置与数据库访问权。

## 5. 结论与证据边界

结论分为两层：

1. **已证实：当前目标库没有任务。** 当前数据库表为 0 行，当前 Scheduler API
   同样返回 0。
2. **证据不足：无法判断以前的定时任务去了哪里。** 现有证据不能区分“从未在当前库
   创建”“曾被删除”“存在于旧数据库/旧卷/其他部署”这几种可能，也没有发现可核验的
   旧数据库或备份候选。

因此本次仅恢复现有 `/scheduled-tasks` 产品入口，不做数据恢复或数据模型修改。若要继续
追查，需要提供旧部署主机、旧 `PG_DSN`、PostgreSQL 数据卷或备份目录中的至少一种。
