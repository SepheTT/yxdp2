"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import ExternalConnectionsWorkspace from "@/components/platform-config/external-connections/ExternalConnectionsWorkspace";
import { useAuth } from "@/lib/auth-context";

/**
 * 管理中心 › 外部系统连接 — admin only.
 *
 * The backend routes are admin-only as well; this guard just keeps a member
 * from seeing an empty admin shell, exactly like the other platform-config
 * pages.
 */
export default function ExternalConnectionsPage() {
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
          <span className="text-foreground">外部系统连接</span>
        </div>
      </Header>
      <Main>
        <ExternalConnectionsWorkspace />
      </Main>
    </>
  );
}
