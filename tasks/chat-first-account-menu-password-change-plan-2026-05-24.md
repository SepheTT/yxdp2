# chat_first 用户账户菜单 + 自助修改密码 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Spec:** `tasks/chat-first-account-menu-password-change-2026-05-24.md`(commit `6e271d55`)

**Goal:** 给 access_profile=chat_first 的用户在 `/chat` 顶栏增加账户菜单与对话框,使其可以自助修改登录密码、display_name 与 email,不离开 `/chat` 路由。

**Architecture:** 后端零改动(API 已存在且 access_profile-agnostic)。前端抽出共享子组件 `<PasswordFormSection />` 与 `<ProfileFormSection />`,被 standard 用户的 `/settings` 页和 chat_first 用户的新 `<AccountDialog />` 共用,避免双份维护。`AccountDialog` 用 shadcn `<Dialog />` + `<Tabs />`,挂载在 `ChatShellHeader` 内、通过本地 state 控制开关 — 不触发路由变化,绕开 `auth-context` 的 chat_first 重定向。

**Tech Stack:** Next.js 14 (App Router) + React 18 + TypeScript + shadcn/ui + sonner toast(前端);FastAPI + bcrypt + pytest(后端)。

**Pre-existing limitation(本次不修):** `useAuth()` 没有 `refreshMe()` 方法,改 display_name 后 sidebar/header 显示的用户名不会自动同步,需要重登或硬刷新。本次保持与 `/settings` 现有行为一致,不引入新不一致。如果后续要修,作为独立 ticket。

---

## File Structure

**新增文件:**
- `frontend/src/components/account/PasswordFormSection.tsx` — 密码修改表单(自包含 state + submit)
- `frontend/src/components/account/ProfileFormSection.tsx` — 个人信息编辑表单(纯 controlled,从 props 接受初值)
- `frontend/src/components/account/AccountDialog.tsx` — Dialog + Tabs 容器,负责拉 getMe 提供给子组件
- `backend/tests/integration/test_chat_first_self_service.py` — chat_first 用户自助 API 集成测试

**修改文件:**
- `frontend/src/components/chat/ChatShellHeader.tsx` — chat_first 分支加菜单项 + 挂 Dialog
- `frontend/src/app/settings/page.tsx` — 用 ProfileFormSection / PasswordFormSection 替换内联表单逻辑

---

## Task 1: 后端集成测试 — chat_first 用户自助 API

**目的:** 在动前端之前用测试锁定后端契约,确保 chat_first 用户的密码与个人信息 API 行为符合预期。这些 API 已实现,测试应当全过;如果不过说明 spec 假设错了,要回去重新设计。

**Files:**
- Create: `backend/tests/integration/test_chat_first_self_service.py`

**Reference patterns:**
- 现有集成测试目录:`backend/tests/integration/` (见 `test_nl_authored_skill_publish.py` 等)
- 后端 endpoints:`backend/app/api/v1/auth.py:31-150`(login / get_me / update_me / change_password)
- 用户创建函数签名:`backend/app/services/auth_service.py:141-172`(`create_user(conn, *, username, password, role, ...)`)
- 测试运行命令:`PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v`(项目 CLAUDE.md 规定的命令)

- [ ] **Step 1.1: 看一个现有 integration test 文件确认 fixture/客户端模式**

Run:
```bash
ls backend/tests/integration/
head -80 backend/tests/integration/test_nl_authored_skill_publish.py
```

确认:
- 是否用 `unittest` 或 `pytest`(项目用 `unittest discover`,见 CLAUDE.md)
- 如何获取 DB 连接(可能是 fixture 或直接 `init_db()` 创建)
- 如何调 API(可能用 `TestClient(app)` 或直接调用 service 函数)

- [ ] **Step 1.2: 写测试文件骨架**

Create `backend/tests/integration/test_chat_first_self_service.py`:

