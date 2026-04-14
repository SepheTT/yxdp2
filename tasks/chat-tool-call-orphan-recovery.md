# Plan: Chat Tool Call Orphan Recovery v5（契约冻结 + 跨平台演练）

> v4→v5 收口契约级漂移：`general_run_events` rollback SQL 用正确列名 `payload_json`、staging drill 改 Python 生成时间跨平台、repair 窗口冻结为单一值、测试用例数统一 20、`system_settings_service` API 明确、`rollback_recovery.py --disable-layer1` 写进契约。

## 0.1 v5 对 v4 评审的响应

| Codex 反馈（v4 评审） | v5 处理 |
|---|---|
| **P1 rollback SQL 列名错**（`payload LIKE` → 实际列是 `payload_json`，见 `database_pg.py:614`、`general_run_event_service.py:33`） | §10.3 改为 `payload_json LIKE` 粗取 + Python `json.loads` 精确按 `error_stage='startup_interrupted'` 过滤，删除时按 `event_id` 主键 |
| **P1 staging drill 用 BSD date** (`date -u -v-10M`) 跨 Linux 容器不可用 | §13.1 改用 Python `python -c` 生成 ISO cutoff，跨平台 |
| **P1 repair 窗口矛盾**（§11 `[tc - 5min, tc + 2h]` vs §16 "直接写 1h"） | 冻结为 **`[tc - 5min, tc + 1h]`** 单一真相源；§11、§16、§8 测试、§12 验收同步修齐 |
| **P2 测试数不一致**（改动清单 19 vs 用例表/验收 20）| 全文统一 **20 用例** |
| **P2 `--disable-layer1` 缺契约** | §10.3 usage 块补完整参数；行为定义：只写 `system_settings.chat_orphan_startup_kill_disabled=true`，不触动其他数据 |
| **P2 字节级一致验收过严** | §13.2 改为逻辑一致清单（四处受影响表各自断言） |
| **P2 `system_settings_service.get/set` API 不存在** | §7.3、§9.2 改用实际 API `_read_setting`/`_write_setting`（`system_settings_service.py:103/118`），并注明这是 module-private helper — 实现时若需对外接口，在 service 内新增 `get_setting`/`set_setting` 公共 wrapper |

## 0.2 v4 对 v3 评审的响应

