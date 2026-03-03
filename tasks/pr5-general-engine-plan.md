# PR5: General Engine + 独立执行端点

> 日期：2026-02-28（修订：2026-03-01，回应 Codex §11 评审）
> 分支：`feat/general-engine`
> 依赖：PR2（Profile Router）+ PR4（Skill Market）— 均已合并
> Feature Flag：`feature_general_engine`（默认关闭，已在 PR1 声明于 `config.py:68`）

---

## 1. Context

PR1-PR4 已合并到 main。PR5 为 `general_flexible` 类型的 skill 提供独立于医学审核流水线的执行通道。

**核心设计原则**：
- **完全隔离**：独立端点 `POST/GET /api/v1/general-tasks`，独立表 `general_runs`（PR1 已建），不复用 `POST /reviews`
- **极简执行**：不需要 LangGraph、KB 检索、证据绑定、guardrails — 直线流：load skill → format prompt → call LLM → save output
- **Medical 零回归**：`POST /reviews` 行为完全不变
- **异步模型**：POST 返回 `{run_id, status: "queued", engine_profile: "general_flexible"}`，后台线程执行，前端通过 GET polling 查询结果

**不做 `POST /reviews` 复用的理由**（见 `unified-integration-plan` §1 P0-1）：
- `ReviewType` 是 4 值医疗枚举，`_assert_selected_skills` 强制校验 `applicable_review_type ∈ review_types`，general skill 无法通过
- `_assert_kb_bindings_ready` 会阻断无 KB 绑定的 general skill
- 改动 `/reviews` 路径回归风险高

---

## 2. 已有基础设施

### DB 表（PR1 已创建）

`general_runs` 定义于 `backend/app/core/database_pg.py:248-269`：

```
run_id TEXT PK, skill_id TEXT FK, skill_version_id TEXT FK,
user_id TEXT DEFAULT 'system', engine_profile TEXT DEFAULT 'general_flexible',
input_text TEXT NOT NULL, input_files_json TEXT, options_json TEXT,
output TEXT, status TEXT DEFAULT 'queued' (queued|running|success|failed),
error_text TEXT, skill_snapshot_json TEXT,
started_at TEXT, ended_at TEXT, duration_ms INTEGER, created_at TEXT NOT NULL
```

索引：`idx_general_runs_status`, `idx_general_runs_skill`

### Profile Router（PR2）

`backend/app/graph/profile_router.py`：
- `route_by_profile("general_flexible")` → `"general"` engine
- `run_engine_workflow()` 对 general 抛 `NotImplementedError`

### Review Service 占位符

`backend/app/services/review_service.py:1081-1097`：
- `_apply_engine_routing()` 对 general 抛 `ValueError("General Engine 尚未实现，请等待 PR5")`

### Feature Flag

`backend/app/core/config.py:68`：`feature_general_engine: bool`（env: `FEATURE_GENERAL_ENGINE`）

### LLM Client

`backend/app/llm/client.py`：
- `_chat_completions_url(base)` — URL 标准化（可复用）
- `_strip_think_blocks(text)` — 清理 `<think>` 块（可复用）
- `LLMClient.call_structured()` — 强制 JSON 输出 + instructor，**不适用** general raw text

### Skill Version 表

`backend/app/core/database_pg.py:70-90`：
- `is_published` (Integer 0/1) — 发布标记
- `skill_md_path` (Text) — SKILL.md 文件路径（general skill 首选）
- `pack_format` (String) — `native_json` | `skill_md`
- `compiled_dsl_json` (Text) — 编译后 DSL JSON
- `clinical_intent` (Text) — 技能描述

---

## 3. 文件清单（5 新建 + 5 修改）

### 新建

| # | 文件 | 说明 |
|---|------|------|
| 1 | `backend/app/schemas/general_tasks.py` | Request/Response Pydantic 模型 |
| 2 | `backend/app/services/general_task_service.py` | 校验 + 异步执行 + LLM 调用（核心） |
| 3 | `backend/app/api/v1/general_tasks.py` | POST + GET 两个端点 |
| 4 | `backend/tests/unit/test_general_engine.py` | 18 个测试 |
| 5 | `frontend/src/app/(reviewer)/general-tasks/page.tsx` | 用户端 General Task 页面 |

### 修改

| # | 文件 | 变更 |
|---|------|------|
| 6 | `backend/app/main.py` | 注册 `general_tasks_router`（+2 行） |
| 7 | `backend/app/services/review_service.py` | L1092-1096: 更新错误信息（移除 "PR5" 占位） |
| 8 | `backend/tests/unit/test_profile_router.py` | T-R6 + T-R12: 更新断言字符串 |
| 9 | `backend/app/services/market_service.py` | `list_installs` SQL 加 `s.execution_profile` |
| 10 | `frontend/src/lib/api.ts` | 添加 GeneralTask 类型 + 2 个 API 函数；`SkillInstall` 类型加 `execution_profile` |

辅助修改（含在前端文件中）：
- `frontend/src/components/Sidebar.tsx`：添加 "通用任务" 导航项

**不修改 `profile_router.py`**：保留 `NotImplementedError` — general tasks 走独立端点，`POST /reviews` 不应触发 general engine，这是故意的安全守卫。

---

## 4. 详细设计

### 4.1 Schema — `backend/app/schemas/general_tasks.py`

