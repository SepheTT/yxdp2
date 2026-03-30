export type WorkflowCatalogScope = "system" | "user";

export type WorkflowDefinition = {
  format: "workflow_v1";
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  frozen_versions: Record<string, unknown> | null;
};

export type WorkflowNode = {
  id: string;
  type: "start" | "end" | "skill" | "condition";
  data?: Record<string, unknown>;
};

export type WorkflowEdge = {
  id?: string;
  source: string;
  target: string;
  sourceHandle?: string;
};

export type WorkflowStepDraft = {
  nodeId: string;
  skillId: string;
  skillName: string;
  outputKey: string;
  inputMode: "prev_output" | "template";
  inputTemplate: string;
};

export type WorkflowTemplateReference =
  | {
    kind: "prev_output";
    expression: "prev_output";
    token: string;
  }
  | {
    kind: "step";
    nodeId: string;
    field: "output" | "status" | "error";
    expression: string;
    token: string;
  }
  | {
    kind: "step_json";
    nodeId: string;
    path: string[];
    expression: string;
    token: string;
  }
  | {
    kind: "var";
    outputKey: string;
    expression: string;
    token: string;
  }
  | {
    kind: "var_json";
    outputKey: string;
    path: string[];
    expression: string;
    token: string;
  }
  | {
    kind: "invalid";
    expression: string;
    token: string;
    reason: string;
  };

export type WorkflowConditionDraft = {
  nodeId: string;
  conditionType: "is_success" | "contains" | "not_contains";
  conditionValue: string;
  yesSteps: WorkflowStepDraft[];
  noSteps: WorkflowStepDraft[];
};

export type ParsedLinearWorkflow = {
  steps: WorkflowStepDraft[];
  condition: WorkflowConditionDraft | null;
  supported: boolean;
  reason?: string;
};

const WORKFLOW_FORMAT = "workflow_v1";
const START_NODE_ID = "start_1";
const END_NODE_ID = "end_1";
const CONDITION_NODE_ID = "condition_1";
const WORKFLOW_OUTPUT_KEY_PATTERN = /^[A-Za-z][A-Za-z0-9_]{0,31}$/;
const WORKFLOW_TEMPLATE_REFERENCE_PATTERN = /\{\{\s*([^{}]+?)\s*\}\}/g;

function createEdge(source: string, target: string, sourceHandle?: string): WorkflowEdge {
  return {
    id: sourceHandle ? `${source}__${sourceHandle}__${target}` : `${source}__${target}`,
    source,
    target,
    ...(sourceHandle ? { sourceHandle } : {}),
  };
}

function createSkillNode(step: WorkflowStepDraft): WorkflowNode {
  const data: Record<string, unknown> = {
    skill_id: step.skillId,
    skill_name: step.skillName,
    input_mode: step.inputMode,
  };

  if (step.outputKey.trim()) {
    data.output_key = step.outputKey.trim();
  }

  if (step.inputMode === "template" && step.inputTemplate.trim()) {
    data.input_template = step.inputTemplate;
  }

  return {
    id: step.nodeId,
    type: "skill",
    data,
  };
}

function createConditionNode(condition: WorkflowConditionDraft): WorkflowNode {
  const data: Record<string, unknown> = {
    condition_type: condition.conditionType,
  };

  if (condition.conditionType !== "is_success" && condition.conditionValue.trim()) {
    data.condition_value = condition.conditionValue;
  }

  return {
    id: condition.nodeId,
    type: "condition",
    data,
  };
}

function stepFromNode(node: WorkflowNode, existingSteps: WorkflowStepDraft[]): WorkflowStepDraft {
  const data = node.data && typeof node.data === "object" ? node.data : {};
  return createWorkflowStep(
    {
      nodeId: node.id,
      skillId: typeof data.skill_id === "string" ? data.skill_id : "",
      skillName: typeof data.skill_name === "string" ? data.skill_name : "",
      outputKey: typeof data.output_key === "string" ? data.output_key : "",
      inputMode: data.input_mode === "template" ? "template" : "prev_output",
      inputTemplate: typeof data.input_template === "string" ? data.input_template : "",
    },
    existingSteps,
  );
}

