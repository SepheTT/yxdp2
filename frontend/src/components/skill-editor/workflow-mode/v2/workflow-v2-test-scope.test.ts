/**
 * 只测试所选步骤: the closure really is minimal, and a simulated value really is
 * type-checked.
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
import { mockFieldsForNode, parseMockValue, prerequisiteClosure } from "./workflow-v2-test-scope";

const catalog = buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

function node(id: string, type: WorkflowV2NodeType, config: Record<string, unknown> = {}): WorkflowV2Node {
  return { id, type, node_version: 1, label: id, position: { x: 0, y: 0 }, config, error_policy: { mode: "stop", max_attempts: 1 } };
}
function edge(source: string, target: string, port = "default") {
  return { id: `${source}__${port}__${target}`, source, source_port: port, target, target_port: CONTROL_PORT as typeof CONTROL_PORT };
}

const definition: WorkflowV2Definition = {
  format: "general_workflow_v2",
  schema_version: 1,
  nodes: [
    node("start", "start_input", {
      fields: [
        { key: "question", label: "问题", type: "text", required: true },
        { key: "count", label: "数量", type: "number", required: false },
      ],
    }),
    node("kb", "knowledge_retrieval"),
    node("tpl", "template_transform"),
    node("side", "llm"),
    node("out", "output"),
  ],
  edges: [edge("start", "kb"), edge("kb", "tpl"), edge("tpl", "out"), edge("start", "side")],
  frozen_dependencies: null,
};

// --- the closure is the *minimal* prerequisite set ---------------------------
{
  const closure = prerequisiteClosure(definition, "tpl", new Set());
  assert.deepEqual([...closure].sort(), ["kb", "start", "tpl"]);
  assert.ok(!closure.has("side"), "an unrelated branch is not a prerequisite");
  assert.ok(!closure.has("out"), "nothing downstream of the target runs");
}

// --- simulating a step cuts its own upstream out of the closure --------------
{
  const closure = prerequisiteClosure(definition, "tpl", new Set(["kb"]));
  assert.deepEqual([...closure].sort(), ["kb", "tpl"], "the simulated step supplies the value; start no longer runs");
}

// --- simulating the target itself is meaningless and ignored -----------------
{
  const closure = prerequisiteClosure(definition, "tpl", new Set(["tpl"]));
  assert.ok(closure.has("kb"), "the target always executes, so its upstream still runs");
}

// --- only values a person can type may be simulated --------------------------
{
  const startFields = mockFieldsForNode(definition, catalog, "start");
  assert.deepEqual(startFields.map((field) => field.key).sort(), ["count", "question"]);
  assert.equal(startFields.find((field) => field.key === "count")?.type, "number");

  // 知识检索 also produces structured content, so it is not offered for
  // simulation at all rather than half-simulated.
  assert.deepEqual(mockFieldsForNode(definition, catalog, "kb"), []);
  assert.deepEqual(mockFieldsForNode(definition, catalog, "missing"), []);
}

// --- no implicit conversion --------------------------------------------------
{
  assert.deepEqual(parseMockValue("hello", "text"), { ok: true, value: "hello" });
  assert.deepEqual(parseMockValue("12", "number"), { ok: true, value: 12 });
  assert.deepEqual(parseMockValue("twelve", "number"), { ok: false });
  assert.deepEqual(parseMockValue("", "number"), { ok: false });
  assert.deepEqual(parseMockValue("是", "boolean"), { ok: true, value: true });
  assert.deepEqual(parseMockValue("false", "boolean"), { ok: true, value: false });
  assert.deepEqual(parseMockValue("1", "boolean"), { ok: false }, "1 is not a boolean");
  assert.deepEqual(parseMockValue("a\nb", "list<text>"), { ok: true, value: ["a", "b"] });
  assert.deepEqual(parseMockValue("a\n2", "list<number>"), { ok: false });
  // A type nobody can type is refused rather than coerced to a string.
  assert.deepEqual(parseMockValue("{}", "object"), { ok: false });
  assert.deepEqual(parseMockValue("f1", "file"), { ok: false });
}

console.log("workflow v2 test scope tests passed");
