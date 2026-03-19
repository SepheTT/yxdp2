# 定时任务能力增强方案 v6（终版）

> 状态：**终版（Codex 五轮评审后，可进入开发）**
> 创建时间：2026-03-19
> 修订时间：2026-03-19

---

## 修订摘要

| 版本 | 核心修订 |
|------|---------|
| v5→v6 | retry enqueue 失败补偿（立即 fail + 释放 lease）；测试矩阵补 v5 新增机制（5 项）；部署与回滚章节；监控字段统一为 options_json；restricted 消费者文案；状态机步骤 2 签名统一 |
| v4→v5 | **P0**：拆 `config_updated_at`（仅 CRUD 改）与 `updated_at`（运行态），对账用 `config_updated_at`。**P1**：retry 冻结为复用同一 run_id + lease；DDL 补 lease + config_updated_at 字段；options_json 补入步骤 4 + 责任表；僵尸 lease 释放改 CTE |
| v3→v4 | **P0**：lease 改为检查+写占用同事务（current_run_id + lease_acquired_at），释放在步骤 7。**P1**：对账补 updated_at 漂移检测；僵尸清理 SQL 加显式 cast（VARCHAR 兼容）；next_run_at 同步点冻结（listener + register + reconcile）；重试改 re-enqueue（释放 worker 槽位）；联网审计写 options_json；版本策略补 tradeoff + API 展示 |
| v2→v3 | **P0-1**：V1 不承诺重启补跑（删除 misfire < 5 分钟语义）。**P0-2**：overlap 下沉到 DB lease（不靠 APScheduler max_instances）。**P0-3**：联网 V1 admin-only（删除非 admin 路径）。**P1**：独立 arq queue + 独立 worker 进程；重试统一为业务层；控制面补周期对账；execute 状态机冻结；版本策略冻结；字段写入责任表；僵尸清理修正；通知加 feature 依赖；BlockingScheduler；interval resume 语义；timezone V1 限 Asia/Shanghai；时间列改 TIMESTAMPTZ |
| v1→v2 | APScheduler 3.x；单 scheduler 进程；arq 执行；DB 单一真相；砍 webhook/任务链 |

---

## 1. 需求场景

| 场景 | 描述 |
|------|------|
| 定期执行技能 | "每天早上 8 点用 XX 技能分析最新数据" |
| 定期采集信息 | "每小时采集某网站药品价格"（admin-only 联网） |
| 完成后汇报 | 执行完成后通知用户（独立通知会话） |
| 定期报表 | "每周一生成上周用药审查汇总" |

**V1 不做**：任务链、Webhook 通知、非 admin 联网、重启补跑、多副本 scheduler。

---

## 2. 基础前提（冻结）

### 2.1 调度依赖：APScheduler 3.11.x

`BlockingScheduler` + `MemoryJobStore`。Scheduler 进程只干一件事（触发定时任务），用 BlockingScheduler 更自然。

### 2.2 部署模型：单 active scheduler 进程

```
┌──────────────────┐
│  Scheduler 进程   │  独立 Python 进程，systemd 守护
│  (BlockingSch)   │  唯一实例
└────────┬─────────┘
         │ 触发时 enqueue to arq (dedicated queue)
┌────────▼─────────┐
│  Redis           │  两个 arq queue：
│  - default       │  ← review / kb_index（现有）
│  - scheduled     │  ← 定时任务（新增，隔离）
└────────┬─────────┘
         │
┌────────▼─────────┐
│  Scheduled Worker │  独立 arq worker 进程
│  (arq)           │  独立配置（timeout/retry/max_jobs）
└──────────────────┘
```

### 2.3 执行模型：独立 arq worker

**不复用现有 arq worker**——独立进程、独立配置，避免影响 review/kb_index 的 SLA。

```python
# backend/app/scheduled_worker.py
class ScheduledWorkerSettings:
    functions = [execute_scheduled_task]
    queue_name = "scheduled"           # 独立队列
    max_jobs = 2                       # 定时任务并发上限
    job_timeout = 1800                 # 30 分钟
    retry_jobs = False                 # 不用框架重试，业务层控制
    health_check_interval = 30
```

启动：`arq app.scheduled_worker.ScheduledWorkerSettings`

### 2.4 状态单一真相：scheduled_tasks 表

APScheduler 仅用 MemoryJobStore。进程启动时从 DB `_rebuild_jobs()`。

**CRUD 流程**：API 写 DB → Redis pub/sub 通知 scheduler → scheduler 更新内存 job。

**周期对账**（每 5 分钟）：scheduler 从 DB 全量读 active 任务，与内存 job 集合 diff，修正漂移。

```python
def _reconcile(scheduler: BlockingScheduler) -> None:
    """周期对账：DB 是真相，内存是投影。修复增/删/改漂移。"""
    with get_conn() as conn:
        db_tasks = {t["task_id"]: t for t in fetch_all(conn,
            "SELECT * FROM scheduled_tasks WHERE is_active = TRUE")}

    memory_jobs = {j.id.removeprefix("scheduled_"): j for j in scheduler.get_jobs()
                   if j.id.startswith("scheduled_")}
    db_ids = set(db_tasks.keys())
    memory_ids = set(memory_jobs.keys())

    # DB 有但内存没有 → 注册
    for tid in db_ids - memory_ids:
        _register_job(scheduler, db_tasks[tid])

    # 内存有但 DB 没有 → 移除
    for tid in memory_ids - db_ids:
        scheduler.remove_job(f"scheduled_{tid}")

    # 两边都有 → 检查配置是否漂移（比较 config_updated_at）
    # config_updated_at 仅被 CRUD 操作修改，不受运行态更新影响
    for tid in db_ids & memory_ids:
        db_config_ver = db_tasks[tid].get("config_updated_at")
        registered_ver = _config_versions.get(tid)
        if db_config_ver and db_config_ver != registered_ver:
            scheduler.remove_job(f"scheduled_{tid}")
            _register_job(scheduler, db_tasks[tid])

# 独立内存 map 跟踪配置版本（不挂私有属性到 job 对象）
_config_versions: dict[str, str] = {}

def _register_job(scheduler, task):
    job_id = f"scheduled_{task['task_id']}"
    # ... trigger 构建逻辑 ...
    scheduler.add_job(..., id=job_id, replace_existing=True, ...)
    _config_versions[task["task_id"]] = task.get("config_updated_at", "")
```

---

## 3. 调度语义（冻结）

### 3.1 Misfire（调度器宕机后的补偿）

| 场景 | V1 行为 |
|------|---------|
| Scheduler 宕机后重启 | 从 DB 重建 job，**不补跑**错过的触发，等下一次正常触发 |
| 原因 | MemoryJobStore 重建的是新 job，不保留停机前的 next_fire_time |

**V1 明确不承诺重启补跑**。远期如需补跑，需持久化 `last_scheduled_at` + `next_fire_at` 到 DB 并在启动时显式补算。

APScheduler 配置：
```python
misfire_grace_time=1       # 几乎不容忍延迟（新 job 没有有意义的 misfire 窗口）
coalesce=True              # 防御性：如果多次触发堆积，合并为一次
```

### 3.2 Overlap（DB lease 实现）

