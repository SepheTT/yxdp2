# Chat-First 用户接入与访问画像实施方案（2026-04-21）

> 状态：Draft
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

推荐首期落地范围：

- 实现 `standard` 和 `chat_first` 两种访问画像
- 暂不把“只能用 Chat”的强限制作为首期主线
- `chat_only` 作为 Phase 2 可选增强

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

---

## 3. 方案边界

### 3.1 本方案要做的

- 让管理员能把某个用户设置为“聊天优先”
- 让这类用户登录后默认进入 Chat
- 让 Chat 页面不再包全局 Sidebar
- 让 `/chat` 自动进入最近会话，若无会话则自动新建
- 保持现有 `admin / member / viewer` 角色体系不变

### 3.2 本方案不做的

- 不引入新的粗粒度角色，例如 `chat_user`
- 不新建独立“权限中心”页面
- 不重构现有统一权限骨架
- 不在首期就实现复杂的页面级 ACL 配置后台
- 不把“默认入口”误写成“真实权限隔离”

---

## 4. 核心设计决策

### 4.1 权限与体验分层

建议采用下面的分层模型：

| 维度 | 作用 |
|------|------|
| `role` | 权限上限：`admin / member / viewer` |
| `department` | 部门边界 |
| `is_department_head` | 部门内附加审批权 |
| `access_profile` | 默认入口、界面壳模式、可选访问范围限制 |

核心原则：

- `role` 不承载“默认去哪个页面”
- `access_profile` 不承载“是否拥有 admin/member 权限”

最终有效权限遵循：

`effective access = role upper bound ∩ access_profile policy`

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

---

## 5. 目标用户模型

### 5.1 新增字段：`access_profile`

建议在 `users` 上新增字段：

- `access_profile VARCHAR NOT NULL DEFAULT 'standard'`

建议枚举如下：

| 值 | 含义 | 首期是否落地 |
|---|---|---|
| `standard` | 标准工作台入口，登录后进入 `/` | 是 |
| `chat_first` | 登录后默认进入 `/chat`，Chat 页面隐藏全局 Sidebar，但仍保留原 `role` 权限范围 | 是 |
| `chat_only` | 登录后默认进入 `/chat`，并限制其它页面访问 | 否，Phase 2 |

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

- 在 `frontend/src/app/(admin)/users/page.tsx` 的创建和编辑弹窗中新增 `access_profile` 下拉框
- 在用户列表中新增一列“访问画像”或“工作模式”
- 可选新增筛选项：按 `access_profile` 过滤

推荐文案：

| 选项值 | 管理端显示文案 |
|---|---|
| `standard` | 标准工作台 |
| `chat_first` | 聊天优先 |
| `chat_only` | 仅聊天 |

表单帮助文案建议：

- `标准工作台`：登录后进入工作台首页
- `聊天优先`：登录后进入 Chat，保留原业务权限
- `仅聊天`：登录后进入 Chat，并限制其它工作台页面

### 什么时候才需要新页面

只有在出现以下需求时，才考虑新建“权限策略/访问控制”页面：

- 按部门批量设置默认访问画像
- 按用户组批量设置
- 页面权限、按钮权限、数据权限需要独立配置
- 需要查看权限变更审计历史
- 需要多套访问策略模板复用

当前阶段，这些都不是刚需。

---

## 7. 访问语义与页面矩阵

### 7.1 Phase 1 推荐矩阵

| 组合 | 登录默认页 | 全局 Sidebar | Chat 左侧会话列表 | 访问范围 |
|------|------------|--------------|-------------------|----------|
| `admin + standard` | `/` | 显示 | 在 Chat 内显示 | 现有 admin 全量权限 |
| `member + standard` | `/` | 显示 | 在 Chat 内显示 | 现有 member 权限 |
| `viewer + standard` | `/` | 显示 | 在 Chat 内显示 | 现有 viewer 权限 |
| `member + chat_first` | `/chat` | Chat 页隐藏，其它页显示 | 显示 | 与 `member + standard` 相同 |
| `viewer + chat_first` | `/chat` | Chat 页隐藏，其它页显示 | 显示 | 与 `viewer + standard` 相同 |

Phase 1 的关键点是：

- `chat_first` 只是“默认入口 + 页面壳模式”的调整
- 它**不是**“禁止访问其它页面”的强权限

### 7.2 Phase 2 可选矩阵

| 组合 | 登录默认页 | 全局 Sidebar | Chat 左侧会话列表 | 访问范围 |
|------|------------|--------------|-------------------|----------|
| `member + chat_only` | `/chat` | 不显示 | 显示 | 只允许 Chat 相关页 |
| `viewer + chat_only` | `/chat` | 不显示 | 显示 | 只允许 Chat 相关页 |

---

## 8. 后端实施方案

