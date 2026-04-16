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

export type WorkflowDiagnostics = {
  nodeCount: number;
  edgeCount: number;
  startNodes: string[];
  endNodes: string[];
  conditionNodes: string[];
  hasCycles: boolean;
  cycleNodes: string[];
  mergePoints: string[];
  blockers: string[];
  reason: string | null;
};

export type ParsedWorkflowDefinitionText = {
  definition: WorkflowDefinition | null;
  error: string | null;
};

const WORKFLOW_FORMAT = "workflow_v1";
const START_NODE_ID = "start_1";
const END_NODE_ID = "end_1";
const CONDITION_NODE_ID = "condition_1";
const WORKFLOW_OUTPUT_KEY_PATTERN = /^[A-Za-z][A-Za-z0-9_]{0,31}$/;
const WORKFLOW_TEMPLATE_REFERENCE_PATTERN = /\{\{\s*([^{}]+?)\s*\}\}/g;

function isWorkflowRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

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

export function formatWorkflowDefinitionText(raw: unknown): string {
  if (!isWorkflowRecord(raw)) {
    return JSON.stringify(createEmptyWorkflowDefinition(), null, 2);
  }
  return JSON.stringify({
    ...raw,
    format: typeof raw.format === "string" ? raw.format : WORKFLOW_FORMAT,
    nodes: Array.isArray(raw.nodes) ? raw.nodes : [],
    edges: Array.isArray(raw.edges) ? raw.edges : [],
    frozen_versions: raw.frozen_versions ?? null,
  }, null, 2);
}

