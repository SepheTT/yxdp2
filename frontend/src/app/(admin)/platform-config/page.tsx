"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { getManagementCapabilities } from "@/lib/product-capabilities";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PendingEncounterTrials } from "@/components/skills/PendingEncounterTrials";
import { ManagementCenterSections } from "./ManagementCenterSections";
import { RuntimeCapabilityCatalogSection } from "@/components/skill-studio/RuntimeCapabilityCatalogSection";

export default function PlatformConfigPage() {
  const { user } = useAuth();
  const router = useRouter();

  // Guard: only admin can access
  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  if (!user || user.role !== "admin") {
    return null;
  }

  // Capability and knowledge professional entries live in their own
  // workspaces now, so this directory no longer depends on any feature flag.
  const capabilities = getManagementCapabilities({ role: "admin", accessProfile: "standard" });

  return (
    <>
      <Header fixed>
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="shrink-0 whitespace-nowrap text-page-title">管理中心</h1>
          <span className="hidden whitespace-nowrap text-caption text-muted-foreground lg:inline">组织、平台与运行管理</span>
        </div>
      </Header>
      <Main>
        <ManagementCenterSections capabilities={capabilities} />
        <PendingEncounterTrials />
        <details className="mt-6">
          <summary className="cursor-pointer text-sm font-medium">平台能力验收状态</summary>
          <RuntimeCapabilityCatalogSection />
        </details>
      </Main>
    </>
  );
}
