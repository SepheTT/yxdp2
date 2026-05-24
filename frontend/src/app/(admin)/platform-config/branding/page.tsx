"use client";

import { useCallback, useEffect, useState, type ChangeEvent } from "react";
import { useRouter } from "next/navigation";
import { ImageIcon, Loader2, Save, Upload } from "lucide-react";
import { toast } from "sonner";

import {
  getPlatformBranding,
  updatePlatformBranding,
  uploadPlatformLoginLogo,
  type PlatformBranding,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { useBranding } from "@/lib/branding-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";

export default function BrandingConfigPage() {
  const { user } = useAuth();
  const { refreshBranding } = useBranding();
  const router = useRouter();
  const [branding, setBranding] = useState<PlatformBranding | null>(null);
  const [appName, setAppName] = useState("");
  const [appSubtitle, setAppSubtitle] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);

  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  const loadBranding = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getPlatformBranding();
      setBranding(data);
      setAppName(data.app_name);
      setAppSubtitle(data.app_subtitle);
    } catch {
      toast.error("加载品牌配置失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (user?.role === "admin") {
      void loadBranding();
    }
  }, [loadBranding, user?.role]);

  async function handleSave() {
    const normalizedName = appName.trim();
    if (!normalizedName) {
      toast.error("系统名称不能为空");
      return;
    }
    setSaving(true);
    try {
      const data = await updatePlatformBranding({
        app_name: normalizedName,
        app_subtitle: appSubtitle,
      });
      setBranding(data);
      setAppName(data.app_name);
      setAppSubtitle(data.app_subtitle);
      await refreshBranding();
      toast.success("品牌配置已保存");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleLogoChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploading(true);
    try {
      const data = await uploadPlatformLoginLogo(file);
      setBranding(data);
      await refreshBranding();
      toast.success("登录页 Logo 已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "上传失败");
    } finally {
      setUploading(false);
    }
  }

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">品牌与登录页</h1>
          <span className="text-sm text-muted-foreground">平台配置</span>
        </div>
      </Header>
      <Main>
        <div className="grid max-w-4xl gap-4 lg:grid-cols-[minmax(0,1fr)_320px]">
          <PageSectionCard
            title="基础信息"
            description="配置系统名称和登录页副标题。"
            action={
              <Button onClick={handleSave} disabled={saving || loading}>
                {saving ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />}
                保存
              </Button>
            }
            contentClassName="space-y-5 px-6 py-5"
          >
            {loading ? (
              <div className="space-y-4">
                <Skeleton className="h-10 w-full" />
                <Skeleton className="h-10 w-full" />
              </div>
            ) : (
              <>
                <div className="space-y-2">
                  <Label htmlFor="app-name">系统名称</Label>
                  <Input
                    id="app-name"
                    value={appName}
                    onChange={(event) => setAppName(event.target.value)}
                    maxLength={80}
                    placeholder="MedAI OS"
                  />
                </div>
                <div className="space-y-2">
                  <Label htmlFor="app-subtitle">副标题</Label>
                  <Input
                    id="app-subtitle"
                    value={appSubtitle}
                    onChange={(event) => setAppSubtitle(event.target.value)}
                    maxLength={120}
                    placeholder="AI Skill Workspace"
                  />
                </div>
              </>
            )}
          </PageSectionCard>

          <PageSectionCard
            title="登录页 Logo"
            description="仅在登录页展示。"
            contentClassName="space-y-4 px-6 py-5"
          >
            <div className="flex min-h-28 items-center justify-center rounded-md border border-border bg-secondary px-4 py-5">
              {branding?.login_logo_url ? (
                <img
                  src={branding.login_logo_url}
                  alt="登录页 Logo 预览"
                  className="max-h-24 w-full object-contain"
                />
              ) : (
                <div className="flex flex-col items-center gap-2 text-muted-foreground">
                  <ImageIcon className="size-8" />
                  <span className="text-sm">未上传</span>
                </div>
              )}
            </div>
            <div className="space-y-2">
              <Label htmlFor="login-logo">上传图片</Label>
              <p className="text-xs text-muted-foreground">PNG / JPG / WebP，最大 5MB。</p>
              <Input
                id="login-logo"
                type="file"
                accept="image/png,image/jpeg,image/webp"
                disabled={uploading || loading}
                onChange={handleLogoChange}
              />
            </div>
            <Button variant="outline" disabled={uploading || loading} asChild>
              <label htmlFor="login-logo" className="cursor-pointer">
                {uploading ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
                上传 Logo
              </label>
            </Button>
          </PageSectionCard>
        </div>
      </Main>
    </>
  );
}
