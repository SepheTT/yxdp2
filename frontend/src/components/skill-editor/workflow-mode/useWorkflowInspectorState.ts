"use client";

import { useMemo } from "react";
import type { GeneralTaskDetail, WorkflowTraceStep } from "@/lib/api";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";
import type {
  InspectableCanvasNode,
  NodeJumpTarget,
  SelectedCanvasContext,
  SelectedCanvasTarget,
  WorkflowStepFeedback,
} from "./workflow-editor-types";
import { getWorkflowRunStatusLabel } from "./workflow-run-presenters";

type CanvasNodeFeedback = Record<string, { issueCount: number; warningCount: number }>;

type UseWorkflowInspectorStateOptions = {
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
  selectedCanvasNodeId: string | null;
  mainStepFeedback: WorkflowStepFeedback[];
  yesStepFeedback: WorkflowStepFeedback[];
  noStepFeedback: WorkflowStepFeedback[];
  conditionIssues: string[];
  selectedRunOverlayTrace: WorkflowTraceStep[];
  selectedRunOverlayDetail: GeneralTaskDetail | null;
  isEditMode: boolean;
};

type UseWorkflowInspectorStateResult = {
  canvasNodeFeedback: CanvasNodeFeedback;
  selectedCanvasTarget: SelectedCanvasTarget | null;
  inspectableCanvasNodes: InspectableCanvasNode[];
  issueNodeIds: string[];
  warningNodeIds: string[];
  selectedInspectableNode: InspectableCanvasNode | null;
  propertyPanelSummary: string;
  selectedIssueIndex: number;
  selectedWarningIndex: number;
  selectedRuntimeStep: WorkflowTraceStep | null;
  selectedRuntimeSummary: string | null;
  selectedCanvasContext: SelectedCanvasContext;
};

function buildCanvasNodeFeedback(
  steps: WorkflowStepDraft[],
  conditionDraft: WorkflowConditionDraft | null,
  mainStepFeedback: WorkflowStepFeedback[],
  yesStepFeedback: WorkflowStepFeedback[],
  noStepFeedback: WorkflowStepFeedback[],
  conditionIssues: string[],
): CanvasNodeFeedback {
  const feedbackMap: CanvasNodeFeedback = {};

  steps.forEach((step, index) => {
    const feedback = mainStepFeedback[index];
    feedbackMap[step.nodeId] = {
      issueCount: feedback?.errors.length ?? 0,
      warningCount: feedback?.warnings.length ?? 0,
    };
  });

  if (!conditionDraft) {
    return feedbackMap;
  }

  feedbackMap[conditionDraft.nodeId] = {
    issueCount: conditionIssues.length,
    warningCount: 0,
  };

  conditionDraft.yesSteps.forEach((step, index) => {
    const feedback = yesStepFeedback[index];
    feedbackMap[step.nodeId] = {
      issueCount: feedback?.errors.length ?? 0,
      warningCount: feedback?.warnings.length ?? 0,
    };
  });

  conditionDraft.noSteps.forEach((step, index) => {
    const feedback = noStepFeedback[index];
    feedbackMap[step.nodeId] = {
      issueCount: feedback?.errors.length ?? 0,
      warningCount: feedback?.warnings.length ?? 0,
    };
  });

  return feedbackMap;
}

function buildSelectedCanvasTarget(
  selectedCanvasNodeId: string | null,
  steps: WorkflowStepDraft[],
  conditionDraft: WorkflowConditionDraft | null,
): SelectedCanvasTarget | null {
  if (!selectedCanvasNodeId) {
    return null;
  }
  if (selectedCanvasNodeId === "start_1") {
    return { kind: "start" };
  }
  if (selectedCanvasNodeId === "end_1") {
    return { kind: "end" };
  }

  const mainIndex = steps.findIndex((step) => step.nodeId === selectedCanvasNodeId);
  if (mainIndex >= 0) {
    return { kind: "main-step", index: mainIndex, step: steps[mainIndex]! };
  }

  if (conditionDraft?.nodeId === selectedCanvasNodeId) {
    return { kind: "condition", condition: conditionDraft };
  }

  const yesIndex = conditionDraft?.yesSteps.findIndex((step) => step.nodeId === selectedCanvasNodeId) ?? -1;
  if (conditionDraft && yesIndex >= 0) {
    return { kind: "branch-step", branch: "yes", index: yesIndex, step: conditionDraft.yesSteps[yesIndex]! };
  }

  const noIndex = conditionDraft?.noSteps.findIndex((step) => step.nodeId === selectedCanvasNodeId) ?? -1;
  if (conditionDraft && noIndex >= 0) {
    return { kind: "branch-step", branch: "no", index: noIndex, step: conditionDraft.noSteps[noIndex]! };
  }

  return null;
}

