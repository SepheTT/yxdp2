# 方案 B：完整 Skill Eval 循环实施计划

> 目标：在现有 general_flexible Skill 平台上，接入类 skill-creator 的"自动化测试 → 评分 → 人工审评 → LLM 改进 → 迭代"闭环。

## 一、背景与现状

### 已有能力（不需要改动）

| 能力 | 对应代码 | 状态 |
|------|---------|------|
| SKILL.md 标准格式 | `skillmd_parser.py` | 已完成 |
| Bundle 支持（scripts/references/assets） | `github_import_service.py` + `compatibility_scanner.py` | 已完成 |
| 4 条创建路径（直接/Markdown/URL/AI-Create） | `skills.py` + `skill_studio.py` | 已完成 |
| General Skill 执行（default + deep_agent） | `general_task_service.py` | 已完成 |
| 沙箱执行 + 文件挂载 | `general_agent_runtime_service.py` + Docker | 已完成 |
| 异步任务执行 | `ThreadPoolExecutor`（general_task_service） + ARQ Worker | 已完成 |

### 缺失能力（本方案要补）

1. **Eval 测试用例管理** — 无法为一个 skill 定义一组测试输入和期望输出
2. **自动化对比测试** — 无法并行跑 with-skill / without-skill 做对比
3. **结构化评分** — 无法用 LLM 自动判断"输出是否满足预期"
4. **人工审评界面** — 无法让用户逐个查看测试结果并写反馈
5. **LLM 自动改进** — 无法根据反馈自动改写 SKILL.md / prompt_template
6. **迭代历史追踪** — 无法记录每轮改进的效果变化

## 二、架构设计

### 执行流程

```
用户配置测试用例
       ↓
触发评测（POST /skills/{id}/evals/run）
       ↓
┌──────────────────────────────────────┐
│  skill_eval_service.py               │
│                                      │
│  for each test_case:                 │
│    ├─ submit with-skill task ──→ ThreadPoolExecutor │
│    └─ submit without-skill task ──→ ThreadPoolExecutor │
│                                      │
│  等待所有任务完成                      │
│  收集结果 → skill_eval_runs 表         │
└──────────────────────────────────────┘
       ↓
LLM 评分（grading）
       ↓
前端展示对比结果
       ↓
用户写反馈 → skill_eval_feedback 表
       ↓
LLM 自动改进 → 新 skill_version
       ↓
下一轮迭代（iteration+1）
```

### 核心设计决策

**Q: 为什么用 `general_task_service.run_skill_sync()` 而不是 ARQ？**
A: general_task_service 已有完整的执行链路（prompt 渲染、KB 检索、deep_agent 沙箱、审计记录）。用 ARQ 需要重建这些能力。eval 整体在后台线程异步执行（见 D1），不阻塞 API handler。

**Q: without-skill 的 baseline 怎么跑？**
A: 两种策略（在 `skill_eval_iterations.eval_config_json` 中配置）：
- **`bare_llm`**（默认）：相同 user input，system_prompt="You are a helpful assistant."，通过 `_call_llm_with_tools(messages, tools=[])` 调用（`general_task_service.py:785`）
- **`previous_version`**：用同 skill 的上一个 version 跑 `run_skill_sync()`

两种 baseline **都经过同样的 assertions 评分**，以计算 delta。

**Q: 评分怎么做？**
A: 每个测试用例定义 N 个 assertions。用 `_call_llm_with_tools(messages, tools=[])` 做 grader（`general_task_service.py:785`）。with_skill 和 without_skill 两份输出**都独立评分**，计算 `delta = with_pass_rate - without_pass_rate`。

**Q: 并行执行模型？**（R1-D1）
A: `POST /run` 仅创建 iteration 记录（`status=pending`），立即返回 `iteration_id`。后台提交到独立 `_EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=8)` 异步执行。每个 case 的 with/without 作为独立 Future 提交，每个 worker 用 `get_conn()` 获取独立连接。前端轮询 `GET /iterations/{id}` 看状态和进度。

**Q: 如何保证评测可复现？**（R2-D2，R5 修正，R8 补全链路）
A: **Best-effort 可复现**，不承诺 bit-exact。

三条执行链路各自的模型锁定方式：

| 链路 | 当前模型来源 | eval-time override 方案 |
|------|------------|----------------------|
| **with_skill** (`run_skill_sync`) | `_extract_model_config(version)`，仅 `source == "prompt_editor"` 时生效 | `run_skill_sync()` 新增 `model_override` + `temperature_override` 参数 |
| **bare_llm baseline** (`_call_llm_with_tools`) | 直接传参 | `model=eval_config["eval_model"], temperature=eval_config["eval_temperature"]` |
| **previous_version baseline** (`run_skill_sync`) | 同 with_skill | 同 with_skill |
| **grader** (`_call_llm_with_tools`) | 直接传参 | `model=eval_config["grader_model"], temperature=eval_config["grader_temperature"]` |

具体措施：
1. `eval_config_json` 锁定 `eval_model`、`eval_temperature`（默认 0）、`grader_model`、`grader_temperature`（默认 0）
2. **with_skill / previous_version 链路（R9 修复：不 patch version dict）**：
   - **问题**：`_extract_model_config()`（`general_task_service.py:1171`）仅在 `output_schema_json.source == "prompt_editor"` 时读取 `model_config`。markdown import / general skill 的 `output_schema_json` 为 `{}`，patch 该字段无效
   - **方案**：给 `run_skill_sync()` 新增可选参数 `model_override: str | None = None, temperature_override: float | None = None`。在内部 `_execute_default_prompt_call()` 和 `_run_deep_agent_task()` 中，override 值优先于 `_extract_model_config()` 返回值：
   ```python
   # general_task_service.py — 修改点
   def run_skill_sync(conn, *, skill_id, version, input_text,
                      user_id="system", is_admin=False, safe_mode=False,
                      runtime_file_ids=None,
                      model_override=None, temperature_override=None):
       ...

   def _execute_default_prompt_call(version, input_text, *, tools=None,
                                    tool_executors=None, run_id=None,
                                    model_override=None, temperature_override=None):
       mc = _extract_model_config(version)
       model = model_override or mc.get("model", "")
       temperature = temperature_override if temperature_override is not None else mc.get("temperature")
       ...
   ```
   - eval service 调用：`run_skill_sync(conn, ..., model_override=eval_config["eval_model"], temperature_override=eval_config["eval_temperature"])`
   - 改动范围小（2 个函数签名 + 2 行优先级判断），不影响非 eval 调用方（默认 None = 不 override）
3. **grader 链路**：`grade_iteration()` 显式传 `model=eval_config["grader_model"], temperature=eval_config["grader_temperature"]`
4. **不承诺 seed**：当前 helper 无 `seed` 参数，temperature=0 已是最佳近似
5. 跨 iteration 的通过率变化**大概率**可归因到 prompt 改进，但不是数学保证

**Q: improved imported skill 的定位是什么？**（R5/R6-D7）
A: **转为可独立发布的 native version**。`_clone_version_with_overlay()` 将字段分三类处理：

| 类别 | 字段 | 处理 | 理由 |
|------|------|------|------|
| **运行时能力（保留）** | `bundle_root_path`, `skill_md_path`, `pack_format`, `runtime_mode`, `runtime_status`, `agent_policy_json`, **`compatibility_report_json`** | 原样复制 | `compatibility_report_json` 中的 `required_capabilities`（如 `node_runtime`）被 `general_task_service.py:992` 提取后传给 deep_agent 决定是否暴露 Node.js。清空会导致 JS bundle 能力丢失（R7 修复） |
| **发布 provenance（清除）** | `origin_listing_id`, `source_ref`, `bundle_status` | → NULL | 解除 listing 绑定，使 improved version 走通用 `publish_version()` |
| **兼容性状态（清除）** | `compatibility_status` | → NULL | improve 改写了 prompt，原兼容性评估不再适用；但 `compatibility_report_json` 保留以维持运行时能力 |
| **overlay** | `logic_notes`, `version_label` | 新值 | improve 产出 |
| **重置** | `is_published`, `validation_result` | 0, 'warn' | 新版本需要重新发布 |

