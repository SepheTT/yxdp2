# Chat-First 用户接入与访问画像实施方案（2026-04-21，rev 2026-04-22）

> 状态：Draft v2
> 适用范围：登录后默认进入 Chat、Chat 页面隐藏全局 Sidebar、管理员为用户配置“聊天优先”工作模式
> 关联文档：`tasks/unified-permission-two-phase-plan-2026-03-27.md`

---

## 1. 目标摘要

这份方案解决两个具体诉求：

1. 普通用户登录后，可以直接进入 Chat，而不是先进入工作台首页。
2. 进入 Chat 时，不显示全局工作台 Sidebar，但保留 Chat 自己的左侧会话列表，形成“左侧会话列表 + 右侧聊天窗口”的双栏体验。

这份方案同时回答一个管理问题：

- 管理员应当在哪里给用户设置这类能力？

本方案的明确结论是：

- **不新增第 4 类 `role` 来表达“聊天优先用户”**
- **在现有 `admin > 用户管理` 页面上新增一个用户字段 `access_profile`**
- **`role` 继续负责权限上限，`access_profile` 负责默认入口和界面壳模式**
- **字段名继续使用 `access_profile`，但管理端 UI 统一使用“工作模式（Mode）”作为显示文案**

推荐首期落地范围：

- 实现 `standard` 和 `chat_first` 两种工作模式
- `admin` 首期固定为 `standard`，不开放 `chat_first/chat_only`
- 暂不把“只能用 Chat”的强限制作为首期主线
- `chat_only` 作为 Phase 2 增强项，再补真正的白名单与后端 403

---

## 2. 当前现状

### 2.1 登录默认入口

当前登录成功后，前端默认跳转到 `/`，而不是 `/chat`。

现状落点：

- `frontend/src/app/login/page.tsx`
- 登录成功后使用 `safeNext`，默认值是 `/`

这意味着：

- 即使普通用户以 Chat 为主，登录后仍先看到工作台首页

### 2.2 全局 Sidebar 当前总是包裹已登录页面

当前 `client-layout` 只对 `/login` 做了例外；除了登录页之外，所有页面都会包在全局 `SidebarLayout` 里。

现状落点：

- `frontend/src/app/client-layout.tsx`

这意味着：

- 进入 `/chat` 或 `/chat/:sessionId` 时，仍会显示全局 `AppSidebar`

### 2.3 Chat 模块已经有自己独立的左侧会话列表

Chat 模块本身已经具备双栏基础：

- `frontend/src/app/(reviewer)/chat/layout.tsx`
- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`
- `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`

当前行为是：

- Chat layout 左侧渲染 `ChatSessionSidebarNav`
- 右侧渲染实际会话页面 `ChatView`

因此，目标体验里需要隐藏的其实是：

- 全局 `AppSidebar`

而**不应该**隐藏的是：

- Chat 自己的左侧会话列表

### 2.4 `/chat` 当前还是欢迎页，不是直接进入会话

当前 `/chat` 页面是一个欢迎/入口页，点击“新建对话”后才会进入 `/chat/:sessionId`。

现状落点：

- `frontend/src/app/(reviewer)/chat/page.tsx`

这意味着：

- 即使登录默认跳到 `/chat`，用户也还需要再点一次“新建对话”

### 2.5 用户管理入口已经存在

当前管理员已经有一套可用的用户管理链路：

- 前端页面：`frontend/src/app/(admin)/users/page.tsx`
- 前端 API：`frontend/src/lib/api.ts`
- 后端接口：`backend/app/api/v1/users.py`

当前已支持配置：

- `role`
- `department`
- `is_active`
- `is_department_head`

这说明：

- “用户访问画像”的配置应优先扩展在现有用户管理页里
- **当前不需要新开独立权限页面**

### 2.6 用户菜单当前挂在全局 Sidebar Footer

当前退出登录、个人设置、平台配置等入口都在全局 Sidebar Footer 的用户菜单里。

现状落点：

- `frontend/src/components/layout/app-sidebar.tsx`

这意味着：

- 一旦 `/chat` 不再包 `SidebarLayout`，这些入口也会一并消失
- Chat 页面必须补自己的 top bar / user menu，不能只做“隐藏 Sidebar”

### 2.7 Chat feature flag 目前只影响导航，不覆盖路由直达

当前仓库已有 `FEATURE_CHAT` 和前端 `getFeatureFlags()`，但它们主要用于控制侧边导航和 Chat 侧栏自身内容。

现状落点：

- 后端配置：`backend/app/core/config.py`
- 前端 flags：`frontend/src/lib/api.ts`
- Sidebar 数据：`frontend/src/components/layout/sidebar-data.ts`
- Chat 侧栏：`frontend/src/components/chat/ChatSessionSidebarNav.tsx`

这意味着：

- chat-first 用户登录时可以根据 flag 回退
- 但已登录用户直接输入 `/chat`、从历史记录进入 `/chat/:sessionId` 时，当前没有统一路由保护

### 2.8 Chat 移动端按钮仍依赖全局 SidebarTrigger

`ChatSessionSidebarNav` 在移动端顶部仍渲染了 `SidebarTrigger`。

现状落点：

- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`

