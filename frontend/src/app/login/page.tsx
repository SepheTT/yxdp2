"use client";

import { Suspense, useEffect, useState, type FormEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Eye, EyeOff, Loader2, LockKeyhole, UserRound } from "lucide-react";
import { toast } from "sonner";

import { ClinicalLoginBrand } from "@/components/branding/ClinicalLoginBrand";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useAuth } from "@/lib/auth-context";
import { useBranding, workstationName } from "@/lib/branding-context";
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
      // 首页现在就是药师工作站，登录后默认回首页；只有 chat_first 账号直接进对话页。
      let defaultRoute = accessProfile === "chat_first" ? "/chat" : "/";
      const result = await getFeatureFlagsResult();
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

  if (!brandingLoaded) {
    return <main className="clinical-login" aria-busy="true" aria-label="正在加载登录页">
      <header className="clinical-login-header">{workstationName(branding.app_name)}</header>
      <div className="clinical-login-center"><Loader2 className="size-6 animate-spin text-[#1558ce]" aria-hidden="true" /></div>
    </main>;
  }

  // 统一登录开启时，本页只做一次跳转，不再展示密码表单（普通用户永远不该看到它）。
  // 关闭时（默认）本页只展示登录表单，不做任何等待。
  if (!localLoginRequested && ssoEnabled) {
    return <main className="clinical-login" aria-busy="true" aria-label="正在跳转统一登录">
      <header className="clinical-login-header">{workstationName(branding.app_name)}</header>
      <div className="clinical-login-center">
        <div className="flex flex-col items-center gap-3">
          <Loader2 className="size-6 animate-spin text-[#1558ce]" aria-hidden="true" />
          <p className="text-sm text-muted-foreground">正在跳转统一登录…</p>
        </div>
      </div>
    </main>;
  }

  return <main className="clinical-login">
    <header className="clinical-login-header">{workstationName(branding.app_name)}</header>
    <div className="clinical-login-center">
      <section className="clinical-login-panel" aria-label="工作站登录">
        <ClinicalLoginBrand branding={branding} />
        {localLoginRequested ? <p className="mt-4 text-sm text-muted-foreground">管理员应急登录入口（统一登录不可用时使用）。</p> : null}
        {ssoUnavailable ? <div role="status" className="mt-4 border border-[#F0D9A8] bg-[#FEF7E6] px-3 py-2 text-sm text-[#8A5B00]">统一登录暂时不可用（可能尚未配置完成，或服务连不上）；请联系信息中心。</div> : null}
        <form onSubmit={handleSubmit}>
          <div className="space-y-2"><Label htmlFor="username">用户名</Label><div className="relative"><UserRound className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" /><Input id="username" autoComplete="username" required value={username} onChange={event => setUsername(event.target.value)} placeholder="请输入用户名" /></div></div>
          <div className="space-y-2"><Label htmlFor="password">密码</Label><div className="relative"><LockKeyhole className="absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" /><Input id="password" type={showPassword ? "text" : "password"} autoComplete="current-password" required value={password} onChange={event => setPassword(event.target.value)} placeholder="请输入密码" /><button type="button" onClick={() => setShowPassword(value => !value)} aria-label={showPassword ? "隐藏密码" : "显示密码"} className="absolute right-2 top-1/2 flex size-8 -translate-y-1/2 items-center justify-center text-muted-foreground">{showPassword ? <EyeOff size={17} /> : <Eye size={17} />}</button></div></div>
          {error ? <div role="alert" className="border border-danger-border bg-danger-bg px-3 py-2 text-sm text-danger-fg">{error}</div> : null}
          <Button type="submit" disabled={loading || !brandingLoaded} className="h-10 w-full">{loading ? <Loader2 className="size-4 animate-spin" /> : null}{loading ? "登录中…" : "登录"}</Button>
        </form>
      </section>
    </div>
    <footer className="clinical-login-footer">{branding.login_footer_note || "院内药学服务工作平台"}</footer>
  </main>;
}
