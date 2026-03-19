# Deep Agent & Chat 编排能力增强计划 v16（终版）

> 状态：**终版（十四轮 Codex 评审后，可进入实现）**
> 创建时间：2026-03-18
> 修订时间：2026-03-18

---

## 修订摘要

| 版本 | 核心修订 |
|------|---------|
| v15→v16 | exec_count > max_steps 早退路径补 offload flush；超 max_steps 口径改 `> max_steps`；清理多余 code fence |
| v14→v15 | metrics 绑定 flag；offload flush 三处；指标过滤口径；局部变量；最终回答门禁 |
| v13→v14 | 单步模式禁用 offload；offload 集成态 ①②③④；失败 metrics 全字段；背景工具名；helper 统一 |
| v12→v13 | 失败 metrics 初始化冻结；offload 拼接非替换；两段式检测；helper 提取；门禁分离 |
| v11→v12 | grace 工具名词+动词组合；详情接口剔除 metrics_json；offload 仅 success；引用指标降级；失败 metrics；JS capability-aware |
| v10→v11 | grace 正向意图触发；metrics 字段名定死；offload 稳定索引；双字段引用率；集成态标注；preview 兜底 |
| v9→v10 | grace 窄条件；while 状态机；offload trace 字段；metrics 读接口；budget 下界；Docker finally；artifact 门禁 |
| v8→v9 | metrics_json SELECT FOR UPDATE；sentinel-only observation；+1 回答轮；turn 单元停止条件；non-dict safe wrapper；ESM；边界门禁 |
| v7→v8 | DeepAgentError 初始化上移；原子 SQL；sentinel 剥离；turn 单元裁剪；non-dict guard；preview 精确上限；门禁去偏置 |
| v6→v7 | 截断验长循环；preview 硬上限；metrics 数组追加；全量异常包装；跨语言说明；EOF flush；trim 调用点；阈值定值 |
| v5→v6 | 空响应升级为 DeepAgentError；双路径覆盖；buffer 生命周期冻结；metrics 落库；自包含 |
| v1→v5 | 五轮 P0 修复（codex 审计、controller、双模板、adapter 接口、DeepAgentError） |

---

## 背景

当前系统的 Deep Agent 是完全自研的（`general_agent_runtime_service.py`），与 LangChain 的 `deepagents` 框架无关。自研方案在沙箱安全（nsjail/Docker 双后端）和医学场景适配上有独到优势，但在上下文管理和规划能力上存在差距。

Chat 系统已有 LLM 多轮工具循环（`run_skill` / `search_knowledge_base` / `list_review_skills`），具备多 Skill 链式调用的骨架，但缺少编排引导，且循环控制器有结构性缺陷。

---

## codex 分支审计

`codex/skill-creation-flow-restructure`（commit `62ead7c`，改 29 文件 +1672/-171 行）。不做整支 rebase，按文件精确提取。

**必须移植**（5 项）：

| 改动 | 文件 |
|------|------|
| ReAct 多轮历史（`messages: list[dict]`） | `general_agent_runtime_service.py` |
| `call_llm_raw_messages` | `general_task_service.py` |
| `awaiting_final_answer` + observation 模式 | `general_agent_runtime_service.py` |
| 无标签代码块 fallback 删除 | `general_agent_runtime_service.py` |
| 容器崩溃检测（`"is not running"`） | `general_agent_runtime_service.py` |

**不移植**：chat.py prompt/keepalive、`_retrieve_kb_context`、`_render_runtime_prompt`、前端 RuntimeModeSelector、`sandbox_network_enabled`、nanobot 配置。

**可选收益**（独立 PR）：`_prescan_input_files`。

---

## 核心裁决

### 裁决 1：Planning 模式 observation 双模板

两种模式互斥，observation 文案分别：

| `DEEP_AGENT_PLANNING` | `awaiting_final_answer` | success observation |
|---|---|---|
| `false` | 启用 | `"{stdout[:4000]}\n\n[系统] 代码执行成功。请直接用文字回答用户问题，不要再写代码块。"` |
| `true` | 禁用 | `"{stdout[:4000]}\n\n[系统] 第 {step}步执行成功。如任务尚未完成，请继续执行下一步。"` |

失败 observation 两种模式一致：`"执行失败 (exit=N):\n{stderr[:2000]}"`。

`allow_followup_code_after_success` 归属：`agent_policy_json` 可选布尔字段，默认 `false`。Planning 模式下被忽略。

### 裁决 2：Phase 3 adapter 公开接口

不碰 `_work_dir` 等私有属性。基类新增：

- `last_stdout_was_truncated: bool` — property
- `offload_last_stdout(sandbox_path) -> bool` — 写入沙盒内路径
- `get_last_stdout_preview(lines=10, max_chars=1000) -> (str, int)` — 预览（硬字符上限）+ 行数

stdout buffer 生命周期（v6 冻结）：每次 `execute_command()` **开头**重置 `_last_raw_stdout=""` 和 `_last_stdout_truncated=False`。所有 timeout/exception/early-return 分支也重置。确保不会跨步骤复用上一次的 buffer。

### 裁决 3：空 LLM 响应 = 失败

空或纯空白 LLM 响应不再 warning + break。改为 raise `DeepAgentError`，由上层写入 `status='failed'`。

### 裁决 4：DeepAgentError 全量覆盖

`run_deep_agent()` 内部所有异常统一包装为 `DeepAgentError`（不限于空响应），确保失败 run 总有 partial trace：

```python
# run_deep_agent() 异常处理（冻结）
# 关键：trace_steps、llm_call_count、total_start 必须在 try 之前初始化
# （与 sandbox_session_id、warnings 等同级），避免早期异常时 UnboundLocalError
trace_steps: list[dict] = []
llm_call_count = 0
total_start = time.monotonic()

try:
    # ... create_sandbox_session + 整个执行循环 ...
except DeepAgentError:
    raise  # 已有 partial_trace
except Exception as exc:
    trace = {"steps": trace_steps, "total_llm_calls": llm_call_count,
             "total_duration_ms": int((time.monotonic() - total_start) * 1000),
             "sandbox_backend": getattr(locals().get("session"), "backend_name", "unknown")}
    raise DeepAgentError(f"sandbox execution failed: {exc}", partial_trace=trace) from exc
```

注意 `session` 可能未初始化（`create_sandbox_session` 失败），用 `locals().get` 安全取值。

上层双路径（同步 `run_skill_sync` + 后台 `_run_task`）均用 `getattr(exc, "partial_trace", None)` 写入 `agent_trace_json`。

### 裁决 5：generation_metrics 落库

`chat_sessions` 表新增 `metrics_json TEXT` 列。存储为 **JSON 数组**，每次 generation 追加一条，上限 20 条（FIFO）。

---

## Phase 0：最小后端补丁提取

### 工作项

| # | 任务 | 文件 |
|---|------|------|
| 0.1 | 新增 `_call_llm_raw_messages` + 公开别名 | `general_task_service.py` |
| 0.2 | ReAct 多轮历史 + 双模板 observation | `general_agent_runtime_service.py` |
| 0.3 | `awaiting_final_answer`（默认单步模式） | `general_agent_runtime_service.py` |
| 0.4 | 删除无标签代码块 fallback（L401-404） | `general_agent_runtime_service.py` |
| 0.5 | 容器崩溃检测（`"is not running"` → break） | `general_agent_runtime_service.py` |
| 0.6 | 新增 `DeepAgentError` + 空响应/全量异常包装 | `general_agent_runtime_service.py` |
| 0.7 | Partial trace 持久化（同步 + 后台双路径） | `general_task_service.py` |
| 0.8 | 单元测试 | `tests/unit/test_deep_agent_runtime.py` |