```python
"""Chat_first user self-service: change password + update profile.

These tests verify that the existing /auth/change-password and /auth/me PATCH
endpoints work for users with access_profile='chat_first', and reject the
expected error cases. The backend has no access_profile check on these
endpoints; these tests lock that contract in.
"""

import os
import unittest

from fastapi.testclient import TestClient

from app.main import app
from app.core.database import get_db_connection, init_db
from app.services.auth_service import create_user, create_access_token


class ChatFirstSelfServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Ensure tables exist; mock LLM mode keeps the test self-contained.
        os.environ.setdefault("LLM_MOCK_MODE", "true")
        init_db()
        cls.client = TestClient(app)

    def setUp(self):
        # Create a fresh chat_first user per test.
        self.username = f"cf_user_{os.urandom(4).hex()}"
        self.old_password = "OldPwd!234"
        with get_db_connection() as conn:
            self.user_id = create_user(
                conn,
                username=self.username,
                password=self.old_password,
                role="member",
                access_profile="chat_first",
                display_name="ChatFirst Tester",
                email=f"{self.username}@example.com",
            )
        self.token = create_access_token(
            user_id=self.user_id,
            role="member",
            display_name="ChatFirst Tester",
        )
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_chat_first_user_can_change_own_password(self):
        new_password = "NewPwd!5678"
        # 1) Change password succeeds.
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": self.old_password, "new_password": new_password},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)

        # 2) Logging in with the OLD password fails.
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

    def test_change_password_rejects_wrong_old(self):
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": "wrong-old", "new_password": "NewPwd!5678"},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("incorrect current password", r.text)

    def test_chat_first_user_can_update_own_profile(self):
        r = self.client.patch(
            "/api/v1/auth/me",
            json={"display_name": "Updated Name", "email": f"updated_{self.username}@example.com"},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json().get("data", r.json())
        self.assertEqual(data["display_name"], "Updated Name")
        self.assertEqual(data["email"], f"updated_{self.username}@example.com")

        # Read-back via /auth/me reflects the change.
        r2 = self.client.get("/api/v1/auth/me", headers=self.headers)
        self.assertEqual(r2.status_code, 200, r2.text)
        me = r2.json().get("data", r2.json())
        self.assertEqual(me["display_name"], "Updated Name")

    def test_update_profile_email_unique_violation(self):
        # Create a second user with a known email.
        other_username = f"other_{os.urandom(4).hex()}"
        other_email = f"taken_{other_username}@example.com"
        with get_db_connection() as conn:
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

- [ ] **Step 1.3: 跑测试,验证 4 个用例全过**

Run:
```bash
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v
```

Expected: `Ran 4 tests in X.Xs — OK`

**若任何测试失败:**
- Step 1.2 里 `create_user` 的 keyword 顺序与现有签名不一致:打开 `backend/app/services/auth_service.py:141` 核对真实签名后修正
- `create_access_token` 不是这个名字:`grep -n "def create_access_token\|def create_token\|jwt" backend/app/services/auth_service.py`
- API 路径不是 `/api/v1/auth/...`:在 `backend/app/main.py` 找 `app.include_router` 处确认 prefix
- 响应包 `{"data": ...}` 包裹:看 `from app.utils.responses import ok`(或类似)的实际格式
- 修正后再跑直到 OK

- [ ] **Step 1.4: Commit**

```bash
git add backend/tests/integration/test_chat_first_self_service.py
git commit -m "test: lock backend contract for chat_first self-service (password + profile)"
```

---

## Task 2: 新建 `<PasswordFormSection />`

**目的:** 把密码修改的核心表单与提交逻辑独立成可复用组件。本任务不动 settings/page.tsx,只新增组件。

**Files:**
- Create: `frontend/src/components/account/PasswordFormSection.tsx`

**Reference patterns:**
- 现有内联实现:`frontend/src/app/settings/page.tsx:65-68`(state)+ `:109-131`(handler)+ `:300-371`(JSX)
- API client:`frontend/src/lib/api.ts:6399`(`changePassword(oldPassword, newPassword)`)
- 用到的 shadcn 组件:`@/components/ui/{button,input,label,badge,alert}`
- toast:`from "sonner"`,`toast.success/error(msg)`

- [ ] **Step 2.1: 确认 components 目录约定**

Run:
```bash
ls frontend/src/components/
```

Expected: 看到 `chat/`、`layout/`、`shared/`、`ui/` 等目录。新建 `account/` 与项目惯例一致。

- [ ] **Step 2.2: 创建文件**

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

- [ ] **Step 2.3: 验证 TypeScript 编译通过**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | head -30
```

