# `/skill-runs` 唯一正式入口收敛方案（v12，2026-04-16）

## 0. 结论先行

`v12` 是 `v11` 的最后一轮极小补丁版。

本版**不改主模型**，只补 4 个最后的边角：

1. **claim 改成原子 `UPDATE ... WHERE ... AND cancel_requested_at IS NULL RETURNING`**
2. **Redis 终态广播增加 3 次重试**
3. **Redis drain 检查明确以 `redis-cli --scan` 为主路径，Python 片段只作备选**
4. **广播落层、reconcile 数据源与 cutover issue 创建时点写死**

换句话说：

> `v12` 不是新方案，而是把 `v11` 再打一层很小的补丁，让最后几处“实施时可能问一句”的点也有明确答案。

---

## 1. 主模型（冻结，不再变化）

## D1. 执行层字段：`runner_scope`

只负责执行层分流：

- `general`
- `case`

## D2. 存储策略字段：`entry_shell_policy`

authoring / version 级字段：

- `auto`
- `chat`
- `general_run`
- `case_workspace`

## D3. 前端消费字段：`preferred_entry_shell`

前端只消费：

- `chat`
- `general_run`
- `case_workspace`

约束：

- API 不返回 `null`
- API 不返回 `auto`
- 前端不得读取 `launch_contract.mode`
- 前端不得读取 `entry_shell_policy`

## D4. 单一 resolver

后端统一通过一个 resolver 产出最终壳，例如：

- `skill_service.resolve_preferred_entry_shell(...)`

规则：

1. 先读 `entry_shell_policy`
2. 若非 `auto`，直接返回
3. 若为 `auto`，按统一规则解析
4. 始终输出非空 `preferred_entry_shell`

## D5. resolver 计算时机与数据面

明确选型：

- **读时现算**

同时写死一个实现约束：

- resolver 只接受 **已 preload 完整所需字段** 的 row/dict
- resolver **不得内部再发 DB 查询**

也就是说：

> 所有调用 resolver 的 API，必须在 SQL 层一次性 JOIN/取齐 `skill_versions` 所需字段，避免 N+1。

基线目标：

- 批量查询 `p95 < 10ms`

---

## 2. `auto` 模式的最终壳规则

## 2.1 case

若：

- `runner_scope = case`

则：

- `preferred_entry_shell = case_workspace`

## 2.2 general

若：

- `runner_scope = general`
- 且 `entry_shell_policy = auto`

则按以下顺序解析：

### A. 迁移期 chat-first general

若满足任一条件：

- `launch_contract.mode = 'workspace'`
- 或 skill 在“现有 pinned chat / chat-artifact general 白名单”中

则：

- `preferred_entry_shell = chat`

### B. deep-agent general

若：

- `runtime_adapter = deep_agent`

则：

- `preferred_entry_shell = chat`

### C. 结构化/一次性 general

若满足任一条件：

- `runtime_adapter in {'prompt', 'workflow'}`
- 或无法证明其属于 chat-first general

则：

- `preferred_entry_shell = general_run`

## 2.3 `launch_contract.mode` 的退场时点

`launch_contract.mode = 'workspace'` 只是迁移桥，不是永久输入。

冻结规则：

- **Phase 2**：resolver 允许读取该信号
- **Phase 3 完成后**：所有历史 chat-first general 都应已显式写入 `entry_shell_policy = chat`
- **Phase 3 之后**：从 resolver 中移除 `launch_contract.mode = 'workspace'` 这条判断

---

## 3. chat-first general 迁移

## 3.1 迁移信号

当前主入口是否进入 chat，只认：

- `launch_contract.mode = 'workspace'`

不再使用：

- `execution_profile = general_flexible`

## 3.2 迁移清单规则

Phase 2 前产出 chat-first general 清单：

1. `launch_contract.mode = 'workspace'`
2. 且 `skill_scope = general`
3. 对“历史 pinned session 使用数 > 0”做人工抽样确认

迁移动作：

- 这些 skill 默认写入 `entry_shell_policy = chat`

