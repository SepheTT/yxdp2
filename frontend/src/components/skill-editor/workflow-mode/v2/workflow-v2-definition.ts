/**
 * Client-side model of a `general_workflow_v2` definition.
 *
 * The backend registry is the capability fact source: this module never
 * re-declares what a node's config contains. It owns exactly three things the
 * canvas needs before a round-trip:
 *
 * 1. the shape a definition is serialized in,
 * 2. the structural rules a user must be blocked on *immediately* (port, type,
 *    cycle, illegal merge), and
 * 3. the honest business projection of a graph that may branch, converge and
 *    iterate.
 *
 * Everything here is deliberately conservative: when the client cannot prove a
 * graph is safe it says so and defers to the server, which re-validates in
 * full on every save, test and publish.
 */

import type { WorkflowV2NodeCatalog, WorkflowV2NodeCatalogEntry } from "@/lib/api";

export const WORKFLOW_V2_FORMAT = "general_workflow_v2" as const;
export const WORKFLOW_V2_SCHEMA_VERSION = 1 as const;
export const CONTROL_PORT = "control" as const;
export const DEFAULT_OUTPUT_PORT = "default" as const;
export const ELSE_OUTPUT_PORT = "else" as const;
export const CASE_PORT_PREFIX = "case:" as const;

/** The thirteen frozen types. The renderer map must cover exactly these. */
export const WORKFLOW_V2_NODE_TYPES = [
  "start_input",
  "document_extract",
  "grounded_structure_extract",
  "knowledge_retrieval",
  "llm",
  "template_transform",
  "list_operator",
  "skill",
  "condition",
  "merge",
  "iteration",
  "external_action",
  "table_prepare",
  "table_review_result",
  "document_prepare",
  "document_merge",
  "output",
] as const;

export type WorkflowV2NodeType = (typeof WORKFLOW_V2_NODE_TYPES)[number];

export type WorkflowV2ValueRef =
  | { scope: "node"; node_id: string; output_key: string; path: Array<string | number> }
  | { scope: "iteration"; output_key: "item" | "index"; path: Array<string | number> };

export type WorkflowV2ErrorPolicy = { mode: "stop" | "retry_then_stop"; max_attempts: number };

export type WorkflowV2Node = {
  id: string;
  type: WorkflowV2NodeType;
  node_version: number;
  label: string;
  position: { x: number; y: number };
  config: Record<string, unknown>;
  error_policy: WorkflowV2ErrorPolicy;
};

export type WorkflowV2Edge = {
  id: string;
  source: string;
  source_port: string;
  target: string;
  target_port: typeof CONTROL_PORT;
};

export type WorkflowV2Definition = {
  format: typeof WORKFLOW_V2_FORMAT;
  schema_version: typeof WORKFLOW_V2_SCHEMA_VERSION;
  nodes: WorkflowV2Node[];
  edges: WorkflowV2Edge[];
  /** Host-minted at Apply / freeze time. The canvas never authors it. */
  frozen_dependencies: Record<string, unknown> | null;
};

export type WorkflowV2Catalog = {
  raw: WorkflowV2NodeCatalog;
  byType: Map<string, WorkflowV2NodeCatalogEntry>;
  limits: Record<string, number>;
};

export function buildCatalogIndex(raw: WorkflowV2NodeCatalog): WorkflowV2Catalog {
  return {
    raw,
    byType: new Map(raw.nodes.map((node) => [node.type, node])),
    limits: raw.graph_limits ?? {},
  };
}

export function isWorkflowV2Definition(raw: unknown): boolean {
  return Boolean(
    raw
    && typeof raw === "object"
    && (raw as Record<string, unknown>).format === WORKFLOW_V2_FORMAT,
  );
}

function coercePosition(raw: unknown): { x: number; y: number } {
  if (raw && typeof raw === "object") {
    const value = raw as Record<string, unknown>;
    return { x: Number(value.x ?? 0) || 0, y: Number(value.y ?? 0) || 0 };
  }
  return { x: 0, y: 0 };
}

function coerceErrorPolicy(raw: unknown): WorkflowV2ErrorPolicy {
  const value = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const mode = value.mode === "retry_then_stop" ? "retry_then_stop" : "stop";
  const attempts = Number(value.max_attempts ?? 1);
  return { mode, max_attempts: Number.isFinite(attempts) ? Math.min(3, Math.max(1, Math.trunc(attempts))) : 1 };
}

function coerceNode(raw: unknown): WorkflowV2Node | null {
  if (!raw || typeof raw !== "object") return null;
  const value = raw as Record<string, unknown>;
  const id = typeof value.id === "string" ? value.id : "";
  const type = typeof value.type === "string" ? value.type : "";
  if (!id || !(WORKFLOW_V2_NODE_TYPES as readonly string[]).includes(type)) return null;
  return {
    id,
    type: type as WorkflowV2NodeType,
    node_version: Number(value.node_version ?? 1) || 1,
    label: typeof value.label === "string" ? value.label : "",
    position: coercePosition(value.position),
    config: value.config && typeof value.config === "object" ? { ...(value.config as Record<string, unknown>) } : {},
    error_policy: coerceErrorPolicy(value.error_policy),
  };
}

