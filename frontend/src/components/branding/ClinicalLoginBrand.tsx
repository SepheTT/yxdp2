import type { PlatformBranding } from "@/lib/api";
import { InstitutionIdentity } from "./BrandIdentity";

type LoginBrand = Pick<PlatformBranding, "institution_name" | "institution_logo_mode" | "institution_logo_url" | "product_logo_mode" | "product_logo_url" | "app_name" | "app_subtitle" | "login_hero_title" | "login_hero_description" | "login_support_line">;
export function ClinicalLoginBrand({ branding, preview = false }: { branding: LoginBrand; preview?: boolean }) {
  const Heading = preview ? "h2" : "h1";
  return <div className="clinical-login-brand-content">
    <InstitutionIdentity name={branding.institution_name} mode={branding.institution_logo_mode} imageUrl={branding.institution_logo_url} compact />
    {branding.product_logo_mode === "custom" && branding.product_logo_url ? <img src={branding.product_logo_url} alt="产品标识" className="mb-3 mt-3 max-h-10 max-w-full object-contain" /> : null}
    <Heading>登录药师工作站</Heading>
    <p className="text-sm text-muted-foreground">请使用院内工作账号登录</p>
    {(branding.login_hero_title || branding.login_hero_description || branding.app_subtitle || branding.login_support_line) ? <details className="mt-4 text-xs text-muted-foreground"><summary className="cursor-pointer">平台说明</summary><div className="mt-2 space-y-2">{branding.login_hero_title ? <p className="whitespace-pre-line">{branding.login_hero_title}</p> : null}{branding.login_hero_description ? <p>{branding.login_hero_description}</p> : null}{branding.app_subtitle ? <p>{branding.app_subtitle}</p> : null}{branding.login_support_line ? <p>{branding.login_support_line}</p> : null}</div></details> : null}
  </div>;
}
