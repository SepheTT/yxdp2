# AI Create 真实评测工具 v14（终版）

> 状态：待实现，评审已收口（十三轮 Codex 评审，无 P0/P1）
> 创建：2026-03-16
> 目标：v1 只做"单次真实运行验证"

## 修订历史

| 版本 | 核心修订 |
|------|---------|
| v13→v14 | propagate=False 改无条件、验收固定为 eval_skill 路径+指定前缀、明确模块级噪音属预期 |
| v12→v13 | logging 改为 skill_studio.py 自挂 StreamHandler（解决 uvicorn 无 root handler P1）、作用域收窄到单模块、验收改为触发真实路径 |
| v11→v12 | logging 改 `getLogger("app").setLevel(INFO)`（解决 uvicorn 下 basicConfig no-op P1）、抽 `_build_call_context` helper 并测试（锁住 dispatcher 组装路径 P1）、补发布前日志验收步骤 |
| v10→v11 | main.py 加 `basicConfig(INFO)` 落实日志保留、补 call_ctx 隔离自动化测试、收窄浅拷贝文案 |
| v9→v10 | call-scoped context 隔离（解决 tcid 竞态 P1）、统一 INFO 文案、日志保留前提写入 rollout |
| v8→v9 | 加 tool_call_id 关联键（解决同 skill 多次测试排障 P1）、诊断日志提升 INFO、helper 日志语义收窄说明、手工复现改 git switch - |
| v7→v8 | 终态日志统一归 helper 层（解决 timeout+ok 双记 P1）、executor 改 debug 诊断、timeout 测试 sleep 缩短、手工复现改临时分支、rollout 策略明确 |
| v6→v7 | 抽 `_run_tool_with_timeout` helper 绑定生产代码、timeout 测试直接调 helper、统一日志 key-value、观测口径明确 4 终态、手工 timeout 步骤可执行化、行号引用改函数级 |
| v5→v6 | 补 timeout 自动化测试、dispatcher 日志改 key-value、明确 settings 取法、手工 timeout 用例改用 mock slow |
| v4→v5 | 超时返回对齐现有 dispatcher、kill switch 冻结单一方案、timeout 日志补全 |
| v3→v4 | 超时对齐 TOOL_TIMEOUTS、run 状态语义修正、kill switch、日志字段 |
| v2→v3 | 身份策略改真实用户、deep_agent 硬拦、补测试+rollout |
| v1→v2 | 移除 batch_eval_skill + 评分 + 版本对比 |

## v1 范围

一个工具 `eval_skill`：用真实运行时执行一次 default 模式技能。

不做：batch、评分、版本对比、deep_agent、runtime_file_ids、前端。

## 工具定义

```python
{
    "name": "eval_skill",
    "description": "用真实运行时环境测试已创建的 default 模式技能（带 SQL 查询、知识库检索、参考文件读取等工具链）。不支持 deep_agent 模式。",
    "parameters": {
        "type": "object",
        "properties": {
            "test_input": {"type": "string", "description": "测试输入文本"},
        },
        "required": ["test_input"],
    },
}
```

## 执行器

