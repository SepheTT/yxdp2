# `/skill-runs` 唯一正式入口收敛方案（v4，2026-04-16）

## 0. 结论先行

本方案在 `v3` 基础上进一步收敛为：

- **`POST /api/v1/skill-runs` 是唯一正式 create API**
- **general / case 统一 durable queue 语义**
- **详情命名空间统一为 `/skill-runs/[runId]`**
- **前端不再按“一个页面包打天下”设计，而是按后端返回的正式交互壳分流**
- **`runner_scope` 负责执行层分流，`preferred_entry_shell` 负责前端壳分流**
- **不再继续使用当前语义混乱的 `workspace` 一词来同时指代 chat 壳和 case 壳**

一句话：

> 统一的是 create API、durable queue、详情命名空间和 skill-first 心智；不统一的是所有 skill 必须长在同一个前端壳里。

---

## 1. 为什么需要 v4

`v3` 的方向已经正确，但还有 4 个会直接影响实施的拧巴点：

1. 当前仓库里 `/skills/[skillId]/workspace` 已经是 **pinned chat 壳**，不能再用 `workspace` 指代新的 case 独立壳。
2. 前端今天没有 `runner_scope`，更没有“正式交互壳”字段；若不补，前端只能继续读 `launch_contract.mode` 或自己复制推导逻辑。
3. `general -> chat / case -> workspace` 仍然太粗；`prompt/workflow` 类 general skill 不应被强塞进 chat。
4. `/skills/[skillId]/run`、`/reviews/new`、`/skill-run/[skillId]` 的去向必须冻结，否则 Phase 2 会再次落入“第三次半迁移”。

因此 `v4` 的目标是：

- 把前端分流模型从 `runner_scope` 升级成 **两层模型**
- 把现有路由的角色全部冻结
- 让 `pptx-test` 这类 general skill 也能被自然放入正确壳中

---

## 2. 两层分流模型（新增冻结）

## D1. 执行层字段：`runner_scope`

`runner_scope` 只负责后端执行层分流：

- `general`
- `case`

它回答的问题是：

> 这次 run 该进入 general engine，还是 case/review engine。

它**不再直接作为前端 UI 分流的唯一判据**。

## D2. 前端交互层字段：`preferred_entry_shell`

新增后端统一计算字段：

- `chat`
- `general_run`
- `case_workspace`

它回答的问题是：

> 这条 skill 被用户点击“运行”时，应该进入哪一种正式交互壳。

### 原则

- 前端**只读** `preferred_entry_shell`
- 前端不再自行根据 `execution_profile / runtime_adapter / launch_contract.mode` 推导壳
- `launch_contract.mode` 不再是正式产品分流键，只保留为迁移期输入

## D3. `workspace` 一词收口

从 `v4` 开始：

- **`chat` 壳**：指代今天的 pinned session / ChatView 壳
- **`case_workspace`**：指代病例/病历类独立工作台壳
- **不再用裸词 `workspace` 指代二者之一**

为避免命名冲突：

- 当前 `/skills/[skillId]/workspace` 在 Phase 2 迁移为 `/skills/[skillId]/chat`
- `/skills/[skillId]/workspace` 仅保留为兼容跳转 URL

---

## 3. 正式交互壳分流规则（冻结）

## 3.1 case

若：

- `runner_scope = case`

则：

- `preferred_entry_shell = case_workspace`

这类 skill 的正式交互壳始终是独立工作台。

## 3.2 general（细分，不再粗暴等于 chat）

若：

- `runner_scope = general`

则进一步按 skill 形态分：

### A. 对话型 general

若满足任一条件：

- `runtime_adapter = deep_agent`
- 或后端明确标记为 chat-first general
- 或迁移期兼容映射自旧 `launch_contract.mode in {'chat', 'workspace'}` 的 chat 类技能

则：

- `preferred_entry_shell = chat`

### B. 结构化/一次性 general