### 8.1 数据库层

涉及文件：

- `backend/app/core/database_pg.py`

建议变更：

1. 在 `users` 表新增 `access_profile`
2. 默认值为 `standard`
3. 对历史用户做回填

建议迁移方式：

```sql
ALTER TABLE users
ADD COLUMN IF NOT EXISTS access_profile VARCHAR NOT NULL DEFAULT 'standard';
```

可选加强：

- 在应用层做枚举校验
- 如仓库已有统一约束风格，也可追加 `CHECK (access_profile IN (...))`

回填策略：

- 所有存量用户统一回填 `standard`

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
4. `get_current_user()` 从 DB user row 组装 `CurrentUser` 时带上 `access_profile`
5. Debug/synthetic user 若无 DB 行，默认 `access_profile = "standard"`

为什么 `login` 也要返回：

- 登录页在拿到 `POST /auth/login` 响应后就要决定跳转到 `/` 还是 `/chat`
- 不能依赖登录后再额外调用一次 `/auth/me`

### 8.3 用户管理 CRUD

涉及文件：

- `backend/app/api/v1/users.py`

建议变更：

1. `CreateUserRequest` 新增 `access_profile`
2. `UpdateUserRequest` 新增 `access_profile`
3. `VALID_ACCESS_PROFILES = {"standard", "chat_first", "chat_only"}`
4. `list_users` 查询和 `_user_row_to_dict()` 响应中返回 `access_profile`
5. 创建用户和更新用户时做应用层校验

建议规则：

- 缺省值按 `standard`
- `admin` 允许配 `chat_first` 吗：
  - 首期建议允许，但默认仍推荐 `standard`
  - 若产品上不希望 admin 走 Chat-first，可在 UI 层隐藏，不必在数据库层封死

### 8.4 Phase 2 的硬限制预留

如果后续启用 `chat_only`，后端需要补充：

1. 页面相关 API 的访问范围校验
2. 非 Chat 页面接口直接返回 403
3. 不能只靠前端隐藏入口

本期不建议一开始就把 `chat_only` 做进首发主链路。

---

## 9. 前端实施方案

### 9.1 类型与用户态

涉及文件：

- `frontend/src/lib/auth-context.tsx`
- `frontend/src/lib/api.ts`

建议变更：

1. `AuthUser` 新增 `access_profile`
2. 用户管理相关类型新增 `access_profile`
3. `auth.login()` 保存用户态时带上 `access_profile`
4. 登录后刷新时，`/auth/me` hydration 也带上 `access_profile`

### 9.2 用户管理页面

涉及文件：

- `frontend/src/app/(admin)/users/page.tsx`

建议变更：

1. 创建弹窗新增 `access_profile` 下拉框
2. 编辑弹窗新增 `access_profile` 下拉框
3. 列表新增“访问画像”列
4. 可选新增 `access_profile` 过滤器

推荐交互：

- 默认值为 `standard`
- 当管理员选择 `chat_first` 时，在表单底部展示说明：
  - 登录后进入 Chat
  - Chat 页面隐藏全局 Sidebar
  - 仍保留原 `role` 能访问的页面

### 9.3 登录后的默认跳转

涉及文件：

- `frontend/src/app/login/page.tsx`

推荐策略：

1. 先保留 `next` 参数最高优先级
2. 如果没有 `next`，再根据 `access_profile` 决定默认入口

建议规则：

| 条件 | 跳转 |
|------|------|
| `next` 合法存在 | 跳 `next` |
| `access_profile = chat_first` | 跳 `/chat` |
| `access_profile = chat_only` | 跳 `/chat` |
| 其它情况 | 跳 `/` |

补充兜底：

- 如果 `chat` feature flag 关闭，则 `chat_first/chat_only` 自动回退到 `/`

### 9.4 去掉 Chat 页的全局 Sidebar

涉及文件：

- `frontend/src/app/client-layout.tsx`

推荐实现：

- 对 `/chat` 和 `/chat/*` 增加特例
- 这些路由仍然走 `AuthGuard`
- 但不再包 `SidebarLayout`

效果：

- 全局 `AppSidebar` 不显示
- Chat 自己的 `ChatSessionSidebarNav` 仍正常显示

推荐判断方式：

- `pathname === "/chat" || pathname.startsWith("/chat/")`

### 9.5 `/chat` 自动进入最近会话或新建会话

涉及文件：

- `frontend/src/app/(reviewer)/chat/page.tsx`
- `frontend/src/lib/api.ts`
- 后端现有会话列表能力已足够，无需新增接口

依据：

- `listChatSessions()` 已存在
- 后端 `list_sessions()` 已按 `updated_at DESC` 排序

推荐行为：

