"use client";

import { useCallback, useEffect, useState, type ChangeEvent, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { Building2, Eye, ImageIcon, Loader2, Save, Upload } from "lucide-react";
import { toast } from "sonner";

import {
  DEFAULT_PLATFORM_BRANDING,
  getPlatformBranding,
  updatePlatformBranding,
  uploadPlatformLoginLogo,
  uploadPlatformProductLogo,
  type BrandImageMode,
  type PlatformBranding,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { useBranding } from "@/lib/branding-context";
import { DEFAULT_PRODUCT_LOGO_SRC } from "@/lib/product-logo";
import {
  reconcileBrandImageModesAfterUpload,
  type BrandImageSlot,
} from "@/lib/branding-admin-state";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { InstitutionIdentity, ProductIdentity } from "@/components/branding/BrandIdentity";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";

const IMAGE_MODE_LABELS: Record<BrandImageMode, string> = {
  custom: "使用上传图片",
  default: "使用系统默认",
  hidden: "不显示图片",
};

export default function BrandingConfigPage() {
  const { user } = useAuth();
  const { refreshBranding } = useBranding();
  const router = useRouter();
  const [branding, setBranding] = useState<PlatformBranding | null>(null);
  const [institutionName, setInstitutionName] = useState("");
  const [appName, setAppName] = useState("");
  const [appSubtitle, setAppSubtitle] = useState("");
  const [heroTitle, setHeroTitle] = useState(DEFAULT_PLATFORM_BRANDING.login_hero_title);
  const [heroDescription, setHeroDescription] = useState(
    DEFAULT_PLATFORM_BRANDING.login_hero_description,
  );
  const [supportLine, setSupportLine] = useState(
    DEFAULT_PLATFORM_BRANDING.login_support_line,
  );
  const [footerNote, setFooterNote] = useState(DEFAULT_PLATFORM_BRANDING.login_footer_note);
  const [institutionLogoMode, setInstitutionLogoMode] = useState<BrandImageMode>("hidden");
  const [productLogoMode, setProductLogoMode] = useState<BrandImageMode>("default");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [uploadingSlot, setUploadingSlot] = useState<BrandImageSlot | null>(null);

  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  const applyBranding = useCallback((data: PlatformBranding) => {
    setBranding(data);
    setInstitutionName(data.institution_name);
    setAppName(data.app_name);
    setAppSubtitle(data.app_subtitle);
    setHeroTitle(data.login_hero_title);
    setHeroDescription(data.login_hero_description);
    setSupportLine(data.login_support_line);
    setFooterNote(data.login_footer_note);
    setInstitutionLogoMode(data.institution_logo_mode);
    setProductLogoMode(data.product_logo_mode);
  }, []);

  const loadBranding = useCallback(async () => {
    setLoading(true);
    try {
      applyBranding(await getPlatformBranding());
    } catch {
      toast.error("加载品牌配置失败");
    } finally {
      setLoading(false);
    }
  }, [applyBranding]);

  useEffect(() => {
    if (user?.role === "admin") {
      void loadBranding();
    }
  }, [loadBranding, user?.role]);

  async function handleSave() {
    const normalizedName = appName.trim();
    if (!normalizedName) {
      toast.error("产品或项目名称不能为空");
      return;
    }
    setSaving(true);
    try {
      const data = await updatePlatformBranding({
        institution_name: institutionName,
        app_name: normalizedName,
        app_subtitle: appSubtitle,
        login_hero_title: heroTitle,
        login_hero_description: heroDescription,
        login_support_line: supportLine,
        login_footer_note: footerNote,
        institution_logo_mode: institutionLogoMode,
        product_logo_mode: productLogoMode,
      });
      applyBranding(data);
      await refreshBranding();
      toast.success("品牌与登录页配置已保存");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  async function handleImageChange(
    slot: BrandImageSlot,
    event: ChangeEvent<HTMLInputElement>,
  ) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setUploadingSlot(slot);
    try {
      const data =
        slot === "institution"
          ? await uploadPlatformLoginLogo(file)
          : await uploadPlatformProductLogo(file);
      setBranding(data);
      const nextModes = reconcileBrandImageModesAfterUpload(
        slot,
        { institutionLogoMode, productLogoMode },
        data,
      );
      setInstitutionLogoMode(nextModes.institutionLogoMode);
      setProductLogoMode(nextModes.productLogoMode);
      await refreshBranding();
      toast.success(slot === "institution" ? "机构标识已更新" : "产品标识已更新");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "上传失败");
    } finally {
      setUploadingSlot(null);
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
        <div className="mx-auto grid max-w-6xl gap-5 xl:grid-cols-[minmax(0,1.12fr)_minmax(340px,0.88fr)]">
          <div className="space-y-5">
            <PageSectionCard
              title="品牌名称与登录文案"
              description="这些内容属于当前部署，可按医院、机构、产品或项目分别配置。"
              action={
                <Button onClick={handleSave} disabled={saving || loading}>
                  {saving ? <Loader2 className="size-4 animate-spin" /> : <Save className="size-4" />}
                  保存配置
                </Button>
              }
              contentClassName="space-y-6 px-6 py-6"
            >
              {loading ? (
                <BrandingFormSkeleton />
              ) : (
                <>
                  <div className="grid gap-5 sm:grid-cols-2">
                    <TextField
                      id="institution-name"
                      label="机构名称"
                      value={institutionName}
                      onChange={setInstitutionName}
                      maxLength={120}
                      placeholder="例如：某某医院"
                      hint="可留空；上传的机构标识中已包含名称时无需重复填写。"
                    />
                    <TextField
                      id="app-name"
                      label="产品或项目名称"
                      value={appName}
                      onChange={setAppName}
                      maxLength={80}
                      placeholder="例如：智能诊疗工作台"
                      required
                    />
                    <TextField
                      id="app-subtitle"
                      label="英文副标题"
                      value={appSubtitle}
                      onChange={setAppSubtitle}
                      maxLength={120}
                      placeholder="AI Skill Workspace"
                    />
                    <TextField
                      id="support-line"
                      label="能力短句"
                      value={supportLine}
                      onChange={setSupportLine}
                      maxLength={120}
                      placeholder="知识有据 · 过程可追 · 结果可审"
                    />
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="hero-title">登录页主标题</Label>
                    <Textarea
                      id="hero-title"
                      value={heroTitle}
                      onChange={(event) => setHeroTitle(event.target.value)}
                      maxLength={120}
                      rows={2}
                      placeholder="知识有据，行动有章。"
                    />
                    <p className="text-xs text-muted-foreground">支持换行；留空后不显示该段。</p>
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="hero-description">说明文案</Label>
                    <Textarea
                      id="hero-description"
                      value={heroDescription}
                      onChange={(event) => setHeroDescription(event.target.value)}
                      maxLength={240}
                      rows={3}
                      placeholder="把组织经验沉淀为可执行、可追溯的能力。"
                    />
                  </div>

                  <TextField
                    id="footer-note"
                    label="登录区底部说明"
                    value={footerNote}
                    onChange={setFooterNote}
                    maxLength={160}
                    placeholder="院内账号登录 · 后续可接入医院 SSO"
                  />
                </>
              )}
            </PageSectionCard>

            <PageSectionCard
              title="图片与显示方式"
              description="每个图片位都可使用上传图片、系统默认或完全隐藏。切换显示方式不会删除已上传文件。"
              contentClassName="divide-y divide-faint px-6"
            >
              <BrandImageEditor
                id="institution-logo"
                title="机构标识"
                description="显示在登录页左上方，适合使用横版院徽或机构组合标识。"
                mode={institutionLogoMode}
                onModeChange={setInstitutionLogoMode}
                imageUrl={branding?.institution_logo_url ?? null}
                uploading={uploadingSlot === "institution"}
                disabled={loading || uploadingSlot !== null}
                defaultPreview={
                  <div className="flex items-center gap-2 text-foreground">
                    <Building2 className="size-6 text-primary" />
                    <span className="text-sm font-semibold">{institutionName || "机构名称"}</span>
                  </div>
                }
                onFileChange={(event) => handleImageChange("institution", event)}
              />
              <BrandImageEditor
                id="product-logo"
                title="产品标识"
                description="显示在产品或项目名称旁；系统默认使用简洁的工作台图标。"
                mode={productLogoMode}
                onModeChange={setProductLogoMode}
                imageUrl={branding?.product_logo_url ?? null}
                uploading={uploadingSlot === "product"}
                disabled={loading || uploadingSlot !== null}
                defaultPreview={
                  /* 默认产品标识的预览：与 ProductIdentity 的 default 分支同源，都用平台内置
                     /portal-logo.svg（用户口径 2026-09-28："把默认logo图标换成我们现在的logo"）。 */
                  <img src={DEFAULT_PRODUCT_LOGO_SRC} alt="" className="size-10 object-contain" />
                }
                onFileChange={(event) => handleImageChange("product", event)}
              />
            </PageSectionCard>
          </div>

          <div className="xl:sticky xl:top-20 xl:self-start">
            <PageSectionCard
              title="登录页预览"
              description="预览使用当前编辑内容；保存后立即对所有未登录用户生效。"
              headerClassName="items-start"
              contentClassName="p-4"
            >
              {loading ? (
                <Skeleton className="aspect-[16/10] w-full rounded-md" />
              ) : (
                <BrandingPreview
                  institutionName={institutionName}
                  appName={appName}
                  appSubtitle={appSubtitle}
                  heroTitle={heroTitle}
                  heroDescription={heroDescription}
                  supportLine={supportLine}
                  footerNote={footerNote}
                  institutionLogoMode={institutionLogoMode}
                  institutionLogoUrl={branding?.institution_logo_url ?? null}
                  productLogoMode={productLogoMode}
                  productLogoUrl={branding?.product_logo_url ?? null}
                />
              )}
            </PageSectionCard>
          </div>
        </div>
      </Main>
    </>
  );
}

function TextField({
  id,
  label,
  value,
  onChange,
  maxLength,
  placeholder,
  hint,
  required = false,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  maxLength: number;
  placeholder: string;
  hint?: string;
  required?: boolean;
}) {
  return (
    <div className="space-y-2">
      <Label htmlFor={id}>
        {label}
        {required ? <span className="ml-1 text-danger-fg">*</span> : null}
      </Label>
      <Input
        id={id}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        maxLength={maxLength}
        placeholder={placeholder}
      />
      {hint ? <p className="text-xs leading-relaxed text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

function BrandImageEditor({
  id,
  title,
  description,
  mode,
  onModeChange,
  imageUrl,
  uploading,
  disabled,
  defaultPreview,
  onFileChange,
}: {
  id: string;
  title: string;
  description: string;
  mode: BrandImageMode;
  onModeChange: (mode: BrandImageMode) => void;
  imageUrl: string | null;
  uploading: boolean;
  disabled: boolean;
  defaultPreview: ReactNode;
  onFileChange: (event: ChangeEvent<HTMLInputElement>) => void;
}) {
  return (
    <div className="grid gap-5 py-6 md:grid-cols-[minmax(0,1fr)_220px] md:items-center">
      <div className="space-y-4">
        <div>
          <h3 className="text-sm font-semibold text-foreground">{title}</h3>
          <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{description}</p>
        </div>
        <div className="grid gap-2 sm:grid-cols-[180px_auto] sm:items-end">
          <div className="space-y-2">
            <Label htmlFor={`${id}-mode`}>显示方式</Label>
            <Select
              value={mode}
              onValueChange={(value) => onModeChange(value as BrandImageMode)}
              disabled={disabled}
            >
              <SelectTrigger id={`${id}-mode`}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {(Object.keys(IMAGE_MODE_LABELS) as BrandImageMode[]).map((value) => (
                  <SelectItem key={value} value={value}>
                    {IMAGE_MODE_LABELS[value]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div>
            <Input
              id={id}
              className="sr-only"
              type="file"
              accept="image/png,image/jpeg,image/webp"
              disabled={disabled}
              onChange={onFileChange}
            />
            <Button variant="outline" disabled={disabled} asChild={!disabled} className="w-full sm:w-auto">
              {disabled ? (
                <span>
                  {uploading ? <Loader2 className="size-4 animate-spin" /> : <Upload className="size-4" />}
                  {uploading ? "上传中" : "上传图片"}
                </span>
              ) : (
                <label htmlFor={id} className="cursor-pointer">
                  <Upload className="size-4" />
                  上传图片
                </label>
              )}
            </Button>
          </div>
        </div>
        <p className="text-xs text-muted-foreground">PNG / JPG / WebP，最大 5MB。</p>
      </div>

      <div className="flex min-h-24 items-center justify-center rounded-md border border-border bg-surface-raised px-4 py-4">
        {mode === "custom" && imageUrl ? (
          <img src={imageUrl} alt={`${title}预览`} className="max-h-16 max-w-full object-contain" />
        ) : mode === "default" ? (
          defaultPreview
        ) : (
          <div className="flex items-center gap-2 text-sm text-muted-foreground">
            <ImageIcon className="size-4" />
            {mode === "hidden" ? "不显示图片" : "尚未上传"}
          </div>
        )}
      </div>
    </div>
  );
}

function BrandingPreview({
  institutionName,
  appName,
  appSubtitle,
  heroTitle,
  heroDescription,
  supportLine,
  footerNote,
  institutionLogoMode,
  institutionLogoUrl,
  productLogoMode,
  productLogoUrl,
}: {
  institutionName: string;
  appName: string;
  appSubtitle: string;
  heroTitle: string;
  heroDescription: string;
  supportLine: string;
  footerNote: string;
  institutionLogoMode: BrandImageMode;
  institutionLogoUrl: string | null;
  productLogoMode: BrandImageMode;
  productLogoUrl: string | null;
}) {
  return (
    <div className="aspect-[16/10] min-h-[360px] overflow-hidden rounded-md border border-border bg-white shadow-sm">
      <div className="grid h-full grid-cols-[56%_44%]">
        <div className="flex min-w-0 flex-col bg-[#F4F8FD] p-5">
          <InstitutionIdentity
            name={institutionName}
            mode={institutionLogoMode}
            imageUrl={institutionLogoUrl}
            compact
          />
          <div className="mt-auto mb-auto space-y-5 pt-8">
            <ProductIdentity
              appName={appName || "产品名称"}
              appSubtitle={appSubtitle}
              mode={productLogoMode}
              imageUrl={productLogoUrl}
              compact
            />
            <div className="space-y-2">
              {heroTitle ? (
                <div className="whitespace-pre-line font-serif text-[22px] font-semibold leading-[1.12] tracking-[-0.02em] text-[#10244A]">
                  {heroTitle}
                </div>
              ) : null}
              {heroDescription ? (
                <p className="text-[9px] leading-relaxed text-[#526681]">{heroDescription}</p>
              ) : null}
            </div>
          </div>
          {supportLine ? (
            <div className="truncate text-[8px] font-semibold tracking-[0.04em] text-[#10244A]">
              {supportLine}
            </div>
          ) : null}
        </div>
        <div className="flex items-center bg-white p-5">
          <div className="w-full space-y-4">
            <div className="text-lg font-semibold tracking-tight text-[#10244A]">欢迎回来</div>
            <div className="space-y-2">
              <div className="text-[8px] font-semibold text-[#10244A]">用户名</div>
              <div className="h-8 rounded-sm border border-[#D3E0EE] bg-white" />
            </div>
            <div className="space-y-2">
              <div className="text-[8px] font-semibold text-[#10244A]">密码</div>
              <div className="h-8 rounded-sm border border-[#D3E0EE] bg-white" />
            </div>
            <div className="flex h-8 items-center justify-center rounded-sm bg-[#1B5FE0] text-[9px] font-semibold text-white">
              登录
            </div>
            {footerNote ? (
              <div className="flex items-center gap-2 text-[7px] text-[#657893]">
                <span className="h-px flex-1 bg-[#D3E0EE]" />
                <span className="max-w-[110px] text-center leading-relaxed">{footerNote}</span>
                <span className="h-px flex-1 bg-[#D3E0EE]" />
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

function BrandingFormSkeleton() {
  return (
    <div className="space-y-5">
      <div className="grid gap-5 sm:grid-cols-2">
        {Array.from({ length: 4 }).map((_, index) => (
          <div key={index} className="space-y-2">
            <Skeleton className="h-4 w-24" />
            <Skeleton className="h-10 w-full" />
          </div>
        ))}
      </div>
      <Skeleton className="h-24 w-full" />
      <Skeleton className="h-28 w-full" />
      <Skeleton className="h-10 w-full" />
    </div>
  );
}