若满足任一条件：

- `runtime_adapter in {'prompt', 'workflow'}`
- 或 skill 明显属于“一次性结构化输入 -> 一次性结果”的 general task
- 或无明确 `runtime_adapter`，但后端无法证明其属于对话型 general

则：

- `preferred_entry_shell = general_run`

### C. 默认兜底

对于缺少完整 authoring 元数据的历史 general skill：

- 默认进入 `general_run`
- 不默认进入 chat

这条兜底是为了避免把 `pptx-test`、批量生成、流程执行类 skill 强行塞进 chat。

## 3.3 `pptx-test` 的归类

以当前已知元信息看：

- `execution_profile = general_flexible`
- `skill_scope = general`
- 当前已发布版本未体现明确 `runtime_adapter = deep_agent`
- 当前也没有明确 chat-first 的 `launch_contract`

因此在 `v4` 规则下，`pptx-test` **默认应归为 `general_run`，而不是 chat**。

只有当它后续被明确改造成“对话式 PPT 生成 skill”时，才应切到 `chat`。

---

## 4. 路由角色冻结

## 4.1 `/skills/[skillId]/run`

这是 **canonical skill entry URL**，但不再等于“一个固定页面”。

它的最终角色是：

- 用户统一点击“运行”时首先命中的 skill 入口 URL
- 页面启动时读取 skill 详情中的 `preferred_entry_shell`
- 然后按壳分流：
  - `general_run`：直接在本页渲染结构化 general run 壳
  - `chat`：跳转到 `/skills/[skillId]/chat`
  - `case_workspace`：跳转到 `/skills/[skillId]/case`

也就是说：

> `/skills/[skillId]/run` 是统一 skill 入口，不是统一 UI 壳本体。

## 4.2 `/skills/[skillId]/chat`

新增/迁移后的正式 chat 路由。

来源：

- 当前 `/skills/[skillId]/workspace` 的 pinned session chat 壳迁移到这里

用途：

- 只承载 `preferred_entry_shell = chat` 的 general skill

## 4.3 `/skills/[skillId]/case`

新增 case workspace 路由。

用途：

- 承载 `preferred_entry_shell = case_workspace` 的 skill

职责：

- 病例选择 / 文件上传
- 结构化输入
- 运行状态
- 报告、证据、事件、派生结果

## 4.4 `/skills/[skillId]/workspace`

Phase 2 起改成兼容跳转路由：

- 跳 `/skills/[skillId]/chat`

不再作为正式产品语义出现。

## 4.5 `/skill-run/[skillId]`（单数 legacy）

Phase 2 起：

- 301 / redirect 到 `/skills/[skillId]/run`

不允许继续挂载独立实现。

---

## 5. `/reviews/new` 与旧 review 入口的命运

## 5.1 `/reviews/new`

从 Phase 2 起：

- 退出正式产品入口
- 不再承担“上传病例 + 选 skill + 选 review_types”的正式创建职责

替代方式写死为：

- 用户从 `my-skills / market / skill-studio/chart` 先选择 case skill
- 进入 `/skills/[skillId]/case`
- 在 case workspace 内完成病例上传/选择与正式运行

也就是说：

> 以后没有“脱离 skill 的病例新建页”，病例运行必须先从 skill 出发。

## 5.2 `POST /api/v1/reviews`

Phase 2 直接返回：

- `410 Gone`
- `Deprecation` header
- `Link: /api/v1/skill-runs`

内部 service 可短期保留，但不再暴露为正式 HTTP create path。

## 5.3 `/reviews/[runId]`

Phase 2 起：

- 仅保留为历史兼容详情 URL
- 跳转或 thin-wrap 到 `/skill-runs/[runId]`

---

## 6. Phase 1：case durable queue 真正落地

## 6.1 目标

修掉 case skill run 的根问题：

