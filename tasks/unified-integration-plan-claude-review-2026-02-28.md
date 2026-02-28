# Claude 对 Codex 严格评审的回应与修订执行计划

> 日期：2026-02-28
> 评审对象：`tasks/unified-integration-plan-2026-02-28.md` 末尾 "Codex 严格评审" 部分（§A-§F）
> 评审方法：逐条对照源码验证 + 给出修订方案

---

## 1. P0 阻断项逐条验证与解法

### P0-1: `POST /reviews` 契约冲突 — Codex 判断正确 ✅

**代码验证**：

```python
# backend/app/schemas/reviews.py L8-13
ReviewType = Literal[
    "stroke_medication_review",
    "pneumonia_medication_review",
    "ppi_medication_review",
    "antibiotic_medication_review",
]

# backend/app/services/review_service.py L850-856
incompatible = [
    skill_id
    for skill_id in normalized
    if str(by_id[skill_id].get("applicable_review_type") or "") not in review_types
]
if incompatible:
    raise ValueError(f"selected skills not compatible with review_types: {incompatible}")
```

**问题确认**：`ReviewType` 是 4 值医疗枚举，`_assert_selected_skills` 强制校验 `applicable_review_type ∈ review_types`。general skill 无法通过此校验。

**解法：新建独立端点**

```python
# 新增 POST /api/v1/general-tasks
class GeneralTaskRequest(BaseModel):
    skill_id: str                    # 已安装的 general skill ID
    input_text: str                  # 用户输入（自由文本）
    input_files: list[str] = []     # 可选附件
    options: dict = {}              # 可选参数（传递给 SKILL.md 的变量）

class GeneralTaskResponse(BaseModel):
    run_id: str
    status: str
    engine_profile: Literal["general_flexible"]
    output: Optional[str] = None
```

**不复用 `POST /reviews` 的理由**：

| 维度 | 复用 /reviews | 独立 /general-tasks |
|------|--------------|-------------------|
| 医疗契约安全 | 需改动 ReviewType 枚举 + 校验链，回归风险高 | 零改动，红线友好 |
| 语义清晰度 | "review" 暗示医疗点评 | "general-task" 语义准确 |
| 前端路由 | 需在同一页面区分两种结论 | 天然分开，UI 简洁 |
| 后端复杂度 | 条件分支多，if/else 蔓延 | 独立 service 方法，清晰 |

**结论**：采纳 Codex 建议，**新建独立端点**，不改动医疗 `POST /reviews`。

---

### P0-2: `_assert_kb_bindings_ready` 阻断 general — Codex 判断正确 ✅（补充：当前不可达）

**代码验证**：

```python
# backend/app/services/review_service.py L1122-1143（执行顺序）
def create_review_with_progress(conn, payload):
    _assert_review_types(payload.review_types)           # L1127 ← 第一道门
    _load_files(conn, payload.file_ids)                  # L1128
    selected = _assert_selected_skills(conn, ...)        # L1129 ← P0-1 在这里触发
    ...
    _assert_kb_bindings_ready(conn, selected, ...)       # L1137 ← P0-2 在这里，但永不可达
```

**实际情况**：P0-1 的 `_assert_selected_skills` 会先触发 ValueError，P0-2 的 KB 校验永远执行不到。但解决 P0-1 后，P0-2 就会暴露。

**解法**：General 端点走独立的 service 方法，**不调用** `_assert_kb_bindings_ready`。

```python
# 新增 general_task_service.py 或 review_service.py 中新增方法
def create_general_task(conn, payload: GeneralTaskRequest) -> tuple[str, str]:
    # 1. 校验 skill 存在且已安装
    skill = _assert_general_skill_installed(conn, payload.skill_id)
    # 2. 跳过 KB 校验（general skill 无 KB 要求）
    # 3. 构建 GeneralWorkflow state
    # 4. 执行 GeneralWorkflow
    ...
```

**如果未来需要统一入口**（不推荐但记录）：在 `create_review_with_progress` 中，将 KB 校验移到 profile router 之后：

