"use client";
import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { getFeatureFlags, listSkillVersions } from "@/lib/api";
import { Main } from "@/components/layout/main";
import WorkflowV2ReadOnlyHistory from "./v2/WorkflowV2ReadOnlyHistory";
import { storedFormatForRequestedVersion } from "./workflow-format-dispatch";

type WorkflowEditorPageProps = { skillId?: string; entrySource?: string | null; returnTo?: string | null };

// The old flow canvas retired with the fixed-workflow workspace. Old and
// bookmarked flow links open the published history read-only; nothing here edits.
export function WorkflowEditorPage({skillId}: WorkflowEditorPageProps) {
  const query = useSearchParams();
  const versionId = query.get("version_id");
  const [state, setState] = useState<{enabled: boolean; format: string | null} | null>(null);
  useEffect(() => {
    let active = true;
    setState(null);
    void Promise.all([getFeatureFlags(), skillId ? listSkillVersions(skillId) : Promise.resolve([])])
      .then(([flags, versions]) => { if (active) setState({enabled: Boolean(flags.general_workflow_v2), format: skillId ? storedFormatForRequestedVersion(versions, versionId) ?? null : null}); })
      .catch(() => { if (active) setState({enabled: false, format: null}); });
    return () => { active = false; };
  }, [skillId, versionId]);
  if (!state) return <Main>正在读取流程…</Main>;
  if (state.format === "__unreadable__" && versionId) return <Main>你打开的这个流程版本已找不到，可能已被删除；已发布的流程照常运行，要做新的流程请用新建技能。</Main>;
  if (state.format !== "general_workflow_v2") return <Main>{versionId ? "你打开的这个流程版本是旧格式，" : "这个流程版本是旧格式，"}不能在这里查看步骤；已发布的流程照常运行，要做新的流程请用新建技能。</Main>;
  return <WorkflowV2ReadOnlyHistory skillId={skillId} versionId={versionId} retired={state.enabled} />;
}
export default WorkflowEditorPage;
