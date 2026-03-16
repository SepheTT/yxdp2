# AI Create 真实评测工具 v5（定版）

> 状态：待实现（四轮 Codex 评审）
> 创建：2026-03-16
> 目标：v1 只做"单次真实运行验证"

## 修订历史

| 版本 | 核心修订 |
|------|---------|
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

        logger.info(
            "eval_skill skill_id=%s run_id=%s elapsed_ms=%d ok=true "
            "truncated=%s output_chars=%d",
            skill_id, result.get("run_id"), elapsed_ms, truncated, len(output),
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
        logger.warning(
            "eval_skill skill_id=%s elapsed_ms=%d ok=false error=%s",
            skill_id, elapsed_ms, str(exc)[:200],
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

## 超时

在 `TOOL_TIMEOUTS` 中新增：
```python
"eval_skill": 60,
```

复用现有 dispatcher 机制（L1587-L1608）。

**超时行为**：
- 60 秒后 dispatcher 返回 `{"error": "工具执行超时"}` 给 LLM（通用格式，无 ok 字段）
- 后台 `run_skill_sync` 可能仍在继续，最终 general_runs 可能写 success 或 failed
- 前台超时 ≠ 后台 run 失败

**dispatcher 超时日志**：现有 L1605-L1608 已记录 `tool name + elapsed + limit`。为支持 eval_skill 的结构化观测，**在 dispatcher 超时分支补充 skill_id**：

```python
# 现有 L1605-L1608 改为：
logger.warning(
    "Studio tool %s timed out after %.1fs (limit=%ds) skill_id=%s",
    tc["name"], elapsed, per_tool_timeout,
    tool_context.get("created_skill_id", ""),
)
```

这是 dispatcher 层唯一需要的改动。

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
| `skill_studio.py` | eval_skill 工具定义 + 执行器（~50 行） |
| `skill_studio.py` | `STUDIO_TOOLS` 追加 eval_skill 定义 |
| `skill_studio.py` | `STUDIO_TOOL_EXECUTORS` 追加 eval_skill 执行器 |
| `skill_studio.py` | `TOOL_TIMEOUTS` 追加 `"eval_skill": 60` |
| `skill_studio.py` | dispatcher 超时日志补 skill_id（L1605-1608，改 1 行） |
| `skill_studio.py` | `_STUDIO_SYSTEM_PROMPT` 阶段 3.5 + 4.3 |
| `config.py` | `studio_eval_skill_enabled: bool = True` |

## 日志字段（冻结）

### executor 层（成功/失败）

| 字段 | 说明 |
|------|------|
| `eval_skill` | 固定前缀 |
| `skill_id` | 技能 ID |
| `run_id` | general_runs ID（成功时） |
| `elapsed_ms` | 耗时 |
| `ok` | true/false |
| `truncated` | 输出是否截断（成功时） |
| `output_chars` | 原始输出长度（成功时） |
| `error` | 错误信息（失败时） |

### dispatcher 层（超时）

| 字段 | 说明 |
|------|------|
| 工具名 | eval_skill |
| elapsed | 实际耗时 |
| limit | 60 |
| skill_id | 技能 ID（从 tool_context 取） |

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

### 超时测试

dispatcher 级超时发生在 `asyncio.wait_for`（L1597），无法在 executor 单测中覆盖。

**处理方式**：手工验收 + 上线观测。
- 手工：临时将 `TOOL_TIMEOUTS["eval_skill"]` 改为 2 秒，验证超时返回结构正确
- 上线后：监控 dispatcher 超时日志中 `tool_name=eval_skill` 的条目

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
| 8 | 超时 | TOOL_TIMEOUTS 临时改 2s → 返回"工具执行超时" |

## 回滚

| 故障 | 操作 | 速度 |
|------|------|------|
| 快速止损 | `STUDIO_EVAL_SKILL_ENABLED=false` + 重启 | ~1 分钟 |
| 彻底移除 | git revert + 重启 | ~5 分钟 |

## 上线后观测

| 指标 | 采集来源 | 阈值 |
|------|---------|------|
| 调用次数 | executor 日志 `eval_skill` | 观察 |
| 成功率 | executor 日志 `ok=true/false` | < 70% → 排查 |
| 平均耗时 | executor 日志 `elapsed_ms` | > 30s → 排查 |
| 超时率 | dispatcher 日志 `timed out` + `eval_skill` | > 20% → 排查 |