**不靠 APScheduler `max_instances`**——它只控制 enqueue 回调，不控制 arq worker 中的真实执行。

用 DB lease 实现——**检查 + 写占用**在同一事务中完成：

scheduled_tasks 表新增 lease 字段：
```sql
current_run_id      VARCHAR,        -- 当前占用的 run_id（NULL = 空闲）
lease_acquired_at   TIMESTAMPTZ,    -- 租约获取时间
```

```python
def _try_acquire_lease(conn, task_id: str, new_run_id: str) -> bool:
    """尝试获取执行租约。同事务内检查+写入。"""
    row = fetch_one(conn, """
        SELECT task_id, overlap_policy, current_run_id
        FROM scheduled_tasks
        WHERE task_id = %s
        FOR UPDATE
    """, (task_id,))

    if not row:
        return False

    if row["overlap_policy"] == "skip" and row.get("current_run_id"):
        # 有占用 → 检查是否还在跑
        current = fetch_one(conn,
            "SELECT status FROM general_runs WHERE run_id = %s",
            (row["current_run_id"],))
        if current and current["status"] in ("queued", "running"):
            return False  # 跳过

    # 写入占用（同事务）
    execute(conn, """
        UPDATE scheduled_tasks
        SET current_run_id = %s, lease_acquired_at = NOW()
        WHERE task_id = %s
    """, (new_run_id, task_id))
    conn.commit()
    return True

def _release_lease(conn, task_id: str, run_id: str, status: str) -> None:
    """执行完成后释放租约并更新统计。"""
    execute(conn, """
        UPDATE scheduled_tasks
        SET current_run_id = NULL, lease_acquired_at = NULL,
            last_run_id = %s, last_run_status = %s, last_run_at = NOW(),
            total_runs = total_runs + 1,
            total_failures = total_failures + CASE WHEN %s = 'failed' THEN 1 ELSE 0 END,
            updated_at = NOW()
        WHERE task_id = %s
    """, (run_id, status, status, task_id))
    conn.commit()
```

**租约生命周期**：
1. 步骤 2 `_try_acquire_lease()` → 写 `current_run_id` + `lease_acquired_at`
2. 步骤 7 `_release_lease()` → 清 `current_run_id`，写 `last_run_id` + 统计
3. 僵尸清理 → `lease_acquired_at < NOW() - 2h` 且 `current_run_id IS NOT NULL` → 强制释放

| `overlap_policy` | 行为 |
|-------------------|------|
| `skip`（默认） | `current_run_id` 非空且对应 run 仍在跑 → 跳过本次 |
| `allow` | 不检查，直接写入新占用（允许并发） |

### 3.3 Pause / Resume

| 操作 | DB | Scheduler |
|------|-----|-----------|
| pause | `is_active=false` | `remove_job()` |
| resume | `is_active=true` | `_register_job()` |

**interval 任务 resume 后从当前时间重新起算**（APScheduler add_job 的默认行为）。明确不保留旧节拍。

### 3.4 Manual Run

直接入队 `execute_scheduled_task(task_id)`，不影响 cron 计划。

### 3.5 Retry（业务层唯一责任方）

不用 arq 框架重试（`retry_jobs=False`）。失败后 **re-enqueue 延迟 job**（释放 worker 槽位）。

**Retry 模型（冻结）**：一个 scheduled execution 对应**一个 `general_run`**。所有 retry 复用同一个 `run_id` 和 lease，attempt 只更新 `options_json.retry_attempt`，不新建 run 记录。

```python
async def execute_scheduled_task(ctx: dict, task_id: str,
                                  run_id: str = "", attempt: int = 0) -> None:
    task = _load_task(task_id)
    max_retries = task.get("max_retries", 0)
    retry_delay = task.get("retry_delay_seconds", 60)

    with get_conn() as conn:
        if attempt == 0:
            # 首次执行：获取 lease + 创建 run
            run_id = str(uuid.uuid4())
            if not _try_acquire_lease(conn, task_id, run_id):
                return  # overlap skip
            _create_general_run(conn, task, run_id)  # 步骤 4
        # else: retry 复用已有 run_id + lease（lease 未释放）

        try:
            result = _run_skill_for_task(task, run_id, attempt)
            _update_run_success(conn, run_id, result)
            _release_lease(conn, task_id, run_id, "success")
            _notify_if_needed(task, result)
        except Exception as exc:
            if attempt < max_retries:
                # 更新 run 的 retry_attempt，但不释放 lease，不标记 failed
                _update_run_retry(conn, run_id, attempt + 1, str(exc))
                conn.commit()
                # 释放 worker 槽位，延迟 re-enqueue
                try:
                    redis = await create_pool(RedisSettings.from_dsn(settings.redis_url))
                    await redis.enqueue_job(
                        "execute_scheduled_task", task_id, run_id, attempt + 1,
                        _queue_name="scheduled",
                        _defer_by=timedelta(seconds=retry_delay),
                    )
                except Exception as enq_exc:
                    # enqueue 失败 → 立即标记 failed + 释放 lease（不静默挂住）
                    logger.error("Retry enqueue failed for task %s: %s", task_id, enq_exc)
                    _update_run_failed(conn, run_id,
                        f"retry enqueue failed: {enq_exc} (original: {exc})")
                    _release_lease(conn, task_id, run_id, "failed")
                    _notify_if_needed(task, {"status": "failed",
                        "error": f"重试入队失败: {enq_exc}"})
            else:
                _update_run_failed(conn, run_id, str(exc))
                _release_lease(conn, task_id, run_id, "failed")
                _notify_if_needed(task, {"status": "failed", "error": str(exc)})
```

**关键**：
- retry 期间 lease 不释放（`current_run_id` 保持），overlap=skip 的新触发会被正确跳过
- attempt 写入 `general_runs.options_json`（`{"retry_attempt": N}`）
- 最终只有一条 general_run 记录，status 在最终 attempt 后才定（success/failed）

---

## 4. execute_scheduled_task 状态机（冻结）

```
┌─ 1. 加载 task 定义 ─────────────────────────────────┐
│  fetch scheduled_tasks WHERE task_id = %s            │
│  → task 不存在或 is_active=false → return（静默跳过）  │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 2. 获取 DB lease ──────────────────────────────────┐
│  _try_acquire_lease(conn, task_id, new_run_id)       │
│  → False → return（overlap skip）                    │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 3. 解析版本 ───────────────────────────────────────┐
│  复用 general_task_service 的版本解析逻辑：           │
│  按用户 install + pin_version → 最新已发布版本        │
│  （跟随安装版本，与手动执行行为一致）                   │
│  → 版本不存在或 runtime_status≠ready → fail           │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 4. 创建 general_runs ──────────────────────────────┐
│  INSERT general_runs(                                │
│    run_id, skill_id, skill_version_id, user_id,      │
│    input_text, status='running',                     │
│    scheduled_task_id = task.task_id,  ← 关联字段      │
│    options_json = '{"network_enabled":..}', ← 审计    │
│    runtime_mode, started_at, created_at              │
│  )                                                   │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 5. 注入上次结果（可选）────────────────────────────┐
│  if task.last_run_id:                                │
│    last_output = general_runs[last_run_id].output    │
│    input_text = f"[上次结果]{last_output[:8K}..." + input │
│  （仅作参考摘要，不保证数据管道可靠性）                │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 6. 执行（含重试循环）──────────────────────────────┐
│  run_deep_agent() / _execute_default()               │
│  agent_policy 注入：                                  │
│    network_enabled = task.network_enabled (admin-only)│
│    timeout_override = task.timeout_seconds            │
│  → 成功 → _on_success()                              │
│  → 失败（含重试耗尽）→ _on_failure()                  │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 7. 更新 task 统计 ─────────────────────────────────┐
│  UPDATE scheduled_tasks SET                          │
│    last_run_id = run_id,                             │
│    last_run_status = 'success'/'failed',             │
│    last_run_at = now(),                              │
│    total_runs = total_runs + 1,                      │
│    total_failures = total_failures + (1 if failed),  │
│    updated_at = now()                                │
│  WHERE task_id = %s                                  │
└──────────────────────────────────────────────────────┘
        ↓
┌─ 8. 通知 ───────────────────────────────────────────┐
│  if notify_on='always' OR (notify_on='failure' AND failed): │
│    notify_via_chat(user_id, task_name, result)       │
│  依赖检查：FEATURE_CHAT=false → 跳过通知 + log warn  │
└──────────────────────────────────────────────────────┘
```