export function flattenWorkflowSteps(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null = null,
): WorkflowStepDraft[] {
  if (!condition) {
    return [...steps];
  }
  return [
    ...steps,
    ...condition.yesSteps,
    ...condition.noSteps,
  ];
}

export function countWorkflowSkillSteps(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null = null,
): number {
  return flattenWorkflowSteps(steps, condition).length;
}

export function createEmptyWorkflowDefinition(): WorkflowDefinition {
  return buildLinearWorkflowDefinition([], null);
}

export function createWorkflowCondition(): WorkflowConditionDraft {
  return {
    nodeId: CONDITION_NODE_ID,
    conditionType: "is_success",
    conditionValue: "",
    yesSteps: [],
    noSteps: [],
  };
}

export function isValidWorkflowOutputKey(value: string): boolean {
  return WORKFLOW_OUTPUT_KEY_PATTERN.test(value.trim());
}

function parseWorkflowTemplateReference(expression: string, token: string): WorkflowTemplateReference {
  const trimmed = expression.trim();
  if (trimmed === "prev_output") {
    return {
      kind: "prev_output",
      expression: "prev_output",
      token,
    };
  }

  const parts = trimmed.split(".").filter(Boolean);
  if (parts[0] === "steps" && parts.length >= 3) {
    const nodeId = parts[1] ?? "";
    const field = parts[2] ?? "";
    if (!nodeId) {
      return {
        kind: "invalid",
        expression: trimmed,
        token,
        reason: "steps 引用缺少节点 id",
      };
    }
    if ((field === "output" || field === "status" || field === "error") && parts.length === 3) {
      return {
        kind: "step",
        nodeId,
        field,
        expression: trimmed,
        token,
      };
    }
    if (field === "json" && parts.length >= 4) {
      return {
        kind: "step_json",
        nodeId,
        path: parts.slice(3),
        expression: trimmed,
        token,
      };
    }
  }

  if (parts[0] === "vars" && parts.length >= 2) {
    const outputKey = parts[1] ?? "";
    if (!outputKey) {
      return {
        kind: "invalid",
        expression: trimmed,
        token,
        reason: "vars 引用缺少变量名",
      };
    }
    if (parts.length === 2) {
      return {
        kind: "var",
        outputKey,
        expression: trimmed,
        token,
      };
    }
    if (parts[2] === "json" && parts.length >= 4) {
      return {
        kind: "var_json",
        outputKey,
        path: parts.slice(3),
        expression: trimmed,
        token,
      };
    }
  }

  return {
    kind: "invalid",
    expression: trimmed,
    token,
    reason: "仅支持 prev_output、steps.<node>.output/status/error、steps.<node>.json.<field>、vars.<name>、vars.<name>.json.<field>",
  };
}

export function extractWorkflowTemplateReferences(template: string): WorkflowTemplateReference[] {
  const references: WorkflowTemplateReference[] = [];
  for (const match of template.matchAll(WORKFLOW_TEMPLATE_REFERENCE_PATTERN)) {
    const token = match[0] ?? "";
    const expression = match[1] ?? "";
    references.push(parseWorkflowTemplateReference(expression, token));
  }
  return references;
}

