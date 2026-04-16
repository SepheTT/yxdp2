# `/skill-runs` 唯一正式入口收敛方案（v2，2026-04-16）

## 0. 结论先行

本方案的目标是：

- **`/skill-runs` 成为唯一正式的运行创建入口**
- **general / case 两类 skill 统一为 durable queue 语义**
- **case skill 保持 `medical_strict + case`，不强行改造成 `general_flexible`**
- **旧 `/reviews` 创建入口退出正式产品路径**
- **历史病历类 skill 不承担兼容负担，允许按新规范重写**

本方案**不追求本轮统一 execution engine**。  
本轮只统一：

1. 正式入口
2. durable queue 语义
3. run 详情心智
4. skill 驱动创建语义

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

## 1.2 当前最严重的问题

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

## 1.3 当前已知架构约束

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
- 明确 detail/events 能力
- 前端统一从 skill 心智进入

## D3. `queued` 的语义必须被收紧

从 v2 开始，`queued` 的定义改为：

> 该 run 已经成功写入 durable queue，等待 worker pickup。

因此不允许：

- DB 已写 `queued`
- 但 Redis 中无对应 job

为满足这一点，case enqueue 需要引入：

- `enqueueing`

或等价的过渡状态。

本方案选择：

- **显式引入 `enqueueing`**

状态定义：

- `enqueueing`：run 记录已创建，正在尝试入队，尚未完成 durable queue 交接
- `queued`：已成功入 queue
- `failed`：入队失败或后续执行失败

## D4. Progress 跨进程必须强制 Redis

case run 改成 ARQ 后，worker 与 API 进程分离，SSE 事件必须可跨进程读取。

因此：

- 生产环境必须强制 `RedisProgressBackend`
- 不允许生产环境 fallback 到 `MemoryProgressBackend`
- `push_event / push_complete / push_error / cleanup` 都必须经过 Redis

这是 Phase 1 硬要求，不是“可选增强”。

## D5. `/skill-runs/[runId]` 必须在 Phase 2 同步落地

如果 Phase 2 宣称 `/skill-runs` 是唯一正式入口，但 case run 创建后仍跳到 `/reviews/{runId}`，则“统一入口”在产品层立刻破功。

因此：

- Phase 2 必须新增 `/skill-runs/[runId]`
- 可以先做 thin alias，内部复用现有详情组件
- `/reviews/{runId}` 仅保留为历史兼容地址

## D6. 历史病历类 skill 不做兼容债务

病历类 skill 允许重写，不要求：

- 延续旧 authoring 容错
- 延续旧 review_type-only 创建方式
- 对旧 skill 的缺失字段做长期自动修补

---

## 3. 目标状态

## 3.1 产品层目标

- 唯一正式运行页：`/skills/[skillId]/run`
- 唯一正式 create API：`POST /api/v1/skill-runs`
- 唯一正式 run detail：`/skill-runs/[runId]`

所有 UI 的“运行”行为都从 skill 视角发起。

## 3.2 执行层目标

```text
Frontend
  /skills/[skillId]/run
        |
        v
POST /api/v1/skill-runs
        |
        v
SkillRunRouter
  ├─ runner_scope = general -> general queue -> general worker
  └─ runner_scope = case    -> case queue    -> review worker
```

这里的关键不是只看“有没有 queue”，而是：

- queued 语义一致
- 进度事件语义一致
- detail 查询语义一致
- retry / cancel / ACL 语义一致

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

## 4. 旧路径处置（明确，不留二选一）

## 4.1 `/reviews/new`

处置：

- 退出正式产品入口
- 前端导航与按钮不再指向此页
- 可短期保留跳转页，但不再承载正式创建能力

## 4.2 `POST /api/v1/reviews`

处置：

- **Phase 2 直接返回 `410 Gone`**
- 并带 `Deprecation` / `Link` header，指向 `/api/v1/skill-runs`

注意：

- 这是 HTTP create route 的退场
- 不是要求内部 service 立即删除

## 4.3 `/reviews/{runId}`

处置：

- Phase 2 起只作为历史兼容 URL
- 推荐重定向到 `/skill-runs/{runId}`
- 不再对新产品入口暴露 review-centric URL

## 4.4 `create_review_with_progress()`

处置：

- Phase 1 起不再被 `/skill-runs` case path 调用
- 短期只允许用于测试 / 迁移期内部工具
- Phase 3 进入删除范围

---

## 5. Phase 1：先把 case skill run 变成真正 durable queue

## 5.1 目标

解决“queued 但没有真正入队”的根问题。

## 5.2 范围

涉及文件：

- [backend/app/services/skill_run_router_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_run_router_service.py)
- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)
- [backend/app/worker.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/worker.py)
- [backend/app/graph/progress.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/progress.py)

## 5.3 核心实现要求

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

具体要求：

- 启动时校验 Redis progress backend 可用
- 生产环境若不可用，worker / API 应 refuse startup 或显式 degrade with alarm，不允许 silently fallback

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

## 5.4 Phase 1 验收标准

- case run 创建后，**不会出现**“DB 为 queued，但 Redis 无 job”状态
- enqueue 失败时：
  - `status = failed`
  - `error_text` 非空
  - `trace_json` 非空
- case run 在 worker 中 push 的进度事件，API 进程 SSE 能收到
- 生产环境不允许 progress backend silently fallback 到 memory
- 不再使用 API 进程内后台线程执行正式 case run

---

## 6. Phase 2：`/skill-runs` 成为唯一正式 create / detail 命名空间

## 6.1 目标

让“统一 skill run 心智”在产品层闭环，而不只停留在 create API。

## 6.2 范围

涉及文件：

