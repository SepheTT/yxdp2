"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { UnifiedSkillRunPage } from "@/components/skill-run/UnifiedSkillRunPage";
import { Main } from "@/components/layout/main";
import { Header } from "@/components/layout/header";
import { Skeleton } from "@/components/ui/skeleton";
import { getSkillDetail } from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

export default function SkillRunEntryPage({
  params,
}: {
  params: { skillId: string };
}): JSX.Element {
  const router = useRouter();
  const skillId = params.skillId;
  const [renderRunPage, setRenderRunPage] = useState(false);

  useEffect(() => {
    let cancelled = false;

    void getSkillDetail(skillId)
      .then((skill) => {
        if (cancelled) {
          return;
        }
        const target = getSkillPrimaryRunHref(
          skillId,
          skill.preferred_entry_shell ?? null,
          skill.launch_contract ?? skill.default_launch_contract,
        );
        if (target !== `/skills/${skillId}/run`) {
          router.replace(target);
          return;
        }
        setRenderRunPage(true);
      })
      .catch(() => {
        if (!cancelled) {
          // If skill detail fails, fall back to the legacy/general run page instead of hard failing.
          setRenderRunPage(true);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [router, skillId]);

  if (renderRunPage) {
    return <UnifiedSkillRunPage skillId={skillId} />;
  }

  return (
    <>
      <Header fixed />
      <Main>
        <div className="space-y-4">
          <Skeleton className="h-28 w-full rounded-[12px]" />
          <Skeleton className="h-[640px] w-full rounded-[12px]" />
        </div>
      </Main>
    </>
  );
}
