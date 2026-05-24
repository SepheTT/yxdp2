# chat_first 用户账户菜单 + 自助修改密码

**日期:** 2026-05-24
**作者:** Ryan
**状态:** Design v2.7 — 八轮 review 后修订,待 re-review

**修订摘要(v2 vs v1):**
- §5.1.B ProfileFormSection 契约:从「Props 无 / useAuth + refreshMe」改为「controlled props + AccountDialog 负责 getMe」,与 Plan 实际实现对齐(回应 v1 P1-2)
- §2/§5/§10:`AuthContext` 加 `refreshMe()` 纳入本次范围,顺手修 pre-existing 的 header/sidebar 不同步问题(回应 v1 P1-4)
- §5.2.E + §10:承认 `/settings` 4 处可见 UX 变化(dirty badge、密码状态 badge、3 张 grid 卡、侧边账户概览 live preview),不再宣称「视觉无可察觉差异」(回应 v1 P1-3)
- §5.1.A + §10:AccountDialog / settings 加 profile 拉取失败态(loadError + 重试按钮)(回应 v1 P1-5)
- §2 + §10:明确「不支持清空 email/display_name」为 pre-existing 限制(回应 v1 P2-3)

**v2.1 修订(回应 v2 review):**
- §5.1.B 行为顺序:`refreshMe` **不能 await** 在保存主链路 — 改为「① toast → ② 立即 `onSuccess?.()` 同步父级 → ③ `void refreshMe()` fire-and-forget」(回应 v2 P1-1,避免慢网络拖住按钮 saving 状态)
- 软化措辞:「用户已批准 / 已 sign off」→「与用户口径对齐(brainstorming 期 AskUserQuestion 确认)」

**v2.2 修订(回应 v3 review):**
- §5.2.F + §5.1.B:解决 refreshMe 「best-effort 异步」与验收「立即同步」的语义冲突 — 在 AuthContext 加一个**同步**方法 `updateUserProfile(patch)`,ProfileFormSection 保存成功后**先**用 PATCH /auth/me 的 response 立即本地 patch AuthContext.user(同步,瞬时完成,不依赖网络),**再** `void refreshMe()` 作为后台校准。验收「顶栏立即同步刷新」因此成为硬保证(本地 patch 保证),refreshMe 仍是 best-effort(回应 v3 P1-1)
- §7 风险表 + §10:把残留「用户已显式批准」措辞软化为「与用户口径对齐」(回应 v3 P2-1)

**v2.3 修订(回应 v4 review):**
- §5.2.F + Plan Task 2:**refreshMe 加 `authEpochRef` 双重 guard** — login/logout 递增 epoch,refreshMe setUser 前检查 epoch + `prev ? ... : prev` 兜底,防过期响应在 logout/切号后复活旧用户(v4 P1-1)
- §5.2.D + Plan Step 6.3:DropdownMenuItem onSelect **加 `setTimeout(..., 0)` defer** 打开 Dialog — 沿用 `my-skills/page.tsx:796` 仓库现有 Radix workaround,防 scroll-lock 竞态(v4 P1-2)
- §2 目标 + §10 验收 + 全文:refreshMe 旧口径统一为 `updateUserProfile` 保证立即同步,refreshMe 只是后台校准(v4 P2-1)
- §2 非目标「清空」标题反向 + 归因更正(前端 `|| undefined`,而非后端 `is not None`)(v4 P2-2)

**v2.4 修订(回应 v5 review):**
- §5.2.F + Plan Task 2 Step 2.4:**refreshMe 升级为三层 guard** — 仅外层 epoch check 不够,因为 `await res.json()` 也是异步 await 点,可能横跨 logout/切号。把 epoch + user_id check 移入 `setUser` updater 函数体内(react updater 在 commit 阶段才跑,能拿到最新 React state)。这关闭了 v5 review 指出的 json() 延迟窗口(回应 v5 P1-1)
- Plan Step 2.6:手测脚本换成 monkey-patch `Response.prototype.json` 让 /auth/me json() 延迟 6 秒,确定性触发竞态窗口(覆盖 logout + 切号两种场景)
- Plan AccountDialog 说明 / standard QA / chat_first QA / PR 摘要 / Spec standard 验收:残留的「refreshMe 已生效」/「refreshMe 顺带修」等旧口径全部改为「`updateUserProfile` 本地 patch 保证立即同步」(v5 P2-1)
- Spec §4 架构图 + §6.1 数据流:旧的 `setAccountDialogOpen(true)` / `onClick` 表达更新为 `onSelect → setTimeout(() => setAccountDialogOpen(true), 0)`,与 §5.2.D 详细设计一致(v5 P2-2)

