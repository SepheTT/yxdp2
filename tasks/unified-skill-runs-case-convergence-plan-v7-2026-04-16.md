# `/skill-runs` 唯一正式入口收敛方案（v7，2026-04-16）

## 0. 结论先行

`v7` 是在 `v6` 基础上的 cutover 版。

它不再继续改主架构，而是把最后几件“到切换当天必须说清楚”的事写死：

1. **历史运行记录可清理，但必须按 runbook 执行**
2. **清理动作不在 feature flag 回滚范围内**
3. **`/reviews/[runId]` 的过渡行为固定为：90 天说明页 -> 410**
4. **cancel 的部分结果策略显式冻结**
5. **resolver 的数据面和 `launch_contract.mode` 的退场时间明确**

本方案仍保持以下主线不变：

- **`POST /api/v1/skill-runs` 是唯一正式 create API**
- **case path 在 Phase 1 切到真正 durable queue**
- **前端只认 `preferred_entry_shell`**
- **general / case 不强行共用一个 UI 壳**
- **历史 run 记录不做产品兼容**

---

## 1. 主模型（冻结，不再变动）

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

## D3. API 结果字段：`preferred_entry_shell`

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

## D5. resolver 计算时机

明确选型：

- **读时现算**

但有一个额外约束：

- resolver 只接受**已 preload 完整所需字段**的 row/dict
- resolver 内部**不得再发起 DB 查询**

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

## 2.3 迁移期与退场时间

`launch_contract.mode = 'workspace'` 作为 chat-first 信号只用于迁移期。

冻结规则：

- **Phase 2**：resolver 允许读取该信号
- **Phase 3 完成后**：所有历史 chat-first general 都应已显式写入 `entry_shell_policy = chat`
- **Phase 3 之后**：从 resolver 中移除 `launch_contract.mode = 'workspace'` 这条判断

也就是说：

> `launch_contract.mode` 不是永久信号，只是 Phase 2/3 的迁移桥。

---

## 3. 历史 chat-first general 的迁移

## 3.1 迁移信号

明确采用：

- `launch_contract.mode = 'workspace'`

作为当前主入口走 chat 的事实性信号。

不再使用：

- `execution_profile = general_flexible`

作为 chat-first 迁移判据。

## 3.2 迁移清单规则

Phase 2 前产出清单：

1. `launch_contract.mode = 'workspace'`
2. 且 `skill_scope = general`
3. 再对“历史 pinned session 使用数 > 0”做人工抽样确认

迁移动作：

- 这些 skill 默认写入 `entry_shell_policy = chat`

其他 general skill：

- 保持 `entry_shell_policy = auto`
- resolver 保守落到 `general_run`

---

## 4. 路由角色冻结

## 4.1 `/skills/[skillId]/run`

canonical entry URL。

职责：

- 外部 deep link / 文档 / 通知统一命中这里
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

## 4.6 快路径

内部页面如果已知 `preferred_entry_shell`，允许直接跳目标壳。

但：

- 外部分享
- 通知
- 帮助文档

统一使用：

- `/skills/[skillId]/run`

作为 canonical 链接。

---

## 5. `/reviews/new` 与旧 review 入口

## 5.1 `/reviews/new`

Phase 2 起退出正式入口。

正式路径改为：

1. 从 skill 视角选择一个 skill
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

- **cutover 后 90 天内**：返回 `200 + 说明页`
  - 文案：该历史运行已清理，请从 Skill 重新发起运行
- **90 天后**：返回 `410 Gone`

明确不做：

- 跳 `/skill-runs/[runId]`

因为新详情页不服务旧 run。

---

## 6. Phase 1：case durable queue 收口

## 6.1 目标

Phase 1 只修有问题的地方：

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
   - 更新为 `queued`
   - 写 `enqueued_at`
4. 失败：
   - 更新为 `failed`
   - 写 `error_text`
   - 写 `trace_json`

禁止：