| Codex 反馈（v3 评审） | v4 处理 |
|---|---|
| **P1 rollback runbook 不可执行**（外部脚本拿不到 TEMP TABLE；删除后读不到 `_recovery.original_status`） | §10 重写：`backend/scripts/rollback_recovery.py` **先读数据快照到内存 → 持久化到 audit 文件 → 事务内删除+恢复+重算**。脚本列入改动清单 (§6 #12) |
| **P1 Layer 1 缺 `general_run_events` 失败事件** | §7.3 `startup_kill_chat_source_runs` 伪代码对齐 `janitor` 模式 (`general_task_service.py:268`)：UPDATE 后必须 `append_general_run_event(..., event_type="failed", payload={"error_stage":"startup_interrupted"})`。测试 §8 #19 显式验证 |
| **P1 kill switch 持久化载体未定** | §9.2 明确落到 `system_settings` 表（表定义 `database_pg.py:207`，service `system_settings_service.py`），key = `chat_orphan_startup_kill_disabled`。不再保留"倾向 DB 或文件"开放问题 |
| **P2 Layer 1 仍用 LIKE 判断 source** | §7.3 改为两阶段：`status IN ('queued','running')` 粗取 → `json.loads(options_json)` 精确看 `source='chat_tool'` |
| **P2 验收 SQL 用 `NOW()-INTERVAL`**（`started_at` 是 String）| §12 改为 Python 预算 ISO cutoff 再字符串比较 |
| **P2 Layer 3 职责漂移** | §4 Layer 3 文案收窄为"仅对可映射到 chat tool_call 的 stale run 做 chat 收敛" |
| **缺失：staging 演练步骤** | 新增 §13 完整演练脚本（Layer 1 误杀、回滚、repair 三链） |
| **缺失：`rollback_recovery.py` 职责边界** | §10.3 + §6 #12 明确交付项 |

---

## 1. 问题陈述

用户在 chat 中调用 `run_skill`，backend 进程在执行中重启（热重载 / 部署 / crash / OOM）：
- `chat_messages` 留下 `tool_call_id=X, tool_result_json=NULL`
- `general_runs` 留下 `status='running'`（进程已死）
- 前端 GET session → adapter 渲染 `state="call"` → **UI 永久卡在"执行中"**（或等 2h janitor）

**昨天实测**：session `037ff825-50cd-4b0e-b54f-3c4eb0f54d7e`，因 uvicorn `--reload` 打断；手动 DELETE 才解除。

**既有机制不够**：
- `_recover_pinned_skill_pending_tool_results()`（`chat.py:353`）只覆盖 `session_type='pinned_skill'`
- `janitor_cleanup_stale_general_runs()`（`general_task_service.py:214`）默认 2h 超时 + 不回写 chat_messages
- 普通 chat 会话无主动判死路径

---

## 2. 部署假设（显式）

**当前目标生产拓扑**：单机、单实例、backend 单 worker、维护窗口 stop-then-start。

**依据**：`docker-compose.yml:34`、`backend/Dockerfile:30`（无 `--workers`）、`tasks/production-deployment-plan-v3.3.md:93,94,97`

**原则**：
- 依赖单实例假设的逻辑（Layer 1 判死、Layer 4 兜底）走 kill switch
- 多实例安全的逻辑（Layer 2/3）默认开
- 所有判死只影响 `options_json.source='chat_tool'` 的 run，**绝不误伤** review workflow / 定时任务 / Skill Studio 测试

---

## 3. 范围定义

### 3.1 In-scope

- run_skill 精确恢复（`tool_call_id ↔ general_runs`）
- 启动期判死（Layer 1）+ 完整审计（补 `general_run_events` 失败事件）
- progress 映射精确化（`_build_session_run_progress_by_tool_call`）
- 状态三方一致：`chat_messages.tool_result` / `general_runs.status` / `general_run_events` / `runProgress`
- 旧数据 repair 脚本（`repair_orphan_tool_calls.py`）
- 完整 rollback runbook + `rollback_recovery.py`
- kill switch 持久化到 `system_settings`
- Staging 演练剧本

### 3.2 Out-of-scope

- 真续跑 / executor 改动（heartbeat / lease） / LangGraph PostgresSaver / pinned_skill 专用恢复改动 / 前端渲染改动 / `blocked` 状态处理（`general_task_service.py:1022` 仅写 success/failed）

---

## 4. 方案架构（四层）

```
┌────────────────────────────────────────────────────────────────────┐
│ Layer 1: 启动期判死（单实例前提；默认开，阈值自动熔断）              │
│  进程启动 → 扫 chat-sourced running/queued run                      │
│  → UPDATE failed + error_stage='startup_interrupted'                │
│  → append_general_run_event(event_type='failed')  【v4 新增】        │
│  → 调用 Layer 2 reconcile 写 interrupted tool_result                │
│  阈值熔断：触发时写 system_settings 持久化关闭 kill switch           │
└────────────────────────────────────────────────────────────────────┘
┌────────────────────────────────────────────────────────────────────┐
│ Layer 2: GET session 精确收敛（多实例安全）                         │
│  tool_call_id ↔ general_runs 两阶段匹配                             │
│  status=success/failed → 回写真实 output/error_text                │
│  status=running/queued → 不处理（Layer 1 已负责或执行中）           │
└────────────────────────────────────────────────────────────────────┘
┌────────────────────────────────────────────────────────────────────┐
│ Layer 3: janitor 扩展（多实例安全）                                 │
│  仅对可映射到 chat tool_call 的 stale run                           │
│  做 chat_messages 收敛；不扩展到非 chat 源                           │
└────────────────────────────────────────────────────────────────────┘
┌────────────────────────────────────────────────────────────────────┐
│ Layer 4: 年龄兜底（单实例，kill switch 默认关）                     │
│  session_type='chat' 且无 general_run 关联的 orphan                 │
└────────────────────────────────────────────────────────────────────┘
```

### 4.1 状态收敛规则

| `general_run.status` | 要求的 `tool_result` | `general_run_events` 终态事件 | 收敛路径 |
|---|---|---|---|
| success | 存在，含 output + artifact_metas | 已有（正常路径写入） | Layer 2 |
| failed | 存在，含 error | 已有 | Layer 2 |
| running（上一进程遗留） | → 应被 Layer 1 终态化 | Layer 1 追加 `failed` event | Layer 1 |
| running（当前进程执行中）| 不强制 | 正常事件流 | — |

**单向写入**：`general_runs + events → tool_result`

---

## 5. 数据模型与关联

### 5.1 零 schema 变更

`general_runs.options_json` 新增两字段：
```jsonc
{
  "chat_session_id": "...",     // v2 已有
  "source": "chat_tool",         // v3 新增：Layer 1 过滤
  "tool_call_id": "call_..."     // v3 新增：精确关联
}
```

### 5.2 两阶段匹配（统一替换所有 LIKE）

**通用模板**（Layer 1/2/3 共用）：

```python
def _fetch_by_options_json(conn, *, base_sql: str, base_params: tuple,
                            required_keys: dict) -> list[dict]:
    """两阶段：SQL 粗取 (base_sql) → Python 侧 json.loads 精确匹配 required_keys。"""
    candidates = fetch_all(conn, base_sql, base_params)
    out = []
    for row in candidates:
        try:
            opts = json.loads(row.get("options_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if all(opts.get(k) == v for k, v in required_keys.items()):
            out.append(row)
    return out
```

**Layer 1 粗取**：`WHERE status IN ('queued','running') AND options_json LIKE '%"source": "chat_tool"%'`（LIKE 只做粗筛不是契约，真正判定用 json.loads）

**Layer 2 粗取**：按 `chat_session_id` LIKE 缩小，再精确匹配 `tool_call_id`

---

## 6. 改动点清单

| # | 文件 | 改动 | 行数 |
|---|---|---|---|
| 1 | `backend/app/api/v1/chat.py` (~L2102) | `tool_context_for_call` 加 `_tool_call_id`、`_source` | 5 |
| 2 | `backend/app/llm/chat_tools.py` (~L395) | `execute_run_skill` 读 context 写入 `options_json` | 10 |
| 3 | `backend/app/services/chat_service.py` | 新增 `reconcile_tool_result_from_general_run()` + 两阶段匹配 helper | 130 |
| 4 | `backend/app/services/chat_service.py` | 新增 `startup_kill_chat_source_runs()`（含 append_event + system_settings 熔断） | 110 |
| 5 | `backend/app/main.py` | startup hook 调 Layer 1（先读 `system_settings` 判 disabled） | 15 |
| 6 | `backend/app/services/general_task_service.py` (L214) | janitor 扩展：标记 failed + event 后调 reconcile | 20 |
| 7 | `backend/app/api/v1/chat.py` (L353/295) | (a) `_reconcile_generic_chat_tool_calls` (session_type 过滤); (b) `_build_session_run_progress_by_tool_call` 精确映射（tool_call_id 优先，unkeyed 回退时间顺序）| 60 |
| 8 | `backend/app/services/chat_service.py` | Layer 4 `_reconcile_orphan_tool_calls_by_age`（kill switch 保护） | 50 |
| 9 | `backend/app/core/config.py` | 新增 4 个环境变量 | 15 |
| 10 | 观测 | 结构化日志 + 进程内计数 + 阈值判定 + system_settings 写入 | 35 |
| 11 | `backend/scripts/repair_orphan_tool_calls.py`（**新交付物**） | 一次性修复旧数据（§11） | 120 |
| 12 | `backend/scripts/rollback_recovery.py`（**新交付物**） | 误操作回滚（§10.3） | 150 |
| 13 | `backend/tests/unit/test_chat_orphan_recovery.py`（新建） | 20 用例（见 §8） | 500 |
| 14 | `backend/scripts/staging_drill.sh`（**新交付物**） | Staging 演练脚本（§13） | 100 |

**合计**：~1300 行（含测试/脚本）。核心后端逻辑 ~410 行。

---

## 7. 核心实现细节

### 7.1 `reconcile_tool_result_from_general_run`（Layer 1/2/3 共用）

（结构同 v3，精简略去。核心：读匹配 run → 按 status 构造 payload → 加 `_recovery` 元信息 → `append_tool_result_if_absent` 幂等写入。）

`_recovery` 元信息必须含：
```jsonc
{
  "recovered_by": "layer1_startup" | "layer2_get_session" | "layer3_janitor" | "layer4_age" | "repair_script",
  "run_id": "...",
  "original_status": "success" | "failed" | "running" | "queued",
  "recovered_at": "2026-04-15T...",
  "original_options_snapshot": "{...}"  // v4：完整 options_json 快照，rollback 要用
}
```

**`original_options_snapshot`** 是 v4 新增字段 —— rollback 时要恢复 `general_runs.status` 为 `running`，但也可能需要回放 options（防御）。持久化一次，不占多少空间。

### 7.2 `max(seq)+1` 的 seq 分配

```sql
SELECT COALESCE(MAX(seq), 0) + 1 AS next FROM chat_messages WHERE session_id = %s
```

恢复的 tool_result 排列表末尾，adapter 靠 `tool_call_id` 配对（不靠邻接），前端渲染无影响。

### 7.3 `startup_kill_chat_source_runs`（Layer 1）

**开关判定顺序（v5 契约）**：main.py startup hook 调用本函数前，**先检查环境变量 `chat_orphan_startup_kill_enabled`**（默认 `true`，运维紧急关闭入口）；若为 `false`，startup hook 直接跳过、不调用本函数。本函数内部**再检查 `system_settings.chat_orphan_startup_kill_disabled`**（运行时熔断覆盖，由阈值触发时自写）。两个开关是串联关系（`env AND NOT persisted_disabled`），任意一个关闭即不执行判死。

```python
# main.py startup hook（伪代码）
if settings.chat_orphan_startup_kill_enabled:
    with get_conn() as conn:
        result = startup_kill_chat_source_runs(
            conn,
            max_kill=settings.chat_orphan_startup_kill_max,  # v5: 显式传入，避免默认值锁死
        )
        logger.info(f"layer1_startup_kill: {result}")
else:
    logger.info("layer1_startup_kill: skipped (env disabled)")


def startup_kill_chat_source_runs(conn, *, max_kill: int = 500) -> dict:
    """Layer 1: kill chat-sourced runs that the previous process left running.
    Safe under SINGLE-INSTANCE assumption.
    """
    # 0) 检查 system_settings 里的运行时熔断标记
    # v5: 使用 module-private helper（若改造为公共接口，在 service 内新增 get_setting/set_setting wrapper）
    from app.services import system_settings_service as sss
    raw = sss._read_setting(conn, "chat_orphan_startup_kill_disabled")
    disabled = bool((raw or {}).get("value")) if isinstance(raw, dict) else bool(raw)
    if disabled:
        logger.warning("Layer 1 startup_kill: disabled via system_settings, skipping")
        return {"skipped": True}
    
    # 1) 两阶段粗取 → json.loads 精确筛选
    rough = fetch_all(conn, """
        SELECT run_id, options_json, started_at, scheduled_task_id
        FROM general_runs
        WHERE status IN ('queued', 'running')
          AND options_json LIKE '%"source": "chat_tool"%'
          AND parent_run_id IS NULL
    """)
    candidates = []
    for row in rough:
        try:
            opts = json.loads(row["options_json"] or "{}")
        except (json.JSONDecodeError, TypeError):
            continue
        if opts.get("source") != "chat_tool":
            continue
        candidates.append((row, opts))
    
    # 2) 阈值熔断 → 持久化关闭 kill switch
    if len(candidates) > max_kill:
        logger.error(
            f"Layer 1 startup_kill: {len(candidates)} candidates exceed threshold "
            f"{max_kill}. Auto-disabling via system_settings."
        )
        sss._write_setting(
            conn,
            "chat_orphan_startup_kill_disabled",
            {"value": True, "reason": "startup_kill_threshold_exceeded"},
            updated_by="system:startup_kill_threshold",
        )
        conn.commit()
        return {"aborted": True, "count": len(candidates)}
    
    # 3) 逐条处理
    now = utc_now_iso()
    killed, reconciled, errors = 0, 0, 0
    for row, opts in candidates:
        run_id = row["run_id"]
        try:
            # 3a) UPDATE general_runs
            execute(conn, """
                UPDATE general_runs
                SET status='failed',
                    error_stage='startup_interrupted',
                    error_text=COALESCE(error_text, 'backend restarted during execution'),
                    ended_at=%s
                WHERE run_id=%s AND status IN ('queued','running')
            """, (now, run_id))
            
            # 3b) 【v4 新增】补失败事件 — 与 janitor 模式对齐
            append_general_run_event(
                conn, run_id,
                event_type="failed",
                status="error",
                label="进程重启中断",
                detail="backend restarted during execution (startup_interrupted)",
                payload={
                    "error_stage": "startup_interrupted",
                    "tool_call_id": opts.get("tool_call_id"),
                    "chat_session_id": opts.get("chat_session_id"),
                },
            )
            killed += 1
            
            # 3c) 回写 chat tool_result（若能关联 tool_call）
            tool_call_id = opts.get("tool_call_id")
            session_id = opts.get("chat_session_id")
            if tool_call_id and session_id:
                tool_row = fetch_one(conn, """
                    SELECT tool_name FROM chat_messages
                    WHERE session_id=%s AND tool_call_id=%s AND message_type='tool_call'
                """, (session_id, tool_call_id))
                if tool_row:
                    outcome = reconcile_tool_result_from_general_run(
                        conn, session_id=session_id, tool_call_id=tool_call_id,
                        tool_name=tool_row["tool_name"],
                        recovered_by="layer1_startup",
                    )
                    if outcome in ('success_recovered', 'error_recovered'):
                        reconciled += 1
        except Exception as exc:
            logger.exception(f"Layer 1 error for run {run_id}: {exc}")
            errors += 1
    
    conn.commit()
    return {"killed": killed, "reconciled": reconciled, "errors": errors, "aborted": False}
```

**关键改进相对 v3**：
1. 两阶段 source 匹配（P2 响应）
2. **追加 `append_general_run_event(event_type="failed")`**（P1-2 响应）
3. 阈值熔断写 `system_settings`（P1-3 响应）
4. 启动时先读 `system_settings.chat_orphan_startup_kill_disabled` 判断是否跳过

### 7.4 progress 映射精确化

同 v3 §7.4，按 `options_json.tool_call_id` 优先精确匹配，unkeyed 旧 run 回退时间顺序。

### 7.5 pinned/generic 顺序 + session_type 过滤

同 v3：先 pinned 专用 → 后 generic（`_reconcile_generic_chat_tool_calls` 首行 `session_type != 'chat' return 0`）。

---

## 8. 测试矩阵（20 用例）

| # | 用例 | 验证点 |
|---|---|---|
| 1-5 | Layer 2 基本 | success/failed/running/无关联/幂等 |
| 6 | **Layer 1 启动期判死** | running + source='chat_tool' → UPDATE failed + tool_result 写入 |
| 7 | **Layer 1 不误伤** | 无 source 标记的 running → 不触碰 |
| 8 | Layer 1 阈值熔断 | 501 条 → aborted=True + `system_settings.chat_orphan_startup_kill_disabled=true` |
| 9 | **Layer 1 熔断后重启** | system_settings 标记存在时，下次启动 Layer 1 跳过 |
| 10 | Layer 3 janitor 扩展 | stale chat-sourced run → event + tool_result |
| 11 | Layer 4 kill switch OFF | 不处理 orphan |
| 12 | Layer 4 kill switch ON | 无 run 关联 orphan → interrupted |
| 13 | Layer 4 不误伤 run_skill | 有 run 关联不走年龄 |
| 14 | source 契约 | execute_run_skill 创建 run 时 options 含 source + tool_call_id |
| 15 | pinned_skill 非回归 | session_type 过滤生效 |
| 16 | 跨 session tool_call_id 碰撞 | session_id 隔离 |
| 17 | progress 精确映射 | 同 session 两次 run_skill 不乱序 |
| 18 | 旧 run 时间顺序 fallback | unkeyed_runs 回退 |
| 19 | **Layer 1 追加 failed event**（P1-2 响应）| `general_run_events` 新增一条 `event_type='failed', payload.error_stage='startup_interrupted'` |
| 20 | **payload 对齐** | recovered tool_result 能被前端 `parseRunSkillResult + buildRunSkillPanelData` 解析 |

---

## 9. 观测性与配置

### 9.1 配置（`config.py`）

```python
chat_orphan_reconcile_enabled: bool = True           # Layer 2 主开关
chat_orphan_startup_kill_enabled: bool = True        # Layer 1 env 开关（主）；startup hook 先读，false 则整段跳过
chat_orphan_startup_kill_max: int = 500              # Layer 1 阈值
chat_orphan_age_fallback_enabled: bool = False       # Layer 4
chat_orphan_age_fallback_seconds: int = 600
```

### 9.2 Kill switch 持久化（v4 明确）

**载体**：`system_settings` 表（`database_pg.py:207`），key = `chat_orphan_startup_kill_disabled`。

**读写路径**：
- 启动时：`system_settings_service._read_setting(conn, "chat_orphan_startup_kill_disabled")` → 解析 `{"value": bool, ...}`
- 阈值触发时：`system_settings_service._write_setting(conn, "chat_orphan_startup_kill_disabled", {"value": True, "reason": "..."}, updated_by="system:startup_kill_threshold")`
- **注**：两个函数在 `system_settings_service.py:103/118` 是 module-private helper。本期实现时，若需要对外统一接口，在 service 内新增公共 `get_setting`/`set_setting` wrapper（~10 行），算入改动 #10

**运维**：
- 排查后人工恢复：`UPDATE system_settings SET setting_value_json='false' WHERE setting_key='chat_orphan_startup_kill_disabled'`
- 或通过 admin 接口（若复用现有 system_settings admin 路由）

### 9.3 日志与阈值

结构化日志同 v3。额外告警条件：
- `layer1.aborted=true` → ERROR
- 单进程 `layer2 + layer3 + layer4 > 100/h` → WARN（可能有 bug 在制造 orphan）
- `system_settings.chat_orphan_startup_kill_disabled` 被翻到 true → ERROR（需 oncall 介入）

---

## 10. Rollback Runbook

### 10.1 触发条件
Layer 1 误杀（例如 source 标记缺失）/ Layer 2/3 payload 错误 / 集中数据一致性问题。

### 10.2 立即止血（配置级）
```bash
export CHAT_ORPHAN_RECONCILE_ENABLED=false     # 停 Layer 2/3
# Layer 1 通过 system_settings 关闭：
python backend/scripts/rollback_recovery.py --disable-layer1
# 重启 backend
# 说明：--disable-layer1 只写 system_settings.chat_orphan_startup_kill_disabled={"value":true, "reason":"manual_rollback"}，
# 不触动其他数据；独立于 --start/--end 的数据回滚，可单独执行
```

### 10.3 `rollback_recovery.py` 职责（**v4 新交付物**）

**单脚本完成四步**，所有数据读取和写入在一个事务内：

```
Usage:
  # 模式 A：数据回滚
  rollback_recovery.py --start "2026-04-15T10:00:00Z" --end "2026-04-15T12:00:00Z" \
      [--session-id=SID] [--dry-run] [--audit-file=rollback_YYYYMMDD.jsonl]

  # 模式 B：独立止血，仅翻 Layer 1 kill switch（不动其他数据）
  rollback_recovery.py --disable-layer1 [--reason="manual_rollback"]

执行流程（模式 A）：
  1. READ：SELECT 所有 tool_result WHERE content 含 _recovery AND created_at in [start, end]
           一次性读入内存，每行解析 _recovery 元信息
  2. DUMP：完整审计快照持久化到 --audit-file（包括 original_status, run_id, session_id, 
           tool_call_id, original_options_snapshot, content 全文），用于二次验证
  3. APPLY (在一个 BEGIN ... COMMIT 事务里)：
     3a. 回滚 general_runs：对每条 recovery，若 original_status in (running, queued)，
         UPDATE status=original_status, ended_at=NULL, error_stage=NULL, error_text=NULL
         WHERE run_id=... AND status='failed' AND error_stage IN ('startup_interrupted',...)
         （附加 status='failed' 条件防止覆盖别的）
     3b. 删除 Layer 1 补写的 general_run_events（v5 修正：实际列名是 payload_json）：
         1) 粗取：SELECT event_id, payload_json FROM general_run_events
            WHERE run_id IN (涉及 run_id 列表) AND event_type='failed'
              AND created_at >= :T_start AND created_at <= :T_end
              AND payload_json LIKE '%"error_stage": "startup_interrupted"%'
         2) 精确过滤：对每行 json.loads(payload_json)，断言 payload_obj.get("error_stage")=='startup_interrupted'
         3) 按 event_id 主键删除：DELETE FROM general_run_events WHERE event_id IN (精确过滤后列表)
     3c. 删除 tool_result：DELETE FROM chat_messages WHERE message_id IN (...)
     3d. 重算 message_count：UPDATE chat_sessions SET message_count=(SELECT COUNT(*)...)
         WHERE session_id IN (涉及的 session)
  4. VERIFY：重新 SELECT 验证回滚后一致性；打印 summary

--dry-run：只做 READ + DUMP + VERIFY(模拟)，不写 DB
```

**关键设计**：
- **先读完整数据到内存 + audit 文件**，再动 DB。即使事务回滚也有审计留痕
- 所有写操作在**同一事务**（BEGIN/COMMIT），失败自动回滚，避免三处不一致
- `--audit-file` 是二次恢复/取证的唯一依据，强制要求

**交付清单**：
- 脚本本体
- 完整 dry-run 测试
- Staging 演练（§13）中至少跑一次真实 rollback

### 10.4 Layer 1 判死的不可逆性

Layer 1 把 status=running 改为 failed 后，原始运行时长、进度事件已丢失。rollback 能把 status 改回 running，但**实际 run 已死**。缓解：staging 演练确认误杀率 < 1%；生产启用前跑一周观察。

---

## 11. 旧 run / rollout 兼容

### 11.1 `repair_orphan_tool_calls.py`（同 v3，精简）

逻辑：
1. 扫所有无 tool_result 的普通 chat session 的 tool_call
2. 精确关联 `find_chat_general_run`；若 options 无 tool_call_id，time-order fallback（**窗口固定 `[tc - 5min, tc + 1h]`** — v5 冻结；多候选 → AMBIGUOUS 跳过）
3. `--dry-run`（默认）/ `--execute`
4. 写 `_recovery.recovered_by='repair_script'`
5. 审计日志 `repair_orphan_$(date).log`

### 11.2 新旧共存期

- 新 run（本 PR 部署后）：有 source + tool_call_id → Layer 1/2/3 精确处理
- 旧 run + running：无 source → Layer 1 不处理（设计）→ 等 2h janitor → Layer 3 兜底
- 旧 run + terminal：可能无 tool_call_id → repair 脚本处理

---

## 12. 验收标准

- [ ] **P0 核心**：kill -9 backend → 立即重启 → GET session → tool_result 已存在，UI 不卡
- [ ] **Layer 2 正确性**：mock 完成的 general_run → 断 SSE → GET session → 真实 output，artifact 面板可打开
- [ ] **Layer 1 不误伤**：非 chat 源 running run 不受影响
- [ ] **Layer 1 事件链完整**（**v4 新增**）：Layer 1 终态化后，`general_run_events` 含一条 `event_type='failed', payload.error_stage='startup_interrupted'`
- [ ] **Layer 1 阈值熔断**：> 500 条触发 → `system_settings.chat_orphan_startup_kill_disabled=true`，下次启动跳过
- [ ] **pinned_skill 非回归**：pinned 会话 tool_result 仍由专用函数写
- [ ] **progress 精确映射**：同 session 两次 run_skill，各自归位
- [ ] **runtime 不再长期 running**（v4 修正 SQL）：
  ```python
  cutoff_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
  row = fetch_one(conn, """
      SELECT COUNT(*) AS n FROM general_runs
      WHERE status='running' AND started_at < %s
        AND options_json LIKE '%%"source": "chat_tool"%%'
  """, (cutoff_iso,))
  assert row["n"] == 0
  ```
- [ ] 旧 run repair：dry-run 审计 + execute 写入，`_recovery.recovered_by='repair_script'`
- [ ] **Rollback runbook 可执行**（v4 核心验收）：staging 演练 `rollback_recovery.py --start ... --end ...` 在同一事务里完成四步（chat_messages + general_runs + general_run_events + chat_sessions.message_count），`--audit-file` 产出完整 JSONL
- [ ] `max(seq)+1`：恢复 tool_result 排列表末尾，adapter 仍能配对
- [ ] payload 对齐：所有 Layer 的 recovered tool_result 能被前端正确解析
- [ ] 测试 §8 全部 20 用例通过

---

## 13. Staging 演练脚本（v4 新增）

### 13.1 `backend/scripts/staging_drill.sh` 职责

覆盖三条链：**Layer 1 误杀 → rollback → repair**。

```bash
#!/usr/bin/env bash
# 前提：staging 环境 + 隔离 DB，不碰生产
set -euo pipefail

# --- Stage 1: Layer 1 正常路径 ---
echo "=== Stage 1: trigger run_skill → kill -9 → restart → verify recovery ==="
# 构造一次 run_skill 调用（触发新 run，含 source+tool_call_id）
# kill -9 backend 模拟进程重启
# 重启 → GET session → 断言 tool_result 存在且 recovered_by='layer1_startup'
# 断言 general_run_events 含 startup_interrupted 事件

# --- Stage 2: Rollback 演练 ---
echo "=== Stage 2: rollback Layer 1 interventions ==="
# v5: 跨平台时间生成（BSD/GNU/Linux/macOS 均可）
T_START=$(python3 -c 'from datetime import datetime, timezone, timedelta; print((datetime.now(timezone.utc) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"))')
T_END=$(python3 -c 'from datetime import datetime, timezone; print(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))')
python backend/scripts/rollback_recovery.py \
    --start "$T_START" --end "$T_END" \
    --audit-file /tmp/staging_drill_rollback.jsonl \
    --dry-run
# 验证 audit 文件完整
python backend/scripts/rollback_recovery.py \
    --start "$T_START" --end "$T_END" \
    --audit-file /tmp/staging_drill_rollback.jsonl
# 断言 tool_result 已删、general_runs 回到 running、events 已删、message_count 对

# --- Stage 3: Repair 旧数据 ---
echo "=== Stage 3: repair orphan tool_calls from legacy data ==="
# 构造一条无 source 标记的 legacy orphan (直接 SQL insert)
python backend/scripts/repair_orphan_tool_calls.py --dry-run
# 审计报告检查
python backend/scripts/repair_orphan_tool_calls.py --execute
# 断言 interrupted tool_result 写入且 recovered_by='repair_script'

echo "=== Drill complete ==="
```

### 13.2 演练验收

生产启用前必须通过：
- **Stage 1 recovery 率 ≥ 95%**（允许少量 race）
- **Stage 2 rollback 逻辑一致性清单**（v5 替代"字节级相同"）：
  - `chat_messages`：本次被 Layer 1 写入的 recovered tool_result 已全部删除；对应 tool_call 回到 orphan 状态
  - `general_runs`：`status` 从 `failed` 恢复为原始值（来自 `_recovery.original_status`）；`error_stage`/`error_text`/`ended_at` 清空
  - `general_run_events`：`payload_json` 含 `error_stage='startup_interrupted'` 的 failed 事件已按 event_id 删除；其他事件不动
  - `chat_sessions.message_count`：重算后等于 `SELECT COUNT(*) FROM chat_messages WHERE session_id=X`
  - **审计文件**：`--audit-file` 产出的 JSONL 每行对应一次 recovery 写入，字段完整（run_id/session_id/tool_call_id/original_status/original_options_snapshot/content）
- **Stage 3 repair 对 AMBIGUOUS 跳过逻辑正确**：窗口 `[tc - 5min, tc + 1h]` 内多候选 run 必须 skip 并记录审计日志，而不是任选一个

---

## 14. 时间估算

| 任务 | 时间 |
|---|---|
| 改动 1+2（端到端 tool_call_id/source） | 1.5h |
| 改动 3（reconcile + payload helper 公共化） | 3h |
| 改动 4+5（Layer 1 含 append_event + system_settings 熔断） | 3h |
| 改动 6（janitor 扩展） | 1h |
| 改动 7（a generic + b progress 精确映射） | 3h |
| 改动 8（Layer 4） | 1.5h |
| 改动 9+10（配置 + 观测 + 阈值 + system_settings 读写） | 2h |
| 改动 11（repair 脚本） | 3h |
| **改动 12（rollback_recovery.py 单事务实现）** | **4h** |
| **改动 14（staging_drill.sh）** | **2h** |
| 单元测试（20 用例） | 6h |
| Staging 演练实跑（Stage 1+2+3） | 3h |
| 文档 + review 响应 | 1.5h |
| **合计** | **~34.5h / 4.5 个工作日** |

相对 v3 的 3.5 天，v4 增加 1 天主要花在：rollback 单脚本单事务实现 + staging 演练 + Layer 1 事件链对齐。

---

## 15. Follow-up（不在本期）

- `general_runs.tool_call_id` / `source` 独立列 + 索引（expand-only migration）
- 多实例支持（heartbeat/lease）→ Layer 1 升级为时间窗判定
- Review workflow LangGraph PostgresSaver（独立 plan）
- 前端 UX：识别 `_recovery.recovered_by` 显示"已中断，点击重试"

---

## 16. 剩余开放问题

1. **`_build_success_payload` helper 放在哪里？** 倾向 `general_task_service.py` 新增公共函数，chat_service + 成功路径都复用（单一真相源）
2. **Layer 1 阈值 500 是否合理？** staging 演练后下调。正常情况单次重启判死应 < 10
3. **progress 映射改造后，前端是否需要兼容测试？** `progress_by_tool_call` 结构不变，只是键匹配更准，理应兼容；但建议集成测试覆盖
