/**
 * 管理中心分类货架: groups, order, targets and the "no card, no arrow" contract.
 * Run with: npx tsx "src/app/(admin)/platform-config/ManagementCenterSections.dom.test.tsx"
 *
 * The page used to render five route cards straight out of the registry, so the
 * capability domain dwarfed every other one and the directory read as a route
 * dump. What the shelf must guarantee is structural, not cosmetic: four named
 * groups in a fixed order, every entry pointing at its real route, and no
 * per-entry card or arrow that would turn the shelf back into a card list.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: ({ href, children, ...rest }: { href: string; children?: React.ReactNode }) =>
      <a href={href} {...rest}>{children}</a>,
  },
} as never;

const EXPECTED: { title: string; entries: [string, string][] }[] = [
  {
    title: "人员与权限",
    entries: [["用户管理", "/users"], ["部门管理", "/departments"]],
  },
  {
    title: "平台与集成",
    entries: [
      ["品牌与登录页", "/platform-config/branding"],
      ["系统设置", "/admin-settings"],
      ["外部系统连接", "/platform-config/external-connections"],
      ["外部 API", "/external-apis"],
      ["API 调用方", "/external-tenants"],
      ["IM 助手", "/nanobot-config"],
      ["单点登录", "/platform-config/sso"],
    ],
  },
  {
    title: "运维与审计",
    entries: [
      ["运行审计", "/audits"],
      ["运行诊断", "/platform-config/runtime-diagnostics"],
      ["API 可调用状态", "/platform-config/api-readiness"],
      ["离线交付状态", "/platform-config/offline-delivery"],
      ["运行时镜像", "/sandbox-settings"],
    ],
  },
  {
    title: "业务治理",
    entries: [["能力治理", "/my-skills"], ["知识治理", "/library"]],
  },
];

async function run() {
  const { cleanup, render } = await import("@testing-library/react");
  const { ManagementCenterSections } = await import("./ManagementCenterSections");
  const { getManagementCapabilities } = await import("../../../lib/product-capabilities");

  // The real registry selection the page passes in — not a test fixture.
  const capabilities = getManagementCapabilities({ role: "admin", accessProfile: "standard" });
  const view = render(<ManagementCenterSections capabilities={capabilities} />);
  const shelf = view.container.firstElementChild;
  const sections = [...view.container.querySelectorAll("[data-management-section]")];

  assert.ok(shelf, "management shelf root renders");
  const shelfClass = shelf.getAttribute("class") || "";
  for (const token of ["space-y-12", "lg:space-y-14"]) {
    assert.ok(shelfClass.split(/\s+/).includes(token), `shelf must declare ${token} section spacing`);
  }

  assert.deepEqual(
    sections.map((section) => section.getAttribute("data-management-section")),
    EXPECTED.map((group) => group.title),
    "four groups in the frozen order",
  );

  sections.forEach((section, index) => {
    const expected = EXPECTED[index];
    const entries = [...section.querySelectorAll("[data-management-entry]")] as HTMLAnchorElement[];
    assert.deepEqual(
      entries.map((entry) => entry.getAttribute("href")),
      expected.entries.map(([, href]) => href),
      `${expected.title} entry routes and order`,
    );
    entries.forEach((entry, entryIndex) => {
      assert.match(
        entry.textContent || "",
        new RegExp(expected.entries[entryIndex][0].replace(/ /g, "\\s*")),
        `${expected.title} entry label`,
      );
      // No entry-level card: a border or card background would rebuild the very
      // layout this page replaced.
      // 2026-09-28 变更：用户口径"然后你看原UI图背景阴影抄过来"，并已先给每项常态白底，
      // 所以这里放开了 `shadow`（参考图实测：卡下沿外扩约 20px、峰值比底色暗约 4.5%）。
      // 仍然禁 border / bg-card / bg-surface 与箭头 —— 那几项才是当初"路由转储"的形态。
      const className = entry.getAttribute("class") || "";
      assert.doesNotMatch(className, /border|bg-card|bg-surface/, `${expected.title} entry must stay borderless`);
    });
    // Responsive contract: 1 / 2 / 3 / 4 columns.
    // 2026-09-28 变更：原来是 xl:grid-cols-5。用户口径"只加箭头"后实测每项文字列被挤到 80px、
    // 标题开始折行（块宽 212 = 24 内边距 + 48 图标 + 12 + 80 + 12 + 36 箭头），
    // 用户选择改成 4 列 —— 参考稿本身也是 4 列（文字列回到约 135px）。所以这里放开 5 → 4。
    const grid = section.querySelector("div.grid");
    const gridClass = grid?.getAttribute("class") || "";
    for (const token of ["grid-cols-1", "sm:grid-cols-2", "lg:grid-cols-3", "xl:grid-cols-4"]) {
      assert.ok(gridClass.split(/\s+/).includes(token), `${expected.title} grid must declare ${token}`);
    }
  });

  const text = view.container.textContent || "";
  assert.doesNotMatch(text, /→/, "no entry arrows");
  // 2026-09-28 变更：用户口径"你看下原UI图，功能后面有个箭头可以加吗？" → 只加箭头。
  // 每项右侧的 36px 圆形浅蓝底 + lucide ArrowRight（类名 lucide-arrow-right）正好命中原来的
  // /chevron|arrow/i，所以这一条放开（测试文件里写明原因，不用 style 绕过护栏）。
  // 上面那条 `→` 文本断言**保留**：正文文本里仍然不许出现箭头字符。
  // 仍然禁 border 与 bg-card/bg-surface（见上面的 entry 断言）。
  for (const svg of [...view.container.querySelectorAll("svg")]) {
    // 2026-10-13 变更：用户口径"把管理中心页面卡片的箭头图标，换成我的工作台卡片箭头图标"
    // —— 卡片右侧那枚箭头从 ArrowRight 换成了工作台卡片同款的 ChevronRight（类名 lucide-chevron-right）。
    // 所以原来"禁 chevron"这条也放开（与 2026-09-28 放开 `arrow` 同一种处理：在测试里写明原因，
    // 不用样式绕过护栏）。`→` 文本那条断言仍然保留。
    assert.doesNotMatch(svg.getAttribute("class") || "", /lucide-arrow-right/i, "no old arrow-right icon");
  }
  for (const node of [...view.container.querySelectorAll("*")]) {
    const className = node.getAttribute("class") || "";
    assert.ok(
      !(className.includes("bg-card") && className.includes("shadow")),
      "no Card surface inside the shelf",
    );
  }

  // Frozen copy for the two cross-workspace jumps.
  assert.match(text, /创建、发布、测试与资产/);
  assert.match(text, /知识库、规则与文档/);
  // The first three groups must read from the registry, not from a copy.
  const source = readFileSync(resolve(process.cwd(), "src/app/(admin)/platform-config/ManagementCenterSections.tsx"), "utf8");
  assert.doesNotMatch(source, /管理用户、角色、工作模式和职责授权|管理沙箱镜像、构建、日志和回滚/);
  assert.match(text, /管理用户、角色、工作模式和职责授权/, "registry description is rendered");

  // 外部系统连接 is an information-centre entry: admins reach it here, members
  // never see it at all (the registry audience decides, not this component).
  const { PRODUCT_CAPABILITIES } = await import("../../../lib/product-capabilities");
  const connectionsEntry = PRODUCT_CAPABILITIES.find((entry) => entry.id === "platform.external_connections");
  assert.ok(connectionsEntry, "外部系统连接 is registered");
  assert.deepEqual(connectionsEntry?.audience, ["admin"], "外部系统连接 is admin-only");
  assert.equal(
    getManagementCapabilities({ role: "member", accessProfile: "standard" })
      .some((entry) => entry.id === "platform.external_connections"),
    false,
    "members never see 外部系统连接",
  );

  cleanup();
  console.log("ManagementCenterSections DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