function buildInspectableCanvasNodes(
  steps: WorkflowStepDraft[],
  conditionDraft: WorkflowConditionDraft | null,
  canvasNodeFeedback: CanvasNodeFeedback,
): InspectableCanvasNode[] {
  const nodes: InspectableCanvasNode[] = [
    {
      id: "start_1",
      label: "Start",
      issueCount: 0,
      warningCount: 0,
    },
    ...steps.map((step, index) => ({
      id: step.nodeId,
      label: `主流程 Step ${index + 1}`,
      issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
      warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
    })),
  ];

  if (conditionDraft) {
    nodes.push({
      id: conditionDraft.nodeId,
      label: "条件节点",
      issueCount: canvasNodeFeedback[conditionDraft.nodeId]?.issueCount ?? 0,
      warningCount: canvasNodeFeedback[conditionDraft.nodeId]?.warningCount ?? 0,
    });
    nodes.push(
      ...conditionDraft.yesSteps.map((step, index) => ({
        id: step.nodeId,
        label: `YES ${index + 1}`,
        issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
        warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
      })),
    );
    nodes.push(
      ...conditionDraft.noSteps.map((step, index) => ({
        id: step.nodeId,
        label: `NO ${index + 1}`,
        issueCount: canvasNodeFeedback[step.nodeId]?.issueCount ?? 0,
        warningCount: canvasNodeFeedback[step.nodeId]?.warningCount ?? 0,
      })),
    );
  }

  nodes.push({
    id: "end_1",
    label: "End",
    issueCount: 0,
    warningCount: 0,
  });

  return nodes;
}

function getRuntimeBranchTaken(
  conditionDraft: WorkflowConditionDraft | null,
  selectedRunOverlayTrace: WorkflowTraceStep[],
): "yes" | "no" | null {
  if (!conditionDraft) {
    return null;
  }

  const executedNodeIds = new Set(selectedRunOverlayTrace.map((step) => step.node_id).filter(Boolean));
  if (conditionDraft.yesSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "yes";
  }
  if (conditionDraft.noSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "no";
  }
  return null;
}

function buildJumpTargets(
  id: string | null | undefined,
  inspectableNodeLabelMap: Map<string, string>,
): NodeJumpTarget[] {
  if (!id) {
    return [];
  }
  const label = inspectableNodeLabelMap.get(id);
  return label ? [{ id, label }] : [];
}

function buildSelectedCanvasContext(
  selectedCanvasTarget: SelectedCanvasTarget | null,
  steps: WorkflowStepDraft[],
  conditionDraft: WorkflowConditionDraft | null,
  inspectableNodeLabelMap: Map<string, string>,
): SelectedCanvasContext {
  if (!selectedCanvasTarget) {
    return { previous: [], next: [] };
  }

  if (selectedCanvasTarget.kind === "start") {
    return {
      previous: [],
      next: buildJumpTargets(steps[0]?.nodeId ?? conditionDraft?.nodeId ?? "end_1", inspectableNodeLabelMap),
    };
  }

  if (selectedCanvasTarget.kind === "end") {
    if (!conditionDraft) {
      return {
        previous: buildJumpTargets(steps[steps.length - 1]?.nodeId ?? "start_1", inspectableNodeLabelMap),
        next: [],
      };
    }

    const previous: NodeJumpTarget[] = [];
    const yesTailId = conditionDraft.yesSteps[conditionDraft.yesSteps.length - 1]?.nodeId ?? conditionDraft.nodeId;
    const noTailId = conditionDraft.noSteps[conditionDraft.noSteps.length - 1]?.nodeId ?? conditionDraft.nodeId;
    const seen = new Set<string>();

    for (const id of [yesTailId, noTailId]) {
      if (!id || seen.has(id)) {
        continue;
      }
      const label = inspectableNodeLabelMap.get(id);
      if (label) {
        previous.push({ id, label });
        seen.add(id);
      }
    }

    return { previous, next: [] };
  }

  if (selectedCanvasTarget.kind === "main-step") {
    return {
      previous: buildJumpTargets(
        selectedCanvasTarget.index > 0 ? steps[selectedCanvasTarget.index - 1]?.nodeId ?? null : "start_1",
        inspectableNodeLabelMap,
      ),
      next: buildJumpTargets(
        selectedCanvasTarget.index < steps.length - 1
          ? steps[selectedCanvasTarget.index + 1]?.nodeId ?? null
          : conditionDraft?.nodeId ?? "end_1",
        inspectableNodeLabelMap,
      ),
    };
  }

  if (selectedCanvasTarget.kind === "condition") {
    const next: NodeJumpTarget[] = [];
    for (const id of [
      conditionDraft?.yesSteps[0]?.nodeId ?? "end_1",
      conditionDraft?.noSteps[0]?.nodeId ?? "end_1",
    ]) {
      const label = inspectableNodeLabelMap.get(id);
      if (label && !next.some((item) => item.id === id)) {
        next.push({ id, label });
      }
    }

    return {
      previous: buildJumpTargets(steps[steps.length - 1]?.nodeId ?? "start_1", inspectableNodeLabelMap),
      next,
    };
  }

  const branchSteps = selectedCanvasTarget.branch === "yes"
    ? conditionDraft?.yesSteps ?? []
    : conditionDraft?.noSteps ?? [];

  return {
    previous: buildJumpTargets(
      selectedCanvasTarget.index > 0
        ? branchSteps[selectedCanvasTarget.index - 1]?.nodeId ?? null
        : conditionDraft?.nodeId ?? null,
      inspectableNodeLabelMap,
    ),
    next: buildJumpTargets(
      branchSteps[selectedCanvasTarget.index + 1]?.nodeId ?? "end_1",
      inspectableNodeLabelMap,
    ),
  };
}

