"use client";

import { useCallback, useEffect, type Dispatch, type SetStateAction } from "react";
import {
  getSkillDetail,
  listSkillVersions,
  type EntryShellPolicy,
  type SkillItem,
  type SkillVersion,
} from "@/lib/api";
import {
  buildLinearWorkflowDefinition,
  parseLinearWorkflowDefinition,
  type WorkflowConditionDraft,
  type WorkflowCatalogScope,
  type WorkflowStepDraft,
} from "./workflow-definition";
import type { WorkflowInsertTarget } from "./workflow-editor-types";

type UseWorkflowEditorSessionOptions = {
  isEditMode: boolean;
  skillId?: string;
  initialCreateScope: WorkflowCatalogScope;
  isAdmin: boolean;
  createScope: WorkflowCatalogScope;
  skillName: string;
  workflowIntent: string;
  steps: WorkflowStepDraft[];
  totalSkillSteps: number;
  conditionDraft: WorkflowConditionDraft | null;
  unsupportedReason: string | null;
  draftWorkflowDefinition: Record<string, unknown> | null;
  hasUnsavedDraftChanges: boolean;
  catalogInsertTarget: "main" | "yes" | "no";
  selectedCanvasNodeId: string | null;
  clearRunOverlay: () => void;
  setLoading: Dispatch<SetStateAction<boolean>>;
  setError: Dispatch<SetStateAction<string | null>>;
  setSkill: Dispatch<SetStateAction<SkillItem | null>>;
  setSkillName: Dispatch<SetStateAction<string>>;
  setVersions: Dispatch<SetStateAction<SkillVersion[]>>;
  setSelectedVersionId: Dispatch<SetStateAction<string>>;
  setWorkflowIntent: Dispatch<SetStateAction<string>>;
  setEntryShellPolicy: Dispatch<SetStateAction<EntryShellPolicy>>;
  setCreateScope: Dispatch<SetStateAction<WorkflowCatalogScope>>;
  setSteps: Dispatch<SetStateAction<WorkflowStepDraft[]>>;
  setConditionDraft: Dispatch<SetStateAction<WorkflowConditionDraft | null>>;
  setSelectedCanvasNodeId: Dispatch<SetStateAction<string | null>>;
  setCatalogInsertTarget: (value: WorkflowInsertTarget) => void;
  setUnsupportedReason: Dispatch<SetStateAction<string | null>>;
  setRawWorkflowPreview: Dispatch<SetStateAction<string>>;
};

type UseWorkflowEditorSessionResult = {
  applyVersion: (version: SkillVersion) => void;
  loadEditorData: (nextVersionId?: string) => Promise<void>;
};

