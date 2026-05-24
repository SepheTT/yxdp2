# chat_first 用户账户菜单 + 自助修改密码

**日期:** 2026-05-24
**作者:** Ryan
**状态:** Design — 待用户审阅

---

## 1. 背景

当前项目支持三种 `access_profile`:`standard`、`chat_first`、`chat_only`(Phase 2 预留,UI disabled)。

- 后端**已经具备完整的密码自助修改能力**:`POST /auth/change-password`(`backend/app/api/v1/auth.py:137-150`)对所有登录用户开放,不区分 `access_profile`。
- 工作台(`standard`)用户**已有可用的入口**:Sidebar 用户菜单 →「个人设置」→ `/settings` 页面(`frontend/src/app/settings/page.tsx`)有完整的密码修改 + 个人信息编辑表单。
- `chat_first` 用户**没有入口**:
  - 不套全局 Sidebar(`frontend/src/app/client-layout.tsx:14-18`)
  - `auth-context.tsx:196-208` 会把 `/settings` 等非 `/chat` 路由强制弹回 `/chat`
  - `ChatShellHeader.tsx` 已经有 DropdownMenu 用户菜单,**但 `isChatFirst` 分支故意把「个人设置」省略**(`ChatShellHeader.tsx:70-94`),目前 chat_first 用户能看到的菜单只剩用户信息卡 + 退出登录

本设计为 `chat_first` 用户补齐自助修改密码 + 编辑 display_name/email 的能力。

## 2. 目标与非目标

### 目标
- `chat_first` 用户可在 Chat 界面内修改自己的登录密码(需输入旧密码)
- `chat_first` 用户可在 Chat 界面内修改自己的 display_name 与 email
- 不离开 `/chat` 路由,不触发 `auth-context` 的强制重定向
- `standard` 用户现有体验不变
- 后端零改动

### 非目标
- 启用 `chat_only` 档位(保持 Phase 2 预留状态)
- 改造 Sidebar 用户菜单(standard 用户的入口完好)
- 强制密码修改后重新登录(与 standard 用户 `/settings` 现有行为保持一致)
- 密码强度策略变更(沿用现有 ≥6 字符 + 两次输入一致的前端校验)
- API Token 管理(`/auth/api-tokens`)纳入新弹层

## 3. 范围内的关键决策(已与用户对齐)

| 决策 | 选择 |
|---|---|
| chat_first 入口形式 | Chat 头部用户菜单加一项「账户设置」,**弹层**呈现表单(不跳页) |
| 弹层范围 | 个人信息(display_name/email)+ 安全(修改密码),双 Tab |
| chat_only(Phase 2) | 本次不动 |
| 改密码后行为 | 不强制 logout,只 toast 提示;与 `/settings` 现有行为一致 |

## 4. 架构概览

```
chat_first 用户登录 → /chat
  ↓
ChatShellHeader (现有组件,新增菜单项)
  └─ DropdownMenu
      ├─ 用户信息卡 (现有)
      ├─ [新] 账户设置 → setAccountDialogOpen(true)
      └─ 退出登录 (现有)

AccountDialog (新组件)
  └─ Tabs (shadcn)
      ├─ 个人信息: <ProfileFormSection /> → updateMe()
      └─ 安全:     <PasswordFormSection /> → changePassword()

ProfileFormSection / PasswordFormSection (新共享子组件)
  ↑ 同时被 /settings 页面 与 AccountDialog 复用
```

## 5. 详细改动清单

### 5.1 前端新增

#### A. `<AccountDialog />`(新文件)

- **位置:** `frontend/src/components/account/AccountDialog.tsx`
- **Props:**
  ```ts
  interface AccountDialogProps {
    open: boolean;
    onOpenChange: (open: boolean) => void;
  }
  ```
- **结构:**
  - shadcn `<Dialog />` + `<Tabs />`
  - Tab 1「个人信息」:渲染 `<ProfileFormSection />`
  - Tab 2「安全」:渲染 `<PasswordFormSection />`