这意味着：

- 如果 `/chat` 不再包全局 `SidebarLayout`，这个按钮会退化成无意义控件
- Chat 自己的 top bar 需要接管移动端入口

---

## 3. 方案边界

### 3.1 本方案要做的

- 让管理员能把某个用户设置为“聊天优先”
- 让这类用户登录后默认进入 Chat
- 让 Chat 页面不再包全局 Sidebar
- 给 Chat 页面补自己的 top bar / 用户菜单
- 让 `/chat` 自动进入最近会话，若无会话则自动新建
- 保持现有 `admin / member / viewer` 角色体系不变

### 3.2 本方案不做的

- 不引入新的粗粒度角色，例如 `chat_user`
- 不新建独立“权限中心”页面
- 不重构现有统一权限骨架
- 不在首期就实现复杂的页面级 ACL 配置后台
- 不把“默认入口”误写成“真实权限隔离”
- 不在 Phase 1 就引入通用 policy 引擎

---

## 4. 核心设计决策

### 4.1 权限与体验分层

建议采用下面的分层模型：

| 维度 | 作用 |
|------|------|
| `role` | 权限上限：`admin / member / viewer` |
| `department` | 部门边界 |
| `is_department_head` | 部门内附加审批权 |
| `access_profile` | 默认入口、界面壳模式、后续可扩展的路由白名单策略 |

核心原则：

- `role` 不承载“默认去哪个页面”
- `access_profile` 不承载“是否拥有 admin/member 权限”

最终有效访问语义遵循：

`effective access = role upper bound ∩ access_profile policy`

但要把 Phase 1 和 Phase 2 说清楚：

- Phase 1：`standard.policy = ALL`
- Phase 1：`chat_first.policy = ALL`
- Phase 2：`chat_only.policy = CHAT_ROUTE_WHITELIST`

也就是说：

- **Phase 1 只有入口和界面壳变化，没有新的权限白名单引擎**
- **真正的“只能访问 Chat”要到 Phase 2 才成立**

### 4.2 为什么不新增第 4 个 `role`

如果仅为了“登录后直接进 Chat”，就新增一个角色，会把两件事混在一起：

- 权限
- 体验偏好

这样会带来三个问题：

1. `role` 语义被污染，后续越来越难维护
2. 容易出现角色膨胀，例如 `chat_user`、`search_user`、`writer_user`
3. 以后如果一个 `member` 也想走 Chat-first，又不得不复制出新的角色组合

因此本方案明确不建议新增：

- `chat_user`
- `assistant_user`
- 其他仅表达入口偏好的角色

### 4.3 Phase 1 组合规则

为保证首期语义清晰，Phase 1 明确约束有效组合：

- `admin + standard`：允许
- `member + standard`：允许
- `member + chat_first`：允许
- `viewer + standard`：允许
- `viewer + chat_first`：允许

首期不开放：

- `admin + chat_first`
- `admin + chat_only`
- `member/viewer + chat_only`

这样做的原因是：

1. `admin` 必然需要稳定进入管理后台，不应首期再引入“隐藏全局导航后的逃生舱”复杂度
2. `chat_only` 若没有前后端白名单和 403，只会制造“看似隔离，实际没隔离”的假象
3. `admin` 如需使用 Chat，仍可在 `standard` 模式下手动进入 `/chat`

后续如果产品确实需要 `admin + chat_first`，可以在 Chat 自己的 top bar 完整具备“返回工作台”后再重新评估。

---

## 5. 目标用户模型

### 5.1 新增字段：`access_profile`（UI 文案：工作模式）

