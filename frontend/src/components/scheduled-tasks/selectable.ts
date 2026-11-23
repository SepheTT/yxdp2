"use client";

import { useEffect, useState } from "react";
import { listSelectableScheduledSkills, type SelectableScheduledSkill } from "@/lib/api";

export function useSelectableScheduledSkills(
  actorId: string | undefined,
  enabled: boolean,
  skillId?: string,
  versionId?: string,
) {
  const key = enabled && actorId ? JSON.stringify([actorId, skillId, versionId]) : "";
  const [attempt, setAttempt] = useState(0);
  const request = key ? JSON.stringify([key, attempt]) : "";
  const [result, setResult] = useState<{
    request: string;
    items: SelectableScheduledSkill[];
    failed: boolean;
  }>();
  useEffect(() => {
    if (!request) {
      setResult(undefined);
      return;
    }
    let cancelled = false;
    const query = skillId && versionId ? { skill_id: skillId, skill_version_id: versionId } : undefined;
    listSelectableScheduledSkills(query).then(
      (items) => { if (!cancelled) setResult({ request, items, failed: false }); },
      () => { if (!cancelled) setResult({ request, items: [], failed: true }); },
    );
    return () => { cancelled = true; };
  }, [request, skillId, versionId]);
  const current = result?.request === request ? result : undefined;
  return {
    status: current ? (current.failed ? "error" as const : "ready" as const) : "loading" as const,
    items: current?.items ?? [],
    retry: () => setAttempt((value) => value + 1),
  };
}

export type SelectableScheduledSkills = ReturnType<typeof useSelectableScheduledSkills>;
