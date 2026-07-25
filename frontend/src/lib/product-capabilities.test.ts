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
assert.equal(canAccessProductCapability(matchProductCapability("/writing")!, viewer), true);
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
  ["/chat", "/my-skills", "/library", "/scheduled-tasks", "/skill-runs", "/platform-config"].sort(),
);
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "home.dashboard")?.showInGlobalSearch, false);
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "agents.chat")?.label, "任务");
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "tasks.scheduled")?.label, "定时执行");
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "tasks.runs")?.label, "运行记录");
assert.deepEqual(
  [...new Set(getManagementCapabilities(admin).map((entry) => entry.managementGroup))].sort(),
  ["agent_admin", "knowledge_admin", "operations", "people", "platform"],
);

const reviewerSearch = getSearchableProductCapabilities("临床审核人", admin);
assert.equal(reviewerSearch.some((entry) => entry.id === "people.users"), true);
assert.equal(getSearchableProductCapabilities("智能体", viewer).some((entry) => entry.id === "agents.my_skills"), true);
assert.equal(getSearchableProductCapabilities("智能体", viewer).some((entry) => entry.id === "agents.catalog"), false);
assert.equal(getSearchableProductCapabilities("AI 写作", admin).some((entry) => entry.id === "agents.writing"), false);
assert.deepEqual(
  getCapabilityBreadcrumbs("agent_admin.eval_benchmark").map((entry) => entry.id),
  ["agent_admin.skills", "agent_admin.eval", "agent_admin.eval_benchmark"],
);
assert.equal(PRODUCT_CAPABILITIES.every(capabilityHasReachableEntry), true);
assert.equal(
  PRODUCT_CAPABILITIES.find((entry) => entry.id === "platform.directory")?.entrySurface,
  "sidebar",
);

console.log(`product capability registry tests passed (${PRODUCT_CAPABILITIES.length} routes)`);