**v2.5 修订(回应 v6 review):**
- **§5.2.F + Plan Task 2 Step 2.1/2.4 + Plan Task 4 Step 4.1:`updateUserProfile` 加 expectedUserId guard**。签名改为 `updateUserProfile(expectedUserId, patch)`;实现 `setUser((prev) => prev && prev.user_id === expectedUserId ? {...prev, ...patch} : prev)`;ProfileFormSection 用 `updateMe()` 返回的 `result.user_id` 调用。防 PATCH /auth/me 慢返回 + 切号期间,A 的 patch 写到 B 用户 context(回应 v6 P1-1)
- §5.2.F 详细改动清单:把 refreshMe 与 updateUserProfile 的完整 guard 代码与 inline 注释写在 Spec 里(不只是 Plan 里),实施者只看 Spec 也能写对实现(回应 v6 P2-1)
- Plan PR body Summary:把 refresh guard 描述精确到「`authEpochRef` snapshot + epoch 再次检查 + `prev.user_id === data.user_id` updater 内 user_id 检查」,而不只是「authEpochRef guard」;同步显式提 `updateUserProfile(result.user_id, ...)` 的 expectedUserId guard(回应 v6 P2-2)
- Plan Step 2.6:新增 **测试 3**(PATCH /auth/me 慢返回 + 切号 → `updateUserProfile` expectedUserId guard 应丢弃 patch),覆盖 v6 P1-1 的核心窗口
- ProfileFormSection.onSuccess result 类型补 `user_id` 字段

**v2.6 修订(回应 v7 review):**
- **AccountDialog + settings 的父级 `setProfile` 加 expectedUserId guard**(v7 P1-1):用 `setProfile((prev) => prev && prev.user_id === result.user_id ? {...prev, ...} : prev)`。原方案只在 AuthContext 加 guard,父级本地 snapshot 仍可能被 stale onSuccess 污染。Spec §5.1.B props 注释 + Plan Task 5/7 onSuccess 实现同步更新
- §5.1.B ProfileFormSection props:`onSuccess` 类型补 `user_id: string`,并在注释里明确「父级 MUST 用 result.user_id guard setProfile」(v7 P2-1)
- **Plan Step 2.6 测试 3 拆分**(v7 P1-2):因 `client-layout.tsx:26-56` 是双 AuthProvider 分支,logout/login 路径会 unmount 旧 provider,**旧的 PATCH-延迟测试不能区分有 guard / 无 guard**(假阳性风险)。拆为 **测试 3a**(同 provider 内 deterministic harness,用 user_id mismatch 直接测 guard 拦截)+ **测试 3b**(原路径手测,降级为 sanity check)。3a 需要 dev-only 临时暴露 `window.__authForTest`,测试后 git revert
- 残留 `updateUserProfile(patch)` 旧签名清理(v7 P2-2):Spec §2 目标 / Plan Architecture / Plan Task 2 目的 / Plan AccountDialog 说明 / Plan PR body Summary 全部更新为 `updateUserProfile(expectedUserId, patch)`

