export type WorkflowCatalogScope = "system" | "user";

export type WorkflowDefinition = {
  format: "workflow_v1";
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  frozen_versions: Record<string, unknown> | null;
};

export type WorkflowNode = {
  id: string;
  type: "start" | "end" | "skill";
  data?: Record<string, unknown>;
};

export type WorkflowEdge = {
  id?: string;
  source: string;
  target: string;
};

export type WorkflowStepDraft = {
  nodeId: string;
  skillId: string;
  skillName: string;
  inputMode: "prev_output" | "template";
  inputTemplate: string;
};

export type ParsedLinearWorkflow = {
  steps: WorkflowStepDraft[];
  supported: boolean;
  reason?: string;
};

const WORKFLOW_FORMAT = "workflow_v1";
const START_NODE_ID = "start_1";
const END_NODE_ID = "end_1";

function createEdge(source: string, target: string): WorkflowEdge {
  return {
    id: `${source}__${target}`,
    source,
    target,
  };
}

function createSkillNode(step: WorkflowStepDraft): WorkflowNode {
  const data: Record<string, unknown> = {
    skill_id: step.skillId,
    skill_name: step.skillName,
    input_mode: step.inputMode,
  };

  if (step.inputMode === "template" && step.inputTemplate.trim()) {
    data.input_template = step.inputTemplate;
  }

  return {
    id: step.nodeId,
    type: "skill",
    data,
  };
}

export function createEmptyWorkflowDefinition(): WorkflowDefinition {
  return buildLinearWorkflowDefinition([]);
}

export function buildLinearWorkflowDefinition(steps: WorkflowStepDraft[]): WorkflowDefinition {
  const nodes: WorkflowNode[] = [
    { id: START_NODE_ID, type: "start" },
    ...steps.map(createSkillNode),
    { id: END_NODE_ID, type: "end" },
  ];

  const edges: WorkflowEdge[] = [];
  let previous = START_NODE_ID;
  for (const step of steps) {
    edges.push(createEdge(previous, step.nodeId));
    previous = step.nodeId;
  }
  edges.push(createEdge(previous, END_NODE_ID));

  return {
    format: WORKFLOW_FORMAT,
    nodes,
    edges,
    frozen_versions: null,
  };
}

export function canonicalizeLinearWorkflowDefinition(raw: unknown): WorkflowDefinition | null {
  const parsed = parseLinearWorkflowDefinition(raw);
  if (!parsed.supported) {
    return null;
  }
  return buildLinearWorkflowDefinition(parsed.steps);
}

export function createWorkflowStep(
  seed: Partial<WorkflowStepDraft> = {},
  existingSteps: WorkflowStepDraft[] = [],
): WorkflowStepDraft {
  const usedIds = new Set(existingSteps.map((step) => step.nodeId));
  let nextIndex = existingSteps.length + 1;
  let nodeId = seed.nodeId?.trim() || "";
  if (!nodeId) {
    nodeId = `skill_${nextIndex}`;
    while (usedIds.has(nodeId)) {
      nextIndex += 1;
      nodeId = `skill_${nextIndex}`;
    }
  }

  return {
    nodeId,
    skillId: seed.skillId?.trim() || "",
    skillName: seed.skillName?.trim() || "",
    inputMode: seed.inputMode === "template" ? "template" : "prev_output",
    inputTemplate: seed.inputTemplate ?? "",
  };
}

