# `/skill-runs` 唯一正式入口收敛方案（v3，2026-04-16）

## 0. 结论先行

本方案的最终目标是：

- **`/api/v1/skill-runs` 成为唯一正式的运行创建 API**
- **general / case 两类 skill 统一为 durable queue 语义**
- **general skill 的正式交互壳是 `chat`**
- **case skill 的正式交互壳是独立工作台**
- **case skill 保持 `medical_strict + case`，不强行改造成 `general_flexible`**
- **旧 `/reviews` 创建入口退出正式产品路径**
- **历史病历类 skill 不承担兼容负担，允许按新规范重写**

本方案**不追求本轮统一 execution engine**。  
本轮统一的是：

1. 正式创建 API
2. durable queue 语义
3. 入口心智
4. 详情命名空间
5. skill 驱动创建语义

一句话：

> 统一的是“从 skill 出发如何正式运行”，不是把所有 skill 都硬塞进同一个 UI 壳。

---

## 1. 现状诊断

## 1.1 当前是“门面统一”，不是“执行统一”

当前产品表面上已有：

- 统一运行页：`/skills/[skillId]/run`
- 统一 create API：`POST /api/v1/skill-runs`

但内部仍然分流成两套执行模型：

- `general_flexible` → general engine
- `medical_strict + case` → review pipeline

因此当前 `/skill-runs` 实际上只是一个 **router façade**。

## 1.2 当前是“多壳并存”，不是“交互规则明确”

当前前端已经同时存在：

- chat 壳
- workspace 壳
- unified run page
- old reviews/new 入口

问题不是“有多种壳”本身，而是：

- 哪种 skill 该进哪种壳没有被正式定义
- 同一个 skill 在不同入口下可能进不同页面
- 用户看到的是“系统里像有两三套运行方式”

因此 v3 的新增目标不是强行统一成一个页面，而是：

> 明确 general 与 case 的正式交互壳分工，并让所有入口遵循同一条分流规则。

## 1.3 当前 case skill 的最严重问题

case skill 通过 `/skill-runs` 创建运行时，会调用：

- [backend/app/services/skill_run_router_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_run_router_service.py)
- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)

当前 case path 仍然走 `create_review_with_progress()`，其行为是：

- 先写 `review_runs`
- 状态置为 `queued`
- 然后在 **API 进程内启动本地线程**

这不是 durable queue，已导致真实问题：

- `review_runs.status = queued`
- `started_at = NULL`
- Redis 无对应 job
- worker 没有消费
- 页面长时间等待无结果

这说明问题不是“只是旧路径还在”，而是 **case 路径的正式执行语义本身不可靠**。

## 1.4 当前已知架构约束

### A. case skill 不适合粗暴改成 `general_flexible`

原因：

- 病历质控、本质上仍是 clinical case runtime
- 依赖 case 文件 / case snapshot / evidence-constrained review
- 依赖 report / audit / derived views / ACL / approval status

所以本方案明确不做：

- 把 `chart_qc_case_review` 改成 deep-agent 通用任务
- 为统一入口而牺牲 case engine 的领域语义

### B. 当前 `create_review_async()` 也未达标

即使把 case path 改去调 `create_review_async()`，当前实现仍有 3 个问题：

1. 先 `INSERT review_runs(status='queued')` 再 enqueue
2. 在已有 event loop 时使用 `loop.create_task(...)` fire-and-forget
3. 某些异常场景仍会 fallback 到 API 进程内 inline 执行

因此：

> Phase 1 不能只是“把 case path 从 `create_review_with_progress()` 改成 `create_review_async()`”，而必须重写 case durable enqueue 语义。

---

## 2. 核心决策（冻结）

## D1. `/skill-runs` 是唯一正式 create API

从本方案落地开始：

- 正式 create path 只有 `POST /api/v1/skill-runs`
- `/reviews/new`
- `POST /api/v1/reviews`
- 任何直接暴露 `CreateReviewRequest` / `review_types`

