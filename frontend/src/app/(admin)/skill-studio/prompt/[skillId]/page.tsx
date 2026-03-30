"use client";

import { useParams, useSearchParams } from "next/navigation";
import { SkillEditorPage } from "@/components/skill-editor/SkillEditorPage";
import { normalizeStudioReturnHref } from "@/lib/skill-studio-navigation";

export default function StudioPromptEditPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const searchParams = useSearchParams();
  return <SkillEditorPage skillId={skillId} backHref={normalizeStudioReturnHref(searchParams.get("returnTo"))} />;
}