Expected: 无新增错误(若有 pre-existing 错误是 OK 的,只关注本次新增文件的错误)。

**若报错:**
- `Badge variant` 不被接受:打开 `frontend/src/components/ui/badge.tsx`,查 `cva` 的 `variants.variant` 字段实际定义,把超出范围的 variant 名改为现有的(例:`warning`→`outline`)
- import 路径错误:确认 tsconfig 的 path alias `@/components/...`

- [ ] **Step 2.4: Commit**

```bash
git add frontend/src/components/account/PasswordFormSection.tsx
git commit -m "feat(account): add shared PasswordFormSection component"
```

---

## Task 3: 新建 `<ProfileFormSection />`

**目的:** 把个人信息编辑表单独立成 controlled 子组件。本任务不动 settings/page.tsx,只新增组件。

**Files:**
- Create: `frontend/src/components/account/ProfileFormSection.tsx`

**Reference patterns:**
- 现有内联实现:`frontend/src/app/settings/page.tsx:61-63`(state)+ `:88-107`(handler)+ `:209-282`(JSX)
- API:`frontend/src/lib/api.ts:6387-6397`(`updateMe({display_name?, email?})`)

- [ ] **Step 3.1: 创建文件**

Create `frontend/src/components/account/ProfileFormSection.tsx`:

```tsx
"use client";

import { useEffect, useMemo, useState } from "react";
import { Loader2 } from "lucide-react";
import { updateMe } from "@/lib/api";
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
  /** Called after a successful save. Parent uses this to refresh its own snapshot. */
  onSuccess?: (result: {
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
      const result = await updateMe({
        display_name: displayName || undefined,
        email: email || undefined,
      });
      toast.success("个人信息已更新");
      onSuccess?.({
        display_name: result.display_name,
        email: result.email,
      });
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

- [ ] **Step 3.2: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "ProfileFormSection|account/" | head -10
```

Expected: 空或无错。

- [ ] **Step 3.3: Commit**

```bash
git add frontend/src/components/account/ProfileFormSection.tsx
git commit -m "feat(account): add shared ProfileFormSection component"
```

---

## Task 4: 新建 `<AccountDialog />`

**目的:** 组合两个子组件,作为 Dialog + Tabs 容器,供 ChatShellHeader 调用。

**Files:**
- Create: `frontend/src/components/account/AccountDialog.tsx`

**Reference patterns:**
- shadcn Dialog:`frontend/src/components/ui/dialog.tsx`
- shadcn Tabs:`frontend/src/components/ui/tabs.tsx`
- API:`getMe()` 返回 `MeProfile`(看 `frontend/src/lib/api.ts:6318+` 的类型定义)

- [ ] **Step 4.1: 确认 MeProfile 的字段**

Run:
```bash
sed -n '6315,6340p' frontend/src/lib/api.ts
```

Expected: 看到 `export type MeProfile = { user_id, username, display_name, email, role, department, created_at, ... }`。如果字段名与下面用的不同,在 Step 4.2 里同步改。

- [ ] **Step 4.2: 创建文件**

Create `frontend/src/components/account/AccountDialog.tsx`:

