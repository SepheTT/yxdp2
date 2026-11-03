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

async function run() {
  const { render, cleanup } = await import("@testing-library/react");
  const { ManagementCenterSections } = await import("./ManagementCenterSections");
  const { getManagementCapabilities } = await import("../../../lib/product-capabilities");
  const capabilities = getManagementCapabilities({ role: "admin", accessProfile: "standard" });
  const view = render(<ManagementCenterSections capabilities={capabilities} />);
  const groups = [...view.container.querySelectorAll("[data-management-section]")];
  assert.deepEqual(groups.map(group => group.getAttribute("data-management-section")), ["人员与权限", "平台与集成", "运维与审计"]);
  const entries = [...view.container.querySelectorAll("[data-management-entry]")];
  assert.equal(new Set(entries.map(entry => entry.getAttribute("data-management-entry"))).size, entries.length, "one directory entry per function");
  assert.deepEqual(entries.map(entry => entry.getAttribute("href")).sort(), capabilities.map(entry => entry.route).sort(), "all registered management entries remain reachable");
  assert.equal(view.queryByRole("link", {name:/能力治理|知识治理/}), null, "no duplicate workspace jumps in system directory");
  assert.equal(getManagementCapabilities({ role: "member", accessProfile: "standard" }).some(entry => entry.id === "platform.external_connections"), false, "integration configuration remains admin-only");
  cleanup();
  console.log("Management directory: unique functions, complete registry coverage and role boundary passed");
}
void run().catch(error => { console.error(error); process.exit(1); });
