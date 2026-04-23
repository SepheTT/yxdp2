# Chat Skill Run Liveness & Termination Hardening

- **日期**：2026-04-23
- **状态**：待实施
- **分支**：`fix/chat-run-liveness`
- **Worktree**：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chat-run-liveness`

---

## 一、问题

chat 中执行 skill，以下场景前端会**永远显示"执行中"**，无法脱离：

| # | 场景 | 丢失了什么 |
|---|------|-----------|
| 1 | 用户点 Stop | SSE 断开，后端检测到 `request.is_disconnected()` 但**不写 DB、不发终态事件** |
| 2 | 工具超时（600s） | `format_tool_result({"error":"超时"})` + `format_finish` 发了，但**漏发** `run_progress(status="failed")` |
| 3 | executor 异常 | 异常被 catch 但没补发终态事件 |
| 4 | pinned skill 异常 | `format_finish("error")` 发了但没 run_progress 终态 |
| 5 | 后端进程硬崩（OOM / kill / uvicorn reload） | `try/finally` 都跑不到 |

根因：前端"执行中"的退出条件是"收到终态 run_progress 事件"，但后端不保证发。

---

## 二、方案分层

| 层 | 覆盖 | 必要性 |
|----|------|-------|
| **P0** 强制每条失败路径写终态 | 场景 1-4（soft failure） | 治 99% 业务错误 |
| **P1** 后端 heartbeat + 前端 45s 无心跳兜底 | 场景 5（硬崩） | `try/finally` 跑不到时的最后保险丝 |

**P0 和 P1 一起做，非冗余**。P0 覆盖不了硬崩（代码根本没机会跑），P1 覆盖不了业务错误时的"立刻知道"。

Heartbeat 参数：**15s 发 / 45s 超时**（3 倍缓冲，QC 类长任务不会误杀）。

---

## 三、具体改动

### 3.1 Backend

#### (a) DB schema
- `chat_skill_runs` 新增 `last_heartbeat_at TIMESTAMP`
- 迁移：`backend/app/core/database_pg.py` 的 `init_pg_tables()` + 存量 ALTER TABLE

#### (b) Heartbeat 后台任务
- run_skill 入口：启动 asyncio task
  ```python
  async def beat(run_id):
      while True:
          await update_last_heartbeat_at(run_id)
          await asyncio.sleep(15)
  beat_task = asyncio.create_task(beat(run_id))
  try:
      await actual_work()
  finally:
      beat_task.cancel()
  ```

#### (c) 终态事件幂等 + 补齐
- 四条失败分支都**强制**：
  1. `UPDATE chat_skill_runs SET status = 'failed'|'cancelled' WHERE run_id = ? AND status = 'running'`（`WHERE` 保证幂等）
  2. 追加一条 `general_run_events` 类型为 `run_progress`，`status = failed|cancelled`
  3. SSE 发同一事件
- 涉及 `backend/app/api/v1/chat.py`：
  - `:2156` 用户断开 → cancelled
  - `:2190` 工具超时 → failed
  - `:2210` executor 异常 → failed
  - `:1723` pinned skill 异常 → failed
- 最外层 `try/finally` 兜底：即使上面漏捕获，出口也发一次终态

#### (d) Cancel endpoint
- `POST /api/v1/chat/runs/{run_id}/cancel`
- 写终态 + 发 SSE 事件（复用 (c) 的工具函数）

#### (e) server_now
- `GET /api/v1/chat/sessions/{id}` 响应 body 带 `server_now`（ISO 8601）
- 避免前端依赖本地时钟

---

### 3.2 Frontend

#### (a) Stop 按钮接入 cancel
- `frontend/src/components/chat/ChatView.tsx:737` `onStop`：
  ```ts
  onStop={async () => {
    userStoppedRef.current = true;
    if (currentRunId) await cancelChatRun(currentRunId);  // 新增
    stop();
    setAttachedFiles([]);
  }}
  ```
- `lib/api.ts` 新增 `cancelChatRun(runId: string)`

#### (b) Stop 后事件折叠
- cancelled 后到来的 tool_call / tool_result 事件**不展示**（视觉上像真停了），底层工具继续跑完到终止——此为本次 Stop 语义，**不做 P3 worker 级打断**

#### (c) Heartbeat 超时判定
- polling 拿到 `last_heartbeat_at` + `server_now`
- 若 `server_now - last_heartbeat_at > 45s` 且 `status === 'running'`：
  - 本地标记 failed
  - UI 显示："后端无响应，可能已中断。请刷新或新建对话。"
- **不写回后端**——只是前端展示兜底

---

## 四、关键设计决定

### 4.1 终态幂等

多条路径可能同时写（如工具异常先写 failed，executor shutdown 也试图写）。必须在 UPDATE 里加 `WHERE status = 'running'`——第一个写入者赢，后续 no-op。

### 4.2 Stop 语义 = "标记 cancelled，工具跑完"

选择简单诚实路线：
- 不在本期引入 cancellation token 穿透
- Stop 后端只负责写终态，worker 里的工具调用继续跑到自然结束
- 前端折叠 cancelled 之后的事件，视觉上像真停了
- 资源上：一个 600s 超时的工具最坏多跑 600s，可接受

**真正打断 worker** 属于 P3 范围，本次不做。

### 4.3 Heartbeat 放 `chat_skill_runs.last_heartbeat_at` 列

- 不用事件表（避免 15s × 并发数 的事件表膨胀）
- 单列 UPDATE 成本可忽略
- 前端 polling 天然能读

### 4.4 server_now 防时钟漂移

前端跨时区 / 本地时钟不准都会误杀。接口返回 `server_now`，前端算差值，不用本地时钟。

### 4.5 hot reload 的行为

`uvicorn --reload` 期间 heartbeat 停，45s 后前端判定失败——**这是正确行为**，reload 后 worker 状态已丢，run 确实没救。

---

## 五、测试

### 单元测试
- 终态幂等：同时触发 stop + timeout，验证只写一条（第一个赢）
- Cancel endpoint：空 run_id / 已完成 run / 正在跑的 run 三种输入
- Heartbeat：验证 task 启动 + finally 里 cancel

### 集成测试
- 模拟 worker 硬崩（杀进程）→ 验证 45s 后前端脱离 executing
- 模拟工具超时 → 验证前端收到 failed 事件

### 手测
- Stop 按钮：点击后 DB 立即 cancelled + 前端立即脱离
- 工具超时：造一个必超时的工具 → 前端收到 failed
- pinned skill 异常：改 prompt 触发异常 → 前端收到 failed
- 硬崩：运行中 `pkill -9 -f uvicorn` → 45s 后前端显示"后端无响应"

---

## 六、非目标

- **不做** worker 级 cancellation token（P3）
- **不做** 活跃 run 注册表
- **不改** tool_call 600s 超时阈值
- **不改** 前端 polling 3s 周期

---

## 七、工作量

| 阶段 | 内容 | 时间 |
|------|------|------|
| Backend | schema + heartbeat + 终态幂等 + cancel endpoint + 测试 | ~1 天 |
| Frontend | Stop 接入 + 事件折叠 + heartbeat 超时 UI + 手测 | ~0.5 天 |
| **总计** | | **~1.5 天** |

---

## 八、风险与回退

### 风险
- heartbeat task 泄漏（finally 没 cancel）→ 孤儿连接耗尽连接池。**缓解**：用 `contextlib.asynccontextmanager` 包装；加单测验证 cancel。
- server_now 字段未兼容老客户端（前端升级前不识别）→ 空值安全降级（视作跳过超时判定）。
- 事件折叠漏掉合法事件（cancelled 后的正常 done 事件）→ 仅折叠 tool_call 类，done/error 允许穿透。

### 回退
涉及文件集中：
- `backend/app/api/v1/chat.py`
- `backend/app/core/database_pg.py`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/ChatInputArea.tsx`
- `frontend/src/lib/api.ts`

整个分支出问题可 `git revert` PR 恢复旧行为（卡住症状恢复但不引入新 bug）。

---

## 九、实施顺序（单人开发）

1. **DB migration**（10 min） — 加列
2. **heartbeat UPDATE + 后台 task**（1h） — 单独验证能写入
3. **终态幂等 UPDATE 工具函数**（1h） — 单元测试
4. **四条失败分支补终态**（2h） — 一条条改 + 测
5. **Cancel endpoint**（30 min） — 复用 (3)
6. **server_now 返回**（10 min）
7. **前端 cancelChatRun + Stop 接入**（30 min）
8. **前端 heartbeat 超时 UI**（1h）
9. **前端事件折叠**（30 min）
10. **手测三条路径**（30 min）
11. **集成测试**（1h）

每个小 commit 推，分支保留可回退粒度。
