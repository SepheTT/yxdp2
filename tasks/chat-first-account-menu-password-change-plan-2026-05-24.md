# chat_first 用户账户菜单 + 自助修改密码 — Implementation Plan (v2.7)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Spec:** `tasks/chat-first-account-menu-password-change-2026-05-24.md`(v2.7,八轮 review 后修订)

**Goal:** 给 access_profile=chat_first 的用户在 `/chat` 顶栏增加账户菜单与对话框,使其可以自助修改登录密码、display_name 与 email,不离开 `/chat` 路由。

**Architecture:** 后端零改动(API 已存在且 access_profile-agnostic)。前端抽出共享子组件 `<PasswordFormSection />` 与 `<ProfileFormSection />`,被 standard 用户的 `/settings` 页和 chat_first 用户的新 `<AccountDialog />` 共用,避免双份维护。`AccountDialog` 用 shadcn `<Dialog />` + `<Tabs />`,挂载在 `ChatShellHeader` 内、通过本地 state 控制开关 — 不触发路由变化,绕开 `auth-context` 的 chat_first 重定向。本次同时给 `AuthContext` 加 `updateUserProfile(expectedUserId, patch)`(本地同步 patch + expectedUserId guard,「立即同步」硬保证)+ `refreshMe()`(后台 best-effort 校准,带 epoch + user_id 多层 guard 防止 logout/切号竞态写回旧用户),顺手修复 standard 用户 `/settings` 改完 display_name 后 sidebar 不同步的 pre-existing 问题。父级 (AccountDialog / settings) 的 `setProfile` 也同步 guard,避免本地 profile snapshot 被 stale 响应污染。

**Tech Stack:** Next.js 14 (App Router) + React 18 + TypeScript + shadcn/ui + sonner toast(前端);FastAPI + bcrypt + Python `unittest`(后端)。

**Plan v2 修订摘要(回应 v1 review,P1/P2):**
- Task 1 后端测试骨架修正:用 `get_conn` / `create_jwt` / `sys.path.insert(...)` / `r.json()["data"]`(v1 P1-1)
- 新增 **Task 2:AuthContext 加 refreshMe()**,ProfileFormSection 内部 `useAuth().refreshMe()` 同步顶栏(v1 P1-4 — 后续 v3 改为 `updateUserProfile` 提供同步保证,refreshMe 退化为校准)
- Task 5 AccountDialog & Task 7 settings 重构:都加 `loadError` 状态 + 重试按钮,失败不再永久 spinner(v1 P1-5)
- Task 7 settings 重构:承认 4 处可见 UX 变化(dirty badge / 密码状态 badge / 3 grid 卡 / 侧边 live preview),不再宣称「无可察觉差异」;不反向暴露 dirty/status 回调(v1 P1-3)
- Task 8 验证:`npm run build` 作为前端 gate,不再仅靠 `tsc --noEmit \| grep \| head`(v1 P2-2)
- Task 8 QA:删去「无 e2e 框架」错误说法,改为「项目有 Playwright,本次范围小先手测」(v1 P2-1)
- §10 验收 + Spec §2:明确「不支持清空 email/display_name」为 pre-existing 限制(v1 P2-3)

**Plan v2.1 修订摘要(回应 v2 review):**
- **Task 4 ProfileFormSection 保存路径:`onSuccess` 同步执行 + `void refreshMe()` 非阻塞**(v2 P1-1 — 关键交付风险:避免慢网络拖住按钮 saving 状态)
- Task 7 目的:从「视觉与行为不应有可察觉差异」改为「核心交互能力保留 + 允许 4 处差异,与用户口径对齐」(v2 P2-1 — 删 v1 残留)
- Step 7.5 import 清单:`Button` 从「常见要清」移到「**确保还在用(切勿误删)**」(v2 P2-2)
- Task 1 reference points:`create_user` kwargs 修正,删 `department`(真实签名:`username, password, role, access_profile, display_name, email, user_id`)(v2 P2-3)
- Step 7.6 / Step 8.3 失败态 QA 前置:精确到「已 hydrated + DevTools Block /auth/me」,避免 AuthGuard cold-start 把用户踢回 /login(v2 P2-4)
- 措辞软化:「sign off」→「aligned with user during brainstorming」

**Plan v2.2 修订摘要(回应 v3 review):**
- **Task 2 + Task 4:`AuthContext` 加 `updateUserProfile(patch)`(同步本地 patch),ProfileFormSection 保存成功后 ① toast → ② updateUserProfile(本地立即同步)→ ③ onSuccess → ④ `void refreshMe()` 后台校准**。验收「顶栏立即同步」从依赖网络改为依赖本地 setUser,refreshMe 仍是 best-effort(v3 P1-1)
- Step 7.6 / Step 8.3 失败态 QA 顺序修正:必须先 navigate away + return(触发 useEffect 重跑 loadProfile),错误分支出现后才点重试按钮,不能在 success 态点不存在的重试按钮(v3 P2-2)
- 全文档 v2 标注 → v2.1 已统一,本轮 v2.1 → v2.2(v3 P2-3)

**Plan v2.3 修订摘要(回应 v4 review):**
- **Task 2 加 `authEpochRef` 双重 guard**:login/logout 时递增 epoch;refreshMe 启动时记 epoch,setUser 前检查 epoch 仍一致 + `setUser((prev) => prev ? ... : prev)` 兜底。防 refreshMe 过期响应在 logout/切号后写回旧用户(v4 P1-1)
- **Step 6.3 DropdownMenu 加 `setTimeout(..., 0)` defer**:沿用 `my-skills/page.tsx:796` 仓库现有 Radix workaround,防 scroll-lock 竞态留下 `body { pointer-events: none }` 残留(v4 P1-2)
- 全文档 refreshMe 旧口径残留统一改:**显式提 `updateUserProfile` 保证「立即同步」**,refreshMe 是后台校准(PR body、Architecture、Step 8.2 QA、Self-Review)(v4 P2-1)
- Spec §2 非目标的「清空」条目:标题反向(「不支持清空」),归因改为前端 `|| undefined` 省略空字符串(后端实际接受空字符串但 UI 不发);PR body 同步(v4 P2-2)
- Task 2 Step 编号扩展到 2.1-2.7(原 2.2 拆成 2.2/2.3/2.4 给 epoch 实现腾位置)

**Plan v2.4 修订摘要(回应 v5 review):**
- **Task 2 Step 2.4 refreshMe 升级为三层 guard**:仅在 `await res.json()` 之前检查 epoch 不够,因为 json() resolve 期间可能横跨完整的 logout + login(或 logout + login B)。把 **epoch check + user_id check** 移到 `setUser((prev) => {...})` updater 函数体内 — updater 在 React commit 时才跑,能拿到最新 React state。**user_id check 是切号竞态的真正护栏**(v5 P1-1)
- **Step 2.6 手测换成确定性脚本**:用 DevTools Console monkey-patch `Response.prototype.json` 让 /auth/me 的 json() 延迟 6 秒。提供 2 个测试场景:① logout 期间 json() 延迟 ② **切号期间 json() 延迟**(用户 A 保存 → refreshMe 飞 → 立即 logout + login B → A 的 json() 延迟到达 B 已登录后)
- 残留旧口径清理:Plan AccountDialog 说明、standard QA、chat_first QA、PR body 全部统一为「`updateUserProfile` 提供立即同步,refreshMe 是后台校准」,不再说「refreshMe 已生效 / 顺带修」(v5 P2-1)
- Spec §4 架构图 + §6.1 数据流:`setAccountDialogOpen(true)` / `onClick` 表达更新为 `onSelect → setTimeout(() => setAccountDialogOpen(true), 0)`,与 §5.2.D 详细设计 + Plan Step 6.3 一致(v5 P2-2)

**Plan v2.5 修订摘要(回应 v6 review):**
- **Task 2 Step 2.1 接口 + Step 2.4 实现 + Task 4 Step 4.1 调用:`updateUserProfile` 加 expectedUserId guard**。签名变为 `updateUserProfile(expectedUserId, patch)`,实现 `setUser((prev) => prev && prev.user_id === expectedUserId ? {...prev, ...patch} : prev)`。ProfileFormSection.handleSubmit 用 `result.user_id` 调用。防 PATCH /auth/me 慢返回 + 切号期间,A 的 patch 写到 B 用户 context 上(v6 P1-1)
- **Task 4 ProfileFormSection.onSuccess 类型补 `user_id`**:`onSuccess?: (result: { user_id: string; display_name: string \| null; email: string \| null }) => void`(防 parent 缓存 user-keyed state 时也能 guard)
- **Step 2.6 新增测试 3**:monkey-patch `window.fetch` 让 **PATCH /auth/me**(不是 GET)延迟 6 秒;A 保存 → 立即 logout + login B → A 的 PATCH resolve 后 handleSubmit 跑 `updateUserProfile(A.user_id, {...})`,B 的 context 应**不受影响**(v6 P1-1 验证)
- Spec §5.2.F 同步写完整 guard 代码 + inline 注释,实施者只看 Spec 也能写对实现(v6 P2-1)
- Plan PR body Summary 描述精确到「`authEpochRef` + epoch 再次检查 + `prev.user_id === data.user_id` updater 内 user_id 检查」+ `updateUserProfile(result.user_id, ...)` 的 expectedUserId guard(v6 P2-2)

**Plan v2.6 修订摘要(回应 v7 review):**
- **Task 5 AccountDialog + Task 7 settings 的父级 `setProfile` 加 expectedUserId guard**(v7 P1-1):`setProfile((prev) => prev && prev.user_id === result.user_id ? {...prev, ...} : prev)`。原方案只在 AuthContext 加 guard,父级本地 snapshot 仍可能被 stale onSuccess 污染。两处现在与 AuthContext guard 一致
- **Step 2.6 测试 3 拆分**(v7 P1-2):因 `client-layout.tsx:26-56` 是双 AuthProvider 分支,logout/login 会 unmount 旧 provider,**测试 3b(完整路径)无法区分有 guard / 无 guard**(假阳性)。新增 **测试 3a — 同 provider deterministic harness**:开发期临时暴露 `window.__authForTest = { updateUserProfile, refreshMe }`,在同一个挂载的 AuthProvider 内直接调 `updateUserProfile("not-current-user-id", {...})`,验证 patch 被丢弃。测试完毕 git revert 暴露代码
- §5.1.B props:`onSuccess` 类型补 `user_id: string` + 注释明确「父级 MUST 用 result.user_id guard setProfile」(v7 P2-1)
- 残留 `updateUserProfile(patch)` 旧签名清理(v7 P2-2):Spec §2 目标 / Plan Architecture / Plan Task 2 目的 / Plan AccountDialog 说明 / Plan PR body Summary 全部更新为 `updateUserProfile(expectedUserId, patch)` 或 `updateUserProfile(result.user_id, ...)` 的实际调用形式

**Plan v2.7 修订摘要(回应 v8 review):**
- **Step 2.6 测试 3a localStorage key 错误修正**(v8 P1):原文档 `localStorage.getItem("auth.user_id")` + `JSON.parse(...)` 完全错 — 真实 key 是 `user_id`(`api.ts:1730`),值是普通字符串非 JSON。修正:harness 暴露多带 `user` 字段(`{ user, updateUserProfile, refreshMe }`),Console 用 `window.__authForTest.user?.user_id` 拿当前 React state,不依赖 localStorage。原方案会让正确实现在「同账户 patch 应生效」场景误判失败,反而误报 guard 有 bug
- **Step 2.6 还原 + Step 2.7 commit gate**(v8 P2):还原段从「git revert」改为「手动删 harness 块 + `rg \"__authForTest\" frontend/src/lib/auth-context.tsx` 期望无输出」;Step 2.7 commit 前必跑相同 rg gate(harness 是测试 hack,不应进 git 历史)

---

## File Structure

**新增文件:**
- `frontend/src/components/account/PasswordFormSection.tsx` — 密码修改表单(自包含 state + submit)
- `frontend/src/components/account/ProfileFormSection.tsx` — 个人信息编辑表单(controlled props + 内部调 useAuth().updateUserProfile + void refreshMe)
- `frontend/src/components/account/AccountDialog.tsx` — Dialog + Tabs 容器,负责拉 getMe + loadError 态
- `backend/tests/integration/test_chat_first_self_service.py` — chat_first 用户自助 API 集成测试

**修改文件:**
- `frontend/src/lib/auth-context.tsx` — `AuthContextType` 加 `updateUserProfile` + `refreshMe`,`AuthProvider` 加 `authEpochRef`(login/logout 递增,refreshMe 检查 epoch),实现并挂到 context value
- `frontend/src/components/chat/ChatShellHeader.tsx` — chat_first 分支加菜单项 + 挂 Dialog
- `frontend/src/app/settings/page.tsx` — 用 ProfileFormSection / PasswordFormSection 替换内联表单逻辑 + 加 loadError 态 + 承认 4 处 UX 变化

---

## Task 1: 后端集成测试 — chat_first 用户自助 API

**目的:** 在动前端之前用测试锁定后端契约,确保 chat_first 用户的密码与个人信息 API 行为符合预期。这些 API 已实现,测试应当全过;如果不过说明 spec 假设错了,要回去重新设计。