```python
engine = route_by_profile(skill.skill_category, skill.execution_profile)
if engine == "medical":
    _assert_kb_bindings_ready(conn, selected, review_types, strict_mode=True, allow_case_only=False)
elif engine == "general":
    pass  # general 不做 KB 校验
```

---

### P0-3: 管理员鉴权缺失 — Codex 判断正确 ✅

**代码验证**：

```python
# backend/app/main.py L24-31 — 仅 CORS 中间件，无 auth
app = FastAPI(title=settings.app_name, version="0.1.0")
app.add_middleware(CORSMiddleware, ...)

# backend/app/api/deps.py L10-20 — 仅提供 DB 连接，无认证
def get_db() -> Generator[psycopg.Connection, None, None]:
    with get_pool().connection() as conn:
        ...

# 所有 API 端点仅依赖 get_db，无认证依赖
# reviews.py, skills.py, kb.py, sandbox.py, audits.py — 全部开放
```

**唯一"认证"**：`X-Debug-Override-Token`（`reviews.py:42-68`），仅用于调试覆盖，不是通用认证。

**解法：最小管理员鉴权（复用已有模式）**

```python
# backend/app/core/config.py 新增
admin_token: str = ""           # ADMIN_TOKEN 环境变量

# backend/app/api/deps.py 新增
from fastapi import Header, HTTPException
import secrets

def require_admin(
    x_admin_token: str = Header(..., alias="X-Admin-Token"),
) -> str:
    """FastAPI 依赖：校验管理员 token。"""
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(403, "admin access is disabled (ADMIN_TOKEN not set)")
    if not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "invalid X-Admin-Token")
    return "admin"  # 返回角色标识

# 使用方式
@router.post("/market/import-from-github")
def import_skill(payload: ImportRequest, role=Depends(require_admin), conn=Depends(get_db)):
    ...

@router.patch("/market/listings/{listing_id}")
def update_listing(listing_id: str, payload: ..., role=Depends(require_admin), conn=Depends(get_db)):
    ...
```

**为什么不做完整 JWT**：

| 维度 | Admin Token | JWT + User 表 |
|------|-------------|--------------|
| 实现量 | ~30 行 | ~300 行 + migration + 前端登录页 |
| 满足 P0-3 | ✅ 管理员与用户分离 | ✅ |
| 多用户 | ❌ 单管理员 | ✅ |
| 本期需求 | ✅ 够用 | 过度 |

**结论**：本期用 Admin Token，auth 系统留 Layer 3（`unified-integration-plan` §14 已规划）。

---

## 2. P1 高风险项逐条验证与处理

### P1-1: `skill_category` 值域冲突 — Codex 判断正确 ✅

**代码验证**：

```python
# backend/app/services/skill_service.py L74-78
def _detect_skill_category(markdown_text: str) -> str:
    lowered = markdown_text.lower()
    if any(token in lowered for token in ["处方", "药物", "用药", "剂量", "疗程"]):
        return "drug"
    return "disease"

# backend/app/services/bootstrap.py L35 — 种子数据全部为 "drug"
```

**问题**：当前 `skill_category` 值域是 `{"drug", "disease"}`（医疗子分类），不是 `{"medical", "general"}`。我们的方案直接改值域会：
1. 破坏存量数据语义（"drug" 变成什么？）
2. 前端筛选逻辑需要迁移
3. 导入/检测逻辑需要重写

**修订方案：双字段策略**

```
execution_profile（新增）: medical_strict | general_flexible  ← 路由主依据
skill_category（保留）:   drug | disease | general           ← 业务子分类
```

- 存量 skill 默认 `execution_profile = "medical_strict"`（不改 skill_category）
- 新导入的 general skill：`execution_profile = "general_flexible"`，`skill_category = "general"`
- Profile Router 路由依据是 `execution_profile`，不是 `skill_category`
- 未来如需医疗子分类迁移（drug/disease → 更细粒度），独立立项

**与原方案的差异**：原方案 §3.2 写 `skill_category ← 扩展值域：medical | general`，这会破坏存量。修订为 `skill_category` 增加 `general` 但保留 `drug`/`disease`。

