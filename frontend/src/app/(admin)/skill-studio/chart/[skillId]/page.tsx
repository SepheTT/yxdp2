"use client";

import { useParams, useSearchParams } from "next/navigation";
import { ChartSkillWorkbenchV2 } from "@/components/chart-skill/ChartSkillWorkbenchV2";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

export default function ChartSkillWorkbenchPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  return (
    <ChartSkillWorkbenchV2
      skillId={skillId}
      backHref={normalizeStudioReturnHref(searchParams.get("returnTo"))}
    />
  );
}