export function normalizeWorkflowV2Definition(raw: unknown): WorkflowV2Definition | null {
  if (!isWorkflowV2Definition(raw)) return null;
  const value = raw as Record<string, unknown>;
  const nodes = Array.isArray(value.nodes)
    ? value.nodes.map(coerceNode).filter((node): node is WorkflowV2Node => node !== null)
    : [];
  const ids = new Set(nodes.map((node) => node.id));
  const edges = Array.isArray(value.edges)
    ? value.edges.flatMap((item) => {
      if (!item || typeof item !== "object") return [];
      const edge = item as Record<string, unknown>;
      const source = typeof edge.source === "string" ? edge.source : "";
      const target = typeof edge.target === "string" ? edge.target : "";
      if (!ids.has(source) || !ids.has(target)) return [];
      const sourcePort = typeof edge.source_port === "string" && edge.source_port ? edge.source_port : DEFAULT_OUTPUT_PORT;
      return [{
        id: typeof edge.id === "string" && edge.id ? edge.id : `${source}__${sourcePort}__${target}`,
        source,
        source_port: sourcePort,
        target,
        target_port: CONTROL_PORT,
      }];
    })
    : [];
  return {
    format: WORKFLOW_V2_FORMAT,
    schema_version: WORKFLOW_V2_SCHEMA_VERSION,
    nodes,
    edges,
    frozen_dependencies:
      value.frozen_dependencies && typeof value.frozen_dependencies === "object"
        ? (value.frozen_dependencies as Record<string, unknown>)
        : null,
  };
}

/**
 * What the canvas sends back.
 *
 * `frozen_dependencies` is stripped on purpose: the frozen manifest is minted
 * by the host at Apply / freeze time, and a client that echoed it back would be
 * claiming dependencies it cannot prove.
 */
export function serializeWorkflowV2Definition(definition: WorkflowV2Definition): Record<string, unknown> {
  return {
    format: WORKFLOW_V2_FORMAT,
    schema_version: WORKFLOW_V2_SCHEMA_VERSION,
    nodes: definition.nodes.map((node) => ({
      id: node.id,
      type: node.type,
      node_version: node.node_version,
      label: node.label,
      position: { x: Math.round(node.position.x), y: Math.round(node.position.y) },
      config: node.config,
      error_policy: node.error_policy,
    })),
    edges: definition.edges.map((edge) => ({
      id: edge.id,
      source: edge.source,
      source_port: edge.source_port,
      target: edge.target,
      target_port: CONTROL_PORT,
    })),
    frozen_dependencies: null,
  };
}

// --- ports ------------------------------------------------------------------

export type SourcePort = { port: string; label: string };

/** Case labels are business copy the author wrote; ports are host vocabulary. */
export function sourcePorts(node: WorkflowV2Node, catalog: WorkflowV2Catalog): SourcePort[] {
  const entry = catalog.byType.get(node.type);
  if (!entry) return [];
  if (node.type === "condition") {
    const cases = Array.isArray(node.config.cases) ? (node.config.cases as Array<Record<string, unknown>>) : [];
    const ports = cases
      .filter((item) => typeof item?.case_id === "string" && item.case_id)
      .map((item) => ({
        port: `${CASE_PORT_PREFIX}${String(item.case_id)}`,
        label: String(item.label || item.case_id),
      }));
    return [...ports, { port: ELSE_OUTPUT_PORT, label: String(node.config.else_label || "其他情况") }];
  }
  return entry.output_ports.map((port) => ({ port, label: "" }));
}

export function isValidSourcePort(node: WorkflowV2Node, catalog: WorkflowV2Catalog, port: string): boolean {
  return sourcePorts(node, catalog).some((item) => item.port === port);
}

// --- graph helpers ----------------------------------------------------------

export function outgoingEdges(definition: WorkflowV2Definition, nodeId: string): WorkflowV2Edge[] {
  return definition.edges.filter((edge) => edge.source === nodeId);
}

export function incomingEdges(definition: WorkflowV2Definition, nodeId: string): WorkflowV2Edge[] {
  return definition.edges.filter((edge) => edge.target === nodeId);
}

function reachableFrom(definition: WorkflowV2Definition, startIds: string[]): Set<string> {
  const seen = new Set<string>();
  const stack = [...startIds];
  while (stack.length) {
    const current = stack.pop() as string;
    if (seen.has(current)) continue;
    seen.add(current);
    for (const edge of outgoingEdges(definition, current)) stack.push(edge.target);
  }
  return seen;
}

/** Stable topological order. Canvas coordinates never define execution order. */
export function orderedWorkflowV2Nodes(definition: WorkflowV2Definition): WorkflowV2Node[] {
  const index = new Map(definition.nodes.map((node, position) => [node.id, position]));
  const indegree = new Map(definition.nodes.map((node) => [node.id, 0]));
  for (const edge of definition.edges) {
    indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1);
  }
  const queue = definition.nodes.filter((node) => (indegree.get(node.id) ?? 0) === 0);
  const result: WorkflowV2Node[] = [];
  while (queue.length) {
    queue.sort((left, right) => (index.get(left.id) ?? 0) - (index.get(right.id) ?? 0));
    const current = queue.shift() as WorkflowV2Node;
    result.push(current);
    for (const edge of outgoingEdges(definition, current.id)) {
      const next = (indegree.get(edge.target) ?? 0) - 1;
      indegree.set(edge.target, next);
      if (next === 0) {
        const node = definition.nodes.find((item) => item.id === edge.target);
        if (node) queue.push(node);
      }
    }
  }
  return result;
}

