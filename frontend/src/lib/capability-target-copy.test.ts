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
assert.match(searchDialog, /查看智能体/);
assert.match(searchDialog, /查看技能/);
assert.doesNotMatch(searchDialog, /AI 写作|\/writing/);
assert.match(home, /选择能力/);
assert.match(home, /describeHomeCapabilityLinks\(visibleQuickLinks\)/);
assert.doesNotMatch(home, /AI 写作|\/writing/);
// The management directory is four groups now; the two capability/knowledge
// domains moved to their own workspaces and must not be named here again.
for (const label of ["人员与权限", "平台与集成", "运维与审计", "业务治理"]) {
  assert.match(managementSections, new RegExp(label));
}
for (const label of ["能力治理与发布", "知识与规则"]) {
  assert.doesNotMatch(managementSections, new RegExp(label));
}
assert.match(managementSections, /创建、发布、测试与资产/);
assert.match(managementSections, /知识库、规则与文档/);
assert.match(management, /<Header fixed breadcrumbs=\{\[\{ label: "管理中心" \}\]\} \/>\s*<Main>\s*<h1 className="text-page-title">管理中心<\/h1>/);
assert.match(management, /<ManagementCenterSections/);
assert.doesNotMatch(management, /组织、平台与运行管理/);

console.log("capability target copy tests passed");