```python
def _execute_eval_skill(args: dict, *, context: Any = None) -> str:
    settings = get_settings()

    # Kill switch
    if not settings.studio_eval_skill_enabled:
        return json.dumps({"ok": False, "error": "eval_skill 已临时禁用"})

    skill_id = (context or {}).get("created_skill_id")
    if not skill_id:
        return json.dumps({"ok": False, "error": "请先创建技能再测试"})

    test_input = str(args.get("test_input", "")).strip()
    if not test_input:
        return json.dumps({"ok": False, "error": "test_input 不能为空"})

    user_id = (context or {}).get("user_id", "system")
    tcid = (context or {}).get("_tool_call_id", "")
    start_ts = time.monotonic()

    try:
        with get_conn() as conn:
            version = fetch_one(conn,
                "SELECT * FROM skill_versions WHERE skill_id = %s AND is_published = 1 "
                "ORDER BY created_at DESC LIMIT 1", (skill_id,))
            if not version:
                return json.dumps({"ok": False, "error": "未找到已发布版本"})

            if (version.get("runtime_mode") or "default") == "deep_agent":
                return json.dumps({
                    "ok": False,
                    "error": "eval_skill 暂不支持 deep_agent 模式。请在 Chat 中手动测试。",
                })

            result = run_skill_sync(
                conn, skill_id=skill_id, version=dict(version),
                input_text=test_input, user_id=user_id, is_admin=False,
            )

        elapsed_ms = int((time.monotonic() - start_ts) * 1000)
        output = result.get("output") or ""
        truncated = len(output) > 4000

        # 诊断日志（非终态，终态由 helper 层统一记录）
        logger.info(
            "eval_skill_detail tcid=%s skill_id=%s run_id=%s "
            "elapsed_ms=%d truncated=%s output_chars=%d",
            tcid, skill_id, result.get("run_id"), elapsed_ms, truncated, len(output),
        )

        return json.dumps({
            "ok": True,
            "output": output[:4000],
            "truncated": truncated,
            "output_chars": len(output),
            "warnings": result.get("warnings", []),
            "runtime_mode": result.get("runtime_mode"),
            "run_id": result.get("run_id"),
        }, ensure_ascii=False)

    except Exception as exc:
        elapsed_ms = int((time.monotonic() - start_ts) * 1000)
        # 诊断日志（非终态，终态由 helper 层统一记录）
        logger.info(
            "eval_skill_detail tcid=%s skill_id=%s elapsed_ms=%d error=%s",
            tcid, skill_id, elapsed_ms, str(exc)[:200],
        )
        return json.dumps({
            "ok": False, "error": f"执行失败: {str(exc)[:300]}",
        }, ensure_ascii=False)
```

## 设计决策（全部冻结）

| 决策 | 选择 | 原因 |
|------|------|------|
| 用户身份 | 真实 user_id + is_admin=False | 尽量对齐当前用户在 default 模式下的真实运行可见性 |
| deep_agent | 执行器硬拦截 | 返回明确错误，prompt 引导去 Chat |
| 输出截断 | 4000 字符 + `truncated` + `output_chars` | 避免撑爆上下文 |
| kill switch | **工具仍注册，executor 返回"已禁用"** | 不动态改工具集，避免 prompt 和工具不一致 |
| 超时返回 | **保持现有 dispatcher 通用返回** `{"error": "工具执行超时"}` | 不改分发器，不引入 eval_skill 专属超时结构 |
| 终态日志 | **统一归 `_run_tool_with_timeout` helper** | executor 用 INFO 诊断，避免 timeout 后后台线程补打 ok/fail 造成双记 |
| 关联键 | **`tool_call_id`（`tc["id"]`）** | 复用 dispatcher 已有字段，日志字段名 `tcid`，唯一标识单次调用，解决同 skill 多次测试排障 |
| context 隔离 | **每次 tool call 浅拷贝 `tool_context`** | 避免 timeout 后后续 tool call 覆盖 `_tool_call_id` 导致诊断日志串号 |

## 超时

在 `TOOL_TIMEOUTS` 中新增：
```python
"eval_skill": 60,
```

从现有 dispatcher `generate()` 函数内的工具执行 try/except 块中抽出 `_run_tool_with_timeout` helper，dispatcher 改为调用该 helper。

**超时行为**：
- 60 秒后 helper 返回 `{"error": "工具执行超时"}` 给 LLM（通用格式，无 ok 字段）
- 后台 `run_skill_sync` 可能仍在继续，最终 general_runs 可能写 success 或 failed
- 前台超时 ≠ 后台 run 失败

### `_run_tool_with_timeout` helper