export function parseWorkflowDefinitionText(rawText: string): ParsedWorkflowDefinitionText {
  const trimmed = rawText.trim();
  if (!trimmed) {
    return {
      definition: null,
      error: "请输入 workflow DSL JSON。",
    };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch (err) {
    // Extract position info from the native JSON.parse error message when available
    let detail = "";
    if (err instanceof SyntaxError && err.message) {
      const posMatch = err.message.match(/position\s+(\d+)/i);
      if (posMatch) {
        const pos = Number(posMatch[1]);
        const before = rawText.slice(0, pos);
        const line = (before.match(/\n/g) ?? []).length + 1;
        const lastNewline = before.lastIndexOf("\n");
        const column = pos - (lastNewline >= 0 ? lastNewline : 0);
        detail = `（第 ${line} 行，第 ${column} 列附近）`;
      }
    }
    return {
      definition: null,
      error: `workflow DSL JSON 格式无效${detail}。`,
    };
  }

  if (!isWorkflowRecord(parsed)) {
    return {
      definition: null,
      error: "workflow DSL 必须是 JSON 对象。",
    };
  }

  const format = parsed.format;
  if (format !== undefined && format !== WORKFLOW_FORMAT) {
    return {
      definition: null,
      error: `workflow.format 只能是 ${WORKFLOW_FORMAT}。`,
    };
  }

  if (!Array.isArray(parsed.nodes)) {
    return {
      definition: null,
      error: "workflow.nodes 必须是数组。",
    };
  }

  if (!Array.isArray(parsed.edges)) {
    return {
      definition: null,
      error: "workflow.edges 必须是数组。",
    };
  }

  const invalidNode = parsed.nodes.find((node) => {
    if (!isWorkflowRecord(node)) {
      return true;
    }
    return typeof node.id !== "string" || typeof node.type !== "string";
  });
  if (invalidNode) {
    return {
      definition: null,
      error: "workflow.nodes 中的每一项都必须包含字符串类型的 id/type。",
    };
  }

  const invalidEdge = parsed.edges.find((edge) => {
    if (!isWorkflowRecord(edge)) {
      return true;
    }
    return typeof edge.source !== "string" || typeof edge.target !== "string";
  });
  if (invalidEdge) {
    return {
      definition: null,
      error: "workflow.edges 中的每一项都必须包含字符串类型的 source/target。",
    };
  }

  return {
    definition: {
      ...parsed,
      format: WORKFLOW_FORMAT,
      nodes: parsed.nodes as WorkflowNode[],
      edges: parsed.edges as WorkflowEdge[],
      frozen_versions: isWorkflowRecord(parsed.frozen_versions)
        ? parsed.frozen_versions as Record<string, unknown>
        : null,
    },
    error: null,
  };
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
  endNodeIds: Set<string>,
  nodeMap: Map<string, WorkflowNode>,
  outgoing: Map<string, WorkflowEdge[]>,
  incomingCount: Map<string, number>,
  visited: Set<string>,
  visitedEndNodes: Set<string>,
  existingSteps: WorkflowStepDraft[],
): { steps: WorkflowStepDraft[]; reason?: string } {
  if (endNodeIds.has(startNodeId)) {
    visitedEndNodes.add(startNodeId);
    return { steps: [] };
  }

  const branchSteps: WorkflowStepDraft[] = [];
  let current = startNodeId;

  while (!endNodeIds.has(current)) {
    if (visited.has(current)) {
      return { steps: [], reason: `workflow ${branchName} 分支包含循环或共享节点（节点 ${current}）` };
    }
    visited.add(current);

    const node = nodeMap.get(current);
    if (!node || node.type !== "skill") {
      return { steps: [], reason: `当前编辑器仅支持 ${branchName} 分支中的线性 skill 节点，节点 ${current} 类型为 ${node?.type ?? "unknown"}` };
    }

    if ((incomingCount.get(current) ?? 0) !== 1) {
      return { steps: [], reason: `节点 ${current} 有 ${incomingCount.get(current) ?? 0} 个上游，beta 编辑器要求 ${branchName} 分支每个节点只有 1 个上游` };
    }

    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) {
      return { steps: [], reason: `${branchName} 分支中的 skill 节点只能有一条出边` };
    }

    const draft = stepFromNode(node, [...existingSteps, ...branchSteps]);
    branchSteps.push(draft);
    current = nextEdges[0].target;
  }

  visitedEndNodes.add(current);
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

  if (startNodes.length !== 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "当前编辑器只支持单 start 的 workflow",
    };
  }
  if (endNodes.length < 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "workflow 缺少 end 节点",
    };
  }
  if (conditionNodes.length > 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: `workflow 包含 ${conditionNodes.length} 个 condition 节点（${conditionNodes.map((n) => n.id).join("、")}），beta 编辑器最多支持 1 个`,
    };
  }
  // Without a condition, multiple end nodes don't make sense for a linear flow
  if (conditionNodes.length === 0 && endNodes.length > 1) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "无条件分支的线性 workflow 只支持单 end 节点",
    };
  }
  // With a condition, we allow up to 3 end nodes:
  // one shared or up to one per branch termination + one from an empty branch pointing directly
  if (endNodes.length > 3) {
    return {
      steps: [],
      condition: null,
      supported: false,
      reason: "当前编辑器最多支持 3 个 end 节点",
    };
  }

  const nodeMap = new Map(nodes.map((node) => [node.id, node]));
  const endNodeIds = new Set(endNodes.map((node) => node.id));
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
  const startOutgoing = outgoing.get(startNode.id) ?? [];
  if (startOutgoing.length !== 1) {
    return { steps: [], condition: null, supported: false, reason: "start 节点必须只有一条出边" };
  }

  const steps: WorkflowStepDraft[] = [];
  const visited = new Set<string>([startNode.id]);
  const visitedEndNodes = new Set<string>();
  let current = startOutgoing[0].target;

  while (!endNodeIds.has(current)) {
    if (visited.has(current)) {
      // Find the edge leading back to this node from the most recently visited node
      const prev = [...visited].pop() ?? "?";
      return { steps: [], condition: null, supported: false, reason: `workflow 包含循环（节点 ${prev} → 节点 ${current} 形成环路）` };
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
        endNodeIds,
        nodeMap,
        outgoing,
        incomingCount,
        visited,
        visitedEndNodes,
        steps,
      );
      if (parsedYes.reason) {
        return { steps: [], condition: null, supported: false, reason: parsedYes.reason };
      }
      condition.yesSteps = parsedYes.steps;

      const parsedNo = parseBranchSteps(
        "no",
        noEdge.target,
        endNodeIds,
        nodeMap,
        outgoing,
        incomingCount,
        visited,
        visitedEndNodes,
        [...steps, ...condition.yesSteps],
      );
      if (parsedNo.reason) {
        return { steps: [], condition: null, supported: false, reason: parsedNo.reason };
      }
      condition.noSteps = parsedNo.steps;

      // All non-end nodes must have been visited, plus all reached end nodes
      if (visited.size + visitedEndNodes.size !== nodes.length) {
        return { steps: [], condition: null, supported: false, reason: "workflow 含有 beta 编辑器无法表示的额外节点" };
      }

      return { steps, condition, supported: true };
    }

    if (node.type !== "skill") {
      return { steps: [], condition: null, supported: false, reason: "当前编辑器只支持主流程中的 skill 节点" };
    }

    if ((incomingCount.get(current) ?? 0) !== 1) {
      return { steps: [], condition: null, supported: false, reason: `节点 ${current} 有 ${incomingCount.get(current) ?? 0} 个上游，beta 编辑器要求每个主路径节点只有 1 个上游` };
    }

    const nextEdges = outgoing.get(current) ?? [];
    if (nextEdges.length !== 1) {
      return { steps: [], condition: null, supported: false, reason: "主流程中的 skill 节点只能有一条出边" };
    }

    visited.add(current);
    steps.push(stepFromNode(node, steps));
    current = nextEdges[0].target;
  }

  // Reached an end node from the main linear path
  visitedEndNodes.add(current);

  if (conditionNodes.length > 0) {
    return { steps: [], condition: null, supported: false, reason: "条件节点必须位于主流程末端" };
  }

  if (visited.size + visitedEndNodes.size !== nodes.length) {
    return { steps: [], condition: null, supported: false, reason: "workflow 含有 beta 编辑器无法表示的额外节点" };
  }

  return { steps, condition: null, supported: true };
}