其他 general skill：

- 保持 `entry_shell_policy = auto`
- resolver 默认保守落 `general_run`

---

## 4. 路由角色冻结

## 4.1 `/skills/[skillId]/run`

canonical entry URL。

职责：

- 外部 deep link / 通知 / 文档统一命中
- 读取 `preferred_entry_shell`
- 再分流：
  - `chat` -> `/skills/[skillId]/chat`
  - `general_run` -> structured general run
  - `case_workspace` -> `/skills/[skillId]/case`

## 4.2 `/skills/[skillId]/chat`

正式 chat 壳。

## 4.3 `/skills/[skillId]/case`

正式 case 独立工作台。

## 4.4 `/skills/[skillId]/workspace`

只做兼容跳转：

- `/skills/[skillId]/workspace` -> `/skills/[skillId]/chat`

## 4.5 `/skill-run/[skillId]`

只做兼容跳转：

- `/skill-run/[skillId]` -> `/skills/[skillId]/run`

## 4.6 快路径与 canonical

内部页面如果已知 `preferred_entry_shell`，可直接跳目标壳。

但：

- 外部分享
- 通知
- 文档/帮助页

统一使用：

- `/skills/[skillId]/run`

作为 canonical 链接。

---

## 5. `/reviews/new` 与旧 review 入口

## 5.1 `/reviews/new`

Phase 2 起退出正式入口。

正式路径改为：

1. 从 skill 视角选择 skill
2. case skill 进入 `/skills/[skillId]/case`
3. 在 case workspace 内完成上传/选择与运行

## 5.2 多 skill / 多 review_types 复合运行

明确取消：

- Phase 2 起，一次正式 run 只对应一个 skill

未来若有需要：

- 以新的 `skill bundle / composite run` 能力重建

## 5.3 `/api/v1/reviews`

Phase 2：

- `410 Gone`
- `Deprecation` header
- `Link: /api/v1/skill-runs`

## 5.4 `/reviews/[runId]`

固定过渡策略：

- **Step B 清理完成后 90 天内**：返回 `200 + 说明页`
  - 文案：该历史运行已清理，请从 Skill 重新发起运行
- **90 天后**：返回 `410 Gone`

### 实施载体

实现层使用：

- `NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE`

规则：

- 该日期从 **Step B 清理完成日** 起算
- 由 release owner 在同一次 cutover PR / 配置变更中写入
- 比较时统一使用 **UTC 日期字符串**：
  - `new Date().toISOString().slice(0, 10) < NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE`
- `/reviews/[runId]` route 自行判断：
  - `today < NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE` -> `200 + 说明页`
  - 否则 -> `410`

### 回收要求

cutover PR 同时创建 tracking issue：

- `reviews-sunset-cleanup`

要求：

- due date = `NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE + 30 天`
- owner = release owner
- 形式：在 cutover tracking issue 下，由 release owner 创建 linked issue

到期后删除：

- `/reviews/[runId]` 路由
- `NEXT_PUBLIC_REVIEWS_DETAIL_SUNSET_DATE`
- 相关说明页组件

明确不做：

- 跳 `/skill-runs/[runId]`

---

## 6. Phase 1：case durable queue 收口

## 6.1 目标

Phase 1 只修真正有问题的部分：

- case create stranded queued
- retry/cancel 旧线程回路
- enqueue 不可观测

## 6.2 case create

### P1-A. durable queue create

`/skill-runs` 的 case path 不再调用 `create_review_with_progress()`。

### P1-B. 状态机

case run 固定：

1. `enqueueing`
2. `queued`
3. `running`
4. `success / failed / blocked / cancelled`

### P1-C. queue 交接

流程固定：

1. 创建 run，状态 `enqueueing`
2. `await enqueue_job(...)`
3. 成功：
   - 更新 `queued`
   - 写 `enqueued_at`
4. 失败：
   - 更新 `failed`
   - 写 `error_text`
   - 写 `trace_json`

禁止：

- commit `queued` 但 Redis 中无 job
- fire-and-forget enqueue
- enqueue 失败时 inline 执行 workflow

