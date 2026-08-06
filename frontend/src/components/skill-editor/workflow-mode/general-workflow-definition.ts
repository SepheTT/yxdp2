export const GENERAL_WORKFLOW_FORMAT = "general_workflow_v1" as const;

export type GeneralWorkflowNodeType =
  | "start_input"
  | "knowledge_retrieval"
  | "llm"
  | "skill"
  | "condition"
  | "output";

export type GeneralWorkflowNode = {
  id: string;
  type: GeneralWorkflowNodeType;
  position?: { x: number; y: number };
  data: Record<string, unknown>;
};

export type GeneralWorkflowEdge = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: "yes" | "no" | null;
};

export type GeneralWorkflowDefinition = {
  format: typeof GENERAL_WORKFLOW_FORMAT;
  nodes: GeneralWorkflowNode[];
  edges: GeneralWorkflowEdge[];
  frozen_versions?: Record<string, unknown> | null;
};

export type GeneralWorkflowNodeRunStatus = "running" | "success" | "failed" | "not_executed";

export function generalWorkflowBranchLabel(value: unknown): string | null {
  if (value === "yes" || value === true) return "Yes / 满足";
  if (value === "no" || value === false) return "No / 不满足";
  return null;
}

export type GeneralWorkflowRuntimeSnapshot = {
  running: boolean;
  trace?: Array<{ node_id: string; status: string; [key: string]: unknown }> | null;
  events?: Array<{ status?: unknown; payload?: unknown }> | null;
};

export function generalWorkflowNodeRunStatuses(
  nodeIds: string[],
  snapshot?: GeneralWorkflowRuntimeSnapshot | null,
): Record<string, GeneralWorkflowNodeRunStatus> {
  if (!snapshot) return {};
  const statuses: Record<string, GeneralWorkflowNodeRunStatus> = Object.fromEntries(
    nodeIds.map((nodeId) => [nodeId, "not_executed"]),
  );
  for (const step of snapshot.trace ?? []) {
    if (!(step.node_id in statuses)) continue;
    statuses[step.node_id] = step.status === "failed" ? "failed" : step.status === "success" ? "success" : "not_executed";
  }
  if (snapshot.running) {
    const events = snapshot.events ?? [];
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const payload = events[index]?.payload;
      if (!payload || typeof payload !== "object") continue;
      const nodeId = String((payload as Record<string, unknown>).node_id ?? "");
      if (nodeId in statuses && events[index]?.status === "running") {
        statuses[nodeId] = "running";
        break;
      }
    }
  }
  return statuses;
}

export const GENERAL_NODE_REGISTRY: Record<GeneralWorkflowNodeType, { label: string; description: string }> = {
  start_input: { label: "开始输入", description: "接收文本、数字、布尔值或文件" },
  knowledge_retrieval: { label: "知识检索", description: "从本 Workflow 绑定的资料中检索" },
  llm: { label: "模型处理", description: "使用普通运行模型整理或生成内容" },
  skill: { label: "调用 Skill", description: "调用一个已发布的非 Workflow Skill" },
  condition: { label: "条件分支", description: "按固定操作符走 Yes / No 分支" },
  output: { label: "输出", description: "汇总分支并选择主结果" },
};

export function createGeneralWorkflowStarter(): GeneralWorkflowDefinition {
  return {
    format: GENERAL_WORKFLOW_FORMAT,
    nodes: [
      { id: "start_1", type: "start_input", position: { x: 80, y: 180 }, data: { label: "开始输入", fields: [{ key: "text", label: "输入", type: "text", required: true }] } },
      {
        id: "output_1",
        type: "output",
        position: { x: 720, y: 180 },
        data: {
          label: "输出",
          fields: [{ key: "result", label: "结果", sources: [{ node_id: "start_1", path: "$.text" }], required: true, primary: true }],
        },
      },
    ],
    edges: [{ id: "start_1__output_1", source: "start_1", target: "output_1" }],
    frozen_versions: null,
  };
}