```tsx
"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { getMe, type MeProfile } from "@/lib/api";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";
import { ProfileFormSection } from "./ProfileFormSection";
import { PasswordFormSection } from "./PasswordFormSection";

interface AccountDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}

export function AccountDialog({ open, onOpenChange }: AccountDialogProps): JSX.Element {
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) {
      return;
    }
    let cancelled = false;
    setLoading(true);
    getMe()
      .then((data) => {
        if (!cancelled) {
          setProfile(data);
        }
      })
      .catch((error) => {
        if (!cancelled) {
          toast.error(error instanceof Error ? error.message : "加载个人信息失败");
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
        }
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

        {loading || !profile ? (
          <div className="flex items-center justify-center py-12">
            <Loader2 className="size-6 animate-spin text-muted-foreground" />
          </div>
        ) : (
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
                  setProfile((prev) =>
                    prev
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
- `getMe()` 在 dialog 打开时拉一次,这样能拿到 email(`useAuth().user` 不含 email)
- ProfileFormSection 的 `onSuccess` 把 dialog 本地的 `profile` 同步,确保第二次打开 Tab 时显示更新后的值(在 dialog 不重新挂载的情况下)
- **Pre-existing 限制**:即便如此,sidebar/header 显示的 display_name 仍不会同步(`useAuth().user` 未刷新)。这是 known limitation,见 plan 顶部说明

- [ ] **Step 4.3: 确认 Tabs 组件存在**

Run:
```bash
test -f frontend/src/components/ui/tabs.tsx && echo "tabs.tsx exists" || echo "MISSING - need shadcn install"
```

Expected: `tabs.tsx exists`(已在 Step 1 准备时确认过,这一步是 sanity check)

- [ ] **Step 4.4: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "AccountDialog|account/" | head -10
```

Expected: 空或无错。

- [ ] **Step 4.5: Commit**

```bash
git add frontend/src/components/account/AccountDialog.tsx
git commit -m "feat(account): add AccountDialog with profile + security tabs"
```

---

## Task 5: 修改 `ChatShellHeader` — chat_first 分支加菜单项 + 挂 Dialog

**目的:** 让 chat_first 用户在 `/chat` 顶栏的用户菜单里看到「账户设置」,点击后打开 AccountDialog。

**Files:**
- Modify: `frontend/src/components/chat/ChatShellHeader.tsx`

**Reference:**
- 文件当前内容已在 plan 上下文,关键位置:
  - `ChatShellHeader.tsx:1` — imports(用 `lucide-react` 拿 `Settings` icon)
  - `ChatShellHeader.tsx:27` — function 开头
  - `ChatShellHeader.tsx:70-94` — `isChatFirst` 分支(目前直通到退出登录)

- [ ] **Step 5.1: 改 imports — 加 useState + AccountDialog 引用**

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

- [ ] **Step 5.2: 在函数内加 dialog state**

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

- [ ] **Step 5.3: 在 isChatFirst 分支添加「账户设置」菜单项**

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
                  <DropdownMenuItem onSelect={() => setAccountDialogOpen(true)}>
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

**说明:**
- 用 `onSelect`(DropdownMenu 推荐)而非 `onClick`,因为 `onSelect` 会在菜单关闭后才触发,避免与 Dialog 打开动画冲突
- 加在 isChatFirst 分支里,放在用户信息卡和退出登录之间,顺序自然

- [ ] **Step 5.4: 在 header 末尾挂载 AccountDialog**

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

- [ ] **Step 5.5: 验证 TypeScript 编译**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep -E "ChatShellHeader|account" | head -10
```

Expected: 空。

- [ ] **Step 5.6: 启动 dev server 手测 chat_first 用户路径**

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

- [ ] **Step 5.7: Commit**

```bash
git add frontend/src/components/chat/ChatShellHeader.tsx
git commit -m "feat(chat): add account dialog entry point for chat_first users"
```

---

## Task 6: 重构 `settings/page.tsx` 使用共享子组件

**目的:** 让 standard 用户的 `/settings` 页面与 chat_first 用户的 AccountDialog 走同一份表单逻辑,避免双份维护。standard 用户**视觉与行为不应有可察觉差异**。

**Files:**
- Modify: `frontend/src/app/settings/page.tsx`

**Approach:** 替换"个人信息"卡的 `<form>` 为 `<ProfileFormSection />`,替换"安全设置"卡的 `<form>` 为 `<PasswordFormSection showAlert={true} />`。原有的 PageSectionCard 外壳、侧边的 Card 概览、3 张装饰性 grid 卡片(部门 / 创建时间 / 当前展示身份)保持不变。

- [ ] **Step 6.1: 修改 imports**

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
import { roleBadgeVariant } from "@/lib/badge-styles";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { ProfileFormSection } from "@/components/account/ProfileFormSection";
import { PasswordFormSection } from "@/components/account/PasswordFormSection";
```