建议在 `users` 上新增字段：

- `access_profile VARCHAR NOT NULL DEFAULT 'standard'`

建议语义如下：

| 值 | UI 文案 | 含义 | 首期是否开放 |
|---|---|---|---|
| `standard` | 标准工作台 | 登录后进入 `/` | 是 |
| `chat_first` | 聊天优先 | 登录后进入 `/chat`，Chat 页面隐藏全局 Sidebar，但仍保留原 `role` 权限范围 | 是 |
| `chat_only` | 仅聊天 | 登录后进入 `/chat`，并限制其它页面访问 | 否，Phase 2 |

补充约束：

- 字段名保持 `access_profile`
- 管理端、表单和帮助文案统一显示为“工作模式（Mode）”
- 首期 `admin` 只能选择 `standard`

### 5.2 推荐映射关系

推荐把你关心的“普通业务用户，但主要用聊天”定义为：

- `role = member`
- `access_profile = chat_first`

如果是轻量只读用户：

- `role = viewer`
- `access_profile = chat_first`

如果未来真的存在“只能用 Chat 的账号”：

- `role = member` 或 `viewer`
- `access_profile = chat_only`

---

## 6. 管理员在哪里设置这类权限

结论：

- **就在现有“用户管理”页设置**
- **不新增独立页面**

原因：

1. 现有 `users` 页面已经是管理员配置用户角色、状态、部门的正式入口
2. `access_profile` 本质上是用户级属性，不是全局策略中心
3. 现在就独立拆新页面，会过早复杂化

推荐改法：

- 在 `frontend/src/app/(admin)/users/page.tsx` 的创建和编辑弹窗中新增一个 `工作模式` 下拉框
- 列表页**不新增单独宽列**，避免表格继续横向膨胀
- 列表中可在 `角色` 单元格下方加一个紧凑 badge，仅在 `chat_first` 时显示，例如：`成员 · 聊天优先`
- `chat_only` 首期不出现在 UI 里
- 如后续要加筛选器，也复用同一组选项常量

推荐交互：

- 默认值为 `standard`
- 当 `role = admin` 时，`工作模式` 强制为 `standard` 并禁用选择
- 表单说明文案统一解释：
  - `标准工作台`：登录后进入工作台首页
  - `聊天优先`：登录后进入 Chat，保留原业务权限

推荐共享枚举源：

- 后端：`backend/app/api/v1/users.py` 中维护 `VALID_ACCESS_PROFILES`
- 前端：在 `frontend/src/lib/api.ts` 中维护 `ACCESS_PROFILE_OPTIONS`
- 前端可额外保留 `RESERVED_ACCESS_PROFILE_OPTIONS` 作为 Phase 2 预留，但首期 UI 只渲染已启用项
- `ACCESS_PROFILE_OPTIONS` 建议包含：
  - `value`
  - `label`
  - `description`
  - `enabled`

这样可以避免以下三处枚举漂移：

- 用户管理弹窗
- 可能的筛选器
- 登录页/跳转策略说明文案

### 什么时候才需要新页面

只有在出现以下需求时，才考虑新建“权限策略/访问控制”页面：

- 按部门批量设置默认工作模式
- 按用户组批量设置
- 页面权限、按钮权限、数据权限需要独立配置
- 需要查看权限变更审计历史
- 需要多套访问策略模板复用

当前阶段，这些都不是刚需。

---

## 7. 访问语义与页面矩阵

### 7.1 Phase 1 推荐矩阵

| 组合 | 登录默认页 | 全局 Sidebar | Chat 左侧会话列表 | Chat top bar | 访问范围 |
|------|------------|--------------|-------------------|--------------|----------|
| `admin + standard` | `/` | 显示 | 在 Chat 内显示 | 显示 | 现有 admin 全量权限 |
| `member + standard` | `/` | 显示 | 在 Chat 内显示 | 显示 | 现有 member 权限 |
| `viewer + standard` | `/` | 显示 | 在 Chat 内显示 | 显示 | 现有 viewer 权限 |
| `member + chat_first` | `/chat` | Chat 页隐藏，其它页显示 | 显示 | 显示 | 与 `member + standard` 相同 |
| `viewer + chat_first` | `/chat` | Chat 页隐藏，其它页显示 | 显示 | 显示 | 与 `viewer + standard` 相同 |

Phase 1 的关键点是：

