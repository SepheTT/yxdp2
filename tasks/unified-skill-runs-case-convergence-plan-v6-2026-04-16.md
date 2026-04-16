# `/skill-runs` 唯一正式入口收敛方案（v6，2026-04-16）

## 0. 结论先行

`v6` 在 `v5` 的基础上，再明确一条新的前提：

> **历史 skill 运行记录（run history）不做兼容，可以整体清理。**

这条前提让方案可以进一步收紧为：

- **`POST /api/v1/skill-runs` 是唯一正式 create API**
- **general / case 统一 durable queue 语义**
- **前端只认 `preferred_entry_shell`**
- **旧 `/reviews` 运行详情和历史 run 展示不再承担兼容义务**
- **旧运行记录可归档/备份后清理，不要求继续展示**

一句话：

> 统一的不只是新入口，还包括“我们不再背旧运行记录的展示债务”。

---

## 1. 本版新增前提

## D0. 历史运行记录不兼容

本方案明确：

- 旧 `review_runs`
- 旧 `general_runs`
- 以及由它们衍生出来的旧详情展示路径

**都不再承担产品兼容义务。**

允许动作：

- 在 cutover 前做一次性导出/备份
- cutover 后批量清理历史运行记录
- 新详情页只服务新模型产生的 run

这意味着：

- `/skill-runs/[runId]` 不需要兼容旧 schema
- `/reviews/[runId]` 不需要继续为历史 run 提供产品级展示
- 旧的多 `review_types` 混合 run 不再需要在新界面里解释

---

## 2. 双字段模型（冻结）

## D1. `runner_scope`

执行层分流字段：

- `general`
- `case`

只回答：

> 该 run 进入 general engine，还是 case/review engine。

## D2. `entry_shell_policy`

新增 authoring / version 级存储字段：

- `entry_shell_policy`

合法值：

- `auto`
- `chat`
- `general_run`
- `case_workspace`

这是 **stored authoring field**。

## D3. `preferred_entry_shell`

前端消费的最终字段：

- `preferred_entry_shell`

合法值：

- `chat`
- `general_run`
- `case_workspace`

规则：

- API 不返回 `null`
- API 不返回 `auto`
- 前端只读 `preferred_entry_shell`
- 前端不得再读 `launch_contract.mode`
- 前端不得再读 `entry_shell_policy`

## D4. 单一 resolver

后端只有一个统一 resolver，例如：

- `skill_service.resolve_preferred_entry_shell(...)`

规则：

1. 先读 `entry_shell_policy`
2. 若非 `auto`，直接返回对应最终壳
3. 若为 `auto`，按统一规则解析
4. 始终输出非空 `preferred_entry_shell`

## D5. resolver 的计算时机

`v6` 在这里明确选型：

- **读时现算**

也就是：

- `preferred_entry_shell` 不写回数据库缓存
- 由 resolver 在 skill 详情 / 列表查询时统一计算

原因：

- 规则变更时不需要做 re-resolve migration
- 保持 authoring 配置与最终结果之间的单向关系
- 避免“写时缓存 + 规则变化 + 老 skill 陷在旧结果里”

约束：

- skill 列表/详情批量查询必须验证 resolver 带来的性能影响
- 以批量查询 `p95 < 10ms` 作为基线目标

---

## 3. `auto` 模式下的正式交互壳规则

## 3.1 case

若：

- `runner_scope = case`

则：

- `preferred_entry_shell = case_workspace`

没有例外。

## 3.2 general

若：

- `runner_scope = general`

且：

- `entry_shell_policy = auto`

则按以下规则解析：

### A. 现有 chat-first general

若满足任一条件：

- `launch_contract.mode = 'workspace'`
- 或 skill 被列入“现有 pinned chat / chat-artifact general 白名单”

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
- 或 skill 缺少充分元信息，无法证明其属于 chat-first general

则：

- `preferred_entry_shell = general_run`

## 3.3 历史 general 的保守兜底

对所有历史 general skill：

- 默认不进 chat
- 只有满足 §3.2.A / §3.2.B 的明确信号，才进 chat

也就是说：

> `general_flexible` 本身不再被当作 chat-first 判据。

---

## 4. 现有 chat-first general 的迁移策略

## 4.1 真正的迁移信号

`v6` 明确：

- **当前主入口是否进入 chat 的现状信号，不看 `execution_profile = general_flexible`**
- **而看 `launch_contract.mode = 'workspace'`**

这是当前前端主运行入口的真实信号来源：

- [frontend/src/lib/skill-launch.ts](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/lib/skill-launch.ts)

而不是：

- [frontend/src/app/my-skills/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/my-skills/page.tsx) 里 “是否支持显示对话菜单项” 的次要逻辑

## 4.2 迁移清单生成规则

Phase 2 前必须产出 chat-first general 清单，规则写死为：

1. `launch_contract.mode = 'workspace'`
2. 且 `skill_scope = general`
3. 再用“历史 pinned session 使用情况 > 0”做二次人工抽样确认

