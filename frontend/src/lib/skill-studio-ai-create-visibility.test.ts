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

test("studio route matrix opens only ai-create to members", () => {
  const memberAllowed = [
    "/skill-studio/ai-create",
    "/skill-studio/ai-create/session",
  ];
  for (const pathname of memberAllowed) {
    assert(isMemberRoute(pathname), `expected ${pathname} to be member route`);
    assert(!isAdminRoute(pathname), `expected ${pathname} not to be admin route`);
  }

  const adminOnly = [
    "/skill-studio",
    "/skill-studio/prompt",
    "/skill-studio/prompt/skill-1",
    "/skill-studio/flow",
    "/skill-studio/flow/skill-1",
    "/skill-studio/chart",
    "/skill-studio/chart/skill-1",
    "/skill-studio/eval/skill-1",
    "/skill-studio/ai-create-evil",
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

test("home page medication structured shortcut is admin-only", () => {
  assert(studioHomeSource.includes("用药点评结构化创建"), "expected renamed admin shortcut");
  assert(
    studioHomeSource.includes("{isAdmin ? (") &&
      studioHomeSource.includes("CLINICAL_QUICK_CREATE_HREF"),
    "expected clinical quick-create shortcut to be gated by isAdmin",
  );
});

test("home page does not expose admin-only studio child routes to members", () => {
  assert(
    studioHomeSource.includes("isAdmin && recentWorkflowSkill") &&
      studioHomeSource.includes("isAdmin && recentSingleSkill") &&
      studioHomeSource.includes("isAdmin && recentFlowReadySkill"),
    "expected recent work edit/flow cards to be admin-only",
  );
  assert(
    studioHomeSource.includes('? "搜索、运行、编辑已有能力。"') &&
      studioHomeSource.includes(': "搜索并运行已有能力。"') &&
      studioHomeSource.includes('{isAdmin ? (') &&
      studioHomeSource.includes('临床方法工作台'),
    "expected member management copy not to advertise editor/chart routes",
  );
  assert(
    studioHomeSource.includes("const canCreateFlow = isAdmin && canFlow && !isWorkflow"),
    "expected flow conversion affordances to require admin",
  );
  assert(
    studioHomeSource.includes("{isAdmin ? (\n                                <Link href={editHref}>"),
    "expected edit links to be admin-only",
  );
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
