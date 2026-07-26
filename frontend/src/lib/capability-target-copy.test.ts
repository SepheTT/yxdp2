import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = process.cwd();
const searchHook = readFileSync(resolve(root, "src/components/search/useUnifiedSearch.ts"), "utf8");
const searchDialog = readFileSync(resolve(root, "src/components/search/GlobalSearchCommand.tsx"), "utf8");
const home = readFileSync(resolve(root, "src/app/page.tsx"), "utf8");
const management = readFileSync(resolve(root, "src/app/(admin)/platform-config/page.tsx"), "utf8");
const managementSections = readFileSync(resolve(root, "src/app/(admin)/platform-config/ManagementCenterSections.tsx"), "utf8");
const writing = readFileSync(resolve(root, "src/app/(reviewer)/writing/page.tsx"), "utf8");

assert.match(searchHook, /listCapabilityLibrary/);
assert.doesNotMatch(searchHook, /listSkills/);
assert.match(searchDialog, /打开能力中心/);
assert.match(searchDialog, /查看智能体/);
assert.match(searchDialog, /查看技能/);
assert.doesNotMatch(searchDialog, /AI 写作|\/writing/);
assert.match(home, /选择能力/);
assert.match(home, /只读用户/);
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
assert.match(management, /管理中心/);
assert.match(management, /组织、平台与运行管理/);
assert.match(management, /<ManagementCenterSections/);
// This is a source-level responsive class contract. Pixel behaviour is
// verified separately in the 390 px browser acceptance check.
assert.match(management, /<h1 className="shrink-0 whitespace-nowrap text-page-title">管理中心<\/h1>/);
assert.match(
  management,
  /<span className="hidden whitespace-nowrap text-caption text-muted-foreground lg:inline">组织、平台与运行管理<\/span>/,
);
assert.match(writing, /redirect\(buildWritingRedirectHref\(\)\)/);

console.log("capability target copy tests passed");