// --- connection rules -------------------------------------------------------

export type ConnectCheck = { ok: boolean; reason?: string };

/** merge 的入口上限来自逐节点合同 §2.9（2–10 个 inputs）。 */
export const MAX_MERGE_INPUTS = 10;

/**
 * The immediate checks the frozen editor must apply *before* a save.
 *
 * `merge` is the only ordinary top-level node allowed several control
 * upstreams — that is the whole reason the node type exists, and letting the
 * canvas draw a second upstream anywhere else would produce a graph the server
 * always rejects.
 */
export function canConnectWorkflowV2(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  connection: { source: string; source_port: string; target: string },
): ConnectCheck {
  const source = definition.nodes.find((node) => node.id === connection.source);
  const target = definition.nodes.find((node) => node.id === connection.target);
  if (!source || !target) return { ok: false, reason: "请选择两个存在的步骤" };
  if (source.id === target.id) return { ok: false, reason: "一个步骤不能连接到自己" };
  if (target.type === "start_input") return { ok: false, reason: "开始步骤不能有上一步" };
  if (source.type === "output") return { ok: false, reason: "输出步骤不能再连接下一步" };
  if (!isValidSourcePort(source, catalog, connection.source_port)) {
    return {
      ok: false,
      reason: source.type === "condition"
        ? "条件步骤只能从它自己的分支出口连线"
        : "这个步骤没有这个出口",
    };
  }
  if (definition.edges.some((edge) =>
    edge.source === connection.source
    && edge.target === connection.target
    && edge.source_port === connection.source_port)) {
    return { ok: false, reason: "这条流转已经存在" };
  }
  if (source.type !== "condition" && outgoingEdges(definition, source.id).some((edge) => edge.source_port === connection.source_port)) {
    return { ok: false, reason: "这个步骤已经有下一步了" };
  }
  if (source.type === "condition" && outgoingEdges(definition, source.id).some((edge) => edge.source_port === connection.source_port)) {
    return { ok: false, reason: "这个分支已经连接到某一步了" };
  }
  if (target.type !== "merge" && incomingEdges(definition, target.id).length >= 1) {
    return { ok: false, reason: "只有「汇总分支」步骤可以接收多条流转，请先加入一个汇总分支步骤" };
  }
  if (target.type === "merge" && incomingEdges(definition, target.id).length >= MAX_MERGE_INPUTS) {
    return { ok: false, reason: `汇总分支最多接收 ${MAX_MERGE_INPUTS} 条流转` };
  }
  if (reachableFrom(definition, [connection.target]).has(connection.source)) {
    return { ok: false, reason: "这条流转会让流程绕回去，形成循环" };
  }
  if (definition.edges.length >= (catalog.limits.max_edges ?? 40)) {
    return { ok: false, reason: `一个流程最多 ${catalog.limits.max_edges ?? 40} 条流转` };
  }
  return { ok: true };
}

export function canAddNode(definition: WorkflowV2Definition, catalog: WorkflowV2Catalog, type: WorkflowV2NodeType): ConnectCheck {
  const selected = catalog.byType.get(type);
  if (!selected || selected.available === false || selected.selectable === false) return { ok: false, reason: "该步骤当前不可选择" };
  const maxNodes = catalog.limits.max_nodes ?? 20;
  if (definition.nodes.length >= maxNodes) return { ok: false, reason: `一个流程最多 ${maxNodes} 个步骤` };
  if (type === "start_input") return { ok: false, reason: "一个流程只能有一个开始步骤" };
  if (type === "output" && definition.nodes.some((node) => node.type === "output")) {
    return { ok: false, reason: "一个流程只能有一个输出步骤" };
  }
  return { ok: true };
}

// --- output fields (variable picker) ----------------------------------------

export type OutputField = {
  key: string;
  type: string;
  nullable: boolean;
  /**
   * What this result is called in business language.
   *
   * Never derived here from the key: it comes from the host catalog, or — for
   * outputs whose shape follows the author's own configuration — from the label
   * the author themselves wrote. Inventing one in the browser would create a
   * second node vocabulary that drifts from the platform's.
   */
  label: string;
};

const START_TYPE_FALLBACK = "text";

/** The host's business name for one output key. */
export function outputKeyLabel(catalog: WorkflowV2Catalog, key: string): string {
  for (const entry of catalog.byType.values()) {
    const named = entry.output_key_labels?.[key];
    if (named) return named;
    const declared = entry.output_schema.find((field) => field.key === key)?.user_label;
    if (declared) return declared;
  }
  return "结果";
}

/**
 * Public outputs of one node, derived exactly as the backend's
 * `output_resolution` describes. A resolution this client does not understand
 * yields no fields rather than a guessed one.
 */