都不再是正式产品入口。

## D2. 保留双 runner，不强做单 engine

允许：

- `runner_scope = general`
- `runner_scope = case`

但两者必须共享以下语义：

- durable queue
- 明确状态机
- 明确 detail / events 能力
- 统一 run 创建心智

## D3. 正式交互壳按 runner_scope 分流

这是 v3 相比 v2 新增的核心决策。

### general 的正式交互壳

- **chat**

含义：

- 用户从 skill 视角点击“运行”
- 系统自动进入 pinned session / chat session
- general skill 的主要交互方式是对话、多轮追问、连续上下文

### case 的正式交互壳

- **独立工作台**

含义：

- 用户从 skill 视角点击“运行”
- 系统进入独立 case workspace / run page
- case skill 的主要交互方式是：
  - 选病例 / 传文件
  - 结构化输入
  - 明确发起运行
  - 查看报告、证据、事件、派生结果

### 解释

这不是在制造两套产品，而是在明确：

- `general` 适合 conversation shell
- `case` 适合 workspace shell

统一的是：

- 用户总是从 skill 出发点击运行
- 后端总是从 `/skill-runs` 创建 run

## D4. `queued` 的语义必须被收紧

从 v3 开始，`queued` 的定义改为：

> 该 run 已经成功写入 durable queue，等待 worker pickup。

因此不允许：

- DB 已写 `queued`
- 但 Redis 中无对应 job

为满足这一点，case enqueue 需要引入：

- `enqueueing`

本方案选择：

- **显式引入 `enqueueing`**

状态定义：

- `enqueueing`：run 记录已创建，正在尝试入队，尚未完成 durable queue 交接
- `queued`：已成功入 queue
- `failed`：入队失败或后续执行失败

## D5. Progress 跨进程必须强制 Redis

case run 改成 ARQ 后，worker 与 API 进程分离，SSE 事件必须可跨进程读取。

因此：

- 生产环境必须强制 `RedisProgressBackend`
- 不允许生产环境 fallback 到 `MemoryProgressBackend`
- `push_event / push_complete / push_error / cleanup` 都必须经过 Redis

这是 Phase 1 硬要求，不是“可选增强”。

## D6. `/skill-runs/[runId]` 必须在 Phase 2 同步落地

如果 Phase 2 宣称 `/skill-runs` 是统一命名空间，但创建后 general/case 仍分别跳不同的老详情 URL，则“统一入口”在产品层立刻破功。

因此：

- Phase 2 必须新增 `/skill-runs/[runId]`
- 可以先做 thin alias，内部复用现有详情组件
- `/reviews/{runId}` 仅保留为历史兼容地址

## D7. 历史病历类 skill 不做兼容债务

病历类 skill 允许重写，不要求：

- 延续旧 authoring 容错
- 延续旧 review_type-only 创建方式
- 对旧 skill 的缺失字段做长期自动修补

---

## 3. 目标状态

## 3.1 产品层目标

### 唯一正式 create API

- `POST /api/v1/skill-runs`

### skill 运行入口的统一规则

用户永远从 skill 视角点击“运行”，系统自动分流：

- `general` → chat
- `case` → 独立工作台

### 统一详情命名空间

- `/skill-runs/[runId]`

### 退出正式入口的页面

- `/reviews/new`

## 3.2 执行层目标

```text
Skill card / studio / market / my-skills
          |
          v
       skill intent
          |
          +--> general skill -> chat shell
          |                    |
          |                    v
          |              POST /api/v1/skill-runs
          |                    |
          |                    v
          |               general queue -> general worker
          |
          +--> case skill    -> case workspace
                               |
                               v
                         POST /api/v1/skill-runs
                               |
                               v
                         case queue -> review worker
```

这里统一的不是 UI 壳本身，而是：

- 创建语义
- durable queue 语义
- detail 命名空间
- retry / cancel / ACL / 审计语义

## 3.3 统一状态机