### 字段写入责任表

| 字段 | 写入方 | 写入时机 |
|------|--------|---------|
| `scheduled_tasks.last_run_id` | scheduled worker | 步骤 7（执行完成后） |
| `scheduled_tasks.last_run_status` | scheduled worker | 步骤 7 |
| `scheduled_tasks.last_run_at` | scheduled worker | 步骤 7 |
| `scheduled_tasks.total_runs` | scheduled worker | 步骤 7（+1） |
| `scheduled_tasks.total_failures` | scheduled worker | 步骤 7（失败时 +1） |
| `scheduled_tasks.next_run_at` | scheduler 进程 | 见下方 next_run_at 同步点 |
| `scheduled_tasks.config_updated_at` | API (CRUD) | 仅在 create/update cron/interval/skill_id/input_text 等配置变更时修改 |
| `scheduled_tasks.is_active` | API (CRUD) | pause/resume/delete |
| `general_runs.scheduled_task_id` | scheduled worker | 步骤 4（INSERT 时写入） |
| `general_runs.options_json` | scheduled worker | 步骤 4（INSERT：`network_enabled`）+ retry 时追加 `retry_attempt` |
| `general_runs.status` | scheduled worker | 步骤 4(running) → 步骤 6(success/failed) |

### next_run_at 同步点

| 时机 | 写入方式 |
|------|---------|
| `_register_job()` | 从 APScheduler job 获取 `job.next_run_time`，写入 DB |
| job 触发执行后 | APScheduler 自动计算下次触发时间，通过 listener 回写 |
| pause | 设为 NULL |
| resume | `_register_job()` 后取新 `next_run_time` |
| reconcile 修复 | 同 `_register_job()` |

```python
# APScheduler listener：每次 job 执行后同步 next_run_at
def _on_job_executed(event):
    job = scheduler.get_job(event.job_id)
    if job and job.id.startswith("scheduled_"):
        task_id = job.id.removeprefix("scheduled_")
        next_time = job.next_run_time  # APScheduler 已计算好
        with get_conn() as conn:
            execute(conn, """
                UPDATE scheduled_tasks SET next_run_at = %s WHERE task_id = %s
            """, (next_time, task_id))
            conn.commit()

scheduler.add_listener(_on_job_executed, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR)
```

### 版本策略（冻结）

**跟随安装版本**（与用户手动执行行为一致）：
- 按 `skill_installs` 的 `pin_version` + `installed_version_id` 解析
- 技能发布新版本后，定时任务自动使用新版本
- 技能下线/删除 → 步骤 3 失败 → _on_failure + 通知用户

不在 scheduled_tasks 中冻结 skill_version_id。

**Tradeoff**：用户可能期望"一直用某个版本"而非自动跟随。但冻结版本会导致旧版本无法下线清理，且与手动执行行为不一致。**API 响应中会明确展示当前使用的版本 ID + 名称**，技能升级后任务详情页可见变化。如后续有用户投诉，可补 `pin_version_id` 可选字段。

---

## 5. 沙盒生命周期

每次定时触发 = 全新短命沙盒。与手动调用完全一致。`/work` 随沙盒销毁，`/output` 持久化到 `storage/artifacts/`，stdout 存入 `general_runs.output`。

---

## 6. 网络访问

### V1：admin-only

```python
# 创建定时任务时校验
if task_config.network_enabled:
    if not is_admin:
        raise HTTPException(403, "联网执行仅限管理员")
```

不提供 per-skill 域名 allowlist（远期能力）。admin 用户自行承担联网风险。

### 运行时

```python
# run_deep_agent 中
network_enabled = agent_policy.get("network_enabled", False)
with create_sandbox_session(
    ...,
    network_disabled=not network_enabled,
) as session:
```

instructions 动态调整：联网 → "可以联网（HTTP 请求可用）"；不联网 → "不能联网"。

### 兼容性扫描器适配

`compatibility_scanner.py` 中 `network_access` 从 `incompatible` 改为 `restricted`（需 admin 授权）。

**`restricted` 消费者行为**：可发布、可安装、可导入。UI 标注"需管理员授权联网执行"。发布/安装链路不阻断，仅在运行时校验 admin 权限。

### 审计

审计记录：`network_enabled` 写入 `general_runs.options_json`（已有 JSON 列，追加 `{"network_enabled": true}`）。

---

## 7. 通知系统

### 独立通知会话

```python
_NOTIFY_SESSION_TITLE = "📋 定时任务通知"

def notify_via_chat(user_id: str, task_name: str, result: dict) -> None:
    settings = get_settings()
    if not settings.feature_chat:
        logger.warning("FEATURE_CHAT disabled, skipping notification for task %s", task_name)
        return

    with get_conn() as conn:
        # 复用或创建通知专用 session
        row = fetch_one(conn, """
            SELECT session_id FROM chat_sessions
            WHERE user_id = %s AND title = %s AND status = 'active'
            ORDER BY created_at DESC LIMIT 1
        """, (user_id, _NOTIFY_SESSION_TITLE))

        session_id = row["session_id"] if row else create_session(
            conn, user_id=user_id, title=_NOTIFY_SESSION_TITLE
        )["session_id"]

        # 写入通知消息
        status = result.get("status", "unknown")
        if status == "success":
            content = f"定时任务「{task_name}」执行完成\n\n{result.get('output', '')[:2000]}"
        else:
            content = f"定时任务「{task_name}」执行失败\n\n错误：{result.get('error', 'unknown')}"
        append_message(conn, session_id, "assistant", content)
```

**Feature 依赖**：`FEATURE_CHAT=false` → 跳过通知 + 日志 warning。不阻塞任务执行。

---

## 8. 数据模型

### scheduled_tasks 表

