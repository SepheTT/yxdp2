"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import {
  createSkill,
  createSkillVersion,
  publishSkillVersion,
  setSkillVisibility,
  updateSkillMeta,
  type EntryShellPolicy,
  type SkillItem,
  type SkillVersion,
} from "@/lib/api";
import {
  buildCanonicalSkillFields,
  buildCanonicalVersionFields,
} from "../canonicalFields";
import type { WorkflowCatalogScope } from "./workflow-definition";

type RouterLike = {
  push: (href: string) => void;
  replace: (href: string) => void;
};

type UseWorkflowToolbarActionsOptions = {
  router: RouterLike;
  studioReturnHref: string;
  isEditMode: boolean;
  isAdmin: boolean;
  skillId?: string;
  skill: SkillItem | null;
  versions: SkillVersion[];
  selectedVersion: SkillVersion | null;
  selectedVersionId: string;
  createScope: WorkflowCatalogScope;
  skillName: string;
  workflowIntent: string;
  entryShellPolicy: EntryShellPolicy;
  draftWorkflowDefinition: Record<string, unknown> | null;
  currentValidationError: string | null;
  hasSkillNameChange: boolean;
  hasVersionChanges: boolean;
  hasUnsavedDraftChanges: boolean;
  applyVersion: (version: SkillVersion) => void;
  loadEditorData: (nextVersionId?: string) => Promise<void>;
  setError: (message: string | null) => void;
};

type UseWorkflowToolbarActionsResult = {
  saving: boolean;
  publishing: boolean;
  versionSwitchConfirmOpen: boolean;
  setVersionSwitchConfirmOpen: (open: boolean) => void;
  pendingVersion: SkillVersion | null;
  clearPendingVersion: () => void;
  leaveConfirmOpen: boolean;
  setLeaveConfirmOpen: (open: boolean) => void;
  requestVersionSwitch: (nextVersionId: string) => void;
  confirmVersionSwitch: () => void;
  requestLeaveEditor: () => void;
  confirmLeaveEditor: () => void;
  handleSave: () => Promise<void>;
  handlePublish: () => Promise<void>;
};

function slugifySkillCode(name: string): string {
  return name
    .trim()
    .toLowerCase()
    .replace(/[^\w\s-]/g, "")
    .replace(/[\s_]+/g, "-")
    .slice(0, 40) || "workflow";
}

