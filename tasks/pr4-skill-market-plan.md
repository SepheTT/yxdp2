# PR4: 市场浏览 + 安装闭环 — 实施方案（v2，含 Codex 评审修订）

> 日期：2026-02-28
> 分支：`feat/pr4-skill-market`
> 依赖：PR1（DB 表） + PR3（require_admin）

## Context

PR1-PR3 已合并到 main。PR4 交付 Skill Market 功能：管理员创建/发布 listing，用户浏览/安装/卸载 skill。由 `FEATURE_SKILL_MARKET` 特性标志控制（默认关闭）。DB 表（`skill_market_listings` + `skill_installs`）已在 PR1 创建。

## 已有基础设施（PR1 创建）

### `skill_market_listings` 表

```sql
listing_id        STRING PK
skill_id          STRING FK → skills.skill_id
version_id        STRING FK → skill_versions.skill_version_id (nullable)
publisher_id      STRING DEFAULT 'system'
source_type       STRING DEFAULT 'github'    -- 'local' | 'github'
source_repo       TEXT                       -- GitHub repo URL (nullable)
source_path       TEXT                       -- 路径/commit hash (nullable)
status            STRING DEFAULT 'draft'     -- 'draft' | 'published' | 'archived'
trust_level       STRING DEFAULT 'untrusted' -- 'untrusted' | 'community' | 'official'
display_name      TEXT
display_description TEXT
tags              TEXT                       -- JSON array string
install_count     INTEGER DEFAULT 0
published_at      STRING (nullable)
created_at        STRING NOT NULL
updated_at        STRING NOT NULL
INDEX idx_listings_status ON (status)
```

### `skill_installs` 表

```sql
install_id           STRING PK
user_id              STRING DEFAULT 'system'
listing_id           STRING FK → skill_market_listings.listing_id
installed_skill_id   STRING FK → skills.skill_id
installed_version_id STRING FK → skill_versions.skill_version_id (nullable)
pin_version          BOOLEAN DEFAULT false
status               STRING DEFAULT 'active'  -- 'active' | 'archived' | 'disabled'
installed_at         STRING NOT NULL
updated_at           STRING NOT NULL
INDEX idx_installs_user ON (user_id)
INDEX idx_installs_listing ON (listing_id)
UNIQUE (user_id, listing_id)  -- 幂等约束
```

## 文件清单（8 个文件，4 新建 + 4 修改）

### 新建文件

| # | 文件 | 说明 |
|---|------|------|
| 1 | `backend/app/schemas/market.py` | 请求/响应 Pydantic 模型 |
| 2 | `backend/app/services/market_service.py` | Listing CRUD + 安装/卸载逻辑 |
| 3 | `backend/app/api/v1/market.py` | 7 个 API 端点（2 admin + 5 user） |
| 4 | `backend/tests/unit/test_skill_market.py` | T-M3 ~ T-M8, T-M11, T-FF |

### 修改文件

| # | 文件 | 变更 |
|---|------|------|
| 5 | `backend/app/main.py` | 注册 `market_router`（+2 行） |
| 6 | `frontend/src/lib/api.ts` | 添加 Market 类型 + 7 个 API 函数 |
| 7 | `frontend/src/app/(reviewer)/market/page.tsx` | 用户市场浏览页 |
| 8 | `frontend/src/app/(admin)/market/page.tsx` | 管理员 listing 管理页 |

---

## 详细设计

### Step 1: `backend/app/schemas/market.py`（新建）

遵循 `backend/app/schemas/skills.py` 模式。

```python
from __future__ import annotations
from typing import Literal, Optional
from pydantic import BaseModel, Field

ListingStatus = Literal["draft", "published", "archived"]
TrustLevel = Literal["untrusted", "community", "official"]

class CreateListingRequest(BaseModel):
    skill_id: str
    version_id: Optional[str] = None
    source_type: str = "local"                # P2-2: 明确默认 local，PR6 才用 github
    trust_level: TrustLevel = "untrusted"
    display_name: Optional[str] = None
    display_description: Optional[str] = None
    tags: list[str] = Field(default_factory=list)

class UpdateListingRequest(BaseModel):
    status: Optional[ListingStatus] = None
    display_name: Optional[str] = None
    display_description: Optional[str] = None
    tags: Optional[list[str]] = None
    trust_level: Optional[TrustLevel] = None
    version_id: Optional[str] = None

class InstallSkillRequest(BaseModel):
    # P1-2: 删除 user_id，单租户固定 system
    pin_version: bool = False
```

### Step 2: `backend/app/services/market_service.py`（新建）

遵循 `skill_service.py` 模式：所有函数 `(conn, ...)` 签名，使用 `fetch_all/fetch_one/execute` + `%s` 占位符。