关键区分：`compatibility_report_json`（运行时能力数据）≠ `compatibility_status`（发布流程判断）。前者保留，后者清除。

**Q: eval API 写权限的 ownership 模型？**（R5/R6-D8，R7 修正）
A: **使用 `skills.updated_by` 作为 owner 代理**，但需要先补齐写入链路（R7 发现当前 `create_skill()` 不写 `updated_by`）。

**前置修复（本方案 prerequisite，在 eval 表迁移之前完成）**：

`create_skill()` 是所有创建路径的汇聚点，修改它即覆盖全部链路：

| # | 修改点 | 说明 |
|---|--------|------|
| 1 | `skill_service.py:create_skill()` | INSERT 增加 `updated_by` 列，值从 `payload.get("updated_by", "system")` 获取 |
| 2 | `skills.py:POST /skills` | payload 中加 `"updated_by": user_id`（`Depends(get_user_id)`） |
| 3 | `skill_studio.py:_execute_create_skill` | payload 中加 `"updated_by": context["user_id"]` |
| 4 | `skills.py:import_markdown_to_skill` | overrides 中加 `"updated_by": user_id`（R8 补充：该路径通过 `create_skill_from_markdown` → `_create_general_skill` / `_create_medical_skill` → `create_skill()`） |
| 5 | `skills.py:import_skill_from_url` | 该路径已是 `require_admin`，overrides 中加 `"updated_by": "admin"` |
| 6 | `github_import_service.py` | GitHub 导入也调 `create_skill()`，payload 加 `"updated_by": user_id or "admin"` |
| 7 | 旧数据回填 | DB migration: `UPDATE skills SET updated_by = 'admin' WHERE updated_by IS NULL` |

`create_skill_from_markdown()` 本身不需要改签名——它把 overrides dict 透传到内部 `create_skill()` 调用，只要 overrides 中包含 `updated_by` 即可。

写操作权限检查：`user_id == skill.updated_by or require_admin`。`updated_by` 为 NULL 的 skill 仅 admin 可操作（回填后不应再出现 NULL）。

**Q: 文件型 case 的 baseline 策略？**（R5/R6-D9，R7 修正统计口径）
A: **文件型 case 强制 `previous_version` baseline**。若 case 有 `input_files` 且 `baseline_strategy == 'bare_llm'`，自动降级为 `previous_version`（`bare_llm` 无法处理文件输入，delta 会掺入输入条件不一致的偏差）。若无 previous version 可用，该 case 的 baseline 标记为 `skipped`（`output_text=null, error_text='no baseline available'`）。

**Delta 统计采用 paired-only 口径**（R7 修复）：
- `with_pass_rate` 和 `without_pass_rate` 仅在 **both sides 都有有效结果的 case** 上计算
- `delta = with_pass_rate - without_pass_rate`（同一批 case 上的配对比较）
- `summary_json` 增加 `paired_case_count`（参与 delta 的 case 数）和 `skipped_case_count`（baseline 被 skip 的 case 数）
- 若 `skipped_case_count > 0`，前端展示 delta 时附注"N 个文件型用例未纳入对比"

## 三、数据库表设计

### 新增 5 张表

> **类型约定**：与项目现有表保持一致，使用 `TEXT` 存 JSON（非 JSONB）和 ISO 时间戳。

```sql
-- 1. 测试用例（软删除，不做物理 DELETE）
CREATE TABLE skill_eval_cases (
    case_id         TEXT PRIMARY KEY,
    skill_id        TEXT NOT NULL REFERENCES skills(skill_id),
    case_name       TEXT NOT NULL,            -- 简短描述，如 "查询感染防控联系人"
    input_text      TEXT NOT NULL,            -- 模拟用户输入
    input_files     TEXT,                     -- JSON array of file_ids（可选）
    expected_output TEXT,                     -- 期望输出的自然语言描述
    assertions      TEXT,                     -- JSON array: [{"text": "...", "weight": 1.0}]
    is_active       BOOLEAN DEFAULT TRUE,     -- 删除时置 FALSE，不做物理 DELETE
    created_at      TEXT NOT NULL,
    updated_at      TEXT
);

-- 2. 迭代轮次
CREATE TABLE skill_eval_iterations (
    iteration_id     TEXT PRIMARY KEY,
    skill_id         TEXT NOT NULL REFERENCES skills(skill_id),
    version_id       TEXT NOT NULL,           -- 本轮测试的 skill_version_id
    iteration_number INTEGER NOT NULL,        -- 1, 2, 3...
    status           TEXT NOT NULL DEFAULT 'pending',  -- pending/running/grading/review/completed/failed
    progress_json    TEXT,                    -- {"completed": 3, "total": 10, "current_case": "..."}
    summary_json     TEXT,                    -- {with_pass_rate, without_pass_rate, delta, total_cases, paired_case_count, skipped_case_count}
    eval_config_json TEXT,                    -- 锁定评测参数: {eval_model, eval_temperature, grader_model, grader_temperature, baseline_strategy}
    created_at       TEXT NOT NULL,
    completed_at     TEXT,
    UNIQUE(skill_id, iteration_number)
);

-- 3. 单次运行结果（含 case 快照）
CREATE TABLE skill_eval_runs (
    eval_run_id      TEXT PRIMARY KEY,
    iteration_id     TEXT NOT NULL REFERENCES skill_eval_iterations(iteration_id),
    case_id          TEXT NOT NULL REFERENCES skill_eval_cases(case_id),
    case_snapshot    TEXT NOT NULL,           -- 运行时冻结的完整 case payload（JSON）
    run_type         TEXT NOT NULL,           -- 'with_skill' | 'without_skill'
    general_run_id   TEXT,                    -- 关联 general_runs（with_skill 必有值；without_skill 中 previous_version 策略也有值，bare_llm 策略为 NULL）
    output_text      TEXT,                    -- LLM 实际输出
    artifacts_json   TEXT,                    -- deep_agent 产出的文件
    duration_ms      INTEGER,
    error_text       TEXT,
    created_at       TEXT NOT NULL
);

-- 4. 评分结果（with_skill 和 without_skill 都评分）
CREATE TABLE skill_eval_gradings (
    grading_id      TEXT PRIMARY KEY,
    eval_run_id     TEXT NOT NULL REFERENCES skill_eval_runs(eval_run_id),
    assertions_json TEXT NOT NULL,            -- [{text, passed, evidence}]
    pass_rate       REAL,                     -- 0.0 ~ 1.0
    graded_at       TEXT NOT NULL
);

-- 5. 用户反馈（R5 修复：用 record 存在性区分"已审评"和"未审评"）
--    improve_skill 只处理有 feedback record 的 case：
--      feedback_text='' → 用户已审评且满意（不纳入改进 prompt）
--      feedback_text≠'' → 用户已审评且有意见（纳入改进 prompt）
--      无 record       → 用户尚未审评该 case（improve_skill 跳过）
CREATE TABLE skill_eval_feedback (
    feedback_id   TEXT PRIMARY KEY,
    iteration_id  TEXT NOT NULL REFERENCES skill_eval_iterations(iteration_id),
    case_id       TEXT NOT NULL REFERENCES skill_eval_cases(case_id),
    user_id       TEXT NOT NULL DEFAULT 'default',
    feedback_text TEXT NOT NULL DEFAULT '',   -- 空 = 已审评且满意
    submitted_at  TEXT NOT NULL,
    UNIQUE(iteration_id, case_id, user_id)
);
```

**设计决策**：
- **D3（R2 修复）**：`skill_eval_runs.case_snapshot` 冻结运行时的完整 case payload。即使后续修改或软删除 case，历史 iteration 的 benchmark 数据不受影响。
- **D4（R1 修复）**：删除 `claims_json`（Grader prompt 不产生 claims）。删除 `tokens_used`（底层 LLM 函数暂不暴露 usage，token 趋势留 Phase 2）。
- **D5（R2 修复）**：`eval_config_json` 锁定评测时的模型和 temperature。默认 `eval_temperature=0`、`grader_temperature=0`，保证结果可归因到 prompt 改进。
- **D6（R1 修复）**：`feedback` 增加 `user_id` + `UNIQUE(iteration_id, case_id, user_id)`。

