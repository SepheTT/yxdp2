# Plan: Chat Skill 执行断线恢复（v3）

## 范围定义

**Phase 1（本期）**：断线/刷新后，skill 原始输出（`tool_result`）可从 `chat_messages` 恢复。  
**Phase 2（后续）**：LLM 基于 skill 结果生成的总结文本可恢复。

本期只解决 **raw `tool_result` 恢复**，不解决 summary 恢复。

补充约束：
- 本期目标是恢复 **聊天历史**，不是恢复断线前那次流式会话本身
- timeout 提示属于**当次 SSE 会话的瞬时事件**，不是本期要持久化的 chat history 终态
- 本期验收以 `run_skill` 为主，但改动落在通用 chat tool 执行链路，其他 tool 也会受益

## 问题

用户在 Chat 中调用 skill 时，如果切换页面或刷新浏览器：
1. SSE 连接断开，generator 在 keepalive `yield` 时停止
2. Skill 在线程池中继续执行，结果最终写入 `general_runs`
3. 但 `tool_call` / `tool_result` 没有写入 `chat_messages`
4. 刷新后用户看不到 skill 的执行结果

**本期目标**：刷新后能看到 `tool_call + tool_result`，至少恢复 skill 的原始输出。

## 持久化状态模型

### Chat history 持久化状态

```text
tool_call 已落库（pending）
        │
        ▼
tool 在线程池执行中
        │
        ▼
executor wrapper 写入唯一一条 tool_result
        │
        ├─ success result
        └─ error result
```

### SSE 运行时事件

```text
等待 tool_future
   │
   ├─ 未超时：持续 keepalive
   └─ 超时：向当前前端发送 timeout SSE，然后结束本轮流式会话
            （不写 chat_messages，不继续本轮 LLM summary）
```

### 单写入规则

- 每个 `tool_call_id` 允许：
  - **1 条 `tool_call`**
  - **至多 1 条 `tool_result`**
- `tool_call` 的写入权在 `chat.py`，且发生在 executor 启动前
- `tool_result` 的唯一写入权在 executor wrapper
- generator **不再写 `tool_result` 到 DB**

这样就能避免：
- SSE 断开导致后续 `append_message()` 不执行
- timeout 先写一条“超时结果”，后台稍后又写一条“真实结果”的双写冲突

## 改动方案

### 1. DB：只对 `tool_result` 建唯一约束

不能对整列 `tool_call_id` 建唯一约束，否则正常的一对 `tool_call + tool_result` 会互相冲突。

正确做法是只约束 `message_type='tool_result'` 的记录：

```sql
CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_messages_tool_result_unique
  ON chat_messages (tool_call_id)
  WHERE tool_call_id IS NOT NULL AND message_type = 'tool_result';
```

语义：
- 同一个 `tool_call_id` 可以有 1 条 `tool_call`
- 同一个 `tool_call_id` 最多有 1 条 `tool_result`

### 2. chat_service.py：新增专用幂等写入 helper

**文件**：`backend/app/services/chat_service.py`

不要把现有 `append_message()` 直接改成通用 `if_not_exists`，而是新增一个语义明确的 helper，例如：

```python
append_tool_result_if_absent(...)
```

职责：
- 只负责写 `message_type='tool_result'`
- 仍然沿用当前的 session 行锁 + `seq` 分配逻辑
- 使用 `INSERT ... ON CONFLICT DO NOTHING` 命中上面的 partial unique index
- 只有真正插入成功时，才更新 `chat_sessions.message_count / last_message_at`
- 返回 `inserted: bool`，便于日志和排障

这样可以避免：
- 重复写入同一个 `tool_result`
- 冲突时 session 计数仍被错误累加

### 3. chat.py：在 executor 启动前先写 `tool_call`

**文件**：`backend/app/api/v1/chat.py`

当前问题的根源是 `tool_call` / `tool_result` 都晚于 SSE 才写库。应改成：

```python
# 1. executor 启动前，先持久化 tool_call
with get_conn() as conn:
    append_message(
        conn, session_id, "assistant", "",
        message_type="tool_call",
        tool_call_id=tc["id"],
        tool_name=tc["name"],
        tool_args_json=json.dumps(tc["args"], ensure_ascii=False),
    )

# 2. executor 改为走带持久化的 wrapper
tool_future = loop.run_in_executor(
    _TOOL_EXECUTOR_POOL,
    partial(
        _execute_tool_with_persistence,
        executor,
        tc["args"],
        tool_context,
        session_id=session_id,
        tool_call_id=tc["id"],
        tool_name=tc["name"],
    ),
)
```

这样即使刷新发生在执行中，DB 中也已经有可恢复的 pending `tool_call`。

### 4. Executor wrapper：唯一负责写 `tool_result`

**文件**：`backend/app/api/v1/chat.py`

```python
def _execute_tool_with_persistence(
    executor_fn, args, context,
    *, session_id, tool_call_id, tool_name,
):
    try:
        result = executor_fn(args, context=context)
    except Exception as exc:
        result = json.dumps({"error": str(exc)}, ensure_ascii=False)

    try:
        with get_conn() as conn:
            append_tool_result_if_absent(
                conn,
                session_id,
                "assistant",
                result,
                message_type="tool_result",
                tool_call_id=tool_call_id,
                tool_name=tool_name,
                tool_result_json=result,
            )
    except Exception:
        logger.exception("Failed to persist tool_result for %s", tool_call_id)

    return result
```