**v2.7 修订(回应 v8 review):**
- **Plan Step 2.6 测试 3a 用错 localStorage key**(v8 P1):原文档写 `localStorage.getItem("auth.user_id")` 是错的,真实 key 是 `user_id`(`api.ts:1730`),且值是普通字符串非 JSON。修正为从 `window.__authForTest.user?.user_id` 拿(harness 暴露多加 `user` 字段),不依赖 localStorage。原方案会让正确实现的「场景 1 同账户 patch 生效」**误判失败**,反而误报 guard 实现有 bug
- **Plan Step 2.6 还原 + Step 2.7 加 commit gate**(v8 P2):还原段从「git revert(切勿 commit 到 main)」改为「手动删 harness 块 + `rg \"__authForTest\" frontend/src/lib/auth-context.tsx` 期望无输出」;Step 2.7 在 `git add` 之前加同款 grep gate(harness 即便包在 `process.env.NODE_ENV === "development"` 内也不应进 git 历史)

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
- `AuthContext` 加 `updateUserProfile(expectedUserId, patch)`(本地同步 patch + expectedUserId guard,「立即同步」硬保证)与 `refreshMe()`(后台 best-effort 校准,带 epoch + user_id 多层 guard),使 `chat_first` 与 `standard` 用户改 display_name 后 header / sidebar 用户名自动同步(顺手修复 pre-existing 不同步问题)
- `standard` 用户 `/settings` 的核心**交互能力**(密码修改、个人信息修改)**完全保留**;允许 4 处装饰性 UI 元素出现可见变化(§5.2.E 详细列出,§10 验收)
- 后端零改动

### 非目标
- 启用 `chat_only` 档位(保持 Phase 2 预留状态)
- 改造 Sidebar 用户菜单(standard 用户的入口完好)
- 强制密码修改后重新登录(与 standard 用户 `/settings` 现有行为保持一致)
- 密码强度策略变更(沿用现有 ≥6 字符 + 两次输入一致的前端校验)
- API Token 管理(`/auth/api-tokens`)纳入新弹层
- **不支持清空 email / display_name**(本 PR 不提供清空路径):前端 `displayName || undefined` / `email || undefined` 把空字符串省略 → 请求 JSON 不包含该字段 → 后端 `req.display_name` / `req.email` 为 `None` → `update_user_profile` 的 `if x is not None` 跳过该字段。注意:**后端本身收到空字符串会写入数据库**(因为 `"" is not None`),所以这是个前端取舍 — UI 不发空字符串。沿用现有 settings 页面行为,本次不改(`backend/app/services/auth_service.py:184-213`、`frontend/src/app/settings/page.tsx:93-94` 原表单同款逻辑)。

## 3. 范围内的关键决策(已与用户对齐)

| 决策 | 选择 |
|---|---|
| chat_first 入口形式 | Chat 头部用户菜单加一项「账户设置」,**弹层**呈现表单(不跳页) |
| 弹层范围 | 个人信息(display_name/email)+ 安全(修改密码),双 Tab |
| chat_only(Phase 2) | 本次不动 |
| 改密码后行为 | 不强制 logout,只 toast 提示;与 `/settings` 现有行为一致 |
| settings 视觉差异 | **承认有可见变化**(§5.2.E 列明 4 处);共享子组件保持纯,不反向暴露 dirty / status 回调 |
| display_name 改完后 header 同步 | **顺手修**:AuthContext 加 `updateUserProfile`(本地同步 patch,「立即同步」硬保证)+ `refreshMe`(后台 best-effort 校准);ProfileFormSection 在 updateMe 成功后顺序调两者 |

## 4. 架构概览

