"use client";

import { memo, useEffect, useMemo, useRef, useState } from "react";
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
import { Boxes, CircleCheckBig, CircleSlash, GitBranch, Play, RotateCcw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  type WorkflowConditionDraft,
  type WorkflowStepDraft,
} from "./workflow-definition";

type WorkflowCanvasProps = {
  steps: WorkflowStepDraft[];
  condition: WorkflowConditionDraft | null;
  nodeFeedback?: Record<string, { issueCount: number; warningCount: number }>;
  selectedNodeId?: string | null;
  onSelectNode?: (nodeId: string | null) => void;
  onAddMainStep?: () => void;
  onInsertMainStepAfter?: (stepIndex: number) => void;
  onAddCondition?: () => void;
  onAddBranchStep?: (branch: "yes" | "no") => void;
  onInsertBranchStepAfter?: (branch: "yes" | "no", stepIndex: number) => void;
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
};

type CanvasAction = {
  id: string;
  label: string;
  onClick?: () => void;
  tone?: "default" | "danger";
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
};

type ActionCanvasNodeData = {
  kind: "action";
  label: string;
  subtitle?: string;
  actions: CanvasAction[];
  emphasis?: "default" | "muted";
};

type CanvasNodeData = DisplayCanvasNodeData | ActionCanvasNodeData;

type WorkflowCanvasNode = Node<CanvasNodeData>;

type PositionedGraph = {
  nodes: WorkflowCanvasNode[];
  edges: Array<Edge>;
};

type CanvasFocusState = {
  activeEdgeIds: Set<string>;
  dimmedNodeIds: Set<string>;
  dimmedActionIds: Set<string>;
  dimNonActiveEdges: boolean;
  label: string | null;
};

type CanvasFocusMode = "auto" | "overview" | "main" | "condition" | "yes" | "no";

type FocusControlMeta = {
  stepCount?: number;
  issueCount: number;
  warningCount: number;
};

type FocusPathNode = {
  id: string;
  label: string;
  tone: "start" | "skill" | "condition" | "end";
};