export function useWorkflowInspectorState({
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
}: UseWorkflowInspectorStateOptions): UseWorkflowInspectorStateResult {
  return useMemo(() => {
    const canvasNodeFeedback = buildCanvasNodeFeedback(
      steps,
      conditionDraft,
      mainStepFeedback,
      yesStepFeedback,
      noStepFeedback,
      conditionIssues,
    );
    const selectedCanvasTarget = buildSelectedCanvasTarget(selectedCanvasNodeId, steps, conditionDraft);
    const inspectableCanvasNodes = buildInspectableCanvasNodes(steps, conditionDraft, canvasNodeFeedback);
    const inspectableNodeLabelMap = new Map(inspectableCanvasNodes.map((node) => [node.id, node.label]));
    const issueNodeIds = inspectableCanvasNodes.filter((node) => node.issueCount > 0).map((node) => node.id);
    const warningNodeIds = inspectableCanvasNodes
      .filter((node) => node.issueCount === 0 && node.warningCount > 0)
      .map((node) => node.id);
    const selectedInspectableNode = selectedCanvasNodeId
      ? inspectableCanvasNodes.find((node) => node.id === selectedCanvasNodeId) ?? null
      : null;
    const propertyPanelSummary = selectedInspectableNode
      ? `当前聚焦 ${selectedInspectableNode.label}，可直接调整节点配置与上下游跳转。`
      : isEditMode
        ? "查看草稿状态、快速编辑与调试摘要，按需展开完整编排。"
        : "选中节点后，这里会切到 quick edit；未选中时显示草稿状态。";
    const selectedIssueIndex = selectedCanvasNodeId ? issueNodeIds.indexOf(selectedCanvasNodeId) : -1;
    const selectedWarningIndex = selectedCanvasNodeId ? warningNodeIds.indexOf(selectedCanvasNodeId) : -1;
    const runtimeTraceByNodeId = new Map(
      selectedRunOverlayTrace
        .filter((step): step is WorkflowTraceStep & { node_id: string } => Boolean(step.node_id))
        .map((step) => [step.node_id, step] as const),
    );
    const runtimeBranchTaken = getRuntimeBranchTaken(conditionDraft, selectedRunOverlayTrace);
    const selectedRuntimeStep = selectedCanvasNodeId
      ? runtimeTraceByNodeId.get(selectedCanvasNodeId) ?? null
      : null;

    let selectedRuntimeSummary: string | null = null;
    if (selectedCanvasTarget && selectedRunOverlayDetail) {
      if (selectedCanvasTarget.kind === "start") {
        selectedRuntimeSummary = `当前覆盖的是一次 ${getWorkflowRunStatusLabel(selectedRunOverlayDetail.status)} workflow 运行。`;
      } else if (selectedCanvasTarget.kind === "end") {
        selectedRuntimeSummary = selectedRunOverlayDetail.status === "success"
          ? "这次运行已经到达 End。"
          : "这次运行还没有到达 End。";
      } else if (selectedCanvasTarget.kind === "condition") {
        if (runtimeBranchTaken === "yes") {
          selectedRuntimeSummary = "这次运行命中了 YES 分支。";
        } else if (runtimeBranchTaken === "no") {
          selectedRuntimeSummary = "这次运行命中了 NO 分支。";
        } else {
          selectedRuntimeSummary = selectedRunOverlayDetail.status === "running" || selectedRunOverlayDetail.status === "queued"
            ? "当前运行还没有留下可判断条件节点走向的分支轨迹。"
            : "这次运行没有留下可判断条件节点分支走向的轨迹。";
        }
      }
    }

    const selectedCanvasContext = buildSelectedCanvasContext(
      selectedCanvasTarget,
      steps,
      conditionDraft,
      inspectableNodeLabelMap,
    );

    return {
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
    };
  }, [
    conditionDraft,
    conditionIssues,
    isEditMode,
    mainStepFeedback,
    noStepFeedback,
    selectedCanvasNodeId,
    selectedRunOverlayDetail,
    selectedRunOverlayTrace,
    steps,
    yesStepFeedback,
  ]);
}