```python
from __future__ import annotations
from typing import Literal, Optional
from pydantic import BaseModel, Field

class GeneralTaskRequest(BaseModel):
    skill_id: str                                   # 已安装的 general_flexible skill
    input_text: str                                 # 用户输入文本
    input_files: list[str] = Field(default_factory=list)   # 可选附件 file_ids
    options: dict = Field(default_factory=dict)     # 传递给 SKILL.md 的变量

class GeneralTaskCreateResponse(BaseModel):
    run_id: str
    status: Literal["queued"] = "queued"
    engine_profile: Literal["general_flexible"] = "general_flexible"

class GeneralTaskDetailResponse(BaseModel):
    run_id: str
    skill_id: str
    status: Literal["queued", "running", "success", "failed"]
    engine_profile: Literal["general_flexible"] = "general_flexible"
    output: Optional[str] = None                    # success 时有值
    error: Optional[str] = None                     # failed 时有值
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_ms: Optional[int] = None
    created_at: str
```

### 4.2 Service — `backend/app/services/general_task_service.py`（核心文件）

**函数清单**：

| 函数 | 说明 |
|------|------|
| `create_general_task(conn, payload)` | 校验 → INSERT queued → **conn.commit()** → 提交线程池 → 返回 run_id |
| `get_general_task(conn, run_id)` | SELECT → 映射为 response dict |
| `_run_task(run_id, payload, version)` | ThreadPoolExecutor 执行函数 |
| `_build_system_prompt(version)` | 从 skill_version 构建 system prompt |
| `_call_llm_raw(system_prompt, user_message)` | 调用 LLM 返回原始文本 |

**`create_general_task` 校验链**（5 道门）：

```
1. skill 存在 → SELECT FROM skills WHERE skill_id=%s
   └─ 不存在 → ValueError("skill not found: {skill_id}")

2. execution_profile 匹配 → skill["execution_profile"] == "general_flexible"
   └─ 不匹配 → ValueError("skill is not a general_flexible skill")

3. skill 已发布 → skill["status"] == "published"  (已确认: skills 表有 status 字段 ✅)
   └─ 未发布 → ValueError("skill is not published")

4. 用户已安装 → SELECT FROM skill_installs WHERE installed_skill_id=%s AND user_id='system' AND status='active'
   └─ 未安装 → ValueError("skill not installed")

5. 有已发布版本 → SELECT FROM skill_versions WHERE skill_id=%s AND is_published=1 ORDER BY created_at DESC, skill_version_id DESC LIMIT 1
   └─ 无版本 → ValueError("skill has no published version")
```

**事务可见性保证**（P0 修订 — 与 `create_review_with_progress:L1236` 一致）：

```
主线程 (create_general_task)            后台线程 (_run_task)
  |                                       |
  [校验链 1-5]                            |
  |                                       |
  INSERT general_runs (status=queued)     |
  |                                       |
  conn.commit()  ◄── 关键: 必须在此处     |
  |                   显式 commit         |
  try:                                    |
    _EXECUTOR.submit(_run_task, ...)      |
  except Exception:                       |
    UPDATE status='failed'  ◄── submit 失败兜底（§13 P1-2）
    conn.commit()                         |
  |                                       |
  return {run_id, status: "queued",        [get_conn() 新连接]
          engine_profile: "general_flexible"}
  ↑ 始终返回 3 字段（方案 B）：客户端 poll GET 会很快看到 failed 状态
                                          |
                                          SELECT → 能看到 queued 行 ✅
                                          |
                                          UPDATE status='running'
                                          |
                                          _call_llm_raw()
                                          |
                                          UPDATE status='success'/'failed'
                                          |
                                          conn.commit()
```

**并发控制**（P1 修订）：

```python
from concurrent.futures import ThreadPoolExecutor

# 模块级单例，max_workers=4 足够单租户场景
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="general-task")
```

- 池满时任务排队等待（不报错、不丢失）
- 不改医疗流水线的裸线程模式（scope isolation，医疗侧并发改进留后续独立 PR）

**Executor 生命周期管理**（§13 P1-1 修订）：

在 `backend/app/main.py` 的 `@app.on_event("shutdown")` 中加入：
```python
from app.services.general_task_service import _EXECUTOR
_EXECUTOR.shutdown(wait=False)  # 不等待正在执行的任务
```
`wait=False` 表示不阻塞等待正在执行的任务完成，已提交但未开始的任务不会被取消（`cancel_futures` 默认 False）。进程退出时 Python 运行时会自动回收线程池资源。

**`_run_task` 流程**：

```
[ThreadPoolExecutor 调度]
  |
  v
[get_conn() 获取独立连接]
  |
  v
[UPDATE status='running', started_at=now]
  |
  v
[_build_system_prompt(version)]
  - 优先: skill_md_path → `Path.resolve()` + `is_relative_to(STORAGE_ROOT)` 校验（越界则 warn + fallback）
  - Fallback: clinical_intent + compiled_dsl_json rules
  - 最终: "You are a helpful assistant."
  |
  v
[_call_llm_raw(system_prompt, user_message)]
  - Mock mode: 返回确定性字符串
  - Real mode: httpx POST → chat/completions → 原始文本
  |
  v
[UPDATE status='success', output=..., ended_at=now, duration_ms=...]
  or (try/except)
[UPDATE status='failed', error_text=str(exc)[:500]]
```

**`_call_llm_raw` 设计**：
- **不使用 `LLMClient.call_structured`**：后者强制 JSON 输出 + `instructor` + Pydantic schema + 固定 system/task/template prompt 三段结构。General engine 需要的是**原始文本输出**，system prompt 来自 SKILL.md。
- **本地实现** URL 构造和 think block 清理（不 import `client.py` 的私有函数 `_chat_completions_url` / `_strip_think_blocks`，避免耦合风险）
- 读取 `get_settings()` 的 LLM 配置（llm_api_base, llm_api_key, llm_model_name, llm_temperature 等）
- Mock mode 判断（§13 P1-3 修订，与 `LLMClient:L101-104` 一致）：
  ```python
  if not settings.llm_enabled or settings.llm_mock_mode or not settings.llm_api_key:
      return mock_response
  ```