- `chat_first` 只是“默认入口 + 页面壳模式”的调整
- 它**不是**“禁止访问其它页面”的强权限
- `admin` 首期固定使用 `standard`

### 7.2 Phase 2 可选矩阵

| 组合 | 登录默认页 | 全局 Sidebar | Chat 左侧会话列表 | Chat top bar | 访问范围 |
|------|------------|--------------|-------------------|--------------|----------|
| `member + chat_only` | `/chat` | 不显示 | 显示 | 显示 | 只允许 Chat 相关页 |
| `viewer + chat_only` | `/chat` | 不显示 | 显示 | 显示 | 只允许 Chat 相关页 |

明确约束：

- `admin + chat_only` 语义冲突，后续也不建议开放

---

## 8. 后端实施方案

### 8.1 数据库层

涉及文件：

- `backend/app/core/database_pg.py`

需要先对齐仓库现状：

- 当前 repo 走的是 **SQLAlchemy Core table 定义 + `init_pg_tables()` 内的幂等 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`**
- 当前**没有 Alembic**

因此推荐迁移方式不是写独立裸 SQL 文档，而是直接走现有幂等路径。

建议变更：

1. 在 `users = Table(...)` 中新增 `access_profile`
2. 在 `init_pg_tables()` 中追加幂等迁移语句
3. 对历史用户显式回填 `standard`

推荐迁移步骤：

```sql
ALTER TABLE users ADD COLUMN IF NOT EXISTS access_profile VARCHAR DEFAULT 'standard';
UPDATE users SET access_profile = 'standard' WHERE access_profile IS NULL;
UPDATE users SET access_profile = 'standard' WHERE role = 'admin' AND access_profile <> 'standard';
ALTER TABLE users ALTER COLUMN access_profile SET DEFAULT 'standard';
ALTER TABLE users ALTER COLUMN access_profile SET NOT NULL;
```

建议说明：

- Phase 1 先不加 DB 级 `CHECK`
- 先沿用仓库当前风格：应用层白名单校验
- 迁移里额外把历史 `admin + 非 standard` 脏数据统一清洗回 `standard`
- 后续如 `chat_only` 真上线，再决定是否增加 DB 级约束

### 8.2 认证与当前用户上下文

涉及文件：

- `backend/app/schemas/auth.py`
- `backend/app/api/deps.py`
- `backend/app/api/v1/auth.py`
- `backend/app/services/auth_service.py`

建议变更：

1. `CurrentUser` 新增字段 `access_profile: str = "standard"`
2. `LoginResponse` 新增 `access_profile`
3. `MeResponse` 新增 `access_profile`
4. `_user_to_current()` / `get_current_user()` 组装 `CurrentUser` 时带上 `access_profile`
5. Debug/synthetic user 若无 DB 行，默认 `access_profile = "standard"`
6. `POST /auth/login` 响应直接返回 `access_profile`
7. `GET /auth/me` 响应也返回 `access_profile`

为什么 `login` 和 `me` 都要返回：

- 登录页在拿到 `POST /auth/login` 响应后就要立即决定跳 `/` 还是 `/chat`
- 刷新页面后，前端 `AuthProvider` 会依赖 `/auth/me` 做 hydration
- 两条链路必须返回同一字段，才能避免“刚登录是 chat-first，刷新后又短暂按 standard 处理”的不一致

### 8.3 用户管理 CRUD

涉及文件：

- `backend/app/api/v1/users.py`

建议变更：

1. `CreateUserRequest` 新增 `access_profile`
2. `UpdateUserRequest` 新增 `access_profile`
3. `list_users` 查询和 `_user_row_to_dict()` 响应中返回 `access_profile`
4. 应用层新增 `VALID_ACCESS_PROFILES`
5. 创建用户和更新用户时做组合校验

Phase 1 推荐规则：

- `VALID_ACCESS_PROFILES = {"standard", "chat_first"}`
- `role = admin` 时只允许 `access_profile = "standard"`
- 缺省值按 `standard`

这样处理的原因是：

- `chat_only` 还没有路由白名单和后端 403，不应提前对外开放
- `admin + chat_first` 首期不做，避免在管理后台和 Chat 壳之间引入额外逃生逻辑

### 8.4 Phase 2 的硬限制预留

如果后续启用 `chat_only`，后端需要补充：

1. 把 `VALID_ACCESS_PROFILES` 扩展到 `{"standard", "chat_first", "chat_only"}`
2. 页面相关 API 的访问范围校验
3. 非 Chat 页面接口直接返回 403
4. 不能只靠前端隐藏入口

本期不建议一开始就把 `chat_only` 做进首发主链路。

---

## 9. 前端实施方案

### 9.1 类型与用户态闭环

涉及文件：

- `frontend/src/lib/auth-context.tsx`
- `frontend/src/lib/api.ts`

建议变更：

1. `AuthUser` 新增 `access_profile`
2. `MeProfile` 新增 `access_profile`
3. 用户管理相关类型新增 `access_profile`
4. `auth.login()` 保存用户态时带上 `access_profile`
5. `AuthProvider` 中 `setUser(data)` 的 `/auth/me` hydration 结果也带上 `access_profile`

这里要明确“闭环”包含三处：

- 类型：`AuthUser`
- 登录完成后立即落到前端用户态：`auth.login()`
- 刷新后的 hydration：`/auth/me -> setUser(...)`

否则会出现两个问题：

1. 刚登录时能跳 `/chat`，但用户态里没有 `access_profile`
2. 刷新期间如果某些路由逻辑依赖 `user.access_profile`，会出现短暂按 `standard` 处理的窗口

### 9.2 用户管理页面

涉及文件：

- `frontend/src/app/(admin)/users/page.tsx`
- `frontend/src/lib/api.ts`

建议变更：

1. 在 `frontend/src/lib/api.ts` 定义共享的 `ACCESS_PROFILE_OPTIONS`
2. 创建弹窗新增 `工作模式` 下拉框
3. 编辑弹窗新增 `工作模式` 下拉框
4. 列表页不新增独立宽列，改为在现有 `角色` 区域显示紧凑 badge
5. `role = admin` 时，工作模式自动锁定为 `standard`

推荐交互：

- 默认值为 `standard`
- 当管理员选择 `chat_first` 时，在表单底部展示说明：
  - 登录后进入 Chat
  - Chat 页面隐藏全局 Sidebar
  - 仍保留原 `role` 能访问的页面
- 当 `role = admin` 时，展示说明：
  - 管理员首期固定为标准工作台
  - 如需使用 Chat，可登录后手动进入 `/chat`

### 9.3 登录后的默认跳转

涉及文件：

- `frontend/src/app/login/page.tsx`

推荐策略：

1. 先保留 `next` 参数最高优先级
2. 如果没有 `next`，再根据 `access_profile` 决定默认入口
3. `auth.login()` 要先把完整用户态写入内存，再做 `router.replace(...)`

建议规则：

| 条件 | 跳转 |
|------|------|
| `next` 合法存在 | 跳 `next` |
| `access_profile = chat_first` 且共享 flags helper 返回 `flags.chat = true` | 跳 `/chat` |
| 其它情况 | 跳 `/` |

补充兜底：

- 如果 `chat` feature flag 关闭，则 `chat_first` 自动回退到 `/`
- 如果 feature flag 接口暂时不可用，给出提示后再回退到 `/`
- 不要为了拿 `access_profile` 再额外补一次 `/auth/me`

### 9.4 Chat 壳层：去掉全局 Sidebar，并补自己的 top bar

涉及文件：

- `frontend/src/app/client-layout.tsx`
- `frontend/src/app/(reviewer)/chat/layout.tsx`
- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`