**Files:**
- Create: `backend/tests/integration/test_chat_first_self_service.py`

**Verified reference points(v2.2):**
- DB helper:`from app.core.database import get_conn, init_db`(`backend/app/core/database.py:84` — `@contextmanager` 函数)
- JWT helper:`from app.services.auth_service import create_jwt`(签名:`create_jwt(user_id, role, display_name)`,见 `backend/app/services/auth_service.py:45`)
- 用户创建:`from app.services.auth_service import create_user`(`backend/app/services/auth_service.py:141`,真实 kwargs:`username, password, role, access_profile, display_name, email, user_id` — **没有 `department`**)
- 响应包装:`ok(data) → {"success": True, "data": ..., "error": None}`(`backend/app/schemas/common.py:6`)— 测试用 `r.json()["data"]` 解析
- sys.path 模式:现有 8 个 integration test 均在头部 `sys.path.insert(0, str(Path(__file__).resolve().parents[2]))`(`test_nl_authored_skill_publish.py:9` 等),本 plan 沿用
- 运行命令(repo root,`module:`-style):`PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v`(`CLAUDE.md` 既定命令)

- [ ] **Step 1.1: 创建测试文件**

Create `backend/tests/integration/test_chat_first_self_service.py`:

```python
"""Chat_first user self-service: change password + update profile.

These tests verify that the existing /auth/change-password and /auth/me PATCH
endpoints work for users with access_profile='chat_first', and reject the
expected error cases. The backend has no access_profile check on these
endpoints; these tests lock that contract in.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

# Match the sys.path pattern used by all existing integration tests
# (e.g. test_nl_authored_skill_publish.py:9). parents[2] resolves to backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_conn, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.auth_service import create_jwt, create_user  # noqa: E402


class ChatFirstSelfServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        # Ensure JWT secret is present for create_jwt; existing tests rely on
        # a value being set (config loads from .env or env vars).
        get_settings.cache_clear()
        init_db()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def setUp(self) -> None:
        # Create a fresh chat_first user per test to avoid cross-test bleed.
        self.username = f"cf_user_{os.urandom(4).hex()}"
        self.old_password = "OldPwd!234"
        with get_conn() as conn:
            self.user_id = create_user(
                conn,
                username=self.username,
                password=self.old_password,
                role="member",
                access_profile="chat_first",
                display_name="ChatFirst Tester",
                email=f"{self.username}@example.com",
            )
        self.token = create_jwt(
            user_id=self.user_id,
            role="member",
            display_name="ChatFirst Tester",
        )
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def _envelope(self, response) -> dict:
        """Unwrap the standard `{"success": True, "data": ...}` envelope."""
        body = response.json()
        self.assertTrue(body.get("success"), msg=f"non-success body: {body}")
        return body["data"]

    def test_chat_first_user_can_change_own_password(self) -> None:
        new_password = "NewPwd!5678"
        # 1) Change password succeeds.
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": self.old_password, "new_password": new_password},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)

        # 2) Logging in with the OLD password fails (400 invalid credentials).
        r2 = self.client.post(
            "/api/v1/auth/login",
            json={"username": self.username, "password": self.old_password},
        )
        self.assertIn(r2.status_code, (400, 401), r2.text)

        # 3) Logging in with the NEW password succeeds.
        r3 = self.client.post(
            "/api/v1/auth/login",
            json={"username": self.username, "password": new_password},
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        data = self._envelope(r3)
        self.assertEqual(data["username"], self.username)
        self.assertEqual(data["access_profile"], "chat_first")

    def test_change_password_rejects_wrong_old(self) -> None:
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": "wrong-old", "new_password": "NewPwd!5678"},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("incorrect current password", r.text)

    def test_chat_first_user_can_update_own_profile(self) -> None:
        new_email = f"updated_{self.username}@example.com"
        r = self.client.patch(
            "/api/v1/auth/me",
            json={"display_name": "Updated Name", "email": new_email},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = self._envelope(r)
        self.assertEqual(data["display_name"], "Updated Name")
        self.assertEqual(data["email"], new_email)

        # Read-back via /auth/me reflects the change.
        r2 = self.client.get("/api/v1/auth/me", headers=self.headers)
        self.assertEqual(r2.status_code, 200, r2.text)
        me = self._envelope(r2)
        self.assertEqual(me["display_name"], "Updated Name")
        self.assertEqual(me["email"], new_email)

    def test_update_profile_email_unique_violation(self) -> None:
        # Create a second user with a known email.
        other_username = f"other_{os.urandom(4).hex()}"
        other_email = f"taken_{other_username}@example.com"
        with get_conn() as conn:
            create_user(
                conn,
                username=other_username,
                password="anything-1",
                role="member",
                access_profile="standard",
                email=other_email,
            )

        # chat_first user tries to take that email.
        r = self.client.patch(
            "/api/v1/auth/me",
            json={"email": other_email},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 1.2: 跑测试,验证 4 个用例全过**

Run(from repo root):
```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v
```

Expected: `Ran 4 tests in X.Xs — OK`

**若任何测试失败:**
- `create_user` 实际 signature 不一致:打开 `backend/app/services/auth_service.py:141` 核对 kwargs 顺序与必填项
- `create_jwt` 抛 `JWT_SECRET is not configured`:确保 `.env` 里有 `JWT_SECRET`,或 setUpClass 里设环境变量
- API 路径不是 `/api/v1/auth/...`:在 `backend/app/main.py` 找 `app.include_router` 处确认 prefix
- 响应不是 `{"success": True, "data": ...}`:打开 `backend/app/api/v1/auth.py` 看具体 endpoint 是否真用 `ok()` 包,否则按实际结构调整 `_envelope` helper
- DB 连接失败:确认 `docker-compose up -d` 已起 postgres,或 `.env` 的 `PG_DSN` 正确
- 修正后再跑直到 OK

- [ ] **Step 1.3: Commit**

```bash
git add backend/tests/integration/test_chat_first_self_service.py
git commit -m "test: lock backend contract for chat_first self-service (password + profile)"
```

---

## Task 2: AuthContext 加 `updateUserProfile()` 与 `refreshMe()`

**目的:** 给 `useAuth()` 加两个方法,让 display_name 改动能同步顶栏/sidebar:
- `updateUserProfile(expectedUserId, patch)`:**同步**本地 setUser patch + expectedUserId guard(瞬时完成,「立即同步」硬保证,但 stale 写入会被丢弃)
- `refreshMe()`:**异步** best-effort 重拉 /auth/me 校准(失败 no-op)

本任务必须先于 ProfileFormSection(因为该子组件 useAuth() 两者都用)。同时顺手修复 standard 用户改 display_name 后 sidebar 不同步的 pre-existing 问题。

**Files:**
- Modify: `frontend/src/lib/auth-context.tsx`

**Verified reference points:**
- 当前接口:`AuthContextType` 在 `auth-context.tsx:34-39`,只有 `user / loading / login / logout`
- `AuthUser` 类型在 `auth-context.tsx:26-32`,字段:`user_id, username, display_name, role, access_profile`
- `AuthProvider` 内部 useEffect 已经会 `fetch(API_BASE + "/auth/me")` 并 `setUser(normalizeAuthUser(data))`(`auth-context.tsx:82-129`)— `refreshMe` 就是把这套逻辑抽出来手动可触发
- `normalizeAuthUser(data)`(`auth-context.tsx:63-75`)只取 `user_id, username, display_name, role, access_profile` 5 个字段写回 AuthUser

- [ ] **Step 2.1: 扩展 `AuthContextType` 接口**

Edit `frontend/src/lib/auth-context.tsx`:

`old_string`:
```tsx
interface AuthContextType {
  user: AuthUser | null;
  loading: boolean;
  login: (token: string, user: AuthUser) => void;
  logout: () => void;
}
```

`new_string`:
```tsx
interface AuthContextType {
  user: AuthUser | null;
  loading: boolean;
  login: (token: string, user: AuthUser) => void;
  logout: () => void;
  /**
   * Synchronously patch the current user with locally-known fields. Use this
   * right after a PATCH /auth/me succeeds, so header/sidebar reflect the new
   * display_name immediately without waiting on a /auth/me round-trip.
   *
   * IMPORTANT: caller MUST pass `expectedUserId` (the user_id from the PATCH
   * /auth/me response). The patch is dropped if context.user is null or its
   * user_id no longer matches. This protects against a slow PATCH: if the
   * user logs out and switches to account B before A's PATCH returns, the
   * late-arriving patch will be discarded instead of being applied to B.
   */
  updateUserProfile: (
    expectedUserId: string,
    patch: Partial<Pick<AuthUser, "display_name">>,
  ) => void;
  /**
   * Best-effort: re-fetch /auth/me and replace context.user. Used as a
   * calibration after updateUserProfile. Silently no-ops on failure
   * (keeps existing user; the next natural refresh will retry).
   */
  refreshMe: () => Promise<void>;
}
```

- [ ] **Step 2.2: 加 `authEpochRef` 并在 login/logout 递增**

Edit `frontend/src/lib/auth-context.tsx`:

`old_string`:
```tsx
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
```

`new_string`:
```tsx
export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  // Identity epoch — incremented on every login/logout so that in-flight
  // /auth/me responses fired against a now-stale credential can be discarded
  // before they overwrite the current user. Prevents a "ghost user" coming
  // back after logout, and prevents account-A's response from overwriting
  // account-B's state after a quick re-login.
  const authEpochRef = useRef(0);
```

**说明:** 需要把 `useRef` 加到顶部的 React import(`auth-context.tsx:3-10`)。

- [ ] **Step 2.3: login/logout 时递增 epoch**

Edit `frontend/src/lib/auth-context.tsx`:

`old_string`:
```tsx
  const login = useCallback((token: string, u: AuthUser) => {
    clearReviewDocumentSourceMetaCache();
    setAuthToken(token);
    setUserId(u.user_id);
    setUser(normalizeAuthUser(u));
  }, []);

  const logout = useCallback(() => {
    clearReviewDocumentSourceMetaCache();
    setAuthToken("");
    setUserId("");
    setUser(null);
    router.replace("/login");
  }, [router]);
```

`new_string`:
```tsx
  const login = useCallback((token: string, u: AuthUser) => {
    authEpochRef.current += 1;
    clearReviewDocumentSourceMetaCache();
    setAuthToken(token);
    setUserId(u.user_id);
    setUser(normalizeAuthUser(u));
  }, []);

  const logout = useCallback(() => {
    authEpochRef.current += 1;
    clearReviewDocumentSourceMetaCache();
    setAuthToken("");
    setUserId("");
    setUser(null);
    router.replace("/login");
  }, [router]);
```

- [ ] **Step 2.4: 实现并挂载 `updateUserProfile` + `refreshMe`(带 epoch guard)**

Edit `frontend/src/lib/auth-context.tsx`:

`old_string`:
```tsx
  return (
    <AuthContext.Provider value={{ user, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}
```

`new_string`:
```tsx
  const updateUserProfile = useCallback(
    (expectedUserId: string, patch: Partial<Pick<AuthUser, "display_name">>) => {
      // Drop the patch if user has logged out (prev null) or switched to a
      // different account (prev.user_id !== expectedUserId). This catches the
      // race where a slow PATCH /auth/me returns long after the user has
      // moved on — without this guard, the late patch would land on the new
      // account and corrupt its displayed name.
      setUser((prev) =>
        prev && prev.user_id === expectedUserId ? { ...prev, ...patch } : prev,
      );
    },
    [],
  );

  const refreshMe = useCallback(async () => {
    // Snapshot the current identity epoch. If login/logout happens while
    // /auth/me is in flight, this guard discards the stale response instead
    // of clobbering the new user (or resurrecting the logged-out user).
    const startedAtEpoch = authEpochRef.current;
    const token = getAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    } else {
      const uid = getUserId();
      if (uid) headers["X-User-Id"] = uid;
    }
    try {
      const res = await fetch(`${API_BASE}/auth/me`, { headers });
      if (!res.ok) return;
      // Fast-path bail: if identity already rotated by the time headers
      // landed, skip the JSON parse entirely.
      if (authEpochRef.current !== startedAtEpoch) return;
      const json = await res.json();
      const data = json?.data ?? json;
      if (!data?.user_id || !data?.username || !data?.role) return;
      // CRITICAL: re-check inside the setUser updater. The window between
      // `await res.json()` resolving and this updater running can span an
      // entire logout+login cycle, so checks made before `await res.json()`
      // are insufficient. We re-verify epoch AND user_id against the
      // current React state to ensure we are still writing for the same
      // identity that started the request.
      setUser((prev) => {
        if (authEpochRef.current !== startedAtEpoch) return prev; // logged out / switched
        if (!prev) return prev;                                    // logged out (null)
        if (prev.user_id !== data.user_id) return prev;            // switched to another account
        return normalizeAuthUser(data);
      });
    } catch {
      // Silently keep the current user; the next natural refresh will retry.
    }
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, updateUserProfile, refreshMe }}>
      {children}
    </AuthContext.Provider>
  );
}
```

**说明(v6 修订):**
- `updateUserProfile(expectedUserId, patch)`:纯本地,瞬时完成。**带 expectedUserId guard**(回应 v6 P1-1 — PATCH /auth/me 慢返回 + 切号竞态):`setUser((prev) => prev && prev.user_id === expectedUserId ? {...prev, ...patch} : prev)` — 如果用户已 logout(prev null)或已切换到其它账户(prev.user_id 不一致),patch 直接丢弃,不污染新账户
- `refreshMe` **三层 guard**(回应 v5 P1-1 — `await res.json()` 也是异步 await 点,中间可能切号):
  - ① 快速短路:headers 拿到后立即 check `authEpochRef.current !== startedAtEpoch` → return,跳过 json parse
  - ② updater 内 epoch check:在 `setUser((prev) => ...)` 函数体内**再次** check epoch — 这是关键,因为 `await res.json()` resolve 那一刻到 updater 实际 commit 的窗口可以横跨完整的 logout + login
  - ③ updater 内 user_id check:即使 epoch 由于 React batching 等原因还没跳,如果 `prev.user_id !== data.user_id`,也拒写。**这层是切号竞态的真正护栏**
- `refreshMe` 沿用现有 `auth-context.tsx:82-129` 同款的 token / X-User-Id 头部协商逻辑,与初次加载一致
- 两者都用 `useCallback` 防止每次 render 触发下游 useEffect 抖动

- [ ] **Step 2.5: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit
```

