"use client";

import { useCallback, useMemo, useState } from "react";
import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type { PendingDestructiveAction } from "./workflow-editor-types";

type UseWorkflowDestructiveConfirmOptions = {
  onDeleteMainStep: (stepIndex: number) => void;
  onMoveMainStep: (stepIndex: number, direction: -1 | 1) => void;
  onDeleteBranchStep: (branch: "yes" | "no", stepIndex: number) => void;
  onMoveMainStepToBranch: (branch: "yes" | "no", stepIndex: number) => void;
  onMoveBranchStep: (branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => void;
  onMoveBranchStepToMain: (branch: "yes" | "no", stepIndex: number) => void;
  onMoveBranchStepToOtherBranch: (fromBranch: "yes" | "no", stepIndex: number) => void;
  onDeleteCondition: () => void;
  onResetMainStep: (stepIndex: number) => void;
  onResetBranchStep: (branch: "yes" | "no", stepIndex: number) => void;
  onRevertDraft: () => void;
  onClearBranch: (branch: "yes" | "no") => void;
};

type UseWorkflowDestructiveConfirmResult = {
  destructiveConfirmOpen: boolean;
  pendingDestructiveAction: PendingDestructiveAction | null;
  openDestructiveConfirm: (action: PendingDestructiveAction) => void;
  setDestructiveConfirmOpen: (open: boolean) => void;
  setPendingDestructiveAction: (action: PendingDestructiveAction | null) => void;
  confirmDestructiveAction: () => void;
  destructiveDialogTitle: string;
  destructiveDialogDescription: string;
  destructiveConfirmLabel: string;
};

function formatReferenceConsumerPreview(consumers: WorkflowReferenceConsumer[], max = 3): string {
  if (consumers.length === 0) {
    return "";
  }
  const labels = consumers.map((item) => item.consumerLabel);
  if (labels.length <= max) {
    return labels.join("、");
  }
  return `${labels.slice(0, max).join("、")} 等 ${labels.length} 处`;
}

function describeReferenceImpact(consumers: WorkflowReferenceConsumer[]): string | null {
  if (consumers.length === 0) {
    return null;
  }
  return `这会让后续 ${consumers.length} 个步骤里的模板引用失效：${formatReferenceConsumerPreview(consumers, 4)}`;
}

function describeSelfReferenceRisk(advancedReferenceCount?: number): string | null {
  if (!advancedReferenceCount) {
    return null;
  }
  return `当前步骤模板显式引用了 ${advancedReferenceCount} 个上游变量或字段，移动后请重新确认这些引用仍然可用。`;
}

export function useWorkflowDestructiveConfirm({
  onDeleteMainStep,
  onMoveMainStep,
  onDeleteBranchStep,
  onMoveMainStepToBranch,
  onMoveBranchStep,
  onMoveBranchStepToMain,
  onMoveBranchStepToOtherBranch,
  onDeleteCondition,
  onResetMainStep,
  onResetBranchStep,
  onRevertDraft,
  onClearBranch,
}: UseWorkflowDestructiveConfirmOptions): UseWorkflowDestructiveConfirmResult {
  const [destructiveConfirmOpen, setDestructiveConfirmOpen] = useState(false);
  const [pendingDestructiveAction, setPendingDestructiveAction] = useState<PendingDestructiveAction | null>(null);

  const openDestructiveConfirm = useCallback((action: PendingDestructiveAction) => {
    setPendingDestructiveAction(action);
    setDestructiveConfirmOpen(true);
  }, []);

  const confirmDestructiveAction = useCallback(() => {
    if (!pendingDestructiveAction) {
      setDestructiveConfirmOpen(false);
      return;
    }

    if (pendingDestructiveAction.kind === "delete-main-step") {
      onDeleteMainStep(pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-main-step") {
      onMoveMainStep(pendingDestructiveAction.stepIndex, pendingDestructiveAction.direction);
    } else if (pendingDestructiveAction.kind === "delete-branch-step") {
      onDeleteBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-main-step-to-branch") {
      onMoveMainStepToBranch(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-branch-step") {
      onMoveBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex, pendingDestructiveAction.direction);
    } else if (pendingDestructiveAction.kind === "move-branch-step-to-main") {
      onMoveBranchStepToMain(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "move-branch-step-to-branch") {
      onMoveBranchStepToOtherBranch(pendingDestructiveAction.fromBranch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "delete-condition") {
      onDeleteCondition();
    } else if (pendingDestructiveAction.kind === "reset-main-step") {
      onResetMainStep(pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "reset-branch-step") {
      onResetBranchStep(pendingDestructiveAction.branch, pendingDestructiveAction.stepIndex);
    } else if (pendingDestructiveAction.kind === "revert-draft") {
      onRevertDraft();
    } else {
      onClearBranch(pendingDestructiveAction.branch);
    }

    setDestructiveConfirmOpen(false);
    setPendingDestructiveAction(null);
  }, [
    onClearBranch,
    onDeleteBranchStep,
    onDeleteCondition,
    onDeleteMainStep,
    onMoveBranchStep,
    onMoveBranchStepToMain,
    onMoveBranchStepToOtherBranch,
    onMoveMainStep,
    onMoveMainStepToBranch,
    onResetBranchStep,
    onResetMainStep,
    onRevertDraft,
    pendingDestructiveAction,
  ]);

  const destructiveReferenceImpact = useMemo(
    () => (
      pendingDestructiveAction?.kind === "delete-main-step"
        || pendingDestructiveAction?.kind === "move-main-step"
        || pendingDestructiveAction?.kind === "delete-branch-step"
        || pendingDestructiveAction?.kind === "move-main-step-to-branch"
        || pendingDestructiveAction?.kind === "move-branch-step"
        || pendingDestructiveAction?.kind === "move-branch-step-to-main"
        || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
        || pendingDestructiveAction?.kind === "reset-main-step"
        || pendingDestructiveAction?.kind === "reset-branch-step"
    )
      ? describeReferenceImpact(pendingDestructiveAction.impactedConsumers ?? [])
      : null,
    [pendingDestructiveAction],
  );

  const destructiveSelfReferenceRisk = useMemo(
    () => (
      pendingDestructiveAction?.kind === "move-main-step"
        || pendingDestructiveAction?.kind === "move-main-step-to-branch"
        || pendingDestructiveAction?.kind === "move-branch-step"
        || pendingDestructiveAction?.kind === "move-branch-step-to-main"
        || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
    )
      ? describeSelfReferenceRisk(pendingDestructiveAction.advancedReferenceCount)
      : null,
    [pendingDestructiveAction],
  );

  const destructiveDialogTitle = pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
    ? "确认清空当前步骤配置"
    : pendingDestructiveAction?.kind === "move-main-step"
      || pendingDestructiveAction?.kind === "move-main-step-to-branch"
      || pendingDestructiveAction?.kind === "move-branch-step"
      || pendingDestructiveAction?.kind === "move-branch-step-to-main"
      || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
      ? "确认移动当前步骤"
      : pendingDestructiveAction?.kind === "clear-branch"
        ? "确认清空当前分支"
        : pendingDestructiveAction?.kind === "revert-draft"
          ? "确认还原到已保存版本"
          : "确认删除当前编排内容";

  const destructiveDialogDescription = pendingDestructiveAction?.kind === "delete-main-step"
    ? `${`即将删除 ${pendingDestructiveAction.label}。这个步骤里已经有已选子 Skill 或输入配置，删除后不会自动恢复。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
    : pendingDestructiveAction?.kind === "move-main-step"
      ? `${`即将调整 ${pendingDestructiveAction.label} 在主流程里的顺序。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
      : pendingDestructiveAction?.kind === "delete-branch-step"
        ? `${`即将删除 ${pendingDestructiveAction.label}。这个分支步骤里的子 Skill 和输入配置会一起被移除。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
        : pendingDestructiveAction?.kind === "delete-condition"
          ? `即将删除当前条件分支，YES 分支 ${pendingDestructiveAction.yesCount} 步、NO 分支 ${pendingDestructiveAction.noCount} 步都会一起被移除。`
          : pendingDestructiveAction?.kind === "move-main-step-to-branch"
            ? `${`即将把 ${pendingDestructiveAction.label} 移到 ${pendingDestructiveAction.branch === "yes" ? "YES" : "NO"} 分支末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
            : pendingDestructiveAction?.kind === "move-branch-step"
              ? `${`即将调整 ${pendingDestructiveAction.label} 在当前分支里的顺序。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
              : pendingDestructiveAction?.kind === "move-branch-step-to-main"
                ? `${`即将把 ${pendingDestructiveAction.label} 送回主流程末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                : pendingDestructiveAction?.kind === "move-branch-step-to-branch"
                  ? `${`即将把 ${pendingDestructiveAction.label} 移到 ${pendingDestructiveAction.fromBranch === "yes" ? "NO" : "YES"} 分支末尾。`}${destructiveSelfReferenceRisk ? ` ${destructiveSelfReferenceRisk}` : ""}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                  : pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
                    ? `${`即将清空 ${pendingDestructiveAction.label} 的子 Skill 和输入配置，但会保留这个步骤位置，方便你继续重配。`}${destructiveReferenceImpact ? ` ${destructiveReferenceImpact}。` : ""}`
                    : pendingDestructiveAction?.kind === "clear-branch"
                      ? `即将清空 ${pendingDestructiveAction.branch === "yes" ? "YES" : "NO"} 分支，分支里的 ${pendingDestructiveAction.stepCount} 个步骤都会被移除。`
                      : pendingDestructiveAction?.kind === "revert-draft"
                        ? `即将放弃当前未保存的 workflow 草稿修改，并恢复到 ${pendingDestructiveAction.versionLabel} 的已保存内容。`
                        : "即将删除当前编排内容，删除后不会自动恢复。";

  const destructiveConfirmLabel = pendingDestructiveAction?.kind === "reset-main-step" || pendingDestructiveAction?.kind === "reset-branch-step"
    ? "确认清空"
    : pendingDestructiveAction?.kind === "move-main-step"
      || pendingDestructiveAction?.kind === "move-main-step-to-branch"
      || pendingDestructiveAction?.kind === "move-branch-step"
      || pendingDestructiveAction?.kind === "move-branch-step-to-main"
      || pendingDestructiveAction?.kind === "move-branch-step-to-branch"
      ? "确认移动"
      : pendingDestructiveAction?.kind === "clear-branch"
        ? "确认清空分支"
        : pendingDestructiveAction?.kind === "revert-draft"
          ? "确认还原"
          : "确认删除";

  return {
    destructiveConfirmOpen,
    pendingDestructiveAction,
    openDestructiveConfirm,
    setDestructiveConfirmOpen,
    setPendingDestructiveAction,
    confirmDestructiveAction,
    destructiveDialogTitle,
    destructiveDialogDescription,
    destructiveConfirmLabel,
  };
}
