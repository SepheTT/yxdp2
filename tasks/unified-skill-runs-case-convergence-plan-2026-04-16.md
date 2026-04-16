# `/skill-runs` 成为唯一正式入口的改造 Plan（2026-04-16）

## 结论先行

这次改造的目标不是把所有病历类 skill 强行改成 `general_flexible`，而是：

- **`/skill-runs` 成为唯一正式的创建运行入口**
- **case skill 不再回落到 API 进程内线程执行**
- **旧 `/reviews` 创建链路不再作为正式入口继续演进**
- **历史病历类 skill 不做兼容性负担，允许按新规范重写**

一句话说清楚：

> 我们要统一的是“正式入口 + 运行语义 + 队列机制”，不是为了表面统一而把病历质控错误塞进 general/deep-agent 引擎。

---

## 一、背景与当前问题

### 1.1 当前系统并不是真正统一

表面上：

- 前端已有统一运行页 `/skills/[skillId]/run`
- API 已有统一入口 `/api/v1/skill-runs`

但实际上：

- `general_flexible` skill 走 general engine
- `case` / `medical_strict` skill 会在 `/skill-runs` 内部被转成 `CreateReviewRequest`
- 然后继续走旧的 `review_runs` / `ReviewWorkflow` 流水线

也就是说：

> 现在的 `/skill-runs` 更像“统一门面”，不是“统一执行模型”。

### 1.2 当前最严重的问题

目前 `case skill` 在 `/skill-runs` 下会调用：

- [backend/app/services/skill_run_router_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_run_router_service.py)
- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)

具体是 `create_review_with_progress()` 这条路径，它的执行方式是：

- 先写 `review_runs`
- 状态写成 `queued`
- 然后在 **API 进程内启动本地后台线程**

这不是 durable queue。

因此会出现典型问题：

- 数据库里 run 状态长期停在 `queued`
- Redis 里没有对应 job
- worker 也没有消费记录
- 页面长时间等待但不出结果

这已经不是“架构风格不统一”，而是影响正式可用性的执行可靠性问题。

### 1.3 本轮不接受的继续兼容项

因为平台尚未正式上线，本方案明确不再为以下内容承担兼容成本：

- 历史 case skill 的旧式 authoring 兼容
- 直接传 `review_types` 的旧创建语义
- `/reviews/new` 继续作为正式创建入口
- `create_review_with_progress()` 这类 API 进程内线程执行路径

---

## 二、关键判断

### 2.1 不建议把病历类 skill 全部改成 `general_flexible`

这是本方案的核心判断。

原因：

- 病历质控、病例点评、本质上仍然是 **clinical case runtime**
- 它们依赖：
  - 病例文件上传 / case 上下文
  - evidence-constrained review 结构
  - review report / audit / derived views
- 当前 chart/qc skill 的领域语义并不等于 deep-agent 通用任务

所以本方案不主张：

- 把 `chart_qc_case_review` 改造成普通 `general_flexible`
- 也不主张为了统一入口而放弃 case engine

### 2.2 真正要统一的是三件事

1. **唯一正式创建入口**
   - 所有 skill 创建运行都必须经由 `/skill-runs`

2. **统一的异步提交语义**
   - general 与 case 都必须是 durable queue
   - 不允许一个走 ARQ、一个走本地线程

3. **统一的前端心智**
   - 用户永远从 skill 视角发起运行
   - 不再需要理解 `/reviews` 与 `/skill-runs` 的历史分层

---

## 三、目标状态

### 3.1 产品层目标

- 唯一正式运行入口：
  - `POST /api/v1/skill-runs`
- 唯一正式运行页面：
  - `/skills/[skillId]/run`
- skill 启动方式统一：
  - 列表页、工作台、安装页、市场页、我的技能页，都跳统一运行页

### 3.2 执行层目标

`/skill-runs` 继续根据 runner scope 分流：

- `general` → general engine
- `case` → case engine

但是两者都必须满足：

- durable queue
- 明确 run 记录
- 明确状态机
- 明确 detail / events 查询

也就是说：

> 允许 runner 不同，但不允许“一个正式可排队、另一个偷偷起线程”。

### 3.3 状态机目标

所有 skill run 都遵守统一状态语义：

- `queued`
- `running`
- `success`
- `failed`
- `blocked`
- `cancelled`（若后续支持）

并且：

- `queued` 必须意味着“已经成功入 durable queue”
- 若未真正入队，则不能停留在 `queued`

---

## 四、明确废弃的旧路径

### 4.1 `/reviews` 创建路径不再是正式入口

保留范围：

- `/reviews/{runId}` 详情页
- 历史审计与只读查询

废弃范围：

- `/reviews/new`
- 任何要求调用方手动理解 `CreateReviewRequest` / `review_types` 的新创建路径