export function useWorkflowToolbarActions({
  router,
  studioReturnHref,
  isEditMode,
  isAdmin,
  skillId,
  skill,
  versions,
  selectedVersion,
  selectedVersionId,
  createScope,
  skillName,
  workflowIntent,
  entryShellPolicy,
  draftWorkflowDefinition,
  currentValidationError,
  hasSkillNameChange,
  hasVersionChanges,
  hasUnsavedDraftChanges,
  applyVersion,
  loadEditorData,
  setError,
}: UseWorkflowToolbarActionsOptions): UseWorkflowToolbarActionsResult {
  const leaveIntentRef = useRef<"studio" | "history" | null>(null);
  const suppressNextPopStateRef = useRef(false);
  const allowHistoryLeaveRef = useRef(false);

  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [versionSwitchConfirmOpen, setVersionSwitchConfirmOpen] = useState(false);
  const [pendingVersionId, setPendingVersionId] = useState<string | null>(null);
  const [leaveConfirmOpen, setLeaveConfirmOpen] = useState(false);

  const pendingVersion = useMemo(
    () => pendingVersionId
      ? versions.find((item) => item.skill_version_id === pendingVersionId) ?? null
      : null,
    [pendingVersionId, versions],
  );

  const clearPendingVersion = useCallback(() => {
    setPendingVersionId(null);
  }, []);

  const requestVersionSwitch = useCallback((nextVersionId: string) => {
    if (nextVersionId === selectedVersionId) {
      return;
    }
    const next = versions.find((item) => item.skill_version_id === nextVersionId);
    if (!next) {
      return;
    }
    if (hasUnsavedDraftChanges) {
      setPendingVersionId(nextVersionId);
      setVersionSwitchConfirmOpen(true);
      return;
    }
    applyVersion(next);
  }, [applyVersion, hasUnsavedDraftChanges, selectedVersionId, versions]);

  const confirmVersionSwitch = useCallback(() => {
    if (!pendingVersionId) {
      setVersionSwitchConfirmOpen(false);
      return;
    }
    const next = versions.find((item) => item.skill_version_id === pendingVersionId);
    setVersionSwitchConfirmOpen(false);
    setPendingVersionId(null);
    if (next) {
      applyVersion(next);
    }
  }, [applyVersion, pendingVersionId, versions]);

  const requestLeaveEditor = useCallback(() => {
    if (hasUnsavedDraftChanges) {
      leaveIntentRef.current = "studio";
      setLeaveConfirmOpen(true);
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }, [hasUnsavedDraftChanges, router, studioReturnHref]);

  const confirmLeaveEditor = useCallback(() => {
    setLeaveConfirmOpen(false);
    if (leaveIntentRef.current === "history") {
      allowHistoryLeaveRef.current = true;
      window.history.back();
      leaveIntentRef.current = null;
      return;
    }
    leaveIntentRef.current = null;
    router.push(studioReturnHref);
  }, [router, studioReturnHref]);

  useEffect(() => {
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      if (!hasUnsavedDraftChanges) {
        return;
      }
      event.preventDefault();
      event.returnValue = "";
    };

    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
    };
  }, [hasUnsavedDraftChanges]);

  useEffect(() => {
    const handlePopState = () => {
      if (allowHistoryLeaveRef.current) {
        allowHistoryLeaveRef.current = false;
        return;
      }

      if (suppressNextPopStateRef.current) {
        suppressNextPopStateRef.current = false;
        return;
      }

      if (!hasUnsavedDraftChanges) {
        return;
      }

      leaveIntentRef.current = "history";
      setLeaveConfirmOpen(true);
      suppressNextPopStateRef.current = true;
      window.history.go(1);
    };

    window.addEventListener("popstate", handlePopState);
    return () => {
      window.removeEventListener("popstate", handlePopState);
    };
  }, [hasUnsavedDraftChanges]);

  const handleSave = useCallback(async () => {
    const validationError = currentValidationError;
    if (validationError) {
      setError(validationError);
      toast.error(validationError);
      return;
    }

    setSaving(true);
    setError(null);

    try {
      if (isEditMode && hasSkillNameChange && !hasVersionChanges && skillId) {
        await updateSkillMeta(skillId, {
          skill_name: skillName.trim(),
          ...buildCanonicalSkillFields({
            executionProfile: "general_flexible",
            skillKind: "workflow",
          }),
        });
        toast.success("技能名称已更新，无需新建版本");
        await loadEditorData(selectedVersionId || undefined);
        return;
      }

      if (isEditMode && !hasSkillNameChange && !hasVersionChanges) {
        toast.success("当前没有修改");
        return;
      }

      let nextSkillId = skillId;

      if (!nextSkillId) {
        const code = `${slugifySkillCode(skillName)}-${Date.now().toString(36)}`;
        const created = await createSkill({
          skill_name: skillName.trim(),
          skill_code: code,
          skill_category: "workflow",
          applicable_review_type: "general_task",
          execution_profile: "general_flexible",
          ...buildCanonicalSkillFields({
            executionProfile: "general_flexible",
            skillKind: "workflow",
          }),
        });
        nextSkillId = created.skill_id;

        if (createScope === "system" && isAdmin) {
          await setSkillVisibility(nextSkillId, "system");
        }
      } else if (skill && skillName.trim() !== skill.skill_name) {
        await updateSkillMeta(nextSkillId, {
          skill_name: skillName.trim(),
          ...buildCanonicalSkillFields({
            executionProfile: "general_flexible",
            skillKind: "workflow",
          }),
        });
      }

      if (!nextSkillId) {
        throw new Error("workflow skill id is missing after create");
      }

      const result = await createSkillVersion(nextSkillId, {
        runtime_mode: "workflow",
        clinical_intent: workflowIntent.trim() || undefined,
        workflow_definition: draftWorkflowDefinition,
        ...buildCanonicalVersionFields({
          executionProfile: "general_flexible",
          runtimeMode: "workflow",
          entryShellPolicy,
        }),
      });

      if (!skillId) {
        toast.success("workflow 已创建，继续进入版本编辑");
        router.replace(`/skill-studio/flow/${nextSkillId}`);
        return;
      }

      toast.success(`workflow 版本已保存: ${result.version_id.slice(0, 8)}`);
      await loadEditorData(result.version_id);
    } catch (err) {
      const message = err instanceof Error ? err.message : "保存失败";
      setError(message);
      toast.error(message);
    } finally {
      setSaving(false);
    }
  }, [
    createScope,
    currentValidationError,
    draftWorkflowDefinition,
    entryShellPolicy,
    hasSkillNameChange,
    hasVersionChanges,
    isAdmin,
    isEditMode,
    loadEditorData,
    router,
    selectedVersionId,
    setError,
    skill,
    skillId,
    skillName,
    workflowIntent,
  ]);

  const handlePublish = useCallback(async () => {
    if (!skillId || !selectedVersionId) {
      return;
    }

    setPublishing(true);
    setError(null);

    try {
      const result = await publishSkillVersion(skillId, selectedVersionId);
      if (result.warnings?.length) {
        toast.error(`发布成功，但有警告: ${result.warnings.join("; ")}`);
      } else {
        toast.success("workflow 已发布");
      }
      await loadEditorData(selectedVersionId);
    } catch (err) {
      const message = err instanceof Error ? err.message : "发布失败";
      setError(message);
      toast.error(message);
    } finally {
      setPublishing(false);
    }
  }, [loadEditorData, selectedVersionId, setError, skillId]);

  return {
    saving,
    publishing,
    versionSwitchConfirmOpen,
    setVersionSwitchConfirmOpen,
    pendingVersion,
    clearPendingVersion,
    leaveConfirmOpen,
    setLeaveConfirmOpen,
    requestVersionSwitch,
    confirmVersionSwitch,
    requestLeaveEditor,
    confirmLeaveEditor,
    handleSave,
    handlePublish,
  };
}
