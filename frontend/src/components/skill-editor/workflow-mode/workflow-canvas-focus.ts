import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

export type CanvasFocusMode = "auto" | "overview" | "main" | "condition" | "yes" | "no";

export type CanvasFocusState = {
  activeEdgeIds: Set<string>;
  dimmedNodeIds: Set<string>;
  dimmedActionIds: Set<string>;
  dimNonActiveEdges: boolean;
  label: string | null;
};

export type FocusControlMeta = {
  stepCount?: number;
  issueCount: number;
  warningCount: number;
};

export type FocusPathNode = {
  id: string;
  label: string;
  tone: "start" | "skill" | "condition" | "end";
};

export type FocusPathLane = {
  label: string;
  nodes: FocusPathNode[];
};

export type NodeFeedbackSummary = Record<string, { issueCount: number; warningCount: number }>;

export const START_NODE_ID = "start_1";
export const END_NODE_ID = "end_1";

function createEdgeId(source: string, target: string, sourceHandle?: string): string {
  return sourceHandle ? `${source}__${sourceHandle}__${target}` : `${source}__${target}`;
}

export function collectMainPathEdgeIds(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
): string[] {
  const edgeIds: string[] = [];

  if (steps.length === 0 && !condition) {
    edgeIds.push(
      createEdgeId(START_NODE_ID, "action_main_terminal"),
      createEdgeId("action_main_terminal", END_NODE_ID),
    );
    return edgeIds;
  }

  if (steps.length === 0 && condition) {
    edgeIds.push(createEdgeId(START_NODE_ID, condition.nodeId));
    return edgeIds;
  }

  edgeIds.push(createEdgeId(START_NODE_ID, steps[0]!.nodeId));
  for (let index = 1; index < steps.length; index += 1) {
    const previous = steps[index - 1]!;
    const current = steps[index]!;
    const actionId = `action_main_after_${previous.nodeId}`;
    edgeIds.push(
      createEdgeId(previous.nodeId, actionId),
      createEdgeId(actionId, current.nodeId),
    );
  }

  if (!condition) {
    edgeIds.push(
      createEdgeId(steps[steps.length - 1]!.nodeId, "action_main_terminal"),
      createEdgeId("action_main_terminal", END_NODE_ID),
    );
    return edgeIds;
  }

  edgeIds.push(
    createEdgeId(steps[steps.length - 1]!.nodeId, "action_main_before_condition"),
    createEdgeId("action_main_before_condition", condition.nodeId),
  );
  return edgeIds;
}

export function collectBranchEdgeIds(
  branch: "yes" | "no",
  condition: WorkflowConditionDraft,
): string[] {
  const steps = branch === "yes" ? condition.yesSteps : condition.noSteps;
  const edgeIds: string[] = [];
  const handle = branch;
  const terminalActionId = branch === "yes" ? "action_yes_terminal" : "action_no_terminal";

  if (steps.length === 0) {
    edgeIds.push(
      createEdgeId(condition.nodeId, terminalActionId, handle),
      createEdgeId(terminalActionId, END_NODE_ID),
    );
    return edgeIds;
  }

  edgeIds.push(createEdgeId(condition.nodeId, steps[0]!.nodeId, handle));
  for (let index = 1; index < steps.length; index += 1) {
    const previous = steps[index - 1]!;
    const current = steps[index]!;
    const actionId = `action_${branch}_after_${previous.nodeId}`;
    edgeIds.push(
      createEdgeId(previous.nodeId, actionId),
      createEdgeId(actionId, current.nodeId),
    );
  }

  edgeIds.push(
    createEdgeId(steps[steps.length - 1]!.nodeId, terminalActionId),
    createEdgeId(terminalActionId, END_NODE_ID),
  );
  return edgeIds;
}

export function collectBranchActionIds(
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

export function summarizeNodeFeedback(
  nodeIds: string[],
  nodeFeedback: NodeFeedbackSummary,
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

export function getFocusControlMeta(
  focusMode: Exclude<CanvasFocusMode, "auto" | "overview">,
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null,
  nodeFeedback: NodeFeedbackSummary,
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

export function formatFocusControlMeta(meta?: FocusControlMeta): string | null {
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

export function getFocusPathLanes(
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

export function getCanvasFocusState(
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

export function getFocusModeForEdge(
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