export function nodeOutputFields(node: WorkflowV2Node, catalog: WorkflowV2Catalog): OutputField[] {
  const entry = catalog.byType.get(node.type);
  if (!entry) return [];
  const named = (key: string) => entry.output_key_labels?.[key] ?? outputKeyLabel(catalog, key);
  const derived = (key: string, type: string, nullable: boolean): OutputField => ({
    key, type, nullable, label: named(key),
  });
  const staticFields = entry.output_schema.map((field) => ({
    key: field.key,
    type: field.type,
    nullable: Boolean(field.nullable),
    label: field.user_label ?? named(field.key),
  }));
  switch (entry.output_resolution) {
    case "static":
      return staticFields;
    case "start_fields": {
      const fields = Array.isArray(node.config.fields) ? (node.config.fields as Array<Record<string, unknown>>) : [];
      return fields
        .filter((field) => typeof field?.key === "string" && field.key)
        .map((field) => ({
          key: String(field.key),
          type: String(field.type || START_TYPE_FALLBACK),
          nullable: !field.required,
          // The author wrote this label themselves; it is the most meaningful
          // name this result has, and it is not an internal identifier.
          label: String(field.label || "").trim() || named(String(field.key)),
        }));
    }
    case "extract_mode":
      return node.config.input_mode === "list"
        ? [derived("items", "list<object>", false)]
        : [derived("text", "text", false), derived("metadata", "object", false)];
    case "llm_mode": {
      const mode = (node.config.output as Record<string, unknown> | undefined)?.mode;
      return [
        mode === "object" ? derived("object", "object", false) : derived("text", "text", false),
        derived("used_source_refs", "list<text>", false),
      ];
    }
    case "list_element":
      return [
        derived("items", "list<unknown>", false),
        derived("first", "unknown", true),
        derived("last", "unknown", true),
        derived("count", "number", false),
      ];
    case "merge_mode":
      return node.config.mode === "wait_all"
        ? [derived("values", "object", false)]
        : [derived("selected_key", "text", false), derived("value", "unknown", false)];
    case "iteration_element":
      return [
        derived("items", "list<unknown>", false),
        derived("item_statuses", "list<object>", false),
        derived("count", "number", false),
      ];
    default:
      return staticFields;
  }
}

export type ValueRefOption = {
  nodeId: string;
  nodeLabel: string;
  outputKey: string;
  /** Business name for this result. What the picker shows; `outputKey` is not. */
  outputLabel: string;
  type: string;
  nullable: boolean;
};

/** Only topological upstream nodes may be referenced. */
export function upstreamNodeIds(definition: WorkflowV2Definition, nodeId: string): string[] {
  const upstream = new Set<string>();
  const stack = incomingEdges(definition, nodeId).map((edge) => edge.source);
  while (stack.length) {
    const current = stack.pop() as string;
    if (upstream.has(current)) continue;
    upstream.add(current);
    for (const edge of incomingEdges(definition, current)) stack.push(edge.source);
  }
  return [...upstream];
}

export function availableValueRefs(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  nodeId: string,
): ValueRefOption[] {
  const upstream = new Set(upstreamNodeIds(definition, nodeId));
  const order = new Map(orderedWorkflowV2Nodes(definition).map((node, index) => [node.id, index]));
  return definition.nodes
    .filter((node) => upstream.has(node.id))
    .sort((left, right) => (order.get(left.id) ?? 0) - (order.get(right.id) ?? 0))
    .flatMap((node) =>
      nodeOutputFields(node, catalog).map((field) => ({
        nodeId: node.id,
        nodeLabel: nodeLabel(node, catalog),
        outputKey: field.key,
        outputLabel: field.label,
        type: field.type,
        nullable: field.nullable,
      })));
}

export function nodeLabel(node: WorkflowV2Node, catalog: WorkflowV2Catalog): string {
  return node.label || catalog.byType.get(node.type)?.user_label || "步骤";
}

// --- iteration body ---------------------------------------------------------

export type IterationBody = {
  nodes: WorkflowV2Node[];
  edges: WorkflowV2Edge[];
  output_ref: WorkflowV2ValueRef | null;
};

export function readIterationBody(node: WorkflowV2Node): IterationBody {
  const body = (node.config.body && typeof node.config.body === "object"
    ? node.config.body
    : {}) as Record<string, unknown>;
  const nodes = Array.isArray(body.nodes)
    ? body.nodes.map(coerceNode).filter((item): item is WorkflowV2Node => item !== null)
    : [];
  const ids = new Set(nodes.map((item) => item.id));
  const edges = Array.isArray(body.edges)
    ? body.edges.flatMap((item) => {
      if (!item || typeof item !== "object") return [];
      const edge = item as Record<string, unknown>;
      const source = typeof edge.source === "string" ? edge.source : "";
      const target = typeof edge.target === "string" ? edge.target : "";
      if (!ids.has(source) || !ids.has(target)) return [];
      const sourcePort = typeof edge.source_port === "string" && edge.source_port ? edge.source_port : DEFAULT_OUTPUT_PORT;
      return [{
        id: typeof edge.id === "string" && edge.id ? edge.id : `${source}__${sourcePort}__${target}`,
        source,
        source_port: sourcePort,
        target,
        target_port: CONTROL_PORT,
      }];
    })
    : [];
  const outputRef = body.output_ref && typeof body.output_ref === "object"
    ? (body.output_ref as WorkflowV2ValueRef)
    : null;
  return { nodes, edges, output_ref: outputRef };
}

