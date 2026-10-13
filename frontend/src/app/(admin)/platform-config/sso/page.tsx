"use client";

/**
 * LOCAL（非上游）：管理中心 › 单点登录 — admin only.
 *
 * 后端接口同样是 admin only；这里只做一层前端守卫，和 platform-config
 * 下其它页面一致，避免普通成员看到一个空的管理壳。
 */
import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import SsoSettingsWorkspace from "@/components/platform-config/sso/SsoSettingsWorkspace";
import { useAuth } from "@/lib/auth-context";

export default function SsoSettingsPage() {
  const { user } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  if (!user || user.role !== "admin") return null;

  return (
    <>
      <Header fixed>
        <div className="flex min-w-0 items-center gap-2 text-caption text-muted-foreground">
          <span>管理中心</span>
          <span aria-hidden="true">/</span>
          <span className="text-foreground">单点登录</span>
        </div>
      </Header>
      <Main>
        <SsoSettingsWorkspace />
      </Main>
    </>
  );
}