## 6.3 general path

Phase 1 不改 general create 逻辑。

只做 expand-only DDL forward-compat。

## 6.4 retry / cancel

### P1-D. retry

retry 复用新的 durable queue case create 语义。

### P1-E. cancel

取消机制固定为：

1. **写取消请求时间**
   - `UPDATE ... SET cancel_requested_at = now()`
   - 条件：
     - `cancel_requested_at IS NULL`
     - `status NOT IN ('success','failed','blocked','cancelled')`
   - 这一步必须幂等

2. **pre-pickup best-effort 撤队列**
   - best-effort 调用 `arq_pool.abort_job(job_id)`
   - 返回 false / 异常不视为失败
   - 真正的一致性保证依赖后续 claim 前检查

3. **若当前仍处于非终态排队阶段**
   - 仅当 `status IN ('enqueueing', 'queued')` 时，立即更新 `status = 'cancelled'`
   - 若已进入 `running`，则交由 worker 在阶段边界退出时写 `cancelled`

4. **claim 前检查**
   - `claim_review_run_for_execution()` 不得先 `SELECT` 再 `UPDATE`
   - 必须使用原子 claim，例如：

```sql
UPDATE review_runs
SET status = 'running',
    started_at = now()
WHERE run_id = :id
  AND status = 'queued'
  AND cancel_requested_at IS NULL
RETURNING run_id;
```

   - 返回 0 行则放弃 claim
   - 已取消 run 不进入 `running`

5. **running 阶段边界检查**
   - worker 在阶段边界检查取消标志
   - 安全退出并写 `cancelled`

6. **Redis 终态事件**
   - worker cancelled 退出时必须经 Redis 广播一次终态事件
   - 该重试逻辑必须落在 `push_*` helper / `RedisProgressBackend` 内部
   - worker cancelled 退出路径不得再包一层外部重试
   - SSE 关闭前必须能收到终态
   - 广播失败时立即重试最多 3 次，退避：
     - `100ms`
     - `500ms`
     - `2s`
   - 三次仍失败则记录：
     - `sse.broadcast_retry_exhausted`
   - “广播终态事件”的语义固定为：
     - 先更新 Redis hash / progress 快照中的 `final_status='cancelled'`
     - 再 publish 到对应 `progress:{run_id}` 频道
   - `§9.2` 的 cutover 门槛仍以 `sse.loss_incident = 0` 为准；重试只是为了降低偶发 Redis 抖动造成的假性阻塞

7. **部分结果处置**
   - 不回滚已写 findings/report/trace 行
   - 不补齐未完成阶段的结果
   - `/skill-runs/[runId]` 对 `cancelled` run 默认不展示部分 findings/report
   - 如果未来要支持“取消后展示部分结果”，作为独立产品能力重新设计

8. **终态重开页面契约**
   - `review_runs/general_runs.status = 'cancelled'` 是最终权威状态
   - `/skill-runs/[runId]` 页面重开时优先读 DB 状态
   - SSE 只作为实时增量，不要求事件重放成为真源

9. **SSE loss 定义与检测载体**
   - 将 “DB 状态变 `cancelled`，但 60s 内未观察到 Redis 终态广播” 记为一次 SSE loss incident
   - 检测载体：
     - 由 **reaper 同进程** 在主循环结束后执行一次 SSE 对账扫描
   - 对账数据源固定为：
     - `review_run_events`
   - worker 在广播成功后必须写入：
     - `review_run_events(event_type='cancelled_broadcast', emitted_at=now())`
   - 至少满足：
     - 扫描最近 10 分钟内 `status='cancelled'` 的 run
     - 若 DB 已进入 `cancelled`，但对应终态广播缺失，则 `sse.loss_incident + 1`

## 6.5 progress

生产环境：

- 强制 `RedisProgressBackend`
- 禁止 `MemoryProgressBackend` fallback

## 6.6 reaper

规则写死：

- `enqueueing > 5 分钟`
- 且 Redis 中无对应 job / 无 in-progress

