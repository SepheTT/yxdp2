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

const ROLE_LABEL: Record<string, string> = {
  admin: "管理员",
  member: "成员",
  viewer: "访客",
};

function formatDateTime(value?: string | null): string {
  if (!value) {
    return "-";
  }
  try {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    return date.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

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

  return (
    <>
      <Header breadcrumbs={[{ label: "个人设置" }]} />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <section className="relative overflow-hidden rounded-[10px] border border-border bg-card">
            <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.15),transparent_34%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]" />
            <div className="relative flex flex-col gap-5 px-6 py-7 sm:px-8">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="info">Settings</Badge>
                <Badge variant="secondary">资料与密码设置</Badge>
                {profile?.role ? (
                  <Badge variant={roleBadgeVariant(profile.role)}>
                    {ROLE_LABEL[profile.role] ?? profile.role}
                  </Badge>
                ) : null}
              </div>

              <div className="space-y-2">
                <h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">
                  管理个人资料、登录密码与账户信息
                </h1>
                <p className="max-w-[68ch] text-sm leading-7 text-muted-foreground">
                  在这里更新个人资料、修改登录密码，并查看当前账户的角色和基本信息。
                </p>
              </div>
            </div>
          </section>

          <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_320px]">
            <div className="space-y-6">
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
                            className="bg-muted/60"
                          />
                        </div>

                        <div className="space-y-2">
                          <Label>角色</Label>
                          <div className="flex h-10 items-center rounded-md border border-border bg-muted/20 px-3">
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
                        <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                          <div className="text-[11px] text-muted-foreground">部门</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {profile?.department || "未设置"}
                          </div>
                        </div>
                        <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                          <div className="text-[11px] text-muted-foreground">账号创建时间</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {formatDateTime(profile?.created_at)}
                          </div>
                        </div>
                        <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                          <div className="text-[11px] text-muted-foreground">当前展示身份</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {displayName || profile?.username || "-"}
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/80 pt-4">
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
                      <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                        <div className="text-[11px] text-muted-foreground">当前状态</div>
                        <div className="mt-1 text-sm font-medium text-foreground">{passwordStatus.text}</div>
                      </div>
                      <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                        <div className="text-[11px] text-muted-foreground">最小长度</div>
                        <div className="mt-1 text-sm font-medium text-foreground">6 个字符</div>
                      </div>
                      <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                        <div className="text-[11px] text-muted-foreground">提交前检查</div>
                        <div className="mt-1 text-sm font-medium text-foreground">
                          {passwordReady ? "已满足条件" : "请完成填写"}
                        </div>
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border/80 pt-4">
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
            </div>

            <div className="space-y-4">
              <Card className="gap-0">
                <CardHeader className="border-b border-border/80">
                  <CardTitle>账户概览</CardTitle>
                  <CardDescription>右侧显示当前账户的核心状态，方便在保存前快速核对。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="flex items-center gap-3 rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                    <div className="flex size-10 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                      <UserRound className="size-4.5" />
                    </div>
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-foreground">
                        {displayName || profile?.display_name || authUser?.display_name || authUser?.username || "-"}
                      </div>
                      <div className="text-xs text-muted-foreground">
                        @{profile?.username || authUser?.username || "-"}
                      </div>
                    </div>
                  </div>

                  <div className="space-y-3">
                    <div className="flex items-center gap-2 text-sm">
                      <BadgeCheck className="size-4 text-primary" />
                      <span className="text-muted-foreground">角色</span>
                      <Badge variant={roleBadgeVariant(currentRole)} className="ml-auto">
                        {ROLE_LABEL[currentRole] ?? currentRole}
                      </Badge>
                    </div>
                    <div className="flex items-center gap-2 text-sm">
                      <Mail className="size-4 text-primary" />
                      <span className="text-muted-foreground">邮箱</span>
                      <span className="ml-auto max-w-[180px] truncate text-foreground">
                        {email || profile?.email || "-"}
                      </span>
                    </div>
                    <div className="flex items-center gap-2 text-sm">
                      <Building2 className="size-4 text-primary" />
                      <span className="text-muted-foreground">部门</span>
                      <span className="ml-auto text-foreground">{profile?.department || "未设置"}</span>
                    </div>
                    <div className="flex items-center gap-2 text-sm">
                      <CalendarDays className="size-4 text-primary" />
                      <span className="text-muted-foreground">创建时间</span>
                      <span className="ml-auto text-foreground">{formatDateTime(profile?.created_at)}</span>
                    </div>
                  </div>
                </CardContent>
              </Card>

              <Card className="gap-0">
                <CardHeader className="border-b border-border/80">
                  <CardTitle>关于系统</CardTitle>
                  <CardDescription>这里汇总账号身份、角色信息和常用说明。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                    <div className="text-[11px] text-muted-foreground">系统</div>
                    <div className="mt-1 text-sm font-medium text-foreground">MedAI OS</div>
                  </div>
                  <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                    <div className="text-[11px] text-muted-foreground">描述</div>
                    <div className="mt-1 text-sm leading-6 text-foreground">
                      AI 技能编排、知识增强、任务协同一体化平台
                    </div>
                  </div>
                  <div className="rounded-[10px] border border-border/80 bg-muted/15 px-4 py-3">
                    <div className="text-[11px] text-muted-foreground">当前用户</div>
                    <div className="mt-1 text-sm font-medium text-foreground">
                      {displayName || authUser?.display_name || authUser?.username || "-"}
                    </div>
                  </div>
                </CardContent>
              </Card>

              <Alert>
                <Sparkles className="h-4 w-4" />
                <AlertTitle>使用建议</AlertTitle>
                <AlertDescription>
                  先保存个人资料，再修改密码。这样即使密码修改失败，也不会影响资料字段的提交结果。
                </AlertDescription>
              </Alert>

              <Alert>
                <KeyRound className="h-4 w-4" />
                <AlertTitle>账户功能</AlertTitle>
                <AlertDescription>
                  这里可以维护个人资料与登录密码；如需更多账户配置，请联系管理员协助处理。
                </AlertDescription>
              </Alert>
            </div>
          </div>
        </div>
      </Main>
    </>
  );
}
