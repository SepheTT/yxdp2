"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { PendingEncounterTrials } from "@/components/skills/PendingEncounterTrials";
import { useAuth } from "@/lib/auth-context";

export default function EncounterTrialsPage() {
  const { user } = useAuth();
  const router = useRouter();
  useEffect(() => {
    if (user && user.role !== "admin") router.replace("/");
  }, [router, user]);

  if (user?.role !== "admin") return null;

  return (
    <>
      <Header fixed />
      <Main>
        <PageHeader title="病历能力试跑" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        <PendingEncounterTrials />
      </Main>
    </>
  );
}
