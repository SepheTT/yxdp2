import assert from "node:assert/strict";

import {
  FEATURE_FLAG_POLICIES,
  resolveFeatureFlagFetchFailure,
  safeFeatureFlagDefaults,
} from "./feature-flag-policies";

const defaults = safeFeatureFlagDefaults();
assert.equal(defaults.chat, false);
assert.equal(defaults.chat_artifacts, true);
assert.equal(defaults.product_registry_v1, false);
assert.equal(defaults.product_shell_v1, false);
assert.equal(defaults.agent_catalog_v1, false);
assert.equal(defaults.clinical_table_batch, false);
assert.equal(defaults.model_registry_enabled, "false");
assert.equal(FEATURE_FLAG_POLICIES.default_agent_chat.failurePolicy, "fallback_legacy");
assert.equal(FEATURE_FLAG_POLICIES.product_shell_v1.failurePolicy, "fallback_legacy");
assert.equal(FEATURE_FLAG_POLICIES.agent_catalog_v1.fallbackRoute, "/my-skills");
assert.equal(FEATURE_FLAG_POLICIES.skill_studio.failurePolicy, "last_known_good");
assert.equal(FEATURE_FLAG_POLICIES.selected_skill_snapshot_v1.failurePolicy, "disabled");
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