export function parseLinearWorkflowDefinition(raw: unknown): ParsedLinearWorkflow {
  if (!raw || typeof raw !== "object") {
    return { steps: [], supported: false, reason: "workflow definition 为空" };
  }

  const workflow = raw as {
    format?: unknown;
    nodes?: unknown;
    edges?: unknown;
  };

  if (workflow.format !== WORKFLOW_FORMAT) {
    return { steps: [], supported: false, reason: "workflow format 不受支持" };
  }
  if (!Array.isArray(workflow.nodes) || !Array.isArray(workflow.edges)) {
    return { steps: [], supported: false, reason: "workflow 结构缺少 nodes 或 edges" };
  }

  const nodes = workflow.nodes.filter(
    (node): node is WorkflowNode =>
      !!node &&
      typeof node === "object" &&
      typeof (node as WorkflowNode).id === "string" &&
      typeof (node as WorkflowNode).type === "string",
  );
  const edges = workflow.edges.filter(
    (edge): edge is WorkflowEdge =>
      !!edge &&
      typeof edge === "object" &&
      typeof (edge as WorkflowEdge).source === "string" &&
      typeof (edge as WorkflowEdge).target === "string",
  );

  if (nodes.length !== workflow.nodes.length || edges.length !== workflow.edges.length) {
    return { steps: [], supported: false, reason: "workflow 包含无法识别的节点或边" };
  }

  const invalidNode = nodes.find((node) => !["start", "end", "skill"].includes(node.type));
  if (invalidNode) {
    return {
      steps: [],
      supported: false,
      reason: `当前编辑器 beta 仅支持线性 skill 节点，发现 ${invalidNode.type} 节点`,
    };
  }

  const startNodes = nodes.filter((node) => node.type === "start");
  const endNodes = nodes.filter((node) => node.type === "end");
  if (startNodes.length !== 1 || endNodes.length !== 1) {
    return { steps: [], supported: false, reason: "当前编辑器只支持单 start / 单 end 的线性 workflow" };
  }

  const nodeMap = new Map(nodes.map((node) => [node.id, node]));
  const outgoing = new Map<string, WorkflowEdge[]>();
  const incomingCount = new Map<string, number>();

  for (const node of nodes) {
    outgoing.set(node.id, []);
    incomingCount.set(node.id, 0);
  }

  for (const edge of edges) {
    if (!nodeMap.has(edge.source) || !nodeMap.has(edge.target)) {
      return { steps: [], supported: false, reason: "workflow 边引用了不存在的节点" };
    }
    outgoing.get(edge.source)?.push(edge);
    incomingCount.set(edge.target, (incomingCount.get(edge.target) ?? 0) + 1);
  }

  const startNode = startNodes[0];
  const endNode = endNodes[0];
  const startOutgoing = outgoing.get(startNode.id) ?? [];
  if (startOutgoing.length !== 1) {
    return { steps: [], supported: false, reason: "start 节点必须只有一条出边" };
  }

  const steps: WorkflowStepDraft[] = [];
  const visited = new Set<string>([startNode.id]);
  let current = startOutgoing[0].target;

  while (current !== endNode.id) {
    if (visited.has(current)) {
      return { steps: [], supported: false, reason: "workflow 存在循环，无法在线性编辑器中展示" };
    }
    visited.add(current);

    const node = nodeMap.get(current);
    if (!node || node.type !== "skill") {
      return { steps: [], supported: false, reason: "当前编辑器只支持 start -> skill* -> end 的线性结构" };
    }

    if ((incomingCount.get(current) ?? 0) !== 1) {
      return { steps: [], supported: false, reason: "线性 workflow 中每个 skill 节点只能有一个上游" };
    }

    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) {
      return { steps: [], supported: false, reason: "线性 workflow 中每个 skill 节点只能有一条出边" };
    }

    const data = node.data && typeof node.data === "object" ? node.data : {};
    steps.push(
      createWorkflowStep(
        {
          nodeId: node.id,
          skillId: typeof data.skill_id === "string" ? data.skill_id : "",
          skillName: typeof data.skill_name === "string" ? data.skill_name : "",
          inputMode: data.input_mode === "template" ? "template" : "prev_output",
          inputTemplate: typeof data.input_template === "string" ? data.input_template : "",
        },
        steps,
      ),
    );

    current = nextEdges[0].target;
  }

  if (visited.size + 1 !== nodes.length) {
    return { steps: [], supported: false, reason: "workflow 含有线性编辑器无法表示的额外节点" };
  }

  return { steps, supported: true };
}
