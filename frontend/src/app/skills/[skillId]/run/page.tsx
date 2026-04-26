"use client";

import { UnifiedSkillRunPage } from "@/components/skill-run/UnifiedSkillRunPage";

export default function SkillRunEntryPage({
  params,
}: {
  params: { skillId: string };
}): JSX.Element {
  return <UnifiedSkillRunPage skillId={params.skillId} />;
}
