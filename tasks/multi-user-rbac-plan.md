# 多用户体系改造评估与规划

> 状态：**方案评审中**
> 创建时间：2026-03-18

---

## 维度一：当前架构改造可行性评估

### 总体评分：★★★★☆（75/100，良好基础，改造可控）

### 1. 已有的多用户基础设施（利好因素）

| 已就绪能力 | 现状 | 评价 |
|-----------|------|------|
| **认证框架** | Bearer Token 映射（`AUTH_USER_TOKENS=user1:token1`）+ `get_user_id()` 依赖注入 | ✅ 骨架完整，替换为 JWT/Session 即可 |
| **Admin 鉴权** | `require_admin()` + `X-Admin-Token` + timing-safe 比较 | ✅ 可直接扩展为 RBAC 中间件 |
| **MCP 三级 RBAC** | `viewer(0) < reviewer(1) < admin(2)` + 工具白名单 + Skill→Tool 矩阵 | ✅ 角色体系已成型，可复用到 Web 端 |
| **用户身份表** | `im_user_bindings` 表已有 role、display_name、is_active | ✅ 可扩展为统一用户表 |
| **前端 Auth 管道** | `userHeaders()` 自动注入 `Authorization` + `X-User-Id` + `X-Admin-Token` | ✅ 已全局化，改造成本低 |
| **数据隔离（部分）** | chat_sessions、files、library_folders、skill_installs、general_runs 均有 `user_id`/`owner_user_id` | ✅ 约 60% 的表已有用户列 |

### 2. 需要补齐的短板（改造工作量）

| 缺失项 | 现状 | 改造难度 | 影响面 |
|--------|------|----------|--------|
| **用户注册/登录** | 无 users 表、无密码存储、无登录页面 | 🟡 中等 | 新增模块，不影响现有代码 |
| **JWT/Session 机制** | 纯静态 Token 映射，无过期/刷新 | 🟡 中等 | 替换 `deps.py` 中的认证逻辑 |
| **前端路由守卫** | 无 middleware.ts、无角色判断，侧边栏菜单全量展示 | 🟢 简单 | 加 Next.js middleware + 菜单过滤 |
| **review_runs 用户隔离** | 无 `owner_user_id` 列，列表接口需 admin token | 🟡 中等 | 加列 + 改 API 过滤逻辑 |
| **review_cases 用户隔离** | 无用户列 | 🟢 简单 | 加列 + 外键 |
| **Skills 权限模型** | 全局共享，无 owner/visibility | 🟡 中等 | 需区分"系统 Skill"和"用户 Skill" |
| **KB 文档隔离** | 上传时硬编码 `owner_user_id="system"` | 🟢 简单 | 改为传入 user_id |
| **统一权限中间件** | Web API 端点权限检查不一致（有的查 admin，有的不查） | 🟡 中等 | 需要统一改造所有路由 |

### 3. 架构优势（为什么说改造可控）

**a) 后端依赖注入模式天然适合**

```python
# 现有模式 — 改造只需替换依赖实现
user_id: str = Depends(get_user_id)      # 已有
_admin: str = Depends(require_admin)      # 已有
# 未来只需加
current_user: User = Depends(get_current_user)  # 新增
_perm: None = Depends(require_permission("skill:write"))  # 新增
```

FastAPI 的 `Depends` 机制让权限检查可以逐端点渐进式添加，不需要一次性改完。

**b) 数据库 migration 友好**

PostgreSQL + SQLAlchemy Core，加列加表加索引都是标准 ALTER TABLE，现有 `init_pg_tables()` 支持增量建表。

**c) 前端 API 层已全局化**

所有后端调用经过 `requestJson()` → `userHeaders()`，改造认证头只需改一处。

**d) MCP 侧 RBAC 可直接复用**

`tool_gate.py` 的 ROLE_HIERARCHY + ROLE_GATE 模式可直接搬到 Web API 端。

### 4. 风险点

| 风险 | 说明 | 缓解措施 |
|------|------|----------|
| **历史数据归属** | 现有 review_runs 没有 owner，迁移后归谁？ | 全部归 admin 或指定默认用户 |
| **Skills 共享语义变化** | 现在所有人看到所有 Skill，改后需要区分"系统级"和"用户级" | 引入 `visibility_scope` 而非硬隔离 |
| **前后端改造需同步** | 登录/权限涉及前后端联动 | 按 Phase 分层推进 |

### 5. 现有关键文件参考

