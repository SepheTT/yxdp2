import assert from "node:assert/strict";
import { resolveWorkflowEditorFormat } from "./workflow-format-dispatch";

assert.equal(resolveWorkflowEditorFormat({ hasSkillId: false }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, requestedFormat: "general_workflow_v1" }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true }), "loading");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "workflow_v1" }), "legacy");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v1" }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "unknown_v2" }), "unsupported");

console.log("workflow-format-dispatch tests: 6 passed, 0 failed");