则：

- 标记 `failed`

### metric 要求

每轮 reaper 执行必须 emit：

- `reaper.convergence_count`

至少包含维度：

- `run_scope`

建议实现：

- 使用项目现有 metrics 框架
- 若采用 `prometheus_client`，则以 `Counter` + `label(run_scope=case|general)` 发布
- 若 review worker 为独立进程，必须额外暴露 worker metrics 端口；Prometheus scrape 不能只抓 API `/metrics`

告警阈值独立：

- `enqueueing > 30 秒` 告警

## 6.7 Phase 1 验收指标

前置为 Phase 1 验收：

1. `enqueueing -> queued` 耗时分布
2. enqueue 失败率

---

## 7. Phase 1 DDL

expand-only DDL 必须包含：

1. `review_runs`
   - 新增 `enqueueing`
   - 新增 `enqueued_at`
   - 新增 `cancel_requested_at TIMESTAMPTZ`

2. `general_runs`
   - 同步扩列/扩状态
   - 新增 `cancel_requested_at TIMESTAMPTZ`
   - 但 **Phase 1 内 general 不写入 `enqueueing`**
   - `cancel_requested_at` 仅做 forward-compat

3. `skill_versions`
   - 新增 `entry_shell_policy TEXT NOT NULL DEFAULT 'auto'`

## 7.1 DDL 形式检查

上线前先确认 `status` 列的底层形式：

- `TEXT + CHECK`
- 或 `ENUM TYPE`

处理策略：

- 若为 `ENUM TYPE`
  - `ALTER TYPE ... ADD VALUE` 单独执行
  - 不放在事务式 migration 中
- 若为 `TEXT + CHECK`
  - 使用 `ADD CONSTRAINT ... NOT VALID` + `VALIDATE CONSTRAINT`
  - 避免长时间锁表

## 7.2 DDL 回滚边界

这些 DDL：

- **不在 feature flag 回滚范围内**

上线前必须做预发回归：

- `SELECT *`
- 枚举值断言
- 旧 ORM / 序列化逻辑

---

## 8. Phase 2：前端入口与详情命名空间

## 8.1 API 契约

skill 相关 API 必须返回：

- `runner_scope`
- `preferred_entry_shell`

并保证：

- `preferred_entry_shell` 非空
- 不返回 `auto`

## 8.2 前端正式判据

前端路由/跳转上下文只允许读取：

- `preferred_entry_shell`

禁止读取：

- `launch_contract.mode`
- `entry_shell_policy`

## 8.3 CI 护栏（可直接执行）

将下面命令加入 CI：

```bash
rg -n 'launchContract\.mode|launch_contract\.mode|entryShellPolicy|entry_shell_policy' \
  frontend/src/app frontend/src/components frontend/src/lib/skill-launch.ts \
  --glob '!frontend/src/lib/api.ts'
```

规则：

- 命中非空 -> CI fail
- `frontend/src/lib/api.ts` 里的类型定义允许出现

### 自检 sentinel

在当前 `main` 分支，这条命令应至少命中：

- [frontend/src/lib/skill-launch.ts](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/lib/skill-launch.ts)

中的 legacy 读取：

- `isWorkspaceLaunch()`
- `getSkillPrimaryRunHref()`

若将来 Phase 3 删除这些 legacy 代码，则必须：

- 同步保留一个 CI sentinel
- 例如增加 `frontend/tests/ci-sentinels/launch-contract-mode.test.ts`
- 在允许名单中保留一行正样本注释，避免 CI 自检失效

## 8.4 `/skill-runs/[runId]`

该页只服务新模型 run。

实现方式固定为 `runner_scope` 分流壳：

- `general`
  - thin-wrap 现有 general run detail 组件
- `case`
  - thin-wrap 现有 review detail 组件的去 review 化版本

统一：

- URL
- breadcrumb

不要求本轮重写一整套全新 detail UI。

---

## 9. Cutover Runbook（必须执行）

## 9.1 Step A / Step B

### Step A. 代码切换