### 4.2 `create_review_with_progress()` 停止作为正式执行路径

当前问题：

- API 内线程
- 非 durable
- 容易 stranded queued run

目标：

- 不再被 `/skill-runs` case path 调用
- 仅短期保留给测试或迁移期内部工具
- 最终删除

### 4.3 不再支持“只给 review_types，不给 skill_id”的正式创建语义

正式创建入口必须是：

- 一个明确的 `skill_id`
- 由 skill 元数据决定 runner scope / runtime contract / validation

不再继续增强：

- 仅基于 `review_types` 的 legacy 创建语义

---

## 五、推荐架构

### 5.1 推荐形态：单一正式入口 + 双 runner 内核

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

关键点：

- 统一 **入口**
- 不强行统一 **引擎**
- 统一 **durable queue / run semantics**

### 5.2 为什么不直接做“单一 engine”

因为当前仓库里：

- general engine 与 case/review engine 的输入语义不同
- report、audit、derived views、case snapshot 等能力仍深度依赖 review pipeline
- 直接做单一 engine，会把本次工程量从“入口统一”升级成“平台底层重建”

因此本次方案选择：

- **先统一入口与运行机制**
- **不在本轮强做单一执行引擎**

---

## 六、改造范围

### 6.1 后端 API / 路由层

涉及文件：

- [backend/app/api/v1/skill_runs.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/api/v1/skill_runs.py)
- [backend/app/services/skill_run_router_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_run_router_service.py)
- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)

目标：

- `/skill-runs` 成为唯一正式 create path
- case path 不再调用 `create_review_with_progress()`
- 改为调用 durable queue 版本的 case run create API

### 6.2 后端 case 执行层

涉及文件：

- [backend/app/services/review_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/review_service.py)
- [backend/app/worker.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/worker.py)
- [backend/app/graph/workflow.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/graph/workflow.py)

目标：

- case run 一律走 ARQ enqueue
- 不再用 API 进程本地线程执行
- `queued` 状态只在成功入队后写入
- enqueue 失败必须写 failed / trace

### 6.3 前端入口层

涉及文件：

- [frontend/src/components/skill-run/UnifiedSkillRunPage.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/components/skill-run/UnifiedSkillRunPage.tsx)
- [frontend/src/app/(reviewer)/reviews/new/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/(reviewer)/reviews/new/page.tsx)
- 所有发起“运行”的 skill 列表 / 工作台页

目标：

- 所有运行入口都跳 `/skills/[skillId]/run`
- `/reviews/new` 降级为：
  - 跳转页
  - 或直接下线

### 6.4 skill authoring / 数据模型层

涉及文件：

- [backend/app/api/v1/chart_studio.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/api/v1/chart_studio.py)
- [backend/app/services/skill_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_service.py)
- [backend/app/services/skill_authoring_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_authoring_service.py)

目标：

- 历史病历类 skill 可以重写，不再优先做 legacy fallback
- chart / case skill 必须具备明确：
  - `skill_scope`
  - `execution_profile`
  - `runtime_adapter`
  - `launch contract`

---

## 七、分阶段实施

## Phase 1：把 case skill run 从本地线程改成 durable queue

### 目标

先解决最直接的执行可靠性问题。

### 具体改动

1. 在 `skill_run_router_service.create_skill_run()` 的 case path 中：
   - 停止调用 `create_review_with_progress()`
   - 改为调用 `create_review_async()`

2. 校正 `create_review_async()` 的提交语义：
   - run 记录只在 enqueue 成功后保持 `queued`
   - enqueue 失败时立即写 `failed`

3. 保持当前 detail / events 查询不变：
   - case 仍读 `review_runs`
   - general 仍读 `general_runs`

### 验收标准

- 从 `/skills/[skillId]/run` 提交 case skill 后：
  - Redis 中能看到对应 job
  - `review_runs.started_at` 最终会被 worker 写入
  - 不再出现“数据库 queued，但队列里根本没 job”

---

## Phase 2：`/skill-runs` 成为唯一正式 create API

### 目标

切断新的产品能力继续依赖旧 `/reviews` 创建链路。

### 具体改动

1. 标记 `/reviews/new` 为废弃
2. 前端所有 skill 运行入口改到 `/skills/[skillId]/run`
3. 文档、按钮文案、导航，不再引导用户用 `/reviews/new`
4. `/api/v1/reviews` 的 create path：
   - 改成 internal-only
   - 或显式返回废弃错误

### 验收标准

- 新增任何 skill 运行入口时，不再直接接 `/reviews`
- 产品层不存在“用户先选病例，再选 review_types”的正式入口

---

## Phase 3：删除 legacy review_types 创建语义

### 目标

让 skill 成为唯一的运行对象。

### 具体改动

