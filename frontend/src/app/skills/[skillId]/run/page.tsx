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
  const encounterId = searchParams.get("encounter_id");
  const recordVersionId = searchParams.get("record_version_id");
  return <UnifiedSkillRunPage skillId={params.skillId} versionId={versionId}
    batchSelectionKey={searchParams.get('batch_selection')}
    batchInitiallyOpen={searchParams.get('batch') === '1'}
    preselectedFileId={searchParams.get('file_id')}
    fromRunId={searchParams.get('from_run')}
    valuesFromRunId={searchParams.get('values_from')}
    runAgain={searchParams.get('rerun') === '1'}
    fixedEncounter={encounterId && recordVersionId ? { encounter_id: encounterId, version_id: recordVersionId } : null} />;
}
