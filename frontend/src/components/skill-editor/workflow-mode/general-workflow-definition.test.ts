import assert from "node:assert/strict";
import {
  canConnectGeneralWorkflow,
  createGeneralWorkflowStarter,
  generalWorkflowBranchLabel,
  generalWorkflowNodeRunStatuses,
  normalizeGeneralWorkflowDefinition,
  orderedGeneralWorkflowNodes,
  validateGeneralWorkflowForCanvas,
} from "./general-workflow-definition";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

test("runtime branch labels preserve both string and legacy boolean values", () => {
  assert.equal(generalWorkflowBranchLabel("yes"), "Yes / 满足");
  assert.equal(generalWorkflowBranchLabel("no"), "No / 不满足");
  assert.equal(generalWorkflowBranchLabel(false), "No / 不满足");
  assert.equal(generalWorkflowBranchLabel("unexpected"), null);
});

test("starter is a valid general_workflow_v1 graph", () => {
  const graph = createGeneralWorkflowStarter();
  assert.equal(graph.format, "general_workflow_v1");
  assert.deepEqual(validateGeneralWorkflowForCanvas(graph), []);
});

test("normalizer refuses legacy workflow_v1", () => {
  assert.equal(normalizeGeneralWorkflowDefinition({ format: "workflow_v1", nodes: [], edges: [] }), null);
});

test("connection rejects a cycle", () => {
  const graph = createGeneralWorkflowStarter();
  assert.equal(canConnectGeneralWorkflow(graph, { source: "output_1", target: "start_1" }).ok, false);
});

test("only output may merge", () => {
  const graph = createGeneralWorkflowStarter();
  graph.nodes.splice(1, 0, { id: "llm_1", type: "llm", data: {} });
  graph.edges = [{ id: "start_llm", source: "start_1", target: "llm_1" }];
  assert.equal(canConnectGeneralWorkflow(graph, { source: "output_1", target: "llm_1" }).ok, false);
});

test("condition requires explicit yes/no handles", () => {
  const graph = createGeneralWorkflowStarter();
  graph.nodes.splice(1, 0, { id: "condition_1", type: "condition", data: {} });
  graph.edges = [];
  assert.equal(canConnectGeneralWorkflow(graph, { source: "condition_1", target: "output_1" }).ok, false);
  assert.equal(canConnectGeneralWorkflow(graph, { source: "condition_1", target: "output_1", sourceHandle: "yes" }).ok, true);
});

test("review order follows graph edges instead of canvas coordinates", () => {
  const graph = createGeneralWorkflowStarter();
  graph.nodes.splice(1, 0, { id: "llm_1", type: "llm", position: { x: 999, y: 999 }, data: {} });
  graph.edges = [
    { id: "start_llm", source: "start_1", target: "llm_1" },
    { id: "llm_output", source: "llm_1", target: "output_1" },
  ];
  assert.deepEqual(orderedGeneralWorkflowNodes(graph).map((node) => node.id), ["start_1", "llm_1", "output_1"]);
});

test("structural validation catches disconnected nodes", () => {
  const graph = createGeneralWorkflowStarter();
  graph.nodes.push({ id: "llm_orphan", type: "llm", data: {} });
  assert.ok(validateGeneralWorkflowForCanvas(graph).some((issue) => issue.includes("所有节点")));
});

test("runtime node states distinguish active, completed, failed, and unselected nodes", () => {
  assert.deepEqual(
    generalWorkflowNodeRunStatuses(["start", "lookup", "yes", "no"], {
      running: true,
      trace: [
        { node_id: "start", status: "success" },
        { node_id: "lookup", status: "failed" },
      ],
      events: [
        { status: "running", payload: { node_id: "yes" } },
      ],
    }),
    { start: "success", lookup: "failed", yes: "running", no: "not_executed" },
  );
});

test("runtime node states stay absent before a preview run", () => {
  assert.deepEqual(generalWorkflowNodeRunStatuses(["start", "output"]), {});
});

console.log(`general-workflow-definition tests: ${passed} passed, 0 failed`);