所有 skill run 遵守：

- `enqueueing`
- `queued`
- `running`
- `success`
- `failed`
- `blocked`
- `cancelled`（若后续支持）

并补充 2 条约束：

1. `queued` 只代表已成功入 durable queue
2. `enqueueing` 超过阈值必须被后台 reaper 收敛到 `failed`

---

## 4. 交互壳原则（新增）

## 4.1 为什么不是“所有 skill 都进 chat”

因为 case skill 天然需要：

- 文件上传
- case 选择
- 结构化输入
- 报告/证据/事件/派生结果查看

如果强行塞进 chat，最后会变成：

- chat 外壳
- 里面塞大量工作台控件

那本质上还是 workspace，只是披了 chat 的皮。

## 4.2 为什么不是“所有 skill 都进统一 run page”

因为 general skill 天然更适合：

- 自由输入
- 多轮追问
- 连续上下文
- pinned session

因此对 general 来说，chat 本来就是更自然的正式交互壳。

## 4.3 规则应当面向系统，不面向业务词汇

不要用：

- 病历相关 / 非病历相关

而要用：

- `runner_scope = case`
- `runner_scope = general`

因为这两个才是系统真正稳定的分界。

---

## 5. 旧路径处置（明确，不留二选一）

## 5.1 `/reviews/new`

处置：

- 退出正式产品入口
- 前端导航与按钮不再指向此页
- 可短期保留跳转页，但不再承载正式创建能力

## 5.2 `POST /api/v1/reviews`

处置：

- **Phase 2 直接返回 `410 Gone`**
- 并带 `Deprecation` / `Link` header，指向 `/api/v1/skill-runs`

注意：

- 这是 HTTP create route 的退场
- 不是要求内部 service 立即删除

## 5.3 `/reviews/{runId}`

处置：

- Phase 2 起只作为历史兼容 URL
- 推荐重定向到 `/skill-runs/{runId}`
- 不再对新产品入口暴露 review-centric URL

## 5.4 `create_review_with_progress()`

处置：

- Phase 1 起不再被 `/skill-runs` case path 调用
- 短期只允许用于测试 / 迁移期内部工具
- Phase 3 进入删除范围

---

## 6. Phase 1：先把 case skill run 变成真正 durable queue

## 6.1 目标

解决“queued 但没有真正入队”的根问题。

## 6.2 范围

涉及文件：

- [backend/app/services/skill_run_router_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_run_router_service.py)
- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)
- [backend/app/worker.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/worker.py)
- [backend/app/graph/progress.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/progress.py)

## 6.3 核心实现要求

### P1-A. case path 停止调用 `create_review_with_progress()`

改为新的 durable queue create path，例如：

- `create_review_queued()`

注意：

- 这里不能简单“改调当前 `create_review_async()`”就算完成
- 必须同时修正其 enqueue 语义

### P1-B. 重写 case enqueue 语义

推荐流程：

1. 创建 run 记录，状态 `enqueueing`
2. `await enqueue_job(...)`
3. enqueue 成功：
   - 更新为 `queued`
   - 写 `enqueued_at`（若无列则补列）
   - commit
4. enqueue 失败：
   - 更新为 `failed`
   - 写 `error_text`
   - 写 `trace_json / trace_version`
   - commit

**明确禁止**：

- 先 commit `queued` 再 fire-and-forget enqueue
- 在已有 event loop 时 `create_task(...)` 后立刻返回成功
- enqueue 失败时回退到 API 进程内 inline workflow 执行

### P1-C. case run progress 必须跨进程可见

Phase 1 的硬要求：

- worker push 的 case progress 必须能被 API 进程 SSE 消费到
- 生产环境必须强制 Redis progress backend
- `MemoryProgressBackend` 只允许本地开发或测试

### P1-D. stranded queued run 清理

Phase 1 上线时必须做 2 件事：

