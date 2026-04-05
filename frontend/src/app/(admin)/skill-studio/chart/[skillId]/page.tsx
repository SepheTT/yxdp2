"use client";

import { useParams, useSearchParams } from "next/navigation";
import { ChartSkillWorkbench } from "@/components/chart-skill/ChartSkillWorkbench";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

export default function ChartSkillWorkbenchPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  return (
    <ChartSkillWorkbench
      skillId={skillId}
      backHref={normalizeStudioReturnHref(searchParams.get("returnTo"))}
    />
  );
}