---

### P1-2: Feature Flag 计数不一致 — 确认，修文档

原方案 §12 PR1 写"加 4 个 Feature Flag"，但 §10 列出 5 个：

```python
feature_skill_profile_router: bool = False    # 1
feature_general_engine: bool = False          # 2
feature_linearrag: bool = False               # 3
feature_kb_flex_binding: bool = False         # 4
feature_skill_market: bool = False            # 5
```

**修正**：PR1 加 5 个 Feature Flag（含 `feature_skill_market`）。LinearRAG 的 Flag 虽然 PR7 才用，但 PR1 一起声明更干净。

---

### P1-3: LinearRAG 独立拆期 — 同意 Codex 建议 ✅

**理由**：
1. 双引擎 + 市场本身已是大改造（6 个 PR），加 LinearRAG 范围耦合过大
2. LinearRAG 需要 spaCy 依赖 + Tri-Graph 构建 + 新表，独立验收更稳
3. LinearRAG 仅依赖 PR1（DB 基座），可完全并行开发，不影响双引擎时间线

**修订**：LinearRAG 拆为独立里程碑（Wave 2），在双引擎 + 市场闭环后启动。

---

## 3. P2 一致性问题

### P2-1: Feature Flag 计数 — 见 §2 P1-2，已修正

### P2-2: review_runs DTO 对齐

新增 `engine_profile` 字段后，需同步更新：

```python
# backend/app/schemas/reviews.py

class ReviewListItem(BaseModel):
    ...
    engine_profile: str = "medical_strict"   # 新增

class ReviewDetailResponse(BaseModel):
    ...
    engine_profile: str = "medical_strict"   # 新增
```

列表查询 SQL 也需加入 `rr.engine_profile`：

```python
# backend/app/services/review_service.py list_reviews()
# SELECT 中加入 rr.engine_profile
```

前端需在列表页和详情页显示引擎类型标签（medical / general）。

---

## 4. 修订后的执行计划（7 PR + 1 独立里程碑）

### 总览

```
Wave 1: 双引擎 + 市场闭环
────────────────────────
PR1 (DB 基座) ─┬── PR2 (Profile Router)
               │    └── PR5 (General Engine + 独立端点)
               ├── PR3 (最小管理员鉴权)
               │    └── PR4 (市场浏览 + 安装)
               │         └── PR6 (GitHub 导入器)
               └── PR-K (KB 绑定增强) [与 PR2-PR4 并行]

Wave 2: 检索增强（独立里程碑）
────────────────────────
PR7 (LinearRAG) [仅依赖 PR1]
```

### PR1: DB 最小基座
**分支**：`feat/dual-skill-model`

| 文件 | 操作 |
|------|------|
| `backend/app/core/database_pg.py` | skills 表加 `execution_profile`；skill_versions 表加 `pack_format`, `skill_md_path`；skill_kb_bindings 表加 `enabled`, `priority`；review_runs 表加 `engine_profile`, `skill_snapshot_json`；新建 `skill_market_listings` + `skill_installs` 表 |
| `backend/app/core/config.py` | 加 5 个 Feature Flag（全部 `False`）；加 `admin_token` 配置；加 `SKILL_MARKET_GITHUB_SOURCES` |
| `backend/app/services/skill_service.py` | create/update skill 接受 `execution_profile` 参数，默认 `medical_strict` |
| `backend/app/api/v1/skills.py` | POST/GET skills 扩展参数 |
| `backend/app/schemas/skills.py` | 加 `execution_profile`, `pack_format` 字段 |
| `backend/app/schemas/reviews.py` | ReviewListItem + ReviewDetailResponse 加 `engine_profile` |
| `backend/tests/unit/test_dual_skill_model.py` | 存量默认值正确 + 新字段读写 + migration 幂等 |

**验收**：
1. 存量 medical skill 自动获得 `execution_profile="medical_strict"`
2. skill_category 保留原有 `drug`/`disease` 值不变
3. 全量单测通过
4. 所有 Feature Flag 默认关闭，系统行为 bit-identical

---

