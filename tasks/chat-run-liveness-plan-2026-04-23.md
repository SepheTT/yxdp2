# Chat Skill Run Liveness & Termination Hardening

- **日期**：2026-04-23（v5，已吸收四轮评审）
- **状态**：开工中
- **分支**：`fix/chat-run-liveness`
- **Worktree**：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chat-run-liveness`

> **修订说明**：
> - v2：v1 多处事实性错误（表名、失败路径缺失、terminal 状态集），按评审完整重写
> - v3：v2 的 `mark_run_terminal` 用错 helper（`execute` 返回 None 导致 changed 永远为 False），另外 4 处语义盲区（职责边界、`run_id_override` 作用域、finally 兜底机制、前端行号），按第二轮评审逐条吸收
> - v4：v3 里 disconnect 路径的标记语义矛盾（想标 cancelled 但 finally 硬编 failed），示例代码用位置参数与现有代码风格不一致，seq 竞态未说明，按第三轮评审一次性修掉
> - v5：v4 重构 `generate()` 引入两处新问题——外层 finally 里 yield `format_finish` 与场景内层的 yield 会双发，前端示例引用的 `currentRunId` state 不存在，按第四轮评审修掉

---

## 一、问题

chat 中执行 skill，以下场景前端会**永远显示"执行中"**，无法脱离：

| # | 场景 | 丢失了什么（详细） |
|---|------|-----------------|
| 1 | 用户点 Stop | 前端 `stop()` 仅断 fetch；后端 `chat.py:2186-2188` 检测到 disconnect 后**直接 `return`**，既不发 `format_finish`，也不改 `general_runs.status`，也不发 `run_progress` 终态事件 |
| 2 | 工具超时（600s） | `chat.py:2190-2194` 发 `format_tool_result({"error":"超时"})` 后**直接 `return`**，跳过 `:2286` 的 `format_finish`。useChat 的 streaming 态无法退出——**这是"永远执行中"的主因之一** |
| 3 | executor 异常 | `:2210-2217` 把异常 catch 成 tool_result，后续还能走到 finish，但**未写 DB status = failed**；刷新后 hydrate 看到的是 running |
| 4 | pinned skill 异常 | `:1723-1728` 发 `format_finish("error")` 但**漏发 `run_progress` 终态事件**，且未写 DB status |
| 5 | 后端进程硬崩（OOM / kill / uvicorn reload） | `try/finally` 跑不到，终态事件永不产生 |

**真实表结构**（`database_pg.py:757` 起）：
- `general_runs` — 承载 run 状态，`status` 列取值 `queued/running/success/failed/...`，已有 `cancel_requested_at` 列
- `general_run_events` — 事件流
- `chat_skill_runs` **不存在**（v1 文档错误）

**现有 terminal 判定点**（全部要扩展到 `cancelled`）：
- 后端 `chat.py:359` `_build_session_run_progress_by_tool_call`：`if entry["status"] in {"success", "failed"}`
- 前端 `lib/run-progress.ts:28` 起（`isTerminalRunProgressState` 定义），关键字面量在 `:36`：`["done", "error", "success", "failed"]`
- 前端 `lib/api.ts:2047` — 已识别 `cancelled`（部分覆盖，但 terminal 主逻辑不识别）

**现有 status 管理者**（`general_task_service._run_task`）：
- `database_pg` / 该 service 在 skill run 生命周期各点已经写 `general_runs.status`：
  - `:3128` 入口 → `'running'`
  - `:3283` 完成 → `'success'` 或 `'failed'`
  - `:3342` 异常 → `'failed'`
- **含义**：对于 chat.py 里 `tc["name"] == "run_skill"` 的工具调用，**底层 run 的 status 是 service 层自己管的**，chat.py 不该重复写，否则就是职责越权 + 双写（幂等 UPDATE 能防数据损坏，但会造成事件表多一条冗余终态 event）。
- 我们在 chat.py 里只有两件事要做：
  1. **用户 Stop / 非 run_skill 工具异常**：这些场景 service 层没机会跑到 → chat.py 负责写终态
  2. **所有失败路径**：补 SSE 侧的 `format_finish` + terminal `run_progress`（让活跃连接立刻看到终态）

---

## 二、方案分层

| 层 | 覆盖 | 必要性 |
|----|------|-------|
| **P0** 强制每条失败路径写 DB 终态 + 发 SSE finish + 发 run_progress 终态事件 | 场景 1-4（soft failure） | 治 99% 业务错误 |
| **P1** `general_runs.last_heartbeat_at` + 前端 45s 无心跳兜底 | 场景 5（硬崩） | `try/finally` 跑不到时的最后保险丝 |

P0 和 P1 **一起做，非冗余**。P0 覆盖不了硬崩（代码根本没机会跑），P1 覆盖不了业务错误时的"立刻知道"。

Heartbeat 参数：**15s 发 / 45s 超时**。

---

## 三、具体改动

### 3.1 Backend

#### (a) DB schema

`general_runs` 新增一列：

```sql
ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS last_heartbeat_at TIMESTAMPTZ;
```

落在 `database_pg.py` 的 `general_runs` Table 定义 + `init_pg_tables()` 的 ALTER 区块（line 1347 起已有同风格 ALTER 列表）。

#### (b) Heartbeat 后台任务（asynccontextmanager 形式）

```python
from contextlib import asynccontextmanager
from contextlib import suppress

