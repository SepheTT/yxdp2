/**
 * Source-level guards for Skill Studio role visibility.
 * Run with: npx tsx src/lib/skill-studio-ai-create-visibility.test.ts
 */
import { readFileSync } from "node:fs";
import { isAdminRoute, isMemberRoute } from "./auth-context";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

function assert(condition: boolean, message = "assertion failed") {
  if (!condition) {
    throw new Error(message);
  }
}

function readSource(relativeUrl: string): string {
  return readFileSync(new URL(relativeUrl, import.meta.url), "utf8");
}

const authSource = readSource("./auth-context.tsx");
const aiCreateSource = readSource("../app/(admin)/skill-studio/ai-create/page.tsx");
const studioHomeSource = readSource("../app/(admin)/skill-studio/page.tsx");

console.log("skill-studio ai-create visibility tests:");

test("studio route matrix opens the member creation loop and keeps governance admin-only", () => {
  const memberAllowed = [
    "/skill-studio",
    "/skill-studio/ai-create",
    "/skill-studio/ai-create/session",
    "/skill-studio/import",
    "/skill-studio/flow",
    "/skill-studio/flow/skill-1",
  ];
  for (const pathname of memberAllowed) {
    assert(isMemberRoute(pathname), `expected ${pathname} to be member route`);
    assert(!isAdminRoute(pathname), `expected ${pathname} not to be admin route`);
  }

  const adminOnly = [
    "/skill-studio/prompt",
    "/skill-studio/prompt/skill-1",
    "/skill-studio/chart",
    "/skill-studio/chart/skill-1",
  ];
  for (const pathname of adminOnly) {
    assert(!isAdminRoute(pathname), `retired ${pathname} must have no old administrator entry`);
  }
});

test("professional mode uses current authoring and exact-version revise", () => {
  assert(aiCreateSource.includes("<CapabilityAuthoringShell"));
  assert(aiCreateSource.includes("<ReviseAuthoringEntry"));
  assert(!aiCreateSource.includes("ProductTypeSelector"));
  assert(!aiCreateSource.includes("ClinicalMethodAuthoringPanel"));
});

test("studio home exposes exactly the three approved peer entries", () => {
  assert(studioHomeSource.includes('title: "创建能力"'), "expected Skill entry");
  assert(studioHomeSource.includes('title: "创建流程"'), "expected Workflow entry");
  assert(studioHomeSource.includes('title: "导入能力"'), "expected import entry");
  assert(studioHomeSource.includes("START_ENTRIES.map"), "expected one peer-card collection");
  assert(!studioHomeSource.includes("临床结构化"), "clinical special must not return to the primary creation flow");
  assert(!studioHomeSource.includes("推荐 Workflow"), "recommended workflows are outside this page");
});

test("studio recent work follows the server-projected member-safe editor contract", () => {
  assert(
    studioHomeSource.includes('relation: "created"') &&
      studioHomeSource.includes("page_size: 6") &&
      studioHomeSource.includes("result.items.slice(0, 6)"),
    "expected only the current user's six most recent abilities",
  );
  assert(
    studioHomeSource.includes("item.authoring.editor_url") &&
      studioHomeSource.includes("item.authoring.blocked_reason"),
    "expected recent work to use the caller-aware editor contract",
  );
  assert(
    !studioHomeSource.includes("/skill-studio/prompt") &&
      !studioHomeSource.includes("/skill-studio/chart"),
    "member studio home must not synthesize admin-only editor links",
  );
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