推荐实现：

1. `client-layout` 对 `/chat` 和 `/chat/*` 增加特例
2. 这些路由仍然走 `AuthGuard`
3. 但不再包 `SidebarLayout`
4. `chat/layout.tsx` 负责渲染 Chat 自己的顶层壳

同时要补一层 Chat 自己的 top bar，至少包含：

- 移动端会话列表入口
- 当前用户菜单
- `settings`
- 主题切换
- `logout`

原因：

- 原来这些能力在 `AppSidebar` Footer 里
- 一旦 `/chat` 不再包全局 Sidebar，如果不补 top bar，chat-first 用户将失去退出登录与设置入口

额外约束：

- `ChatSessionSidebarNav` 里的移动端 `SidebarTrigger` 不能再依赖全局 Sidebar
- 应改成 Chat 自己的抽屉入口或由 top bar 统一接管

### 9.5 Chat feature flag 对已登录访问也要生效

涉及文件：

- `frontend/src/app/(reviewer)/chat/layout.tsx`
- 或 Chat 壳内部的专用 guard 组件

推荐实现：

1. 在前端抽一个共享的 `getFeatureFlagsResult()` / memoized helper
2. 登录页和 Chat layout 统一复用这份 helper，而不是各自裸请求
3. helper 至少返回：
   - `flags`
   - `available`
   - 短 TTL cache（例如 5 分钟）