```sql
CREATE TABLE IF NOT EXISTS scheduled_tasks (
    task_id             VARCHAR PRIMARY KEY,
    user_id             VARCHAR NOT NULL DEFAULT 'system',
    task_name           VARCHAR NOT NULL,

    -- 调度配置
    trigger_type        VARCHAR NOT NULL DEFAULT 'cron',
    cron_expression     VARCHAR,
    interval_seconds    INTEGER,
    timezone            VARCHAR NOT NULL DEFAULT 'Asia/Shanghai',  -- V1 仅允许此值

    -- 执行目标
    skill_id            VARCHAR NOT NULL,
    input_text          VARCHAR NOT NULL DEFAULT '',
    input_config_json   TEXT,
    network_enabled     BOOLEAN DEFAULT FALSE,      -- V1 admin-only
    timeout_seconds     INTEGER DEFAULT 600,

    -- 执行策略
    overlap_policy      VARCHAR DEFAULT 'skip',     -- 'skip' | 'allow'
    max_retries         INTEGER DEFAULT 0,
    retry_delay_seconds INTEGER DEFAULT 60,

    -- 通知
    notify_on           VARCHAR DEFAULT 'failure',  -- 'always' | 'failure' | 'never'

    -- Lease（overlap 控制）
    current_run_id      VARCHAR,            -- 当前占用的 run_id（NULL = 空闲）
    lease_acquired_at   TIMESTAMPTZ,        -- 租约获取时间

    -- 运行态统计
    is_active           BOOLEAN DEFAULT TRUE,
    last_run_id         VARCHAR,
    last_run_status     VARCHAR,
    last_run_at         TIMESTAMPTZ,
    next_run_at         TIMESTAMPTZ,
    total_runs          INTEGER DEFAULT 0,
    total_failures      INTEGER DEFAULT 0,

    -- 时间戳
    config_updated_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),  -- 仅 CRUD 操作修改
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()   -- 运行态+CRUD 都改
);
```

**V1 限制**：`timezone` 字段 API 层校验仅允许 `Asia/Shanghai`。远期开放需补 DST 规则。

### general_runs 扩展

```sql
ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS scheduled_task_id VARCHAR;
```

### 僵尸 run 清理

注意：`general_runs` 的时间列当前为 VARCHAR（ISO 字符串），不是 TIMESTAMPTZ。清理 SQL 需显式 cast：

```sql
UPDATE general_runs
SET status = 'failed',
    error_text = 'zombie run cleaned by scheduler',
    ended_at = to_char(NOW(), 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    error_stage = 'scheduler_cleanup'
WHERE scheduled_task_id IS NOT NULL
  AND status IN ('queued', 'running')
  AND COALESCE(started_at, created_at)::timestamptz
      < NOW() - INTERVAL '2 hours';
```

完整清理用 CTE 在同一语句中捕获命中的 run_id 并释放 lease：

```sql
WITH cleaned_runs AS (
    UPDATE general_runs
    SET status = 'failed',
        error_text = 'zombie run cleaned by scheduler',
        ended_at = to_char(NOW(), 'YYYY-MM-DD"T"HH24:MI:SS"Z"'),
        error_stage = 'scheduler_cleanup'
    WHERE scheduled_task_id IS NOT NULL
      AND status IN ('queued', 'running')
      AND COALESCE(started_at, created_at)::timestamptz
          < NOW() - INTERVAL '2 hours'
    RETURNING run_id
)
UPDATE scheduled_tasks
SET current_run_id = NULL, lease_acquired_at = NULL, updated_at = NOW()
WHERE current_run_id IN (SELECT run_id FROM cleaned_runs);
```

---

## 9. Scheduler 进程

```python
# backend/app/scheduler_main.py
from apscheduler.schedulers.blocking import BlockingScheduler

def main():
    scheduler = BlockingScheduler(
        job_defaults={"coalesce": True, "misfire_grace_time": 1},
    )

    _rebuild_jobs(scheduler)
    _cleanup_zombie_runs()

    # 周期对账（每 5 分钟）
    scheduler.add_job(
        func=_reconcile, args=(scheduler,),
        trigger="interval", minutes=5,
        id="__reconciler__", replace_existing=True,
    )

    # 监听 CRUD 事件（在独立线程中运行）
    threading.Thread(target=_listen_crud_events, args=(scheduler,), daemon=True).start()

    scheduler.start()  # 阻塞
```

---

## 10. API 设计

```
POST   /api/v1/scheduled-tasks                    创建（network_enabled 需 admin）
GET    /api/v1/scheduled-tasks                    列出（当前用户）
GET    /api/v1/scheduled-tasks/{task_id}          详情 + 最近执行记录
PATCH  /api/v1/scheduled-tasks/{task_id}          更新
DELETE /api/v1/scheduled-tasks/{task_id}          删除
POST   /api/v1/scheduled-tasks/{task_id}/run      手动触发 → TriggerResult
POST   /api/v1/scheduled-tasks/{task_id}/pause    暂停
POST   /api/v1/scheduled-tasks/{task_id}/resume   恢复
POST   /api/v1/scheduled-tasks/{task_id}/resume   恢复
POST   /api/v1/scheduled-tasks/preview-cron       Cron 预览（返回下 3 次执行时间）
GET    /api/v1/scheduled-tasks/selectable-skills  可选技能列表（已安装 + runnable）
```

**手动触发返回**：

```json
// accepted
{"status": "accepted", "run_id": "run-xxx"}

// skipped (overlap)
{"status": "skipped", "reason": "上一次执行尚未完成"}
```

**Cron 预览**：

```json
// POST /scheduled-tasks/preview-cron  body: {"cron_expression": "0 8 * * *"}
{"next_runs": ["2026-03-20T08:00:00+08:00", "2026-03-21T08:00:00+08:00", "2026-03-22T08:00:00+08:00"]}
```

### 创建校验

```python
# timezone V1 限制
if req.timezone != "Asia/Shanghai":
    raise HTTPException(422, "V1 仅支持 Asia/Shanghai 时区")

# 联网限制
if req.network_enabled and not is_admin:
    raise HTTPException(403, "联网执行仅限管理员")

# 频率限制
if req.trigger_type == "interval" and req.interval_seconds < settings.scheduler_min_interval_seconds:
    raise HTTPException(422, f"最小执行间隔 {settings.scheduler_min_interval_seconds} 秒")

# 数量限制
count = fetch_one(conn, "SELECT COUNT(*) AS cnt FROM scheduled_tasks WHERE user_id = %s", (user_id,))
if count["cnt"] >= settings.scheduler_max_tasks_per_user:
    raise HTTPException(403, f"每用户最多 {settings.scheduler_max_tasks_per_user} 个定时任务")
```

---

## 11. Feature Flag

```bash
FEATURE_SCHEDULER=false              # 总开关（API 返回 404 + 前端隐藏导航）
SCHEDULER_MAX_TASKS_PER_USER=10
SCHEDULER_MIN_INTERVAL_SECONDS=300   # 5 分钟
```

**前端 feature 暴露**：通过已有的 `/api/v1/features` 接口（`backend/app/api/v1/features.py`）返回 `scheduler: bool`。前端侧栏在 `buildSidebarData()` 中根据此字段条件插入"定时任务"菜单项。

---

## 12. 可观测性