/** Types a 逐项处理 sub-canvas may never contain. */
export const ITERATION_FORBIDDEN_TYPES: WorkflowV2NodeType[] = ["start_input", "output", "iteration", "table_prepare", "document_prepare", "document_merge"];

export function canAddIterationBodyNode(
  body: IterationBody,
  catalog: WorkflowV2Catalog,
  type: WorkflowV2NodeType,
): ConnectCheck {
  if (ITERATION_FORBIDDEN_TYPES.includes(type)) {
    return {
      ok: false,
      reason: type === "iteration"
        ? "逐项处理里不能再放一个逐项处理"
        : "逐项处理里不能放开始或输出步骤",
    };
  }
  const selected = catalog.byType.get(type);
  if (!selected || selected.available === false || selected.selectable === false) return { ok: false, reason: "该步骤当前不可选择" };
  const max = catalog.limits.max_iteration_body_nodes ?? 10;
  if (body.nodes.length >= max) return { ok: false, reason: `逐项处理最多 ${max} 个内部步骤` };
  return { ok: true };
}

/** A catalog restricted to the types a 逐项处理 sub-canvas may offer. */
export function iterationCatalog(catalog: WorkflowV2Catalog): WorkflowV2Catalog {
  const nodes = catalog.raw.nodes.filter(
    (node) => !ITERATION_FORBIDDEN_TYPES.includes(node.type as WorkflowV2NodeType),
  );
  return {
    raw: { ...catalog.raw, nodes },
    byType: new Map(nodes.map((node) => [node.type, node])),
    limits: catalog.limits,
  };
}

export function writeIterationBody(node: WorkflowV2Node, body: IterationBody): WorkflowV2Node {
  return {
    ...node,
    config: {
      ...node.config,
      body: {
        nodes: body.nodes,
        edges: body.edges,
        output_ref: body.output_ref,
      },
    },
  };
}

/**
 * Structural checks for one iteration body.
 *
 * The body is a DAG in its own right: at least one step, at most the frozen
 * limit, no nesting, and every step must reach the step whose result the
 * iteration returns.
 */
export function validateIterationBody(
  body: IterationBody,
  catalog: WorkflowV2Catalog,
): CanvasIssue[] {
  const issues: CanvasIssue[] = [];
  const max = catalog.limits.max_iteration_body_nodes ?? 10;
  if (body.nodes.length === 0) issues.push({ message: "逐项处理至少需要一个内部步骤" });
  if (body.nodes.length > max) issues.push({ message: `逐项处理最多 ${max} 个内部步骤` });
  for (const node of body.nodes) {
    if (ITERATION_FORBIDDEN_TYPES.includes(node.type)) {
      issues.push({ message: `逐项处理里不能放「${nodeLabel(node, catalog)}」`, nodeId: node.id });
    }
  }
  const sub: WorkflowV2Definition = {
    format: WORKFLOW_V2_FORMAT,
    schema_version: WORKFLOW_V2_SCHEMA_VERSION,
    nodes: body.nodes,
    edges: body.edges,
    frozen_dependencies: null,
  };
  if (orderedWorkflowV2Nodes(sub).length !== body.nodes.length) {
    issues.push({ message: "逐项处理内部不能出现循环" });
  }
  const outputOwner = body.output_ref && body.output_ref.scope === "node" ? body.output_ref.node_id : "";
  if (!outputOwner) {
    issues.push({ message: "请选择逐项处理每一项要返回的内容" });
  } else if (body.nodes.length) {
    const reaching = new Set<string>();
    const stack = [outputOwner];
    while (stack.length) {
      const current = stack.pop() as string;
      if (reaching.has(current)) continue;
      reaching.add(current);
      for (const edge of sub.edges.filter((item) => item.target === current)) stack.push(edge.source);
    }
    if (reaching.size !== body.nodes.length) {
      issues.push({ message: "逐项处理内部的每一步最终都必须到达返回内容的那一步" });
    }
  }
  return issues;
}

// --- structural checks the canvas runs before saving ------------------------

export type CanvasIssue = { message: string; nodeId?: string };