### 4.3 API — `backend/app/api/v1/general_tasks.py`

```python
router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])

def _require_general_engine() -> None:
    """Feature flag gate — 与 market.py 的 _require_feature_flag 同模式。"""
    if not get_settings().feature_general_engine:
        raise HTTPException(404, "general engine feature is disabled")

@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(payload: GeneralTaskRequest, conn=Depends(get_db)):
    try:
        result = create_general_task(conn, payload)
    except ValueError as exc:
        msg = str(exc).lower()
        if "not found" in msg:
            raise HTTPException(404, str(exc)) from exc
        raise HTTPException(422, str(exc)) from exc
    return ok(result)

@router.get("/{run_id}", dependencies=[Depends(_require_general_engine)])
def get_task_endpoint(run_id: str, conn=Depends(get_db)):
    result = get_general_task(conn, run_id)
    if not result:
        raise HTTPException(404, "general task not found")
    return ok(result)
```

**无需 `require_admin`** — general tasks 是用户级操作。

### 4.4 Router 注册 — `backend/app/main.py`

添加 2 行：
```python
from app.api.v1.general_tasks import router as general_tasks_router
app.include_router(general_tasks_router, prefix=settings.api_prefix)
```

### 4.5 Review Service 更新 — `backend/app/services/review_service.py`

L1092-1096 改为：

```python
# 旧:
if not settings.feature_general_engine:
    raise ValueError("General Engine 未启用 (feature_general_engine=false)")
raise ValueError("General Engine 尚未实现，请等待 PR5")

# 新（永久性拒绝，无 feature flag 判断）:
raise ValueError("General skills 应通过 POST /api/v1/general-tasks 执行，不支持 POST /reviews")
```

### 4.6 Test 更新 — `backend/tests/unit/test_profile_router.py`

两个测试需更新（P1 修订）：

- **T-R6**（L166）：`assertIn("General Engine", ...)` → `assertIn("General skills", ...)`
  - 原因：`_apply_engine_routing` 不再区分 feature flag 开关，统一拒绝 general skills 走 `/reviews`
- **T-R12**（L236）：`assertIn("PR5", ...)` → `assertIn("/general-tasks", ...)`

T-R6 的测试语义也需调整：原本测试 "flag ON + general engine OFF → ValueError"，现在 general 永远被拒绝（不管 engine flag），测试仍能通过但描述需更新。

### 4.7 前端 — `frontend/src/app/(reviewer)/general-tasks/page.tsx`

用户端页面：
- 下拉选择已安装的 general skill（调用 `listMyInstalls` 过滤 `execution_profile`)
- TextArea 输入文本
- 提交按钮 → `POST /general-tasks` → 显示 queued 状态
- 结果区域：3 秒 interval 轮询 `GET /general-tasks/{run_id}`，展示 status badge + output 文本
- 历史记录（可选）：列出之前的 general tasks

辅助修改：
- `frontend/src/lib/api.ts`：添加 `GeneralTaskRequest`, `GeneralTaskDetail` 类型 + `createGeneralTask()`, `getGeneralTask()` 函数
- `frontend/src/components/Sidebar.tsx`：添加 "通用任务" (`/general-tasks`) 导航项

---

## 5. 测试用例

| ID | 测试名 | 分类 | 描述 |
|---|------|------|------|
| T-G1 | `test_feature_flag_off_returns_404` | API | `feature_general_engine=false` → POST 返回 404 |
| T-G2 | `test_create_task_skill_not_found` | API | skill_id 不存在 → 404 |
| T-G3 | `test_create_task_wrong_profile` | API | skill 存在但 execution_profile != general_flexible → 422 |
| T-G4 | `test_create_task_not_installed` | API | skill 正确但未安装 → 422 |
| T-G5 | `test_create_task_no_published_version` | API | skill 已安装但无已发布版本 → 422 |
| T-G6 | `test_create_task_success` | API | 正常流程 → 200, `{run_id, status: "queued", engine_profile: "general_flexible"}` |
| T-G7 | `test_get_task_not_found` | API | 不存在的 run_id → 404 |
| T-G8 | `test_get_task_success` | API | mock service 返回 detail → 验证所有字段 |
| T-G9 | `test_build_system_prompt_from_clinical_intent` | Service | version 有 clinical_intent → 使用为 system prompt |
| T-G10 | `test_build_system_prompt_fallback` | Service | version 无 clinical_intent 也无 skill_md_path → fallback "You are a helpful assistant." |
| T-G11 | `test_call_llm_raw_mock_mode` | Service | `LLM_MOCK_MODE=true` → 返回确定性 mock 响应 |
| T-G12 | `test_medical_review_unchanged` | Regression | `POST /reviews` 行为不变（现有测试覆盖） |
| T-G13 | `test_general_blocked_via_reviews` | Regression | `_apply_engine_routing` 对 general 抛 ValueError 包含 "/general-tasks" |
| T-G14 | `test_commit_before_thread` | Service | 验证 INSERT 后 commit 在线程提交前执行（事务可见性） |
| T-G15 | `test_call_llm_raw_url_construction` | Service | 验证本地 URL 构造逻辑（不依赖 client.py 私有函数） |
| T-G16 | `test_skill_md_path_traversal_blocked` | Service | `../../etc/passwd` 等路径越界 → fallback，不读取 |
| T-G17 | `test_multiple_published_versions_takes_latest` | Service | 多个 is_published=1 版本时取 created_at 最新；created_at 相同时按 skill_version_id DESC 决胜 |
| T-G18 | `test_submit_failure_returns_queued_then_failed` | Service | `_EXECUTOR.submit()` 抛异常 → POST 仍返回 queued，数据库 status 为 failed（含 error_text） |