```
chat_first 用户登录 → /chat
  ↓
ChatShellHeader (现有组件,新增菜单项)
  └─ DropdownMenu
      ├─ 用户信息卡 (现有)
      ├─ [新] 账户设置 onSelect → setTimeout(() => setAccountDialogOpen(true), 0)
      │                          ◄ defer 1 tick 防 Radix scroll-lock 竞态
      │                            (沿用 my-skills/page.tsx:796 仓库现有 workaround)
      └─ 退出登录 (现有)

AccountDialog (新组件,自己负责 getMe + loadError 态)
  ├─ open=true → getMe() → 成功:setProfile;失败:setLoadError + 重试按钮
  └─ profile 就绪后 → Tabs (shadcn)
      ├─ 个人信息: <ProfileFormSection initial={...} onSuccess={syncProfile} />
      │           → updateMe() success →
      │             ① toast
      │             ② updateUserProfile(result.user_id, {display_name})  ◄ 本地同步 patch + expectedUserId guard,顶栏立即生效
      │             ③ onSuccess(result) ◄ 父级 snapshot 同步
      │             ④ void refreshMe()  ◄ 后台校准(best-effort,不 await)
      └─ 安全:     <PasswordFormSection showAlert={false} />
                  → changePassword()

ProfileFormSection / PasswordFormSection (新共享子组件,controlled)
  ↑ 同时被 /settings 页面(showAlert=true)与 AccountDialog(showAlert=false)复用

AuthContext (扩展,两个新方法)
  ├─ [新] updateUserProfile(expectedUserId, patch): void   ◄ 同步,setUser((prev) => prev?.user_id===expectedUserId ? {...prev,...patch} : prev)
  └─ [新] refreshMe(): Promise<void>       ◄ 异步 best-effort 重拉 /auth/me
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
  - 打开时调 `getMe()` 拉完整 profile(`useAuth().user` 不含 email,无法仅靠 context 渲染表单)
  - profile 成功:渲染 Tabs;profile 失败:渲染错误信息 + 「重试」按钮(回应 P1-5)
  - Tab 1「个人信息」:渲染 `<ProfileFormSection initial...={profile} onSuccess={同步本地 profile 快照} />`
  - Tab 2「安全」:渲染 `<PasswordFormSection showAlert={false} />`
- **状态:**
  - `profile: MeProfile | null`
  - `loading: boolean`
  - `loadError: string | null`(失败时填错误信息)
- **关闭逻辑:** 表单成功后保留弹层不自动关(允许连续操作两个 Tab),关闭按钮在右上角(Dialog 自带)
- **toast:** 成功后弹 sonner toast 提示

#### B. `<ProfileFormSection />`(新共享文件)

- **位置:** `frontend/src/components/account/ProfileFormSection.tsx`
- **Props(controlled,由父组件提供初值):**
  ```ts
  interface ProfileFormSectionProps {
    initialDisplayName: string;
    initialEmail: string;
    username: string;
    role: string;
    /** Called after a successful save. `result.user_id` is forwarded so the
     *  parent MUST guard its local snapshot update against stale writes:
     *    setProfile((prev) =>
     *      prev && prev.user_id === result.user_id ? { ...prev, ... } : prev,
     *    );
     *  See Spec §5.2.E (settings) and §10 acceptance (AccountDialog). */
    onSuccess?: (result: { user_id: string; display_name: string | null; email: string | null }) => void;
  }
  ```
- **行为:**
  - 字段:`display_name`、`email` 可编辑;`username` 与 `role` 只读展示
  - 提交:`api.updateMe({ display_name: dn || undefined, email: em || undefined })`(沿用现有 `|| undefined` 模式 → 不支持清空,与 pre-existing 行为一致)
  - 成功后顺序(v2.2 修订,4 步):
    1. `toast.success("个人信息已更新")`
    2. **同步本地 patch AuthContext** — `updateUserProfile(result.user_id, { display_name: result.display_name })`(用 PATCH 的 response,瞬时完成,顶栏/sidebar 立即生效;email 不进 AuthUser,只用于 onSuccess 反写父级)。`result.user_id` 是同源 guard:如果用户在 PATCH 飞行期间 logout/切号,这个 patch 不会写到新账户上(回应 v6 P1-1)
    3. **立即** `onSuccess?.(result)` 让父级同步本地 snapshot(同步路径)
    4. **fire-and-forget** `void refreshMe()` 后台校准(异步路径,不 await — 若 /auth/me 卡顿不影响保存完成态,也不影响顶栏 — 顶栏已被步骤 2 同步更新)
  - **关键约束:**
    - `refreshMe` 不能 `await` 在保存主链路上,否则慢网络会让按钮卡在 saving 即便 PATCH 已成功
    - 顶栏/sidebar 的「立即同步」靠步骤 2 的 `updateUserProfile`(本地),不靠 `refreshMe`(网络)
  - 错误处理:409 邮箱重复 / 400 校验错误的中文提示(透传后端 message)
- **复用:** 同时被 `settings/page.tsx` 与 `AccountDialog` 引用
- **依赖:** `useAuth()` 必须暴露 `updateUserProfile()` 与 `refreshMe()`(§5.2 F 实现);后者 silently no-op on failure,fire-and-forget 安全

#### C. `<PasswordFormSection />`(新共享文件)

- **位置:** `frontend/src/components/account/PasswordFormSection.tsx`
- **Props:**
  ```ts
  interface PasswordFormSectionProps {
    showAlert?: boolean;  // settings 页传 true(保留教育性 Alert),Dialog 传 false
    onSuccess?: () => void;
  }
  ```
- **行为:**
  - 字段:旧密码、新密码、确认新密码
  - 客户端校验:新密码 ≥ 6 字符、两次输入一致(沿用 `settings/page.tsx:109-131` 现有规则)
  - 提交:`api.changePassword(oldPassword, newPassword)` → 成功 toast「密码已修改」+ 清空表单
  - 错误处理:400「当前密码错误」按现有规则展示
- **复用:** 同时被 `settings/page.tsx` 与 `AccountDialog` 引用

### 5.2 前端修改

#### D. `ChatShellHeader.tsx`

- **文件:** `frontend/src/components/chat/ChatShellHeader.tsx`
- **改动 1:** 在 `isChatFirst` 分支(`ChatShellHeader.tsx:70-94`)添加一个 `<DropdownMenuItem onSelect={() => setTimeout(() => setAccountDialogOpen(true), 0)}>账户设置</DropdownMenuItem>`,放在用户信息卡和退出登录之间。**必须 defer 一 tick**(`setTimeout(..., 0)`)— 这是仓库现存的 Radix workaround(见 `frontend/src/app/my-skills/page.tsx:796-820` 同款注释)。直接同步 `setOpen(true)` 会让 DropdownMenu 关闭和 Dialog 打开的 scroll-lock counters 竞态,留下 body `pointer-events: none` 残留,Dialog 取消后整页不可点击。
- **改动 2:** 组件本地 state `const [accountDialogOpen, setAccountDialogOpen] = useState(false)`。
- **改动 3:** 在 header 渲染末尾挂载 `<AccountDialog open={accountDialogOpen} onOpenChange={setAccountDialogOpen} />`。
- **icon:** lucide `<Settings />`(与 sidebar 菜单「个人设置」入口的图标一致)。

#### E. `settings/page.tsx`(重构,承认 4 处可见 UX 变化)

- **文件:** `frontend/src/app/settings/page.tsx`
- **改动 1:** 把"个人信息"卡和"安全设置"卡内部的表单与提交逻辑**替换为**引用 `<ProfileFormSection />` 和 `<PasswordFormSection showAlert={true} />`。
- **改动 2:** profile 拉取失败时显示错误提示 + 重试按钮(回应 P1-5),不再用 `loading || !profile` 假装 loading。
- **改动 3:** ProfileFormSection 的 `onSuccess` 回调里更新本地 `profile` snapshot(保证账户概览侧边卡的 display_name/email 在保存后同步)。
- **目的:** 保证 chat_first 弹层与 standard `/settings` 页的密码/个人信息编辑**核心行为**走同一份代码,避免双份维护。
- **与用户口径对齐的可见 UX 变化(2026-05-24 brainstorming 期间 AskUserQuestion 确认):**
  1. 个人信息卡右上角的「未保存修改 / 已同步」Badge **消失**(原 `settings/page.tsx:193,197` 的 `profileDirty` 状态搬到子组件内部,父级拿不到)
  2. 安全设置卡右上角的密码状态 Badge **消失**,状态信息改到表单内 footer(原 `settings/page.tsx:287,290`)
  3. 安全卡里"当前状态 / 最小长度 / 提交前检查"3 张装饰性 grid 卡片 **删除**(原 `settings/page.tsx:345-360`,与新表单内的状态 Badge 冗余)
  4. 侧边「账户概览」卡从「跟随输入实时变化」改为「显示已保存的 profile 值」(原 `settings/page.tsx:389,409` 的 `displayName || profile?.display_name || ...` 简化为 `profile?.display_name`;输入中不预览,保存后通过 `setProfile` 同步显示)
- **保留不变的:** PageSectionCard 外壳、底部 3 张静态信息卡(部门 / 创建时间 / 当前展示身份)、"账户概览"卡其它字段(role、email 显示、部门、创建时间)、底部两个 Alert(使用建议 / 账户功能)、Header 与 Main 布局、Skeleton 加载占位。

#### F. `AuthContext` 扩展 — 新增 `updateUserProfile(expectedUserId, patch)` 与 `refreshMe()`(均带身份 guard)

- **文件:** `frontend/src/lib/auth-context.tsx`
- **改动:**
  - 加 `authEpochRef = useRef(0)`;`login` 和 `logout` 都执行 `authEpochRef.current += 1`(身份递增计数,防 stale 请求穿越身份切换)
  - `AuthContextType` 接口加两个方法:
    ```ts
    /** Synchronously patch the current user with locally-known fields. Caller
     *  MUST pass expectedUserId (from PATCH /auth/me response). Patch is
     *  dropped if user has logged out or switched accounts. */
    updateUserProfile: (
      expectedUserId: string,
      patch: Partial<Pick<AuthUser, "display_name">>,
    ) => void;
    /** Best-effort: re-fetch /auth/me and update context. Swallows errors. */
    refreshMe: () => Promise<void>;
    ```
  - `AuthProvider` 内部用 `useCallback` 实现两者,**两者都必须带身份 guard**:
    - `updateUserProfile(expectedUserId, patch)`:
      ```ts
      setUser((prev) =>
        prev && prev.user_id === expectedUserId
          ? { ...prev, ...patch }
          : prev,
      );
      ```
      纯本地,瞬时完成。**guard**:prev null(已 logout)或 user_id 不一致(已切号)→ drop patch。回应 v6 P1-1。
    - `refreshMe()`:重拉 `GET /auth/me`。**三层 guard**:
      ```ts
      const startedAtEpoch = authEpochRef.current;
      const res = await fetch(...);
      if (!res.ok) return;
      if (authEpochRef.current !== startedAtEpoch) return; // ① fast-path bail
      const json = await res.json();
      const data = json?.data ?? json;
      if (!data?.user_id || !data?.username || !data?.role) return;
      setUser((prev) => {
        if (authEpochRef.current !== startedAtEpoch) return prev; // ② updater 内 epoch check
        if (!prev) return prev;                                    // ③ updater 内 null check
        if (prev.user_id !== data.user_id) return prev;            // ④ updater 内 user_id check(切号护栏)
        return normalizeAuthUser(data);
      });
      ```
      失败则保留现有 user 不动(不引入额外登出风险)。回应 v4 P1-1 + v5 P1-1。
  - `AuthContext.Provider value` 加 `updateUserProfile` 与 `refreshMe`
- **目的:**
  - `updateUserProfile`:让 ProfileFormSection 在 updateMe 成功后,用 server response 立即本地 patch user.display_name,顶栏/sidebar **同步** 看到新名(零网络往返 = 真正的「立即同步」)。`expectedUserId` guard 防 PATCH /auth/me 慢返回 + 切号期间,A 的 patch 写到 B 用户 context 上
  - `refreshMe`:后台校准(用户其它字段在别处可能也变了,或本地 patch 漏了字段),fire-and-forget;guard 防 GET /auth/me 慢返回 + 切号/logout 期间复活旧用户
- **AuthUser 类型不动:** 仍是 `{user_id, username, display_name, role, access_profile}`,无 email 字段。`updateUserProfile` 的 patch 类型限制为 `Pick<AuthUser, "display_name">`(本次只需 patch display_name;PATCH /auth/me response 也只提供 display_name 给前端用于 patch — email 留给各使用方的 local profile snapshot)。
- **同源验证:** `updateUserProfile` 接收的 `expectedUserId` 必须来自该次 `updateMe()` 调用返回的 `result.user_id`(不是 `useAuth().user.user_id`),保证它代表「这次请求是针对哪个用户发出的」,而不是「触发更新时谁是当前用户」。

### 5.3 后端

**零代码改动。** 仅 verify(已在调研中确认):

- `POST /auth/change-password`(`backend/app/api/v1/auth.py:137-150`)用 `Depends(get_current_user)`,不区分 access_profile ✓
- `PATCH /auth/me`(`backend/app/api/v1/auth.py:105-134`)用 `Depends(get_current_user)`,不区分 access_profile ✓
- 响应包装:统一走 `app.schemas.common.ok(data) → {"success": True, "data": ..., "error": None}`(`backend/app/schemas/common.py:6`)— Plan 的测试断言要按此结构解析

### 5.4 测试

#### 后端集成测试(新增)

- **文件:** `backend/tests/integration/test_chat_first_self_service.py`(目录已存在)
- **导入模式(与现有 integration test 一致):**
  - 文件头部加 `sys.path.insert(0, str(Path(__file__).resolve().parents[2]))`(参见 `backend/tests/integration/test_nl_authored_skill_publish.py:9`)
  - 用 `from app.core.database import get_conn, init_db`(**不是** `get_db_connection`)
  - 用 `from app.services.auth_service import create_user, create_jwt`(**不是** `create_access_token`)
  - 响应解析按 `r.json()["data"]`(已用 `ok()` 包装,见 §5.3)
- **运行命令(从 repo root):**
  ```
  PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v
  ```
- **测试用例:**
  1. `test_chat_first_user_can_change_own_password`:创建 access_profile=chat_first 用户 → 用其 JWT 调 `/auth/change-password` → 200 → 旧密码再登失败 → 新密码再登成功
  2. `test_change_password_rejects_wrong_old`:旧密码错 → 400「incorrect current password」
  3. `test_chat_first_user_can_update_own_profile`:chat_first 用户 PATCH `/auth/me` 改 display_name/email → 200 → GET `/auth/me` 字段已更新
  4. `test_update_profile_email_unique_violation`:已被他人占用的 email → 409

#### 前端

- **不新增 Playwright e2e**:项目 `package.json:14` 有 `test:e2e: playwright test`,但本次功能范围小,先靠人工 QA 覆盖。如果担心 `/settings` 回归,后续可补一条 Playwright smoke(out of scope of this PR)。
- **TypeScript / build gate:** 实施完成后必跑 `cd frontend && npm run build`(完整产线构建)— 不可仅用 `tsc --noEmit | grep | head` 作通过判定。
- **人工 QA 检查表**(在 PR 描述里列):
  - chat_first 用户登录后在 `/chat` 顶栏看到「账户设置」
  - 点击后弹层正常打开,两个 Tab 可切换
  - 修改密码成功后 toast,弹层保持打开,可继续操作
  - 修改 display_name 成功后 toast,**chat 顶栏的用户名按钮立即同步刷新**(由 `updateUserProfile` 本地 patch 保证;`refreshMe` 是后台 best-effort 校准)
  - 旧密码错时显示错误提示
  - **profile 拉取失败时,弹层显示错误信息 + 重试按钮,而非永久 spinner**
  - standard 用户的 `/settings` 页面核心交互(改密码、改个人信息)正常,**承认 §5.2.E 列明的 4 处可见 UX 变化**
  - standard 用户改 display_name 后 sidebar 用户名同步刷新(由 `updateUserProfile` 本地 patch 保证;同时也是 chat_first 和 standard 共享同款 ProfileFormSection 的副产品)

## 6. 数据流

### 6.1 密码修改路径(chat_first 用户)

```
ChatShellHeader.DropdownMenuItem onSelect
  → setTimeout(() => setAccountDialogOpen(true), 0)  ◄ defer 1 tick(Radix workaround)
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
| settings 页面 4 处可见 UX 变化(§5.2.E) | 中 | 与用户在 brainstorming AskUserQuestion 中口径对齐;PR 描述列出每一处变化以便审阅 |
| `refreshMe()` 失败如何降级? | **无影响** | 顶栏/sidebar 的「立即同步」靠 `updateUserProfile`(本地,无网络),已在 ProfileFormSection.handleSubmit 步骤 2 完成。`refreshMe` 只是后台校准,失败不影响 user 体验(用户只是没拿到 backend 后续可能变更的其它字段;下次自然刷新会校准) |
| profile 拉取失败永久 spinner | 高(原 plan 缺) | AccountDialog / settings 均加 `loadError` 状态 + 重试按钮(回应 P1-5);失败时不再显示 spinner |
| 弹层在 `/chat` 内打开会被 auth-context 弹回吗? | 无 | 弹层是组件级 state,不动 URL,不触发 pathname 监听 ✓ |
| chat_first 用户能否调 `PATCH /auth/me`? | 无 | 后端不区分 access_profile,已验证 ✓(回应 P1-1 后端测试锁契约) |
| Admin 是否可能为 chat_first? | 无 | `(admin)/users/page.tsx` 强制 admin 必须 standard;chat_first 菜单不需要「平台配置」项 ✓ |
| 清空 email/display_name | 设计已知限制 | 沿用现有 `\|\| undefined` + `if x is not None` 模式,**不支持清空**(§2 非目标)。PR 描述与验收均显式声明 |
| 改完密码后 JWT 仍有效? | 低 | 与 `/settings` 现有行为一致;若未来需要"改密强制重登",作为独立 ticket |
| 用户菜单视觉风格是否与 sidebar 一致? | 低 | ChatShellHeader 已用同一套 DropdownMenu primitives,新增 item 风格自然一致 |