| 指标 | 来源 | 告警 |
|------|------|------|
| scheduler 心跳 | `__reconciler__` job 执行日志 | 5 分钟无心跳 → 告警 |
| 触发成功率 | enqueue 成功/失败计数（日志） | 失败率 >5% |
| 执行耗时 P95 | `general_runs.duration_ms WHERE scheduled_task_id IS NOT NULL` | >timeout_seconds |
| 重试次数分布 | `general_runs.options_json->>'retry_attempt'` | 平均 >1 |
| overlap skip 率 | lease 获取失败计数（日志） | 仅监控 |
| 僵尸清理数 | 启动时清理计数（日志） | >0 时 warning |

---

## 13. 实施计划

### Phase 0：PoC 验证（2 天）

| # | 验证项 | 通过条件 |
|---|--------|---------|
| 0.1 | APScheduler 3.11 BlockingScheduler + CronTrigger | 独立进程按 cron 触发回调 |
| 0.2 | Redis pub/sub CRUD 通信 | FastAPI → scheduler 注册/移除 job |
| 0.3 | 独立 arq worker（scheduled queue） | enqueue → 独立 worker 执行 → DB 写入 |
| 0.4 | DB lease overlap 控制 | 上次还在跑 → 本次跳过 |
| 0.5 | 崩溃重启恢复 | kill scheduler → 重启 → job 从 DB 重建 |

### Phase 1：核心调度（3-4 天）

DB 表 + scheduler 进程 + scheduled worker + CRUD API + 僵尸清理 + 对账

### Phase 2：网络访问（1-2 天）

admin-only 联网 + compatibility_scanner 适配 + instructions 动态

### Phase 3：通知（1 天）

独立通知 session + feature 依赖检查

### Phase 4：前端（3-4 天）

详见 §17 前端 UI 设计。

**总计**：10-13 天（含 PoC）

---

## 14. V1 不做

| 能力 | 原因 |
|------|------|
| 重启补跑 | MemoryJobStore 不保留 next_fire_time |
| 非 admin 联网 | 需 per-skill 域名 allowlist |
| Webhook 通知 | SSRF + allowlist + HMAC |
| 任务链 | 需 DAG/cycle detection |
| 多副本 scheduler | 需 leader election |
| 持久化 /data 挂载 | adapter 扩展 |
| DST / 多时区 | V1 限 Asia/Shanghai |

---

## 15. 部署与回滚

### 新增进程

| 进程 | 入口 | 守护 | 依赖 |
|------|------|------|------|
| scheduler | `python -m app.scheduler_main` | systemd / supervisor | Redis, PostgreSQL |
| scheduled-worker | `arq app.scheduled_worker.ScheduledWorkerSettings` | systemd / supervisor | Redis, PostgreSQL |

### 启动顺序

```
1. PostgreSQL（已有）
2. Redis（已有）
3. FastAPI（已有）
4. arq worker（已有，default queue）
5. scheduled-worker（新增，scheduled queue）  ← 先于 scheduler 启动
6. scheduler（新增）                          ← 最后启动
```

scheduler 最后启动，确保 worker 已就绪接收任务。

### 回滚步骤

1. `FEATURE_SCHEDULER=false` + 重启 FastAPI → API 返回 404
2. 停 scheduler 进程 → 不再触发
3. 停 scheduled-worker → 队列中未执行的 job 留在 Redis，下次启动可恢复
4. 如需彻底清理：`UPDATE scheduled_tasks SET is_active = false`

### 日志

| 进程 | 日志标识 |
|------|---------|
| scheduler | `scheduler_main` logger |
| scheduled-worker | `scheduled_worker` logger |
| 对账 | `scheduler_main.reconcile` |
| 僵尸清理 | `scheduler_main.cleanup` |

---

## 16. 测试矩阵

| 场景 | 预期 |
|------|------|
| cron 正常触发 | general_runs 有记录，scheduled_task_id 关联 |
| interval 正常触发 | 同上 |
| overlap=skip + 上次在跑 | 本次跳过，无新 run |
| overlap=allow + 上次在跑 | 并发执行 |
| pause → 不触发 → resume → 触发 | 暂停期间无 run |
| interval resume | 从 resume 时刻重新起算 |
| 手动触发 | 立即执行，不影响 cron |
| scheduler 崩溃重启 | job 从 DB 重建，不补跑错过的触发 |
| 对账修正（DB 有内存无） | 5 分钟内自动注册 |
| 对账修正（内存有 DB 无） | 5 分钟内自动移除 |
| 失败 + max_retries=2 | 重试 2 次后 failed |
| 失败 + notify_on=failure | 通知 session 有消息 |
| FEATURE_CHAT=false + notify | 跳过通知 + log warning |
| network_enabled + 非 admin | 403 |
| 超过 max_tasks_per_user | 403 |
| interval < 最小间隔 | 422 |
| timezone ≠ Asia/Shanghai | 422 |
| 僵尸清理（queued 无 started_at） | COALESCE(started_at, created_at) 命中 |
| 僵尸清理同时释放 lease | CTE：cleaned_runs → UPDATE scheduled_tasks SET current_run_id=NULL |
| 技能下线后触发 | 步骤 3 失败 → 通知用户 |
| **v5/v6 新增机制** | |
| config_updated_at 对账修正（配置变更） | cron/interval 改了 → 5 分钟内 job 重注册，节拍更新 |
| config_updated_at 对账不误判（运行态更新） | 执行完成只改 updated_at，对账不触发重注册 |
| 同一 run_id 重试（attempt 0→1→2） | general_runs 仅一条记录，options_json.retry_attempt 递增 |
| 重试期间 overlap=skip | retry 持有 lease → 新触发被跳过 |
| 重试 enqueue 失败 | 立即 failed + 释放 lease + 通知 |
| next_run_at listener 回写 | job 执行后 DB next_run_at 更新为下次触发时间 |
| next_run_at pause 后清空 | pause → next_run_at=NULL |
| next_run_at resume 后恢复 | resume → next_run_at = 新计算值 |

---

## 17. 前端 UI 设计

### 17.1 功能归属与权限

**定时任务是 member/admin 级能力**，viewer 不可见不可访问。

| 角色 | 能力 |
|------|------|
| viewer | ❌ 侧栏不展示、路由 guard 拦截、API 403 |
| member | 创建/管理**自己的**定时任务，选择已安装技能 |
| admin | 同上 + 创建联网任务 + 查看所有用户任务（远期） |

**前端 guard**：侧栏在 `buildSidebarData()` 中仅对 `role !== "viewer"` 且 `features.scheduler` 时插入菜单。页面组件顶部检查角色，viewer 重定向到首页。

**路由归属**：放在 `(reviewer)` 分组（工作台级），与 Chat、通用任务同级。

```
frontend/src/app/(reviewer)/scheduled-tasks/
├── page.tsx                    # 任务列表页
└── [taskId]/
    └── page.tsx                # 任务详情页（含执行历史）
```

**导航入口**：`(reviewer)` 侧栏新增"定时任务"菜单项（位于"通用任务"下方）。

**Feature gating（唯一实现路径）**：

侧栏：在现有 `buildSidebarData({ chatEnabled, studioEnabled, role, ... })` 中，workspace items 区域条件插入。贴近当前签名和结构：

```typescript
// sidebar-data.ts buildSidebarData() 中的 workspace items 区域
// 在"通用任务"项之后条件插入
...(schedulerEnabled && role !== "viewer" ? [{
  title: "定时任务",
  url: "/scheduled-tasks",
  icon: Clock,
}] : []),
```

