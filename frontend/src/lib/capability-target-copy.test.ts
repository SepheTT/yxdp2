import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = process.cwd();
const searchHook = readFileSync(resolve(root, "src/components/search/useUnifiedSearch.ts"), "utf8");
const searchDialog = readFileSync(resolve(root, "src/components/search/GlobalSearchCommand.tsx"), "utf8");
const home = readFileSync(resolve(root, "src/app/page.tsx"), "utf8");
const management = readFileSync(resolve(root, "src/app/(admin)/platform-config/page.tsx"), "utf8");
const managementSections = readFileSync(resolve(root, "src/app/(admin)/platform-config/ManagementCenterSections.tsx"), "utf8");

assert.match(searchHook, /listCapabilityLibrary/);
assert.doesNotMatch(searchHook, /listSkills/);
assert.match(searchDialog, /打开能力/);
assert.match(searchDialog, /href: '\/my-skills', label: '打开能力'/);
assert.doesNotMatch(searchDialog, /查看智能体|查看技能/);
assert.doesNotMatch(searchDialog, /AI 写作|\/writing/);
assert.match(home, /继续上次工作/);
assert.match(home, /待我处理/);
assert.doesNotMatch(home, /AI 写作|\/writing/);
for (const label of ["人员与权限", "能力管理", "知识管理", "平台与集成", "运维与审计"]) {
  assert.match(managementSections, new RegExp(label));
}
for (const label of ["能力治理与发布", "知识与规则"]) {
  assert.doesNotMatch(managementSections, new RegExp(label));
}
assert.match(managementSections, /"agent_admin\.assets"/);
assert.match(managementSections, /"knowledge_admin\.kb"/);
assert.match(management, /<PageHeader title="管理中心" \/>/);
assert.match(management, /<ManagementCenterSections/);
assert.doesNotMatch(management, /组织、平台与运行管理/);

console.log("capability target copy tests passed");