/**
 * Returns a structured diagnostics breakdown for any WorkflowDefinition,
 * regardless of whether it's supported by the beta canvas.
 * Useful for showing users exactly what's blocking canvas mode.
 */
export function parseWorkflowDiagnostics(definition: WorkflowDefinition): WorkflowDiagnostics {
  const nodes = Array.isArray(definition.nodes) ? definition.nodes : [];
  const edges = Array.isArray(definition.edges) ? definition.edges : [];

  const startNodes = nodes.filter((n) => n.type === "start").map((n) => n.id);
  const endNodes = nodes.filter((n) => n.type === "end").map((n) => n.id);
  const conditionNodes = nodes.filter((n) => n.type === "condition").map((n) => n.id);

  // Build adjacency and incoming-count maps
  const outgoing = new Map<string, string[]>();
  const incomingCount = new Map<string, number>();
  const nodeIds = new Set(nodes.map((n) => n.id));

  for (const node of nodes) {
    outgoing.set(node.id, []);
    incomingCount.set(node.id, 0);
  }

  for (const edge of edges) {
    if (nodeIds.has(edge.source) && nodeIds.has(edge.target)) {
      outgoing.get(edge.source)?.push(edge.target);
      incomingCount.set(edge.target, (incomingCount.get(edge.target) ?? 0) + 1);
    }
  }

  // Detect cycles via DFS coloring (white=0, gray=1, black=2)
  const color = new Map<string, number>();
  for (const id of nodeIds) color.set(id, 0);
  const cycleNodes: string[] = [];
  let hasCycles = false;

  function dfs(nodeId: string): boolean {
    color.set(nodeId, 1); // gray — in-progress
    for (const neighbor of outgoing.get(nodeId) ?? []) {
      const c = color.get(neighbor) ?? 0;
      if (c === 1) {
        // back-edge → cycle found
        hasCycles = true;
        if (!cycleNodes.includes(nodeId)) cycleNodes.push(nodeId);
        if (!cycleNodes.includes(neighbor)) cycleNodes.push(neighbor);
        return true;
      }
      if (c === 0 && dfs(neighbor)) {
        return true;
      }
    }
    color.set(nodeId, 2); // black — done
    return false;
  }

  for (const id of nodeIds) {
    if ((color.get(id) ?? 0) === 0) {
      dfs(id);
    }
  }

  // Detect merge points (non-start/end nodes with >1 incoming)
  const mergePoints: string[] = [];
  for (const [id, count] of incomingCount.entries()) {
    if (count > 1) {
      const node = nodes.find((n) => n.id === id);
      if (node && node.type !== "start" && node.type !== "end") {
        mergePoints.push(id);
      }
    }
  }

  // Collect blockers
  const blockers: string[] = [];

  if (startNodes.length !== 1) {
    blockers.push(startNodes.length === 0
      ? "缺少 start 节点"
      : `${startNodes.length} 个 start 节点（需要恰好 1 个）`);
  }
  if (endNodes.length < 1) {
    blockers.push("缺少 end 节点");
  }
  if (conditionNodes.length > 1) {
    blockers.push(`${conditionNodes.length} 个 condition 节点（最多 1 个）`);
  }
  if (hasCycles) {
    blockers.push(`检测到循环（涉及节点: ${cycleNodes.join("、")}）`);
  }
  if (mergePoints.length > 0) {
    blockers.push(`${mergePoints.length} 个合并点（${mergePoints.join("、")}有多个上游）`);
  }

  // If no structural blockers, run the full parse for edge-case reasons
  if (blockers.length === 0) {
    const parsed = parseLinearWorkflowDefinition(definition);
    if (!parsed.supported && parsed.reason) {
      blockers.push(parsed.reason);
    }
  }

  return {
    nodeCount: nodes.length,
    edgeCount: edges.length,
    startNodes,
    endNodes,
    conditionNodes,
    hasCycles,
    cycleNodes,
    mergePoints,
    blockers,
    reason: blockers.length > 0 ? blockers.join("；") : null,
  };
}