@asynccontextmanager
async def run_heartbeat(run_id: str, interval_s: float = 15.0):
    """Heartbeat writer. Cancels cleanly on context exit; DB UPDATE runs in
    a worker thread to avoid blocking the event loop."""
    async def _beat():
        while True:
            try:
                await asyncio.to_thread(_update_heartbeat_sync, run_id)
            except Exception:
                logger.debug("heartbeat write failed for run_id=%s", run_id)
            await asyncio.sleep(interval_s)

    task = asyncio.create_task(_beat())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


def _update_heartbeat_sync(run_id: str) -> None:
    with get_conn() as conn:
        execute(
            conn,
            "UPDATE general_runs SET last_heartbeat_at = NOW() "
            "WHERE run_id = %s AND status = 'running'",
            (run_id,),
        )
```

run_skill 入口包一层 `async with run_heartbeat(run_id):`。

关键点：
- `asyncio.to_thread` 避免同步 DB 调用阻塞 event loop
- `suppress(CancelledError)` + `await task` 保证 task 清爽退出，不刷警告
- `WHERE status = 'running'` 保证 heartbeat 不会覆盖已经终态的 run

#### (c) 终态处理——**拆成 DB 层 + SSE 层两件事**

**(c1) DB 状态流转（幂等，所有失败路径必须）**

公共工具函数（**注意：`execute()` 返回 None，不返回 row**，必须用 `fetch_one`）：

```python
from app.core.database import fetch_one

def mark_run_terminal(
    run_id: str,
    status: Literal["failed", "cancelled", "success"],
    error_text: str | None = None,
) -> bool:
    """幂等标记 run 终态。首个写入者赢，后续 no-op。返回是否本次真的改了。"""
    with get_conn() as conn:
        row = fetch_one(
            conn,
            """
            UPDATE general_runs
            SET status = %s,
                error_text = COALESCE(%s, error_text),
                ended_at = COALESCE(ended_at, to_char(NOW(), 'YYYY-MM-DD"T"HH24:MI:SSZ'))
            WHERE run_id = %s AND status = 'running'
            RETURNING run_id
            """,
            (status, error_text, run_id),
        )
        changed = row is not None
    if changed:
        _append_run_progress_terminal_event(run_id, status, error_text)
    return changed
