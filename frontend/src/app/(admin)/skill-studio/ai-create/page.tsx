"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { Main } from "@/components/layout/main";
import { CapabilityAuthoringShell } from "@/components/skill-studio/authoring/CapabilityAuthoringShell";
import { ReviseAuthoringEntry } from "@/components/skill-studio/authoring/ReviseAuthoringEntry";

export default function AICreatePage() {
  return <Main fixed className="gap-6 overflow-y-auto">
    <Suspense fallback={<div>加载中...</div>}><AICreateEntry /></Suspense>
  </Main>;
}

function AICreateEntry() {
  const searchParams = useSearchParams();
  // "用对话修改" deep-links here with an exact baseline version; revise skips
  // steps 1-2 and starts a session directly on that version.
  const reviseObjectType = searchParams.get("object_type");
  const reviseSkillId = searchParams.get("skill_id");
  const reviseVersionId = searchParams.get("version_id");
  if (
    searchParams.get("mode") === "revise" &&
    (reviseObjectType === "skill" || reviseObjectType === "workflow") &&
    reviseSkillId &&
    reviseVersionId
  ) {
    return (
      <ReviseAuthoringEntry
        objectType={reviseObjectType}
        skillId={reviseSkillId}
        versionId={reviseVersionId}
      />
    );
  }
  return <CapabilityAuthoringShell />;
}