### PR2: Profile Router
**分支**：`feat/profile-router`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/graph/profile_router.py` | 新增 `route_by_profile()` + 红线校验 |
| `backend/app/services/review_service.py` | Feature Flag 下调用 router；medical 通过，general 返回 501 |
| `backend/tests/unit/test_profile_router.py` | T-R1 ~ T-R3 红线测试 |

**验收**：
- Flag off → 行为不变
- Flag on + medical skill → ReviewWorkflow（现有流程）
- Flag on + general skill → 501 Not Implemented

---

### PR3: 最小管理员鉴权
**分支**：`feat/admin-auth`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/api/deps.py` | 新增 `require_admin` 依赖（校验 `X-Admin-Token`） |
| `backend/app/core/config.py` | 已在 PR1 加入 `admin_token` |
| `backend/tests/unit/test_admin_auth.py` | 无 token → 403；错误 token → 403；正确 token → 通过 |

**验收**：
- 管理员 API 需 `X-Admin-Token` 才能访问
- 普通用户 API（市场浏览、安装）无需认证
- 审计日志记录管理员操作

---

### PR4: 市场浏览 + 安装闭环（不含 GitHub 导入）
**分支**：`feat/skill-market`
**依赖**：PR1 + PR3

| 文件 | 操作 |
|------|------|
| `backend/app/services/market_service.py` | listing CRUD + 安装/卸载逻辑 |
| `backend/app/api/v1/market.py` | 管理员：PATCH listings（发布/下架）；用户：GET listings + POST install + DELETE uninstall + GET my-installs |
| `backend/tests/unit/test_skill_market.py` | T-M3 ~ T-M6, T-M11 |
| `frontend/src/app/(reviewer)/market/` | 用户市场浏览页 + 我的 Skills 页 |
| `frontend/src/app/(admin)/market/` | 管理员 listing 管理页 |

**说明**：此 PR 中管理员通过手动方式（或管理页面）创建 listing，无 GitHub 自动导入。重点是跑通"listing → 发布 → 用户安装 → 使用"闭环。

**验收**：
1. 管理员可创建/发布/下架 listing
2. 普通用户仅看到 `status=published` 的 listing
3. 安装/卸载功能正常
4. 未安装的 skill 不能用于创建 task → 400

---

### PR5: General Engine + 独立执行端点
**分支**：`feat/general-engine`
**依赖**：PR2 + PR4

| 文件 | 操作 |
|------|------|
| `backend/app/schemas/general_tasks.py` | 新增 `GeneralTaskRequest` + `GeneralTaskResponse` |
| `backend/app/api/v1/general_tasks.py` | 新增 `POST /api/v1/general-tasks`；`GET /api/v1/general-tasks/{run_id}` |
| `backend/app/graph/general_workflow.py` | GeneralWorkflow（load → inject → execute → format → finalize） |
| `backend/app/core/extensions_config.py` | MCP 配置加载 + `allowed_profiles` 过滤 |
| `backend/app/services/review_service.py` | router general 分支调用 GeneralWorkflow |
| `backend/tests/unit/test_general_engine.py` | general 执行 + 三级加载 + medical 零回归 |

**验收**：
1. `POST /general-tasks` 可执行已安装的 general skill
2. `review_runs.engine_profile = "general_flexible"`
3. General engine 不经过 evidence gate 和 KB 校验
4. `POST /reviews` 行为完全不变（medical 零回归）
5. T-R4: `ReviewWorkflow._build_graph()` 不含 MCP/general 工具

---

### PR6: GitHub 导入器
**分支**：`feat/github-importer`
**依赖**：PR3 + PR4

| 文件 | 操作 |
|------|------|
| `backend/app/services/agent_skill_service.py` | git clone（浅克隆）+ SKILL.md frontmatter 解析 + 安全校验 |
| `backend/app/api/v1/market.py` | 管理员专用：GET github-sources + GET github-sources/{repo}/skills + GET github-sources/{repo}/skills/{name} + POST import-from-github |
| `backend/tests/unit/test_github_importer.py` | T-M1, T-M2, T-M7, T-M8 |
| `frontend/src/app/(admin)/market/github/` | GitHub Skill 浏览器页面 |