```

`_append_run_progress_terminal_event` 往 `general_run_events` 追加一条 `event_type = 'run_progress'`、`status = failed|cancelled|success` 的事件。这是**刷新场景**下前端能看到终态的唯一来源。

**顺序约束**：先 UPDATE 赢（`WHERE status = 'running'` 保证只有一个赢家）再 INSERT event。由于幂等 `UPDATE` 已经卡住了并发，只有"赢家"分支才走到 INSERT，`seq` 按普通 MAX+1 计算即可，不会有 event 竞态。

**(c2) SSE 层（仅当连接还活着时有意义）**

SSE 发送**不**幂等、**不**依赖 DB 写成功——两者并行。每条失败分支：

```python
if timed_out:
    if tc["name"] == "run_skill" and run_id_override:
        mark_run_terminal(run_id_override, "failed", error_text="工具执行超时")
        active_run_ids.discard(run_id_override)
    yield format_tool_result(tc["id"], timeout_result)
    yield format_finish(finish_reason="error")  # ← 关键：v1 漏了这行；用 kwarg 与现有代码风格一致
    return
```

**调用 `mark_run_terminal` 的前置条件**：`tc["name"] == "run_skill" and run_id_override`。非 run_skill 工具（如 `read_uploaded_file`）的异常不走这条路径——那些工具没有独立的 `general_runs` 记录。

**涉及落点**（分两类）：

| 路径 | SSE 补发 | DB 写终态？ |
|------|---------|------------|
| `chat.py:2186-2188`（client_disconnected） | 连接已断，不补 SSE | **是**（标 `cancelled` + `active_run_ids.discard(run_id_override)`，**防止被外层 finally 的 `failed` 兜底覆盖语义**） |
| `chat.py:2190-2194`（timed_out） | 补 `format_finish("error")` | **是**（service 层只有等工具真的返回才写 status；超时没机会等到）|
| `chat.py:2210-2217`（executor 异常 catch） | 现有 finish 会走到 `:2286`（可保持） | **否**——service 层 `_run_task` 异常路径自己会写 `:3342`。chat.py 这里**只补 SSE terminal 事件**，不写 DB |
| `chat.py:1723-1728`（pinned skill 异常） | 有 `format_finish("error")`，补 `format_run_progress` terminal | **否**（同上，service 层负责） |
| `chat.py:2249-2286` 外层 finally | 不动 | **兜底**——见下方 `active_run_ids` 机制 |

**外层 finally 的 `active_run_ids` 机制**（评审 C 点）：

`run_id_override` 是 for 循环内变量，外层 finally 作用域拿不到。且理论上一个 SSE 流可能连续多次 run_skill。改为在 `generate()` 函数级维护：

```python
async def generate():
    active_run_ids: set[str] = set()      # 循环外、finally 能看到
    client_disconnected = False
    try:
        # ... 主循环 ...
        for tc in tool_calls:
            if tc["name"] == "run_skill":
                run_id_override = ...
                active_run_ids.add(run_id_override)

                try:
                    # ... 执行 ...

                    # —— 场景 1: 用户断开（Stop） ——
                    if await request.is_disconnected():
                        client_disconnected = True
                        tool_future.cancel()
                        if tc["name"] == "run_skill" and run_id_override:
                            mark_run_terminal(
                                run_id_override,
                                "cancelled",
                                error_text="client disconnected",
                            )
                            active_run_ids.discard(run_id_override)  # 防止外层 finally 重新标成 failed
                        break  # 进入 `if client_disconnected: return`

                    # —— 场景 2: 工具超时 ——
                    if timed_out:
                        if tc["name"] == "run_skill" and run_id_override:
                            mark_run_terminal(
                                run_id_override,
                                "failed",
                                error_text="工具执行超时",
                            )
                            active_run_ids.discard(run_id_override)
                        yield format_tool_result(tc["id"], timeout_result)
                        yield format_finish(finish_reason="error")
                        return

                    # ... 正常 / executor 异常：service 层管 status，此处不写 DB ...
                finally:
                    # 正常流程：服务层已写 status，从 active 集合移除避免兜底重复兜
                    active_run_ids.discard(run_id_override)
        # ...
        # 正常路径出口 yield finish —— 维持在现有 :2286 位置
        yield format_finish(finish_reason="error" if stream_error else "stop")
    finally:
        # 外层 finally 只做 DB 兜底，**不 yield SSE**——避免与内层 finish 双发
        # 双发会导致：useChat 消费一次后进入 finished 态，第二次 yield 在连接已断时
        # 抛 anyio.ClosedResourceError 被 finally 吞掉，掩盖原始异常
        for run_id in list(active_run_ids):
            try:
                mark_run_terminal(run_id, "failed", error_text="stream abandoned")
            except Exception:
                logger.debug("finally mark failed for %s", run_id)
