# `/skill-runs` 唯一正式入口收敛方案（v5，2026-04-16）

## 0. 结论先行

`v5` 相比 `v4` 的核心变化不是再加一层概念，而是把最容易在实施时漂移的 5 件事彻底写死：

1. **把“壳策略”与“最终壳”拆成两个字段**
2. **不再保留“chat-first general”这类幽灵概念**
3. **明确现有 chat-first general skill 的迁移策略**
4. **明确 `/reviews/new` 退出后，多 skill 复合运行能力的取舍**
5. **把 cancel 机制与关键观测指标前置到 Phase 1**

本方案最终目标仍然不变：

- **`POST /api/v1/skill-runs` 是唯一正式 create API**
- **general / case 共享 durable queue 语义**
- **详情命名空间统一为 `/skill-runs/[runId]`**
- **正式入口从 skill 视角出发**
- **并非所有 skill 都共用同一个前端 UI 壳**

一句话：

> 统一的是创建、排队、详情与心智；不统一的是所有 skill 必须长成一个页面。

---

## 1. 现状与 v4 之后剩下的真正问题

`v4` 已经明确了：

- `runner_scope` 负责执行层分流
- `preferred_entry_shell` 负责前端壳分流
- `general` 不再粗暴地全进 chat
- `/skills/[skillId]/run` 是 canonical entry，而不是固定页面

但在真正实施前，仍有 4 个必须消歧的点：

1. `preferred_entry_shell` 到底是**派生字段**还是**authoring 配置字段**
2. “chat-first general” 到底存在哪里
3. `pptx-test` 这类今天已经偏 chat 的 skill，Phase 2 到底保留还是回退
4. `/reviews/new` 退出后，旧的“一次案例跑多个 review_types / 多 skill”能力是保留还是主动取消

`v5` 就是为了解掉这 4 个点。

---

## 2. 双字段模型（冻结）

## D1. `runner_scope` 仍然只负责执行层

执行层分流保持：

- `general`
- `case`

它回答的问题只有一个：

> 这条 run 应该进入 general engine，还是 case/review engine。

它**不再直接充当前端正式入口判据**。

## D2. 新增存储字段：`entry_shell_policy`

新增 authoring / version 级存储字段：

- `entry_shell_policy`

合法值：

- `auto`
- `chat`
- `general_run`
- `case_workspace`

含义：

- `auto`：交由后端统一 resolver 根据 skill 元信息与迁移规则计算
- `chat`：强制正式壳为 chat
- `general_run`：强制正式壳为 structured general run
- `case_workspace`：强制正式壳为 case 独立工作台

这是真正的 **stored authoring field**。

## D3. API 对前端返回的正式字段：`preferred_entry_shell`

对前端暴露时，不返回“策略值”，而返回**已解析完成的最终壳**：

- `preferred_entry_shell`

合法值：

- `chat`
- `general_run`
- `case_workspace`

规则：

- API **不得返回 null**
- API **不得把 `auto` 原样暴露给前端**
- 前端只读 `preferred_entry_shell`
- 前端不再读取 `launch_contract.mode` 做正式入口分流

一句话：

- `entry_shell_policy` 是内部配置
- `preferred_entry_shell` 是前端消费的最终结果

这就是 `v5` 用来彻底解掉 `v4` 中“派生字段 vs 存储字段”矛盾的模型。

## D4. 统一 resolver 位点

后端必须只有**一个**解析入口，例如：

- `skill_service.resolve_preferred_entry_shell(...)`

该 resolver 负责：

1. 读取 `entry_shell_policy`
2. 若为显式值，则直接返回
3. 若为 `auto`，按统一规则计算
4. 输出非空 `preferred_entry_shell`

所有 skill 详情 / 列表 / market / my-skills / studio summaries 都必须复用这一个 resolver。

禁止：

- skill 详情现算一套
- market 再现算一套
- 前端再自己猜一套

---

## 3. 正式交互壳解析规则（`auto` 模式）

## 3.1 case

若：

- `runner_scope = case`

则：

- `preferred_entry_shell = case_workspace`

没有例外。

## 3.2 general

若：

- `runner_scope = general`

则在 `entry_shell_policy = auto` 时按以下规则解析：

### A. deep-agent / 对话型 general

