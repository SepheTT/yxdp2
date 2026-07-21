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
assert.equal(checkIsActive("/skill-studio/ai-create", "", group, true), true);

const capabilityAdmin = { title: "能力治理", url: "/skills", activeMatch: "management_capabilities" } as NavItem;
assert.equal(checkIsActive("/skills/skill-1/run", "", capabilityAdmin), false);
assert.equal(checkIsActive("/skills/skill-1/edit", "", capabilityAdmin), true);

console.log("query-aware navigation tests passed");