```

**关键约束**：
- `client_disconnected` 分支**显式**标 `cancelled` + `discard`，语义点就地解决，不往外层推
- 外层 finally **只做 DB 兜底，不 yield SSE**——SSE finish 的职责由各路径内层负责：
  - 场景 1（disconnect）：连接已断，不发 finish
  - 场景 2（timeout）：内层 `yield format_finish(finish_reason="error") + return`
  - 正常 / executor 异常：走到 try 末尾的 `yield format_finish(...)`（现有 `:2286`）
- `format_finish` 全部用 `finish_reason=` kwarg，与现有 `chat.py:1491 / 1505 / 1721 / 1728 / 2286` 风格一致

**幂等语义保证**：即使 service 层已经在 `_run_task` 出口标了 success/failed，外层 finally 的 `mark_run_terminal` 因为 `WHERE status = 'running'` 会 no-op，不会误覆盖。

#### (d) Cancel endpoint

```python
@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str, ...):
    with get_conn() as conn:
        execute(
            conn,
            "UPDATE general_runs SET cancel_requested_at = NOW() WHERE run_id = %s AND status = 'running'",
            (run_id,),
        )
    mark_run_terminal(run_id, "cancelled", error_text="user_stop")
    return {"ok": True, "run_id": run_id}
```

复用现有 `cancel_requested_at` 列记录请求时间戳。**不打断 worker**——工具继续跑到自然结束（P3 范围）。

#### (e) server_now

`GET /api/v1/chat/sessions/{id}` 响应 body 顶层加：

```python
response["server_now"] = datetime.now(timezone.utc).isoformat()
```

前端用它算心跳差值，避免本地时钟漂移。

#### (f) **扩展 terminal 状态集**

`chat.py:359` 的判定改为：

```python
if entry["status"] in {"success", "failed", "cancelled"}:
    ...
