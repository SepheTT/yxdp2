"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult } from "@/lib/api";
import { PageHeader } from "@/components/shared/PageHeader";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { ManagementCenterSections, managementDirectoryEntries } from "./ManagementCenterSections";

export default function PlatformConfigPage() {
  const { user } = useAuth();
  const router = useRouter();
  const isAdmin = user?.role === "admin";
  const [flags, setFlags] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!isAdmin) return;
    let live = true;
    void getFeatureFlagsResult()
      .then(({ flags }) => {
        if (live) setFlags(Object.fromEntries(Object.entries(flags).filter(
          (entry): entry is [string, boolean] => typeof entry[1] === "boolean",
        )));
      })
      .catch(() => { if (live) setFlags({}); });
    return () => { live = false; };
  }, [isAdmin]);

  // Guard: only admin can access
  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  if (!user || user.role !== "admin") {
    return null;
  }

  const capabilities = managementDirectoryEntries({
    role: user.role,
    accessProfile: user.access_profile === "chat_first" ? "chat_first" : "standard",
    isClinicalReviewer: user.is_clinical_reviewer,
    isDepartmentHead: user.is_department_head,
    featureFlags: flags,
  });

  return (
    <>
      <Header fixed />
      <Main className="space-y-6">
        <PageHeader title="管理中心" />
        <ManagementCenterSections capabilities={capabilities} />
      </Main>
    </>
  );
}