```python
# skill_studio.py — 新增 helper，位于 STUDIO_TOOL_EXECUTORS 之后

def _build_call_context(tool_context: dict, tool_call_id: str) -> dict:
    """Create a call-scoped shallow copy with _tool_call_id.

    Each tool invocation gets its own snapshot so timeout-ed background
    threads keep their original _tool_call_id even after the dispatcher
    moves on to the next tool call.
    """
    return {**tool_context, "_tool_call_id": tool_call_id}


async def _run_tool_with_timeout(
    executor,
    tool_name: str,
    tool_call_id: str,
    args: dict,
    context: dict,
    timeout_seconds: int | float,
    pool: ThreadPoolExecutor,
) -> str:
    """Execute a studio tool in a thread pool with timeout.

    Returns JSON string: tool result on success,
    {"error": "工具执行超时"} on timeout,
    {"error": "工具执行失败: ..."} on exception.

    This is the SINGLE source of truth for terminal-state logging.
    Executor functions use INFO-level diagnostic logs only (prefixed eval_skill_detail).

    tool_call_id is the per-invocation unique key for correlating
    terminal-state logs with executor diagnostic logs (especially
    when timeout fires and the background thread completes later).
    """
    loop = asyncio.get_running_loop()
    skill_id = context.get("created_skill_id", "")
    t0 = time.monotonic()
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(
                pool,
                partial(executor, args, context=context),
            ),
            timeout=timeout_seconds,
        )
        # Terminal-state log: success or business failure
        elapsed_s = time.monotonic() - t0
        try:
            ok = json.loads(result).get("ok", True)
        except (json.JSONDecodeError, AttributeError):
            ok = True
        logger.log(
            logging.INFO if ok else logging.WARNING,
            "%s tool_name=%s tcid=%s elapsed_s=%.1f skill_id=%s",
            "studio_tool_ok" if ok else "studio_tool_fail",
            tool_name, tool_call_id, elapsed_s, skill_id,
        )
        return result
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - t0
        logger.warning(
            "studio_tool_timeout tool_name=%s tcid=%s elapsed_s=%.1f limit_s=%d skill_id=%s",
            tool_name, tool_call_id, elapsed, timeout_seconds, skill_id,
        )
        return json.dumps({"error": "工具执行超时"}, ensure_ascii=False)
    except Exception as exc:
        logger.exception(
            "studio_tool_error tool_name=%s tcid=%s skill_id=%s error=%s",
            tool_name, tool_call_id, skill_id, type(exc).__name__,
        )
        return json.dumps(
            {"error": f"工具执行失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )
```

### dispatcher 改造

`generate()` 内工具执行分支替换为调用 helper：

```python
# 替换 generate() 中 executor 调用的 try/except asyncio.TimeoutError/Exception 块
configured = TOOL_TIMEOUTS.get(tc["name"], tool_timeout)
per_tool_timeout = (settings.llm_timeout_seconds + 10) if configured is None else configured
call_ctx = _build_call_context(tool_context, tc["id"])
result = await _run_tool_with_timeout(
    executor, tc["name"], tc["id"], tc["args"], call_ctx,
    per_tool_timeout, _TOOL_EXECUTOR_POOL,
)
```

改动范围：删掉 `generate()` 中工具执行的 try/except 块（~25 行），替换为 helper 调用 + call-scoped context。

**`_build_call_context` 仅隔离 `_tool_call_id`**：竞态只发生在 dispatcher 每轮写入不同的 `_tool_call_id`，浅拷贝足以隔离这个键。`tool_context` 中的 `_llm_messages` 等嵌套可变引用仍然共享，本方案不尝试对它们做完整 snapshot——eval_skill executor 只读取 `created_skill_id`、`user_id`、`_tool_call_id` 这几个标量键，不存在嵌套写入竞态。如果 `create_skill_from_chat` 成功后写入 `created_skill_id`，该写入发生在 helper 返回后、dispatcher 主循环中（写原 `tool_context`），不受拷贝影响。