| 文件 | 作用 |
|------|------|
| `backend/app/api/deps.py` | 认证依赖（`get_user_id`, `require_admin`） |
| `backend/app/core/config.py` | 认证配置（`AUTH_USER_TOKENS`, `ADMIN_TOKEN`, `AUTH_DEBUG_MODE`） |
| `backend/app/core/database_pg.py` | 全部表定义（判断哪些表有/没有 user 列） |
| `backend/app/mcp/tool_gate.py` | MCP RBAC 角色层级 + 工具门控 |
| `backend/app/mcp/identity.py` | MCP 身份解析（`im_user_bindings` 表） |
| `backend/app/mcp/acl.py` | 对象级 ACL（review 所有权检查） |
| `backend/app/services/library_access_service.py` | 文档可见性规则（已实现的隔离模板） |
| `frontend/src/lib/api.ts` | 前端 Auth 管道（`userHeaders()`, `getUserId()`, `getAuthToken()`） |
| `frontend/src/components/layout/sidebar-data.ts` | 侧边栏菜单定义 |

---

## 维度二：改造规划

### 总体分层

```
Phase 0: 用户基座（必须先做）
    ↓
Phase 1: 认证体系（登录/注册/会话）
    ↓
Phase 2: 权限框架（RBAC + 前端路由守卫）
    ↓
Phase 3: 数据隔离（逐表加 owner + API 过滤）
    ↓
Phase 4: 管理面板（用户管理 + 权限分配 UI）
```

---

### Phase 0: 用户基座

**目标**：建立 `users` 表和基础用户模型

**数据库变更**：

```
新增表: users
├── user_id (PK, UUID)
├── username (UNIQUE, 登录名)
├── display_name (显示名)
├── email (UNIQUE, 可选)
├── password_hash (bcrypt)
├── role (enum: admin / reviewer / viewer)
├── is_active (boolean, 默认 true)
├── created_at
└── updated_at
```

**关键决策**：
- `users` 表与现有 `im_user_bindings` 表建立外键关系（`platform_user_id → users.user_id`）
- 现有 `user_id="default"` 的数据迁移到一个种子 admin 用户
- 密码用 bcrypt，不做自研加密

**改造文件**：
- `backend/app/core/database_pg.py` — 新增 users 表定义
- `backend/app/schemas/auth.py`（新增）— User / UserCreate / UserUpdate Pydantic models

**工作量**：~1-2 天

---

### Phase 1: 认证体系

**目标**：登录/登出 + JWT Token + 前端登录页

#### 后端改造

| 文件 | 改造内容 |
|------|----------|
| `backend/app/api/v1/auth.py`（新增） | `POST /auth/login`、`POST /auth/refresh`、`GET /auth/me` |
| `backend/app/api/deps.py` | `get_current_user()` 替换 `get_user_id()`，从 JWT 解析用户；保留 `AUTH_DEBUG_MODE` 兼容本地开发 |
| `backend/app/core/config.py` | 新增 `JWT_SECRET`、`JWT_EXPIRE_MINUTES` |

**JWT 策略**：
- Access Token: 短期（30 分钟）
- Refresh Token: 长期（7 天），存 httpOnly cookie
- 兼容方案：现有 `AUTH_USER_TOKENS` 静态 Token 保留为 API Key 模式（给自动化/MCP 用）

#### 前端改造

| 文件 | 改造内容 |
|------|----------|
| `frontend/src/app/login/page.tsx`（新增） | 登录表单页面 |
| `frontend/src/middleware.ts`（新增） | 未登录 → 重定向 `/login` |
| `frontend/src/lib/api.ts` | `userHeaders()` 改为从 cookie/memory 读 JWT；`setAuthToken()` 改为写 JWT |
| `frontend/src/lib/auth-context.tsx`（新增） | React Context 存储当前用户信息（user_id, role, display_name） |

#### 兼容策略
- `get_current_user()` 内部：JWT → Bearer Token(legacy) → DEBUG 模式，三级降级
- 不破坏现有 MCP HMAC 链路（MCP 走独立认证路径）

**工作量**：~3-4 天

---

### Phase 2: 权限框架

**目标**：统一的 RBAC 权限检查 + 前端菜单/路由隔离

#### 角色定义（复用 MCP 已有体系）

| 角色 | 权限范围 | 对应菜单 |
|------|----------|---------|
| **admin** | 全部功能：Skill 管理、KB 管理、市场管理、审计、IM 配置、用户管理 + 所有 reviewer 权限 | (admin) + (reviewer) 全部 |
| **reviewer** | 创建/查看**自己的**评审任务、通用任务、Chat 会话、市场浏览/安装、资料库（个人+共享） | (reviewer) 全部 |
| **viewer** | 只读：查看被分享的评审报告、搜索 KB、浏览市场 | (reviewer) 子集，去掉"创建"类操作 |

#### 后端改造

新增统一权限依赖（`backend/app/api/deps.py`）：

```python
# 思路示意
def require_role(min_role: str):
    """工厂函数，生成角色检查依赖"""
    def checker(current_user: User = Depends(get_current_user)):
        if ROLE_HIERARCHY[current_user.role] < ROLE_HIERARCHY[min_role]:
            raise HTTPException(403, "insufficient permissions")
        return current_user
    return checker

# 使用：
@router.post("/skills/import-markdown")
def import_skill(..., user=Depends(require_role("admin"))):
    ...

@router.post("/reviews")
def create_review(..., user=Depends(require_role("reviewer"))):
    ...
```