| 函数 | 签名 | 说明 |
|------|------|------|
| `create_listing` | `(conn, payload: dict) -> dict` | 验证 skill_id 存在 → INSERT（status=draft, source_type=local）→ 返回完整记录 |
| `update_listing` | `(conn, listing_id: str, payload: dict) -> dict` | PATCH 字段；status→published 时自动设 published_at |
| `list_listings` | `(conn, *, status, tag, keyword, include_all) -> list[dict]` | JOIN skills；`include_all=False` 只返回 published |
| `get_listing` | `(conn, listing_id: str) -> dict \| None` | 单条查询 JOIN skills |
| `install_skill` | `(conn, listing_id: str, payload: dict) -> dict` | **幂等 + 可重装**：见下方设计 |
| `uninstall_skill` | `(conn, install_id: str) -> None` | 软删除：status→archived, install_count -1 |
| `list_installs` | `(conn) -> list[dict]` | JOIN listings + skills，固定 user_id=system |

**幂等 + 可重装安装设计（P1-3 修订）：**

```python
def install_skill(conn, listing_id: str, payload: dict) -> dict:
    USER_ID = "system"
    # 1. 验证 listing 存在且 status=published
    # 2. 查找现有记录: SELECT * WHERE user_id='system' AND listing_id=?
    # 3. 三种情况（install_count 语义：当前有效安装数）:
    #    a) 不存在 → INSERT active → install_count + 1
    #    b) 存在且 status != 'active' → UPDATE status='active' (重装) → install_count + 1
    #    c) 已 active → 直接返回现有记录（install_count 不变）
    # 4. 返回记录
    #
    # 卸载时 install_count = max(0, install_count - 1)
    # 因此：安装 +1，卸载 -1，重装 +1（因为卸载时已 -1），净效果始终反映当前有效数
```

**P1-2: user_id 固定为 `"system"`**，不从外部接收。

**P2-2: source_type** 在 service 层 `create_listing` 中明确写入 payload 的 `source_type`（默认 `"local"`），覆盖表级 `github` 默认值。PR6 GitHub 导入时才传 `source_type="github"`。

**tags 序列化：** 用 `dumps_json/loads_json`（已有工具函数），存储为 JSON text 字符串。

**卸载：** 软删除（status→archived）+ `install_count = max(0, install_count - 1)`，不物理删行，保留安装历史。

### Step 3: `backend/app/api/v1/market.py`（新建）

```python
router = APIRouter(prefix="/market", tags=["market"])
```

**Feature flag 策略：** 每个路由开头调用 `_check_feature_flag()`，flag 关闭时返回 404。

```python
def _check_feature_flag() -> None:
    if not get_settings().feature_skill_market:
        raise HTTPException(404, "skill market feature is disabled")
```

**端点清单（P1-1 + P1-A 修订）：**

| 方法 | 路径 | 认证 | 说明 |
|------|------|------|------|
| POST | `/market/listings` | require_admin | 创建 listing |
| PATCH | `/market/listings/{listing_id}` | require_admin | 更新 listing（发布/归档） |
| GET | `/market/listings` | 可选 admin | 浏览 listings（P2-1：admin + include_all=true 看全部） |
| GET | `/market/listings/{listing_id}` | 无 | 查看 listing 详情 |
| POST | `/market/listings/{listing_id}/install` | 无 | 安装 skill（幂等 + 可重装） |
| DELETE | `/market/installs/{install_id}` | 无 | 卸载 skill（P1-A: canonical 路径） |
| GET | `/market/installs` | 无 | 列出用户已安装 skills |

**P2-1 管理员查看全部 listing（A 方案）：**

```python
@router.get("/listings")
def browse_listings(
    include_all: bool = Query(default=False),
    status: Optional[str] = Query(default=None),
    # ...
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
    conn=Depends(get_db),
):
    _check_feature_flag()
    # P2-C: include_all=true 需要有效 admin token，否则 403
    if include_all:
        require_admin(x_admin_token)  # 无效 token → 直接抛 403
    results = list_listings(conn, status=status, ..., include_all=include_all)
    return ok(results)
```

**错误映射：**
- ValueError 含 "not found" → 404
- ValueError 其他 → 400/422
- 返回格式：`ok(data)` / `HTTPException`

### Step 4: `backend/app/main.py`（修改，+2 行）

```python
from app.api.v1.market import router as market_router
# 在 audits_router 注册之后
app.include_router(market_router, prefix=settings.api_prefix)
```

### Step 5: `backend/tests/unit/test_skill_market.py`（新建）

用 FastAPI TestClient + `unittest.mock.patch` 模拟依赖（与 `test_admin_auth.py` 同模式）。

| # | 测试用例 | 预期 |
|---|---------|------|
| T-M3 | POST /market/listings（admin token） | 200, listing created with status=draft |
| T-M4 | PATCH /market/listings/{id} status=published（admin） | 200, status=published |
| T-M5 | GET /market/listings（user, 无 token） | 200, 验证调用 list_listings(include_all=False) |
| T-M6 | POST /market/listings/{id}/install | 200, 安装成功 |
| T-M7 | 卸载后重装 | archived → active，不新建记录，install_count 先 -1 后 +1 |
| T-M8 | 重复安装 active 记录 | 200, install_count 不变 |
| T-M9 | 非管理员传 include_all=true | 403（P2-C: 显式拒绝） |
| T-M11 | DELETE /market/installs/{install_id} | 200, status=archived, install_count -1 |
| T-FF | 任意端点（feature flag off） | 404 |