### DeepAgentError 定义

```python
class DeepAgentError(RuntimeError):
    """Carries partial trace for failed deep agent runs."""
    def __init__(self, message: str, partial_trace: dict | None = None):
        super().__init__(message)
        self.partial_trace = partial_trace
```

### Messages 契约（冻结）

```
初始化:
  messages = [
    {role: "system", content: instructions},
    {role: "user",   content: user_input},
  ]

每步循环:
  1. llm_response = call_llm_raw_messages(messages)
  2. if not llm_response.strip():
       raise DeepAgentError("LLM returned empty response", partial_trace=trace)
  3. messages.append({role: "assistant", content: llm_response})
  4a. 有代码块 → 执行 → messages.append({role: "user", content: observation})
  4b. 无代码块 → output_text = llm_response → break
```

### Partial trace 双路径持久化

**同步路径**（`general_task_service.py` `run_skill_sync` except，L511-526）：

```python
except DeepAgentError as exc:
    execute(conn, """UPDATE general_runs
        SET status='failed', error_text=%s, ended_at=%s, duration_ms=%s,
            error_stage=%s, agent_trace_json=%s
        WHERE run_id=%s""",
        (str(exc)[:500], utc_now_iso(), duration_ms, "execution",
         dumps_json(exc.partial_trace), run_id))
    conn.commit()
    raise
except Exception as exc:
    # 非 DeepAgentError，保持原有行为（无 trace）
    ...
```

**后台路径**（`general_task_service.py` `_run_task` except，L1431-1444）：

```python
except Exception as exc:
    logger.exception("General task %s failed", run_id)
    partial_trace = getattr(exc, "partial_trace", None)
    try:
        with get_conn() as err_conn:
            execute(err_conn, """UPDATE general_runs
                SET status='failed', error_text=%s, ended_at=%s, error_stage=%s,
                    agent_trace_json=%s
                WHERE run_id=%s""",
                (str(exc)[:500], utc_now_iso(), "execution",
                 dumps_json(partial_trace) if partial_trace else None,
                 run_id))
            err_conn.commit()
    except Exception:
        logger.exception("Failed to mark task %s failed", run_id)
```

用 `getattr(exc, "partial_trace", None)` 而非 `isinstance`，对非 DeepAgentError 也安全（返回 None）。

### Feature Flag

无新环境变量。

### 观测与回滚

| 指标 | 来源 | 告警阈值 |
|------|------|---------|
| 平均 LLM 调用次数 | `agent_trace_json.total_llm_calls` | 较基线增长 >30% |
| 失败率 | `general_runs.status='failed'` | 较基线增长 >5% |
| 空响应率 | `error_text LIKE '%empty response%'` | >3% |

**基线采集**：合并前 dev 环境跑固定回归集（≥20 次 deep_agent），记录到 `tasks/baseline-phase0.json`。

**回滚**：git revert + 重启。

### 预估工作量：2 天（含缓冲）

### 门禁

- [ ] `call_llm_raw_messages` mock mode 正常
- [ ] 多轮消息累积正确（step 3 看到 step 1/2 结果）
- [ ] `awaiting_final_answer` 拦截正常（单步模式）
- [ ] 无标签 ``` 不提取
- [ ] 容器崩溃 → break + warning
- [ ] 空 LLM 响应 → raise DeepAgentError → DB status='failed' + partial trace
- [ ] sandbox 异常 → raise DeepAgentError（全量包装）→ DB 有 partial trace
- [ ] 失败时 DB 有 partial `agent_trace_json`（同步路径）
- [ ] 失败时 DB 有 partial `agent_trace_json`（后台 `_run_task` 路径）
- [ ] 现有 `test_deep_agent_runtime.py` + `test_sandbox_adapter.py` 全绿

---

## Phase 1：Chat 多 Skill 编排增强

### 工作项

| # | 任务 | 文件 |
|---|------|------|
| 1.1 | Controller A：非最终轮 assistant 文本保留 | `chat.py` |
| 1.2 | Controller B：first-round grace | `chat.py` |
| 1.3 | build_core_messages_for_llm 合并规则修复 | `chat_message_adapter.py` |
| 1.4 | 系统提示词增强 | `chat.py` |
| 1.5 | 轮次上限调整 | `config.py` |
| 1.6 | `_truncate_tool_result`（唯一 helper） | `chat.py` + `chat_message_adapter.py` |
| 1.7 | generation_metrics 埋点 + 落库 | `chat.py` + `database_pg.py` + `chat_service.py` |
| 1.8 | Config 接线 | `config.py` + `.env.example` |
| 1.9 | 单元测试 | `tests/` |

**所有改动绑定 `CHAT_ORCHESTRATION_V2`。flag=false 时的精确行为见下方。**

### 1.1 Controller A：非最终轮 assistant 文本保留

当前问题：tool 调用轮中 assistant 文本存入 DB 但不进入 `llm_messages`（`chat.py:618` 逐个 append `content: None`）。

修复：assistant 文本和 tool_calls 合并为一条消息：

```python
if tool_calls_collected:
    assistant_msg = {
        "role": "assistant",
        "content": assistant_content or None,
        "tool_calls": [
            {"id": tc["id"], "type": "function",
             "function": {"name": tc["name"],
                          "arguments": json.dumps(tc["args"], ensure_ascii=False)}}
            for tc in tool_calls_collected
        ],
    }
    llm_messages.append(assistant_msg)
    # 逐个执行工具，append tool result
    for tc in tool_calls_collected:
        # ... 执行 + yield ...
        llm_messages.append({
            "role": "tool",
            "tool_call_id": tc["id"],
            "content": result_for_llm,
        })
```

### 1.2 Controller B：first-round grace（窄条件）

当前问题：`is_final_round = not tool_calls_collected` → 首轮纯文本直接结束。

grace 不能无条件触发——简单直答会多打一轮冗余 LLM 调用，artifact 会在非最终轮被误提取。

**触发条件**：grace 仅在以下全部满足时触发（正向意图 + 排除条件）：
1. `round_idx == 0`（首轮）
2. `is_final_round`（无 tool_calls）
3. `settings.chat_orchestration_v2`（flag 开启）
4. 文本含**编排意图关键词**（正向匹配，非纯长度）
5. 不含 artifact 标签
6. `len(assistant_content) < 500`（防止长直答误触发）

```python
# 编排意图——必须同时包含「工具/技能类名词」才触发
# 排除纯步骤词（"首先""第一步"）——这些常见于直答
_GRACE_INTENT_RE = re.compile(
    r"(?:搜索|查询|查找|查看|调用|执行|运行)"     # 动词
    r".*(?:技能|工具|知识库|skill|search_knowledge_base|run_skill|list_review_skills)"  # 名词（允许子串匹配）
    r"|"
    r"(?:技能|工具|知识库|skill|search_knowledge_base|run_skill|list_review_skills)"  # 名词在前
    r".*(?:搜索|查询|查找|调用|执行|运行)",         # 动词在后
    re.IGNORECASE,
)