export function validateWorkflowV2ForCanvas(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
): CanvasIssue[] {
  const issues: CanvasIssue[] = [];
  const maxNodes = catalog.limits.max_nodes ?? 20;
  const maxEdges = catalog.limits.max_edges ?? 40;
  if (definition.nodes.length > maxNodes) issues.push({ message: `一个流程最多 ${maxNodes} 个步骤` });
  if (definition.edges.length > maxEdges) issues.push({ message: `一个流程最多 ${maxEdges} 条流转` });

  const ids = new Set<string>();
  for (const node of definition.nodes) {
    if (ids.has(node.id)) issues.push({ message: `步骤「${nodeLabel(node, catalog)}」重复`, nodeId: node.id });
    ids.add(node.id);
    if (!catalog.byType.get(node.type)) {
      issues.push({ message: `步骤「${nodeLabel(node, catalog)}」当前版本无法编辑`, nodeId: node.id });
    }
  }

  const starts = definition.nodes.filter((node) => node.type === "start_input");
  const outputs = definition.nodes.filter((node) => node.type === "output");
  if (starts.length !== 1) issues.push({ message: "流程必须有且只有一个开始步骤" });
  if (outputs.length !== 1) issues.push({ message: "流程必须有且只有一个输出步骤" });

  for (const node of definition.nodes) {
    const incoming = incomingEdges(definition, node.id);
    const outgoing = outgoingEdges(definition, node.id);
    if (node.type === "start_input" && incoming.length > 0) {
      issues.push({ message: "开始步骤不能有上一步", nodeId: node.id });
    }
    if (node.type === "output" && outgoing.length > 0) {
      issues.push({ message: "输出步骤不能再连接下一步", nodeId: node.id });
    }
    if (node.type !== "start_input" && incoming.length === 0) {
      issues.push({ message: `步骤「${nodeLabel(node, catalog)}」还没有上一步`, nodeId: node.id });
    }
    if (node.type !== "output" && outgoing.length === 0) {
      issues.push({ message: `步骤「${nodeLabel(node, catalog)}」还没有下一步`, nodeId: node.id });
    }
    if (node.type !== "merge" && incoming.length > 1) {
      issues.push({
        message: `只有「汇总分支」步骤可以接收多条流转，「${nodeLabel(node, catalog)}」接收了 ${incoming.length} 条`,
        nodeId: node.id,
      });
    }
    if (node.type === "condition") {
      const ports = sourcePorts(node, catalog);
      for (const port of ports) {
        if (!outgoing.some((edge) => edge.source_port === port.port)) {
          issues.push({ message: `条件步骤「${nodeLabel(node, catalog)}」的分支「${port.label}」还没有去向`, nodeId: node.id });
        }
      }
    }
    for (const edge of outgoing) {
      if (!isValidSourcePort(node, catalog, edge.source_port)) {
        issues.push({ message: `步骤「${nodeLabel(node, catalog)}」有一条流转指向了不存在的分支`, nodeId: node.id });
      }
    }
  }

  const ordered = orderedWorkflowV2Nodes(definition);
  if (ordered.length !== definition.nodes.length) issues.push({ message: "流程不能出现循环" });
  if (starts.length === 1) {
    const reachable = reachableFrom(definition, [starts[0].id]);
    if (reachable.size !== definition.nodes.length) issues.push({ message: "每个步骤都必须能从开始步骤到达" });
  }
  if (outputs.length === 1) {
    const reaching = new Set<string>();
    const stack = [outputs[0].id];
    while (stack.length) {
      const current = stack.pop() as string;
      if (reaching.has(current)) continue;
      reaching.add(current);
      for (const edge of incomingEdges(definition, current)) stack.push(edge.source);
    }
    if (reaching.size !== definition.nodes.length) issues.push({ message: "每个步骤最终都必须到达输出步骤" });
  }

  const seen = new Set<string>();
  return issues.filter((issue) => {
    const key = `${issue.nodeId ?? ""}|${issue.message}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

// --- business projection ----------------------------------------------------

export type BusinessStep =
  | { kind: "step"; node: WorkflowV2Node }
  | { kind: "iteration"; node: WorkflowV2Node; body: IterationBody }
  | {
    kind: "branch";
    node: WorkflowV2Node;
    branches: Array<{ port: string; label: string; steps: BusinessStep[]; targetNodeId: string | null }>;
    joinNodeId: string | null;
  }
  | {
    kind: "parallel";
    node: WorkflowV2Node;
    lanes: Array<{ port: string; steps: BusinessStep[] }>;
    joinNodeId: string | null;
  };

export type BusinessProjection = {
  steps: BusinessStep[];
  /** True when the真实拓扑 cannot be shown faithfully as ordered steps. */
  complex: boolean;
  complexReason: string | null;
  /** Ids that the projection could not place; never hidden, always reported. */
  unplacedNodeIds: string[];
};

const COMPLEX_PARALLEL = "这个流程有并行的分支，业务视图只能显示概要，请切换到高级画布精确编辑";
const COMPLEX_NO_JOIN = "这个流程的分支没有汇合到同一步，业务视图只能显示概要，请切换到高级画布精确编辑";
const COMPLEX_UNPLACED = "这个流程的结构比较复杂，业务视图只能显示概要，请切换到高级画布精确编辑";

/**
 * Ordered business steps for the default view.
 *
 * The rule the freeze cares about is negative: never fake a complex graph as a
 * linear list. When a fan-out does not reconverge, or a node cannot be placed,
 * the projection says so and points at the advanced canvas — it never drops the
 * structure.
 */
export function projectBusinessView(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
): BusinessProjection {
  const nodeById = new Map(definition.nodes.map((node) => [node.id, node]));
  const order = new Map(orderedWorkflowV2Nodes(definition).map((node, index) => [node.id, index]));
  const placed = new Set<string>();
  let complex = false;
  let complexReason: string | null = null;

  function flag(reason: string) {
    complex = true;
    complexReason = complexReason ?? reason;
  }

  function findJoin(nodeId: string): string | null {
    const branches = outgoingEdges(definition, nodeId);
    if (branches.length < 2) return null;
    const reachSets = branches.map((edge) => reachableFrom(definition, [edge.target]));
    const shared = [...reachSets[0]].filter((candidate) => reachSets.every((set) => set.has(candidate)));
    if (shared.length === 0) return null;
    shared.sort((left, right) => (order.get(left) ?? 0) - (order.get(right) ?? 0));
    return shared[0];
  }

  function walk(startId: string | null, stopAt: string | null, guard: Set<string>): BusinessStep[] {
    const steps: BusinessStep[] = [];
    let current: string | null = startId;
    while (current && current !== stopAt) {
      if (guard.has(current)) {
        flag(COMPLEX_UNPLACED);
        break;
      }
      guard.add(current);
      const node = nodeById.get(current);
      if (!node) break;
      placed.add(node.id);
      const outgoing = outgoingEdges(definition, node.id);
      if (node.type === "condition") {
        const join = findJoin(node.id);
        if (!join) flag(COMPLEX_NO_JOIN);
        const branches = sourcePorts(node, catalog).map((port) => {
          const edge = outgoing.find((item) => item.source_port === port.port);
          return {
            port: port.port,
            label: port.label,
            targetNodeId: edge?.target ?? null,
            steps: edge ? walk(edge.target, join, new Set(guard)) : [],
          };
        });
        for (const branch of branches) markPlaced(branch.steps);
        steps.push({ kind: "branch", node, joinNodeId: join, branches });
        current = join;
        continue;
      }
      if (outgoing.length > 1) {
        const join = findJoin(node.id);
        if (!join) flag(COMPLEX_NO_JOIN);
        flag(COMPLEX_PARALLEL);
        const lanes = outgoing.map((edge) => ({
          port: edge.source_port,
          steps: walk(edge.target, join, new Set(guard)),
        }));
        for (const lane of lanes) markPlaced(lane.steps);
        steps.push({ kind: "parallel", node, lanes, joinNodeId: join });
        current = join;
        continue;
      }
      steps.push(
        node.type === "iteration"
          ? { kind: "iteration", node, body: readIterationBody(node) }
          : { kind: "step", node },
      );
      current = outgoing[0]?.target ?? null;
    }
    return steps;
  }

  function markPlaced(steps: BusinessStep[]) {
    for (const step of steps) {
      placed.add(step.node.id);
      if (step.kind === "branch") for (const branch of step.branches) markPlaced(branch.steps);
      if (step.kind === "parallel") for (const lane of step.lanes) markPlaced(lane.steps);
    }
  }

  const start = definition.nodes.find((node) => node.type === "start_input");
  const steps = start ? walk(start.id, null, new Set()) : [];
  markPlaced(steps);
  const unplacedNodeIds = definition.nodes.filter((node) => !placed.has(node.id)).map((node) => node.id);
  if (unplacedNodeIds.length) flag(COMPLEX_UNPLACED);
  if (!start && definition.nodes.length) flag(COMPLEX_UNPLACED);
  return { steps, complex, complexReason, unplacedNodeIds };
}

/** Flat, numbered list used for step numbering in the business view. */
export function flattenBusinessSteps(steps: BusinessStep[]): WorkflowV2Node[] {
  const flat: WorkflowV2Node[] = [];
  for (const step of steps) {
    flat.push(step.node);
    if (step.kind === "branch") for (const branch of step.branches) flat.push(...flattenBusinessSteps(branch.steps));
    if (step.kind === "parallel") for (const lane of step.lanes) flat.push(...flattenBusinessSteps(lane.steps));
  }
  return flat;
}

// --- starter ----------------------------------------------------------------

/**
 * The smallest legal V2 graph.
 *
 * Ids are client-side handles only for a draft that has never been saved; the
 * host regenerates and validates every id when the definition is applied.
 */
/**
 * Where the browser draws a step whose stored position cannot be used.
 *
 * These match the host's own layout constants (`_LAYOUT_*` in
 * `general_authoring_agent_service.py`) so a flow the host just laid out and a
 * legacy flow the browser has to lay out look the same. Kept as plain
 * arithmetic: the only properties that matter are "no two steps share a point"
 * and "a legal graph stays inside one viewport".
 */
const DISPLAY_ORIGIN_X = 120;
const DISPLAY_ORIGIN_Y = 120;
const DISPLAY_COLUMN_GAP = 320;
const DISPLAY_ROW_GAP = 200;
const DISPLAY_COLUMNS = 4;

/**
 * The position each step should be drawn at.
 *
 * Every natural-language step used to be persisted at `{x: 0, y: 0}`, so a
 * generated flow opened as one node stacked on the others — three steps at the
 * same pixel, no readable edges, nothing to drag apart. The host now assigns
 * real positions, but drafts and Versions created before that still carry the
 * old ones, and nothing migrates them.
 *
 * So the browser decides what to *draw*: stored positions are used whenever they
 * are usable, and replaced by a deterministic grid when they are not. This
 * changes no stored data. If the author then drags a step, the ordinary
 * layout-only save persists what they see — the same contract as before.
 */
export function displayNodePositions(
  definition: WorkflowV2Definition,
): Map<string, { x: number; y: number }> {
  const nodes = definition.nodes ?? [];
  const stored = nodes.map((node) => ({
    id: node.id,
    x: Number(node.position?.x ?? 0),
    y: Number(node.position?.y ?? 0),
  }));
  const usable =
    stored.length > 0 &&
    stored.every((item) => Number.isFinite(item.x) && Number.isFinite(item.y)) &&
    new Set(stored.map((item) => `${item.x}:${item.y}`)).size === stored.length;
  if (usable) {
    return new Map(stored.map((item) => [item.id, { x: item.x, y: item.y }]));
  }
  // Laid out in reading order where the topology gives one, so the fallback
  // matches the step list the user just read.
  const ordered = orderedWorkflowV2Nodes(definition);
  const seen = new Set(ordered.map((node) => node.id));
  const sequence = [...ordered, ...nodes.filter((node) => !seen.has(node.id))];
  return new Map(sequence.map((node, index) => [node.id, {
    x: DISPLAY_ORIGIN_X + (index % DISPLAY_COLUMNS) * DISPLAY_COLUMN_GAP,
    y: DISPLAY_ORIGIN_Y + Math.floor(index / DISPLAY_COLUMNS) * DISPLAY_ROW_GAP,
  }]));
}

export function createWorkflowV2Starter(): WorkflowV2Definition {
  return {
    format: WORKFLOW_V2_FORMAT,
    schema_version: WORKFLOW_V2_SCHEMA_VERSION,
    nodes: [
      {
        id: "start_1",
        type: "start_input",
        node_version: 1,
        label: "开始",
        position: { x: 120, y: 160 },
        config: { fields: [{ key: "question", label: "问题", type: "text", required: true, description: "" }] },
        error_policy: { mode: "stop", max_attempts: 1 },
      },
      {
        id: "output_1",
        type: "output",
        node_version: 1,
        label: "输出",
        position: { x: 560, y: 160 },
        config: {
          fields: [{
            key: "answer",
            label: "回答",
            value_ref: { scope: "node", node_id: "start_1", output_key: "question", path: [] },
            primary: true,
            nullable: false,
          }],
        },
        error_policy: { mode: "stop", max_attempts: 1 },
      },
    ],
    edges: [{
      id: "start_1__default__output_1",
      source: "start_1",
      source_port: DEFAULT_OUTPUT_PORT,
      target: "output_1",
      target_port: CONTROL_PORT,
    }],
    frozen_dependencies: null,
  };
}

let nodeCounter = 0;

export function createWorkflowV2Node(
  type: WorkflowV2NodeType,
  catalog: WorkflowV2Catalog,
  position: { x: number; y: number },
): WorkflowV2Node {
  nodeCounter += 1;
  const entry = catalog.byType.get(type);
  return {
    id: `${type}_${Date.now().toString(36)}_${nodeCounter}`,
    type,
    node_version: entry?.node_version ?? 1,
    label: entry?.user_label ?? "步骤",
    position,
    config: defaultConfigFor(type),
    error_policy: { mode: "stop", max_attempts: 1 },
  };
}

/**
 * Empty-but-shaped config for a freshly dropped step.
 *
 * Every value here is either the frozen contract's own default or an obviously
 * unset placeholder the inspector immediately asks the user to fill in. It is
 * never a guess about business intent.
 */
export function defaultConfigFor(type: WorkflowV2NodeType): Record<string, unknown> {
  switch (type) {
    case "start_input":
      return { fields: [{ key: "question", label: "问题", type: "text", required: true, description: "" }] };
    case "document_extract":
      return { file_ref: null, input_mode: "single" };
    case "grounded_structure_extract":
      return { file_ref: null, schema_ref: "clinical_facts_v1", scope: "custom", exact_only: true };
    case "knowledge_retrieval":
      return { query_ref: null, scope_refs: [] };
    case "llm":
      return {
        prompt_template: "",
        inputs: {},
        output: { mode: "text", json_schema: null },
        generation: { temperature: 0.2, max_tokens: 2048 },
      };
    case "document_prepare":
      return {};
    case "document_merge":
      return { items_ref: null };
    case "table_prepare":
      return {mode: 'user_table_review/v1', file_ref: null, mapping_ref: null};
    case "table_review_result":
      return {mode: 'user_table_review/v1', review_mode: 'call_skill', prescription_ref: null, result_ref: null,
        result_format: {conclusion_label: '总体结论', verdict_map: {合理: '合理', 不合理: '不合理', 需人工: '需人工'}}};
    case "template_transform":
      return { template: "", inputs: {} };
    case "list_operator":
      return { list_ref: null, slice: { offset: 0, limit: 50 } };
    case "skill":
      return { skill_id: "", input_mapping: {} };
    case "condition":
      return {
        left_ref: null,
        cases: [{ case_id: "case_1", label: "满足条件", operator: "equals", right: "" }],
        else_label: "其他情况",
      };
    case "merge":
      return { mode: "first_active", inputs: [] };
    case "iteration":
      return { items_ref: null, max_concurrency: 1, body: { nodes: [], edges: [], output_ref: null } };
    case "external_action":
      return { connection_id: "", operation_id: "", effect: "read", input_mapping: {} };
    case "output":
      return { fields: [{ key: "answer", label: "回答", value_ref: null, primary: true, nullable: false }] };
    default:
      return {};
  }
}
