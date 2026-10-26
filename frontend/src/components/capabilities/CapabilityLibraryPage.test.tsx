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
// 2026-10-18 用户口径：卡片底部的「继续编辑」按钮去掉，编辑入口只保留右上角 ⋮ 菜单里的「编辑」
// （两者终点是同一个编辑器，见 CapabilityLibraryPage.tsx 里那段说明）。菜单项只要后端给了
// editor_url 就有——草稿/表单类也不例外，否则这类能力会失去编辑入口。
// 注：注释和页面说明里仍会出现「继续编辑」这个词，所以这里断言的是**那颗按钮**不再渲染。
assert.doesNotMatch(component, /继续编辑<\/Link>/);
assert.doesNotMatch(component, /showEditorAction/);
assert.match(component, /const showEditMenuItem = Boolean\(item\.authoring\.editor_url\);/);
assert.match(component, /进入创作中心/);
// Owner wiring only: role, flag and DOM behaviour of the tools menu belong to
// CapabilityLibraryPage.actions.dom.test.tsx.
// 2026-09-27：工具栏按钮要按参考 HTML（50px 高 / 圆角 12 / 16px）排版，所以这个组件多收了
// 一个 className（页面把尺寸类传进去），断言从"单行调用"放宽为"role + className"。
// 2026-10-17（合并上游）：产品登记开关 product_registry_v1 已被上游退役并从 FeatureFlags 移除，
// 这里不再断言这个参数。
assert.match(component, /<CapabilityManagementToolsMenu\s+role=\{user\?\.role\}\s+className=/);
assert.doesNotMatch(component, /launch_source/);
assert.doesNotMatch(component, /Agent Workspace|智能体工作台/);

console.log("capability library page contract tests passed");
