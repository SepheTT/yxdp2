"use client";

import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  MiniMap,
  Position,
  ReactFlow,
  type ReactFlowInstance,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { Boxes, CircleCheckBig, CircleSlash, CircleX, GitBranch, Loader2, Play, Plus, RotateCcw, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { WorkflowTraceStep } from "@/lib/api";
import { cn } from "@/lib/utils";
import {
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";
import {
  type CanvasFocusMode,
  getCanvasFocusState,
  getFocusControlMeta,
  getFocusModeForEdge,
  getFocusPathLanes,
  formatFocusControlMeta,
} from "./workflow-canvas-focus";

type WorkflowCanvasProps = {
  steps: WorkflowStepDraft[];
  condition: WorkflowConditionDraft | null;
  nodeFeedback?: Record<string, { issueCount: number; warningCount: number }>;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
  onAddMainStep?: (seed?: Partial<WorkflowStepDraft>) => void;
  onInsertMainStepAfter?: (stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
  onAddCondition?: () => void;
  onAddBranchStep?: (branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => void;
  onInsertBranchStepAfter?: (branch: "yes" | "no", stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
  onDuplicateMainStep?: (stepIndex: number) => void;
  onRemoveMainStep?: (stepIndex: number) => void;
  onMoveMainStep?: (stepIndex: number, direction: -1 | 1) => void;
  onMoveMainStepToBranch?: (branch: "yes" | "no", stepIndex: number) => void;
  onDuplicateBranchStep?: (branch: "yes" | "no", stepIndex: number) => void;
  onRemoveBranchStep?: (branch: "yes" | "no", stepIndex: number) => void;
  onMoveBranchStep?: (branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => void;
  onMoveBranchStepToMain?: (branch: "yes" | "no", stepIndex: number) => void;
  onMoveBranchStepToOtherBranch?: (branch: "yes" | "no", stepIndex: number) => void;
  onCopyBranchToOther?: (branch: "yes" | "no") => void;
  onClearBranch?: (branch: "yes" | "no") => void;
  onSwapConditionBranches?: () => void;
  onRemoveCondition?: () => void;
  draggedCatalogSkill?: CanvasCatalogSkill | null;
  runtimeOverlay?: {
    runId: string;
    label: string;
    status: string;
    trace: WorkflowTraceStep[];
  } | null;
  onClearRuntimeOverlay?: () => void;
  onDeleteSelectedNode?: () => void;
  onDuplicateSelectedNode?: () => void;
  onDeselectAll?: () => void;
  onCycleSelectedNode?: (direction: 1 | -1) => void;
  onContextMenu?: (event: React.MouseEvent, nodeId: string | null) => void;
};

type CanvasAction = {
  id: string;
  label: string;
  onClick?: () => void;
  tone?: "default" | "danger";
};

type CanvasCatalogSkill = {
  skillId: string;
  skillName: string;
};

type CanvasNodeRuntime = {
  label: string;
  status: string;
  durationMs?: number | null;
  current?: boolean;
};

type DisplayCanvasNodeData = {
  kind: "display";
  label: string;
  subtitle?: string;
  tone: "start" | "skill" | "condition" | "end";
  issueCount?: number;
  warningCount?: number;
  actions?: CanvasAction[];
  emphasis?: "default" | "muted";
  runtime?: CanvasNodeRuntime | null;
  onInsertAfter?: () => void;
  dragCatalogSkill?: CanvasCatalogSkill | null;
  onDropCatalogSkill?: (skill: CanvasCatalogSkill) => void;
};

type ActionCanvasNodeData = {
  kind: "action";
  label: string;
  subtitle?: string;
  actions: CanvasAction[];
  emphasis?: "default" | "muted";
  dragCatalogSkill?: CanvasCatalogSkill | null;
  onDropCatalogSkill?: (skill: CanvasCatalogSkill) => void;
};

type CanvasNodeData = DisplayCanvasNodeData | ActionCanvasNodeData;

type WorkflowCanvasNode = Node<CanvasNodeData>;

type PositionedGraph = {
  nodes: WorkflowCanvasNode[];
  edges: Array<Edge>;
};

const START_NODE_ID = "start_1";
const END_NODE_ID = "end_1";
const CANVAS_X_GAP = 250;
const CANVAS_MAIN_Y = 165;
const CANVAS_BRANCH_YES = 56;
const CANVAS_BRANCH_NO = 302;
const FIT_VIEW_OPTIONS = { padding: 0.18, maxZoom: 1.05, duration: 250 } as const;

function createNode(
  id: string,
  position: { x: number; y: number },
  data: DisplayCanvasNodeData,
): WorkflowCanvasNode {
  return {
    id,
    type: data.tone,
    position,
    data,
    draggable: true,
  };
}

function createActionNode(
  id: string,
  position: { x: number; y: number },
  data: ActionCanvasNodeData,
): WorkflowCanvasNode {
  return {
    id,
    type: "action",
    position,
    data,
    draggable: false,
    selectable: false,
    connectable: false,
    focusable: false,
  };
}

function createEdge(source: string, target: string, sourceHandle?: string): Edge {
  return {
    id: sourceHandle ? `${source}__${sourceHandle}__${target}` : `${source}__${target}`,
    source,
    target,
    sourceHandle,
    type: "smoothstep",
    animated: false,
    markerEnd: {
      type: MarkerType.ArrowClosed,
      width: 18,
      height: 18,
    },
    ...(sourceHandle ? { label: sourceHandle.toUpperCase() } : {}),
  };
}

function toCatalogSeed(skill: CanvasCatalogSkill): Partial<WorkflowStepDraft> {
  return {
    skillId: skill.skillId,
    skillName: skill.skillName,
  };
}

function getStepCanvasSubtitle(step: WorkflowStepDraft): string {
  const parts = [step.inputMode === "template" ? "按模板组织内容" : "直接使用上一步结果"];
  if (step.outputKey.trim()) {
    parts.push(`结果 ${step.outputKey.trim()}`);
  }
  return parts.join(" · ");
}

function getNodeToneLabel(tone: DisplayCanvasNodeData["tone"]): string {
  switch (tone) {
    case "start":
      return "开始";
    case "skill":
      return "子技能";
    case "condition":
      return "条件";
    case "end":
      return "结束";
    default:
      return "节点";
  }
}

function getNodeToneVariant(
  tone: DisplayCanvasNodeData["tone"],
): "success" | "secondary" | "info" | "warning" {
  switch (tone) {
    case "start":
      return "success";
    case "condition":
      return "info";
    case "end":
      return "warning";
    default:
      return "secondary";
  }
}

function getNodeFeedbackSummary(data: DisplayCanvasNodeData): {
  label: string;
  variant: "danger" | "warning";
} | null {
  if (data.issueCount) {
    return { label: `待补齐 ${data.issueCount}`, variant: "danger" };
  }
  if (data.warningCount) {
    return { label: `提醒 ${data.warningCount}`, variant: "warning" };
  }
  return null;
}

function getRuntimeVariant(status?: string | null): "success" | "danger" | "info" | "secondary" {
  switch (status) {
    case "success":
      return "success";
    case "failed":
    case "error":
      return "danger";
    case "running":
    case "queued":
      return "info";
    default:
      return "secondary";
  }
}

function getRuntimeLabel(status?: string | null): string {
  switch (status) {
    case "success":
      return "成功";
    case "failed":
    case "error":
      return "失败";
    case "running":
      return "执行中";
    case "queued":
      return "排队中";
    default:
      return status || "未知";
  }
}

function formatRuntimeDuration(durationMs?: number | null): string | null {
  if (durationMs == null) {
    return null;
  }
  if (durationMs < 1000) {
    return `${durationMs}ms`;
  }
  return `${(durationMs / 1000).toFixed(1)}s`;
}

function getCurrentRuntimeNodeId(trace: WorkflowTraceStep[]): string | null {
  for (const step of trace) {
    if ((step.status === "running" || step.status === "queued") && step.node_id) {
      return step.node_id;
    }
  }
  for (let index = trace.length - 1; index >= 0; index -= 1) {
    const step = trace[index];
    if (step?.node_id) {
      return step.node_id;
    }
  }
  return null;
}

function getRuntimeBranchTaken(
  condition: WorkflowConditionDraft | null,
  trace: WorkflowTraceStep[],
): "yes" | "no" | null {
  if (!condition) {
    return null;
  }
  const executedNodeIds = new Set(trace.map((step) => step.node_id).filter(Boolean));
  if (condition.yesSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "yes";
  }
  if (condition.noSteps.some((step) => executedNodeIds.has(step.nodeId))) {
    return "no";
  }
  return null;
}

function getPositionedGraph(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  nodeFeedback: Record<string, { issueCount: number; warningCount: number }>,
  callbacks: {
    onAddMainStep?: (seed?: Partial<WorkflowStepDraft>) => void;
    onInsertMainStepAfter?: (stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
    onAddCondition?: () => void;
    onAddBranchStep?: (branch: "yes" | "no", seed?: Partial<WorkflowStepDraft>) => void;
    onInsertBranchStepAfter?: (branch: "yes" | "no", stepIndex: number, seed?: Partial<WorkflowStepDraft>) => void;
    onDuplicateMainStep?: (stepIndex: number) => void;
    onRemoveMainStep?: (stepIndex: number) => void;
    onMoveMainStep?: (stepIndex: number, direction: -1 | 1) => void;
    onMoveMainStepToBranch?: (branch: "yes" | "no", stepIndex: number) => void;
    onDuplicateBranchStep?: (branch: "yes" | "no", stepIndex: number) => void;
    onRemoveBranchStep?: (branch: "yes" | "no", stepIndex: number) => void;
    onMoveBranchStep?: (branch: "yes" | "no", stepIndex: number, direction: -1 | 1) => void;
    onMoveBranchStepToMain?: (branch: "yes" | "no", stepIndex: number) => void;
    onMoveBranchStepToOtherBranch?: (branch: "yes" | "no", stepIndex: number) => void;
    onCopyBranchToOther?: (branch: "yes" | "no") => void;
    onClearBranch?: (branch: "yes" | "no") => void;
    onSwapConditionBranches?: () => void;
    onRemoveCondition?: () => void;
    draggedCatalogSkill?: CanvasCatalogSkill | null;
  },
): PositionedGraph {
  const nodes: WorkflowCanvasNode[] = [];
  const edges: Array<Edge> = [];

  const startX = 40;
  nodes.push(createNode(START_NODE_ID, { x: startX, y: CANVAS_MAIN_Y }, {
    kind: "display",
    label: "开始",
    subtitle: "流程输入",
    tone: "start",
    onInsertAfter: () => callbacks.onAddMainStep?.(),
    dragCatalogSkill: callbacks.draggedCatalogSkill,
    onDropCatalogSkill: (skill) => callbacks.onAddMainStep?.(toCatalogSeed(skill)),
  }));

  let currentX = startX + CANVAS_X_GAP;
  if (steps.length === 0 && !condition) {
    const terminalActionX = startX + CANVAS_X_GAP;
    nodes.push(createActionNode("action_main_terminal", { x: terminalActionX, y: CANVAS_MAIN_Y }, {
      kind: "action",
      label: "从这里开始搭主流程",
      subtitle: "先添加第一步，后面才能在末尾挂条件分支。",
      actions: [
        {
          id: "add-main-step",
          label: "添加主流程步骤",
          onClick: callbacks.onAddMainStep,
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddMainStep
        ? (skill) => callbacks.onAddMainStep?.(toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(START_NODE_ID, "action_main_terminal"));
    currentX += CANVAS_X_GAP;
  }
  for (const [index, step] of steps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: currentX, y: CANVAS_MAIN_Y }, {
        kind: "display",
        label: step.skillName || `主流程 Step ${index + 1}`,
        subtitle: getStepCanvasSubtitle(step),
        tone: "skill",
      issueCount: feedback?.issueCount ?? 0,
      warningCount: feedback?.warningCount ?? 0,
      actions: [
        ...(index > 0 ? [
          {
            id: `move-main-up-${index}`,
            label: "上移",
            onClick: () => callbacks.onMoveMainStep?.(index, -1 as const),
          },
        ] : []),
        ...(index < steps.length - 1 ? [
          {
            id: `move-main-down-${index}`,
            label: "下移",
            onClick: () => callbacks.onMoveMainStep?.(index, 1 as const),
          },
        ] : []),
        {
          id: `duplicate-main-${index}`,
          label: "复制",
          onClick: () => callbacks.onDuplicateMainStep?.(index),
        },
        ...(condition && steps.length > 1 ? [
          {
            id: `move-main-yes-${index}`,
            label: "送到是分支",
            onClick: () => callbacks.onMoveMainStepToBranch?.("yes", index),
          },
          {
            id: `move-main-no-${index}`,
            label: "送到否分支",
            onClick: () => callbacks.onMoveMainStepToBranch?.("no", index),
          },
        ] : []),
        {
          id: `remove-main-${index}`,
          label: "删除",
          tone: "danger",
          onClick: () => callbacks.onRemoveMainStep?.(index),
        },
      ],
      onInsertAfter: () => callbacks.onInsertMainStepAfter?.(index),
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: (skill) => callbacks.onInsertMainStepAfter?.(index, toCatalogSeed(skill)),
    }));
    if (index === 0) {
      edges.push(createEdge(START_NODE_ID, step.nodeId));
    } else {
      const actionId = `action_main_after_${steps[index - 1]!.nodeId}`;
      nodes.push(createActionNode(actionId, { x: currentX - CANVAS_X_GAP / 2, y: CANVAS_MAIN_Y }, {
        kind: "action",
        label: "在这里插入主流程步骤",
        actions: [
          {
            id: `insert-main-${index - 1}`,
            label: "插入步骤",
            onClick: () => callbacks.onInsertMainStepAfter?.(index - 1),
          },
        ],
        dragCatalogSkill: callbacks.draggedCatalogSkill,
        onDropCatalogSkill: callbacks.onInsertMainStepAfter
          ? (skill) => callbacks.onInsertMainStepAfter?.(index - 1, toCatalogSeed(skill))
          : undefined,
      }));
      edges.push(createEdge(steps[index - 1]!.nodeId, actionId));
      edges.push(createEdge(actionId, step.nodeId));
    }
    currentX += CANVAS_X_GAP;
  }

  if (!condition) {
    if (steps.length > 0) {
      const terminalActionId = "action_main_terminal";
      nodes.push(createActionNode(terminalActionId, { x: currentX, y: CANVAS_MAIN_Y }, {
        kind: "action",
        label: "主流程末尾",
        subtitle: "可以继续追加步骤，或在这里挂一个条件分支。",
        actions: [
          {
            id: "append-main-step",
            label: "加一步",
            onClick: callbacks.onAddMainStep,
          },
          {
            id: "append-condition",
            label: "加条件",
            onClick: callbacks.onAddCondition,
          },
        ],
        dragCatalogSkill: callbacks.draggedCatalogSkill,
        onDropCatalogSkill: callbacks.onAddMainStep
          ? (skill) => callbacks.onAddMainStep?.(toCatalogSeed(skill))
          : undefined,
      }));
      edges.push(createEdge(steps[steps.length - 1]!.nodeId, terminalActionId));
      currentX += CANVAS_X_GAP;
    }
    nodes.push(createNode(END_NODE_ID, { x: currentX, y: CANVAS_MAIN_Y }, {
      kind: "display",
      label: "结束",
      subtitle: steps.length > 0 ? "主流程结束" : "等待编排",
      tone: "end",
    }));
    edges.push(createEdge("action_main_terminal", END_NODE_ID));
    return { nodes, edges };
  }

  const conditionFeedback = nodeFeedback[condition.nodeId];
  if (steps.length > 0) {
    const beforeConditionActionId = "action_main_before_condition";
    nodes.push(createActionNode(beforeConditionActionId, { x: currentX, y: CANVAS_MAIN_Y }, {
      kind: "action",
      label: "在条件前追加主流程步骤",
      actions: [
        {
          id: "append-main-before-condition",
          label: "加一步",
          onClick: callbacks.onAddMainStep,
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddMainStep
        ? (skill) => callbacks.onAddMainStep?.(toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(steps[steps.length - 1]!.nodeId, beforeConditionActionId));
    currentX += CANVAS_X_GAP / 1.35;
    edges.push(createEdge(beforeConditionActionId, condition.nodeId));
  } else {
    edges.push(createEdge(START_NODE_ID, condition.nodeId));
  }
  nodes.push(createNode(condition.nodeId, { x: currentX, y: CANVAS_MAIN_Y }, {
    kind: "display",
    label: "条件判断",
    subtitle: condition.conditionType === "is_success"
      ? "按执行结果分流"
      : condition.conditionValue.trim() || "等待填写条件值",
    tone: "condition",
    issueCount: conditionFeedback?.issueCount ?? 0,
    warningCount: conditionFeedback?.warningCount ?? 0,
    actions: [
        {
          id: "condition-add-yes",
          label: "是分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("yes"),
        },
        {
          id: "condition-add-no",
          label: "否分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("no"),
        },
        {
          id: "condition-copy-yes-to-no",
          label: "是分支复制到否分支",
          onClick: () => callbacks.onCopyBranchToOther?.("yes"),
        },
        {
          id: "condition-copy-no-to-yes",
          label: "否分支复制到是分支",
          onClick: () => callbacks.onCopyBranchToOther?.("no"),
        },
        {
          id: "condition-clear-yes",
          label: "清空是分支",
          tone: "danger",
          onClick: () => callbacks.onClearBranch?.("yes"),
        },
        {
          id: "condition-clear-no",
          label: "清空否分支",
          tone: "danger",
          onClick: () => callbacks.onClearBranch?.("no"),
        },
      {
        id: "condition-swap",
        label: "交换分支",
        onClick: callbacks.onSwapConditionBranches,
      },
      {
        id: "condition-remove",
        label: "删除条件",
        tone: "danger",
        onClick: callbacks.onRemoveCondition,
      },
    ],
  }));

  const longestBranch = Math.max(condition.yesSteps.length, condition.noSteps.length, 1);
  const endX = currentX + CANVAS_X_GAP * (longestBranch + 1.35);
  nodes.push(createNode(END_NODE_ID, { x: endX, y: CANVAS_MAIN_Y }, {
    kind: "display",
    label: "结束",
    subtitle: "分支汇总结束",
    tone: "end",
  }));

  let yesPrev = condition.nodeId;
  let yesX = currentX + CANVAS_X_GAP;
  if (condition.yesSteps.length === 0) {
    const actionId = "action_yes_terminal";
    nodes.push(createActionNode(actionId, { x: yesX, y: CANVAS_BRANCH_YES }, {
      kind: "action",
      label: "是分支还没有步骤",
      actions: [
        {
          id: "append-yes-step",
          label: "是分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("yes"),
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddBranchStep
        ? (skill) => callbacks.onAddBranchStep?.("yes", toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(condition.nodeId, actionId, "yes"));
    edges.push(createEdge(actionId, END_NODE_ID));
  } else {
    for (const [index, step] of condition.yesSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: yesX, y: CANVAS_BRANCH_YES }, {
        kind: "display",
        label: step.skillName || `是分支 ${index + 1}`,
        subtitle: getStepCanvasSubtitle(step),
        tone: "skill",
        issueCount: feedback?.issueCount ?? 0,
        warningCount: feedback?.warningCount ?? 0,
        actions: [
          ...(index > 0 ? [
            {
              id: `move-yes-up-${index}`,
              label: "上移",
              onClick: () => callbacks.onMoveBranchStep?.("yes", index, -1 as const),
            },
          ] : []),
          ...(index < condition.yesSteps.length - 1 ? [
            {
              id: `move-yes-down-${index}`,
              label: "下移",
              onClick: () => callbacks.onMoveBranchStep?.("yes", index, 1 as const),
            },
          ] : []),
          {
            id: `duplicate-yes-${index}`,
            label: "复制",
            onClick: () => callbacks.onDuplicateBranchStep?.("yes", index),
          },
          {
            id: `move-yes-main-${index}`,
            label: "回主流程",
            onClick: () => callbacks.onMoveBranchStepToMain?.("yes", index),
          },
          {
            id: `move-yes-no-${index}`,
            label: "送到否分支",
            onClick: () => callbacks.onMoveBranchStepToOtherBranch?.("yes", index),
          },
          {
            id: `remove-yes-${index}`,
            label: "删除",
            tone: "danger",
            onClick: () => callbacks.onRemoveBranchStep?.("yes", index),
          },
        ],
        onInsertAfter: () => callbacks.onInsertBranchStepAfter?.("yes", index),
        dragCatalogSkill: callbacks.draggedCatalogSkill,
        onDropCatalogSkill: (skill) => callbacks.onInsertBranchStepAfter?.("yes", index, toCatalogSeed(skill)),
      }));
      if (index === 0) {
        edges.push(createEdge(yesPrev, step.nodeId, "yes"));
      } else {
        const actionId = `action_yes_after_${condition.yesSteps[index - 1]!.nodeId}`;
        nodes.push(createActionNode(actionId, { x: yesX - CANVAS_X_GAP / 2, y: CANVAS_BRANCH_YES }, {
          kind: "action",
          label: "在是分支这里插入步骤",
          actions: [
            {
              id: `insert-yes-${index - 1}`,
              label: "插入步骤",
              onClick: () => callbacks.onInsertBranchStepAfter?.("yes", index - 1),
            },
          ],
          dragCatalogSkill: callbacks.draggedCatalogSkill,
          onDropCatalogSkill: callbacks.onInsertBranchStepAfter
            ? (skill) => callbacks.onInsertBranchStepAfter?.("yes", index - 1, toCatalogSeed(skill))
            : undefined,
        }));
        edges.push(createEdge(yesPrev, actionId));
        edges.push(createEdge(actionId, step.nodeId));
      }
      yesPrev = step.nodeId;
      yesX += CANVAS_X_GAP;
    }
    const actionId = "action_yes_terminal";
    nodes.push(createActionNode(actionId, { x: yesX, y: CANVAS_BRANCH_YES }, {
      kind: "action",
      label: "继续扩展是分支",
      actions: [
        {
          id: "append-yes-step",
          label: "是分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("yes"),
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddBranchStep
        ? (skill) => callbacks.onAddBranchStep?.("yes", toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(yesPrev, actionId));
    edges.push(createEdge(actionId, END_NODE_ID));
  }

  let noPrev = condition.nodeId;
  let noX = currentX + CANVAS_X_GAP;
  if (condition.noSteps.length === 0) {
    const actionId = "action_no_terminal";
    nodes.push(createActionNode(actionId, { x: noX, y: CANVAS_BRANCH_NO }, {
      kind: "action",
      label: "否分支还没有步骤",
      actions: [
        {
          id: "append-no-step",
          label: "否分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("no"),
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddBranchStep
        ? (skill) => callbacks.onAddBranchStep?.("no", toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(condition.nodeId, actionId, "no"));
    edges.push(createEdge(actionId, END_NODE_ID));
  } else {
    for (const [index, step] of condition.noSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: noX, y: CANVAS_BRANCH_NO }, {
        kind: "display",
        label: step.skillName || `否分支 ${index + 1}`,
        subtitle: getStepCanvasSubtitle(step),
        tone: "skill",
        issueCount: feedback?.issueCount ?? 0,
        warningCount: feedback?.warningCount ?? 0,
        actions: [
          ...(index > 0 ? [
            {
              id: `move-no-up-${index}`,
              label: "上移",
              onClick: () => callbacks.onMoveBranchStep?.("no", index, -1 as const),
            },
          ] : []),
          ...(index < condition.noSteps.length - 1 ? [
            {
              id: `move-no-down-${index}`,
              label: "下移",
              onClick: () => callbacks.onMoveBranchStep?.("no", index, 1 as const),
            },
          ] : []),
          {
            id: `duplicate-no-${index}`,
            label: "复制",
            onClick: () => callbacks.onDuplicateBranchStep?.("no", index),
          },
          {
            id: `move-no-main-${index}`,
            label: "回主流程",
            onClick: () => callbacks.onMoveBranchStepToMain?.("no", index),
          },
          {
            id: `move-no-yes-${index}`,
            label: "送到是分支",
            onClick: () => callbacks.onMoveBranchStepToOtherBranch?.("no", index),
          },
          {
            id: `remove-no-${index}`,
            label: "删除",
            tone: "danger",
            onClick: () => callbacks.onRemoveBranchStep?.("no", index),
          },
        ],
        onInsertAfter: () => callbacks.onInsertBranchStepAfter?.("no", index),
        dragCatalogSkill: callbacks.draggedCatalogSkill,
        onDropCatalogSkill: (skill) => callbacks.onInsertBranchStepAfter?.("no", index, toCatalogSeed(skill)),
      }));
      if (index === 0) {
        edges.push(createEdge(noPrev, step.nodeId, "no"));
      } else {
        const actionId = `action_no_after_${condition.noSteps[index - 1]!.nodeId}`;
        nodes.push(createActionNode(actionId, { x: noX - CANVAS_X_GAP / 2, y: CANVAS_BRANCH_NO }, {
          kind: "action",
          label: "在否分支这里插入步骤",
          actions: [
            {
              id: `insert-no-${index - 1}`,
              label: "插入步骤",
              onClick: () => callbacks.onInsertBranchStepAfter?.("no", index - 1),
            },
          ],
          dragCatalogSkill: callbacks.draggedCatalogSkill,
          onDropCatalogSkill: callbacks.onInsertBranchStepAfter
            ? (skill) => callbacks.onInsertBranchStepAfter?.("no", index - 1, toCatalogSeed(skill))
            : undefined,
        }));
        edges.push(createEdge(noPrev, actionId));
        edges.push(createEdge(actionId, step.nodeId));
      }
      noPrev = step.nodeId;
      noX += CANVAS_X_GAP;
    }
    const actionId = "action_no_terminal";
    nodes.push(createActionNode(actionId, { x: noX, y: CANVAS_BRANCH_NO }, {
      kind: "action",
      label: "继续扩展否分支",
      actions: [
        {
          id: "append-no-step",
          label: "否分支加一步",
          onClick: () => callbacks.onAddBranchStep?.("no"),
        },
      ],
      dragCatalogSkill: callbacks.draggedCatalogSkill,
      onDropCatalogSkill: callbacks.onAddBranchStep
        ? (skill) => callbacks.onAddBranchStep?.("no", toCatalogSeed(skill))
        : undefined,
    }));
    edges.push(createEdge(noPrev, actionId));
    edges.push(createEdge(actionId, END_NODE_ID));
  }

  return { nodes, edges };
}

function mergeNodePositions(
  previous: WorkflowCanvasNode[],
  next: WorkflowCanvasNode[],
): WorkflowCanvasNode[] {
  const previousPositions = new Map(previous.map((node) => [node.id, node.position]));
  return next.map((node) => ({
    ...node,
    position: previousPositions.get(node.id) ?? node.position,
  }));
}

function buildVisualSignature(graph: PositionedGraph): string {
  return JSON.stringify({
    nodes: graph.nodes.map((node) => {
      if (node.data.kind !== "display") {
        return {
          id: node.id,
          kind: node.data.kind,
          label: node.data.label,
          subtitle: node.data.subtitle ?? null,
          emphasis: node.data.emphasis ?? "default",
          dragCatalogSkillId: node.data.dragCatalogSkill?.skillId ?? null,
          actionIds: node.data.actions.map((action) => action.id),
        };
      }

      return {
        id: node.id,
        kind: node.data.kind,
        label: node.data.label,
        subtitle: node.data.subtitle ?? null,
        emphasis: node.data.emphasis ?? "default",
        issueCount: node.data.issueCount ?? 0,
        warningCount: node.data.warningCount ?? 0,
        runtime: node.data.runtime
          ? {
            label: node.data.runtime.label,
            status: node.data.runtime.status,
            durationMs: node.data.runtime.durationMs ?? null,
            current: Boolean(node.data.runtime.current),
          }
          : null,
      };
    }),
    edges: graph.edges.map((edge) => {
      const edgeStyle = edge.style as {
        stroke?: string;
        strokeWidth?: number;
        opacity?: number;
      } | undefined;
      const edgeLabelStyle = edge.labelStyle as {
        fill?: string;
        fontWeight?: number | string;
      } | undefined;

      return {
        id: edge.id,
        label: typeof edge.label === "string" ? edge.label : null,
        animated: edge.animated,
        stroke: edgeStyle?.stroke ?? null,
        strokeWidth: edgeStyle?.strokeWidth ?? null,
        opacity: edgeStyle?.opacity ?? null,
        labelFill: edgeLabelStyle?.fill ?? null,
        labelWeight: edgeLabelStyle?.fontWeight ?? null,
      };
    }),
  });
}

const toneClasses: Record<DisplayCanvasNodeData["tone"], string> = {
  start: "border-emerald-200 bg-[linear-gradient(180deg,rgba(236,253,245,0.92),rgba(255,255,255,0.98))] text-foreground",
  skill: "border-border-faint bg-[linear-gradient(180deg,rgba(255,255,255,0.98),rgba(248,250,252,0.96))] text-foreground",
  condition: "border-sky-200 bg-[linear-gradient(180deg,rgba(239,246,255,0.94),rgba(255,255,255,0.98))] text-foreground",
  end: "border-amber-200 bg-[linear-gradient(180deg,rgba(255,251,235,0.94),rgba(255,255,255,0.98))] text-foreground",
};

const FlowNodeCard = memo(function FlowNodeCard({
  id,
  data,
  selected,
}: NodeProps<WorkflowCanvasNode>) {
  if (data.kind !== "display") {
    return null;
  }

  const feedbackSummary = getNodeFeedbackSummary(data);

  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={data.label}
      data-testid={`workflow-node-${id}`}
      className={cn(
        "relative min-w-[168px] rounded-xl border px-3.5 py-3 shadow-sm transition-all duration-150",
        toneClasses[data.tone],
        data.emphasis === "muted" ? "opacity-40 saturate-75" : "hover:-translate-y-0.5 hover:shadow-md",
        selected && feedbackSummary
          ? "ring-2 ring-amber-500/55 shadow-md"
          : selected
            ? "ring-2 ring-primary/45 shadow-md"
            : data.runtime?.status === "running"
              ? "ring-2 ring-info/40 shadow-md"
              : data.runtime?.status === "success"
                ? "ring-2 ring-success/30"
                : (data.runtime?.status === "failed" || data.runtime?.status === "error")
                  ? "ring-2 ring-danger/35"
                  : "ring-0",
      )}
    >
      {data.tone === "start" ? <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !border-0 !bg-success" /> : null}
      {data.tone === "end" ? <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !border-0 !bg-warning" /> : null}
      {data.tone === "skill" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !border-0 !bg-muted-foreground" />
          <Handle type="source" position={Position.Right} className="!h-2.5 !w-2.5 !border-0 !bg-primary" />
        </>
      ) : null}
      {data.tone === "condition" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-2.5 !w-2.5 !border-0 !bg-info" />
          <Handle
            id="yes"
            type="source"
            position={Position.Right}
            style={{ top: "38%" }}
            className="!h-2.5 !w-2.5 !border-0 !bg-success"
          />
          <span className="pointer-events-none absolute right-[-24px] text-[10px] font-medium text-success-fg" style={{ top: "calc(38% - 7px)" }}>
            是
          </span>
          <Handle
            id="no"
            type="source"
            position={Position.Right}
            style={{ top: "68%" }}
            className="!h-2.5 !w-2.5 !border-0 !bg-warning"
          />
          <span className="pointer-events-none absolute right-[-24px] text-[10px] font-medium text-warning-fg" style={{ top: "calc(68% - 7px)" }}>
            否
          </span>
        </>
      ) : null}

      <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <Badge variant={getNodeToneVariant(data.tone)} className="h-5 rounded-md px-2 text-[10px]">
            {getNodeToneLabel(data.tone)}
          </Badge>
          {feedbackSummary ? (
            <Badge
              data-testid={`workflow-node-warning-${id}`}
              variant={feedbackSummary.variant}
              className="h-5 rounded-md px-2 text-[10px]"
              title={feedbackSummary.label}
            >
              {feedbackSummary.label}
            </Badge>
          ) : null}
        </div>

        <div className="flex items-start gap-2">
          <div className="mt-0.5 shrink-0 rounded-md border border-border-faint bg-background/70 p-1 text-muted-foreground">
            {data.tone === "start" ? <Play className="h-3.5 w-3.5 text-success-fg" /> : null}
            {data.tone === "skill" ? <Boxes className="h-3.5 w-3.5 text-muted-foreground" /> : null}
            {data.tone === "condition" ? <GitBranch className="h-3.5 w-3.5 text-info-fg" /> : null}
            {data.tone === "end" ? <CircleSlash className="h-3.5 w-3.5 text-warning-fg" /> : null}
          </div>
          <div className="min-w-0 flex-1">
            <div className="truncate text-sm font-semibold leading-5">{data.label}</div>
            {data.subtitle ? (
              <div className="mt-0.5 text-[11px] leading-5 text-muted-foreground">{data.subtitle}</div>
            ) : null}
          </div>
        </div>
      </div>

      {data.runtime ? (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
          {data.runtime.status === "running" ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-info-fg" />
          ) : data.runtime.status === "success" ? (
            <CircleCheckBig className="h-3.5 w-3.5 text-success" />
          ) : data.runtime.status === "failed" || data.runtime.status === "error" ? (
            <CircleX className="h-3.5 w-3.5 text-danger" />
          ) : null}
          <Badge variant={getRuntimeVariant(data.runtime.status)} className="h-5 rounded-md px-2 text-[10px]">
            {data.runtime.label || getRuntimeLabel(data.runtime.status)}
          </Badge>
          {formatRuntimeDuration(data.runtime.durationMs) ? (
            <span className="text-[11px] text-muted-foreground">
              {formatRuntimeDuration(data.runtime.durationMs)}
            </span>
          ) : null}
          {data.runtime.current ? (
            <span className="rounded-md border border-info-border bg-info-bg/70 px-2 py-0.5 text-[10px] font-medium text-info-fg">
              当前焦点
            </span>
          ) : null}
        </div>
      ) : null}

      {data.tone !== "end" && data.onInsertAfter ? (
        <div
          className="mt-2.5 flex items-center justify-center"
          onDragOver={(event) => {
            if (!data.dragCatalogSkill || !data.onDropCatalogSkill) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
          }}
          onDrop={(event) => {
            if (!data.dragCatalogSkill || !data.onDropCatalogSkill) return;
            event.preventDefault();
            event.stopPropagation();
            data.onDropCatalogSkill(data.dragCatalogSkill);
          }}
        >
          <button
            type="button"
            aria-label={data.label ? `${data.label} 后插入步骤` : "后插入步骤"}
            className="flex h-6 w-6 items-center justify-center rounded-full border border-dashed border-border-faint bg-background/80 text-muted-foreground transition-colors hover:border-info/70 hover:bg-info-bg/25 hover:text-info-fg"
            onClick={(event) => {
              event.preventDefault();
              event.stopPropagation();
              data.onInsertAfter?.();
            }}
          >
            <Plus className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : null}
    </div>
  );
});

const FlowActionNode = memo(function FlowActionNode({
  id,
  data,
}: NodeProps<WorkflowCanvasNode>) {
  if (data.kind !== "action") {
    return null;
  }

  const [dragOver, setDragOver] = useState(false);
  const canDropCatalogSkill = Boolean(data.dragCatalogSkill && data.onDropCatalogSkill);
  const primaryAction = data.actions[0];

  return (
    <div
      className={cn(
        "flex items-center justify-center rounded-full border border-dashed transition-all duration-150",
        dragOver ? "h-9 w-9 border-2 border-info/60 bg-info-bg/40 shadow-md scale-105" : "h-7 w-7",
        data.emphasis === "muted" ? "border-border-faint bg-background/80 opacity-35 saturate-50" : "border-border-faint bg-background/90 shadow-sm hover:border-info/40 hover:bg-info-bg/15 hover:shadow",
        !dragOver && canDropCatalogSkill ? "border-info-border/60" : "",
      )}
      onDragOver={(event) => {
        if (!canDropCatalogSkill) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "copy";
        setDragOver(true);
      }}
      onDragLeave={() => setDragOver(false)}
      onDrop={(event) => {
        if (!canDropCatalogSkill || !data.dragCatalogSkill) return;
        event.preventDefault();
        event.stopPropagation();
        setDragOver(false);
        data.onDropCatalogSkill?.(data.dragCatalogSkill);
      }}
    >
      <Handle
        type="target"
        position={Position.Left}
        className="!h-2 !w-2 !border-0 !bg-transparent !opacity-0"
      />
      <Handle
        type="source"
        position={Position.Right}
        className="!h-2 !w-2 !border-0 !bg-transparent !opacity-0"
      />
      {primaryAction ? (
        <button
          type="button"
          aria-label={primaryAction.label}
          data-testid={`workflow-action-${primaryAction.id}`}
          className="flex h-full w-full items-center justify-center rounded-full text-muted-foreground transition-colors hover:text-info-fg"
          onClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            primaryAction.onClick?.();
          }}
        >
          <Plus className="h-4 w-4" />
        </button>
      ) : (
        <Plus className="h-4 w-4 text-muted-foreground" />
      )}
    </div>
  );
});

const nodeTypes = {
  start: FlowNodeCard,
  skill: FlowNodeCard,
  condition: FlowNodeCard,
  end: FlowNodeCard,
  action: FlowActionNode,
};

export function WorkflowCanvas({
  steps,
  condition,
  nodeFeedback = {},
  selectedNodeId,
  onSelectNode,
  onAddMainStep,
  onInsertMainStepAfter,
  onAddCondition,
  onAddBranchStep,
  onInsertBranchStepAfter,
  onDuplicateMainStep,
  onRemoveMainStep,
  onMoveMainStep,
  onMoveMainStepToBranch,
  onDuplicateBranchStep,
  onRemoveBranchStep,
  onMoveBranchStep,
  onMoveBranchStepToMain,
  onMoveBranchStepToOtherBranch,
  onCopyBranchToOther,
  onClearBranch,
  onSwapConditionBranches,
  onRemoveCondition,
  draggedCatalogSkill,
  runtimeOverlay,
  onClearRuntimeOverlay,
  onDeleteSelectedNode,
  onDuplicateSelectedNode,
  onDeselectAll,
  onCycleSelectedNode,
  onContextMenu,
}: WorkflowCanvasProps) {
  const [focusMode, setFocusMode] = useState<CanvasFocusMode>("auto");
  const graph = useMemo(
    () => getPositionedGraph(steps, condition, nodeFeedback, {
      onAddMainStep,
      onInsertMainStepAfter,
      onAddCondition,
      onAddBranchStep,
      onInsertBranchStepAfter,
      onDuplicateMainStep,
      onRemoveMainStep,
      onMoveMainStep,
      onMoveMainStepToBranch,
      onDuplicateBranchStep,
      onRemoveBranchStep,
      onMoveBranchStep,
      onMoveBranchStepToMain,
      onMoveBranchStepToOtherBranch,
      onCopyBranchToOther,
      onClearBranch,
      onSwapConditionBranches,
      onRemoveCondition,
      draggedCatalogSkill,
    }),
    [
      condition,
      draggedCatalogSkill,
      nodeFeedback,
      onAddBranchStep,
      onAddCondition,
      onAddMainStep,
      onDuplicateBranchStep,
      onDuplicateMainStep,
      onInsertBranchStepAfter,
      onInsertMainStepAfter,
      onMoveBranchStep,
      onMoveBranchStepToMain,
      onMoveBranchStepToOtherBranch,
      onCopyBranchToOther,
      onClearBranch,
      onMoveMainStep,
      onMoveMainStepToBranch,
      onRemoveBranchStep,
      onRemoveCondition,
      onRemoveMainStep,
      onSwapConditionBranches,
      steps,
    ],
  );

  const runtimeTraceByNodeId = useMemo(() => {
    const entries = (runtimeOverlay?.trace ?? [])
      .filter((step): step is WorkflowTraceStep & { node_id: string } => Boolean(step.node_id))
      .map((step) => [step.node_id, step] as const);
    return new Map(entries);
  }, [runtimeOverlay?.trace]);
  const runtimeCurrentNodeId = useMemo(
    () => getCurrentRuntimeNodeId(runtimeOverlay?.trace ?? []),
    [runtimeOverlay?.trace],
  );
  const runtimeBranchTaken = useMemo(
    () => getRuntimeBranchTaken(condition, runtimeOverlay?.trace ?? []),
    [condition, runtimeOverlay?.trace],
  );

  useEffect(() => {
    if (!condition && (focusMode === "condition" || focusMode === "yes" || focusMode === "no")) {
      setFocusMode("auto");
    }
  }, [condition, focusMode]);

  const focusState = useMemo(
    () => getCanvasFocusState(selectedNodeId, steps, condition, focusMode),
    [condition, focusMode, selectedNodeId, steps],
  );
  const focusPathLanes = useMemo(
    () => getFocusPathLanes(selectedNodeId, steps, condition, focusMode),
    [condition, focusMode, selectedNodeId, steps],
  );
  const focusedGraph = useMemo<PositionedGraph>(() => ({
    nodes: graph.nodes.map((node) => {
      if (node.data.kind !== "display") {
        return {
          ...node,
          data: {
            ...node.data,
            emphasis: focusState.dimmedActionIds.has(node.id) ? "muted" : "default",
          },
        };
      }
      return {
        ...node,
        data: {
          ...node.data,
          emphasis: focusState.dimmedNodeIds.has(node.id) ? "muted" : "default",
          runtime: (() => {
            const stepRuntime = runtimeTraceByNodeId.get(node.id);
            if (stepRuntime) {
              return {
                label: getRuntimeLabel(stepRuntime.status),
                status: stepRuntime.status,
                durationMs: stepRuntime.duration_ms,
                current: runtimeCurrentNodeId === node.id,
              };
            }
            if (node.id === START_NODE_ID && runtimeOverlay) {
              return {
                label: runtimeOverlay.status === "running" || runtimeOverlay.status === "queued" ? "本次运行" : "已执行",
                status: runtimeOverlay.status,
                current: runtimeCurrentNodeId == null,
              };
            }
            if (condition && node.id === condition.nodeId && runtimeBranchTaken) {
              return {
                label: runtimeBranchTaken === "yes" ? "走是分支" : "走否分支",
                status: "success",
              };
            }
            if (node.id === END_NODE_ID && runtimeOverlay?.status === "success") {
              return {
                label: "本次完成",
                status: "success",
                current: runtimeCurrentNodeId == null,
              };
            }
            return null;
          })(),
        },
      };
    }),
    edges: graph.edges.map((edge) => {
      const isActive = focusState.activeEdgeIds.has(edge.id);
      const isDimmed = focusState.dimNonActiveEdges && !isActive;
      return {
        ...edge,
        animated: isActive,
        style: {
          stroke: isActive
            ? "hsl(var(--info))"
            : isDimmed
              ? "rgba(82, 82, 91, 0.72)"
              : "rgba(82, 82, 91, 0.58)",
          strokeWidth: isActive ? 2.5 : isDimmed ? 1.8 : 1.5,
          opacity: isDimmed ? 0.68 : 1,
        },
        labelStyle: {
          fill: isActive ? "hsl(var(--info-fg))" : "rgba(82, 82, 91, 0.78)",
          fontWeight: isActive ? 700 : 500,
        },
      };
    }),
  }), [condition, focusState.activeEdgeIds, focusState.dimNonActiveEdges, focusState.dimmedActionIds, focusState.dimmedNodeIds, graph.edges, graph.nodes, runtimeBranchTaken, runtimeCurrentNodeId, runtimeOverlay, runtimeTraceByNodeId]);
  const topologySignature = useMemo(
    () => JSON.stringify({
      main: steps.map((step) => step.nodeId),
      condition: condition
        ? {
          id: condition.nodeId,
          yes: condition.yesSteps.map((step) => step.nodeId),
          no: condition.noSteps.map((step) => step.nodeId),
        }
        : null,
    }),
    [condition, steps],
  );
  const visualSignature = useMemo(
    () => buildVisualSignature(focusedGraph),
    [focusedGraph],
  );
  const [nodes, setNodes, onNodesChange] = useNodesState<WorkflowCanvasNode>(focusedGraph.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(focusedGraph.edges);
  const reactFlowRef = useRef<ReactFlowInstance<WorkflowCanvasNode, Edge> | null>(null);
  const syncedTopologySignatureRef = useRef<string | null>(null);
  const syncedVisualSignatureRef = useRef<string | null>(null);

  function fitCanvasToGraph() {
    if (!reactFlowRef.current) {
      return;
    }

    const frame = window.requestAnimationFrame(() => {
      reactFlowRef.current?.fitView(FIT_VIEW_OPTIONS);
    });

    return () => {
      window.cancelAnimationFrame(frame);
    };
  }

  useEffect(() => {
    const topologyChanged = syncedTopologySignatureRef.current !== topologySignature;
    const visualsChanged = syncedVisualSignatureRef.current !== visualSignature;

    if (!topologyChanged && !visualsChanged) {
      return;
    }

    syncedTopologySignatureRef.current = topologySignature;
    syncedVisualSignatureRef.current = visualSignature;

    if (topologyChanged) {
      setNodes(focusedGraph.nodes);
      setEdges(focusedGraph.edges);
      return;
    }

    setNodes((current) => mergeNodePositions(current, focusedGraph.nodes));
    setEdges(focusedGraph.edges);
  }, [focusedGraph.edges, focusedGraph.nodes, setEdges, setNodes, topologySignature, visualSignature]);

  useEffect(() => {
    return fitCanvasToGraph();
  }, [topologySignature]);

  function resetCanvasLayout() {
    setNodes(focusedGraph.nodes);
    setEdges(focusedGraph.edges);
    fitCanvasToGraph();
  }

  useEffect(() => {
    if (!selectedNodeId) {
      setNodes((current) => current.map((node) => ({ ...node, selected: false })));
      return;
    }
    setNodes((current) => current.map((node) => ({ ...node, selected: node.id === selectedNodeId })));
  }, [selectedNodeId, setNodes]);

  const focusControls = [
    { mode: "auto" as const, label: "跟随选中" },
    { mode: "overview" as const, label: "全图" },
    {
      mode: "main" as const,
      label: "主流程",
      meta: getFocusControlMeta("main", steps, condition, nodeFeedback),
    },
    ...(condition ? [
      {
        mode: "condition" as const,
        label: "条件",
        meta: getFocusControlMeta("condition", steps, condition, nodeFeedback),
      },
      {
        mode: "yes" as const,
        label: "是分支",
        meta: getFocusControlMeta("yes", steps, condition, nodeFeedback),
      },
      {
        mode: "no" as const,
        label: "否分支",
        meta: getFocusControlMeta("no", steps, condition, nodeFeedback),
      },
    ] : []),
  ];

  const handleCanvasKeyDown = useCallback((event: React.KeyboardEvent) => {
    const el = document.activeElement;
    if (el) {
      const tag = el.tagName.toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select" || tag === "button" || (el as HTMLElement).isContentEditable) return;
      // Don't hijack keys when focus is inside the edit overlay, a dropdown, or a dialog
      if ((el as HTMLElement).closest?.("[data-testid='workflow-node-edit-panel']")) return;
      if ((el as HTMLElement).closest?.("[role='menu']") || (el as HTMLElement).closest?.("[role='dialog']") || (el as HTMLElement).closest?.("[role='listbox']")) return;
    }
    if (event.key === "Delete" || event.key === "Backspace") {
      event.preventDefault();
      onDeleteSelectedNode?.();
    } else if (event.key === "Escape") {
      event.preventDefault();
      onDeselectAll?.();
    } else if (event.key === "Tab") {
      event.preventDefault();
      onCycleSelectedNode?.(event.shiftKey ? -1 : 1);
    } else if ((event.metaKey || event.ctrlKey) && event.key === "d") {
      event.preventDefault();
      onDuplicateSelectedNode?.();
    }
  }, [onCycleSelectedNode, onDeleteSelectedNode, onDeselectAll, onDuplicateSelectedNode]);

  return (
    <div className="flex h-full flex-col gap-3" tabIndex={0} onKeyDown={handleCanvasKeyDown}>
      <div className="shrink-0 flex flex-wrap items-center gap-1.5 rounded-lg border border-border-faint bg-secondary/55 px-3 py-2">
        <Badge variant="success" className="h-5 rounded-md px-2 text-[10px]">开始</Badge>
        <Badge variant="secondary" className="h-5 rounded-md px-2 text-[10px]">子技能</Badge>
        <Badge variant="info" className="h-5 rounded-md px-2 text-[10px]">条件</Badge>
        <Badge variant="warning" className="h-5 rounded-md px-2 text-[10px]">结束</Badge>
        {focusState.label ? <Badge variant="info">{focusState.label}</Badge> : null}
        {runtimeOverlay ? (
          <>
            <Badge variant={getRuntimeVariant(runtimeOverlay.status)}>
              运行回看
            </Badge>
            <Badge variant="outline">{runtimeOverlay.label}</Badge>
          </>
        ) : null}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2 text-xs text-muted-foreground">
          {draggedCatalogSkill ? <span>正在拖拽：{draggedCatalogSkill.skillName}</span> : null}
          <span>选中节点后，右侧会同步显示快捷编辑。</span>
          {runtimeOverlay && onClearRuntimeOverlay ? (
            <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={onClearRuntimeOverlay}>
              <X className="h-3.5 w-3.5" />
              清除运行回看
            </Button>
          ) : null}
          <Button type="button" variant="outline" size="sm" className="h-7 px-2 text-xs" onClick={resetCanvasLayout}>
            <RotateCcw className="h-3.5 w-3.5" />
            重置布局
          </Button>
        </div>
      </div>
      <div className="shrink-0 flex flex-wrap items-center gap-2 rounded-lg border border-border-faint bg-secondary/40 px-3 py-2">
        <span className="text-xs font-medium text-muted-foreground">路径聚焦</span>
        {focusControls.map((control) => (
          <Button
            key={control.mode}
            type="button"
            variant={focusMode === control.mode ? "secondary" : "ghost"}
            size="sm"
            className="h-7 gap-1.5 px-2 text-xs"
            onClick={() => setFocusMode(control.mode)}
          >
            <span>{control.label}</span>
            {formatFocusControlMeta(control.meta) ? (
              <span className="text-[11px] text-muted-foreground">
                {formatFocusControlMeta(control.meta)}
              </span>
            ) : null}
          </Button>
        ))}
        <span className="ml-auto text-xs text-muted-foreground">
          手动聚焦会保留当前选中节点，只改变画布强调范围。
        </span>
      </div>
      {focusPathLanes.length > 0 ? (
        <div className="space-y-1.5 rounded-lg border border-border-faint bg-background/90 px-3 py-2.5">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-muted-foreground">当前焦点路径</span>
            <span className="text-xs text-muted-foreground">点击任意节点可直接切换检查器目标</span>
          </div>
          {focusPathLanes.map((lane) => (
            <div key={lane.label} className="flex flex-wrap items-center gap-2">
              <Badge variant="outline" className="h-5 rounded-md px-2 text-[10px]">{lane.label}</Badge>
              {lane.nodes.map((node, index) => (
                <div key={`${lane.label}-${node.id}`} className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant={selectedNodeId === node.id ? "secondary" : "ghost"}
                    size="sm"
                    className={cn(
                      "h-7 rounded-full px-2.5 text-xs",
                      node.tone === "start" ? "text-success-fg" : "",
                      node.tone === "condition" ? "text-info-fg" : "",
                      node.tone === "end" ? "text-warning-fg" : "",
                    )}
                    onClick={() => onSelectNode?.(node.id)}
                  >
                    {node.label}
                  </Button>
                  {index < lane.nodes.length - 1 ? (
                    <span className="text-xs text-muted-foreground">→</span>
                  ) : null}
                </div>
              ))}
            </div>
          ))}
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-hidden rounded-[12px] border border-border-faint bg-[linear-gradient(180deg,rgba(255,255,255,0.98),rgba(248,250,252,0.98))]">
        <ReactFlow
          nodes={nodes}
          edges={edges}
          nodeTypes={nodeTypes}
          onInit={(instance) => {
            reactFlowRef.current = instance;
          }}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onNodeClick={(_, node) => {
            if (node.type === "action") {
              return;
            }
            onSelectNode?.(node.id);
          }}
          onEdgeClick={(_, edge) => {
            const nextFocusMode = getFocusModeForEdge(edge.id, steps, condition);
            if (nextFocusMode) {
              setFocusMode(nextFocusMode);
            }
          }}
          onPaneClick={() => onSelectNode?.(null)}
          onNodeContextMenu={(event, node) => {
            event.preventDefault();
            if (node.type !== "action") {
              onSelectNode?.(node.id);
              onContextMenu?.(event, node.id);
            }
          }}
          onPaneContextMenu={(event) => {
            event.preventDefault();
            onContextMenu?.(event as unknown as React.MouseEvent, null);
          }}
          fitView
          fitViewOptions={FIT_VIEW_OPTIONS}
          proOptions={{ hideAttribution: true }}
          nodesConnectable={false}
          elementsSelectable
          minZoom={0.35}
          maxZoom={1.4}
        >
          <MiniMap
            pannable
            zoomable
            className="!rounded-lg !border !border-border-faint !bg-background/95 !shadow-sm"
            nodeColor={(node) => {
              if (node.type === "start") return "var(--success)";
              if (node.type === "condition") return "var(--info)";
              if (node.type === "end") return "var(--warning)";
              return "var(--foreground)";
            }}
          />
          <Controls className="!rounded-lg !border !border-border-faint !bg-background/95 !shadow-sm" showInteractive={false} />
          <Background gap={20} size={1} color="rgba(148,163,184,0.14)" />
        </ReactFlow>
      </div>
    </div>
  );
}