## Kill Switch

**冻结方案**：工具始终注册在 `STUDIO_TOOLS` 中，executor 开头检查 flag。

```python
# config.py
studio_eval_skill_enabled: bool  # 默认 True

# get_settings() 构造
studio_eval_skill_enabled=os.getenv("STUDIO_EVAL_SKILL_ENABLED", "true").lower() in {"1", "true", "yes", "on"},
```

**行为**：
- flag=true → 正常执行
- flag=false → executor 返回 `{"ok": false, "error": "eval_skill 已临时禁用"}`
- LLM 看到错误后会告诉用户"测试功能暂不可用"
- prompt 不需要随 flag 变化（工具定义始终存在，LLM 仍知道有这个工具）

## `_STUDIO_SYSTEM_PROMPT` 改动

阶段 3 后新增：

```
### 阶段 3.5 — 验证（可选）

技能创建成功后，询问用户是否要测试效果。

如果用户同意且技能是 default 模式：
1. 从步骤 1.8 的样例输入构造 1 个测试输入
2. 调用 eval_skill 工具执行（真实运行时环境）
3. 展示执行结果，分析是否符合预期
4. 如果不满意，进入阶段 4 迭代优化

如果技能是 deep_agent 模式：
- 告诉用户"deep_agent 技能暂不支持对话内测试，请在 Chat 中手动调用测试"

验证是 opt-in 的，用户可以跳过。
```

阶段 4.3：

```
**4.3 修改后验证（default 模式）**
调用 update_skill_prompt 修改后，可以用 eval_skill 重新测试相同输入，
基于当前会话中的上一次结果进行人工比较。
```

## 改动清单

| 文件 | 具体改动 |
|------|---------|
| `skill_studio.py` | 新增 `_execute_eval_skill` 执行器函数（~50 行） |
| `skill_studio.py` | 新增 `_build_call_context` helper（~5 行）— call-scoped 浅拷贝 |
| `skill_studio.py` | 新增 `_run_tool_with_timeout` async helper（~40 行），从 dispatcher 内联 try/except 中提取 |
| `skill_studio.py` | `generate()` 工具执行分支替换为：`_build_call_context` + `_run_tool_with_timeout` 调用（净减 ~20 行） |
| `skill_studio.py` | `STUDIO_TOOLS` 追加 eval_skill 工具定义 |
| `skill_studio.py` | `STUDIO_TOOL_EXECUTORS` 追加 `"eval_skill": _execute_eval_skill` |
| `skill_studio.py` | `TOOL_TIMEOUTS` 追加 `"eval_skill": 60` |
| `skill_studio.py` | `_STUDIO_SYSTEM_PROMPT` 阶段 3.5 + 4.3 |
| `skill_studio.py` | 模块级 logger 配置：`setLevel(INFO)` + `StreamHandler` + `propagate=False`（~5 行，仅影响本模块） |
| `config.py` | Settings dataclass 新增字段 `studio_eval_skill_enabled: bool` |
| `config.py` | `get_settings()` 构造参数新增 `studio_eval_skill_enabled=os.getenv(...)` |
| `test_skill_studio_api.py` | 7 executor 单测（`TestEvalSkillExecutor` class） |
| `test_skill_studio_api.py` | 4 helper 终态测试（`TestRunToolWithTimeout`）+ 1 `_build_call_context` 单测（`TestBuildCallContext`）+ 1 端到端隔离测试（`TestCallContextIsolationE2E`） |

## 日志字段（冻结）

### 终态层（helper `_run_tool_with_timeout`，监控唯一数据源）

每次调用恰好产生 1 条终态日志，4 种前缀互斥：