1. `CreateReviewRequest` 不再作为正式开放模型继续扩展
2. 去掉“只给 review_types 也能创建”的正式能力
3. 所有 case run 都必须由 `skill_id` 驱动

### 验收标准

- 新 run 创建永远以 `skill_id` 为起点
- review_types 只作为 skill 内部元数据，不作为用户级创建参数

---

## Phase 4：病历类 skill 新规范收口

### 目标

既然历史 case skill 不做兼容负担，就明确新规范。

### 新规范

所有病历类 skill 必须：

- `execution_profile = medical_strict`
- `skill_scope = case`
- `runtime_adapter = clinical_case` 或 `clinical_event`
- 完整的 `run-config-v2`
- 完整的 authoring / runtime bundle

不再保证以下能力：

- 旧 skill 的不完整 authoring 自动修补
- review_type-only skill 的历史兼容行为

### 验收标准

- chart studio 新建出来的 skill 全部满足新规范
- 历史病历类 skill 不满足规范时，允许直接重建

---

## 八、建议保留但降级的旧对象

### 8.1 `review_runs`

短期：

- 保留，作为 case runner 的底层 run store

中期：

- 仍可以保留内部表名
- 但对产品层隐藏“review”词汇

### 8.2 `/reviews/{runId}`

短期：

- 允许继续作为 case run 详情页

中期：

- 可以考虑做一个统一的 `/skill-runs/{runId}` detail alias
- 再决定是否彻底下线 `/reviews/{runId}`

---

## 九、风险与注意事项

### 9.1 “唯一正式入口”不等于“一步到位删光 review pipeline”

本方案不建议本轮做：

- 把 case engine 整体迁入 general engine
- 把 `review_runs` 立即改表
- 把病例详情页、审计页、报告页全部重写

否则项目范围会失控。

### 9.2 最大风险不是技术，而是半迁移继续存在

如果只做部分改造，最容易留下这种状态：

- UI 说统一了
- 实际有的走 `/skill-runs`
- 有的还在偷偷走 `/reviews`
- 有的走 ARQ
- 有的走本地线程

这会继续制造“假统一”。

所以本方案要求：

- 一旦开始改，就必须先把 **创建入口** 和 **异步提交语义** 收口干净

### 9.3 当前已知问题要纳入验收

当前已观测到的问题：

- case skill run 出现 `queued` 但未真正入队
- 历史 run 中存在旧逻辑写出的 `unsupported review_types: ['chart_qc_case_review']`

这两类都需要在回归阶段重新验证。

---

## 十、验收标准（可直接给 Claude 审）

### A. 入口统一

- 所有正式运行入口都指向 `/skills/[skillId]/run`
- `/skill-runs` 是唯一正式 create API
- `/reviews/new` 不再是正式入口

### B. 队列统一

- general 与 case 都使用 durable queue
- case 不再使用 API 进程内后台线程
- `queued` 状态仅在成功入队后出现

### C. 执行可观测

- 任意 case run 在 `review_runs` 中若为 `queued`，则 Redis 必须存在对应 job 或已进入 worker 处理态
- enqueue 失败必须有：
  - `failed` 状态
  - `error_text`
  - `trace_json`

### D. skill 驱动统一

- 正式创建运行必须以 `skill_id` 为起点
- 不再继续扩展 `review_types` 直创语义

### E. 不做历史兼容负担

- 历史病历类 skill 可以重写
- 不要求继续支持旧 authoring 缺口

---

## 十一、推荐实施顺序

1. **先做 Phase 1**
   - 把 case `/skill-runs` 改成真正的 durable queue
   - 先解决“queued 但没真正执行”

2. **再做 Phase 2**
   - 统一 UI 与正式创建入口

3. **再做 Phase 3 / 4**
   - 去掉 review_types 创建语义
   - 收口病历 skill 新规范

---

## 十二、给 Claude 的评审重点

建议 Claude 重点看这 5 个问题：

1. 本方案是否正确区分了“唯一正式入口”和“单一执行引擎”
2. 是否应该坚持 `medical_strict + case`，而不是把 chart/qc skill 改成 `general_flexible`
3. case path 从 `create_review_with_progress()` 切到 `create_review_async()` 是否足够，还是还需要更深的 run model 收口
4. `/reviews/new` 与 `review_types` 创建语义是否应该一步下线，还是需要灰度
5. 保留 `review_runs` 作为 case engine 内部表，是否会妨碍长期“统一 skill run 心智”

---

## 最终建议

**推荐通过。**

但建议把本次改造明确命名为：

> “统一正式入口 + 统一 durable queue 语义”

而不是：

> “把所有 skill 都改成一个 engine”

前者是当前仓库里可执行、可收口、能解决真实问题的方案；后者会把项目带入不必要的大重构。