```

否则 cancelled 状态的 run 被当成 non-terminal，永远"最新活跃" → 方案失效。

---

### 3.2 Frontend

#### (a) Stop 按钮接入 cancel

**`currentRunId` 来源**：实测 `ChatView.tsx` 没有函数组件级的"当前活跃 run_id" state（`:312` 只有 useEffect 回调内的局部变量）。新增派生值：

```ts
// 从 runProgressByToolCall 派生：找状态为 running 的最新 entry 的 runId
const currentRunId = useMemo(() => {
  const running = Object.values(runProgressByToolCall).find(
    (rp) => rp.status === "running"
  );
  return running?.runId ?? null;
}, [runProgressByToolCall]);
```

`ChatView.tsx:737-742`：

```ts
onStop={async () => {
  userStoppedRef.current = true;
  if (currentRunId) {
    try { await cancelChatRun(currentRunId); } catch (_) { /* 接受失败，下面的 stop() 仍会断流 */ }
  }
  stop();
  setAttachedFiles([]);
}}
```

`lib/api.ts` 新增：

```ts
export async function cancelChatRun(runId: string): Promise<void> {
  await apiFetch(`/chat/runs/${runId}/cancel`, { method: "POST" });
}
```

#### (b) 扩展 terminal 状态集

`lib/run-progress.ts:36`：

```ts
return ["done", "error", "success", "failed", "cancelled"].includes(status);
```

验证 `lib/run-progress.test.ts` 的终态相关用例，补一个 `cancelled` 是 terminal 的断言。

#### (c) Heartbeat 超时判定

`ChatView.tsx` polling 循环内：

```ts
const lastHb = runProgress?.last_heartbeat_at;  // 来自 session fetch
const serverNow = sessionData?.server_now;
if (lastHb && serverNow && runProgress?.status === "running") {
  const age = (new Date(serverNow).getTime() - new Date(lastHb).getTime()) / 1000;
  if (age > 45) {
    // 本地标记为 stuck，UI 渲染"后端无响应，可能已中断"，并附"刷新"按钮
    setStuckRunIds(prev => new Set(prev).add(runProgress.runId));
  }
}
```

**不**写回后端，只是前端兜底展示。

#### (d) Stop 后事件的**持久化态**处理

v1 的"内存态折叠"不够——刷新后 hydrate 从 DB 读回，cancelled 之后到达的 tool_result 还是会作为历史消息出现。

**选方案 B（诚实展示 + 标签）**：

- tool_result 持久化照旧（worker 写 DB 不拦截——因为底层工具可能真的完成了，有用数据）
- 前端 hydrate 时，若 `general_runs.status === "cancelled"`：
  - 该 run 对应的所有 tool_call / tool_result 渲染时加一个灰色标签"已取消后返回"
  - 不折叠，用户能看到全貌但知道这是 Stop 之后的"残响"
- 方案 A（在持久化层按 status 拦截）有副作用：真想看数据也看不到，排查困难——放弃

---

## 四、关键设计决定

### 4.1 终态幂等 = 第一个写入者赢

多条路径可能同时写（如 executor 异常 + 外层 finally 兜底）。SQL `WHERE status = 'running'` + `RETURNING run_id` 保证：第一个改成 terminal 的赢，后续 no-op，事件表也只追加一条终态 event。

### 4.2 DB 层 vs SSE 层严格分开 + 职责边界

v1 把两者混成"发终态"，评审指出得对。实际：

| 层 | 何时必须 | 何时可省 |
|----|---------|---------|
| DB 状态（+ run_progress event 入库） | **永远必须**——保证刷新/断流后也能拿到终态 | 无可省场景 |
| SSE `format_finish` | 连接仍活时 | 连接已断时发了也没人接 |
| SSE `format_run_progress` terminal | 连接仍活时（加快前端反应） | 连接已断时省略 |

**优先保 DB 层**。SSE 只是锦上添花。

**职责边界**（`chat.py` 写 status 的**唯一**两种场景）：

1. **用户 Stop（`client_disconnected`）** —— service 层工具继续跑，但业务语义上用户已放弃 → chat.py 标 `cancelled`
2. **工具超时（`timed_out`）** —— chat.py 提前放弃等 future，service 层的 `_run_task` 自己什么时候返回不一定 → chat.py 主动标 `failed`（service 那边的 UPDATE 会被幂等 WHERE 挡掉）
3. **外层 finally 兜底** —— chat.py 异常导致没正常走到上面两条分支时的保险丝

**其他所有情况**（executor 异常、pinned skill 异常、正常完成）—— service 层负责写 status，chat.py **不碰 DB**，只补 SSE 层的 `format_finish` + 可选的 terminal `run_progress` event。

### 4.3 Stop 语义 = 标记 cancelled，工具跑完，UI 标"残响"

- 不做 cancellation token 穿透（P3）
- Stop 后到来的 tool_result 持久化照旧；前端 UI 渲染时加灰色"已取消后返回"标签
- 刷新后从 DB 重建，标签来自 `general_runs.status === "cancelled"` 的判定

### 4.4 Heartbeat 架构细节

- 列加在 `general_runs.last_heartbeat_at`
- 心跳 task 用 `@asynccontextmanager` + `asyncio.to_thread` 写 DB + `suppress(CancelledError)`
- `WHERE status = 'running'` 保证 race-safe（run 已终态时 heartbeat 不会"复活"它）

### 4.5 server_now 防时钟漂移

前端只依赖 server_now，永远不用 `Date.now()` 做差值计算。

### 4.6 cancelled 要进 terminal 状态集

**涉及两个判定点**：
- 后端 `chat.py:359`（`in {"success", "failed"}`）
- 前端 `lib/run-progress.ts:28` 起（函数定义），字面量在 `:36`（`["done", "error", "success", "failed"]`）—— 实施时按实际文件行号为准

少改一处方案就失效。加到 §5 测试里必须各有一条覆盖。

### 4.7 hot reload 的行为

`uvicorn --reload` 期间 heartbeat 停，45s 后前端判定失败——**正确行为**，reload 后 worker 状态已丢，run 确实没救。

---

## 五、测试

### 单元测试（backend）

- `mark_run_terminal` 幂等：并发调两次，只第一个改 DB、只追加一条 event
- `mark_run_terminal` + 已 terminal 的 run：no-op，返回 `False`
- `run_heartbeat` context：正常退出 + 异常退出都能 cancel task、无 warning
- Cancel endpoint：空 run_id / 已完成 run / 正在跑的 run 三种输入，状态流转符合预期
- `_build_session_run_progress_by_tool_call`：**cancelled 状态的 run 返回为 terminal entry**（v1 漏测）

### 单元测试（frontend）

- `isTerminalRunProgressState` 识别 `cancelled`（新增断言）
- `pickLatestActiveRunProgress` 忽略 cancelled 条目

### 集成测试

- 模拟 worker 硬崩（kill -9）→ 验证 45s 后前端脱离 executing
- 模拟工具超时 → DB status=failed + 前端收到 finish

### 手测（必跑）

| 场景 | 预期 |
|------|------|
| 点 Stop | DB 即时 cancelled + 前端退出"执行中"；Stop 后到来的 tool_result 带"已取消后返回"标签 |
| Stop → **刷新页面** | hydrate 后仍展示 cancelled 终态 + 残响标签，不变回"执行中" |
| Stop → **立刻发新消息启 Run B** | 新 run_id 独立；Run A 的 cancelled 状态不被 Run B 的事件覆盖；两者心跳列互不干扰 |
| 工具超时（造一个必超时的工具） | 前端收到 finish + failed 状态；刷新仍 failed |
| pinned skill 异常（改 prompt 触发） | 前端收到 failed |
| 硬崩：`pkill -9 -f uvicorn` 在 run 中 | 45s 后前端显示"后端无响应，可能已中断" |
| 普通正常跑完 | 行为无变化（回归） |

---

## 六、非目标

- **不做** worker 级 cancellation token（P3）
- **不做** 活跃 run 注册表（`active_run_ids` 是 `generate()` 局部集合，不是全局注册表）
- **不改** tool_call 600s 超时阈值
- **不改** 前端 polling 3s 周期
- **不在**持久化层拦截 Stop 后的 tool_result（仅前端加标签）
- **不处理** nested runs（`general_runs.parent_run_id` 链）：`mark_run_terminal` 只标顶层 run，不级联 child。短期内 chat 里 run_skill 工具均为单层调用，后续若引入 nested 执行，再补级联逻辑

---

## 七、工作量（修订版）

| 阶段 | 内容 | 时间 |
|------|------|------|
| Schema & 迁移 | 加列 + `init_pg_tables` ALTER + 验证现有 runs 迁移 | ~0.5h |
| Heartbeat 工具函数 + 单测 | asynccontextmanager + `_update_heartbeat_sync` + 测试 | ~1h |
| `mark_run_terminal` + 单测 | 幂等 UPDATE + event 追加 + 幂等测试 | ~1h |
| 终态集扩展（前后端 terminal set 加 cancelled） | 2 处代码 + 测试 | ~0.5h |
| 四条失败路径补终态 | chat.py 四处修改 + 最外层 finally 兜底 | ~2h |
| Cancel endpoint | 新路由 + 权限校验 | ~0.5h |
| server_now 返回 | session 响应 envelope 增字段 | ~15min |
| 前端 `cancelChatRun` + Stop 接入 | api.ts + ChatView | ~30min |
| 前端 heartbeat 超时 UI | 计算 + 展示 + 刷新按钮 | ~1h |
| 前端"已取消后返回"标签 | hydrate 时按 status 判定 + 视觉样式 | ~1h |
| 手测三条失败 + Stop 刷新 + Stop Retry 串台 | 逐条走一遍 | ~1h |
| **总计** | | **~9-10h，一个整天** |

v1 说 1.5 天偏乐观但量级一致；真正的坑不在代码行数，而在"所有 terminal 判定点扫齐 + 测全"。

---

## 八、风险与回退

### 风险

| 风险 | 缓解 |
|------|------|
| heartbeat task 泄漏 | asynccontextmanager + `await task` + `suppress(CancelledError)`；加单测验证 cancel |
| `asyncio.to_thread` 线程池耗尽（大量并发 run） | 默认线程池足够小并发；如果上生产监控发现压力，再改 `asyncpg` 真异步 |
| server_now 字段老客户端不识别 | 后端可空返回，前端空值时跳过超时判定（安全降级） |
| "已取消后返回"标签用户不理解 | tooltip 解释 + 文档说明 |
| Stop → Retry 的 run_id 串台 | `active_run_ids` 按 run_id 定位，互不干扰；必测 |
| 现有 `cancel_requested_at` 有遗留数据 | 查一下现有数据是否有 stale 值；若有，不影响 UPDATE 语义（我们只关心 status） |
| **与 `_run_task` 状态写入冲突** | 已在 §4.2 职责边界明确：chat.py 只写两类（Stop / 工具超时 / 兜底）；其他场景信任 service 层；幂等 WHERE 挡住了冗余写 |
| **实施前校验点** | 真正开工前再 grep 一遍 `UPDATE general_runs.*status` 确认 service 层覆盖面和 chat.py 分工对齐，避免漏洞 |

### 回退

改动集中在：
- `backend/app/api/v1/chat.py`
- `backend/app/core/database_pg.py`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/run-progress.ts`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/RunProgress.tsx`（或 hydrate 处）

整个分支 revert PR 恢复旧行为。新增列（`last_heartbeat_at`）保留不用无副作用。

---

## 九、实施顺序

按依赖顺序，每步小 commit：

1. **Schema 加列**（15 min）—— 独立、无代码依赖
2. **`mark_run_terminal` 工具函数 + 单测**（1h）—— 后续所有 terminal 写都复用
3. **terminal 状态集扩展**（前后端 2 处，30 min）—— 先把 `cancelled` 变成 terminal，避免后续改动期间出现中间态 bug
4. **`run_heartbeat` 工具函数 + 单测**（1h）—— 独立组件
5. **四条失败路径接入 `mark_run_terminal`**（2h）—— 逐条改逐条 commit，方便 bisect
6. **最外层 `try/finally` 兜底**（30 min）—— 保险丝
7. **Cancel endpoint**（30 min）—— 复用 `mark_run_terminal`
8. **server_now 响应字段**（15 min）
9. **run_skill 入口套 `run_heartbeat` context**（15 min）
10. **前端 `cancelChatRun` + Stop 接入**（30 min）
11. **前端 heartbeat 超时 UI**（1h）
12. **前端"已取消后返回"标签**（1h）
13. **手测清单逐条过**（1-2h）

---

## 十、与评审意见的对照

### 第一轮评审（v1 → v2）—— 7 条全吸收

| 评审点 | v2 处理 |
|-------|---------|
| 1. `chat_skill_runs` 不存在 | §1 / §3.1 全改为 `general_runs`；§1 明确列出真实表结构 |
| 2. 超时漏发 `format_finish` | §1 场景 2 描述修正；§3.1(c2) 明确每条失败路径都要补 `format_finish` |
| 3. Stop 后事件折叠不覆盖刷新 | §3.2(d) 改为"持久化 + 视觉标签"，刷新也有效 |
| 4. heartbeat 资源管理 | §3.1(b) 直接给出 asynccontextmanager 完整示例 + `asyncio.to_thread` + `suppress` |
| 5. `cancelled` 不在 terminal 集 | §1 列出两处判定点；§3.1(f) + §3.2(b) 明确修；§5 单测加断言 |
| 6. 缺 Stop→刷新 / Stop→Retry 测试 | §5 手测清单新增两条 |
| 7. 工作量 10min 太乐观 | §7 重新估算到 ~9-10h 一天 |

### 第二轮评审（v2 → v3）—— 🔴 阻塞 1 条 + 🟡 盲区 4 条全吸收（+ 第三轮 v3 → v4 小瑕疵清理）

| 评审点 | v3 处理 |
|-------|---------|
| 🔴 `row = execute(...)` 永远 None（破坏幂等判定） | §3.1(c1) 改用 `fetch_one`，`database.py:101` 确认有该 helper |
| 🟡 A. skill_run_router 异常路径已写 status，chat.py 不该双写 | §1 新增"现有 status 管理者"；§3.1(c2) 分类表明确 chat.py 只写两类场景；§4.2 职责边界明文规定 |
| 🟡 B. `run_id_override` 仅 run_skill 有 | §3.1(c2) 所有 `mark_run_terminal` 调用加前置条件 `if tc["name"] == "run_skill" and run_id_override` |
| 🟡 C. 外层 finally 拿不到 run_id | §3.1(c2) 新增 `active_run_ids: set[str]` 机制，在 `generate()` 函数级维护，finally 里遍历 |
| 🟡 D. 前端 `isTerminalRunProgressState` 实际在 `:28` | §1 改为"定义在 :28 起，字面量在 :36" |
| 额外：nested run 级联处理 | §6 非目标补一条，明确短期不级联 child run |

### 第三轮评审（v3 → v4）—— 1 处逻辑矛盾 + 4 处小瑕疵全吸收

| 评审点 | v4 处理 |
|-------|---------|
| 🟡 client_disconnected 应标 cancelled 但 finally 硬编 failed | §3.1(c2) 示例代码 disconnect 分支就地 `mark_run_terminal(..., "cancelled")` + `active_run_ids.discard(...)`，不走外层 finally |
| 位置参数 `format_finish("error")` 与现有 kwarg 风格不一致 | 全部改 `format_finish(finish_reason="error")` |
| §4.6 前端行号需明示"字面量" | §4.6 改为"定义在 :28 起，字面量在 :36" |
| `_append_run_progress_terminal_event` 的 seq 竞态风险 | §3.1(c1) 补"顺序约束"段，说明幂等 UPDATE 已消除竞态 |
| `run-progress.test.ts` 是否存在 | 验证已存在（2.9KB），§5 表述改为"验证 + 补断言" |

### 第四轮评审（v4 → v5）—— 2 处新引入问题 + 2 处小瑕疵

| 评审点 | v5 处理 |
|-------|---------|
| 🟡 外层 finally yield `format_finish` 与内层 yield 双发 | §3.1(c2) 外层 finally 改为**只做 DB 兜底**，SSE finish 由各路径内层负责；避免重复 yield 引起的 useChat 状态混乱 + `anyio.ClosedResourceError` 掩盖异常 |
| 🟡 前端 `currentRunId` state 不存在 | §3.2(a) 新增 useMemo 派生：从 `runProgressByToolCall` 找 `status === "running"` 的 entry 派生出 runId |
| Cancel endpoint 示例缺权限校验 | 开工时补 `user_id = Depends(get_user_id)` + 验证 session 所属权 |
| §3.2(b) 行号硬编 `:36` | 保留 §4.6 的"以实际文件为准"注释兜底 |