export function buildLinearWorkflowDefinition(
  steps: WorkflowStepDraft[],
  condition: WorkflowConditionDraft | null = null,
): WorkflowDefinition {
  const nodes: WorkflowNode[] = [
    { id: START_NODE_ID, type: "start" },
    ...steps.map(createSkillNode),
    ...(condition ? [createConditionNode(condition)] : []),
    ...(condition ? condition.yesSteps.map(createSkillNode) : []),
    ...(condition ? condition.noSteps.map(createSkillNode) : []),
    { id: END_NODE_ID, type: "end" },
  ];

  const edges: WorkflowEdge[] = [];
  let previous = START_NODE_ID;
  for (const step of steps) {
    edges.push(createEdge(previous, step.nodeId));
    previous = step.nodeId;
  }

  if (!condition) {
    edges.push(createEdge(previous, END_NODE_ID));
    return {
      format: WORKFLOW_FORMAT,
      nodes,
      edges,
      frozen_versions: null,
    };
  }

  edges.push(createEdge(previous, condition.nodeId));

  const yesFirst = condition.yesSteps[0]?.nodeId ?? END_NODE_ID;
  const noFirst = condition.noSteps[0]?.nodeId ?? END_NODE_ID;
  edges.push(createEdge(condition.nodeId, yesFirst, "yes"));
  edges.push(createEdge(condition.nodeId, noFirst, "no"));

  let yesPrevious = yesFirst;
  for (let index = 1; index < condition.yesSteps.length; index += 1) {
    const step = condition.yesSteps[index];
    edges.push(createEdge(yesPrevious, step.nodeId));
    yesPrevious = step.nodeId;
  }
  if (condition.yesSteps.length > 0) {
    edges.push(createEdge(yesPrevious, END_NODE_ID));
  }

  let noPrevious = noFirst;
  for (let index = 1; index < condition.noSteps.length; index += 1) {
    const step = condition.noSteps[index];
    edges.push(createEdge(noPrevious, step.nodeId));
    noPrevious = step.nodeId;
  }
  if (condition.noSteps.length > 0) {
    edges.push(createEdge(noPrevious, END_NODE_ID));
  }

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
  return buildLinearWorkflowDefinition(parsed.steps, parsed.condition);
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
    outputKey: seed.outputKey?.trim() || "",
    inputMode: seed.inputMode === "template" ? "template" : "prev_output",
    inputTemplate: seed.inputTemplate ?? "",
  };
}

function parseBranchSteps(
  branchName: "yes" | "no",
  startNodeId: string,
  endNodeId: string,
  nodeMap: Map<string, WorkflowNode>,
  outgoing: Map<string, WorkflowEdge[]>,
  incomingCount: Map<string, number>,
  visited: Set<string>,
  existingSteps: WorkflowStepDraft[],
): { steps: WorkflowStepDraft[]; reason?: string } {
  if (startNodeId === endNodeId) {
    return { steps: [] };
  }

  const branchSteps: WorkflowStepDraft[] = [];
  let current = startNodeId;

  while (current !== endNodeId) {
    if (visited.has(current)) {
      return { steps: [], reason: `workflow ${branchName} 分支存在循环或共享节点` };
    }
    visited.add(current);

    const node = nodeMap.get(current);
    if (!node || node.type !== "skill") {
      return { steps: [], reason: `当前编辑器仅支持 ${branchName} 分支中的线性 skill 节点` };
    }

    if ((incomingCount.get(current) ?? 0) !== 1) {
      return { steps: [], reason: `${branchName} 分支中的 skill 节点只能有一个上游` };
    }

    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) {
      return { steps: [], reason: `${branchName} 分支中的 skill 节点只能有一条出边` };
    }

    const draft = stepFromNode(node, [...existingSteps, ...branchSteps]);
    branchSteps.push(draft);
    current = nextEdges[0].target;
  }

  return { steps: branchSteps };
}

