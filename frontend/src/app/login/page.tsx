"use client";

import { Suspense, useState, type FormEvent } from "react";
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
  normalizeAccessProfile,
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

  return <main className="clinical-login">
    <header className="clinical-login-header">{workstationName(branding.app_name)}</header>
    <div className="clinical-login-center">
      <section className="clinical-login-panel" aria-label="工作站登录">
        <ClinicalLoginBrand branding={branding} />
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
