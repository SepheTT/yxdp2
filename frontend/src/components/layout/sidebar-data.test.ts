/**
 * Pure function tests for sidebar feature gates.
 * Run with: npx tsx src/components/layout/sidebar-data.test.ts
 */
import { buildSidebarData } from "./sidebar-data";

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

function titles(data: ReturnType<typeof buildSidebarData>): string[] {
  return data.navGroups.flatMap((group) => group.items.map((item) => item.title));
}

function nestedTitles(data: ReturnType<typeof buildSidebarData>): string[] {
  return data.navGroups.flatMap((group) =>
    group.items.flatMap((item) => [
      item.title,
      ...("items" in item && Array.isArray(item.items) ? item.items.map((child) => child.title) : []),
    ]),
  );
}

console.log("sidebar-data feature gate tests:");

test("market item is hidden when skill market flag is off", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    marketEnabled: false,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(!titles(data).includes("技能广场"));
});

test("market item is shown when skill market flag is on", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    marketEnabled: true,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(titles(data).includes("技能广场"));
});

test("external APIs item is shown for admins in platform config group", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "admin",
  });
  const management = data.navGroups.find((group) => group.title === "管理");
  assert(Boolean(management), "expected management group");
  const platformManagement = management?.items.find((item) => item.title === "平台管理");
  assert(Boolean(platformManagement), "expected platform management item");
  assert(
    "items" in platformManagement! &&
      Array.isArray(platformManagement!.items) &&
      platformManagement!.items.some((item) => item.title === "外部 API" && item.url === "/external-apis"),
  );
  assert(
    "items" in platformManagement! &&
      Array.isArray(platformManagement!.items) &&
      platformManagement!.items.some((item) => item.title === "租户管理" && item.url === "/external-tenants"),
  );
});

test("external APIs item is hidden for members", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "member",
  });
  assert(!nestedTitles(data).includes("外部 API"));
  assert(!nestedTitles(data).includes("租户管理"));
});

test("studio sidebar item routes members directly to chat-first creation", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "member",
  });
  const lab = data.navGroups.find((group) => group.title === "实验室");
  assert(Boolean(lab), "expected lab group");
  const studio = lab?.items.find((item) => item.title === "创作中心");
  assert(Boolean(studio), "expected studio item");
  assert(studio?.url === "/skill-studio/ai-create", "expected member studio link to ai-create");
});

test("studio sidebar item keeps admins on the full studio console", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "admin",
  });
  const lab = data.navGroups.find((group) => group.title === "实验室");
  assert(Boolean(lab), "expected lab group");
  const studio = lab?.items.find((item) => item.title === "创作中心");
  assert(Boolean(studio), "expected studio item");
  assert(studio?.url === "/skill-studio", "expected admin studio link to full studio");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
