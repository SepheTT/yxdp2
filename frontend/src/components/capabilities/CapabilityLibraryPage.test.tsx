import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const page = readFileSync(resolve(process.cwd(), "src/app/my-skills/page.tsx"), "utf8");
const component = readFileSync(resolve(process.cwd(), "src/components/capabilities/CapabilityLibraryPage.tsx"), "utf8");

assert.match(page, /<CapabilityLibraryPage\s*\/>/);
assert.doesNotMatch(page, /listSkills|listMyInstalls|useEffect/);
assert.match(component, /listCapabilityLibrary/);
assert.match(component, /getSkillPrimaryRunHref/);
assert.match(component, /item\.ability_kind === "workflow"/);
assert.match(component, /`\/skills\/\$\{item\.skill_id\}\/run`/);
assert.match(component, /presentation/);
assert.match(component, /kind/);
assert.match(component, /relation/);
assert.match(component, /lifecycle/);
assert.match(component, /category/);
assert.match(component, /page/);
assert.match(component, /returnTo/);
assert.match(component, /setSkillVisibility/);
assert.match(component, /archiveSkill/);
assert.match(component, /restoreSkill/);
assert.match(component, /deleteSkill/);
assert.match(component, /uninstallMarketSkill/);
assert.match(component, /本人 install entitlement 立即消失/);
assert.match(component, /aria-pressed=\{kind === tab\.value\}/);
assert.match(component, /当前能力筛选/);
assert.match(component, /清除筛选，查看全部能力/);
// presentation remains a compatibility query only. The visible top-level axis
// is the product kind: all / Skill / Workflow.
assert.doesNotMatch(component, /按展示类型筛选/);
assert.match(component, /kind_facets/);
assert.match(component, /aria-label="按归属筛选"/);
assert.match(component, /aria-label="按状态筛选"/);
assert.match(component, /item\.authoring\.editor_url/);
assert.doesNotMatch(component, /`\/skills\/\$\{item\.skill_id\}\/edit/);
assert.match(component, /进入创作中心/);
// Owner wiring only: role, flag and DOM behaviour of the tools menu belong to
// CapabilityLibraryPage.actions.dom.test.tsx.
assert.match(component, /<CapabilityManagementToolsMenu role=\{user\?\.role\} productRegistryEnabled=\{flags\.product_registry_v1\} \/>/);
assert.doesNotMatch(component, /launch_source/);
assert.doesNotMatch(component, /Agent Workspace|智能体工作台/);

console.log("capability library page contract tests passed");