Expected: 退出码 0,无新增错误。如果有 pre-existing 错误,只关注 `auth-context.tsx` / 调用方相关的报错。

- [ ] **Step 2.6: 手测 — 三层 guard 在 `res.json()` 延迟窗口也不让 stale refreshMe 写回**

本步骤验证 v4 P1-1 + v5 P1-1 的修复。**v5 review 指出:Slow 3G 只能覆盖 headers 慢的情况,无法可靠覆盖「headers 已到、json() resolve 时切号」的窗口**。需要 monkey-patch `Response.prototype.json` 来确定性触发该窗口。

**前置:** Task 4 完成后才能跑(需要 ProfileFormSection 调 refreshMe)。Task 2 PR 之前先不阻塞,但 **Task 4 PR 之前必须验过**(回写到 Task 4 commit message)。

**确定性竞态脚本(在 DevTools Console 跑,从 user A 登录的工作台首页开始):**

```js
// Patch fetch so /auth/me responses delay their json() by 6 seconds.
// This forces the race window between headers landing (where outer epoch
// check happens) and json() resolving (where the setUser updater runs).
const _origFetch = window.fetch;
window.fetch = async (...args) => {
  const url = typeof args[0] === "string" ? args[0] : args[0]?.url ?? "";
  const res = await _origFetch(...args);
  if (!url.includes("/auth/me")) return res;
  // Wrap so .json() resolves 6s later, while res.ok / status return now.
  return new Proxy(res, {
    get(t, p) {
      if (p === "json") {
        return () => new Promise((resolve) => {
          setTimeout(() => t.clone().json().then(resolve), 6000);
        });
      }
      const v = t[p];
      return typeof v === "function" ? v.bind(t) : v;
    },
  });
};
console.log("[race-patch] /auth/me json() delayed 6s; ready to test");
```

**测试 1 — logout 期间 json() 延迟到达(P1-1 v4 子场景):**
1. Sidebar 点用户菜单 → 「个人设置」→ /settings 修改 display_name → 保存(`void refreshMe()` 飞出去,但 json() 被 patch 卡住)
2. 立刻 (≤6s 内) 点 Sidebar「退出登录」→ 跳 `/login`
3. 等 10s,让 patch 后的 /auth/me json() resolve
4. **预期:** `/login` 页面不闪 user A 信息,Console 无错误,Network tab 看到 /auth/me 响应到达但 React DevTools 看 AuthContext.user 仍是 null

**测试 2 — 切号期间 json() 延迟到达(P1-1 v5 核心窗口):**
1. user A 登录,点「个人设置」→ 保存 display_name → `void refreshMe()` 飞出(json() 卡 6s)
2. **3 秒内** 完成:logout → 用 user B 登录 → 落到工作台首页
3. 等 user B 登录后再过 3s,让 patch 后的 user A 的 /auth/me json() resolve
4. **预期:** React DevTools 看 AuthContext.user 仍是 user B(`user_id` / `display_name` 都是 B)
5. **失败信号:** 顶栏短暂闪 user A 的名字、或 React DevTools 看 user.user_id 变成 A 的 → guard 没生效

**还原:**
```js
window.fetch = _origFetch;
console.log("[race-patch] removed");
```

**测试 3 — PATCH /auth/me 慢返回 + 切号期间(v6 P1-1 — updateUserProfile expectedUserId guard 验证):**

⚠ **注意路由结构对本测试的影响(v7 P1-2):** `client-layout.tsx:26-56` 在 `/login` 和非 `/login` 路径下挂载**不同的 AuthProvider 子树**。logout 导航到 `/login` 时,旧 `AuthProvider` unmount;login B 回到工作台时是**新的 AuthProvider**。所以走 logout/login 的路径,即使 `updateUserProfile` 没有 guard,A 的 stale handleSubmit 也只会打到 unmounted closure 的 setUser,**不会**污染 B 的新 context — 这个测试本身**可能不能区分有 guard / 无 guard**(假阳性风险)。

故下面拆成 **测试 3a(同 provider deterministic harness,真正证明 guard 生效)** 与 **测试 3b(完整路径 sanity)**,两者都跑。

---

**测试 3a — 同 provider 内确定性 harness(真正证明 expectedUserId guard 生效):**

不走 logout/login 路径,在**同一个挂载的 AuthProvider** 内手动构造 stale call,确保 closure 与 React state 仍活跃。

**Step A:开发期临时暴露 harness(必须在 Step 2.7 commit 前删除,见 v8 P2 gate)。**

在 `auth-context.tsx` 的 `AuthProvider` 内、return JSX 之前加(临时,**严禁 commit**):

```tsx
// === DEV-ONLY TEST HARNESS — REMOVE BEFORE COMMIT (Plan Step 2.6) ===
if (process.env.NODE_ENV === "development" && typeof window !== "undefined") {
  (window as any).__authForTest = { user, updateUserProfile, refreshMe };
}
// === END DEV-ONLY TEST HARNESS ===
```

为什么暴露 `user` 而不依赖 `localStorage`:`localStorage` 里的 key 是 `user_id`(普通字符串,非 JSON,见 `frontend/src/lib/api.ts:1730`),且只存 user_id,**不能**提供完整 user 对象;而 harness 要拿当前 React state 里的 `user.user_id` 直接比对,所以从 `useAuth()` 闭包暴露最稳。

**Step B:打开 dev server,用 user A 登录,落到工作台首页(同一 AuthProvider)。**

**Step C:DevTools Console 跑两个场景:**

```js
// 1) 拿到当前用户 id(从 React 闭包,不从 localStorage 猜)
const A_ID = window.__authForTest.user?.user_id;
if (!A_ID) throw new Error("No current AuthContext user — login first.");
console.log("Current AuthContext user.user_id =", A_ID);
console.log("Current display_name =", window.__authForTest.user?.display_name);

// 2) 场景 1 — 同账户 patch 应生效(prev.user_id === expectedUserId)
window.__authForTest.updateUserProfile(A_ID, { display_name: "A-LOCAL-PATCHED" });
// 立即看 sidebar / 顶栏 user 名应变成 "A-LOCAL-PATCHED"
// React DevTools 看 AuthContext.user.display_name 同步

// 3) 场景 2 — 用一个不匹配的 user_id 模拟 stale write,patch 应被丢弃
window.__authForTest.updateUserProfile("definitely-not-current-user-id", { display_name: "SHOULD-NOT-APPEAR" });
// 立即看 sidebar / 顶栏 user 名 仍是 "A-LOCAL-PATCHED",不变成 "SHOULD-NOT-APPEAR"
// React DevTools 看 AuthContext.user.display_name 没变
```

**断言:**
- 步骤 2 后:`display_name === "A-LOCAL-PATCHED"`(guard 通过,patch 生效) ✓
- 步骤 3 后:`display_name === "A-LOCAL-PATCHED"`(guard 拦截,patch 丢弃) ✓ — 这就是 expectedUserId guard 生效的证据
- **失败信号:** 步骤 3 后 display_name 变成 `"SHOULD-NOT-APPEAR"` → guard 没生效,实现有 bug

**为什么 user_id mismatch 比 logout/login 更有说服力:** 它在同一个 provider 内打到 setUser updater,只靠 `prev.user_id === expectedUserId` 决定丢弃与否,直接测的是 guard 本身。不被 client-layout.tsx 的 AuthProvider unmount 路径干扰(v7 P1-2 指出的假阳性来源)。

---

**测试 3b — 完整路径 sanity(已知是假阳性风险,但仍跑作 smoke):**

`window.fetch` patch 同上(让 PATCH /auth/me 延迟 6s):

```js
const _origFetch2 = window.fetch;
window.fetch = async (...args) => {
  const url = typeof args[0] === "string" ? args[0] : args[0]?.url ?? "";
  const init = args[1] ?? {};
  if (url.includes("/auth/me") && init.method?.toUpperCase() === "PATCH") {
    await new Promise((r) => setTimeout(r, 6000));
  }
  return _origFetch2(...args);
};
```

1. user A 登录 → 改 display_name 为 `A-NEW` → 点保存
2. 按钮显示 saving;**3 秒内** Sidebar 退出登录 → 用 user B 登录 → 落到工作台首页
3. 等 PATCH 6s 延迟结束
4. **预期:** B 顶栏 / sidebar 用户名是 B 的 display_name,不是 `A-NEW`
5. **路径说明:** 即使没有 guard,因 `client-layout.tsx` 切换分支会 unmount 旧 AuthProvider,B 的新 context 几乎不可能被污染。**所以测试 3b 通过≠guard 生效;测试 3b 失败 = 路径上有别的问题(可能 ProfileFormSection unmount 拦截、可能 Provider 不重建等),需要进一步定位**

**还原:**
1. `window.fetch = _origFetch2;`(取消 PATCH 延迟 patch)
2. **手动**在 `auth-context.tsx` 删掉前面 Step A 加的 `// === DEV-ONLY TEST HARNESS ===` 块(不能依赖「跑完会自动消失」— 它仍在源文件里,会被 Step 2.7 的 `git add` 带进 commit)
3. 验证 harness 已删干净:
   ```bash
   rg "__authForTest" frontend/src/lib/auth-context.tsx
   ```
   **期望:** 无输出。**如果有输出**,说明没删干净,**Step 2.7 commit 之前必须修正**(v8 P2 gate)。

**追加 sanity 测试(无需 patch):**

4. **正常路径:** user A 登录 → 改 display_name → 保存 → 顶栏立即同步(由 `updateUserProfile` 保证,不依赖 refreshMe)→ 1-2s 后 refreshMe 也成功(网络快时,看不出区别,但 React DevTools 能确认 setUser 跑了)

如果 Task 2 PR 时间紧,允许先 commit Task 2,但 **Task 4 PR 描述必须显式声明本测试 1+2+3 全部通过**。

- [ ] **Step 2.7: Pre-commit gate + Commit**

**Gate(v8 P2):** 在 `git add` 之前,**必须** verify Step 2.6 测试 3a 的 dev-only harness 已删除:

```bash
rg "__authForTest" frontend/src/lib/auth-context.tsx
```

**期望:** 无输出。如果有输出,**先删干净再 commit**(harness 即便在 `process.env.NODE_ENV === "development"` 下也不应进 git 历史 — 它是测试 hack,非正式 API)。

通过 gate 后:

```bash
git diff frontend/src/lib/auth-context.tsx | grep -i "authForTest" && echo "STILL PRESENT — abort" || echo "clean"
git add frontend/src/lib/auth-context.tsx
git commit -m "feat(auth): add updateUserProfile + refreshMe with epoch guard"
```

---

## Task 3: 新建 `<PasswordFormSection />`

**目的:** 把密码修改的核心表单与提交逻辑独立成可复用组件。本任务不动 settings/page.tsx,只新增组件。

**Files:**
- Create: `frontend/src/components/account/PasswordFormSection.tsx`

**Reference patterns:**
- 现有内联实现:`frontend/src/app/settings/page.tsx:65-68`(state)+ `:109-131`(handler)+ `:300-371`(JSX)
- API client:`frontend/src/lib/api.ts:6399`(`changePassword(oldPassword, newPassword)`)
- 用到的 shadcn 组件:`@/components/ui/{button,input,label,badge,alert}`
- toast:`from "sonner"`,`toast.success/error(msg)`

- [ ] **Step 3.1: 确认 components 目录约定**

Run:
```bash
ls frontend/src/components/
```

Expected: 看到 `chat/`、`layout/`、`shared/`、`ui/` 等目录。新建 `account/` 与项目惯例一致。

- [ ] **Step 3.2: 创建文件**

Create `frontend/src/components/account/PasswordFormSection.tsx`:

