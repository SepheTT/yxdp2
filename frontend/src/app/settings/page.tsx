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
import { useBranding, workstationName } from "@/lib/branding-context";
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
        <div className="flex w-full flex-col gap-4">
          <section className="clinical-page-heading">
            <div><h1>个人设置</h1><p className="mt-2 text-sm text-muted-foreground">维护个人资料、登录密码与账户信息</p></div>
            {profile?.role ? <Badge variant={roleBadgeVariant(profile.role)}>{ROLE_LABEL[profile.role] ?? profile.role}</Badge> : null}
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
                        <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">科室</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {profile.department || "未设置"}
                          </div>
                        </div>
                        <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                          <div className="text-badge text-muted-foreground">账号创建时间</div>
                          <div className="mt-1 text-sm font-medium text-foreground">
                            {formatDateTime(profile.created_at)}
                          </div>
                        </div>
                        <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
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
                description="修改密码时需核对原密码并确认新密码。"
              >
                <div className="space-y-5 px-6 py-6">
                  <PasswordFormSection showAlert={true} />
                </div>
              </PageSectionCard>
            </div>

            <div className="space-y-4">
              <Card className="gap-0">
                <CardHeader className="border-b border-faint">
                  <CardTitle>关于系统</CardTitle>
                  <CardDescription>这里汇总账号身份、角色信息和常用说明。</CardDescription>
                </CardHeader>
                <CardContent className="space-y-3 px-6 py-4">
                  <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">系统</div>
                    <div className="mt-1 text-sm font-medium text-foreground">{workstationName(branding.app_name)}</div>
                  </div>
                  <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">描述</div>
                    <div className="mt-1 text-sm leading-6 text-foreground">
                      {branding.app_subtitle || "AI 技能编排、知识增强、任务协同一体化平台"}
                    </div>
                  </div>
                  <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                    <div className="text-badge text-muted-foreground">当前用户</div>
                    <div className="mt-1 text-sm font-medium text-foreground">
                      {profile?.display_name || authUser?.display_name || authUser?.username || "-"}
                    </div>
                  </div>
                </CardContent>
              </Card>

            </div>
          </div>
        </div>
      </Main>
    </>
  );
}
