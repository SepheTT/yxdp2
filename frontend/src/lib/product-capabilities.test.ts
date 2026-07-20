import assert from "node:assert/strict";

import {
  PRODUCT_CAPABILITIES,
  canAccessProductCapability,
  capabilityHasReachableEntry,
  getCapabilityBreadcrumbs,
  getManagementCapabilities,
  getSearchableProductCapabilities,
  matchProductCapability,
} from "./product-capabilities";

assert.equal(matchProductCapability("/releases")?.id, "agent_admin.releases");
assert.equal(matchProductCapability("/chat/session-1")?.id, "agents.chat_session");
assert.equal(matchProductCapability("/skills/skill-1/run")?.id, "agents.skill_run");
assert.equal(matchProductCapability("/skills/type-registry")?.id, "agent_admin.type_registry");
assert.equal(matchProductCapability("/agents/skill-1")?.id, "agents.detail");

const admin = { role: "admin" as const, accessProfile: "standard" as const };
const member = { role: "member" as const, accessProfile: "standard" as const };
const viewer = { role: "viewer" as const, accessProfile: "standard" as const };
const chatFirst = { role: "member" as const, accessProfile: "chat_first" as const };

assert.equal(canAccessProductCapability(matchProductCapability("/users")!, admin), true);
assert.equal(canAccessProductCapability(matchProductCapability("/users")!, member), false);
assert.equal(canAccessProductCapability(matchProductCapability("/rule-assets")!, member), true);
assert.equal(canAccessProductCapability(matchProductCapability("/writing")!, viewer), false);
assert.equal(canAccessProductCapability(matchProductCapability("/chat/session-1")!, chatFirst), true);
assert.equal(canAccessProductCapability(matchProductCapability("/skill-runs")!, chatFirst), false);

const managementRoutes = new Set(getManagementCapabilities(admin).map((entry) => entry.route));
for (const route of [
  "/skills/agent-exposure",
  "/releases",
  "/sandbox",
  "/rule-assets",
  "/skill-packages",
  "/skills/type-registry",
  "/skills/capability-catalog",
]) {
  assert.equal(managementRoutes.has(route), true, `missing management route ${route}`);
}
assert.equal(getManagementCapabilities(member).some((entry) => entry.route === "/skill-platform/capabilities"), false);
assert.deepEqual(
  PRODUCT_CAPABILITIES.filter((entry) => entry.showInPrimaryNav).map((entry) => entry.route).sort(),
  ["/", "/agents", "/chat", "/skill-runs", "/library"].sort(),
);
assert.deepEqual(
  [...new Set(getManagementCapabilities(admin).map((entry) => entry.managementGroup))].sort(),
  ["agent_admin", "knowledge_admin", "operations", "people", "platform"],
);

const reviewerSearch = getSearchableProductCapabilities("临床审核人", admin);
assert.equal(reviewerSearch.some((entry) => entry.id === "people.users"), true);
assert.equal(
  getSearchableProductCapabilities("智能体", { ...viewer, featureFlags: { agent_catalog_v1: false } })
    .some((entry) => entry.id === "agents.catalog"),
  false,
);
assert.equal(
  getSearchableProductCapabilities("智能体", { ...viewer, featureFlags: { agent_catalog_v1: true } })
    .some((entry) => entry.id === "agents.catalog"),
  true,
);
assert.deepEqual(
  getCapabilityBreadcrumbs("agent_admin.eval_benchmark").map((entry) => entry.id),
  ["agent_admin.skills", "agent_admin.eval", "agent_admin.eval_benchmark"],
);
assert.equal(PRODUCT_CAPABILITIES.every(capabilityHasReachableEntry), true);
assert.equal(
  PRODUCT_CAPABILITIES.find((entry) => entry.id === "platform.directory")?.entrySurface,
  "profile_menu",
);

console.log(`product capability registry tests passed (${PRODUCT_CAPABILITIES.length} routes)`);