测试模式：与 `test_skill_market.py` 一致 — FastAPI TestClient + `unittest.mock.patch` 模拟 service/settings。

---

## 6. 实施顺序

1. `backend/app/schemas/general_tasks.py` — 无依赖
2. `backend/app/services/general_task_service.py` — 依赖 schemas
3. `backend/app/api/v1/general_tasks.py` — 依赖 schemas + service
4. `backend/app/main.py` — 注册 router
5. `backend/app/services/review_service.py` — 更新占位符信息
6. `backend/tests/unit/test_profile_router.py` — 更新 T-R6 + T-R12
7. `backend/app/services/market_service.py` — list_installs 加 execution_profile
8. `backend/tests/unit/test_general_engine.py` — 全部就绪后写测试
9. 前端文件 — api.ts + general-tasks/page.tsx + Sidebar

---

## 7. 验证步骤

```bash
# PR5 单测
source backend/.venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest backend.tests.unit.test_general_engine -v

# T-R12 回归
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest backend.tests.unit.test_profile_router -v

# 全量回归（~250 tests）
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest discover -s backend/tests -p 'test_*.py' -v

# 前端构建
cd frontend && npm run build
```

---

## 8. 风险控制

| 风险 | 缓解措施 |
|------|---------|
| Feature flag 未关闭就上线 | 默认 false，需显式 `FEATURE_GENERAL_ENGINE=true` |
| General skill 误走医疗流水线 | `_apply_engine_routing` 永久拒绝 + `profile_router.py` NotImplementedError 双重守卫 |
| LLM 调用超时/失败 | 后台线程 try/except，失败写 `status=failed` + `error_text` |
| `_call_llm_raw` 与 `LLMClient` URL 构造重复 | 本地实现（~5 行），不 import 私有函数，加单测覆盖 |
| 事务可见性竞态 | INSERT 后显式 `conn.commit()` 再提交线程池（同 review_service L1236） |
| 线程膨胀 | ThreadPoolExecutor(max_workers=4) 限流，池满排队 |
| General runs 污染 review_runs | 独立表，独立端点，零共享 |
| 前端路由冲突 | `/general-tasks` 独立路由，不与 `/market` 或 `/reviews` 冲突 |

---

## 9. 验收标准（5 条）

1. `FEATURE_GENERAL_ENGINE=false` → 所有 general-tasks 端点返回 404
2. `FEATURE_GENERAL_ENGINE=true` → `POST /general-tasks` 可执行已安装的 general_flexible skill，返回 `{run_id, status: "queued", engine_profile: "general_flexible"}`
3. `GET /general-tasks/{run_id}` 返回完整执行结果（output 或 error）
4. `POST /reviews` 行为完全不变（全量回归通过）
5. 新增 18 个测试全部通过

---

## 10. 待确认项

1. ~~**`skills.status` 字段**~~：已确认存在 ✅（Codex §11.4 确认）
2. **`skill_md_path` 解析**：需确认 general skill 的 `skill_md_path` 是相对路径还是绝对路径。建议统一相对 `STORAGE_ROOT`，实现时加注释 + 测试
3. ~~**`extensions_config.py` 是否需要**~~：PR5 不创建，留给 PR6 ✅

---

## 11. 历史评审记录（只读） — Codex 首轮评审（2026-03-01）

结论：该方案方向正确，但当前版本存在 1 个 P0 和多个 P1 缺口。请先修订本文档再进入开发。

### 11.1 Blocking（P0）

1. 事务可见性竞态：`create_general_task` 如果“INSERT queued 后立即起线程”，线程可能在请求事务提交前读取 `general_runs`，导致读不到 run 或状态异常。当前项目的 `get_db()` 是请求返回时才 commit。  
2. 必改要求：明确执行顺序为“INSERT queued -> commit -> 启动后台执行”。如不能保证该顺序，PR5 必须改用统一队列（ARQ）而不是裸线程。

### 11.2 High（P1）

1. 前端筛选条件与现有 API 契约不闭合：文档要求前端从 `listMyInstalls` 过滤 `execution_profile`，但当前安装列表返回结构没有该字段。  
2. 必改要求：PR5 需先扩展 installs 查询返回 `execution_profile`（后端 SQL + 前端类型）或新增专门查询端点，否则页面无法正确筛选 general skills。  
3. 测试改动范围漏项：文档仅提到修改 `test_profile_router.py` 的 T-R12，但 `_apply_engine_routing` 文案变更也会影响 T-R6 断言。  
4. 必改要求：把 T-R6 与 T-R12 一并纳入测试修订，并在计划中明确。  
5. 线程模型缺少并发保护：方案采用每请求起 daemon 线程，但未定义并发上限、排队策略、失败重试策略。  
6. 必改要求：至少补充 `ThreadPoolExecutor(max_workers=N)` 或 ARQ 队列策略，避免高并发线程膨胀与连接池争抢。

### 11.3 Medium（P2）

1. 文件清单不一致：章节 3 的“5 新建 + 3 修改”未包含后文明确要改的 `frontend/src/lib/api.ts`、`frontend/src/components/Sidebar.tsx`。  
2. 必改要求：更新文件清单，保证评审范围和实施范围一致。  
3. 与 `LLMClient` 的私有函数耦合偏高：方案写复用 `_chat_completions_url`、`_strip_think_blocks`（下划线私有函数），后续重构风险高。  
4. 必改要求：要么抽取公共 helper（非私有），要么在 `general_task_service.py` 内保持本地实现并加最小单测覆盖。

### 11.4 待确认项修正

