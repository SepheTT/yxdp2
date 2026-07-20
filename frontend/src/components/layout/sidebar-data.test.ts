/**
 * Pure function tests for sidebar feature gates.
 * Run with: npx tsx src/components/layout/sidebar-data.test.ts
 */
import { buildSidebarData } from "./sidebar-data";
import { readFileSync } from "node:fs";
import { PRODUCT_CAPABILITIES, getProductCapability, type ProductRole } from "../../lib/product-capabilities";

const headerSource = readFileSync(new URL("./header.tsx", import.meta.url), "utf8");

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

function nestedUrls(data: ReturnType<typeof buildSidebarData>): string[] {
  return data.navGroups.flatMap((group) =>
    group.items.flatMap((item) => [
      "url" in item ? item.url : undefined,
      ...("items" in item && Array.isArray(item.items) ? item.items.map((child) => child.url) : []),
    ]),
  ).filter((url): url is string => typeof url === "string");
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
  assert(!titles(data).includes("能力广场"));
});

test("market item is shown when skill market flag is on", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    marketEnabled: true,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(titles(data).includes("能力广场"));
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
      platformManagement!.items.some((item) => item.title === "API 调用方" && item.url === "/external-tenants"),
  );
});

test("external APIs item is hidden for members", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "member",
  });
  assert(!nestedTitles(data).includes("外部 API"));
  assert(!nestedTitles(data).includes("API 调用方"));
});

test("studio sidebar item routes members directly to chat-first creation", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    role: "member",
  });
  const lab = data.navGroups.find((group) => group.title === "实验室");
  assert(Boolean(lab), "expected lab group");
  const studio = lab?.items.find((item) => item.title === "创建智能体能力");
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

test("member responsibilities expose KB submissions and rule assets", () => {
  const data = buildSidebarData({ chatEnabled: true, studioEnabled: true, role: "member" });
  const responsibilities = data.navGroups.find((group) => group.title === "职责与治理");
  assert(Boolean(responsibilities), "expected responsibilities group");
  assert(Boolean(responsibilities?.items.some((item) => item.url === "/kb-submissions")));
  assert(Boolean(responsibilities?.items.some((item) => item.url === "/rule-assets")));
});

test("capability matrix is never exposed to members", () => {
  const data = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    productRegistryEnabled: true,
    role: "member",
  });
  assert(!nestedTitles(data).includes("能力矩阵"));
});

test("capability matrix is shown once for admins only when its flag is enabled", () => {
  const disabled = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    productRegistryEnabled: false,
    role: "admin",
  });
  const enabled = buildSidebarData({
    chatEnabled: true,
    studioEnabled: true,
    productRegistryEnabled: true,
    role: "admin",
  });
  assert(!nestedTitles(disabled).includes("能力矩阵"));
  assert(nestedTitles(enabled).filter((title) => title === "能力矩阵").length === 1);
});

test("admin management directory includes Phase 0 preserved capabilities", () => {
  const data = buildSidebarData({ chatEnabled: true, studioEnabled: true, productRegistryEnabled: true, role: "admin" });
  const all = nestedTitles(data);
  for (const title of ["发布中心", "沙箱测试", "规则工作台", "能力包", "类型治理", "能力目录治理"]) {
    assert(all.includes(title), `missing ${title}`);
  }
});

test("admin responsibility shortcuts are not duplicated inside platform management", () => {
  const data = buildSidebarData({ chatEnabled: true, studioEnabled: true, role: "admin" });
  for (const title of ["资料提交与审批", "规则工作台"]) {
    assert(nestedTitles(data).filter((item) => item === title).length === 1, `duplicated ${title}`);
  }
});