export function useWorkflowEditorSession({
  isEditMode,
  skillId,
  initialCreateScope,
  isAdmin,
  createScope,
  skillName,
  workflowIntent,
  steps,
  totalSkillSteps,
  conditionDraft,
  unsupportedReason,
  draftWorkflowDefinition,
  hasUnsavedDraftChanges,
  catalogInsertTarget,
  selectedCanvasNodeId,
  clearRunOverlay,
  setLoading,
  setError,
  setSkill,
  setSkillName,
  setVersions,
  setSelectedVersionId,
  setWorkflowIntent,
  setEntryShellPolicy,
  setCreateScope,
  setSteps,
  setConditionDraft,
  setSelectedCanvasNodeId,
  setCatalogInsertTarget,
  setUnsupportedReason,
  setRawWorkflowPreview,
}: UseWorkflowEditorSessionOptions): UseWorkflowEditorSessionResult {
  const applyVersion = useCallback((version: SkillVersion) => {
    clearRunOverlay();
    setSelectedVersionId(version.skill_version_id);
    setWorkflowIntent(version.clinical_intent ?? "");
    setEntryShellPolicy(version.entry_shell_policy ?? "auto");
    setSelectedCanvasNodeId(null);

    if (version.runtime_mode !== "workflow") {
      setSteps([]);
      setConditionDraft(null);
      setUnsupportedReason(null);
      setRawWorkflowPreview("{}");
      return;
    }

    const parsed = parseLinearWorkflowDefinition(version.compiled_dsl);
    if (parsed.supported) {
      setSteps(parsed.steps);
      setConditionDraft(parsed.condition);
      setUnsupportedReason(null);
    } else {
      setSteps([]);
      setConditionDraft(null);
      setUnsupportedReason(parsed.reason ?? "当前 workflow 无法在 beta 编辑器中修改");
    }
    setRawWorkflowPreview(JSON.stringify(version.compiled_dsl ?? {}, null, 2));
  }, [
    clearRunOverlay,
    setConditionDraft,
    setRawWorkflowPreview,
    setSelectedCanvasNodeId,
    setSelectedVersionId,
    setEntryShellPolicy,
    setSteps,
    setUnsupportedReason,
    setWorkflowIntent,
  ]);

  const loadEditorData = useCallback(async (nextVersionId?: string) => {
    if (!skillId) {
      return;
    }

    setLoading(true);
    setError(null);
    try {
      const [skillData, versionList] = await Promise.all([
        getSkillDetail(skillId),
        listSkillVersions(skillId),
      ]);

      setSkill(skillData);
      setSkillName(skillData.skill_name);
      setVersions(versionList);

      const targetVersion = nextVersionId
        ? versionList.find((item) => item.skill_version_id === nextVersionId)
        : versionList.find((item) => item.runtime_mode === "workflow")
          ?? versionList.find((item) => item.is_published)
          ?? versionList[0];

      if (targetVersion) {
        applyVersion(targetVersion);
      } else {
        setSelectedVersionId("");
        setWorkflowIntent("");
        setEntryShellPolicy("auto");
        setSteps([]);
        setConditionDraft(null);
        setUnsupportedReason(null);
        setRawWorkflowPreview("{}");
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载 workflow 失败");
    } finally {
      setLoading(false);
    }
  }, [
    applyVersion,
    setConditionDraft,
    setError,
    setLoading,
    setRawWorkflowPreview,
    setSelectedVersionId,
    setEntryShellPolicy,
    setSkill,
    setSkillName,
    setSteps,
    setUnsupportedReason,
    setVersions,
    setWorkflowIntent,
    skillId,
  ]);

  useEffect(() => {
    if (isEditMode) {
      void loadEditorData();
      return;
    }

    setLoading(false);
    setSkill(null);
    setVersions([]);
    setSelectedVersionId("");
    setEntryShellPolicy("auto");
    setConditionDraft(null);
    setUnsupportedReason(null);
    setRawWorkflowPreview(JSON.stringify(buildLinearWorkflowDefinition([], null), null, 2));
    clearRunOverlay();
  }, [
    clearRunOverlay,
    isEditMode,
    loadEditorData,
    setConditionDraft,
    setLoading,
    setRawWorkflowPreview,
    setSelectedVersionId,
    setEntryShellPolicy,
    setSkill,
    setUnsupportedReason,
    setVersions,
    skillId,
  ]);

  useEffect(() => {
    if (!isEditMode && !isAdmin && createScope === "system") {
      setCreateScope("user");
    }
  }, [createScope, isAdmin, isEditMode, setCreateScope]);

  useEffect(() => {
    if (isEditMode || hasUnsavedDraftChanges) {
      return;
    }
    if (skillName.trim() || workflowIntent.trim() || totalSkillSteps > 0 || conditionDraft) {
      return;
    }
    const nextScope = initialCreateScope === "system" && !isAdmin ? "user" : initialCreateScope;
    if (createScope !== nextScope) {
      setCreateScope(nextScope);
    }
  }, [
    conditionDraft,
    createScope,
    hasUnsavedDraftChanges,
    initialCreateScope,
    isAdmin,
    isEditMode,
    setCreateScope,
    skillName,
    totalSkillSteps,
    workflowIntent,
  ]);

  useEffect(() => {
    if (!unsupportedReason) {
      setRawWorkflowPreview(JSON.stringify(draftWorkflowDefinition, null, 2));
    }
  }, [draftWorkflowDefinition, setRawWorkflowPreview, unsupportedReason]);

  useEffect(() => {
    if (!conditionDraft && catalogInsertTarget !== "main") {
      setCatalogInsertTarget("main");
    }
  }, [catalogInsertTarget, conditionDraft, setCatalogInsertTarget]);

  useEffect(() => {
    if (!selectedCanvasNodeId) {
      return;
    }

    const supportedNodeIds = new Set<string>([
      ...steps.map((step) => step.nodeId),
      ...(conditionDraft ? [conditionDraft.nodeId, ...conditionDraft.yesSteps.map((step) => step.nodeId), ...conditionDraft.noSteps.map((step) => step.nodeId)] : []),
    ]);

    if (
      selectedCanvasNodeId !== "start_1"
      && selectedCanvasNodeId !== "end_1"
      && !supportedNodeIds.has(selectedCanvasNodeId)
    ) {
      setSelectedCanvasNodeId(null);
    }
  }, [conditionDraft, selectedCanvasNodeId, setSelectedCanvasNodeId, steps]);

  return {
    applyVersion,
    loadEditorData,
  };
}