**说明:** 移除 `useMemo`、`Loader2`、`ShieldCheck`、`changePassword`、`updateMe`、`Button`、`Input`、`Label` — 全都搬到子组件了。

- [ ] **Step 6.2: 删掉表单 state 与 handlers,只保留 profile 拉取**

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

  useEffect(() => {
    void loadProfile();
  }, []);

  async function loadProfile(): Promise<void> {
    setLoading(true);
    try {
      const data = await getMe();
      setProfile(data);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载个人信息失败");
    } finally {
      setLoading(false);
    }
  }

  const currentRole = profile?.role || authUser?.role || "member";
```

- [ ] **Step 6.3: 替换"个人信息"卡的 form 内容**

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
                  {loading || !profile ? (
                    <div className="space-y-4">
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-10 w-full" />
                      <Skeleton className="h-32 w-full" />
                    </div>
                  ) : (
                    <div className="space-y-6">
                      <ProfileFormSection
                        initialDisplayName={profile.display_name ?? ""}
                        initialEmail={profile.email ?? ""}
                        username={profile.username}
                        role={profile.role}
                        onSuccess={(result) => {
                          setProfile((prev) =>
                            prev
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

**说明:**
- 删掉 `action={profileDirty ? ... : ...}` 因为 dirty 状态在子组件内部,settings 页面拿不到。这是 known 视觉差异:**保存按钮上方的"有未保存修改 / 已同步"badge 消失**。这是为了换 DRY 付出的小代价。如果觉得不能接受,Step 6.3 可以改为不抽 ProfileFormSection,只抽 PasswordFormSection。
- 3 张 grid 卡片从子组件外面渲染,因为它们用 `profile` 数据(部门、创建时间),不属于表单内容

- [ ] **Step 6.4: 替换"安全设置"卡的 form 内容**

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

- [ ] **Step 6.5: 删未使用的 import 与变量(防 lint 报错)**

Run:
```bash
cd frontend && npx tsc --noEmit 2>&1 | grep "settings/page" | head -20
```

如果有 "is declared but its value is never read" 之类的警告,把对应 import 移除。常见要清:
- `useMemo`、`Loader2`、`ShieldCheck`、`changePassword`、`updateMe`、`Button`、`Input`、`Label` — Step 6.1 已删
- `currentRole` 若 unused — 检查"账户概览"卡是否还在用

确保还在用的:
- `MeProfile`(profile state 类型)
- `getMe`(loadProfile 仍用)
- `Badge`、`roleBadgeVariant`(侧边账户概览卡仍用)
- `Alert/AlertDescription/AlertTitle`(底部两个 Alert 仍用)
- `Card/CardContent/CardDescription/CardHeader/CardTitle`(账户概览卡)
- `Skeleton`(loading 占位)
- `formatDateTime`(创建时间格式化)
- `BadgeCheck/Building2/CalendarDays/KeyRound/Mail/Sparkles/UserRound`(侧边卡 icons)

- [ ] **Step 6.6: 启动 dev server 回归 standard 用户**

Run:
```bash
cd frontend && npm run dev
```

用 admin 账号(admin/admin123,access_profile=standard)登录:
- [ ] Sidebar 用户菜单点「个人设置」→ 跳 `/settings` ✓
- [ ] 个人信息卡显示 username/role(只读)+ display_name/email 输入框,初值正确 ✓
- [ ] 修改 display_name → 点「保存修改」→ toast「个人信息已更新」✓
- [ ] 安全设置卡显示 Alert + 三个密码输入框 + 状态 Badge + 修改密码按钮 ✓
- [ ] 改密码:旧/新/确认输入 → 点「修改密码」→ toast「密码已修改」表单清空 ✓
- [ ] 旧密码输错 → toast 显示后端返回的错误信息 ✓
- [ ] 侧边账户概览卡、关于系统卡、两个使用建议 Alert 都还在 ✓

**视觉允许的差异(plan 已声明):**
- 个人信息卡右上角不再有「有未保存修改 / 已同步」Badge
- 安全设置卡右上角不再有「至少 6 个字符 / 长度不足 / ...」Badge,改为出现在表单内的 footer
- 安全设置卡里"当前状态 / 最小长度 / 提交前检查"3 张冗余 grid 卡片消失

**不允许的差异(若出现说明有 bug):**
- 提交后未 toast、密码未真正修改、字段值未持久化
- 侧边账户概览卡或两个 Alert 消失
- 页面 crash 或白屏

- [ ] **Step 6.7: Commit**

```bash
git add frontend/src/app/settings/page.tsx
git commit -m "refactor(settings): reuse shared ProfileFormSection / PasswordFormSection"
```

---

## Task 7: chat_first 用户端到端手测 + 跨用户回归

**目的:** 在真实环境跑一遍 chat_first 用户的全路径,确认 spec §10 的所有验收项;再回归 standard 用户。

**Files:** 无代码改动,只手测 + 写 PR checklist。

**前置:**
- 后端在跑(uvicorn)
- 前端在跑(npm run dev)
- 数据库里有至少一个 access_profile=chat_first 的测试用户(若没有,admin 创建 username=`cf_qa`,password=`Cf!Qa2026`,role=`member`,access_profile=`chat_first`)
- 数据库里有 admin 用户(admin/admin123)

- [ ] **Step 7.1: chat_first 用户改密码全路径**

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

- [ ] **Step 7.2: chat_first 用户改 display_name/email**

仍用 `cf_qa` 登录(此时密码已是 `Cf!Qa2027`):
- [ ] 顶栏「账户设置」→ Dialog 默认「个人信息」Tab
- [ ] 改 display_name 为 `Chat First QA`、email 为 `cfqa+1@example.com` → 点「保存修改」
- [ ] toast「个人信息已更新」
- [ ] 切到「安全」再切回「个人信息」Tab → 表单显示更新后的 display_name(local snapshot 已刷新)
- [ ] **Known limitation 验证**:顶栏 DropdownMenuTrigger 上的用户名仍显示旧的 display_name(`useAuth().user` 未自动刷新)。这是 pre-existing 行为,不阻塞验收。

- [ ] **Step 7.3: chat_first 用户错误路径**

仍用 `cf_qa` 登录:
- [ ] 「安全」Tab 旧密码输错 → toast 显示错误信息(如「incorrect current password」或对应中文)
- [ ] 「安全」Tab 新密码长度 5 → 点提交 → toast「新密码至少 6 个字符」
- [ ] 「安全」Tab 新密码与确认不一致 → 点提交 → toast「两次输入的密码不一致」
- [ ] 「个人信息」Tab email 填一个已被其他用户占用的值 → 点保存 → toast 显示 409 错误信息

- [ ] **Step 7.4: chat_first 路由守卫不被对话框打破**

仍用 `cf_qa` 登录:
- [ ] 打开 Account Dialog 时,浏览器地址栏仍是 `/chat`(对话框不动 URL)
- [ ] 关闭 Dialog,地址栏仍是 `/chat`,无重定向
- [ ] 手动改地址为 `/settings` → 被强制弹回 `/chat`(原有路由守卫仍生效)

- [ ] **Step 7.5: standard 用户回归**

登出,用 admin/admin123 登录:
- [ ] 自动跳到工作台首页(不是 /chat)
- [ ] Sidebar 用户菜单点「个人设置」→ 跳 `/settings`
- [ ] `/settings` 页面渲染正常,无白屏/报错
- [ ] 完成 Step 6.6 列出的所有 standard 用户行为检查
- [ ] `/chat`(admin 也可以进)的顶栏看不到「账户设置」(因为 isChatFirst=false 走的是「个人设置」链接到 /settings)

- [ ] **Step 7.6: 后端测试再跑一次**

Run:
```bash
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_chat_first_self_service -v
```

Expected: `Ran 4 tests in X.Xs — OK`

- [ ] **Step 7.7: 整理 PR 说明并 push**

PR 描述包含:
- Spec link: `tasks/chat-first-account-menu-password-change-2026-05-24.md`
- Plan link: `tasks/chat-first-account-menu-password-change-plan-2026-05-24.md`
- 改动摘要:
  - 新增 3 个共享组件(`AccountDialog` + `PasswordFormSection` + `ProfileFormSection`)
  - `ChatShellHeader` chat_first 分支加菜单项
  - `/settings` 页面重构为引用共享子组件
  - 后端集成测试 4 个用例
- Known limitation:改 display_name 后 sidebar/header 不自动同步(pre-existing,与 standard 用户行为一致)
- 测试:Task 1 (后端 4 用例)+ Task 7 (手测 chat_first + standard 回归)

```bash
git push -u origin <branch-name>
gh pr create --title "feat(account): self-service password change for chat_first users" --body "$(cat <<'EOF'
## Summary
- Adds account dialog (profile + security tabs) to ChatShellHeader so chat_first users can change their own password and edit display_name/email without leaving /chat
- Extracts shared `<ProfileFormSection />` and `<PasswordFormSection />` so /settings page and AccountDialog share one source of truth
- Backend: zero changes (APIs already access_profile-agnostic); adds 4 integration tests locking the contract

