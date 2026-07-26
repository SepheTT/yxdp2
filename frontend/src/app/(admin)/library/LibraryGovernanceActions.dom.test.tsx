/**
 * 知识工作区页头「知识治理」入口的角色可见性.
 * Run with: npx tsx "src/app/(admin)/library/LibraryGovernanceActions.dom.test.tsx"
 *
 * 资料提交与审批 and 规则工作台 are member-visible in the registry. Moving them
 * out of the management directory into an admin-only page header would have
 * silently taken them away from member, so visibility here is asserted per role
 * against the real component, not against a source pattern.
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
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    // forwardRef because Radix `asChild` hands the item ref to the anchor.
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { LibraryGovernanceActions } = await import("./LibraryGovernanceActions");

  async function openMenu(role: string): Promise<string[] | null> {
    const view = render(<LibraryGovernanceActions role={role} />);
    const trigger = view.queryByLabelText("知识治理");
    if (!trigger) return null;
    fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
    fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    const menu = await waitFor(() => {
      const found = dom.window.document.querySelector('[role="menu"]');
      assert.ok(found, "menu should open");
      return found as HTMLElement;
    });
    return [...within(menu).getAllByRole("menuitem")].map((item) => (
      `${item.textContent?.trim()} ${item.getAttribute("href") ?? (item as HTMLElement).querySelector("a")?.getAttribute("href")}`
    ));
  }

  // viewer: read-only, no governance entry at all.
  assert.equal(await openMenu("viewer"), null, "viewer must not see 知识治理");
  cleanup();

  assert.deepEqual(await openMenu("member"), [
    "资料提交与审批 /kb-submissions",
    "规则工作台 /rule-assets",
  ], "member keeps the two registry-audience entries");
  cleanup();

  assert.deepEqual(await openMenu("admin"), [
    "资料提交与审批 /kb-submissions",
    "规则工作台 /rule-assets",
    "知识库管理 /kb",
  ], "admin adds 知识库管理");
  cleanup();

  // Owner wiring: the real 知识 page renders this action and keeps the existing
  // admin 文档知识 button, which stays a direct entry rather than a menu item.
  const page = readFileSync(resolve(process.cwd(), "src/app/(admin)/library/page.tsx"), "utf8");
  assert.match(page, /<LibraryGovernanceActions role=\{user\?\.role\} \/>/);
  assert.match(page, /router\.push\("\/document-distillation"\)/);
  assert.match(page, /文档知识/);
  const actions = readFileSync(resolve(process.cwd(), "src/app/(admin)/library/LibraryGovernanceActions.tsx"), "utf8");
  assert.doesNotMatch(actions, /document-distillation/, "文档知识 must not be duplicated into the menu");

  console.log("LibraryGovernanceActions DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