| 前缀 | 级别 | 触发条件 | 字段 |
|------|------|---------|------|
| `studio_tool_ok` | INFO | executor 返回 `ok=true` | `tool_name=%s tcid=%s elapsed_s=%.1f skill_id=%s` |
| `studio_tool_fail` | WARNING | executor 返回 `ok=false` | `tool_name=%s tcid=%s elapsed_s=%.1f skill_id=%s` |
| `studio_tool_timeout` | WARNING | `asyncio.wait_for` 超时 | `tool_name=%s tcid=%s elapsed_s=%.1f limit_s=%d skill_id=%s` |
| `studio_tool_error` | ERROR | executor 抛未捕获异常 | `tool_name=%s tcid=%s skill_id=%s error=%s` |

**互斥保证**：helper 的 try/except 结构保证每次调用只走一个分支，只打一条日志。timeout 后后台线程可能继续运行，但 executor 的诊断日志前缀不同（`eval_skill_detail`），不参与终态计数。

**`ok` 字段语义**：helper 解析 executor 返回 JSON 的 `ok` 字段，缺失时 fallback 为 `true`。这反映的是**执行完成态**（代码跑完了没有），不是业务语义。对于 `confirm_requirements` 返回 `status=incomplete` 这类情况，helper 会记为 `studio_tool_ok`（工具执行成功），这是正确的——它没崩、没超时。监控按 `tool_name=eval_skill` 过滤后，`ok`/`fail` 的业务含义才明确。

### 诊断层（executor `_execute_eval_skill`，INFO 级）

前缀 `eval_skill_detail`，用于排障时查看 executor 内部细节。**INFO 级，通过模块自挂 StreamHandler 保证输出**：

| 字段 | 格式 | 说明 |
|------|------|------|
| `tcid` | `tcid=%s` | tool_call_id，与终态日志的关联键 |
| `skill_id` | `skill_id=%s` | 技能 ID |
| `run_id` | `run_id=%s` | general_runs ID（成功时） |
| `elapsed_ms` | `elapsed_ms=%d` | executor 内部耗时 |
| `truncated` | `truncated=%s` | 输出是否截断（成功时） |
| `output_chars` | `output_chars=%d` | 原始输出长度（成功时） |
| `error` | `error=%s` | 错误信息（失败时） |

### timeout 后的排障关联

当 `studio_tool_timeout tcid=call-42` 出现时：
1. 按 `tcid=call-42` grep 诊断日志
2. 如果找到 `eval_skill_detail tcid=call-42`，说明后台线程最终完成了——看 `run_id` 和 `elapsed_ms` 判断是否正常
3. 如果没有 `eval_skill_detail`，说明后台线程也挂了（罕见，通常 DB 连接或进程级问题）

同一 skill 的多次测试会有不同的 `tcid`（来自 LLM 的 tool_call_id），不会混淆。

## 测试计划

### 后端单测（`tests/unit/test_skill_studio_api.py`）

| 测试 | mock 方式 | 预期 |
|------|----------|------|
| `test_eval_no_skill` | context 无 created_skill_id | "请先创建技能" |
| `test_eval_empty_input` | test_input="" | "不能为空" |
| `test_eval_deep_agent` | version.runtime_mode="deep_agent" | "暂不支持" |
| `test_eval_success` | mock run_skill_sync 返回正常 | ok=true + output |
| `test_eval_truncation` | mock output 5000 字符 | truncated=true, output_chars=5000 |
| `test_eval_disabled` | settings.studio_eval_skill_enabled=False | "已临时禁用" |
| `test_eval_exception` | mock run_skill_sync 抛异常 | ok=false + error |

### 超时测试（自动化，直接调生产 helper）

测试直接调用 `_run_tool_with_timeout`（生产代码），注入 slow executor 触发超时：