**安全校验清单**：
1. SKILL.md frontmatter 完整性（name + description 必须）
2. name 格式（小写 + 连字符，≤64 字符）
3. 路径穿越检查（`..` 拒绝）
4. 文件大小限制（SKILL.md ≤ 50KB，总包 ≤ 5MB）
5. 外部源默认 `trust_level=untrusted`

**验收**：
1. 管理员可浏览 GitHub 源 → 预览 → 导入
2. 导入后自动创建 listing（status=draft）
3. 安全校验拒绝不合规包
4. 仅管理员可访问（require_admin）

---

### PR-K: KB 绑定增强
**分支**：`feat/kb-flex-binding`
**依赖**：PR1（与 PR2-PR6 并行）

| 文件 | 操作 |
|------|------|
| `backend/app/services/kb_service.py` | `get_selectable_kb`, `bind_existing`, `update_binding` |
| `backend/app/api/v1/kb.py` | 3 个新端点（bind-existing, selectable, update binding） |
| `backend/app/retrieval/pg_qdrant_stack.py` | 检索时按 `enabled` 过滤 + `priority` 排序 |
| `backend/tests/unit/test_kb_flex_binding.py` | T-K1 ~ T-K3 |
| `frontend/src/app/(admin)/skills/[skillId]/page.tsx` | "从已有库选择"UI |

**验收**：两种绑定方式可用，enabled/priority 生效。

---

### PR7: LinearRAG（Wave 2 独立里程碑）
**分支**：`feat/linearrag`
**依赖**：PR1

内容与原方案 §4 一致，但**独立验收**，不与双引擎 + 市场耦合。

启动条件：Wave 1（PR1-PR6 + PR-K）全部合并且稳定。

---

## 5. 解锁条件回复（逐条对应 Codex §E）

### E1: 明确 general 请求契约

**决定**：独立端点 `POST /api/v1/general-tasks`。

```python
# 请求
class GeneralTaskRequest(BaseModel):
    skill_id: str                    # 已安装的 general skill
    input_text: str                  # 用户输入
    input_files: list[str] = []     # 可选附件 file_ids
    options: dict = {}              # 传递给 SKILL.md 的变量

# 响应
class GeneralTaskResponse(BaseModel):
    run_id: str
    status: Literal["queued", "running", "success", "failed"]
    engine_profile: Literal["general_flexible"]
    output: Optional[str] = None    # success 时返回
    error: Optional[str] = None     # failed 时返回
```

**兼容策略**：`POST /reviews` 完全不变。general task 的执行结果也写入 `review_runs`（`engine_profile="general_flexible"`），共用审计和列表查询基础设施。

---

### E2: KB 校验分支位置与伪代码

```python
# general 独立端点，根本不调用 _assert_kb_bindings_ready

# backend/app/api/v1/general_tasks.py
@router.post("")
def create_general_task(payload: GeneralTaskRequest, conn=Depends(get_db)):
    # 1. 校验 skill 存在 + execution_profile == general_flexible
    skill = _get_skill(conn, payload.skill_id)
    if skill["execution_profile"] != "general_flexible":
        raise HTTPException(400, "only general skills can be used here")

    # 2. 校验用户已安装该 skill
    install = _get_active_install(conn, user_id="default", skill_id=payload.skill_id)
    if not install:
        raise HTTPException(400, "skill not installed")

    # 3. 不做 KB 校验 — general skill 无 KB 要求

    # 4. 构建 state + 执行 GeneralWorkflow
    state = _build_general_state(skill, payload)
    final = GeneralWorkflow(conn).run(state)

    # 5. 写 review_runs（engine_profile=general_flexible）
    run_id = _persist_general_run(conn, final)
    return GeneralTaskResponse(run_id=run_id, status="success", ...)
```

**医疗路径不受影响**：`POST /reviews` → `create_review_with_progress` → `_assert_kb_bindings_ready` → `ReviewWorkflow`，全链路不变。

---

### E3: 本期管理员鉴权方案