1. 原“待确认项 #1（skills.status 字段是否存在）”已确认：`skills` 表存在 `status` 字段。该项可关闭，不应继续作为 blocker。  
2. 原“待确认项 #2（skill_md_path 路径语义）”仍需保留：请在实现前明确相对路径基准（建议统一相对 `STORAGE_ROOT` 或仓库根路径并写入代码注释与测试）。  
3. 原“待确认项 #3（extensions_config.py）”结论合理：PR5 不创建，留到 PR6。

### 11.5 开工前必改清单（Go/No-Go Gate）

1. 在本文档里把 P0 事务顺序写成明确流程图或伪代码（含 commit 时机）。  
2. 补充 installs 返回 `execution_profile` 的改造点（后端 SQL、schema、前端类型、页面筛选逻辑）。  
3. 补充测试矩阵：T-R6/T-R12 同步修订，新增“事务可见性/幂等提交”至少 1 条服务层测试。  
4. 补齐文件清单，与章节 4.7 的前端改造范围保持一致。  
5. 明确并发控制方案（ThreadPool 上限或 ARQ），不给”无限线程”留口子。

---

## 12. Claude 对 Codex §11 评审的回应（2026-03-01）

**结论**：Codex 5 条意见全部接受，§1-10 已内联修订完毕。

### 12.1 P0 事务可见性 — 接受 ✅

**代码验证**：`create_review_with_progress` 在 `review_service.py:L1236` 已有显式 `conn.commit()` 在 L1269 `thread.start()` 之前。General engine 采用完全相同的模式。

**修订**：§4.2 已加入完整的事务流程图，明确”INSERT → conn.commit() → _EXECUTOR.submit()”顺序。

### 12.2 P1-1 前端 execution_profile 筛选 — 接受 ✅

**代码验证**：`market_service.py:list_installs` 的 SQL 确实没有 SELECT `s.execution_profile`。

**修订**：
- §3 文件清单加入 `market_service.py` 修改（第 9 项）
- §4.2 后新增 Step 9 说明 SQL 改动
- §3 加入 `api.ts` 的 `SkillInstall` 类型扩展

### 12.3 P1-2 T-R6 断言 — 接受 ✅

**代码验证**：T-R6（L166）`assertIn(“General Engine”, ...)` 会因新错误信息而断裂。

**修订**：§4.6 已扩展为同时更新 T-R6 和 T-R12，并说明 T-R6 的语义变化。

### 12.4 P1-3 并发保护 — 接受 ✅（选择 ThreadPoolExecutor）

**选择理由**：
- 单租户场景，max_workers=4 足够
- ARQ 需要 Redis + worker 进程，对 general tasks 这种轻量调用过重
- 医疗流水线仍用裸线程（不在 PR5 scope 改），避免 scope creep
- 池满排队，不丢失、不报错

**修订**：§4.2 已加入 `_EXECUTOR = ThreadPoolExecutor(max_workers=4)` 模块级单例。

### 12.5 P2-1 文件清单不一致 — 接受 ✅

**修订**：§3 已更新为 “5 新建 + 5 修改”，包含 `api.ts` 和 `Sidebar.tsx`。

### 12.6 P2-2 私有函数耦合 — 接受 ✅

**修订**：改为在 `general_task_service.py` 内本地实现 URL 构造和 think block 清理（各 3-5 行），不 import `client.py` 的 `_` 前缀私有函数。新增 T-G15 测试覆盖 URL 构造逻辑。

### 12.7 待确认项修正 — 接受 ✅

- #1 skills.status 已关闭
- #2 skill_md_path 保留，实现时加注释 + 测试
- #3 extensions_config.py 不创建

### 12.8 Go/No-Go Gate 逐条对照

| Gate | 状态 | 对应修订 |
|------|------|---------|
| 1. P0 事务流程图 | ✅ | §4.2 事务可见性保证（含 ASCII 流程图） |
| 2. installs 返回 execution_profile | ✅ | §3 第 9/10 项 + Step 9 |
| 3. T-R6/T-R12 + 事务可见性测试 | ✅ | §4.6 + T-G14 |
| 4. 文件清单补齐 | ✅ | §3 更新为 5+5 |
| 5. 并发控制方案 | ✅ | §4.2 ThreadPoolExecutor(max_workers=4) |

**所有 Gate 已满足，可进入开发。**

---

## 13. 历史评审记录（只读） — Codex 二次评审（2026-03-01）

结论：方案已接近可开发，但仍有 4 个 P1 和 2 个 P2 风险。建议先修文档再开工，避免实现期返工。

### 13.1 P1（高优先）

1. **线程池生命周期未定义**  
   现文档定义了模块级 `_EXECUTOR = ThreadPoolExecutor(...)`，但没有 shutdown 策略。需补充应用关闭时的执行器回收，避免测试/进程退出挂起。

2. **`_EXECUTOR.submit()` 失败时无兜底**  
   当前流程是 `commit -> submit`，但未定义 submit 异常分支。若提交任务失败（例如 executor 已关闭），`general_runs` 可能长期停留 `queued`。  
   必须补充：submit 异常时立即写 `status='failed'` + `error_text`。

3. **`_call_llm_raw` 的 mock 判定与现有系统语义不一致**  
   目前文档仅写 `llm_mock_mode or not llm_api_key`。应与现有语义保持一致，补 `not llm_enabled` 条件：  
   `mock_mode = llm_mock_mode or (not llm_enabled) or (not llm_api_key)`。

4. **`skill_md_path` 缺少路径越界防护**  
   文档已写“相对 STORAGE_ROOT”，但未写安全校验。必须加入：`resolve()` 后校验目标路径仍在 `STORAGE_ROOT` 内，越界则拒绝读取并走 fallback。

### 13.2 P2（中优先）

1. **已发布版本查询缺少确定性排序**  
   “`is_published=1 LIMIT 1`”应明确 `ORDER BY created_at DESC`（或等价稳定排序），避免返回不确定版本。