```python
# test_skill_studio_api.py
class TestRunToolWithTimeout(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_returns_error_and_logs(self):
        """Slow executor → _run_tool_with_timeout returns generic error + structured log."""
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def slow_executor(args, *, context=None):
            import time; time.sleep(1)  # 刚好超过 timeout_seconds=0.2
            return json.dumps({"ok": True})

        pool = ThreadPoolExecutor(max_workers=1)

        with self.assertLogs("app.api.v1.skill_studio", level="WARNING") as cm:
            result = await _run_tool_with_timeout(
                slow_executor, "eval_skill", "call-t1", {}, {"created_skill_id": "sk-test"},
                timeout_seconds=0.2, pool=pool,
            )

        parsed = json.loads(result)
        self.assertIn("error", parsed)
        self.assertIn("超时", parsed["error"])
        self.assertTrue(any("studio_tool_timeout" in line for line in cm.output))
        self.assertTrue(any("call-t1" in line for line in cm.output))
        self.assertTrue(any("sk-test" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_success_logs_terminal_state(self):
        """Normal executor → _run_tool_with_timeout logs studio_tool_ok."""
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def ok_executor(args, *, context=None):
            return json.dumps({"ok": True, "output": "hello"})

        pool = ThreadPoolExecutor(max_workers=1)

        with self.assertLogs("app.api.v1.skill_studio", level="INFO") as cm:
            result = await _run_tool_with_timeout(
                ok_executor, "eval_skill", "call-ok1", {}, {"created_skill_id": "sk-1"},
                timeout_seconds=5, pool=pool,
            )

        self.assertEqual(json.loads(result)["ok"], True)
        self.assertTrue(any("studio_tool_ok" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_fail_logs_terminal_state(self):
        """Executor returning ok=false → _run_tool_with_timeout logs studio_tool_fail."""
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def fail_executor(args, *, context=None):
            return json.dumps({"ok": False, "error": "no version"})

        pool = ThreadPoolExecutor(max_workers=1)

        with self.assertLogs("app.api.v1.skill_studio", level="WARNING") as cm:
            result = await _run_tool_with_timeout(
                fail_executor, "eval_skill", "call-f1", {}, {},
                timeout_seconds=5, pool=pool,
            )

        self.assertEqual(json.loads(result)["ok"], False)
        self.assertTrue(any("studio_tool_fail" in line for line in cm.output))
        pool.shutdown(wait=False)

    async def test_exception_returns_error_and_logs(self):
        """Failing executor → _run_tool_with_timeout returns error + structured log."""
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _run_tool_with_timeout

        def bad_executor(args, *, context=None):
            raise RuntimeError("boom")

        pool = ThreadPoolExecutor(max_workers=1)

        with self.assertLogs("app.api.v1.skill_studio", level="ERROR") as cm:
            result = await _run_tool_with_timeout(
                bad_executor, "eval_skill", "call-e1", {}, {},
                timeout_seconds=5, pool=pool,
            )

        parsed = json.loads(result)
        self.assertIn("error", parsed)
        self.assertIn("RuntimeError", parsed["error"])
        self.assertTrue(any("studio_tool_error" in line for line in cm.output))
        pool.shutdown(wait=False)
```

这 4 条测试覆盖 helper 的全部终态分支：
1. **success → `studio_tool_ok`**：executor 返回 ok=true，helper 打 INFO 级终态日志
2. **fail → `studio_tool_fail`**：executor 返回 ok=false，helper 打 WARNING 级终态日志
3. **timeout → `studio_tool_timeout`**：slow executor 触发超时，helper 打 WARNING 级终态日志 + skill_id
4. **exception → `studio_tool_error`**：executor 抛异常，helper 打 ERROR 级终态日志

不依赖真实 skill / DB / LLM，每条 < 1s 完成。

### call_ctx 隔离测试

**层 1：`_build_call_context` 单测**（验证生产 helper 的隔离语义）

```python
class TestBuildCallContext(unittest.TestCase):
    def test_isolates_tool_call_id_without_mutating_base(self):
        from app.api.v1.skill_studio import _build_call_context

        base = {"created_skill_id": "sk-1", "user_id": "u-1"}
        ctx1 = _build_call_context(base, "call-1")
        ctx2 = _build_call_context(base, "call-2")

        # Each copy has its own tcid
        self.assertEqual(ctx1["_tool_call_id"], "call-1")
        self.assertEqual(ctx2["_tool_call_id"], "call-2")
        # Base not mutated
        self.assertNotIn("_tool_call_id", base)
        # Shared keys still accessible
        self.assertEqual(ctx1["created_skill_id"], "sk-1")
```