is_final_round = not tool_calls_collected

grace_eligible = (
    is_final_round
    and round_idx == 0
    and round_idx < max_rounds
    and settings.chat_orchestration_v2
    and len(assistant_content) < 500
    and "<artifact" not in assistant_content.lower()
    and _GRACE_INTENT_RE.search(assistant_content) is not None  # 正向意图
)

# Grace 轮不做 artifact 提取
if assistant_content:
    artifact_json_str = None
    if is_final_round and not grace_eligible and settings.feature_chat_artifacts:
        # artifact 提取仅在真正的最终轮
        from app.services.chat_artifact_service import extract_artifact
        assistant_content, artifact_dict = extract_artifact(assistant_content)
        if artifact_dict:
            artifact_json_str = json.dumps(artifact_dict, ensure_ascii=False)
    # 保存到 DB（grace 轮也保存，作为对话历史的一部分）
    with get_conn() as conn:
        append_message(conn, session_id, "assistant", assistant_content,
                       artifact_json=artifact_json_str, ...)

if grace_eligible:
    llm_messages.append({"role": "assistant", "content": assistant_content})
    continue  # 给模型第二轮机会调用工具

if is_final_round:
    break
```

**UX 影响**：grace 轮的短文本已流给用户（如"我来帮你搜索一下"），这是正常 UX——用户看到前导语后再看到工具调用和结果。

### 1.3 build_core_messages_for_llm 合并规则（冻结）

**规则**：当 DB 中一条 `message_type="text"` 的 assistant 消息后面**紧跟**一条或多条 `message_type="tool_call"`（中间无 user/tool 消息），则将 assistant 文本并入 tool_calls 消息的 `content` 字段。连续两条 assistant text → 各自独立输出。

```python
pending_assistant_text: Optional[str] = None

for row in core_history:
    role = row.get("role", "user")
    msg_type = row.get("message_type", "text")

    if msg_type == "tool_call":
        pending_tool_calls.append(...)
        continue

    if msg_type == "tool_result":
        if pending_tool_calls:
            messages.append({
                "role": "assistant",
                "content": pending_assistant_text,
                "tool_calls": pending_tool_calls,
            })
            pending_assistant_text = None
            pending_tool_calls = []
        # ... tool result append ...
        continue

    # 普通 text
    if pending_tool_calls:
        messages.append({"role": "assistant", "content": None,
                         "tool_calls": pending_tool_calls})
        pending_tool_calls = []

    if role == "assistant":
        if pending_assistant_text is not None:
            messages.append({"role": "assistant", "content": pending_assistant_text})
        pending_assistant_text = content
        continue

    # user / system
    if pending_assistant_text is not None:
        messages.append({"role": "assistant", "content": pending_assistant_text})
        pending_assistant_text = None
    messages.append({"role": role, "content": msg_content})

# ── EOF flush（循环结束后）──
if pending_tool_calls:
    messages.append({"role": "assistant", "content": pending_assistant_text,
                     "tool_calls": pending_tool_calls})
    pending_assistant_text = None
elif pending_assistant_text is not None:
    messages.append({"role": "assistant", "content": pending_assistant_text})