4. 若 `flags.chat === false`，直接 `router.replace("/")`
5. 若 flags 接口不可用，也要给用户一个 toast，再回退

这一步不能只放在登录页，因为它还要覆盖：

- 已登录用户手敲 `/chat`
- 已登录用户从浏览器历史进入 `/chat/:sessionId`
- 已登录用户刷新 Chat 页面

### 9.6 `/chat` 自动进入最近会话或新建会话

涉及文件：

- `frontend/src/app/(reviewer)/chat/page.tsx`
- `frontend/src/lib/api.ts`
- 后端现有会话列表能力已足够，无需新增接口

依据：

- `listChatSessions(limit, offset)` 已存在
- 后端 `list_sessions()` 已按 `updated_at DESC` 排序
- 后端当前还会过滤 `status IN ('active', 'idle')`
- 当前 Chat 会话按 `user_id` 查询，不会混入其它用户或其它部门的会话

推荐行为：

1. 页面挂载后先调用 `listChatSessions(1, 0)`
2. 如果有会话，直接 `router.replace("/chat/:sessionId")`
3. 如果没有会话，则调用 `createChatSession()`，成功后 `router.replace(...)`
4. 页面只显示短暂 loading，不再展示欢迎页主内容
5. 如果最近会话跳转后又遇到 404/403 等异常，则回退到新建会话

这样可以保证：

- 登录后进 `/chat` 时，实际效果是直达可用会话
- 用户以后手动访问 `/chat` 也会得到同样体验
- 已归档/软删会话不会被选中，因为后端列表已经排除了非 `active/idle`

### 9.7 Phase 2 的 `chat_only` 前端限制

如要启用 `chat_only`，前端需补充：

1. 统一路由白名单
2. 非 Chat 页自动重定向回 `/chat`
3. 侧边导航不展示非 Chat 入口
4. 用户菜单中保留最小必要入口，例如 `settings`

注意：

- 这只是前端层限制
- 必须和后端 403 校验一起上线
- `admin + chat_only` 仍然保持非法组合

---

## 10. 推荐分期

### Phase 1：Chat-first 主链路

目标：

- 落地 `standard / chat_first`
- 完成登录入口、用户态、页面壳和 `/chat` 自动进入会话的闭环

范围：

- `users.access_profile`
- `users` CRUD
- `auth/login`
- `auth/me`
- 前端 `AuthUser` / hydration
- 前端 `users` 页面
- 登录默认跳转
- Chat 页自己的 top bar / user menu
- `client-layout` 的 `/chat` 例外
- Chat layout 的 feature flag 守卫
- `/chat` 自动打开最近/新会话

明确不做：

- 不开放 `chat_only`
- 不开放 `admin + chat_first`

预估工期：

- 1 到 2 天

### Phase 2：Chat-only 强限制

目标：

- 支持真正“只能使用 Chat”的账号

范围：

- `chat_only` 白名单放开
- 路由白名单
- 导航裁剪
- 后端访问控制 403
- 回归测试补齐

预估工期：

- 0.5 到 1 天

---

## 11. 验收标准

### 11.1 `admin + standard`

- 登录后进入 `/`
- 仍显示全局 Sidebar
- 可手动进入 `/chat`
- 进入 Chat 后仍能看到 Chat 左侧会话列表和 Chat 自己的 top bar

### 11.2 `member + standard`

- 登录后进入 `/`
- 仍显示全局 Sidebar
- 进入 `/chat/:sessionId` 时仍能看到 Chat 左侧会话列表和 Chat top bar

### 11.3 `member + chat_first`

- 登录后直接进入 `/chat`
- `/chat` 自动打开最近会话；没有会话则自动创建
- Chat 页面不显示全局 Sidebar
- Chat 页面左侧仍有会话列表
- Chat 页面可退出登录、进入个人设置、切换主题
- 仍可访问原 `member` 可访问页面

### 11.4 `viewer + chat_first`

- 登录后直接进入 `/chat`
- Chat 页面不显示全局 Sidebar
- Chat 页面仍保留基本用户菜单入口
- 仍保留 `viewer` 原有权限边界