### 与现有代码的集成约束（冲突检查 R4 补充）

**C1（Critical）：`delete_skill()` 级联清理**

现有 `skill_service.py:668` 的 `delete_skill()` 按顺序清理 `sandbox_runs → general_runs → skill_installs → skill_market_listings → skill_data_tables → skill_kb_bindings → skill_versions → skills`。新增的 5 张 eval 表有 FK 引用 `skills(skill_id)` 和 `skill_eval_cases(case_id)`，不更新会导致 FK 约束报错。

**实施要求**：在 `delete_skill()` 中增加 eval 表清理，顺序为（在删 `skill_versions` 之前）：
```python
execute(conn, "DELETE FROM skill_eval_feedback WHERE case_id IN (SELECT case_id FROM skill_eval_cases WHERE skill_id = %s)", (skill_id,))
execute(conn, "DELETE FROM skill_eval_gradings WHERE eval_run_id IN (SELECT eval_run_id FROM skill_eval_runs WHERE iteration_id IN (SELECT iteration_id FROM skill_eval_iterations WHERE skill_id = %s))", (skill_id,))
execute(conn, "DELETE FROM skill_eval_runs WHERE iteration_id IN (SELECT iteration_id FROM skill_eval_iterations WHERE skill_id = %s)", (skill_id,))
execute(conn, "DELETE FROM skill_eval_iterations WHERE skill_id = %s", (skill_id,))
execute(conn, "DELETE FROM skill_eval_cases WHERE skill_id = %s", (skill_id,))
```

**C2（Critical）：`improve_skill` 元数据复制 — 不能直接调 `create_skill_version()`**

现有 `create_skill_version()`（`skill_service.py:633`）的 INSERT 只覆盖 18 个字段，缺失 `pack_format`、`skill_md_path`、`bundle_root_path`、`runtime_status`、`runtime_error_text`、`source_ref`、`compatibility_status`、`compatibility_report_json`、`origin_listing_id`、`bundle_status` 共 10 个列。`_execute_update_skill_prompt()`（`skill_studio.py:1264`）同样缺失这些字段，**不能**作为"完整复制"基准。

**实施要求**：`improve_skill` 用 raw SQL 从当前 version 复制，但**必须清除 provenance 字段**：
```python
def _clone_version_with_overlay(conn, source_version_id: str, overlay: dict) -> str:
    """从 source version 复制运行时元数据，清除 provenance 字段，overlay 指定字段。"""
    new_id = str(uuid.uuid4())
    # SELECT * 获取完整 row
    # 保留的运行时字段：bundle_root_path, skill_md_path, pack_format,
    #   runtime_mode, runtime_status, agent_policy_json
    # 保留的运行时能力字段（R7 修复：compatibility_report_json 也保留）：
    #   bundle_root_path, skill_md_path, pack_format,
    #   runtime_mode, runtime_status, agent_policy_json,
    #   compatibility_report_json  ← 含 required_capabilities (如 node_runtime)
    #                                 被 general_task_service.py:992 用于 deep_agent
    # 清除的发布 provenance 字段：
    #   origin_listing_id = NULL   ← 解除 listing 绑定
    #   source_ref = NULL
    #   bundle_status = NULL
    # 清除的兼容性状态（不含 report）：
    #   compatibility_status = NULL  ← 原评估不再适用，但 report 保留
    # 重置的字段：
    #   is_published = 0, validation_result = 'warn'
    # overlay：logic_notes + version_label
```
**R5 修复**：`publish_version()`（`skill_service.py:1196`）会拒绝任何带 `origin_listing_id` 的版本。清除发布 provenance 后走通用 `publish_version()`。
**R7 修复**：`compatibility_report_json` 从"清除"改为"保留"。该字段中的 `required_capabilities`（如 `node_runtime`）被 `general_task_service.py:992` → `general_agent_runtime_service.py:265` 用于决定 deep_agent 是否暴露 Node.js。清空会导致 JS bundle 能力退化。

**C3（Medium）：`_EVAL_EXECUTOR` 生命周期接入 `main.py`**

现有 `main.py:112-117` shutdown 只关闭 `general_task_service._EXECUTOR`。

**实施要求**：在 `shutdown()` 中增加：
```python
from app.services.skill_eval_service import _EVAL_EXECUTOR as _EVAL_EX
_EVAL_EX.shutdown(wait=False)
```

**C4（Medium）：Router 注册方式**

**实施要求**：eval router 注册在 `main.py` 的 `if settings.feature_skill_studio:` 块内（与 `skill_studio_router` 同级）：
```python
if settings.feature_skill_studio:
    from app.api.v1.skill_studio import router as skill_studio_router
    from app.api.v1.skill_eval import router as skill_eval_router
    app.include_router(skill_studio_router, prefix=settings.api_prefix)
    app.include_router(skill_eval_router, prefix=settings.api_prefix)
```

**C5（Low）：DB 表定义格式**

5 张新表需在 `database_pg.py` 中用 SQLAlchemy `Table()` 定义（与 `skills`、`skill_versions` 等一致），不是 raw DDL。`init_db()` 的 `metadata.create_all()` 会自动建表。

## 四、后端实现

### 4.1 新增 Service: `skill_eval_service.py`

核心函数：