若满足任一条件：

- `runtime_adapter = deep_agent`
- 或 skill 被列入“现有 chat-first general 白名单”

则：

- `preferred_entry_shell = chat`

### B. 结构化/一次性 general

若满足任一条件：

- `runtime_adapter in {'prompt', 'workflow'}`
- 或 skill 缺少足够元信息，无法证明其属于 chat-first general

则：

- `preferred_entry_shell = general_run`

### C. 历史 skill 保守兜底

对所有缺少充分 authoring 元信息的历史 general skill：

- 默认进入 `general_run`
- 不默认进入 chat

但注意：**这条保守兜底不覆盖“已确认当前生产是 chat-first”的技能**。见 §4。

---

## 4. 历史 chat-first general 的迁移策略（新增冻结）

## 4.1 原则

`v5` 不再假设“静态元信息不够，就一定改回 general_run”。

迁移期必须额外识别一类 skill：

- **当前产品中已经稳定以 chat / pinned session 方式运行的 general skill**

对于这类 skill：

- Phase 2 默认保持为 `chat`
- 不因为缺少 `runtime_adapter = deep_agent` 就自动回退到 `general_run`

## 4.2 `pptx-test` 的处理

当前代码现实中：

- [frontend/src/app/my-skills/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/my-skills/page.tsx:486) 把 `executionProfile === "general_flexible"` 视为支持 chat session
- `pptx-test` 当前库中是 `general_flexible`

因此：

- **在现状产品行为里，`pptx-test` 属于 chat-first general**

所以在 `v5` 中：

- `pptx-test` 在 Phase 2 默认归入 `chat`
- 除非作者后续显式把 `entry_shell_policy` 改成 `general_run`

一句话：

> `pptx-test` 不会因为 `v5` 上线而被默默从 chat 打回结构化 run 壳。

## 4.3 迁移清单

Phase 2 前必须产出一份迁移清单：

- 当前已经跑在 chat / pinned session 流里的 general skill 列表
- 这些 skill 在迁移时默认写入：
  - `entry_shell_policy = chat`
  - 或由迁移脚本写入等价显式值

避免上线后出现“本来在 chat 里工作的 skill 被带去 general_run”的体验回退。

---

## 5. 路由角色冻结

## 5.1 `/skills/[skillId]/run`

这是 **canonical skill entry URL**。

它的职责是：

- 永远可被外部 deep link 命中
- 读取 skill 详情中的 `preferred_entry_shell`
- 再做壳分流：
  - `chat` -> `/skills/[skillId]/chat`
  - `general_run` -> 本页渲染 structured general run
  - `case_workspace` -> `/skills/[skillId]/case`

它不再等价于某一种固定 UI。

## 5.2 `/skills/[skillId]/chat`

正式 chat 壳。

它承接：

- 当前 `/skills/[skillId]/workspace` 的 pinned session / ChatView 语义

## 5.3 `/skills/[skillId]/case`

正式 case 独立工作台壳。

它承接：

- 病例选择
- 文件上传
- 结构化输入
- 报告 / 证据 / 事件 / 派生结果

## 5.4 `/skills/[skillId]/workspace`

Phase 2 起仅保留兼容跳转：

- `/skills/[skillId]/workspace` -> `/skills/[skillId]/chat`

不再作为正式产品语义使用。

## 5.5 `/skill-run/[skillId]`

Phase 2 起统一重定向到：

- `/skills/[skillId]/run`

禁止继续保留独立实现。

## 5.6 快路径优化

`/skills/[skillId]/run` 是 canonical fallback URL，但不是所有场景都必须先跳它。

对于已经拿到 skill summary 且已知 `preferred_entry_shell` 的页面：

- `my-skills`
- `market`
- `skill-studio`

可以直接跳目标壳 URL：

- `chat`
- `general_run`
- `case_workspace`

不必先走 `/run` 中转。

---

## 6. `/reviews/new` 的正式替代与能力取舍

## 6.1 `/reviews/new` 的替代路径

Phase 2 起：

- `/reviews/new` 退出正式产品入口

替代方式写死为：

1. 用户先从 `my-skills / market / skill-studio` 选择一个 skill
2. 若该 skill 是 case skill，则进入 `/skills/[skillId]/case`
3. 在 case workspace 内完成病例上传/选择与运行