**层 2：端到端组合测试**（验证 timeout 后后台线程仍持有原始 tcid）

```python
class TestCallContextIsolationE2E(unittest.IsolatedAsyncioTestCase):
    async def test_timeout_then_next_call_preserves_original_tcid(self):
        import asyncio
        from concurrent.futures import ThreadPoolExecutor
        from app.api.v1.skill_studio import _build_call_context, _run_tool_with_timeout

        captured_tcids = []

        def capturing_executor(args, *, context=None):
            import time; time.sleep(0.5)
            captured_tcids.append(context.get("_tool_call_id"))
            return json.dumps({"ok": True})

        def fast_executor(args, *, context=None):
            captured_tcids.append(context.get("_tool_call_id"))
            return json.dumps({"ok": True})

        pool = ThreadPoolExecutor(max_workers=2)
        base_context = {"created_skill_id": "sk-1"}

        # Simulate dispatcher: call _build_call_context then _run_tool_with_timeout
        ctx1 = _build_call_context(base_context, "call-FIRST")
        await _run_tool_with_timeout(
            capturing_executor, "eval_skill", "call-FIRST", {}, ctx1,
            timeout_seconds=0.1, pool=pool,
        )

        ctx2 = _build_call_context(base_context, "call-SECOND")
        await _run_tool_with_timeout(
            fast_executor, "eval_skill", "call-SECOND", {}, ctx2,
            timeout_seconds=5, pool=pool,
        )

        await asyncio.sleep(0.8)
        self.assertIn("call-FIRST", captured_tcids)
        self.assertIn("call-SECOND", captured_tcids)
        pool.shutdown(wait=True)
```

两层测试共同覆盖：
1. **层 1** 锁住生产 `_build_call_context` 的隔离语义（不变异 base、每次拷贝独立）
2. **层 2** 验证 timeout 后后台线程仍持有原始 tcid，且不被后续调用覆盖

### 手工验收

| # | 场景 | 预期 |
|---|------|------|
| 1 | data_source 真实测试 | 返回含 SQL 查询结果的 output |
| 2 | reference 真实测试 | 返回引用参考文件的 output |
| 3 | 未创建时调用 | "请先创建技能" |
| 4 | opt-in | AI 询问是否测试 |
| 5 | 修改后验证 | update → eval_skill → 新结果 |
| 6 | deep_agent 拦截 | "暂不支持" + 引导 Chat |
| 7 | kill switch | flag=false → "已临时禁用" |
| 8 | 超时 | 见下方「手工 timeout 复现步骤」 |

**手工 timeout 复现步骤**：

```bash
# 1. 创建临时分支，隔离改动
git checkout -b test/eval-timeout

# 2. skill_studio.py 修改（2 处）
#    a. TOOL_TIMEOUTS["eval_skill"] = 3（改为 3 秒）
#    b. _execute_eval_skill 中 run_skill_sync 调用前加 import time; time.sleep(5)

# 3. 启动 dev server
cd backend && uvicorn app.main:app --reload

# 4. 在 AI Create 中创建一个 default 技能，触发 eval_skill
# 5. 预期：3 秒后 LLM 收到 {"error": "工具执行超时"}，日志出现 studio_tool_timeout

# 6. 验证完毕后恢复（回到之前的分支，不假设 main）
git switch -
git branch -D test/eval-timeout
```

## Rollout 策略

**全量发布**：`STUDIO_EVAL_SKILL_ENABLED` 默认 `true`。
理由：eval_skill 已在 `FEATURE_SKILL_STUDIO` 总开关后面（Studio 本身是 feature-gated），不需要再嵌套一层灰度。flag 仅用于紧急止损。