- Phase 1/2 代码与 feature flag 切换
- 针对未来新 run 可观察、可回滚
- Step A 上线完成的同一天，由 release owner 创建：
  - `cutover-${RELEASE_TAG}`
  作为唯一 tracking issue
- 后续 7 日观察截图、go/no-go 结论、sign-off、cleanup issue 都挂在这个 issue 下

### Step B. 历史运行清理

- 导出
- 停写
- drain
- 清理

这是**单向门**，不在 feature flag 回滚范围内。

### 观察窗口

- Step B 不得早于 Step A 稳定运行 `>= 7 天`

## 9.2 “稳定运行”go/no-go 门槛

进入 Step B 前，连续 7 天必须满足：

1. enqueue 失败率 `7日 p99 < 0.5%`
2. `enqueueing -> queued` 耗时 `7日 p95 < 500ms`
3. `reaper.convergence_count` `7日内单轮中位数 = 0`
4. `cancelled` run 的 SSE loss incidents `7日内 = 0`

并且：

- §9.9 sign-off 全部完成
- Prometheus scrape configuration 必须同时包含 `api:8000/metrics` 与 `worker:8001/metrics` 两个 target；
  `reaper.convergence_count` 与 `sse.loss.incident` 以 worker target 为准

否则不得进入 Step B。

## 9.3 导出范围

最低导出范围：

1. `review_runs`
2. `general_runs`
3. `review_cases`
4. `review_case_files`
5. `findings`
6. `retrieval_trace`
7. `review_run_events`

## 9.4 导出格式与位置

执行前先保护 `RELEASE_TAG`：

```bash
: "${RELEASE_TAG:?must set RELEASE_TAG}"
```

建议直接执行：

```bash
pg_dump --data-only \
  --table=review_runs --table=general_runs \
  --table=review_cases --table=review_case_files \
  --table=findings --table=retrieval_trace \
  --table=review_run_events \
  -Fc -f archives/${RELEASE_TAG}.dump \
  "$PG_DSN"
```

归档要求：

- 使用 `-Fc`（custom format），便于 `pg_restore`
- 存放到明确归档位置
- 最低保留期 `>= 180 天`

## 9.5 停写动作

Step B 前 `T-30 分钟` 执行：

1. 翻转 feature flag：
   - `SKILL_RUNS_CREATE_ACCEPT = false`
2. `POST /api/v1/skill-runs` 返回：
   - `503 Service Unavailable`
   - `Retry-After: 1800`
   - 指向状态页/维护说明的 `Link`
3. 前端所有正式运行入口显示维护提示并禁用运行动作

### 前端入口 checklist

- `/skills/[skillId]/run`
- `/skills/[skillId]/chat`
- `/skills/[skillId]/case`
- `/my-skills`
- `/market`
- `/skill-studio`
- chat 内 skill 唤起 run 动作
- `/skill-run/[skillId]`

### T-0 超时分支

若 `T-0` 时 drain 仍未清空：

1. 软等待最多 `30 分钟`
2. 期间每 `60s` 重跑一次 §9.6 drain 检查
3. 必须连续两次返回 `in_flight = 0` 才算稳定完成
4. 若仍未清空：
   - **abort 本次 cutover**
   - 将 `SKILL_RUNS_CREATE_ACCEPT = true`
   - 下一维护窗口重试

明确禁止：

- 强杀 worker
- 手工 `UPDATE status='cancelled'` 凑数

## 9.6 drain 检查（可直接执行）

```sql
-- 两条查询的 in_flight 都必须返回 0，才允许进入清理
SELECT count(*) AS in_flight
FROM review_runs
WHERE status IN ('enqueueing', 'queued', 'running');

SELECT count(*) AS in_flight
FROM general_runs
WHERE status IN ('enqueueing', 'queued', 'running');
```

### Redis 侧检查

由于主 review worker 当前未显式声明 `queue_name`，Redis drain 检查的**主路径**必须是先 scan 再确认 key，不能先写死某个 queue key。

主路径先执行：

```bash
redis-cli --scan --pattern 'arq:*'
```