也就是说：

> 正式产品路径中不再存在“脱离 skill 的病例新建页”。

## 6.2 多 skill / 多 review_types 复合运行

`v5` 在这里明确表态：

- **Phase 2 起，旧 `/reviews/new` 的多 review_types / 多 skill 复合运行能力取消**
- 正式运行语义改为：
  - **一次 run 只对应一个 skill**

如果将来业务还需要：

- 作为新的“skill bundle / composite run”特性重新设计
- 不再复活旧的 `review_types[]` 直创语义

这不是“暂时不写”，而是**明确的产品取舍**。

## 6.3 `/api/v1/reviews`

Phase 2 直接：

- 返回 `410 Gone`
- 带 `Deprecation` header
- 带 `Link: /api/v1/skill-runs`

内部 service 可短期保留，但不再作为正式 HTTP create path。

---

## 7. Phase 1：durable queue 收口（前置项明确）

## 7.1 目标

Phase 1 要同时解决：

- case create stranded queued
- retry/cancel 旧线程回路
- enqueue 语义不可观测

## 7.2 状态机

两套 run 表统一支持：

- `enqueueing`
- `queued`
- `running`
- `success`
- `failed`
- `blocked`
- `cancelled`

## 7.3 create 语义

### P1-A. case create 改成 durable queue

`/skill-runs` case path 不再调用 `create_review_with_progress()`。

改为：

- `create_review_queued()` 或等价 durable create path

### P1-B. queue 交接语义

流程固定为：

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

- 先 commit `queued` 再异步 enqueue
- `create_task(...)` fire-and-forget 后就当成功
- enqueue 失败回退到 API 进程内 inline 执行

### P1-C. general path 是否同步采用 `enqueueing`

`v5` 在这里也写死：

- **general path Phase 1 同步采用 `enqueueing -> queued` 两步**

原因：

- 不再允许 general / case 的“正式状态机语义”不一致
- `general_runs` 不只是扩列，也同步进入同一状态机

## 7.4 retry / cancel

### P1-D. retry

retry 必须直接复用新的 durable queue create 语义。

不允许：

- create 修好了
- retry 还走旧 thread / 旧 review-only create path

### P1-E. cancel（写死，不再留空）

取消行为按 3 段定义：

1. **pre-pickup**
   - 若 job 仍在队列中，撤销该 queued job
   - run 状态更新为 `cancelled`

2. **post-pickup / running**
   - worker 通过 `cancellation_requested` 或等价标志在阶段边界检查
   - 安全退出并写入 `cancelled`

3. **已产出部分结果**
   - 允许先落已生成的可审计结果
   - 然后以 `cancelled` 收尾
   - 不允许“UI 显示已取消，但 worker 无视继续完整跑完”

## 7.5 进度事件

生产环境：

- 强制 `RedisProgressBackend`
- 禁止 `MemoryProgressBackend` fallback

## 7.6 清理与 reaper

必须同时做：

- 一次性 cleanup SQL（清理历史 stranded `enqueueing/queued`）
- 后台 reaper（扫超时但 Redis 无 job / 无 in-progress 的 run）

## 7.7 Phase 1 前置观测指标

下面两项指标不再放到后期，而是**直接作为 Phase 1 验收的一部分**：

1. `enqueueing -> queued` 耗时分布
2. enqueue 失败率

Phase 1 灰度通过的最低要求：

- 这两项指标稳定
- 且没有持续性异常尖峰

其他可观测性指标可继续放到后续 Phase 扩展。

---

## 8. Phase 2：前端入口与详情命名空间收口

## 8.1 API 要求

以下 skill 相关 API 必须返回：

- `runner_scope`
- `preferred_entry_shell`

且：

- `preferred_entry_shell` **必须非空**
- 对缺少 authoring 元数据的 skill，后端通过 resolver 自动兜底
- 不允许前端收到 `null`
- 不允许前端收到 `auto`

## 8.2 前端正式分流规则

前端只认：

- `preferred_entry_shell`

正式分流时：

- 不再读取 `launch_contract.mode`
- 不再根据 `execution_profile / runtime_adapter` 自己猜壳

## 8.3 CI 护栏

为避免“伪统一”回潮，Phase 2 加一条简单护栏：