### 11.5 管理员配置流程

- 管理员可在“用户管理”页创建/编辑用户时设置 `access_profile`
- UI 文案统一显示为“工作模式”
- 用户列表能以紧凑方式看出 `chat_first`
- `admin` 角色不能配置成非 `standard`
- 用户刷新页面后，工作模式配置仍生效

### 11.6 兼容性与回退

- 存量用户未配置时按 `standard` 运行
- `next` 参数跳转不被破坏
- 当 chat feature flag 关闭时，登录阶段会回退到 `/`
- 当 chat feature flag 关闭时，已登录用户直接访问 `/chat` 或 `/chat/:sessionId` 会被回退到 `/`

---

## 12. 测试计划

### 12.1 后端

- `users` create/update/list 返回 `access_profile`
- `auth/login` 返回 `access_profile`
- `auth/me` 返回 `access_profile`
- 无 DB 行的 debug/synthetic user 默认 `standard`
- 非法 `access_profile` 返回 400/422
- `admin + chat_first` / `admin + chat_only` 被拒绝
- 存量用户 `NULL` 值被回填为 `standard`

### 12.2 前端

- `AuthUser`、`auth.login()`、`/auth/me` hydration 三处都保留 `access_profile`
- 登录后根据 `access_profile` 正确跳转
- `next` 参数优先于默认入口
- chat flag 关闭时，登录后不进入 `/chat`
- chat flag 关闭时，直接访问 `/chat` 会被重定向
- `/chat` 不再包全局 Sidebar
- `/chat` 有自己的 top bar / user menu
- `/chat` 自动进入最近会话或新建会话
- 最近会话为空时会自动创建
- 最近会话不可用时会回退到新建会话
- 用户管理弹窗创建和编辑可保存 `access_profile`
- `admin` 角色在用户管理弹窗里只能选择 `standard`

### 12.3 手工回归

- `admin + standard`
- `member + standard`
- `member + chat_first`（已有历史会话）
- `member + chat_first`（无历史会话）
- `viewer + chat_first`
- chat feature flag 关闭场景
- 刷新页面后的 hydration 场景

---

## 13. 风险与注意事项

1. **不要把 `chat_first` 当成权限限制。**
   它是入口和界面壳策略，不是严格 ACL。

2. **`chat_only` 如果上线，必须前后端一起做。**
   只隐藏按钮不算权限控制。

3. **`next` 参数必须保留最高优先级。**
   否则会破坏从深链接登录的体验。

4. **隐藏全局 Sidebar 后，Chat 必须自己补足 top bar。**
   否则 chat-first 用户会失去退出登录、设置和主题切换入口。

5. **移动端不能遗留死掉的 `SidebarTrigger`。**
   `/chat` 脱离 `SidebarLayout` 后，Chat 壳要自己管理移动端入口。

6. **当前不是做新的权限中心。**
   这是用户级工作模式，不是通用 policy engine。

7. **如果未来 Chat 会话不再只按 `user_id` 查询，最近会话选择逻辑要重审。**
   当前 Phase 1 可以依赖现有 `user_id + active/idle` 过滤。

---

## 14. 最终建议

这次建议直接按下面的产品决策推进：

1. 保留 `admin / member / viewer` 三类角色不变
2. 在 `users` 上新增 `access_profile`
3. 字段名叫 `access_profile`，管理端 UI 统一叫“工作模式（Mode）”
4. 首期只上线 `standard` 和 `chat_first`
5. `admin` 首期固定为 `standard`
6. 管理员在现有“用户管理”页设置该字段
7. 登录默认跳转改为：
   - `next` 优先
   - `chat_first -> /chat`
   - 其它 -> `/`
8. 如果 chat feature flag 关闭：
   - 登录时回退到 `/`
   - 已登录访问 `/chat` 也回退到 `/`
9. `client-layout` 对 `/chat`、`/chat/*` 路由不包全局 Sidebar
10. Chat 页面自己提供 top bar / user menu
11. `/chat` 自动打开最近会话；如果没有则自动新建
12. `chat_only` 作为二期增强，等真正需要“聊天专用账号”时再上线

这套方案能满足“普通业务用户，但主要用聊天”的目标，同时避免把权限角色、默认入口和页面壳模式搅在一起，也把首期最容易漏掉的登录态、flag 回退和 Chat 壳层闭环补齐了。
