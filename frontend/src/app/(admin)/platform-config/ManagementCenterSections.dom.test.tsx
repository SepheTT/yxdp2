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
    title: "能力管理",
    entries: [
      ["能力管理", "/skills"], ["对话展示检查", "/skills/agent-exposure"],
      ["内容发布", "/skill-assets"], ["市场管理", "/admin-market"],
      ["待核对的病历能力试跑", "/platform-config/encounter-trials"],
    ],
  },
  {
    title: "知识管理",
    entries: [["知识库管理", "/kb"], ["规则审核", "/rule-assets"], ["文档知识任务", "/document-distillation"]],
  },
  {
    title: "平台与集成",
    entries: [
      ["品牌与登录页", "/platform-config/branding"],
      ["系统设置", "/admin-settings"],
      ["外部系统连接", "/platform-config/external-connections"],
      ["向外部系统开放能力", "/external-apis"],
      ["外部系统访问账号", "/external-tenants"],
    ],
  },
  {
    title: "运维与审计",
    entries: [
      ["运行审计", "/audits"],
      ["运行诊断", "/platform-config/runtime-diagnostics"],
      ["外部调用检查", "/platform-config/api-readiness"],
      ["离线安装检查", "/platform-config/offline-delivery"],
      ["能力运行环境", "/sandbox-settings"],
    ],
  },
];

async function run() {
  const { cleanup, render } = await import("@testing-library/react");
  const { ManagementCenterSections, managementDirectoryEntries } = await import("./ManagementCenterSections");
  const { getManagementCapabilities } = await import("../../../lib/product-capabilities");

  // The real registry selection the page passes in — not a test fixture.
  const capabilities = managementDirectoryEntries({ role: "admin", accessProfile: "standard" });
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
    "five groups in the intended order",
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
      // No entry-level card: a border, shadow or card background would rebuild
      // the very layout this page replaced.
      const className = entry.getAttribute("class") || "";
      assert.doesNotMatch(className, /border|shadow|bg-card|bg-surface/, `${expected.title} entry must stay borderless`);
    });
    // Responsive contract: 1 / 2 / 3 / 5 columns, and 5 entries fit one xl row.
    const grid = section.querySelector("div.grid");
    const gridClass = grid?.getAttribute("class") || "";
    for (const token of ["grid-cols-1", "sm:grid-cols-2", "lg:grid-cols-3", "xl:grid-cols-5"]) {
      assert.ok(gridClass.split(/\s+/).includes(token), `${expected.title} grid must declare ${token}`);
    }
  });

  const text = view.container.textContent || "";
  assert.doesNotMatch(text, /→/, "no entry arrows");
  for (const svg of [...view.container.querySelectorAll("svg")]) {
    assert.doesNotMatch(svg.getAttribute("class") || "", /chevron|arrow/i, "no chevron icons");
  }
  for (const node of [...view.container.querySelectorAll("*")]) {
    const className = node.getAttribute("class") || "";
    assert.ok(
      !(className.includes("bg-card") && className.includes("shadow")),
      "no Card surface inside the shelf",
    );
  }

  assert.doesNotMatch(text, /创建、发布、测试与资产|知识库、规则与文档/);
  assert.equal(view.container.querySelector('a[href="/vocabulary"]'), null, "existing vocabulary navigation is handled separately");
  assert.deepEqual(managementDirectoryEntries({ role: "member", isClinicalReviewer: true }), []);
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
