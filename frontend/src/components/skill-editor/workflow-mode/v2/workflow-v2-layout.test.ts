/**
 * Canvas layout and frame invariants for `general_workflow_v2`.
 *
 * The failures these lock down were both invisible to every existing test: a
 * generated flow whose steps were all persisted at the same point (so the
 * canvas showed one node), a candidate canvas shorter than the canvas it
 * contained (so the steps were laid out below the visible area), and a page
 * toolbar nested into the global 60px header (so the title was cut off).
 */

import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";

import {
  displayNodePositions,
  orderedWorkflowV2Nodes,
  type WorkflowV2Definition,
  type WorkflowV2Node,
} from "./workflow-v2-definition";

const HERE = join(process.cwd(), "src");

function node(id: string, type: WorkflowV2Node["type"], position: { x: number; y: number }): WorkflowV2Node {
  return {
    id,
    type,
    node_version: 1,
    label: id,
    position,
    config: {},
    error_policy: { mode: "stop", max_attempts: 1 },
  };
}

function graph(nodes: WorkflowV2Node[], edges: WorkflowV2Definition["edges"] = []): WorkflowV2Definition {
  return { format: "general_workflow_v2", schema_version: 1, nodes, edges, frozen_dependencies: null };
}

function distinct(positions: Map<string, { x: number; y: number }>): boolean {
  const keys = [...positions.values()].map((point) => `${point.x}:${point.y}`);
  return new Set(keys).size === keys.length;
}

// -- the reported failure: everything persisted at {0,0} ---------------------

const allZero = graph(
  [
    node("start_1", "start_input", { x: 0, y: 0 }),
    node("gen_2", "llm", { x: 0, y: 0 }),
    node("out_3", "output", { x: 0, y: 0 }),
  ],
  [
    { id: "e1", source: "start_1", source_port: "control", target: "gen_2", target_port: "control" },
    { id: "e2", source: "gen_2", source_port: "control", target: "out_3", target_port: "control" },
  ],
);

const drawn = displayNodePositions(allZero);
assert.equal(drawn.size, 3, "every step gets a drawing position");
assert.ok(distinct(drawn), "an all-zero definition must not draw three steps at one point");
for (const point of drawn.values()) {
  assert.ok(Number.isFinite(point.x) && Number.isFinite(point.y), "positions stay finite");
  assert.ok(point.x >= 0 && point.y >= 0, "positions stay inside the canvas");
}

// Reading order, so the canvas matches the step list the user just read.
const order = orderedWorkflowV2Nodes(allZero).map((item) => item.id);
const xs = order.map((id) => drawn.get(id)?.x ?? -1);
assert.deepEqual(xs, [...xs].sort((a, b) => a - b), "the fallback lays steps out in reading order");

// -- partial overlap is still a broken layout --------------------------------

const twoShareAPoint = graph([
  node("a", "start_input", { x: 120, y: 120 }),
  node("b", "llm", { x: 120, y: 120 }),
  node("c", "output", { x: 800, y: 400 }),
]);
assert.ok(distinct(displayNodePositions(twoShareAPoint)), "two steps at one point trigger the fallback too");

// -- real positions are never overridden -------------------------------------

const authored = graph([
  node("a", "start_input", { x: 40, y: 60 }),
  node("b", "llm", { x: 400, y: 60 }),
  node("c", "output", { x: 760, y: 60 }),
]);
const kept = displayNodePositions(authored);
assert.deepEqual(kept.get("a"), { x: 40, y: 60 }, "an authored layout is drawn exactly as stored");
assert.deepEqual(kept.get("c"), { x: 760, y: 60 }, "an authored layout is drawn exactly as stored");

// -- the candidate frame owns the height, and says so --------------------------
//
// Matching the frame's height to the canvas's own floor by hand is what failed:
// the graph panel was sized by the step library's content, not by either
// number. The frame therefore has to be a *definite* height and the canvas has
// to be told it is embedded, which is what makes it fill that height instead of
// flooring itself. The mechanism is asserted on the rendered tree in
// `WorkflowV2CanvasEmbedded.dom.test.tsx`; this only pins the wiring.

const candidateSource = readFileSync(join(HERE, "components/skill-studio/authoring/AuthoringCandidateView.tsx"), "utf8");

const v2Frame = candidateSource.indexOf("<WorkflowV2Canvas");
assert.ok(v2Frame > 0, "the candidate view renders the V2 canvas");
const frameMarkup = candidateSource.slice(Math.max(0, v2Frame - 400), v2Frame);
assert.match(frameMarkup, /h-\[\d+rem\]/, "the candidate canvas frame declares a definite height");
assert.match(frameMarkup, /overflow-hidden/, "and it clips, which is why the canvas may not overflow it");
assert.match(
  candidateSource.slice(v2Frame, v2Frame + 500),
  /\bembedded\b/,
  "the canvas is told it is in a clipping review frame; it never measures the window itself",
);

// -- the editor toolbar is not nested into the global 60px header -------------

const editorSource = readFileSync(
  join(HERE, "components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx"),
  "utf8",
);
assert.ok(
  /<Header \/>/.test(editorSource),
  "the editor renders the shared header without pushing its own toolbar into it",
);
assert.equal(
  /<Header[^/>]*>[\s\S]*?<\/Header>/.test(editorSource),
  false,
  "children handed to the shared 60px header cannot wrap and cut the title off",
);
const toolbarIndex = editorSource.indexOf('data-testid="workflow-v2-toolbar"');
const mainIndex = editorSource.indexOf("<Main className=\"space-y-3 px-4 pb-4 pt-3\">");
assert.ok(toolbarIndex > 0 && mainIndex > 0 && toolbarIndex > mainIndex, "the toolbar lives in the page body");
assert.ok(
  editorSource.slice(toolbarIndex, toolbarIndex + 400).includes("flex-wrap"),
  "the toolbar may take a second row at 1280 instead of overflowing",
);

// -- the creation page speaks business language -------------------------------

const shellSource = readFileSync(join(HERE, "components/skill-studio/authoring/CapabilityAuthoringShell.tsx"), "utf8");
for (const leaked of ["Redis", "数据库中没有"]) {
  assert.equal(shellSource.includes(leaked), false, `creation copy must not expose ${leaked}`);
}
assert.ok(shellSource.includes("草稿会暂时保留 24 小时"), "the draft's lifetime is stated in business language");
assert.ok(shellSource.includes("放弃后不会创建能力或版本"), "discarding is stated in business language");

console.log("workflow-v2-layout: ok");
