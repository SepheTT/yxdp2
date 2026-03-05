"use client";

import { useParams } from "next/navigation";
import { SkillEditorPage } from "@/components/skill-editor/SkillEditorPage";

export default function StudioPromptEditPage() {
  const { skillId } = useParams<{ skillId: string }>();
  return <SkillEditorPage skillId={skillId} backHref="/skill-studio" />;
}