```python
from concurrent.futures import ThreadPoolExecutor, as_completed

# 独立 executor，不与正常用户任务争抢 _EXECUTOR（max_workers=4）
_EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="skill-eval")

# ─── 测试用例 CRUD ────────────────────────────
def create_eval_case(conn, skill_id, payload) -> dict
def list_eval_cases(conn, skill_id) -> list[dict]
def update_eval_case(conn, case_id, payload) -> dict
def deactivate_eval_case(conn, case_id) -> None
    """软删除：is_active = FALSE。不做物理 DELETE（历史 run 有 FK 引用）。"""

# ─── 评测执行（异步后台） ────────────────────────
def start_eval_iteration(conn, skill_id, version_id, *, eval_config: dict | None = None) -> str
    """
    1. 创建 iteration 记录（status=pending, eval_config_json 锁定参数）
    2. 提交 _run_eval_iteration 到 _EVAL_EXECUTOR
    3. 立即返回 iteration_id（不阻塞 API handler）
    """

def _run_eval_iteration(iteration_id: str) -> None:
    """后台线程执行。每个 worker 用 get_conn() 获取独立连接。

    1. 更新 status=running
    2. 加载该 version 的 skill 配置
    3. 加载所有 active cases
    4. 对每个 case 提交 2 个 Future:
       a. with_skill: 调 run_skill_sync()（独立 conn）
       b. without_skill: 调 _run_baseline()（独立 conn）
    5. 用 as_completed() 收集结果 → 写 skill_eval_runs（含 case_snapshot）
    6. 更新 progress_json（已完成数 / 总数）
    7. status=grading → 调 grade_iteration()
    8. status=review → 等用户反馈
    """

# ─── Iteration 状态机（R8 补充） ─────────────────
# pending → running → grading → review → completed
#
# 转换触发条件：
#   pending → running   : _run_eval_iteration() 开始执行
#   running → grading   : 所有 case 的 with/without runs 完成
#   grading → review    : grade_iteration() 完成
#   review → completed  : 以下两种触发方式（先到先得）：
#     a) 用户调 POST /iterations/{id}/improve → improve_skill 完成后
#        自动将 iteration 标记为 completed（completed_at = now）
#     b) 用户调 POST /iterations/{id}/complete → 手动结束评审
#        （不触发 improve，仅关闭迭代）
#   任何阶段 → failed   : 执行或评分过程中发生不可恢复错误
#
# completed_at 写入时机：状态转为 completed 或 failed 时

def _run_baseline(input_text: str, *, input_files: list[str] | None = None,
                  eval_config: dict) -> dict:
    """执行 baseline 调用。

    策略选择（R5 修复：文件型 case 强制 previous_version）：
    - 若 case 有 input_files 且 baseline_strategy == 'bare_llm'，
      自动降级为 'previous_version'（bare_llm 无法处理文件输入，
      对比不公平）。若无 previous_version 可用，该 case 的 baseline
      标记为 skipped（output_text=null, error_text='no baseline available'）。

    bare_llm 策略（仅纯文本 case）：
      _call_llm_with_tools(
        [{"role": "system", "content": "You are a helpful assistant."},
         {"role": "user", "content": input_text}],
        tools=[],
        model=eval_config.get("eval_model", ""),
        temperature=eval_config.get("eval_temperature", 0),
      )

    previous_version 策略：
      run_skill_sync(conn, version=prev_version,
                     input_text=input_text, runtime_file_ids=input_files, ...)

    返回 {"output_text": str | None, "duration_ms": int, "error_text": str | None}
    """

# ─── 评分（with_skill 和 without_skill 都评分） ──
def grade_iteration(conn, iteration_id) -> None
    """
    对 with_skill 和 without_skill 的每个 run 都评分：
      1. 从 case_snapshot 读取 assertions
      2. 构造 grader prompt（assertions + 实际输出）
      3. 调 _call_llm_with_tools(messages, tools=[],
             model=eval_config["grader_model"],
             temperature=eval_config["grader_temperature"])
      4. 解析 JSON（失败 retry 1 次，仍失败标记 pass_rate=null）
      5. 写入 skill_eval_gradings
    汇总（R7 修复：paired-only 口径）:
      仅取 both sides 都有有效结果的 case（baseline skipped 的不参与）
      with_pass_rate = avg(paired with_skill runs 的 pass_rate)
      without_pass_rate = avg(paired without_skill runs 的 pass_rate)
      delta = with_pass_rate - without_pass_rate
      paired_case_count = 参与 delta 的 case 数
      skipped_case_count = baseline 被 skip 的 case 数
    → 更新 iteration summary_json
    """

# ─── 反馈与改进 ───────────────────────────────
def submit_feedback(conn, iteration_id, user_id, feedbacks: list[dict]) -> None
def improve_skill(conn, skill_id, iteration_id) -> dict
    """
    1. 读取当前 version 的完整 row（SELECT * FROM skill_versions WHERE ...）
    2. 读取已审评 case 的评分结果 + 用户反馈（仅 feedback record 存在的 case；
       无 record = 未审评，跳过）
    3. 构造 improvement prompt（当前 prompt + 失败案例 + 反馈）
    4. 调 LLM 生成改进后的 prompt
    5. 调 _clone_version_with_overlay()：
       - 保留运行时能力：bundle_root_path, skill_md_path, pack_format,
         runtime_mode, runtime_status, agent_policy_json,
         compatibility_report_json（含 required_capabilities，R7 修复）
       - 清除发布 provenance：origin_listing_id=NULL, source_ref=NULL,
         bundle_status=NULL
       - 清除兼容性状态：compatibility_status=NULL
       - overlay：logic_notes + version_label
       - 重置：is_published=0, validation_result='warn'
    6. 不自动 publish — 返回 version_id 让用户在下一轮 eval 中显式指定
    """

# ─── 查询 ─────────────────────────────────────
def get_iteration_detail(conn, iteration_id) -> dict
def list_iterations(conn, skill_id) -> list[dict]
def get_benchmark(conn, skill_id) -> dict  # 跨迭代汇总（Phase 1 不含 token 趋势）
```

### 4.2 Grader Prompt 设计

> **调用方式**：`_call_llm_with_tools(messages, tools=[], temperature=0)`（`general_task_service.py:785`）。
> **容错**：JSON 解析失败 → retry 1 次（在 prompt 末尾追加 "上一次输出不是合法 JSON，请只输出 JSON"）。
> 仍失败 → 该 run 的 `pass_rate` 记为 `null`，在 summary 中标为 `grading_failed`。

```python
GRADER_SYSTEM_PROMPT = """你是一个评分器。给定一组断言（assertions）和一段实际输出，
逐条判断每个断言是否通过。

规则：
- PASS：输出中有明确证据支持该断言
- FAIL：无证据，或证据与断言矛盾
- 给出具体的 evidence（引用原文）
- 不要部分通过，每个断言非 PASS 即 FAIL

输出格式（严格 JSON，不要包含 markdown 代码块标记）：
{
  "results": [
    {"text": "断言原文", "passed": true/false, "evidence": "引用的证据"}
  ]
}
"""
```

### 4.3 Improver Prompt 设计

> **调用方式**：`_call_llm_with_tools(messages, tools=[], temperature=0.3)`
> **输出解析**：优先 regex 提取 `<improved_prompt>...</improved_prompt>`；若无标签，fallback 取全文（去掉开头 "改进后的 prompt：" 等前缀）。解析失败 → 返回错误，不创建新版本。
> **版本创建**：通过 `_clone_version_with_overlay()` 从当前 version 复制运行时能力字段（`bundle_root_path`、`runtime_mode`、`runtime_status`、`pack_format`、`skill_md_path`、`agent_policy_json`、**`compatibility_report_json`**），清除发布 provenance（`origin_listing_id`、`source_ref`、`bundle_status` → NULL）和兼容性状态（`compatibility_status` → NULL），overlay `logic_notes` + `version_label`，重置 `is_published=0`。improved version 转为 native version，走通用 `publish_version()` 发布（见 C2 + D7）。

```python
IMPROVER_SYSTEM_PROMPT = """你是一个 Skill 优化专家。根据测试结果和用户反馈，改进 Skill 的 prompt。

当前 prompt：
{current_prompt}

测试结果摘要（with_skill vs baseline）：
{test_summary}

用户反馈：
{feedback_summary}

改进原则：
1. 从失败案例中概括通用规律，不要只修特例
2. 保持 prompt 精简，删掉无效内容
3. 解释 why 而不是堆 MUST
4. 不要让 prompt 膨胀到超过原来的 2 倍长度

请输出改进后的完整 prompt，用 <improved_prompt> 标签包裹。
"""
```

### 4.4 新增 API 端点

> **权限**：所有端点需要 `Depends(get_user_id)`。写操作（POST/PUT/DELETE）额外检查 `user_id == skill.updated_by` 或 `require_admin`（`skills` 表无 `owner` 字段，`updated_by` 在创建时写入创建者 user_id，语义上等同 owner；如后续需要多人协作可再升级为独立 `owner_user_id` 列）。读操作对所有登录用户开放。
> **限制**：单个 skill 最多 20 个 active cases；同一时刻最多 1 个 running iteration per skill。

```python
# backend/app/api/v1/skill_eval.py

router = APIRouter(prefix="/skills/{skill_id}/evals", tags=["skill-eval"])

@router.get("/cases")                    # 列出测试用例（仅 is_active=TRUE）
@router.post("/cases")                   # 创建测试用例（≤20 个 active）
@router.put("/cases/{case_id}")          # 更新测试用例
@router.post("/cases/{case_id}/deactivate")  # 软删除（is_active=FALSE）

@router.post("/run")                     # 触发一轮评测（异步，返回 iteration_id）
@router.get("/iterations")               # 列出所有迭代（含 summary）
@router.get("/iterations/{iteration_id}")  # 某轮详情（含 runs + gradings）

@router.post("/iterations/{iteration_id}/feedback")  # 提交反馈
@router.post("/iterations/{iteration_id}/improve")   # 触发 LLM 改进 → 自动 status=completed
@router.post("/iterations/{iteration_id}/complete")   # 手动结束评审（不触发 improve）→ status=completed（R8 补充）

@router.get("/benchmark")               # 跨迭代 benchmark（Phase 1 不含 token 趋势）
```

## 五、前端实现

### 5.1 新增页面

#### 页面 1：评测配置页 `/skill-studio/eval/[skillId]`

