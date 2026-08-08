"use client";

import { useSearchParams } from "next/navigation";

import { UnifiedSkillRunPage } from "@/components/skill-run/UnifiedSkillRunPage";

export default function SkillRunEntryPage({
  params,
}: {
  params: { skillId: string };
}): JSX.Element {
  // The publish handoff opens 「立即运行」 on one exact published version. The
  // page passes it to the host, which re-validates and refuses an unusable pin
  // rather than quietly running whatever is published now.
  const searchParams = useSearchParams();
  const versionId = searchParams.get("skill_version_id") ?? searchParams.get("version_id");
  return <UnifiedSkillRunPage skillId={params.skillId} versionId={versionId} />;
}
