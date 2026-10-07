import assert from "node:assert/strict";

import type { WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import {
  CONTROL_PORT,
  availableValueRefs,
  buildCatalogIndex,
  canAddIterationBodyNode,
  canAddNode,
  canConnectWorkflowV2,
  createWorkflowV2Starter,
  flattenBusinessSteps,
  isWorkflowV2Definition,
  iterationCatalog,
  normalizeWorkflowV2Definition,
  orderedWorkflowV2Nodes,
  projectBusinessView,
  readIterationBody,
  serializeWorkflowV2Definition,
  validateIterationBody,
  validateWorkflowV2ForCanvas,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";

const catalog = buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

function node(id: string, type: WorkflowV2NodeType, config: Record<string, unknown> = {}): WorkflowV2Node {
  return {
    id,
    type,
    node_version: 1,
    label: id,
    position: { x: 0, y: 0 },
    config,
    error_policy: { mode: "stop", max_attempts: 1 },
  };
}

function edge(source: string, target: string, port = "default") {
  return { id: `${source}__${port}__${target}`, source, source_port: port, target, target_port: CONTROL_PORT as typeof CONTROL_PORT };
}

function graph(nodes: WorkflowV2Node[], edges: ReturnType<typeof edge>[]): WorkflowV2Definition {
  return { format: "general_workflow_v2", schema_version: 1, nodes, edges, frozen_dependencies: null };
}

// --- normalize / serialize --------------------------------------------------
assert.equal(isWorkflowV2Definition({ format: "general_workflow_v2" }), true);
assert.equal(isWorkflowV2Definition({ format: "general_workflow_v1" }), false);
assert.equal(normalizeWorkflowV2Definition({ format: "general_workflow_v1" }), null);

const normalized = normalizeWorkflowV2Definition({
  format: "general_workflow_v2",
  nodes: [
    { id: "a", type: "start_input", config: { fields: [] } },
    { id: "bad", type: "not_a_type" },
    { id: "b", type: "output", config: { fields: [] } },
  ],
  edges: [
    { source: "a", target: "b" },
    { source: "a", target: "ghost" },
  ],
});
assert.ok(normalized);
assert.deepEqual(normalized?.nodes.map((item) => item.id), ["a", "b"], "unknown types are dropped, not guessed");
assert.equal(normalized?.edges.length, 1, "edges to missing steps are dropped");
assert.equal(normalized?.edges[0].target_port, CONTROL_PORT);

const starter = createWorkflowV2Starter();
assert.deepEqual(validateWorkflowV2ForCanvas(starter, catalog), [], "the starter graph is legal");
assert.equal((serializeWorkflowV2Definition(starter).nodes as unknown[]).length, 2);

// --- connect rules ----------------------------------------------------------
const linear = graph(
  [node("start", "start_input", { fields: [{ key: "q", label: "问题", type: "text", required: true }] }),
    node("llm", "llm"), node("out", "output", { fields: [] })],
  [edge("start", "llm"), edge("llm", "out")],
);

// Cycles.
assert.equal(canConnectWorkflowV2(linear, catalog, { source: "out", source_port: "default", target: "start" }).ok, false);
const cycleCheck = canConnectWorkflowV2(
  graph([node("a", "llm"), node("b", "llm")], [edge("a", "b")]),
  catalog,
  { source: "b", source_port: "default", target: "a" },
);
assert.equal(cycleCheck.ok, false);
assert.match(String(cycleCheck.reason), /循环/);

// start has no upstream; output has no downstream.
assert.equal(canConnectWorkflowV2(linear, catalog, { source: "llm", source_port: "default", target: "start" }).ok, false);
assert.equal(canConnectWorkflowV2(linear, catalog, { source: "out", source_port: "default", target: "llm" }).ok, false);

// Only merge may take a second control upstream.
const fanIn = graph(
  [node("a", "llm"), node("b", "llm"), node("c", "llm"), node("m", "merge")],
  [edge("a", "c")],
);
const illegalMerge = canConnectWorkflowV2(fanIn, catalog, { source: "b", source_port: "default", target: "c" });
assert.equal(illegalMerge.ok, false);
assert.match(String(illegalMerge.reason), /汇总分支/);
assert.equal(
  canConnectWorkflowV2(
    graph([node("a", "llm"), node("b", "llm"), node("m", "merge")], [edge("a", "m")]),
    catalog,
    { source: "b", source_port: "default", target: "m" },
  ).ok,
  true,
  "merge accepts a second upstream",
);

// One outgoing per ordinary port; a duplicate connection is refused.
assert.equal(canConnectWorkflowV2(linear, catalog, { source: "start", source_port: "default", target: "out" }).ok, false);
assert.equal(canConnectWorkflowV2(linear, catalog, { source: "start", source_port: "default", target: "llm" }).ok, false);

// Condition ports: only its own case ids plus else, never "default".
const condition = node("cond", "condition", {
  left_ref: null,
  cases: [{ case_id: "high", label: "高风险", operator: "equals", right: "high" }],
  else_label: "普通",
});
const branchGraph = graph([node("start", "start_input"), condition, node("x", "llm"), node("y", "llm")], [edge("start", "cond")]);
assert.equal(canConnectWorkflowV2(branchGraph, catalog, { source: "cond", source_port: "default", target: "x" }).ok, false);
assert.equal(canConnectWorkflowV2(branchGraph, catalog, { source: "cond", source_port: "case:high", target: "x" }).ok, true);
assert.equal(canConnectWorkflowV2(branchGraph, catalog, { source: "cond", source_port: "case:unknown", target: "x" }).ok, false);
assert.equal(canConnectWorkflowV2(branchGraph, catalog, { source: "cond", source_port: "else", target: "y" }).ok, true);

// Node limits.
assert.equal(canAddNode(starter, catalog, "start_input").ok, false, "only one start step");
assert.equal(canAddNode(starter, catalog, "output").ok, false, "only one output step");
assert.equal(canAddNode(starter, catalog, "template_transform").ok, true);
const full = graph(Array.from({ length: 20 }, (_, index) => node(`n${index}`, "llm")), []);
assert.equal(canAddNode(full, catalog, "llm").ok, false);

// --- structural validation --------------------------------------------------
const noOutput = graph([node("start", "start_input")], []);
assert.ok(validateWorkflowV2ForCanvas(noOutput, catalog).some((issue) => issue.message.includes("输出步骤")));
const unreachable = graph(
  [node("start", "start_input"), node("out", "output"), node("orphan", "llm")],
  [edge("start", "out")],
);
const unreachableIssues = validateWorkflowV2ForCanvas(unreachable, catalog).map((issue) => issue.message);
assert.ok(unreachableIssues.some((message) => message.includes("上一步")));
// A condition whose branch has no destination is reported by branch name.
const danglingBranch = graph(
  [node("start", "start_input"), condition, node("out", "output")],
  [edge("start", "cond"), edge("cond", "out", "case:high")],
);
assert.ok(
  validateWorkflowV2ForCanvas(danglingBranch, catalog).some((issue) => issue.message.includes("普通")),
  "the else branch is named by its business label",
);

// --- ordering ---------------------------------------------------------------
assert.deepEqual(orderedWorkflowV2Nodes(linear).map((item) => item.id), ["start", "llm", "out"]);

// --- value refs -------------------------------------------------------------
const refs = availableValueRefs(linear, catalog, "out");
assert.ok(refs.some((ref) => ref.nodeId === "start" && ref.outputKey === "q"), "start form fields become outputs");
assert.ok(refs.some((ref) => ref.nodeId === "llm" && ref.outputKey === "text"));
assert.equal(
  availableValueRefs(linear, catalog, "start").length,
  0,
  "the start step has no upstream to reference",
);
assert.ok(
  !availableValueRefs(linear, catalog, "llm").some((ref) => ref.nodeId === "out"),
  "a downstream step is never offered as a source",
);

// --- the variable picker speaks business language ---------------------------
// The frozen boundary is explicit that an ordinary user never reads an output
// key. `text` / `hits` / `source_refs` / `operation_record` are the machine
// contract every reference is written against; the picker offers
// 「来源步骤 > 结果名称」 instead, and the name comes from the host catalog so the
// editor cannot grow a second, drifting vocabulary for the same node.
{
  const llmRef = refs.find((ref) => ref.nodeId === "llm" && ref.outputKey === "text");
  assert.ok(llmRef, "the 写结论 step offers its text result");
  assert.equal(llmRef?.outputLabel, "文本内容");
  assert.notEqual(llmRef?.outputLabel, llmRef?.outputKey, "the key is never the label");

  // A 开始 field is named by the label the author wrote themselves — their own
  // words, and not an internal identifier.
  const startRef = refs.find((ref) => ref.nodeId === "start" && ref.outputKey === "q");
  assert.ok(startRef);
  assert.equal(startRef?.outputLabel, "问题");

  for (const ref of refs) {
    assert.ok(ref.outputLabel, `${ref.outputKey} has a business name`);
    assert.ok(
      !/^[a-z][a-z0-9_]*$/.test(ref.outputLabel),
      `「${ref.outputLabel}」 must not be a raw output key`,
    );
  }
}

// --- business projection ----------------------------------------------------
const branching = graph(
  [
    node("start", "start_input"),
    node("kb", "knowledge_retrieval"),
    condition,
    node("high", "skill"),
    node("merge", "merge"),
    node("out", "output"),
  ],
  [
    edge("start", "kb"),
    edge("kb", "cond"),
    edge("cond", "high", "case:high"),
    edge("cond", "merge", "else"),
    edge("high", "merge"),
    edge("merge", "out"),
  ],
);
const projection = projectBusinessView(branching, catalog);
assert.equal(projection.complex, false, "a condition that reconverges is representable");
assert.deepEqual(projection.unplacedNodeIds, []);
const kinds = projection.steps.map((step) => step.kind);
assert.deepEqual(kinds, ["step", "step", "branch", "step", "step"]);
const branch = projection.steps[2];
assert.equal(branch.kind, "branch");
if (branch.kind === "branch") {
  assert.equal(branch.joinNodeId, "merge");
  assert.deepEqual(branch.branches.map((item) => item.label), ["高风险", "普通"]);
  assert.deepEqual(branch.branches[0].steps.map((item) => item.node.id), ["high"]);
  assert.deepEqual(branch.branches[1].steps, [], "the else branch goes straight to the merge");
}
assert.equal(
  flattenBusinessSteps(projection.steps).length,
  branching.nodes.length,
  "every step is numbered exactly once",
);

// A non-condition fan-out is parallel: shown as a summary, flagged complex.
const parallel = graph(
  [node("start", "start_input"), node("a", "llm"), node("b", "llm"), node("m", "merge"), node("out", "output")],
  [edge("start", "a"), edge("start", "b"), edge("a", "m"), edge("b", "m"), edge("m", "out")],
);
const parallelProjection = projectBusinessView(parallel, catalog);
assert.equal(parallelProjection.complex, true);
assert.match(String(parallelProjection.complexReason), /高级画布/);
// The fan-out point itself becomes the group, so it is the first entry here.
assert.equal(parallelProjection.steps[0].kind, "parallel");
const parallelStep = parallelProjection.steps[0];
if (parallelStep.kind === "parallel") {
  assert.equal(parallelStep.node.id, "start");
  assert.equal(parallelStep.joinNodeId, "m");
  assert.deepEqual(parallelStep.lanes.map((lane) => lane.steps.map((item) => item.node.id)), [["a"], ["b"]]);
}
assert.deepEqual(parallelProjection.unplacedNodeIds, [], "a parallel structure is summarised, never dropped");

// Branches that never reconverge are flagged, not faked as linear.
const noJoin = graph(
  [node("start", "start_input"), condition, node("x", "llm"), node("y", "llm"), node("out", "output")],
  [edge("start", "cond"), edge("cond", "x", "case:high"), edge("cond", "y", "else"), edge("x", "out")],
);
const noJoinProjection = projectBusinessView(noJoin, catalog);
assert.equal(noJoinProjection.complex, true);
assert.match(String(noJoinProjection.complexReason), /高级画布/);

// An iteration is projected as its own group with a body summary.
const iterationNode = node("iter", "iteration", {
  items_ref: null,
  max_concurrency: 1,
  body: {
    nodes: [{ id: "inner", type: "llm", node_version: 1, label: "逐条生成", position: { x: 0, y: 0 }, config: {}, error_policy: { mode: "stop", max_attempts: 1 } }],
    edges: [],
    output_ref: { scope: "node", node_id: "inner", output_key: "text", path: [] },
  },
});
const withIteration = graph(
  [node("start", "start_input"), iterationNode, node("out", "output")],
  [edge("start", "iter"), edge("iter", "out")],
);
const iterationProjection = projectBusinessView(withIteration, catalog);
assert.equal(iterationProjection.complex, false);
assert.equal(iterationProjection.steps[1].kind, "iteration");
const iterationStep = iterationProjection.steps[1];
if (iterationStep.kind === "iteration") {
  assert.deepEqual(iterationStep.body.nodes.map((item) => item.id), ["inner"]);
}

// --- iteration body ---------------------------------------------------------
const body = readIterationBody(iterationNode);
assert.equal(body.nodes.length, 1);
assert.deepEqual(validateIterationBody(body, catalog), []);
assert.ok(validateIterationBody({ nodes: [], edges: [], output_ref: null }, catalog).length > 0);
assert.ok(
  validateIterationBody({ ...body, output_ref: null }, catalog).some((issue) => issue.message.includes("返回")),
);

const subCatalog = iterationCatalog(catalog);
assert.equal(subCatalog.byType.has("iteration"), false, "no nested iteration in the sub-canvas palette");
assert.equal(subCatalog.byType.has("start_input"), false);
assert.equal(subCatalog.byType.has("output"), false);
assert.equal(subCatalog.raw.nodes.length, 11);
assert.equal(canAddIterationBodyNode(body, catalog, "iteration").ok, false);
assert.equal(canAddIterationBodyNode(body, catalog, "output").ok, false);
assert.equal(canAddIterationBodyNode(body, catalog, "template_transform").ok, true);
assert.equal(
  canAddIterationBodyNode({ nodes: Array.from({ length: 10 }, (_, i) => node(`b${i}`, "llm")), edges: [], output_ref: null }, catalog, "llm").ok,
  false,
);

// --- knowledge scope submits only what the author picked --------------------
const knowledge = node("kb", "knowledge_retrieval", {
  query_ref: { scope: "node", node_id: "start", output_key: "q", path: [] },
  scope_refs: [{ kind: "collection", id: "folder-1" }, { kind: "document", id: "doc-1" }],
});
const serializedKnowledge = serializeWorkflowV2Definition(graph([knowledge], []));
const serializedNodes = serializedKnowledge.nodes as Array<{ config: Record<string, unknown> }>;
assert.deepEqual(serializedNodes[0].config.scope_refs, [
  { kind: "collection", id: "folder-1" },
  { kind: "document", id: "doc-1" },
]);
const serializedText = JSON.stringify(serializedKnowledge);
assert.ok(!serializedText.includes("resolved_doc_ids"), "a collection is never expanded client-side");

console.log("workflow v2 definition tests passed");

// Saving a generic table graph must preserve both host gates and nested body refs.
const tableRoundTrip = normalizeWorkflowV2Definition(graph([
  node('start', 'start_input'),
  node('prepare', 'table_prepare', { mode: 'user_table_review/v1' }),
  node('review_objects', 'iteration', { items_ref: {scope:'node',node_id:'prepare',output_key:'items',path:[]}, max_concurrency:1,
    body: { nodes:[node('judge','llm'),node('result','table_review_result',{mode:'user_table_review/v1',prescription_ref:{scope:'iteration',output_key:'item',path:['object']}})],edges:[edge('judge','result')],output_ref:{scope:'node',node_id:'result',output_key:'object',path:[]} } }),
  node('out','output'),
], [edge('start','prepare'),edge('prepare','review_objects'),edge('review_objects','out')]));
assert.ok(tableRoundTrip);
assert.equal(tableRoundTrip.nodes[1].type,'table_prepare');
const tableBody = readIterationBody(tableRoundTrip.nodes[2]);
assert.equal(tableBody.nodes[1].type,'table_review_result');
assert.equal(tableBody.nodes[1].config.mode,'user_table_review/v1');
assert.deepEqual((tableBody.nodes[1].config.prescription_ref as {path:string[]}).path,['object']);