## 8. 复杂度估算

| 类目 | 文件 | 估算行数 |
|---|---|---|
| 新增 `AccountDialog.tsx`(含 loadError) | 1 | ~110 |
| 新增 `ProfileFormSection.tsx` | 1 | ~120(从 settings 平移 + 加 refreshMe 调用) |
| 新增 `PasswordFormSection.tsx` | 1 | ~120(从 settings 平移) |
| 修改 `ChatShellHeader.tsx` | 1 | +~15 |
| 修改 `auth-context.tsx`(加 updateUserProfile + refreshMe) | 1 | +~30 |
| 重构 `settings/page.tsx`(含 loadError + 4 处 UX 变化) | 1 | -~200, +~50 |
| 新增后端测试 | 1 | ~180 |
| **合计** | **7 个文件** | **~420 净增** |

## 9. 实施顺序

1. **后端集成测试**(先,锁契约 + 验证 §5.3 后端零改动假设)
2. **`AuthContext.updateUserProfile() + refreshMe()`**(必须先于 ProfileFormSection,因为子组件 useAuth() 两者都用)
3. **`<PasswordFormSection />`**(无外部依赖)
4. **`<ProfileFormSection />`**(依赖 Step 2 的 updateUserProfile + refreshMe)
5. **`<AccountDialog />`**(组合两个子组件 + getMe + loadError)
6. **`ChatShellHeader.tsx`**(挂 Dialog,加菜单项)
7. **`settings/page.tsx`** 重构(替换为子组件引用 + 加 loadError + 删 dirty badge / 状态 badge / 3 grid 卡 / live preview)
8. **人工 QA 表 + 前端 `npm run build`**