### Step 6: `frontend/src/lib/api.ts`（修改）

末尾添加类型和 API 函数：

**类型：**
- `MarketListing` — listing 完整信息（含 JOIN 的 skill_name 等）
- `SkillInstall` — 安装记录（含 JOIN 的 display_name, skill_name）
- `CreateListingPayload`, `UpdateListingPayload`, `InstallSkillPayload`

**函数（P1-1 + P1-A 修订）：**
- `listMarketListings(filters?)` → GET /market/listings
- `listMarketListingsAdmin(filters?, adminToken)` → GET /market/listings?include_all=true + X-Admin-Token
- `getMarketListing(listingId)` → GET /market/listings/{id}
- `createMarketListing(payload, adminToken)` → POST /market/listings + X-Admin-Token
- `updateMarketListing(listingId, payload, adminToken)` → PATCH + X-Admin-Token
- `installMarketSkill(listingId, payload?)` → POST /market/listings/{id}/install
- `uninstallMarketSkill(installId)` → DELETE /market/installs/{install_id}（P1-A: canonical）
- `listMyInstalls()` → GET /market/installs（P1-2: 不传 user_id）

### Step 7: `frontend/src/app/(reviewer)/market/page.tsx`（新建）

用户市场浏览页，遵循现有 `(reviewer)/reviews/page.tsx` 模式：

- 搜索栏（Input.Search + tag Select）
- Card grid 展示 published listings
- 每条 Card：display_name, description, tags(Tag), install_count, trust_level(Badge)
- 安装/已安装按钮（通过 listMyInstalls 判断状态）
- Tab 切换：「市场浏览」/「我的 Skills」

### Step 8: `frontend/src/app/(admin)/market/page.tsx`（新建）

管理员 listing 管理页，遵循现有 `(admin)/skills/page.tsx` 模式：

- Table 展示所有 listings（含 draft/archived，通过 include_all=true + admin token 获取）
- 「新建 Listing」按钮 → Modal 表单（选择 skill_id、填写 display_name/description/tags）
- 操作列：发布 / 归档
- 需要 adminToken（可从 localStorage 或输入框获取）

---

## 不改动的文件

- `backend/app/core/config.py` — `feature_skill_market` 已在 PR1 就位
- `backend/app/core/database_pg.py` — 表定义已在 PR1 就位
- `backend/app/api/v1/reviews.py` — 现有路由不变
- `backend/app/services/review_service.py` — 不在本 PR 添加安装检查

## 验证

```bash
# PR4 单测
source backend/.venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest backend.tests.unit.test_skill_market -v

# 全量回归
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest discover -s backend/tests -p 'test_*.py' -v

# 前端构建检查
cd frontend && npm run build
```

## 验收标准（P1-4 + P1-B + P2-C 修订）

1. 管理员可创建/发布/下架 listing
2. 普通用户仅看到 `status=published` 的 listing
3. 管理员可通过 `include_all=true` + admin token 查看全部状态；非管理员传 `include_all=true` → 403
4. 安装/卸载/重装功能正常（幂等 + 可重装）
5. `install_count` 反映当前有效安装数（安装 +1，卸载 -1，重装 +1，重复安装不变）
6. Feature flag 关闭时所有端点返回 404

> **注**："未安装 skill 不能用于创建 task → 400" 移至 PR5 验收。

## 风险控制

- Feature flag 默认关闭 → 零行为变化
- 不修改任何现有路由或 service
- 幂等安装利用 DB UNIQUE 约束 + 先查后写，并发安全
- 卸载是软删除，可恢复
- user_id 固定 `"system"`，与 DB 默认值一致（P1-2）
- source_type 在 service 层明确写入 `"local"`，覆盖表默认值（P2-2）

---

## Codex 评审修订记录

| 编号 | 问题 | 处理 |
|------|------|------|
| P1-1 | 安装路径改为 listing 子资源 | ✅ `POST /market/listings/{id}/install` |
| P1-2 | user_id 固定 system | ✅ 删除 InstallSkillRequest.user_id，service 硬编码 |
| P1-3 | 幂等 + 可重装 | ✅ 先查后写三分支逻辑，替代 ON CONFLICT DO NOTHING |
| P1-4 | 验收条件冲突 | ✅ “未安装不能创建 task” 移至 PR5 |
| P2-1 | 管理员查看全部 listing | ✅ A 方案：include_all + admin token |
| P2-2 | source_type 默认值 | ✅ service 层明确写入 local |
| 追加测试 | T-M7/T-M8/T-M9 | ✅ 纳入测试清单 |
| P1-A | 卸载路径统一 | ✅ canonical: `DELETE /market/installs/{install_id}` |
| P1-B | install_count 语义 | ✅ 当前有效安装数（安装+1, 卸载-1, 重装+1, 重复不变） |
| P2-C | include_all 非管理员处理 | ✅ 显式 403 拒绝 |