```

### 1.4 系统提示词增强

```
## 多步任务编排
当用户任务需要多个步骤完成时：
1. 直接开始执行第一步，同时在回复中简要说明整体计划
2. 每步执行完向用户汇报结果，并继续执行下一步
3. 如中间结果不理想，调整策略重新执行
4. 所有步骤完成后，输出综合总结
不要等待用户确认才开始执行。
```

### 1.5 轮次上限

```python
# chat.py generate() 内
max_rounds = 8 if settings.chat_orchestration_v2 else settings.chat_max_tool_rounds
```

`config.py` 默认值保持 `chat_max_tool_rounds=5` 不变。flag=true 时局部覆盖为 8。flag=false 时用原始配置值，精确回到 main 行为。

### 1.6 `_truncate_tool_result`

```python
def _truncate_tool_result(raw_result: str, max_chars: int = 4000) -> str:
    """Structure-aware truncation.
    Guarantees: len(output) <= max_chars; valid JSON if input is JSON.
    """
    if len(raw_result) <= max_chars:
        return raw_result
    try:
        obj = json.loads(raw_result)
        if not isinstance(obj, dict):
            # JSON 数组或标量 → 包装为 safe object（保证返回合法 JSON）
            preview = json.dumps(obj, ensure_ascii=False)
            budget = len(preview)
            while budget > 0:
                safe = {"_truncated": True, "original_type": type(obj).__name__,
                        "preview": preview[:budget]}
                serialized = json.dumps(safe, ensure_ascii=False)
                if len(serialized) <= max_chars:
                    return serialized
                budget = int(budget * 0.8) - 1
            return json.dumps({"_truncated": True}, ensure_ascii=False)
        # 截断已知大字段
        if isinstance(obj.get("output"), str) and len(obj["output"]) > max_chars // 2:
            obj["output"] = obj["output"][:max_chars // 2] + "\n...[截断]"
        if isinstance(obj.get("results"), list):
            for r in obj["results"]:
                if isinstance(r.get("content"), str) and len(r["content"]) > 400:
                    r["content"] = r["content"][:400] + "..."
        truncated = json.dumps(obj, ensure_ascii=False)
        if len(truncated) <= max_chars:
            return truncated
        # 仍超限 → 序列化后验长循环，逐步缩短 preview 直到 fit
        preview_source = str(obj.get("output", raw_result))
        budget = len(preview_source)
        while budget > 0:
            safe = {"_truncated": True,
                    "skill_name": str(obj.get("skill_name", ""))[:50],
                    "preview": preview_source[:budget]}
            serialized = json.dumps(safe, ensure_ascii=False)
            if len(serialized) <= max_chars:
                return serialized
            # 按 20% 步进缩短（快速收敛）
            budget = int(budget * 0.8) - 1
        return json.dumps({"_truncated": True}, ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        return raw_result[:max_chars - 10] + "\n...[截断]"
```

**JSON 长度保证**：safe object 通过"序列化后验长"循环确保 `len(json.dumps(...)) <= max_chars`。JSON 转义（引号、反斜杠、Unicode）导致的膨胀被循环收敛消解。最差情况返回 `{"_truncated": true}`（~22 字符）。

应用位置（2 处）：
1. `chat.py` generate() 内 tool result append 到 `llm_messages` 前
2. `chat_message_adapter.py` build_core_messages_for_llm 中 `msg_type == "tool_result"` 处

DB `tool_result_json` 存完整结果。

### 1.7 generation_metrics 落库

**Schema 变更**（`database_pg.py`）：

```python
# chat_sessions 表新增列
Column("metrics_json", Text),  # JSON: generation_metrics 累积
```

**迁移**（`init_pg_tables` 内 ALTER 守护）：

```sql
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS metrics_json TEXT;
```

**写入时机**（`chat.py` generate() 末尾，`format_finish` 之前）：

```python
generation_metrics = {
    "rounds": round_idx + 1,
    "tool_calls_total": tool_call_total_count,
    "tool_timeout_count": tool_timeout_count,
    "truncated_results_count": truncated_count,
    "total_chars_to_llm": sum(len(m.get("content") or "") for m in llm_messages),
    "timestamp": utc_now_iso(),
}

# 成功路径也用公共 helper
_append_generation_metrics(session_id, generation_metrics)

# SSE 推送（前端可忽略）
yield format_data_part([{"type": "generation_metrics", **generation_metrics}])
```

**计数器初始化（冻结）**：以下变量必须在 `generate()` 内 `try` 块**之前**初始化，确保异常路径可安全引用：

```python
# generate() 开头，try 之前
round_idx = -1
tool_call_total_count = 0
tool_timeout_count = 0
truncated_count = 0
```

**失败 generation 也记录 metrics**：在 `generate()` 的 except 块（`chat.py:636`）中，构造并写入 metrics（附 `"failed": true`）。早期异常时 `round_idx=-1` → `rounds=0`：

```python
except Exception as exc:
    # ... 原有错误处理 ...
    if settings.chat_orchestration_v2:
        # 失败条目补齐全字段（与成功条目结构一致），方便统一聚合
        failed_metrics = {
            "rounds": max(round_idx + 1, 0),
            "tool_calls_total": tool_call_total_count,
            "tool_timeout_count": tool_timeout_count,
            "truncated_results_count": truncated_count,
            "total_chars_to_llm": 0,  # 异常路径不可靠，填 0
            "failed": True,
            "error": type(exc).__name__,
            "timestamp": utc_now_iso(),
        }
        try:
            _append_generation_metrics(session_id, failed_metrics)
        except Exception:
            logger.debug("Failed to write failed generation metrics")
```

**`_append_generation_metrics` 公共 helper**（成功/失败路径共用）：

```python
def _append_generation_metrics(session_id: str, metrics: dict) -> None:
    """Append one metrics entry to chat_sessions.metrics_json (FIFO cap 20)."""
    with get_conn() as conn:
        row = fetch_one(conn,
            "SELECT metrics_json FROM chat_sessions WHERE session_id = %s FOR UPDATE",
            (session_id,))
        existing = []
        if row and row.get("metrics_json"):
            try:
                existing = json.loads(row["metrics_json"])
                if not isinstance(existing, list):
                    existing = []
            except (json.JSONDecodeError, TypeError):
                existing = []
        existing.append(metrics)
        existing = existing[-20:]
        execute(conn,
            "UPDATE chat_sessions SET metrics_json = %s, updated_at = %s WHERE session_id = %s",
            (json.dumps(existing, ensure_ascii=False), utc_now_iso(), session_id))
        conn.commit()
```

Phase 1 工作项 1.7 更新为："抽 `_append_generation_metrics(session_id, metrics)` 公共 helper，成功路径和失败 except 路径共用"。

**存储语义**：`metrics_json` 是 JSON 数组，每次 generation 追加一条，上限 20 条 FIFO。多轮会话不会覆盖历史 generation 数据。

**读接口冻结**：

| 层 | 字段名 | 说明 |
|----|--------|------|
| DB 列 | `metrics_json` (TEXT) | JSON 数组字符串 |
| API 响应 | `metrics` (list or null) | 解析后的数组，仅 GET /sessions/{id} 返回 |

| 操作 | endpoint | 返回 `metrics` | 改动 |
|------|----------|---------------|------|
| 获取 session 详情 | `GET /sessions/{id}` | 是 | 见下方 |
| 列出 sessions | `GET /sessions` | 否 | 不改 |
| 创建 session | `POST /sessions` | 否 | 不改 |
| 更新 session | `PATCH /sessions/{id}` | 否 | 不改 |

`GET /sessions/{id}` 不使用 `ChatSessionResponse`（当前已无 response_model，`chat.py:308`）。直接在返回 dict 中添加 `metrics` 字段：

```python
# chat.py api_get_session 内
metrics_raw = session.pop("metrics_json", None)  # pop 剔除内部字段
result = {**session, "messages": ui_msgs, "artifactsEnabled": artifacts_on}

# metrics 响应也绑定 flag——flag-off 时详情接口不含 metrics 字段，精确回到当前行为
if settings.chat_orchestration_v2:
    metrics = None
    if metrics_raw:
        try:
            metrics = json.loads(metrics_raw)
        except (json.JSONDecodeError, TypeError):
            pass
    result["metrics"] = metrics

return result
```

**关键**：`metrics_json` 通过 `pop` 剔除，不外露。`metrics` 字段仅在 `CHAT_ORCHESTRATION_V2=true` 时出现。flag-off 时详情接口 shape 与当前 main 完全一致。

公开响应示例：
```json
{
  "session_id": "abc",
  "title": "新对话",
  "metrics": [
    {"rounds": 3, "tool_calls_total": 2, "timestamp": "2026-03-18T10:00:00Z"},
    {"rounds": 1, "tool_calls_total": 0, "timestamp": "2026-03-18T10:05:00Z"}
  ],
  "messages": [...]
}
```

注意：`metrics_json` 字符串**不会**出现在响应中。

`chat_service.get_session()` 改动（`chat_service.py:121`）：当前为**显式 SELECT 列表**（非 `SELECT *`），需补 `metrics_json` 列。

`ChatSessionResponse`（用于 POST/PATCH）：**不添加** `metrics` 字段，保持不变。

**聚合口径冻结**：所有统计默认包含成功+失败条目。失败条目已补齐全字段（`tool_timeout_count`、`truncated_results_count` 等，值为实际累积值或 0）。`total_chars_to_llm` 在失败条目中为 0（异常路径不可靠），聚合时应排除失败样本或用 `WHERE (entry->>'failed')::boolean IS NOT TRUE`。

示例查询（监控）：
```sql
-- 平均 rounds（全量，含失败）
SELECT avg((entry->>'rounds')::int)
FROM chat_sessions, jsonb_array_elements(metrics_json::jsonb) entry
WHERE updated_at > now() - interval '24 hours';

-- 平均 total_chars（仅成功）
SELECT avg((entry->>'total_chars_to_llm')::int)
FROM chat_sessions, jsonb_array_elements(metrics_json::jsonb) entry
WHERE (entry->>'failed')::boolean IS NOT TRUE
  AND updated_at > now() - interval '24 hours';

-- 失败率
SELECT count(*) FILTER (WHERE (entry->>'failed')::boolean IS TRUE)::float
     / NULLIF(count(*), 0)
FROM chat_sessions, jsonb_array_elements(metrics_json::jsonb) entry
WHERE updated_at > now() - interval '24 hours';
```

### 1.8 Config 接线

```python
# config.py
chat_orchestration_v2=os.getenv("CHAT_ORCHESTRATION_V2", "true").lower() in {"1", "true", "yes", "on"},
```

```bash
# .env.example 追加
# --- Chat 编排增强 ---
CHAT_ORCHESTRATION_V2=true   # false 回滚到旧行为
```

**flag=false 精确行为**：跳过 §1.1/1.2 controller 修复、跳过 §1.3 合并规则、跳过 §1.4 prompt 追加、轮次用 `settings.chat_max_tool_rounds`（默认 5）、跳过截断应用、跳过 metrics 写入。全部通过 `if settings.chat_orchestration_v2:` 守护。

### 1.9 观测与回滚

| 指标 | 来源 | 过滤口径 | 告警阈值 |
|------|------|---------|---------|
| 平均 rounds | `rounds` | 全量（含失败） | 较基线增长 >100% |
| tool 超时计数 | `tool_timeout_count` | 全量 | >5% 的 generation |
| 截断结果计数 | `truncated_results_count` | 全量 | 仅监控 |
| 总 chars 发送 | `total_chars_to_llm` | **仅成功**（`failed IS NOT TRUE`） | 较基线增长 >200% |
| 失败率 | `failed = true` | 全量 | >10% |

**基线采集**：Phase 1 合并前用 3-5 个多步 Chat 场景各跑 5 次。

**回滚**：`CHAT_ORCHESTRATION_V2=false` + 重启。

### 预估工作量：2 天（含缓冲）

### 门禁

**主路径**：
- [ ] first-round grace：首轮纯文本 → 不终止 → 进入第二轮
- [ ] grace 后第二轮仍无 tool_call → 正常 break
- [ ] 非最终轮 assistant 文本在后续轮次可见
- [ ] DB replay 时 assistant text + tool_calls 正确合并
- [ ] 连续两条 assistant text → 各自独立（不错误合并）
- [ ] 截断后 len ≤ 4000 且合法 JSON
- [ ] `metrics_json` 正确写入 DB 且 SSE 可见

**失败路径**：
- [ ] tool_result 不是 JSON → fallback raw cut
- [ ] tool_result 是 JSON 数组 → safe wrapper（非截断序列化后切片）
- [ ] 第 21 次 generation → metrics_json 数组仍正确（保留最近 20 条，不为 NULL）
- [ ] 首轮含 artifact 标签 → grace 不触发，artifact 正常提取
- [ ] 首轮直答 ≥500 字符 → grace 不触发，直接 break
- [ ] 首轮短文本但无工具意图（如"好的"、"42"、"首先，答案是42"）→ grace 不触发
- [ ] 首轮短文本含"第一步，打开设置…" → grace 不触发（无工具名词）
- [ ] 首轮短文本含"我来解释一下" → grace 不触发（无工具名词）
- [ ] 首轮短文本含"我来帮你搜索知识库" → grace 触发（动词+名词组合命中）
- [ ] 首轮短文本含"让我查询一下相关技能" → grace 触发
- [ ] 早期异常（try 进入前/首轮前）→ failed metrics 写入 DB，rounds=0, failed=true
- [ ] `CHAT_ORCHESTRATION_V2=false` → 完全回到当前行为（轮次 5，无 grace，无截断，无 metrics）

---

## Phase 2：Deep Agent Planning 能力

> 依赖 Phase 0。

### 核心语义

| `DEEP_AGENT_PLANNING` | `awaiting_final_answer` | success observation | 终止条件 |
|---|---|---|---|
| `false` | 启用 | "请直接回答，禁止代码" | 代码成功后 LLM 再输出代码 → 拦截 |
| `true` | 禁用 | "如任务未完成，请继续" | LLM 不输出代码块 → break |

### Plan 触发条件（写入 instructions）

```
## 执行策略
- 简单任务（单文件、单步骤可完成）：直接写代码执行
- 复杂任务（多文件、需要分阶段、预计 >1 次执行、需要错误恢复）：
  先输出 <<<PLAN>>>...<<<END_PLAN>>> 规划，再逐步执行
```

### Sentinel

`<<<PLAN>>>...<<<END_PLAN>>>` 和 `<<<REPLAN>>>...<<<END_REPLAN>>>`。

### 状态机（完整）

```python
PLAN_RE = re.compile(r"<<<PLAN>>>(.*?)<<<END_PLAN>>>", re.DOTALL)
REPLAN_RE = re.compile(r"<<<REPLAN>>>(.*?)<<<END_REPLAN>>>", re.DOTALL)

planning_enabled = settings.deep_agent_planning
plan_used = 0
initial_plan_budget = 3 if planning_enabled else 0
plan_budget = initial_plan_budget
exec_count = 0
use_await_guard = not planning_enabled
awaiting_final_answer = False
last_success_output = ""

# 显式 while 状态机：plan/exec/forced-continue 分开记账
# 安全上限防无限循环，不作为功能限制
SAFETY_CAP = max_steps * 2 + 10
iteration = 0

while iteration < SAFETY_CAP:
    iteration += 1

    # [Phase 3 集成点 — 仅 Phase 3 合并后生效，Phase 2 单独实现时跳过此块]
    if settings.deep_agent_context_compression:
        _maybe_trim_history(messages, trace_steps)

    llm_response = call_llm_raw_messages(messages, **llm_kwargs)
    llm_call_count += 1

    if not llm_response.strip():
        raise DeepAgentError("LLM returned empty response",
                             partial_trace=_build_trace())

    messages.append({"role": "assistant", "content": llm_response})

    # ── 1. Sentinel 检测（仅 planning_enabled）──
    if planning_enabled:
        clean_text = re.sub(r"```[\s\S]*?```", "", llm_response)
        plan_match = PLAN_RE.search(clean_text)
        replan_match = REPLAN_RE.search(clean_text)

        if plan_match or replan_match:
            if plan_budget <= 0:
                # 预算耗尽：剥离 sentinel
                stripped = PLAN_RE.sub("", llm_response)
                stripped = REPLAN_RE.sub("", stripped).strip()
                if not stripped:
                    # sentinel-only → forced continue（不消耗 exec 或 plan 预算）
                    messages.append({"role": "user", "content":
                        "[系统] 规划预算已耗尽，请直接执行代码或输出最终结果。"})
                    warnings.append("plan_budget exhausted, forced continue")
                    continue  # 仅消耗 iteration，不影响 exec_count
                # 有剩余内容 → 更新 messages，fall through 到代码提取
                llm_response = stripped
                messages[-1] = {"role": "assistant", "content": llm_response}
            else:
                plan_budget -= 1
                plan_used += 1
                plan_text = (plan_match or replan_match).group(1).strip()
                trace_steps.append({
                    "step": iteration,
                    "tool": "replan" if replan_match else "plan",
                    "plan_text": plan_text[:2000],
                    "timestamp": utc_now_iso(),
                })
                continue  # 仅消耗 iteration + plan_budget

    # ── 2. 代码提取 + 执行 ──
    extracted = _extract_code_block(llm_response)
    if extracted:
        if use_await_guard and awaiting_final_answer:
            output_text = last_success_output or output_text
            break

        exec_count += 1
        if exec_count > max_steps:
            warnings.append(f"max_steps ({max_steps}) reached")
            _flush_pending_offload(trace_steps, prev_offload_trace_idx, prev_offload_path)
            break

        # ... 构建 cmd，执行 ...
        if exit_code == 0:
            last_success_output = stdout[:32000] if stdout else ""
            output_text = last_success_output
            if use_await_guard:
                awaiting_final_answer = True
            if planning_enabled:
                observation = (
                    f"{stdout[:4000]}\n\n"
                    f"[系统] 第 {exec_count} 步执行成功。如任务尚未完成，请继续执行下一步。"
                )
            else:
                observation = (
                    f"{stdout[:4000]}\n\n"
                    f"[系统] 代码执行成功。请直接用文字回答用户问题，不要再写代码块。"
                )
        else:
            observation = f"执行失败 (exit={exit_code}):\n{stderr[:2000]}"
            if "is not running" in stderr:
                warnings.append("Sandbox stopped, aborting")
                break
        messages.append({"role": "user", "content": observation})
    else:
        # ── 3. 无代码块 → 最终回答 ──
        output_text = llm_response
        break
# while 正常结束（SAFETY_CAP）→ 用 last_success_output 兜底
if not output_text and last_success_output:
    output_text = last_success_output
    warnings.append("SAFETY_CAP reached, using last successful output")
```

**关键保证**：
- `plan_budget` 和 `exec_count` 是独立计数器，互不消耗
- forced-continue 只消耗 `iteration`（安全上限），不消耗 exec 或 plan 预算
- 最终回答（`output_text = llm_response; break`）不受任何预算限制
- SAFETY_CAP 是防无限循环的兜底，正常执行不会触及

### trace 扩展

```json
{
  "steps": [...],
  "plan_count": 1,
  "replan_count": 1,
  "exec_count": 5,
  "planning_enabled": true,
  "total_llm_calls": 7,
  "total_duration_ms": 12000,
  "sandbox_start_ms": 45,
  "sandbox_exit_reason": "success",
  "sandbox_backend": "docker"
}
```

### Config 接线

```python
# config.py
deep_agent_planning=os.getenv("DEEP_AGENT_PLANNING", "true").lower() in {"1", "true", "yes", "on"},
```

```bash
# .env.example
DEEP_AGENT_PLANNING=true     # false 回滚到单步模式
```

### 观测与回滚

| 指标 | 来源 | 告警阈值 |
|------|------|---------|
| plan 触发率 | `trace.plan_count > 0` 占比 | >80%（简单任务也 plan → 调 prompt） |
| plan 后零执行率 | `plan_count > 0 AND exec_count == 0` | >10% |
| 平均 exec_count | `trace.exec_count` | 较基线变化 >30% |
| 超 max_steps 率 | `exec_count > max_steps`（trace 中 warnings 含 "max_steps reached"） | >15% |

**基线**：Phase 0 基线 + Planning 模式专用回归集（多文件场景 ×5）。

**回滚**：`DEEP_AGENT_PLANNING=false` + 重启。

### 预估工作量：1.5 天（含缓冲）

### 门禁

**主路径**：
- [ ] Planning 模式下 success observation = "如任务未完成，请继续"
- [ ] Planning 模式下 step 1 成功 → step 2 代码 → 不被拦截
- [ ] 单步模式下 success observation = "禁止代码"
- [ ] plan 2 次 + execute 12 次 → 不超限
- [ ] 简单任务不输出 plan → 直接执行

**失败路径**：
- [ ] plan_budget 耗尽 + sentinel-only 回复 → 追加 observation 继续（不提前终止）
- [ ] plan_budget 耗尽 + sentinel + 代码混合 → 剥离 sentinel 后提取代码
- [ ] 3 plan + 12 exec → 最终回答轮仍可用（循环未耗尽）
- [ ] replan + 代码块同条消息 → replan 优先
- [ ] ` ```<<<PLAN>>>...``` ` 围栏内不误提取
- [ ] `DEEP_AGENT_PLANNING=false` → 与 Phase 0 一致

---

## Phase 3：Deep Agent 上下文压缩

> 依赖 Phase 0。

### 第一层：stdout 卸载

#### adapter 基类扩展

```python
class SandboxSession:
    _last_raw_stdout: str = ""
    _last_stdout_truncated: bool = False

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        """Returns (exit_code, stdout[:16000], stderr). Unchanged signature."""
        raise NotImplementedError

    @property
    def last_stdout_was_truncated(self) -> bool:
        return self._last_stdout_truncated

    def offload_last_stdout(self, sandbox_path: str) -> bool:
        """Write full stdout from last execute_command() to sandbox-internal path.
        sandbox_path must start with /work/. Returns success."""
        if not self._last_stdout_truncated or not self._last_raw_stdout:
            return False
        if not sandbox_path.startswith("/work/"):
            return False
        return self._do_offload(self._last_raw_stdout, sandbox_path)

    _PREVIEW_SUFFIX = "\n...[预览截断]"

    def get_last_stdout_preview(self, lines: int = 10, max_chars: int = 1000) -> tuple[str, int]:
        """Return (first N lines, total line count). Guarantees len(preview) <= max_chars."""
        if not self._last_raw_stdout:
            return "", 0
        all_lines = self._last_raw_stdout.split("\n")
        preview = "\n".join(all_lines[:lines])
        budget = max(0, max_chars - len(self._PREVIEW_SUFFIX))
        if len(preview) > max_chars:
            if budget <= 0:
                preview = ""  # max_chars 极小，无法容纳 suffix
            else:
                preview = preview[:budget] + self._PREVIEW_SUFFIX
        return preview, len(all_lines)

    def _do_offload(self, content: str, sandbox_path: str) -> bool:
        raise NotImplementedError

    def _reset_stdout_buffer(self) -> None:
        """Must be called at the start of every execute_command()."""
        self._last_raw_stdout = ""
        self._last_stdout_truncated = False
```

#### stdout buffer 生命周期（冻结）

每个 adapter 的 `execute_command()` 实现必须：
1. **开头**调 `self._reset_stdout_buffer()`
2. 正常返回前设置 `_last_raw_stdout = result.stdout` 和 `_last_stdout_truncated = len(result.stdout) > 16000`
3. **所有 timeout/exception/early-return 分支**：buffer 已在步骤 1 重置为空，无需额外处理

```python
# NsjailSandboxSession.execute_command 示例
def execute_command(self, command, timeout=30):
    self._reset_stdout_buffer()  # ← 开头重置
    effective_timeout = min(timeout, self.timeout)
    cmd = [...]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True,
                                timeout=effective_timeout + 5)
        self._last_raw_stdout = result.stdout
        self._last_stdout_truncated = len(result.stdout) > 16000
        # ... stderr 处理 ...
        return result.returncode, result.stdout[:16000], stderr_out
    except subprocess.TimeoutExpired:
        # buffer 已在开头重置，这里无 stale data
        return _WRAPPER_TIMEOUT_CODE, "", "timeout"
```

**DockerSandboxSession.execute_command** 同理，开头 `self._reset_stdout_buffer()`。

#### NsjailSandboxSession._do_offload

```python
def _do_offload(self, content, sandbox_path):
    rel = sandbox_path[len("/work/"):]
    host_path = self._work_dir / rel
    try:
        host_path.write_text(content, encoding="utf-8")
        return True  # bind-mount 自动可见于沙盒
    except OSError:
        logger.warning("offload failed: %s", host_path)
        return False
```

#### DockerSandboxSession._do_offload

```python
def _do_offload(self, content, sandbox_path):
    import tempfile as _tf, os as _os
    tmp = None
    try:
        with _tf.NamedTemporaryFile(mode="w", suffix=".txt",
                                     encoding="utf-8", delete=False) as f:
            f.write(content)
            tmp = f.name
        r = subprocess.run(
            ["docker", "cp", tmp, f"{self.container_id}:{sandbox_path}"],
            capture_output=True, timeout=15)
        return r.returncode == 0
    except Exception:
        logger.warning("offload failed for container %s", self.container_id)
        return False
    finally:
        if tmp:
            try:
                _os.unlink(tmp)
            except OSError:
                pass
```

#### runtime 集成点（冻结）

**offload 只在 success 分支触发。failure 分支继续走 stderr observation，不受 offload 影响。**

```python
exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)

