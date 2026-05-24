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
import { useBranding } from "@/lib/branding-context";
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
  const { branding } = useBranding();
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

  return (
    <>
      <Header breadcrumbs={[{ label: "个人设置" }]} />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <section className="relative overflow-hidden rounded-lg border border-border bg-card">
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

              <PageSectionCard
                title="安全设置"
                description="修改登录密码。当前仍采用旧密码校验 + 新密码确认的流程。"
              >
                <div className="space-y-5 px-6 py-6">
                  <PasswordFormSection showAlert={true} />
                </div>
              </PageSectionCard>
            </div>

            <div className="space-y-4">
              <Card className="gap-0">
                <CardHeader className="border-b border-border-faint">
                  <CardTitle>账户概览</CardTitle>
                  <CardDescription>右侧显示当前账户的核心状态，方便在保存前快速核对。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="flex items-center gap-3 rounded-lg border border-border-faint bg-secondary px-4 py-3">
                    <div className="flex size-10 items-center justify-center rounded-2xl bg-primary/10 text-primary">
                      <UserRound className="size-4.5" />
                    </div>
                    <div className="min-w-0">
                      <div className="text-sm font-medium text-foreground">
                        {profile?.display_name || authUser?.display_name || authUser?.username || "-"}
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
                        {profile?.email || "-"}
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
                <CardHeader className="border-b border-border-faint">
                  <CardTitle>关于系统</CardTitle>
                  <CardDescription>这里汇总账号身份、角色信息和常用说明。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">系统</div>
                    <div className="mt-1 text-sm font-medium text-foreground">{branding.app_name}</div>
                  </div>
                  <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">描述</div>
                    <div className="mt-1 text-sm leading-6 text-foreground">
                      {branding.app_subtitle || "AI 技能编排、知识增强、任务协同一体化平台"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">当前用户</div>
                    <div className="mt-1 text-sm font-medium text-foreground">
                      {profile?.display_name || authUser?.display_name || authUser?.username || "-"}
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