迁移动作：

- 这些 skill 默认写入 `entry_shell_policy = chat`

其他 `general_flexible` skill：

- 一律不因 `general_flexible` 身份而自动进 chat
- 保持 `entry_shell_policy = auto`
- 由 resolver 保守落到 `general_run`

## 4.3 `pptx-test`

`pptx-test` 必须按上面的真实信号核对：

- 如果其当前 `launch_contract.mode = 'workspace'`
  - 则 Phase 2 继续归入 `chat`
- 否则
  - 归入 `general_run`

也就是说：

> `pptx-test` 是否保留 chat，不再由 `general_flexible` 身份决定，而由它当前真实主入口决定。

---

## 5. 路由角色冻结

## 5.1 `/skills/[skillId]/run`

canonical entry URL。

职责：

- 可被外部 deep link 命中
- 读取 skill 的 `preferred_entry_shell`
- 再分流：
  - `chat` -> `/skills/[skillId]/chat`
  - `general_run` -> 本页渲染 structured general run
  - `case_workspace` -> `/skills/[skillId]/case`

## 5.2 `/skills/[skillId]/chat`

正式 chat 壳。

承接：

- 当前 `/skills/[skillId]/workspace` 的 pinned session / ChatView 语义

## 5.3 `/skills/[skillId]/case`

正式 case workspace 壳。

## 5.4 `/skills/[skillId]/workspace`

Phase 2 起只做兼容跳转：

- `/skills/[skillId]/workspace` -> `/skills/[skillId]/chat`

## 5.5 `/skill-run/[skillId]`

Phase 2 起：

- 跳 `/skills/[skillId]/run`

## 5.6 快路径与 canonical

内部页面若已知 `preferred_entry_shell`，可直接跳目标壳：

- `my-skills`
- `market`
- `skill-studio`

但：

- 外部分享
- 通知
- 文档/帮助页

统一使用：

- `/skills/[skillId]/run`

作为 canonical 链接。

---

## 6. `/reviews/new` 的正式替代与产品取舍

## 6.1 skill-first 替代路径

Phase 2 起：

- `/reviews/new` 退出正式入口

正式路径改为：

1. 从 `my-skills / market / studio` 选一个 skill
2. 若该 skill 为 case skill，则进入 `/skills/[skillId]/case`
3. 在 case workspace 内完成文件上传、病例选择与运行

## 6.2 多 skill / 多 review_types 复合运行

`v6` 明确表态：

- **Phase 2 起取消**

也就是：

- 一次正式 run 只对应一个 skill

后续若有需要：

- 以新的 `skill bundle / composite run` 能力重建
- 不复活旧的 `review_types[]` 直创模型

## 6.3 历史多 review_types run

由于本方案允许直接清理历史运行记录，因此：

- **不再要求兼容展示旧的多 review_types 历史 run**

这块历史数据可在 cutover 前导出后清理。

## 6.4 `/api/v1/reviews`

Phase 2：

- 返回 `410 Gone`
- 带 `Deprecation` header
- 带 `Link: /api/v1/skill-runs`

---

## 7. Phase 1：durable queue 收口

## 7.1 目标

Phase 1 只聚焦真正有问题的部分：

- case create stranded queued
- retry/cancel 旧线程回路
- enqueue 不可观测

## 7.2 case path

### P1-A. case create 改成 durable queue

`/skill-runs` 的 case path 不再调用 `create_review_with_progress()`。

### P1-B. 状态机

case run 固定为：

1. `enqueueing`
2. `queued`
3. `running`
4. `success / failed / blocked / cancelled`

### P1-C. enqueue 交接语义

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
- fire-and-forget enqueue 后立刻返回成功
- enqueue 失败时 inline 执行 workflow

## 7.3 general path

`v6` 在这里收缩范围：

- **Phase 1 不改 general path 的 create 逻辑**
- 仅做 expand-only DDL 对齐，保证未来可进入同一状态机

也就是：

- `general_runs` 可新增状态枚举值/列
- 但 Phase 1 不要求 general 立刻采用 `enqueueing -> queued`

原因：

- 当前 bug 在 case，不在 general
- 避免 Phase 1 blast radius 翻倍

## 7.4 retry / cancel

### P1-D. retry

retry 必须直接复用新的 durable queue case create 语义。

### P1-E. cancel（写死）

取消行为分 3 段：

1. **pre-pickup**
   - 从队列中撤销 job
   - run -> `cancelled`

2. **claim 前检查**
   - `claim_review_run_for_execution()` 前必须检查 `cancellation_requested`
   - 已取消 run 不进入 `running`

3. **post-pickup / running**
   - worker 在阶段边界检查取消标志
   - 安全退出并写 `cancelled`

4. **终态事件**
   - worker cancelled 退出时必须经 Redis 广播一次终态事件
   - 可为 `push_complete(..., 'cancelled')` 或等价事件
   - SSE 关闭前必须能收到终态

## 7.5 progress

生产环境：