if exit_code == 0:
    # ── SUCCESS 分支 ──
    last_success_output = stdout[:32000] if stdout else ""
    output_text = last_success_output
    offload_prefix = ""  # 默认为空（无 offload）

    # offload 检测（仅 success + compression 启用 + planning 模式）
    # 裁决：单步模式禁用 offload。原因：单步模式 observation 说"禁止再写代码"，
    # 与 offload 的"请在代码中读取文件"矛盾。单步模式下 stdout[:4000] 足够。
    if (settings.deep_agent_context_compression
            and planning_enabled
            and session.last_stdout_was_truncated):
        offload_path = f"/work/step_{exec_count}_stdout.txt"
        ok = session.offload_last_stdout(offload_path)
        if ok:
            preview, line_count = session.get_last_stdout_preview(10)
            offload_prefix = (
                f"输出过长（{line_count} 行），完整内容在 {offload_path}。\n"
                f"前 10 行预览：\n{preview}\n"
                f"如需完整数据，请在代码中读取该文件。\n\n"
            )
            trace_steps.append({"tool": "offload", "file": offload_path,
                                "line_count": line_count, "timestamp": utc_now_iso()})
            last_offload_trace_idx = len(trace_steps) - 1
            last_offload_path = offload_path

    # 构造 success observation = offload 说明（可选）+ 双模板（始终保留控制语义）
    content_preview = offload_prefix if offload_prefix else f"{stdout[:4000]}\n\n"
    if planning_enabled:
        observation = f"{content_preview}[系统] 第 {exec_count} 步执行成功。如任务尚未完成，请继续执行下一步。"
    else:
        observation = f"{content_preview}[系统] 代码执行成功。请直接用文字回答用户问题，不要再写代码块。"