type FocusPathLane = {
  label: string;
  nodes: FocusPathNode[];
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

function getPositionedGraph(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  nodeFeedback: Record<string, { issueCount: number; warningCount: number }>,
  callbacks: {
    onAddMainStep?: () => void;
    onInsertMainStepAfter?: (stepIndex: number) => void;
    onAddCondition?: () => void;
    onAddBranchStep?: (branch: "yes" | "no") => void;
    onInsertBranchStepAfter?: (branch: "yes" | "no", stepIndex: number) => void;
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
  },
): PositionedGraph {
  const nodes: WorkflowCanvasNode[] = [];
  const edges: Array<Edge> = [];

  const startX = 40;
  nodes.push(createNode(START_NODE_ID, { x: startX, y: CANVAS_MAIN_Y }, {
    kind: "display",
    label: "Start",
    subtitle: "工作流输入",
    tone: "start",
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
    }));
    edges.push(createEdge(START_NODE_ID, "action_main_terminal"));
    currentX += CANVAS_X_GAP;
  }
  for (const [index, step] of steps.entries()) {
    const feedback = nodeFeedback[step.nodeId];
    nodes.push(createNode(step.nodeId, { x: currentX, y: CANVAS_MAIN_Y }, {
      kind: "display",
      label: step.skillName || `主流程 Step ${index + 1}`,
      subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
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
            label: "送到 YES",
            onClick: () => callbacks.onMoveMainStepToBranch?.("yes", index),
          },
          {
            id: `move-main-no-${index}`,
            label: "送到 NO",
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
      }));
      edges.push(createEdge(steps[steps.length - 1]!.nodeId, terminalActionId));
      currentX += CANVAS_X_GAP;
    }
    nodes.push(createNode(END_NODE_ID, { x: currentX, y: CANVAS_MAIN_Y }, {
      kind: "display",
      label: "End",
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
        label: "YES 加一步",
        onClick: () => callbacks.onAddBranchStep?.("yes"),
      },
      {
        id: "condition-add-no",
        label: "NO 加一步",
        onClick: () => callbacks.onAddBranchStep?.("no"),
      },
      {
        id: "condition-copy-yes-to-no",
        label: "YES 复制到 NO",
        onClick: () => callbacks.onCopyBranchToOther?.("yes"),
      },
      {
        id: "condition-copy-no-to-yes",
        label: "NO 复制到 YES",
        onClick: () => callbacks.onCopyBranchToOther?.("no"),
      },
      {
        id: "condition-clear-yes",
        label: "清空 YES",
        tone: "danger",
        onClick: () => callbacks.onClearBranch?.("yes"),
      },
      {
        id: "condition-clear-no",
        label: "清空 NO",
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
    label: "End",
    subtitle: "分支汇总结束",
    tone: "end",
  }));

  let yesPrev = condition.nodeId;
  let yesX = currentX + CANVAS_X_GAP;
  if (condition.yesSteps.length === 0) {
    const actionId = "action_yes_terminal";
    nodes.push(createActionNode(actionId, { x: yesX, y: CANVAS_BRANCH_YES }, {
      kind: "action",
      label: "YES 分支还没有步骤",
      actions: [
        {
          id: "append-yes-step",
          label: "YES 加一步",
          onClick: () => callbacks.onAddBranchStep?.("yes"),
        },
      ],
    }));
    edges.push(createEdge(condition.nodeId, actionId, "yes"));
    edges.push(createEdge(actionId, END_NODE_ID));
  } else {
    for (const [index, step] of condition.yesSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: yesX, y: CANVAS_BRANCH_YES }, {
        kind: "display",
        label: step.skillName || `YES ${index + 1}`,
        subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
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
            label: "送到 NO",
            onClick: () => callbacks.onMoveBranchStepToOtherBranch?.("yes", index),
          },
          {
            id: `remove-yes-${index}`,
            label: "删除",
            tone: "danger",
            onClick: () => callbacks.onRemoveBranchStep?.("yes", index),
          },
        ],
      }));
      if (index === 0) {
        edges.push(createEdge(yesPrev, step.nodeId, "yes"));
      } else {
        const actionId = `action_yes_after_${condition.yesSteps[index - 1]!.nodeId}`;
        nodes.push(createActionNode(actionId, { x: yesX - CANVAS_X_GAP / 2, y: CANVAS_BRANCH_YES }, {
          kind: "action",
          label: "在 YES 分支这里插入步骤",
          actions: [
            {
              id: `insert-yes-${index - 1}`,
              label: "插入步骤",
              onClick: () => callbacks.onInsertBranchStepAfter?.("yes", index - 1),
            },
          ],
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
      label: "继续扩展 YES 分支",
      actions: [
        {
          id: "append-yes-step",
          label: "YES 加一步",
          onClick: () => callbacks.onAddBranchStep?.("yes"),
        },
      ],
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
      label: "NO 分支还没有步骤",
      actions: [
        {
          id: "append-no-step",
          label: "NO 加一步",
          onClick: () => callbacks.onAddBranchStep?.("no"),
        },
      ],
    }));
    edges.push(createEdge(condition.nodeId, actionId, "no"));
    edges.push(createEdge(actionId, END_NODE_ID));
  } else {
    for (const [index, step] of condition.noSteps.entries()) {
      const feedback = nodeFeedback[step.nodeId];
      nodes.push(createNode(step.nodeId, { x: noX, y: CANVAS_BRANCH_NO }, {
        kind: "display",
        label: step.skillName || `NO ${index + 1}`,
        subtitle: step.inputMode === "template" ? "模板输入" : "prev_output",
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
            label: "送到 YES",
            onClick: () => callbacks.onMoveBranchStepToOtherBranch?.("no", index),
          },
          {
            id: `remove-no-${index}`,
            label: "删除",
            tone: "danger",
            onClick: () => callbacks.onRemoveBranchStep?.("no", index),
          },
        ],
      }));
      if (index === 0) {
        edges.push(createEdge(noPrev, step.nodeId, "no"));
      } else {
        const actionId = `action_no_after_${condition.noSteps[index - 1]!.nodeId}`;
        nodes.push(createActionNode(actionId, { x: noX - CANVAS_X_GAP / 2, y: CANVAS_BRANCH_NO }, {
          kind: "action",
          label: "在 NO 分支这里插入步骤",
          actions: [
            {
              id: `insert-no-${index - 1}`,
              label: "插入步骤",
              onClick: () => callbacks.onInsertBranchStepAfter?.("no", index - 1),
            },
          ],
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
      label: "继续扩展 NO 分支",
      actions: [
        {
          id: "append-no-step",
          label: "NO 加一步",
          onClick: () => callbacks.onAddBranchStep?.("no"),
        },
      ],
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

function collectMainPathEdgeIds(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): string[] {
  const edgeIds: string[] = [];

  if (steps.length === 0 && !condition) {
    edgeIds.push(
      createEdge(START_NODE_ID, "action_main_terminal").id,
      createEdge("action_main_terminal", END_NODE_ID).id,
    );
    return edgeIds;
  }

  if (steps.length === 0 && condition) {
    edgeIds.push(createEdge(START_NODE_ID, condition.nodeId).id);
    return edgeIds;
  }

  edgeIds.push(createEdge(START_NODE_ID, steps[0]!.nodeId).id);
  for (let index = 1; index < steps.length; index += 1) {
    const previous = steps[index - 1]!;
    const current = steps[index]!;
    const actionId = `action_main_after_${previous.nodeId}`;
    edgeIds.push(
      createEdge(previous.nodeId, actionId).id,
      createEdge(actionId, current.nodeId).id,
    );
  }

  if (!condition) {
    edgeIds.push(
      createEdge(steps[steps.length - 1]!.nodeId, "action_main_terminal").id,
      createEdge("action_main_terminal", END_NODE_ID).id,
    );
    return edgeIds;
  }

  edgeIds.push(
    createEdge(steps[steps.length - 1]!.nodeId, "action_main_before_condition").id,
    createEdge("action_main_before_condition", condition.nodeId).id,
  );
  return edgeIds;
}

function collectBranchEdgeIds(
  branch: "yes" | "no",
  condition: WorkflowConditionDraft,
): string[] {
  const steps = branch === "yes" ? condition.yesSteps : condition.noSteps;
  const edgeIds: string[] = [];
  const handle = branch;
  const terminalActionId = branch === "yes" ? "action_yes_terminal" : "action_no_terminal";

  if (steps.length === 0) {
    edgeIds.push(
      createEdge(condition.nodeId, terminalActionId, handle).id,
      createEdge(terminalActionId, END_NODE_ID).id,
    );
    return edgeIds;
  }

  edgeIds.push(createEdge(condition.nodeId, steps[0]!.nodeId, handle).id);
  for (let index = 1; index < steps.length; index += 1) {
    const previous = steps[index - 1]!;
    const current = steps[index]!;
    const actionId = `action_${branch}_after_${previous.nodeId}`;
    edgeIds.push(
      createEdge(previous.nodeId, actionId).id,
      createEdge(actionId, current.nodeId).id,
    );
  }

  edgeIds.push(
    createEdge(steps[steps.length - 1]!.nodeId, terminalActionId).id,
    createEdge(terminalActionId, END_NODE_ID).id,
  );
  return edgeIds;
}

function collectBranchActionIds(
  branch: "yes" | "no",
  condition: WorkflowConditionDraft,
): string[] {
  const steps = branch === "yes" ? condition.yesSteps : condition.noSteps;
  const actionIds = [`action_${branch}_terminal`];

  for (let index = 1; index < steps.length; index += 1) {
    actionIds.push(`action_${branch}_after_${steps[index - 1]!.nodeId}`);
  }

  return actionIds;
}

function getEmptyCanvasFocusState(): CanvasFocusState {
  return {
    activeEdgeIds: new Set(),
    dimmedNodeIds: new Set(),
    dimmedActionIds: new Set(),
    dimNonActiveEdges: false,
    label: null,
  };
}

function getMainCanvasFocusState(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): CanvasFocusState {
  return {
    activeEdgeIds: new Set(collectMainPathEdgeIds(steps, condition)),
    dimmedNodeIds: new Set([...(condition?.yesSteps.map((step) => step.nodeId) ?? []), ...(condition?.noSteps.map((step) => step.nodeId) ?? [])]),
    dimmedActionIds: condition
      ? new Set([
        ...collectBranchActionIds("yes", condition),
        ...collectBranchActionIds("no", condition),
      ])
      : new Set(),
    dimNonActiveEdges: Boolean(condition),
    label: "聚焦主流程",
  };
}

function getConditionCanvasFocusState(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): CanvasFocusState {
  if (!condition) {
    return getEmptyCanvasFocusState();
  }

  return {
    activeEdgeIds: new Set([
      ...collectMainPathEdgeIds(steps, condition),
      ...collectBranchEdgeIds("yes", condition),
      ...collectBranchEdgeIds("no", condition),
    ]),
    dimmedNodeIds: new Set(),
    dimmedActionIds: new Set(),
    dimNonActiveEdges: false,
    label: "聚焦条件分支",
  };
}

function getBranchCanvasFocusState(
  branch: "yes" | "no",
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): CanvasFocusState {
  if (!condition) {
    return getEmptyCanvasFocusState();
  }

  const oppositeBranch = branch === "yes" ? "no" : "yes";
  const dimmedSteps = oppositeBranch === "yes" ? condition.yesSteps : condition.noSteps;
  return {
    activeEdgeIds: new Set([
      ...collectMainPathEdgeIds(steps, condition),
      ...collectBranchEdgeIds(branch, condition),
    ]),
    dimmedNodeIds: new Set(dimmedSteps.map((step) => step.nodeId)),
    dimmedActionIds: new Set(collectBranchActionIds(oppositeBranch, condition)),
    dimNonActiveEdges: true,
    label: branch === "yes" ? "聚焦 YES 分支" : "聚焦 NO 分支",
  };
}

function summarizeNodeFeedback(
  nodeIds: string[],
  nodeFeedback: Record<string, { issueCount: number; warningCount: number }>,
): FocusControlMeta {
  return nodeIds.reduce<FocusControlMeta>((summary, nodeId) => {
    const feedback = nodeFeedback[nodeId];
    if (!feedback) {
      return summary;
    }
    return {
      ...summary,
      issueCount: summary.issueCount + feedback.issueCount,
      warningCount: summary.warningCount + feedback.warningCount,
    };
  }, {
    issueCount: 0,
    warningCount: 0,
  });
}

function getFocusControlMeta(
  focusMode: Exclude<CanvasFocusMode, "auto" | "overview">,
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  nodeFeedback: Record<string, { issueCount: number; warningCount: number }>,
): FocusControlMeta {
  if (focusMode === "main") {
    const summary = summarizeNodeFeedback(steps.map((step) => step.nodeId), nodeFeedback);
    return {
      ...summary,
      stepCount: steps.length,
    };
  }

  if (focusMode === "condition") {
    return summarizeNodeFeedback(condition ? [condition.nodeId] : [], nodeFeedback);
  }

  const branchSteps = focusMode === "yes" ? condition?.yesSteps ?? [] : condition?.noSteps ?? [];
  const summary = summarizeNodeFeedback(branchSteps.map((step) => step.nodeId), nodeFeedback);
  return {
    ...summary,
    stepCount: branchSteps.length,
  };
}

function formatFocusControlMeta(meta?: FocusControlMeta): string | null {
  if (!meta) {
    return null;
  }

  const parts: string[] = [];
  if (typeof meta.stepCount === "number") {
    parts.push(meta.stepCount > 0 ? `${meta.stepCount} 步` : "空");
  }
  if (meta.issueCount > 0) {
    parts.push(`${meta.issueCount} 待补齐`);
  } else if (meta.warningCount > 0) {
    parts.push(`${meta.warningCount} 提醒`);
  }

  return parts.length > 0 ? parts.join(" · ") : null;
}

function getStepPathNode(
  step: WorkflowStepDraft,
  fallbackLabel: string,
): FocusPathNode {
  return {
    id: step.nodeId,
    label: step.skillName || fallbackLabel,
    tone: "skill",
  };
}

function getMainFocusPathNodes(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): FocusPathNode[] {
  return [
    { id: START_NODE_ID, label: "Start", tone: "start" },
    ...steps.map((step, index) => getStepPathNode(step, `主流程 ${index + 1}`)),
    condition
      ? { id: condition.nodeId, label: "条件", tone: "condition" as const }
      : { id: END_NODE_ID, label: "End", tone: "end" as const },
  ];
}

function getBranchFocusPathNodes(
  branch: "yes" | "no",
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): FocusPathNode[] {
  if (!condition) {
    return [];
  }

  const branchSteps = branch === "yes" ? condition.yesSteps : condition.noSteps;
  return [
    ...getMainFocusPathNodes(steps, condition),
    ...branchSteps.map((step, index) => getStepPathNode(step, `${branch.toUpperCase()} ${index + 1}`)),
    { id: END_NODE_ID, label: "End", tone: "end" },
  ];
}

function getFocusPathLanes(
  selectedNodeId: string | null | undefined,
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  focusMode: CanvasFocusMode,
): FocusPathLane[] {
  if (focusMode === "overview") {
    return [];
  }

  if (focusMode === "main") {
    return [{ label: "主流程", nodes: getMainFocusPathNodes(steps, condition) }];
  }

  if (focusMode === "condition") {
    if (!condition) {
      return [];
    }
    return [
      { label: "YES 路径", nodes: getBranchFocusPathNodes("yes", steps, condition) },
      { label: "NO 路径", nodes: getBranchFocusPathNodes("no", steps, condition) },
    ];
  }

  if (focusMode === "yes") {
    return [{ label: "YES 路径", nodes: getBranchFocusPathNodes("yes", steps, condition) }];
  }

  if (focusMode === "no") {
    return [{ label: "NO 路径", nodes: getBranchFocusPathNodes("no", steps, condition) }];
  }

  if (!selectedNodeId || selectedNodeId === START_NODE_ID || selectedNodeId === END_NODE_ID) {
    return [];
  }

  if (steps.some((step) => step.nodeId === selectedNodeId)) {
    return [{ label: "主流程", nodes: getMainFocusPathNodes(steps, condition) }];
  }

  if (condition?.nodeId === selectedNodeId) {
    return [
      { label: "YES 路径", nodes: getBranchFocusPathNodes("yes", steps, condition) },
      { label: "NO 路径", nodes: getBranchFocusPathNodes("no", steps, condition) },
    ];
  }

  if (condition?.yesSteps.some((step) => step.nodeId === selectedNodeId)) {
    return [{ label: "YES 路径", nodes: getBranchFocusPathNodes("yes", steps, condition) }];
  }

  if (condition?.noSteps.some((step) => step.nodeId === selectedNodeId)) {
    return [{ label: "NO 路径", nodes: getBranchFocusPathNodes("no", steps, condition) }];
  }

  return [];
}

function getCanvasFocusState(
  selectedNodeId: string | null | undefined,
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  focusMode: CanvasFocusMode,
): CanvasFocusState {
  if (focusMode === "overview") {
    return getEmptyCanvasFocusState();
  }

  if (focusMode === "main") {
    return getMainCanvasFocusState(steps, condition);
  }

  if (focusMode === "condition") {
    return getConditionCanvasFocusState(steps, condition);
  }

  if (focusMode === "yes") {
    return getBranchCanvasFocusState("yes", steps, condition);
  }

  if (focusMode === "no") {
    return getBranchCanvasFocusState("no", steps, condition);
  }

  if (!selectedNodeId || selectedNodeId === START_NODE_ID || selectedNodeId === END_NODE_ID) {
    return getEmptyCanvasFocusState();
  }

  const yesNodeIds = new Set(condition?.yesSteps.map((step) => step.nodeId) ?? []);
  const noNodeIds = new Set(condition?.noSteps.map((step) => step.nodeId) ?? []);
  const mainNodeIds = new Set(steps.map((step) => step.nodeId));

  if (mainNodeIds.has(selectedNodeId)) {
    return getMainCanvasFocusState(steps, condition);
  }

  if (condition?.nodeId === selectedNodeId) {
    return getConditionCanvasFocusState(steps, condition);
  }

  if (yesNodeIds.has(selectedNodeId)) {
    return getBranchCanvasFocusState("yes", steps, condition);
  }

  if (noNodeIds.has(selectedNodeId)) {
    return getBranchCanvasFocusState("no", steps, condition);
  }

  return getEmptyCanvasFocusState();
}

function getFocusModeForEdge(
  edgeId: string,
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): CanvasFocusMode | null {
  if (condition) {
    if (collectBranchEdgeIds("yes", condition).includes(edgeId)) {
      return "yes";
    }
    if (collectBranchEdgeIds("no", condition).includes(edgeId)) {
      return "no";
    }
    if (collectMainPathEdgeIds(steps, condition).includes(edgeId)) {
      return "main";
    }
    return "condition";
  }

  if (collectMainPathEdgeIds(steps, null).includes(edgeId)) {
    return "main";
  }

  return null;
}

const toneClasses: Record<DisplayCanvasNodeData["tone"], string> = {
  start: "border-success-border bg-success-bg text-success-fg",
  skill: "border-border/80 bg-background text-foreground",
  condition: "border-info-border bg-info-bg text-info-fg",
  end: "border-warning-border bg-warning-bg text-warning-fg",
};

const FlowNodeCard = memo(function FlowNodeCard({
  data,
  selected,
}: NodeProps<WorkflowCanvasNode>) {
  if (data.kind !== "display") {
    return null;
  }
  return (
    <div
      className={cn(
        "min-w-[170px] rounded-2xl border px-4 py-3 shadow-sm transition-all",
        toneClasses[data.tone],
        data.emphasis === "muted" ? "opacity-40 saturate-50" : "",
        selected ? "ring-2 ring-info/40 shadow-md" : "ring-0",
      )}
    >
      {data.tone === "start" ? <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-0 !bg-success" /> : null}
      {data.tone === "end" ? <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-warning" /> : null}
      {data.tone === "skill" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-muted-foreground" />
          <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-0 !bg-primary" />
        </>
      ) : null}
      {data.tone === "condition" ? (
        <>
          <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-info" />
          <Handle
            id="yes"
            type="source"
            position={Position.Right}
            style={{ top: "38%" }}
            className="!h-3 !w-3 !border-0 !bg-success"
          />
          <Handle
            id="no"
            type="source"
            position={Position.Right}
            style={{ top: "68%" }}
            className="!h-3 !w-3 !border-0 !bg-warning"
          />
        </>
      ) : null}

      <div className="flex items-start gap-2">
        <div className="mt-0.5 shrink-0">
          {data.tone === "start" ? <Play className="h-4 w-4" /> : null}
          {data.tone === "skill" ? <Boxes className="h-4 w-4 text-muted-foreground" /> : null}
          {data.tone === "condition" ? <GitBranch className="h-4 w-4" /> : null}
          {data.tone === "end" ? <CircleSlash className="h-4 w-4" /> : null}
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold">{data.label}</div>
          {data.subtitle ? (
            <div className="mt-1 text-xs leading-5 text-muted-foreground">{data.subtitle}</div>
          ) : null}
        </div>
      </div>

      {data.issueCount || data.warningCount ? (
        <div className="mt-3 flex flex-wrap gap-1">
          {data.issueCount ? (
            <span className="rounded-full border border-danger-border bg-danger-bg px-2 py-0.5 text-[11px] font-medium text-danger-fg">
              待补齐 {data.issueCount}
            </span>
          ) : null}
          {data.warningCount ? (
            <span className="rounded-full border border-warning-border bg-warning-bg px-2 py-0.5 text-[11px] font-medium text-warning-fg">
              提醒 {data.warningCount}
            </span>
          ) : null}
        </div>
      ) : null}

      {data.tone === "end" ? (
        <div className="mt-3 flex items-center gap-1 text-[11px] text-warning-fg">
          <CircleCheckBig className="h-3.5 w-3.5" />
          结束节点
        </div>
      ) : null}

      {selected && data.actions?.length ? (
        <div className="mt-3 flex flex-wrap gap-2 border-t border-border/60 pt-3">
          {data.actions.map((action) => (
            <Button
              key={action.id}
              type="button"
              variant={action.tone === "danger" ? "ghost" : "outline"}
              size="sm"
              className={action.tone === "danger" ? "text-danger-fg hover:text-danger-fg" : ""}
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                action.onClick?.();
              }}
            >
              {action.label}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  );
});

const FlowActionNode = memo(function FlowActionNode({
  data,
}: NodeProps<WorkflowCanvasNode>) {
  if (data.kind !== "action") {
    return null;
  }

  return (
    <div className={cn(
      "min-w-[150px] rounded-2xl border border-dashed border-border/80 bg-background/95 px-3 py-3 shadow-sm transition-all",
      data.emphasis === "muted" ? "opacity-35 saturate-50" : "",
    )}>
      <Handle type="target" position={Position.Left} className="!h-3 !w-3 !border-0 !bg-muted-foreground" />
      <Handle type="source" position={Position.Right} className="!h-3 !w-3 !border-0 !bg-muted-foreground" />
      <div className="space-y-3">
        <div className="space-y-1">
          <div className="text-xs font-semibold text-foreground">{data.label}</div>
          {data.subtitle ? <div className="text-[11px] leading-5 text-muted-foreground">{data.subtitle}</div> : null}
        </div>
        <div className="flex flex-wrap gap-2">
          {data.actions.map((action) => (
            <Button
              key={action.id}
              type="button"
              variant="outline"
              size="sm"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                action.onClick?.();
              }}
            >
              {action.label}
            </Button>
          ))}
        </div>
      </div>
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
    }),
    [
      condition,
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
          stroke: isActive ? "hsl(var(--info))" : "rgba(82, 82, 91, 0.55)",
          strokeWidth: isActive ? 2.5 : 1.5,
          opacity: isDimmed ? 0.22 : 1,
        },
        labelStyle: {
          fill: isActive ? "hsl(var(--info-fg))" : "rgba(82, 82, 91, 0.78)",
          fontWeight: isActive ? 700 : 500,
        },
      };
    }),
  }), [focusState.activeEdgeIds, focusState.dimNonActiveEdges, focusState.dimmedActionIds, focusState.dimmedNodeIds, graph.edges, graph.nodes]);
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
  const [nodes, setNodes, onNodesChange] = useNodesState<WorkflowCanvasNode>(focusedGraph.nodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(focusedGraph.edges);
  const reactFlowRef = useRef<ReactFlowInstance<WorkflowCanvasNode, Edge> | null>(null);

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
    setNodes((current) => mergeNodePositions(current, focusedGraph.nodes));
    setEdges(focusedGraph.edges);
  }, [focusedGraph.edges, focusedGraph.nodes, setEdges, setNodes]);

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
        label: "YES",
        meta: getFocusControlMeta("yes", steps, condition, nodeFeedback),
      },
      {
        mode: "no" as const,
        label: "NO",
        meta: getFocusControlMeta("no", steps, condition, nodeFeedback),
      },
    ] : []),
  ];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <Badge variant="outline">Start / End</Badge>
        <Badge variant="secondary">Skill</Badge>
        <Badge variant="info">Condition</Badge>
        {focusState.label ? <Badge variant="info">{focusState.label}</Badge> : null}
        <div className="ml-auto flex flex-wrap items-center justify-end gap-2 text-xs text-muted-foreground">
          <span>点击节点会同步选中，并在下面打开节点检查器。</span>
          <span>点击连线可直接聚焦对应路径。</span>
          <span>拖拽仅调整当前画布布局，不会写入 workflow 定义。</span>
          <Button type="button" variant="outline" size="sm" onClick={resetCanvasLayout}>
            <RotateCcw className="h-3.5 w-3.5" />
            重置布局
          </Button>
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border/70 bg-muted/20 px-3 py-2">
        <span className="text-xs font-medium text-muted-foreground">路径聚焦</span>
        {focusControls.map((control) => (
          <Button
            key={control.mode}
            type="button"
            variant={focusMode === control.mode ? "secondary" : "ghost"}
            size="sm"
            className="gap-2"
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
        <div className="space-y-2 rounded-2xl border border-border/70 bg-background/80 px-3 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-medium text-muted-foreground">当前焦点路径</span>
            <span className="text-xs text-muted-foreground">点击任意节点可直接切换检查器目标</span>
          </div>
          {focusPathLanes.map((lane) => (
            <div key={lane.label} className="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{lane.label}</Badge>
              {lane.nodes.map((node, index) => (
                <div key={`${lane.label}-${node.id}`} className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant={selectedNodeId === node.id ? "secondary" : "ghost"}
                    size="sm"
                    className={cn(
                      "h-8 rounded-full px-3",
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
      <div className="h-[460px] overflow-hidden rounded-[24px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.08),transparent_30%),linear-gradient(180deg,rgba(255,255,255,0.92),rgba(245,245,245,0.88))]">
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
            className="!rounded-2xl !border !border-border/70 !bg-background/95"
            nodeColor={(node) => {
              if (node.type === "start") return "var(--success)";
              if (node.type === "condition") return "var(--info)";
              if (node.type === "end") return "var(--warning)";
              return "var(--foreground)";
            }}
          />
          <Controls className="!rounded-2xl !border !border-border/70 !bg-background/95 !shadow-sm" showInteractive={false} />
          <Background gap={18} size={1} color="rgba(38,38,38,0.08)" />
        </ReactFlow>
      </div>
    </div>
  );
}