```
┌─────────────────────────────────────────────────┐
│  ← 返回 Skill 详情            [开始评测]         │
├─────────────────────────────────────────────────┤
│                                                 │
│  测试用例列表                                    │
│  ┌───────────────────────────────────────────┐  │
│  │ #1 查询感染防控联系人        [编辑] [删除]  │  │
│  │    输入: "帮我查一下负责感染防控的..."      │  │
│  │    期望: 包含联系人姓名和电话              │  │
│  │    断言: ✓包含姓名 ✓包含电话 ✓做了表关联   │  │
│  ├───────────────────────────────────────────┤  │
│  │ #2 列出三甲医院地址          [编辑] [删除]  │  │
│  │    输入: "列出所有三级甲等医院的地址"      │  │
│  │    ...                                    │  │
│  └───────────────────────────────────────────┘  │
│                                                 │
│  [+ 添加测试用例]                                │
│                                                 │
│  迭代历史                                        │
│  ┌───────────────────────────────────────────┐  │
│  │ 轮次  版本        通过率    状态    操作    │  │
│  │ #3    v3-improve  85%     completed [查看] │  │
│  │ #2    v2-improve  60%     completed [查看] │  │
│  │ #1    v1-draft    40%     completed [查看] │  │
│  └───────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

#### 页面 2：评测结果对比页 `/skill-studio/eval/[skillId]/iterations/[iterationId]`

```
┌─────────────────────────────────────────────────┐
│  ← 返回评测    测试用例 [< 1/3 >]    [提交反馈]  │
├──────────────────────┬──────────────────────────┤
│                      │                          │
│  With Skill (2/3 ✅) │  Baseline (1/3 ✅)       │
│  ──────────          │  ──────────              │
│  [skill 版本的输出]   │  [baseline 的输出]        │
│                      │                          │
│                      │                          │
├──────────────────────┴──────────────────────────┤
│                                                 │
│  评分对比                    Delta: +33%         │
│           With Skill    Baseline                │
│  ✅/✅ 包含联系人姓名                             │
│  ✅/❌ 包含电话号码    ← skill 优于 baseline      │
│  ❌/❌ 使用了表关联                               │
│                                                 │
│  上一轮输出（折叠）  ▶                            │
│                                                 │
│  反馈                                            │
│  ┌───────────────────────────────────────────┐  │
│  │ 查出来了但没显示机构名称...                  │  │
│  └───────────────────────────────────────────┘  │
└─────────────────────────────────────────────────┘
```

#### 页面 3：Benchmark 汇总页 `/skill-studio/eval/[skillId]/benchmark`

```
┌─────────────────────────────────────────────────┐
│  通过率趋势（with_skill vs baseline）             │
│  100% ┤                                          │
│   80% ┤                    ●───● with_skill      │
│   60% ┤           ●───●                          │
│   40% ┤  ●───●                  ○───○ baseline   │
│   20% ┤  ○───○───○───○                           │
│    0% ┼────┼────┼────┼────┼                      │
│       #1   #2   #3   #4                          │
├─────────────────────────────────────────────────┤
│  各用例明细（with_skill 通过数 / 总断言数）        │
│  ┌──────────────┬──────┬──────┬──────┬──────┐   │
│  │ 测试用例      │ #1   │ #2   │ #3   │ #4   │   │
│  ├──────────────┼──────┼──────┼──────┼──────┤   │
│  │ 查联系人      │ 1/3  │ 2/3  │ 3/3  │ 3/3  │   │
│  │ 列出三甲地址  │ 0/2  │ 1/2  │ 1/2  │ 2/2  │   │
│  │ 交叉职责查询  │ 0/3  │ 0/3  │ 2/3  │ 2/3  │   │
│  └──────────────┴──────┴──────┴──────┴──────┘   │
├─────────────────────────────────────────────────┤
│  耗时趋势                                        │
│  平均响应: 3.2s → 2.8s → 2.5s → 2.4s            │
│  （Token 趋势：Phase 2，需先补底层 usage 采集）    │
└─────────────────────────────────────────────────┘
```

### 5.2 改造现有页面

**Skill 详情页** `/skills/[skillId]`：
- 新增 "评测" Tab 或卡片
- 显示最近一次迭代的通过率
- "进入评测" 按钮跳转到评测配置页

**AI-Create 页** `/skill-studio/ai-create`：
- Skill 创建成功后，弹出提示："是否配置自动化测试用例？"
- 点击后跳转评测配置页

### 5.3 前端类型定义

```typescript
// lib/api.ts 新增

interface EvalCase {
  case_id: string;
  case_name: string;
  input_text: string;
  expected_output: string;
  assertions: { text: string; weight: number }[];
  is_active: boolean;
}

interface EvalIteration {
  iteration_id: string;
  iteration_number: number;
  version_id: string;
  status: 'pending' | 'running' | 'grading' | 'review' | 'completed' | 'failed';
  progress?: { completed: number; total: number; current_case?: string };
  summary?: {
    total_cases: number;
    paired_case_count: number;   // 参与 delta 的 case 数（both sides 有效）
    skipped_case_count: number;  // baseline 被 skip 的 case 数
    with_pass_rate: number;      // 仅 paired cases
    without_pass_rate: number;   // 仅 paired cases
    delta: number;               // with - without（paired-only）
    avg_duration_ms: number;
  };
  eval_config?: {
    eval_model: string;
    eval_temperature: number;
    grader_model: string;
    grader_temperature: number;
    baseline_strategy: 'bare_llm' | 'previous_version';
  };
}

interface EvalRun {
  eval_run_id: string;
  case_id: string;
  case_snapshot: EvalCase;   // 运行时冻结的 case payload
  run_type: 'with_skill' | 'without_skill';
  output_text: string;
  duration_ms: number;
  grading?: {
    assertions: { text: string; passed: boolean; evidence: string }[];
    pass_rate: number;
  };
}

interface EvalFeedback {
  case_id: string;
  feedback_text: string;
}
```

## 六、与理想 skill-creator 的差距总结

| 环节 | 理想版 | 本方案 | 差距 | 影响 |
|------|--------|--------|------|------|
| Skill 创建 | Claude 对话 + SKILL.md | 4 条创建路径 | 无 | 无 |
| Bundle 支持 | scripts/references/assets | GitHub 导入已支持 | 无 | 无 |
| 并行测试 | 独立 subagent | _EVAL_EXECUTOR(8 workers) + run_skill_sync | 小 | 灵活性略低但功能等价 |
| 评分 | 独立 grader agent 读 transcript | _call_llm_with_tools 判断 assertion（双评分） | 小 | 少了过程诊断，but/without 都评分 |
| 评审界面 | 独立 HTML（generate_review.py） | 集成在 Next.js 前端 | 形式不同 | 用户体验更好 |
| 反馈收集 | feedback.json 文件 | DB 表 + API | 形式不同 | 更可靠 |
| LLM 改进 | Anthropic API + extended thinking | 本地 LLM + _call_llm_with_tools(messages, tools=[]) | 小 | 取决于模型能力 |
| 脚本自动提炼 | 观察重复 → 固化 | 未实现 | 中 | deep_agent 场景可后续补 |
| 描述优化 | claude -p 测触发率 | 跳过 | 大但不适用 | BM25 匹配不需要此能力 |

## 七、工作量估算

| 模块 | 内容 | 预估 |
|------|------|------|
| DB Migration | 5 张新表 | 0.5 天 |
| skill_eval_service.py | eval CRUD + 执行 + 评分 + 改进 | 3-4 天 |
| skill_eval API | 8 个端点 | 1.5 天 |
| 前端：评测配置页 | 用例 CRUD + 迭代列表 | 2-3 天 |
| 前端：结果对比页 | with/without 对比 + 评分 + 反馈 | 3-4 天 |
| 前端：Benchmark 页 | 趋势图 + 明细表 | 1-2 天 |
| 现有页面改造 | Skill 详情 + AI-Create 入口 | 1 天 |
| 联调测试 | 端到端跑通 | 2-3 天 |
| **总计** | | **15-18 天** |

## 八、实施顺序建议

1. **Week 1**：DB 表 + skill_eval_service（执行 + 评分） + API
2. **Week 2**：前端评测配置页 + 结果对比页
3. **Week 3**：LLM 改进 + Benchmark 页 + 联调
4. **Week 3-4**：现有页面入口 + 优化迭代体验

---

## 九、评审记录

### 评审 R1 — Claude（基于代码库验证）

> 状态：**待作者修复后进入 R2**

#### [P1] `_call_llm_raw_messages()` 函数不存在

方案第 67 行和 4.2 节第 167 行引用了 `_call_llm_raw_messages`，但代码库中该函数**不存在**。

实际可用的函数：
- `_call_llm_raw(system_prompt, user_message)` → 仅接受二元组，返回 `str`（`general_task_service.py:1185`）
- `_call_llm_with_tools(messages, tools)` → 接受完整 messages list，返回 `{"content": str, "tool_calls": list | None}`（`general_task_service.py:785`）

**建议修复**：Grader 和 Improver 都需要多条消息（system + user with context），应改用 `_call_llm_with_tools(messages, tools=[])` （空 tools 即纯对话模式）。

#### [P1] 并行执行模型未定义 — `run_eval_iteration` 如何并行？

方案 4.1 节描述 "对每个 active case 提交 with_skill + without_skill 任务"，但未明确并行策略：

1. **`run_skill_sync()` 是同步阻塞的**（名字里有 sync），在调用者线程上执行。如果在 API handler 线程里串行调 10 个 case × 2 = 20 次，请求会超时。
2. 方案提到 ThreadPoolExecutor 但未说明是复用 `_EXECUTOR`（`max_workers=4`，与正常用户任务共享）还是新建。
3. `run_skill_sync()` 需要 `conn` 参数，而线程池 worker 需要**独立连接**（`get_conn()`），不能共享调用者的 conn。

**建议修复**：

```
方案 A（推荐）：
  新建独立 executor: _EVAL_EXECUTOR = ThreadPoolExecutor(max_workers=8)
  每个 case 的 with/without 作为 Future 提交
  每个 worker 用 get_conn() 获取独立连接
  主线程用 as_completed() 收集结果 + 写 skill_eval_runs