2. **文档中“历史评审段落”与“已修订段落”并存，执行者易混淆**  
   建议保留一套“最终执行方案”，将旧评审内容移到附录，正文只保留当前有效规则。

### 13.3 追加修订任务（给 Claude 的落地清单）

1. 在 §4.2 增加 “Executor 生命周期管理” 小节，写明 shutdown 时机与调用点（建议在 app shutdown hook）。  
2. 在 `create_general_task` 伪代码中加入 submit 异常处理流程（失败即落库 failed）。  
3. 在 §4.2 `_call_llm_raw` 条件中补 `not llm_enabled`。  
4. 在 `skill_md_path` 处理段落中补路径归一化与越界防护规则，并新增对应测试项。  
5. 在“有已发布版本”SQL 中补排序，并在测试矩阵增加“多 published 版本时取最新”用例。  
6. 清理正文重复内容：将 §11 标注为”历史评审记录（只读）”，正文以 §1-10 + §12 + §13 的最终结论为准。

---

## 14. Claude 对 Codex §13 二次评审的回应（2026-03-01）

**结论**：4 条 P1 全部接受，2 条 P2 接受 1 条 + 部分接受 1 条。§1-10 正文已内联修订。

### 14.1 逐条回应

| Codex 意见 | 判定 | 修订内容 |
|-----------|------|---------|
| P1-1 线程池生命周期 | ✅ 接受 | §4.2 加入 Executor 生命周期管理小节，在 `main.py shutdown hook` 调用 `_EXECUTOR.shutdown(wait=False)` |
| P1-2 submit 失败兜底 | ✅ 接受 | §4.2 事务流程图加入 try/except submit 分支，失败即 UPDATE status='failed' |
| P1-3 mock 判定条件 | ✅ 接受 | §4.2 `_call_llm_raw` 条件更新为 `not llm_enabled or llm_mock_mode or not llm_api_key` |
| P1-4 路径越界防护 | ✅ 接受 | §4.2 `_run_task` 流程中 skill_md_path 加 `resolve()` + `is_relative_to()` 校验；新增 T-G16（注：§14 原写 `startswith`，已由 §17 修正为 `is_relative_to`） |
| P2-1 版本排序确定性 | ✅ 接受 | 校验链第 5 步已有 `ORDER BY created_at DESC`（原计划已写），新增 T-G17 测试覆盖 |
| P2-2 文档清理 | ⚠️ 部分接受 | §11、§13 标题加”历史评审记录（只读）”标注；保留评审-回应完整链供后续读者参考 |

### 14.2 §13.3 落地清单逐条对照

| 清单项 | 状态 | 对应修订位置 |
|--------|------|------------|
| 1. Executor 生命周期 | ✅ | §4.2 “Executor 生命周期管理” 小节 |
| 2. submit 异常处理 | ✅ | §4.2 事务流程图 try/except 分支 |
| 3. mock 条件补全 | ✅ | §4.2 `_call_llm_raw` 代码块 |
| 4. 路径越界防护 + 测试 | ✅ | §4.2 `_run_task` + T-G16 |
| 5. 版本排序 + 测试 | ✅ | 校验链第 5 步 + T-G17 |
| 6. 文档清理 | ✅ | §11/§13 标题加”历史评审记录（只读）” |

**所有修订完成。最终执行方案以 §1-10 正文 + §12/§14 回应为准。**

---

## 15. Codex 三次评审（2026-03-01，追加）

结论：方案已接近可开发，但仍有 3 个 P1 与 2 个 P2 级别的不一致/歧义。建议先修订文档，再开始编码。

### 15.1 P1（高优先）

1. **已发布版本选择仍是非确定性**  
   §4.2 校验链第 5 步仍写 `is_published=1 LIMIT 1`，未体现稳定排序；与 §14“已修复排序”的表述冲突。  
   - 必改：第 5 步改为明确排序（例如 `ORDER BY created_at DESC, skill_version_id DESC LIMIT 1`），并保持全文一致。

2. **路径越界防护实现建议存在风险术语（`startswith`）**  
   §14.1 的回应表写了 `resolve() + startswith`，该方式存在前缀匹配误判风险。  
   - 必改：改为 `Path.resolve()` + `relative_to()`（或 `is_relative_to()`）进行目录边界校验；删除 `startswith` 表述。

3. **`_EXECUTOR.submit` 失败后的 API 契约未闭合**  
   §4.2 流程图出现“submit 失败写 failed”，但末尾仍统一 `return {run_id, queued}`，客户端语义不清。  
   - 必改：明确二选一策略并全文一致：  
     - A: submit 失败时 POST 直接 5xx（不返回 queued）；  
     - B: 始终返回 queued，但必须保证 run 很快可观测为 failed，并在文档中明确 SLA/行为。

### 15.2 P2（中优先）

1. **Executor shutdown 描述技术表述不准确**  
   §4.2 “daemon 线程会随进程退出”不适用于 ThreadPoolExecutor 的官方语义表达。  
   - 建议：改为“使用 ThreadPoolExecutor，shutdown 时 `wait=False`（可选 `cancel_futures=False`）的行为约定”，避免 daemon 术语。

2. **正文与历史记录仍需人工比对**  
   虽已标注“历史评审记录（只读）”，但执行者仍需跨多节验证“最终真相”。  
   - 建议：新增一个简短的 `Final Canonical` 小节（10-20 行），只保留最终执行规则与关键 SQL/契约。

### 15.3 给 Claude 的修订清单（可直接执行）

1. 修正 §4.2 第 5 步 SQL，加入稳定排序并同步所有相关段落。  
2. 将路径越界校验统一为 `resolve + relative_to/is_relative_to`，移除 `startswith` 术语。  
3. 明确 submit 失败契约（A 或 B），并同步流程图、API 小节、验收标准。  
4. 修正 shutdown 文案，不再使用 daemon 描述 ThreadPoolExecutor。  
5. 增加 `Final Canonical` 小节，作为 PR5 实施唯一依据（历史段落仅供审计）。