- [frontend/src/components/skill-run/UnifiedSkillRunPage.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/components/skill-run/UnifiedSkillRunPage.tsx)
- [frontend/src/app/skills/[skillId]/run/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/skills/[skillId]/run/page.tsx)
- [frontend/src/app/(reviewer)/reviews/new/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/(reviewer)/reviews/new/page.tsx)
- 新增 `/skill-runs/[runId]` 前端页面

## 6.3 核心实现要求

### P2-A. 所有正式运行入口都跳 `/skills/[skillId]/run`

包含：

- 我的技能
- 技能市场
- chart studio
- skill studio
- 任何“运行”按钮

### P2-B. 新增 `/skill-runs/[runId]`

要求：

- general / case 都可通过该 URL 打开运行详情
- case 可以先 thin-wrap 现有 review detail
- general 可以复用现有 general run detail

### P2-C. `/reviews/{runId}` 只保留兼容重定向

不要继续让新 UI 跳 review-centric URL。

### P2-D. `POST /api/v1/reviews` 退场

明确行为：

- 返回 `410 Gone`
- 带 `Deprecation` / `Link` header

## 6.4 Phase 2 验收标准

- 新创建 run 的打开详情路径统一是 `/skill-runs/[runId]`
- 前端不存在新的 `/reviews/new` 正式入口
- 新前端页面不再主动跳 `/reviews/{runId}`

---

## 7. Phase 3：去掉 legacy `review_types` 创建语义

## 7.1 目标

让 skill 成为唯一正式运行对象。

## 7.2 核心实现要求

- 正式 create path 必须以 `skill_id` 发起
- `review_types` 仅保留为 skill 元数据，不再作为用户级正式创建参数
- `CreateReviewRequest` 不再作为正式开放模型继续演化

## 7.3 Phase 3 验收标准

- 新增运行功能时，不再出现 review_type-only create API
- skill_id 是唯一正式起点

---

## 8. Phase 4：病历类 skill 新规范收口

## 8.1 新规范

病历类 skill 必须满足：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`
- 完整 `run-config-v2`
- 完整 authoring / runtime bundle

## 8.2 明确不再承担的兼容项

- 旧 skill authoring 缺口自动修补
- review_type-only 时代的历史容错
- 旧 chart skill 的长期双栈兼容

## 8.3 Phase 4 验收标准

- 新建病历类 skill 全部满足新规范
- 历史病历类 skill 可直接重写，不再被平台默认兼容

---

## 9. Phase 5（可选，但建议写入）：查询层去 review 化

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

## 10. retry / cancel / ACL / 审计要求

这次不能只统一 create。

## 10.1 retry / cancel

要求：

- retry / cancel 也要逐步收敛进 `/skill-runs` 命名空间
- 不允许 create 统一、retry 还停留在 review-only 心智

## 10.2 ACL / 关键字段保持一致

新的正式创建路径必须 1:1 保留：

- `visibility_scope`
- `owner_user_id`
- `approval_status`
- `department_id`
- `trace_json`
- `trace_version`

## 10.3 审计

要求：

- 新链路不丢失现有 audit / trace 能力
- case run 从 `/skill-runs` 进入后，审计字段仍完整可追

---

## 11. 测试与回滚

## 11.1 Feature Flag

Phase 1 必须带一个短期 feature flag，例如：

- `CASE_SKILL_RUN_USE_DURABLE_QUEUE`

策略：

- 默认开启
- 出现生产异常时可快速切回
- 观察窗口结束后删除

## 11.2 测试清单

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

## 11.3 回滚策略

如果 Phase 1 上线后异常：

- 通过 feature flag 立即切回旧执行方式
- 保留新的 DB 字段，但暂停使用 durable queue create path
- 所有本次 release 期间进入 `enqueueing` 超时的 run 批量标 failed

---

## 12. 最终验收标准

### A. 入口统一

- 正式 create API 只有 `/api/v1/skill-runs`
- 正式创建页面只有 `/skills/[skillId]/run`
- 正式详情页面统一到 `/skill-runs/[runId]`

### B. durable queue 统一

- general / case 都使用 durable queue
- case 不再依赖 API 进程内线程
- `queued` 只表示已成功入 queue

### C. 跨进程 progress 统一

- case worker 推送的事件，API 进程 SSE 能实时看到
- 生产环境不允许 progress silently fallback 到 memory

### D. 技能驱动统一

- 正式创建运行必须从 `skill_id` 出发
- 不再继续扩展 `review_types` 直创语义

### E. 历史债务有收口

- stranded queued 有一次性清理
- 有后台 reaper
- 历史病历类 skill 可以重写，不背长期兼容债务

---

## 13. 给 Claude 的重点评审问题

请重点看这 6 点：

1. `enqueueing -> queued/failed` 是否是当前仓库里最稳的落地方式
2. Phase 1 是否还遗漏了 case enqueue 语义的关键竞态
3. 强制 RedisProgressBackend 是否应该更早上升为平台级约束
4. `/skill-runs/[runId]` 在 Phase 2 提前落地是否足够解决“统一心智”问题
5. `POST /api/v1/reviews` 直接 410 是否会伤到内部迁移路径
6. Phase 5 应该选“承认 review_runs 长期存在”还是“补一个轻量 skill_runs facade”

---

## 最终建议

**建议推进 v2。**

与 v1 相比，v2 的核心变化是：

- 不再把“切 case path 到 `create_review_async()`”当作充分条件
- 明确把 **durable enqueue 语义、跨进程 progress、run detail alias、stranded queued cleanup、feature flag/test plan** 都收进硬约束

这样这份方案才不是“假统一”，而是能真正收口的统一。 