## Test plan
- [x] Backend `test_chat_first_self_service.py` 4 cases pass
- [x] chat_first user changes own password end-to-end (login with new password works, old fails)
- [x] chat_first user updates display_name and email
- [x] chat_first user error paths (wrong old password, password mismatch, duplicate email)
- [x] standard user `/settings` regression (visual + behavior)
- [x] chat_first route guard still bounces /settings → /chat

## Known limitation
- Changing display_name does not auto-sync the sidebar/header username display until next login (pre-existing; `useAuth()` has no `refreshMe()`). Same behavior as standard user on `/settings`.

## Spec / Plan
- Spec: tasks/chat-first-account-menu-password-change-2026-05-24.md
- Plan: tasks/chat-first-account-menu-password-change-plan-2026-05-24.md
EOF
)"
```

---

## Self-Review

### 1. Spec coverage
| Spec 节 | 对应 Task | OK |
|---|---|---|
| §5.1.A AccountDialog | Task 4 | ✓ |
| §5.1.B ProfileFormSection | Task 3 | ✓ |
| §5.1.C PasswordFormSection | Task 2 | ✓ |
| §5.2.D ChatShellHeader 改动 | Task 5 | ✓ |
| §5.2.E settings 重构 | Task 6 | ✓ |
| §5.3 后端零改动验证 | Task 1 (contract test) | ✓ |
| §5.4 后端 4 用例 | Task 1 (4 cases) | ✓ |
| §5.4 前端手测 QA 表 | Task 7 | ✓ |
| §10 验收项 1-7 | Task 7 Step 7.1-7.6 | ✓ |

### 2. Placeholder scan
- 无 TBD / TODO / "implement later"
- 所有代码块完整
- 所有 commit message 完整

### 3. Type consistency
- `MeProfile` 字段名(display_name, email, role, username, department, created_at)在 Task 3/4/6 间一致
- `PasswordFormSection` props (`showAlert?: boolean; onSuccess?: () => void`) — Task 2 定义,Task 4 与 Task 6 都不传 `onSuccess`,Task 6 传 `showAlert={true}`,Task 4 传 `showAlert={false}` ✓
- `ProfileFormSection` props (`initialDisplayName, initialEmail, username, role, onSuccess?`) — Task 3 定义,Task 4 与 Task 6 都传完整 4 + 可选 onSuccess ✓
- `AccountDialog` props (`open, onOpenChange`) — Task 4 定义,Task 5 传完整 ✓
- `changePassword(oldPassword, newPassword)` 签名来自 api.ts:6399,Task 2 调用一致 ✓
- `updateMe({display_name?, email?})` 签名来自 api.ts:6387,Task 3 调用一致 ✓
- 后端 API 路径:Task 1 用 `/api/v1/auth/change-password` 与 `/api/v1/auth/me`(PATCH),与后端 router prefix 一致(Step 1.3 已 fallback 说明)

---

## Execution Handoff

Plan 已完成,保存到 `tasks/chat-first-account-menu-password-change-plan-2026-05-24.md`。
