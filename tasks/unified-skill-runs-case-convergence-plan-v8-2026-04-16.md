# `/skill-runs` 唯一正式入口收敛方案（v8，2026-04-16）

## 0. 结论先行

`v8` 是封板版。

相比 `v7`，这版不再调整主模型，而是把最后几个会在 cutover 当天出事的空白全部补齐：

1. **drain SQL** 明确检查 `enqueueing / queued / running`
2. **“稳定运行 ≥ 7 天”** 改成量化 go/no-go 门槛
3. **停止接收新 run** 落成具体 feature flag + `503 + Retry-After` + 前端维护提示
4. **cancel 的“部分结果”** 改成可执行的落库/展示契约
5. **`/reviews/[runId]` 的 90 天** 绑定到明确的 `REVIEWS_DETAIL_SUNSET_DATE`
6. **Phase 4 查询层** 冻结成 `skill_runs` facade，不再保留二选一
7. **CI 护栏** 直接给出可拷贝命令

这版的目标是：

- 能作为实施依据
- 能作为 cutover runbook
- 能作为 go/no-go checklist

---

## 1. 主模型（冻结）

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

- `REVIEWS_DETAIL_SUNSET_DATE`

规则：

- 该日期从 **Step B 清理完成日** 起算
- 由 release owner 在同一次 cutover PR / 配置变更中写入
- `/reviews/[runId]` route 自行判断：
  - `today < REVIEWS_DETAIL_SUNSET_DATE` -> `200 + 说明页`
  - 否则 -> `410`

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

1. **pre-pickup**
   - 从队列撤销 job
   - run -> `cancelled`

2. **claim 前检查**
   - `claim_review_run_for_execution()` 前必须检查 `cancellation_requested`
   - 已取消 run 不进入 `running`

3. **running 阶段边界检查**
   - worker 在阶段边界检查取消标志
   - 安全退出并写 `cancelled`

4. **Redis 终态事件**
   - worker cancelled 退出时必须经 Redis 广播一次终态事件
   - SSE 关闭前必须能收到终态

5. **部分结果处置**
   - 不回滚已写 findings/report/trace 行
   - 不补齐未完成阶段的结果
   - `/skill-runs/[runId]` 对 `cancelled` run 默认不展示部分 findings/report
   - 如果未来要支持“取消后展示部分结果”，作为独立产品能力重新设计

6. **终态重开页面契约**
   - `review_runs/general_runs.status = 'cancelled'` 是最终权威状态
   - `/skill-runs/[runId]` 页面重开时优先读 DB 状态
   - SSE 只作为实时增量，不要求事件重放成为真源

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

2. `general_runs`
   - 同步扩列/扩状态
   - 但 **Phase 1 内 general 不写入 `enqueueing`**
   - 这是 forward-compat 占位

3. `skill_versions`
   - 新增 `entry_shell_policy TEXT NOT NULL DEFAULT 'auto'`

## 7.1 DDL 形式检查（新增）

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
rg -n 'launchContract\\.mode|launch_contract\\.mode|entryShellPolicy|entry_shell_policy' \
  frontend/src/app frontend/src/components frontend/src/lib/skill-launch.ts \
  --glob '!frontend/src/lib/api.ts'
```

规则：

- 命中非空 -> CI fail
- `frontend/src/lib/api.ts` 里的类型定义允许出现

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
3. reaper `7日内单轮收敛 run 数中位数 = 0`
4. cancel 终态事件 `7日内无 SSE 丢失事故`

并且：

- §9.6 sign-off 全部完成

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

建议格式：

- `pg_dump --data-only --table=...`

归档要求：

- 存放到明确归档位置
- 最低保留期 `>= 180 天`

## 9.5 停写动作（新增）

Step B 前 `T-30 分钟` 执行：

1. 翻转 feature flag：
   - `SKILL_RUNS_CREATE_ACCEPT = false`
2. `POST /api/v1/skill-runs` 返回：
   - `503 Service Unavailable`
   - `Retry-After: 1800`
   - 指向状态页/维护说明的 `Link`
3. 前端 `/skills/[skillId]/run` 等入口显示维护提示

## 9.6 drain 检查（修正版）

执行清理前必须满足：

```sql
SELECT count(*) FROM review_runs
WHERE status IN ('enqueueing', 'queued', 'running') = 0;

SELECT count(*) FROM general_runs
WHERE status IN ('enqueueing', 'queued', 'running') = 0;
```

说明：

- 只看 `running = 0` 不够
- `enqueueing` / `queued` 也属于在途状态

## 9.7 sign-off

清理前必须完成书面 sign-off：

- 业务 owner
- 技术 owner
- 数据/合规 owner（如环境要求）

---

## 10. Phase 3 / Phase 4

## 10.1 Phase 3

- 完成历史 chat-first general 显式写入 `entry_shell_policy = chat`
- 从 resolver 中移除 `launch_contract.mode = 'workspace'` 信号

## 10.2 Phase 4（冻结，不再二选一）

提供统一查询层：

- **`skill_runs` facade / view**

规则：

- `review_runs` / `general_runs` 继续作为底表存在
- 但上层查询不再直接依赖它们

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

1. `drain` SQL 是否已经足够安全
2. “稳定运行”量化门槛是否合理
3. 停写动作是否足够可执行
4. cancel 的“不回滚 / 不补齐 / UI 不展示”三条语义是否合理
5. `REVIEWS_DETAIL_SUNSET_DATE` 方案是否足够清楚
6. `skill_runs` facade 在 Phase 4 直接冻结是否合适

---

## 最终建议

**建议推进 v8。**

相对 `v7`，`v8` 的关键价值是：

- Step B 的 SQL 不再有状态遗漏
- “稳定 7 天”终于有数字门槛
- 停写动作不再是口号
- cancel 的部分结果策略变成了可实现契约
- `/reviews/[runId]` 的 90 天从哪天算、怎么落代码，也被写死了

这版已经可以直接作为 cutover 手册底稿来执行。