`schedulerEnabled` 从 features API 获取（与 `chatEnabled`、`studioEnabled` 同源）。

**唯一做法**：每个 page.tsx 顶部显式检查 feature + viewer。不依赖不存在的 reviewer 级 route guard。

```typescript
// (reviewer)/scheduled-tasks/page.tsx 和 [taskId]/page.tsx 顶部均加：
"use client";

const { user } = useAuth();  // auth-context.tsx 已有
const router = useRouter();

// viewer gate（现有 AuthGuard 不覆盖 reviewer 路由，必须显式检查）
useEffect(() => {
  if (user && user.role === "viewer") router.replace("/");
}, [user]);

// feature gate（复用现有 helper + 类型）
const [features, setFeatures] = useState<FeatureFlags | null>(null);
useEffect(() => {
  getFeatureFlags().then(setFeatures);  // lib/api.ts 已有
}, []);
if (features && !features.scheduler) {
  router.replace("/");
  return null;
}
```

两个页面（列表 + 详情）都加此检查，不遗漏。

### 17.2 任务状态模型（冻结）

**前端显示态**由 API 字段派生，不发明新字段：

状态派生见 §17.2 后半段 `config_error_reason` 版本（唯一定义）。

**V1 前端只暴露 `overlap_policy=skip`**。后端 API 仍支持 `allow`，但创建/编辑 Dialog 中不展示此选项（默认 skip）。原因：单个 `current_run_id` 无法正确表示多并发 run，`allow` 的 UI 显示态需要 `running_run_count` 等额外字段，远期再补。

**V1 allow 兼容策略**：如果 API 返回 `overlap_policy=allow` 的任务（通过 API 直接创建），前端**统一按 skip 规则处理**：
- 列表/详情：正常展示，详情卡片显示"重叠: 允许并发"（只读文案）
- 操作可用性：**与 skip 完全一致**（executing 时手动触发禁用）——不为 allow 单独开路径
- 编辑 Dialog：不展示重叠选项，保存时 PATCH 不覆盖 `overlap_policy`（保留原值）

这样 V1 操作矩阵只有一套，不分 skip/allow。远期支持 allow 时再扩展。

**Badge 映射**：

| 显示态 | Badge | 文案 |
|--------|-------|------|
| `active` | `bg-green-100 text-green-700` | 运行中 |
| `paused` | `bg-zinc-100 text-zinc-700` | 已暂停 |
| `executing` | `bg-blue-100 text-blue-700` | 执行中 |
| `error` | `bg-red-100 text-red-700` | 配置异常 |

**筛选**绑定同一套状态（唯一定义见 `deriveDisplayStatus` 优先级裁决段落）。

**`config_error_reason` 字段**：API 在返回列表/详情时动态计算（非 DB 持久化），与后端执行路径（状态机步骤 3）使用**同一套检测逻辑**：

```python
def _check_task_config(conn, task: dict) -> str | None:
    """返回 error reason 或 None（健康）。与 execute 步骤 3 的校验一致。"""
    skill = fetch_one(conn, "SELECT skill_id, status FROM skills WHERE skill_id = %s", (task["skill_id"],))
    if not skill or skill["status"] != "published":
        return "skill_missing"       # 技能不存在或已下线
    version = _resolve_version(conn, task["skill_id"], task["user_id"])
    if not version:
        return "version_unavailable"  # 无已发布版本
    if version.get("runtime_mode") == "deep_agent" and version.get("runtime_status") != "ready":
        return "runtime_not_ready"    # deep_agent 运行时未就绪
    return None
```

**config_error_reason → UI 文案统一映射**（前端唯一引用此表，列表/详情/Alert 共用）：

```typescript
const CONFIG_ERROR_COPY: Record<string, { badge: string; alert: string }> = {
  skill_missing:       { badge: "技能已下线",   alert: "关联技能已下线，任务无法继续执行。请编辑任务更换技能或删除任务。" },
  version_unavailable: { badge: "无可用版本",   alert: "技能无已发布版本，任务无法执行。请联系技能发布者。" },
  runtime_not_ready:   { badge: "运行时未就绪", alert: "技能运行时未就绪（deep_agent 模式）。请等待 preflight 完成或联系管理员。" },
};
// null → 不显示 badge/alert
```

列表页 Badge、详情页 Alert、筛选提示统一从此表取值。新增异常类型只需扩展此表。

前端 `deriveDisplayStatus`（唯一定义，优先级从高到低）：

```typescript
function deriveDisplayStatus(task: ScheduledTask): TaskDisplayStatus {
  if (!task.is_active) return "paused";
  if (task.current_run_id) return "executing";         // executing 优先于 error
  if (task.config_error_reason) return "error";
  return "active";
}
```

**优先级裁决**：`executing > error`。正在执行的任务始终显示为"执行中"（蓝色），配置异常作为 secondary warning（详情页 Alert 仍展示）。理由：用户最关心"当前有没有在跑"，配置异常在下次触发时才会阻断。

筛选对应调整——"执行中"和"配置异常"互斥（同一任务不会同时出现在两个筛选中）：

| 筛选项 | 后端查询条件 |
|--------|------------|
| 全部 | 无过滤 |
| 运行中 | `is_active=true AND current_run_id IS NULL AND config_error_reason IS NULL` |
| 执行中 | `current_run_id IS NOT NULL` |
| 已暂停 | `is_active=false` |
| 配置异常 | `current_run_id IS NULL AND config_error_reason IS NOT NULL` |

### 17.3 动作反馈契约（冻结）

| 动作 | API 返回 | 前端反馈 |
|------|---------|---------|
| 手动触发 | `{status: "accepted", run_id: "..."}` | Toast "已触发执行" + 列表刷新 |
| 手动触发（overlap skip） | `{status: "skipped", reason: "上一次执行尚未完成"}` | Toast warning "已跳过：上一次执行尚未完成" |
| 暂停 | `{...task, is_active: false}` | Switch 翻转 + Toast "已暂停，不影响正在执行的任务" |
| 恢复 | `{...task, is_active: true}` | Switch 翻转 + Toast "已恢复" |
| 删除 | `204` | AlertDialog 确认 "删除后不可恢复，当前执行不受影响" → 列表移除 |
| 删除（有 run 在跑） | `204`（删除定义，run 继续跑完） | 同上，Toast 补充 "正在执行的任务会继续完成" |

**关键语义**：暂停/删除只影响**未来调度**，不中断当前 run。前端文案必须明确传达。

### 17.4 任务列表页

**布局**：参考 `(reviewer)/reviews/page.tsx` 模式。

