"use client";

/**
 * LOCAL（非上游）：统一登录回调页。
 *
 * 统一登录把浏览器 302 回本页（`<本系统>/auth/sso/callback?code=...&state=...`），
 * 这里只做三件事：把 code/state 交给后端换票（后端完成验签、绑定/JIT、签发本系统 JWT），
 * 写入与密码登录完全相同的登录态，然后跳到用户原本要去的页面。
 *
 * 出错时**不抛 401 跳登录页**（否则会形成"登录→失败→再登录"的回环），
 * 而是就地显示中文原因 + 一个返回入口。
 */
import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Loader2, ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth-context";
import {
  exchangeSsoCode,
  getFeatureFlagsResult,
  normalizeAccessProfile,
  safeInternalPath,
  SsoCallbackError,
} from "@/lib/api";

export default function SsoCallbackPage() {
  return (
    <Suspense
      fallback={
        <main className="flex min-h-[100dvh] items-center justify-center bg-[#F7FAFE]" aria-busy="true">
          <Loader2 className="size-6 animate-spin text-[#1B5FE0]" aria-hidden="true" />
        </main>
      }
    >
      <SsoCallbackInner />
    </Suspense>
  );
}

function SsoCallbackInner() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const auth = useAuth();
  const [error, setError] = useState("");
  // code 是一次性凭证：React 严格模式会跑两遍 effect，必须只兑换一次。
  const startedRef = useRef(false);

  useEffect(() => {
    if (startedRef.current) return;
    startedRef.current = true;

    const ssoError = searchParams.get("error");
    if (ssoError) {
      const description = searchParams.get("error_description");
      setError(description || "统一登录未通过（可能已取消或账号不可用），请重试");
      return;
    }
    const code = searchParams.get("code");
    const state = searchParams.get("state");
    if (!code || !state) {
      setError("回调参数不完整，请重新登录");
      return;
    }

    void (async () => {
      try {
        const data = await exchangeSsoCode(code, state);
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
        const next = safeInternalPath(data.next ?? searchParams.get("next"), "");
        if (next) {
          router.replace(next);
          return;
        }
        const result = await getFeatureFlagsResult();
        router.replace(
          normalizeAccessProfile(data.access_profile) === "chat_first" || result.flags.chat ? "/chat" : "/",
        );
      } catch (err) {
        setError(err instanceof SsoCallbackError ? err.message : "统一登录失败，请稍后重试");
      }
    })();
  }, [auth, router, searchParams]);

  if (error) {
    return (
      <main className="flex min-h-[100dvh] items-center justify-center bg-[#F7FAFE] px-6">
        <div className="w-full max-w-[520px] rounded-sm border border-[#D8E3F0] bg-white p-8 text-center shadow-[0_4px_14px_rgba(27,95,224,0.06)]">
          <ShieldAlert className="mx-auto size-8 text-[#B45309]" aria-hidden="true" />
          <h1 className="mt-4 text-lg font-semibold text-[#10244A]">统一登录未完成</h1>
          <p className="mt-3 text-sm leading-relaxed text-[#526681]" role="alert">
            {error}
          </p>
          <Button asChild className="mt-6 h-11 w-full rounded-sm bg-[#1B5FE0] hover:bg-[#1550C4]">
            <Link href="/login">返回登录</Link>
          </Button>
        </div>
      </main>
    );
  }

  return (
    <main
      className="flex min-h-[100dvh] flex-col items-center justify-center gap-4 bg-[#F7FAFE]"
      aria-busy="true"
      aria-label="正在完成统一登录"
    >
      <Loader2 className="size-6 animate-spin text-[#1B5FE0]" aria-hidden="true" />
      <p className="text-sm text-[#526681]">正在完成统一登录…</p>
    </main>
  );
}
