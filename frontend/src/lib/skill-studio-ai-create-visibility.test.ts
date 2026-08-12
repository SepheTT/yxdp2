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
    "/skill-studio/eval/skill-1",
  ];
  for (const pathname of adminOnly) {
    assert(isAdminRoute(pathname), `expected ${pathname} to remain admin route`);
    assert(!isMemberRoute(pathname), `expected ${pathname} not to be member route`);
  }
});

test("members do not see the product/template selector on an empty ai-create chat", () => {
  assert(
    aiCreateSource.includes("messages.length === 0") &&
      aiCreateSource.includes("{isAdmin ? (") &&
      aiCreateSource.includes("选择结构化方法类型") &&
      aiCreateSource.includes("<ProductTypeSelector"),
    "expected ProductTypeSelector to be inside the admin-only structured method disclosure",
  );
});

test("members do not see or invoke admin-only structured creation actions", () => {
  assert(
    aiCreateSource.includes("if (!isAdmin)") &&
      aiCreateSource.includes("结构化创建仅管理员可用"),
    "expected defensive guard for ProductRegistry/template creation",
  );
  assert(
    aiCreateSource.includes("固化为结构化临床方法仅管理员可用"),
    "expected defensive guard for chat-draft solidification",
  );
  assert(
    aiCreateSource.includes("isAdmin && !skillId && messages.length > 0"),
    "expected chat-draft solidification CTA to be admin-only",
  );
});

test("member ai-create exits do not point at admin-only studio routes", () => {
  assert(aiCreateSource.includes('return "/my-skills"'), "expected member-safe return fallback");
  assert(
    aiCreateSource.includes("showFullEditorLink={isAdmin}"),
    "expected full editor link to be hidden for members",
  );
  assert(
    aiCreateSource.includes("isAdmin={isAdmin}") &&
      aiCreateSource.includes("isAdmin: boolean"),
    "expected admin state to be passed into tool result cards explicitly",
  );
  assert(
    aiCreateSource.includes("isAdmin && hasEditor") &&
      aiCreateSource.includes(") : isAdmin ? ("),
    "expected create-success editor links/buttons to be admin-only",
  );
});

test("member product_id deep links are framed as chat context, not structured creation", () => {
  assert(aiCreateSource.includes("已收到参考方向"), "expected product_id note to say reference direction");
  assert(aiCreateSource.includes("系统仍按对话流程创建草案"), "expected note to clarify chat-flow creation");
});

test("studio home exposes exactly the three approved peer entries", () => {
  assert(studioHomeSource.includes('title: "新建 Skill"'), "expected Skill entry");
  assert(studioHomeSource.includes('title: "新建 Workflow"'), "expected Workflow entry");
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
