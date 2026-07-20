"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { getSkillDetail } from "@/lib/api";
import {
  getLegacySkillStudioEntryHref,
  withStudioReturnTo,
} from "@/lib/skill-studio-navigation";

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
  const requestedTab = searchParams.get("tab");

  useEffect(() => {
    let cancelled = false;

    async function load(): Promise<void> {
      try {
        const detail = await getSkillDetail(skillId);
        if (cancelled) {
          return;
        }
        const editorHref = getLegacySkillStudioEntryHref(detail, requestedTab);
        router.replace(withStudioReturnTo(editorHref, returnTo));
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
  }, [requestedTab, router, returnTo, skillId]);

  if (error) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center px-6 text-sm text-muted-foreground">
        {error}
      </div>
    );
  }

  return (
    <div className="flex min-h-[50vh] items-center justify-center px-6">
      <div className="max-w-sm text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
          <Loader2 className="h-6 w-6 animate-spin" />
        </div>
        <h1 className="mt-5 text-base font-semibold text-foreground">正在进入能力编辑器</h1>
        <p className="mt-2 text-sm leading-6 text-muted-foreground">
          正在确认能力信息，并为你打开编辑页面。
        </p>
      </div>
    </div>
  );
}
