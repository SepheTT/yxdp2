"use client";
import { useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { getFeatureFlags, listSkillVersions } from "@/lib/api";
import { Main } from "@/components/layout/main";
import GeneralWorkflowV2EditorPage from "./v2/GeneralWorkflowV2EditorPage";
import WorkflowV2ReadOnlyHistory from "./v2/WorkflowV2ReadOnlyHistory";
import { storedFormatForRequestedVersion } from "./workflow-format-dispatch";

type WorkflowEditorPageProps = { skillId?: string; entrySource?: string | null; returnTo?: string | null };
export function WorkflowEditorPage({skillId}: WorkflowEditorPageProps) {
  const query = useSearchParams();
  const versionId = query.get("version_id");
  const [state, setState] = useState<{enabled: boolean; format: string | null} | null>(null);
  useEffect(() => {
    let active = true;
    setState(null);
    void Promise.all([getFeatureFlags(), skillId ? listSkillVersions(skillId) : Promise.resolve([])])
      .then(([flags, versions]) => { if (active) setState({enabled: Boolean(flags.general_workflow_v2), format: skillId ? storedFormatForRequestedVersion(versions, versionId) ?? null : "general_workflow_v2"}); })
      .catch(() => { if (active) setState({enabled: false, format: null}); });
    return () => { active = false; };
  }, [skillId, versionId]);
  if (!state) return <Main>正在读取流程…</Main>;
  if (state.format !== "general_workflow_v2") return <Main>这个流程版本已不支持编辑，请从创建页新建工作流。</Main>;
  if (!state.enabled) return <WorkflowV2ReadOnlyHistory skillId={skillId} />;
  return <GeneralWorkflowV2EditorPage skillId={skillId} />;
}
export default WorkflowEditorPage;