```
┌─────────────────────────────────────────────────────────┐
│  Header: 工作台 > 定时任务                  [+ 新建任务]  │
├─────────────────────────────────────────────────────────┤
│  筛选条: [状态 ▾]  [技能 ▾]  [搜索任务名...]  [重置]      │
├────┬──────────┬────────┬──────────┬──────┬──────┬───────┤
│ ⏻  │ 任务名称  │ 技能    │ 调度规则  │ 下次 │ 上次 │ 操作  │
├────┼──────────┼────────┼──────────┼──────┼──────┼───────┤
│ 🟢 │ 每日药价  │ 药价监控 │ 每天 08:00│ 明天 │ ✅ 今天│ ⋯    │
│ 🔵 │ 周报生成  │ 审查汇总 │ 每周一 09│ 下周一│ ⏳ 执行中│ ⋯   │
│ ⚫ │ 数据采集  │ 价格采集 │ 每2小时  │ —    │ ❌ 昨天│ ⋯    │
│ 🔴 │ 旧任务   │ (已下线) │ 每天 10:00│ —   │ ❌ 失败│ ⋯    │
├────┴──────────┴────────┴──────────┴──────┴──────┴───────┤
│  分页: ← 1 2 3 →                        每页 10 ▾      │
└─────────────────────────────────────────────────────────┘
```

**表格列**：

| 列 | 字段 | 说明 |
|----|------|------|
| 启停 | Switch on `is_active` | 直接切换。**executing 时仍可用**（暂停只影响未来调度） |
| 任务名称 | `task_name` | 点击进入详情。error 状态加 ⚠️ 图标 |
| 技能 | `skill_name` | 技能下线时显示 "(已下线)" + 红色文字 |
| 调度规则 | cron/interval 人读格式 | |
| 下次执行 | `next_run_at` | 暂停/error 时显示 "—" |
| 上次执行 | `last_run_status` + `last_run_at` | Badge + 相对时间 |
| 操作 | DropdownMenu | 手动触发、编辑、删除（见下方可用性规则） |

**操作可用性规则**：

| 操作 | active | executing | paused | error |
|------|--------|-----------|--------|-------|
| 手动触发 | ✅ | ❌（V1 skip-only，必然被跳过） | ❌ | ❌ |
| 编辑 | ✅ | ✅ | ✅ | ✅ |
| 暂停/恢复 | ✅ 暂停 | ✅ 暂停（不中断当前 run） | ✅ 恢复 | ✅ 暂停 |
| 删除 | ✅ | ✅（文案："当前执行会继续完成"） | ✅ | ✅ |

**筛选"技能"下拉数据源**：由列表 API `GET /scheduled-tasks` 响应中新增 `distinct_skills: [{skill_id, skill_name}]` 字段返回（从当前用户所有任务中去重，包含已下线技能）。不复用 `selectable-skills` 接口（那个只返回 runnable 技能，不含已下线的）。

**空态**：无任务时显示 illustration + "还没有定时任务，创建一个试试" + 创建按钮。

**错误态**：API 失败时显示 Alert "加载失败，请稍后重试" + 重试按钮。

### 17.5 创建/编辑对话框

Dialog 组件，`max-h-[80vh] overflow-y-auto`。

**表单字段**：

| 区域 | 字段 | 组件 | 校验 |
|------|------|------|------|
| 基本信息 | 任务名称 * | Input | 必填 1-100 字符 |
| | 选择技能 * | Select（数据源：后端专用接口 `GET /scheduled-tasks/selectable-skills`，返回 `[{skill_id, skill_name}]`。后端逻辑：`skill_installs WHERE user_id IN (user, 'system') AND status='active'` → JOIN skills/versions → 过滤 `execution_profile='general_flexible'` + `is_published=1` + deep_agent 需 `runtime_status='ready'`。与 chat_tools `execute_list_skills` 的 runnable 判定一致。option value = `skill_id`，display = `skill_name`） | 必填 |
| | 输入内容 | Textarea | 可选 |
| 调度配置 | 调度方式 | RadioGroup (cron / interval) | 必填，互斥 |
| | Cron 快捷 | Select + 时间 Input | cron 模式必填 |
| | 高级 Cron | Input | cron 表达式合法性 |
| | 固定间隔 | Input (数字) + 单位 Select (分/时) | ≥ 最小间隔 |
| 执行策略 | 失败重试 | Input (次数) + Input (间隔秒) | 0-5 次 |
| | 执行超时 | Input (秒) | 1-3600 |
| | 🔒 允许联网 | Switch（仅 admin 可见） | |
| 通知 | 通知时机 | RadioGroup (always / failure / never) | 默认 failure |

**Cron 预览**：由**后端接口**返回（`POST /scheduled-tasks/preview-cron`），避免前后端解析不一致。

```typescript
// 后端返回
{ next_runs: ["2026-03-20T08:00:00+08:00", "2026-03-21T08:00:00+08:00", ...] }
```

前端实时调用（debounce 500ms），展示"接下来 3 次执行时间"。

### 17.6 任务详情页

路由：`/(reviewer)/scheduled-tasks/[taskId]`

```
┌───────────────────────────────────────────────────────┐
│  Header: 工作台 > 定时任务 > 每日药品价格采集            │
├───────────────────────────────────────────────────────┤
│  ┌─── 任务信息 Card ────────────────────────────────┐ │
│  │ 任务名称: 每日药品价格采集                         │ │
│  │ 技能: 药品价格监控 (v3)     状态: 🟢 运行中        │ │
│  │ 调度: 每天 08:00            下次: 明天 08:00      │ │
│  │ 重叠: 跳过    重试: 2次     超时: 600s            │ │
│  │ 联网: ✅      通知: 仅失败                        │ │
│  │ 统计: 共 15 次，失败 1 次                         │ │
│  │                                                   │ │
│  │ [编辑] [手动执行] [暂停] [删除]                    │ │
│  └───────────────────────────────────────────────────┘ │
│                                                       │
│  ┌─── 执行历史 Card ────────────────────────────────┐ │
│  │ ┌──────┬────────┬────────┬────────┬─────────────┐│ │
│  │ │ 状态 │ 开始   │ 耗时   │ 重试   │ 输出预览    ││ │
│  │ ├──────┼────────┼────────┼────────┼─────────────┤│ │
│  │ │ ✅   │ 今天   │ 45s    │ 0      │ 采集 342 条 ││ │
│  │ │ ✅   │ 昨天   │ 38s    │ 0      │ ▶ 展开      ││ │
│  │ │ ❌   │ 前天   │ 120s   │ 2      │ 连接超时    ││ │
│  │ └──────┴────────┴────────┴────────┴─────────────┘│ │
│  │ （最近 20 条，无分页）                              │ │
│  └───────────────────────────────────────────────────┘ │
└───────────────────────────────────────────────────────┘
```

**Run 诊断入口**：点击行 inline 展开完整输出（Collapsible）。不跳转独立 run 详情页。

**数据获取方案**：`ScheduledTaskDetail.recent_runs` 返回**最近 20 条**（后端 `ORDER BY started_at DESC LIMIT 20`），V1 无分页。每条只含 `output_preview`（前 100 字符）。展开时**按需请求** run 完整数据：

```typescript
// 复用已有的 general-tasks API（frontend/src/lib/api.ts 中已有）
// getGeneralTask(runId): Promise<GeneralTaskDetail>
// GET /api/v1/general-tasks/{run_id}

// 按 run_id 键控的缓存（支持多行同时展开）
type RunDetailCache = Record<string, {
  loading: boolean;
  output: string | null;
  error: string | null;
  errorStage: string | null;
}>;

const [runDetails, setRunDetails] = useState<RunDetailCache>({});

const onExpand = async (runId: string) => {
  const cached = runDetails[runId];
  if (cached && !cached.error) return;  // 已成功加载则跳过；失败允许重试
  setRunDetails(prev => ({ ...prev, [runId]: { loading: true, output: null, error: null, errorStage: null } }));
  try {
    const run = await getGeneralTask(runId);  // ← 已有 helper
    setRunDetails(prev => ({ ...prev, [runId]: {
      loading: false,
      output: run.output || null,
      error: run.error || null,
      errorStage: run.error_stage || null,
    }}));
  } catch {
    setRunDetails(prev => ({ ...prev, [runId]: { loading: false, output: null, error: "加载失败", errorStage: null } }));
  }
};
```

