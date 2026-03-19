"use client";

import { useEffect, useState } from "react";
import {
  type MeProfile,
  getMe,
  updateMe,
  changePassword,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

const ROLE_BADGE: Record<string, string> = {
  admin: "bg-red-100 text-red-700",
  member: "bg-blue-100 text-blue-700",
  viewer: "bg-zinc-100 text-zinc-700",
};

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "访客",
};

export default function SettingsPage(): JSX.Element {
  const { user: authUser } = useAuth();
  const [profile, setProfile] = useState<MeProfile | null>(null);
  const [loading, setLoading] = useState(true);

  // Profile edit state
  const [displayName, setDisplayName] = useState("");
  const [email, setEmail] = useState("");
  const [savingProfile, setSavingProfile] = useState(false);

  // Password change state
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
          : prev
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

  return (
    <>
      <Header breadcrumbs={[{ label: "个人中心" }]} />
      <Main>
        <div className="mx-auto max-w-2xl flex flex-col gap-6">
          {/* Profile Card */}
          <Card>
            <CardHeader>
              <CardTitle>个人信息</CardTitle>
              <CardDescription>查看和编辑你的个人资料</CardDescription>
            </CardHeader>
            <CardContent>
              {loading ? (
                <div className="space-y-4">
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-full" />
                  <Skeleton className="h-8 w-2/3" />
                </div>
              ) : (
                <form onSubmit={handleSaveProfile} className="space-y-4">
                  <div className="space-y-2">
                    <Label>用户名</Label>
                    <Input
                      value={profile?.username || ""}
                      disabled
                      className="bg-muted"
                    />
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
                  <div className="flex items-center gap-4">
                    <div className="space-y-1">
                      <Label>角色</Label>
                      <div>
                        <Badge
                          variant="secondary"
                          className={ROLE_BADGE[profile?.role || "member"] ?? ""}
                        >
                          {ROLE_LABEL[profile?.role || "member"] ?? profile?.role}
                        </Badge>
                      </div>
                    </div>
                    {profile?.department && (
                      <div className="space-y-1">
                        <Label>部门</Label>
                        <div>
                          <span className="text-sm text-muted-foreground">
                            {profile.department}
                          </span>
                        </div>
                      </div>
                    )}
                  </div>
                  <div className="flex justify-end">
                    <Button type="submit" disabled={savingProfile}>
                      {savingProfile && (
                        <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                      )}
                      保存修改
                    </Button>
                  </div>
                </form>
              )}
            </CardContent>
          </Card>

          <Separator />

          {/* Security Card */}
          <Card>
            <CardHeader>
              <CardTitle>安全设置</CardTitle>
              <CardDescription>修改登录密码</CardDescription>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleChangePassword} className="space-y-4">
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
                <div className="flex justify-end">
                  <Button type="submit" disabled={changingPwd}>
                    {changingPwd && (
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    )}
                    修改密码
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          <Separator />

          {/* About Card */}
          <Card>
            <CardHeader>
              <CardTitle>关于</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="space-y-2 text-sm">
                <div className="flex justify-between">
                  <span className="text-muted-foreground">系统</span>
                  <span className="font-medium">MedAI OS</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">描述</span>
                  <span>医疗智能体创建、管理、应用一体化平台</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-muted-foreground">当前用户</span>
                  <span>{authUser?.display_name || authUser?.username || "-"}</span>
                </div>
              </div>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}