1. **一次性 cleanup SQL**
   - `status IN ('queued', 'enqueueing')`
   - `started_at IS NULL`
   - `created_at < release_time`
   - 批量标记为 `failed`
   - `error_text = 'superseded_by_durable_queue_migration'`

2. **后台 reaper**
   - 周期扫描 `enqueueing` / `queued`
   - 若超过阈值且 Redis 中无 job / 无 in-progress
   - 标记为 `failed`

## 6.4 Phase 1 验收标准

- case run 创建后，不会出现“DB 为 queued，但 Redis 无 job”
- enqueue 失败时：
  - `status = failed`
  - `error_text` 非空
  - `trace_json` 非空
- case run 在 worker 中 push 的进度事件，API 进程 SSE 能收到
- 生产环境不允许 progress silently fallback 到 memory
- 不再使用 API 进程内后台线程执行正式 case run

---

## 7. Phase 2：统一入口心智与详情命名空间

## 7.1 目标

让 general / case 的正式入口规则在 UI 层稳定下来。

## 7.2 范围

涉及文件：

- `my-skills`
- `market`
- `skill-studio`
- chart 工作台
- `/skills/[skillId]/run`
- `/skills/[skillId]/workspace`
- 新增 `/skill-runs/[runId]`

## 7.3 核心实现要求

### P2-A. 所有“运行”按钮统一从 skill 视角出发

但不是统一跳同一个页面，而是统一走同一个分流规则：

- `general` → chat
- `case` → workspace

### P2-B. general skill 正式进入 chat

目标：

- `general` skill 的主入口不再默认进入 run form page
- 进入 pinned session / chat session

### P2-C. case skill 正式进入独立工作台

目标：

- `case` skill 的主入口不再进入 chat
- 进入独立 run/workspace 页面

### P2-D. `/skill-runs/[runId]` 统一详情命名空间

要求：

- general / case 都能通过该 URL 打开详情
- 内部允许 thin-wrap 现有 general/review detail 组件

## 7.4 Phase 2 验收标准

- 所有运行按钮遵循统一分流规则
- general 不再被默认带到 run form page
- case 不再被默认带到 chat
- 新创建 run 的详情路径统一是 `/skill-runs/[runId]`

---

## 8. Phase 3：去掉 legacy `review_types` 创建语义

## 8.1 目标

让 skill 成为唯一正式运行对象。

## 8.2 核心实现要求

- 正式 create path 必须以 `skill_id` 发起
- `review_types` 仅保留为 skill 元数据，不再作为用户级正式创建参数
- `CreateReviewRequest` 不再作为正式开放模型继续演化

## 8.3 Phase 3 验收标准

- 新增运行功能时，不再出现 review_type-only create API
- `skill_id` 是唯一正式起点

---

## 9. Phase 4：病历类 skill 新规范收口

## 9.1 新规范