else:
    # ── FAILURE 分支（offload 不介入，stderr 通道完整）──
    observation = f"执行失败 (exit={exit_code}):\n{stderr[:2000]}"
    if "is not running" in stderr:
        warnings.append("Sandbox stopped, aborting")
        break
```

#### offload 引用检测（trace 埋点）

卸载发生后，记录卸载 trace 的**索引**。后续代码执行时回填到该索引（不用 `trace_steps[-1]`，避免 plan/replan 插入导致归因错误）。

**完整集成态伪代码**（冻结执行顺序，不可拆分或重排）：

```python
# 初始化（循环外）
prev_offload_trace_idx: int | None = None
prev_offload_path: str = ""

# ─── execute 分支内的完整顺序 ───
# 已知: extracted = (code_block, lang)

# ① 回填上一步 offload 状态（在 execute_command 前，用 code_block 检测引用）
_prev_offload_referenced = False  # 局部变量，不写入 trace
if prev_offload_path:
    _prev_offload_referenced = prev_offload_path in code_block
    if prev_offload_trace_idx is not None and prev_offload_trace_idx < len(trace_steps):
        trace_steps[prev_offload_trace_idx]["offload_referenced"] = _prev_offload_referenced

# ② execute_command
exit_code, stdout, stderr = session.execute_command(cmd, timeout=30)

