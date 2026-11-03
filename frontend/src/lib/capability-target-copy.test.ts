import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = process.cwd();
const searchHook = readFileSync(resolve(root, "src/components/search/useUnifiedSearch.ts"), "utf8");
const searchDialog = readFileSync(resolve(root, "src/components/search/GlobalSearchCommand.tsx"), "utf8");
const home = readFileSync(resolve(root, "src/app/page.tsx"), "utf8");
const management = readFileSync(resolve(root, "src/app/(admin)/platform-config/page.tsx"), "utf8");
const managementSections = readFileSync(resolve(root, "src/app/(admin)/platform-config/ManagementCenterSections.tsx"), "utf8");
const managementNav = readFileSync(resolve(root, "src/components/layout/management-navigation.ts"), "utf8");

assert.match(searchHook, /listCapabilityLibrary/);
assert.doesNotMatch(searchHook, /listSkills/);
assert.match(searchDialog, /打开能力中心/);
assert.match(searchDialog, /查看智能体/);
assert.match(searchDialog, /查看技能/);
assert.doesNotMatch(searchDialog, /AI 写作|\/writing/);
// 2026-11-03（上游）：首页换成以患者为中心的药师工作站，原来的入口卡片与角色说明退场。
assert.match(home, /PharmacistWorkstation/);
assert.doesNotMatch(home, /AI 写作|\/writing/);
// 2026-11-03（上游）：目录三组标题与条目顺序集中在 management-navigation.ts，
// ManagementCenterSections 只按 data-management-section / data-management-entry 渲染。
for (const label of ["人员与权限", "平台与集成", "运维与审计"]) {
  assert.match(managementNav, new RegExp(label));
}
for (const label of ["能力治理与发布", "知识与规则", "业务治理"]) {
  assert.doesNotMatch(managementNav, new RegExp(label));
}
assert.match(managementSections, /MANAGEMENT_NAV_GROUPS/);
assert.match(managementSections, /data-management-entry/);
assert.match(management, /管理中心/);
assert.match(management, /组织、平台与运行管理/);
assert.match(management, /<ManagementCenterSections/);
// 2026-11-03（上游）：管理中心回到"一条页面头"——<Header> 里放 H1 与副标题，
// 目录主体仍由 <ManagementCenterSections> 渲染（不再有独立的二级导航横条）。
assert.match(management, /<Header/);
assert.match(management, /<h1[^>]*>管理中心<\/h1>/);
assert.match(management, /组织、平台与运行管理/);

console.log("capability target copy tests passed");
