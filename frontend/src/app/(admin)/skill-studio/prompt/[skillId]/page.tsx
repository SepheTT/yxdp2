"use client";

import { useParams, useSearchParams } from "next/navigation";
import { SkillEditorPage } from "@/components/skill-editor/SkillEditorPage";

export default function StudioPromptEditPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  return <SkillEditorPage skillId={skillId} backHref={searchParams.get("returnTo") || "/skill-studio"} />;
}