关键约束：
- success / error 都由 wrapper 统一落库
- DB 中的 `tool_result` 以 wrapper 的结果为准
- generator 只负责 SSE，不再参与 `tool_result` 持久化

### 5. Timeout：只发 SSE，并终止本轮后续 LLM continuation

**文件**：`backend/app/api/v1/chat.py`

当前代码里，timeout 后还会把 `"工具执行超时"` 当作 tool result 继续喂给 LLM，这会导致：
- 在线用户实时看到 timeout
- 同一轮又生成一段基于 timeout 的总结
- 后台稍后真实完成后，刷新历史又看到 success result

这会造成实时视图和历史视图分叉。

本期改为：

```python
if remaining <= 0:
    tool_future.cancel()
    timeout_result = json.dumps({"error": "工具执行超时"}, ensure_ascii=False)
    tool_timeout_count += 1

    # 只发给当前 SSE 客户端
    yield format_tool_result(tc["id"], timeout_result)

    # 不写 chat_messages
    # 不把 timeout_result 追加到 llm_messages
    # 直接结束本轮流式会话
    return
```

语义：
- timeout 是**当次请求的流式失败**
- 不是本期持久化到 chat history 的终态
- 如果后台任务随后真的完成，wrapper 仍会把**真实结果**写入 DB
- 如果后台任务始终不返回，history 中会保持 pending；这属于本期接受的范围边界，排障仍以 `general_runs` 为准

### 6. chat_message_adapter：孤儿 `tool_call` 渲染为 pending

**文件**：`backend/app/services/chat_message_adapter.py`

当前 trailing `tool_call` 会退化成普通文本，这与前端现有 `ToolInvocationCard` 的 pending 展示能力不匹配。

应改为：

```python
# 当遇到没有对应 tool_result 的 tool_call 时：
{
  "type": "tool-invocation",
  "toolInvocation": {
    "toolCallId": ...,
    "toolName": ...,
    "args": ...,
    "state": "call",
  }
}
```

前端已有逻辑会把 `state != "result"` 视为执行中，因此不需要新增前端协议。

### 7. 透传 `general_runs.run_id`，但不改 run_id 来源

**文件**：`backend/app/llm/chat_tools.py`

`run_skill_sync()` 已经返回了 `run_id`，这里不需要再设计新的 run_id 生成逻辑。

要改的是 `execute_run_skill()` 对返回结果的透传：

```python
response = {
    "skill_name": row["skill_name"],
    "output": output,
    "output_format": _detect_output_format(output),
    "runtime_mode": result.get("runtime_mode", "default"),
    "run_id": result.get("run_id"),
}
```

目的：
- 让 `tool_result_json` 自带 `run_id`
- 便于把 `chat_messages` 中的展示结果和 `general_runs` 审计记录关联起来
- 本期不依赖 `run_id` 做前端补偿，只用于排障和后续扩展

## 改动文件清单

| 文件 | 改动 |
|------|------|
| `backend/app/api/v1/chat.py` | `tool_call` 提前写 DB；新增 executor wrapper；timeout 后只发 SSE 并结束本轮 |
| `backend/app/services/chat_service.py` | 新增 `append_tool_result_if_absent` |
| `backend/app/services/chat_message_adapter.py` | 孤儿 `tool_call` → `toolInvocation(state="call")` |
| `backend/app/llm/chat_tools.py` | 透传已有 `run_id` 到 `tool_result_json` |
| DB migration | 仅对 `message_type='tool_result'` 建 partial unique index |

## 测试矩阵

| 场景 | 断线/异常时点 | 预期行为 |
|------|--------------|---------|
| **正常流程** | 不断线 | `tool_call + tool_result` 正常写 DB，SSE 正常推送 |
| **keepalive 期间断线** | skill 执行中 | `tool_call` 已在 DB；skill 完成后 wrapper 写 `tool_result`；刷新后可见 |
| **result 刚返回就断线** | `yield format_tool_result` 附近 | DB 中已有 `tool_result`；刷新后可见 |
| **timeout 后后台成功** | skill 超过 600s，但后台稍后完成 | 当前请求收到 timeout SSE 并结束；不生成本轮 summary；刷新后看到真实 `tool_result` |
| **tool error** | skill 执行抛异常 | wrapper 捕获异常并写一条 error `tool_result` 到 DB |
| **重复刷新** | skill 执行中多次刷新 | 每次刷新都能看到 pending `tool_call`；执行完成后看到 `tool_result` |
| **同一轮多个 tool_call** | LLM 在同一轮返回多个 tool call（串行执行） | 每个 `tool_call_id` 各自写入 1 条 `tool_call` 和至多 1 条 `tool_result`，互不冲突 |

## 验收标准

### Phase 1（本期）
1. skill 执行中刷新，能看到 pending `tool_call` 卡片，状态为“执行中”
2. skill 执行完刷新，能看到完整的 `tool_call + tool_result`
3. timeout 后当前 SSE 请求结束，且**不会**继续生成基于 timeout 的总结文本
4. timeout 后后台若仍完成，DB 中最终保存的是真实 `tool_result`，而不是“工具执行超时”
5. 同一个 `tool_call_id` 不出现重复 `tool_result`
6. 正常不断线流程行为不变

### Phase 2（后续）
7. 断线恢复后，自动基于已持久化的 `tool_result` 继续生成 LLM 总结

