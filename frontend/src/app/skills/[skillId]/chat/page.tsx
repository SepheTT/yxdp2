"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { resolvePinnedSession } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Skeleton } from "@/components/ui/skeleton";

export default function SkillChatEntryPage({
  params,
}: {
  params: { skillId: string };
}): JSX.Element {
  const router = useRouter();
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;

    void resolvePinnedSession(params.skillId)
      .then((session) => {
        if (cancelled) {
          return;
        }
        router.replace(`/chat/${session.session_id}`);
      })
      .catch((error) => {
        if (!cancelled) {
          setLoadError(error instanceof Error ? error.message : "加载技能会话失败");
        }
      });

    return () => {
      cancelled = true;
    };
  }, [params.skillId, router]);

  if (loadError) {
    return (
      <>
        <Header fixed />
        <Main>
          <div className="rounded-[12px] border border-danger-border bg-danger-bg px-6 py-5 text-sm text-danger-fg">
            {loadError}
          </div>
        </Main>
      </>
    );
  }

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-4">
          <Skeleton className="h-20 w-full rounded-[12px]" />
          <Skeleton className="h-[680px] w-full rounded-[12px]" />
        </div>
      </Main>
    </>
  );
}
