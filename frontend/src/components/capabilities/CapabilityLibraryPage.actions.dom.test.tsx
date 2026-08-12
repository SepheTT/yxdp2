/**
 * 能力工作区页头动作：admin-only「能力管理工具」与既有创建入口.
 * Run with: npx tsx src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
 *
 * Ten capability governance pages lost their management-directory listing, so
 * /my-skills is now their only stable owner. That makes three things load
 * bearing and role/flag dependent, which a source-level assertion cannot prove:
 * the menu exists for admin and only for admin, 能力矩阵 follows
 * product_registry_v1, and the pre-existing 能力广场 / 创建能力 buttons keep
 * their own flag and role behaviour. The real page is mounted for that reason.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/my-skills" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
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
for (const key of ["localStorage", "sessionStorage"]) {
  Object.defineProperty(globalThis, key, {
    value: { getItem: () => null, setItem() {}, removeItem() {}, clear() {} },
    configurable: true,
  });
}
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
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useParams: () => ({}),
    useSearchParams: () => new URLSearchParams(),
    useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {} }),
    usePathname: () => "/my-skills",
  },
} as never;

const sonnerPath = require.resolve("sonner");
require.cache[sonnerPath] = {
  id: sonnerPath,
  filename: sonnerPath,
  loaded: true,
  exports: { toast: Object.assign(() => {}, { success() {}, error() {}, info() {} }) },
} as never;

// The page actions are the test boundary. Keep the global app header out of
// this single-file DOM harness: its SidebarTrigger belongs to AppShell and can
// otherwise be loaded under a second tsx module identity in clean CI.
const headerPath = require.resolve("../layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: {
    Header: ({ children }: { children?: React.ReactNode }) => <header>{children}</header>,
  },
} as never;

const authPath = require.resolve("../../lib/auth-context");
let currentRole = "admin";
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user: { role: currentRole, user_id: "u-1" } }) },
} as never;

let flags = { chat: true, skill_market: true, skill_studio: true, product_registry_v1: false };
const apiPath = require.resolve("../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ApiRequestError: class ApiRequestError extends Error { status = 0; },
    getFeatureFlagsResult: async () => ({ flags, degraded: false, source: "backend" }),
    listCapabilityLibrary: async () => ({
      items: [],
      total: 0,
      page: 1,
      page_size: 24,
      facets: { all: 0, agent: 0, skill: 0, created: 0, installed: 0, system: 0, shared: 0 },
      kind_facets: { all: 0, skill: 0, workflow: 0 },
      lifecycle_facets: { active: 0, draft: 0, published: 0, archived: 0 },
    }),
    getSkillLifecycleImpact: async () => null,
    setSkillVisibility: async () => {},
    archiveSkill: async () => {},
    restoreSkill: async () => {},
    deleteSkill: async () => {},
    uninstallMarketSkill: async () => {},
    preferredEntryShellFromLaunchContract: () => null,
  },
} as never;

const EXPECTED_SECTIONS = ["管理与交付", "诊断与高级治理"];
const EXPECTED_ITEMS: [string, string][] = [
  ["能力管理", "/skills"],
  ["市场管理", "/admin-market"],
  ["能力资产", "/skill-assets"],
  ["能力包", "/skill-packages"],
  ["发布中心", "/releases"],
  ["沙箱测试", "/sandbox"],
  ["曝光诊断", "/skills/agent-exposure"],
  ["类型治理", "/skills/type-registry"],
  ["能力目录", "/skills/capability-catalog"],
  ["临床方法创建", "/skills/nl-author"],
];

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { CapabilityLibraryPage } = await import("./CapabilityLibraryPage");

  async function mount(role: string, productRegistryEnabled: boolean) {
    currentRole = role;
    flags = { chat: true, skill_market: true, skill_studio: true, product_registry_v1: productRegistryEnabled };
    const view = render(<CapabilityLibraryPage />);
    await waitFor(() => {
      assert.ok(view.container.querySelector('[aria-label="能力类型"]'), "the real page should render");
    });
    return view;
  }

  // The page header section, so 创建能力 here is never confused with the empty
  // state's own 创建能力 button further down the page.
  function header(view: Awaited<ReturnType<typeof mount>>) {
    const section = view.container.querySelector("section");
    assert.ok(section, "page header section");
    return within(section as HTMLElement);
  }

  async function openTools(view: Awaited<ReturnType<typeof mount>>) {
    const trigger = view.getByLabelText("能力管理工具");
    fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
    fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    return await waitFor(() => {
      const menu = dom.window.document.querySelector('[role="menu"]');
      assert.ok(menu, "the tools menu should open");
      return menu as HTMLElement;
    });
  }

  // ── admin, product_registry_v1=false: 10 permanent entries, no matrix ──
  {
    const view = await mount("admin", false);
    const menu = await openTools(view);
    const items = [...within(menu).getAllByRole("menuitem")];
    assert.deepEqual(
      items.map((item) => [
        item.textContent?.trim(),
        item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"),
      ]),
      EXPECTED_ITEMS,
      "ten permanent capability governance entries, in the frozen two-section order",
    );
    const menuText = menu.textContent || "";
    for (const label of EXPECTED_SECTIONS) {
      assert.match(menuText, new RegExp(label), `menu must be grouped by ${label}`);
    }
    assert.doesNotMatch(menuText, /能力矩阵/, "the matrix is flagged off");
    assert.equal(header(view).getByText("进入创作中心").closest("a")?.getAttribute("href"), "/skill-studio");
    cleanup();
  }

  // ── admin, product_registry_v1=true: the matrix appears ────────────────
  {
    const view = await mount("admin", true);
    const menu = await openTools(view);
    const items = [...within(menu).getAllByRole("menuitem")];
    assert.deepEqual(
      items.map((item) => [
        item.textContent?.trim(),
        item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"),
      ]),
      [...EXPECTED_ITEMS, ["能力矩阵", "/skill-platform/capabilities"]],
      "the matrix is appended to 诊断与高级治理 when the flag is on",
    );
    cleanup();
  }

  // ── member / viewer never see the admin tools ──────────────────────────
  {
    const view = await mount("member", true);
    assert.equal(view.queryByLabelText("能力管理工具"), null, "member must not see admin tools");
    assert.equal(header(view).getByText("进入创作中心").closest("a")?.getAttribute("href"), "/skill-studio");
    cleanup();
  }
  {
    const view = await mount("viewer", true);
    assert.equal(view.queryByLabelText("能力管理工具"), null, "viewer must not see admin tools");
    assert.equal(header(view).queryByText("进入创作中心"), null, "viewer cannot create");
    cleanup();
  }

  // ── the four unflagged governance pages stay reachable with studio and
  //    catalog flags off: the menu is not gated by them ────────────────────
  {
    flags = { chat: true, skill_market: false, skill_studio: false, product_registry_v1: false };
    currentRole = "admin";
    const view = render(<CapabilityLibraryPage />);
    await waitFor(() => {
      assert.ok(view.container.querySelector('[aria-label="能力类型"]'));
    });
    assert.equal(header(view).queryByText("进入创作中心"), null, "skill_studio off hides 创作中心入口");
    const menu = await openTools(view);
    const hrefs = [...within(menu).getAllByRole("menuitem")]
      .map((item) => item.getAttribute("href") ?? item.querySelector("a")?.getAttribute("href"));
    for (const route of ["/skills/agent-exposure", "/skills/type-registry", "/skills/capability-catalog", "/skills/nl-author"]) {
      assert.ok(hrefs.includes(route), `${route} must stay reachable without skill_studio / agent_catalog_v1`);
    }
    cleanup();
  }

  console.log("CapabilityLibraryPage actions DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