- **数据来源:** `useAuth()` context
- **关闭逻辑:** 表单成功后保留弹层不自动关(允许连续操作两个 Tab),关闭按钮在右上角(Dialog 自带)
- **toast:** 成功后弹 sonner toast 提示

#### B. `<ProfileFormSection />`(新共享文件)

- **位置:** `frontend/src/components/account/ProfileFormSection.tsx`
- **Props:** 无(从 `useAuth()` 取当前用户初值)
- **行为:**
  - 字段:`display_name`、`email`(`username` 与 `role` 只读展示)
  - 提交:`api.updateMe({ display_name, email })` → 成功 toast「个人信息已更新」+ 调用 `refreshMe()`(若 auth-context 已有)或本地 set
  - 错误处理:与现有 settings/page.tsx 一致(409 邮箱重复、400 校验错误的中文提示)
- **复用:** 同时被 `settings/page.tsx` 与 `AccountDialog` 引用

#### C. `<PasswordFormSection />`(新共享文件)

- **位置:** `frontend/src/components/account/PasswordFormSection.tsx`
- **Props:** 无
- **行为:**
  - 字段:旧密码、新密码、确认新密码
  - 客户端校验:新密码 ≥ 6 字符、两次输入一致(沿用 `settings/page.tsx:113-131` 现有规则)
  - 提交:`api.changePassword(oldPassword, newPassword)` → 成功 toast「密码已修改」+ 清空表单
  - 错误处理:400「当前密码错误」按现有规则展示
- **复用:** 同时被 `settings/page.tsx` 与 `AccountDialog` 引用

### 5.2 前端修改

#### D. `ChatShellHeader.tsx`

- **文件:** `frontend/src/components/chat/ChatShellHeader.tsx`
- **改动 1:** 在 `isChatFirst` 分支(`ChatShellHeader.tsx:70-94` 之外的 chat_first 路径)添加一个 `<DropdownMenuItem onClick={...}>账户设置</DropdownMenuItem>`,放在用户信息卡和退出登录之间。
- **改动 2:** 组件本地 state `const [accountDialogOpen, setAccountDialogOpen] = useState(false)`。
- **改动 3:** 在 header 渲染末尾挂载 `<AccountDialog open={accountDialogOpen} onOpenChange={setAccountDialogOpen} />`。
- **icon:** lucide `<Settings />`(与 sidebar 菜单「个人设置」入口的图标一致)。

#### E. `settings/page.tsx`(重构,行为不变)

- **文件:** `frontend/src/app/settings/page.tsx`
- **改动:** 把现有"个人信息"卡和"安全设置"卡内部的表单与提交逻辑**替换为**引用 `<ProfileFormSection />` 和 `<PasswordFormSection />`。
- **目的:** 保证 chat_first 弹层与 standard `/settings` 页的密码/个人信息编辑行为**单一来源**,避免双份维护。
- **要求:** 重构后 standard 用户视觉与交互**不可有可察觉差异**(QA 步骤会要求人工核对)。

### 5.3 后端

**零代码改动。** 仅 verify(已在调研中确认):

- `POST /auth/change-password`(`backend/app/api/v1/auth.py:137-150`)用 `Depends(get_current_user)`,不区分 access_profile ✓
- `PATCH /auth/me`(`backend/app/api/v1/auth.py:105-134`)用 `Depends(get_current_user)`,不区分 access_profile ✓

### 5.4 测试

#### 后端集成测试(新增)

- **文件:** `backend/tests/integration/test_chat_first_self_service.py`(目录已存在)
- **测试用例:**
  1. `test_chat_first_user_can_change_own_password`:创建 access_profile=chat_first 用户 → 用其 JWT 调 `/auth/change-password` → 200 → 旧密码再登失败 → 新密码再登成功
  2. `test_chat_first_user_change_password_rejects_wrong_old`:旧密码错 → 400「incorrect current password」
  3. `test_chat_first_user_can_update_own_profile`:chat_first 用户 PATCH `/auth/me` 改 display_name/email → 200 → GET `/auth/me` 字段已更新
  4. `test_chat_first_user_email_unique_violation`:已被他人占用的 email → 409

