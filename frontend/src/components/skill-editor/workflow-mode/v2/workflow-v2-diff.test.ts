/**
 * 用对话修改: the review entries, and the lifecycle contract the drawer is
 * required to follow (Apply / Discard / published baseline).
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import type { GeneralAuthoringDiffEntry, WorkflowV2NodeCatalog } from "@/lib/api";
import rawCatalog from "./__fixtures__/workflow-v2-catalog.json";
import { BANNED_USER_COPY_TERMS } from "./workflow-v2-copy";
import { DIFF_CHANGE_LABELS, projectConversationDiff, summarizeBusinessDiff } from "./workflow-v2-diff";
import {
  CONTROL_PORT,
  buildCatalogIndex,
  type WorkflowV2Definition,
  type WorkflowV2Node,
  type WorkflowV2NodeType,
} from "./workflow-v2-definition";

const catalog = buildCatalogIndex(rawCatalog as unknown as WorkflowV2NodeCatalog);

function node(id: string, type: WorkflowV2NodeType, label: string): WorkflowV2Node {
  return { id, type, node_version: 1, label, position: { x: 0, y: 0 }, config: {}, error_policy: { mode: "stop", max_attempts: 1 } };
}
function edge(source: string, target: string, port = "default") {
  return { id: `${source}__${port}__${target}`, source, source_port: port, target, target_port: CONTROL_PORT as typeof CONTROL_PORT };
}
function graph(nodes: WorkflowV2Node[], edges: ReturnType<typeof edge>[]): WorkflowV2Definition {
  return { format: "general_workflow_v2", schema_version: 1, nodes, edges, frozen_dependencies: null };
}

const before = graph(
  [node("start_1", "start_input", "接收问题"), node("out_1", "output", "汇总并输出")],
  [edge("start_1", "out_1")],
);
const after = graph(
  [node("start_1", "start_input", "接收问题"), node("skill_9", "skill", "风险点评能力"), node("out_1", "output", "汇总并输出")],
  [edge("start_1", "skill_9"), edge("skill_9", "out_1")],
);

const entries: GeneralAuthoringDiffEntry[] = [
  { kind: "workflow_node", path: "skill_9", change: "added", node_type: "skill" },
  { kind: "workflow_edge", path: "start_1__default__skill_9", change: "added" },
  { kind: "workflow_edge", path: "skill_9__default__out_1", change: "added" },
  { kind: "field", path: "display_name", before: "旧名称", after: "高风险判断" },
];

const projected = projectConversationDiff(entries, { before, after, catalog });
assert.equal(projected.length, 3);
assert.deepEqual(projected[0], {
  change: "added",
  title: "新增 风险点评能力",
  detail: "新增一个「调用能力」步骤",
  nodeId: "skill_9",
});
assert.equal(projected[1].title, "修改 流程名称");
assert.equal(projected[2].title, "调整 2 处流程走向");
assert.match(projected[2].detail, /接收问题 → 风险点评能力/);

// The three frozen change words.
assert.deepEqual(DIFF_CHANGE_LABELS, { added: "新增", modified: "修改", removed: "将删除" });

// A removal is described from the *baseline*, which still holds the step.
const removal = projectConversationDiff(
  [{ kind: "workflow_node", path: "skill_9", change: "removed", node_type: "skill" }],
  { before: after, after: before, catalog },
);
assert.equal(removal[0].change, "removed");
assert.equal(removal[0].title, "将删除 风险点评能力");

// Node ids never appear in user-visible copy.
for (const entry of [...projected, ...removal]) {
  assert.ok(!entry.title.includes("skill_9"));
  assert.ok(!entry.detail.includes("skill_9"));
  assert.ok(!entry.detail.includes("start_1__default__skill_9"));
  for (const term of BANNED_USER_COPY_TERMS) {
    assert.ok(!entry.title.toLowerCase().includes(term.toLowerCase()));
    assert.ok(!entry.detail.toLowerCase().includes(term.toLowerCase()));
  }
}

// A refusal round shows as "no change", not as an empty panel.
assert.equal(summarizeBusinessDiff([]), "本轮没有业务改动");
// The flow-direction group counts as an addition here (two new connections),
// which is exactly what the frozen review panel shows.
assert.equal(summarizeBusinessDiff(projected), "新增 2 处，修改 1 处");
assert.deepEqual(projectConversationDiff(undefined, { before, after, catalog }), []);

// An unknown-id node falls back to its type label rather than printing the id.
const unknown = projectConversationDiff(
  [{ kind: "workflow_node", path: "gone_42", change: "modified", node_type: "llm" }],
  { before: null, after: null, catalog },
);
assert.equal(unknown[0].title, "修改 生成或判断");
assert.ok(!unknown[0].title.includes("gone_42"));

// --- lifecycle contract of the drawer ---------------------------------------
// These are structural guarantees, so they are asserted against the component
// source: the drawer must not own a second chat state, must not write a version
// on discard, and must go through the existing session owner.
const source = readFileSync(
  join(dirname(fileURLToPath(import.meta.url)), "WorkflowV2ConversationDrawer.tsx"),
  "utf8",
);
assert.match(source, /createGeneralAuthoringSession/, "the drawer reuses the existing session owner");
assert.match(source, /operation: "revise"/, "a baseline is always revised, never re-created");
assert.match(source, /applyGeneralAuthoringSession/);
assert.match(source, /discardGeneralAuthoringSession/);
assert.match(source, /expected_revision: session.revision/, "Apply carries the session's own revision (CAS)");
assert.ok(
  !/createSkillVersion|publishSkillVersion/.test(source),
  "the drawer never writes a version itself; Apply goes through the session lifecycle",
);
// Discard must not call Apply.
const discardBody = source.slice(source.indexOf("async function discard()"), source.indexOf("// Recover a running turn"));
assert.ok(!discardBody.includes("applyGeneralAuthoringSession"), "discarding creates no version");
// The candidate is never written into the effective draft directly.
assert.ok(!/onChange\(candidate/.test(source));
// Frozen review copy.
assert.match(source, /LIFECYCLE_COPY.candidateNotApplied/);
assert.match(source, /LIFECYCLE_COPY.draftUnchanged/);
assert.match(source, /应用本轮修改/);
assert.match(source, /放弃本轮建议/);
assert.match(source, /继续调整本轮建议…/);
assert.ok(!source.includes("撤销上一步"), "no undo is offered while a candidate is pending");
// Only user/assistant text is rendered — never the model's tool trace.
assert.ok(!/tool_trace/.test(source));

console.log("workflow v2 conversation diff tests passed");