确认实际 queue key 后，再执行：

```bash
redis-cli LLEN <confirmed_review_queue_key>
```

说明：

- `redis-cli --scan --pattern 'arq:*'` 是 primary path
- Python 片段只是 backup path，用于实施者想直接通过 ARQ API 读取时使用

备选 Python 片段：

```bash
python - <<'PY'
import asyncio
from arq import create_pool
from app.worker import WorkerSettings

async def main():
    rs = getattr(WorkerSettings, "redis_settings", None) or getattr(WorkerSettings, "redis_url", None)
    qn = getattr(WorkerSettings, "queue_name", None) or "arq:queue"
    pool = await create_pool(rs)
    print("queue_name:", qn)
    print("queued_jobs:", await pool.queued_jobs(queue_name=qn))

asyncio.run(main())
PY
```

预期：

- `queued_jobs = 0`
- 或明确判定剩余 job 均可安全丢弃

若不为 `0`：

- 先人工确认来源
- 再决定 manual flush

## 9.7 sign-off

清理前必须完成书面 sign-off：

- 业务 owner
- 技术 owner
- 数据/合规 owner（如环境要求）

## 9.8 sign-off 载体

sign-off 必须落在：

- cutover tracking issue

形式：

- 三位 owner 各留一条带时间戳的 `+1 signed-off` 评论
- 时间必须早于 Step B 开始

---

## 10. Phase 3 / Phase 4

## 10.1 Phase 3

- 完成历史 chat-first general 显式写入 `entry_shell_policy = chat`
- 从 resolver 中移除 `launch_contract.mode = 'workspace'` 信号

## 10.2 Phase 4（冻结）

提供统一查询层：

- **`skill_runs` facade / view**

规则：

- `review_runs` / `general_runs` 继续作为底表存在
- 上层查询不再直接依赖它们

---

## 11. 最终验收标准

### A. create API 统一

- 正式 create API 只有 `/api/v1/skill-runs`

### B. case durable queue 生效

- case 不再依赖 API 进程内线程
- retry/cancel 不再复活旧线程路径

### C. 前端分流稳定

- 前端只认 `preferred_entry_shell`
- 不再读 `launch_contract.mode`
- 不再读 `entry_shell_policy`

### D. 路由角色清晰

- `/skills/[skillId]/run` 是 canonical entry
- `/skills/[skillId]/chat` 是正式 chat 壳
- `/skills/[skillId]/case` 是正式 case 壳
- `/skills/[skillId]/workspace` 与 `/skill-run/[skillId]` 只剩兼容跳转

### E. 迁移信号有退场

- `launch_contract.mode = 'workspace'` 仅用于 Phase 2/3 迁移
- Phase 3 后从 resolver 中移除

### F. 历史包袱切断

- 历史 run 记录可导出后清理
- 新详情页不兼容旧 run
- `/reviews/[runId]` 走 90 天说明页 -> 410

---

## 12. 给 Claude 的重点评审问题

请重点看这 6 点：

1. 原子 claim + `cancel_requested_at` 这套契约是否已经足够消除 cancel/claim 竞态
2. Redis 终态广播补 3 次重试，且重试逻辑下沉到 `push_*` helper，是否是最合适的落层
3. `review_run_events(event_type='cancelled_broadcast')` 作为 SSE loss 对账数据源是否足够稳
4. Redis drain 检查把 `redis-cli --scan` 作为主路径、Python 片段作为备选，是否足够稳
5. cutover tracking issue 的创建时点绑到 Step A 当天，是否足够清楚
6. 这版是否已经足够作为 release engineer 的最终执行底稿

---

## 最终建议

**建议推进 v12。**

相对 `v11`，`v12` 的关键价值是：

- Redis 广播的重试落层被写死，不会出现双重重试
- SSE loss 的对账数据源被写成了明确的持久化事件
- cutover tracking issue 的创建时点也被钉死了
- 这版仍然只做 very small patch，没有再动主模型

这版已经可以作为最终 runbook 底稿发给实施同学。
