import assert from "node:assert/strict";

import type { WorkflowV2PublishReadiness } from "@/lib/api";
import { BANNED_USER_COPY_TERMS } from "./workflow-v2-copy";
import {
  buildPublishGate,
  fixedBatchRunHref,
  externalWriteDisclosure,
  publishedRunEntries,
} from "./workflow-v2-publish";

function readiness(overrides: Partial<WorkflowV2PublishReadiness> = {}): WorkflowV2PublishReadiness {
  return {
    schema_version: 1,
    skill_id: "sk-1",
    version_id: "v-1",
    version_label: "v2.3",
    is_published: false,
    definition_valid: true,
    tested: true,
    publishable: true,
    dependencies: {
      knowledge_document_count: 5,
      capability_count: 2,
      capability_versions_locked: true,
      external_connection_count: 3,
      external_operation_count: 3,
      model_route_count: 1,
    },
    blocking: [],
    ...overrides,
  };
}

// --- happy path -------------------------------------------------------------
const ready = buildPublishGate({
  readiness: readiness(),
  hasUnsavedChanges: false,
  hasPendingSuggestion: false,
  externalWriteTestMode: "sample",
});
assert.equal(ready.canPublish, true);
assert.deepEqual(ready.blockingMessages, []);
assert.ok(ready.items.some((item) => item.key === "definition" && item.state === "ok"));
assert.ok(ready.items.some((item) => item.key === "tested" && item.state === "ok"));
assert.ok(ready.items.some((item) => item.key === "knowledge" && item.detail === "5 个可用"));
assert.ok(ready.items.some((item) => item.key === "capabilities" && item.detail.includes("版本已锁定")));

// --- readiness not loaded: never "publishable by default" -------------------
const unknown = buildPublishGate({
  readiness: null,
  hasUnsavedChanges: false,
  hasPendingSuggestion: false,
  externalWriteTestMode: null,
});
assert.equal(unknown.canPublish, false);
assert.ok(unknown.items.some((item) => item.state === "unknown"));

// --- browser-owned blockers --------------------------------------------------
const pending = buildPublishGate({
  readiness: readiness(),
  hasUnsavedChanges: false,
  hasPendingSuggestion: true,
  externalWriteTestMode: "real",
});
assert.equal(pending.canPublish, false, "an unapplied suggestion blocks publishing");
assert.ok(pending.blockingMessages[0].includes("修改建议"));

const unsaved = buildPublishGate({
  readiness: readiness(),
  hasUnsavedChanges: true,
  hasPendingSuggestion: false,
  externalWriteTestMode: "real",
});
assert.equal(unsaved.canPublish, false, "unsaved canvas edits block publishing");

// --- backend blockers become recovery actions -------------------------------
const untested = buildPublishGate({
  readiness: readiness({
    tested: false,
    publishable: false,
    blocking: [{ code: "workflow_v2_proof_required" }],
  }),
  hasUnsavedChanges: false,
  hasPendingSuggestion: false,
  externalWriteTestMode: null,
});
assert.equal(untested.canPublish, false);
assert.ok(untested.items.some((item) => item.key === "tested" && item.recovery === "retest"));
const proofItem = untested.items.find((item) => item.key === "blocking:workflow_v2_proof_required");
assert.ok(proofItem);
assert.equal(proofItem?.recovery, "retest");
assert.ok(!proofItem?.detail.includes("workflow_v2_proof_required"));

const staleConnection = buildPublishGate({
  readiness: readiness({
    publishable: false,
    blocking: [{ code: "connection_not_ready" }],
  }),
  hasUnsavedChanges: false,
  hasPendingSuggestion: false,
  externalWriteTestMode: "real",
});
assert.equal(staleConnection.canPublish, false, "a connection revision change invalidates the proof");
assert.ok(
  staleConnection.items.some((item) => item.recovery === "contact_information_centre"),
);

const invalidDefinition = buildPublishGate({
  readiness: readiness({
    definition_valid: false,
    tested: false,
    publishable: false,
    blocking: [{ code: "workflow_node_invalid", node_id: "step_2", field: "prompt_template" }],
  }),
  hasUnsavedChanges: false,
  hasPendingSuggestion: false,
  externalWriteTestMode: null,
});
assert.equal(invalidDefinition.canPublish, false);
assert.ok(invalidDefinition.items.some((item) => item.key === "definition" && item.recovery === "edit"));

// No checklist copy may leak a technical term or a node id.
for (const gate of [ready, untested, staleConnection, invalidDefinition]) {
  for (const item of gate.items) {
    for (const term of BANNED_USER_COPY_TERMS) {
      assert.ok(!item.detail.toLowerCase().includes(term.toLowerCase()), `${item.key}: ${item.detail}`);
      assert.ok(!item.label.toLowerCase().includes(term.toLowerCase()));
    }
    assert.ok(!item.detail.includes("step_2"));
  }
}

// --- external write disclosure ----------------------------------------------
assert.equal(externalWriteDisclosure("sample", false), null, "no写入 step means no disclosure");
assert.match(String(externalWriteDisclosure("sample", true)), /外部写入未真实发送/);
assert.match(String(externalWriteDisclosure("real", true)), /真实发送/);
assert.equal(externalWriteDisclosure(null, true), null);

// --- run handoff ------------------------------------------------------------
const entries = publishedRunEntries({ skillId: "sk-1", versionId: "ver-9" });
assert.deepEqual(entries.map((entry) => entry.key), [
  "run_now", "use_in_chat", "schedule", "developer_api", "capability_centre",
]);
assert.deepEqual(entries.map((entry) => entry.label), [
  "立即运行", "在对话中使用", "创建定时任务", "通过接口调用（开发者）", "返回能力中心",
]);
assert.equal(entries[0].primary, true);
// Every version-bound entry names the exact published version — including
// 立即运行, which used to fall back to a version-less run href.
for (const entry of entries.slice(0, 4)) {
  assert.ok(entry.href.includes("ver-9"), `${entry.key} must bind the exact published version`);
  assert.ok(
    entry.href.includes("skill_version_id="),
    `${entry.key} must pass the version as skill_version_id, not only in the path`,
  );
}
// 立即运行 is the manual run form of that version, never a chat or case shell.
assert.match(entries[0].href, /^\/skills\/sk-1\/run\?skill_version_id=ver-9$/);
assert.equal(entries[4].href, "/my-skills");

console.log("workflow v2 publish gate tests passed");

const batchDefinition = { format: "general_workflow_v2", nodes: [
  { id: "start", type: "start_input", config: { fields: [{ type: "list<encounter>" }] } },
  { id: "check_records", type: "iteration" }],
  frozen_dependencies: { skills: { check_record: { skill_id: "child/id", skill_version_id: "pin/v" } } } };
assert.equal(fixedBatchRunHref(batchDefinition), "/skills/child%2Fid/run?skill_version_id=pin%2Fv&batch=1");
assert.equal(fixedBatchRunHref({ ...batchDefinition, nodes: [] }), null);
assert.equal(fixedBatchRunHref({ ...batchDefinition, frozen_dependencies: {} }), null);
assert.equal(fixedBatchRunHref(null), null);
