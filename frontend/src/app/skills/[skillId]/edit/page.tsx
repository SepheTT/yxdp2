"use client";

import { useEffect, useMemo, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Loader2 } from "lucide-react";
import { getSkillDetail, type SkillItem } from "@/lib/api";
import { ChartSkillWorkbenchV2 } from "@/components/chart-skill/ChartSkillWorkbenchV2";
import { SkillEditorPage } from "@/components/skill-editor/SkillEditorPage";

function normalizeReturnTo(rawHref: string | null | undefined): string {
  if (!rawHref || !rawHref.startsWith("/")) {
    return "/skills";
  }
  return rawHref;
}

function isWorkflowSkill(skill: SkillItem): boolean {
  return skill.skill_category === "workflow";
}

function isChartStudioSkill(skill: SkillItem): boolean {
  return (
    skill.skill_scope === "case"
    || (skill.execution_profile === "medical_strict"
      && (skill.runtime_adapter === "clinical_case"
        || skill.runtime_adapter === "clinical_event"
        || skill.capability_type === "chart_qc"
        || skill.capability_type === "clinical_event"))
    || skill.capability_type === "chart_qc"
    || skill.capability_type === "clinical_event"
    || skill.skill_category === "record"
    || skill.skill_category === "药学点评"
    || skill.skill_category === "医疗质控"
  );
}

export default function LegacySkillEditEntryPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const [skill, setSkill] = useState<SkillItem | null>(null);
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
        if (isWorkflowSkill(detail)) {
          router.replace(`/skill-studio/flow/${skillId}?returnTo=${encodeURIComponent(returnTo)}`);
          return;
        }
        setSkill(detail);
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

  if (!skill) {
    return (
      <div className="flex min-h-[50vh] items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (isChartStudioSkill(skill)) {
    return <ChartSkillWorkbenchV2 skillId={skillId} backHref={returnTo} />;
  }

  return <SkillEditorPage skillId={skillId} backHref={returnTo} />;
}
