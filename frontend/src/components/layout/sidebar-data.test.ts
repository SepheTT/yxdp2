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

console.log("sidebar-data feature gate tests:");

test("market item is hidden when skill market flag is off", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    marketEnabled: false,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(!titles(data).includes("Skills 广场"));
});

test("market item is shown when skill market flag is on", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    marketEnabled: true,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(titles(data).includes("Skills 广场"));
});

test("external APIs item is shown for admins in platform config group", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "admin",
  });
  const platformConfig = data.navGroups.find((group) => group.title === "平台配置");
  assert(Boolean(platformConfig), "expected platform config group");
  assert(platformConfig?.items.some((item) => item.title === "External APIs" && item.url === "/external-apis"));
});

test("external APIs item is hidden for members", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "member",
  });
  assert(!titles(data).includes("External APIs"));
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
