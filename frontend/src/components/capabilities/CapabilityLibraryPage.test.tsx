import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const page = readFileSync(resolve(process.cwd(), "src/app/my-skills/page.tsx"), "utf8");
const component = readFileSync(resolve(process.cwd(), "src/components/capabilities/CapabilityLibraryPage.tsx"), "utf8");

assert.match(page, /<CapabilityLibraryPage\s*\/>/);
assert.doesNotMatch(page, /listSkills|listMyInstalls|useEffect/);
assert.match(component, /listCapabilityLibrary/);
assert.match(component, /getSkillPrimaryRunHref/);
assert.match(component, /presentation/);
assert.match(component, /relation/);
assert.match(component, /category/);
assert.match(component, /page/);
assert.match(component, /returnTo/);
assert.match(component, /setSkillVisibility/);
assert.match(component, /archiveSkill/);
assert.match(component, /restoreSkill/);
assert.match(component, /deleteSkill/);
assert.match(component, /uninstallMarketSkill/);
assert.match(component, /本人 install entitlement 立即消失/);
assert.match(component, /aria-pressed=\{active\}/);
assert.match(component, /当前筛选/);
assert.match(component, /清除筛选，查看全部能力/);
// 全部 / 智能体 / 技能 is the only 展示类型 entry; the duplicated Select is gone
// but the presentation query parameter and its updateQuery branch stay.
assert.doesNotMatch(component, /按展示类型筛选/);
assert.match(component, /updateQuery\(\{ presentation: target, page: 1 \}\)/);
// The four relation summary buttons moved into the relation Select, which must
// keep both the RELATION_OPTIONS values and their facets counts.
assert.match(component, /relationCounts\[option\.value\]/);
assert.match(component, /aria-label="按关系筛选"/);
// Owner wiring only: role, flag and DOM behaviour of the tools menu belong to
// CapabilityLibraryPage.actions.dom.test.tsx.
assert.match(component, /<CapabilityManagementToolsMenu role=\{user\?\.role\} productRegistryEnabled=\{flags\.product_registry_v1\} \/>/);
assert.doesNotMatch(component, /launch_source/);
assert.doesNotMatch(component, /Agent Workspace|智能体工作台/);

console.log("capability library page contract tests passed");