```python
# backend/app/api/deps.py
import secrets
from fastapi import Header, HTTPException

def require_admin(
    x_admin_token: str = Header(..., alias="X-Admin-Token"),
) -> str:
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(403, "admin access disabled (ADMIN_TOKEN not configured)")
    if not secrets.compare_digest(x_admin_token, expected):
        raise HTTPException(403, "invalid admin token")
    return "admin"
```

**受保护端点**（管理员专用）：

| 端点 | 说明 |
|------|------|
| `POST /market/import-from-github` | GitHub 导入 |
| `PATCH /market/listings/{id}` | 发布/下架 |
| `GET /market/github-sources` | 浏览 GitHub 源 |
| `GET /market/github-sources/{repo}/skills` | 浏览仓库 skills |
| `GET /market/github-sources/{repo}/skills/{name}` | 预览 skill |

**开放端点**（所有用户）：

| 端点 | 说明 |
|------|------|
| `GET /market/listings` | 浏览已发布 skills |
| `GET /market/listings/{id}` | 详情 |
| `POST /market/listings/{id}/install` | 安装 |
| `DELETE /market/installs/{id}` | 卸载 |
| `GET /market/my-installs` | 我的安装 |
| `POST /general-tasks` | 执行 general task |
| `POST /reviews` | 执行医疗点评（不变） |

**审计**：管理员操作写审计日志（`admin_action_log` 或复用现有 `audit_*` 表）。

---

### E4: LinearRAG 拆期确认

**决定**：拆为 Wave 2 独立里程碑。

| 维度 | Wave 1 | Wave 2 |
|------|--------|--------|
| 范围 | 双引擎 + 市场 + KB 绑定 | LinearRAG 检索增强 |
| PR 数 | 7（PR1-PR6 + PR-K） | 1（PR7） |
| 启动条件 | 立即 | Wave 1 全部合并且稳定 |
| Feature Flag | `feature_linearrag=False` 已在 PR1 声明 | PR7 实现后可开启 |
| 风险兜底 | N/A | Flag 关闭时走原有 hybrid search，零回归 |

---

## 6. 与 Codex 修订序列的差异

| 项 | Codex 建议 | Claude 修订 | 差异说明 |
|----|-----------|------------|---------|
| PR3 | "最小管理员鉴权与市场只读浏览" | 拆开：PR3 仅做鉴权，市场浏览归 PR4 | 单 PR 职责更清晰 |
| PR4 | "市场安装闭环（内部 listing → install）" | 同意，但明确不含 GitHub 导入 | 一致 |
| PR5 | "General 独立执行端点与 workflow" | 同意 + 明确 `POST /general-tasks` schema | 补充契约细节 |
| PR6 | "GitHub 导入器" | 同意 | 一致 |
| PR7 | "LinearRAG（独立 feature flag，单独验收）" | 同意 + 拆为 Wave 2 | 更明确的里程碑边界 |
| skill_category | "保留旧语义，execution_profile 为路由主依据" | 同意 + 明确双字段策略 | 补充细节 |
| KB 绑定 | 未单独提及 | 保留为 PR-K 并行 | 原方案价值保留 |

---

## 7. 红线再确认（不变）

R1-R9 全部保留，无修改。

---

## 8. 修订后的验收标准

1. **管理员**可通过 `X-Admin-Token` 鉴权后管理市场 listing（创建/发布/下架）。
2. **管理员**可浏览 GitHub Skill 源，选中后导入到内部市场（PR6 完成后）。
3. **普通用户**仅看到内部市场中已发布的 skills，可安装/卸载。
4. 用户安装的 general skill 可通过 `POST /general-tasks` 执行，路由到 General Engine。
5. `POST /reviews` 行为完全不变（medical 零回归）。
6. `review_runs` 表持久化 `engine_profile`，前端显示引擎类型标签。
7. KB 绑定支持"从已有库选择" + enabled/priority 控制。
8. 所有现有单测通过（零回归）。
9. 红线 R1-R9 无违反（有对应测试）。
10. LinearRAG 在 Wave 2 独立交付，Feature Flag 控制切换。