病历类 skill 必须满足：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`
- 完整 `run-config-v2`
- 完整 authoring / runtime bundle

## 9.2 明确不再承担的兼容项

- 旧 skill authoring 缺口自动修补
- review_type-only 时代的历史容错
- 旧 chart skill 的长期双栈兼容

## 9.3 Phase 4 验收标准

- 新建病历类 skill 全部满足新规范
- 历史病历类 skill 可直接重写，不再被平台默认兼容

---

## 10. Phase 5（可选，但建议写入）：查询层去 review 化

这不是本轮阻塞项，但要避免“中期再说”变成空话。

两种可选做法，至少选一种写死：

### 方案 A：承认 `review_runs` 会长期存在

- 删除文档里所有“中期隐藏 review 词汇”的模糊承诺
- 明确：
  - `review_runs` 是 case engine 的底层表名
  - 产品层不暴露即可

### 方案 B：补一个轻量统一查询层

- 新增 `skill_runs` view / service facade
- 查询层不再要求上层知道 `review_runs` vs `general_runs`

本方案更推荐 B，但如果本轮不做，至少不要继续保留不可兑现的“中期再收口”表述。

---

## 11. retry / cancel / ACL / 审计要求

这次不能只统一 create。

## 11.1 retry / cancel

要求：

- retry / cancel 也要逐步收敛进 `/skill-runs` 命名空间
- 不允许 create 统一、retry 还停留在 review-only 心智

## 11.2 ACL / 关键字段保持一致

新的正式创建路径必须 1:1 保留：

- `visibility_scope`
- `owner_user_id`
- `approval_status`
- `department_id`
- `trace_json`
- `trace_version`

## 11.3 审计

要求：

- 新链路不丢失现有 audit / trace 能力
- case run 从 `/skill-runs` 进入后，审计字段仍完整可追

---

## 12. 测试与回滚

## 12.1 Feature Flag

Phase 1 必须带一个短期 feature flag，例如：

- `CASE_SKILL_RUN_USE_DURABLE_QUEUE`

策略：

- 默认开启
- 出现生产异常时可快速切回
- 观察窗口结束后删除

## 12.2 测试清单

Phase 1 至少覆盖：

1. **enqueue 成功**
   - run 从 `enqueueing -> queued -> running`

2. **Redis 不可用 / enqueue 失败**
   - run 直接 `failed`
   - `error_text` / `trace_json` 落库

3. **worker pickup**
   - `started_at` 被写入
   - claim 语义正确

4. **跨进程 SSE**
   - worker push 的 progress，API SSE 可以收到

5. **reaper**
   - 假造 stranded run，能被自动收敛到 failed

6. **`/skill-runs/[runId]` detail**
   - case/general 都能打开

## 12.3 回滚策略

如果 Phase 1 上线后异常：

- 通过 feature flag 立即切回旧执行方式
- 保留新的 DB 字段，但暂停使用 durable queue create path
- 所有本次 release 期间进入 `enqueueing` 超时的 run 批量标 failed

---

## 13. 最终验收标准

### A. 入口统一

- 正式 create API 只有 `/api/v1/skill-runs`
- 用户总是从 skill 视角点击运行
- general / case 的分流规则稳定且全局一致

### B. durable queue 统一

- general / case 都使用 durable queue
- case 不再依赖 API 进程内线程
- `queued` 只表示已成功入 queue

### C. 交互壳分工清晰

- `general` 的正式交互壳是 chat
- `case` 的正式交互壳是独立工作台
- 不再出现同一 skill 在不同入口进入不同壳的正式行为

### D. 详情命名空间统一

- 新创建 run 的详情统一到 `/skill-runs/[runId]`

### E. 技能驱动统一

- 正式创建运行必须从 `skill_id` 出发
- 不再继续扩展 `review_types` 直创语义

### F. 历史债务有收口

- stranded queued 有一次性清理
- 有后台 reaper
- 历史病历类 skill 可以重写，不背长期兼容债务

---

## 14. 给 Claude 的重点评审问题

请重点看这 7 点：

1. `enqueueing -> queued/failed` 是否是当前仓库里最稳的落地方式
2. Phase 1 是否还遗漏了 case enqueue 语义的关键竞态
3. 强制 RedisProgressBackend 是否应该更早上升为平台级约束
4. general→chat / case→workspace 的分流原则是否合理
5. Phase 2 就补 `/skill-runs/[runId]` 是否足够解决“统一心智”问题
6. `POST /api/v1/reviews` 直接 410 是否会伤到内部迁移路径
7. Phase 5 应该选“承认 review_runs 长期存在”还是“补一个轻量 skill_runs facade”

---

## 最终建议

**建议推进 v3。**

相对 v2，v3 的核心新增是：

- 不再把“唯一正式运行页”误写成一个统一页面
- 明确 general / case 的正式交互壳分工
- 把“统一入口”重新定义为：
  - 从 skill 出发点击运行
  - 后端统一用 `/skill-runs`
  - 前端按 runner_scope 进入最合适的正式壳

这样比“所有 skill 都塞同一个页面”更真实，也更符合当前代码基础。 
