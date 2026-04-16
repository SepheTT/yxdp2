"use client";

import { useCallback, type Dispatch, type SetStateAction } from "react";
import {
  createWorkflowCondition,
  createWorkflowStep,
  flattenWorkflowSteps,
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";
import {
  mergeStepReferenceConsumers,
  type WorkflowReferenceAnalysis,
} from "./workflow-reference-analysis";
import { useWorkflowDestructiveConfirm } from "./useWorkflowDestructiveConfirm";

type UseWorkflowEditorActionsOptions = {
  allDraftSteps: WorkflowStepDraft[];
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  canAddCondition: boolean;
  referenceAnalysis: WorkflowReferenceAnalysis;
  selectedVersionLabel: string | null;
  hasUnsavedDraftChanges: boolean;
  onRevertDraft: () => void;
  onBeforeMutate?: () => void;
  onBeforeDebouncedMutate?: () => void;
  setSteps: Dispatch<SetStateAction<WorkflowStepDraft[]>>;
  setConditionDraft: Dispatch<SetStateAction<WorkflowConditionDraft | null>>;
  setSelectedCanvasNodeId: Dispatch<SetStateAction<string | null>>;
};

type UseWorkflowEditorActionsResult = ReturnType<typeof useWorkflowDestructiveConfirm> & {
  updateStep: (stepIndex: number, patch: Partial<WorkflowStepDraft>) => void;
  addStep: (seed?: Partial<WorkflowStepDraft>) => void;
  duplicateStep: (stepIndex: number) => void;
  insertStepAfter: (stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
  addCondition: () => void;
  updateCondition: (patch: Partial<WorkflowConditionDraft>) => void;
  requestRemoveCondition: () => void;
  updateBranchStep: (branch: "yes" | "no", stepIndex: number, patch: Partial<WorkflowStepDraft>) => void;
  addBranchStep: (branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => void;
  insertBranchStepAfter: (branch: "yes" | "no", stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
  duplicateBranchStep: (branch: "yes" | "no", stepIndex: number) => void;
  copyBranchToOther: (branch: "yes" | "no") => void;
  swapConditionBranches: () => void;
  requestMoveMainStepToBranch: (branch: "yes" | "no", stepIndex: number) => void;
  requestMoveBranchStepToMain: (branch: "yes" | "no", stepIndex: number) => void;
  requestMoveBranchStepToOtherBranch: (branch: "yes" | "no", stepIndex: number) => void;
  requestMoveBranchStep: (branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => void;
  requestRemoveBranchStep: (branch: "yes" | "no", stepIndex: number) => void;
  requestMoveStep: (stepIndex: number, direction: -1 | 1) => void;
  requestRemoveStep: (stepIndex: number) => void;
  requestResetStep: (stepIndex: number) => void;
  requestResetBranchStep: (branch: "yes" | "no", stepIndex: number) => void;
  requestClearBranch: (branch: "yes" | "no") => void;
  requestRevertDraft: () => void;
};

function isStepConfigured(step: WorkflowStepDraft): boolean {
  return Boolean(step.skillId.trim())
    || Boolean(step.outputKey.trim())
    || step.inputMode === "template"
    || Boolean(step.inputTemplate.trim());
}

function isConditionConfigured(condition: WorkflowConditionDraft): boolean {
  return condition.conditionType !== "is_success"
    || Boolean(condition.conditionValue.trim())
    || condition.yesSteps.length > 0
    || condition.noSteps.length > 0;
}

function resetWorkflowStep(step: WorkflowStepDraft): WorkflowStepDraft {
  return {
    ...step,
    skillId: "",
    skillName: "",
    outputKey: "",
    inputMode: "prev_output",
    inputTemplate: "",
  };
}

function getBranchLabel(branch: "yes" | "no", stepIndex: number, skillName?: string): string {
  return `${branch === "yes" ? "YES" : "NO"} ${stepIndex + 1}${skillName ? ` · ${skillName}` : ""}`;
}

function getMainStepLabel(stepIndex: number, skillName?: string): string {
  return `Step ${stepIndex + 1}${skillName ? ` · ${skillName}` : ""}`;
}

export function useWorkflowEditorActions({
  allDraftSteps,
  steps,
  conditionDraft,
  canAddCondition,
  referenceAnalysis,
  selectedVersionLabel,
  hasUnsavedDraftChanges,
  onRevertDraft,
  onBeforeMutate,
  onBeforeDebouncedMutate,
  setSteps,
  setConditionDraft,
  setSelectedCanvasNodeId,
}: UseWorkflowEditorActionsOptions): UseWorkflowEditorActionsResult {
  const updateStep = useCallback((stepIndex: number, patch: Partial<WorkflowStepDraft>) => {
    onBeforeDebouncedMutate?.();
    setSteps((current) =>
      current.map((step, index) => (
        index === stepIndex
          ? { ...step, ...patch }
          : step
      )),
    );
  }, [onBeforeDebouncedMutate, setSteps]);

  const addStep = useCallback((seed?: Partial<WorkflowStepDraft>) => {
    onBeforeMutate?.();
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setSteps((current) => [...current, nextStep]);
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, onBeforeMutate, setSelectedCanvasNodeId, setSteps]);

  const duplicateStep = useCallback((stepIndex: number) => {
    onBeforeMutate?.();
    const source = steps[stepIndex];
    if (!source) {
      return;
    }
    const duplicate = createWorkflowStep({
      skillId: source.skillId,
      skillName: source.skillName,
      outputKey: "",
      inputMode: source.inputMode,
      inputTemplate: source.inputTemplate,
    }, allDraftSteps);
    setSteps((current) => {
      const next = [...current];
      next.splice(stepIndex + 1, 0, duplicate);
      return next;
    });
    setSelectedCanvasNodeId(duplicate.nodeId);
  }, [allDraftSteps, onBeforeMutate, setSelectedCanvasNodeId, setSteps, steps]);

  const insertStepAfter = useCallback((stepIndex: number, seed?: Partial<WorkflowStepDraft>) => {
    onBeforeMutate?.();
    if (!steps[stepIndex]) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setSteps((current) => {
      const next = [...current];
      next.splice(stepIndex + 1, 0, nextStep);
      return next;
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, onBeforeMutate, setSelectedCanvasNodeId, setSteps, steps]);

  const addCondition = useCallback(() => {
    onBeforeMutate?.();
    if (!canAddCondition) {
      return;
    }
    const nextCondition = conditionDraft ?? createWorkflowCondition();
    setConditionDraft((current) => current ?? nextCondition);
    setSelectedCanvasNodeId(nextCondition.nodeId);
  }, [canAddCondition, conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId]);

  const updateCondition = useCallback((patch: Partial<WorkflowConditionDraft>) => {
    onBeforeDebouncedMutate?.();
    setConditionDraft((current) => (current ? { ...current, ...patch } : current));
  }, [onBeforeDebouncedMutate, setConditionDraft]);

  const removeCondition = useCallback(() => {
    onBeforeMutate?.();
    setConditionDraft(null);
  }, [onBeforeMutate, setConditionDraft]);

  const updateBranchStep = useCallback((branch: "yes" | "no", stepIndex: number, patch: Partial<WorkflowStepDraft>) => {
    onBeforeDebouncedMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextBranch = branchSteps.map((step, index) => (
        index === stepIndex ? { ...step, ...patch } : step
      ));
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }, [onBeforeDebouncedMutate, setConditionDraft]);

  const addBranchStep = useCallback((branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => {
    onBeforeMutate?.();
    if (!conditionDraft) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      return branch === "yes"
        ? { ...current, yesSteps: [...branchSteps, nextStep] }
        : { ...current, noSteps: [...branchSteps, nextStep] };
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId]);

  const insertBranchStepAfter = useCallback((branch: "yes" | "no", stepIndex: number, seed?: Partial<WorkflowStepDraft>) => {
    onBeforeMutate?.();
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    if (!branchSteps?.[stepIndex]) {
      return;
    }
    const nextStep = createWorkflowStep(seed, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const nextBranch = [...(branch === "yes" ? current.yesSteps : current.noSteps)];
      nextBranch.splice(stepIndex + 1, 0, nextStep);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSelectedCanvasNodeId(nextStep.nodeId);
  }, [allDraftSteps, conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId]);

  const duplicateBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = branchSteps?.[stepIndex];
    if (!source) {
      return;
    }
    const duplicate = createWorkflowStep({
      skillId: source.skillId,
      skillName: source.skillName,
      outputKey: "",
      inputMode: source.inputMode,
      inputTemplate: source.inputTemplate,
    }, allDraftSteps);
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const nextBranch = [...(branch === "yes" ? current.yesSteps : current.noSteps)];
      nextBranch.splice(stepIndex + 1, 0, duplicate);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSelectedCanvasNodeId(duplicate.nodeId);
  }, [allDraftSteps, conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId]);

  const copyBranchToOther = useCallback((branch: "yes" | "no") => {
    onBeforeMutate?.();
    let lastCopiedNodeId: string | null = null;
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const sourceSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      if (sourceSteps.length === 0) {
        return current;
      }

      let usedSteps = flattenWorkflowSteps(steps, current);
      const copiedSteps = sourceSteps.map((source) => {
        const copied = createWorkflowStep({
          skillId: source.skillId,
          skillName: source.skillName,
          outputKey: "",
          inputMode: source.inputMode,
          inputTemplate: source.inputTemplate,
        }, usedSteps);
        usedSteps = [...usedSteps, copied];
        lastCopiedNodeId = copied.nodeId;
        return copied;
      });

      return branch === "yes"
        ? { ...current, noSteps: [...current.noSteps, ...copiedSteps] }
        : { ...current, yesSteps: [...current.yesSteps, ...copiedSteps] };
    });
    if (lastCopiedNodeId) {
      setSelectedCanvasNodeId(lastCopiedNodeId);
    }
  }, [onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId, steps]);

  const moveMainStepToBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    if (!conditionDraft || steps.length <= 1) {
      return;
    }
    const source = steps[stepIndex];
    if (!source) {
      return;
    }

    setSteps((current) => current.filter((_, index) => index !== stepIndex));
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      return branch === "yes"
        ? { ...current, yesSteps: [...current.yesSteps, source] }
        : { ...current, noSteps: [...current.noSteps, source] };
    });
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId, setSteps, steps]);

  const moveBranchStepToMain = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = branchSteps?.[stepIndex];
    if (!source) {
      return;
    }

    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const nextBranch = (branch === "yes" ? current.yesSteps : current.noSteps).filter((_, index) => index !== stepIndex);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
    setSteps((current) => [...current, source]);
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId, setSteps]);

  const moveBranchStepToOtherBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const source = sourceBranch?.[stepIndex];
    if (!source) {
      return;
    }
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const nextSourceBranch = (branch === "yes" ? current.yesSteps : current.noSteps).filter((_, index) => index !== stepIndex);
      const targetBranch = branch === "yes" ? current.noSteps : current.yesSteps;
      const nextTargetBranch = [...targetBranch, source];
      return branch === "yes"
        ? { ...current, yesSteps: nextSourceBranch, noSteps: nextTargetBranch }
        : { ...current, noSteps: nextSourceBranch, yesSteps: nextTargetBranch };
    });
    setSelectedCanvasNodeId(source.nodeId);
  }, [conditionDraft, onBeforeMutate, setConditionDraft, setSelectedCanvasNodeId]);

  const swapConditionBranches = useCallback(() => {
    onBeforeMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      return {
        ...current,
        yesSteps: current.noSteps,
        noSteps: current.yesSteps,
      };
    });
  }, [onBeforeMutate, setConditionDraft]);

  const moveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => {
    onBeforeMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextIndex = stepIndex + direction;
      if (nextIndex < 0 || nextIndex >= branchSteps.length) {
        return current;
      }
      const nextBranch = [...branchSteps];
      const [step] = nextBranch.splice(stepIndex, 1);
      nextBranch.splice(nextIndex, 0, step);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }, [onBeforeMutate, setConditionDraft]);

  const removeBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const nextBranch = branchSteps.filter((_, index) => index !== stepIndex);
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }, [onBeforeMutate, setConditionDraft]);

  const resetBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    onBeforeMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      const branchSteps = branch === "yes" ? current.yesSteps : current.noSteps;
      const step = branchSteps[stepIndex];
      if (!step) {
        return current;
      }
      const nextBranch = branchSteps.map((item, index) => (
        index === stepIndex ? resetWorkflowStep(item) : item
      ));
      return branch === "yes"
        ? { ...current, yesSteps: nextBranch }
        : { ...current, noSteps: nextBranch };
    });
  }, [onBeforeMutate, setConditionDraft]);

  const moveStep = useCallback((stepIndex: number, direction: -1 | 1) => {
    onBeforeMutate?.();
    setSteps((current) => {
      const nextIndex = stepIndex + direction;
      if (nextIndex < 0 || nextIndex >= current.length) {
        return current;
      }
      const next = [...current];
      const [step] = next.splice(stepIndex, 1);
      next.splice(nextIndex, 0, step);
      return next;
    });
  }, [onBeforeMutate, setSteps]);

  const removeStep = useCallback((stepIndex: number) => {
    onBeforeMutate?.();
    setSteps((current) => current.filter((_, index) => index !== stepIndex));
  }, [onBeforeMutate, setSteps]);

  const resetStep = useCallback((stepIndex: number) => {
    onBeforeMutate?.();
    setSteps((current) => current.map((step, index) => (
      index === stepIndex ? resetWorkflowStep(step) : step
    )));
  }, [onBeforeMutate, setSteps]);

  const clearBranch = useCallback((branch: "yes" | "no") => {
    onBeforeMutate?.();
    setConditionDraft((current) => {
      if (!current) {
        return current;
      }
      return branch === "yes"
        ? { ...current, yesSteps: [] }
        : { ...current, noSteps: [] };
    });
  }, [onBeforeMutate, setConditionDraft]);

  const destructiveConfirm = useWorkflowDestructiveConfirm({
    onDeleteMainStep: removeStep,
    onMoveMainStep: moveStep,
    onDeleteBranchStep: removeBranchStep,
    onMoveMainStepToBranch: moveMainStepToBranch,
    onMoveBranchStep: moveBranchStep,
    onMoveBranchStepToMain: moveBranchStepToMain,
    onMoveBranchStepToOtherBranch: moveBranchStepToOtherBranch,
    onDeleteCondition: removeCondition,
    onResetMainStep: resetStep,
    onResetBranchStep: resetBranchStep,
    onRevertDraft,
    onClearBranch: clearBranch,
  });

  const { openDestructiveConfirm } = destructiveConfirm;

  const requestMoveMainStepToBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveMainStepToBranch(branch, stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "move-main-step-to-branch",
      branch,
      stepIndex,
      label: getMainStepLabel(stepIndex, step.skillName),
      impactedConsumers,
      advancedReferenceCount,
    });
  }, [moveMainStepToBranch, openDestructiveConfirm, referenceAnalysis, steps]);

  const requestRemoveCondition = useCallback(() => {
    if (!conditionDraft) {
      return;
    }
    if (!isConditionConfigured(conditionDraft)) {
      removeCondition();
      return;
    }
    openDestructiveConfirm({
      kind: "delete-condition",
      yesCount: conditionDraft.yesSteps.length,
      noCount: conditionDraft.noSteps.length,
    });
  }, [conditionDraft, openDestructiveConfirm, removeCondition]);

  const requestMoveBranchStepToMain = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStepToMain(branch, stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "move-branch-step-to-main",
      branch,
      stepIndex,
      label: getBranchLabel(branch, stepIndex, step.skillName),
      impactedConsumers,
      advancedReferenceCount,
    });
  }, [conditionDraft, moveBranchStepToMain, openDestructiveConfirm, referenceAnalysis]);

  const requestMoveBranchStepToOtherBranch = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStepToOtherBranch(branch, stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "move-branch-step-to-branch",
      fromBranch: branch,
      stepIndex,
      label: getBranchLabel(branch, stepIndex, step.skillName),
      impactedConsumers,
      advancedReferenceCount,
    });
  }, [conditionDraft, moveBranchStepToOtherBranch, openDestructiveConfirm, referenceAnalysis]);

  const requestMoveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => {
    const sourceBranch = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = sourceBranch?.[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveBranchStep(branch, stepIndex, direction);
      return;
    }
    openDestructiveConfirm({
      kind: "move-branch-step",
      branch,
      stepIndex,
      direction,
      label: getBranchLabel(branch, stepIndex, step.skillName),
      impactedConsumers,
      advancedReferenceCount,
    });
  }, [conditionDraft, moveBranchStep, openDestructiveConfirm, referenceAnalysis]);

  const requestRemoveBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = branchSteps?.[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      removeBranchStep(branch, stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "delete-branch-step",
      branch,
      stepIndex,
      label: getBranchLabel(branch, stepIndex, step.skillName),
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
  }, [conditionDraft, openDestructiveConfirm, referenceAnalysis, removeBranchStep]);

  const requestMoveStep = useCallback((stepIndex: number, direction: -1 | 1) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    const impactedConsumers = mergeStepReferenceConsumers(step, referenceAnalysis);
    const advancedReferenceCount = referenceAnalysis.advancedReferenceCountByNodeId[step.nodeId] ?? 0;
    if (impactedConsumers.length === 0 && advancedReferenceCount === 0) {
      moveStep(stepIndex, direction);
      return;
    }
    openDestructiveConfirm({
      kind: "move-main-step",
      stepIndex,
      direction,
      label: getMainStepLabel(stepIndex, step.skillName),
      impactedConsumers,
      advancedReferenceCount,
    });
  }, [moveStep, openDestructiveConfirm, referenceAnalysis, steps]);

  const requestRemoveStep = useCallback((stepIndex: number) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      removeStep(stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "delete-main-step",
      stepIndex,
      label: getMainStepLabel(stepIndex, step.skillName),
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
  }, [openDestructiveConfirm, referenceAnalysis, removeStep, steps]);

  const requestResetStep = useCallback((stepIndex: number) => {
    const step = steps[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      resetStep(stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "reset-main-step",
      stepIndex,
      label: getMainStepLabel(stepIndex, step.skillName),
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
  }, [openDestructiveConfirm, referenceAnalysis, resetStep, steps]);

  const requestResetBranchStep = useCallback((branch: "yes" | "no", stepIndex: number) => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps : conditionDraft?.noSteps;
    const step = branchSteps?.[stepIndex];
    if (!step) {
      return;
    }
    if (!isStepConfigured(step)) {
      resetBranchStep(branch, stepIndex);
      return;
    }
    openDestructiveConfirm({
      kind: "reset-branch-step",
      branch,
      stepIndex,
      label: getBranchLabel(branch, stepIndex, step.skillName),
      impactedConsumers: mergeStepReferenceConsumers(step, referenceAnalysis),
    });
  }, [conditionDraft, openDestructiveConfirm, referenceAnalysis, resetBranchStep]);

  const requestClearBranch = useCallback((branch: "yes" | "no") => {
    const branchSteps = branch === "yes" ? conditionDraft?.yesSteps ?? [] : conditionDraft?.noSteps ?? [];
    if (branchSteps.length === 0) {
      return;
    }
    if (!branchSteps.some((step) => isStepConfigured(step))) {
      clearBranch(branch);
      return;
    }
    openDestructiveConfirm({
      kind: "clear-branch",
      branch,
      stepCount: branchSteps.length,
    });
  }, [clearBranch, conditionDraft, openDestructiveConfirm]);

  const requestRevertDraft = useCallback(() => {
    if (!selectedVersionLabel || !hasUnsavedDraftChanges) {
      return;
    }
    openDestructiveConfirm({
      kind: "revert-draft",
      versionLabel: selectedVersionLabel,
    });
  }, [hasUnsavedDraftChanges, openDestructiveConfirm, selectedVersionLabel]);

  return {
    ...destructiveConfirm,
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
  };
}
