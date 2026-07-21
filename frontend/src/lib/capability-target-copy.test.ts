import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const root = process.cwd();
const searchHook = readFileSync(resolve(root, "src/components/search/useUnifiedSearch.ts"), "utf8");
const searchDialog = readFileSync(resolve(root, "src/components/search/GlobalSearchCommand.tsx"), "utf8");
const home = readFileSync(resolve(root, "src/app/page.tsx"), "utf8");
const management = readFileSync(resolve(root, "src/app/(admin)/platform-config/page.tsx"), "utf8");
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
for (const label of ["人员与权限", "能力治理与发布", "知识与规则", "平台与集成", "运维与审计"]) {
  assert.match(management, new RegExp(label));
}
assert.match(writing, /redirect\(buildWritingRedirectHref\(\)\)/);

console.log("capability target copy tests passed");