# ③ 回填上一步的 exec_ok（拿到当前步 exit_code 后）
if prev_offload_path and prev_offload_trace_idx is not None:
    trace_steps[prev_offload_trace_idx]["offload_ref_and_exec_ok"] = (
        _prev_offload_referenced and exit_code == 0
    )
    prev_offload_path = ""
    prev_offload_trace_idx = None

# ④ 处理当前步 success/failure + 当前步 offload（如有）
if exit_code == 0:
    # ... success 分支（见上方集成点伪代码）...
    # 如果触发了 offload，设置 prev_offload_path/idx 供下一步回填
else:
    # ... failure 分支 ...
```

**冻结规则**：
- ①②③④ 的顺序不可调换
- ① 用 `prev_offload_path`（上一步的），③ 回填到 `prev_offload_trace_idx`（上一步的）
- ④ 中当前步 offload 写入 `prev_offload_path/idx` 供**下一轮** ① 使用
- plan/replan 步骤在 ① 之前 `continue`，不影响回填
- 所有 trace 字段统一为 `offload_referenced` 和 `offload_ref_and_exec_ok`
- `_pending_ref` 使用局部变量，**不写入 trace**（避免临时字段泄漏到 partial trace）

**挂起状态 flush**：当循环退出时 `prev_offload_path` 仍非空（offload 后模型直接最终回答、SAFETY_CAP 兜底、异常退出），必须回填 `false`：

```python
# 循环退出后、构造最终 trace 前
def _flush_pending_offload(trace_steps, prev_offload_trace_idx, prev_offload_path):
    if prev_offload_path and prev_offload_trace_idx is not None:
        if prev_offload_trace_idx < len(trace_steps):
            trace_steps[prev_offload_trace_idx].setdefault("offload_referenced", False)
            trace_steps[prev_offload_trace_idx].setdefault("offload_ref_and_exec_ok", False)

# 在以下 4 处调用：
# 1. "无代码块 → 最终回答 → break" 之前
# 2. exec_count > max_steps → break 之前
# 3. SAFETY_CAP 兜底退出后
# 4. DeepAgentError 包装前（异常路径）
```

**双字段语义**：

| 字段 | 含义 | 检测方式 |
|------|------|---------|
| `offload_referenced` | 代码块中**提到了** offload 路径 | `offload_path in code_block`（语言无关） |
| `offload_ref_and_exec_ok` | 提到路径**且该步执行成功** | `referenced AND exit_code == 0` |

**注意**：`offload_ref_and_exec_ok` 只能证明"代码提到路径且没报错"，不能证明真的读取了文件。在注释、死分支中提到路径也会计为 true。

trace 输出示例：
```json
{"tool": "offload", "file": "/work/step_3_stdout.txt", "line_count": 5000,
 "offload_referenced": true, "offload_ref_and_exec_ok": true}
```

**聚合指标**：
- 引用率 = `count(offload_referenced=true) / count(tool=offload)`（观察指标，无阻断阈值）
- 引用+执行成功率 = `count(offload_ref_and_exec_ok=true) / count(tool=offload)`（**观察指标**，不作为回滚判据）

回滚判据仅基于 Phase 3 的 trim 后失败率差异和卸载触发率，不依赖上述两个引用指标。

#### Fallback 算法

| 场景 | 检测 | 行为 |
|------|------|------|
| stdout 未截断 | `last_stdout_was_truncated == False` | 不触发卸载 |
| `offload_last_stdout` 写入失败 | 返回 `False` | 用 adapter 截断的 stdout[:4000] |
| `execute_command` 超时后查询 | `last_stdout_was_truncated == False`（开头已重置） | 不误触发 |
| Docker container 已停 | docker cp 失败 → 返回 False | fallback |
| `DEEP_AGENT_CONTEXT_COMPRESSION=false` | 跳过整个 if 分支 | 用原有 stdout[:4000] |

#### 留存策略

| 阶段 | 位置 | 生命周期 |
|------|------|---------|
| 运行期 | 沙盒内 `/work/step_N_stdout.txt` | session `__exit__` 清理 |
| 审计 | `general_runs.output`（stdout[:32000]） | 永久 |
| trace | 仅记录事件（文件名 + 行数） | 永久 |

#### instructions 补充（语言无关）

```
- 如果某步输出过长，系统会将完整输出保存到 /work/step_N_stdout.txt，
  你可以在后续代码中读取该文件：
  Python: data = open('/work/step_N_stdout.txt').read()
  Bash:   cat /work/step_N_stdout.txt