**日志保留（代码改动）**：uvicorn 的默认 dictConfig 只给 `uvicorn.*` logger 挂 handler，root logger 和 `app.*` 命名空间没有 handler。单设 level 无效（消息放行后无处输出），`basicConfig()` 在某些 uvicorn 版本下也不可靠。

本次在 `skill_studio.py` 模块级（现有 `logger = logging.getLogger(__name__)` 之后）自挂 handler：

```python
# skill_studio.py — 现有 logger 定义之后
logger.setLevel(logging.INFO)
logger.propagate = False  # 无条件：不向 root 传播，避免任何情况下双输出
if not logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logger.addHandler(_handler)
```

**原理**：
- `setLevel(INFO)` — 放行 INFO 及以上消息
- `propagate = False` — **无条件设置**，即使外部已挂 handler 也不向 root 冒泡，消除所有重复输出风险
- `StreamHandler()` — 输出到 stderr（与 uvicorn 默认一致）
- `if not logger.handlers` — 防止 reload/重复导入时重复挂 handler
- **仅影响 `app.api.v1.skill_studio` 这一个模块**，不改变其他 `app.*` logger 的行为

**模块级噪音**：本模块已有少量非 eval_skill 的 INFO 日志（如文件预览跳过告警），开启后会一并输出。这属于预期行为——量很小（Studio 请求频率低），且有助于整体 Studio 排障。如果后续噪音增长需收窄，可拆 `app.api.v1.skill_studio.eval` 子 logger，当前不做。

**发布前验证步骤**：
```bash
# 1. 启动 dev server
cd backend && uvicorn app.main:app --reload 2>&1 | tee /tmp/studio.log &

# 2. 在 AI Create 中创建一个 default 技能，然后触发 eval_skill
#    （阶段 3.5 会自动询问是否测试，回答"是"即可）

# 3. 检查 stderr 日志，至少出现以下两条之一：
grep "studio_tool_ok\|studio_tool_fail\|studio_tool_timeout" /tmp/studio.log
# 预期：至少 1 行（终态日志）

# 4. 可选：检查诊断日志
grep "eval_skill_detail" /tmp/studio.log
# 预期：至少 1 行（含 tcid、skill_id、run_id）

# 5. 如果步骤 3 无输出，handler 配置有问题，不能上线
```

## 回滚

| 故障 | 操作 | 速度 |
|------|------|------|
| 快速止损 | `STUDIO_EVAL_SKILL_ENABLED=false` + 重启 | ~1 分钟 |
| 彻底移除 | git revert + 重启 | ~5 分钟 |

## 上线后观测

### 终态数据源

所有监控指标**仅**从 `_run_tool_with_timeout` 的终态日志采集（4 种前缀互斥，每次调用恰好 1 条）。
executor 的 `eval_skill_detail` INFO 诊断日志**不参与**监控计数（前缀不同，不会被终态统计误收）。两层日志均通过模块自挂的 StreamHandler 输出，不依赖 root logger 或 uvicorn 的 handler 配置。

### 指标口径

**总调用次数** = `studio_tool_ok` + `studio_tool_fail` + `studio_tool_timeout` + `studio_tool_error`（均过滤 `tool_name=eval_skill`）

**成功率** = `studio_tool_ok` / 总调用次数（用户可见成功占比）

| 指标 | 采集来源 | 阈值 |
|------|---------|------|
| 总调用次数 | 四种前缀之和 | 观察 |
| 成功率 | `studio_tool_ok` / 总调用次数 | < 70% → 排查 |
| 平均耗时 | `studio_tool_ok` 日志中 `elapsed_s` | > 30s → 排查 |
| 超时率 | `studio_tool_timeout` / 总调用次数 | > 20% → 排查 |
| 异常率 | `studio_tool_error` / 总调用次数 | > 5% → 排查 |