## 10. 验收标准

**chat_first 用户:**
- [ ] 登录后在 `/chat` 顶栏点用户菜单可看到「账户设置」
- [ ] 「账户设置」弹层包含「个人信息」「安全」两个 Tab
- [ ] 可成功修改自己的密码,新密码可登录,旧密码不可登录
- [ ] 可成功修改自己的 display_name 与 email
- [ ] **改 display_name 后,chat 顶栏用户名按钮立即同步刷新**(由 `updateUserProfile` 本地 patch 保证 — 与网络无关;后台 `refreshMe` 校准是 best-effort)
- [ ] profile 拉取失败时显示错误 + 重试按钮,**不会永久 spinner**

**standard 用户:**
- [ ] `/settings` 页面核心交互(改密码、改个人信息)正常
- [ ] 改 display_name 后 sidebar 用户名立即同步刷新(由 `updateUserProfile` 本地 patch 保证;`refreshMe` 是后台 best-effort 校准)
- [ ] profile 拉取失败时显示错误 + 重试,不永久 Skeleton
- [ ] **承认 4 处可见 UX 变化**(§5.2.E)— 与用户口径对齐(brainstorming 期 AskUserQuestion 选项 1),不视作回归
- [ ] Sidebar 用户菜单不受影响

**契约/限制:**
- [ ] 后端集成测试 4 个用例全部通过(`PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v`)
- [ ] `cd frontend && npm run build` 通过
- [ ] **不支持清空** email / display_name(pre-existing 限制,PR 描述明确声明)
- [ ] chat_first 路由守卫仍生效(手动访问 `/settings` 被弹回 `/chat`)
