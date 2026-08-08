/**
 * Safe reordering in the business view.
 *
 * The business view shows a real topology, so "move this step up" is an edge
 * rewrite, not an array shuffle. Only one shape is safe without asking the user
 * to redraw their flow: two adjacent steps on a plain linear stretch,
 * `P → A → B → N`, becoming `P → B → A → N`.
 *
 * Every other shape — a branch, a merge, a step with several ways in or out, or
 * a step whose configuration reads the other one's result — is refused with the
 * reason, because silently doing something else to the graph is worse than not
 * moving it.
 *
 * The rewritten edges go back through `canConnectWorkflowV2`, the same check
 * every canvas gesture passes, so a reorder can never persist a connection the
 * canvas itself would have rejected.
 */

import {
  canConnectWorkflowV2,
  CONTROL_PORT,
  incomingEdges,
  orderedWorkflowV2Nodes,
  outgoingEdges,
  type WorkflowV2Catalog,
  type WorkflowV2Definition,
  type WorkflowV2Edge,
  type WorkflowV2Node,
} from "./workflow-v2-definition";

export type ReorderResult =
  | { ok: true; definition: WorkflowV2Definition }
  | { ok: false; reason: string };

/** Every `{scope:"node", node_id}` reference inside one step's configuration. */
export function referencedNodeIds(node: WorkflowV2Node): Set<string> {
  const found = new Set<string>();
  const walk = (value: unknown): void => {
    if (Array.isArray(value)) {
      for (const item of value) walk(item);
      return;
    }
    if (!value || typeof value !== "object") return;
    const record = value as Record<string, unknown>;
    if (record.scope === "node" && typeof record.node_id === "string" && record.node_id) {
      found.add(record.node_id);
    }
    for (const item of Object.values(record)) walk(item);
  };
  walk(node.config);
  return found;
}

function singleEdge(edges: WorkflowV2Edge[]): WorkflowV2Edge | null {
  return edges.length === 1 ? edges[0] : null;
}

/**
 * Swap `nodeId` with the step immediately before (`direction = "up"`) or after
 * (`"down"`) it, or explain why that is not safe here.
 */
export function reorderBusinessStep(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  nodeId: string,
  direction: "up" | "down",
): ReorderResult {
  const node = definition.nodes.find((item) => item.id === nodeId);
  if (!node) return { ok: false, reason: "这一步已经不在流程里了" };

  const inEdge = singleEdge(incomingEdges(definition, nodeId));
  const outEdge = singleEdge(outgoingEdges(definition, nodeId));
  if (!inEdge || !outEdge) {
    return { ok: false, reason: "这一步有分支或多条流转，请在高级画布中调整顺序。" };
  }

  // `first` runs before `second` today; after the move they swap.
  const firstId = direction === "up" ? inEdge.source : nodeId;
  const secondId = direction === "up" ? nodeId : outEdge.target;
  const first = definition.nodes.find((item) => item.id === firstId);
  const second = definition.nodes.find((item) => item.id === secondId);
  if (!first || !second) return { ok: false, reason: "这一步已经到头了，不能再移动。" };
  if (first.type === "start_input" || second.type === "output") {
    return { ok: false, reason: "开始步骤和输出步骤的位置是固定的。" };
  }
  if (first.type === "condition" || second.type === "condition"
    || first.type === "merge" || second.type === "merge") {
    return { ok: false, reason: "条件步骤和汇总分支的位置会改变流程走向，请在高级画布中调整。" };
  }

  const between = definition.edges.filter(
    (edge) => edge.source === firstId && edge.target === secondId,
  );
  if (between.length !== 1) {
    return { ok: false, reason: "这两步之间不是简单的先后关系，请在高级画布中调整顺序。" };
  }
  const before = singleEdge(incomingEdges(definition, firstId));
  const after = singleEdge(outgoingEdges(definition, secondId));
  if (!before || !after) {
    return { ok: false, reason: "这一步有分支或多条流转，请在高级画布中调整顺序。" };
  }
  if (singleEdge(outgoingEdges(definition, firstId)) === null
    || singleEdge(incomingEdges(definition, secondId)) === null) {
    return { ok: false, reason: "这一步有分支或多条流转，请在高级画布中调整顺序。" };
  }

  if (referencedNodeIds(second).has(firstId)) {
    return {
      ok: false,
      reason: `「${second.label || secondId}」用到了「${first.label || firstId}」的结果，调换顺序后就取不到了。`,
    };
  }

  const rewritten: WorkflowV2Edge[] = definition.edges.map((edge) => {
    if (edge.id === before.id) return { ...edge, target: secondId };
    if (edge.id === between[0].id) return { ...edge, source: secondId, target: firstId, source_port: "default", target_port: CONTROL_PORT };
    if (edge.id === after.id) return { ...edge, source: firstId };
    return edge;
  });

  // Re-check each rewritten connection through the canvas's own gate, against a
  // definition that does not yet contain it.
  const next: WorkflowV2Definition = { ...definition, edges: rewritten };
  for (const edge of [before, between[0], after]) {
    const candidate = rewritten.find((item) => item.id === edge.id);
    if (!candidate) continue;
    const without: WorkflowV2Definition = {
      ...next,
      edges: rewritten.filter((item) => item.id !== candidate.id),
    };
    const check = canConnectWorkflowV2(without, catalog, {
      source: candidate.source,
      source_port: candidate.source_port,
      target: candidate.target,
    });
    if (!check.ok) return { ok: false, reason: check.reason ?? "调整顺序后的连线不合法。" };
  }
  return { ok: true, definition: next };
}

/**
 * Drop `nodeId` at `targetNodeId`'s position — the direct-drag gesture.
 *
 * Deliberately expressed as repeated adjacent swaps through
 * :func:`reorderBusinessStep` rather than as a second rewrite path: dragging
 * must not become a way to reach a graph the arrows would have refused. The
 * first step that cannot move safely stops the whole move and reports its own
 * reason, so a drag either lands exactly where the user dropped it or changes
 * nothing at all.
 */
export function moveBusinessStepTo(
  definition: WorkflowV2Definition,
  catalog: WorkflowV2Catalog,
  nodeId: string,
  targetNodeId: string,
): ReorderResult {
  if (nodeId === targetNodeId) return { ok: true, definition };
  const order = orderedWorkflowV2Nodes(definition).map((node) => node.id);
  const from = order.indexOf(nodeId);
  const to = order.indexOf(targetNodeId);
  if (from < 0 || to < 0) return { ok: false, reason: "这一步已经不在流程里了" };

  const direction = to < from ? "up" : "down";
  let current = definition;
  for (let moved = 0; moved < Math.abs(to - from); moved += 1) {
    const result = reorderBusinessStep(current, catalog, nodeId, direction);
    if (!result.ok) return result;
    current = result.definition;
  }
  return { ok: true, definition: current };
}