- `queued` 但没有真正入 durable queue
- 进度只在进程内可见
- retry/cancel 还能回到旧线程路径

## 6.2 核心要求

### P1-A. 新的 case create path

`/skill-runs` 的 case path 不再调用 `create_review_with_progress()`，改走新的 durable queue create path，例如：

- `create_review_queued()`

### P1-B. 状态机

引入：

- `enqueueing`
- `queued`
- `failed`

流程：

1. 创建 run，状态 `enqueueing`
2. `await enqueue_job(...)`
3. 成功则更新为 `queued` + `enqueued_at`
4. 失败则更新为 `failed` + `error_text` + `trace_json`

### P1-C. retry / cancel 同步收口

Phase 1 不是只修 create。

要求：

- retry 不再回到 thread 路径
- cancel 也按 durable queue 语义收口

### P1-D. Progress 强制 Redis

生产环境：

- 强制 `RedisProgressBackend`
- 禁止 fallback 到 `MemoryProgressBackend`

### P1-E. stranded run cleanup + reaper

必须同时做：

- 一次性 cleanup SQL
- 后台 reaper（扫 `enqueueing` / `queued` 但无 job 的 run）

### P1-F. Expand-only DDL

数据库迁移明确包括：

- `review_runs` 新增合法状态 `enqueueing`
- 新增 `enqueued_at timestamptz`
- `general_runs` 同步扩展同名状态/列，保持状态机一致
- 老记录不做破坏性 backfill

## 6.3 Phase 1 验收

- case create / retry 都不再使用 API 进程内线程
- `queued` 一定代表 Redis 中已有 durable job
- Redis 异常时 run 直接 `failed`
- worker 的 progress 事件能被 API 进程 SSE 收到
- `enqueueing` 超时 run 会被 reaper 收敛

---

## 7. Phase 2：前端入口与详情命名空间收口

## 7.1 目标

把前端从：

- `launch_contract.mode`
- `workspace`
- `run`
- `chat`

这些历史混合分流，收成一个稳定模型：

- 只认 `preferred_entry_shell`

## 7.2 后端 API 要求

下列 skill 相关 API 必须返回：

- `runner_scope`
- `preferred_entry_shell`

覆盖至少：

- `GET /api/v1/skills/{id}`
- skill 列表 API
- market/my-skills/studio 用到的 skill summaries

### 规则

- 前端分流 **只读** `preferred_entry_shell`
- 前端不再自行根据 `launch_contract.mode` 推导正式入口
- `launch_contract.mode` 在迁移期只作为后端内部兼容输入，不再作为前端正式判据

## 7.3 前端路由收口

### P2-A. 所有“运行”按钮先统一命中 `/skills/[skillId]/run`

这是 skill-first 的统一入口动作。

### P2-B. `/skills/[skillId]/run` 执行壳分流

- `chat` -> `/skills/[skillId]/chat`
- `general_run` -> 本页渲染 structured general run
- `case_workspace` -> `/skills/[skillId]/case`

### P2-C. pinned chat 路由改名

- `/skills/[skillId]/workspace` -> `/skills/[skillId]/chat`
- 原 `workspace` 路由仅保留兼容跳转

### P2-D. 统一详情页

- 新增 `/skill-runs/[runId]`
- general / case 都能打开
- 可先 thin-wrap 现有 detail 组件

### P2-E. 旧路由跳转

- `/reviews/[runId]` -> `/skill-runs/[runId]`
- `/skill-run/[skillId]` -> `/skills/[skillId]/run`

## 7.4 Phase 2 验收

- 前端分流逻辑中不再读取 `launch_contract.mode`
- `preferred_entry_shell` 成为唯一正式入口判据
- `/skills/[skillId]/workspace` 不再承担正式 chat 路由语义
- 新建 run 详情统一进入 `/skill-runs/[runId]`

---

## 8. Phase 3：去掉 review_types 直创与旧心智

## 8.1 目标