---

## 16. Claude 对 Codex §15 三次评审的回应（2026-03-01）

**结论**：3 条 P1 全部接受，2 条 P2 全部接受。submit 失败契约选择方案 B（始终返回 queued）。

| Codex 意见 | 判定 | 修订 |
|-----------|------|------|
| P1-1 版本排序 | ✅ | 校验链第 5 步正文加 `ORDER BY created_at DESC` |
| P1-2 路径校验 | ✅ | 改为 `resolve() + is_relative_to()`，移除 startswith |
| P1-3 submit 失败契约 | ✅ 方案 B | 始终返回 queued，submit 失败立即写 failed，客户端 poll 可见 |
| P2-1 shutdown 文案 | ✅ | 去掉 daemon 术语，改为标准 ThreadPoolExecutor 语义 |
| P2-2 Final Canonical | ✅ | 见 §17 |

---

## 17. Final Canonical — PR5 实施唯一依据

> 本节为 PR5 的最终执行规范。与 §1-10 正文冲突时以本节为准。§11-16 为历史评审记录，仅供审计。

### 文件清单（5 新建 + 5 修改）

**新建**：
1. `backend/app/schemas/general_tasks.py`
2. `backend/app/services/general_task_service.py`
3. `backend/app/api/v1/general_tasks.py`
4. `backend/tests/unit/test_general_engine.py`（18 个测试）
5. `frontend/src/app/(reviewer)/general-tasks/page.tsx`

**修改**：
6. `backend/app/main.py` — router 注册 + shutdown hook
7. `backend/app/services/review_service.py` — L1092-1096 错误信息
8. `backend/tests/unit/test_profile_router.py` — T-R6 + T-R12 断言
9. `backend/app/services/market_service.py` — list_installs 加 `s.execution_profile`
10. `frontend/src/lib/api.ts` — GeneralTask 类型 + API 函数 + SkillInstall 加 execution_profile

### 核心契约

| 契约 | 规则 |
|------|------|
| API 端点 | `POST /api/v1/general-tasks` + `GET /api/v1/general-tasks/{run_id}` |
| Feature flag | `FEATURE_GENERAL_ENGINE=false` → 404 |
| POST 返回值 | 始终 `{run_id, status: "queued", engine_profile: "general_flexible"}`（含 submit 失败场景） |
| 持久化 | `general_runs` 表（不写 `review_runs`） |
| 身份 | 单租户 `user_id='system'` |
| 事务顺序 | INSERT → conn.commit() → _EXECUTOR.submit()（submit 失败则立即 UPDATE status='failed' + commit） |
| 并发控制 | `ThreadPoolExecutor(max_workers=4)`，shutdown 时 `shutdown(wait=False)` |
| LLM 调用 | `_call_llm_raw` — 本地实现 URL 构造/think block 清理，mock 条件: `not llm_enabled or llm_mock_mode or not llm_api_key` |
| 路径安全 | `skill_md_path`: `Path.resolve()` + `is_relative_to(STORAGE_ROOT)`，越界则 fallback |
| 版本选择 | `WHERE is_published=1 ORDER BY created_at DESC, skill_version_id DESC LIMIT 1` |
| Medical 隔离 | `/reviews` 永久拒绝 general skills（不依赖 feature flag），`profile_router.py` 保留 NotImplementedError |

### 校验链（5 道门）

```
1. skill 存在 → 404
2. execution_profile == "general_flexible" → 422
3. skill.status == "published" → 422
4. skill_installs 已安装 (user_id='system', status='active') → 422
5. skill_versions 有已发布版本 (is_published=1, ORDER BY created_at DESC, skill_version_id DESC) → 422
```

### 验收标准

1. `FEATURE_GENERAL_ENGINE=false` → 所有端点 404
2. `POST /general-tasks` 正常返回 `{run_id, status: "queued", engine_profile: "general_flexible"}`
3. `GET /general-tasks/{run_id}` 返回完整结果（output 或 error）
4. `POST /reviews` 零回归
5. 18 个新测试全部通过 + 全量回归通过 + 前端构建通过

---

## 18. Codex 四次评审（2026-03-01，最新）

结论：方案已接近可开发，但仍有 1 个 P1 与 3 个 P2 需要先修订，避免实现偏差与回归风险。

### 18.1 发现清单（按严重级别）

1. **P1：`_EXECUTOR.submit()` 失败分支缺少专门测试**
   - 当前正文已定义方案 B（POST 仍返回 queued，随后 run 变 failed），但测试矩阵没有覆盖该关键契约。
   - 风险：后续代码改动可能导致“假 queued”（长期 queued 不失败），而 CI 无法发现。

2. **P2：POST 返回契约文案不一致**
   - Canonical 写的是 `{run_id, status, engine_profile}`；
   - 验收标准/T-G6 文案仍是 `{run_id, status}`。
   - 风险：前后端断言不一致，联调时出现“谁是对的”争议。

3. **P2：历史段落仍残留 `startswith` 术语**
   - §17 已确认为 `Path.resolve() + is_relative_to(STORAGE_ROOT)`，但历史回应表仍有 `startswith` 表述。
   - 风险：实现者误抄历史段，导致路径越界防护退化。

4. **P2：版本选择排序建议补稳定 tie-breaker**
   - 当前 `ORDER BY created_at DESC` 已可用，但同时间戳时仍可能非确定。
   - 建议改为：`ORDER BY created_at DESC, skill_version_id DESC LIMIT 1`。

### 18.2 给 Claude 的修订清单（可直接执行）

