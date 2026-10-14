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
assert.equal(matchProductCapability("/skill-studio/import")?.id, "agent_admin.import");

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
assert.equal(canAccessProductCapability(matchProductCapability("/skill-studio")!, member), true);
assert.equal(canAccessProductCapability(matchProductCapability("/skill-studio/import")!, member), true);
assert.equal(canAccessProductCapability(matchProductCapability("/skill-studio/flow/workflow-1")!, member), true);
assert.equal(canAccessProductCapability(matchProductCapability("/skill-studio/import")!, viewer), false);

// The management directory is the organisation / platform / operations
// directory only. Capability and knowledge professional pages moved to their
// own workspace headers and must not come back here.
const managementRoutes = new Set(getManagementCapabilities(admin).map((entry) => entry.route));
assert.deepEqual([...managementRoutes].sort(), [
  "/admin-settings",
  "/audits",
  "/departments",
  "/external-apis",
  "/external-tenants",
  "/nanobot-config",
  "/platform-config/api-readiness",
  "/platform-config/branding",
  "/platform-config/external-connections",
  "/platform-config/offline-delivery",
  "/platform-config/runtime-diagnostics",
  // 本 PR 新增单点登录配置页（管理中心目录里的一条），名单跟着本 PR 的注册表条目一起加；
  // UI 主体 PR 里这一行是去掉的（拆分后各 PR 需自洽：capability-registry 门要求页面↔条目同 PR）。
  "/platform-config/sso",
  "/sandbox-settings",
  "/users",
  "/vocabulary",
].sort());
for (const route of [
  "/skills",
  "/skills/agent-exposure",
  "/skills/type-registry",
  "/skills/capability-catalog",
  "/skills/nl-author",
  "/skill-studio",
  "/skill-studio/prompt",
  "/skill-packages",
  "/skill-assets",
  "/skill-platform/capabilities",
  "/admin-market",
  "/releases",
  "/sandbox",
  "/kb",
  "/kb-submissions",
  "/rule-assets",
  "/document-distillation",
]) {
  assert.equal(managementRoutes.has(route), false, `route ${route} must be owned by its workspace header`);
}
// Every moved entry keeps a real owner surface, so nothing depends on global
// search or a typed URL.
for (const [id, surface] of [
  ["agent_admin.skills", "header"],
  ["agent_admin.exposure", "header"],
  ["agent_admin.studio", "header"],
  ["agent_admin.prompt", "contextual"],
  ["agent_admin.flow", "contextual"],
  ["agent_admin.chart", "contextual"],
  ["agent_admin.packages", "header"],
  ["agent_admin.assets", "header"],
  ["agent_admin.capability_matrix", "header"],
  ["agent_admin.type_registry", "header"],
  ["agent_admin.capability_catalog", "header"],
  ["agent_admin.nl_author", "header"],
  ["agent_admin.market", "header"],
  ["agent_admin.releases", "header"],
  ["agent_admin.sandbox", "header"],
  ["agent_admin.sandbox_settings", "management_directory"],
  ["knowledge.rule_assets", "header"],
  ["knowledge.submissions", "header"],
  ["knowledge_admin.kb", "header"],
  ["knowledge_admin.distillation", "header"],
] as const) {
  assert.equal(
    PRODUCT_CAPABILITIES.find((entry) => entry.id === id)?.entrySurface,
    surface,
    `${id} entry surface`,
  );
}
// The four advanced governance entries carry no feature flag, so the header
// menu that owns them must not be gated either.
for (const id of [
  "agent_admin.exposure",
  "agent_admin.type_registry",
  "agent_admin.capability_catalog",
  "agent_admin.nl_author",
]) {
  assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === id)?.featureFlag, undefined, `${id} must stay unflagged`);
}
assert.equal(
  PRODUCT_CAPABILITIES.find((entry) => entry.id === "agent_admin.capability_matrix")?.featureFlag,
  "product_registry_v1",
);
assert.equal(getManagementCapabilities(member).some((entry) => entry.route === "/skill-platform/capabilities"), false);
assert.deepEqual(
  PRODUCT_CAPABILITIES.filter((entry) => entry.showInPrimaryNav).map((entry) => entry.route).sort(),
  ["/chat", "/my-skills", "/library", "/patient-records", "/scheduled-tasks", "/skill-runs", "/platform-config"].sort(),
);
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "home.dashboard")?.showInGlobalSearch, false);
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "agents.chat")?.label, "任务");
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "tasks.scheduled")?.label, "定时任务");
assert.equal(PRODUCT_CAPABILITIES.find((entry) => entry.id === "tasks.runs")?.label, "运行记录");
assert.deepEqual(
  [...new Set(getManagementCapabilities(admin).map((entry) => entry.managementGroup))].sort(),
  ["knowledge_admin", "operations", "people", "platform"],
);
assert.equal(
  PRODUCT_CAPABILITIES.find((entry) => entry.id === "agent_admin.sandbox_settings")?.managementGroup,
  "operations",
);
// Knowledge governance visibility is the registry's job, not the menu's.
assert.equal(canAccessProductCapability(matchProductCapability("/kb-submissions")!, member), true);
assert.equal(canAccessProductCapability(matchProductCapability("/kb-submissions")!, viewer), false);
assert.equal(canAccessProductCapability(matchProductCapability("/rule-assets")!, viewer), false);
assert.equal(canAccessProductCapability(matchProductCapability("/kb")!, member), false);
assert.equal(canAccessProductCapability(matchProductCapability("/kb")!, admin), true);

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

for (const context of [member, admin]) {
  for (const route of ["/skill-studio/create", "/skill-studio/ai-create"]) {
    const entry = matchProductCapability(route)!;
    assert.equal(canAccessProductCapability(entry, { ...context, featureFlags: { skill_studio: true } }), true);
    assert.equal(canAccessProductCapability(entry, { ...context, featureFlags: { skill_studio: false } }), false);
  }
  assert.equal(canAccessProductCapability(matchProductCapability("/skills/s/edit")!, context), true);
}
assert.equal(canAccessProductCapability(matchProductCapability("/skills/s")!, viewer), true);
assert.equal(canAccessProductCapability(matchProductCapability("/skills/s/edit")!, viewer), false);
assert.equal(canAccessProductCapability(matchProductCapability("/skill-studio/create")!, viewer), false);
assert.equal(matchProductCapability("/skill-studio/ai-create")!.label, "专业模式");
assert.equal(matchProductCapability("/skill-studio/create")!.label, "创建能力");