```tsx
"use client";

import { useMemo, useState } from "react";
import { Loader2, ShieldCheck } from "lucide-react";
import { changePassword } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { toast } from "sonner";

type PasswordStatus =
  | { variant: "secondary"; text: "至少 6 个字符" }
  | { variant: "warning"; text: "长度不足" }
  | { variant: "danger"; text: "两次输入不一致" }
  | { variant: "success"; text: "可提交修改" }
  | { variant: "info"; text: "继续填写确认密码" };

interface PasswordFormSectionProps {
  /** Whether to render the surrounding informational <Alert/>. Settings page passes true; dialog passes false. */
  showAlert?: boolean;
  /** Called after a successful password change. Useful for the parent to clear other UI or close a dialog. */
  onSuccess?: () => void;
}

export function PasswordFormSection({
  showAlert = false,
  onSuccess,
}: PasswordFormSectionProps): JSX.Element {
  const [oldPassword, setOldPassword] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [changingPwd, setChangingPwd] = useState(false);

  const passwordStatus = useMemo<PasswordStatus>(() => {
    if (!newPwd && !confirmPwd) {
      return { variant: "secondary", text: "至少 6 个字符" };
    }
    if (newPwd.length < 6) {
      return { variant: "warning", text: "长度不足" };
    }
    if (confirmPwd && newPwd !== confirmPwd) {
      return { variant: "danger", text: "两次输入不一致" };
    }
    if (newPwd && confirmPwd && newPwd === confirmPwd) {
      return { variant: "success", text: "可提交修改" };
    }
    return { variant: "info", text: "继续填写确认密码" };
  }, [confirmPwd, newPwd]);

  const passwordReady =
    oldPassword.trim().length > 0 &&
    newPwd.length >= 6 &&
    confirmPwd.length >= 6 &&
    newPwd === confirmPwd;

  async function handleSubmit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (newPwd.length < 6) {
      toast.error("新密码至少 6 个字符");
      return;
    }
    if (newPwd !== confirmPwd) {
      toast.error("两次输入的密码不一致");
      return;
    }
    setChangingPwd(true);
    try {
      await changePassword(oldPassword, newPwd);
      toast.success("密码已修改");
      setOldPassword("");
      setNewPwd("");
      setConfirmPwd("");
      onSuccess?.();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "修改密码失败");
    } finally {
      setChangingPwd(false);
    }
  }

  return (
    <div className="space-y-5">
      {showAlert ? (
        <Alert>
          <ShieldCheck className="h-4 w-4" />
          <AlertTitle>密码修改不会影响当前资料设置</AlertTitle>
          <AlertDescription>
            继续沿用现有密码修改接口；前端只增加填写反馈和布局优化，不调整校验规则。
          </AlertDescription>
        </Alert>
      ) : null}

      <form onSubmit={handleSubmit} className="space-y-5">
        <div className="grid gap-4 md:grid-cols-3">
          <div className="space-y-2">
            <Label htmlFor="pwd-section-old">当前密码</Label>
            <Input
              id="pwd-section-old"
              type="password"
              value={oldPassword}
              onChange={(e) => setOldPassword(e.target.value)}
              placeholder="输入当前密码"
              required
              autoComplete="current-password"
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="pwd-section-new">新密码</Label>
            <Input
              id="pwd-section-new"
              type="password"
              value={newPwd}
              onChange={(e) => setNewPwd(e.target.value)}
              placeholder="至少 6 个字符"
              required
              minLength={6}
              autoComplete="new-password"
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="pwd-section-confirm">确认新密码</Label>
            <Input
              id="pwd-section-confirm"
              type="password"
              value={confirmPwd}
              onChange={(e) => setConfirmPwd(e.target.value)}
              placeholder="再次输入新密码"
              required
              minLength={6}
              autoComplete="new-password"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
          <Badge variant={passwordStatus.variant}>{passwordStatus.text}</Badge>
          <Button type="submit" disabled={changingPwd || !passwordReady}>
            {changingPwd ? <Loader2 className="size-4 animate-spin" /> : null}
            修改密码
          </Button>
        </div>
      </form>
    </div>
  );
}
```

**说明:**
- `showAlert` prop:settings 页面传 `true`(保留教育性 Alert);Dialog 传 `false`(空间紧)
- `onSuccess` prop:可选;Dialog 不需要,settings 也不需要,但保留扩展点
- `Badge` 的 `variant` 字段:沿用 `settings/page.tsx:141-155` 的 5 种语义。如果项目里 `<Badge variant="warning|danger|success|info">` 不存在,看 `frontend/src/components/ui/badge.tsx` 的 variant 定义,把不存在的 variant 改成存在的(常见替代:warning→outline、danger→destructive、info→secondary)

- [ ] **Step 3.3: 验证 TypeScript 编译通过**

Run:
```bash
cd frontend && npx tsc --noEmit
```

Expected: 退出码 0(若有 pre-existing 错误,先 diff 它们是否本次新增 — 若否,可继续)。

**若报错:**
- `Badge variant` 不被接受:打开 `frontend/src/components/ui/badge.tsx`,查 `cva` 的 `variants.variant` 字段实际定义,把超出范围的 variant 名改为现有的(例:`warning`→`outline`、`danger`→`destructive`、`info`→`secondary`)
- import 路径错误:确认 tsconfig 的 path alias `@/components/...`

- [ ] **Step 3.4: Commit**

```bash
git add frontend/src/components/account/PasswordFormSection.tsx
git commit -m "feat(account): add shared PasswordFormSection component"
```

---

## Task 4: 新建 `<ProfileFormSection />`(内部调 refreshMe)

**目的:** 把个人信息编辑表单独立成 controlled 子组件。本任务不动 settings/page.tsx,只新增组件。

**Files:**
- Create: `frontend/src/components/account/ProfileFormSection.tsx`

**Reference patterns:**
- 现有内联实现:`frontend/src/app/settings/page.tsx:61-63`(state)+ `:88-107`(handler)+ `:209-282`(JSX)
- API:`frontend/src/lib/api.ts:6387-6397`(`updateMe({display_name?, email?})`)

- [ ] **Step 4.1: 创建文件**

Create `frontend/src/components/account/ProfileFormSection.tsx`:

```tsx
"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import { updateMe } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { roleBadgeVariant } from "@/lib/badge-styles";
import { toast } from "sonner";

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "访客",
};

interface ProfileFormSectionProps {
  /** Initial values; the form is uncontrolled internally but seeded from these. */
  initialDisplayName: string;
  initialEmail: string;
  /** Read-only context shown in the form. */
  username: string;
  role: string;
  /** Called after a successful save. Parent uses this to refresh its own snapshot.
   *  `user_id` is forwarded so parent code can also guard against stale writes
   *  if it ever caches user-keyed state. */
  onSuccess?: (result: {
    user_id: string;
    display_name: string | null;
    email: string | null;
  }) => void;
}

export function ProfileFormSection({
  initialDisplayName,
  initialEmail,
  username,
  role,
  onSuccess,
}: ProfileFormSectionProps): JSX.Element {
  const { updateUserProfile, refreshMe } = useAuth();
  const [displayName, setDisplayName] = useState(initialDisplayName);
  const [email, setEmail] = useState(initialEmail);
  const [saving, setSaving] = useState(false);

  // If parent passes new initial values (e.g., dialog re-opened with fresh getMe data),
  // resync. Compare against original initial values, not current edits.
  useEffect(() => {
    setDisplayName(initialDisplayName);
  }, [initialDisplayName]);
  useEffect(() => {
    setEmail(initialEmail);
  }, [initialEmail]);

  const dirty = useMemo(
    () => displayName !== initialDisplayName || email !== initialEmail,
    [displayName, email, initialDisplayName, initialEmail],
  );

  async function handleSubmit(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    setSaving(true);
    try {
      // Note: empty string → undefined → backend skips that field. This means
      // users cannot clear an existing email/display_name; only change it to
      // a new non-empty value. Pre-existing limitation, declared in spec §2.
      const result = await updateMe({
        display_name: displayName || undefined,
        email: email || undefined,
      });
      toast.success("个人信息已更新");
      // 1) Synchronously patch the global AuthContext with the server's
      //    response. We pass result.user_id so updateUserProfile can drop
      //    the patch if the user logged out / switched accounts while the
      //    PATCH was in flight — see auth-context.tsx expectedUserId guard.
      //    This is what makes "顶栏立即同步刷新" a hard guarantee:
      //    setUser is sync, no network round-trip, so the header/sidebar
      //    username updates the moment this line runs.
      updateUserProfile(result.user_id, { display_name: result.display_name });
      // 2) Notify parent immediately so its local snapshot reflects the new
      //    values (email lives outside AuthUser; parent owns the snapshot).
      onSuccess?.({
        user_id: result.user_id,
        display_name: result.display_name,
        email: result.email,
      });
      // 3) Best-effort calibration: re-fetch /auth/me in the background. We
      //    do NOT await this — a slow /auth/me would otherwise keep the save
      //    button stuck on "saving" even though the PATCH already succeeded.
      //    refreshMe internally swallows errors and no-ops on failure; even
      //    if it never finishes, step 1 already synced the visible username.
      void refreshMe();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    } finally {
      setSaving(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="space-y-6">
      <div className="grid gap-4 md:grid-cols-2">
        <div className="space-y-2">
          <Label htmlFor="profile-section-username">用户名</Label>
          <Input
            id="profile-section-username"
            value={username}
            disabled
            className="bg-secondary"
          />
        </div>

        <div className="space-y-2">
          <Label>角色</Label>
          <div className="flex h-10 items-center rounded-md border border-border bg-secondary px-3">
            <Badge variant={roleBadgeVariant(role)}>
              {ROLE_LABEL[role] ?? role}
            </Badge>
          </div>
        </div>

        <div className="space-y-2">
          <Label htmlFor="profile-section-display-name">显示名</Label>
          <Input
            id="profile-section-display-name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            placeholder="你的显示名称"
          />
        </div>

        <div className="space-y-2">
          <Label htmlFor="profile-section-email">邮箱</Label>
          <Input
            id="profile-section-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="your@email.com"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
        <p className="text-sm leading-6 text-muted-foreground">
          只会更新当前用户的显示名和邮箱，不影响权限、部门或用户名。
        </p>
        <Button type="submit" disabled={saving || !dirty}>
          {saving ? <Loader2 className="size-4 animate-spin" /> : null}
          保存修改
        </Button>
      </div>
    </form>
  );
}
```

- [ ] **Step 4.2: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "ProfileFormSection|account/" | head -10
```

Expected: 空或无错。

- [ ] **Step 4.3: Commit**

```bash
git add frontend/src/components/account/ProfileFormSection.tsx
git commit -m "feat(account): add shared ProfileFormSection component"
```

---

## Task 5: 新建 `<AccountDialog />`(含 loadError + 重试)

**目的:** 组合两个子组件,作为 Dialog + Tabs 容器,供 ChatShellHeader 调用。

**Files:**
- Create: `frontend/src/components/account/AccountDialog.tsx`

**Reference patterns:**
- shadcn Dialog:`frontend/src/components/ui/dialog.tsx`
- shadcn Tabs:`frontend/src/components/ui/tabs.tsx`
- API:`getMe()` 返回 `MeProfile`(看 `frontend/src/lib/api.ts:6318+` 的类型定义)

- [ ] **Step 5.1: 确认 MeProfile 的字段**

Run:
```bash
sed -n '6315,6340p' frontend/src/lib/api.ts
```

Expected: 看到 `export type MeProfile = { user_id, username, display_name, email, role, department, created_at, ... }`。如果字段名与下面用的不同,在 Step 4.2 里同步改。

- [ ] **Step 5.2: 创建文件**

Create `frontend/src/components/account/AccountDialog.tsx`:

```tsx
"use client";

import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Loader2 } from "lucide-react";
import { getMe, type MeProfile } from "@/lib/api";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { ProfileFormSection } from "./ProfileFormSection";
import { PasswordFormSection } from "./PasswordFormSection";

