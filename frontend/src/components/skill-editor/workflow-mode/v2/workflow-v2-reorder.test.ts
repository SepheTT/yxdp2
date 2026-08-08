/**
 * Reordering in the business view rewrites real connections, or refuses.
 */
import assert from "node:assert/strict";

import type { WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import {
  CONTROL_PORT,
  buildCatalogIndex,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";
import { referencedNodeIds, reorderBusinessStep } from "./workflow-v2-reorder";

const catalog = buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

function node(id: string, type: WorkflowV2NodeType, config: Record<string, unknown> = {}): WorkflowV2Node {
  return { id, type, node_version: 1, label: id, position: { x: 0, y: 0 }, config, error_policy: { mode: "stop", max_attempts: 1 } };
}
function edge(source: string, target: string, port = "default") {
  return { id: `${source}__${port}__${target}`, source, source_port: port, target, target_port: CONTROL_PORT as typeof CONTROL_PORT };
}

function linear(configA: Record<string, unknown> = {}, configB: Record<string, unknown> = {}): WorkflowV2Definition {
  return {
    format: "general_workflow_v2",
    schema_version: 1,
    nodes: [
      node("start", "start_input"),
      node("a", "llm", configA),
      node("b", "template_transform", configB),
      node("out", "output"),
    ],
    edges: [edge("start", "a"), edge("a", "b"), edge("b", "out")],
    frozen_dependencies: null,
  };
}

// --- a safe swap really rewrites the edges -----------------------------------
{
  const result = reorderBusinessStep(linear(), catalog, "b", "up");
  assert.equal(result.ok, true);
  if (!result.ok) throw new Error("unreachable");
  const pairs = result.definition.edges.map((item) => `${item.source}->${item.target}`).sort();
  assert.deepEqual(pairs, ["a->out", "b->a", "start->b"], "P→B→A→N");
  // Node identity is untouched: only connections moved.
  assert.deepEqual(result.definition.nodes.map((item) => item.id), ["start", "a", "b", "out"]);
}

// --- "down" on the earlier step is the same swap -----------------------------
{
  const up = reorderBusinessStep(linear(), catalog, "b", "up");
  const down = reorderBusinessStep(linear(), catalog, "a", "down");
  assert.equal(down.ok, true);
  if (!up.ok || !down.ok) throw new Error("unreachable");
  assert.deepEqual(
    down.definition.edges.map((item) => `${item.source}->${item.target}`).sort(),
    up.definition.edges.map((item) => `${item.source}->${item.target}`).sort(),
  );
}

// --- a data dependency blocks the swap with a reason -------------------------
{
  const definition = linear({}, { inputs: { text: { scope: "node", node_id: "a", output_key: "text" } } });
  const result = reorderBusinessStep(definition, catalog, "b", "up");
  assert.equal(result.ok, false);
  if (result.ok) throw new Error("unreachable");
  assert.match(result.reason, /用到了/);
  assert.ok(!result.reason.includes("node_id"), "the refusal must not leak an internal id name");
}

// --- the start and output steps do not move ----------------------------------
{
  const first = reorderBusinessStep(linear(), catalog, "a", "up");
  assert.equal(first.ok, false);
  const last = reorderBusinessStep(linear(), catalog, "b", "down");
  assert.equal(last.ok, false);
}

// --- branches and merges are refused, not silently linearised ----------------
{
  const branching: WorkflowV2Definition = {
    format: "general_workflow_v2",
    schema_version: 1,
    nodes: [
      node("start", "start_input"),
      node("cond", "condition"),
      node("x", "llm"),
      node("y", "llm"),
      node("join", "merge"),
      node("out", "output"),
    ],
    edges: [
      edge("start", "cond"),
      edge("cond", "x", "case:a"),
      edge("cond", "y", "else"),
      edge("x", "join"),
      edge("y", "join"),
      edge("join", "out"),
    ],
    frozen_dependencies: null,
  };
  const result = reorderBusinessStep(branching, catalog, "x", "down");
  assert.equal(result.ok, false);
  if (result.ok) throw new Error("unreachable");
  assert.match(result.reason, /高级画布/);
}

// --- reference scanning finds nested refs ------------------------------------
{
  const deep = node("n", "llm", {
    inputs: { a: { scope: "node", node_id: "src", output_key: "text" } },
    cases: [{ left_ref: { scope: "node", node_id: "other", output_key: "value" } }],
    unrelated: { scope: "iteration", output_key: "item" },
  });
  assert.deepEqual([...referencedNodeIds(deep)].sort(), ["other", "src"]);
}

console.log("workflow v2 reorder tests passed");