- commit `queued` 但 Redis 中无 job
- fire-and-forget enqueue
- enqueue 失败时 inline 执行 workflow

## 6.3 general path

Phase 1 不改 general create 逻辑。

只做 expand-only DDL 对齐，供未来使用。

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
   - SSE 在关闭前必须能收到终态

5. **部分结果策略**
   - 本轮默认：**不把部分业务结果作为可消费结果保留**
   - 仅保留必要状态、trace、审计信息
   - 如果后续要支持“取消后保留部分 findings/report”，作为新产品能力单独设计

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

额外说明：

- 这些 DDL **不在 feature flag 回滚范围内**
- 上线前必须对所有 read-path 做回归测试
- 尤其检查：
  - `SELECT *`
  - 枚举值断言
  - 旧 ORM/序列化逻辑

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

作为正式分流判据。

## 8.3 CI 护栏

增加 CI/lint 规则：

- 前端路由/跳转上下文禁止继续使用
  - `launch_contract.mode`
  - `entry_shell_policy`

做正式分流。

## 8.4 `/skill-runs/[runId]`

该页只服务新模型 run。

实现方式固定为：

- `runner_scope = general`
  - thin-wrap 现有 general run detail 组件
- `runner_scope = case`
  - thin-wrap 现有 review detail 组件的去 review 化版本

统一：

- URL
- 导航 breadcrumb

不要求：

- 本轮重写成一个全新 detail 组件

---

## 9. Cutover Runbook（新增，必须执行）

## 9.1 清理动作与代码切换分离

cutover 分成两步：

### Step A. 代码切换

- Phase 1/2 代码与 feature flag 切换
- 可观察、可回退（仅针对未来新 run）

### Step B. 历史运行清理

- 导出
- drain
- 清理

这是**单向门**，不在 feature flag 回滚范围内。

### 观察窗口

- Step B 不得早于 Step A 稳定运行 `>= 7 天`

## 9.2 导出范围

最低导出范围：

1. `review_runs`
2. `general_runs`
3. `review_cases`
4. `review_case_files`
5. `findings`
6. `retrieval_trace`
7. `review_run_events`

若现场还存在等价的附属审计表，也应一并纳入。

## 9.3 导出格式与位置

建议格式：

- `pg_dump --data-only --table=...`

归档要求：

- 存放到明确的归档位置
- 最低保留期 `>= 180 天`

## 9.4 in-flight drain

执行清理前必须满足：

- 停止接收新 run
- `SELECT count(*) FROM review_runs WHERE status = 'running' = 0`
- 若仍有在飞 case/general run，必须等待全部 drain 完成

## 9.5 sign-off

清理前必须完成书面 sign-off：

- 业务 owner
- 技术 owner
- 数据/合规 owner（若环境要求）

---

## 10. 最终验收标准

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

### E. 历史信号与退场明确

- chat-first general 的迁移以 `launch_contract.mode = 'workspace'` 为主
- Phase 3 后从 resolver 中移除该信号

### F. 历史包袱切断

- 历史 run 记录可导出后清理
- 新详情页不兼容旧 run
- `/reviews/[runId]` 走 90 天说明页 -> 410

---

## 11. 给 Claude 的重点评审问题

请重点看这 6 点：

1. cutover runbook 是否已经足够执行化
2. “清理动作不在 feature flag 回滚范围”是否写得足够清楚
3. `/reviews/[runId]` 的 90 天说明页策略是否合理
4. cancel 的“默认不保留部分业务结果”是否应该这样冻结
5. resolver preload/no-N+1 约束是否足够
6. Phase 3 后移除 `launch_contract.mode` 迁移信号的时机是否合理

---

## 最终建议

**建议推进 v7。**

相对 `v6`，`v7` 没再改主架构，而是把 cutover 真正需要的最后几件事钉死了：

- 怎么导
- 怎么等
- 什么时候删
- 删了之后旧链接怎么办
- 哪些动作能回滚，哪些动作不能

这让方案从“设计上成立”变成了“可以按 runbook 执行”。
