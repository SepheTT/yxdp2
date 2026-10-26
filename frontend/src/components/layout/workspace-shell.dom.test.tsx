/**
 * 工作台壳层：精确路由 + `sidebar_state` cookie 隔离。
 * Run with: npx tsx src/components/layout/workspace-shell.dom.test.tsx
 *
 * Two separate defects are pinned here.
 *
 * 1. Route creep. `/library` keeps the permanent compact dark rail while
 *    `/document-distillation` alone may lose it. `/document-distillation/documents/[id]`
 *    is the existing single-document review workbench; pulling it in would silently
 *    re-shell a page this change is not allowed to touch.
 * 2. Cookie leakage. `sidebar_state` is global. A workspace route that *read* it
 *    would open expanded whenever the user last left a standard page expanded —
 *    defeating `defaultOpen` — and a workspace route that *wrote* it would push a
 *    workspace-only decision onto every other page in the app.
 *
 * 2026-09-28 变更：资料库（workspace_rail）的初始状态由"每次进入都收起"改成**默认展开**
 * （用户口径："知识库的侧边栏，不要一进去就自动收起"）。第 2 条 cookie 隔离约束不变；
 * 只有 offcanvas 抽屉（/document-distillation）仍保持每次进入都收起。
 */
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
  const { resolveShellVariant } = await import("../../app/client-layout");
  const { SidebarLayout } = await import("./sidebar-layout");

  // ── 1. exact workspace policies ─────────────────────────────────────
  assert.equal(resolveShellVariant("/library"), "workspace_rail");
  assert.equal(resolveShellVariant("/document-distillation"), "workspace");
  for (const standard of [
    "/document-distillation/documents/doc-1",
    "/document-distillation/documents/doc-1?tab=review",
    "/library/anything",
    "/library-archive",
    "/",
    "/chat",
    "/skills",
    "",
    null,
    undefined,
  ]) {
    assert.equal(
      resolveShellVariant(standard as string),
      "standard",
      `${String(standard)} must keep the standard sidebar`,
    );
  }

  // ── 2. 资料库默认展开（用户口径 2026-09-28），但仍不读不写全局 cookie ──
  // 变更：原来这里断言"sidebar_state=true 也不能让资料库的窄栏展开、进资料库必须收起"
  // （defaultOpen:false + 进入即收起）。用户口径改成"知识库的侧边栏，不要一进去就自动收起"，
  // 所以初始状态由 collapsed 改成 expanded；**cookie 隔离那几条约束一个字没动**
  // （不读 cookie、挂载/开合都不写 cookie）。
  setSidebarCookie("true");
  assert.equal(readSidebarCookie(), "true");
  const workspace = render(
    <SidebarLayout variant="workspace_rail" routeKey="/library">
      <div data-testid="page">资料库</div>
    </SidebarLayout>,
  );
  await waitFor(() => assert.ok(workspace.getByTestId("app-sidebar-probe")));
  const probe = workspace.getByTestId("app-sidebar-probe");
  assert.equal(probe.getAttribute("data-collapsible"), "icon", "资料库 keeps the compact icon rail");
  assert.equal(
    probe.getAttribute("data-state"),
    "expanded",
    "进资料库默认展开（用户口径：不要一进去就自动收起）",
  );
  assert.equal(readSidebarCookie(), "true", "mounting a workspace route must not touch the cookie");

  // 手动收起照样有效，而且仍然不写全局 cookie。
  fireEvent.click(workspace.getByTestId("toggle-sidebar"));
  await waitFor(() =>
    assert.equal(workspace.getByTestId("app-sidebar-probe").getAttribute("data-state"), "collapsed"),
  );
  assert.equal(readSidebarCookie(), "true", "opening the workspace drawer must not write the cookie");
  fireEvent.click(workspace.getByTestId("toggle-sidebar"));
  await waitFor(() =>
    assert.equal(workspace.getByTestId("app-sidebar-probe").getAttribute("data-state"), "expanded"),
  );
  assert.equal(readSidebarCookie(), "true", "closing it must not write the cookie either");
  cleanup();

  // ── 3. leaving the workspace restores the standard behaviour ────────
  const standard = render(
    <SidebarLayout variant="standard" routeKey="/skills">
      <div data-testid="page">技能</div>
    </SidebarLayout>,
  );
  await waitFor(() => assert.ok(standard.getByTestId("app-sidebar-probe")));
  assert.equal(
    standard.getByTestId("app-sidebar-probe").getAttribute("data-collapsible"),
    "icon",
    "standard routes keep the icon rail",
  );
  assert.equal(
    standard.getByTestId("app-sidebar-probe").getAttribute("data-state"),
    "expanded",
    "the standard route still reads the untouched sidebar_state=true",
  );
  // And it still owns the cookie.
  fireEvent.click(standard.getByTestId("toggle-sidebar"));
  await waitFor(() => assert.equal(readSidebarCookie(), "false"));
  cleanup();

  // ── 4. 文档知识任务 still uses the full-width drawer ──────────────────
  setSidebarCookie("false");
  const secondWorkspace = render(
    <SidebarLayout variant="workspace" routeKey="/document-distillation">
      <div data-testid="page">任务</div>
    </SidebarLayout>,
  );
  await waitFor(() => assert.ok(secondWorkspace.getByTestId("app-sidebar-probe")));
  assert.equal(
    secondWorkspace.getByTestId("app-sidebar-probe").getAttribute("data-collapsible"),
    "offcanvas",
    "文档知识任务 remains a full-width drawer",
  );
  fireEvent.click(secondWorkspace.getByTestId("toggle-sidebar"));
  await waitFor(() =>
    assert.equal(secondWorkspace.getByTestId("app-sidebar-probe").getAttribute("data-state"), "expanded"),
  );
  assert.equal(readSidebarCookie(), "false", "an expanded workspace drawer never writes true");
  cleanup();

  console.log("workspace shell routing + sidebar cookie isolation test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