- 强制 `RedisProgressBackend`
- 禁止 `MemoryProgressBackend` fallback

## 7.6 cleanup 与 reaper

### 一次性 cleanup

cutover 时允许：

- 导出历史运行记录
- 批量清理 legacy run

### reaper

规则写死：

- `enqueueing` 持续超过 `5 分钟`
- 且 Redis 中无对应 job / 无 in-progress

则：

- 标记 `failed`

### 告警阈值

独立于 reaper：

- `enqueueing > 30s` 触发告警

## 7.7 Phase 1 验收指标

以下两项直接前置到 Phase 1：

1. `enqueueing -> queued` 耗时分布
2. enqueue 失败率

只有它们稳定，Phase 1 才算通过。

## 7.8 DDL

Phase 1 的 expand-only DDL 必须包含：

1. `review_runs`
   - 新增 `enqueueing`
   - 新增 `enqueued_at`

2. `general_runs`
   - 同步扩列/扩状态，供未来统一状态机使用

3. `skill_versions`
   - 新增 `entry_shell_policy TEXT NOT NULL DEFAULT 'auto'`

---

## 8. Phase 2：前端入口与详情命名空间收口

## 8.1 API 要求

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

做正式入口分流。

## 8.3 CI 护栏

增加简单 CI/lint 规则：

- 前端路由/跳转上下文禁止继续使用
  - `launch_contract.mode`
  - `entry_shell_policy`

作为正式分流读取字段。

## 8.4 详情页

新增：

- `/skill-runs/[runId]`

但该页只服务：

- cutover 后的新模型 run

不承担历史 run 兼容展示义务。

## 8.5 旧详情 URL

- `/reviews/[runId]`
  - 可直接下线
  - 或返回“历史运行已清理，请重新运行”

不再要求兼容跳去新详情页。

---

## 9. Phase 3：skill 新规范

## 9.1 case

case skill 必须满足：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`

## 9.2 general

general skill 必须满足：

- 明确 `entry_shell_policy`
- 或保持 `auto`，由 resolver 稳定解析

## 9.3 历史 general 迁移

迁移分 2 类：

1. `launch_contract.mode = 'workspace'` 且确认属于 general
   - 写 `entry_shell_policy = chat`

2. 其他 general
   - 保持 `auto`
   - resolver 默认保守落 `general_run`

---

## 10. Phase 4：查询层与长期收口

## 10.1 查询层去 review 化

至少二选一：

### 方案 A

- 承认 `review_runs` 长期存在

### 方案 B

- 提供统一 `skill_runs` facade / view

更推荐 B。

## 10.2 观测扩展

在 Phase 1 指标之外继续补：

1. reaper 每轮收敛 run 数
2. SSE 端到端延迟

---

## 11. 最终验收标准

### A. create API 统一

- 正式 create API 只有 `/api/v1/skill-runs`

### B. durable queue 收口真实

- case 不再走 API 进程内线程
- retry/cancel 不再复活旧线程路径

### C. 前端分流稳定

- 前端只认 `preferred_entry_shell`
- 不再读 `launch_contract.mode`
- 不再读 `entry_shell_policy`

### D. 路由角色清晰

- `/skills/[skillId]/run` 是 canonical entry
- `/skills/[skillId]/chat` 是正式 chat 壳
- `/skills/[skillId]/case` 是正式 case 壳
- `/skills/[skillId]/workspace` 和 `/skill-run/[skillId]` 都只剩兼容跳转

### E. chat-first general 的识别真实

- 不再用 `general_flexible` 粗暴判定 chat-first
- 迁移信号以 `launch_contract.mode = 'workspace'` 为主

### F. 历史包袱被切断

- 历史 run 记录可导出后清理
- 新详情页不兼容旧运行记录
- 旧多 skill 复合运行能力正式取消

---

## 12. 给 Claude 的重点评审问题

请重点看这 6 点：

1. `launch_contract.mode = 'workspace'` 作为现有 chat-first general 迁移信号是否比 `general_flexible` 更准确
2. general path 不在 Phase 1 同步改状态机，是否是更合理的控范围做法
3. `entry_shell_policy` 的 DDL 放到 Phase 1 是否合理
4. cancel 机制是否已足够落地，特别是 claim 前检查与 Redis 终态事件
5. “历史运行记录全部可清理，不做兼容”这个前提是否还遗漏了什么风险
6. `/reviews/[runId]` 是否可以直接下线，而不再做重定向兼容

---

## 最终建议

**建议推进 v6。**

相对 `v5`，`v6` 最重要的收敛是：

- 修正了 chat-first general 的真实迁移信号
- 收缩了 Phase 1 对 general path 的不必要改造
- 把 `entry_shell_policy` 的 DDL 明确拉进实施阶段
- 接受“历史运行记录可以清理”的前提，彻底删掉旧 run 展示兼容包袱

这样这份方案才真正像一个可执行的 cutover 方案，而不是一个永远带着历史尾巴往前拖的半迁移方案。