test("product shell exposes five ordinary entries and one admin management entry when Chat is enabled", () => {
  const member = buildSidebarData({ chatEnabled: true, studioEnabled: true, productShellEnabled: true, accessProfile: "standard", role: "member" });
  assert(JSON.stringify(nestedUrls(member)) === JSON.stringify(["/", "/my-skills", "/chat", "/skill-runs", "/library"]));
  const admin = buildSidebarData({ chatEnabled: true, studioEnabled: true, productShellEnabled: true, accessProfile: "standard", role: "admin" });
  assert(JSON.stringify(nestedUrls(admin)) === JSON.stringify(["/", "/my-skills", "/chat", "/skill-runs", "/library", "/platform-config"]));
});

test("product shell exposes Chat as a flag-gated sidebar destination and keeps the header shortcut", () => {
  const chatCapability = getProductCapability("agents.chat");
  assert(chatCapability?.entrySurface === "sidebar", "Chat capability must be owned by the primary sidebar");
  assert(chatCapability?.label === "对话", "sidebar destination must use a stable workspace label");

  const productShell = buildSidebarData({ chatEnabled: true, studioEnabled: true, productShellEnabled: true, accessProfile: "standard", role: "member" });
  assert(nestedUrls(productShell).includes("/chat"), "Chat must be reachable from the product-shell sidebar");

  const productShellWithoutChat = buildSidebarData({ chatEnabled: false, studioEnabled: true, productShellEnabled: true, accessProfile: "standard", role: "member" });
  assert(!nestedUrls(productShellWithoutChat).includes("/chat"), "Chat sidebar entry must respect the server-authoritative flag");

  const legacyShell = buildSidebarData({ chatEnabled: true, studioEnabled: true, productShellEnabled: false, accessProfile: "standard", role: "member" });
  assert(nestedUrls(legacyShell).includes("/chat"), "legacy navigation must retain its Chat fallback");

  assert(headerSource.includes("getFeatureFlagsResult"), "global header must read the server-authoritative Chat flag");
  assert(headerSource.includes("result.flags.chat"), "global header must gate the action on the Chat flag");
  assert(headerSource.includes("createChatSession"), "new-chat action must create a new session rather than only open a recent one");
  assert(headerSource.includes("aria-label='新建对话'"), "new-chat action must have a stable accessible label");
});

test("Agent catalog flag switches member, admin, and viewer to the real catalog", () => {
  for (const role of ["viewer", "member", "admin"] satisfies ProductRole[]) {
    const data = buildSidebarData({
      chatEnabled: true,
      studioEnabled: true,
      productShellEnabled: true,
      agentCatalogEnabled: true,
      accessProfile: "standard",
      role,
    });
    assert(nestedUrls(data).includes("/agents"), `missing /agents for ${role}`);
    assert(!nestedUrls(data).includes("/my-skills"), `legacy route still primary for ${role}`);
  }
});

test("chat-first profile keeps the legacy navigation even when product shell is on", () => {
  const data = buildSidebarData({ chatEnabled: true, studioEnabled: true, productShellEnabled: true, accessProfile: "chat_first", role: "member" });
  assert(data.navGroups.some((group) => group.title === "实验室"));
  assert(!nestedTitles(data).includes("管理中心"));
});

test("every declared standard sidebar capability is present for its audience", () => {
  for (const role of ["viewer", "member", "admin"] satisfies ProductRole[]) {
    const data = buildSidebarData({
      chatEnabled: true,
      studioEnabled: true,
      marketEnabled: true,
      schedulerEnabled: true,
      productRegistryEnabled: true,
      role,
    });
    const actualUrls = new Set(nestedUrls(data));
    const declaredEntries = PRODUCT_CAPABILITIES.filter((entry) => (
      entry.entrySurface === "sidebar" &&
      // The Agent catalog is the mutually exclusive Product Shell replacement
      // for /my-skills and has its own flag-on test above. All legacy flagged
      // entries must remain covered here when their flags are enabled.
      entry.id !== "agents.catalog" &&
      entry.audience.includes(role) &&
      (!entry.accessProfiles?.length || entry.accessProfiles.includes("standard"))
    ));
    for (const entry of declaredEntries) {
      assert(actualUrls.has(entry.route), `${entry.id} declares sidebar entry for ${role}, but ${entry.route} is absent`);
    }
  }
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
