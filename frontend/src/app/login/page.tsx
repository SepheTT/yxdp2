"use client";

import { Suspense, useEffect, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Eye, EyeOff, Loader2, LockKeyhole, UserRound } from "lucide-react";
import { toast } from "sonner";

import {
  hasInstitutionIdentity,
  InstitutionIdentity,
  ProductIdentity,
} from "@/components/branding/BrandIdentity";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth-context";
import { useBranding } from "@/lib/branding-context";
import {
  getChatFeatureUnavailableMessage,
  getFeatureFlagsResult,
  getSsoStatus,
  normalizeAccessProfile,
  ssoStartUrl,
} from "@/lib/api";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

export default function LoginPage() {
  return (
    <Suspense>
      <LoginPageInner />
    </Suspense>
  );
}

function LoginPageInner() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const router = useRouter();
  const searchParams = useSearchParams();
  const auth = useAuth();
  const { branding, isLoaded: brandingLoaded } = useBranding();

  // LOCAL（非上游）：统一登录开关。开启时本页不再让普通用户输密码，直接跳统一登录页；
  // 关闭时（默认）本页行为与改动前逐字一致。`?local=1` 是管理员应急入口。
  const [ssoEnabled, setSsoEnabled] = useState(false);
  const localLoginRequested = searchParams.get("local") === "1";
  const ssoUnavailable = searchParams.get("sso") === "unavailable";

  useEffect(() => {
    if (localLoginRequested) return;
    let cancelled = false;
    void getSsoStatus().then((status) => {
      if (cancelled || !status.enabled) return;
      setSsoEnabled(true);
      window.location.replace(ssoStartUrl(searchParams.get("next")));
    });
    return () => {
      cancelled = true;
    };
  }, [localLoginRequested, searchParams]);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      const resp = await fetch(`${API_BASE}/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const json = await resp.json();
      if (!resp.ok) {
        setError(json?.detail || json?.error?.message || "登录失败");
        return;
      }
      const data = json?.data ?? json;
      auth.login(data.token, {
        user_id: data.user_id,
        username: data.username,
        display_name: data.display_name,
        role: data.role,
        access_profile: normalizeAccessProfile(data.access_profile),
        department: data.department ?? null,
        is_department_head: Boolean(data.is_department_head),
        is_clinical_reviewer: Boolean(data.is_clinical_reviewer),
      });
      const next = searchParams.get("next");
      const safeNext = next && next.startsWith("/") && !next.startsWith("//") ? next : "";
      if (safeNext) {
        router.replace(safeNext);
        return;
      }
      const accessProfile = normalizeAccessProfile(data.access_profile);
      let defaultRoute = "/";
      const result = await getFeatureFlagsResult();
      if (accessProfile === "chat_first" || result.flags.chat) {
        defaultRoute = "/chat";
      }
      if (!result.flags.chat) {
        toast.error(getChatFeatureUnavailableMessage(result, "login"));
      }
      router.replace(defaultRoute);
    } catch {
      setError("网络错误，请稍后重试");
    } finally {
      setLoading(false);
    }
  }

  const institutionIdentity = (
    <InstitutionIdentity
      name={branding.institution_name}
      mode={branding.institution_logo_mode}
      imageUrl={branding.institution_logo_url}
    />
  );

  const productIdentity = (
    <ProductIdentity
      appName={branding.app_name}
      appSubtitle={branding.app_subtitle}
      mode={branding.product_logo_mode}
      imageUrl={branding.product_logo_url}
    />
  );

  if (!brandingLoaded) {
    return (
      <main
        className="flex min-h-[100dvh] items-center justify-center bg-[#F7FAFE]"
        aria-busy="true"
        aria-label="正在加载登录页"
      >
        <Loader2 className="size-6 animate-spin text-[#1B5FE0]" aria-hidden="true" />
      </main>
    );
  }

  // 统一登录开启时，本页只做一次跳转，不再展示密码表单（普通用户永远不该看到它）。
  // 关闭时（默认）本页与改动前逐字一致：表单立刻可见，不做任何等待。
  if (!localLoginRequested && ssoEnabled) {
    return (
      <main
        className="flex min-h-[100dvh] flex-col items-center justify-center gap-3 bg-[#F7FAFE]"
        aria-busy="true"
        aria-label="正在跳转统一登录"
      >
        <Loader2 className="size-6 animate-spin text-[#1B5FE0]" aria-hidden="true" />
        <p className="text-sm text-[#526681]">正在跳转统一登录…</p>
      </main>
    );
  }

  const showInstitutionIdentity = hasInstitutionIdentity(
    branding.institution_name,
    branding.institution_logo_mode,
    branding.institution_logo_url,
  );
  return (
    <main className="min-h-[100dvh] bg-white lg:grid lg:grid-cols-[56%_44%]">
      <section
        className="hidden min-h-[100dvh] border-r border-[#D8E3F0] bg-[#F7FAFE] lg:flex"
        aria-label="平台品牌介绍"
      >
        <div className="flex w-full flex-col px-[clamp(48px,5vw,76px)] py-[clamp(56px,7vh,80px)]">
          {showInstitutionIdentity ? (
            <div className="min-h-[72px]">{institutionIdentity}</div>
          ) : null}

          <div className="mt-[clamp(124px,15vh,168px)] max-w-[620px]">
            {productIdentity}

            <div className="mt-12">
              {branding.login_hero_title ? (
                <h1 className="whitespace-pre-line font-serif text-[clamp(54px,5vw,72px)] font-semibold leading-[1.31] tracking-[-0.045em] text-[#10244A]">
                  {branding.login_hero_title}
                </h1>
              ) : null}
              {branding.login_hero_description ? (
                <p className="mt-7 max-w-[34em] text-[clamp(16px,1.35vw,20px)] leading-[1.8] text-[#526681]">
                  {branding.login_hero_description}
                </p>
              ) : null}
              {(branding.login_hero_title || branding.login_hero_description) ? (
                <div className="mt-12 h-[3px] w-12 rounded-full bg-[#118B63]" aria-hidden="true" />
              ) : null}
            </div>
          </div>

          {branding.login_support_line ? (
            <p className="mt-28 text-[15px] font-semibold tracking-[0.08em] text-[#10244A]">
              {branding.login_support_line}
            </p>
          ) : null}
        </div>
      </section>

      <section className="flex min-h-[100dvh] items-center justify-center bg-white px-6 py-10 sm:px-10 lg:px-[clamp(52px,5vw,84px)]">
        <div className="w-full max-w-[500px] lg:translate-y-6">
          <div className="mb-10 space-y-7 lg:hidden">
            {institutionIdentity}
            {productIdentity}
          </div>

          <h2 className="text-[clamp(34px,3vw,46px)] font-semibold leading-tight tracking-[-0.04em] text-[#10244A] lg:text-[46px]">
            欢迎回来
          </h2>

          {localLoginRequested ? (
            <p className="mt-6 text-sm text-[#657893]">管理员应急登录入口（统一登录不可用时使用）。</p>
          ) : null}

          {ssoUnavailable ? (
            <div
              className="mt-6 rounded-sm border border-[#F0D9A8] bg-[#FEF7E6] px-4 py-3 text-sm text-[#8A5B00]"
              role="status"
            >
              统一登录暂时不可用（可能尚未配置完成，或服务连不上）；请联系信息中心。
            </div>
          ) : null}

          <form onSubmit={handleSubmit} className="mt-14 space-y-[44px]">
            <div className="space-y-3">
              <Label htmlFor="username" className="text-[15px] font-semibold text-[#10244A]">
                用户名
              </Label>
              <div className="relative">
                <UserRound
                  className="pointer-events-none absolute left-5 top-1/2 size-5 -translate-y-1/2 text-[#7B91AF]"
                  aria-hidden="true"
                />
                <Input
                  id="username"
                  type="text"
                  value={username}
                  onChange={(event) => setUsername(event.target.value)}
                  placeholder="请输入用户名"
                  required
                  autoComplete="username"
                  className="h-[68px] rounded-sm border-[#CBD9EA] bg-white pl-14 pr-5 text-base shadow-[0_2px_8px_rgba(35,67,108,0.06)] placeholder:text-[#9AAAC0] focus-visible:border-[#1B5FE0] focus-visible:ring-[#1B5FE0]/15"
                />
              </div>
            </div>

            <div className="space-y-3">
              <Label htmlFor="password" className="text-[15px] font-semibold text-[#10244A]">
                密码
              </Label>
              <div className="relative">
                <LockKeyhole
                  className="pointer-events-none absolute left-5 top-1/2 size-5 -translate-y-1/2 text-[#7B91AF]"
                  aria-hidden="true"
                />
                <Input
                  id="password"
                  type={showPassword ? "text" : "password"}
                  value={password}
                  onChange={(event) => setPassword(event.target.value)}
                  placeholder="请输入密码"
                  required
                  autoComplete="current-password"
                  className="h-[68px] rounded-sm border-[#CBD9EA] bg-white pl-14 pr-14 text-base shadow-[0_2px_8px_rgba(35,67,108,0.06)] placeholder:text-[#9AAAC0] focus-visible:border-[#1B5FE0] focus-visible:ring-[#1B5FE0]/15"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((visible) => !visible)}
                  className="absolute right-3 top-1/2 flex size-11 -translate-y-1/2 items-center justify-center rounded-sm text-[#657893] transition-colors hover:bg-[#EEF4FB] hover:text-[#10244A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1B5FE0]/25"
                  aria-label={showPassword ? "隐藏密码" : "显示密码"}
                >
                  {showPassword ? <EyeOff className="size-5" /> : <Eye className="size-5" />}
                </button>
              </div>
            </div>

            {error ? (
              <div
                className="rounded-sm border border-danger-border bg-danger-bg px-4 py-3 text-sm text-danger-fg"
                role="alert"
              >
                {error}
              </div>
            ) : null}

            <Button
              type="submit"
              className="h-[68px] w-full rounded-sm bg-[#1B5FE0] text-lg font-semibold shadow-[0_4px_14px_rgba(27,95,224,0.16)] hover:bg-[#1550C4]"
              disabled={loading}
            >
              {loading ? <Loader2 className="size-5 animate-spin" /> : null}
              {loading ? "登录中..." : "登录"}
            </Button>
          </form>

          {branding.login_footer_note ? (
            <div className="mt-14 flex items-center gap-4 text-center text-sm text-[#657893]">
              <span className="h-px flex-1 bg-[#CBD9EA]" aria-hidden="true" />
              <span className="max-w-[300px] leading-relaxed">{branding.login_footer_note}</span>
              <span className="h-px flex-1 bg-[#CBD9EA]" aria-hidden="true" />
            </div>
          ) : null}
        </div>
      </section>
    </main>
  );
}