#### 端点权限映射

| 端点组 | 最低角色 | 当前状态 |
|--------|---------|---------|
| `POST /skills/*`、`POST /kb/*`、审计、发布 | admin | ✅ 已有 `require_admin`，替换即可 |
| `POST /reviews`、`POST /general-tasks`、`POST /chat/*` | reviewer | 🟡 需加权限检查 |
| `GET /reviews/{自己的}`、`GET /market/listings` | viewer | 🟡 需加权限检查 |

#### 前端改造

| 文件 | 改造内容 |
|------|----------|
| `frontend/src/middleware.ts` | 根据 JWT payload 中的 role 做路由守卫：viewer 访问 `/skills` → 重定向 |
| `frontend/src/components/layout/sidebar-data.ts` | `buildSidebarData()` 增加 `role` 参数，按角色过滤菜单项 |
| 各 admin 页面 | 按钮级权限控制（如 viewer 看不到"创建"按钮） |

**工作量**：~3-4 天

---

### Phase 3: 数据隔离

**目标**：所有核心业务数据按用户隔离

#### 数据库变更

| 表 | 变更 | 迁移策略 |
|----|------|---------|
| `review_runs` | 新增 `owner_user_id` 列 + 索引 | 现有数据 → 种子 admin 用户 |
| `review_cases` | 新增 `owner_user_id` 列 | 同上 |
| `skills` | 新增 `owner_user_id` + `visibility_scope`（system/user） | 现有 → system 级 |
| `skill_versions` | 通过 skills 外键继承隔离 | 无需额外列 |
| `kb_documents` | 已有 `owner_user_id`，去掉硬编码 `"system"` | 改 `kb.py` 上传逻辑 |
| `skill_market_listings` | 已有 `publisher_id`，加可见性 | 现有 → system |

#### API 过滤改造（核心工作）

```
GET /reviews        → WHERE owner_user_id = current_user (admin 看全部)
GET /reviews/{id}   → WHERE owner_user_id = current_user OR role=admin
GET /skills         → WHERE visibility_scope='system' OR owner_user_id = current_user
GET /kb/documents   → 复用 library_access_service 已有的可见性逻辑（已实现！）
```

#### Skills 共享模型

```
┌─────────────────────────────────────┐
│         系统 Skills (system)         │  ← admin 创建，所有人可见可用
├─────────────────────────────────────┤
│   用户 Skills (user + owner_id)      │  ← reviewer 自建，仅自己可见
├─────────────────────────────────────┤
│   市场安装 Skills (via installs)     │  ← 通过市场安装，按 install 记录隔离
└─────────────────────────────────────┘
```

**工作量**：~4-5 天

---

### Phase 4: 管理面板

**目标**：Admin 可在 UI 上管理用户和权限

#### 新增页面

| 页面 | 路径 | 功能 |
|------|------|------|
| 用户列表 | `(admin)/users/page.tsx` | 表格展示所有用户，搜索/筛选/分页 |
| 创建用户 | 对话框 | 用户名、密码、角色、显示名 |
| 编辑用户 | 对话框 | 修改角色、启用/禁用、重置密码 |
| IM 绑定管理 | 在用户详情中 | 关联/解绑 IM 身份 |

#### 后端 API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/v1/users` | GET | 列表（admin only） |
| `/api/v1/users` | POST | 创建用户（admin only） |
| `/api/v1/users/{id}` | PATCH | 修改角色/状态（admin only） |
| `/api/v1/users/{id}/reset-password` | POST | 重置密码（admin only） |
| `/api/v1/auth/change-password` | POST | 用户自改密码 |

**工作量**：~2-3 天

---

## 总体时间线

```
Phase 0 (用户基座)     ████                    1-2 天
Phase 1 (认证体系)     ████████                3-4 天
Phase 2 (权限框架)     ████████                3-4 天
Phase 3 (数据隔离)     ██████████              4-5 天
Phase 4 (管理面板)     ██████                  2-3 天
                                        ─────────────
                                        总计: 13-18 天
```

## 推荐实施顺序

- **Phase 0+1 可以合并为第一个 PR**（用户表 + 登录），这是所有后续工作的前提
- **Phase 2+3 可以并行推进** — 权限框架管"谁能调什么接口"，数据隔离管"调了接口能看到什么数据"，互不阻塞
- **Phase 4 放最后** — 在权限和隔离都就位后再做管理 UI

## 不变式

- MCP HMAC 链路不受影响（独立认证路径）
- 现有 `AUTH_USER_TOKENS` 静态 Token 保留为 API Key 模式（给自动化用）
- `AUTH_DEBUG_MODE` 保留用于本地开发
- 所有历史数据迁移到种子 admin 用户，不丢失
