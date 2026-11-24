/** The desktop sidebar uses one preference across standard and workspace routes. */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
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
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});

/** The whole cookie jar, as the real provider would see it. */
function readSidebarCookie(): string | null {
  const entry = dom.window.document.cookie
    .split("; ")
    .find((row) => row.startsWith("sidebar_state="));
  return entry ? entry.split("=")[1] : null;
}

function setSidebarCookie(value: string) {
  dom.window.document.cookie = `sidebar_state=${value}; path=/`;
}

// The layout only needs the role and the flags; the real modules drag in the app
// router, branding and a live API client.
const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: "admin", user_id: "admin-1", access_profile: "standard" } }) },
} as never;

const apiPath = require.resolve("../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    getFeatureFlagsResult: async () => ({ statusUnknown: false, flags: { product_shell_v1: false, chat: false } }),
  },
} as never;

// AppSidebar is replaced by a probe: what matters here is which `collapsible`
// the shell asked for and what the provider reports, not the nav's contents.
const appSidebarPath = require.resolve("./app-sidebar");
require.cache[appSidebarPath] = {
  id: appSidebarPath,
  filename: appSidebarPath,
  loaded: true,
  exports: {
    AppSidebar: ({ collapsible }: { collapsible?: string }) => {
      const { useSidebar } = require("../ui/sidebar");
      const sidebar = useSidebar();
      return (
        <div
          data-testid="app-sidebar-probe"
          data-collapsible={collapsible ?? "icon"}
          data-state={sidebar.state}
        >
          <button data-testid="toggle-sidebar" onClick={() => sidebar.setOpen(!sidebar.open)}>
            toggle
          </button>
        </div>
      );
    },
  },
} as never;

const mobileNavPath = require.resolve("./mobile-primary-nav");
require.cache[mobileNavPath] = {
  id: mobileNavPath,
  filename: mobileNavPath,
  loaded: true,
  exports: { MobilePrimaryNav: () => null },
} as never;

async function run() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { SidebarLayout } = await import("./sidebar-layout");

  setSidebarCookie("true");
  const view = render(
    <SidebarLayout variant="workspace_rail" routeKey="/library"><div>资料库</div></SidebarLayout>,
  );
  const probe = view.getByTestId("app-sidebar-probe");
  await waitFor(() => assert.equal(probe.getAttribute("data-state"), "expanded"));
  assert.equal(probe.getAttribute("data-collapsible"), "icon");
  fireEvent.click(view.getByTestId("toggle-sidebar"));
  await waitFor(() => assert.equal(readSidebarCookie(), "false"));
  view.rerender(
    <SidebarLayout variant="workspace" routeKey="/document-distillation"><div>文档知识任务</div></SidebarLayout>,
  );
  assert.equal(probe.getAttribute("data-state"), "collapsed");
  assert.equal(probe.getAttribute("data-collapsible"), "icon");
  assert.ok(view.getByText("文档知识任务"));
  assert.equal(readSidebarCookie(), "false");
  cleanup();

  const standard = render(<SidebarLayout variant="standard" routeKey="/skills"><div>能力</div></SidebarLayout>);
  const restored = standard.getByTestId("app-sidebar-probe");
  await waitFor(() => assert.equal(restored.getAttribute("data-state"), "collapsed"));
  fireEvent.click(standard.getByTestId("toggle-sidebar"));
  await waitFor(() => assert.equal(readSidebarCookie(), "true"));
  standard.rerender(
    <SidebarLayout variant="workspace" routeKey="/document-distillation"><div>文档知识任务</div></SidebarLayout>,
  );
  assert.equal(restored.getAttribute("data-state"), "expanded");
  assert.equal(restored.getAttribute("data-collapsible"), "icon");
  cleanup();

  console.log("sidebar preference across library, document tasks and standard routes: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
