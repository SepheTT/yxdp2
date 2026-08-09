import assert from "node:assert/strict";

import {
  FEATURE_FLAG_POLICIES,
  resolveFeatureFlagFetchFailure,
  safeFeatureFlagDefaults,
} from "./feature-flag-policies";

const defaults = safeFeatureFlagDefaults();
// These are API-outage fallbacks, not normal deployment defaults.
assert.equal(defaults.chat, false);
assert.equal(defaults.chat_artifacts, true);
assert.equal(defaults.product_registry_v1, false);
assert.equal(defaults.product_shell_v1, false);
assert.equal(defaults.agent_catalog_v1, false);
assert.equal(defaults.clinical_table_batch, false);
assert.equal(defaults.model_registry_enabled, "false");
assert.equal(FEATURE_FLAG_POLICIES.default_agent_chat.failurePolicy, "fallback_legacy");
assert.equal(FEATURE_FLAG_POLICIES.default_agent_preflight.failurePolicy, "fallback_legacy");
assert.equal(FEATURE_FLAG_POLICIES.default_agent_kb_grounding_v2.failurePolicy, "disabled");
assert.equal(FEATURE_FLAG_POLICIES.product_shell_v1.failurePolicy, "fallback_legacy");
assert.equal(FEATURE_FLAG_POLICIES.agent_catalog_v1.fallbackRoute, "/my-skills");
assert.equal(FEATURE_FLAG_POLICIES.skill_studio.failurePolicy, "last_known_good");
assert.equal(FEATURE_FLAG_POLICIES.selected_skill_snapshot_v1.failurePolicy, "disabled");
// general_workflow_v2 must fail closed: an unknown flag state may never leave
// the new流程 entry visible and may never route a v2 object into the old editor.
assert.equal(defaults.general_workflow_v2, false);
assert.equal(FEATURE_FLAG_POLICIES.general_workflow_v2.failurePolicy, "disabled");
assert.notEqual(FEATURE_FLAG_POLICIES.general_workflow_v2.failurePolicy, "fallback_legacy");
assert.notEqual(FEATURE_FLAG_POLICIES.general_workflow_v2.failurePolicy, "last_known_good");
const v2FailClosed = resolveFeatureFlagFetchFailure(
  { flags: { general_workflow_v2: true }, staleUntil: 200 },
  { general_workflow_v2: false },
  100,
);
assert.equal(v2FailClosed.flags.general_workflow_v2, false);
assert.equal(Object.keys(defaults).length, Object.keys(FEATURE_FLAG_POLICIES).length);

const lastKnownGood = resolveFeatureFlagFetchFailure(
  {
    flags: {
      chat: true,
      product_registry_v1: true,
      default_agent_chat: true,
      studio_max_files: 99,
    },
    staleUntil: 200,
  },
  {
    chat: false,
    product_registry_v1: false,
    default_agent_chat: false,
    studio_max_files: 8,
  },
  100,
);
assert.deepEqual(lastKnownGood, {
  flags: {
    chat: true,
    product_registry_v1: false,
    default_agent_chat: false,
    studio_max_files: 8,
  },
  fromCache: true,
  source: "last_known_good",
});
const expired = resolveFeatureFlagFetchFailure(
  { flags: { chat: true }, staleUntil: 200 },
  { chat: false },
  201,
);
assert.deepEqual(expired, { flags: { chat: false }, fromCache: false, source: "safe_default" });

console.log(`feature flag policy tests passed (${Object.keys(defaults).length} audited flags)`);
