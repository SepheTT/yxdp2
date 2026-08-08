"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import {
  Boxes,
  GitBranch,
  Loader2,
  X,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import {
  getFeatureFlags,
  listSkillVersions,
  type SkillItem,
  type SkillVersion,
  type EntryShellPolicy,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import {
  buildLinearWorkflowDefinition,
  canonicalizeLinearWorkflowDefinition,
  countWorkflowSkillSteps,
  createWorkflowStep,
  flattenWorkflowSteps,
  formatWorkflowDefinitionText,
  parseLinearWorkflowDefinition,
  parseWorkflowDefinitionText,
  parseWorkflowDiagnostics,
  type WorkflowConditionDraft,
  type WorkflowCatalogScope,
  type WorkflowDiagnostics,
  type WorkflowStepDraft,
} from "./workflow-definition";
import { WorkflowCanvas } from "./WorkflowCanvas";
import { WorkflowDraftStatusPanel } from "./WorkflowDraftStatusPanel";
import { WorkflowFullDetailDrawer } from "./WorkflowFullDetailDrawer";
import { WorkflowCanvasContextMenu, type ContextMenuState } from "./WorkflowCanvasContextMenu";
import { WorkflowNodeEditPanel } from "./WorkflowNodeEditPanel";
import { WorkflowNodePanel } from "./WorkflowNodePanel";
import { WorkflowNodeInspector } from "./WorkflowNodeInspector";
import { WorkflowPropertyPanel } from "./WorkflowPropertyPanel";
import { WorkflowRuntimeSheet } from "./WorkflowRuntimeSheet";
import { WorkflowSettingsDialog } from "./WorkflowSettingsDialog";
import { WorkflowStatusBar } from "./WorkflowStatusBar";
import { WorkflowStepDetailsPanel } from "./WorkflowStepDetailsPanel";
import { WorkflowToolbar } from "./WorkflowToolbar";
import {
  formatWorkflowRunTimestamp,
} from "./workflow-run-presenters";
import { useWorkflowCatalog } from "./useWorkflowCatalog";
import { useWorkflowDraftAnalysis } from "./useWorkflowDraftAnalysis";
import { useWorkflowEditorActions } from "./useWorkflowEditorActions";
import { useWorkflowEditorSession } from "./useWorkflowEditorSession";
import { useWorkflowInspectorState } from "./useWorkflowInspectorState";
import { useWorkflowRunOverlay } from "./useWorkflowRunOverlay";
import { useWorkflowToolbarActions } from "./useWorkflowToolbarActions";
import { useWorkflowHistory } from "./useWorkflowHistory";
import { useWorkflowWorkspaceInteractions } from "./useWorkflowWorkspaceInteractions";
import { cn } from "@/lib/utils";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { normalizeStudioReturnHref, withStudioReturnTo } from "@/lib/skill-studio-navigation";
import { GeneralWorkflowEditorPage } from "./GeneralWorkflowEditorPage";
import GeneralWorkflowV2EditorPage from "./v2/GeneralWorkflowV2EditorPage";
import WorkflowV2ReadOnlyHistory from "./v2/WorkflowV2ReadOnlyHistory";
import {
  WORKFLOW_FORMAT_UNSUPPORTED_MESSAGE,
  resolveWorkflowEditorFormat,
  storedFormatForRequestedVersion,
  type WorkflowEditorFormat,
} from "./workflow-format-dispatch";

type WorkflowEditorPageProps = {
  skillId?: string;
  initialCreateScope?: WorkflowCatalogScope;
  entrySource?: string | null;
  returnTo?: string | null;
};

function visibilityToCatalogScope(visibility: string | null | undefined): WorkflowCatalogScope {
  return visibility === "system" ? "system" : "user";
}

function describeVisibility(visibility: string | null | undefined): string {
  if (visibility === "system") return "系统";
  if (visibility === "shared") return "共享";
  return "个人";
}

function buildWorkspaceGridTemplateColumns({
  showCatalogPanel,
  showPropertyPanel,
  catalogPanelCollapsed,
  propertyPanelCollapsed,
  catalogPanelWidth,
  propertyPanelWidth,
}: {
  showCatalogPanel: boolean;
  showPropertyPanel: boolean;
  catalogPanelCollapsed: boolean;
  propertyPanelCollapsed: boolean;
  catalogPanelWidth: number;
  propertyPanelWidth: number;
}): string {
  const columns: string[] = [];

  if (showCatalogPanel) {
    columns.push(catalogPanelCollapsed ? "48px" : `${catalogPanelWidth}px`);
  }

  columns.push("minmax(0, 1fr)");

  if (showPropertyPanel) {
    columns.push(propertyPanelCollapsed ? "48px" : `${propertyPanelWidth}px`);
  }

  return columns.join(" ");
}

export function LegacyWorkflowEditorPage({ skillId, initialCreateScope = "user", entrySource = null, returnTo = null }: WorkflowEditorPageProps) {
  const router = useRouter();
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isEditMode = Boolean(skillId);

  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState("");
  const [loading, setLoading] = useState(isEditMode);
  const [error, setError] = useState<string | null>(null);
  const [skillName, setSkillName] = useState("");
  const [workflowIntent, setWorkflowIntent] = useState("");
  const [entryShellPolicy, setEntryShellPolicy] = useState<EntryShellPolicy>("auto");
  const [createScope, setCreateScope] = useState<WorkflowCatalogScope>(initialCreateScope);
  const [steps, setSteps] = useState<WorkflowStepDraft[]>([]);
  const [conditionDraft, setConditionDraft] = useState<WorkflowConditionDraft | null>(null);
  const [selectedCanvasNodeId, setSelectedCanvasNodeId] = useState<string | null>(null);
  const [catalogPanelCollapsed, setCatalogPanelCollapsed] = useState(false);
  const [propertyPanelCollapsed, setPropertyPanelCollapsed] = useState(false);
  const [settingsDialogOpen, setSettingsDialogOpen] = useState(false);
  const [detailDrawerOpen, setDetailDrawerOpen] = useState(false);
  const [runtimeSheetOpen, setRuntimeSheetOpen] = useState(false);
  const [pendingDetailNodeId, setPendingDetailNodeId] = useState<string | null>(null);
  const [unsupportedReason, setUnsupportedReason] = useState<string | null>(null);
  const [rawWorkflowPreview, setRawWorkflowPreview] = useState("{}");
  const [contextMenuState, setContextMenuState] = useState<ContextMenuState>(null);

  const selectedVersion = versions.find((item) => item.skill_version_id === selectedVersionId) ?? null;
  const latestPublishedVersion = versions.find((item) => item.is_published) ?? null;
  const catalogScope = isEditMode
    ? visibilityToCatalogScope(skill?.visibility_scope)
    : createScope;
  const allDraftSteps = flattenWorkflowSteps(steps, conditionDraft);
  const totalSkillSteps = countWorkflowSkillSteps(steps, conditionDraft);
  const handleCatalogError = useCallback((message: string) => {
    setError(message);
  }, []);
  const {
    catalogLoading,
    availableSkills,
    catalogQuery,
    setCatalogQuery,
    catalogVisibilityFilter,
    setCatalogVisibilityFilter,
    catalogUsageFilter,
    setCatalogUsageFilter,
    catalogInsertTarget,
    setCatalogInsertTarget,
    filteredCatalog,
    catalogCounts,
    catalogUsageCounts,
    usedSkillCounts,
    draggedCatalogSkill,
    beginCatalogDrag,
    endCatalogDrag,
    addCatalogSkill,
    effectiveCatalogInsertTarget,
    catalogTargetLabel,
    resetCatalogFilters,
  } = useWorkflowCatalog({
    catalogScope,
    conditionDraft,
    allDraftSteps,
    onAddMainStep: (seed) => {
      const nextStep = createWorkflowStep(seed, allDraftSteps);
      setSteps((current) => [...current, nextStep]);
      setSelectedCanvasNodeId(nextStep.nodeId);
    },
    onAddBranchStep: (branch, seed) => {
      if (!conditionDraft) {
        return;
      }
      const nextStep = createWorkflowStep(seed, allDraftSteps);
      setConditionDraft((current) => {
        if (!current) return current;
        const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
        return branch === "yes"
          ? { ...current, yesSteps: [...branchSteps, nextStep] }
          : { ...current, noSteps: [...branchSteps, nextStep] };
      });
      setSelectedCanvasNodeId(nextStep.nodeId);
    },
    onError: handleCatalogError,
  });
  const {
    recentWorkflowRuns,
    recentRunsLoading,
    recentRunsError,
    selectedRunOverlayId,
    selectedRunOverlayDetail,
    selectedRunOverlayLoading,
    selectedRunOverlayError,
    selectedRunOverlaySummary,
    selectedRunOverlayTrace,
    selectedRunOverlayLabel,
    loadRecentWorkflowRuns,
    loadRunOverlay,
    selectRunOverlay,
    clearRunOverlay,
  } = useWorkflowRunOverlay({
    isEditMode,
    skillId,
    skillVersionId: selectedVersionId || undefined,
    onAutoFocusNode: (nodeId) => setSelectedCanvasNodeId(nodeId),
  });
  const rawWorkflowMode = Boolean(unsupportedReason);
  const rawWorkflowParse = useMemo(
    () => rawWorkflowMode
      ? parseWorkflowDefinitionText(rawWorkflowPreview)
      : { definition: null, error: null },
    [rawWorkflowMode, rawWorkflowPreview],
  );
  const rawWorkflowDefinition = rawWorkflowParse.definition;
  const rawWorkflowValidationError = rawWorkflowParse.error;
  const draftWorkflowDefinition = rawWorkflowMode
    ? rawWorkflowDefinition
    : buildLinearWorkflowDefinition(steps, conditionDraft);
  const normalizedSelectedWorkflowDefinition = selectedVersion?.runtime_mode === "workflow"
    ? (
      rawWorkflowMode
        ? parseWorkflowDefinitionText(formatWorkflowDefinitionText(selectedVersion.compiled_dsl)).definition
        : canonicalizeLinearWorkflowDefinition(selectedVersion.compiled_dsl)
    )
    : null;
  const rawWorkflowCanSwitchToCanvas = useMemo(() => {
    if (!rawWorkflowMode || !rawWorkflowDefinition) {
      return false;
    }
    return parseLinearWorkflowDefinition(rawWorkflowDefinition).supported;
  }, [rawWorkflowDefinition, rawWorkflowMode]);
  const rawWorkflowDiagnostics: WorkflowDiagnostics | null = useMemo(() => {
    if (!rawWorkflowMode || !rawWorkflowDefinition) {
      return null;
    }
    return parseWorkflowDiagnostics(rawWorkflowDefinition);
  }, [rawWorkflowDefinition, rawWorkflowMode]);
  const hasSkillNameChange = Boolean(
    isEditMode &&
    skill &&
    skillName.trim() !== skill.skill_name,
  );
  const hasVersionChanges = Boolean(
    !isEditMode
      || (
        selectedVersion?.runtime_mode === "workflow"
          ? (
            workflowIntent.trim() !== (selectedVersion?.clinical_intent ?? "").trim()
            || JSON.stringify(draftWorkflowDefinition ?? null) !== JSON.stringify(normalizedSelectedWorkflowDefinition ?? null)
          )
          : totalSkillSteps > 0 || Boolean(conditionDraft)
      ),
  );
  const editingNonWorkflowSeed = Boolean(
    isEditMode &&
    selectedVersion &&
    selectedVersion.runtime_mode !== "workflow" &&
    totalSkillSteps === 0 &&
    !conditionDraft,
  );
  const isMetaOnlySave = Boolean(isEditMode && hasSkillNameChange && !hasVersionChanges);
  const {
    skillOptions,
    quickStartSkills,
    referenceAnalysis,
    mainStepTemplateReferenceOptions,
    yesStepTemplateReferenceOptions,
    noStepTemplateReferenceOptions,
    mainStepFeedback,
    yesStepFeedback,
    noStepFeedback,
    mainStepAdvancedReferenceCounts,
    yesStepAdvancedReferenceCounts,
    noStepAdvancedReferenceCounts,
    conditionIssues,
    canAddCondition,
    conditionGateMessage,
    draftValidationIssues,
    draftWarnings,
    currentValidationError,
    yesBranchErrorCount,
    yesBranchWarningCount,
    noBranchErrorCount,
    noBranchWarningCount,
  } = useWorkflowDraftAnalysis({
    allDraftSteps,
    steps,
    conditionDraft,
    availableSkills,
    skillName,
    totalSkillSteps,
    unsupportedReason,
    rawWorkflowMode,
    rawWorkflowValidationError,
    isMetaOnlySave,
  });
  const hasUnsavedDraftChanges = Boolean(isEditMode && (hasSkillNameChange || hasVersionChanges));
  const publishBlockedByUnsavedChanges = Boolean(isEditMode && hasUnsavedDraftChanges);
  const {
    canvasNodeFeedback,
    selectedCanvasTarget,
    inspectableCanvasNodes,
    issueNodeIds,
    warningNodeIds,
    selectedInspectableNode,
    propertyPanelSummary,
    selectedIssueIndex,
    selectedWarningIndex,
    selectedRuntimeStep,
    selectedRuntimeSummary,
    selectedCanvasContext,
  } = useWorkflowInspectorState({
    steps,
    conditionDraft,
    selectedCanvasNodeId,
    mainStepFeedback,
    yesStepFeedback,
    noStepFeedback,
    conditionIssues,
    selectedRunOverlayTrace,
    selectedRunOverlayDetail,
    isEditMode,
  });
  const studioReturnHref = normalizeStudioReturnHref(returnTo);

  const {
    applyVersion,
    loadEditorData,
  } = useWorkflowEditorSession({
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
  });

  const {
    viewportWidth,
    focusCatalogForTarget,
    scrollToWorkflowNode,
    selectCanvasNode,
    cycleInspectableNodes,
  } = useWorkflowWorkspaceInteractions({
    conditionDraft,
    catalogPanelCollapsed,
    propertyPanelCollapsed,
    selectedCanvasNodeId,
    setCatalogPanelCollapsed,
    setCatalogInsertTarget,
    setPropertyPanelCollapsed,
    setSelectedCanvasNodeId,
  });
  const showCatalogPanel = !unsupportedReason;
  const showPropertyPanel = !unsupportedReason && (isEditMode || Boolean(selectedCanvasNodeId));
  const catalogPanelWidth = 240;
  const propertyPanelWidth = viewportWidth >= 1440 ? 400 : 360;
  const workspaceGridStyle = useMemo<CSSProperties>(() => ({
    gridTemplateColumns: buildWorkspaceGridTemplateColumns({
      showCatalogPanel,
      showPropertyPanel,
      catalogPanelCollapsed,
      propertyPanelCollapsed,
      catalogPanelWidth,
      propertyPanelWidth,
    }),
  }), [
    catalogPanelCollapsed,
    catalogPanelWidth,
    propertyPanelCollapsed,
    propertyPanelWidth,
    showCatalogPanel,
    showPropertyPanel,
  ]);
  const lastRunStatus = selectedRunOverlaySummary?.status
    ?? selectedRunOverlayDetail?.status
    ?? recentWorkflowRuns[0]?.status
    ?? null;
  const lastRunLabel = selectedRunOverlayLabel
    || (recentWorkflowRuns[0] ? formatWorkflowRunTimestamp(recentWorkflowRuns[0].created_at) : null);
  const showStatusBar = Boolean(
    isEditMode
    && !unsupportedReason
    && selectedVersion?.runtime_mode === "workflow",
  );

  function revertDraftToSelectedVersion() {
    if (!selectedVersion) {
      return;
    }
    setError(null);
    applyVersion(selectedVersion);
    resetHistory();
  }

  function handleFormatRawWorkflow() {
    if (!rawWorkflowDefinition) {
      return;
    }
    setRawWorkflowPreview(formatWorkflowDefinitionText(rawWorkflowDefinition));
  }

  const [rawValidationShown, setRawValidationShown] = useState(false);
  function handleValidateRawWorkflow() {
    setRawValidationShown(true);
  }

  function handleSwitchRawWorkflowToCanvas() {
    if (!rawWorkflowDefinition) {
      return;
    }
    const parsed = parseLinearWorkflowDefinition(rawWorkflowDefinition);
    if (!parsed.supported) {
      return;
    }
    setSteps(parsed.steps);
    setConditionDraft(parsed.condition);
    setUnsupportedReason(null);
    setSelectedCanvasNodeId(null);
    setRawWorkflowPreview(formatWorkflowDefinitionText(rawWorkflowDefinition));
    resetHistory();
  }

  const {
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
  } = useWorkflowToolbarActions({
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
  });

  const saveDisabled = saving || Boolean(currentValidationError) || (editingNonWorkflowSeed && !hasSkillNameChange);
  const publishDisabled = (
    publishing
    || !selectedVersionId
    || publishBlockedByUnsavedChanges
    || selectedVersion?.runtime_mode !== "workflow"
    || Boolean(currentValidationError)
  );
  const saveHint = currentValidationError || (
    editingNonWorkflowSeed && !hasSkillNameChange
      ? "当前版本不是流程版本。先添加至少一个流程步骤后，才能保存为新版本。"
      : null
  );
  const publishHint = !selectedVersionId
    ? "先保存一个流程版本，再执行发布。"
    : currentValidationError
      ? currentValidationError
      : publishBlockedByUnsavedChanges
        ? "当前草稿还有未保存修改，请先保存成新版本，再发布刚保存的版本。"
        : selectedVersion?.runtime_mode !== "workflow"
          ? "当前选中的版本不是流程版本，不能直接发布为流程版本。"
          : null;
  const latestPublishedRunHref = isEditMode && skillId && latestPublishedVersion
    ? withStudioReturnTo(
        getSkillPrimaryRunHref(
          skillId,
          latestPublishedVersion.preferred_entry_shell ?? null,
          latestPublishedVersion.launch_contract,
        ),
        studioReturnHref,
      )
    : null;
  const latestPublishedRunLabel = latestPublishedVersion
    ? `运行最新发布版本 (${latestPublishedVersion.version_label})`
    : "运行最新发布版本";
  const latestPublishedRunHint = !isEditMode
    ? "保存并创建流程后，才能进入运行页。"
    : !latestPublishedVersion
      ? "还没有已发布版本。请先保存并发布一个流程版本。"
      : latestPublishedVersion.skill_version_id !== selectedVersionId
        ? `运行的是最新发布版本 ${latestPublishedVersion.version_label}，不是当前查看的版本。`
        : `运行最新发布版本 ${latestPublishedVersion.version_label}。`;
  const runtimePanelDisabled = !selectedVersionId || selectedVersion?.runtime_mode !== "workflow";
  const runtimePanelHint = !selectedVersionId
    ? "先切到一个流程版本，才能查看这版的历史运行。"
    : selectedVersion?.runtime_mode !== "workflow"
      ? "当前选中的版本不是流程版本，不能查看流程调试覆盖层。"
      : "查看当前选中版本的历史运行，并把轨迹覆盖到画布。";
  const {
    pushSnapshot: pushHistorySnapshot,
    undo: historyUndo,
    redo: historyRedo,
    canUndo,
    canRedo,
    undoCount,
    resetHistory,
  } = useWorkflowHistory();

  const snapshotBeforeMutate = useCallback(() => {
    pushHistorySnapshot({ steps, conditionDraft }, false);
  }, [conditionDraft, pushHistorySnapshot, steps]);

  const snapshotBeforeDebouncedMutate = useCallback(() => {
    pushHistorySnapshot({ steps, conditionDraft }, true);
  }, [conditionDraft, pushHistorySnapshot, steps]);

  const applyHistorySnapshot = useCallback((snapshot: { steps: WorkflowStepDraft[]; conditionDraft: WorkflowConditionDraft | null }) => {
    setSteps(snapshot.steps);
    setConditionDraft(snapshot.conditionDraft);
  }, [setConditionDraft, setSteps]);

  const handleUndo = useCallback(() => {
    historyUndo(() => ({ steps, conditionDraft }), applyHistorySnapshot);
  }, [applyHistorySnapshot, conditionDraft, historyUndo, steps]);

  const handleRedo = useCallback(() => {
    historyRedo(() => ({ steps, conditionDraft }), applyHistorySnapshot);
  }, [applyHistorySnapshot, conditionDraft, historyRedo, steps]);

  useEffect(() => {
    const handler = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z") return;
      const el = document.activeElement;
      if (el) {
        const tag = el.tagName.toLowerCase();
        if (tag === "input" || tag === "textarea" || tag === "select" || (el as HTMLElement).isContentEditable) return;
        // Don't fire when focus is inside a dialog, dropdown, or popover overlay
        if (el.closest("[role='dialog']") || el.closest("[role='menu']") || el.closest("[role='listbox']")) return;
      }
      // Only fire when focus is within the canvas region or the quick-edit overlay — not toolbar or right panel
      if (el) {
        const inCanvas = (el as HTMLElement).closest?.("[data-testid='workflow-canvas-region']");
        const inEditPanel = (el as HTMLElement).closest?.("[data-testid='workflow-node-edit-panel']");
        if (!inCanvas && !inEditPanel) return;
      }
      e.preventDefault();
      if (e.shiftKey) {
        handleRedo();
      } else {
        handleUndo();
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [handleRedo, handleUndo]);

  const {
    updateStep,
    addStep,
    duplicateStep,
    insertStepAfter,
    addCondition,
    updateCondition,
    requestRemoveCondition,
    updateBranchStep,
    addBranchStep,
    insertBranchStepAfter,
    duplicateBranchStep,
    copyBranchToOther,
    swapConditionBranches,
    requestMoveMainStepToBranch,
    requestMoveBranchStepToMain,
    requestMoveBranchStepToOtherBranch,
    requestMoveBranchStep,
    requestRemoveBranchStep,
    requestMoveStep,
    requestRemoveStep,
    requestResetStep,
    requestResetBranchStep,
    requestClearBranch,
    requestRevertDraft,
    destructiveConfirmOpen,
    pendingDestructiveAction,
    setDestructiveConfirmOpen,
    setPendingDestructiveAction,
    confirmDestructiveAction,
    destructiveDialogTitle,
    destructiveDialogDescription,
    destructiveConfirmLabel,
  } = useWorkflowEditorActions({
    allDraftSteps,
    steps,
    conditionDraft,
    canAddCondition,
    referenceAnalysis,
    selectedVersionLabel: selectedVersion?.version_label ?? null,
    hasUnsavedDraftChanges,
    onRevertDraft: revertDraftToSelectedVersion,
    onBeforeMutate: snapshotBeforeMutate,
    onBeforeDebouncedMutate: snapshotBeforeDebouncedMutate,
    setSteps,
    setConditionDraft,
    setSelectedCanvasNodeId,
  });

  function resolveCanvasTarget(nodeId: string | null): import("./workflow-editor-types").SelectedCanvasTarget | null {
    if (!nodeId) return null;
    if (nodeId === "start_1") return { kind: "start" };
    if (nodeId === "end_1") return { kind: "end" };
    const mainIdx = steps.findIndex((s) => s.nodeId === nodeId);
    if (mainIdx >= 0) return { kind: "main-step", index: mainIdx, step: steps[mainIdx]! };
    if (conditionDraft?.nodeId === nodeId) return { kind: "condition", condition: conditionDraft };
    const yesIdx = conditionDraft?.yesSteps.findIndex((s) => s.nodeId === nodeId) ?? -1;
    if (yesIdx >= 0 && conditionDraft) return { kind: "branch-step", branch: "yes", index: yesIdx, step: conditionDraft.yesSteps[yesIdx]! };
    const noIdx = conditionDraft?.noSteps.findIndex((s) => s.nodeId === nodeId) ?? -1;
    if (noIdx >= 0 && conditionDraft) return { kind: "branch-step", branch: "no", index: noIdx, step: conditionDraft.noSteps[noIdx]! };
    return null;
  }

  function openFullDetail(nodeId?: string | null) {
    if (nodeId) {
      setSelectedCanvasNodeId(nodeId);
      setPendingDetailNodeId(nodeId);
    }
    setDetailDrawerOpen(true);
  }

  useEffect(() => {
    resetHistory();
  }, [resetHistory, selectedVersionId]);

  useEffect(() => {
    if (!detailDrawerOpen || !pendingDetailNodeId) {
      return;
    }
    const targetNodeId = pendingDetailNodeId;
    const timer = window.setTimeout(() => {
      scrollToWorkflowNode(targetNodeId);
      setPendingDetailNodeId((current) => (current === targetNodeId ? null : current));
    }, 80);
    return () => window.clearTimeout(timer);
  }, [detailDrawerOpen, pendingDetailNodeId, scrollToWorkflowNode]);

  useEffect(() => {
    if (!runtimeSheetOpen || selectedRunOverlayId || !recentWorkflowRuns[0]) {
      return;
    }
    selectRunOverlay(recentWorkflowRuns[0].run_id);
  }, [recentWorkflowRuns, runtimeSheetOpen, selectRunOverlay, selectedRunOverlayId]);

  if (loading) {
    return (
      <>
        <Header breadcrumbs={[{ label: "创作中心", href: studioReturnHref }, { label: "流程编辑器" }]} />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </Main>
      </>
    );
  }

  if (isEditMode && !skill) {
    return (
      <>
        <Header breadcrumbs={[{ label: "创作中心", href: studioReturnHref }, { label: "流程编辑器" }]} />
        <Main className="flex min-h-[40vh] items-center justify-center">
          <div className="space-y-3 text-center">
            <p className="text-lg font-medium text-foreground">{error || "技能不存在或无权访问"}</p>
            <Link href={studioReturnHref}>
              <Button variant="outline">返回创作中心</Button>
            </Link>
          </div>
        </Main>
      </>
    );
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "创作中心", href: hasUnsavedDraftChanges ? undefined : studioReturnHref },
          { label: "流程编辑器", href: hasUnsavedDraftChanges ? undefined : "/skill-studio/flow" },
          ...(isEditMode && skill ? [{ label: skill.skill_name }] : []),
        ]}
      />
      <Main fixed className="max-w-none gap-3 px-4 py-4 xl:px-6 xl:py-4">
        <WorkflowToolbar
          isEditMode={isEditMode}
          isAdmin={isAdmin}
          skillName={skillName}
          onSkillNameChange={setSkillName}
          createScope={createScope}
          onCreateScopeChange={setCreateScope}
          selectedVersionId={selectedVersionId}
          versions={versions}
          onVersionChange={requestVersionSwitch}
          hasUnsavedDraftChanges={hasUnsavedDraftChanges}
          selectedRuntimeMode={selectedVersion?.runtime_mode ?? (!isEditMode ? "workflow" : null)}
          saveDisabled={saveDisabled}
          saveBusy={saving}
          saveLabel={isEditMode ? "保存版本" : "保存并创建"}
          saveHint={saveHint}
          onSave={handleSave}
          publishDisabled={publishDisabled}
          publishBusy={publishing}
          publishHint={publishHint}
          onPublish={handlePublish}
          runHref={latestPublishedRunHref}
          runLabel={latestPublishedRunLabel}
          runHint={latestPublishedRunHint}
          debugDisabled={runtimePanelDisabled}
          debugHint={runtimePanelHint}
          onOpenRuntimePanel={() => {
            void loadRecentWorkflowRuns();
            setRuntimeSheetOpen(true);
          }}
          canUndo={canUndo}
          canRedo={canRedo}
          onUndo={handleUndo}
          onRedo={handleRedo}
          settingsHint="查看用途说明、当前范围和 DSL 预览。"
          onOpenSettings={() => setSettingsDialogOpen(true)}
          onBackClick={requestLeaveEditor}
        />

        {unsupportedReason ? (
          <Alert variant="destructive" className="shrink-0">
            <GitBranch className="h-4 w-4" />
            <AlertTitle>当前版本超出当前编辑器能力</AlertTitle>
            <AlertDescription>
              <p>{unsupportedReason}</p>
              <p>现在可以直接切到原始 DSL 模式继续编辑、保存和发布，不需要再停在只读状态。</p>
            </AlertDescription>
          </Alert>
        ) : null}

        {selectedVersion && selectedVersion.runtime_mode !== "workflow" ? (
          <Alert className="shrink-0">
            <Boxes className="h-4 w-4" />
            <AlertTitle>当前选中版本不是流程版本</AlertTitle>
            <AlertDescription>
              <p>
                现在选中的是
                <code className="mx-1 rounded bg-muted px-1.5 py-0.5 text-xs">{selectedVersion.runtime_mode ?? "default"}</code>
                版本。先添加至少一个流程步骤后，才会以新版本形式保存，不会直接覆盖当前非流程版本。
              </p>
            </AlertDescription>
          </Alert>
        ) : null}

        <section className="grid min-h-0 flex-1 gap-3" style={workspaceGridStyle}>
          {showCatalogPanel ? (
            <div className="h-full min-h-0 overflow-y-auto">
              <WorkflowNodePanel
                collapsed={catalogPanelCollapsed}
                onCollapsedChange={setCatalogPanelCollapsed}
                catalogScope={catalogScope}
                catalogLoading={catalogLoading}
                catalogQuery={catalogQuery}
                onCatalogQueryChange={setCatalogQuery}
                catalogVisibilityFilter={catalogVisibilityFilter}
                onCatalogVisibilityFilterChange={setCatalogVisibilityFilter}
                catalogUsageFilter={catalogUsageFilter}
                onCatalogUsageFilterChange={setCatalogUsageFilter}
                filteredCatalog={filteredCatalog}
                catalogCounts={catalogCounts}
                catalogUsageCounts={catalogUsageCounts}
                usedSkillCounts={usedSkillCounts}
                hasCondition={Boolean(conditionDraft)}
                effectiveCatalogInsertTarget={effectiveCatalogInsertTarget}
                onCatalogInsertTargetChange={setCatalogInsertTarget}
                catalogTargetLabel={catalogTargetLabel}
                beginCatalogDrag={beginCatalogDrag}
                endCatalogDrag={endCatalogDrag}
                addCatalogSkill={addCatalogSkill}
                resetCatalogFilters={resetCatalogFilters}
              />
            </div>
          ) : null}

          <div className="h-full min-h-0 overflow-hidden">
            <div className="relative h-full overflow-hidden rounded-[12px] border border-faint bg-card shadow-sm">
              {selectedCanvasNodeId ? (
                <div className="absolute right-4 top-4 z-10">
                  <Button variant="ghost" size="sm" onClick={() => setSelectedCanvasNodeId(null)}>
                    <X className="h-3.5 w-3.5" />
                    清除选中
                  </Button>
                </div>
              ) : null}
              <div
                className="absolute inset-0 flex flex-col p-5"
                data-testid="workflow-canvas-region"
                tabIndex={-1}
              >
                {unsupportedReason ? (
                  <div className="flex h-full min-h-[320px] flex-col justify-center gap-4 overflow-y-auto rounded-[12px] border border-dashed border-warning-border bg-warning-bg px-6 py-6 text-sm leading-6 text-warning-fg">
                    <div className="space-y-2 text-left">
                      <p className="font-medium text-foreground">原始 DSL 模式</p>
                      <p>当前版本的 DSL 超出了当前画布支持范围，但你仍然可以直接编辑底层 JSON 并继续保存。</p>
                    </div>
                    {/* Live diagnostics card */}
                    {rawWorkflowDiagnostics ? (
                      <div
                        className="rounded-lg border border-faint bg-background px-4 py-3 text-xs text-foreground"
                        data-testid="workflow-raw-dsl-diagnostics"
                      >
                        <div className="mb-2 flex flex-wrap items-center gap-x-4 gap-y-1">
                          <span className="font-medium">DSL 结构概览</span>
                          <span>节点: {rawWorkflowDiagnostics.nodeCount}</span>
                          <span>边: {rawWorkflowDiagnostics.edgeCount}</span>
                          <span>入口: {rawWorkflowDiagnostics.startNodes.length}</span>
                          <span>出口: {rawWorkflowDiagnostics.endNodes.length}</span>
                          <span>条件: {rawWorkflowDiagnostics.conditionNodes.length}</span>
                        </div>
                        {rawWorkflowDiagnostics.blockers.length > 0 ? (
                          <div className="space-y-1.5">
                            <p className="font-medium text-danger-fg">画布模式阻断项:</p>
                            <ul className="list-none space-y-1">
                              {rawWorkflowDiagnostics.blockers.map((blocker, i) => (
                                <li key={i} className="flex items-start gap-2">
                                  <Badge variant="destructive" className="mt-0.5 shrink-0 text-[10px] leading-tight px-1.5 py-0">
                                    阻断
                                  </Badge>
                                  <span className="text-danger-fg">{blocker}</span>
                                </li>
                              ))}
                            </ul>
                          </div>
                        ) : (
                          <div className="flex items-center gap-2">
                            <Badge variant="default" className="bg-success text-[10px] leading-tight px-1.5 py-0">
                              可切换
                            </Badge>
                            <span className="text-success-fg font-medium">
                              当前 DSL 符合当前画布结构，可以切回画布模式
                            </span>
                          </div>
                        )}
                      </div>
                    ) : !rawWorkflowValidationError ? null : null}
                    {/* Node/edge count in editing state even when JSON is invalid */}
                    {!rawWorkflowDiagnostics && !rawWorkflowValidationError ? (
                      <div
                        className="rounded-lg border border-faint bg-background px-4 py-3 text-xs text-muted-foreground"
                        data-testid="workflow-raw-dsl-diagnostics"
                      >
                        输入有效 JSON 后将显示结构诊断。
                      </div>
                    ) : null}
                    <Textarea
                      className="min-h-[280px] resize-none border-warning-border bg-background font-mono text-xs text-foreground"
                      value={rawWorkflowPreview}
                      onChange={(event) => {
                        setRawWorkflowPreview(event.target.value);
                        setRawValidationShown(false);
                      }}
                      data-testid="workflow-raw-dsl-editor"
                    />
                    <div className="flex flex-wrap items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={handleFormatRawWorkflow}
                        disabled={!rawWorkflowDefinition}
                      >
                        格式化 DSL
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        onClick={handleValidateRawWorkflow}
                        data-testid="workflow-raw-validate-button"
                      >
                        验证 DSL
                      </Button>
                      {rawWorkflowCanSwitchToCanvas ? (
                        <Button type="button" size="sm" data-testid="workflow-raw-switch-to-canvas" onClick={handleSwitchRawWorkflowToCanvas}>
                          切回画布模式
                        </Button>
                      ) : null}
                    </div>
                    {rawWorkflowValidationError ? (
                      <div className="rounded-lg border border-danger-border bg-danger-bg px-4 py-3 text-xs text-danger-fg">
                        {rawWorkflowValidationError}
                      </div>
                    ) : rawValidationShown && rawWorkflowDiagnostics ? (
                      <div className={cn(
                        "rounded-lg px-4 py-3 text-xs",
                        rawWorkflowDiagnostics.blockers.length > 0
                          ? "border border-warning-border bg-warning-bg text-warning-fg"
                          : "border border-success-border bg-success-bg text-success-fg",
                      )}>
                        {rawWorkflowDiagnostics.blockers.length > 0
                          ? `DSL 结构有效，但不满足画布模式要求: ${rawWorkflowDiagnostics.blockers.join("；")}`
                          : "当前原始 DSL 完全符合当前画布结构，可以保存或一键切回画布模式。"
                        }
                      </div>
                    ) : !rawWorkflowValidationError ? (
                      <div className="rounded-lg border border-success-border bg-success-bg px-4 py-3 text-xs text-success-fg">
                        当前原始 DSL 已通过基础结构校验，可以继续保存。
                      </div>
                    ) : null}
                  </div>
                ) : (
                  <>
                    {!isEditMode && totalSkillSteps === 0 && !conditionDraft ? (
                      <div className="mb-4 rounded-[12px] border border-dashed border-faint bg-secondary px-5 py-4 text-sm text-muted-foreground">
                        <p>从左侧拖入子技能开始编排，或直接点击画布里的“添加主流程步骤”。</p>
                        <p className="mt-2">首次保存前只保留必要控件；选中节点后右侧快捷编辑会自动出现。</p>
                      </div>
                    ) : null}
                    <WorkflowCanvas
                      steps={steps}
                      condition={conditionDraft}
                      nodeFeedback={canvasNodeFeedback}
                      selectedNodeId={selectedCanvasNodeId}
                      draggedCatalogSkill={draggedCatalogSkill}
                      runtimeOverlay={selectedRunOverlaySummary || selectedRunOverlayDetail ? {
                        runId: selectedRunOverlayId || selectedRunOverlayDetail?.run_id || "runtime-overlay",
                        label: selectedRunOverlayLabel || "最近运行",
                        status: selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status ?? "success",
                        trace: selectedRunOverlayTrace,
                      } : null}
                      onClearRuntimeOverlay={clearRunOverlay}
                      onSelectNode={selectCanvasNode}
                      onAddMainStep={addStep}
                      onInsertMainStepAfter={insertStepAfter}
                      onAddCondition={addCondition}
                      onAddBranchStep={addBranchStep}
                      onInsertBranchStepAfter={insertBranchStepAfter}
                      onDuplicateMainStep={duplicateStep}
                      onRemoveMainStep={requestRemoveStep}
                      onMoveMainStep={requestMoveStep}
                      onMoveMainStepToBranch={requestMoveMainStepToBranch}
                      onDuplicateBranchStep={duplicateBranchStep}
                      onRemoveBranchStep={requestRemoveBranchStep}
                      onMoveBranchStep={requestMoveBranchStep}
                      onMoveBranchStepToMain={requestMoveBranchStepToMain}
                      onMoveBranchStepToOtherBranch={requestMoveBranchStepToOtherBranch}
                      onCopyBranchToOther={copyBranchToOther}
                      onClearBranch={requestClearBranch}
                      onSwapConditionBranches={swapConditionBranches}
                      onRemoveCondition={requestRemoveCondition}
                      onDeleteSelectedNode={() => {
                        if (!selectedCanvasTarget) return;
                        if (selectedCanvasTarget.kind === "main-step") requestRemoveStep(selectedCanvasTarget.index);
                        else if (selectedCanvasTarget.kind === "branch-step") requestRemoveBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index);
                        else if (selectedCanvasTarget.kind === "condition") requestRemoveCondition();
                      }}
                      onDuplicateSelectedNode={() => {
                        if (!selectedCanvasTarget) return;
                        if (selectedCanvasTarget.kind === "main-step") duplicateStep(selectedCanvasTarget.index);
                        else if (selectedCanvasTarget.kind === "branch-step") duplicateBranchStep(selectedCanvasTarget.branch, selectedCanvasTarget.index);
                      }}
                      onDeselectAll={() => setSelectedCanvasNodeId(null)}
                      onCycleSelectedNode={(direction) => cycleInspectableNodes(inspectableCanvasNodes.map((n) => n.id), direction)}
                      onContextMenu={(event, nodeId) => {
                        setContextMenuState({
                          x: event.clientX,
                          y: event.clientY,
                          target: resolveCanvasTarget(nodeId),
                        });
                      }}
                    />
                  </>
                )}
              </div>
              <WorkflowNodeEditPanel
                open={Boolean(selectedCanvasNodeId && selectedCanvasTarget)}
                selectedCanvasTarget={selectedCanvasTarget}
                steps={steps}
                conditionDraft={conditionDraft}
                conditionIssues={conditionIssues}
                canAddCondition={canAddCondition}
                skillOptions={skillOptions}
                availableSkills={availableSkills}
                mainStepTemplateReferenceOptions={mainStepTemplateReferenceOptions}
                yesStepTemplateReferenceOptions={yesStepTemplateReferenceOptions}
                noStepTemplateReferenceOptions={noStepTemplateReferenceOptions}
                mainStepFeedback={mainStepFeedback}
                yesStepFeedback={yesStepFeedback}
                noStepFeedback={noStepFeedback}
                mainStepAdvancedReferenceCounts={mainStepAdvancedReferenceCounts}
                yesStepAdvancedReferenceCounts={yesStepAdvancedReferenceCounts}
                noStepAdvancedReferenceCounts={noStepAdvancedReferenceCounts}
                directNodeConsumersByNodeId={referenceAnalysis.directNodeConsumersByNodeId}
                outputKeyConsumersByOutputKey={referenceAnalysis.outputKeyConsumersByOutputKey}
                onClose={() => setSelectedCanvasNodeId(null)}
                onOpenFullDetail={openFullDetail}
                onUpdateStep={updateStep}
                onInsertStepAfter={insertStepAfter}
                onDuplicateStep={duplicateStep}
                onRequestResetStep={requestResetStep}
                onRequestMoveStep={requestMoveStep}
                onRequestRemoveStep={requestRemoveStep}
                onRequestMoveMainStepToBranch={requestMoveMainStepToBranch}
                onUpdateCondition={updateCondition}
                onSwapConditionBranches={swapConditionBranches}
                onCopyBranchToOther={copyBranchToOther}
                onRequestClearBranch={requestClearBranch}
                onRequestRemoveCondition={requestRemoveCondition}
                onUpdateBranchStep={updateBranchStep}
                onInsertBranchStepAfter={insertBranchStepAfter}
                onDuplicateBranchStep={duplicateBranchStep}
                onRequestResetBranchStep={requestResetBranchStep}
                onRequestMoveBranchStep={requestMoveBranchStep}
                onRequestRemoveBranchStep={requestRemoveBranchStep}
                onRequestMoveBranchStepToMain={requestMoveBranchStepToMain}
                onRequestMoveBranchStepToOtherBranch={requestMoveBranchStepToOtherBranch}
                onAddBranchStep={addBranchStep}
                onFocusCatalogForTarget={focusCatalogForTarget}
                onSelectCanvasNode={selectCanvasNode}
              />
            </div>
          </div>

          {showPropertyPanel ? (
            <div
              className={cn(
                "h-full min-h-0",
                propertyPanelCollapsed ? "overflow-hidden" : "overflow-y-auto",
              )}
            >
              <WorkflowPropertyPanel
                collapsed={propertyPanelCollapsed}
                onCollapsedChange={setPropertyPanelCollapsed}
                issueCount={draftValidationIssues.length}
                warningCount={draftWarnings.length}
                summary={propertyPanelSummary}
              >
                <WorkflowDraftStatusPanel
                  isEditMode={isEditMode}
                  skill={skill}
                  selectedVersion={selectedVersion}
                  selectedVersionId={selectedVersionId}
                  latestPublishedVersion={latestPublishedVersion}
                  isMetaOnlySave={isMetaOnlySave}
                  draftValidationIssues={draftValidationIssues}
                  draftWarnings={draftWarnings}
                  error={error}
                  hasUnsavedDraftChanges={hasUnsavedDraftChanges}
                  publishBlockedByUnsavedChanges={publishBlockedByUnsavedChanges}
                  onRequestRevertDraft={requestRevertDraft}
                />

                <WorkflowNodeInspector
                  selectedCanvasNodeId={selectedCanvasNodeId}
                  selectedInspectableNode={selectedInspectableNode}
                  issueNodeIds={issueNodeIds}
                  warningNodeIds={warningNodeIds}
                  selectedIssueIndex={selectedIssueIndex}
                  selectedWarningIndex={selectedWarningIndex}
                  inspectableCanvasNodes={inspectableCanvasNodes}
                  selectedCanvasContext={selectedCanvasContext}
                  selectedCanvasTarget={selectedCanvasTarget}
                  selectedRunOverlayId={selectedRunOverlayId}
                  selectedRunOverlaySummary={selectedRunOverlaySummary}
                  selectedRunOverlayDetail={selectedRunOverlayDetail}
                  selectedRunOverlayLabel={selectedRunOverlayLabel}
                  selectedRunOverlayLoading={selectedRunOverlayLoading}
                  selectedRunOverlayError={selectedRunOverlayError}
                  selectedRuntimeStep={selectedRuntimeStep}
                  selectedRuntimeSummary={selectedRuntimeSummary}
                  steps={steps}
                  conditionDraft={conditionDraft}
                  canAddCondition={canAddCondition}
                  conditionIssues={conditionIssues}
                  skillOptions={skillOptions}
                  availableSkills={availableSkills}
                  mainStepTemplateReferenceOptions={mainStepTemplateReferenceOptions}
                  yesStepTemplateReferenceOptions={yesStepTemplateReferenceOptions}
                  noStepTemplateReferenceOptions={noStepTemplateReferenceOptions}
                  mainStepFeedback={mainStepFeedback}
                  yesStepFeedback={yesStepFeedback}
                  noStepFeedback={noStepFeedback}
                  mainStepAdvancedReferenceCounts={mainStepAdvancedReferenceCounts}
                  yesStepAdvancedReferenceCounts={yesStepAdvancedReferenceCounts}
                  noStepAdvancedReferenceCounts={noStepAdvancedReferenceCounts}
                  directNodeConsumersByNodeId={referenceAnalysis.directNodeConsumersByNodeId}
                  outputKeyConsumersByOutputKey={referenceAnalysis.outputKeyConsumersByOutputKey}
                  onOpenFullDetail={openFullDetail}
                  onCycleInspectableNodes={cycleInspectableNodes}
                  onSelectCanvasNode={selectCanvasNode}
                  onFocusCatalogForTarget={focusCatalogForTarget}
                  onAddStep={() => addStep()}
                  onAddCondition={addCondition}
                  onAddBranchStep={addBranchStep}
                  onUpdateStep={updateStep}
                  onInsertStepAfter={insertStepAfter}
                  onDuplicateStep={duplicateStep}
                  onRequestResetStep={requestResetStep}
                  onRequestMoveStep={requestMoveStep}
                  onRequestRemoveStep={requestRemoveStep}
                  onRequestMoveMainStepToBranch={requestMoveMainStepToBranch}
                  onUpdateCondition={updateCondition}
                  onSwapConditionBranches={swapConditionBranches}
                  onCopyBranchToOther={copyBranchToOther}
                  onRequestClearBranch={requestClearBranch}
                  onRequestRemoveCondition={requestRemoveCondition}
                  onUpdateBranchStep={updateBranchStep}
                  onInsertBranchStepAfter={insertBranchStepAfter}
                  onDuplicateBranchStep={duplicateBranchStep}
                  onRequestResetBranchStep={requestResetBranchStep}
                  onRequestMoveBranchStep={requestMoveBranchStep}
                  onRequestRemoveBranchStep={requestRemoveBranchStep}
                  onRequestMoveBranchStepToMain={requestMoveBranchStepToMain}
                  onRequestMoveBranchStepToOtherBranch={requestMoveBranchStepToOtherBranch}
                />
              </WorkflowPropertyPanel>
            </div>
          ) : null}
        </section>

        {showStatusBar ? (
          <WorkflowStatusBar
            totalSteps={totalSkillSteps}
            issueCount={draftValidationIssues.length}
            warningCount={draftWarnings.length}
            selectedVersionLabel={selectedVersion?.version_label}
            latestPublishedLabel={latestPublishedVersion?.version_label ?? null}
            lastRunStatus={lastRunStatus}
            lastRunLabel={lastRunLabel}
          />
        ) : null}
      </Main>
      <WorkflowSettingsDialog
        open={settingsDialogOpen}
        onOpenChange={setSettingsDialogOpen}
        workflowIntent={workflowIntent}
        onWorkflowIntentChange={setWorkflowIntent}
        rawWorkflowPreview={rawWorkflowPreview}
        rawWorkflowEditable={rawWorkflowMode}
        rawWorkflowError={rawWorkflowValidationError}
        onRawWorkflowPreviewChange={setRawWorkflowPreview}
        onFormatRawWorkflow={handleFormatRawWorkflow}
        steps={steps}
        conditionDraft={conditionDraft}
        isEditMode={isEditMode}
        createScope={createScope}
        skillCode={skill?.skill_code}
        visibilityLabel={isEditMode ? describeVisibility(skill?.visibility_scope) : createScope === "system" ? "系统" : "个人"}
        studioReturnHref={studioReturnHref}
        entryShellPolicy={entryShellPolicy}
        onEntryShellPolicyChange={setEntryShellPolicy}
      />
      <WorkflowFullDetailDrawer
        open={detailDrawerOpen}
        onOpenChange={(open) => {
          setDetailDrawerOpen(open);
          if (!open) {
            setPendingDetailNodeId(null);
          }
        }}
      >
        <WorkflowStepDetailsPanel
          steps={steps}
          conditionDraft={conditionDraft}
          conditionIssues={conditionIssues}
          conditionGateMessage={conditionGateMessage}
          canAddCondition={canAddCondition}
          selectedCanvasNodeId={selectedCanvasNodeId}
          quickStartSkills={quickStartSkills}
          skillOptions={skillOptions}
          availableSkills={availableSkills}
          mainStepTemplateReferenceOptions={mainStepTemplateReferenceOptions}
          yesStepTemplateReferenceOptions={yesStepTemplateReferenceOptions}
          noStepTemplateReferenceOptions={noStepTemplateReferenceOptions}
          mainStepFeedback={mainStepFeedback}
          yesStepFeedback={yesStepFeedback}
          noStepFeedback={noStepFeedback}
          mainStepAdvancedReferenceCounts={mainStepAdvancedReferenceCounts}
          yesStepAdvancedReferenceCounts={yesStepAdvancedReferenceCounts}
          noStepAdvancedReferenceCounts={noStepAdvancedReferenceCounts}
          yesBranchErrorCount={yesBranchErrorCount}
          yesBranchWarningCount={yesBranchWarningCount}
          noBranchErrorCount={noBranchErrorCount}
          noBranchWarningCount={noBranchWarningCount}
          directNodeConsumersByNodeId={referenceAnalysis.directNodeConsumersByNodeId}
          outputKeyConsumersByOutputKey={referenceAnalysis.outputKeyConsumersByOutputKey}
          onSelectCanvasNode={selectCanvasNode}
          onAddStep={addStep}
          onAddCondition={addCondition}
          onUpdateStep={updateStep}
          onInsertStepAfter={insertStepAfter}
          onDuplicateStep={duplicateStep}
          onRequestResetStep={requestResetStep}
          onRequestMoveStep={requestMoveStep}
          onRequestRemoveStep={requestRemoveStep}
          onRequestMoveMainStepToBranch={requestMoveMainStepToBranch}
          onUpdateCondition={updateCondition}
          onSwapConditionBranches={swapConditionBranches}
          onRequestRemoveCondition={requestRemoveCondition}
          onCopyBranchToOther={copyBranchToOther}
          onRequestClearBranch={requestClearBranch}
          onAddBranchStep={addBranchStep}
          onUpdateBranchStep={updateBranchStep}
          onInsertBranchStepAfter={insertBranchStepAfter}
          onDuplicateBranchStep={duplicateBranchStep}
          onRequestResetBranchStep={requestResetBranchStep}
          onRequestMoveBranchStep={requestMoveBranchStep}
          onRequestRemoveBranchStep={requestRemoveBranchStep}
          onRequestMoveBranchStepToMain={requestMoveBranchStepToMain}
          onRequestMoveBranchStepToOtherBranch={requestMoveBranchStepToOtherBranch}
        />
      </WorkflowFullDetailDrawer>
      <WorkflowCanvasContextMenu
        state={contextMenuState}
        onClose={() => setContextMenuState(null)}
        steps={steps}
        conditionDraft={conditionDraft}
        canAddCondition={canAddCondition}
        onAddStep={() => addStep()}
        onAddCondition={addCondition}
        onDuplicateStep={duplicateStep}
        onRemoveStep={requestRemoveStep}
        onMoveStep={requestMoveStep}
        onDuplicateBranchStep={duplicateBranchStep}
        onRemoveBranchStep={requestRemoveBranchStep}
        onRemoveCondition={requestRemoveCondition}
        onSwapConditionBranches={swapConditionBranches}
        onOpenFullDetail={openFullDetail}
      />
      <WorkflowRuntimeSheet
        open={runtimeSheetOpen}
        onOpenChange={(open) => {
          setRuntimeSheetOpen(open);
          if (!open) {
            clearRunOverlay();
            return;
          }
          void loadRecentWorkflowRuns();
        }}
        recentWorkflowRuns={recentWorkflowRuns}
        recentRunsLoading={recentRunsLoading}
        recentRunsError={recentRunsError}
        selectedRunOverlayId={selectedRunOverlayId}
        selectedRunOverlaySummary={selectedRunOverlaySummary}
        selectedRunOverlayDetail={selectedRunOverlayDetail}
        selectedRunOverlayLoading={selectedRunOverlayLoading}
        selectedRunOverlayError={selectedRunOverlayError}
        selectedRunOverlayLabel={selectedRunOverlayLabel}
        onReload={() => {
          void loadRecentWorkflowRuns();
          if (selectedRunOverlayId) {
            void loadRunOverlay(selectedRunOverlayId);
          }
        }}
        onClear={clearRunOverlay}
        onSelectRun={selectRunOverlay}
      />
      <AlertDialog
        open={versionSwitchConfirmOpen}
        onOpenChange={(open) => {
          setVersionSwitchConfirmOpen(open);
          if (!open) {
            clearPendingVersion();
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>切换版本会丢失当前未保存的编排修改</AlertDialogTitle>
            <AlertDialogDescription>
              {pendingVersion
                ? `当前草稿里还有未保存的流程改动。继续切到 ${pendingVersion.version_label} 后，当前编辑区的修改会被放弃。`
                : "当前草稿里还有未保存的流程改动，继续切换会放弃这些修改。"}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在当前版本</AlertDialogCancel>
            <AlertDialogAction onClick={confirmVersionSwitch}>放弃修改并切换</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={leaveConfirmOpen}
        onOpenChange={setLeaveConfirmOpen}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>离开编辑器会丢失当前未保存的流程修改</AlertDialogTitle>
            <AlertDialogDescription>
              当前草稿里还有未保存的改动。如果现在返回创作中心，这些修改不会自动保留。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>继续留在这里</AlertDialogCancel>
            <AlertDialogAction onClick={confirmLeaveEditor}>放弃修改并离开</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
      <AlertDialog
        open={destructiveConfirmOpen}
        onOpenChange={(open) => {
          setDestructiveConfirmOpen(open);
          if (!open) {
            setPendingDestructiveAction(null);
          }
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{destructiveDialogTitle}</AlertDialogTitle>
            <AlertDialogDescription>{destructiveDialogDescription}</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={confirmDestructiveAction}>{destructiveConfirmLabel}</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}

export function WorkflowEditorPage(props: WorkflowEditorPageProps) {
  const searchParams = useSearchParams();
  const requestedFormat = searchParams.get("format");
  const requestedVersionId = searchParams.get("version_id");
  const [storedFormat, setStoredFormat] = useState<string | null | undefined>(undefined);
  // `undefined` while unknown. A fetch failure resolves to `false`, which
  // hides V2 rather than falling back to a V1 editor.
  const [workflowV2Enabled, setWorkflowV2Enabled] = useState<boolean | undefined>(undefined);

  useEffect(() => {
    let alive = true;
    void getFeatureFlags()
      .then((flags) => { if (alive) setWorkflowV2Enabled(Boolean(flags.general_workflow_v2)); })
      .catch(() => { if (alive) setWorkflowV2Enabled(false); });
    return () => { alive = false; };
  }, []);

  useEffect(() => {
    if (!props.skillId || requestedFormat === "general_workflow_v1" || requestedFormat === "general_workflow_v2") {
      setStoredFormat(null);
      return;
    }
    let alive = true;
    void listSkillVersions(props.skillId)
      .then((versions) => {
        if (!alive) return;
        // Dispatch on the *requested* version's own format. A Skill with mixed
        // V1/V2 history has more than one format, and `versions[0]` would open
        // the wrong editor for every version but the newest.
        setStoredFormat(storedFormatForRequestedVersion(versions, requestedVersionId));
      })
      .catch(() => {
        if (alive) setStoredFormat("__unreadable__");
      });
    return () => { alive = false; };
  }, [props.skillId, requestedFormat, requestedVersionId]);

  const format: WorkflowEditorFormat = resolveWorkflowEditorFormat({
    hasSkillId: Boolean(props.skillId),
    requestedFormat,
    storedFormat: props.skillId && requestedFormat !== "general_workflow_v1" && requestedFormat !== "general_workflow_v2"
      ? storedFormat
      : null,
    workflowV2Enabled,
  });

  if (format === "general_v2") return <GeneralWorkflowV2EditorPage skillId={props.skillId} />;
  if (format === "general") return <GeneralWorkflowEditorPage skillId={props.skillId} />;
  if (format === "legacy") return <LegacyWorkflowEditorPage {...props} />;
  if (format === "v2_disabled") {
    // Fail-closed on every action, but the published history stays readable —
    // and it is still rendered as V2, never handed to the V1 editor.
    return <WorkflowV2ReadOnlyHistory skillId={props.skillId} />;
  }
  if (format === "unsupported") {
    return <Main><div className="mx-auto mt-20 max-w-xl rounded-xl border border-destructive/30 bg-destructive/5 p-6 text-sm text-destructive">{WORKFLOW_FORMAT_UNSUPPORTED_MESSAGE}</div></Main>;
  }
  return <Main><div className="flex min-h-[60vh] items-center justify-center text-sm text-muted-foreground"><Loader2 className="mr-2 h-5 w-5 animate-spin" />正在识别流程格式…</div></Main>;
}

export default WorkflowEditorPage;
