"use client";

import { useEffect, useState } from "react";
import { type MeProfile, getMe } from "@/lib/api";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { ProfileFormSection } from "@/components/account/ProfileFormSection";
import { PasswordFormSection } from "@/components/account/PasswordFormSection";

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


  return (
    <>
      <Header />
      <Main>
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <PageHeader title="个人设置" />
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

                  <div className="grid gap-3 md:grid-cols-2">
                    <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
                      <div className="text-badge text-muted-foreground">部门</div>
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

                  </div>
                </div>
              )}
            </div>
          </PageSectionCard>

          <PageSectionCard
            title="修改密码"
          >
            <div className="space-y-5 px-6 py-6">
              <PasswordFormSection />
            </div>
          </PageSectionCard>
        </div>
      </Main>
    </>
  );
}