不在 `ScheduledTaskDetail.recent_runs` 中塞完整 output（避免详情接口过重）。

**技能版本展示**：任务信息卡片中展示 `技能名 (版本名)`，直接使用 `skill_name` + `current_skill_version_name`（API 返回的可读字符串），不使用 `current_skill_version_id` 拼接 UI。

**"配置异常"状态**：`config_error_reason` 非空时，任务信息卡片顶部显示 Alert，文案从 `CONFIG_ERROR_COPY[reason].alert` 取值。

### 17.7 通知会话标识

Chat 侧栏中对通知会话加视觉区分。**不靠标题字符串识别**（标题可被用户修改），改用 `chat_sessions` 表新增的稳定字段。

**后端改动**：`chat_sessions` 表新增 `session_type VARCHAR DEFAULT 'chat'`。通知服务创建 session 时写入 `session_type='scheduled_notify'`。API 返回 session 列表时包含此字段。`PATCH /sessions` 不允许修改 `session_type`。

```sql
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS session_type VARCHAR DEFAULT 'chat';
```

**前端识别**：

```typescript
// chat/layout.tsx 会话列表中
const isNotifySession = session.session_type === "scheduled_notify";

<div className={cn(
  "px-3 py-2 rounded-md cursor-pointer",
  isActive && "bg-[rgba(174,86,48,0.08)]",
  isNotifySession && "border-l-2 border-amber-400"
)}>
  {isNotifySession && <Bell className="h-3.5 w-3.5 mr-1.5 text-amber-500 inline" />}
  <span>{session.title}</span>
</div>
```

**ChatSession 类型契约变更**：

前端 `api.ts` 中 `ChatSession` 类型新增：
```typescript
export type ChatSession = {
  // ... 现有字段 ...
  session_type: "chat" | "scheduled_notify";  // 新增
};
```

后端 API 影响：

| 接口 | 变化 |
|------|------|
| `GET /chat/sessions` | 返回中包含 `session_type` |
| `GET /chat/sessions/{id}` | 返回中包含 `session_type` |
| `POST /chat/sessions` | 不接受 `session_type`（默认 `"chat"`，通知 session 由后端 notify_service 创建） |
| `PATCH /chat/sessions/{id}` | `session_type` **不可修改**（不在 `allowed` 字段集中） |

`chat_service.get_session()` 的 SELECT 已包含所有列（显式列表需补 `session_type`）。`list_sessions()` 同理。

### 17.8 API 类型定义

```typescript
// frontend/src/lib/api.ts 新增

export type ScheduledTask = {
  task_id: string;
  user_id: string;
  task_name: string;
  trigger_type: "cron" | "interval";
  cron_expression: string | null;
  interval_seconds: number | null;
  timezone: string;
  skill_id: string;
  skill_name?: string;
  input_text: string;
  network_enabled: boolean;
  timeout_seconds: number;
  overlap_policy: "skip" | "allow";
  max_retries: number;
  retry_delay_seconds: number;
  notify_on: "always" | "failure" | "never";
  is_active: boolean;
  // 实时状态（lease 驱动）
  current_run_id: string | null;       // 非空 = 正在执行
  current_run_status?: string | null;  // "running" | null
  // 历史统计
  last_run_id: string | null;
  last_run_status: "success" | "failed" | null;
  last_run_at: string | null;
  next_run_at: string | null;
  total_runs: number;
  total_failures: number;
  // 异常标记（API 动态计算，与执行路径步骤 3 同逻辑）
  config_error_reason: string | null;  // null=健康, "skill_missing"/"version_unavailable"/"runtime_not_ready"
  created_at: string;
};

export type ScheduledTaskDetail = ScheduledTask & {
  recent_runs: Array<{
    run_id: string;
    status: string;
    started_at: string;
    duration_ms: number | null;
    output_preview: string;
    retry_attempt: number;
  }>;
  current_skill_version_id?: string;
  current_skill_version_name?: string;
};

export type CreateScheduledTaskReq = {
  task_name: string;
  skill_id: string;
  input_text?: string;
  trigger_type: "cron" | "interval";
  cron_expression?: string;
  interval_seconds?: number;
  network_enabled?: boolean;
  timeout_seconds?: number;
  overlap_policy?: "skip" | "allow";
  max_retries?: number;
  retry_delay_seconds?: number;
  notify_on?: "always" | "failure" | "never";
};

export type TriggerResult = {
  status: "accepted" | "skipped";
  run_id?: string;
  reason?: string;
};

// API 函数
export async function listScheduledTasks(params?: {
  status?: string; skill_id?: string; keyword?: string;
  limit?: number; offset?: number;
}): Promise<{
  items: ScheduledTask[];
  total: number;
  distinct_skills: Array<{ skill_id: string; skill_name: string }>;  // 筛选用
}>;

export async function getScheduledTask(taskId: string): Promise<ScheduledTaskDetail>;
export async function createScheduledTask(req: CreateScheduledTaskReq): Promise<ScheduledTask>;
export async function updateScheduledTask(taskId: string, req: Partial<CreateScheduledTaskReq>): Promise<ScheduledTask>;
export async function deleteScheduledTask(taskId: string): Promise<void>;
export async function triggerScheduledTask(taskId: string): Promise<TriggerResult>;
export async function pauseScheduledTask(taskId: string): Promise<ScheduledTask>;
export async function resumeScheduledTask(taskId: string): Promise<ScheduledTask>;
export async function listSelectableScheduledSkills(): Promise<Array<{ skill_id: string; skill_name: string }>>;
export async function previewCron(cron: string): Promise<{ next_runs: string[] }>;
```

### 17.9 前端工作拆分

| # | 任务 | 文件 | 工期 |
|---|------|------|------|
| 4.1 | API 类型 + 函数 + TriggerResult | `lib/api.ts` | 0.5 天 |
| 4.2 | 列表页（表格 + 状态派生 + 筛选 + 空态/错误态） | `(reviewer)/scheduled-tasks/page.tsx` | 1 天 |
| 4.3 | 创建/编辑 Dialog（Cron 快捷 + 后端预览 + 角色 gating） | `components/scheduled-tasks/TaskDialog.tsx` | 1.5 天 |
| 4.4 | 详情页（任务信息 + 执行历史 Collapsible + 异常 Alert） | `(reviewer)/scheduled-tasks/[taskId]/page.tsx` | 1 天 |
| 4.5 | 通知 session 标识 | `chat/layout.tsx` | 0.5 天 |
| 4.6 | 侧栏导航 + feature gating | `sidebar-data.ts` + 路由 guard | 0.5 天 |

**总计**：5 天（较 v6 增加 1 天，覆盖状态派生 + 动作反馈 + 异常态 + Cron 后端预览）