方案 B：
  POST /run 仅创建 iteration 记录（status=pending），
  后台 _EXECUTOR.submit(_run_eval_iteration, ...) 异步执行
  前端轮询 GET /iterations/{id} 看状态
```

方案 B 更符合现有 `_run_task` 的模式（提交后轮询），且不阻塞 API handler。

#### [P1] `run_skill_sync()` 每次调用会创建 `general_runs` 审计记录

`run_skill_sync()` 内部**强制创建** `general_runs` 记录（line 362-430），包括 commit。这意味着 10 个 case 会产生 10 条 `general_runs`。方案中 `skill_eval_runs.general_run_id` 可以关联这些记录，这一点设计是对的。

但方案没有说明 without_skill 的 baseline 调用是否也走 `run_skill_sync()`。如果用 `_call_llm_raw()`，就没有 `general_run_id` 可关联。

**建议明确**：without_skill 调用路径 + 是否产生审计记录 + `general_run_id` 字段是否 nullable。

#### [P1] Grading 结果 JSON 解析无容错

Grader prompt 要求 LLM 输出 strict JSON，但方案未描述：
1. LLM 返回非法 JSON 怎么办？（高频事件）
2. JSON 中 `results` 数组长度与 assertions 数量不匹配怎么办？
3. 是否使用 `instructor` / Pydantic 做结构化输出？（项目已有 `instructor` 依赖）

**建议**：用 `instructor` + Pydantic schema 保证输出结构，或至少加 retry + fallback。

#### ~~[P2] DB schema 类型不一致~~（R2 降级为 P3 风格建议）

~~项目中旧表（`general_runs`）用 `TEXT` + `String`，但新建表应迁移到 `TIMESTAMPTZ` + `JSONB`。~~

**R2 修正**：当前 `skills`、`skill_versions`、`general_runs` 等主表仍以 `String`/`Text` 为主（`database_pg.py:58,275`）。统一使用 `TEXT` 与现有表保持一致是合理的。降级为风格建议，非 blocker。方案已在 DB schema 中标注类型约定。

#### [P2] 缺失约束

1. `skill_eval_iterations` 缺少 `UNIQUE(skill_id, iteration_number)` — 否则并发触发可能产生重复轮次号。
2. `skill_eval_feedback` 缺少 `UNIQUE(iteration_id, case_id)` — 否则同一 case 可提交多次反馈（如果这是期望行为则标明）。
3. `skill_eval_feedback` 缺少 `user_id` 字段 — 不知道是谁提交的反馈。

#### [P2] Improver 输出解析脆弱

`<improved_prompt>` 标签提取方式：
1. LLM 可能不输出标签、拼写错误、或嵌套标签
2. 未定义 fallback（解析失败怎么办？是用原 prompt 还是报错？）

**建议**：用 `instructor` structured output 返回 `{"improved_prompt": str, "change_summary": str}`，或至少提供 regex 提取 + fallback 到全文。

#### [P2] without_skill baseline 过弱且不支持文件输入

1. "You are a helpful assistant." 作为 baseline 太弱——几乎所有 skill 都会胜出，对比失去意义。更好的 baseline 是「上一个 version」或「无 KB/无数据表的当前 version」。
2. `_call_llm_raw()` 不支持 `input_files`。如果测试用例有 `input_files`，without_skill 无法处理，对比不公平。

**建议**：
- 默认 baseline = 同 skill 的上一个 published version（首轮无上一版则用 bare LLM）
- 或者让用户在评测配置中选择 baseline 策略

#### [P2] API 权限模型缺失

所有 8 个端点未指定权限要求：
- `require_admin`？
- 技能创建者可操作（`user_id == skill.owner`）？
- 任何已登录用户？

**建议**：至少指明每个端点的 auth 策略。推荐：eval 操作限制为 `skill owner` 或 `admin`。

#### [P2] 评测进度无实时反馈

`POST /run` 触发后，如果 10 个 case 要跑 2-3 分钟，前端没有进度信息。

**建议**：
- iteration 记录增加 `progress_json` 字段 `{"completed": 3, "total": 10, "current_case": "..."}`
- 或用 SSE 推送进度（与 AI-Create 的流式模式对齐）

#### [P3] 成本控制缺失

每轮迭代 = N cases × 2 runs × LLM call + N grading calls + 1 improve call。
10 个 case 一轮就是 31 次 LLM 调用。连续迭代 5 轮 = 155 次。

**建议**：
- 限制单个 skill 最大 active cases 数量（如 20）
- 限制并行迭代数（如 1 个 running iteration per skill）
- `POST /run` 返回预估 token 消耗供用户确认

#### [P3] `claims_json` 字段用途不明

`skill_eval_gradings.claims_json` 描述为 "额外发现的 claims"，但 Grader prompt 中没有要求 LLM 输出 claims。要么补全 prompt，要么移除字段。

#### [P3] ~~`improve_skill` 未发布新版本~~（R2 修正：此条不成立）

~~方案说 "调 create_skill_version 保存为新版本"，但没有提到 `publish_version()`。未发布的版本无法被 `run_skill_sync()` 使用（它加载 published version）。~~

**R2 修正**：`run_skill_sync()` 接收显式 `version` dict 参数（`general_task_service.py:338`），不会自行查 published 版本。eval 可以直接传入未发布的 version 对象。真正的问题见 R2 的 [P1] improve_skill 元数据丢失。

---

### 评审 R2 — Codex

> 状态：**待作者合并 R1+R2 修复后进入 R3**

#### [P1] 历史用例缺少快照 — 删改 case 会使历史 iteration 失真

`skill_eval_runs` 只保存 `case_id`（FK 引用），但 `skill_eval_cases` 提供了 update/delete CRUD。一旦修改 case 的 `input_text`、`assertions` 或 `input_files`，历史 iteration 和 benchmark 看到的就不是当时实际评测的内容。硬删除还会直接撞 FK 约束报错。

**建议**：在 `skill_eval_runs` 中增加 `case_snapshot_json JSONB` 字段，创建 run 时冻结当时的 case payload。删除 case 改为软删除（`is_active = FALSE`），不做物理 DELETE。

#### [P1] baseline 只跑不评 — 无法形成对比指标

方案把 without_skill 当核心对照组，但 `grade_iteration()` 只对 `with_skill` run 打分。结果是 baseline 只在 UI 上展示文本，不能自动计算 win rate、delta、或判断 skill 是否真的优于 baseline。这与「自动化对比测试」的目标不一致。

**建议**：两边都用同一套 assertions 评分，然后计算 delta（`with_skill_pass_rate - without_skill_pass_rate`）。或者改用 pairwise judge 方案（给 LLM 两份输出 + case 描述，判断哪个更好）。

#### [P1] `improve_skill` 会丢失现有版本元数据

当前 `create_skill_version()`（`skill_service.py:615`）只写提示词相关字段（`logic_notes`、`input_schema`、`output_schema` 等），**不会复制** `skill_md_path`、`bundle_root_path`、`compatibility_report_json`、`origin_listing_id`、`runtime_status` 等列（`database_pg.py:73`）。

对 imported bundle 或 deep_agent skill，improve 产出的新版本会变成能力不完整的草稿。

**建议**：`improve_skill` 中从当前版本读取完整 row，overlay 只改 `logic_notes`（prompt），其余字段原样复制到新版本。参考 `skill_studio.py` 中 `_execute_update_skill_prompt` 的做法。

#### [P2] 评测结果不可复现也不可归因

方案没有锁定 eval 和 grader 的模型配置，也没有重复运行策略。当前系统默认 `LLM_TEMPERATURE=0.1`（`config.py:181`），不是 0。skill version 本身还能带 `model_config`。跨 iteration 的通过率变化可能只是采样噪声或模型漂移，不是 prompt 改进的结果。

**建议**：
- `skill_eval_iterations` 增加 `eval_config_json` 字段，记录评测时的 model、temperature、top_p
- eval 默认用 `temperature=0`（可配置）
- 可选：每个 case 跑 N 次（默认 1），报告方差

#### Codex 对 R1 的修正

1. **R1 [P3] "improve_skill 未 publish" 不成立**：`run_skill_sync()` 接收显式 `version` 对象，不查 published 版本。真正的问题是元数据丢失（见上方 P1）。**已在 R1 中标记为废弃。**

2. **R1 [P2] "新表应统一 JSONB/TIMESTAMPTZ" 依据不足**：当前 `skills`、`skill_versions`、`general_runs`、`skill_data_tables` 仍以 `String`/`Text` 为主（`database_pg.py:58,275,350`）。这更像风格建议，不是 blocker。**降级为 P3 风格建议。**

#### Codex 补充风险

**[P2] Token 趋势 benchmark 缺少底层数据**

方案 Benchmark 页承诺展示「平均 token」趋势，但现有 `run_skill_sync()` / `_call_llm_raw()` / `_call_llm_with_tools()` 都**没有暴露 usage** 信息。如果保留这个维度，需要先在底层 LLM 调用中采集并返回 `usage` 数据。

**建议**：Phase 1 先不展示 token 趋势，标记为 "Phase 2"。或在 `_call_llm_with_tools` 返回值中增加 `usage` 字段（改动较小）。

---

### 评审 R3 — Codex

> 结论：仍有关键项未闭环，**暂不判定方案可执行**。

#### R1 / R2 的 P1/P2 逐项复核

| 来源 | 问题 | 结论 | 复核结论（基于当前文档 + 现有代码） |
|------|------|------|------------------------------------|
| R1-P1 | `_call_llm_raw_messages()` 不存在 | **已修复（R4）** | 核心设计已改为 `_call_llm_with_tools(messages, tools=[])`；残留引用（第六节差距表）已清理。 |
| R1-P1 | 并行执行模型未定义 | **已修复** | 已明确 `POST /run` 异步化 + 独立 `_EVAL_EXECUTOR(max_workers=8)` + `as_completed` + 独立 `get_conn()`。 |
| R1-P1 | `run_skill_sync()` 审计链路/without 路径不清 | **已修复（R4）** | DB schema 已修正 `general_run_id` 注释：with_skill 必有值；without_skill 中 `previous_version` 策略也有值，`bare_llm` 为 NULL。 |
| R1-P1 | Grader JSON 解析无容错 | **已修复** | 已补“解析失败重试 1 次，仍失败置 `pass_rate=null`”。 |
| R1-P2 | 缺失约束 | **已修复** | 已补 `UNIQUE(skill_id, iteration_number)`；反馈表已补 `user_id` 与复合唯一键。 |
| R1-P2 | Improver 解析脆弱 | **已修复** | 已补标签提取 + 全文 fallback + 失败不建新版本。 |
| R1-P2 | baseline 过弱且不支持文件输入 | **已修复（R5）** | `_run_baseline` 签名已增加 `input_files` 参数；文件型 case 在 `bare_llm` 策略下自动降级为 `previous_version`，无 previous version 则标记 skipped。 |
| R1-P2 | API 权限模型缺失 | **已修复** | 已补 `Depends(get_user_id)` 与写操作 owner/admin 约束。 |
| R1-P2 | 评测进度无反馈 | **已修复** | 已补 `progress_json` + 轮询 `GET /iterations/{id}`。 |
| R2-P1 | 历史用例缺少快照 | **已修复** | 已补 `skill_eval_runs.case_snapshot` + case 软删除。 |
| R2-P1 | baseline 只跑不评 | **已修复** | 已改为 with/without 双评分并计算 `delta`。 |
| R2-P1 | improve 新版本元数据丢失 | **已修复（R4+R5）** | `_clone_version_with_overlay()` 保留运行时元数据、清除 provenance 字段（`origin_listing_id` 等 5 个）、overlay `logic_notes`。清除 provenance 使 improved version 可走通用 `publish_version()` 发布。 |
| R2-P2 | 评测不可复现/不可归因 | **已修复（R5）** | 降级为 best-effort 可复现：锁 `eval_model` + `temperature=0`，显式传入 `model=`；移除不可实现的 seed 承诺（底层 API 不支持）。 |

#### 修复中引入/暴露的新问题

1. ~~**[P1] `_EVAL_EXECUTOR` 生命周期未闭环**~~：**已修复（R4 C3）** — 正文已补充 `main.py` shutdown 中增加 `_EVAL_EXECUTOR.shutdown(wait=False)` 的实施要求。
2. ~~**[P2] 元数据复制方案引用不准确**~~：**已修复（R4 C2）** — 正文已改为 `_clone_version_with_overlay()` 方案，不再引用 `_execute_update_skill_prompt` 作基准。
3. ~~**[P2] baseline 审计字段语义不一致**~~：**已修复（R4）** — DB schema 中 `general_run_id` 注释已修正为区分 `bare_llm`（NULL）和 `previous_version`（有值）两种情况。

#### 最终判断

~~当前版本**暂不可执行**。~~

**R4 更新（代码冲突检查后修复）**：R3 遗留的 3 个问题已全部闭环。新增 5 个集成约束（C1-C5）已写入正文第三节末尾，覆盖 `delete_skill()` 级联、`_clone_version_with_overlay()`、executor shutdown、router 注册、SQLAlchemy 表定义。

---

### 评审 R5 — Codex

> 状态：**4 项 finding 已全部修复**

#### [P1] imported skill improve 路径不通（`origin_listing_id` 阻断发布）

`publish_version()`（`skill_service.py:1196`）拒绝带 `origin_listing_id` 的版本；`publish_listing()` 要求 provenance 精确匹配。全量复制会使 improved imported version 两条路都走不通。

**修复**：C2 已改为"保留运行时元数据 + 清除 provenance 字段"策略。`_clone_version_with_overlay()` 对 `origin_listing_id`、`source_ref`、`compatibility_status`、`compatibility_report_json`、`bundle_status` 置 NULL。Improved version 走通用 `publish_version()` 发布。

#### [P2] 权限模型引用不存在的 `skill.owner`

`skills` 表无 `owner` 字段，只有 `updated_by`。

**修复**：4.4 节权限说明已改为 `user_id == skill.updated_by`，附注创建时 `updated_by` 写入创建者 user_id。

#### [P2] `bare_llm` baseline 对文件型 case 不公平

`_run_baseline` 原只接收 `input_text`，文件型 case 缺少输入上下文。

**修复**：`_run_baseline` 签名增加 `input_files` 参数。文件型 case 在 `bare_llm` 策略下自动降级为 `previous_version`；无 previous version 则标记 skipped。

#### [P2] 可复现性承诺未落到 helper 接口

`_call_llm_with_tools` / `_call_llm_raw` 无 `seed` 参数，示例调用未传 `model=`。

**修复**：正文 Q&A 降级为 best-effort 可复现（锁 model + temperature=0），移除 seed 承诺，`_run_baseline` 示例已补 `model=eval_config["eval_model"]`。

#### 残余风险修复

`feedback_text=''` 歧义：DB schema 注释已明确语义（record 存在 = 已审评，空文本 = 满意；无 record = 未审评）。`improve_skill` docstring 已注明仅处理有 feedback record 的 case。

#### 最终判断

R1-R5 全部 P1/P2 finding 已闭环。

---

### 评审 R6 — Codex

> 状态：**Codex 基于 R5 修复前快照评审，4 项 finding 均已在 R5 中修复**
> Codex 提出 3 个 Open Questions 需要明确的产品/架构决策，已补为 D7-D9。

#### R6 finding 对账

| R6 Finding | R5 中的修复位置 | R6 后补充 |
|---|---|---|
| P1: `origin_listing_id` 阻断发布 | C2（line 184-199）清除 provenance 字段 | 新增 D7：improved imported version 转 native，不再 listing-bound |
| P2: `skill.owner` 不存在 | 4.4 权限说明（line 395）改为 `updated_by` | 新增 D8：明确为"使用 `updated_by` 作 owner 代理"决策 |
| P2: `bare_llm` 文件型不公平 | `_run_baseline` 签名（line 271-292）增加 `input_files` + 降级 | 新增 D9：明确为"文件型 case 强制 `previous_version`"决策 |
| P2: seed 不可实现 | Q&A（line 76-81）降级为 best-effort | D7-D9 同一批次补入 |

#### Open Questions 收敛

Codex 的 3 个 Open Questions 已作为 **D7/D8/D9** 写入正文"核心设计决策"小节，从散落在代码注释中的隐式修复升级为显式决策：

1. **D7**: improved imported skill → 转为 native version，清除 provenance，走 `publish_version()`
2. **D8**: ownership = `skills.updated_by`，不新增列
3. **D9**: 文件型 case 强制 `previous_version` baseline，无 prev version 则 skipped

#### 最终判断

~~R1-R6 全部 P1/P2 finding 已闭环。3 个产品决策已收敛为 D7-D9。方案可进入实施阶段。~~

---

### 评审 R7 — Codex

> 状态：**3 项 finding 已全部修复**

#### [P1] 清空 `compatibility_report_json` 破坏 imported bundle 运行时能力

`general_task_service.py:992` 从 `compatibility_report_json` 提取 `required_capabilities`（如 `node_runtime`），传给 `general_agent_runtime_service.py:265` 决定 deep_agent 是否暴露 Node.js。R5/R6 把该字段归入 provenance 一起清空，导致 JS bundle 改进版丢能力。

**修复**：D7 重构为字段分类表（运行时能力 vs 发布 provenance vs 兼容性状态）。`compatibility_report_json` 归入**运行时能力**（保留），`compatibility_status` 归入**兼容性状态**（清除）。C2 的 `_clone_version_with_overlay` 代码注释、4.1 `improve_skill` docstring、4.3 Improver 版本创建说明均已同步。

#### [P1] `updated_by` 在 `create_skill()` 中未写入

`skill_service.py:create_skill()` 的 INSERT 不含 `updated_by` 列，`skills.py` 的 POST handler 也不传 `user_id`。按现状 `updated_by` 全为 NULL，eval 权限检查会失效。

**修复**：D8 增加前置修复清单（prerequisite）：
1. `create_skill()` INSERT 增加 `updated_by`
2. `POST /skills` handler 传入 `user_id`
3. `skill_studio._execute_create_skill` 同理
4. 旧数据回填 migration: `UPDATE skills SET updated_by = 'admin' WHERE updated_by IS NULL`

#### [P2] baseline skipped 时 delta 统计口径不一致

skipped case 的 with_skill 纳入分子、baseline 不纳入分母，delta 不是同口径比较。

**修复**：
- D9 明确 paired-only 统计：仅 both sides 有有效结果的 case 参与 `with_pass_rate` / `without_pass_rate` / `delta`
- `summary_json` + 前端 TS 类型增加 `paired_case_count` + `skipped_case_count`
- `grade_iteration()` 汇总逻辑注释已同步
- 前端 delta 展示附注 "N 个文件型用例未纳入对比"

#### 最终判断

~~R1-R7 全部 P1/P2 finding 已闭环。方案可进入实施阶段。~~

---

### 评审 R8 — Codex

> 状态：**3 项 finding 已全部修复**

#### [P1] eval_config 模型锁定未落到 with-skill / grader 链路

`run_skill_sync()` → `_execute_default_prompt_call()` 从 `version.output_schema_json.model_config` 读取模型（`general_task_service.py:872`），eval_config 的 `eval_model` 不会生效。grader 示例也只传了 temperature。

**修复**：D2 重写为三条链路各自的 override 方案表。with_skill / previous_version 链路通过 deepcopy + patch version dict 的 `output_schema_json.model_config` 注入 eval_model + eval_temperature。grader 链路补 `model=eval_config["grader_model"]`。含完整代码示例。

#### [P2] owner 写入只覆盖两条创建路径

`import-markdown`（`skills.py:81`）和 `import-from-url`（`skills.py:324`）都通过 `create_skill_from_markdown()` → `create_skill()` 创建 skill，但未传 `updated_by`。GitHub 导入同理。

**修复**：D8 前置修复表从 4 项扩展为 7 项，覆盖全部创建路径（POST /skills、skill_studio、import-markdown、import-from-url、github_import）+ 旧数据回填。`create_skill_from_markdown` 通过 overrides dict 透传。

#### [P2] iteration 状态机 review → completed 未定义

`status` 字段有 `completed` 值和 `completed_at` 列，但文档只写到 `status=review → 等用户反馈`，未定义终态转换。

**修复**：
- 4.1 节增加完整状态机注释（`pending → running → grading → review → completed`）
- `review → completed` 两种触发：a) `POST /improve` 完成后自动转；b) `POST /complete` 手动关闭
- 增加 `failed` 状态（执行/评分不可恢复错误）
- API 端点列表增加 `POST /iterations/{id}/complete`
- `completed_at` 写入时机：转 completed 或 failed 时

#### 最终判断

~~R1-R8 全部 P1/P2 finding 已闭环。方案可进入实施阶段。~~

---

### 评审 R9 — Codex

> 状态：**2 项 finding 已全部修复**

#### [P1] eval_model override 对非 prompt_editor skill 不生效

`_extract_model_config()`（`general_task_service.py:1171`）仅在 `output_schema_json.source == "prompt_editor"` 时读取 `model_config`。R8 的 patch version dict 方案对 markdown import 等 skill 无效（`output_schema_json` 为 `{}`）。

**修复**：D2 方案从"patch version dict"改为"给 `run_skill_sync()` 新增 `model_override` / `temperature_override` 参数"。在 `_execute_default_prompt_call()` 和 `_run_deep_agent_task()` 中 override 优先于 `_extract_model_config()` 返回值。改动范围：2 个函数签名 + 2 行优先级判断，不影响非 eval 调用方。

#### [P2] `failed` 状态未同步到 DB schema 和前端类型

R8 在状态机中增加了 `failed`，但 DB 表注释和前端 `EvalIteration.status` 联合类型仍只有 5 个值。

**修复**：
- DB schema `skill_eval_iterations.status` 注释更新为 `pending/running/grading/review/completed/failed`
- 前端 TS 类型 `EvalIteration.status` 增加 `'failed'`

#### 最终判断

R1-R9 全部 P1/P2 finding 已闭环。方案**可进入实施阶段**。