export function normalizeGeneralWorkflowDefinition(raw: unknown): GeneralWorkflowDefinition | null {
  if (!raw || typeof raw !== "object") return null;
  const input = raw as Record<string, unknown>;
  if (input.format !== GENERAL_WORKFLOW_FORMAT || !Array.isArray(input.nodes) || !Array.isArray(input.edges)) return null;
  const types = new Set(Object.keys(GENERAL_NODE_REGISTRY));
  const nodes = input.nodes.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const node = item as Record<string, unknown>;
    const id = typeof node.id === "string" ? node.id : "";
    const type = typeof node.type === "string" ? node.type : "";
    if (!id || !types.has(type)) return [];
    const position = node.position && typeof node.position === "object"
      ? { x: Number((node.position as Record<string, unknown>).x ?? 0), y: Number((node.position as Record<string, unknown>).y ?? 0) }
      : undefined;
    return [{ id, type: type as GeneralWorkflowNodeType, ...(position ? { position } : {}), data: node.data && typeof node.data === "object" ? { ...(node.data as Record<string, unknown>) } : {} }];
  });
  const ids = new Set(nodes.map((node) => node.id));
  const edges = input.edges.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const edge = item as Record<string, unknown>;
    const source = typeof edge.source === "string" ? edge.source : "";
    const target = typeof edge.target === "string" ? edge.target : "";
    if (!ids.has(source) || !ids.has(target)) return [];
    const sourceHandle: "yes" | "no" | undefined = edge.sourceHandle === "yes" || edge.sourceHandle === "no" ? edge.sourceHandle : undefined;
    return [{ id: typeof edge.id === "string" && edge.id ? edge.id : `${source}__${sourceHandle ?? "main"}__${target}`, source, target, ...(sourceHandle ? { sourceHandle } : {}) }];
  });
  return { format: GENERAL_WORKFLOW_FORMAT, nodes, edges, frozen_versions: input.frozen_versions && typeof input.frozen_versions === "object" ? input.frozen_versions as Record<string, unknown> : null };
}

function reaches(definition: GeneralWorkflowDefinition, from: string, target: string): boolean {
  const outgoing = new Map<string, string[]>();
  for (const edge of definition.edges) outgoing.set(edge.source, [...(outgoing.get(edge.source) ?? []), edge.target]);
  const stack = [from];
  const seen = new Set<string>();
  while (stack.length) {
    const current = stack.pop()!;
    if (current === target) return true;
    if (seen.has(current)) continue;
    seen.add(current);
    stack.push(...(outgoing.get(current) ?? []));
  }
  return false;
}

export function canConnectGeneralWorkflow(
  definition: GeneralWorkflowDefinition,
  connection: { source: string; target: string; sourceHandle?: string | null },
): { ok: boolean; reason?: string } {
  const source = definition.nodes.find((node) => node.id === connection.source);
  const target = definition.nodes.find((node) => node.id === connection.target);
  if (!source || !target || source.id === target.id) return { ok: false, reason: "请选择两个不同的节点" };
  if (source.type === "output") return { ok: false, reason: "输出节点不能再连接下游" };
  if (target.type === "start_input") return { ok: false, reason: "开始节点不能有上游" };
  if (definition.edges.some((edge) => edge.source === source.id && edge.target === target.id && (edge.sourceHandle ?? null) === (connection.sourceHandle ?? null))) {
    return { ok: false, reason: "这条连线已经存在" };
  }
  if (reaches(definition, target.id, source.id)) return { ok: false, reason: "这条连线会形成循环" };
  const incoming = definition.edges.filter((edge) => edge.target === target.id);
  if (target.type !== "output" && incoming.length >= 1) return { ok: false, reason: "只有输出节点允许合并多条分支" };
  const outgoing = definition.edges.filter((edge) => edge.source === source.id);
  if (source.type === "condition") {
    if (connection.sourceHandle !== "yes" && connection.sourceHandle !== "no") return { ok: false, reason: "条件节点必须从 Yes 或 No 端口连线" };
    if (outgoing.some((edge) => edge.sourceHandle === connection.sourceHandle)) return { ok: false, reason: "这个分支已经连接" };
  } else if (connection.sourceHandle) {
    return { ok: false, reason: "只有条件节点使用 Yes / No 端口" };
  } else if (outgoing.length >= 1) {
    return { ok: false, reason: "该节点已经有下游" };
  }
  return { ok: true };
}