#### 前端

- **不新增** e2e(项目无 e2e 框架)。
- **人工 QA 检查表**(在 PR 描述里列):
  - chat_first 用户登录后在 `/chat` 顶栏看到「账户设置」
  - 点击后弹层正常打开,两个 Tab 可切换
  - 修改密码成功后 toast,弹层保持打开,可继续操作
  - 修改 display_name 成功后 toast,左侧用户名同步刷新
  - 旧密码错时显示错误提示
  - standard 用户的 `/settings` 页面**视觉与行为无变化**(重构 sanity check)

## 6. 数据流

### 6.1 密码修改路径(chat_first 用户)

```
ChatShellHeader.DropdownMenuItem onClick
  → setAccountDialogOpen(true)
  → AccountDialog open, default Tab=个人信息
  → 用户切到「安全」
  → PasswordFormSection: 填三个字段 + 提交
  → api.changePassword(old, new)
  → POST /auth/change-password (Authorization: Bearer <jwt>)
  → backend verify_password(old) → update_user_password(new)
  → 200 { message: "password changed" }
  → toast「密码已修改」+ 清空表单
  → 用户可继续切到「个人信息」Tab 或关闭弹层
```

### 6.2 个人信息修改路径

类似上,走 `api.updateMe()` → `PATCH /auth/me`。

## 7. 风险与边角

| 风险/边角 | 影响 | 应对 |
|---|---|---|
| settings 页面重构引入回归 | 中 | 重构后人工 QA 表必查 standard 用户体验;两个子组件无 props,逻辑 1:1 平移 |
| 弹层在 `/chat` 内打开会被 auth-context 弹回吗? | 无 | 弹层是组件级 state,不动 URL,不触发 pathname 监听 ✓ |
| chat_first 用户能否调 `PATCH /auth/me`? | 无 | 后端不区分 access_profile,已验证 ✓ |
| Admin 是否可能为 chat_first? | 无 | `(admin)/users/page.tsx` 强制 admin 必须 standard;chat_first 菜单不需要「平台配置」项 ✓ |
| 改完密码后 JWT 仍有效? | 低 | 与 `/settings` 现有行为一致;若未来需要"改密强制重登",作为独立 ticket |
| 用户菜单视觉风格是否与 sidebar 一致? | 低 | ChatShellHeader 已用同一套 DropdownMenu primitives,新增 item 风格自然一致 |

## 8. 复杂度估算

| 类目 | 文件 | 估算行数 |
|---|---|---|
| 新增 `AccountDialog.tsx` | 1 | ~80 |
| 新增 `ProfileFormSection.tsx` | 1 | ~120(从 settings 平移) |
| 新增 `PasswordFormSection.tsx` | 1 | ~120(从 settings 平移) |
| 修改 `ChatShellHeader.tsx` | 1 | +~15 |
| 重构 `settings/page.tsx` | 1 | -~200, +~30(替换为子组件引用) |
| 新增后端测试 | 1 | ~150 |
| **合计** | **6 个文件** | **~315 净增** |

## 9. 实施顺序

1. 抽离共享子组件 `<ProfileFormSection />` + `<PasswordFormSection />`,先在 `settings/page.tsx` 里完成替换,确保 standard 用户行为不变(人工跑一次回归)
2. 新增 `<AccountDialog />`,引用两个子组件
3. 修改 `ChatShellHeader.tsx`,挂载 dialog 并加菜单项
4. 后端集成测试
5. 人工 QA 表

## 10. 验收标准

- [ ] chat_first 用户在 `/chat` 顶栏点用户菜单可看到「账户设置」
- [ ] 「账户设置」弹层包含「个人信息」「安全」两个 Tab
- [ ] chat_first 用户可成功修改自己的密码,新密码可登录,旧密码不可登录
- [ ] chat_first 用户可成功修改自己的 display_name 与 email
- [ ] 后端集成测试 4 个用例全部通过
- [ ] standard 用户的 `/settings` 页面视觉与交互无可察觉差异(人工核对通过)
- [ ] standard 用户的 Sidebar 用户菜单不受影响