- 在前端路由/跳转上下文中，禁止继续使用 `launch_contract.mode` 作为正式分流条件

可先用：

- grep-based lint
- 或轻量 CI rule

实现。

## 8.4 统一详情页

新增：

- `/skill-runs/[runId]`

general / case 都能打开，内部可 thin-wrap 现有 detail 组件。

## 8.5 旧详情跳转

- `/reviews/[runId]` -> `/skill-runs/[runId]`

---

## 9. Phase 3：skill 新规范

## 9.1 case

case skill 必须满足：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`
- 完整 run-config / runtime bundle / authoring bundle

## 9.2 general

general skill 不再允许“壳归属不明确”。

每个 general skill 最终都必须明确：

- `entry_shell_policy = chat`
- 或 `general_run`
- 或 `auto`

并保证 resolver 最终能输出稳定 `preferred_entry_shell`。

## 9.3 历史 general skill 迁移

历史 general skill 迁移分两类：

1. **已确认 chat-first 的 skill**
   - 直接写入 `entry_shell_policy = chat`

2. **未确认或缺元数据的 skill**
   - 先保持 `auto`
   - 由 resolver 保守落到 `general_run`

---

## 10. Phase 4：观测、查询层与长期收口

## 10.1 查询层去 review 化

至少二选一写死：

### 方案 A

- 承认 `review_runs` 长期存在
- 删除所有“中期再隐藏 review”的模糊承诺

### 方案 B

- 增加轻量 `skill_runs` facade / view
- 查询层不再显式区分 `review_runs` 与 `general_runs`

更推荐 B。

## 10.2 扩展观测

在 Phase 1 的两项核心指标之外，继续补：

1. reaper 每轮收敛 run 数
2. SSE 端到端事件延迟

至少配置一条告警：

- `enqueueing > 30s` 持续超过阈值报警

---

## 11. 最终验收标准

### A. create API 统一

- 正式 create API 只有 `/api/v1/skill-runs`

### B. durable queue 统一

- general / case 都进入 `enqueueing -> queued -> running`
- case 不再依赖 API 进程内线程
- retry / cancel 不再复活旧线程语义

### C. 前端正式入口稳定

- 前端只认 `preferred_entry_shell`
- `launch_contract.mode` 不再承担正式分流职责
- `/skills/[skillId]/run` 是 canonical entry，但不是固定 UI 壳

### D. 路由角色清晰

- `/skills/[skillId]/run`：canonical entry
- `/skills/[skillId]/chat`：正式 chat 壳
- `/skills/[skillId]/case`：正式 case workspace 壳
- `/skills/[skillId]/workspace`：兼容跳转
- `/skill-run/[skillId]`：兼容跳转

### E. general / case 分工真实

- `case` -> `case_workspace`
- `general` 中 chat-first 与 structured one-shot 被明确区分

### F. 历史债务有明确取舍

- `pptx-test` 这类已知 chat-first general 不会被静默打回 `general_run`
- `/reviews/new` 退出后，多 skill 复合运行能力明确取消，不再隐式保留

---

## 12. 给 Claude 的重点评审问题

请重点看这 6 点：

1. 把 `entry_shell_policy` 与 `preferred_entry_shell` 拆成两个字段，是否比 `v4` 更稳
2. `pptx-test` 与现有 chat-first general 的迁移策略是否已经足够明确
3. Phase 2 明确取消多 skill 复合运行是否合理
4. cancel 的三段机制是否足够清楚
5. 把两项关键观测指标前置到 Phase 1 是否合理
6. general path 同步采用 `enqueueing -> queued` 是否值得在本轮一起做

---

## 最终建议

**建议推进 v5。**

相对 `v4`，`v5` 最关键的增强是：

- 不再让 `preferred_entry_shell` 处于“像派生字段、又像配置字段”的模糊地带
- 不再让 `pptx-test` 这类现实中已经 chat-first 的 skill 因方案上线而静默回退
- 不再把 `/reviews/new` 退出带来的能力变化留成默认回归
- 不再把 cancel 和关键观测项推到后面再说

这样 `Phase 1` 和 `Phase 2` 才真正具备“可以开工”的定义，而不是继续把最容易打架的部分留到实施现场解决。