```

JS 示例仅在 `has_node` 为真时追加到 instructions：

```
  JavaScript (ESM): import { readFileSync } from 'node:fs'; const data = readFileSync('/work/step_N_stdout.txt', 'utf8')
```

### 第二层：滚动上下文窗口

**调用点（冻结）**：在每次 `call_llm_raw_messages(messages)` 调用**之前**执行 `_maybe_trim_history(messages, trace_steps)`。即：先 trim 旧消息，再调 LLM。这确保 trim 发生在 observation append 之后、下次 LLM 调用之前。

保护 system（idx 0）+ 原始 user 请求（idx 1），按 **turn 单元**裁剪。

**turn 单元定义**（冻结）：

| 消息序列 | 构成一个 turn |
|---------|-------------|
| assistant（含代码执行） + user（observation） | 标准 2 条 turn |
| assistant（plan/replan，无后续 user） | 独立 1 条 turn |
| assistant（最终回答，无后续 user） | 独立 1 条 turn |

**检测规则**：从 `PROTECTED_COUNT` 开始，取 `messages[i]`。如果 `role=="assistant"` 且 `messages[i+1].role=="user"`，则 turn = 2 条；否则 turn = 1 条。

```python
CONTEXT_CHAR_LIMIT = 48000
PROTECTED_COUNT = 2

def _maybe_trim_history(messages: list[dict], trace_steps: list[dict]) -> None:
    """Trim oldest turn units. Protects system + original user."""
    total = sum(len(m.get("content", "") or "") for m in messages)
    trimmed = 0

    # 停止条件：至少存在 1 个可删 turn（即 messages 长度 > PROTECTED_COUNT）
    while total > CONTEXT_CHAR_LIMIT and len(messages) > PROTECTED_COUNT:
        idx = PROTECTED_COUNT
        if idx >= len(messages):
            break
        # 判断 turn 单元大小
        turn_size = 1
        if (messages[idx].get("role") == "assistant"
                and idx + 1 < len(messages)
                and messages[idx + 1].get("role") == "user"):
            turn_size = 2

        for _ in range(turn_size):
            if len(messages) <= PROTECTED_COUNT:
                break
            removed = messages.pop(PROTECTED_COUNT)
            total -= len(removed.get("content", "") or "")
            trimmed += 1

    if trimmed > 0:
        trace_steps.append({
            "tool": "context_trim",
            "messages_removed": trimmed,
            "remaining_messages": len(messages),
            "remaining_chars": total,
            "timestamp": utc_now_iso(),
        })
```

### Config 接线

```python
# config.py
deep_agent_context_compression=os.getenv("DEEP_AGENT_CONTEXT_COMPRESSION", "true").lower() in {"1", "true", "yes", "on"},
```

```bash
# .env.example
DEEP_AGENT_CONTEXT_COMPRESSION=true  # false 回滚
```

flag=false 时：不传 offload 相关逻辑，不调 `_maybe_trim_history`。

### 观测与回滚

| 指标 | 来源 | 告警阈值 |
|------|------|---------|
| 卸载触发率 | trace 含 `tool=offload` 占比 | 首发观测，无阻断阈值 |
| trim 触发率 | trace 含 `tool=context_trim` 占比 | >30% 需排查（正常 <10%） |
| trim 后失败率 | trim 后 `status='failed'` vs 未 trim | 差异 >10% |
| 卸载后引用率 | trace `offload_referenced` | 观察指标，无阻断阈值 |
| 卸载后引用+执行成功率 | trace `offload_ref_and_exec_ok` | 观察指标，无阻断阈值 |

**基线**：Phase 0 基线 + 大输出场景（>16K stdout 的技能 ×5）。

**回滚**：`DEEP_AGENT_CONTEXT_COMPRESSION=false` + 重启。

### 预估工作量：2 天（含缓冲）

### 门禁

**主路径**：
- [ ] `last_stdout_was_truncated` 正确检测（字符数比较）
- [ ] nsjail `offload_last_stdout`：bind-mount 文件在沙盒 /work/ 可读
- [ ] Docker `offload_last_stdout`：docker cp 成功，容器内可读
- [ ] 【手工验证】LLM 后续步骤能引用 offload 路径并成功读取（Python/Bash 必测；JS 仅 has_node=true 时测）
- [ ] 【自动指标】`offload_referenced` 和 `offload_ref_and_exec_ok` 正确写入 trace（仅观察）
- [ ] 连续两步卸载：step N offload → step N+1 offload → 回填不串台（各自独立归因）
- [ ] offload 后直接最终回答（无下一次 execute）→ offload trace 被 flush 为 referenced=false, ref_and_exec_ok=false
- [ ] offload 后下一轮有代码但因 max_steps 终止 → offload trace 被 flush
- [ ] stderr 通道完整（crash 检测 / exit classification 不受影响）
- [ ] trim 保护 system + 原始 user，按 turn 单元裁剪
- [ ] standalone plan 消息被识别为 1 条 turn（非固定 2 条）

**失败路径**：
- [ ] offload 写入失败 → fallback 到 stdout[:4000]
- [ ] execute_command 超时 → buffer 已重置 → 不误触发 offload
- [ ] 连续两步：step 1 截断 → step 2 未截断 → step 2 不误复用 step 1 buffer
- [ ] Docker container 已停 → offload False → fallback
- [ ] trim 后只剩 protected（standalone turn 也能被删）→ 停止
- [ ] `DEEP_AGENT_CONTEXT_COMPRESSION=false` → 无卸载无 trim

---

## 实施路线

```
Phase    内容                                    依赖        工作量
──────────────────────────────────────────────────────────────────────
 0       最小后端补丁 + DeepAgentError            无          2 天
 1       Chat 编排（controller + metrics 落库）   无          2 天
 2       Planning（双模板 + sentinel）            Phase 0     1.5 天
 3       上下文压缩（adapter 扩展 + trim）        Phase 0     2 天
──────────────────────────────────────────────────────────────────────
                                                  合计        7.5 天
```

Phase 0 + Phase 1 可并行，总周期 ~5.5 天。每 Phase Codex 评审后开下一个。

---

## 基线采集方案

每 Phase 合并前 dev 环境跑固定回归集：

| 场景 | 次数 | 覆盖 Phase |
|------|------|-----------|
| 单文件 CSV 分析（deep_agent） | ×5 | 0, 2, 3 |
| 多文件 Excel 统计（deep_agent） | ×5 | 0, 2, 3 |
| 简单 prompt 技能 | ×5 | 0 |
| 单步 Chat KB 搜索 | ×5 | 1 |
| 多步 Chat 链式调用 | ×5 | 1 |
| 大输出技能（>16K stdout） | ×5 | 3 |

记录到 `tasks/baseline-phaseN.json`。

---

## 关键约束

1. **不引入 LangChain 依赖**
2. **不破坏沙箱安全**
3. **不影响医学审查流程**（`medical_strict` 不变）
4. **向后兼容**（现有 Skill 零影响）
5. **可回滚**（每 Phase 独立 flag + 精确 flag-off 行为）
6. **adapter 扩展最小化**（新增 3 个公开方法 + buffer property，`execute_command` 签名不变）

---

## 远期规划

- 对话摘要压缩：Phase 3 trim 触发率 >10% 时考虑
- Human-in-the-loop：Chat 循环状态持久化（3-5 天）
- `_prescan_input_files`：独立 PR