export function parseLinearWorkflowDefinition(raw: unknown): ParsedLinearWorkflow {
  if (!raw || typeof raw !== "object") {
    return { steps: [], condition: null, supported: false, reason: "workflow definition 为空" };
  }

  const workflow = raw as {
    format?: unknown;
    nodes?: unknown;
    edges?: unknown;
  };

  if (workflow.format !== WORKFLOW_FORMAT) {
    return { steps: [], condition: null, supported: false, reason: "workflow format 不受支持" };
  }
  if (!Array.isArray(workflow.nodes) || !Array.isArray(workflow.edges)) {
    return { steps: [], condition: null, supported: false, reason: "workflow 结构缺少 nodes 或 edges" };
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
    return { steps: [], condition: null, supported: false, reason: "workflow 包含无法识别的节点或边" };
  }

  const invalidNode = nodes.find((node) => !["start", "end", "skill", "condition"].includes(node.type));
  if (invalidNode) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: `当前编辑器 beta 不支持 ${invalidNode.type} 节点`,
    };
  }

  const startNodes = nodes.filter((node) => node.type === "start");
  const endNodes = nodes.filter((node) => node.type === "end");
  const conditionNodes = nodes.filter((node) => node.type === "condition");

  if (startNodes.length !== 1 || endNodes.length !== 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "当前编辑器只支持单 start / 单 end 的 workflow",
    };
  }
  if (conditionNodes.length > 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "当前编辑器 beta 仅支持一个条件分支节点",
    };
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
      return { steps: [], condition: null, supported: false, reason: "workflow 边引用了不存在的节点" };
    }
    outgoing.get(edge.source)?.push(edge);
    incomingCount.set(edge.target, (incomingCount.get(edge.target) ?? 0) + 1);
  }

  const startNode = startNodes[0];
  const endNode = endNodes[0];
  const startOutgoing = outgoing.get(startNode.id) ?? [];
  if (startOutgoing.length !== 1) {
    return { steps: [], condition: null, supported: false, reason: "start 节点必须只有一条出边" };
  }

  const steps: WorkflowStepDraft[] = [];
  const visited = new Set<string>([startNode.id]);
  let current = startOutgoing[0].target;

  while (current !== endNode.id) {
    if (visited.has(current)) {
      return { steps: [], condition: null, supported: false, reason: "workflow 存在循环，无法在 beta 编辑器中展示" };
    }

    const node = nodeMap.get(current);
    if (!node) {
      return { steps: [], condition: null, supported: false, reason: "workflow 边引用了不存在的节点" };
    }

    if (node.type === "condition") {
      visited.add(current);
      const outEdges = outgoing.get(current) ?? [];
      if (outEdges.length !== 2) {
        return { steps: [], condition: null, supported: false, reason: "条件节点必须有 yes / no 两条出边" };
      }

      const yesEdge = outEdges.find((edge) => (edge.sourceHandle || "").trim() === "yes");
      const noEdge = outEdges.find((edge) => (edge.sourceHandle || "").trim() === "no");
      if (!yesEdge || !noEdge) {
        return { steps: [], condition: null, supported: false, reason: "条件节点必须带 yes / no handle" };
      }

      const data = node.data && typeof node.data === "object" ? node.data : {};
      const condition: WorkflowConditionDraft = {
        nodeId: node.id,
        conditionType: data.condition_type === "contains" || data.condition_type === "not_contains"
          ? data.condition_type
          : "is_success",
        conditionValue: typeof data.condition_value === "string" ? data.condition_value : "",
        yesSteps: [],
        noSteps: [],
      };

      const parsedYes = parseBranchSteps(
        "yes",
        yesEdge.target,
        endNode.id,
        nodeMap,
        outgoing,
        incomingCount,
        visited,
        steps,
      );
      if (parsedYes.reason) {
        return { steps: [], condition: null, supported: false, reason: parsedYes.reason };
      }
      condition.yesSteps = parsedYes.steps;

      const parsedNo = parseBranchSteps(
        "no",
        noEdge.target,
        endNode.id,
        nodeMap,
        outgoing,
        incomingCount,
        visited,
        [...steps, ...condition.yesSteps],
      );
      if (parsedNo.reason) {
        return { steps: [], condition: null, supported: false, reason: parsedNo.reason };
      }
      condition.noSteps = parsedNo.steps;

      if (visited.size + 1 !== nodes.length) {
        return { steps: [], condition: null, supported: false, reason: "workflow 含有 beta 编辑器无法表示的额外节点" };
      }

      return { steps, condition, supported: true };
    }

    if (node.type !== "skill") {
      return { steps: [], condition: null, supported: false, reason: "当前编辑器只支持主流程中的 skill 节点" };
    }

    if ((incomingCount.get(current) ?? 0) !== 1) {
      return { steps: [], condition: null, supported: false, reason: "主流程中的 skill 节点只能有一个上游" };
    }

    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) {
      return { steps: [], condition: null, supported: false, reason: "主流程中的 skill 节点只能有一条出边" };
    }

    visited.add(current);
    steps.push(stepFromNode(node, steps));
    current = nextEdges[0].target;
  }

  if (conditionNodes.length > 0) {
    return { steps: [], condition: null, supported: false, reason: "条件节点必须位于主流程末端" };
  }

  if (visited.size + 1 !== nodes.length) {
    return { steps: [], condition: null, supported: false, reason: "workflow 含有 beta 编辑器无法表示的额外节点" };
  }

  return { steps, condition: null, supported: true };
}
