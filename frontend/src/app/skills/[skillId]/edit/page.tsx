"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { getSkillDetail } from "@/lib/api";
import { getSkillStudioEditorHref, withStudioReturnTo } from "@/lib/skill-studio-navigation";

function normalizeReturnTo(rawHref: string | null | undefined): string {
  if (!rawHref || !rawHref.startsWith("/")) {
    return "/skills";
  }
  return rawHref;
}

export default function LegacySkillEditEntryPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [error, setError] = useState<string | null>(null);

  const returnTo = useMemo(
    () => normalizeReturnTo(searchParams.get("returnTo")),
    [searchParams],
  );

  useEffect(() => {
    let cancelled = false;

    async function load(): Promise<void> {
      try {
        const detail = await getSkillDetail(skillId);
        if (cancelled) {
          return;
        }
        router.replace(withStudioReturnTo(getSkillStudioEditorHref(detail), returnTo));
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "加载技能失败");
        }
      }
    }

    void load();

    return () => {
      cancelled = true;
    };
  }, [router, returnTo, skillId]);

  if (error) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center px-6 text-sm text-muted-foreground">
        {error}
      </div>
    );
  }

  return (
    <div className="flex min-h-[50vh] items-center justify-center">
      <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
    </div>
  );
}