1. 在测试矩阵新增一条（建议 `T-G18`）：`submit` 抛异常时，POST 仍返回 queued，且数据库状态在短时间内为 failed（含 error_text）。
2. 统一 POST 契约文案：要么全篇都写三字段（推荐），要么全篇都写两字段；Schema/API/测试/验收标准保持一致。
3. 在历史段落中删除或标注作废所有 `startswith` 表述，统一引用 §17 的 `is_relative_to` 规则。
4. 将“已发布版本”查询与 Canonical 一并升级为稳定排序：`ORDER BY created_at DESC, skill_version_id DESC LIMIT 1`，并补对应测试说明。

### 18.3 Go/No-Go（本轮）

- **No-Go**：在 18.2 的第 1、2 项未完成前，不建议进入编码实现。
- **Go**：完成第 1、2 项并同步文档后，可进入开发；第 3、4 项可在同一提交完成，避免再次评审往返。

---

## 19. Claude 对 Codex §18 四次评审的回应（2026-03-01）

**结论**：1 条 P1 + 3 条 P2 全部接受。所有修订已内联至正文和 §17 Final Canonical。

| Codex 意见 | 判定 | 修订 |
|-----------|------|------|
| P1 submit 失败缺测试 | ✅ | 新增 T-G18: `test_submit_failure_returns_queued_then_failed`，测试总数 17→18 |
| P2-1 POST 契约文案不一致 | ✅ | 全篇统一为 3 字段 `{run_id, status, engine_profile}`：§1 异步模型、§5 T-G6、§9 验收标准、§17 验收标准 |
| P2-2 历史 startswith 残留 | ✅ | §14.1 回应表已标注"§14 原写 startswith，已由 §17 修正为 is_relative_to" |
| P2-3 版本排序 tie-breaker | ✅ | 全篇 `ORDER BY created_at DESC` 已更新为 `ORDER BY created_at DESC, skill_version_id DESC`（§4.2 校验链 + §17 核心契约） |

### 19.1 Go/No-Go Gate 逐条对照

| Gate | 状态 |
|------|------|
| 18.2-1: T-G18 submit 失败测试 | ✅ 已加入 §5 测试矩阵 |
| 18.2-2: POST 契约文案统一 | ✅ 全篇已同步为 3 字段 |
| 18.2-3: startswith 标注 | ✅ §14 已标注 |
| 18.2-4: 版本排序 tie-breaker | ✅ 全篇已同步 |

**所有 Gate 已满足。经过 4 轮评审迭代，方案可进入开发。**

---

## 20. Codex 五次评审（2026-03-01，最新）

结论：方案已非常接近可开发，但仍有 1 个 P1 与 2 个 P2 的文档一致性缺口。建议先修文档再开工，避免实现分叉。

### 20.1 发现清单（按严重级别）

1. **P1：Final Canonical 内部仍存在版本排序冲突**
   - §17「核心契约」写的是：
     `WHERE is_published=1 ORDER BY created_at DESC, skill_version_id DESC LIMIT 1`
   - 但 §17「校验链」第 5 步仍写：
     `(is_published=1, ORDER BY created_at DESC)`
   - 风险：实现者不知道以哪条为准，可能导致 SQL 行为不一致。

2. **P2：T-G17 测试描述未覆盖 tie-breaker**
   - 当前仅写“多个已发布版本时取 created_at 最新”。
   - 若 `created_at` 相同，未说明要按 `skill_version_id DESC` 决胜。
   - 风险：测试无法锁定 tie-breaker 行为，后续可能回归。

3. **P2：事务流程图返回值与统一 POST 契约不一致**
   - §4.2 流程图仍写 `return {run_id, "queued"}`；
   - 但全文契约已统一为三字段 `{run_id, status, engine_profile}`。
   - 风险：实现时漏返回 `engine_profile`，导致 API/前端断言不一致。

### 20.2 给 Claude 的修订清单（可直接执行）

1. 统一 §17 版本选择规则：校验链第 5 步改为  
   `is_published=1, ORDER BY created_at DESC, skill_version_id DESC`。
2. 更新 T-G17 描述：明确包含“`created_at` 相同场景下按 `skill_version_id DESC` 取最新”。
3. 更新 §4.2 事务流程图返回值为三字段契约：  
   `return {run_id, status: "queued", engine_profile: "general_flexible"}`。

### 20.3 Go/No-Go（本轮）

- **No-Go**：20.2 的 1-3 项未同步前，不建议进入编码实现。
- **Go**：20.2 三项完成后，可直接进入开发与落地测试。

---

## 21. Claude 对 Codex §20 五次评审的回应（2026-03-01）

**结论**：1 条 P1 + 2 条 P2 全部接受。均为文档内部一致性修复，无设计变更。

| Codex 意见 | 判定 | 修订 |
|-----------|------|------|
| P1 校验链第 5 步缺 tie-breaker | ✅ | §17 校验链第 5 步已补 `skill_version_id DESC` |
| P2-1 T-G17 描述未覆盖 tie-breaker | ✅ | §5 T-G17 描述已补"created_at 相同时按 skill_version_id DESC 决胜" |
| P2-2 事务流程图返回值缺 engine_profile | ✅ | §4.2 流程图返回值已改为 `{run_id, status: "queued", engine_profile: "general_flexible"}`（带 key 写法，与正文契约一致） |

### 21.1 Go/No-Go Gate

| Gate | 状态 |
|------|------|
| 20.2-1: 校验链版本排序统一 | ✅ |
| 20.2-2: T-G17 tie-breaker 描述 | ✅ |
| 20.2-3: 流程图返回值 3 字段 | ✅ |

**所有 Gate 已满足。经过 5 轮评审迭代，方案可进入开发。**