export function validateGeneralWorkflowForCanvas(definition: GeneralWorkflowDefinition): string[] {
  const issues: string[] = [];
  if (definition.nodes.length > 20) issues.push("最多 20 个节点");
  if (definition.edges.length > 40) issues.push("最多 40 条连线");
  const nodeIds = new Set(definition.nodes.map((node) => node.id));
  if (nodeIds.size !== definition.nodes.length) issues.push("节点 ID 不能重复");
  const edgeIds = new Set(definition.edges.map((edge) => edge.id));
  if (edgeIds.size !== definition.edges.length) issues.push("连线 ID 不能重复");
  if (definition.edges.some((edge) => !nodeIds.has(edge.source) || !nodeIds.has(edge.target) || edge.source === edge.target)) issues.push("连线包含无效节点");
  const starts = definition.nodes.filter((node) => node.type === "start_input");
  const outputs = definition.nodes.filter((node) => node.type === "output");
  if (starts.length !== 1) issues.push("必须有且只有一个开始输入节点");
  if (outputs.length !== 1) issues.push("必须有且只有一个输出节点");
  for (const node of definition.nodes) {
    const incoming = definition.edges.filter((edge) => edge.target === node.id);
    const outgoing = definition.edges.filter((edge) => edge.source === node.id);
    if (node.type === "start_input") {
      if (incoming.length !== 0 || outgoing.length !== 1) issues.push(`开始节点「${String(node.data.label ?? node.id)}」需要一条下游连线`);
    } else if (node.type === "condition") {
      const handles = new Set(outgoing.map((edge) => edge.sourceHandle));
      if (incoming.length !== 1 || outgoing.length !== 2 || !handles.has("yes") || !handles.has("no")) issues.push(`条件节点「${String(node.data.label ?? node.id)}」需要 Yes / No 两条分支`);
    } else if (node.type === "output") {
      if (incoming.length < 1 || outgoing.length !== 0) issues.push(`输出节点「${String(node.data.label ?? node.id)}」需要上游且不能有下游`);
    } else if (incoming.length !== 1 || outgoing.length !== 1) {
      issues.push(`节点「${String(node.data.label ?? node.id)}」需要一个上游和一个下游`);
    }
  }

  const ordered = orderedGeneralWorkflowNodes(definition);
  if (ordered.length !== definition.nodes.length) issues.push("流程不能包含循环");
  if (starts.length === 1) {
    const reachable = new Set<string>();
    const stack = [starts[0].id];
    while (stack.length) {
      const current = stack.pop()!;
      if (reachable.has(current)) continue;
      reachable.add(current);
      stack.push(...definition.edges.filter((edge) => edge.source === current).map((edge) => edge.target));
    }
    if (reachable.size !== definition.nodes.length) issues.push("所有节点都必须从开始节点可达");
  }
  if (outputs.length === 1) {
    const reachingOutput = new Set<string>();
    const stack = [outputs[0].id];
    while (stack.length) {
      const current = stack.pop()!;
      if (reachingOutput.has(current)) continue;
      reachingOutput.add(current);
      stack.push(...definition.edges.filter((edge) => edge.target === current).map((edge) => edge.source));
    }
    if (reachingOutput.size !== definition.nodes.length) issues.push("所有节点最终都必须到达输出节点");
  }
  return [...new Set(issues)];
}

/**
 * Stable topological order used by the review screen. Canvas coordinates never
 * define runtime order; condition Yes is listed before No only as a display tie-break.
 */
export function orderedGeneralWorkflowNodes(definition: GeneralWorkflowDefinition): GeneralWorkflowNode[] {
  const nodeById = new Map(definition.nodes.map((node) => [node.id, node]));
  const originalIndex = new Map(definition.nodes.map((node, index) => [node.id, index]));
  const indegree = new Map(definition.nodes.map((node) => [node.id, 0]));
  const outgoing = new Map<string, GeneralWorkflowEdge[]>();
  for (const edge of definition.edges) {
    if (!nodeById.has(edge.source) || !nodeById.has(edge.target)) continue;
    indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1);
    outgoing.set(edge.source, [...(outgoing.get(edge.source) ?? []), edge]);
  }
  const edgeOrder = (edge: GeneralWorkflowEdge) => edge.sourceHandle === "yes" ? 0 : edge.sourceHandle === "no" ? 1 : 2;
  for (const edges of outgoing.values()) edges.sort((left, right) => edgeOrder(left) - edgeOrder(right) || (originalIndex.get(left.target) ?? 0) - (originalIndex.get(right.target) ?? 0));
  const queue = definition.nodes.filter((node) => indegree.get(node.id) === 0);
  const result: GeneralWorkflowNode[] = [];
  while (queue.length) {
    const current = queue.shift()!;
    result.push(current);
    for (const edge of outgoing.get(current.id) ?? []) {
      const nextDegree = (indegree.get(edge.target) ?? 0) - 1;
      indegree.set(edge.target, nextDegree);
      if (nextDegree === 0) {
        const target = nodeById.get(edge.target);
        if (target) queue.push(target);
      }
    }
  }
  return result;
}
