import assert from "node:assert/strict";
import { resolveWorkflowEditorFormat, storedFormatForRequestedVersion } from "./workflow-format-dispatch";

// --- V1 behaviour is unchanged ---------------------------------------------
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: false }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, requestedFormat: "general_workflow_v1" }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true }), "loading");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "workflow_v1" }), "legacy");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v1" }), "general");
assert.equal(resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "unknown_v2" }), "unsupported");
// The flag never changes what a V1 object opens.
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v1", workflowV2Enabled: true }),
  "general",
);
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "workflow_v1", workflowV2Enabled: false }),
  "legacy",
);

// --- V2 ---------------------------------------------------------------------
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v2", workflowV2Enabled: true }),
  "general_v2",
);
// Flag off: a stable unavailable state, never the V1 editor.
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v2", workflowV2Enabled: false }),
  "v2_disabled",
);
// Flag state unknown: wait. Never guess "off" into a fallback, never guess "on".
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, storedFormat: "general_workflow_v2" }),
  "loading",
);
// An explicit ?format= request follows the same rule.
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, requestedFormat: "general_workflow_v2", workflowV2Enabled: true }),
  "general_v2",
);
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: true, requestedFormat: "general_workflow_v2", workflowV2Enabled: false }),
  "v2_disabled",
);
assert.equal(
  resolveWorkflowEditorFormat({ hasSkillId: false, requestedFormat: "general_workflow_v2", workflowV2Enabled: false }),
  "v2_disabled",
);
// A stored V2 definition wins over a stale ?format=general_workflow_v1 link.
assert.equal(
  resolveWorkflowEditorFormat({
    hasSkillId: true,
    requestedFormat: "general_workflow_v1",
    storedFormat: "general_workflow_v2",
    workflowV2Enabled: false,
  }),
  "v2_disabled",
);

// No input combination may map a V2 object onto a V1 editor.
for (const enabled of [true, false, undefined]) {
  for (const requested of [null, "general_workflow_v1", "general_workflow_v2"]) {
    const result = resolveWorkflowEditorFormat({
      hasSkillId: true,
      requestedFormat: requested,
      storedFormat: "general_workflow_v2",
      workflowV2Enabled: enabled,
    });
    assert.ok(
      ["general_v2", "v2_disabled", "loading"].includes(result),
      `v2 object must never fall back to V1 (got ${result})`,
    );
  }
}

// --- mixed V1/V2 history dispatches on the *requested* version ---------------
{
  const versions = [
    { skill_version_id: "v3", compiled_dsl: { format: "general_workflow_v2" } },
    { skill_version_id: "v2", compiled_dsl: { format: "general_workflow_v1" } },
    { skill_version_id: "v1", compiled_dsl: { format: "workflow_v1" } },
  ];
  // No requested version: the existing default (newest) still applies.
  assert.equal(storedFormatForRequestedVersion(versions, null), "general_workflow_v2");
  // An older V1 version opens the V1 editor, not the newest version's V2 one.
  assert.equal(storedFormatForRequestedVersion(versions, "v2"), "general_workflow_v1");
  assert.equal(storedFormatForRequestedVersion(versions, "v1"), "workflow_v1");
  assert.equal(storedFormatForRequestedVersion(versions, "v3"), "general_workflow_v2");
  // A version that is not there is refused rather than resolved to another one.
  assert.equal(storedFormatForRequestedVersion(versions, "gone"), "__unreadable__");
  assert.equal(
    resolveWorkflowEditorFormat({
      hasSkillId: true,
      requestedFormat: null,
      storedFormat: storedFormatForRequestedVersion(versions, "v2"),
      workflowV2Enabled: true,
    }),
    "general",
    "an exact V1 version must open the V1 editor even when a newer V2 exists",
  );
  assert.equal(
    resolveWorkflowEditorFormat({
      hasSkillId: true,
      requestedFormat: null,
      storedFormat: storedFormatForRequestedVersion(versions, "gone"),
      workflowV2Enabled: true,
    }),
    "unsupported",
  );
}

console.log("workflow format dispatch tests passed");
