import assert from "node:assert/strict";

import { checkIsActive } from "./nav-group";
import type { NavItem } from "./types";

const root = { title: "我的能力", url: "/my-skills", activeMatch: "capability_root" } as NavItem;
const agent = { title: "智能体", url: "/my-skills?presentation=agent", activeMatch: "capability_agent" } as NavItem;
const skill = { title: "技能", url: "/my-skills?presentation=skill", activeMatch: "capability_skill" } as NavItem;
const group = { title: "能力", activeMatch: "capability_group", items: [root, agent, skill] } as NavItem;

assert.equal(checkIsActive("/my-skills", "", root), true);
assert.equal(checkIsActive("/my-skills", "presentation=agent", root), false);
assert.equal(checkIsActive("/my-skills", "presentation=agent&relation=shared", agent), true);
assert.equal(checkIsActive("/my-skills", "presentation=agent", skill), false);
assert.equal(checkIsActive("/my-skills", "presentation=skill", skill), true);
assert.equal(checkIsActive("/agents/skill-1", "", agent), true);
assert.equal(checkIsActive("/skills/skill-1/run", "", group, true), true);
assert.equal(checkIsActive("/skill-studio/create", "", group, true), true);

const flatCapability = { title: "能力", url: "/my-skills", activeMatch: "capability_group" } as NavItem;
assert.equal(checkIsActive("/agents/skill-1", "", flatCapability), true);
assert.equal(checkIsActive("/skill-studio/create", "", flatCapability), true);

const capabilityAdmin = { title: "能力治理", url: "/skills", activeMatch: "management_capabilities" } as NavItem;
assert.equal(checkIsActive("/skills/skill-1/run", "", capabilityAdmin), false);
assert.equal(checkIsActive("/skills/skill-1/edit", "", capabilityAdmin), true);

const flatManagement = { title: "管理中心", url: "/platform-config", activeMatch: "management_group" } as NavItem;
assert.equal(checkIsActive("/users", "", flatManagement), true);
assert.equal(checkIsActive("/skills/skill-1/run", "", flatManagement), false);

// ── the three primary groups own disjoint route sets ─────────────────────
//
// A professional page moved out of the management directory must highlight the
// workspace that now owns it, and exactly one of the three.
const flatKnowledge = { title: "知识", url: "/library", activeMatch: "knowledge_group" } as NavItem;
const groups: [string, NavItem][] = [
  ["capability", flatCapability],
  ["knowledge", flatKnowledge],
  ["management", flatManagement],
];

const ownership: Record<string, string> = {
  "/my-skills": "capability",
  "/agents/skill-1": "capability",
  "/market": "capability",
  "/skill-studio": "capability",
  "/skill-studio/prompt": "capability",
  "/skills": "management",
  "/skills/agent-exposure": "management",
  "/skills/type-registry": "capability",
  "/skills/capability-catalog": "capability",
  "/skills/nl-author": "capability",
  "/skills/skill-1/run": "capability",
  "/skills/skill-1/edit": "management",
  "/admin-market": "management",
  "/skill-assets": "management",
  "/skill-platform/capabilities": "management",
  "/library": "knowledge",
  "/kb": "management",
  "/kb-submissions": "knowledge",
  "/rule-assets": "management",
  "/document-distillation": "management",
  "/document-distillation/documents/doc-1": "management",
  "/platform-config": "management",
  "/platform-config/branding": "management",
  "/platform-config/runtime-diagnostics": "management",
  "/users": "management",
  "/departments": "management",
  "/admin-settings": "management",
  "/external-apis": "management",
  "/external-tenants": "management",
  "/audits": "management",
  "/sandbox-settings": "management",
};

for (const [path, owner] of Object.entries(ownership)) {
  for (const [name, item] of groups) {
    assert.equal(
      checkIsActive(path, "", item, false, true),
      name === owner,
      `${path} should highlight ${owner}, not ${name}`,
    );
  }
}

assert.equal(checkIsActive("/rule-assets", "", flatKnowledge), true);
assert.equal(checkIsActive("/rule-assets", "", flatManagement), false);
assert.equal(checkIsActive("/skills/skill-1/edit", "", flatCapability), true);
assert.equal(checkIsActive("/vocabulary", "", flatManagement, false, true), false);
assert.equal(checkIsActive("/vocabulary", "", { title: "用药写法词库", url: "/vocabulary" }), true);
console.log("query-aware navigation tests passed");