interface AccountDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function AccountDialog({ open, onOpenChange }: AccountDialogProps): JSX.Element {
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const loadProfile = useCallback(async (): Promise<void> => {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await getMe();
      setProfile(data);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "加载个人信息失败");
    } finally {
      setLoading(false);
    }
  }, []);

  // Pull a fresh /auth/me each time the dialog opens. This is the only way to
  // get the user's email (useAuth().user does not carry email).
  useEffect(() => {
    if (!open) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    setLoadError(null);
    getMe()
      .then((data) => {
        if (!cancelled) setProfile(data);
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(error instanceof Error ? error.message : "加载个人信息失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[640px]">
        <DialogHeader>
          <DialogTitle>账户设置</DialogTitle>
          <DialogDescription>更新个人信息或修改登录密码</DialogDescription>
        </DialogHeader>

        {loading ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="size-6 animate-spin text-muted-foreground" />
          </div>
        ) : loadError ? (
          <div className="flex flex-col items-center justify-center gap-3 py-12 text-center">
            <AlertTriangle className="size-6 text-destructive" />
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">无法加载个人信息</p>
              <p className="text-xs text-muted-foreground">{loadError}</p>
            </div>
            <Button variant="outline" size="sm" onClick={() => void loadProfile()}>
              重试
            </Button>
          </div>
        ) : !profile ? null : (
          <Tabs defaultValue="profile" className="w-full">
            <TabsList className="grid w-full grid-cols-2">
              <TabsTrigger value="profile">个人信息</TabsTrigger>
              <TabsTrigger value="security">安全</TabsTrigger>
            </TabsList>

            <TabsContent value="profile" className="mt-4">
              <ProfileFormSection
                initialDisplayName={profile.display_name ?? ""}
                initialEmail={profile.email ?? ""}
                username={profile.username}
                role={profile.role}
                onSuccess={(result) => {
                  // Same expectedUserId guard as AuthContext.updateUserProfile:
                  // if the dialog's local profile snapshot has rotated to a
                  // different user_id (e.g., parent re-fetched a new identity
                  // while a slow PATCH was in flight), drop the stale write.
                  setProfile((prev) =>
                    prev && prev.user_id === result.user_id
                      ? { ...prev, display_name: result.display_name, email: result.email }
                      : prev,
                  );
                }}
              />
            </TabsContent>

            <TabsContent value="security" className="mt-4">
              <PasswordFormSection showAlert={false} />
            </TabsContent>
          </Tabs>
        )}
      </DialogContent>
    </Dialog>
  );
}
```

**说明:**
- `loadError` state + 重试按钮取代旧 plan 的「失败 toast + 永久 spinner」(回应 P1-5)
- `getMe()` 在 dialog 打开时拉一次,这样能拿到 email(`useAuth().user` 不含 email)
- ProfileFormSection 的 `onSuccess` 把 dialog 本地的 `profile` 同步(**带 expectedUserId guard**,见 setProfile updater 内 `prev.user_id === result.user_id` 检查),**同时该子组件内部已经调过 `useAuth().updateUserProfile(result.user_id, {display_name})`**(本地同步 patch + 同源 guard,瞬时生效),chat 顶栏用户名立即同步刷新(不依赖 `refreshMe` 完成;`refreshMe` 是后台校准)
- 「重试」走 `loadProfile`(`useCallback`),不需要重新打开 Dialog;失败原因显示在按钮上方

- [ ] **Step 5.3: 确认 Tabs 组件存在**

Run:
```bash
test -f frontend/src/components/ui/tabs.tsx && echo "tabs.tsx exists" || echo "MISSING - need shadcn install"
```

Expected: `tabs.tsx exists`(已在 Step 1 准备时确认过,这一步是 sanity check)

- [ ] **Step 5.4: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "AccountDialog|account/" | head -10
```

Expected: 空或无错。

- [ ] **Step 5.5: Commit**

```bash
git add frontend/src/components/account/AccountDialog.tsx
git commit -m "feat(account): add AccountDialog with profile + security tabs"
```

---

## Task 6: 修改 `ChatShellHeader` — chat_first 分支加菜单项 + 挂 Dialog

**目的:** 让 chat_first 用户在 `/chat` 顶栏的用户菜单里看到「账户设置」,点击后打开 AccountDialog。

**Files:**
- Modify: `frontend/src/components/chat/ChatShellHeader.tsx`

**Reference:**
- 文件当前内容已在 plan 上下文,关键位置:
  - `ChatShellHeader.tsx:1` — imports(用 `lucide-react` 拿 `Settings` icon)
  - `ChatShellHeader.tsx:27` — function 开头
  - `ChatShellHeader.tsx:70-94` — `isChatFirst` 分支(目前直通到退出登录)

- [ ] **Step 6.1: 改 imports — 加 useState + AccountDialog 引用**

Edit `frontend/src/components/chat/ChatShellHeader.tsx`:

`old_string`:
```tsx
"use client";

import Link from "next/link";
import { LogOut, Home, Settings, User, Wrench } from "lucide-react";
import { ThemeSwitch } from "@/components/theme-switch";
```

`new_string`:
```tsx
"use client";

import { useState } from "react";
import Link from "next/link";
import { LogOut, Home, Settings, User, Wrench } from "lucide-react";
import { ThemeSwitch } from "@/components/theme-switch";
import { AccountDialog } from "@/components/account/AccountDialog";
```

- [ ] **Step 6.2: 在函数内加 dialog state**

Edit `frontend/src/components/chat/ChatShellHeader.tsx`:

`old_string`:
```tsx
export function ChatShellHeader() {
  const { user, logout } = useAuth();
  const role = user?.role || "member";
  const accessProfileLabel = user?.access_profile
    ? ACCESS_PROFILE_LABELS[user.access_profile] ?? user.access_profile
    : null;
  const isChatFirst = user?.access_profile === "chat_first";

  return (
```

`new_string`:
```tsx
export function ChatShellHeader() {
  const { user, logout } = useAuth();
  const role = user?.role || "member";
  const accessProfileLabel = user?.access_profile
    ? ACCESS_PROFILE_LABELS[user.access_profile] ?? user.access_profile
    : null;
  const isChatFirst = user?.access_profile === "chat_first";
  const [accountDialogOpen, setAccountDialogOpen] = useState(false);

  return (
```

- [ ] **Step 6.3: 在 isChatFirst 分支添加「账户设置」菜单项**

Edit `frontend/src/components/chat/ChatShellHeader.tsx`:

`old_string`:
```tsx
              <DropdownMenuSeparator />
              {isChatFirst ? null : (
                <>
                  <DropdownMenuItem asChild>
                    <Link href="/">
                      <Home className="mr-2 h-4 w-4" />
                      返回工作台
                    </Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/settings">
                      <Settings className="mr-2 h-4 w-4" />
                      个人设置
                    </Link>
                  </DropdownMenuItem>
                  {role === "admin" ? (
                    <DropdownMenuItem asChild>
                      <Link href="/platform-config">
                        <Wrench className="mr-2 h-4 w-4" />
                        平台配置
                      </Link>
                    </DropdownMenuItem>
                  ) : null}
                  <DropdownMenuSeparator />
                </>
              )}
              <DropdownMenuItem
```

`new_string`:
```tsx
              <DropdownMenuSeparator />
              {isChatFirst ? (
                <>
                  {/* Defer dialog open by one tick: opening a Radix Dialog inside
                      DropdownMenu's onSelect (which closes the menu) causes their
                      scroll-lock counters to race, leaving body `pointer-events:none`
                      after dialog cancel. Same workaround as my-skills/page.tsx:796. */}
                  <DropdownMenuItem onSelect={() => setTimeout(() => setAccountDialogOpen(true), 0)}>
                    <Settings className="mr-2 h-4 w-4" />
                    账户设置
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                </>
              ) : (
                <>
                  <DropdownMenuItem asChild>
                    <Link href="/">
                      <Home className="mr-2 h-4 w-4" />
                      返回工作台
                    </Link>
                  </DropdownMenuItem>
                  <DropdownMenuItem asChild>
                    <Link href="/settings">
                      <Settings className="mr-2 h-4 w-4" />
                      个人设置
                    </Link>
                  </DropdownMenuItem>
                  {role === "admin" ? (
                    <DropdownMenuItem asChild>
                      <Link href="/platform-config">
                        <Wrench className="mr-2 h-4 w-4" />
                        平台配置
                      </Link>
                    </DropdownMenuItem>
                  ) : null}
                  <DropdownMenuSeparator />
                </>
              )}
              <DropdownMenuItem
```

**说明(v4 修订):**
- `onSelect` 必须配合 `setTimeout(..., 0)` defer 打开 Dialog — 这是仓库现存的 Radix workaround(参见 `frontend/src/app/my-skills/page.tsx:796-820` 同款注释)。直接同步 `setOpen(true)` 会让 DropdownMenu 关闭和 Dialog 打开的 scroll-lock counters 竞态,留下 `body { pointer-events: none }` 残留,导致 Dialog 取消后页面整体不可点击。
- 加在 isChatFirst 分支里,放在用户信息卡和退出登录之间,顺序自然

- [ ] **Step 6.4: 在 header 末尾挂载 AccountDialog**

Edit `frontend/src/components/chat/ChatShellHeader.tsx`:

`old_string`:
```tsx
          </DropdownMenu>
        </div>
      </div>
    </header>
  );
}
```

`new_string`:
```tsx
          </DropdownMenu>
        </div>
      </div>
      <AccountDialog open={accountDialogOpen} onOpenChange={setAccountDialogOpen} />
    </header>
  );
}
```

- [ ] **Step 6.5: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "ChatShellHeader|account" | head -10
```

Expected: 空。

- [ ] **Step 6.6: 启动 dev server 手测 chat_first 用户路径**

**前置:** 后端在跑(`cd backend && source .venv/bin/activate && uvicorn app.main:app --reload`)。如果没有 chat_first 测试用户,通过 admin 账号(admin/admin123)在 `/users` 页面创建一个 access_profile=chat_first 的用户。

Run:
```bash
cd frontend && npm run dev
```

打开 `http://127.0.0.1:3000/login`,用 chat_first 用户登录:
- [ ] 登录后自动跳到 `/chat` ✓
- [ ] `/chat` 顶栏右上角点用户名按钮 → 看到下拉菜单 ✓
- [ ] 菜单里看到「账户设置」(Settings icon)在用户信息卡下方 ✓
- [ ] 点「账户设置」→ Dialog 打开,默认在「个人信息」Tab ✓
- [ ] 切到「安全」Tab → 看到旧/新/确认密码三个输入框 ✓
- [ ] 关闭 Dialog → 仍停留在 `/chat`(不跳转) ✓

如果任一项失败,根据浏览器 console / network 调查并修复。

- [ ] **Step 6.7: Commit**

```bash
git add frontend/src/components/chat/ChatShellHeader.tsx
git commit -m "feat(chat): add account dialog entry point for chat_first users"
```

---

## Task 7: 重构 `settings/page.tsx` 使用共享子组件(承认 4 处 UX 变化 + 加 loadError 态)

**目的:** 让 standard 用户的 `/settings` 页面与 chat_first 用户的 AccountDialog 走同一份表单逻辑,避免双份维护。standard 用户**核心交互能力(改密码 / 改个人信息 / 加载与失败态)完全保留**;**允许 Spec §5.2.E 列明的 4 处可见视觉/交互差异**(dirty badge、密码状态 badge、3 张冗余 grid 卡、侧边账户概览 live preview)。这是与用户口径对齐的取舍,不视作回归。

**Files:**
- Modify: `frontend/src/app/settings/page.tsx`

**Approach:** 替换"个人信息"卡的 `<form>` 为 `<ProfileFormSection />`,替换"安全设置"卡的 `<form>` 为 `<PasswordFormSection showAlert={true} />`。原有的 PageSectionCard 外壳、侧边的 Card 概览、3 张装饰性 grid 卡片(部门 / 创建时间 / 当前展示身份)保持不变。

- [ ] **Step 7.1: 修改 imports**

Edit `frontend/src/app/settings/page.tsx`:

`old_string`:
```tsx
"use client";

import { useEffect, useMemo, useState } from "react";
import {
  BadgeCheck,
  Building2,
  CalendarDays,
  KeyRound,
  Loader2,
  Mail,
  ShieldCheck,
  Sparkles,
  UserRound,
} from "lucide-react";
import {
  type MeProfile,
  changePassword,
  getMe,
  updateMe,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { roleBadgeVariant } from "@/lib/badge-styles";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
```

`new_string`:
```tsx
"use client";

import { useEffect, useState } from "react";
import {
  BadgeCheck,
  Building2,
  CalendarDays,
  KeyRound,
  Mail,
  Sparkles,
  UserRound,
} from "lucide-react";
import { type MeProfile, getMe } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { roleBadgeVariant } from "@/lib/badge-styles";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { ProfileFormSection } from "@/components/account/ProfileFormSection";
import { PasswordFormSection } from "@/components/account/PasswordFormSection";
```

**说明:** 移除 `useMemo`、`Loader2`、`ShieldCheck`、`changePassword`、`updateMe`、`Input`、`Label` — 全都搬到子组件了。**保留** `Button`(错误分支的「重试」按钮要用,见 Step 7.3)。

- [ ] **Step 7.2: 删掉表单 state 与 handlers,只保留 profile 拉取**

Edit `frontend/src/app/settings/page.tsx`:

`old_string`:
```tsx
export default function SettingsPage(): JSX.Element {
  const { user: authUser } = useAuth();
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(true);

  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);

  const [oldPassword, setOldPassword] = useState("");
  const [newPwd, setNewPwd] = useState("");
  const [confirmPwd, setConfirmPwd] = useState("");
  const [changingPwd, setChangingPwd] = useState(false);

  useEffect(() => {
    void loadProfile();
  }, []);

  async function loadProfile(): Promise<void> {
    setLoading(true);
    try {
      const data = await getMe();
      setProfile(data);
      setDisplayName(data.display_name || "");
      setEmail(data.email || "");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载个人信息失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleSaveProfile(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    setSavingProfile(true);
    try {
      const result = await updateMe({
        display_name: displayName || undefined,
        email: email || undefined,
      });
      setProfile((prev) =>
        prev
          ? { ...prev, display_name: result.display_name, email: result.email }
          : prev,
      );
      toast.success("个人信息已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    } finally {
      setSavingProfile(false);
    }
  }

  async function handleChangePassword(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (newPwd.length < 6) {
      toast.error("新密码至少 6 个字符");
      return;
    }
    if (newPwd !== confirmPwd) {
      toast.error("两次输入的密码不一致");
      return;
    }
    setChangingPwd(true);
    try {
      await changePassword(oldPassword, newPwd);
      toast.success("密码已修改");
      setOldPassword("");
      setNewPwd("");
      setConfirmPwd("");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "修改密码失败");
    } finally {
      setChangingPwd(false);
    }
  }

  const profileDirty = useMemo(() => {
    if (!profile) {
      return false;
    }
    return displayName !== (profile.display_name || "") || email !== (profile.email || "");
  }, [displayName, email, profile]);
  const currentRole = profile?.role || authUser?.role || "member";

  const passwordStatus = useMemo(() => {
    if (!newPwd && !confirmPwd) {
      return { variant: "secondary" as const, text: "至少 6 个字符" };
    }
    if (newPwd.length < 6) {
      return { variant: "warning" as const, text: "长度不足" };
    }
    if (confirmPwd && newPwd !== confirmPwd) {
      return { variant: "danger" as const, text: "两次输入不一致" };
    }
    if (newPwd && confirmPwd && newPwd === confirmPwd) {
      return { variant: "success" as const, text: "可提交修改" };
    }
    return { variant: "info" as const, text: "继续填写确认密码" };
  }, [confirmPwd, newPwd]);

  const passwordReady =
    oldPassword.trim().length > 0 &&
    newPwd.length >= 6 &&
    confirmPwd.length >= 6 &&
    newPwd === confirmPwd;
```

`new_string`:
```tsx
export default function SettingsPage(): JSX.Element {
  const { user: authUser } = useAuth();
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    void loadProfile();
  }, []);

  async function loadProfile(): Promise<void> {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await getMe();
      setProfile(data);
    } catch (error) {
      const msg = error instanceof Error ? error.message : "加载个人信息失败";
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }

  const currentRole = profile?.role || authUser?.role || "member";
```

**说明:**
- 加 `loadError` state,避免「失败后 profile=null + loading=false → 永久 Skeleton」的 bug(回应 P1-5)
- 保留 toast,但增加 inline 错误显示(Step 7.3 渲染时用)
- 「重试」入口在 Step 7.3 的错误渲染分支提供

- [ ] **Step 7.3: 替换"个人信息"卡的 form 内容**

Edit `frontend/src/app/settings/page.tsx`:

`old_string`:
```tsx
              <PageSectionCard
                title="个人信息"
                description="更新显示名与邮箱。用户名和角色仍保持只读。"
                action={
                  profileDirty ? <Badge variant="warning">有未保存修改</Badge> : <Badge variant="secondary">已同步</Badge>
                }
              >
                <div className="px-6 py-6">
                  {loading ? (
                    <div className="space-y-4">
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-32 w-full" />
                    </div>
                  ) : (
                    <form onSubmit={handleSaveProfile} className="space-y-6">
                      <div className="grid gap-4 md:grid-cols-2">
                        <div className="space-y-2">
                          <Label htmlFor="profile-username">用户名</Label>
                          <Input
                            id="profile-username"
                            value={profile?.username || ""}
                            disabled
                            className="bg-secondary"
                          />
                        </div>

                        <div className="space-y-2">
                          <Label>角色</Label>
                          <div className="flex h-10 items-center rounded-md border border-border bg-secondary px-3">
                            <Badge variant={roleBadgeVariant(profile?.role || "member")}>
                              {ROLE_LABEL[profile?.role || "member"] ?? profile?.role}
                            </Badge>
                          </div>
                        </div>

                        <div className="space-y-2">
                          <Label htmlFor="profile-display-name">显示名</Label>
                          <Input
                            id="profile-display-name"
                            value={displayName}
                            onChange={(e) => setDisplayName(e.target.value)}
                            placeholder="你的显示名称"
                          />
                        </div>

                        <div className="space-y-2">
                          <Label htmlFor="profile-email">邮箱</Label>
                          <Input
                            id="profile-email"
                            type="email"
                            value={email}
                            onChange={(e) => setEmail(e.target.value)}
                            placeholder="your@email.com"
                          />
                        </div>
                      </div>

                      <div className="grid gap-3 md:grid-cols-3">
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">部门</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {profile?.department || "未设置"}
                          </div>
                        </div>
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">账号创建时间</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {formatDateTime(profile?.created_at)}
                          </div>
                        </div>
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">当前展示身份</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {displayName || profile?.username || "-"}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
                        <p className="text-sm leading-6 text-muted-foreground">
                          只会更新当前用户的显示名和邮箱，不影响权限、部门或用户名。
                        </p>
                        <Button type="submit" disabled={savingProfile || !profileDirty}>
                          {savingProfile ? <Loader2 className="size-4 animate-spin" /> : null}
                          保存修改
                        </Button>
                      </div>
                    </form>
                  )}
                </div>
              </PageSectionCard>
```

`new_string`:
```tsx
              <PageSectionCard
                title="个人信息"
                description="更新显示名与邮箱。用户名和角色仍保持只读。"
              >
                <div className="px-6 py-6">
                  {loading ? (
                    <div className="space-y-4">
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-32 w-full" />
                    </div>
                  ) : loadError ? (
                    <div className="flex flex-col items-center justify-center gap-3 py-8 text-center">
                      <p className="text-sm font-medium text-foreground">无法加载个人信息</p>
                      <p className="text-xs text-muted-foreground">{loadError}</p>
                      <Button variant="outline" size="sm" onClick={() => void loadProfile()}>
                        重试
                      </Button>
                    </div>
                  ) : !profile ? null : (
                    <div className="space-y-6">
                      <ProfileFormSection
                        initialDisplayName={profile.display_name ?? ""}
                        initialEmail={profile.email ?? ""}
                        username={profile.username}
                        role={profile.role}
                        onSuccess={(result) => {
                          // Same expectedUserId guard as in AccountDialog:
                          // drop stale writes if the parent's profile
                          // snapshot has rotated to a different user_id.
                          setProfile((prev) =>
                            prev && prev.user_id === result.user_id
                              ? { ...prev, display_name: result.display_name, email: result.email }
                              : prev,
                          );
                        }}
                      />

                      <div className="grid gap-3 md:grid-cols-3">
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">部门</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {profile.department || "未设置"}
                          </div>
                        </div>
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">账号创建时间</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {formatDateTime(profile.created_at)}
                          </div>
                        </div>
                        <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">当前展示身份</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {profile.display_name || profile.username || "-"}
                          </div>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              </PageSectionCard>
```

**重要 import 调整:** 由于错误分支需要 `<Button />`,Step 7.1 的 import 清单要把 `Button` 加回来。同样地,本步骤的 `loadProfile` 引用要确认在作用域内(在 Step 7.2 中保留)。

**承认的 UX 变化(对应 spec §5.2.E):**
1. 个人信息卡右上角的「未保存修改 / 已同步」action Badge **消失**(`profileDirty` 状态进到子组件内部)
2. 侧边账户概览的「当前展示身份」字段从「跟随输入实时变化」(原 `displayName || profile.username`)改为「显示已保存的 profile.display_name」 — **不再 live preview**;保存后通过 `setProfile` 同步显示
3. 3 张 grid 卡片(部门 / 账号创建时间 / 当前展示身份)在 ProfileFormSection 外渲染(用 `profile` 数据,不属于表单内容) — 视觉位置略不同,但信息保留

- [ ] **Step 7.4: 替换"安全设置"卡的 form 内容**

Edit `frontend/src/app/settings/page.tsx`:

`old_string`:
```tsx
              <PageSectionCard
                title="安全设置"
                description="修改登录密码。当前仍采用旧密码校验 + 新密码确认的流程。"
                action={<Badge variant={passwordStatus.variant}>{passwordStatus.text}</Badge>}
              >
                <div className="space-y-5 px-6 py-6">
                  <Alert>
                    <ShieldCheck className="h-4 w-4" />
                    <AlertTitle>密码修改不会影响当前资料设置</AlertTitle>
                    <AlertDescription>
                      继续沿用现有密码修改接口；前端只增加填写反馈和布局优化，不调整校验规则。
                    </AlertDescription>
                  </Alert>

                  <form onSubmit={handleChangePassword} className="space-y-5">
                    <div className="grid gap-4 md:grid-cols-3">
                      <div className="space-y-2">
                        <Label htmlFor="old-password">当前密码</Label>
                        <Input
                          id="old-password"
                          type="password"
                          value={oldPassword}
                          onChange={(e) => setOldPassword(e.target.value)}
                          placeholder="输入当前密码"
                          required
                          autoComplete="current-password"
                        />
                      </div>

                      <div className="space-y-2">
                        <Label htmlFor="new-password">新密码</Label>
                        <Input
                          id="new-password"
                          type="password"
                          value={newPwd}
                          onChange={(e) => setNewPwd(e.target.value)}
                          placeholder="至少 6 个字符"
                          required
                          minLength={6}
                          autoComplete="new-password"
                        />
                      </div>

                      <div className="space-y-2">
                        <Label htmlFor="confirm-password">确认新密码</Label>
                        <Input
                          id="confirm-password"
                          type="password"
                          value={confirmPwd}
                          onChange={(e) => setConfirmPwd(e.target.value)}
                          placeholder="再次输入新密码"
                          required
                          minLength={6}
                          autoComplete="new-password"
                        />
                      </div>
                    </div>

                    <div className="grid gap-3 md:grid-cols-3">
                      <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                        <div className="text-badge text-muted-foreground">当前状态</div>
                        <div className="mt-1 text-sm font-medium text-foreground">{passwordStatus.text}</div>
                      </div>
                      <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                        <div className="text-badge text-muted-foreground">最小长度</div>
                        <div className="mt-1 text-sm font-medium text-foreground">6 个字符</div>
                      </div>
                      <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                        <div className="text-badge text-muted-foreground">提交前检查</div>
                        <div className="mt-1 text-sm font-medium text-foreground">
                          {passwordReady ? "已满足条件" : "请完成填写"}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border-faint pt-4">
                      <p className="text-sm leading-6 text-muted-foreground">
                        建议避免与旧密码重复，并在多个系统中复用相同密码。
                      </p>
                      <Button type="submit" disabled={changingPwd || !passwordReady}>
                        {changingPwd ? <Loader2 className="size-4 animate-spin" /> : null}
                        修改密码
                      </Button>
                    </div>
                  </form>
                </div>
              </PageSectionCard>
```

`new_string`:
```tsx
              <PageSectionCard
                title="安全设置"
                description="修改登录密码。当前仍采用旧密码校验 + 新密码确认的流程。"
              >
                <div className="space-y-5 px-6 py-6">
                  <PasswordFormSection showAlert={true} />
                </div>
              </PageSectionCard>
```

**说明:** 与 Step 6.3 同样的取舍 — 卡片右上角的状态 Badge 消失(状态信息现在在子组件内部显示)。"当前状态 / 最小长度 / 提交前检查"3 张冗余 grid 卡片删除(信息冗余,核心状态已在子组件 Badge 里)。

- [ ] **Step 7.5: 删未使用的 import 与变量(防 lint 报错)**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep "settings/page" | head -20
```

如果有 "is declared but its value is never read" 之类的警告,把对应 import 移除。常见要清:
- `useMemo`、`Loader2`、`ShieldCheck`、`changePassword`、`updateMe`、`Input`、`Label` — Step 7.1 已删
- `currentRole` 若 unused — 检查"账户概览"卡是否还在用

**确保还在用的(切勿误删):**
- `MeProfile`(profile state 类型)
- `getMe`(loadProfile 仍用)
- **`Button`(错误分支的「重试」按钮要用 — Step 7.3 错误态渲染分支)**
- `Badge`、`roleBadgeVariant`(侧边账户概览卡仍用)
- `Alert/AlertDescription/AlertTitle`(底部两个 Alert 仍用)
- `Card/CardContent/CardDescription/CardHeader/CardTitle`(账户概览卡)
- `Skeleton`(loading 占位)
- `formatDateTime`(创建时间格式化)
- `BadgeCheck/Building2/CalendarDays/KeyRound/Mail/Sparkles/UserRound`(侧边卡 icons)

- [ ] **Step 7.6: 启动 dev server 回归 standard 用户**

Run:
```bash
cd frontend && npm run dev
```

用 admin 账号(admin/admin123,access_profile=standard)登录:
- [ ] Sidebar 用户菜单点「个人设置」→ 跳 `/settings` ✓
- [ ] 个人信息卡显示 username/role(只读)+ display_name/email 输入框,初值正确 ✓
- [ ] 修改 display_name → 点「保存修改」→ toast「个人信息已更新」 ✓
- [ ] **修改 display_name 保存后,左侧 Sidebar 顶部的用户名立即同步刷新**(由 `updateUserProfile` 本地 patch 保证;不依赖 refreshMe 完成。若不刷新,说明 Task 2 Step 2.4 的 `updateUserProfile` 没接好或 Task 4 没调到) ✓
- [ ] 安全设置卡显示 Alert + 三个密码输入框 + 状态 Badge + 修改密码按钮 ✓
- [ ] 改密码:旧/新/确认输入 → 点「修改密码」→ toast「密码已修改」表单清空 ✓
- [ ] 旧密码输错 → toast 显示后端返回的错误信息 ✓
- [ ] 侧边账户概览卡、关于系统卡、两个使用建议 Alert 都还在 ✓
- [ ] **失败态(精确路径,v2.2 修订):** 前置 — 已登录且 `/settings` 已成功加载过一次(避免 AuthProvider cold-start 时初次 /auth/me 失败把用户踢回 /login,见 `auth-context.tsx:122`)。
  - 步骤 1:打开浏览器 DevTools → Network tab → 右键最近的 `/auth/me` 请求 → "Block request URL"
  - 步骤 2:**通过应用内导航离开** `/settings`(如点 Sidebar 切到别的页面),**再回到** `/settings`(useEffect 重跑 → `loadProfile()` 失败 → `loadError` 被 set)
  - 步骤 3:此时**错误分支才出现** — 看到「无法加载个人信息」+ 错误信息 + 「重试」按钮(**不是永久 Skeleton**) ✓
  - 步骤 4:取消 block(右键 → "Unblock") → 点「重试」按钮 → 数据加载成功,错误分支消失,form 出现 ✓

  **不要**:页面已成功加载状态下直接点「重试」 — 那时候根本没有重试按钮(form 在显示,不是错误分支)。

**与用户口径对齐的 4 处 UX 变化(Spec §5.2.E):**
1. ✓ 个人信息卡右上角不再有「有未保存修改 / 已同步」Badge
2. ✓ 安全设置卡右上角不再有动态状态 Badge,改为出现在表单内的 footer
3. ✓ 安全设置卡里"当前状态 / 最小长度 / 提交前检查"3 张冗余 grid 卡片消失
4. ✓ 侧边账户概览的「当前展示身份」字段从「跟随输入 live preview」改为「显示已保存的 profile.display_name」(在 input 中编辑时不再实时变化,保存后通过 setProfile 同步)

**不允许的差异(若出现说明有 bug):**
- 提交后未 toast、密码未真正修改、字段值未持久化
- 侧边账户概览卡或两个 Alert 消失
- 页面 crash 或白屏
- profile 拉取失败时持续显示 Skeleton(应该显示错误 + 重试)

- [ ] **Step 7.7: Commit**

```bash
git add frontend/src/app/settings/page.tsx
git commit -m "refactor(settings): reuse shared ProfileFormSection / PasswordFormSection"
```

---

## Task 8: chat_first 用户端到端手测 + 跨用户回归

**目的:** 在真实环境跑一遍 chat_first 用户的全路径,确认 spec §10 的所有验收项;再回归 standard 用户。

**Files:** 无代码改动,只手测 + 写 PR checklist。

**前置:**
- 后端在跑(uvicorn)
- 前端在跑(npm run dev)
- 数据库里有至少一个 access_profile=chat_first 的测试用户(若没有,admin 创建 username=`cf_qa`,password=`Cf!Qa2026`,role=`member`,access_profile=`chat_first`)
- 数据库里有 admin 用户(admin/admin123)

- [ ] **Step 8.1: chat_first 用户改密码全路径**

用 `cf_qa` / `Cf!Qa2026` 登录:
- [ ] 自动跳到 `/chat`
- [ ] 顶栏点用户菜单 → 看到「账户设置」
- [ ] 点「账户设置」→ Dialog 打开,默认在「个人信息」Tab
- [ ] 切到「安全」Tab → 表单出现
- [ ] 输入旧密码 `Cf!Qa2026` + 新密码 `Cf!Qa2027` + 确认 `Cf!Qa2027` → 点「修改密码」
- [ ] toast「密码已修改」,表单清空
- [ ] 关闭 Dialog,登出
- [ ] 用旧密码 `Cf!Qa2026` 登录 → 失败
- [ ] 用新密码 `Cf!Qa2027` 登录 → 成功

- [ ] **Step 8.2: chat_first 用户改 display_name/email**

仍用 `cf_qa` 登录(此时密码已是 `Cf!Qa2027`):
- [ ] 顶栏「账户设置」→ Dialog 默认「个人信息」Tab
- [ ] 改 display_name 为 `Chat First QA`、email 为 `cfqa+1@example.com` → 点「保存修改」
- [ ] toast「个人信息已更新」
- [ ] 切到「安全」再切回「个人信息」Tab → 表单显示更新后的 display_name(local snapshot 已刷新)
- [ ] **顶栏 DropdownMenuTrigger 用户名按钮立即同步刷新为 `Chat First QA`**(由 `updateUserProfile` 本地 patch 保证,不依赖网络。若不刷新,说明 Task 2 Step 2.4 的 `updateUserProfile` 没接好或 Task 4 没调到,**阻塞验收**)

- [ ] **Step 8.3: chat_first 用户错误路径 + 失败态**

仍用 `cf_qa` 登录:
- [ ] 「安全」Tab 旧密码输错 → toast 显示错误信息(如「incorrect current password」或对应中文)
- [ ] 「安全」Tab 新密码长度 5 → 点提交 → toast「新密码至少 6 个字符」
- [ ] 「安全」Tab 新密码与确认不一致 → 点提交 → toast「两次输入的密码不一致」
- [ ] 「个人信息」Tab email 填一个已被其他用户占用的值 → 点保存 → toast 显示 409 错误信息
- [ ] **profile 拉取失败态(精确路径,v2.2 修订):** 前置 — chat_first 用户已登录且 `/chat` 已 hydrated(避免 AuthProvider cold-start)。
  - 步骤 1:打开 DevTools → Network tab → 右键最近的 `/auth/me` 请求 → "Block request URL"
  - 步骤 2:用户菜单点「账户设置」→ Dialog 打开 → 内部 `useEffect` 触发 `getMe()` 失败 → `setLoadError` → 看到「无法加载个人信息」+ 错误信息 + 「重试」按钮(**不是永久 spinner**)
  - 步骤 3:取消 block → 点 Dialog 内「重试」按钮(此时按钮存在因为还在 error 态)→ `loadProfile` 成功 → Tabs 出现

- [ ] **Step 8.4: chat_first 路由守卫 + Radix scroll-lock 不残留**

仍用 `cf_qa` 登录:
- [ ] 打开 Account Dialog 时,浏览器地址栏仍是 `/chat`(对话框不动 URL)
- [ ] 关闭 Dialog,地址栏仍是 `/chat`,无重定向
- [ ] 手动改地址为 `/settings` → 被强制弹回 `/chat`(原有路由守卫仍生效)
- [ ] **打开「账户设置」对话框 → 直接 ESC 取消(或点 X 关闭)→ 页面仍可点击**;DevTools Elements 看 `<body>` 标签 `style` 不含 `pointer-events: none` 残留(回应 v4 P1-2 — DropdownMenu + Radix Dialog scroll-lock 竞态)
- [ ] 反复开关「账户设置」3-5 次,页面始终可正常点击

- [ ] **Step 8.5: standard 用户回归(含 refreshMe 验证)**

登出,用 admin/admin123 登录:
- [ ] 自动跳到工作台首页(不是 /chat)
- [ ] Sidebar 用户菜单点「个人设置」→ 跳 `/settings`
- [ ] `/settings` 页面渲染正常,无白屏/报错
- [ ] 完成 Step 7.6 列出的所有 standard 用户行为检查(含 Sidebar 用户名同步刷新 + 失败态 + 4 处承认的 UX 变化)
- [ ] `/chat`(admin 也可以进)的顶栏看不到「账户设置」(因为 isChatFirst=false 走的是「个人设置」链接到 /settings)

- [ ] **Step 8.6: 后端测试 + 前端 build 一次性 gate**

Run(from repo root):
```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v
```

Expected: `Ran 4 tests in X.Xs — OK`

```bash
cd frontend && npm run build
```

Expected: 退出码 0,产线构建成功。`tsc --noEmit` 在 build 流程内会被执行,作为前端最终 gate(取代旧 plan 的 `tsc --noEmit | grep | head` 不可靠模式;回应 P2-2)。

- [ ] **Step 8.7: 整理 PR 说明并 push**

PR 描述包含:
- Spec link: `tasks/chat-first-account-menu-password-change-2026-05-24.md`
- Plan link: `tasks/chat-first-account-menu-password-change-plan-2026-05-24.md`
- 改动摘要:
  - 新增 3 个共享组件(`AccountDialog` + `PasswordFormSection` + `ProfileFormSection`)
  - `AuthContext` 加 `updateUserProfile(expectedUserId, patch)`(本地同步 patch + expectedUserId guard,「立即同步」硬保证)与 `refreshMe()`(后台 best-effort 校准,带 epoch + user_id 三层 guard),顺手修 pre-existing display_name 不同步问题;父级 (AccountDialog / settings) `setProfile` 也加同源 guard
  - `ChatShellHeader` chat_first 分支加菜单项 + 挂 Dialog
  - `/settings` 页面重构为引用共享子组件(**承认 4 处可见 UX 变化**)
  - 后端集成测试 4 个用例
- 不支持清空 email/display_name(pre-existing,沿用 `|| undefined` 模式)
- 测试:Task 1 (后端 4 用例)+ Task 8 (手测 chat_first + standard 回归 + 失败态 + npm run build)

```bash
git push -u origin <branch-name>
gh pr create --title "feat(account): self-service password change for chat_first users" --body "$(cat <<'EOF'
## Summary
- Adds account dialog (profile + security tabs) to ChatShellHeader so chat_first users can change their own password and edit display_name/email without leaving /chat
- Extracts shared `<ProfileFormSection />` and `<PasswordFormSection />` so /settings page and AccountDialog share one source of truth
- Adds `AuthContext.updateUserProfile(expectedUserId, patch)` (synchronous local patch with an expectedUserId guard — provides the "instant sync" while also dropping the patch if the user logged out or switched accounts during a slow PATCH /auth/me) and `AuthContext.refreshMe()` (best-effort background calibration with a three-layer guard: `authEpochRef` snapshot + epoch re-check inside setUser updater + `prev.user_id === data.user_id` check inside updater — so a stale GET /auth/me response cannot resurrect a logged-out user or overwrite a switched account, even if `res.json()` resolves long after identity rotation). After `updateMe()` succeeds, ProfileFormSection calls `updateUserProfile(result.user_id, { display_name: result.display_name })` immediately and `void refreshMe()` fire-and-forget. Header/sidebar username updates the moment the PATCH returns, regardless of network speed. Also fixes the pre-existing /settings issue where display_name updates didn't reflect in the sidebar.
- Backend: zero changes (APIs already access_profile-agnostic); adds 4 integration tests locking the contract

## Test plan
- [x] Backend `test_chat_first_self_service.py` 4 cases pass
- [x] chat_first user changes own password end-to-end (login with new password works, old fails)
- [x] chat_first user updates display_name and email; chat header username syncs immediately
- [x] chat_first user error paths (wrong old password, password mismatch, duplicate email)
- [x] chat_first profile-load failure shows error + retry button, not a permanent spinner
- [x] standard user `/settings` core flows pass; sidebar username syncs after display_name save
- [x] chat_first route guard still bounces /settings → /chat
- [x] `cd frontend && npm run build` passes

## Acknowledged UX changes on /settings (aligned with user during brainstorming; see Spec §5.2.E)
- Profile card: top-right "未保存修改 / 已同步" badge removed
- Security card: top-right password-status badge moved into form footer
- Security card: 3 decorative grid cells (current status / min length / pre-submit check) removed (redundant with footer badge)
- Sidebar account overview: "当前展示身份" no longer live-previews input; updates after save

## Known limitations
- Cannot clear email/display_name (only change to a new non-empty value). The UI sends `display_name: dn || undefined`, so an empty string is omitted from the JSON, the backend sees `None`, and the field is skipped. The backend itself would accept empty strings (`""` is not `None`), but the existing settings form has never sent them, and this PR doesn't change that.

## E2E
- Project has Playwright (`npm run test:e2e`). Skipped for this PR (scope is small, manual QA covers the paths). A follow-up smoke test for `/settings` regression is welcome but not in scope.

## Spec / Plan
- Spec: tasks/chat-first-account-menu-password-change-2026-05-24.md (v2.7)
- Plan: tasks/chat-first-account-menu-password-change-plan-2026-05-24.md (v2.7)
EOF
)"
```

---

## Self-Review (v2.7)

### 1. Spec coverage(对应 v2 Spec 与 v2 Plan 任务编号)
| Spec 节 | 对应 Task | OK |
|---|---|---|
| §5.1.A AccountDialog(含 loadError) | Task 5 | ✓ |
| §5.1.B ProfileFormSection(内部 refreshMe) | Task 4 | ✓ |
| §5.1.C PasswordFormSection | Task 3 | ✓ |
| §5.2.D ChatShellHeader 改动 | Task 6 | ✓ |
| §5.2.E settings 重构(承认 4 处 UX 变化 + loadError) | Task 7 | ✓ |
| §5.2.F AuthContext.updateUserProfile() + refreshMe() (with epoch guard) | Task 2 | ✓ |
| §5.3 后端零改动验证 | Task 1 (contract test) | ✓ |
| §5.4 后端 4 用例 | Task 1 (4 cases) | ✓ |
| §5.4 前端 build gate (`npm run build`) | Task 8 Step 8.6 | ✓ |
| §5.4 失败态 QA | Task 8 Step 8.3, Task 7 Step 7.6 | ✓ |
| §10 chat_first 验收 | Task 8 Step 8.1-8.4 | ✓ |
| §10 standard 验收 | Task 7 Step 7.6 + Task 8 Step 8.5 | ✓ |
| §10 不支持清空(pre-existing) | Task 4 注释 + Task 8 PR 描述 | ✓ |

### 2. Placeholder scan
- 无 TBD / TODO / "implement later"
- 所有代码块完整,所有 commit message 完整
- 后端测试用 `get_conn / create_jwt / sys.path.insert / _envelope`(回应 P1-1)

### 3. Type consistency
- `MeProfile` 字段(`user_id, username, display_name, email, role, access_profile, department, created_at`)— Task 5 / Task 7 间一致(来源 `api.ts:6318`)
- `PasswordFormSection` props (`showAlert?: boolean; onSuccess?: () => void`)— Task 3 定义,Task 5 传 `showAlert={false}`,Task 7 传 `showAlert={true}` ✓
- `ProfileFormSection` props (`initialDisplayName, initialEmail, username, role, onSuccess?`)— Task 4 定义,Task 5 与 Task 7 都按完整 4 字段 + 可选 onSuccess 传 ✓
- `AccountDialog` props (`open, onOpenChange`)— Task 5 定义,Task 6 传完整 ✓
- `AuthContextType.refreshMe: () => Promise<void>` — Task 2 定义,Task 4 内通过 `useAuth().refreshMe` 消费 ✓
- `changePassword(oldPassword, newPassword)` 签名来自 `api.ts:6399`,Task 3 调用一致 ✓
- `updateMe({display_name?, email?})` 签名来自 `api.ts:6387`,Task 4 调用一致 ✓
- 后端 API 路径:Task 1 用 `/api/v1/auth/change-password` 与 `/api/v1/auth/me`(PATCH),与后端 router prefix 一致;响应 envelope `{"success", "data", "error"}` 一致(`common.py:6`)
- 测试 helper 名:Task 1 `get_conn` (database.py:84) / `create_jwt` (auth_service.py:45),与生产代码一致 ✓

### 4. 修订对照 review 项

**v1 review(P1-1 ~ P2-3):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| v1 P1-1 测试骨架 helper 错 | 改用 `get_conn` / `create_jwt`,加 `sys.path.insert(...)` | Task 1 Step 1.1 |
| v1 P1-2 ProfileFormSection 契约冲突 | Spec §5.1.B 改为 controlled props;Plan 维持一致 | Spec §5.1.B + Plan Task 4 |
| v1 P1-3 settings UX 矛盾 | Spec §5.2.E 列明 4 处可见变化(含 live preview)+ §10 明确允许 | Spec §5.2.E §10 + Plan Task 7 Step 7.6 |
| v1 P1-4 display_name 同步矛盾 | 加 AuthContext.refreshMe(),ProfileFormSection 内部调用 | Spec §5.2.F + Plan Task 2 + Task 4 内部 |
| v1 P1-5 profile 失败永久 spinner | AccountDialog & settings 都加 `loadError` + 重试按钮 | Plan Task 5 + Task 7 Step 7.2/7.3 |
| v1 P2-1 e2e 框架错误说法 | 改 PR 描述:项目有 Playwright,本次手测覆盖 | Plan Task 8 Step 8.7 PR body |
| v1 P2-2 `tsc \| grep` 不能作 gate | 加 `npm run build` 为 gate | Plan Task 8 Step 8.6 |
| v1 P2-3 清空 email/display_name 边界 | Spec §2 非目标 + §10 验收 + Task 4 代码注释 | Spec §2/§10 + Plan Task 4 |

**v2 review(P1-1 + P2-1 ~ P2-4):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v2 P1-1 `await refreshMe()` 阻塞保存主链路** | onSuccess 立即同步 + `void refreshMe()` fire-and-forget;refreshMe 自身已 swallow error | Plan Task 4 Step 4.1 + Spec §5.1.B 行为顺序 |
| v2 P2-1 Task 7 残留 v1 「无差异」口径 | Task 7 目的改为「核心交互保留 + 允许 4 处差异」 | Plan Task 7 标题与目的段 |
| v2 P2-2 Step 7.5 误删 Button | `Button` 从「要清」移到「确保还在用(切勿误删)」 | Plan Task 7 Step 7.5 |
| v2 P2-3 `create_user` reference 错误 | 删 `department`,真实 kwargs:`username, password, role, access_profile, display_name, email, user_id` | Plan Task 1 reference points |
| v2 P2-4 失败态 QA 前置不精确 | QA 写明「已 hydrated + DevTools Block /auth/me」,避免触发 AuthGuard cold-start 重定向 | Plan Task 7 Step 7.6 + Task 8 Step 8.3 |
| 措辞 | 「sign off / 用户已批准」→ 「与用户口径对齐(brainstorming AskUserQuestion)」 | Spec §5.2.E §10 + Plan Task 7 Step 7.6 + PR body |

**v3 review(P1-1 + P2-1 ~ P2-3):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v3 P1-1 refreshMe best-effort 与「立即同步」硬验收冲突** | AuthContext 加同步方法 `updateUserProfile(patch)`;ProfileFormSection.handleSubmit 第 2 步本地 patch(瞬时,不依赖网络),第 4 步 `void refreshMe()` 后台校准 best-effort。验收的「立即同步」改为由 `updateUserProfile` 保证,与 `refreshMe` 解耦 | Spec §5.2.F + §5.1.B 行为顺序 + Plan Task 2 Step 2.1/2.2 + Plan Task 4 handleSubmit |
| v3 P2-1 Spec 风险表残留「用户已显式批准」 | §7 改为「与用户在 brainstorming AskUserQuestion 中口径对齐」 | Spec §7 风险表 |
| v3 P2-2 settings 失败态 QA 顺序不严谨 | 改成「Block URL → navigate away + return → 错误分支出现 → 此时才有重试按钮 → unblock → 点重试」 | Plan Step 7.6 + Step 8.3 |
| v3 P2-3 v2/v2.1 标注混用 | 全文档统一为 v2.2(Plan 标题 + PR body + Execution Handoff + Spec 修订摘要) | 全文 |

**v4 review(P1-1 + P1-2 + P2-1 + P2-2):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v4 P1-1 refreshMe 过期响应可能在 logout/切号后写回旧用户** | AuthProvider 加 `authEpochRef = useRef(0)`;login/logout 都递增;refreshMe 启动时记 epoch,setUser 前检查 epoch + `setUser((prev) => prev ? ... : prev)` 双重 guard。`Step 2.6` 手测描述用 Slow 3G + 立即 logout 验证 stale 响应不复活旧用户 | Plan Task 2 Step 2.2-2.4 + Step 2.6 |
| **v4 P1-2 DropdownMenu 同步打开 Dialog 触发 Radix scroll-lock 竞态** | onSelect 改为 `setTimeout(() => setAccountDialogOpen(true), 0)` defer 一 tick,沿用 `my-skills/page.tsx:796-820` 仓库现有 workaround。Step 8.4 加「body pointer-events 不残留」+「反复开关 3-5 次」验证 | Plan Step 6.3 + Spec §5.2.D + Plan Step 8.4 |
| v4 P2-1 refreshMe 旧口径多处残留 | 全文档(Architecture / Step 8.2 QA / PR body)统一显式提 `updateUserProfile` 提供立即同步,`refreshMe` 只是 best-effort 校准 | Plan 顶部 Architecture + Step 8.2 + PR body + Spec §2 目标 + §10 验收 |
| v4 P2-2 清空字段标题误导 + 归因错 | Spec §2 非目标标题反向为「不支持清空」;归因改为前端 `displayName \|\| undefined` / `email \|\| undefined` 省略空字符串(后端实际接受空字符串但 UI 不发);PR body 同步 | Spec §2 非目标 + Plan PR body Known limitations |

**v5 review(P1-1 + P2-1 + P2-2):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v5 P1-1 refreshMe epoch check 太早,json() 延迟期间切号仍可写回 A 的 stale data** | 把 epoch + user_id 双重 check 移到 `setUser((prev) => {...})` updater 函数体内 — updater 在 React commit 时才跑,能拿到最新 React state。`user_id` check 是切号竞态的真正护栏(epoch 还没递增时也能挡住) | Plan Task 2 Step 2.4 setUser updater |
| v5 P1-1 Step 2.6 验证不能可靠覆盖 json() 延迟窗口 | 用 DevTools Console monkey-patch `Response.prototype.json` 让 /auth/me json() 延迟 6 秒。提供 2 个确定性场景:① logout 期间 ② 切号期间(A 保存 → 立即 logout + login B → A 的 json() 延迟到达) | Plan Step 2.6 完整脚本 |
| v5 P2-1 refreshMe 旧口径残留(AccountDialog 说明 / standard QA / chat_first QA / PR 摘要 / Spec standard 验收) | 全部统一为「`updateUserProfile` 本地 patch 保证立即同步,`refreshMe` 是后台 best-effort 校准」,不再说「refreshMe 已生效 / 顺带修」 | Plan AccountDialog 说明 + Step 7.6 + Step 8.2 + PR 摘要 + Spec §10 standard 验收 |
| v5 P2-2 Spec 架构图 + 数据流残留旧 Dialog 打开表达 | `setAccountDialogOpen(true)` / `onClick` → `onSelect → setTimeout(() => setAccountDialogOpen(true), 0)`,与 §5.2.D + Plan Step 6.3 一致 | Spec §4 架构图 + §6.1 数据流 |

**v6 review(P1-1 + P2-1 + P2-2):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v6 P1-1 updateUserProfile 缺 user_id guard,updateMe 慢返回 + 切号期间会把 A 的 patch 写到 B context** | 接口改为 `updateUserProfile(expectedUserId, patch)`;实现 `setUser((prev) => prev && prev.user_id === expectedUserId ? {...prev, ...patch} : prev)`;ProfileFormSection.handleSubmit 用 `updateMe()` 返回的 `result.user_id` 调用。onSuccess result 类型补 `user_id`。Step 2.6 新增**测试 3**:patch PATCH /auth/me 延迟 6 秒,验证 expectedUserId guard 拦住 stale write | Plan Task 2 Step 2.1/2.4 + Task 4 Step 4.1 + Step 2.6 测试 3 + Spec §5.2.F + §5.1.B |
| v6 P2-1 Spec §5.2.F 仍写无 guard 的 setUser | §5.2.F 同步写完整 guard 代码 + inline 注释,实施者只看 Spec 也能写对 | Spec §5.2.F |
| v6 P2-2 PR body refresh guard 描述不够精确(只说 epoch) | PR body Summary 改为「`authEpochRef` + epoch 再次检查 + `prev.user_id === data.user_id` updater 内 check」+ 显式提 `updateUserProfile(result.user_id, ...)` 的 expectedUserId guard | Plan PR body Summary |

**v7 review(P1-1 + P1-2 + P2-1 + P2-2):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v7 P1-1 父级 setProfile 缺同源 guard** | AccountDialog (Plan Task 5) + settings (Plan Task 7) 的 ProfileFormSection onSuccess 回调里 `setProfile((prev) => prev && prev.user_id === result.user_id ? {...prev, ...} : prev)`,与 AuthContext guard 一致 | Plan Task 5 Step 5.2 + Task 7 Step 7.3 |
| **v7 P1-2 Step 2.6 测试 3 在 client-layout 双 Provider 结构下假阳性** | 拆为 **测试 3a 同 provider deterministic harness**(window.__authForTest 暴露 + user_id mismatch 直接调,真正测 guard 拦截)+ **测试 3b 完整路径 sanity**(显式声明可能假阳性,只作 smoke) | Plan Step 2.6 测试 3a + 3b |
| v7 P2-1 Spec §5.1.B props 未补 user_id | `onSuccess?: (result: { user_id, display_name, email }) => void` + 注释明确父级 MUST guard setProfile | Spec §5.1.B |
| v7 P2-2 摘要/说明残留旧签名 `updateUserProfile(patch)` | Spec §2 / Plan Architecture / Plan Task 2 目的 / Plan AccountDialog 说明 / Plan PR body 全部改为 `updateUserProfile(expectedUserId, patch)` 或实际调用 `updateUserProfile(result.user_id, ...)` | 上述五处 |

**v8 review(P1 + P2):**

| review 编号 | 解决方式 | 落地位置 |
|---|---|---|
| **v8 P1 测试 3a localStorage key 完全错(`auth.user_id` 不存在;且值非 JSON)** | harness 暴露多带 `user` 字段;Console 用 `window.__authForTest.user?.user_id` 拿当前 React state 里的 user_id,不依赖 localStorage。修正了「正确实现也测不过」的硬 bug | Plan Step 2.6 测试 3a Step A + C |
| **v8 P2 「git revert harness」描述太软,可能 commit 时遗漏** | 还原段写明「手动删 harness 块」+ rg gate;Step 2.7 commit 前**必须**跑 `rg "__authForTest" frontend/src/lib/auth-context.tsx` 期望无输出;harness 即便包在 dev-only branch 也不应进 git 历史 | Plan Step 2.6 还原 + Step 2.7 pre-commit gate |

---

## Execution Handoff

Plan v2.7 已完成,保存到 `tasks/chat-first-account-menu-password-change-plan-2026-05-24.md`。