让 skill 成为唯一正式运行对象。

## 8.2 要求

- 正式 create 必须以 `skill_id` 发起
- `review_types` 不再是用户级正式 create 参数
- `CreateReviewRequest` 不再作为正式开放模型继续演化

## 8.3 验收

- 新功能不再扩展 review_type-only create 语义
- `/reviews/new` 不再出现在正式导航或 CTA 中

---

## 9. Phase 4：skill 新规范收口

## 9.1 case

case skill 必须满足：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`
- 完整 run-config / runtime bundle / authoring bundle

## 9.2 general

general skill 必须明确其壳归属：

- chat-first general
- 或 structured general_run

不再允许“只知道它是 general，但不知道它该进 chat 还是 run 壳”。

## 9.3 历史 skill

- 历史病历类 skill 允许重写
- 历史 general skill 若缺少足够元数据，默认归入 `general_run`

---

## 10. Phase 5（建议写入，而不是口头承诺）

## 10.1 查询层去 review 化

至少二选一写死：

### 方案 A

- 承认 `review_runs` 长期存在
- 删除所有“中期再隐藏 review”的模糊承诺

### 方案 B

- 增加轻量 `skill_runs` 查询 facade / view
- 上层查询不再显式区分 `review_runs` 与 `general_runs`

更推荐 B。

## 10.2 可观测性

至少落 4 个指标：

1. `enqueueing -> queued` 耗时
2. enqueue 失败率
3. reaper 每轮收敛 run 数
4. case/general SSE 端到端事件延迟

并配置至少 1 条告警：

- `enqueueing > 30s` 持续超过阈值报警

---

## 11. 最终验收标准

### A. 统一 create API

- 正式 create API 只有 `/api/v1/skill-runs`

### B. durable queue 统一

- general / case 都具备 durable queue 语义
- case 不再依赖 API 进程内线程
- retry / cancel 不再走旧线程路径

### C. 前端分流稳定

- 前端只认 `preferred_entry_shell`
- 不再同时依赖 `runner_scope + launch_contract.mode`
- 不再出现“同一 skill 在不同入口落到不同正式壳”

### D. 路由角色清晰

- `/skills/[skillId]/run` 是 canonical entry
- `/skills/[skillId]/chat` 是 chat 壳
- `/skills/[skillId]/case` 是 case workspace 壳
- `/skills/[skillId]/workspace` 只剩兼容跳转

### E. general / case 分工真实

- `case` → `case_workspace`
- `general + deep_agent/chat-like` → `chat`
- `general + prompt/workflow/one-shot` → `general_run`

### F. 旧心智退出正式路径

- `/reviews/new` 退出正式入口
- `POST /api/v1/reviews` 返回 410
- `/reviews/[runId]` 与 `/skill-run/[skillId]` 都进入兼容跳转

---

## 12. 给 Claude 的重点评审问题

请重点看这 6 点：

1. `preferred_entry_shell` 是否比“只返回 runner_scope”更稳
2. `workspace` 术语与路由改名方案是否足够解冲突
3. `general -> chat / general_run` 的再细分是否合理
4. `/skills/[skillId]/run` 作为 canonical entry 的定义是否足够稳定
5. Phase 1 就把 retry/cancel 收进 durable queue 是否合理
6. `/reviews/new` 的替代路径是否已经足够明确

---

## 最终建议

**建议推进 v4。**

相对 `v3`，`v4` 最关键的增强不是再加新后端机制，而是把前端落地真正所需的东西写死了：

- 用 `preferred_entry_shell` 替代模糊的前端自推导
- 解掉当前 `workspace` 的语义冲突
- 明确 `general` 内部不是一刀切全进 chat
- 冻结 `/skills/[skillId]/run`、`/reviews/new`、`/skill-run/[skillId]` 的命运

这样方案才不会在 Phase 2 再次滑回“看起来统一、其实还是三套路由在打架”的状态。