1. 页面挂载后先拉最近一条会话
2. 如果有会话，直接 `router.replace("/chat/:sessionId")`
3. 如果没有会话，则调用 `createChatSession()`，成功后 `router.replace(...)`
4. 页面只显示短暂 loading，不再展示欢迎页主内容

这样可以保证：

- 登录后进 `/chat` 时，实际效果是直达可用会话
- 用户以后手动访问 `/chat` 也会得到同样体验

### 9.6 Phase 2 的 `chat_only` 前端限制

如要启用 `chat_only`，前端需补充：

1. `AuthGuard` 或统一路由策略中增加白名单
2. 非 Chat 页自动重定向回 `/chat`
3. 侧边导航不展示非 Chat 入口
4. 用户菜单中保留最小必要入口，例如 `settings`

注意：

- 这只是前端层限制
- 必须和后端 403 校验一起上线

---

## 10. 推荐分期

### Phase 1：Chat-first 主链路

目标：

- 落地 `standard / chat_first`
- 完成登录入口、页面壳和 `/chat` 自动进入会话的闭环

范围：

- `users.access_profile`
- `users` CRUD
- `auth/login`
- `auth/me`
- 前端 `users` 页面
- 登录默认跳转
- `client-layout` 的 `/chat` 例外
- `/chat` 自动打开最近/新会话

预估工期：

- 1 到 2 天

### Phase 2：Chat-only 强限制

目标：

- 支持真正“只能使用 Chat”的账号

范围：

- `chat_only` 路由白名单
- 导航裁剪
- 后端访问控制 403
- 回归测试补齐

预估工期：

- 0.5 到 1 天

---

## 11. 验收标准

### 11.1 `member + standard`

- 登录后进入 `/`
- 仍显示全局 Sidebar
- 进入 `/chat/:sessionId` 时仍能看到 Chat 左侧会话列表

### 11.2 `member + chat_first`

- 登录后直接进入 `/chat`
- `/chat` 自动打开最近会话；没有会话则自动创建
- Chat 页面不显示全局 Sidebar
- Chat 页面左侧仍有会话列表
- 仍可访问原 `member` 可访问页面

### 11.3 `viewer + chat_first`

- 登录后直接进入 `/chat`
- Chat 页面不显示全局 Sidebar
- 仍保留 `viewer` 原有权限边界

### 11.4 管理员配置流程

- 管理员可在“用户管理”页创建/编辑用户时设置 `access_profile`
- 用户列表可看到该字段当前值
- 用户刷新页面后，画像配置仍生效

### 11.5 兼容性

- 存量用户未配置时按 `standard` 运行
- `next` 参数跳转不被破坏
- 当 chat feature flag 关闭时，Chat-first 用户自动回退到 `/`

---

## 12. 测试计划

### 12.1 后端

- `users` create/update/list 返回 `access_profile`
- `auth/login` 返回 `access_profile`
- `auth/me` 返回 `access_profile`
- 无 DB 行的 debug user 默认 `standard`
- 非法 `access_profile` 返回 400/422

### 12.2 前端

- 用户管理弹窗创建和编辑可保存 `access_profile`
- 登录后根据 `access_profile` 正确跳转
- `/chat` 不再包全局 Sidebar
- `/chat` 自动进入最近会话或新建会话
- `next` 参数优先于默认入口

### 12.3 手工回归

- `admin + standard`
- `member + standard`
- `member + chat_first`
- `viewer + chat_first`
- chat feature flag 关闭场景

---

## 13. 风险与注意事项

1. **不要把 `chat_first` 当成权限限制。**
   它是入口和界面壳策略，不是严格 ACL。

2. **`chat_only` 如果上线，必须前后端一起做。**
   只隐藏按钮不算权限控制。

3. **`next` 参数必须保留最高优先级。**
   否则会破坏从深链接登录的体验。

4. **移动端体验需要接受“会话列表变抽屉”。**
   这是 Chat 现有壳的正常行为，不是 bug。

5. **不要把这个需求扩展成新的权限中心。**
   当前只是用户级访问画像，不值得新开复杂配置系统。

---

## 14. 最终建议

这次建议直接按下面的产品决策推进：

1. 保留 `admin / member / viewer` 三类角色不变
2. 在 `users` 上新增 `access_profile`
3. 首期只上线 `standard` 和 `chat_first`
4. 管理员在现有“用户管理”页设置该字段
5. 登录默认跳转改为：
   - `standard -> /`
   - `chat_first -> /chat`
6. `client-layout` 对 `/chat`、`/chat/*` 路由不包全局 Sidebar
7. `/chat` 自动打开最近会话；如果没有则自动新建
8. `chat_only` 作为二期增强，等真正需要“聊天专用账号”时再上线

这套方案能满足“普通业务用户，但主要用聊天”的目标，同时避免把权限角色、默认入口和页面壳模式搅在一起。
